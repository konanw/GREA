"""A small made-up source with two FairyGUI packages: plain shapes and letters drawn here, nothing from a game.

It holds a window with a picture, texts, a mask, a list, buttons, states and animations, so that one conversion touches
every part of the importer. ``write(folder)`` creates the files as a publisher does."""

import json

from PIL import Image, ImageDraw

from tests.recovery.fairygui_package import component, package, thing

MAIN, SHARED = "smplmain", "smplshrd"
UP, DOWN = dict(id="0", name="up"), dict(id="1", name="down")
PLAIN = dict(shrinkOnly=False, autoSize=False, errorSign=False, playing=True, frame=0)


def text(id, position, box, words, **settings):
    more = {name: settings.pop(name) for name in ("gears", "relations", "pivot", "group", "name", "input") if name in settings}
    return thing(settings.pop("kind", "text"), id, position, box, text=words, format=dict(dict(size=24, color="#203040ff", autoSize="none", align="center", valign="middle", lineSpacing=3), **settings), **more)


def relation(*kinds, target=-1):
    return dict(target=target, kinds=[dict(kind=kind) for kind in kinds])


def badge(size, color, edge):
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size[0] - 1, size[1] - 1), color)
    # One marked corner shows whether a picture was turned or mirrored.
    draw.polygon([(0, 0), (size[0] // 2, 0), (0, size[1] // 2)], edge)
    return image


def packages(package=package, clockwise=False):
    """Both packages, as ``package`` writes them, and the two atlas pictures. ``clockwise``: the turned picture as publishers for Cocos store it."""
    atlas, shared = Image.new("RGBA", (256, 128)), Image.new("RGBA", (128, 64))
    panel = badge((48, 48), "#f0e0c0", "#a06030")
    atlas.paste(panel, (0, 0))
    star = badge((40, 24), "#ffd040", "#d02020")
    atlas.paste(star.transpose(Image.ROTATE_270 if clockwise else Image.ROTATE_90), (50, 0))  # The publisher for Unity turns counterclockwise.
    dot = badge((20, 20), "#4080e0", "#ffffff")
    atlas.paste(dot, (80, 0))
    for index, color in enumerate(("#e04040", "#40c040", "#4040e0")):
        atlas.paste(Image.new("RGBA", (16, 16), color), (100 + index * 18, 0))
    for index, char in enumerate("12"):
        digit = Image.new("RGBA", (14, 20))
        ImageDraw.Draw(digit).rectangle((5 - index * 4, 2, 8 + index * 4, 17), "#ffffff")
        atlas.paste(digit, (160 + index * 16, 0))
    shared.paste(badge((60, 30), "#60b060", "#205020"), (0, 0))
    shared.paste(badge((60, 30), "#a0e0a0", "#205020"), (62, 0))

    button = component("btn0", (60, 30), [
        thing("image", "n0", (0, 0), (60, 30), source=dict(item="face"), gears=[dict(kind="display", controller=0, pages=["0"])], relations=[relation("width", "height")]),
        thing("image", "n1", (0, 0), (60, 30), source=dict(item="lit"), gears=[dict(kind="display", controller=0, pages=["1"])], relations=[relation("width", "height")]),
        text("n2", (0, 0), (60, 30), "Go", name="title", size=18, color="#ffffffff", relations=[relation("width", "height")]),
    ], name="PlainButton", extension="button", opaque=True, controllers=[dict(name="button", pages=[UP, DOWN])], behaviour=dict(mode="common", downEffect="scale", downEffectValue=0.9))
    tab = component("tab0", (60, 30), button["component"]["objects"], name="TabButton", extension="button", opaque=True, controllers=[dict(name="button", pages=[UP, DOWN])],
                    behaviour=dict(mode="radio"))
    parts = package([button, tab, dict(kind="image", id="face", name="face", size=[60, 30], scale9=[10, 10, 40, 10]), dict(kind="image", id="lit", name="lit", size=[60, 30], scale9=[10, 10, 40, 10]),
                     dict(kind="atlas", id="atlas0", file="atlas0.png", size=[128, 64])],
                    dict(face=dict(atlas="atlas0", rect=[0, 0, 60, 30]), lit=dict(atlas="atlas0", rect=[62, 0, 60, 30])), id=SHARED, name="Shared")

    row = component("row0", (180, 40), [
        thing("graph", "n0", (0, 0), (180, 38), graph=dict(kind="rect", line=2, lineColor="#203040ff", fillColor="#ffffffff", corners=[8.0, 8.0, 8.0, 8.0]), relations=[relation("width", "height")]),
        thing("loader", "n1", (6, 8), (24, 24), name="icon", url=f"ui://{MAIN}star", align="center", valign="middle", fit="scale", **PLAIN),
        text("n2", (36, 4), (140, 30), "row", name="title", size=20, align="left"),
    ], name="Row", extension="label", behaviour={})
    bar = component("bar0", (200, 24), [
        thing("graph", "n0", (0, 0), (200, 24), graph=dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#203040ff"), relations=[relation("width", "height")]),
        thing("graph", "n1", (2, 2), (196, 20), name="bar", graph=dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#40c080ff")),
        text("n2", (0, 0), (200, 24), "", name="title", size=16, color="#ffffffff", relations=[relation("width", "height")]),
    ], name="Bar", extension="progressbar", behaviour=dict(title="value-max"))
    grip = component("grip", (24, 24), [thing("graph", "n0", (0, 0), (24, 24), graph=dict(kind="ellipse", line=2, lineColor="#203040ff", fillColor="#ffffffff"))], name="Grip", extension="button",
                     opaque=True, behaviour=dict(mode="common"))
    slider = component("sld0", (200, 24), [
        thing("graph", "n0", (0, 8), (200, 8), name="bar", graph=dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#4080e0ff")),
        thing("button", "n1", (188, 0), name="grip", source=dict(item="grip"), relations=[relation("right-right", target=0)]),
    ], name="VolumeSlider", extension="slider", behaviour=dict(title="percent"))
    bubble = component("bub0", (120, 40), [
        thing("graph", "n0", (0, 0), (120, 40), graph=dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#ffffc0ff"), relations=[relation("width", "height")]),
        text("n1", (10, 5), (100, 30), "short", name="words", size=20, autoSize="both", align="left", valign="top"),
    ], name="Bubble", relations=[relation("width", target=1)])
    window = component("main", (400, 600), [
        thing("image", "n0", (0, 0), (400, 600), name="frame", source=dict(item="panel"), relations=[relation("width", "height")]),
        text("n1", (0, 10), (400, 40), "[b]Title[/b] [color=#c02020]red[/color]", name="heading", kind="richtext", ubb=True, size=28, outline=dict(color="#ffffffff", width=2.0), relations=[relation("width")]),
        thing("image", "n2", (20, 60), name="star", source=dict(item="star"), pivot=dict(x=.5, y=.5, anchor=False)),
        thing("image", "n3", (80, 60), (40, 24), name="starBack", source=dict(item="star"), flip="horizontal"),
        thing("component", "n4", (20, 100), name="spot", source=dict(item="msk0")),
        thing("component", "n5", (140, 100), name="veil", source=dict(item="hol0")),
        thing("list", "n6", (20, 220), (200, 130), name="rows", list=dict(layout="single-column", overflow="scroll", lineGap=4, autoResizeItem=True), scroll=dict(direction="vertical", flags=["bouncebackOff"]),
              defaultItem=f"ui://{MAIN}row0", items=[dict(title="one"), dict(title="two", icon=f"ui://{MAIN}dot"), dict(title="three"), dict(title="four")]),
        thing("button", "n7", (240, 220), (120, 40), name="ok", source=dict(item="btn0", package=SHARED), control="button", title="Start", titleColor="#ffff00ff", relations=[relation("right-right")]),
        thing("button", "n8", (240, 280), name="first", source=dict(item="tab0", package=SHARED), control="button", title="A", related=dict(controller=0, page="0"), selected=True),
        thing("button", "n9", (310, 280), name="second", source=dict(item="tab0", package=SHARED), control="button", title="B", related=dict(controller=0, page="1")),
        thing("image", "n10", (240, 330), name="mark", source=dict(item="dot"), gears=[dict(kind="xy", controller=0, values={"0": [240, 330], "1": [310, 330]}),
                                                                                       dict(kind="color", controller=0, values={"1": dict(color="#ff8080ff", outline="#000000ff")},
                                                                                            default=dict(color="#ffffffff", outline="#000000ff"))]),
        thing("progressbar", "n11", (20, 380), name="life", source=dict(item="bar0"), control="progressbar", value=30, max=120),
        thing("slider", "n12", (20, 420), name="volume", source=dict(item="sld0"), control="slider", value=25, max=100),
        thing("movieclip", "n13", (240, 380), name="blink", source=dict(item="clip"), playing=True),
        text("n14", (280, 380), (80, 30), "1212", name="score", font=f"ui://{MAIN}font", size=20, align="left"),
        thing("component", "n15", (20, 460), name="bubble", source=dict(item="bub0"), changes=[dict(object="words", property="text", value="a longer sentence")]),
        text("n16", (20, 520), (200, 40), None, name="entry", kind="inputtext", input=dict(prompt="type here", maxLength=12), size=20, align="left"),
        text("n17", (20, 570), (60, 20), "only second", name="note", size=14, autoSize="both", gears=[dict(kind="display", controller=0, pages=["1"])]),
        thing("loader", "n18", (300, 60), (60, 24), name="badge", url=f"ui://{MAIN}star", align="right", valign="top", fit="none", **PLAIN),
    ], name="MainWindow", opaque=True, controllers=[dict(name="tab", pages=[dict(id="0", name="first"), dict(id="1", name="second")])],
        transitions=[dict(name="open", autoPlay=True, items=[
            dict(action="scale", time=0, object=2, tween=dict(duration=.5, ease="back-out"), start=dict(x=0, y=0), end=dict(x=1, y=1)),
            dict(action="alpha", time=0, object=7, tween=dict(duration=.3, ease="quad-out"), start=dict(value=0), end=dict(value=1)),
            dict(action="xy", time=.1, object=-1, tween=dict(duration=.4, ease="cubic-out"), start=dict(x=0, y=50), end=dict(x=0, y=0)),
            dict(action="visible", time=.2, object=3, value=dict(visible=True))]),
            dict(name="turn", times=-1, items=[dict(action="rotation", time=0, object=2, tween=dict(duration=2, ease="linear", repeat=-1), start=dict(value=0), end=dict(value=360))])])
    masked = component("msk0", (100, 100), [
        thing("graph", "n0", (10, 10), (80, 80), name="shape", graph=dict(kind="ellipse", line=0, lineColor="#000000ff", fillColor="#ffffffff")),
        thing("image", "n1", (0, 0), (100, 100), source=dict(item="panel")), thing("image", "n2", (40, 40), source=dict(item="dot")),
    ], name="RoundSpot", mask=dict(object=0))
    holed = component("hol0", (100, 100), [
        thing("graph", "n0", (0, 0), (100, 100), graph=dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#000000a0")),
        thing("graph", "n1", (30, 30), (40, 40), name="hole", graph=dict(kind="rect", line=0, lineColor="#000000ff", fillColor="#ffffffff")),
    ], name="DarkVeil", mask=dict(object=1, reversed=True))
    items = [window, row, bar, grip, slider, bubble, masked, holed,
             dict(kind="image", id="panel", name="panel", size=[48, 48], scale9=[16, 16, 16, 16]), dict(kind="image", id="star", name="star", size=[40, 24]), dict(kind="image", id="dot", name="dot", size=[24, 26]),
             *(dict(kind="image", id=f"d{char}", name=f"digit{char}", size=[14, 20]) for char in "12"),
             dict(kind="movieclip", id="clip", name="blink", size=[20, 20], clip=dict(interval=100, frames=[dict(rect=[index * 2, 2, 16, 16], delay=0, sprite=f"f{index}") for index in range(3)])),
             dict(kind="font", id="font", name="digits", font=dict(tint=True, resizable=True, size=20, lineHeight=20, glyphs=[dict(char=char, image=f"d{char}", size=[14, 20], advance=15) for char in "12"])),
             dict(kind="atlas", id="atlas0", file="atlas0.png", size=[256, 128])]
    sprites = dict(panel=dict(atlas="atlas0", rect=[0, 0, 48, 48]), star=dict(atlas="atlas0", rect=[50, 0, 40, 24] if clockwise else [50, 0, 24, 40], rotated=True), dot=dict(atlas="atlas0", rect=[80, 0, 20, 20], offset=[2, 4], size=[24, 26]),
                   **{f"f{index}": dict(atlas="atlas0", rect=[100 + index * 18, 0, 16, 16]) for index in range(3)}, **{f"d{char}": dict(atlas="atlas0", rect=[160 + index * 16, 0, 14, 20]) for index, char in enumerate("12")})
    return package(items, sprites, id=MAIN, name="Sample", dependencies=[dict(id=SHARED, name="Shared")]), parts, atlas, shared


def write(folder, clockwise=False):
    """The source as published: each package beside its atlas."""
    main, parts, atlas, shared = packages(clockwise=clockwise)
    home = folder / "res/ui"
    home.mkdir(parents=True)
    (home / "Sample.bin").write_bytes(main)
    (home / "Shared.bin").write_bytes(parts)
    atlas.save(home / "Sample_atlas0.png")
    shared.save(home / "Shared_atlas0.png")
    (folder / "game.json").write_text(json.dumps(dict(orientation="portrait")), encoding="utf-8", newline="\n")
    return folder


def write_early(folder):
    """The same source as an early editor published it: zip files, and a text file beside each."""
    from tests.recovery import fairygui_xml

    def zipped(items, sprites, id, name, dependencies=()):
        return fairygui_xml.package(items, sprites, id, name)

    main, parts, atlas, shared = packages(zipped)
    home = folder / "res/ui"
    home.mkdir(parents=True)
    for name, (raw, places), picture in (("Sample", main, atlas), ("Shared", parts, shared)):
        (home / f"{name}.bytes").write_bytes(raw)
        (home / f"{name}@sprites.txt").write_text(places, encoding="utf-8", newline="\n")
        picture.save(home / f"{name}@atlas0.png")
    (folder / "game.json").write_text(json.dumps(dict(orientation="portrait")), encoding="utf-8", newline="\n")
    return folder
