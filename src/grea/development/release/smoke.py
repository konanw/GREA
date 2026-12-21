"""Start a build, a web Player in an own headless browser or an APK on a named device, and judge what really happened.

Unity reports success for builds that stop right after loading, and a page without errors can still be black. A build
passes only when it started, reported no problem and drew a picture.
"""

import base64
import contextlib
import http.server
import json
import shutil
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.release import SMOKE, SMOKE_DOCUMENT
from grea.host.browser import Browser, Unresponsive
from grea.host.signals import exit_on_terminate
from grea.kernel.errors import fail
from grea.kernel.io import sha, write_json

from ..viewport import DEFAULT, size as viewport_size
from .artifact import read_manifest

PAGE = "/grea-smoke.html"
# One color on at least this share of the picture counts as an empty screen.
BLANK = 0.995
LIMIT = 100
LOG_BYTES = 8 * 1024**2
# Loading may block the page for a while; a game that answers nothing for this long is stuck.
PATIENCE = 60
NOT_VERIFIED = ["核心玩法与业务逻辑", "微信和抖音的适配层与开发者工具", "真机的内存、性能、声音、输入和网络"]
ANDROID_NOT_VERIFIED = ["核心玩法与业务逻辑", "其他机型、系统版本和处理器", "性能、声音、输入和网络"]
# Unity logs this when a frame starts inside code that waits for the browser; what fails afterwards differs every time.
REENTERED = "PlayerLoop internal function has been called recursively"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".wasm": "application/wasm", ".json": "application/json",
         ".css": "text/css", ".png": "image/png"}
# The project's own page is not used: it decides the canvas size and shows blocking alerts.
TEMPLATE = """<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="icon" href="data:,"><style>
html,body{margin:0;height:100%%;background:#fff;overflow:hidden}canvas{display:block;width:100vw;height:100vh}</style></head>
<body><canvas id="unity-canvas" tabindex="-1"></canvas><script>
window.grea={state:"loading",banners:[]};
var script=document.createElement("script");script.src=%(loader)s;
script.onerror=function(){grea.state="failed";grea.message="The loader script did not load"};
script.onload=function(){createUnityInstance(document.querySelector("#unity-canvas"),{
dataUrl:%(data)s,frameworkUrl:%(framework)s,codeUrl:%(code)s,streamingAssetsUrl:"StreamingAssets",companyName:"GREA",
productName:"ReleaseSmoke",productVersion:"1",devicePixelRatio:1,
showBanner:function(text,kind){if(kind==="error")grea.banners.push(String(text))}})
.then(function(instance){grea.instance=instance;grea.state="ready"})
.catch(function(error){grea.message=String(error);grea.state="failed"})};
document.body.appendChild(script)</script></body></html>"""


def page(root):
    names = {}
    for key, pattern in dict(loader="*.loader.js", data="*.data", framework="*.framework.js", code="*.wasm").items():
        found = sorted(root.glob("Build/" + pattern))
        if len(found) != 1:
            fail("RELEASE_PLAYER_FILES", root / "Build", f"应有且只有一个 {pattern} 文件，实际有 {len(found)} 个。")
        names[key] = json.dumps("Build/" + urllib.parse.quote(found[0].name))
    return (TEMPLATE % names).encode()


