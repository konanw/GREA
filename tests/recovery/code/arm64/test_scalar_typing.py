"""Only the bits consumed by a scalar instruction require an ABI proof."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.io import sha
from .test_android_pipeline import elf_fixture, make_run
from .test_methods import definition, lower


@pytest.mark.parametrize("op,kind,bit", [("tbz", "bool", 0), ("tbnz", "sbyte", 7), ("tbz", "short", 15)])
def test_branch_reads_only_the_tested_bit(op, kind, bit):
    method = definition(inputs=(kind,))
    _, body = lower([f"{op} w0, #{bit}, #0x100c", "mov w0, #1", "ret", "mov w0, wzr", "ret"], method=method)
    assert f"& {1 << bit}u" in body[0]
    with pytest.raises(Gap, match="argument extension"):
        lower([f"{op} w0, #16, #0x1008", "ret", "ret"], method=definition(inputs=(kind,), result="void"))
    with pytest.raises(Gap, match="argument extension"):
        lower([f"{op} w0, #{bit}, #0x1008", "ret", "ret"], method=method)


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("words", [
    # tbz w1, #7, +12; mov w0, #1; ret; mov w0, #0; ret
    (0x36380061, 0x52800020, 0xd65f03c0, 0x52800000, 0xd65f03c0),
    # and x0, x1, #0xffffffff; ret (only the low byte is returned)
    (0x92407c20, 0xd65f03c0, 0xd503201f, 0xd503201f, 0xd503201f),
    # mvn w8, w1; and w0, w8, #1; ret
    (0x2a2103e8, 0x12000100, 0xd65f03c0, 0xd503201f, 0xd503201f),
])
def test_byte_operations_match_native(tmp_path, words):
    binary = bytearray(elf_fixture())
    struct.pack_into("<I", binary, 0x2418, 5 << 16)  # unsigned byte
    struct.pack_into("<5I", binary, 0x1100, *words)
    request, pin = make_run(tmp_path, binary)
    run = tmp_path / "run"
    recover(request, pin, run)
    spec = tmp_path / "suite.json"
    steps = [dict(method=0, receiver="self", args=[arg]) for arg in ("0", "7f", "80", "ff")]
    sequence = dict(objects={"self": dict(typeIndex=0, fields={})}, steps=steps)
    spec.write_text(json.dumps(dict(schemaVersion=1, sequences=[sequence])))
    result = verify(request, pin, run, tmp_path / "check", suite=spec, expected_suite=sha(spec.read_bytes()))
    assert result["status"] == "matched", result


def test_only_exact_declared_interfaces_and_generic_bases_are_projected(tmp_path):
    from grea.recovery.code.arm64.corpus import render
    from grea.recovery.code.arm64.layout import ClosedReference
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    layout.types[2]["interfacesCount"] = 1
    layout.types[6].update(fieldCount=0, methodStart=-1, methodCount=0, genericContainerIndex=1)
    layout.signature_registration.interfaces = lambda owner: (ClosedReference(6, (2,)),)
    lifter, body = lower_static(layout, ClosedReference(6, (2,)), (2,))
    assert body == ["return ((IShape_T6<Leaf_T2>)(@arg));"]
    with pytest.raises(Gap, match="unproven managed reference"):
        lower_static(layout, ClosedReference(6, (1,)), (2,))
    layout.types[6]["fieldCount"] = 1
    with pytest.raises(Gap, match="unproven managed reference"):
        lower_static(layout, ClosedReference(6, (2,)), (2,))
    layout.types[6]["fieldCount"] = 0
    layout.types[3]["parentTypeIndex"] = 7
    layout.types[5]["genericContainerIndex"] = 2
    layout.signature_registration.generic_type = lambda index, context: ClosedReference(5, context.arguments)
    derived = ClosedReference(3, (2,))
    generic, _ = lower_static(layout, ClosedReference(5, (2,)), (derived,))
    with pytest.raises(Gap, match="unproven managed reference"):
        lower_static(layout, ClosedReference(5, (1,)), (derived,))
    render(layout, {}, set(), set(), set(), tmp_path, receiver_bases={2: 1},
           declared_bases=lifter.declared_bases | generic.declared_bases)
    source = tmp_path / "Sources/Fixture"
    assert "class Leaf_T2 : Middle_T1, IShape_T6<Leaf_T2>" in (source / "Leaf_T2.cs").read_text()
    assert "interface IShape_T6<T0>" in (source / "IShape_T6.cs").read_text()
    assert "class Generic_T3<T0> : Sibling_T5<T0>" in (source / "Generic_T3.cs").read_text()
    # Receiver evidence and a declared base may name the same class edge.
    again = tmp_path / "again"
    render(layout, {}, set(), set(), set(), again, receiver_bases={2: 1},
           declared_bases=lifter.declared_bases | {(2, 1)})
    assert "class Leaf_T2 : Middle_T1, IShape_T6<Leaf_T2>" in (again / "Sources/Fixture/Leaf_T2.cs").read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_interface_return_preserves_null_and_object_identity(tmp_path):
    from .test_android_pipeline import metadata_fixture

    request, _ = make_run(tmp_path)
    raw = bytearray(metadata_fixture())
    binary = bytearray(elf_fixture())

    def table(index):
        return struct.unpack_from("<I", raw, 8 + index * 8)[0]

    # Identity(Counter) returns its argument via an abstract interface.
    struct.pack_into("<Q", binary, 0x2230, 3)
    struct.pack_into("<Q", binary, 0x2350, 0x6440)
    struct.pack_into("<2Q", binary, 0x2250, 2, 0x6460)
    struct.pack_into("<2Q", binary, 0x2260, 2, 0x6470)
    struct.pack_into("<4Q", binary, 0x2460, 0x6370, 0, 0x6430, 0)
    struct.pack_into("<QI", binary, 0x2420, 1, 0x12 << 16)
    struct.pack_into("<QI", binary, 0x2440, 0, 0x12 << 16)
    struct.pack_into("<I", raw, table(10) + 12 + 8, 2)
    struct.pack_into("<I", raw, table(20) + 12, 2)
    owner = raw[table(19):table(19) + 88]
    struct.pack_into("<i", owner, 52, 0)
    struct.pack_into("<H", owner, 76, 1)
    interface = struct.pack("<IIiiiiiIiiiiiiiiHHHHHHHHII", raw.index(b"Identity\0") - table(2),
                            0, 1, -1, -1, -1, -1, 0xa0, -1, -1, -1, -1, -1, -1, -1, -1,
                            0, 0, 0, 0, 0, 0, 0, 0, 0, 0x02000002)
    struct.pack_into("<II", raw, 8 + 16 * 8, len(raw), 4)
    raw.extend(struct.pack("<i", 1))
    struct.pack_into("<II", raw, 8 + 19 * 8, len(raw), 176)
    raw.extend(owner + interface)
    spec = json.loads(request.read_text())
    for key, data in (("metadata", raw), ("binary", binary)):
        (request.parent / spec[key]["path"]).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    run = tmp_path / "run"
    recover(request, pin, run)
    suite = tmp_path / "suite.json"
    steps = [dict(method=1, args=[value]) for value in (None, {"object": "item"})]
    sequence = dict(objects={"item": dict(typeIndex=0, fields={})}, steps=steps)
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True, sequences=[sequence])))
    result = verify(request, pin, run, tmp_path / "check", suite=suite, expected_suite=sha(suite.read_bytes()))
    assert result["status"] == "matched", result


def test_full_pointer_zero_proves_only_the_null_arm_and_same_snapshot():
    method = definition(inputs=(0,), result="bool")
    _, body = lower(["cbz x0, #0x1008", "mov w0, #1", "ret"], method=method)
    assert "    return false;" in body
    _, body = lower(["cmp x0, #0", "b.ne #0x100c", "ret", "mov w0, #1", "ret"], method=method)
    assert "return false;" in body
    for ops in (["cbnz x0, #0x1008", "mov w0, wzr", "ret"],
                ["cmp x0, #0", "mov x0, x1", "b.eq #0x1010", "mov w0, #1", "ret"],
                ["cbz w0, #0x1008", "mov w0, #1", "ret"]):
        with pytest.raises(Gap, match="non-integer ABI"):
            lower(ops, method=definition(inputs=(0, 0), result="bool"))


def test_reference_select_allows_null_but_not_an_integer_address():
    method = definition(inputs=(0, "long"), result=0)
    _, body = lower(["cmp x1, #0", "csel x0, x0, xzr, ne", "ret"], method=method)
    assert "? @p0 : null" in body[-1]
    with pytest.raises(Gap, match="non-integer ABI"):
        lower(["cmp x1, #0", "csel x0, x0, x1, ne", "ret"], method=method)


def test_ancestry_substitutes_closed_parent_and_rejects_siblings():
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    layout.types[3]["parentTypeIndex"] = 8
    layout.signature_registration.generic_type = lambda index, context: 1
    lifter, _ = lower_static(layout, 0, (4,))
    assert lifter.declared_bases == {(3, 1)}
    assert lifter.receiver_bases[1] == 0
    with pytest.raises(Gap, match="unproven managed reference"):
        lower_static(layout, 5, (4,))


@pytest.mark.parametrize("op", ["and", "orr", "eor"])
def test_logical_boolean_proof_requires_a_one_bit_result(op):
    ops = ["cmp w0, #1", "cset w8, eq", "cset w9, gt", f"{op} w0, w8, w9", "ret"]
    _, body = lower(ops, method=definition(result="bool"))
    assert "!= 0" in body[-1]
    with pytest.raises(Gap, match="unproven boolean"):
        lower([f"{op} w0, w0, #3", "ret"], method=definition(result="bool"))


def test_bitfield_and_partial_arithmetic_only_expose_defined_bits():
    _, body = lower(["ubfx w0, w0, #7, #1", "ret"], method=definition(inputs=("byte",), result="bool"))
    assert "!= 0" in body[-1]
    for instruction in ("mvn w0, w0", "eor w0, w0, #1", "sub w0, w0, #1", "bic w0, w0, w0", "orn w0, w0, w0"):
        method = definition(inputs=("bool",))
        lower([instruction, "and w0, w0, #1", "ret"], method=method)
        with pytest.raises(Gap, match="argument extension"):
            lower([instruction, "add w0, w0, #1", "ret"], method=method)
        with pytest.raises(Gap, match="argument extension"):
            lower([instruction, "cbz w0, #0x100c", "ret", "ret"], method=definition(inputs=("bool",), result="void"))
    with pytest.raises(Gap, match="unproven boolean"):
        lower(["ubfx w0, w0, #6, #2", "ret"], method=definition(result="bool"))


def test_high_word_is_dead_only_under_a_covering_mask_or_shift():
    method = definition(inputs=("int",), result="ulong")
    for op in ("and x0, x0, #0xffff", "lsl x0, x0, #32", "orr x0, xzr, x0, lsl #32"):
        lower([op, "ret"], method=method)
    for op in ("and x0, x0, #0x1ffffffff", "lsl x0, x0, #31", "orr x0, xzr, x0, lsl #31"):
        with pytest.raises(Gap, match="high bits"):
            lower([op, "ret"], method=method)


def test_conditional_string_slots_require_both_initializations_and_keep_identity():
    from .test_global_memory import EPILOGUE, Fixture, GOT, PROLOGUE, SLOT, lift

    layout = Fixture()
    layout.elf.relocations[GOT + 8] = SLOT + 8
    struct.pack_into("<Q", layout.elf.data, SLOT + 8, 5 << 29 | 1)
    guard = [*PROLOGUE[:3], "tbnz w8, #0, #0x1030", *PROLOGUE[4:7],
             "adrp x0, #0x3000", "ldr x0, [x0, #8]", "bl #0x1080", *PROLOGUE[7:]]
    slots = ["adrp x9, #0x3000", "ldr x10, [x9]", "ldr x11, [x9, #8]", "cmp xzr, xzr"]
    select = ["csel x8, x10, x11, ne", "ldr x0, [x8]"]
    lowerer, body = lift(layout, [*guard, *slots, *select, *EPILOGUE], "string")
    assert "conditional-string-slot" in lowerer.features
    assert "?" in body[0] and "return v1;" in body
    with pytest.raises(Gap, match="unproven conditional"):
        lift(layout, [*PROLOGUE, *slots, *select, *EPILOGUE], "string")
    with pytest.raises(Gap, match="slot consumer"):
        lift(layout, [*guard, *slots, select[0], "ldr w0, [x8]", *EPILOGUE], "int")
    loads = ["ldr x10, [x10]", "ldr x11, [x11]", "csel x0, x10, x11, eq"]
    _, body = lift(layout, [*guard, *slots, *loads, *EPILOGUE], "string")
    assert "?" in body[0]
    with pytest.raises(Gap, match="string reference identity"):
        lift(layout, [*guard, *slots, *loads, "cmp x0, x10", "cset w0, eq", *EPILOGUE], "bool")


def test_conditional_word_preserves_only_intersection_of_defined_bits():
    ops = ["cmp w2, #0", "csel w0, w0, w1, eq", "ret"]
    inputs = ("char", "byte", "int")
    lower(ops, method=definition(inputs=inputs, result="byte"))
    with pytest.raises(Gap, match="argument extension"):
        lower(ops, method=definition(inputs=inputs, result="char"))


def test_vector_spelling_does_not_change_rank_or_element_type():
    from grea.recovery.code.arm64.layout import ReferenceVector
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    lifter, _ = lower_static(layout, ReferenceVector("string"), ("string[]",))
    assert "equivalent-vector-signature" in lifter.features
    for target in (ReferenceVector("int"), ReferenceVector("string", 2)):
        with pytest.raises(Gap, match="unproven managed reference"):
            lower_static(layout, target, ("string[]",))


def test_vector_covariance_requires_reference_elements_and_a_declared_path():
    from grea.recovery.code.arm64.layout import ReferenceVector
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    lift, body = lower_static(layout, ReferenceVector(0), (ReferenceVector(2),))
    assert lift.receiver_bases == {2: 1, 1: 0}
    assert body == ["return ((Base_T0[])(@arg));"]
    lift, _ = lower_static(layout, ReferenceVector("object"), ("string[]",))
    assert "covariant-vector-conversion" in lift.features
    for source, target in [(0, 2), (2, 5), ("byte", "object"), ("int", "uint")]:
        with pytest.raises(Gap, match="unproven managed reference"):
            lower_static(layout, ReferenceVector(target), (ReferenceVector(source),))


def test_vector_test_does_not_narrow_the_source_or_another_array_type():
    from grea.recovery.code.arm64.layout import ReferenceVector
    from grea.recovery.code.arm64.lowering import Value
    from .test_registered_fields import Hierarchy, lower_static

    lift, _ = lower_static(Hierarchy(), "object", ("object",))
    selected = Value("object", "result", 64, tested_vector=ReferenceVector("byte"))
    assert lift.convert(selected, "byte[]") == "((byte[])(result))"
    for value, target in [(Value("object", "source", 64), "byte[]"),
                          (selected, "int[]"), (selected, ReferenceVector("byte", 2))]:
        with pytest.raises(Gap, match="unproven managed reference"):
            lift.convert(value, target)


@pytest.mark.parametrize("source,extend", [
    ("ldrsw x8, [x0, #16]", "nop"),
    ("ldr w8, [x0, #16]", "sxtw x8, w8"),
    ("ldr w8, [x0, #16]", "nop"),
    ("mov w8, w2", "nop"),
])
def test_array_index_requires_both_a_bound_and_an_exact_word_extension(source, extend):
    from grea.recovery.code.arm64.layout import ReferenceVector
    from grea.recovery.code.arm64.lowering import Lowerer
    from .test_nonnull import evidence

    layout, proof = evidence({}, {})
    method = definition(static=False, inputs=(ReferenceVector("uint"), "uint"), result="void")

    def lift(check, extension):
        ops = ["cbz x1, #0x1020", source, "ldr w9, [x1, #0x18]",
               "cmp w2, w9" if source.startswith("mov") else "cmp w8, w9", check,
               extension, "add x10, x1, x8, lsl #2", "ldr w0, [x10, #0x20]", "ret"]
        code = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
        return Lowerer(layout, 0, method, code, {}, (), receivers=proof).lower()

    assert " = @p0[" in "\n".join(lift("b.hs #0x1020", extend))
    with pytest.raises(Gap):
        lift("b.ge #0x1020", extend)
    with pytest.raises(Gap):
        lift("b.hs #0x1020", "add w8, w8, #1")


def test_metadata_byte_zero_test_needs_a_proven_initializer_and_matching_store():
    from .test_global_memory import EPILOGUE, Fixture, LOAD_SLOT, PROLOGUE, lift

    code = [*PROLOGUE, *LOAD_SLOT, *EPILOGUE]
    code[3] = "cbnz w8, #0x1024"
    assert "metadata-init-guard" in lift(Fixture(), code, "string")[0].features
    for index, instruction in [(6, "bl #0x1100"), (8, "strb w8, [x19, #0x21]"), (7, "mov w8, #2")]:
        with pytest.raises(Gap):
            lift(Fixture(), [*code[:index], instruction, *code[index+1:]], "string")
    with pytest.raises(Gap):
        lower(["cbnz w0, #0x1008", "ret", "ret"], method=definition(inputs=("object",), result="void"))


def test_extended_word_uses_the_matching_comparison_and_exact_header():
    from .test_array_elements import lift

    code = ["cbz x0, #0x1024", "ldr w8, [x0, #0x18]", "ldr w9, [x0, #0x18]",
            "sub w8, w8, #1", "sxtw x10, w8", "cmp w8, w9", "b.hs #0x1024",
            "add x11, x0, x10, lsl #2", "ldr w0, [x11, #0x20]", "ret"]
    assert "array-element-read" in lift(code)[0].features
    for index, change in [(4, "sxtw x10, w9"), (5, "cmp w9, w8"), (6, "b.ge #0x1024")]:
        with pytest.raises(Gap):
            lift([*code[:index], change, *code[index+1:]])
    code = ["cbz x0, #0x1020", "ldr w9, [x0, #0x18]", "mov x8, #1", "cmp x8, x9", "b.hs #0x1020",
            "add x10, x0, x8, lsl #2", "add x10, x10, #0x20", "str wzr, [x10]", "ret"]
    assert "split-array-element-address" in lift(code)[0].features
    with pytest.raises(Gap, match="outside its element"):
        lift([*code[:7], "str wzr, [x10, #4]", "ret"])
    with pytest.raises(Gap):
        lift([*code[:2], "mov x8, #0x100000001", "cmp w8, w9", *code[4:]])


def test_x_copy_keeps_incoming_high_bits_unknown_until_use():
    method = definition(inputs=("int",))
    target = definition(2, inputs=("int",))
    lower(["mov x8, x0", "mov x0, x8", "b #0x2000"], method=method, targets={0x2000: target})
    with pytest.raises(Gap, match="high bits"):
        lower(["mov x8, x0", "mov x0, x8", "b #0x2000"], method=method,
              targets={0x2000: definition(2, inputs=("long",))})
    with pytest.raises(Gap, match="high bits"):
        lower(["cbnz w0, #0x1008", "ret", "mov x0, xzr", "ret"],
              method=definition(inputs=("int",), result="long"))


def test_boolean_consumers_require_a_canonical_byte():
    method = definition(inputs=("int",), result="bool")
    lower(["cbz w0, #0x1008", "mov w0, #1", "ret"], method=method)
    lower(["mov w0, #0x101", "ret"], method=method)
    with pytest.raises(Gap, match="boolean"):
        lower(["mov w0, #0x102", "ret"], method=method)
    with pytest.raises(Gap, match="boolean"):
        lower(["cbnz w0, #0x1008", "mov w0, #1", "ret"], method=method)
    ops = ["sub sp, sp, #16", "strb w0, [sp]", "ldrb w0, [sp]", "add sp, sp, #16", "ret"]
    lower(ops, method=definition(inputs=("bool",), result="bool"))
    with pytest.raises(Gap, match="boolean"):
        lower(ops, method=method)


def test_reverse_halfword_must_discard_the_undefined_bytes():
    method = definition(inputs=("short",))
    lower(["rev w8, w0", "lsr w0, w8, #16", "ret"], method=method)
    with pytest.raises(Gap, match="argument extension"):
        lower(["rev w8, w0", "lsr w0, w8, #15", "ret"], method=method)
    with pytest.raises(Gap, match="unbound register"):
        lower(["rev w8, w0", "lsr w0, w8, #16", "mov w0, w8", "ret"], method=method)


def test_float_lane_requires_a_defining_write_for_each_source():
    method = definition(inputs=("double", "float"), result="double")
    _, body = lower(["fmul v0.2s, v0.2s, v1.s[0]", "ret"], method=method)
    assert sum("NativeFloat.Multiply" in line for line in body) == 2
    for operand in ("v1.s[1]", "v0.s[2]", "v1.2s"):
        with pytest.raises(Gap, match="SIMD lane"):
            lower([f"fmul v0.2s, v0.2s, {operand}", "ret"], method=method)
    with pytest.raises(Gap, match="invalid vector"):
        lower(["fmov v0.4s, #1.01", "ret"], method=method)


def test_interface_parent_requires_a_direct_closed_edge_and_no_cycle(tmp_path):
    from grea.recovery.code.arm64.corpus import render
    from grea.recovery.code.arm64.layout import ClosedReference
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    for tid in (3, 6):
        layout.types[tid].update(flags=0x20, fieldCount=0, methodStart=-1, methodCount=0)
    layout.types[3]["interfacesCount"] = 1
    layout.signature_registration.interfaces = lambda owner: (6,)
    source = ClosedReference(3, (2,))
    lifter, body = lower_static(layout, 6, (source,))
    assert "return ((IShape_T6)(@arg));" in body
    render(layout, {}, set(), set(), set(), tmp_path, declared_bases=lifter.declared_bases)
    assert "interface Generic_T3<T0> : IShape_T6" in (tmp_path / "Sources/Fixture/Generic_T3.cs").read_text()
    layout.types[6]["interfacesCount"] = 1
    layout.signature_registration.interfaces = lambda owner: (source,) if owner == 6 else (6,)
    with pytest.raises(Gap, match="unproven managed reference"):
        lower_static(layout, 6, (source,))
    layout.types[6]["interfacesCount"] = 0
    layout.types[3]["fieldCount"] = 1
    with pytest.raises(Gap, match="unproven managed reference"):
        lower_static(layout, 6, (source,))


def test_nested_vector_spelling_preserves_all_closed_arguments():
    from grea.recovery.code.arm64.layout import ClosedReference, ReferenceVector
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    def nested(element):
        return ClosedReference(3, (ClosedReference(3, (element,)),))

    source = nested(ReferenceVector("int"))
    lifter, body = lower_static(layout, nested("int[]"), (source,))
    assert body == ["return @arg;"] and "equivalent-vector-signature" in lifter.features
    for target in (nested("uint[]"), nested(ReferenceVector("int", 2)), ClosedReference(3, ("int[]",))):
        with pytest.raises(Gap, match="unproven managed reference"):
            lower_static(layout, target, (source,))


def test_partial_high_word_requires_a_complete_mask_or_a_shift_count():
    method = definition(inputs=("int",), result="ulong")
    for op in ("and x0, x0, #0xffffffff", "orr x0, x0, #0xffffffff00000000"):
        lower([op, "ret"], method=method)
    with pytest.raises(Gap, match="high bits"):
        lower(["orr x0, x0, #0xfffffffe00000000", "ret"], method=method)
    with pytest.raises(Gap, match="argument extension"):
        lower(["and x0, x0, #0xffffffff", "ret"], method=definition(inputs=("byte",), result="ulong"))
    for op in ("lsr", "lsl", "asr", "ror"):
        lower([f"{op} x0, x0, x1", "ret"], method=definition(inputs=("long", "byte"), result="long"))
        with pytest.raises(Gap, match="high bits"):
            lower([f"{op} x0, x0, x1", "ret"], method=definition(inputs=("int", "long"), result="long"))


def test_partial_boolean_test_needs_a_defined_masking_operand():
    method = definition(inputs=("bool", "bool"))
    ops = ["tst w0, w1", "cset w0, ne", "ret"]
    lower(["and w1, w1, #1", *ops], method=method)
    lower(["and w0, w0, #1", *ops], method=method)
    with pytest.raises(Gap, match="argument extension"):
        lower(ops, method=method)


def test_inserting_lane_one_does_not_define_the_upper_word():
    method = definition(inputs=("float", "float"), result="uint")
    with pytest.raises(Gap, match="unproven single-precision"):
        lower(["mov v0.s[1], v1.s[0]", "mov w0, v0.s[3]", "ret"], method=method)
    with pytest.raises(Gap, match="unproven single-precision"):
        lower(["mov v0.s[1], v1.s[1]", "ret"], method=method)


def test_two_zero_x_operands_preserve_null_for_a_reference_return():
    method = definition(inputs=("long",), result=0)
    ops = ["cmp x0, #1", "mov x8, xzr", "csel x0, x8, xzr, eq", "ret"]
    assert lower(ops, method=method)[1][-1] == "return null;"
    with pytest.raises(Gap, match="unproven managed reference conversion"):
        lower([ops[0], "mov x8, #1", *ops[2:]], method=method)


def test_low_word_mask_can_forward_only_the_declared_byte():
    ops = ["and x0, x0, #0xffffffff", "ret"]
    for kind in ("byte", "bool", "sbyte", "ushort"):
        lower(ops, method=definition(inputs=(kind,), result=kind))
        with pytest.raises(Gap, match="argument extension"):
            lower(ops, method=definition(inputs=(kind,), result="int"))
    with pytest.raises(Gap, match="boolean"):
        lower(ops, method=definition(inputs=("byte",), result="bool"))


def test_bit_clear_and_mask_preserve_canonical_left_byte():
    method = definition(inputs=("bool", "int"), result="bool")
    for op in ("bic", "and"):
        lower([f"{op} w0, w0, w1", "ret"], method=method)
        lower(["cmp w1, #0", "cset w0, ne", f"{op} w0, w0, w1", "ret"], method=method)
    with pytest.raises(Gap, match="boolean"):
        lower(["bic w0, w1, w0", "ret"], method=method)
    with pytest.raises(Gap, match="boolean"):
        lower(["orr w0, w0, w1", "ret"], method=method)


def test_packed_boolean_bytes_survive_mask_without_collapsing_other_fields():
    from grea.recovery.code.arm64.lowering import Value, integer
    from grea.recovery.code.arm64.scalar_instructions import masked_immediate, partial_word

    for low in (16, 32):
        packed = Value("ulong", "packed", 64, defined_low=low, boolean_bytes=0x101)
        result = masked_immediate("and", ("x0", "x0", "#0xffffffff"), {"g0": packed})
        assert result.boolean_bytes == 0x101 and result.covers(0xffff)
        assert result.covers(0xffffffff) == (low == 32)
        assert partial_word("and", packed, integer(0xffff, 64), 64).kind == "ulong"
