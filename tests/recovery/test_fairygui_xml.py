"""The packages of early FairyGUI editors: the same interface read from both forms, every attribute on its own, and damaged packages."""
import io
import json
import zipfile

import pytest
from jsonschema import Draft202012Validator
from PIL import Image

from grea.commands.interface import route
from grea.contracts.interface_packages import PACKAGES_DOCUMENT
from grea.recovery.fairygui.binary import FormatProblem
from grea.recovery.fairygui.find import Source, listing
from grea.recovery.fairygui.pictures import atlas_picture
from grea.recovery.fairygui.xml_reader import XmlPackage, color, is_package
from tests.recovery import fairygui_sample as sample


def zipped(resources, id="pkg00001", name="Test", sprites="", **files):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("package.xml", f'<packageDescription id="{id}" name="{name}"><resources>{resources}</resources></packageDescription>')
        for file, text in files.items():
            archive.writestr(file.replace("_", ".", 1), text)
    return XmlPackage(raw.getvalue(), sprites)


def component(inside="", **attributes):
    """``(package, component)`` of one component written as XML."""
    own = " ".join(f'{name}="{value}"' for name, value in dict(size="100,50", **attributes).items())
    package = zipped('<component id="c1" name="Main" path="/" size="100,50" exported="true"/><image id="i1" name="pic" size="10,20"/>', c1_xml=f"<component {own}>{inside}</component>")
    return package, package.component(package.by_id["c1"])


def shown(inside, states=""):
    package, value = component(f"{states}<displayList>{inside}</displayList>")
    assert package.problems == []
    return value["objects"]


STATES = '<controller name="c" pages="0,up,1,,2,down" selected="1"/>'


def test_the_sample_is_the_same_in_both_forms(tmp_path):
    binary, early = Source(sample.write(tmp_path / "a")), Source(sample.write_early(tmp_path / "b"))

    def plain(value):
        """Without what the two forms write differently: how a control is called, and settings newer than the early editors."""
        if isinstance(value, dict):
            kind = {"button": "component", "progressbar": "component", "slider": "component"}
            return {key: kind.get(entry, entry) if key == "type" else plain(entry) for key, entry in value.items() if key not in ("strikethrough", "resize", "sprite", "range", "exported")}
        return [plain(entry) for entry in value] if isinstance(value, list) else pytest.approx(value) if isinstance(value, float) else value

    assert binary.packages.keys() == early.packages.keys()
    for key, one in binary.packages.items():
        other = early.packages[key]
        assert (other.package.problems, other.package.version, sorted(other.files)) == ([], None, sorted(one.files))
        assert plain(one.package.by_id) == plain(other.package.by_id)
        for item in one.package.items:
            if item["kind"] == "component":
                assert plain(one.component(item)) == plain(other.component(other.package.by_id[item["id"]])), item["name"]
    assert early.packages[sample.MAIN].package.dependencies == [dict(id=sample.SHARED, name=None)]


def test_the_sample_converts_to_the_same_project(tmp_path, capsys):
    made = {}
    for name, write in (("binary", sample.write), ("early", sample.write_early)):
        code = route(["source", "convert-fairygui", "--source", str(write(tmp_path / name)), "--output", str(tmp_path / (name + " project"))])
        assert code == 1  # no Editor was given
        project = tmp_path / (name + " project")
        plan = next(project.rglob("interface-plan.json"))
        files = {path.relative_to(project).as_posix(): path.read_bytes() for path in project.rglob("*.png")}
        made[name] = json.loads(plan.read_text(encoding="utf-8")), files
        capsys.readouterr()
    assert made["binary"][1] == made["early"][1] and len(made["early"][1]) > 5
    assert made["binary"][0] == made["early"][0]


def test_the_listing_names_the_form(tmp_path):
    source = Source(sample.write_early(tmp_path / "s"))
    document = listing(source)
    Draft202012Validator(PACKAGES_DOCUMENT).validate(document)
    assert document["status"] == "ok" and {(row["format"], row["version"]) for row in document["packages"]} == {("xml", None)}


