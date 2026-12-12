"""Validate the reviewed binding of a source's exception-handling imports and helpers.

Import names in a release build are minified, so the roles come from the original JavaScript
import table and are stated by the request. This module checks what the WASM itself can confirm:
each named import exists with the ABI of its role, and each helper is the pinned function.
"""

from grea.kernel.io import safe
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.recovery.code.wasm.wasm_exception_regions import invoke_import_abi, invoke_signature

I32 = 0x7F


def relocate_finally_calls(code, owner, caller, bindings, direct_slot):
    """Express foreign destructor calls through the same functions in the shared table."""
    source, destination = bindings[owner], bindings[caller]
    output, evidence = [], []
    for row in code:
        op = row[0]
        if op in (0x23, 0x24):
            return None
        if op not in (0x10, 0x11):
            output.append(row)
            continue
        if op == 0x10:
            slot = direct_slot(owner, row[1])
            body = source['function'](row[1])
            if slot is None or not body or destination['slot_identity'](slot) != ('foreign', owner, row[1]):
                return None
            signature = body['typeSignature']
            emitted = [(0x41, slot)]
        else:
            if row[2] != 0 or not output or output[-1][0] != 0x41:
                return None
            slot = output[-1][1]
            body = source['slot_body'](slot)
            signature = source['type'](row[1])
            if not body or not signature or body['typeSignature'] != signature:
                return None
            emitted = []
        index = destination['type_index'](signature)
        if index is None:
            return None
        output.extend([*emitted, (0x11, index, 0)])
        evidence.append(dict(originalInstruction=list(row), tableSlot=slot, callerTypeIndex=index, targetSha256=body['sha256']))
    return output, evidence


def fault_call(owner, call, bindings, caller, *, rethrow=False):
    """Bind a fault destructor's call in its own module and emit any cleanup in the caller's module."""
    original = bindings.get(owner or caller)
    if not original or not call:
        return None
    signature = dict(params=[I32] if rethrow else [I32, I32], results=[])
    slot = None
    selector = None
    if (len(call) == 4 and call[0] == call[2] and call[0][0] == 0x41
            and call[1][0] == 0x24 and call[1][1] > 0 and call[3][0] == 0x11):
        # A split module saves the slot for its local forwarding stub, while the shared
        # table already holds the implementation from the other supplied module.
        selector = call[1][1]
        call = call[2:]
    if len(call) == 1 and call[0][0] == 0x10:
        target, index = owner or caller, call[0][1]
    elif (len(call) == 2 and call[0][0] == 0x41 and call[1][0] == 0x11
          and call[1][2] == 0 and original['type'](call[1][1]) == signature):
        slot = call[0][1]
        identity = original['slot_identity'](slot)
        if not identity:
            return None
        target, index = (owner or caller, identity[1]) if identity[0] == 'fn' else identity[1:]
        if selector is not None:
            stub_index = original['slot_function'](slot)
            stub = original['function'](stub_index) if stub_index is not None else None
            if target == (owner or caller) or not stub or stub['typeSignature'] != signature:
                return None
            forward = [(0x20, i) for i in range(len(signature['params']))] + [(0x23, selector), call[1], (0x0b,)]
            code = stub['code']
            if code != forward and not (code and code[0][0] == 0x10 and code[1:] == forward
                                        and original['signature'](code[0][1]) == dict(params=[], results=[])):
                return None
    else:
        return None
    target_binding = bindings.get(target)
    if not target_binding or target_binding['signature'](index) != signature:
        return None
    if rethrow:
        proof = target_binding['rethrow'](index)
        return ([], dict(proof, segmentSha256=target)) if proof else None
    proof = target_binding['unused_trailing_argument'](index)
    if not proof or proof['wasmParameterIndex'] != 1:
        return None
    if selector is not None:
        proof = dict(proof, tableSlot=slot, selectorGlobal=selector, forwardingSha256=stub['sha256'])
    if target == caller:
        return [(0x10, index)], proof
    if slot is not None:
        type_index = bindings[caller]['type_index'](signature)
        identity = bindings[caller]['slot_identity'](slot)
        if type_index is not None and identity == ('foreign', target, index):
            return [(0x41, slot), (0x11, type_index, 0)], dict(proof, tableSlot=slot)
    return None


