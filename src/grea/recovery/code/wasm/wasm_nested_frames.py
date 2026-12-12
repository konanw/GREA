"""Prove nested stack reservations and project their simultaneous live storage."""

from .wasm_frame_lifetimes import _frame_accesses, _native_call_site, _reaching_frame_bytes
from .wasm_finally_regions import _Unsupported
from .wasm_record_structures import tree
from .wasm_state_frames import _restorations, has_final_restoration


def _allocation(code, at, stack):
    head = code[at:at + 6]
    if len(head) < 5 or head[0] != (0x23, stack) or head[1][0] != 0x41:
        return None
    size = {0x6a: -head[1][1], 0x6b: head[1][1]}.get(head[2][0], 0)
    local = head[3][1] if head[3][0] in (0x21, 0x22) else None
    if local is None or not 0 < size <= 4096 or size % 16:
        return None
    if head[3][0] == 0x22 and head[4] == (0x24, stack):
        return size, local, 5
    if head[3][0] == 0x21 and head[4:] == [(0x20, local), (0x24, stack)]:
        return size, local, 6
    return None


def normalize_nested_frames(code, fresh_local, stack_globals, local_webs, check_accesses):
    """Keep original stack-relative positions and prove bounds at each access."""
    if not code or code[0][0] != 0x23 or code[0][1] not in stack_globals or len(code) > 4096:
        return code, []
    stack = code[0][1]
    outer = _allocation(code, 0, stack)
    if not outer or any(row[0] >= 0x100 for row in code):
        return code, []
    size, local, start = outer
    frame = dict(size=size, local=local, globalIndex=stack)
    # Reserve one exit for the outermost frame. Every nested reservation
    # must restore at the same level and in the same arm as its allocation.
    end = next((at for at in range(len(code) - 4, start - 1, -1)
                if code[at:at + 4] in _restorations(local, size, stack)), None)
    if end is None:
        return code, []
    rows = [tuple(list(row)) for row in code]
    active = [(0, local, size, 0)]
    reservations = {0: dict(instruction=0, local=local, size=size, liveBytes=size, release=end)}
    removed = set(range(start)) | set(range(end, end+4))
    limits = {}
    depth, high_water, live = 0, size, size
    at = start
    while at < end:
        row = rows[at]
        op = row[0]
        allocation = _allocation(rows, at, stack) if op == 0x23 else None
        if allocation:
            inner_size, inner_local, width = allocation
            active.append((at, inner_local, inner_size, depth))
            live += inner_size
            high_water = max(high_water, live)
            reservations[at] = dict(instruction=at, local=inner_local, size=inner_size, liveBytes=live)
            removed.update(range(at, at+width))
            at += width
            continue
        origin, local, inner_size, level = active[-1]
        if len(active) > 1 and rows[at:at+4] in _restorations(local, inner_size, stack):
            if depth != level:
                return code, []
            active.pop()
            reservations[origin]['release'] = at
            live -= inner_size
            removed.update(range(at, at+4))
            at += 4
            continue
        if op in (0x23, 0x24, 0x0f):
            return code, []
        if op in (0x0c, 0x0d, 0x0e):
            targets = (*row[1], row[2]) if op == 0x0e else (row[1],)
            if max(targets) >= depth - level:
                return code, []
        if op in (0x02, 0x03, 0x04):
            depth += 1
        elif op in (0x05, 0x0b):
            if depth <= level:
                return code, []
            depth -= op == 0x0b
        limits[at] = live
        at += 1
    if len(reservations) == 1 or high_water > 4096 or depth or len(active) != 1:
        return code, []

    reads, writes, webs = local_webs(tree(rows, wide_switch=True))
    definitions = {}
    for origin, reservation in reservations.items():
        site = id(rows[origin+3])
        if site not in writes:
            return code, []
        web = webs[writes[site]]
        definitions[reservation['local'], web['writes'][site]] = reservation

    body, bounds = [], {}
    for at, row in enumerate(rows[start:], start):
        reaching = webs[reads[id(row)]]['reads'][id(row)] if id(row) in reads else ()
        frames = [definitions.get((row[1], definition)) for definition in reaching]
        source = next((reservation for reservation in frames if reservation is not None), None)
        if source is not None and (any(reservation is not source for reservation in frames)
                                   or not source['instruction'] <= at < source['release']+4):
            return code, []
        if at in removed:
            continue
        if source is not None:
            offset = high_water-source['liveBytes']
            body.append((0x20, fresh_local))
            if offset:
                # The access proof indexes instructions by occurrence.
                body.extend(((0x41, offset), tuple([0x6a])))
        else:
            body.append(row)
        if at in limits:
            bounds[len(body)-1] = high_water-limits[at]

    projected = dict(frame, size=high_water, local=fresh_local)
    head = [(0x23, stack), (0x41, high_water), (0x6b,), (0x22, fresh_local), (0x24, stack)]
    restore = _restorations(fresh_local, high_water, stack)[0]
    # Reinsert the sole exit restore immediately before the original suffix.
    suffix_size = len(code) - end - 4
    normalized = head + body[:-suffix_size] + restore + body[-suffix_size:]
    if not has_final_restoration(normalized, projected, scalar_result=True, pure_suffix=True):
        return code, []
    try:
        check_accesses(body, projected, bounds)
    except (_Unsupported, ValueError, IndexError, KeyError, RecursionError):
        return code, []
    return normalized, [dict(kind='balanced-nested-scratch-frames', frameBytes=high_water,
                             reservations=list(reservations.values()))]


def prove_nested_accesses(code, frame, bounds, transfers, signature, types, contract, local_webs):
    # Bounds must be established for calls as well as raw instructions. A
    # frame address passed to an unresolved ABI, stored, or returned escapes.
    if signature is None:
        raise _Unsupported()
    nodes = tree(code, wide_switch=True)
    accesses, _ = _frame_accesses(code, nodes, frame, transfers, signature, types, contract,
                                  address_limits=bounds)
    helper_sites = {_native_call_site(code, at, transfer[0]) for at, transfer in transfers.items()}
    clobbered = {}
    for site, access in accesses.items():
        if any(start < bounds[site] for start, _ in (*access.reads, *access.writes)):
            raise _Unsupported()
        if site in helper_sites or code[site][0] not in (0x10, 0x11) or not access.writes or not access.reads:
            continue
        # With a full-extent call contract the first write of a buffered
        # result is its output. Other read/write operands may be modified
        # by native code, even when the managed call takes a value copy.
        inputs = access.writes[1:] if access.result is not None else access.writes
        if inputs:
            clobbered[site] = {byte for start, width in inputs for byte in range(start, start+width)}
            if access.result is not None:
                start, width = access.writes[0]
                if clobbered[site].intersection(range(start, start+width)):
                    raise _Unsupported()
    if clobbered:
        watched = set().union(*clobbered.values())
        reaching = _reaching_frame_bytes(code, nodes, accesses, watched, local_webs, per_byte=True)
        if any(byte in clobbered.get(writer, ()) for (_, byte), writers in reaching.items() for writer in writers):
            raise _Unsupported()
