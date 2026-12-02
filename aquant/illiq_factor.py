"""illiq 策略模块：Amihud 非流动性因子选股。

为什么用它：
    9 个候选因子中，只有 illiq 在样本内、样本外、随机对照三层检验中全部通过。
    LightGBM 模型（29 个因子、AUC 0.508）在零成本下有 alpha，但被换手成本吃光，
    样本外 0/72 组参数跑赢基准；illiq 单因子简单、换手低、成本可控。

因子定义：
    illiq_i,t = mean( |r_i,d| / amount_i,d , 过去 W 日 )
    值越大 = 单位成交额引起的价格波动越大 = 流动性越差 = 流动性溢价越高

交易规则：
    每 R 个交易日调仓，选 illiq 排名最高的 K 只（横截面百分位），等权持有。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .utils import LOG


def build_illiq_scores(panel: dict, window: int = 20) -> pd.DataFrame:
    """计算 illiq 因子并转成横截面百分位分数（越高越不流动）。

    返回长表 [date, code, score]。
    严格无未来函数：rolling 只用当日及之前的数据。
    """
    close = panel["close"]
    amount = panel["amount"]

    ret = close.pct_change()
    illiq = (
        ret.abs() / amount.replace(0, np.nan)
    ).rolling(window, min_periods=max(5, window // 2)).mean()

    long = illiq.stack().rename("score").reset_index()
    long.columns = ["date", "code", "score"]
    long = long.dropna(subset=["score"])
    long = long[np.isfinite(long["score"])]

    # 每日横截面百分位排名，消除量纲差异
    long["score"] = long.groupby("date")["score"].rank(pct=True)

    LOG.info("illiq 因子：%d 行，%d 个交易日，%d 只股票",
             len(long), long["date"].nunique(), long["code"].nunique())
    return long


def build_scores(panel: dict, cfg: dict) -> pd.DataFrame:
    """按 config 里的 strategy.factor 分派因子。"""
    scfg = cfg.get("strategy", {})
    name = str(scfg.get("factor", "illiq")).lower()
    window = int(scfg.get("illiq_window", 20))

    if name == "illiq":
        return build_illiq_scores(panel, window)
    raise ValueError(f"未知因子：{name}（目前支持 illiq）")
