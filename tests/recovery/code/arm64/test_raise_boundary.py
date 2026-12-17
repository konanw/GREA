"""The projected caller owns the paired store. Only VM dispatch stays open."""

import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_boundary import BoundaryCases, instrument
from grea.recovery.code.arm64.layout import Field, Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.open_closure import Boundary, shared_source
from grea.recovery.code.arm64.player_calls import ScalarCallBindings
from grea.recovery.code.arm64.raise_boundary import raise_dispatch

from .test_global_memory import Fixture, SLOT
from .test_shared_calls import arm64_words


def fixture():
    layout = Fixture(3)
    layout.names[0], layout.assembly[0] = ("System", "Exception"), "mscorlib"
    layout.types[0]["parentTypeIndex"] = -1
    layout.field_map = lambda owner: {56: Field(0, owner, "trace", "object", 56),
                                      64: Field(1, owner, "traceText", "string", 64)}
    elf = layout.elf
    struct.pack_into("<I", elf.data, 0x3320, 80)
    elf.segments.insert(0, (0x1000, 0x2000, 0x1000, 5))
    elf.starts.insert(0, 0x1000)
    elf.extents, elf.exception_tables = {}, {}
    elf.function_exports = {"il2cpp_raise_exception": (0x1200,)}
    arm64_words(elf, 0x1000, 0x94000040)  # BL 0x1100
    arm64_words(elf, 0x1100, 0xf81f0ffe, 0xa903fc1f, 0x9400007e)  # STP XZR,XZR,[X0,#56]; BL 0x1300
    arm64_words(elf, 0x1200, 0xf81f0ffe, 0xaa1f03e1, 0x9400003e)  # MOV X1,XZR; BL 0x1300
    arm64_words(elf, 0x1300, 0xd4200000)
    bindings = ScalarCallBindings(layout, open_closure=True)
    lower = Lowerer(layout, 0, layout.methods[0], [(0x1000, "bl", "#0x1100")], {}, (), bindings)
    regs = {"g0": Value(0, "v", 64, nonnull=True, allocation=0xff0),
            "g1": lower.global_memory.slot_value(SLOT)}
    return lower, regs


def test_raise_preserves_object_resets_and_rebinds_the_hidden_caller():
    lower, regs = fixture()
    lines = []
    assert lower.direct_call(0x1000, 0x1100, regs, lines, None)
    assert lines == ["v.@trace = null;", "v.@traceText = null;",
                     "throw global::GreaRecovered.Arm64.OpenCalls.RaiseException_T0_M0(v);"]
    boundary, = lower.open_specs
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    cases = SimpleNamespace(layout=lower.layout, type_name=lambda _: "Example_T0", namespace="Example")
    verifier = BoundaryCases(cases)
    row = dict(methodIndex=0, assembly="Example", rva=0x1000, byteLength=4, fields=[0, 1])
    call, = lower.call_bindings
    assert verifier.add_site(row, call) == boundary.key
    assert verifier.sites["4096"] == dict(mode="raise", target=0x1300, contextRegister="x1",
                                          metadataSlot=SLOT, byType={"Example_T0": boundary.key})
    outcome = verifier.outcome(verifier.targets[boundary.key], {}, {}, None)
    assert outcome["exception"] == "Example_T0"
    source, _ = shared_source(lower.layout, lower.open_specs)
    assert b"BeginBoundary" in instrument({"test": source}, verifier.targets)["test"]
    with pytest.raises(ValueError, match="Unverified exception"):
        verifier.add_site(row, call | {"dispatchTarget": 0x1200})


@pytest.mark.parametrize("address, word", [
    (0x1104, 0xa9047c1f),  # wrong source/offset
    (0x1108, 0x9400007d),  # different dispatch target
    (0x1204, 0xaa0003e1),  # unexpected API wrapper
])
def test_unproven_raise_thunk_is_not_a_boundary(address, word):
    lower, _ = fixture()
    struct.pack_into("<I", lower.layout.elf.data, address, word)
    assert raise_dispatch(lower.bindings.runtime, 0x1100) is None


