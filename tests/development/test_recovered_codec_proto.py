"""Capture the shared closure and compile both generated directions."""

import copy
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from grea.development import recovered_codec_go as legacy
from grea.development import recovered_codec_proto as codec


def field(name, wire, **extra):
    return dict(name=name, wire=wire, **extra)


@pytest.fixture
def description():
    return dict(contract="grea-recovered-codec/1", types={
        "demo.Packet": dict(kind="struct", status="proved", fields=[
            field("Kind", "i16"), field("Count", "u8"),
            field("ItemList", "struct", type="demo.Item", array=dict(count="Count", max=4)),
            field("Bits", "i8", array=dict(fixed=3)),
            field("Payload", "union", type="demo.Body", select="Kind"),
            field("OptionalID", "i64", when=[dict(field="Kind", equals=20)]),
        ]),
        "demo.Item": dict(kind="struct", status="single", fields=[
            field("ItemID", "u16"), field("Name", "string", maxBytes=8),
            field("String", "i32"), field("Scale", "f32"),
        ]),
        "demo.Body": dict(kind="union", status="proved", cases=[
            dict(field="Other", wire="u64", value=5),
            dict(field="Item", wire="struct", type="demo.Item", value=20),
            dict(field="Number", wire="i8", value=50),
        ]),
    })


def generate(doc, out, members=("demo.Body.Item", "demo.Body.Number"), **options):
    return codec.generate(doc, out / "schema", out / "mapping", "demo.v1", "example.test/demo/pb",
                          "example.test/demo/legacy", ["demo.Packet"], members, **options)


def test_schema_mapping_and_receipt_are_deterministic(description, tmp_path):
    groups = {"demo.Packet": "packet"}
    result = generate(description, tmp_path / "first", groups=groups)
    other = generate(description, tmp_path / "again", members=("demo.Body.Number", "demo.Body.Item"), groups=groups)
    assert result == other
    assert {item["type"] for item in result["types"]} == set(description["types"])
    assert len(result["description"]["sha256"]) == 64
    packet = (tmp_path / "first/schema/packet.proto").read_text()
    body = (tmp_path / "first/schema/messages.proto").read_text()
    assert 'import "messages.proto";' in packet
    assert "int32 kind = 1;" in packet
    assert "original i16, range -32768..32767" in packet
    assert "at most 4 elements, count Count" in packet
    assert "fixed length 3" in packet
    assert "UTF-8 limit 7 bytes" in body
    assert "oneof choice" in body and "Item item = 2;" in body and "select 20" in body
    assert "Other" not in body
    for name, directory in (("packet.proto", "schema"), ("messages.proto", "schema"), ("mapping.go", "mapping")):
        assert (tmp_path / "first" / directory / name).read_bytes() == (tmp_path / "again" / directory / name).read_bytes()


@pytest.mark.parametrize("status", ["conflict", "unusable"])
def test_refuses_unusable_dependency_without_outputs(description, tmp_path, status):
    description["types"]["demo.Item"]["status"] = status
    with pytest.raises(legacy.GenerationError, match=f"demo.Item is {status}"):
        generate(description, tmp_path)
    assert not list(tmp_path.iterdir())


def test_refuses_bad_member_and_cycles(description, tmp_path):
    with pytest.raises(legacy.GenerationError, match="has no member"):
        generate(description, tmp_path, members=("demo.Body.Missing",))
    cyclic = copy.deepcopy(description)
    cyclic["types"]["demo.Item"]["fields"].append(field("Parent", "struct", type="demo.Packet"))
    with pytest.raises(legacy.GenerationError, match="cyclic proto groups"):
        generate(cyclic, tmp_path, groups={"demo.Packet": "packet"})
    assert not list(tmp_path.iterdir())


def test_compiles_and_checks_go_round_trip(description, tmp_path):
    protoc = shutil.which("protoc")
    paths = os.environ.get("PATH", "")
    if plugins := os.environ.get("GREA_PROTOC_PLUGINS"):
        paths = plugins + os.pathsep + paths
    if not protoc or not shutil.which("protoc-gen-go", path=paths) or not shutil.which("go"):
        pytest.skip("local protoc, protoc-gen-go and Go are required")
    generate(description, tmp_path)
    legacy.generate(description, tmp_path / "legacy", "legacy", ["demo.Packet"], ("demo.Body.Item", "demo.Body.Number"))
    (tmp_path / "go.mod").write_text("module example.test/demo\n\ngo 1.26\n\nrequire google.golang.org/protobuf v1.36.12\n")
    env = dict(os.environ, PATH=paths, GOPROXY="off", GOSUMDB="off", GOTOOLCHAIN="local", GOWORK="off")
    subprocess.run([protoc, "-Ischema", "--go_out=.", "--go_opt=module=example.test/demo", "schema/messages.proto"],
                   cwd=tmp_path, env=env, check=True)
    (tmp_path / "mapping/mapping_test.go").write_text(GO_TEST)
    subprocess.run(["go", "test", "-mod=mod", "./..."], cwd=tmp_path, env=env, check=True)


GO_TEST = '''package mapping

import (
    "reflect"
    "testing"

    "example.test/demo/legacy"
    "example.test/demo/pb"
)

func TestRoundTrip(t *testing.T) {
    original := &legacy.Packet{Kind: 20, Count: 1, ItemList: []legacy.Item{{ItemID: 65535, String: 15}},
        Bits: []int8{-128, 127}, Payload: legacy.Body{Item: &legacy.Item{Name: "name", Scale: 1.5}}, OptionalID: -42}
    msg, err := ToPacket(original)
    if err != nil { t.Fatal(err) }
    decoded, err := FromPacket(msg)
    if err != nil || !reflect.DeepEqual(original, decoded) { t.Fatalf("%+v %v", decoded, err) }
    for label, mutate := range map[string]func(*pb.Packet){
        "narrow scalar": func(p *pb.Packet) { p.Kind = -32769 },
        "narrow array": func(p *pb.Packet) { p.Bits = []int32{128} },
        "narrow nested field": func(p *pb.Packet) { p.ItemList[0].ItemId = 65536 },
        "narrow oneof": func(p *pb.Packet) { p.Kind = 50; p.Payload.Choice = &pb.Body_Number{Number: -129} },
        "string": func(p *pb.Packet) { p.ItemList[0].Name = "12345678" },
        "count": func(p *pb.Packet) { p.Count = 2 },
        "selector": func(p *pb.Packet) { p.Kind = 50 },
        "nil oneof": func(p *pb.Packet) { p.Payload.Choice = &pb.Body_Item{} },
        "fixed array": func(p *pb.Packet) { p.Bits = []int32{1,2,3,4} },
    } {
        p, _ := ToPacket(original)
        mutate(p)
        if _, err := FromPacket(p); err == nil { t.Errorf("%s did not fail", label) }
    }
    other := int8(-3)
    original.Payload.Number = &other
    if _, err := ToPacket(original); err == nil { t.Error("multiple legacy members accepted") }
}
'''
