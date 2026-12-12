"""Recover a value-type enumerator kept in the WASM frame for the length of a try/finally region.

`foreach (var x in list)` over a collection whose enumerator is a struct compiles to

    E e = list.GetEnumerator();
    try { while (e.MoveNext()) { x = e.Current; ... } } finally { e.Dispose(); }

IL2CPP keeps `e` in the method's frame, so in WASM the four operations are

    GetEnumerator(fp + t, list, method);  fp[e .. e+s] = fp[t .. t+s]      result returned through a pointer, then copied
    MoveNext(fp + e, method)                                               the value's address is `this`
    load(fp + e + k)                                                       the inlined `Current` getter
    Dispose(fp + e, method)                                                in the finally block; absent when it is empty

The finally region is already recovered (wasm_finally_regions); its destructor captures the address
of `e`. This pass replaces the four forms by pseudo-instructions, so that the lowering sees one local
of the enumerator type instead of frame bytes it cannot type:

    collection; ENUMERATOR_BEGIN        var e = collection.GetEnumerator();
    ENUMERATOR_NEXT        -> i32       e.MoveNext()
    ENUMERATOR_CURRENT     -> value     e.Current
    ENUMERATOR_DISPOSE                  e.Dispose();

Which methods the calls are, and that the load is the `Current` getter, is proved by the binder from
the recorded MethodInfo addresses, call targets and load shapes; nothing here trusts a name.

The frame bytes of `e` and of the returned value must belong to the enumerator alone: apart from the
forms above the method may only zero them (the local's default initialization, dead because the copy
overwrites it). Any other read, write or address of those bytes refuses the region, which then stays
as the finally pass left it. Loops that follow one another reuse the same bytes, so this is checked
once every region of the method is rewritten.

A read may also be a member of a value `Current` returns (`pair.Key` of a dictionary entry); the binder
proves both steps. Such a pair is usually copied into frame slots of its own, through one 64-bit
temporary; those slots become locals when every use of them is a write from an enumerator read, a
whole copy, a 32-bit read or a zero fill.
"""
from .wasm_exception_regions import CAUGHT_EXCEPTION, flatten
from .wasm_finally_regions import FINALLY_REGION, _CONTROL, _Machine, _Unsupported, _lists, _refuse, _statements, frame_pointer
from .wasm_record_structures import tree

ENUMERATOR_BEGIN, ENUMERATOR_NEXT, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE = 0x108, 0x109, 0x10A, 0x10B
_COPIES = {0x28: (0x36, 4), 0x29: (0x37, 8)}
# load -> (bytes read, WASM type of the value, constant instruction of that type)
_LOADS = {0x28: (4, 0x7F, 0x41), 0x29: (8, 0x7E, 0x42), 0x2A: (4, 0x7D, 0x43), 0x2B: (8, 0x7C, 0x44),
          0x2C: (1, 0x7F, 0x41), 0x2D: (1, 0x7F, 0x41), 0x2E: (2, 0x7F, 0x41), 0x2F: (2, 0x7F, 0x41)}
_STORES = {0x36: 4, 0x37: 8, 0x38: 4, 0x39: 8, 0x3A: 1, 0x3B: 2, 0x3C: 1, 0x3D: 2, 0x3E: 4}
_READS = {0x28: 4, 0x29: 8, 0x2A: 4, 0x2B: 8, 0x2C: 1, 0x2D: 1, 0x2E: 2, 0x2F: 2, 0x30: 1, 0x31: 1, 0x32: 2, 0x33: 2, 0x34: 4, 0x35: 4}
_ZERO_STORES = {(0x41, 0x36): 4, (0x41, 0x3A): 1, (0x41, 0x3B): 2, (0x42, 0x37): 8, (0x42, 0x3C): 1, (0x42, 0x3D): 2, (0x42, 0x3E): 4}


def value_copy(code, *, strict=False):
    """A getter that returns a value type by copying it out of its receiver, `*result = this.<base .. base+size>`.

    Local 0 is the result address and local 1 the receiver. Returns (base, size), or None when the body does
    anything else. The copy may go through a 64-bit temporary that packs two 32-bit halves.
    """
    from collections import Counter

    rows = [tuple(row) for row in code]
    if strict:
        if not rows or rows.pop() != (0x0b,):
            return None
        if rows[-1:] == [(0x0f,)]:
            rows.pop()
        # Only local data movement, integer address arithmetic and the two
        # word pack/unpack are needed. Exclude calls, branches, traps and drops.
        if any(row[0] not in (0x20, 0x21, 0x22, 0x28, 0x29, 0x36, 0x37, 0x41, 0x42,
                              0x6a, 0x6b, 0x84, 0x86, 0x88, 0xa7, 0xad) for row in rows):
            return None
    reads, copied_reads = Counter(), Counter()
    machine = _Machine(dict(threw=-1, roles={}, invokes={}, signature=lambda function: None, type=lambda index: None), -1)
    try:
        for row in rows:
            if row not in ((0x0b,), (0x0f,)):
                machine.step(row)
                if strict and row[0] in _COPIES:
                    reads[machine.stack[-1]] += 1
    except _Unsupported:
        return None

    def offset(address, local):
        if address == ('local', local):
            return 0
        return address[2] if address[0] == 'at' and address[1] == ('local', local) else None

    spans = {}
    for effect in machine.effects:
        if effect[0] != 'store' or effect[3][0] != 'ld' or (effect[3][1], effect[1]) not in ((0x28, 0x36), (0x29, 0x37)):
            return None
        target, source = offset(effect[2], 0), offset(effect[3][2], 1)
        if target is None or source is None or target in spans:
            return None
        spans[target] = (source, _STORES[effect[1]])
        if strict:
            copied_reads[effect[3]] += 1
    if strict and reads != copied_reads:
        return None
    size = 0
    for target, (source, width) in sorted(spans.items()):
        if target != size or source - target != spans[0][0]:
            return None
        size += width
    return (spans[0][0], size) if spans and not machine.stack else None


def wide_word_read(op, align, offset, find):
    """A 32-bit read of one half of a 64-bit integer member, such as `(uint)(pair.Key >> 32)`.

    `find(offset, op, align)` names the member read by a load of that shape, or returns None. The compiler narrows
    a shifted or truncated 64-bit member to a load of the half it uses; memory is little-endian, so the low half
    is at the member's offset and the high half four bytes above. Returns the member with the shift, or None."""
    if (op, align) != (0x28, 2):
        return None
    for shift, base in ((0, offset), (32, offset - 4)):
        wide = find(base, 0x29, 3) if base >= 0 else None
        if wide and wide.get('storage') in ('long', 'ulong') and not wide.get('components'):
            word = 'uint' if wide['storage'] == 'ulong' else 'int'
            return dict(identity=word, storage=word, type=word, target=wide['target'], inlinedAccessor=wide['inlinedAccessor'],
                        wideWord=dict(storage=wide['storage'], shift=shift))
    return None


def copied_value_member(field, type_index, size, offset, op, align):
    """Project a scalar load through the already proved whole-value copy."""
    from .wasm_state_methods import MEMORY
    from .wasm_value_abi import direct_value_member

    abi = MEMORY.get(field.get('storage'))
    if (not abi or not 0 <= offset <= size - (1 << abi[1])
            or not direct_value_member(field, type_index, store=False)):
        return None
    proof = dict(metadataFieldIndex=field['metadataFieldIndex'], typeDefinitionIndex=type_index,
                 offset=offset, storage=field['storage'])
    if (op, align) == abi[:2]:
        return dict(field, inlinedAccessor=proof)
    if field['storage'] == 'float' and (op, align) == (0x28, 2):
        return dict(identity='int', storage='int', type='int', target=field['target'],
                    readFloatBits=True, inlinedAccessor=proof)
    return None


