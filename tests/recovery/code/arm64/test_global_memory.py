"""Exercise v29 global identities, path proofs and scalar code generation."""

from hashlib import sha256
import json
import os
import shutil
import subprocess
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.global_memory import GlobalIndex
from grea.recovery.code.arm64.image import Image
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer

from .test_methods import Layout, definition


SLOT = 0x5010
GOT = 0x3000
FLAG = 0x5020
HELPER = 0x1080

PROLOGUE = [
    "stp x19, x30, [sp, #-0x10]!", "adrp x19, #0x5000", "ldrb w8, [x19, #0x20]",
    "tbnz w8, #0, #0x1024", "adrp x0, #0x3000", "ldr x0, [x0]",
    "bl #0x1080", "mov w8, #1", "strb w8, [x19, #0x20]",
]
LOAD_SLOT = ["adrp x8, #0x3000", "ldr x8, [x8]", "ldr x0, [x8]"]
EPILOGUE = ["ldp x19, x30, [sp], #0x10", "ret"]


class Fixture(Layout):
    def __init__(self, tag=5, index=0):
        self.bits = [0, 0, 1, 1]
        self.names = {0: ("Example", "Counter"), 1: ("System", "Type"),
                      2: ("System", "RuntimeTypeHandle"), 3: ("System", "RuntimeMethodHandle")}
        self.assembly = {0: "Example", 1: "mscorlib", 2: "mscorlib", 3: "mscorlib"}
        self.types = [dict(genericContainerIndex=-1, flags=0, methodStart=0, methodCount=0,
                           fieldStart=0, fieldCount=1)] + [dict(genericContainerIndex=-1)]*3
        self.fields = [dict(index=0, name="count", typeIndex=1, token="0x04000001")]
        self.methods = [definition(0, "Target", inputs=())]
        self.type_count, self.type_ptrs = 3, 0x3060
        self.code_reg, self.meta_reg = 0x3100, 0x3200
        self.offset_ptrs, self.size_ptrs = 0x3300, 0x3310
        self.raw = struct.pack("<II", 5, 0) + "é\0λ".encode() + struct.pack("<ii", 0, 0)
        self.tables = [(0, 0)]*23
        self.tables[0], self.tables[1], self.tables[22] = (0, 8), (8, 5), (13, 8)
        elf = Image.__new__(Image)
        elf.data = bytearray(0x6000)
        elf.segments = [(0x2000, 0x3000, 0x2000, 4), (0x3000, 0x4000, 0x3000, 6),
                        (0x5000, 0x6000, 0x5000, 6)]
        elf.starts = [segment[0] for segment in elf.segments]
        elf.writable = [(0x3000, 0x4000, 0x4000), (0x5000, 0x6000, 0x6000)]
        elf.relro = [(0x3000, 0x4000)]
        elf.relocations = {GOT: SLOT, GOT+8: SLOT, GOT+16: 0x2020, GOT+24: None}
        elf.scalar_sections = [(0x2000, 0x3000, False), (0x3400, 0x4000, True)]
        elf.unread_relocations = False
        struct.pack_into("<Q", elf.data, SLOT, tag << 29 | index << 1 | 1)
        struct.pack_into("<Q", elf.data, self.type_ptrs, 0x3040)
        struct.pack_into("<QQ", elf.data, self.offset_ptrs, 0x3050, 0)
        struct.pack_into("<Q", elf.data, self.size_ptrs, 0x3320)
        struct.pack_into("<I", elf.data, 0x3328, 4)
        struct.pack_into("<Q", elf.data, 0x2020, 0x0123456789ABCD80)
        self.elf = elf
        self.globals = GlobalIndex(self)
        self.globals.runtime = SimpleNamespace(entry=lambda addr: frozenset({1, 2, 3, 5}) if addr == HELPER else ())

    def descriptor(self, index):
        return [(0, 0x00120000), (0, 0x00080010), (0, 0x00080000)][index]

    def kind(self, index):
        return {0: 0, 1: "int", 2: "int", "SystemType": 1, "TypeHandle": 2}.get(index, index)

    signature_kind = kind

    def method_address(self, method):
        return 0x1200

    def is_ref(self, kind):
        return kind == 1 or super().is_ref(kind)


