"""The scene check as one local page: numbers next to their budget, and for everything over it what it is, why it matters and what helps."""
from collections import Counter
from html import escape as e
from pathlib import Path
from statistics import median

from .budget import matches
from .words import COLUMNS, LOOKS, REASONS, RULES, SUBJECTS, UNPACKED, amount, faces, number

PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MOST_ROWS, OPEN, MOST_CARDS = 60, 5, 100    # rows of the scene table; things of one kind that are open, and those that are shown at all
STYLE = """
body{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f5f7fa}
main{max-width:1120px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 6px}h2{font-size:18px;margin:28px 0 8px}h3{font-size:15px;margin:0;overflow-wrap:anywhere}
.muted{color:#5b6475}.bad{color:#b3261e;font-weight:600}section{background:#fff;border:1px solid #dde2ea;border-radius:6px;padding:12px 16px;margin:0 0 12px}p{margin:3px 0}
.why{background:#f3f6fb;border-radius:6px;padding:8px 12px;margin:6px 0 10px}.thing{border-top:1px solid #edf0f5;padding:8px 0;display:flex;gap:14px}.thing img{width:88px;height:88px;object-fit:contain;
background:repeating-conic-gradient(#e6e9ef 0 25%,#fff 0 50%) 0 0/16px 16px}.bar{height:8px;background:#e6e9ef;border-radius:4px;width:260px;margin:4px 0;position:relative;overflow:hidden}.bar i{position:absolute;inset:0 auto 0 0;background:#2e7d5b}
.bar.over i{background:#c8453b}.bar b{position:absolute;top:0;bottom:0;width:2px;background:#1d2330}ul{margin:3px 0;padding-left:20px}li{overflow-wrap:anywhere}
.look{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) minmax(300px,1.3fr);gap:14px;align-items:start}.look td,.look th{white-space:normal;padding:4px 8px}.look td:first-child,.look th:first-child{min-width:0}.look img{width:100%;border-radius:4px}.look figcaption{font-size:12px}
figure{margin:0}.key{display:flex;gap:10px;font-size:12px;flex-wrap:wrap}.key i{display:inline-block;width:14px;height:14px;border-radius:3px;margin-right:4px;vertical-align:-2px}
.wide{overflow-x:auto}table{border-collapse:collapse;background:#fff}td,th{border-bottom:1px solid #dde2ea;padding:5px 10px;text-align:right;white-space:nowrap}td:first-child,th:first-child{text-align:left;white-space:normal;overflow-wrap:anywhere;min-width:220px}
"""


def _bar(value, limit):
    """How far a value is over its budget; the line marks the budget."""
    top = max(value, limit) or 1
    return f'<div class="bar{" over" if value > limit else ""}"><i style="width:{value / top:.0%}"></i><b style="left:{min(limit / top, .99):.0%}"></b></div>'


def _times(value, limit):
    return f"是预算的 {value / limit:.1f} 倍" if limit and value / limit >= 1.05 else "比预算多一点" if limit else "预算里一样都不留"


def _item(row, rule):
    if rule in ("triangles", "without-lod", "realtime-shadows", "view-triangles", "view-shadows", "view-meshes"):
        said = faces(row["amount"])
    elif rule in ("view-layers", "view-layers-peak"):
        said = f"相当于把整个屏幕画 {row['amount']:g} 遍"
    elif rule in ("texture-memory", "view-textures"):
        said = f"{row['amount']:g} MB"
    elif rule == "materials":
        said = f"用在 {row['amount']} 处"
    elif rule in ("draws", "transparent", "view-draws", "view-passes"):
        said = f"画 {row['amount']} 次"
    elif rule == "bones":
        said = f"{row['amount']} 根"
    elif rule == "particles":
        said = f"最多 {number(row['amount'])} 片"
    else:
        said = ""
    what = row.get("what", "")
    what = f"共 {what[:-6]} 个" if what.endswith(" times") else f"在 {what}" if rule == "effects" and what else what
    return e(row["name"]) + (f"：{said}" if said else "") + (f"（{e(what)}）" if what else "")


