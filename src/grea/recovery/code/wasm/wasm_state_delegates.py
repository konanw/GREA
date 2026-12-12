"""Exact fluent enum/delegate binding, with caller-reviewed IL2CPP helper ABI.

No delegate target is executed or claimed recovered by recognizing a binding.
Metadata identities and callable signatures are verified by the producer.
"""
from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_state_methods import field_at, expression


def call(binding):
    if binding['kind']=='direct':return [(0x10,binding['index'])]
    return [(0x41,binding['index']),(0x11,binding['typeIndex'],0)]


def recognize(body,fields,binding,*,registrations=1):
    code,n=instructions(body)
    if n or len(code)<25 or code[0][0]!=0x41:raise ValueError('Unsupported delegate binding shape')
    flag=code[0][1];prefix=[(0x41,flag),(0x2d,0,0),(0x45,),(0x04,)]
    if code[:4]!=prefix:raise ValueError('Missing exact metadata initialization guard')
    pos=4;addresses=[]
    for _ in range(registrations+1):
        if code[pos][0]!=0x41:raise ValueError('Expected delegate type/method metadata usage')
        addresses.append(code[pos][1]);pos+=1
        dispatch=call(binding['initializer'])
        if code[pos:pos+len(dispatch)]!=dispatch:raise ValueError('Metadata initializer differs')
        pos+=len(dispatch)
    tail=[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]
    if code[pos:pos+4]!=tail:raise ValueError('Metadata initialization has extra effects')
    pos+=4
    if code[pos]!=(0x20,0)or code[pos+1][0]!=0x41:raise ValueError('Expected enum state assignment')
    enum_value=code[pos+1][1];op,align,offset=code[pos+2];state=field_at(fields,offset,op,align,store=True)
    if state['storage']!='enum' and state.get('enumUnderlying') not in ('byte','sbyte','short','ushort','uint'):
        raise ValueError('Delegate mode field must be an exact i32 source enum')
    pos+=3;type_address=addresses[0];bindings=[]
    for method_address in addresses[1:]:
        expected=[(0x41,type_address),(0x28,2,0)]+call(binding['allocator'])+[(0x21,1),(0x20,1),(0x20,0),(0x41,method_address),(0x28,2,0),(0x20,0)]+call(binding['constructor'])+[(0x20,0),(0x20,1)]
        if code[pos:pos+len(expected)]!=expected:raise ValueError('Delegate allocation or closed receiver binding differs')
        pos+=len(expected);op,align,delegate_offset=code[pos];delegate=field_at(fields,delegate_offset,op,align,store=True)
        if delegate['storage']!='reference':raise ValueError('Delegate store differs')
        bindings.append(dict(methodAddress=method_address,fieldOffset=delegate_offset,delegateTarget=expression(delegate)));pos+=1
    if code[pos:]!=[(0x20,0),(0x0f,),(0x0b,)]:raise ValueError('Delegate return differs')
    return dict(fields=[offset]+[r["fieldOffset"]for r in bindings],bindings=bindings,typeAddress=type_address,methodAddress=method_address,
                stateSource=expression(state)+' = unchecked(('+state['type']+')('+str(enum_value)+'));',
                delegateTarget=expression(delegate))
