import json

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.pipeline.creator_component_types import ROOT
from recovery.code.js.test_code_draft_environment import compile_check


def test_snapshot_reader_restores_typed_defaults_and_instance_local_references(tmp_path):
    source = tmp_path / "source.js"
    source.write_text('''define("source.js", function(require, module) {
        function Data() { this.state = 0; this.label = "default"; this.privateValue = 123; }
        cc._decorator.property(Data.prototype, "state");
        cc._decorator.property(Data.prototype, "label");
        cc._decorator.ccclass("ViewData")(Data);
    }); require("source.js");''')
    draft = prepare(source, host_profile="cocos-2.4-registration")
    host = draft["report"]["hostProfile"]
    namespace = host["namespace"]
    adapter = host["valueAdapter"]
    profile = host["targetClass"]
    factory, = host["rootFactories"]
    template = (ROOT / "targets" / "CreatorFieldSnapshots.cs").read_text()
    runtime = (template.replace("@@NAMESPACE@@", namespace).replace("@@ADAPTER@@", adapter)
               .replace("@@PROFILE@@", profile))

    def value(kind, data):
        return {"kind": kind, "value": data}

    snapshot = [
        value("object", {
            "__type__": value("string", "ViewData"),
            "label": value("null", None),
            "main": value("node_ref", "views:scene#4"),
            "parts": value("array", [
                value("node_ref", "views:scene#4"),
                value("component_ref", "views:scene#5"),
                value("asset_ref", "views:material"),
                value("node_ref", "views:scene#missing"),
                value("bool", False),
                value("float", 1.25),
                value("null", None),
            ]),
        }),
        {"kind": "literal", "value": "opaque"},
        value("object", {"__type__": value("string", "UnknownData")}),
        value("object", {
            "__type__": value("string", "ViewData"),
            "state": value("float", 1),
            "label": value("string", "serialised"),
        }),
    ]
    literal = json.dumps(json.dumps(snapshot))
    harness = f"""
using V = {namespace}.{adapter};
using Record = {namespace}.{adapter}Object;
using Values = {namespace}.{adapter}Array;
using Grea;

public static class Observe
{{
    public static object Run()
    {{
        var host = {namespace}.{profile}.InstallForSource();
        V.DefineModule("source.js", {namespace}.{factory['targetClass']}.Create());
        V.RequireModule("source.js", null);
        var component = new Record();
        var asset = new Record();
        object Snapshot(Record node) => CreatorFieldSnapshots.Restore("array", {literal}, (kind, id) =>
        {{
            if (kind == "node_ref" && id == "views:scene#4") return node;
            if (kind == "component_ref" && id == "views:scene#5") return component;
            if (kind == "asset_ref" && id == "views:material") return asset;
            return null;
        }}, host);

        var firstNode = new Record();
        var secondNode = new Record();
        var first = (Values)Snapshot(firstNode);
        var second = (Values)Snapshot(secondNode);
        var record = (Record)first[0];
        var parts = (Values)record.ReadKey("parts");
        var opaque = (Record)first[1];
        var specified = (Record)first[3];
        return new object[] {{
            record.ReadKey("__type__"),
            record.ReadKey("state"), record.Contains("label"), record.ReadKey("label"),
            record.Contains("privateValue"), ((Record)first[2]).ReadKey("__type__"),
            specified.ReadKey("state"), specified.ReadKey("label"),
            object.ReferenceEquals(record.ReadKey("main"), firstNode),
            object.ReferenceEquals(parts[0], firstNode),
            object.ReferenceEquals(parts[1], component),
            object.ReferenceEquals(parts[2], asset),
            (object)parts[3], (object)parts[4], (object)parts[5], (object)parts[6],
            object.ReferenceEquals(((Record)second[0]).ReadKey("main"), secondNode),
            opaque.ReadKey("kind"), opaque.ReadKey("value")
        }};
    }}
}}
"""
    result = compile_check(tmp_path, {
        **draft["files"], "CreatorFieldSnapshots.cs": runtime.encode(), "Observe.cs": harness.encode(),
    }, namespace, "Observe.Run()")
    # An inline value is an instance of its class, as the engine builds it: what the constructor sets is there too.
    assert result == [
        "ViewData", 0, True, None, True, "UnknownData", 1, "serialised",
        True, True, True, True, None, False, 1.25, None, True, "literal", "opaque",
    ]
