import json
import os
import stat
from pathlib import Path

import pytest

from path_support import python_fixture_call

from grea.kernel.errors import DevelopmentError
from grea.recovery.unity import runtime_component_references as refs

REPO = Path(__file__).resolve().parents[2]
TARGETS = REPO / "src/grea/recovery/targets"


def project(tmp_path, wrapped):
    root = tmp_path / "Project"
    editor_dir = root / refs.EDITOR_DIR
    editor_dir.mkdir(parents=True)
    body = "using System;\npublic static partial class GreaRecoveryImporter\n{\n}\n"
    (editor_dir / refs.IMPORTER).write_text("namespace Grea\n{\n" + body + "}\n" if wrapped else body)
    return root


@pytest.mark.parametrize("wrapped", [False, True])
def test_the_editor_step_joins_the_importer_namespace(tmp_path, wrapped):
    root = project(tmp_path, wrapped)
    path, method = refs.install(root)
    text = path.read_text()
    assert "LinkRuntimeComponentReferencesInProject" in text
    assert text.startswith("namespace Grea\n{\n") is wrapped
    assert method == ("Grea." if wrapped else "") + "GreaRecoveryImporter.LinkRuntimeComponentReferencesInProject"
    assert Path(str(path) + ".meta").read_text().startswith("fileFormatVersion: 2\nguid: ")


def fake_editor(tmp_path, receipt):
    """An executable standing in for Unity: writes the receipt the request asks for."""
    script = tmp_path / "Unity"
    script.write_text("#!/usr/bin/env python3\nimport json, os\n"
                      "request = json.load(open(os.environ['GREA_RUNTIME_REFERENCE_REQUEST']))\n"
                      "assert request['schemaVersion'] == %r\n"
                      "json.dump(%r, open(request['receiptPath'], 'w'))\n" % (refs.REQUEST_SCHEMA, receipt))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_the_receipt_is_summarised_by_native_type(tmp_path, monkeypatch):
    root = project(tmp_path, True)
    plan = tmp_path / "plan.json"
    plan.write_text("{}")
    receipt = dict(schemaVersion=refs.RECEIPT_SCHEMA, prefabs=3, savedPrefabs=2, linked=3, unresolved=0, errors=[],
                   links=[dict(nativeType="Grea.CreatorSpinePlayback"), dict(nativeType="Grea.CreatorSpinePlayback"),
                          dict(nativeType="Grea.CreatorAnimationPlayback")])
    editor = fake_editor(tmp_path, receipt)
    monkeypatch.setattr(refs.subprocess, 'Popen', python_fixture_call(refs.subprocess.Popen, editor))
    result = refs.link(root, plan, editor, tmp_path / "out", dry_run=True)
    assert result["status"] == "ok" and result["dryRun"] is True
    assert result["linkedByType"] == {"Grea.CreatorSpinePlayback": 2, "Grea.CreatorAnimationPlayback": 1}
    request = json.loads((tmp_path / "out/request.json").read_text())
    assert request["dryRun"] is True and request["planPath"] == str(plan.resolve())


def test_a_missing_receipt_reports_the_compile_errors(tmp_path, monkeypatch):
    root = project(tmp_path, False)
    plan = tmp_path / "plan.json"
    plan.write_text("{}")
    editor = tmp_path / "Unity"
    editor.write_text("from pathlib import Path\nimport sys\n"
                      "Path(sys.argv[sys.argv.index('-logFile') + 1]).write_text('X.cs(1,1): error CS0246: missing')\n")
    editor.chmod(editor.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(refs.subprocess, 'Popen', python_fixture_call(refs.subprocess.Popen, editor))
    with pytest.raises(DevelopmentError) as error:
        refs.link(root, plan, editor, tmp_path / "out")
    assert "error CS0246" in str(error.value)


def test_the_importer_links_after_the_runtime_binding():
    importer = (TARGETS / "UnityImporter.cs").read_text()
    for binding in ("BindSourceRuntime(plan,nodeMap,nodeSpecs,spec.nodes);",
                    "BindSourceRuntime(plan,nodeMap,nodeSpecs,sourceScene.nodes);"):
        following = "\n".join(importer.split(binding, 1)[1].split("\n")[:5])
        assert "LinkRuntimeComponentReferences(" in following
    step = (TARGETS / refs.SCRIPT).read_text()
    # Only empty fields are filled, and only with a native the field's type accepts.
    assert "objectReferenceValue) continue" in step and "fieldType.IsInstanceOfType(native)" in step


def test_without_an_editor_the_candidate_stays_as_it_is(tmp_path):
    root = project(tmp_path, False)
    (tmp_path / "plan.json").write_text("{}")
    before = sorted(path.name for path in root.rglob("*"))
    with pytest.raises(Exception, match="UNITY_EDITOR_MISSING"):
        refs.link(root, tmp_path / "plan.json", tmp_path / "missing/Unity", tmp_path / "out", dry_run=True)
    assert sorted(path.name for path in root.rglob("*")) == before and not (tmp_path / "out").exists()
