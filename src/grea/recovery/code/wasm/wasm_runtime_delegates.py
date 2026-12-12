"""Bind managed-runtime delegate declarations to their original wasm32 construction and invocation."""
from functools import lru_cache
import struct

from .wasm_record_structures import instructions


def require(ok):
    if not ok:
        raise ValueError('Unrecognized runtime delegate contract')


def signature(resolver, method):
    raw = resolver.raw_metadata
    start, size = struct.unpack_from('<II', raw, 8+10*8)
    first, count = method['parameterStart'], method['parameterCount']
    require(not count or 0 <= first and (first+count)*12 <= size)
    params = [struct.unpack_from('<i',raw,start+(first+n)*12+8)[0] for n in range(count)]
    return [resolver.registered_type(i) for i in (method['returnTypeIndex'],*params)]


def enum_underlying_kind(resolver, descriptor):
    """Bind an enum lane to its unique registered instance value__ field."""
    metadata = resolver.metadata
    definition = metadata['types'][descriptor['typeDefinitionIndex']]
    require(definition['genericContainerIndex'] < 0)
    parent = resolver.registered_type(definition['parentTypeIndex'])
    require(parent['typeKind'] == 18 and not parent.get('byRef') and not parent.get('pinned'))
    base = metadata['types'][parent['typeDefinitionIndex']]
    require((base['namespace'], base['name']) == ('System', 'Enum'))
    start = definition['fieldStart']
    end = start + definition['fieldCount']
    require(0 <= start < end <= len(metadata['fields']))
    instance = []
    for field in metadata['fields'][start:end]:
        registered = resolver.registered_type(field['typeIndex'])
        if not resolver.image.word(registered['address'] + 4) & 0x10:
            instance.append((field['name'], registered))
    require(len(instance) == 1)
    name, underlying = instance[0]
    require(name == 'value__' and underlying['typeKind'] in range(4, 12)
            and not underlying.get('byRef') and not underlying.get('pinned'))
    return underlying['typeKind']


def scalar(resolver, descriptor):
    require(not descriptor.get('byRef') and not descriptor.get('pinned'))
    kind = descriptor['typeKind']
    if kind == 17:
        kind = enum_underlying_kind(resolver, descriptor)
    if kind == 1:
        return []
    if kind in (10,11,12,13):
        return [{10:126,11:126,12:125,13:124}[kind]]
    require(kind in (2,3,4,5,6,7,8,9,14,18,24,25,28,29))
    return [127]


