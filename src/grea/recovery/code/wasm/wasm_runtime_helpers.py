"""Exact IL2CPP runtime helpers recognised from their WASM bodies.

unbox            (obj, klass):  null check; obj->klass->element_class == klass->element_class
                                ? obj + 8 : throw.  The result is the address of the boxed value.
virtual lookup   (obj, slot):   null check; data = klass->initialized ? &klass->vtable[slot]
                                : lookup(slot, obj); return data->method.  This is `ldvirtftn`: the
                                MethodInfo of the override the object has for a vtable slot.

Only the exact sequences below are accepted. The functions they call are checked by shape too, except
the two that do not return (invalid cast, null reference): for those the call is followed by
`unreachable`, so no path continues past them.
"""
from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_virtual_dispatch import CLASS_FLAGS, INITIALIZED_BIT, VTABLE

OBJECT_HEADER = 8       # klass, monitor
ELEMENT_CLASS = 32      # Il2CppClass.element_class on wasm32
ENTRY_SIZE_LOG2 = 3     # VirtualInvokeData { methodPtr, method }
CALL = object()


def passthrough_target(body, signature):
    """A single call that forwards the incoming parameters, in order, and returns its result."""
    try:
        code, _ = instructions(body, object_abi=True, typed_locals=True, state_constants=True)
    except (ValueError, IndexError):
        return None
    if code[-2:] == [(0x0F,), (0x0B,)]:
        code = code[:-2]
    elif code[-1:] == [(0x0B,)]:
        code = code[:-1]
    else:
        return None
    if code[:-1] == [(0x20,i) for i in range(len(signature['params']))] and code and code[-1][0] == 0x10:
        return code[-1][1]
    return None


def guarded_float_to_word(body, signature):
    """Identify the complete signed/unsigned truncation helper, including its exceptional input results."""
    formats = {
        0x7d: ('float', 0x43, 0x5d, 0x60, 0x8b, 0xa8, 0xa9, 0x4f000000, 0x4f800000),
        0x7c: ('double', 0x44, 0x63, 0x66, 0x99, 0xaa, 0xab, 0x41e0000000000000, 0x41f0000000000000),
    }
    params = signature['params']
    if len(params) != 1 or params[0] not in formats or signature['results'] != [0x7f] or len(body) > 144:
        return None
    name, const, less, greater_equal, absolute, signed, unsigned, signed_limit, unsigned_limit = formats[params[0]]
    try:
        code, locals_ = _code(body)
    except ValueError:
        return None
    mask = None
    if len(code) == 43 and code[-4][0] == 0x41 and code[-4][1] in (0xff, 0xffff) and code[-3] == (0x71,):
        # The low byte/halfword projection can be folded into the conversion.
        mask = code[-4][1]
        code = code[:-4] + code[-2:]
    if len(code) != 41 or tuple(locals_) != (0x7f,)*3:
        return None
    # Binaryen can renumber each of these three i32 locals independently.
    writes = [code[i] for i in (11, 20, 29)]
    if any(len(op) != 2 or op[0] != 0x21 for op in writes) or {op[1] for op in writes} != {1, 2, 3}:
        return None
    positive, negative_input, negative = (op[1] for op in writes)
    get = (0x20, 0)
    expected = [
        (0x02,), get, (const, unsigned_limit), (less,), get, (const, 0), (greater_equal,), (0x71,), (0x04,),
        get, (unsigned,), (0x21, positive), (0x0c, 1), (0x0b,), (0x41, 0), (0x21, positive), (0x0b,),
        get, (const, 0), (less,), (0x21, negative_input), (0x02,), get, (absolute,), (const, signed_limit), (less,),
        (0x04,), get, (signed,), (0x21, negative), (0x0c, 1), (0x0b,), (0x41, -2147483648), (0x21, negative),
        (0x0b,), (0x20, negative), (0x20, positive), (0x20, negative_input), (0x1b,), (0x0f,), (0x0b,)]
    if code != expected:
        return None
    return dict(sourceType=name, **({'resultMask': mask} if mask is not None else {}))


