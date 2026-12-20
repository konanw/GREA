import unittest
import zlib

import brotli

from grea.recovery.fairygui.binary import FormatProblem
from grea.recovery.fairygui.reader import Package, opened, unpacked
from tests.recovery.fairygui_package import component, package, thing

PAGES = [dict(id="0", name="up"), dict(id="1", name="down")]


def everything(version):
    """One component with every kind of object this reader knows."""
    text = dict(font=None, size=24, color="#ff8800ff", align="center", valign="middle", lineSpacing=3, letterSpacing=-1, ubb=True, autoSize="both", underline=False, italic=False,
                bold=True, singleLine=False, outline=dict(color="#000000ff", width=2.0), shadow=dict(color="#00000080", offset=[1.0, 2.0]))
    if version >= 3:
        text["strikethrough"] = False
    gears = [dict(kind="display", controller=0, pages=["0"]), dict(kind="xy", controller=0, values={"0": [1, 2], "1": [3, 4]}, default=[5, 6], tween=dict(ease="quad-out", duration=0.3, delay=0.0)),
             dict(kind="size", controller=0, values={"1": dict(size=[10, 20], scale=[1.0, 0.5])}), dict(kind="color", controller=0, values={"1": dict(color="#112233ff", outline="#00000000")}),
             dict(kind="look", controller=0, values={"0": dict(alpha=0.5, rotation=45.0, grayed=True, touchable=False)}), dict(kind="text", controller=0, values={"0": "one"}, default="other"),
             dict(kind="fontsize", controller=0, values={"0": 12})]
    if version >= 2:
        gears += [dict(kind="display2", controller=0, pages=["1"], condition="or")]
    late = dict(shrinkOnly=False, autoSize=False, errorSign=False, playing=True, frame=0)
    loader = dict(url="ui://p0000001img", align="center", valign="middle", fit="scale", color="#ffffff80", **late)
    if version >= 7:
        loader["resize"] = True
    group = dict(layout="horizontal", lineGap=2, columnGap=4)
    if version >= 2:
        group.update(excludeInvisibles=True, autoSizeDisabled=False, mainGrid=-1)
    rows = dict(layout="single-column", selection="single", align="left", valign="top", lineGap=5, columnGap=0, lines=0, columns=0, autoResizeItem=True, renderOrder="ascent", apex=0,
                margin=dict(top=1, bottom=2, left=3, right=4), overflow="scroll")
    if version >= 2:
        rows.update(scrollToItem=False, foldInvisible=True)
    scroll = dict(direction="vertical", bars="hidden", flags=["touchEffectOn", "bouncebackOff"])
    bar = dict(control="progressbar", value=40, max=100)
    if version >= 2:
        bar["min"] = 10
    entry = dict(url="ui://p0000001row", title="first")
    if version >= 2:
        entry["changes"] = [dict(object="name", property="text", value="second")]
    return dict(
        id="c1", name="All", extension="button", size=[640, 480], limits=dict(minWidth=10, maxWidth=0, minHeight=0, maxHeight=900), pivot=dict(x=0.5, y=0.5, anchor=True),
        margin=dict(top=1, bottom=2, left=3, right=4), overflow="hidden", clipSoftness=[5, 6],
        controllers=[dict(name="button", radioDepth=False, pages=PAGES, home=1 if version >= 2 else 0, actions=[
            {"from": [], "to": ["1"], "kind": "play-transition", "transition": "show", "times": 1, "delay": 0.5, "stopOnExit": True},
            {"from": ["0"], "to": [], "kind": "change-page", "object": "n4", "controller": "c", "page": "0"}])],
        objects=[
            thing("image", "n0", (1, 2), (30, 40), name="bg", source=dict(item="img"), color="#808080ff", flip="both", fill=dict(method="radial360", origin=1, clockwise=True, amount=0.25),
                  scale=[2.0, 0.5], skew=[10.0, 0.0], pivot=dict(x=0.5, y=0.25, anchor=False), alpha=0.5, rotation=30.0, visible=False, touchable=False, grayed=True, blend="add",
                  colorFilter=dict(brightness=0.1, contrast=0.2, saturation=0.3, hue=0.4), data="note", tooltip="tip", group=3, gears=gears,
                  relations=[dict(target=-1, kinds=[dict(kind="width"), dict(kind="top-top", percent=True)])]),
            thing("text", "n1", (0, 0), (100, 30), format=text, text="[b]hi[/b]"),
            thing("loader", "n2", (5, 5), (50, 50), **loader),
            thing("group", "n3", (0, 0), (60, 60), **group),
            thing("component", "n4", (9, 9), source=dict(item="other", package="p0000002"), controllerPages=[dict(controller="c", page="1")], **bar),
            thing("list", "n5", (0, 0), (200, 300), list=rows, scroll=scroll, defaultItem="ui://p0000001row", items=[entry]),
            thing("graph", "n6", (0, 0), (20, 20), graph=dict(kind="rect", line=2, lineColor="#000000ff", fillColor="#ffffffff", corners=[1.0, 2.0, 3.0, 4.0])),
            thing("graph", "n7", (0, 0), (20, 20), graph=dict(kind="polygon", line=0, lineColor="#000000ff", fillColor="#ffffffff", points=[[0.0, 0.0], [10.0, 0.0], [5.0, 8.0]])),
            thing("movieclip", "n8", (0, 0), source=dict(item="clip"), frame=2, playing=False),
        ],
        relations=[dict(target=1, kinds=[dict(kind="width")])],
        mask=dict(object=6, reversed=True), hitArea=dict(object=0), opaque=True, customData="extra",
        transitions=[dict(name="show", options=0, autoPlay=True, times=-1, delay=0.0, items=[
            dict(action="xy", time=0.0, object=0, tween=dict(duration=0.5, ease="back-out", repeat=1, yoyo=True), start=dict(x=1.0), end=dict(x=9.0, y=8.0)),
            dict(action="scale", time=0.1, object=0, label="mark", value=dict(x=1.5, y=1.5)), dict(action="alpha", time=0.0, object=-1, tween=dict(duration=0.2, ease="linear", repeat=0, yoyo=False),
                                                                                             start=dict(value=0.0), end=dict(value=1.0)),
            dict(action="visible", time=0.2, object=1, value=dict(visible=False)), dict(action="sound", time=0.0, object=-1, value=dict(sound="ui://p0000001snd", volume=1.0))])],
        behaviour=dict(mode="check", sound=None, soundVolume=1.0, downEffect="scale", downEffectValue=0.9))


