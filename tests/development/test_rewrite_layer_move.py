"""Exercise assembly moves through the public command against synthetic Unity inputs."""
import gzip
import json
import subprocess

import pytest

from grea.commands.interface import inventory
from grea.development.rewrite import layer_assets, layer_imports
from grea.development.rewrite.layer_move import rewrite
from grea.development.rewrite.layer_plan import Layout
from grea.host.roslyn import resolve_toolchain


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding="utf-8")


def fixture(root):
    project = root / "project"
    specs = {}
    meta_id = 0
    for name, directory, refs, pure in (
        ("UnityEngine.CoreModule", "Engine", [], False),
        ("Legacy", "Legacy", ["UnityEngine.CoreModule"], False),
        ("Legacy.Editor", "EditorOnly", [], False),
        ("Example.Domain", "Domain", [], True),
        ("Example.Gameplay", "Gameplay", ["Example.Domain"], True),
        ("Example.Presentation", "Presentation", ["UnityEngine.CoreModule"], False),
        ("Example.Services.Network", "Network", ["Example.Gameplay"], False),
    ):
        write(project / f"Assets/{directory}/{name}.asmdef", dict(name=name, references=refs,
              autoReferenced=False, noEngineReferences=pure, includePlatforms=["Editor"] if name == "Legacy.Editor" else []))
        specs[name] = dict(name=name, sourceFiles=[], projectReferences=refs)

    def source(assembly, name, text):
        nonlocal meta_id
        directory = {"Legacy": "Legacy", "Legacy.Editor": "EditorOnly", "UnityEngine.CoreModule": "Engine",
                     "Example.Presentation": "Presentation"}[assembly]
        file = f"Assets/{directory}/{name}.cs"
        meta_id += 1
        guid = f"{meta_id:032x}"
        write(project / file, text)
        write(project / (file + ".meta"), f"fileFormatVersion: 2\nguid: {guid}\n")
        specs[assembly]["sourceFiles"].append(file)
        return guid

    source("UnityEngine.CoreModule", "EngineStubs", """
namespace UnityEngine
{
    public class Object {}
    public class MonoBehaviour : Object {}
    public class ScriptableObject : Object {}
    public struct Vector3 {}
    namespace Scripting.APIUpdating
    {
        public sealed class MovedFromAttribute : System.Attribute
        {
            public MovedFromAttribute(bool autoUpdateAPI, string sourceNamespace = null,
                string sourceAssembly = null, string sourceClassName = null) {}
        }
    }
}
namespace Spare { public class UnusedByLayer {} }
""")
    widget = source("Legacy", "Widget", "using UnityEngine; namespace Example { public sealed class Widget : "
                    "MonoBehaviour { public Pure Input; } }\n")
    config = source("Legacy", "Settings", "namespace Example { public sealed class Settings : "
                    "global::UnityEngine.ScriptableObject {} }\n")
    source("Legacy", "Button", "namespace Example { public class Button : WindowBase {} }\n")
    source("Example.Presentation", "WindowBase", "namespace Example { public class WindowBase {} }\n")
    specs["Legacy"]["projectReferences"] = ["UnityEngine.CoreModule", "Example.Presentation"]
    write(project / "Assets/Legacy/Legacy.asmdef", dict(name="Legacy", references=specs["Legacy"]["projectReferences"]))
    source("Legacy", "Pure", "namespace Example { public class Pure {} }\n")
    source("Legacy", "Snapshot", "namespace Example { [System.Serializable] public class Snapshot {} }\n")
    source("Legacy", "WithUnusedImport", "using Spare; namespace Example { public class WithUnusedImport {} }\n")
    source("Legacy", "WithUnusedEngineImport", "\ufeffusing UnityEngine;\r\n"
           "namespace Example { public class WithUnusedEngineImport {} }\r\n")
    source("Legacy.Editor", "OnlyInEditor", "namespace Example { public class OnlyInEditor {} }\n")
    source("Legacy", "SymbolBound", "#if LEGACY_SYMBOL\nnamespace Example { public class SymbolBound {} }\n#endif\n")
    source("Legacy", "PureRecord", "namespace Example { [System.Serializable] public class PureRecord {} }\n")
    source("Legacy", "First", "namespace Example { public partial class First { public Second Get() => null; } }\n")
    source("Legacy", "OtherFirst", "namespace Example { public partial class First {} }\n")
    source("Legacy", "Second", "namespace Example { public class Second { public First Get() => null; } }\n")
    source("Legacy", "BadConfigRow", "using V = UnityEngine.Vector3; "
           "namespace Example { public struct BadConfigRow { public V Value; } }\n")
    source("Legacy", "TangledConfigRow", "namespace Example { public class TangledConfigRow { public TangleMgr Mgr; } }\n")
    source("Legacy", "TangleMgr", "namespace Example { public class TangleMgr { public TangledConfigRow Row; } }\n")
    source("Legacy", "HelpNetMgr", "namespace Example { public class HelpNetMgr {} }\n")
    source("Legacy", "EngineMgr", "namespace Example { public class EngineMgr { public UnityEngine.Vector3 V; "
           "public static int Use() => 1; public static System.Type Other() => typeof(Pure); } }\n")
    source("Legacy", "Retained", "namespace Example { public class Retained : UnityEngine.MonoBehaviour "
           "{ public EngineMgr HasLegacy; } }\n")
    write(project / "Assets/View.prefab", "%YAML 1.1\n--- !u!114 &42\nMonoBehaviour:\n"
          f"  m_Script: {{fileID: 11500000, guid: {widget}, type: 3}}\n")
    write(project / "Assets/Settings.asset", "%YAML 1.1\n--- !u!114 &43\nMonoBehaviour:\n"
          f"  m_Script: {{fileID: 11500000, guid: {config}, type: 3}}\n")
    write(project / "Assets/Text.asset", "%YAML 1.1\n--- !u!49 &49\nTextAsset:\n  m_Script:\n")
    write(project / "ProjectSettings/Auditor.asset", "%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n"
          "  m_Script: {fileID: 0}\n  m_EditorClassIdentifier: Example.Settings\n")
    write(project / "ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 6000.0.0f1\n")

    manifests = []
    for mode in ("standalone", "editor"):
        manifests.append(root / f"{mode}.json")
        candidates = [row for row in specs.values() if mode == "editor" or row["name"] != "Legacy.Editor"]
        write(manifests[-1], dict(assemblies=[dict(row, defines=(["UNITY_EDITOR"] if mode == "editor" else [])
                                                   + (["LEGACY_SYMBOL"] if row["name"] == "Legacy" else []))
                                              for row in candidates]))
    rules = root / "rules.json"
    write(rules, dict(sourceAssemblies=["Legacy", "Legacy.Editor"], uiBaseTypes=["Example.WindowBase"], layers={
        "Domain": dict(assembly="Example.Domain", allowReferences=[]),
        "Gameplay": dict(assembly="Example.Gameplay", allowReferences=["Example.Domain"]),
        "Presentation": dict(assembly="Example.Presentation", allowReferences=["Example.Domain", "UnityEngine.CoreModule"]),
        "Services.Network": dict(assembly="Example.Services.Network", allowReferences=["Example.Gameplay"]),
    }, rules=[
        dict(layer="Domain", namePattern=".*ConfigRow"),
        dict(layer="Presentation", namePattern="Snapshot"),
        dict(layer="Services.Network", namePattern=".*NetMgr"),
    ]))
    return project, *manifests, rules


