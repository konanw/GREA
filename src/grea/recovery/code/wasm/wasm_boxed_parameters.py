"""Compare mixed-ABI generic bodies whose parameter has a single managed object conversion."""

from .wasm_exception_regions import flatten
from .wasm_generic_facts import type_key
from .wasm_metadata_guards import rewrite
from .wasm_open_context import _definitions
from .wasm_record_structures import instructions, tree
from .wasm_shared_events import table_binding
from .wasm_state_frames import extract, strip_dispatch_register
from .wasm_state_ir import local_webs


# Registered Il2CppTypeEnum -> argument ABI, frame store, natural alignment.
PRIMITIVES = {2:(127,0x3a,0),3:(127,0x3b,1),4:(127,0x3a,0),5:(127,0x3a,0),
              6:(127,0x3b,1),7:(127,0x3b,1),8:(127,0x36,2),9:(127,0x36,2),
              10:(126,0x37,3),11:(126,0x37,3),12:(125,0x38,2),13:(124,0x39,3)}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _dispatch(code, at):
    if at < len(code) and code[at][0]==0x10:
        return ('direct',code[at][1],0),at+1
    if at+1<len(code) and code[at][0]==0x41 and code[at+1][0]==0x11 and code[at+1][2]==0:
        return ('indirect',code[at][1],code[at+1][1]),at+2
    raise ValueError('Boxed parameter requires a source-bound helper')


def erase_box(code, frame, argument, method_info, primitive, metadata, prove_class, prove_box):
    """Match the private spill, exact generic class, box and its only use in this straight-line interval."""
    _require(frame and frame['globalIndex']==0 and frame['local']>method_info,'Box source lacks a private frame')
    fp=(0x20,frame['local'])
    start_reads=[i for i,row in enumerate(code) if row==fp]
    _require(len(start_reads)==2,'Box scratch address has another use')
    start,address=start_reads
    _,store,align=primitive
    _require(start+3<len(code) and code[start+1]==(0x20,argument) and code[start+2][:2]==(store,align),
             'Box argument width differs')
    context=start+3
    # Some compilers push other managed operands before computing this argument.
    # Only local reads can move across the private spill; preserve their relative order.
    while context<address and code[context][0]==0x20 and code[context][1] not in (argument,method_info,frame['local']):
        context+=1
    prefix=code[start+3:context]
    _require(context+2<len(code) and code[context:context+2]==[(0x20,method_info),(0x28,2,28)]
             and code[context+2][0]==0x41,'Box method context differs')
    at=code[start+2][2]
    _require(0<=at<=frame['size']-(1<<align) and at%(1<<align)==0 and
             code[address:address+3]==[fp,(0x41,at),(0x6a,)],'Box address does not match the stored value')
    lookup,after=_dispatch(code,context+3)
    _require(after==address,'Box class lookup has extra operations')
    box,after=_dispatch(code,address+3)
    reaching=_definitions(code)
    _require(reaching(code[start+1])==reaching(code[context])=={-1},'Box argument or MethodInfo has been overwritten')
    arg_reads=[i for i,row in enumerate(code) if row==(0x20,argument) and -1 in reaching(row)]
    _require(arg_reads==[start+1],'Generic value also used without the proved box')
    proof=dict(frameOffset=at,frameSize=frame['size'],width=1<<align,
               context=prove_class(code[context+2][1],lookup),box=prove_box(box))
    if after<len(code) and code[after][0]!=0x21:
        return code[:start]+prefix+[(-1,)]+code[after:],dict(proof,directOperand=True)
    _require(after<len(code),'Box result is missing')
    out=code[after][1]
    uses=[i for i,row in enumerate(code) if row==(0x20,out) and after in reaching(row)]
    _require(len(uses)==1 and reaching(code[uses[0]])=={after} and uses[0]>after,
             'Box result escapes, is unused, or has multiple reaching definitions')
    use=uses[0]
    # Move the conversion to its one consumer only across local operations and loads of
    # already initialized metadata. No managed call, user field access, branch or trap may intervene.
    pos=after+1
    while pos<use:
        row=code[pos]
        if row[0] in (0x20,0x21) and row[1] not in (argument,out,frame['local']):
            pos+=1
        elif row[0]==0x41 and row[1] in metadata and code[pos+1:pos+2]==[(0x28,2,0)] and pos+2<=use:
            pos+=2
        else:
            raise ValueError('Box result crosses a possible managed effect')
    # Use a synthetic value token. The overwritten physical local must not provide a
    # second read of the generic argument after the private box operation is removed.
    return code[:start]+prefix+code[after+1:use]+[(-1,)]+code[use+1:],proof


