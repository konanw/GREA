import json
from pathlib import Path

import pytest

from grea.development.unity_reference_repairs import missing_guids, resources_key, stage, stage_request
from grea.kernel.io import sha

OLD = "1" * 32
TARGET = "2" * 32
CONSUMER = "3" * 32
TEXT = "4" * 32
MAT = "Assets/Materials/Example.mat"
SHADER = "Assets/Shaders/Example.shader"
SAVED_TEXT = "SourceRecovery/Config/Example.bytes"
RESOURCE = "Assets/Data/Resources/Config/Example.bytes"


def write(project, name, data, guid=None, importer="NativeFormatImporter"):
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if guid:
        Path(str(path) + ".meta").write_text(f"fileFormatVersion: 2\nguid: {guid}\n{importer}:\n")


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "Project"
    pointer = f"{{fileID: 4800000, guid: {OLD}, type: 2}}"
    write(project, MAT, f"%YAML\n  m_Shader: {pointer}\n  otherSlot: {pointer}\n".encode(), CONSUMER)
    write(project, SHADER, b'Shader "Example/Shader" {}\n', TARGET, "ShaderImporter")
    write(project, SAVED_TEXT, b"already supplied", TEXT, "TextScriptImporter")
    return project


def reference(**overrides):
    binding = dict(property="m_Shader", guid=OLD, fileId=4800000, type=2, target=SHADER)
    return dict(path=MAT, source={"batch": "fixture"}, bindings=[dict(binding, **overrides)])


def test_delta_preserves_project_and_limits_the_repair_to_the_named_property(project, tmp_path):
    output = tmp_path / "stage"
    old = (project / MAT).read_bytes()
    manifest = stage(project, output, [reference()], [
        {"from": SAVED_TEXT, "path": RESOURCE, "guid": TEXT, "source": {"batch": "fixture"}},
    ])
    payload = (output / MAT).read_bytes()
    assert payload == old.replace(
        f"m_Shader: {{fileID: 4800000, guid: {OLD}, type: 2}}".encode(),
        f"m_Shader: {{fileID: 4800000, guid: {TARGET}, type: 3}}".encode(),
    )
    assert (project / MAT).read_bytes() == old
    assert manifest["replace"] == [{"path": MAT, "sha256": sha(old)}]
    assert manifest["files"][0]["guid"] == CONSUMER
    assert manifest["files"][0]["sha256"] == sha(payload)
    assert manifest["dependencies"][0]["guid"] == TARGET
    assert [row["path"] for row in manifest["move"]] == [RESOURCE, RESOURCE + ".meta"]
    assert (project / SAVED_TEXT).is_file()
    assert not (output / RESOURCE).exists()
    assert missing_guids(payload, {TARGET}, property_name="m_Shader") == []
    assert missing_guids(payload, {TARGET}) == [OLD]
    assert resources_key(RESOURCE) == "config/example"


def test_refuses_to_rebind_a_live_guid(project, tmp_path):
    write(project, "Assets/Old.shader", b'Shader "Old" {}', OLD, "ShaderImporter")
    output = tmp_path / "stage"
    with pytest.raises(ValueError, match="resolved GUID"):
        stage(project, output, [reference()])
    assert not output.exists()


def test_rejects_collision_across_different_resources_directories(project, tmp_path):
    write(project, "Assets/Other/Resources/config/example.bytes", b"some data", OLD)
    output = tmp_path / "stage"
    with pytest.raises(ValueError, match="vacated Resources TextAsset key"):
        stage(project, output, [], [{"from": SAVED_TEXT, "path": RESOURCE, "guid": TEXT, "source": {}}])
    assert not output.exists()


def test_native_clip_repair_preserves_unselected_override_and_local_id(project, tmp_path):
    clip = "Assets/Animation/Default.anim"
    consumer = "Assets/Animation/Override.overrideController"
    clip_guid = "5" * 32
    write(project, clip, b"%YAML\n--- !u!74 &7400000\nAnimationClip:\n", clip_guid)
    meta = project / (clip + ".meta")
    meta.write_bytes(meta.read_bytes() + b"  mainObjectFileID: 7400000\n")
    pointer = f"{{fileID: 7400000, guid: {OLD}, type: 2}}"
    raw = f"%YAML\r\n  - m_OriginalClip: {pointer}\r\n    m_OverrideClip: {pointer}\r\n".encode()
    write(project, consumer, raw, "6" * 32)
    output = tmp_path / "stage"
    manifest = stage(project, output, [
        dict(path=consumer, source={}, bindings=[
            dict(property="m_OriginalClip", guid=OLD, fileId=7400000, type=2, target=clip),
        ]),
    ])
    assert manifest["files"][0]["bindings"][0]["references"] == 1
    assert (output / consumer).read_bytes() == raw.replace(OLD.encode(), clip_guid.encode(), 1)


