"""Recover inherited AArch64 instance accesses by the registered declaring slot."""

from types import SimpleNamespace
import struct

import pytest

from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import ClosedReference, Field, Gap, Layout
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


def test_address_of_inherited_field_keeps_declaring_class_and_rejects_overlap():
    layout = Classes()
    ops = [("add", "x8, x0, #16"), ("str", "w1, [x8]"), ("ldr", "w0, [x8]"), ("ret", "")]
    lift, body = lower(layout, "uint", ("uint",), ops)
    assert {"managed-field-address", "inherited-instance-field"} <= lift.features
    assert body[:2] == ["((Base_T0)(this)).@number = @arg;", "var v1 = ((Base_T0)(this)).@number;"]
    layout.members[1] = (Field(4, 1, "part", "ushort", 18),)
    with pytest.raises(Gap, match="overlap"):
        lower(layout, "uint", ("uint",), ops)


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


class Hierarchy(Classes):
    """Leaf -> Middle -> Base, plus Self -> Generic<Self>, a sibling and an interface."""

    def __init__(self):
        super().__init__()
        extra = (("Generic", -1, 0), ("Self", 99, -1), ("Sibling", 0, -1), ("IShape", -1, -1))
        for name, parent, container in extra:
            self.names.append(("", name))
            self.assembly.append("Fixture")
            self.bits.append(0)
            self.types.append(dict(name=name, flags=0x20 if name == "IShape" else 0,
                                   genericContainerIndex=container, parentTypeIndex=parent))
        self.members += [(), (), (), ()]
        generic_parent = ClosedReference(3, (4,))

        def parent(owner):
            index = self.types[owner]["parentTypeIndex"]
            return generic_parent if index == 99 else index

        self.signature_registration = SimpleNamespace(
            parent=parent, generic_parameters=lambda owner: (None, ("T0",)))


def lower_static(layout, result, inputs):
    method = definition(static=True, result=result, inputs=inputs)
    lifter = Lowerer(layout, 2, method, [(0x1000, "ret", "")], {}, ())
    return lifter, lifter.lower()


def test_reference_argument_widens_to_a_registered_base_class(tmp_path):
    layout = Hierarchy()
    lifter, body = lower_static(layout, 0, (2,))
    assert body == ["return ((Base_T0)(@arg));"]
    assert lifter.receiver_bases == {2: 1, 1: 0}
    assert "reference-upcast" in lifter.features
    render(layout, {}, set(), {2}, set(), tmp_path, receiver_bases=lifter.receiver_bases)
    assert "class Leaf_T2 : Middle_T1" in (tmp_path / "Sources/Fixture/Leaf_T2.cs").read_text()


def test_reference_argument_widens_to_its_closed_generic_base(tmp_path):
    layout = Hierarchy()
    base = ClosedReference(3, (4,))
    lifter, body = lower_static(layout, base, (4,))
    assert body == ["return ((Generic_T3<Self_T4>)(@arg));"]
    assert lifter.receiver_bases == {4: base}
    render(layout, {}, set(), set(lifter.types), set(), tmp_path, receiver_bases=lifter.receiver_bases)
    assert "class Self_T4 : Generic_T3<Self_T4>" in (tmp_path / "Sources/Fixture/Self_T4.cs").read_text()
    assert "class Generic_T3<T0>" in (tmp_path / "Sources/Fixture/Generic_T3.cs").read_text()


@pytest.mark.parametrize("source, target", ((5, 2), (2, 6), (0, 2), (1, ClosedReference(3, (2,)))))
def test_unrelated_narrowing_or_interface_reference_conversion_is_rejected(source, target):
    with pytest.raises(Gap, match="unproven managed reference conversion"):
        lower_static(Hierarchy(), target, (source,))


def generic_bridge():
    layout = Hierarchy()
    layout.types[3]["parentTypeIndex"] = 0
    layout.members[3] = (Field(4, 3, "unknown", None, 0),)
    layout.elf.data += struct.pack("<II", 0, 48)
    for tid, definition in enumerate(layout.types):
        fields = layout.members[tid]
        definition.update(fieldStart=fields[0].index if fields else -1, fieldCount=len(fields))

    def kind(index):
        if index == 99:
            raise Gap("unsupported registered signature type")
        return index

    layout.kind = kind
    return layout