def result_storage(function, size, describe, zero_fill, native_fill=None, *, types=None,
                   indirect_fill=None, indirect_zero=None):
    """Prove the exact nonescaping output range of a straight-line struct factory and its constructors."""
    if not 0<size<=256:
        return None
    from .wasm_record_structures import instructions
    written = set()
    calls = {}
    def holds(value):
        # A load returns the stored value. Addresses of this buffer may never be published.
        return isinstance(value,tuple) and value and (value[0]=='fp' or
                value[0]!='ld' and any(holds(part) for part in value if isinstance(part,tuple)))
    def signature(fn):
        entry=describe(fn)
        return entry[0] if entry else None
    def check(fn, arguments, chain):
        entry=describe(fn)
        _refuse(not entry or fn in chain or len(chain)>=8 or len(calls)>=16)
        sig,raw,pin=entry
        _refuse(sig['results'] or len(sig['params'])!=len(arguments) or len(raw)>1024)
        rows,_=instructions(raw,state_constants=True,typed_locals=True,object_abi=True)
        _refuse(not rows or rows[-1]!=(0x0b,))
        if rows[-2:-1]==[(0x0f,)]:
            rows=rows[:-2]
        else:
            rows=rows[:-1]
        calls[fn]=pin
        machine=_Machine(dict(threw=-1,roles={},invokes={},signature=signature,type=types or (lambda _:None)),-1)
        machine.env=dict(enumerate(arguments))
        for row in rows:
            if row[0] in _READS and machine.stack:
                address=machine.at(machine.stack[-1],row[2])
                if holds(address):
                    _refuse(address[0]!='fp' or not set(range(address[1],address[1]+_READS[row[0]]))<=written)
            machine.step(row)
            for effect in machine.effects:
                if effect[0]=='store':
                    _,op,address,value=effect
                    _refuse(holds(value))
                    if holds(address):
                        _refuse(address[0]!='fp' or not 0<=address[1]<=size-_STORES[op])
                        written.update(range(address[1],address[1]+_STORES[op]))
                elif effect[0]=='indirect':
                    _,slot,values,site=effect
                    _refuse(slot[0]!='c' or site[2]!=0 or len(values) not in (2,3)
                            or values[0][0]!='fp' or values[-1][0]!='c')
                    at,count=values[0][1],values[-1][1]
                    _refuse(not 0<count<=size or not 0<=at<=size-count)
                    dispatch=(slot[1],site[1])
                    if len(values)==2:
                        proof=indirect_zero(dispatch,at,count) if indirect_zero else None
                    else:
                        _refuse(not indirect_fill or values[1]!=('c',0) or not machine.stack
                                or machine.stack[-1]!=('res',len(machine.effects)-1))
                        proof=indirect_fill(dispatch,size,at,None,count)
                        machine.stack[-1]=('fp',at)
                    _refuse(not proof)
                    written.update(range(at,at+count))
                    calls[(-1,slot[1])]=proof
                elif effect[0]=='call':
                    _,callee,values,_=effect
                    if not any(holds(v) for v in values):
                        continue
                    if (native_fill and len(values)==3 and values[0][0]=='fp' and values[1]==('c',0)
                            and values[2][0]=='c'):
                        at,count=values[0][1],values[2][1]
                        _refuse(not 0<count<=size or not 0<=at<=size-count)
                        proof=native_fill(callee,size,at,None,count)
                        if proof:
                            written.update(range(at,at+count))
                            calls[callee]=proof
                            # A proved memset returns its destination. A later constructor can use it as this.
                            _refuse(not machine.stack or machine.stack[-1]!=('res',len(machine.effects)-1))
                            machine.stack[-1]=('fp',at)
                            continue
                    if len(values)==2 and values[0][0]=='fp' and values[1][0]=='c':
                        at,count=values[0][1],values[1][1]
                        _refuse(not 0<count<=size or not 0<=at<=size-count)
                        fill=zero_fill(callee,at,count)
                        if fill:
                            written.update(range(at,at+count))
                            calls[callee]=fill
                            continue
                    check(callee,values,chain | {fn})
                else:
                    _refuse()
            machine.effects.clear()
        _refuse(machine.stack)
    try:
        check(function,(('fp',0),('arg',1),('arg',2)),set())
    except (_Unsupported,ValueError,KeyError,IndexError):
        return None
    if written!=set(range(size)):
        return None
    indirect=[p for key,p in calls.items() if isinstance(key,tuple)]
    result=dict(bytes=size,functions={key:p for key,p in calls.items() if isinstance(key,int)})
    if indirect:
        result['tableTransfers']=indirect
    return result


def _address(rows, at, frame_local, offset):
    """Rows of `fp + offset` starting at rows[at]: 3, 1 (offset zero written without the addition) or 0."""
    if at >= len(rows) or rows[at] != (0x20, frame_local):
        return 0
    if rows[at + 1:at + 3] == [(0x41, offset), (0x6A,)]:
        return 3
    return 1 if offset == 0 else 0


def _call(rows, at, binding):
    """`method; call f` or `method; slot; call_indirect`, where method is a metadata load.

    Returns (MethodInfo address, call key, signature, row count) or None.
    """
    if at < 0 or at + 2 >= len(rows) or rows[at][0] != 0x41 or rows[at + 1] != (0x28, 2, 0):
        return None
    if rows[at + 2][0] == 0x10:
        signature = binding['signature'](rows[at + 2][1])
        return (rows[at][1], ('direct', rows[at + 2][1], 0), signature, 3) if signature else None
    if at + 3 < len(rows) and rows[at + 2][0] == 0x41 and rows[at + 3][0] == 0x11 and rows[at + 3][2] == 0:
        signature = binding['type'](rows[at + 3][1])
        return (rows[at][1], ('indirect', rows[at + 2][1], rows[at + 3][1]), signature, 4) if signature else None
    return None


def _shape(signature, parameters, results):
    return list(signature['params']) == [0x7F] * parameters and list(signature['results']) == results


def _dispose(rows, frame_local, offset, binding):
    """The finally block: at most one `Dispose(&e, method)`; otherwise only the dropped operands of an empty one."""
    call = None
    at = 0
    while at < len(rows):
        width = _address(rows, at, frame_local, offset)
        if width and rows[at + width:at + width + 1] == [(0x1A,)]:
            at += width + 1
        elif rows[at][0] == 0x41 and rows[at + 1:at + 3] == [(0x28, 2, 0), (0x1A,)]:
            at += 3
        else:
            found = _call(rows, at + width, binding) if width else None
            _refuse(not found or call is not None or not _shape(found[2], 2, []))
            call = found
            at += width + found[3]
    return call


def _copy_before(rows, end, frame_local, offset):
    """Read the contiguous, nonoverlapping frame value copy ending at `end`."""
    get = (0x20, frame_local)
    copies = []
    while end >= 4 and rows[end - 4] == get and rows[end - 3] == get and rows[end - 2][0] in _COPIES \
            and rows[end - 1][0] == _COPIES[rows[end - 2][0]][0]:
        copies.append((rows[end - 2][2], rows[end - 1][2], _COPIES[rows[end - 2][0]][1]))
        end -= 4
    # Without the copy nothing here says how many frame bytes the value occupies.
    _refuse(not copies)
    _refuse(len({target - source for source, target, _ in copies}) != 1)
    if offset is None:
        offset = min(target for _, target, _ in copies)
    covered = offset
    for target, width in sorted((target, width) for _, target, width in copies):
        _refuse(target != covered)
        covered += width
    size = covered - offset
    result = offset - (copies[0][1] - copies[0][0])
    _refuse(abs(result - offset) < size)
    return end, result, size, offset, list(reversed(copies))


def _initialisation(rows, marker, frame_local, offset, binding, *, after_branch=False, preceding=None):
    """rows[start:marker] is `GetEnumerator(&result, collection, method)` and the copy of result into the local.

    Returns (start, collection rows, MethodInfo address, call key, result offset, size).
    """
    end, result, size, offset, _ = _copy_before(rows, marker, frame_local, offset)
    if end == 0 and preceding is not None:
        # A block whose first instructions are the copy has one entry. Its
        # factory may be the last statement before that block opens.
        rows, end = preceding
    # The call is one statement of straight rows; what precedes the last control node or region is not looked at.
    floor = next((at + 1 for at in range(end - 1, -1, -1) if rows[at][0] in _CONTROL or rows[at][0] >= 0x100
                  or after_branch and rows[at][0] == 0x0d), 0)
    # An enclosing enumerator's Current can feed a local or a private frame
    # store before the nested GetEnumerator. Keep that complete statement.
    if 0 < floor < end and rows[floor - 1][0] == ENUMERATOR_CURRENT:
        current = rows[floor - 1]
        local_store = rows[floor][0] == 0x21 and rows[floor][1] != frame_local
        frame_store = (floor >= 2 and rows[floor - 2] == (0x20, frame_local)
                       and (current[3], rows[floor][0]) in ((0x7f, 0x36), (0x7e, 0x37)))
        if local_store or frame_store:
            floor += 1
    statements, _, _ = _statements(rows[floor:end], binding, frame_local)
    _refuse(not statements or statements[-1]['end'] != end - floor or statements[-1]['writes'] is None)
    start = floor + statements[-1]['start']
    width = _address(rows, start, frame_local, result)
    found = _call(rows, end - 3, binding) or _call(rows, end - 4, binding)
    _refuse(not width or not found or end - found[3] < start + width or not _shape(found[2], 3, []))
    collection = rows[start + width:end - found[3]]
    machine = _Machine(binding, frame_local)
    for row in collection:
        machine.step(tuple(row))
    _refuse(len(machine.stack) != 1)
    return start, collection, found[0], found[1], result, size, offset


