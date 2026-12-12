"""Evidence and rejection tests for calls in the standalone scalar corpus."""

from functools import cached_property
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.corpus import caught_runtime_throws, closed_methods
from grea.recovery.code.arm64.global_memory import GlobalIndex
from grea.recovery.code.arm64.image import Image, RuntimeFunctions
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_calls import ScalarCallBindings

from .test_methods import Layout, definition


class RegisteredLayout(Layout):
    code_reg, meta_reg = 0x100, 0x200
    type_ptrs, type_count = 0x600, 3
    raw = struct.pack("<4i", 0, 1, 1, 0)
    tables = {0: (0, 0), 14: (0, len(raw)), 22: (0, 0)}

    def __init__(self, elf):
        self.elf = elf
        self.methods = [definition(0) | dict(genericContainerIndex=0, returnTypeIndex=2, inputs=(2,), implementationFlags=0)]

    @cached_property
    def globals(self):
        return GlobalIndex(self)

    def descriptor(self, index):
        return (0, (8, 10, 0x1e)[index] << 16)

    def kind(self, index):
        return {0: "int", 1: "long"}.get(index, index)

    def parameters(self, method, resolve=None):
        return ((resolve(k) if resolve else k, f"p{i}") for i, k in enumerate(method["inputs"]))


def shared_fixture():
    """Two concrete MethodSpecs share a native identity leaf with an unused MethodInfo."""
    elf = Image.__new__(Image)
    data = bytearray(0x4000)
    elf.data = data
    elf.segments = [(0, len(data), 0, 5)]
    elf.starts = [0]
    elf.extents = {0x1000: (0x1000, 16), 0x1040: (0x1040, 16), 0x1100: (0x1100, 4)}
    elf.exception_tables = {}
    elf.function_exports = {}
    elf.relro = [(0x2000, 0x2010)]
    elf.writable = [(0x3000, 0x4000, 0x4000)]
    elf.unread_relocations = False
    elf.relocations = {0x2000: 0x3000, 0x2008: 0x3008}
    # CodeRegistration, MetadataRegistration, MethodSpec and type pointer tables.
    struct.pack_into("<QQ", data, 0x110, 1, 0x430)
    struct.pack_into("<QQQQ", data, 0x210, 2, 0x450, 2, 0x400)
    struct.pack_into("<QQ", data, 0x240, 2, 0x470)
    struct.pack_into("<8i", data, 0x400, 0, 0, -1, -1, 1, 0, -1, -1)
    struct.pack_into("<Q", data, 0x430, 0x1100)
    struct.pack_into("<QQ", data, 0x450, 0x500, 0x510)
    struct.pack_into("<6i", data, 0x470, 0, -1, 0, 0, -1, 1)
    struct.pack_into("<QQQQ", data, 0x500, 1, 0x540, 1, 0x548)
    struct.pack_into("<QQ", data, 0x540, 0x640, 0x650)
    struct.pack_into("<QQQ", data, 0x600, 0x640, 0x650, 0x660)
    struct.pack_into("<QQ", data, 0x3000, 0xc0000001, 0xc0000003)
    # ADRP x1, GOT; LDR x1, [x1, #slot]; LDR x1, [x1]; B shared
    struct.pack_into("<4I", data, 0x1000, 0xb0000001, 0xf9400021, 0xf9400021, 0x1400003d)
    struct.pack_into("<4I", data, 0x1040, 0xb0000001, 0xf9400421, 0xf9400021, 0x1400002d)
    struct.pack_into("<I", data, 0x1100, 0xd65f03c0)  # RET
    return RegisteredLayout(elf)


def lift_shared(layout, address, kind):
    bindings = ScalarCallBindings(layout)
    code = [(address + i * 4, op, args) for i, (op, args) in enumerate(bindings.runtime.instructions(address))]
    caller = definition(inputs=(kind,), result=kind)
    lower = Lowerer(layout, 0, caller, code, {}, (), bindings)
    body = lower.lower()
    return lower, body


