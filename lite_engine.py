"""纯 Python 决策引擎（Android 版）—— 不依赖 pandas / numpy / flask。

数据来源：data/panel.json（由 export_panel.py 在电脑端导出）
实时行情：腾讯 qt.gtimg.cn（urllib 标准库）

因子：
  illiq   Amihud 非流动性 = mean(|日收益| / 成交额, 20)
  mom     动量 = close[-21] / close[-261] - 1
  vol     年化波动率 = std(日收益, 60) * sqrt(252)
  amt     20 日均成交额
综合得分 = 0.40*illiq排名 + 0.30*mom排名 + 0.15*(1-vol排名) + 0.15*(1-amt排名)
"""
from __future__ import annotations

import json
import math
import os
import threading
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
PANEL_JSON = BASE / "data" / "panel.json"

# ---------------------------------------------------------------- 配置
DEFAULT_CFG = {
    "top_k": 10,
    "rank_buffer": 3,
    "rebalance_days": 20,
    "illiq_window": 20,
    "min_amount_yi": 0.30,
    "max_position_pct": 0.10,
    "stop_loss_pct": 0.15,
    "take_profit_pct": 0.30,
    "max_drawdown_pct": 0.20,
    "min_cash_pct": 0.05,
    "market_filter": True,
}

ALL_A = frozenset(["600", "601", "603", "605", "000", "001", "002", "003",
                   "300", "301", "688", "689"])


# ---------------------------------------------------------------- 数据模型
@dataclass
class Advice:
    action: str
    code: str
    name: str
    price: float
    shares: int
    amount: float
    reason: str
    detail: list[str] = field(default_factory=list)
    urgency: str = "normal"
    stop_price: float = 0.0
    target_price: float = 0.0
    rank: int = 0
    score: float = 0.0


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


# ---------------------------------------------------------------- 工具函数
def lot_size(code: str) -> int:
    """科创板 688/689 是 200 股一手，其它 100 股。"""
    return 200 if code.startswith(("688", "689")) else 100


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _pct_rank(values: dict[str, float]) -> dict[str, float]:
    """横截面百分位排名，0~1，越大越靠前。"""
    items = sorted(values.items(), key=lambda kv: kv[1])
    n = len(items)
    if n <= 1:
        return {k: 0.5 for k in values}
    return {k: (i + 0.5) / n for i, (k, _) in enumerate(items)}


# ---------------------------------------------------------------- 面板
class Panel:
    """加载 panel.json 并提供按股票取值。"""

    def __init__(self, path: Path = PANEL_JSON):
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.dates: list[str] = raw["dates"]
        self.codes: list[str] = raw["codes"]
        self.close: dict[str, list] = raw["close"]
        self.amount: dict[str, list] = raw["amount"]
        self.last_date: str = raw.get("last_date", self.dates[-1] if self.dates else "")
        self.n = len(self.dates)

    def series(self, code: str) -> tuple[list[float], list[float]]:
        """返回 (close, amount)，已剔除 None 对齐。"""
        c_raw = self.close.get(code) or []
        a_raw = self.amount.get(code) or []
        c: list[float] = []
        a: list[float] = []
        for i in range(min(len(c_raw), len(a_raw))):
            cv = c_raw[i]
            av = a_raw[i]
            if cv is None or av is None or cv <= 0:
                c.append(float("nan"))
                a.append(float("nan"))
            else:
                c.append(float(cv))
                a.append(float(av))
        return c, a


