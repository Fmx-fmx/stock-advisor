"""回测引擎：把打分、选股、撮合、净值计算串起来。

时间线（避免未来函数）：
    T 日收盘后 → 用截至 T 的数据算因子、打分
    T+1 日开盘 → 按 T 的目标权重成交
    每日收盘 → 用收盘价给净值估值
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .broker import Account, Broker
from .strategy import allocation_plan, build_targets
from .utils import LOG, Timer, fmt_money, lot_size


@dataclass
class BacktestResult:
    equity: pd.DataFrame = field(default_factory=pd.DataFrame)
    trades: pd.DataFrame = field(default_factory=pd.DataFrame)
    positions: pd.DataFrame = field(default_factory=pd.DataFrame)
    targets: dict[pd.Timestamp, dict[str, float]] = field(default_factory=dict)

    @property
    def metrics(self) -> dict[str, float]:
        return compute_metrics(self.equity)


# --------------------------------------------------------------------------
# 绩效指标
# --------------------------------------------------------------------------
def compute_metrics(equity: pd.DataFrame, periods_per_year: int = 244) -> dict[str, float]:
    if equity is None or equity.empty or "nav" not in equity:
        return {}
    nav = equity["nav"].astype(float).dropna()
    if len(nav) < 2:
        return {}

    ret = nav.pct_change().dropna()
    total = nav.iloc[-1] / nav.iloc[0] - 1.0
    years = len(nav) / periods_per_year
    cagr = (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1 if years > 0 else np.nan
    vol = ret.std() * np.sqrt(periods_per_year) if len(ret) > 1 else np.nan
    sharpe = (ret.mean() * periods_per_year) / vol if vol and vol > 1e-9 else np.nan

    peak = nav.cummax()
    dd = nav / peak - 1.0
    mdd = float(dd.min()) if len(dd) else np.nan

    downside = ret[ret < 0]
    dvol = downside.std() * np.sqrt(periods_per_year) if len(downside) > 1 else np.nan
    sortino = (ret.mean() * periods_per_year) / dvol if dvol and dvol > 1e-9 else np.nan

    wins = ret[ret > 0]
    losses = ret[ret < 0]
    win_rate = len(wins) / len(ret) if len(ret) else np.nan
    pl_ratio = (wins.mean() / abs(losses.mean())
                if len(wins) and len(losses) and losses.mean() != 0 else np.nan)
    calmar = cagr / abs(mdd) if mdd and mdd < -1e-9 else np.nan

    return {
        "累计收益": total,
        "年化收益": cagr,
        "年化波动": vol,
        "夏普比率": sharpe,
        "索提诺比率": sortino,
        "最大回撤": mdd,
        "卡玛比率": calmar,
        "日胜率": win_rate,
        "盈亏比": pl_ratio,
        "交易日数": float(len(nav)),
    }


def benchmark_curve(panel: dict[str, pd.DataFrame], dates: list[pd.Timestamp]) -> pd.Series:
    """等权买入持有基准（全股票池每日再平衡到等权）。"""
    close = panel["close"].reindex(dates).ffill()
    ret = close.pct_change(fill_method=None)
    bench = ret.mean(axis=1).fillna(0.0)
    return (1 + bench).cumprod()


# --------------------------------------------------------------------------
# 回测主循环
# --------------------------------------------------------------------------
def run_backtest(
    scores: pd.DataFrame,
    panel: dict[str, pd.DataFrame],
    cfg: dict,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
) -> BacktestResult:
    bt = cfg.get("backtest", {})
    init_cash = float(bt.get("init_cash", 1_000_000))
    rebal_days = max(1, int(cfg.get("strategy", {}).get("rebalance_days", 5)))
    exec_at = str(bt.get("execute_at", "open")).lower()
    stop_loss = cfg.get("strategy", {}).get("stop_loss")
    stop_loss = float(stop_loss) if stop_loss is not None else None

    open_px = panel["open"]
    close_px = panel["close"]

    dates = sorted(set(scores["date"]))
    if start is not None:
        dates = [d for d in dates if d >= start]
    if end is not None:
        dates = [d for d in dates if d <= end]
    if not dates:
        raise RuntimeError("回测区间内没有可用信号")

    all_days = sorted(close_px.index)
    day_pos = {d: i for i, d in enumerate(all_days)}

    acc = Account(cash=init_cash, init_cash=init_cash)
    broker = Broker(acc, bt)

    # 调仓日：每 rebal_days 个交易日一次
    rebal_dates = dates[::rebal_days]
    targets = build_targets(scores[scores["date"].isin(dates)], rebal_dates, cfg)

    nav_rows: list[dict] = []
    pos_rows: list[dict] = []
    pending: dict[str, float] | None = None
    pending_date: pd.Timestamp | None = None
    # 灾难止损：收盘跌破止损线，次日开盘卖出（T+1 可卖，不留未来函数）
    stop_queue: list[str] = []

    with Timer("回测执行"):
        for d in dates:
            # ---------- 0) 开盘：先执行止损 ----------
            if stop_queue:
                acc.settle(d)
                px_open = open_px.loc[d] if d in open_px.index else pd.Series(dtype=float)
                prev_close = close_px.shift(1).loc[d] if d in close_px.index else None
                for code in stop_queue:
                    if code not in acc.positions:
                        continue
                    px = px_open.get(code, np.nan)
                    if pd.isna(px) or px <= 0:
                        continue
                    pc = (float(prev_close.get(code, px))
                          if prev_close is not None else float(px))
                    pos = acc.positions[code]
                    broker.sell(code, pos.shares, float(px), d, pc)
                    LOG.debug("%s 止损卖出 %s", d.date(), code)
                stop_queue = []

            # ---------- 1) 开盘：执行上一日生成的订单 ----------
            if pending is not None and pending_date is not None and d > pending_date:
                acc.settle(d)
                px_open = open_px.loc[d] if d in open_px.index else pd.Series(dtype=float)
                px_close_prev = close_px.shift(1).loc[d] if d in close_px.index else None
                prices = {c: float(v) for c, v in px_open.dropna().items() if v > 0}
                prev = ({c: float(px_close_prev.get(c, np.nan)) for c in prices}
                        if px_close_prev is not None else {})
                eq = acc.equity({c: prices.get(c) or acc.positions[c].cost for c in acc.positions}) if acc.positions else acc.cash

                orders, _ = allocation_plan(
                    pending, eq, prices, acc.holdings(), lot_size, acc.cash,
                )
                n_buy = n_sell = 0
                for code, side, shares, px in orders:
                    pc = prev.get(code, px)
                    if side == "sell":
                        n_sell += int(broker.sell(code, shares, px, d, pc))
                    else:
                        n_buy += int(broker.buy(code, shares, px, d, pc))
                LOG.debug("%s 调仓：买入 %d 笔，卖出 %d 笔", d.date(), n_buy, n_sell)
                pending = None

            # ---------- 2) 收盘：估值 ----------
            px_close = close_px.loc[d] if d in close_px.index else pd.Series(dtype=float)
            mv_prices = {c: float(v) for c, v in px_close.dropna().items() if v > 0}
            equity = acc.equity(mv_prices)
            nav_rows.append({
                "date": d,
                "equity": equity,
                "cash": acc.cash,
                "market_value": acc.market_value(mv_prices),
                "n_positions": len(acc.holdings()),
                "nav": equity / init_cash,
            })

            for code, pos in acc.positions.items():
                if pos.shares <= 0:
                    continue
                px = mv_prices.get(code, pos.cost)
                pos_rows.append({
                    "date": d, "code": code, "shares": pos.shares,
                    "price": px, "value": pos.shares * px, "cost": pos.cost,
                    "pnl": (px - pos.cost) * pos.shares,
                })

            # ---------- 2.5) 收盘后：判定止损（次日开盘执行）----------
            if stop_loss is not None:
                for code, pos in acc.positions.items():
                    if pos.shares <= 0 or pos.last_buy_date >= d:
                        continue        # T+1：当天买的不判
                    px = px_close.get(code, np.nan)
                    if pd.isna(px) or pos.cost <= 0:
                        continue
                    if px / pos.cost - 1 <= stop_loss:
                        stop_queue.append(code)

            # ---------- 3) 收盘后：生成明日订单 ----------
            if d in targets:
                pending = targets[d]
                pending_date = d

    equity_df = pd.DataFrame(nav_rows).set_index("date")
    trades_df = pd.DataFrame(acc.trades)
    positions_df = pd.DataFrame(pos_rows)

    # 基准对齐
    bench = benchmark_curve(panel, list(equity_df.index))
    equity_df["benchmark"] = bench.values[: len(equity_df)] / bench.values[0]
    equity_df["excess"] = equity_df["nav"] / equity_df["benchmark"]

    result = BacktestResult(
        equity=equity_df, trades=trades_df,
        positions=positions_df, targets=targets,
    )

    m = result.metrics
    bench_ret = equity_df["benchmark"].iloc[-1] - 1
    LOG.info("回测完成：累计 %+.2f%%，年化 %+.2f%%，最大回撤 %.2f%%，夏普 %.2f",
             m.get("累计收益", 0) * 100, m.get("年化收益", 0) * 100,
             m.get("最大回撤", 0) * 100, m.get("夏普比率", np.nan))
    LOG.info("基准（等权持有）累计 %+.2f%%，超额 %+.2f%%",
             bench_ret * 100, (m.get("累计收益", 0) - bench_ret) * 100)
    LOG.info("成交 %d 笔，期末资产 %s", len(trades_df), fmt_money(equity_df["equity"].iloc[-1]))
    return result


def print_summary(result: BacktestResult, cfg: dict) -> None:
    m = result.metrics
    if not m:
        return
    eq = result.equity
    init = eq["equity"].iloc[0] / eq["nav"].iloc[0]
    print("\n" + "=" * 62)
    print("  回 测 结 果")
    print("=" * 62)
    print(f"  初始资金      {fmt_money(init)}")
    print(f"  期末资产      {fmt_money(eq['equity'].iloc[-1])}")
    print(f"  累计收益      {m['累计收益'] * 100:+.2f}%")
    print(f"  年化收益      {m['年化收益'] * 100:+.2f}%")
    print(f"  年化波动      {m['年化波动'] * 100:.2f}%")
    print(f"  夏普比率      {m['夏普比率']:.2f}")
    print(f"  索提诺比率    {m['索提诺比率']:.2f}")
    print(f"  最大回撤      {m['最大回撤'] * 100:.2f}%")
    print(f"  卡玛比率      {m['卡玛比率']:.2f}")
    print(f"  日胜率        {m['日胜率'] * 100:.1f}%")
    print(f"  盈亏比        {m['盈亏比']:.2f}")
    bench = eq["benchmark"].iloc[-1] - 1
    print("-" * 62)
    print(f"  基准收益      {bench * 100:+.2f}%   （等权持有全池）")
    print(f"  超额收益      {(m['累计收益'] - bench) * 100:+.2f}%")
    print(f"  交易笔数      {len(result.trades)}")
    print("=" * 62 + "\n")


def recent_trades(result: BacktestResult, n: int = 12) -> pd.DataFrame:
    if result.trades.empty:
        return result.trades
    return result.trades.tail(n)
