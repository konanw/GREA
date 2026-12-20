"""The result of a simulation as one local page: the difficulty curve of every profile, what stands out, and all numbers."""

import html
import json

WIDTH, HEIGHT, LEFT, RIGHT, TOP, BOTTOM = 760, 240, 44, 16, 22, 30
LISTED = 4
STYLE = """
:root{color-scheme:light;--page:#f6f6f6;--surface:#ffffff;--ink:#191919;--muted:#666666;--grid:#e4e4e4;--line:#257de0;--band:#cce3fd;--alarm:#dc3c3d}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--page:#111111;--surface:#191919;--ink:#efefef;--muted:#9c9c9c;--grid:#333333;--line:#338ced;--band:#1b3656;--alarm:#dc3c3d}}
*{box-sizing:border-box}body{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink);background:var(--page)}
main{max-width:900px;margin:0 auto;padding:24px 16px}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}.muted{color:var(--muted)}
.panel{background:var(--surface);border:1px solid var(--grid);border-radius:8px;padding:14px;margin:12px 0}.alarm{border-left:4px solid var(--alarm)}
figure{margin:0;position:relative}figcaption{font-weight:600;margin-bottom:4px}svg{display:block;width:100%;height:auto;touch-action:pan-y}svg text{fill:var(--muted);font-size:12px}
svg .mark{fill:var(--ink)}.tip{position:absolute;pointer-events:none;background:var(--surface);border:1px solid var(--grid);border-radius:6px;padding:6px 10px;
box-shadow:0 2px 8px #0002;font-size:13px;white-space:nowrap}.tip b{font-size:15px}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:5px 10px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}th:first-child,td:first-child{text-align:left}th{color:var(--muted);font-weight:500}
summary{cursor:pointer;margin:8px 0}code{font-size:12px}ul{margin:6px 0;padding-left:20px}
"""
SCRIPT = """
document.querySelectorAll('figure').forEach(function(f){var d=JSON.parse(f.querySelector('script').textContent),s=f.querySelector('svg'),c=f.querySelector('.cross'),
p=f.querySelector('.dot'),t=f.querySelector('.tip'),at=-1;
function show(i){at=Math.max(0,Math.min(d.length-1,i));var r=d[at],w=s.getBoundingClientRect().width/s.viewBox.baseVal.width;
c.setAttribute('x1',r.x);c.setAttribute('x2',r.x);p.setAttribute('cx',r.x);p.setAttribute('cy',r.y);c.style.display=p.style.display='';t.textContent='';
var b=document.createElement('b');b.textContent=r.rate;t.appendChild(b);r.lines.forEach(function(x){var l=document.createElement('div');l.textContent=x;t.appendChild(l)});
t.hidden=false;var left=r.x*w+12;if(left+t.offsetWidth>f.clientWidth)left=r.x*w-t.offsetWidth-12;t.style.left=Math.max(0,left)+'px';t.style.top='48px'}
function hide(){c.style.display=p.style.display='none';t.hidden=true;at=-1}
s.addEventListener('pointermove',function(e){var r=s.getBoundingClientRect(),x=(e.clientX-r.left)*s.viewBox.baseVal.width/r.width,n=0;
d.forEach(function(q,i){if(Math.abs(q.x-x)<Math.abs(d[n].x-x))n=i});show(n)});s.addEventListener('pointerleave',hide);s.addEventListener('blur',hide);
s.addEventListener('focus',function(){show(0)});s.addEventListener('keydown',function(e){if(e.key=='ArrowRight'||e.key=='ArrowLeft'){show(at+(e.key=='ArrowRight'?1:-1));e.preventDefault()}})});
"""


def percent(value):
    return f"{value * 100:.1f}%".replace(".0%", "%")


def amounts(values):
    return "、".join(f"{name} {value:,.2f}".rstrip("0").rstrip(".") for name, value in values.items()) or "无"


