"""Class initialization must not replace a hot snapshot with a cold reload."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import runtime_class_init
from grea.recovery.code.arm64.corpus import class_init_holder
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_calls import ScalarCallBindings
from .test_methods import definition
from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, initializer_fixture


@pytest.fixture
def guarded(monkeypatch):
    layout, _ = initializer_fixture()
    layout.types[0]["byvalTypeIndex"] = 0
    layout.elf.exception_tables = {}
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, addr: addr == INITIALIZE)
    binding = ScalarCallBindings(layout, open_closure=True)
    binding.runtime = SimpleNamespace(role=lambda addr: None)

    def lift(tail, **options):
        interleaved = options.pop("interleaved", False)
        ops = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x0, [x19]",
               "mov w9, #7", "ldr w8, [x0, #0xe0]", *tail, "mov w0, w9", *EPILOGUE]
        if interleaved:
            ops[1:2] = ["mov x21, x0", ops[1]]
            ops[4] = "tbnz w8, #0, #0x1028"
        code = [(0x1000 + i*4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
        lower = Lowerer(layout, 0, definition(static=not interleaved, inputs=()), code, {}, (), binding, **options)
        return lower, lower.lower()
    return lift


@pytest.mark.parametrize("case", ["cold", "reverse", "wrong slot", "stale", "wrong call", "volatile", "write"])
def test_guard_reloads_only_on_the_cold_path(guarded, case):
    branch = ["cbnz w8, #0x104c"]
    cold = ["bl #0x1400", "ldr x8, [x19]", "ldr x8, [x8, #0xb8]", "ldr w9, [x8]"]
    if case == "reverse":
        branch = ["cbz w8, #0x1044", "mov w9, #9", "b #0x1054"]
    if case == "wrong slot":
        cold[1] = "ldr x8, [x19, #8]"
    if case == "wrong call":
        cold[0] = "bl #0x1404"
    if case == "volatile":
        cold[1] = "ldr x8, [x1]"
    if case == "stale":
        branch = ["str w9, [sp, #8]", "cbnz w8, #0x1050"]
    if case == "write":
        cold[-1] = "str wzr, [x8]"
    if case in ("cold", "reverse"):
        lower, body = guarded([*branch, *cold])
        assert lower.call_bindings[0]["classReadyPc"] == 0x1034
        assert body[1:5] == ["if (!Example_T0.GreaClassReady)", "{", "    Example_T0.GreaClassInit.Run();",
                             "    var v1 = Example_T0.@__GreaStatic_0;"]
        assert ("    v2 = 9u;" if case == "reverse" else "    v2 = 7u;") in body
    else:
        with pytest.raises(Gap):
            guarded([*branch, *cold])


def test_ready_bit_is_published_outside_the_holder_only_after_the_initializer():
    layout, _ = initializer_fixture()
    holder = class_init_holder(layout, 0, readiness=True)
    assert "volatile bool GreaClassReady" in holder[0]
    assert "_cctor_M0(); GreaClassReady = true;" in holder[3]


def test_shared_call_accepts_a_matching_receiver_move_only(guarded):
    lower, _ = guarded(["cbnz w8, #0x104c", "b #0x1044", "nop", "mov x0, x0", "bl #0x1400", "mov w9, #7"])
    assert "shared-class-init-call" in lower.features
    with pytest.raises(Gap):
        guarded(["cbnz w8, #0x104c", "b #0x1044", "nop", "mov x0, x9", "bl #0x1400", "mov w9, #7"])


def test_repeated_ready_test_remains_symbolic(guarded):
    lower, body = guarded(["cbnz w8, #0x1048", "bl #0x1400", "ldr x0, [x19]", "ldr w8, [x0, #0xe0]",
                           "cbnz w8, #0x1050", "bl #0x1400", "mov w9, #9"])
    assert body.count("Example_T0.GreaClassInit.Run();") == 2
    assert "class-guard-slot-reloads" in lower.features


def test_snapshot_is_read_before_interleaved_load(guarded):
    _, body = guarded(["ldr w20, [x21, #0x10]", "cbnz w8, #0x1054", "bl #0x1400",
                       "ldr x8, [x19]", "ldr x8, [x8, #0xb8]", "ldr w9, [x8]"], interleaved=True)
    assert body[0] == "bool v2 = Example_T0.GreaClassReady;"


@pytest.mark.parametrize("slot", ["[x20]", "[x20, #8]"])
def test_reverse_metadata_retest_may_also_restore_the_same_class(monkeypatch, slot):
    from .test_runtime_allocations import lift

    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, addr: addr == INITIALIZE)
    code = [*PROLOGUE, "adrp x20, #0x3000", "ldr x20, [x20]", "ldr x0, [x20]",
            "ldr w8, [x0, #0xe0]", "cbz w8, #0x1040", "mov w8, wzr", "b #0x1054",
            "bl #0x1400", "ldrb w8, [x19, #0x20]", f"ldr x0, {slot}", "cmp w8, #0", "cset w8, eq",
            "ldr x9, [x0, #0xb8]", "ldr w21, [x9]", "cbz w8, #0x1070",
            "mov x0, x20", "bl #0x1080", "mov w8, #1", "strb w8, [x19, #0x20]",
            "mov w0, w21", *EPILOGUE]
    if slot == "[x20]":
        lower, body = lift(layout, code, definition(inputs=()))
        assert "class-guard-metadata-retest" in lower.features
        assert body[-1] == "return v1;"
    else:
        with pytest.raises(Gap):
            lift(layout, code, definition(inputs=()))


@pytest.mark.parametrize("case", ["ok", "other slot", "wrong branch", "wrong register"])
def test_nested_reverse_guard_must_reproduce_storage_and_continuation(guarded, case):
    cold = ["bl #0x1400", "ldr x8, [x19]", "ldr x8, [x8, #0xb8]", "b #0x1050"]
    if case == "other slot":
        cold[1] = "ldr x8, [x19, #8]"
    if case == "wrong branch":
        cold[-1] = "b #0x1054"
    if case == "wrong register":
        cold[2] = "ldr x9, [x8, #0xb8]"
    code = ["cbnz w8, #0x104c", "bl #0x1400", "ldr x0, [x19]", "ldr w8, [x0, #0xe0]",
            "cbz w8, #0x1058", "ldr x8, [x0, #0xb8]", "ldr w9, [x8]", "b #0x1068", *cold]
    if case == "ok":
        lower, body = guarded(code)
        assert "class-guard-storage-continuation" in lower.features
        assert sum("GreaClassInit.Run()" in line for line in body) == 2
        assert body[-1] == "return v1;"
    else:
        with pytest.raises(Gap):
            guarded(code)


@pytest.mark.parametrize("safe", [True, False])
def test_protected_recheck_requires_nonrecursive_completion(guarded, monkeypatch, safe):
    monkeypatch.setattr(runtime_class_init, "scalar_exception_escapes", lambda elf, code, at: code[at][0] != 0x104c)
    monkeypatch.setattr(runtime_class_init, "cannot_reenter_initializer", lambda lower, owner: safe)
    code = ["cbnz w8, #0x1044", "bl #0x1400", "ldr x0, [x19]", "ldr w8, [x0, #0xe0]",
            "cbnz w8, #0x1050", "bl #0x1400", "mov w9, #1"]
    if safe:
        lower, body = guarded(code)
        assert "completed-class-recheck" in lower.features
        assert body.count("Example_T0.GreaClassInit.Run();") == 1
    else:
        with pytest.raises(Gap):
            guarded(code)


@pytest.mark.parametrize("case", ["valid", "missing", "outside", "wrong test", "wrong load"])
def test_rebind_ready_interval(case):
    from grea.recovery.code.arm64.class_guard_join import check_ready_site

    row = dict(rva=0x1000, byteLength=16)
    binding = dict(classReadyPc=0x1000, classBranchPc=0x1004, pc=0x1008, runtime="classInit")
    ops = [("ldr", "w8, [x0, #0xe0]"), ("cbnz", "w8, #0x100c"), ("bl", "#0x1400")]
    if case == "missing":
        del binding["classBranchPc"]
    if case == "outside":
        ops[1] = ("cbnz", "w8, #0x1010")
    if case == "wrong test":
        ops[1] = ("cbnz", "w9, #0x100c")
    if case == "wrong load":
        ops[0] = ("ldr", "w8, [x0, #0xe4]")
    elf = SimpleNamespace(data=bytes(16), offset=lambda pc, size: pc - row["rva"])
    decoder = SimpleNamespace(disasm_lite=lambda data, pc: [(pc + 4*i, 4, *op) for i, op in enumerate(ops)])
    if case == "valid":
        check_ready_site(elf, decoder, row, binding)
    else:
        with pytest.raises(Gap):
            check_ready_site(elf, decoder, row, binding)
