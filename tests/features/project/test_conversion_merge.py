import json

import pytest

from grea.development import conversion_merge
from grea.kernel.conversion_inputs import identity
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import write_json

A, B, C, D, E, F = ("abcdef"[i] * 32 for i in range(6))


def asset(root, path, data, guid=None):
    file = root / "Assets" / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(data)
    if guid:
        file.with_name(file.name + ".meta").write_text(f"fileFormatVersion: 2\nguid: {guid}\n")
    return file


def project(root):
    for folder in ("Assets", "Packages", "ProjectSettings"):
        (root / folder).mkdir(parents=True)


def spec(tmp_path, baseline, *batches):
    path = tmp_path / "request.json"
    write_json(path, dict(schemaVersion=1, project=baseline.name, batches=[dict(project=b.name) for b in batches]))
    return path, identity(path)["sha256"]


def test_merge_rebinds_guid_and_scripts_in_one_copy(tmp_path, monkeypatch):
    baseline, incoming, second = (tmp_path / n for n in ("baseline", "incoming", "second"))
    project(baseline)
    keep = asset(baseline, "texture.png", "base pixels", A)
    asset(baseline, "Plugins/Runtime.dll", "managed plugin", F)
    monkeypatch.setattr(conversion_merge, "inspect_managed", lambda data: {"types": ["Spine.Unity.SkeletonDataAsset"]})
    asset(incoming, "texture.png", "incoming pixels", B)
    asset(incoming / "SourceRecovery/Code/Provider", "Scripts/UnityEngine.UI/Button.cs",
          "namespace UnityEngine.UI { class Button {} }", C)
    asset(incoming, "Game/Scripts/Spine/SkeletonDataAsset.cs", "namespace Spine.Unity { class SkeletonDataAsset {} }", D)
    asset(incoming, "Shader.asset", "%YAML 1.1\n--- !u!48 &4800000\nShader:\n", "1"*32)
    prefab = asset(incoming, "New.prefab", f"""%YAML 1.1
--- !u!114 &1
  m_Script: {{fileID: 11500000, guid: {C}, type: 3}}
  m_Pixels: {{fileID: 2800000, guid: {B}, type: 3}}
--- !u!114 &2
  m_Script: {{fileID: 11500000, guid: {D}, type: 3}}
""", "2"*32)
    asset(second, "New.prefab", "preserve earlier batch", "3"*32)
    asset(second, "Scene.unity", f"%YAML 1.1\n  m_SourcePrefab: {{fileID: 100100000, guid: {'3'*32}, type: 3}}\n", "4"*32)
    path, sha = spec(tmp_path, baseline, incoming, second)
    out = tmp_path / "out"
    output = conversion_merge.merge(path, sha, out, lambda _: {"UnityEngine.UI.Button": E})
    assert output["status"] == "merged"
    assert output["counts"] == dict(copied=4, skippedShaders=1, scriptBindings=2, scriptFiles=1,
                                    scriptReferences=2, guidConflicts=2, guidFiles=2, guidReferences=2)
    candidate = out / "UnityProject/Assets"
    assert (candidate / "texture.png").read_text() == keep.read_text() == "base pixels"
    assert not (candidate / "Shader.asset").exists()
    assert not (candidate / "Game/Scripts").exists()
    flat = (candidate / "New.prefab").read_text()
    assert f"2800000, guid: {A}" in flat
    assert f"11500000, guid: {E}" in flat
    assert f"106799970, guid: {F}" in flat
    assert f"100100000, guid: {'2'*32}" in (candidate / "Scene.unity").read_text()
    assert f"2800000, guid: {B}" in prefab.read_text()
    assert not (baseline / "Assets/New.prefab").exists()
    assert json.loads((out / "batch-01.json").read_bytes())["copiedPaths"] == ["New.prefab", "New.prefab.meta"]


def test_merge_rejects_target_or_overlapping_output(tmp_path):
    baseline, incoming = (tmp_path / n for n in ("baseline", "incoming"))
    project(baseline)
    asset(incoming, "New.asset", "%YAML 1.1\n", A)
    path, sha = spec(tmp_path, baseline, incoming)
    with pytest.raises(DevelopmentError, match="OUTPUT_OVERLAP"):
        conversion_merge.merge(path, sha, baseline / "output", lambda _: {})
    with pytest.raises(DevelopmentError, match="CONVERSION_MANIFEST_CHANGED"):
        conversion_merge.merge(path, "0"*64, tmp_path / "out", lambda _: {})
    assert not (baseline / "output").exists()


