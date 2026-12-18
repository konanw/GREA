"""The gate on web builds made by a real Unity Editor, with pictures drawn here: one original left in each form.
While the reader does not know the file format of the supported Editor, the same builds prove that nothing passes unread.
Runs only with GREA_RUN_UNITY_PLAYER_TESTS=1 and the supported Editor with its WebGL module; it builds twice, which takes
about two minutes."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from grea.features.workflow.editors import find_editor
from grea.kernel.unity_version import UNITY_EDITOR
from grea.recovery.unity.unity_source_formats import MAX_BUNDLE_FORMAT, container_facts

from . import samples

ROOT = Path(__file__).resolve().parents[3]
EDITOR = find_editor() if os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") == "1" else None
KEPT = [f"Assets/Art/{form}/{form.lower()}_1.png" for form in samples.FORMS]


def grea(*argv):
    process = subprocess.run([sys.executable, "-m", "grea.cli", *map(str, argv)], capture_output=True, text=True, encoding="utf-8",
                             env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1"), timeout=3600)
    receipt = json.loads(process.stdout)
    return receipt["result"], process.returncode, receipt


@unittest.skipUnless(EDITOR, "needs GREA_RUN_UNITY_PLAYER_TESTS=1 and the Unity Editor")
class RealBuild(unittest.TestCase):
    def build(self, output, *options):
        result, code, receipt = grea("build", "release-build", "--project", self.project, "--platform", "web", "--output", output, *options)
        self.assertEqual(code, 0, receipt)
        return result

    def replaced(self, temp):
        """Build again without any original, from the first build's Library: only the changed pictures are imported."""
        shutil.move(temp / "left/workspace/Library", self.project / "Library")
        samples.redraw(self.project)
        self.build(temp / "new", "--reuse-library")

    def test_every_form_of_a_forgotten_original_is_found_and_new_art_passes(self):
        temp = Path(os.environ.get("GREA_ART_TEST_DIR") or tempfile.mkdtemp()).resolve()
        if "GREA_ART_TEST_DIR" not in os.environ:
            self.addCleanup(shutil.rmtree, temp)
        self.project = samples.unity_project(temp / "project", UNITY_EDITOR)
        self.assertEqual(grea("art", "inventory", "--project", self.project, "--output", temp / "inventory")[1], 0)
        result, code, _ = grea("art", "library", "--inventory", temp / "inventory", "--output", temp / "library")
        self.assertEqual((code, result["originals"]), (0, 15))
        samples.redraw(self.project, KEPT)
        self.build(temp / "left")
        for purpose in ("release", "daily"):
            result, code, receipt = grea("build", "release-art", "--build", temp / "left", "--library", temp / "library", "--purpose", purpose)
            self.assertEqual((code, result["verdict"]), (1, "residue"), receipt)
        report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
        found = {path: row for row in report["residue"] for path in row["originalPaths"]}
        facts = container_facts((temp / "left/workspace/ServerData/remote").read_bytes()[:256])
        self.assertEqual(facts["unityRevision"], UNITY_EDITOR)
        readable = facts["bundleFormat"] <= MAX_BUNDLE_FORMAT
        self.assertEqual(sorted(found), sorted(KEPT if readable else [path for path in KEPT if "/Remote/" not in path]))
        self.assertEqual(report["review"], [])
        if not readable:  # Unity's own list still names what it packed into the player; a bundle has no such list
            self.assertLessEqual({"Build/player.data/data.unity3d", "ServerData/remote"}, {row["file"] for row in report["notChecked"]})
            for path, row in found.items():
                self.assertTrue(any(place["sources"] == [path] and place["scenes"] == [samples.SCENE] for place in row["places"]), row)
            self.replaced(temp)
            for purpose in ("release", "daily"):
                result, code, receipt = grea("build", "release-art", "--build", temp / "new", "--library", temp / "library", "--purpose", purpose)
                self.assertEqual((code, result["verdict"], result["residue"]), (3, "not_checked", []), receipt)
            return
        self.assertEqual(report["notChecked"], [])
        for path, row in found.items():
            form = Path(path).parent.name
            seen = [place for place in row["places"] if "picture" in place]
            # The picture inside the build is recognised by itself, not only through the project file it came from.
            self.assertTrue(seen, path)
            self.assertIn("pixels" if form == "Plain" else "likeness", row["foundBy"], path)
            if form == "Remote":
                self.assertTrue(seen[0]["file"].startswith("ServerData/remote/"), seen)
                self.assertEqual(seen[0]["loadPath"].lower(), path.lower())
            else:
                self.assertIn("file", row["foundBy"], path)
                self.assertTrue(any(place.get("sources") == [path] and place.get("scenes") == [samples.SCENE] for place in row["places"]), row)
        self.assertEqual([place["atlas"] for place in found["Assets/Art/Atlas/atlas_1.png"]["places"] if "atlas" in place], ["Pack"])
        small = [place["size"] for place in found["Assets/Art/Small/small_1.png"]["places"] if "size" in place]
        self.assertEqual(small, [[64, 51]])
        self.replaced(temp)
        result, code, receipt = grea("build", "release-art", "--build", temp / "new", "--library", temp / "library", "--purpose", "release")
        self.assertEqual((code, result["verdict"]), (0, "clean"), receipt)


if __name__ == "__main__":
    unittest.main()
