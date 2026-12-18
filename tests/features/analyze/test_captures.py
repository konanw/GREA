"""Recording keyframes and their pairing with interface pictures, on self-made pictures and recordings made in the test."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator
from PIL import Image

from grea.contracts.analysis_captures import DECISIONS, DECISIONS_DOCUMENT, KEYFRAMES, KEYFRAMES_DOCUMENT, PAIRS_DOCUMENT
from grea.features.analyze import pairing
from grea.features.analyze.keyframes import auto_crop, decoded_size
from grea.kernel import image_similarity as similar

from . import samples, screens

ENV = {"PYTHONPATH": str(samples.ROOT / "src"), "PYTHONUTF8": "1"}
FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def grea(*argv):
    process = subprocess.run([sys.executable, "-m", "grea.cli", *map(str, argv)], capture_output=True, text=True,
                             encoding="utf-8", env=dict(os.environ, **ENV), timeout=300)
    document = json.loads(process.stdout)
    return document, process.returncode


def save_shots(folder):
    folder.mkdir()
    screens.home().save(folder / "home.png")
    screens.shop().save(folder / "shop.png")
    screens.popup().save(folder / "popup.png")
    for index, picture in enumerate(screens.distractors()):
        picture.save(folder / f"other{index}.png")


def keyframes_by_hand(folder, pictures):
    """A keyframes document whose screens are the given pictures, as video-keyframes would write it."""
    folder.mkdir()
    (folder / "frames").mkdir()
    rows, segments = [], []
    for index, picture in enumerate(pictures):
        name = f"frames/{index:05d}.png"
        picture.save(folder / name)
        rows.append(dict(id=f"S{index + 1:03d}", image=name, firstSeen=float(index), seconds=1.0, segments=[index]))
        segments.append(dict(index=index, recording=0, start=float(index), end=index + 1.0, transition=False,
                             screen=rows[-1]["id"], keyframe=dict(time=index + 0.5, image=name, stability=0.0)))
    document = dict(contract=KEYFRAMES, greaVersion="test", status="ok", generatedUtc="2026-01-01T00:00:00Z",
                    recordings=[dict(name="made.mp4", sha256="0" * 64, bytes=1, offset=0.0, duration=float(len(rows)),
                                     size=[360, 640], crop=[0, 0, 360, 640], cropMethod="none", samples=len(rows))],
                    parameters={}, segments=segments, screens=rows)
    Draft202012Validator(KEYFRAMES_DOCUMENT).validate(document)
    (folder / "keyframes.json").write_text(json.dumps(document), encoding="utf-8")
    return folder / "keyframes.json"


def recorded(picture, size=(400, 760), dim=0.0):
    """``picture`` as a phone recording shows it: letterboxed, rescaled, JPEG-compressed, optionally darker."""
    canvas = Image.new("RGB", size, (0, 0, 0))
    area = picture.convert("RGB").resize((360, 640), Image.Resampling.BILINEAR)
    if dim:
        area = Image.blend(area, Image.new("RGB", area.size, (0, 0, 0)), dim)
    canvas.paste(area, ((size[0] - 360) // 2, (size[1] - 640) // 2))
    with tempfile.TemporaryFile() as handle:
        canvas.save(handle, format="JPEG", quality=60)
        handle.seek(0)
        return Image.open(handle).convert("RGB").crop(((size[0] - 360) // 2, (size[1] - 640) // 2,
                                                       (size[0] + 360) // 2, (size[1] + 640) // 2))


class Similarity(unittest.TestCase):
    def test_measures_rank_alike_pictures_first(self):
        home, shop = screens.home().resize((72, 128)), screens.shop().resize((72, 128))
        self.assertAlmostEqual(similar.ssim(home, home), 1.0, places=4)
        self.assertGreater(similar.ssim(home, similar.shifted(home, 2, 2)), similar.ssim(home, shop))
        self.assertEqual(similar.edge_overlap(home, home), 1.0)
        self.assertGreater(similar.histogram_overlap(similar.colour_histogram(home), similar.colour_histogram(home)), 0.999)
        self.assertLess(similar.hamming(similar.dhash(home), similar.dhash(home)), 1)
        self.assertGreater(similar.hamming(similar.dhash(home), similar.dhash(shop)), 10)

    def test_mask_compares_only_the_window(self):
        window = screens.popup().resize((72, 128))
        mask = similar.mask_of(window, (72, 128))
        self.assertTrue(0.1 < similar.share(mask) < 0.5)
        flat = similar.flatten(window, mask)
        over_home = screens.over(screens.home(), screens.popup()).resize((72, 128))
        over_shop = screens.over(screens.shop(), screens.popup()).resize((72, 128))
        # Behind the window the scenes differ; inside it they are the same.
        self.assertLess(similar.ssim(over_home, over_shop), 0.8)
        self.assertGreater(similar.ssim(over_home, flat, mask), 0.95)
        self.assertGreater(similar.ssim(over_shop, flat, mask), 0.95)

    def test_fit_and_shift_keep_the_size(self):
        wide = Image.new("RGB", (400, 400))
        self.assertEqual(similar.fit(wide, 0.5).size, (200, 400))
        self.assertEqual(similar.shifted(wide, 3, -2).size, (400, 400))
        self.assertEqual(decoded_size(1080, 1920, 540), (540, 960))
        self.assertEqual(decoded_size(1920, 1080, 540), (540, 304))

    def test_auto_crop_drops_plain_bars_only(self):
        pictures = []
        for picture in (screens.home(), screens.shop()):
            canvas = Image.new("RGB", (400, 760), (0, 0, 0))
            canvas.paste(picture.resize((360, 640)), (20, 60))
            pictures.append(canvas)
        self.assertEqual(auto_crop(pictures, 10), (20, 60, 380, 700))
        self.assertEqual(auto_crop([Image.new("RGB", (100, 100))], 10), (0, 0, 100, 100))


class Pairing(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.temp)
        save_shots(self.temp / "shots")
        recorded_screens = [recorded(screens.home()), recorded(screens.shop(7)),
                            recorded(screens.over(screens.shop(40), screens.popup())),
                            recorded(screens.over(screens.home(), screens.popup()), dim=0.05)]
        self.keyframes = keyframes_by_hand(self.temp / "keyframes", recorded_screens)

    def test_each_recorded_screen_finds_its_picture_first(self):
        (self.temp / "out").mkdir()
        document = pairing.pair(self.keyframes, self.temp / "shots", self.temp / "out")
        Draft202012Validator(PAIRS_DOCUMENT).validate(document)
        best = {row["screen"]: row["candidates"][0]["shot"] for row in document["screens"]}
        self.assertEqual(best, {"S001": "home", "S002": "shop", "S003": "popup", "S004": "popup"})
        self.assertEqual({row["screen"]: row["verdict"] for row in document["screens"]},
                         {"S001": "confident", "S002": "confident", "S003": "confident", "S004": "confident"})
        top = document["screens"][2]["candidates"]
        self.assertGreater(top[0]["score"] - top[1]["score"], 0.3)
        self.assertEqual(set(top[0]["parts"]), {"ssim", "edges", "colour", "hash", "coverage"})
        # The popup covers about a fifth of the screen, more than the knee, so it keeps its full score.
        self.assertEqual(top[0]["parts"]["coverage"], 1.0)

    def test_small_pictures_are_lowered_by_coverage(self):
        tiny = Image.new("RGBA", screens.DESIGN, (0, 0, 0, 0))
        tiny.paste(screens.home().crop((70, 360, 305, 426)), (70, 360))
        tiny.save(self.temp / "shots" / "tiny.png")
        (self.temp / "out").mkdir()
        document = pairing.pair(self.keyframes, self.temp / "shots", self.temp / "out")
        home = next(row for row in document["screens"] if row["screen"] == "S001")
        candidate = next(c for c in home["candidates"] if c["shot"] == "tiny")
        parts = candidate["parts"]
        self.assertLess(parts["coverage"], 0.9)
        weighted = sum(pairing.WEIGHTS[k] * parts[k] for k in pairing.WEIGHTS)
        self.assertAlmostEqual(candidate["score"], weighted * parts["coverage"], places=3)
        self.assertEqual(home["candidates"][0]["shot"], "home")
        unseen = [row["shot"] for row in document["shotsBest"] if row["score"] < document["parameters"]["ambiguous"]]
        self.assertEqual(sorted(unseen), [f"other{i}" for i in range(5)])
        self.assertEqual(document["summary"]["undecided"], 4)

    def test_confirmation_records_who_decided(self):
        result, code = grea("analyze", "pair-screens", "--keyframes", self.keyframes, "--shots", self.temp / "shots",
                            "--output", self.temp / "pairs")
        self.assertEqual(code, 0, result)
        pairs = self.temp / "pairs" / "pairs.json"
        page = (self.temp / "pairs" / "compare.html").read_text(encoding="utf-8")
        self.assertNotIn("SSIM", page)
        self.assertIn("像 <b>", page)
        digest = pairing._digest(pairs)
        self.assertIn(digest, page)
        self.assertIn(DECISIONS, page)
        decisions = dict(contract=DECISIONS, pairsSha256=digest, decisions=[
            dict(screen="S001", shot="home", by="human"), dict(screen="S002", shot=None, by="human", note="不是这个"),
            dict(screen="S003", shot="popup", by="model")])
        Draft202012Validator(DECISIONS_DOCUMENT).validate(decisions)
        path = self.temp / "decisions.json"
        path.write_text(json.dumps(decisions), encoding="utf-8")
        result, code = grea("analyze", "confirm-pairs", "--pairs", pairs, "--decisions", path, "--output", self.temp / "c1")
        self.assertEqual(code, 0, result)
        summary = result["result"]["summary"]
        self.assertEqual((summary["confirmed"], summary["rejected"], summary["modelDecided"], summary["undecided"]), (1, 1, 1, 1))
        confirmed = json.loads((self.temp / "c1" / "pairs.json").read_text(encoding="utf-8"))
        self.assertTrue((self.temp / "c1" / confirmed["screens"][0]["image"]).is_file())
        self.assertIn("checked", (self.temp / "c1" / "compare.html").read_text(encoding="utf-8"))

        # A model does not replace a person's decision.
        decisions = dict(contract=DECISIONS, pairsSha256=pairing._digest(self.temp / "c1" / "pairs.json"),
                         decisions=[dict(screen="S001", shot="shop", by="model")])
        path.write_text(json.dumps(decisions), encoding="utf-8")
        result, code = grea("analyze", "confirm-pairs", "--pairs", self.temp / "c1", "--decisions", path,
                            "--output", self.temp / "c2")
        self.assertEqual(code, 0, result)
        again = json.loads((self.temp / "c2" / "pairs.json").read_text(encoding="utf-8"))
        self.assertEqual(again["screens"][0]["decision"], dict(shot="home", by="human"))

        # Decisions made on another pairs.json are refused.
        result, code = grea("analyze", "confirm-pairs", "--pairs", pairs, "--decisions", path, "--output", self.temp / "c3")
        self.assertNotEqual(code, 0)
        self.assertIn("PAIR_DECISIONS_STALE", json.dumps(result))
        self.assertFalse((self.temp / "c3" / "pairs.json").exists())

    def test_without_usable_pictures_nothing_is_checked(self):
        empty = self.temp / "blank"
        empty.mkdir()
        Image.new("RGBA", (375, 667), (0, 0, 0, 0)).save(empty / "nothing.png")
        result, code = grea("analyze", "pair-screens", "--keyframes", self.keyframes, "--shots", empty,
                            "--output", self.temp / "none")
        self.assertEqual(code, 3, result)
        self.assertEqual(result["result"]["status"], "not_checked")
        self.assertEqual({row["code"] for row in result["result"]["followUps"]}, {"PAIR_SHOT_EMPTY", "PAIR_NO_SHOTS"})


@unittest.skipUnless(FFMPEG, "ffmpeg and ffprobe are required")
class Recordings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp()).resolve()
        frames, cls.expected = screens.timeline()
        cls.area = screens.encode(frames, cls.temp / "recording.mp4")
        save_shots(cls.temp / "shots")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp)

    def keyframes(self, name, *extra):
        result, code = grea("analyze", "video-keyframes", "--recording", self.temp / "recording.mp4", *extra,
                            "--output", self.temp / name)
        self.assertEqual(code, 0, result)
        return json.loads((self.temp / name / "keyframes.json").read_text(encoding="utf-8"))

    def test_scenes_keyframes_and_revisits(self):
        document = self.keyframes("k", "--crop", "auto", "--sample-fps", "4")
        recording = document["recordings"][0]
        self.assertEqual(recording["cropMethod"], "auto")
        self.assertTrue(all(abs(a - b) <= 2 for a, b in zip(recording["crop"], self.area)), recording["crop"])
        steady = [row for row in document["segments"] if not row["transition"]]
        step = 1 / 4
        self.assertEqual(len(steady), len(self.expected))
        for row, (_, start, end) in zip(steady, self.expected):
            self.assertLessEqual(abs(row["start"] - start), step + 1e-6, row)
            self.assertLessEqual(abs(row["end"] - end), step + 1e-6, row)
            self.assertGreaterEqual(row["keyframe"]["time"], row["start"] + 0.5 - 1e-6)
            self.assertLess(row["keyframe"]["time"], row["end"])
        self.assertTrue(all(row["end"] - row["start"] < 1.0 for row in document["segments"] if row["transition"]))
        # home and shop each come back once: three screens for five scenes.
        self.assertEqual([row["screen"] for row in steady], ["S001", "S002", "S003", "S002", "S001"])
        self.assertEqual([len(row["segments"]) for row in document["screens"]], [2, 2, 1])
        for row in document["screens"]:
            with Image.open(self.temp / "k" / row["image"]) as image:
                self.assertEqual(image.size, (recording["crop"][2] - recording["crop"][0],
                                              recording["crop"][3] - recording["crop"][1]))

        result, code = grea("analyze", "pair-screens", "--keyframes", self.temp / "k", "--shots", self.temp / "shots",
                            "--output", self.temp / "p")
        self.assertEqual(code, 0, result)
        pairs = json.loads((self.temp / "p" / "pairs.json").read_text(encoding="utf-8"))
        self.assertEqual([row["candidates"][0]["shot"] for row in pairs["screens"]], ["home", "shop", "popup"])
        self.assertEqual(result["result"]["summary"]["confident"], 3)

    def test_same_input_same_result_and_joined_recordings(self):
        first = self.keyframes("r1", "--crop", "auto")
        second = self.keyframes("r2", "--crop", "auto")
        strip = lambda d: (d["segments"], d["screens"], d["recordings"])
        self.assertEqual(strip(first), strip(second))
        copy = self.temp / "second.mp4"
        shutil.copyfile(self.temp / "recording.mp4", copy)
        result, code = grea("analyze", "video-keyframes", "--recording", self.temp / "recording.mp4", "--recording", copy,
                            "--crop", "0.05,0.08,0.95,0.92", "--output", self.temp / "joined")
        self.assertEqual(code, 0, result)
        joined = json.loads((self.temp / "joined" / "keyframes.json").read_text(encoding="utf-8"))
        self.assertEqual([row["offset"] for row in joined["recordings"]], [0.0, 14.0])
        self.assertEqual(joined["recordings"][1]["cropMethod"], "given")
        later = [row for row in joined["segments"] if row["recording"] == 1 and not row["transition"]]
        self.assertGreaterEqual(later[0]["start"], 14.0)
        # The second recording shows the same screens again.
        self.assertEqual(len(joined["screens"]), 3)

    def test_what_is_not_the_game_is_left_out(self):
        whole = self.keyframes("whole", "--crop", "auto", "--sample-fps", "4")
        steady = [row for row in whole["segments"] if not row["transition"]]
        pictures = lambda name: sorted(path.name for path in (self.temp / name / "frames").iterdir())
        # A screen goes with all its scenes; the others keep their ids, so judgments that name them stay right.
        document = self.keyframes("by-id", "--crop", "auto", "--sample-fps", "4", "--exclude", "S002")
        self.assertEqual([row["id"] for row in document["screens"]], ["S001", "S003"])
        gone = {Path(row["keyframe"]["image"]).name for row in steady if row["screen"] == "S002"}
        self.assertEqual(pictures("by-id"), sorted(set(pictures("whole")) - gone))
        self.assertEqual([row["index"] for row in document["segments"] if row.get("excluded")],
                         [row["index"] for row in steady if row["screen"] == "S002"])
        self.assertEqual(document["parameters"]["exclude"], ["S002"])
        # A time span takes the scenes it touches; a screen seen again elsewhere stays, shown by its other scene.
        end = steady[0]["end"]
        document = self.keyframes("by-time", "--crop", "auto", "--sample-fps", "4", "--exclude", f"0:00-0:0{end / 2:.1f}")
        first = document["screens"][0]
        self.assertEqual((first["id"], first["image"], first["firstSeen"]), ("S001", steady[4]["keyframe"]["image"], steady[4]["start"]))
        self.assertNotIn(Path(steady[0]["keyframe"]["image"]).name, pictures("by-time"))
        for wrong in ("S099", "S003-S001", "soon"):
            result, code = grea("analyze", "video-keyframes", "--recording", self.temp / "recording.mp4", "--exclude", wrong,
                                "--output", self.temp / f"wrong-{wrong}")
            self.assertNotEqual(code, 0)
            self.assertIn("RECORDING_EXCLUDE", json.dumps(result))

    def test_refuses_missing_recording(self):
        result, code = grea("analyze", "video-keyframes", "--recording", self.temp / "absent.mp4", "--output", self.temp / "x")
        self.assertNotEqual(code, 0)
        self.assertIn("RECORDING_NOT_FILE", json.dumps(result))
        self.assertFalse((self.temp / "x").exists())


class Candidates(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.temp)
        self.project = screens.unity_project(self.temp / "Game")

    def test_one_credible_main_window_per_feature(self):
        from grea.contracts.analysis_captures import CANDIDATES_DOCUMENT
        from grea.kernel import unity_prefab_refs as refs

        index = refs.guid_index(self.project)
        facts = refs.read_prefab(self.project / "Assets/UI/Shop/ShopWindow.prefab", refs.script_names(index))
        self.assertEqual((facts["name"], facts["size"], facts["nodes"]), ("ShopWindow", [720.0, 1280.0], 6))
        self.assertEqual(facts["components"], {"Image": 3, "Text": 3, "Button": 2})
        self.assertEqual(facts["texts"], ["Shop", "100", "3"])
        self.assertEqual(facts["nested"], {"d" * 32: 2})
        # The close button's Image has no picture: set at run time.
        self.assertEqual(facts["emptyImages"], 1)
        result, code = grea("analyze", "ui-candidates", "--project", self.project, "--output", self.temp / "c")
        self.assertEqual(code, 0, result)
        self.assertEqual((result["result"]["features"], result["result"]["windows"], result["result"]["withoutMain"]), (4, 2, 2))
        document = json.loads((self.temp / "c" / "ui-candidates.json").read_text(encoding="utf-8"))
        Draft202012Validator(CANDIDATES_DOCUMENT).validate(document)
        self.assertEqual(document["canvas"], dict(reference=[720, 1280], match=0.0, method="scene CanvasScaler"))
        self.assertEqual(document["project"], dict(path=str(self.project.resolve()), prefabs=7, interfaces=6, other=1))
        self.assertEqual(document["root"], "Assets/UI")
        self.assertEqual((document["startScene"], document["core"]["login"]), ("Assets/Scenes/Main.unity", "Assets/UI/Shop/ShopWindow.prefab"))
        # Without pictures and a recording neither the main city nor the menu bar can be told.
        self.assertEqual(document["coreMissing"], ["mainCity", "navBar"])
        features = {f["feature"]: f for f in document["features"]}
        # Item/ folds into its feature; a loose part at the root is no feature; a popup is no main window.
        self.assertEqual(set(features), {"Shop", "Bag", "Reward", "Menu"})
        self.assertEqual((features["Shop"]["role"], features["Shop"]["why"]), ("login", "startupScene"))
        self.assertEqual((features["Shop"]["prefabs"], features["Shop"]["main"]), (2, "Assets/UI/Shop/ShopWindow.prefab"))
        self.assertEqual(features["Bag"]["main"], "Assets/UI/Bag/BagView.prefab")
        self.assertEqual((features["Reward"]["main"], features["Reward"]["reason"]), (None, "noCredibleMain"))
        rows = {Path(r["path"]).stem: r for r in document["prefabs"]}
        self.assertEqual({Path(r["path"]).stem for r in document["prefabs"] if r["key"]}, {"ShopWindow", "BagView"})
        reasons = lambda name: {r["reason"].split(":")[0] for r in rows[name]["reasons"]}
        self.assertTrue({"fullScreen", "windowWord", "featureName", "namedInCode", "buttons"} <= reasons("ShopWindow"))
        self.assertIn("secondaryWord", reasons("BuyTip"))
        self.assertTrue({"small", "partWord", "nestedIn", "fewNodes"} <= reasons("CoinItem"))
        self.assertTrue(rows["CoinItem"]["common"])
        # The conversion record in an Editor folder is not a reference by the game.
        self.assertEqual(rows["CoinItem"]["references"], dict(code=0, nested=2))
        self.assertEqual(rows["ShopWindow"]["pictures"], ["Assets/Art/panel.png"])
        self.assertEqual((rows["ShopWindow"]["emptyImages"], rows["ShopWindow"]["missingPictures"]), (1, 0))
        # The reward window's button names a picture the project does not hold.
        self.assertEqual(rows["RewardPopup"]["missingPictures"], 1)
        self.assertEqual(rows["ShopWindow"]["score"], sum(r["points"] for r in rows["ShopWindow"]["reasons"]))

    def test_window_limit_systems_and_recording(self):
        from grea.features.analyze import main_windows
        from grea.features.analyze.ui_candidates import candidates

        document = candidates(self.project, key=1)
        features = {f["feature"]: f for f in document["features"]}
        # A core screen keeps its place when the limit is reached.
        self.assertEqual((features["Shop"]["selected"], features["Bag"]["selected"], features["Bag"]["reason"]), (True, False, "limit"))
        document = candidates(self.project, key=2, system_of=lambda name: "商城" if name.lower() in ("shop", "bag") else None)
        self.assertEqual({f["system"] for f in document["features"] if f["selected"]}, {"商城"})
        self.assertEqual(document["parameters"]["systems"], "class-name systems")
        # The recording: a picture it showed counts as credible and fills the main city slot; empty pictures are skipped.
        rows = candidates(self.project)["prefabs"]
        facts = {"Assets/UI/Reward/RewardPopup.prefab": dict(opaqueShare=0.4, detail=0.05, seen=dict(screens=2, seconds=30.0)),
                 "Assets/UI/Bag/BagView.prefab": dict(opaqueShare=0.4, detail=0.001, spread=0.05)}
        table, selected, missing = main_windows.select(rows, 50, facts)
        features = {f["feature"]: f for f in table}
        self.assertEqual((features["Reward"]["main"], features["Reward"]["seen"]), ("Assets/UI/Reward/RewardPopup.prefab", 2))
        self.assertEqual(features["Bag"]["reason"], "emptyOnly")
        self.assertNotIn("Assets/UI/Bag/BagView.prefab", selected)
        self.assertEqual(missing, ["mainCity", "navBar"])  # the popup is no full screen, so it is no main city

    def test_features_rank_by_their_game_classes(self):
        from grea.features.analyze import main_windows

        def row(feature, name, classes, **extra):
            reasons = [dict(reason="fullScreen", points=3), dict(reason="windowWord:view", points=2),
                       dict(reason="featureName:x", points=2)] + extra.pop("reasons", [])
            return dict(path=f"Assets/UI/{feature}/{name}.prefab", feature=feature, common=False, score=7, reasons=reasons,
                        size=[720.0, 1280.0], stretch=False, nodes=30, buttons=1, classes=classes, depth=extra.pop("depth", 0),
                        **extra)

        rows = [row("Big", "BigView", [f"Big{i}" for i in range(9)]),
                row("Mid", "MidView", ["Mid1", "Mid2", "Mid3"]),
                row("Small", "SmallView", ["Small1"]),
                row("Start", "StartView", [], startup=True),
                row("Odd", "OddRewardView", ["Odd1", "Odd2"], depth=1,
                    reasons=[dict(reason="secondaryWord:reward", points=-1)])]
        table, selected, missing = main_windows.select(rows, 3, {})
        features = {f["feature"]: f for f in table}
        # The login keeps its place; the limit leaves out the features with the fewest classes.
        self.assertEqual(selected, {"Assets/UI/Start/StartView.prefab", "Assets/UI/Big/BigView.prefab", "Assets/UI/Mid/MidView.prefab"})
        self.assertEqual((features["Small"]["reason"], features["Odd"]["reason"]), ("limit", "limit"))
        self.assertEqual(features["Big"]["classes"], 9)
        self.assertEqual(features["Odd"]["doubts"], ["subFolder", "subWindowName"])
        self.assertNotIn("doubts", features["Big"])

    def test_empty_pictures_and_bars(self):
        from grea.features.analyze import main_windows

        self.assertTrue(main_windows.is_empty(dict(opaqueShare=0.01, detail=0.5, spread=0.9)))
        # A bare frame: few edges, and those in few places.
        self.assertTrue(main_windows.is_empty(dict(opaqueShare=0.9, detail=0.01, spread=0.1)))
        # Flat but filled: few edges, spread over the screen.
        self.assertFalse(main_windows.is_empty(dict(opaqueShare=0.9, detail=0.01, spread=0.3)))
        self.assertFalse(main_windows.is_empty(dict(opaqueShare=0.9, detail=0.01, spread=0.1, seen=dict(screens=1, seconds=1))))
        self.assertFalse(main_windows.is_empty(dict(opaqueShare=0.9, detail=0.05, spread=0.1)))

    def test_lower_case_compounds_and_zero_size_roots(self):
        from grea.features.analyze.ui_candidates import hits, score

        rules = dict(window={"view"}, main={"main"}, part={"item", "tab"}, secondary={"tip"})
        self.assertEqual(hits(["bagview"], {"view"}), {"view"})
        self.assertEqual(hits(["review"], {"view"}), set())
        row = dict(path="Assets/UI/City/CityView.prefab", size=[0.0, 0.0], stretch=False, buttons=1, nodes=40)
        total, reasons, credible = score(row, (720, 1280), rules, 0, 0, ["city"])
        self.assertIn("screenContainer", [r["reason"] for r in reasons])
        self.assertTrue(credible)


@unittest.skipIf(os.name == "nt", "The stand-in editor is a script with a #! line, which Windows cannot start")
class Shots(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.temp)
        self.project = screens.unity_project(self.temp / "Game")
        broken = self.project / "Assets/UI/Shop/Broken.prefab"
        broken.write_text((self.project / "Assets/UI/Reward/RewardPopup.prefab").read_text(encoding="utf-8"), encoding="utf-8")
        (broken.parent / "Broken.prefab.meta").write_text("guid: " + "9" * 32 + "\n", encoding="utf-8")
        self.editor = screens.fake_editor(self.temp)
        self.before = sorted(str(p.relative_to(self.project)) for p in self.project.rglob("*"))

    def shots(self, name, *extra, mode="ok"):
        os.environ["FAKE_EDITOR_MODE"] = mode
        self.addCleanup(os.environ.pop, "FAKE_EDITOR_MODE", None)
        return grea("analyze", "prefab-shots", "--project", self.project, "--editor-path", self.editor,
                    "--output", self.temp / name, *extra)

    def test_renders_in_a_copy_and_records_failures(self):
        from grea.contracts.analysis_captures import SHOTS_DOCUMENT

        result, code = self.shots("main")
        self.assertEqual(code, 0, result)
        document = json.loads((self.temp / "main" / "prefab-shots.json").read_text(encoding="utf-8"))
        Draft202012Validator(SHOTS_DOCUMENT).validate(document)
        # Every interface is rendered once; the main windows are chosen from text and pictures: the start scene's login,
        # the bottom bar with five buttons, and no bag window because its only picture came out empty.
        every = json.loads((self.temp / "main" / "all-shots.json").read_text(encoding="utf-8"))
        self.assertEqual(len(every["shots"]), 7)
        self.assertEqual(next(s["band"] for s in every["shots"] if s["id"] == "UI/Menu/MenuBar"), "bottom")
        self.assertEqual({s["id"] for s in document["shots"]}, {"UI/Shop/ShopWindow", "UI/Menu/MenuBar"})
        features = {f["feature"]: f for f in document["features"]}
        self.assertEqual((features["Shop"]["role"], features["Menu"]["role"]), ("login", "navBar"))
        self.assertEqual(features["Bag"]["reason"], "emptyOnly")
        candidates = json.loads((self.temp / "main" / "ui-candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(candidates["coreMissing"], ["mainCity"])
        self.assertAlmostEqual(document["shots"][0]["opaqueShare"], 551 * 701 / (750 * 1334), places=3)
        self.assertEqual(document["canvas"], dict(size=[750, 1334], reference=[720, 1280]))
        result, code = self.shots("s", "--all")
        self.assertEqual(code, 0, result)
        document = json.loads((self.temp / "s" / "prefab-shots.json").read_text(encoding="utf-8"))
        statuses = {s["id"]: s["status"] for s in document["shots"]}
        self.assertEqual(len(statuses), 7)
        self.assertFalse((self.temp / "s" / "all-shots.json").exists())
        self.assertEqual(statuses["UI/Shop/Broken"], "failed")
        broken = next(s for s in document["shots"] if s["id"] == "UI/Shop/Broken")
        self.assertEqual(broken["error"]["message"], "NullReferenceException: boom")
        self.assertEqual({row["code"] for row in document["followUps"]}, {"SHOTS_FAILED"})
        result, code = self.shots("few", "--all", "--limit", "3")
        self.assertEqual(code, 0, result)
        few = json.loads((self.temp / "few" / "prefab-shots.json").read_text(encoding="utf-8"))
        self.assertEqual((len(few["shots"]), few["followUps"][0]["code"]), (3, "SHOTS_LIMIT"))
        self.assertFalse((self.temp / "s" / "project").exists())
        self.assertEqual(sorted(str(p.relative_to(self.project)) for p in self.project.rglob("*")), self.before)
        self.assertIn("perPrefabSeconds", document["timings"])

    def test_editor_that_stops_early_or_fails_to_compile(self):
        result, code = self.shots("crash", mode="crash")
        self.assertEqual(code, 1, result)
        document = json.loads((self.temp / "crash" / "prefab-shots.json").read_text(encoding="utf-8"))
        self.assertEqual(document["status"], "partial")
        every = json.loads((self.temp / "crash" / "all-shots.json").read_text(encoding="utf-8"))
        self.assertEqual([s["status"] for s in every["shots"]][:2], ["ok", "failed"])
        result, code = self.shots("compile", mode="compile")
        self.assertNotEqual(code, 0)
        self.assertIn("SCRIPT_COMPILE", json.dumps(result))

    def test_size_and_limit_are_checked(self):
        result, code = self.shots("bad", "--size", "10x10")
        self.assertIn("SHOTS_SIZE", json.dumps(result))
        self.assertFalse((self.temp / "bad").exists())


class SectionsAndReport(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.temp)

    def test_section_statuses_and_summary_are_part_of_the_analysis(self):
        from grea.contracts.analysis import DOCUMENT

        sections = DOCUMENT["properties"]["sections"]["additionalProperties"]
        self.assertEqual(sections["properties"]["status"]["enum"],
                         ["not_run", "ok", "partial", "not_checked", "not_covered", "blocked"])
        self.assertIn("summary", sections["properties"])

    def test_pictures_open_large_or_fall_back_to_themselves(self):
        from grea.features.analyze import report_components as ui

        self.assertIn('href="a-large.jpg" data-zoom', ui.thumbnails([dict(src="a.jpg", full="a-large.jpg", caption="A")]))
        self.assertIn('href="a.jpg" data-zoom', ui.thumbnails([dict(src="a.jpg", caption="A")]))
        pair = ui.compare(dict(src="l.jpg", full="l-large.jpg", caption="L"), dict(src="r.jpg", caption="R"))
        self.assertIn('href="l-large.jpg" data-zoom', pair)
        self.assertIn('href="r.jpg" data-zoom', pair)

    def shots_document(self):
        """prefab-shots.json over the self-made pictures, as prefab-shots writes it for chosen main windows."""
        from grea.contracts.analysis_captures import SHOTS, SHOTS_DOCUMENT

        save_shots(self.temp / "shots")
        names = ("home", "shop", "popup")
        shots = [dict(id=f"UI/{n.title()}/{n.title()}View", prefab=f"Assets/UI/{n.title()}/{n.title()}View.prefab", status="ok",
                      image=f"{n}.png", size=[375, 667], opaqueShare=0.5, feature=n.title()) for n in names]
        shots[1].update(emptyImages=4, missingPictures=2)
        shots[2]["opaqueShare"] = 0.2
        features = [dict(feature=n.title(), system=n.title(), prefabs=2, classes=3, main=f"Assets/UI/{n.title()}/{n.title()}View.prefab",
                         selected=True) for n in names]
        features[0].update(role="login", why="startupScene")
        features[2]["doubts"] = ["subWindowName"]
        features.append(dict(feature="Tiny", system="Tiny", prefabs=1, classes=1, selected=False, reason="limit"))
        document = dict(contract=SHOTS, greaVersion="test", status="ok", generatedUtc="2026-01-01T00:00:00Z",
                        canvas=dict(size=[375, 667]), shots=shots, features=features, selection=dict(windows=3, every=False),
                        coreMissing=["mainCity"])
        Draft202012Validator(SHOTS_DOCUMENT).validate(document)
        (self.temp / "shots" / "prefab-shots.json").write_text(json.dumps(document), encoding="utf-8")
        return self.temp / "shots" / "prefab-shots.json"

    def test_report_folder_holds_the_section_its_pictures_and_the_comparison_page(self):
        import re
        import zipfile

        package = samples.cocos_apk(self.temp / "shop.apk")
        result, code = grea("analyze", "scan-package", "--source", package, "--output", self.temp / "scan")
        self.assertEqual(code, 0, result)
        shots = self.shots_document()
        keyframes = keyframes_by_hand(self.temp / "keyframes", [recorded(screens.home()), recorded(screens.shop(3))])
        result, code = grea("analyze", "pair-screens", "--keyframes", keyframes, "--shots", shots, "--output", self.temp / "pairs")
        self.assertEqual(code, 0, result)
        result, code = grea("analyze", "report", "--analysis", self.temp / "scan" / "analysis.json",
                            "--captures", self.temp / "pairs" / "pairs.json", "--output", self.temp / "out")
        self.assertEqual(code, 0, result)
        folder = self.temp / "out" / "report"
        page = (folder / "index.html").read_text(encoding="utf-8")
        section = page[page.index('id="captures"'):page.index('id="not-covered"')]
        self.assertIn("各功能的主窗口", section)
        self.assertIn("录屏里出现过的画面", section)
        self.assertIn("固定必选：登录", section)
        self.assertIn("待人工确认：名字像子窗口", section)
        self.assertIn('class="compare"', section)
        self.assertIn('data-zoom', section)
        # Pictures open as their large copy, in the grid and in the side-by-side comparison.
        self.assertRegex(section, r'<a href="assets/captures/[0-9a-f]+-large\.jpg" data-zoom')
        self.assertRegex(section, r'<div class="pair"><figure><a href="assets/captures/[0-9a-f]+-large\.jpg" data-zoom')
        self.assertIn("缺少图片 2 张", section)
        self.assertIn("运行时才填的图片位 4 个", section)
        self.assertIn("透明 80%（叠在场景上显示）", section)
        self.assertIn("2 个录屏画面对应到了界面 Prefab", section)
        # Readers get conclusions; scores, parts and evidence stay in pairs.json.
        for word in ("SSIM", "哈希", "置信度", "依据", "confident", "分数", "data:image"):
            self.assertNotIn(word, section)
        self.assertNotRegex(page, r"""(src|href)=["']?(https?:)?//""")
        pictures = set(re.findall(r'(?:src|href)="(assets/captures/[^"]+)"', section))
        self.assertTrue(pictures)
        for picture in pictures:
            self.assertTrue((folder / picture).is_file(), picture)
        self.assertIn('href="compare/compare.html"', section)
        copy = (folder / "compare" / "compare.html").read_text(encoding="utf-8")
        # Decisions exported from the copy still name the original pairs.json.
        self.assertIn(pairing._digest(self.temp / "pairs" / "pairs.json"), copy)
        for thumb in re.findall(r'src="(thumbs/[^"]+)"', copy):
            self.assertTrue((folder / "compare" / thumb).is_file(), thumb)
        with zipfile.ZipFile(self.temp / "out" / "report.zip") as bundle:
            names = set(bundle.namelist())
        self.assertIn("report/compare/compare.html", names)
        self.assertTrue({f"report/{picture}" for picture in pictures} <= names)
        # What the section did not cover joins the closing list, with what to give.
        closing = page[page.index('id="not-covered"'):]
        self.assertIn("主城或大厅", closing)
        self.assertIn("一段实玩录屏（--recording）", closing)
        self.assertIn("Tiny（1 个类）", closing)
        self.assertIn("1 个主窗口缺少图片（共 2 张）：ShopView", closing)
        self.assertIn("补上后重新转换再截图", closing)
        self.assertIn("1 个主窗口有运行时才填的图片位（共 4 个）：ShopView", closing)
        self.assertNotIn("属于后续分析阶段", closing[:closing.index("玩法")] if "玩法" in closing else closing)
        merged = json.loads((self.temp / "out" / "analysis.json").read_text(encoding="utf-8"))
        captured = merged["sections"]["captures"]
        self.assertEqual((captured["status"], captured["path"]), ("ok", "../pairs/pairs.json"))
        self.assertEqual((captured["summary"]["screens"], captured["summary"]["confident"]), (2, 2))
        markdown = (self.temp / "out" / "report.md").read_text(encoding="utf-8")
        self.assertIn("## 界面截图与录屏对照", markdown)
        self.assertIn("Home（3 个类） → HomeView（固定必选：登录）", markdown)
        # The merged analysis finds the pairing again by itself.
        result, code = grea("analyze", "report", "--analysis", self.temp / "out" / "analysis.json", "--output", self.temp / "again")
        self.assertEqual(code, 0, result)
        self.assertIn("各功能的主窗口", (self.temp / "again" / "report" / "index.html").read_text(encoding="utf-8"))


