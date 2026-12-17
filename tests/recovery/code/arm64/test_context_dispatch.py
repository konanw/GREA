"""Synthetic class RGCTX and paired interface slot proofs."""

from dataclasses import replace
import os
import struct
import subprocess
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import interface_dispatch
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.indirect_dispatch import invoke
from grea.recovery.code.arm64.layout import ByReference, ClosedReference, Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.open_closure import Boundary
from grea.recovery.code.arm64.player_calls import ScalarCallBindings

from .test_methods import definition
from .test_scalar_calls import shared_fixture


def context_fixture():
    layout = shared_fixture()
    layout.types = [dict(flags=0, genericContainerIndex=0, token="0x02000001"), dict(genericContainerIndex=-1)]
    layout.bits = [0, 0]
    layout.methods = [definition(i, static=False, inputs=(2,), result=2) | dict(implementationFlags=0)
                      for i in range(2)]
    layout.raw = struct.pack("<4i4I", 0, 1, 0, 0, 0, 0, 0, 0)
    layout.tables = layout.tables | {12: (16, 16), 14: (0, 16)}
    layout.string = lambda i: "T"
    layout.module, layout.module_addresses = {0: "M"}, {"M": 0x700}
    layout.descriptor = lambda i: (0, (0x0e, 0x1c, 0x13)[i] << 16)
    layout.kind = lambda i: ("string", "object")[i]
    layout.is_ref = lambda k: k in ("object", "string") or isinstance(k, ClosedReference)
    layout.type_name = lambda k: "Box<string>" if isinstance(k, ClosedReference) else k
    data = layout.elf.data
    # MethodSpec 0 on Box<string>, body 1 on Box<object>, slot template 2 on Box<T>.
    struct.pack_into("<4Q", data, 0x210, 3, 0x450, 1, 0x400)
    struct.pack_into("<Q", data, 0x240, 3)
    struct.pack_into("<4i", data, 0x400, 1, 0, -1, -1)
    struct.pack_into("<Q", data, 0x460, 0x520)
    struct.pack_into("<9i", data, 0x470, 0, 0, -1, 1, 1, -1, 1, 2, -1)
    struct.pack_into("<QQ", data, 0x520, 1, 0x550)
    struct.pack_into("<Q", data, 0x550, 0x660)
    struct.pack_into("<4Q", data, 0x740, 1, 0x780, 1, 0x790)
    struct.pack_into("<3I", data, 0x780, 0x02000001, 0, 1)
    struct.pack_into("<QQI", data, 0x790, 3, 0x7a0, 2)
    return layout


def context_call(change=None):
    layout = context_fixture()
    if change == "template":
        struct.pack_into("<I", layout.elf.data, 0x7a0, 1)
    if change == "body":
        struct.pack_into("<i", layout.elf.data, 0x400, 0)
    bindings = ScalarCallBindings(layout, open_closure=change != "closed")
    lower = Lowerer(layout, 1, definition(inputs=(), result="string"), [(0x1000, "blr", "x8")], {}, (), bindings)
    lower.global_memory.method_spec_guards[0x3000] = {0x3010}
    kind = ClosedReference(0, ("string",))
    if change in ("derived", "unrelated"):
        layout.types[1].update(flags=0, parentTypeIndex=0)
        layout.is_ref = lambda k: k in (1, "string", "object") or isinstance(k, ClosedReference)
        layout.signature_registration = SimpleNamespace(parent=lambda tid: ClosedReference(
            0, ("string" if change == "derived" else "object",)))
        kind = 1
    regs = dict(g0=Value(kind, "box", 64, nonnull=change != "null"),
                g1=Value("string", "item", 64),
                g9=Value("method-spec", "", 64, method_spec=(0, 0x3000),
                         literal_slot=None if change == "early" else 0x3000))
    frame, lines = Frame(), []
    for text in ("x8, [x9, #0x20]", "x8, [x8, #0xc0]", "x2, [x8]", "x8, [x2, #8]"):
        lower.memory("ldr", text, regs, lines, frame=frame)
    if change == "wrong-slot":
        regs["g2"] = replace(regs["g2"], kind=replace(regs["g2"].kind, index=1))
    assert invoke(lower, 0, "x8", regs, lines, frame)
    return lower, lines


def test_class_slot_substitutes_the_owner_and_keeps_the_registered_code_identity():
    lower, lines = context_call()
    boundary = Boundary(1, 1, rgctx=(0, 0))
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    assert lower.call_bindings[0]["rgctxTemplate"] == 2
    assert lower.open_specs[boundary] == ("string", ((ClosedReference(0, ("string",)), "arg0"), ("string", "arg1")))
    assert lines == ["var v1 = global::GreaRecovered.Arm64.OpenCalls.MethodSpec_1_C0_S0(box, item);"]


