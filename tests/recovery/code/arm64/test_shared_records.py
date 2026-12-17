"""An indirect result is private until the next unboxed shared call."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.address_arguments import StackAddress
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.layout import ByReference, ClosedReference, Field, Gap
from grea.recovery.code.arm64.lowering import Value
from grea.recovery.code.arm64.player_calls import ScalarCallBindings
from grea.recovery.code.arm64.shared_calls import SharedSignature

from .test_aggregate_abi import RegisteredLayout
from .test_methods import definition
from .test_scalar_calls import shared_fixture
from .test_shared_calls import arm64_words, lift


def record_fixture():
    layout = RegisteredLayout(with_holder=True)
    layout.members[16] += (Field(92, 16, "Third", None, -16),)
    layout.fields[92] = dict(typeIndex=100)
    kind = ClosedReference(16, ("ulong",))
    record = layout.value_record(kind)
    assert record.size == 24
    registered = shared_fixture()
    layout.elf, layout.globals = registered.elf, registered.globals
    layout.methods = registered.methods
    layout.value_record = lambda k: record if k == kind else None
    binding = ScalarCallBindings(layout, open_closure=True)
    binding.registration.generic_call = lambda spec, target: (layout.methods[0], (), ("ulong",))
    binding.shared.signature = lambda target, spec: (
        SharedSignature(None, ("ulong",), kind) if target == 0x1100 else SharedSignature(kind, (), "void"))
    # Save LR and reserve [sp+8, sp+32). Produce the struct through x8,
    # pass the same location in x0, then read the updated third field.
    arm64_words(layout.elf, 0x1000, 0xf81e0ffe, 0x910023e8,
                0xb0000001, 0xf9400021, 0xf9400021, 0x9400003b,
                0x910023e0, 0xb0000001, 0xf9400421, 0xf9400021, 0x9400003e,
                0xf9400fe0, 0xf84207fe, 0xd65f03c0)
    arm64_words(layout.elf, 0x1100, 0xa9000100, 0xf9000900, 0xd65f03c0)
    arm64_words(layout.elf, 0x1120, 0xf9400808, 0x91000508, 0xf9000808, 0xd65f03c0)
    return layout, binding, definition(name="RoundTrip", inputs=("ulong",), result="ulong")


def test_shared_record_roundtrip_keeps_the_post_call_snapshot():
    layout, binding, caller = record_fixture()
    lower, body = lift(layout, binding, caller)
    assert {"private-stack-indirect-result", "private-stack-record-ref"} <= lower.features
    assert "MethodSpec_0(@p0)" in body[0]
    assert "MethodSpec_1(ref v2)" in body[-2]
    assert body[-1] == "return v2.@Third;"
    assert [call["contextRegister"] for call in lower.call_bindings] == ["x1", "x1"]
    assert list(lower.open_specs.values())[1][1][0][0] == ByReference(ClosedReference(16, ("ulong",)), "ref")


@pytest.mark.parametrize("displacement,role", [(24, "NullReferenceException"), (20, "NullReferenceException"), (24, None)])
def test_checked_address_getter_requires_a_matching_generic_field_and_throw(displacement, role):
    from grea.recovery.code.arm64.image import RuntimeFunctions
    from grea.recovery.code.arm64.lowering import ManagedAddress
    from grea.recovery.code.arm64.shared_records import field_result

    holder = ClosedReference(10, (5,))
    wrapper = ClosedReference(16, (5,))
    layout = RegisteredLayout(with_holder=True)
    layout.types[10]["parentTypeIndex"] = 100
    layout.kind = lambda index: "object"
    layout.members[10] = (Field(30, 10, "Prefix", "long", 0), Field(31, 10, "Item", None, 0))
    layout.fields[31] = dict(typeIndex=101)
    layout.elf.exception_tables = {}
    record = layout.value_record(5)
    layout.value_record = lambda k: record if k == 5 else SimpleNamespace(size=8, leaves=[SimpleNamespace(kind=holder)])
    code = (("str", "x30, [sp, #-0x10]!"), ("ldr", "x8, [x0]"), ("cbz", "x8, #0x118"),
            ("add", f"x0, x8, #{displacement}"), ("ldr", "x30, [sp], #0x10"), ("ret", ""), ("bl", "#0x200"))
    runtime = SimpleNamespace(instructions=lambda target, limit: code, destination=RuntimeFunctions.destination,
                              role=lambda target: role)
    lower = SimpleNamespace(layout=layout, code=[(0x80, "bl", "#0x100")], fields=set(), types=set(), locals=0,
                            local_prefix="v", features=set())
    signature = SharedSignature(wrapper, (), ByReference(5, "ref"))
    regs, lines = {"g0": Value(ManagedAddress(holder, "ref"), "this.@box", 64)}, []
    args = SimpleNamespace(runtime=runtime), lower, 0x80, 0x100, signature, regs, lines
    if displacement != 24 or not role:
        with pytest.raises(Gap):
            field_result(*args)
    else:
        assert field_result(*args) == (31, 0x200)
        assert regs["g0"] == Value(ManagedAddress(5, "in"), "v1.@Item", 64)
        assert "NullReferenceException" in lines[-1]


def test_static_receiver_requires_the_exact_aligned_nested_wrapper(monkeypatch):
    from grea.recovery.code.arm64.player_aggregates import RecordLeaf, ValueRecord
    from grea.recovery.code.arm64.scalar_addressing import RebasedAddress
    from grea.recovery.code.arm64 import shared_records
    from grea.recovery.code.arm64.shared_records import static_getter_fields, static_holder

    holder, wrapper = ClosedReference(10, (5,)), ClosedReference(16, (5,))
    storage = Value("static-storage", "", 64, address=2, literal_slot=0x100)
    field = Field(3, 2, "State", 6, 0, static=True)
    path = (Field(4, 6, "Box", wrapper, 8), Field(5, 16, "Item", holder, 0))
    record = ValueRecord(16, 8, (RecordLeaf(8, path, 8),), True, True)
    layout = SimpleNamespace(type_name=lambda k: "Owner", value_record=lambda k: record)
    accesses = []

    def checked(base, offset, initialized, *, read):
        if base != storage or not read or 2 not in initialized:
            raise Gap("missing class initialization")
        return field, field, False

    memory = SimpleNamespace(checked_field=checked, record_static_field=lambda *args: accesses.append(args))
    lower = SimpleNamespace(layout=layout, global_memory=memory, fields=set(), features=set())
    frame = Frame()
    value = Value(RebasedAddress(storage, 8), "", 64)
    with pytest.raises(Gap, match="class initialization"):
        static_holder(lower, value, wrapper, holder, frame)
    frame.initialized = {2}
    for at, expected in ((0, wrapper), (4, wrapper), (8, ClosedReference(16, (6,)))):
        with pytest.raises(Gap, match="receiver slot"):
            static_holder(lower, Value(RebasedAddress(storage, at), "", 64), expected, holder, frame)
    assert static_holder(lower, value, wrapper, holder, frame) == "Owner.@State.@Box.@Item"
    assert lower.fields == set(path) and accesses == [(storage, field, False, field)]

    layout.bits, layout.signature_registration = {6: 1}, None
    layout.is_ref = lambda k: k == holder
    signature = SharedSignature(wrapper, (), ByReference(5, "ref"))
    monkeypatch.setattr("grea.recovery.code.arm64.shared_calls.SharedCalls.signature",
                        lambda self, target, spec: signature)
    monkeypatch.setattr(shared_records, "returned_field", lambda layout, k: (path[-1], 5, 16))
    call = dict(target=1, methodSpec=2, returnedField=5)
    assert static_getter_fields(layout, field, [call]) == {4, 5}
    with pytest.raises(Gap, match="differs"):
        static_getter_fields(layout, field, [dict(call, returnedField=6)])


def test_generic_method_on_concrete_sequential_struct_keeps_ref_receiver():
    layout, bindings, _ = record_fixture()
    layout.value_record = RegisteredLayout().value_record
    bindings.shared.signature = lambda target, spec: SharedSignature(5, ("ulong",), "void")
    lower = SimpleNamespace(layout=layout, bindings=bindings)
    _, _, gp, signature = bindings.shared.bind(lower, 0x1100, [(2, 0, 0x3000)])
    assert gp == 2 and signature.boundary_parameters(layout) == (ByReference(5, "ref"), "ulong")
    with pytest.raises(Gap, match="unique MethodSpec"):
        bindings.shared.bind(lower, 0x1100, [(1, 0, 0x3000)])
    layout.value_record = lambda _: SimpleNamespace(register_layout=False)
    with pytest.raises(Gap, match="signature outside"):
        bindings.shared.bind(lower, 0x1100, [(2, 0, 0x3000)])
