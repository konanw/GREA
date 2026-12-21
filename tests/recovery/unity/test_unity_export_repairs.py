"""A conversion repairs its own silent defects, and the check finds them in projects converted earlier."""
import json
import sys

import pytest

from grea.recovery.unity import (unity_clip_paths, unity_export_repairs, unity_merged_curves, unity_missing_references,
                                 unity_trimmed_sprites)
from grea.recovery.unity.unity_conversion_check import check
from grea.recovery.unity.unity_export_repairs import repair_export, repair_merged
from grea.recovery.unity.unity_repair_files import Changes, map_bundles
from grea.recovery.unity.unity_spine_textures import keep_border_pixels

CLIP, CONTROLLER, ATLAS, MATERIAL, PAGE, OTHER = (c * 32 for c in "abcdef")
LOST = unity_clip_paths.crc("Panel/Label")

PREFAB = f"""%YAML 1.1
--- !u!1 &1
GameObject:
  m_Name: Root
--- !u!4 &2
Transform:
  m_GameObject: {{fileID: 1}}
  m_Children:
  - {{fileID: 4}}
--- !u!1 &3
GameObject:
  m_Name: Panel
--- !u!4 &4
Transform:
  m_GameObject: {{fileID: 3}}
  m_Children:
  - {{fileID: 6}}
--- !u!1 &5
GameObject:
  m_Name: Label
--- !u!4 &6
Transform:
  m_GameObject: {{fileID: 5}}
  m_Children: []
--- !u!95 &7
Animator:
  m_GameObject: {{fileID: 1}}
  m_Controller: {{fileID: 9100000, guid: {CONTROLLER}, type: 2}}
"""
ANIMATION = f"""%YAML 1.1
--- !u!74 &7400000
AnimationClip:
  m_Name: Show
  m_PositionCurves:
  - curve:
      m_Curve: []
    path: path_0x{LOST:X}_abcdefg
  m_ScaleCurves: []
  m_ClipBindingConstant:
    genericBindings:
    - serializedVersion: 2
      path: {LOST}
      attribute: 1
"""
IMPORTER = "fileFormatVersion: 2\nguid: {}\nTextureImporter:\n  alphaUsage: 1\n  alphaIsTransparency: 1\n"


def put(root, name, text, guid=None, meta="fileFormatVersion: 2\nguid: {}\n"):
    path = root / "Assets" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if guid:
        path.with_name(path.name + ".meta").write_text(meta.format(guid))
    return path


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    put(root, "Root.prefab", PREFAB, "1" * 32)
    put(root, "Show.anim", ANIMATION, CLIP)
    put(root, "Root.controller", f"%YAML 1.1\n--- !u!91 &9100000\n  m_Motion: {{fileID: 7400000, guid: {CLIP}, type: 2}}\n", CONTROLLER)
    put(root, "hero_Atlas.asset", "%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n"
        f"  atlasFile: {{fileID: 4900000, guid: {'2' * 32}, type: 3}}\n  materials:\n  - {{fileID: 2100000, guid: {MATERIAL}, type: 2}}\n", ATLAS)
    put(root, "hero.mat", "%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_SavedProperties:\n    m_TexEnvs:\n    - _MainTex:\n"
        f"        m_Texture: {{fileID: 2800000, guid: {PAGE}, type: 3}}\n", MATERIAL)
    put(root, "hero.png", "", PAGE, IMPORTER)
    put(root, "icon.png", "", OTHER, IMPORTER)
    return root


@pytest.fixture
def source(tmp_path, monkeypatch):
    """One bundle whose hierarchy equals the exported Prefab; UnityPy itself is not needed."""
    nodes = [((), ()), ((0,), ("Panel",)), ((0, 0), ("Panel", "Label"))]
    shape = unity_clip_paths.hierarchies(PREFAB)[0][1].shape
    monkeypatch.setattr(unity_clip_paths, "source_trees", lambda path: [(path.name, "Root", shape, nodes)])
    monkeypatch.setattr(unity_merged_curves, "read_bundle", lambda path: ([], []))
    monkeypatch.setattr(unity_trimmed_sprites, "read_bundle", lambda path: [])
    monkeypatch.setattr(unity_export_repairs.importlib.util, "find_spec", lambda name: object())
    folder = tmp_path / "bundles"
    folder.mkdir()
    (folder / "root.ab").write_bytes(b"")
    return folder


