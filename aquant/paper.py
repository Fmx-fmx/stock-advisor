"""模拟盘：持久化账户 + 每日调仓。

三个动作：
    init      初始化模拟盘账户（写入 paper/account.json）
    signal    只出信号，不下单（看看今天模型想买什么）
    rebalance 按最新信号调仓，更新账户

账户文件结构（paper/account.json）：
    {
      "init_cash": 200000,
      "cash": 200000,
      "positions": {"600519": {"shares": 100, "cost": 1580.2}},
      "history": [{"date": "...", "equity": ..., "nav": ...}],
      "trades": [...]
    }
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .broker import Account, Broker, Position
from .strategy import allocation_plan
from .utils import LOG, ensure_dir, fmt_money, lot_size, normalize_code, resolve


def account_path(cfg: dict) -> Path:
    d = ensure_dir(cfg.get("paper", {}).get("dir", "paper"))
    return d / "account.json"


def init_account(cfg: dict, force: bool = False) -> dict:
    path = account_path(cfg)
    if path.exists() and not force:
        LOG.info("模拟盘账户已存在: %s（加 --force 可重置）", path)
        return load_account(cfg)
    cash = float(cfg.get("paper", {}).get("init_cash", 200000))
    state = {
        "init_cash": cash,
        "cash": cash,
        "positions": {},
        "history": [],
        "trades": [],
        "created": pd.Timestamp.now().isoformat(timespec="seconds"),
    }
    save_account(cfg, state)
    LOG.info("模拟盘账户已初始化：初始资金 %s", fmt_money(cash))
    return state


def load_account(cfg: dict) -> dict:
    path = account_path(cfg)
    if not path.exists():
        return init_account(cfg)
    return json.loads(path.read_text(encoding="utf-8"))


def save_account(cfg: dict, state: dict) -> None:
    path = account_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def state_to_account(state: dict) -> Account:
    acc = Account(cash=float(state["cash"]), init_cash=float(state["init_cash"]))
    for code, info in state.get("positions", {}).items():
        shares = int(info.get("shares", 0))
        if shares > 0:
            acc.positions[code] = Position(
                code=code, shares=shares, cost=float(info.get("cost", 0.0)),
                available=shares,
            )
    return acc


def account_to_state(acc: Account, state: dict) -> dict:
    state["cash"] = round(acc.cash, 2)
    state["positions"] = {
        c: {"shares": p.shares, "cost": round(p.cost, 4)}
        for c, p in acc.positions.items() if p.shares > 0
    }
    new_trades = []
    for t in acc.trades:
        new_trades.append({
            "date": pd.Timestamp(t["date"]).strftime("%Y-%m-%d"),
            "code": t["code"], "side": t["side"], "shares": int(t["shares"]),
            "price": float(t["price"]), "amount": float(t["amount"]),
            "fee": float(t["fee"]),
        })
    state["trades"] = (state.get("trades", []) + new_trades)[-2000:]
    acc.trades.clear()
    return state


def latest_signal(panel: dict[str, pd.DataFrame], scores: pd.DataFrame,
                  cfg: dict) -> tuple[pd.DataFrame, pd.Timestamp]:
    """取最后一个有信号的交易日。"""
    last = pd.Timestamp(scores["date"].max())
    snap = scores[scores["date"] == last].sort_values("score", ascending=False)
    top_k = int(cfg.get("strategy", {}).get("top_k", 10))
    return snap.head(top_k).reset_index(drop=True), last


def rebalance(cfg: dict, panel: dict[str, pd.DataFrame], scores: pd.DataFrame,
              dry_run: bool = False) -> dict:
    state = load_account(cfg)
    acc = state_to_account(state)

    snap, signal_date = latest_signal(panel, scores, cfg)
    close_px = panel["close"]
    # 用最新可用收盘价估值
    tradable = [d for d in close_px.index if d >= signal_date]
    px_date = tradable[0] if tradable else close_px.index[-1]
    px = {c: float(v) for c, v in close_px.loc[px_date].dropna().items() if v > 0}

    equity = acc.equity(px)
    LOG.info("信号日 %s ｜ 估值日 %s ｜ 账户净值 %s",
             signal_date.date(), pd.Timestamp(px_date).date(), fmt_money(equity))

    # 当前模型推荐
    print("\n模型推荐（前 %d）：" % len(snap))
    for i, r in snap.iterrows():
        held = " ★持仓" if r["code"] in acc.positions else ""
        print(f"  {i + 1:2d}. {r['code']}  评分 {r['score']:.4f}{held}")

    min_score = float(cfg.get("strategy", {}).get("min_score", 0.5))
    weights = {
        str(r.code): 1.0 / len(snap) for r in snap.itertuples()
        if float(r.score) >= min_score
    }
    if not weights:
        LOG.warning("没有股票达到评分门槛 %.2f，今日不调仓", min_score)
        return state

    orders, _ = allocation_plan(weights, equity, px, acc.holdings(), lot_size, acc.cash)

    if dry_run:
        if not orders:
            LOG.info("dry-run：当前持仓已符合目标，无需调仓")
            return state
        print("\ndry-run 下单计划：")
        for code, side, shares, price in orders:
            act = "买入" if side == "buy" else "卖出"
            print(f"  {act} {code} {shares} 股 @ {price:.2f}  "
                  f"约 {shares * price:,.0f} 元")
        LOG.info("dry-run：以上 %d 笔不会真正下单", len(orders))
        return state

    if not orders:
        LOG.info("当前持仓已符合目标，无需调仓")
        return state

    broker = Broker(acc, cfg.get("backtest", {}))
    prev_close = close_px.shift(1).loc[px_date] if px_date in close_px.index else None
    prev = ({c: float(prev_close.get(c)) for c in px} if prev_close is not None else {})

    exec_date = pd.Timestamp(px_date)
    n_buy = n_sell = 0
    print("\n模拟成交：")
    for code, side, shares, price in orders:
        pc = prev.get(code, price)
        ok = (broker.sell(code, shares, price, exec_date, pc, allow_limit=True)
              if side == "sell"
              else broker.buy(code, shares, price, exec_date, pc, allow_limit=True))
        if ok:
            n_buy += side == "buy"
            n_sell += side == "sell"
            act = "买入" if side == "buy" else "卖出"
            print(f"  {act} {code} {shares} 股 @ {price:.2f}")

    state = account_to_state(acc, state)
    new_equity = acc.equity(px)
    state["history"] = state.get("history", []) + [{
        "date": pd.Timestamp(px_date).strftime("%Y-%m-%d"),
        "equity": round(new_equity, 2),
        "nav": round(new_equity / float(state["init_cash"]), 6),
        "cash": round(acc.cash, 2),
        "n_positions": len(acc.holdings()),
    }]
    save_account(cfg, state)

    LOG.info("调仓完成：买入 %d 笔，卖出 %d 笔", n_buy, n_sell)
    LOG.info("期末：现金 %s，总资产 %s，累计 %+.2f%%",
             fmt_money(acc.cash), fmt_money(new_equity),
             (new_equity / float(state["init_cash"]) - 1) * 100)
    return state


def show_account(cfg: dict, panel: dict[str, pd.DataFrame] | None = None) -> None:
    state = load_account(cfg)
    init = float(state["init_cash"])
    positions = state.get("positions", {})

    px: dict[str, float] = {}
    if panel is not None:
        close = panel["close"]
        last = close.index[-1]
        px = {c: float(v) for c, v in close.loc[last].dropna().items() if v > 0}

    mv = 0.0
    print("\n" + "=" * 58)
    print("  模 拟 盘 账 户")
    print("=" * 58)
    print(f"  初始资金   {fmt_money(init)}")
    print(f"  现金       {fmt_money(state['cash'])}")
    if positions:
        print("-" * 58)
        print(f"  {'代码':<8}{'股数':>8}{'成本':>10}{'现价':>10}{'市值':>12}{'盈亏':>10}")
        for code, info in sorted(positions.items()):
            shares = int(info["shares"])
            cost = float(info["cost"])
            price = px.get(code, cost)
            value = shares * price
            pnl = (price - cost) * shares
            mv += value
            print(f"  {code:<8}{shares:>8,}{cost:>10.2f}{price:>10.2f}"
                  f"{value:>12,.0f}{pnl:>+10,.0f}")
    total = state["cash"] + mv
    print("-" * 58)
    print(f"  持仓市值   {fmt_money(mv)}")
    print(f"  总资产     {fmt_money(total)}")
    print(f"  累计收益   {(total / init - 1) * 100:+.2f}%")
    print(f"  交易笔数   {len(state.get('trades', []))}")
    print("=" * 58)
    hist = state.get("history", [])
    if hist:
        print("\n  最近调仓记录：")
        for h in hist[-8:]:
            print(f"    {h['date']}  净值 {h['nav']:.4f}  资产 {fmt_money(h['equity'])}"
                  f"  持仓 {h['n_positions']} 只")
    print()
