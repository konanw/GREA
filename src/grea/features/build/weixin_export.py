"""Unity project -> WeChat mini-game package in one run: check what is needed, build, convert, correct, split, measure and check.

It ends with a local folder for the WeChat DevTools. It signs in nowhere, sends nothing and makes no preview code.
"""

import json
import os
import re
import shutil
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.weixin import EXPORT, EXPORT_DOCUMENT
from grea.development.release import artifact
from grea.development.release.build import PLAYER, TARGET, build, plan, run_editor, support
from grea.development.release.size import mib, size
from grea.development.release.weixin_package import APP_ID, Package
from grea.development.unity import VERSION
from grea.kernel.errors import DevelopmentError, fail
from grea.kernel.io import load, read, safe, write_json
from grea.kernel.output_limits import BUILD_FILE_BYTES, digest_file

from . import weixin_patches as patches
from .weixin_check import APP_ID_VARIABLE, ECMA, check
from .weixin_recipes import REPOSITORY, SDK_VARIABLE
from .weixin_recipes import SCRIPTS as OWN_SCRIPTS

TARGETS = TARGET.parent
SCRIPTS = {
    "Assets/GreaRelease/Weixin/Grea.Release.Weixin.asmdef":
        b'{"name": "Grea.Release.Weixin", "references": ["Wx", "WxEditor"], "includePlatforms": ["Editor"], "autoReferenced": false}\n',
    "Assets/GreaRelease/Weixin/GreaReleaseWeixin.cs": (TARGETS / "GreaReleaseWeixin.cs").read_bytes(),
    # YooAsset creates its file systems by name. Stripping removes them, and then no asset bundle can be opened.
    "Assets/GreaRelease/Weixin/link.xml": ('<linker>\n  <assembly fullname="YooAsset" ignoreIfMissing="1">\n' + "".join(
        f'    <type fullname="YooAsset.{name}FileSystem" preserve="all"/>\n' for name in ("Builtin", "Sandbox", "WebNetwork"))
        + "  </assembly>\n</linker>\n").encode(),
}
GAME, CONVERTED, CDN, REPORT = "minigame", "converted", "cdn", "weixin-export.json"
MEMORY = 256
# _main is missing from the converter's own list. Without it the linker takes the whole game for unused and still reports success.
FUNCTIONS = "_main,_sbrk,_emscripten_stack_get_base,_emscripten_stack_get_end"
METHODS = ("ccall", "cwrap", "stackTrace", "addRunDependency", "removeRunDependency", "FS_createPath", "FS_createDataFile",
           "lengthBytesUTF8", "stringToUTF8")
ORIENTATIONS = {"portrait": "Portrait", "landscape": "Landscape", "landscapeLeft": "LandscapeLeft", "landscapeRight": "LandscapeRight"}
NOTES = [
    "没有登录微信，没有上传，也没有生成预览二维码。",
    "没有在开发者工具和手机上运行过。能不能启动、画面、触摸、声音、存档和内存都要实际看。",
]


def linker_arguments(memory):
    names = ",".join(f'"{name}"' for name in METHODS)
    return (f" -s EXPORTED_FUNCTIONS={FUNCTIONS} -s ERROR_ON_UNDEFINED_SYMBOLS=0 -s TOTAL_MEMORY={memory}MB"
            f" -s EXPORTED_RUNTIME_METHODS='[{names}]'")


