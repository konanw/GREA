import json
import os
import re
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw

from grea.contracts.interface_packages import COMPARISON_DOCUMENT
from grea.kernel.errors import DevelopmentError
from grea.recovery.fairygui import compare
from grea.recovery.fairygui.find import Source
from tests.recovery import fairygui_sample as sample
from tests.recovery.test_fairygui_convert import Folder, cli

BACK = (89, 115, 140)


def stand_in(folder, broken=False):
    """Files with the names of the official runtime and only the lines that get changed. It cannot draw anything."""
    for name in ("Resources/Shaders", "Scripts/UI", "Scripts/Core"):
        (folder / "Assets" / name).mkdir(parents=True)
    for name, changes in compare.CLOCKWISE.items():
        text = "".join(f"before\n{old}\nafter\n" for old, _ in changes[broken:])
        # The files of the runtime have a byte order mark and Windows line ends.
        (folder / "Assets" / name).write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode())
    return folder


def refused(test, code, operation, *arguments):
    with test.assertRaises(DevelopmentError) as caught:
        operation(*arguments)
    test.assertEqual((caught.exception.code, caught.exception.status), (code, "blocked"))
    return str(caught.exception.as_dict())


class RuntimeTests(Folder):
    def test_the_runtime_has_to_be_given(self):
        self.assertIn(compare.RUNTIME_HOME, refused(self, "FAIRYGUI_RUNTIME", compare.find_runtime, None))
        refused(self, "FAIRYGUI_RUNTIME", compare.find_runtime, self.folder)
        root = stand_in(self.folder / "runtime")
        self.assertEqual((compare.find_runtime(root), compare.find_runtime(root / "Assets")), (root / "Assets", root / "Assets"))

    def test_only_a_clockwise_source_changes_the_runtime(self):
        for clockwise in (False, True):
            project = self.folder / f"project{clockwise}"
            (project / "Packages").mkdir(parents=True)
            (project / "Packages/manifest.json").write_text('{"dependencies": {"com.unity.ugui": "1"}}', encoding="utf-8")
            compare.place_runtime(stand_in(self.folder / f"runtime{clockwise}") / "Assets", project, clockwise)
            for name, changes in compare.CLOCKWISE.items():
                text = (project / compare.RUNTIME / name).read_text(encoding="utf-8-sig").replace("\r\n", "\n")
                for old, new in changes:
                    self.assertEqual(new in text, clockwise)
                    self.assertEqual(old in text.replace(new, ""), not clockwise)
            self.assertIn("com.unity.modules.physics2d", json.loads((project / "Packages/manifest.json").read_text(encoding="utf-8"))["dependencies"])

    def test_an_unknown_version_is_refused_and_not_used_unchanged(self):
        runtime = stand_in(self.folder / "runtime", broken=True)
        text = (runtime / "Assets/Scripts/Core/NTexture.cs").read_text(encoding="utf-8-sig")
        refused(self, "FAIRYGUI_RUNTIME_VERSION", compare.turned_clockwise, text, "Scripts/Core/NTexture.cs")


