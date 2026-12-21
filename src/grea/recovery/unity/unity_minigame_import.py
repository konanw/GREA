"""Open a converted Unity or Tuanjie mini game in the target Editor, and count what it can really load.

The converter writes the assets as the source Editor kept them. What the target Editor needs on top is added to a copy:
the packages' own scripts and Shaders, TextMesh Pro's settings, and a default pipeline asset for a game that used URP.
A generated script that does not compile would stop the whole project, so it is taken out and reported instead.
"""
import json
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json
from grea.kernel.unity_version import UNITY_EDITOR, require_project
from grea.recovery.prefab.unity.unity_prefab_script_tuples import rebind
from grea.recovery.unity import unity_tmp_shaders
from grea.recovery.unity.unity_repair_files import Changes

SCRIPTS = "Assets/Game/Scripts"
PROVIDER = "SourceRecovery/Code/Provider/Assets"
LEFT_OUT = "SourceRecovery/Code/NotCompiled"
PROBE = Path(__file__).parents[1] / "targets/unity_source/UnityMinigameProbe.cs"
PROBE_FOLDER = "Assets/GreaMinigameProbe"
# An assembly of its own: scripts and plugins of the game, which may repeat names of Unity, are not referenced.
PROBE_ASSEMBLY = dict(name="Grea.Recovery.MinigameProbe", includePlatforms=["Editor"], references=[], autoReferenced=False,
                      overrideReferences=True, precompiledReferences=[])
UNIVERSAL = "com.unity.render-pipelines.universal"
UNIVERSAL_RUNTIME = "Unity.RenderPipelines.Universal.Runtime"
PIPELINE = re.compile(r"((?:m_CustomRenderPipeline|customRenderPipeline): )\{[^}]*\}")
GUID = re.compile(rb"^guid: ([0-9a-f]{32})\r?$", re.M)
SCRIPT = re.compile(rb"m_Script: \{fileID: 11500000, guid: ([0-9a-f]{32})")
COMPILE_ERROR = re.compile(r"^(Assets/[^\n(]+\.cs)\(\d+,\d+\): error (CS\d+: [^\n]*)", re.M)
TAKEN_ASSEMBLY = re.compile(r"Assembly with name '([^']+)' already exists \((Assets/[^)]+\.asmdef)\)")
# Newer Editors keep parts of the engine in built-in packages that a project must name.
# Every older Unity had these built in, so the manifest of the source cannot name them.
SPLIT_MODULES = ("SpriteMask", "SpriteAtlas")
QUALIFIED = re.compile(r"global::([\w.]+)")
FORWARDED = re.compile(r"error CS1069: .*? forwarded to assembly 'UnityEngine\.(\w+)Module,")
REFERENCES = {".prefab", ".unity", ".asset", ".mat", ".controller", ".overridecontroller", ".anim", ".playable"}
TMP_FILES = ("TMP Settings.asset", "Default Style Sheet.asset", "LineBreaking Leading Characters.txt", "LineBreaking Following Characters.txt")
SCALER_FIELD = re.compile(r"^  m_(UiScaleMode|ReferencePixelsPerUnit|ScaleFactor|ScreenMatchMode|MatchWidthOrHeight): (-?[\d.]+(?:[eE][-+]?\d+)?)\s*$", re.M)
SCALER_SIZE = re.compile(r"^  m_ReferenceResolution:\s*\{?x: ([\d.]+),?\s+y: ([\d.]+)", re.M)
DOCUMENT = re.compile(rb"^--- !u!(\d+) &-?\d+( stripped)?", re.M)
ROUNDS = 6


def editor_packages(editor):
    """The folder of the packages that come with an Editor, or None."""
    for parent in Path(editor).resolve().parents:
        for name in ("Resources/PackageManager/BuiltInPackages", "Data/Resources/PackageManager/BuiltInPackages"):
            if (parent / name).is_dir():
                return parent / name
    return None


def guid_of(meta):
    found = GUID.search(read(meta))
    return found[1].decode() if found else None


