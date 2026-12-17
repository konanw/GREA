"""The 3.8 JSON reader returns the model the 3.8 binary reader returns."""

import copy
import json

import pytest

from grea.recovery.assets.spine_format import binary38, json38, json43
from tests.features.asset import spine38_builder, spine38_json
from tests.features.asset.spine38_sample import sample


@pytest.fixture(scope="module")
def document():
    return json.loads(json.dumps(spine38_json.build(sample())))


def test_json_and_binary_sources_give_the_same_upgrade(document):
    binary = binary38.read_skeleton(spine38_builder.build(sample()))
    source = json38.read_skeleton(document)
    for key in binary:
        if key != "events":  # an absent event string reads as "" from JSON and None from binary
            if key != "animations":
                assert source[key] == binary[key], key
    assert json43.convert(source) == json43.convert(binary)


def test_omitted_values_and_both_curve_forms():
    data = dict(skeleton=dict(spine="3.8-from-4.2.43"), bones=[dict(name="root"), dict(name="b", parent="root")],
                slots=[dict(name="s", bone="b")],
                skins=dict(default=dict(s=dict(image={}))),
                animations=dict(a=dict(bones=dict(b=dict(
                    rotate=[dict(), dict(time=1, angle=10, curve=0.25), dict(time=2, angle=20, curve=[.1, .2, .3, .4]),
                            dict(time=3, curve="stepped")],
                    scale=[dict(x=2)])))))
    skeleton = json38.read_skeleton(data)
    assert skeleton["skeleton"]["nonessential"] is False
    region = skeleton["skins"][0]["attachments"]["s"]["image"]
    assert (region["type"], region["name"], region["width"], region["scaleX"]) == ("region", "image", 32, 1)
    rotate, scale = skeleton["animations"][0]["bones"]
    assert [f["angle"] for f in rotate["frames"]] == [0, 10, 20, 0]
    assert rotate["frames"][1]["curve"] == (0.25, 0, 1, 1)
    assert rotate["frames"][2]["curve"] == pytest.approx((.1, .2, .3, .4))
    assert rotate["frames"][3]["curve"] == "linear"  # the last key has no following span
    assert (scale["frames"][0]["x"], scale["frames"][0]["y"]) == (2, 1)
    assert json43.convert(skeleton)["skeleton"]["spine"].startswith("4.3.")


@pytest.mark.parametrize("change", [
    lambda d: d["skeleton"].update(spine="4.2.43"),
    lambda d: d.update(physics=[]),
    lambda d: d["bones"][1].update(parent="missing"),
    lambda d: d["slots"][0].update(color="fff"),
    lambda d: d["slots"][0].update(blend="unknown"),
    lambda d: d["skins"][0]["attachments"]["body"]["torso"].update(type="unknown"),
    lambda d: d["skins"][0]["attachments"]["body"]["torso"]["vertices"].append(1),
    lambda d: d["animations"][sorted(d["animations"])[0]].update(attachments={}),
    lambda d: d["bones"][1].update(x="1"),
    lambda d: d["bones"][1].pop("name"),
])
def test_invalid_or_unknown_data_is_refused(document, change):
    data = copy.deepcopy(document)
    change(data)
    with pytest.raises(binary38.SpineFormatError):
        json38.read_skeleton(data)


def test_command_converts_json_files_named_explicitly(tmp_path, document):
    from types import SimpleNamespace

    from grea.features.asset.spine_upgrade import STANDARD_VERSION, upgrade

    source = tmp_path / "source"
    source.mkdir()
    (source / "actor.json").write_text(json.dumps(document))
    (source / "other.json").write_text("{}")
    (source / "list.txt").write_text("actor.json\n")
    args = dict(input=str(source), list=str(source / "list.txt"), output=str(tmp_path / "out"),
                target_version=STANDARD_VERSION)
    result = upgrade(SimpleNamespace(**args))
    assert (result["status"], result["sources"], result["converted"]) == ("ok", 1, 1)
    assert json.loads((tmp_path / "out/actor.json").read_text())["skeleton"]["spine"] == STANDARD_VERSION
    # A directory holds other JSON documents, so a scan takes binary skeletons only.
    assert upgrade(SimpleNamespace(**dict(args, list=None, output=str(tmp_path / "scan"))))["sources"] == 0
