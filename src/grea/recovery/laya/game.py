"""One Unity project from everything a LayaAir 2.x game holds: FairyGUI interfaces, 3D trees and the files beside them."""

import json
from collections import Counter

from grea.kernel.errors import fail
from grea.kernel.io import load, read, write_json
from grea.kernel.unity_version import PROJECT_VERSION_TEXT, UGUI_VERSION

from ..fairygui import find
from ..fairygui import project as interface
from ..layout.standard import ROOTS
from . import loose, project as world
from .files import Source

CONVERSION = ROOTS["unity"]["conversion"]
PLANS = {"interface": f"{CONVERSION}/interface-plan.json", "world": f"{CONVERSION}/world-plan.json"}
MAX_PLAN = 1024 ** 3


def _summary(gaps, notes):
    return [dict(code=code, count=count, note=notes.get(code, ""), examples=[row for row in gaps if row["code"] == code][:5]) for code, count in Counter(row["code"] for row in gaps).most_common()]


def convert(root, out, mapping=None, fonts=None):
    """Write the project; the native assets are built by ``build``. A part that the source does not hold is left out."""
    source, parts, used = Source(root), {}, set()
    packages = find.Source(root)
    if packages.packages:
        parts["interface"] = interface.write(packages, out, fonts=fonts)
        for found in packages.packages.values():
            used.update(packages.files.relative(path) for path in (found.path, *found.files.values()) if path)
    used.update(row["ignored"] for row in packages.duplicates)
    trees, others = source.trees()
    if trees:
        parts["world"] = world.write(source, out, None, mapping)
        used.update(row["source"] for row in load(read(out / "Analysis/Mappings/world-map.json", max_bytes=MAX_PLAN), max_nodes=64_000_000)["files"])
    used.update(name for name, _ in others)
    rest = loose.Loose(source, out, used).run()
    parts["loose"] = dict(counts=dict(rest.counts), gaps=_summary(rest.gaps, loose.NOTES))
    if not trees and others:
        parts["loose"]["gaps"] += [dict(code=f"{kind}-tree", count=count, note=world.NOTES["newer-format" if kind == "newer" else "damaged-file"], examples=[])
                                   for kind, count in Counter(kind for _, kind in others).items()]
    if "interface" not in parts and "world" not in parts and not any(rest.counts.values()):
        fail("LAYA_NOT_FOUND", str(root), "The source holds no content of LayaAir 2.x to convert", "blocked")
    write_json(out / "Analysis/Mappings/loose-map.json", dict(files=rest.rows))
    write_json(out / "Analysis/loose-gaps.json", dict(schemaVersion=1, gaps=rest.gaps))
    _settings(out)
    return parts


def _settings(out):
    """What a project needs that neither of the two converters wrote."""
    version, manifest = out / "ProjectSettings/ProjectVersion.txt", out / "Packages/manifest.json"
    if not version.is_file():
        version.parent.mkdir(parents=True, exist_ok=True)
        version.write_text(PROJECT_VERSION_TEXT, encoding="utf-8", newline="\n")
    known = json.loads(manifest.read_text(encoding="utf-8"))["dependencies"] if manifest.is_file() else {}
    write_json(manifest, dict(dependencies={"com.unity.2d.sprite": "1.0.0", "com.unity.ugui": UGUI_VERSION, "com.unity.modules.audio": "1.0.0", "com.unity.modules.imageconversion": "1.0.0", **known}))


def build(project, editor, seconds=3600):
    """Let the Editor build the native assets of each part and open them again. {part: {import, verification}}"""
    results = {}
    if (project / PLANS["interface"]).is_file():
        results["interface"] = interface.build(project, editor, seconds)
    if (project / PLANS["world"]).is_file():
        results["world"] = world.build(project, editor, seconds)
    if not results:
        code, log = interface._run(editor, project, None, seconds)
        if code:
            fail("UNITY_IMPORT_FAILED", str(log), f"The Editor ended with code {code}; see the log")
    return results
