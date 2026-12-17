"""Closed extents, exact static reads and path-local initialization evidence."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.layout import ClosedReference, Field, Gap
from grea.recovery.code.arm64.static_records import static_extent

from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE, SLOT, Fixture, lift, packed_store, record_fixture
from .test_methods import definition
from .test_runtime_allocations import initializer_fixture, lift as runtime_lift


def test_allocation_proves_initialization_on_its_normal_successor_only():
    layout, ctor = initializer_fixture()
    start = [*PROLOGUE, *LOAD_SLOT, "mov x19, x0"]
    end = ["ldr x8, [x19, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    lower, body = runtime_lift(layout, [*start, "bl #0x1100", *end], definition(inputs=()))
    assert lower.call_bindings[0]["initializer"] == ctor["index"]
    assert body[0] == "Example_T0.GreaClassInit.Run();"
    assert lower.global_memory.static_fields == {(SLOT, 0, 0)}
    start.insert(1, "mov w20, w0")
    start[4] = "tbnz w8, #0, #0x1028"
    with pytest.raises(Gap, match="class initialization"):
        runtime_lift(layout, [*start, "cbz w20, #0x1040", "bl #0x1100", *end], definition())


def test_closed_value_extent_requires_a_proven_inflated_layout():
    kind = ClosedReference(2, ("int",))
    layout = record_fixture()
    assert static_extent(layout, kind) is None
    layout.value_record = lambda k: SimpleNamespace(size=12) if k == kind else None
    assert static_extent(layout, kind) == 12


def test_native_integer_wrapper_is_an_exact_single_word():
    layout = record_fixture("nint")
    layout.instance_fields = lambda k: (Field(2, 2, "handle", "nint", 0),)
    lower, body = packed_store(layout, ["ldr x9, [x8]", "str x9, [x8]"])
    assert "static-native-integer-member" in lower.features
    assert body[1] == "Example_T0.@__GreaStatic_0.@handle = v1;"
    for op in ("ldr w9, [x8]", "ldr d0, [x8]"):
        with pytest.raises(Gap, match="width or bank"):
            packed_store(layout, [op])


def test_wide_read_requires_a_whole_readonly_interval():
    layout = record_fixture()
    layout.types[0]["methodCount"] = 0
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr x0, [x8]", *EPILOGUE]
    with pytest.raises(Gap, match="width or bank"):
        lift(layout, code, "ulong")
    layout = record_fixture()
    layout.types[0]["methodCount"] = 0
    original = layout.descriptor
    layout.descriptor = lambda i: (2, 0x110030) if i == 1 else original(i)
    lower, _ = lift(layout, code, "ulong")
    assert "static-readonly-packed-load" in lower.features
    with pytest.raises(Gap, match="width or bank"):
        lift(layout, [*code[:-3], "ldr x0, [x8, #4]", *EPILOGUE], "ulong")


@pytest.mark.parametrize("wrong", [None, "offset", "destination", "unpublished"])
def test_metadata_guard_can_restore_the_same_static_base_after_publication(wrong):
    layout = Fixture(1)
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x8, [x19]", "ldr x8, [x8, #0xb8]",
            "adrp x20, #0x5000", "ldrb w9, [x20, #0x21]", "cbnz w9, #0x1058",
            "mov x0, x19", "bl #0x1080", "ldr x8, [x19]", "mov w9, #1", "strb w9, [x20, #0x21]",
            "ldr x8, [x8, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    if wrong == "offset":
        code[-4] = "ldr x8, [x8, #0xb0]"
    if wrong == "destination":
        code[-4] = "ldr x7, [x8, #0xb8]"
    if wrong == "unpublished":
        code[3] = "b #0x1024"
    if wrong:
        with pytest.raises(Gap):
            lift(layout, code, "int")
    else:
        lower, body = lift(layout, code, "int")
        assert "metadata-guard-static-reload" in lower.features
        assert body[0] == "var v1 = Example_T0.@__GreaStatic_0;"


def test_metadata_guard_preserves_only_an_exact_saved_argument():
    code = [*PROLOGUE[:3], "cbnz w8, #0x102c", "mov w20, w0", *PROLOGUE[4:7],
            "mov w0, w20", *PROLOGUE[7:], *EPILOGUE]
    assert lift(Fixture(), code, "int", inputs=("int",))[1] == ["return @p0;"]
    code[8] = "mov w0, w9"
    with pytest.raises(Gap, match="unbound register"):
        lift(Fixture(), code, "int", inputs=("int",))


@pytest.mark.parametrize("change", [None, "partial", "wrong type", "mutable access", "extra bits"])
def test_masked_pair_requires_exact_stack_words_in_the_owner(change):
    from grea.recovery.code.arm64.lowering import Lowerer, Value
    from grea.recovery.code.arm64.static_records import access_static_record, static_record

    layout = record_fixture(size=16, second=8, following=16)
    layout.instance_fields = lambda k: (Field(2, 2, "handle", "nint", 0), Field(3, 2, "count", "uint", 8))
    lower = Lowerer(layout, 0, layout.methods[0], [], {}, ())
    field = Field(0, 0, "pair", 2, 0, static=True)
    record = static_record(layout, field)
    low = Value("object" if change == "wrong type" else "nint", "a", 64)
    high = Value("ulong", "b", 64, defined_low=16 if change == "partial" else 32,
                 aggregate_mask=1 << 42 if change == "extra bits" else 0)
    regs = {"v0": Value("vector-stack", "", 128, parts=(low, high))}
    lines = []

    def store():
        access_static_record(lower, field, record, "T.pair", 0, "str", "q0", regs, lines,
                             change != "mutable access")

    if change:
        with pytest.raises(Gap):
            store()
        assert not lines
    else:
        store()
        assert lines[0] == "T.pair.@handle = a;"
        assert lines[1].startswith("T.pair.@count = ") and "b" in lines[1]
        assert "static-masked-stack-copy" in lower.features


@pytest.mark.parametrize("change", [None, "wrong slot", "unbound", "missing path", "unknown call"])
def test_diagnostic_resume_requires_both_the_guard_fact_and_its_binding(change):
    from capstone import CS_ARCH_ARM64, Cs
    from grea.recovery.code.arm64.blocker_scan import BlockerScan
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.runtime_class_init import ready_key

    layout = Fixture(1)
    layout.globals.runtime.effects = SimpleNamespace(preserves_slots=lambda *args: change != "unknown call")
    layout.elf.extents = {}
    decoder = Cs(CS_ARCH_ARM64, 0)
    decoder.detail = True
    decoded = list(decoder.disasm(bytes.fromhex("00040094 c0035fd6"), 0x1000))
    code = [(i.address, i.mnemonic, i.op_str) for i in decoded]
    scan = BlockerScan(layout, 0, definition(), code, {}, (), decoded=decoded)
    site = dict(runtime="classInit", typeIndex=0, metadataSlot=SLOT + 8 if change == "wrong slot" else SLOT)
    if change != "unbound":
        site["initializer"] = 2
    scan.call_bindings.append(site)
    frame = Frame()
    frame.initialized = frozenset({SLOT} if change == "missing path" else {SLOT, ready_key(0)})
    scan.resume(0, {}, None, 0, frame)
    assert (ready_key(0) in frame.initialized) == (change is None)
