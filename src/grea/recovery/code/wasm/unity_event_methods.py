"""Bind serialized managed instance listeners against IL2CPP v29 source identities."""
from collections import Counter, defaultdict
import re
import struct

from grea.kernel.io import load, safe
from grea.recovery.code.wasm.il2cpp_images import images
from grea.recovery.code.wasm.unity_method_overlay import pinned


# UnityEngine.Events.PersistentListenerMode, limited to exact fixed signatures.
PARAMETERS = {1: (), 3: (8,), 4: (12,), 5: (14,), 6: (2,)}


def _receiver_types(raw, md, resolver, wanted):
    owners = defaultdict(list)
    for assembly, indices, _, _ in images(raw, len(md['types'])):
        for index in indices:
            key = (assembly, *resolver.names[index])
            if key in wanted:
                owners[key].append(index)
    return owners


def _receiver_key(call):
    receiver = call['receiver']
    return receiver['assembly'].removesuffix('.dll'), receiver['namespace'], receiver['name'].replace('+', '.')


def _method(raw, md, resolver, owner, name, parameters):
    param_at, param_bytes = struct.unpack_from('<II', raw, 8 + 10 * 8)
    if param_bytes % 12:
        raise ValueError('Invalid v29 parameter table size')
    seen = set()
    while owner not in seen:
        seen.add(owner)
        t = md['types'][owner]
        if (t['namespace'], t['name'], t['parentTypeIndex']) == ('System', 'Object', -1):
            break
        if t['genericContainerIndex'] != -1:
            return dict(reason='generic-receiver-unverified')
        candidates = []
        other_overload = False
        for method in md['methods'][t['methodStart']:t['methodStart'] + t['methodCount']]:
            if method['name'] != name or method['parameterCount'] != len(parameters):
                continue
            first = method['parameterStart']
            if parameters and (first < 0 or first + len(parameters) > param_bytes // 12):
                raise ValueError('Method parameters outside v29 table')
            descs = [resolver.registered_type(struct.unpack_from('<i', raw, param_at + 12 * (first + i) + 8)[0])
                     for i in range(len(parameters))]
            if all(d['typeKind'] == kind and not d['byRef'] for d, kind in zip(descs, parameters)):
                candidates.append(method)
            # Reflection can choose an assignable reference or widen a primitive. Prove an
            # exact signature here; a possible nearer overload needs a separate binder.
            else:
                other_overload = True
        if len(candidates) > 1:
            return dict(reason='ambiguous-method')
        if candidates:
            method = candidates[0]
            result = resolver.registered_type(method['returnTypeIndex'])
            if (result['typeKind'] != 1 or result['byRef'] or method['genericContainerIndex'] != -1
                    or method['flags'] & (0x10 | 0x400) or name.startswith('.')):
                return dict(reason='unsupported-listener-signature')
            return dict(metadataMethodIndex=method['index'], declaringTypeIndex=owner, token=method['token'])
        if other_overload:
            return dict(reason='exact-overload-unavailable')
        if t['parentTypeIndex'] < 0:
            break
        parent = resolver.registered_type(t['parentTypeIndex'])
        if parent.get('name') == 'object' and 'typeDefinitionIndex' not in parent:
            break
        if parent.get('typeKind') != 18 or 'typeDefinitionIndex' not in parent:
            return dict(reason='receiver-base-unverified')
        owner = parent['typeDefinitionIndex']
    else:
        return dict(reason='cyclic-receiver-hierarchy')
    return dict(reason='exact-instance-method-unavailable')


def select(base, pin, raw, md, resolver):
    if not isinstance(pin, dict) or set(pin) != {'path', 'sha256'}:
        raise ValueError('Pinned unityEventCalls path and sha256 required')
    path = safe(base / pin['path'])
    if path.stat().st_size > 128 * 1024**2:
        raise ValueError('Unity event report exceeds byte budget')
    report = load(pinned(path, pin['sha256']), max_nodes=8_000_000)
    if (report.get('schemaVersion') != 1 or report.get('kind') != 'unity-persistent-calls'
            or not all(re.fullmatch('[0-9a-f]{64}', report.get(k, '')) for k in ('sourceSha256', 'typedSnapshotSha256'))):
        raise ValueError('Expected source-bound Unity persistent call inventory')
    fields = report['fields']
    wanted = {_receiver_key(c) for f in fields for c in f.get('calls', []) if c['status'] == 'receiver-resolved'}
    owners = _receiver_types(raw, md, resolver, wanted)
    rows = []
    cache = {}
    selected = set()
    for field in fields:
        for slot, call in enumerate(field.get('calls', [])):
            row = dict(component=field['component'], path=field['path'], slot=slot, status=call['status'],
                       methodName=call.get('m_MethodName'), mode=call.get('m_Mode'))
            if row['status'] == 'receiver-resolved':
                key, mode = _receiver_key(call), call['m_Mode']
                types = owners[key]
                if len(types) != 1:
                    result = dict(reason='ambiguous-receiver-type' if types else 'receiver-type-unavailable')
                elif type(mode) is not int or mode not in PARAMETERS:
                    result = dict(reason='listener-mode-unverified')
                else:
                    row['receiverTypeIndex'] = types[0]
                    identity = types[0], call['m_MethodName'], mode
                    if identity not in cache:
                        try:
                            cache[identity] = _method(raw, md, resolver, *identity[:2], PARAMETERS[mode])
                        except ValueError as error:
                            cache[identity] = dict(reason='method-signature-unavailable', detail=str(error))
                    result = cache[identity]
                row.update(result)
                row['status'] = 'unresolved' if 'reason' in result else 'selected'
                if 'metadataMethodIndex' in result:
                    selected.add(result['metadataMethodIndex'])
            elif row['status'] == 'unresolved':
                row['reason'] = call['reason']
            elif row['status'] not in ('disabled', 'null-target', 'empty-method'):
                raise ValueError('Unknown persistent listener disposition')
            rows.append(row)
    if len(selected) > 1024:
        raise ValueError('Unity event selection exceeds 1024 unique methods')
    return sorted(selected), dict(inventory=pin, sourceSha256=report['sourceSha256'], coverageStatus=report['coverageStatus'],
                                  sourcePairing='caller-pinned-resource-and-code',
                                  typedSnapshotSha256=report['typedSnapshotSha256'], coverage=report['coverage'],
                                  calls=rows, slotCounts=dict(Counter(r['status'] for r in rows)))