def test_merge_reports_unbound_generated_script(tmp_path):
    baseline, incoming = (tmp_path / n for n in ("baseline", "incoming"))
    project(baseline)
    asset(incoming, "Game/Scripts/Type.cs", "public class Type {}", A)
    asset(incoming, "Test.prefab", f"%YAML 1.1\nm_Script: {{fileID: 11500000, guid: {A}, type: 3}}\n", B)
    path, sha = spec(tmp_path, baseline, incoming)
    result = conversion_merge.merge(path, sha, tmp_path / "out", lambda _: {})
    assert result["status"] == "partial"
    row = json.loads((tmp_path / "out/batch-01.json").read_text())
    assert row["unresolvedScripts"] == {A: 1}


def test_uses_project_ugui_package_identity_for_unlisted_version(tmp_path):
    baseline, incoming = tmp_path / "baseline", tmp_path / "incoming"
    project(baseline)
    write_json(baseline / "Packages/manifest.json", dict(dependencies={"com.unity.ugui": "3.0.0"}))
    for version, guid in (("2.0.0", C), ("3.0.0", D)):
        package = baseline / f"Library/PackageCache/com.unity.ugui@{version}"
        asset(package, "Button.cs", "namespace UnityEngine.UI { public class Button {} }", guid)
        write_json(package / "package.json", dict(name="com.unity.ugui", version=version))
    asset(incoming, "Game/Scripts/Button.cs", "namespace UnityEngine.UI { public class Button {} }", A)
    asset(incoming, "Test.prefab", f"%YAML 1.1\nm_Script: {{fileID: 11500000, guid: {A}, type: 3}}\n", B)
    path, sha = spec(tmp_path, baseline, incoming)
    result = conversion_merge.merge(path, sha, tmp_path / "out", lambda _: {})
    assert result["status"] == "merged"
    assert f"guid: {D}" in (tmp_path / "out/UnityProject/Assets/Test.prefab").read_text()


def test_merge_repairs_the_candidate_only_when_source_bundles_are_listed(tmp_path):
    baseline, incoming, bundles = (tmp_path / n for n in ("baseline", "incoming", "bundles"))
    project(baseline)
    bundles.mkdir()
    asset(incoming, "New.anim", "%YAML 1.1\nlost\n", A)
    seen = []

    def repair(candidate, directories, source):
        seen.append((directories, source))
        (candidate / "Assets/New.anim").write_text("%YAML 1.1\nfound\n")
        return dict(schemaVersion=1, repairs={}), dict(status="applied", clipPaths={"pathsRebound": 1})

    path, sha = spec(tmp_path, baseline, incoming)
    result = conversion_merge.merge(path, sha, tmp_path / "plain", lambda _: {}, repair)
    assert result["repairs"]["status"] == "not_run" and not seen
    document = json.loads(path.read_bytes())
    path.unlink()
    write_json(path, dict(document, bundles=["bundles"]))
    result = conversion_merge.merge(path, identity(path)["sha256"], tmp_path / "repaired", lambda _: {}, repair)
    assert seen == [([bundles], baseline)]
    assert (tmp_path / "repaired/UnityProject/Assets/New.anim").read_text().endswith("found\n")
    assert result["repairs"]["clipPaths"] == {"pathsRebound": 1}
    assert result["repairs"]["report"] == identity(tmp_path / "repaired/repairs.json")
    assert (incoming / "Assets/New.anim").read_text().endswith("lost\n")


def test_batches_bring_the_generated_scripts_the_project_lacks(tmp_path):
    """Batches of one game declare different classes of the same assembly, and the assembly needs the references of all."""
    baseline, incoming = tmp_path / "baseline", tmp_path / "incoming"
    project(baseline)
    for root, name, guid, references in ((baseline, "Shop", A, ["One"]), (incoming, "Shop", B, ["Two"]), (incoming, "Hall", C, ["Two"])):
        asset(root, f"Game/Scripts/Game/{name}.cs", f"public class {name} {{}}", guid)
        write_json(root / "Assets/Game/Scripts/Game/Game.asmdef", dict(name="Game", references=references))
    asset(incoming, "Test.prefab", "%YAML 1.1\n" + "".join(f"m_Script: {{fileID: 11500000, guid: {guid}, type: 3}}\n" for guid in (B, C)), D)
    path, _ = spec(tmp_path, baseline, incoming)
    document = json.loads(path.read_bytes())
    path.unlink()
    write_json(path, dict(document, generatedScripts=True))
    result = conversion_merge.merge(path, identity(path)["sha256"], tmp_path / "out", lambda _: {})
    assert result["status"] == "merged"
    merged = tmp_path / "out/UnityProject/Assets"
    assert (merged / "Game/Scripts/Game/Hall.cs").is_file()
    assert json.loads((merged / "Game/Scripts/Game/Game.asmdef").read_bytes())["references"] == ["One", "Two"]
    text = (merged / "Test.prefab").read_text()
    assert f"guid: {A}" in text and f"guid: {C}" in text and f"guid: {B}" not in text
