"""Bounded forwarding proofs preserve the wrapper's actual WASM contract."""
import pytest
from grea.recovery.code.wasm.wasm_call_adapters import identify


def proof(body,params=(0x7f,0x7f),results=(0x7f,),callee_params=(0x7f,0x7f,0x7f),callee_results=(0x7f,)):
    return identify(bytes.fromhex(body),dict(params=list(params),results=list(results)),lambda fn:dict(params=list(callee_params),results=list(callee_results))if fn==7 else None)


def test_fixed_arguments_and_discarded_results_are_independent():
    r=proof('0020004101200110070f0b')
    assert r['arguments']==[dict(parameter=0),dict(constant=1,wasmType=0x7f),dict(parameter=1)]
    assert not r['resultDropped']
    r=proof('0020004101200110071a0b',results=())
    assert r['resultDropped'] and r['inputSignature']['results']==[]


def test_argument_reordering_duplication_and_unused_inputs_are_explicit():
    r=proof('002001200110070b',callee_params=(0x7f,0x7f))
    assert r['arguments']==[dict(parameter=1),dict(parameter=1)]
    r=proof('002001200010070b',callee_params=(0x7f,0x7f))
    assert r['arguments']==[dict(parameter=1),dict(parameter=0)]
    r=proof('00427f200010070b',params=(0x7f,),callee_params=(0x7e,0x7f))
    assert r['arguments'][0]==dict(constant=-1,wasmType=0x7e)


@pytest.mark.parametrize('body',[
    '0020004101200110080b', # Unknown callee.
    '00200041012001100710070b', # Additional call/effect.
    '00200041012001100741000b', # Replaced result.
    '0020002802004101200110070b', # Memory read inside wrapper.
    '002000410136020020004101200110070b', # Memory write.
    '00200041012001100704400b0b', # Conditional result use.
    '01017f20004101200110070b', # Declared temporary.
    '0020004101200310070b', # Missing input parameter.
    '0020004101200110071a1a0b', # Extra drop.
    '0020004101200110070f41000b', # Unreachable tail.
    '0020004101200141071100000b', # Dynamic/indirect call is outside this proof.
    '0020004201200110070b', # Constant width differs.
])
def test_wrappers_with_unproved_instructions_or_types_are_rejected(body):
    assert proof(body) is None


def test_result_and_parameter_abi_must_match_the_entire_wrapper():
    body='0020004101200110070b'
    assert proof(body,params=(0x7e,0x7f))is None
    assert proof(body,results=())is None
    assert proof(body,callee_results=())is None
    assert proof(body,callee_params=(0x7f,0x7f))is None
    assert proof('0020004101200110071a0b',results=(0x7f,))is None
    assert proof('0020004101200110071a0b',results=(),callee_results=())is None


def test_indirect_wrapper_requires_a_fixed_slot_and_the_declared_indirect_abi():
    outer = dict(params=[127, 127], results=[127])
    inner = dict(params=[127, 127, 127], results=[127])

    def bind(slot, type_index):
        return inner if (slot, type_index) == (7, 2) else None

    def read(tail, resolve=bind):
        return identify(bytes.fromhex('00200041012001'+tail+'0b'), outer, lambda _: None, table_signature=resolve)

    result = read('4107110200')
    assert result['tableSlot'] == 7 and result['typeIndex'] == 2
    assert result['calleeSignature'] == inner
    assert result['arguments'] == [dict(parameter=0), dict(constant=1, wasmType=127), dict(parameter=1)]
    assert read('4107110200', lambda *_: None) is None
    assert read('4107110300') is None
    assert read('4107110201') is None
    assert read('2000110200') is None


def ordered_call():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    integer=dict(identity='int',storage='int',type='int')
    signature=dict(params=[0x7f]*3,results=[0x7f])
    adapter=identify(bytes.fromhex('00200120002001410010090b'),signature,lambda fn:dict(params=[0x7f]*4,results=[0x7f])if fn==9 else None)
    adapter.update(source=dict(functionIndex=8),callee=dict(functionIndex=9))
    left=dict(metadataMethodIndex=6,name='Left',owner='Example.Host',static=True,parameters=[],result=integer,evidence={})
    right=dict(left,metadataMethodIndex=7,name='Right')
    target=dict(left,metadataMethodIndex=9,name='Apply',parameters=[integer]*3,callAdapter=adapter)
    return lower(bytes.fromhex('004100100641001007410010080b'),{},[],integer,object_abi=True,static=True,calls={('direct',6,0):left,('direct',7,0):right,('direct',8,0):target})


def test_ir_argument_map_uses_prior_snapshots_without_repeating_operand_calls():
    r=ordered_call();source=r['source']
    assert source.count('.@Left()')==source.count('.@Right()')==1
    assert source.index('.@Left()')<source.index('.@Right()')<source.index('.@Apply(')
    assert r['dependenciesNotClaimedRestored']==[6,7,9]