def _split_packed_copy(rows, frame_local, record):
    """`t = pack(fp[a], fp[b]); fp[x] = low(t); fp[y] = high(t)`  ->  `fp[x] = fp[a]; fp[y] = fp[b]`.

    A two-word value read out of the enumerator (a key/value pair) is copied to its own frame slots through
    one 64-bit temporary. Written as two plain copies, each word is a read of the enumerator like any other.
    Only done when the temporary has no other reader.
    """
    get = (0x20, frame_local)
    offset, size = record['frameOffset'], record['size']

    def word(at):
        if rows[at:at+1] != [get]:
            return None
        load_at, displacement = at+1, 0
        if at+3 < len(rows) and rows[at+1][0] == 0x41 and rows[at+2][0] in (0x6a, 0x6b):
            load_at = at+3
            displacement = rows[at+1][1] * (1 if rows[at+2][0] == 0x6a else -1)
        if load_at+1 >= len(rows):
            return None
        load = rows[load_at]
        if load[:2] != (0x28, 2) or rows[load_at+1] != (0xAD,):
            return None
        start = displacement + load[2]
        if displacement < 0 or not offset <= start <= offset + size - 4:
            return None
        return load_at+2, (*load[:2], start), load_at != at+1

    out = []
    at = 0
    while at < len(rows):
        low = word(at)
        high = word(low[0]) if low else None
        if high:
            end, high_load, high_affine = high
            _, low_load, low_affine = low
            tail = rows[end:end+14]
            if (len(tail) == 14 and tail[:3] == [(0x42, 32), (0x86,), (0x84,)] and tail[3][0] == 0x21
                    and tail[4] == tail[8] == get and tail[5] == tail[9] == (0x20, tail[3][1])
                    and tail[6] == (0xA7,) and tail[7][:2] == (0x36, 2)
                    and tail[10:13] == [(0x42, 32), (0x88,), (0xA7,)] and tail[13][:2] == (0x36, 2)
                    and abs(tail[7][2] - high_load[2]) >= 4
                    and record['private'](tail[3], [tail[5], tail[9]])):
                out.extend([get, get, low_load, tail[7], get, get, high_load, tail[13]])
                if low_affine or high_affine:
                    record.setdefault('affineCurrentCopies', []).append(dict(
                        sourceOffsets=[low_load[2], high_load[2]], destinationOffsets=[tail[7][2], tail[13][2]]))
                at = end+14
                continue
        out.append(rows[at])
        at += 1
    return out


def _body(rows, frame_local, record, number):
    """The try block with `MoveNext(&e, method)` and reads of `e` replaced."""
    offset, size = record['frameOffset'], record['size']
    rows = _split_packed_copy(rows, frame_local, record)
    out = []
    at = 0
    while at < len(rows):
        row = rows[at]
        if row[0] in _CONTROL:
            out.append((row[0], _body(row[1], frame_local, record, number), _body(row[2], frame_local, record, number)))
            at += 1
            continue
        width = _address(rows, at, frame_local, offset)
        found = _call(rows, at + width, binding=record['binding']) if width else None
        if found and _shape(found[2], 2, [0x7F]):
            _refuse(record.setdefault('moveInfo', found[0]) != found[0])
            if found[1] not in record['moveCalls']:
                record['moveCalls'].append(found[1])
            out.append((ENUMERATOR_NEXT, number, record['moveCalls'].index(found[1])))
            at += width + found[3]
            continue
        following = rows[at + 1] if at + 1 < len(rows) else (None,)
        if row == (0x20, frame_local) and following[0] in _LOADS and offset <= following[2] \
                and following[2] + _LOADS[following[0]][0] <= offset + size:
            read = (following[0], following[1], following[2] - offset)
            if read not in record['reads']:
                record['reads'].append(read)
            out.append((ENUMERATOR_CURRENT, number, record['reads'].index(read), _LOADS[following[0]][1]))
            at += 2
            continue
        out.append(row)
        at += 1
    return out


def _residual(rows):
    """The rows with the pseudo-instructions replaced by plain ones of the same stack effect."""
    constant = {0x7F: 0x41, 0x7E: 0x42, 0x7D: 0x43, 0x7C: 0x44}
    out = []
    for row in rows:
        if row[0] in _CONTROL:
            out.append((row[0], _residual(row[1]), _residual(row[2])))
        elif row[0] == ENUMERATOR_BEGIN:
            out.append((0x1A,))
        elif row[0] == ENUMERATOR_NEXT:
            out.append((0x41, 0))
        elif row[0] == ENUMERATOR_CURRENT:
            out.append((constant[row[3]], 0))
        elif row[0] != ENUMERATOR_DISPOSE:
            out.append(row)
    return out


def _zero_fill(rows, at, frame_local, ranges):
    """`fp[x] = 0` wholly inside one of the ranges."""
    if at + 2 >= len(rows) or rows[at] != (0x20, frame_local) or rows[at + 1] not in ((0x41, 0), (0x42, 0)) or rows[at + 2] is None:
        return False
    store = rows[at + 2]
    width = _ZERO_STORES.get((rows[at + 1][0], store[0]))
    return bool(width) and any(start <= store[2] and store[2] + width <= start + size for start, size in ranges)


def _mentions(value, watched):
    """Does a symbolic value contain the address of a watched frame byte?"""
    if not isinstance(value, tuple):
        return False
    if len(value) == 2 and value[0] == 'fp':
        return value[1] in watched
    return any(_mentions(part, watched) for part in value)


def _touched(rows, watched, binding, frame_local):
    """Do these rows, at any depth, read or write a watched frame byte or let its address out of an expression?

    An address may only be used where it is computed: one passed to a call, stored, or still held in a
    local or on the operand stack when control flow joins counts as a use.
    """
    machine = _Machine(binding, frame_local)

    def settled():
        for effect in machine.effects:
            if effect[0] == 'store':
                address = effect[2]
                if address[0] == 'fp' and any(at in watched for at in range(address[1], address[1] + _STORES[effect[1]])):
                    return False
                if address[0] != 'fp' and _mentions(address, watched) or _mentions(effect[3], watched):
                    return False
            elif effect[0] in ('call', 'indirect') and _mentions(effect[2], watched):
                return False
            elif effect[0] == 'global' and effect[1] != 0 and _mentions(effect[2], watched):
                return False                                # global 0 is the stack pointer: `sp = fp` passes no address on
        machine.effects.clear()
        return True

    for row in rows:
        op = row[0]
        if op in _CONTROL or op in (0x0C, 0x0D, 0x0E, 0x0F, 0x00) or op >= 0x100 and op != CAUGHT_EXCEPTION:
            held = [value for local, value in machine.env.items() if local != frame_local] + machine.stack
            if not settled() or any(_mentions(value, watched) for value in held):
                return True
            if op in _CONTROL and (_touched(row[1], watched, binding, frame_local) or _touched(row[2], watched, binding, frame_local)):
                return True
            # Knowledge about locals does not survive a join.
            machine = _Machine(binding, frame_local)
            continue
        if op in _READS and machine.stack:
            address = machine.at(machine.stack[-1], row[2])
            if address[0] == 'fp' and any(at in watched for at in range(address[1], address[1] + _READS[op])):
                return True
            if address[0] != 'fp' and _mentions(address, watched):
                return True
        machine.step(tuple(row))
    held = [value for local, value in machine.env.items() if local != frame_local] + machine.stack
    return not settled() or any(_mentions(value, watched) for value in held)


def _result_reuse(rows, start, size, binding, frame_local):
    """Does other code only hand the hidden return buffer to calls that return a value there, and read it?

    Every touch is a call receiving exactly the buffer's start, or a load from it. A store into it,
    any other use of its address, or an address still held when control flow joins is refused.
    """
    watched = set(range(start, start + size))
    calls = 0

    def escapes(value):
        if not isinstance(value, tuple):
            return False
        if len(value) == 2 and value[0] == 'fp':
            return value[1] in watched
        if value[:1] == ('ld',) and len(value) == 3 and value[2][:1] == ('fp',) and len(value[2]) == 2:
            return False                                    # a read of the buffer, not its address
        return any(escapes(part) for part in value)

    def walk(rows):
        nonlocal calls
        machine = _Machine(binding, frame_local)

        def settled():
            nonlocal calls
            for effect in machine.effects:
                if effect[0] == 'store':
                    address = effect[2]
                    if address[0] == 'fp' and any(at in watched for at in range(address[1], address[1] + _STORES[effect[1]])):
                        return False
                    if address[0] != 'fp' and escapes(address) or escapes(effect[3]):
                        return False
                elif effect[0] in ('call', 'indirect'):
                    arguments = effect[2] if isinstance(effect[2], (list, tuple)) else ()
                    if any(argument == ('fp', start) for argument in arguments):
                        calls += 1
                    if any(argument != ('fp', start) and escapes(argument) for argument in arguments):
                        return False
                elif effect[0] == 'global' and effect[1] != 0 and escapes(effect[2]):
                    return False
            machine.effects.clear()
            return True

        for row in rows:
            op = row[0]
            if op in _CONTROL or op in (0x0C, 0x0D, 0x0E, 0x0F, 0x00) or op >= 0x100 and op != CAUGHT_EXCEPTION:
                held = [value for local, value in machine.env.items() if local != frame_local] + machine.stack
                if not settled() or any(escapes(value) for value in held):
                    return False
                if op in _CONTROL and not (walk(row[1]) and walk(row[2])):
                    return False
                machine = _Machine(binding, frame_local)
                continue
            machine.step(tuple(row))
        held = [value for local, value in machine.env.items() if local != frame_local] + machine.stack
        return settled() and not any(escapes(value) for value in held)

    return walk(rows) and calls > 0


