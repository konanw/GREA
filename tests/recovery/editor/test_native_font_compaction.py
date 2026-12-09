"""Lossless atlas preparation and strict native evidence acceptance boundaries."""
from copy import deepcopy
import hashlib
import json
import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from grea.kernel.io import encoded
from grea.recovery.editor.native_font_compaction import (
    FontAtlasCompactionError, prepare, finish,
)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(value) if isinstance(value, dict) else value)
    return sha(path)


class FontAtlasCompactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / "source"
        self.font = "Assets/Game/Content/Fonts/Static.asset"
        self.prefab = "Assets/Game/Content/Prefabs/Panel.prefab"
        for path, value in {
            self.font: b"unchanged native font", self.font + ".meta": b"fileFormatVersion: 2\nguid: " + b"a" * 32 + b"\n",
            self.prefab: b"native source prefab", self.prefab + ".meta": b"guid: " + b"b" * 32 + b"\n",
            "Packages/manifest.json": b'{"dependencies":{}}', "Packages/packages-lock.json": b'{"dependencies":{}}',
            "ProjectSettings/ProjectVersion.txt": b"m_EditorVersion: 6000.6.2f1\n",
        }.items():
            write(self.project / path, value)
        self.atlas = self.root / "generated/atlas.png"
        self.atlas.parent.mkdir()
        image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        image.putpixel((2, 2), (255, 255, 255, 140))
        image.putpixel((3, 2), (13, 14, 15, 0))
        image.save(self.atlas)
        self.metrics_path = self.root / "generated/metrics.json"
        self.metrics = {
            "schema": "grea-recovery-coretext-static-sdf-glyph-metrics/1",
            "atlasOrigin": "top-left", "textureFormat": "RGBA32-premultiplied-distance-in-alpha",
            "atlasWidth": 32, "atlasHeight": 32, "glyphPadding": 1, "requiredGlyphCount": 1,
            "family": "Fixture Sans", "styleName": "Regular", "postScriptName": "FixtureSans-Regular",
            "fontFileIncluded": False, "fontFileCopiedOrExported": False, "fontFileSha256": "c" * 64,
            "pointSize": 20, "generatorSourceSha256": "d" * 64, "resolutionReceiptSha256": "e" * 64,
            "staticPlanSha256": "f" * 64, "variationAxesCanonical": "{}",
            "glyphs": [{"unicode": 65, "character": "A", "glyphIndex": 7,
                        "rect": {"x": 0, "y": 0, "width": 10, "height": 12},
                        "metrics": {"width": 8, "height": 10, "bearingX": 1, "bearingY": 9, "advance": 9}}],
        }
        self.receipt_path = self.root / "generated/generation.json"
        self.receipt = {
            "schema": "grea-recovery-coretext-static-sdf-generation-receipt/1", "status": "generated",
            "fontFileIncluded": False, "fontFileCopiedOrExported": False, "glyphCount": 1,
            "atlasPath": str(self.atlas), "atlasSha256": sha(self.atlas),
            "metricsPath": str(self.metrics_path), "generatorSourceSha256": "d" * 64,
            "resolutionReceiptSha256": "e" * 64, "planSha256": "f" * 64,
        }
        self.request = {
            "schema": "grea-recovery-font-atlas-compaction/1", "projectRoot": str(self.project),
            "files": [], "font": {"assetPath": self.font, "guid": "a" * 32},
            "generationReceipt": {}, "target": {"width": 32, "height": 16},
            "prefabs": [self.prefab], "renderSize": {"width": 128, "height": 256},
        }
        self.request_path = self.root / "request.json"
        self.repin()

    def repin(self):
        write(self.metrics_path, self.metrics)
        self.receipt["atlasSha256"] = sha(self.atlas)
        self.receipt["metricsSha256"] = sha(self.metrics_path)
        write(self.receipt_path, self.receipt)
        self.request["generationReceipt"] = {"path": str(self.receipt_path), "sha256": sha(self.receipt_path)}
        self.request["files"] = [dict(path=p.relative_to(self.project).as_posix(), sha256=sha(p), bytes=p.stat().st_size)
                                 for p in sorted(self.project.rglob("*")) if p.is_file()]
        return write(self.request_path, self.request)

    def stage(self):
        return prepare(self.request_path, sha(self.request_path), self.root / "stage")

    def reject(self):
        with self.assertRaises(FontAtlasCompactionError):
            self.stage()
        self.assertFalse((self.root / "stage").exists())

    def test_crop_preserves_all_channels_metrics_and_source_files(self):
        before = {p: sha(p) for p in self.root.rglob("*") if p.is_file()}
        result = self.stage()
        self.assertEqual("not_run", result["nativeReadback"])
        self.assertEqual(1, result["glyphCount"])
        self.assertEqual([], result["newGlyphs"])
        self.assertEqual([], result["removedGlyphs"])
        self.assertEqual({"maxChannelDelta": 0, "maxDifferentPixels": 0}, result["renderComparison"])
        self.assertTrue(all(sha(p) == digest for p, digest in before.items()))
        self.assertEqual(self.metrics_path.read_bytes(), (self.root / "stage/Inputs/original-metrics.json").read_bytes())
        with Image.open(self.atlas) as base, Image.open(self.root / "stage/Inputs/cropped-atlas.png") as cropped:
            self.assertEqual((32, 16), cropped.size)
            self.assertEqual(base.crop((0, 0, 32, 16)).tobytes(), cropped.tobytes())
            self.assertEqual((13, 14, 15, 0), cropped.getpixel((3, 2)))
        request = json.loads((self.root / "stage/native-request.json").read_text())
        self.assertEqual(4, len(request["helperFiles"]))
        self.assertEqual(sha(self.project / self.prefab), sha(Path(result["projectRoot"]) / self.prefab))
        self.assertTrue((Path(result["projectRoot"]) / "Assets/GreaFontAtlasCompaction/Editor/UnityFontAtlasCompaction.cs").exists())

    def test_nonzero_transparent_rgb_outside_crop_is_rejected(self):
        with Image.open(self.atlas) as original:
            image = original.copy()
        image.putpixel((0, 31), (1, 0, 0, 0)); image.save(self.atlas)
        self.repin(); self.reject()

    def test_nonzero_alpha_outside_crop_is_rejected(self):
        with Image.open(self.atlas) as original:
            image = original.copy()
        image.putpixel((0, 31), (0, 0, 0, 1)); image.save(self.atlas)
        self.repin(); self.reject()

    def test_crop_cannot_remove_sdf_padding_even_if_transparent(self):
        self.metrics["glyphs"][0]["rect"]["height"] = 17
        self.repin(); self.reject()

    def test_rejects_resample_noop_nonpower_and_upsizing(self):
        for target in ({"width": 32, "height": 32}, {"width": 64, "height": 16},
                       {"width": 32, "height": 15}, {"width": True, "height": 16}):
            with self.subTest(target=target):
                self.request["target"] = target
                self.repin(); self.reject()

    def test_changed_generation_provenance_is_rejected(self):
        self.receipt["generatorSourceSha256"] = "0" * 64
        self.repin(); self.reject()

    def test_changed_png_pin_is_rejected(self):
        self.atlas.write_bytes(self.atlas.read_bytes() + b"drift")
        self.reject()

    def test_duplicate_or_invalid_glyph_identity_is_rejected(self):
        self.metrics["glyphs"].append(deepcopy(self.metrics["glyphs"][0]))
        self.metrics["requiredGlyphCount"] = self.receipt["glyphCount"] = 2
        self.repin(); self.reject()

    def test_same_count_but_different_character_is_rejected(self):
        self.metrics["glyphs"][0]["character"] = "B"
        self.repin(); self.reject()

    def test_missing_physical_face_and_exported_font_are_rejected(self):
        for field, value in (("postScriptName", ""), ("fontFileIncluded", True), ("fontFileCopiedOrExported", True)):
            with self.subTest(field=field):
                old = self.metrics[field]; self.metrics[field] = value
                self.repin(); self.reject(); self.metrics[field] = old

    def test_font_guid_mismatch_is_rejected(self):
        self.request["font"]["guid"] = "0" * 32
        self.repin(); self.reject()

    def test_incomplete_inventory_is_rejected(self):
        self.request["files"] = self.request["files"][:-1]
        write(self.request_path, self.request); self.reject()

    def test_unlisted_file_addition_is_rejected(self):
        write(self.project / "Assets/Added.cs", b"unlisted")
        self.reject()

    def test_case_colliding_inventory_is_rejected(self):
        self.request["files"].append(dict(self.request["files"][0]))
        write(self.request_path, self.request); self.reject()

    def test_unknown_request_field_is_rejected(self):
        self.request["substituteFont"] = "Other Sans"
        self.repin(); self.reject()

    def test_render_quantization_requires_small_explicit_integer_bounds(self):
        for policy in ({"maxChannelDelta": 4, "maxDifferentPixels": 1},
                       {"maxChannelDelta": 3, "maxDifferentPixels": 4},
                       {"maxChannelDelta": True, "maxDifferentPixels": 1},
                       {"maxChannelDelta": 3, "maxDifferentPixels": -1},
                       {"maxChannelDelta": 3, "maxDifferentPixels": 1, "ignoreGlyphPixels": True}):
            with self.subTest(policy=policy):
                self.request["renderComparison"] = policy
                self.repin(); self.reject()

    def test_output_cannot_overlap_source_or_existing_stage(self):
        with self.assertRaises(FontAtlasCompactionError):
            prepare(self.request_path, sha(self.request_path), self.project / "new")
        self.stage()
        with self.assertRaises(FontAtlasCompactionError):
            self.stage()

    def test_symlink_cannot_hide_project_member(self):
        link = self.project / "Assets/link"
        link.symlink_to(self.atlas.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.stage()

    def native_fixture(self):
        """Receipt acceptance fixture only; no claim that an Editor has run."""
        result = self.stage(); root = self.root / "stage"
        font = root / "UnityProject" / self.font
        font.write_bytes(b"simulated compact native font")
        baseline = {"schema": self.request["schema"], "status": "applied_pending_reopen",
                    "nativeRequestSha256": result["nativeRequestSha256"], "editorProcessId": 101}
        baseline_sha = write(root / "native-baseline.json", baseline)
        readback = {"schema": self.request["schema"], "status": "verified", "phase": "independent_reopen",
                    "nativeRequestSha256": result["nativeRequestSha256"], "baselineSha256": baseline_sha,
                    "fontPath": self.font, "fontGuid": "a" * 32, "fontSha256After": sha(font),
                    "editorProcessId": 102, "glyphCount": 1, "width": 32, "height": 16}
        readback.update({key: True for key in ("glyphPixelsPreserved", "glyphMetricsPreserved", "nativeUvTransformVerified",
            "fontIdentityPreserved", "fontPropertiesPreserved", "materialPropertiesPreserved", "prefabBytesPreserved", "sameFramePixelsPreserved")})
        readback.update(exactPixels=True, renderComparisonPassed=True, renderDifferences=[])
        policy = self.request.get("renderComparison", {"maxChannelDelta": 0, "maxDifferentPixels": 0})
        image = Image.new("RGBA", (128, 256), (0, 0, 0, 0)); image.putpixel((2, 2), (140, 140, 140, 140))
        digest = hashlib.sha256(image.tobytes()).hexdigest()
        for name in ["glyphs", self.prefab]:
            leaf = hashlib.sha256(name.encode()).hexdigest()[:16] + ".png"
            for phase in ("before", "reopen"):
                path = root / "renders" / phase / leaf; path.parent.mkdir(parents=True, exist_ok=True); image.save(path)
            readback["renderDifferences"].append(dict(name=name, beforePixelsSha256=digest, afterPixelsSha256=digest,
                differentPixels=0, maxChannelDelta=0, pixelCount=128 * 256, maxAllowedChannelDelta=policy["maxChannelDelta"],
                maxAllowedDifferentPixels=policy["maxDifferentPixels"], exactPixels=True, renderComparisonPassed=True))
        write(root / "native-readback.json", readback)
        return result, root, readback

    def finish_fixture(self, result, root):
        return finish(root, result["stageSha256"], root / "native-readback.json", sha(root / "native-readback.json"), self.root / "finished")

    def test_finish_keeps_full_source_inventory_and_excludes_execution_helper(self):
        result, root, _ = self.native_fixture()
        final = self.finish_fixture(result, root)
        self.assertEqual("not_run", final["targetPlayer"])
        self.assertEqual(b"simulated compact native font", (self.root / "finished" / self.font).read_bytes())
        self.assertFalse((self.root / "finished/Assets/GreaFontAtlasCompaction").exists())
        manifest = json.loads((self.root / "finished/manifest.json").read_text())
        self.assertEqual({row["path"] for row in self.request["files"]} | {"font-atlas-compaction.json"},
                         {row["path"] for row in manifest["files"]})
        from grea.kernel.candidate_snapshot import snapshot, verify
        candidate, _, files, _ = snapshot(self.root / "finished")
        verify(candidate, files)

    def test_finish_rejects_incomplete_native_preservation(self):
        result, root, readback = self.native_fixture()
        readback["glyphPixelsPreserved"] = False
        write(root / "native-readback.json", readback)
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)
        self.assertFalse((self.root / "finished").exists())

    def test_finish_rejects_same_editor_process(self):
        result, root, readback = self.native_fixture()
        readback["editorProcessId"] = 101
        write(root / "native-readback.json", readback)
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_finish_rejects_native_baseline_drift(self):
        result, root, _ = self.native_fixture()
        (root / "native-baseline.json").write_text("changed")
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_finish_rejects_nonfont_project_drift(self):
        result, root, _ = self.native_fixture()
        (root / "UnityProject" / self.prefab).write_bytes(b"changed")
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_finish_rejects_undeclared_native_addition(self):
        result, root, _ = self.native_fixture()
        write(root / "UnityProject/Assets/Unplanned.asset", b"added")
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_finish_rejects_modified_native_helper(self):
        result, root, _ = self.native_fixture()
        write(root / "UnityProject/Assets/GreaFontAtlasCompaction/Editor/UnityFontAtlasCompaction.cs", b"changed")
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def changed_render(self, root, readback, *, count, delta):
        row = readback["renderDifferences"][0]
        leaf = hashlib.sha256(row["name"].encode()).hexdigest()[:16] + ".png"
        path = root / "renders/reopen" / leaf
        with Image.open(path) as source: image = source.copy()
        for i in range(count): image.putpixel((i + 2, 3), (delta, delta, delta, delta))
        image.save(path)
        row.update(afterPixelsSha256=hashlib.sha256(image.tobytes()).hexdigest(), differentPixels=count,
                   maxChannelDelta=delta, exactPixels=False)
        readback.update(exactPixels=False, sameFramePixelsPreserved=False)
        write(root / "native-readback.json", readback)

    def test_explicit_quantization_records_nonexact_image_honestly(self):
        self.request["renderComparison"] = {"maxChannelDelta": 3, "maxDifferentPixels": 3}; self.repin()
        result, root, readback = self.native_fixture()
        self.changed_render(root, readback, count=1, delta=3)
        final = self.finish_fixture(result, root)
        self.assertFalse(final["exactPixels"])
        self.assertTrue(final["renderComparisonPassed"])
        report = json.loads((self.root / "finished/font-atlas-compaction.json").read_text())
        self.assertEqual(1, report["renderDifferences"][0]["differentPixels"])

    def test_zero_default_refuses_even_one_low_delta_render_pixel(self):
        result, root, readback = self.native_fixture()
        self.changed_render(root, readback, count=1, delta=1)
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_render_threshold_cannot_hide_larger_channel_error(self):
        self.request["renderComparison"] = {"maxChannelDelta": 3, "maxDifferentPixels": 3}; self.repin()
        result, root, readback = self.native_fixture()
        self.changed_render(root, readback, count=1, delta=4)
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_render_threshold_cannot_hide_larger_changed_area(self):
        self.request["renderComparison"] = {"maxChannelDelta": 3, "maxDifferentPixels": 3}; self.repin()
        result, root, readback = self.native_fixture()
        self.changed_render(root, readback, count=4, delta=1)
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)

    def test_nonexact_render_cannot_claim_exact_pixels(self):
        self.request["renderComparison"] = {"maxChannelDelta": 3, "maxDifferentPixels": 3}; self.repin()
        result, root, readback = self.native_fixture()
        self.changed_render(root, readback, count=1, delta=1)
        readback.update(exactPixels=True, sameFramePixelsPreserved=True)
        write(root / "native-readback.json", readback)
        with self.assertRaises(FontAtlasCompactionError): self.finish_fixture(result, root)


class FontAtlasCompactionCliTests(unittest.TestCase):
    def test_public_catalog_and_legacy_parameters_are_shared(self):
        from grea.commands.catalog import commands
        from grea.compat.recover_cli import parser
        from grea.contracts.command import leaves, parameters
        legacy = {path: leaf for path, _, leaf, _ in leaves(parser())}
        for name in ("prepare-font-atlas-compaction", "finish-font-atlas-compaction"):
            self.assertEqual(parameters(commands()["asset", name].parser), parameters(legacy[(name,)]))

    def test_preparation_cli_preserves_not_run_status(self):
        from grea.compat.recover_cli import main
        output = io.StringIO()
        with patch("grea.recovery.editor.native_font_compaction.prepare", return_value={"status": "prepared", "nativeReadback": "not_run"}) as call, contextlib.redirect_stdout(output):
            code = main(["prepare-font-atlas-compaction", "--request", "request.json", "--expected-request", "a" * 64, "--out", "fresh"])
        self.assertEqual(0, code)
        self.assertEqual("not_run", json.loads(output.getvalue())["nativeReadback"])
        call.assert_called_once_with("request.json", "a" * 64, "fresh")


if __name__ == "__main__":
    unittest.main()
