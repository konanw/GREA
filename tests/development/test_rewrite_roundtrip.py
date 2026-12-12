import hashlib
import json
import os
from pathlib import Path

import pytest

from grea.commands.interface import inventory
from grea.development.rewrite import roundtrip
from grea.development.rewrite.roundtrip import _decompiler, rewrite
from grea.host.roslyn import resolve_toolchain


@pytest.fixture(scope="module")
def sdk():
    toolchain = os.environ.get("GREA_TEST_DOTNET")
    try:
        _decompiler()
        return resolve_toolchain(toolchain)
    except Exception as error:
        if toolchain:
            raise
        pytest.skip(str(error))


def fixture(folder, assemblies):
    source = folder / "source"
    manifest = folder / "compile.json"
    specs = []
    for name, files in assemblies.items():
        for path, code in files.items():
            file = source / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(code.encode())
        specs.append(dict(name=name, sourceFiles=list(files)))
    manifest.write_text(json.dumps(dict(assemblies=specs)), encoding="utf-8")
    return source, manifest


def report_at(report):
    assemblies = json.loads(report.read_text())["assemblies"]
    return assemblies, {row["path"]: row for assembly in assemblies for row in assembly["files"]}


def test_roundtrip_file_ownership_and_filters(tmp_path, sdk):
    body = "int greaVar0 = value + 4; return greaVar0;"
    source, manifest = fixture(tmp_path, {
        "Runtime": {
            "Widget.cs": """using System;
namespace UnityEngine {
    public class MonoBehaviour {}
    public class ScriptableObject {}
    public class SerializeField : Attribute {}
}
namespace Sample {
    [Serializable] public class Widget : UnityEngine.MonoBehaviour {
        [UnityEngine.SerializeField] private int points;
        public int Read() { int greaVar0 = points; return greaVar0; }
        private void Load(out int value) { value = points; }
        public int ReadByRef() { int sourceLocal; Load(out sourceLocal); return sourceLocal; }
        public class Nested {}
    }
    public class Sprite {}
}""",
            "PartialA.cs": "namespace Parts { public partial class Shared { public int A(int value) { " + body + " } } }",
            "PartialB.cs": "namespace Parts { public partial class Shared { public int B(int value) { " + body + " } } }",
            "SharedSkip.cs": "partial class Paired { int M(int value) { " + body + " } }",
            "SkipIf.cs": "#if FEATURE\ninternal class Inactive {}\n#endif\npartial class Paired {}\n",
            "Region.cs": "#region test\nclass Region { int M(int value) { " + body + " } }\n#endregion",
            "Handwritten.cs": "class Handwritten { }",
            "Excluded.cs": "class Excluded { int M(int value) { " + body + " } }",
            "Gap.cs": "class Gap { int M(int value) { " + body + " } }",
            "Data.cs": "class Data : UnityEngine.ScriptableObject { int M(int value) { " + body + " } }",
        },
        "Layer.Core": {"Layer/Code.cs": "class Code { int M(int value) { " + body + " } }"},
    })
    (source / "Widget.cs.meta").write_bytes(b"guid: fixed\n")
    report = tmp_path / "roundtrip.json"
    target = tmp_path / "output"
    options = dict(toolchain=sdk, allow_errors_in=["Gap.cs"], exclude_glob=["Excl*.cs"],
                   exclude_assembly=["Layer.*"])
    dry = rewrite(source, manifest, report, dry_run=True, **options)
    assert dry["status"] == "ok"
    assert dry["changedFiles"] == 4
    assert not target.exists()
    original_widget = (source / "Widget.cs").read_bytes()
    result = rewrite(source, manifest, report, output=target, **options)
    assert result["status"] == "ok"
    assert (source / "Widget.cs").read_bytes() == original_widget
    assemblies, rows = report_at(report)
    assert all(row["compiledBefore"] and row["compiledAfter"] for row in assemblies)
    assert all(not row["typeMismatches"] for row in assemblies)
    widget = (target / "Widget.cs").read_text()
    for token in ("class Widget : MonoBehaviour", "class Nested", "class Sprite", "[Serializable]",
                  "[SerializeField]", "int points"):
        assert token in widget
    assert "sourceLocal" in widget
    assert "this." not in widget
    assert (target / "Widget.cs.meta").read_bytes() == (source / "Widget.cs.meta").read_bytes()
    assert "class Data : ScriptableObject" in (target / "Data.cs").read_text()
    for filename, expected, absent in [("PartialA.cs", " A(", " B("), ("PartialB.cs", " B(", " A(")]:
        code = (target / filename).read_text()
        assert "partial class Shared" in code and expected in code and absent not in code
        assert "greaVar0" not in code
    for filename, reason in {
        "SkipIf.cs": "preprocessor_directive", "Region.cs": "preprocessor_directive",
        "SharedSkip.cs": "shared_type_with_skipped_file", "Handwritten.cs": "no_residue",
        "Excluded.cs": "excluded_path", "Gap.cs": "allowed_gap", "Layer/Code.cs": "excluded_assembly",
    }.items():
        assert rows[filename]["reason"] == reason
        assert (target / filename).read_bytes() == (source / filename).read_bytes()
        assert rows[filename]["beforeSha256"] == rows[filename]["afterSha256"]
    assert rows["Widget.cs"]["markersBefore"]["greaVar"] == 2
    assert rows["Widget.cs"]["markersAfter"]["greaVar"] == 0