def rethrow_helper(fn, binding, reviewed):
    """A wrapper-only throw must use the same allocator, type and import as a reviewed managed raise."""
    function = binding['function']
    target = function(fn)
    if not target or target['typeSignature'] != dict(params=[I32],results=[]):
        return None
    code = target['code']
    if (len(code)!=12 or code[0]!=(0x41,4) or code[1][0]!=0x10 or code[2][0]!=0x21
            or binding['roles'].get(code[1][1])!='allocate-exception'):
        return None
    temp=code[2][1]
    if (not 1<=temp<=len(target['locals']) or target['locals'][temp-1]!=I32
            or code[3:9]!=[(0x20,temp),(0x20,0),(0x36,2,0),(0x20,temp),(0x41,binding['wrapper']),(0x41,0)]
            or code[9][0]!=0x10 or code[10:]!=[(0x00,),(0x0b,)]
            or binding['signature'](code[9][1])!=dict(params=[I32]*3,results=[])):
        return None
    for source in reviewed:
        body=function(source['functionIndex'])
        if not body or body['sha256']!=source['sha256']:
            continue
        trace=body['code']
        if (len(trace)<5 or trace[-5:-3]!=[(0x20,0),(0x20,1)] or trace[-3][0]!=0x10
                or trace[-2:]!=[(0x00,),(0x0b,)]):
            continue
        forwarded=function(trace[-3][1])
        if not forwarded or forwarded['typeSignature']!=dict(params=[I32,I32],results=[]):
            continue
        # A trace-recording call followed by exactly this wrapper; the candidate
        # has no trace reset, additional user call, exception replacement or field write.
        tail=forwarded['code']
        if (len(tail)==15 and tail[:2]==[(0x20,0),(0x20,1)] and tail[2][0]==0x10 and tail[3:]==code):
            return dict(functionIndex=fn,sha256=target['sha256'],managedRaise=source,
                        forwardingFunction=trace[-3][1],forwardingSha256=forwarded['sha256'],
                        allocateImport=code[1][1],throwFunction=code[9][1],wrapper=binding['wrapper'])
    return None


ROLE_ABIS = {
    'find-matching-catch': dict(params=[I32], results=[I32]),
    'find-cleanup': dict(params=[], results=[I32]),
    'temp-ret': dict(params=[], results=[I32]),
    'type-id': dict(params=[I32], results=[I32]),
    'begin-catch': dict(params=[I32], results=[I32]),
    'end-catch': dict(params=[], results=[]),
    'resume': dict(params=[I32], results=[]),
    'allocate-exception': dict(params=[I32], results=[I32]),
}
HELPER_ABIS = {
    'catch-class': dict(params=[I32], results=[I32]),
    'class-assignable': dict(params=[I32, I32], results=[I32]),
}


def cannot_throw(first, decode, slot_function, flag, known, limit=256):
    """Is this call unable to leave the thrown flag set?

    The optimizer turns an invoke into a plain call when nothing beneath the callee can throw. That is
    checked again here: starting at `first` (a function key), neither the function nor anything it calls,
    directly or through a constant table slot, may be an import, an unknown slot or a user of the flag.
    `decode(key)` gives a function's rows as (rows, key of a direct callee -> key), or None for an import
    or a body that is not read; `slot_function(slot)` the key behind a table slot. Results are remembered
    in `known`.
    """
    if first in known:
        return known[first]
    visited, pending, quiet = set(), [first], True
    while pending and quiet:
        reached = pending.pop()
        if reached in visited or known.get(reached):
            continue
        visited.add(reached)
        body = decode(reached) if known.get(reached) is not False and len(visited) <= limit else None
        if body is None:
            quiet = False
            break
        rows, callee = body
        for at, row in enumerate(rows):
            if row[0] == 0x10:
                pending.append(callee(row[1]))
            elif row[0] == 0x11:
                target = slot_function(rows[at - 1][1]) if at and rows[at - 1][0] == 0x41 else None
                if target is None:
                    quiet = False
                    break
                pending.append(target)
            elif row[0] == 0x41 and row[1] == flag:
                quiet = False
                break
    known[first] = quiet
    if quiet:
        known.update((reached, True) for reached in visited)
    return quiet


