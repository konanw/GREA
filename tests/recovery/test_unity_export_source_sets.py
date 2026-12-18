"""Compile the complete C# source set of exports that contain no Spine data.

Every case calls the real exporter with a synthetic plan and compiles the
result against the standard Unity references only. No Editor is launched.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest

from grea.recovery.io import encoded, sha, write_json
from grea.recovery.targets import unity


REPO = Path(__file__).resolve().parents[2]
UNITY_RESOURCES = Path(os.environ.get(
    "GREA_RECOVERY_GREA65_UNITY_RESOURCES",
    "/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/Resources",
)).resolve()
UNITY_CSC = UNITY_RESOURCES / "Scripting/DotNetSdk/sdk/8.0.318/Roslyn/bincore/csc.dll"
UNITY_REFERENCE_RESPONSE_ENV = os.environ.get("GREA_RECOVERY_GREA65_UNITY_REFERENCE_RESPONSE")
_STANDARD_REFERENCE_ROOT = os.environ.get("GREA_RECOVERY_GREA65_STANDARD_REFERENCE_ROOT")
STANDARD_REFERENCE_ROOT = Path(_STANDARD_REFERENCE_ROOT).resolve() if _STANDARD_REFERENCE_ROOT else None
EVIDENCE_DIR_ENV = os.environ.get("GREA_RECOVERY_GREA65_EVIDENCE_DIR")


def _write_plan_stage(root: Path, *, scenario: str) -> Path:
    """Write a tiny complete plan/manifest pair consumed by targets.unity.export."""
    stage = root / "plan-stage"
    stage.mkdir(parents=True)
    component = {
        "sourceId": "fixture:root/components/sprite0",
        "node": "fixture:root",
        "type": "cc.Sprite",
        "convertible": True,
    }
    plan = {
        "schemaVersion": 1,
        "targetProfile": unity.PROFILE,
        "namespace": "SourceSet" + scenario,
        "copies": [],
        "nodes": [{"sourceId": "fixture:root", "parent": None, "name": "Root"}],
        "components": [component],
        "textures": [],
        "assets": [],
        "bitmapFonts": [],
        "animations": [],
        "diagnostics": [],
        "galleryOnly": False,
        "sourceRoots": {},
        "sourceLocations": {},
        "designSize": [750, 1334],
        "pixelsPerUnit": 100,
    }
    if scenario == "OrdinarySortNoSpine":
        plan["staticSortQueue"] = [{
            "sourceComponentId": component["sourceId"],
            "sourceType": "cc.Sprite",
            "node": component["node"],
        }]
    plan_path = stage / "plan.json"
    raw = encoded(plan)
    plan_path.write_bytes(raw)
    write_json(stage / "manifest.json", {
        "files": [{"path": "plan.json", "sha256": sha(raw), "bytes": len(raw)}],
    })
    return plan_path


def _export_fixture(tmp: Path, scenario: str) -> tuple[Path, dict]:
    plan_path = _write_plan_stage(tmp, scenario=scenario)
    output = tmp / "exported"
    report = unity.export(plan_path, output)
    assert report["status"] in ("candidate", "partial")
    return output, report


def _manifest_sources(project: Path) -> list[Path]:
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    source_rows = []
    for row in manifest.get("files", []):
        if not row.get("path", "").startswith("Assets/") or not row["path"].endswith(".cs"):
            continue
        source = project / row["path"]
        assert source.is_file(), "manifest-owned C# source missing: " + row["path"]
        raw = source.read_bytes()
        assert len(raw) == row["bytes"] and sha(raw) == row["sha256"], "manifest source pin changed: " + row["path"]
        source_rows.append(source)
    observed = sorted(path.relative_to(project).as_posix() for path in (project / "Assets").rglob("*.cs"))
    assert observed == sorted(path.relative_to(project).as_posix() for path in source_rows), \
        "compiler source list must be the complete exported Assets/**/*.cs manifest set"
    return sorted(source_rows)


def _standard_references(*, reference_root: Path | None = None) -> list[Path]:
    """Build the pinned Unity 6000.7.1f1 + uGUI/TMP reference set.

    The existing Unity compiler response contributes only editor-install refs;
    project ScriptAssemblies are explicitly selected from the named reference
    root so case 1/2 cannot inherit a Spine DLL from an unrelated project.
    """
    if not UNITY_CSC.is_file():
        pytest.skip("fixed Unity 6000.7.1f1 Roslyn response/compiler is unavailable")
    reference_root = reference_root or STANDARD_REFERENCE_ROOT
    if reference_root is None or not reference_root.is_dir():
        pytest.skip("set GREA_RECOVERY_GREA65_STANDARD_REFERENCE_ROOT to the no-Spine Unity project's Library/ScriptAssemblies")
    response = (Path(UNITY_REFERENCE_RESPONSE_ENV).resolve() if UNITY_REFERENCE_RESPONSE_ENV else None)
    if response is None:
        candidates = sorted((reference_root.parent / "Bee/artifacts").glob("*/Assembly-CSharp-Editor.rsp"))
        response = candidates[0] if candidates else None
    if response is None or not response.is_file():
        pytest.skip("fixed Unity project Assembly-CSharp-Editor.rsp is unavailable")
    editor_root = UNITY_RESOURCES.resolve()
    refs: dict[str, Path] = {}
    for line in response.read_text(encoding="utf-8").splitlines():
        try:
            args = shlex.split(line)
        except ValueError:
            continue
        if not args or not args[0].startswith("-r:"):
            continue
        candidate = Path(args[0][3:]).resolve()
        # Unity Bee's reference response lists project ScriptAssemblies too;
        # those are replaced below from the pinned reference project. Keep
        # only this exact Editor's managed and BCL reference closure here.
        if candidate.is_file() and candidate.is_relative_to(editor_root):
            refs[str(candidate)] = candidate
    required_names = ("UnityEngine.UI.dll", "UnityEditor.UI.dll", "Unity.TextMeshPro.dll", "Unity.TextMeshPro.Editor.dll")
    for name in required_names:
        candidate = reference_root / name
        if not candidate.is_file():
            pytest.skip("standard Unity project reference missing: " + str(candidate))
        refs[str(candidate.resolve())] = candidate.resolve()
    return sorted(refs.values(), key=lambda path: str(path))


def _compile(project: Path, *, references: list[Path], case: str, evidence_dir: Path) -> dict:
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK runtime required to invoke Unity Roslyn offline")
    sources = _manifest_sources(project)
    response = evidence_dir / (case + ".rsp")
    assembly = evidence_dir / (case + ".dll")
    lines = ["-nologo", "-nostdlib+", "-target:library", "-langversion:latest", "-deterministic+",
             "-out:" + str(assembly)]
    lines.extend("-r:" + str(path) for path in references)
    lines.extend(str(path) for path in sources)
    response.write_text("\n".join('"' + line.replace('"', '\\"') + '"' for line in lines) + "\n", encoding="utf-8")
    completed = subprocess.run([dotnet, str(UNITY_CSC), "@" + str(response)], capture_output=True,
                               text=True, timeout=180, check=False)
    result = {
        "case": case,
        "exitCode": completed.returncode,
        "sources": [{"path": path.relative_to(project).as_posix(), "sha256": sha(path.read_bytes())} for path in sources],
        "references": [{"path": str(path), "sha256": sha(path.read_bytes())} for path in references],
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
    (evidence_dir / (case + ".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


@pytest.mark.parametrize("scenario", ["OneSpriteNoSpine", "OrdinarySortNoSpine", "StaticCodeBindingsNoSpine", "ButtonMaterialProjectionNoSpine"])
def test_real_exported_no_spine_source_set_compiles_without_spine_sdk(tmp_path, scenario):
    """Both no-Spine export source sets compile with only standard Unity refs."""
    resolved = tmp_path.resolve()
    # Keep each scenario in an explicit fresh parent directory.
    case_root = resolved / scenario
    case_root.mkdir()
    project, report = _export_fixture(case_root, scenario)
    if scenario in ("StaticCodeBindingsNoSpine", "ButtonMaterialProjectionNoSpine"):
        # The optional binding stage installs this helper after base export.
        # Compile its shared partial-class API against the current exporter;
        # this is an offline source-set check, not a stage or Editor receipt.
        name = "UnityStaticCodeBindings.cs" if scenario == "StaticCodeBindingsNoSpine" else "UnityButtonMaterialProjection.cs"
        relative="Assets/Game/Editor/Conversion/"+name
        helper=REPO/"src/grea/recovery/targets"/name
        raw=helper.read_bytes();(project/relative).write_bytes(raw)
        manifest=json.loads((project/"manifest.json").read_bytes())
        manifest["files"].append(dict(path=relative,sha256=sha(raw),bytes=len(raw)))
        write_json(project/"manifest.json",manifest)
    sources = _manifest_sources(project)
    evidence_dir = Path(EVIDENCE_DIR_ENV).resolve() / scenario if EVIDENCE_DIR_ENV else case_root / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "export-source-set.json").write_text(json.dumps({
        "contract": "grea65-export-source-set/1",
        "scenario": scenario,
        "exportReportStatus": report["status"],
        "sourceFiles": [{"path": path.relative_to(project).as_posix(), "sha256": sha(path.read_bytes()),
                         "bytes": path.stat().st_size} for path in sources],
        "optionalStaticCodeHelperAddedForOfflineCompile":scenario == "StaticCodeBindingsNoSpine",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (evidence_dir / "export-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    references = _standard_references()
    assert not any("spine" in path.name.lower() for path in references)
    result = _compile(project, references=references, case=scenario, evidence_dir=evidence_dir)
    assert result["exitCode"] == 0, result["stdout"] + result["stderr"]


@pytest.mark.parametrize("key", unity.RETIRED_SPINE_STAGES)
def test_export_refuses_plans_with_a_retired_spine_stage(tmp_path, key):
    from grea.recovery.sources.compiled import ParseError

    plan_path = _write_plan_stage(tmp_path, scenario="RetiredSpine")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan[key] = {"schemaVersion": 1}
    raw = encoded(plan)
    plan_path.write_bytes(raw)
    write_json(plan_path.parent / "manifest.json", {
        "files": [{"path": "plan.json", "sha256": sha(raw), "bytes": len(raw)}],
    })
    with pytest.raises(ParseError, match="SPINE_38_STAGE_RETIRED"):
        unity.export(plan_path, tmp_path / "export")
    assert not (tmp_path / "export").exists()


def test_source_pins_are_carried_only_for_a_consuming_module():
    plan = {"sourceManifestPath": "/pinned/source-manifest.json", "sourceManifestSha256": "a" * 64,
            "sourceIrSha256": "b" * 64}
    assert unity._native_source_evidence(plan) == {}
    assert unity._native_source_evidence(dict(plan, spriteOutlineBinding={"status": "prepared"})) == plan
