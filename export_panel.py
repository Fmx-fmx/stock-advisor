"""把 parquet 面板导出成纯 JSON，供 Android 端纯 Python 引擎读取。

只保留决策引擎真正用到的两个字段：close（收盘价）、amount（成交额），
并截取最近 N 个交易日，控制体积。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
PANEL_DIR = BASE / "data" / "cache" / "panel"
OUT = BASE / "data" / "panel.json"
KEEP_DAYS = 280


def main() -> None:
    close = pd.read_parquet(PANEL_DIR / "close.parquet")
    amount = pd.read_parquet(PANEL_DIR / "amount.parquet")

    # 对齐
    close = close.sort_index()
    amount = amount.reindex(index=close.index, columns=close.columns)

    # 只取最近 KEEP_DAYS 个交易日
    if len(close) > KEEP_DAYS:
        close = close.iloc[-KEEP_DAYS:]
        amount = amount.iloc[-KEEP_DAYS:]

    dates = [d.strftime("%Y-%m-%d") for d in close.index]
    codes = [str(c) for c in close.columns]

    close_map: dict[str, list] = {}
    amount_map: dict[str, list] = {}

    for code in close.columns:
        c = close[code]
        a = amount[code]
        # 用 None 表示缺失，保留原始精度
        close_map[str(code)] = [
            None if pd.isna(v) else round(float(v), 4) for v in c.tolist()
        ]
        amount_map[str(code)] = [
            None if pd.isna(v) else round(float(v), 2) for v in a.tolist()
        ]

    payload = {
        "dates": dates,
        "codes": codes,
        "close": close_map,
        "amount": amount_map,
        "last_date": dates[-1] if dates else "",
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                   encoding="utf-8")

    size_mb = OUT.stat().st_size / 1e6
    print(f"导出完成: {OUT}")
    print(f"交易日: {len(dates)}  股票: {len(codes)}  大小: {size_mb:.2f} MB")
    print(f"区间: {dates[0]} ~ {dates[-1]}")


if __name__ == "__main__":
    main()
