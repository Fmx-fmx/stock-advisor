"""决策系统 Web 服务 —— 供 APK / 浏览器使用（纯决策 + 持仓追踪）"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

# 项目根目录（aquant/），确保 config.yaml / paper/ / outputs/ 路径正确
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from flask import Flask, render_template_string, request, send_from_directory, redirect, jsonify

from aquant.utils import load_config
from aquant.decision import decide
from aquant.panel import build as build_panel
from portfolio_store import load as load_portfolio, save as save_portfolio
from portfolio_store import add_or_update as pf_add
from portfolio_store import reduce as pf_reduce
from portfolio_store import set_cash as pf_set_cash

app = Flask(__name__)

CONFIG_PATH = str(ROOT / "config.yaml")
ACCOUNT_PATH = ROOT / "paper" / "account.json"
OUTPUT_DIR = ROOT / "outputs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CASH = 100000
CACHE_TTL = 300

_decision_cache = {}


def _today() -> str:
    return str(date.today())


def _get_decision(cash: float):
    key = f"cash:{cash:.0f}"
    now = time.time()
    hit = _decision_cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    cfg = load_config(CONFIG_PATH)
    account = _account_from_cash(cash)
    d = decide(cfg, account=account, live=True)
    _decision_cache[key] = (now + CACHE_TTL, d)
    return d


def _account_from_cash(cash: float) -> dict:
    return {"cash": float(cash), "init_cash": float(cash), "positions": {}}


def _portfolio_to_account(portfolio: dict) -> dict:
    """把用户持仓档案转成决策引擎需要的 account 格式。"""
    positions = {}
    for code, info in portfolio.get("positions", {}).items():
        positions[code] = {
            "shares": int(info.get("shares", 0)),
            "cost": float(info.get("cost", 0.0)),
        }
    return {
        "cash": float(portfolio.get("cash", 0.0) or 0.0),
        "init_cash": float(portfolio.get("init_cash", 0.0) or 0.0),
        "positions": positions,
    }


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=no">
<meta name="theme-color" content="#161b22">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="A股助手">
<meta name="mobile-web-app-capable" content="yes">
<title>A股决策助手</title>
<link rel="manifest" href="/manifest.json">
<link rel="apple-touch-icon" href="/icon.svg">
<style>
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; background: #0e1116; color: #c9d1d9; margin: 0; padding: 12px; line-height: 1.5; }
.header { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 16px; margin-bottom: 16px; }
.header h1 { margin: 0; font-size: 20px; color: #58a6ff; }
.header .sub { font-size: 13px; color: #8b949e; margin-top: 4px; }
.control { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 14px; margin-bottom: 16px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.control label { font-size: 13px; color: #8b949e; margin: 0; }
.control input { background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; padding: 8px 10px; font-size: 14px; flex: 1; min-width: 120px; }
.control button { background: #238636; color: white; border: none; border-radius: 8px; padding: 8px 16px; font-size: 14px; cursor: pointer; }
.control button:hover { background: #2ea043; }
.section { background: #161b22; border: 1px solid #30363d; border-radius: 12px; margin-bottom: 12px; overflow: hidden; }
.section-head { background: #21262d; padding: 12px 16px; border-bottom: 1px solid #30363d; font-weight: 700; font-size: 15px; }
.section-head .count { font-weight: 400; color: #8b949e; margin-left: 8px; font-size: 13px; }
.section-body { padding: 12px 16px; }
.card { border: 1px solid #30363d; border-radius: 10px; padding: 12px; margin-bottom: 10px; background: #0d1117; }
.card.buy { border-left: 4px solid #3fb950; }
.card.sell { border-left: 4px solid #f85149; }
.card.hold { border-left: 4px solid #d29922; }
.card .code { font-family: monospace; font-weight: 700; color: #58a6ff; }
.card .name { font-weight: 600; margin-left: 6px; }
.card .price { color: #79c0ff; font-size: 14px; }
.card .amount { color: #c9d1d9; font-size: 13px; margin-left: 6px; }
.card .reason { font-size: 12.5px; color: #8b949e; margin-top: 6px; }
.card .detail { font-size: 11px; color: #7d8590; margin-top: 4px; }
.empty { color: #7d8590; font-size: 13px; text-align: center; padding: 20px; }
.btn { background: #238636; color: white; border: none; border-radius: 8px; padding: 10px 18px; font-size: 14px; cursor: pointer; width: 100%; margin-bottom: 10px; }
.btn:hover { background: #2ea043; }
.btn.secondary { background: #30363d; color: #c9d1d9; }
.btn.secondary:hover { background: #383e46; }
.btn.small { padding: 6px 12px; font-size: 12px; width: auto; }
.btn-danger { background: #7a1f03; }
.btn-danger:hover { background: #9a2b06; }
.warnings { background: #7a1f03; color: #ffead6; border-radius: 8px; padding: 12px; margin-bottom: 16px; font-size: 13px; }
.warnings b { color: #ffa657; }
.error-box { background: #7a1f03; color: #ffead6; border-radius: 8px; padding: 12px; margin-bottom: 16px; font-size: 13px; }
.footer { font-size: 11px; color: #7d8590; text-align: center; margin-top: 16px; }
.refresh { font-size: 12px; color: #8b949e; margin-bottom: 8px; display: block; }
.news { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 12px 16px; margin-bottom: 16px; font-size: 12.5px; color: #8b949e; }
.news b { color: #58a6ff; }
.portfolio-item { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; padding: 8px; background: #0d1117; border: 1px solid #30363d; border-radius: 8px; }
.portfolio-item .code { font-family: monospace; font-weight: 700; color: #58a6ff; flex: 1; }
.portfolio-item .info { font-size: 12px; color: #8b949e; flex: 2; }
.portfolio-item .actions { display: flex; gap: 4px; }
.modal { display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.7); z-index: 1000; justify-content: center; align-items: center; }
.modal-content { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 16px; width: 90%; max-width: 400px; }
.modal h3 { margin: 0 0 12px; font-size: 16px; color: #58a6ff; }
.modal-group { margin-bottom: 12px; }
.modal-group label { display: block; font-size: 12px; color: #8b949e; margin-bottom: 4px; }
.modal-group input { width: 100%; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; padding: 8px 10px; font-size: 14px; box-sizing: border-box; }
.modal-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 16px; }
.updated-time { font-size: 11px; color: #8b949e; margin-top: 8px; text-align: center; background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 8px; }
</style>
</head>
<body>
<div class="header">
  <h1>📈 A股决策助手</h1>
  <div class="sub">每天告诉你：买什么、卖什么、持什么。记录你买了什么，每天追踪。</div>
</div>

<div class="control">
  <label>投资本金：</label>
  <input type="number" id="cashInput" value="{{ cash }}" placeholder="例如 100000">
  <button onclick="updateCash()">更新决策</button>
  <a href="/portfolio" style="margin-left:auto; text-decoration:none; color:#58a6ff; font-size:13px;">📋 管理我的持仓</a>
</div>

{% if error %}
<div class="error-box">⚠ {{ error }}</div>
{% endif %}

{% if news %}
<div class="news">
  <b>📰 今日财经快讯：</b><br>
  {% for n in news %}· {{ n }}<br>{% endfor %}
</div>
{% endif %}

{% if warnings %}
<div class="warnings">
  {% for w in warnings %}⚠ {{ w }}<br>{% endfor %}
</div>
{% endif %}

<div class="section">
  <div class="section-head">🛒 今天建议买入 <span class="count">（{{ n_buy }} 只）</span></div>
  <div class="section-body">
    {% for a in buys %}
    <div class="card buy">
      <div><span class="code">{{ a.code }}</span> <span class="name">{{ a.name }}</span></div>
      <div class="price">买入价 ¥{{ "%.2f"|format(a.price) }} × {{ a.shares }} 股</div>
      <div class="amount">约 ¥{{ "%.0f"|format(a.amount) }}</div>
      {% if a.stop_price > 0 %}<div class="amount" style="color:#d29922">止损价 ¥{{ "%.2f"|format(a.stop_price) }}</div>{% endif %}
      <div class="reason">{{ a.reason }}</div>
      {% for d in a.detail %}<div class="detail">· {{ d }}</div>{% endfor %}
      <button class="btn small" onclick="openBuyModal('{{ a.code }}', '{{ a.name }}', {{ a.price }})">我已买入</button>
    </div>
    {% else %}
    <div class="empty">暂无买入建议</div>
    {% endfor %}
  </div>
</div>

<div class="section">
  <div class="section-head">💰 今天建议卖出 <span class="count">（{{ n_sell }} 只）</span></div>
  <div class="section-body">
    {% for a in sells %}
    <div class="card sell">
      <div><span class="code">{{ a.code }}</span> <span class="name">{{ a.name }}</span></div>
      <div class="price">卖出价 ¥{{ "%.2f"|format(a.price) }} × {{ a.shares }} 股</div>
      <div class="amount">约 ¥{{ "%.0f"|format(a.amount) }}</div>
      <div class="reason">{{ a.reason }}</div>
      {% for d in a.detail %}<div class="detail">· {{ d }}</div>{% endfor %}
      <button class="btn small btn-danger" onclick="openSellModal('{{ a.code }}', '{{ a.name }}')">我已卖出</button>
    </div>
    {% else %}
    <div class="empty">暂无卖出建议（当前无需卖出）</div>
    {% endfor %}
  </div>
</div>

<div class="section">
  <div class="section-head">📋 继续持有 <span class="count">（{{ n_hold }} 只）</span></div>
  <div class="section-body">
    {% for a in holds %}
    <div class="card hold">
      <div><span class="code">{{ a.code }}</span> <span class="name">{{ a.name }}</span></div>
      <div class="price">现价 ¥{{ "%.2f"|format(a.price) }} × {{ a.shares }} 股</div>
      <div class="amount">约 ¥{{ "%.0f"|format(a.amount) }}</div>
      <div class="reason">{{ a.reason }}</div>
    </div>
    {% else %}
    <div class="empty">暂无持仓</div>
    {% endfor %}
  </div>
</div>

<button class="btn" onclick="location.reload()">🔄 刷新决策</button>
<button class="btn secondary" onclick="location.href='/panel'">📊 查看完整面板</button>

<div class="refresh">下次调仓：{{ next_rebalance }} · 数据更新：{{ updated_at }}</div>
<div class="updated-time">📊 行情基于 {{ updated_at }} 的最新股价计算，刷新页面即可重新获取</div>
<div class="footer">A股量化决策系统 · 基于 Amihud 非流动性因子 · 回测不等于实盘收益，投资有风险</div>

<!-- 买入记账弹窗 -->
<div class="modal" id="buyModal">
  <div class="modal-content">
    <h3>记录买入</h3>
    <form id="buyForm">
      <div class="modal-group">
        <label>股票代码</label>
        <input type="text" id="b_code" readonly>
      </div>
      <div class="modal-group">
        <label>股票名称</label>
        <input type="text" id="b_name" readonly>
      </div>
      <div class="modal-group">
        <label>买入价格</label>
        <input type="number" id="b_price" step="0.01" readonly>
      </div>
      <div class="modal-group">
        <label>买入股数</label>
        <input type="number" id="b_shares" placeholder="例如 100">
      </div>
    </form>
    <div class="modal-actions">
      <button type="button" class="btn secondary small" onclick="closeBuyModal()">取消</button>
      <button type="button" class="btn small" onclick="submitBuy()">确认记录</button>
    </div>
  </div>
</div>

<!-- 卖出记账弹窗 -->
<div class="modal" id="sellModal">
  <div class="modal-content">
    <h3>记录卖出</h3>
    <form id="sellForm">
      <div class="modal-group">
        <label>股票代码</label>
        <input type="text" id="s_code" readonly>
      </div>
      <div class="modal-group">
        <label>股票名称</label>
        <input type="text" id="s_name" readonly>
      </div>
      <div class="modal-group">
        <label>卖出股数</label>
        <input type="number" id="s_shares" placeholder="全部卖出留空">
      </div>
    </form>
    <div class="modal-actions">
      <button type="button" class="btn secondary small" onclick="closeSellModal()">取消</button>
      <button type="button" class="btn btn-danger small" onclick="submitSell()">确认卖出</button>
    </div>
  </div>
</div>

<script>
let buyData = { code: '', name: '', price: 0 };
let sellData = { code: '', name: '' };

function openBuyModal(code, name, price) {
  buyData = { code, name, price };
  document.getElementById('b_code').value = code;
  document.getElementById('b_name').value = name;
  document.getElementById('b_price').value = price;
  document.getElementById('b_shares').value = '';
  document.getElementById('buyModal').style.display = 'flex';
}
function closeBuyModal() { document.getElementById('buyModal').style.display = 'none'; }
async function submitBuy() {
  const shares = document.getElementById('b_shares').value;
  if (!shares || shares <= 0) { alert('请输入股数'); return; }
  const res = await fetch('/portfolio/add', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ code: buyData.code, name: buyData.name, shares: parseInt(shares), cost: buyData.price })
  });
  const data = await res.json();
  if (data.ok) { closeBuyModal(); location.reload(); }
  else { alert('记录失败：' + (data.error || '未知错误')); }
}

function openSellModal(code, name) {
  sellData = { code, name };
  document.getElementById('s_code').value = code;
  document.getElementById('s_name').value = name;
  document.getElementById('s_shares').value = '';
  document.getElementById('sellModal').style.display = 'flex';
}
function closeSellModal() { document.getElementById('sellModal').style.display = 'none'; }
async function submitSell() {
  const shares = document.getElementById('s_shares').value;
  const body = shares && shares > 0 ? { code: sellData.code, shares: parseInt(shares) } : { code: sellData.code };
  const res = await fetch('/portfolio/reduce', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  const data = await res.json();
  if (data.ok) { closeSellModal(); location.reload(); }
  else { alert('记录失败：' + (data.error || '未知错误')); }
}

function updateCash() {
  var cash = document.getElementById('cashInput').value;
  if (!cash || cash <= 0) { alert('请输入有效的本金'); return; }
  var url = new URL(window.location.href);
  url.searchParams.set('cash', cash);
  window.location.href = url.toString();
}
document.getElementById('cashInput').addEventListener('keypress', function (e) {
  if (e.key === 'Enter') updateCash();
});

// 注册 Service Worker，支持手机“添加到主屏幕”后像 APP 一样离线打开
if ('serviceWorker' in navigator) {
  window.addEventListener('load', function () {
    navigator.serviceWorker.register('/sw.js').catch(function () {});
  });
}
</script>
</body>
</html>
"""

