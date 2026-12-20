"""Recover persistent listener slots from proven serialized Unity layouts."""
from collections import Counter

from grea.recovery.unity.unity_semantics import SemanticError, array_data, pointer


NO_SCRIPT = 'The component has no script in the source'


def without_script(obj):
    """Whether a component was published with an empty script reference; there is nothing to read then."""
    fields = (obj.get('nativePrefix') or {}).get('fields') or obj.get('data') or {}
    pointer = fields.get('m_Script') or {}
    return pointer.get('fileId') == '0' and pointer.get('pathId') == '0'


def external_name(document, owner, ptr):
    """The name of the other serialized file that a pointer of ``owner`` leads to, or None."""
    source = next((f for f in document.get('files', []) if f['id'] == owner['file']), None)
    entries = [e for e in source.get('externals', []) if e['fileId'] == ptr.get('fileId')] if source else []
    if len(entries) != 1 or not isinstance(entries[0].get('path'), str):
        return None
    name = entries[0]['path']
    if name.startswith('archive:/'):
        parts = name.removeprefix('archive:/').split('/')
        if len(parts) != 2 or parts[0] != parts[1]:
            return None
        name = parts[1]
    return None if '/' in name or '\\' in name else name


def referenced_object(document, objects, owner, ptr):
    file_id = owner['file']
    if ptr.get('fileId') != '0':
        name = external_name(document, owner, ptr)
        if name is None:
            return None
        targets = [f for f in document['files'] if f['name'] == name]
        if len(targets) != 1:
            return None
        file_id = targets[0]['id']
    return objects.get((file_id, ptr.get('pathId')))


def schema_for(document, obj):
    key = obj.get('embeddedSchemaId')
    if key in document.get('embeddedSchemas', {}):
        return ('embedded', key), document['embeddedSchemas'][key]
    if obj.get('typeTreeSource') == 'exact-frozen-bundle' and obj.get('schemaProvenance'):
        key = obj.get('borrowedSchemaId')
        if key in document.get('borrowedSchemas', {}):
            return ('exact-frozen-bundle', key), document['borrowedSchemas'][key]
    validation = obj.get('semanticValidation') or {}
    provenance = obj.get('schemaProvenance') or {}
    if (obj.get('typeTreeSource') in ('il2cpp-field-metadata', 'package-layout-table') and obj.get('status') == 'parsed' and
            provenance.get('declarationId') in document.get('il2cppLayoutEvidence', {}) and
            validation.get('status') == 'passed' and validation.get('header') == 'independent-native-prefix' and
            validation.get('byteIdenticalRoundtrip') is True and validation.get('fieldValues') == 'two-reader-match'):
        key = obj.get('reconstructedSchemaId')
        if key in document.get('reconstructedSchemas', {}):
            return (obj['typeTreeSource'], key), document['reconstructedSchemas'][key]
    return None, None


def _event_paths(node, path=()):
    for field in node.get('children', []):
        name = field['name']
        if (name, field['type']) == ('m_PersistentCalls', 'PersistentCallGroup'):
            calls = next((f for f in field.get('children', []) if f['name'] == 'm_Calls'), {})
            try:
                item = array_data(calls)
            except SemanticError:
                item = {}
            members = {f['name']: f['type'] for f in item.get('children', [])}
            valid = (item.get('type') == 'PersistentCall' and members.get('m_Target') in ('PPtr<Object>', 'PPtr<$Object>')
                     and members.get('m_MethodName') == 'string' and members.get('m_Mode') in ('int', 'SInt32')
                     and members.get('m_CallState') in ('int', 'SInt32') and members.get('m_Arguments') == 'ArgumentCache')
            yield path, valid
        elif name == 'Array' and field['type'] == 'Array':
            try:
                element = array_data(node)
            except SemanticError:
                continue
            yield from _event_paths(element, path + (None,))
        else:
            yield from _event_paths(field, path + (name,))


def _at_path(value, steps, location=()):
    if not steps:
        yield list(location), value
    elif steps[0] is None and isinstance(value, list):
        for index, child in enumerate(value):
            yield from _at_path(child, steps[1:], location + (index,))
    elif steps[0] is not None and isinstance(value, dict) and steps[0] in value:
        yield from _at_path(value[steps[0]], steps[1:], location + (steps[0],))
    else:
        yield list(location), None


def event_fields(document, obj, cache):
    """Retain just the event payload before bulk inspection projects component headers."""
    identity, schema = schema_for(document, obj)
    if obj.get('status') != 'parsed' or schema is None:
        return None
    if identity not in cache:
        cache[identity] = list(_event_paths(schema))
    fields = []
    for steps, supported in cache[identity]:
        for path, value in _at_path(obj.get('data'), steps):
            group = value.get('m_PersistentCalls') if isinstance(value, dict) else None
            calls = group.get('m_Calls') if isinstance(group, dict) else None
            if supported and isinstance(calls, list):
                fields.append(dict(path=path, calls=calls))
            else:
                fields.append(dict(path=path, gap='persistent-call-layout-or-value-unavailable'))
    return fields


