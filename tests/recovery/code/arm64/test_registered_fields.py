"""Recover inherited AArch64 instance accesses by the registered declaring slot."""

from types import SimpleNamespace
import struct

import pytest

from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import Field, Gap, Layout
from grea.recovery.code.arm64.lowering import Lowerer

from .test_methods import definition


class Classes(Layout):
    def __init__(self):
        self.names = [("", name) for name in ("Base", "Middle", "Leaf")]
        self.assembly = ["Fixture"] * len(self.names)
        self.bits = [0, 0, 0]
        self.types = [dict(name=name, flags=0, genericContainerIndex=-1, parentTypeIndex=parent)
                      for (_, name), parent in zip(self.names, (-1, 0, 1), strict=True)]
        self.members = [
            (Field(1, 0, "number", "uint", 16), Field(2, 0, "other", 0, 24)),
            (),
            (Field(3, 2, "number", "uint", 32),),
        ]
        self.size_ptrs = 0x100
        self.elf = SimpleNamespace(data=struct.pack("<III", 32, 32, 40),
                                   pointer=lambda slot: 0x200 + (slot - self.size_ptrs) // 2,
                                   offset=lambda address, _: address - 0x200)

    def instance_fields(self, owner):
        return self.members[owner]

    def kind(self, index):
        return index

    def signature_kind(self, index):
        return index

    def parameters(self, method, resolve=None):
        return [(kind, "arg") for kind in method["inputs"]]


def lower(layout, result, inputs, ops):
    instructions = [(0x1000 + 4 * i, *instruction) for i, instruction in enumerate(ops)]
    lifter = Lowerer(layout, 2, definition(static=False, result=result, inputs=inputs), instructions, {}, ())
    return lifter, lifter.lower()


def test_inherited_field_keeps_its_declaring_class_despite_name_hiding(tmp_path):
    layout = Classes()
    lifter, body = lower(layout, "uint", ("uint",), [
        ("str", "w1, [x0, #0x10]"), ("ldr", "w0, [x0, #0x10]"), ("ret", ""),
    ])
    assert lifter.fields == {layout.members[0][0]}
    assert lifter.receiver_bases == {2: 1, 1: 0}
    assert body == [
        "((Base_T0)(this)).@number = @arg;",
        "var v1 = ((Base_T0)(this)).@number;",
        "return v1;",
    ]
    render(layout, {}, lifter.fields | {layout.members[2][0]}, {2}, set(), tmp_path, receiver_bases=lifter.receiver_bases)
    derived = (tmp_path / "Sources/Fixture/Leaf_T2.cs").read_text()
    assert "class Leaf_T2 : Middle_T1" in derived
    assert "public new uint @number;" in derived
    assert "class Middle_T1 : Base_T0" in (tmp_path / "Sources/Fixture/Middle_T1.cs").read_text()


def test_inherited_reference_uses_typed_storage():
    lifter, body = lower(Classes(), 0, (), [("ldr", "x0, [x0, #0x18]"), ("ret", "")])
    assert body == ["var v1 = ((Base_T0)(this)).@other;", "return v1;"]
    assert "inherited-instance-field" in lifter.features


@pytest.mark.parametrize("gap", ("out-of-bounds", "cycle", "overlap", "partial-overlap", "explicit"))
def test_unproven_inherited_field_is_rejected(gap):
    layout = Classes()
    if gap == "out-of-bounds":
        layout.elf.data = struct.pack("<III", 32, 18, 40)
    elif gap == "cycle":
        layout.types[1]["parentTypeIndex"] = 2
    elif gap == "overlap":
        layout.members[2] = (Field(3, 2, "a", "uint", 16), Field(4, 2, "b", "uint", 16))
    elif gap == "partial-overlap":
        layout.members[2] = (Field(3, 2, "a", "uint", 18),)
    elif gap == "explicit":
        layout.types[0]["flags"] = 16
    with pytest.raises(Gap):
        lower(layout, "uint", (), [("ldr", "w0, [x0, #0x10]"), ("ret", "")])