PORTFOLIO_TEMPLATE = """
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=no">
<meta name="theme-color" content="#161b22">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<title>我的持仓 - A股决策助手</title>
<link rel="manifest" href="/manifest.json">
<link rel="apple-touch-icon" href="/icon.svg">
<style>
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; background: #0e1116; color: #c9d1d9; margin: 0; padding: 12px; line-height: 1.5; }
.header { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 16px; margin-bottom: 16px; display: flex; justify-content: space-between; align-items: center; }
.header h1 { margin: 0; font-size: 18px; color: #58a6ff; }
.btn { background: #238636; color: white; border: none; border-radius: 8px; padding: 10px 16px; font-size: 14px; cursor: pointer; text-decoration: none; display: inline-block; }
.btn:hover { background: #2ea043; }
.btn.secondary { background: #30363d; color: #c9d1d9; }
.btn.secondary:hover { background: #383e46; }
.section { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 16px; margin-bottom: 16px; }
.stat { font-size: 18px; font-weight: 700; color: #58a6ff; }
.stat-label { font-size: 12px; color: #8b949e; }
.portfolio-item { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; padding: 10px; background: #0d1117; border: 1px solid #30363d; border-radius: 8px; }
.portfolio-item .code { font-family: monospace; font-weight: 700; color: #58a6ff; flex: 1; }
.portfolio-item .info { font-size: 12px; color: #8b949e; flex: 2; }
.portfolio-item .actions { display: flex; gap: 4px; }
.btn.small { padding: 6px 12px; font-size: 12px; width: auto; }
.btn-danger { background: #7a1f03; }
.btn-danger:hover { background: #9a2b06; }
.empty { color: #7d8590; font-size: 13px; text-align: center; padding: 20px; }
.control { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 14px; margin-bottom: 16px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.control label { font-size: 13px; color: #8b949e; margin: 0; }
.control input { background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; padding: 8px 10px; font-size: 14px; flex: 1; min-width: 120px; }
.control button { background: #238636; color: white; border: none; border-radius: 8px; padding: 8px 16px; font-size: 14px; cursor: pointer; }
.control button:hover { background: #2ea043; }
.modal { display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.7); z-index: 1000; justify-content: center; align-items: center; }
.modal-content { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 16px; width: 90%; max-width: 400px; }
.modal h3 { margin: 0 0 12px; font-size: 16px; color: #58a6ff; }
.modal-group { margin-bottom: 12px; }
.modal-group label { display: block; font-size: 12px; color: #8b949e; margin-bottom: 4px; }
.modal-group input { width: 100%; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; padding: 8px 10px; font-size: 14px; box-sizing: border-box; }
.modal-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 16px; }
.updated-time { font-size: 11px; color: #8b949e; margin-top: 8px; text-align: center; background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 8px; }
</style>
</head>
<body>
<div class="header">
  <h1>📋 我的持仓</h1>
  <a href="/" class="btn secondary">返回决策首页</a>
</div>

<div class="control">
  <label>投资本金：</label>
  <input type="number" id="cashInput" value="{{ cash }}" placeholder="例如 100000">
  <button onclick="updateCash()">更新本金</button>
</div>

<div class="section">
  <div class="stat">{{ cash }}</div>
  <div class="stat-label">投资本金</div>
</div>

<div class="section">
  <h3 style="margin-top:0">持股明细（{{ n_pos }} 只）</h3>
  {% if positions %}
    {% for code, info in positions.items() %}
    <div class="portfolio-item">
      <div class="code">{{ code }}</div>
      <div class="info">
        {{ info.name }} · 股数 {{ info.shares }} · 成本 ¥{{ "%.2f"|format(info.cost) }}
      </div>
      <div class="actions">
        <button class="btn small btn-danger" onclick="openReduceModal('{{ code }}')">卖出</button>
      </div>
    </div>
    {% endfor %}
  {% else %}
    <div class="empty">暂无持仓记录。去决策首页买入后，点“我已买入”记录进来。</div>
  {% endif %}
</div>

<div class="section">
  <h3 style="margin-top:0">手动添加持仓</h3>
  <form id="addForm">
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <input type="text" id="a_code" placeholder="股票代码（如 600515）" style="flex:1;min-width:120px">
      <input type="text" id="a_name" placeholder="名称（可选）" style="flex:1;min-width:120px">
      <input type="number" id="a_shares" placeholder="股数" style="min-width:100px">
      <input type="number" id="a_cost" step="0.01" placeholder="成本价" style="min-width:100px">
      <button type="button" class="btn" onclick="submitAdd()">添加</button>
    </div>
  </form>
</div>

<!-- 卖出弹窗 -->
<div class="modal" id="reduceModal">
  <div class="modal-content">
    <h3>卖出持仓</h3>
    <form id="reduceForm">
      <div class="modal-group">
        <label>股票代码</label>
        <input type="text" id="r_code" readonly>
      </div>
      <div class="modal-group">
        <label>卖出股数（留空全部卖出）</label>
        <input type="number" id="r_shares" placeholder="全部卖出留空">
      </div>
    </form>
    <div class="modal-actions">
      <button type="button" class="btn secondary small" onclick="closeReduceModal()">取消</button>
      <button type="button" class="btn btn-danger small" onclick="submitReduce()">确认卖出</button>
    </div>
  </div>
</div>

<script>
let reduceCode = '';
function openReduceModal(code) {
  reduceCode = code;
  document.getElementById('r_code').value = code;
  document.getElementById('r_shares').value = '';
  document.getElementById('reduceModal').style.display = 'flex';
}
function closeReduceModal() { document.getElementById('reduceModal').style.display = 'none'; }
async function submitReduce() {
  const shares = document.getElementById('r_shares').value;
  const body = shares && shares > 0 ? { code: reduceCode, shares: parseInt(shares) } : { code: reduceCode };
  const res = await fetch('/portfolio/reduce', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  const data = await res.json();
  if (data.ok) { closeReduceModal(); location.reload(); }
  else { alert('记录失败：' + (data.error || '未知错误')); }
}
async function submitAdd() {
  const code = document.getElementById('a_code').value;
  const name = document.getElementById('a_name').value;
  const shares = document.getElementById('a_shares').value;
  const cost = document.getElementById('a_cost').value;
  if (!code || !shares || !cost) { alert('请填写完整'); return; }
  const res = await fetch('/portfolio/add', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ code, name, shares: parseInt(shares), cost: parseFloat(cost) })
  });
  const data = await res.json();
  if (data.ok) { location.reload(); }
  else { alert('记录失败：' + (data.error || '未知错误')); }
}
function updateCash() {
  var cash = document.getElementById('cashInput').value;
  if (!cash || cash <= 0) { alert('请输入有效的本金'); return; }
  fetch('/portfolio/set_cash', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ cash: parseFloat(cash) })
  }).then(async r => {
    const data = await r.json();
    if (data.ok) location.reload();
    else alert('设置失败：' + (data.error || '未知错误'));
  });
}
</script>
</body>
</html>
"""

