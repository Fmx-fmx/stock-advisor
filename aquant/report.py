"""报告层：生成自包含 HTML（内联 SVG 图表，不依赖 matplotlib / 网络）。"""

from __future__ import annotations

import base64
from pathlib import Path

import numpy as np
import pandas as pd

from .utils import LOG, ensure_dir, fmt_money, resolve


# --------------------------------------------------------------------------
# SVG 折线图
# --------------------------------------------------------------------------
def _svg_line_chart(
    series: dict[str, pd.Series],
    title: str,
    width: int = 900,
    height: int = 320,
    colors: list[str] | None = None,
) -> str:
    colors = colors or ["#2563eb", "#9ca3af", "#dc2626", "#16a34a"]
    pad_l, pad_r, pad_t, pad_b = 60, 20, 34, 36
    iw, ih = width - pad_l - pad_r, height - pad_t - pad_b

    valid = {k: v.dropna() for k, v in series.items()}
    valid = {k: v for k, v in valid.items() if len(v) > 0}
    if not valid:
        return f"<p class='muted'>{title}：无数据</p>"

    idx = None
    for v in valid.values():
        idx = v.index if idx is None else idx.union(v.index)
    assert idx is not None
    idx = idx.sort_values()

    all_vals = np.concatenate([v.reindex(idx).to_numpy(dtype=float) for v in valid.values()])
    all_vals = all_vals[np.isfinite(all_vals)]
    if len(all_vals) == 0:
        return f"<p class='muted'>{title}：无数据</p>"
    vmin, vmax = float(np.min(all_vals)), float(np.max(all_vals))
    if vmax - vmin < 1e-9:
        vmax = vmin + 1.0
    span = vmax - vmin
    vmin -= span * 0.08
    vmax += span * 0.08

    n = len(idx)
    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" class="chart" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{title}">'
    ]
    parts.append(f'<text x="{pad_l}" y="20" class="chart-title">{title}</text>')

    # 网格 + y 轴刻度
    for i in range(5):
        frac = i / 4
        y = pad_t + ih * (1 - frac)
        val = vmin + (vmax - vmin) * frac
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
            f'stroke="#e5e7eb" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad_l - 8}" y="{y + 4:.1f}" class="axis" text-anchor="end">'
            f'{val:,.2f}</text>'
        )

    def x_of(i: int) -> float:
        return pad_l + (iw * i / max(1, n - 1))

    def y_of(v: float) -> float:
        return pad_t + ih * (1 - (v - vmin) / (vmax - vmin))

    # x 轴日期标签（首、中、末）
    for i in (0, n // 2, n - 1):
        label = pd.Timestamp(idx[i]).strftime("%Y-%m")
        parts.append(
            f'<text x="{x_of(i):.1f}" y="{height - 12}" class="axis" '
            f'text-anchor="middle">{label}</text>'
        )

    # 折线
    for k, (name, s) in enumerate(valid.items()):
        color = colors[k % len(colors)]
        vals = s.reindex(idx).to_numpy(dtype=float)
        pts = []
        for i, v in enumerate(vals):
            if np.isfinite(v):
                pts.append(f"{x_of(i):.1f},{y_of(v):.1f}")
        if not pts:
            continue
        parts.append(
            f'<polyline points="{" ".join(pts)}" fill="none" stroke="{color}" '
            f'stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>'
        )

    # 图例
    lx = pad_l + 8
    for k, name in enumerate(valid.keys()):
        color = colors[k % len(colors)]
        parts.append(f'<rect x="{lx}" y="{pad_t - 12}" width="10" height="3" fill="{color}"/>')
        parts.append(
            f'<text x="{lx + 14}" y="{pad_t - 8}" class="legend">{name}</text>'
        )
        lx += 22 + 7 * len(name)

    parts.append("</svg>")
    return "".join(parts)


def _svg_drawdown(equity: pd.DataFrame) -> str:
    nav = equity["nav"].astype(float)
    dd = (nav / nav.cummax() - 1.0) * 100
    return _svg_line_chart({"回撤(%)": dd}, "回撤曲线", height=200, colors=["#dc2626"])


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------
CSS = """
:root{--bg:#f8fafc;--card:#fff;--text:#0f172a;--muted:#64748b;--line:#e2e8f0;
--green:#059669;--red:#dc2626;--blue:#2563eb}
*{box-sizing:border-box}
body{margin:0;padding:24px;background:var(--bg);color:var(--text);
font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.6}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:28px 0 12px;padding-bottom:6px;border-bottom:2px solid var(--line)}
.sub{color:var(--muted);font-size:13px;margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.kpi .label{font-size:12px;color:var(--muted)}
.kpi .value{font-size:20px;font-weight:600;margin-top:4px;font-variant-numeric:tabular-nums}
.pos{color:var(--green)}.neg{color:var(--red)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid var(--line);
font-variant-numeric:tabular-nums}
th{background:#f1f5f9;font-weight:600;color:var(--muted);font-size:12px}
tr:hover td{background:#f8fafc}
.chart{width:100%;height:auto;display:block}
.chart-title{font-size:13px;font-weight:600;fill:#0f172a}
.axis{font-size:11px;fill:#64748b}
.legend{font-size:11px;fill:#64748b}
.muted{color:var(--muted);font-size:13px}
.note{background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:12px 14px;
font-size:13px;color:#78350f}
.tag{display:inline-block;padding:1px 7px;border-radius:4px;font-size:11px;font-weight:600}
.tag-buy{background:#dcfce7;color:#166534}
.tag-sell{background:#fee2e2;color:#991b1b}
"""


def _pct(v: float, digits: int = 2) -> str:
    if v is None or not np.isfinite(v):
        return "—"
    cls = "pos" if v > 0 else ("neg" if v < 0 else "")
    return f'<span class="{cls}">{v * 100:+.{digits}f}%</span>'


def _num(v: float, digits: int = 2) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "—"
    return f"{v:.{digits}f}"


def generate_report(result, cfg: dict, out_path: str | Path | None = None,
                    title: str = "A股量化回测报告") -> Path:
    eq = result.equity
    m = result.metrics
    trades = result.trades

    out_dir = ensure_dir(cfg.get("output", {}).get("dir", "outputs"))
    path = resolve(out_path) if out_path else out_dir / "report.html"

    # --- 净值曲线 ---
    nav_chart = _svg_line_chart(
        {"策略净值": eq["nav"], "基准净值": eq["benchmark"]},
        "策略净值 vs 基准",
    )
    dd_chart = _svg_drawdown(eq)

    # --- KPI ---
    kpis = [
        ("累计收益", _pct(m.get("累计收益"))),
        ("年化收益", _pct(m.get("年化收益"))),
        ("最大回撤", f'<span class="neg">{_pct(m.get("最大回撤"))}</span>'
                    if m.get("最大回撤") else "—"),
        ("夏普比率", _num(m.get("夏普比率"))),
        ("索提诺比率", _num(m.get("索提诺比率"))),
        ("卡玛比率", _num(m.get("卡玛比率"))),
        ("日胜率", f'{_num((m.get("日胜率") or 0) * 100, 1)}%'),
        ("盈亏比", _num(m.get("盈亏比"))),
        ("年化波动", f'{_num((m.get("年化波动") or 0) * 100, 2)}%'),
        ("交易笔数", f"{len(trades)}"),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="label">{k}</div><div class="value">{v}</div></div>'
        for k, v in kpis
    )

    # --- 交易明细 ---
    if not trades.empty:
        show = trades.tail(30).copy()
        show["date"] = pd.to_datetime(show["date"]).dt.strftime("%Y-%m-%d")
        show["side_cn"] = show["side"].map({"buy": "买入", "sell": "卖出"})
        show["tag"] = show["side"].map(
            {"buy": '<span class="tag tag-buy">买入</span>',
             "sell": '<span class="tag tag-sell">卖出</span>'}
        )
        rows = "".join(
            "<tr>"
            f"<td>{r.date}</td><td>{r.code}</td><td>{r.tag}</td>"
            f"<td>{int(r.shares):,}</td><td>{r.price:.2f}</td>"
            f"<td>{r.amount:,.0f}</td><td>{r.fee:.2f}</td>"
            "</tr>"
            for r in show.itertuples()
        )
        trade_html = (
            "<table><thead><tr><th>日期</th><th>代码</th><th>方向</th>"
            "<th>股数</th><th>成交价</th><th>金额</th><th>费用</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
            f"<p class='muted'>仅显示最近 30 笔，共 {len(trades)} 笔。</p>"
        )
    else:
        trade_html = "<p class='muted'>无成交记录。</p>"

    # --- 期末持仓 ---
    pos_html = "<p class='muted'>无持仓。</p>"
    if not result.positions.empty:
        last_date = result.positions["date"].max()
        last = result.positions[result.positions["date"] == last_date].copy()
        total = last["value"].sum()
        if total > 0:
            last["weight"] = last["value"] / total
            last = last.sort_values("value", ascending=False)
            rows = "".join(
                "<tr>"
                f"<td>{r.code}</td><td>{int(r.shares):,}</td>"
                f"<td>{r.price:.2f}</td><td>{r.cost:.2f}</td>"
                f"<td>{r.value:,.0f}</td><td>{r.weight * 100:.1f}%</td>"
                f"<td class='{'pos' if r.pnl >= 0 else 'neg'}'>{r.pnl:,.0f}</td>"
                "</tr>"
                for r in last.itertuples()
            )
            pos_html = (
                f"<table><thead><tr><th>代码</th><th>股数</th><th>现价</th>"
                f"<th>成本</th><th>市值</th><th>权重</th><th>浮动盈亏</th></tr></thead>"
                f"<tbody>{rows}</tbody></table>"
                f"<p class='muted'>持仓日期：{pd.Timestamp(last_date).strftime('%Y-%m-%d')}</p>"
            )

    period = f"{eq.index[0].strftime('%Y-%m-%d')} ~ {eq.index[-1].strftime('%Y-%m-%d')}"
    bench_ret = float(eq["benchmark"].iloc[-1] - 1) if "benchmark" in eq else np.nan
    excess = (m.get("累计收益", 0) - bench_ret) if np.isfinite(bench_ret) else np.nan

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>{title}</h1>
<div class="sub">回测区间 {period} ｜ 股票池 {cfg.get('universe', {}).get('index', 'hs300')}
｜ 初始资金 {fmt_money(eq['equity'].iloc[0])} ｜ 期末 {fmt_money(eq['equity'].iloc[-1])}</div>

<div class="grid">{kpi_html}</div>

<div class="card" style="margin-top:16px">
  <strong>基准对比</strong>
  <p class="muted">基准为全股票池等权每日再平衡。基准累计收益 {_pct(bench_ret)}，
  超额收益 {_pct(excess)}。</p>
</div>

<h2>净值曲线</h2>
<div class="card">{nav_chart}</div>

<h2>回撤</h2>
<div class="card">{dd_chart}</div>

<h2>期末持仓</h2>
<div class="card">{pos_html}</div>

<h2>交易明细</h2>
<div class="card">{trade_html}</div>

<div class="note">
<strong>重要提示</strong>：本报告由历史数据回测生成，用于策略研究与学习。
历史收益不代表未来表现；回测未完全模拟冲击成本、停牌、分红除权等细节，
实盘结果通常显著低于回测。请勿据此直接投入真实资金。
</div>

<p class="muted" style="margin-top:24px;font-size:12px">
生成时间 {pd.Timestamp.now().strftime('%Y-%m-%d %H:%M:%S')} ｜ A股量化模拟系统 v1.0
</p>
</div></body></html>"""

    path.write_text(html, encoding="utf-8")
    LOG.info("HTML 报告已生成: %s", path)
    return path
