"""数据层：多数据源行情获取（腾讯 / Baostock / 东方财富自动降级）+ 本地缓存。

设计要点：
    * 东方财富接口有 IP 限流（几分钟到几十分钟），因此放在最后作为兜底
    * 单个数据源连续失败会熔断，本次运行不再尝试
    * 缓存优先：命中且足够新就不下载；下载失败时退回旧缓存并提示
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from .utils import (
    LOG, Timer, ensure_dir, exchange_of, normalize_code, resolve, retry,
)

_ak = None
_bs = None
_bs_logged_in = False


def _akshare():
    global _ak
    if _ak is None:
        try:
            import akshare as ak  # noqa: PLC0415
            _ak = ak
        except ImportError as exc:
            raise RuntimeError("缺少 akshare，请执行: pip install akshare") from exc
    return _ak


def _baostock():
    global _bs, _bs_logged_in
    if _bs is None:
        try:
            import baostock as bs  # noqa: PLC0415
            _bs = bs
        except ImportError:
            _bs = False  # 标记为不可用
            return None
    if _bs is False:
        return None
    if not _bs_logged_in:
        try:
            lg = _bs.login()
            _bs_logged_in = lg.error_code == "0"
        except Exception:
            _bs_logged_in = False
            return None
    return _bs if _bs_logged_in else None


# --------------------------------------------------------------------------
# 数据源熔断
# --------------------------------------------------------------------------
class _Breaker:
    def __init__(self) -> None:
        self.dead: set[str] = set()

    def is_dead(self, name: str) -> bool:
        return name in self.dead

    def kill(self, name: str, reason: str) -> None:
        if name not in self.dead:
            self.dead.add(name)
            LOG.warning("数据源 %s 已熔断（%s），本次运行不再使用", name, reason[:80])


BREAKER = _Breaker()

COLUMN_MAP = {
    "日期": "date", "股票代码": "code", "开盘": "open", "收盘": "close",
    "最高": "high", "最低": "low", "成交量": "volume", "成交额": "amount",
    "振幅": "amplitude", "涨跌幅": "pct_chg", "涨跌额": "chg",
    "换手率": "turnover", "date": "date", "open": "open", "close": "close",
    "high": "high", "low": "low", "volume": "volume", "amount": "amount",
}


# --------------------------------------------------------------------------
# 各数据源：返回统一列 [date, open, high, low, close, volume, amount]
# --------------------------------------------------------------------------
def _src_tencent(code: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    ak = _akshare()
    fn = getattr(ak, "stock_zh_a_hist_tx", None)
    if fn is None:
        raise RuntimeError("akshare 缺少 stock_zh_a_hist_tx")
    sym = exchange_of(code) + normalize_code(code)
    adj = {"qfq": "qfq", "hfq": "hfq", "": ""}.get(adjust, "")
    try:
        df = fn(symbol=sym, start_date=start.replace("-", ""),
                end_date=end.replace("-", ""), adjust=adj)
    except TypeError:
        df = fn(symbol=sym, start_date=start.replace("-", ""),
                end_date=end.replace("-", ""))
    if df is None or df.empty:
        raise RuntimeError("腾讯返回空")
    return df


def _src_baostock(code: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    bs = _baostock()
    if bs is None:
        raise RuntimeError("baostock 不可用")
    flag = {"qfq": "2", "hfq": "1", "": "3"}.get(adjust, "2")
    sym = f"{exchange_of(code)}.{normalize_code(code)}"
    rs = bs.query_history_k_data_plus(
        sym, "date,open,high,low,close,volume,amount",
        start_date=start, end_date=end, frequency="d", adjustflag=flag,
    )
    if rs is None or rs.error_code != "0":
        raise RuntimeError(f"baostock 错误 {getattr(rs, 'error_msg', '?')}")
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        raise RuntimeError("baostock 返回空")
    return pd.DataFrame(rows, columns=rs.fields)


def _src_eastmoney(code: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    ak = _akshare()
    for fn_name in ("stock_zh_a_hist_em", "stock_zh_a_hist"):
        fn = getattr(ak, fn_name, None)
        if fn is None:
            continue
        try:
            df = fn(symbol=normalize_code(code), period="daily",
                    start_date=start.replace("-", ""),
                    end_date=end.replace("-", ""), adjust=adjust)
        except TypeError:
            df = fn(symbol=normalize_code(code),
                    start_date=start.replace("-", ""),
                    end_date=end.replace("-", ""), adjust=adjust)
        if df is not None and not df.empty:
            return df
    raise RuntimeError("东方财富返回空")


SOURCES: list[tuple[str, Callable[[str, str, str, str], pd.DataFrame]]] = [
    ("tencent", _src_tencent),
    ("baostock", _src_baostock),
    ("eastmoney", _src_eastmoney),
]


# --------------------------------------------------------------------------
# 清洗
# --------------------------------------------------------------------------
def _clean(df: pd.DataFrame, code: str) -> pd.DataFrame:
    df = df.rename(columns={k: v for k, v in COLUMN_MAP.items() if k in df.columns})
    for c in ("date", "open", "high", "low", "close", "volume", "amount"):
        if c not in df.columns:
            df[c] = pd.NA
    out = df[["date", "open", "high", "low", "close", "volume", "amount"]].copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    for c in ("open", "high", "low", "close", "volume", "amount"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out["code"] = normalize_code(code)
    out = out.dropna(subset=["date", "open", "high", "low", "close"])
    out = out[(out["close"] > 0) & (out["open"] > 0)]
    out = out.drop_duplicates(subset=["date"]).sort_values("date")
    return out.reset_index(drop=True)


def fetch_one(code: str, start: str, end: str, adjust: str,
              attempts_per_source: int = 2) -> tuple[pd.DataFrame, str]:
    """按优先级尝试各数据源，返回 (数据, 数据源名)。"""
    errors: list[str] = []
    for name, fn in SOURCES:
        if BREAKER.is_dead(name):
            continue
        for attempt in range(1, attempts_per_source + 1):
            try:
                raw = fn(code, start, end, adjust)
                clean = _clean(raw, code)
                if len(clean) >= 5:
                    return clean, name
                raise RuntimeError("清洗后行数不足")
            except Exception as exc:  # noqa: BLE001
                msg = f"{type(exc).__name__}: {exc}"
                errors.append(f"{name}#{attempt}: {msg}")
                low = msg.lower()
                if ("限流" in msg or "rate" in low or "断开" in msg
                        or "too many" in low or "频繁" in msg):
                    BREAKER.kill(name, msg)
                    break
                if attempt < attempts_per_source:
                    time.sleep(0.8 * attempt)
        if not BREAKER.is_dead(name):
            BREAKER.kill(name, errors[-1] if errors else "连续失败")
    raise RuntimeError(f"{code} 全部数据源失败: {' | '.join(errors[-3:])}")


# --------------------------------------------------------------------------
# 股票池
# --------------------------------------------------------------------------
@retry(times=2, delay=2.0)
def _fetch_index_cons(index_code: str) -> pd.DataFrame:
    ak = _akshare()
    attempts = (
        ("index_stock_cons_csindex", {"symbol": index_code}, ("成分券代码", "品种代码", "代码")),
        ("index_stock_cons", {"symbol": index_code}, ("品种代码", "成分券代码", "代码")),
        ("index_stock_cons_sina", {"symbol": index_code}, ("代码", "品种代码")),
    )
    errs: list[str] = []
    for fn_name, kwargs, code_prefs in attempts:
        fn = getattr(ak, fn_name, None)
        if fn is None:
            continue
        try:
            df = fn(**kwargs)
            if df is None or df.empty:
                continue
            cols = [str(c) for c in df.columns]
            code_col = next((p for p in code_prefs if p in cols), None)
            if code_col is None:
                continue
            name_col = next((c for c in cols if "名称" in c and "指数" not in c), None)
            out = pd.DataFrame({
                "code": df[code_col].map(normalize_code),
                "name": df[name_col].astype(str) if name_col else "",
            })
            out = out[out["code"].str.fullmatch(r"\d{6}")]
            if not out.empty:
                LOG.info("指数 %s 成分股 %d 只（来源 %s）", index_code, len(out), fn_name)
                return out.drop_duplicates("code").reset_index(drop=True)
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{fn_name}: {exc}")
            continue
    raise RuntimeError(f"获取指数 {index_code} 成分股失败: {' | '.join(errs)}")


def get_universe(cfg: dict) -> list[str]:
    uni = cfg.get("universe", {})
    kind = str(uni.get("index", "hs300")).lower()
    limit = int(uni.get("limit", 0) or 0)

    if kind == "custom":
        codes = [normalize_code(c) for c in uni.get("custom_codes", [])]
        LOG.info("股票池：自定义 %d 只", len(codes))
        return codes[:limit] if limit else codes

    imap = {"hs300": "000300", "zz500": "000905",
            "zz1000": "000852", "sz50": "000016"}
    index_code = imap.get(kind, "000300")
    cache_dir = ensure_dir(cfg.get("data", {}).get("cache_dir", "data/cache"))
    cache_file = cache_dir / f"universe_{index_code}.json"

    if cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < 7 * 86400:
        try:
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            codes = payload.get("codes", [])
            if codes:
                LOG.info("股票池：%s 缓存命中 %d 只", kind, len(codes))
                return codes[:limit] if limit else codes
        except Exception:
            pass

    df = _fetch_index_cons(index_code)
    codes = df["code"].tolist()
    cache_file.write_text(json.dumps({"codes": codes}, ensure_ascii=False),
                          encoding="utf-8")
    LOG.info("股票池：%s 共 %d 只", kind, len(codes))
    return codes[:limit] if limit else codes


# --------------------------------------------------------------------------
# 批量下载
# --------------------------------------------------------------------------
def load_panel(codes: Iterable[str], cfg: dict) -> dict[str, pd.DataFrame]:
    dcfg = cfg.get("data", {})
    start = str(dcfg.get("start", "2021-01-01"))
    end = str(dcfg.get("end", "2026-12-31"))
    adjust = str(dcfg.get("adjust", "qfq") or "")
    force = bool(dcfg.get("force_refresh", False))
    cache_dir = ensure_dir(dcfg.get("cache_dir", "data/cache"))
    min_days = int(cfg.get("universe", {}).get("min_history_days", 250))
    today = pd.Timestamp.today().normalize()

    codes = [normalize_code(c) for c in codes]
    out: dict[str, pd.DataFrame] = {}
    stale: dict[str, pd.DataFrame] = {}
    failed: list[str] = []

    with Timer(f"行情准备（{len(codes)} 只）"):
        for i, code in enumerate(codes, 1):
            cache_file = cache_dir / f"{exchange_of(code)}{code}.parquet"
            frame: pd.DataFrame | None = None

            if cache_file.exists() and not force:
                try:
                    cached = pd.read_parquet(cache_file)
                    if not cached.empty and len(cached) >= min_days:
                        last = pd.to_datetime(cached["date"]).max()
                        if (today - last).days <= 7:
                            frame = cached
                        else:
                            stale[code] = cached
                except Exception:
                    pass

            if frame is None:
                try:
                    fetched, src = fetch_one(code, start, end, adjust)
                    if len(fetched) >= 5:
                        fetched.to_parquet(cache_file, index=False)
                    if len(fetched) >= min_days:
                        frame = fetched
                except Exception as exc:  # noqa: BLE001
                    if code in stale:
                        frame = stale[code]
                        LOG.debug("%s 使用旧缓存", code)
                    else:
                        failed.append(code)
                        LOG.debug("%s 失败: %s", code, exc)

            if frame is not None and len(frame) >= min_days:
                out[code] = frame

            if len(codes) >= 20 and (i % 20 == 0 or i == len(codes)):
                LOG.info("  进度 %d/%d，可用 %d，失败 %d，熔断源 %s",
                         i, len(codes), len(out), len(failed),
                         ",".join(sorted(BREAKER.dead)) or "无")
            time.sleep(0.15)

    if failed:
        LOG.warning("无数据被跳过 %d 只：%s", len(failed),
                    ",".join(failed[:8]) + (" ..." if len(failed) > 8 else ""))
    if not out:
        raise RuntimeError("没有可用行情数据，请检查网络")
    LOG.info("行情就绪：%d 只，日期范围 %s ~ %s", len(out),
             min(f["date"].min() for f in out.values()).date(),
             max(f["date"].max() for f in out.values()).date())
    return out


# --------------------------------------------------------------------------
# 转宽表
# --------------------------------------------------------------------------
def to_panel_dict(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    fields = ("open", "high", "low", "close", "volume", "amount")
    acc: dict[str, dict[str, pd.Series]] = {f: {} for f in fields}
    for code, df in frames.items():
        s = df.set_index("date")
        for f in fields:
            if f in s.columns:
                acc[f][code] = s[f]
    return {f: pd.DataFrame(cols).sort_index()
            for f, cols in acc.items() if cols}


def save_snapshot(panel: dict[str, pd.DataFrame], cfg: dict) -> Path:
    out_dir = ensure_dir(
        resolve(cfg.get("data", {}).get("cache_dir", "data/cache")) / "panel")
    for field, df in panel.items():
        df.to_parquet(out_dir / f"{field}.parquet")
    LOG.info("行情快照已保存: %s", out_dir)
    return out_dir


def logout() -> None:
    """退出 baostock 会话。"""
    global _bs_logged_in
    if _bs and _bs_logged_in:
        try:
            _bs.logout()
        except Exception:
            pass
        _bs_logged_in = False
