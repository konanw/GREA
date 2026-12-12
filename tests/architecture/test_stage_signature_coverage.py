"""Recovery checkpoint signatures must keep covering every file they covered.

``grea.recovery.signatures.phase_signatures`` silently skips listed files that
no longer exist and globs by directory, so a package move could drop code from
the reuse key and allow a stale checkpoint to be reused.  The recorded list may
grow; a file may leave it only together with a reviewed signature change.
"""

import json
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from grea.recovery import stage_contracts
from grea.recovery.signatures import phase_signatures

RECORDED = Path(__file__).with_name("recovery-signature-files.json")


class StageSignatureCoverageTests(unittest.TestCase):
    def test_recorded_files_remain_signed(self):
        signed = {name for group in phase_signatures().values() for name in group["files"]}
        # Keys are POSIX on every host, so a checkpoint signed on one system matches on another.
        self.assertEqual([name for name in signed if "\\" in name], [])
        recorded = set(json.loads(RECORDED.read_text(encoding="utf-8"))["files"])
        self.assertEqual(sorted(recorded - signed), [])

    def test_recorded_normalize_files_remain_signed_in_normalize(self):
        signed = phase_signatures()["normalize"]["files"]
        recorded = json.loads(RECORDED.read_text(encoding="utf-8"))["normalizeFiles"]
        self.assertEqual(sorted(set(recorded) - signed.keys()), [])

    def test_source_contracts_use_the_same_paths_with_windows_separators(self):
        relative_to = Path.relative_to
        expected = stage_contracts.source_contracts()
        self.assertIn("assets/animation.py", expected["normalize"]["files"])
        with patch.object(Path, "relative_to", lambda path, root: PureWindowsPath(relative_to(path, root))):
            actual = stage_contracts.source_contracts()
        self.assertEqual(actual, expected)

    def test_creator38_runtime_units_are_in_package_signature(self):
        package = phase_signatures()["package"]["files"]
        for name in ("Creator38Exports.js", "Creator38Modules.js", "Creator38Scheduler.js",
                     "Creator38EventTarget.js", "Creator38ValueExports.js", "NativeEulerAnimation.cs"):
            self.assertIn("targets/" + name, package)


class ProjectLayoutContractTests(unittest.TestCase):
    def test_contract_matches_recovery_layout_version(self):
        from grea.contracts.project_layout import VERSION
        from grea.recovery.layout.standard import VERSION as recovery_version

        self.assertEqual(VERSION, recovery_version)


if __name__ == "__main__":
    unittest.main()
