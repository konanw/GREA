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
