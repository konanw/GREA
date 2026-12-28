"""Link business component references that the static-field pass left empty in a saved Unity project.

A business field that names a source component bound at runtime (a Spine skeleton, an Animation, a label renderer,
...) is assigned before the importer attaches that native component, so older exports saved it as null. The editor
step `LinkRuntimeComponentReferencesInProject` reopens every source prefab of the plan, finds the native component
the node's RecoveredSourceNode records for the referenced source id, and fills only empty fields whose type accepts
it. Fresh exports run the same pass during import.

The `layout-scale` pass turns on scale-aware sizing (IncludeScale) for linear layouts whose source set
affectedByScale: plans made before the serialized `_N$affectedByScale` alias was read left it off.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.unity_version import require_project

REQUEST_SCHEMA = "grea-recovery-runtime-component-references-request/1"
RECEIPT_SCHEMA = "grea-recovery-runtime-component-references/1"
EDITOR_DIR = "Assets/Game/Editor/Conversion"
SCRIPT = "UnityRuntimeComponentReferences.cs"
IMPORTER = "GreaRecoveryImporter.cs"
NAMESPACE = re.compile(r"^\s*namespace\s+([A-Za-z_][\w.]*)\s*\{?\s*$", re.M)


def editor_namespace(project: Path) -> str | None:
    """The namespace the project's importer partial class lives in (projects may have wrapped it after export)."""
    importer = project / EDITOR_DIR / IMPORTER
    if not importer.is_file():
        fail("RUNTIME_REFERENCES_IMPORTER_MISSING", str(importer), "The project has no GREA importer editor scripts")
    head = importer.read_text(encoding="utf-8", errors="replace")[:4000]
    before_class = head.split("partial class GreaRecoveryImporter", 1)[0]
    match = NAMESPACE.search(before_class)
    return match.group(1) if match else None


def _editor(editor):
    if not Path(editor).is_file():  # Before anything in the candidate is written
        fail("UNITY_EDITOR_MISSING", str(editor), "Name the executable of the supported Unity Editor")


def install(project: Path) -> tuple[Path, str]:
    """Write the editor step next to the importer, in the importer's namespace. Returns (path, executeMethod)."""
    from importlib.resources import files

    source = files("grea.recovery.targets").joinpath(SCRIPT).read_text(encoding="utf-8")
    namespace = editor_namespace(project)
    text = source if namespace is None else "namespace " + namespace + "\n{\n" + source + "}\n"
    dest = project / EDITOR_DIR / SCRIPT
    dest.write_text(text, encoding="utf-8", newline="\n")
    meta = Path(str(dest) + ".meta")
    if not meta.exists():
        meta.write_text("fileFormatVersion: 2\nguid: " + uuid.uuid4().hex + "\n", encoding="utf-8", newline="\n")
    method = ((namespace + ".") if namespace else "") + "GreaRecoveryImporter.LinkRuntimeComponentReferencesInProject"
    return dest, method


def link(project, plan, editor, out, dry_run=False, pass_='references'):
    project, plan, out = Path(project).resolve(), Path(plan).resolve(), Path(out).resolve()
    if not plan.is_file():
        fail("RUNTIME_REFERENCES_PLAN_MISSING", str(plan), "Pass the export plan.json the project was imported from")
    if out.exists():
        fail("RUNTIME_REFERENCES_OUTPUT_EXISTS", str(out), "Choose a new output directory")
    _editor(editor)
    out.mkdir(parents=True)
    _, method = install(project)
    receipt_path = out / "receipt.json"
    request = dict(schemaVersion=REQUEST_SCHEMA, planPath=str(plan), receiptPath=str(receipt_path), dryRun=bool(dry_run), **{'pass': pass_})
    (out / "request.json").write_text(json.dumps(request, indent=1), encoding="utf-8", newline="\n")
    log = out / "unity.log"
    env = dict(os.environ, GREA_RUNTIME_REFERENCE_REQUEST=str(out / "request.json"))
    require_project(project)
    exit_code = subprocess.run([str(editor), "-batchmode", "-nographics", "-projectPath", str(project),
                                "-executeMethod", method, "-logFile", str(log)], env=env, cwd=project).returncode
    if not receipt_path.is_file():
        compile_errors = [line for line in log.read_text(errors="replace").splitlines() if "error CS" in line][:10] \
            if log.is_file() else []
        fail("RUNTIME_REFERENCES_NO_RECEIPT", str(log), "Unity did not write a receipt; " +
             ("compile errors: " + " | ".join(compile_errors) if compile_errors else "see the log"))
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if receipt.get("schemaVersion") != RECEIPT_SCHEMA:
        fail("RUNTIME_REFERENCES_RECEIPT_SCHEMA", str(receipt_path), "Unexpected receipt schema")
    by_type = {}
    for row in receipt.get("links") or []:
        by_type[row["nativeType"]] = by_type.get(row["nativeType"], 0) + 1
    return dict(status="ok" if not receipt.get("errors") else "partial", dryRun=bool(dry_run), exitCode=exit_code,
                prefabs=receipt.get("prefabs"), savedPrefabs=receipt.get("savedPrefabs"), linked=receipt.get("linked"),
                linkedByType=dict(sorted(by_type.items(), key=lambda kv: -kv[1])), unresolved=receipt.get("unresolved"),
                errors=receipt.get("errors") or [], skippedPrefabs=receipt.get("skippedPrefabs") or [],
                receipt=str(receipt_path), log=str(log))
