"""Prove a wasm32 IL2CPP generic interface invoker and its argument order."""

from .wasm_record_structures import instructions, tree
from .wasm_runtime_helpers import passthrough_target
from .wasm_state_frames import extract, strip_dispatch_register
from .wasm_virtual_dispatch import interface_lookup_prefix

WORD = 0x7f


def recognize(body, signature, function, type_signature):
    """Return the dispatch ABI and the helpers that derive it from a MethodSpec."""
    params, results = signature['params'], signature['results']
    if len(body) > 160 or params[:2] != [WORD, WORD] or len(params) > 12 or len(results) > 1:
        return None
    try:
        decoded, locals_ = _decode(body)
        ops = strip_dispatch_register(decoded)
        code, frame = extract(ops)
        if not frame or frame['local'] < len(params) or frame['globalIndex'] == 3:
            return None
        fp = (0x20, frame['local'])
        local_types = tuple(params) + locals_
        if local_types[fp[1]] != WORD:
            return None
        # GetInterfaceInvokeData(obj, requested->klass, requested->slot).method.
        lookup_inputs = [(0x20,1),(0x20,0),(0x28,2,16),(0x20,0),(0x2f,1,44)]
        if code[:5] != lookup_inputs or code[5][0] != 0x10 or code[6:9] != [(0x28,2,4),(0x20,0),fp]:
            return None
        lookup = code[5][1]
        lookup_body = function(lookup, dict(params=[WORD]*3, results=[WORD]))
        if not lookup_body or not interface_lookup_prefix(lookup_body):
            return None
        # Inflate that definition with the requested method instantiation and
        # write a private VirtualInvokeData { pointer, MethodInfo } pair.
        at, offset = 9, 0
        if code[at][0] == 0x41 and code[at+1] == (0x6a,):
            offset = code[at][1]
            at += 2
        if not 0 <= offset <= frame['size']-8 or offset % 4 or code[at][0] != 0x10:
            return None
        prepare = code[at][1]
        at += 1
        forwarded = [(0x20,i) for i in range(1,len(params))]
        forwarded += [fp,(0x28,2,offset+4),fp,(0x28,2,offset)]
        if code[at:at+len(forwarded)] != forwarded:
            return None
        at += len(forwarded)
        if code[at][0] != 0x11 or code[at][2] != 0:
            return None
        dispatch = code[at]
        dispatch_abi = dict(params=params[1:]+[WORD], results=results)
        if type_signature(dispatch[1]) != dispatch_abi:
            return None
        tail = code[at+1:]
        operand = []
        if results:
            if (len(tail) != 4 or tail[0][0] != 0x21 or tail[0][1] == fp[1]
                    or local_types[tail[0][1]] != results[0] or tail[1] != (0x20,tail[0][1])):
                return None
            operand, tail = tail[:1], tail[1:]
            if tail != [(0x20,operand[0][1]),(0x0f,),(0x0b,)]:
                return None
        elif tail not in ([(0x0b,)], [(0x0f,),(0x0b,)]):
            return None
        release = [fp,(0x41,frame['size']),(0x6a,),(0x24,frame['globalIndex'])]
        inverse = [fp,(0x41,-frame['size']),(0x6b,),(0x24,frame['globalIndex'])]
        returned = [dispatch] + operand
        if (ops.count(release[-1]) != 2 or
                ops[-(len(returned)+len(release)+len(tail)):] not in (
                    returned+release+tail, returned+inverse+tail)):
            return None
        proof = _invocation_data(prepare, function)
        if proof:
            return dict(lookupFunction=lookup, typeIndex=dispatch[1], inputSignature=signature, signature=dispatch_abi,
                        invocationDataOffset=offset, **proof)
    except (ValueError, IndexError):
        return None
    return None


def _decode(body):
    return instructions(body, state_constants=True, typed_locals=True, object_abi=True)