def _replace(nodes, edits, frame_local, ranges, *, before=None):
    """A copy of the tree with each (rows, start, end, replacement) applied and the zero fills removed."""
    def walk(current):
        out = []
        at = 0
        source = current
        for rows, start, end, replacement in edits:
            if rows is current:
                source = current[:start] + [None] + current[end:]
                substitute = replacement
        while at < len(source):
            row = source[at]
            if row is None:
                out.extend(walk(substitute))
            elif row[0] in _CONTROL:
                out.append((row[0], walk(row[1]), walk(row[2])))
            elif (before is None or at < before.get(id(current),0)) and _zero_fill(source, at, frame_local, ranges):
                at += 3
                continue
            else:
                out.append(row)
            at += 1
        return out
    return walk(nodes)


def _regions(rows, found):
    for index, row in enumerate(rows):
        if row[0] in _CONTROL:
            _regions(row[1], found)
            _regions(row[2], found)
        elif row[0] == FINALLY_REGION:
            found.append((rows, index))
    return found


def _promote(nodes, frame_local, first_local):
    """Turn the frame words that hold a value copied out of an enumerator into locals.

    `var pair = e.Current` leaves the pair in frame slots: written word by word from the enumerator, copied
    whole to another slot, read word by word. Starting from the slots written directly from an enumerator
    read and following whole copies, every such word becomes a local when all its uses are one of

        fp[x] = <enumerator read>      fp[y..] = fp[x..]      load32 fp[x]      fp[x] = 0

    The caller verifies that nothing else touches those bytes. Returns (nodes, slot offsets in local order).
    """
    get = (0x20, frame_local)
    seeds, copies = set(), []

    def scan(rows):
        for at, row in enumerate(rows):
            if row[0] in _CONTROL:
                scan(row[1])
                scan(row[2])
            elif row == get and at + 3 <= len(rows):
                following = rows[at + 1:at + 4]
                if following[0][0] == ENUMERATOR_CURRENT and following[0][3] == 0x7F and len(following) > 1 and following[1][:2] == (0x36, 2):
                    seeds.add(following[1][2])
                elif len(following) == 3 and following[0] == get and following[1][0] in _COPIES and following[2][0] == _COPIES[following[1][0]][0]:
                    copies.append((following[1][2], following[2][2], _COPIES[following[1][0]][1]))

    scan(nodes)
    slots = set(seeds)
    grown = True
    while grown:
        grown = False
        for source, target, width in copies:
            if all(source + k in slots for k in range(0, width, 4)) and not all(target + k in slots for k in range(0, width, 4)):
                slots |= {target + k for k in range(0, width, 4)}
                grown = True
    if not slots or any(x % 4 for x in slots):
        return nodes, ()
    order = sorted(slots)
    local = {x: first_local + n for n, x in enumerate(order)}

    def rewrite(rows):
        out = []
        at = 0
        while at < len(rows):
            row = rows[at]
            if row[0] in _CONTROL:
                out.append((row[0], rewrite(row[1]), rewrite(row[2])))
                at += 1
                continue
            following = rows[at + 1:at + 4] if row == get else []
            if len(following) >= 2 and following[0][0] == ENUMERATOR_CURRENT and following[1][:2] == (0x36, 2) and following[1][2] in slots:
                out.extend([following[0], (0x21, local[following[1][2]])])
                at += 3
            elif (len(following) == 3 and following[0] == get and following[1][0] in _COPIES and following[2][0] == _COPIES[following[1][0]][0]
                  and all(following[1][2] + k in slots and following[2][2] + k in slots for k in range(0, _COPIES[following[1][0]][1], 4))
                  and abs(following[1][2] - following[2][2]) >= _COPIES[following[1][0]][1]):
                for k in range(0, _COPIES[following[1][0]][1], 4):
                    out.extend([(0x20, local[following[1][2] + k]), (0x21, local[following[2][2] + k])])
                at += 4
            elif following and following[0][:2] == (0x28, 2) and following[0][2] in slots:
                out.append((0x20, local[following[0][2]]))
                at += 2
            elif len(following) >= 2 and following[0] == (0x41, 0) and following[1][:2] == (0x36, 2) and following[1][2] in slots:
                out.extend([(0x41, 0), (0x21, local[following[1][2]])])
                at += 3
            elif (len(following) >= 2 and following[0] == (0x42, 0) and following[1][0] == 0x37
                  and following[1][2] in slots and following[1][2] + 4 in slots):
                out.extend([(0x41, 0), (0x21, local[following[1][2]]), (0x41, 0), (0x21, local[following[1][2] + 4])])
                at += 3
            else:
                out.append(row)
                at += 1
        return out

    return rewrite(nodes), order


def _local_assignment_suffix(rows, end, frame_local):
    """Retain pure local assignments scheduled between the copy and its protected region."""
    next_end = end
    while next_end >= 2 and rows[next_end - 1][0] == 0x21 and rows[next_end - 1][1] != frame_local:
        value = next_end - 2
        if rows[value][0] in (0xac, 0xad):
            value -= 1
            if value < 0 or rows[value][0] not in (0x20, 0x41):
                break
        elif 0x46 <= rows[value][0] <= 0x4f:
            value -= 2
            if value < 0 or rows[value + 1][0] != 0x41 or rows[value][0] != 0x20:
                break
        operand = rows[value]
        if operand[0] not in (0x20, 0x41, 0x42, 0x43, 0x44) or operand == (0x20, frame_local):
            break
        next_end = value
    return next_end


def _convert(nodes, frame_local, binding, finally_regions, skip, first, private, *, keep_later_zeros=False):
    """Rewrite every region that has the four forms; returns the new tree and the records, in region order."""
    records = []
    converted = True
    while converted:
        converted = False
        for rows, marker in _regions(nodes, []):
            identifier = rows[marker][1]
            if identifier in skip or any(record['region'] == identifier for record in records):
                continue
            try:
                region = finally_regions[identifier]
                _refuse(region.get('handler') == 'fault' or len(region['captures']) != 1)
                offset = region['captures'][0]
                dispose = _dispose(rows[marker + 2][1], frame_local, offset, binding)
                # The enumerator is obtained just before the region: in the same rows, or, when the region opens a
                # block (it has an early exit to jump past), in front of that block.
                holder, upto = rows, marker
                for _ in range(8):
                    if upto:
                        break
                    holder, upto = next((current, position) for current in _lists(nodes) for position, node in enumerate(current)
                                        if node[0] == 0x02 and node[1] is holder)
                copy_end = _local_assignment_suffix(holder, upto, frame_local)
                start, collection, get_info, get_call, result, size, _ = _initialisation(holder, copy_end, frame_local, offset, binding)
                number = first + len(records)
                record = dict(region=identifier, frameOffset=offset, size=size, resultOffset=result, getInfo=get_info, getCall=get_call,
                              moveCalls=[], reads=[], disposeInfo=dispose[0] if dispose else None, disposeCall=dispose[1] if dispose else None,
                              binding=binding, private=private)
                body = _body(rows[marker + 1][1], frame_local, record, number)
                del record['binding'], record['private']
                _refuse(not record['moveCalls'])
                begin = collection + [(ENUMERATOR_BEGIN, number)] + holder[copy_end:upto]
                region = [rows[marker], (0x02, body, []), (0x02, [(ENUMERATOR_DISPOSE, number)] if dispose else [], [])]
                edits = ([(rows, start, marker + 3, begin + region)] if holder is rows
                         else [(holder, start, upto, begin), (rows, marker, marker + 3, region)])
                before = None
                if keep_later_zeros:
                    # A result buffer reused by application code can be reset after GetEnumerator.
                    # Only initial clears in the dominating straight-line prefixes are redundant.
                    before = {id(holder):start}
                    owners = {id(arm):(current,i) for current in _lists(nodes) for i,row in enumerate(current)
                              if row[0] in _CONTROL for arm in row[1:3]}
                    outer = holder
                    while id(outer) in owners:
                        outer, limit = owners[id(outer)]
                        before[id(outer)] = limit
                # Another active region can use an earlier zero of a shared return word.
                # Keep those assignments for the reaching-definitions check.
                ranges = [(offset, size)]
                if not keep_later_zeros or len(finally_regions) == 1:
                    ranges.append((result, size))
                nodes = _replace(nodes, edits, frame_local, ranges, before=before)
            except (_Unsupported, ValueError, IndexError, KeyError, StopIteration):
                skip.add(identifier)
                continue
            records.append(record)
            converted = True
            break                                           # the row lists found above belong to the old tree
    return nodes, records