def test_shared_scalar_call_binds_the_concrete_method_spec_at_the_call_site():
    layout = shared_fixture()
    for spec, address, kind in [(0, 0x1000, "int"), (1, 0x1040, "long")]:
        lower, body = lift_shared(layout, address, kind)
        assert lower.call_bindings == [dict(pc=address + 12, target=0x1100, methodSpec=spec, metadataSlot=0x3000 + 8 * spec)]
        assert body[0].startswith(f"{kind} GreaShared_")
        assert not lower.dependencies
        assert "shared-scalar-call" in lower.features


def test_shared_call_rejects_unloaded_context_rgctx_and_a_different_pointer():
    layout = shared_fixture()
    struct.pack_into("<I", layout.elf.data, 0x1008, 0xd503201f)  # Skip the MethodInfo load.
    with pytest.raises(Gap, match="unbound or shared direct call"):
        lift_shared(layout, 0x1000, "int")

    layout = shared_fixture()
    struct.pack_into("<2I", layout.elf.data, 0x1100, 0xf9400020, 0xd65f03c0)  # LDR x0, [x1]; RET
    layout.elf.extents[0x1100] = (0x1100, 8)
    with pytest.raises(Gap, match="requires RGCTX"):
        lift_shared(layout, 0x1000, "int")

    layout = shared_fixture()
    struct.pack_into("<2I", layout.elf.data, 0x1100, 0xaa0103e0, 0xd65f03c0)  # MOV x0, x1; RET
    layout.elf.extents[0x1100] = (0x1100, 8)
    with pytest.raises(Gap, match="unbound register"):
        lift_shared(layout, 0x1040, "long")

    layout = shared_fixture()
    struct.pack_into("<2I", layout.elf.data, 0x1100, 0xaa0003f3, 0xd65f03c0)  # MOV x19, x0; RET
    layout.elf.extents[0x1100] = (0x1100, 8)
    with pytest.raises(Gap, match="non-scalar leaf"):
        lift_shared(layout, 0x1040, "long")

    layout = shared_fixture()
    struct.pack_into("<Q", layout.elf.data, 0x430, 0x1200)
    with pytest.raises(Gap, match="lacks a unique MethodSpec"):
        lift_shared(layout, 0x1000, "int")


def test_exact_runtime_barrier_and_guarded_receiver():
    layout = shared_fixture()
    struct.pack_into("<3I", layout.elf.data, 0x1100, 0x14000004, 0, 0)
    struct.pack_into("<2I", layout.elf.data, 0x1110, 0xd5033bbf, 0xd65f03c0)  # DMB ISH; RET
    layout.elf.extents[0x1110] = (0x1110, 8)
    assert RuntimeFunctions(layout.elf).role(0x1100) == "memoryBarrier"
    struct.pack_into("<I", layout.elf.data, 0x1110, 0xd50339bf)  # DMB ISHLD is narrower.
    assert RuntimeFunctions(layout.elf).role(0x1100) is None

    child = definition(2, "child", static=False, inputs=())
    caller = definition(inputs=(0,))
    code = [(0x1000, "cbz", "x0, #0x1008"), (0x1004, "b", "#0x1100"),
            (0x1008, "mov", "w0, wzr"), (0x100c, "ret", "")]
    lower = Lowerer(layout, 0, caller, code, {0x1100: child}, ())
    assert "@p0.child_M2()" in "\n".join(lower.lower())
    assert lower.dependencies == {2}
    code[0] = (0x1000, "cbnz", "x0, #0x1008")
    with pytest.raises(Gap, match="unproven non-null call receiver"):
        Lowerer(layout, 0, caller, code, {0x1100: child}, ()).lower()


def test_recovered_throws_propagate_through_closure_and_keep_landing_pads_blocked():
    def candidate(calls, bindings=()):
        return SimpleNamespace(calls=set(calls), call_bindings=bindings)

    graph = {
        1: candidate([2]), 2: candidate([3]), 3: candidate([4]), 4: candidate([], [{"runtime": "NullReferenceException"}]),
        5: candidate([6]), 6: candidate([5]),
    }
    assert not closed_methods(graph)
    assert caught_runtime_throws(graph, {2, 6}) == {2}
    del graph[2]
    assert closed_methods(graph) == {1: 2}
