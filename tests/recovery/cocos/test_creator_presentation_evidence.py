import json
import subprocess
from pathlib import Path

from grea.recovery.cocos.creator_presentation_evidence import CONTRACT, PHASE, validate_readback


def _sprite_fixture():
    sid = "gameAsset:fixture#3/components/0"
    node_id = "gameAsset:fixture#3"
    plan = {
        "sourceManifestSha256": "a" * 64,
        "nodes": [{"sourceId": node_id, "parent": None, "active": True}],
        "assets": [{"sourceId": "gameAsset:frame", "uuid": "frame-uuid", "kind": "sprite"}],
        "sourcePrefabs": [{"sourceId": "gameAsset:fixture", "path": "assets/gameAsset/fixture.prefab",
                           "nodes": [node_id]}],
        "components": [{"sourceId": sid, "sourcePrefabId": "gameAsset:fixture",
                        "node": node_id, "type": "cc.Sprite", "enabled": True,
                        "spriteFrame": "gameAsset:frame"}],
    }
    evidence = {
        "phase": PHASE, "sourceId": sid, "sourceNodeId": node_id, "sourceType": "cc.Sprite",
        "sourcePrefabId": "gameAsset:fixture", "sourcePrefabUuid": "prefab-uuid",
        "nodeUuid": "node-uuid", "componentUuid": "component-uuid", "nativeType": "cc.Sprite",
        "nodeActiveInHierarchy": True, "componentEnabled": True, "rendererKind": "sprite",
        "renderDataVertexCount": 4, "renderDataIndexCount": 6,
        "sourceSpriteFrameId": "gameAsset:frame", "expectedSpriteFrameUuid": "frame-uuid",
        "actualSpriteFrameUuid": "frame-uuid", "textureUuid": "texture-uuid",
    }
    proof = {"sourceId": sid, "sourceNodeId": node_id, "sourceNodeUuid": "node-uuid",
             "sourcePrefabId": "gameAsset:fixture", "sourcePrefabUuid": "prefab-uuid",
             "componentUuid": "component-uuid", "nativeType": "cc.Sprite", "sourceType": "cc.Sprite",
             "sourceVisible": True, "verified": True, "rendered": True,
             "reasonCode": "saved-renderer-geometry-read", "evidence": evidence}
    readback = {
        "components": [{"sourceId": sid, "type": "cc.Sprite", "nodeUuid": "node-uuid",
                        "componentUuid": "component-uuid", "nativeType": "cc.Sprite", "enabled": True}],
        "nodes": [{"sourceId": node_id, "nodeUuid": "node-uuid", "activeInHierarchy": True}],
        "sourcePrefabs": [{"sourceId": "gameAsset:fixture", "uuid": "prefab-uuid", "path": "assets/gameAsset/fixture.prefab",
                            "components": [sid], "nodes": [{"sourceId": node_id, "nodeUuid": "node-uuid",
                                "activeInHierarchy": True}]}],
        "staticPresentationValidation": {"schemaVersion": 1, "contract": CONTRACT,
            "sourceManifestSha256": plan["sourceManifestSha256"], "phase": PHASE, "components": [proof]},
    }
    return plan, readback, proof, evidence


def test_typed_saved_renderer_evidence_joins_exact_source_component_owner_node_and_geometry():
    plan, readback, _, _ = _sprite_fixture()
    result = validate_readback(plan, readback)
    sid = plan["components"][0]["sourceId"]
    assert result["rowsById"][sid] == {"valid": True, "rendered": True,
                                         "sourceVisible": True, "reason": "verified-rendered"}
    assert result["gaps"] == []


def test_claimed_rendered_flag_cannot_replace_mesh_or_source_asset_observations():
    for mutation in ("empty-mesh", "wrong-frame", "wrong-owner", "wrong-component"):
        plan, readback, proof, evidence = _sprite_fixture()
        if mutation == "empty-mesh":
            evidence["renderDataVertexCount"] = 0
        elif mutation == "wrong-frame":
            evidence["actualSpriteFrameUuid"] = "other-frame"
        elif mutation == "wrong-owner":
            evidence["sourcePrefabUuid"] = "other-prefab"
        else:
            readback["components"][0]["componentUuid"] = "other-component"
        sid = proof["sourceId"]
        result = validate_readback(plan, readback)
        assert result["rowsById"][sid]["valid"] is False
        assert result["rowsById"][sid]["rendered"] is False

