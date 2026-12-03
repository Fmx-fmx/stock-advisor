"""纯标准库 Web 服务（Android 版）—— 不依赖 Flask。

只依赖 Python 内置的 http.server / json / urllib。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from lite_engine import Panel, decide

BASE = Path(__file__).resolve().parent
PORTFOLIO_FILE = BASE / "portfolio.json"
DEFAULT_CASH = 100000

_panel = None
_panel_lock = threading.Lock()


def get_panel() -> Panel:
    global _panel
    with _panel_lock:
        if _panel is None:
            _panel = Panel()
        return _panel


# ---------------------------------------------------------------- 持仓存储
def load_portfolio() -> dict:
    if not PORTFOLIO_FILE.exists():
        return {"cash": 0, "init_cash": 0, "positions": {}, "updated": ""}
    try:
        d = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"cash": 0, "init_cash": 0, "positions": {}, "updated": ""}
    d.setdefault("cash", 0)
    d.setdefault("init_cash", 0)
    d.setdefault("positions", {})
    d.setdefault("updated", "")
    return d


def save_portfolio(d: dict) -> None:
    tmp = PORTFOLIO_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PORTFOLIO_FILE)


def pf_add(code: str, shares: int, cost: float, name: str = "") -> None:
    d = load_portfolio()
    pos = d["positions"]
    old = pos.get(code)
    if old:
        os_shares = int(old.get("shares", 0))
        os_cost = float(old.get("cost", 0))
        total = os_shares + int(shares)
        new_cost = ((os_shares * os_cost + int(shares) * float(cost)) / total) if total else cost
        pos[code] = {"shares": total, "cost": round(new_cost, 4),
                     "name": name or old.get("name", "")}
    else:
        pos[code] = {"shares": int(shares), "cost": float(cost), "name": name}
    d["updated"] = __import__("datetime").date.today().isoformat()
    save_portfolio(d)


def pf_reduce(code: str, shares: int | None = None) -> None:
    d = load_portfolio()
    pos = d["positions"]
    if code in pos:
        if shares is None or int(shares) >= int(pos[code].get("shares", 0)):
            pos.pop(code, None)
        else:
            pos[code]["shares"] = int(pos[code]["shares"]) - int(shares)
    d["updated"] = __import__("datetime").date.today().isoformat()
    save_portfolio(d)


def pf_set_cash(cash: float) -> None:
    d = load_portfolio()
    d["cash"] = float(cash)
    if float(d.get("init_cash", 0) or 0) <= 0:
        d["init_cash"] = float(cash)
    d["updated"] = __import__("datetime").date.today().isoformat()
    save_portfolio(d)


# ---------------------------------------------------------------- HTML
STYLE = """
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
       "Microsoft YaHei", sans-serif; background: #f3f4f6; color: #1f2937;
       margin: 0; padding: 12px; line-height: 1.6; }