def _ordinary_loop(nodes, frame_local, binding, number, private, *, preheader=False, branches=False):
    """A copied value immediately feeds a loop, with no source cleanup call on any exit."""
    # A store in an enclosing block's preheader dominates creation. Its frame base
    # must be the one captured in the prologue and stay fixed throughout the method.
    # With `branches`, the rows before an enclosing conditional dominate both of its arms the same way.
    parents = {}
    if sum(r[0] in (0x21,0x22) and r[1]==frame_local for r in flatten(nodes)) == 1:
        parents = {id(node[1]): (rows, at) for rows in _lists(nodes)
                   for at,node in enumerate(rows) if node[0]==0x02}
        if branches:
            parents.update({id(arm): (rows, at) for rows in _lists(nodes)
                            for at,node in enumerate(rows) if node[0]==0x04 for arm in node[1:3]})
    matches = []
    for rows in _lists(nodes):
        for index, node in enumerate(rows):
            if node[0] != 0x03:
                continue
            if preheader and index == 0 and (parent := parents.get(id(rows))):
                holder, begin = parent
                if holder[begin][0] == 0x02:
                    converted = _ordinary_loop_block(nodes, holder, begin, frame_local, binding, number, private)
                    if converted:
                        matches.append(converted)
                continue
            if index < 4:
                continue
            end = index
            if preheader:
                while end > max(3,index-32) and rows[end-1][0] not in (0x36,0x37):
                    if rows[end-1][0] in _CONTROL or rows[end-1][0] in (0x00,0x0c,0x0d,0x0e,0x0f):
                        break
                    end -= 1
            if rows[end-1][0] not in (0x36,0x37):
                continue
            try:
                start, collection, info, call, result, size, offset = _initialisation(rows,end,frame_local,None,binding)
                record = dict(region=None,frameOffset=offset,size=size,resultOffset=result,getInfo=info,getCall=call,
                              moveCalls=[],reads=[],disposeInfo=None,disposeCall=None,binding=binding,private=private)
                body = _body(node[1],frame_local,record,number)
                _refuse(not record['moveCalls'] or not record['reads'])
                del record['binding'], record['private']
                ranges = [(offset,size),(result,size)]
                prefix = _replace(rows[:start],[],frame_local,ranges)
                replacement = prefix + collection + [(ENUMERATOR_BEGIN,number)] + rows[end:index] + [(0x03,body,[])]
                preheaders = {}
                outer = rows
                while id(outer) in parents:
                    outer, cut = parents[id(outer)]
                    preheaders[id(outer)] = cut
                edited = _replace(nodes,[(rows,0,index+1,replacement)],frame_local,ranges,before=preheaders)
                matches.append((edited,[record]))
            except (_Unsupported,ValueError,IndexError,KeyError):
                continue
    return matches[0] if len(matches)==1 else (nodes,[])


def _ordinary_loop_block(nodes, holder, begin, frame, binding, number, private):
    """A factory/copy just before a block dominates its initial loop and trailing Current reads."""
    try:
        end = _local_assignment_suffix(holder, begin, frame)
        start, collection, info, call, result, size, offset = _initialisation(holder, end, frame, None, binding)
        block = holder[begin]
        record = dict(region=None, frameOffset=offset, size=size, resultOffset=result, getInfo=info,
                      getCall=call, moveCalls=[], reads=[], disposeInfo=None, disposeCall=None,
                      binding=binding, private=private)
        body = _body(block[1], frame, record, number)
        _refuse(not record['moveCalls'] or not record['reads'])
        del record['binding'], record['private']
        ranges = [(offset, size), (result, size)]
        prefix = _replace(holder[:start], [], frame, ranges)
        replacement = prefix + collection + [(ENUMERATOR_BEGIN, number)] + holder[end:begin] + [(0x02, body, [])]
        return _replace(nodes, [(holder, 0, begin+1, replacement)], frame, ranges, before={}), [record]
    except (_Unsupported, ValueError, IndexError, KeyError):
        return None


def _single_advance(nodes, frame, binding, number, private):
    """Recover a single guarded advance inside a block, preserving both original branch exits."""
    matches = []
    for parent in _lists(nodes):
        for node in parent:
            if node[0] != 0x02:
                continue
            rows = node[1]
            for guard in range(4, len(rows) - 1):
                if rows[guard:guard+2] != [(0x45,), (0x0d, 0)]:
                    continue
                try:
                    call = _call(rows, guard - 3, binding) or _call(rows, guard - 4, binding)
                    if not call or not _shape(call[2], 2, [0x7f]):
                        continue
                    at = guard - call[3]
                    if at >= 3 and rows[at-3] == (0x20, frame) and rows[at-2][0] == 0x41 and rows[at-1] == (0x6a,):
                        offset, end = rows[at-2][1], at - 3
                    elif at and rows[at-1] == (0x20, frame):
                        offset, end = 0, at - 1
                    else:
                        continue
                    start, collection, info, getter, result, size, offset = _initialisation(
                        rows, end, frame, offset, binding, after_branch=True)
                    record = dict(region=None, frameOffset=offset, size=size, resultOffset=result,
                                  getInfo=info, getCall=getter, moveCalls=[], reads=[], disposeInfo=None,
                                  disposeCall=None, binding=binding, private=private)
                    body = _body(rows[end:], frame, record, number)
                    _refuse(len(record['moveCalls']) != 1 or not record['reads'])
                    del record['binding'], record['private']
                    replacement = collection + [(ENUMERATOR_BEGIN, number)] + body
                    ranges = [(offset, size), (result, size)]
                    # A zero store after the advance may belong to another value.
                    before = {id(parent): parent.index(node), id(rows): start}
                    edited = _replace(nodes, [(rows, start, len(rows), replacement)], frame, ranges, before=before)
                    matches.append((edited, [record]))
                except (_Unsupported, ValueError, IndexError, KeyError):
                    continue
    return matches[0] if len(matches) == 1 else (nodes, [])


def _guarded_advance(code):
    return any(row == (0x45,) and code[i+1] == (0x0d, 0) and code[i-1][0] in (0x10, 0x11)
               for i, row in enumerate(code[1:-1], 1))


def _shared_copy_addresses(rows, frame, frame_size):
    """Normalize a private frame copy that computes its destination base first."""
    out = []
    reg = (0x20, frame)
    at = 0
    while at < len(rows):
        tail = rows[at:at + 6]
        if (len(tail) == 6 and tail[0] == tail[3] == reg and tail[1][0] == 0x41 and tail[2] == (0x6A,)
                and tail[4][0] in _COPIES and tail[5][0] == _COPIES[tail[4][0]][0]):
            offset = tail[1][1] + tail[5][2]
            if 0 <= offset <= frame_size - _COPIES[tail[4][0]][1]:
                out.extend([reg, reg, tail[4], (tail[5][0], tail[5][1], offset)])
                at += 6
                continue
        row = rows[at]
        out.append((row[0], _shared_copy_addresses(row[1], frame, frame_size),
                    _shared_copy_addresses(row[2], frame, frame_size)) if row[0] in _CONTROL else row)
        at += 1
    return out


def _shared_enumerators(code, first, binding, catches, enumerators, local_webs):
    """Lift enumerators whose cleanup is protected by an enclosing catch."""
    from .wasm_enclosing_cleanup import CLEANUP_RELEASE, CLEANUP_RESET, CLEANUP_RETHROW

    owners = {owner['group']: owner for r in catches if (owner := r.get('cleanupOwner'))}
    if not owners:
        return code, ()
    frame = frame_pointer(code)
    frame_size = abs(code[1][1])
    try:
        nodes = _shared_copy_addresses(tree(code), frame, frame_size)
        records = []
        for group, owner in owners.items():
            _refuse(len(owner['captures']) != 1)
            offset, = owner['captures']
            holder, marker = next((rows, i) for rows in _lists(nodes) for i, r in enumerate(rows)
                                  if r == (CLEANUP_RESET, group))
            constructor, copy_start = holder, marker
            try:
                init = _initialisation(holder, marker, frame, offset, binding)
            except _Unsupported:
                constructor, copy_start = next((rows, i) for rows in _lists(nodes) for i, row in enumerate(rows)
                                               if row[0] == 0x02 and row[1] is holder)
                init = _initialisation(holder, marker, frame, offset, binding, preceding=(constructor, copy_start))
            start, collection, info, call, result, size, _ = init
            cleanup, release = next((rows, i) for rows in _lists(nodes) for i, r in enumerate(rows)
                                    if r == (CLEANUP_RELEASE, group))
            rethrow = cleanup.index((CLEANUP_RETHROW, group), release + 1)
            body = cleanup[release + 1:rethrow]
            # A discarded native metadata read is quiet only inside initialized memory.
            _refuse(any(r[0] == 0x41 and body[i+1:i+3] == [(0x28, 2, 0), (0x1A,)]
                        and (not binding.get('readable_word') or not binding['readable_word'](r[1]))
                        for i, r in enumerate(body)))
            dispose = _dispose(body, frame, offset, binding)
            if any(offset < p['frameOffset'] + p['size'] and p['frameOffset'] < offset + size for p in records):
                raise _Unsupported()
            number = len(enumerators) + len(records)
            _, definitions, webs = local_webs(nodes)

            def private(write, reads):
                key = definitions.get(id(write))
                return key is not None and set(webs[key]['writes']) == {id(write)} and set(webs[key]['reads']) == {id(r) for r in reads}

            record = dict(region=None, sharedCleanup=group, frameOffset=offset, size=size, resultOffset=result,
                          getInfo=info, getCall=call, moveCalls=[], reads=[], disposeInfo=dispose[0] if dispose else None,
                          disposeCall=dispose[1] if dispose else None, binding=binding, private=private)
            cleanup[release + 1:rethrow] = [(ENUMERATOR_DISPOSE, number)] if dispose else []
            if constructor is not holder:
                del holder[:marker]
            constructor[start:copy_start] = collection + [(ENUMERATOR_BEGIN, number)]
            nodes = _body(nodes, frame, record, number)
            _refuse(not record['moveCalls'])
            del record['binding'], record['private']
            records.append(record)

        # Declarations are hoisted for these scopes. Check assignment on every
        # original branch into a MoveNext, Current or Dispose operation.
        assigned = {}
        reads = []
        by_group = {record['sharedCleanup']: len(enumerators) + n for n, record in enumerate(records)}

        def annotated(rows):
            view = []
            for row in rows:
                op = row[0]
                if op == ENUMERATOR_BEGIN:
                    definition = tuple([0x21, first + row[1]])
                    _refuse(row[1] in assigned)
                    assigned[row[1]] = definition
                    view.append(definition)
                elif op in (ENUMERATOR_NEXT, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE):
                    read = tuple([0x20, first + row[1]])
                    reads.append((row[1], read))
                    view.append(read)
                elif op == CLEANUP_RETHROW and row[1] in by_group:
                    # The captured enumerator is out of scope after its cleanup.
                    view.append(tuple([0x21, first + by_group[row[1]]]))
                view.append((op, annotated(row[1]), annotated(row[2])) if op in _CONTROL else row)
            return view

        use, defs, webs = local_webs(annotated(nodes))
        for number, read in reads:
            origin = id(assigned[number])
            _refuse(id(read) not in use or webs[use[id(read)]]['reads'][id(read)] != {webs[defs[origin]]['writes'][origin]})
        live_ranges = [(p['frameOffset'], p['size']) for p in records]
        # Each destination is assigned by its GetEnumerator copy. The remaining
        # instructions must have no native consumer of the removed zero fills.
        nodes = _replace(nodes, [], frame, live_ranges)
        ranges = live_ranges + [(p['resultOffset'], p['size']) for p in records]
        watched = {at for start, size in ranges for at in range(start, start + size)}
        types = ()
        if _touched(_residual(nodes), watched, binding, frame):
            numbered = dict(enumerate(records, len(enumerators)))
            reused = _reuse_result(nodes, numbered, frame, first, binding, local_webs, wide_frame_size=frame_size)
            _refuse(not reused)
            nodes, slots, types = reused
            for record in records:
                record.update(valueSlots=slots, reusedResultStorage=True)
        enumerators.extend(records)
        return flatten(nodes) + [(0x0B,)], types
    except (_Unsupported, ValueError, KeyError, IndexError, StopIteration):
        return code, ()