# ---------------------------------------------------------------- 因子计算
def compute_scores(panel: Panel, window: int = 20) -> dict[str, dict]:
    """返回 {code: {illiq, mom, vol, amt, score, rank}}"""
    raw: dict[str, dict] = {}

    for code in panel.codes:
        close, amount = panel.series(code)
        if len(close) < 60:
            continue
        # 最近 window 天的 Amihud
        illiq_vals: list[float] = []
        for i in range(max(1, len(close) - window), len(close)):
            p0, p1 = close[i - 1], close[i]
            if not (p0 == p0 and p1 == p1) or p0 <= 0:
                continue
            r = abs(p1 / p0 - 1)
            amt = amount[i]
            if not (amt == amt) or amt <= 0:
                continue
            illiq_vals.append(r / amt)
        if len(illiq_vals) < 5:
            continue
        illiq = _mean(illiq_vals)

        # 动量 12-1
        mom = 0.0
        if len(close) > 261 and close[-261] == close[-261] and close[-21] == close[-21]:
            if close[-261] > 0:
                mom = close[-21] / close[-261] - 1

        # 波动率
        rets: list[float] = []
        for i in range(max(1, len(close) - 60), len(close)):
            p0, p1 = close[i - 1], close[i]
            if p0 == p0 and p1 == p1 and p0 > 0:
                rets.append(p1 / p0 - 1)
        vol = _std(rets) * math.sqrt(252)

        # 20 日均成交额（亿）
        tail_amt = [v for v in amount[-window:] if v == v and v > 0]
        amt_yi = _mean(tail_amt) / 1e8 if tail_amt else 0.0

        raw[code] = {"illiq": illiq, "mom": mom, "vol": vol, "amt": amt_yi}

    if not raw:
        return {}

    # 横截面排名
    r_illiq = _pct_rank({c: v["illiq"] for c, v in raw.items()})
    r_mom = _pct_rank({c: v["mom"] for c, v in raw.items()})
    r_vol = _pct_rank({c: v["vol"] for c, v in raw.items()})
    r_amt = _pct_rank({c: v["amt"] for c, v in raw.items()})

    for code, v in raw.items():
        v["score"] = (0.40 * r_illiq[code]
                      + 0.30 * r_mom[code]
                      + 0.15 * (1 - r_vol[code])
                      + 0.15 * (1 - r_amt[code]))
        v["rank_pct"] = v["score"]

    # 按得分排序给名次
    ordered = sorted(raw.items(), key=lambda kv: kv[1]["score"], reverse=True)
    for i, (code, v) in enumerate(ordered, 1):
        v["rank"] = i
    return raw


def market_state(panel: Panel) -> dict:
    """等权指数：站上 20/60 日均线情况。"""
    # 用所有股票收盘价的等权平均（对数收益累加，避免量纲问题）
    closes: list[list[float]] = []
    for code in panel.codes:
        c, _ = panel.series(code)
        closes.append(c)

    n = min(len(c) for c in closes) if closes else 0
    if n < 61:
        return {"state": "未知", "tone": "warn", "chg20": 0.0,
                "above_ma20": False, "above_ma60": False}

    ew: list[float] = []
    for i in range(n):
        vals = [c[i] for c in closes if c[i] == c[i]]
        ew.append(_mean(vals) if vals else 0.0)

    # 归一化到从 1 开始
    base = ew[0] if ew[0] else 1.0
    ew = [v / base for v in ew]

    ma20 = _mean(ew[-20:])
    ma60 = _mean(ew[-60:])
    px = ew[-1]
    chg20 = (px / ew[-21] - 1) * 100 if len(ew) > 21 else 0.0

    above20 = px > ma20
    above60 = px > ma60
    if above20 and above60:
        state, tone = "偏强", "ok"
    elif above60:
        state, tone = "震荡", "warn"
    else:
        state, tone = "偏弱", "bad"

    return {"state": state, "tone": tone, "chg20": chg20,
            "above_ma20": above20, "above_ma60": above60, "index": px}


# ---------------------------------------------------------------- 实时行情
def _fetch_tencent(codes: list[str]) -> dict[str, tuple[str, float]]:
    out: dict[str, tuple[str, float]] = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        qs = []
        for c in batch:
            prefix = "sh" if c.startswith(("6", "68")) else "sz"
            qs.append(f"{prefix}{c}")
        url = "https://qt.gtimg.cn/q=" + ",".join(qs)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                text = resp.read().decode("gbk", errors="ignore")
        except Exception:
            continue
        for line in text.split(";"):
            line = line.strip()
            if not line or "=" not in line:
                continue
            _, _, payload = line.partition("=")
            payload = payload.strip().strip('"')
            parts = payload.split("~")
            if len(parts) < 4:
                continue
            name = parts[1] if len(parts) > 1 else ""
            try:
                price = float(parts[3])
            except (ValueError, IndexError):
                continue
            head = line.split("_")[1].split("=")[0] if "_" in line else ""
            code = head[2:] if len(head) > 2 else ""
            if code and price > 0:
                out[code] = (name, price)
    return out


