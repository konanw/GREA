"""Background test Players of a macOS Unity project, built from a copy so that the project itself is never written.

`copy_project` copies what a build needs, adds the viewport runtime and opens the copy once, `build` builds the copy,
`package` turns the result into a background Player with a manifest of its own, and `smoke` starts that Player,
photographs its off-screen viewport and reads its log. The first two start Unity; none of them needs project code.
"""
import json
import os
import plistlib
import re
import shutil
import subprocess
import time
from pathlib import Path

from grea.kernel.errors import DevelopmentError, fail
from grea.kernel.io import encoded, inside, load, new_output, read, safe, sha, write_json
from grea.kernel.output_limits import BUILD_FILE_BYTES, digest_file
from . import qa_steps, unity, viewport
from .context import inspect
from grea.kernel.unity_version import require_project

COPY, PACKAGE, SMOKE = ("grea-development-player-copy/1", "grea-development-player-package/1",
                        "grea-development-player-smoke/1")
PROJECT = "UnityProject"
PARTS = ("Assets", "Packages", "ProjectSettings")
# Other folders of the project are copied as well, because its build code may read them, except what is made anew.
GENERATED = {"library", "temp", "logs", "obj", "build", "builds", "usersettings", "memorycaptures", "recordings"}
# Parts of the import cache that describe the old place or a running Editor. Unity creates them again.
UNCOPIED_CACHE = {"Bee", "PlayerDataCache", "BuildPlayerData", "EditorInstance.json", "LastBuild.buildreport", "ilpp.pid"}
# What the viewport runtime needs to draw canvases and save pictures. A project may leave these modules out.
MODULES = ("com.unity.modules.audio", "com.unity.modules.imageconversion", "com.unity.modules.ui")
MANIFEST_BYTES = 128 * 1024**2
OPEN_SECONDS, BUILD_SECONDS = 3 * 3600, unity.LONGEST_TIMEOUT
BUILD_ATTEMPTS = 3
METHOD = re.compile(r"[A-Za-z_][\w+]*(?:\.[A-Za-z_][\w+]*)+")
EXCEPTION = re.compile(r"^(?:[A-Za-z_][\w.+`]*)?Exception\b.*", re.M)
# A converted Cocos game reports what stopped its own code this way instead of throwing out of the engine.
SOURCE_ERROR = re.compile(r"^GREA (?:(?:source package|source scene launch|Creator38 source) stopped"
                          r"|Creator38 source rejected|source lifecycle|source component construct)\b.*|^GreaJsValues_\w+Throw: .*", re.M)
MISSING_SCRIPT = re.compile(r"^The referenced script .* is missing!.*", re.M)


def scenes(project):
    """Enabled scenes of the build settings, else the only scene called Boot; with the candidates when it is unclear."""
    root = safe(project)
    settings = inside(root, "ProjectSettings/EditorBuildSettings.asset")
    listed = []
    if settings.is_file():
        text = read(settings).decode("utf-8", errors="replace")
        for enabled, path in re.findall(r"^\s*- enabled: (\d)\s*\n\s*path: (.+?)\s*$", text, re.M):
            path = path.strip("'\"")
            if enabled == "1" and (root / path).is_file():
                listed.append(path)
    if listed:
        return listed, "EditorBuildSettings.asset", []
    found = sorted(path.relative_to(root).as_posix() for path in (root / "Assets").rglob("*.unity") if path.is_file())
    boot = [path for path in found if Path(path).stem.casefold() == "boot"]
    if len(boot) == 1 or len(found) == 1:
        return boot if len(boot) == 1 else found, "Assets", []
    return [], None, found


def product_name(project):
    """The project's product name as a plain file name."""
    text = read(inside(safe(project), "ProjectSettings/ProjectSettings.asset")).decode("utf-8", errors="replace")
    match = re.search(r"^  productName: (.*)$", text, re.M)
    name = re.sub(r"[^A-Za-z0-9_-]+", "", match[1] if match else "")[:64]
    return name if re.match(r"[A-Za-z]", name) else "Game"


def project_state(project):
    """Size and modification time of every file a build reads: whether a large project changed, without reading it."""
    root, rows = Path(project), {}
    for part in PARTS:
        for parent, _, names in os.walk(root / part):
            for name in names:
                found = os.lstat(os.path.join(parent, name))
                rows[os.path.relpath(os.path.join(parent, name), root).replace(os.sep, "/")] = [found.st_size, found.st_mtime_ns]
    return rows