def test_conversion_names_lost_paths_and_keeps_spine_pages(project, source):
    receipt, summary = repair_export(project, [source / "root.ab"])
    assert receipt["status"] == summary["status"] == "applied"
    assert summary["clipPaths"]["pathsRebound"] == 1
    assert "    path: Panel/Label\n" in (project / "Assets/Show.anim").read_text()
    assert "alphaIsTransparency: 0" in (project / "Assets/hero.png.meta").read_text()
    # Ordinary images keep the import rule of the project.
    assert "alphaIsTransparency: 1" in (project / "Assets/icon.png.meta").read_text()
    assert repair_export(project, [source / "root.ab"])[1]["clipPaths"] == {"clipsAlreadyBound": 1, "clipsWithoutUser": 0}


def test_exported_sounds_get_their_lengths(project, source):
    """Unity imports a WAV file whose header says 0 bytes as a clip without sound."""
    import io
    import wave
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(48000)
        sound.writeframes(bytes(range(200)))
    whole = buffer.getvalue()
    audio = project / "Assets/Audio"
    audio.mkdir()
    (audio / "tap.wav").write_bytes(whole[:4] + b"\0" * 4 + whole[8:40] + b"\0" * 4 + whole[44:])
    (audio / "whole.wav").write_bytes(whole)
    (audio / "other.wav").write_bytes(b"RIFF\0\0\0\0WAVEfmt ")
    _, summary = repair_export(project, [source / "root.ab"])
    assert summary["waveHeaders"] == dict(files=3, changed=1)
    assert (audio / "tap.wav").read_bytes() == (audio / "whole.wav").read_bytes() == whole
    assert (audio / "other.wav").read_bytes() == b"RIFF\0\0\0\0WAVEfmt "
    assert repair_export(project, [source / "root.ab"])[1]["waveHeaders"]["changed"] == 0


def test_merged_batches_are_repaired_from_the_bundle_directories(project, source):
    _, summary = repair_merged(project, [source], project, jobs=1)
    assert summary["bundles"] == 1 and summary["clipPaths"]["pathsRebound"] == 1
    assert "tmpShaders" not in summary  # no resolved ugui 2.x package


def test_a_controller_lost_to_another_batch_is_reconnected_before_the_paths(project, source, monkeypatch):
    prefab = project / "Assets/Root.prefab"
    lost = f"fileID: 0, guid: {unity_missing_references.PLACEHOLDER}, type: 2"
    prefab.write_text(prefab.read_text().replace(f"fileID: 9100000, guid: {CONTROLLER}, type: 2", lost))
    controller = project / "Assets/Root.controller"
    controller.write_text(controller.read_text().replace("\n  m_Motion", "\nAnimatorController:\n  m_Name: Root\n  m_Motion"))
    target = "CAB-1", 7
    monkeypatch.setattr(unity_missing_references, "index_bundle", lambda path: (["CAB-1"], ["assets/root.prefab"]))
    monkeypatch.setattr(unity_missing_references, "external_references", lambda path: {("Root", "m_Controller"): {None: {target}}})
    monkeypatch.setattr(unity_missing_references, "named_objects", lambda path, wanted: {target: ("AnimatorController", "Root")})
    _, summary = repair_merged(project, [source], project, jobs=1)
    assert summary["missingReferences"]["rebound"] == 1 and summary["clipPaths"]["pathsRebound"] == 1


def test_a_failing_repair_is_reported_and_the_others_still_run(project, source, monkeypatch):
    def broken(*_):
        raise KeyError("m_Curve")
    monkeypatch.setattr(unity_merged_curves, "restore", broken)
    receipt, summary = repair_export(project, [source / "root.ab"])
    assert receipt["status"] == summary["status"] == "partial" and summary["failed"] == ["materialCurves"]
    assert "KeyError" in receipt["repairs"]["materialCurves"]["error"]
    assert summary["clipPaths"]["pathsRebound"] == 1


