"""Exact integer and aggregate member views of private stack storage."""

from .wasm_state_frames import has_final_restoration
from .wasm_state_methods import MEMORY


def narrow_receiver_hint(lower, at, desc):
    """An exact primitive value receiver can type its private byte or halfword slot."""
    kind = desc['storage']
    memory = MEMORY.get(kind)
    if (not lower.private_frame_views or lower.frame_hints is None
            or kind not in ('byte', 'sbyte', 'char', 'short', 'ushort')
            or desc['type'] != kind or desc.get('components')):
        return
    size = 1 << memory[1]
    if 0 <= at <= lower.frame['size'] - size and at % size == 0:
        lower.frame_hints.append((at, dict(size=size, alignment=size, fields={0:desc})))


def narrow_frame_plan(typed, raw):
    """Resolve mixed native widths into independent bytes, outside metadata-owned ranges."""
    cells = [(at, cell) for at, cell in raw if not any(
        at < start+layout['size'] and start < at+cell['size'] for start, layout in typed)]
    bytes_at = {at for at, cell in cells if cell['size'] == 1}
    split = {at for at, cell in cells if cell['size'] == 2 and {at, at+1} & bytes_at}
    byte = dict(identity='raw-narrow-byte', storage='byte', type='byte', rawNarrowByte=True)
    split_bytes = split | {start+1 for start in split}
    others = [(at, cell) for at, cell in cells if not split_bytes.intersection(range(at, at+cell['size']))]
    return typed + others + [(at, dict(size=1, alignment=1, fields={0:byte}))
                             for at in sorted(split_bytes)]


def split_narrow_frame_cell(lower, base, offset, align, *, store=False):
    if not lower.private_frame_views or base.identity != 'frame' or align != 1 or not lower.frame_records:
        return None
    at = (base.constant or 0) + offset
    if not 0 <= at <= lower.frame['size']-2 or at % 2:
        return None
    positions = (at, at+1)
    slots = lower.frame_records.slots
    if any(not slots.get(n, {}).get('rawNarrowByte') or lower.frame_slots.get(n) != slots[n]
           for n in positions):
        return None
    if store:
        lower.frame_written.update(positions)
    elif any(not lower.typed_frame_cell_written(n, slots[n]) for n in positions):
        raise ValueError('Object IR split halfword read precedes definite byte writes')
    lower.evidence.append(dict(kind='frame-split-halfword', instruction=lower.ordinal, offset=at, store=store))
    return tuple('greaSlot'+str(n) for n in positions)


def private_subword_frame(lower):
    frame = lower.frame
    return bool(frame and frame['globalIndex'] in lower.stack_globals
                and (has_final_restoration(lower.frame_source, frame, scalar_result=True)
                     or has_final_restoration(lower.frame_source, frame, pure_suffix=True)))


def subword(lower, base, offset, opcode, align, *, store=False):
    if not lower.private_frame_views or base.identity != 'frame':
        return None
    widths = {0x2c: 1, 0x2d: 1, 0x2e: 2, 0x2f: 2, 0x3a: 1, 0x3b: 2}
    width = widths.get(opcode)
    if width is None or not 0 <= align <= width - 1:
        return None
    at = (base.constant or 0) + offset
    word = at & ~3
    if (not 0 <= word <= lower.source_frame['size'] - 4 or at % (1 << align)
            or at + width > word + 4 or not lower.raw_frame_word_written(word)):
        return None
    cell = lower.frame_slots.get(word)
    if cell is not None:
        # Exact C# integer cells carry all 32 bits. A spanning managed
        # aggregate, a field alias, and its padding have separate semantics.
        kind = cell['storage']
        if (kind not in ('int', 'uint') or cell['type'] != kind
                or lower.frame_records and word in lower.frame_records.member_aliases):
            return None
        name = 'greaSlot' + str(word)
    else:
        if lower.frame_records and lower.frame_records.touches(word, 4):
            return None
        _, _, name = lower.raw_frame_word(word, False)
        kind = 'uint'
    lower.evidence.append(dict(kind='frame-integer-subword', instruction=lower.ordinal,
                               offset=at, bytes=width, wordOffset=word, store=store))
    return name, kind, (at - word) * 8, (1 << (width * 8)) - 1


