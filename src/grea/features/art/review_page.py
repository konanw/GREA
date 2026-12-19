"""Local pages a person looks at: what the check found, and the interfaces before and after."""

import html
import json

from PIL import Image

from grea.contracts.art_replacement import REVIEW

STYLE = """
body{margin:0;font:14px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f5f7fa}
main{max-width:1280px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 6px}h2{font-size:17px;margin:24px 0 8px}.muted{color:#5b6475}
table{border-collapse:collapse;width:100%;background:#fff}td,th{border-bottom:1px solid #dde2ea;padding:8px;vertical-align:top;text-align:left;overflow-wrap:anywhere}
.pic{display:inline-flex;align-items:center;justify-content:center;background:repeating-conic-gradient(#e0e4ea 0 25%,#fff 0 50%) 0 0/16px 16px;border:1px solid #dde2ea}
.pic img{display:block;max-width:100%}.shot img{width:300px;max-width:none}.item img{max-width:140px;max-height:110px}.pair{display:flex;gap:8px;align-items:flex-start}
.tag{display:inline-block;padding:0 6px;border-radius:9px;font-size:12px;border:1px solid currentColor}.ok{color:#1f7a4d}.bad{color:#a33}.note{color:#9a6700}
.bar{position:sticky;top:0;background:#fff;padding:10px;border-bottom:2px solid #dde2ea;display:flex;gap:12px;align-items:center;z-index:1;flex-wrap:wrap}
button,input{font:inherit;padding:4px 8px}ul{margin:4px 0;padding-left:18px}label{display:block}.parts{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;font-size:12px}
.parts .item img{max-width:72px;max-height:54px}
"""
SCRIPT = """
function rows(){var out=[];document.querySelectorAll('tr[data-key]').forEach(function(tr){var c=tr.querySelector('input[type=radio]:checked');
 if(!c||!c.value)return;var r={verdict:c.value};r[tr.dataset.kind]=tr.dataset.key;var t=tr.querySelector('input[type=text]').value.trim();if(t)r.reason=t;
 var p=[].map.call(tr.querySelectorAll('input[type=checkbox]:checked'),function(b){return b.value});if(p.length&&c.value==='return')r.items=p;out.push(r)});return out}
function count(){document.getElementById('n').textContent=rows().length}
function save(){var who=document.getElementById('who').value.trim(),list=rows();if(!who){alert('先写确认人');return}if(!list.length){alert('还没有选择');return}
 var bad=list.filter(function(r){return r.verdict==='return'&&!r.reason});if(bad.length){alert('退回要写原因：'+(bad[0].prefab||bad[0].item));return}
 var a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify({contract:CONTRACT,compareSha256:DIGEST,confirmedBy:who,rows:list},null,1)],{type:'application/json'}));
 a.download='review.json';a.click()}
document.addEventListener('change',count);count();
"""
VERDICT = {"accepted": ("通过", "ok"), "rejected": ("拒绝", "bad"), "missing": ("没有结果", "note")}


def _e(value):
    return html.escape("" if value is None else str(value))


def _picture(path, kind="item"):
    """A picture; a still opens at full size on a click."""
    shown = f'<img loading=lazy src="{_e(path)}">'
    return f'<span class="pic {kind}">' + (f'<a href="{_e(path)}" target=_blank>{shown}</a>' if kind == "shot" else shown) + "</span>"


def stretched(image, border, scale=2):
    """A nine-slice picture drawn larger, the way the engine stretches it."""
    left, bottom, right, top = (round(value) for value in border)
    width, height = image.size
    wide, high = (width * scale if left + right else width), (height * scale if top + bottom else height)
    columns = [(0, left, 0, left), (left, width - right, left, wide - right), (width - right, width, wide - right, wide)]
    lines = [(0, top, 0, top), (top, height - bottom, top, high - bottom), (height - bottom, height, high - bottom, high)]
    canvas = Image.new("RGBA", (wide, high))
    for x0, x1, to_x0, to_x1 in columns:
        for y0, y1, to_y0, to_y1 in lines:
            if min(x1 - x0, y1 - y0, to_x1 - to_x0, to_y1 - to_y0) > 0:
                canvas.paste(image.crop((x0, y0, x1, y1)).resize((to_x1 - to_x0, to_y1 - to_y0), Image.Resampling.BILINEAR), (to_x0, to_y0))
    return canvas


def _head(title):
    return f"<!doctype html><html lang=zh-CN><meta charset=utf-8><title>{_e(title)}</title><style>{STYLE}</style><main><h1>{_e(title)}</h1>"