def lift(layout, ops, result, *, inputs=(), targets=None):
    code = [(0x1000+4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lowerer = Lowerer(layout, 0, definition(result=result, inputs=inputs), code, targets or {}, ())
    return lowerer, lowerer.lower()


def test_v29_index_keeps_aliases_entities_and_registration_identity(tmp_path):
    layout = Fixture()
    assert layout.globals.relocated_slot(GOT) == (SLOT, 5, 0)
    struct.pack_into("<QQ", layout.elf.data, layout.meta_reg + 0x70, 1, 0x3410)
    struct.pack_into("<Q", layout.elf.data, 0x3410, SLOT)
    receipt = layout.globals.write_receipt(tmp_path)
    ledger = (tmp_path / receipt["ledger"]).read_bytes()
    assert receipt["sha256"] == sha256(ledger).hexdigest()
    assert receipt["counts"] == {"stringLiteral": 1}
    assert receipt["usageTable"] == {"count": 1, "rva": 0x3410, "unresolved": 0}
    assert json.loads(ledger) == {
        "rva": SLOT, "kind": "stringLiteral", "index": 0, "relocationRvas": [GOT, GOT+8],
        "registrationEntry": True, "observedByLowering": False,
        "entity": {"stringLiteralIndex": 0, "value": "é\0λ"},
    }


@pytest.mark.parametrize("change", ["writable_alias", "overlap", "index", "relro_slot", "packed"])
def test_v29_index_refuses_unproven_slot_provenance(change):
    layout = Fixture()
    elf = layout.elf
    if change == "writable_alias":
        elf.relro = []
    elif change == "overlap":
        elf.relocations[SLOT+4] = None
    elif change == "index":
        struct.pack_into("<Q", elf.data, SLOT, 5 << 29 | 3)
    elif change == "relro_slot":
        elf.relro.append((0x5000, 0x6000))
    else:
        elf.unread_relocations = True
    with pytest.raises(Gap):
        layout.globals.relocated_slot(GOT)


@pytest.mark.parametrize("direct", [False, True])
def test_runtime_guard_checks_the_slot_on_both_paths(direct):
    layout = Fixture()
    code = [*PROLOGUE, *LOAD_SLOT, *EPILOGUE]
    if direct:
        code[4:6] = ["adrp x0, #0x5000", "add x0, x0, #0x10"]
        code[9:12] = ["adrp x8, #0x5000", "ldr x0, [x8, #0x10]", "nop"]
    lowerer, body = lift(layout, code, "string")
    assert body == [r'return "\u00e9\u0000\u03bb";']
    assert lowerer.features == {"metadata-init-guard", "metadata-string"}
    assert layout.globals.observed_slots == {(SLOT, 5, 0)}


@pytest.mark.parametrize("change", ["wrong_helper", "wrong_flag", "wrong_slot", "wrong_value", "extra_store", "bypass"])
def test_runtime_guard_never_elides_other_effects(change):
    layout = Fixture()
    code = [*PROLOGUE, *LOAD_SLOT, *EPILOGUE]
    if change == "wrong_helper":
        code[6] = "bl #0x1100"
    elif change == "wrong_flag":
        code[8] = "strb w8, [x19, #0x21]"
    elif change == "wrong_slot":
        struct.pack_into("<Q", layout.elf.data, SLOT+8, 5 << 29 | 1)
        layout.elf.relocations[GOT+8] = SLOT+8
        code[10] = "ldr x8, [x8, #8]"
    elif change == "wrong_value":
        code[7] = "mov w8, #2"
    elif change == "extra_store":
        code[5] = "str w0, [x19, #0x18]"
    else:
        code[3] = "b #0x1024"
    with pytest.raises(Gap):
        lift(layout, code, "string")


def test_static_scalar_fields_keep_the_address_and_native_width():
    layout = Fixture(1)
    getter = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    lowerer, body = lift(layout, getter, "int")
    assert body == ["var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    assert next(iter(lowerer.fields)).static
    layout.fields[0]["name"] = "__GreaStatic$0"
    assert layout.globals.scalar_static_field(0, 0).name == "__GreaStatic_0_"
    layout.fields[0]["name"] = "count"
    setter = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "str wzr, [x8]", *EPILOGUE]
    assert lift(layout, setter, "void")[1] == ["Example_T0.@__GreaStatic_0 = (int)(0u);", "return;"]
    with pytest.raises(Gap, match="width"):
        lift(layout, [*getter[:-3], "ldr x0, [x8]", *EPILOGUE], "int")
    layout.types[0]["methodCount"] = 1
    layout.methods[0]["name"] = ".cctor"
    with pytest.raises(Gap, match="class initialization"):
        lift(layout, getter, "int")


def test_pointer_loads_fold_only_relocation_free_read_only_scalars():
    layout = Fixture()
    ops = ["adrp x8, #0x3000", "ldr x8, [x8, #0x10]", "ldrsb x0, [x8]", "ret"]
    assert lift(layout, ops, "long")[1] == ["return (long)(18446744073709551488UL);"]
    layout.elf.relocations[0x2020] = None
    with pytest.raises(Gap, match="immutable"):
        lift(layout, ops, "long")
    layout.elf.relocations[GOT+16] = FLAG
    with pytest.raises(Gap, match="global memory"):
        lift(layout, ops, "long")


def test_type_and_method_handles_bind_to_managed_identities():
    layout = Fixture(2, 2)
    prefix = [*PROLOGUE, *LOAD_SLOT]
    lowerer, body = lift(layout, [*prefix, *EPILOGUE], "TypeHandle")
    assert lowerer.managed_result == "global::System.RuntimeTypeHandle"
    assert body == ["return typeof(int).TypeHandle;"]
    callee = definition(9, "GetTypeFromHandle", result=1, inputs=("TypeHandle",)) | {
        "declaringType": 1, "flags": 0x16, "parameterCount": 1, "returnTypeIndex": "SystemType",
    }
    _, body = lift(layout, [*prefix, "mov x1, xzr", "bl #0x1100", *EPILOGUE],
                   "SystemType", targets={0x1100: callee})
    assert body == ["return typeof(int);"]
    with pytest.raises(Gap):
        lift(layout, [*prefix, "mov x1, #1", "bl #0x1100", *EPILOGUE], "SystemType", targets={0x1100: callee})

    layout = Fixture(3)
    lowerer, body = lift(layout, [*prefix, *EPILOGUE], 3)
    assert lowerer.managed_result == "global::System.RuntimeMethodHandle"
    assert body == ['return typeof(Example_T0).GetMethod("Target_M0").MethodHandle;']
    assert lowerer.dependencies == {0}


def test_field_and_class_index_entries_are_resolved_without_using_runtime_addresses():
    layout = Fixture()
    index = layout.globals
    assert index.entity(4, 0)["fieldIndex"] == 0
    assert index.entity(7, 0)["fieldIndex"] == 0
    assert index.entity(1, 0)["staticStorage"] == {
        "classPointerOffset": 0xB8, "size": 4,
        "fields": [{"offset": 0, "fieldIndex": 0, "name": "count", "typeIndex": 1}],
    }


def test_player_uses_the_same_index_for_direct_metadata_and_readonly_pointers():
    from grea.recovery.code.arm64.player_calls import Operand, number
    from grea.recovery.code.arm64.player_flow_memory import FlowMemory

    layout = Fixture()
    flow = FlowMemory()
    flow.layout = layout
    flow.guards = {SLOT}
    flow.registration = SimpleNamespace(slot=layout.globals.relocated_slot, delegate_invoke=lambda _: None)
    address = flow.loaded(Operand("page", data=GOT), 16, "x8", 8)
    assert address == Operand("page", data=0x2020)
    assert flow.loaded(address, 0, "w0", 4) == number(0x89ABCD80, 32)
    assert flow.loaded(Operand("page", data=SLOT), 0, "x0", 8) == Operand("string", r'"\u00e9\u0000\u03bb"')


def test_methodspec_records_registered_body_and_both_generic_instances():
    layout = Fixture()
    data = layout.elf.data
    struct.pack_into("<QQ", data, layout.code_reg+0x10, 1, 0x3440)
    struct.pack_into("<Q", data, 0x3440, 0x1200)
    struct.pack_into("<QQ", data, layout.meta_reg+0x10, 1, 0x3460)
    struct.pack_into("<Q", data, 0x3460, 0x3470)
    struct.pack_into("<QQ", data, 0x3470, 1, 0x3480)
    struct.pack_into("<Q", data, 0x3480, 0x3040)
    struct.pack_into("<QQ", data, layout.meta_reg+0x20, 1, 0x34a0)
    struct.pack_into("<iiii", data, 0x34a0, 0, 0, 0, 0)
    struct.pack_into("<QQ", data, layout.meta_reg+0x40, 1, 0x34b0)
    struct.pack_into("<iii", data, 0x34b0, 0, 0, 0)
    layout.methods[0]["token"] = "0x06000001"
    row = layout.globals.entity(6, 0)
    assert row["registeredGenericBodyRva"] == 0x1200
    assert row["methodSpecRva"] == 0x34b0 and row["methodIndex"] == 0
    assert row["classInstance"] == row["methodInstance"] == {
        "index": 0, "rva": 0x3470, "typeIndices": [0],
    }


def test_differential_cached_strings_use_only_pinned_literal_slots(tmp_path):
    from grea.recovery.code.arm64.behavior_cases import Cases

    ledger = tmp_path / "methods.jsonl"
    ledger.write_text("")
    cases = Cases(Fixture(), ledger, "Example")
    assert cases.cached_strings({"guardFlags": [FLAG], "stringSlots": [SLOT]}) == {
        "flags": [FLAG], "strings": {str(SLOT): "é\0λ".encode("utf-16-le").hex()},
    }
    with pytest.raises(ValueError, match="zero-initialized writable storage"):
        cases.cached_strings({"guardFlags": [GOT], "stringSlots": [SLOT]})
    with pytest.raises(ValueError, match="tagged string slot"):
        Cases(Fixture(2), ledger, "Example").cached_strings({"guardFlags": [FLAG], "stringSlots": [SLOT]})


@pytest.mark.parametrize("restore", [["mov x9, x20"], ["adrp x9, #0x3000", "ldr x9, [x9, #8]"]])
def test_metadata_guard_rejoins_only_identical_saved_or_reloaded_slots(restore):
    layout = Fixture()
    cold = ["mov x20, x9", "mov x0, x9", "bl #0x1080", *restore, *PROLOGUE[-2:]]
    ops = ["stp x20, x30, [sp, #-0x10]!", "adrp x19, #0x5000", "adrp x9, #0x3000",
           "ldr x9, [x9]", "ldrb w8, [x19, #0x20]", f"tbnz w8, #0, #{0x1018+4*len(cold):#x}",
           *cold, "ldr x0, [x9]", "ldp x20, x30, [sp], #0x10", "ret"]
    assert lift(layout, ops, "string")[1] == [r'return "\u00e9\u0000\u03bb";']
    if len(restore) == 1:
        ops[9] = "mov x9, x0"  # killed by the helper
    else:
        struct.pack_into("<Q", layout.elf.data, SLOT + 8, 5 << 29 | 1)
        layout.elf.relocations[GOT + 8] = SLOT + 8  # same literal, different slot
    with pytest.raises(Gap, match="unbound register"):
        lift(layout, ops, "string")


def test_initonly_static_load_needs_the_matching_ready_class_and_cannot_store(monkeypatch):
    from grea.recovery.code.arm64 import runtime_class_init
    from .test_runtime_allocations import AllocationFixture, lift as lift_runtime

    layout = AllocationFixture(1)
    ctor = definition(0, ".cctor", result="void", inputs=()) | {"flags": 0x1811, "parameterCount": 0}
    layout.methods[0] = ctor
    layout.types[0]["methodCount"] = 1
    descriptor = layout.descriptor
    layout.descriptor = lambda i: (0, 0x80036) if i == 1 else descriptor(i)
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == 0x1400)
    guard = ["mov x19, x0", "ldr w8, [x19, #0xe0]", "cbnz w8, #0x1040", "bl #0x1400"]
    code = [*PROLOGUE, *LOAD_SLOT, *guard, "ldr x8, [x19, #0xb8]"]
    lower, body = lift_runtime(layout, [*code, "ldr w0, [x8]", *EPILOGUE], definition(inputs=()))
    assert body == ["Example_T0.GreaClassInit.Run();", "var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    assert lower.global_memory.static_fields == {(SLOT, 0, 0)}
    assert lower.dependencies == {0}
    with pytest.raises(Gap, match="class initialization"):
        layout.globals.scalar_static_field(0, 0, read=True)
    with pytest.raises(Gap, match="static field storage"):
        lift_runtime(layout, [*code, "str wzr, [x8]", *EPILOGUE], definition(result="void", inputs=()))


def test_mutable_static_reference_requires_an_aligned_full_width_slot():
    from .test_runtime_allocations import readonly_reference_static

    layout = Fixture(1)
    readonly_reference_static(layout)
    descriptor = layout.descriptor
    layout.descriptor = lambda i: (0, 0x120010) if i == 3 else descriptor(i)
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]"]
    lower, body = lift(layout, [*code, "ldr x0, [x8]", "str xzr, [x8]", *EPILOGUE], 0)
    assert body == ["var v1 = Example_T0.@__GreaStatic_0;", "Example_T0.@__GreaStatic_0 = null;", "return v1;"]
    assert lower.global_memory.static_fields == {(SLOT, 0, 0)}
    with pytest.raises(Gap, match="static field access width"):
        lift(layout, [*code, "str wzr, [x8]", *EPILOGUE], "void")
    struct.pack_into("<I", layout.elf.data, 0x3328, 16)
    struct.pack_into("<I", layout.elf.data, 0x3050, 4)
    layout.globals.static_layout.cache_clear()
    with pytest.raises(Gap, match="static field storage"):
        lift(layout, [*code, "ldr x0, [x8, #4]", *EPILOGUE], 0)


def packed_fixture(kind="int", second=4):
    layout = Fixture(1)
    layout.types[0].update(fieldCount=2, methodCount=1)
    layout.fields.append(dict(index=1, name="other", typeIndex=1))
    layout.methods[0] = definition(0, ".cctor", result="void", inputs=()) | {"flags": 0x1811, "parameterCount": 0}
    struct.pack_into("<i", layout.elf.data, 0x3054, second)
    struct.pack_into("<I", layout.elf.data, 0x3328, 16)
    original = layout.kind
    layout.signature_kind = layout.kind = lambda index: kind if index == 1 else original(index)
    return layout


def packed_store(layout, ops):
    from .test_runtime_allocations import lift as lift_runtime

    return lift_runtime(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", *ops, *EPILOGUE], layout.methods[0])


def test_packed_initializer_keeps_both_words_and_requires_whole_fields():
    code = ["adrp x9, #0x2000", "ldr d0, [x9, #0x20]", "str d0, [x8]"]
    lower, body = packed_store(packed_fixture(), code)
    assert lower.initializer_fields == {(SLOT, 0, 0), (SLOT, 1, 4)}
    assert body == [f"Example_T0.@__GreaStatic_0 = (int)({0x89ABCD80}u);",
                    f"Example_T0.@__GreaStatic_1 = (int)({0x01234567}u);", "return;"]
    _, body = packed_store(packed_fixture(), ["movi d0, #0x000000ffffffff", "str d0, [x8]"])
    assert body[:2] == ["Example_T0.@__GreaStatic_0 = (int)(4294967295u);", "Example_T0.@__GreaStatic_1 = (int)(0u);"]
    with pytest.raises(Gap, match="unproven static field layout"):
        packed_store(packed_fixture(second=8), code)
    with pytest.raises(Gap, match="alias"):
        packed_store(packed_fixture(second=2), code)
    with pytest.raises(Gap, match="boolean"):
        packed_store(packed_fixture("bool", 1), ["mov w9, #0x201", "strh w9, [x8]"])
    with pytest.raises(Gap, match="static field access width"):
        lift(Fixture(1), [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "str xzr, [x8]", *EPILOGUE], "void")


def test_static_enum_uses_the_registered_storage_width_for_access_and_aliases():
    from grea.recovery.code.arm64.layout import Field

    layout = packed_fixture(2)
    layout.bits[2] = 3
    layout.scalar = lambda kind: "int" if kind == 2 else kind
    layout.payload = lambda kind: Field(2, 2, "value__", "int", 0) if kind == 2 else None
    layout.type_name = lambda kind: "Color_T2" if kind == 2 else "Example_T0"
    lower, body = packed_store(layout, ["str wzr, [x8]", "str wzr, [x8, #4]"])
    assert body[1] == "Example_T0.@__GreaStatic_1 = (Color_T2)((int)(0u));"
    assert lower.initializer_fields == {(SLOT, 0, 0), (SLOT, 1, 4)}


def record_fixture(kind="int", *, size=8, second=4, following=8):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_aggregates import registered_value_record

    layout = packed_fixture(2, following)
    layout.types[2] = dict(name="Pair", genericContainerIndex=-1, flags=8, fieldStart=2, fieldCount=2)
    layout.names[2] = ("Example", "Pair")
    layout.assembly[2] = "Example"
    layout.bits[2] = 0x401
    layout.type_name = lambda k: {0: "Example_T0", 2: "Pair_T2"}.get(k, k)
    layout.fields[1]["typeIndex"] = 2  # following scalar
    layout.descriptor = lambda i: [(0, 0x120000), (2, 0x110010), (0, 0x80010)][i]
    layout.instance_fields = lambda k: (Field(2, 2, "left", kind, 0), Field(3, 2, "right", kind, second))
    layout.value_record = lambda k: registered_value_record(layout, k)
    struct.pack_into("<Q", layout.elf.data, layout.size_ptrs + 16, 0x3340)
    struct.pack_into("<I", layout.elf.data, 0x3340, size + 16)
    return layout


def test_static_record_member_and_following_scalar_keep_distinct_root_offsets():
    layout = record_fixture()
    lower, body = packed_store(layout, ["str wzr, [x8, #4]", "ldr w9, [x8, #4]", "str w9, [x8, #8]"])
    assert body[:3] == ["Example_T0.@__GreaStatic_0.@right = (int)(0u);",
                        "var v1 = Example_T0.@__GreaStatic_0.@right;", "Example_T0.@__GreaStatic_1 = v1;"]
    assert lower.initializer_fields == {(SLOT, 0, 0), (SLOT, 1, 8)}
    assert {f.index for f in lower.fields} == {0, 1, 2, 3}
    layout.types[0]["methodCount"] = 0
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]"]
    lower, body = lift(layout, [*code, "ldr w0, [x8, #4]", *EPILOGUE], "int")
    assert lower.global_memory.static_fields == {(SLOT, 0, 0)}
    assert body[0].endswith(".@right;")
    with pytest.raises(Gap, match="width or bank"):
        lift(layout, [*code, "str xzr, [x8]", *EPILOGUE], "void")


def test_static_record_rejects_padding_aliases_and_incomplete_members():
    with pytest.raises(Gap, match="padding or a partial"):
        packed_store(record_fixture(size=12, second=8, following=12), ["str xzr, [x8]"])
    with pytest.raises(Gap, match="padding or a partial"):
        packed_store(record_fixture(), ["strh wzr, [x8]"])
    with pytest.raises(Gap, match="alias"):
        packed_store(record_fixture(following=4), ["str wzr, [x8]"])
    with pytest.raises(Gap, match="alias"):
        packed_store(record_fixture(following=4), ["str wzr, [x8, #4]"])
    with pytest.raises(Gap, match="overlapping"):
        packed_store(record_fixture(second=0), ["str wzr, [x8]"])
    for kind in ("object", "nint"):
        with pytest.raises(Gap, match="static field storage"):
            packed_store(record_fixture(kind, size=16, second=8, following=16), ["str xzr, [x8]"])


def test_static_record_heap_rebinds_the_root_and_requires_every_member():
    from grea.recovery.code.arm64.behavior_allocations import HeapCases

    layout = record_fixture()
    root = dict(slot=SLOT, field=0, offset=0)
    row = dict(typeIndex=0, initializerFields=[root], fields=[0, 2, 3])
    cases = SimpleNamespace(layout=layout, rows={0: row}, field_owners={0: 0, 2: 2, 3: 2},
                            bindings={}, type_name=layout.type_name)
    heap = HeapCases(cases, [])
    heap.add(0)
    field = heap.statics["Example_T0"]["fields"]["0"]
    assert (field["offset"], field["width"]) == (0, 8)
    assert [(leaf["path"], leaf["offset"]) for leaf in field["record"]["leaves"]] == [
        (["left"], 0), (["right"], 4)]
    root["offset"] = 4
    with pytest.raises(Gap, match="differs from its registration"):
        HeapCases(cases, []).add(0)
    root["offset"] = 0
    row["fields"].pop()
    with pytest.raises(Gap, match="missing members"):
        HeapCases(cases, []).add(0)


def test_initonly_vector_load_requires_proven_class_initialization(monkeypatch):
    from grea.recovery.code.arm64 import runtime_class_init
    from .test_runtime_allocations import lift as lift_runtime

    layout = record_fixture("double", size=16, second=8, following=16)
    descriptor = layout.descriptor
    layout.descriptor = lambda i: (2, 0x110030) if i == 1 else descriptor(i)
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == 0x1400)
    guard = ["mov x19, x0", "ldr w8, [x19, #0xe0]", "cbnz w8, #0x1040", "bl #0x1400"]
    code = [*PROLOGUE, *LOAD_SLOT, *guard, "ldr x8, [x19, #0xb8]"]
    caller = definition(inputs=(), result="void")
    lower, body = lift_runtime(layout, [*code, "ldr q0, [x8]", *EPILOGUE], caller)
    assert lower.global_memory.static_fields == {(SLOT, 0, 0)}
    assert body[0] == "Example_T0.GreaClassInit.Run();"
    with pytest.raises(Gap, match="class initialization"):
        lift_runtime(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr q0, [x8]", *EPILOGUE], caller)
    with pytest.raises(Gap, match="static field storage"):
        lift_runtime(layout, [*code, "str q0, [x8]", *EPILOGUE], caller)


def test_static_vector_requires_a_single_record_and_exclusive_or_readonly_storage():
    layout = record_fixture("double", size=16, second=8, following=16)
    lower, body = packed_store(layout, ["ldr q0, [x8]", "str q0, [x8]"])
    assert lower.initializer_fields == {(SLOT, 0, 0)}
    assert "static-record-storage" in lower.features and len(body) == 5
    with pytest.raises(Gap, match="padding or a partial"):
        packed_store(record_fixture(), ["ldr q0, [x8]"])
    with pytest.raises(Gap, match="unbound aggregate vector"):
        packed_store(layout, ["str q0, [x8]"])
    layout.types[0]["methodCount"] = 0
    with pytest.raises(Gap, match="unproven vector"):
        lift(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr q0, [x8]", *EPILOGUE], "void")


@pytest.mark.parametrize("record", [False, True, "wide", "adjacent"])
@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and the .NET 8 SDK")
@pytest.mark.parametrize("branch", [0x370000C8, 0x350000C8])
def test_packed_static_float_literal_matches_native_bits(tmp_path, branch, record):
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
    from grea.recovery.code.arm64.corpus import render
    from .test_runtime_allocations import lift as lift_runtime

    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    # Hot v29 guard, load class and static storage, LDR D0 / STR D0.
    code = struct.pack("<18I", 0xA9BF7BF3, 0x90000033, 0x39408268, branch, 0xD0000000, 0xF9400000,
                       0x9400001A, 0x52800028, 0x39008268, 0xD0000008, 0xF9400108, 0xF9400100,
                       0xF9405C08, 0xB0000009, 0xFD401120, 0xFD000100, 0xA8C17BF3, 0xD65F03C0)
    if branch == 0x350000C8 and record != "wide":
        # ADD X8, X8, #4 then STUR D0, [X8, #-4] still spans the same two fields.
        code = code[:60] + struct.pack("<II", 0x91001108, 0xFC1FC100) + code[64:]
    if record == "wide":
        code = code[:56] + struct.pack("<II", 0x3DC00920, 0x3D800100) + code[64:]
        layout = record_fixture("double", size=16, second=8, following=16)
        struct.pack_into("<Q", layout.elf.data, 0x2028, 0x7FF0000000000001)
    elif record == "adjacent":
        layout = packed_fixture("float")
        layout.types[0]["methodCount"] = 0
        layout.methods[0] = definition(result="void", inputs=())
        # Reload the adjacent fields together, then store the entire word.
        pair = (0xf85fc109, 0xf81fc109) if branch == 0x350000C8 else (0xf9400109, 0xf9000109)
        code = code[:-8] + struct.pack("<II", *pair) + code[-8:]
    else:
        layout = record_fixture("float") if record else packed_fixture("float")
    layout.assembly[0] = "Example"
    layout.types[0]["name"] = "Example"
    struct.pack_into("<II", layout.elf.data, 0x2020, 0x80000000, 0x7f812345)
    ops = [(op + " " + text).rstrip() for _, _, op, text in
           Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(code, 0x1000)]
    lower, body = lift_runtime(layout, ops, layout.methods[0])
    render(layout, {0: [("public static void Initialize()", body, "synthetic initializer")]},
           lower.fields, {0}, lower.fp_ops, tmp_path)
    left, right = (("__GreaStatic_0.left", "__GreaStatic_0.right") if record and record != "adjacent"
                   else ("__GreaStatic_0", "__GreaStatic_1"))
    bitcast = "DoubleToUInt64Bits" if record == "wide" else "SingleToUInt32Bits"
    (tmp_path / "Program.cs").write_text(
        "using System; using GreaRecovered.Arm64; Example_T0.Initialize();\n"
        f"Console.WriteLine(BitConverter.{bitcast}(Example_T0.{left}));\n"
        f"Console.WriteLine(BitConverter.{bitcast}(Example_T0.{right}));\n")
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run([dotnet, "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, check=True, timeout=90)
    result = subprocess.check_output([dotnet, "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x8000)
    cpu.mem_write(0x1000, code)
    cpu.mem_write(0x2020, bytes(layout.elf.data[0x2020:0x2030]))
    cpu.mem_write(FLAG, b"\x01")
    cpu.mem_write(GOT, struct.pack("<Q", SLOT))
    cpu.mem_write(SLOT, struct.pack("<Q", 0x6000))
    cpu.mem_write(0x60B8, struct.pack("<Q", 0x7000))
    cpu.reg_write(abi.UC_ARM64_REG_SP, 0x9000)
    cpu.reg_write(abi.UC_ARM64_REG_LR, 0x1100)
    cpu.emu_start(0x1000, 0x1100, count=32)
    assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x1100
    fmt = "<QQ" if record == "wide" else "<II"
    assert tuple(map(int, result.splitlines())) == struct.unpack(fmt, cpu.mem_read(0x7000, struct.calcsize(fmt)))


def test_rebased_static_address_retains_slot_identity_and_permissions():
    from grea.recovery.code.arm64.layout import ByReference

    layout = Fixture(1)
    struct.pack_into("<I", layout.elf.data, 0x3050, 4)
    struct.pack_into("<I", layout.elf.data, 0x3328, 8)
    prefix = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "add x0, x8, #4"]
    lower, body = lift(layout, [*prefix, "ldr w0, [x0]", *EPILOGUE], "int")
    assert body[0] == "var v1 = Example_T0.@__GreaStatic_0;"
    assert lower.global_memory.static_fields == {(SLOT, 0, 4)}
    target = definition(7, "Update", result="void", inputs=(ByReference("int", "ref"),))
    code = [*prefix, "bl #0x1200", *EPILOGUE]
    lower, body = lift(layout, code, "void", targets={0x1200: target})
    assert "Update_M7(ref Example_T0.@__GreaStatic_0)" in body[0]
    assert lower.global_memory.static_fields == {(SLOT, 0, 4)}
    with pytest.raises(Gap, match="static field layout"):
        lift(layout, [*prefix, "ldr w0, [x0, #4]", *EPILOGUE], "int")
    with pytest.raises(Gap, match="static field layout"):
        lift(layout, [*prefix[:-1], "add x0, x8, #2", *EPILOGUE], "void")
    layout.types[0]["methodCount"] = 1
    layout.methods[0]["name"] = ".cctor"
    with pytest.raises(Gap, match="class initialization"):
        lift(layout, code, "void", targets={0x1200: target})


def test_type_helper_accepts_missing_x1_only_with_an_independent_dead_input_proof():
    from grea.recovery.code.arm64.image import RuntimeFunctions
    from grea.recovery.code.arm64.unused_arguments import UnusedArguments
    from .test_shared_calls import arm64_words

    layout = Fixture(2, 2)
    layout.elf.exception_tables = {}
    layout.elf.extents = {}
    callee = definition(0, "GetTypeFromHandle", result="SystemType", inputs=("TypeHandle",)) | {
        "declaringType": 1, "flags": 0x16, "parameterCount": 1, "implementationFlags": 0,
    }
    layout.methods[0] = callee
    targets = {0x1200: callee}
    layout.parameters = lambda method, resolve=None: [(2 if resolve is None else "ulong", "handle")]
    for first, valid in ((0xaa1f03e1, True), (0xaa0103e0, False)):
        arm64_words(layout.elf, 0x1200, first, 0xd65f03c0)
        unused = UnusedArguments(layout, targets, RuntimeFunctions(layout.elf))
        lower = Lowerer(layout, 0, definition(result="SystemType"), [], targets, (),
                        receivers=SimpleNamespace(unused=unused))
        regs = {"g0": lower.global_memory.slot_value(SLOT)}
        if valid:
            assert lower.global_memory.call(0x1200, regs, pc=0x1000)
            assert lower.call_bindings[0]["unusedMethodInfo"] and regs["g0"].text == "typeof(int)"
        else:
            with pytest.raises(Gap, match="hidden context"):
                lower.global_memory.call(0x1200, regs, pc=0x1000)


def test_nested_guard_can_reload_a_previously_published_value():
    layout = Fixture()
    ops = [*PROLOGUE, "adrp x20, #0x3000", "ldr x20, [x20]", "ldr x0, [x20]",
           "ldrb w8, [x19, #0x21]", "cbnz w8, #0x104c", "mov x0, x20", "bl #0x1080",
           "ldr x0, [x20]", "mov w8, #1", "strb w8, [x19, #0x21]", *EPILOGUE]
    lower, body = lift(layout, ops, "string")
    assert lower.metadata_guards == {FLAG: {SLOT}, FLAG + 1: {SLOT}}
    assert body == [r'return "\u00e9\u0000\u03bb";']
    ops[11] = "mov x0, xzr"
    with pytest.raises(Gap, match="unbound register"):
        lift(layout, ops, "string")
    ops[16] = "ldr x0, [x20, #8]"
    with pytest.raises(Gap, match="immutable relative relocation"):
        lift(layout, ops, "string")


@pytest.mark.parametrize("change", ["readonly", "write", "indirect", "link", "relocation", "exception", "writable"])
def test_scan_retains_only_preexisting_metadata_across_proven_leaf(change):
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
    from grea.recovery.code.arm64.blocker_scan import BlockerScan
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
    from grea.recovery.code.arm64.lowering import integer

    layout = Fixture()
    elf = layout.elf
    elf.extents = {0x2000: (0x2000, 8)}
    elf.segments[0] = (0x2000, 0x3000, 0x2000, 7 if change == "writable" else 5)
    elf.exception_tables = {0x2000: 1} if change == "exception" else {}
    if change == "relocation":
        elf.relocations[0x1ffc] = 0
    # LDR W0,[X0] vs STR W0,[X0], BLR X0 or MOV X30,X0.
    first = {"write": 0xB9000000, "indirect": 0xD63F0000, "link": 0xAA0003FE}.get(change, 0xB9400000)
    struct.pack_into("<II", elf.data, 0x2000, first, 0xD65F03C0)
    layout.globals.runtime = RuntimeMetadata(layout.globals)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    decoded = list(decoder.disasm(bytes.fromhex("00040094 c0035fd6"), 0x1000))
    code = [(i.address, i.mnemonic, i.op_str) for i in decoded]
    scan = BlockerScan(layout, 0, definition(), code, {}, (), decoded=decoded)
    frame = Frame()
    frame.initialized = frozenset({SLOT, ("class-initialized", 1)})
    regs = {"g0": integer(1, 64)}
    assert scan.resume(0, regs, None, 0, frame) == (1, None)
    assert frame.initialized == ({SLOT} if change == "readonly" else set())
    assert not regs and "unresolved-call-effects" in scan.limits


@pytest.mark.parametrize("reg", ["s0", "q0"])
def test_guard_can_spill_a_float_around_only_the_resolver(reg):
    ops = ["stp x19, x30, [sp, #-0x20]!", *PROLOGUE[1:3], "cbnz w8, #0x102c", *PROLOGUE[4:6],
           f"str {reg}, [sp, #0x10]", PROLOGUE[6], f"ldr {reg}, [sp, #0x10]", *PROLOGUE[7:],
           "ldp x19, x30, [sp], #0x20", "ret"]
    assert lift(Fixture(), ops, "float", inputs=("float",))[1] == ["return @p0;"]
    ops[6], ops[8] = f"str {reg}, [sp]", f"ldr {reg}, [sp]"
    with pytest.raises(Gap, match="overlaps live storage"):
        lift(Fixture(), ops, "float", inputs=("float",))
    ops[6] = f"str {reg}, [sp, #0x10]"
    with pytest.raises(Gap, match="unsupported native effects"):
        lift(Fixture(), ops, "float", inputs=("float",))


def test_guard_zero_reload_and_direct_jump_require_exact_join():
    ops = [*PROLOGUE[:3], "fmov s0, wzr", "cbnz w8, #0x1034", *PROLOGUE[4:7],
           "fmov s0, wzr", *PROLOGUE[7:], "b #0x1034", "brk #1", *EPILOGUE]
    assert "Int32BitsToSingle" in lift(Fixture(), ops, "float")[1][-1]
    ops[11] = "b #0x1030"
    with pytest.raises(Gap):
        lift(Fixture(), ops, "float")


def test_initonly_read_without_declared_initializer_still_observes_storage():
    layout = Fixture(1)
    descriptor = layout.descriptor
    layout.descriptor = lambda i: (0, 0x80036) if i == 1 else descriptor(i)
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]"]
    assert lift(layout, [*code, "ldr w0, [x8]", *EPILOGUE], "int")[1] == [
        "var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    with pytest.raises(Gap, match="static field storage"):
        lift(layout, [*code, "str wzr, [x8]", *EPILOGUE], "void")
    layout.descriptor = lambda i: (0, 0x80136) if i == 1 else descriptor(i)
    layout.globals.static_layout.cache_clear()
    with pytest.raises(Gap, match="static field storage"):
        lift(layout, [*code, "ldr w0, [x8]", *EPILOGUE], "int")


@pytest.mark.parametrize("load,result,cast", [("ldr w0", "uint", "uint"), ("ldrsw x0", "long", "int")])
def test_static_integer_prefix_needs_one_aligned_integer_and_preserves_extension(load, result, cast):
    layout = Fixture(1)
    original = layout.kind
    layout.kind = lambda i: "long" if i == 1 else original(i)
    struct.pack_into("<I", layout.elf.data, 0x3328, 16)
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]"]
    lower, body = lift(layout, [*code, f"{load}, [x8]", *EPILOGUE], result)
    assert "static-integer-prefix" in lower.features
    assert f"({cast})(Example_T0.@__GreaStatic_0)" in body[0]
    for access in ("str wzr, [x8]", "ldr s0, [x8]"):
        with pytest.raises(Gap, match="width or bank"):
            lift(layout, [*code, access, *EPILOGUE], "void")
    struct.pack_into("<i", layout.elf.data, 0x3050, 4)
    layout.globals.static_layout.cache_clear()
    with pytest.raises(Gap, match="width or bank"):
        lift(layout, [*code, f"{load}, [x8, #4]", *EPILOGUE], result)


def test_conditional_string_resolver_binds_both_inputs_without_publishing_either():
    layout = Fixture()
    layout.elf.relocations[GOT + 8] = SLOT + 8
    struct.pack_into("<Q", layout.elf.data, SLOT + 8, 5 << 29 | 3)
    layout.raw = struct.pack("<4I", 3, 0, 3, 3) + b"onetwo"
    layout.tables[0], layout.tables[1] = (0, 16), (16, 6)
    select = [PROLOGUE[0], "adrp x9, #0x3000", "ldr x10, [x9]", "ldr x11, [x9, #8]",
              "cmp w0, #0", "csel x0, x10, x11, lt"]
    call = "bl #0x1080"
    lower, body = lift(layout, [*select, call, *EPILOGUE], "string", inputs=("int",))
    assert ' ? "one" : "two"' in body[0] and body[-1] == "return v1;"
    assert not lower.metadata_guards
    assert lower.call_bindings == [dict(pc=0x1018, target=HELPER, runtime="resolveMetadata", metadataSlot=slot)
                                   for slot in (SLOT, SLOT + 8)]
    for op in ("bl #0x1090", "ldr x0, [x0]", "nop"):
        with pytest.raises(Gap, match="unproven conditional"):
            lift(layout, [*select, op, *EPILOGUE], "string", inputs=("int",))
    with pytest.raises(Gap, match="outside immutable"):
        lift(layout, [*select, call, *LOAD_SLOT, *EPILOGUE], "string", inputs=("int",))
    layout.elf.relocations[GOT + 8] = SLOT + 16
    struct.pack_into("<Q", layout.elf.data, SLOT + 16, 1 << 29 | 1)
    with pytest.raises(Gap, match="unproven conditional"):
        lift(layout, [*select, call, *EPILOGUE], "string", inputs=("int",))


def test_nested_guard_refreshes_another_already_published_hot_slot_only():
    layout = Fixture()
    layout.elf.relocations[GOT + 8] = SLOT + 8
    struct.pack_into("<Q", layout.elf.data, SLOT + 8, 5 << 29 | 1)
    ops = [*PROLOGUE, "adrp x20, #0x3000", "ldr x20, [x20]", "ldr x0, [x20]",
           "ldrb w8, [x19, #0x21]", "cbnz w8, #0x1050", "adrp x0, #0x3000", "ldr x0, [x0, #8]",
           "bl #0x1080", "ldr x0, [x20]", "mov w8, #1", "strb w8, [x19, #0x21]", *EPILOGUE]
    lower, body = lift(layout, ops, "string")
    assert lower.metadata_guards == {FLAG: {SLOT}, FLAG + 1: {SLOT + 8}}
    assert body == [r'return "\u00e9\u0000\u03bb";']
    ops[11] = "mov x0, xzr"
    with pytest.raises(Gap, match="immutable relative relocation"):
        lift(layout, ops, "string")


def test_guard_can_rebuild_the_same_flag_address_after_the_resolver():
    ops = [*PROLOGUE[:3], "cbnz w8, #0x1028", *PROLOGUE[4:8], "adrp x9, #0x5000",
           "strb w8, [x9, #0x20]", *LOAD_SLOT, *EPILOGUE]
    assert lift(Fixture(), ops, "string")[0].metadata_guards == {FLAG: {SLOT}}
    ops[8] = "adrp x9, #0x6000"
    with pytest.raises(Gap, match="distinct bytes"):
        lift(Fixture(), ops, "string")


@pytest.mark.parametrize("before,after", [
    ("stp s0, s1, [sp, #0x10]", "ldp s0, s1, [sp, #0x10]"),
    ("mov v8.16b, v0.16b", "mov v0.16b, v8.16b"),
])
def test_cold_guard_restores_floating_inputs_across_the_resolver(before, after):
    ops = ["stp x19, x30, [sp, #-0x20]!", *PROLOGUE[1:3], "cbnz w8, #0x102c", *PROLOGUE[4:6],
           before, PROLOGUE[6], after, *PROLOGUE[7:], "ldp x19, x30, [sp], #0x20", "ret"]
    assert lift(Fixture(), ops, "float", inputs=("float", "float"))[1] == ["return @p0;"]
    ops[8] = after.replace("#0x10", "#8").replace("v8.", "v16.")
    with pytest.raises(Gap):
        lift(Fixture(), ops, "float", inputs=("float", "float"))


def test_cold_guard_requires_an_existing_private_spill_for_reload():
    ops = ["stp x19, x30, [sp, #-0x20]!", *PROLOGUE[1:3], "str q0, [sp, #0x10]",
           "cbnz w8, #0x102c", *PROLOGUE[4:7], "ldr q0, [sp, #0x10]", *PROLOGUE[7:],
           "ldp x19, x30, [sp], #0x20", "ret"]
    assert lift(Fixture(), ops, "float", inputs=("float",))[1] == ["return @p0;"]
    ops[3] = "nop"
    with pytest.raises(Gap, match="uninitialized"):
        lift(Fixture(), ops, "float", inputs=("float",))


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_guard_paired_spill_matches_hot_and_cold_native_paths(tmp_path):
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    # STP S0,S1 and LDP S0,S1 surround the BL. Return the second lane.
    code = struct.pack("<14I", 0xA9BE7BF3, 0x90000033, 0x39408268, 0x35000108, 0xD0000000,
                       0xF9400000, 0x2D0207E0, 0x94000019, 0x2D4207E0, 0x52800028, 0x39008268,
                       0x1E204020, 0xA8C27BF3, 0xD65F03C0)
    ops = [(op + " " + text).rstrip() for _, _, op, text in
           Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(code, 0x1000)]
    _, body = lift(Fixture(), ops, "float", inputs=("float", "float"))
    (tmp_path / "Program.cs").write_text(
        "using System; static float Run(float p0, float p1) { " + " ".join(body) + " }\n"
        "foreach (var x in args) Console.WriteLine(BitConverter.SingleToUInt32Bits("
        "Run(1, BitConverter.UInt32BitsToSingle(uint.Parse(x)))));")
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run([dotnet, "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, check=True, timeout=90)
    inputs = [0x80000000, 0x7FC12345, 0x40100000]
    results = subprocess.check_output([dotnet, "bin/Debug/net8.0/Check.dll", *map(str, inputs)],
                                      cwd=tmp_path, env=env, text=True, timeout=30)
    for hot in (0, 1):
        for bits, result in zip(inputs, map(int, results.splitlines()), strict=True):
            cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
            cpu.mem_map(0x1000, 0x8000)
            cpu.mem_write(0x1000, code)
            cpu.mem_write(GOT, struct.pack("<Q", SLOT))
            cpu.mem_write(SLOT, struct.pack("<Q", 0x6000 if hot else 5 << 29 | 1))
            cpu.mem_write(FLAG, bytes([hot]))
            cpu.reg_write(abi.UC_ARM64_REG_SP, 0x9000)
            cpu.reg_write(abi.UC_ARM64_REG_LR, 0x1100)
            cpu.reg_write(abi.UC_ARM64_REG_S0, 0x3F800000)
            cpu.reg_write(abi.UC_ARM64_REG_S1, bits)
            calls = []

            def resolve(machine, pc, size, context):
                calls.append(machine.reg_read(abi.UC_ARM64_REG_X0))
                machine.mem_write(SLOT, struct.pack("<Q", 0x6000))
                machine.reg_write(abi.UC_ARM64_REG_Q0, 0)
                machine.reg_write(abi.UC_ARM64_REG_Q1, 0)
                machine.reg_write(abi.UC_ARM64_REG_PC, machine.reg_read(abi.UC_ARM64_REG_LR))

            cpu.hook_add(unicorn.UC_HOOK_CODE, resolve, begin=HELPER, end=HELPER)
            cpu.emu_start(0x1000, 0x1100, count=32)
            assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x1100
            assert calls == ([] if hot else [SLOT])
            assert cpu.mem_read(FLAG, 1) == b"\x01"
            assert cpu.reg_read(abi.UC_ARM64_REG_S0) == result == bits
