"""Build a web, Android or iOS Player from a project copy and publish it with its identity and sizes."""

import os
import platform as host
import signal
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from grea import __version__
from grea.contracts.release import ASSETS_DOCUMENT, CONFIG_DOCUMENT, CONFIG_PATH, MANIFEST, MANIFEST_DOCUMENT
from grea.host.processes import signal_group
from grea.host.signals import exit_on_terminate
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, new_output, read, sha, write_json

from ..native_environment import editor_environment
from ..unity import VERSION, editor_path
from . import artifact, mobile, workspace as copies
from grea.kernel.unity_version import require_project

TARGET = Path(__file__).resolve().parent.parent / "targets/GreaReleaseBuild.cs"
OVERLAY = "Assets/GreaRelease"
PLAYER = "player"
# The Editor's name of each platform, and the folder of the module that builds it.
EDITOR_TARGETS = {"web": ("WebGL", "WebGLSupport"), "android": ("Android", "AndroidPlayer"), "ios": ("iOS", "iOSSupport")}
# The engine calls this module by name at startup, but IL2CPP stripping removes it from projects that never use it.
# Such a build reports success and then stops with "null function" in the browser.
LINK = b'<linker>\n  <assembly fullname="UnityEngine.ContentLoadModule" preserve="all"/>\n</linker>\n'
ASMDEF = b'{"name": "Grea.Release.Editor", "includePlatforms": ["Editor"], "autoReferenced": false}\n'


def overlay():
    return {"link.xml": LINK, "Editor/Grea.Release.Editor.asmdef": ASMDEF, "Editor/GreaReleaseBuild.cs": TARGET.read_bytes()}


def read_config(project):
    path = project / CONFIG_PATH
    return load_config(path) if path.is_file() else {}


def load_config(path):
    document = load(read(path))
    if error := next(Draft202012Validator(CONFIG_DOCUMENT).iter_errors(document), None):
        where = "/".join(map(str, error.absolute_path)) or "$"
        fail("RELEASE_CONFIG", f"{path}#{where}", error.message[:500])
    return document


def support(editor, platform):
    """Folder of the Editor's module for a platform, on every host layout."""
    name, folder = EDITOR_TARGETS[platform]
    # macOS: <version>/Unity.app/Contents/MacOS/Unity; Windows and Linux: <version>/Editor/Unity beside Data.
    roots = [editor.parent / "Data", *(editor.parents[index] for index in (1, 3) if index < len(editor.parents))]
    for root in roots:
        if (root / "PlaybackEngines" / folder).is_dir():
            return root / "PlaybackEngines" / folder
    extra = "，并勾选其中的 SDK、NDK 和 OpenJDK" if platform == "android" else ""
    fail(f"RELEASE_{name.upper()}_MODULE", editor, f"这个 Unity 没有安装 {name} 构建支持。请在 Unity Hub 给 {VERSION} 添加 {name} 模块{extra}。")


def plan(project, editor, scenes=(), development=False, platform="web", lacking=None):
    """Everything that can be decided and checked before the first copy. ``lacking``: a list that takes what is wrong with the
    scenes instead of stopping there, for a caller that names it together with more that is missing."""
    def scene(location, message):
        if lacking is None:
            fail("RELEASE_SCENES", location, message)
        lacking.append(message)

    if platform == "web":
        artifact.compressor()
    project = copies.unity_project(project)
    config = read_config(project)
    editor = editor_path(editor)
    module = support(editor, platform)
    extra = config.get("extraInputs", [])
    copies.check(project, extra)
    for name in config.get("remote", []):
        place = Path(name)
        if place.is_absolute() or ".." in place.parts or place.parts[0] in ("Library", "Temp", "Logs"):
            fail("RELEASE_REMOTE_PATH", name, "remote 写工程内的相对路径，例如 ServerData/WebGL。")
    chosen = list(scenes) or config.get("scenes") or copies.enabled_scenes(project)
    if not chosen:
        found = sorted(path.relative_to(project).as_posix() for path in (project / "Assets").rglob("*.unity"))
        scene(project, "构建设置里没有启用的场景。用 --scene 指定，候选：" + ("、".join(found[:10]) or "工程里没有场景"))
    if not config.get("contentBuild"):  # Content building may create the entry scene.
        for name in chosen:
            if not (project / name).is_file():
                scene(name, f"找不到场景 {name}。" if lacking is not None else "找不到这个场景。")
    version = module / "BuildTools/Emscripten/emscripten/emscripten-version.txt"
    return dict(project=project, editor=editor, extra=extra, scenes=chosen, development=development, config=config,
                contentBuild=config.get("contentBuild"), viewport=config.get("viewport"),
                emscripten=version.read_text(encoding="utf-8").strip().strip('"') if platform == "web" and version.is_file() else None)


