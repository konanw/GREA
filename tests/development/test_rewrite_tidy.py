import json
from pathlib import Path

from grea.commands.interface import inventory
from grea.development.csharp import _resolve_toolchain
from grea.development.rewrite.tidy import RULES, rewrite


VALUES = """using System;
class Values
{
    struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
    }
    static float Literal() => BitConverter.Int32BitsToSingle(1065353216);
    static float MinusZero() => BitConverter.Int32BitsToSingle(int.MinValue);
    static float Nan() => BitConverter.Int32BitsToSingle(2143289345);
    static float Subnormal() => BitConverter.Int32BitsToSingle(1);
    static float Infinity() => BitConverter.Int32BitsToSingle(2139095040);
    static float Identity(float input) => BitConverter.Int32BitsToSingle(BitConverter.SingleToInt32Bits(input));
    static Vector3 Packed(float a, float b, float c)
    {
        ulong pack = (uint)BitConverter.SingleToInt32Bits(a)
            | ((ulong)(uint)BitConverter.SingleToInt32Bits(b) << 32);
        return new Vector3(BitConverter.Int32BitsToSingle((int)pack),
            BitConverter.Int32BitsToSingle((int)(pack >> 32)), c);
    }
    static float Reassigned(float a, float b)
    {
        ulong pack = (uint)BitConverter.SingleToInt32Bits(a)
            | ((ulong)(uint)BitConverter.SingleToInt32Bits(b) << 32);
        a += b;
        return BitConverter.Int32BitsToSingle((int)pack);
    }
    static float Checked(float a, float b)
    {
        ulong pack = checked((uint)BitConverter.SingleToInt32Bits(a)
            | ((ulong)(uint)BitConverter.SingleToInt32Bits(b) << 32));
        return BitConverter.Int32BitsToSingle((int)pack);
    }
    static float Effect() => throw new Exception();
    static float PackedEffect(float a) => BitConverter.Int32BitsToSingle((int)
        ((uint)BitConverter.SingleToInt32Bits(a) | ((ulong)(uint)BitConverter.SingleToInt32Bits(Effect()) << 32)));
    static float Converted(int input) => BitConverter.Int32BitsToSingle(BitConverter.SingleToInt32Bits(input));
}
"""

LOCALS = """using System;
class Locals
{
    static void Touch() {}
    static void Mutate(ref int n) { n++; }
    static void Set(out int n) { n = 3; }
    static void Observe(in int n) { }
    static int Select(byte n) => 1;
    static int Select(long n) => 2;
    static int Copy(int n) { int alias = n; Touch(); return alias + alias; }
    static int Deferred(int n) { int alias; alias = n; return alias; }
    static int Constant() { int constant = 7; return constant; }
    static int Overload() { int constant = 1; return Select(constant); }
    static void DynamicAssignment(dynamic d) { int constant = 1; d.Small = constant; }
    static int EffectOrder(int n) { int alias = Math.Abs(n); Touch(); return alias; }
    static int Write(int n) { int alias = n; n++; return alias; }
    static int ByRef(int n) { int alias = n; Mutate(ref n); return alias; }
    static int Out(int n) { int alias = n; Set(out alias); return alias; }
    static int In(int n) { int alias = n; Observe(alias); return alias; }
    static int Capture(int n) { int alias = n; Action later = () => n++; later(); return alias; }
    static string Name(int n) { int alias = n; return nameof(alias); }
    static int Identity(int n) => (int)n;
    static long RealConversion(int n) => (long)n;
    static object Dynamic(dynamic n) => (object)n;
    static void Box(int n, object[] items)
    {
        object box = n;
        object alias = box;
        items[0] = alias;
        if (!ReferenceEquals(box, items[0])) throw new Exception();
    }
    static void Rebox(int n, object[] items)
    {
        object box = n;
        object alias = box;
        box = n;
        items[0] = alias;
    }
    static int Repeat() { int counter = 0; Touch(); counter = 0; return counter; }
    static int RepeatRef() { int counter = 0; Mutate(ref counter); counter = 0; return counter; }
    static int RepeatElsewhere(bool set) { int counter = 0; if (set) { counter = 0; } return counter; }
}
"""

