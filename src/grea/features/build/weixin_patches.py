"""Put a registered converter into the project copy and correct what it and Unity produce. A text that is not found exactly once stops the export."""

import json
import shutil
import subprocess
from pathlib import Path

from grea.development.unity import VERSION
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, safe, sha

from .weixin_recipes import LEFT_OUT, PACKAGE, RECIPES, REPOSITORY, TAKEN, TEXTURES

SDK_FILE = 256 * 1024**2


def change(text, changes, place):
    """The changed text and what was done. Nothing is changed when one of the texts is not there exactly once."""
    rows, wrong = [], []
    for one in changes:
        if one.needs and one.needs not in text:
            rows.append(dict(id=one.id, purpose=one.purpose, state="not_needed"))
            continue
        if (found := text.count(one.old)) != 1:
            wrong.append(f"{one.id}（{one.purpose}）找到 {found} 处")
            continue
        text = text.replace(one.old, one.new)
        rows.append(dict(id=one.id, purpose=one.purpose, state="applied"))
    if wrong:
        fail("WEIXIN_PATCH", place, f"{len(wrong)} 个补丁没有正好找到一处，没有修改：" + "；".join(wrong)
             + "。引擎或转换插件和登记的不一样，要重新核对补丁，不能跳过。", "blocked")
    return text, rows


def _left_out(name):
    plain = name.removesuffix(".meta")
    return any(plain == each or plain.startswith(each + "/") for each in LEFT_OUT)


def sdk_files(folder):
    """{path: bytes} of what is taken from the converter. Git on Windows may have changed the line ends of its text files."""
    result = {}
    for top in TAKEN:
        for path in [folder / top, folder / (top + ".meta"), *sorted((folder / top).rglob("*"))]:
            name = path.relative_to(folder).as_posix()
            if path.is_file() and path.name != ".DS_Store" and not _left_out(name):
                raw = read(path, max_bytes=SDK_FILE)
                result[name] = raw if b"\0" in raw else raw.replace(b"\r\n", b"\n")
    return result


def sdk_sha256(files):
    return sha(encoded({name: sha(raw) for name, raw in files.items()}))


def recipe_for(folder, emscripten):
    """The registered recipe for this very converter, Unity and Emscripten, and the converter's files."""
    folder = safe(folder)
    if not (folder / "Editor/WXConvertCore.cs").is_file():
        fail("WEIXIN_SDK", folder, f"这里不是微信的 Unity 转换插件。从 {REPOSITORY} 下载，切到提交 {' 或 '.join(one.commit[:8] for one in RECIPES)}，给出那个目录。")
    files = sdk_files(folder)
    found = sdk_sha256(files)
    known = [one for one in RECIPES if one.sdk_sha256 == found]
    if not known:
        fail("WEIXIN_SDK_VERSION", folder, f"这份转换插件没有登记过（内容 {found[:12]}）。登记过的是 {REPOSITORY} 的提交 "
             f"{'、'.join(one.commit for one in RECIPES)}。插件自己写的版本号不准，按文件内容认；改动过的插件也不认。")
    for one in known:
        if (one.unity, one.emscripten) == (VERSION, emscripten):
            return one, files
    fail("WEIXIN_RECIPE", emscripten, f"补丁是在 Unity {known[0].unity}（Emscripten {known[0].emscripten}）上核对的，现在是 Unity {VERSION}"
         f"（Emscripten {emscripten}）。要先核对补丁再登记，不能直接用。")


class Converter:
    """What build() adds to the project copy: the corrected converter, the scripts that run it and the Editor's settings for it."""

    def __init__(self, recipe, files, color_space, scripts, job):
        self.recipe, self.files, self.scripts, self.job = recipe, dict(files), scripts, job
        self.rows = []
        for name, changes in {**recipe.sdk, recipe.texture_library[color_space]: (TEXTURES,)}.items():
            text, rows = change(self.files[name].decode("utf-8"), changes, name)
            self.files[name] = text.encode("utf-8")
            self.rows += rows
        package = json.loads(self.files["package.json"])
        package.setdefault("dependencies", {}).update({name: "1.0.0" for name in recipe.modules})
        self.files["package.json"] = encoded(package)

    def install(self, workspace):
        target = workspace / "Packages" / PACKAGE
        if target.exists():  # The project's own copy of the converter, for its own code; the registered one takes its place.
            shutil.rmtree(target)
        for name, raw in self.files.items():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_bytes(raw)
        for name in self.files:
            if "/Brotli/" in name and not Path(name).suffix:
                (target / name).chmod(0o755)
        for name, raw in self.scripts.items():
            (workspace / name).parent.mkdir(parents=True, exist_ok=True)
            (workspace / name).write_bytes(raw)
        return {PACKAGE: sdk_sha256(self.files), **{name: sha(raw) for name, raw in self.scripts.items()}}


def unknown_rules(recipe, unmatched, script):
    """Rules of the converter that found nothing although this game uses the part of the engine they are for. ``script``: before the converter."""
    known = recipe.unmatched.union(*(rules for text, rules in recipe.unmatched_without.items() if text not in script))
    return [text for text in unmatched if fingerprint(text) not in known]


def fingerprint(rule):
    return sha(rule.encode("utf-8"))[:12]


def lower(module, script, helper, year):
    """Newer syntax becomes older syntax of the same meaning. The simulator runs both, but an upload is refused."""
    tools = module / "BuildTools/Emscripten"
    node = next((path for path in (tools / "node/node", tools / "node/node.exe", tools / "node/bin/node") if path.is_file()), None)
    modules = tools / "emscripten/node_modules"
    if not node or not modules.is_dir():
        fail("WEIXIN_TOOLS", tools, "Unity 的 WebGL 模块里没有找到 Node.js 或 Babel，请在 Unity Hub 重新安装这个模块。")
    done = subprocess.run([str(node), str(helper), str(modules), str(script), str(year)], stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    if done.returncode:
        fail("WEIXIN_SYNTAX_FAILED", script.name, "引擎脚本里有微信上传时不认、又换不掉的语法：" + done.stderr.decode("utf-8", "replace").strip()[:500])


def edit(path, operation):
    document = load(read(path))
    operation(document)
    path.write_bytes((json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
