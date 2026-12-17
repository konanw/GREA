"""Clean-room Spine 3.8 binary to 4.3 JSON conversion on synthetic data (no project or editor files)."""
import pytest

from grea.recovery.assets.spine_format import json42 as spine_json42, json43 as spine_json43
from grea.recovery.assets.spine_format.binary38 import read_skeleton

from .spine38_builder import build
from .spine38_sample import sample, slot


@pytest.fixture(scope="module")
def result():
    return spine_json43.convert(read_skeleton(build(sample())))


def test_version_and_one_constraint_list_in_former_order(result):
    assert result["skeleton"]["spine"] == spine_json43.TARGET_VERSION and result["skeleton"]["spine"].startswith("4.3.")
    assert not {"ik", "transform", "path"} & result.keys()
    # order: reach 0, follow 1, along 2, single 3, pin 4; "order" itself is no longer written.
    assert [(c["type"], c["name"]) for c in result["constraints"]] == [
        ("ik", "reach"), ("transform", "follow"), ("path", "along"), ("ik", "single"), ("transform", "pin")]
    assert all("order" not in c for c in result["constraints"])


def test_constraint_fields_renamed_and_transform_properties_listed(result):
    by_name = {c["name"]: c for c in result["constraints"]}
    assert by_name["reach"]["target"] == "target"
    assert by_name["along"]["slot"] == "rail" and "target" not in by_name["along"]
    follow = by_name["follow"]
    assert follow["source"] == "body" and "target" not in follow
    # follow's setup shear mix is 0 but its keys drive shear, so every channel is listed.
    assert sorted(follow["properties"]) == ["rotate", "scaleX", "scaleY", "shearY", "x", "y"]
    assert follow["properties"]["x"] == {"to": {"x": {"max": 100}}}
    assert follow["rotation"] == 12.5 and follow["local"] is True
    pin = by_name["pin"]
    assert sorted(pin["properties"]) == ["rotate", "scaleX", "scaleY", "shearY", "x", "y"]


def test_ik_target_colour_linked_mesh_source_and_clipping_colour(result):
    bones = {b["name"]: b for b in result["bones"]}
    assert bones["target"]["color"] == spine_json43.IK_TARGET_COLOR
    linked = result["skins"][0]["attachments"]["body"]["torso-copy"]
    assert linked["source"] == "torso" and "parent" not in linked
    mask = result["skins"][0]["attachments"]["clip"]["mask"]
    assert mask["type"] == "clipping" and "color" in mask


def test_skin_constraint_lists_join(result):
    extra = next(s for s in result["skins"] if s["name"] == "extra")
    assert extra["constraints"] == ["follow"] and "transform" not in extra


def test_an_undriven_channel_is_not_listed_and_its_offset_and_mixes_are_not_written():
    data = spine_json42.convert(read_skeleton(build(sample())), precision="float")
    for anim in data["animations"].values():
        for key in anim.get("transform", {}).get("follow", []):
            key["mixShearY"] = 0
    follow = next(c for c in spine_json43.upgrade(data)["constraints"] if c["name"] == "follow")
    assert sorted(follow["properties"]) == ["rotate", "scaleX", "scaleY", "x", "y"]
    assert "shearY" not in follow and "mixShearY" not in follow


def test_a_transform_constraint_that_drives_nothing_is_dropped_with_its_timelines():
    data = spine_json42.convert(read_skeleton(build(sample())), precision="float")
    for c in data["transform"]:
        if c["name"] == "follow":
            c.update(mixRotate=0, mixX=0, mixScaleX=0, mixShearY=0)
    for anim in data["animations"].values():
        for key in anim.get("transform", {}).get("follow", []):
            key.update(mixRotate=0, mixX=0, mixScaleX=0, mixShearY=0)
    out = spine_json43.upgrade(data)
    assert "follow" not in {c["name"] for c in out["constraints"]}
    assert all("follow" not in a.get("transform", {}) for a in out["animations"].values())
    assert all("follow" not in s.get("constraints", []) for s in out["skins"])


def test_slot_names_lose_slashes_everywhere():
    data = spine_json42.convert(read_skeleton(build(sample())), precision="float")
    for s in data["slots"]:
        if s["name"] == "arm":
            s["name"] = "limb/arm"
    data["skins"][0]["attachments"]["limb/arm"] = data["skins"][0]["attachments"].pop("arm")
    data["skins"][0]["attachments"]["clip"]["mask"]["end"] = "limb/arm"
    out = spine_json43.upgrade(data)
    assert "limb-arm" in {s["name"] for s in out["slots"]}
    assert "limb-arm" in out["skins"][0]["attachments"]
    assert out["skins"][0]["attachments"]["clip"]["mask"]["end"] == "limb-arm"


def test_float_precision_keeps_32_bit_values_but_omits_values_rounding_to_default():
    assert spine_json42.convert(read_skeleton(build(sample())), precision="float")["skeleton"]
    token = spine_json42._PRECISION.set("float")
    try:
        assert spine_json42.rnd(-20.913906, 2) == -20.913906
        assert spine_json42.rnd(0.0048, 2) == 0 and spine_json42.rnd(0.0059, 2) == 0.0059
        assert spine_json42.rnd(1.0000001, 4) == 1 and spine_json42.rnd(0.9983202, 2) == 0.9983202
        assert spine_json42.handle(0.002187729, 2) == 0.002187729
        # Half a turn between keys is negative in 4.3.
        assert spine_json42.unwrap_rotation([-50.5, 129.5]) == [-50.5, -230.5]
    finally:
        spine_json42._PRECISION.reset(token)
    assert spine_json42.unwrap_rotation([-50.5, 129.5]) == [-50.5, 129.5]
    with pytest.raises(ValueError):
        spine_json42.convert(read_skeleton(build(sample())), precision="exact")


def test_slot_rename_collision_is_rejected():
    data = spine_json42.convert(read_skeleton(build(sample())), precision="float")
    data["slots"].append(dict(name="a/b", bone="root"))
    data["slots"].append(dict(name="a-b", bone="root"))
    with pytest.raises(ValueError):
        spine_json43.upgrade(data)


def test_attachment_keys_naming_undefined_attachments_are_written_unnamed():
    data = spine_json42.convert(read_skeleton(build(sample())), precision="float")
    anim = next(iter(data["animations"].values()))
    anim.setdefault("slots", {}).setdefault("back", {})["attachment"] = [{"name": "back"}, {"time": 1, "name": "missing"}]
    keys = spine_json43.upgrade(data)["animations"][next(iter(data["animations"]))]["slots"]["back"]["attachment"]
    assert keys == [{"name": "back"}, {"time": 1}]