def package_scripts(packages, names):
    """{class: GUID} of the scripts of the packages with these names or patterns; class names used twice are left out."""
    found, twice = {}, set()
    for package in sorted({path for name in names for path in packages.glob(name)}):
        for meta in package.rglob("*.cs.meta") if package.is_dir() else ():
            if {"Editor", "Tests"} & set(meta.relative_to(package).parts):
                continue
            name = meta.name.removesuffix(".cs.meta")
            if found.setdefault(name, guid := guid_of(meta)) != guid:
                twice.add(name)
    return {name: guid for name, guid in found.items() if guid and name not in twice}


def source_scripts(project, assembly):
    """{class: GUID} the exporter gave the scripts of one source assembly."""
    folder = project / PROVIDER / "Scripts" / assembly
    return {meta.name.removesuffix(".cs.meta"): guid_of(meta) for meta in folder.rglob("*.cs.meta")} if folder.is_dir() else {}


def replace_references(project, bindings):
    """Point the assets at other scripts; ``bindings``: {old GUID: new GUID}."""
    tuples, changed = {(old, 11500000, 3): (new, 11500000, 3) for old, new in bindings.items() if old and new and old != new}, 0
    for path in (project / "Assets").rglob("*") if tuples else ():
        if path.suffix.lower() not in REFERENCES or not path.is_file():
            continue
        raw = read(path, max_bytes=256 * 1024 ** 2)
        if (updated := rebind(raw, tuples)) != raw:
            path.write_bytes(updated)
            changed += 1
    return changed


def use_package_assembly(project, assembly, scripts):
    """Use the scripts of an installed package instead of the declarations generated for the same assembly."""
    own = source_scripts(project, assembly)
    changed = replace_references(project, {guid: scripts[name] for name, guid in own.items() if name in scripts})
    folder = project / SCRIPTS / assembly
    if folder.is_dir():
        shutil.rmtree(folder)
        Path(str(folder) + ".meta").unlink(missing_ok=True)
    return dict(assembly=assembly, scripts=sum(name in scripts for name in own), notInPackage=sorted(set(own) - set(scripts))[:50], files=changed)


def set_pipeline(project, packages):
    """Connect a URP game to the URP of the Editor; the source's pipeline settings do not fit it and are not used."""
    for name in ("GraphicsSettings.asset", "QualitySettings.asset"):
        path = project / "ProjectSettings" / name
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            path.write_text(PIPELINE.sub(r"\1{fileID: 0}", text), encoding="utf-8", newline="\n")
    if not (project / PROVIDER / "Scripts" / UNIVERSAL_RUNTIME).is_dir():
        return None
    if packages is None or not (packages / UNIVERSAL / "package.json").is_file():
        return dict(status="unavailable", reason="The Editor has no URP package")
    version = load(read(packages / UNIVERSAL / "package.json"))["version"]
    manifest = project / "Packages/manifest.json"
    data = load(read(manifest))
    data["dependencies"][UNIVERSAL] = version
    write_json(manifest, data)
    scripts = package_scripts(packages, (UNIVERSAL + "*", "com.unity.render-pipelines.core"))
    assemblies = sorted(path.name for path in (project / PROVIDER / "Scripts").glob("Unity.RenderPipelines.*") if path.is_dir())
    return dict(status="default", version=version, assemblies=[use_package_assembly(project, name, scripts) for name in assemblies])


def add_text_mesh_pro(project, packages):
    """TextMesh Pro draws nothing without its settings asset, and its older Shaders draw nothing in the new version."""
    package = packages and packages / unity_tmp_shaders.PACKAGE
    if not (project / PROVIDER / "Scripts/Unity.TextMeshPro").is_dir() or not package or not (package / unity_tmp_shaders.RESOURCES).is_file():
        return None
    shaders = unity_tmp_shaders.replace(Changes(project, write=True), package)
    settings = any(path.parent.name == "Resources" for path in (project / "Assets").rglob("TMP Settings.asset"))
    if not settings:
        resources = unity_tmp_shaders.read_resources(package / unity_tmp_shaders.RESOURCES, TMP_FILES)
        folder = project / "Assets/TextMesh Pro/Resources"
        folder.mkdir(parents=True, exist_ok=True)
        for name, (content, meta) in resources.items():
            if name in TMP_FILES:
                (folder / name).write_bytes(content)
                if meta:
                    (folder / (name + ".meta")).write_bytes(meta)
    return dict(shaders=shaders["counts"], settings="source" if settings else "package")


