"""Framework projections keep the actual direct MethodDef as an open call."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_boundary import BoundaryCases, instrument
from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.open_closure import Boundary, shared_source

from .test_methods import definition
from .test_nonnull import ReceiverLayout


def framework_call(vector, *, guard=True, assembly="mscorlib", opened=True):
    layout = ReceiverLayout()
    layout.assembly = [assembly]
    layout.names = [("System", "Array" if vector else "String")]
    layout.elf = SimpleNamespace(offset=lambda address, size, **kw: address, exception_tables={})
    layout.method_address = lambda method: 0x2000
    if vector:
        target = definition(0, "Clear", True, "void", (0, "int", "int"))
        method = definition(result="void", inputs=(ReferenceVector("uint"), "int", "int"))
        code = [(0x1000, "b", "#0x2000")]
    else:
        target = definition(0, "IndexOf", False, "int", ("string",))
        method = definition(inputs=("string", "string"))
        code = [(0x1000, "cbz", "x0, #0x1008"), (0x1004, "b", "#0x2000"),
                (0x1008, "mov", "w0, wzr"), (0x100c, "ret", "")]
        if not guard:
            code = code[1:]
    layout.methods = [target]
    lower = Lowerer(layout, 0, method, code, {0x2000: target}, (), SimpleNamespace(open_closure=opened))
    return lower, lower.lower()


@pytest.mark.parametrize("vector, first", [(True, "global::System.Array"), (False, "string")])
def test_framework_receiver_has_a_distinct_rebindable_boundary(vector, first):
    lower, body = framework_call(vector)
    key = Boundary(0, framework=True)
    assert key == Boundary.from_evidence(key.evidence())
    assert key in lower.open_specs and not lower.dependencies
    assert any(f".{key.key}(@p0, @p1" in line for line in body)
    source, _ = shared_source(lower.layout, lower.open_specs)
    assert f"{key.key}({first} @arg0".encode() in source
    cases = BoundaryCases.__new__(BoundaryCases)
    cases.layout = lower.layout
    cases.asm = SimpleNamespace(layout=lower.layout)
    cases.cases = SimpleNamespace(layout=lower.layout, namespace="Test", operand_kind=lambda k: "ref:System.String", scalar=lambda k: k)
    signature = cases.signature(0, 0x2000, None, False, framework=True)
    assert signature["args"][0]["registers"] == ["x0"]
    assert signature["args"][0]["kind"] == ("ref:System.Array" if vector else "ref:System.String")
    assert b"BeginBoundary" in instrument({"source": source}, {key.key: signature})["source"]
    with pytest.raises(Gap, match="framework call identity"):
        cases.signature(0, 0x2010, None, False, framework=True)


@pytest.mark.parametrize("options", [dict(guard=False), dict(assembly="Other"), dict(opened=False)])
def test_framework_receiver_rejects_missing_evidence(options):
    with pytest.raises(Gap, match="unproven non-null call receiver"):
        framework_call(False, **options)


def test_scalar_boundary_projects_exact_writable_field_at_x0():
    from grea.recovery.code.arm64.layout import ByReference
    from .test_address_arguments import fixture

    layout, targets, _ = fixture()
    layout.assembly[8] = "mscorlib"
    layout.names[8] = ("System", "UInt32")
    layout.elf.exception_tables = {}
    layout.elf.offset = lambda address, size, **kw: address if kw else address - 0x200
    layout.method_address = lambda method: 0x1224
    target = targets[0x1224]
    bindings = SimpleNamespace(open_closure=True)
    method = definition(static=False, inputs=(), result="void")
    code = [(0x1000, "add", "x0, x0, #0x10"), (0x1004, "b", "#0x1224")]
    lower = Lowerer(layout, 0, method, code, targets, (), bindings)
    assert lower.lower() == [
        f"global::GreaRecovered.Arm64.OpenCalls.FrameworkMethodDef_{target['index']}(ref this.@Slot);",
        "return;",
    ]
    assert list(lower.open_specs.values()) == [("void", ((ByReference("uint", "ref"), "arg0"),))]
    layout.names[8] = ("System", "Int32")
    with pytest.raises(Gap, match="scalar value-type receiver"):
        Lowerer(layout, 0, method, code, targets, (), bindings).lower()


def test_string_boundary_accepts_registered_vector_arguments_and_results():
    from grea.recovery.code.arm64.framework_receivers import framework_signature

    lower, _ = framework_call(False)
    method = definition(0, "Split", False, ReferenceVector("string"), (ReferenceVector("char"), "int"))
    result, params = framework_signature(lower.layout, method, 0x2000)
    assert result == ReferenceVector("string")
    assert params[1][0] == ReferenceVector("char")
    method["inputs"] = (ReferenceVector("char", rank=2),)
    with pytest.raises(Gap, match="unsupported framework"):
        framework_signature(lower.layout, method, 0x2000)


def test_type_handle_projection_uses_the_registered_consumer_parameter():
    from .test_global_memory import Fixture, PROLOGUE, EPILOGUE, LOAD_SLOT, SLOT

    layout = Fixture(2, 2)
    layout.elf.offset = lambda address, size, **kw: address
    layout.elf.exception_tables = {}
    get = definition(0, "GetTypeFromHandle", result="SystemType", inputs=("TypeHandle",)) | {
        "declaringType": 1, "flags": 0x16, "parameterCount": 1,
    }
    consume = definition(1, "Use", result="int", inputs=("int", "SystemType"))
    layout.methods = [get, consume]
    layout.method_address = lambda method: 0x1100 if method == get else 0x1200
    ops = [*PROLOGUE, *LOAD_SLOT, "mov x1, xzr", "bl #0x1100", "mov x1, x0", "mov w0, #7",
           "bl #0x1200", *EPILOGUE]
    code = [(0x1000 + i * 4, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(inputs=()), code, {0x1100: get, 0x1200: consume}, (),
                    SimpleNamespace(open_closure=True, read_method_context=lambda *_: None))
    assert "FrameworkMethodDef_1((int)(7u), typeof(int))" in lower.lower()[0]
    assert lower.call_bindings[0]["metadataSlot"] == SLOT
    cases = BoundaryCases.__new__(BoundaryCases)
    cases.layout = layout
    cases.asm = SimpleNamespace(layout=layout)
    cases.cases = SimpleNamespace(layout=layout, namespace="Test", scalar=lambda k: k)
    signature = cases.signature(1, 0x1200, None, False, framework=True)
    assert signature["args"][1]["registers"] == ["x1"]
    assert signature["args"][1]["kind"] == "ref:System.Type"
    layout.assembly[1] = "Lookalike"
    with pytest.raises(Gap):
        cases.signature(1, 0x1200, None, False, framework=True)


def test_two_vectors_at_distinct_parameter_positions_preserve_identity():
    layout = ReceiverLayout()
    layout.assembly = ["Example", "mscorlib"]
    layout.names = [("Example", "Helper"), ("System", "Array")]
    layout.elf = SimpleNamespace(offset=lambda address, size, **kw: address, exception_tables={})
    layout.method_address = lambda method: 0x2000
    target = definition(0, "Copy", True, "void", (1, "int", 1))
    layout.methods = [target]

    def call(last):
        method = definition(result="void", inputs=(ReferenceVector("int"), "int", last))
        lower = Lowerer(layout, 0, method, [(0x1000, "b", "#0x2000")], {0x2000: target}, (),
                        SimpleNamespace(open_closure=True))
        return lower.lower()

    assert "FrameworkMethodDef_0(@p0, @p1, @p2)" in call(ReferenceVector("byte"))[0]
    with pytest.raises(Gap):
        call("object")
    with pytest.raises(Gap):
        call(ReferenceVector("int", 2))


def test_builtin_string_argument_needs_a_core_library_identity():
    layout = ReceiverLayout()
    layout.assembly = ["Example", "System.Private.CoreLib"]
    layout.names = [("Example", "Helper"), ("System", "String")]
    layout.elf = SimpleNamespace(offset=lambda address, size, **kw: address, exception_tables={})
    layout.method_address = lambda method: 0x2000
    target = definition(0, "Consume", inputs=(1,))
    layout.methods = [target]

    def call():
        lower = Lowerer(layout, 0, definition(inputs=("string",)), [(0x1000, "b", "#0x2000")],
                        {0x2000: target}, (), SimpleNamespace(open_closure=True))
        return lower.lower()

    assert "FrameworkMethodDef_0(@p0)" in call()[0]
    layout.assembly[1] = "Other"
    with pytest.raises(Gap):
        call()


def test_instance_array_boundary_requires_registered_live_vector_and_exact_entry():
    layout = ReceiverLayout()
    layout.assembly = ["mscorlib"]
    layout.names = [("System", "Array")]
    layout.elf = SimpleNamespace(offset=lambda address, size, **kw: address, exception_tables={})
    layout.method_address = lambda method: 0x2000
    target = definition(0, "Clone", False, "object", ())
    layout.methods = [target]

    def call(guard=True, kind=ReferenceVector("byte")):
        code = [(0x1000, "cbz", "x0, #0x1008"), (0x1004, "b", "#0x2000"),
                (0x1008, "mov", "x0, xzr"), (0x100c, "ret", "")]
        lower = Lowerer(layout, 0, definition(result="object", inputs=(kind,)),
                        code if guard else code[1:], {0x2000: target}, (), SimpleNamespace(open_closure=True))
        return lower, lower.lower()

    lower, body = call()
    key = Boundary(0, framework=True)
    assert any(f".{key.key}(@p0)" in line for line in body)
    assert lower.open_specs[key] == ("object", (("global::System.Array", "arg0"),))
    assert lower.call_bindings[-1]["target"] == 0x2000
    with pytest.raises(Gap):
        call(False)
    with pytest.raises(Gap):
        call(kind="object")
    layout.method_address = lambda method: 0x2004
    with pytest.raises(Gap):
        call()


def test_array_instance_requires_a_nonnull_vector_and_a_core_library_entry():
    layout = ReceiverLayout()
    layout.assembly = ["mscorlib"]
    layout.names = [("System", "Array")]
    layout.elf = SimpleNamespace(offset=lambda address, size, **kw: address, exception_tables={})
    layout.method_address = lambda method: 0x2000
    target = definition(0, "get_Rank", False, "int", ())
    layout.methods = [target]
    code = [(0x1000, "cbz", "x0, #0x1008"), (0x1004, "b", "#0x2000"),
            (0x1008, "mov", "w0, wzr"), (0x100c, "ret", "")]

    def project(kind, instructions):
        method = definition(inputs=(kind,))
        lower = Lowerer(layout, 0, method, instructions, {0x2000: target}, (), SimpleNamespace(open_closure=True))
        return lower, lower.lower()

    vector = ReferenceVector("int")
    lower, body = project(vector, code)
    assert "FrameworkMethodDef_0(@p0)" in "\n".join(body)
    key = Boundary(0, framework=True)
    assert lower.open_specs[key][1][0][0] == "global::System.Array"
    cases = BoundaryCases.__new__(BoundaryCases)
    cases.layout = layout
    cases.asm = SimpleNamespace(layout=layout)
    cases.cases = SimpleNamespace(layout=layout, namespace="Test", scalar=lambda k: k)
    signature = cases.signature(0, 0x2000, None, False, framework=True)
    assert signature["args"][0]["kind"] == "ref:System.Array"
    assert signature["args"][0]["registers"] == ["x0"]
    source, _ = shared_source(layout, lower.open_specs)
    assert b"BeginBoundary" in instrument({"source": source}, {key.key: signature})["source"]
    for kind, instructions in ((vector, code[1:]), ("object", code), (ReferenceVector("int", 2), code)):
        with pytest.raises(Gap):
            project(kind, instructions)
    layout.assembly[0] = "Lookalike"
    with pytest.raises(Gap):
        project(vector, code)


def test_framework_scalar_receiver_uses_writable_first_leaf_of_unboxed_this():
    from .test_address_arguments import fixture

    layout, targets, _ = fixture()
    layout.assembly[8] = "mscorlib"
    layout.names[8] = ("System", "UInt32")
    layout.elf.exception_tables = {}
    layout.elf.offset = lambda address, size, **kw: address if kw else address - 0x200
    layout.method_address = lambda method: 0x1224
    target = targets[0x1224]
    method = definition(static=False, inputs=(), result="void")
    code = [(0x1000, "b", "#0x1224")]
    bindings = SimpleNamespace(open_closure=True)
    lower = Lowerer(layout, 5, method, code, targets, (), bindings)
    assert lower.lower() == [
        f"global::GreaRecovered.Arm64.OpenCalls.FrameworkMethodDef_{target['index']}(ref this.@A);",
        "return;",
    ]
    assert layout.members[5][0] in lower.fields
    with pytest.raises(Gap, match="scalar value-type receiver"):
        Lowerer(layout, 1, method, code, targets, (), bindings).lower()