@pytest.mark.parametrize("assembly, scalar", [("mscorlib", "int"), ("Other", "int"), ("mscorlib", "uint")])
def test_class_slot_binds_only_the_matching_registered_enum_placeholder(assembly, scalar):
    layout = context_fixture()
    layout.types.append(dict(genericContainerIndex=-1))
    layout.bits = [0, 3, 3]
    layout.names = [("", "Box"), ("Example", "State"), ("System", "Int32Enum")]
    layout.assembly = ["Fixture", "Fixture", assembly]
    layout.kind = lambda index: (1, 2)[index]
    layout.descriptor = lambda index: ((1, 2, 0)[index], (0x11, 0x11, 0x13)[index] << 16)
    layout.scalar = lambda kind: scalar if kind == 1 else "int"
    resolve = ScalarCallBindings(layout, open_closure=True).shared.context_method
    if assembly != "mscorlib" or scalar != "int":
        with pytest.raises(Gap, match="unique registered implementation"):
            resolve(0, 0)
    else:
        template, spec, address, signature = resolve(0, 0)
        assert (template, spec, address) == (2, 1, 0x1100)
        assert signature.receiver == ClosedReference(0, (1,))
        assert signature.parameters == (1,) and signature.result == 1


@pytest.mark.parametrize("change, reason", [
    ("early", "initialization"), ("template", "substitution"), ("body", "implementation"),
    ("unrelated", "ancestry"), ("null", "non-null"), ("wrong-slot", "MethodInfo"), ("closed", "open entry"),
])
def test_class_slot_rejects_incomplete_evidence(change, reason):
    with pytest.raises(Gap, match=reason):
        context_call(change)


@pytest.mark.parametrize("transfer, guarded, keep", [
    (0x94000040, True, True),    # bl 0x1100, registered shared managed entry
    (0x94000040, False, False),  # the guard only ran on a sibling path
    (0x94000041, True, False),   # unknown target
    (0xd63f0100, True, False),   # unresolved blr x8
])
def test_continued_scan_requires_prior_path_guard_for_context_reload(transfer, guarded, keep):
    from capstone import CS_ARCH_ARM64, Cs

    from grea.recovery.code.arm64.blocker_scan import BlockerScan

    layout = context_fixture()
    decoder = Cs(CS_ARCH_ARM64, 0)
    decoder.detail = True
    decoded = list(decoder.disasm(struct.pack("<I", transfer), 0x1000))
    code = [(inst.address, inst.mnemonic, inst.op_str) for inst in decoded]
    bindings = ScalarCallBindings(layout, open_closure=True)
    scan = BlockerScan(layout, 1, definition(inputs=(), result="string"), code, {}, (), bindings, decoded=decoded)
    scan.metadata_guards = {0x3010: {0x3000, 0x3008}}
    scan.global_memory.method_spec_guards[0x3000] = {0x3010}
    frame = Frame()
    if guarded:
        frame.initialized = frozenset({0x3000, ("class-initialized", 1)})
    regs = dict(g0=Value("string", "stale", 64), g19=Value("literal-address", "", 64, address=0x2000))
    scan.resume(0, regs, None, 0, frame)
    assert "g0" not in regs and "unresolved-call-effects" in scan.limits
    assert frame.initialized == ({0x3000} if keep else set())
    scan.memory("ldr", "x9, [x19]", regs, [], frame=frame)
    scan.memory("ldr", "x9, [x9]", regs, [], frame=frame)
    if keep:
        scan.memory("ldr", "x8, [x9, #0x20]", regs, [], frame=frame)
        assert regs["g8"].kind.source == 0
    else:
        with pytest.raises(Gap, match="initialization"):
            scan.memory("ldr", "x8, [x9, #0x20]", regs, [], frame=frame)


