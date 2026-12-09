"""Prove a static property returns an exact, unchanged range of source words."""
from grea.recovery.code.wasm.wasm_record_structures import instructions


def copied_static_offset(body, size, type_index, resolve_usage, initializer=None):
    """Accept only metadata initialization and a bit-exact static-to-result copy.

    Labels track individual source bits through LLVM's word packing. No source
    code is executed; arithmetic, other calls, branches and source stores fail.
    """
    if size not in range(4,65,4):raise ValueError('Unsupported static result size')
    code,locals_=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    if code[:1] and code[0][0]==0x41:
        flag=code[0][1]
        if code[:4]==[(0x41,flag),(0x2d,0,0),(0x45,),(0x04,)]:
            if initializer is None:raise ValueError('Static getter metadata helper is unbound')
            call=[(0x10,initializer['index'])]if initializer['kind']=='direct'else[(0x41,initializer['index']),(0x11,initializer['typeIndex'],0)]
            pos=4;count=0
            while pos<len(code) and code[pos][0]==0x41 and code[pos+1:pos+1+len(call)]==call:
                usage=resolve_usage(code[pos][1])
                if usage.get('kind')!='type-info' or usage['type'].get('typeDefinitionIndex')!=type_index:raise ValueError('Static getter metadata identity differs')
                pos+=1+len(call);count+=1
            if not count or code[pos:pos+4]!=[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]:raise ValueError('Static getter metadata guard has other effects')
            code=code[pos+4:]
    stack=[];values={0:('result',0)};written={};reads=set()
    def bits(v,width):
        if v[0]!='bits' or len(v[1])!=width:raise ValueError('Static getter bit width differs')
        return v[1]
    for op,*args in code:
        if op in (0x41,0x42):stack.append(('const',args[0],32 if op==0x41 else 64))
        elif op==0x20:
            if args[0]not in values:raise ValueError('Static getter reads unknown local')
            stack.append(values[args[0]])
        elif op in (0x21,0x22):
            if not 1<=args[0]<2+len(locals_):raise ValueError('Static getter writes unknown local')
            values[args[0]]=stack.pop()
            if op==0x22:stack.append(values[args[0]])
        elif op in (0x28,0x29,0x2a):
            align,offset=args;v=stack.pop()
            if v[0]=='const' and op==0x28 and (align,offset)==(2,0):
                usage=resolve_usage(v[1])
                if usage.get('kind')!='type-info' or usage['type'].get('typeDefinitionIndex')!=type_index:raise ValueError('Static getter class differs')
                stack.append(('klass',0))
            elif v[0]=='klass' and op==0x28 and (align,offset)==(2,92):stack.append(('static',0))
            elif v[0]=='static' and 0<=align<=(3 if op==0x29 else 2) and offset%4==0:
                width=64 if op==0x29 else 32;value=tuple(range(offset*8,offset*8+width));reads.update(value);stack.append(('bits',value))
            else:raise ValueError('Static getter reads outside proved words')
        elif op==0xad:stack.append(('bits',bits(stack.pop(),32)+(None,)*32))
        elif op==0xa7:stack.append(('bits',bits(stack.pop(),64)[:32]))
        elif op in (0x86,0x88):
            n=stack.pop();value=bits(stack.pop(),64)
            if n!=('const',32,64):raise ValueError('Static getter packing shift differs')
            stack.append(('bits',(None,)*32+value[:32]if op==0x86 else value[32:]+(None,)*32))
        elif op==0x84:
            right=bits(stack.pop(),64);left=bits(stack.pop(),64)
            if any(a is not None and b is not None for a,b in zip(left,right)):raise ValueError('Static getter packing overlaps')
            stack.append(('bits',tuple(a if a is not None else b for a,b in zip(left,right))))
        elif op in (0x36,0x37,0x38):
            width=64 if op==0x37 else 32;value=bits(stack.pop(),width);dest=stack.pop();align,offset=args
            if dest!=('result',0)or not 0<=align<=(3 if width==64 else 2)or offset<0 or offset*8+width>size*8:raise ValueError('Static getter writes outside result')
            for at,bit in enumerate(value,offset*8):
                if at in written:raise ValueError('Static getter overwrites result')
                written[at]=bit
        elif op==0x0b:
            if stack:raise ValueError('Static getter leaves operands')
        else:raise ValueError('Static getter has non-copy instructions')
    if set(written)!=set(range(size*8)):raise ValueError('Static getter result is incomplete')
    start=written[0]
    if start is None or start%32 or [written[i]for i in range(size*8)]!=list(range(start,start+size*8))or reads!=set(written.values()):raise ValueError('Static getter changes source bits')
    return start//8