def _fetch_sina(codes: list[str]) -> dict[str, tuple[str, float]]:
    """新浪行情备用源。"""
    out: dict[str, tuple[str, float]] = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        qs = []
        for c in batch:
            prefix = "sh" if c.startswith(("6", "68")) else "sz"
            qs.append(f"{prefix}{c}")
        url = "https://hq.sinajs.cn/list=" + ",".join(qs)
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0",
                         "Referer": "https://finance.sina.com.cn"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                text = resp.read().decode("gbk", errors="ignore")
        except Exception:
            continue
        for line in text.split(";"):
            line = line.strip()
            if not line or "=" not in line:
                continue
            key, _, payload = line.partition("=")
            payload = payload.strip().strip('"')
            parts = payload.split(",")
            if len(parts) < 4:
                continue
            code = key.split("_")[-1][2:] if "_" in key else ""
            name = parts[0] if parts else ""
            try:
                price = float(parts[1])
            except (ValueError, IndexError):
                continue
            if code and price > 0:
                out[code] = (name, price)
    return out


def _fetch_eastmoney(codes: list[str]) -> dict[str, tuple[str, float]]:
    """东方财富备用源。"""
    out: dict[str, tuple[str, float]] = {}
    for code in codes:
        secid = ("1." if code.startswith(("6", "68")) else "0.") + code
        url = ("https://push2.eastmoney.com/api/qt/stock/get"
               f"?secid={secid}&fields=f43,f57,f58")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            d = data.get("data") or {}
            price_raw = d.get("f43")
            name = d.get("f58") or ""
            if price_raw is None:
                continue
            price = float(price_raw) / 100.0
            if price > 0:
                out[code] = (name, price)
        except Exception:
            continue
    return out


def fetch_quotes(codes: list[str]) -> dict[str, tuple[str, float]]:
    """多源实时行情：腾讯 → 新浪，带总超时保护；失败返回空（用收盘价兜底）。"""
    if not codes:
        return {}

    result: dict[str, tuple[str, float]] = {}
    done = threading.Event()

    def _worker():
        for fn in (_fetch_tencent, _fetch_sina):
            try:
                r = fn(codes)
                if r:
                    result.update(r)
                    done.set()
                    return
            except Exception:
                continue

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join(timeout=12.0)   # 总超时 12 秒，超时就用收盘价
    return dict(result)