def aggregate_reference_member(lower, cell, offset, members=None):
    from .wasm_value_abi import direct_value_member

    index = cell.get('typeDefinitionIndex')
    if index is None or cell.get('opaqueClosedValue') or not lower.value_layout:
        return None
    field = ((members if members is not None else lower.value_layout(index)) or {}).get(offset)
    if (field and field['storage'] == 'reference' and offset % 4 == 0
            and direct_value_member(field, index, store=True) and not field.get('byRef')
            and not field.get('accessViaSourceSetter')):
        return field


def writable_aggregate_member(lower, start, cell, members, at, opcode, align):
    if start not in lower.frame_written:
        return None
    offset = at - start
    if lower.raw_zero_words and (opcode, align) == (0x36, 2):
        reference = aggregate_reference_member(lower, cell, offset, members)
        if reference:
            return reference, 'greaSlot' + str(start) + '.@' + reference['target']
    if not lower.private_frame_views:
        return None
    field = (members or {}).get(offset)
    if (not field or field['storage'] == 'struct') and lower.value_descriptor:
        desc = lower.value_descriptor(cell['typeDefinitionIndex'])
        if desc and (desc['identity'], desc['type']) == (cell['identity'], cell['type']):
            field = desc.get('components', {}).get(offset)
    if not field or field['storage'] not in ('int', 'uint', 'float', 'long', 'ulong', 'double'):
        return None
    memory = MEMORY[field['storage']]
    if (memory[1:] != (align, opcode) or field.get('metadataFieldIndex') is None
            or not field.get('target') or any(field.get(flag) for flag in (
                'sourceFieldReadonly', 'readOnly', 'sourceExplicitLayout', 'byRef', 'getter',
                'valueSetter', 'callSetter', 'accessViaSourceSetter', 'targetApiAdapter'))):
        return None
    return field, 'greaSlot' + str(start) + '.@' + field['target']


def snapshot_effect(row, store, source, width, size):
    """Permit straight-line evaluation and stores disjoint from an earlier private read."""
    op = row[0]
    if 0x36 <= op <= 0x3e:
        if store is None:
            return False
        _, start, count = store
        return 0 <= start <= size-count and (start+count <= source or source+width <= start)
    return (op in (0x1a, 0x1b, 0x20, 0x21, 0x22) or 0x28 <= op <= 0x35
            or 0x41 <= op <= 0xc4)


def keep_whole_copy_layouts(copies, hints):
    """Leave incomplete aggregate slices as native loads and stores for member lowering.

    Complete adjacent lanes with a common displacement still propagate their
    original whole-value layout. Nothing is removed from the source program.
    """
    aggregates = [(start + at, field['payloadBytes'])
                  for start, layout in hints for at, field in layout['fields'].items()
                  if field['storage'] == 'managed-value']
    if not aggregates:
        return copies
    groups = []
    end = None
    for site, (length, src, dst, width) in sorted(copies.items()):
        if site != end:
            groups.append({})
        groups[-1].setdefault(dst - src, []).append((site, src, dst, width))
        end = site + length

    kept = dict(copies)
    for group in (group for run in groups for group in run.values()):
        for start, width in aggregates:
            extent = set(range(start, start + width))
            for address in (1, 2):
                covered = set()
                touching = []
                for item in group:
                    begin, end = item[address], item[address] + item[3]
                    lo, hi = max(start, begin), min(start + width, end)
                    if lo < hi:
                        touching.append((item[0], (lo, hi) == (begin, end)))
                        covered.update(range(lo, hi))
                if covered != extent or any(not contained for _, contained in touching):
                    for site, _ in touching:
                        kept.pop(site, None)
    return kept
