"""Prepare native source-trim corrections for explicitly pinned adopted Sprites.

This does not invent a Prefab candidate or modify the target project. Existing
texture files and bindings are preserved; pixel equivalence is not asserted.
"""
from pathlib import Path
import re
import shutil

from grea.recovery.io import safe, inside, read, load, sha, encoded, write_json, new_output
from grea.recovery.sources.compiled import fail
from grea.recovery.sources.unity_worker import PROVIDER_VERSION
from grea.recovery.prefab.unity.unity_prefab_recovery import pinned
from grea.recovery.prefab.unity.unity_prefab_atlas_assets import (
    GUID_RE, _target_identity, _verify_target_shape, _yaml_rect, _yaml_vector,
)
from grea.recovery.prefab.unity.unity_prefab_trimmed_atlas import trimmed_rectangle_atlas_geometry
from grea.kernel.unity_version import UNITY_EDITOR

REQUEST = "grea-recovery-unity-sprite-geometry-request/1"
JOB = "grea-recovery-unity-sprite-geometry-job/1"


def need(value, message):
    if not value:
        fail("UNITY_SPRITE_GEOMETRY", "$", message)


def _asset_path(value):
    need(isinstance(value, str) and value.startswith("Assets/") and "\\" not in value
         and not any(p in ("", ".", "..") for p in value.split("/")), "Canonical Assets path required")
    return value


