"""Building blocks of the analysis report page: style, cover, metric cards, cards, tables, charts, thumbnail grid.

Every block returns an HTML string and uses only the styles in ``STYLE``, so a later analysis phase (for example
the screenshot comparison) composes its section from the same blocks and looks like the rest of the page. Charts are
inline SVG drawn here; nothing is fetched from the network.

Colours: one accent (blue) and neutral greys for the page and single-series charts. A stacked chart that must tell
parts apart takes the validated categorical slots in their fixed order (blue, orange, aqua, yellow, magenta, green),
and every chart that uses them also has a legend and a table beside it.
"""

import html
import math

ACCENT = "#2370cd"
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17")
INK, MUTED, FAINT, LINE, SURFACE, SOFT = "#191919", "#5f6672", "#8a909a", "#e7e7e7", "#ffffff", "#f5f6f8"
OTHER = "#c5cad1"  # the neutral part "other" of a stacked bar
FONT = '-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC",sans-serif'

STYLE = f"""
:root{{--ink:{INK};--muted:{MUTED};--faint:{FAINT};--line:{LINE};--surface:{SURFACE};--soft:{SOFT};--accent:{ACCENT};
--accent-soft:#e8f1fc;--radius:10px}}
*{{box-sizing:border-box}}
html{{scroll-behavior:smooth}}
body{{margin:0;background:var(--soft);color:var(--ink);font:14px/1.7 {FONT};-webkit-font-smoothing:antialiased}}
.layout{{display:grid;grid-template-columns:220px minmax(0,1fr);max-width:1360px;margin:0 auto}}
.nav{{position:sticky;top:0;align-self:start;height:100vh;overflow:auto;padding:36px 18px 24px 28px}}
.nav .brand{{font-size:12px;letter-spacing:.08em;color:var(--faint);text-transform:uppercase;margin-bottom:18px}}
.nav a{{display:block;padding:6px 10px;margin:2px 0;border-radius:6px;color:var(--muted);text-decoration:none;font-size:13px}}
.nav a:hover{{background:var(--surface);color:var(--ink)}}
.page{{padding:36px 40px 72px 16px;min-width:0}}
.cover{{background:var(--surface);border-radius:var(--radius);padding:34px 36px 28px;border:1px solid var(--line)}}
.cover .eyebrow{{font-size:12px;letter-spacing:.08em;color:var(--accent);font-weight:600}}
.cover h1{{font-size:30px;line-height:1.3;margin:6px 0 4px;font-weight:650;letter-spacing:-.01em}}
.cover .lead{{font-size:16px;color:var(--muted);margin:0}}
.cover .meta{{display:flex;flex-wrap:wrap;gap:8px 28px;margin-top:20px;padding-top:16px;border-top:1px solid var(--line);
font-size:13px;color:var(--muted)}}
.cover .meta b{{color:var(--ink);font-weight:550;margin-left:6px}}
.cover .head{{display:flex;gap:20px;align-items:center}}
.cover .head img{{width:68px;height:68px;border-radius:16px;border:1px solid var(--line)}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(112px,1fr));gap:10px;margin:18px 0}}
.kpi{{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px 14px;min-width:0}}
.kpi .label{{font-size:12px;color:var(--muted)}}
.kpi .value{{font-size:20px;font-weight:620;line-height:1.4;margin-top:2px;white-space:nowrap}}
.kpi .note{{font-size:12px;color:var(--faint)}}
section{{margin-top:44px;scroll-margin-top:16px}}
section>h2{{font-size:20px;font-weight:650;margin:0 0 14px;letter-spacing:-.005em}}
h3{{font-size:15px;font-weight:620;margin:22px 0 10px}}
.card{{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:20px 24px}}
.card+.card,.card+.grid,.grid+.card{{margin-top:16px}}
.overview p{{margin:6px 0}}
.grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}}
.grid>.card{{margin:0}}
table.data{{width:100%;border-collapse:collapse;font-size:13.5px}}
table.data th{{text-align:left;font-weight:600;color:var(--muted);font-size:12.5px;padding:9px 12px;border-bottom:1px solid var(--line);
background:var(--soft);white-space:nowrap}}
table.data td{{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}}
table.data tr:last-child td{{border-bottom:0}}
table.data .num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
table.data th.num{{text-align:right}}
table.data td.key{{color:var(--muted);white-space:nowrap;width:1%}}
table.data .note{{color:var(--muted);font-size:12.5px}}
.list{{margin:4px 0;padding-left:20px}}.list li{{margin:4px 0}}
.muted{{color:var(--muted)}}
.tag{{display:inline-block;padding:0 8px;border-radius:999px;background:var(--accent-soft);color:var(--accent);font-size:12px;line-height:20px}}
figure.chart{{margin:0}}
figure.chart figcaption{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:8px}}
figure.chart figcaption b{{font-size:14px;font-weight:620}}
figure.chart figcaption span{{font-size:12px;color:var(--faint)}}
figure.chart svg{{width:100%;height:auto;display:block}}
figure.chart svg text{{font-family:{FONT};font-variant-numeric:tabular-nums}}
.legend{{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12px;color:var(--muted);margin:2px 0 8px}}
.legend i{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}}
.thumbs{{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px}}
.thumb{{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden}}
.thumb img{{display:block;width:100%;aspect-ratio:var(--ratio,9/16);object-fit:cover;background:var(--soft)}}
.thumb figcaption{{padding:8px 10px;font-size:12.5px}}
.thumb figcaption .note{{display:block;color:var(--faint);font-size:12px}}
section.weak>h2{{font-size:16px;color:var(--muted)}}
section.weak .card{{background:transparent;border-style:dashed;color:var(--muted);font-size:13px}}
.footer{{margin-top:36px;font-size:12px;color:var(--faint)}}
.spacer{{height:22px}}
@media (max-width:1100px){{.layout{{display:block}}.nav{{position:sticky;top:0;z-index:2;height:auto;display:flex;gap:4px;overflow-x:auto;
padding:10px 16px;background:rgba(245,246,248,.96);border-bottom:1px solid var(--line)}}.nav .brand{{display:none}}
.nav a{{white-space:nowrap;margin:0}}.page{{padding:20px 16px 56px}}.grid{{grid-template-columns:1fr}}}}
@media (max-width:640px){{.cover{{padding:24px 20px}}.cover h1{{font-size:24px}}.card{{padding:16px}}}}
@media print{{@page{{size:A4;margin:14mm 12mm}}body{{background:#fff;font-size:12px}}.layout{{display:block}}.nav{{display:none}}
.page{{padding:0}}.cover,.card,.kpi,.thumb{{border-color:#d9d9d9}}section{{margin-top:22px}}
.card,.kpi,figure.chart,.thumb,table.data tr{{break-inside:avoid}}section>h2,h3{{break-after:avoid}}
.grid{{grid-template-columns:1fr}}a{{color:inherit;text-decoration:none}}}}
"""


