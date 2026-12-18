"""Fail-closed lowering, ABI, field identity, control flow and call closure."""
from types import SimpleNamespace
import hashlib
import json

import pytest

from grea.recovery.code.arm64.corpus import closed_methods, recover, render
from grea.recovery.code.arm64.image import Image
from grea.recovery.code.arm64.layout import Field, Gap, method_name
from grea.recovery.code.arm64.lowering import Lowerer


class Layout:
    types = [{"genericContainerIndex": -1}]
    bits = [0]
    elf = SimpleNamespace(constant=lambda addr, n: 0x3f800000 if (addr, n) == (8192, 4) else None)

    def kind(self, idx):
        return idx

    signature_kind = kind

    def parameters(self, method, resolve=None):
        return [((resolve or self.kind)(k), "p"+str(i)) for i, k in enumerate(method["inputs"])]

    def is_ref(self, kind):
        return kind in (0, "string", "object")

    def payload(self, kind):
        return None

    def scalar(self, kind):
        return kind

    def type_name(self, kind):
        return "Example_T0" if kind == 0 else kind

    def field_map(self, owner):
        return {16: Field(0, 0, "first", "int", 16), 20: Field(1, 0, "second", "int", 20)}


def definition(idx=1, name="increment", static=True, result="int", inputs=("int",)):
    return dict(index=idx, name=name, flags=16 if static else 0, declaringType=0, genericContainerIndex=-1,
                returnTypeIndex=result, inputs=inputs)


def lower(ops, *, method=None, targets=None, noops=()):
    ins = [(0x1000+4*i, *s.split(" ", 1)) if " " in s else (0x1000+4*i, s, "") for i, s in enumerate(ops)]
    lift = Lowerer(Layout(), 0, method or definition(), ins, targets or {}, noops)
    return lift, lift.lower()


def test_fields_and_forward_branch_use_snapshots_and_require_both_paths():
    method = definition(static=False, inputs=())
    ops = ["ldp w1, w2, [x0, #0x10]", "cmp w1, w2", "b.lt #0x1014", "str w2, [x0, #0x10]", "b #0x1018",
           "str w1, [x0, #0x14]", "mov w0, w2", "ret"]
    lift, body = lower(ops, method=method)
    assert body[:3] == ["var v1 = this.@first;", "var v2 = this.@second;", "if ((v1 < v2))"]
    assert "    this.@second = v1;" in body and "this.@first = v2;" in body
    assert len(lift.fields) == 2 and body[-1] == "return v2;"
    with pytest.raises(Gap, match="instruction svc"):
        lower([*ops[:5], "svc #0", *ops[6:]], method=method)


def test_known_callee_requires_link_restoration_and_missing_targets_block_callers():
    child = definition(2, "twice")
    lift, body = lower(["stp x29, x30, [sp, #-0x10]!", "bl #0x2000", "ldp x29, x30, [sp], #0x10", "ret"],
                       targets={0x2000: child})
    assert lift.dependencies == {2}
    assert body == [f"var v1 = Example_T0.{method_name(child)}(@p0);", "return v1;"]
    with pytest.raises(Gap, match="unrestored"):
        lower(["bl #0x2000", "ret"], targets={0x2000: child})
    with pytest.raises(Gap, match="unbound"):
        lower(["b #0x2000"])
    candidates = {n: SimpleNamespace(calls=set(calls)) for n, calls in {1:[2], 2:[3], 4:[], 5:[4], 6:[7], 7:[6]}.items()}
    assert closed_methods(candidates) == {2:3, 1:2}


def test_unproven_globals_stack_slots_argument_bits_and_control_flow_are_rejected():
    examples = [
        (["b #0x1000"], "backward", definition()),
        (["adrp x8, #0x3000", "ldr w0, [x8]", "ret"], "immutable", definition()),
        (["sub sp, sp, #0x10", "ldr w0, [sp]", "ret"], "uninitialized", definition()),
        (["add x0, x0, #1", "ret"], "high bits", definition()),
        (["cmp w0, #1", "cset w0, eq", "ret"], "argument extension", definition(inputs=("byte",))),
    ]
    for ops, why, m in examples:
        with pytest.raises(Gap, match=why):
            lower(ops, method=m)
    _, body = lower(["and w0, w0, #0xff", "ret"], method=definition(inputs=("byte",)))
    assert "255u" in body[-1]


