"""Bind Creator's literal launchScene to an inspected SceneAsset and its actual node graph."""
from pathlib import Path, PurePosixPath
import re

from ..io import diagnostic, inside, load, read, sha
from ..layout import casing, standard
from .compiled import ParseError, asset_key, fail
from .engine_facts import inspect


def _settings(scripts):
    found = []
    for digest, path in sorted(scripts.items()):
        path = Path(path)
        if path.stat().st_size > 32 * 1024**2:
            continue
        raw = read(path)
        if b'_CCSettings' not in raw or b'launchScene' not in raw:
            continue
        if sha(raw) != digest:
            fail('SOURCE_CHANGED', str(path), 'Launch settings script differs from the source inventory')
        for row in inspect(path, include_settings=True)['settings']:
            url = row['data'].get('launchScene')
            if isinstance(url, str) and url:
                found.append((url, dict(scriptSha256=digest, assignmentSha256=row['sha256'],
                                        sourceBytes=row['sourceBytes'])))
    return found


def _published_settings(sources, version):
    found = []
    for digest, path in sorted(sources.items()):
        raw = read(path)
        if sha(raw) != digest:
            fail('SOURCE_CHANGED', str(path), 'Published settings differ from the source inventory')
        data = load(raw)
        if not isinstance(data, dict) or data.get('CocosEngine') != version:
            fail('SOURCE_LAUNCH_SETTINGS_VERSION', str(path), 'Published settings must match the inspected Creator version')
        url = data.get('launchScene')
        if isinstance(url, str) and url:
            found.append((url, dict(settingsSha256=digest, format='creator-published-settings')))
    return found


def _resolve_scene_entry(match, assets, config_hashes):
    source_id, index, _ = match
    entry = assets.get(source_id)
    if entry is None or entry.get('index') != index:
        return None
    seen = set()
    while entry.get('kind') == 'redirect':
        if entry['sourceId'] in seen:
            return None
        seen.add(entry['sourceId'])
        entry = assets.get(entry.get('redirectTarget'))
        if entry is None:
            return None
    bundle = entry.get('bundle')
    if entry.get('kind') != 'cc.SceneAsset' or type(entry.get('index')) is not int or bundle not in config_hashes:
        return None
    return entry['sourceId'], entry['index'], config_hashes[bundle]


def bind(plan, ir, manifest, sources, guid):
    scene_roots = {n['sourceId'] for n in ir['nodes'] if n.get('sourceType') == 'cc.Scene'}
    if not scene_roots:
        return

    def gap(code, location, message):
        plan['diagnostics'].append(diagnostic(code, location, message))

    published = ir['sourceProfile'] == 'cocos-3.4.1-bundle'
    if published:
        settings = _published_settings(sources, manifest['sourceVersion'])
    else:
        try:
            settings = _settings(sources)
        except ParseError as error:
            if error.code != 'SOURCE_ENGINE_AST_FAILED':
                raise
            gap('SOURCE_LAUNCH_SETTINGS_UNRESOLVED', '_CCSettings', error.message)
            return
    if len(settings) != 1:
        location = 'settings.json' if published else '_CCSettings'
        gap('SOURCE_LAUNCH_SETTINGS_UNRESOLVED', location,
            f'Expected one source launchScene declaration, found {len(settings)}')
        return
    url, evidence = settings[0]
    prefix = 'db://assets/'
    path = PurePosixPath(url.removeprefix(prefix))
    suffix = '.scene' if published else '.fire'
    if not url.startswith(prefix) or path.is_absolute() or '..' in path.parts or '\\' in url or path.suffix != suffix:
        gap('SOURCE_LAUNCH_URL_UNSUPPORTED', url, f'Expected a {suffix} scene URL under db://assets/')
        return
    matches = []
    config_hashes = {}
    for row in manifest['inputs']:
        name = PurePosixPath(row['path']).name if published else row['path']
        if not re.fullmatch(r'config(?:\.[\w-]+)?\.json', name):
            continue
        raw = read(inside(Path(manifest['sourceRoots'][row['bundle']]), row['path']))
        if sha(raw) != row['sha256']:
            fail('SOURCE_CHANGED', row['path'], 'Scene table differs from inspected bundle configuration')
        config = load(raw)
        if config.get('name') == row['bundle']:
            config_hashes[row['bundle']] = row['sha256']
        if url not in config.get('scenes', {}):
            continue
        index = config['scenes'][url]
        uuids = config.get('uuids', [])
        if config.get('name') != row['bundle'] or type(index) is not int or not 0 <= index < len(uuids):
            gap('SOURCE_LAUNCH_TABLE_INVALID', url, 'Scene entry has an invalid bundle or UUID table index')
            return
        matches.append((row['bundle'] + ':' + asset_key(uuids[index]), index, row['sha256']))
    if published:
        assets = {asset['sourceId']: asset for asset in manifest['assets']}
        resolved = [_resolve_scene_entry(match, assets, config_hashes) for match in matches]
        if any(entry is None for entry in resolved):
            gap('SOURCE_LAUNCH_REDIRECT_UNRESOLVED', url, 'Every declared launch entry must resolve to an inspected SceneAsset')
            return
        matches = sorted(set(resolved))
    if len(matches) != 1:
        gap('SOURCE_LAUNCH_SCENE_UNRESOLVED', url, f'Expected one matching bundle scene entry, found {len(matches)}')
        return
    owner, index, config_sha = matches[0]
    roots = [sid for sid in scene_roots if sid.partition('#')[0] == owner]
    if len(roots) != 1 or not any(a['sourceId'] == owner and a['kind'] == 'cc.SceneAsset' and a['index'] == index
                                   for a in manifest['assets']):
        gap('SOURCE_LAUNCH_SCENE_OUTSIDE_GRAPH', owner, 'The configured SceneAsset has no unique source root in this export')
        return
    nodes = {n['sourceId']: n for n in plan['nodes']}
    pending, found = [roots[0]], set()
    while pending:
        sid = pending.pop()
        if sid not in nodes or sid in found:
            gap('SOURCE_LAUNCH_GRAPH_INVALID', owner, 'Launch graph contains a missing or repeated child')
            return
        found.add(sid)
        pending.extend(nodes[sid]['children'])
    plan['launchScene'] = dict(sourceId=owner, root=roots[0], nodes=sorted(found), nodeCount=len(found),
        canvasNodes=sorted({c['node'] for c in plan['components'] if c['node'] in found and c['type'] == 'cc.Canvas'}),
        sourceUrl=url, bundleIndex=index, configSha256=config_sha, settings=evidence,
        path=standard.ROOTS['unity']['scenes']+'/Source/'+casing.safe_path(path.stem)+'.unity',
        guid=guid(plan['namespace'], 'launch-scene/'+owner))


