"""Exercise v29 global identities, path proofs and scalar code generation."""

from hashlib import sha256
import json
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
