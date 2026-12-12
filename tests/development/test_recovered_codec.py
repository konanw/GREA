import json
import shutil
import struct
import subprocess

import pytest

from grea.development import recovered_codec, recovered_codec_go

HEAD = '''namespace sample {
public class Head : Base.Struct {
    public ushort Magic;
    public ushort Cmd;
    public uint Len;
    public ushort Ver;
    public Base.Error pack(Base.Writer destBuf, uint cutVer, Base.Stack stack) { var v3 = this.@Magic;
var v5 = @destBuf.@writeUInt16(v3);
var a6 = v5;
Base.Error phi9;
if (!((unchecked((int)(a6)) != 0))) {
var v12 = this.@Cmd;
var v14 = @destBuf.@writeUInt16(v12);
var a15 = v14;
Base.Error phi18;
if (!((unchecked((int)(a15)) != 0))) {
var v21 = this.@Len;
var v23 = @destBuf.@writeUInt32(v21);
var a24 = v23;
Base.Error phi27;
if (!((unchecked((int)(a24)) != 0))) {
var v30 = this.@Ver;
var v32 = @destBuf.@writeUInt16(v30);
phi27 = v32;
} else {
phi27 = a24;
}
phi18 = phi27;
} else {
phi18 = a15;
}
phi9 = phi18;
} else {
phi9 = a6;
}
return phi9; }
    public Base.Error unpack(Base.Reader srcBuf, uint cutVer, Base.Stack stack) { var v6 = @srcBuf.@readUInt16(out this.@Magic);
if ((unchecked((int)(v6)) != 0)) goto end;
var v16 = @srcBuf.@readUInt16(out this.@Cmd);
if ((unchecked((int)(v16)) != 0)) goto end;
var v26 = @srcBuf.@readUInt32(out this.@Len);
if ((unchecked((int)(v26)) != 0)) goto end;
v26 = @srcBuf.@readUInt16(out this.@Ver);
end: ;
return v26; }
}
}
'''

ITEM = '''namespace sample {
public class Item : Base.Struct {
    public uint Id;
    public string Name;
    public float Score;
    public Base.Error pack(Base.Writer destBuf, uint cutVer, Base.Stack stack) { var v1 = this.@Id;
var e = @destBuf.@writeUInt32(v1);
if ((unchecked((int)(e)) != 0)) goto end;
var v2 = this.@Name;
e = @destBuf.@writeString(v2, unchecked((int)(32)));
if ((unchecked((int)(e)) != 0)) goto end;
e = @destBuf.@writeFloat(this.@Score);
end: ;
return e; }
    public Base.Error unpack(Base.Reader srcBuf, uint cutVer, Base.Stack stack) { var e = @srcBuf.@readUInt32(out this.@Id);
if ((unchecked((int)(e)) != 0)) goto end;
e = @srcBuf.@readString(out this.@Name, unchecked((int)(32)));
if ((unchecked((int)(e)) != 0)) goto end;
e = @srcBuf.@readFloat(out this.@Score);
end: ;
return e; }
}
}
'''

