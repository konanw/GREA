import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from PIL import Image

from grea.commands.interface import route
from grea.contracts.interface_packages import CONVERSION_DOCUMENT, PACKAGES_DOCUMENT
from grea.recovery.fairygui.find import Source, listing, long_uuid
from grea.recovery.fairygui.plan import GAPS, Builder, planned, summary
from tests.recovery import fairygui_sample as sample
from tests.recovery.fairygui_package import component, package, thing


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    return code, json.loads(output.getvalue())["result"]


class Folder(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()


class FindTests(Folder):
    def pictures(self, root):
        """Which atlas files were found, by package name."""
        return {found.package.name: {name: path and path.relative_to(root).as_posix() for name, path in found.files.items()} for found in Source(root).packages.values()}

    def test_files_beside_the_package(self):
        sample.write(self.folder)
        self.assertEqual(self.pictures(self.folder), dict(Sample=dict(atlas0="res/ui/Sample_atlas0.png"), Shared=dict(atlas0="res/ui/Shared_atlas0.png")))
        document = listing(Source(self.folder))
        Draft202012Validator(PACKAGES_DOCUMENT).validate(document)
        self.assertEqual((document["status"], document["counts"]["components"], document["counts"]["atlasesFound"]), ("ok", 10, 2))

    def test_a_cache_that_renamed_its_files(self):
        main, _, atlas, _ = sample.packages()
        cache = self.folder / "cache"
        cache.mkdir()
        (cache / "17a_01").write_bytes(main)
        atlas.save(cache / "17a_02", "PNG")
        index = {"used": 5, "assets/ui/Sample.bin": dict(md5="17a_01", size=1), "assets/ui/Sample_atlas0.zip": dict(md5="17a_02", size=2)}
        (cache / "files.txt").write_text(json.dumps(index), encoding="utf-8", newline="\n")
        self.assertEqual(self.pictures(self.folder), dict(Sample=dict(atlas0="cache/17a_02")))

    def test_a_cocos_bundle(self):
        main, _, atlas, _ = sample.packages()
        short, uuids = ["fcmR3XADNLgJ1ByKhqcC5Z", "06t/Nh6wJF76G3ATJ6Vf/z@6c48a"], ["fc991dd7-0033-4b80-9d41-c8a86a702e59", "06b7f361-eb02-45ef-a1b7-01327a55fff3"]
        self.assertEqual([long_uuid(value) for value in short], uuids)
        for uuid, suffix in zip(uuids, (".bin", ".png")):
            (self.folder / "ui/native" / uuid[:2]).mkdir(parents=True)
            target = self.folder / "ui/native" / uuid[:2] / (uuid + suffix)
            target.write_bytes(main) if suffix == ".bin" else atlas.save(target)
        (self.folder / "ui/config.json").write_text(json.dumps(dict(uuids=short, paths={"0": ["Sample", 0, 1], "1": ["Sample_atlas0/texture", 1, 1]}, nativeBase="native")), encoding="utf-8", newline="\n")
        self.assertEqual(self.pictures(self.folder), dict(Sample=dict(atlas0=f"ui/native/06/{uuids[1]}.png")))

    def test_missing_files_and_packages_are_listed(self):
        main, *_ = sample.packages()
        (self.folder / "Sample.bin").write_bytes(main)
        (self.folder / "copy.bin").write_bytes(main)
        (self.folder / "damaged.bin").write_bytes(main[:200])
        document = listing(Source(self.folder))
        self.assertEqual((document["status"], document["counts"]["missingPackages"], document["packages"][0]["atlases"][0]["found"]), ("partial", 1, False))
        self.assertEqual(sorted(row["item"] for row in document["packages"][0]["missingItems"]), ["btn0", "tab0"])
        self.assertEqual((len(document["duplicates"]), document["unreadable"][0]["file"]), (1, "damaged.bin"))

    def test_a_picture_beyond_its_atlas_is_a_gap(self):
        root = sample.write(self.folder)
        with Image.open(root / "res/ui/Sample_atlas0.png") as atlas:
            cut = atlas.crop((0, 0, 90, 128))
        cut.save(root / "res/ui/Sample_atlas0.png")  # another file than the package was published with
        source = Source(root)
        found = next(row for row in source.packages.values() if row.package.name == "Sample")
        item = next(iter(found.package.by_id.values()))
        found.package.by_id["atlas0"] = dict(found.package.by_id.get("atlas0", item), size=[90, 128])
        builder = Builder(source)
        shown = {name: builder.piece(found, name) for name in found.package.sprites}
        beyond = {name for name, row in found.package.sprites.items() if row["rect"][0] + row["rect"][2] > 90}
        self.assertTrue(beyond)
        self.assertEqual({name for name, row in shown.items() if row is None}, beyond)


class PlanTests(Folder):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            cls.builder, cls.plan = planned(Source(sample.write(Path(folder).resolve())))
        cls.prefabs = {prefab["name"]: prefab for prefab in cls.plan["prefabs"]}

    def node(self, prefab, name):
        return next(node for node in self.prefabs[prefab]["nodes"] if node["name"] == name)

    def one(self, objects, size=(200, 100), **value):
        """Plan a single component."""
        (self.folder / "One.bin").write_bytes(package([component("c", size, objects, name="One", **value)], name="One"))
        builder, plan = planned(Source(self.folder))
        return builder, plan["prefabs"][0]

    def test_nested_prefabs_come_first(self):
        order = [prefab["path"] for prefab in self.plan["prefabs"]]
        for prefab in self.plan["prefabs"]:
            for node in prefab["nodes"]:
                if node["prefab"]:
                    self.assertLess(order.index(node["prefab"]), order.index(prefab["path"]))
        self.assertIn("Assets/Game/Content/Prefabs/UI/Sample/MainWindow.prefab", order)
        self.assertEqual(self.builder.gaps, [])

    def test_places_and_anchors(self):
        self.assertEqual(self.node("MainWindow", "Frame")["rect"], dict(anchorMin=[0, 0], anchorMax=[1, 1], pivot=[0, 1], position=[0, 0], size=[0, 0]))
        ok = self.node("MainWindow", "Ok")["rect"]
        self.assertEqual((ok["anchorMin"], ok["anchorMax"], ok["size"]), ([1, 1], [1, 1], [120, 40]))
        # The button scales when pressed, so it turns and scales around its middle.
        self.assertEqual((ok["pivot"], ok["position"]), ([.5, .5], [-100, -240]))

    def test_pictures(self):
        rows = {row["path"].rsplit("/", 1)[-1]: row for row in self.plan["sprites"]}
        self.assertEqual(rows["panel.png"]["border"], [16, 16, 16, 16])
        self.assertEqual(rows["star_flip_h.png"]["flip"], "horizontal")
        self.assertEqual(self.node("MainWindow", "Frame")["image"][0]["type"], "sliced")
        badge = self.node("MainWindow", "Picture")
        self.assertEqual((badge["rect"]["anchorMin"], badge["rect"]["size"], badge["slot"][0]["fit"]), ([1, 1], [40, 24], "none"))

    def test_states(self):
        window = self.prefabs["MainWindow"]
        self.assertEqual(window["groups"], [dict(name="tab", pages=["first", "second"], page=0)])
        names = [node["name"] for node in window["nodes"]]
        rule = window["rules"][0]
        self.assertEqual((names[rule["node"]], rule["firstPages"], rule["second"]), ("Note", [False, True], -1))
        values = {row["kind"]: row for row in window["values"]}
        self.assertEqual(values["xy"]["numbers"], [240, -330, 310, -330])
        self.assertEqual(values["color"]["colors"], ["#ffffffff", "#ff8080ff"])
        self.assertEqual([(names[row["node"]], row["page"]) for row in window["toggles"]], [("First", 0), ("Second", 1)])

    def test_instances_show_their_own_texts(self):
        changes = self.prefabs["MainWindow"]["changes"]
        names = [node["name"] for node in self.prefabs["MainWindow"]["nodes"]]
        said = {(names[change["node"]], change["kind"]): change for change in changes}
        self.assertEqual((said["Ok", "text"]["text"], said["Ok", "text"]["way"], said["Ok", "color"]["color"]), ("Start", [2], "#ffff00ff"))
        self.assertEqual(said["Life", "bar"]["numbers"], [0, 120, 30])
        self.assertEqual(said["Bubble", "text"]["text"], "a longer sentence")
        rows = [change["text"] for change in changes if names[change["node"]].startswith("Row") and change["kind"] == "text"]
        self.assertEqual(rows, ["one", "two", "three", "four"])

    def test_lists_and_bars(self):
        rows = self.node("MainWindow", "Rows")
        self.assertEqual((rows["scroll"][0]["vertical"], rows["scroll"][0]["elastic"], rows["items"][0]["prefab"].endswith("Row.prefab")), (True, False, True))
        bar = self.prefabs["Bar"]
        area, fill = self.node("Bar", "BarArea"), self.node("Bar", "Bar2") if any(node["name"] == "Bar2" for node in bar["nodes"]) else bar["nodes"][bar["nodes"][0]["bar"][0]["fill"]]
        self.assertEqual((area["rect"]["anchorMin"], area["rect"]["anchorMax"], area["rect"]["size"]), ([0, 1], [1, 1], [-4, 20]))
        self.assertEqual((fill["rect"]["anchorMin"], fill["rect"]["anchorMax"], fill["rect"]["size"]), ([0, 0], [1, 1], [0, 0]))
        slider = self.prefabs["VolumeSlider"]
        handle = slider["nodes"][slider["nodes"][0]["bar"][0]["handle"]]
        self.assertEqual((handle["name"], slider["nodes"][handle["parent"]]["name"], handle["rect"]["anchorMin"][0]), ("Grip", "HandleArea", 1))

    def test_masks(self):
        spot = self.prefabs["RoundSpot"]["nodes"]
        shape = next(index for index, node in enumerate(spot) if node.get("mask") == "shape")
        self.assertEqual([spot[node["parent"]]["name"] for node in spot if "image" in node], ["Masked", "Masked"])
        self.assertEqual(spot[next(index for index, node in enumerate(spot) if node["name"] == "Masked")]["parent"], shape)
        veil = self.prefabs["DarkVeil"]["nodes"]
        self.assertEqual([node.get("mask") for node in veil], [None, "frame", "hole", None])

    def test_animations(self):
        motions = {motion["name"]: motion for motion in self.prefabs["MainWindow"]["motions"]}
        names = [node["name"] for node in self.prefabs["MainWindow"]["nodes"]]
        opened = {(names[curve["node"]], curve["property"], curve["part"]): curve["keys"] for curve in motions["open"]["curves"]}
        self.assertEqual((motions["open"]["auto"], motions["open"]["loop"], motions["turn"]["loop"], motions["turn"]["length"]), (True, False, True, 2))
        # The window itself moves through an inner node, so that an instance stays where it was put.
        self.assertEqual(opened["Body", "position", 1][1::4][-1], 0)
        self.assertEqual(opened["Star", "scale", 0][1::4], [0, 1])
        clip = self.plan["clips"][0]
        self.assertEqual(([frame["time"] for frame in clip["frames"]], clip["length"]), ([0, .1, .2], .3))

    def test_fonts(self):
        font = self.plan["pictureFonts"][0]
        self.assertEqual(([glyph["advance"] for glyph in font["glyphs"]], font["ascent"], font["blank"]), ([15, 15], 20, "".join(sorted(set(font["blank"])))))
        self.assertEqual(self.node("MainWindow", "Heading")["text"][0]["material"], self.plan["materials"][0]["path"])
        self.assertIn("T", self.plan["fonts"][0]["characters"])

    def test_texts_carry_others_along(self):
        followers = self.prefabs["Bubble"]["followers"]
        self.assertEqual([(row["source"], row["target"], row["axis"], row["whole"], row["high"] - row["low"]) for row in followers], [(2, 0, 0, True, 1)])

    def test_gaps_are_reported_with_their_place(self):
        builder, _ = self.one([thing("image", "n0", source=dict(item="nothing")), thing("graph", "n1", size=(5, 5), skew=[10.0, 0.0], blend="add", graph=dict(kind="none"))])
        self.assertEqual(sorted(gap["code"] for gap in builder.gaps), ["blend-mode", "missing-item", "skew"])
        self.assertEqual(summary(builder.gaps)[0]["count"], 1)
        self.assertTrue(all(note.endswith("。") for note in GAPS.values()))

    def test_groups_become_nodes_only_when_they_stay_together(self):
        box = dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#ffffffff")
        together = [thing("graph", "n0", (0, 0), (10, 10), graph=box, group=2), thing("graph", "n1", (20, 0), (10, 10), graph=box, group=2),
                    thing("group", "n2", (0, 0), (30, 10), name="pair", layout="horizontal", columnGap=10, visible=False)]
        _, prefab = self.one(together)
        pair = next(node for node in prefab["nodes"] if node["name"] == "Pair")
        self.assertEqual((pair["flow"], pair["active"]), ([dict(vertical=False, gap=10.0, across=0.0)], False))
        apart = [together[0], thing("graph", "n9", (50, 0), (10, 10), graph=box), dict(together[1], group=3), dict(together[2])]
        apart[0] = dict(apart[0], group=3)
        builder, prefab = self.one(apart)
        self.assertEqual(([gap["code"] for gap in builder.gaps], [node["parent"] for node in prefab["nodes"]]), (["group-not-together"], [-1, 0, 0, 0]))

    def test_a_component_inside_itself_ends(self):
        builder, _ = self.one([thing("component", "n0", source=dict(item="c"))])
        self.assertEqual([gap["code"] for gap in builder.gaps], ["component-loop"])


class CommandTests(Folder):
    def test_inspect_and_convert(self):
        source = sample.write(self.folder / "source")
        code, result = cli("source", "inspect-fairygui", "--source", source, "--output", self.folder / "report")
        self.assertEqual((code, result["status"], result["counts"]["packages"]), (0, "ok", 2))
        project = self.folder / "Project"
        code, result = cli("source", "convert-fairygui", "--source", source, "--output", project)
        self.assertEqual((code, result["native"], result["counts"]["prefabs"], result["gaps"]), (1, "not_run", 10, []))
        Draft202012Validator(CONVERSION_DOCUMENT).validate(json.loads((project / "Analysis/interface-conversion.json").read_text(encoding="utf-8")))
        # The turned picture lies upright again, the trimmed one has its border back.
        images = project / "Assets/Game/Content/Images/UI/Sample"
        with Image.open(images / "star.png") as star, Image.open(images / "dot.png") as dot, Image.open(images / "star_flip_h.png") as back:
            self.assertEqual((star.size, star.getpixel((1, 1)), star.getpixel((38, 22))), ((40, 24), (208, 32, 32, 255), (255, 208, 64, 255)))
            self.assertEqual((dot.size, dot.getpixel((0, 0))[3], dot.getpixel((3, 5)), back.getpixel((38, 1))), ((24, 26), 0, (255, 255, 255, 255), (208, 32, 32, 255)))
        self.assertIn("spriteBorder: {x: 16, y: 16, z: 16, w: 16}", (images / "panel.png.meta").read_text(encoding="utf-8"))
        # No part of the source's runtime goes into the project.
        for path in (project / "Assets/Game/Scripts").rglob("*.cs"):
            self.assertNotIn("fairy", path.read_text(encoding="utf-8").casefold())

    def test_refusals(self):
        source = sample.write(self.folder / "source")
        (empty := self.folder / "empty").mkdir()
        self.assertEqual(cli("source", "inspect-fairygui", "--source", empty, "--output", self.folder / "a")[0], 3)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(route(["source", "convert-fairygui", "--source", str(empty), "--output", str(self.folder / "b")]), 3)
            self.assertEqual(route(["source", "convert-fairygui", "--source", str(source), "--output", str(self.folder / "c"), "--package", "Nothing"]), 3)
        self.assertFalse((self.folder / "c").exists())


@unittest.skipUnless(os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") == "1", "Set GREA_RUN_UNITY_PLAYER_TESTS=1 to build the sample with the real Unity")
class UnityTests(Folder):
    def test_the_sample_is_built_and_behaves(self):
        from grea.features.workflow.editors import find_editor
        from grea.recovery.fairygui.project import _run

        source, project = sample.write(self.folder / "source"), self.folder / "Project"
        code, result = cli("source", "convert-fairygui", "--source", source, "--output", project, "--unity-editor", find_editor())
        self.assertEqual((code, result["status"], result["native"]), (0, "ok", "completed"))
        self.assertEqual((result["unity"]["verification"]["prefabs"], result["unity"]["verification"]["missingReferences"]), (10, 0))
        (project / "Assets/Behaviour").mkdir()
        shutil.copy(Path(__file__).with_name("fairygui_behaviour.cs"), project / "Assets/Behaviour/InterfaceBehaviour.cs")
        _run(find_editor(), project, "InterfaceBehaviourStart.Run", 300)
        rows = [line.split("\t") for line in (project / "Analysis/behaviour.txt").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row for row in rows if row[0] != "ok"], [])
        self.assertGreater(len(rows), 12)


if __name__ == "__main__":
    unittest.main()
