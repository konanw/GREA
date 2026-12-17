"""Export original TextAsset members so a target-platform Editor can rebuild the carriers that hold them.

A target catalog whose carriers were rebuilt holds only the members routed so far. When the Player asks for more
members of such a carrier, the whole carrier is rebuilt: every member it already routes plus the new ones, each from
the bytes the source catalog recorded. The Editor step and the catalog rebinding are separate, pinned steps."""
from collections import Counter
import hashlib
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from grea.recovery.io import load, new_output, safe, sha, write_json
from grea.recovery.unity.unity_resource_replay import (
    MAX_BUNDLE, digest, ids, indexed, observed_residents, pinned, records, string)

HERE = Path(__file__).parent
ROOT = 'Assets/GreaTextCarriers'
PLAN = 'text-carriers.json'


def catalog(base, pin):
    path = safe(base / string(pin['path'], 'catalog path'))
    document = load(pinned(path, pin['sha256'], 128 * 1024**2), max_nodes=8000000)
    if document.get('schemaVersion') != 1:
        raise ValueError('Unsupported resource catalog')
    return path, document


def source_text(sources, key):
    row = sources.get(key, {})
    if (row.get('status') != 'ready' or row.get('kind') != 'asset' or row.get('sourceType') != 'TextAsset'
            or type(row.get('contentBytes')) is not int or not row.get('serializedFile') or not row.get('pathId')):
        raise ValueError('Expected an original indexed TextAsset for ' + key)
    digest(row['contentSha256'])
    digest(row['memberCarrierSha256'])
    return row


def carrier_members(target_routes, sources, bundle, added):
    """Every member the rebuilt carrier must hold: the ones the target already routes, then the added keys."""
    members = []
    for route in target_routes.values():
        if route['bundle'] != bundle:
            continue
        if route.get('status') != 'ready' or route.get('sourceType') != 'TextAsset':
            raise ValueError('The carrier holds a member that is not ready text: ' + route['key'])
        # A member bound earlier names its source key; one inspected directly in the target carrier is the
        # source member of the same key when its bytes are the same.
        source_key = (route.get('original') or {}).get('key', route['key'])
        source = sources.get(source_key, {})
        if (source.get('sourceType') != 'TextAsset'
                or (source.get('contentSha256'), source.get('contentBytes')) != (route.get('contentSha256'), route.get('contentBytes'))):
            raise ValueError('The source catalog does not hold the bytes of an already routed member: ' + route['key'])
        source_text(sources, source_key)
        members.append(dict(key=route['key'], sourceKey=source_key, address=route['asset'], added=False))
    for key in added:
        members.append(dict(key=key, sourceKey=key, address=source_text(sources, key)['asset'], added=True))
    for field in ('address', 'name'):
        values = [(m[field] if field == 'address' else sources[m['sourceKey']]['name']).casefold() for m in members]
        if len(values) != len(set(values)):
            raise ValueError('Two members of one carrier share a ' + field + ': ' + bundle)
    return members