def direct_static_read(body,type_index,load,resolve_usage,initializer=None,class_initializers=None):
    """Prove one unchanged static field read, preserving owner initialization.

    A caller may use the original property/method only for a read. Arbitrary
    private stores, ref/out locations, transforms and hidden context stay gaps.
    """
    from grea.recovery.code.wasm.wasm_record_structures import tree
    from grea.recovery.code.wasm.wasm_metadata_guards import rewrite
    if len(body)>256:raise ValueError('Static accessor exceeds proof budget')
    code,locals_=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    initialized=[];code=rewrite(tree(code),initializer,resolve_usage,initialized)
    if code[-1:]==[(0x0f,)]:code=code[:-1]
    stack=[];values={};reads=[];init=[]
    field_type={0x29:0x7e,0x2a:0x7d,0x2b:0x7c}.get(load[0],0x7f)
    local_types=(0x7f,)+tuple(locals_)
    for op,*args in code:
        if op==0x41:stack.append(('constant',args[0]))
        elif op in (0x21,0x22):
            if not 0<=args[0]<1+len(locals_):raise ValueError('Static accessor local outside signature')
            value=stack.pop()
            if local_types[args[0]]!=(field_type if value[0]=='field'else 0x7f):raise ValueError('Static accessor local ABI differs')
            values[args[0]]=value
            if op==0x22:stack.append(value)
        elif op==0x20:
            if args[0]not in values:raise ValueError('Static accessor reads hidden context')
            stack.append(values[args[0]])
        elif op in (0x10,0x11):
            if reads:raise ValueError('Static accessor initializes after reading value')
            if op==0x10:key=('direct',args[0],0)
            else:
                slot=stack.pop()
                if args[1]!=0 or slot[0]!='constant':raise ValueError('Static accessor has dynamic call')
                key=('indirect',slot[1],args[0])
            binding=(class_initializers or{}).get(key)
            if not binding or type_index not in binding['allowedTypes']or stack.pop()!=('class',type_index):raise ValueError('Static accessor calls non-owner initializer')
            init.append(binding['sourceHelper'])
        elif op in (0x28,0x29,0x2a,0x2b,0x2c,0x2d,0x2e,0x2f):
            v=stack.pop();align,offset=args
            if v[0]=='constant'and(op,align,offset)==(0x28,2,0):
                usage=resolve_usage(v[1])
                if usage.get('kind')!='type-info'or usage['type'].get('typeDefinitionIndex')!=type_index:raise ValueError('Static accessor class identity differs')
                stack.append(('class',type_index))
            elif v==('class',type_index)and(op,align,offset)==(0x28,2,92):stack.append(('static',type_index))
            elif v==('static',type_index)and(op,align)==tuple(load)and offset>=0:
                if reads:raise ValueError('Static accessor reads several values')
                reads.append(offset);stack.append(('field',offset))
            else:raise ValueError('Static accessor reads outside exact field')
        else:raise ValueError('Static accessor has extra effects or transforms')
    if len(reads)!=1 or stack!=[('field',reads[0])]:raise ValueError('Static accessor return differs')
    return dict(offset=reads[0],classInitialization=init,metadataInitializers=initialized)
