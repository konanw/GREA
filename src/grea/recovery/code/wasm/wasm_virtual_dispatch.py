"""Exact IL2CPP virtual/interface invoker templates recognized from their WASM bodies.

IL2CPP emits one helper per invoker instantiation (VirtActionInvokerN,
VirtFuncInvokerN, InterfaceActionInvokerN, InterfaceFuncInvokerN). The
templates differ only by argument count and ABI, so the shape is the proof:

virtual    (slot, obj, args...): data = klass->initialized ? &klass->vtable[slot]
           : lookup(slot, obj); data->methodPtr(obj, args..., data->method)
interface  (slot, itf, obj, args...): data = GetInterfaceInvokeData(obj, itf, slot);
           data->methodPtr(obj, args..., data->method)
The interface slot may instead be a literal in that lookup. It is recorded
as fixedSlot; the remaining input and dispatch operands must be unchanged.

Only the exact sequences below are accepted; local reuse is tracked
symbolically. The slow-path lookup helpers are reported for the evidence.
"""
from grea.recovery.code.wasm.wasm_record_structures import instructions

# Il2CppClass on wasm32: bitfield byte holding `initialized_and_no_error` and vtable start.
CLASS_FLAGS, INITIALIZED_BIT, VTABLE = 187, 32, 188


def _copies(code, pos, env):
    while pos+1 < len(code) and code[pos][0] == 0x20 and code[pos+1][0] == 0x21:
        env[code[pos+1][1]] = env.get(code[pos][1]); pos += 2
    return pos


def _tail(code, pos, env, lead, data):
    """lead values (sret?, obj, args...), data->method; table index data->methodPtr; call_indirect."""
    reads = code[pos:pos+len(lead)]
    if [r[0] for r in reads] != [0x20]*len(lead) or [env.get(r[1]) for r in reads] != [('param', i) for i in lead]:
        return None
    pos += len(lead)
    if code[pos:pos+4] != [(0x20, data), (0x28, 2, 4), (0x20, data), (0x28, 2, 0)]:
        return None
    pos += 4
    if code[pos:pos+2] == [(0x24, 3), (0x23, 3)]:
        pos += 2
    if pos >= len(code) or code[pos][0] != 0x11 or code[pos][2] != 0:
        return None
    type_index = code[pos][1]; pos += 1
    if code[pos:] not in ([(0x0b,)], [(0x0f,), (0x0b,)]):
        return None
    return type_index


def recognize(body, signature):
    """Return dict(kind, arguments, results, structReturn, lookup, typeIndex) for an exact invoker, else None."""
    params = signature['params']
    try:
        code, _ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return None
    from grea.recovery.code.wasm.wasm_state_frames import extract, strip_dispatch_register
    try:
        normalized = strip_dispatch_register(code)
        code, frame = extract(normalized)
    except ValueError:
        return None
    if len(code) > 256:
        return None
    for sret in (0, 1):
        if sret and signature['results']:
            continue
        found = _interface(code, params, sret, frame) or _virtual(code, params, sret, frame)
        if found:
            if frame and found.get('argumentCopies'):
                # The callee still owns the live pointer during the call. Releasing
                # the frame before dispatch would let the callee overwrite it.
                end = len(normalized) - (2 if normalized[-2:] == [(0x0f,), (0x0b,)] else 1)
                pointer, size, release = (0x20, frame['local']), frame['size'], (0x24, frame['globalIndex'])
                if (normalized.count(release) != 2 or normalized[end-5][0] != 0x11 or
                        normalized[end-4:end] not in ([pointer, (0x41, size), (0x6a,), release],
                                                      [pointer, (0x41, -size), (0x6b,), release])):
                    return None
            for literal in found.get('constantArguments', ()):
                found['arguments'].insert(literal['parameter'], literal['wasmType'])
            return dict(found, results=signature['results'], structReturn=bool(sret))
    return None