def prepare(request, expected, output, provider_python):
    manifest = safe(request)
    spec = load(pinned(manifest, expected, 16 * 1024**2))
    if spec.get('schemaVersion') != 1:
        raise ValueError('Unsupported text carrier schema')
    build_target = string(spec['buildTarget'], 'build target')
    if not re.fullmatch('[A-Za-z][A-Za-z0-9]*', build_target):
        raise ValueError('Invalid build target')
    source_path, source = catalog(manifest.parent, spec['sourceCatalog'])
    target_path, target = catalog(manifest.parent, spec['targetCatalog'])
    sources = indexed(source['routes'], 'key', 100000)
    routes = indexed(target['routes'], 'key', 100000)
    bundles = indexed(target['bundles'], 'id', 100000)
    loaded = {b for row in records(target['closures'], 100000, 'closures') for b in ids(row['order'], 'closure member')}
    keys = ids(spec.get('keys', []), 'text key')
    traces = records(spec.get('residentTraces', []), 8, 'resident traces')
    discovery = None
    if traces:
        # Keys the target Player asked for and the source catalog routes as text; the usual closure rule applies.
        candidates = {key: row for key, row in sources.items()
                      if key not in routes and row.get('status') == 'ready' and row.get('sourceType') == 'TextAsset'}
        discovery = observed_residents(traces, manifest.parent, string(target['version'], 'target version'),
                                       candidates, set(routes) | set(keys), loaded)
        keys.extend(row['key'] for row in discovery['matched'])
    if not keys or len(keys) != len(set(keys)) or set(keys) & routes.keys():
        raise ValueError('Expected distinct text keys that the target catalog does not route yet')
    plan = []
    jobs = []
    for bundle in dict.fromkeys(source_text(sources, key)['bundle'] for key in keys):
        row = bundles.get(bundle, {})
        if row.get('status') != 'ready' or bundle not in loaded or row.get('dependencies'):
            raise ValueError('The key belongs to a carrier the target does not preload as a plain text carrier: ' + bundle)
        folder = re.sub('[^A-Za-z0-9._-]', '_', bundle)
        if any(entry['folder'].casefold() == folder.casefold() for entry in plan):
            raise ValueError('Two carriers share one input folder')
        members = []
        for member in carrier_members(routes, sources, bundle, [k for k in keys if sources[k]['bundle'] == bundle]):
            original = sources[member['sourceKey']]
            name = string(original['name'], 'text member name')
            if not re.fullmatch(r'[^/\\:*?"<>|]+', name) or name.startswith('.'):
                raise ValueError('The member name cannot be an asset file name: ' + name)
            asset = f'{ROOT}/{folder}/{name}.bytes'
            members.append(dict(member, asset=asset, name=name, sha256=original['contentSha256'], bytes=original['contentBytes']))
            jobs.append(dict(carrier=original['memberCarrierSha256'], serializedFile=original['serializedFile'],
                             pathId=original['pathId'], contentSha256=original['contentSha256'], name=name, output=asset))
        plan.append(dict(id=bundle, versionKey=row['versionKey'], folder=folder, members=members))
    carriers = {}
    for identity in dict.fromkeys(job['carrier'] for job in jobs):
        carriers[identity] = safe(source_path.parent / 'bundles' / identity)
    inputs = [manifest, source_path, target_path, *carriers.values(), *(safe(manifest.parent / t['path']) for t in traces)]
    out = new_output(output, inputs)
    try:
        with TemporaryDirectory(dir=out, prefix='.prepare-') as temporary:
            stage = Path(temporary)
            for job in jobs:
                job['output'] = str(stage / job['output'])
                Path(job['output']).parent.mkdir(parents=True, exist_ok=True)
            request_file = stage / 'export-job.json'
            write_json(request_file, dict(exportText=dict(
                carriers=[dict(path=str(path), sha256=identity) for identity, path in carriers.items()], members=jobs)))
            interpreter = Path(provider_python).absolute()
            safe(interpreter.parent)
            result = subprocess.run([str(interpreter), '-I', '-B', '-X', 'utf8', str(HERE / 'unity_resource_members.py'),
                                     str(request_file), str(stage / 'exported.json')], capture_output=True, timeout=600)
            request_file.unlink()
            if result.returncode:
                raise ValueError('UnityPy text export failed: ' + result.stderr.decode(errors='replace')[-1000:])
            (stage / 'exported.json').unlink()
            for entry in plan:
                for member in entry['members']:
                    file = stage / member['asset']
                    data = pinned(file, member['sha256'], MAX_BUNDLE)
                    if len(data) != member['bytes']:
                        raise ValueError('Exported text length differs: ' + member['key'])
                    # A stable identity per original address keeps rebuilt carriers reproducible.
                    guid = hashlib.sha256(('grea-text-carrier:' + target['version'] + '/' + member['address']).encode()).hexdigest()[:32]
                    file.with_name(file.name + '.meta').write_text('fileFormatVersion: 2\nguid: ' + guid + '\n', encoding='utf-8', newline="\n")
            editor = stage / ROOT / 'Editor'
            editor.mkdir(parents=True)
            (editor / 'GreaTextCarrierBuilder.cs').write_bytes((HERE / 'GreaTextCarrierBuilder.cs.txt').read_bytes())
            document = dict(schemaVersion=1, buildTarget=build_target, version=target['version'],
                            sourceCatalogSha256=spec['sourceCatalog']['sha256'], targetCatalogSha256=spec['targetCatalog']['sha256'],
                            sourceRequestSha256=expected, bundles=plan)
            write_json(stage / PLAN, document)
            plan_sha = sha((stage / PLAN).read_bytes())
            report = dict(status='prepared', planSha256=plan_sha, buildTarget=build_target, carriers=len(plan),
                          members=dict(Counter('added' if m['added'] else 'kept' for e in plan for m in e['members'])),
                          addedKeys=keys, editorEntry='GreaTextCarrierBuilder.Run',
                          editorEnvironment=['GREA_TEXT_CARRIER_PLAN', 'GREA_TEXT_CARRIER_OUTPUT'],
                          limitations=['The rebuilt carriers do not exist until the Editor step has run for the build target.',
                                       'Members are checked against source bytes in the Editor and again by the Player at load.'],
                          editorRun=False, playerRun=False)
            if discovery is not None:
                report['residentDiscovery'] = discovery
            write_json(stage / 'text-carriers-report.json', report)
            for item in sorted(stage.iterdir(), key=lambda path: path.name == 'text-carriers-report.json'):
                item.rename(out / item.name)
    except BaseException:
        if not any(out.iterdir()):
            out.rmdir()
        raise
    return dict(status='prepared', report=str(out / 'text-carriers-report.json'), plan=str(out / PLAN), planSha256=plan_sha,
                assets=str(out / ROOT), carriers=len(plan), addedKeys=len(keys))