def interface_call(monkeypatch, change=None, *, tail=False, scheduled=False, closed=None, inherited=False,
                   slot_register=10, loop=False, concrete=False):
    layout = context_fixture() if closed else shared_fixture()
    layout.types = [dict(flags=0xa0, genericContainerIndex=0 if closed else -1, fieldCount=0, parentTypeIndex=-1,
                         methodStart=0, methodCount=1, byvalTypeIndex=0)]
    layout.methods = [definition(0, static=False, inputs=()) | dict(flags=0x5c6, slot=1)]
    if closed:
        layout.signature_kind = lambda index: ClosedReference(0, ("string",)) if index == 0 else index
        layout.signature_registration = ScalarCallBindings(layout).registration
        layout.kind = lambda index: "int" if index == 1 else index
        layout.methods[0]["returnTypeIndex"] = 1
    if inherited or concrete:
        layout.types.append(dict(layout.types[0], byvalTypeIndex=1, methodCount=0, interfacesCount=1))
        if concrete:
            layout.types[1]["flags"] = 0
        layout.bits = [0, 0]
        layout.is_ref = lambda kind: kind in (0, 1)
        layout.type_name = lambda kind: {0: "Parent", 1: "Child"}.get(kind, kind)
        layout.signature_registration = SimpleNamespace(interfaces=lambda owner: (0,) if owner == 1 else ())
    struct.pack_into("<Q", layout.elf.data, 0x3000, 0x20000001)
    instructions = [
        "ldrh w9, [x8, #0x12a]", f"ldr x1, [x{slot_register}]", "cbz x9, #0x102c", "ldr x10, [x8, #0xb0]",
        "add x10, x10, #8", "ldur x11, [x10, #-8]", "cmp x11, x1", "b.eq #0x103c",
        "subs x9, x9, #1", "add x10, x10, #0x10", "b.ne #0x1014", "mov w2, #1", "mov x0, x20",
        "bl #0x1100", "b #0x104c", "ldr w9, [x10]", "add w9, w9, #1", "add x8, x8, w9, sxtw #4",
        "add x0, x8, #0x138", "ldp x8, x1, [x0]", "mov x0, x20", "blr x8",
    ]
    if tail:
        instructions[19:] = ["ldp x2, x1, [x0]", "mov x0, x20", "ldp x20, x30, [sp], #0x10", "br x2"]
    if change in ("earlier", "wrong-earlier"):
        # Both misses jump back to one four-instruction block, then forward to LDP.
        fallback = instructions[11:15]
        instructions[2] = "cbz x9, #0xff0"
        instructions[10] = "b.ne #0x1014"
        instructions[11:15] = ["b #0xff0" if change == "earlier" else "b #0xff4"] + ["ret x30"] * 3
        instructions[:0] = fallback
    elif change in ("relocated", "wrong-relocated"):
        instructions[19:19] = ["adrp x22, #0x2000", "ldr x22, [x22, #8]" if change == "relocated"
                               else "ldr x22, [x22, #0x10]"]
    elif change in ("arithmetic", "overwrite-count"):
        instructions.insert(2, "sub w22, w22, #1" if change == "arithmetic" else "sub w9, w22, #1")
    elif change == "suffix":
        # Both the fallback and fast path jump over unrelated predecessors.
        instructions[2] = "cbz w9, #0x101c"
        instructions[7] = "b.eq #0x1034"
        instructions[10] = "b.ne #0x1004"
        instructions[17:17] = ["b #0x1044", "mov w9, wzr"]
        instructions[12:12] = ["b #0x1028", "mov x0, x21"]
    elif change in ("got", "wrong-got"):
        instructions.insert(1, "ldr x10, [x10]" if change == "got" else "ldr x10, [x10, #8]")
    elif change == "separate-loads":
        instructions[19:20] = ["ldr x8, [x0]", "ldr x1, [x0, #8]"]
    elif change == "saved-argument":
        instructions.insert(21, "str w22, [sp]")
    elif change == "shared-call":
        instructions[21:21] = ["b #0x105c", "ret x30"]
    elif change in ("split", "different-empty"):
        instructions[2] = "cbz x9, #0x102c" if change == "split" else "cbz x9, #0x1028"
        instructions[10] = "b.ne #0x1010"
        instructions.insert(11, "b #0x102c")
    elif change in ("spill", "wrong-restore"):
        instructions[2] = "cbz x9, #0x1024"
        instructions[10] = "b.ne #0x100c"
        instructions[13:14] = ["str q0, [sp]", "bl #0x1100",
                               "ldr q0, [sp]" if change == "spill" else "ldr q1, [sp]"]
    elif change:
        instructions[change[0]] = change[1]
    if scheduled:
        instructions.insert(2, "ldr x22, [x22, #8]")
    # Pin the join so inserting a scheduled operation only shifts the prefix.
    start = 0x104c - 4 * (instructions.index("add x0, x8, #0x138") + 1)
    if change in ("earlier", "wrong-earlier"):
        start = 0xff0
    if loop:
        start -= 4
        instructions.insert(0, "ldr x8, [x20]")
        instructions.extend(["subs w22, w22, #1", f"b.ne #{start:#x}", "ldp x19, x30, [sp], #0x10", "ret "])
    if change == "saved-argument":
        instructions.insert(-2, "add sp, sp, #0x10")
    code = [(start + 4*i, *ins.split(" ", 1)) for i, ins in enumerate(instructions)]
    lower = Lowerer(layout, 0, definition(inputs=()), code, {}, (), ScalarCallBindings(layout, open_closure=True))
    monkeypatch.setattr(interface_dispatch, "lookup_helper", lambda runtime, target: target == 0x1100)
    frame = Frame()
    frame.initialized = {0x3000}
    receiver = Value(closed or int(inherited or concrete), "subject", 64, nonnull=True)
    regs = dict(g20=receiver, g21=replace(receiver, text="other"))
    address = 0x2000 if change in ("got", "wrong-got") else 0x3000
    regs[f"g{slot_register}"] = Value("literal-address", "", 64, address=address)
    if scheduled:
        regs["g22"] = Value("literal-address", "", 64, address=0x2000)
    if not loop:
        lower.memory("ldr", "x8, [x20]", regs, [], frame=frame)
    if tail or loop:
        frame.adjust(-32 if change == "saved-argument" else -16)
        frame.store_slot(-16, 8, None)
        frame.store_slot(-8, 8, Value("link", "", 64))
        lower.loops = {}
        if loop:
            from grea.recovery.code.arm64.player_blocks import scalar_loops

            lower.loops = scalar_loops(lower)
            regs["g22"] = Value("uint", "count", 32)
        lower.metadata_result = False
        lower.result_record = lower.result_gap = None
        lines = lower.path(0, regs, None, 0, frame)
        if scheduled:
            assert regs["g22"].method_spec == (1, 0x3008)
        return lower, lines
    if change in ("spill", "wrong-restore"):
        frame.adjust(-16)
        frame.store_slot(-16, 8, receiver)
        regs["v0"] = Value("float", "argument", 32)
    if change in ("arithmetic", "overwrite-count"):
        regs["g22"] = Value("uint", "number", 32)
    resume = interface_dispatch.lookup(lower, instructions.index("ldrh w9, [x8, #0x12a]"), regs, frame, [])
    assert resume == lower.pc[{"relocated": 0x1058, "separate-loads": 0x1054}.get(str(change), 0x1050)]
    if change == "relocated":
        assert regs["g22"].method_spec == (1, 0x3008)
    if change == "arithmetic":
        assert "number" in regs["g22"].text and "-" in regs["g22"].text
    if change == "spill":
        assert frame.slots == {(-16, 16): None}
        assert regs["v0"] == Value("float", "argument", 32)
    regs["g0"] = regs["g20"]
    lines = []
    assert invoke(lower, len(code)-1, "x8", regs, lines, frame)
    return lower, lines


