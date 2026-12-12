"""Source-bound instance event updates emitted by IL2CPP for unshared wasm32."""
from .wasm_metadata_guards import rewrite
from .wasm_record_structures import instructions, tree


def dispatch(rows, at):
    op = rows[at]
    if op[0] == 0x10:
        return ('direct', op[1], None), at + 1
    if op[0] == 0x41 and at + 1 < len(rows):
        call = rows[at + 1]
        if call[0] == 0x11 and call[2] == 0:
            return ('indirect', op[1], call[1]), at + 2
    raise ValueError('Event update has an unbound dispatch')


def checked_cast(body, isinst, throw_signature, sealed):
    """Both wrappers return the same object or null on every successful path."""
    code, locals_ = instructions(body, object_abi=True, typed_locals=True, state_constants=True)
    if locals_ != (0x7f,) or len(code) < 10:
        raise ValueError('Invalid delegate cast locals')
    null_test = [(0x02,), (0x20, 0), (0x45,)]
    success = [(0x21, 2), (0x20, 2), (0x0d, 0)]
    failure = [(0x20, 0), (0x20, 1)]
    end = [(0x00,), (0x0b,), (0x20, 2), (0x0f,), (0x0b,)]
    # The failure helper cannot be reached by a null or by a result of the
    # same concrete type as both arguments to Delegate.Combine/Remove.
    if (code[-8:-6] != failure or code[-6][0] != 0x10 or code[-5:] != end
            or throw_signature(code[-6][1]) != dict(params=[0x7f, 0x7f], results=[])):
        raise ValueError('Invalid delegate cast failure path')
    check = code[:-8]
    assignable = null_test + [(0x04,), (0x0c, 1), (0x0b,), (0x20, 0), (0x20, 1)]
    if check[:len(assignable)] == assignable and check[len(assignable)+1:] == success:
        op = check[len(assignable)]
        if op[0] == 0x10:
            proof = isinst(op[1])
            if proof and proof['kind'] == 'isinst':
                return dict(check='source-isinst', isinst=proof['sourceHelper'], failureFunction=code[-6][1])
    # A sealed delegate can use a direct object-header class comparison.
    exact = null_test + [(0x0d, 0), (0x20, 0), (0x04,), (0x20, 0), (0x41, 0),
                         (0x20, 0), (0x28, 2, 0), (0x20, 1), (0x46,), (0x1b,),
                         (0x21, 2), (0x05,), (0x41, 0), (0x21, 2), (0x0b,),
                         (0x20, 2), (0x0d, 0)]
    if sealed and check == exact:
        return dict(check='sealed-object-class', failureFunction=code[-6][1])
    raise ValueError('Unproved delegate cast success path')


def update_shape(body, initializer=None, resolve_usage=None, *, shared=False):
    """Bind the actual field, call operands and every load/store in the retry loop."""
    code, locals_ = instructions(body, state_constants=True, object_abi=True, typed_locals=True)
    rows = tree(code)
    initialized = []
    if not shared:
        rows = rewrite(rows, initializer, resolve_usage, initialized)
        if len(initialized) != 1 or initialized[0]['guard']['path'] != [0]:
            raise ValueError('Missing typed instance event update loop')
    if (locals_ != (0x7f,) * (5 if shared else 4) or len(rows) != 8 or rows[1][0] != 0x41
            or rows[3][0] != 0x21 or rows[-1][0] != 0x03 or rows[-1][2]):
        raise ValueError('Missing typed instance event update loop')
    offset = rows[1][1]
    address = rows[3][1]
    get, put = lambda i: (0x20, i), lambda i: (0x21, i)
    if rows[:7] != [get(0), (0x41, offset), (0x6a,), put(address), get(0), (0x28, 2, offset), put(0)]:
        raise ValueError('Event update address and initial field read differ')
    loop = rows[-1][1]
    if len(loop) < 32 or loop[1][0] != 0x21 or loop[:5] != [get(0), loop[1], get(0), get(1), (0x41, 0)]:
        raise ValueError('Event update does not combine the previous value and handler')
    operation, at = dispatch(loop, 5)
    if shared:
        # Parameter 2 still holds the accessor's MethodInfo. Its declaring
        # class supplies the inflated delegate class for this exact call.
        if loop[at:at+3] != [get(2), (0x28,2,16), (0x28,2,96)] or loop[at+3][0] != 0x41:
            raise ValueError('Event cast lacks its original method class context')
        context = loop[at+3][1]
        lookup, at = dispatch(loop, at+4)
        binding = dict(contextIndex=context, lookup=lookup)
    else:
        binding = initialized[0]
        if loop[at:at+2] != [(0x41, binding['address']), (0x28, 2, 0)]:
            raise ValueError('Delegate cast uses a different type token')
        at += 2
    cast, at = dispatch(loop, at)
    tail = loop[at:]
    if len(tail) != 23 or any(tail[n][0] != 0x21 for n in (0, 3, 7)):
        raise ValueError('Incomplete event reference exchange')
    previous, updated, observed, equal = loop[1][1], tail[0][1], tail[3][1], tail[7][1]
    scratch = {previous, updated, observed, equal}
    if (len(scratch) != 4 or address in scratch
            or scratch | {address} != (set(range(3,8)) if shared else set(range(2,7)))
            or not shared and address != 2):
        raise ValueError('Aliased event exchange locals')
    if tail != [put(updated), get(address), (0x28, 2, 0), put(observed),
                get(0), get(observed), (0x46,), put(equal),
                get(address), get(updated), get(observed), get(equal), (0x1b,), (0x36, 2, 0),
                get(0), get(observed), get(equal), (0x1b,), put(0),
                get(previous), get(0), (0x47,), (0x0d, 0)]:
        raise ValueError('Event update store, reference identity or retry condition differs')
    return offset, binding, operation, cast


def render(event, field, operation, cast, initialized=None, *, context=None):
    field_name = 'this.@' + field['target']
    handler = field['type']
    source = [
        f'{handler} greaEventCurrent = {field_name};',
        f'{handler} greaEventPrevious;',
        'do {',
        '    greaEventPrevious = greaEventCurrent;',
        f'    var greaEventNext = ({handler})global::System.Delegate.{operation["name"]}(greaEventPrevious, @value);',
        f'    greaEventCurrent = global::System.Threading.Interlocked.CompareExchange(ref {field_name}, greaEventNext, greaEventPrevious);',
        '} while (!object.ReferenceEquals(greaEventCurrent, greaEventPrevious));',
    ]
    proof = dict(kind='event-reference-update', event=event, metadataFieldIndex=field['metadataFieldIndex'],
                 fieldOffset=field['offset'], delegateOperation=operation['evidence'], cast=cast,
                 memory='unshared-wasm32')
    if context is None:
        proof['initialized'] = initialized
    else:
        proof['classContext'] = context
    return dict(kind='event-reference-update', source='\n'.join(source), fields=[field['offset']],
                stateIR=dict(operations=[proof]), dependenciesNotClaimedRestored=[operation['metadataMethodIndex']])