def prepare(request_path, expected_request, output):
    request_path, raw = pinned(dict(path=str(request_path), sha256=expected_request))
    request = load(raw)
    need(set(request) == {"schemaVersion", "contract", "projectRoot", "source", "sprites"}
         and type(request["schemaVersion"]) is int and request["schemaVersion"] == 1 and request["contract"] == REQUEST, "Exact geometry request required")
    project = safe(request["projectRoot"])
    need((project / "Assets").is_dir() and (project / "ProjectSettings/ProjectVersion.txt").is_file(), "Existing Unity project required")
    need(f"m_EditorVersion: {UNITY_EDITOR}" in (project / "ProjectSettings/ProjectVersion.txt").read_text().splitlines(), "Exact supported project version required")
    pins = request["source"]
    need(isinstance(pins, dict) and set(pins) == {"bundle", "inspection", "typedObjects"}, "Three immutable source pins required")
    bundle, bundle_raw = pinned(pins["bundle"])
    receipt_path, receipt_raw = pinned(pins["inspection"])
    typed_path, typed_raw = pinned(pins["typedObjects"])
    receipt, document = load(receipt_raw), load(typed_raw, max_nodes=8_000_000)
    digest = sha(bundle_raw)
    need(receipt.get("status") == "inspected" and receipt.get("sourceUnchanged") is True
         and receipt.get("sourceCodeExecuted") is False and receipt.get("processExited") is True
         and receipt.get("exitCode") == 0 and receipt.get("source", {}).get("sha256") == digest
         and receipt.get("typedObjectsSha256") == sha(typed_raw), "Completed exact nonexecuting inspection required")
    need(document.get("source", {}).get("sha256") == digest and document.get("sourceCodeExecuted") is False
         and document.get("provider") == {"name": "UnityPy", "version": PROVIDER_VERSION}, "Exact typed source snapshot required")
    files = {f["id"]: f for f in document["files"]}
    need(files and len(files) == len(document["files"]) and all(f["unityVersion"] == "2021.3.30f1" and not f.get("externals") for f in files.values()),
         "This profile requires local-only Unity2021.3.30f1 source references")
    objects = {(o["file"], o["pathId"]): o for o in document["objects"]}
    need(len(objects) == len(document["objects"]), "Duplicate typed source identity")

    def target_object(owner, pointer, kind):
        need(isinstance(pointer, dict) and pointer.get("fileId") == "0", "Exact local source pointer required")
        found = objects.get((owner["file"], pointer.get("pathId")))
        need(found is not None and found.get("status") == "parsed" and found.get("type") == kind,
             "Unique parsed source " + kind + " required")
        return found

    selections = request["sprites"]
    need(isinstance(selections, list) and 1 <= len(selections) <= 64, "Select1..64 explicit Sprites")
    assets, seen_source, seen_targets, input_paths = [], set(), set(), [bundle, receipt_path, typed_path, request_path]
    for selected in selections:
        need(set(selected) == {"file", "pathId", "rawSha256", "assetPath", "assetSha256", "metaSha256",
                               "texturePath", "textureSha256", "textureMetaSha256"}, "Exact source and target pins required")
        key = selected["file"], selected["pathId"]
        sprite = objects.get(key)
        need(key not in seen_source and sprite is not None and sprite.get("type") == "Sprite"
             and sprite.get("status") == "parsed" and sprite.get("rawSha256") == selected["rawSha256"], "Exact distinct source Sprite required")
        seen_source.add(key)
        data = sprite["data"]
        atlas = target_object(sprite, data["m_SpriteAtlas"], "SpriteAtlas")
        need(any(p.get("fileId") == "0" and p.get("pathId") == sprite["pathId"] for p in atlas["data"]["m_PackedSprites"]),
             "Source Atlas must own this exact Sprite")
        entries = [row[1] for row in atlas["data"]["m_RenderDataMap"] if row[0] == data["m_RenderDataKey"]]
        need(len(entries) == 1, "Unique exact source Atlas render key required")
        render = entries[0]
        texture = target_object(atlas, render["texture"], "Texture2D")
        tex = texture["data"]
        geometry = trimmed_rectangle_atlas_geometry(data, render, tex["m_Width"], tex["m_Height"])
        asset_rel, texture_rel = _asset_path(selected["assetPath"]), _asset_path(selected["texturePath"])
        need(asset_rel.endswith(".asset") and asset_rel.casefold() not in seen_targets and asset_rel.casefold() != texture_rel.casefold(), "Distinct native Sprite asset paths required")
        seen_targets.add(asset_rel.casefold())
        asset, meta = inside(project, asset_rel), inside(project, asset_rel + ".meta")
        asset_raw, meta_raw, guid, local_id = _target_identity(asset, meta)
        need(sha(asset_raw) == selected["assetSha256"] and sha(meta_raw) == selected["metaSha256"] and local_id == 21300000,
             "Sprite before-image or native identity changed")
        source_id = "sprite:" + sha(encoded(dict(container=digest, file=files[sprite["file"]]["name"], pathId=sprite["pathId"], rawSha256=sprite["rawSha256"])))
        _verify_target_shape(asset_raw, dict(sourceObjectId=source_id, data=data), render, geometry)
        tex_path, tex_meta = inside(project, texture_rel), inside(project, texture_rel + ".meta")
        texture_raw, texture_meta_raw = read(tex_path, max_bytes=128 * 1024 * 1024), read(tex_meta, max_bytes=1024 * 1024)
        texture_guids = GUID_RE.findall(texture_meta_raw)
        need(len(texture_guids) == 1 and sha(texture_raw) == selected["textureSha256"]
             and sha(texture_meta_raw) == selected["textureMetaSha256"], "Texture before-image changed")
        render_block = re.search(rb"(?ms)^  m_RD:\r?\n(.*?)(?=^  [^\s]|\Z)", asset_raw)
        texture_bindings = re.findall(rb"(?m)^    texture: \{fileID: 2800000, guid: ([0-9a-f]{32}), type: 3\}\s*$",
                                     render_block.group(1) if render_block else b"")
        need(texture_bindings == texture_guids, "Pinned texture must be the existing Sprite m_RD binding")
        rd, settings = data["m_RD"], tex["m_TextureSettings"]
        spec = dict(sourceId=source_id, textureSourceId="texture:" + sha(encoded(dict(container=digest, file=texture["file"], pathId=texture["pathId"]))),
            preserveExistingSprite=True, expectedSpriteGuid=guid, expectedSpriteLocalId=str(local_id),
            sourceBeforeAssetSha256=sha(asset_raw), sourceBeforeMetaSha256=sha(meta_raw),
            geometryCorrectionProfile="trimmed-unrotated-source-derived-v1", sourceLogicalRect=geometry["sourceRect"],
            providerBeforeGeometry=dict(rect=_yaml_rect(asset_raw, "m_Rect"), offset=_yaml_vector(asset_raw, "m_Offset"),
                pivot=_yaml_vector(asset_raw, "m_Pivot"), textureRectOffset=_yaml_vector(asset_raw, "textureRectOffset")),
            spritePath=asset_rel, texturePath=texture_rel, spriteName=data["m_Name"], textureName=tex["m_Name"],
            width=tex["m_Width"], height=tex["m_Height"], sourceColorSpace=tex["m_ColorSpace"],
            filterMode=settings["m_FilterMode"], aniso=settings["m_Aniso"], wrapU=settings["m_WrapU"], wrapV=settings["m_WrapV"],
            wrapW=settings["m_WrapW"], mipBias=settings["m_MipBias"], pixelsToUnits=data["m_PixelsToUnits"], extrude=data["m_Extrude"],
            rect=geometry["atlasRect"], textureRect=render["textureRect"], textureRectOffset=geometry["sourceTrimOffset"],
            pivot=data["m_Pivot"], offset=data["m_Offset"], border=data["m_Border"], atlasRectOffset=render["atlasRectOffset"],
            uvTransform=render["uvTransform"], expectedNativeSpriteSettingsRaw=3139, sourcePackedSettingsRaw=render["settingsRaw"],
            vertexBytesBase64=rd["m_VertexData"]["m_DataSize"]["base64"], indexBytes=rd["m_IndexBuffer"],
            channels=rd["m_VertexData"]["m_Channels"], subMeshes=rd["m_SubMeshes"], meshVertices=geometry["meshVertices"],
            meshUv=geometry["meshUv"], triangleIndices=geometry["triangleIndices"],
            physicsShapes=[dict(vertices=points) for points in data.get("m_PhysicsShape", [])])
        assets.append(dict(spec=spec, textureGuid=texture_guids[0].decode("ascii"), textureSha256=sha(texture_raw), textureMetaSha256=sha(texture_meta_raw)))
        input_paths.extend([asset, meta, tex_path, tex_meta])
    out = new_output(output, [project, *input_paths])
    helpers = out / "NativeHelpers"
    helpers.mkdir()
    source_helpers = Path(__file__).parents[1] / "targets/unity_source"
    helper_rows = []
    for name in ("UnityPrefabEmbeddedAssets.cs", "UnitySpriteGeometryRepair.cs"):
        source = source_helpers / name
        shutil.copyfile(source, helpers / name)
        helper_rows.append(dict(path="NativeHelpers/" + name, sha256=sha(read(source))))
    job = dict(schemaVersion=1, contract=JOB, targetUnityVersion=UNITY_EDITOR, projectRoot=str(project), assets=assets,
               sourcePins=pins, nativeHelpers=helper_rows, pixelIdentity="not-reverified-existing-textures-preserved")
    need(len(encoded(job)) <= 16 * 1024 * 1024, "Native geometry job exceeds16MiB")
    write_json(out / "job.json", job)
    return dict(status="prepared-native-not-run", job=str(out / "job.json"), jobSha256=sha(read(out / "job.json")), sprites=len(assets),
                native="not_run", sourceCodeExecuted=False, limitation="Geometry plan only; apply, independent cold read and actual rendering remain required")