def _interface(code, params, b, frame=None):
    # (sret?, slot, itf, obj, args...) or (sret?, itf, obj, args...).
    for fixed in (False, True):
        count = 2 if fixed else 3
        if len(params) < b+count or any(p != 0x7f for p in params[:b+count]):
            continue
        e = {i: ('param', i) for i in range(len(params))}; pos = _copies(code, 0, e)
        seq = code[pos:pos+5]
        if len(seq) != 5 or [r[0] for r in seq] != [0x20, 0x20, 0x41 if fixed else 0x20, 0x10, 0x21] or \
                [e.get(r[1]) for r in seq[:2]] != [('param', b+count-1), ('param', b+count-2)]:
            continue
        if fixed:
            # MethodDef.slot is uint16; 65535 denotes no virtual slot.
            if not 0 <= seq[2][1] < 65535:
                continue
        elif e.get(seq[2][1]) != ('param', b):
            continue
        data = seq[4][1]; e[data] = ('data',)
        tail = _tail_result(code, pos+5, e, list(range(b))+[b+count-1]+list(range(b+count, len(params))), data, frame, b)
        if tail is not None:
            found = dict(kind='interface', arguments=params[b+count:], lookup=seq[3][1], **tail)
            if fixed:found['fixedSlot'] = seq[2][1]
            return found
    return None


def _virtual(code, params, b, frame=None):
    # (sret?, slot, obj, args...)
    if len(params) < b+2 or any(p != 0x7f for p in params[:b+2]):
        return None
    e = {i: ('param', i) for i in range(len(params))}; pos = _copies(code, 0, e)
    head = code[pos:pos+4]
    if len(head) < 4 or head[0][0] != 0x20 or e.get(head[0][1]) != ('param', b+1) or head[1] != (0x28, 2, 0) or head[2][0] != 0x21 or head[3] != (0x02,):
        return None
    klass = head[2][1]; e[klass] = ('klass',); pos += 4
    guard = code[pos:pos+5]
    if len(guard) < 5 or guard[0][0] != 0x20 or e.get(guard[0][1]) != ('klass',) or guard[1:] != [(0x2d, 0, CLASS_FLAGS), (0x41, INITIALIZED_BIT), (0x71,), (0x04,)]:
        return None
    pos += 5; before = dict(e)
    fast = code[pos:pos+10]
    if len(fast) < 10 or fast[0][0] != 0x20 or e.get(fast[0][1]) != ('klass',) or fast[1][0] != 0x20 or e.get(fast[1][1]) != ('param', b) or \
            fast[2:7] != [(0x41, 3), (0x74,), (0x6a,), (0x41, VTABLE), (0x6a,)] or fast[7][0] != 0x21 or fast[8] != (0x0c, 1) or fast[9] != (0x0b,):
        return None
    data = fast[7][1]; pos += 10
    slow = code[pos:pos+5]
    if len(slow) < 5 or [r[0] for r in slow] != [0x20, 0x20, 0x10, 0x21, 0x0b] or [before.get(r[1]) for r in slow[:2]] != [('param', b), ('param', b+1)] or slow[3][1] != data:
        return None
    pos += 5
    e = before; e[data] = ('data',)
    tail = _tail_result(code, pos, e, list(range(b))+[b+1]+list(range(b+2, len(params))), data, frame, b)
    return None if tail is None else dict(kind='virtual', arguments=params[b+2:], lookup=slow[2][1], **tail)


def _tail_result(code, pos, env, lead, data, frame, sret):
    t = _tail(code, pos, env, lead, data)
    if t is not None:
        return dict(typeIndex=t)
    from grea.recovery.code.wasm.wasm_invoker_copies import copy_tail
    proof = copy_tail(code, pos, env, lead, data, frame)
    if proof is None:
        return None
    copies = proof['copies']
    literals = proof.get('literals', ())
    if any(c['leadIndex'] <= sret for c in (*copies, *literals)):
        return None  # The receiver and hidden result destination must pass through unchanged.
    result = dict(typeIndex=proof['typeIndex'], argumentCopies=[])
    for copy in copies:
        argument = dict(parameter=copy['leadIndex']-sret-1, bytes=copy['bytes'])
        if 'duplicateFrameOffsets' in copy:
            argument['duplicateFrameOffsets'] = copy['duplicateFrameOffsets']
        result['argumentCopies'].append(argument)
    if literals:
        result['constantArguments'] = [
            dict(parameter=c['leadIndex']-sret-1, wasmType=0x7f if c['opcode'] == 0x41 else 0x7e, value=c['value'])
            for c in literals]
    return result


INLINED_INTERFACE = 0x111