class PrepareTests(Folder):
    def ready(self, clockwise=False, package=None):
        source = sample.write(self.folder / "source", clockwise)
        project = self.folder / "Project"
        self.assertEqual(cli("source", "convert-fairygui", "--source", source, "--output", project, *(["--package", package] if package else []))[1]["native"], "not_run")
        return Source(source), project, stand_in(self.folder / "runtime") / "Assets"

    def test_the_job(self):
        source, project, runtime = self.ready()
        views, skipped, clockwise = compare.prepare(source, project, runtime)
        self.assertEqual((len(views), skipped, clockwise), (10, [], False))
        work = project / compare.FOLDER
        self.assertEqual(sorted(path.relative_to(work / "packages").as_posix() for path in (work / "packages").rglob("*") if path.is_file()),
                         ["smplmain.bytes", "smplmain/atlas0.png", "smplshrd.bytes", "smplshrd/atlas0.png"])
        job = json.loads((work / "job.json").read_text(encoding="utf-8"))
        self.assertEqual((len(job["views"]), job["fonts"][0]["name"], "PingFang SC" in job["fonts"][0]["families"]), (10, "", True))
        self.assertTrue((project / compare.RUNNER).is_file())

    def test_a_chosen_package_brings_what_it_uses(self):
        source, project, runtime = self.ready()
        views, _, _ = compare.prepare(source, project, runtime, {"smplmain"})
        self.assertEqual({view["package"] for view in views}, {"Sample"})
        self.assertTrue((project / compare.FOLDER / "packages/smplshrd.bytes").is_file())

    def test_pictures_turned_clockwise(self):
        source, project, runtime = self.ready(clockwise=True)
        self.assertTrue(compare.prepare(source, project, runtime)[2])
        self.assertIn("uvRect.xMax", (project / compare.RUNTIME / "Scripts/Core/NGraphics.cs").read_text(encoding="utf-8"))
        # The conversion itself puts the picture upright from either direction.
        with Image.open(project / "Assets/Game/Content/Images/UI/Sample/star.png") as star:
            self.assertEqual((star.size, star.getpixel((1, 1))), ((40, 24), (208, 32, 32, 255)))

    def test_both_directions_at_once_are_refused(self):
        found = Source(sample.write(self.folder / "a")).packages["smplmain"], Source(sample.write(self.folder / "b", clockwise=True)).packages["smplmain"]
        self.assertIn("--package", refused(self, "FAIRYGUI_MIXED_ATLASES", compare.direction, dict(enumerate(found))))

    def test_early_packages_cannot_be_drawn(self):
        source = sample.write_early(self.folder / "source")
        project = self.folder / "Project"
        cli("source", "convert-fairygui", "--source", source, "--output", project)
        self.assertIn("XML", refused(self, "FAIRYGUI_NOTHING_TO_COMPARE", compare.prepare, Source(source), project, stand_in(self.folder / "runtime") / "Assets"))


