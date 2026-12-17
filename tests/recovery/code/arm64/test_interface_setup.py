"""Search register roles, private setup and paired unwind evidence."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import interface_setup
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.interface_dispatch import invocation_site, lookup
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Value

from .test_context_dispatch import interface_call


@pytest.mark.parametrize("bad", ["wrong-word", "overwritten", "read-entry", "changed-base", None])
def test_split_pair_protects_both_words_and_the_base(bad):
    code = [(0, "ldr", "x10, [x0]"), (4, "str", "x20, [sp]"), (8, "ldr", "x1, [x0, #8]")]
    if bad is None:
        assert interface_setup.pair_loads(code, 0) == (2, "x10", "x1")
        return
    if bad == "wrong-word":
        code[2] = (8, "ldr", "x1, [x0, #0x10]")
    else:
        code[1] = {"overwritten": (4, "ldr", "w10, [sp]"), "read-entry": (4, "str", "x10, [sp]"),
                   "changed-base": (4, "ldr", "x0, [sp]")}[bad]
    with pytest.raises(Gap, match="pair"):
        interface_setup.pair_loads(code, 0)


def test_shared_backward_tail_stops_at_a_cycle():
    lower = SimpleNamespace(pc={4: 0, 16: 3}, code=[(4, "mov", "w1, w21"), (8, "br", "x8"),
                            (12, "ldp", "x8, x2, [x0]"), (16, "b", "#4")])
    assert invocation_site(lower, 2, "x8", "x2") == 1
    lower.code[1] = (8, "b", "#0x10")
    with pytest.raises(Gap, match="immediate invocation"):
        invocation_site(lower, 2, "x8", "x2")


def test_private_spill_preserves_the_interface_pair(monkeypatch):
    lower, _ = interface_call(monkeypatch, "saved-argument", loop=True, slot_register=23)
    assert "open-interface-invocation" in lower.features


@pytest.mark.parametrize("count, pointer", [(8, 10), (10, 8)])
def test_permuted_search_registers_must_hold_through_both_edges(monkeypatch, count, pointer):
    lower, _ = interface_call(monkeypatch, slot_register=23)
    frame = Frame()
    frame.initialized = {0x3000}
    receiver = Value(0, "value", 64, nonnull=True)
    regs = dict(g20=receiver, g23=Value("literal-address", "", 64, address=0x3000))
    lower.memory("ldr", "x9, [x20]", regs, [], frame=frame)
    for i, args in {0: f"w{count}, [x9, #0x12a]", 2: f"x{count}, #0x102c",
                    3: f"x{pointer}, [x9, #0xb0]", 4: f"x{pointer}, x{pointer}, #8",
                    5: f"x11, [x{pointer}, #-8]", 8: f"x{count}, x{count}, #1",
                    9: f"x{pointer}, x{pointer}, #0x10", 15: f"w8, [x{pointer}]",
                    16: "w8, w8, #1", 17: "x8, x9, w8, sxtw #4"}.items():
        lower.code[i] = (*lower.code[i][:2], args)
    assert lookup(lower, 0, regs.copy(), frame, []) == 20
    lower.code[8] = (*lower.code[8][:2], "x9, x9, #1")
    with pytest.raises(Gap, match="offset search"):
        lookup(lower, 0, regs, frame, [])


@pytest.mark.parametrize("change", [None, "wrong-pad", "uncovered", "unknown", "spill"])
def test_lookup_and_invoke_need_independent_cleanup_proofs(monkeypatch, change):
    prepared = []
    proof = dict(kind="stack-finally", handlerRva=128, landingPad=120)
    handlers = {4: proof, 16: dict(proof, landingPad=124, handlerRva=132 if change == "wrong-pad" else 128)}
    region = SimpleNamespace(move=32, normal=64, handlers=handlers,
                             prepare=lambda pc, regs, frame: prepared.append(pc))
    lower = SimpleNamespace(cleanup_region=region, layout=SimpleNamespace(elf=None), features=set(),
                            exception_sites={}, call_bindings=[], code=[(4, "bl", "#0x200"),
                            (8, "ldp", "x8, x1, [x0]"), (12, "mov", "x0, x20"), (16, "blr", "x8")])

    def supported(owner, pos, regs):
        pc = owner.code[pos][0]
        if change == "unknown":
            return False
        owner.exception_sites[pc] = handlers[pc]
        return True

    monkeypatch.setattr(interface_setup, "scalar_exception_escapes", lambda *args: False)
    monkeypatch.setattr(interface_setup, "call_supported", supported)
    if change == "uncovered":
        del handlers[16]
    if change in ("uncovered", "unknown", "spill"):
        with pytest.raises(Gap, match="interface"):
            interface_setup.lookup_unwind(lower, 0, 1, 3, {}, Frame(), change == "spill")
        return
    interface_setup.lookup_unwind(lower, 0, 1, 3, {}, Frame(), False)
    entry = SimpleNamespace(lookup=4, invocation=3, helper=512)
    assert interface_setup.invocation_unwind(lower, entry, {}) == (change is None)
    assert prepared == [4] and set(lower.exception_sites) == {4, 16}
    assert bool(lower.call_bindings) == (change is None)


def test_count_register_is_live_during_scheduled_work(monkeypatch):
    lower, _ = interface_call(monkeypatch, slot_register=23)
    frame = Frame()
    frame.initialized = {0x3000}
    regs = dict(g20=Value(0, "value", 64, nonnull=True),
                g23=Value("literal-address", "", 64, address=0x3000))
    lower.memory("ldr", "x9, [x20]", regs, [], frame=frame)
    lower.code[0] = (0x1000, "ldrh", "w10, [x9, #0x12a]")
    lower.code[2] = (0x1008, "mov", "w10, wzr")
    with pytest.raises(Gap, match="search count"):
        lookup(lower, 0, regs, frame, [])
