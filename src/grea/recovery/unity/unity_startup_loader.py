"""Build a caller-driven Player kit from pinned source indexes and platform catalogs."""
import re

from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.io import load, new_output, safe, sha, write_json
from grea.kernel.packed_cli import packed_metadata
from grea.recovery.unity.unity_resource_replay import (
    HERE, MAX_BUNDLE, MAX_CLOSURE_BYTES, check_resident_bundles, closure, digest, ids, indexed, pinned, records, resident_keys,
    string,
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def source_indexes(base, spec, source):
    required = {'versions', 'dependencies', 'preload'}
    require(required <= set(spec) <= required | {'addresses'}, 'Expected versions, dependencies and preload indexes')
    raw = {k: pinned(safe(base / pin['path']), pin['sha256'], MAX_BUNDLE) for k, pin in spec.items()}
    version_rows = indexed(load(raw['versions'])['list'], 'path', 200000)
    deps = load(raw['dependencies'])
    require(isinstance(deps, dict), 'Expected source dependency map')
    keys = [string(r['asset'], 'preload key') for r in records(load(raw['preload'])['list'], 10000, 'preload')]
    require(keys and keys == source['requests'], 'Source preload order differs from catalog requests')
    if 'addresses' in raw:
        addresses = load(raw['addresses'])
        require(isinstance(addresses, dict), 'Expected resource address map')
        wanted = {r['key'].lower().replace('/', '_'):set() for r in source['routes'] if r['kind'] != 'scene'}
        for bundle, aliases in addresses.items():
            for alias in records(aliases, 100000, 'bundle aliases'):
                require(isinstance(alias, str), 'Invalid source resource alias')
                if alias in wanted:
                    wanted[alias].add(bundle)
        for route in source['routes']:
            if route['kind'] != 'scene':
                require(wanted[route['key'].lower().replace('/', '_')] == {route['bundle']},
                        'Missing or ambiguous source address: ' + route['key'])
    discrepancies = []
    for bundle in source['bundles']:
        name = bundle['id']
        version = version_rows.get(name + '.ab', {})
        require(type(version.get('hash')) is int and 0 <= version['hash'] <= 0xffffffff and
                str(version['hash']) == bundle['versionKey'] and
                type(version.get('size')) is int and version['size'] > 0, 'Source version mismatch: ' + name)
        require(deps.get(name, []) == bundle['dependencies'], 'Source dependency mismatch: ' + name)
        if version['size'] != bundle['bytes']:
            discrepancies.append(dict(bundle=name, indexBytes=version['size'], carrierBytes=bundle['bytes']))
    return raw, discrepancies


def catalog_input(base, pin):
    path = safe(base / pin['path'])
    raw = pinned(path, pin['sha256'], MAX_BUNDLE)
    doc = load(raw)
    require(doc.get('schemaVersion') == 1, 'Unsupported catalog schema')
    return path, raw, doc


def validate_target(source, target, original):
    string(target['version'], 'target catalog version')
    sources = indexed(source['routes'], 'key', 100000)
    routes = indexed(target['routes'], 'key', 100000)
    resident = resident_keys(target, routes)
    require(set(resident) <= set(resident_keys(source, sources)), 'Target resident route absent from source')
    # Keys the source loads after its startup: they have routes and closures like requests, but are not preloaded.
    demand = ids(target.get('onDemandRequests', []), 'on-demand request key')
    require(routes and (set(target['requests']) | set(resident) | set(demand)) == set(routes) and
            target['requests'] == [k for k in source['requests'] if k in routes], 'Target request order differs from source')
    require(len(set(demand)) == len(demand) and not set(demand) & (set(target['requests']) | set(resident)) and
            demand == [k for k in ids(source.get('onDemandRequests', []), 'on-demand request key') if k in routes],
            'Target on-demand requests differ from source')
    bundles = indexed(target['bundles'], 'id', 100000)
    orders = indexed(target['closures'], 'bundle', 100000)
    roots = {r['bundle'] for r in routes.values()}
    require(roots == orders.keys(), 'Target dependency roots differ')
    needed = set()
    visits = 0
    for name, row in orders.items():
        order = closure(name, bundles)
        visits += len(order)
        require(visits <= 1000000, 'Target dependency traversal budget exceeded')
        require(order == row['order'], 'Target closure differs: ' + name)
        needed.update(order)
    require(needed == bundles.keys(), 'Target dependency missing or unreferenced')
    check_resident_bundles(target['requests'], resident, routes, {k: v['order'] for k, v in orders.items()})
    for key, route in routes.items():
        prior = sources.get(key)
        require(prior and route['kind'] == prior['kind'] and route['status'] == 'ready' and
                prior['status'] == 'ready', 'Missing source or target route: ' + key)
        if not original:
            if prior['sourceType'] == 'TextAsset':
                require(route['sourceType'] == 'TextAsset' and digest(route['contentSha256']) == prior['contentSha256'],
                        'Rebuilt TextAsset differs: ' + key)
            elif isinstance(route.get('rebuiltFrom'), dict) and route['rebuiltFrom'].get('kind') == 'recovered-asset':
                # Rebuilt from the recovered project: the member answers the same address with the same type and
                # name. Its content was not compared with the original here; the route says so.
                require(route['sourceType'] == prior['sourceType'] and route['asset'] == prior['asset'] and
                        route['bundle'] == prior['bundle'] and route.get('name') == prior.get('name') and
                        route['rebuiltFrom'].get('comparedWithOriginal') is False,
                        'Rebuilt member type, address or name differs: ' + key)
            elif prior['sourceType'] == 'GameObject' and route.get('prefabGraph'):
                from grea.recovery.unity.unity_resource_prefab import matching_graph
                require(route['sourceType'] == 'GameObject' and route['asset'] == prior['asset'] and
                        route['bundle'] == prior['bundle'] and route.get('name') == prior.get('name') and
                        matching_graph(prior.get('prefabGraph'), route['prefabGraph']),
                        'Rebuilt prefab fields, references or Sprite contents differ: ' + key)
            else:
                require(prior['kind'] == 'scene' and route['asset'] == prior['asset'],
                        'Target translation supports pinned TextAssets and same-address scenes: ' + key)
    return bundles


def image_inputs(base, entries):
    result, payloads, inventories = [], {}, {}
    size = 0
    for key, row in indexed(entries, 'key', 256).items():
        role = row['role']
        require(role in ('assembly', 'aot-metadata'), 'Unknown image role')
        raw = pinned(safe(base / row['path']), row['sha256'], 64 * 1024**2)
        size += len(raw)
        require(size <= MAX_CLOSURE_BYTES, 'Image input byte budget exceeded')
        try:
            identity = inspect_managed(raw)
        except ValueError:
            identity = None
        packed = packed_metadata(raw) if raw.startswith(b'CODEPHPY') else None
        if identity or packed:
            require((identity or packed)['name'] == row['name'], 'Managed image identity differs: ' + key)
        data = dict(key=key, role=role, name=string(row['name'], 'image name'), sha256=row['sha256'],
                    format='managed-pe' if identity else 'opaque', bytes=len(raw))
        if identity:
            data.update(mvid=identity['moduleVersionId'], version='.'.join(map(str, identity['version'])))
        if packed:
            inventories[row['sha256']] = packed
            data.update({k:packed[k] for k in ('format', 'mvid', 'typeDefinitions', 'methodDefinitions', 'ilBodies')})
        result.append(data)
        payloads[row['sha256']] = raw
    return result, payloads, inventories


def prepare(request, expected, output):
    request = safe(request)
    base = request.parent
    spec = load(pinned(request, expected, 16 * 1024**2))
    require(spec.get('schemaVersion') == 1, 'Unsupported startup loader schema')
    source_path, _, source = catalog_input(base, spec['sourceCatalog'])
    version = string(source['version'], 'source version')
    indexes, differences = source_indexes(base, spec['indexes'], source)
    targets = indexed(spec['targets'], 'platform', 32)
    require(targets, 'Choose at least one Unity RuntimePlatform')
    validate_target(source, source, True)
    images, payloads, inventories = image_inputs(base, spec.get('images', []))
    plans, blocked_paths = [], [request, source_path.parent]
    blocked_paths += [safe(base / p['path']) for p in [*spec['indexes'].values(), *spec.get('images', [])]]
    for platform, record in targets.items():
        require(re.fullmatch(r'[A-Za-z][A-Za-z0-9]{0,63}', platform), 'Invalid Unity RuntimePlatform')
        path, raw, target = catalog_input(base, record['catalog'])
        original = record['catalog']['sha256'] == spec['sourceCatalog']['sha256']
        bundles = validate_target(source, target, original)
        blocked_paths.append(path.parent)
        require(all(b['status'] == 'ready' and type(b['bytes']) is int and 0 < b['bytes'] <= MAX_BUNDLE
                    for b in bundles.values()), 'Target has unresolved bundles')
        require(sum(b['bytes'] for b in bundles.values()) <= MAX_CLOSURE_BYTES, 'Target bundle byte budget exceeded')
        plans.append((platform, path, raw, bundles, original, len(target['requests']), target['version']))
    project = None
    if 'project' in spec:
        from grea.recovery.unity.unity_startup_project import project_inputs
        project = project_inputs(base, spec['project'])
        blocked_paths.extend([project[0], *(safe(base/r['path']) for r in project[3].values())])
    out = new_output(output, blocked_paths)
    staged = out/'StagedAssets'
    kit = staged/'StreamingAssets/GreaStartup'
    kit.mkdir(parents=True)
    platforms = []
    for platform, path, raw, bundles, original, count, target_version in plans:
        root = kit/platform
        (root/'bundles').mkdir(parents=True)
        (root/'catalog.json').write_bytes(raw)
        for b in bundles.values():
            h = digest(b['sha256'])
            data = pinned(safe(path.parent/'bundles'/h), h, MAX_BUNDLE)
            require(len(data) == b['bytes'], 'Target carrier length differs: ' + b['id'])
            (root/'bundles'/h).write_bytes(data)
        platforms.append(dict(platform=platform, catalog=sha(raw), original=original, requests=count, version=target_version))
    hashes = {}
    for name, data in indexes.items():
        hashes[name] = sha(data)
        (kit/(name + '.json')).write_bytes(data)
    if payloads:
        (kit/'images').mkdir()
        for h, data in payloads.items():
            (kit/'images'/h).write_bytes(data)
    config = dict(schemaVersion=1, version=version, indexes=hashes, targets=platforms, images=images)
    write_json(kit/'startup.json', config)
    config_hash = sha((kit/'startup.json').read_bytes())
    scripts = staged/'GreaStartup'
    scripts.mkdir()
    write_json(scripts/'Grea.Recovery.Startup.asmdef', dict(name='Grea.Recovery.Startup', autoReferenced=True))
    for name in ('GreaBundleResolver', 'GreaStartupLoader'):
        template = (HERE/(name+'.cs.txt')).read_text(encoding='utf-8')
        (scripts/(name+'.cs')).write_text(template.replace('__GREA_STARTUP_SHA256__', config_hash), encoding='utf-8', newline="\n")
    for h, inventory in inventories.items():
        write_json(out/'image-inventory'/(h + '.json'), inventory)
    staged.rename(out/'Assets')
    result = dict(status='prepared', assets=str(out/'Assets'), requestSha256=expected, configSha256=config_hash,
                  version=version, targets=platforms, sourceCarrierSizeDifferences=differences, images=images)
    if project:
        from grea.recovery.unity.unity_startup_project import attach
        result.update(attach(project, base, out/'Assets', out, expected))
    write_json(out/'startup-loader.json', result)
    return result
