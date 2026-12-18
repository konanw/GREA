"""Compare actual fixed-asset and Prefab object identities from two cold Editor reads."""
from collections import Counter
from functools import lru_cache
import re

from grea.recovery.candidate_snapshot import snapshot
from grea.recovery.io import inside, load, new_output, read, sha, write_json
from grea.recovery.sources.compiled import fail
from grea.kernel.unity_version import UNITY_PROFILE

READBACK = 'Analysis/Readback/'
SLOTS = 'Analysis/Mappings/authored-asset-slots.json'
HEADER = re.compile(rb'^--- !u!\d+ &(-?\d+)\r?$', re.MULTILINE)
GUID = re.compile(rb'^guid: ([0-9a-f]{32})\r?$', re.MULTILINE)


def _saved(project, expected_manifest):
    root, manifest, files, pin = snapshot(project)
    if pin != expected_manifest or manifest['targetProfile'] != UNITY_PROFILE or SLOTS not in files:
        fail('FIXED_IDENTITY_INPUT', str(root), 'Expected the pinned Unity candidate with authored slots')

    def receipt(name):
        raw = read(inside(root, READBACK + name), max_bytes=128 << 20)
        return load(raw), sha(raw)

    @lru_cache(None)
    def matches_meta(path, guid):
        if not isinstance(path, str) or not path.startswith('Assets/') or not inside(root, path).is_file():
            return False
        return GUID.findall(read(inside(root, path + '.meta'), max_bytes=1 << 20)) == [guid.encode('ascii')]

    native, slot_pin = receipt('native-asset-readback.json')
    native_prefabs, prefab_pin = receipt('native-prefab-identities.json')
    mapping = read(inside(root, SLOTS), max_bytes=128 << 20)
    if sha(mapping) != files[SLOTS]['sha256']:
        fail('FIXED_IDENTITY_INPUT', SLOTS, 'Authored slot plan differs from its candidate')
    plan = {(r['graph'], r['component'], '.'.join(map(str, r['field'])), r['assetId']) for r in load(mapping)['slots']}
    slots, containers, objects = {}, {}, {}
    for r in native['slots']:
        k = (r['graph'], r['component'], r['field'], r['source'])
        if (k not in plan or k in slots or r['status'] != 'adopted' or type(r['fileId']) is not int
                or not r['fileId'] or not matches_meta(r['assetPath'], r['guid'])):
            fail('FIXED_IDENTITY_SLOT', str(k), 'Cold field, source slot or current asset metadata differ')
        slots[k] = (r['prefab'], r['consumer'], r['assetPath'], r['guid'], r['fileId'])
    for prefab in native_prefabs['prefabs']:
        path = prefab['path']
        if path in containers or not path.endswith('.prefab') or not matches_meta(path, prefab['guid']):
            fail('FIXED_IDENTITY_PREFAB', path, 'Duplicate, missing or changed Prefab asset')
        containers[path] = prefab['guid']
        local_ids = set()
        for obj in prefab['objects']:
            key = (path, obj['key'])
            local = obj['fileId']
            if type(local) is not int or not local or local in local_ids or key in objects:
                fail('FIXED_IDENTITY_OBJECT', str(key), 'Duplicate or absent persistent object identity')
            objects[key] = local
            local_ids.add(local)
        headers = HEADER.findall(read(inside(root, path), max_bytes=128 << 20))
        if len(headers) != len(local_ids) or {int(x) for x in headers} != local_ids:
            fail('FIXED_IDENTITY_OBJECT', path, 'Saved Prefab YAML no longer contains the cold-read object inventory')
    unresolved, edits = native['unresolved'], native['preservedEdits']
    if (set(containers) != {r[0] for r in slots.values()} or native['adopted'] != len(slots)
            or native['prefabs'] != native['playerTablePrefabs'] or native['prefabs'] != len(containers)
            or len(slots) + unresolved + edits != len(plan)):
        fail('FIXED_IDENTITY_COVERAGE', str(root), 'Source, Player table and saved inventories disagree')
    return dict(root=root, namespace=manifest['namespace'], manifest=pin, source=manifest.get('sourceManifestSha256'),
                pins=dict(authoredPlan=sha(mapping), fields=slot_pin, prefabObjects=prefab_pin),
                unresolved=unresolved, preservedEdits=edits, slots=slots, containers=containers, objects=objects)


def _differences(left, right):
    result = dict(compared=len(left.keys() & right.keys()), beforeOnly=0, afterOnly=0, changed=0, examples=[])
    for key in sorted(left.keys() | right.keys()):
        where = 'afterOnly' if key not in left else 'beforeOnly' if key not in right else 'changed'
        if where == 'changed' and left[key] == right[key]:
            continue
        result[where] += 1
        if len(result['examples']) < 16:
            result['examples'].append(dict(key=key, before=left.get(key), after=right.get(key)))
    return result


def compare(before, expected_before, after, expected_after, output):
    left, right = _saved(before, expected_before), _saved(after, expected_after)
    if left['root'] == right['root'] or left['namespace'] != right['namespace']:
        fail('FIXED_IDENTITY_LINEAGE', str(right['root']), 'Expected two distinct Unity candidates in one namespace')
    if left['pins']['authoredPlan'] != right['pins']['authoredPlan']:
        fail('FIXED_IDENTITY_LINEAGE', SLOTS, 'Cross-export comparison requires the same authored slot plan')
    tables = {key: _differences(left[key], right[key]) for key in ('slots', 'containers', 'objects')}
    passed = (all(row['compared'] and not (row['beforeOnly'] or row['afterOnly'] or row['changed']) for row in tables.values())
              and all(not (p['unresolved'] or p['preservedEdits']) for p in (left, right)))
    def proof(project):
        return {k: project[k] for k in ('manifest', 'source', 'pins', 'unresolved', 'preservedEdits')}
    report = dict(schemaVersion=1, status='matched' if passed else 'partial',
                  before=proof(left), after=proof(right), counts=tables,
                  byConsumer=dict(Counter(value[1] for value in left['slots'].values())))
    out = new_output(output, [left['root'], right['root']])
    path = out / 'fixed-asset-identity-comparison.json'
    write_json(path, report)
    return dict(status=report['status'], counts=tables, report=str(path))
