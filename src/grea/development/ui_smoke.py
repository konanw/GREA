"""Validate project bindings and stage an auditable Unity source overlay."""

from copy import deepcopy
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator

from grea.contracts.ui_smoke import CONTRACT, FILENAME, documents
from grea.kernel.errors import fail
from grea.kernel.io import encoded, inside, load, new_output, read, safe, sha, write_json

TARGETS = Path(__file__).with_name("targets")
DRIVER = "GreaUiSmoke.cs"
CAPTURE = "GreaDevelopmentPlayInput.cs"
SCRIPTS = "Assets/GreaUiSmoke"
CONFIG = "Assets/GreaUiSmoke/Resources/GreaUiSmokeConfig.json"


def configuration(path):
    doc = load(read(path, 2 * 1024**2))
    error = next(Draft202012Validator(documents()[FILENAME]).iter_errors(doc), None)
    if error:
        fail("UI_SMOKE_CONFIG", f"{path}{error.json_path}", error.message)
    seen = set()
    for context in doc.get("contexts", []):
        window = context["window"]
        if window in seen or window in doc.get("exclude", []):
            fail("UI_SMOKE_CONTEXT", window, "Duplicate or excluded window context")
        seen.add(window)
        if not any(context.get(key) for key in ("before", "entry", "onCreated")):
            fail("UI_SMOKE_CONTEXT", window, "Declare before, entry or onCreated")
        if "entry" in context and "onCreated" in context:
            fail("UI_SMOKE_CONTEXT", window, "Entry owns its creation callback")
        for call in context.get("onCreated", []):
            if "type" in call:
                fail("UI_SMOKE_CONTEXT", window, "onCreated always targets the created window")
    return doc

def runtime_config(doc):
    """Encode optional arrays and nullable argument values for Unity JsonUtility."""
    runtime = deepcopy(doc)
    for field, default in dict(startDelay=0, readySeconds=180, openSeconds=6, settleSeconds=2, cleanupSeconds=0.5).items():
        runtime.setdefault(field, default)
    for context in runtime.get("contexts", []):
        for key in ("before", "onCreated", "entry"):
            calls = [context[key]] if key == "entry" and key in context else context.get(key, [])
            for call in calls:
                for arg in call.get("args", []):
                    if arg["value"] is None:
                        arg.update(value="", isNull=True)
    return encoded(runtime)


def _asset(relative, extension):
    path = PurePosixPath(relative)
    if (path.as_posix() != relative or path.parts[:1] != ("Assets",) or ".." in path.parts
            or path.suffix != extension or "\\" in relative):
        fail("UI_SMOKE_ASSET_PATH", relative, f"Expected a relative Assets path ending in {extension}")
    return path


def stage(project, config, output, replace_driver=None, overlay=None):
    root, config = safe(project), safe(config)
    if not (root / "ProjectSettings/ProjectVersion.txt").is_file() or not (root / "Assets").is_dir():
        fail("UI_SMOKE_PROJECT", root, "Expected a Unity project")
    doc = configuration(config)
    driver = _asset(replace_driver, ".cs") if replace_driver else PurePosixPath(SCRIPTS, DRIVER)
    sources = {
        driver.as_posix(): read(TARGETS / DRIVER),
        driver.with_name(CAPTURE).as_posix(): read(TARGETS / CAPTURE),
        CONFIG: runtime_config(doc),
    }
    required_replacements = {replace_driver} if replace_driver else set()
    inputs = [root, config]
    if overlay:
        overlay = safe(overlay)
        if not overlay.is_dir():
            fail("UI_SMOKE_OVERLAY", overlay, "Expected an overlay directory")
        inputs.append(overlay)
        for file in sorted(overlay.rglob("*")):
            safe(file)
            if file.is_dir():
                continue
            relative = file.relative_to(overlay).as_posix()
            _asset(relative, ".cs")
            if relative in sources:
                fail("UI_SMOKE_OVERLAY", relative, "Overlay collides with a managed asset")
            sources[relative] = read(file)
            if inside(root, relative).is_file():
                required_replacements.add(relative)

    records = []
    for relative, raw in sorted(sources.items()):
        original = inside(root, relative)
        old = sha(read(original)) if original.is_file() else None
        if (relative in required_replacements) != (old is not None):
            fail("UI_SMOKE_STAGING_COLLISION", relative,
                 "Expected an existing replacement target" if relative in required_replacements
                 else "New asset already exists")
        records.append(dict(path=relative, sha256=sha(raw), replaces=relative if old else None, oldSha256=old))
    output = new_output(output, inputs)
    for relative, raw in sources.items():
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    receipt = dict(status="ok", contract=CONTRACT, project=str(root), files=records)
    write_json(output / "apply.json", receipt)
    return dict(receipt, report=str(output / "apply.json"))
