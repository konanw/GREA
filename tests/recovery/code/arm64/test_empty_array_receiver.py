"""Only the verified Array.Empty<T> guards expose its readonly singleton."""

import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import empty_array_receiver as empty
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.rgctx_guards import Guards
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Value


def sequence():
    ops = [
        ("ldr", "x8, [x19, #0x38]"), ("ldr", "x0, [x8]"), ("ldrb", "w8, [x0, #0x132]"),
        ("tbnz", "w8, #0, #0x1014"), ("bl", "#0x2000"), ("ldr", "w8, [x0, #0xe0]"),
        ("cbnz", "w8, #0x1020"), ("bl", "#0x3000"), ("ldr", "x8, [x19, #0x38]"),
        ("ldr", "x0, [x8]"), ("ldrb", "w8, [x0, #0x132]"), ("tbnz", "w8, #0, #0x1034"),
        ("bl", "#0x2000"),
    ]
    return [(0x1000 + 4 * i, *item) for i, item in enumerate(ops)]


@pytest.mark.parametrize("index, op, text", [
    (0, "ldr", "x8, [x1, #0x38]"), (1, "ldr", "x0, [x8, #8]"),
    (3, "tbnz", "w8, #1, #0x1014"), (6, "cbnz", "w8, #0x1024"),
    (7, "str", "x0, [x19]"), (8, "ldr", "x8, [x20, #0x38]"),
    (12, "bl", "#0x2004"),
])
def test_reject_incomplete_or_different_context(index, op, text):
    code = sequence()
    assert empty.guards(code) == Guards("x19", 13, (4, 7, 12), ())
    code[index] = (code[index][0], op, text)
    assert empty.guards(code) is None


def test_singleton_requires_initialized_slot_and_exact_storage(monkeypatch):
    lower = SimpleNamespace(code=sequence(), layout=SimpleNamespace(elf=SimpleNamespace(), type_name=str),
                            bindings=SimpleNamespace(runtime=None), global_memory=SimpleNamespace(
                                method_spec_guards={64: {1}}), types=set(), locals=0, local_prefix="v",
                            targets={}, call_bindings=[], features=set())
    regs = {"g19": Value("method-spec", "", 64, method_spec=(7, 64), literal_slot=64),
            "g30": Value("link", "", 64), "g1": Value("int", "old", 32)}
    frame, lines = Frame(), []
    assert empty.inline_empty(lower, 0, regs, frame, lines) is None
    frame.initialized = {64}

    def resolve(layout, runtime, slot, spec, setup, init):
        assert (slot, spec, setup, init) == (64, 7, 0x2000, 0x3000)
        return "int[]"

    monkeypatch.setattr(empty, "resolve", resolve)
    assert empty.inline_empty(lower, 0, regs, frame, lines, limit=12) is None
    assert empty.inline_empty(lower, 0, regs, frame, lines) == 13
    assert lines == ["var v1 = global::System.Array.Empty<int>();"]
    assert set(regs) == {"g0", "g19"}
    static = empty.read_empty(regs["g0"].kind, "ldr", "x8", 0xb8)
    array = empty.read_empty(static.kind, "ldr", "x9", 0)
    assert (array.kind, array.text, array.nonnull, array.vector_length) == ("int[]", "v1", True, 0)
    for op, dest, offset in [("str", "x9", 0), ("ldr", "w9", 0), ("ldr", "x9", 8)]:
        with pytest.raises(Gap, match="empty array class member"):
            empty.read_empty(static.kind, op, dest, offset)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn")
@pytest.mark.parametrize("scratch", [8, 9])
def test_warm_context_loads_same_singleton_through_distinct_method_slots(scratch):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi

    from grea.recovery.code.arm64.unicorn_trace import NativeHeap

    from .test_nonnull import evidence

    words = (0xf9401e68, 0xf9400100, 0x3944c808, 0x37000048, 0x940003fc, 0xb940e008, 0x35000048,
             0x940007f9, 0xf9401e68, 0xf9400100, 0x3944c808, 0x37000048, 0x940003f4,
             0xf9405c08, 0xf9400100, 0xd65f03c0)
    if scratch == 9:
        words = (0xf9401e69, 0xf9400120, 0x3944c809, 0x37000049, *words[4:])
    _, proof = evidence({0x1000: words}, {})
    decoded = [(0x1000 + 4*i, *ins) for i, ins in enumerate(proof.runtime.instructions(0x1000))]
    assert empty.guards(decoded) == Guards("x19", 13, (4, 7, 12), ())
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x5000)
    cpu.mem_write(0x1000, struct.pack("<16I", *words))
    trace = SimpleNamespace(base=0x1000000, cpu=cpu, heap_mapped=False, objects={}, seed_elf_data=cpu.mem_write)
    slots = {str(n): dict(emptyArray="int[]") for n in (0x4000, 0x4008)}
    heap = NativeHeap(trace, dict(types={"int[]": dict(size=32)}, statics={}, flags=[], slots=slots))
    addresses = set()
    for slot in slots:
        cpu.reg_write(abi.UC_ARM64_REG_X19, int.from_bytes(cpu.mem_read(int(slot), 8), "little"))
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x1800)
        cpu.emu_start(0x1000, 0x1800, count=24)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x1800
        array = cpu.reg_read(abi.UC_ARM64_REG_X0)
        assert heap.instances[array] == ("int[]", 0)
        assert cpu.mem_read(array + 0x18, 8) == bytes(8)
        addresses.add(array)
    assert len(addresses) == 1