@app.route("/")
def index():
    try:
        cash = float(request.args.get("cash", DEFAULT_CASH))
    except (TypeError, ValueError):
        cash = DEFAULT_CASH
    if cash < 10000:
        cash = 10000
    elif cash > 100000000:
        cash = 100000000

    try:
        portfolio = load_portfolio()
        account = _portfolio_to_account(portfolio)
        # 决策引擎基于用户实际持仓做买卖判断
        d = _get_decision_from_portfolio(portfolio, cash)
        error = None
    except Exception as exc:  # noqa: BLE001
        d = None
        error = f"决策计算失败：{exc}"

    if d is None:
        return render_template_string(
            HTML_TEMPLATE,
            cash=cash,
            n_buy=0, n_sell=0, n_hold=0,
            buys=[], sells=[], holds=[],
            warnings=[],
            next_rebalance="",
            updated_at="",
            news=[],
            error=error,
        )

    return render_template_string(
        HTML_TEMPLATE,
        cash=cash,
        n_buy=len(d.buys), n_sell=len(d.sells), n_hold=len(d.holds),
        buys=d.buys, sells=d.sells, holds=d.holds,
        warnings=d.warnings,
        next_rebalance=d.next_rebalance,
        updated_at=d.date,
        news=getattr(d, "news", []),
        error=None,
    )


