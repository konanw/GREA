"""Open a copy of a mini-game package in the DevTools of this machine and say whether it starts, keeps running and shows a picture.

Nothing is uploaded and no preview code is made. The DevTools are a simulator: phones, their sound, heat and memory stay unproven.
"""

import base64
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.weixin import RUN, RUN_DOCUMENT
from grea.development.release.build import TARGET
from grea.development.release.size import mib
from grea.development.release.smoke import BLANK, described
from grea.development.release.weixin_package import APP_ID, Package, without_ids
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json

from .weixin_patches import edit
from .weixin_send import Tool, find_cli, forget_old

TEST_APP_ID_VARIABLE = "GREA_WEIXIN_TEST_APPID"
STRETCH = 0.01
WRONG = ("exception", "engine")
ENGINE = "./framework"
NOTES = [
    "只在本机的开发者工具里跑过，没有上传，也没有生成预览二维码。",
    "手机没有验证：画面、触摸、声音、网络、发热和内存都要在苹果和安卓手机上实际看。",
]


class Heard:
    def __init__(self, output):
        self.output, self.lines, self.states, self.pictures = output, [], [], {}

    def take(self, message):
        self.lines += message.get("lines", [])
        if "state" in message:
            self.states.append(message["state"])
        if "picture" in message and message["picture"].replace("-", "").isalnum():
            path = self.output / (message["picture"] + ".png")
            path.write_bytes(base64.b64decode(message["image"].split(",", 1)[1]))
            self.pictures[path.name] = path

    @property
    def started(self):
        return next((state["started"] for state in reversed(self.states) if state["started"] is not None), None)


@contextmanager
def listening(heard):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("content-length", 0)))
            self.send_response(200)
            self.end_headers()
            heard.take(json.loads(raw))

        def log_message(self, *arguments):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()