# -- copy --------------------------------------------------------------------------------------------------------


def _clone(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["/bin/cp", "-c", "-R", str(source), str(target)], capture_output=True, text=True, errors="replace")
    if done.returncode:
        fail("PLAYER_COPY_FAILED", target, done.stderr[-1000:])


def _editor_open(project):
    try:
        from .adoption import native_lock
        native_lock(project)
        return False
    except DevelopmentError:
        return True


def _packages(source, copy):
    """Add the needed modules and bring local packages along: Unity writes into a package it uses from a folder."""
    path = copy / "Packages/manifest.json"
    document = load(read(path))
    dependencies = document.setdefault("dependencies", {})
    added = [name for name in MODULES if name not in dependencies]
    dependencies.update({name: "1.0.0" for name in added})
    embedded = []
    for name, version in list(dependencies.items()):
        if not isinstance(version, str) or not version.startswith("file:"):
            continue
        place = (source / "Packages" / version[5:]).resolve()
        if place.is_dir():
            if not (copy / "Packages" / name).exists():
                _clone(place, copy / "Packages" / name)
            del dependencies[name]
            embedded.append(name)
        elif place.is_file():
            dependencies[name] = "file:" + place.as_posix()
        else:
            fail("PLAYER_COPY_PACKAGE", name, "The local package does not exist: " + str(place))
    if added or embedded or dependencies != load(read(path)).get("dependencies"):
        path.write_bytes(encoded(document))
        lock = copy / "Packages/packages-lock.json"
        if embedded and lock.is_file():
            lock.unlink()  # It names the old places; Unity resolves the same manifest again.
    return added, embedded


def _mono(copy):
    """The viewport is applied to managed assemblies, which an IL2CPP Player does not contain."""
    path = copy / "ProjectSettings/ProjectSettings.asset"
    text = read(path).decode("utf-8")
    changed = re.sub(r"(^  scriptingBackend:\n(?:    \w+: \d+\n)*?    Standalone: )1$", r"\g<1>0", text, count=1, flags=re.M)
    if changed == text:
        return False
    path.write_text(changed, encoding="utf-8", newline="\n")
    return True


def _run_editor(editor, project, log, budget, method=None):
    """Open the project once, run an optional static method of the project, and quit."""
    from .native_environment import editor_environment
    environment = editor_environment("GREA_DEVELOPMENT_NATIVE_JOB", log)
    environment.pop("GREA_DEVELOPMENT_NATIVE_JOB_BASE64")
    require_project(project)
    arguments = [str(editor), "-batchmode", "-nographics", "-quit", "-buildTarget", "OSXUniversal",
                 "-projectPath", str(project), "-logFile", str(log), *(["-executeMethod", method] if method else [])]
    process = subprocess.Popen(arguments, cwd=project, env=environment, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return _bounded(process, budget)


def _bounded(process, seconds):
    """The exit code, or None when the time was over. The process has ended in every case."""
    try:
        return process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def copy_project(project, output, editor, timeout=OPEN_SECONDS):
    if type(timeout) is not int or not 60 <= timeout <= OPEN_SECONDS:
        fail("UNITY_TIMEOUT", timeout, f"Expected 60..{OPEN_SECONDS} seconds")
    source = safe(project)
    context = inspect(source)
    if context["engine"] != "unity":
        fail("PROJECT_UNKNOWN", source, "Expected a Unity project")
    require_project(source)
    editor = unity.editor_path(editor)
    before = project_state(source)
    output = new_output(output, [source])
    copy = output / PROJECT
    copy.mkdir()
    left_out = []
    for entry in sorted(source.iterdir()):
        if entry.name in PARTS:
            _clone(entry, copy / entry.name)
        elif entry.name.startswith(".") or entry.name.casefold() in GENERATED or entry.suffix in (".csproj", ".sln", ".slnx"):
            left_out += [] if entry.name.startswith(".") or entry.name == "Library" else [entry.name]
        else:
            _clone(entry, copy / entry.name)
    if project_state(source) != before:
        fail("PLAYER_COPY_DRIFT", source, "The project changed while it was copied; close its editors and try again")
    content = sha(encoded(unity.source_files(copy)))
    # The import cache saves the long first import. It is not consistent while an Editor has the project open.
    cache = (source / "Library").is_dir() and not _editor_open(source)
    if cache:
        (copy / "Library").mkdir()
        for entry in sorted((source / "Library").iterdir()):
            if entry.name not in UNCOPIED_CACHE:
                _clone(entry, copy / "Library" / entry.name)
    added, embedded = _packages(source, copy)
    changed = dict(addedModules=added, embeddedPackages=embedded, monoInsteadOfIl2cpp=_mono(copy), stepRunner=qa_steps.install(copy))
    runtime = copy / viewport.FOLDER
    for path in sorted(runtime.glob("*.cs")) + sorted(runtime.glob("*.asmdef")):
        path.unlink()  # The copy always uses the runtime of this GREA version.
    viewport.stage(copy, output / "viewport-stage")
    shutil.copytree(output / "viewport-stage" / viewport.FOLDER, runtime, dirs_exist_ok=True)
    prepared = project_state(copy)
    log = output / "open.log"
    started = time.monotonic()
    code = _run_editor(editor, copy, log, timeout)
    if code is None:
        fail("UNITY_TIMEOUT", log, f"Unity did not finish the first open within {timeout} seconds")
    if code:
        fail("PLAYER_COPY_OPEN_FAILED", log, f"Unity could not open the copy (exit code {code}); read the log")
    completed = _differences(prepared, project_state(copy))
    receipt = dict(status="ok", contract=COPY, source=str(source), sourceSha256=content, project=str(copy),
                   importCacheCopied=cache, changes=changed, openSeconds=round(time.monotonic() - started, 1),
                   completedByUnity=dict(count=len(completed), files=completed[:50]),
                   notCopied=left_out, limits=["Hidden entries and the folders in notCopied are missing from the copy; build code that "
                                               "reads them, or anything outside the project, does not find it."])
    write_json(output / "player-copy.json", receipt)
    return dict(receipt, report=str(output / "player-copy.json"))


def _differences(before, after):
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))


