"""腾讯实时行情：批量拉取现价、开盘、最高、最低、成交额。

用 qt.gtimg.cn 的批量接口，一次请求最多 50 只，稳定且不限流。
字段位置见 FIELD 常量（88 个字段，按 ~ 分隔）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import requests

from .utils import LOG, normalize_code

URL = "http://qt.gtimg.cn/q="
BATCH = 50

# 腾讯行情字段索引（0-based，按 ~ 分割后）
F_NAME = 1
F_CODE = 2
F_PRICE = 3
F_PREV = 4
F_OPEN = 5
F_HIGH = 33
F_LOW = 34
F_AMOUNT = 37      # 成交额（万元）
F_TURNOVER = 38    # 换手率
F_PE = 39
F_PB = 46
F_MCAP = 45        # 总市值（亿）
F_FMCAP = 44       # 流通市值（亿）


@dataclass
class Quote:
    code: str
    name: str
    price: float
    prev_close: float
    open: float
    high: float
    low: float
    amount_wan: float      # 成交额，万元
    turnover: float
    pe: float
    pb: float
    mcap: float
    fmcap: float

    @property
    def change_pct(self) -> float:
        if self.prev_close <= 0:
            return 0.0
        return (self.price / self.prev_close - 1) * 100

    @property
    def amount_yi(self) -> float:
        return self.amount_wan / 10_000.0


def _prefix(code: str) -> str:
    c = normalize_code(code)
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("0", "2", "3")):
        return "sz" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sh" + c


def _f(fields: list[str], i: int) -> float:
    try:
        return float(fields[i])
    except (IndexError, ValueError):
        return 0.0


def fetch(codes: list[str], retries: int = 3) -> dict[str, Quote]:
    """批量拉取实时行情。失败的股票不出现在返回字典里。"""
    out: dict[str, Quote] = {}
    uniq = list(dict.fromkeys(normalize_code(c) for c in codes))

    for i in range(0, len(uniq), BATCH):
        chunk = uniq[i:i + BATCH]
        q = ",".join(_prefix(c) for c in chunk)
        for attempt in range(retries):
            try:
                r = requests.get(URL + q, timeout=10)
                r.encoding = "gbk"
                for line in r.text.strip().split(";"):
                    if "=" not in line:
                        continue
                    body = line.split("=", 1)[1].strip().strip('"')
                    f = body.split("~")
                    if len(f) < 40:
                        continue
                    code = f[F_CODE].strip()
                    px = _f(f, F_PRICE)
                    if px <= 0:
                        continue
                    out[code] = Quote(
                        code=code, name=f[F_NAME].strip(), price=px,
                        prev_close=_f(f, F_PREV), open=_f(f, F_OPEN),
                        high=_f(f, F_HIGH), low=_f(f, F_LOW),
                        amount_wan=_f(f, F_AMOUNT), turnover=_f(f, F_TURNOVER),
                        pe=_f(f, F_PE), pb=_f(f, F_PB),
                        mcap=_f(f, F_MCAP), fmcap=_f(f, F_FMCAP),
                    )
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == retries - 1:
                    LOG.warning("实时行情失败 %d 只：%s", len(chunk), exc)
                else:
                    time.sleep(1.0 + attempt)
        time.sleep(0.15)

    LOG.info("实时行情：请求 %d 只，成功 %d 只", len(uniq), len(out))
    return out