def test_without_unitypy_only_the_source_free_repairs_run(project, monkeypatch):
    monkeypatch.setattr(unity_export_repairs.importlib.util, "find_spec", lambda name: None)
    _, summary = repair_export(project, [])
    assert summary == dict(spineTextures=dict(atlasMaterials=1, pages=1, changed=1), waveHeaders=dict(files=0, changed=0), status="partial_unitypy_missing")


def test_check_finds_the_defects_without_writing_and_is_clean_after_the_repair(project, source):
    put(project, "Lost.prefab", "%YAML 1.1\n  m_Sprite: {fileID: 0, guid: 0000000deadbeef15deadf00d0000000, type: 2}\n", "3" * 32)
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    rows = check(project)
    assert {p: p.read_bytes() for p in project.rglob("*") if p.is_file()} == before
    assert {name: row["status"] for name, row in rows.items()} == dict(
        clipPaths="found", materialCurves="clean", missingReferences="found", shaderVariants="not_checked", spineTextures="found",
        tmpShaders="not_checked", layoutLimits="not_checked", fieldDefaults="not_checked", trimmedSprites="not_checked")
    assert rows["clipPaths"]["samples"] == ["Assets/Show.anim"] and rows["clipPaths"]["paths"] == 1
    assert rows["missingReferences"]["repair"] == "asset rebind-missing-references"
    repair_export(project, [source / "root.ab"])
    rows = check(project, versions=["2021.3.30f1"], directories=[source], jobs=1)
    assert [name for name, row in rows.items() if row["status"] == "found"] == ["missingReferences"]
    assert rows["fieldDefaults"]["status"] == "clean"


def test_check_without_content_calls_nothing_clean(tmp_path):
    root = tmp_path / "empty"
    (root / "Assets").mkdir(parents=True)
    rows = check(root, versions=["2021.3.30f1"])
    assert {name: row["status"] for name, row in rows.items()} == {name: "not_checked" for name in rows}
    assert rows["clipPaths"]["reason"] == "no AnimationClip with bound paths in Assets/"
    assert rows["materialCurves"]["reason"] == "no AnimationClip in Assets/"
    assert rows["missingReferences"]["reason"].startswith("no Prefab, scene, asset")
    assert rows["shaderVariants"]["reason"] == "no Shader in Assets/"
    assert rows["spineTextures"]["reason"] == "no Spine atlas page in Assets/"
    assert rows["fieldDefaults"]["reason"] == "no serialized YAML file in Assets/"
    assert {name: row["cause"] for name, row in rows.items()} == dict(
        clipPaths="no-content", materialCurves="no-content", missingReferences="no-content", shaderVariants="no-content",
        spineTextures="no-content", tmpShaders="needs-input", layoutLimits="needs-input", fieldDefaults="no-content",
        trimmedSprites="needs-input")
    assert check(root)["fieldDefaults"]["cause"] == "needs-input"


@pytest.mark.parametrize("version, status, cause", [("2.6.0", "not_checked", "no-content"),
                                                    ("2.7.0", "not_checked", "no-content"),
                                                    ("2.0.0", "not_checked", "no-content")])
def test_layout_limits_are_checked_for_ugui_2_6_only(tmp_path, version, status, cause):
    root = tmp_path / "ui"
    (root / "Assets").mkdir(parents=True)
    (root / "Packages").mkdir()
    (root / "Packages/manifest.json").write_text('{"dependencies": {"com.unity.ugui": "%s"}}' % version)
    row = check(root)["layoutLimits"]
    assert (row["status"], row["cause"]) == (status, cause)
    if version == "2.6.0":
        assert row["reason"] == "no Prefab or scene in Assets/"
    else:
        assert row["reason"] == f"com.unity.ugui {version} has no such limit; only 2.6 has"


