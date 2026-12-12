import json
import pytest

from grea.commands.interface import inventory
from grea.development.rewrite.delift import rewrite
from grea.kernel.errors import DevelopmentError

FLOW = """class Flow
{
    static int Pre(int limit)
    {
        int i = 0;
        Top: ;
        if (i >= limit) goto Done;
        i += 2;
        goto Top;
        Done: ;
        return i;
    }
    static int Post(int limit)
    {
        int i = 0;
        Top: ;
        i += 2;
        if (i < limit) goto Top;
        return i;
    }
    static int Count(int limit)
    {
        int i = 0, total = 0;
        Top: ;
        if (i >= limit) goto Done;
        total += i;
        i++;
        goto Top;
        Done: ;
        return total;
    }
    static int InBlock(int limit)
    {
        int i = 0;
        Top: ;
        {
            if (i >= limit) goto Done;
            i += 2;
            goto Top;
        }
        Done: ;
        return i;
    }
    static int Prelude(int limit)
    {
        int i = 0;
        Top: ;
        {
            var previous = i;
            if (previous < limit)
            {
                i++;
                goto Top;
            }
        }
        return i;
    }
    static int Diamond(bool test)
    {
        int n;
        if (test) goto Alt;
        n = 3;
        goto End;
        Alt: ;
        n = 5;
        End: ;
        return n;
    }
    static int Optional(bool test)
    {
        int n = 7;
        if (test) goto End;
        n += 8;
        End: ;
        return n;
    }
    static int Table(int value)
    {
        int n;
        if (value == 1) goto One;
        if (value == 2) goto Two;
        goto Other;
        One: { n = 101; goto End; }
        Two: { n = 102; goto End; }
        Other: { n = -1; goto End; }
        End: ;
        return n;
    }
    static int CapturedTable(int value)
    {
        System.Action change = () => value++;
        int n;
        if (value == 1) goto One;
        if (value == 2) goto Two;
        goto Other;
        One: { n = 101; goto End; }
        Two: { n = 102; goto End; }
        Other: { n = -1; goto End; }
        End: ;
        change();
        return n;
    }
    static int ExistingSwitch(int input, int value)
    {
        switch (input)
        {
            case 0:
                if (value == 1) goto One;
                if (value == 2) goto Two;
                goto Other;
                One: { if (value != 7) goto case 1; goto End; }
                Two: { goto End; }
                Other: { goto End; }
                End: ;
                return input;
            case 1:
                return 99;
            default:
                return -1;
        }
    }
    static int Scope(bool test)
    {
        if (test) goto End;
        int local = 8;
        End: ;
        return 4;
    }
    static int UnsafeFor(int limit)
    {
        int i = 0;
        Top: ;
        if (i >= limit) goto Done;
        int seen = i;
        i++;
        goto Top;
        Done: ;
        return i;
    }
    static int UnsafeDo(bool again)
    {
        Top: ;
        int scoped = 1;
        if (again) goto Top;
        return scoped;
    }
    static int UnsafeDiamond(bool test)
    {
        if (test) goto Alt;
        int scoped = 3;
        goto End;
        Alt: ;
        scoped = 5;
        End: ;
        return scoped;
    }
    static int External(bool test)
    {
        int result = 0;
        if (test) goto End;
        if (result == 1) goto End;
        result = 7;
        End: ;
        return result;
    }
    static int NestedContinue(int i)
    {
        while (i++ < 10)
        {
            Top: ;
            {
                if (i % 2 == 0) continue;
                if (i < 4) goto Done;
                i++;
                goto Top;
            }
            Done: ;
            return i;
        }
        return -1;
    }
}
"""

VALUES = """using System;
class Values
{
    int @slot;
    [Obsolete] int @Field = 0;
    int @Property { get { var greaStateValue800 = this.@slot; return greaStateValue800; } }
    static int Compute(int x) => x + 1;
    static void Write() { }
    static void Observe(in int x) { }
    static int Pair(int a, int b) => a + b;
    static int Take(int x) => x;
    static int Safe(int x)
    {
        // 😀 UTF-16 offsets differ from byte offsets
        var greaAlias1 = Compute(x);
        return greaAlias1;
    }
    int Assign(int x)
    {
        var greaStateValue2 = Compute(x);
        this.@slot = greaStateValue2;
        return @slot;
    }
    static int AssignedOnce(int x)
    {
        int greaAlias80;
        greaAlias80 = Compute(x);
        return greaAlias80;
    }
    static int First(int x)
    {
        int greaStateValue11 = Compute(x);
        return Pair(greaStateValue11, Compute(x));
    }
    static int Skips(int x, bool yes)
    {
        var greaStateValue3 = Compute(x);
        Write();
        x += greaStateValue3;
        var greaStateValue4 = Compute(x);
        x = Pair(Compute(x), greaStateValue4);
        var greaStateValue5 = Compute(x);
        x = yes ? greaStateValue5 : 0;
        var greaStateValue6 = Compute(x);
        Observe(greaStateValue6);
        var greaStateValue7 = Compute(x);
        x = greaStateValue7 + greaStateValue7;
        var greaStateValue8 = Compute(x);
        greaStateValue8 = x;
        var greaStateValue9 = Compute(x);
        x = nameof(greaStateValue9).Length;
        var greaStateValue10 = Compute(x);
        x = checked(greaStateValue10);
        var greaStateValue12 = /* preserve */ Compute(x);
        return greaStateValue12;
    }
    static int KeepVerbatim(int @class, int @_)
    {
        return@slotStatic + @class + @_;
    }
    static int @slotStatic;
    static int Placeholder() { throw new NotSupportedException("GREA unrecovered source method 42"); }
    int Gap() { return GreaGap.@Unrecovered(@slot); }
    class GreaGap { public static int @Unrecovered(int x) { return @Take(x); } }
}
"""

