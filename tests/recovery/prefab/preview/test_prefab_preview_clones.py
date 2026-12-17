import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import shutil
import subprocess

from grea.recovery.io import encoded, write_json
from grea.recovery.prefab.preview.prefab_preview_clones import PreviewCloneError, prepare_clones, validate_clone_batch


def _append_expected(rule, index):
    column, row = index % rule["columns"], index // rule["columns"]
    width, height = rule["expectedParentSize"]
    left, _bottom, _right, top = rule["padding"]
    cell_width, cell_height = rule["cellSize"]
    gap_x, gap_y = rule["spacing"]
    return [-width / 2 + left + cell_width / 2 + column * (cell_width + gap_x),
            height / 2 - top - cell_height / 2 - row * (cell_height + gap_y), 0]


def fixture(root):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    source = "bundle:prefab-neutral"
    template = source + "#3"
    parent = source + "#2"
    sprite_node = source + "#4"
    hidden = source + "#5"
    label = source + "#3/components/0"
    sprite = source + "#4/components/0"
    layout = parent + "/components/0"
    manifest = "a" * 64
    proof = root / "source-evidence.json"
    proof.write_text('{"source":"neutral-fixture"}\n')
    proof_sha = hashlib.sha256(proof.read_bytes()).hexdigest()
    plan = {
        "sourceManifestSha256": manifest,
        "sourcePrefabs": [{"sourceId": source}],
        "nodes": [
            {"sourceId": source + "#1", "name": "Root", "parent": None, "children": [parent],
             "components": [], "active": True, "scale": [1, 1, 1], "position": [0, 0, 0], "size": [500, 700]},
            {"sourceId": parent, "name": "Grid", "parent": source + "#1", "children": [template],
             "components": [layout], "active": True, "scale": [1, 1, 1], "position": [0, 0, 0], "size": [300, 300]},
            {"sourceId": template, "name": "Entry", "parent": parent, "children": [sprite_node, hidden],
             "components": [label], "active": True, "scale": [1, 1, 1], "position": [-50, -50, 0], "size": [100, 100]},
            {"sourceId": sprite_node, "name": "Icon", "parent": template, "children": [], "components": [sprite],
             "active": True, "scale": [1, 1, 1], "position": [0, 0, 0], "size": [32, 32], "opacity": 255,
             "color": [255, 255, 255, 255]},
            {"sourceId": hidden, "name": "Hidden", "parent": template, "children": [], "components": [],
             "active": True, "scale": [1, 1, 1], "position": [0, -30, 0], "size": [50, 20], "opacity": 255,
             "color": [255, 255, 255, 255]},
        ],
        "components": [
            {"sourceId": layout, "node": parent, "type": "cc.Layout", "enabled": True, "layoutType": 3},
            {"sourceId": label, "node": template, "type": "cc.Label", "enabled": True, "text": "Template"},
            {"sourceId": sprite, "node": sprite_node, "type": "cc.Sprite", "enabled": True, "spriteFrame": None},
        ],
        "assets": [{"sourceId": "bundle:sprite-a"}, {"sourceId": "bundle:sprite-b"}],
    }
    stage = root / "stage"
    stage.mkdir()
    plan_path = stage / "plan.json"
    plan_raw = encoded(plan)
    plan_path.write_bytes(plan_raw)
    write_json(stage / "manifest.json", {"sourceManifestSha256": manifest, "files": [
        {"path": "plan.json", "sha256": hashlib.sha256(plan_raw).hexdigest(), "bytes": len(plan_raw)}
    ]})
    clone_spec = {
        "schema": "grea-recovery-prefab-preview-clones/1",
        "id": "neutral-fixture",
        "sourcePrefabId": source,
        "sourceManifestSha256": manifest,
        "sourceVersion": "source-1",
        "referenceVersion": "fixture-1",
        "sourceEvidenceFiles": [{"path": proof.name, "sha256": proof_sha}],
        "template": {
            "rootSourceId": template,
            "parentSourceId": parent,
            "layoutComponentSourceId": layout,
            "layoutMode": "native-layout",
            "initialSiblingIndex": 0,
            "initialChildSourceIds": [template],
        },
        "instances": [],
    }
    for i, asset in enumerate(("bundle:sprite-a", "bundle:sprite-b")):
        clone_spec["instances"].append({
            "instanceId": f"entry-{i}", "sourceRowId": f"row-{i}", "configOrderIndex": i,
            "siblingIndex": i, "mode": "reuse-template" if i == 0 else "clone-template",
            "sourceNodeId": template, "parentSourceId": parent,
            "operations": [
                {"kind": "node.active", "sourceId": hidden, "expectedValue": True, "value": False},
                {"kind": "label.text", "sourceId": label, "expectedValue": "Template", "value": "???"},
                {"kind": "sprite.asset", "sourceId": sprite, "expectedValue": None, "value": asset},
                {"kind": "node.opacity", "sourceId": sprite_node, "expectedValue": 255, "value": 110},
            ],
            "extraOperations": [{"kind": "sprite.color", "sourceId": sprite,
                "expectedValue": [255, 255, 255, 255], "value": [0, 0, 0, 255]}],
        })
    spec_path = root / "clone-spec.json"
    spec_raw = encoded(clone_spec)
    spec_path.write_bytes(spec_raw)
    return root, spec_path, hashlib.sha256(spec_raw).hexdigest(), plan_path, hashlib.sha256(plan_raw).hexdigest(), clone_spec, plan


