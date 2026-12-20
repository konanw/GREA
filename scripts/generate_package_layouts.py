#!/usr/bin/env python3
"""Generate the field layouts of public Unity packages that a Player without type information can be matched against.

A Player records a hash of the serialized fields of every script class. The table maps class and hash to the fields, so
uGUI and TextMesh Pro components stay readable when the build's own metadata is not. Both sources are self-made projects:
the current packages of the installed Editor, and hand-written field declarations of older package versions.

Needs the target Unity Editor; the result is committed, so a normal checkout never runs this.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from grea.features.workflow.editors import find_editor  # noqa: E402
from grea.kernel.unity_version import UGUI_VERSION, UNITY_EDITOR  # noqa: E402
from grea.recovery.sources.unity_worker import schema_node  # noqa: E402
from grea.recovery.unity.unity_source_formats import load  # noqa: E402
from grea.recovery.unity.unity_stripped_layouts import properties_hash  # noqa: E402

SOURCES = ROOT / "scripts/recovery/package_layouts"
OUTPUT = ROOT / "src/grea/recovery/unity/package-layouts.json"
OLDER = {"LayoutElement", "StandaloneInputModule", "TextMeshProUGUI", "TMP_Settings", "TMP_FontAsset"}
HEADER = ("m_ObjectHideFlags", "m_GameObject", "m_Enabled", "m_Script", "m_Name")


def project(folder, dependencies):
    for name in ("Assets/Editor", "Packages", "ProjectSettings"):
        (folder / name).mkdir(parents=True)
    # Without its version Unity takes the project for an old one and adds packages of its own choice.
    (folder / "ProjectSettings/ProjectVersion.txt").write_text(f"m_EditorVersion: {UNITY_EDITOR}\n", newline="\n")
    (folder / "Packages/manifest.json").write_text(json.dumps(dict(dependencies=dependencies)), newline="\n")
    shutil.copy2(SOURCES / "LayoutBundle.cs", folder / "Assets/Editor")


def older(folder):
    """A package that stands in for uGUI and holds only the older declarations, under the original assembly names."""
    project(folder, {"com.unity.modules.assetbundle": "1.0.0"})
    package = folder / "Packages/com.unity.ugui"
    for name, source, references in (("UnityEngine.UI", "OlderUi", []), ("Unity.TextMeshPro", "OlderTextMeshPro", ["UnityEngine.UI"])):
        (package / source).mkdir(parents=True)
        (package / source / (name + ".asmdef")).write_text(json.dumps(dict(name=name, references=references)), newline="\n")
        split(SOURCES / (source + ".cs"), package / source)
    (package / "package.json").write_text(json.dumps(dict(name="com.unity.ugui", version=UGUI_VERSION, displayName="Older declarations")), newline="\n")


def split(source, folder):
    """Unity binds an object to its script only when the file has the name of the class."""
    text = source.read_text(encoding="utf-8")
    (folder / source.name).write_text(text, encoding="utf-8", newline="\n")
    for name in sorted(OLDER):
        if f"class {name} " in text:
            text = text.replace(f"public class {name} ", f"public partial class {name} ")
            namespace = text[:text.index(f"partial class {name} ")].rsplit("namespace ", 1)[1].split()[0]
            (folder / (name + ".cs")).write_text(f"namespace {namespace} {{ public partial class {name} {{ }} }}\n", newline="\n")
    (folder / source.name).write_text(text, encoding="utf-8", newline="\n")


def build(editor, folder):
    log = folder / "unity.log"
    done = subprocess.run([editor, "-batchmode", "-nographics", "-quit", "-projectPath", str(folder), "-executeMethod", "LayoutBundle.Run",
                           "-logFile", str(log)], timeout=900)
    if done.returncode:
        errors = [line for line in log.read_text(errors="replace").splitlines() if "error CS" in line or "Exception" in line]
        raise SystemExit("Unity could not build the layouts:\n" + "\n".join(errors[:10]))
    return layouts((folder / "Out/layouts").read_bytes())


def layouts(raw):
    found = {}
    for asset in load(raw).assets:
        for obj in asset.objects.values():
            if obj.type.name != "MonoBehaviour":
                continue
            pointer = obj.parse_monobehaviour_head().m_Script
            if pointer.m_FileID or not pointer.m_PathID:
                continue
            script = pointer.deref().read_typetree()
            fields = [child for child in schema_node(obj.serialized_type.node)["children"] if child["name"] not in HEADER]
            key = script["m_AssemblyName"].removesuffix(".dll"), script["m_Namespace"], script["m_ClassName"], properties_hash(script)
            found[key] = [clean(child) for child in fields]
    return found


def clean(node):
    return dict(name=node["name"], type=node["type"], metaFlag=node.get("metaFlag") or 0, version=node.get("version") or 1,
                children=[clean(child) for child in node["children"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--editor", help=f"Unity {UNITY_EDITOR} executable; the installed one by default")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    editor = args.editor or find_editor()
    if not editor:
        raise SystemExit(f"Unity {UNITY_EDITOR} is not installed")
    with tempfile.TemporaryDirectory(prefix="grea-layouts-") as scratch:
        project(Path(scratch) / "current", {"com.unity.ugui": UGUI_VERSION, "com.unity.modules.assetbundle": "1.0.0"})
        older(Path(scratch) / "older")
        rows = {key: fields for key, fields in build(editor, Path(scratch) / "older").items() if key[2] in OLDER}
        rows.update(build(editor, Path(scratch) / "current"))
    table = dict(schemaVersion=1, source="Self-made projects; see scripts/generate_package_layouts.py",
                 layouts=[dict(assembly=k[0], namespace=k[1], name=k[2], hash=k[3], fields=v) for k, v in sorted(rows.items()) if v])
    lines = ",\n".join(json.dumps(row, separators=(",", ":")) for row in table.pop("layouts"))
    head = json.dumps(table, indent=1)[:-2]
    args.output.write_text(head + ',\n "layouts": [\n' + lines + "\n]}\n", encoding="utf-8", newline="\n")
    print(f"{args.output}: {lines.count(chr(10)) + 1} layouts")


if __name__ == "__main__":
    main()
