"""风控叠加测试：能不能在不牺牲收益的前提下压低回撤。

散户退出策略（止损、跌破均线就跑）已经证明是负贡献：
    跌破MA20就卖  样本外 -0.7%  vs 基线 +93.4%
原因是 illiq 选的就是高波动小盘股，它们天天穿越均线，频繁交易被手续费和来回打脸吃干。

所以换个方向：不动个股，只在「市场整体极端」时降仓位。
测试三类：
    1. 持仓数（分散度）
    2. 波动率目标（按波动倒数分配权重）
    3. 极端风控（等权指数从高点回撤超阈值才减仓）
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from aquant.utils import LOG, load_config, resolve, setup_logging

SPLIT = pd.Timestamp("2024-01-01")


def clean(panel: dict) -> dict:
    close = panel["close"]
    ret = close.pct_change()
    drop = close.columns[((ret.abs() > 0.31).sum() > 0) | ((close < 1.0).sum() > 0)].tolist()
    if drop:
        LOG.warning("剔除 %d 只: %s", len(drop), ", ".join(drop))
    return {k: (v.drop(columns=drop, errors="ignore") if isinstance(v, pd.DataFrame) else v)
            for k, v in panel.items()}


def build(panel: dict, w: int = 20) -> pd.DataFrame:
    ret = panel["close"].pct_change()
    il = (ret.abs() / panel["amount"].replace(0, np.nan)).rolling(w, min_periods=max(5, w // 2)).mean()
    s = il.stack().rename("score").reset_index()
    s.columns = ["date", "code", "score"]
    s = s.dropna(subset=["score"])
    s["score"] = s.groupby("date")["score"].rank(pct=True)
    return s


def metrics(eq: pd.Series, init: float) -> dict:
    nav = eq / init
    r = nav.pct_change().dropna()
    years = len(nav) / 252
    total = nav.iloc[-1] - 1
    ann = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else -1
    vol = r.std() * np.sqrt(252) if len(r) > 1 else 0
    sharpe = (ann - 0.02) / vol if vol > 0 else 0
    dd = (nav / nav.cummax() - 1).min()
    # 卡玛
    calmar = ann / abs(dd) if dd < 0 else 0
    return {"total": total, "ann": ann, "sharpe": sharpe, "mdd": dd,
            "vol": vol, "calmar": calmar, "nav": nav}


def run(panel, scores, *, k=10, rebal=20, buffer=3, cash=1_000_000.0,
        vol_target=None, dd_guard=None, dd_scale=0.5, start=None, end=None):
    """vol_target: 波动率目标（年化），按个股波动倒数定权
    dd_guard: 等权指数从高点回撤超过该阈值，仓位降至 dd_scale
    """
    o, h, l, c = panel["open"], panel["high"], panel["low"], panel["close"]
    dates = c.index
    d0 = pd.Timestamp(start) if start else dates[0]
    d1 = pd.Timestamp(end) if end else dates[-1]
    bars = [d for d in dates if d0 <= d <= d1]

    # 等权指数（用于 dd_guard）
    ew = (1 + c.pct_change().mean(axis=1).fillna(0)).cumprod()
    ew_dd = ew / ew.cummax() - 1

    # 个股 20 日波动
    vol20 = c.pct_change().rolling(20, min_periods=10).std() * np.sqrt(252)

    sc = {d: g.set_index("code")["score"] for d, g in scores.groupby("date")}
    pos: dict[str, dict] = {}
    cash_left = cash
    curve = []
    n_trades = 0

    for dt in bars:
        day = dates.get_loc(dt)
        eq_now = cash_left + sum(
            p["shares"] * (c.at[dt, code] if pd.notna(c.at[dt, code]) else p["cost"])
            for code, p in pos.items())

        expo = 1.0
        if dd_guard is not None and ew_dd[dt] < -dd_guard:
            expo = dd_scale

        if day % rebal == 0 and dt in sc:
            s = sc[dt].sort_values(ascending=False)
            keep = set(s.index[: k + buffer])
            for code in list(pos):
                if code in keep:
                    continue
                px = o.at[dt, code]
                if pd.notna(px):
                    v = px * (1 - 0.001) * pos[code]["shares"]
                    cash_left += v * (1 - 0.00026 - 0.0005)
                    n_trades += 1
                    del pos[code]

            top = [x for x in s.index[:k] if x not in pos]
            slots = max(0, k - len(pos))
            top = top[:slots]
            if top:
                # 目标总市值
                tradable = [x for x in s.index[:k]
                            if pd.notna(o.at[dt, x]) and o.at[dt, x] > 0]
                if not tradable:
                    continue
                target_mv = eq_now * expo
                # 权重
                if vol_target:
                    iv = {}
                    for x in tradable:
                        v = vol20.at[dt, x]
                        iv[x] = 1.0 / max(float(v), 0.10) if pd.notna(v) else 1.0 / 0.35
                    tot = sum(iv[x] for x in tradable)
                    w = {x: iv[x] / tot for x in tradable}
                else:
                    w = {x: 1.0 / k for x in tradable}

                # 已有持仓的目标市值
                cur_mv = sum(
                    pos[x]["shares"] * o.at[dt, x]
                    for x in pos if pd.notna(o.at[dt, x]))
                budget = max(0.0, target_mv - cur_mv)
                if budget > 500:
                    buys = [x for x in top if x in w]
                    tot_w = sum(w[x] for x in buys) or 1.0
                    for x in buys:
                        px = o.at[dt, x]
                        if pd.isna(px) or px <= 0:
                            continue
                        b = budget * (w[x] / tot_w)
                        lot = 200 if x.startswith("688") else 100
                        px_s = px * 1.001
                        sh = int(b / (px_s * 1.00026) // lot) * lot
                        while sh > 0:
                            cost = px_s * sh * (1 + 0.00026) + 5
                            if cost <= cash_left:
                                break
                            sh -= lot
                        if sh <= 0:
                            continue
                        cash_left -= px_s * sh * (1 + 0.00026) + 5
                        pos[x] = {"shares": sh, "cost": px_s}
                        n_trades += 1

        eq_now = cash_left + sum(
            p["shares"] * (c.at[dt, code] if pd.notna(c.at[dt, code]) else p["cost"])
            for code, p in pos.items())
        curve.append((dt, eq_now))

    eq = pd.Series([v for _, v in curve], index=[d for d, _ in curve])
    m = metrics(eq, cash)
    m["n_trades"] = n_trades
    return m


def show(name, m, base=None):
    d = f"  {(m['total'] - base['total']) * 100:+6.1f}pp" if base else ""
    print(f"  {name:<30}{m['total'] * 100:>9.1f}%{m['ann'] * 100:>8.1f}%"
          f"{m['sharpe']:>7.2f}{m['mdd'] * 100:>9.1f}%{m['calmar']:>7.2f}{d}")


def main() -> int:
    setup_logging("ERROR")
    cfg = load_config("config.yaml")
    d = resolve(cfg["data"]["cache_dir"]) / "panel"
    panel = clean({f.stem: pd.read_parquet(f) for f in d.glob("*.parquet")})
    scores = build(panel)
    print(f"\n  股票池 {len(panel['close'].columns)} 只\n")

    hdr = (f"  {'方案':<30}{'累计':>10}{'年化':>9}{'夏普':>8}"
           f"{'回撤':>10}{'卡玛':>7}{'对比':>10}")
    sep = "  " + "-" * 84

    for label, (st, en) in (("【全样本】", (None, None)),
                            ("【样本外 2024 起】", (SPLIT, None))):
        print(label)
        print(hdr)
        print(sep)
        base = run(panel, scores, k=10, start=st, end=en)
        show("A 基线 k=10 等权", base)
        print(sep)

        print("  — 持仓数（分散度）—")
        for k in (10, 15, 20, 30, 40):
            m = run(panel, scores, k=k, start=st, end=en)
            show(f"  k={k}", m, base)
        print(sep)

        print("  — 极端风控：等权指数回撤超阈值才减半 —")
        for g in (0.08, 0.10, 0.12, 0.15, 0.20):
            m = run(panel, scores, k=10, dd_guard=g, dd_scale=0.5, start=st, end=en)
            show(f"  回撤>{g * 100:.0f}% 降至5成", m, base)
        print(sep)

        print("  — 极端风控 + 分散 —")
        for k, g in ((20, 0.10), (20, 0.12), (20, 0.15), (30, 0.12)):
            m = run(panel, scores, k=k, dd_guard=g, dd_scale=0.5, start=st, end=en)
            show(f"  k={k} 回撤>{g * 100:.0f}%减半", m, base)
        print(sep)

        print("  — 波动率目标 —")
        for vt in (0.15, 0.20, 0.25):
            m = run(panel, scores, k=10, vol_target=vt, start=st, end=en)
            show(f"  目标波动 {vt * 100:.0f}%", m, base)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
