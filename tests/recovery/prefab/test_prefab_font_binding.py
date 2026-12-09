"""Generic Creator system-font resolution; project i18n analyses live in project extensions."""
import hashlib
import sys
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from grea.recovery.prefab.prefab_font_binding import _font_file_face_evidence, resolve_macos_system_font_runs


class PrefabFontBindingTests(unittest.TestCase):





    def test_generic_run_resolver_preserves_each_requested_family(self):
        if sys.platform != "darwin":
            self.skipTest("CoreText target evidence is macOS-only")
        report = resolve_macos_system_font_runs([
            {"id": "label-a", "text": "A", "pointSize": 24, "requestedFamily": "Arial"},
            {"id": "label-b", "text": "B", "pointSize": 24, "requestedFamily": "Helvetica"},
        ])
        self.assertIn(report.status, {"resolved", "partial"})
        self.assertEqual(report.record["requestedFamily"], "per-label")
        self.assertEqual(report.record["requestedFamilies"], ["Arial", "Helvetica"])
        by_id = {row["targetLabelId"]: row for row in report.record["labels"]}
        self.assertEqual(by_id["label-a"]["requestedFamily"], "Arial")
        self.assertEqual(by_id["label-b"]["requestedFamily"], "Helvetica")

    def test_macos_resolver_returns_needs_action_off_target_without_querying(self):
        with patch("grea.recovery.prefab.prefab_font_binding.platform.system", return_value="Linux"):
            report = resolve_macos_system_font_runs([{"id": "x", "text": "测试", "pointSize": 16}])
        self.assertEqual(report.status, "needs_action")
        self.assertIn("only on macOS", report.record["reason"])

    def test_coretext_font_file_evidence_resolves_exact_physical_ttc_face_without_export(self):
        if sys.platform != "darwin":
            self.skipTest("CoreText font file evidence is macOS-only")
        evidence = _font_file_face_evidence(
            "/System/Library/PrivateFrameworks/FontServices.framework/Resources/Reserved/PingFangUI.ttc"
        )
        self.assertEqual(evidence["status"], "inspected")
        self.assertEqual(evidence["container"], "TTC")
        self.assertFalse(evidence["fontBytesCopiedOrExported"])
        exact = [face for face in evidence["faces"] if face.get("postScriptName") == "PingFangSC-Regular"]
        same_family = [face for face in evidence["faces"] if face.get("family") == "PingFang SC"]
        self.assertEqual(exact, [])
        self.assertEqual(same_family, [{
            "faceIndex": 20,
            "family": "PingFang SC",
            "subfamily": "Medium",
            "fullName": "PingFang SC",
            "postScriptName": "PingFangSC-Medium",
        }])


if __name__ == "__main__":
    unittest.main()