def stop(process):
    """End the Editor with the compilers it started."""
    if os.name == "nt":
        process.kill()
    else:
        for code in (signal.SIGTERM, signal.SIGKILL):
            if not signal_group(process.pid, code):
                break
            try:
                process.wait(timeout=20)
                break
            except subprocess.TimeoutExpired:
                continue
    process.wait()


def run_editor(editor, workspace, job, log, timeout, platform="web", method="GreaReleaseBuild.Run"):
    require_project(workspace)
    command = [str(editor), "-batchmode", "-nographics", "-projectPath", str(workspace), "-buildTarget", EDITOR_TARGETS[platform][0],
               "-executeMethod", method, "-logFile", str(log)]
    with exit_on_terminate(), log.with_name(log.stem + "-console.log").open("wb") as console:
        environment = editor_environment("GREA_DEVELOPMENT_RELEASE_JOB", job)
        if platform == "android":
            environment.update(mobile.android_home())
        process = subprocess.Popen(command, cwd=workspace, env=environment,
                                   stdin=subprocess.DEVNULL, stdout=console, stderr=subprocess.STDOUT,
                                   start_new_session=os.name != "nt")
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop(process)
            fail("RELEASE_EDITOR_TIMEOUT", log, f"Unity 超过 {timeout} 秒没有完成，已停止。可以用 --timeout 加长。")
        except BaseException:
            stop(process)
            raise


def explain(report, log, code):
    """Turn a failed Editor run into the most specific cause its files prove."""
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    compile_errors = list(dict.fromkeys(line.strip() for line in text.splitlines() if ": error CS" in line))
    if compile_errors:
        fail("RELEASE_SCRIPTS_FAILED", log, f"脚本有 {len(compile_errors)} 个编译错误，第一个：{compile_errors[0][:600]}")
    if download := mobile.download_failure(text):
        fail("RELEASE_GRADLE_DOWNLOAD", log, f"Gradle 下载 Android 依赖失败，请检查网络后重试：{download}")
    if not report:
        fail("RELEASE_EDITOR_FAILED", log, f"Unity 退出码 {code}，没有写出构建结果，请看日志。")
    step = dict(content="资源构建（contentBuild）", scenes="场景检查", player="Player 构建").get(report["stage"], report["stage"])
    # A build step of the project that stops the build is named in the log only, not in Unity's result.
    cause = next((line.partition(":")[2].strip() for line in text.splitlines() if line.startswith("Error building Player: ")), "")
    fail("RELEASE_BUILD_FAILED", log, f"{step}失败：{cause[:1000] or report['error'][:1500]}")


def remote_files(workspace, roots):
    """What contentBuild left in the project's remote folders; a folder it did not create is listed as missing."""
    missing, rows = [], []
    for name in roots:
        place = workspace / name
        if not place.is_dir():
            missing.append(name)
            continue
        rows.extend(dict(row, path=f"{name.rstrip('/')}/{row['path']}") for row in artifact.inventory(place))
    return dict(roots=list(roots), missing=missing, files=sorted(rows, key=lambda row: row["path"]))