def interface_lookup_prefix(body):
    """Verify the ordinary IL2CPP interface-offset search and its returned vtable address."""
    try:
        code, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return False
    if (len(code) < 46 or any(code[n][0] != 0x21 for n in (2,7,11,22))
            or code[10][0] != 0x20 or code[4][0] != 0x10):
        return False
    klass, count, current, offsets = (code[n][1] for n in (2,7,11,22))
    index = code[10][1]
    if len({klass,count,current,offsets,index}) != 5 or any(
            n < 3 or n >= 3+len(locals_) or locals_[n-3] != 127 for n in (klass,count,current,offsets,index)):
        return False
    get = lambda local: (0x20,local)
    set_ = lambda local: (0x21,local)
    prefix = [get(0),(0x28,2,0),set_(klass),get(klass),code[4],get(klass),(0x2f,1,178),set_(count),
              (0x02,),(0x03,),get(index),set_(current),get(index),get(count),(0x46,),(0x0d,1),
              get(index),(0x41,1),(0x6a,),set_(index),get(klass),(0x28,2,88),set_(offsets),get(offsets),
              get(current),(0x41,3),(0x74,),(0x6a,),(0x28,2,0),get(1),(0x47,),(0x0d,0),(0x0b,),
              get(klass),get(offsets),get(current),(0x41,3),(0x74,),(0x6a,),(0x28,2,4),get(2),(0x6a,),
              (0x41,3),(0x74,),(0x6a,),(0x41,VTABLE),(0x6a,),(0x0f,),(0x0b,)]
    return code[:len(prefix)] == prefix


def inlined_interface_calls(code, initialized, bind):
    """Match an inlined invoker whose lookup result is consumed only as its MethodInfo and pointer."""
    from .wasm_record_structures import tree
    from .wasm_state_ir import local_webs
    replacements = {}
    targets = []
    flow = None
    for i, row in enumerate(code):
        if row[0] == 0x10:
            lookup, saved = row[1], i+1
        elif (row[0] == 0x41 and row[1] >= 0 and i+1 < len(code)
              and code[i+1][0] == 0x11 and code[i+1][2] == 0):
            lookup, saved = ('indirect', row[1], code[i+1][1]), i+2
        else:
            continue
        if (i < 4 or saved+7 >= len(code) or code[saved][0] != 0x21
                or code[i-4][0] != 0x20 or code[i-3][0] != 0x41 or code[i-2] != (0x28,2,0)
                or code[i-1][0] != 0x41 or code[i-3][1] not in initialized or not 0 <= code[i-1][1] < 65535):
            continue
        obj, data = code[i-4], code[saved][1]
        reload = code[saved+1]
        if reload[0] != 0x20 or reload[1] == data:
            continue
        if reload != obj and (i < 6 or code[i-6:i-4] != [obj,(0x21,reload[1])]):
            continue
        first_arg = saved+2
        j = first_arg
        while j < len(code) and j-saved < 64 and code[j][0] in (0x20,0x41,0x42,0x43,0x44) and code[j] != (0x20,data):
            j += 1
        pair = [(0x20,data),(0x28,2,4),(0x20,data),(0x28,2,0)]
        if j+4 >= len(code) or code[j:j+4] != pair or code[j+4][0] != 0x11 or code[j+4][2] != 0:
            continue
        try:
            target = bind(lookup,code[i-3][1],code[i-1][1],code[j+4][1],j-first_arg)
        except (ValueError, IndexError):
            continue
        if not target:
            continue
        if flow is None:
            occurrences = [tuple(list(row)) for row in code]
            try:
                _, definitions, webs = local_webs(tree(occurrences))
            except ValueError:
                return code, []
            flow = occurrences, definitions, webs
        occurrences, definitions, webs = flow
        site = id(occurrences[saved])
        web = webs[definitions[site]]
        origin = web['writes'][site]
        reads = {id(occurrences[p]) for p in (j,j+2)}
        if (reads != {r for r, origins in web['reads'].items() if origin in origins}
                or any(web['reads'][r] != {origin} for r in reads)):
            continue
        replacements[i-4] = j+5, [obj,*code[first_arg:j],(INLINED_INTERFACE,len(targets))]
        targets.append(target)
    if not replacements:
        return code, targets
    output = []
    i = 0
    while i < len(code):
        if i in replacements:
            i, rows = replacements[i]
            output.extend(rows)
        else:
            output.append(code[i])
            i += 1
    return output, targets