def test_baseline_compile_failure_leaves_source_untouched(tmp_path, sdk):
    broken = "public class Broken { void M() { greaVarUndefined(); } }"
    source, manifest = fixture(tmp_path, {"Runtime": {"Broken.cs": broken}})
    report = tmp_path / "roundtrip.json"
    target = tmp_path / "output"
    result = rewrite(source, manifest, report, output=target, toolchain=sdk)
    assert result["status"] == "blocked"
    assert not target.exists()
    assert (source / "Broken.cs").read_text() == broken
    assemblies, rows = report_at(report)
    assert assemblies[0]["diagnosticsBefore"][0]["id"] == "CS0103"
    assert rows["Broken.cs"]["reason"] == "baseline_compile_failed"


def test_roundtrip_preserves_marked_members_and_original_closure_identity(tmp_path, sdk):
    keep = {
        "M:Example.Mixed.Read(System.Int32)": """    // Indentation and comments in this overload are part of the source.
    public int Read(int input)  {
        var greaVar0 = new GreaSourceType1();
        return greaVar0.GreaSourceMethod2(input) + GreaGap();
    }
""",
        "M:Example.Mixed.#ctor(System.Int32)": """    public Mixed(int value) : this() { GreaGap(); }
""",
        "M:Example.Mixed.get_Value": """        get  { throw new NotSupportedException("GREA sample"); }
""",
        "M:Example.Mixed.get_Arrow": """    public int Arrow => throw new GreaGapException();
""",
        "M:Example.Mixed.Outer": """    public int Outer() {
        int Local()  { return GreaGap(); }
        return Local() + 1;
    }
""",
    }
    first = """using System;
namespace Example;
public partial class Mixed {
    private static int GreaGap() => 5;
    private sealed class GreaGapException : Exception {}
    public Mixed() { int greaVar0 = 4; Console.WriteLine(greaVar0); }
""" + keep["M:Example.Mixed.#ctor(System.Int32)"] + keep["M:Example.Mixed.Read(System.Int32)"] + """
    public int Read(string input) { int greaVar0 = input.Length; return greaVar0; }
    public int Value {
""" + keep["M:Example.Mixed.get_Value"] + """
        set { int greaVar0 = value; Console.WriteLine(greaVar0); }
    }
""" + keep["M:Example.Mixed.get_Arrow"] + keep["M:Example.Mixed.Outer"] + """
    public int PlainArrow => 5;
    public int NestedLocals(int input) {
        int OuterLocal(int value) {
            int InnerLocal(int number) { return number + input; }
            return InnerLocal(value);
        }
        int greaVar0 = OuterLocal(input);
        return greaVar0;
    }
}
"""
    second = """namespace Example;
public partial class Mixed {
    private class GreaSourceType1 {
        public int GreaSourceMethod2(int x) { int greaVar0 = x + 2; return greaVar0; }
    }
    public int FromSecond() { int greaVar0 = Read(0); return greaVar0; }
}
"""
    source, manifest = fixture(tmp_path, {"Runtime": {
        "Mixed.cs": "\ufeff" + first.replace("\n", "\r\n"),
        "Part.cs": second,
    }})
    manifest.write_text(json.dumps({"assemblies": [{"name": "Runtime", "languageVersion": "10.0",
                                                    "sourceFiles": ["Mixed.cs", "Part.cs"]}]}))
    meta = b"\xef\xbb\xbfguid: fixed\r\n"
    (source / "Mixed.cs.meta").write_bytes(meta)
    report = tmp_path / "roundtrip.json"
    target = tmp_path / "output"

    result = rewrite(source, manifest, report, output=target, toolchain=sdk, allow_errors_in=["Mixed.cs"])
    assemblies, rows = report_at(report)
    assert result["status"] == "ok", (assemblies[0]["diagnosticsBefore"], assemblies[0]["newErrors"])
    assert rows["Mixed.cs"]["changed"] and rows["Part.cs"]["changed"]
    published = (target / "Mixed.cs").read_bytes()
    assert published.startswith(b"\xef\xbb\xbf")
    assert b"\n" not in published.replace(b"\r\n", b"")
    members = {m["signature"]: m for m in rows["Mixed.cs"]["members"]}
    for signature, original in keep.items():
        raw = original.replace("\n", "\r\n").encode()
        assert raw in published
        assert members[signature]["action"] == "preserved"
        assert members[signature]["beforeSha256"] == hashlib.sha256(raw).hexdigest()
    for signature in ("M:Example.Mixed.Read(System.String)", "M:Example.Mixed.set_Value(System.Int32)",
                      "M:Example.Mixed.#ctor", "M:Example.Mixed.get_PlainArrow"):
        assert members[signature]["action"] == "rewritten", members[signature]
    local, = [m for m in members.values() if m["kind"] == "LocalFunctionStatement" and m["gapMarkers"]]
    assert (local["action"], local["reason"]) == ("preserved", "gap_marker")
    normal_locals = [m for m in members.values() if m["kind"] == "LocalFunctionStatement" and not m["gapMarkers"]]
    assert len(normal_locals) == 2
    assert all(m["action"] == "rewritten" for m in normal_locals)
    assert published.count(b"greaVar0") == 2
    assert (target / "Mixed.cs.meta").read_bytes() == meta
    part = (target / "Part.cs").read_text()
    assert "GreaSourceMethod2" in part and "class GreaSourceType1" in part
    assert "greaVar0" not in part and " Read(string " not in part


