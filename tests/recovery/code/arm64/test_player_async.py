from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import player_async, player_eh
from grea.recovery.code.arm64.frame import PlayerFrame
from grea.recovery.code.arm64.layout import Field, Gap
from grea.recovery.code.arm64.player_blocks import Blocks
from grea.recovery.code.arm64.player_calls import Operand, number
from grea.recovery.code.arm64.player_flow import PlayerFlow


@pytest.mark.parametrize("mutation", [None, "different builder", "missing zero", "different start state"])
def test_materializes_only_proven_async_state(monkeypatch, mutation):
    fields = {
        0: Field(0, 0, "state", "int", 0),
        8: Field(1, 0, "builder", 1, 8),
        40: Field(2, 0, "captured", "int", 40),
        48: Field(3, 0, "local", "string", 48),
    }
    layout = SimpleNamespace(
        field_map=lambda kind: fields, names={0: ("Example", "StateMachine")},
        fields=[{"name": "<>1__state"}, {"name": "<>t__builder"},
                {"name": "captured", "typeIndex": 5}, {"name": "local", "typeIndex": 6}],
        is_ref=lambda kind: kind == "string",
    )
    monkeypatch.setattr(player_async, "value_size", lambda layout, kind: 56 if kind == 0 else 32)
    frame = PlayerFrame()
    frame.adjust(-64)
    frame.store(-64, 56, number(0, 448))
    frame.store(-64, 4, number(0 if mutation == "different start state" else -1, 32))
    frame.store(-56, 16, Operand("recordPart", "builder", (1, 0), 128))
    frame.store(-40, 16, Operand("recordPart", "other" if mutation == "different builder" else "builder", (1, 16), 128))
    frame.store(-24, 4, Operand("int", "capturedArgument", width=32))
    if mutation == "missing zero":
        del frame.slots[(-9, 1)]
    flow = SimpleNamespace(
        layout=layout, frame=frame, registration=SimpleNamespace(kind={5: "int", 6: "string"}.__getitem__),
        fields=set(), lines=[], counter=0,
    )
    args = (flow, 0, 1, Operand("stack", data=-64), Operand("stack", data=-56))
    if mutation:
        with pytest.raises(Gap):
            player_async.initial_state(*args)
        assert not flow.lines and not flow.fields
    else:
        assert player_async.initial_state(*args) == ("nativeStateMachine1", "GreaCompiler_StateField_t_builder")
        assert flow.lines == [
            "global::Example.StateMachine nativeStateMachine1 = new global::Example.StateMachine { "
            "GreaCompiler_StateField_1_state = -1, GreaCompiler_StateField_t_builder = builder, captured = capturedArgument };"
        ]
        assert flow.fields == {0, 1, 2}


def test_exception_continuation_uses_pre_call_frame(monkeypatch):
    site = (100, 104, 200, 1)
    monkeypatch.setattr(player_eh, "catch_return", lambda flow, site: False)
    monkeypatch.setattr(player_eh, "empty_catch_continuation", lambda flow, site: (400, {"g20"}))
    frame = PlayerFrame()
    frame.adjust(-16)
    frame.store(-16, 4, number(1, 32))
    graph = Blocks.__new__(Blocks)
    flow = graph.flow = SimpleNamespace(
        eh=[site], targets={300: {"name": "Resolve"}}, lines=[], method={"index": 1}, helpers={},
        regs={"g0": Operand("string", "argument"), "g19": Operand(5, "this"), "g20": Operand("int", "scratch", width=32)},
        frame=frame, guards=set(), handled_sites=set(),
    )
    flow.clobber = lambda: PlayerFlow.clobber(flow)

    def region(start, stop, depth):
        flow.lines.append("int nativeValue1 = Helper.Resolve();")
        flow.frame.store(-16, 4, number(2, 32))
        flow.regs["g0"] = Operand("int", "nativeValue1", width=32)

    def edge(destination):
        assert destination == 400
        assert flow.frame.load(-16, 4) == number(1, 32)
        assert flow.regs == {"g19": Operand(5, "this")}
        flow.lines.append("goto continueAfterCatch;")

    flow.region = region
    graph.edge = edge
    graph.instruction(100, "bl", "#300")
    assert "    goto continueAfterCatch;" in flow.lines
    assert flow.frame.load(-16, 4) == number(2, 32)
    assert flow.regs["g0"].text == "nativeValue1"
    assert flow.handled_sites == {200}
