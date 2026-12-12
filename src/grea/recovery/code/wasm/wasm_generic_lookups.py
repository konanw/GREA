"""Recover a guarded dictionary lookup with a checked cast/unbox and a default result."""
import re
import struct

from .generic_declarations import method_parameters
from .owner_declarations import method_rows
from .source_signatures import split_arguments
from .wasm_catch_regions import rewrite as catch_regions
from .wasm_exception_regions import EXCEPTION_REGION
from .wasm_generic_facts import arguments_key, closed, type_key
from .wasm_method_readers import require
from .wasm_record_structures import instructions
from .wasm_state_delegates import call
from .wasm_state_ir import local_webs

# IL2CPP long and ulong have the same unbox and copy ABI. Every value
# specialization must have its own registered implementation and class token.
VALUE_ABI = {10:0x7E, 11:0x7E}


def lookup_shape(code, locals_, regions, initializer, reference):
    """Consume the complete normalized body, including all catch exits and frame uses."""
    pos = 0
    def take(*rows):
        nonlocal pos
        require(code[pos:pos+len(rows)] == list(rows), 'Different guarded lookup instruction or branch')
        pos += len(rows)
    def immediate(op):
        nonlocal pos
        require(pos < len(code) and len(code[pos]) == 2 and code[pos][0] == op, 'Missing guarded lookup operand')
        pos += 1
        return code[pos-1][1]
    def call_region(n, args, destination, success=False):
        take((EXCEPTION_REGION,n),(0x04,),*args)
        slot = immediate(0x41)
        require(pos < len(code) and code[pos][0] == 0x11 and code[pos][2] == 0 and
                regions[n]['tableSlot'] == slot and regions[n]['handler'] == 'jump', 'Different protected lookup call')
        abi = code[pos][1]
        take((0x11,abi,0),(0x21,destination))
        if success:
            take((0x0C,3))
        else:
            take((0x05,),(0x0C,1))
        take((0x0B,))
        return slot, abi

    require(initializer and len(regions) == 3 and locals_ == ((127,127) if reference else (127,127,126)),
            'Unexpected generic lookup locals or catch regions')
    take((0x23,0))
    size = immediate(0x41)
    take((0x6B,),(0x21,3),(0x20,3),(0x24,0))
    flag = immediate(0x41)
    take((0x2D,0,0),(0x45,),(0x04,))
    contains = immediate(0x41)
    take(*call(initializer))
    item = immediate(0x41)
    take(*call(initializer),(0x41,flag),(0x41,1),(0x3A,0,0),(0x0B,),(0x20,3),((0x41 if reference else 0x42),0))
    align, width = (2,4) if reference else (3,8)
    require(pos < len(code) and code[pos][:2] == ((0x36 if reference else 0x37),align), 'Missing default result slot')
    offset = code[pos][2]
    require(0 < size <= 256 and size % 16 == 0 and 0 <= offset <= size-width, 'Generic result outside the private frame')
    take(code[pos],(0x41,contains),(0x28,2,0),(0x21,4),(0x02,),(0x20,0),(0x20,1))
    chain = [(0x20,4),(0x28,2,16),(0x28,2,96)]
    take(*chain)
    require(pos < len(code) and code[pos][:2] == (0x28,2), 'Missing declaring class context slot')
    entry = code[pos][2]
    take(code[pos],*chain,(0x28,2,entry),(0x28,2,4),(0x24,3),(0x23,3))
    require(pos < len(code) and code[pos][0] == 0x11 and code[pos][2] == 0, 'Missing membership test')
    abi = code[pos][1]
    tail = [(0x41,-1),(0x73,),(0x41,31),(0x76,)]
    take((0x11,abi,0),*tail,(0x04,),(0x02,))
    get = call_region(0,[(0x20,0),(0x20,1),(0x41,item),(0x28,2,0)],4)
    take((0x20,2),(0x28,2,28),(0x21,0))
    require(code[pos:pos+3] == [(EXCEPTION_REGION,1),(0x04,),(0x20,0)] and len(code)>pos+3
            and code[pos+3][0] == 0x41,'Missing result class lookup')
    class_slot = code[pos+3][1]
    lookup = call_region(1,[(0x20,0),(0x41,class_slot)],1)
    convert = call_region(2,[(0x20,4),(0x20,1)],0,True)
    take((0x0B,),(0x0B,),(0x20,3),(0x41,offset),(0x6A,),(0x41,width))
    zero = immediate(0x10)
    take((0x20,3))
    if reference:
        take((0x28,align,offset),(0x21,0),(0x0B,))
    else:
        take((0x41,offset),(0x6A,),(0x21,0),(0x0B,),(0x20,0),(0x29,align,0),(0x21,5))
    take((0x20,3),(0x41,size),(0x6A,),(0x24,0),(0x20,0 if reference else 5),(0x0F,),(0x0B,))
    require(pos == len(code),'Trailing generic lookup effects')
    return dict(contains=contains,item=item,entry=entry,abi=abi,tail=tail,get=get,lookup=lookup,
                classSlot=class_slot,convert=convert,zero=zero,offset=offset,width=width)


