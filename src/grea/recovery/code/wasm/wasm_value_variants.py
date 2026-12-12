"""Check the value-type implementations of an open generic method against its reference-shared body.

The reference-shared body is the one lowered to source. A value-type implementation is accepted when it is
that same body with the open parameter's values kept in their own representation:

- a local or a call ABI position that moves a word in the shared body may move the value type's own WASM type;
- where the shared body uses the reference itself, the value body may first box the value through the
  method context's class of that parameter and a reviewed box helper.

Everything else has to be the same: control flow, constants, memory accesses, resolved call targets, the
ABI of every indirect call and the reaching definitions of every local read and write. The original module
is valid WASM, so a wider value can only flow between the positions that differ. Slots of the private
frame are compared by the order of their first access, because a wider spill moves the other slots.
"""

from .wasm_boxed_parameters import PRIMITIVES, _dispatch, _require, comparable, prepared
from .wasm_open_context import _definitions
from .wasm_shared_events import table_binding

STORES = {0x36, 0x37, 0x38, 0x39, 0x3a, 0x3b}
LOADS = set(range(0x28, 0x36))


def erase_boxes(code, frame, method_info, classify, prove_box):
    """Replace every proved box of a generic value held in a local by a read of that local."""
    proofs = []
    if not frame:
        return code, proofs
    fp = (0x20, frame['local'])
    while True:
        for start in range(len(code) - 6):
            value, store = code[start + 1], code[start + 2]
            context = start + 3
            if (code[start] != fp or value[0] != 0x20 or value[1] == frame['local'] or store[0] not in STORES
                    or code[context:context + 2] != [(0x20, method_info), (0x28, 2, 28)] or code[context + 2][0] != 0x41):
                continue
            at = store[2]
            try:
                lookup, address = _dispatch(code, context + 3)
                operand = [fp, (0x41, at), (0x6a,)]
                if code[address:address + 3] != operand:
                    # The address of the first frame word is the frame pointer itself.
                    operand = [fp]
                    if at or code[address] != fp:
                        continue
                box, after = _dispatch(code, address + len(operand))
            except ValueError:
                continue
            break
        else:
            return code, proofs
        reaching = _definitions(code)
        _require(reaching(code[context]) == {-1}, 'Box class is read after the MethodInfo was overwritten')
        position, primitive, class_proof = classify(code[context + 2][1], lookup)
        _, expected_store, align = primitive
        _require(store[:2] == (expected_store, align) and at % (1 << align) == 0 and 0 <= at <= frame['size'] - (1 << align),
                 'Box spill width differs from the value type')
        proof = dict(parameter=position, frameOffset=at, width=1 << align, context=class_proof, box=prove_box(box))
        source = reaching(value)
        if after < len(code) and code[after][0] == 0x21:
            out = code[after][1]
            uses = [i for i, row in enumerate(code) if row == (0x20, out) and after in reaching(row)]
            _require(uses and all(reaching(code[i]) == {after} for i in uses),
                     'Box result is unused or joins another definition')
            removed = after + 1 - start
            rewritten = code[:start] + [(0x20, value[1]) if i in uses else row
                                        for i, row in enumerate(code[after + 1:], after + 1)]
            sites = [i - removed for i in uses]
        else:
            # The box result stays on the operand stack for its consumer.
            removed = after - start - 1
            rewritten = code[:start] + [(0x20, value[1])] + code[after:]
            sites = [start]
            proof['directOperand'] = True
        # The value read in place of the box has to be the value that was boxed.
        after_reaching = _definitions(rewritten)
        original = lambda index: index if index < start else index + removed
        _require(all({original(d) if d >= 0 else d for d in after_reaching(rewritten[i])} == source for i in sites),
                 'Boxed value is redefined before the box is used')
        proofs.append(proof)
        code = rewritten


def name_frame_slots(code, frame):
    """Name each private frame slot by the order of its first access instead of its offset.

    A value body can lay out its private frame differently (a wider spill moves the other slots). Only
    accesses whose base is the frame pointer itself are named: a load directly on it, its address
    `fp + offset`, and a store of one constant or local through it. Any other offset stays as it is.
    """
    if not frame:
        return code
    fp = (0x20, frame['local'])
    names = {}
    out = list(code)

    def slot(offset):
        return ('frame-slot', names.setdefault(offset, len(names)))

    for i, row in enumerate(code[:-1]):
        if row != fp:
            continue
        following = code[i + 1]
        if following[0] in LOADS:
            out[i + 1] = following[:2] + (slot(following[2]),)
        elif following[0] == 0x41 and code[i + 2:i + 3] == [(0x6a,)]:
            out[i + 1] = (0x41, slot(following[1]))
        elif (following[0] in (0x41, 0x42, 0x20) and following != fp and i + 2 < len(code)
                and code[i + 2][0] in STORES):
            out[i + 2] = code[i + 2][:2] + (slot(code[i + 2][2]),)
    return out