# -- build -------------------------------------------------------------------------------------------------------


def build(copy, output, editor, scene, product=None, timeout=BUILD_SECONDS, prepare=(), defines=()):
    """Build the copy. A build may complete project settings; then the settled copy is built again.

    ``prepare`` names static methods of the project's own Editor code, for example one that packs its content.
    ``defines`` adds scripting symbols to this build, for example the one that compiles the project's test assembly.
    """
    if type(timeout) is not int or not 60 <= timeout <= BUILD_SECONDS:
        fail("UNITY_TIMEOUT", timeout, f"Expected 60..{BUILD_SECONDS} seconds")
    for method in prepare:
        if not METHOD.fullmatch(method):
            fail("PLAYER_PREPARE_METHOD", method, "Expected Namespace.Class.Method of a static Editor method")
    root = safe(copy)
    receipt = load(read(inside(root, "player-copy.json"))) if (root / "player-copy.json").is_file() else {}
    project = root / PROJECT
    if receipt.get("contract") != COPY or not project.is_dir():
        fail("PLAYER_BUILD_COPY", root, "Expected the output directory of grea build player-copy; a project itself is never built")
    output = new_output(output, [root])
    _left_helper(project)
    spec = output / "build-spec.json"
    write_json(spec, dict(schemaVersion=1, operation="build.macos", scenes=list(scene),
                          productName=product or product_name(project), allowBuildErrors=True, defines=list(defines)))
    before = project_state(project)
    for number, method in enumerate(prepare, 1):
        log = output / f"prepare-{number}.log"
        code = _run_editor(editor, project, log, OPEN_SECONDS, method)
        if code is None:
            fail("UNITY_TIMEOUT", log, f"{method} did not finish within {OPEN_SECONDS} seconds")
        if code:
            fail("PLAYER_PREPARE_FAILED", log, f"{method} failed (exit code {code}); read the log")
    prepared = _differences(before, project_state(project))
    settled = []
    for attempt in range(1, BUILD_ATTEMPTS + 1):
        stage = output / f"build-{attempt}"
        planned = unity.plan(project, spec, output / f"plan-{attempt}")
        try:
            applied = unity.apply(planned["report"], stage, editor, planned["planSha256"], timeout, maximum=BUILD_SECONDS)
            break
        except DevelopmentError as error:
            if error.code != "BUILD_SOURCE_DRIFT" or attempt == BUILD_ATTEMPTS:
                raise
            settled += [row["path"] for row in load(read(stage / "journal.json", max_bytes=MANIFEST_BYTES), max_nodes=8_000_000)["changes"]]
            shutil.rmtree(stage / "player", ignore_errors=True)
    manifest = stage / "artifact-manifest.json"
    errors = dict(count=applied["nativeReadback"]["buildErrors"], messages=applied["nativeReadback"].get("buildErrorMessages") or [])
    result = dict(status="partial" if errors["count"] else "ok", buildErrors=errors, manifest=str(manifest), manifestSha256=digest_file(manifest, max_bytes=MANIFEST_BYTES),
                  app=str(next((stage / "player").glob("*.app"))), scenes=list(scene), defines=list(defines), attempts=attempt,
                  prepared=dict(methods=list(prepare), count=len(prepared), files=prepared[:50]),
                  completedByUnity=sorted(set(settled)), sourceSha256=receipt["sourceSha256"])
    write_json(output / "player-build.json", result)
    return dict(result, report=str(output / "player-build.json"))


