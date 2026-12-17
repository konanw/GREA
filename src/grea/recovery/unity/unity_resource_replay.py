"""Freeze versioned source routes and the transitive bundle bytes needed by a Unity Player."""
import base64
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from grea.host.provider_tools import node_executable
from grea.recovery.io import load, new_output, read, safe, sha, write_json
from grea.recovery.unity.unity_schemas import layout_pins, layout_spec

HERE = Path(__file__).parent
MAX_BUNDLE = 128 * 1024**2
MAX_CLOSURE_BYTES = 1024**3
MAX_TRACE_BYTES = 8 * 1024**3
MAX_TRACE_EVENT_BYTES = 64 * 1024**2
TRACE_MARKER = b'GREA-STARTUP {'


def string(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 2048 or any(ord(c) < 32 for c in value):
        raise ValueError('Invalid ' + field)
    return value


def digest(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('Expected lowercase SHA-256')
    return value


def pinned(path, expected, limit):
    raw = read(path, max_bytes=limit)
    if sha(raw) != digest(expected):
        raise ValueError('Source bytes changed: ' + str(path))
    return raw


def records(rows, maximum, name):
    if not isinstance(rows, list) or len(rows) > maximum:
        raise ValueError('Invalid ' + name)
    return rows


def ids(values, field):
    return [string(value, field) for value in records(values, 100000, field)]


def resident_keys(spec, routes):
    keys = ids(spec.get('residentRequests', []), 'resident request key')
    if len(keys) != len(set(keys)) or set(keys).intersection(spec['requests']) or not set(keys) <= routes.keys():
        raise ValueError('Resident requests must identify distinct additional source routes')
    return keys


def startup_events(path, expected):
    """Startup events of a pinned Player log. The log is hashed as a stream; only its event lines are held."""
    hasher, total, held = hashlib.sha256(), 0, 0
    with safe(path).open('rb') as stream:
        for line in stream:
            hasher.update(line)
            total += len(line)
            if total > MAX_TRACE_BYTES:
                raise ValueError('Startup trace exceeds its byte budget')
            _, marker, payload = line.partition(TRACE_MARKER)
            if marker:
                held += len(payload)
                if held > MAX_TRACE_EVENT_BYTES:
                    raise ValueError('Startup trace events exceed their byte budget')
                yield json.loads(b'{'+payload)
    if hasher.hexdigest() != digest(expected):
        raise ValueError('Source bytes changed: ' + str(path))


def observed_residents(traces, base, version, routes, existing, loaded, locate=None):
    """Match the Player's exact missing keys to source routes in the preload closure.

    ``locate`` may supply routes for keys that have none: it receives those keys and returns the routes it proved
    plus a report of the keys it could not place."""
    seen = {}
    for trace in traces:
        events = 0
        for event in startup_events(base/trace['path'], trace['sha256']):
            if event.get('version') != version:
                raise ValueError('Startup trace version differs from the source catalog')
            events += 1
            if event.get('operation') != 'resident-load' or event.get('status') != 'unmapped-key':
                continue
            key = string(event['key'], 'observed resident request')
            read = event.get('resource') or {}
            if read.get('key') != key or read.get('status') != 'unmapped-key' or read.get('reads') != []:
                raise ValueError('Inconsistent resident lookup in startup trace')
            if key not in existing:
                seen.setdefault(key, set()).add(trace['sha256'])
        if not events:
            raise ValueError('No startup events in resident trace')
    result = dict(traces=traces)
    missing = [key for key in seen if key not in routes]
    if locate and missing:
        located, report = locate(missing)
        if set(located) - set(missing) or any(row['key'] != key for key, row in located.items()):
            raise ValueError('Located route differs from its observed key')
        routes.update(located)
        result['locatedRoutes'] = dict(report, located=len(located))
    added = {key: found for key, found in seen.items() if key in routes and routes[key]['bundle'] in loaded}
    result.update(matched=[dict(key=k, traceSha256=sorted(v)) for k,v in added.items()],
                  outsidePreload=sorted(k for k in seen if k in routes and routes[k]['bundle'] not in loaded),
                  withoutSourceRoute=sorted(k for k in seen if k not in routes))
    return result


def route_rules(spec):
    """Declared address rules: where a resident key lives inside the already preloaded bundles."""
    rules = records(spec.get('residentRouteRules', []), 16, 'resident route rules')
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {'assetTemplate'} or string(rule['assetTemplate'], 'asset template').count('{key}') != 1:
            raise ValueError('A resident route rule is one assetTemplate containing {key} once')
    return [rule['assetTemplate'] for rule in rules]


def rule_locator(templates, carriers, provider_python):
    """Place keys by their templated address in the member tables of the given carriers ({bundle: (path, sha256)})."""
    def locate(keys):
        wanted = {template.replace('{key}', key): key for key in keys for template in templates}
        if len(wanted) != len(keys) * len(templates):
            raise ValueError('Resident route rules give two keys one address')
        owners = {identity: bundle for bundle, (_, identity) in carriers.items()}
        if len(owners) != len(carriers):
            raise ValueError('Two preloaded bundles share one carrier')
        with TemporaryDirectory(prefix='grea-locate-') as temporary:
            folder = Path(temporary).resolve()  # the platform temp root may itself be a symbolic link
            job, answer = folder/'job.json', folder/'located.json'
            write_json(job, dict(locate=dict(assets=sorted(wanted),
                                             carriers=[dict(path=str(path), sha256=identity) for path, identity in carriers.values()])))
            interpreter = Path(provider_python).absolute()
            safe(interpreter.parent)
            result = subprocess.run([str(interpreter), '-I', '-B', '-X', 'utf8', str(HERE/'unity_resource_members.py'), str(job), str(answer)],
                                    capture_output=True, timeout=600)
            if result.returncode:
                raise ValueError('UnityPy member table read failed: ' + result.stderr.decode(errors='replace')[-1000:])
            found = load(read(answer, max_bytes=128 * 1024**2), max_nodes=8000000)
        places = defaultdict(list)
        for asset, identities in found['located'].items():
            places[wanted[asset]].extend((owners[identity], asset) for identity in identities)
        located = {key: dict(key=key, kind='asset', bundle=hits[0][0], asset=hits[0][1])
                   for key, hits in places.items() if len(hits) == 1}
        return located, dict(rules=templates, searchedBundles=len(carriers),
                             ambiguous=sorted(key for key, hits in places.items() if len(hits) > 1),
                             unreadableBundles=sorted(owners[identity] for identity in found['unreadable']))
    return locate


def check_resident_bundles(requests, residents, routes, orders):
    if residents:
        roots = {routes[k]['bundle'] for k in requests if k in routes}
        loaded = {bundle for root in roots for bundle in orders[root]}
        if any(routes[k]['bundle'] not in loaded for k in residents):
            raise ValueError('Resident route bundle is outside the preload closure')


def indexed(rows, field, maximum):
    result = {}
    for row in records(rows, maximum, field):
        key = string(row[field], field)
        if key in result:
            raise ValueError('Duplicate ' + field + ': ' + key)
        result[key] = row
    return result


def closure(root, bundles):
    """Postorder in source edge order. Hold every handle before resolving a member, including cycles."""
    seen, ordered = set(), []
    pending = [(root, False)]
    while pending:
        key, leaving = pending.pop()
        if leaving:
            ordered.append(key)
        elif key not in seen:
            seen.add(key)
            pending.append((key, True))
            pending.extend((dep, False) for dep in reversed(bundles.get(key, {}).get('dependencies', [])))
    return ordered


def select_bundle(row):
    version = string(row['versionKey'], 'bundle version key')
    carriers = records(row['carriers'], 128, 'bundle carriers')
    choices = defaultdict(list)
    for item in carriers:
        string(item['origin'], 'carrier origin')
        string(item['path'], 'carrier path')
        if item['versionKey'] != version or type(item['bytes']) is not int or not 0 < item['bytes'] <= MAX_BUNDLE:
            raise ValueError('Carrier version or size differs: ' + row['id'])
        choices[digest(item['sha256'])].append(item)
    selected = row.get('selectedSha256')
    if selected is not None and digest(selected) not in choices:
        raise ValueError('Selected digest absent from version: ' + row['id'])
    data = dict(id=row['id'], versionKey=version, variants=sorted(choices), dependencies=ids(row['dependencies'], 'dependency'))
    if not choices:
        return dict(data, status='missing-carrier'), None
    if len(choices) > 1 and selected is None:
        return dict(data, status='ambiguous-carrier'), None
    identity = selected or next(iter(choices))
    same = choices[identity]
    if len({v['bytes'] for v in same}) != 1:
        raise ValueError('Conflicting lengths for one digest')
    return dict(data, status='ready', sha256=identity, bytes=same[0]['bytes'],
                origins=list(dict.fromkeys(v['origin'] for v in same))), same


def host_boundaries(base, entries):
    result = []
    for entry in records(entries, 64, 'host sources'):
        path = safe(base / entry['path'])
        raw = pinned(path, entry['sha256'], 16 * 1024**2)
        hosts, services = ids(entry['hostObjects'], 'hostObjects'), ids(entry['serviceCalls'], 'serviceCalls')
        language = entry.get('sourceType', 'script')
        if language not in ('script', 'module') or max(len(hosts), len(services)) > 128:
            raise ValueError('Invalid host source selectors')
        node = node_executable()
        if not node:
            raise ValueError('Node is required to parse host sources')
        job = dict(source=base64.b64encode(raw).decode('ascii'), hostObjects=hosts, serviceCalls=services, sourceType=language)
        env = {k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
        run = subprocess.run([node, '--max-old-space-size=384', str(HERE/'resource-boundaries.cjs')],
                             input=json.dumps(job).encode(), capture_output=True, timeout=60, env=env)
        if run.returncode:
            raise ValueError('Host source parse failed: ' + path.name)
        sites = load(run.stdout)
        for site in sites:
            start, end = site['start'], site['end']
            if not 0 <= start < end <= len(raw) or sha(raw[start:end]) != site['sha256']:
                raise ValueError('Host source span differs')
        result.append(dict(source=str(path), sha256=entry['sha256'], sites=sites))
    return result


def target_text_routes(scoped, source_pin, base):
    """Verify rebuilt TextAssets by their original bytes even when target serialization has changed."""
    rebound = {k:r for k,r in scoped.items() if 'sourceKey' in r}
    if not rebound:
        return {}
    if not source_pin:
        raise ValueError('A pinned sourceTextCatalog is required for rebuilt TextAssets')
    original = load(pinned(safe(base/source_pin['path']), source_pin['sha256'], 128 * 1024**2))
    if original.get('schemaVersion') != 1:
        raise ValueError('Unsupported source resource catalog')
    routes = indexed(original['routes'], 'key', 100000)
    result = {}
    for key, target in rebound.items():
        row = routes.get(string(target['sourceKey'], 'original resource key'), {})
        if (target['kind'] != 'asset' or row.get('status') != 'ready' or row.get('sourceType') != 'TextAsset'
                or type(row.get('contentBytes')) is not int or row['contentBytes'] < 0
                or not row.get('serializedFile') or not row.get('pathId') or not row.get('memberCarrierSha256')):
            raise ValueError('Expected an original indexed TextAsset for '+key)
        result[key] = dict(status='ready', asset=target['asset'], sourceType='TextAsset',
                           name=target.get('name', row['name']), contentSha256=digest(row['contentSha256']),
                           contentBytes=row['contentBytes'], targetMemberInspection='player-required',
                           original=dict(catalogSha256=source_pin['sha256'], version=original['version'], key=row['key'],
                                         bundle=row['bundle'], memberCarrierSha256=digest(row['memberCarrierSha256']),
                                         serializedFile=row['serializedFile'], pathId=row['pathId'], asset=row['asset']))
    return result


def prepare(request, expected, output, provider_python):
    manifest = safe(request)
    spec = load(pinned(manifest, expected, 128 * 1024**2), max_nodes=8000000)
    if spec.get('schemaVersion') != 1:
        raise ValueError('Unsupported resource replay schema')
    if 'baseCatalog' in spec:
        return extend(manifest, spec, expected, output, provider_python)
    version = string(spec['version'], 'package version')
    evidence = records(spec['evidence'], 256, 'source evidence')
    if not evidence:
        raise ValueError('Source evidence required')
    for pin in evidence:
        pinned(safe(manifest.parent / pin['path']), pin['sha256'], 128 * 1024**2)
    bundles = indexed(spec['bundles'], 'id', 100000)
    routes = indexed(spec['routes'], 'key', 100000)
    requests = ids(spec['requests'], 'request key')
    if not 1 <= len(requests) <= 10000:
        raise ValueError('Expected 1..10000 ordered requests')
    inventory, selected = {}, {}
    for key, bundle in bundles.items():
        inventory[key], selected[key] = select_bundle(bundle)
    for route in routes.values():
        string(route['bundle'], 'route bundle')
        string(route['asset'], 'source member path')
        if route['kind'] not in ('asset', 'scene'):
            raise ValueError('Invalid resource kind')
        for field in ('type', 'name'):
            if field in route:
                string(route[field], field)
    residents = resident_keys(spec, routes)
    orders, visits = {}, 0
    def add_orders(keys):
        nonlocal visits
        for root in dict.fromkeys(routes[key]['bundle'] for key in keys if key in routes):
            if root not in orders:
                orders[root] = closure(root, inventory)
                visits += len(orders[root])
                if visits > 1000000:
                    raise ValueError('Resource dependency traversal budget exceeded')
    add_orders(requests)
    traces = records(spec.get('residentTraces', []), 8, 'resident traces')
    templates = route_rules(spec)
    discovery = None
    if traces:
        loaded = {b for order in orders.values() for b in order}
        locate = None
        if templates:
            carriers = {key: (safe(manifest.parent / selected[key][0]['path']), inventory[key]['sha256'])
                        for key in loaded if selected.get(key)}
            locate = rule_locator(templates, carriers, provider_python)
        discovery = observed_residents(traces, manifest.parent, version, routes, set(requests + residents), loaded, locate)
        residents.extend(row['key'] for row in discovery['matched'])
    add_orders(residents)
    scoped = {key: routes[key] for key in dict.fromkeys(requests + residents) if key in routes}
    check_resident_bundles(requests, residents, scoped, orders)
    needed = dict.fromkeys(key for order in orders.values() for key in order)
    for key in needed:
        if key not in inventory:
            inventory[key] = dict(id=key, versionKey='', status='undeclared-bundle', dependencies=[], variants=[])
    byte_budget = {row['sha256']:row['bytes'] for key in needed if (row := inventory[key])['status'] == 'ready'}
    if sum(byte_budget.values()) > MAX_CLOSURE_BYTES:
        raise ValueError('Selected bundle closure exceeds 1 GiB')
    hosts = host_boundaries(manifest.parent, spec.get('hostSources', []))
    inputs = [manifest, *(safe(manifest.parent / v['path']) for v in [*evidence, *traces, *spec.get('hostSources', [])])]
    for route in scoped.values():
        if 'inspectPrefabGraph' in route and type(route['inspectPrefabGraph']) is not bool:
            raise ValueError('inspectPrefabGraph must be a boolean')
        if route.get('inspectPrefabGraph') and (route['kind'] != 'asset' or route.get('type') != 'GameObject' or 'sourceKey' in route):
            raise ValueError('Prefab inspection requires a directly indexed GameObject')
        if 'textureCaches' in route:
            if not route.get('inspectPrefabGraph'):
                raise ValueError('Texture caches require prefab inspection')
            for key, pin in indexed(route['textureCaches'], 'key', 4096).items():
                path = safe(manifest.parent / pin['path'])
                if path.name != key + '.txt' or pin.get('format') not in ('astc', 'dds'):
                    raise ValueError('Texture cache selector differs from its payload')
                pinned(path, pin['sha256'], MAX_BUNDLE)
                pin['path'] = str(path)
                inputs.append(path)
    source_pin = spec.get('sourceTextCatalog')
    bound_text = target_text_routes(scoped, source_pin, manifest.parent)
    if source_pin:
        inputs.append(safe(manifest.parent/source_pin['path']))
    layouts = layout_spec(spec['il2cppLayouts'], manifest.parent) if 'il2cppLayouts' in spec else None
    if layouts:
        inputs.extend(safe(pin['path']) for pin in layout_pins(layouts))
    # Only a selected version/identity may supply the bytes. Equal-hash mirrors are interchangeable.
    sources = {}
    for key in needed:
        if selected.get(key):
            paths = [safe(manifest.parent / v['path']) for v in selected[key]]
            inputs.extend(paths)
            sources[key] = next((p for p in paths if p.is_file()), None)
            if sources[key] is None:
                inventory[key]['status'] = 'carrier-unavailable'
    out = new_output(output, inputs)
    try:
        with TemporaryDirectory(dir=out, prefix='.prepare-') as temporary:
            stage = Path(temporary)
            catalog_sha = write_kit(stage, scoped, orders, needed, sources, inventory, layouts, bound_text, hosts,
                                    version, expected, evidence, len(bundles), len(routes), requests, residents, provider_python, discovery)
            # Publish the completion receipt after every referenced file.
            for item in sorted(stage.iterdir(), key=lambda path: path.name == 'resource-replay.json'):
                item.rename(out/item.name)
    except BaseException:
        if not any(out.iterdir()):
            out.rmdir()
        raise
    return dict(report=str(out/'resource-replay.json'), catalog=str(out/'StreamingAssets/GreaResourceReplay/catalog.json'),
                catalogSha256=catalog_sha, status='prepared', requests=len(requests), scopedBundles=len(needed))


def compile_routes(out, payloads, scoped, orders, inventory, include_layout, bound_text, provider_python):
    """Inspect each scoped route in its staged carrier and return the catalog rows and the native types seen."""
    groups = defaultdict(list)
    for row in scoped.values():
        if row['key'] in bound_text:
            continue
        scope = [inventory[k]['sha256'] for k in orders[row['bundle']] if inventory[k]['status'] == 'ready']
        for carrier in scope:
            groups.setdefault(carrier, [])
        if inventory[row['bundle']]['status'] == 'ready':
            groups[inventory[row['bundle']]['sha256']].append(dict(row, carrierScope=scope))
    members, native_types = {}, set()
    if groups:
        job = out/'member-job.json'
        write_json(job, [dict(path=str(payloads/key), sha256=key, routes=group, includeLayout=include_layout) for key, group in groups.items()])
        interpreter = Path(provider_python).absolute()
        safe(interpreter.parent)
        result = subprocess.run([str(interpreter), '-I', '-B', '-X', 'utf8', str(HERE/'unity_resource_members.py'),
                                 str(job), str(out/'members.json')], capture_output=True, timeout=600)
        job.unlink()
        if result.returncode:
            raise ValueError('UnityPy resource directory read failed: ' + result.stderr.decode(errors='replace')[-1000:])
        inspected = load(read(out/'members.json', max_bytes=128 * 1024**2), max_nodes=8000000)
        members = inspected['members']
        native_types.update(inspected['nativeTypes'])
        if set(members) != {r['key'] for g in groups.values() for r in g}:
            raise ValueError('Incomplete resource member inspection')
    members.update(bound_text)
    if bound_text:
        native_types.add('TextAsset')
    compiled = []
    for key, row in scoped.items():
        member = members.get(key, dict(status='bundle-unavailable'))
        compiled.append(dict(key=key, bundle=row['bundle'], kind=row['kind'], **member))
    return compiled, native_types


def extend(manifest, spec, expected, output, provider_python):
    """Add routes to an already prepared catalog without touching its bundles or existing routes.

    The base catalog supplies the version, the ordered requests, every bundle (bytes beside it in ``bundles/``) and the
    preload closures. New resident routes are declared, or located by ``residentRouteRules`` for the keys that
    ``residentTraces`` report as unmapped; each must lie in the preload closure and is inspected like any other.
    ``requests`` appends preload requests: their routes are declared, and ``bundles`` supplies the carriers of the
    bundles of their closures that the base catalog does not hold yet. ``onDemandRequests`` adds keys the same way
    without making them preload requests: the source loads them after its startup, so the catalog keeps the original
    preload list and names these keys separately for the loader to open on demand."""
    if 'textCarriers' in spec:
        return rebind_text_carriers(manifest, spec, expected, output)
    if 'assetCarriers' in spec:
        return rebind_asset_carriers(manifest, spec, expected, output, provider_python)
    unsupported = sorted(set(spec) & {'sourceTextCatalog', 'il2cppLayouts', 'hostSources'})
    if unsupported:
        raise ValueError('A catalog extension takes these from its base catalog or does not support them: ' + ', '.join(unsupported))
    pin = spec['baseCatalog']
    base_path = safe(manifest.parent / string(pin['path'], 'base catalog path'))
    base = load(pinned(base_path, pin['sha256'], 128 * 1024**2), max_nodes=8000000)
    version = string(spec['version'], 'package version')
    if base.get('schemaVersion') != 1 or base.get('version') != version:
        raise ValueError('Base catalog schema or version differs')
    evidence = records(spec.get('evidence', []), 256, 'source evidence')
    for item in evidence:
        pinned(safe(manifest.parent / item['path']), item['sha256'], 128 * 1024**2)
    inventory = indexed(base['bundles'], 'id', 100000)
    existing = indexed(base['routes'], 'key', 100000)
    requests = ids(base['requests'], 'request key')
    prior = ids(base.get('residentRequests', []), 'resident request key')
    orders = {row['bundle']: ids(row['order'], 'closure member') for row in records(base['closures'], 100000, 'closures')}
    # Closures that only on-demand keys root are opened when asked, not by the preload.
    later = {existing[key]['bundle'] for key in base.get('onDemandRequests', []) if key in existing}
    later -= {route['bundle'] for key, route in existing.items() if key not in base.get('onDemandRequests', [])}
    loaded = {bundle for root, order in orders.items() if root not in later for bundle in order}
    carriers = {}
    for key in loaded:
        row = inventory.get(key, {})
        if row.get('status') == 'ready':
            carriers[key] = (safe(base_path.parent / 'bundles' / digest(row['sha256'])), row['sha256'])
    # Bundles the appended requests bring with them; a bundle the base catalog already holds is not replaced.
    added_bundles, added_files = [], {}
    for row in records(spec.get('bundles', []), 4096, 'bundles'):
        data, chosen = select_bundle(row)
        if data['id'] in inventory or data['id'] in added_files or data['status'] != 'ready':
            raise ValueError('An added bundle is already in the base catalog or has no single ready carrier: ' + string(row['id'], 'bundle id'))
        added_bundles.append(data)
        added_files[data['id']] = safe(manifest.parent / chosen[0]['path'])
        inventory[data['id']] = data
    appended = ids(spec.get('requests', []), 'request key')
    demanded = ids(spec.get('onDemandRequests', []), 'on-demand request key')
    deferred = ids(base.get('onDemandRequests', []), 'on-demand request key')
    added = [*appended, *demanded]
    if len(added) != len(set(added)) or set(added) & (set(requests) | set(prior) | set(deferred)) or added_bundles and not added:
        raise ValueError('Appended requests are distinct new keys, and bundles are added only with them')
    routes = indexed(spec.get('routes', []), 'key', 100000)
    for route in routes.values():
        string(route['bundle'], 'route bundle')
        string(route['asset'], 'source member path')
        if route['kind'] != 'asset' or 'sourceKey' in route or 'inspectPrefabGraph' in route:
            raise ValueError('A catalog extension adds plain asset routes')
    if routes.keys() & existing.keys():
        raise ValueError('Extension route already in the base catalog')
    residents = ids(spec.get('residentRequests', []), 'resident request key')
    if len(residents) != len(set(residents)) or not set(residents) <= routes.keys() or set(residents) & set(added):
        raise ValueError('Resident requests must identify distinct additional source routes')
    if not set(added) <= routes.keys():
        raise ValueError('An appended request needs its declared route')
    # Only preload requests make their bundles resident; a key loaded on demand opens its closure when asked.
    reached = set(loaded)
    for key in added:
        order = closure(routes[key]['bundle'], inventory)
        if any(inventory.get(bundle, {}).get('status') != 'ready' for bundle in order):
            raise ValueError('The closure of an appended request names a bundle without a ready carrier: ' + key)
        orders[routes[key]['bundle']] = order
        reached.update(order)
        if key in appended:
            loaded.update(order)
    if set(added_files) - reached:
        raise ValueError('An added bundle is outside the closures of the appended requests')
    traces = records(spec.get('residentTraces', []), 8, 'resident traces')
    templates = route_rules(spec)
    discovery = None
    if traces:
        locate = rule_locator(templates, carriers, provider_python) if templates else None
        discovery = observed_residents(traces, manifest.parent, version, routes, set(existing) | set(residents), loaded, locate)
        residents.extend(row['key'] for row in discovery['matched'])
    if not residents and not added:
        raise ValueError('The extension adds no route')
    scoped = {key: routes[key] for key in [*added, *residents]}
    for key, route in scoped.items():
        if key not in demanded and route['bundle'] not in loaded:
            raise ValueError('Resident route bundle is outside the preload closure')
        if route['bundle'] not in orders:
            orders[route['bundle']] = closure(route['bundle'], inventory)
    inputs = [manifest, base_path, *(path for path, _ in carriers.values()), *added_files.values(),
              *(safe(manifest.parent / v['path']) for v in [*evidence, *traces])]
    out = new_output(output, inputs)
    try:
        with TemporaryDirectory(dir=out, prefix='.prepare-') as temporary:
            stage = Path(temporary)
            kit = stage/'StreamingAssets'/'GreaResourceReplay'
            payloads = kit/'bundles'
            payloads.mkdir(parents=True)
            for key, row in inventory.items():
                if row.get('status') != 'ready':
                    continue
                source = added_files.get(key) or safe(base_path.parent / 'bundles' / digest(row['sha256']))
                data = pinned(source, row['sha256'], MAX_BUNDLE)
                if len(data) != row['bytes']:
                    raise ValueError('Base bundle length changed: ' + key)
                (payloads / row['sha256']).write_bytes(data)
            compiled, _ = compile_routes(stage, payloads, scoped, orders, inventory, False, {}, provider_python)
            for row in compiled:
                row.pop('fieldTree', None)
            catalog = dict(schemaVersion=1, sourceRequestSha256=expected, version=version, requests=requests + appended,
                           bundles=base['bundles'] + added_bundles, routes=base['routes'] + compiled,
                           closures=[dict(bundle=k, order=v) for k,v in orders.items()], residentRequests=prior + residents)
            if deferred or demanded:
                catalog['onDemandRequests'] = deferred + demanded
            write_json(kit/'catalog.json', catalog)
            catalog_sha = sha((kit/'catalog.json').read_bytes())
            report = dict(status='prepared', version=version, sourceRequestSha256=expected, evidence=evidence,
                          baseCatalogSha256=pin['sha256'], catalogSha256=catalog_sha, requests=len(requests),
                          baseRoutes=len(existing), addedRoutes=len(compiled), addedResidents=residents,
                          addedRequests=appended, addedBundles=[row['id'] for row in added_bundles],
                          **(dict(addedOnDemandRequests=demanded) if demanded else {}),
                          members=dict(Counter(r['status'] for r in compiled)), stagedPayloads=len(list(payloads.iterdir())),
                          limitations=['Existing bundles, requests and routes are the base catalog\'s; only the added routes were inspected.',
                                       'Script declarations and the Editor linker are not regenerated'
                                       + (' for the added bundles.' if added_bundles else ': the bundle set is unchanged.')],
                          playerRun=False)
            if discovery is not None:
                report['residentDiscovery'] = discovery
            write_json(stage/'resource-replay.json', report)
            for item in sorted(stage.iterdir(), key=lambda path: path.name == 'resource-replay.json'):
                item.rename(out/item.name)
    except BaseException:
        if not any(out.iterdir()):
            out.rmdir()
        raise
    return dict(report=str(out/'resource-replay.json'), catalog=str(out/'StreamingAssets/GreaResourceReplay/catalog.json'),
                catalogSha256=catalog_sha, status='prepared', requests=len(requests), scopedBundles=len(inventory),
                addedRoutes=len(compiled))


def rebind_text_carriers(manifest, spec, expected, output):
    """Swap rebuilt text carriers into a target catalog and bind every member to its original bytes.

    ``textCarriers`` pins the plan of prepare-unity-text-carriers and the Editor's build result. Each rebuilt carrier
    replaces the base carrier of the same bundle; its already routed members must keep their content digest, and the
    added members become resident routes. The Player verifies each member's bytes at load."""
    unsupported = sorted(set(spec) & {'bundles', 'requests', 'routes', 'residentRequests', 'residentTraces',
                                      'residentRouteRules', 'il2cppLayouts', 'hostSources'})
    if unsupported:
        raise ValueError('A text carrier rebinding is fully described by its plan; remove: ' + ', '.join(unsupported))
    pin, source_pin = spec['baseCatalog'], spec['sourceTextCatalog']
    base_path = safe(manifest.parent / string(pin['path'], 'base catalog path'))
    base = load(pinned(base_path, pin['sha256'], 128 * 1024**2), max_nodes=8000000)
    version = string(spec['version'], 'package version')
    if base.get('schemaVersion') != 1 or base.get('version') != version:
        raise ValueError('Base catalog schema or version differs')
    plan_path = safe(manifest.parent / string(spec['textCarriers']['plan']['path'], 'plan path'))
    built_path = safe(manifest.parent / string(spec['textCarriers']['built']['path'], 'build result path'))
    plan = load(pinned(plan_path, spec['textCarriers']['plan']['sha256'], 16 * 1024**2))
    built = load(pinned(built_path, spec['textCarriers']['built']['sha256'], 16 * 1024**2))
    if (plan.get('schemaVersion') != 1 or plan.get('version') != version or plan.get('targetCatalogSha256') != pin['sha256']
            or plan.get('sourceCatalogSha256') != source_pin['sha256']):
        raise ValueError('The text carrier plan was made for other catalogs')
    if (built.get('schemaVersion') != 1 or built.get('planSha256') != spec['textCarriers']['plan']['sha256']
            or built.get('buildTarget') != plan.get('buildTarget')):
        raise ValueError('The build result belongs to another plan or build target')
    planned = indexed(plan['bundles'], 'id', 4096)
    results = indexed(built['bundles'], 'id', 4096)
    if planned.keys() != results.keys() or not planned:
        raise ValueError('Planned and built carriers differ')
    inventory = indexed(base['bundles'], 'id', 100000)
    existing = indexed(base['routes'], 'key', 100000)
    targets, added, files = {}, [], {}
    for bundle, entry in planned.items():
        row = inventory.get(bundle, {})
        if row.get('status') != 'ready' or row.get('dependencies') or row['versionKey'] != entry['versionKey']:
            raise ValueError('The base catalog has no plain ready carrier for ' + bundle)
        members = indexed(entry['members'], 'key', 100000)
        kept = {key for key, member in members.items() if not member['added']}
        if kept != {key for key, route in existing.items() if route['bundle'] == bundle} or (members.keys() - kept) & existing.keys():
            raise ValueError('The plan does not cover the members the base catalog routes in ' + bundle)
        for key, member in members.items():
            targets[key] = dict(key=key, sourceKey=string(member['sourceKey'], 'original resource key'), kind='asset', bundle=bundle,
                                asset=string(member['address'], 'member address'), name=string(member['name'], 'member name'))
            if member['added']:
                added.append(key)
        result = results[bundle]
        file = safe(built_path.parent / string(result['file'], 'carrier file'))
        if type(result['bytes']) is not int or not 0 < result['bytes'] <= MAX_BUNDLE:
            raise ValueError('Invalid rebuilt carrier size: ' + bundle)
        files[bundle] = file
        inventory[bundle] = dict(id=bundle, versionKey=row['versionKey'], variants=[digest(result['sha256'])], dependencies=[],
                                 status='ready', sha256=result['sha256'], bytes=result['bytes'],
                                 origins=['text-carrier:' + string(plan['buildTarget'], 'build target')])
    bound = target_text_routes(targets, source_pin, manifest.parent)
    for bundle, entry in planned.items():
        for member in entry['members']:
            row = bound[member['key']]
            if (row['contentSha256'], row['contentBytes']) != (member['sha256'], member['bytes']):
                raise ValueError('Planned member differs from the source catalog: ' + member['key'])
            previous = existing.get(member['key'])
            if previous and (previous.get('contentSha256'), previous.get('contentBytes')) != (row['contentSha256'], row['contentBytes']):
                raise ValueError('Previously verified member changed: ' + member['key'])
    compiled = {key: dict(key=key, bundle=targets[key]['bundle'], kind='asset', **row) for key, row in bound.items()}
    routes = [compiled.get(row['key'], row) for row in base['routes']] + [compiled[key] for key in added]
    sources = {key: (files[key] if key in files else safe(base_path.parent / 'bundles' / digest(row['sha256'])))
               for key, row in inventory.items() if row.get('status') == 'ready'}
    out = new_output(output, [manifest, base_path, plan_path, built_path, safe(manifest.parent / source_pin['path']), *sources.values()])
    try:
        with TemporaryDirectory(dir=out, prefix='.prepare-') as temporary:
            stage = Path(temporary)
            kit = stage/'StreamingAssets'/'GreaResourceReplay'
            payloads = kit/'bundles'
            payloads.mkdir(parents=True)
            for key, source in sources.items():
                row = inventory[key]
                data = pinned(source, row['sha256'], MAX_BUNDLE)
                if len(data) != row['bytes']:
                    raise ValueError('Carrier length changed: ' + key)
                (payloads / row['sha256']).write_bytes(data)
            catalog = dict(schemaVersion=1, sourceRequestSha256=expected, version=version, requests=ids(base['requests'], 'request key'),
                           bundles=[inventory[row['id']] for row in base['bundles']], routes=routes, closures=base['closures'],
                           residentRequests=ids(base.get('residentRequests', []), 'resident request key') + added)
            if base.get('onDemandRequests'):
                catalog['onDemandRequests'] = ids(base['onDemandRequests'], 'on-demand request key')
            write_json(kit/'catalog.json', catalog)
            catalog_sha = sha((kit/'catalog.json').read_bytes())
            write_json(stage/'resource-replay.json', dict(
                status='prepared', version=version, sourceRequestSha256=expected, baseCatalogSha256=pin['sha256'],
                sourceTextCatalogSha256=source_pin['sha256'], planSha256=spec['textCarriers']['plan']['sha256'],
                builtSha256=spec['textCarriers']['built']['sha256'], catalogSha256=catalog_sha, buildTarget=plan['buildTarget'],
                rebuiltCarriers=sorted(planned), reboundMembers=len(bound) - len(added), addedResidents=added,
                rebuiltTextMembersAwaitingPlayer=len(bound), stagedPayloads=len(list(payloads.iterdir())), playerRun=False))
            for item in sorted(stage.iterdir(), key=lambda path: path.name == 'resource-replay.json'):
                item.rename(out/item.name)
    except BaseException:
        if not any(out.iterdir()):
            out.rmdir()
        raise
    return dict(report=str(out/'resource-replay.json'), catalog=str(out/'StreamingAssets/GreaResourceReplay/catalog.json'),
                catalogSha256=catalog_sha, status='prepared', requests=len(catalog['requests']), scopedBundles=len(inventory),
                addedRoutes=len(added))


def rebind_asset_carriers(manifest, spec, expected, output, provider_python):
    """Add carriers rebuilt from recovered assets to a target catalog, with the routes of their original keys.

    ``assetCarriers`` pins the plan of prepare-unity-asset-carriers and the Editor's build result. Every planned
    bundle becomes (or replaces) a ready bundle of the catalog, and each planned key is inspected in its rebuilt
    carrier like any other route. A bundle that the base catalog routes other members from is not replaced."""
    unsupported = sorted(set(spec) & {'bundles', 'requests', 'routes', 'residentRequests', 'residentTraces',
                                      'residentRouteRules', 'il2cppLayouts', 'hostSources', 'sourceTextCatalog'})
    if unsupported:
        raise ValueError('An asset carrier rebinding is fully described by its plan; remove: ' + ', '.join(unsupported))
    pin, source_pin = spec['baseCatalog'], spec['sourceCatalog']
    original_catalog = load(pinned(safe(manifest.parent / string(source_pin['path'], 'source catalog path')), source_pin['sha256'],
                         128 * 1024**2), max_nodes=8000000)
    originals = indexed(original_catalog['routes'], 'key', 100000)
    base_path = safe(manifest.parent / string(pin['path'], 'base catalog path'))
    base = load(pinned(base_path, pin['sha256'], 128 * 1024**2), max_nodes=8000000)
    version = string(spec['version'], 'package version')
    if base.get('schemaVersion') != 1 or base.get('version') != version:
        raise ValueError('Base catalog schema or version differs')
    plan_path = safe(manifest.parent / string(spec['assetCarriers']['plan']['path'], 'plan path'))
    built_path = safe(manifest.parent / string(spec['assetCarriers']['built']['path'], 'build result path'))
    plan = load(pinned(plan_path, spec['assetCarriers']['plan']['sha256'], 64 * 1024**2), max_nodes=2000000)
    built = load(pinned(built_path, spec['assetCarriers']['built']['sha256'], 16 * 1024**2))
    if (plan.get('schemaVersion') != 1 or plan.get('version') != version or plan.get('targetCatalogSha256') != pin['sha256']
            or plan.get('sourceCatalogSha256') != source_pin['sha256'] or original_catalog.get('version') != version):
        raise ValueError('The asset carrier plan was made for other catalogs')
    if (built.get('schemaVersion') != 1 or built.get('planSha256') != spec['assetCarriers']['plan']['sha256']
            or built.get('buildTarget') != plan.get('buildTarget')):
        raise ValueError('The build result belongs to another plan or build target')
    planned = indexed(plan['bundles'], 'id', 4096)
    results = indexed(built['bundles'], 'id', 4096)
    if planned.keys() != results.keys() or not planned:
        raise ValueError('Planned and built carriers differ')
    inventory = indexed(base['bundles'], 'id', 100000)
    existing = indexed(base['routes'], 'key', 100000)
    origin = 'asset-carrier:' + string(plan['buildTarget'], 'build target')
    files, scoped, provenance = {}, {}, {}
    for bundle, entry in planned.items():
        previous = inventory.get(bundle)
        if previous and any(route['bundle'] == bundle for route in existing.values()) and origin not in previous.get('origins', []):
            raise ValueError('The base catalog routes members from another carrier of ' + bundle)
        result = results[bundle]
        if type(result['bytes']) is not int or not 0 < result['bytes'] <= MAX_BUNDLE:
            raise ValueError('Invalid rebuilt carrier size: ' + bundle)
        dependencies = ids(entry['dependencies'], 'dependency')
        if not set(dependencies) <= planned.keys() or {d.casefold() for d in ids(result.get('dependencies', []), 'built dependency')} - {
                d.casefold() for d in dependencies}:
            raise ValueError('The rebuilt carrier depends on a bundle outside its plan: ' + bundle)
        files[bundle] = safe(built_path.parent / string(result['file'], 'carrier file'))
        inventory[bundle] = dict(id=bundle, versionKey=string(entry['versionKey'], 'bundle version key'),
                                 variants=[digest(result['sha256'])], dependencies=dependencies, status='ready',
                                 sha256=result['sha256'], bytes=result['bytes'], origins=[origin])
        for member in records(entry['members'], 100000, 'members'):
            if not member['key']:
                continue
            if member['key'] in existing or member['key'] in scoped:
                raise ValueError('The planned key is already routed: ' + member['key'])
            original = originals.get(member['key'], {})
            if (original.get('status') != 'ready' or original.get('kind') != 'asset' or original['bundle'] != bundle
                    or (original['asset'], original.get('name'), original.get('sourceType')) != (
                        member['address'], member['name'], member['type'])):
                raise ValueError('The planned member differs from its original route: ' + member['key'])
            scoped[member['key']] = dict(key=member['key'], kind='asset', bundle=bundle,
                                         asset=string(member['address'], 'member address'),
                                         name=string(member['name'], 'member name'), type=string(member['type'], 'member type'))
            provenance[member['key']] = dict(kind='recovered-asset', guid=string(member['guid'], 'asset GUID'),
                                             asset=string(member['recoveredAsset'], 'recovered asset'),
                                             planSha256=spec['assetCarriers']['plan']['sha256'], comparedWithOriginal=False)
    if not scoped:
        raise ValueError('The plan routes no key')
    orders = {row['bundle']: ids(row['order'], 'closure member') for row in records(base['closures'], 100000, 'closures')}
    for bundle in {route['bundle'] for route in scoped.values()}:
        orders[bundle] = closure(bundle, inventory)
    # A replaced dependency keeps its edges, so the closures of the routes already there stay as they are.
    sources = {key: (files[key] if key in files else safe(base_path.parent / 'bundles' / digest(row['sha256'])))
               for key, row in inventory.items() if row.get('status') == 'ready'}
    out = new_output(output, [manifest, base_path, plan_path, built_path, safe(manifest.parent / source_pin['path']), *sources.values()])
    try:
        with TemporaryDirectory(dir=out, prefix='.prepare-') as temporary:
            stage = Path(temporary)
            kit = stage/'StreamingAssets'/'GreaResourceReplay'
            payloads = kit/'bundles'
            payloads.mkdir(parents=True)
            for key, source in sources.items():
                row = inventory[key]
                data = pinned(source, row['sha256'], MAX_BUNDLE)
                if len(data) != row['bytes']:
                    raise ValueError('Carrier length changed: ' + key)
                (payloads / row['sha256']).write_bytes(data)
            compiled, _ = compile_routes(stage, payloads, scoped, orders, inventory, False, {}, provider_python)
            for row in compiled:
                row.pop('fieldTree', None)
                row['rebuiltFrom'] = provenance[row['key']]
            unready = [row['key'] + ': ' + row['status'] for row in compiled if row['status'] != 'ready']
            if unready:
                raise ValueError('A rebuilt member is not readable in its carrier: ' + '; '.join(unready[:8]))
            # A key keeps the role it has in the source catalog: a preload request in source order, or a resident lookup.
            routed = set(existing) | set(scoped)
            preloaded = set(ids(original_catalog['requests'], 'request key'))
            requests = [key for key in ids(original_catalog['requests'], 'request key') if key in routed]
            if [key for key in requests if key in existing] != ids(base['requests'], 'request key'):
                raise ValueError('The base catalog does not keep the source request order')
            deferred = ids(original_catalog.get('onDemandRequests', []), 'on-demand request key')
            demanded = [key for key in deferred if key in routed]
            if [key for key in demanded if key in existing] != ids(base.get('onDemandRequests', []), 'on-demand request key'):
                raise ValueError('The base catalog does not keep the source on-demand order')
            residents = (ids(base.get('residentRequests', []), 'resident request key')
                         + [k for k in scoped if k not in preloaded and k not in deferred])
            added = [row['id'] for row in plan['bundles'] if row['id'] not in indexed(base['bundles'], 'id', 100000)]
            catalog = dict(schemaVersion=1, sourceRequestSha256=expected, version=version, requests=requests,
                           bundles=[inventory[row['id']] for row in base['bundles']] + [inventory[key] for key in added],
                           routes=base['routes'] + compiled, closures=[dict(bundle=k, order=v) for k, v in orders.items()],
                           residentRequests=residents)
            if demanded:
                catalog['onDemandRequests'] = demanded
            write_json(kit/'catalog.json', catalog)
            catalog_sha = sha((kit/'catalog.json').read_bytes())
            write_json(stage/'resource-replay.json', dict(
                status='prepared', version=version, sourceRequestSha256=expected, baseCatalogSha256=pin['sha256'],
                planSha256=spec['assetCarriers']['plan']['sha256'], builtSha256=spec['assetCarriers']['built']['sha256'],
                catalogSha256=catalog_sha, buildTarget=plan['buildTarget'], rebuiltCarriers=sorted(planned),
                replacedCarriers=sorted(set(planned) - set(added)), addedRoutes=list(scoped),
                addedResidents=[k for k in scoped if k not in preloaded and k not in deferred], sourceCatalogSha256=source_pin['sha256'],
                **(dict(addedOnDemandRequests=[k for k in demanded if k in scoped]) if any(k in scoped for k in demanded) else {}),
                members=dict(Counter(r['sourceType'] for r in compiled)), stagedPayloads=len(list(payloads.iterdir())),
                limitations=['Rebuilt members were read back by address, type and name; their content was not compared with the original members.'],
                playerRun=False))
            for item in sorted(stage.iterdir(), key=lambda path: path.name == 'resource-replay.json'):
                item.rename(out/item.name)
    except BaseException:
        if not any(out.iterdir()):
            out.rmdir()
        raise
    return dict(report=str(out/'resource-replay.json'), catalog=str(out/'StreamingAssets/GreaResourceReplay/catalog.json'),
                catalogSha256=catalog_sha, status='prepared', requests=len(catalog['requests']), scopedBundles=len(inventory),
                addedRoutes=len(compiled))


def write_kit(out, scoped, orders, needed, sources, inventory, layouts, bound_text, hosts,
              version, expected, evidence, declared_bundles, declared_routes, requests, residents, provider_python, discovery=None):
    kit = out/'StreamingAssets'/'GreaResourceReplay'
    payloads = kit/'bundles'
    payloads.mkdir(parents=True)
    for key, source in sources.items():
        if source is None:
            continue
        row = inventory[key]
        data = pinned(source, row['sha256'], MAX_BUNDLE)
        if len(data) != row['bytes']:
            raise ValueError('Source bundle length changed: ' + key)
        target = payloads / row['sha256']
        if not target.exists():
            target.write_bytes(data)
    compiled, native_types = compile_routes(out, payloads, scoped, orders, inventory, bool(layouts), bound_text, provider_python)
    from grea.recovery.unity.unity_resource_scripts import declarations
    scripts = declarations(compiled, layouts, out)
    for row in compiled:
        row.pop('fieldTree', None)
    catalog = dict(schemaVersion=1, sourceRequestSha256=expected, version=version, requests=requests,
                   bundles=[inventory[k] for k in needed], routes=compiled,
                   closures=[dict(bundle=k, order=v) for k,v in orders.items()])
    if residents:
        catalog['residentRequests'] = residents
    write_json(kit/'catalog.json', catalog)
    catalog_sha = sha((kit/'catalog.json').read_bytes())
    editor = out/'Editor'
    editor.mkdir()
    template = (HERE/'GreaResourceLinker.cs.txt').read_text(encoding='utf-8')
    if not all(re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', name) for name in native_types):
        raise ValueError('Invalid native class name')
    (editor/'GreaResourceLinker.cs').write_text(template.replace('SOURCE_NATIVE_TYPES', ', '.join(map(json.dumps, sorted(native_types)))), encoding='utf-8', newline="\n")
    for name in ('GreaBundleResolver', 'GreaResourceReplay'):
        (out/(name+'.cs')).write_bytes((HERE/(name+'.cs.txt')).read_bytes())
    images = [dict(key=r['key'], bundle=r['bundle'], versionKey=inventory[r['bundle']]['versionKey'],
                   carrierSha256=inventory[r['bundle']]['sha256'], memberCarrierSha256=r['memberCarrierSha256'], asset=r['asset'], pathId=r['pathId'],
                   contentSha256=r['contentSha256'], **r['codeImage']) for r in compiled if r.get('codeImage')]
    write_json(out/'boundaries.json', dict(managedImages=images, hostSources=hosts, sourceCodeExecuted=False))
    disagreements = [row for row in inventory.values() if len(row['variants']) > 1]
    unavailable = [row for row in inventory.values() if row['status'] != 'ready']
    report = dict(status='prepared', version=version, sourceRequestSha256=expected, evidence=evidence,
                  catalogSha256=catalog_sha, declaredBundles=declared_bundles, declaredRoutes=declared_routes,
                  requests=len(requests), scopedBundles=len(needed), stagedPayloads=len(list(payloads.iterdir())),
                  catalogStatuses=dict(Counter(row['status'] for row in inventory.values())),
                  conflicts=disagreements, unavailable=unavailable, members=dict(Counter(r['status'] for r in compiled)),
                  rebuiltTextMembersAwaitingPlayer=len(bound_text), scriptDeclarations=scripts, managedImages=len(images), hostSites=sum(len(h['sites']) for h in hosts), playerRun=False)
    if discovery is not None:
        report['residentDiscovery'] = discovery
    write_json(out/'resource-replay.json', report)
    return catalog_sha
