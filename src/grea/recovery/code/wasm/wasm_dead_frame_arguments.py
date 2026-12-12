"""Discard a private frame copy whose only consumer ignores the native argument."""

from .wasm_frame_records import _frame_address, _frame_copies
from .wasm_state_methods import MEMORY


def replace_dead_argument_copy(code, frame, calls, unused_word):
    """Replace exact lanes with zero bits, preserving the bound call and its operand order."""
    fp, size = (0x20, frame['local']), frame['size']
    copies = _frame_copies(code, fp, size)
    for first in copies:
        end, lanes = first, []
        while end in copies:
            length, source, destination, width = copies[end]
            lanes.append((source, destination, width))
            end += length
        for receiver in (False, True):
            if receiver and (end >= len(code) or code[end][0] != 0x20 or code[end] == fp):
                continue
            for tail in range(end+int(receiver)+1, min(len(code), end+int(receiver)+4)):
                argument = _frame_address(code, tail, fp)
                if not argument or argument[0] != end+int(receiver):
                    continue
                if code[tail:tail+1] not in ([fp], [(0x41,0)]):
                    continue
                site = tail+1
                if site >= len(code):
                    continue
                if code[site][0] == 0x10:
                    key = ('direct', code[site][1], 0)
                elif (code[site][0] == 0x41 and site+1 < len(code)
                      and code[site+1][0] == 0x11 and code[site+1][2] == 0):
                    key = ('indirect', code[site][1], code[site+1][1])
                else:
                    continue
                if fp in code[:first] or fp in code[site:]:
                    continue
                try:
                    target = calls(key)
                except (ValueError, KeyError):
                    continue
                proof = _ignored_copy(target, lanes, argument[1], receiver, code[tail] == fp, unused_word)
                if proof:
                    stores = [row for _, dest, width in lanes for row in (
                        fp, (0x42 if width == 8 else 0x41, 0),
                        (0x37 if width == 8 else 0x36, 2, dest))]
                    return code[:first]+stores+code[end:], [dict(proof, instruction=first, lanes=lanes)]
    return code, []


def _ignored_copy(target, lanes, offset, receiver, frame_method_info, unused_word):
    if (not target or bool(target.get('static')) == receiver or len(target.get('parameters', ())) != 1
            or not target.get('methodInfoParameter', True)
            or frame_method_info and not target.get('methodInfoUnused')
            or any(target.get(k) for k in ('virtual', 'invoker', 'constructor', 'callAdapter', 'forwardedCall',
                                          'sharedBodyAliases', 'tableAliasEvidence', 'genericSpecification'))):
        return None
    result = target['result']
    if result.get('components') or result.get('frameValueBytes'):
        return None
    param = target['parameters'][0]
    if param['storage'] != 'struct' or param.get('byRef') or not param.get('components'):
        return None
    extent = set()
    for at, field in param['components'].items():
        memory = MEMORY.get(field['storage'])
        if not memory or field['storage'] not in ('int','uint','long','ulong','float','double'):
            return None
        extent.update(range(at, at+(1 << memory[1])))
    size = len(extent)
    destinations = {at-offset for _, dest, width in lanes for at in range(dest, dest+width)}
    sources = {at-offset for src, _, width in lanes for at in range(src, src+width)}
    if (extent != set(range(size)) or destinations != extent or sum(w for _,_,w in lanes) != size
            or sources & destinations):
        return None
    identity = target['evidence']
    index = int(receiver)
    if unused_word(identity.get('segmentSha256'), identity.get('functionIndex'), identity.get('sha256'), index):
        return dict(kind='dead-frame-argument-copy', metadataMethodIndex=target['metadataMethodIndex'],
                    wasmParameterIndex=index, offset=offset, bytes=size, type=param['type'], source=identity)