def test_text():
    words, richer, typed = shown(
        '<text id="n1" name="a" xy="1,-2" size="30,40" text="hi&#10;there" fontSize="20" color="#112233"/>'
        '<richtext id="n2" name="b" xy="0,0" size="1,1" text="" font="Some Font" fontSize="8" color="#80112233" align="right" vAlign="bottom" leading="-5" letterSpacing="2" ubb="true" autoSize="shrink" '
        'underline="true" italic="true" bold="true" singleLine="true" strokeColor="#000000" strokeSize="2" shadowColor="#010203" shadowOffset="1.5,1" vars="true" autoClearText="true"/>'
        '<text id="n3" name="c" xy="0,0" input="true" prompt="type" restrict="[0-9]" maxLength="6" keyboardType="4" password="true" fontSize="8"/>')
    assert words == dict(type="text", id="n1", name="a", position=[1, -2], size=[30, 40], text="hi\nthere", format=dict(
        font=None, size=20, color="#112233ff", align="left", valign="top", lineSpacing=3, letterSpacing=0, ubb=False, autoSize="both", underline=False, italic=False, bold=False, singleLine=False))
    assert richer["format"] == dict(font="Some Font", size=8, color="#11223380", align="right", valign="bottom", lineSpacing=-5, letterSpacing=2, ubb=True, autoSize="shrink", underline=True, italic=True,
                                    bold=True, singleLine=True, outline=dict(color="#000000ff", width=2.0), shadow=dict(color="#010203ff", offset=[1.5, 1.0]), variables=True)
    assert (typed["type"], typed["input"]) == ("inputtext", dict(prompt="type", restrict="[0-9]", maxLength=6, keyboard=4, password=True))


def test_what_all_objects_have():
    group, image = shown('<group id="g" name="all" xy="0,0" size="9,9" advanced="true" layout="hz" lineGap="3" colGap="4" excludeInvisibles="true"/>'
                         '<image id="n1" name="pic" src="i1" xy="1,2" group="g" restrictSize="1,2,3,4" scale=".5,-1" skew="0,5" pivot="0.5,1" anchor="true" alpha=".25" rotation="-45" visible="false" '
                         'touchable="false" grayed="true" blend="add" filter="color" filterData="0.1,0,0,0.5" customData="note" tooltips="tip" fileName="x.png" color="#ff0000" flip="vt" '
                         'fillMethod="radial360" fillOrigin="3" fillClockwise="false" fillAmount="70"><relation target="" sidePair="width-width,top-top%"/><relation target="g" sidePair="leftext-left"/></image>')
    assert group == dict(type="group", id="g", name="all", position=[0, 0], size=[9, 9], layout="horizontal", lineGap=3, columnGap=4, excludeInvisibles=True, autoSizeDisabled=False, mainGrid=-1)
    assert image == dict(
        type="image", source=dict(item="i1"), id="n1", name="pic", position=[1, 2], limits=dict(minWidth=1, maxWidth=2, minHeight=3, maxHeight=4), scale=[0.5, -1.0], skew=[0.0, 5.0],
        pivot=dict(x=0.5, y=1.0, anchor=True), alpha=0.25, rotation=-45.0, visible=False, touchable=False, grayed=True, blend="add",
        colorFilter=dict(brightness=0.1, contrast=0.0, saturation=0.0, hue=0.5), data="note", tooltip="tip", group=0,
        relations=[dict(target=-1, kinds=[dict(kind="width"), dict(kind="top-top", percent=True)]), dict(target=0, kinds=[dict(kind="leftext-left")])],
        color="#ff0000ff", flip="vertical", fill=dict(method="radial360", origin=3, clockwise=False, amount=0.7))