def test_raise_rejects_unknown_origin_wrong_context_and_missing_storage():
    lower, regs = fixture()
    for key, value in [("g0", Value(0, "v", 64, nonnull=True)),
                       ("g1", Value("method-handle", "", 64, address=1, literal_slot=SLOT))]:
        with pytest.raises(Gap, match="unproven exception"):
            lower.direct_call(0x1000, 0x1100, regs | {key: value}, [], None)
    lower.layout.field_map = lambda owner: {}
    with pytest.raises(Gap, match="trace storage"):
        lower.direct_call(0x1000, 0x1100, regs, [], None)


@pytest.mark.parametrize("length, pad, action", [(4, 0, 0), (2, 0, 0), (4, 0, 1), (4, 4, 3)])
def test_throw_with_lsda_needs_explicit_unprotected_instruction(length, pad, action):
    from .test_scalar_eh import table

    lower, regs = fixture()
    lower.code.append((0x1004, "ret", ""))
    elf = lower.layout.elf
    elf.exception_tables[0x1000] = 0x2100
    data = table([0, length, pad, action])
    elf.data[0x2100:0x2100 + len(data)] = data
    if (length, pad, action) == (4, 0, 0):
        assert lower.direct_call(0x1000, 0x1100, regs, [], None)
        assert "unprotected-exception-site" in lower.features
    else:
        with pytest.raises(Gap, match="unproven exception"):
            lower.direct_call(0x1000, 0x1100, regs, [], None)


def test_factory_return_requires_a_unique_registered_allocation_on_every_path():
    from grea.recovery.code.arm64.raise_boundary import factory_result

    from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE
    from .test_methods import definition
    from .test_runtime_allocations import AllocationFixture

    layout = AllocationFixture(1)
    layout.elf.exception_tables = {}
    entry = 0x1000
    layout.method_address = lambda _: entry
    method = definition(result=0, inputs=())
    ops = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", *EPILOGUE]
    bindings = ScalarCallBindings(layout, open_closure=True)
    bindings.runtime = SimpleNamespace(role={0x1100: "objectNew"}.get,
                                       instructions=lambda addr, limit: [op.partition(" ")[::2] for op in ops])
    lower = Lowerer(layout, 0, definition(2), [(0x2000, "bl", "#0x1000")], {entry: method}, (), bindings)
    regs = {}
    lower.direct_call(0x2000, entry, regs, [], None)
    value = regs["g0"]
    allocated, proof = factory_result(lower, value)
    assert allocated.nonnull and allocated.text == value.text
    assert proof == dict(factoryPc=0x2000, factoryMethod=1, factoryAllocations=[0x1030])
    layout.elf.exception_tables[entry] = 1
    assert factory_result(lower, value) is None
    layout.elf.exception_tables.clear()
    method["inputs"] = ("int",)
    ops[:] = [*PROLOGUE[:1], "cbz w0, #0x1040", *PROLOGUE[1:6], "bl #0x1080", *PROLOGUE[7:],
              *LOAD_SLOT, "bl #0x1100", *EPILOGUE, "mov x0, xzr", *EPILOGUE]
    ops[4] = "tbnz w8, #0, #0x1028"
    assert factory_result(lower, value) is None


