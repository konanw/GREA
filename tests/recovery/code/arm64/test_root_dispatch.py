"""Root slot dispatch must preserve the ABI of the registered string override."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_dispatch import fixture_dispatch
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer

from .test_indirect_dispatch import LINK, fixture
from .test_methods import definition


def root_layout():
    layout = fixture(sealed=False)
    layout.types[0]["parentTypeIndex"] = -1
    layout.types.append(dict(flags=0x100, genericContainerIndex=-1, parentTypeIndex=2, byvalTypeIndex=3))
    layout.names = {0: ("System", "Object"), 1: ("System", "String")}
    layout.assembly = ["mscorlib"] * 2
    layout.is_ref = lambda kind: kind in (0, 1, "string", "object")
    layout.kind = lambda index: "object" if index == 2 else index
    layout.descriptor = lambda index: (1, 0x0e0000)
    reg = layout.signature_registration
    reg.object_type = 0
    root = reg.virtual_method(0, 0)
    override = dict(root, declaringType=1, index=78)
    reg.virtual_method = lambda owner, slot: (root, override)[owner]
    layout.method_address = lambda m: 0x3000 if m == root else 0x4000
    layout.elf.extents[0x4000] = (0x4000, 4)
    return layout


@pytest.mark.parametrize("kind", ("object", "string"))
@pytest.mark.parametrize("change", ("valid", "wrong-context", "closed", "nullable", "wrong-receiver"))
def test_linked_root_slot_needs_live_receiver_and_context(kind, change):
    layout = root_layout()
    ops = [("cbz", "x0, #0x1020"), *LINK, ("mov", "w0, wzr"), ("ret", "")]
    if change == "nullable":
        ops[0] = ("mov", "x0, x0")
    if change == "wrong-context":
        ops[3] = ("ldp", "x4, x3, [x8, #0x138]")
    if change == "wrong-receiver":
        ops.insert(4, ("mov", "x0, xzr"))
    code = [(0x1000 + i*4, *op) for i, op in enumerate(ops)]
    method = definition(inputs=(kind, "uint"), result="uint")
    lower = Lowerer(layout, 0, method, code, {}, (), SimpleNamespace(open_closure=change != "closed"))
    if change != "valid":
        with pytest.raises(Gap):
            lower.lower()
        return
    assert "ObjectVirtualMethodDef_77(@p0, @p1)" in "\n".join(lower.lower())
    assert "object-virtual-call" in lower.features
    if kind == "string":
        cases = SimpleNamespace(layout=layout, boundary_mode=True, rows={1: dict(callBindings=lower.call_bindings)})
        tables = {}
        fixture_dispatch(cases, 1, {"s": dict(kind="string")}, tables)
        assert tables == {"s": {str(0x138): 0x4000}}


@pytest.mark.parametrize("change", ("ancestor", "generic", "new-slot", "signature", "extent"))
def test_string_slot_rejects_unproven_implementation(change):
    from grea.recovery.code.arm64.indirect_dispatch import string_override

    layout = root_layout()
    target = layout.signature_registration.virtual_method(1, 0)
    if change == "ancestor":
        layout.types[1]["parentTypeIndex"] = -1
    elif change == "generic":
        target["genericContainerIndex"] = 0
    elif change == "new-slot":
        target["flags"] |= 0x100
    elif change == "signature":
        target["inputs"] = ("int",)
    else:
        del layout.elf.extents[0x4000]
    with pytest.raises(Gap):
        string_override(layout, 0)


@pytest.mark.parametrize("fault", [None, "slot", "receiver", "context", "nullable", "partial"])
def test_join_needs_same_slot_paired_with_each_receiver(fault):
    from grea.recovery.code.arm64.indirect_dispatch import ObjectClass, VirtualEntry, join_virtual_pair
    from grea.recovery.code.arm64.lowering import Value

    def edge(name, wrong=None):
        value = Value(0, name, 64, nonnull=wrong != "nullable", high_unknown=wrong == "partial")
        table = ObjectClass(0, "other" if wrong == "receiver" else name, value)
        slot = 2 if wrong == "slot" else 1
        return dict(g0=value, g9=Value(VirtualEntry(table, slot, False), "", 64),
                    g1=Value(VirtualEntry(table, 3 if wrong == "context" else slot, True), "", 64))

    expected = edge("joined")
    common = {"g0": expected["g0"]}
    join_virtual_pair("x9", edge("a"), edge("b", fault), common)
    assert common == ({"g0": expected["g0"]} if fault else expected)


def test_joined_literal_argument_has_a_fresh_reference_identity():
    from grea.recovery.code.arm64.branch_join import phi
    from grea.recovery.code.arm64.lowering import Value, comparison

    lower = SimpleNamespace(locals=4, layout=root_layout(), convert=lambda value, kind: value.text)
    first = Value("string", '""', 64, literal_slot=4096)
    second = Value("string", "callResult", 64)
    joined, a, b = phi(lower, first, second, "v5")
    assert (a, b, joined.literal_slot) == (first.text, second.text, -5)
    for original in (first, second):
        with pytest.raises(Gap, match="string reference identity"):
            comparison(joined, original, "eq", 64, root_layout())
    assert phi(lower, first, Value("string", "partial", 64, high_unknown=True), "v5") is None
