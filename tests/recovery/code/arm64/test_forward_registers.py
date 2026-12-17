"""Forward joins preserve only facts established on both incoming edges."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.branch_join import phi
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value, comparison, integer

from .test_branch_join import join
from .test_methods import definition
from .test_registered_fields import Hierarchy


def test_literal_join_keeps_a_fresh_identity_and_allows_null_checks():
    from .test_global_memory import Fixture, PROLOGUE, LOAD_SLOT, EPILOGUE

    ops = [*PROLOGUE, *LOAD_SLOT, "cbz x0, #0x1038", "mov x0, xzr", "mov x0, x0", *EPILOGUE]
    code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lower = Lowerer(Fixture(), 0, definition(inputs=(), result="string"), code, {}, ())
    lower.join_branches = True
    lower.graph_joins = True
    body = lower.lower()
    assert any("string " in line for line in body)
    literal = Value("string", '"a"', 64, literal_slot=16)
    merged, left, right = phi(lower, literal, Value("string", "other", 64), "result")
    assert (left, right) == ('"a"', "other") and merged.literal_slot < 0
    comparison(merged, integer(0, 64), "eq", 64, lower.layout)
    for other in (literal, Value("string", "other", 64)):
        with pytest.raises(Gap, match="string reference identity"):
            comparison(merged, other, "eq", 64, lower.layout)


def test_join_uses_proven_null_or_registered_common_parent():
    lower = Lowerer(Hierarchy(), 2, definition(), [], {}, ())
    a, b = Value(2, "leaf", 64, nonnull=True), Value(5, "other", 64, nonnull=True)
    merged, *_ = phi(lower, a, b, "result")
    assert merged.kind == 0 and merged.nonnull
    assert lower.receiver_bases == {2: 1, 1: 0, 5: 0}
    merged, left, right = phi(lower, a, Value(5, "other", 64, known_null=True), "result")
    assert merged.kind == 2 and not merged.nonnull and (left, right) == ("leaf", "null")
    assert phi(lower, a, Value("uint", "zero", 32, immediate=0, high_unknown=True), "x") is None
    assert phi(lower, a, integer(1, 64), "x") is None


def test_join_interface_requires_registered_edges_from_both_inputs():
    layout = Hierarchy()
    lower = Lowerer(layout, 2, definition(), [], {}, ())
    layout.types[6].update(fieldCount=0, methodStart=-1, methodCount=0)
    layout.types[5].update(parentTypeIndex=-1, interfacesCount=1)
    layout.signature_registration.interfaces = lambda owner: (6,)
    values = (Value(2, "leaf", 64), Value(5, "other", 64))
    assert phi(lower, *values, "x") is None
    layout.types[2]["interfacesCount"] = 1
    assert phi(lower, *values, "x")[0].kind == 6
    assert lower.declared_bases == {(5, 6), (2, 6)}


def test_join_mixed_word_widths_keeps_w_writes_and_rejects_unspecified_high_bits():
    ops = ["cbz w0, #0x1008", "mov x1, #3", "mov x0, x1", "ret"]
    join(ops, definition(inputs=("int", "int"), result="int"))
    with pytest.raises(Gap, match="unspecified high"):
        join(ops, definition(inputs=("int", "int"), result="long"))
    join(["mov w1, w1", "cbz w0, #0x100c", *ops[1:]], definition(inputs=("int", "int"), result="long"))


def test_registered_type_snapshot_binds_only_the_paired_virtual_entry():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.type_dispatch import runtime_entry
    from .test_global_memory import Fixture, PROLOGUE, LOAD_SLOT, EPILOGUE

    layout = Fixture(2, 2)
    layout.types[1] = dict(genericContainerIndex=-1, flags=0x80)
    get = definition(0, "GetTypeFromHandle", result="SystemType", inputs=("TypeHandle",)) | {
        "declaringType": 1, "flags": 0x16, "parameterCount": 1,
    }
    slot = definition(1, "Describe", False, "string", ()) | {
        "declaringType": 1, "slot": 0, "flags": 0x440, "parameterCount": 0,
    }
    layout.methods = [get, slot]
    layout.method_address = lambda m: 0x1100 if m == get else 0
    layout.signature_registration = SimpleNamespace(virtual_method=lambda owner, index: slot)
    bindings = SimpleNamespace(open_closure=True, read_method_context=lambda *_: None)

    def run(pair):
        ops = [*PROLOGUE, *LOAD_SLOT, "mov x1, xzr", "bl #0x1100", "cbz x0, #0x104c", "ldr x8, [x0]",
               pair, "blr x9", *EPILOGUE, "svc #0"]
        code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
        lower = Lowerer(layout, 0, definition(inputs=(), result="string"), code, {0x1100: get}, (), bindings)
        return lower.lower()

    pair = "ldp x9, x1, [x8, #0x138]"
    assert any("FrameworkVirtualMethodDef_1(typeof(int))" in line for line in run(pair))
    with pytest.raises(Gap, match="context"):
        run("ldp x9, x2, [x8, #0x138]")
    call = dict(receiverType=1, method=1, slot=0)
    with pytest.raises(Gap, match="registered slot"):
        runtime_entry(layout, call | {"method": 0})
    with pytest.raises(Gap, match="RuntimeType ancestry"):
        runtime_entry(layout, call)
    slot["parameterCount"] = 1
    with pytest.raises(Gap, match="virtual signature"):
        run(pair)


def test_unused_argument_checks_every_table_successor_and_the_actual_entry_path():
    from .test_unused_arguments import proof, RET, ZERO

    code = [("cmp", "w0, #1"), ("b.hi", "#0x124"), ("adrp", "x9, #0x2000"),
            ("mov", "w8, w0"), ("add", "x9, x9, #0x10"), ("adr", "x10, #0x124"),
            ("ldrb", "w11, [x9, x8]"), ("add", "x10, x10, x11, lsl #2"), ("br", "x10"),
            ZERO, RET, ("str", "w1, [sp]"), RET]

    def unused(ins, delta=1):
        check = proof(ins)
        check.layout.elf.scalar_data = lambda address, size: {0x2010: 0, 0x2011: delta}.get(address)
        return check.proven(0x100, 1)

    assert unused(code)
    assert not unused(code, 2)
    assert not unused(code, None)
    assert not unused([*code[:3], ("mov", "x8, x0"), *code[4:]])
    assert not unused([*code[:1], ("b.hi", "#0x108"), *code[2:]])
    assert not unused([*code[:9], ("str", "x1, [sp]"), *code[10:]])


def test_boolean_byte_requires_a_bound_on_each_path_and_a_valid_mask():
    from .test_methods import lower

    for kind in ("int", "byte"):
        args = definition(result="bool", inputs=(kind,))
        prefix = ["uxtb w0, w0"] if kind == "byte" else []
        yes = [*prefix, "cmp w0, #1", f"b.ne #{0x100c + 4*len(prefix):#x}", "ret", "mov w0, #0", "ret"]
        lower(yes, method=args)
        with pytest.raises(Gap, match="boolean"):
            lower([s.replace("#1", "#2") for s in yes], method=args)
    condition = ["cmp w0, #1", "cset w1, eq"]
    lower([*condition, "ands w0, w0, w1", "ret"], method=definition(result="bool"))
    with pytest.raises(Gap, match="boolean"):
        lower([*condition, "ands w0, w0, w1, lsl #1", "ret"], method=definition(result="bool"))


def test_boolean_byte_at_zero_edge_and_partial_select():
    from .test_methods import lower

    args = definition(result="bool", inputs=("long",))
    lower(["cbz x0, #0x1008", "mov w0, #1", "ret"], method=args)
    with pytest.raises(Gap, match="boolean"):
        lower(["cbnz x0, #0x1008", "mov w0, #1", "ret"], method=args)
    ops = ["cmp w0, #1", "csel w0, w1, wzr, eq", "ret"]
    lower(ops, method=definition(inputs=("int", "bool"), result="bool"))
    with pytest.raises(Gap, match="boolean"):
        lower(ops, method=definition(inputs=("int", "byte"), result="bool"))
    with pytest.raises(Gap, match="extension"):
        lower(ops, method=definition(inputs=("int", "bool"), result="int"))


def test_select_method_spec_checks_both_contexts_at_the_same_call():
    from .test_metadata_tables import indexed_caller

    def run(change=None, setup="mov w12, #1"):
        original = indexed_caller(change)
        tail = ["adrp x8, #0x2000", "ldr x9, [x8]", "ldr x10, [x8, #8]", "csel x8, x9, x10, eq",
                "ldr x2, [x8]", setup, "b #0x1100"]
        code = original.code[:19] + [(0x104c + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(tail)]
        lower = Lowerer(original.layout, 0, original.method, code, {}, (), original.bindings)
        body = lower.lower()
        return lower, body

    lower, body = run()
    assert {call["methodSpec"] for call in lower.call_bindings} == {0, 1}
    assert len({call["pc"] for call in lower.call_bindings}) == 1
    assert any("MethodSpec_0(" in line for line in body) and any("MethodSpec_1(" in line for line in body)
    with pytest.raises(Gap):
        run("unpublished")
    with pytest.raises(Gap, match="MethodSpec consumer"):
        run(setup="mov w2, #1")


def test_join_of_string_slot_addresses_delays_the_dereference():
    from .test_global_memory import Fixture, PROLOGUE, EPILOGUE, SLOT, GOT

    layout = Fixture()
    layout.elf.relocations[GOT + 8] = SLOT + 8
    struct.pack_into("<Q", layout.elf.data, SLOT + 8, 5 << 29 | 1)
    guard = [*PROLOGUE[:3], "tbnz w8, #0, #0x1030", *PROLOGUE[4:7],
             "adrp x0, #0x3000", "ldr x0, [x0, #8]", "bl #0x1080", *PROLOGUE[7:]]

    def run(prologue, load):
        pc = 0x1000 + 4*len(prologue)
        ops = [*prologue, "adrp x9, #0x3000", "ldr x10, [x9]", "cmp xzr, xzr",
               f"b.eq #{pc+20:#x}", "ldr x10, [x9, #8]", load, *EPILOGUE]
        code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
        lower = Lowerer(layout, 0, definition(inputs=(), result="string"), code, {}, ())
        lower.join_branches = True
        return lower.lower()

    assert any("?" in line for line in run(guard, "ldr x0, [x10]"))
    with pytest.raises(Gap):
        run(PROLOGUE, "ldr x0, [x10]")
    with pytest.raises(Gap):
        run(guard, "ldr w0, [x10]")


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_bounded_boolean_matches_native_on_both_branches(tmp_path):
    from grea.recovery.code.arm64.behavior import verify
    from grea.recovery.code.arm64.corpus import recover
    from grea.recovery.io import sha
    from .test_android_pipeline import elf_fixture, make_run, metadata_fixture

    binary = bytearray(elf_fixture())
    struct.pack_into("<I", binary, 0x2428, 2 << 16)
    # mov w0,w1; cmp w0,#1; b.eq +8; mov w0,wzr; ret
    struct.pack_into("<5I", binary, 0x1100, 0x2a0103e0, 0x7100041f, 0x54000040, 0x2a1f03e0, 0xd65f03c0)
    request, _ = make_run(tmp_path, binary)
    raw = bytearray(metadata_fixture())
    table = struct.unpack_from("<I", raw, 8 + 5 * 8)[0]
    struct.pack_into("<i", raw, table + 8, 1)
    (tmp_path / "metadata.dat").write_bytes(raw)
    manifest = json.loads(request.read_text())
    manifest["metadata"]["sha256"] = sha(raw)
    manifest["methodIndices"] = [0]
    request.write_text(json.dumps(manifest))
    pin = sha(request.read_bytes())
    run = tmp_path / "run"
    assert recover(request, pin, run)["generatedMethods"] == 1
    steps = [dict(method=0, receiver="self", args=[arg]) for arg in ("0", "1", "2", "ffffffff")]
    suite = tmp_path / "suite.json"
    seq = dict(objects={"self": dict(typeIndex=0, fields={})}, steps=steps)
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[seq])))
    result = verify(request, pin, run, tmp_path / "check", suite=suite, expected_suite=sha(suite.read_bytes()))
    assert result["status"] == "matched", result