def test_loop_repeats_proven_interface_search(monkeypatch):
    lower, lines = interface_call(monkeypatch, slot_register=23, loop=True)
    assert {"structured-loop", "open-interface-invocation"} <= lower.features
    assert sum("InterfaceMethodDef_0" in line for line in lines) == 1
    assert lower.call_bindings[0]["lookupPc"] == 0x1034
    with pytest.raises(Gap, match="fallback receiver"):
        interface_call(monkeypatch, (12, "mov x0, x21"), slot_register=23, loop=True)
    with pytest.raises(Gap, match="^unstable loop address identity$"):
        interface_call(monkeypatch, loop=True)  # X10 is clobbered before the next iteration.


@pytest.mark.parametrize("variant", ["earlier", "arithmetic", "relocated"])
def test_interface_scheduled_inputs_and_shared_miss(monkeypatch, variant):
    lower, _ = interface_call(monkeypatch, variant)
    assert lower.call_bindings[0]["lookupPc"] == (0xff8 if variant == "earlier" else 0x1034)
    fault = "overwrite-count" if variant == "arithmetic" else "wrong-" + variant
    with pytest.raises(Gap):
        interface_call(monkeypatch, fault)


@pytest.mark.parametrize("offset", [-32, -12, -31])
def test_interface_indirect_result_needs_private_aligned_storage(monkeypatch, offset):
    from grea.recovery.code.arm64.address_arguments import StackAddress
    from .test_aggregate_abi import RegisteredLayout

    lower, _ = interface_call(monkeypatch)
    lower.layout.methods[0]["returnTypeIndex"] = 5
    lower.layout.bits = [0] * 5 + [1]
    lower.layout.value_record = RegisteredLayout().value_record
    lower.code[19] = (0x104c, "ldp", "x9, x1, [x0]")
    lower.code[21] = (0x1054, "blr", "x9")
    frame = Frame()
    frame.adjust(-32)
    frame.initialized = {0x3000}
    subject = Value(0, "subject", 64, nonnull=True)
    regs = dict(g20=subject, g10=Value("literal-address", "", 64, address=0x3000))
    lower.memory("ldr", "x8, [x20]", regs, [], frame=frame)
    interface_dispatch.lookup(lower, 0, regs, frame, [])
    regs.update(g0=subject, g8=Value(StackAddress(offset, frame.stack_epoch), "", 64))
    if offset != -32:
        with pytest.raises(Gap, match="address result"):
            invoke(lower, 21, "x9", regs, [], frame)
    else:
        assert invoke(lower, 21, "x9", regs, [], frame)
        assert "private-stack-indirect-result" in lower.features
        assert frame.load_slot(-12, 4).text.endswith(".@F")


def test_concrete_search_needs_declared_interface_and_same_object(monkeypatch):
    lower, lines = interface_call(monkeypatch, concrete=True, tail=True)
    assert lower.declared_bases == {(1, 0)}
    assert lower.call_bindings[0]["concreteReceiver"] == 1
    assert "InterfaceMethodDef_0(((Parent)(subject)))" in lines[0]
    with pytest.raises(Gap, match="fallback receiver"):
        interface_call(monkeypatch, (12, "mov x0, x21"), concrete=True)
    with pytest.raises(Gap, match="interface receiver"):
        interface_call(monkeypatch, (20, "mov x0, x21"), concrete=True, tail=True)
    for edges in ((), (0, 0), (1,)):
        lower.layout.signature_registration.interfaces = lambda owner: edges
        with pytest.raises(Gap, match="concrete interface"):
            interface_dispatch.dispatch_contract(lower, 1, 0x3000)


def test_inherited_slot_requires_a_unique_declared_edge(monkeypatch):
    lower, lines = interface_call(monkeypatch, inherited=True)
    assert lower.declared_bases == {(1, 0)}
    assert lower.call_bindings[0]["sourceInterface"] == "Child"
    assert lower.call_bindings[0]["receiverType"] == 0
    assert "InterfaceMethodDef_0(((Parent)(subject)))" in lines[0]
    from grea.recovery.code.arm64.behavior_boundary import BoundaryCases

    fixture = BoundaryCases(SimpleNamespace(layout=lower.layout, type_name=lower.layout.type_name))
    fixture.targets = {"own": {"interface": 1}, "parent": {"interface": 0}}
    fixture.interface_sources = {("parent", "Child"): {(1, "Parent")}}
    obj = dict(owner=1)
    fixture.interface_fixture(obj, fixture.targets)
    assert obj["interfaceTargets"] == [0, 1]
    assert fixture.targets["parent"]["interfaceFixtures"] == {"1": "Child"}
    fixture.interface_sources["parent", "Child"] = {(1, "Other")}
    with pytest.raises(Gap, match="inherited"):
        fixture.interface_fixture(obj, fixture.targets)
    for edges in ((), (0, 0), (1,)):
        lower.layout.signature_registration.interfaces = lambda owner: edges
        with pytest.raises(Gap, match="interface class"):
            interface_dispatch.dispatch_contract(lower, 1, 0x3000)


