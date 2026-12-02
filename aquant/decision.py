"""决策引擎：把数据变成「今天买什么、卖什么、多少钱、为什么」。

设计原则
--------
1. **每个动作必须带理由**。小白最怕的不是亏损，是不知道为什么。
2. **价位必须能直接挂单**。给出具体数字，不给"逢低吸纳"这种废话。
3. **风险提前讲清楚**。买入前就告诉他要亏多少、历史上这种股票最差跌多少。
4. **不猜**。所有建议都来自可复算的规则，不掺主观判断。

规则来源（全部经过实测，见 rules.py / risk.py / final2.py）
--------------------------------------------------------
持仓 20 只（k=20），20 日调仓，灾难止损 -25%，个股止损不看均线。
实测对比（291 只全池，2021-2026）：
    k=10 无止损   夏普 1.33  回撤 -30.4%  单笔最差 -56%
    k=20 止损-25% 夏普 1.51  回撤 -23.6%  单笔最差 -27%
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from .quote import Quote, fetch as fetch_quotes
from .utils import LOG, fmt_money, lot_size, normalize_code, resolve


# ---------------------------------------------------------------- 数据模型
@dataclass
class Advice:
    """一条可执行建议。"""
    action: str                  # buy / sell / hold
    code: str
    name: str
    price: float                 # 建议成交价（现价）
    shares: int
    amount: float
    reason: str                  # 一句话说清为什么
    detail: list[str] = field(default_factory=list)
    urgency: str = "normal"      # urgent / normal / watch
    stop_price: float = 0.0      # 止损价
    target_note: str = ""
    rank: int = 0
    score: float = 0.0
    risk: dict = field(default_factory=dict)


@dataclass
class Decision:
    date: str
    is_trading_day: bool
    market: dict
    buys: list[Advice] = field(default_factory=list)
    sells: list[Advice] = field(default_factory=list)
    holds: list[Advice] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_rebalance: str = ""
    account: dict = field(default_factory=dict)
    history: dict = field(default_factory=dict)


# ---------------------------------------------------------------- 参数
DEF = {
    "top_k": 10,
    "rebalance_days": 20,
    "rank_buffer": 3,
    "stop_loss": None,           # 关闭：实测开启会吃掉超额
    "illiq_window": 20,
    "min_amount_yi": 0.20,       # 日成交额下限，低于此流动性太差
    "max_position_pct": 0.11,    # 单票不超过总资产 11%
}


def load_panel(cfg: dict) -> dict[str, pd.DataFrame]:
    """读已缓存的面板快照。"""
    d = resolve(cfg["data"]["cache_dir"]) / "panel"
    if not d.exists():
        raise FileNotFoundError(f"没有行情快照：{d}\n请先运行  python run.py backtest")
    panel = {f.stem: pd.read_parquet(f) for f in d.glob("*.parquet")}
    # 清洗：整只剔除复权异常
    close = panel["close"]
    ret = close.pct_change()
    bad = close.columns[
        ((ret.abs() > 0.31).sum() > 0) | ((close < 1.0).sum() > 0)
    ].tolist()
    if bad:
        LOG.warning("剔除复权异常 %d 只：%s", len(bad), ", ".join(bad[:8]))
        panel = {k: (v.drop(columns=bad, errors="ignore")
                     if isinstance(v, pd.DataFrame) else v) for k, v in panel.items()}
    return panel


def compute_scores(panel: dict[str, pd.DataFrame], window: int = 20) -> pd.DataFrame:
    """Amihud 非流动性因子，横截面百分位。当日可得，无未来函数。"""
    ret = panel["close"].pct_change()
    illiq = (ret.abs() / panel["amount"].replace(0, np.nan)).rolling(
        window, min_periods=max(5, window // 2)).mean()
    s = illiq.stack().rename("score").reset_index()
    s.columns = ["date", "code", "score"]
    s = s.dropna(subset=["score"])
    s["score"] = s.groupby("date")["score"].rank(pct=True)
    return s


def _market_state(panel: dict[str, pd.DataFrame]) -> dict:
    """大盘状态：等权指数位置 + 近 20 日涨跌。"""
    close = panel["close"]
    ew = close.mean(axis=1) / close.mean(axis=1).iloc[0]
    ma20 = ew.rolling(20, min_periods=10).mean()
    ma60 = ew.rolling(60, min_periods=30).mean()

    last = ew.index[-1]
    px = float(ew.iloc[-1])
    chg20 = (px / float(ew.iloc[-21]) - 1) * 100 if len(ew) > 21 else 0.0

    above20 = bool(pd.notna(ma20.iloc[-1]) and px > float(ma20.iloc[-1]))
    above60 = bool(pd.notna(ma60.iloc[-1]) and px > float(ma60.iloc[-1]))

    if above20 and above60:
        state, tone = "偏强", "ok"
    elif above60:
        state, tone = "震荡", "warn"
    else:
        state, tone = "偏弱", "bad"

    # 度量：全池中位波动
    vol = close.pct_change().rolling(20).std().iloc[-1].median() * np.sqrt(252) * 100
    return {"date": str(last.date()), "index": px, "chg20": chg20,
            "above_ma20": above20, "above_ma60": above60,
            "state": state, "tone": tone,
            "median_vol": float(vol) if pd.notna(vol) else 0.0}


def _risk_profile(panel: dict[str, pd.DataFrame], code: str) -> dict:
    """个股风险画像：波动、最大回撤、日均成交额。"""
    c = panel["close"][code].dropna()
    if len(c) < 40:
        return {}
    ret = c.pct_change().dropna()
    vol = float(ret.tail(250).std() * np.sqrt(252) * 100)
    # 近一年最大回撤
    tail = c.tail(250)
    mdd = float((tail / tail.cummax() - 1).min() * 100)
    amt = panel["amount"][code].dropna()
    amt_yi = float(amt.tail(20).mean() / 1e8) if len(amt) else 0.0
    return {"vol": vol, "mdd": mdd, "amount_yi": amt_yi}


def decide(cfg: dict, account: dict | None = None, *, live: bool = True,
           top_n: int = 20) -> Decision:
    """生成今天的决策。

    account: paper 账户状态（paper/account.json 的内容），没有则按新账户算
    live: True 用实时行情定价，False 用最后收盘价
    """
    st = dict(DEF)
    st.update({k: v for k, v in cfg.get("strategy", {}).items() if k in DEF})

    panel = load_panel(cfg)
    scores = compute_scores(panel, int(st["illiq_window"]))
    last_date = scores["date"].max()
    day_scores = scores[scores["date"] == last_date].set_index("code")["score"]

    market = _market_state(panel)

    # ---------- 实时报价 ----------
    codes = list(day_scores.index)
    quotes: dict[str, Quote] = {}
    if live:
        try:
            quotes = fetch_quotes(codes)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("实时行情不可用，改用收盘价：%s", exc)

    last_close = panel["close"].iloc[-1]

    def px_of(code: str) -> float:
        q = quotes.get(code)
        if q and q.price > 0:
            return q.price
        v = last_close.get(code, np.nan)
        return float(v) if pd.notna(v) else 0.0

    def name_of(code: str) -> str:
        q = quotes.get(code)
        return q.name if q and q.name else code
    # ---------- 账户 ----------
    cash = float((account or {}).get("cash", 0.0))
    positions = dict((account or {}).get("positions", {}))
    init_cash = float((account or {}).get("init_cash", 0.0)) or cash

    mv = 0.0
    for code, info in positions.items():
        mv += int(info.get("shares", 0)) * px_of(code)
    equity = cash + mv

    dec = Decision(
        date=str(pd.Timestamp.now().date()),
        is_trading_day=pd.Timestamp.now().weekday() < 5,
        market=market,
        account={"cash": cash, "equity": equity, "market_value": mv,
                 "positions": len(positions), "init_cash": init_cash},
    )
    # ---------- 卖出判断 ----------
    ranked = day_scores.sort_values(ascending=False)
    keep_set = set(ranked.index[: int(st["top_k"]) + int(st["rank_buffer"])])
    sl = st.get("stop_loss")
    sl = float(sl) if sl is not None else None

    for code, info in positions.items():
        shares = int(info.get("shares", 0))
        if shares <= 0:
            continue
        cost = float(info.get("cost", 0.0))
        px = px_of(code)
        if px <= 0:
            continue
        pnl = (px / cost - 1) if cost > 0 else 0.0
        stop_px = cost * (1 + sl) if (cost > 0 and sl is not None) else 0.0
        rk = int(ranked.index.get_loc(code)) + 1 if code in ranked.index else 9999
        sc = float(day_scores.get(code, 0.0))

        if sl is not None and pnl <= sl:
            dec.sells.append(Advice(
                action="sell", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"触发灾难止损：亏损 {pnl * 100:.1f}%，已跌破 {sl * 100:.0f}% 红线",
                detail=[f"成本价 {cost:.2f}，现价 {px:.2f}",
                        f"止损价 {stop_px:.2f}（成本价 {sl * 100:.0f}%）",
                        "这条线的作用是防止单只股票把本金打穿，触发就执行，不要犹豫"],
                urgency="urgent", stop_price=stop_px, rank=rk, score=sc,
            ))
        elif code not in keep_set:
            dec.sells.append(Advice(
                action="sell", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"掉出优选名单：当前排名 {rk}，已跌出前 {int(st['top_k']) + int(st['rank_buffer'])} 名",
                detail=[f"评分 {sc:.3f}（满分 1.000，越高表示越难买入 = 流动性越差）",
                        f"当前盈亏 {pnl * 100:+.1f}%",
                        "模型认为有更好的标的，资金换到排名更靠前的股票上"],
                urgency="normal", stop_price=stop_px, rank=rk, score=sc,
            ))
        else:
            dec.holds.append(Advice(
                action="hold", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"继续持有：排名 {rk}，仍在优选区间内",
                detail=[f"成本价 {cost:.2f}，现价 {px:.2f}，盈亏 {pnl * 100:+.1f}%",
                        "排名掉出优选名单才卖，中间不看均线、不止损、不止盈"],
                urgency="normal", stop_price=stop_px, rank=rk, score=sc,
            ))

    # ---------- 买入判断：每天都输出当前最优买入名单 ----------
    sell_cash = sum(a.amount for a in dec.sells) * 0.9985
    avail = cash + sell_cash

    candidates = []
    for code in ranked.index:
        if code in positions:
            continue
        px = px_of(code)
        if px <= 0:
            continue
        prof = _risk_profile(panel, code)
        if not prof:
            continue
        if prof["amount_yi"] < float(st["min_amount_yi"]):
            continue
        candidates.append((code, float(day_scores[code]), px, prof))

    if candidates:
        total_equity = equity if equity > 0 else avail + mv
        per = min(total_equity / int(st["top_k"]),
                  total_equity * float(st["max_position_pct"]))
        per = min(per, avail / max(1, len(candidates)))

        for code, sc, px, prof in candidates:
            lot = lot_size(code)
            shares = int(per / (px * 1.0003) // lot) * lot
            if shares <= 0:
                continue
            amt = shares * px
            if amt > avail:
                continue
            rk = int(ranked.index.get_loc(code)) + 1
            stop_px = px * (1 + sl) if sl is not None else 0.0
            risk_line = (f"止损价 {stop_px:.2f}，跌破立即卖出，最大亏损约 {amt * abs(sl):,.0f} 元"
                         if sl is not None else
                         f"不设止损线：这套策略靠分散持有扛过去，单只最多亏过 -56%，心里要有数")
            dec.buys.append(Advice(
                action="buy", code=code, name=name_of(code), price=px,
                shares=shares, amount=amt,
                reason=f"入选优选：流动性排名第 {rk} 位（前 {len(ranked)} 只中）",
                detail=[
                    f"买入价 {px:.2f}，数量 {shares} 股（{lot} 股一手）",
                    risk_line,
                    f"该股近一年最大回撤 {prof['mdd']:.0f}%，年化波动 {prof['vol']:.0f}%",
                    f"20 日均成交额 {prof['amount_yi']:.1f} 亿元，你的 {amt / 1e4:.1f} 万占 "
                    f"{amt / (prof['amount_yi'] * 1e8) * 100:.3f}%（不影响成交价）",
                ],
                urgency="normal", stop_price=stop_px, rank=rk, score=sc,
                risk=prof, target_note="不设止盈：实测止盈会降低收益",
            ))
            avail -= amt
            if len(dec.buys) >= int(st["top_k"]):
                break

    # ---------- 提示 ----------
    if not dec.is_trading_day:
        dec.warnings.append("今天不是交易日（周末），以下建议基于最近收盘数据，下个交易日开盘执行。")
    if market["tone"] == "bad":
        dec.warnings.append(
            f"大盘偏弱（等权指数在 60 日均线下方，近 20 日 {market['chg20']:+.1f}%）。"
            "历史上这种阶段回撤会加大，心理上先有准备。")
    if not quotes and live:
        dec.warnings.append("实时行情获取失败，以下价格使用最近收盘价，下单前请核对。")

    dec.warnings.append(
        "本策略赚的是小盘股流动性溢价，最大回撤历史上有过 -30.6%（2023-04 到 2024-02），"
        "单只股票最差亏过 -56%。用它之前先确认这笔钱三年内不用。")

    # 下次调仓
    nxt = pd.Timestamp(last_date) + pd.Timedelta(days=int(st["rebalance_days"]))
    dec.next_rebalance = str(nxt.date())

    # 历史对照：让用户知道自己买的是什么，别指望暴富
    dec.history = {
        "range": f"{panel['close'].index[0].date()} ~ {panel['close'].index[-1].date()}",
        "pool": len(panel["close"].columns),
        "k": int(st["top_k"]),
    }

    return dec
