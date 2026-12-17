"""Prove the code and MethodInfo loads belong to the same exact vtable call."""

import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer

from .test_methods import Layout, definition


TAIL = (
    ("ldr", "x8, [x0]"),
    ("ldr", "x4, [x8, #0x138]"),
    ("ldr", "x2, [x8, #0x140]"),
    ("br", "x4"),
)
LINK = (
    ("str", "x30, [sp, #-0x10]!"),
    TAIL[0],
    ("ldp", "x4, x2, [x8, #0x138]"),
    ("blr", "x4"),
    ("ldr", "x30, [sp], #0x10"),
    ("eor", "w0, w0, #0xff"),
    ("ret", ""),
)


def fixture(*, sealed=True, final=False):
    layout = Layout()
    layout.types = [{"genericContainerIndex": -1, "flags": 0x100 if sealed else 0}]
    layout.meta_reg = 0x2000
    target = definition(77, "SlotBody", static=False, result="uint", inputs=("uint",))
    target["flags"] = 0x60 if final else 0x40

    class Registration:
        def virtual_method(self, owner, slot):
            if (owner, slot) != (0, 0):
                raise Gap("unknown virtual slot")
            return target

    layout.signature_registration = Registration()
    layout.method_address = lambda method: 0x3000
    layout.elf = type("Image", (), {"extents": {0x3000: (0x3000, 12)}})()
    return layout


def translate(layout, ops):
    code = [(0x1000 + 4*i, *op) for i, op in enumerate(ops)]
    method = definition(static=False, result="uint", inputs=("uint",))
    lifter = Lowerer(layout, 0, method, code, {}, ())
    return lifter, lifter.lower()


@pytest.mark.parametrize("ops", (TAIL, LINK))
def test_exact_vtable_invocation_covers_tail_and_link_forms(ops):
    lift, body = translate(fixture(), ops)
    assert lift.dependencies == {77}
    assert body[0] == "var v1 = this.SlotBody_M77(@p0);"
    assert body[-1] == ("return v1;" if ops is TAIL else "return (v1 ^ 255u);")
    assert lift.call_bindings[0] == dict(pc=0x100C, target=0x3000, method=77, receiverType=0,
                                         slot=0, dispatch="exact-vtable")


def test_final_slot_on_open_class_is_exact():
    assert translate(fixture(sealed=False, final=True), TAIL)[0].dependencies == {77}


@pytest.mark.parametrize("ops, sealed, reason", (
    (TAIL, False, "no proven exact implementation"),
    ((*TAIL[:2], ("ldr", "x3, [x8, #0x140]"), TAIL[-1]), True, "MethodInfo"),
    ((*TAIL[:3], ("mov", "x0, xzr"), TAIL[-1]), True, "differs"),
    ((TAIL[0], ("ldr", "x4, [x8, #0x148]"), *TAIL[2:]), True, "unknown virtual slot"),
    ((LINK[1], *LINK[2:4], LINK[-1]), True, "unrestored"),
))
def test_unproven_indirect_calls_keep_their_blocker(ops, sealed, reason):
    with pytest.raises(Gap, match=reason):
        translate(fixture(sealed=sealed), ops)


def translate_open(layout, ops):
    from types import SimpleNamespace

    code = [(0x1000 + 4*i, *op) for i, op in enumerate(ops)]
    method = definition(static=False, result="uint", inputs=("uint",))
    lifter = Lowerer(layout, 0, method, code, {}, (), SimpleNamespace(open_closure=True))
    return lifter, lifter.lower()


@pytest.mark.parametrize("abstract", (False, True))
def test_open_product_names_the_runtime_dispatched_slot(abstract):
    from grea.recovery.code.arm64.open_closure import Boundary

    layout = fixture(sealed=False)
    if abstract:
        layout.signature_registration.virtual_method(0, 0)["flags"] = 0x440
        layout.elf.extents = {}
    lift, body = translate_open(layout, TAIL)
    boundary = Boundary(77, virtual=True)
    assert body[0] == "var v1 = global::GreaRecovered.Arm64.OpenCalls.VirtualMethodDef_77(this, @p0);"
    assert lift.dependencies == set()
    assert lift.open_specs == {boundary: ("uint", ((0, "arg0"), ("uint", "arg1")))}
    expected = dict(pc=0x100C, method=77, receiverType=0, slot=0, dispatch="open-vtable",
                    openBoundary="VirtualMethodDef_77")
    if not abstract:
        expected["target"] = 0x3000
    assert lift.call_bindings[0] == expected
    assert boundary.evidence() == {"methodIndex": 77, "virtual": True}
    assert Boundary.from_evidence(boundary.evidence()) == boundary


def test_open_dispatch_still_rejects_static_or_closed_products():
    layout = fixture(sealed=False)
    with pytest.raises(Gap, match="no proven exact implementation"):
        translate(layout, TAIL)
    layout.signature_registration.virtual_method(0, 0)["flags"] = 0x50
    with pytest.raises(Gap, match="no proven exact implementation"):
        translate_open(layout, TAIL)


