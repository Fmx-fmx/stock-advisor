"""策略层：把模型打分转成目标持仓权重。

        规则：每日按 score 降序排名，score >= min_score 才有资格买入，只取前 top_k 只；
    已有持仓若仍排在前 top_k + rank_buffer 内则保留（降低换手）；等权，单票不超过 max_weight。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .utils import LOG


def build_targets(
    scores: pd.DataFrame,
    rebalance_dates: list[pd.Timestamp],
    cfg: dict,
    current_holdings: set[str] | None = None,
) -> dict[pd.Timestamp, dict[str, float]]:
    """返回 {调仓日: {code: 目标权重}}。"""
    scfg = cfg.get("strategy", {})
    top_k = int(scfg.get("top_k", 10))
    buffer = int(scfg.get("rank_buffer", 3))
    max_weight = float(scfg.get("max_weight", 0.15))
    min_score = float(scfg.get("min_score", 0.5))

    by_date = {d: g for d, g in scores.groupby("date")}
    targets: dict[pd.Timestamp, dict[str, float]] = {}
    holdings = set(current_holdings or ())

    for d in rebalance_dates:
        g = by_date.get(d)
        if g is None or g.empty:
            continue
        g = g.sort_values("score", ascending=False).reset_index(drop=True)
        g["rank"] = range(1, len(g) + 1)

        # 候选：分数达标
        eligible = g[g["score"] >= min_score]

        # 缓冲：老持仓排名还在 top_k + buffer 内则保留，再补足到 top_k
        if buffer > 0 and holdings:
            keep = g[(g["code"].isin(holdings)) & (g["rank"] <= top_k + buffer)]
            kept = keep["code"].tolist()[:top_k]
            for code in eligible["code"].tolist():
                if len(kept) >= top_k:
                    break
                if code not in kept:
                    kept.append(code)
            picks = kept
        else:
            picks = eligible.head(top_k)["code"].tolist()

        # 仓位结构：max_weight 是单票上限，不能变成"总仓位上限"。
        # 若 top_k * max_weight < 1，说明持仓太集中会强制留现金，
        # 这里自动补足持仓数量到 n >= 1/max_weight，保证 100% 建仓。
        min_n = int(np.ceil(1.0 / max_weight)) if max_weight > 0 else 1
        for code in eligible["code"].tolist():
            if len(picks) >= min_n:
                break
            if code not in picks:
                picks.append(code)

        if not picks:
            continue

        w = 1.0 / len(picks)
        targets[d] = {c: w for c in picks}
        holdings = set(picks)

    LOG.info("目标组合生成：%d 个调仓日", len(targets))
    return targets


def allocation_plan(
    targets: dict[str, float],
    equity: float,
    prices: dict[str, float],
    holdings: dict[str, int],
    lot_fn,
    cash: float,
) -> tuple[list[tuple[str, str, int, float]], float]:
    """把目标权重翻译成具体买卖股数。

    返回 (orders, cash_after)，orders = [(code, side, shares, price)]
    """
    orders: list[tuple[str, str, int, float]] = []
    sell_proceeds = 0.0

    # 1) 先卖出不在目标里的持仓
    for code, shares in list(holdings.items()):
        if shares <= 0:
            continue
        if code not in targets:
            px = prices.get(code)
            if px and px > 0:
                orders.append((code, "sell", int(shares), float(px)))
                # 关键：清仓所得必须计入可用资金，否则会长期闲置大量现金
                sell_proceeds += int(shares) * float(px) * 0.998

    # 2) 计算目标市值与缺口
    desired: dict[str, int] = {}
    for code, weight in targets.items():
        px = prices.get(code)
        if not px or px <= 0:
            continue
        target_value = equity * weight
        lot = lot_fn(code)
        shares = int(target_value // (px * lot)) * lot
        desired[code] = max(0, shares)

    # 3) 卖出超配
    for code, want in desired.items():
        have = int(holdings.get(code, 0))
        if have > want:
            px = prices.get(code)
            if px and px > 0:
                delta = have - want
                lot = lot_fn(code)
                delta = (delta // lot) * lot
                if delta > 0:
                    orders.append((code, "sell", delta, float(px)))
                    sell_proceeds += delta * float(px) * 0.998

    # 4) 买入欠配（受现金约束）
    avail = max(0.0, cash + sell_proceeds) * 0.995
    buys: list[tuple[str, str, int, float]] = []
    for code, want in desired.items():
        have = int(holdings.get(code, 0))
        if want <= have:
            continue
        px = prices.get(code)
        if not px or px <= 0:
            continue
        lot = lot_fn(code)
        delta = want - have
        delta = (delta // lot) * lot
        while delta > 0 and delta * float(px) > avail:
            delta -= lot
        if delta > 0:
            buys.append((code, "buy", delta, float(px)))
            avail -= delta * float(px)

    orders.extend(buys)
    return orders, avail
