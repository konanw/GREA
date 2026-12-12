"""Addressable receivers built from registered private frame components."""

from .wasm_state_ir_values import frame_aggregate_cell
from .wasm_state_methods import MEMORY
from .wasm_value_abi import array_value_fields


def scalar_receiver_cell(desc):
    return dict(identity=desc['identity'], storage='managed-i64', type=desc['type'],
                typeDefinitionIndex=desc['typeDefinitionIndex'], scalarAbiField=desc['scalarAbiField'])


def receiver_layout(type_index, registered):
    """Require a complete record whose bytes are all writable value fields."""
    size, _ = registered(type_index)
    if not 0 < size <= 128:
        return None
    fields = array_value_fields(type_index, registered)
    end, alignment = 0, 1
    for offset, field in sorted(fields.items()):
        width = 1 << MEMORY[field['storage']][1]
        if offset != end or offset % width or field['sourceFieldReadonly']:
            return None
        end += width
        alignment = max(alignment, width)
    if end == size:
        return dict(size=size, alignment=alignment, fields=fields)


def frame_receiver(lower, at, desc, target):
    # A registered scalar ABI already gives this address one managed cell.
    # Expanding it into a component record would seed a conflicting layout.
    if (not lower.frame_receiver_layout or lower.partial or desc['storage'] != 'struct'
            or desc.get('scalarFrameBytes') == 8):
        return None
    ti = desc.get('typeDefinitionIndex')
    if ti is None or ti != target.get('receiverTypeIndex'):
        return None
    layout = lower.frame_receiver_layout(ti)
    if layout is None:
        return None
    size, alignment = layout['size'], layout['alignment']
    if at < 0 or at % alignment or at + size > lower.frame['size']:
        return None
    cell = frame_aggregate_cell(desc, size)
    hint = dict(size=size, alignment=alignment, fields={0:cell}, receiverLayout=layout)
    if lower.frame_hints is not None:
        lower.frame_hints.append((at, hint))
    records = lower.frame_records
    if not records or records.addressable_records.get(at) != hint:
        return None
    members = records.window(at, size)
    if not all(lower.typed_frame_cell_written(n, records.slots[n]) for n in members):
        raise ValueError('Object IR value receiver is not a written typed local')
    lower.evidence.append(dict(instruction=lower.ordinal, kind='component-frame-receiver',
                               offset=at, bytes=size, typeDefinitionIndex=ti,
                               metadataMethodIndex=target['metadataMethodIndex'],
                               fields=[dict(offset=n, metadataFieldIndices=f['arrayMemberPath'])
                                       for n, f in sorted(layout['fields'].items())]))
    return 'greaFrameValue'+str(at)


def readonly_result_receiver(body, abi, receiver_bytes, result_bytes):
    """Recognize a closed leaf that only reads this and writes the disjoint sret."""
    from .wasm_finally_regions import _Machine, _Unsupported
    from .wasm_record_structures import instructions

    if abi != dict(params=[0x7f]*3, results=[]) or len(body) > 256:
        return None
    try:
        rows, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return None
    if rows[-1:] != [(0x0b,)]:
        return None
    machine = _Machine(dict(threw=-1), -1)
    machine.env = {0: ('sret',), 1: ('receiver',)}
    reads, writes = set(), set()
    for row in rows[:-1]:
        op = row[0]
        if op == 0x20 and row[1] in (0, 1):
            machine.step(row)
            continue
        if op in (0x20,0x21,0x22):
            if not 3 <= row[1] < 3 + len(locals_):
                return None
            count = int(op != 0x20)
        elif op in (0x28,0x29,0x2a,0x2b,0x36,0x37,0x38,0x39):
            store = op >= 0x36
            count = 2 if store else 1
            width = 8 if op in (0x29,0x2b,0x37,0x39) else 4
            align, at = row[1:]
            limit = result_bytes if store else receiver_bytes
            if (len(machine.stack) < count or machine.stack[-count] != (('sret',) if store else ('receiver',))
                    or not 0 <= align <= width.bit_length()-1 or at % (1 << align)
                    or not 0 <= at <= limit-width):
                return None
            (writes if store else reads).update(range(at, at+width))
            count -= 1  # Check the stored payload, if any, rather than the address.
        elif 0x41 <= op <= 0x44:
            count = 0
        elif op in (0xa7,0xad,0xbc,0xbd,0xbe,0xbf) or 0x8b <= op <= 0x91 or 0x99 <= op <= 0x9f:
            count = 1
        elif op in (0x84,0x86,0x88) or 0x92 <= op <= 0x98 or 0xa0 <= op <= 0xa6:
            count = 2
        else:
            return None
        if count and (len(machine.stack) < count or any(
                v in (('receiver',), ('sret',)) for v in machine.stack[-count:])):
            return None
        try:
            machine.step(row)
        except _Unsupported:
            return None
    if not machine.stack and reads and writes == set(range(result_bytes)):
        return sorted(reads)


def snapshot_receiver(lower, receiver, result_address, desc, target):
    """A detached receiver is safe only for a source-proved non-mutating call."""
    proof = target.get('frameReceiverSnapshot')
    if (not proof or lower.partial or not lower.frame_receiver_layout or receiver.identity != 'frame'
            or receiver.interior is not None or result_address is None or result_address.identity != 'frame'
            or result_address.storage != 'pointer' or result_address.interior is not None):
        return None
    start, output = receiver.constant or 0, result_address.constant or 0
    size, result_size = proof['receiverBytes'], proof['resultBytes']
    if (desc['typeDefinitionIndex'] != target['receiverTypeIndex'] or start % 4 or output % 4
            or not 0 <= start <= lower.frame['size']-size or not 0 <= output <= lower.frame['size']-result_size
            or start < output+result_size and output < start+size):
        return None
    fields = proof['fields']
    initializer = []
    accessors = []
    for at, field in sorted(fields.items()):
        value = lower.read_component(receiver, at, field)
        initializer.append('@'+field['target']+' = '+value)
        accessors.extend((field['getter']['method'], field['setter']['method']))
    lower.dependencies.update(accessors)
    lower.evidence.append(dict(instruction=lower.ordinal, kind='frame-receiver-snapshot',
                               offset=start, outputOffset=output, bytes=size, reads=proof['reads'],
                               metadataMethodIndex=target['metadataMethodIndex'], source=target['evidence'],
                               accessors=accessors))
    return '(new '+desc['type']+' { '+', '.join(initializer)+' })'