def same_shape(reference, value, widths):
    """Rows are equal, or differ only in the representation of a value the shared body moves as a word."""
    if len(reference) != len(value):
        return False
    for expected, actual in zip(reference, value):
        if expected == actual:
            continue
        if (expected[0] in (0x20, 0x21, 0x22) and actual[0] == expected[0] and actual[2] == expected[2]
                and expected[1] == 127 and actual[1] in widths):
            continue
        if (expected[0] == actual[0] == -3 and len(expected[1]) == len(actual[1]) and len(expected[2]) == len(actual[2])
                and all(a == b or a == 127 and b in widths for a, b in zip(expected[1] + expected[2], actual[1] + actual[2]))):
            continue
        return False
    return True


def implementations(entries, functions, *, parameters, parameter_position, reference, method_spec, initializer, usage,
                    bindings, types, dispatch, context, lookup, runtime_check, shared_memory, class_arguments=False):
    """Prove every registered value implementation against the one reference-shared function.

    `parameters` holds the positions of the open parameters that have value instantiations,
    `parameter_position(type)` names the method's own parameter a registered type stands for, and
    `reference(argument)` says whether a closed argument is a reference type. With `class_arguments` the open
    parameters are those of the declaring generic class (a method of a generic class) instead of the method's
    own. Returns the registrations of the shared function and one evidence row per registration.
    """
    segments = {key[2] for key in entries}
    if len(segments) > 1:
        _require(segments <= shared_memory, 'Value variants do not share a verified initial memory')
        first = min(segments)
        for other in segments - {first}:
            table_binding(bindings[first], bindings[other])
    shared, values = {}, []
    for key in sorted(entries):
        arguments = method_spec(key[0])[1 if class_arguments else 2]
        kinds = {p: arguments[p] for p in parameters}
        if all(reference(a) for a in kinds.values()):
            shared.setdefault((key[2], key[3]), []).append(key)
        else:
            _require(all(reference(a) or a.get('typeKind') in PRIMITIVES for a in kinds.values()),
                     'Generic value representation is not a primitive')
            values.append((key, kinds))
    _require(len(shared) == 1 and values, 'Value variants need one reference-shared function and a value registration')

    def shape(key, kinds):
        spec, slot, sh, fn = key
        cb, data, segment = functions[slot]
        _require(cb and sh == segment and cb['functionIndex'] == fn and cb['bytes'] <= 8192, 'Invalid generic function binding')
        abi = cb['typeSignature']
        code, frame, locals_, addresses = prepared(cb, data, bindings[sh]['globals'], initializer(sh), usage)
        boxes = []
        if kinds is not None:
            def classify(index, target):
                td, proof = context(index, 'class')
                position = parameter_position(td)
                _require(position in kinds and kinds[position].get('typeKind') in PRIMITIVES,
                         'Box class is not a value-instantiated parameter')
                module, body = dispatch(sh, target)
                _require(body, 'Unbound boxing class lookup')
                return position, PRIMITIVES[kinds[position]['typeKind']], dict(**proof, lookup=lookup(module, body['functionIndex']))

            def prove_box(target):
                review = runtime_check(sh, target)
                _require(review and review['kind'] == 'box', 'Box conversion needs a reviewed runtime helper')
                return review['sourceHelper']

            code, boxes = erase_boxes(code, frame, len(abi['params']) - 1, classify, prove_box)
        rows = comparable(name_frame_slots(code, frame), abi, locals_, lambda target: dispatch(sh, target), types[sh])
        return (abi, addresses, rows), dict(methodSpecIndex=spec, slot=slot, segmentSha256=sh, functionIndex=fn,
                                            sha256=cb['sha256'], shadowedForwarders=entries[key]), boxes

    (shared_keys,) = shared.values()
    expected, _, _ = shape(shared_keys[0], None)
    evidence = [dict(shape(key, None)[1], representation='reference-shared') for key in shared_keys]
    for key, kinds in values:
        actual, row, boxes = shape(key, kinds)
        widths = {PRIMITIVES[a['typeKind']][0] for a in kinds.values() if a.get('typeKind') in PRIMITIVES}
        _require(actual[:2] == expected[:2] and same_shape(expected[2], actual[2], widths),
                 'Value implementation differs from the reference-shared body beyond its value representation')
        evidence.append(dict(row, representation='value', arguments={str(p): a.get('name') for p, a in kinds.items()},
                             boxes=boxes))
    return shared_keys, evidence
