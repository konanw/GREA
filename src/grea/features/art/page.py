"""The inventory as one local page: filter by batch, kind and feature, with a small picture of each item."""

import html
import json
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from grea.kernel.asset_census import LABELS

THUMB = 112
STYLE = """
body{margin:0;font:14px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f5f7fa}
main{max-width:1280px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 6px}.muted{color:#5b6475}
table{border-collapse:collapse;background:#fff;margin:12px 0}td,th{border-bottom:1px solid #dde2ea;padding:6px 12px;text-align:left}
td.n,th.n{text-align:right}.bar{position:sticky;top:0;background:#fff;padding:10px;border-bottom:2px solid #dde2ea;display:flex;
gap:10px;flex-wrap:wrap;align-items:center;z-index:1}select,input,button{font:inherit;padding:4px 8px;max-width:360px}
#list{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin:12px 0}
.card{background:#fff;border:1px solid #dde2ea;border-radius:6px;padding:8px;font-size:12px;overflow-wrap:anywhere}
.pic{height:116px;display:flex;align-items:center;justify-content:center;margin-bottom:6px;
background:repeating-conic-gradient(#e6e9ef 0 25%,#fff 0 50%) 0 0/16px 16px}.pic img{max-width:100%;max-height:112px}
.card b{display:block;font-size:13px}.note{color:#9a6700}
"""
SCRIPT = """
var shown=0,rows=[];function el(id){return document.getElementById(id)}
function text(s){var d=document.createElement('span');d.textContent=s;return d.innerHTML}
function pick(){var b=el('batch').value,k=el('kind').value,f=el('feature').value,q=el('q').value.toLowerCase();
 rows=ITEMS.filter(function(i){return(!b||i.b===b)&&(!k||i.k===k)&&(!f||i.f.indexOf(f)>=0)&&(!q||i.s.indexOf(q)>=0)});
 el('n').textContent=rows.length;el('list').innerHTML='';shown=0;more()}
function more(){var h='';rows.slice(shown,shown+120).forEach(function(i){h+='<div class=card><div class=pic>'+(i.t?'<img loading=lazy src="'+i.t+'">':text(i.l))+
 '</div><b>'+text(i.n)+'</b>'+i.d.map(function(x){return'<div>'+text(x)+'</div>'}).join('')+i.r.map(function(x){return'<div class=note>'+text(x)+'</div>'}).join('')+'</div>'});
 el('list').insertAdjacentHTML('beforeend',h);shown+=120;el('more').hidden=shown>=rows.length}
['batch','kind','feature','q'].forEach(function(id){el(id).addEventListener('input',pick)});el('more').addEventListener('click',more);pick();
"""


def thumbnails(root, items, folder):
    folder.mkdir()

    def save(item):
        name = f"{item['id']}.webp"
        try:
            with Image.open(root / item["files"][0]["path"]) as image:
                small = image.convert("RGBA")
                small.thumbnail((THUMB, THUMB))
                small.save(folder / name, quality=80)
        except (OSError, ValueError):
            return item["id"], None
        return item["id"], f"{folder.name}/{name}"

    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(save, [item for item in items if item["kind"] == "image"]))


def _lines(item):
    use = item["use"]
    found = []
    if picture := item.get("picture"):
        found.append(f"{picture['width']}×{picture['height']}" + ("，透明" if picture["alpha"] else "") + (f"，九宫格 {picture['border']}" if any(picture["border"]) else ""))
        if picture["displaySizes"]:
            found.append("显示 " + "、".join(f"{size[0]:g}×{size[1]:g}" for size in picture["displaySizes"][:3]))
    if spine := item.get("spine"):
        found.append(f"Spine {spine.get('version') or '版本未知'}")
        if "animations" in spine:
            found.append(f"{len(spine['animations'])} 个动画，{len(spine['events'])} 个事件，{spine.get('regions', 0)} 个部件")
    if "audio" in item and item["audio"]["seconds"] is not None:
        found.append(f"{item['audio']['seconds']} 秒")
    if "font" in item and item["font"]["name"]:
        found.append(item["font"]["name"])
    if "effect" in item:
        found.append(f"{item['effect']['particleSystems']} 个粒子系统")
    if use["prefabs"] or use["scenes"]:
        found.append(f"用在 {use['prefabs']} 个 Prefab、{use['scenes']} 个场景")
    if use.get("windows"):
        found.append("测试里出现在 " + "、".join(use["windows"][:5]))
    if hints := item.get("hints"):
        found.append("没有直接引用" + (f"；目录像功能 {hints['feature']}" if "feature" in hints else "") + ("；代码或配置里有这个名字" if hints.get("named") else ""))
    if len(item["files"]) > 1 and item["kind"] != "spine":
        found.append(f"同样内容的文件有 {len(item['files'])} 个")
    return found


def write(document, root, output):
    e = html.escape
    thumbs = thumbnails(root, document["items"], output / "thumbs")
    rows = [dict(n=item["files"][0]["path"].rsplit("/", 1)[-1], b=item["batch"], k=item["kind"], l=LABELS[item["kind"]], t=thumbs.get(item["id"]),
                 f=item["use"]["features"] or ([item["hints"]["feature"]] if item.get("hints", {}).get("feature") else []),
                 s=" ".join([item["id"], *(file["path"] for file in item["files"])]).lower(), d=[*_lines(item), item["files"][0]["path"], item["id"]],
                 r=item.get("review", [])) for item in document["items"]]
    features = sorted({name for row in rows for name in row["f"]})
    option = lambda value, label: f'<option value="{e(value)}">{e(label)}</option>'
    body = [f"<!doctype html><html lang=zh-CN><meta charset=utf-8><title>素材清单</title><style>{STYLE}</style><main><h1>素材清单</h1>",
            f"<p class=muted>共 {len(rows)} 项。内容相同的文件算一项。</p><table><tr><th>类别<th class=n>文件<th class=n>清单项<th class=n>原包"]
    for row in document["counts"]:
        original = row.get("package", {}).get("count")
        body.append(f"<tr><td>{e(row['label'])}<td class=n>{row['files']}<td class=n>{row['items']}<td class=n>{'—' if original is None else original}")
    body.append("</table>" + "".join(f"<p class=note>{e(row['message'])}" + (f"（{row['count']} 个）" if "count" in row else "") + "</p>" for row in document["followUps"]))
    body.append('<div class=bar><select id=batch>' + option("", "全部批次") + "".join(option(row["id"], f"{row['label']}（{row['items']}）") for row in document["batches"])
                + "</select><select id=kind>" + option("", "全部类别") + "".join(option(row["kind"], row["label"]) for row in document["counts"] if row["items"])
                + "</select><select id=feature>" + option("", "全部功能") + "".join(option(name, name) for name in features)
                + '</select><input id=q placeholder="按路径或编号查找"><span>显示 <b id=n>0</b> 项</span></div><div id=list></div><button id=more>再显示 120 项</button></main>')
    data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    body.append(f"<script>var ITEMS={data};{SCRIPT}</script></html>")
    (output / "index.html").write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")
