"""Readiness branches must preserve both control flow and live register snapshots."""

import pytest

from grea.recovery.code.arm64 import runtime_class_init
from grea.recovery.code.arm64.layout import Gap
from .test_methods import definition
from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, initializer_fixture, lift


@pytest.fixture
def guard(monkeypatch):
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    layout, _ = initializer_fixture()
    prefix = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x0, [x19]", "ldr w8, [x0, #0xe0]"]

    def lower(*body, result="int"):
        return lift(layout, [*prefix, *body], definition(result=result, inputs=()))

    return lower


@pytest.mark.parametrize("case", ["inverse", "wrong edge", "wrong width", "volatile", "wrong helper"])
def test_reverse_guard_checks_both_copied_successors(guard, case):
    test = "w9" if case == "volatile" else "w20"
    cold = "x20" if case == "wrong width" else test
    target = 0x1048 if case == "wrong edge" else 0x1044
    code = ["mov w20, #1", "mov w9, w20", "cbz w8, #0x1050",
            f"cbz {test}, #0x1058", "mov w0, #2", *EPILOGUE,
            "bl #0x1420" if case == "wrong helper" else "bl #0x1400",
            f"cbnz {cold}, #{target:#x}", "mov w0, #3", *EPILOGUE]
    if case != "inverse":
        with pytest.raises(Gap):
            guard(*code)
    else:
        lower, lines = guard(*code)
        assert lower.call_bindings[0]["pc"] == 0x1050
        assert lines[0] == "Example_T0.GreaClassInit.Run();"


@pytest.mark.parametrize("change", [None, "stack", "target", "result"])
def test_reverse_tail_requires_matching_void_epilogue(guard, change):
    cold = "ldp x0, x30, [sp], #0x10" if change == "stack" else EPILOGUE[0]
    code = ["cbz w8, #0x1040", *EPILOGUE, cold, "b #0x1404" if change == "target" else "b #0x1400"]
    if change:
        with pytest.raises(Gap):
            guard(*code, result="int" if change == "result" else "void")
    else:
        lower, lines = guard(*code, result="void")
        assert lower.call_bindings[0]["pc"] == 0x1044
        assert lines == ["Example_T0.GreaClassInit.Run();", "return;"]


def test_guard_cold_save_discards_changed_scratch(guard):
    code = ["mov w20, #1", "mov w9, #2", "cbnz w8, #0x104c",
            "mov x20, x9", "bl #0x1400", "mov x9, x20"]
    lower, lines = guard(*code, "mov w0, w9", *EPILOGUE)
    assert "class-guard-preserved-moves" in lower.features and "2u" in lines[-1]
    with pytest.raises(Gap, match="unbound register"):
        guard(*code, "mov w0, w20", *EPILOGUE)


def test_guard_backward_shared_call_only_at_join_predecessor(guard):
    code = ["b #0x1048", "bl #0x1400", "mov w0, #7", *EPILOGUE, "cbnz w8, #0x103c"]
    lower, _ = guard(*code, "b #0x1038")
    assert "shared-class-init-call" in lower.features
    with pytest.raises(Gap):
        guard(*code, "b #0x1034")


@pytest.mark.parametrize("case", ["direct", "inverted", "different flag", "different slot", "wrong polarity"])
def test_repeated_metadata_prologue_cannot_publish_a_new_slot(monkeypatch, case):
    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    inverse = case == "inverted"
    flag = "#0x21" if case == "different flag" else "#0x20"
    extra = ["cmp w8, #0", "cset w8, eq"] if inverse else []
    join = 0x1044 + 4 * len(extra)
    branch = "cbz" if inverse or case == "wrong polarity" else "cbnz"
    slot = "ldr x0, [x0, #0x10]" if case == "different slot" else "ldr x0, [x0]"
    code = [*PROLOGUE, "adrp x20, #0x3000", "ldr x20, [x20]", "ldr x0, [x20]",
            "ldr w8, [x0, #0xe0]", "cbz w8, #0x1040", "mov w8, wzr" if inverse else "mov w8, #1",
            f"b #{join + 4:#x}", "bl #0x1400", f"ldrb w8, [x19, {flag}]", *extra,
            f"{branch} w8, #{join + 28:#x}", "adrp x0, #0x3000", slot, "bl #0x1080",
            "mov w8, #1", f"strb w8, [x19, {flag}]", "mov w0, #7", *EPILOGUE]
    if case in ("direct", "inverted"):
        lower, lines = lift(layout, code, definition(inputs=()))
        assert "class-guard-metadata-retest" in lower.features
        assert lines == ["Example_T0.GreaClassInit.Run();", "return (int)(7u);"]
    else:
        with pytest.raises(Gap):
            lift(layout, code, definition(inputs=()))


def test_cold_fp_reload_needs_the_same_immutable_bits(guard):
    code = ["adrp x21, #0x2000", "ldr s0, [x21, #0x20]", "cbnz w8, #0x1048", "bl #0x1400"]
    lower, _ = guard(*code, "ldr s0, [x21, #0x20]", *EPILOGUE, result="float")
    assert "class-guard-slot-reloads" in lower.features
    with pytest.raises(Gap):
        guard(*code, "ldr s0, [x21, #0x24]", *EPILOGUE, result="float")


@pytest.mark.parametrize("kind", ["empty-cleanup-rethrow", "catch-return", "field-cleanup"])
def test_initializer_accepts_only_transparent_exception_evidence(monkeypatch, kind):
    from types import SimpleNamespace

    from grea.recovery.code.arm64 import scalar_eh
    from grea.recovery.code.arm64.class_guard_paths import transparent_guard

    elf = SimpleNamespace(exception_tables={0x1000: 1})
    call = (0x1000, "bl", "#0x1400")
    proof = dict(kind=kind)
    lower = SimpleNamespace(code=[call], pc={0x1000: 0}, layout=SimpleNamespace(elf=elf),
                            exception_sites={0x1000: proof})
    monkeypatch.setattr(scalar_eh, "call_supported", lambda lower, pos, regs: pos == 0)
    expected = kind == "empty-cleanup-rethrow"
    assert transparent_guard(lower, call, {}, SimpleNamespace()) == expected
    binding = dict(pc=0x1000, initializer=2, runtime="classInit", typeIndex=3, exceptionHandler=proof)
    item = SimpleNamespace(calls={2}, class_inits={3}, call_bindings=[binding])
    rows = [dict(rva=0x1000, byteLength=4, methodIndex=1)]
    assert scalar_eh.unresolved_handlers(elf, rows, {1: item}) == (set() if expected else {1})
    if expected:
        proof["wrapperSpill"] = 8
        with pytest.raises(Gap, match="exception spill"):
            transparent_guard(lower, call, {}, SimpleNamespace(sp=-16, slots={}, stack_epoch=1))