def test_readonly_constants_float_ordering_and_move_wide_bits():
    lift, body = lower(["adrp x8, #0x2000", "ldr s1, [x8]", "fcmp s0, s1", "cset w0, lt", "ret"],
                       method=definition(inputs=("float",), result="bool"))
    assert "read-only-literal" in lift.features
    assert body == ["return !(@p0 >= System.BitConverter.Int32BitsToSingle((int)(1065353216u)));"]
    _, body = lower(["mov x0, #1", "movk x0, #0x1234, lsl #48", "ret"], method=definition(result="ulong"))
    assert body == [f"return {(0x1234 << 48) + 1}UL;"]


def test_invalid_inputs_never_create_candidate(tmp_path):
    request = tmp_path / "request.json"
    request.write_text("{}")
    dest = tmp_path / "out"
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        recover(request, "0"*64, dest)
    with pytest.raises(ValueError, match="request"):
        recover(request, hashlib.sha256(request.read_bytes()).hexdigest(), dest)
    binary, meta = tmp_path/"source.so", tmp_path/"global.dat"
    binary.write_bytes(b"bad ELF")
    meta.write_bytes(b"bad metadata")
    def pin(p):
        return dict(path=p.name, sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    request.write_text(json.dumps(dict(schemaVersion=1, binary=pin(binary), metadata=pin(meta),
                                       codeRegistration=8, metadataRegistration=16)))
    with pytest.raises(ValueError, match="Invalid ELF"):
        recover(request, hashlib.sha256(request.read_bytes()).hexdigest(), dest)
    assert not dest.exists()


def test_standard_cie_pointer_encoding_is_required():
    import struct
    tail = bytes.fromhex("00000000017a5200017c1e011b0c1f00")
    assert Image.supported_cie(struct.pack("<I", len(tail)) + tail, 0)
    changed = tail.replace(bytes.fromhex("011b"), bytes.fromhex("0103"))
    assert not Image.supported_cie(struct.pack("<I", len(changed)) + changed, 0)


def test_float_instructions_keep_separate_rounding_boundaries_in_unity(tmp_path):
    lift, lines = lower(["fmul s0, s0, s1", "fadd s0, s0, s2", "ret"],
                        method=definition(inputs=("float", "float", "float"), result="float"))
    assert lines == ["var v1 = NativeFloat.Fmul(@p0, @p1);",
                     "var v2 = NativeFloat.Fadd(v1, @p2);", "return v2;"]
    _, files = render(Layout(), {}, set(), set(), lift.fp_ops, tmp_path)
    support = (tmp_path/files[0]).read_text()
    assert support.count("MethodImplOptions.NoInlining") == 2
    # The host's NaN rules differ on x64: a signalling NaN wins and the default NaN is positive.
    assert support.count("bool nx = float.IsNaN(x), ny = float.IsNaN(y);") == 2
    assert support.count("float.IsNaN(z) ? 0x7fc00000") == 2


def test_proven_nonnull_branch_allows_only_the_correct_direct_call_arm():
    callee = definition(2, "get", static=False, inputs=())
    caller = definition(inputs=(0,))
    path = ["cmp x0, #0", "b.ne #0x1010", "mov w0, #17", "ret", "b #0x2000"]

    lift, body = lower(path, method=caller, targets={0x2000: callee})
    assert lift.dependencies == {2}
    assert "if (!object.ReferenceEquals(@p0, null))" in body
    assert any("@p0.get_M2()" in line for line in body)
    for unproven in ("b.eq #0x1010", "b.lt #0x1010"):
        with pytest.raises(Gap):
            lower([path[0], unproven, *path[2:]], method=caller, targets={0x2000: callee})


def test_null_throw_requires_a_proven_helper_outside_native_catch_regions():
    code = [(0x1000, "cbz", "x0, #0x100c"), (0x1004, "mov", "w0, #7"),
            (0x1008, "ret", ""), (0x100c, "bl", "#0x2000")]
    layout = Layout()
    layout.elf = SimpleNamespace(exception_tables={})
    caller = definition(inputs=(0,))

    def run(helper):
        return Lowerer(layout, 0, caller, code, {}, (), null_helper=helper).lower()

    assert "    throw new System.NullReferenceException();" in run(lambda addr: addr == 0x2000)
    with pytest.raises(Gap, match="unbound or shared"):
        run(lambda _: False)
    layout.elf.exception_tables[0x1000] = None
    with pytest.raises(Gap, match="exception table encoding"):
        run(lambda addr: addr == 0x2000)


def test_bit_test_simd_exact_bits_and_extended_operands():
    _, body = lower(["tst w0, #0xff", "cset w0, ne", "ret"],
                    method=definition(inputs=("sbyte",), result="bool"))
    assert "& 255u" in body[-1]
    _, body = lower(["movi v0.2s, #0xff, msl #8", "mov v1.16b, v0.16b", "mov v0.16b, v1.16b", "ret"],
                    method=definition(inputs=(), result="double"))
    assert f"{0xFFFF0000FFFF}UL" in body[-1]
    _, body = lower(["add x0, x0, w1, sxtw #2", "ret"],
                    method=definition(inputs=("long", "int"), result="long"))
    assert "(long)(int)" in body[-1] and "<< 2" in body[-1]
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(["sxtw x0, w0", "ret"], method=definition(inputs=("sbyte",), result="long"))
    with pytest.raises(Gap, match="integer operation on non-integer ABI value"):
        lower(["tst x0, #1", "cset w0, eq", "ret"], method=definition(inputs=(0,), result="bool"))


def test_boolean_proof_does_not_coerce_an_arbitrary_nonzero_value():
    _, body = lower(["lsr w0, w0, #0x1f", "eor w0, w0, #1", "ret"],
                    method=definition(result="bool"))
    assert "!= 0" in body[-1]
    with pytest.raises(Gap, match="unproven boolean value"):
        lower(["and w0, w0, #3", "ret"], method=definition(result="bool"))


def test_stack_zero_register_pre_and_post_index_preserve_private_spills():
    ops = ["stp xzr, x0, [sp, #-0x10]!", "ldp x0, x1, [sp], #0x10", "add x0, x0, x1", "ret"]
    lift, body = lower(ops, method=definition(inputs=("long",), result="long"))
    assert "stack-zero-register" in lift.features
    assert "@p0" in body[-1]
    with pytest.raises(Gap, match="outside private frame"):
        lower(["stp xzr, x0, [sp]", "ret"])
    with pytest.raises(Gap, match="overlapping paired registers"):
        lower([ops[0], "ldp x0, x0, [sp], #0x10", "ret"], method=definition(inputs=("long",)))


def test_structured_loop_carries_simultaneous_updates_and_uses_latched_flags():
    ops = ["mov w2, w0", "mov w3, w1", "mov w4, w2", "mov w2, w3", "mov w3, w4",
           "sub w0, w0, #1", "cmp w0, #0", "b.ne #0x1008", "mov w0, w2", "ret"]
    lift, body = lower(ops, method=definition(inputs=("int", "int")))
    assert "structured-loop" in lift.features
    assert "while (true)" in body
    assert any("(v1, v2, v3) = " in line for line in body)
    with pytest.raises(Gap, match="loop or backward branch"):
        lower([*ops[:4], "b #0x1014", *ops[5:]], method=definition(inputs=("int", "int")))


def test_backward_early_return_is_not_classified_as_a_loop():
    lift, body = lower(["cbnz w0, #0x100c", "mov w0, #0", "ret", "cbnz w0, #0x1008", "ret"])
    assert "backward-return" in lift.features
    assert "while (true)" not in body
    assert "@p0" in "\n".join(body)


def test_loop_carried_nonnull_proof_requires_the_backedge_guard(monkeypatch):
    monkeypatch.setattr(Layout, "field_map", lambda self, owner: {16: Field(0, 0, "next", 0, 16)})
    method = definition(inputs=(0, "int"))
    ops = ["cbz x0, #0x1014", "ldr x0, [x0, #0x10]", "cbnz x0, #0x1004",
           "mov w0, #1", "ret", "mov w0, #0", "ret"]

    lift, body = lower(ops, method=method)
    assert "structured-loop" in lift.features
    assert any(".@next" in line for line in body)
    with pytest.raises(Gap, match="unstable loop-carried reference"):
        lower([*ops[:2], "cbnz w1, #0x1004", *ops[3:]], method=method)


def test_integer_field_bit_operations_do_not_convert_float_values_numerically(monkeypatch, tmp_path):
    monkeypatch.setattr(Layout, "field_map", lambda self, owner: {16: Field(0, 0, "value", "float", 16)})
    method = definition(static=False, inputs=(), result="void")
    ops = ["ldr w8, [x0, #0x10]", "eor w8, w8, #0x80000000", "str w8, [x0, #0x10]", "ret"]
    lift, body = lower(ops, method=method)
    assert "field-bitcast" in lift.features
    assert "SingleToInt32Bits" in body[1] and "NativeFloat.FromBits" in body[1]
    _, files = render(Layout(), {}, set(), set(), lift.fp_ops, tmp_path)
    support = (tmp_path / files[0]).read_text()
    assert "MethodImplOptions.NoInlining" in support and "Int32BitsToSingle(bits)" in support
    with pytest.raises(Gap, match="field access width or bank"):
        lower(["ldr x8, [x0, #0x10]", "ret"], method=method)
