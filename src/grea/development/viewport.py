"""Emulated screen size for background macOS QA Players.

A batch-mode Player reports a fixed 640x480 Screen whatever size is requested, so portrait projects are laid out
landscape and controls can be covered. `stage` adds the `GreaViewport` runtime assembly to a Unity project; with
GREA_VIEWPORT=WIDTHxHEIGHT it renders every camera into one off-screen texture of that size and draws overlay canvases
with a viewport camera. `player` copies a built Mono Player and retargets the game assemblies' reads of
UnityEngine.Screen.width/height/safeArea to the same emulated values. Product sources are not changed.
"""
import json
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from grea.kernel.errors import fail
from grea.kernel.io import inside, new_output, read, safe, sha, write_json

CONTRACT = "grea-development-viewport/v1"
TARGETS = Path(__file__).with_name("targets")
RUNTIME = "GreaDevelopmentViewport.cs"
# Optional QA evidence that ships in the same runtime assembly (enabled by its own environment variable).
COMPANIONS = ("GreaDevelopmentAudioTrace.cs",)
# Built-in Unity modules the runtime can use. A project may leave them out, so the code that needs one compiles only
# where the package is resolved.
MODULES = {"com.unity.modules.audio": "GREA_HAS_AUDIO", "com.unity.modules.screencapture": "GREA_HAS_SCREENCAPTURE",
           "com.unity.modules.imageconversion": "GREA_HAS_IMAGECONVERSION"}
FOLDER = "Assets/GreaViewport"
ASSEMBLY = "GreaViewport"
SHIM_TYPE = "GreaDevelopment.Tools.GreaViewportScreen"
VARIABLE = "GREA_VIEWPORT"
GETTERS = ("width", "height", "safeArea")
DEFAULT = (750, 1334)
# Engine, platform and third-party framework assemblies keep the real Screen: uGUI raycasting and canvas scaling read
# the canvas pixel rect, which the runtime already sets to the viewport.
EXCLUDED = re.compile(r"^(UnityEngine|Unity\.|System|mscorlib|Mono\.|netstandard|Microsoft\.|Newtonsoft\.)")


def asmdef():
    return (json.dumps({"name": ASSEMBLY, "references": [], "autoReferenced": True,
                        "noEngineReferences": False,
                        "versionDefines": [{"name": name, "expression": "1.0.0", "define": define}
                                           for name, define in MODULES.items()]}, indent=2) + "\n").encode()


def size(value):
    match = re.fullmatch(r"(\d{2,4})x(\d{2,4})", str(value or "").strip().lower())
    if not match or not all(16 <= int(part) <= 8192 for part in match.groups()):
        fail("VIEWPORT_SIZE", value, "Expected WIDTHxHEIGHT between 16 and 8192, e.g. 750x1334")
    return int(match[1]), int(match[2])


def stage(project, output):
    """Stage the runtime assembly as a reviewable overlay with an apply receipt (new files only)."""
    root = safe(project)
    if not (root / "ProjectSettings/ProjectVersion.txt").is_file() or not (root / "Assets").is_dir():
        fail("VIEWPORT_PROJECT", root, "Expected a Unity project")
    sources = {
        f"{FOLDER}/{RUNTIME}": read(TARGETS / RUNTIME),
        f"{FOLDER}/{ASSEMBLY}.asmdef": asmdef(),
        **{f"{FOLDER}/{name}": read(TARGETS / name) for name in COMPANIONS},
    }
    records = []
    for relative, raw in sorted(sources.items()):
        existing = inside(root, relative)
        old = sha(read(existing)) if existing.is_file() else None
        if old is not None and old != sha(raw):
            fail("VIEWPORT_STAGING_COLLISION", relative, "A different file already exists; review and remove it first")
        records.append(dict(path=relative, sha256=sha(raw), oldSha256=old))
    output = new_output(output, [root])
    for relative, raw in sources.items():
        path = output / PurePosixPath(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    receipt = dict(status="ok", contract=CONTRACT, project=str(root), files=records,
                   environment={VARIABLE: "%dx%d" % DEFAULT})
    write_json(output / "apply.json", receipt)
    return dict(receipt, report=str(output / "apply.json"))


def _bundle(app):
    app = safe(app)
    try:
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException):
        fail("VIEWPORT_PLAYER", app, "Expected a macOS Player bundle")
    managed = app / "Contents/Resources/Data/Managed"
    if info.get("LSBackgroundOnly") is not True:
        fail("VIEWPORT_PLAYER_FOREGROUND", app, "The Player must be packaged as LSBackgroundOnly")
    if not managed.is_dir() or not (managed / (ASSEMBLY + ".dll")).is_file():
        fail("VIEWPORT_RUNTIME_MISSING", app, f"Build the Player with the staged {ASSEMBLY} assembly first")
    return app, managed


