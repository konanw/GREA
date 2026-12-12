from copy import deepcopy

import pytest

from grea.recovery.code.wasm.wasm_projected_calls import (
    CHECK_PROJECTED_RECEIVER, PROJECTED_CALL, context_tail, fold_projected_calls, projected_parameters,
)
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower
from recovery.code.wasm.test_erased_receiver import run_managed


BUFFER = (0x28, 2, 8)
COUNT = (0x28, 2, 12)
PUSHES = [('field', BUFFER), ('parameter', 1), ('constant', 0), ('field', COUNT)]


def wrapper():
    return [(0x20, 0), BUFFER, (0x20, 1), (0x41, 0), (0x20, 0), COUNT,
            *context_tail(2, 8), (0x11, 3, 0), (0x0b,)]


def test_registered_body_must_prove_the_entire_projection_and_dispatch():
    code = wrapper()
    assert projected_parameters(code, 2, 8, 3) == PUSHES
    assert projected_parameters(code[:-1] + [(0x0f,), (0x0b,)], 2, 8, 3) == PUSHES
    for altered in ([(0x10, 0), *code], code[:2] + code[3:], code[:2] + [(0x20, 1)] + code[2:],
                    code[:-3] + [(0x28, 2, 12), *code[-2:]], code[:-2] + [(0x11, 3, 1), (0x0b,)]):
        assert projected_parameters(altered, 2, 8, 3) is None
    assert projected_parameters(code, 2, 12, 3) is None
    assert projected_parameters(code, 2, 8, 4) is None


def site():
    return [(0x20, 0), BUFFER, (0x21, 3), (0x20, 0), COUNT, (0x21, 4),
            (0x41, 200), (0x28, 2, 0), (0x21, 0),   # MethodInfo reuses the receiver local
            (0x20, 3), (0x20, 1), (0x41, 0), (0x20, 4), *context_tail(0, 8), (0x11, 3, 0)]


def fold(rows, initialized=frozenset({200})):
    def bind(address, offset, signature):
        if (address, offset, signature) == (200, 8, 3):
            return dict(pushes=PUSHES)
    return fold_projected_calls(rows, initialized, bind, local_webs)


def test_receiver_and_method_info_can_share_storage_after_the_last_original_receiver_read():
    rows = site()
    assert fold(rows) == [dict(pushes=PUSHES)]
    assert rows == [(0x20, 0), (CHECK_PROJECTED_RECEIVER, 0), (0x20, 1),
                    (0x41, 200), (0x28, 2, 0), (PROJECTED_CALL, 0)]


@pytest.mark.parametrize('index,substitute', [
    (1, [(0x28, 1, 8)]), (6, [(0x41, 201)]), (8, [(0x21, 3)]), (9, [(0x20, 4)]),
    (10, [(0x10, 9)]), (10, [(0x20, 0)]), (11, [(0x41, 1)]), (12, [(0x20, 3)]),
    (16, [(0x28, 2, 12)]), (-1, [(0x11, 4, 0)]),
])
def test_different_source_operands_or_effects_keep_the_original_site(index, substitute):
    rows = site()
    index %= len(rows)
    rows[index:index + 1] = substitute
    before = deepcopy(rows)
    assert fold(rows) == [] and rows == before


def test_spills_must_be_private_across_branch_boundaries_and_metadata_must_be_initialized():
    for local in (0, 3, 4):
        rows = [(0x02, site(), []), (0x20, local)]
        assert fold(rows) == []
    rows = site()
    assert fold(rows, set()) == []


def test_emitted_call_preserves_first_match_absence_and_null_receiver(tmp_path):
    number = dict(identity='int', storage='int', type='int', name='key')
    bag = dict(identity='generic:Bag<int>', storage='reference', type='Bag<int>', name='bag')
    usage = dict(kind='generic-method', metadataMethodIndex=42, methodSpecIndex=3,
                 classArguments=[dict(name='int')], methodArguments=[])
    target = dict(metadataMethodIndex=42, name='Find', owner='Bag<int>', static=False, parameters=[number],
                  result=number, receiverTypeName='Bag<int>', receiverIdentity=bag['identity'],
                  genericSpecification=dict(methodSpecIndex=3, classArguments=['int'], methodArguments=[]), evidence={})
    tail = '2000 280210 2802e000 280208'
    guard = '41012d0000450440 41c8011009 410141013a00000b'
    code = f'01027f {guard} 20002802082103 200028020c2104 41c8012802002100 2003 2001 4100 2004 {tail} {tail} 280204 110300 0b'
    def bind(address, offset, abi):
        assert (address, offset, abi) == (200, 8, 3)
        return dict(target=target, pushes=PUSHES, evidence=dict(tableSlot=5))
    result = lower(bytes.fromhex(code), {}, [bag, number], number, static=True, object_abi=True,
                   resolve_usage=lambda address: usage, initializer=dict(kind='direct', index=9, typeIndex=0),
                   projected_context=bind, call_signatures={3:dict(params=[0x7f] * 5, results=[0x7f])})
    assert result['dependenciesNotClaimedRestored'] == [42]
    ops = [op for op in result['stateIR']['operations'] if op['kind'] == 'inlined-generic-field-forwarder']
    assert len(ops) == 1 and ops[0]['tableSlot'] == 5
    source = result['source']
    assert source.index('throw new System.NullReferenceException()') < source.index('.@Find(')
    run_managed(tmp_path, '''
        class Bag<T> {
            public System.Collections.Generic.List<T> Items = new System.Collections.Generic.List<T>();
            public int Find(T key) { return Items.IndexOf(key); }
        }
        class Probe {
            static int Search(Bag<int> bag, int key) { ''' + source + ''' }
            static int Main() {
                var bag = new Bag<int>();
                bag.Items.AddRange(new[] { 8, 7, 8 });
                if (Search(bag, 8) != 0 || Search(bag, 7) != 1 || Search(bag, 9) != -1) return 1;
                try { Search(null, 9); } catch (System.NullReferenceException) { return 0; }
                return 2;
            }
        }''')