def build(project, output, editor, *, scenes=(), development=False, reuse_library=False, timeout=7200, platform="web",
          package="apk", version=None, build_number=None, addition=None, progress=lambda text: None):
    """``addition``: what a further platform puts into the project copy. Its install(workspace) returns {name: SHA-256} of what
    it added, which belongs to the identity of the build; its job is added to the Editor's."""
    request = plan(project, editor, scenes, development, platform)
    project = request["project"]
    output = new_output(output, [project])
    workspace, logs = output / "workspace", output / "logs"
    logs.mkdir()
    progress("复制工程并计算输入指纹")
    source, rows = copies.prepare(project, workspace, request["extra"], reuse_library)
    write_json(output / "inputs.json", dict(schemaVersion=1, files=rows))
    if (workspace / OVERLAY).exists():
        fail("RELEASE_RESERVED", OVERLAY, "工程里已有这个目录，它留给构建时的临时文件使用。")
    scripts = overlay()
    for name, raw in scripts.items():
        path = workspace / OVERLAY / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    scripts = {name: sha(raw) for name, raw in scripts.items()}
    if addition:
        scripts.update(addition.install(workspace))
    tools = dict(grea=__version__, unity=VERSION, emscripten=request["emscripten"],
                 host=f"{host.system()}-{host.machine()}",
                 buildScriptsSha256=sha(encoded(scripts)))
    parameters = dict(platform=platform, development=development, scenes=request["scenes"], contentBuild=request["contentBuild"],
                      viewport=request["viewport"], library="reused" if reuse_library else "cold")
    if platform != "web":
        parameters.update(mobile.parameters(request["config"], platform, package, version, build_number))
    # The viewport is for the browser check and the library only saves time: neither belongs to the content's identity.
    content_parameters = {key: value for key, value in parameters.items() if key not in ("library", "viewport")}
    origin = dict(inputs=source["inputsSha256"], tools=tools, parameters=content_parameters)
    guid = sha(encoded(origin))[:32]
    job, result, player, assets = logs / "job.json", logs / "build-result.json", output / PLAYER, logs / "assets.json"
    settings = dict(output=str(player), report=str(result), assets=str(assets), scenes=request["scenes"], development=development,
                    contentBuild=request["contentBuild"] or "", bundleManifest=request["config"].get("bundleManifest", ""), target=EDITOR_TARGETS[platform][0])
    if platform != "web":
        player.mkdir()
        settings.update(mobile.job(player, parameters, guid))
    if addition:
        settings.update(addition.job)
    write_json(job, settings)
    log = logs / "unity.log"
    progress(f"Unity 开始构建，日志：{log}")
    code = run_editor(request["editor"], workspace, job, log, timeout, platform)
    report = load(read(result)) if result.is_file() else None
    if code != 0 or not report or report["stage"] != "done":
        explain(report, log, code)
    progress("计算产物指纹和体积")
    if platform == "web":
        if not any(player.glob("Build/*.wasm")) or not any(player.glob("Build/*.data")):
            fail("RELEASE_ARTIFACT_FAILED", player, "Unity 报告成功，但没有生成代码或数据文件。")
        normalized, extra = artifact.pin_build_guid(player, guid), {}
    else:
        normalized, extra = mobile.collect(output, player, parameters, report, guid)
    files = artifact.inventory(player)
    content = artifact.content_sha256(files)
    created = datetime.now(timezone.utc)
    manifest = dict(schemaVersion=1, contract=MANIFEST, releaseId=f"{created:%Y%m%dT%H%M%SZ}-{content[:8]}-{platform}",
                    createdUtc=created.isoformat(timespec="seconds").replace("+00:00", "Z"), source=source, tools=tools,
                    parameters=parameters, artifact=dict(root=PLAYER, contentSha256=content, normalized=normalized),
                    sizes=(artifact if platform == "web" else mobile).sizes(player, files),
                    files=files, **extra)
    if assets.is_file():
        raw = read(assets, max_bytes=512 * 1024**2)
        Draft202012Validator(ASSETS_DOCUMENT).validate(load(raw, max_nodes=50_000_000))
        (output / "release-assets.json").write_bytes(raw)
        manifest["assets"] = dict(path="release-assets.json", sha256=sha(raw))
    if request["config"].get("remote"):
        manifest["remote"] = remote_files(workspace, request["config"]["remote"])
    if request["config"]:
        # The settings as built: release-size reads the budget from here unless it is given another file.
        write_json(output / "release-config.json", request["config"])
    Draft202012Validator(MANIFEST_DOCUMENT).validate(manifest)
    write_json(output / "release-manifest.json", manifest)
    return dict(manifest=str(output / "release-manifest.json"), player=str(player), workspace=str(workspace), log=str(log),
                warnings=report["warnings"],
                **{key: manifest[key] for key in ("releaseId", "source", "parameters", "artifact", "sizes", "app", "symbols") if key in manifest})