def _get_decision_from_portfolio(portfolio: dict, cash: float):
    """基于用户实际持仓档案生成决策。cash 为用户设置的本金。"""
    cfg = load_config(CONFIG_PATH)
    account = _portfolio_to_account(portfolio)
    # 用户设置的本金优先覆盖档案里的 cash（新用户档案里 cash 为 0）
    account["cash"] = float(cash)
    if account.get("init_cash", 0) <= 0:
        account["init_cash"] = float(cash)
    # 决策引擎会读 account.positions，判断持有/卖出，再推荐新买入
    d = decide(cfg, account=account, live=True)
    return d


@app.route("/portfolio")
def portfolio_page():
    portfolio = load_portfolio()
    cash = float(portfolio.get("cash", DEFAULT_CASH) or DEFAULT_CASH)
    return render_template_string(
        PORTFOLIO_TEMPLATE,
        cash=cash,
        positions=portfolio.get("positions", {}),
        n_pos=len(portfolio.get("positions", {})),
    )


@app.route("/portfolio/add", methods=["POST"])
def portfolio_add():
    try:
        data = request.get_json(force=True)
        code = data["code"]
        shares = int(data["shares"])
        cost = float(data["cost"])
        name = data.get("name", "")
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify({"ok": False, "error": f"参数错误：{exc}"}), 400
    pf_add(code, shares, cost, name)
    return jsonify({"ok": True})