def e(value):
    return html.escape("" if value is None else str(value))


def number(value):
    return "" if value is None else f"{value:,}"


def size(value):
    if value is None:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024


def compact(value):
    """A large count for a card: 1,284 / 12.9K / 4.2M."""
    if value is None:
        return "—"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if value >= 100_000:
        return f"{value / 1000:.0f}K"
    return f"{value:,}"


# -- page blocks ----------------------------------------------------------------------------------------------------


def cover(title, lead, meta, eyebrow="GREA 分析报告", icon=None):
    """Title block. ``meta``: [(label, value)] shown in one row below."""
    picture = f'<img alt="" src="data:{e(icon["mime"])};base64,{e(icon["data"])}">' if icon else ""
    items = "".join(f"<span>{e(label)}<b>{e(value)}</b></span>" for label, value in meta if value)
    return (f'<header class="cover"><div class="head">{picture}<div><div class="eyebrow">{e(eyebrow)}</div>'
            f'<h1>{e(title)}</h1><p class="lead">{e(lead)}</p></div></div><div class="meta">{items}</div></header>')


def kpis(cards):
    """Metric cards. ``cards``: [(label, value text, note or None)]; cards without a value are left out."""
    body = "".join(f'<div class="kpi"><div class="label">{e(label)}</div><div class="value">{e(value)}</div>'
                   + (f'<div class="note">{e(note)}</div>' if note else "") + "</div>"
                   for label, value, note in cards if value not in (None, "", "—"))
    return f'<div class="kpis">{body}</div>' if body else ""


