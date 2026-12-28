"""Hand a mini-game package to WeChat through its DevTools and prove that the platform received this package.

The DevTools reuse what they compiled earlier: after a new export they can send the old package and still report success,
and their command line ends with 0 when it failed. So the caches are cleared first, and afterwards the sizes the platform
reports are compared with the local files. Nothing is sent without ``execute``.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.weixin import SEND, SEND_DOCUMENT
from grea.development.release.weixin_package import Package, without_ids
from grea.kernel.errors import fail
from grea.kernel.io import safe

from .weixin_check import APP_ID_VARIABLE, check

CLI_VARIABLE = "GREA_WEIXIN_CLI"
PLACES = {"darwin": ("/Applications/wechatwebdevtools.app/Contents/MacOS/cli",),
          "win32": (r"C:\Program Files (x86)\Tencent\微信web开发者工具\cli.bat",)}
QUICK, LONG = 120, 1800  # seconds
SCRIPT_CHANGE = 200  # bytes the platform adds to the few empty or tiny scripts of a subpackage
LEAST_SCRIPT = 1024  # above this a subpackage's scripts are rewritten too much to compare its size
NOTES = {
    "main": "主包和以脚本为主的分包会被微信改写，大小没法比，只能靠清缓存和游戏里显示的版本号来认。",
    "same": f"大小一致说明传的是这次的程序和数据，不能证明每个字节相同：相差不到 {SCRIPT_CHANGE} 字节看不出来。",
}


def find_cli(given=None):
    chosen = given or os.environ.get(CLI_VARIABLE)
    if chosen:
        return Path(chosen) if Path(chosen).is_file() else fail("WEIXIN_CLI", "--cli-path", "找不到这个命令行工具。")
    found = next((Path(path) for path in PLACES.get(sys.platform, ()) if Path(path).is_file()), None)
    return found or fail("WEIXIN_CLI", "--cli-path", f"没有找到微信开发者工具。装好以后再试，或用 --cli-path、环境变量 {CLI_VARIABLE} 指定它的 cli。")


class Tool:
    def __init__(self, cli):
        self.cli = str(cli)

    def __call__(self, *words, timeout=QUICK):
        """(exit code, what it said). The exit code alone proves nothing."""
        env = {key: value for key, value in os.environ.items() if key != APP_ID_VARIABLE}
        try:
            done = subprocess.run([self.cli, *map(str, words), "--lang", "zh"], capture_output=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            fail("WEIXIN_SEND_TIMEOUT", words[0], f"开发者工具 {timeout} 秒没有回应。它可能在等登录，或者没有打开 设置 → 安全 → 服务端口。", "failed")
        except OSError as error:
            fail("WEIXIN_SEND_FAILED", words[0], f"开发者工具没有启动：{error.strerror}", "failed")
        return done.returncode, without_ids((done.stdout + done.stderr).decode("utf-8", "replace"))


def forget_old(tool, folders, settle):
    """Close the windows that may hold the caches, then clear them."""
    for folder in folders:
        tool("close", "--project", folder)  # fails when the project is not open, which is as good
    time.sleep(settle)
    notes = []
    for kind in ("compile", "file"):
        code, said = tool("cache", "--clean", kind)
        if code:
            notes.append(f"{kind} 缓存没有清成（{said.strip().splitlines()[-1][:200] if said.strip() else code}），是不是旧包只能靠大小来认。")
    return notes


def received(path):
    """{part: bytes} from the info file the DevTools write after a transfer; None when there is none."""
    try:
        rows = json.loads(path.read_text("utf-8-sig"))["size"]["packages"]
        return {row["name"].strip("/"): int(row["size"]) for row in rows}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def compare(package, platform):
    """One row per part. Only subpackages of programs and data arrive as they are."""
    platform, rows = dict(platform), []
    platform.pop("TOTAL", None)
    main = platform.pop("main", platform.pop("__APP__", None))
    rows.append(dict(name="main", localBytes=package.sizes()["main"], platformBytes=main, state="missing" if main is None else "not_compared"))
    for name, root in package.subpackages:
        files = package.part(root)
        local = sum(row["bytes"] for row in files)
        scripts = sum(row["bytes"] for row in files if row["path"].lower().endswith((".js", ".json")))
        there = platform.pop(root, platform.pop(name, None))
        if there is None:
            state = "missing"
        elif scripts > LEAST_SCRIPT:
            state = "not_compared"
        else:
            state = "same" if abs(there - local) <= SCRIPT_CHANGE else "different"
        rows.append(dict(name=name, localBytes=local, platformBytes=there, state=state))
    return rows + [dict(name=name, localBytes=None, platformBytes=size, state="extra") for name, size in sorted(platform.items())]


def _verdict(rows):
    states = {row["state"] for row in rows}
    if states & {"different", "missing", "extra"}:
        return "mismatch"
    return "sent" if "same" in states else "unverified"


def _reasons(said):
    lines = [line.strip() for line in said.splitlines() if ("rror" in line or "message" in line or "失败" in line) and " at " not in line]
    return "；".join(line[:300] for line in lines[:5]) or said.strip()[-500:] or "它什么也没有说"


def _arguments(action, version, description, qr):
    if action == "upload":
        if not version or not description or qr:
            fail("WEIXIN_SEND_ARGUMENTS", "upload", "上传要写 --version 和 --description，不用 --qr。")
        return None
    if version or description or not qr:
        fail("WEIXIN_SEND_ARGUMENTS", "preview", "预览要写 --qr（二维码存成哪个新文件），不用 --version 和 --description。")
    qr = safe(qr)
    if qr.exists() or not qr.parent.is_dir() or qr.suffix.lower() != ".png":
        fail("WEIXIN_SEND_ARGUMENTS", "--qr", "二维码要存成一个新的 .png 文件，所在的目录要先有。")
    return qr


def send(folder, action, *, version=None, description=None, qr=None, execute=False, cli=None, config=None, data=None, also_close=(), settle=4):
    qr = _arguments(action, version, description, qr)
    package = Package(folder)
    checked = check(folder, config, data)
    failed = [row["message"] for row in checked["checks"] if row["state"] == "failed"]
    if any(row["id"] == "app.id" and row["state"] == "failed" for row in checked["checks"]):
        fail("WEIXIN_APP_ID", "project.config.json", f"AppID 不对，或者和环境变量 {APP_ID_VARIABLE} 不一样。没有传。")
    if failed and action == "upload":
        fail("WEIXIN_CHECK_FAILED", package.root, "包没有通过检查，不上传：" + " ".join(failed), "blocked")
    if checked["contentSha256"] != package.content_sha256:
        fail("WEIXIN_PACKAGE_CHANGED", package.root, "检查的时候包变了，等打包完成再试。")
    result = dict(contract=SEND, status="planned", action=action, **(dict(version=version, description=description) if action == "upload" else {}),
                  contentSha256=package.content_sha256, check=checked["verdict"], parts=[],
                  notes=[f"检查没有通过，预览只用来找问题：{text}" for text in failed])
    if not execute:
        result["parts"] = [dict(name=row["name"], localBytes=row["bytes"], platformBytes=None, state="not_compared")
                           for row in (dict(name="main", bytes=checked["sizes"]["main"]), *checked["sizes"]["subpackages"])]
        result["notes"].append("什么都没有传。确认是这个包、这个版本，再加 --execute。")
    else:
        _transfer(result, package, Tool(find_cli(cli)), qr, also_close, settle)
    Draft202012Validator(SEND_DOCUMENT).validate(result)
    return result


def _transfer(result, package, tool, qr, also_close, settle):
    result["notes"] += forget_old(tool, [package.root, *also_close], settle)
    with tempfile.TemporaryDirectory(prefix="grea-weixin-") as folder:
        info, picture = Path(folder) / "info.json", Path(folder) / "qr.png"
        if result["action"] == "upload":
            words = ["upload", "--version", result["version"], "--desc", result["description"]]
        else:
            words = ["preview", "--qr-format", "image", "--qr-output", picture]
        _, said = tool(*words, "--project", package.root, "--info-output", info, timeout=LONG)
        platform = received(info)
        if platform is None:
            fail("WEIXIN_SEND_FAILED", result["action"], "没有传成，平台没有报告收到的大小：" + _reasons(said), "failed")
        result.update(parts=compare(package, platform), sentUtc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
        result["status"] = _verdict(result["parts"])
        if Package(package.root).delivered_sha256() != package.delivered_sha256():
            result["status"] = "mismatch"
            result["notes"].append("传的时候本地的包变了，传上去的不能算这一份。")
        if result["status"] == "mismatch":
            result["notes"].append("平台收到的不是这一份，不要用它的二维码，不要设成体验版，也不要提审。关掉开发者工具再传一次。")
        else:
            result["notes"].append(NOTES["main"])
            if result["status"] == "sent":
                result["notes"].append(NOTES["same"])
        if qr and result["status"] != "mismatch":
            if not picture.is_file():
                fail("WEIXIN_SEND_FAILED", "preview", "传成了，但没有生成二维码：" + _reasons(said), "failed")
            shutil.copyfile(picture, qr)
            result["qr"] = str(qr)