def candidates(managed):
    """Game assemblies whose Screen reads are retargeted, by immediate DLL name."""
    return sorted(p.name for p in managed.iterdir()
                  if p.is_file() and p.suffix.lower() == ".dll" and p.stem != ASSEMBLY and not EXCLUDED.match(p.name))


def player(app, output, viewport="%dx%d" % DEFAULT, runner=None):
    """Copy a background Player into a new directory and retarget its game assemblies' Screen reads."""
    width, height = size(viewport)
    app, managed = _bundle(app)
    names = candidates(managed)
    if not names:
        fail("VIEWPORT_NO_ASSEMBLIES", managed, "No game assemblies to retarget")
    output = new_output(output, [app])
    copy = output / app.name
    subprocess.run(["/bin/cp", "-c", "-R", str(app), str(copy)], check=True, timeout=600)
    copied = copy / "Contents/Resources/Data/Managed"
    spec = dict(schemaVersion=1, shimAssembly=ASSEMBLY, shimType=SHIM_TYPE,
                targets=[dict(type="UnityEngine.Screen", getters=list(GETTERS))], assemblies=names)
    with tempfile.TemporaryDirectory(prefix="grea-viewport-") as scratch:
        scratch = Path(scratch)
        (scratch / "spec.json").write_text(json.dumps(spec), encoding="utf-8", newline="\n")
        patched = scratch / "patched"
        if runner is None:
            from grea.host.provider_tools import argv
            runner = argv("assembly-retarget")
        completed = subprocess.run([*runner, str(scratch / "spec.json"), str(copied), str(patched)],
                                   capture_output=True, text=True, timeout=600)
        try:
            report = json.loads(completed.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            fail("VIEWPORT_RETARGET_FAILED", copied, (completed.stderr or completed.stdout)[-2000:])
        if completed.returncode or report.get("error"):
            fail("VIEWPORT_RETARGET_FAILED", copied, report.get("error") or completed.stderr[-2000:])
        for row in report["assemblies"]:
            if row.get("patchedSha256"):
                shutil.copyfile(patched / row["path"], copied / row["path"])
    signed = subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(copy)],
                            capture_output=True, text=True, timeout=120)
    if signed.returncode:
        fail("VIEWPORT_SIGN", copy, signed.stderr[-2000:])
    retargeted = {row["path"]: row["retargeted"] for row in report["assemblies"] if row["retargeted"]}
    receipt = dict(status="ok", contract=CONTRACT, source=str(app), player=str(copy),
                   viewport=[width, height], environment={VARIABLE: f"{width}x{height}"},
                   assemblies=report["assemblies"], retargetedAssemblies=len(retargeted),
                   retargetedCalls=sum(sum(counts.values()) for counts in retargeted.values()),
                   limits=["Only the listed game assemblies read the emulated Screen; engine and framework "
                           "assemblies keep the host 640x480 values.",
                           "Screen.currentResolution, dpi and orientation are not emulated.",
                           f"The Player behaves normally unless {VARIABLE} is set in its environment."])
    write_json(output / "viewport.json", receipt)
    return dict(receipt, report=str(output / "viewport.json"))
