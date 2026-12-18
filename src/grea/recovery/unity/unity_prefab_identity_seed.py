"""Prepare a pinned, isolated identity baseline for the native Prefab importer."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from grea.recovery.candidate_snapshot import snapshot
from grea.recovery.io import encoded, fail, inside, load, read, sha
from grea.recovery.layout import standard
from grea.recovery.output_limits import copy_verified
from grea.recovery.pipeline.export_plan import read_import_instruction
from grea.recovery.sources.containers import fingerprint
from grea.recovery.targets.prefabs import verify_native_relationships
from grea.recovery.targets.unity_namespaces import generated_source
from grea.recovery.unity.unity_aggregate_readback import independent_prefabs
from grea.recovery.unity.unity_prefab_identity_compare import transform_identity

HELPER = 'UnityPrefabIdentitySeed.cs'
RECEIPT = 'Analysis/Readback/prefab-identity-replay.json'


def _owned_json(root, files, relative, limit=32 * 1024**2):
    entry = files.get(relative)
    if not entry:
        return None
    raw = read(inside(root, relative), max_bytes=limit)
    if len(raw) != entry['bytes'] or sha(raw) != entry['sha256']:
        fail('PREFAB_IDENTITY_SEED_DRIFT', relative, 'Owned identity evidence differs')
    return load(raw, max_nodes=4_000_000)


def _asset_source_hashes(root, files, prefab_ids):
    mapping = _owned_json(root, files, 'Analysis/Mappings/cocos-assets.json')
    ledger = _owned_json(root, files, 'Analysis/Ledger/resource-ledger.json')
    if mapping is None or ledger is None:
        return {}
    by_path = {item['path']: item['sha256'] for item in ledger['files']}
    result = {}
    for row in mapping['assets']:
        source_id = row['sourceId']
        if source_id not in prefab_ids:
            continue
        paths = row.get('sourceFiles', [])
        if not paths or any(path not in by_path for path in paths):
            continue
        if source_id in result:
            fail('PREFAB_IDENTITY_SEED_SOURCE', source_id, 'Prefab source mapping is ambiguous')
        result[source_id] = Counter(by_path[path] for path in paths)
    return result


def _indices(spec, nodes):
    result = {}
    pending = [(spec['root'], [])]
    while pending:
        source_id, indices = pending.pop()
        if source_id in result or source_id not in nodes or len(result) >= spec['nodeCount']:
            fail('PREFAB_IDENTITY_SEED_TREE', spec['sourceId'], 'Source node graph is incomplete or ambiguous')
        result[source_id] = indices
        pending.extend((child, [*indices, index]) for index, child in enumerate(nodes[source_id].get('children', [])))
    if set(result) != set(spec['nodes']) or len(result) != spec['nodeCount']:
        fail('PREFAB_IDENTITY_SEED_TREE', spec['sourceId'], 'Source node graph differs from Prefab ownership')
    return result


def _node_pairs(previous, incoming, old_nodes, new_nodes, identical_source, inherited=None):
    pairs = dict(inherited or {})
    old_ids = set(previous['nodes']).difference(pairs)
    new_ids = set(incoming['nodes']).difference(pairs.values())
    if identical_source:
        pairs.update((source_id, source_id) for source_id in sorted(old_ids.intersection(new_ids)))
    else:
        new_keys = Counter(new_nodes[source_id].get('nodeUuid') for source_id in new_ids)
        current = {new_nodes[source_id].get('nodeUuid'): source_id for source_id in new_ids}
        for source_id in sorted(old_ids):
            key = old_nodes[source_id].get('nodeUuid')
            if not isinstance(key, str) or not key or new_keys[key] != 1:
                break
            pairs[source_id] = current[key]
    if (len(pairs) != len(previous['nodes']) or len(set(pairs.values())) != len(pairs)
            or pairs.get(previous['root']) != incoming['root']):
        fail('PREFAB_IDENTITY_SEED_UNPROVEN', previous['sourceId'],
             'Every baseline node must remain, with identical source bytes or a unique persisted source node ID')
    return pairs


def _instances_by_owner(plan):
    owners = defaultdict(list)
    for row in plan.get('prefabInstances', []):
        owners[row['owner']].append(row)
    return owners


def _outer_instances(rows, source_id):
    result = {}
    for row in rows:
        if not row['outermost']:
            continue
        key = (row['template'], row['sourceInstanceFileId'])
        if not key[1] or key in result:
            fail('PREFAB_IDENTITY_SEED_UNPROVEN', source_id, 'Native instance needs a unique persisted source instance ID')
        result[key] = row
    return result


def _instance_node_pairs(previous, incoming, source_id, template_pairs):
    old_outer = _outer_instances(previous, source_id)
    new_outer = _outer_instances(incoming, source_id)
    if old_outer.keys() != new_outer.keys() or len(previous) != len(incoming):
        fail('PREFAB_IDENTITY_SEED_TOPOLOGY', source_id, 'Native instance roots or templates changed')
    result = {}
    for key, before in old_outer.items():
        template_nodes = template_pairs.get(before['template'], {})
        after = {edge['templateObject']: edge['instanceObject'] for edge in new_outer[key]['nodes']}
        old_template_nodes = {edge['templateObject'] for edge in before['nodes']}
        if old_template_nodes != template_nodes.keys() or after.keys() != set(template_nodes.values()):
            fail('PREFAB_IDENTITY_SEED_TOPOLOGY', before['root'], 'Native instance template nodes changed or are not pinned')
        for edge in before['nodes']:
            node = edge['instanceObject']
            if node in result:
                fail('PREFAB_IDENTITY_SEED_UNPROVEN', node, 'Two outer instances claim the same source node')
            result[node] = after[template_nodes[edge['templateObject']]]
    return result


def _check_mounted_identity(before, after, pairs, identical_source):
    def child_groups(row, get_node):
        return Counter((get_node(group['parent']), tuple(map(get_node, group['roots'])), tuple(map(get_node, group['nodes'])))
                       for group in row.get('mountedChildren', []))

    def components(row, get_node, field):
        return {(get_node(item['node']), item.get(field)): (item['sourceType'], item.get('nativeType'))
                for item in row.get('mountedComponents', [])}

    if child_groups(before, pairs.get) != child_groups(after, lambda node: node):
        fail('PREFAB_IDENTITY_SEED_MOUNTS', after['root'], 'Mounted child parent, order, or source identity changed')
    # Older plans did not record the original mounted component fileID. A
    # positional component ID is only evidence when the source bytes match.
    old_rows = before.get('mountedComponents', [])
    new_rows = after.get('mountedComponents', [])
    have_file_ids = all(item.get('sourceFileId') for item in (*old_rows, *new_rows))
    field = 'sourceFileId' if have_file_ids or not identical_source else 'component'
    old_components = components(before, pairs.get, field)
    new_components = components(after, lambda node: node, field)
    if (len(old_components) != len(old_rows) or len(new_components) != len(new_rows)
            or any(not node or not key for node, key in old_components.keys() | new_components.keys())
            or old_components != new_components):
        fail('PREFAB_IDENTITY_SEED_MOUNTS', after['root'], 'Mounted component source identity or native type changed')


def _linked_seed(previous, incoming, pairs, template_pairs, saved, old_prefabs, template_guids, identical_source, same_manifest):
    source_id = saved['sourceId']
    after_by_root = {row['root']: row for row in incoming}
    old_proofs = saved.get('prefabInstances') or []
    if verify_native_relationships(previous, old_prefabs, old_proofs, source_id, template_guids):
        fail('PREFAB_IDENTITY_SEED_READBACK', source_id, 'The frozen native instance correspondence is incomplete')
    proofs = {row['root']: row for row in old_proofs}
    result = []
    for before in previous:
        root = pairs[before['root']]
        after = after_by_root.get(root)
        template_nodes = template_pairs.get(before['template'], {})
        fields = ('template', 'outermost', 'sourceInstanceFileId')
        if (not after or any(before[field] != after[field] for field in fields)
                or {(pairs.get(edge['instanceObject']), template_nodes.get(edge['templateObject'])) for edge in before['nodes']}
                != {(edge['instanceObject'], edge['templateObject']) for edge in after['nodes']}):
            fail('PREFAB_IDENTITY_SEED_TOPOLOGY', root, 'Native instance node or template correspondence changed')
        _check_mounted_identity(before, after, pairs, same_manifest or (identical_source and before['outermost']))
        proof = proofs[before['root']]
        result.append(dict(root=root, templateGuid=proof['templateGuid'], templateRootFileId=proof['templateRootFileId']))
    return result


def _is_current_helper(entry, manifest):
    # The exporter puts its Editor scripts in the root namespace the manifest records, after copying the template.
    template = read(Path(__file__).resolve().parents[1] / 'targets' / HELPER)
    return entry['sha256'] == sha(generated_source(template, manifest.get('generatedCodeRootNamespace')))


def prepare(project, manifest, plan_sha, baseline, expected):
    """Resolve matched source nodes and pin only consumed bytes from a sealed native project."""
    old_root, old_manifest, old_files, old_pin = snapshot(baseline)
    seal = old_manifest.get('resourceFreeze') or {}
    if old_pin != expected or seal.get('contract') != 'grea-recovery-resource-inventory-seal/1':
        fail('PREFAB_IDENTITY_SEED_BASELINE', str(old_root), 'Exact frozen native resource baseline required')
    if (old_manifest.get('targetProfile'), old_manifest.get('namespace')) != (manifest.get('targetProfile'), manifest.get('namespace')):
        fail('PREFAB_IDENTITY_SEED_LINEAGE', str(old_root), 'Baseline target profile and namespace must match')

    current_plan_path = standard.locate(manifest, 'importPlan')
    files = {row['path']: row for row in manifest['files']}
    helper = files.get(str(Path(current_plan_path).with_name(HELPER)))
    if not helper:
        fail('PREFAB_IDENTITY_SEED_ADAPTER', str(project), 'Regenerate the candidate with the identity replay adapter')
    old_plan, old_plan_sha = read_import_instruction(old_root, old_manifest, standard.locate(old_manifest, 'importPlan'))
    new_plan, new_plan_sha = read_import_instruction(project, manifest, current_plan_path)
    if new_plan_sha != plan_sha:
        fail('PREFAB_IDENTITY_SEED_DRIFT', str(project), 'Incoming import instruction changed')
    progress = _owned_json(old_root, old_files, 'Analysis/Readback/native-progress.json', 65536)
    if (not progress or progress.get('status') not in ('completed', 'completed_partial')
            or progress.get('phase') != 'complete' or progress.get('planSha256') != old_plan_sha):
        fail('PREFAB_IDENTITY_SEED_BASELINE', str(old_root), 'Baseline native import did not complete for the pinned plan')

    old_nodes, new_nodes = [{node['sourceId']: node for node in plan['nodes']} for plan in (old_plan, new_plan)]
    new_prefabs = {row['sourceId']: row for row in new_plan['sourcePrefabs']}
    common = set(new_prefabs).intersection(row['sourceId'] for row in old_plan['sourcePrefabs'])
    if not common:
        fail('PREFAB_IDENTITY_SEED_EMPTY', str(old_root), 'Baseline and incoming plan share no source Prefabs')
    old_instances, new_instances = map(_instances_by_owner, (old_plan, new_plan))
    linked = common.intersection(old_instances.keys() | new_instances.keys())
    if linked and not _is_current_helper(helper, manifest):
        fail('PREFAB_IDENTITY_SEED_ADAPTER', str(project), 'Regenerate the candidate with the current linked Prefab adapter')
    same_manifest = old_plan.get('sourceManifestSha256') == new_plan.get('sourceManifestSha256')
    old_sources = _asset_source_hashes(old_root, old_files, common) if not same_manifest else {}
    new_sources = _asset_source_hashes(project, files, common) if not same_manifest else {}

    seeds, copies = [], []
    template_pairs, template_guids = {}, {}
    for before, saved, receipt in independent_prefabs(old_root, old_plan, old_plan_sha):
        source_id = before['sourceId']
        if source_id not in common:
            continue
        previous, incoming = old_instances[source_id], new_instances[source_id]
        prefab_type = 'Variant' if any(row['root'] == before['root'] for row in previous) else 'Regular'
        if (saved.get('nativePrefabType') != prefab_type or saved.get('savedReloaded') is not True
                or saved.get('missingScripts') != 0):
            fail('PREFAB_IDENTITY_SEED_UNSUPPORTED', source_id, 'Identity replay requires the declared saved Prefab type and no missing scripts')
        path = before['path']
        receipt_path = 'Analysis/Readback/Prefabs/' + saved['guid'] + '.json'
        for relative, digest in ((path, saved['prefabSha256']), (path + '.meta', saved['prefabMetaSha256']), (receipt_path, sha(receipt))):
            if old_files.get(relative, {}).get('sha256') != digest:
                fail('PREFAB_IDENTITY_SEED_DRIFT', relative, 'Prefab, meta or saved receipt is outside the frozen baseline')
        after = new_prefabs[source_id]
        if after['path'] in files or after['path'] + '.meta' in files:
            fail('PREFAB_IDENTITY_SEED_DESTINATION', after['path'], 'Incoming candidate already owns the target Prefab or meta')
        identical = same_manifest or source_id in old_sources and old_sources[source_id] == new_sources.get(source_id)
        inherited = _instance_node_pairs(previous, incoming, source_id, template_pairs) if source_id in linked else None
        pairs = _node_pairs(before, after, old_nodes, new_nodes, identical, inherited)
        indices = _indices(before, old_nodes)
        new_indices = _indices(after, new_nodes)
        relations = []
        if source_id in linked:
            if len(indices) != len(new_indices) or any(indices[old] != new_indices[new] for old, new in pairs.items()):
                fail('PREFAB_IDENTITY_SEED_TOPOLOGY', source_id, 'Linked Prefab hierarchy or sibling order changed')
            relations = _linked_seed(previous, incoming, pairs, template_pairs, saved, old_plan['sourcePrefabs'],
                                     template_guids, identical, same_manifest)
        transforms = {node['sourceId']: transform_identity(node) for node in saved['nodes']}
        if len(transforms) != len(saved['nodes']) or set(transforms) != set(indices) or any(value is None for value in transforms.values()):
            fail('PREFAB_IDENTITY_SEED_READBACK', source_id, 'Each old node needs one persistent native Transform identity')
        slot = len(seeds)
        seeds.append(dict(slot=slot, sourceId=source_id, path=after['path'], guid=saved['guid'],
                          prefabType=prefab_type, relations=relations,
                          prefabSha256=saved['prefabSha256'], metaSha256=saved['prefabMetaSha256'],
                          nodes=[dict(sourceId=new_id, indices=indices[old_id], transformId=transforms[old_id])
                                 for old_id, new_id in pairs.items()]))
        copies.extend((old_files[relative], f'{slot}{suffix}') for relative, suffix in ((path, '.prefab'), (path + '.meta', '.prefab.meta')))
        template_pairs[source_id], template_guids[source_id] = pairs, saved['guid']
    if len(seeds) != len(common) or fingerprint(inside(old_root, old_manifest['_manifestName'])) != old_pin:
        fail('PREFAB_IDENTITY_SEED_DRIFT', str(old_root), 'Baseline changed or did not prove the complete shared Prefab set')
    scripts = [old_files[path + '.meta'] for path, item in files.items()
               if path.startswith('Assets/') and path.endswith('.cs') and path + '.meta' not in files
               and old_files.get(path, {}).get('sha256') == item['sha256'] and path + '.meta' in old_files]
    contract = encoded(dict(schemaVersion=1, baselineManifestSha256=old_pin, importPlanSha256=plan_sha, prefabs=seeds))
    return old_root, contract, copies, scripts


def stage(seed, directory, project):
    baseline, contract, copies, scripts = seed
    directory.mkdir()
    for entry, path in copies:
        copy_verified(inside(baseline, entry['path']), directory / path, entry['sha256'], entry['bytes'])
    for entry in scripts:
        path = inside(project, entry['path'])
        if path.exists():
            fail('PREFAB_IDENTITY_SEED_DESTINATION', str(path), 'Staged script metadata path is occupied')
        copy_verified(inside(baseline, entry['path']), path, entry['sha256'], entry['bytes'])
    (directory / 'seed.json').write_bytes(contract)


def _check_replay_rows(root, proof, specs, plan_sha):
    if (not isinstance(proof, dict) or proof.get('schemaVersion') != 1 or proof.get('importPlanSha256') != plan_sha
            or not isinstance(proof.get('prefabs'), list) or not 0 < len(proof['prefabs']) <= len(specs)
            or any(re.fullmatch('[0-9a-f]{64}', str(proof.get(key))) is None
                   for key in ('baselineManifestSha256', 'seedSha256'))):
        fail('PREFAB_IDENTITY_REPLAY_INVALID', RECEIPT, 'Expected a saved receipt for the active import plan')
    result = {}
    for row in proof['prefabs']:
        source_id = row['sourceId']
        spec = specs.get(source_id)
        if spec is None or source_id in result or spec['path'] != row['path']:
            fail('PREFAB_IDENTITY_REPLAY_INVALID', source_id, 'Saved identity does not match the import instruction')
        meta = inside(root, row['path'] + '.meta')
        guid = re.findall(rb'(?m)^guid: ([0-9a-f]{32})\r?$', read(meta, max_bytes=1024**2))
        if (not guid or len(guid) != 1 or guid[0].decode() != row['guid']
                or fingerprint(inside(root, row['path'])) != row['prefabSha256']
                or fingerprint(meta) != row['metaSha256']
                or type(row['preservedNodes']) is not int or not 0 < row['preservedNodes'] <= spec['nodeCount']
                or type(row['preservedObjects']) is not int or row['preservedObjects'] < 2 * row['preservedNodes']):
            fail('PREFAB_IDENTITY_REPLAY_INVALID', source_id, 'Saved identity receipt or current Prefab bytes differ')
        result[source_id] = row
    if not result:
        fail('PREFAB_IDENTITY_REPLAY_INVALID', RECEIPT, 'Replay receipt contains no preserved Prefabs')
    return result


def replay_receipt(root, instruction, plan_sha):
    path = inside(root, RECEIPT)
    if not path.is_file():
        return {}
    proof = load(read(path, max_bytes=16 * 1024**2))
    return _check_replay_rows(root, proof, {spec['sourceId']: spec for spec in instruction.get('sourcePrefabs', [])}, plan_sha)


def verify_replay(project, contract):
    seed = load(contract)
    receipts = inside(project, RECEIPT)
    raw = read(receipts, max_bytes=16 * 1024**2)
    proof = load(raw)
    if proof.get('baselineManifestSha256') != seed['baselineManifestSha256'] or proof.get('seedSha256') != sha(contract):
        fail('PREFAB_IDENTITY_REPLAY_INVALID', RECEIPT, 'Native receipt did not consume the pinned identity baseline')
    expected = {row['sourceId']: dict(row, nodeCount=len(row['nodes'])) for row in seed['prefabs']}
    rows = _check_replay_rows(project, proof, expected, seed['importPlanSha256'])
    if rows.keys() != expected.keys() or any(row['guid'] != expected[key]['guid'] or
            row['preservedNodes'] != expected[key]['nodeCount'] for key, row in rows.items()):
        fail('PREFAB_IDENTITY_REPLAY_INVALID', RECEIPT, 'Native receipt did not preserve every seeded Prefab and node')
    return dict(baselineManifestSha256=seed['baselineManifestSha256'], receiptSha256=sha(raw),
                preservedPrefabs=len(rows), preservedNodes=sum(row['preservedNodes'] for row in rows.values()),
                preservedObjects=sum(row['preservedObjects'] for row in rows.values()))