BAG = '''namespace sample {
public class Bag : Base.Struct {
    public short Cnt;
    public sample.Item[] Items;
    public byte Have;
    public sample.Item Extra;
    public int[] Tags;
    public Bag() { var arr = new sample.Item[unchecked((int)(4))];
for (int k = 0; k < 4; k++) arr[k] = new sample.Item();
this.@Items = arr;
this.@Extra = new sample.Item();
var tags = new int[unchecked((int)(2))];
var alias = tags;
this.@Tags = alias; }
    public Base.Error pack(Base.Writer destBuf, uint cutVer, Base.Stack stack) { short count = default;
int i = default;
var e = @destBuf.@writeInt16(this.@Cnt);
if ((unchecked((int)(e)) != 0)) goto end;
var c0 = this.@Cnt;
count = c0;
if ((unchecked((int)(count)) < unchecked((int)(0)))) {
return unchecked((Base.Error)(-6));
}
if ((unchecked((int)(count)) > unchecked((int)(4)))) goto end;
i = 0;
greaLoop1_start: ;
{
var s1 = count;
var s2 = i;
if ((unchecked((int)(unchecked((int)(unchecked((int)(unchecked((int)(unchecked((int)(s1)) << unchecked((int)(16)))))) >> unchecked((int)(16)))))) > unchecked((int)(s2)))) {
var list = this.@Items;
var element = list[unchecked((int)(i))];
e = element.@pack(@destBuf, unchecked((uint)(1)), @stack);
if ((unchecked((int)(e)) != 0)) goto end;
i = unchecked((int)(i + 1));
count = this.@Cnt;
goto greaLoop1_start;
}
}
e = @destBuf.@writeUInt8(this.@Have);
if ((unchecked((int)(e)) != 0)) goto end;
var h = this.@Have;
if ((unchecked((uint)(unchecked((int)(h)))) > unchecked((uint)(unchecked((int)(1)))))) goto end;
if ((unchecked((int)(h)) == unchecked((int)(1)))) {
var x = this.@Extra;
e = x.@pack(@destBuf, unchecked((uint)(1)), @stack);
if ((unchecked((int)(e)) != 0)) goto end;
}
i = 0;
greaLoop2_start: ;
{
if ((unchecked((int)(i)) < unchecked((int)(2)))) {
var t = this.@Tags;
var tv = t[unchecked((int)(i))];
e = @destBuf.@writeInt32(tv);
i = unchecked((int)(i + 1));
goto greaLoop2_start;
}
}
end: ;
return e; }
    public Base.Error unpack(Base.Reader srcBuf, uint cutVer, Base.Stack stack) { int count = default;
int i = default;
var e = @srcBuf.@readInt16(out this.@Cnt);
if ((unchecked((int)(e)) != 0)) goto end;
var c0 = this.@Cnt;
count = c0;
if ((unchecked((int)(count)) > unchecked((int)(4)))) goto end;
i = 0;
greaLoop1_start: ;
{
if ((unchecked((int)(i)) < unchecked((int)(count)))) {
var list = this.@Items;
var element = list[unchecked((int)(i))];
e = element.@unpack(@srcBuf, unchecked((uint)(1)), @stack);
if ((unchecked((int)(e)) != 0)) goto end;
i = unchecked((int)(i + 1));
count = this.@Cnt;
goto greaLoop1_start;
}
}
e = @srcBuf.@readUInt8(out this.@Have);
var h = this.@Have;
if ((unchecked((int)(h)) == unchecked((int)(1)))) {
var x = this.@Extra;
e = x.@unpack(@srcBuf, unchecked((uint)(1)), @stack);
}
i = 0;
greaLoop2_start: ;
{
if ((unchecked((int)(i)) < unchecked((int)(2)))) {
var t = this.@Tags;
e = @srcBuf.@readInt32(out t[unchecked((int)(i))]);
i = unchecked((int)(i + 1));
goto greaLoop2_start;
}
}
end: ;
return e; }
}
}
'''