def missing_classes(project):
    """[{script, references}] of the source scripts that assets name and the project does not have."""
    provider = project / PROVIDER
    names = {guid_of(meta): meta.relative_to(provider).as_posix().removesuffix(".cs.meta").split("/", 1)[1]
             for meta in provider.rglob("*.cs.meta")} if provider.is_dir() else {}
    for meta in (project / "Assets").rglob("*.cs.meta"):
        names.pop(guid_of(meta), None)
    found = Counter()
    for path in (project / "Assets").rglob("*"):
        if path.suffix.lower() in REFERENCES and path.is_file():
            found.update(guid for guid in SCRIPT.findall(read(path, max_bytes=256 * 1024 ** 2)) if guid.decode() in names)
    return [dict(script=names[guid.decode()], references=count) for guid, count in found.most_common()]


# -- the Editor ------------------------------------------------------------------------------------------------------


def run_editor(editor, project, log, deadline, method=None, environment=None):
    """One batch run of the Editor; it is ended with this command, also when that is interrupted."""
    require_project(project)
    argv = [str(editor), "-batchmode", "-quit", "-projectPath", str(project), "-logFile", str(log)]
    process = subprocess.Popen(argv + (["-executeMethod", method] if method else []), cwd=project, env=dict(os.environ, **(environment or {})),
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return process.wait(timeout=max(1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return None
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def canvas_scaler(project):
    """The settings with which the game shows its interface, read from its CanvasScaler components; None without any.

    A scaler with a reference resolution says more than one with the default settings, and one in a scene more than one
    in a Prefab, which may belong to a tool. Among those the most frequent settings are used."""
    found = Counter()
    for path in sorted((project / "Assets").rglob("*")):
        if path.suffix.lower() not in (".unity", ".prefab") or not path.is_file():
            continue
        for block in read(path, max_bytes=256 * 1024 ** 2).decode("utf-8", errors="replace").split("\n--- ")[1:]:
            values = dict(SCALER_FIELD.findall(block))
            size = SCALER_SIZE.search(block)
            if not {"UiScaleMode", "ReferencePixelsPerUnit"} <= values.keys() or not size:
                continue
            number = lambda name, default: float(values.get(name, default))
            row = (int(values["UiScaleMode"]), int(values.get("ScreenMatchMode", 0)), number("ReferencePixelsPerUnit", 100), number("ScaleFactor", 1),
                   float(size[1]), float(size[2]), number("MatchWidthOrHeight", 0))
            if row[2] > 0:
                found[row, path.suffix.lower() == ".unity"] += 1
    if not found:
        return None
    (row, _), _ = max(found.items(), key=lambda item: (item[0][0][0] == 1, item[0][1], item[1]))
    return dict(zip(("mode", "match", "pixelsPerUnit", "scale", "width", "height", "weight"), row, strict=True))


def scene_objects(project):
    """[{path, count}]: the objects in every scene file before Unity opens the project; -1 for a file without any content. A binary scene is not read; it counts as 0.

    Unity replaces a scene file it cannot read by an empty scene, so afterwards nothing shows that it was damaged."""
    rows = []
    for path in sorted((project / "Assets").rglob("*.unity")):
        raw = read(path, max_bytes=256 * 1024 ** 2)
        found = DOCUMENT.findall(raw)
        count = sum(kind == b"1" and not stripped for kind, stripped in found) if found else 0 if b"\0" in raw[:64] else -1
        rows.append(dict(path=path.relative_to(project).as_posix(), count=count))
    return rows


def picture_size(scaler, size):
    """The size of the previews, turned on its side for a game that is designed for a landscape screen."""
    landscape = scaler and scaler["mode"] == 1 and scaler["width"] > scaler["height"]
    return (max(size), min(size)) if landscape else tuple(size)


def first_error(text):
    """The line of an Editor log that says why it stopped: a compile error before anything that follows from it, or None."""
    lines = [line.strip() for line in text.splitlines()]
    for mark in (re.compile(r"\berror CS\d+:"), re.compile(r"already exists \("), re.compile(r"Exception\b|^executeMethod ")):
        if found := next((line for line in lines if mark.search(line)), None):
            return found[:400]
    return None


def take_out(project, relative):
    """Move one script out of the project; assets keep the reference, which the Editor then shows as missing."""
    path = project / relative
    target = project / LEFT_OUT / Path(relative).relative_to("Assets")
    target.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", ".meta"):
        if Path(str(path) + suffix).is_file():
            shutil.move(str(path) + suffix, str(target) + suffix)


def add_modules(project, modules, packages):
    """Enable the built-in packages of these engine modules. Returns the added packages."""
    manifest = project / "Packages/manifest.json"
    data = load(read(manifest))
    wanted = {"com.unity.modules." + name.lower() for name in modules} - set(data["dependencies"])
    added = sorted(name for name in wanted if packages and (packages / name / "package.json").is_file())
    if added:
        data["dependencies"].update({name: load(read(packages / name / "package.json"))["version"] for name in added})
        write_json(manifest, data)
    return added


def users_of(project, removed):
    """{script: class} of the generated scripts that name one of the removed ones, directly or through another."""
    def declared(path):  # Assets/Game/Scripts/<assembly>/<namespace>/<class>.cs
        return ".".join(Path(path).with_suffix("").parts[len(Path(SCRIPTS).parts) + 1:])

    names = {path.relative_to(project).as_posix(): set(QUALIFIED.findall(read(path).decode("utf-8")))
             for path in sorted((project / SCRIPTS).rglob("*.cs"))}
    found, pending = {}, [declared(path) for path in removed]
    while pending:
        gone = pending.pop()
        for path, used in names.items():
            if path not in found and path not in removed and any(name == gone or name.startswith(gone + ".") for name in used):
                found[path] = gone
                pending.append(declared(path))
    return found


def settle_scripts(project, text, packages):
    """Remove what keeps the project from compiling. Returns the rows to report, empty when nothing can be done."""
    rows = []
    for assembly, path in sorted(set(TAKEN_ASSEMBLY.findall(text))):
        scripts = package_scripts(packages, ("com.unity.*",)) if packages else {}
        use_package_assembly(project, assembly, scripts)
        if (project / path).is_file():
            take_out(project, path)
        rows.append(dict(script=assembly, reason="An installed package has this assembly; its own scripts are used"))
    errors = {}
    for path, message in COMPILE_ERROR.findall(text):
        if path.startswith(SCRIPTS + "/"):
            errors.setdefault(path, message)
    # The next compile could only name the users of these scripts, one step at a time.
    for path, gone in users_of(project, set(errors)).items():
        errors[path] = "It uses " + gone + ", which was left out"
    for path, message in sorted(errors.items()):
        if (project / path).is_file():
            take_out(project, path)
            rows.append(dict(script=path, reason=message[:300]))
    return rows


def import_project(candidate, output, editor, budget=3000, previews=12, size=(750, 1334)):
    candidate, editor = Path(candidate).expanduser().resolve(), Path(editor).expanduser().resolve()
    if not (candidate / "Assets").is_dir() or not (candidate / "ProjectSettings/ProjectVersion.txt").is_file():
        fail("UNITY_PROJECT_MISSING", str(candidate), "这个目录不是转换出来的 Unity 工程。")
    if not editor.is_file():
        fail("EDITOR_PATH", str(editor), "找不到这个 Unity 可执行文件。")
    out = new_output(output, [candidate])
    project, deadline = out / "UnityProject", time.monotonic() + budget
    for name in ("Assets", "Packages", "ProjectSettings", "SourceRecovery/Code"):
        if (candidate / name).is_dir():
            shutil.copytree(candidate / name, project / name)
    packages = editor_packages(editor)
    report = dict(schemaVersion=1, status="started", unityVersion=UNITY_EDITOR, project=str(project), candidate=str(candidate),
                  pipeline=set_pipeline(project, packages), textMeshPro=add_text_mesh_pro(project, packages),
                  modules=add_modules(project, SPLIT_MODULES, packages), scriptsLeftOut=[], reason=None)
    receipt, scenes = out / "import.json", scene_objects(project)
    write_json(receipt, report)

    def stop(code, message):
        report.update(status="failed", reason=dict(code=code, message=message))
        write_json(receipt, report)
        return receipt, report

    for number in range(1, ROUNDS + 1):
        log = out / f"import-{number}.log"
        code = run_editor(editor, project, log, deadline)
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        if code == 0:
            break
        if code is None:
            return stop("IMPORT_TIMEOUT", f"Unity 在 {budget} 秒内没有完成导入，已停止。")
        if number < ROUNDS and (added := add_modules(project, FORWARDED.findall(text), packages)):
            report["modules"] += added
            continue
        rows = settle_scripts(project, text, packages)
        report["scriptsLeftOut"] += rows
        if not rows or number == ROUNDS:
            return stop("IMPORT_FAILED", "Unity 导入没有完成：" + (first_error(text) or "原因见 " + log.name))
    probe = project / PROBE_FOLDER
    (probe / "Editor").mkdir(parents=True)
    shutil.copyfile(PROBE, probe / "Editor" / PROBE.name)
    write_json(probe / "Editor" / (PROBE_ASSEMBLY["name"] + ".asmdef"), PROBE_ASSEMBLY)
    request, found = out / "probe-request.json", out / "probe.json"
    universal = bool(report["pipeline"] and report["pipeline"]["status"] == "default")
    scaler = canvas_scaler(project)
    width, height = picture_size(scaler, size)
    write_json(request, dict(output=str(found), previews=str(out / "previews"), previewCount=previews, width=width, height=height, universal=universal,
                             scaler=scaler or dict(pixelsPerUnit=0), scenes=scenes))
    log = out / "probe.log"
    code = run_editor(editor, project, log, deadline, "Grea.Recovery.MinigameProbe.Run", {"GREA_MINIGAME_PROBE": str(request)})
    shutil.rmtree(probe)
    Path(str(probe) + ".meta").unlink(missing_ok=True)
    if code is None:
        return stop("PROBE_TIMEOUT", f"工程已导入，但核对没有在剩余时间内完成，已停止。全部 Unity 步骤的时限是 {budget} 秒。")
    if code != 0 or not found.is_file():
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        return stop("PROBE_FAILED", "工程已导入，但核对没有完成：" + (first_error(text) or "原因见 " + log.name))
    result = json.loads(found.read_text(encoding="utf-8"))
    if error := result.pop("error"):
        return stop("PROBE_FAILED", "工程已导入，但核对没有完成：" + error.splitlines()[0][:400])
    rows = {key: result.pop(key) for key in ("unloadable", "missing", "shaderErrors", "unusable", "previews")}
    report.update(status="completed", counts=result, unloadablePrefabs=rows["unloadable"],
                  unusableAssets=[{key: row[key] for key in ("path", "kind", "detail")} for row in rows["unusable"]], prefabsWithMissingScripts=rows["missing"],
                  missingScriptClasses=missing_classes(project),
                  shaderErrors=rows["shaderErrors"], previews=[dict(prefab=row["path"], picture="previews/" + row["detail"]) for row in rows["previews"]],
                  previewCanvas=dict(width=width, height=height, scaler=scaler),
                  shaderErrorKinds=dict(Counter(row["detail"].split(": ", 1)[-1].split(" at ")[0][:80] for row in rows["shaderErrors"]).most_common(8)),
                  visual="Previews were rendered from the Prefabs. They were not compared with the original game.")
    write_json(receipt, report)
    return receipt, report