def wide_invoke(code, own, roles, signature):
    """The callee signature when this function is the wrapper around a 64-bit invoke import, else None.

    JavaScript has no 64-bit integers at this boundary: the import takes each 64-bit argument as two halves
    and returns the high half of a 64-bit result on the side. The compiler puts one small function around
    the import that splits and joins, and calls that function where it would call the import:

        wrapper(slot, a, j, b) = import(slot, a, low(j), high(j), b)        result: low | temp-ret << 32
    """
    params, results = own['params'], own['results']
    if not params or params[0] != I32 or results not in ([], [0x7E], [I32], [0x7D], [0x7C]) or 0x7E not in params + results:
        return None
    expected, abi = [], [I32]
    for index, kind in enumerate(params):
        expected.append((0x20, index))
        if kind == 0x7E:
            expected += [(0xA7,), (0x20, index), (0x42, 32), (0x88,), (0xA7,)]
        if index:
            abi += [I32, I32] if kind == 0x7E else [kind]
    rows = [tuple(r) for r in code]
    if rows[:len(expected)] != expected or len(rows) <= len(expected):
        return None
    call = rows[len(expected)]
    if call[0] != 0x10 or roles.get(call[1]) != 'invoke-wide':
        return None
    temp = [index for index, role in roles.items() if role == 'temp-ret']
    join = [(0xAD,), (0x10, temp[0]), (0xAD,), (0x42, 32), (0x86,), (0x84,)] if results == [0x7E] and len(temp) == 1 else []
    if results == [0x7E] and not join or rows[len(expected) + 1:] not in (join + [(0x0B,)], join + [(0x0F,), (0x0B,)]):
        return None
    if signature(call[1]) != dict(params=abi, results=[I32] if results == [0x7E] else results):
        return None
    return dict(params=list(params[1:]), results=list(results))


def fixed_wide_invoke(code, own, roles, signature):
    """A wide invoke wrapper can bind a constant slot and leading scalar arguments."""
    prefix = []
    for row in code:
        if row[0] != 0x41:
            break
        prefix.append(row[1])
    if not prefix or prefix[0] < 0:
        return None
    count = len(prefix)
    restored = [(0x20, index) for index in range(count)]
    for row in code[count:]:
        if row[0] == 0x20:
            if not 0 <= row[1] < len(own['params']):
                return None
            row = (0x20, row[1] + count)
        restored.append(row)
    signature_with_prefix = dict(params=[I32] * count + own['params'], results=own['results'])
    target = wide_invoke(restored, signature_with_prefix, roles, signature)
    return (target, tuple(prefix)) if target else None