def _thing(row, root, titles):
    rule, value, limit = row["rule"], row["value"], row["limit"]
    if rule == "texture-no-mipmaps":
        numbers = f"长边 {value} 像素，没有缩小图"
    else:
        numbers = f"<span class=bad>{amount(rule, value)}</span>，预算 {amount(rule, limit)}，{_times(value, limit)}{_bar(value, limit)}"
    title = f"{SUBJECTS[row['subject']]} {e(titles.get(row['path'], '' if row['path'] == 'idle' else row['path']))}" + (f"（{e(row['name'])}）" if "name" in row and row["name"] not in row["path"] else "")
    body = [f"<h3>{title}</h3><p>{numbers}</p>"]
    if row["subject"] == "texture":
        body.append(f"<p class=muted>原图 {row['source'][0]}x{row['source'][1]}，进显存 {row['width']}x{row['height']}，格式 {e(row['format'])}，占 {row['bytes'] / 1024 ** 2:.1f} MB"
                    + UNPACKED[row["note"]] + "</p>")
    if rule == "realtime-shadows":
        body.append(f"<p>开着阴影的灯：{e('、'.join(row['lights']))}。为了影子要把 {row['casters']} 件东西再画一遍，多 {faces(row['again'])}。</p>")
    if rule == "view-shadows":
        body.append(f"<p>开着阴影的灯：{e('、'.join(row['lights']))}。为了影子多画 {faces(row['again'])}。</p>")
    if rule == "view-triangles" and row["again"]:
        body.append(f"<p>其中阴影重画了 {faces(row['again'])}。</p>")
    if rule == "view-layers-peak" and row["share"]:
        body.append(f"<p>屏幕上有 {row['share']:.0%} 的地方叠了五层以上。</p>")
    if rule == "idle-frames":
        body.append(f"<p>放着不动 {row['after']:g} 秒以后量的。" + (f"游戏自己要求每秒 {row['asked']} 帧。" if row["asked"] else "游戏没有设上限，能跑多快就跑多快。") + "</p>")
    if "allowed" in row:
        body.append(f"<p class=muted>以前记下的是 {amount(rule, row['allowed'])}" + (f"：{e(row['reason'])}" if "reason" in row else "，现在更多了") + "</p>")
    if row["items"]:
        lead = "用在" if row["subject"] in ("texture", "mesh") else {"effects": "开着的", "materials": "用得最少的，先看能不能并掉"}.get(rule, "主要是这几样")
        rows = [e(item["name"]) if row["subject"] in ("texture", "mesh") else _item(item, rule) for item in row["items"]]
        more = f"<li class=muted>还有 {row['count'] - len(rows)} 样</li>" if row["count"] > len(rows) else ""
        body.append(f"<p>{lead}：</p><ul>" + "".join(f"<li>{one}</li>" for one in rows) + more + "</ul>")
    picture = ""
    if row["subject"] == "texture" and Path(row["path"]).suffix.lower() in PICTURES:
        picture = f'<img loading=lazy src="{e((Path(root) / row["path"]).as_uri())}">'
    return f"<div class=thing>{picture}<div>{''.join(body)}</div></div>"


def _summary(rows, titles):
    """One line for every kind of problem: how many there are, and the worst."""
    lines = ["<table><tr><th>超在哪<th>几样<th>最重的"]
    for rule in RULES:
        fitting = [row for row in rows if row["rule"] == rule]
        if fitting:
            worst = fitting[0]
            name = titles.get(worst["path"], "" if worst["subject"] == "idle" else Path(worst["path"]).name)
            lines.append(f"<tr><td><a href=#over-{rule}>{RULES[rule][0]}</a><td>{len(fitting)}<td>{e(name)}{'：' if name else ''}{amount(rule, worst['value'])}")
    return "\n".join(lines) + "</table>"


def _rules(rows, root, kind, titles):
    parts = []
    for rule in RULES:
        fitting = [row for row in rows if row["rule"] == rule]
        if not fitting:
            continue
        title, what, why, how = RULES[rule]
        parts.append(f"<section id={kind}-{rule}><h3>{title}（{len(fitting)}）</h3><div class=why><p><b>这是什么：</b>{what}</p><p><b>为什么会烫或卡：</b>{why}</p><p><b>一般怎么改：</b>{how}</p></div>")
        parts += [_thing(row, root, titles) for row in fitting[:OPEN]]
        if len(fitting) > OPEN:
            rest = f"，再往后的见 scene-check.json" if len(fitting) > MOST_CARDS else ""
            parts.append(f"<details><summary>还有 {len(fitting) - OPEN} 样，轻一些{rest}</summary>" + "".join(_thing(row, root, titles) for row in fitting[OPEN:MOST_CARDS]) + "</details>")
        parts.append("</section>")
    return parts


