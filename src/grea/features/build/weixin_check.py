"""Check a finished WeChat mini-game package: what is in it, not how it was made. The Unity project is not needed.

A check that cannot be answered from the package is reported as not_run and never counts as passed.
"""

import json
import os
import re
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.weixin import CHECK, CHECK_DOCUMENT
from grea.development.release.build import load_config
from grea.development.release.size import LIMITS, budget_bytes, mib
from grea.development.release.weixin_package import APP_ID, Package, without_ids
from grea.host.provider_tools import acorn_file, node_executable
from grea.kernel.errors import fail
from grea.kernel.io import safe, write_json

from . import weixin_unity

APP_ID_VARIABLE = "GREA_WEIXIN_APPID"
SMALLEST_CODE = 4 * 1024**2
ECMA = 2019
TEST_CODE = ("UnityEngine.TestRunner", "nunit.framework")
TEXT = (".js", ".json", ".txt", ".html")
LISTED = 10
HOST = rb"(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|\[::1?\]|[\w-]+\.(?:local|localhost|test))"
# No word boundary in front: the texts of a program stand next to each other without a separator.
LOCAL = re.compile(rb"(?i)(?:https?|wss?)://" + HOST + rb"(?![\w.-])(?::\d+)?")
ENGINE_ADDRESS = b"https://localhost"  # UnityWebRequest resolves relative addresses against it in every build
SYNTAX = """
const {parse} = require(process.env.GREA_ACORN_FILE);
const source = require('fs').readFileSync(0, 'utf8'), ecmaVersion = Number(process.argv[1]);
let found = null;
for (const sourceType of ['module', 'script']) {
  try { parse(source, {ecmaVersion, sourceType}); found = null; break; }
  catch (error) { found = found || {message: error.message, near: source.slice(Math.max(0, error.pos - 30), error.pos + 30)}; }
}
console.log(JSON.stringify(found));
"""
NOTES = [
    "只看代码包本身。通过不代表能启动，也不代表手机上画得出来：真机的画面、内存、声音和网络仍要实际运行。",
    f"语法按 ES{ECMA} 判断，这是 2026-12-23 用微信开发者工具 2.02.2612010 实际上传时认的范围，没有找到官方说明。",
]


class Report:
    def __init__(self):
        self.rows = []

    def add(self, name, state, message, details=()):
        self.rows.append(dict(id=name, state=state, message=without_ids(message), details=[without_ids(text) for text in details][:LISTED]))

    def verdict(self):
        states = {row["state"] for row in self.rows}
        return "failed" if "failed" in states else "not_checked" if "not_run" in states else "passed"


def _files(report, package):
    wrong = [] if any(row["path"] == "game.js" for row in package.files) else ["没有 game.js"]
    wrong += [f"分包 {name} 是空的：{root}" for name, root in package.subpackages if not sum(row["bytes"] for row in package.part(root))]
    report.add("package.files", "failed" if wrong else "passed", "代码包缺文件。" if wrong else "入口和声明的分包都在。", wrong)


def _sizes(report, package, settings):
    sizes, hard = package.sizes(), LIMITS["weixin"]["values"]
    for name, label, key in (("size.main", "主包", "main"), ("size.package", "主包加全部分包", "package")):
        over = sizes[key] - hard[key]
        report.add(name, "failed" if over > 0 else "passed",
                   f"{label} {mib(sizes[key])}，微信的上限是 {mib(hard[key])}" + (f"，超了 {mib(over)}。" if over > 0 else "。"),
                   [f"{row['path']} {mib(row['bytes'])}" for row in sorted(package.files, key=lambda row: -row["bytes"])[:5]] if over > 0 else ())
    limits = {name: budget_bytes(value) for name, value in settings.get("subpackages", {}).items()}
    if not limits:
        report.add("size.subpackages", "not_applicable", "工程没有给分包定上限（release.json 的 weixin.subpackages）。")
        return sizes
    actual = {row["name"]: row["bytes"] for row in sizes["subpackages"]}
    wrong = [f"没有名叫 {name} 的分包" for name in limits if name not in actual]
    wrong += [f"{name} {mib(actual[name])}，工程定的上限是 {mib(limit)}，超了 {mib(actual[name] - limit)}"
              for name, limit in limits.items() if name in actual and actual[name] > limit]
    report.add("size.subpackages", "failed" if wrong else "passed", "分包超过工程自己定的上限。" if wrong else "分包都在工程定的上限内。", wrong)
    return sizes