def test_layer_move_publishes_only_verified_candidate(tmp_path):
    project, standalone, editor, rules = fixture(tmp_path)
    receipt = tmp_path / "layer-plan.json"
    output = tmp_path / "published"
    coupling = tmp_path / "coupling.jsonl.gz"
    row = unresolved_script(project)
    baseline = tmp_path / "script-baseline.json"
    write(baseline, {"unresolvedScripts": [row]})
    result = rewrite(project, standalone, editor, rules, receipt, platform="OSXStandalone",
                     script_baseline=baseline, output=output, coupling_evidence=coupling)
    plan = json.loads(receipt.read_text())
    assert result["status"] == "ok", plan["compilation"]
    assert result["compilation"] == {"Standalone": "ok", "Editor": "ok"}
    assert plan["serialization"]["counts"]["movedPointers"] == 2
    assert plan["serialization"]["counts"]["scriptPointers"] == 4
    assert plan["serialization"]["counts"]["settingsWithoutScriptGuid"] == 1
    assert plan["publicationReadback"]["counts"]["resolvedPointers"] == 2
    assert plan["serialization"]["knownBaselineProblems"] == [dict(row, line=4)]
    assert plan["publicationReadback"]["knownBaselineProblems"] == [dict(row, line=4)]
    assert plan["dependencies"]["status"] == "ok"
    assert {(row["assembly"], row["reference"]) for row in plan["dependencies"]["addedReferences"]} == {
        ("Example.Presentation", "Example.Domain"), ("Legacy", "Example.Domain"),
    }

    types = {row["id"].split("::")[-1]: row for row in plan["types"]}
    for display in ("Widget", "Settings", "Button"):
        row = types[f"Example.{display}"]
        assert row["layer"] == "Presentation" and row["decision"] == "move"
        original = project / row["files"][0]
        moved = output / row["destinations"][0]
        assert original.is_file() and not (output / row["files"][0]).exists()
        assert moved.with_suffix(".cs.meta").read_bytes() == original.with_suffix(".cs.meta").read_bytes()
        assert Layout(output).owner(moved.relative_to(output)) == "Example.Presentation"
        if display != "Button":
            assert 'MovedFrom(true, sourceAssembly: "Legacy")' in moved.read_text()
    first, second = types["Example.First"], types["Example.Second"]
    assert first["group"] == second["group"]
    assert first["decision"] == second["decision"] == "move"
    assert len(first["files"]) == len(first["destinations"]) == 2
    assert 'MovedFrom(true, sourceAssembly: "Legacy")' in (output / types["Example.Snapshot"]["destinations"][0]).read_text()
    assert types["Example.PureRecord"]["reason"] == "serialization_requires_engine"
    assert types["Example.OnlyInEditor"]["reason"] == "profile_membership_changes"
    assert types["Example.SymbolBound"]["reason"] == "compiler_symbols_differ"
    assert types["Example.WithUnusedImport"]["reason"] == "candidate_compile_error"
    assert plan["compilation"]["retries"][0]["retainedGroups"] == ["Assets/Legacy/WithUnusedImport.cs"]
    assert types["Example.HelpNetMgr"]["layer"] == "Services.Network"
    assert types["Example.BadConfigRow"]["reason"] == "engine_dependency"
    assert "UnityEngine" in types["Example.BadConfigRow"]["detail"]
    assert types["Example.EngineMgr"]["decision"] == types["Example.Retained"]["decision"] == "retain"
    assert types["Example.TangledConfigRow"]["group"] == types["Example.TangleMgr"]["group"]
    assert types["Example.TangledConfigRow"]["decision"] == types["Example.TangleMgr"]["decision"] == "retain"
    with gzip.open(coupling, "rt", encoding="utf-8") as stream:
        header = json.loads(next(stream))
        assert header["schema"] == "grea-rewrite-layer-coupling/1"
        evidence = [json.loads(line) for line in stream]
    widget = next(row for row in evidence if row["path"] == "Assets/Legacy/Widget.cs")
    assert {(use["source"], use["type"], use["kind"]) for use in widget["uses"]} >= {
        ("Legacy::Example.Widget", "UnityEngine.MonoBehaviour", "inheritance"),
        ("Legacy::Example.Widget", "Example.Pure", "field_type"),
    }
    import_path = "Assets/Legacy/WithUnusedEngineImport.cs"
    variants = []
    for row in evidence:
        if row["path"] == import_path:
            file = dict(path=import_path, sha256=row["sha256"], edits=row["unusedEngineImports"])
            variants.append(dict(assemblies=[dict(success=True, imports=[file])]))
    edit, = layer_imports.common_edits(*variants)
    assert edit["edits"] == [dict(start=3, end=21, line=1)]
    before = (project / import_path).read_bytes()
    assert layer_imports.apply_edits(before, edit) == before.replace(b"using UnityEngine;", b"")
    assert (project / import_path).read_bytes() == before