def test_shapes_and_loaders():
    plain, round_, corners, empty, loader = shown(
        '<graph id="a" name="a" xy="0,0" type="rect" fillColor="#4d010203"/><graph id="b" name="b" xy="0,0" type="eclipse" lineSize="0" lineColor="#ffa0a0a0"/>'
        '<graph id="c" name="c" xy="0,0" type="rect" corner="8"/><graph id="d" name="d" xy="0,0"/>'
        '<loader id="e" name="e" xy="0,0" url="ui://pkg00001i1" align="center" vAlign="middle" fill="scaleNoBorder" autoSize="true" shrinkOnly="true" playing="false" frame="2"/>')
    assert plain["graph"] == dict(kind="rect", line=1, lineColor="#000000ff", fillColor="#0102034d")
    assert round_["graph"] == dict(kind="ellipse", line=0, lineColor="#a0a0a0ff", fillColor="#ffffffff")
    assert corners["graph"]["corners"] == [8.0] * 4 and empty["graph"] == dict(kind="none")
    assert {key: loader[key] for key in ("url", "align", "valign", "fit", "autoSize", "shrinkOnly", "playing", "frame")} == dict(
        url="ui://pkg00001i1", align="center", valign="middle", fit="scale-no-border", autoSize=True, shrinkOnly=True, playing=False, frame=2)


def test_what_changes_with_a_page():
    gears = shown('<text id="n" name="n" xy="0,0" fontSize="8"><gearDisplay controller="c" pages="0,2"/><gearDisplay2 controller="c" pages="1" condition="1"/>'
                  '<gearXY controller="c" pages="0,1" values="1,2|-" default="5,6" tween="true" duration=".2"/><gearSize controller="c" pages="1" values="10,20,1,0.5"/>'
                  '<gearLook controller="c" pages="1" values="0.5,90,1,0" default="1,0,0,1"/><gearColor controller="c" pages="1" values="#112233,#445566"/>'
                  '<gearText controller="c" pages="0,1" values="a|"/><gearText controller="c" pages="1"/><gearIcon controller="c" pages="1" values="ui://x"/><gearFontSize controller="c" pages="1" values="28"/>'
                  '<gearAni controller="c" pages="0,1" values="3,p|0,s"/></text>', STATES)[0]["gears"]
    assert gears == [
        dict(kind="display", controller=0, pages=["0", "2"]), dict(kind="display2", controller=0, pages=["1"], condition="or"),
        dict(kind="xy", controller=0, values={"0": [1, 2]}, default=[5, 6], tween=dict(ease="quad-out", duration=0.2, delay=0.0)),
        dict(kind="size", controller=0, values={"1": dict(size=[10, 20], scale=[1.0, 0.5])}),
        dict(kind="look", controller=0, values={"1": dict(alpha=0.5, rotation=90.0, grayed=True, touchable=False)}, default=dict(alpha=1.0, rotation=0.0, grayed=False, touchable=True)),
        dict(kind="color", controller=0, values={"1": dict(color="#112233ff", outline="#445566ff")}), dict(kind="text", controller=0, values={"0": "a", "1": ""}),
        dict(kind="text", controller=0, values={"1": ""}), dict(kind="icon", controller=0, values={"1": "ui://x"}), dict(kind="fontsize", controller=0, values={"1": 28}),
        dict(kind="animation", controller=0, values={"0": dict(playing=True, frame=3), "1": dict(playing=False, frame=0)})]