def equip(game, address, app_id, seconds, taps, like_iphone, new_player):
    """The copy gets the script that reports. The package itself is not touched."""
    plan = dict(address=address, newPlayer=new_player, pictures=[max(1, seconds // 2), max(2, seconds - 3)], taps=taps)
    (game / "grea-probe.js").write_text((TARGET.parent / "WeixinProbe.js").read_text(encoding="utf-8").replace("= PLAN;", f"= {json.dumps(plan)};"), encoding="utf-8", newline="\n")
    start = game / "game.js"
    text = "import './grea-probe';\n" + start.read_text(encoding="utf-8")
    if like_iphone:
        lines = text.split("\n")
        place = next((number for number, line in enumerate(lines) if line.startswith("import ") and ENGINE in line), None)
        if place is None:
            fail("WEIXIN_RUN_ENGINE", "game.js", "没有找到载入引擎的那一行，不能模拟苹果手机。这一项只用于 Unity 的小游戏包。")
        lines.insert(place, "import './grea-no-float';")
        text = "\n".join(lines)
        shutil.copyfile(TARGET.parent / "WeixinNoFloat.js", game / "grea-no-float.js")
    start.write_text(text, encoding="utf-8", newline="\n")

    def project(document):
        document["appid"] = app_id
        document.setdefault("setting", {})["urlCheck"] = False  # The reports go to an address of this machine.

    edit(game / "project.config.json", project)
    kit = game / "wx-game-kit/config.json"
    if kit.is_file():
        edit(kit, lambda document: document["project"]["app"].update(appID=app_id))


def judge(heard, previous, growth):
    """(what is measured, why it failed)."""
    reasons, states = [], heard.states
    last = states[-1] if states else None
    if not states:
        reasons.append("小游戏没有回话：开发者工具没有打开它，或者一开始就停了。看开发者工具的控制台。")
    elif heard.started is None:
        reasons.append("引擎没有画出第一帧。")
    issues = {}
    for line in heard.lines:
        if line["kind"] in WRONG:
            issues.setdefault((line["kind"], without_ids(line["text"])[:2000]), []).append(line)
    if issues:
        reasons.append(f"有 {len(issues)} 种报错。")
    after = [state for state in states if heard.started is not None and state["second"] >= heard.started]
    speed = None
    if len(after) > 1 and (length := after[-1]["second"] - after[len(after) // 2]["second"]) > 0:
        speed = round((after[-1]["frames"] - after[len(after) // 2]["frames"]) / length, 1)
        if speed <= 0:
            reasons.append("后半段画面停住了，没有新的一帧。")
    stretch = None
    if last and all(last["canvas"]) and all(last["window"]):
        stretch = round((last["canvas"][1] / last["canvas"][0]) / (last["window"][1] / last["window"][0]) - 1, 4)
        if abs(stretch) > STRETCH:
            reasons.append(f"画面被拉长或压扁了 {abs(stretch) * 100:.1f}%：画布 {last['canvas']}，窗口 {last['window']}。")
    pictures = [described(path) for _, path in sorted(heard.pictures.items())]
    if heard.started is not None and not pictures:
        reasons.append("没有收到截图。")
    if any(row["dominantShare"] >= BLANK for row in pictures):
        reasons.append("截图几乎只有一种颜色，可能是黑屏。")
    memory = max((state["memory"] for state in states if state["memory"]), default=None)
    before = previous["memoryBytes"] if previous else None
    if memory is not None and before is not None and memory - before > growth:
        reasons.append(f"引擎内存比上一次多了 {mib(memory - before)}（{mib(before)} → {mib(memory)}），超过允许的 {mib(growth)}。网页的内存只增不减，要查是谁一次要了很多。")
    return dict(startSeconds=heard.started, framesPerSecond=speed, memoryBytes=memory, previousMemoryBytes=before, stretch=stretch, screenshots=pictures,
                issues=[dict(kind=kind, text=text or "（没有说明）", count=len(rows)) for (kind, text), rows in issues.items()]), reasons


def run(folder, output, *, seconds=40, start_timeout=120, taps=(), like_iphone=False, new_player=False, previous=None, growth=20 * 1024**2, cli=None, settle=4, progress=lambda text: None):
    package = Package(folder)
    app_id = os.environ.get(TEST_APP_ID_VARIABLE) or package.app_id()
    if not APP_ID.fullmatch(app_id):
        fail("WEIXIN_APP_ID", TEST_APP_ID_VARIABLE, "没有能打开它的 AppID。开发者工具里登录的人要有这个 AppID 的权限，也可以用测试号。")
    earlier = None
    if previous:
        earlier = load(read(Path(previous)))
        Draft202012Validator(RUN_DOCUMENT).validate(earlier)
    tool = Tool(find_cli(cli))
    output = new_output(output, [package.root])
    heard, game = Heard(output), output / "game"
    shutil.copytree(package.root, game)
    with listening(heard) as address:
        equip(game, address, app_id, seconds, [list(tap) for tap in taps], like_iphone, new_player)
        notes = forget_old(tool, [game], settle)
        progress("在开发者工具里打开")
        try:
            code, said = tool("open", "--project", game)
            end = time.monotonic() + start_timeout
            while heard.started is None and time.monotonic() < end:
                time.sleep(0.2)
            if not heard.states and code:
                fail("WEIXIN_RUN_FAILED", "open", "开发者工具没有打开它：" + (said.strip()[-500:] or f"退出码 {code}"))
            progress(f"看它运行 {seconds} 秒" if heard.started is not None else "没有等到第一帧")
            if heard.started is not None:
                time.sleep(seconds)
        finally:
            tool("close", "--project", game)
    shutil.rmtree(game)
    (output / "console.txt").write_text("".join(f"{line['second']:.1f} [{line['kind']}] {without_ids(line['text'])}\n" for line in heard.lines), encoding="utf-8", newline="\n")
    measured, reasons = judge(heard, earlier, growth)
    result = dict(contract=RUN, status="failed" if reasons else "passed", reasons=reasons, contentSha256=package.content_sha256, seconds=seconds,
                  likeIphone=like_iphone, newPlayer=new_player, **measured, notes=notes + NOTES)
    Draft202012Validator(RUN_DOCUMENT).validate(result)
    write_json(output / "weixin-run.json", result)
    return dict(result, report=str(output / "weixin-run.json"), console=str(output / "console.txt"))
