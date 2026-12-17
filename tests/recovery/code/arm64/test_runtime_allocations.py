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


def test_class_init_guard_runs_a_nontrivial_initializer_through_its_holder(monkeypatch):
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
    lowerer, body = lift(layout, code, definition(result="int", inputs=()), targets={CONSTRUCT: ctor})
    assert body == ["Example_T0.GreaClassInit.Run();", "var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    assert "managed-class-initialization" in lowerer.features
    assert lowerer.class_inits == {0} and ctor["index"] in lowerer.dependencies
    assert lowerer.call_bindings[0]["initializer"] == ctor["index"]
    # Without the guard the read still needs an initialization proof.
    unguarded = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    with pytest.raises(Gap, match="class initialization"):
        lift(layout, unguarded, definition(result="int", inputs=()), targets={CONSTRUCT: ctor})


def readonly_reference_static(layout):
    """Make field 0 a static readonly reference to Example_T0 in 8 bytes of storage."""
    import struct

    base_descriptor, base_kind = layout.descriptor, layout.kind
    layout.fields[0]["typeIndex"] = 3
    layout.descriptor = lambda index: (0, 0x00120030) if index == 3 else base_descriptor(index)
    layout.kind = lambda index: 0 if index == 3 else base_kind(index)
    struct.pack_into("<I", layout.elf.data, 0x3328, 8)


def test_own_initializer_may_initialize_readonly_reference_storage():
    layout = AllocationFixture(1)
    readonly_reference_static(layout)
    ctor = definition(0, ".cctor", result="void", inputs=())
    ctor.update(flags=0x1811, declaringType=0, parameterCount=0)
    layout.types[0]["methodCount"] = 1
    layout.methods[0] = ctor
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "str xzr, [x8]", *EPILOGUE]
    lowerer, body = lift(layout, code, ctor)
    assert "own-static-initializer-storage" in lowerer.features
    assert body == ["Example_T0.@__GreaStatic_0 = null;", "return;"]
    with pytest.raises(Gap, match="static field access width"):
        lift(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "str wzr, [x8]", *EPILOGUE], ctor)


def test_readonly_reference_storage_stays_blocked_outside_its_initializer():
    layout = AllocationFixture(1)
    readonly_reference_static(layout)
    with pytest.raises(Gap, match="unsupported registered static field storage"):
        layout.globals.scalar_static_field(0, 0, initialization_proven=True)
    assert layout.globals.scalar_static_field(0, 0, own_initializer=True).kind == 0


class GenericAllocationFixture(AllocationFixture):
    """Slot 4 is the registered type List<Example>; TypeDef 4 is its generic definition."""

    def __init__(self, cctor=True):
        super().__init__(1, 4)
        from grea.recovery.code.arm64.layout import ClosedReference

        self.type_count = 5

        self.closed = ClosedReference(4, (0,))
        self.bits = self.bits + [0]
        self.types = self.types + [dict(genericContainerIndex=0, flags=0, methodStart=1,
                                        methodCount=1 if cctor else 0, name="List`1")]
        initializer = definition(1, ".cctor", result="void", inputs=())
        initializer.update(declaringType=4, flags=0x1811)
        self.methods = [self.methods[0], initializer]

    def descriptor(self, index):
        return (0, 0x150000) if index == 4 else super().descriptor(index)

    def signature_kind(self, index):
        return self.closed if index == 4 else super().signature_kind(index)

    def is_ref(self, kind):
        return kind == self.closed or super().is_ref(kind)

    def type_name(self, kind):
        return "List_1_T4<Example_T0>" if kind == self.closed else super().type_name(kind)


def lift_open(layout, instructions, method):
    layout.elf.exception_tables = {}
    bindings = ScalarCallBindings(layout, open_closure=True)
    bindings.runtime = SimpleNamespace(role={ALLOCATE: "objectNew"}.get)
    code = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(instructions)]
    body = Lowerer(layout, 0, method, code, {}, (), bindings)
    return body, body.lower()


def test_closed_generic_allocation_names_its_open_class_initializer():
    from grea.recovery.code.arm64.open_closure import Boundary

    layout = GenericAllocationFixture()
    code = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", *EPILOGUE]
    lowerer, body = lift_open(layout, code, definition(result="object", inputs=()))
    assert body == ["global::GreaRecovered.Arm64.OpenCalls.ClassInit_T4();",
                    "var v1 = new List_1_T4<Example_T0>();", "return v1;"]
    boundary = Boundary(1, class_init=4)
    assert lowerer.open_specs == {boundary: ("void", ())}
    assert lowerer.call_bindings[0]["signatureTypeIndex"] == 4
    assert lowerer.call_bindings[0]["classInitBoundary"] == "ClassInit_T4"
    assert boundary.evidence() == {"methodIndex": 1, "classInit": 4}
    assert Boundary.from_evidence(boundary.evidence()) == boundary


