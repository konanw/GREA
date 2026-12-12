"""Prove inner cleanup scopes that only forward the exception to their enclosing region."""

from .wasm_finally_regions import (
    _CONTROL, _Unsupported, _destructor_call, _index, _lists, _refuse, finally_object,
)


def rethrow_proof(function, rethrow, binding):
    verify = binding.get('fault_call')
    if not verify:
        return None
    if 'functionIndex' in rethrow:
        call = [(0x10, rethrow['functionIndex'])]
    elif 'tableSlot' in rethrow:
        call = function['code'][-7:-5]
        if len(call) != 2 or call[0] != (0x41, rethrow['tableSlot']) or call[1][0] != 0x11:
            return None
    else:
        return None
    proof = verify(function.get('foreign'), call, rethrow=True)
    return proof[1] if proof else None


def discarded_operands(code, frame, frame_size, binding):
    """Only a private address or an initialized constant word may be read and discarded."""
    read = binding.get('readable_word')
    discarded = []
    at = 0
    while at < len(code):
        row = code[at]
        tail = code[at + 1:at + 4]
        if row == (0x20, frame):
            _refuse(len(tail) != 3 or tail[0][0] != 0x41 or not 0 <= tail[0][1] < frame_size
                    or tail[1:] != [(0x6A,), (0x1A,)])
            at += 4
        else:
            _refuse(row[0] != 0x41 or tail[:2] != [(0x28, 2, 0), (0x1A,)] or not read or not read(row[1]))
            discarded.append(row[1])
            at += 3
    return discarded


def transparent_children(nodes, regions, frame, frame_size, binding, local_base):
    """Remove a no-effect child only when its exact destructor call already has an outer pad."""
    parents = {id(call): parent for parent in regions for _, call in parent['calls']}
    elided, resets, fences, releases = {}, {}, set(), {}
    obligations = []

    def bytes_in(words):
        return {byte for word in words for byte in range(word, word + 4)}

    for region in regions:
        call_id = id(region['row'])
        parent = parents.get(call_id)
        if parent is None or parent is region:
            continue
        kind, index = region['destructor']
        function = binding['function'](index) if kind == 'fn' else binding['slot_body'](index)
        if not function:
            continue
        offset = region['frameObject']
        setup = [(0x20, frame), (0x41, 0), (0x36, 2, offset)]
        candidates = []
        for holder in _lists(nodes):
            if not any(holder[i:i+3] == setup for i in range(len(holder) - 2)):
                continue
            try:
                built = finally_object(holder, len(holder), binding, frame, offset, function, local_base)
                cleanup, rethrow, slots, begin, kept, captures, handler, copied = built
                _refuse(handler or any(not 0 <= word <= frame_size - 4 for word in slots | copied))
                proof = rethrow_proof(function, rethrow, binding)
                _refuse(not proof)
                discarded = discarded_operands(cleanup, frame, frame_size, binding)
                candidates.append((holder, slots, begin, kept, captures, copied, proof, discarded))
            except _Unsupported:
                continue
        if len(candidates) != 1:
            continue
        holder, slots, begin, kept, captures, copied, proof, discarded = candidates[0]
        rows, at = _index(nodes)[call_id]
        start, address, end = _destructor_call(rows, at, frame)
        _refuse(address != offset or rows is holder and start < begin)
        # These analysis markers participate in reaching definitions and are
        # removed before emitting any managed source.
        reset = tuple([0x11F, len(elided), 'construct'])
        release = tuple([0x11F, len(elided), 'destruct'])
        rows[start:end] = [release]
        holder[:begin] = kept + [reset]
        fences.update((id(reset), id(release)))
        releases[call_id] = release
        resets[id(reset)] = bytes_in(slots | copied)
        obligations.append((id(reset), bytes_in(slots), [call_id, *(id(call) for _, call in region['calls'])]))
        region['transparent'] = dict(frameObject=offset, captures=captures, destructorSha256=function['sha256'],
                                     rethrow=proof, discardedReads=discarded)
        elided[call_id] = parent
    _refuse(not elided)
    checked = {}
    for constructor, cells, reads in obligations:
        for site in reads:
            observed = id(releases[site]) if site in releases else site
            checked.setdefault(observed, []).append((constructor, cells))
    return elided, resets, checked, fences, releases


def remove_fences(rows, fences):
    return [(r[0], remove_fences(r[1], fences), remove_fences(r[2], fences)) if r[0] in _CONTROL else r
            for r in rows if id(r) not in fences]
