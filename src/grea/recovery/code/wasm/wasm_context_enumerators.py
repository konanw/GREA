"""Recover a protected value enumerator that obtains MethodInfo from a private frame spill."""

from .wasm_enumerator_loops import ENUMERATOR_DISPOSE, _address, _convert, _copy_before, _regions
from .wasm_exception_regions import flatten
from .wasm_finally_regions import FINALLY_REGION, _CONTROL, _Unsupported, _refuse
from .wasm_record_structures import tree

_FACTORY_INFO = -0x40000000
_MOVE_INFO = _FACTORY_INFO + 1


def _slot(load):
    if load[:2] == (0x28, 2) and load[2] % 4 == 0:
        return load[2] // 4
    return None


def _factory(rows, end, method_info, binding):
    call = rows[end-8:end] if end >= 8 else []
    _refuse(len(call) != 8 or call[:2] != [(0x20, method_info), (0x28, 2, 28)]
            or call[:3] != call[3:6] or call[6] != (0x28, 2, 4) or _slot(call[2]) is None
            or call[7][0] != 0x11 or call[7][2] != 0)
    abi = binding['type'](call[7][1])
    _refuse(abi != dict(params=[127, 127, 127], results=[]))
    # The existing enumerator pass consumes this temporary call description.
    # No synthetic MethodInfo address or table slot survives into lowering.
    rows[end-8:end] = [(0x41, _FACTORY_INFO), (0x28, 2, 0), (0x41, 0), call[7]]
    return _slot(call[2]), abi


def _protected_body(rows, frame_local, spill, start, binding, private, moves, reads):
    reload = [(0x20, frame_local), (0x28, 2, spill), (0x28, 2, 28)]
    out = []
    i = 0
    while i < len(rows):
        row = rows[i]
        if row[0] in _CONTROL:
            out.append((row[0], *(_protected_body(arm, frame_local, spill, start, binding, private, moves, reads)
                                   for arm in row[1:3])))
        elif rows[i:i+3] == reload and i+5 < len(rows) and (context := _slot(rows[i+3])) is not None:
            if rows[i+4] == (0x1A,) and rows[i+5] == reload[0] and i+6 < len(rows) and _slot(rows[i+6]) is not None:
                load = rows[i+6]
                reads.add((context, (load[0], load[1], load[2]-start)))
                i += 5
                continue
            width = _address(rows, i+5, frame_local, start)
            at = i+5+width
            operands = rows[at:at+3]
            save = rows[i+4]
            _refuse(not width or len(operands) != 3 or save[0] != 0x21 or operands[0] != (0x20, save[1])
                    or operands[1][0] != 0x41 or operands[2][0] != 0x11 or operands[2][2] != 0
                    or not private(save, operands[0]))
            abi = binding['type'](operands[2][1])
            _refuse(abi != dict(params=[127, 127], results=[127]))
            moves.add((context, operands[1][1], operands[2][1]))
            out.extend(rows[i+5:at] + [(0x41, _MOVE_INFO), (0x28, 2, 0), *operands[1:]])
            i = at+3
            continue
        else:
            out.append(row)
        i += 1
    return out


def _cleanup(rows, frame_local, start, spill):
    receiver = _address(rows, 0, frame_local, start)
    address = _address(rows, receiver+1, frame_local, spill)
    suffix = rows[receiver+1+address:]
    _refuse(not receiver or rows[receiver] != (0x1A,) or not address or len(suffix) != 4
            or suffix[:2] != [(0x28, 2, 0), (0x28, 2, 28)] or _slot(suffix[2]) is None
            or suffix[3] != (0x1A,))
    return _slot(suffix[2])