def test_joined_interface_pair_keeps_abstract_slot_and_fallback(monkeypatch):
    lower, lines = interface_call(monkeypatch)
    boundary = Boundary(0, interface=0)
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    assert lower.call_bindings[0]["lookupPc"] == 0x1034
    assert lines == ["var v1 = global::GreaRecovered.Arm64.OpenCalls.InterfaceMethodDef_0(subject);"]


def test_closed_interface_keeps_exact_instantiation_and_out_ordinal(monkeypatch):
    closed = ClosedReference(0, ("string",))
    lower, lines = interface_call(monkeypatch, closed=closed)
    boundary = Boundary(0, interface=0, interface_signature=0)
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    assert lower.open_specs[boundary] == ("int", ((closed, "arg0"),))
    assert lines == ["var v1 = global::GreaRecovered.Arm64.OpenCalls.InterfaceMethodDef_0_T0(subject);"]
    with pytest.raises(Gap, match="interface class differs"):
        interface_call(monkeypatch, closed=ClosedReference(0, ("object",)))
    layout = lower.layout
    method = layout.methods[0] | dict(inputs=(2,))
    for ordinal in (0, 1):
        layout.descriptor = lambda i: (ordinal, 0x20130002 if i == 2 else 0x80000)
        if ordinal:
            with pytest.raises(Gap, match="outside its generic container"):
                interface_dispatch.closed_signature(layout, closed, method)
        else:
            params, result = interface_dispatch.closed_signature(layout, closed, method)
            assert params == ((ByReference("string", "out"), "p0"),) and result == "int"


@pytest.mark.parametrize("slot", [11, 23, 29])
def test_interface_class_load_requires_a_live_pointer(monkeypatch, slot):
    lower, _ = interface_call(monkeypatch, slot_register=slot)
    assert lower.call_bindings[0]["metadataSlot"] == 0x3000


def test_interface_count_has_overwritten_its_old_pointer(monkeypatch):
    with pytest.raises(Gap):
        interface_call(monkeypatch, slot_register=9)


@pytest.mark.parametrize("change", ["split", "shared-call", "spill", "got"])
def test_independent_interface_search_edges_reach_one_verified_pair(monkeypatch, change):
    lower, _ = interface_call(monkeypatch, change)
    site, = lower.call_bindings
    assert site["lookupPc"] == (0x1030 if change == "spill" else 0x1034)
    assert site["pc"] == (0x105c if change == "shared-call" else 0x1054)


@pytest.mark.parametrize("change", ["different-empty", "wrong-restore", "wrong-got", (1, "ldr x1, [x21]"),
                                    (5, "ldur x11, [x10, #-4]"), (12, "mov x0, x21"),
                                    (13, "bl #0x1200"), (16, "add w9, w9, #2"),
                                    (19, "ldp x8, x2, [x0]"), (20, "mov x8, x20"), (21, "ret x30")])
def test_interface_paths_cannot_disagree_or_discard_lookup(monkeypatch, change):
    with pytest.raises(Gap, match="interface"):
        interface_call(monkeypatch, change)


def test_interface_tail_requires_the_paired_entry_and_restored_frame(monkeypatch):
    lower, lines = interface_call(monkeypatch, tail=True)
    from grea.recovery.code.arm64.behavior_boundary import BoundaryCases

    assert lower.call_bindings[0]["pc"] == 0x1058
    layout = lower.layout
    layout.assembly = {0: "Fixture"}
    struct.pack_into("<I", layout.elf.data, 0x1034, 0x94000033)
    struct.pack_into("<I", layout.elf.data, 0x1058, 0xd61f0040)
    cases = SimpleNamespace(layout=layout, type_name=lambda _: "Subject", namespace="Example", scalar=lambda k: k)
    verifier = BoundaryCases(cases)
    row = dict(methodIndex=1, rva=0x1000, byteLength=92, metadataGuards={"12304": [0x3000]})
    with pytest.raises(ValueError, match="open interface"):
        verifier.add_site(row, lower.call_bindings[0])
    row["features"] = sorted(lower.features)
    assert verifier.add_site(row, lower.call_bindings[0]) == "InterfaceMethodDef_0"
    assert lines[-1] == "return v1;"


@pytest.mark.parametrize("scheduled", [False, True])
def test_interface_tail_preserves_relocation_and_restores_frame(monkeypatch, scheduled):
    lower, lines = interface_call(monkeypatch, tail=True, scheduled=scheduled)
    assert lines == ["var v1 = global::GreaRecovered.Arm64.OpenCalls.InterfaceMethodDef_0(subject);",
                     "return v1;"]
    assert lower.call_bindings[0]["pc"] == 0x1058
    assert lower.call_bindings[0]["lookupPc"] == 0x1034


@pytest.mark.parametrize("change", [
    (19, "ldp x2, x2, [x0]"), (20, "mov w2, w3"), (20, "mov x1, x20"),
    (20, "b #0x1058"), (21, "ldp x2, x30, [sp], #0x10"), (21, "ldp x20, x30, [sp]"),
    (21, "ldp x20, x21, [sp], #0x10"), (22, "br x3"),
])
def test_interface_tail_rejects_bad_pair_path_or_frame(monkeypatch, change):
    with pytest.raises(Gap, match="interface|unrestored"):
        interface_call(monkeypatch, change, tail=True)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