def test_check_counts_what_it_read_and_skips_an_unknown_source_version(project):
    rows = check(project, versions=["not-a-version"])
    assert rows["fieldDefaults"] == dict(status="not_checked", cause="needs-input",
                                         reason="unknown --source-version: not-a-version")
    assert rows["materialCurves"]["examined"] == 1 and rows["spineTextures"]["examined"] == 1
    assert rows["missingReferences"]["examined"] == 4 and rows["clipPaths"]["examined"] == 1
    assert check(project, versions=["6000.7.1f1"])["fieldDefaults"]["status"] in ("clean", "not_checked")


def test_spine_material_slots_are_read_in_the_exporter_layout_too(project):
    material = project / "Assets/hero.mat"
    material.write_text(material.read_text().replace("    - _MainTex:", "      _MainTex:"))
    assert keep_border_pixels(Changes(project, False))["counts"] == dict(atlasMaterials=1, pages=1, changed=1)


def test_originals_are_kept_and_a_plan_writes_nothing(project, tmp_path):
    meta = project / "Assets/hero.png.meta"
    assert keep_border_pixels(Changes(project, False))["counts"]["changed"] == 1 and "alphaIsTransparency: 1" in meta.read_text()
    row, = keep_border_pixels(Changes(project, True, tmp_path / "before"))["records"]
    assert row["path"] == "Assets/hero.png.meta" and "alphaIsTransparency: 1" in (tmp_path / "before" / row["path"]).read_text()


def test_one_unreadable_bundle_does_not_hide_the_others(tmp_path):
    def read(path):
        if path.name == "bad":
            raise ValueError("damaged")
        return path.name
    rows = list(map_bundles(read, [tmp_path / "bad", tmp_path / "good"], 1))
    assert [(p.name, r, e) for p, r, e in rows] == [("bad", None, "ValueError: damaged"), ("good", "good", None)]


def test_receipts_are_json(project, source):
    receipt, summary = repair_export(project, [source / "root.ab"])
    json.dumps([receipt, summary])


@pytest.fixture
def without_unitypy(monkeypatch):
    real = unity_export_repairs.importlib.util.find_spec
    monkeypatch.setattr(unity_export_repairs.importlib.util, "find_spec", lambda name, *a: None if name == "UnityPy" else real(name, *a))
    monkeypatch.setitem(sys.modules, "UnityPy", None)


@pytest.fixture
def provider(tmp_path, without_unitypy):
    """An interpreter outside this environment whose UnityPy knows one atlas Sprite and fails on a damaged bundle."""
    import venv
    venv.create(tmp_path / "provider", with_pip=False)
    site, = (tmp_path / "provider").rglob("site-packages")
    (site / "UnityPy.py").write_text("""
from types import SimpleNamespace as N
KEY = [{"data": 1}, 2]
DATA = dict(texture=dict(m_FileID=0, m_PathID=5), textureRect=dict(x=10, y=20, width=30, height=40),
            textureRectOffset=dict(x=1, y=2), settingsRaw=0)
SPRITE = dict(m_Name="icon", m_RenderDataKey=KEY, m_Rect=dict(width=32, height=44), m_Pivot=dict(x=.5, y=.5), m_Offset=dict(x=0, y=0))
def load(data):
    print("text a library writes to stdout")
    if data == b"crash":
        import os
        os._exit(3)
    if data == b"bad":
        raise ValueError("damaged")
    rows = [(5, "Texture2D", dict(m_Name="page", m_Width=64, m_Height=64)), (6, "SpriteAtlas", dict(m_RenderDataMap=[(KEY, DATA)])), (7, "Sprite", SPRITE)]
    return N(objects=[N(path_id=i, type=N(name=kind), read_typetree=lambda tree=tree: tree) for i, kind, tree in rows])
""")
    return next(p for p in (tmp_path / "provider/bin/python", tmp_path / "provider/Scripts/python.exe") if p.exists())


