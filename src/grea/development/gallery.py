"""One address that shows everything a person has to look at: pages, pictures, sounds and recordings, each with a state.

A finished thing is copied in, so work on the original goes on without changing what is being looked at. What a person says
is bound to the version they saw: a newer one has to be looked at again, and an original that has moved on is called outdated."""
from datetime import datetime, timezone
import hashlib
import html
import http.server
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import tempfile
import threading
import urllib.parse

from grea.host.signals import exit_on_terminate
from grea.kernel.errors import fail
from grea.kernel.io import load, read as read_bytes, safe

CONTRACT = "grea-gallery/1"
STATES = {"look": "请你看", "working": "在做", "check": "待检查", "final": "已定", "reference": "对照"}
KEPT = 3                       # versions of one thing
LONGEST = 2000                 # characters of a remark
KINDS = {"image": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}, "audio": {".mp3", ".wav", ".ogg", ".m4a"}, "video": {".mp4", ".webm", ".mov"}, "page": {".html"}}
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".glb": "model/gltf-binary", ".json": "application/json", ".webp": "image/webp",
         ".html": "text/html; charset=utf-8", ".css": "text/css", ".svg": "image/svg+xml", ".m4a": "audio/mp4"}
LOCK = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _open(folder, create=False):
    root = safe(folder)
    if not (root / "gallery.json").is_file():
        if not create:
            fail("GALLERY_FOLDER", root, "Name the folder of a gallery; the first grea evidence gallery-put makes one")
        if root.exists() and any(root.iterdir()):
            fail("GALLERY_FOLDER", root, "The folder is not empty and is no gallery")
        root.mkdir(parents=True, exist_ok=True)
        _save(root, dict(contract=CONTRACT, address=secrets.token_urlsafe(9), items={}))
    document = load(read_bytes(root / "gallery.json"))
    if document.get("contract") != CONTRACT:
        fail("GALLERY_FOLDER", root / "gallery.json", f"Expected {CONTRACT}")
    return root, document


def _save(root, document):
    """In one step, because the address may be open meanwhile."""
    handle, name = tempfile.mkstemp(dir=root, prefix=".gallery-")
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as target:
        json.dump(document, target, ensure_ascii=False, indent=1)
    os.replace(name, root / "gallery.json")


def _files(source):
    if source.is_file():
        return [source]
    return sorted(path for path in source.rglob("*") if path.is_file() and not any(part.startswith(".") for part in path.relative_to(source).parts))