def _table(report, limits):
    if not report["scenes"]:
        return []
    rows = ["<h2>每个场景和预算</h2><p class=muted>场景里摆着的全部加起来，不分远近，也不管镜头看不看得到。红色是超了预算。</p><div class=wide><table><tr><th>场景"
            + "".join(f"<th>{title}" for _, title, _ in COLUMNS)]
    ordered = sorted(report["scenes"], key=lambda row: -row["triangles"])
    for row in ordered[:MOST_ROWS]:
        most = limits(row["path"])["scene"]
        cells = []
        for key, _, name in COLUMNS:
            limit = most[name]
            over = limit is not None and row[key] > limit
            cells.append(f"<td{' class=bad' if over else ''}>{number(row[key])}" + ("" if limit is None else f"<span class=muted> / {number(limit)}</span>"))
        rows.append(f"<tr><td>{e(row['path'])}" + "".join(cells))
    return ["\n".join(rows) + "</table></div>" + (f"<p class=muted>还有 {len(ordered) - MOST_ROWS} 个场景，见 scene-check.json</p>" if len(ordered) > MOST_ROWS else "")]


KEY = "".join(f"<span><i style='background:{colour}'></i>{said}</span>" for colour, said in (("#969696", "没有半透明"), ("#ffe082", "一两层"), ("#ffa03c", "三四层"), ("#f05028", "五到八层"), ("#be0014", "九层以上")))


def _looks(report, limits, titles):
    """Every measured view: the picture, the map of layers, and its numbers next to the budget."""
    if not report["views"] and not report["idle"]:
        return []
    devices = sorted({f"{row['device']['model']}（{row['device']['platform']}）" for row in (*report["views"], *report["idle"])})
    phone = all(row["device"]["platform"] in ("Android", "IPhonePlayer") for row in (*report["views"], *report["idle"]))
    body = ["<h2>跑起来的每一眼</h2><p>" + ("在 " + e("、".join(devices)) + " 上量的。" + ("" if phone else "<b>这是电脑，不是手机。</b>面数、次数和叠几层，画质档一样时手机上也差不多；毫秒数不能当成手机的。")) + "</p>"]
    for row in report["views"]:
        limit = limits(row["view"])
        values = dict(triangles=(row["counters"].get("triangles") or [None])[-1], draws=(row["counters"].get("draws") or [None])[-1], passes=(row["counters"].get("passes") or [None])[-1],
                      layersMean=row.get("layersMean"), layersPeak=row.get("layersPeak"), casters=row["shadows"]["count"], textureMB=round(row["textureBytes"] / 1024 ** 2, 1),
                      meshMB=round(row["meshBytes"] / 1024 ** 2, 1))
        cells = []
        for key, title, name, unit in LOOKS:
            times = row["ms"]["draw" if key == "drawMs" else "graphics"] if key in ("drawMs", "graphicsMs") else None
            value = round(median(times), 2) if times else values.get(key)
            said = "没有量到" if value is None else (f"{value:g}" if isinstance(value, float) else number(value)) + unit
            if times:
                said += f"（每次 {min(times):.2f} 到 {max(times):.2f}）"
            over = limit[name] is not None and value is not None and value > limit[name]
            cells.append(f"<tr><td>{title}<td{' class=bad' if over else ''}>{said}<td class=muted>{'不设' if limit[name] is None else number(limit[name]) + unit}")
        pictures = [f"<figure><img loading=lazy src='{e(row[key])}'><figcaption>{said}</figcaption></figure>" if row.get(key) else "<div></div>"
                    for key, said in (("shown", "游戏里看到的"), ("heat", "半透明叠了几层：越红叠得越多"))]
        body.append(f"<section><h3>{e(titles.get(row['name'], row['name']))}</h3><div class=look>{''.join(pictures)}<div><table><tr><th>这一眼<th>量到<th>预算{''.join(cells)}</table></div></div>"
                    f"<div class=key>{KEY}</div></section>")
    for row in report["idle"]:
        most = report["budget"]["limits"]["idle"]["framesPerSecond"]
        over = most is not None and round(row["framesPerSecond"]) > most
        body.append(f"<section><h3>没人碰的时候{'（' + e(row['name'].split('/')[0]) + '）' if '/' in row['name'] else ''}</h3><p>放着不动 {row['after']:g} 秒以后，每秒画"
                    f" <span{' class=bad' if over else ''}>{row['framesPerSecond']:.0f} 帧</span>{'' if most is None else f'，预算 {most:g} 帧'}。</p></section>")
    return body