def recover(m,t,*,md,raw,resolver,block,entries,specs,method_spec,reference,sharing,exceptions,
            helpers,context,forward,getter,dispatch,convert,zero,modules,data,types,assembly):
    mi, ti = m['index'], t['index']
    generic = method_parameters(raw,m)
    ret = resolver.registered_type(m['returnTypeIndex'])
    require(len(generic)==1 and generic[0]['flags']==0 and not generic[0]['constraintTypeIndices'] and
            ret.get('methodParameter') and ret['number']==0 and ret['genericContainerIndex']==m['genericContainerIndex']
            and not ret['byRef'] and not ret['pinned'] and re.fullmatch(r'[A-Za-z_]\w*', ret['name']), 'Expected unconstrained result T')
    start, length = struct.unpack_from('<II',raw,8+10*8)
    param = m['parameterStart']*12
    require(m['parameterCount']==2 and 0<=param<=length-24,'Expected two lookup parameters')
    dictionary, key = [resolver.registered_type(struct.unpack_from('<i',raw,start+param+at)[0]) for at in (8,20)]
    owner = dictionary.get('definition',{}).get('typeDefinitionIndex')
    require(owner is not None and resolver.name(owner)=='System.Collections.Generic.Dictionary`2' and assembly(owner) in ('mscorlib.dll','System.Private.CoreLib.dll')
            and not any(td['byRef'] or td['pinned'] for td in (dictionary,key)) and closed(dictionary) and
            len(dictionary['arguments'])==2 and type_key(dictionary['arguments'][0])==type_key(key) and
            dictionary['arguments'][1]['typeKind']==28, 'Expected Dictionary<TKey,object> and its key')
    sig = method_rows(md,t,block)[mi-t['methodStart']]['signature']
    args = [part.rsplit(' ',1)[-1].lstrip('@') for part in split_arguments(sig.partition('(')[2].partition(')')[0])]
    require(len(args)==2 and all(re.fullmatch(r'[A-Za-z_]\w*', a) for a in args),'Unrepresentable lookup parameters')
    inst = {}
    for n in specs:
        method, owners, values = method_spec(n)
        require(method==mi and not owners and len(values)==1,'Different generic lookup specialization')
        inst[n] = values[0]
    registered = {entry[0] for entry in entries}
    canonical = [n for n in registered if inst[n]['typeKind']==28]
    require(len(canonical)==1 and any(inst[n]['typeKind'] in VALUE_ABI for n in registered),'Missing value or canonical reference implementation')
    specializations = []
    for n, arg in sorted(inst.items()):
        if n not in registered and arg.get('methodParameter') and not arg['byRef'] and not arg['pinned']:
            specializations.append(dict(methodSpecIndex=n,openMethodParameter=arg['genericParameterIndex']))
            continue
        require(closed(arg) and not arg['byRef'] and not arg['pinned'] and (reference(arg) or n in registered and arg['typeKind'] in VALUE_ABI),
                'Unsupported lookup specialization')
        via = n if n in registered else canonical[0]
        evidence = sharing([inst[via]],[arg])
        require(evidence is not None,'Different lookup sharing identity')
        specializations.append(dict(methodSpecIndex=n,implementationMethodSpec=via,methodArguments=[arg['name']],argumentSharing=evidence))
    proof, calls = [], set()
    for (n,slot,sh,fn), shadows in entries.items():
        cb = modules[sh][fn]
        require(cb['bytes']<=2048 and sh in exceptions,'Missing bounded exception-aware lookup body')
        code, ls = instructions(data[sh][cb['offset']:cb['offset']+cb['bytes']],object_abi=True,state_constants=True,typed_locals=True)
        regions = []
        code, ls = catch_regions(code,ls,3,exceptions[sh],regions,local_webs)
        is_ref = reference(inst[n])
        shape = lookup_shape(code,ls,regions,helpers[sh]['initializer'],is_ref)
        classes = [resolver.usage(r['usageAddress']) for r in regions]
        require(all(u['kind']=='type-info' and u['type']['name']=='System.Exception' and
                    assembly(u['type']['typeDefinitionIndex']) in ('mscorlib.dll','System.Private.CoreLib.dll') for u in classes),'Different caught exception')
        contains, item = (resolver.usage(shape[k]) for k in ('contains','item'))
        for usage, name in ((contains,'ContainsKey'),(item,'get_Item')):
            require(usage['kind']=='generic-method' and usage['name']==name and md['methods'][usage['metadataMethodIndex']]['declaringType']==owner
                    and not usage['methodArguments'] and arguments_key(usage['classArguments'])==arguments_key(dictionary['arguments']), 'Different dictionary operation')
        signature = dict(params=[127,127,127],results=[127])
        require(types[sh].get(shape['abi'])==signature and types[sh].get(shape['get'][1])==signature and
                all(types[sh].get(shape[k][1])==dict(params=[127,127],results=[127]) for k in ('lookup','convert')),'Lookup call ABI differs')
        member = forward(ti,contains,shape['entry'],2,signature)
        indexer = getter(ti,sh,('indirect',*shape['get']),item)
        require(member['target']['metadataMethodIndex']==contains['metadataMethodIndex'] and member.get('pushes')==[('param',0),('param',1)]
                and member.get('tail')==shape['tail'] and indexer['metadataMethodIndex']==item['metadataMethodIndex'], 'Actual dictionary callee differs')
        ctx = context(m,sh)
        desc, context_proof = ctx.entry(shape['classSlot'],'class')
        require(type_key(desc)==type_key(ret),'Lookup class is not the method result')
        holder, clazz = dispatch(sh,('indirect',*shape['lookup']))
        require(clazz and holder==sh,'Unbound class lookup')
        class_proof = ctx.lookup_class(clazz['functionIndex'])
        cast = convert(sh,('indirect',*shape['convert']))
        require(cast and cast['kind']==('checked-cast' if is_ref else 'unbox') and not (is_ref and cast.get('exactClass')),
                'Unknown cast or unbox helper')
        fill = zero(sh,('direct',shape['zero'],0),shape['offset'],shape['width'])
        require(fill,'Unproved default result')
        calls.update([contains['metadataMethodIndex'],item['metadataMethodIndex']])
        proof.append(dict(methodSpecIndex=n,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],shadowedForwarders=shadows,
                          membership=member['evidence'],indexer=indexer['evidence'],context=context_proof,classLookup=class_proof,
                          conversion=cast,defaultFill=fill,catchRegions=regions))
    first = proof[0]
    obj, k = ['@'+a for a in args]
    result = '@'+ret['name']
    source = (f'if ({obj}.ContainsKey({k})) {{\n    try {{ return ({result}){obj}[{k}]; }}\n'
              f'    catch (global::System.Exception) {{ }}\n}}\nreturn default({result});')
    return dict(type=md['qualifiedNames'][ti],typeIndex=ti,metadataMethodIndex=mi,token=m['token'],signature=sig,qualifiedSignature=sig,
                source=source,kind='shared-generic-dictionary-lookup',fields=[],fieldBindings=[],parameterBindings=[dict(sourceName=a,nativeName=a) for a in args],
                sharedImplementations=proof,sharedSpecifications=specializations,dependenciesNotClaimedRestored=sorted(calls),
                fragment=f'fragments/{mi}.cs.txt',**{k:first[k] for k in ('slot','segmentSha256','functionIndex','sha256')})