@app.route("/portfolio/reduce", methods=["POST"])
def portfolio_reduce():
    try:
        data = request.get_json(force=True)
        code = data["code"]
        shares = data.get("shares")
        shares = int(shares) if shares is not None else None
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify({"ok": False, "error": f"参数错误：{exc}"}), 400
    pf_reduce(code, shares)
    return jsonify({"ok": True})


@app.route("/portfolio/set_cash", methods=["POST"])
def portfolio_set_cash():
    try:
        data = request.get_json(force=True)
        cash = float(data["cash"])
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify({"ok": False, "error": f"参数错误：{exc}"}), 400
    pf_set_cash(cash)
    return jsonify({"ok": True})


@app.route("/panel")
def panel():
    try:
        cash = float(request.args.get("cash", DEFAULT_CASH))
    except (TypeError, ValueError):
        cash = DEFAULT_CASH
    if cash < 10000:
        cash = 10000
    elif cash > 100000000:
        cash = 100000000

    portfolio = load_portfolio()
    account = _portfolio_to_account(portfolio)
    try:
        d = decide(cfg=load_config(CONFIG_PATH), account=account, live=True)
    except Exception as exc:  # noqa: BLE001
        return f"生成面板失败：{exc}", 500

    path = build_panel(d, out_dir=str(OUTPUT_DIR), title="今日操作建议")
    return redirect(f"/{path.name}?cash={cash}")


