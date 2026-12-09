import base64
import copy
import hashlib
import json

import pytest

from grea.recovery.io import encoded
from grea.recovery.unity.unity_sprite_geometry_repair import REQUEST, prepare
from tests.recovery.prefab.unity.test_unity_prefab_trimmed_atlas import fixture as source_geometry


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(value))
    return {"path": str(path), "sha256": digest(path.read_bytes())}


def fixture(tmp_path):
    project = tmp_path / "project"
    (project / "Assets").mkdir(parents=True)
    (project / "ProjectSettings").mkdir()
    (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.6.2f1\n")
    source, render = source_geometry()
    key = [{"data[0]": 1, "data[1]": 2, "data[2]": 3, "data[3]": 4}, 21300000]
    source.update(m_RenderDataKey=key, m_SpriteAtlas={"fileId": "0", "pathId": "700"})
    objects = [
        dict(file="0", pathId="600", type="Sprite", status="parsed", rawSha256="a" * 64, data=source),
        dict(file="0", pathId="700", type="SpriteAtlas", status="parsed", rawSha256="b" * 64,
             data=dict(m_PackedSprites=[{"fileId": "0", "pathId": "600"}], m_RenderDataMap=[[key, render]])),
        dict(file="0", pathId="900", type="Texture2D", status="parsed", rawSha256="c" * 64,
             data=dict(m_Name="NeutralAtlas", m_Width=512, m_Height=512, m_ColorSpace=1,
                       m_TextureSettings=dict(m_FilterMode=1, m_Aniso=1, m_WrapU=1, m_WrapV=1, m_WrapW=1, m_MipBias=0))),
    ]
    bundle = tmp_path / "original.bundle"
    bundle.write_bytes(b"neutral static input fixture")
    bundle_sha = digest(bundle.read_bytes())
    document = dict(source={"sha256": bundle_sha}, sourceCodeExecuted=False,
                    provider={"name": "UnityPy", "version": "1.25.3"},
                    files=[dict(id="0", name="CAB-neutral", unityVersion="2021.3.30f1", externals=[])], objects=objects)
    typed = dump(tmp_path / "source/typed.json", document)
    receipt = dump(tmp_path / "source/inspection.json", dict(status="inspected", sourceUnchanged=True,
        sourceCodeExecuted=False, processExited=True, exitCode=0, source={"sha256": bundle_sha}, typedObjectsSha256=typed["sha256"]))
    asset = project / "Assets/neutral.asset"
    vertices = base64.b64decode(source["m_RD"]["m_VertexData"]["m_DataSize"]["base64"])
    asset.write_text("%YAML 1.1\n--- !u!213 &21300000\nSprite:\n"
        "  m_Rect: {x: 205, y: 305, z: 90, w: 90}\n  m_Offset: {x: 0, y: 0}\n  m_Pivot: {x: 0.5, y: 0.5}\n"
        "  m_RD:\n    texture: {fileID: 2800000, guid: " + "e" * 32 + ", type: 3}\n"
        "    textureRect: {x: 205, y: 305, z: 90, w: 90}\n    textureRectOffset: {x: 0, y: 0}\n    settingsRaw: 67\n"
        "  m_IndexBuffer: " + bytes(source["m_RD"]["m_IndexBuffer"]).hex() + "\n  _typelessdata: " + vertices.hex() + "\n")
    meta = project / "Assets/neutral.asset.meta"
    meta.write_text("fileFormatVersion: 2\nguid: " + "d" * 32 + "\n")
    texture = project / "Assets/atlas.png"
    texture.write_bytes(b"pinned current texture fixture; pixels are not verified by preparation")
    texture_meta = project / "Assets/atlas.png.meta"
    texture_meta.write_text("fileFormatVersion: 2\nguid: " + "e" * 32 + "\n")
    selected = dict(file="0", pathId="600", rawSha256="a" * 64, assetPath="Assets/neutral.asset",
        assetSha256=digest(asset.read_bytes()), metaSha256=digest(meta.read_bytes()), texturePath="Assets/atlas.png",
        textureSha256=digest(texture.read_bytes()), textureMetaSha256=digest(texture_meta.read_bytes()))
    request = dict(schemaVersion=1, contract=REQUEST, projectRoot=str(project),
        source=dict(bundle=dict(path=str(bundle), sha256=bundle_sha), inspection=receipt, typedObjects=typed), sprites=[selected])
    return request, document, project


def run(tmp_path, request):
    pin = dump(tmp_path / "request.json", request)
    return prepare(pin["path"], pin["sha256"], tmp_path / "prepared")


def test_prepares_source_logical_geometry_without_touching_project(tmp_path):
    request, _, project = fixture(tmp_path)
    before = {p.relative_to(project).as_posix(): digest(p.read_bytes()) for p in project.rglob("*") if p.is_file()}
    result = run(tmp_path, request)
    job = json.loads((tmp_path / "prepared/job.json").read_text())
    spec = job["assets"][0]["spec"]
    assert result["status"] == "prepared-native-not-run" and result["native"] == "not_run"
    assert spec["sourceLogicalRect"]["width"] == 100 and spec["rect"]["width"] == 90
    assert spec["textureRectOffset"] == {"x": 5, "y": 5}
    assert spec["expectedSpriteGuid"] == "d" * 32 and spec["expectedSpriteLocalId"] == "21300000"
    assert "rgbaPath" not in spec and job["pixelIdentity"].startswith("not-reverified")
    assert result["jobSha256"] == digest((tmp_path / "prepared/job.json").read_bytes())
    assert before == {p.relative_to(project).as_posix(): digest(p.read_bytes()) for p in project.rglob("*") if p.is_file()}


@pytest.mark.parametrize("field", ["assetSha256", "metaSha256", "textureSha256", "textureMetaSha256", "rawSha256"])
def test_rejects_changed_source_or_target_before_images(tmp_path, field):
    request, _, _ = fixture(tmp_path)
    request["sprites"][0][field] = "0" * 64
    with pytest.raises(Exception, match="changed|before-image|exact|Exact"):
        run(tmp_path, request)
    assert not (tmp_path / "prepared").exists()


def test_rejects_duplicate_targets_before_preparation(tmp_path):
    request, _, _ = fixture(tmp_path)
    request["sprites"].append(copy.deepcopy(request["sprites"][0]))
    with pytest.raises(Exception, match="distinct"):
        run(tmp_path, request)


def test_rejects_another_pinned_texture_even_when_its_bytes_match(tmp_path):
    request, _, project = fixture(tmp_path)
    other = project / "Assets/another.png"
    other.write_bytes((project / "Assets/atlas.png").read_bytes())
    meta = project / "Assets/another.png.meta"
    meta.write_text("fileFormatVersion: 2\nguid: " + "f" * 32 + "\n")
    request["sprites"][0].update(texturePath="Assets/another.png", textureMetaSha256=digest(meta.read_bytes()))
    with pytest.raises(Exception, match="existing Sprite m_RD binding"):
        run(tmp_path, request)
    assert not (tmp_path / "prepared").exists()


def test_rejects_typed_snapshot_outside_its_reader_receipt(tmp_path):
    request, document, _ = fixture(tmp_path)
    document["objects"][0]["data"]["m_Rect"]["width"] = 99
    request["source"]["typedObjects"] = dump(tmp_path / "source/altered.json", document)
    with pytest.raises(Exception, match="inspection"):
        run(tmp_path, request)


def test_rejects_wrong_source_atlas_membership(tmp_path):
    request, document, _ = fixture(tmp_path)
    document["objects"][1]["data"]["m_PackedSprites"] = []
    typed = dump(tmp_path / "source/typed.json", document)
    request["source"]["typedObjects"] = typed
    old = json.loads((tmp_path / "source/inspection.json").read_text())
    old["typedObjectsSha256"] = typed["sha256"]
    request["source"]["inspection"] = dump(tmp_path / "source/inspection.json", old)
    with pytest.raises(Exception, match="own this exact Sprite"):
        run(tmp_path, request)