CLOSURES = """using System;
namespace UnityEngine
{
    public class MonoBehaviour { }
    public sealed class SerializeField : Attribute { }
}
class Closures
{
    private int recoveredField10;
    public int recoveredField11;
    [UnityEngine.SerializeField] private int recoveredField12;
    private int recoveredField13;
    private int GreaSourceMethod1(int value) => value + 2;
    private void GreaSourceMethod2() => this.Tick();
    private void GreaSourceMethod3() {}
    private void GreaSourceMethod4() { Touch(); Touch(); }
    private static void Touch() { }
    private void Tick() { recoveredField10++; }
    private int GreaSourceMethod15(int value) => value + 15;
    private int GreaSourceMethod16(int value) => value + 16;
    private int GreaSourceMethod8(object argument) => argument.GetHashCode();
    int Apply(int input)
    {
        var apply = new Func<int, int>(GreaSourceMethod1);
        return apply(input);
    }
    void Fire() { new Action(this.GreaSourceMethod2)(); }
    Action Escape() => new Action(GreaSourceMethod3);
    int LocalReceiver(int input)
    {
        var receiver = new Closures();
        var apply = new Func<int, int>(receiver.GreaSourceMethod15);
        return apply(input);
    }
    int UnprovenReceiver(Closures receiver, int input)
    {
        var apply = new Func<int, int>(receiver.GreaSourceMethod16);
        return apply(input);
    }
    int Variance(string value)
    {
        var apply = new Func<string, int>(GreaSourceMethod8);
        return apply(value);
    }
    void MultiUse()
    {
        new Action(GreaSourceMethod4)();
        new Action(GreaSourceMethod4)();
    }
    string UseName() => nameof(recoveredField13);
    private sealed class GreaSourceType5 { public int State; }
    private sealed class GreaSourceType6 : UnityEngine.MonoBehaviour {}
    int Make()
    {
        var state = new GreaSourceType5();
        return state.State;
    }
    private sealed class GreaSourceType7
    {
        public static readonly GreaSourceType7 recoveredField70;
        public static Func<int, int> recoveredField71;
        static GreaSourceType7() { recoveredField70 = new GreaSourceType7(); }
        internal int GreaSourceMethod7(int value) => value + 1;
    }
    int Cached(int input)
    {
        var callback = GreaSourceType7.recoveredField71
            ?? (GreaSourceType7.recoveredField71 = new Func<int, int>(GreaSourceType7.recoveredField70.GreaSourceMethod7));
        return callback(input);
    }
    private sealed class GreaSourceType9
    {
        public static readonly GreaSourceType9 recoveredField90 = new GreaSourceType9();
        public static Func<int, int> recoveredField91;
        internal int GreaSourceMethod9(int value) => value + 1;
    }
    Func<int, int> CachedEscape() => GreaSourceType9.recoveredField91
        ?? (GreaSourceType9.recoveredField91 = new Func<int, int>(GreaSourceType9.recoveredField90.GreaSourceMethod9));
}
"""


def _setup(tmp_path, files, *, net8=False):
    source = tmp_path / "src"
    source.mkdir()
    for name, code in files.items():
        (source / name).write_text(code, encoding="utf-8")
    manifest = tmp_path / "compile.json"
    inputs = {"assemblies": [{"name": "Fixture", "sourceFiles": list(files)}]}
    if net8:
        sdk = Path(_resolve_toolchain()["sdkRoot"])
        pack = sorted(sdk.parent.parent.glob("packs/Microsoft.NETCore.App.Ref/*/ref/net8.0"))[-1]
        inputs["frameworkReferences"] = sorted(str(path) for path in pack.glob("*.dll"))
    manifest.write_text(json.dumps(inputs), encoding="utf-8")
    return source, manifest


def test_tidy_checks_rules_and_saves_mapping_and_samples(tmp_path):
    originals = {"Values.cs": VALUES, "Locals.cs": LOCALS, "Closures.cs": CLOSURES}
    source, manifest = _setup(tmp_path, originals, net8=True)
    (source / "Closures.cs.meta").write_bytes(b"guid: synthetic\n")
    output, report = tmp_path / "out", tmp_path / "tidy.json"
    result = rewrite(source, manifest, report, output=output)
    assert result["status"] == "ok", json.loads(report.read_text())["assemblies"][0]["diagnosticsAfter"]
    assert all(result["counts"][rule] > 0 and result["skippedByRule"][rule] > 0 for rule in RULES)
    assert (output / "Closures.cs.meta").read_bytes() == b"guid: synthetic\n"
    assert all((source / name).read_text() == code for name, code in originals.items())

    values = (output / "Values.cs").read_text()
    assert "Literal() => (1F)" in values and "Identity(float input) => (input)" in values
    assert "new Vector3((a),\n            (b), c)" in values
    for method in ("MinusZero", "Nan", "Subnormal", "Infinity", "Reassigned", "Checked", "PackedEffect", "Converted"):
        assert next(line for line in VALUES.splitlines() if " " + method + "(" in line) in values
    assert values.count("ulong pack") == 2
    assert values.count("(int)pack") == 2

    locals_text = (output / "Locals.cs").read_text()
    assert "Touch(); return n + n;" in locals_text
    assert "return (7);" in locals_text and "Deferred(int n) { return n;" in locals_text
    assert "Identity(int n) => (n)" in locals_text
    assert "object box = n;" in locals_text and "items[0] = box;" in locals_text
    assert "Touch(); counter = 0;" not in locals_text
    for method in ("Overload", "DynamicAssignment", "EffectOrder", "Write", "ByRef", "Out", "In", "Capture", "Name",
                   "RealConversion", "Dynamic", "RepeatRef", "RepeatElsewhere"):
        assert next(line for line in LOCALS.splitlines() if " " + method + "(" in line) in locals_text
    assert "box = n;\n        items[0] = alias;" in locals_text

    closures = (output / "Closures.cs").read_text()
    assert "new Func<int, int>((value) => value + 2)" in closures
    assert "new Action(() => this.Tick())()" in closures
    assert "var receiver = new Closures();" in closures
    assert "new Func<int, int>((value) => value + 15)" in closures
    assert "receiver.UnprovenReceiver_1" in closures
    assert "Escape() => new Action(Escape_1)" in closures
    assert "new Func<string, int>(Variance_1)" in closures
    assert "private sealed class MakeClosure" in closures and "new MakeClosure()" in closures
    assert "new global::System.Func<int, int>((value) => value + 1)" in closures
    assert "GreaSourceType7" not in closures
    assert "GreaSourceType6 : UnityEngine.MonoBehaviour" in closures
    assert "recoveredField11" in closures and "recoveredField12" in closures and "nameof(recoveredField13)" in closures
    assert "recoveredField10" not in closures and "int32++" in closures
    assert "CachedEscape() =>" in closures and "recoveredField91" in closures

    names = json.loads((tmp_path / "tidy.json.names.json").read_text())
    assert names["verified"] is True
    assert any(row["oldName"].endswith("GreaSourceType5") and row["newName"] == "MakeClosure" for row in names["names"])
    assert any(row["kind"] == "cache-to-lambda" and row["oldName"].endswith("GreaSourceType7") for row in names["names"])
    samples = json.loads(report.read_text())["methodSamples"]
    assert len(samples) <= 20
    assert any("BitConverter.Int32BitsToSingle" in sample["before"] and "1F" in sample["after"] for sample in samples)