def test_lists():
    one, flow = shown(
        '<list id="a" name="a" xy="0,0" overflow="scroll" scroll="horizontal" scrollBar="hidden" scrollBarFlags="1032" scrollBarMargin="1,2,3,4" scrollBarRes=",ui://h" ptrRes="ui://top," margin="0,0,5,0" '
        'clipSoftness="0,120" selectionMode="multipleSingleClick" selectionController="c" pageController="c" defaultItem="ui://row" lineGap="5" scrollItemToViewOnClick="false">'
        '<item title="x" icon="ui://i" name="first" controllers="k,1"><property target="t" propertyId="0" value="v"/></item><item/></list>'
        '<list id="b" name="b" xy="0,0" layout="pagination" lineItemCount="4" lineItemCount2="3" colGap="2" align="center" vAlign="middle" renderOrder="descent"/>', STATES)
    assert one["list"] == dict(layout="single-column", selection="multiple-single-click", align="left", valign="top", lineGap=5, columnGap=0, lines=0, columns=0, autoResizeItem=True, renderOrder="ascent",
                               apex=0, margin=dict(top=0, bottom=0, left=5, right=0), overflow="scroll", clipSoftness=[0, 120], scrollToItem=False, foldInvisible=False)
    assert one["scroll"] == dict(direction="horizontal", bars="hidden", flags=["pageMode", "floating"], barMargin=dict(top=1, bottom=2, left=3, right=4), horizontalBar="ui://h", header="ui://top")
    assert (one["selectionController"], one["pageController"], one["defaultItem"]) == (0, 0, "ui://row")
    assert one["items"] == [dict(title="x", icon="ui://i", name="first", controllerPages=[dict(controller="k", page="1")], changes=[dict(object="t", property="text", value="v")]), {}]
    assert (flow["list"]["columns"], flow["list"]["lines"], flow["list"]["autoResizeItem"], flow["list"]["renderOrder"], "scroll" in flow) == (4, 3, False, "descent", False)


def test_controls():
    button, label, box, bar = shown(
        '<component id="a" name="a" src="b1" pkg="pkg00002" xy="0,0" controller="c1,0,c2,3"><Button title="go" selectedTitle="on" icon="ui://i" titleColor="#010203" titleFontSize="9" controller="c" page="2" '
        'checked="true" volume="50"/></component><component id="b" name="b" src="b1" pkg="pkg00001" xy="0,0"><Label title="t" prompt="p"/></component>'
        '<component id="c" name="c" src="b1" xy="0,0"><ComboBox title="t" direction="up" selectionController="c" visibleItemCount="5"><item title="one" value="1"/></ComboBox></component>'
        '<component id="d" name="d" src="b1" xy="0,0"><ProgressBar value="5" max="20" min="1"/></component>', STATES)
    assert button == dict(type="component", source=dict(item="b1", package="pkg00002"), id="a", name="a", position=[0, 0], controllerPages=[dict(controller="c1", page="0"), dict(controller="c2", page="3")],
                          control="button", title="go", selectedTitle="on", icon="ui://i", titleColor="#010203ff", titleSize=9, related=dict(controller=0, page="2"), soundVolume=0.5, selected=True)
    assert (label["source"], label["control"], label["title"], label["input"]["prompt"]) == (dict(item="b1"), "label", "t", "p")
    assert {key: box[key] for key in ("items", "popup", "visibleItems", "selectionController")} == dict(items=[dict(title="one", value="1", icon=None)], popup="up", visibleItems=5, selectionController=0)
    assert (bar["value"], bar["max"], bar["min"]) == (5, 20, 1)


def test_the_component_itself():
    package, value = component(
        '<controller name="c" pages="0,,1,on" autoRadioGroupDepth="true"><action type="play_transition" fromPage="" toPage="0,1" transition="t0" repeat="-1" delay="1.25" stopOnExit="true"/>'
        '<action type="change_page" fromPage="1" toPage="" objectId="n1" controller="k" targetPage="2"/></controller>'
        '<displayList><graph id="n1" name="n1" xy="0,0" type="rect"/></displayList><Slider titleType="valueAndmax" reverse="true" wholeNumbers="true" changeOnClick="false"/><relation target="n1" sidePair="width"/>'
        '<customProperty target="x" propertyId="0" label="y"/>',
        extention="Slider", opaque="false", mask="n1", reversedMask="true", overflow="scroll", scroll="both", margin="1,2,3,4", clipSoftness="5,6", restrictSize="1,0,0,9", pivot="0.5,0.5", hitTest="i1,3,4",
        customData="d", designImage="ui://x", adaptationTest="FitSize")
    assert package.problems == []
    assert value["controllers"] == [dict(name="c", radioDepth=True, pages=[dict(id="0", name=""), dict(id="1", name="on")], home=0, actions=[
        {"from": [], "to": ["0", "1"], "kind": "play-transition", "transition": "t0", "times": -1, "delay": 1.25, "stopOnExit": True},
        {"from": ["1"], "to": [], "kind": "change-page", "object": "n1", "controller": "k", "page": "2"}])]
    del value["controllers"], value["objects"]
    assert value == dict(
        id="c1", name="Main", extension="slider", size=[100, 50], limits=dict(minWidth=1, maxWidth=0, minHeight=0, maxHeight=9), pivot=dict(x=0.5, y=0.5, anchor=False), margin=dict(top=1, bottom=2, left=3, right=4),
        overflow="scroll", clipSoftness=[5, 6], relations=[dict(target=0, kinds=[dict(kind="width")])], customData="d", opaque=False, mask=dict(object=0, reversed=True), hitArea=dict(item="i1", offset=[3, 4]),
        transitions=[], behaviour=dict(title="value-max", reverse=True, wholeNumbers=True, changeOnClick=False), scroll=dict(direction="both", bars="default", flags=[]))
    assert component()[1]["opaque"] is True  # what the source does not say


