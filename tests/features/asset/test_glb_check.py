"""asset check-glb on files written by GREA's own writer, whole and then damaged on purpose."""
import json
import struct

import pytest

from grea.commands.interface import route
from grea.recovery.scene3d import build_glb
from grea.recovery.scene3d.check import check_glb


def model(picture="images/a%20b.png"):
    mesh = dict(name="m", positions=[(0, 0, 0), (1, 0, 0), (0, 1, 0)], indices=[0, 1, 2], primitives=[(0, 3, 0)],
                joints=[(0, 0, 0, 0)] * 3, weights=[(1, 0, 0, 0)] * 3, skinJoints=[0],
                inverseBind=[(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)])
    turn = dict(name="turn", channels=[dict(node=0, path="translation", times=[0, 1], values=[(0, 0, 0), (1, 0, 0)])])
    return build_glb(dict(name="c", nodes=[dict(name="root")], roots=[0], meshes=[mesh], materials=[("a", picture, None)], animations=[turn]))


def edited(data, change):
    length = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20:20 + length])
    change(document)
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    rest = data[20 + length:]
    return struct.pack("<4sIIII", b"glTF", 2, 20 + len(text) + len(rest), len(text), 0x4E4F534A) + text + rest


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "models/images").mkdir(parents=True)
    (tmp_path / "models/images/a b.png").write_bytes(b"picture")
    (tmp_path / "models/good.glb").write_bytes(model())
    return tmp_path


def test_a_whole_file_has_no_problems(folder):
    found = check_glb(folder / "models/good.glb")
    assert (found["problems"], found["missingImages"]) == ([], [])
    assert [found[key] for key in ("images", "meshes", "skins", "animations", "vertices")] == [1, 1, 1, 1, 3]


@pytest.mark.parametrize("damage, text", [
    (lambda data: data[:-4], "the header says"),
    (lambda data: b"PNG" + data, "not a .glb file"),
    (lambda data: edited(data, lambda d: d["nodes"][0].update(mesh=9)), "mesh points at 9 of 1"),
    (lambda data: edited(data, lambda d: d["skins"][0].update(joints=[-1])), "joint points at -1"),
    (lambda data: edited(data, lambda d: d["accessors"][0].update(count=4000)), "accessor 0 runs past"),
    (lambda data: edited(data, lambda d: d["bufferViews"][0].update(byteLength=10**6)), "buffer view 0 runs past the data"),
    (lambda data: edited(data, lambda d: d["meshes"][0].pop("primitives")), "malformed"),
])
def test_damage_is_named(folder, damage, text):
    path = folder / "bad.glb"
    path.write_bytes(damage(model()))
    assert text in " ".join(check_glb(path)["problems"])


def test_the_command_lists_damaged_files_and_missing_pictures(folder, capsys):
    assert route(["asset", "check-glb", "--source", str(folder / "models")]) == 0
    capsys.readouterr()
    (folder / "models/lost.glb").write_bytes(model("images/lost.png"))
    (folder / "models/cut.glb").write_bytes(model()[:100])
    assert route(["asset", "check-glb", "--source", str(folder / "models"), "--output", str(folder / "out")]) == 1
    result = json.loads(capsys.readouterr().out)["result"]
    assert [result["counts"][key] for key in ("files", "damaged", "withMissingImages")] == [3, 1, 1]
    assert result["missingImages"] == [dict(file="lost.glb", images=["images/lost.png"])]
    assert json.loads((folder / "out/glb-check.json").read_text(encoding="utf-8"))["damaged"][0]["file"] == "cut.glb"


def test_a_source_without_models_is_refused(tmp_path, capsys):
    assert route(["asset", "check-glb", "--source", str(tmp_path)]) == 3