def _identity(obj):
    return dict(file=obj['file'], pathId=obj['pathId'], rawSha256=obj.get('rawSha256'))


def _ptr(value):
    fid, pid = pointer(value)
    return dict(fileId=str(fid), pathId=str(pid))


def _listener(document, objects, owner, call):
    if not isinstance(call, dict):
        return dict(status='unresolved', reason='invalid-call')
    row = {k: call.get(k) for k in ('m_MethodName', 'm_Mode', 'm_CallState', 'm_Arguments', 'm_Target', 'm_TargetAssemblyTypeName')}
    if type(row['m_CallState']) is not int or row['m_CallState'] not in (0, 1, 2):
        return dict(row, status='unresolved', reason='invalid-call-state')
    if row['m_CallState'] == 0:
        return dict(row, status='disabled')
    if row['m_MethodName'] == '':
        return dict(row, status='empty-method')
    if not isinstance(row['m_MethodName'], str):
        return dict(row, status='unresolved', reason='invalid-method-name')
    try:
        ptr = _ptr(row['m_Target'])
        if ptr['pathId'] == '0':
            if row['m_TargetAssemblyTypeName']:
                return dict(row, status='unresolved', reason='static-receiver-unverified')
            return dict(row, status='null-target')
        target = referenced_object(document, objects, owner, ptr)
        if not target or target['type'] != 'MonoBehaviour':
            return dict(row, status='unresolved', reason='managed-target-unavailable')
        row['target'] = _identity(target)
        if target.get('status') == 'parsed':
            header = target['data']
            evidence = 'parsed-component'
        else:
            prefix = target.get('nativePrefix', {})
            if prefix.get('status') != 'prefix-only':
                return dict(row, status='unresolved', reason='component-header-unavailable')
            header = prefix.get('fields')
            evidence = 'native-component-prefix'
        if not isinstance(header, dict):
            return dict(row, status='unresolved', reason='component-header-unavailable')
        script = referenced_object(document, objects, target, _ptr(header.get('m_Script')))
    except SemanticError:
        return dict(row, status='unresolved', reason='invalid-pointer')
    if not script or (script['type'], script.get('status')) != ('MonoScript', 'parsed'):
        return dict(row, status='unresolved', reason='monoscript-unavailable')
    info = script['data']
    assembly, namespace, name = (info.get(k) for k in ('m_AssemblyName', 'm_Namespace', 'm_ClassName'))
    if not assembly or not name or not all(isinstance(x, str) for x in (assembly, namespace, name)):
        return dict(row, status='unresolved', reason='monoscript-identity-incomplete')
    return dict(row, status='receiver-resolved', script=_identity(script), receiverEvidence=evidence,
                receiver=dict(assembly=assembly, namespace=namespace, name=name))


def inventory(document, objects, typed_sha):
    fields = []
    coverage, unread = Counter(), Counter()
    names = {f['id']: f['name'] for f in document.get('files', [])}
    slots = Counter()
    cache = {}
    for obj in document['objects']:
        if obj['type'] != 'MonoBehaviour':
            continue
        if 'sources' in document:
            found = obj.get('persistentEventFields')
        else:
            found = event_fields(document, obj, cache)
        identity, _ = schema_for(document, obj)
        if found is None or identity is None:
            coverage['uninspectedComponents'] += 1
            failure = obj.get('layoutFailure') or obj.get('error') or {}
            reason = failure.get('detail') or failure.get('code') if isinstance(failure, dict) else failure
            if without_script(obj):
                reason = NO_SCRIPT
            unread[names.get(obj.get('file')), str(reason or obj.get('status'))[:200]] += 1
            continue
        coverage['inspectedComponents'] += 1
        for field in found:
            entry = dict(component=_identity(obj), path=field['path'],
                         schema=dict(kind=identity[0], id=identity[1]))
            if 'gap' in field:
                entry['gap'] = field['gap']
                coverage['unreadableEventFields'] += 1
            else:
                entry['calls'] = [_listener(document, objects, obj, call) for call in field['calls']]
                slots.update(call['status'] for call in entry['calls'])
            fields.append(entry)
    coverage_status = 'partial' if coverage['uninspectedComponents'] or coverage['unreadableEventFields'] else 'inspected'
    return dict(schemaVersion=1, kind='unity-persistent-calls', sourceSha256=document['source']['sha256'],
                typedSnapshotSha256=typed_sha, fields=fields, coverage=dict(coverage), coverageStatus=coverage_status,
                uninspected=[dict(file=name, reason=reason, count=count) for (name, reason), count in unread.most_common()],
                slotCounts=dict(slots))