def rewrite(code, frame, method_info, binding, regions, first, resolve, local_webs):
    """Keep the original control tree and rewrite only a proved spill and complete enumerator lifetime."""
    if len(regions) != 1 or len(code) < 8:
        return code, None
    local, size = frame['local'], frame['size']
    pointer = (0x20, local)
    store = code[2]
    if (code[:2] != [pointer, (0x20, method_info)] or store[:2] != (0x36, 2)
            or store[2] % 4 or not 0 <= store[2] <= size-4):
        return code, None
    spill = store[2]
    captures = set(regions[0]['captures'])
    if (len(captures) != 2 or spill not in captures
            or regions[0].get('handler') == 'fault'
            or any(row in ((0x21, method_info), (0x22, method_info), (0x41, _FACTORY_INFO), (0x41, _MOVE_INFO))
                   for row in code)):
        return code, None
    start, = captures - {spill}
    try:
        nodes = tree([tuple(list(row)) for row in code[3:]])
        hits = _regions(nodes, [])
        _refuse(len(hits) != 1)
        rows, marker = hits[0]
        _refuse(rows[marker] != (FINALLY_REGION, 0) or [r[0] for r in rows[marker+1:marker+3]] != [0x02, 0x02])
        end, source, width, _, copies = _copy_before(rows, marker, local, start)
        watched = [range(offset, offset+width) for offset in (start, source)]
        _refuse(any(lane.start < 0 or lane.stop > size or lane.start % 4 for lane in watched)
                or any(not set(lane).isdisjoint(range(spill, spill+4)) for lane in watched))
        for n, (src, dst, count) in enumerate(copies):
            load, write = rows[end+n*4+2:end+n*4+4]
            _refuse(any(not 0 <= align <= count.bit_length()-1 or at % (1 << align)
                        for at, align in ((src, load[1]), (dst, write[1]))))

        uses, definitions, webs = local_webs(nodes)

        def private(write, read):
            web = definitions.get(id(write))
            return (web is not None and uses.get(id(read)) == web and
                    set(webs[web]['writes']) == {id(write)} and set(webs[web]['reads']) == {id(read)})

        moves, reads = set(), set()
        protected = _protected_body(rows[marker+1][1], local, spill, start, binding, private, moves, reads)
        cleanup_slot = _cleanup(rows[marker+2][1], local, start, spill)
        _refuse(not moves or len({site[0] for site in moves}) != 1 or len(reads) != 1)
        rows[marker+1:marker+3] = [(0x02, protected, []), (0x02, [], [])]
        get_slot, get_abi = _factory(rows, end, method_info, binding)
        converted, records = _convert(nodes, local, binding, [dict(regions[0], captures=[start])], set(), first, lambda *_: False)
        _refuse(len(records) != 1)
        record = records[0]
        current_slot, read = next(iter(reads))
        _refuse(record['getInfo'] != _FACTORY_INFO or record['moveInfo'] != _MOVE_INFO or record['reads'] != [read]
                or (record['resultOffset'], record['frameOffset'], record['size']) != (source, start, width))
        native_moves = {('indirect', slot, signature) for _, slot, signature in moves}
        _refuse(native_moves != set(record['moveCalls']))
        # The spill can be erased only after the complete recovered body has
        # no other access to the private frame, including via a pointer alias.
        _refuse(any(row[0] in (0x20, 0x21, 0x22) and row[1] == local for row in flatten(converted)))
    except (_Unsupported, ValueError, IndexError, KeyError, StopIteration):
        return code, None

    move_slot, = {site[0] for site in moves}
    proof = dict(frameBytes=size, methodInfoOffset=spill, methodInfoParameter=method_info,
                 resultOffset=source, enumeratorOffset=start, bytes=width,
                 capturedOffsets=sorted(captures), contextSlots=dict(getEnumerator=get_slot,moveNext=move_slot,
                                                                      current=current_slot,dispose=cleanup_slot),
                 copies=[dict(sourceOffset=src, destinationOffset=dst, bytes=count) for src, dst, count in copies])
    plan = resolve(record, get_slot, get_abi, move_slot, current_slot, cleanup_slot, proof)
    region, marker = _regions(converted, [])[0]
    region[marker+2][1].append((ENUMERATOR_DISPOSE, first))
    record['contextPlan'] = plan
    return flatten(converted)+[(0x0B,)], record