@pytest.mark.parametrize("variant", ["call", "tail", "spill", "separate-loads", "shared", "closed", "suffix", "inherited",
                                     "saved-slot", "concrete", "heap", "loop"])
def test_interface_paths_and_inflated_slot_match_managed_calls(monkeypatch, tmp_path, variant):
    from unicorn import arm64_const as abi

    from grea.recovery.code.arm64.unicorn_trace import NativeTrace

    tail, spill = variant == "tail", variant == "spill"
    closed = ClosedReference(0, ("string",)) if variant == "closed" else None
    change = variant if variant in ("spill", "suffix", "separate-loads") else None
    inherited = variant == "inherited"
    loop = variant == "loop"
    saved_slot = loop or variant == "saved-slot"
    lower, interface_lines = interface_call(monkeypatch, change, tail=tail, closed=closed, inherited=inherited,
                                            concrete=variant in ("concrete", "heap"), loop=loop,
                                            slot_register=23 if saved_slot else 10)
    _, context_lines = context_call()
    # The interface sequence above followed by the class RGCTX load chain.
    image = bytearray(4096)
    words = (
        0x79425509, 0xf9400141, 0xb4000129, 0xf940590a, 0x9100214a, 0xf85f814b, 0xeb01017f,
        0x54000100, 0xf1000529, 0x9100414a, 0x54ffff61, 0x52800022, 0xaa1403e0, 0x94000033,
        0x14000005, 0xb9400149, 0x11000529, 0x8b29d108, 0x9104e100, 0xa9400408, 0xaa1403e0,
        0xd63f0100, 0xf9401128, 0xf9406108, 0xf9400102, 0xf9400448, 0xd63f0100,
    )
    if variant == "separate-loads":
        words = (*words[:19], 0xf9400008, 0xf9400401, *words[20:])
        assert "split-interface-pair" in lower.features
    if variant == "suffix":
        words = (*words[:2], 0x34000129, *words[3:7], 0x54000140, *words[8:12],
                 0x14000002, 0xaa1503e0, words[12], 0x94000031, 0x14000007,
                 *words[15:17], 0x14000002, 0x2a1f03e9, *words[17:])
    if saved_slot:
        words = (words[0], 0xf94002e1, *words[2:])  # ldr x1, [x23]
    if loop:
        # ldr x8,[x20]; dispatch; subs w22,w22,#1; b.ne head; restore LR; ret
        words = (0xf9400288, *words[:13], 0x94000032, *words[14:22],
                 0x710006d6, 0x54fffd01, 0xa8c17bf3, 0xd65f03c0, *words[22:])
    if tail:
        # ldp x2,x1,[x0]; mov x0,x20; ldp x20,x30,[sp],#16; br x2
        words = (*words[:19], 0xa9400402, 0xaa1403e0, 0xa8c17bf4, 0xd61f0040, *words[22:])
        assert interface_lines.pop() == "return v1;"
    if spill:
        # The two added words move the match target and the BL displacement.
        words = (*words[:7], 0x54000140, *words[8:13], 0x3d8003e0, 0x94000032, 0x3dc003e0, *words[14:])
    struct.pack_into(f"<{len(words)}I", image, 0, *words)
    delta = 0x1000 - lower.code[0][0]
    call = lower.call_bindings[0]["pc"] + delta
    lookup = lower.call_bindings[0]["lookupPc"] + delta
    resume = call + (20 if loop else 4)
    first, second = lower.call_bindings[0]["openBoundary"], "MethodSpec_1_C0_S0"
    sites = {
        str(call): dict(mode="interface", key=first, interface=0, slot=1, lookupPc=lookup, lookupHelper=0x1100,
                        flags=[0x3010], metadataSlot=0x3000),
        str(resume + 16): dict(mode="class-rgctx", target=0x1200, key=second, metadataSlot=0x3008,
                               rgctxSlot=0, contextRegister="x2"),
    }
    args = [dict(kind="ref:Box", registers=["x0"], stack=None, direction=None),
            dict(kind="ref:Item", registers=["x1"], stack=None, direction=None)]
    targets = {first: dict(args=args[:1], contextRegister="x1", result=dict(kind="int"), observe=False),
               second: dict(args=args, contextRegister="x2", result=dict(kind="ref:Item"), observe=False)}
    if closed:
        sites[str(call)]["interface"] = "0_S0"
    if inherited:
        sites[str(call)]["alternatives"] = [dict(sites[str(call)], interface=1, key="InterfaceMethodDef_2",
                                                  metadataSlot=0x3018)]
        targets["InterfaceMethodDef_2"] = targets[first]
    if variant == "shared":
        # The second BLR shares the same entry across two distinct contexts.
        real_context = sites[str(resume + 16)]
        sites[str(resume + 16)] = dict(real_context, metadataSlot=0x3020, key="wrong", contexts=[real_context])
        # Same physical call and fallback, different w2 and MethodInfo.
        real = sites[str(call)]
        sites[str(call)] = dict(real, slot=0, key="InterfaceMethodDef_2", alternatives=[real])
        targets["InterfaceMethodDef_2"] = targets[first]
    plan = dict(segments=[(0x1000, 0x2000, 0, 5)], relocations=[], widths={"int": 4},
                boundary=dict(sites=sites, targets=targets))
    trace = NativeTrace(image, plan)
    results = []
    for route in ("hit", "fallback"):
        objects = dict(subject=dict(owner=0, interfaceLookup=route, fields={}), item=dict(fields={}))
        if inherited:
            objects["subject"].update(owner=1, interfaceTargets=[1, 0])
        if variant == "concrete":
            objects["subject"].update(owner=1, interfaceTargets=[0])
        if closed:
            objects["subject"]["interfaceIdentity"] = "0_S0"
        heap = None
        if variant == "heap":
            objects = dict(subject=dict(type="Sample", fields={}), item=dict(type="Other", fields={}))
            heap = dict(types={k: dict(size=16, fields={}) for k in ("Sample", "Other")},
                        helpers={}, slots={}, flags=[], statics={},
                        interfaceClasses={"Sample": dict(interfaceLookup=route, interfaceTargets=[0])})
        trace.start(objects, heap=heap, cached_methods=dict(flags=[], slots=[0x3008, 0x3020],
                                                           contexts={"12296": {"0": 0x1200}, "12320": {"0": 0x1200}}))
        step = dict(method=0, boundaries={key: [dict(result=value, writes=[], byref={}, exception=None)]
                                          for key, value in ((first, "2a"), (second, "item"))})
        if variant in ("shared", "inherited"):
            step["boundaries"]["InterfaceMethodDef_2"] = [dict(result="ff", writes=[], byref={}, exception=None)]
        trace.boundary.seed_interfaces([step])
        cpu = trace.cpu
        receiver, item = trace.object_addresses.values()
        cpu.reg_write(abi.UC_ARM64_REG_X8, int.from_bytes(cpu.mem_read(receiver, 8), "little"))
        cpu.reg_write(abi.UC_ARM64_REG_X23 if saved_slot else abi.UC_ARM64_REG_X10, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_X20, receiver)
        if loop:
            cpu.reg_write(abi.UC_ARM64_REG_X22, 2)
            step["boundaries"][first].insert(0, dict(result="17", writes=[], byref={}, exception=None))
        trace.boundary.start(step)
        if tail or loop:
            cpu.mem_write(trace.stack, struct.pack("<QQ", 0, resume))
        if tail or loop or spill:
            cpu.reg_write(abi.UC_ARM64_REG_SP, trace.stack)
        if spill:
            payload = (1 << 119) | 0x12345678
            cpu.reg_write(abi.UC_ARM64_REG_Q0, payload)
            cpu.emu_start(0x1000, call, count=64)
            assert cpu.reg_read(abi.UC_ARM64_REG_Q0) == payload
        cpu.emu_start(call if spill else 0x1000, resume, count=128)
        if tail or loop:
            assert cpu.reg_read(abi.UC_ARM64_REG_SP) == trace.stack + 16
        assert trace.boundary.events == [dict(callee=first, args=["subject"])] * (2 if loop else 1)
        results.append(str(cpu.reg_read(abi.UC_ARM64_REG_X0)))
        cpu.reg_write(abi.UC_ARM64_REG_X0, receiver)
        cpu.reg_write(abi.UC_ARM64_REG_X1, item)
        cpu.reg_write(abi.UC_ARM64_REG_X9, int.from_bytes(cpu.mem_read(0x3008, 8), "little"))
        cpu.emu_start(resume, resume + 20, count=16)
        assert trace.boundary.finish()[-1] == dict(callee=second, args=["subject", "item"])
        results.append(str(cpu.reg_read(abi.UC_ARM64_REG_X0) == item))
        if heap:
            cpu.mem_write(receiver, bytes(cpu.mem_read(item, 8)))
            with pytest.raises(ValueError, match="allocated class"):
                trace.boundary.interface_receiver(receiver)
    assert trace.boundary.hits[0][lookup] == (2 if loop else 1)
    repeat = []
    if loop:
        repeat = ["static int Repeat(Child subject, uint count) { unchecked {", *interface_lines, "} }"]
        interface_lines = ["var v1 = Repeat(subject, 2);"]
    source = [
        "namespace GreaRecovered.Arm64 { interface Parent {} interface Child : Parent {} class Sample : Child {}",
        "static class OpenCalls {",
        "static int calls;",
        f"public static int {first}(object obj) => " + ("++calls % 2 == 1 ? 23 : 42;" if loop else "42;"),
        "public static string MethodSpec_1_C0_S0(object obj, string s) => s; }",
        "class Check {", *repeat, "static void Main() { Child subject = new Sample(); object box = new object();",
        'string item = "payload"; for (int i=0; i<2; ++i) { {', *interface_lines,
        "System.Console.WriteLine(v1); } {", *context_lines,
        "System.Console.WriteLine(object.ReferenceEquals(v1, item)); } } } } }",
    ]
    (tmp_path / "Check.cs").write_text("\n".join(source))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    output = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    assert output.splitlines() == results


