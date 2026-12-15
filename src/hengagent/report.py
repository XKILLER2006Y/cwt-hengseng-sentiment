"""Self-contained HTML report: snapshot tables, inline SVG charts, validation."""

from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from pathlib import Path

from . import AUTHOR_EMAIL, AUTHOR_NAME, PROJECT_NAME, VERSION
from .config import Config

POS = "#0f7b5f"
NEG = "#b42318"
INK = "#111827"
MUTED = "#6b7280"
GRID = "#e5e7eb"
ACCENT = "#0b5cab"
NEUTRAL = "#9ca3af"
SOURCE_COLOURS = {"lihkg": "#0b5cab", "naver": "#0f7b5f", "telegram": "#b45309"}

CSS = """
:root{--ink:#111827;--muted:#6b7280;--line:#e5e7eb;--bg:#f8fafc;--card:#fff;--pos:#0f7b5f;--neg:#b42318;--accent:#0b5cab}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.page{max-width:1180px;margin:0 auto;padding:28px 18px 64px}
header{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;border-bottom:2px solid var(--ink);padding-bottom:14px;margin-bottom:18px;flex-wrap:wrap}
h1{font-size:22px;margin:0 0 4px;letter-spacing:-.02em}
.sub{color:var(--muted);font-size:13px}
.author{text-align:right;color:var(--muted);font-size:12.5px}
.author b{color:var(--ink)}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.06em;vertical-align:middle}
.badge.live{background:#dcfce7;color:#14532d;border:1px solid #86efac}
.badge.demo{background:#fef3c7;color:#78350f;border:1px solid #fcd34d}
.banner{border-radius:10px;padding:10px 14px;margin-bottom:18px;font-size:13px}
.banner.demo{background:#fff7ed;border:1px solid #fdba74;color:#9a3412}
.banner.live{background:#ecfdf5;border:1px solid #6ee7b7;color:#065f46}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:16px 0 24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:11px 13px}
.card .label{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em}
.card .value{font-size:21px;font-weight:700;margin-top:2px;letter-spacing:-.02em}
.card .hint{color:var(--muted);font-size:11.5px;margin-top:2px}
h2{font-size:16px;margin:30px 0 8px;letter-spacing:-.01em}
h3{font-size:13.5px;margin:22px 0 8px}
p.muted,.muted{color:var(--muted)}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;border-radius:10px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;min-width:760px}
th,td{padding:8px 9px;text-align:left;border-bottom:1px solid var(--line);vertical-align:middle}
th{font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);background:#f3f4f6;white-space:nowrap}
tr:last-child td{border-bottom:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.ticker{font-weight:700;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px}
.name{color:var(--muted);font-size:12px}
.chip{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600}
.up{background:#dcfce7;color:#14532d}.down{background:#fee2e2;color:#7f1d1d}.flat{background:#e5e7eb;color:#374151}
.pos{color:var(--pos)}.neg{color:var(--neg)}
.sentbar{height:7px;border-radius:4px;background:#e5e7eb;position:relative;min-width:64px}
.sentbar i{position:absolute;top:0;bottom:0;left:50%;border-radius:4px}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.chart{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.chart h4{margin:0 0 2px;font-size:12.5px}
.chart .meta{color:var(--muted);font-size:11px;margin-bottom:4px}
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:11.5px;margin:6px 0 2px}
.legend span{display:inline-flex;align-items:center;gap:5px}
.swatch{width:10px;height:10px;border-radius:2px;display:inline-block}
.note{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:8px;padding:12px 16px;color:#374151}
.note ul{margin:6px 0 0 18px;padding:0}
.note li{margin:3px 0}
footer{margin-top:36px;border-top:1px solid var(--line);padding-top:14px;color:var(--muted);font-size:12px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
code{background:#eef2f7;padding:1px 5px;border-radius:4px;font-size:12px}
@media print{.page{max-width:none}.card,table,.chart{break-inside:avoid}}
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


def _sentiment_cell(score: float) -> str:
    width = max(2.0, min(50.0, abs(score) * 50.0))
    left = 50.0 if score >= 0 else 50.0 - width
    colour = POS if score > 0.05 else NEG if score < -0.05 else NEUTRAL
    return (
        f'<div class="sentbar" title="{score:+.2f}"><i style="left:{left:.1f}%;width:{width:.1f}%;'
        f'background:{colour}"></i></div><span class="muted">{score:+.2f}</span>'
    )


def _scale(values: list[float], low: float, high: float) -> list[float]:
    span = (high - low) or 1.0
    return [(value - low) / span for value in values]


def _price_sentiment_svg(item: dict, width: int = 300, height: int = 74) -> str:
    """Price line with a sentiment strip underneath, both from the same bars."""
    closes = item.get("spark") or []
    sents = item.get("sent_series") or []
    if len(closes) < 2:
        return f'<svg width="{width}" height="{height}" role="img" aria-label="no series"></svg>'
    count = len(closes)
    pad = 6
    plot_h = height * 0.62
    low, high = min(closes), max(closes)
    xs = [pad + index * (width - 2 * pad) / (count - 1) for index in range(count)]
    ys = [plot_h - 4 - value * (plot_h - 8) for value in _scale(closes, low, high)]
    points = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    colour = POS if closes[-1] >= closes[0] else NEG
    line = (
        f'<polyline points="{points}" fill="none" stroke="{colour}" stroke-width="1.6" '
        'stroke-linejoin="round" stroke-linecap="round"/>'
    )
    cells = []
    strip_top = plot_h + 6
    strip_h = height - strip_top - 2
    cell_w = (width - 2 * pad) / max(1, len(sents))
    for index, value in enumerate(sents or []):
        shade = POS if value > 0.05 else NEG if value < -0.05 else NEUTRAL
        opacity = min(0.85, 0.2 + abs(value) * 0.6)
        cells.append(
            f'<rect x="{pad + index * cell_w:.1f}" y="{strip_top}" width="{max(1.0, cell_w - 1):.1f}" '
            f'height="{strip_h}" fill="{shade}" fill-opacity="{opacity:.2f}"/>'
        )
    zero = strip_top + strip_h / 2
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'role="img" aria-label="price and sentiment history">'
        f'<line x1="{pad}" y1="{zero:.1f}" x2="{width - pad}" y2="{zero:.1f}" stroke="{GRID}" stroke-width="1"/>'
        + "".join(cells)
        + line
        + "</svg>"
    )


def _mentions_svg(items: list[dict], width: int = 460, height: int = 0) -> str:
    if not items:
        return ""
    row_h = 22
    label_w = 86
    bar_w = width - label_w - 64
    height = height or (len(items) * row_h + 10)
    largest = max(1, max(sum(item.get("mentions_by_source", {}).values()) for item in items))
    parts: list[str] = []
    for index, item in enumerate(items):
        y = 6 + index * row_h
        counts = item.get("mentions_by_source", {})
        total = sum(counts.values())
        parts.append(
            f'<text x="0" y="{y + 13}" font-size="11" fill="{INK}" '
            f'font-family="ui-monospace,Menlo,monospace">{_esc(item["symbol"].split(".")[0])}</text>'
        )
        offset = label_w
        for source in ("lihkg", "naver", "telegram"):
            count = int(counts.get(source, 0))
            if not count:
                continue
            segment = bar_w * count / largest
            parts.append(
                f'<rect x="{offset:.1f}" y="{y + 3}" width="{max(1.0, segment):.1f}" height="14" '
                f'fill="{SOURCE_COLOURS[source]}"/>'
            )
            offset += segment
        parts.append(
            f'<text x="{label_w + bar_w + 6}" y="{y + 14}" font-size="11" fill="{MUTED}">{total}</text>'
        )
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="mentions per source per asset">' + "".join(parts) + "</svg>"
    )


def _scatter_svg(predictions: list[dict], width: int = 460, height: int = 240) -> str:
    if not predictions:
        return '<p class="muted">No out-of-sample predictions.</p>'
    xs = [row["ridge_ret"] * 10000.0 for row in predictions]
    ys = [row["y_ret"] * 10000.0 for row in predictions]
    extent = max(4.0, sorted(abs(value) for value in xs + ys)[int(len(xs + ys) * 0.97)])
    pad_left, pad_top, pad_right, pad_bottom = 34, 10, 10, 22
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    def sx(value: float) -> float:
        return pad_left + (max(-extent, min(extent, value)) + extent) / (2 * extent) * plot_w

    def sy(value: float) -> float:
        return pad_top + (extent - max(-extent, min(extent, value))) / (2 * extent) * plot_h

    dots = []
    for row in predictions:
        correct = (row["ridge_dir"] == row["y_dir"])
        dots.append(
            f'<circle cx="{sx(row["ridge_ret"] * 10000.0):.1f}" cy="{sy(row["y_ret"] * 10000.0):.1f}" '
            f'r="1.7" fill="{POS if correct else NEG}" fill-opacity="0.45"/>'
        )
    mid_x, mid_y = sx(0), sy(0)
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="predicted versus realised return">'
        f'<rect x="{pad_left}" y="{pad_top}" width="{plot_w}" height="{plot_h}" fill="none" stroke="{GRID}"/>'
        f'<line x1="{pad_left}" y1="{mid_y:.1f}" x2="{width - pad_right}" y2="{mid_y:.1f}" stroke="{GRID}"/>'
        f'<line x1="{mid_x:.1f}" y1="{pad_top}" x2="{mid_x:.1f}" y2="{height - pad_bottom}" stroke="{GRID}"/>'
        f'<line x1="{pad_left}" y1="{height - pad_bottom}" x2="{width - pad_right}" y2="{pad_top}" '
        f'stroke="{MUTED}" stroke-dasharray="3 3" stroke-width="1"/>'
        + "".join(dots)
        + f'<text x="{pad_left}" y="{height - 6}" font-size="10" fill="{MUTED}">predicted, bp</text>'
        + f'<text x="{pad_left}" y="{pad_top - 0}" font-size="10" fill="{MUTED}">realised, bp</text>'
        + "</svg>"
    )


def _row(item: dict) -> str:
    direction = item.get("direction", "flat")
    position = item.get("position", "flat")
    badge = "up" if direction == "up" else "down" if direction == "down" else "flat"
    arrow = "▲" if direction == "up" else "▼" if direction == "down" else "•"
    change = item.get("change", 0.0)
    counts = item.get("mentions_by_source", {})
    daily_dir = item.get("daily_dir") or "—"
    daily_ret = item.get("daily_ret")
    daily_bp = f"{daily_ret * 10000:+.0f} bp" if daily_ret is not None else "—"
    return (
        "<tr>"
        f'<td><div class="ticker">{_esc(item["symbol"])}</div><div class="name">{_esc(item["name"])}</div></td>'
        f'<td class="num">{item["price"]:,.2f}<div class="name">'
        f'{_esc(item["price_ts"].strftime("%m-%d %H:%M"))}Z</div></td>'
        f'<td class="num {"pos" if change >= 0 else "neg"}">{change * 100:+.2f}%</td>'
        f"<td>{_sentiment_cell(float(item.get('sentiment', 0.0)))}</td>"
        f'<td class="num">{counts.get("lihkg", 0)} / {counts.get("naver", 0)} / {counts.get("telegram", 0)}</td>'
        f'<td><span class="chip {badge}">{arrow} {_esc(direction)}</span></td>'
        f'<td><span class="chip {"up" if position == "long" else "down" if position == "short" else "flat"}">'
        f"{_esc(position)}</span></td>"
        f'<td class="num">{item.get("pred_ret", 0.0) * 10000:+.1f} bp</td>'
        f'<td class="num">{item.get("prob", 0.5) * 100:.0f}%</td>'
        f'<td class="num">{_esc(daily_dir)} <span class="muted">{daily_bp}</span></td>'
        f'<td class="num muted">{item.get("support", 0.0):,.2f} / {item.get("resistance", 0.0):,.2f}</td>'
        f"<td>{_price_sentiment_svg(item, width=150, height=40)}</td>"
        "</tr>"
    )


def _exchange_section(exchange: str, items: list[dict], *, sort_key, subtitle: str) -> str:
    if not items:
        return ""
    ordered = sorted(items, key=sort_key)
    rows = "".join(_row(item) for item in ordered)
    return (
        f"<h3>{_esc(exchange)} — {_esc(subtitle)}</h3>"
        '<div class="scroll"><table><thead><tr>'
        "<th>Ticker</th><th class='num'>Price (bar)</th><th class='num'>Δ bar</th><th>Sentiment</th>"
        "<th class='num'>Mentions L/N/T</th><th>Direction</th><th>Position</th>"
        "<th class='num'>n+1 bar</th><th class='num'>P(up)</th><th class='num'>n+1 day</th>"
        "<th class='num'>S / R</th><th>Trend</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _metrics_table(metrics: dict, *, title: str) -> str:
    methods = metrics.get("methods", {})
    if not methods:
        return f"<p class='muted'>No out-of-sample predictions for {_esc(title)}.</p>"
    labels = {
        "ridge": "Ridge regression",
        "logistic": "Logistic direction",
        "majority": "Baseline: majority class",
        "momentum": "Baseline: momentum",
        "always_long": "Baseline: always long",
    }
    rows = []
    for key, label in labels.items():
        summary = methods.get(key)
        if not summary:
            continue
        mae_value = summary.get("mae")
        ic_value = summary.get("ic")
        mae_text = f"{mae_value * 10000:+.1f} bp" if mae_value is not None else "—"
        ic_text = f"{ic_value:+.3f}" if ic_value is not None else "—"
        rows.append(
            "<tr>"
            f"<td>{_esc(label)}</td>"
            f"<td class='num'>{summary['n']}</td>"
            f"<td class='num'>{summary['accuracy'] * 100:.1f}%</td>"
            f"<td class='num'>{mae_text}</td>"
            f"<td class='num'>{ic_text}</td>"
            "</tr>"
        )
    return (
        "<div class='scroll'><table><thead><tr><th>Method</th><th class='num'>n</th>"
        "<th class='num'>Direction acc.</th><th class='num'>MAE</th><th class='num'>Spearman IC</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _daily_exchange_table(rows: list[dict]) -> str:
    if not rows:
        return "<p class='muted'>Not enough daily history in this window.</p>"
    body = "".join(
        f"<tr><td>{_esc(row['exchange'])}</td><td class='num'>{row['n']}</td>"
        f"<td class='num'>{row['accuracy'] * 100:.1f}%</td>"
        f"<td class='num'>{row['mae'] * 10000:+.1f} bp</td>"
        f"<td class='num'>{row['ic']:+.3f}</td></tr>"
        for row in rows
    )
    return (
        "<div class='scroll'><table><thead><tr><th>Exchange</th><th class='num'>n</th>"
        "<th class='num'>Next-day acc.</th><th class='num'>MAE</th><th class='num'>IC</th>"
        f"</tr></thead><tbody>{body}</tbody></table></div>"
    )


def _ablation_table(ablation: dict) -> str:
    if not ablation:
        return "<p class='muted'>Not available.</p>"
    order = (
        ("price_only", "Price only"),
        ("sentiment_only", "Sentiment only"),
        ("both", "Both"),
    )
    rows = []
    for key, label in order:
        block = ablation.get(key) or {}
        ridge = block.get("ridge") or {}
        logistic = block.get("logistic") or {}
        if not ridge:
            continue
        rows.append(
            f"<tr><td>{label}</td><td class='num'>{block.get('features', 0)}</td>"
            f"<td class='num'>{ridge['accuracy'] * 100:.1f}%</td>"
            f"<td class='num'>{ridge['ic']:+.3f}</td>"
            f"<td class='num'>{ridge['mae'] * 10000:+.1f} bp</td>"
            f"<td class='num'>{logistic['accuracy'] * 100:.1f}%</td></tr>"
        )
    if not rows:
        return "<p class='muted'>Not available.</p>"
    return (
        "<div class='scroll'><table><thead><tr><th>Feature set</th><th class='num'>Cols</th>"
        "<th class='num'>Ridge acc.</th><th class='num'>Ridge IC</th><th class='num'>Ridge MAE</th>"
        f"<th class='num'>Logistic acc.</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _importance_table(importance: list[dict]) -> str:
    if not importance:
        return "<p class='muted'>Not available.</p>"
    rows = "".join(
        f"<tr><td><code>{_esc(item['feature'])}</code></td>"
        f"<td class='num'>{item['weight'] * 10000:+.1f}</td></tr>"
        for item in importance[:14]
    )
    return (
        "<div class='scroll'><table><thead><tr><th>Feature</th><th class='num'>Ridge weight (bp per SD)</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _source_counts(posts: list) -> dict[str, int]:
    counts: dict[str, int] = {}
    for post in posts:
        counts[post.source] = counts.get(post.source, 0) + 1
    return counts


def render_report(
    *,
    config: Config,
    posts: list,
    news: list,
    latest: list[dict],
    metrics: dict,
    daily: dict,
    mode: str,
    generated_at: datetime | None = None,
    window: str = "",
    ablation: dict | None = None,
) -> str:
    stamp = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    is_live = mode == "live"
    counts = _source_counts(posts)
    source_text = " · ".join(f"{name} {count}" for name, count in sorted(counts.items())) or "none"

    methods = metrics.get("methods", {})
    headline = methods.get("logistic") or methods.get("ridge") or {}
    baseline = methods.get("majority") or {}
    daily_methods = daily.get("methods", {})
    daily_headline = daily_methods.get("ridge") or {}
    daily_baseline = daily_methods.get("majority") or {}

    label = "LIVE" if is_live else "DEMO"
    badge_class = "live" if is_live else "demo"
    banner_class = "live" if is_live else "demo"
    if is_live:
        banner = (
            f'<div class="banner live"><b>LIVE DATA.</b> LIHKG, Naver and Telegram public endpoints, '
            f'RSS news and Yahoo bars, pulled {stamp:%Y-%m-%d %H:%M} UTC. Window {_esc(window)}. '
            "Metrics are out of sample.</div>"
        )
    else:
        banner = (
            '<div class="banner demo"><b>DEMO — SYNTHETIC DATA.</b> Every number below comes from the '
            "deterministic fixture generator with a planted weak signal, not from live markets. It proves "
            "the pipeline, the alignment and the walk-forward logic. Run <code>python run.py run</code> "
            "for live output from free public endpoints.</div>"
        )

    exchanges = config.exchanges
    mention_sections = []
    sentiment_sections = []
    for exchange in exchanges:
        items = [item for item in latest if item["exchange"] == exchange]
        mention_sections.append(
            _exchange_section(
                exchange,
                items,
                sort_key=lambda item: (-int(item.get("mentions", 0)), -item.get("sentiment", 0.0), item["symbol"]),
                subtitle="ranked by social mentions",
            )
        )
        sentiment_sections.append(
            _exchange_section(
                exchange,
                items,
                sort_key=lambda item: (-item.get("sentiment", 0.0), -int(item.get("mentions", 0)), item["symbol"]),
                subtitle="ranked by sentiment score",
            )
        )

    chart_cards = "".join(
        '<div class="chart">'
        f'<h4>{_esc(item["symbol"])} <span class="muted">{_esc(item["name"])}</span></h4>'
        f'<div class="meta">price line, last {len(item.get("spark") or [])} bars · sentiment strip '
        f'(green positive, red negative)</div>'
        f'{_price_sentiment_svg(item, width=320, height=78)}'
        "</div>"
        for item in sorted(latest, key=lambda item: (item["exchange"], item["symbol"]))
    )

    per_exchange_svg = "".join(
        f'<div class="chart"><h4>{_esc(exchange)}</h4>'
        f'<div class="meta">mentions per source, click-free stacked bars</div>'
        f'{_mentions_svg([item for item in latest if item["exchange"] == exchange], width=430)}</div>'
        for exchange in exchanges
    )

    predictions = metrics.get("predictions", [])
    hit = sum(1 for row in predictions if row["ridge_dir"] == row["y_dir"])
    hit_text = f"{hit / len(predictions) * 100:.1f}%" if predictions else "—"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(PROJECT_NAME)} — {_esc(AUTHOR_NAME)}</title>
<meta name="author" content="{_esc(f'{AUTHOR_NAME} <{AUTHOR_EMAIL}>')}">
<style>{CSS}</style>
</head>
<body>
<div class="page">
<header>
  <div>
    <h1>{_esc(PROJECT_NAME)} <span class="badge {badge_class}">{label}</span></h1>
    <div class="sub">HKEX + KRX · 5 assets per exchange · {_esc(window or "10-day window")} · 60-minute bars
    · social: LIHKG, Naver, Telegram · news: RSS · prices: Yahoo</div>
  </div>
  <div class="author"><b>{_esc(AUTHOR_NAME)}</b><br>{_esc(AUTHOR_EMAIL)}<br>
  generated {stamp.strftime("%Y-%m-%d %H:%M UTC")} · v{_esc(VERSION)}</div>
</header>
{banner}
<div class="cards">
  <div class="card"><div class="label">Assets</div><div class="value">{len(config.assets)}</div>
    <div class="hint">{len(exchanges)} exchanges</div></div>
  <div class="card"><div class="label">Social posts</div><div class="value">{len(posts):,}</div>
    <div class="hint">{_esc(source_text)}</div></div>
  <div class="card"><div class="label">News docs</div><div class="value">{len(news):,}</div>
    <div class="hint">{_esc("Yahoo / Google RSS" if is_live else "synthetic news fixture")}</div></div>
  <div class="card"><div class="label">Direction acc. (n+1 bar)</div>
    <div class="value">{_pct(headline.get("accuracy", 0.0)) if headline else "—"}</div>
    <div class="hint">majority {_pct(baseline.get("accuracy", 0.0)) if baseline else "—"}</div></div>
  <div class="card"><div class="label">Direction acc. (n+1 day)</div>
    <div class="value">{_pct(daily_headline.get("accuracy", 0.0)) if daily_headline else "—"}</div>
    <div class="hint">majority {_pct(daily_baseline.get("accuracy", 0.0)) if daily_baseline else "—"}</div></div>
  <div class="card"><div class="label">Out-of-sample rows</div>
    <div class="value">{metrics.get("n", 0):,}</div>
    <div class="hint">{daily.get("n", 0):,} daily · {_esc(label)}</div></div>
</div>

<h2>Snapshot — latest bar per asset</h2>
<p class="muted">Direction is the sign of the ridge next-bar return; position applies a transaction-cost
band (≥10 bp and logistic probability ≥0.55 long / ≤0.45 short). S/R is the recent 12-bar swing high/low
clipped by the classic pivot S1/R1.</p>
{"".join(mention_sections)}
<h3 style="margin-top:26px">Same tickers, sentiment first</h3>
{"".join(sentiment_sections)}

<h2>Charts</h2>
<div class="legend">
  <span><i class="swatch" style="background:{SOURCE_COLOURS['lihkg']}"></i>LIHKG</span>
  <span><i class="swatch" style="background:{SOURCE_COLOURS['naver']}"></i>Naver</span>
  <span><i class="swatch" style="background:{SOURCE_COLOURS['telegram']}"></i>Telegram</span>
</div>
<div class="charts">{chart_cards}</div>

<h3 style="margin-top:26px">Mentions per source</h3>
<div class="charts">{per_exchange_svg}</div>

<h2>Prediction vs outcome</h2>
<div class="charts">
  <div class="chart"><h4>Ridge predicted vs realised (next bar)</h4>
  <div class="meta">{hit_text} of {len(predictions):,} out-of-sample bars fall in the correct half-plane</div>
  {_scatter_svg(predictions)}</div>
  <div class="chart"><h4>How to read it</h4>
  <div class="meta">Each dot is one bar. Correct direction sits top-right or bottom-left of the dashed
  diagonal; the dashed line is perfect foresight. Spread around the centre is the honest noise.</div>
  </div>
</div>

<h2>Validation — next bar (60 minutes)</h2>
<p class="muted">Chronological walk-forward: a prediction at bar t is made by a model trained only on bars
with timestamps at least one bar earlier. No shuffle, no overlap.</p>
{_metrics_table(metrics, title="next bar")}

<h2>Validation — next trading day</h2>
<p class="muted">Features from the last bar of each local trading date; target is the close-to-close return
to the next trading date. Training only uses dates strictly before the test date. This covers the
"n+1 = next session" reading of the brief.</p>
{_metrics_table(daily, title="next day")}
<h3>By exchange</h3>
{_daily_exchange_table(daily.get("per_exchange", []))}

<h2>Does sentiment add anything?</h2>
<p class="muted">Identical walk-forward splits, embargo and targets — the only variable is the feature set.
Price-only is the bar series alone; sentiment-only is every text-derived column; both is what the headline
result uses. If sentiment-only cannot beat price-only here, the social layer is not earning its place.</p>
{_ablation_table(ablation or {})}

<h2>What the model uses</h2>
{_importance_table(metrics.get("importance", []))}

<div class="note">
<b>Boundaries of this result.</b>
<ul>
  <li>Ten calendar days is a demonstration window; confidence intervals are wide by construction.</li>
  <li>Social sentiment is noisy and non-representative; engagement counts are snapshots.</li>
  <li>Directional accuracy above the majority baseline is necessary, not sufficient: no fees, slippage or
  borrow costs are modelled beyond the 10 bp position band.</li>
  <li>Signals are research output, not investment advice.</li>
</ul>
</div>

<footer>
  <div>Built by <b>{_esc(AUTHOR_NAME)}</b> · {_esc(AUTHOR_EMAIL)}</div>
  <div>{_esc(PROJECT_NAME)} · CWT intern assessment · {_esc(VERSION)}</div>
</footer>
</div>
</body>
</html>
"""


def write_report(path: Path | str, markup: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markup, encoding="utf-8")
    return target