def import_instruction(plan):
    """Project a whole-package launch scene from the same planned node and asset identities."""
    scene = plan.get('launchScene')
    if not scene:
        return None
    # Explicit specialized prefab continuations and nested native template ownership
    # use the full importer. Do not drop their contracts in a focused scene import.
    if (any(plan.get(key) for key in ('staticCompletionEnabled', 'staticAnimationBindingsEnabled',
            'staticControlBindings', 'layoutCompletion', 'bitmapMissingGlyphs', 'staticSortQueue',
            'staticRetainedAssets', 'staticSpineContinuationJson', 'staticSpineRenderingJson',
            'staticTextContinuationJson', 'staticTimeMaterialsJson', 'spriteOutlineBindingJson'))
            or any(row['owner'] == scene['sourceId'] for row in plan['prefabInstances'])):
        return None
    ids = set(scene['nodes'])
    result = dict(plan, nodes=[n for n in plan['nodes'] if n['sourceId'] in ids],
                  components=[c for c in plan['components'] if c['node'] in ids],
                  animations=[a for a in plan['animations'] if a.get('root') in ids],
                  sourcePrefabs=[], prefabInstances=[], sourceDiagnostics=[], sourceDiagnosticCount=0)
    for key, field, node in [('staticMasks', 'masks', 'node'), ('toggleBinding', 'bindings', 'nodeSourceId')]:
        if isinstance(plan.get(key), dict):
            result[key] = dict(plan[key], **{field: [r for r in plan[key][field] if r[node] in ids]})
    if result.get('staticMasks'):
        contract = result['staticMasks']
        mask_ids = {r['sourceId'] for r in contract['masks']}
        defaults = []
        for row in contract['sourceDefaults']:
            source_ids = [sid for sid in row['sourceIds'] if sid in mask_ids]
            if source_ids:
                defaults.append(dict(row, sourceIds=source_ids))
        contract['sourceDefaults'] = defaults
    material = plan.get('materialBinding')
    if material:
        components = {c['sourceId'] for c in result['components'] if c['convertible']}
        bindings = [b for b in material['spriteBindings'] if b['sourceId'] in components]
        result['materialBinding'] = dict(material, spriteBindings=bindings) if bindings else None
    def references(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, (list, dict)):
            for item in (value.values() if isinstance(value, dict) else value):
                yield from references(item)
    used = set(references([result['components'], result['animations'], (result.get('staticMasks') or {}).get('masks', [])]))
    # A gameplay prefab loaded after startup can reference any bundled bitmap
    # font. Its native font asset is built here, so retain the packaged atlases.
    used.update(references(result['bitmapFonts']))
    result['textures'] = [t for t in plan['textures'] if t['id'].removesuffix('@original') in used]
    result['assets'] = [a for a in plan['assets'] if a['id'] in used]
    return result