def test_transitions():
    package, value = component(
        '<displayList><graph id="n1" name="n1" xy="0,0"/></displayList><transition name="t" options="6" autoPlay="true" autoPlayRepeat="-1" autoPlayDelay="0.5">'
        '<item time="12" type="XY" target="n1" tween="true" startValue="-,5" endValue="1,-2" duration="24" ease="Quad.InOut" repeat="2" yoyo="true" label="a" label2="b"/>'
        '<item time="0" type="Scale" target="" tween="true" startValue="1,0.5" endValue="2,2" duration="6"/><item time="0" type="Alpha" target="n1" tween="true" startValue="0.5"/>'
        '<item time="0" type="Visible" target="n1" value="false"/><item time="0" type="Shake" target="n1" value="3,0.5"/><item time="0" type="Sound" target="" value="ui://s,50"/>'
        '<item time="0" type="Animation" target="n1" value="4,s"/><item time="0" type="Color" target="n1" value="#010203"/><item time="0" type="Transition" target="n1" value="t0,3"/></transition>'
        '<transition name="slow" frameRate="30"><item time="60" type="Text" target="n1" value="x,y"/></transition>')
    first, second = value["transitions"]
    assert package.problems == [] and {key: first[key] for key in ("options", "autoPlay", "times", "delay")} == dict(options=6, autoPlay=True, times=-1, delay=0.5)
    assert first["items"] == [
        dict(action="xy", time=0.5, object=0, label="a", tween=dict(duration=1.0, ease="quad-in-out", repeat=2, yoyo=True, endLabel="b"), start=dict(y=5.0), end=dict(x=1.0, y=-2.0)),
        dict(action="scale", time=0.0, object=-1, tween=dict(duration=0.25, ease="quad-out", repeat=0, yoyo=False), start=dict(x=1.0, y=0.5), end=dict(x=2.0, y=2.0)),
        dict(action="alpha", time=0.0, object=0, value=dict(value=0.5)),  # it has no end, so it is only set
        dict(action="visible", time=0.0, object=0, value=dict(visible=False)), dict(action="shake", time=0.0, object=0, value=dict(amplitude=3.0, duration=0.5)),
        dict(action="sound", time=0.0, object=-1, value=dict(sound="ui://s", volume=0.5)), dict(action="animation", time=0.0, object=0, value=dict(playing=False, frame=4)),
        dict(action="color", time=0.0, object=0, value=dict(color="#010203ff")), dict(action="transition", time=0.0, object=0, value=dict(transition="t0", times=3))]
    assert second["items"] == [dict(action="text", time=2.0, object=0, value=dict(text="x,y"))]


