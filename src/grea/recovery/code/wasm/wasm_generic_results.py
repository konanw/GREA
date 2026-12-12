"""Compare registered bodies returning T through checked conversion or a generic call."""

from .wasm_boxed_parameters import comparable
from .wasm_exception_regions import EXCEPTION_REGION, flatten
from .wasm_method_variants import guard_normal_form
from .wasm_open_context import _definitions, _exit_paths
from .wasm_state_frames import extract, strip_dispatch_register


# Registered Il2CppTypeEnum -> WASM return ABI, exact load, alignment.
RESULTS = {
    8: (127, 0x28, 2), 9: (127, 0x28, 2), 10: (126, 0x29, 3),
    11: (126, 0x29, 3), 12: (125, 0x2a, 2), 13: (124, 0x2b, 3),
    28: (127, 0x28, 2),
}
# A forwarded narrow integer uses i32 without exposing its byte or halfword in memory.
FORWARDED_ABI = {**{kind: shape[0] for kind, shape in RESULTS.items()}, **dict.fromkeys(range(2, 8), 0x7f)}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def address_before(code, end, fp):
    if end >= 3 and code[end-3] == fp and code[end-2][0] == 0x41 and code[end-1] == (0x6a,):
        return end-3, code[end-2][1]
    if end and code[end-1] == fp:
        return end-1, 0
    raise ValueError('Generic result does not use a constant private frame address')


def protected_cast(code, writer, mi, reaching, checks, cast, reference):
    """Bind both protected calls, including the hidden table saved before the first try."""
    start=writer-2
    require(start>=4 and code[start][0]==0x41 and code[start+1][0]==0x11 and code[start+1][2]==0
            and code[start-1][0]==0x20 and code[start-2][0]==0x20 and code[start-3]==(0x04,)
            and code[start-4][0]==EXCEPTION_REGION,'Generic cast lacks its protected call')
    saved=reaching(code[start-1])
    require(len(saved)==1 and -1 not in saved,'Generic cast class has multiple definitions')
    klass,=saved
    require(klass>=6 and code[klass-6][0]==EXCEPTION_REGION and code[klass-5]==(0x04,)
            and code[klass-4][0]==0x20 and code[klass-3][0]==code[klass-2][0]==0x41
            and code[klass-1][0]==0x11 and code[klass-1][2]==0
            and code[klass]==(0x21,code[start-1][1]),'Generic cast class lacks its protected lookup')
    table=reaching(code[klass-4])
    require(len(table)==1 and -1 not in table,'Generic class table has multiple definitions')
    header,=table
    require(header>=2 and code[header-2:header]==[(0x20,mi),(0x28,2,28)] and reaching(code[header-2])=={-1}
            and code[header]==(0x21,code[klass-4][1]),'Generic lookup table differs from entry MethodInfo')
    require(all(i==klass-4 or row!=code[klass-4] or header not in reaching(row) for i,row in enumerate(code)),
            'Generic lookup table has another use')
    slot=code[klass-3][1]
    lookup_region,cast_region=code[klass-6][1],code[start-4][1]
    regions=checks['regions']
    require(regions[lookup_region]['tableSlot']==code[klass-2][1] and regions[cast_region]['tableSlot']==code[start][1],
            'Generic result catch table differs')
    lookup=checks['pair'](code[klass-2][1],code[klass-1][1])
    convert=checks['pair'](code[start][1],code[start+1][1])
    proof=cast(slot,lookup,convert,reference)
    return start,slot,dict(proof,protectedLookup=lookup_region,protectedCast=cast_region),header-2