def write_check(document, inventory, root, output):
    """index.html of a check: refused pictures first, each with the original next to it."""
    pictures = {item["id"]: item for item in inventory["items"] if item["kind"] == "image"}
    folder = output / "originals"
    folder.mkdir()
    counts, order = document["counts"], {"rejected": 0, "missing": 1, "accepted": 2}
    body = [_head("候选图检查"), f"<p class=muted>批次 {_e(document['batch'])}：通过 {counts['accepted']}，拒绝 {counts['rejected']}，没有结果 {counts['missing']}。"
            f"通过的图里有 {counts['confirm']} 处要由人确认，{counts['reminders']} 处提醒。左边是原图，只在本机看，不要外传。</p>",
            "<table><tr><th>原图</th><th>新图</th><th>结果</th></tr>"]
    for item in sorted(document["items"], key=lambda item: (order[item["verdict"]], not item.get("findings"), item["id"])):
        picture = pictures[item["id"]]["picture"]
        with Image.open(root / item["files"][0]["path"]) as image:
            small = image.convert("RGBA")
            small.thumbnail((280, 220))
            small.save(folder / f"{item['id']}.png")
        cell = "—"
        if picked := item.get("picked"):
            cell = _picture(picked["path"])
            if any(picture["border"]):
                with Image.open(output / picked["path"]) as image:
                    stretched(image.convert("RGBA"), picture["border"]).save(output / "accepted" / f"{item['id']}-stretched.png")
                cell += "<br><span class=muted>拉伸后</span><br>" + _picture(f"accepted/{item['id']}-stretched.png")
        label, style = VERDICT[item["verdict"]]
        found = [f"<li>{_e(value['message'])}</li>" for value in item.get("findings", ())]
        if item["verdict"] == "rejected":
            found += [f"<li>{_e(row['path'])}：{_e(value['message'])}</li>" for row in item["tried"] for value in row["findings"]]
        old = _picture("originals/" + item["id"] + ".png")
        body.append(f"<tr><td>{old}<br>{picture['width']}×{picture['height']}</td><td>{cell}</td><td><span class='tag {style}'>{label}</span> "
                    f"{_e(item.get('purpose'))}<br><span class=muted>{_e(item['id'])}<br>{_e(item['files'][0]['path'])}</span><ul>{''.join(found)}</ul></td></tr>")
    (output / "index.html").write_text("\n".join(body) + "</table></main></html>\n", encoding="utf-8", newline="\n")


def write_compare(document, digest, output):
    """index.html of a comparison: a person passes or returns each interface, and the pictures no interface shows."""
    items = {item["id"]: item for item in document["items"]}

    def choice(key):
        return "".join(f'<label><input type=radio name="{_e(key)}" value="{value}"{" checked" if not value else ""}> {label}</label>'
                       for value, label in (("pass", "通过"), ("return", "退回"), ("", "跳过"))) + '<input type=text placeholder="退回的原因">'

    def part(ident, box):
        item = items[ident]
        tick = f'<input type=checkbox value="{_e(ident)}"> 这张不对' if box else ""
        notes = "".join(f"<div class=note>{_e(note)}</div>" for note in item.get("notes", ()))
        return f'<label style="max-width:180px">{_picture(item["before"])} {_picture(item["after"])}<br>{_e(item.get("purpose") or ident)}{notes}{tick}</label>'

    body = [_head("新旧界面对照"), f"<p class=muted>批次 {_e(document['check']['batch'])}，{len(items)} 张图，{len(document['interfaces'])} 个界面。左旧右新。"
            "变化大的在前面，点截图看大图。退回时勾出不对的图，其余的算通过；一张都不勾，就把这个界面的图全部退回。截图是静态画面，动画和运行时才填的内容要在游戏里再看。</p>",
            *(f"<p class=note>{_e(row['message'])}" + (f"（{row['count']}）" if "count" in row else "") + "</p>" for row in document["followUps"]),
            '<div class=bar><label>确认人 <input id=who></label><button onclick="save()">导出选择</button><span class=muted>已选 <b id=n>0</b> 行。'
            "导出的 review.json 交给 <code>grea art confirm</code>。</span></div>",
            "<h2>界面</h2><table><tr><th>旧</th><th>新</th><th>替换的图</th><th>选择</th></tr>"]
    for row in document["interfaces"]:
        if row["status"] != "ok":
            body.append(f"<tr><td colspan=2 class=bad>没有渲染出来：{_e(row.get('error'))}</td><td>{_e(row['prefab'])}</td><td></td></tr>")
            continue
        body.append(f'<tr data-key="{_e(row["prefab"])}" data-kind=prefab><td>{_picture(row["before"]["path"], "shot")}</td><td>{_picture(row["after"]["path"], "shot")}</td>'
                    f"<td><b>{_e(row['prefab'].rsplit('/', 1)[-1])}</b><br><span class=muted>{_e(row['prefab'])}<br>变化 {row['changed'] * 100:.1f}%</span>"
                    f"<div class=parts>{''.join(part(ident, True) for ident in row['items'])}</div></td><td>{choice(row['prefab'])}</td></tr>")
    hidden = [item for item in document["items"] if not item["shown"]]
    if hidden:
        body.append("</table><h2>截图里看不到的图</h2><p class=muted>没有界面截图能看到它们，直接看图判断，并在游戏里再看一次。</p><table><tr><th>旧</th><th>新</th><th>说明</th><th>选择</th></tr>")
        for item in hidden:
            notes = "".join(f"<div class=note>{_e(note)}</div>" for note in item.get("notes", ()))
            body.append(f'<tr data-key="{_e(item["id"])}" data-kind=item><td>{_picture(item["before"])}</td><td>{_picture(item["after"])}</td>'
                        f"<td>{_e(item.get('purpose'))}<br><span class=muted>{_e(item['files'][0]['path'])}</span>{notes}</td><td>{choice(item['id'])}</td></tr>")
    body.append(f"</table></main><script>var CONTRACT={json.dumps(REVIEW)},DIGEST={json.dumps(digest)};{SCRIPT}</script></html>")
    (output / "index.html").write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")