def _left_helper(project):
    """Remove the temporary Editor script and lock that a killed build left in this copy."""
    if inside(project, unity.HELPER_ROOT).exists():
        unity._remove_native_helper(project, inside(project, unity.HELPER), digest_file(inside(project, unity.HELPER)))
    inside(project, ".grea-development/operation.lock").unlink(missing_ok=True)


# -- package -----------------------------------------------------------------------------------------------------


def _artifact(manifest, expected):
    """The app named by a build manifest, after every listed file was compared."""
    from .payload import verify_manifest
    path = safe(manifest)
    if digest_file(path, max_bytes=MANIFEST_BYTES) != expected:
        fail("PLAYER_MANIFEST_DRIFT", path, "Expected the manifest with the SHA-256 given by --expected-manifest")
    verify_manifest(path.parent, path, scope="player", allow_links=True, artifact=True)
    apps = list((path.parent / "player").glob("*.app"))
    if len(apps) != 1:
        fail("PLAYER_APP", path.parent, "Expected one app in the build output")
    return path, apps[0], load(read(path, max_bytes=MANIFEST_BYTES), max_nodes=8_000_000)


def package(manifest, expected, output, size="%dx%d" % viewport.DEFAULT):
    """A copy of a built Player that runs without a window or Dock icon and lays out at the requested size."""
    viewport.size(size)
    path, app, document = _artifact(manifest, expected)
    output = new_output(output, [path.parent])
    staging = output / "staging" / app.name
    _clone(app, staging)
    information = staging / "Contents/Info.plist"
    values = plistlib.loads(read(information))
    values["LSBackgroundOnly"] = True
    information.write_bytes(plistlib.dumps(values))
    if viewport.candidates(staging / "Contents/Resources/Data/Managed"):
        retargeted = viewport.player(staging, output / "player", size)
        (output / "player/viewport.json").replace(output / "viewport.json")
    else:  # A project without game code: nothing reads the screen size.
        _clone(staging, output / "player" / app.name)
        retargeted = dict(viewport=list(viewport.size(size)), retargetedCalls=0)
        signed = subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(output / "player" / app.name)],
                                capture_output=True, text=True, errors="replace", timeout=120)
        if signed.returncode:
            fail("VIEWPORT_SIGN", app, signed.stderr[-2000:])
    shutil.rmtree(output / "staging")
    files = []
    for item in sorted((output / "player").rglob("*")):
        relative = item.relative_to(output).as_posix()
        if item.is_symlink():
            files.append(dict(path=relative, symlink=os.readlink(item)))
        elif item.is_file():
            files.append(dict(path=relative, sha256=digest_file(item, max_bytes=BUILD_FILE_BYTES), bytes=item.stat().st_size))
    target = output / "artifact-manifest.json"
    write_json(target, dict(schemaVersion=1, artifactPolicy=document.get("artifactPolicy"), contract=PACKAGE,
                            sourceSha256=document["sourceSha256"], builtFromManifestSha256=expected,
                            buildErrors=document.get("buildErrors", 0), development=document.get("development", False), backgroundOnly=True, files=files))
    result = dict(status="ok", contract=PACKAGE, player=str(output / "player" / app.name), manifest=str(target),
                  manifestSha256=digest_file(target, max_bytes=MANIFEST_BYTES), viewport=retargeted["viewport"],
                  retargetedCalls=retargeted["retargetedCalls"], bytes=sum(row.get("bytes", 0) for row in files),
                  limits=["For tests only: a background Mono Player with an emulated screen, signed for this computer."])
    write_json(output / "player-package.json", result)
    return dict(result, report=str(output / "player-package.json"))


