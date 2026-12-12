"""Decisions for calls an inlined generic method makes through its declaring class context."""

from .wasm_generic_facts import closed

_PURE_TAIL = frozenset((0x41, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4A, 0x4B, 0x4C, 0x4D, 0x4E, 0x4F,
                        0x6A, 0x6B, 0x6C, 0x71, 0x72, 0x73, 0x74, 0x75, 0x76))


def closed_callee_arguments(class_inst, container, arguments, *, parameter_kind=19):
    """Substitute the enclosing instantiation into a context MethodSpec.

    The slot is written against the declaring class's parameters. Each argument must already be
    closed or be exactly one of those parameters; a nested or foreign open type is not substituted.
    """
    if not arguments or not all(closed(a) for a in arguments):
        raise ValueError('inlined method class arguments are not closed')
    result = []
    for td in class_inst:
        if closed(td):
            result.append(td)
            continue
        n = td.get('number', -1)
        if (td.get('typeKind') != parameter_kind or td.get('genericContainerIndex') != container or td.get('byRef')
                or td.get('pinned') or not 0 <= n < len(arguments)):
            raise ValueError('context callee arguments are not the caller '+('method' if parameter_kind==30 else 'class')+' parameters')
        result.append(arguments[n])
    return result


def method_context_forwarder(code, params, call_type, offset, nargs):
    """Read an entire forwarding body using its own MethodInfo's method context."""
    if not params or params[-1] != 0x7f:
        return None
    info = len(params) - 1
    entry = [(0x20, info), (0x28, 2, 28), (0x28, 2, offset)]
    suffix = entry + entry + [(0x28, 2, 4), (0x11, call_type, 0)]
    if code == code[:nargs] + suffix + [(0x0f,), (0x0b,)]:
        code = code[:-2] + [(0x0b,)]
    if code != code[:nargs] + suffix + [(0x0b,)]:
        return None
    pushes = []
    for row in code[:nargs]:
        if row[0] == 0x20 and 0 <= row[1] < info:
            pushes.append(('param', row[1]))
        elif row[0] == 0x41:
            pushes.append(('const', row[1]))
        else:
            return None
    if [value for kind, value in pushes if kind == 'param'] != list(range(info)):
        return None
    return pushes


def forwarder_tail(tail, forwarder_results, call_results):
    """Whether the rows after a forwarder's call keep the caller's sequence a call to the forwarder.

    A void forwarder may only drop its callee's single result. Otherwise both return the same
    type and any tail is a short pure computation on an i32 result, which must recur in the caller.
    """
    if forwarder_results != call_results:
        return not forwarder_results and len(call_results) == 1 and tail == [(0x1A,)]
    if any(row[0] not in _PURE_TAIL for row in tail) or len(tail) > 12:
        return False
    return not tail or call_results == [0x7F]


def forwarder_stores(rows, first, parameters, *, unused=()):
    """A void instance wrapper stores its remaining scalar arguments on this after the context call."""
    count = len(parameters) - first - len(unused)
    if not 1 <= first < len(parameters) or not 1 <= count <= 8 or len(rows) != 3 * count:
        return None
    words = {0x36: (0x7f, 2), 0x37: (0x7e, 3), 0x38: (0x7d, 2), 0x39: (0x7c, 3)}
    stores = []
    written = set()
    for at in range(0, len(rows), 3):
        receiver, value, write = rows[at:at+3]
        if receiver != (0x20, 0) or value[0] != 0x20 or len(write) != 3 or write[0] not in words:
            return None
        arg = value[1]
        kind, alignment = words[write[0]]
        offset = write[2]
        lanes = range(offset, offset + (1 << alignment))
        if (not first <= arg < len(parameters) or parameters[arg] != kind or write[1] > alignment
                or offset < 8 or offset % (1 << write[1]) or not written.isdisjoint(lanes)):
            return None
        written.update(lanes)
        stores.append((arg, write))
    if sorted([arg for arg, _ in stores] + list(unused)) != list(range(first, len(parameters))):
        return None
    return stores


def store_arguments_at(rows, call, offset, first, stores):
    """Bind the caller's pure trailing arguments and the exact receiver of every original write."""
    start = call - 9 - first
    if start < 0:
        raise ValueError('Object IR generic post-call store receiver is unproved at dispatch')
    inputs = rows[start:start+first]
    info = rows[start+first:call]
    chain = [(0x28,2,16), (0x28,2,96), (0x28,2,offset)]
    if (inputs[0][0] != 0x20 or any(row[0] not in (0x20,0x41,0x42,0x43,0x44) for row in inputs)
            or info[0][0] != 0x20 or info[:4] != info[4:8] or info[1:4] != chain or info[-1] != (0x28,2,4)):
        raise ValueError('Object IR generic post-call store receiver or context differs')
    arguments = []
    for index, (parameter, write) in enumerate(stores):
        at = call + 1 + 3 * index
        tail = rows[at:at+3]
        if (len(tail) != 3 or tail[0] != inputs[0] or tail[2] != write
                or tail[1][0] not in (0x20,0x41,0x42,0x43,0x44)):
            raise ValueError('Object IR generic post-call store field or receiver differs after dispatch')
        arguments.append((parameter, tail[1]))
    return arguments


def receiver_field_site(rows, call, offset, load, frame, resolve_usage=None):
    """Locate the original receiver read after a void class-context call.

    Follow unconditional block entries and the pure operands pushed before
    the read. The lowerer still evaluates each of those operands at its site.
    """
    prefix = rows[call-10:call] if call >= 10 else []
    if (len(prefix)!=10 or prefix[0][0]!=0x20 or prefix[1][0]!=0x20 or
            prefix[1:5]!=prefix[5:9] or prefix[2:5]!=[(0x28,2,16),(0x28,2,96),(0x28,2,offset)] or
            prefix[-1]!=(0x28,2,4) or load[:2]!=(0x28,2)):
        raise ValueError('Object IR generic getter receiver is unproved at dispatch')
    at = call+1
    while at < len(rows) and rows[at][0] == 0x02:
        rows = rows[at][1]
        at = 0
    end = min(at+32,len(rows))
    operands = 0
    while at < end:
        if rows[at:at+2] == [prefix[0],load]:
            return id(rows), at
        address = rows[at:at+3]
        if (frame and len(address)==3 and address[0]==(0x20,frame['local']) and address[1][0]==0x41 and
                address[2]==(0x6a,) and 0<=address[1][1]<frame['size'] and address[1][1]%4==0):
            at += 3
            operands += 1
        elif (resolve_usage and len(address)==3 and address[0][0]==0x41 and address[1]==(0x28,2,0)
              and address[2][0]==0x21 and address[2][1]!=prefix[0][1]
              and (not frame or address[2][1]!=frame['local']) and resolve_usage(address[0][1])):
            # A separately bound metadata pointer for a later call. Its local write
            # is emitted normally and cannot replace the getter's receiver.
            at += 3
        elif rows[at][0] in (0x20,0x41,0x42,0x43,0x44):
            at += 1
            operands += 1
        elif operands and rows[at][0] in (0xac,0xad):
            at += 1
        elif operands >= 2 and rows[at][0] in (0x71,0x72,0x73,0x74,0x75,0x76,0x83,0x84,0x85,0x86,0x87,0x88):
            at += 1
            operands -= 1
        elif (operands and rows[at][0]==0x21 and rows[at][1]!=prefix[0][1]
              and (not frame or rows[at][1]!=frame['local'])):
            at += 1
            operands -= 1
        else:
            break
    raise ValueError('Object IR generic getter field or receiver differs after dispatch')
