from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_calls import ScalarCallBindings

from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE, SLOT, Fixture
from .test_methods import definition


ALLOCATE = 0x1100
CONSTRUCT = 0x1200
ARRAY = 0x1300
INITIALIZE = 0x1400


class AllocationFixture(Fixture):
    signature_registration = SimpleNamespace(parent=lambda kind: "object")

    def descriptor(self, index):
        if index == 2:
            return 0, 0x1D0000
        return super().descriptor(index)

    def is_ref(self, kind):
        return isinstance(kind, ReferenceVector) or super().is_ref(kind)

    def type_name(self, kind):
        if isinstance(kind, ReferenceVector):
            return f"{self.type_name(kind.element)}[]"
        return super().type_name(kind)

    def signature_kind(self, index):
        return ReferenceVector("int") if index == 2 else self.kind(index)


def lift(layout, instructions, method, *, targets=None, noops=()):
    layout.elf.exception_tables = {}
    bindings = ScalarCallBindings(layout)
    bindings.runtime = SimpleNamespace(role={ALLOCATE: "objectNew", ARRAY: "arrayNew"}.get)
    code = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(instructions)]
    body = Lowerer(layout, 0, method, code, targets or {}, noops, bindings)
    return body, body.lower()


def test_object_allocation_combines_proven_constructor_and_keeps_alias():
    layout = AllocationFixture(1)
    ctor = definition(0, ".ctor", result="void", inputs=("int",))
    ctor.update(flags=0x1806, declaringType=0)
    code = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", "cbz x0, #0x1050",
            "mov x19, x0", "mov w1, #4294967295", "bl #0x1200",
            "mov x0, x19", *EPILOGUE, "brk #1"]
    lowerer, body = lift(layout, code, definition(result=0, inputs=()), targets={CONSTRUCT: ctor})
    assert lowerer.dependencies == {ctor["index"]}
    assert lowerer.allocation_constructors == {ctor["index"]}
    assert lowerer.call_bindings[0]["metadataSlot"] == SLOT
    assert body == ["var v1 = new Example_T0(default(Example_T0.GreaConstructor_M0), (int)(4294967295u));",
                    "return v1;"]


def test_unproven_object_class_or_missing_lazy_initialization_blocks():
    layout = AllocationFixture(1)
    instructions = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", *EPILOGUE]
    method = definition(result=0, inputs=())
    layout.types[0]["flags"] = 0x80
    with pytest.raises(Gap, match="allocation type"):
        lift(layout, instructions, method)
    layout.types[0]["flags"] = 0
    with pytest.raises(Gap, match="outside immutable"):
        lift(layout, [*LOAD_SLOT, "b #0x1100"], method)


@pytest.mark.parametrize("length", [0, 1, 127])
def test_vector_keeps_registered_element_type_and_constant_length(length):
    layout = AllocationFixture(1, 2)
    code = [*PROLOGUE, *LOAD_SLOT, f"mov w1, #{length}", "bl #0x1300", *EPILOGUE]
    lowerer, body = lift(layout, code, definition(result=2, inputs=()))
    assert body == [f"var v1 = new int[{length}];", "return v1;"]
    assert lowerer.call_bindings[0]["length"] == length


def test_vector_rejects_wrong_class_and_out_of_range_count():
    code = [*PROLOGUE, *LOAD_SLOT, "mov w1, #4294967295", "bl #0x1300", *EPILOGUE]
    with pytest.raises(Gap, match="length"):
        lift(AllocationFixture(1, 2), code, definition(result=2, inputs=()))
    with pytest.raises(Gap, match="element type"):
        lift(AllocationFixture(1), code, definition(result=2, inputs=()))


def test_only_the_bound_static_constructor_may_access_its_storage_without_guard():
    layout = AllocationFixture(1)
    ctor = definition(0, ".cctor", result="void", inputs=())
    ctor.update(flags=0x1811, declaringType=0, parameterCount=0)
    layout.types[0]["methodCount"] = 1
    layout.methods[0] = ctor
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "str wzr, [x8]", *EPILOGUE]
    lowerer, body = lift(layout, code, ctor)
    assert lowerer.initializer_fields == {(SLOT, 0, 0)}
    assert body == ["Example_T0.@__GreaStatic_0 = (int)(0u);", "return;"]
    with pytest.raises(Gap, match="class initialization"):
        lift(layout, code, definition(result="void", inputs=()))


def test_trivial_class_init_guard_does_not_accept_a_nontrivial_initializer(monkeypatch):
    from grea.recovery.code.arm64 import runtime_class_init

    layout = AllocationFixture(1)
    ctor = definition(0, ".cctor", result="void", inputs=())
    ctor.update(flags=0x1811, declaringType=0, parameterCount=0)
    layout.types[0]["methodCount"] = 1
    layout.methods[0] = ctor
    code = [*PROLOGUE, *LOAD_SLOT, "mov x19, x0", "ldr w8, [x19, #0xe0]",
            "cbnz w8, #0x1040", "bl #0x1400", "ldr x8, [x19, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda lower, target: target == INITIALIZE)
    lowerer, body = lift(layout, code, definition(result="int", inputs=()),
                         targets={CONSTRUCT: ctor}, noops={CONSTRUCT})
    assert "trivial-class-initialization" in lowerer.features
    assert body == ["var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    with pytest.raises(Gap, match="class initialization"):
        lift(layout, code, definition(result="int", inputs=()), targets={CONSTRUCT: ctor})