def _snapshot_locals(nodes, records, frame, frame_size, first_local):
    """Project a private snapshot of Current onto the 32- or 64-bit members actually read.

    Follow copies backwards from each observed load. A live member must be transported
    whole by every overlapping store. Keep each enumerator's member indices separate.
    """
    get = (0x20, frame)
    groups, copies, seeds, observed = {}, [], set(), set()
    for rows in _lists(nodes):
        i = 0
        while i < len(rows):
            if rows[i] != get:
                i += 1
                continue
            tail = rows[i+1:i+4]
            if (len(tail) >= 2 and tail[0][0] == ENUMERATOR_CURRENT and
                    (tail[0][3], tail[1][0]) in ((0x7f, 0x36), (0x7e, 0x37))):
                width = _STORES[tail[1][0]]
                dst = tail[1][2]
                if dst % 4 == 0 and 2 <= tail[1][1] <= width.bit_length()-1:
                    seeds.update(range(dst, dst+width, 4))
                    groups[id(rows), i] = ('current', 3, dst, width, tail[0])
                    i += 3
                    continue
            if (len(tail) == 3 and tail[0] == get and tail[1][0] in _COPIES and
                    tail[2][0] == _COPIES[tail[1][0]][0]):
                src, dst, width = tail[1][2], tail[2][2], _COPIES[tail[1][0]][1]
                if (src % 4 == dst % 4 == 0 and
                        all(2 <= row[1] <= width.bit_length()-1 for row in tail[1:])):
                    if abs(src-dst) < width:
                        return None
                    copies.append((src, dst, width))
                    groups[id(rows), i] = ('copy', 4, dst, width, src)
                    i += 4
                    continue
            if len(tail) >= 2 and (tail[0], tail[1][0]) in (((0x41, 0), 0x36), ((0x42, 0), 0x37)):
                dst, width = tail[1][2], _STORES[tail[1][0]]
                groups[id(rows), i] = ('zero', 3, dst, width, None)
                i += 3
                continue
            if tail and tail[0][0] in _COPIES:
                op, align, at = tail[0]
                width = _COPIES[op][1]
                if at % 4 == 0 and 2 <= align <= width.bit_length()-1:
                    observed.add((at, width))
                    groups[id(rows), i] = ('read', 2, at, width, None)
                    i += 2
                    continue
            i += 1
    if not seeds:
        return None
    words = set(seeds)
    while True:
        added = {dst+k for src,dst,width in copies if all(src+i in words for i in range(0, width, 4))
                 for k in range(0, width, 4)} - words
        if not added:
            break
        words.update(added)
    if min(words) < 0 or max(words)+4 > frame_size:
        return None
    cells = {(at, width) for at, width in observed if all(x in words for x in range(at, at+width, 4))}
    while True:
        added = {(src+at-dst, n) for src,dst,width in copies for at,n in cells if dst <= at and at+n <= dst+width
                 and all(x in words for x in range(src+at-dst, src+at-dst+n, 4))} - cells
        if not added:
            break
        cells.update(added)
    order = sorted(cells)
    if not any(at in seeds for at,_ in order) or any(at+n > following for (at,n),(following,_) in zip(order, order[1:])):
        return None
    locals_ = {cell: first_local+i for i,cell in enumerate(order)}
    reads = {number: [] for number in records}

    def current(row, delta=0, width=None):
        number = row[1]
        op, align, at = records[number]['reads'][row[2]]
        split = width == 4 and row[3] == 0x7e
        key = (0x28, 2, at+delta) if split else (op, align, at)
        members = reads[number]
        if key not in members:
            members.append(key)
        return ENUMERATOR_CURRENT, number, members.index(key), 0x7f if split else row[3]

    def project(rows):
        out = []
        i = 0
        while i < len(rows):
            row = rows[i]
            group = groups.get((id(rows), i))
            if group:
                kind, length, dst, width, value = group
                if kind == 'read' and (dst, width) in locals_:
                    out.append((0x20, locals_[dst, width]))
                    i += length
                    continue
                if (kind != 'read' and dst % 4 == 0 and all(x in words for x in range(dst, dst+width, 4)) and
                        (kind != 'copy' or all(x in words for x in range(value, value+width, 4)))):
                    for (at, n), local in locals_.items():
                        if at+n <= dst or dst+width <= at:
                            continue
                        _refuse(at < dst or at+n > dst+width)
                        if kind == 'current':
                            operand = current(value, at-dst, n)
                        elif kind == 'copy':
                            operand = (0x20, locals_[value+at-dst, n])
                        else:
                            operand = (0x42 if n == 8 else 0x41, 0)
                        out.extend([operand, (0x21, local)])
                    i += length
                    continue
            if row[0] in _CONTROL:
                out.append((row[0], project(row[1]), project(row[2])))
            elif row[0] == ENUMERATOR_CURRENT:
                out.append(current(row))
            else:
                out.append(row)
            i += 1
        return out
    projected = project(nodes)
    return projected, order, reads, {x+k for x in words for k in range(4)}


def _reuse_result(nodes, records, frame_local, first_local, binding, local_webs, *, wide_frame_size=None):
    """Later pair copies can reuse the hidden return buffer only after overwriting the old words on every path."""
    watched=set()
    if wide_frame_size is not None:
        projection = _snapshot_locals(nodes, records, frame_local, wide_frame_size, first_local)
        if not projection:
            return None
        promoted, cells, reads, watched = projection
    else:
        promoted, slots = _promote(nodes, frame_local, first_local)
        if not slots:
            return None
        cells = [(at, 4) for at in slots]
    live = set()
    returned = set()
    scratch = {}
    for number, record in records.items():
        storage = range(record['frameOffset'], record['frameOffset'] + record['size'])
        if not live.isdisjoint(storage):
            return None
        live.update(storage)
        scratch[number] = range(record['resultOffset'], record['resultOffset'] + record['size'])
        returned.update(scratch[number])
    members = {x+k for x,width in cells for k in range(width)}
    if live & (returned|members|watched) or not returned & members or _touched(_residual(promoted),live | returned | members | watched,binding,frame_local):
        return None
    clobbered = []
    def with_result_writes(rows):
        proof = []
        for row in rows:
            if row[0] in _CONTROL:
                proof.append((row[0],with_result_writes(row[1]),with_result_writes(row[2])))
            else:
                proof.append(row)
                if row[0]==ENUMERATOR_BEGIN:
                    result = scratch[row[1]]
                    overwritten = [(0x21,first_local+n) for n,(at,width) in enumerate(cells)
                                   if at < result.stop and result.start < at + width]
                    proof.extend(overwritten)
                    clobbered.extend(overwritten)
        return proof
    _, definitions, webs = local_webs(with_result_writes(promoted))
    if (any(webs[definitions[id(write)]]['reads'] for write in clobbered)
            or any(w['local']>=first_local and 'entry' in w['defs'] for w in webs.values())):
        return None
    if wide_frame_size is not None:
        for number,record in records.items():
            record['reads']=reads[number]
    return promoted, [at for at,_ in cells], tuple(0x7e if width == 8 else 0x7f for _,width in cells)


