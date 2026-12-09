"""Exact allocation + state/captured-this initialization of an iterator object."""
from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_state_delegates import call


def recognize(body,binding,resolve_usage,describe):
    code,local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    if local_types:raise ValueError('Iterator factory local ABI unsupported')
    if len(code)<12 or code[0][0]!=0x41:raise ValueError('Iterator factory metadata guard missing')
    flag=code[0][1];init=call(binding['initializer'])
    if code[:4]!=[(0x41,flag),(0x2d,0,0),(0x45,),(0x04,)]:raise ValueError('Iterator factory guard differs')
    address=code[4][1]if code[4][0]==0x41 else None
    prefix=[*code[:5],*init,(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]
    if code[:len(prefix)]!=prefix:raise ValueError('Iterator factory initializer has additional effects')
    usage=resolve_usage(address)
    if usage['kind']!='type-info':raise ValueError('Iterator allocation lacks type identity')
    desc=describe(usage['type'].get('typeDefinitionIndex'));state=desc['state'];capture=desc['capture'];tail=code[len(prefix):];allocation=[(0x41,address),(0x28,2,0),*call(binding['allocator']),(0x21,1)]
    if tail[:len(allocation)]!=allocation:raise ValueError('Iterator allocation dispatch differs')
    tail=tail[len(allocation):]
    if len(tail)!=9 or tail[:1]!=[(0x20,1)]or tail[1][0]!=0x41 or tail[2:]!=[(0x36,2,state['offset']),(0x20,1),(0x20,0),(0x36,2,capture['offset']),(0x20,1),(0x0f,),(0x0b,)]:raise ValueError('Iterator factory stores/return differ')
    value=tail[1][1]
    return dict(kind='iterator-factory',source='return new '+desc['nativeType']+'('+str(value)+') { @'+capture['target']+' = this };',fields=[],dependenciesNotClaimedRestored=[desc['constructorMethodIndex']],iteratorFactory=dict(typeIndex=desc['typeIndex'],nativeType=desc['nativeType'],constructorMethodIndex=desc['constructorMethodIndex'],stateField=state,captureField=capture,initialState=value,allocationBinding=binding,typeUsage=usage))