class MeasureTests(Folder):
    def picture(self, name, box=None, color="#ffffff", size=(100, 80)):
        image = Image.new("RGB", size, BACK)
        if box:
            ImageDraw.Draw(image).rectangle(box, color)
        image.save(self.folder / "pictures" / f"{name}.png")

    def row(self, view, **more):
        value = dict(view=view, width=40, height=20, controller=-1, page=-1, size="own", controllerName="", pageName="", error="", cropped=False)
        value.update(more)
        value["id"] = f"{view:05d}-{value['size']}" + ("" if value["controller"] < 0 else f"-{value['controller']}-{value['page']}")
        return value

    def setUp(self):
        super().setUp()
        (self.folder / "pictures").mkdir()
        self.picture("background", size=(4, 4))
        self.views = [dict(source=f"ui://x{index}", package="P", component=name, prefab=f"{name}.prefab") for index, name in enumerate(("Same", "Moved", "Lost", "Nothing", "界面"))]
        box = (10, 10, 49, 29)
        for index, (left, right) in enumerate(((box, box), (box, (20, 10, 59, 29)), (box, None), (None, None), (box, box))):
            self.picture(f"{index:05d}-own-source", left)
            self.picture(f"{index:05d}-own-converted", right)
        # A faint difference, such as a smoothed edge, does not count.
        self.picture("00000-own-converted", box, "#e0e0e0")
        self.picture("00004-own-1-2-source", box)
        self.picture("00004-own-1-2-converted", box, "#ff0000")
        rows = [*(self.row(index) for index in range(5)), self.row(4, controller=1, page=2, controllerName="tab", pageName="gift"), dict(self.row(1, size="stretched"), error="InvalidOperationException: x")]
        (self.folder / "rows.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + '\n{"view": 3, "wid', encoding="utf-8")

    def test_the_largest_difference_comes_first(self):
        rows, failed = compare.measure(self.folder, self.views)
        self.assertEqual([(row["component"], row["share"]) for row in rows], [("Lost", 1), ("界面", 1), ("Moved", .4), ("Same", 0), ("界面", 0), ("Nothing", None)])
        self.assertEqual(rows[1]["state"], dict(controller="tab", page="gift"))
        self.assertEqual((failed[0]["component"], failed[0]["size"]), ("Moved", "stretched"))
        numbers = compare.summary(rows)
        self.assertEqual((numbers["own"]["pictures"], numbers["own"]["below1Percent"], numbers["pages"]["pictures"], numbers["stretched"]), (4, 2, 1, dict(pictures=0)))

    def test_the_sheet_shows_pairs_in_order(self):
        rows, _ = compare.measure(self.folder, self.views)
        compare.contact_sheet(self.folder, rows[:3], self.folder / "sheet.png")
        with Image.open(self.folder / "sheet.png") as sheet:
            self.assertEqual((sheet.size, sheet.getpixel((20, 18 + 15)), sheet.getpixel((106 + 20, 18 + 15))), ((1500, 98), (255, 255, 255), BACK))


class CommandTests(Folder):
    def test_refusals_name_what_is_missing(self):
        import contextlib
        import io

        from grea.commands.interface import route

        source = sample.write(self.folder / "source")

        def tried(*more):
            with contextlib.redirect_stderr(io.StringIO()) as said, contextlib.redirect_stdout(io.StringIO()) as shown:
                code = route(["source", "compare-fairygui", "--source", str(source), "--project", str(source), "--output", str(self.folder / "out"), *more])
            self.assertFalse((self.folder / "out").exists())
            return code, re.search(r"FAIRYGUI_\w+", said.getvalue() + shown.getvalue())[0]

        self.assertEqual(tried(), (3, "FAIRYGUI_RUNTIME"))
        self.assertEqual(tried("--runtime", str(stand_in(self.folder / "runtime"))), (3, "FAIRYGUI_PROJECT"))


@unittest.skipUnless(os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") == "1" and os.environ.get("GREA_FAIRYGUI_RUNTIME"),
                     "Set GREA_RUN_UNITY_PLAYER_TESTS=1 and GREA_FAIRYGUI_RUNTIME=<copy of FairyGUI-unity> to draw the sample with the real runtime")
class UnityTests(Folder):
    def compared(self, clockwise):
        from grea.features.workflow.editors import find_editor

        source, project, output = sample.write(self.folder / "source", clockwise), self.folder / "Project", self.folder / "out"
        self.assertEqual(cli("source", "convert-fairygui", "--source", source, "--output", project, "--unity-editor", find_editor())[0], 0)
        before = sorted(path.relative_to(project).as_posix() for path in (project / "Assets").rglob("*"))
        code, result = cli("source", "compare-fairygui", "--source", source, "--project", project, "--runtime", os.environ["GREA_FAIRYGUI_RUNTIME"], "--output", output)
        self.assertEqual((code, result["status"], result["counts"]["drawn"], result["runtime"]["turnedClockwise"]), (0, "ok", 10, clockwise), result)
        document = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
        Draft202012Validator(COMPARISON_DOCUMENT).validate(document)
        self.assertEqual(sorted(path.relative_to(project).as_posix() for path in (project / "Assets").rglob("*")), before)
        self.assertFalse((output / "project").exists())
        return document

    def test_the_sample_looks_alike(self):
        document = self.compared(False)
        self.assertLess(document["summary"]["own"]["largest"], .03, document["rows"][:3])
        self.assertEqual(document["summary"]["pages"]["pictures"], 1)

    def test_pictures_turned_clockwise_look_alike(self):
        # A star squashed by the runtime alone makes 5 percent of a row.
        document = self.compared(True)
        self.assertLess(document["summary"]["own"]["largest"], .03, document["rows"][:3])


if __name__ == "__main__":
    unittest.main()