@pytest.mark.parametrize("fault", [None, "counter", "receiver", "slot", "loop", "entry", "class", "scheduled", "clobber"])
def test_branch_between_count_and_two_searches_retains_both_slots(monkeypatch, fault):
    lower, _ = interface_call(monkeypatch)
    layout = lower.layout
    layout.methods.append(dict(layout.methods[0], index=1, slot=0))
    layout.types[0]["methodCount"] = 2
    ops = [
        "ldrh w9, [x8, #0x12a]", "cbz w21, #0x1034",
        "cbz w9, #0x102c", "ldr x10, [x8, #0xb0]", "add x10, x10, #8",
        "ldur x11, [x10, #-8]", "cmp x11, x1", "b.eq #0x1068", "subs x9, x9, #1",
        "add x10, x10, #0x10", "b.ne #0x1014", "mov w2, wzr", "b #0x105c",
        "cbz w9, #0x1058", "ldr x10, [x8, #0xb0]", "add x10, x10, #8",
        "ldur x11, [x10, #-8]", "cmp x11, x1", "b.eq #0x1074", "subs x9, x9, #1",
        "add x10, x10, #0x10", "b.ne #0x1040", "mov w2, #1", "mov x0, x20",
        "bl #0x1100", "b #0x1084", "ldrsw x9, [x10]", "add x8, x8, x9, lsl #4", "b #0x1080",
        "ldr w9, [x10]", "add w9, w9, #1", "add x8, x8, w9, sxtw #4", "add x0, x8, #0x138",
        "ldp x2, x1, [x0]", "b #0x1090", "mov x2, xzr", "mov x0, x20", "ldp x20, x30, [sp], #0x10", "br x2",
    ]
    for key, index, change in [("counter", 1, "cbz w9, #0x1034"), ("receiver", 23, "mov x0, x22"),
                               ("slot", 11, "mov w2, #1"), ("loop", 28, "b #0x1068"),
                               ("entry", 34, "b #0x108c")]:
        if key == fault:
            ops[index] = change
    start = 0x1000
    if fault in ("scheduled", "clobber"):
        start -= 8
        ops[1:2] = ["mov w9, w21" if fault == "clobber" else "mov w23, w21", "cmp w23, #2", "b.ge #0x1034"]
    code = [(start + 4*i, *op.split(" ", 1)) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(inputs=()), code, {}, (), lower.bindings)
    lower.loops = {}
    lower.metadata_result = False
    lower.result_record = lower.result_gap = None
    frame = Frame()
    frame.initialized = set() if fault == "class" else {0x3000}
    frame.adjust(-16)
    frame.store_slot(-16, 8, None)
    frame.store_slot(-8, 8, Value("link", "", 64))
    regs = dict(g20=Value(0, "subject", 64, nonnull=True), g21=Value("int", "selector", 32),
                g22=Value(0, "other", 64, nonnull=True), g9=Value("int", "stale", 32),
                g1=Value("metadata-class", "", 64, literal_slot=0x3000, address=0))
    lower.memory("ldr", "x8, [x20]", regs, [], frame=frame)
    if fault and fault != "scheduled":
        with pytest.raises(Gap):
            lower.path(0, regs, None, 0, frame)
    else:
        lines = lower.path(0, regs, None, 0, frame)
        assert "selector" in lines[0] and "stale" not in str(lines)
        assert {(call["slot"], call["pc"]) for call in lower.call_bindings} == {(0, 0x1098), (1, 0x1098)}


