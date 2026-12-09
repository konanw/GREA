"""Recognize bounded IL2CPP facade shapes from exact bytes, not C-like text.

ABI addresses and dispatch helpers are caller-reviewed, module-local bindings.
A match proves only the bounded instruction shape under those bindings; it does
not establish helper semantics, C# types, SDK availability or native acceptance.
Unsupported bodies stay in the manual review queue. Source is never executed.
"""
from dataclasses import dataclass

from grea.recovery.code.wasm.wasm_code_sources import _u32
from grea.recovery.code.wasm.wasm_code_semantics import _sleb


@dataclass(frozen=True)
class Dispatch:
    kind: str  # direct function index or indirect table slot
    index: int
    parameters: int
    returns: bool
    type_index: int = 0


def instructions(body):
    """Decode only the scalar instruction subset used by supported facades."""
    if len(body) > 4096:
        return None
    try:
        count, pos = _u32(body, 0, len(body))
        if count:  # Extra locals and more complex dispatch require separate review.
            return None
        result = []
        while pos < len(body):
            op, pos = body[pos], pos + 1
            args = []
            if op == 0x41:
                value, pos = _sleb(body, pos, 5)
                args.append(value)
            elif op in (0x10, 0x20, 0x21):
                value, pos = _u32(body, pos, len(body)); args.append(value)
            elif op in (0x11, 0x28, 0x2d, 0x3a):
                for _ in range(2):
                    value, pos = _u32(body, pos, len(body)); args.append(value)
            elif op == 0x04:
                args.append(body[pos]); pos += 1
                if args[0] != 0x40:
                    return None
            elif op not in (0x05, 0x0b, 0x0f, 0x45):
                return None
            result.append((op, *args))
        return result
    except (ValueError, IndexError):
        return None


def _const(value):
    return [(0x41, value)]


def _call(binding):
    if binding.kind == 'direct':
        return [(0x10, binding.index)]
    if binding.kind == 'indirect':
        return _const(binding.index) + [(0x11, binding.type_index, 0)]
    raise ValueError('Dispatch must be direct or indirect')


def recognize(body, *, provider_address, interface_address, initializers,
              dispatches, metadata_addresses, static_fields_offset=92,
              provider_field_offset=0):
    """Return slot, argument indices and fallback expression for exact shapes.

    Initializers must be reviewed void(int) metadata resolvers. Dispatches must
    be reviewed (slot, interface, provider, arguments...) helpers. Return values
    and fallback loads remain raw WASM expressions for metadata/type review.
    No name-based inference or fuzzy matching is used.
    """
    code = instructions(body)
    if not code or len(code) < 10 or code[:1][0][0] != 0x41:
        return None
    flag = code[0][1]
    prefix = _const(flag) + [(0x2d, 0, 0), (0x45,), (0x04, 0x40)]
    if code[:len(prefix)] != prefix:
        return None
    pos = len(prefix)
    init_addresses = []
    while pos < len(code) and code[pos][0] == 0x41:
        address = code[pos][1]
        if address == flag:
            break
        matched = False
        for initializer in initializers:
            part = _const(address) + _call(initializer)
            if code[pos:pos+len(part)] == part:
                if address not in metadata_addresses:
                    return None
                pos += len(part); init_addresses.append(address); matched = True
                break
        if not matched:
            return None
    end_init = _const(flag) + _const(1) + [(0x3a, 0, 0), (0x0b,)]
    if code[pos:pos+len(end_init)] != end_init or not {provider_address, interface_address} <= set(init_addresses):
        return None
    code = code[pos+len(end_init):]
    provider = _const(provider_address) + [(0x28, 2, 0), (0x28, 2, static_fields_offset), (0x28, 2, provider_field_offset)]
    # The interface slot is a literal before the exact interface load and receiver.
    head = _const(interface_address) + [(0x28, 2, 0)] + provider
    slots = {code[i-1][1] for i in range(1, len(code))
             if code[i-1][0] == 0x41 and code[i:i+len(head)] == head}
    if len(slots) != 1:
        return None
    slot = slots.pop()
    if slot < 0:
        return None
    for dispatch in dispatches:
        if not 0 <= dispatch.parameters <= 16:
            raise ValueError('Dispatch argument count outside budget')
        args = [(0x20, i) for i in range(dispatch.parameters)]
        invoke = _const(slot) + head + args + _call(dispatch)
        start = provider + [(0x04, 0x40)]
        if not dispatch.returns:
            if code != start + invoke + [(0x0b,), (0x0b,)]:
                continue
            fallback, shape = None, 'void-guard'
        elif code == start + invoke + [(0x21, 0), (0x05,), (0x41, 0), (0x21, 0), (0x0b,), (0x20, 0), (0x0f,), (0x0b,)]:
            fallback, shape = [(0x41, 0)], 'zero-fallback'
        else:
            # Restrict fallback to a pinned literal/reference load, no calls or writes.
            guard = provider + [(0x45,), (0x04, 0x40)]
            tail = [(0x0f,), (0x0b,)] + invoke + [(0x0f,), (0x0b,)]
            prefix = start + invoke + [(0x0f,), (0x0b,)]
            if code[:len(guard)] == guard and code[-len(tail):] == tail:
                fallback, shape = code[len(guard):-len(tail)], 'early-fallback'
            elif code[:len(prefix)] == prefix and code[-2:] == [(0x0f,), (0x0b,)]:
                fallback, shape = code[len(prefix):-2], 'tail-fallback'
            else:
                continue
            if not fallback or fallback[0][0] != 0x41 or len(fallback) not in (1, 2, 4):
                continue
            if len(fallback) > 1 and (fallback[0][1] not in init_addresses or any(x[0] != 0x28 for x in fallback[1:])):
                continue
        return dict(slot=slot, argumentIndices=list(range(dispatch.parameters)),
                    fallback=fallback, shape=shape, initializerAddresses=init_addresses,
                    dispatch=dict(kind=dispatch.kind, index=dispatch.index,
                                  typeIndex=dispatch.type_index, returns=dispatch.returns))
    return None


