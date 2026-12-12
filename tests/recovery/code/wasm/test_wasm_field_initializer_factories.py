import pytest

from grea.recovery.code.wasm.owner_candidates import render_owner
from grea.recovery.code.wasm.wasm_field_initializer_factories import field_factories
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_erased_receiver import run_managed


OWNER = 12
VOID = dict(type="void", identity="void", storage="void")


def field(name, type_name, storage, index, offset):
    return dict(target=name, type=type_name, storage=storage, identity=type_name,
                declaringTypeIndex=OWNER, metadataFieldIndex=index, offset=offset)


def owner_source(fields, initializers, constructor_body=""):
    code, _ = render_owner(
        "public class Child : Parent", "", fields,
        [dict(metadataMethodIndex=18, signature="public void .ctor() { }")], {18: constructor_body},
        field_initializers={item["name"]: item if "valueInitialization" in item else item["expression"]
                            for item in initializers},
    )
    return code + """
        namespace UnityEngine {}
        namespace UnityEngine.Events {}
        namespace UnityEngine.EventSystems {}
        namespace UnityEngine.UI {}
    """


def test_sparse_prebase_array_keeps_default_elements_and_publication(tmp_path):
    array = field("Values", "int[]", "reference", 5, 8)
    base = dict(metadataMethodIndex=61, name=".ctor", owner="Parent", static=False, parameters=[], result=VOID,
                evidence={}, constructor=True, receiverIdentity="18:30", receiverTypeIndex=30, methodInfoUnused=True)
    setup = "01017f 41e400280200 4102 1005 2102"
    write = "2002 4107 360214"
    publish = "2000 2002 360208"
    base_call = "2000 4100 1006"

    def recover(prefix, suffix=""):
        return lower(bytes.fromhex(setup + prefix + base_call + suffix + "0b"), {8: array}, [], VOID,
                     object_abi=True, calls={("direct", 6, 0): base},
                     allocators={("direct", 5, 0): dict(kind="array", sourceHelper={})},
                     resolve_usage=lambda _: dict(kind="type-info", type=dict(name="int[]")),
                     array_element=lambda _: dict(identity="int", storage="int", type="int"),
                     static_fields=lambda _: None, owner_index=OWNER, receiver_compatible=lambda *_: True,
                     base_constructor_of=30, field_initializers_allowed=True)

    recovered = recover(write + publish)
    source = owner_source("public readonly int[] Values; // 0x8", recovered["fieldInitializers"],
                          recovered["constructorBody"])
    run_managed(tmp_path, source + """
        public class Parent {
            public Parent() {
                var values = ((Child)this).Values;
                if (values.Length != 2 || values[0] != 0 || values[1] != 7)
                    throw new System.Exception();
            }
        }
        class Probe { static void Main() { new Child(); } }
    """)
    with pytest.raises(ValueError, match="complete ordered literal"):
        recover(publish + write)
    with pytest.raises(ValueError, match="body uses a field initializer temporary"):
        recover(write + publish, write)


def test_factory_preserves_nested_collection_calls_and_frame_evaluation(tmp_path):
    destination = field("Values", "System.Collections.Generic.List<int[]>", "reference", 4, 8)
    lines = [
        "var greaObject1 = new System.Collections.Generic.List<int[]>();",
        "var greaArray2 = new int[2];",
        "greaFrameWord8 = Counter.@Next();",
        "greaArray2[1] = unchecked((int)greaFrameWord8);",
        "var greaAlias3 = greaObject1;",
        "greaAlias3.@Add(greaArray2);",
        "this.@Values = greaAlias3;",
    ]
    layout = {8: destination}
    initializers, moved = field_factories(lines, layout, OWNER, {"greaFrameWord8": "uint"})
    assert moved == {"greaObject1", "greaArray2", "greaFrameWord8", "greaAlias3"}
    run_managed(tmp_path, owner_source("public System.Collections.Generic.List<int[]> Values; // 0x8", initializers) + """
        public static class Counter {
            public static uint Count;
            public static uint Next() { return ++Count; }
        }
        public class Parent {
            public Parent() {
                var values = ((Child)this).Values;
                if (Counter.Count != 1 || values.Count != 1 || values[0][0] != 0 || values[0][1] != 1)
                    throw new System.Exception();
            }
        }
        class Probe { static void Main() { new Child(); } }
    """)
    with pytest.raises(ValueError, match="private typed cell"):
        field_factories(lines, layout, OWNER, {})
    with pytest.raises(ValueError, match="external"):
        field_factories(lines[:2] + ["greaFrameWord8 = @argument;"] + lines[3:], layout, OWNER,
                        {"greaFrameWord8": "uint"})
    with pytest.raises(ValueError, match="newly constructed receiver"):
        field_factories(["var greaObject1 = Counter.@Shared;", *lines[1:]], layout, OWNER,
                        {"greaFrameWord8": "uint"})
    with pytest.raises(ValueError, match="independent effect"):
        field_factories([*lines[:-1], "Counter.@Tick();", lines[-1]], layout, OWNER, {"greaFrameWord8": "uint"})