.header { background: linear-gradient(135deg, #2563eb, #1d4ed8); color: #fff;
          border-radius: 16px; padding: 20px; margin-bottom: 14px; }
.header h1 { margin: 0; font-size: 21px; }
.header .sub { font-size: 13px; opacity: .9; margin-top: 6px; }
.control { background: #fff; border-radius: 14px; padding: 14px; margin-bottom: 14px;
           display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
           box-shadow: 0 1px 4px rgba(0,0,0,.07); }
.control input { border: 1px solid #d1d5db; border-radius: 9px; padding: 10px 12px;
                 font-size: 15px; flex: 1; min-width: 110px; }
.control button { background: #2563eb; color: #fff; border: none; border-radius: 9px;
                  padding: 10px 16px; font-size: 14px; }
.section { background: #fff; border-radius: 14px; margin-bottom: 12px; overflow: hidden;
           box-shadow: 0 1px 4px rgba(0,0,0,.07); }
.section-head { padding: 13px 16px; border-bottom: 1px solid #eef0f3;
                font-weight: 700; font-size: 15px; display: flex;
                justify-content: space-between; }
.section-head .count { font-weight: 400; color: #6b7280; font-size: 13px; }
.section-body { padding: 12px 16px; }
.card { border-radius: 11px; padding: 13px; margin-bottom: 10px; background: #fafbfc;
        border: 1px solid #eef0f3; }
.card.buy { border-left: 5px solid #10b981; }
.card.sell { border-left: 5px solid #ef4444; }
.card.hold { border-left: 5px solid #f59e0b; }
.code { font-family: ui-monospace, monospace; font-weight: 700; color: #2563eb; }
.name { font-weight: 700; margin-left: 6px; }
.price { font-size: 16px; color: #059669; font-weight: 700; margin-top: 5px; }
.amount { font-size: 13px; color: #4b5563; margin-top: 3px; }
.reason { font-size: 13px; color: #374151; margin-top: 7px; }
.detail { font-size: 11.5px; color: #9ca3af; margin-top: 3px; }
.empty { color: #9ca3af; font-size: 13px; text-align: center; padding: 18px; }
.btn { display: block; width: 100%; border: none; border-radius: 12px; padding: 14px;
       font-size: 16px; margin-bottom: 10px; background: #2563eb; color: #fff; }
.btn.sec { background: #e5e7eb; color: #374151; }
.btn.small { display: inline-block; width: auto; padding: 8px 15px; font-size: 13px;
             border-radius: 9px; margin-top: 9px; }
.btn.danger { background: #ef4444; }
.warn { background: #fef3c7; border: 1px solid #fde68a; border-radius: 12px;
        padding: 13px; margin-bottom: 14px; font-size: 13px; color: #92400e; }
.updated { font-size: 12px; color: #6b7280; text-align: center; background: #fff;
           border-radius: 11px; padding: 11px; margin-bottom: 10px; }
.footer { font-size: 11px; color: #9ca3af; text-align: center; margin-top: 16px; }
"""


def render_index(d, cash: float, error: str | None) -> str:
    if error:
        return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股决策助手</title><style>{STYLE}</style></head><body>
<div class="header"><h1>A股决策助手</h1></div>
<div class="warn">启动失败：{error}</div>
<a class="btn sec" href="/">重试</a></body></html>"""

    def cards(items, kind):
        if not items:
            return '<div class="empty">暂无</div>'
        out = []
        for a in items:
            details = "".join(f'<div class="detail">· {x}</div>' for x in a.detail)
            btn = ""
            if kind == "buy":
                btn = (f'<button class="btn small" onclick="doBuy(\'{a.code}\','
                       f'\'{a.name}\',{a.price})">我已买入</button>')
            elif kind == "sell":
                btn = (f'<button class="btn small danger" onclick="doSell(\'{a.code}\','
                       f'\'{a.name}\')">我已卖出</button>')
            out.append(f"""<div class="card {kind}">
<div><span class="code">{a.code}</span><span class="name">{a.name}</span></div>
<div class="price">¥{a.price:.2f} × {a.shares} 股</div>
<div class="amount">约 ¥{a.amount:,.0f}</div>
<div class="reason">{a.reason}</div>{details}{btn}</div>""")
        return "".join(out)

    warns = "".join(f"⚠ {w}<br>" for w in d.warnings)
    warn_html = f'<div class="warn">{warns}</div>' if warns else ""

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<meta name="theme-color" content="#2563eb">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>A股决策助手</title><style>{STYLE}</style></head><body>

<div class="header"><h1>📈 A股决策助手</h1>
<div class="sub">每天告诉你：买什么、卖什么、持什么</div></div>

<div class="control">
<input type="number" id="cash" value="{cash:.0f}" placeholder="投资本金">
<button onclick="setCash()">更新</button>
<a href="/portfolio" style="margin-left:auto;color:#2563eb;font-size:13px;text-decoration:none">我的持仓</a>
</div>

{warn_html}

<div class="section"><div class="section-head">🛒 今天建议买入
<span class="count">{len(d.buys)} 只</span></div>
<div class="section-body">{cards(d.buys, "buy")}</div></div>

<div class="section"><div class="section-head">💰 今天建议卖出
<span class="count">{len(d.sells)} 只</span></div>
<div class="section-body">{cards(d.sells, "sell")}</div></div>

<div class="section"><div class="section-head">📋 继续持有
<span class="count">{len(d.holds)} 只</span></div>
<div class="section-body">{cards(d.holds, "hold")}</div></div>

<div class="updated">📊 数据日期 {d.next_rebalance} · 更新于 {d.date}</div>
<a class="btn" href="/">🔄 刷新决策</a>
<div class="footer">投资有风险，入市需谨慎 · 不保证盈利</div>

<script>
async function doBuy(code, name, price) {{
  const shares = prompt('买了多少股？', '100');
  if (!shares || shares <= 0) return;
  const r = await fetch('/portfolio/add', {{
    method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{code, name, shares: parseInt(shares), cost: price}})
  }});
  if ((await r.json()).ok) location.reload(); else alert('记录失败');
}}
async function doSell(code, name) {{
  const shares = prompt('卖出多少股？（留空=全部）', '');
  const body = shares && shares > 0 ? {{code, shares: parseInt(shares)}} : {{code}};
  const r = await fetch('/portfolio/reduce', {{
    method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify(body)
  }});
  if ((await r.json()).ok) location.reload(); else alert('记录失败');
}}
async function setCash() {{
  const v = document.getElementById('cash').value;
  if (!v || v <= 0) return alert('请输入本金');
  const r = await fetch('/portfolio/set_cash', {{
    method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{cash: parseFloat(v)}})
  }});
  if ((await r.json()).ok) location.reload();
}}
</script></body></html>"""


def render_portfolio(cash: float, positions: dict) -> str:
    rows = []
    for code, info in positions.items():
        rows.append(f"""<div class="card">
<div><span class="code">{code}</span><span class="name">{info.get('name','')}</span></div>
<div class="amount">{info.get('shares',0)} 股 · 成本 ¥{float(info.get('cost',0)):.2f}</div>
<button class="btn small danger" onclick="doSell('{code}')">卖出</button></div>""")
    body = "".join(rows) or '<div class="empty">暂无持仓</div>'

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>我的持仓</title><style>{STYLE}</style></head><body>
<div class="header"><h1>📋 我的持仓</h1>
<div class="sub">本金 ¥{cash:,.0f}</div></div>
<div class="section"><div class="section-head">持股明细
<span class="count">{len(positions)} 只</span></div>
<div class="section-body">{body}</div></div>
<a class="btn sec" href="/">返回决策首页</a>
<script>
async function doSell(code) {{
  const shares = prompt('卖出多少股？（留空=全部）', '');
  const body = shares && shares > 0 ? {{code, shares: parseInt(shares)}} : {{code}};
  const r = await fetch('/portfolio/reduce', {{
    method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify(body)
  }});
  if ((await r.json()).ok) location.reload(); else alert('记录失败');
}}
</script></body></html>"""


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8"):
        """发送响应；客户端已断开时静默忽略，绝不让异常冒泡。"""
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def handle_one_request(self):
        """单请求异常不影响服务进程。"""
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        except Exception:  # noqa: BLE001
            self.close_connection = True

    def do_GET(self):
        try:
            self._do_get()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        except Exception as exc:  # noqa: BLE001
            try:
                self._send(500, f"内部错误：{exc}".encode("utf-8"), "text/plain; charset=utf-8")
            except Exception:
                pass

    def _do_get(self):
        u = urlparse(self.path)
        path = u.path
        qs = parse_qs(u.query)

        if path == "/":
            try:
                cash = float(qs.get("cash", [DEFAULT_CASH])[0])
            except (TypeError, ValueError):
                cash = DEFAULT_CASH
            cash = min(max(cash, 10000), 100000000)
            try:
                pf = load_portfolio()
                pos = pf.get("positions", {})
                init = float(pf.get("init_cash", 0) or 0)
                if init > 0:
                    pos = dict(pos)
                    pos["__init__"] = init
                d = decide(get_panel(), cash, pos, live=True)
                html = render_index(d, cash, None)
            except Exception as exc:  # noqa: BLE001
                html = render_index(None, cash, str(exc))
            self._send(200, html.encode("utf-8"))
            return

        if path == "/portfolio":
            pf = load_portfolio()
            cash = float(pf.get("cash", DEFAULT_CASH) or DEFAULT_CASH)
            html = render_portfolio(cash, pf.get("positions", {}))
            self._send(200, html.encode("utf-8"))
            return

        if path == "/manifest.json":
            m = {"name": "A股决策助手", "short_name": "A股助手",
                 "start_url": "/", "display": "standalone",
                 "background_color": "#f3f4f6", "theme_color": "#2563eb",
                 "icons": [{"src": "/icon.svg", "sizes": "any",
                            "type": "image/svg+xml"}]}
            self._send(200, json.dumps(m, ensure_ascii=False).encode("utf-8"),
                       "application/manifest+json")
            return

        if path == "/icon.svg":
            svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
                   '<rect width="512" height="512" rx="96" fill="#2563eb"/>'
                   '<path d="M110 330 L190 240 L260 290 L400 150" fill="none" '
                   'stroke="#fff" stroke-width="28" stroke-linecap="round"/></svg>')
            self._send(200, svg.encode("utf-8"), "image/svg+xml")
            return

        self._send(404, b"Not Found", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = {}

        try:
            if u.path == "/portfolio/add":
                pf_add(str(data["code"]), int(data["shares"]),
                       float(data["cost"]), str(data.get("name", "")))
                return self._send(200, b'{"ok":true}', "application/json")
            if u.path == "/portfolio/reduce":
                sh = data.get("shares")
                pf_reduce(str(data["code"]), int(sh) if sh else None)
                return self._send(200, b'{"ok":true}', "application/json")
            if u.path == "/portfolio/set_cash":
                pf_set_cash(float(data["cash"]))
                return self._send(200, b'{"ok":true}', "application/json")
        except Exception as exc:  # noqa: BLE001
            return self._send(400, json.dumps(
                {"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8"),
                "application/json")

        self._send(404, b"Not Found", "text/plain")


def serve(host: str = "127.0.0.1", port: int = 5000):
    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"服务已启动: http://{host}:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    serve()
