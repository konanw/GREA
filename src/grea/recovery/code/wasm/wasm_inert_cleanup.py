"""Remove proven no-effect cleanup across branches with private frame storage."""

from .wasm_cleanup_storage import prove_lifetimes
from .wasm_exception_regions import flatten
from .wasm_finally_regions import (
    _Unsupported, _destructor_call, _lists, _refuse, finally_object,
)
from .wasm_transparent_cleanup import discarded_operands, remove_fences


_SIGNATURE = dict(params=[0x7f], results=[0x7f])


def _same_slot(slot, type_index, destructor, binding):
    body = binding.get('unique_slot_body')
    if type_index is None or not body or not body(slot, type_index):
        return False
    if destructor == ('slot', slot):
        return True
    identity = binding.get('slot_identity')
    if identity is None:
        return False
    resolved = identity(slot)
    expected = identity(destructor[1]) if destructor[0] == 'slot' else destructor
    return resolved is not None and resolved == expected


def _same_call(row, destructor, binding, slot):
    if row[0] == 0x10:
        return destructor == ('fn', row[1]) and binding['signature'](row[1]) == _SIGNATURE
    return (row[0] == 0x11 and row[2] == 0 and slot is not None
            and binding['type'](row[1]) == _SIGNATURE and _same_slot(slot, row[1], destructor, binding))


def _construction(rows, frame, offset, function, binding, frame_size, local_base):
    """Find a contiguous setup that writes only its own in-bounds frame words."""
    fp = (0x20, frame)
    setup = [fp, (0x41, 0), (0x36, 2, offset)]
    if not any(rows[i:i + 3] == setup for i in range(len(rows) - 2)):
        return None
    try:
        cleanup, _, slots, end, kept, captures, handler, copies = finally_object(
            rows, len(rows), binding, frame, offset, function, local_base)
        start = len(kept)
        _refuse(any(kept_row is not row for kept_row, row in zip(kept, rows))
                or any(not 0 <= word <= frame_size - 4 for word in slots | copies)
                or 'handler' in handler)
        originals = rows[start:end]
        cover = set()
        at = 0
        while at < len(originals):
            _refuse(originals[at] != fp)
            operand = originals[at + 1]
            if operand == fp:
                read = originals[at + 2]
                if read[0] == 0x41 and originals[at + 3] == (0x6A,):
                    at += 4
                else:
                    _refuse(read[:2] != (0x28, 2) or not 0 <= read[2] <= frame_size - 4)
                    at += 3
            else:
                _refuse(operand[0] != 0x41)
                at += 2
            store = originals[at]
            _refuse(store[:2] != (0x36, 2) or store[2] not in slots | copies)
            cover.add(store[2])
            at += 1
        _refuse(cover != slots | copies)
        discarded = discarded_operands(cleanup, frame, frame_size, binding)
        return start, end, slots, copies, captures, handler['cleanupCopyRethrow'], discarded
    except (_Unsupported, IndexError):
        return None


def erase(normal, protected, frame, frame_size, binding, local_base, local_webs):
    """All pads forward the exception through one inert destructor.

    On the normal projection a destructor reads an initialized null exception
    word. On the managed pad it instead receives and rethrows the caught object.
    No normal branch or its continuation needs to move to a new scope.
    """
    pads = [path for paths, _ in protected for path in paths if path['kind'] == 'pad']
    _refuse(len(pads) != len(protected))
    offset, destructor = pads[0]['frameObject'], pads[0]['destructor']
    kind, index = destructor
    function = binding['function'](index) if kind == 'fn' else binding['slot_body'](index)
    _refuse(not function or function['typeSignature'] != _SIGNATURE)
    destructor_type = binding['type_index'](_SIGNATURE)
    for paths, _ in protected:
        _refuse(sum(path['kind'] == 'pad' for path in paths) != 1)
        for path in paths:
            _refuse(any(binding['slot_role'](slot) != 'end-catch' for slot in path['endCatchSlots']))
            for chain in path['chains']:
                _refuse(len(chain) != 1)
                stage, address, slot = chain[0]
                _refuse(address != offset or stage == 'cleanup'
                        and not _same_slot(slot, destructor_type, destructor, binding))
            if path['outcome'] == 'destructor':
                terminal = path['terminalRow']
                slot = path['terminalDestructor'][1] if path['terminalDestructor'][0] == 'slot' else None
                _refuse(not _same_call(terminal, destructor, binding, slot))
            else:
                _refuse(path['outcome'] not in ('resume', 'terminate'))

    binding = dict(binding, verifyCleanupCopyRethrow=True)
    edits, resets, sites, fences, constructors = {}, {}, {}, set(), []

    def mark(rows, start, end, kind):
        marker = tuple([0x11F, len(fences), kind])
        fences.add(id(marker))
        edits.setdefault(id(rows), (rows, []))[1].append((start, end, marker))
        return id(marker)

    def bytes_in(words):
        return frozenset(b for word in words for b in range(word, word + 4))

    for rows in _lists(normal):
        build = _construction(rows, frame, offset, function, binding, frame_size, local_base)
        if build:
            start, end, words, copies, captures, rethrow, discarded = build
            reset = mark(rows, start, end, 'construct')
            resets[reset] = bytes_in(words | copies)
            constructors.append((reset, bytes_in(words), captures, rethrow, discarded))
        for at, row in enumerate(rows):
            slot = rows[at - 1][1] if at and rows[at - 1][0] == 0x41 else None
            if not _same_call(row, destructor, binding, slot):
                continue
            start, addressed, end = _destructor_call(rows, at, frame)
            _refuse(addressed != offset or any(r[0] == 0x24 for r in rows[start:at]))
            sites[id(row)] = mark(rows, start, end, 'destruct')
    _refuse(not constructors or not sites)
    for rows, changes in edits.values():
        previous = len(rows)
        for start, end, marker in sorted(changes, reverse=True):
            _refuse(end > previous)
            rows[start:end] = [marker]
            previous = start
    allowed = frozenset(item[0] for item in constructors)
    cells = constructors[0][1]
    _refuse(any(item[1] != cells for item in constructors))
    checks = {site: [(allowed, cells)] for site in [*sites.values(), *(id(call) for _, call in protected)]}
    prove_lifetimes(normal, checks, resets, binding, frame, local_webs, local_base)
    output = flatten(remove_fences(normal, fences))
    imports = binding['roles'].keys() | binding['invokes'].keys()
    _refuse(any(row[0] == 0x10 and row[1] in imports
                or row == (0x41, binding['threw']) for row in output))
    identity = dict(functionIndex=index) if kind == 'fn' else dict(tableSlot=index)
    if function.get('foreign'):
        identity['segmentSha256'] = function['foreign']
    return output, dict(kind='inert-cleanup', frameObject=offset, destructor=dict(identity, sha256=function['sha256']),
                        rethrow=constructors[0][3], captures=[item[2] for item in constructors],
                        discardedReads=sorted({address for item in constructors for address in item[4]}),
                        normalCopies=len(sites), protectedCalls=len(protected))