def rewrite(code, local_types, first_local, binding, finally_regions, enumerators, local_webs, *, catches=()):
    """Return (code, local types) with each finally region that guards a frame enumerator rewritten; the others stay."""
    first = first_local + len(local_types)
    original = code
    before = len(enumerators)
    if catches and not finally_regions:
        shared, promoted = _shared_enumerators(code, first, binding, catches, enumerators, local_webs)
        if len(enumerators) != before:
            return shared, tuple(local_types) + promoted
    code, promoted = _rewrite(code, first, binding, finally_regions, enumerators, local_webs)
    if len(enumerators)==before and (0x03,) in original:
        try:
            frame = frame_pointer(original)
            if sum(row[0] in (0x21,0x22) and row[1]==frame for row in original)!=1:
                return code, tuple(local_types)
            normalized, aliases = _frame_aliases(original, frame, local_webs)
            expanded, helpers = _frame_transfers(normalized, frame, binding.get('frame_transfer'),
                                                resolve_slot=binding.get('frame_transfer_slot'))
            if not finally_regions or aliases or helpers:
                candidate, promoted = _rewrite(expanded, first, binding, finally_regions, enumerators, local_webs, preheader=True)
            unused, frame_reads = [], []
            if len(enumerators)==before:
                normalized, unused = _unused_frame_arguments(expanded, frame, binding.get('unused_trailing_argument'))
                if unused:
                    candidate, promoted = _rewrite(normalized, first, binding, finally_regions, enumerators, local_webs, preheader=True)
                if len(enumerators)==before and binding.get('unused_frame_parameter'):
                    normalized, more = _unused_frame_operands(normalized, frame, binding)
                    if more:
                        unused.extend(more)
                        candidate, promoted = _rewrite(normalized, first, binding, finally_regions, enumerators, local_webs, preheader=True)
                if len(enumerators)==before:
                    canonical, frame_reads = _frame_accesses(normalized, frame, binding)
                    if canonical != normalized:
                        candidate, promoted = _rewrite(canonical, first, binding, finally_regions, enumerators, local_webs, preheader=True)
            if len(enumerators)>before:
                code = candidate
                if helpers:
                    enumerators[before]['nativeFrameTransfers'] = helpers
                if aliases:
                    enumerators[before]['frameAliases'] = aliases
                if unused:
                    enumerators[before]['unusedFrameArguments'] = unused
                if frame_reads:
                    enumerators[before]['nativeFrameAccessors'] = frame_reads
        except (_Unsupported, ValueError, IndexError, KeyError):
            del enumerators[before:]
            return original, tuple(local_types)
    return code, tuple(local_types) + promoted


def _unused_frame_arguments(code, frame, resolve):
    """A pure frame address cannot escape through a callee that overwrites its argument before every read."""
    if not resolve:return code, []
    get = (0x20,frame)
    size = abs(code[1][1])
    proofs = []
    out = []
    for row in code:
        if row[0]==0x10:
            width, offset = 0, 0
            if out[-1:]==[get]:
                width = 1
            elif len(out)>=3 and out[-3]==get and out[-2][0]==0x41 and out[-1][0] in (0x6a,0x6b):
                width = 3
                offset = out[-2][1] * (1 if out[-1][0]==0x6a else -1)
            if width and 0<=offset<size:
                proof = resolve(row[1])
                if proof:
                    out[-width:] = [(0x41,0)]
                    proofs.append(dict(frameOffset=offset,callee=proof))
        out.append(row)
    return out, proofs


def _unused_frame_operands(code, frame, binding):
    """Discard a private frame address only when the corresponding WASM entry parameter is dead.

    Decode independent arguments backwards from a direct call or a literal table-zero slot.
    A load, call, branch or unknown expression ends the scan. Live operands retain their order.
    """
    get = (0x20, frame)
    frame_size = abs(code[1][1])
    out, proofs = [], []
    for row in code:
        end = len(out)
        if row[0] == 0x10:
            signature = binding['signature'](row[1])
            resolve, target = binding['unused_frame_parameter'], (row[1],)
        elif (row[0] == 0x11 and row[2] == 0 and out and out[-1][0] == 0x41
              and out[-1][1] >= 0 and binding.get('unused_slot_parameter')):
            signature = binding['type'](row[1])
            resolve, target = binding['unused_slot_parameter'], (out[-1][1], row[1])
            end -= 1  # The slot selects the callee and stays on the stack.
        else:
            signature = None
        if signature:
            for index in reversed(range(len(signature['params']))):
                if not end:
                    break
                start, offset = end - 1, None
                if end >= 3 and out[end-3] == get and out[end-2][0] == 0x41 and out[end-1][0] in (0x6a, 0x6b):
                    start = end - 3
                    offset = out[end-2][1] * (1 if out[end-1][0] == 0x6a else -1)
                elif out[start] == get:
                    offset = 0
                elif out[start][0] not in (0x20, 0x41, 0x42, 0x43, 0x44):
                    break
                if offset is not None and 0 <= offset < frame_size and signature['params'][index] == 0x7f:
                    proof = resolve(*target, index)
                    if proof:
                        out[start:end] = [(0x41, 0)]
                        proofs.append(dict(frameOffset=offset, callee=proof))
                end = start
        out.append(row)
    return out, proofs


def _frame_aliases(code, frame, local_webs):
    """Recover copy operands held in another local with a single reaching frame address."""
    source = tree([tuple(list(row)) for row in code])
    _, writes, webs = local_webs(source)
    frame_get = (0x20,frame)
    size = abs(code[1][1])
    offsets, removed, proof = {}, set(), []
    for rows in _lists(source):
        for at in range(3,len(rows)):
            write = rows[at]
            if (write[0]!=0x21 or write[1]==frame or rows[at-3]!=frame_get or rows[at-2][0]!=0x41
                    or rows[at-1][0] not in (0x6a,0x6b)):
                continue
            offset = rows[at-2][1] * (1 if rows[at-1][0]==0x6a else -1)
            web = webs[writes[id(write)]]
            if not 0<=offset<size or web['defs']!={web['writes'][id(write)]} or not web['reads']:
                continue
            for read in web['reads']:
                offsets[read] = offset
            removed.update(id(row) for row in rows[at-3:at+1])
            proof.append(dict(local=write[1],frameOffset=offset,uses=len(web['reads'])))
    if not proof:
        return code, []
    for rows in list(_lists(source)):
        out=[]
        at=0
        while at<len(rows):
            row=rows[at]
            if id(row) in removed:
                at+=1
                continue
            group=rows[at:at+4]
            if (len(group)==4 and all(r==frame_get or id(r) in offsets for r in group[:2])
                    and group[2][0] in _COPIES and group[3][0]==_COPIES[group[2][0]][0]):
                src=offsets.get(id(group[1]),0)+group[2][2]
                dst=offsets.get(id(group[0]),0)+group[3][2]
                if max(src,dst)+_COPIES[group[2][0]][1]<=size:
                    out.extend([frame_get,frame_get,(*group[2][:2],src),(*group[3][:2],dst)])
                    at+=4
                    continue
            if id(row) in offsets:
                if (len(group)>=3 and group[1] in ((0x41,0),(0x42,0)) and group[2][0] in (0x36,0x37)
                        and offsets[id(row)]+group[2][2]+(4 if group[2][0]==0x36 else 8)<=size):
                    out.extend([frame_get,group[1],(*group[2][:2],offsets[id(row)]+group[2][2])])
                    at+=3
                    continue
                out.append(frame_get)
                if offsets[id(row)]:
                    out.extend([(0x41,offsets[id(row)]),(0x6a,)])
            else:
                out.append(row)
            at+=1
        rows[:]=out
    return flatten(source)+[(0x0b,)],proof


def _frame_transfers(code, frame_local, resolve, *, resolve_slot=None):
    """Express proved, aligned private fills and copies in the same form as an unrolled copy."""
    from .wasm_frame_records import native_transfers
    frame = dict(local=frame_local,size=abs(code[1][1]))
    transfers = native_transfers(code,frame,resolve,resolve_slot=resolve_slot)
    out, proofs, skip = [], [], 0
    get = (0x20,frame_local)
    for i,row in enumerate(code):
        if i < skip:
            continue
        if i not in transfers:
            out.append(row)
            continue
        length,src,dst,count,proof = transfers[i]
        if (count>256 or count%4 or dst%4 or src is not None and
                (src%4 or abs(dst-src)<count)):
            out.append(row)
            continue
        for k in range(0,count,4):
            out.extend([get,(0x41,0)] if src is None else [get,get,(0x28,2,src+k)])
            out.append((0x36,2,dst+k))
        proofs.append(dict(instruction=i,source=src,destination=dst,bytes=count,helper=proof))
        skip = i+length
    return out,proofs