def test_items_and_where_their_pictures_lie():
    package = zipped(
        '<image id="i1" name="a" size="10,20" scale="9grid" scale9grid="1,2,3,4" gridTile="31"/><image id="i2" name="b" size="20,10" scale="tile" smoothing="false"/><image id="i3" name="big" size="900,900"/>'
        '<movieclip id="m1" name="m" size="9,9"/><font id="f1" name="f" file="f1.fnt"/><font id="f2" name="t" file="f2.fnt"/><atlas id="atlas0" file="atlas0.png" size="64,64"/>'
        '<atlas id="atlas_i3" file="atlas_i3.png" size="900,900"/><misc id="x" name="x" file="x.txt"/>',
        sprites="//FairyGUI atlas sprites.\r\ni1 0 1 2 20 10 1\r\ni2 0 30 0 16 8 0 2 1 20 10\ni3 -1 0 0 900 900 0\nm1_0 0 0 40 5 5 0\nbroken 0 x\n",
        m1_xml='<movieclip interval="83" swing="true" repeatDelay="5" frameCount="2"><frames><frame rect="0,1,5,5" addDelay="166"/><frame rect="0,0,0,0"/></frames></movieclip>',
        f1_fnt="info size=24 colored=true\r\nchar id=49 img=i1 xoffset=1 yoffset=-2 xadvance=0\r\nchar id=50 img=gone\r\n",
        f2_fnt="info face=\"Some Font\" size=30 resizable=true\ncommon lineHeight=36 xadvance=20\nchar id=65 x=1 y=2 width=3 height=4 xoffset=5 yoffset=6 xadvance=7 page=0 chnl=15\n")
    items = package.by_id
    assert (items["i1"]["scale9"], items["i1"]["tileGrid"], items["i2"]["tiled"], items["i2"]["smooth"]) == ([1, 2, 3, 4], 31, True, False)
    assert package.sprites["i1"] == dict(atlas="atlas0", rect=[1, 2, 20, 10], rotated=True, offset=[0, 0], size=[10, 20], turn="counterclockwise")
    assert (package.sprites["i2"]["offset"], package.sprites["i2"]["size"], package.sprites["i3"]["atlas"]) == ([2, 1], [20, 10], "atlas_i3")
    assert items["m1"]["clip"] == dict(interval=83, swing=True, repeatDelay=5, frames=[dict(rect=[0, 1, 5, 5], delay=166, sprite="m1_0"), dict(rect=[0, 0, 0, 0], delay=0, sprite=None)])
    assert items["f1"]["font"] == dict(ttf=False, tint=True, resizable=False, channels=False, size=24, advance=0, lineHeight=0, glyphs=[
        dict(char="1", image="i1", source=[0, 0], offset=[1, -2], size=[10, 20], advance=0, channel=0)])
    assert items["f2"]["font"]["ttf"] and items["f2"]["font"]["glyphs"][0] == dict(char="A", image=None, source=[1, 2], offset=[5, 6], size=[3, 4], advance=7, channel=0)
    assert package.problems == ["Line 6 of the sprites file is not understood: 'broken 0 x'", "Font f: the picture gone of character 50 is not in the package"]


def test_nothing_is_left_out_in_silence():
    package, value = component(
        '<displayList><image id="n1" name="p" src="i1" xy="0,0" wobble="1" size="big"><gearXY controller="no" pages="0" values="1,2"/><gearSize controller="c" pages="0" values="wide"/>'
        '<relation target="gone" sidePair="width"/><halo/></image><image id="n2" name="q" src="i1" xy="0,0" wobble="2"/><hologram id="h"/></displayList><controller name="c" pages="0,"/>'
        '<transition name="t"><item time="0" type="Dance" target="n1"/><item time="0" type="Alpha" target="n1" value="soon"/></transition>')
    assert len(value["objects"]) == 2 and "size" not in value["objects"][0] and value["transitions"][0]["items"] == []
    assert set(package.problems) == {
        "Unknown object hologram, first in Main", "Main: size of image has the value 'big', which is not understood", "Main: a gear names the controller 'no', which does not exist",
        "Main: the values 'wide' of gearSize are not understood", "Main: a relation names the object gone, which does not exist", "Unknown element halo of image, first in Main",
        "Unknown attribute wobble of image, first in Main", "Unknown transition action Dance, first in Main", "Main: the value 'soon' of a transition (alpha) is not understood"}