@contextlib.contextmanager
def served(root, html):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        extensions_map = {**TYPES, "": "application/octet-stream"}

        def __init__(self, *arguments, **options):
            super().__init__(*arguments, directory=str(root), **options)

        def do_GET(self):
            if self.path.partition("?")[0] != PAGE:
                return super().do_GET()
            self.send_response(200)
            self.send_header("Content-Type", TYPES[".html"])
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def list_directory(self, path):
            self.send_error(404)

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
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class Watch:
    """Everything the page reports as a problem. The same message is counted, not repeated."""

    def __init__(self, log):
        self.rows, self.renderer, self.browser, self.urls = {}, None, None, {}
        self.log, self.last = log, ""

    def add(self, kind, text):
        key = (kind, str(text).strip()[:2000])
        if key in self.rows or len(self.rows) < LIMIT:
            self.rows[key] = self.rows.get(key, 0) + 1

    def __call__(self, method, params):
        if method == "Runtime.exceptionThrown":
            details = params["exceptionDetails"]
            self.add("exception", details.get("exception", {}).get("description") or details.get("text"))
        elif method == "Runtime.consoleAPICalled":
            text = " ".join(str(row.get("value", row.get("description", ""))) for row in params["args"]).strip()
            self.last = text or self.last
            if self.log.tell() < LOG_BYTES:
                self.log.write(f"[{params['type']}] {text}\n")
            if params["type"] in ("error", "assert"):
                self.add("console", text)
            elif text.startswith("Renderer:"):
                self.renderer = text.partition(":")[2].strip()
        elif method == "Page.javascriptDialogOpening":
            self.add("dialog", params["message"])
            self.browser.post("Page.handleJavaScriptDialog", accept=True)  # An open dialog stops the page and the check.
        elif method == "Network.requestWillBeSent":
            self.urls[params["requestId"]] = params["request"]["url"][:500]
        elif method == "Network.responseReceived" and params["response"]["status"] >= 400:
            self.add("request", f"HTTP {params['response']['status']} {params['response']['url'][:500]}")
        elif method == "Network.loadingFailed" and not params.get("canceled"):
            self.add("request", f"{params['errorText']} {self.urls.get(params['requestId'], '')}")

    def issues(self):
        return [dict(kind=kind, text=text or "(empty)", count=count) for (kind, text), count in self.rows.items()]


def dominant_share(path):
    from PIL import Image

    with Image.open(path) as image:
        picture = image.convert("RGB")
        colors = picture.getcolors(maxcolors=picture.width * picture.height)
        return max(count for count, _ in colors) / (picture.width * picture.height)


def described(path):
    return dict(path=path.name, sha256=sha(path.read_bytes()), dominantShare=round(dominant_share(path), 5))


def capture(browser, path):
    path.write_bytes(base64.b64decode(browser.call("Page.captureScreenshot", timeout=PATIENCE, format="png")["data"]))
    return described(path)


def observe(url, browser_path, directory, viewport, start_timeout, seconds):
    """Drive the page and return plain observations; the verdict is made separately."""
    profile = tempfile.mkdtemp(prefix="grea-smoke-")
    seen = dict(state="loading", message="", startSeconds=None, heapBytes=None, screenshots=[])
    try:
        with (directory / "console.log").open("w", encoding="utf-8", newline="\n") as log:
            watch = Watch(log)
            with Browser(browser_path, profile, viewport, watch) as browser:
                watch.browser = browser
                for domain in ("Runtime", "Page", "Network"):
                    browser.call(domain + ".enable")
                browser.call("Emulation.setDeviceMetricsOverride", width=viewport[0], height=viewport[1], deviceScaleFactor=1, mobile=False)
                try:
                    play(browser, url, directory, start_timeout, seconds, seen, watch)
                except Unresponsive:
                    seen.update(state="stuck", message=watch.last)
                seen["browser"] = browser.version
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    return dict(seen, renderer=watch.renderer, issues=watch.issues())


def play(browser, url, directory, start_timeout, seconds, seen, watch):
    started = time.monotonic()
    browser.call("Page.navigate", url=url)
    while seen["state"] == "loading" and time.monotonic() - started < start_timeout:
        browser.wait(0.25)
        seen["state"] = browser.evaluate("window.grea?grea.state:'loading'", timeout=PATIENCE)
    if seen["state"] == "ready":
        seen["startSeconds"] = round(time.monotonic() - started, 1)
    for number, share in enumerate((0.6, 0.4) if seen["state"] == "ready" else (0,), 1):
        browser.wait(seconds * share)
        seen["screenshots"].append(capture(browser, directory / f"screen-{number}.png"))
    for text in browser.evaluate("grea.banners") or []:
        watch.add("banner", text)
    seen["message"] = browser.evaluate("grea.message||''")
    seen["heapBytes"] = browser.evaluate("(function(){try{return grea.instance.GetMetricsInfo().totalWASMHeapSize||null}catch(e){return null}})()")