CALLER = """using System.Runtime.CompilerServices;
class Caller
{
    static int Compute() => 13;
    static int Line([CallerLineNumber] int line = 0) => line;
    static int Both()
    {
        var greaStateValue1 = Compute();
        return greaStateValue1;
    }
    static int Later() { return Line(); }
}
"""

CALLER_EXPRESSION = """using System.Runtime.CompilerServices;
namespace System.Runtime.CompilerServices
{
    [System.AttributeUsage(System.AttributeTargets.Parameter)]
    sealed class CallerArgumentExpressionAttribute : System.Attribute
    {
        public CallerArgumentExpressionAttribute(string parameterName) { }
    }
}
class CallerExpression
{
    static int Compute() => 13;
    static string Observe(int value, [CallerArgumentExpression("value")] string expression = null) => expression;
    static string Keep()
    {
        var greaStateValue1 = Compute();
        return Observe(greaStateValue1);
    }
}
"""

STORAGE = """using System;
struct ValueReceiver
{
    int value;
    int Set() { value = 2; return value; }
    int Read(int ignored) => value;
    int Keep()
    {
        var greaStateValue1 = Set();
        return this.Read(greaStateValue1);
    }
}
class ReferenceReceiver
{
    int value;
    int Read(int ignored) => value;
    static int Set(ref ReferenceReceiver local) { local = new ReferenceReceiver { value = 2 }; return 3; }
    static int Keep(ReferenceReceiver local)
    {
        var greaStateValue1 = Set(ref local);
        return local.Read(greaStateValue1);
    }
    static int Pick(byte x) => 1;
    static int Pick(long x) => 2;
    static int ConstantOverload()
    {
        var greaStateValue2 = 42;
        return Pick(greaStateValue2);
    }
    static int AmbientChecked(int input)
    {
        var greaStateValue3 = input + 1;
        return checked(greaStateValue3);
    }
    static string DynamicType(object input)
    {
        dynamic greaStateValue4 = input;
        return (object)greaStateValue4 == input ? "same" : "changed";
    }
}
"""


def _write(tmp_path, contents, *, derived=False):
    source = tmp_path / "src"
    source.mkdir()
    for name, code in contents.items():
        (source / name).write_bytes(code if isinstance(code, bytes) else code.encode())
    manifest = tmp_path / "compile.json"
    rows = [{"name": "Main", "sourceFiles": sorted(contents)}]
    if derived:
        (source / "Use.cs").write_text("class Use { int Exec() => Dependency.Read(); }", encoding="utf-8")
        rows.append({"name": "Use", "sourceFiles": ["Use.cs"], "projectReferences": ["Main"]})
    manifest.write_text(json.dumps({"assemblies": rows}), encoding="utf-8")
    return source, manifest


