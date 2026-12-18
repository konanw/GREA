"""Only grea.kernel.unity_version spells the Unity toolchain GREA targets.

Python code reads ``UNITY_EDITOR``, ``UNITY_LINE``, ``UNITY_PROFILE``, ``UGUI_VERSION`` and ``URP_VERSION`` from
``src/grea/kernel/unity_version.py``.  The few files that still spell the current value are listed, with the
number of occurrences and why, in ``tests/architecture/unity-version-literals.json``:

- ``signature``: recovery checkpoint signature files; they change together in the release that moves the target.
- ``verbatim``: files copied byte for byte into Unity projects (C#, package data), which cannot import Python.
- ``fact``: a statement about one Unity release that stays true whatever GREA targets.

The list may only shrink.  A file that gains an occurrence fails; so does a listed count that no longer matches,
which is what happens to every ``verbatim`` and ``signature`` entry when the target moves and the file is not
updated with it.
"""

import json
import re
import unittest
from pathlib import Path

from grea.kernel.unity_version import UGUI_VERSION, UNITY_EDITOR, UNITY_LINE, URP_VERSION

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/grea"
DEFINITION = SOURCE / "kernel/unity_version.py"
ALLOWLIST = Path(__file__).with_name("unity-version-literals.json")
SIGNATURES = Path(__file__).with_name("recovery-signature-files.json")
TEXT = {".py", ".cs", ".txt", ".json", ".md", ".js", ".ts", ".cjs", ".shader", ".effect", ".swift"}
REASONS = {"signature", "verbatim", "fact"}


def _version(text):
    # A dot may be escaped: a version inside a regular expression is spelled out just the same.
    return r"\\*\.".join(text.split(".")).join((r"(?<![0-9A-Za-z.])", r"(?![0-9A-Za-z]|\\*\.[0-9])"))


EDITOR = re.compile(_version(UNITY_EDITOR) + "|" + _version(UNITY_LINE))
PACKAGES = ((re.compile(r"ugui|tmp|textmesh", re.I), re.compile(_version(UGUI_VERSION))),
            (re.compile(r"universal|urp", re.I), re.compile(_version(URP_VERSION))))


def occurrences(text):
    count = 0
    for line in text.splitlines():
        count += len(EDITOR.findall(line))
        count += sum(len(version.findall(line)) for context, version in PACKAGES if context.search(line))
    return count


def scan():
    found = {}
    for path in sorted(SOURCE.rglob("*")):
        if path == DEFINITION or path.suffix not in TEXT or not path.is_file() or "__pycache__" in path.parts:
            continue
        count = occurrences(path.read_text(encoding="utf-8", errors="replace"))
        if count:
            found[path.relative_to(ROOT).as_posix()] = count
    return found


class UnityVersionLiteralTests(unittest.TestCase):
    def test_an_escaped_version_counts_too(self):
        self.assertEqual(1, occurrences(re.escape(UNITY_EDITOR)))
        self.assertEqual(1, occurrences(UNITY_EDITOR))

    def test_the_ugui_script_table_is_for_the_target(self):
        table = json.loads((SOURCE / "recovery/targets/unity_source/ugui-scripts.json").read_text(encoding="utf-8"))
        # A table for another ugui is ignored by its readers, and every uGUI script reference would stay unresolved.
        self.assertEqual((UNITY_EDITOR, UGUI_VERSION), (table["unityVersion"], table["version"]))

    def test_occurrences_match_the_allowlist(self):
        allowed = json.loads(ALLOWLIST.read_text(encoding="utf-8"))["files"]
        found = scan()
        new = {path: count for path, count in found.items() if path not in allowed}
        self.assertEqual({}, new, "Read the version from grea.kernel.unity_version instead of spelling it")
        changed = {path: dict(listed=entry["count"], found=found.get(path, 0))
                   for path, entry in allowed.items() if found.get(path, 0) != entry["count"]}
        self.assertEqual({}, changed, "Update the file to the current target or lower its count in "
                         + ALLOWLIST.name + " (the list may only shrink)")

    def test_entries_give_a_known_reason(self):
        signatures = json.loads(SIGNATURES.read_text(encoding="utf-8"))
        signed = {"src/grea/recovery/" + path for path in signatures["files"] + signatures["normalizeFiles"]}
        for path, entry in json.loads(ALLOWLIST.read_text(encoding="utf-8"))["files"].items():
            self.assertIn(entry["reason"], REASONS, path)
            self.assertEqual(path in signed, entry["reason"] == "signature", path)
            if entry["reason"] == "signature" or path.endswith(".py"):
                continue
            self.assertNotEqual(".py", Path(path).suffix, path)

    def test_python_entries_are_signature_files_or_facts(self):
        for path, entry in json.loads(ALLOWLIST.read_text(encoding="utf-8"))["files"].items():
            if path.endswith(".py"):
                self.assertIn(entry["reason"], {"signature", "fact"}, path)

    def test_the_definition_is_consistent(self):
        self.assertTrue(UNITY_EDITOR.startswith(UNITY_LINE + "."))
        self.assertRegex(UNITY_EDITOR, r"^6000\.[0-9]+\.[0-9]+f[0-9]+$")
        self.assertRegex(UGUI_VERSION, r"^[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertRegex(URP_VERSION, r"^[0-9]+\.[0-9]+\.[0-9]+$")


if __name__ == "__main__":
    unittest.main()
