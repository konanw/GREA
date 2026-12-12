"""Recognize an instance field copied intact into the IL2CPP hidden return buffer."""

from .wasm_record_structures import instructions
from .wasm_state_methods import expression


def _copy_lanes(rows, local_types):
    """Decode direct lanes and the exact unsigned pack/unpack of two i32 lanes."""
    copies = []
    start = 0
    while start < len(rows):
        group = rows[start:start + 4]
        if len(group) == 4 and group[:2] == [(0x20, 0), (0x20, 1)]:
            load, store = group[2:]
            width = {(0x28, 0x36): 4, (0x29, 0x37): 8}.get((load[0], store[0]))
            if width and load[1] == store[1] == width.bit_length() - 1:
                copies.append((load[2], store[2], width))
                start += 4
                continue
        group = rows[start:start + 20]
        if local_types != (0x7e,) or len(group) != 20:
            return []
        low, high, dst_low, dst_high = (group[i] for i in (1, 4, 13, 19))
        if (low[:2] != (0x28, 2) or high[:2] != (0x28, 2)
                or dst_low[:2] != (0x36, 2) or dst_high[:2] != (0x36, 2)
                or group != [(0x20, 1), low, (0xad,), (0x20, 1), high, (0xad,),
                             (0x42, 32), (0x86,), (0x84,), (0x21, 3),
                             (0x20, 0), (0x20, 3), (0xa7,), dst_low,
                             (0x20, 0), (0x20, 3), (0x42, 32), (0x88,), (0xa7,), dst_high]):
            return []
        copies.extend(((low[2], dst_low[2], 4), (high[2], dst_high[2], 4)))
        start += 20
    return copies


def lift(body, abi, fields, result, owner, payload_size):
    """The entire body must map each output byte to the same offset in one field."""
    type_index = result.get('typeDefinitionIndex')
    if (abi != dict(params=[0x7f] * 3, results=[]) or result['storage'] != 'struct'
            or type_index is None or result.get('byRef')):
        raise ValueError('Value field return requires an exact hidden-result ABI')
    rows, local_types = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    if rows[-1:] != [(0x0b,)] or local_types not in ((), (0x7e,)):
        raise ValueError('Value field return has unproved local storage')
    copies = _copy_lanes(rows[:-1], local_types)
    if not copies:
        raise ValueError('Value field return is not a whole field copy')
    base = copies[0][0] - copies[0][1]
    copy_field = fields.get(base, {})
    if (base < 8 or copy_field.get('declaringTypeIndex') != owner
            or copy_field.get('metadataFieldIndex') is None
            or (copy_field.get('storage'), copy_field.get('identity'), copy_field.get('typeDefinitionIndex'))
            != ('struct', result['identity'], type_index)
            or copy_field.get('type') != result['type']
            or any(copy_field.get(flag) for flag in ('byRef', 'sourceExplicitLayout', 'targetApiAdapter',
                                                    'getter', 'eventBackingField'))):
        raise ValueError('Value field return does not copy an exact declared field')
    size = payload_size(type_index)
    end = 0
    for src, dst, width in sorted(copies, key=lambda lane: lane[1]):
        if dst != end or src != base + dst or src % width or dst % width:
            raise ValueError('Value field return overlaps or leaves a hole')
        end += width
    if end != size:
        raise ValueError('Value field return lacks a complete registered payload')
    return dict(kind='struct-getter', source='return ' + expression(copy_field) + ';', fields=[base],
                valueFieldReturn=dict(metadataFieldIndex=copy_field['metadataFieldIndex'],
                                      valueTypeIndex=type_index, offset=base, bytes=size))