# -- smoke -------------------------------------------------------------------------------------------------------


def picture(path):
    """Size of a screenshot and whether it shows more than one plain colour."""
    from PIL import Image
    with Image.open(path) as image:
        image = image.convert("RGB")
        extremes = image.getextrema()
        return list(image.size), all(high - low <= 8 for low, high in extremes)


def smoke(manifest, expected, output, size="%dx%d" % viewport.DEFAULT, duration=30):
    """Start a background Player with its own empty user folder, and report exceptions and its last picture."""
    from .qa_progression_process import DEFAULT_ARGS, background_executable
    if type(duration) is not int or not 5 <= duration <= 600:
        fail("PLAYER_DURATION", duration, "Expected 5..600 seconds")
    width, height = viewport.size(size)
    path, app, _ = _artifact(manifest, expected)
    executable = background_executable(app)
    output = new_output(output, [path.parent])
    for name in ("home", "trace"):
        (output / name).mkdir()
    log = output / "player.log"
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GREA_")}
    environment.update({viewport.VARIABLE: f"{width}x{height}", "GREA_AUDIO_TRACE": str(output / "trace"),
                        "GREA_AUDIO_TRACE_FRAMES": "1", "GREA_STEPS_OUTLINE": str(output / "outline.json"),
                        "CFFIXED_USER_HOME": str(output / "home")})
    command = [str(executable), *DEFAULT_ARGS, "-logFile", str(log)]
    started = time.monotonic()
    with (output / "console.log").open("wb") as console:
        process = subprocess.Popen(command, cwd=output, env=environment, stdin=subprocess.DEVNULL, stdout=console,
                                   stderr=subprocess.STDOUT)
        code = _bounded(process, duration)
    seconds = round(time.monotonic() - started, 1)
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    exceptions, missing = EXCEPTION.findall(text), MISSING_SCRIPT.findall(text)
    source_errors = SOURCE_ERROR.findall(text)
    frames = sorted(output.glob("trace/run-*/frames/*.jpg"))
    screen = None
    for frame in reversed(frames):  # The last one may have been cut off when the Player was ended.
        try:
            dimensions, plain = picture(frame)
        except (OSError, SyntaxError):
            continue
        shutil.copyfile(frame, output / "screen.jpg")
        screen = dict(path=str(output / "screen.jpg"), size=dimensions, plainColor=plain)
        break
    findings = []
    if code is not None:
        findings.append(dict(code="PLAYER_EXITED", message=f"The Player ended by itself after {seconds} seconds with code {code}."))
    if screen is None:
        findings.append(dict(code="PLAYER_NO_PICTURE", message="The Player did not draw a picture that could be saved."))
    elif screen["size"] != [width, height]:
        findings.append(dict(code="PLAYER_VIEWPORT", message=f"The picture has {screen['size']} instead of {[width, height]} pixels."))
    if exceptions:
        findings.append(dict(code="PLAYER_EXCEPTIONS", message=exceptions[0][:500], count=len(exceptions)))
    if source_errors:
        findings.append(dict(code="PLAYER_SOURCE_ERRORS", message=source_errors[0][:500], count=len(source_errors)))
    result = dict(status="partial" if findings else "ok", contract=SMOKE, player=str(app), seconds=seconds, exitCode=code,
                  stoppedByBudget=code is None, findings=findings, exceptions=len(exceptions),
                  sourceErrorSamples=[line[:500] for line in dict.fromkeys(source_errors)][:10],
                  exceptionSamples=[line[:500] for line in dict.fromkeys(exceptions)][:10],
                  missingScripts=len(missing), pictures=len(frames), screen=screen, log=str(log), home=str(output / "home"),
                  outline=str(output / "outline.json") if (output / "outline.json").is_file() else None,
                  limits=["Startup only. No input was sent, and neither gameplay nor the picture was judged."])
    write_json(output / "player-smoke.json", result)
    return dict(result, report=str(output / "player-smoke.json"))
