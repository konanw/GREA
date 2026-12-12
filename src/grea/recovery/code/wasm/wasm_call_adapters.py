"""Prove a small WASM wrapper's exact argument map and discarded result.

This identifies no managed method by itself. The caller must bind the one
callee to source metadata (including the generic method specification).
"""
from grea.recovery.code.wasm.wasm_record_structures import instructions


def identify(body, signature, callee_signature, *, table_signature=None):
    if len(body)>192 or len(signature['params'])>16 or len(signature['results'])>1:return None
    try:code,locals_=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    except (ValueError,IndexError):return None
    if locals_:return None
    if code[-2:]==[(0x0f,),(0x0b,)]:code=code[:-2]+[(0x0b,)]
    calls=[i for i,r in enumerate(code)if r[0] in (0x10,0x11)]
    if len(calls)!=1:return None
    at=calls[0]
    call=code[at]
    operand_end=at
    if call[0]==0x10:
        target=dict(functionIndex=call[1]);callee=callee_signature(call[1])
    elif table_signature and at and code[at-1][0]==0x41 and call[2]==0:
        target=dict(tableSlot=code[at-1][1],typeIndex=call[1])
        callee=table_signature(target['tableSlot'],target['typeIndex'])
        operand_end-=1
    else:
        return None
    if not callee or len(callee['params'])>16 or len(callee['results'])>1:return None
    dropped=code[at+1:]==[(0x1a,),(0x0b,)]
    if code[at+1:]!=([(0x1a,),(0x0b,)]if dropped else[(0x0b,)]):return None
    if dropped:
        if signature['results'] or len(callee['results'])!=1:return None
    elif signature['results']!=callee['results']:return None
    if operand_end!=len(callee['params']):return None
    arguments=[]
    for row,want in zip(code[:operand_end],callee['params']):
        if row[0]==0x20:
            index=row[1]
            if not 0<=index<len(signature['params'])or signature['params'][index]!=want:return None
            arguments.append(dict(parameter=index))
        elif row[0]in (0x41,0x42) and want=={0x41:0x7f,0x42:0x7e}[row[0]]:
            arguments.append(dict(constant=row[1],wasmType=want))
        else:return None
    return dict(target,inputSignature=signature,calleeSignature=callee,arguments=arguments,resultDropped=dropped)