def test_layer_move_failed_identity_and_review_override(tmp_path):
    project, standalone, editor, rules = fixture(tmp_path)
    unresolved_script(project)
    prior = tmp_path / "review.json"
    write(prior, {"overrides": {"Legacy::Example.Second": None}})
    output = tmp_path / "published"
    receipt = tmp_path / "layer-plan.json"
    result = rewrite(project, standalone, editor, rules, receipt, platform="OSXStandalone", overrides=prior, output=output)
    assert result["status"] == "blocked" and not output.exists()
    assert result["compilation"] == {"Standalone": "ok", "Editor": "ok"}
    plan = json.loads(receipt.read_text())
    assert plan["serialization"]["problems"][0]["reason"] == "unresolved_guid"
    rows = {row["id"]: row for row in plan["types"]}
    assert rows["Legacy::Example.Second"]["classification"] == "review_override"
    assert rows["Legacy::Example.First"]["reason"] == "inseparable_group"
    assert rows["Legacy::Example.First"]["decision"] == rows["Legacy::Example.Second"]["decision"] == "retain"


def unresolved_script(project, path="Assets/Missing.unity", object_id="100"):
    guid, file_id = "12345678901234567890123456789012", "11500000"
    write(project / path, f"%YAML 1.1\n--- !u!114 &{object_id}\nMonoBehaviour:\n"
          f"  m_Script: {{fileID: {file_id}, guid: {guid}, type: 3}}\n")
    return dict(path=path, objectId=object_id, guid=guid, fileId=file_id)


