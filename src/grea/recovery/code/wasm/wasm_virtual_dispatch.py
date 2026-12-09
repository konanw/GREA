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
        code, frame = extract(strip_dispatch_register(code))
    except ValueError:
        return None
    if len(code) > 256:
        return None
    for sret in (0, 1):
        if sret and signature['results']:
            continue
        found = _interface(code, params, sret, frame) or _virtual(code, params, sret, frame)
        if found:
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
    if proof is None or any(c['leadIndex'] <= sret for c in proof['copies']):
        return None  # Never copy the receiver or hidden result destination.
    return dict(typeIndex=proof['typeIndex'], argumentCopies=[
        dict(parameter=c['leadIndex']-sret-1, bytes=c['bytes']) for c in proof['copies']])