def test_delift_preserves_order_protected_source_and_metadata(tmp_path):
    encoded = b"\xef\xbb\xbf" + VALUES.replace("\n", "\r\n").encode()
    directive = "#if true\nclass Conditional { int Read() { return @Get(); } int Get() => 0; }\n#endif\n"
    source, manifest = _write(tmp_path, {"Values.cs": encoded, "Caller.cs": CALLER,
                                        "CallerExpression.cs": CALLER_EXPRESSION,
                                        "Storage.cs": STORAGE, "Conditional.cs": directive})
    (source / "Values.cs.meta").write_text("guid: synthetic\n")
    output, report = tmp_path / "out", tmp_path / "report.json"
    receipt = rewrite(source, manifest, report, output=output)
    assert receipt["status"] == "ok"
    assert receipt["counts"]["temporaries"] == 4
    assert receipt["counts"]["stateValuesBefore"] - receipt["counts"]["stateValuesAfter"] == 4
    assert receipt["counts"]["linesBefore"] - receipt["counts"]["linesAfter"] == 5
    assert receipt["skipped"]["caller_source_information"] == 2
    assert receipt["skipped"]["preprocessor_directive"] == 1
    assert receipt["skipped"]["recovery_gap"] == 2
    assert receipt["skipped"]["not_single_use"] == 1
    assert receipt["skipped"]["non_adjacent_use"] == 1
    assert receipt["skipped"]["evaluation_order_or_storage"] >= 7
    assert receipt["skipped"]["comment_in_edit"] == 1
    assert (output / "Caller.cs").read_text() == CALLER
    assert (output / "CallerExpression.cs").read_text() == CALLER_EXPRESSION
    assert (output / "Storage.cs").read_text() == STORAGE
    assert (output / "Conditional.cs").read_text() == directive
    out_raw = (output / "Values.cs").read_bytes()
    assert out_raw.startswith(b"\xef\xbb\xbf") and b"\n" not in out_raw.replace(b"\r\n", b"")
    out = out_raw.decode("utf-8-sig")
    assert out.count("return (Compute(x));") == 2
    assert "greaAlias80" not in out
    assert "this.slot = (Compute(x));" in out
    assert "Pair((Compute(x)), Compute(x))" in out
    assert "int @slot;" in out and "[Obsolete] int @Field" in out
    assert "int @Property { get { var greaStateValue800 = this.@slot" in out
    assert "return slotStatic + @class + @_;" in out
    assert "GreaGap.@Unrecovered(@slot)" in out and "return @Take(x);" in out
    assert "greaStateValue12 = /* preserve */" in out
    assert out.split("static int Skips", 1)[1].split("static int KeepVerbatim", 1)[0] == (
        VALUES.split("static int Skips", 1)[1].split("static int KeepVerbatim", 1)[0].replace("\n", "\r\n")
    )
    assert (output / "Values.cs.meta").read_bytes() == (source / "Values.cs.meta").read_bytes()
    assert (source / "Values.cs").read_bytes() == encoded


def test_delift_recovers_only_closed_control_flow_patterns(tmp_path):
    source, manifest = _write(tmp_path, {"Flow.cs": FLOW})
    report = tmp_path / "report.json"
    result = rewrite(source, manifest, report, in_place=True)
    assert result["status"] == "ok"
    for key, count in {"while": 3, "do": 1, "for": 1, "if": 1, "ifElse": 1, "switch": 1}.items():
        assert result["counts"][key] == count
    text = (source / "Flow.cs").read_text()
    assert "while (!(i >= limit))" in text
    assert "while (true)" in text and "if (!(previous < limit)) break;" in text
    assert "do {" in text and "} while (i < limit)" in text
    assert "for (; !(i >= limit); i++)" in text
    assert "switch (value)" in text and "case 1:" in text and "default:" in text
    assert "} else {" in text
    assert "int local = 8;\n        End: ;" in text
    assert "int seen = i;\n        i++;\n        goto Top;" in text
    assert "if (again) goto Top;\n        return scoped;" in text
    assert "Alt: ;\n        scoped = 5;" in text
    assert text.count("if (result == 1) goto End;") == 1
    assert text.count("if (value == 1) goto One;") == 2
    assert "if (value != 7) goto case 1;" in text
    assert "if (i % 2 == 0) continue;" in text
    rows = json.loads(report.read_text())["assemblies"][0]["files"][0]["methods"]
    assert {r["name"] for r in rows} == {
        "Flow.Pre", "Flow.Post", "Flow.Count", "Flow.InBlock", "Flow.Prelude", "Flow.Diamond", "Flow.Optional", "Flow.Table"
    }


def test_delift_checks_source_dependencies_and_blocks_publication_on_errors(tmp_path):
    dep = """public class Dependency { public static int Read() {
            var greaStateValue1 = Compute();
            return greaStateValue1;
        } static int Compute() => 4; }"""
    source, manifest = _write(tmp_path, {"Dependency.cs": dep}, derived=True)
    report = tmp_path / "report.json"
    result = rewrite(source, manifest, report, dry_run=True)
    assert result["status"] == "ok"
    assert [a["name"] for a in result["assemblies"]] == ["Main", "Use"]
    assert all(a["newErrors"] == 0 and a["compiledAfter"] for a in result["assemblies"])
    assert (source / "Dependency.cs").read_text() == dep
    broken = "class Use { int Exec() => Dependency.Missing(); }"
    (source / "Use.cs").write_text(broken)
    output = tmp_path / "out"
    result = rewrite(source, manifest, report, output=output)
    assert result["status"] == "blocked" and not output.exists()
    rows = json.loads(report.read_text())["assemblies"]
    assert rows[1]["diagnosticsBefore"][0]["id"] == "CS0117"
    assert (source / "Dependency.cs").read_text() == dep
    assert (source / "Use.cs").read_text() == broken


def test_delift_requires_unique_and_complete_source_ownership(tmp_path):
    source, manifest = _write(tmp_path, {"One.cs": "class One {}", "Two.cs": "class Two {}"})
    manifest.write_text(json.dumps({"assemblies": [{"name": "Main", "sourceFiles": ["One.cs"]}]}))
    with pytest.raises(DevelopmentError, match="missing from the assembly manifest"):
        rewrite(source, manifest, tmp_path / "report.json", dry_run=True)
    declaration = next(c for c in inventory()["commands"] if c["module"] == "code" and c["action"] == "rewrite-delift")
    assert declaration["exclusiveGroups"][0]["required"]