def _frame_getter(call, binding):
    """Resolve a scalar receiver load with a proved dead metadata argument."""
    if not call:
        return None
    info, (kind, target, type_index), sig, length = call
    if sig['params'] != [0x7f, 0x7f] or len(sig['results']) != 1:
        return None
    if kind == 'direct':
        prove, describe = binding.get('unused_frame_parameter'), binding.get('function')
        proof = prove(target, 1) if prove and describe else None
    else:
        prove, describe = binding.get('unused_slot_parameter'), binding.get('slot_body')
        proof = prove(target, type_index, 1) if prove and describe else None
    body = describe(target) if proof else None
    if not body or body['sha256'] != proof['sha256'] or body['typeSignature'] != sig or body['locals'] not in ((), []):
        return None
    rows = body['code']
    if (len(rows) not in (3, 4) or rows[0] != (0x20, 0) or rows[1][0] not in _LOADS
            or rows[2:] not in ([(0x0b,)], [(0x0f,), (0x0b,)])):
        return None
    width, native_type, _ = _LOADS[rows[1][0]]
    if sig['results'] == [native_type]:
        return rows[1], width, info, length, proof


def _frame_accesses(code, frame, binding):
    """Canonicalize private copies and calls whose entire body is a scalar load from their receiver."""
    get = (0x20, frame)
    size = abs(code[1][1])
    def address(index):
        if index >= len(code) or code[index] != get:
            return None
        if index+2 < len(code) and code[index+1][0] == 0x41 and code[index+2][0] in (0x6a, 0x6b):
            offset = code[index+1][1] * (1 if code[index+2][0] == 0x6a else -1)
            return (index+3, offset) if 0 <= offset < size else None
        return index+1, 0

    out, proofs = [], []
    i = 0
    while i < len(code):
        destination = address(i)
        if destination:
            end, base = destination
            source = address(end)
            if source:
                at, src = source
                if at+1 < len(code) and code[at][0] in _COPIES:
                    load, store = code[at:at+2]
                    op, width = _COPIES[load[0]]
                    if store[0] == op and base+store[2]+width <= size and src+load[2]+width <= size:
                        out.extend([get, get, (*load[:2], src+load[2]), (*store[:2], base+store[2])])
                        i = at+2
                        continue
            getter = _frame_getter(_call(code, end, binding), binding)
            if getter:
                (op, align, field), width, info, length, proof = getter
                if base+field+width <= size:
                    # Preserve the original metadata load even when its value is unused.
                    out.extend([*code[end:end+2], (0x1a,), get, (op, align, base+field)])
                    proofs.append(dict(instruction=i, frameOffset=base, memberOffset=field, bytes=width,
                                       metadataAddress=info, callee=proof))
                    i = end+length
                    continue
        out.append(code[i])
        i += 1
    return out, proofs


def _rewrite(code, new_local, binding, finally_regions, enumerators, local_webs, *, preheader=False):
    before = len(enumerators)
    result = _rewrite_loops(code, new_local, binding, finally_regions, enumerators, local_webs, preheader=preheader)
    if len(enumerators) == before and not finally_regions:
        # Nothing was recovered: the loop may sit in a conditional whose preceding rows clear the enumerator.
        result = _rewrite_loops(code, new_local, binding, finally_regions, enumerators, local_webs,
                                preheader=preheader, branches=True)
    return result


def _rewrite_loops(code, new_local, binding, finally_regions, enumerators, local_webs, *, preheader=False, branches=False):
    if not preheader and not finally_regions and not _guarded_advance(code) and not any(op==(0x03,) and i and code[i-1][0] in (0x36,0x37) for i,op in enumerate(code)):
        return code, ()
    try:
        frame_local = frame_pointer(code)
        # Rows are told apart by identity (the webs of locals): give every instruction its own object.
        original = tree([tuple(list(r)) for r in code])
    except (_Unsupported, ValueError, IndexError):
        return code, ()
    # Consecutive loops reuse the same frame bytes, so the bytes are checked once every loop is rewritten:
    # what is left may not touch any enumerator's bytes. A region that fails is left out and the rest redone.
    try:
        _uses, definitions, webs = local_webs(original)
    except (ValueError, IndexError, KeyError):
        return code, ()

    def private(write, reads):
        web = definitions.get(id(write))
        return web is not None and set(webs[web]['writes']) == {id(write)} and set(webs[web]['reads']) == {id(r) for r in reads}

    skip = set()
    while True:
        if finally_regions:
            nodes, records = _convert(original, frame_local, binding, finally_regions, skip, len(enumerators), private)
        else:
            if skip:
                return code, ()
            nodes, records = _ordinary_loop(original,frame_local,binding,len(enumerators),private,preheader=preheader,
                                            branches=branches)
            if not records and _guarded_advance(code):
                nodes, records = _single_advance(original,frame_local,binding,len(enumerators),private)
        if not records:
            return code, ()
        try:
            residual = _residual(nodes)
            failed = {record['region'] for record in records
                      if _touched(residual, {at for begin in (record['frameOffset'], record['resultOffset'])
                                             for at in range(begin, begin + record['size'])}, binding, frame_local)}
        except (_Unsupported, ValueError, IndexError, KeyError):
            return code, ()
        if failed:
            try:
                if finally_regions:
                    converted = {record['region'] for record in records}
                    nodes, records = _convert(original,frame_local,binding,finally_regions,set(),len(enumerators),
                                              private,keep_later_zeros=True)
                    _refuse({record['region'] for record in records} != converted)
                numbered = dict(enumerate(records, len(enumerators)))
                reuse = _reuse_result(nodes,numbered,frame_local,new_local,binding,local_webs)
                if not reuse:
                    reuse=_reuse_result(nodes,numbered,frame_local,new_local,binding,local_webs,
                                        wide_frame_size=abs(code[1][1]))
                if reuse:
                    promoted, slots, types = reuse
                    for record in records:
                        record['valueSlots'] = slots
                        if finally_regions:
                            record['reusedResultStorage'] = True
                    enumerators.extend(records)
                    return flatten(promoted) + [(0x0B,)], types
                if (finally_regions or preheader) and len(records)==1 and binding.get('scalar_box'):
                    from .wasm_enumerator_storage import boxed_frame_accesses
                    record, = records
                    ranges = [(record[key], record['size']) for key in ('frameOffset', 'resultOffset')]
                    scoped = nodes
                    if not finally_regions:
                        begin = (ENUMERATOR_BEGIN, len(enumerators))
                        boundary = next(n for n, row in enumerate(nodes)
                                        if row == begin or row[0] in _CONTROL and begin in flatten([row]))
                        scoped = _replace(nodes, [], frame_local, ranges, before={id(nodes): boundary})
                    view, boxed = boxed_frame_accesses(scoped, [(start,start+size) for start,size in ranges[1:]], frame_local, binding)
                    watched = {at for start, size in ranges for at in range(start, start+size)}
                    if boxed and not _touched(_residual(view), watched, binding, frame_local):
                        record['boxedResultAccesses'] = boxed
                        enumerators.extend(records)
                        return flatten(scoped) + [(0x0b,)], ()
            except (_Unsupported,ValueError,IndexError,KeyError):
                pass
            # Later code can pass GetEnumerator's hidden return buffer to another call that returns a value
            # there. The enumerator's own bytes stay private; lowering must type the buffer as one managed
            # value, whose reads it then proves after their writes (residualResultBuffer). Lowering asks for
            # this only once one buffer is found to hold both values.
            try:
                shared = [record for record in records if record['region'] in failed] if binding.get('sharedResultBuffer') else []
                residual = _residual(nodes)
                if shared and all(
                        abs(record['frameOffset'] - record['resultOffset']) >= record['size']
                        and not _touched(residual, set(range(record['frameOffset'], record['frameOffset'] + record['size'])),
                                         binding, frame_local)
                        and _result_reuse(residual, record['resultOffset'], record['size'], binding, frame_local)
                        for record in shared):
                    for record in shared:
                        record['residualResultBuffer'] = dict(offset=record['resultOffset'], bytes=record['size'])
                    enumerators.extend(records)
                    return flatten(nodes) + [(0x0B,)], ()
            except (_Unsupported,ValueError,IndexError,KeyError):
                pass
        if not failed:
            enumerators.extend(records)
            # Values copied out of an enumerator into frame slots become locals, when nothing else uses the slots.
            try:
                promoted, slots = _promote(nodes, frame_local, new_local)
                watched = {x+k for x in slots for k in range(4)}
                boxed = []
                promoted_private = bool(slots) and not _touched(_residual(promoted),watched,binding,frame_local)
                if slots and not promoted_private and binding.get('scalar_box'):
                    from .wasm_enumerator_storage import boxed_frame_accesses, snapshot_words_live
                    clobbers = {}
                    ranges = [(start,start+4) for start in slots]
                    view, boxed = boxed_frame_accesses(promoted,ranges,frame_local,binding,clobbers=clobbers)
                    promoted_private = bool(boxed) and not _touched(_residual(view),watched,binding,frame_local) and not snapshot_words_live(
                        promoted,new_local,slots,clobbers,local_webs)
                if promoted_private:
                    for record in records:
                        record['valueSlots'] = slots
                        if boxed:
                            record['boxedSnapshotAccesses'] = boxed
                    return flatten(promoted) + [(0x0B,)], (0x7f,) * len(slots)
            except (_Unsupported, ValueError, IndexError, KeyError):
                pass
            return flatten(nodes) + [(0x0B,)], ()
        skip |= failed
