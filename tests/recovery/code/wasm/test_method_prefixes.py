import hashlib

import pytest

from grea.recovery.code.wasm.wasm_method_prefixes import common_iteration, common_loop_entry, conditional_iteration
from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_state_ir import lower


def loop(value, *, result=17, condition=b'\x45', exit_label=1):
    # The original early trap for count==2 is distinct from the unavailable iteration.
    return (bytes.fromhex('0020004102460440000b024003402000')+condition+bytes((0x0d,exit_label,0x41,value))+
            bytes.fromhex('1a0c000b000b41')+bytes([result])+bytes.fromhex('0f0b'))


def lift(left,right):
    entries,functions = {},{}
    for i,body in enumerate((left,right)):
        record=dict(functionIndex=i,offset=0,bytes=len(body),typeSignature=dict(params=[127,127],results=[127]),
                    sha256=hashlib.sha256(body).hexdigest())
        entries[i,i,'same-module',i]=[]
        functions[i]=record,body,'same-module'
    return common_loop_entry(entries,functions,lambda _:None,lambda a:None,{'same-module':dict(globals=[])})


def test_iteration_gap_preserves_original_exit_and_original_trap():
    program,pins=lift(loop(3),loop(4))
    at=pins[0]['omittedBytes'][0]
    assert all(p['firstUnrecoveredInstruction']>p['loopInstruction'] for p in pins)
    assert program[at]==0 and pins[0]['sha256']!=pins[1]['sha256']
    integer=dict(identity='int',storage='int',type='int')
    result=lower(program,{},[dict(integer,name='count')],integer,static=True,object_abi=True,unrecovered_tail=(at,'iteration'))
    assert result['source'].count('new Grea.Recovery.GreaGapException')==1
    assert 'Original source unreachable instruction' in result['source'] and '17' in result['source']
    assert 'grea-gap' in result['requiredRuntimeSupport']
    with pytest.raises(ValueError,match='boundary'):
        lower(program,{},[dict(integer,name='count')],integer,static=True,object_abi=True,unrecovered_tail=(0,'iteration'))


def test_changes_to_guard_result_or_branch_target_are_not_shared():
    for other in (loop(4,result=18),loop(4,condition=b''),loop(4,exit_label=0)):
        with pytest.raises(ValueError):
            lift(loop(3),other)


def test_shared_conditional_preserves_else_and_checks_every_typed_implementation():
    def branched(value):
        # A conditional in the loop, followed by the original back edge.
        return loop(3).replace(bytes.fromhex('41031a0c00'),
            bytes.fromhex('2000044041')+bytes([value])+bytes.fromhex('1a0541091a0b0c00'))
    originals=[branched(3),branched(5)]
    _,rows=lift(*originals)
    functions={}
    for row,body in zip(rows,originals):
        functions[row['slot']]=(dict(row,offset=0,bytes=len(body)),body,row['segmentSha256'])
        program,arm=conditional_iteration(body,row)
        start,end=arm['omittedBytes']
        assert body[start:end]==bytes((0x41,3 if row['slot']==0 else 5,0x1a))
        assert program[start:]==b'\x00'+body[end:] and program[:start]==body[:start]
        ops,_=instructions(program,object_abi=True,typed_locals=True)
        assert (0x41,9) in ops and ops.count((0x00,))==3
    def typed(row,program,arm,target=25):
        body=dict(source='throw new Grea.Recovery.GreaGapException(0, "branch");',requiredRuntimeSupport=['grea-gap'],
                  dependenciesNotClaimedRestored=[25],stateIR=dict(operations=[dict(kind='call',metadataMethodIndex=target)]))
        return body,[dict(kind='method-context-call',contextIndex=3,metadataMethodIndex=target)]
    _,proof=common_iteration(rows,functions,typed)
    assert all(p['conditionInstruction']<p['firstUnrecoveredInstruction']<p['resumeInstruction'] for p in proof)
    with pytest.raises(ValueError,match='differ'):
        common_iteration(rows,functions,lambda row,p,a:typed(row,p,a,target=25+row['slot']))
    with pytest.raises(ValueError,match='conditional arm'):
        conditional_iteration(loop(3),lift(loop(3),loop(4))[1][0])