def test_tidy_selects_rules_and_blocks_broken_source(tmp_path):
    original = """class Broken {
        float Value() => System.BitConverter.Int32BitsToSingle(1065353216);
        int Identity(int n) => (int)n;
        int Fail() => Missing();
    }"""
    source, manifest = _setup(tmp_path, {"Broken.cs": original})
    report, mapping, output = tmp_path / "tidy.json", tmp_path / "map.json", tmp_path / "candidate"
    result = rewrite(source, manifest, report, output=output, enabled=("float-bits", "casts"),
                     disabled=("casts",), name_map=mapping)
    assert result["status"] == "blocked" and not output.exists()
    assert result["counts"] == {"float-bits": 1}
    assert (source / "Broken.cs").read_text() == original
    receipt = json.loads(report.read_text())
    assembly = receipt["assemblies"][0]
    assert not assembly["compiledBefore"] and not assembly["compiledAfter"]
    assert assembly["newErrors"] == 0 and assembly["diagnosticsAfter"][0]["id"] == "CS0103"
    assert json.loads(mapping.read_text()) == {"verified": False, "names": []}
    action = next(command for command in inventory()["commands"] if command["action"] == "rewrite-tidy")
    assert action["exclusiveGroups"][0]["required"]


def test_tidy_keeps_original_when_copy_propagation_deepens_expression(tmp_path):
    code = "public class Deep { public int M() { int copy = 7; return copy; } }"
    simple = "public class Simple { public int N(int n) { int copy = n; return copy; } }"
    source, manifest = _setup(tmp_path, {"Deep.cs": code, "Simple.cs": simple})
    report, output = tmp_path / "tidy.json", tmp_path / "output"
    args = dict(enabled=["copy"], max_expression_depth=1)

    result = rewrite(source, manifest, report, output=output, **args)
    data = json.loads(report.read_text())
    assembly, = data["assemblies"]
    rows = {row["path"]: row for row in assembly["files"]}
    assert result["status"] == "ok" and assembly["newErrors"] == 0
    deep = rows["Deep.cs"]
    assert not deep["changed"] and deep["skipped"]["expression_complexity"] == 1
    finding, = deep["complexity"]
    assert finding["member"] == "M" and finding["expressionDepth"] == 2
    assert finding["binaryChain"] == 0
    assert (output / "Deep.cs").read_text() == code
    assert rows["Simple.cs"]["changed"]
    assert all(sample["path"] != "Deep.cs" for sample in data["methodSamples"])


def test_tidy_detects_deep_statements_with_shallow_expressions(tmp_path):
    branches = "".join(f"if (n != {index}) {{ n++; }} else {{" for index in range(70))
    code = "public class Nested { public int Read(int n) { " + branches + "n++;" + "}" * 70
    code += " int copy = 7; return copy; } }"
    source, manifest = _setup(tmp_path, {"Nested.cs": code})
    report, output = tmp_path / "tidy.json", tmp_path / "output"
    result = rewrite(source, manifest, report, output=output, enabled=["copy"])

    row, = json.loads(report.read_text())["assemblies"][0]["files"]
    finding, = row["complexity"]
    assert result["status"] == "ok" and not row["changed"]
    assert finding["member"] == "Read" and finding["statementDepth"] == 71
    assert finding["expressionDepth"] == finding["binaryChain"] == 0
    assert (output / "Nested.cs").read_text() == code