def test_roundtrip_custom_gap_markers_replace_defaults(tmp_path, sdk):
    code = """class Sample {
    int Custom() { /* MANUAL_HOLE */ int greaVar0 = 1; return greaVar0; }
    int Default() { /* GreaGap */ int greaVar0 = 2; return greaVar0; }
}
"""
    source, manifest = fixture(tmp_path, {"Runtime": {"Sample.cs": code}})
    report = tmp_path / "roundtrip.json"
    result = rewrite(source, manifest, report, dry_run=True, toolchain=sdk,
                     allow_errors_in=["*.cs"], gap_markers=["MANUAL_HOLE"])
    assert result["status"] == "ok"
    assert result["gapMarkers"] == ["MANUAL_HOLE"]
    _, rows = report_at(report)
    assert [(m["action"], m["gapMarkers"]) for m in rows["Sample.cs"]["members"]] == [
        ("preserved", ["MANUAL_HOLE"]), ("rewritten", []),
    ]


@pytest.mark.parametrize("policy, keeps_lifted, keeps_source", [
    ("pdb", True, True),
    ("generated", False, False),
    ("pdb-except-lifted", False, True),
])
def test_roundtrip_local_name_policies(tmp_path, sdk, policy, keeps_lifted, keeps_source):
    code = """
public class Sample {
    public int greaFrameWordField;
    private void Read(out int value) { value = greaFrameWordField; }
    public int Convert(uint value) {
        int greaFrameWord0;
        int greaObject42;
        int greatestValue;
        Read(out greaFrameWord0);
        Read(out greaObject42);
        Read(out greatestValue);
        return unchecked((int)value + greaFrameWord0 + greaObject42 + greatestValue);
    }
    public int Checked(uint value) { return checked((int)value); }
}
"""
    source, manifest = fixture(tmp_path, {"Runtime": {"Sample.cs": code}})
    report = tmp_path / "roundtrip.json"
    target = tmp_path / "output"
    result = rewrite(source, manifest, report, output=target, toolchain=sdk,
                     markers=["Convert"], local_names=policy)
    assert result["status"] == "ok"
    assert result["localNames"] == policy
    assemblies, rows = report_at(report)
    assert assemblies[0]["newErrors"] == []
    assert rows["Sample.cs"]["changed"]
    converted = (target / "Sample.cs").read_text()
    assert "public int greaFrameWordField;" in converted
    assert ("greaFrameWord0" in converted) == keeps_lifted
    assert ("greaObject42" in converted) == keeps_lifted
    assert ("greatestValue" in converted) == keeps_source
    assert "unchecked" not in converted
    assert "checked(" in converted or "checked\n" in converted