def _code(body):
    try:
        return instructions(body, object_abi=True, typed_locals=True, state_constants=True)
    except (ValueError, IndexError) as error:
        raise ValueError('Runtime helper body is not decodable') from error


def _match(code, shape):
    """Compare instruction by instruction; CALL matches any direct call and yields its target."""
    if len(code) != len(shape):
        raise ValueError('Runtime helper instruction count differs')
    calls = []
    for row, want in zip(code, shape):
        if want is CALL:
            if row[0] != 0x10:
                raise ValueError('Runtime helper call is missing')
            calls.append(row[1])
        elif tuple(row) != want:
            raise ValueError('Runtime helper instruction differs')
    return calls


def _function(function, index, signature):
    found = function(index)
    if not found or found[0] != signature:
        raise ValueError('Runtime helper callee signature differs')
    return found[1]


def _null_check(body):
    """if (x) return; throw(); unreachable"""
    code, locals_ = _code(body)
    if locals_:
        raise ValueError('Runtime helper null check has locals')
    return _match(code, [(0x20, 0), (0x04,), (0x0F,), (0x0B,), CALL, (0x00,), (0x0B,)])[0]


def unbox(body, function):
    """Prove the unbox helper. `function(index)` returns (type signature, body bytes) of a callee."""
    code, locals_ = _code(body)
    if locals_:
        raise ValueError('Runtime helper unbox has locals')
    check, failure = _match(code, [
        (0x20, 0), CALL,
        (0x20, 0), (0x28, 2, 0), (0x28, 2, ELEMENT_CLASS), (0x20, 1), (0x28, 2, ELEMENT_CLASS), (0x46,), (0x04,),
        (0x20, 0), (0x41, OBJECT_HEADER), (0x6A,), (0x0F,), (0x0B,),
        (0x20, 0), (0x20, 1), CALL, (0x00,), (0x0B,)])
    null_throw = _null_check(_function(function, check, dict(params=[0x7F], results=[])))
    _function(function, failure, dict(params=[0x7F, 0x7F], results=[]))
    return dict(nullCheck=check, nullThrow=null_throw, failureFunction=failure, valueOffset=OBJECT_HEADER)


def virtual_lookup(body, function):
    """Prove the virtual method lookup helper (`ldvirtftn`)."""
    code, locals_ = _code(body)
    if locals_ != (0x7F,):
        raise ValueError('Runtime helper virtual lookup locals differ')
    slow, null_throw = _match(code, [
        (0x20, 0), (0x04,),
        (0x20, 0), (0x28, 2, 0), (0x21, 2),
        (0x02,),
        (0x20, 2), (0x2D, 0, CLASS_FLAGS), (0x41, INITIALIZED_BIT), (0x71,), (0x04,),
        (0x20, 2), (0x20, 1), (0x41, ENTRY_SIZE_LOG2), (0x74,), (0x6A,), (0x41, VTABLE), (0x6A,), (0x21, 0), (0x0C, 1),
        (0x0B,),
        (0x20, 1), (0x20, 0), CALL, (0x21, 0),
        (0x0B,),
        (0x20, 0), (0x28, 2, 4), (0x0F,),
        (0x0B,),
        CALL, (0x00,), (0x0B,)])
    # The slow path initializes the class, then yields the same vtable entry address.
    slow_code, slow_locals = _code(_function(function, slow, dict(params=[0x7F, 0x7F], results=[0x7F])))
    if slow_locals:
        raise ValueError('Runtime helper slow lookup has locals')
    _match(slow_code, [
        (0x20, 1), (0x28, 2, 0), CALL,
        (0x20, 1), (0x28, 2, 0), (0x20, 0), (0x41, ENTRY_SIZE_LOG2), (0x74,), (0x6A,), (0x41, VTABLE), (0x6A,),
        (0x0F,), (0x0B,)])
    _function(function, null_throw, dict(params=[], results=[]))
    return dict(slowLookup=slow, nullThrow=null_throw, vtableOffset=VTABLE, methodOffset=4)
