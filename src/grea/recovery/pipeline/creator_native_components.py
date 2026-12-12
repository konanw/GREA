"""Rank original scene/prefab attachments that resolve to official Creator SDK component identities."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from grea.recovery.prefab.prefab_completeness import PREFAB_KINDS, serialized_records
from grea.recovery.sources.creator_versions import BASELINES

INDEX = 'Analysis/Code/Creator/native-component-usage.json'
CATALOGS = {v: Path(__file__).parents[1] / 'sources' / ('creator' + v.replace('.', '') + '-components.json')
            for v in BASELINES.values()}


def inventory(manifest):
    profile = manifest.get('sourceProfile', '')
    if not profile.startswith('cocos-'):
        return None
    baseline = manifest.get('conversionBaseline') or BASELINES.get(profile.split('-')[1].split('.')[0])
    if baseline not in CATALOGS:
        return None
    catalog = json.loads(CATALOGS[baseline].read_bytes())
    classes = {key: cls for cls in catalog['classes'] for key in (cls['name'], *cls.get('aliases', ()))}
    counts, source_types, diagnostics = Counter(), Counter(), Counter()
    resource_counts = defaultdict(Counter)
    seen = set()
    graph_counts = Counter()

    def diagnose(code, identity, message):
        diagnostics[code] += 1

    for asset in manifest['assets']:
        kind = asset.get('kind')
        if kind not in PREFAB_KINDS:
            continue
        if asset['sourceId'] in seen:
            diagnostics['DUPLICATE_SOURCE_ASSET_ID'] += 1
            continue
        seen.add(asset['sourceId'])
        graph_counts[kind] += 1
        _, components = serialized_records([asset], diagnose)
        used = set()
        for component in components:
            source_type = component['sourceType']
            key = source_type if isinstance(source_type, str) else None
            source_types[key] += 1
            if key in classes:
                name = classes[key]['name']
                counts[name] += 1
                used.add(name)
        for name in used:
            resource_counts[name][kind] += 1

    ranked = []
    for rank, name in enumerate(sorted(counts, key=lambda name: (-counts[name], name)), 1):
        resources = resource_counts[name]
        ranked.append(dict(rank=rank, type=name, parent=classes[name]['parent'], instances=counts[name],
                           sourceAssets=sum(resources.values()), prefabs=resources['cc.Prefab'],
                           scenes=resources['cc.SceneAsset']))
    return dict(schemaVersion=1, baseline=baseline, sdkVersion=catalog['sdkVersion'],
                sdkPreviewSha256=catalog['previewSha256'], sourceProfile=profile,
                scope='Serialized attachments of SDK-registered components in decoded source Prefabs and Scenes.',
                prefabs=graph_counts['cc.Prefab'], scenes=graph_counts['cc.SceneAsset'],
                sourceTypes=len(source_types), sourceInstances=sum(source_types.values()),
                sdkComponentTypes=len(ranked), sdkComponentInstances=sum(counts.values()),
                diagnostics=dict(sorted(diagnostics.items())), components=ranked)