def test_terminal_helper_requires_the_whole_extent_and_cannot_return(monkeypatch):
    from grea.recovery.code.arm64.image import RuntimeFunctions
    from grea.recovery.code.arm64.terminal_throw import throw_proof
    from .test_global_memory import GOT
    from .test_methods import definition

    original, _ = fixture()
    layout, elf = original.layout, original.layout.elf
    layout.signature_registration = SimpleNamespace(parent=lambda owner: "object")
    layout.method_address = lambda method: 0x1400
    method = layout.methods[0]
    method["returnTypeIndex"] = "void"
    targets = {0x1400: method}
    elf.relocations[GOT + 8] = SLOT + 8
    struct.pack_into("<Q", elf.data, SLOT + 8, 0x20000001)
    monkeypatch.setattr(RuntimeFunctions, "role", lambda _, address: "objectNew" if address == 0x1500 else None)

    def bl(pc, target):
        return 0x94000000 | (((target - pc) // 4) & 0x3ffffff)

    # Resolve the class, allocate, resolve this helper's MethodInfo and throw.
    arm64_words(elf, 0x1400, 0xd0000000, 0xf9400400, bl(0x1408, 0x1080), bl(0x140c, 0x1500),
                0xaa0003f3, 0xd0000000, 0xf9400000, bl(0x141c, 0x1080), 0xaa0003e1, 0xaa1303e0,
                bl(0x1428, 0x1100))
    arm64_words(elf, 0x1000, bl(0x1000, 0x1400))
    bindings = ScalarCallBindings(layout, open_closure=True)
    assert throw_proof(layout, targets, bindings, 0x1400) == dict(throwType=0, throwPc=0x1428, dispatchTarget=0x1300)
    caller = Lowerer(layout, 0, definition(1), [(0x1000, "bl", "#0x1400")], targets, (), bindings)
    assert caller.lower() == ["throw global::GreaRecovered.Arm64.OpenCalls.ThrowMethodDef_0();"]
    boundary, = caller.open_specs
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    cases = SimpleNamespace(layout=layout, type_name=lambda _: "Example_T0", namespace="Example",
                            unused_arguments=SimpleNamespace(targets=targets))
    verifier = BoundaryCases(cases)
    row = dict(methodIndex=1, rva=0x1000, byteLength=4)
    call, = caller.call_bindings
    assert verifier.add_site(row, call) == boundary.key
    site = verifier.targets[boundary.key]
    assert verifier.outcome(site, {}, {}, None)["exception"] == "Example_T0"
    with pytest.raises(ValueError, match="cannot return"):
        verifier.outcome(site, {"return": None}, {}, None)
    with pytest.raises(ValueError, match="Unverified terminal"):
        verifier.add_site(row, call | {"throwPc": 0x141c})
    elf.exception_tables[0x1400] = 1
    assert throw_proof(layout, targets, bindings, 0x1400) is None
    elf.exception_tables.clear()
    for word in (0xd65f03c0, 0x34000040, 0xd61f0100):
        struct.pack_into("<I", elf.data, 0x1410, word)
        bindings.runtime.instructions.cache_clear()
        assert throw_proof(layout, targets, bindings, 0x1400) is None

    # A reference input and a non-void declared result do not imply that
    # the helper returns. Both arms of the wrapper reach the same final BL.
    struct.pack_into("<I", elf.data, 0x1410, 0xaa0003f3)
    method.update(returnTypeIndex="bool", inputs=(0,))
    wrapper = definition(2, result="void", inputs=(0,))
    targets[0x1600] = wrapper
    layout.method_address = lambda m: 0x1600 if m is wrapper else 0x1400
    arm64_words(elf, 0x1600, 0xb4000040, 0xd503201f, bl(0x1608, 0x1400))
    bindings.runtime.instructions.cache_clear()
    proof = throw_proof(layout, targets, bindings, 0x1600)
    assert proof == dict(throwType=0, throwPc=0x1428, dispatchTarget=0x1300, throwVia=[0x1400])
    caller = Lowerer(layout, 0, definition(1, inputs=(0,)), [(0x1000, "bl", "#0x1400")], targets, (), bindings)
    assert caller.lower() == ["throw global::GreaRecovered.Arm64.OpenCalls.ThrowMethodDef_0(@p0);"]
    verifier = BoundaryCases(cases)
    key = verifier.add_site(row, caller.call_bindings[0])
    assert verifier.targets[key]["args"][0]["registers"] == ["x0"]
    with pytest.raises(ValueError, match="Unverified terminal"):
        verifier.add_site(row, caller.call_bindings[0] | {"throwVia": [0x1400]})
    # A normal return arm, backedge, external tail and recursive chain all fail.
    for word in (0xd65f03c0, 0x17ffffff, 0x14000040, bl(0x1604, 0x1600)):
        struct.pack_into("<I", elf.data, 0x1604, word)
        bindings.runtime.instructions.cache_clear()
        assert throw_proof(layout, targets, bindings, 0x1600) is None
    arm64_words(elf, 0x1600, bl(0x1600, 0x1600))
    bindings.runtime.instructions.cache_clear()
    assert throw_proof(layout, targets, bindings, 0x1600) is None
    # An earlier call back to the original caller must not be hidden by
    # a later, independently proven raise.
    arm64_words(elf, 0x1600, bl(0x1600, 0x1000), bl(0x1604, 0x1400))
    bindings.runtime.instructions.cache_clear()
    assert throw_proof(layout, targets, bindings, 0x1600, (0x1000,)) is None
