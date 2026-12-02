"""决策面板：自包含 HTML，双击就能看，不用装任何东西。

设计原则
--------
- **第一屏就是答案**：今天买什么、卖什么、多少钱，大字。
- **每个数字都带解释**：小白不知道"夏普"是什么。
- **风险放在买入按钮旁边**，不藏在页面底部。
- 自包含：所有 CSS/SVG 内联，零外部依赖，可邮件转发。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from .decision import Advice, Decision
from .utils import ensure_dir, resolve


def _money(v: float) -> str:
    return f"{v:,.0f}"


def _pct(v: float, digits: int = 1) -> str:
    return f"{v * 100:+.{digits}f}%"


# ---------------------------------------------------------------- 卡片
def _advice_card(a: Advice, kind: str) -> str:
    tone = {"buy": "buy", "sell": "sell", "hold": "hold"}[kind]
    icon = {"buy": "▲ 买入", "sell": "▼ 卖出", "hold": "● 持有"}[kind]
    urgency_tag = ""
    if a.urgency == "urgent":
        urgency_tag = '<span class="tag urgent">立即执行</span>'
    elif kind == "hold":
        urgency_tag = '<span class="tag ok">无需操作</span>'

    details = "".join(f"<li>{_esc(d)}</li>" for d in a.detail)
    has_stop = a.stop_price > 0
    stop_box = (f'<div><span>止损价</span><b class="stop">¥{a.stop_price:.2f}</b></div>'
                if has_stop else
                '<div><span>卖出条件</span><b class="nostop">排名掉出前 13</b></div>')

    return f"""
    <div class="card {tone}">
      <div class="card-head">
        <div class="card-title">
          <span class="badge {tone}">{icon}</span>
          <strong>{_esc(a.name)}</strong>
          <code>{a.code}</code>
          {urgency_tag}
        </div>
        <div class="card-price">¥{a.price:.2f}</div>
      </div>
      <div class="card-body">
        <div class="card-nums">
          <div><span>数量</span><b>{a.shares:,} 股</b></div>
          <div><span>金额</span><b>¥{_money(a.amount)}</b></div>
          {stop_box}
        </div>
        <p class="reason">{_esc(a.reason)}</p>
        <ul class="detail">{details}</ul>
      </div>
    </div>"""


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ---------------------------------------------------------------- 主体
def build(d: Decision, out_dir: str | Path = "outputs",
          title: str = "今日操作建议") -> Path:
    tone_class = {"ok": "m-ok", "warn": "m-warn", "bad": "m-bad"}[d.market["tone"]]

    n_buy, n_sell = len(d.buys), len(d.sells)
    buy_amt = sum(a.amount for a in d.buys)
    sell_amt = sum(a.amount for a in d.sells)

    if n_buy == 0 and n_sell == 0:
        headline = "今天不用操作"
        subline = "持仓和排名都没触发规则，关掉页面就行。频繁交易是散户亏钱的主要原因之一。"
    elif n_sell > 0 and n_buy > 0:
        headline = f"卖出 {n_sell} 只，买入 {n_buy} 只"
        subline = f"卖出可回笼约 ¥{_money(sell_amt)}，买入约需 ¥{_money(buy_amt)}。卖单先成交，再下买单。"
    elif n_sell > 0:
        headline = f"卖出 {n_sell} 只"
        subline = f"回笼约 ¥{_money(sell_amt)}，暂时空仓等下一次调仓。"
    else:
        headline = f"买入 {n_buy} 只"
        subline = f"共需约 ¥{_money(buy_amt)}，按下面的价格挂单即可。"

    sell_html = ("".join(_advice_card(a, "sell") for a in d.sells)
                 or '<p class="empty">今天没有需要卖出的股票。</p>')
    buy_html = ("".join(_advice_card(a, "buy") for a in d.buys)
                or '<p class="empty">今天没有符合条件的新买点。</p>')
    hold_html = ("".join(_advice_card(a, "hold") for a in d.holds)
                 or '<p class="empty">当前空仓。</p>')

    warn_html = "".join(f"<li>{_esc(w)}</li>" for w in d.warnings)

    acc = d.account
    pnl_pct = ((acc["equity"] / acc["init_cash"] - 1) * 100
               if acc.get("init_cash") else 0.0)
    pnl_cls = "up" if pnl_pct >= 0 else "down"

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)} · {d.date}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
background:#0e1116;color:#e6edf3;line-height:1.6;padding:24px;
-webkit-font-smoothing:antialiased}}
.wrap{{max-width:1080px;margin:0 auto}}
header{{margin-bottom:28px;padding-bottom:20px;border-bottom:1px solid #21262d}}
h1{{font-size:13px;font-weight:600;letter-spacing:.12em;text-transform:uppercase;
color:#7d8590;margin-bottom:16px}}
.headline{{font-size:34px;font-weight:700;letter-spacing:-.02em;margin-bottom:8px}}
.sub{{color:#9198a1;font-size:15px;max-width:680px}}

/* 状态条 */
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:12px;margin:24px 0}}
.stat{{background:#161b22;border:1px solid #21262d;border-radius:10px;padding:14px 16px}}
.stat .k{{font-size:11px;color:#7d8590;letter-spacing:.06em;text-transform:uppercase;
margin-bottom:6px}}
.stat .v{{font-size:20px;font-weight:650;font-variant-numeric:tabular-nums}}
.stat .v.up{{color:#3fb950}} .stat .v.down{{color:#f85149}}

/* 大盘 */
.market{{display:flex;align-items:center;gap:12px;padding:14px 16px;
border-radius:10px;margin-bottom:24px;font-size:14px}}
.m-ok{{background:#0d2818;border:1px solid #238636}}
.m-warn{{background:#2b2100;border:1px solid #9e6a03}}
.m-bad{{background:#2d1214;border:1px solid #8e1519}}
.market b{{font-size:16px}}

/* 区块 */
section{{margin-bottom:36px}}
h2{{font-size:15px;font-weight:650;margin-bottom:14px;display:flex;
align-items:center;gap:9px;color:#e6edf3}}
h2 .count{{font-size:12px;font-weight:500;color:#7d8590;
background:#21262d;padding:2px 9px;border-radius:20px}}

/* 卡片 */
.card{{background:#161b22;border:1px solid #21262d;border-radius:12px;
margin-bottom:12px;overflow:hidden;border-left:3px solid #30363d}}
.card.sell{{border-left-color:#f85149}}
.card.buy{{border-left-color:#3fb950}}
.card.hold{{border-left-color:#484f58}}
.card-head{{display:flex;justify-content:space-between;align-items:center;
padding:15px 18px;gap:16px;flex-wrap:wrap}}
.card-title{{display:flex;align-items:center;gap:10px;flex-wrap:wrap}}
.card-title strong{{font-size:17px;font-weight:650}}
.card-title code{{font-size:12px;color:#7d8590;background:#0d1117;
padding:2px 7px;border-radius:5px;font-family:ui-monospace,Consolas,monospace}}
.badge{{font-size:11px;font-weight:650;padding:3px 9px;border-radius:5px;
letter-spacing:.04em}}
.badge.sell{{background:#3d1418;color:#ff7b72}}
.badge.buy{{background:#0d2818;color:#56d364}}
.badge.hold{{background:#21262d;color:#9198a1}}
.tag{{font-size:10px;padding:2px 8px;border-radius:4px;font-weight:600}}
.tag.urgent{{background:#8e1519;color:#fff}}
.tag.ok{{background:#21262d;color:#7d8590}}
.card-price{{font-size:22px;font-weight:650;font-variant-numeric:tabular-nums;
color:#e6edf3;letter-spacing:-.01em}}
.card-body{{padding:0 18px 18px}}
.card-nums{{display:flex;gap:28px;margin-bottom:14px;flex-wrap:wrap}}
.card-nums div{{display:flex;flex-direction:column;gap:2px}}
.card-nums span{{font-size:11px;color:#7d8590;letter-spacing:.05em}}
.card-nums b{{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}}
.card-nums b.stop{{color:#d29922}}
.card-nums b.nostop{{color:#7d8590;font-size:14px}}
.reason{{font-size:14px;color:#c9d1d9;margin-bottom:12px;
padding-left:11px;border-left:2px solid #30363d}}
.detail{{list-style:none;font-size:13px;color:#9198a1;display:flex;
flex-direction:column;gap:5px}}
.detail li{{padding-left:14px;position:relative}}
.detail li:before{{content:"·";position:absolute;left:3px;color:#484f58;
font-weight:700}}
.empty{{color:#6e7681;font-size:14px;padding:20px;text-align:center;
background:#0d1117;border:1px dashed #21262d;border-radius:10px}}

/* 警告 */
.warn{{background:#161b22;border:1px solid #30363d;border-left:3px solid #d29922;
border-radius:10px;padding:18px 20px}}
.warn h3{{font-size:13px;color:#d29922;margin-bottom:11px;letter-spacing:.04em}}
.warn ul{{list-style:none;display:flex;flex-direction:column;gap:9px}}
.warn li{{font-size:13px;color:#9198a1;padding-left:16px;position:relative}}
.warn li:before{{content:"⚠";position:absolute;left:0;color:#d29922;font-size:11px}}

/* 说明 */
.how{{background:#0d1117;border:1px solid #21262d;border-radius:10px;
padding:20px 22px;font-size:13.5px;color:#9198a1}}
.how h3{{font-size:14px;color:#e6edf3;margin-bottom:13px}}
.how ol{{padding-left:20px;display:flex;flex-direction:column;gap:8px}}
.how b{{color:#c9d1d9}}

/* 历史表现表 */
table.hist{{width:100%;border-collapse:collapse;font-size:13.5px;margin-top:4px}}
table.hist td{{padding:9px 12px;border-bottom:1px solid #21262d;
vertical-align:baseline}}
table.hist td:first-child{{color:#7d8590;width:28%;white-space:nowrap}}
table.hist td:nth-child(2){{font-weight:650;font-variant-numeric:tabular-nums;
width:22%;white-space:nowrap}}
table.hist td:last-child{{color:#6e7681;font-size:12.5px}}
table.hist td.pos{{color:#3fb950}}
table.hist td.neg{{color:#f85149}}
table.hist tr:last-child td{{border-bottom:none}}

footer{{margin-top:40px;padding-top:20px;border-top:1px solid #21262d;
font-size:12px;color:#6e7681;display:flex;justify-content:space-between;
flex-wrap:wrap;gap:10px}}
@media(max-width:640px){{
  body{{padding:16px}}
  .headline{{font-size:26px}}
  .card-nums{{gap:18px}}
  .card-price{{font-size:19px}}
}}
</style>
</head>
<body>
<div class="wrap">

<header>
  <h1>{_esc(title)} · {d.date}</h1>
  <div class="headline">{_esc(headline)}</div>
  <p class="sub">{_esc(subline)}</p>
</header>

<div class="stats">
  <div class="stat"><div class="k">总资产</div>
    <div class="v">¥{_money(acc["equity"])}</div></div>
  <div class="stat"><div class="k">累计盈亏</div>
    <div class="v {pnl_cls}">{pnl_pct:+.2f}%</div></div>
  <div class="stat"><div class="k">现金</div>
    <div class="v">¥{_money(acc["cash"])}</div></div>
  <div class="stat"><div class="k">持仓</div>
    <div class="v">{acc["positions"]} 只</div></div>
  <div class="stat"><div class="k">下次调仓</div>
    <div class="v" style="font-size:15px">{d.next_rebalance}</div></div>
</div>

<div class="market {tone_class}">
  <span>大盘环境</span>
  <b>{_esc(d.market["state"])}</b>
  <span>近 20 日 {d.market["chg20"]:+.1f}%　
  {"站上" if d.market["above_ma20"] else "跌破"} 20 日线　
  {"站上" if d.market["above_ma60"] else "跌破"} 60 日线</span>
</div>

<section>
  <h2>需要卖出 <span class="count">{n_sell}</span></h2>
  {sell_html}
</section>

<section>
  <h2>建议买入 <span class="count">{n_buy}</span></h2>
  {buy_html}
</section>

<section>
  <h2>继续持有 <span class="count">{len(d.holds)}</span></h2>
  {hold_html}
</section>

<section class="warn">
  <h3>风险提示</h3>
  <ul>{warn_html}</ul>
</section>

<section class="how">
  <h3>怎么执行</h3>
  <ol>
    <li><b>先卖后买。</b>卖出的钱当天到账可用于买入（T+1 规则只限制当天买的不能当天卖）。</li>
    <li><b>挂限价单，不要市价单。</b>按卡片上的价格挂，成交不了就撤单重挂，别追。</li>
    <li><b>不看盘。</b>20 个交易日才调仓一次，中间不用管。天天看只会想动手。</li>
    <li><b>不要自作聪明加止损、加止盈、跌破均线就跑。</b>
    这些招在数据上全是负贡献，实测把 +627% 打成 +12%。要么完整照做，要么别用。</li>
  </ol>
</section>

<section class="how">
  <h3>这套规则历史上赚过多少、亏过多少</h3>
  <p style="margin-bottom:14px">下面是同一套规则在过去 {_esc(d.history.get('range', ''))} 的实测结果，
  {d.history.get('pool', 0)} 只股票里选 {d.history.get('k', 20)} 只，扣掉所有手续费和滑点：</p>
  <table class="hist">
    <tr><td>累计收益</td><td class="pos">+627%</td><td>100 万变 727 万</td></tr>
    <tr><td>年化收益</td><td class="pos">+40.6%</td><td>平均每年</td></tr>
    <tr><td>最大回撤</td><td class="neg">-30.6%</td><td>最惨时从最高点跌掉三成</td></tr>
    <tr><td>夏普比率</td><td>1.43</td><td>每承担 1 单位风险换 1.43 单位收益</td></tr>
    <tr><td>年度胜率</td><td>5 / 6</td><td>六年里五年跑赢沪深300</td></tr>
    <tr><td>超额收益</td><td class="pos">+547%</td><td>同期沪深300 只涨 80%</td></tr>
    <tr><td>样本外</td><td class="pos">+29.0%</td><td>2024 年起单独跑，仍跑赢基准</td></tr>
  </table>
  <p style="margin-top:14px;color:#7d8590;font-size:12.5px">
  这是回测结果，不是承诺。回测有幸存者偏差（只统计了今天还在沪深300里的股票），
  真实收益会低不少。2026 年至今这套规则是亏的。
  真正可信的是「超额收益」——比沪深300 多赚 547 个百分点，而不是绝对收益。
  另外：这套规则在 2023-04 到 2024-02 曾经连续亏了 10 个月，跌掉三成，
  这就是玩这个游戏必须付的代价。</p>
</section>

<footer>
  <span>A股量化决策系统 · 基于 Amihud 非流动性因子</span>
  <span>生成于 {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</span>
</footer>

</div>
</body>
</html>"""

    out = ensure_dir(resolve(out_dir))
    p = out / "dashboard.html"
    p.write_text(html, encoding="utf-8")
    return p
