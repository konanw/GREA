"""GREA is project-agnostic and no longer names the repositories it absorbed.

Retired repository names may appear only in frozen history, license texts and
``grea.kernel.legacy_names`` (the single alias table that reads artifacts of
earlier versions).  Game project names may not appear in any tracked file,
frozen reports included: the public tree records evidence under neutral codes.
"""

import re
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

from grea.kernel import legacy_names

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ("validation/", "docs/history/", "licenses/", "src/grea/development/licenses/",
          "src/grea/kernel/legacy_names.py")
OLD = ("bea" + "ver", "mon" + "key")
RETIRED = re.compile(r"(?i)" + "|".join(OLD) + r"(?!patch)")
PROJECTS = re.compile(r"(?i)" + "|".join(("food" + "street", "zom" + "bie", "肥" + "鹅", "僵" + "尸")))


def tracked():
    out = subprocess.run(["git", "-c", "core.quotepath=false", "ls-files"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [name for name in out.splitlines() if name]


class NeutralNameTests(unittest.TestCase):
    def test_current_files_do_not_name_retired_repositories_or_projects(self):
        offenders = []
        for name in tracked():
            path = ROOT / name
            if not path.is_file():
                continue
            if PROJECTS.search(name) or (not name.startswith(FROZEN) and RETIRED.search(name)):
                offenders.append(name + " (path)")
            frozen = name.startswith(FROZEN)
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if PROJECTS.search(line) or (not frozen and RETIRED.search(line)):
                    offenders.append(f"{name}:{number}")
        self.assertEqual(offenders[:20], [])

    def test_project_names_absent_from_frozen_history_paths_too(self):
        self.assertEqual([n for n in tracked() if PROJECTS.search(n)], [])


class LegacyAliasTests(unittest.TestCase):
    def test_legacy_contract_ids_normalize_but_layout_versions_do_not(self):
        doc = {"contract": OLD[0] + "-unity/1", "rows": [{"schema": OLD[1] + "-spine-emission/2"}],
               "projectLayout": OLD[1] + "-project/2.0.0", "note": OLD[0] + " text"}
        self.assertEqual(legacy_names.normalize(doc), {
            "contract": "grea-development-unity/1", "rows": [{"schema": "grea-recovery-spine-emission/2"}],
            "projectLayout": OLD[1] + "-project/2.0.0", "note": OLD[0] + " text"})

    def test_loaders_read_documents_of_earlier_versions(self):
        from grea.kernel.io import load as kernel_load
        from grea.recovery.io import load as recovery_load
        raw = ('{"contract": "' + OLD[0] + '-production/3"}').encode()
        self.assertEqual(kernel_load(raw)["contract"], "grea-development-production/3")
        self.assertEqual(recovery_load(raw)["contract"], "grea-development-production/3")

    def test_identity_salt_keeps_generated_guids_stable(self):
        from grea.recovery.targets.unity import guid
        expected = uuid.uuid5(uuid.NAMESPACE_URL, OLD[1] + "/ns/source-1").hex
        self.assertEqual(guid("ns", "source-1"), expected)
        self.assertEqual(legacy_names.DEFAULT_NAMESPACE, OLD[1] + "-project")

    def test_layout_locates_conversion_scripts_of_earlier_candidates(self):
        from grea.recovery.layout import standard
        self.assertTrue(standard.locate({"projectLayout": standard.VERSION}, "importer").endswith("/GreaRecoveryImporter.cs"))
        self.assertTrue(standard.locate({"projectLayout": "grea-project-layout/2.2.0"}, "importer").endswith(
            "/" + OLD[1].capitalize() + "Importer.cs"))
        self.assertEqual(standard.conversion_dir({"projectLayout": "grea-project-layout/2.2.0"}),
                         "extensions/" + OLD[1] + "-import")

    def test_state_written_by_earlier_versions_is_read_when_current_is_absent(self):
        from grea.development.adoption import STATE, state_relative
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = root / legacy_names.STATE_PATHS[STATE]
            legacy.parent.mkdir(parents=True)
            legacy.write_text("{}")
            self.assertEqual(state_relative(root), legacy_names.STATE_PATHS[STATE])
            (root / STATE).parent.mkdir(parents=True)
            (root / STATE).write_text("{}")
            self.assertEqual(state_relative(root), STATE)

    def test_native_environment_also_exports_legacy_names(self):
        env = legacy_names.with_legacy_environment({"GREA_RECOVERY_NATIVE_EXECUTE": "1", "PATH": "/bin"})
        self.assertEqual(env[OLD[1].upper() + "_NATIVE_EXECUTE"], "1")
        self.assertEqual(env["GREA_RECOVERY_NATIVE_EXECUTE"], "1")

    def test_retired_bridge_tool_ids_explain_the_replacement(self):
        from grea.common import GreaError
        from grea.registry import tool
        with self.assertRaises(GreaError) as caught:
            tool(OLD[0])
        self.assertEqual(caught.exception.code, "RETIRED_TOOL")


if __name__ == "__main__":
    unittest.main()