class ComponentTests(unittest.TestCase):
    maxDiff = None

    def test_every_version_reads_back_what_was_written(self):
        for version in range(1, 8):
            with self.subTest(version=version):
                written = everything(version)
                item = dict(kind="component", id="c1", name="All", path="/", size=[640, 480], exported=True, component=written)
                read = opened(package([item], version=version))
                self.assertEqual(read.version, version)
                value = read.component(read.by_id["c1"])
                for entry in value["objects"]:
                    if entry["type"] == "loader" or entry["id"] == "n4":
                        entry.pop("source", None) if entry["type"] == "loader" else None
                self.assertEqual(value, written)
                self.assertEqual(read.problems, [])

    def test_unread_bytes_are_recorded(self):
        raw = package([component("c1", objects=[thing("group", "g", layout="none")])], version=1)
        # The same bytes declared as version 2 miss the values that version added.
        with self.assertRaises(FormatProblem):
            newer = Package(raw[:4] + (2).to_bytes(4, "big") + raw[8:])
            newer.component(newer.by_id["c1"])

    def test_left_over_bytes_are_recorded(self):
        raw = package([component("c1", objects=[thing("group", "g", layout="none")])], version=2)
        older = Package(raw[:4] + (1).to_bytes(4, "big") + raw[8:])
        self.assertTrue(older.problems)


