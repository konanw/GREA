"""Prove a constructor's terminal direct-base call from its original identity.

Only a base-only constructor is lowered here. Field initialization before a base
call must not be silently moved to the C# constructor body (which runs after it).
"""
from grea.recovery.code.wasm.wasm_record_structures import instructions


def base_only(body, binding):
    code,locals_count=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    dispatch=binding['dispatch']
    tail=[(0x10,dispatch['index'])]if dispatch['kind']=='direct'else[(0x41,dispatch['index']),(0x11,dispatch['typeIndex'],0)]
    if locals_count or code!=[(0x20,0),(0x41,0),*tail,(0x0b,)]:
        raise ValueError('Constructor is not an exact base-only source call')
    return dict(kind='source-base-constructor',source='',fields=[],baseConstructor=binding,dependenciesNotClaimedRestored=[binding['metadataMethodIndex']])


def constant_fields(body, binding, fields):
    """Keep constant field initializers before the proven native base call."""
    code,local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    d=binding['dispatch'];tail=[(0x20,0),(0x41,0)]+([(0x10,d['index'])]if d['kind']=='direct'else[(0x41,d['index']),(0x11,d['typeIndex'],0)])+[(0x0b,)]
    if code[-len(tail):]!=tail:raise ValueError('Constant initializer lacks terminal base call')
    stack=[];locals_={};values={}
    for op,*a in code[:-len(tail)]:
        if op==0x20:
            if a[0]==0:stack.append(('this',0))
            elif a[0]in locals_:stack.append(locals_[a[0]])
            else:raise ValueError('Constructor initializer reads a parameter or unknown local')
        elif op in (0x41,0x42,0x43):stack.append(('i64'if op==0x42 else'f32'if op==0x43 else'i32',a[0]))
        elif op in (0x21,0x22):
            if not 2<=a[0]<2+len(local_types):raise ValueError('Constructor initializer rewrites source parameter')
            locals_[a[0]]=stack.pop()
            if op==0x22:stack.append(locals_[a[0]])
        elif op==0x88:
            shift=stack.pop();v=stack.pop()
            if shift[0]!=v[0]or v[0]!='i64':raise ValueError('Constructor constant shift ABI differs')
            stack.append(('i64',(v[1]&0xffffffffffffffff)>>(shift[1]&63)))
        elif op==0xa7:
            v=stack.pop()
            if v[0]!='i64':raise ValueError('Constructor constant wrap ABI differs')
            stack.append(('i32',v[1]&0xffffffff))
        elif op in (0x36,0x38,0x3a):
            v=stack.pop();base=stack.pop();f=fields.get(a[1]);bits=v[1]&0xffffffff
            if base[0]!='this'or not f or a[1]in values:raise ValueError('Constructor initializer receiver/field is unproved')
            if f['storage']=='float'and (op,a[0],v[0])in ((0x36,2,'i32'),(0x38,2,'f32')):expression='System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%bits
            elif f['storage']in ('int','uint','enum')and(op,a[0],v[0])==(0x36,2,'i32'):expression='unchecked(('+f['type']+')0x%08Xu)'%bits
            elif f['storage']=='bool'and(op,a[0],v[0])==(0x3a,0,'i32')and bits in (0,1):expression='true'if bits else'false'
            else:raise ValueError('Constructor initializer type or store width differs')
            values[a[1]]=dict(name=f['target'],expression=expression)
        else:raise ValueError('Constructor initializer is not constant field data')
    if stack or not values:raise ValueError('Constructor initializer stack or field set is incomplete')
    return dict(kind='source-field-initializers',source='\n'.join('this.@'+v['name']+' = '+v['expression']+';'for v in values.values()),fields=list(values),fieldInitializers=list(values.values()),baseConstructor=binding,dependenciesNotClaimedRestored=[binding['metadataMethodIndex']])
