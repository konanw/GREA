"""Open a folder with a three.js page in an own headless browser and write down everything that it draws.

The page is served to this computer only and is not allowed to load anything from elsewhere, so the result depends on the
folder alone. reader.js does the reading, shader.js the translation; this file starts them and stores what they send."""
import contextlib
import http.server
import json
import mimetypes
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import time
import urllib.parse

from PIL import Image

from grea.contracts.web_scene import NOTES, PROBLEMS, READ
from grea.host.browser import Browser, BrowserError, Unresponsive, find_browser
from grea.kernel.errors import fail
from grea.kernel.io import new_output, safe, sha, write_json

from ..viewport import size as viewport_size

HERE = Path(__file__).resolve().parent
LARGEST = 2 << 30  # one thing the page sends, bytes
SIDE = 4096        # longest side of a picture
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json", ".wasm": "application/wasm", ".glb": "model/gltf-binary",
         ".gltf": "model/gltf+json", ".webp": "image/webp", ".html": "text/html; charset=utf-8", ".css": "text/css"}


@contextlib.contextmanager
def _served(site, inbox):
    """The folder on a local address. What the page posts below its secret path lands in ``inbox``."""
    secret = secrets.token_urlsafe(16)

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            path = (site / urllib.parse.unquote(self.path.partition("?")[0]).lstrip("/")).resolve()
            if path.is_dir():
                path = path / "index.html"
            if not path.is_relative_to(site) or not path.is_file():
                return self._say(404)
            body = path.read_bytes()
            self._say(200, body, TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream")

        def do_POST(self):
            size, place = int(self.headers.get("Content-Length") or 0), self.path.strip("/").split("/")
            name = urllib.parse.unquote(place[-1])
            if len(place) != 2 or place[0] != secret or size > LARGEST or not name or Path(name).name != name:
                self.close_connection = True
                return self._say(403)
            with (inbox / name).open("wb") as target:
                shutil.copyfileobj(_Part(self.rfile, size), target, 1 << 20)
            self._say(204)

        def _say(self, code, body=b"", kind="text/plain"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass  # The browser drops connections when it is closed.

    server = Server(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", secret
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class _Part:
    """The next ``size`` bytes of a stream that stays open."""

    def __init__(self, stream, size):
        self.stream, self.left = stream, size

    def read(self, size):
        data = self.stream.read(min(size, self.left)) if self.left else b""
        self.left -= len(data)
        return data


class _Watch:
    """Keeps the page away from other computers and remembers what it complained about."""

    def __init__(self):
        self.browser, self.home, self.said, self.outside = None, None, [], []

    def __call__(self, method, params):
        if method == "Fetch.requestPaused":
            url = params["request"]["url"]
            if url.startswith((self.home, "data:", "blob:")):
                self.browser.post("Fetch.continueRequest", requestId=params["requestId"])
            else:
                self.outside.append(url[:300])
                self.browser.post("Fetch.failRequest", requestId=params["requestId"], errorReason="AccessDenied")
        elif method == "Runtime.exceptionThrown":
            details = params["exceptionDetails"]
            self.say(details.get("exception", {}).get("description") or details.get("text"))
        elif method == "Runtime.consoleAPICalled" and params["type"] in ("error", "assert"):
            self.say(" ".join(str(row.get("value", row.get("description", ""))) for row in params["args"]))
        elif method == "Page.javascriptDialogOpening":
            self.browser.post("Page.handleJavaScriptDialog", accept=True)

    def say(self, text):
        if len(self.said) < 20 and text and text not in self.said:
            self.said.append(str(text)[:1000])


def _run(browser, expression, timeout):
    """Evaluate in the page, wait for a promise, and turn an error of the page into one of ours."""
    answer = browser.call("Runtime.evaluate", timeout=timeout, expression=expression, returnByValue=True, awaitPromise=True)
    if "exceptionDetails" in answer:
        details = answer["exceptionDetails"]
        raise BrowserError((details.get("exception", {}).get("description") or details.get("text", ""))[:1500])
    return answer["result"].get("value")


def _open(url, executable, page, setup, size, budget, watch, secret):
    profile = tempfile.mkdtemp(prefix="grea-web-scene-")
    try:
        with Browser(executable, profile, size, watch) as browser:
            watch.browser, watch.home = browser, url + "/"
            for domain in ("Runtime", "Page"):
                browser.call(domain + ".enable")
            browser.call("Fetch.enable", patterns=[{"urlPattern": "*"}])
            browser.call("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1], deviceScaleFactor=1, mobile=False)
            deadline = time.monotonic() + budget
            browser.call("Page.navigate", url=f"{url}/{urllib.parse.quote(page)}")
            if setup:
                _wait(browser, "document.readyState==='complete'", deadline, watch, "The page did not finish loading")
                _run(browser, setup, max(1, deadline - time.monotonic()))
            _wait(browser, "!!(window.greaScene&&greaScene.THREE&&greaScene.scene&&greaScene.camera&&greaScene.renderer)", deadline, watch,
                  "The page did not set window.greaScene = { THREE, scene, camera, renderer }")
            for name in ("shader.js", "reader.js"):
                _run(browser, (HERE / name).read_text(encoding="utf-8") + "\n;0", 30)
            left = max(1, deadline - time.monotonic())
            told = _run(browser, f"window.greaInbox='/{secret}';greaReader.run({json.dumps(dict(width=size[0], height=size[1]))})", left)
            return json.loads(told), browser.version
    except Unresponsive:
        fail("WEB_SCENE_TIMEOUT", page, f"The page was not read within {budget} seconds. {_said(watch)}")
    except BrowserError as error:
        fail("WEB_SCENE_PAGE", page, f"{error} {_said(watch)}".strip())
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def _wait(browser, question, deadline, watch, message):
    while not browser.evaluate(question, timeout=max(1, deadline - time.monotonic())):
        if time.monotonic() > deadline:
            fail("WEB_SCENE_NOT_READY", "window.greaScene", f"{message}. {_said(watch)}")
        browser.wait(0.1)


def _said(watch):
    outside = f"It tried to load from elsewhere, which is not allowed: {', '.join(watch.outside[:3])}. Put these files into the folder." if watch.outside else ""
    return " ".join(filter(None, (outside, f"The page said: {' | '.join(watch.said[:3])}" if watch.said else "")))


def _picture(raw, width, height, target, keep_alpha=True):
    """Rows arrive from the bottom up. Returns whether something in it is see-through."""
    image = Image.frombytes("RGBA", (width, height), raw.read_bytes()).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    clear = keep_alpha and image.getextrema()[3][0] < 255
    (image if clear else image.convert("RGB")).save(target)
    raw.unlink()
    return clear


def _words(rows, meaning):
    return [dict(row, meaning=meaning[row["code"]]) for row in sorted(rows, key=lambda row: row["code"])]


def read(site, output, *, page="index.html", setup=None, size="750x1334", timeout=180, browser=None):
    site = safe(site)
    if not (site / page).is_file():
        fail("WEB_SCENE_FOLDER", site / page, "Name the folder of the page; it has to contain the page and everything that it loads")
    size, setup = viewport_size(size), safe(setup).read_text(encoding="utf-8") if setup else None
    executable = str(safe(browser)) if browser else find_browser()
    if not executable:
        fail("WEB_SCENE_BROWSER", "browser", "No Chrome, Edge or Chromium is installed. Install one or name it with --browser")
    output, watch = new_output(output, [site]), _Watch()
    inbox = output / "data"
    inbox.mkdir()
    with _served(site.resolve(), inbox) as (url, secret):
        told, version = _open(url, executable, page, setup, size, timeout, watch, secret)
    problems, notes = _words(told.pop("problems"), PROBLEMS), _words(told.pop("notes"), NOTES)
    shaders = told.pop("shaders")
    folders = {name: output / name for name in ("textures", "shaders", "views")}
    for folder in folders.values():
        folder.mkdir()
    for row in told["textures"]:
        if max(row["width"], row["height"]) > SIDE:
            problems.append(dict(code="TEXTURE_KIND", count=1, names=[row["name"] or f"texture {row['id']}"], meaning=f"No side of a picture may be longer than {SIDE}."))
        row["file"] = f"texture{row['id']}.png"
        row["hasAlpha"] = _picture(inbox / f"texture-{row['id']}", row["width"], row["height"], folders["textures"] / row["file"])
    _combine(told, folders["textures"])
    if told["shade"]:
        _picture(inbox / "texture-shade", told["shade"]["size"], told["shade"]["size"], folders["textures"] / "shade.png", keep_alpha=False)
    for at, text in enumerate(shaders):
        (folders["shaders"] / f"page{at}.shader").write_text(text, encoding="utf-8", newline="\n")
    shutil.copyfile(HERE / "GreaWebScene.cginc", folders["shaders"] / "GreaWebScene.cginc")
    for row in told["views"]:
        row["file"] = f"views/{row['name']}.png"
        _picture(inbox / f"view-{row['name']}", *size, output / row["file"], keep_alpha=False)
    (inbox / "meshes").rename(output / "meshes.bin")
    inbox.rmdir()
    counts = _counts(told)
    scene = dict(contract=READ, shaderCount=len(shaders), **told)
    write_json(output / "scene.json", scene)
    report = dict(contract=READ, page=page, browser=version, three=told["three"], counts=counts, problems=problems, notes=notes, outside=watch.outside[:20], said=watch.said,
                  files={path.relative_to(output).as_posix(): sha(path.read_bytes()) for path in sorted(output.rglob("*")) if path.is_file()})
    write_json(output / "read.json", report)
    return dict(status="partial" if problems else "ok", output=str(output), report=str(output / "read.json"), counts=counts, problems=problems, notes=notes,
                views=[row["file"] for row in told["views"]])


def _combine(told, folder):
    """Unity keeps metal in red and smoothness in alpha of one picture; the page has metal in blue and roughness in green of up to two."""
    files = {row["id"]: row for row in told["textures"]}
    for ink in told["materials"]:
        rough, metal = files.get(ink.pop("roughnessMap", None)), files.get(ink.pop("metalnessMap", None))
        if not (rough or metal):
            continue
        first = rough or metal
        size = first["width"], first["height"]

        def channel(row, which, share, turned):
            if not row:
                return Image.new("L", size, round(255 * (1 - share if turned else share)))
            with Image.open(folder / row["file"]) as image:
                band = image.convert("RGB").getchannel(which).resize(size)
            return band.point([min(255, round(255 - value * share if turned else value * share)) for value in range(256)])

        name = f"metal{ink['id']}.png"
        metallic = channel(metal, "B", ink["metalness"], False)
        Image.merge("RGBA", (metallic, metallic, metallic, channel(rough, "G", ink["roughness"], True))).save(folder / name)
        ink["metalFile"] = name


def _counts(told):
    corners = {row["id"]: row["cornerCount"] for row in told["shapes"]}
    return dict(objects=len(told["nodes"]), meshes=len(told["shapes"]), triangles=sum(corners[row["shape"]] for row in told["nodes"]) // 3, materials=len(told["materials"]),
                shaders=told.get("shaderCount") or len({row["shader"] for row in told["materials"] if "shader" in row}), textures=len(told["textures"]), lights=len(told["lights"]), views=len(told["views"]))

