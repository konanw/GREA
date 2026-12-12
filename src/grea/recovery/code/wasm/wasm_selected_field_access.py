"""Resolve a finite set of WASM field offsets at its proven memory consumer."""

from grea.recovery.code.wasm.wasm_state_ir_values import Value


_EXTENDED_LOADS = {0x30: 0x2c, 0x31: 0x2d, 0x32: 0x2e, 0x33: 0x2f, 0x34: 0x28, 0x35: 0x28}
_LOADS = (0x28, 0x2a, 0x2b, 0x2c, 0x2d, 0x2e, 0x2f, *_EXTENDED_LOADS)
_STORES = (0x36, 0x38, 0x39, 0x3a, 0x3b)


def selected_field_address(lower, left, right, tail):
    receiver, offsets = (left, right) if left.storage == 'reference' else (right, left)
    if (receiver.storage != 'reference' or not receiver.type or receiver.interior is not None
            or receiver.element is not None or receiver.allocation is not None or lower.is_sequence(receiver)
            or offsets.storage != 'i32' or not offsets.selected_offsets):
        return None
    direct_load = tail and tail[0][0] in _LOADS
    direct_store = (len(tail) == 2 and tail[0][0] in (0x20, 0x41, 0x43, 0x44)
                    and tail[1][0] in _STORES)
    if direct_load or direct_store:
        # A native address never leaves this sequence. Keep the selected i32
        # offset and the managed base separately until the original access.
        return Value(offsets.text, 'selected-field-address', 'pointer',
                     selected_offsets=offsets.selected_offsets, selected_receiver=receiver)


def read_selected_field(lower, address, opcode, alignment, displacement, out):
    offsets = _locations(address, displacement)
    arms = []
    for offset in offsets:
        member, _, expression = lower.field(address.selected_receiver, offset, _EXTENDED_LOADS.get(opcode, opcode),
                                            alignment, value_load=True)
        if opcode in _EXTENDED_LOADS:
            if opcode in (0x34, 0x35) and member['storage'] not in ('int', 'uint'):
                raise ValueError('Selected extended load requires an exact i32 field')
            if member['storage'] not in lower.integral_storage:
                raise ValueError('Selected extended load requires a scalar integral field')
            cast = {0x34: '(long)(int)', 0x35: '(uint)'}.get(opcode, '(long)')
            expression = 'unchecked((ulong)'+cast+'('+expression+'))'
            member = dict(identity='i64', storage='i64', type='ulong')
        arms.append((member, expression))

    first, result = arms[-1]
    keys = ('identity', 'storage', 'type', 'typeDefinitionIndex', 'genericDefinitionIndex',
            'genericArguments', 'delegateContract')
    if (not first.get('type') or first['storage'] not in
            lower.integral_storage + ('bool', 'i64', 'float', 'double', 'reference')
            or any(member.get(k) != first.get(k) for member, _ in arms for k in keys)):
        raise ValueError('Selected field load has incompatible field types')
    for selected, (_, expression) in reversed(list(zip(address.selected_offsets[:-1], arms[:-1]))):
        result = '('+address.text+' == '+str(selected)+' ? '+expression+' : '+result+')'
    temp = 'greaSelectedField'+str(lower.ordinal)
    out.append('var '+temp+' = '+result+';')
    lower.evidence.append(dict(instruction=lower.ordinal, kind='selected-offset-read', offsets=offsets, opcode=opcode))
    return Value(temp, first['identity'], first['storage'], type=first['type'],
                 source_type_index=first.get('typeDefinitionIndex'), generic_definition=first.get('genericDefinitionIndex'),
                 generic_arguments=first.get('genericArguments'), delegate=first.get('delegateContract'),
                 reference_key=lower.ordinal if first['storage'] == 'reference' else None)


def write_selected_field(lower, address, opcode, alignment, displacement, value, out):
    offsets = _locations(address, displacement)
    statements = []
    for offset in offsets:
        member, _, target = lower.field(address.selected_receiver, offset, opcode, alignment, store=True, value_store=True)
        if member['storage'] == 'bool' and value.storage != 'bool' and value.constant not in (0, 1):
            raise ValueError('Selected Boolean field store requires canonical source bits')
        statements.append(lower.store_statement(member, target, lower.cast(value, member)))
    for selected, statement in zip(address.selected_offsets[:-1], statements[:-1]):
        out.extend(('if ('+address.text+' == '+str(selected)+') {', statement, '} else {'))
    out.append(statements[-1])
    out.extend('}' for _ in statements[:-1])
    lower.evidence.append(dict(instruction=lower.ordinal, kind='selected-offset-write', offsets=offsets, opcode=opcode))


def _locations(address, displacement):
    offsets = [offset+displacement for offset in address.selected_offsets]
    # i32.add wraps before the nonwrapping memarg addition. These bounds
    # exclude that distinction for any valid managed object field.
    if not all(0 <= offset <= at < (1 << 31) for offset, at in zip(address.selected_offsets, offsets)):
        raise ValueError('Selected field address is outside the managed offset range')
    return offsets