def delegate_layout(resolver):
    md = resolver.metadata
    bases = [t for t in md['types'] if (t['namespace'],t['name'])==('System','Delegate')]
    require(len(bases)==1)
    t = bases[0]
    image = resolver.image
    count, table = image.words(resolver.registration+40,2)
    require(count==len(md['types']) and table)
    offsets = image.words(image.word(table+4*t['index']),t['fieldCount'])
    fields = {f['name']:(offset,resolver.registered_type(f['typeIndex'])['typeKind'])
              for f,offset in zip(md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']],offsets)}
    names = ('method_ptr','invoke_impl','m_target','method','extra_arg','method_code')
    require(all(n in fields and fields[n][1]==(28 if n=='m_target' else 24) for n in names))
    result = {n:fields[n][0] for n in names}
    require(len(set(result.values()))==len(names) and all(8<=v<=256 and v%4==0 for v in result.values()))
    return result


def checked_invoke(ops, body, arity, layout):
    receiver, method, impl = (layout[n] for n in ('method_code','method','invoke_impl'))
    forward = [(32,0),(40,2,receiver),*[(32,i+1) for i in range(arity)],(32,0),(40,2,method),(32,0),(40,2,impl)]
    require(ops[:len(forward)]==forward)
    tail = ops[len(forward):]
    if tail and tail[0][0]==36:
        require(tail[:2]==[(36,tail[0][1]),(35,tail[0][1])])
        tail=tail[2:]
    require(tail==[(17,body['typeIndex'],0)]+([(15,)] if body['typeSignature']['results'] else [])+[(11,)])


def checked_constructor(ops, arity, layout, table, source_function, image, invoke_abi):
    pos=0
    def take(*rows):
        nonlocal pos
        require(ops[pos:pos+len(rows)]==list(rows))
        pos+=len(rows)

    def operand(op):
        nonlocal pos
        require(pos<len(ops) and len(ops[pos])==2 and ops[pos][0]==op)
        value=ops[pos][1]
        pos+=1
        return value

    trampolines=[]
    def write_slot(offset):
        take((32,0))
        slot=operand(65)
        target=table.get(slot)
        require(target and target[0]['typeSignature']==invoke_abi)
        take((54,2,offset))
        trampolines.append(dict(slot=slot,functionIndex=target[0]['functionIndex'],segmentSha256=target[2],sha256=target[0]['sha256']))

    def compare_count(n):
        take((32,3))
        if n:
            take((65,n),(70,))
        else:
            take((69,))
        take((4,))

    def bind_target():
        for source,target in (('method_ptr','invoke_impl'),('m_target','method_code')):
            take((32,0),(32,0),(40,2,layout[source]),(54,2,layout[target]))

    # The IL2CPP v29 MethodInfo layout is distinct from the serialized delegate fields.
    take((2,),(32,2),(45,0,47),(65,2),(113,),(4,),(32,2),(65,60),(65,4))
    mode=operand(65)
    require(mode>0)
    take((40,2,0),(27,),(106,),(40,2,0),(33,3),(12,1),(11,),(32,2),(40,2,4),(33,3),(11,))
    for local,name in ((2,'method'),(3,'method_ptr'),(1,'m_target')):
        take((32,0),(32,local),(54,2,layout[name]))
    take((32,2),(45,0,46),(33,3),(32,0),(32,0),(54,2,layout['method_code']),
         (2,),(2,),(32,2),(45,0,40),(65,16),(113,),(4,),
         (32,2),(45,0,47),(65,16),(113,),(65,4),(118,),(4,))
    compare_count(arity)
    write_slot(layout['invoke_impl'])
    take((12,3),(11,))
    write_slot(layout['invoke_impl'])
    take((12,2),(11,))
    compare_count(arity)
    write_slot(layout['invoke_impl'])
    take((12,2),(11,))
    bind_target()
    take((12,1),(11,))
    open_instance=ops[pos:pos+1]==[(32,3)]
    if open_instance:
        require(arity>0)
        compare_count(arity-1)
        write_slot(layout['invoke_impl'])
        take((12,1),(11,))
    take((32,1),(69,),(13,1))
    bind_target()
    take((11,))
    write_slot(layout['extra_arg'])
    take((15,),(11,))
    address=operand(65)
    message=b"Delegate to an instance method cannot have null 'this'.\0"
    data=b''.join(image.word(address+i).to_bytes(4,'little') for i in range(0,len(message),4))
    require(data.startswith(message))
    helpers=[]
    for abi in ({'params':[127],'results':[127]},{'params':[127,127],'results':[]}):
        if helpers:
            take((65,0))
        if ops[pos:pos+1] and ops[pos][0]==65:
            target=table.get(operand(65))
            require(target and target[0]['typeSignature']==abi and pos<len(ops) and ops[pos][0]==17
                    and ops[pos][2]==0 and source_function('type',ops[pos][1])==abi)
            pos+=1
        else:
            target=source_function('function',operand(16))
            require(target and target[0]['typeSignature']==abi)
        helpers.append(dict(functionIndex=target[0]['functionIndex'],segmentSha256=target[2],sha256=target[0]['sha256']))
    take((0,),(11,))
    require(pos==len(ops))
    return dict(methodModeAddress=mode,openInstanceAdjustment=open_instance,trampolines=trampolines,invalidTargetHelpers=helpers)


def source_calls(functions):
    @lru_cache(maxsize=256)
    def lookup(segment,kind,index):
        for target in functions.values():
            body,_,sh=target
            if body and sh==segment:
                if kind=='type' and body['typeIndex']==index:
                    return body['typeSignature']
                if kind=='function' and body['functionIndex']==index:
                    return target
        return None
    return lookup


def prove(resolver, owner, rows, declaration, slots, functions, lookup):
    """A delegate declaration supplies two runtime methods. Keep them separate from lifted C# bodies."""
    try:
        ct, iv = (resolver.metadata['methods'][r['metadataMethodIndex']] for r in rows)
        require(owner['flags']&0x100 and owner['genericContainerIndex']<0 and ct['implementationFlags']==iv['implementationFlags']==3
                and (ct['name'],ct['flags'],iv['name'],iv['flags'])==('.ctor',0x1886,'Invoke',0x1c6))
        arguments=signature(resolver,ct)
        require([v['typeKind'] for v in arguments]==[1,28,24] and all(not v['byRef'] and not v['pinned'] for v in arguments))
        returns,*params=signature(resolver,iv)
        param_abi = [scalar(resolver, value) for value in params]
        require(all(len(lanes) == 1 for lanes in param_abi))
        abi=dict(params=[127,*(lanes[0] for lanes in param_abi),127],results=scalar(resolver, returns))
        layout=delegate_layout(resolver)
        evidence=[]
        for method,role in ((ct,'constructor'),(iv,'invoke')):
            slot=slots[method['index']]
            body,raw,segment=functions[slot]
            expect=abi if role=='invoke' else dict(params=[127]*4,results=[])
            require(body and body['typeSignature']==expect)
            ops,locals_=instructions(raw[body['offset']:body['offset']+body['bytes']],state_constants=True,typed_locals=True,object_abi=True)
            require(not locals_)
            proof={}
            if role=='invoke':
                checked_invoke(ops,body,len(params),layout)
            else:
                # Exception helpers can be called directly or through the linked function table.
                # Imported functions are excluded: both target bodies must have original code bytes.
                def source(kind,index):
                    return lookup(segment,kind,index)
                proof=checked_constructor(ops,len(params),layout,functions,source,resolver.image,abi)
            evidence.append(dict(metadataMethodIndex=method['index'],typeIndex=owner['index'],token=method['token'],
                kind='runtime-delegate-'+role,source=declaration.strip(),implementationFlags=method['implementationFlags'],
                slot=slot,functionIndex=body['functionIndex'],bytes=body['bytes'],sha256=body['sha256'],segmentSha256=segment,
                abi=expect,layout=layout,**proof))
        return evidence
    except (ValueError,IndexError,KeyError):
        return []