@unittest.skipUnless(FFMPEG, "ffmpeg and ffprobe are required")
class CapturesStep(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.temp)
        frames, _ = screens.timeline()
        screens.encode(frames, self.temp / "play.mp4")
        package = samples.cocos_apk(self.temp / "shop.apk")
        result, code = grea("analyze", "scan-package", "--source", package, "--output", self.temp / "scan")
        self.assertEqual(code, 0, result)
        self.analysis = self.temp / "scan" / "analysis.json"

    @unittest.skipIf(os.name == "nt", "The stand-in editor is a script with a #! line, which Windows cannot start")
    def test_project_pictures_recording_and_pairs_in_one_step(self):
        project = screens.unity_project(self.temp / "Game")
        editor = screens.fake_editor(self.temp)
        result, code = grea("analyze", "captures", "--analysis", self.analysis, "--project", project, "--editor-path", editor,
                            "--recording", self.temp / "play.mp4", "--crop", "auto", "--output", self.temp / "cap")
        self.assertEqual(code, 0, result)
        document = json.loads((self.temp / "cap" / "captures.json").read_text(encoding="utf-8"))
        self.assertEqual({k: v["status"] for k, v in document["steps"].items()},
                         dict(project="ok", candidates="ok", shots="ok", keyframes="ok", pairs="ok"))
        self.assertEqual(document["main"], "pairs/pairs.json")
        from grea.features.workflow.analyze import captured_pictures
        self.assertEqual(captured_pictures(self.temp / "cap" / "captures.json"),
                         [str(self.temp / "cap" / "shots" / "shots"), str(self.temp / "cap" / "keyframes" / "frames")])

    def test_engine_without_a_project_is_not_covered_but_the_recording_still_counts(self):
        analysis = json.loads(self.analysis.read_text(encoding="utf-8"))
        analysis["engine"]["name"] = "laya"
        laya = self.temp / "laya.json"
        laya.write_text(json.dumps(analysis), encoding="utf-8")
        result, code = grea("analyze", "captures", "--analysis", laya, "--recording", self.temp / "play.mp4",
                            "--output", self.temp / "cap")
        self.assertEqual(code, 1, result)
        document = json.loads((self.temp / "cap" / "captures.json").read_text(encoding="utf-8"))
        self.assertEqual(document["status"], "partial")
        self.assertEqual(document["steps"]["shots"]["status"], "not_covered")
        self.assertEqual(document["steps"]["project"]["reason"]["code"], "SHOTS_NOT_COVERED")
        self.assertEqual(document["main"], "keyframes/keyframes.json")
        result, code = grea("analyze", "captures", "--analysis", laya, "--output", self.temp / "none")
        self.assertEqual(code, 3, result)
        self.assertEqual(result["result"]["status"], "not_covered")
        result, code = grea("analyze", "report", "--analysis", laya, "--captures", self.temp / "none" / "captures.json",
                            "--output", self.temp / "report")
        self.assertEqual(code, 0, result)
        merged = json.loads((self.temp / "report" / "analysis.json").read_text(encoding="utf-8"))
        self.assertEqual(merged["sections"]["captures"]["status"], "not_covered")
        closing = (self.temp / "report" / "report" / "index.html").read_text(encoding="utf-8")
        self.assertIn("不能转成 Unity 工程", closing[closing.index('id="not-covered"'):])
        # Nothing to show: no section of its own, only the reason in the closing list.
        self.assertNotIn('id="captures"', closing)

    def test_workflow_adds_the_step_only_when_asked(self):
        package = self.temp / "shop.apk"
        result, code = grea("workflow", "analyze", "--source", package, "--recording", self.temp / "play.mp4",
                            "--output", self.temp / "run")
        self.assertEqual([row["id"] for row in result["result"]["steps"]], ["identify", "scan", "captures", "gameplay", "report"])
        self.assertEqual(result["result"]["status"], "partial", result)
        self.assertEqual(result["result"]["reason"]["code"], "SHOTS_NOT_COVERED")
        self.assertTrue(result["result"]["product"]["path"].endswith("report/index.html"))
        page = Path(result["result"]["product"]["path"]).read_text(encoding="utf-8")
        self.assertIn("录屏里出现过的画面", page)
        # The recorded screens are used for the art statistics without being named again; their section is in the appendix.
        steps = {row["id"]: row for row in result["result"]["steps"]}
        frames = self.temp / "run" / steps["captures"]["directory"] / "output" / "keyframes" / "frames"
        self.assertIn(str(frames), steps["gameplay"]["command"])
        evidence = json.loads(Path(steps["gameplay"]["outputs"]["gameplay"]).read_text(encoding="utf-8"))
        self.assertEqual(evidence["art"]["screens"]["images"], len(list(frames.iterdir())))
        self.assertLess(page.index('<section id="appendix"'), page.index('<section id="captures"'))  # a technical part
        merged = json.loads((Path(result["result"]["product"]["path"]).parents[1] / "analysis.json").read_text(encoding="utf-8"))
        self.assertEqual(set(merged["sections"]), {"captures", "gameplay"})
        self.assertFalse(merged["sections"]["gameplay"]["summary"]["judgments"])
        # The analyst names the screens that stand for a section; one that does not exist is said so, not left as a hole.
        keyframes = json.loads((frames.parent / "keyframes.json").read_text(encoding="utf-8"))
        judgments = {"contract": "grea-analysis-judgments/1", "analyst": "测试分析者", "judgedUtc": "2026-01-05",
                     "overview": {"positioning": "一句话定位。"}, "pictures": [
                         {"section": "overview", "screen": keyframes["screens"][0]["id"], "caption": "主城"},
                         {"section": "content", "window": "没有这个功能"}]}
        file = self.temp / "judgments.json"
        file.write_text(json.dumps(judgments, ensure_ascii=False), encoding="utf-8")
        report, code = grea("analyze", "report", "--analysis", steps["scan"]["outputs"]["analysis"], "--captures", steps["captures"]["outputs"]["captures"],
                            "--judgments", file, "--output", self.temp / "judged")
        self.assertEqual(code, 0, report)
        page = Path(report["result"]["report"]).read_text(encoding="utf-8")
        self.assertEqual(page[:page.index("</header>")].count('data-caption="主城"'), 1)
        self.assertIn("1 张指定的代表画面", page)

        # A screen that is not the game is left out of everything the flow writes: keyframes, report, comparison and zip.
        left_out = keyframes["screens"][1]["id"]
        result, code = grea("workflow", "analyze", "--source", package, "--recording", self.temp / "play.mp4", "--exclude", left_out,
                            "--output", self.temp / "clean")
        steps = {row["id"]: row for row in result["result"]["steps"]}
        self.assertEqual(steps["captures"]["command"][-2:], ["--exclude", left_out])
        kept = json.loads((self.temp / "clean" / steps["captures"]["directory"] / "output" / "keyframes" / "keyframes.json").read_text(encoding="utf-8"))
        self.assertEqual([row["id"] for row in kept["screens"]], [row["id"] for row in keyframes["screens"] if row["id"] != left_out])
        evidence = json.loads(Path(steps["gameplay"]["outputs"]["gameplay"]).read_text(encoding="utf-8"))
        self.assertEqual(evidence["art"]["screens"]["images"], sum(len(row["segments"]) for row in kept["screens"]))
        page = Path(result["result"]["product"]["path"])
        self.assertEqual(page.read_text(encoding="utf-8").count("首次出现</figcaption>") + page.read_text(encoding="utf-8").count("首次出现<span"),
                         len(kept["screens"]))
        with zipfile.ZipFile(result["result"]["product"]["files"]["报告压缩包"]) as archive:
            pictures = [name for name in archive.namelist() if "/captures/" in name and name.endswith("-320.jpg")]
        self.assertEqual(len(pictures), len(kept["screens"]))
        result, code = grea("workflow", "analyze", "--source", package, "--recording", self.temp / "play.mp4", "--exclude", "later",
                            "--output", self.temp / "wrong", "--dry-run")
        self.assertEqual((code, result["result"]["reason"]["code"]), (3, "RECORDING_EXCLUDE"))

        result, code = grea("workflow", "analyze", "--source", package, "--dry-run", "--output", self.temp / "plain")
        self.assertEqual([row["id"] for row in result["result"]["steps"]], ["scan", "gameplay", "report"])


if __name__ == "__main__":
    unittest.main()