def comparable(code, abi, locals_, dispatch, signatures, *, frame_global=None):
    """Compare every call target, WASM type, control edge and local reaching definition."""
    out=[]
    pos=0
    while pos<len(code):
        row=code[pos]
        if row[0]==0x10 or row[0]==0x41 and pos+1<len(code) and code[pos+1][0]==0x11:
            key,pos=_dispatch(code,pos)
            segment,body=dispatch(key)
            _require(body,'Unbound constant dispatch in a boxed specialization')
            if 'import' in body:
                out.append((-2, body['import']))
            else:
                out.append((-2,segment,body['functionIndex'],body['sha256']))
            continue
        if row[0]==0x11:
            sig=signatures.get(row[1])
            _require(sig and row[2]==0,'Unbound indirect ABI in a boxed specialization')
            row=(-3,tuple(sig['params']),tuple(sig['results']))
        _require(row[0] not in (0x23,0x24) or row[1]==frame_global,
                 'Unverified global access in boxed parameter body')
        # Give every local use a separate identity for reaching-definition analysis.
        out.append(tuple(list(row)) if row[0] in (0x20,0x21,0x22) else row)
        pos+=1
    uses,defs,webs=local_webs(tree(out))
    types=tuple(abi['params'])+locals_
    normalized=[]
    for row in out:
        if row[0] in (0x20,0x21,0x22):
            _require(row[1]<len(types),'Local outside boxed specialization')
            web=(uses if row[0]==0x20 else defs).get(id(row))
            _require(web is not None,'Unreachable local in boxed specialization')
            data=webs[web]
            initial=('arg',row[1]) if row[1]<len(abi['params']) else ('zero',)
            values=data['reads'][id(row)] if row[0]==0x20 else {data['writes'][id(row)]}
            row=(row[0],types[row[1]],tuple(sorted(initial if v=='entry' else v for v in values)))
        normalized.append(row)
    return normalized


def prepared(cb, data, globals_, initializer, usage):
    """One registered body without its private frame bookkeeping and its once-only metadata guard."""
    code,locals_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
    if any(r in ((0x23,3),(0x24,3)) for r in code):
        _require(len(globals_)>3 and globals_[3]==dict(module='wasm_split',name='__wasm_split_waitTableId',type=127,mutable=1),
                 'Unverified boxed dispatch global')
    code=strip_dispatch_register(code)
    _require(not any(r in ((0x23,3),(0x24,3)) for r in code),'Dispatch global has another use')
    code,frame=extract(code)
    facts=[]
    code=flatten(rewrite(tree(code),initializer,usage,facts))+[(0x0b,)]
    cells={f['guard']['flag'] for f in facts}
    addresses=[f['address'] for f in facts]
    _require(len(cells)<=1 and all(f['guard']['path']==[0] for f in facts) and not cells.intersection(addresses)
             and not any(r[0]==0x41 and r[1] in cells for r in code),'Unverified metadata guard lifetime')
    return code,frame,locals_,addresses


def implementations(entries, functions, *, argument, parameter, method_spec, initializer, usage,
                    bindings, types, dispatch, context, lookup, runtime_check, shared_memory):
    expected=None
    reference=None
    evidence=[]
    segments={k[2] for k in entries}
    if len(segments)>1:
        _require(segments<=shared_memory,'Boxed variants do not share a verified initial memory')
        first=min(segments)
        for other in segments-{first}:
            table_binding(bindings[first],bindings[other])
    for (spec,slot,sh,fn),shadowed in sorted(entries.items()):
        cb,data,segment=functions[slot]
        _require(cb and sh==segment and cb['functionIndex']==fn and cb['bytes']<=4096,'Invalid boxed function binding')
        abi=cb['typeSignature']
        mi=len(abi['params'])-1
        arg,=method_spec(spec)[2]
        code,frame,locals_,addresses=prepared(cb,data,bindings[sh]['globals'],initializer(sh),usage)
        if arg['typeKind']==28:
            _require(reference is None and frame is None,'Duplicate or framed object specialization')
            reference=slot
            reaching=_definitions(code)
            sites=[i for i,row in enumerate(code) if row==(0x20,argument) and -1 in reaching(row)]
            _require(len(sites)==1 and reaching(code[sites[0]])=={-1},'Object specialization needs one unambiguous argument use')
            # Keep the value on the operand stack until its one call. In particular a
            # local.tee could otherwise reuse one original box as two new C# conversions.
            pending=0
            for row in code[sites[0]+1:]:
                if row[0] in (0x10,0x11):break
                if row[0] in (0x20,0x41,0x42):pending+=1
                elif row[:2]==(0x28,2) and pending:continue
                else:raise ValueError('Generic object is consumed before its managed call')
            else:raise ValueError('Generic object needs a managed consuming call')
            code[sites[0]]=(-1,)
            conversion=dict(referenceIdentity=True)
        else:
            def prove_class(index,key):
                td,proof=context(index,'class')
                _require(type_key(td)==type_key(parameter),'Box class differs from original generic parameter')
                module,body=dispatch(sh,key)
                _require(body,'Unbound boxing class lookup')
                return dict(**proof,lookup=lookup(module,body['functionIndex']))
            def prove_box(key):
                review=runtime_check(sh,key)
                _require(review and review['kind']=='box','Box conversion needs a reviewed runtime helper')
                return review['sourceHelper']
            _require(arg['typeKind'] in PRIMITIVES,'Unknown generic box representation')
            code,conversion=erase_box(code,frame,argument,mi,PRIMITIVES[arg['typeKind']],addresses,prove_class,prove_box)
        reaching=_definitions(code)
        _require(not any(r==(0x20,mi) and -1 in reaching(r) for r in code),
                 'Generic context has another specialization-dependent use')
        normalized=(addresses,comparable(code,abi,locals_,lambda key:dispatch(sh,key),types[sh]))
        _require(expected is None or normalized==expected,'Boxed implementations have different managed effects')
        expected=normalized
        evidence.append(dict(methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                             abi=abi,argumentType=arg['name'],conversion=conversion,shadowedForwarders=shadowed))
    _require(reference is not None and len(evidence)>=2,'Box proof needs both reference and value registrations')
    return reference,evidence
