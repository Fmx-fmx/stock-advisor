"""持仓存储 —— 每个用户的持股档案，本地 JSON"""
from __future__ import annotations

import json
import threading
from pathlib import Path

_LOCK = threading.Lock()


def _path() -> Path:
    return Path(__file__).resolve().parent.parent / "portfolio.json"


def _default() -> dict:
    return {"cash": 0.0, "init_cash": 0.0, "positions": {}, "updated": ""}


def load() -> dict:
    """读用户持仓。文件不存在或损坏时返回空档案。"""
    p = _path()
    if not p.exists():
        return _default()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return _default()
    if not isinstance(data, dict):
        return _default()
    out = _default()
    out["cash"] = float(data.get("cash", 0.0) or 0.0)
    out["init_cash"] = float(data.get("init_cash", 0.0) or 0.0)
    out["updated"] = str(data.get("updated", ""))
    pos = data.get("positions") or {}
    if isinstance(pos, dict):
        for code, info in pos.items():
            if not isinstance(info, dict):
                continue
            try:
                shares = int(info.get("shares", 0))
            except (TypeError, ValueError):
                shares = 0
            if shares <= 0:
                continue
            try:
                cost = float(info.get("cost", 0.0) or 0.0)
            except (TypeError, ValueError):
                cost = 0.0
            out["positions"][str(code)] = {
                "shares": shares,
                "cost": cost,
                "name": str(info.get("name", "")),
            }
    return out


def save(data: dict) -> None:
    """覆写保存。原子写入，避免写一半坏掉。"""
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with _LOCK:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)


def add_or_update(code: str, shares: int, cost: float, name: str = "") -> dict:
    """买入记账：同代码累加股数，成本价按加权平均。"""
    data = load()
    pos = data["positions"]
    old = pos.get(code)
    if old:
        old_shares = int(old["shares"])
        old_cost = float(old["cost"])
        total_shares = old_shares + int(shares)
        if total_shares > 0:
            new_cost = (old_shares * old_cost + int(shares) * float(cost)) / total_shares
        else:
            new_cost = float(cost)
        pos[code] = {"shares": total_shares, "cost": round(new_cost, 4),
                     "name": name or old.get("name", "")}
    else:
        pos[code] = {"shares": int(shares), "cost": float(cost), "name": name}
    data["updated"] = _today()
    save(data)
    return data


def reduce(code: str, shares: int | None = None) -> dict:
    """卖出记账：不给股数就全部清掉。"""
    data = load()
    pos = data["positions"]
    if code in pos:
        if shares is None or int(shares) >= int(pos[code]["shares"]):
            pos.pop(code, None)
        else:
            pos[code]["shares"] = int(pos[code]["shares"]) - int(shares)
    data["updated"] = _today()
    save(data)
    return data


def set_cash(cash: float) -> dict:
    data = load()
    data["cash"] = float(cash)
    if data["init_cash"] <= 0:
        data["init_cash"] = float(cash)
    data["updated"] = _today()
    save(data)
    return data


def clear() -> dict:
    data = _default()
    data["updated"] = _today()
    save(data)
    return data


def _today() -> str:
    from datetime import date
    return str(date.today())