@pytest.mark.parametrize("owner, offset, detail", [
    (2, 0, "object header"), (2, 36, "no registered field"),
    (4, 32, "inflated base offsets"), (2, 32, "unsupported declared field"),
])
def test_field_gap_preserves_family_with_layout_detail(owner, offset, detail):
    from grea.recovery.code.arm64.diagnostics import reason_code
    from grea.recovery.code.arm64.registered_fields import inherited_field

    layout = generic_bridge()
    layout.members[2] = (Field(3, 2, "a", None, 32),)
    with pytest.raises(Gap, match=detail) as error:
        inherited_field(SimpleNamespace(layout=layout), owner, offset)
    assert reason_code(str(error.value)) == "field-layout-or-field-type"


def test_concrete_ancestor_field_through_generic_base(tmp_path):
    import json

    from grea.recovery.code.arm64.address_fixtures import fixture_fields
    from grea.recovery.code.arm64.behavior_cases import Cases, SCALARS

    layout = generic_bridge()
    method = definition(static=False, inputs=(), result="uint")
    lift = Lowerer(layout, 4, method, [(0x1000, "ldr", "w0, [x0, #16]"), (0x1004, "ret", "")], {}, ())
    assert lift.lower() == ["var v1 = ((Base_T0)(this)).@number;", "return v1;"]
    assert lift.receiver_bases == {4: ClosedReference(3, (4,)), 3: 0}
    render(layout, {}, lift.fields, lift.types, set(), tmp_path, receiver_bases=lift.receiver_bases)
    assert "Generic_T3<T0> : Base_T0" in (tmp_path / "Sources/Fixture/Generic_T3.cs").read_text()
    ledger = tmp_path / "ledger.jsonl"
    row = dict(methodIndex=1, status="generated", fields=[1], features=sorted(lift.features),
               receiverBases=[[3, 0]], closedReceiverBases=[[4, "Generic_T3<Self_T4>"]])
    ledger.write_text(json.dumps(row))
    cases = Cases(layout, ledger, "Fixture")
    assert cases.receiver_owners(4) == {0, 4}
    assert fixture_fields(cases, 4, ["1"], SCALARS, 64)["1"]["declaringType"] == "Fixture.Base_T0"
    with pytest.raises(Gap, match="lacks a registered (slot|declaring class)"):
        fixture_fields(cases, 4, ["4"], SCALARS, 64)
    ledger.write_text(json.dumps(dict(row, closedReceiverBases=[[4, "Generic_T3<Base_T0>"]])))
    with pytest.raises(ValueError, match="generic ancestry"):
        Cases(layout, ledger, "Fixture")


@pytest.mark.parametrize("gap", ["open-slot", "overlap", "explicit", "cycle", "extent"])
def test_generic_base_cannot_supply_an_unproven_field(gap):
    layout = generic_bridge()
    offset = 16
    if gap == "open-slot":
        offset = 32
    elif gap == "overlap":
        layout.members[3] = (Field(4, 3, "unknown", None, 18),)
    elif gap == "explicit":
        layout.types[3]["flags"] = 16
    elif gap == "cycle":
        layout.types[3]["parentTypeIndex"] = 4
    else:
        layout.elf.data = layout.elf.data[:-4] + struct.pack("<I", 18)
    method = definition(static=False, inputs=(), result="uint")
    ops = [(0x1000, "ldr", f"w0, [x0, #{offset}]"), (0x1004, "ret", "")]
    with pytest.raises(Gap):
        Lowerer(layout, 4, method, ops, {}, ()).lower()


def test_interface_fixture_objects_are_rejected(tmp_path):
    import json

    from grea.recovery.code.arm64.behavior_cases import Cases

    layout = generic_bridge()
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps(dict(methodIndex=1, status="generated")))
    cases = Cases(layout, ledger, "Fixture")
    suite = dict(schemaVersion=1, addressFixtures=True, sequences=[dict(
        objects={"a0": dict(typeIndex=0, fields={})}, steps=[dict(method=1, args=[{"object": "a0"}])])])
    layout.types[0]["flags"] |= 0x20
    with pytest.raises(ValueError, match="Interfaces have no object layout"):
        cases.explicit(suite)