@pytest.mark.parametrize("jobs", [1, 3])
def test_bundles_are_read_by_the_provider_when_this_environment_has_no_unitypy(tmp_path, provider, jobs):
    paths = [tmp_path / name for name in ("a.ab", "bad", "crash", "b.ab")]
    for path in paths:
        path.write_bytes(path.name.encode())
    rows = list(map_bundles(unity_trimmed_sprites.read_bundle, paths, jobs, provider))
    assert [p.name for p, _, _ in rows] == ["a.ab", "bad", "crash", "b.ab"]
    assert [None if r is None else [(s["bundle"], s["atlas"], s["trim"]) for s in r] for _, r, _ in rows] == [
        [("a.ab", "page", [1, 2])], None, None, [("b.ab", "page", [1, 2])]]
    assert rows[1][2] == "ValueError: damaged" and "exit code 3" in rows[2][2]


def test_the_conversion_hands_its_provider_to_every_repair(project, tmp_path, provider):
    (tmp_path / "root.ab").write_bytes(b"")
    receipt, summary = repair_export(project, [tmp_path / "root.ab"], provider)
    assert set(receipt["repairs"]) == {"materialCurves", "clipPaths", "trimmedSprites", "spineTextures", "waveHeaders"}
    assert receipt["repairs"]["trimmedSprites"]["sourceSprites"] == 1 and "failed" not in summary


def test_unread_bundles_make_the_repairs_partial(project, tmp_path, provider):
    (tmp_path / "bad").write_bytes(b"bad")
    receipt, summary = repair_export(project, [tmp_path / "bad"], provider)
    assert receipt["status"] == "partial"
    assert summary["unreadableBundles"] == dict(materialCurves=1, clipPaths=1, trimmedSprites=1)


def test_check_never_calls_sprites_clean_when_a_bundle_was_not_read(project, tmp_path, without_unitypy):
    folder = tmp_path / "bundles"
    folder.mkdir()
    assert check(project, directories=[folder], jobs=1)["trimmedSprites"] == dict(
        status="not_checked", cause="needs-input", reason="no packed Sprite in the 0 files of --bundles")
    (folder / "root.ab").write_bytes(b"")
    row = check(project, directories=[folder], jobs=1)["trimmedSprites"]
    assert row["status"] == "not_checked" and row["reason"].startswith("1 of 1 source bundles could not be read: ")


def test_check_needs_source_sprites_before_it_calls_them_clean(project, tmp_path, provider, monkeypatch):
    folder = tmp_path / "bundles"
    folder.mkdir()
    (folder / "root.ab").write_bytes(b"")
    row = check(project, directories=[folder], jobs=1, python=provider)["trimmedSprites"]
    assert (row["status"], row["sourceSprites"], row["unreadableBundles"]) == ("clean", 1, 0)
    # UnityPy accepts a file that is no bundle and reports no objects.
    monkeypatch.setattr(unity_trimmed_sprites, "repair", lambda *_: dict(bundles=1, sourceSprites=0, unreadableBundles=[], records=[]))
    assert check(project, directories=[folder], jobs=1)["trimmedSprites"]["status"] == "not_checked"


def test_repair_commands_use_the_managed_provider_and_report_unread_bundles(project, tmp_path, provider, monkeypatch):
    from grea import providers
    from grea.features.asset.conversion_repairs import commands
    monkeypatch.setattr(providers, "provider_path", lambda tool: str(provider))
    command = next(c for c in commands() if c.name == "repair-trimmed-sprites")
    folder = tmp_path / "bundles"
    folder.mkdir()
    results = []
    for name in ("root.ab", "bad"):
        (folder / name).write_bytes(name.encode())
        args = command.parser.parse_args(["--project", str(project), "--bundles", str(folder), "--jobs", "1", "--output", str(tmp_path / f"out-{name}")])
        for key, value in command.defaults.items():
            setattr(args, key, value)
        results.append(command.handler(args, [], command.parser).value)
    assert [(r["status"], r["data"]["status"], r["data"]["unreadableBundles"]) for r in results] == [("ok", "planned", 0), ("partial", "partial", 1)]