def _program(report, package, unity, settings):
    if unity.program is None:
        if unity.data is None and not unity.unread:
            state, message = "not_applicable", "包里没有 Unity 的程序。"
        else:
            state, message = "not_run", "没有找到能读的 WebAssembly 程序。"
        for name in ("code.size", "code.entry"):
            report.add(name, state, message, unity.unread)
        return
    size, smallest = len(unity.program), budget_bytes(settings.get("smallestCode", SMALLEST_CODE))
    report.add("code.size", "failed" if size < smallest else "passed",
               f"程序 {mib(size)}（未压缩）" + (f"，不到 {mib(smallest)}：游戏代码可能被当成没用的删掉了，构建照样会报成功。" if size < smallest else "。"))
    try:
        found = weixin_unity.exports(unity.program)
    except (ValueError, UnicodeDecodeError) as error:
        report.add("code.entry", "failed", f"程序文件损坏：{error}")
        return
    good = weixin_unity.has_entry(unity.program)
    report.add("code.entry", "passed" if good else "failed",
               "程序有入口 main。" if good else "程序没有导出入口 main，游戏代码不会运行。检查导出函数清单里有没有 _main。",
               () if good else ["导出的有：" + ("、".join(sorted(found)[:20]) or "没有")])


def _untouched_scripts(package):
    """Scripts the DevTools upload as they are; all others they rewrite themselves."""
    setting = package.project.get("setting")
    setting = setting if isinstance(setting, dict) else {}
    scripts = package.scripts()
    if setting.get("es6") is not True:
        return scripts
    babel = setting.get("babelSetting")
    ignored = babel.get("ignore", []) if isinstance(babel, dict) else []
    patterns = [value.strip("/") for value in ignored if isinstance(value, str)]
    return [path for path in scripts if any(fnmatchcase(path, value) or path.startswith(value + "/") for value in patterns)]


def _syntax(report, package):
    scripts = _untouched_scripts(package)
    if not scripts:
        report.add("script.syntax", "passed", "所有脚本都由开发者工具转换语法。")
        return
    env = {key: value for key, value in os.environ.items() if key not in ("NODE_OPTIONS", "NODE_PATH")}
    wrong = []
    for path in scripts:
        try:
            with (package.root / path).open("rb") as stream:
                done = subprocess.run([node_executable(), "-e", SYNTAX, str(ECMA)], stdin=stream, capture_output=True, timeout=120,
                                      env=dict(env, GREA_ACORN_FILE=acorn_file()))
            found = json.loads(done.stdout.decode("utf-8"))
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            report.add("script.syntax", "not_run", "语法没有查成，需要 Node.js（grea system doctor 会说明怎样安装）。", [f"{path}：{type(error).__name__}"])
            return
        if found:
            wrong.append(f"{path}：{found['message']}，在 {found['near']!r} 附近")
    report.add("script.syntax", "failed" if wrong else "passed",
               "有微信上传时不认的新语法，模拟器里能跑也会被拒。换成旧写法再打包。" if wrong else f"不经转换的 {len(scripts)} 个脚本语法都认得。", wrong)


def _render(report, unity):
    if unity.data is None:
        state = "not_run" if unity.program is not None or unity.unread else "not_applicable"
        message = "包里没有引擎数据文件。数据放在服务器上时，用 --data 给出那个文件。" if state == "not_run" else "包里没有 Unity 的数据。"
        report.add("render.exposure", state, message)
        return
    try:
        value = weixin_unity.exposure(unity.data)
    except (ValueError, IndexError) as error:
        report.add("render.exposure", "not_run", f"渲染管线的曝光设置没有查成：{error}。在工程里看 UniversalRenderPipelineGlobalSettings 的 m_UseExposure。")
    else:
        report.add("render.exposure", "failed" if value else "passed",
                   "渲染管线开着曝光（m_UseExposure）。它每帧要 32 位浮点画布，苹果手机的小游戏不支持，整屏会是黑的，电脑和模拟器上看不出来。"
                   if value else "没有曝光设置。" if value is None else "渲染管线的曝光关着。")


