"""Stage contracts of the state IR lowering: instruction handler groups and the call pipeline.

These drive real `lower()` calls on tiny bodies and observe the stage methods, so they check which stage claims an
instruction and in what order, independent of the attributes a stage reads.
"""
import pytest

from grea.recovery.code.wasm import wasm_state_ir
from grea.recovery.code.wasm.wasm_state_ir import _Lower, _SeqState, lower
from grea.recovery.code.wasm.wasm_state_ir_call_ops import CallOps, _CallState
from grea.recovery.code.wasm.wasm_state_ir_values import OP_CONTINUE, OP_UNHANDLED
from recovery.code.wasm.test_wasm_state_ir import HELPER, VOID, object_ir
from recovery.code.wasm.test_wasm_state_methods import field

HANDLERS = ('stack_op', 'call_op', 'memory_op', 'control_op')
PHASES = ('call_key', 'allocation_call', 'exception_call', 'memory_call', 'type_check_call',
          'call_target', 'call_arguments', 'call_receiver', 'call_expression', 'call_result')
TARGET = dict(metadataMethodIndex=17, owner='Original.Owner', name='Run', static=False,
              parameters=[dict(identity='int', storage='int', type='int')],
              result=dict(identity='int', storage='int', type='int'), evidence=dict(sha256='a' * 64))
CALLS = {('direct', 7, 0): TARGET, ('indirect', 12, 3): TARGET}
DIRECT = '0020004105410010070b'         # this, 5, MethodInfo 0, call 7
INDIRECT = '00200041054100410c1103000b'  # this, 5, MethodInfo 0, slot 12, call_indirect type 3


def spy(monkeypatch, owner, names, log, detail=None):
    for name in names:
        original = getattr(owner, name)

        def wrapped(self, st, *rest, _name=name, _original=original):
            flow = _original(self, st, *rest)
            log.append((_name, st.op, 'unhandled' if flow is OP_UNHANDLED else 'continue' if flow is OP_CONTINUE
                        else 'done', detail(st, *rest) if detail else None))
            return flow
        monkeypatch.setattr(owner, name, wrapped)


def claims(log):
    """op -> handler that lowered it, with the handlers that declined it first."""
    seen, out = [], []
    for name, op, flow, _ in log:
        seen.append(name)
        if flow != 'unhandled':
            out.append((op, tuple(seen)))
            seen = []
    return out


def test_each_instruction_goes_to_the_handler_groups_in_order_until_one_claims_it(monkeypatch):
    log = []
    spy(monkeypatch, _Lower, HANDLERS, log)
    lower(bytes.fromhex(DIRECT), {}, [], TARGET['result'], calls=CALLS)
    assert claims(log) == [
        (0x20, ('stack_op',)),                                   # local.get
        (0x41, ('stack_op', 'call_op', 'memory_op')),           # i32.const
        (0x41, ('stack_op', 'call_op', 'memory_op')),
        (0x10, ('stack_op', 'call_op')),                         # call
    ]
    assert all(flow != 'unhandled' or name != 'control_op' for name, _, flow, _ in log), 'control_op ends the chain'


def test_an_ordinary_call_runs_every_phase_once_in_order(monkeypatch):
    log = []
    spy(monkeypatch, CallOps, PHASES, log)
    r = lower(bytes.fromhex(DIRECT), {}, [], TARGET['result'], calls=CALLS)
    assert [name for name, *_ in log] == list(PHASES)
    assert {flow for _, _, flow, _ in log} == {'done'}
    assert 'this.@Run(unchecked((int)(5)))' in r['source']


@pytest.mark.parametrize('body,key', [(DIRECT, ('direct', 7, 0)), (INDIRECT, ('indirect', 12, 3))])
def test_the_callee_key_names_the_call_form(monkeypatch, body, key):
    log = []
    spy(monkeypatch, CallOps, ['call_key'], log, detail=lambda st, cs: cs.key)
    lower(bytes.fromhex(body), {}, [], TARGET['result'], calls=CALLS)
    assert [detail for *_, detail in log] == [key]


def test_a_runtime_helper_call_ends_the_pipeline_at_its_phase(monkeypatch):
    ctor = dict(metadataMethodIndex=30, name='.ctor', owner='Game.Thing', static=False,
                parameters=[dict(identity='int', storage='int', type='int')], result=VOID, evidence={},
                constructor=True, receiverIdentity='18:12', receiverTypeIndex=12)
    options = dict(calls={('direct', 6, 0): ctor}, allocators={('direct', 5, 0): dict(sourceHelper=HELPER)},
                   allocation_facts=lambda ti: dict(valueType=False, abstract=False, generic=False))
    log = []
    spy(monkeypatch, CallOps, PHASES, log, detail=lambda st, cs: cs.key)
    # allocate (helper 5) -> tee local -> constructor 6 -> this.Item = local
    r = object_ir('01017f' + '41e40028020010052202' + '410741001006' + '200020023602080b',
                  {8: field('reference', '18:12', 'Item', 'Game.Thing')}, **options)
    assert 'new Game.Thing(unchecked((int)(7)))' in r['source']
    allocation = [(name, flow) for name, _, flow, key in log if key == ('direct', 5, 0)]
    assert allocation == [('call_key', 'done'), ('allocation_call', 'continue')]
    # The constructor of the pending allocation becomes the `new` expression where its receiver is bound.
    constructor = [(name, flow) for name, _, flow, key in log if key == ('direct', 6, 0)]
    assert constructor == [(name, 'done') for name in PHASES[:PHASES.index('call_receiver')]] + [('call_receiver', 'continue')]


def test_each_call_instruction_gets_fresh_call_state(monkeypatch):
    states = []
    original = CallOps.call_key

    def record(self, st, cs):
        states.append((cs, hasattr(cs, 'target')))
        return original(self, st, cs)
    monkeypatch.setattr(CallOps, 'call_key', record)
    body = '0020004105410010071a' + '2000410641001007' + '0b'  # two calls, the first result dropped
    lower(bytes.fromhex(body), {}, [], TARGET['result'], calls=CALLS)
    assert len(states) == 2 and states[0][0] is not states[1][0]
    assert [had_target for _, had_target in states] == [False, False]


@pytest.mark.parametrize('state', [_SeqState, _CallState])
def test_stage_state_rejects_names_it_does_not_declare(state):
    with pytest.raises(AttributeError):
        state().not_a_declared_local = 1


def test_wasm_state_ir_keeps_the_names_other_modules_import():
    for name in ('lower', '_lower', 'local_webs', 'csharp_type', 'ELEMENT_SIZES', 'Value', 'FLATTEN_BRANCH_DEPTH'):
        assert hasattr(wasm_state_ir, name), name