def card(body, cls=""):
    return f'<div class="card {cls}">{body}</div>'


def grid(*blocks):
    return '<div class="grid">' + "".join(blocks) + "</div>"


def data_table(head, rows, numeric=(), key_column=False):
    """A table of already escaped cells. ``numeric``: indexes of right-aligned number columns."""
    cells = "".join(f'<th class="num">{e(name)}</th>' if index in numeric else f"<th>{e(name)}</th>"
                    for index, name in enumerate(head))
    body = "".join("<tr>" + "".join(
        f'<td class="num">{cell}</td>' if index in numeric else
        f'<td class="key">{cell}</td>' if key_column and index == 0 else f"<td>{cell}</td>"
        for index, cell in enumerate(row)) + "</tr>" for row in rows)
    return f'<table class="data"><thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table>'


def items(lines):
    return '<ul class="list">' + "".join(f"<li>{e(line)}</li>" for line in lines) + "</ul>"


def thumbnails(entries, ratio="9/16"):
    """A grid of pictures with captions. ``entries``: [dict(src=data URI, caption, note=None, alt=None)]."""
    body = "".join(f'<figure class="thumb"><img alt="{e(row.get("alt") or row["caption"])}" src="{e(row["src"])}">'
                   f'<figcaption>{e(row["caption"])}'
                   + (f'<span class="note">{e(row["note"])}</span>' if row.get("note") else "") + "</figcaption></figure>"
                   for row in entries)
    return f'<div class="thumbs" style="--ratio:{e(ratio)}">{body}</div>'


# -- charts ---------------------------------------------------------------------------------------------------------


def _ticks(top, count=4):
    if top <= 0:
        return [0]
    raw = top / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(factor * power for factor in (1, 2, 2.5, 5, 10) if factor * power >= raw)
    return [step * index for index in range(int(math.ceil(top / step - 1e-9)) + 1)]


def _bar(x, y, width, height, color, rounded=True):
    """A horizontal bar, square at the baseline and 4px round at its end."""
    if width <= 0:
        return ""
    r = min(4, width / 2, height / 2) if rounded else 0
    if not r:
        return f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height}" fill="{color}"/>'
    end = x + width
    return (f'<path d="M{x:.1f},{y:.1f}H{end - r:.1f}A{r:.1f},{r:.1f} 0 0 1 {end:.1f},{y + r:.1f}V{y + height - r:.1f}'
            f'A{r:.1f},{r:.1f} 0 0 1 {end - r:.1f},{y + height:.1f}H{x:.1f}Z" fill="{color}"/>')


def _axis(x0, x1, top, bottom, ticks, scale, unit_format):
    parts = []
    for tick in ticks:
        x = x0 + tick * scale
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top}" y2="{bottom}" stroke="{LINE}" stroke-width="1"/>')
        parts.append(f'<text x="{x:.1f}" y="{bottom + 16}" font-size="11" fill="{FAINT}" text-anchor="middle">{e(unit_format(tick))}</text>')
    return "".join(parts)


def _tick_text(value):
    if value >= 10_000:
        return f"{value / 1000:g}K"
    return f"{value:,g}"