def _switches(picture, platform):
    """What the picture settings of the platform switch on for every scene."""
    if not picture["known"]:
        return ["<p>画面设置读不出来，阴影按开着算。</p>"]
    said = [f"画质档：{e(picture['quality'])}", "阴影：" + ("太阳光的阴影开着" if picture["mainShadows"] else "太阳光的阴影关着，灯上开了也不画") + ("，其他灯的阴影也开着" if picture["otherShadows"] else "")]
    said.append(f"边缘平滑：{picture['samples']} 倍" if picture.get("samples", 1) > 1 else "边缘平滑：没开")
    for key, title in (("highRange", "高动态范围开着，画面缓存大一倍"), ("copiesDepth", "每帧多存一份深度"), ("copiesPicture", "每帧多存一份画面")):
        if picture.get(key):
            said.append(title)
    if picture["features"]:
        said.append("对所有场景都生效的效果：" + e("、".join(picture["features"])))
    return [f"<h2>{platform} 的画面设置</h2><ul>" + "".join(f"<li>{one}</li>" for one in said) + "</ul><p class=muted>这是工程里写着的。游戏运行时用代码改过的，这里看不到。</p>"]


def _gaps(report):
    rows = Counter((REASONS.get(row["reason"], row["reason"])) for row in report["notChecked"])
    if not rows:
        return []
    examples = {}
    for row in report["notChecked"]:
        examples.setdefault(REASONS.get(row["reason"], row["reason"]), row["path"])
    return ["<h2>没有算进去的</h2><p class=muted>这些不算通过。</p><ul>" + "".join(f"<li>{e(reason)}：{count} 处，例如 {e(examples[reason])}</li>" for reason, count in rows.most_common()) + "</ul>"]


def write(report, path):
    budget, over = report["budget"], report["over"]
    limits = lambda name: next((group["limits"] for group in budget["groups"] if matches(name, group["match"])), budget["limits"])
    things, wanted = len({row["path"] for row in over}), {row["id"]: row for row in budget["views"]}
    titles = {row["name"]: wanted[row["view"]].get("title", row["view"]) + (f"（{row['case']}）" if "/" in row["name"] else "") for row in report["views"] if row["view"] in wanted}
    body = [f"<!doctype html><html lang=zh-CN><meta charset=utf-8><title>3D 场景体检</title><style>{STYLE}</style><main><h1>3D 场景体检</h1>",
            f"<p>{'有 ' + str(things) + ' 样东西超了预算，' if over else '没有超预算的。'}{'下面写着是哪一样、超多少、怎么改。' if over else ''}</p>",
            f"<p class=muted>平台 {report['platform']}。查了 {len(report['scenes'])} 个场景、{report['prefabs']} 个预制件、{report['textures']} 张贴图。" + ("" if report["running"] == "measured" else
            "只读了工程文件，没有跑游戏，所以这里没有帧数，也不知道半透明叠了几层，更不代表手机上的结果。") + ("预算用的是自带的数，只是例子，请按自己的游戏改。" if budget["source"] is None else f"预算：{e(budget['source'])}") + "</p>"]
    if over:
        body.append(_summary(over, titles))
    body += _looks(report, lambda name: wanted[name]["limits"] if name in wanted else budget["limits"]["view"], titles)
    body += _table(report, limits)
    if over:
        body += ["<h2>超了预算的</h2>", *_rules(over, report["project"], "over", titles)]
    body += _switches(report["picture"], report["platform"])
    if report["canLower"]:
        body.append("<h2>可以收紧的老问题</h2><ul>" + "".join(f"<li>{e('、'.join(row['match']))} 的{RULES[row['rule']][0]}：记的是 {amount(row['rule'], row['value'])}，现在是 {amount(row['rule'], row['now'])}</li>"
                                                         for row in report["canLower"]) + "</ul>")
    if report["known"]:
        body += ["<h2>以前就超、已经记下的</h2><p class=muted>可以变少，不能变多。</p>", *_rules(report["known"], report["project"], "known", titles)]
    path.write_text("\n".join([*body, *_gaps(report), "</main></html>"]) + "\n", encoding="utf-8", newline="\n")

