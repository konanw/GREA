"""Closed IL2CPP argument sharing backed by source types and registrations.

This checks argument compatibility only. The caller must also bind the original
MethodDef and registered function, preserve MethodInfo, and check the call ABI.
"""
from grea.recovery.code.wasm.wasm_generic_facts import closed, type_key


def argument_proofs(implemented, called, reference, enum_storage, depth=0):
    if depth > 16 or len(implemented) != len(called):
        return None
    proofs = []
    for a, b in zip(implemented, called):
        if type_key(a) == type_key(b):
            proofs.append(dict(kind='exact'))
            continue
        if not closed(a) or not closed(b):
            return None
        if a.get('typeKind') == 28 and reference(b):
            proofs.append(dict(kind='shared-reference'))
            continue
        left, right = enum_storage(a), enum_storage(b)
        if left and right and left['underlyingKind'] == right['underlyingKind']:
            proofs.append(dict(kind='shared-enum', implemented=left, called=right))
            continue
        if ('definition' in a and 'definition' in b
                and a['definition'].get('typeKind') in (17, 18)
                and type_key(a['definition']) == type_key(b['definition'])):
            inner = argument_proofs(a['arguments'], b['arguments'], reference, enum_storage, depth+1)
            if inner is not None:
                proofs.append(dict(kind='shared-instance', definitionIndex=a['definition']['typeDefinitionIndex'], arguments=inner))
                continue
        return None
    return proofs