def test_closed_generic_allocation_without_initializer_needs_no_boundary():
    code = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", *EPILOGUE]
    lowerer, body = lift_open(GenericAllocationFixture(cctor=False), code, definition(result="object", inputs=()))
    assert body == ["var v1 = new List_1_T4<Example_T0>();", "return v1;"]
    assert lowerer.open_specs == {}


def test_closed_generic_initializer_is_rejected_in_a_closed_product():
    code = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", *EPILOGUE]
    with pytest.raises(Gap, match="open class initializer"):
        lift(GenericAllocationFixture(), code, definition(result="object", inputs=()))


def initializer_fixture():
    layout = AllocationFixture(1)
    ctor = definition(0, ".cctor", result="void", inputs=())
    ctor.update(flags=0x1811, declaringType=0, parameterCount=0)
    layout.types[0]["methodCount"] = 1
    layout.methods[0] = ctor
    return layout, ctor


def test_allocation_runs_a_recovered_initializer_before_new():
    layout, ctor = initializer_fixture()
    code = [*PROLOGUE, *LOAD_SLOT, "bl #0x1100", *EPILOGUE]
    lowerer, body = lift(layout, code, definition(result=0, inputs=()))
    assert body == ["Example_T0.GreaClassInit.Run();", "var v1 = new Example_T0();", "return v1;"]
    assert lowerer.call_bindings[0]["initializer"] == ctor["index"]
    # Inside its own .cctor the runtime call returns at once: no holder call.
    lowerer, body = lift(layout, code, dict(ctor, returnTypeIndex=0))
    assert body[0] == "var v1 = new Example_T0();"


def test_holder_calls_the_generated_cctor(tmp_path):
    from grea.recovery.code.arm64.corpus import class_init_holder

    layout, ctor = initializer_fixture()
    assert class_init_holder(layout, 0) == [
        "        internal static class GreaClassInit",
        "        {",
        "            static GreaClassInit() { Example_T0._cctor_M0(); }",
        "            internal static void Run() { }",
        "        }",
    ]


def test_allocation_accepts_plain_concrete_ancestry_only():
    from grea.recovery.code.arm64.runtime_allocations import plain_object

    layout = AllocationFixture(1)
    layout.types = layout.types + [dict(genericContainerIndex=-1, flags=0, methodStart=0, methodCount=0)]
    layout.bits = layout.bits + [0]
    layout.assembly = {**layout.assembly, 4: "Example"}
    layout.names = {**layout.names, 4: ("Example", "Base")}
    parents = {0: 4, 4: "object"}
    layout.signature_registration = SimpleNamespace(parent=parents.get)
    base_is_ref = layout.is_ref
    layout.is_ref = lambda kind: kind == 4 or base_is_ref(kind)
    method = definition(result=0, inputs=())
    assert not plain_object(layout, 0, method)
    assert plain_object(layout, 0, method, inherited=True)
    layout.names[4] = ("System", "MulticastDelegate")
    layout.assembly[4] = "mscorlib"
    assert not plain_object(layout, 0, method, inherited=True)


def test_constant_index_writes_into_a_freshly_allocated_vector():
    layout = AllocationFixture(1, 2)
    layout.scalar = lambda kind: kind
    code = [*PROLOGUE, *LOAD_SLOT, "mov w1, #4", "bl #0x1300", "mov w8, #7", "str w8, [x0, #0x24]", *EPILOGUE]
    lowerer, body = lift(layout, code, definition(result=2, inputs=()))
    assert body == ["var v1 = new int[4];", "v1[(int)(1u)] = (int)(7u);", "return v1;"]
    assert "array-element-write" in lowerer.features
    code[-3] = "str w8, [x0, #0x30]"  # element 4 of 4
    with pytest.raises(Gap, match="outside its allocated length"):
        lift(layout, code, definition(result=2, inputs=()))


def test_own_initializer_stores_float_static_bits_from_a_w_register():
    layout, ctor = initializer_fixture()
    base_descriptor, base_kind = layout.descriptor, layout.kind
    layout.fields[0]["typeIndex"] = 3
    layout.descriptor = lambda index: (0, 0x000c0011) if index == 3 else base_descriptor(index)
    layout.kind = lambda index: "float" if index == 3 else base_kind(index)
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "mov w9, #0x3f800000", "str w9, [x8]", *EPILOGUE]
    lowerer, body = lift(layout, code, ctor)
    assert body == ["Example_T0.@__GreaStatic_0 = NativeFloat.FromBits((int)(1065353216u));", "return;"]
    assert "bitwise-field-transfer" in lowerer.features
