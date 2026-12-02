"""撮合层：A股交易规则模拟。

实现的真实规则：
    * T+1：当日买入的股票次日才能卖
    * 整手：主板/创业板 100 股整数倍，科创板 200 股起
    * 涨跌停：开盘涨停不能买，开盘跌停不能卖（简化判定）
    * 费用：佣金（含最低 5 元）、印花税（卖出）、过户费、滑点
    * 停牌：当日无成交数据则跳过
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .utils import LOG, lot_size, price_limit_pct


@dataclass
class Position:
    code: str
    shares: int = 0
    cost: float = 0.0          # 摊薄成本价
    available: int = 0         # 可卖数量（T+1）
    last_buy_date: pd.Timestamp | None = None

    @property
    def market_value_cache(self) -> float:
        return self.shares * self.cost


@dataclass
class Account:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    trades: list[dict] = field(default_factory=list)
    init_cash: float = 0.0

    def __post_init__(self) -> None:
        if self.init_cash <= 0:
            self.init_cash = self.cash

    # ---------------- 估值 ----------------
    def market_value(self, prices: dict[str, float]) -> float:
        mv = 0.0
        for code, pos in self.positions.items():
            if pos.shares <= 0:
                continue
            px = prices.get(code)
            mv += pos.shares * (px if px and px > 0 else pos.cost)
        return mv

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + self.market_value(prices)

    def holdings(self) -> dict[str, int]:
        return {c: p.shares for c, p in self.positions.items() if p.shares > 0}

    # ---------------- T+1 解锁 ----------------
    def settle(self, today: pd.Timestamp) -> None:
        """每日开盘前调用：把非当日买入的持仓全部置为可卖。"""
        for pos in self.positions.values():
            if pos.last_buy_date is None or pos.last_buy_date < today:
                pos.available = pos.shares


class Broker:
    """模拟券商。prices 为当日撮合价（开盘价），prev_close 用于涨跌停判定。"""

    def __init__(self, account: Account, bt_cfg: dict):
        self.acc = account
        self.commission_rate = float(bt_cfg.get("commission_rate", 0.00025))
        self.commission_min = float(bt_cfg.get("commission_min", 5.0))
        self.stamp_duty = float(bt_cfg.get("stamp_duty", 0.0005))
        self.transfer_fee = float(bt_cfg.get("transfer_fee", 0.00001))
        self.slippage = float(bt_cfg.get("slippage", 0.001))

    # ---------------- 费用 ----------------
    def fees(self, amount: float, side: str) -> float:
        commission = max(amount * self.commission_rate, self.commission_min)
        transfer = amount * self.transfer_fee
        stamp = amount * self.stamp_duty if side == "sell" else 0.0
        return commission + transfer + stamp

    # ---------------- 交易限制 ----------------
    @staticmethod
    def blocked(code: str, side: str, open_px: float, prev_close: float) -> bool:
        if not prev_close or prev_close <= 0 or not open_px or open_px <= 0:
            return True
        lim = price_limit_pct(code)
        up = prev_close * (1 + lim)
        down = prev_close * (1 - lim)
        eps = 0.0001
        if side == "buy" and open_px >= up * (1 - eps):
            return True   # 一字/开盘涨停，买不到
        if side == "sell" and open_px <= down * (1 + eps):
            return True   # 开盘跌停，卖不掉
        return False

    # ---------------- 成交 ----------------
    def buy(
        self, code: str, shares: int, price: float, date: pd.Timestamp,
        prev_close: float, allow_limit: bool = False,
    ) -> bool:
        if shares <= 0:
            return False
        if not allow_limit and self.blocked(code, "buy", price, prev_close):
            return False
        lot = lot_size(code)
        shares = (shares // lot) * lot
        if shares <= 0:
            return False

        exec_px = price * (1 + self.slippage)
        amount = exec_px * shares
        fee = self.fees(amount, "buy")
        if amount + fee > self.acc.cash + 1e-6:
            # 按可用资金缩减到整手（用含费用后的净额反推，避免买不到一手）
            budget = self.acc.cash / (1 + self.commission_rate + self.transfer_fee)
            max_shares = int(budget / exec_px)
            max_shares = (max_shares // lot) * lot
            while max_shares > 0:
                amt = max_shares * exec_px
                if amt + self.fees(amt, "buy") <= self.acc.cash + 1e-6:
                    break
                max_shares -= lot
            if max_shares <= 0:
                return False
            shares = max_shares
            amount = exec_px * shares
            fee = self.fees(amount, "buy")

        self.acc.cash -= amount + fee
        pos = self.acc.positions.get(code) or Position(code=code)
        new_shares = pos.shares + shares
        pos.cost = (pos.cost * pos.shares + amount + fee) / new_shares
        pos.shares = new_shares
        pos.last_buy_date = date
        self.acc.positions[code] = pos
        self.acc.trades.append({
            "date": date, "code": code, "side": "buy", "shares": shares,
            "price": round(exec_px, 3), "amount": round(amount, 2), "fee": round(fee, 2),
        })
        return True

    def sell(
        self, code: str, shares: int, price: float, date: pd.Timestamp,
        prev_close: float, allow_limit: bool = False,
    ) -> bool:
        pos = self.acc.positions.get(code)
        if pos is None or pos.shares <= 0:
            return False
        if not allow_limit and self.blocked(code, "sell", price, prev_close):
            return False
        lot = lot_size(code)
        shares = min(int(shares), pos.shares, pos.available)
        if code.startswith(("688",)):
            shares = (shares // lot) * lot if shares >= lot else shares
        else:
            shares = (shares // lot) * lot
        if shares <= 0:
            return False

        exec_px = price * (1 - self.slippage)
        amount = exec_px * shares
        fee = self.fees(amount, "sell")
        self.acc.cash += amount - fee
        pos.shares -= shares
        pos.available = max(0, pos.available - shares)
        if pos.shares <= 0:
            self.acc.positions.pop(code, None)
        self.acc.trades.append({
            "date": date, "code": code, "side": "sell", "shares": shares,
            "price": round(exec_px, 3), "amount": round(amount, 2), "fee": round(fee, 2),
        })
        return True
