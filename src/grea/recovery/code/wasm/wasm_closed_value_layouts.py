"""Wasm32 storage for closed core-library values with sequential layout."""

from .wasm_generic_facts import arguments_key, closed, exact_closed_parent

_CORE = ('mscorlib.dll', 'System.Private.CoreLib.dll')
_PAIR = 'System.Collections.Generic.KeyValuePair`2'
_DICTIONARY = 'System.Collections.Generic.Dictionary`2'
DICTIONARY_VIEWS = {f'{_DICTIONARY}.KeyCollection': 0, f'{_DICTIONARY}.ValueCollection': 1}
_SCALAR_BYTES = {2: 1, 3: 2, 4: 1, 5: 1, 6: 2, 7: 2, 8: 4, 9: 4, 10: 8, 11: 8, 12: 4, 13: 8}


def sequential(members):
    """Lay out natural-width fields including aggregate tail padding."""
    end = 0
    offsets = []
    for size, alignment in members:
        at = (end + alignment - 1) & -alignment
        offsets.append(at)
        end = at + size
    alignment = max(align for _, align in members)
    return (end + alignment - 1) & -alignment, alignment, offsets


def pair_layout(definition, arguments, *, name, image, members, reference):
    if (name(definition) != _PAIR or image(definition) not in _CORE
            or len(arguments) != 2 or not all(map(closed, arguments))):
        return None
    fields = members(definition, arguments)
    if len(fields) != 2 or arguments_key([td for _, td in fields]) != arguments_key(arguments):
        return None
    widths = [_SCALAR_BYTES.get(td['typeKind'], 4 if reference(td) else 0) for td in arguments]
    if not all(widths):
        return None
    size, alignment, offsets = sequential([(width, width) for width in widths])
    return dict(bytes=size, alignment=alignment, members=[
        dict(fieldIndex=field, offset=at, width=width)
        for (field, _), at, width in zip(fields, offsets, widths)
    ])


def dictionary_enumerator_layout(definition, parent, arguments, *, name, image, members, reference):
    if (name(parent) != _DICTIONARY or name(definition) != _DICTIONARY + '.Enumerator'
            or image(parent) not in _CORE or image(definition) != image(parent)
            or len(arguments) != 2 or not all(map(closed, arguments))):
        return None
    fields = members(definition, arguments)
    if len(fields) != 5:
        return None
    owner, version, index, current, mode = [td for _, td in fields]
    if (not exact_closed_parent(owner, parent, arguments)
            or any(td['typeKind'] != 8 or not closed(td) for td in (version, index, mode))
            or current['typeKind'] != 21 or current.get('definition', {}).get('typeKind') != 17
            or not closed(current) or arguments_key(current['arguments']) != arguments_key(arguments)):
        return None
    td = current['definition']['typeDefinitionIndex']
    pair = pair_layout(td, arguments, name=name, image=image, members=members, reference=reference)
    if not pair or image(td) != image(parent):
        return None
    widths = [4, 4, 4, pair['bytes'], 4]
    size, _, offsets = sequential([(4, 4)] * 3 + [(pair['bytes'], pair['alignment']), (4, 4)])
    layout = [dict(fieldIndex=field, offset=at, width=width)
              for (field, _), at, width in zip(fields, offsets, widths)]
    return dict(bytes=size, members=layout, current=layout[3], currentDefinitionIndex=td)


def dictionary_view_enumerator_layout(definition, view, parent, arguments, *, name, image, members, reference):
    view_name = name(view)
    argument = DICTIONARY_VIEWS.get(view_name)
    if (argument is None or name(definition) != view_name + '.Enumerator' or name(parent) != _DICTIONARY
            or image(parent) not in _CORE or image(definition) != image(parent) or image(view) != image(parent)
            or len(arguments) != 2 or not all(map(closed, arguments))):
        return None
    fields = members(definition, arguments)
    if len(fields) != 4:
        return None
    owner, index, version, current = [td for _, td in fields]
    if (not exact_closed_parent(owner, parent, arguments)
            or any(td['typeKind'] != 8 or not closed(td) for td in (index, version))
            or arguments_key([current]) != arguments_key([arguments[argument]])
            or not (reference(current) or current['typeKind'] in (8, 9))):
        return None
    return dict(bytes=16, members=[dict(fieldIndex=field, offset=n * 4, width=4)
                                  for n, (field, _) in enumerate(fields)])