class PrefabPreviewClonesTests(unittest.TestCase):
    def test_prepares_repeated_states_and_native_layout_contract_without_coordinates(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, spec_sha, plan_path, plan_sha, clone_spec, plan = fixture(temp)
            output = root / "prepared"
            result = prepare_clones(spec_path, spec_sha, plan_path, plan_sha, root, output)
            batch = json.loads((output / "clone-batch.json").read_text())
            self.assertEqual(result["schema"], "grea-recovery-prefab-preview-clone-batch/1")
            self.assertEqual(len(batch["instances"]), 2)
            self.assertEqual(batch["instances"][0]["previewState"]["operations"][1]["stringValue"], "???")
            self.assertEqual(batch["instances"][1]["previewState"]["operations"][2]["assetId"], "bundle:sprite-b")
            self.assertEqual(batch["instances"][0]["extraOperations"][0]["kind"], "sprite.color")
            self.assertEqual(batch["template"]["layoutMode"], "native-layout")
            self.assertTrue(batch["template"]["positionsAreTargetReadbackOnly"])
            self.assertNotIn("position", batch["instances"][1])
            self.assertTrue(validate_clone_batch(batch, plan))

    def test_fails_closed_on_hash_manifest_tree_asset_layout_and_projected_position(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, spec_sha, plan_path, plan_sha, spec, plan = fixture(temp)
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, "0" * 64, plan_path, plan_sha, root, root / "wrong-spec-hash")
            self.assertFalse((root / "wrong-spec-hash").exists())

            spec["template"]["layoutMode"] = "projected-coordinates"
            raw = encoded(spec); spec_path.write_bytes(raw)
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path, plan_sha, root, root / "projected")
            self.assertFalse((root / "projected").exists())

            spec["template"]["layoutMode"] = "native-layout"
            spec["instances"][1]["operations"][2]["value"] = "bundle:unknown"
            raw = encoded(spec); spec_path.write_bytes(raw)
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path, plan_sha, root, root / "unknown-asset")
            self.assertFalse((root / "unknown-asset").exists())

    def test_wrong_manifest_or_non_layout_parent_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, spec_sha, plan_path, plan_sha, spec, plan = fixture(temp)
            spec["sourceManifestSha256"] = "b" * 64
            raw = encoded(spec); spec_path.write_bytes(raw)
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path, plan_sha, root, root / "wrong-manifest")

            spec["sourceManifestSha256"] = plan["sourceManifestSha256"]
            raw = encoded(spec); spec_path.write_bytes(raw)
            plan["components"][0]["enabled"] = False
            plan_raw = encoded(plan); plan_path.write_bytes(plan_raw)
            write_json(plan_path.parent / "manifest.json", {"sourceManifestSha256": plan["sourceManifestSha256"], "files": [
                {"path": "plan.json", "sha256": hashlib.sha256(plan_raw).hexdigest(), "bytes": len(plan_raw)}
            ]})
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path,
                    hashlib.sha256(plan_raw).hexdigest(), root, root / "disabled-layout")

    def test_cross_prefab_template_replaces_only_declared_container_placeholder(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, _, plan_path, _, spec, plan = fixture(temp)
            owner, template = "bundle:owner", "bundle:template"
            old = spec["sourcePrefabId"]
            # Keep only the owner root/layout parent in the container prefab;
            # move the original source subtree to a second, explicitly declared prefab.
            mapping = {old + suffix: template + suffix for suffix in ("#3", "#4", "#5")}
            mapping.update({old + suffix: template + suffix for suffix in ("#3/components/0", "#4/components/0")})
            nodes = plan["nodes"]
            by_id = {n["sourceId"]: n for n in nodes}
            owner_root, owner_parent = by_id[old + "#1"], by_id[old + "#2"]
            template_nodes = [by_id[old + suffix] for suffix in ("#3", "#4", "#5")]
            owner_placeholder = owner + "#3"
            owner_root["children"] = [owner + "#2"]
            owner_root["sourceId"] = owner + "#1"
            owner_parent["sourceId"] = owner + "#2"
            owner_parent["parent"] = owner + "#1"
            owner_parent["children"] = [owner_placeholder]
            owner_parent["components"] = [owner + "#2/components/0"]
            layout = plan["components"][0]
            layout.update(sourceId=owner + "#2/components/0", node=owner + "#2")
            placeholder = {"sourceId": owner_placeholder, "name": "ExternalTemplatePlaceholder", "parent": owner + "#2",
                "children": [], "components": [], "active": True, "scale": [1, 1, 1],
                "position": [0, 0, 0], "size": [100, 100], "opacity": 255, "color": [255,255,255,255]}
            for node in template_nodes:
                node["sourceId"] = mapping[node["sourceId"]]
                node["parent"] = mapping.get(node.get("parent"))
                node["children"] = [mapping[x] for x in node.get("children", [])]
                node["components"] = [mapping.get(x, x) for x in node.get("components", [])]
            plan["nodes"] = [owner_root, owner_parent, placeholder] + template_nodes
            for component in plan["components"][1:]:
                component["sourceId"] = mapping[component["sourceId"]]
                component["node"] = mapping[component["node"]]
            plan["sourcePrefabs"] = [{"sourceId": owner}, {"sourceId": template}]
            spec["sourcePrefabId"] = owner
            spec["templatePrefabId"] = template
            spec["template"].update(rootSourceId=template + "#3", parentSourceId=owner + "#2",
                sourceRootParentSourceId=None, replacePlaceholderSourceId=owner_placeholder,
                layoutComponentSourceId=owner + "#2/components/0", initialChildSourceIds=[owner_placeholder])
            spec["instances"][0]["sourceNodeId"] = template + "#3"
            spec["instances"][1]["sourceNodeId"] = template + "#3"
            for row in spec["instances"]:
                for op in row["operations"]:
                    op["sourceId"] = mapping.get(op["sourceId"], op["sourceId"])
                for op in row["extraOperations"]:
                    op["sourceId"] = mapping.get(op["sourceId"], op["sourceId"])

            plan_raw = encoded(plan); plan_path.write_bytes(plan_raw)
            write_json(plan_path.parent / "manifest.json", {"sourceManifestSha256": plan["sourceManifestSha256"], "files": [
                {"path": "plan.json", "sha256": hashlib.sha256(plan_raw).hexdigest(), "bytes": len(plan_raw)}
            ]})
            spec_raw = encoded(spec); spec_path.write_bytes(spec_raw)
            batch_dir = root / "external-prepared"
            prepare_clones(spec_path, hashlib.sha256(spec_raw).hexdigest(), plan_path,
                hashlib.sha256(plan_raw).hexdigest(), root, batch_dir)
            batch = json.loads((batch_dir / "clone-batch.json").read_text())
            self.assertEqual(batch["sourcePrefabId"], owner)
            self.assertEqual(batch["templatePrefabId"], template)
            self.assertEqual(batch["template"]["replacePlaceholderSourceId"], owner_placeholder)
            self.assertEqual(batch["instances"][0]["previewState"]["sourcePrefabId"], template)
            self.assertTrue(validate_clone_batch(batch, plan))

    def test_append_external_preserves_every_owner_atom_and_uses_source_grid_formula(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, _, plan_path, _, spec, plan = fixture(temp)
            owner, template = "bundle:append-owner", "bundle:append-template"
            old = spec["sourcePrefabId"]
            mapping = {old + suffix: template + suffix for suffix in ("#3", "#4", "#5")}
            mapping.update({old + suffix: template + suffix for suffix in ("#3/components/0", "#4/components/0")})
            by_id = {node["sourceId"]: node for node in plan["nodes"]}
            owner_root, owner_parent = by_id[old + "#1"], by_id[old + "#2"]
            template_nodes = [by_id[old + suffix] for suffix in ("#3", "#4", "#5")]
            atom_ids = [owner + "#3", owner + "#4"]
            owner_root.update(sourceId=owner + "#1", children=[owner + "#2"])
            owner_parent.update(sourceId=owner + "#2", parent=owner + "#1", children=atom_ids,
                components=[owner + "#2/components/0"], size=[300, 200])
            atoms = [{"sourceId": atom, "name": f"OwnerAtom{i}", "parent": owner + "#2", "children": [],
                "components": [], "active": False, "scale": [1, 1, 1], "position": [0, 0, 0], "size": [10, 10]}
                for i, atom in enumerate(atom_ids)]
            layout = plan["components"][0]
            layout.update(sourceId=owner + "#2/components/0", node=owner + "#2", layoutType=3, resize=1,
                startAxis=0, horizontalDirection=0, verticalDirection=1, constraintCount=2,
                cellSize=[100, 100], spacingXY=[5, 10], padding=[8, 0, 8, 0])
            for node in template_nodes:
                node["sourceId"] = mapping[node["sourceId"]]
                node["parent"] = mapping.get(node.get("parent"))
                node["children"] = [mapping[x] for x in node.get("children", [])]
                node["components"] = [mapping.get(x, x) for x in node.get("components", [])]
            plan["nodes"] = [owner_root, owner_parent, *atoms, *template_nodes]
            for component in plan["components"][1:]:
                component["sourceId"] = mapping[component["sourceId"]]
                component["node"] = mapping[component["node"]]
            plan["sourcePrefabs"] = [{"sourceId": owner}, {"sourceId": template}]
            spec["sourcePrefabId"], spec["templatePrefabId"] = owner, template
            spec["template"].update(rootSourceId=template + "#3", parentSourceId=owner + "#2",
                sourceRootParentSourceId=None, replacePlaceholderSourceId=None,
                layoutComponentSourceId=owner + "#2/components/0", placementMode="append-external",
                appendStartSiblingIndex=2, initialChildSourceIds=atom_ids)
            for i, row in enumerate(spec["instances"]):
                row["sourceNodeId"] = template + "#3"
                row["siblingIndex"] = 2 + i
                row["mode"] = "append-clone"
                row["extraOperations"] = row.get("extraOperations") or []
                for operation in row["operations"]:
                    operation["sourceId"] = mapping.get(operation["sourceId"], operation["sourceId"])
                for operation in row["extraOperations"]:
                    operation["sourceId"] = mapping.get(operation["sourceId"], operation["sourceId"])

            plan_raw = encoded(plan); plan_path.write_bytes(plan_raw)
            write_json(plan_path.parent / "manifest.json", {"sourceManifestSha256": plan["sourceManifestSha256"], "files": [
                {"path": "plan.json", "sha256": hashlib.sha256(plan_raw).hexdigest(), "bytes": len(plan_raw)}
            ]})
            spec_raw = encoded(spec); spec_path.write_bytes(spec_raw)
            output = root / "append-prepared"
            prepare_clones(spec_path, hashlib.sha256(spec_raw).hexdigest(), plan_path,
                hashlib.sha256(plan_raw).hexdigest(), root, output)
            batch = json.loads((output / "clone-batch.json").read_text())
            self.assertEqual(batch["template"]["placementMode"], "append-external")
            self.assertEqual(batch["template"]["initialChildSourceIds"], atom_ids)
            self.assertEqual(batch["template"]["appendStartSiblingIndex"], 2)
            self.assertEqual(batch["template"]["expectedChildCount"], 4)
            self.assertEqual([row["siblingIndex"] for row in batch["instances"]], [2, 3])
            self.assertEqual([row["mode"] for row in batch["instances"]], ["append-clone", "append-clone"])
            self.assertEqual(batch["template"]["firstSourcePosition"], [-50, -50, 0])
            rule = batch["template"]["appendLayoutRule"]
            self.assertEqual(rule["expectedParentSize"], [300.0, 100.0])
            self.assertEqual([round(x, 3) for x in _append_expected(rule, 0)], [-92.0, 0.0, 0.0])
            self.assertNotEqual(_append_expected(rule, 0), batch["template"]["firstSourcePosition"])
            self.assertTrue(validate_clone_batch(batch, plan))

            batch["template"]["initialChildSourceIds"] = list(reversed(atom_ids))
            with self.assertRaises(PreviewCloneError):
                validate_clone_batch(batch, plan)
            batch["template"]["initialChildSourceIds"] = atom_ids
            owner_atom = next(node for node in plan["nodes"] if node["sourceId"] == atom_ids[0])
            owner_atom["active"] = True
            with self.assertRaises(PreviewCloneError):
                validate_clone_batch(batch, plan)

    def test_source_manual_layout_requires_pinned_span_and_exact_formula_positions(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, _, plan_path, _, spec, plan = fixture(temp)
            source_code = root / "manual-layout.js"
            source_code.write_bytes(b"templateWidth=100; gap=10; count=2; centered-horizontal-linear")
            raw_source = source_code.read_bytes()
            source_sha = hashlib.sha256(raw_source).hexdigest()
            spec["sourceEvidenceFiles"].append({"path": source_code.name, "sha256": source_sha})
            spec["template"].update(layoutMode="source-manual", layoutComponentSourceId=None,
                sourceManualLayout={"formulaId": "centered-horizontal-linear/1", "sourceEvidenceId": "manual-span",
                    "sourceCodePath": source_code.name, "sourceCodeSha256": source_sha,
                    "sourceBytes": {"start": 0, "end": len(raw_source)}, "sourceSpanSha256": source_sha,
                    "templateWidth": 100, "gap": 10, "count": 2, "sourceTemplateY": -50})
            plan["nodes"][1]["components"] = []
            plan["components"] = plan["components"][1:]
            for i, row in enumerate(spec["instances"]):
                row["mode"] = "clone-template"
                row["siblingIndex"] = i + 1
                row["position"] = [-45 + i * 90, -50, 0]
                row["positionEvidenceId"] = "manual-span"

            plan_raw = encoded(plan); plan_path.write_bytes(plan_raw)
            write_json(plan_path.parent / "manifest.json", {"sourceManifestSha256": plan["sourceManifestSha256"], "files": [
                {"path": "plan.json", "sha256": hashlib.sha256(plan_raw).hexdigest(), "bytes": len(plan_raw)}
            ]})
            spec_raw = encoded(spec); spec_path.write_bytes(spec_raw)
            output = root / "manual-prepared"
            spec["template"]["sourceManualLayout"]["sourceSpanSha256"] = "0" * 64
            bad_proof = encoded(spec); spec_path.write_bytes(bad_proof)
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, hashlib.sha256(bad_proof).hexdigest(), plan_path,
                    hashlib.sha256(plan_raw).hexdigest(), root, output)
            self.assertFalse(output.exists())

            # Use two source-backed rows and matching positions; a malformed
            # or missing proof is never treated as a layout pass.
            spec["instances"] = spec["instances"][:2]
            spec["instances"][1]["operations"] = spec["instances"][0]["operations"]
            spec["instances"][1]["extraOperations"] = spec["instances"][0]["extraOperations"]
            spec["template"]["sourceManualLayout"]["count"] = 2
            spec["template"]["sourceManualLayout"]["sourceSpanSha256"] = source_sha
            spec["instances"][0]["position"] = [-45, -50, 0]
            spec["instances"][1]["position"] = [45, -50, 0]
            raw = encoded(spec); spec_path.write_bytes(raw)
            output = root / "manual-prepared-ok"
            prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path,
                hashlib.sha256(plan_raw).hexdigest(), root, output)
            batch = json.loads((output / "clone-batch.json").read_text())
            self.assertEqual(batch["template"]["layoutMode"], "source-manual")
            self.assertEqual([r["position"] for r in batch["instances"]], [[-45, -50, 0], [45, -50, 0]])
            self.assertTrue(validate_clone_batch(batch, plan))

            manual_layout = spec["template"]["sourceManualLayout"]
            manual_layout.clear()
            manual_layout.update({"formulaId": "progress-threshold-centers/1", "sourceEvidenceId": "manual-span",
                "sourceCodePath": source_code.name, "sourceCodeSha256": source_sha,
                "sourceBytes": {"start": 0, "end": len(raw_source)}, "sourceSpanSha256": source_sha,
                "count": 2, "sourceTemplateY": -50, "progressBarTotalLength": 460, "totalThresholdCount": 5})
            spec["instances"][0]["position"] = [-138, -50, 0]
            spec["instances"][1]["position"] = [-46, -50, 0]
            raw = encoded(spec); spec_path.write_bytes(raw)
            output = root / "manual-progress-prepared"
            prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path,
                hashlib.sha256(plan_raw).hexdigest(), root, output)
            batch = json.loads((output / "clone-batch.json").read_text())
            self.assertEqual([r["position"] for r in batch["instances"]], [[-138, -50, 0], [-46, -50, 0]])
            self.assertTrue(validate_clone_batch(batch, plan))

            spec["instances"][1]["position"][0] = 46
            raw = encoded(spec); spec_path.write_bytes(raw)
            with self.assertRaises(PreviewCloneError):
                prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path,
                    hashlib.sha256(plan_raw).hexdigest(), root, root / "manual-bad-position")

            manual_layout.clear()
            manual_layout.update({"formulaId": "pass-task-linear-y/1", "sourceEvidenceId": "manual-span",
                "sourceCodePath": source_code.name, "sourceCodeSha256": source_sha,
                "sourceBytes": {"start": 0, "end": len(raw_source)}, "sourceSpanSha256": source_sha,
                "count": 2, "sourceTemplateY": -100, "passItemHeight": 200, "spacingY": 10})
            spec["instances"][0].update(position=[0, -100, 0], positionEvidenceId="manual-span", layoutIndex=0)
            spec["instances"][1].update(position=[0, -310, 0], positionEvidenceId="manual-span", layoutIndex=1)
            raw = encoded(spec); spec_path.write_bytes(raw)
            output = root / "pass-manual-prepared"
            prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path,
                hashlib.sha256(plan_raw).hexdigest(), root, output)
            batch = json.loads((output / "clone-batch.json").read_text())
            self.assertEqual([row["position"] for row in batch["instances"]], [[0, -100, 0], [0, -310, 0]])
            self.assertEqual([row["layoutIndex"] for row in batch["instances"]], [0, 1])
            self.assertTrue(validate_clone_batch(batch, plan))

    def test_sprite_color_accepts_source_node_with_one_sprite_and_resolves_component(self):
        with tempfile.TemporaryDirectory() as temp:
            root, spec_path, _, plan_path, _, spec, plan = fixture(temp)
            sprite_component = spec["instances"][0]["extraOperations"][0]["sourceId"]
            sprite_node = sprite_component.rsplit("/components/", 1)[0]
            for row in spec["instances"]:
                row["extraOperations"][0]["sourceId"] = sprite_node
            raw = encoded(spec); spec_path.write_bytes(raw)
            output = root / "node-color-prepared"
            prepare_clones(spec_path, hashlib.sha256(raw).hexdigest(), plan_path,
                hashlib.sha256(plan_path.read_bytes()).hexdigest(), root, output)
            batch = json.loads((output / "clone-batch.json").read_text())
            color = batch["instances"][0]["extraOperations"][0]
            self.assertEqual(color["sourceId"], sprite_node)
            self.assertEqual(color["targetKind"], "node")
            self.assertEqual(color["targetComponentSourceId"], sprite_component)
            self.assertTrue(validate_clone_batch(batch, plan))

    def test_unity_saved_read_uses_post_apply_child_boundary(self):
        source = Path("src/grea/recovery/targets/UnityPreviewClones.cs").read_text()
        read_start = source.index("public static Readback Read(")
        read_body = source[read_start:]
        self.assertIn("Validate(batch,sourceNodes,true)", read_body)
        validate_start = source.index("static void Validate(")
        validate_end = source.index("static void StaticOnly(", validate_start)
        validate_body = source[validate_start:validate_end]
        self.assertIn("if(readingSavedBatch)", validate_body)
        self.assertIn("parent.transform.childCount == batch.template.expectedChildCount", validate_body)
        self.assertIn("parent.transform.childCount == batch.template.initialChildSourceIds.Length", validate_body)
        self.assertIn("} else {", validate_body)

    def test_unity_instantiated_clone_roots_restore_source_name_before_mapping(self):
        source = Path("src/grea/recovery/targets/UnityPreviewClones.cs").read_text()
        self.assertEqual(source.count("clone.name=template.name"), 3)
        self.assertIn("clone.name=template.name;clone.SetActive(false);StaticOnly(clone);", source)

if __name__ == "__main__":
    unittest.main()