def _invocation_data(index, function):
    abi = dict(params=[WORD]*3, results=[])
    payload = function(index, abi)
    if not payload or len(payload) > 2048:
        return None
    impl = passthrough_target(payload, abi) if len(payload) <= 64 else None
    if impl is not None:
        payload = function(impl, abi)
        if not payload or len(payload) > 2048:
            return None
    code, _ = _decode(payload)
    if len(code) < 36 or code[2][0] != 0x10 or code[3][0] != 0x21:
        return None
    inflate, method = code[2][1], code[3][1]
    if method == 2 or code[:9] != [(0x20,0),(0x20,1),code[2],(0x21,method),
                                   (0x20,2),(0x20,method),(0x36,2,4),(0x20,2),(0x20,method)]:
        return None
    at = 9
    if code[at:at+2] == [(0x41,60),(0x41,4)] and code[at+2][0] == 0x41:
        # The two virtual entry offsets in this layout are selected by the
        # runtime; both use the inflated MethodInfo stored at +4 in the pair.
        if code[at+2][1] < 0 or code[at+3:at+5] != [(0x28,2,0),(0x1b,)]:
            return None
        pointer = dict(pointerOffsets=[60,4], pointerSelectorAddress=code[at+2][1])
        at += 5
    elif code[at] == (0x41,4):
        pointer = dict(pointerOffsets=[4])
        at += 1
    elif code[at] == (0x28,2,4):
        pointer = dict(pointerOffsets=[4])
    else:
        return None
    writes = [(0x6a,),(0x28,2,0),(0x36,2,0)] if code[at] != (0x28,2,4) else [(0x28,2,4),(0x36,2,0)]
    if code[at:at+len(writes)] != writes:
        return None
    at += len(writes)
    # Verify the normal return from the missing-AOT check: the record's
    # MethodInfo is tested and the private stack is restored before returning.
    # The diagnostic and exception arms may differ between IL2CPP releases.
    more = code[at:at+14]
    if (more[:2] != [(0x20,2),(0x28,2,4)] or more[2][0] != 0x21 or more[4][0] != 0x21
            or more[7][0] != 0x21 or more[8][0] != 0x23 or more[11][0] != 0x21):
        return None
    m, live, context, sp, scratch = (more[j][1] for j in (2,4,7,8,11))
    if more != [(0x20,2),(0x28,2,4),(0x21,m),(0x20,m),(0x21,live),(0x20,m),(0x28,2,32),(0x21,context),
                (0x23,sp),(0x41,16),(0x6b,),(0x21,scratch),(0x20,scratch),(0x24,sp)] or live in (context,scratch):
        return None
    outer, = tree(code[at+14:])
    if outer[0] != 0x02 or outer[2] or outer[1][-1:] != [(0x00,)]:
        return None
    middle = outer[1][0]
    if middle[0] != 0x02 or middle[2] or middle[1][-1:] != [(0x00,)]:
        return None
    check = middle[1][0]
    if check[0] != 0x02 or check[2]:
        return None
    guard = check[1]
    release = [(0x20,scratch),(0x41,16),(0x6a,),(0x24,sp),(0x0c,2)]
    if (guard[:3] != [(0x20,live),(0x28,2,0),(0x45,)] or guard[3][0] != 0x04
            or guard[3][2] or guard[4:] != release):
        return None
    # A native local can be reused inside the diagnostics. No path may
    # consume the original destination pointer after the proven pair writes
    # and the immediate read that feeds the guard.
    from .wasm_state_ir import local_webs
    _, _, webs = local_webs(tree(code,max_depth=32))
    expected_reads = {id(code[pos]) for pos in (4,7,at)}
    if any(web['local']==2 and 'entry' in web['defs'] and set(web['reads'])!=expected_reads
           for web in webs.values()):
        return None
    inflation = _inflate(inflate, function)
    if inflation:
        return dict(prepareFunction=index, writerFunction=index if impl is None else impl,
                    inflateFunction=inflate, **pointer, **inflation)


def _inflate(index, function):
    payload = function(index, dict(params=[WORD]*2, results=[WORD]))
    if not payload or len(payload) > 96:
        return None
    code, locals_ = _decode(payload)
    # Definition and class context come from the vtable method. The method
    # instantiation comes from the requested MethodInfo's Il2CppGenericMethod.
    if locals_ != (WORD,) or len(code) != 23 or code[-3][0] != 0x10 or code != [
        (0x20,0),(0x2d,0,47),(0x41,2),(0x71,),(0x04,),(0x20,0),(0x28,2,32),(0x21,2),
        (0x20,2),(0x28,2,0),(0x21,0),(0x20,2),(0x28,2,4),(0x21,2),(0x0b,),
        (0x20,0),(0x20,2),(0x20,1),(0x28,2,32),(0x28,2,8),code[-3],(0x0f,),(0x0b,)]:
        return None
    binder = code[-3][1]
    instantiation = function(binder, dict(params=[WORD]*3, results=[WORD]))
    if not instantiation or len(instantiation) > 96:
        return None
    body, _ = _decode(instantiation)
    inputs, frame = extract(body)
    if not frame or frame['size'] < 12 or frame['local'] < 3 or len(inputs) != 16:
        return None
    fp = (0x20,frame['local'])
    if inputs[:11] != [fp,(0x20,2),(0x36,2,8),fp,(0x20,1),(0x36,2,4),
                       fp,(0x20,0),(0x36,2,0),fp,(0x41,1)] or inputs[11][0] != 0x10:
        return None
    if (inputs[12][0] != 0x21 or inputs[12][1] == fp[1]
            or inputs[13:] != [(0x20,inputs[12][1]),(0x0f,),(0x0b,)]):
        return None
    if function(inputs[11][1], dict(params=[WORD]*2, results=[WORD])):
        return dict(instantiationFunction=binder, registrationLookupFunction=inputs[11][1])
