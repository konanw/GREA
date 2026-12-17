"""Clean-room Spine 3.8 binary to 4.2 JSON conversion on synthetic data (no project or editor files)."""
import contextlib
import copy
import io
import json
import struct

import pytest

from grea.commands.interface import route
from grea.recovery.assets.spine_format.binary38 import SpineFormatError, read_skeleton
from grea.recovery.assets.spine_format.json42 import convert, natural_key, unwrap_rotation

from .spine38_builder import build
from .spine38_sample import EASE, WHITE, bone, keys, sample, slot


def f32(value):
    if isinstance(value, float):
        return struct.unpack("<f", struct.pack("<f", value))[0]
    if isinstance(value, dict):
        return {k: f32(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [f32(v) for v in value]
    return value


@pytest.fixture(scope="module")
def result():
    return convert(read_skeleton(build(sample())))


def test_binary_reader_round_trips_every_section():
    assert f32(read_skeleton(build(sample()))) == f32(sample())


def test_setup_pose_bones_slots_and_constraints(result):
    bones = {b["name"]: b for b in result["bones"]}
    assert result["skeleton"]["spine"] == "4.2.43" and "fps" not in result["skeleton"]
    assert bones["body"] == dict(name="body", parent="root", length=60, rotation=30, x=10.5, y=-4.25, scaleX=1.5,
                                 color="ff0000ff")
    assert bones["hand"]["inherit"] == "noScale" and bones["free"]["inherit"] == "onlyTranslation"
    assert bones["free"]["skin"] is True and bones["arm"]["shearX"] == 5
    assert bones["target"]["color"] == "ff3f00ff" and "color" not in bones["root"]
    slots = {s["name"]: s for s in result["slots"]}
    assert slots["arm"]["dark"] == "102030" and slots["body"]["color"] == "ffeeddcc"
    assert slots["body"]["blend"] == "additive" and "blend" not in slots["back"]
    reach, single = result["ik"]
    assert reach == dict(name="reach", bones=["arm", "hand"], target="target", mix=0.75, softness=3.5,
                         bendPositive=False, stretch=True)
    assert single == dict(name="single", order=3, bones=["hand"], target="target", compress=True, stretch=True,
                          uniform=True)
    follow, pin = result["transform"]
    assert follow["mixRotate"] == 0.5 and follow["mixX"] == 0.8 and "mixY" not in follow
    assert follow["mixScaleX"] == 0.2 and follow["mixShearY"] == 0 and follow["local"] is True
    assert pin == dict(name="pin", order=4, bones=["rail"], target="root", relative=True)
    assert result["path"] == [dict(name="along", order=2, bones=["free"], target="rail", spacingMode="fixed",
                                   rotateMode="chain", rotation=90, position=0.25, spacing=12, mixRotate=0)]


def test_every_attachment_type(result):
    default, extra = result["skins"]
    a = default["attachments"]
    assert a["back"]["back"] == dict(width=200, height=100)
    # The default skin is keyed by the attachment name; the slot keeps referring to the same attachment.
    assert a["back"]["images/back-alt"] == dict(path="alt/back", x=1.5, y=-2.5, scaleX=0.5, scaleY=2, rotation=90,
                                                width=64, height=32, color="80808080")
    mesh = a["body"]["torso"]
    assert mesh["type"] == "mesh" and mesh["hull"] == 4 and mesh["color"] == "ffffff80"
    assert mesh["vertices"] == [-20, -30, 20, -30, 20, 30, -20, 30] and mesh["edges"] == [0, 2, 2, 4, 4, 6, 6, 0]
    assert a["body"]["torso-copy"] == dict(type="linkedmesh", path="torso2", parent="torso", timelines=False,
                                           width=40, height=60)
    assert a["arm"]["sleeve"]["vertices"] == [2, 2, 0, 5, 0.75, 3, 1, -2, 0.25, 1, 2, 40, 5, 1,
                                              2, 2, 20, -5, 0.5, 3, 0, 0, 0.5]
    assert a["hand"]["hand-point"] == dict(type="point", x=4, y=2, rotation=45)
    assert a["hit"]["hitbox"] == dict(type="boundingbox", vertexCount=3, vertices=[0, 0, 10, 0, 5, 8])
    assert a["clip"]["mask"]["end"] == "arm" and a["clip"]["mask"]["color"] == "ce3a3aff"
    rail = a["rail"]["rail"]
    assert rail["type"] == "path" and rail["vertexCount"] == 6 and "color" not in rail
    assert extra == dict(name="extra", bones=["free"], transform=["follow"], attachments={"body": {"torso-skin": dict(
        type="linkedmesh", name="torso-alt", color="ff00ffff", parent="torso", width=40, height=60)}})


def test_path_lengths_are_recomputed_in_setup_world_space(result):
    rail = result["skins"][0]["attachments"]["rail"]["rail"]["lengths"]
    unscaled = sample()
    unscaled["bones"][-1].update(scaleX=1.0, scaleY=1.0)
    plain = convert(read_skeleton(build(unscaled)))["skins"][0]["attachments"]["rail"]["rail"]["lengths"]
    assert len(rail) == 2 and 0 < rail[0] < rail[1]
    assert rail == pytest.approx([v / 2 for v in plain], abs=0.01)


def test_events_and_skeleton_level_defaults(result):
    assert result["events"] == {"step": dict(int=3, float=0.5, string="left"),
                                "sound": dict(audio="sfx/hit.ogg", volume=0.8, balance=-0.25)}
    events = result["animations"]["move"]["events"]
    assert events == [dict(time=0.25, name="step"),
                      dict(time=0.75, name="step", int=7, float=1.5, string="right"),
                      dict(time=1, name="sound", volume=0.5, balance=0.25)]


def test_slot_timelines_colors_and_attachment_names(result):
    slots = result["animations"]["move"]["slots"]
    rgba = slots["body"]["rgba"]
    assert rgba[0]["color"] == "ffffffff" and len(rgba[0]["curve"]) == 16
    assert rgba[0]["curve"][:4] == [0.125, 1, 0.375, 1] and rgba[0]["curve"][-4:] == [0.125, 1, 0.375, 0.5]
    assert rgba[1] == dict(time=0.5, color="ff000080", curve="stepped") and rgba[2] == dict(time=1, color="00ff00ff")
    rgba2 = slots["arm"]["rgba2"]
    assert rgba2[0]["dark"] == "000000" and len(rgba2[0]["curve"]) == 28
    assert rgba2[1] == dict(time=1, light="336699ff", dark="112233")
    assert slots["back"]["attachment"] == [dict(name="images/back-alt"), dict(time=0.5)]


def test_bone_timelines_split_curves_per_channel(result):
    bones = result["animations"]["move"]["bones"]
    assert bones["body"]["rotate"] == [dict(value=170, curve=[0.125, 170, 0.375, 190]), dict(time=0.5, value=190),
                                       dict(time=1, value=370)]
    assert bones["body"]["translate"] == [dict(curve=[0.1, 6, 0.3, 12, 0.1, -3, 0.3, -6]), dict(time=1, x=30, y=-15)]
    assert bones["arm"]["scale"][0] == dict(curve="stepped")
    assert bones["arm"]["scale"][1]["curve"] == [0.438, 1.5, 0.813, 2, 0.438, 0.5, 0.813, 0.5]
    assert bones["arm"]["shear"] == [{}, dict(time=1, x=10, y=-5)]
    # Equal neighbouring keys become stepped.
    assert result["animations"]["idle"]["bones"]["root"]["rotate"] == [dict(curve="stepped"), dict(time=1)]


def test_rotation_keys_are_unwrapped_along_the_shortest_arc():
    assert unwrap_rotation([0.0, 180.0, 0.0]) == [0.0, 180.0, 360.0]
    assert unwrap_rotation([170.0, -170.0, 10.0]) == [170.0, 190.0, 370.0]
    assert unwrap_rotation([10.0, 350.0]) == [10.0, -10.0]
    assert unwrap_rotation([339.25, 0.0]) == [-20.75, 0.0]  # the first key is brought into (-180, 180]
    assert unwrap_rotation([-144.25, 180.0, 0.0]) == [-144.25, -180.0, 0.0]


def test_editor_name_order_and_normalized_constraint_offsets():
    names = ["a_b2", "a10", "a2", "A1", "a_b10", "ab"]
    assert sorted(names, key=natural_key) == ["A1", "a2", "a10", "ab", "a_b2", "a_b10"]
    s = sample()
    s["ik"] = list(reversed(s["ik"]))
    s["transform"][1].update(shearY=360.0, rotation=270.0)
    s["skins"].append(dict(name="bones-only", bones=["rail", "free"], ik=[], transform=[], path=[], attachments={}))
    out = convert(read_skeleton(build(s)))
    assert [c["name"] for c in out["ik"]] == ["reach", "single"]
    assert out["transform"][1]["rotation"] == -90 and "shearY" not in out["transform"][1]
    assert out["skins"][-1] == dict(name="bones-only", bones=["free", "rail"])
    assert unwrap_rotation([179.99998474121094, 0.0]) == [pytest.approx(180.0), pytest.approx(360.0)]


def test_repeated_timelines_of_one_target_are_joined():
    s = sample()
    move = s["animations"][0]
    move["slots"].append(dict(slot="back", type="attachment", frames=[dict(time=0.5, name=None),
                                                                      dict(time=1.0, name="back")]))
    move["slots"].append(dict(slot="body", type="color", frames=keys((0.0, "linear", dict(color=0x00FF00FF)),
                                                                     (0.5, "linear", dict(color=WHITE)))))
    out = convert(read_skeleton(build(s)))["animations"]["move"]["slots"]
    # The repeated first key of the second attachment timeline equals the last one and is kept once.
    assert out["back"]["attachment"] == [dict(name="images/back-alt"), dict(time=0.5), dict(time=1, name="back")]
    rgba = out["body"]["rgba"]
    assert [k.get("time", 0) for k in rgba] == [0, 0.5, 1, 0, 0.5]
    assert rgba[2] == dict(time=1, color="00ff00ff", curve="stepped")


def test_constraint_deform_draw_order_timelines(result):
    move = result["animations"]["move"]
    reach, single = move["ik"]["reach"], move["ik"]["single"]
    assert reach[0]["curve"] == [0.25, 1, 0.75, 0.25, 0.25, 0, 0.75, 10]
    assert reach[1] == dict(time=1, mix=0.25, softness=10, bendPositive=False, stretch=True)
    assert single[0] == dict(mix=0.5, softness=2, curve="stepped", compress=True)
    follow = move["transform"]["follow"]
    assert follow[0]["mixX"] == 0.5 and "mixY" not in follow[0] and len(follow[0]["curve"]) == 24
    assert follow[1] == dict(time=1, mixRotate=0)
    path = move["path"]["along"]
    assert path["position"] == [dict(curve=[0.25, 0, 0.75, 1]), dict(time=1, value=1)]
    assert path["spacing"] == [dict(value=12), dict(time=1, value=20)]
    assert path["mix"][0]["curve"] == [0.25, 0, 0.75, 1, 0.25, 1, 0.75, 0.5, 0.25, 1, 0.75, 0.5]
    deform = move["attachments"]["default"]
    assert deform["body"]["torso"]["deform"] == [dict(curve=[0.125, 0, 0.375, 1]),
                                                dict(time=0.5, offset=2, vertices=[5, -2.5, 0, 0, 1.25, 3]),
                                                dict(time=1)]
    assert deform["arm"]["sleeve"]["deform"][0]["vertices"] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert move["drawOrder"] == [dict(time=0.5, offsets=[dict(slot="back", offset=2)]), dict(time=1)]


def test_zero_weight_influences_are_dropped_with_their_deform_values():
    s = sample()
    sleeve = s["skins"][0]["attachments"]["arm"]["sleeve"]
    sleeve["vertices"] = [2, 2, 0.0, 5.0, 1.0, 3, 1.0, -2.0, 0.0,
                          1, 2, 40.0, 5.0, 1.0,
                          2, 2, 20.0, -5.0, 0.5, 3, 0.0, 0.0, 0.5]
    out = convert(read_skeleton(build(s)))
    assert out["skins"][0]["attachments"]["arm"]["sleeve"]["vertices"] == [1, 2, 0, 5, 1, 1, 2, 40, 5, 1,
                                                                           2, 2, 20, -5, 0.5, 3, 0, 0, 0.5]
    deform = out["animations"]["move"]["attachments"]["default"]["arm"]["sleeve"]["deform"]
    assert deform[0]["vertices"] == [1, 2, 5, 6, 7, 8, 9, 10]


def test_bezier_handles_follow_key_span_and_value_range():
    s = sample()
    s["animations"] = [dict(name="a", slots=[], ik=[], transform=[], path=[], deform=[], drawOrder=[], events=[],
                            bones=[dict(bone="arm", type="translate", frames=keys(
                                (1.0, EASE, dict(x=10.0, y=-10.0)), (3.0, "linear", dict(x=30.0, y=10.0))))])]
    frames = convert(read_skeleton(build(s)))["animations"]["a"]["bones"]["arm"]["translate"]
    assert frames[0] == dict(time=1, x=10, y=-10, curve=[1.5, 10, 2.5, 30, 1.5, -10, 2.5, 10])


def test_invalid_binary_data_is_rejected():
    data = build(sample())
    with pytest.raises(SpineFormatError):
        read_skeleton(data[:-3])
    with pytest.raises(SpineFormatError, match="trailing"):
        read_skeleton(data + b"\0")
    other = copy.deepcopy(sample())
    other["skeleton"]["spine"] = "4.0.64"
    with pytest.raises(SpineFormatError, match="3.8"):
        read_skeleton(build(other))


def run(arguments):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route(arguments)
    return code, json.loads(output.getvalue())


def test_command_converts_a_directory_and_reports_failures(tmp_path):
    source = tmp_path / "source" / "fx"
    source.mkdir(parents=True)
    (source / "hero.skel.bytes").write_bytes(build(sample()))
    minimal = dict(sample(), bones=[bone("root", None)], slots=[slot("s", "root")], ik=[], transform=[], path=[],
                   skins=[], events=[], animations=[])
    (source / "tiny.skel").write_bytes(build(minimal))
    (source / "broken.skel").write_bytes(b"\x05abc")
    out = tmp_path / "out"
    code, receipt = run(["asset", "spine-upgrade", "--input", str(tmp_path / "source"), "--output", str(out)])
    data = receipt["result"]["data"]
    assert code == 1 and (data["sources"], data["converted"], data["failed"]) == (3, 2, 1)
    hero = json.loads((out / "fx" / "hero.json").read_text(encoding="utf-8"))
    # Spine 4.3 is the standard target; 4.2 stays available by version.
    from grea.recovery.assets.spine_format import json43 as spine_json43
    assert hero == json.loads(json.dumps(spine_json43.convert(read_skeleton(build(sample())))))
    assert hero["skeleton"]["spine"].startswith("4.3.")
    assert json.loads((out / "fx" / "tiny.json").read_text())["bones"] == [dict(name="root")]
    report = json.loads((out / "spine-upgrade.json").read_text())
    assert report["failures"][0]["path"] == "fx/broken.skel"
    assert report["totals"]["attachment:linkedmesh"] == 2
    code, receipt = run(["asset", "spine-upgrade", "--input", str(tmp_path / "source"), "--output",
                         str(tmp_path / "source" / "out")])
    assert code == 2
    legacy = tmp_path / "legacy"
    code, receipt = run(["asset", "spine-upgrade", "--input", str(tmp_path / "source"), "--output", str(legacy),
                         "--target-version", "4.2.43"])
    assert json.loads((legacy / "fx" / "hero.json").read_text()) == json.loads(json.dumps(convert(read_skeleton(build(sample())))))
    code, receipt = run(["asset", "spine-upgrade", "--input", str(tmp_path / "source"), "--output", str(tmp_path / "v"),
                         "--target-version", "4.1.20"])
    assert code == 2