# ---------------------------------------------------------------- 主决策
def decide(panel: Panel, cash: float, positions: dict, cfg: dict | None = None,
           live: bool = True) -> Decision:
    c = dict(DEFAULT_CFG)
    if cfg:
        c.update({k: v for k, v in cfg.items() if k in DEFAULT_CFG})

    scores = compute_scores(panel, int(c["illiq_window"]))
    market = market_state(panel)

    # 实时报价
    quotes: dict[str, tuple[str, float]] = {}
    if live:
        quotes = fetch_quotes(list(scores.keys()))

    def px_of(code: str) -> float:
        if code in quotes and quotes[code][1] > 0:
            return quotes[code][1]
        close, _ = panel.series(code)
        for v in reversed(close):
            if v == v and v > 0:
                return v
        return 0.0

    def name_of(code: str) -> str:
        if code in quotes and quotes[code][0]:
            return quotes[code][0]
        return code

    # 账户
    mv = 0.0
    for code, info in positions.items():
        mv += int(info.get("shares", 0)) * px_of(code)
    equity = cash + mv

    dec = Decision(
        date=datetime.now().strftime("%Y-%m-%d %H:%M"),
        is_trading_day=datetime.now().weekday() < 5,
        market=market,
        account={"cash": cash, "equity": equity, "market_value": mv,
                 "positions": len(positions)},
    )

    ranked = sorted(scores.items(), key=lambda kv: kv[1]["score"], reverse=True)
    top_k = int(c["top_k"])
    keep = set(code for code, _ in ranked[: top_k + int(c["rank_buffer"])])
    sl = float(c["stop_loss_pct"]) if c["stop_loss_pct"] else None
    tp = float(c["take_profit_pct"]) if c["take_profit_pct"] else None

    # ---------- 卖出 ----------
    for code, info in positions.items():
        shares = int(info.get("shares", 0))
        if shares <= 0:
            continue
        cost = float(info.get("cost", 0.0))
        px = px_of(code)
        if px <= 0:
            continue
        pnl = (px / cost - 1) if cost > 0 else 0.0
        rank = scores.get(code, {}).get("rank", 9999)
        sc = scores.get(code, {}).get("score", 0.0)

        if sl is not None and cost > 0 and pnl <= -sl:
            dec.sells.append(Advice(
                action="sell", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"触发止损：亏损 {pnl*100:.1f}%（红线 -{sl*100:.0f}%）",
                detail=[f"成本价 ¥{cost:.2f}，现价 ¥{px:.2f}", "立即执行，保护本金"],
                urgency="urgent", stop_price=cost * (1 - sl), rank=rank, score=sc))
            continue

        if tp is not None and cost > 0 and pnl >= tp:
            dec.sells.append(Advice(
                action="sell", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"触发止盈：盈利 {pnl*100:.1f}%（目标 +{tp*100:.0f}%）",
                detail=[f"成本价 ¥{cost:.2f}，现价 ¥{px:.2f}", "锁定利润"],
                urgency="normal", target_price=cost * (1 + tp), rank=rank, score=sc))
            continue

        if code not in keep:
            dec.sells.append(Advice(
                action="sell", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"掉出优选名单：排名 {rank}，已跌出前 {top_k + int(c['rank_buffer'])}",
                detail=[f"综合得分 {sc:.3f}", f"当前盈亏 {pnl*100:+.1f}%"],
                urgency="normal", rank=rank, score=sc))
        else:
            dec.holds.append(Advice(
                action="hold", code=code, name=name_of(code), price=px,
                shares=shares, amount=px * shares,
                reason=f"继续持有：排名 {rank}，仍在优选区间",
                detail=[f"成本价 ¥{cost:.2f}，现价 ¥{px:.2f}，盈亏 {pnl*100:+.1f}%"],
                urgency="normal", rank=rank, score=sc))

    # ---------- 买入 ----------
    sell_cash = sum(a.amount for a in dec.sells) * 0.9985
    avail = cash + sell_cash

    # 回撤熔断
    init_cash = float(positions.get("__init__", 0) or 0)
    dd_block = False
    if init_cash > 0 and c["max_drawdown_pct"]:
        dd = 1 - equity / init_cash
        if dd >= float(c["max_drawdown_pct"]):
            dd_block = True
            dec.warnings.append(
                f"账户回撤 {dd*100:.1f}%，超过红线 {float(c['max_drawdown_pct'])*100:.0f}%，"
                "已暂停新建仓，只卖不买。")

    if c["market_filter"] and market["tone"] == "bad":
        dec.warnings.append(
            f"大盘偏弱（60日均线下方，近20日 {market['chg20']:+.1f}%），"
            "建议仓位减半、少买多看，保护本金。")
        market_block = True
    else:
        market_block = False

    if not dd_block:
        total_equity = equity if equity > 0 else avail
        # 大盘偏弱时仓位减半，而不是完全空仓（新手至少要能看到建议）
        pos_ratio = 0.5 if market_block else 1.0
        per_cap = min(total_equity * float(c["max_position_pct"]) * pos_ratio,
                      avail / max(1, top_k))
        max_buy = max(1, top_k // 2) if market_block else top_k
        bought = 0
        for code, v in ranked:
            if code in positions:
                continue
            if v["amt"] < float(c["min_amount_yi"]):
                continue
            px = px_of(code)
            if px <= 0:
                continue
            lot = lot_size(code)
            shares = int(per_cap / (px * 1.0003) // lot) * lot
            if shares <= 0:
                continue
            amt = shares * px
            if amt > avail:
                continue
            stop_px = px * (1 - sl) if sl else 0.0
            tgt_px = px * (1 + tp) if tp else 0.0
            detail = [f"买入价 ¥{px:.2f}，{shares} 股（{lot} 股一手），约 ¥{amt/1e4:.1f} 万"]
            if sl:
                detail.append(
                    f"止损价 ¥{stop_px:.2f}，最多亏约 ¥{amt*sl:,.0f}")
            if tp:
                detail.append(f"止盈价 ¥{tgt_px:.2f}")
            detail.append(f"20日均成交额 {v['amt']:.1f} 亿元")

            dec.buys.append(Advice(
                action="buy", code=code, name=name_of(code), price=px,
                shares=shares, amount=amt,
                reason=f"入选优选：综合得分第 {v['rank']} 名",
                detail=detail, urgency="normal",
                stop_price=stop_px, target_price=tgt_px,
                rank=v["rank"], score=v["score"]))
            avail -= amt
            bought += 1
            if bought >= max_buy:
                break

    # ---------- 提示 ----------
    if not dec.is_trading_day:
        dec.warnings.append("今天不是交易日（周末），建议基于最近收盘数据，下个交易日执行。")
    if live and not quotes:
        dec.warnings.append("实时行情获取失败，价格使用最近收盘价，下单前请核对。")
    dec.warnings.append(
        "本策略基于量化模型，历史最大回撤可能超过 -30%，单只股票可能亏损超过 -50%。"
        "只用三年内不用的资金，不要借钱炒股。")

    dec.next_rebalance = panel.last_date
    return dec
