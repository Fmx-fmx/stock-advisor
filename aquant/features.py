"""因子工程：价量因子构造 + 每日横截面标准化 + 标签生成。

所有计算严格只用「当日及之前」的信息，避免未来函数：
    - 因子在第 t 日收盘后可得
    - 标签用 t+1..t+horizon 的收益
    - 信号在 t+1 日开盘执行（见 backtest.execute_at）
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .utils import LOG


FEATURE_PREFIX = "f_"


# --------------------------------------------------------------------------
# 基础因子
# --------------------------------------------------------------------------
def _rsi(close: pd.DataFrame, window: int) -> pd.DataFrame:
    diff = close.diff()
    gain = diff.clip(lower=0).ewm(alpha=1 / window, adjust=False).mean()
    loss = (-diff.clip(upper=0)).ewm(alpha=1 / window, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def build_features(panel: dict[str, pd.DataFrame], cfg: dict) -> pd.DataFrame:
    """返回长表 DataFrame：[date, code, f_*, ...]，已做横截面排名。"""
    fcfg = cfg.get("features", {})
    ma_windows = fcfg.get("ma_windows", [5, 10, 20, 60])
    mom_windows = fcfg.get("momentum_windows", [5, 10, 20, 60])
    vol_win = int(fcfg.get("volatility_window", 20))
    rsi_win = int(fcfg.get("rsi_window", 14))
    v_short = int(fcfg.get("volume_short", 5))
    v_long = int(fcfg.get("volume_long", 20))
    do_rank = bool(fcfg.get("cross_sectional_rank", True))

    close = panel["close"]
    open_ = panel.get("open", close)
    high = panel.get("high", close)
    low = panel.get("low", close)
    volume = panel.get("volume")
    amount = panel.get("amount")

    ret1 = close.pct_change(fill_method=None)
    feats: dict[str, pd.DataFrame] = {}

    # 1) 均线偏离度：价格相对 N 日均线的位置
    for w in ma_windows:
        ma = close.rolling(w, min_periods=max(2, w // 2)).mean()
        feats[f"ma_bias_{w}"] = close / ma - 1.0

    # 2) 均线多头排列强度
    if len(ma_windows) >= 2:
        short_ma = close.rolling(ma_windows[0], min_periods=2).mean()
        long_ma = close.rolling(ma_windows[-1], min_periods=2).mean()
        feats["ma_cross"] = short_ma / long_ma - 1.0

    # 3) 动量
    for w in mom_windows:
        feats[f"mom_{w}"] = close.pct_change(w, fill_method=None)

    # 4) 波动率与下行波动
    feats["volatility"] = ret1.rolling(vol_win, min_periods=vol_win // 2).std()
    downside = ret1.where(ret1 < 0, 0.0)
    feats["downside_vol"] = downside.rolling(vol_win, min_periods=vol_win // 2).std()

    # 5) 偏度 / 峰度
    feats["skew"] = ret1.rolling(vol_win, min_periods=vol_win // 2).skew()
    feats["kurt"] = ret1.rolling(vol_win, min_periods=vol_win // 2).kurt()

    # 6) RSI
    feats["rsi"] = _rsi(close, rsi_win)

    # 7) 相对强弱（相对全市场等权基准的超额）
    bench = ret1.mean(axis=1)
    cum_stock = (1 + ret1.fillna(0)).cumprod()
    cum_bench = (1 + bench.fillna(0)).cumprod()
    rs = cum_stock.div(cum_bench, axis=0)
    feats["rel_strength_20"] = rs / rs.shift(20) - 1.0
    feats["rel_strength_60"] = rs / rs.shift(60) - 1.0

    # 8) 量能
    if volume is not None:
        vs = volume.rolling(v_short, min_periods=2).mean()
        vl = volume.rolling(v_long, min_periods=v_long // 2).mean()
        feats["vol_ratio"] = vs / vl.replace(0, np.nan)
        feats["vol_trend"] = volume / vl.replace(0, np.nan) - 1.0
        feats["amt_log"] = np.log1p(amount) if amount is not None else np.log1p(volume)

    # 9) 换手强度（成交额 / 20 日均成交额）
    if amount is not None:
        amt_ma = amount.rolling(v_long, min_periods=v_long // 2).mean()
        feats["amt_ratio"] = amount / amt_ma.replace(0, np.nan)

    # 10) 价格位置：收盘在近 N 日高低区间中的位置
    for w in (20, 60):
        hi = high.rolling(w, min_periods=w // 2).max()
        lo = low.rolling(w, min_periods=w // 2).min()
        feats[f"pos_{w}"] = (close - lo) / (hi - lo).replace(0, np.nan)

    # 11) 振幅与跳空
    feats["amplitude"] = (high - low) / close.shift(1).replace(0, np.nan)
    feats["gap"] = open_ / close.shift(1).replace(0, np.nan) - 1.0

    # 12) 收益率自相关（短期反转 / 延续）
    feats["ret1"] = ret1
    for lag in (2, 3, 5):
        feats[f"ret_lag{lag}"] = ret1.shift(lag - 1)

    # 13) 距离 60 日新高的回撤
    rolling_max = close.rolling(60, min_periods=30).max()
    feats["drawdown_60"] = close / rolling_max - 1.0

    # ---- 横截面排名（每个交易日单独排名，消除市场整体水平差异）----
    if do_rank:
        ranked: dict[str, pd.DataFrame] = {}
        for name, df in feats.items():
            ranked[name] = df.rank(axis=1, pct=True)
        feats = ranked

    # ---- 拼成 (date, code) 长表 ----
    frames: list[pd.DataFrame] = []
    for name, df in feats.items():
        stacked = df.stack().rename(FEATURE_PREFIX + name)
        frames.append(stacked)

    if not frames:
        raise RuntimeError("没有生成任何因子")

    long_df = pd.concat(frames, axis=1)
    long_df.index.names = ["date", "code"]
    long_df = long_df.reset_index()

    # 去掉全空行（因子需要历史，早期数据不全）
    feat_cols = [c for c in long_df.columns if c.startswith(FEATURE_PREFIX)]
    long_df = long_df.dropna(subset=feat_cols, how="all")
    LOG.info("因子构建完成：%d 行 × %d 个因子", len(long_df), len(feat_cols))
    return long_df


def feature_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c.startswith(FEATURE_PREFIX)]


# --------------------------------------------------------------------------
# 标签
# --------------------------------------------------------------------------
def make_label(panel: dict[str, pd.DataFrame], cfg: dict) -> pd.DataFrame:
    """未来 horizon 日收益，长表 [date, code, fwd_ret, label]。"""
    horizon = int(cfg.get("label", {}).get("horizon", 5))
    mode = str(cfg.get("label", {}).get("mode", "binary")).lower()
    threshold = float(cfg.get("label", {}).get("threshold", 0.0))

    close = panel["close"]
    fwd = close.shift(-horizon) / close - 1.0

    out = fwd.stack().rename("fwd_ret").reset_index()
    out.columns = ["date", "code", "fwd_ret"]

    if mode == "binary":
        out["label"] = (out["fwd_ret"] > threshold).astype(int)
    elif mode == "rank":
        # 横截面：未来收益排在当日中位数以上为 1
        med = out.groupby("date")["fwd_ret"].transform("median")
        out["label"] = (out["fwd_ret"] > med).astype(int)
    else:  # return：回归
        out["label"] = out["fwd_ret"]

    out.loc[out["fwd_ret"].isna(), "label"] = np.nan
    LOG.info("标签完成：horizon=%d, mode=%s", horizon, mode)
    return out


def build_dataset(panel: dict[str, pd.DataFrame], cfg: dict) -> pd.DataFrame:
    """因子 + 标签合成训练用的长表。"""
    feats = build_features(panel, cfg)
    labels = make_label(panel, cfg)
    ds = feats.merge(labels, on=["date", "code"], how="inner")
    ds = ds.dropna(subset=feature_columns(ds) + ["label"])
    ds["label"] = ds["label"].astype(int)
    ds = ds.sort_values(["date", "code"]).reset_index(drop=True)
    LOG.info("数据集：%d 行，%d 个交易日（%s ~ %s），%d 只股票",
             len(ds), ds["date"].nunique(),
             ds["date"].min().date(), ds["date"].max().date(),
             ds["code"].nunique())
    return ds
