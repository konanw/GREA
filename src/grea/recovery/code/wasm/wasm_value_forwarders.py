"""Prove that a static method only forwards its by-value arguments to one call and returns its result.

The original compiler may inline an accessible method and leave a direct call to the hidden method behind it.
Another accessible method of the same type can be a plain forwarder of that hidden method; calling the
forwarder with the same arguments is then the same call. IL2CPP passes a value type by pointer and returns
one through a hidden result pointer, so such a forwarder copies its argument into its private frame, calls,
and copies the result out. The body is executed symbolically, byte for byte:

- every byte of an argument region handed to the call is the byte of the same parameter at the same offset
  (or the incoming pointer is handed on unchanged);
- a scalar parameter is handed on as it arrived;
- every byte written to the caller's result buffer is the byte the call returned at the same offset, and a
  scalar result is returned as the call produced it;
- the body has one call, no branch, no other global or memory effect, and releases its frame.

The MethodInfo argument is not constrained: the caller checks separately which method the call reaches.
"""

from .wasm_record_structures import instructions

LOADS = {0x28: 4, 0x29: 8, 0x2a: 4, 0x2b: 8}
STORES = {0x36: 4, 0x37: 8, 0x38: 4, 0x39: 8}


class _Refused(Exception):
    pass


def _require(ok):
    if not ok:
        raise _Refused()


def forwarded_call(body, parameters, result_bytes, scalar_result):
    """The call a forwarder makes, as ('direct', function, 0) or ('indirect', slot, type), else None.

    `parameters` holds, per source parameter, the byte size of a value passed by pointer or None for a scalar
    passed as a WASM value. `result_bytes` is the size of a value returned through the hidden result pointer
    (the first WASM parameter) or None; `scalar_result` says whether the function returns a WASM value.
    """
    if len(body) > 512 or len(parameters) > 8:
        return None
    try:
        code, local_types = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
        return _run(code, parameters, result_bytes, scalar_result)
    except (_Refused, ValueError, IndexError, KeyError, TypeError):
        return None


def _run(code, parameters, result_bytes, scalar_result):
    hidden = int(result_bytes is not None)
    method_info = hidden + len(parameters)
    locals_ = {}
    if hidden:
        locals_[0] = ('out', 0)
    for n, size in enumerate(parameters):
        locals_[hidden + n] = ('scalar', n) if size is None else ('in', n, 0)
    locals_[method_info] = ('method-info',)
    stack, frame, out = [], {}, {}
    allocated = released = False
    call = None
    _require(code and code[-1] == (0x0b,))
    rows = code[:-1]
    if rows[-1:] == [(0x0f,)]:
        rows = rows[:-1]

    def bytes_of(value, width):
        if value[0] == 'bytes':
            _require(len(value[1]) == width)
            return value[1]
        _require(value[0] == 'const' and value[1] == 0)
        return (0,) * width

    def read(pointer, displacement, width):
        if pointer[0] == 'in':
            return tuple(('in', pointer[1], pointer[2] + displacement + i) for i in range(width))
        _require(pointer[0] == 'sp')
        return tuple(frame[pointer[1] + displacement + i] for i in range(width))

    for position, row in enumerate(rows):
        op = row[0]
        if op == 0x23:
            _require(row[1] == 0)
            stack.append(('sp', 0))
        elif op == 0x24:
            _require(row[1] == 0)
            value = stack.pop()
            _require(value[0] == 'sp')
            if not allocated:
                _require(value[1] < 0 and call is None)
                allocated = True
            else:
                _require(value[1] == 0 and call is not None and not released)
                released = True
        elif op == 0x20:
            stack.append(locals_[row[1]])
        elif op in (0x21, 0x22):
            # A parameter local may be reused once its value is no longer needed; later reads see the new value.
            locals_[row[1]] = stack[-1]
            if op == 0x21:
                stack.pop()
        elif op in (0x41, 0x42):
            stack.append(('const', row[1]))
        elif op in (0x6a, 0x6b):
            right, left = stack.pop(), stack.pop()
            _require(right[0] == 'const' and left[0] in ('sp', 'in', 'out'))
            delta = right[1] if op == 0x6a else -right[1]
            stack.append(left[:-1] + (left[-1] + delta,))
        elif op in LOADS:
            stack.append(('bytes', read(stack.pop(), row[2], LOADS[op])))
        elif op in STORES:
            value, pointer = stack.pop(), stack.pop()
            data = bytes_of(value, STORES[op])
            if pointer[0] == 'sp':
                _require(allocated and not released)
                target, base = frame, pointer[1]
            else:
                _require(pointer[0] == 'out' and call is not None)
                target, base = out, pointer[1]
            for i, byte in enumerate(data):
                target[base + row[2] + i] = byte
        elif op == 0xad:
            stack.append(('bytes', bytes_of(stack.pop(), 4) + (0,) * 4))
        elif op == 0xa7:
            stack.append(('bytes', bytes_of(stack.pop(), 8)[:4]))
        elif op in (0x86, 0x88):
            amount, value = stack.pop(), bytes_of(stack.pop(), 8)
            _require(amount == ('const', 32))
            stack.append(('bytes', (0,) * 4 + value[:4] if op == 0x86 else value[4:] + (0,) * 4))
        elif op == 0x84:
            right, left = bytes_of(stack.pop(), 8), bytes_of(stack.pop(), 8)
            _require(all(a == 0 or b == 0 for a, b in zip(left, right)))
            stack.append(('bytes', tuple(a or b for a, b in zip(left, right))))
        elif op in (0x10, 0x11):
            _require(call is None)
            if op == 0x11:
                slot = stack.pop()
                _require(slot[0] == 'const' and row[2] == 0)
                call = ('indirect', slot[1], row[1])
            else:
                call = ('direct', row[1], 0)
            arguments = [stack.pop() for _ in range(method_info + 1)][::-1]
            _require(not stack)
            regions = []
            if hidden:
                _require(arguments[0][0] == 'sp' and allocated)
                regions.append((arguments[0][1], result_bytes))
            for n, size in enumerate(parameters):
                value = arguments[hidden + n]
                if size is None:
                    _require(value == ('scalar', n))
                elif value != ('in', n, 0):
                    _require(value[0] == 'sp' and allocated
                             and read(value, 0, size) == tuple(('in', n, i) for i in range(size)))
                    regions.append((value[1], size))
            # The regions handed to the call are distinct and lie inside the private frame.
            spans = sorted(regions)
            _require(all(start < 0 and start + size <= 0 for start, size in spans)
                     and all(a + size <= b for (a, size), (b, _) in zip(spans, spans[1:])))
            frame = {}
            if hidden:
                frame.update({regions[0][0] + i: ('result', i) for i in range(result_bytes)})
            if scalar_result:
                stack.append(('returned',))
        else:
            raise _Refused()
    _require(call is not None and allocated == released)
    if scalar_result:
        _require(stack == [('returned',)])
    else:
        _require(not stack)
    if hidden:
        _require(out == {i: ('result', i) for i in range(result_bytes)})
    else:
        _require(not out)
    return call