def digest(source):
    """Names and contents of a file or folder in one value."""
    total = hashlib.sha256()
    for path in _files(source):
        if path.is_symlink():
            fail("GALLERY_LINK", path, "Links are not followed; copy the file")
        name = path.name if source.is_file() else path.relative_to(source).as_posix()
        total.update(name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return total.hexdigest()


def _kind(source, page):
    if source.is_dir():
        if not (source / page).is_file():
            fail("GALLERY_PAGE", source / page, "The folder has no such page; name it with --page")
        return "page", page
    found = next((kind for kind, endings in KINDS.items() if source.suffix.lower() in endings), None)
    if not found:
        fail("GALLERY_KIND", source, "Expected a folder with a page, or a picture, sound, recording or page: " + " ".join(sorted(set().union(*KINDS.values()))))
    return found, source.name


def put(folder, ident, *, source=None, title=None, group=None, state=None, note=None, page="index.html"):
    """Add a thing, bring a new version of it, or change what is said about it."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", ident):
        fail("GALLERY_ID", ident, "Use letters, digits, - and _")
    if source:
        source = safe(source)
        if not source.exists():
            fail("GALLERY_SOURCE", source, "There is no such file or folder")
        kind, entry = _kind(source, page)
    with LOCK:
        root, document = _open(folder, create=bool(source))
        if source and (root == source or root.is_relative_to(source) or source.is_relative_to(root)):
            fail("GALLERY_SOURCE", source, "The gallery and the source lie inside of each other")
        row = document["items"].get(ident)
        if not row:
            if not source or not title:
                fail("GALLERY_NEW", ident, "A new thing needs --source and --title")
            row = document["items"][ident] = dict(title=title, group="", state="check", note="", versions=[])
        for name, value in (("title", title), ("group", group), ("note", note)):
            if value is not None:
                row[name] = value
        added = False
        if source:
            mark = digest(source)
            if not row["versions"] or row["versions"][-1]["digest"] != mark:
                number = row["versions"][-1]["number"] + 1 if row["versions"] else 1
                place = root / "things" / ident / str(number)
                shutil.rmtree(place, ignore_errors=True)
                place.mkdir(parents=True)
                for path in _files(source):
                    target = place / (path.name if source.is_file() else path.relative_to(source))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target)
                if digest(place / source.name if source.is_file() else place) != mark:
                    shutil.rmtree(place)
                    fail("GALLERY_CHANGED", source, "The source changed while it was copied; stop what is still writing to it and try again")
                row["versions"].append(dict(number=number, digest=mark, kind=kind, entry=entry, source=str(source), added=_now()))
                for old in row["versions"][:-KEPT]:
                    shutil.rmtree(root / "things" / ident / str(old["number"]), ignore_errors=True)
                row["versions"], added = row["versions"][-KEPT:], True
                if row["state"] == "final":
                    row["state"] = "check"  # What was decided was the version before
        if state:
            row["state"] = state
        _save(root, document)
    return dict(status="ok", gallery=str(root), id=ident, newVersion=added, **_row(root, ident, row))


def _remarks(root):
    path = root / "remarks.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []


def _row(root, ident, row, remarks=None):
    last, said = row["versions"][-1], [each for each in (_remarks(root) if remarks is None else remarks) if each["id"] == ident]
    source = Path(last["source"])
    verdicts = [each for each in said if each["verdict"]]
    latest = verdicts[-1] if verdicts else None
    return dict(title=row["title"], group=row["group"], state=row["state"], note=row["note"], version=last["number"], kind=last["kind"], added=last["added"],
                original="missing" if not source.exists() else "outdated" if digest(source) != last["digest"] else "same",
                verdict=latest and dict(latest, isForThisVersion=latest["version"] == last["number"]), remarks=said[-10:])


def listed(folder, state=None):
    root, document = _open(folder)
    remarks = _remarks(root)
    rows = [dict(id=ident, **_row(root, ident, row, remarks)) for ident, row in document["items"].items() if state in (None, row["state"])]
    order = list(STATES)
    rows.sort(key=lambda row: (order.index(row["state"]), row["group"], row["title"]))
    stale = [row["id"] for row in rows if row["original"] == "outdated"]
    unseen = [row["id"] for row in rows if row["verdict"] and not row["verdict"]["isForThisVersion"]]
    return dict(status="ok", gallery=str(root), items=rows, outdated=stale, changedAfterVerdict=unseen)


def remark(root, document, value):
    """Take what a person wrote on the page; returns an error text or None."""
    if not isinstance(value, dict):
        return "not understood"
    row = document["items"].get(value.get("id"))
    text, name, verdict, version = (value.get(key) for key in ("text", "name", "verdict", "version"))
    if not row or not any(each["number"] == version for each in row["versions"]):
        return "这一版已经不在了，刷新后再看"
    if verdict not in ("", "accept", "return") or not isinstance(text, str) or not isinstance(name, str) or len(text) > LONGEST or not name.strip() or len(name) > 40:
        return "名字要写，话不能太长"
    if verdict == "return" and not text.strip() or not verdict and not text.strip():
        return "写一句哪里不对" if verdict else "还没有写字"
    line = dict(id=value["id"], version=version, digest=next(each["digest"] for each in row["versions"] if each["number"] == version), verdict=verdict, name=name.strip(), text=text.strip(), at=_now())
    with (root / "remarks.jsonl").open("a", encoding="utf-8", newline="\n") as target:
        target.write(json.dumps(line, ensure_ascii=False) + "\n")
    return None


STYLE = """*{box-sizing:border-box}body{margin:0;font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f4f6f9}main{max-width:1100px;margin:auto;padding:16px}
h1{font-size:20px;margin:4px 0 12px}h2{font-size:15px;margin:20px 0 8px;color:#5b6475}a{color:inherit;text-decoration:none}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.card{background:#fff;border:1px solid #dde2ea;border-radius:10px;padding:12px;display:block}.card b{display:block}.muted{color:#5b6475;font-size:13px}.tag{font-size:12px;border:1px solid;border-radius:9px;padding:0 7px}
.look{color:#b04a00}.final{color:#1f7a4d}.working,.check,.reference{color:#5b6475}.bad{color:#a33}.full{position:fixed;inset:0;display:flex;flex-direction:column}.full iframe,.stage{flex:1;border:0;width:100%;min-height:0}
.stage{overflow:auto;display:flex;align-items:center;justify-content:center;background:#222}.stage img,.stage video{max-width:100%;max-height:100%}
.bar{background:#fff;border-top:1px solid #dde2ea;padding:8px 12px;max-height:46vh;overflow:auto}.bar form{display:flex;gap:6px;flex-wrap:wrap}.bar input{font:inherit;padding:6px 8px;min-width:0}.bar input[name=text]{flex:1 1 180px}
button{font:inherit;padding:6px 12px;border:1px solid #c5ccd8;border-radius:7px;background:#fff}.yes{background:#1f7a4d;color:#fff}.no{background:#a33;color:#fff}p{margin:4px 0}"""
SCRIPT = """var f=document.forms[0];f.name.value=localStorage.name||'';f.onsubmit=function(e){e.preventDefault();localStorage.name=f.name.value;
fetch('say',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:ID,version:VERSION,name:f.name.value,text:f.text.value,verdict:e.submitter.value})})
.then(function(r){return r.json()}).then(function(r){if(r.error)alert(r.error);else location.reload()}).catch(function(){alert('没有发出去，再试一次')})}"""


def _page(title, body, script=""):
    return (f'<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:,"><title>{html.escape(title)}</title>'
            f"<style>{STYLE}</style></head><body>{body}{f'<script>{script}</script>' if script else ''}</body></html>").encode()


def _verdict(row, remarks):
    said = [each for each in remarks if each["verdict"]]
    if not said:
        return ""
    last, now = said[-1], row["versions"][-1]["number"]
    word = "通过" if last["verdict"] == "accept" else "退回"
    return f'<span class="{"final" if last["verdict"] == "accept" else "bad"}">{word}</span>' if last["version"] == now else f'<span class="bad">第 {last["version"]} 版{word}，现在是新的一版</span>'


def overview(root, document):
    remarks, groups = _remarks(root), {}
    for ident, row in document["items"].items():
        groups.setdefault((0, "请你看") if row["state"] == "look" else (1, row["group"] or "其他"), []).append((ident, row))
    parts = []
    for (_, name), rows in sorted(groups.items(), key=lambda pair: pair[0]):
        cards = "".join(f'<a class="card" href="see/{ident}"><b>{html.escape(row["title"])}</b><span class="tag {row["state"]}">{STATES[row["state"]]}</span> <span class="muted">第 {row["versions"][-1]["number"]} 版</span> '
                        f'{_verdict(row, [each for each in remarks if each["id"] == ident])}<p class="muted">{html.escape(row["note"])}</p></a>' for ident, row in sorted(rows, key=lambda pair: pair[1]["title"]))
        parts.append(f"<h2>{html.escape(name)}</h2><div class=grid>{cards}</div>")
    return _page("样品", f"<main><h1>样品 {len(document['items'])} 件</h1>{''.join(parts)}</main>")


def detail(root, document, ident):
    row = document["items"][ident]
    last, remarks = row["versions"][-1], [each for each in _remarks(root) if each["id"] == ident]
    place = f"../thing/{ident}/{last['number']}/{urllib.parse.quote(last['entry'])}"
    shown = {"page": f'<iframe src="{place}" allow="autoplay; fullscreen"></iframe>', "image": f'<div class=stage><img src="{place}"></div>',
             "audio": f'<div class=stage><audio controls src="{place}"></audio></div>', "video": f'<div class=stage><video controls playsinline src="{place}"></video></div>'}[last["kind"]]
    said = "".join(f'<p><b>{html.escape(each["name"])}</b> <span class=muted>第 {each["version"]} 版 {datetime.fromisoformat(each["at"]).astimezone():%Y-%m-%d %H:%M}</span> {dict(accept="通过。", **{"return": "退回。"}).get(each["verdict"], "")}{html.escape(each["text"])}</p>'
                   for each in reversed(remarks[-20:]))
    bar = (f'<div class=bar><p><a href="../">‹ 全部</a>　<b>{html.escape(row["title"])}</b> <span class="tag {row["state"]}">{STATES[row["state"]]}</span> <span class=muted>第 {last["number"]} 版 {html.escape(row["note"])}</span></p>'
           f'<form><input name=name placeholder="你的名字" size=8 required><input name=text placeholder="哪里好、哪里不对" maxlength={LONGEST}><button class=yes value=accept>通过</button><button class=no value=return>退回</button><button value="">只留言</button></form>{said}</div>')
    return _page(row["title"], f"<div class=full>{shown}{bar}</div>", f"var ID={json.dumps(ident)},VERSION={last['number']};" + SCRIPT.replace("'say'", "'../say'"))


def _handler(root):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _route(self):
            _, document = _open(root)
            parts = [urllib.parse.unquote(part) for part in self.path.partition("?")[0].split("/")[1:]]
            return document, parts[1:] if parts and secrets.compare_digest(parts[0].encode(), document["address"].encode()) else None

        def do_GET(self):
            document, parts = self._route()
            if parts == []:
                return self._say(301, b"", "text/plain", Location=f"/{document['address']}/")
            if parts == [""]:
                return self._say(200, overview(root, document))
            if parts and len(parts) == 2 and parts[0] == "see" and parts[1] in document["items"]:
                return self._say(200, detail(root, document, parts[1]))
            if parts and len(parts) > 3 and parts[0] == "thing" and parts[1] in document["items"] and any(str(row["number"]) == parts[2] for row in document["items"][parts[1]]["versions"]):
                base = root / "things" / parts[1] / parts[2]
                path = base.joinpath(*parts[3:]).resolve()
                if path.is_relative_to(base.resolve()) and path.is_file():
                    return self._file(path)
            self._say(404)

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            document, parts = self._route()
            if parts != ["say"] or not 0 < size <= 20000 or self.headers.get_content_type() != "application/json":
                self.close_connection = True
                return self._say(404)
            try:
                value = json.loads(self.rfile.read(size))
            except ValueError:
                value = None
            with LOCK:
                error = remark(root, document, value)
            self._say(200, json.dumps(dict(error=error)).encode(), "application/json")

        def _file(self, path):
            """Whole, or the part a player asks for."""
            size, start, end = path.stat().st_size, 0, None
            if match := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or ""):
                start, end = int(match[1]), min(int(match[2] or size - 1), size - 1)
                if start > end:
                    return self._say(416)
            with path.open("rb") as stream:
                stream.seek(start)
                body = stream.read((end if end is not None else size - 1) - start + 1)
            more = {"Accept-Ranges": "bytes"} | ({"Content-Range": f"bytes {start}-{end}/{size}"} if end is not None else {})
            self._say(206 if end is not None else 200, body, TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream", **more)

        def _say(self, code, body=b"", kind="text/html; charset=utf-8", **more):
            self.send_response(code)
            for name, value in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", **more}.items():
                self.send_header(name, str(value))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    return Handler


def home_address():
    """The address of this computer in the local network; nothing is sent to find it."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 1))  # An address reserved for examples: only asks which way out there is
            return probe.getsockname()[0]
        except OSError:
            fail("GALLERY_NETWORK", "network", "This computer is in no local network; leave --network out")


def server(folder, *, port=0, network=False):
    root, document = _open(folder)
    host = home_address() if network else "127.0.0.1"
    try:
        made = http.server.ThreadingHTTPServer((host, port), _handler(root))
    except OSError as error:
        fail("GALLERY_PORT", f"{host}:{port}", str(error))
    made.daemon_threads = True
    return made, f"http://{host}:{made.server_port}/{document['address']}/"


def serve(folder, *, port=0, network=False, said=print):
    made, address = server(folder, port=port, network=network)
    try:
        with exit_on_terminate():
            said(address)
            made.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        made.server_close()
    return dict(status="ok", address=address, stopped=True)