def test_prefab_repair_uses_pinned_ordinal_and_verified_subobject(project, tmp_path):
    consumer = "Assets/Consumer.prefab"
    target = "Assets/Target.prefab"
    new_guid = "a" * 32
    write(project, target, b"%YAML\n--- !u!4 &899\nTransform:\n", new_guid, "PrefabImporter")
    ptr = f"{{fileID: 123, guid: {OLD}, type: 2}}"
    old = f"%YAML\n  sequence:\n  - {ptr}\n  - {ptr}\n".encode()
    write(project, consumer, old, "b" * 32, "PrefabImporter")
    spec = tmp_path / "review.json"
    spec.write_text(json.dumps(dict(schemaVersion=1, references=[
        dict(path=consumer, sha256=sha(old), source={"container": "fixture"}, bindings=[
            dict(ordinal=1, guid=OLD, fileId=123, type=2, target=target, targetClassId=4, targetFileId=899),
        ]),
    ])))
    out = tmp_path / "stage"
    receipt = stage_request(project, spec, out)
    new = f"{{fileID: 899, guid: {new_guid}, type: 3}}".encode()
    assert receipt["references"] == 1
    assert (out / consumer).read_bytes() == b"\n".join(old.split(b"\n")[:3]) + b"\n  - " + new + b"\n"
    assert (project / consumer).read_bytes() == old

    (project / consumer).write_bytes(old + b"\n")
    with pytest.raises(ValueError, match="consumer changed"):
        stage_request(project, spec, tmp_path / "stale")
    assert not (tmp_path / "stale").exists()


def test_prefab_monoscript_requires_matching_declared_type(project, tmp_path):
    target, consumer = "Assets/Scripts/Effect.cs", "Assets/Effect.prefab"
    script_guid = "b" * 32
    write(project, target, b"namespace Example { public class Effect {} }", script_guid, "MonoImporter")
    old = f"%YAML\n  m_Script: {{fileID: 11500000, guid: {OLD}, type: 3}}\n".encode()
    write(project, consumer, old, "a" * 32, "PrefabImporter")
    binding = dict(property="m_Script", guid=OLD, fileId=11500000, type=3, target=target,
                   targetClassId=115, targetFileId=11500000, targetScript={"namespace": "Wrong", "name": "Effect"})
    rows = [dict(path=consumer, source={}, bindings=[binding])]
    with pytest.raises(ValueError, match="Unverified target object"):
        stage(project, tmp_path / "rejected", rows)
    binding["targetScript"]["namespace"] = "Example"
    out = tmp_path / "accepted"
    stage(project, out, rows)
    assert (out / consumer).read_bytes() == old.replace(OLD.encode(), script_guid.encode())


def test_package_script_requires_the_active_package_version(project, tmp_path):
    package = "Library/PackageCache/org.example.ui@hash"
    target = f"{package}/Runtime/Effect.cs"
    consumer = "Assets/Effect.prefab"
    write(project, f"{package}/package.json", b'{"name":"org.example.ui","version":"2.0.0"}')
    write(project, "Packages/packages-lock.json",
          b'{"dependencies":{"org.example.ui":{"version":"1.0.0","source":"registry"}}}')
    write(project, target, b"namespace Example { public class Effect {} }", "b" * 32, "MonoImporter")
    write(project, consumer, f"%YAML\n  m_Script: {{fileID: 11500000, guid: {OLD}, type: 3}}".encode(),
          "a" * 32, "PrefabImporter")
    rows = [dict(path=consumer, source={}, bindings=[
        dict(property="m_Script", guid=OLD, fileId=11500000, type=3, target=target,
             targetClassId=115, targetFileId=11500000, targetScript={"namespace": "Example", "name": "Effect"}),
    ])]
    with pytest.raises(ValueError, match="active lock"):
        stage(project, tmp_path / "stale-package", rows)
    write(project, "Packages/packages-lock.json",
          b'{"dependencies":{"org.example.ui":{"version":"2.0.0","source":"registry"}}}')
    result = stage(project, tmp_path / "active-package", rows)
    assert result["dependencies"][0]["package"]["version"] == "2.0.0"
