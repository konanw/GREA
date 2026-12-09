"""Recovery checkpoint signatures must keep covering every file they covered.

``grea.recovery.signatures.phase_signatures`` silently skips listed files that
no longer exist and globs by directory, so a package move could drop code from
the reuse key and allow a stale checkpoint to be reused.  The recorded list may
grow; a file may leave it only together with a reviewed signature change.
"""

import json
import unittest
from pathlib import Path

from grea.recovery.signatures import phase_signatures

RECORDED = Path(__file__).with_name("recovery-signature-files.json")


class StageSignatureCoverageTests(unittest.TestCase):
    def test_recorded_files_remain_signed(self):
        signed = {name for group in phase_signatures().values() for name in group["files"]}
        recorded = set(json.loads(RECORDED.read_text(encoding="utf-8"))["files"])
        self.assertEqual(sorted(recorded - signed), [])


class ProjectLayoutContractTests(unittest.TestCase):
    def test_contract_matches_recovery_layout_version(self):
        from grea.contracts.project_layout import VERSION
        from grea.recovery.layout.standard import VERSION as recovery_version

        self.assertEqual(VERSION, recovery_version)


if __name__ == "__main__":
    unittest.main()
