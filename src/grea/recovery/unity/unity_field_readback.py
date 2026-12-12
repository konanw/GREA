"""Verify source-typed fields and native object references before save and after a fresh Editor launch."""
from collections import Counter, defaultdict
import json
import math
import struct

from grea.recovery.unity.unity_semantics import SemanticError, array_data

ARCHIVE = 'Grea.Recovery.GreaOriginalSerializedFields'
MISSING = object()


def scalar_member(node, value, path):
    base = dict(path=path, sourceType=node['type'])
    if type(value) is bool:
        return dict(base, kind='bool', boolValue=value)
    if type(value) is int and -(2**63) <= value < 2**63:
        return dict(base, kind='integer', integerValue=value)
    if type(value) is float:
        return dict(base, kind='float', floatValue=value)
    if type(value) is str:
        return dict(base, kind='string', stringValue=value)
    if value == []:
        try:
            element = array_data(node)['type']
        except SemanticError:
            return None
        return dict(base, sourceType=node['type']+'<'+element+'>', kind='emptyArray')
    return None


def member_specs(node, value, path):
    member = scalar_member(node, value, path)
    if member:
        yield member
    elif isinstance(value, list):
        element = array_data(node)
        for i, item in enumerate(value):
            yield from member_specs(element, item, f'{path}.Array.data[{i}]')
    elif isinstance(value, dict) and '$type' not in value:
        for child in node['children']:
            name = child['name']
            yield from member_specs(child, value[name], path+'.'+name)


def editor_request(entries):
    originals = []
    assets = set()
    for entry in entries:
        target = entry['target']
        if not target:
            continue
        assets.add(target['asset'])
        if target['asset'].endswith('.asset') and 'localId' in target and target.get('assembly'):
            members = [item for path, (schema, value) in entry['fields'].items() for item in member_specs(schema, value, path)]
            originals.append(dict(asset=target['asset'], localId=target['localId'], type=entry['type'],
                                  assembly=target['assembly'], sourceSha256=entry['rawSha256'], members=members))
    return dict(assets=sorted(assets), originals=originals)


def matches(expected, observed):
    return bool(expected and observed and all(observed.get(k) == v for k, v in expected.items()))


def value_matches(node, expected, actual):
    if type(expected) is float and type(actual) in (int, float):
        fmt = '>f' if node['type'] == 'float' else '>d'
        try:
            return struct.pack(fmt, expected) == struct.pack(fmt, actual)
        except (OverflowError, struct.error):
            return False
    # Engine/package revisions can widen a numeric field or expose a byte flag as a bool.
    if type(expected) is int and type(actual) is bool:
        return expected in (0, 1) and expected == int(actual)
    if type(expected) is int and type(actual) is float:
        return math.isfinite(actual) and actual.as_integer_ratio() == (expected, 1)
    # Unity's enum migration can serialize a former bool as integer 0/1.
    if type(expected) is bool and type(actual) is int:
        return actual == int(expected)
    return type(expected) is type(actual) and expected == actual


def native_entries(report):
    objects = defaultdict(list)
    for row in report['objects']:
        objects[row['asset'], row['type']].append(row)
    return objects


def observe(entry, objects):
    target = entry['target']
    if not target or not entry['scriptGuid']:
        return None
    found = [r for r in objects[target['asset'], entry['type']] if matches(target, r)]
    if len(found) != 1:
        return None
    row = found[0]
    if entry['attached']:
        if not matches(entry['owner'], row.get('owner')) or row.get('componentEnabled') != entry['enabled']:
            return None
    elif row['name'] != entry['name']:
        return None
    refs = {r['property']: r for r in row['references']}
    if not matches(dict(type='UnityEditor.MonoScript', localId='11500000', guid=entry['scriptGuid'], missing=False),
                   refs.get('m_Script')):
        return None
    body = json.loads(row['json'])
    if len(body) != 1:
        return None
    return dict(row=row, body=next(iter(body.values())), references=refs,
                aliases={r['source']: r['target'] for r in row['aliases']})


def archived(entry, native, objects):
    if not native:
        return {}
    owner = {k: native['row'][k] for k in ('asset', 'guid', 'localId', 'type', 'assembly')}
    found = []
    for row in objects[owner['asset'], ARCHIVE]:
        ref = next((p for p in row['references'] if p['property'] == 'owner'), None)
        data = next(iter(json.loads(row['json']).values()))
        if matches(owner, ref) and data.get('sourceSha256') == entry['rawSha256']:
            found.append(data.get('members', []))
    if len(found) != 1:
        return {}
    result = {r['path']: r for r in found[0]}
    return result if len(result) == len(found[0]) else {}