def test_script_baseline_does_not_exempt_same_guid_in_a_new_asset_or_object(tmp_path):
    project = tmp_path / "project"
    known = unresolved_script(project)
    new = unresolved_script(project, "Assets/New.prefab")
    scene = project / known["path"]
    scene.write_text(scene.read_text() + scene.read_text().split("\n", 1)[1].replace("&100", "&200"))
    baseline = layer_assets.baseline_keys({"unresolvedScripts": [known]})
    audit, _ = layer_assets.references(Layout(project), {}, baseline=baseline)
    assert audit["status"] == "blocked"
    assert audit["knownBaselineProblems"] == [dict(known, line=4)]
    assert audit["unresolvedScripts"] == [dict(known, objectId="200", line=7), dict(new, line=4)]


def test_layer_move_command_inventory():
    action = next(row for row in inventory()["commands"] if row["action"] == "rewrite-layer-move")
    assert action["exclusiveGroups"][0]["required"]


def test_keep_admissible_endpoint_when_caller_cannot_move(tmp_path):
    project, standalone, editor, rules = fixture(tmp_path)
    data = json.loads(rules.read_text())
    data["rules"].append(dict(layer="Services.Network", namePattern="TransportMode"))
    write(rules, data)
    for filename, source in (
        ("TransportMode", "namespace Example { public enum TransportMode { Default } }\n"),
        ("CallerConfigRow", "namespace Example { public class CallerConfigRow { public TransportMode Mode; } }\n"),
    ):
        path = f"Assets/Legacy/{filename}.cs"
        write(project / path, source)
        write(project / (path + ".meta"), f"guid: {100 + len(filename):032x}\n")
        for manifest in (standalone, editor):
            data = json.loads(manifest.read_text())
            next(row for row in data["assemblies"] if row["name"] == "Legacy")["sourceFiles"].append(path)
            write(manifest, data)
    receipt = tmp_path / "layer-plan.json"
    result = rewrite(project, standalone, editor, rules, receipt, platform="OSXStandalone", preserve_dependencies=True)
    plan = json.loads(receipt.read_text())
    assert result["status"] == "ok", plan["compilation"]
    rows = {row["id"]: row for row in plan["types"]}
    assert rows["Legacy::Example.CallerConfigRow"]["decision"] == "retain"
    assert rows["Legacy::Example.TransportMode"]["decision"] == "move"


