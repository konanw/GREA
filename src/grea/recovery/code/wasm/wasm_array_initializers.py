"""Recognize the straight-line RuntimeHelpers.InitializeArray idiom in wasm32 IL2CPP."""
from grea.recovery.code.il2cpp_arrays import array_items, PRIMITIVE_WIDTHS


def _payload(tail, element, count, calls, resolve_usage):
    """The literal elements a fresh array receives from its static field blob, with their proof."""
    if element not in PRIMITIVE_WIDTHS or count is None or resolve_usage is None or not calls or len(tail) != 6:
        return None
    store, load, address, field_handle, method_info, call = tail
    if (store[0] != 0x21 or load != (0x20, store[1]) or address[0] != 0x41 or
            field_handle != (0x28, 2, 0) or method_info != (0x41, 0) or call[0] != 0x10):
        return None
    key = ('direct', call[1], 0)
    try:
        target = calls(key) if callable(calls) else calls.get(key)
    except ValueError:
        return None
    if not target or not target.get('arrayInitializer') or target.get('callAdapter') or target.get('forwardedCall'):
        return None
    try:
        blob = resolve_usage(address[1])
    except ValueError:
        return None
    if not blob or blob.get('kind') != 'static-array-blob':
        return None
    items = array_items(element, count, blob)
    proof = dict(kind='static-array-initializer', metadataMethodIndex=target['metadataMethodIndex'],
                 source=target['evidence'], metadataFieldIndex=blob['metadataFieldIndex'],
                 payloadSha256=blob['sha256'], element=element, count=count)
    return items, proof


def allocation_initializer(tail, element, count, calls, resolve_usage):
    """Fold only a fresh array with no intervening escape, read or user call."""
    payload = _payload(tail, element, count, calls, resolve_usage)
    if not payload:
        return None
    items, proof = payload
    return 'new ' + element + '[] { ' + ', '.join(items) + ' }', proof


def constant_lengths(before, frame_local, at, rank):
    """The lengths a rectangular allocation reads from its private frame, when each was stored as a
    constant directly before the allocation's own operands (class, then the address of the lengths)."""
    rows = list(before)
    address = [(0x20, frame_local), (0x41, at), (0x6a,)]
    if rows[-3:] == address:
        rows = rows[:-3]
    elif at == 0 and rows[-1:] == [(0x20, frame_local)]:
        rows = rows[:-1]
    else:
        return None
    if len(rows) < 2 or rows[-1] != (0x28, 2, 0) or rows[-2][0] != 0x41:
        return None
    rows = rows[:-2]
    words = {}
    while len(words) < rank:
        if len(rows) < 3 or rows[-3] != (0x20, frame_local):
            return None
        value, store = rows[-2], rows[-1]
        if value[0] == 0x41 and store[:2] == (0x36, 2):
            stored = {store[2]: value[1] & 0xffffffff}
        elif value[0] == 0x42 and store[:2] == (0x37, 3):
            stored = {store[2]: value[1] & 0xffffffff, store[2] + 4: value[1] >> 32 & 0xffffffff}
        else:
            return None
        if any(offset in words or not at <= offset < at + 4 * rank for offset in stored):
            return None
        words.update(stored)
        rows = rows[:-3]
    lengths = [words[at + 4 * n] for n in range(rank)]
    return lengths if all(0 < n < 1 << 31 for n in lengths) else None


def rectangular_initializer(tail, element, lengths, calls, resolve_usage):
    """A fresh rectangular array filled from its static field blob, in row-major order."""
    count = 1
    for n in lengths:
        count *= n
    payload = _payload(tail, element, count, calls, resolve_usage) if count <= 1 << 20 else None
    if not payload:
        return None
    items, proof = payload

    def nest(values, dimensions):
        if len(dimensions) == 1:
            return '{ ' + ', '.join(values) + ' }'
        step = len(values) // dimensions[0]
        return '{ ' + ', '.join(nest(values[i * step:(i + 1) * step], dimensions[1:]) for i in range(dimensions[0])) + ' }'

    expression = 'new ' + element + '[' + ',' * (len(lengths) - 1) + '] ' + nest(items, lengths)
    return expression, dict(proof, lengths=lengths)
