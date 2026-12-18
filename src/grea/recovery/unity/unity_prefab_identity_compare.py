"""Compare independently saved Prefab and source-node identities, without writing either project."""
from grea.recovery.candidate_snapshot import snapshot
from grea.recovery.io import inside, load, new_output, read, sha, write_json
from grea.recovery.layout import standard
from grea.recovery.pipeline.export_plan import read_import_instruction
from grea.recovery.sources.compiled import fail
from grea.recovery.sources.containers import fingerprint
from grea.recovery.unity.unity_aggregate_readback import independent_prefabs
from grea.kernel.unity_version import UNITY_PROFILE


def transform_identity(node):
    values = [row.get('localFileId') for row in node.get('physicalComponents', [])
              if row.get('nativeType') in ('UnityEngine.Transform', 'UnityEngine.RectTransform')
              and row.get('persistent') is True and type(row.get('localFileId')) is int and row['localFileId'] != 0]
    return values[0] if len(values) == 1 else None


def compare_rows(before, after):
    common = sorted(before.keys() & after.keys())
    counts = dict(commonPrefabs=len(common), beforeOnly=len(before.keys() - after.keys()),
                  afterOnly=len(after.keys() - before.keys()), changedGuids=0, sameGuids=0,
                  comparableRoots=0, changedRootLocalIds=0, unavailableRoots=0,
                  sharedNodes=0, comparableNodeLocalIds=0, changedNodeLocalIds=0, unavailableNodeLocalIds=0)
    rows = []
    for identity in common:
        left, right = before[identity], after[identity]
        changed_guid = left['guid'] != right['guid']
        counts['changedGuids' if changed_guid else 'sameGuids'] += 1
        root_a, root_b = left['nodes'].get(left['root']), right['nodes'].get(right['root'])
        comparable_root = left['root'] == right['root'] and root_a is not None and root_b is not None
        root_changed = root_a != root_b if comparable_root else None
        counts['comparableRoots' if comparable_root else 'unavailableRoots'] += 1
        if root_changed is True:
            counts['changedRootLocalIds'] += 1
        shared = left['nodes'].keys() & right['nodes'].keys()
        comparable = [key for key in shared if left['nodes'][key] is not None and right['nodes'][key] is not None]
        changed = [key for key in comparable if left['nodes'][key] != right['nodes'][key]]
        counts['sharedNodes'] += len(shared)
        counts['comparableNodeLocalIds'] += len(comparable)
        counts['changedNodeLocalIds'] += len(changed)
        counts['unavailableNodeLocalIds'] += len(shared) - len(comparable)
        rows.append(dict(sourceId=identity, beforePath=left['path'], afterPath=right['path'],
                         beforeGuid=left['guid'], afterGuid=right['guid'], guidChanged=changed_guid,
                         rootLocalIdChanged=root_changed, sharedNodes=len(shared),
                         comparableNodeLocalIds=len(comparable), changedNodeLocalIds=len(changed)))
    return dict(counts=counts, prefabs=rows, beforeOnly=sorted(before.keys() - after.keys()),
                afterOnly=sorted(after.keys() - before.keys()))


def read_saved(project, expected_manifest):
    root, manifest, _, pin = snapshot(project)
    if pin != expected_manifest or manifest.get('targetProfile') != UNITY_PROFILE:
        fail('PREFAB_IDENTITY_INPUT', str(root), 'Exact Unity native candidate manifest required')
    plan_path = inside(root, standard.locate(manifest, 'importPlan'))
    plan, plan_pin = read_import_instruction(root, manifest, standard.locate(manifest, 'importPlan'))
    progress_path = inside(root, 'Analysis/Readback/native-progress.json')
    progress_raw = read(progress_path, max_bytes=65536)
    progress = load(progress_raw)
    if not (progress.get('status') in ('completed', 'completed_partial') and progress.get('phase') == 'complete'
            and progress.get('planSha256') == plan_pin):
        fail('PREFAB_IDENTITY_PROGRESS', str(root), 'Completed saved native readback for the same plan required')
    result = {}
    for spec, row, _ in independent_prefabs(root, plan, plan_pin):
        node_rows = row.get('nodes', [])
        node_ids = [node.get('sourceId') for node in node_rows]
        if (row.get('savedReloaded') is not True or row.get('missingScripts') != 0
                or len(node_ids) != spec.get('nodeCount') or len(set(node_ids)) != len(node_ids)
                or set(node_ids) != set(spec['nodes']) or spec['sourceId'] in result):
            fail('PREFAB_IDENTITY_SAVED', spec['sourceId'], 'Saved source nodes, scripts or identity differ')
        result[spec['sourceId']] = dict(path=spec['path'], guid=row['guid'], root=spec['root'],
                                         nodes={node['sourceId']: transform_identity(node) for node in node_rows})
    if (fingerprint(inside(root, manifest['_manifestName'])) != pin or fingerprint(plan_path) != plan_pin
            or fingerprint(progress_path) != sha(progress_raw)):
        fail('PREFAB_IDENTITY_INPUT_CHANGED', str(root), 'Manifest, plan or completion receipt changed while reading saved Prefabs')
    return root, manifest, pin, plan_pin, result


def compare(before, expected_before, after, expected_after, output):
    left_root, left_manifest, left_pin, left_plan, left = read_saved(before, expected_before)
    right_root, right_manifest, right_pin, right_plan, right = read_saved(after, expected_after)
    if (left_manifest.get('namespace'), left_manifest.get('targetProfile')) != (right_manifest.get('namespace'), right_manifest.get('targetProfile')):
        fail('PREFAB_IDENTITY_LINEAGE', str(right_root), 'Candidate namespace and target profile must match')
    result = compare_rows(left, right)
    report = dict(schemaVersion=1, scope='saved Prefab GUIDs and source-node Transform local IDs only; no reference closure or adoption',
                  beforeManifestSha256=left_pin, afterManifestSha256=right_pin,
                  beforePlanSha256=left_plan, afterPlanSha256=right_plan, **result)
    out = new_output(output, [left_root, right_root])
    write_json(out / 'prefab-identity-comparison.json', report)
    return dict(status='compared', counts=report['counts'], report=str(out / 'prefab-identity-comparison.json'),
                scope=report['scope'], adoption='not_run')
