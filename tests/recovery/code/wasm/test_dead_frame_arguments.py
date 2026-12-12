import pytest

from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed


INT = dict(identity='int', storage='int', type='int')
PAIR = dict(identity='17:4', storage='struct', type='Pair', typeDefinitionIndex=4,
            components={0:dict(INT,target='First'),4:dict(INT,target='Second')})
FP = (0x20, 1)
SIG = dict(params=[0x7f,0x7f],results=[0x7f])


def recover(*, argument_used=False, other_read=False, by_ref=False, overlapping=False,
            stack_globals=frozenset({0})):
    source = encode([(0x20,0),(0x28,2,0),(0x0b,)] if argument_used else
                    [(0x41,41),(0x21,0),(0x20,0),(0x0b,)],0)
    target = dict(static=True,owner='Fixture',name='Consume',metadataMethodIndex=3,
                  methodInfoUnused=True,parameters=[dict(PAIR,byRef='ref') if by_ref else PAIR],
                  result=INT,evidence=dict(segmentSha256='module',functionIndex=7,sha256='body'))
    rows = [(0x23,0),(0x41,16),(0x6b,),(0x21,1),FP,(0x24,0),
            FP,FP,(0x29,2,4 if overlapping else 8),(0x37,2,0),
            FP,FP,(0x10,7)]
    if other_read:
        rows += [FP,(0x28,2,0),(0x6a,)]
    rows += [FP,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]

    def unused_word(segment, fn, sha, index):
        assert (segment, fn, sha, index) == ('module', 7, 'body', 0)
        return unused_entry_parameter(source,index,branch_joins=True)

    return lower(encode(rows,1),{},[],INT,object_abi=True,static=True,
                 calls={('direct',7,0):target},
                 function_signature=lambda fn: SIG if fn == 7 else None,
                 verify_frame_reads=True, unused_word_argument=unused_word, stack_globals=stack_globals)


def test_unwritten_lanes_can_only_flow_to_a_dead_parameter(tmp_path):
    lifted = recover()
    op, = [op for op in lifted['stateIR']['operations'] if op['kind']=='dead-frame-argument-copy']
    assert op['lanes'] == [(8,0,8)] and op['wasmParameterIndex'] == 0
    assert lifted['source'].count('Fixture.@Consume(') == 1
    run_managed(tmp_path, '''struct Pair { public int First; public int Second; }
        class Fixture {
            static int calls;
            static int Consume(Pair ignored) { calls++; return 41; }
            static int Run() { BODY }
            static int Main() => Run()==41 && calls==1 ? 0 : 1;
        }'''.replace('BODY',lifted['source']))


@pytest.mark.parametrize('options', [
    dict(argument_used=True),dict(other_read=True),dict(by_ref=True),
    dict(overlapping=True),dict(stack_globals=frozenset()),
])
def test_dead_frame_argument_retains_unknown_reads_without_full_proof(options):
    with pytest.raises(ValueError,match='frame read'):
        recover(**options)