# ---------------------------------------------------------------- PWA 支持
MANIFEST = {
    "name": "A股决策助手",
    "short_name": "A股助手",
    "description": "每天告诉你买什么、卖什么、持什么",
    "start_url": "/",
    "display": "standalone",
    "orientation": "portrait",
    "background_color": "#0e1116",
    "theme_color": "#161b22",
    "icons": [
        {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"},
    ],
}

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
<rect width="512" height="512" rx="96" fill="#0e1116"/>
<rect x="40" y="40" width="432" height="432" rx="64" fill="#161b22" stroke="#30363d" stroke-width="6"/>
<path d="M110 330 L190 240 L260 290 L400 150" fill="none" stroke="#3fb950" stroke-width="26" stroke-linecap="round" stroke-linejoin="round"/>
<circle cx="400" cy="150" r="22" fill="#3fb950"/>
<text x="256" y="430" font-family="sans-serif" font-size="64" font-weight="bold" fill="#c9d1d9" text-anchor="middle">A股</text>
</svg>"""

SW_JS = """
const CACHE = 'aquant-v1';
const ASSETS = ['/', '/portfolio', '/icon.svg', '/manifest.json'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(ASSETS).catch(() => {})));
  self.skipWaiting();
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET') return;
  e.respondWith(
    fetch(e.request).then(r => {
      const copy = r.clone();
      caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
      return r;
    }).catch(() => caches.match(e.request))
  );
});
"""


@app.route("/manifest.json")
def manifest():
    from flask import Response
    return Response(json.dumps(MANIFEST, ensure_ascii=False),
                    mimetype="application/manifest+json")


@app.route("/icon.svg")
def icon():
    from flask import Response
    return Response(ICON_SVG, mimetype="image/svg+xml")


@app.route("/sw.js")
def service_worker():
    from flask import Response
    return Response(SW_JS, mimetype="application/javascript",
                    headers={"Service-Worker-Allowed": "/"})


@app.route("/<path:filename>")
def static_file(filename):
    return send_from_directory(OUTPUT_DIR, filename)


def main():
    app.run(host="0.0.0.0", port=5000, debug=False)


if __name__ == "__main__":
    main()