def test_method_and_class_contexts_must_agree_on_the_closed_element():
    from grea.recovery.code.arm64.layout import ClosedReference

    closed = ClosedReference(1, ("int",))
    method = dict(declaringType=0, name="Empty", flags=0x16, parameterCount=0,
                  genericContainerIndex=0, returnTypeIndex=1)
    contexts = [("class", "int[]"), ("class", closed)]
    reg = SimpleNamespace(specification=lambda i: (0, -1, 2), instance_arguments=lambda i: ("int",),
                          method_operand=lambda *args: ("class", closed), generic_type=lambda *args: "int[]",
                          empty_array_element=lambda cls: "int", context_operand=lambda cls, i: contexts[i])
    layout = SimpleNamespace(signature_registration=reg, globals=SimpleNamespace(direct_slot=lambda s: (s, 6, 7)),
                             methods=[method], assembly=["mscorlib"], names=[("System", "Array")])
    with pytest.raises(Gap, match="MethodSpec"):
        empty.resolve(layout, None, 64, 8, 0, 0)
    for index, wrong in [(0, ("class", "byte[]")), (1, ("class", ClosedReference(1, ("byte",))))]:
        previous, contexts[index] = contexts[index], wrong
        with pytest.raises(Gap, match="class context"):
            empty.resolve(layout, None, 64, 7, 0, 0)
        contexts[index] = previous
    method["flags"] ^= 0x10
    with pytest.raises(Gap, match="method identity"):
        empty.resolve(layout, None, 64, 7, 0, 0)


def test_preserved_class_and_page_load_require_exact_reload_and_register_pair():
    ops = [
        ("ldr", "x8, [x22, #0x38]"), ("ldr", "x8, [x8]"), ("ldrb", "w9, [x8, #0x132]"),
        ("tbnz", "w9, #0, #0x101c"), ("mov", "x0, x8"), ("bl", "#0x2000"), ("mov", "x8, x0"),
        ("ldr", "w9, [x8, #0xe0]"), ("cbnz", "w9, #0x102c"), ("mov", "x0, x8"), ("bl", "#0x3000"),
        ("ldr", "x8, [x22, #0x38]"), ("adrp", "x20, #0x4000"), ("ldr", "x0, [x8]"),
        ("ldrb", "w8, [x0, #0x132]"), ("ldr", "x20, [x20, #8]"),
        ("tbnz", "w8, #0, #0x1048"), ("bl", "#0x2000"),
    ]
    code = [(0x1000 + i * 4, *item) for i, item in enumerate(ops)]
    assert empty.guards(code) == Guards("x22", 18, (5, 10, 17), (("x20", 0x4000, "x20, [x20, #8]"),))
    for op, text in [("str", "x20, [x20, #8]"), ("ldr", "x19, [x20, #8]")]:
        code[15] = (0x103c, op, text)
        assert empty.guards(code) is None


def test_context_registers_and_two_independent_pages():
    code = sequence()
    code[0] = (0x1000, "ldr", "x10, [x19, #0x38]")
    code[1] = (0x1004, "ldr", "x0, [x10]")
    code[2] = (0x1008, "ldrb", "w9, [x0, #0x132]")
    code[3] = (0x100c, "tbnz", "w9, #0, #0x1014")
    code[9:] = [(0x1024, "adrp", "x20, #0x4000"), (0x1028, "adrp", "x19, #0x5000"),
                (0x102c, "ldr", "x0, [x8]"), (0x1030, "ldrb", "w8, [x0, #0x132]"),
                (0x1034, "ldr", "x20, [x20, #8]"), (0x1038, "ldr", "x19, [x19]"),
                (0x103c, "tbnz", "w8, #0, #0x1044"), (0x1040, "bl", "#0x2000")]
    assert empty.guards(code) == Guards("x19", 17, (4, 7, 16), (
        ("x20", 0x4000, "x20, [x20, #8]"), ("x19", 0x5000, "x19, [x19]")))
    for index, bad in [(1, "x0, [x9]"), (3, "w8, #0, #0x1014"), (10, "x20, #0x5000"),
                       (13, "x20, [x19, #8]"), (15, "w8, #0, #0x1040")]:
        variant = code.copy()
        variant[index] = (*code[index][:2], bad)
        assert empty.guards(variant) is None
    for length in range(len(code)):
        assert empty.guards(code[:length]) is None


def test_page_before_initialization_cannot_kill_methodinfo():
    code = sequence()
    code[5:5] = [(0, "adrp", "x21, #0x4000"), (0, "ldr", "x21, [x21]")]
    code = [(0x1000 + i * 4, op, text) for i, (_, op, text) in enumerate(code)]
    code[8] = (0x1020, "cbnz", "w8, #0x1028")
    code[13] = (0x1034, "tbnz", "w8, #0, #0x103c")
    assert empty.guards(code) == Guards("x19", 15, (4, 9, 14), (("x21", 0x4000, "x21, [x21]"),))
    assert empty.guards([(pc, op, args.replace("x21", "x19")) for pc, op, args in code]) is None


def test_independent_snapshot_precedes_setup_and_preserves_context():
    code = sequence()
    code.insert(1, (0x1002, "ldr", "w20, [x9]"))
    code = [(0x1000 + i * 4, op, text) for i, (_, op, text) in enumerate(code)]
    for i, dest in ((4, 0x1018), (7, 0x1024), (12, 0x1038)):
        pc, op, args = code[i]
        code[i] = pc, op, args.split("#0x")[0] + f"#{dest:#x}"
    assert empty.guards(code) == Guards("x19", 14, (5, 8, 13), snapshot=("ldr", "w20, [x9]"))
    for bad in ("w19, [x9]", "w20, [x8]", "w1, [x9]"):
        code[1] = (0x1004, "ldr", bad)
        assert empty.guards(code) is None