def _test_code(report, package, unity, settings):
    own = settings.get("testCode", [])
    listed, names = weixin_unity.assemblies(unity.data), weixin_unity.identifiers(unity.data)
    found = [f"程序集 {name}" for name in (*TEST_CODE, *own) if listed and name in listed]
    texts = {path: package.raw(path) for path in package.scripts()}
    for name in own:
        word = re.compile(rb"(?<![\w.])" + re.escape(name.encode()) + rb"(?!\w)")
        if names and name in names and f"程序集 {name}" not in found:
            found.append(f"程序里的 {name}")
        found += [f"{path} 里的 {name}" for path, raw in texts.items() if Path(path).name == name or word.search(raw)]
    is_unity = unity.program is not None or unity.unread
    if found:
        report.add("release.testCode", "failed", "正式包里带着测试代码。", found)
    elif is_unity and (listed is None or own and names is None):
        report.add("release.testCode", "not_run", "没有读全程序的程序集和类型名字，只查了脚本。")
    else:
        extra = "" if settings.get("testCode") else "工程没有写自己的测试程序集（release.json 的 weixin.testCode），只查了通用的。"
        report.add("release.testCode", "passed", "没有找到测试代码。" + extra)
    development = weixin_unity.is_development(unity.data)
    if development is None:
        report.add("release.development", "not_run" if is_unity else "not_applicable", "包里没有引擎的启动设置。")
    else:
        report.add("release.development", "failed" if development else "passed",
                   "这是开发构建，会去连编辑器，不能发布。" if development else "不是开发构建。")


def _addresses(report, package, unity):
    found = []
    for row in package.files:
        if row["path"].lower().endswith(TEXT):
            found += [f"{row['path']}：{match}" for match in sorted({match[0].decode() for match in LOCAL.finditer(package.raw(row["path"]))})]
    report.add("release.addresses", "failed" if found else "passed", "代码包里写着本机或内网地址。" if found else "脚本和设置里没有本机或内网地址。", found)
    raw = weixin_unity.metadata(unity.data)
    if raw is None:
        is_unity = unity.program is not None or unity.unread
        report.add("release.addressesInCode", "not_run" if is_unity else "not_applicable", "没有读到程序里的文字。")
        return
    inside = sorted({match[0].decode() for match in LOCAL.finditer(raw)} - {ENGINE_ADDRESS.decode()})
    report.add("release.addressesInCode", "warning" if inside else "passed",
               "程序里编进了本机地址。可能只是没有配置时的默认值，确认正式包不会用到它。" if inside else "程序里没有本机地址。", inside)


def _app_id(report, package):
    actual, expected = package.app_id(), os.environ.get(APP_ID_VARIABLE)
    if not APP_ID.fullmatch(actual):
        report.add("app.id", "failed", "project.config.json 里没有正式的 AppID。")
    elif expected and actual != expected:
        report.add("app.id", "failed", f"包里的 AppID 和环境变量 {APP_ID_VARIABLE} 不一样。")
    elif expected:
        report.add("app.id", "passed", "AppID 和环境变量一致。")
    else:
        report.add("app.id", "not_run", f"没有设环境变量 {APP_ID_VARIABLE}，没有核对 AppID 是不是正式的（测试号的写法也一样）。")


def load_settings(config):
    if not config:
        return {}
    if not Path(config).is_file():
        fail("RELEASE_CONFIG", config, "找不到这个配置文件。")
    return load_config(Path(config)).get("weixin", {})


def check(folder, config=None, data=None, output=None):
    package, settings = Package(folder), load_settings(config)
    if output:
        output = safe(output)
        if output.is_relative_to(package.root):
            fail("WEIXIN_OUTPUT", output, "报告不能写进代码包，会被一起传上去。")
        if output.exists() or not output.parent.is_dir():
            fail("WEIXIN_OUTPUT", output, "报告要写成一个新文件，所在的目录要先有。")
    if data and not Path(data).is_file():
        fail("WEIXIN_DATA", data, "找不到这个数据文件。")
    report = Report()
    _files(report, package)
    sizes = _sizes(report, package, settings)
    unity = weixin_unity.open_package(package, safe(data) if data else None)
    _program(report, package, unity, settings)
    _syntax(report, package)
    _render(report, unity)
    _test_code(report, package, unity, settings)
    _addresses(report, package, unity)
    _app_id(report, package)
    notes = list(NOTES)
    if unity.program is not None or unity.data is not None:
        notes.append("渲染设置只查了曝光。深度图、延迟渲染和自己加的渲染步骤也可能用到苹果手机不支持的 32 位浮点画布，从包里读不出来，没有查。")
    if package.ignored:
        notes.append(f"project.config.json 写明不打包的 {len(package.ignored)} 个文件没有计入。")
    result = dict(contract=CHECK, verdict=report.verdict(), contentSha256=package.content_sha256, sizes=sizes, checks=report.rows, notes=notes)
    Draft202012Validator(CHECK_DOCUMENT).validate(result)
    if output:
        write_json(output, result)
    return result