def terminal_forward(code, mi, kind, signatures, forward):
    """A frameless wrapper returns one registered RGCTX call directly."""
    end = len(code) - 1
    if end and code[end-1] == (0x0f,):
        end -= 1
    start = end - 8
    require(start >= 0 and code[-1:] == [(0x0b,)], 'Missing terminal generic call')
    context = code[start:start+3]
    call = code[end-1]
    require(context[:2] == [(0x20,mi),(0x28,2,28)] and context[2][:2] == (0x28,2)
            and context[2][2] % 4 == 0 and code[start+3:start+6] == context
            and code[start+6] == (0x28,2,4) and call[:1] == (0x11,) and call[2] == 0,
            'Unproved terminal generic method dispatch')
    signature = signatures.get(call[1])
    require(signature and signature['params'][-1:] == [0x7f] and signature['results'] == [FORWARDED_ABI[kind]],
            'Terminal generic return ABI differs')
    first = start - (len(signature['params']) - 1)
    require(first >= 0 and all(row[0] == 0x20 and 0 <= row[1] < mi for row in code[first:start]),
            'Terminal generic arguments are not incoming locals')
    # An optional class initialization is compared by address and bound callee across all variants.
    init = code[:first]
    require(not init or len(init) == 3 and init[0][0] == 0x41 and init[1] == (0x28,2,0) and init[2][0] == 0x10,
            'Terminal generic forwarder has other effects')
    slot = context[2][2] // 4
    spec, proof = forward(slot, signature['params'])
    return code[:start] + [(-11,slot,spec),(-14,),(0x0b,)], [dict(kind='forward',terminal=True,**proof)]


