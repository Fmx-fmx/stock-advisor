"""通用工具：中文控制台、配置加载、日志、重试、A股代码规则。"""

from __future__ import annotations

import logging
import os
import sys
import time
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import yaml


def setup_console() -> None:
    """Windows 控制台强制 UTF-8，避免中文乱码。"""
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def setup_logging(level: str = "INFO") -> logging.Logger:
    setup_console()
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
        force=True,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return logging.getLogger("aquant")


LOG = logging.getLogger("aquant")


# --------------------------------------------------------------------------
# 路径
# --------------------------------------------------------------------------
def project_root() -> Path:
    """项目根目录（本文件位于 <root>/aquant/utils.py）。"""
    return Path(__file__).resolve().parent.parent


def resolve(path_like: str | Path) -> Path:
    p = Path(path_like)
    return p if p.is_absolute() else project_root() / p


def ensure_dir(path_like: str | Path) -> Path:
    p = resolve(path_like)
    p.mkdir(parents=True, exist_ok=True)
    return p


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------
def load_config(path_like: str | Path = "config.yaml") -> dict[str, Any]:
    p = resolve(path_like)
    if not p.exists():
        raise FileNotFoundError(f"配置文件不存在: {p}")
    with open(p, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    LOG.info("配置已加载: %s", p.name)
    return cfg


def deep_get(cfg: dict, dotted: str, default: Any = None) -> Any:
    cur: Any = cfg
    for key in dotted.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


# --------------------------------------------------------------------------
# 重试 & 计时
# --------------------------------------------------------------------------
def retry(times: int = 3, delay: float = 1.5, backoff: float = 2.0,
          exceptions: tuple[type[BaseException], ...] = (Exception,)
          ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """网络请求重试装饰器。"""
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            wait = delay
            last: BaseException | None = None
            for attempt in range(1, times + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:
                    last = exc
                    if attempt == times:
                        break
                    LOG.warning("%s 第 %d 次失败(%s)，%.1fs 后重试",
                                fn.__name__, attempt, exc, wait)
                    time.sleep(wait)
                    wait *= backoff
            if last is not None:
                raise last
            raise RuntimeError("retry: unreachable")
        return wrapper
    return deco


class Timer:
    """with Timer('下载数据'): ..."""

    def __init__(self, name: str):
        self.name = name
        self.t0 = 0.0

    def __enter__(self) -> "Timer":
        self.t0 = time.time()
        return self

    def __exit__(self, *exc: Any) -> None:
        LOG.info("%s 用时 %.1f 秒", self.name, time.time() - self.t0)


# --------------------------------------------------------------------------
# A股代码与交易规则
# --------------------------------------------------------------------------
def normalize_code(code: str) -> str:
    """600519 / sh600519 / 600519.SH -> 600519"""
    c = str(code).strip().upper()
    for prefix in ("SH", "SZ", "BJ"):
        if c.startswith(prefix):
            c = c[2:]
    if "." in c:
        c = c.split(".")[0]
    return c.zfill(6)


def exchange_of(code: str) -> str:
    code = normalize_code(code)
    if code.startswith(("60", "68")):
        return "sh"
    if code.startswith(("00", "30")):
        return "sz"
    if code.startswith(("4", "8", "92")):
        return "bj"
    return "sh"


def board_of(code: str) -> str:
    code = normalize_code(code)
    if code.startswith("688"):
        return "star"
    if code.startswith("30"):
        return "gem"
    if code.startswith(("4", "8", "92")):
        return "bse"
    return "main"


BOARD_LIMIT = {"main": 0.10, "gem": 0.20, "star": 0.20, "bse": 0.30}


def price_limit_pct(code: str, is_st: bool = False) -> float:
    """涨跌停幅度（ST 按 5%）。"""
    if is_st:
        return 0.05
    return BOARD_LIMIT.get(board_of(code), 0.10)


def lot_size(code: str) -> int:
    """最小买入单位：科创板 200 股，其它 100 股。"""
    return 200 if board_of(code) == "star" else 100


def fmt_money(v: float) -> str:
    if abs(v) >= 1e8:
        return f"{v / 1e8:.2f} 亿"
    if abs(v) >= 1e4:
        return f"{v / 1e4:.2f} 万"
    return f"{v:.2f}"