def test_inherited_context_requires_the_registered_closed_base():
    lower, lines = context_call("derived")
    assert lower.receiver_bases == {1: ClosedReference(0, ("string",))}
    assert "inherited-class-rgctx" in lower.features
    assert "((Box<string>)(box))" in lines[0]


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn")
def test_shared_context_requires_one_matching_methodinfo_and_entry():
    from grea.recovery.code.arm64.native_boundary import NativeBoundaries

    memory = {64: 128, 128 + 0x20: 256, 256 + 0xc0: 512, 512: 768, 768 + 8: 1024}
    cpu = SimpleNamespace(mem_read=lambda address, size: memory[address].to_bytes(size, "little"))
    boundary = SimpleNamespace(cpu=cpu, register_bits=lambda name: 768)
    site = dict(metadataSlot=64, rgctxSlot=0, contextRegister="x2", target=1024)
    assert NativeBoundaries.context_site(boundary, site) == site
    for bad in (dict(site, target=1028), dict(site, contexts=[dict(site)])):
        with pytest.raises(ValueError, match="unique inflated"):
            NativeBoundaries.context_site(boundary, bad)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn")
def test_joined_receiver_types_share_one_virtual_slot_but_not_different_slots():
    from grea.recovery.code.arm64.native_boundary import NativeBoundaries

    hooks = []
    trace = SimpleNamespace(cpu=SimpleNamespace(hook_add=lambda *args, **kw: hooks.append(kw["begin"])))
    choice = dict(entries={"Derived": 4096, "Other": 8192}, key="VirtualMethodDef_7", mode="vtable",
                  receiverType=1, target=None, vtableOffset=600)
    plan = lambda other: dict(targets={}, sites={"64": dict(choice, alternatives=[other])})
    boundary = NativeBoundaries(trace, plan(dict(choice, receiverType=2)))
    assert set(boundary.invocations) == {(64, 4096), (64, 8192)}
    assert sorted(set(hooks)) == [64, 4096, 8192]
    for changed in (dict(key="VirtualMethodDef_8"), dict(vtableOffset=616), dict(entries={"Derived": 4096})):
        with pytest.raises(ValueError, match="Ambiguous native entry"):
            NativeBoundaries(trace, plan(dict(choice, receiverType=2, **changed)))