def source(project, directory, name, content, guid):
    path = f"Assets/{directory}/{name}.cs"
    write(project / path, content)
    write(project / (path + ".meta"), f"fileFormatVersion: 2\nguid: {guid:032x}\n")
    return path


def change_manifests(manifests, assembly, sources, references=()):
    for manifest in manifests:
        data = json.loads(manifest.read_text())
        rows = data["assemblies"]
        row = next((row for row in rows if row["name"] == assembly), None)
        if row is None:
            row = dict(name=assembly, sourceFiles=[], projectReferences=[], defines=[])
            if manifest.stem == "editor":
                row["defines"].append("UNITY_EDITOR")
            rows.append(row)
        row["sourceFiles"].extend(sources)
        row["projectReferences"].extend(references)
        write(manifest, data)


def probe(root, paths, program):
    root.mkdir()
    sdk = resolve_toolchain()
    compile_items = "".join(f'<Compile Include="{path}" />' for path in [root / "Program.cs", *paths])
    write(root / "Probe.csproj", f"""<Project Sdk="Microsoft.NET.Sdk">
      <PropertyGroup><TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType>
        <EnableDefaultCompileItems>false</EnableDefaultCompileItems><NuGetAudit>false</NuGetAudit></PropertyGroup>
      <ItemGroup>{compile_items}</ItemGroup>
    </Project>""")
    write(root / "Program.cs", program)
    result = subprocess.run([sdk["dotnet"], "run", "--project", str(root / "Probe.csproj")],
                            cwd=root, text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip().splitlines()[-1]


def test_codec_split_moves_data_preserves_wire_and_rewrites_nested_calls(tmp_path):
    project, standalone, editor, rules = fixture(tmp_path)
    contract = source(project, "Legacy", "Contract", """namespace Wire
{
    public interface IWire
    {
        int Pack(byte[] b, int version);
        int Unpack(byte[] b, int version);
        int Print();
    }
}
""", 100)
    row = source(project, "Legacy", "Row", """using Wire;
namespace Example
{
    public class Row : IWire
    {
        // A supplementary character before several Roslyn spans: 🧪.
        public int Value;
        public int Pack(byte[] b, int version)
        {
            if (b.Length < 2) return -7;
            b[0] = (byte)(Value >> 8);
            b[1] = (byte)this.Value;
            if (version < 2) return 2;
            if (b.Length < 3) return -8;
            b[2] = 0xa5;
            return 3;
        }
        public int Unpack(byte[] b, int version)
        {
            if (b.Length < 2) return -7;
            Value = b[0] << 8 | b[1];
            return version < 2 ? 2 : b.Length < 3 ? -8 : 3;
        }
        public int Print() => Value;
    }
}
""", 101)
    caller = source(project, "Legacy", "Caller", """namespace Example
{
    public static class Caller
    {
        public static int Probe(Row row, byte[] b, int version)
            => row.Pack(b, version: row.Print() == 0 ? 0 : version);
        public static int Decode(Row row, byte[] b, int version) => row.Unpack(b, version);
        public static int Count;
        public static int NullCall(Row row) => row.Print() + row.Print();
        public static int NullWithArgument(Row row) => row.Pack(new byte[++Count], 2);
    }
}
""", 102)
    retained = source(project, "Legacy", "ConstrainedRow", """using Wire;
namespace Example
{
    public class ConstrainedRow : IWire
    {
        public int Pack(byte[] b, int version) => 0;
        public int Unpack(byte[] b, int version) => 0;
        public int Print() => 0;
    }
    public class Container<T> where T : IWire {}
    public static class Reader { public static int Read<T>(T value) where T : IWire => value.Print(); }
}
""", 103)
    constrained = source(project, "Legacy", "GenericRow", """using Wire;
namespace Example
{
    public class GenericRow : IWire
    {
        public int Pack(byte[] b, int version) => 0;
        public int Unpack(byte[] b, int version) => 0;
        public int Print() => 0;
    }
}
""", 104)
    use = source(project, "Legacy", "UseGeneric", """namespace Example
{
    public class UseGeneric
    {
        public Container<GenericRow> Instances;
        public int Load() => Reader.Read(new InferredRow());
    }
}
""", 105)
    inferred = source(project, "Legacy", "InferredRow",
                      (project / constrained).read_text().replace("GenericRow", "InferredRow"), 106)
    change_manifests((standalone, editor), "Legacy", [contract, row, caller, retained, constrained, use, inferred])
    transform = tmp_path / "transforms.json"
    write(transform, dict(codecs=[dict(interface="Legacy::Wire.IWire", typePattern="Example\\..*Row")]))
    result_path, out = tmp_path / "plan.json", tmp_path / "output"
    script_baseline = tmp_path / "script-baseline.json"
    baseline_pointer = unresolved_script(project)
    write(script_baseline, dict(unresolvedScripts=[baseline_pointer]))
    result = rewrite(project, standalone, editor, rules, result_path, platform="OSXStandalone",
                     transforms=transform, output=out, script_baseline=script_baseline)
    plan = json.loads(result_path.read_text())
    assert result["status"] == "ok", plan
    assert plan["publicationReadback"]["knownBaselineProblems"] == [dict(baseline_pointer, line=4)]
    data = next(row for row in plan["types"] if row["id"] == "Legacy::Example.Row")
    assert data["assembly"] == "Example.Domain" and data["decision"] == "move"
    data_path, = data["destinations"]
    assert (out / (data_path + ".meta")).read_bytes() == (project / (row + ".meta")).read_bytes()
    assert not (out / row).exists()
    codec, generic, blocked = (next(row for row in plan["transforms"]["codecs"] if row["id"].endswith(name))
                               for name in ("Example.Row", "Example.GenericRow", "Example.ConstrainedRow"))
    assert codec["decision"] == "split" and codec["callSites"] == 6
    assert generic["reasons"] == [dict(path=use, reason="constrained_generic_use")]
    inferred_row = next(row for row in plan["transforms"]["codecs"] if row["id"].endswith("Example.InferredRow"))
    assert inferred_row["reasons"] == generic["reasons"]
    assert blocked["reasons"] == [dict(path=retained, reason="unsupported_data_declaration")]
    assert Layout(out).owner(codec["codecPath"]) == "Legacy"
    assert "global::Example.RowCodec.Pack" in (out / caller).read_text()
    assert " : IWire" in (project / row).read_text()
    assert "using Wire;" not in (out / data_path).read_text()

    program = """using System;
using Example;
var row = new Row { Value = 0xabcd };
foreach (int version in new[] { 1, 2 })
    foreach (int size in new[] { 1, 2, 3 })
    {
        byte[] b = new byte[size];
        int result = Caller.Probe(row, b, version);
        var decoded = new Row();
        int read = Caller.Decode(decoded, b, version);
        Console.Write($"{result}:{read}:{Convert.ToHexString(b)}:{decoded.Value}|");
    }
try { Caller.NullWithArgument(null); } catch (NullReferenceException) { Console.WriteLine(Caller.Count); }
"""
    baseline = probe(tmp_path / "before", [project / path for path in (contract, row, caller)], program)
    moved = {row["source"]: row["to"] for row in plan["moves"]}
    after = probe(tmp_path / "after", [out / moved.get(path, path) for path in
                                       (contract, data_path, caller, codec["codecPath"])], program)
    assert after == baseline == "-7:-7:00:0|2:2:ABCD:43981|2:2:ABCD00:43981|-7:-7:00:0|-8:-8:ABCD:43981|3:3:ABCDA5:43981|1"


@pytest.mark.parametrize("host", ["Example.Domain", "Legacy"])
def test_shared_public_values_and_numeric_candidates(tmp_path, host):
    project, standalone, editor, rules = fixture(tmp_path)
    auxiliary = "LegacyAux"
    write(project / "Assets/Aux/LegacyAux.asmdef", dict(name=auxiliary, references=["Legacy"]))
    config = json.loads(rules.read_text())
    config["sourceAssemblies"].append(auxiliary)
    config["rules"][:0] = [dict(layer="Services.Network", namePattern="WireFlag|WireValue")]
    write(rules, config)
    flag = source(project, "Legacy", "WireFlag", """namespace Shared
{
    [System.Flags] public enum WireFlag : uint { High = 0x80000000, Low = 1 }
}
""", 100)
    values = source(project, "Legacy", "WireValue", """namespace Shared
{
    public static class WireValue { public const WireFlag Flag = WireFlag.High | WireFlag.Low; }
}
""", 101)
    implementation = """namespace Shared
{
    internal static class FloatMath
    {
        internal static float Divide(float left, float right) => left / right;
        internal static float Round(float number) => System.BitConverter.Int32BitsToSingle(
            System.BitConverter.SingleToInt32Bits(number));
    }
}
"""
    first = source(project, "Legacy", "FloatMath", implementation, 102)
    second = source(project, "Aux", "FloatMath", implementation, 103)
    local = source(project, "Legacy", "Caller", """namespace Example
{
    public static class Caller
    {
        public static Shared.WireFlag Value() => Shared.WireValue.Flag | Shared.WireFlag.Low;
        public static float Divide(float l, float r) => Shared.FloatMath.Divide(l, r);
    }
}
""", 104)
    remote = source(project, "Aux", "OtherNetMgr", """namespace Example
{
    public static class OtherNetMgr
    {
        public static Shared.WireFlag Value() => Shared.WireValue.Flag | Shared.WireFlag.Low;
        public static float Round(float v) => Shared.FloatMath.Round(v);
    }
}
""", 105)
    change_manifests((standalone, editor), "Legacy", [flag, values, first, local])
    change_manifests((standalone, editor), auxiliary, [second, remote], ["Legacy"])
    transforms = tmp_path / "transforms.json"
    selection = dict(numeric=["Shared.FloatMath"], shareValues=True)
    if host != "Example.Domain":
        selection["numericAssembly"] = host
    write(transforms, selection)
    receipt, out = tmp_path / "plan.json", tmp_path / "output"
    result = rewrite(project, standalone, editor, rules, receipt, platform="OSXStandalone",
                     transforms=transforms, output=out)
    plan = json.loads(receipt.read_text())
    assert result["status"] == "ok", plan
    rows = {row["id"]: row for row in plan["types"]}
    for name in ("WireFlag", "WireValue"):
        row = rows[f"Legacy::Shared.{name}"]
        assert row["decision"] == "move" and row["classification"] == "shared_value"
        assert Layout(out).owner(row["destinations"][0]) == "Example.Domain"
    numeric, = plan["transforms"]["numeric"]
    assert numeric["decision"] == "merge"
    assert numeric["consumers"] == ["Legacy", "LegacyAux"]
    shared = numeric["destination"]
    assert (out / first).exists() == (host == "Legacy")
    assert not (out / second).exists()
    assert Layout(out).owner(shared) == host
    if host == "Legacy":
        assert shared == first
        assert rows["Legacy::Shared.FloatMath"]["decision"] == "retain"
        assert plan["summary"]["layers"]["Domain"]["movedTypes"] == sum(
            row["decision"] == "move" and row["assembly"] == "Example.Domain" for row in rows.values())
    assert (out / (shared + ".meta")).read_bytes() == (project / (first + ".meta")).read_bytes()
    assert (project / second).read_text() == implementation

    program = """using System;
var vectors = new[] { (0x80000000u, 0x3f800000u), (1u, 0x3f000000u),
    (0x7fc12345u, 0x40000000u), (0x7f800000u, 0u), (0x3f800000u, 0x40400000u) };
foreach (var (a, b) in vectors)
{
    float left = BitConverter.Int32BitsToSingle(unchecked((int)a));
    float right = BitConverter.Int32BitsToSingle(unchecked((int)b));
    Console.Write(BitConverter.SingleToInt32Bits(Shared.FloatMath.Divide(left, right)).ToString("x8"));
    Console.Write(BitConverter.SingleToInt32Bits(Shared.FloatMath.Round(left)).ToString("x8"));
}
Console.WriteLine();
"""
    before = probe(tmp_path / "before", [project / first], program)
    assert before == probe(tmp_path / "after", [out / shared], program)
