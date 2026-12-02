"""模型层：滚动训练（walk-forward）+ 打分。

关键点：
    * 训练集只用「标签已经完全兑现」的样本，即样本日期 d 满足 d + horizon <= 当前预测日 t
    * 每 retrain_every 个交易日重训一次，其余交易日复用模型打分
    * LightGBM 不可用时自动退回纯 numpy 逻辑回归，保证程序总能跑通
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .features import feature_columns
from .utils import LOG, ensure_dir


# --------------------------------------------------------------------------
# 评估指标
# --------------------------------------------------------------------------
def auc_score(y_true: np.ndarray, y_score: np.ndarray) -> float:
    """秩和法 AUC，避免依赖 sklearn。"""
    y_true = np.asarray(y_true, dtype=float)
    y_score = np.asarray(y_score, dtype=float)
    mask = np.isfinite(y_true) & np.isfinite(y_score)
    y_true, y_score = y_true[mask], y_score[mask]
    n_pos = float((y_true == 1).sum())
    n_neg = float((y_true == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    order = np.argsort(y_score, kind="mergesort")
    ranks = np.empty(len(y_score), dtype=float)
    ranks[order] = np.arange(1, len(y_score) + 1, dtype=float)
    # 处理并列
    sorted_scores = y_score[order]
    i = 0
    while i < len(sorted_scores):
        j = i
        while j + 1 < len(sorted_scores) and sorted_scores[j + 1] == sorted_scores[i]:
            j += 1
        if j > i:
            avg = (i + j + 2) / 2.0
            ranks[order[i:j + 1]] = avg
        i = j + 1
    return float((ranks[y_true == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def ic_score(y_true: np.ndarray, y_score: np.ndarray) -> float:
    """Pearson 相关系数（信息系数）。"""
    y_true = np.asarray(y_true, dtype=float)
    y_score = np.asarray(y_score, dtype=float)
    mask = np.isfinite(y_true) & np.isfinite(y_score)
    if mask.sum() < 10:
        return float("nan")
    a, b = y_true[mask], y_score[mask]
    if a.std() < 1e-12 or b.std() < 1e-12:
        return float("nan")
    return float(np.corrcoef(a, b)[0, 1])


# --------------------------------------------------------------------------
# 兜底模型：纯 numpy 逻辑回归（标准化 + L2）
# --------------------------------------------------------------------------
class NumpyLogit:
    def __init__(self, l2: float = 1.0, lr: float = 0.1, epochs: int = 300):
        self.l2 = l2
        self.lr = lr
        self.epochs = epochs
        self.w: np.ndarray | None = None
        self.b: float = 0.0
        self.mu: np.ndarray | None = None
        self.sd: np.ndarray | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> "NumpyLogit":
        X = np.nan_to_num(X.astype(float), nan=0.5)
        self.mu = X.mean(axis=0)
        self.sd = X.std(axis=0)
        self.sd[self.sd < 1e-9] = 1.0
        Z = (X - self.mu) / self.sd
        n, d = Z.shape
        self.w = np.zeros(d)
        self.b = 0.0
        for _ in range(self.epochs):
            logits = Z @ self.w + self.b
            p = 1.0 / (1.0 + np.exp(-np.clip(logits, -30, 30)))
            err = p - y
            grad_w = Z.T @ err / n + self.l2 * self.w / n
            grad_b = err.mean()
            self.w -= self.lr * grad_w
            self.b -= self.lr * grad_b
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.w is not None and self.mu is not None and self.sd is not None
        X = np.nan_to_num(X.astype(float), nan=0.5)
        Z = (X - self.mu) / self.sd
        logits = Z @ self.w + self.b
        return 1.0 / (1.0 + np.exp(-np.clip(logits, -30, 30)))


# --------------------------------------------------------------------------
# LightGBM 可用性探测（缺 VC 运行库时只提示一次）
# --------------------------------------------------------------------------
_LGB_STATE: dict[str, object] = {"ok": None, "reason": ""}


def lgb_available() -> bool:
    """探测 LightGBM 是否能加载，结果缓存，只告警一次。"""
    if _LGB_STATE["ok"] is not None:
        return bool(_LGB_STATE["ok"])
    try:
        import lightgbm  # noqa: F401, PLC0415
        _LGB_STATE["ok"] = True
        return True
    except Exception as exc:  # noqa: BLE001
        _mark_lgb_broken(exc)
        return False


def _mark_lgb_broken(exc: BaseException) -> None:
    if _LGB_STATE["ok"] is False:
        return
    _LGB_STATE["ok"] = False
    reason = str(exc)[:160]
    _LGB_STATE["reason"] = reason
    LOG.warning("LightGBM 不可用，全程改用内置逻辑回归模型（结果依然有效）")
    LOG.warning("  原因: %s", reason)
    low = reason.lower()
    if "scikit-learn" in low or "sklearn" in low:
        LOG.warning("  修复: pip install scikit-learn")
    elif "dll" in low or "module" in low:
        LOG.warning("  修复: pip install msvc-runtime   （Windows 缺 VC 运行库）")
    else:
        LOG.warning("  修复: pip install -U lightgbm scikit-learn")


# --------------------------------------------------------------------------
# 模型包装
# --------------------------------------------------------------------------
@dataclass
class ModelWrapper:
    cfg: dict
    kind: str = "lightgbm"
    model: object | None = None
    feat_cols: list[str] = field(default_factory=list)

    def fit(self, X: pd.DataFrame, y: pd.Series) -> "ModelWrapper":
        self.feat_cols = list(X.columns)
        Xv = X.to_numpy(dtype=float)
        yv = y.to_numpy(dtype=int)

        if self.kind == "lightgbm" and lgb_available():
            try:
                import lightgbm as lgb  # noqa: PLC0415
                params = dict(self.cfg.get("model", {}).get("params", {}))
                params.setdefault("verbose", -1)
                self.model = lgb.LGBMClassifier(**params)
                self.model.fit(Xv, yv)
                return self
            except Exception as exc:  # noqa: BLE001
                _mark_lgb_broken(exc)
                self.kind = "logit"
        else:
            self.kind = "logit"

        self.model = NumpyLogit().fit(Xv, yv)
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        Xv = X[self.feat_cols].to_numpy(dtype=float)
        if self.kind == "lightgbm" and self.model is not None:
            return self.model.predict_proba(Xv)[:, 1]
        assert isinstance(self.model, NumpyLogit)
        return self.model.predict_proba(Xv)


# --------------------------------------------------------------------------
# 滚动训练 + 打分
# --------------------------------------------------------------------------
def walk_forward_predict(
    dataset: pd.DataFrame,
    cfg: dict,
    dates: list[pd.Timestamp],
    save_dir: str | Path | None = None,
) -> pd.DataFrame:
    """对 dates 里每个交易日给出全市场打分。

    返回 DataFrame[date, code, score]。
    每次训练都会记录样本外 AUC（用上一段预测累积的标签计算）。
    """
    mcfg = cfg.get("model", {})
    horizon = int(cfg.get("label", {}).get("horizon", 5))
    train_window = int(mcfg.get("train_window", 750))
    retrain_every = max(1, int(mcfg.get("retrain_every", 20)))
    min_train = int(mcfg.get("min_train_samples", 3000))
    kind = str(mcfg.get("type", "lightgbm")).lower()

    feat_cols = feature_columns(dataset)
    by_date = {d: g for d, g in dataset.groupby("date", sort=True)}
    all_dates = sorted(by_date.keys())
    date_pos = {d: i for i, d in enumerate(all_dates)}

    # 启动时探测一次模型后端
    if kind == "lightgbm":
        lgb_available()

    # 标签兑现所需的最少历史交易日：horizon + 缓冲
    min_history = horizon + 60

    results: list[pd.DataFrame] = []
    wrapper: ModelWrapper | None = None
    oof: list[pd.DataFrame] = []
    n_done = 0

    for target_date in dates:
        if target_date not in date_pos:
            continue
        pos = date_pos[target_date]
        if pos < min_history:
            continue

        # 可训练样本：日期不超过 target_date - horizon
        cutoff_idx = pos - horizon
        lo_idx = max(0, cutoff_idx - train_window)
        train_dates = all_dates[lo_idx:cutoff_idx + 1]
        if len(train_dates) < 60:
            continue

        need_train = wrapper is None or (n_done % retrain_every == 0)
        if need_train:
            train_df = pd.concat([by_date[d] for d in train_dates], ignore_index=True)
            train_df = train_df.dropna(subset=feat_cols + ["label"])
            if len(train_df) < min_train:
                # 样本太少，本次不训练，用动量兜底
                fallback = _fallback_score(by_date[target_date])
                if fallback is not None:
                    fallback["date"] = target_date
                    results.append(fallback)
                    n_done += 1
                continue
            wrapper = ModelWrapper(cfg=cfg, kind=kind).fit(train_df[feat_cols], train_df["label"])

        cur = by_date[target_date].dropna(subset=feat_cols)
        if cur.empty or wrapper is None:
            continue
        scores = wrapper.predict(cur[feat_cols])
        pred = cur[["code"]].copy()
        pred["score"] = scores
        pred["date"] = target_date
        results.append(pred[["date", "code", "score"]])
        oof.append(cur[["date", "code", "label"]].assign(score=scores))
        n_done += 1

        if n_done % 50 == 0:
            LOG.info("  打分进度 %d/%d", n_done, len(dates))

    if not results:
        raise RuntimeError(
            "没有任何预测结果，可能是历史数据太短。"
            "请把 config.yaml 的 data.start 提前，或减少 features 窗口。"
        )

    out = pd.concat(results, ignore_index=True)

    # ---- 样本外评估 ----
    if oof:
        oof_df = pd.concat(oof, ignore_index=True)
        daily_auc = (
            oof_df.groupby("date")
            .apply(lambda g: auc_score(g["label"], g["score"]), include_groups=False)
            .dropna()
        )
        daily_ic = (
            oof_df.groupby("date")
            .apply(lambda g: ic_score(g["label"], g["score"]), include_groups=False)
            .dropna()
        )
        if len(daily_auc):
            LOG.info("样本外 AUC：均值 %.4f，中位数 %.4f，>0.5 占比 %.1f%%",
                     daily_auc.mean(), daily_auc.median(), (daily_auc > 0.5).mean() * 100)
        if len(daily_ic):
            LOG.info("样本外 IC ：均值 %.4f，IC>0 占比 %.1f%%",
                     daily_ic.mean(), (daily_ic > 0).mean() * 100)
        metrics = pd.DataFrame({
            "daily_auc": daily_auc,
            "daily_ic": daily_ic,
        })
        metrics.index.name = "date"
        if save_dir is not None:
            d = ensure_dir(save_dir)
            metrics.to_csv(d / "model_metrics.csv", encoding="utf-8-sig")
            out.to_parquet(d / "scores.parquet", index=False)

    return out


def _fallback_score(df: pd.DataFrame) -> pd.DataFrame | None:
    """模型不可用时的兜底排序：动量 + 反转混合。"""
    cols = [c for c in ("f_mom_20", "f_ma_bias_20", "f_volatility") if c in df.columns]
    if not cols:
        return None
    sub = df.dropna(subset=cols)
    if sub.empty:
        return None
    score = sub["f_mom_20"].fillna(0.5) if "f_mom_20" in sub.columns else 0.5
    return pd.DataFrame({"code": sub["code"].to_numpy(), "score": np.asarray(score)})


def save_model(wrapper: ModelWrapper, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        pickle.dump(wrapper, f)