def _setting(project, name):
    found = re.search(rf"^  {name}: *(\S*)", (project / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8", errors="replace"), re.M)
    return found[1] if found else None


def orientation(project, settings):
    """The project's own choice; None when it lets the phone decide, which a mini-game cannot."""
    if name := settings.get("orientation"):
        return ORIENTATIONS[name]
    return {"0": "Portrait", "1": "Portrait", "2": "Landscape", "3": "Landscape"}.get(_setting(project, "defaultScreenOrientation"))


def _exposed(project):
    """Settings of the render pipeline with the exposure that leaves iPhones black."""
    found = []
    for path in (project / "Assets").rglob("*.asset"):
        with path.open("rb") as stream:
            if not stream.read(5) == b"%YAML" or path.stat().st_size > 4 * 1024**2:
                continue
        if re.search(rb"^\s*m_UseExposure: 1\s*$", path.read_bytes(), re.M):
            found.append(path.relative_to(project).as_posix())
    return found


def prepare(project, sdk, editor, scenes=(), development=False):
    """Everything that can be known before the first copy. All that is missing is named at once, not one item for each attempt."""
    lacking, recipe = [], None
    request = plan(project, editor, scenes, development, "web", lacking)
    project, settings = request["project"], request["config"].get("weixin", {})
    sdk = sdk or os.environ.get(SDK_VARIABLE)
    if not sdk:
        lacking.append(f"没有给出微信的 Unity 转换插件：从 {REPOSITORY} 下载，用 --sdk 或环境变量 {SDK_VARIABLE} 写它的目录")
    else:
        try:
            recipe = patches.recipe_for(sdk, request["emscripten"])
        except DevelopmentError as error:
            lacking.append(error.message.rstrip("。"))
    app_id = os.environ.get(APP_ID_VARIABLE, "")
    if not APP_ID.fullmatch(app_id):
        lacking.append(f"环境变量 {APP_ID_VARIABLE} " + ("里不是 wx 加 16 位的 AppID" if app_id else "没有设，要写小游戏的 AppID"))
    screen = orientation(project, settings)
    if not screen:
        lacking.append("工程没有固定横屏还是竖屏：在 Release/release.json 的 weixin.orientation 写 portrait 或 landscape")
    if exposed := _exposed(project):
        lacking.append(f"渲染管线开着曝光，苹果手机上整屏是黑的：把 {'、'.join(exposed)} 的 m_UseExposure 关掉")
    streaming = project / "Assets/StreamingAssets"
    if not settings.get("cdn") and streaming.is_dir() and any(path.is_file() and path.suffix != ".meta" for path in streaming.rglob("*")):
        lacking.append("Assets/StreamingAssets 里有文件，小游戏要从服务器下载它们：在 Release/release.json 的 weixin.cdn 写下载地址")
    if lacking:
        fail("WEIXIN_PREREQUISITES", project, f"还缺 {len(lacking)} 样，没有开始构建：" + "".join(f"\n{number}. {text.rstrip('。')}。" for number, text in enumerate(lacking, 1)))
    color = "linear" if _setting(project, "m_ActiveColorSpace") == "1" else "gamma"
    memory = settings.get("memoryMegabytes", MEMORY)
    converter = patches.Converter(*recipe, color, SCRIPTS, dict(emscriptenArgs=linker_arguments(memory), defines=settings.get("defines", [])))
    return request, converter, dict(orientation=screen, memoryMegabytes=memory, cdn=settings.get("cdn", ""), development=development, defines=settings.get("defines", [])), app_id


def convert(output, request, settings, timeout):
    """WeChat's converter works on a copy of the finished Player, under the file names it insists on."""
    logs, stage = output / "logs", output / CONVERTED
    for path in sorted((output / PLAYER / "Build").iterdir()):
        target = stage / "webgl/Build" / path.name.replace(PLAYER, "webgl", 1)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    job, result, log = logs / "weixin-job.json", logs / "weixin-result.json", logs / "unity-weixin.log"
    write_json(job, dict(settings, report=str(result), folder=str(stage)))
    code = run_editor(request["editor"], output / "workspace", job, log, timeout, method="GreaReleaseWeixin.Run")
    report = load(read(result)) if result.is_file() else None
    if code != 0 or not report or not report["succeeded"]:
        reason = (report or {}).get("error") or f"Unity 退出码 {code}"
        fail("WEIXIN_CONVERT_FAILED", log, f"微信的转换插件没有做完：{reason[:1200]}" + "".join(f"\n{text[:300]}" for text in (report or {}).get("errors", [])[:3]))
    game = stage / GAME
    # The converter reports success as well when it could not compress a file or put the data into the package.
    expected = {"引擎脚本": "framework.js", "程序": "wasmcode/*.br", "首资源包": "data-package/*.data.bin", "设置": "wx-game-kit/config.json"}
    missing = [name for name, pattern in expected.items() if not any(game.glob(pattern))]
    if missing:
        data = next(iter(stage.glob("webgl/*.data.bin")), None)
        fail("WEIXIN_CONVERT_FAILED", game, f"转换插件说成功了，但是没有生成{'、'.join(missing)}。"
             + (f"首资源包压缩后 {mib(data.stat().st_size)}，和程序加起来放不进代码包时会这样。" if data and "首资源包" in missing else "") + f"看日志 {log.name}。")
    return report["unmatched"]


def correct(output, converter, unmatched, module, app_id, title):
    """The converted package with the registered corrections, as the DevTools open it."""
    recipe = converter.recipe
    built = (output / PLAYER / f"Build/{PLAYER}.framework.js").read_text(encoding="utf-8")
    if unknown := patches.unknown_rules(recipe, unmatched, built):
        fail("WEIXIN_RULES", output / CONVERTED, f"转换插件有 {len(unknown)} 条规则没有找到要改的地方，登记补丁时不是这样："
             + "".join(f"\n{patches.fingerprint(text)} {text[:160]}" for text in unknown[:20]) + "\n要先看清楚它们管什么，再登记。", "blocked")
    game = output / GAME
    shutil.copytree(output / CONVERTED / GAME, game)
    for name in recipe.copies:
        path = game / name
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    script, rows = game / "framework.js", []
    for path, changes in ((script, recipe.script), (game / "game.js", recipe.start)):
        text, done = patches.change(path.read_text(encoding="utf-8"), changes, path.name)
        path.write_bytes(text.encode("utf-8"))
        rows += done
    for name, source in OWN_SCRIPTS.items():
        shutil.copyfile(TARGETS / source, game / name)
    patches.lower(module, script, TARGETS / "WeixinLowerSyntax.js", ECMA)

    def project(document):
        document.update(appid=app_id, projectname=title)

    def kit(document):
        document["project"]["app"].update(name=title, appID=app_id)

    patches.edit(game / "project.config.json", project)
    patches.edit(game / "wx-game-kit/config.json", kit)
    # The Player only has WebGL 2, and the plain high performance mode of iPhones has known faults with it.
    patches.edit(game / "game.json", lambda document: document.update({"iOSHighPerformance": True, "iOSHighPerformance+": True}))
    return rows


def _title(project):
    name = _setting_line(project, "productName")
    try:
        return json.loads(name) if name.startswith('"') else name.strip("'")
    except ValueError:
        return name


def _setting_line(project, name):
    found = re.search(rf"^  {name}: (.*)$", (project / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8", errors="replace"), re.M)
    return found[1].strip() if found and found[1].strip() else "Game"


def export(project, output, editor, *, sdk=None, scenes=(), development=False, reuse_library=False, timeout=7200, previous=None, progress=lambda text: None):
    request, converter, settings, app_id = prepare(project, sdk, editor, scenes, development)
    output = safe(output)
    sdk = safe(sdk or os.environ[SDK_VARIABLE])
    if output.is_relative_to(sdk) or sdk.is_relative_to(output):
        fail("OUTPUT_OVERLAP", output, "输出目录不能和转换插件的目录重叠。")
    built = build(request["project"], output, editor, scenes=scenes, development=development, reuse_library=reuse_library, timeout=timeout,
                  addition=converter, progress=progress)
    progress("转换成小游戏")
    unmatched = convert(output, request, settings, timeout)
    progress("打补丁并整理代码包")
    rows = converter.rows + correct(output, converter, unmatched, support(request["editor"], "web"), app_id, _title(request["project"]))
    remote = _remote(output, settings["cdn"])
    progress("统计体积并检查")
    sizes = size(output, None, "weixin", None, output / GAME)
    config = output / "release-config.json"
    checked = check(output / GAME, config if config.is_file() else None, output=output / "weixin-check.json")
    package, recipe = Package(output / GAME), converter.recipe
    verdict = "failed" if checked["verdict"] == "failed" or sizes["verdict"] == "exceeded" else checked["verdict"]
    result = dict(
        contract=EXPORT, verdict=verdict, source=built["source"],
        tools=dict(unity=VERSION, emscripten=request["emscripten"], converter=dict(commit=recipe.commit, sha256=recipe.sdk_sha256, recipe=recipe.id)),
        parameters=dict({key: value for key, value in settings.items() if key != "cdn"}, scenes=request["scenes"], hasCdn=bool(settings["cdn"])),
        player=built["artifact"]["contentSha256"], patches=rows,
        converterRules=dict(unmatched=len(unmatched)),
        package=dict(root=GAME, contentSha256=package.content_sha256, sizes=package.sizes(), files=package.files), remote=remote, generated=generated(output),
        checks=dict(package=checked["verdict"], size=sizes["verdict"], devtools="not_run", phone="not_run"), notes=NOTES)
    Draft202012Validator(EXPORT_DOCUMENT).validate(result)
    write_json(output / REPORT, result)
    problems = [f"{row['id']}：{row['message']}" for row in checked["checks"] if row["state"] in ("failed", "warning", "not_run")]
    problems += [row["message"] for row in sizes["problems"]]
    update = dict(update=new_files(remote, previous)) if previous else {}
    return dict({key: value for key, value in result.items() if key not in ("patches", "package", "remote")}, **update,
                remote=dict(files=len(remote), bytes=sum(row["bytes"] for row in remote), folder=str(output / CDN) if remote else None),
                package={key: value for key, value in result["package"].items() if key != "files"},
                patches={state: sum(row["state"] == state for row in rows) for state in ("applied", "not_needed")},
                problems=problems, folder=str(output / GAME), report=str(output / REPORT), check=str(output / "weixin-check.json"), size=sizes["report"])


def generated(output):
    """Files of Assets that contentBuild made again and that are not the ones of the project any more."""
    before = {row["path"]: row["sha256"] for row in load(read(output / "inputs.json", max_bytes=256 * 1024**2), max_nodes=8_000_000)["files"]}
    root = output / "workspace"
    return [name for name, value in before.items() if name.startswith("Assets/")
            and (not (root / name).is_file() or digest_file(root / name, max_bytes=BUILD_FILE_BYTES) != value)]


def new_files(remote, previous):
    """What has to be uploaded, and what a player who had the earlier version downloads again at most."""
    earlier = load(read(Path(previous), max_bytes=64 * 1024**2), max_nodes=8_000_000)
    Draft202012Validator(EXPORT_DOCUMENT).validate(earlier)
    before = {row["path"]: row["sha256"] for row in earlier["remote"]}
    # A changed file under its old name would break players who still run the old package.
    overwritten = [row["path"] for row in remote if before.get(row["path"], row["sha256"]) != row["sha256"]]
    added = [row for row in remote if row["path"] not in before]
    return dict(files=[row["path"] for row in added], bytes=sum(row["bytes"] for row in added), total=len(remote), overwritten=overwritten)


def _remote(output, cdn):
    """What the game downloads while it runs, laid out as it has to lie below the address in weixin.cdn."""
    source = output / PLAYER / "StreamingAssets"
    manifest = load(read(output / "release-manifest.json", max_bytes=256 * 1024**2), max_nodes=8_000_000)
    roots = [name for name in manifest.get("remote", {}).get("roots", []) if name not in manifest["remote"]["missing"]]
    has_player_files = source.is_dir() and any(path.is_file() for path in source.rglob("*"))
    if not has_player_files and not roots:
        return []
    if not cdn:
        fail("WEIXIN_CDN", source, "构建后 StreamingAssets 或 remote 的目录里有文件，小游戏要从服务器下载它们。在 Release/release.json 的 weixin.cdn 写下载地址，再做一次。")
    if has_player_files:
        shutil.copytree(source, output / CDN / "StreamingAssets")
    for name in roots:
        shutil.copytree(output / "workspace" / name, output / CDN / name, dirs_exist_ok=True)
    return artifact.inventory(output / CDN)