def test_field_factories_respect_effect_order_and_disjoint_owner_storage():
    fields = {
        8: field("First", "int", "int", 1, 8),
        12: field("Second", "int[]", "reference", 2, 12),
        16: field("Third", "int", "int", 3, 16),
    }
    evaluation = ["var greaSize = Counter.@Size;", "var greaArray2 = new int[greaSize];", "this.@Second = greaArray2;"]
    result, _ = field_factories(["this.@First = 3;", *evaluation, "this.@Third = 4;"], fields, OWNER, {})
    assert result[1]["valueInitialization"] == [*evaluation[:-1], "return greaArray2;"]
    with pytest.raises(ValueError, match="crosses an observable evaluation"):
        field_factories([*evaluation, "this.@First = 3;", "this.@Third = 4;"], fields, OWNER, {})
    with pytest.raises(ValueError, match="overlaps native storage"):
        field_factories(["this.@First = 3;", *evaluation], {**fields, 12: dict(fields[12], offset=10)}, OWNER, {})
    with pytest.raises(ValueError, match="direct owner field"):
        field_factories(["this.@First = 3;", *evaluation], fields, OWNER + 1, {})
    with pytest.raises(ValueError, match="shares or drops a nonliteral"):
        field_factories(["var greaValue = Counter.@Read();", "this.@First = greaValue;",
                         "this.@Third = greaValue;"], fields, OWNER, {})


def test_reorder_only_proved_enum_bits_and_string_literals():
    kind = dict(field("Kind", "Mode", "enum", 1, 8), enumUnderlying="int")
    label = field("Label", "string", "reference", 2, 12)
    fields = {8: kind, 12: label}
    lines = [
        'this.@Label = "mapped literal";',
        "var greaBits = 4294967298UL;",
        "this.@Kind = unchecked((Mode)(unchecked((int)(greaBits))));",
    ]
    result, _ = field_factories(lines, fields, OWNER, {})
    assert [item["name"] for item in result] == ["Kind", "Label"]
    assert result[0]["valueInitialization"] == [lines[1], "return unchecked((Mode)(unchecked((int)(greaBits))));"]
    with pytest.raises(ValueError, match="crosses an observable evaluation"):
        field_factories([lines[0].replace('"mapped literal"', "Counter.@Label"), *lines[1:]], fields, OWNER, {})


def test_factory_retains_packed_typed_slots_and_struct_array_writes():
    fields = {8: field("Values", "Pair[]", "reference", 1, 8)}
    lines = [
        "var greaArray1 = new Pair[1];",
        "greaSlot8 = Counter.@Next();",
        "ulong greaPacked9 = unchecked((uint)greaSlot8);",
        "greaArray1[0].@X = unchecked((int)greaPacked9);",
        "this.@Values = greaArray1;",
    ]
    result, moved = field_factories(lines, fields, OWNER, {"greaSlot8": "int"})
    assert result[0]["valueInitialization"] == [lines[0], "int " + lines[1], *lines[2:4], "return greaArray1;"]
    assert moved == {"greaArray1", "greaPacked9", "greaSlot8"}
    with pytest.raises(ValueError, match="external"):
        field_factories([lines[0], lines[2], lines[1], *lines[3:]], fields, OWNER, {"greaSlot8": "int"})
