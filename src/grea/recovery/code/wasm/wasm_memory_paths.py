"""Trace conditional first-read paths through pinned WASM call edges."""

from collections import defaultdict, deque
from typing import NamedTuple

from .wasm_control_paths import entry_slice
from .wasm_memory_writes import WORD


class CallSite(NamedTuple):
    instruction: int
    callee: tuple | None
    kind: str
    source_index: int
    slot: int | None = None
    slot_range: tuple | None = None
    slot_origin: str | None = None


def source_calls(code, owner, modules, imports, types, active_slots, linked_imports, ordinals=None):
    """Bind local calls and ABI-compatible candidates in the initial table.

    active_slots belongs to the caller's table zero. A table candidate is
    conditional on that slot keeping its initial identity until dispatch.
    """
    for at, row in enumerate(code):
        if row[0] == 0x10:
            index = row[1]
            key = (owner, index)
            if index in modules[owner]:
                yield CallSite(at, key, 'direct', index)
            elif index in imports.get(owner, {}):
                target = linked_imports.get(key)
                signature = imports[owner][index]['signature']
                if target and modules.get(target[0], {}).get(target[1], {}).get('typeSignature') == signature:
                    yield CallSite(at, target, 'linked-import', index)
                else:
                    yield CallSite(at, None, 'host-import', index)
            else:
                yield CallSite(at, None, 'unknown-direct', index)
        elif row[0] == 0x11:
            type_index, table_index = row[1:]
            previous = code[at-1] if at else ()
            slot = previous[1] & (WORD-1) if previous and previous[0] == 0x41 else None
            bounds = (slot, slot) if slot is not None else None
            ordinal = ordinals.get(at) if ordinals else None
            if ordinal is not None and slot is None and ordinal.high < WORD:
                bounds = (ordinal.low, ordinal.high)
                if ordinal.low == ordinal.high:
                    slot = ordinal.low
            origin = ordinal.origin if ordinal is not None else None
            target = active_slots.get(owner, {}).get(slot) if table_index == 0 else None
            wanted = types[owner].get(type_index)
            if target and wanted and modules.get(target[0], {}).get(target[1], {}).get('typeSignature') == wanted:
                yield CallSite(at, target, 'initial-table', type_index, slot, bounds, origin)
            else:
                yield CallSite(at, None, 'indirect', type_index, slot, bounds, origin)


def backward_paths(incoming, readers):
    """Return one shortest source-bound path from each ancestor to a reader."""
    path = dict.fromkeys(readers)
    work = deque(path)
    while work:
        reached = work.popleft()
        for caller, call in incoming.get(reached, ()):
            if caller not in path:
                path[caller] = call
                work.append(caller)
    return path


def _read_indices(code, spans, offsets):
    anchored = set(offsets)
    reads = {i for i, (offset, _) in enumerate(spans) if offset in anchored and 0x28 <= code[i][0] <= 0x35}
    if len(reads) != len(anchored):
        raise ValueError('A pinned WASM read site no longer names a scalar load')
    return reads


def read_prefix(code, spans, calls, offsets, toward=()):
    """Slice toward actual reads and toward calls that may reach one.

    Actual reads stop the slice. A call that can reach a reader can also
    return along a path that skipped it, so calls are never hard stops.
    """
    reads = _read_indices(code, spans, offsets)
    reader_calls = {call.instruction for call in calls if call.callee in toward}
    return entry_slice(code, reads | reader_calls, stop=reads), reads, reader_calls


def prefix_effects(entries, offsets, toward, decode, effects, *, returning_entries=(), max_contexts=24000):
    """Collect effects on the selected paths and in their returning direct calls.

    decode returns (code, byte spans, bound calls) for a local function. effects
    returns the write footprints for that same body. Each byte site is counted
    once across callers. Unbound calls and an exhausted budget remain open.
    """
    pending = deque(dict.fromkeys([*((entry, True) for entry in entries),
                                  *((entry, False) for entry in returning_entries)]))
    visited = set(pending)
    writes, boundaries, dispatches = {}, {}, {}
    functions = defaultdict(set)
    errors = {}
    inspected = 0
    while pending and inspected < max_contexts:
        key, look_for_read = pending.popleft()
        inspected += 1
        try:
            code, spans, calls = decode(key)
            if look_for_read:
                positions, _, reader_calls = read_prefix(code, spans, calls, offsets.get(key, ()), toward)
            else:
                reads = _read_indices(code, spans, offsets.get(key, ()))
                positions = entry_slice(code, {len(code)}, stop=reads)
                reader_calls = set()
            footprints = list(effects(key))
        except (ValueError, IndexError) as error:
            errors[key] = str(error)
            continue
        functions[key].update(positions)
        positions_by_offset = {spans[i][0] for i in positions if i < len(spans)}
        for offset, operation, footprint in footprints:
            if offset in positions_by_offset:
                writes[key, offset, operation] = footprint

        for call in calls:
            if call.instruction not in positions:
                continue
            site = key, spans[call.instruction][0]
            if call.callee is None:
                boundaries[site] = call
                continue
            if call.kind == 'initial-table':
                dispatches[site] = call
            contexts = [(call.callee, call.instruction in reader_calls)]
            if look_for_read and call.instruction in reader_calls:
                # The same callee can return without a read. Conservatively
                # include its returning effects if the caller has later stops.
                if call.instruction+1 in positions:
                    contexts.append((call.callee, False))
            for state in contexts:
                if state not in visited:
                    pending.append(state)
                    visited.add(state)
    return dict(writes=writes, boundaries=boundaries, initialTableDispatches=dispatches,
                functions=functions, errors=errors, pending=len(pending))