BODY = '''namespace sample {
public class Body {
    public sample.Item First;
    public sample.Bag Second;
    public sample.Item Third;
    public sample.Missing Fourth;
    public void create(int select) { this.@_sub_create_0(@select); }
    public void _sub_create_0(int select) { {
{
{
switch (unchecked((int)(unchecked((int)(unchecked((int)(@select)) - unchecked((int)(100))))))) {
case 0: goto greaBlock3_end;
case 1: goto greaBlock2_end;
default: goto greaBlock4_end;
}
}
greaBlock4_end: ;
if ((unchecked((int)(@select)) <= unchecked((int)(300)))) {
if ((unchecked((int)(@select)) != unchecked((int)(205)))) goto greaBlock1_end;
var t = this.@Third;
Grea.Recovery.GreaGap.Unrecovered(0, "construction detail outside the dispatch");
return;
}
if ((unchecked((int)(@select)) != unchecked((int)(400)))) goto greaBlock1_end;
var f = this.@Fourth;
return;
}
greaBlock3_end: ;
var a = this.@First;
return;
}
greaBlock2_end: ;
var b = this.@Second;
greaBlock1_end: ;
return; }
    public Base.Error pack(int select, Base.Writer destBuf, uint cutVer, Base.Stack stack) { {
{
switch (unchecked((int)(unchecked((int)(unchecked((int)(@select)) - unchecked((int)(100))))))) {
case 0: goto greaBlock3_end;
case 1: goto greaBlock2_end;
default: goto greaBlock4_end;
}
}
greaBlock4_end: ;
if ((unchecked((int)(@select)) != unchecked((int)(205)))) goto greaBlock1_end;
var t = this.@Third;
return t.@pack(@destBuf, @cutVer, default(Base.Stack));
}
greaBlock3_end: ;
var a = this.@First;
if (!(!object.ReferenceEquals(a, null))) goto greaBlock1_end;
return a.@pack(@destBuf, @cutVer, default(Base.Stack));
}
greaBlock2_end: ;
var b = this.@Second;
return b.@pack(@destBuf, @cutVer, default(Base.Stack));
greaBlock1_end: ;
return unchecked((Base.Error)(-22)); }
    public Base.Error unpack(int select, Base.Reader srcBuf, uint cutVer, Base.Stack stack) { throw new System.NotSupportedException("GREA unrecovered source method 7"); }
}
}
'''

PKG = '''namespace sample {
public class Pkg : Base.Struct {
    public sample.Head Head;
    public sample.Body Body;
    public Base.Error pack(Base.Writer destBuf, uint cutVer, Base.Stack stack) { var start = @destBuf.@getUsedSize();
var a2 = start;
var h = this.@Head;
var e = h.@pack(@destBuf, unchecked((uint)(1)), default(Base.Stack));
if ((unchecked((int)(e)) != 0)) goto end;
var body = this.@Body;
var head = this.@Head;
var cmd = head.@Cmd;
e = body.@pack(unchecked((int)(cmd)), @destBuf, unchecked((uint)(1)), @stack);
if ((unchecked((int)(e)) != 0)) goto end;
e = @destBuf.@writeUInt16(unchecked((ushort)(1)), unchecked((int)(unchecked((int)(unchecked((int)(a2)) + unchecked((int)(8)))))));
var used = @destBuf.@getUsedSize();
e = @destBuf.@writeUInt32(unchecked((uint)(unchecked((int)(unchecked((int)(used)) - unchecked((int)(a2)))))), unchecked((int)(unchecked((int)(unchecked((int)(a2)) + unchecked((int)(4)))))));
end: ;
return e; }
    public Base.Error unpack(Base.Reader srcBuf, uint cutVer, Base.Stack stack) { Grea.Recovery.GreaGap.Unrecovered(0, "root: frame"); return 0; }
}
}
'''

SWAPPED = '''namespace sample {
public class Swapped : Base.Struct {
    public uint A;
    public uint B;
    public Base.Error pack(Base.Writer destBuf, uint cutVer, Base.Stack stack) { var e = @destBuf.@writeUInt32(this.@A);
e = @destBuf.@writeUInt32(this.@B);
return e; }
    public Base.Error unpack(Base.Reader srcBuf, uint cutVer, Base.Stack stack) { var e = @srcBuf.@readUInt32(out this.@B);
e = @srcBuf.@readUInt32(out this.@A);
return e; }
}
}
'''