def curve(cells, jumps):
    """One profile: its win rate over the levels with the range of chance, and the levels that stand out."""
    e, count = html.escape, len(cells)
    inner = WIDTH - LEFT - RIGHT
    x = lambda index: round(LEFT + (inner * index / (count - 1) if count > 1 else inner / 2), 1)
    y = lambda rate: round(TOP + (HEIGHT - TOP - BOTTOM) * (1 - rate), 1)
    out = [f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" role="img" tabindex="0" aria-label="{e(cells[0]["profile"])} 各关卡的胜率，数值见下方表格">']
    for rate in (0, 0.25, 0.5, 0.75, 1):
        out.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(rate)}" y2="{y(rate)}" stroke="var(--grid)"/><text x="{LEFT - 8}" y="{y(rate) + 4}" text-anchor="end">{rate * 100:.0f}%</text>')
    step = max(1, -(-count // 12))
    for index in range(0, count, step):
        out.append(f'<text x="{x(index)}" y="{HEIGHT - 8}" text-anchor="middle">{e(cells[index]["level"])}</text>')
    band = [f"{x(i)},{y(cell['winRateRange'][1])}" for i, cell in enumerate(cells)] + [f"{x(i)},{y(cells[i]['winRateRange'][0])}" for i in reversed(range(count))]
    out.append(f'<polygon points="{" ".join(band)}" fill="var(--band)"/>')
    out.append(f'<polyline points="{" ".join(f"{x(i)},{y(cell["winRate"])}" for i, cell in enumerate(cells))}" fill="none" stroke="var(--line)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    if count == 1:
        out.append(f'<circle cx="{x(0)}" cy="{y(cells[0]["winRate"])}" r="4" fill="var(--line)"/>')
    index_of = {cell["level"]: index for index, cell in enumerate(cells)}
    # The biggest changes carry their name; the others keep the mark and are in the list above.
    named = {id(jump) for jump in sorted(jumps, key=lambda jump: -abs(jump["winRates"][1] - jump["winRates"][0]))[:LISTED]}
    for jump in jumps:
        index = index_of[jump["level"]]
        px, py = x(index), y(jump["winRates"][1])
        below = jump["kind"] in ("harder", "spike")
        triangle = f"{px - 6},{py + 8} {px + 6},{py + 8} {px},{py + 18}" if below else f"{px - 6},{py - 8} {px + 6},{py - 8} {px},{py - 18}"
        if below and py + 20 > HEIGHT - BOTTOM or not below and py - 20 < TOP:  # No room on that side.
            triangle = f"{px - 6},{py - 18} {px + 6},{py - 18} {px},{py - 8}" if below else f"{px - 6},{py + 18} {px + 6},{py + 18} {px},{py + 8}"
        out.append(f'<polygon points="{triangle}" fill="var(--alarm)" stroke="var(--surface)" stroke-width="2"/>')
        if id(jump) in named:
            side = "end" if px > WIDTH - 140 else "start"
            out.append(f'<text class="mark" x="{px + (-10 if side == "end" else 10)}" y="{py - 10 if py > HEIGHT - BOTTOM - 24 else py + 18}" text-anchor="{side}">{e(jump["level"])}：{percent(jump["winRates"][1])}</text>')
    out.append(f'<line class="cross" y1="{TOP}" y2="{HEIGHT - BOTTOM}" stroke="var(--muted)" style="display:none"/><circle class="dot" r="5" fill="var(--line)" stroke="var(--surface)" stroke-width="2" style="display:none"/></svg>')
    points = [dict(x=x(i), y=y(cell["winRate"]), rate=percent(cell["winRate"]),
                   lines=[f"关卡 {cell['level']}", f"区间 {percent(cell['winRateRange'][0])} – {percent(cell['winRateRange'][1])}", f"时长中位数 {cell['seconds']['median']:g} 秒"]) for i, cell in enumerate(cells)]
    data = json.dumps(points, ensure_ascii=False).replace("<", "\\u003c")
    return "".join(out) + f'<div class="tip" hidden></div><script type="application/json">{data}</script>'


def table(cells):
    e = html.escape
    rows = ["<div class=scroll><table><thead><tr><th>关卡</th><th>胜率</th><th>95% 区间</th><th>胜 / 负 / 超时 / 出错</th><th>时长中位数</th><th>10%–90%</th><th>平均产出</th><th>平均消耗</th><th>可重放的记录</th></tr></thead><tbody>"]
    for cell in cells:
        seconds = cell["seconds"]
        record = f'<a href="records/{e(cell["record"])}">打开</a>' if cell["record"] else ""
        rows.append(f'<tr><td>{e(cell["level"])}</td><td>{percent(cell["winRate"])}</td><td>{percent(cell["winRateRange"][0])} – {percent(cell["winRateRange"][1])}</td>'
                    f'<td>{cell["wins"]} / {cell["losses"]} / {cell["timeouts"]} / {cell["errors"]}</td><td>{seconds["median"]:g} 秒</td><td>{seconds["p10"]:g}–{seconds["p90"]:g} 秒</td>'
                    f'<td>{e(amounts(cell["gains"]))}</td><td>{e(amounts(cell["costs"]))}</td><td>{record}</td></tr>')
    return "".join(rows) + "</tbody></table></div>"


def write(result, path):
    e = html.escape
    profiles = list(dict.fromkeys(cell["profile"] for cell in result["cells"]))
    body = [f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>战斗模拟</title><style>{STYLE}</style><main>'
            f'<h1>战斗模拟</h1><div class="muted">{e(result["game"])} · 每关 {result["battlesPerCell"]:,} 场 · 种子 {result["seed"]} · 配置 <code>{result["config"][:12]}</code></div>']
    check = result["reproducible"]
    if check["different"]:
        body.append(f'<div class="panel alarm"><b>结果不可信：</b>重跑 {check["repeated"]} 场，有 {check["different"]} 场和第一次不同。战斗代码用了种子以外的东西，例如系统时间、系统随机数或全局变量。</div>')
    broken = [cell for cell in result["cells"] if cell["errors"]]
    if broken:
        body.append('<div class="panel alarm"><b>战斗代码出错</b><ul>' + "".join(f'<li>{e(cell["profile"])}，关卡 {e(cell["level"])}：{cell["errors"]} 场，{e("；".join(cell["errorTexts"]))}</li>' for cell in broken[:20]) + "</ul></div>")
    if result["jumps"]:
        kinds = dict(spike="比前后两关都难", dip="比前后两关都简单", harder="突然变难", easier="突然变简单")
        body.append('<h2>难度突变</h2><div class="panel"><ul>' + "".join(
            f'<li>{e(jump["profile"])}，关卡 {e(jump["level"])} {kinds[jump["kind"]]}：胜率 {" → ".join(map(percent, jump["winRates"]))}'
            f'（关卡 {" → ".join(e(level) for level in (jump["before"], jump["level"], jump["after"]) if level)}）</li>' for jump in result["jumps"]) + "</ul></div>")
    body.append('<h2>难度曲线</h2><div class="muted">线是胜率，色带是 95% 置信区间，▼ 和 ▲ 标出突然变难和突然变简单的关卡。</div>')
    for name in profiles:
        cells = [cell for cell in result["cells"] if cell["profile"] == name]
        body.append(f'<div class="panel"><figure><figcaption>{e(name)}</figcaption>{curve(cells, [jump for jump in result["jumps"] if jump["profile"] == name])}</figure>'
                    f'<details{" open" if len(profiles) == 1 and len(cells) <= 12 else ""}><summary>全部数字</summary>{table(cells)}</details></div>')
    body.append('<h2>说明</h2><ul class="muted">' + "".join(f"<li>{e(note)}</li>" for note in result["notes"]) + f'</ul></main><script>{SCRIPT}</script></html>')
    path.write_text("".join(body), encoding="utf-8", newline="\n")