@pytest.mark.parametrize("member_projection", [False, True])
def test_candidate_compile_error_blocks_whole_publication(tmp_path, sdk, monkeypatch, member_projection):
    code = "public class Good { public int M() { int greaVar0 = 42; return greaVar0; } }"
    if member_projection:
        code = code[:-1] + " public void Gap() { /* GreaGap */ } }"
    other = "public class Other { public int N() { int greaVar0 = 8; return greaVar0; } }"
    source, manifest = fixture(tmp_path, {"Runtime": {"Good.cs": code, "Other.cs": other}})
    report = tmp_path / "roundtrip.json"
    target = tmp_path / "output"

    # Inject malformed decompiler output after projection, keeping real Roslyn
    # baseline and candidate emits and the real publication pipeline.
    build = roundtrip.build_helper

    def build_with_fault(chain, code, name, **kwargs):
        anchor = "public void SetCandidate(string text, GreaExpressionComplexity.Limits limits)\n        {"
        replacement = anchor + '''
            if (Spec.Logical == "Good.cs")
                text = text.Replace("return 42;", "return missingName;");'''
        assert code.count(anchor) == 1
        return build(chain, code.replace(anchor, replacement), name, **kwargs)

    monkeypatch.setattr(roundtrip, "build_helper", build_with_fault)
    result = rewrite(source, manifest, report, output=target, toolchain=sdk,
                     allow_errors_in=["Good.cs"] if member_projection else [])
    assert result["status"] == "blocked"
    assert not target.exists()
    assert (source / "Other.cs").read_text() == other
    assemblies, rows = report_at(report)
    assert assemblies[0]["compiledBefore"] is True
    assert assemblies[0]["compiledAfter"] is False
    assert assemblies[0]["newErrors"] == assemblies[0]["diagnosticsAfter"]
    error, = assemblies[0]["newErrors"]
    assert (error["path"], error["id"]) == ("Good.cs", "CS0103")
    assert rows["Other.cs"]["changed"] is True


@pytest.mark.parametrize("member_projection", [False, True])
def test_roundtrip_rejects_overlong_binary_chain(tmp_path, sdk, member_projection):
    chain = " + ".join(["value"] * 105)
    gap = "public void Gap() { /* GreaGap */ }" if member_projection else ""
    code = f"public class Deep {{ public int M(int value) {{ int greaVar0 = {chain}; return greaVar0; }} {gap} }}"
    simple = "public class Simple { public int N() { int greaVar0 = 8; return greaVar0; } }"
    source, manifest = fixture(tmp_path, {"Runtime": {"Deep.cs": code, "Simple.cs": simple}})
    meta = source / "Deep.cs.meta"
    meta.write_bytes(b"guid: synthetic\r\n")
    report, output = tmp_path / "roundtrip.json", tmp_path / "output"
    options = dict(toolchain=sdk, allow_errors_in=["Deep.cs"] if member_projection else [])

    result = rewrite(source, manifest, report, output=output, **options)
    assemblies, rows = report_at(report)
    assert result["status"] == "ok" and assemblies[0]["newErrors"] == []
    deep = rows["Deep.cs"]
    assert deep["reason"] == "expression_complexity" and not deep["changed"]
    finding, = deep["complexity"]
    assert finding["member"] == "M" and finding["binaryChain"] == 104
    assert (output / "Deep.cs").read_text() == code
    assert (output / "Deep.cs.meta").read_bytes() == meta.read_bytes()
    assert rows["Simple.cs"]["changed"]
    if member_projection:
        assert all(member["action"] == "preserved" for member in deep["members"])

    rewrite(source, manifest, report, dry_run=True, max_binary_chain=104, **options)
    assert report_at(report)[1]["Deep.cs"]["changed"]


def test_command_schema():
    command = next(c for c in inventory()["commands"]
                   if c["module"] == "code" and c["action"] == "rewrite-roundtrip")
    assert command["exclusiveGroups"] == [{
        "required": True, "options": ["dry_run", "output", "in_place"]
    }]
    assert {p["name"] for p in command["parameters"] if p["repeatable"]} == {
        "marker", "exclude-assembly", "exclude-glob", "allow-errors-in", "gap-marker"
    }
    local_names = next(p for p in command["parameters"] if p["name"] == "local-names")
    assert local_names["default"] == "pdb-except-lifted"
    assert local_names["choices"] == ["pdb", "generated", "pdb-except-lifted"]