def bind(contract, base, modules, imports, functions, module_types):
    """Return {segment sha: binding} for the lowering, or raise ValueError for an unusable contract."""
    keys = {'threwAddress', 'wrapperTypeInfoAddress', 'imports', 'helpers', 'reviewedEvidence'}
    if not isinstance(contract, dict) or set(contract) != keys:
        raise ValueError('Exception bindings require the throw flag, wrapper type, imports, helpers and review')
    threw, wrapper = contract['threwAddress'], contract['wrapperTypeInfoAddress']
    if any(type(v) is not int or not 0 < v < 1 << 32 for v in (threw, wrapper)) or threw == wrapper:
        raise ValueError('Exception binding addresses must be distinct positive integers')
    evidence = contract['reviewedEvidence']
    if not isinstance(evidence, dict) or set(evidence) != {'path', 'sha256'}:
        raise ValueError('Exception binding review must be a pinned file')
    path = safe(base / evidence['path'])
    if path.stat().st_size > 1024 ** 2 or not pinned(path, evidence['sha256']).strip():
        raise ValueError('Exception binding semantic review required')
    rows = contract['imports']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 512:
        raise ValueError('Bounded exception import bindings required')
    named, single = {}, set()
    for row in rows:
        if not isinstance(row, dict) or not {'module', 'name', 'role'} <= set(row) or set(row) - {'module', 'name', 'role', 'signature'}:
            raise ValueError('Invalid exception import binding')
        key, role = (row['module'], row['name']), row['role']
        if key in named or not all(isinstance(v, str) and v for v in key):
            raise ValueError('Repeated or unnamed exception import binding')
        if role == 'invoke':
            if not isinstance(row.get('signature'), str):
                raise ValueError('Invoke import binding requires its signature letters')
            # A call with a 64-bit value is split across JavaScript; its region is recognised but not rewritten.
            target = invoke_signature(row['signature'])if 'j' not in row['signature']else None
            abi = invoke_import_abi(row['signature'])
        elif role in ROLE_ABIS and 'signature' not in row and role not in single:
            single.add(role)
            target, abi = None, ROLE_ABIS[role]
        else:
            raise ValueError('Unknown or repeated exception import role')
        named[key] = (role, abi, target)
    if single != set(ROLE_ABIS):
        raise ValueError('Every exception import role must be bound once')
    helpers = {}
    listed = contract['helpers']
    if not isinstance(listed, list) or len(listed) != len(HELPER_ABIS):
        raise ValueError('Catch-class and class-assignable helpers must each be bound once')
    for row in listed:
        if not isinstance(row, dict) or set(row) != {'kind', 'sourceHelper'} or row['kind'] not in HELPER_ABIS or row['kind'] in helpers.values():
            raise ValueError('Invalid exception helper binding')
        proof = row['sourceHelper']
        if not isinstance(proof, dict) or set(proof) != {'segmentSha256', 'functionIndex', 'sha256'} or proof['segmentSha256'] not in modules:
            raise ValueError('Invalid exception helper')
        body = modules[proof['segmentSha256']].get(proof['functionIndex'])
        if not body or body['sha256'] != proof['sha256'] or body['typeSignature'] != HELPER_ABIS[row['kind']]:
            raise ValueError('Exception helper source or ABI differs')
        helpers[proof['segmentSha256'], proof['functionIndex']] = row['kind']

    def helper(slot):
        entry = functions.get(slot)
        return helpers.get((entry[2], entry[0]['functionIndex'])) if entry and entry[0] else None

    result, seen = {}, set()
    for segment, table in imports.items():
        roles, invokes = {}, {}
        for imported in table.values():
            bound = named.get((imported['module'], imported['name']))
            if bound is None:
                continue
            role, abi, target = bound
            if imported['signature'] != abi:
                raise ValueError('Exception import ABI differs from its role: ' + imported['name'])
            seen.add((imported['module'], imported['name']))
            if role == 'invoke' and target is not None:
                invokes[imported['functionIndex']] = target
            else:
                roles[imported['functionIndex']] = 'invoke-wide' if role == 'invoke' else role
        if not set(ROLE_ABIS) <= set(roles.values()):
            continue
        types = module_types.get(segment, {})
        result[segment] = dict(
            threw=threw, wrapper=wrapper, roles=roles, invokes=invokes, helper=helper,
            type_index=lambda signature, types=types: next((i for i, s in sorted(types.items()) if s == signature), None),
            evidence=dict(evidence),
        )
    if seen != set(named):
        raise ValueError('Bound exception import is absent from the source modules')
    if not result:
        raise ValueError('No source module imports every bound exception role')
    return result