def bar_chart(title, unit, rows, value_text=None, label_width=110, width=480):
    """Horizontal bars of one series. ``rows``: [(label, value)]; values in ``unit``. ``width`` is the drawing width in
    px at which the text has its nominal size; a half-width card suits 480, a full-width one 860."""
    rows = [(label, value) for label, value in rows if value is not None]
    if not rows:
        return ""
    value_text = value_text or (lambda value: f"{value:,g}")
    row_height, bar = 28, 14
    plot_left, plot_right = label_width, width - 70
    top = max(value for _, value in rows)
    ticks = _ticks(top)
    span = max(ticks[-1], top) or 1
    scale = (plot_right - plot_left) / span
    height = len(rows) * row_height + 30
    body = [_axis(plot_left, plot_right, 4, height - 26, ticks, scale, _tick_text)]
    for index, (label, value) in enumerate(rows):
        y = 6 + index * row_height
        body.append(f'<text x="{plot_left - 10}" y="{y + bar - 2}" font-size="12.5" fill="{INK}" text-anchor="end">{e(label)}</text>')
        body.append(f'<g><title>{e(label)}：{e(value_text(value))}</title>'
                    + _bar(plot_left, y, value * scale, bar, ACCENT) + "</g>")
        body.append(f'<text x="{plot_left + value * scale + 6:.1f}" y="{y + bar - 2}" font-size="12" fill="{MUTED}">{e(value_text(value))}</text>')
    svg = (f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{e(title)}" xmlns="http://www.w3.org/2000/svg">'
           + "".join(body) + "</svg>")
    return f'<figure class="chart"><figcaption><b>{e(title)}</b><span>单位：{e(unit)}</span></figcaption>{svg}</figure>'


def stacked_chart(title, unit, parts, rows, label_width=90, width=480, other=False):
    """Horizontal stacked bars. ``parts``: names in fixed order (at most six); ``rows``: [(label, [value per part])].
    ``other``: the last part is the remainder and is drawn in neutral grey, not in a series colour."""
    parts = list(parts)[:len(SERIES)]
    colors = list(SERIES[:len(parts)])
    if other:
        colors[-1] = OTHER
    rows = [(label, values[:len(parts)]) for label, values in rows if sum(values[:len(parts)])]
    if not rows:
        return ""
    row_height, bar = 32, 16
    plot_left, plot_right = label_width, width - 70
    top = max(sum(values) for _, values in rows)
    ticks = _ticks(top)
    span = max(ticks[-1], top) or 1
    scale = (plot_right - plot_left) / span
    height = len(rows) * row_height + 30
    body = [_axis(plot_left, plot_right, 4, height - 26, ticks, scale, _tick_text)]
    for index, (label, values) in enumerate(rows):
        y = 6 + index * row_height
        body.append(f'<text x="{plot_left - 10}" y="{y + bar - 3}" font-size="12.5" fill="{INK}" text-anchor="end">{e(label)}</text>')
        x, last = plot_left, max(i for i, value in enumerate(values) if value)
        for part, (name, value) in enumerate(zip(parts, values)):
            if not value:
                continue
            length = value * scale
            gap = 2 if part != last and length > 3 else 0  # surface gap between touching segments
            body.append(f'<g><title>{e(label)} · {e(name)}：{value:,}</title>'
                        + _bar(x, y, max(length - gap, 0.8), bar, colors[part], rounded=part == last) + "</g>")
            x += length
        body.append(f'<text x="{x + 6:.1f}" y="{y + bar - 3}" font-size="12" fill="{MUTED}">{sum(values):,}</text>')
    legend = '<div class="legend">' + "".join(f'<span><i style="background:{colors[i]}"></i>{e(name)}</span>'
                                              for i, name in enumerate(parts)) + "</div>"
    svg = (f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{e(title)}" xmlns="http://www.w3.org/2000/svg">'
           + "".join(body) + "</svg>")
    return f'<figure class="chart"><figcaption><b>{e(title)}</b><span>单位：{e(unit)}</span></figcaption>{legend}{svg}</figure>'


def page(title, nav, body):
    """The whole document. ``nav``: [(section id, title)]."""
    links = "".join(f'<a href="#{e(anchor)}">{e(name)}</a>' for anchor, name in nav)
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)}</title><style>{STYLE}</style></head><body><div class="layout">'
            f'<nav class="nav" aria-label="章节"><div class="brand">GREA 分析报告</div>{links}</nav>'
            f'<main class="page">{body}</main></div></body></html>\n')