def test_colours():
    assert (color("#ABCDEF"), color("#80010203")) == ("#abcdefff", "#01020380")
    for text in ("red", "#12345", ""):
        with pytest.raises(ValueError):
            color(text)


def test_packages_that_cannot_be_read(tmp_path):
    with pytest.raises(FormatProblem):
        XmlPackage(b"PK\3\4 cut")
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("package.xml", '<!DOCTYPE a [<!ENTITY b "c">]><packageDescription id="a"/>')
    with pytest.raises(FormatProblem, match="document type"):
        XmlPackage(raw.getvalue())
    package = zipped('<component id="c1" name="Lost" size="1,1"/><component id="c2" name="Bad" size="1,1"/>', c2_xml="<component")
    assert len(package.problems) == 2 and "c1.xml is not in the package" in package.problems[0] and package.problems[1].startswith("c2.xml:")
    for item in package.items:
        with pytest.raises(FormatProblem):
            package.component(item)


def test_damage_inside_the_zip_costs_one_component():
    text = "<component size='1,1'>" + "<!-- some words that are packed -->" * 20 + "</component>"
    raw = zipped('<component id="c1" name="Hurt" size="1,1"/><component id="c2" name="Whole" size="1,1"/>', c1_xml=text, c2_xml=text.replace("words", "other")).data
    place = raw.index(b"some words")
    package = XmlPackage(raw[:place] + b"X" + raw[place + 1:], "")
    assert len(package.problems) == 1 and package.problems[0].startswith("c1.xml cannot be unpacked")
    assert package.component(package.by_id["c2"])["size"] == [1, 1]


def test_other_zip_files_are_passed_over_and_a_damaged_package_is_not(tmp_path):
    folder = sample.write_early(tmp_path / "s")
    with zipfile.ZipFile(folder / "other.zip", "w") as archive:
        archive.writestr("readme.txt", "x" * 100)
    (folder / "cut.zip").write_bytes((folder / "other.zip").read_bytes()[:60])
    assert not is_package(folder / "other.zip") and not is_package(folder / "cut.zip")
    with zipfile.ZipFile(folder / "bad.bytes", "w") as archive:
        archive.writestr("package.xml", "<packageDescription")
    (folder / "res/ui/Shared@sprites.txt").unlink()
    document = listing(Source(folder))
    assert document["status"] == "partial" and [row["file"] for row in document["unreadable"]] == ["bad.bytes"]
    problems = {row["name"]: row["problems"] for row in document["packages"]}
    assert problems == {"Sample": [], "Shared": ["The file Shared@sprites that says where the pictures lie was not found"]}


def test_opacity_in_a_file_of_its_own(tmp_path):
    folder = sample.write_early(tmp_path / "s")
    file = folder / "res/ui/Shared@atlas0.png"
    whole = Image.open(file).convert("RGBA")
    whole.convert("RGB").save(file)
    grey = whole.getchannel("A")
    Image.merge("RGB", [grey] * 3).save(folder / "res/ui/Shared@atlas0!a.png")
    source = Source(folder)
    found = source.packages[sample.SHARED]
    assert found.alphas == {"atlas0": folder / "res/ui/Shared@atlas0!a.png"}
    assert atlas_picture(found.files["atlas0"], found.alphas["atlas0"]).getchannel("A").tobytes() == grey.tobytes()
    row, = [row for row in listing(source)["packages"] if row["name"] == "Shared"]
    assert row["atlases"] == [dict(file="atlas0.png", size=[128, 64], found=True, separateAlpha=True)]
    Image.merge("RGB", [grey] * 3).resize((64, 32)).save(folder / "res/ui/Shared@atlas0!a.png")
    assert atlas_picture(found.files["atlas0"], folder / "res/ui/Shared@atlas0!a.png").size == whole.size