def test_virtual_slot_stub_is_a_static_open_call_beside_shared_specs():
    from grea.recovery.code.arm64.open_closure import Boundary, shared_source

    source, types = shared_source(fixture(sealed=False), {
        Boundary(77, virtual=True): ("uint", ((0, "arg0"), ("uint", "arg1"))),
        Boundary(5, spec=9): ("void", ()),
    })
    text = source.decode()
    assert "public static uint VirtualMethodDef_77(Example_T0 @arg0, uint @arg1)" in text
    assert 'throw new global::System.NotImplementedException("VirtualMethodDef_77");' in text
    assert text.index("MethodSpec_9") < text.index("VirtualMethodDef_77")
    assert types == {0}


@pytest.mark.parametrize("sealed", (True, False))
@pytest.mark.parametrize("change", ("valid", "different-slot", "not-root", "no-object-parent"))
def test_inherited_object_slot_needs_the_registered_root_and_same_method(sealed, change):
    layout = fixture(sealed=sealed)
    layout.types[0]["parentTypeIndex"] = 1
    layout.types.extend([
        dict(flags=0, genericContainerIndex=-1, parentTypeIndex=-1 if change == "no-object-parent" else 2),
        dict(flags=0, genericContainerIndex=-1, parentTypeIndex=1 if change == "not-root" else -1),
    ])
    layout.kind = lambda index: "object" if index == 2 else index
    layout.type_name = lambda kind: f"Base_T{kind}"
    layout.is_ref = lambda kind: kind in (0, 1, 2, "object")
    registration = layout.signature_registration
    registration.object_type = 2
    target = dict(registration.virtual_method(0, 0), declaringType=2)
    registration.virtual_method = lambda owner, slot: (
        dict(target, index=78) if owner == 2 and change == "different-slot" else target)
    if change != "valid":
        with pytest.raises(Gap, match="ancestry|root class"):
            translate_open(layout, TAIL)
        return
    lift, body = translate_open(layout, TAIL)
    assert lift.receiver_bases == {0: 1, 1: 2}
    assert "((Base_T2)(this))" in body[0]
    assert lift.call_bindings[0]["dispatch"] == ("exact-vtable" if sealed else "open-vtable")


@pytest.mark.parametrize("change", ("valid", "wrong-offset", "overwrite", "reuse"))
def test_eighth_register_places_hidden_methodinfo_at_current_stack_pointer(change):
    layout = fixture()
    target = layout.signature_registration.virtual_method(0, 0)
    target["inputs"] = ("uint",) * 7
    ops = [
        ("str", "x30, [sp, #-0x20]!"), ("sub", "sp, sp, #0x10"),
        ("ldr", "x8, [x0]"), ("ldp", "x9, x10, [x8, #0x138]"),
        ("str", "x10, [sp, #8]" if change == "wrong-offset" else "x10, [sp]"),
    ]
    if change == "overwrite":
        ops.append(("str", "w1, [sp, #4]"))
    ops.append(("blr", "x9"))
    if change == "reuse":
        ops.append(("ldr", "x10, [sp]"))
    ops.extend([("add", "sp, sp, #0x10"), ("ldr", "x30, [sp], #0x20"), ("ret", "")])
    code = [(0x1000 + i*4, *op) for i, op in enumerate(ops)]
    caller = definition(static=False, inputs=target["inputs"], result="uint")
    lower = Lowerer(layout, 0, caller, code, {}, ())
    if change == "valid":
        assert "SlotBody_M77" in lower.lower()[0]
        assert "stack-vtable-methodinfo" in lower.features
    else:
        with pytest.raises(Gap, match="stack slot" if change == "reuse" else "MethodInfo"):
            lower.lower()


@pytest.mark.parametrize("change", ("valid", "closed", "wrong-base", "wrong-slot", "no-entry", "bad-context"))
def test_open_virtual_methodspec_requires_the_same_registered_closed_base(change):
    import struct
    from types import SimpleNamespace

    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.open_closure import Boundary
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    layout = fixture(sealed=False)
    layout.types[0]["parentTypeIndex"] = 1
    layout.types.append(dict(flags=0, genericContainerIndex=0, parentTypeIndex=-1))
    layout.is_ref = lambda k: k == 0 or isinstance(k, ClosedReference)
    layout.type_name = lambda k: "Base_T1<uint>" if isinstance(k, ClosedReference) else str(k)
    layout.methods = [dict(definition(0, "Apply", static=False), declaringType=1, slot=int(change == "wrong-slot"),
                           flags=0x40)]
    row = [0] * 26
    row[21] = 1
    layout.raw = struct.pack("<16i8HII", *row) + struct.pack("<I", (6 << 29) | (2 << 1) | 1)
    layout.tables = {19: (0, 88), 17: (88, 4)}
    registration = layout.signature_registration = PlayerRegistration.__new__(PlayerRegistration)
    registration.layout = layout
    base = ClosedReference(1, ("uint",))
    registration.parent = lambda owner: ClosedReference(1, ("int",)) if change == "wrong-base" else base
    registration.specification = {2: (0, 3, -1)}.__getitem__
    registration.instance_arguments = lambda index: ("uint",) if index == 3 else ()
    registration.generic_parameters = lambda owner: (0, ("T",))
    registration.generic_addresses = {2: 0 if change == "no-entry" else 0x3000}
    signature = SimpleNamespace(receiver=base, parameters=("uint",), result="uint")
    bindings = SimpleNamespace(open_closure=change != "closed", shared=SimpleNamespace(signature=lambda *_: signature))
    ops = list(TAIL)
    if change == "bad-context":
        ops[2] = ("ldr", "x3, [x8, #0x140]")
    code = [(0x1000 + i*4, *op) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(static=False, inputs=("uint",), result="uint"), code, {}, (), bindings)
    if change != "valid":
        with pytest.raises(Gap, match="virtual|MethodInfo"):
            lower.lower()
        return
    assert "VirtualMethodSpec_2(((Base_T1<uint>)(this)), @p0)" in lower.lower()[0]
    assert lower.receiver_bases == {0: base}
    boundary, = lower.open_specs
    assert boundary.evidence() == {"methodIndex": 0, "methodSpec": 2, "virtual": True}
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    assert lower.call_bindings[0]["target"] == 0x3000