class PackageTests(unittest.TestCase):
    def test_compressed_files_are_unpacked(self):
        plain = package([component("c1")])
        for name, raw in (("as it is", plain), ("Brotli", brotli.compress(plain)), ("zlib", zlib.compress(plain))):
            with self.subTest(name):
                self.assertEqual(unpacked(raw), plain)
        self.assertIsNone(opened(b"{\"json\": true, \"text\": \"long enough\"}"))
        self.assertIsNone(opened(b"\x89PNG\r\n\x1a\n" + bytes(40)))
        self.assertIsNone(opened(b"FG"))

    def test_package_wide_deflate_of_early_editors(self):
        plain = package([component("c1")], version=2)
        squeezed = zlib.compressobj(9, zlib.DEFLATED, -15)
        raw = plain[:8] + b"\1" + squeezed.compress(plain[9:]) + squeezed.flush()
        self.assertEqual(Package(raw).name, "Sample")

    def test_unknown_version_stops(self):
        plain = package([component("c1")])
        with self.assertRaises(FormatProblem):
            Package(plain[:4] + (99).to_bytes(4, "big") + plain[8:])

    def test_sprites_keep_rotation_and_trimmed_borders(self):
        sprites = {"a": dict(atlas="atlas0", rect=[0, 0, 20, 10], rotated=True), "b": dict(atlas="atlas0", rect=[20, 0, 8, 6], offset=[3, 4], size=[16, 16])}
        items = [dict(kind="image", id="a"), dict(kind="image", id="b", scale9=[1, 2, 3, 4]), dict(kind="atlas", id="atlas0", file="atlas0.png", size=[64, 64])]
        read = opened(package(items, sprites))
        self.assertEqual(read.sprites["a"], dict(atlas="atlas0", rect=[0, 0, 20, 10], rotated=True, offset=[0, 0], size=[10, 20], turn="counterclockwise"))
        self.assertEqual(read.sprites["b"], dict(atlas="atlas0", rect=[20, 0, 8, 6], rotated=False, offset=[3, 4], size=[16, 16]))
        self.assertEqual(read.by_id["b"]["scale9"], [1, 2, 3, 4])
        older = opened(package(items, {"a": sprites["a"]}, version=1))
        self.assertEqual(older.sprites["a"]["size"], [10, 20])

    def test_turned_pictures_of_the_other_publisher(self):
        """For Cocos the record holds the size of the picture, not of its area."""
        items = [dict(kind="image", id="a", size=[20, 10]), dict(kind="image", id="b", size=[8, 8])]
        sprites = {"a": dict(atlas="x", rect=[0, 0, 20, 10], rotated=True, size=[20, 10]), "b": dict(atlas="x", rect=[30, 0, 8, 8], rotated=True, size=[8, 8])}
        read = opened(package(items, sprites))
        self.assertEqual((read.sprites["a"]["rect"], read.sprites["a"]["size"], read.sprites["a"]["turn"], read.sprites["b"]["turn"]), ([0, 0, 10, 20], [20, 10], "clockwise", "clockwise"))

    def test_segments_may_be_empty_and_share_their_start(self):
        items = [dict(kind="image", id="a")]
        sprites = {"a": dict(atlas="x", rect=[0, 0, 4, 4])}
        read = opened(package(items, sprites, shared_empty=True))
        self.assertEqual((read.problems, list(read.sprites)), ([], ["a"]))
        self.assertEqual(opened(package([], {})).items, [])

    def test_hit_areas_and_long_texts(self):
        long = "长" * 30000
        raw = package([dict(kind="image", id="a", name=long)], {}, hit_areas={"a": (4, 2, b"\xff\x0f")})
        read = opened(raw)
        self.assertEqual(read.by_id["a"]["name"], long)
        self.assertEqual(read.by_id["a"]["hitArea"], dict(width=4, scale=2, bytes=2))

    def test_clips_and_picture_fonts(self):
        clip = dict(interval=50, swing=True, repeatDelay=100, frames=[dict(rect=[1, 2, 3, 4], delay=10, sprite="f0"), dict(rect=[0, 0, 5, 6], delay=0, sprite="f1")])
        font = dict(ttf=False, tint=True, resizable=False, channels=False, size=30, advance=0, lineHeight=32,
                    glyphs=[dict(char="7", image="d7", source=[0, 0], offset=[1, 2], size=[10, 12], advance=11, channel=0)])
        read = opened(package([dict(kind="movieclip", id="m", clip=clip), dict(kind="font", id="f", font=font)]))
        self.assertEqual(read.by_id["m"]["clip"], clip)
        self.assertEqual(read.by_id["f"]["font"], font)


if __name__ == "__main__":
    unittest.main()
