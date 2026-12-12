import pytest

from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_state_ir_calls import dead_hidden_argument_targets
from recovery.code.wasm.test_erased_receiver import run_managed


REFERENCE = dict(storage='reference', identity='18:1', type='object')
COUNT = dict(storage='int', identity='int', type='int', name='count')


def recovers_loop(initializer, *, split):
    # A result path can branch over the entire loop with the initial zero.
    # The loop itself uses the same local as a counter. It can replace that
    # counter with a reference only on an edge that exits the loop entirely.
    code = bytes.fromhex(
        '01017f024041' + initializer + '2103'
        '2000450d0002400340'
        '200320004e0d01'
        '20010440200121030c030b'
        '200341016a21030c000b0b'
        '410021030b20030b'
    )
    return lower(code, {}, [COUNT, dict(REFERENCE, name='item')], REFERENCE,
                 static=True, object_abi=True, force_definition_webs=True,
                 split_zero_locals=True, split_zero_assignments=split)


def test_literal_zero_can_feed_an_index_and_a_reference_result(tmp_path):
    with pytest.raises(ValueError):
        recovers_loop('00', split=False)
    result = recovers_loop('00', split=True)
    run_managed(tmp_path, '''
class Program {
    static object Run(int count, object item) { BODY }
    static int Main() {
        var item = new object();
        return Run(0, item) == null && Run(4, null) == null &&
            object.ReferenceEquals(Run(1, item), item) ? 0 : 1;
    }
}
'''.replace('BODY', result['source']))


def test_nonzero_shared_definition_is_not_retyped_as_a_reference():
    with pytest.raises(ValueError):
        recovers_loop('01', split=True)


def test_live_managed_reference_cannot_be_used_as_a_signed_ordering_operand():
    code = bytes.fromhex('0020012000480b')
    with pytest.raises(ValueError, match='reference ordering is invalid'):
        lower(code, {}, [COUNT, dict(REFERENCE, name='item')],
              dict(storage='bool', identity='bool', type='bool'), static=True, object_abi=True,
              split_zero_locals=True, split_zero_assignments=True)


def folded_context_loop(*, unused):
    # A compiler-folded call consumes a word previously used for a managed
    # reference on the first iteration, and for an integer on subsequent ones.
    code = bytes.fromhex(
        '01017f20002103'
        '0240034020002003100741002103'
        '034020032001480440200341016a21030c010b0b'
        '2001450d01200141016b21010c000b0b20030b'
    )
    item = dict(REFERENCE, type='Probe', typeDefinitionIndex=1, name='item')
    target = dict(metadataMethodIndex=7, name='Observe', owner='Probe', static=False,
                  receiverTypeIndex=1, result=dict(identity='void', storage='void', type='void'),
                  parameters=[], evidence={}, methodInfoUnused=True)
    alternate = dict(target, metadataMethodIndex=8, owner='Other', receiverTypeIndex=2,
                     methodInfoUnused=unused)
    calls = {('direct', 7, 0): dict(foldedCandidates=[target, alternate], foldedIdentities=2)}
    return lower(code, {}, [item, COUNT], COUNT, static=True, object_abi=True, calls=calls,
                 receiver_compatible=lambda a, b: a == b)


def test_folded_call_dead_context_does_not_join_reference_and_integer_lifetimes(tmp_path):
    lifted = folded_context_loop(unused=True)
    marker = next(op for op in lifted['stateIR']['operations'] if op['kind']=='unused-hidden-local-read')
    assert marker['foldedMetadataMethodIndices'] == [7, 8]
    assert lifted['dependenciesNotClaimedRestored'] == [7]
    run_managed(tmp_path, '''
class Probe {
    int calls;
    public void Observe() { calls++; }
    static int Run(Probe item, int count) { BODY }
    static int Main() {
        var item = new Probe();
        return Run(item, 3) == 0 && item.calls == 4 ? 0 : 1;
    }
}
'''.replace('BODY', lifted['source']))


def test_a_candidate_with_live_context_prevents_erasure():
    with pytest.raises(ValueError, match='reference ordering is invalid|control-flow local type differs'):
        folded_context_loop(unused=False)


@pytest.mark.parametrize('override', [
    dict(callAdapter={'proof': True}), dict(forwardedCall={'proof': True}),
    dict(invoker=True), dict(genericSpecification={'proof': True}),
    dict(methodInfoParameter=False),
])
def test_last_native_operand_must_be_the_bound_unused_context(override):
    candidate = dict(metadataMethodIndex=7, methodInfoUnused=True, **override)
    assert dead_hidden_argument_targets(dict(foldedCandidates=[candidate]), include_folded=True) == ()