def bound_analysis(binding, module_sha256, bodies):
    """Analyze one pinned module with an explicit, bounded caller-reviewed ABI."""
    required = {'moduleSha256', 'providerAddress', 'interfaceAddress',
                'metadataAddresses', 'initializers', 'dispatches'}
    if not isinstance(binding, dict) or set(binding) != required or binding['moduleSha256'] != module_sha256:
        raise ValueError('Forwarder bindings must match the exact source module and contract')
    for key in ('providerAddress', 'interfaceAddress'):
        if type(binding[key]) is not int or not 0 < binding[key] <= 0x7fffffff:
            raise ValueError('Forwarder metadata address outside supported range')
    addresses = binding['metadataAddresses']
    if (not isinstance(addresses, list) or not 2 <= len(addresses) <= 64
            or any(type(a) is not int or not 0 < a <= 0x7fffffff for a in addresses)
            or len(set(addresses)) != len(addresses)):
        raise ValueError('Distinct bounded metadata addresses required')
    parsed = {}
    for key in ('initializers', 'dispatches'):
        rows = binding[key]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
            raise ValueError('Bounded dispatch bindings required')
        parsed[key] = []
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {'kind','index','parameters','returns','typeIndex'}
                    or row['kind'] not in ('direct','indirect') or type(row['returns']) is not bool
                    or any(type(row[k]) is not int or row[k] < 0 for k in ('index','parameters','typeIndex'))
                    or row['index'] > 0x7fffffff or row['typeIndex'] > 300000 or row['parameters'] > 16
                    or (row['kind'] == 'direct' and row['typeIndex'] != 0)
                    or (key == 'initializers' and (row['parameters'] != 1 or row['returns']))):
                raise ValueError('Invalid caller-reviewed dispatch binding')
            value = Dispatch(row['kind'],row['index'],row['parameters'],row['returns'],row['typeIndex'])
            if value in parsed[key]:
                raise ValueError('Duplicate dispatch binding')
            parsed[key].append(value)
    if not {binding['providerAddress'],binding['interfaceAddress']} <= set(addresses):
        raise ValueError('Provider and interface must be initialized metadata addresses')
    return {index: recognize(body,provider_address=binding['providerAddress'],
                            interface_address=binding['interfaceAddress'],
                            metadata_addresses=set(addresses),**parsed)
            for index,body in bodies.items()}