@pytest.mark.parametrize("change", ("valid", "unpaired", "wrong-root", "no-entry", "frame"))
def test_object_reference_tail_requires_a_registered_root_and_paired_context(change):
    from types import SimpleNamespace
    from grea.recovery.code.arm64.open_closure import Boundary

    layout = fixture(sealed=False)
    layout.types[0]["parentTypeIndex"] = 1 if change == "wrong-root" else -1
    layout.signature_registration.object_type = 0
    if change == "no-entry":
        layout.elf.extents = {}
    ops = [("cbz", "x0, #0x1014"), *TAIL, ("mov", "w0, wzr"), ("ret", "")]
    if change == "unpaired":
        ops[3] = ("ldr", "x3, [x8, #0x140]")
    if change == "frame":
        ops[0] = ("cbz", "x0, #0x1018")
        ops.insert(4, ("sub", "sp, sp, #0x10"))
    method = definition(inputs=("object", "uint"), result="uint")
    code = [(0x1000 + 4*i, *op) for i, op in enumerate(ops)]
    lift = Lowerer(layout, 0, method, code, {}, (), SimpleNamespace(open_closure=True))
    if change != "valid":
        with pytest.raises(Gap, match="MethodInfo|root class|virtual slot|unrestored"):
            lift.lower()
        return
    body = lift.lower()
    assert "ObjectVirtualMethodDef_77(@p0, @p1)" in body[-2]
    boundary, = lift.open_specs
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    assert lift.open_specs[boundary][1][0] == ("object", "arg0")
    assert lift.call_bindings[0]["objectReceiver"] == 0


@pytest.mark.parametrize("direction", ("ref", "out", "in"))
def test_verified_virtual_slot_forwards_exact_address_and_assignment(direction):
    from grea.recovery.code.arm64.layout import ByReference

    layout = fixture()
    target = layout.signature_registration.virtual_method(0, 0)
    target["inputs"] = (ByReference("uint", direction),)
    code = [(0x1000 + 4*i, *op) for i, op in enumerate(TAIL)]
    method = definition(static=False, result="uint", inputs=target["inputs"])
    body = Lowerer(layout, 0, method, code, {}, ()).lower()
    assert body[0] == f"var v1 = this.SlotBody_M77({direction} @p0);"
    method["inputs"] = (ByReference("int", direction),)
    with pytest.raises(Gap, match="address argument"):
        Lowerer(layout, 0, method, code, {}, ()).lower()


@pytest.mark.parametrize("change", ["valid", "alias", "misplaced", "partial"])
def test_virtual_stack_address_precedes_the_hidden_context(change):
    from grea.recovery.code.arm64.layout import ByReference

    layout = fixture()
    target = layout.signature_registration.virtual_method(0, 0)
    inputs = ("uint",) * 7
    target["inputs"] = (*inputs, ByReference("uint", "out"))
    ops = [
        ("sub", "sp, sp, #32"), ("str", "x30, [sp, #24]"),
        TAIL[0], ("ldp", "x9, x10, [x8, #0x138]"),
        ("add", "x11, sp, #8" if change == "alias" else "x11, sp, #16"),
        ("str", "x10, [sp, #16]" if change == "misplaced" else "x10, [sp, #8]"),
        ("str", "x11, [sp]"),
    ]
    if change == "partial":
        ops.append(("str", "wzr, [sp, #4]"))
    ops.extend([("blr", "x9"), ("ldr", "w0, [sp, #16]"), ("ldr", "x30, [sp, #24]"),
                ("add", "sp, sp, #32"), ("ret", "")])
    code = [(0x1000 + i*4, *op) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(static=False, inputs=inputs, result="uint"), code, {}, ())
    if change == "valid":
        assert lower.lower()[-1] == "return v1;"
        assert {"outgoing-stack-address", "stack-vtable-methodinfo"} <= lower.features
    else:
        with pytest.raises(Gap, match="MethodInfo|overlap|address slot|non-scalar spill"):
            lower.lower()