def judge(seen, start_timeout):
    reasons = []
    if seen["state"] == "ended":
        reasons.append("游戏启动后自己退出了，检查结束时进程已经不在。")
    elif seen["state"] == "loading":
        reasons.append(f"{start_timeout} 秒内没有加载完成。")
    elif seen["state"] == "stuck":
        reasons.append("页面停止响应，主线程被卡住。网页版只有一个线程，同步等待网络、任务或锁就会这样。最后一条日志：" + (seen["message"] or "无")[:300])
    elif seen["state"] != "ready":
        reasons.append("加载失败：" + (seen["message"] or "没有给出原因")[:500])
    names = dict(exception="脚本异常", console="错误日志", dialog="弹窗", banner="引擎错误提示", request="请求失败", crash="崩溃")
    for kind, label in names.items():
        rows = [row for row in seen["issues"] if row["kind"] == kind]
        if rows:
            reasons.append(f"{label} {sum(row['count'] for row in rows)} 次，第一条：{rows[0]['text'].splitlines()[0][:300]}")
    if any(REENTERED in row["text"] for row in seen["issues"]):
        reasons.append("上一段代码还在等浏览器，下一帧就开始了，内存可能已被写坏，后面的异常多半是它的结果。常见原因是网页版里调用了 "
                       "FileStream.Flush(true)：com.grea.framework 要升到 0.20.2 或更新，自己的代码和插件改用 Flush()。")
    if seen.get("hidden"):
        reasons.append("检查结束时屏幕上不是这个游戏，截图可能是系统界面或弹窗。")
    if seen["state"] == "ready" and any(shot["dominantShare"] >= BLANK for shot in seen["screenshots"]):
        reasons.append("画面是空的：截图几乎只有一种颜色。请检查启动场景有没有相机和可见内容。")
    return reasons


def smoke(build, browser_path=None, *, viewport=None, start_timeout=180, seconds=20, adb=None, device=None):
    manifest, root = read_manifest(build, ("web", "android"))
    android = manifest["parameters"]["platform"] == "android"
    if android:
        from . import android_smoke

        device = android_smoke.ready(manifest, root, adb, device)
    else:
        viewport = viewport or manifest["parameters"]["viewport"] or "{}x{}".format(*DEFAULT)
        width, height = viewport_size(viewport)
    parent = Path(build).absolute() / "smoke"
    parent.mkdir(exist_ok=True)
    directory = parent / f"attempt-{len(list(parent.glob('attempt-*'))) + 1}"
    directory.mkdir()
    if android:
        seen = android_smoke.observe(device, manifest, root, directory, seconds, described)
        extra = {key: seen[key] for key in ("device", "memoryBytes")}
    else:
        with exit_on_terminate(), served(root, page(root)) as address:
            seen = observe(address + PAGE, browser_path, directory, (width, height), start_timeout, seconds)
        extra, seen["viewport"] = {}, f"{width}x{height}"
    reasons = judge(seen, start_timeout)
    result = dict(contract=SMOKE, status="failed" if reasons else "passed", reasons=reasons,
                  contentSha256=manifest["artifact"]["contentSha256"], notVerified=ANDROID_NOT_VERIFIED if android else NOT_VERIFIED, **extra,
                  **{key: seen[key] for key in ("browser", "renderer", "viewport", "startSeconds", "heapBytes", "screenshots", "issues")})
    Draft202012Validator(SMOKE_DOCUMENT).validate(result)
    write_json(directory / "smoke.json", result)
    return dict(result, report=str(directory / "smoke.json"))