def result_body(code, frame, mi, kind, signatures, forward, cast, zero, byref, checks=None):
    """Erase only differences in the verified return producers and their private storage."""
    if frame is None:
        return terminal_forward(code, mi, kind, signatures, forward)
    require(kind in RESULTS, 'Narrow generic result requires a proven frame layout')
    require(frame and frame['globalIndex'] == 0 and frame['local'] > mi, 'Unproved generic result frame')
    result_abi, load, align = RESULTS[kind]
    size = 1 << align
    fp = (0x20, frame['local'])
    end = len(code)-1
    if end and code[end-1] == (0x0f,):
        end -= 1
    require(end >= 2 and code[end-1][0] == 0x20, 'Missing generic result exit')
    read = end-1
    reaching = _definitions(code)
    indirect = (read >= 3 and code[read-1] == (0x21, code[read][1])
                and code[read-2] == (load, align, 0) and code[read-3][0] == 0x20)
    if indirect:
        require(kind != 28 and reaching(code[read]) == {read-1}, 'Ambiguous generic unbox exit')
        read -= 3
    definitions = reaching(code[read])
    require(len(definitions) >= 2 and -1 not in definitions, 'Unproved generic result join')
    jumps = _exit_paths(code)
    edits = {read: (end, [(-14,)])}
    arms = []
    default_slot = None
    context_reads=set()
    for writer in sorted(definitions):
        require(code[writer] == (0x21, code[read][1]), 'Generic result address escapes its join')
        step = writer+1
        while step < read:
            if code[step] == (0x0b,):
                step += 1
            elif step in jumps and jumps[step] > step:
                step = jumps[step]
            else:
                break
        require(step == read, 'Generic return crosses another effect')
        if checks and writer>=2 and code[writer-2][0]==0x41 and code[writer-1][0]==0x11:
            require(indirect or kind==28,'Generic unbox pointer returned without a value load')
            start,slot,proof,header=protected_cast(code,writer,mi,reaching,checks,cast,kind==28)
            context_reads.add(header)
            token=(-12,slot)
            arms.append(dict(kind='cast',**proof))
        elif writer >= 8 and code[writer-1][0] == 0x11:
            start = writer-8
            prefix = code[start:start+3]
            require(not indirect and prefix[:2] == [(0x20, mi), (0x28, 2, 28)]
                    and prefix[2][:2] == (0x28, 2) and prefix[2][2] % 4 == 0
                    and code[start+3:start+6] == prefix and code[writer-2] == (0x28, 2, 4)
                    and code[writer-1][2] == 0 and all(reaching(code[p]) == {-1} for p in (start,start+3)),
                    'Unproved generic result call through MethodInfo')
            slot = prefix[2][2]//4
            sig = signatures.get(code[writer-1][1])
            require(sig and sig['results'] == [result_abi], 'Generic result call return ABI differs')
            spec, proof = forward(slot, sig['params'])
            token = (-11, slot, spec)
            arms.append(dict(kind='forward', **proof))
        elif writer >= 5 and code[writer-1][0] == 0x10 and code[writer-2][0] == 0x10:
            start = writer-5
            require((indirect or kind == 28) and code[start:start+2] == [(0x20,mi),(0x28,2,28)]
                    and code[start+2][0] == 0x41 and reaching(code[start]) == {-1},
                    'Unproved generic result cast or unbox')
            slot = code[start+2][1]
            proof = cast(slot, code[writer-2][1], code[writer-1][1], kind == 28)
            token = (-12, slot)
            arms.append(dict(kind='cast', **proof))
        else:
            if indirect:
                next_, at = address_before(code, writer, fp)
            else:
                require(writer >= 2 and code[writer-2] == fp and code[writer-1][:2] == (load,align),
                        'Generic default read has a different width or type')
                next_, at = writer-2, code[writer-1][2]
            require(next_ >= 3 and code[next_-2] == (0x41,size) and code[next_-1][0] == 0x10,
                    'Unproved generic result default fill')
            start, clear = address_before(code, next_-2, fp)
            require(at == clear and at % size == 0 and 0 <= at <= frame['size']-size
                    and default_slot in (None,at), 'Generic default and private return storage differ')
            proof = zero(code[next_-1][1], at, size)
            require(proof, 'Unproved generic result zero helper')
            default_slot = at
            token = (-13,)
            arms.append(dict(kind='default', offset=at, bytes=size, zero=proof))
        edits[start] = (writer+1, [token, (-15,)])
    require(default_slot is not None and any(arm['kind'] != 'default' for arm in arms),
            'Generic result needs a default and a source producer')
    covered = {n for first,(last,_) in edits.items() for n in range(first,last)}
    require(sum(last-first for first,(last,_) in edits.items()) == len(covered), 'Overlapping result producers')
    initial = None
    for i,row in enumerate(code):
        if row == code[read] and i != read and reaching(row) & definitions:
            raise ValueError('Joined generic result has another consumer')
        if i in covered:
            continue
        if row == (0x20,mi) and -1 in reaching(row) and i not in context_reads:
            require(checks and reaching(row)=={-1} and code[i+1:i+2]==[(0x28,2,28)] and i+2<len(code)
                    and code[i+2][:2]==(0x28,2) and code[i+2][2]%4==0
                    and checks['token'](code[i+2][2]//4),'MethodInfo has another generic use')
        if row != fp:
            continue
        following = code[i+1:i+3]
        zero_ops = {4: ((0x41,0),(0x36,2,default_slot)), 8: ((0x42,0),(0x37,3,default_slot))}
        if tuple(following) == zero_ops[size]:
            require(initial is None and i < min(edits) and not any(x[0] in (2,3,4) for x in code[:i]),
                    'Generic default initialization has inconsistent lifetime')
            edits[i] = (i+3, [(-16,)])
            initial = i
        elif following and following[0][:2] == (0x28,2):
            at = following[0][2]
            require(0 <= at <= frame['size']-4 and (at+4 <= default_slot or default_slot+size <= at),
                    'Other frame load overlaps generic return storage')
        elif checks and len(following)==2 and following[0][0]==0x20 and following[1][0] in (0x36,0x37,0x38,0x39):
            width=8 if following[1][0] in (0x37,0x39) else 4
            at=following[1][2]
            require(following[1][1]==width.bit_length()-1 and at%width==0 and 0<=at<=frame['size']-width and
                    (at+width<=default_slot or default_slot+size<=at),'Generic return overlaps a scalar spill')
        elif (checks and i>=2 and i+4<len(code) and code[i-2][0]==0x41 and code[i-1]==(0x28,2,0)
                and following[0][0]==0x41 and following[1]==(0x6a,) and code[i+3][0]==0x41
                and code[i+4][0]==0x11 and code[i+4][2]==0):
            width=checks['box'](code[i-2][1],code[i+3][1],code[i+4][1])
            at=following[0][1]
            require(width and at%width==0 and 0<=at<=frame['size']-width and
                    (at+width<=default_slot or default_slot+size<=at),'Generic return overlaps a boxed value')
        elif len(following)==2 and following[0] == (0x41,0) and following[1][:2] == (0x36,2):
            at = following[1][2]
            require(0 <= at <= frame['size']-4 and (at+4 <= default_slot or default_slot+size <= at),
                    'Other frame store overlaps generic return storage')
        else:
            # A second slot may hold a managed out/ref reference, e.g. TryGetValue.
            # Bind the address to its true callee and four-byte reference parameter.
            require(i+5 < len(code) and following[0][0] == 0x41 and following[1] == (0x6a,)
                    and code[i+3][0] == 0x41 and code[i+4] == (0x28,2,0) and code[i+5][0] == 0x10,
                    'Generic return frame address escapes')
            at = following[0][1]
            require(0 <= at <= frame['size']-4 and (at+4 <= default_slot or default_slot+size <= at)
                    and byref(code[i+5][1],code[i+3][1]), 'Unproved separate by-reference frame slot')
    require(initial is not None, 'No unique private generic result initialization')
    out = []
    i = 0
    while i < len(code):
        if i in edits:
            i, rows = edits[i]
            out.extend(rows)
        else:
            out.append(code[i])
            i += 1
    return out, arms


def implementations(entries, functions, *, method_spec, initializer, usage, bindings, types,
                    dispatch, forward, cast, zero, byref, exceptions, token, box):
    expected = reference = None
    proofs = []
    for (spec,slot,sh,fn), shadowed in sorted(entries.items()):
        cb, data, segment = functions[slot]
        require(cb and segment == sh and cb['functionIndex'] == fn and cb['bytes'] <= 4096,
                'Unbound mixed generic result implementation')
        arg, = method_spec(spec)[2]
        kind = arg['typeKind']
        abi = cb['typeSignature']
        shape, cells = guard_normal_form(data[cb['offset']:cb['offset']+cb['bytes']], initializer(sh), usage,
                                         bindings[sh]['globals'])
        locals_, nodes, effects = shape
        original=strip_dispatch_register(flatten(nodes)+[(0x0b,)])
        regions=[]
        checks=None
        binding=exceptions.get(sh)
        if binding and any(row[0]==0x10 and row[1] in binding['invokes'] for row in original):
            from .wasm_catch_regions import rewrite
            from .wasm_state_ir import local_webs
            caught,locals_=rewrite(original,locals_,len(abi['params']),binding,regions,local_webs)
            require(regions and all('rethrow' in region for region in regions),'Generic result has an unproved catch')
            code,frame=extract(caught)
            def pair(slot,abi_index):
                module,cb=dispatch(sh,('indirect',slot,abi_index))
                require(module==sh and cb and cb['typeSignature']==dict(params=[127,127],results=[127]),
                        'Unbound generic result conversion')
                return cb['functionIndex']
            checks=dict(regions=regions,pair=pair,token=token,box=lambda a,s,i:box(sh,a,s,i))
        else:
            code,frame=extract(original)
        code, arms = result_body(code,frame,len(abi['params'])-1,kind,types[sh],forward,
                                 lambda *v:cast(sh,*v),lambda *v:zero(sh,*v),lambda *v:byref(sh,*v),checks)
        protected={a['protectedCast'] for a in arms if 'protectedCast' in a}
        handlers=[dict(r,tableSlot='managed-cast') if n in protected else r for n,r in enumerate(regions)]
        normalized = sh, effects, handlers, comparable(code,abi,locals_,lambda key:dispatch(sh,key),types[sh])
        require(expected is None or normalized == expected, 'Generic result specializations differ in managed effects')
        expected = normalized
        if kind == 28:
            require(reference is None, 'Duplicate canonical generic result body')
            reference = slot
        proofs.append(dict(methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                           abi=abi,argumentType=arg['name'],resultArms=arms,metadataGuardCells=cells,shadowedForwarders=shadowed,
                           **(dict(exceptionRegions=regions) if regions else {})))
    require(reference is not None and len(proofs) >= 2, 'Mixed generic result needs reference and value registrations')
    return reference, proofs