def verify_object(lookup, entry, saved, reopened):
    before = observe(entry, saved)
    after = observe(entry, reopened)
    archive = archived(entry, after, reopened)
    gaps, compatibility, verified, pointers = [], [], [], []
    counts = Counter()

    def count_source(value):
        if isinstance(value, dict) and value.get('$type') == 'UnityPPtr':
            empty = value['fileId'] == '0' and value['pathId'] == '0'
            counts['nullReferences' if empty else 'nonNullReferences'] += 1
        elif isinstance(value, dict):
            calls = value.get('m_PersistentCalls')
            if isinstance(calls, dict) and isinstance(calls.get('m_Calls'), list):
                counts['eventFields'] += 1
                counts['persistentListeners'] += len(calls['m_Calls'])
            for child in value.values():
                count_source(child)
        elif isinstance(value, list):
            for child in value:
                count_source(child)

    def compare(node, expected, values, path, native_paths):
        if isinstance(expected, dict) and expected.get('$type') == 'UnityPPtr':
            original = lookup.target(entry['key'], expected)
            empty = expected['fileId'] == '0' and expected['pathId'] == '0'
            desc = lookup.locate(original) if original else None
            refs = [obs['references'].get(p) if obs else None for obs, p in zip((before, after), native_paths)]
            if empty:
                ok = all(r is not None and not r['guid'] and not r['missing'] for r in refs)
            else:
                ok = all(matches(desc, r) and not r['missing'] and r['guid'] and r['localId'] for r in refs)
                if ok:
                    ok = refs[0]['guid'] == refs[1]['guid'] and refs[0]['localId'] == refs[1]['localId']
            pointers.append(dict(path=path, source=expected, verified=bool(ok), expectedNative=desc,
                                 reopened={k: refs[1][k] for k in ('asset', 'guid', 'localId', 'type', 'missing')
                                           if k in refs[1]} if refs[1] else None))
            if ok:
                counts['nullReferencesVerified' if empty else 'nonNullReferencesVerified'] += 1
            else:
                gaps.append(dict(path=path, reason='original-pointer-target-unverified', expected=desc, original=expected))
            return
        if isinstance(expected, list) and expected:
            if all(isinstance(v, list) and len(v) == len(expected) for v in values):
                element = array_data(node)
                for i, val in enumerate(expected):
                    suffix = f'.Array.data[{i}]'
                    compare(element, val, [v[i] for v in values], path+suffix, [p+suffix for p in native_paths])
                return
        elif isinstance(expected, dict) and '$type' not in expected and all(isinstance(v, dict) for v in values):
            start = len(gaps), len(compatibility)
            for child in node['children']:
                name = child['name']
                compare(child, expected[name], [v.get(name, MISSING) for v in values], path+'.'+name,
                        [p+'.'+name for p in native_paths])
            calls = expected.get('m_PersistentCalls')
            if isinstance(calls, dict) and isinstance(calls.get('m_Calls'), list) and start == (len(gaps), len(compatibility)):
                counts['eventFieldsVerified'] += 1
                counts['persistentListenersVerified'] += len(calls['m_Calls'])
            return
        elif all(value_matches(node, expected, v) for v in values):
            return
        if all(v is MISSING for v in values):
            spec = scalar_member(node, expected, path)
            if spec and matches(spec, archive.get(path)):
                compatibility.append(path)
                return
        gaps.append(dict(path=path, reason='missing-native-member' if any(v is MISSING for v in values) else 'native-value-differs'))

    for name, (node, expected) in entry['fields'].items():
        count_source(expected)
        paths, values = [], []
        for obs in (before, after):
            path = name if not obs or name in obs['body'] else obs['aliases'].get(name, name)
            paths.append(path)
            values.append(obs['body'].get(path, MISSING) if obs else MISSING)
        start, compat = len(gaps), len(compatibility)
        compare(node, expected, values, name, paths)
        if len(gaps) == start:
            if len(compatibility) == compat:
                verified.append(name)
            else:
                counts['fieldsWithCompatibility'] += 1
    counts.update(objects=1, boundObjects=int(bool(before and after)), fields=len(entry['fields']),
                  nativeFields=len(verified), compatibilityMembers=len(compatibility))
    counts['completeObjects'] = int(bool(before and after) and not gaps)
    counts['nativeOnlyObjects'] = int(bool(before and after) and not gaps and not compatibility)
    counts['unresolvedFields'] = counts['fields'] - counts['nativeFields'] - counts['fieldsWithCompatibility']
    return dict(file=entry['file'], pathId=entry['pathId'], type=entry['type'], layout=entry['layout'],
                target=entry['target'], scriptGuid=entry['scriptGuid'], owner=entry['owner'], enabled=entry['enabled'],
                sourceContainerSha256=entry['containerSha256'], sourceObjectSha256=entry['rawSha256'], counts=dict(counts),
                nativeFields=verified, compatibilityMembers=compatibility, references=pointers, gaps=gaps)


def evaluate(lookup, entries, save, reopen):
    before, after = native_entries(save), native_entries(reopen)
    objects = [verify_object(lookup, entry, before, after) for entry in entries]
    totals = defaultdict(Counter)
    for row in objects:
        totals[row['layout']].update(row['counts'])
    return dict(byLayout={key: dict(c) for key, c in totals.items()}, objects=objects)