@pytest.fixture
def described(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    for name, text in {"Head": HEAD, "Item": ITEM, "Bag": BAG, "Body": BODY, "Pkg": PKG, "Swapped": SWAPPED}.items():
        (root / f"{name}.cs").write_text(text, encoding="utf-8")
    out = tmp_path / "codec.json"
    document = recovered_codec.extract([root], out)
    assert json.loads(out.read_text(encoding="utf-8")) == document
    return document


def test_struct_fields_are_proved_by_both_directions(described):
    types = described["types"]
    assert types["sample.Item"]["status"] == "proved"
    assert types["sample.Item"]["fields"] == [
        {"name": "Id", "csType": "uint", "wire": "u32"},
        {"name": "Name", "csType": "string", "wire": "string", "maxBytes": 32},
        {"name": "Score", "csType": "float", "wire": "f32"},
    ]
    assert [f["wire"] for f in types["sample.Head"]["fields"]] == ["u16", "u16", "u32", "u16"]


def test_arrays_options_and_fixed_lengths(described):
    bag = described["types"]["sample.Bag"]
    assert bag["status"] == "proved"
    fields = {f["name"]: f for f in bag["fields"]}
    assert [f["name"] for f in bag["fields"]] == ["Cnt", "Items", "Have", "Extra", "Tags"]
    assert fields["Items"]["array"] == {"count": "Cnt", "max": 4, "capacity": 4}
    assert fields["Items"]["type"] == "sample.Item"
    assert fields["Extra"]["when"] == [{"field": "Have", "equals": 1}]
    assert fields["Tags"]["array"] == {"fixed": 2, "capacity": 2}
    assert "when" not in fields["Tags"]


def test_union_cases_follow_switch_and_compare_dispatch(described):
    body = described["types"]["sample.Body"]
    cases = {c["value"]: c for c in body["cases"]}
    assert {v: c["field"] for v, c in cases.items()} == {100: "First", 101: "Second", 205: "Third", 400: "Fourth"}
    assert cases[100]["evidence"] == ["create", "pack"] and cases[100]["cutVer"] == "inherit"
    assert cases[205]["evidence"] == ["create", "pack"]
    assert cases[400]["status"] == "unusable"
    assert body["status"] == "single" and body["unusable"] == {"unpack": "method body is not fully recovered"}


def test_header_patches_and_disagreement(described):
    pkg = described["types"]["sample.Pkg"]
    assert pkg["status"] == "single" and pkg["evidence"] == ["pack"]
    assert pkg["fields"][1] == {"name": "Body", "csType": "sample.Body", "wire": "union", "type": "sample.Body",
                                "cutVer": 1, "select": "Head.Cmd"}
    assert pkg["patches"] == [{"wire": "u16", "offset": 8, "value": 1}, {"wire": "u32", "offset": 4, "value": "length"}]
    swapped = described["types"]["sample.Swapped"]
    assert swapped["status"] == "conflict" and swapped["conflict"]["index"] == 0
    assert described["summary"] == {"types": 6, "proved": 3, "single": 2, "conflict": 1, "unusable": 0}


def test_generation_refuses_unproved_inputs(described, tmp_path):
    with pytest.raises(recovered_codec_go.GenerationError, match="conflict"):
        recovered_codec_go.generate(described, tmp_path / "a", "codec", ["sample.Swapped"])
    with pytest.raises(recovered_codec_go.GenerationError, match="unusable"):
        recovered_codec_go.generate(described, tmp_path / "b", "codec", ["sample.Pkg"])
    with pytest.raises(recovered_codec_go.GenerationError, match="no member"):
        recovered_codec_go.generate(described, tmp_path / "c", "codec", ["sample.Pkg"], ["sample.Body.Nope"])


GO_MAIN = '''package main

import (
	"encoding/hex"
	"fmt"
	"os"
	"reflect"

	"sample/codec"
)

func main() {
	pkg := &codec.Pkg{Head: codec.Head{Magic: 0x3243, Cmd: uint16(codec.BodySelectSecond)}}
	pkg.Body.Second = &codec.Bag{Cnt: 2, Items: []codec.Item{{Id: 7, Name: "名", Score: 1.5}, {Id: 8}}, Have: 1,
		Extra: codec.Item{Id: 9, Name: "x"}, Tags: []int32{-1, 3}}
	data, err := codec.Marshal(pkg)
	if err != nil {
		panic(err)
	}
	fmt.Println(hex.EncodeToString(data))
	back := &codec.Pkg{}
	r := codec.NewReader(data)
	if err := back.Decode(r); err != nil || r.Remaining() != 0 {
		panic(fmt.Sprint(err, r.Remaining()))
	}
	pkg.Head.Len, pkg.Head.Ver = uint32(len(data)), 1
	if !reflect.DeepEqual(back, pkg) {
		fmt.Printf("%+v\\n%+v\\n", back.Body.Second, pkg.Body.Second)
		os.Exit(1)
	}
	bad := &codec.Pkg{Head: codec.Head{Cmd: uint16(codec.BodySelectSecond)}}
	bad.Body.Second = &codec.Bag{Cnt: 5, Items: make([]codec.Item, 5), Tags: []int32{0, 0}}
	if _, err := codec.Marshal(bad); err == nil {
		os.Exit(2)
	}
	short := &codec.Bag{Cnt: 0, Tags: []int32{4}}
	if data, err := codec.Marshal(short); err != nil || hex.EncodeToString(data) != "0000"+"00"+"00000004"+"00000000" {
		fmt.Println(hex.EncodeToString(data), err)
		os.Exit(4)
	}
	short.Tags = []int32{1, 2, 3}
	if _, err := codec.Marshal(short); err == nil {
		os.Exit(5)
	}
	data[2] = 9
	if err := (&codec.Pkg{}).Decode(codec.NewReader(data)); err == nil {
		os.Exit(3)
	}
}
'''


def _item(identity, name, score):
    raw = name.encode("utf-8") + b"\0"
    return struct.pack(">I", identity) + struct.pack(">I", len(raw)) + raw + struct.pack(">f", score)


@pytest.mark.skipif(shutil.which("go") is None, reason="needs Go")
def test_generated_go_round_trips_and_matches_independent_bytes(described, tmp_path):
    module = tmp_path / "module"
    (module / "cmd").mkdir(parents=True)
    (module / "go.mod").write_text("module sample\n\ngo 1.22\n", encoding="utf-8")
    receipt = recovered_codec_go.generate(described, module / "codec", "codec", ["sample.Pkg"],
                                          ["sample.Body.First", "sample.Body.Second", "sample.Body.Third"])
    assert [t["type"] for t in receipt["types"]] == ["sample.Bag", "sample.Body", "sample.Head", "sample.Item", "sample.Pkg"]
    again = recovered_codec_go.generate(described, tmp_path / "again", "codec", ["sample.Pkg"],
                                        ["sample.Body.First", "sample.Body.Second", "sample.Body.Third"])
    assert again["files"] == receipt["files"]
    (module / "cmd" / "main.go").write_text(GO_MAIN, encoding="utf-8")
    run = subprocess.run(["go", "run", "./cmd"], cwd=module, capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stdout + run.stderr
    bag = (struct.pack(">h", 2) + _item(7, "名", 1.5) + _item(8, "", 0.0) + b"\x01" + _item(9, "x", 0.0)
           + struct.pack(">ii", -1, 3))
    head = struct.pack(">HHIH", 0x3243, 101, 10 + len(bag), 1)  # Len and Ver are patched by the packer
    assert run.stdout.strip() == (head + bag).hex()


RUNTIME_CS = '''using System;
using System.Text;
namespace Base {
public enum Error { Ok = 0, Short = -1 }
public interface Struct { }
public class Stack { }
public class Writer {
    private byte[] data; private int used;
    public Writer(int capacity) { data = new byte[capacity]; }
    public byte[] Bytes() { return data; }
    public int Used() { return used; }
    public int getUsedSize() { return used; }
    private Error Put(ulong value, int size) { for (int i = size - 1; i >= 0; i--) data[used++] = (byte)(value >> (8 * i)); return Error.Ok; }
    public Error writeUInt8(byte v) { return Put(v, 1); }
    public Error writeInt16(short v) { return Put((ushort)v, 2); }
    public Error writeUInt16(ushort v) { return Put(v, 2); }
    public Error writeUInt16(ushort v, int at) { data[at] = (byte)(v >> 8); data[at + 1] = (byte)v; return Error.Ok; }
    public Error writeInt32(int v) { return Put((uint)v, 4); }
    public Error writeUInt32(uint v) { return Put(v, 4); }
    public Error writeFloat(float v) { return Put((uint)BitConverter.SingleToInt32Bits(v), 4); }
    public Error writeString(string s, int max) { var b = Encoding.UTF8.GetBytes(s ?? ""); if (b.Length + 1 > max) return Error.Short; Put((uint)(b.Length + 1), 4); foreach (var x in b) data[used++] = x; data[used++] = 0; return Error.Ok; }
}
public class Reader {
    private byte[] data; private int at, length;
    public Reader(byte[] bytes, int size) { data = bytes; length = size; }
    private ulong Take(int size) { ulong v = 0; for (int i = 0; i < size; i++) v = (v << 8) | data[at++]; return v; }
    public Error readUInt8(out byte v) { v = (byte)Take(1); return Error.Ok; }
    public Error readInt16(out short v) { v = (short)Take(2); return Error.Ok; }
    public Error readUInt16(out ushort v) { v = (ushort)Take(2); return Error.Ok; }
    public Error readInt32(out int v) { v = (int)Take(4); return Error.Ok; }
    public Error readUInt32(out uint v) { v = (uint)Take(4); return Error.Ok; }
    public Error readFloat(out float v) { v = BitConverter.Int32BitsToSingle((int)Take(4)); return Error.Ok; }
    public Error readString(out string v, int max) { int n = (int)Take(4); v = Encoding.UTF8.GetString(data, at, n - 1); at += n; return Error.Ok; }
}
public static class Cipher { public static byte[] Flip(byte[] data, int count) { for (int i = 0; i < count; i++) data[i] ^= 0xff; return data; } }
}
'''


@pytest.mark.skipif(shutil.which("dotnet") is None, reason="needs the .NET SDK")
def test_samples_come_from_the_recovered_pack_methods(described, tmp_path):
    from grea.development import recovered_codec_samples

    support = tmp_path / "runtime"
    support.mkdir()
    (support / "Runtime.cs").write_text(RUNTIME_CS, encoding="utf-8")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"schemaVersion": 1, "runtime": {
        "writer": "Base.Writer", "reader": "Base.Reader", "stack": "Base.Stack", "writerBytes": "Bytes", "writerSize": "Used"},
        "samples": [{"name": "item", "type": "sample.Item", "values": {"Id": 7, "Name": "名", "Score": 1.5}},
                    {"name": "bag", "type": "sample.Bag", "values": {"Cnt": 1, "Items": [{"Id": 8}], "Have": 1, "Extra": {"Id": 9},
                                                                     "Tags": [-1, 3]}}],
        "calls": [{"name": "flip", "method": "Base.Cipher.Flip", "args": [{"bytes": "00ff10"}, {"int": 2}]}]}), encoding="utf-8")
    description = tmp_path / "codec.json"  # written by the fixture
    receipt = recovered_codec_samples.run(description, [tmp_path / "src"], [support], spec, tmp_path / "samples.json")
    assert receipt["failed"] == [] and receipt["build"]["types"] == 2  # Item and Bag only; Head, Body and Pkg stay out
    rows = {r["name"]: r for r in json.loads((tmp_path / "samples.json").read_text(encoding="utf-8"))["samples"]}
    assert rows["item"]["pack"] == _item(7, "名", 1.5).hex()
    assert rows["item"]["unpack"] == "repacked-equal"
    bag = struct.pack(">h", 1) + _item(8, "", 0.0) + b"\x01" + _item(9, "", 0.0) + struct.pack(">ii", -1, 3)
    assert rows["bag"]["pack"] == bag.hex() and rows["bag"]["unpack"] == "repacked-equal"
    call = json.loads((tmp_path / "samples.json").read_text(encoding="utf-8"))["calls"][0]
    assert call["result"] == "ff0010" and call["argsAfter"] == ["ff0010", 2]
