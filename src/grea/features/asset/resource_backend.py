"""Prepare and stage an explicit YooAsset backend without replacing business code."""
import argparse
import json
import re
from pathlib import Path

from grea.development.adoption import native_lock
from grea.kernel.io import safe, new_output, write_json, load
from grea.recovery.code.wasm.unity_method_overlay import pinned, digest
from .resource_bindings import asset_path, normalize_key, RUNTIME as BINDING_RUNTIME, ASSEMBLY as BINDING_ASSEMBLY

PACKAGE = 'com.tuyoogame.yooasset'
REVISION = '3b4cfb36cc2e81b9558ab74d65fee2cf2eac2804'
SOURCE = 'https://github.com/tuyoogame/YooAsset.git?path=Assets/YooAsset#' + REVISION
ROOT = 'Assets/Game/Scripts/Services/Resources/YooAsset/'
RUNTIME = ROOT + 'GreaYooAssetBackend.cs'
CATALOG = ROOT + 'GreaResourceLocations.cs'
ASSEMBLY = ROOT + 'Grea.YooAssetBackend.asmdef'
TARGETS = {RUNTIME, CATALOG, ASSEMBLY}


def inputs(project, manifest, expected):
    spec = load(pinned(manifest, expected))
    if spec.get('schemaVersion') != 1 or spec.get('provider') != 'yooasset-3.0.6':
        raise ValueError('Only the pinned YooAsset 3.0.6 provider is supported')
    if not isinstance(spec.get('packageName'), str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', spec['packageName']):
        raise ValueError('Invalid resource package name')
    deps = spec['dependencies']
    for name in ('manifest.json', 'packages-lock.json'):
        pinned(safe(project/'Packages'/name), deps[name])
    graph = json.loads((project/'Packages/manifest.json').read_text())
    lock = json.loads((project/'Packages/packages-lock.json').read_text())
    resolved = lock['dependencies'].get(PACKAGE, {})
    if graph['dependencies'].get(PACKAGE) != SOURCE or resolved.get('version') != SOURCE or resolved.get('hash') != REVISION or resolved.get('source') != 'git':
        raise ValueError('YooAsset package is not locked to the supported official commit')
    # The existing key normalization contract is a separate, pinned prerequisite.
    prerequisites = spec['prerequisites']
    if set(prerequisites) != {BINDING_RUNTIME, BINDING_ASSEMBLY}:
        raise ValueError('Resource binding prerequisites required')
    for asset, expected_sha in prerequisites.items():
        pinned(asset_path(project, asset, 'Assets/Game/'), expected_sha)
    if pinned(project/BINDING_RUNTIME, prerequisites[BINDING_RUNTIME]) != Path(__file__).with_name('GreaAssetBinding.cs.txt').read_bytes():
        raise ValueError('Unsupported resource key normalization implementation')
    binding_definition = json.loads((project/BINDING_ASSEMBLY).read_text())
    if binding_definition.get('name') != 'Grea.ResourceBindings':
        raise ValueError('Resource binding assembly identity differs')
    if not isinstance(spec.get('evidence'), list) or not 1 <= len(spec['evidence']) <= 64:
        raise ValueError('Source evidence required')
    for pin in spec['evidence']:
        pinned(safe(manifest.parent/pin['path']), pin['sha256'])
    rows = spec['bindings']
    revisions = spec.get('sourceRevisions', {})
    if not isinstance(revisions, dict) or not set(revisions) <= {CATALOG}:
        raise ValueError('Only explicit resource location catalog revisions are supported')
    for revision in [*revisions.values(), *([spec['collectorBefore']] if 'collectorBefore' in spec else [])]:
        if not isinstance(revision, dict) or set(revision) != {'sha256', 'metaSha256'} or any(not isinstance(v, str) or not re.fullmatch('[a-f0-9]{64}', v) for v in revision.values()):
            raise ValueError('Revision source and metadata fingerprints required')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ValueError('Bounded source-key mappings required')
    keys = set()
    for row in rows:
        key = normalize_key(row['key'])
        if key in keys:
            raise ValueError('Duplicate normalized key')
        keys.add(key)
        asset = asset_path(project, row['asset'], 'Assets/Game/Content/')
        if asset.suffix in ('.meta', '.cs', '.asmdef'):
            raise ValueError('Invalid resource target')
        pinned(asset, row['sha256'])
        meta = pinned(Path(str(asset)+'.meta'), row['metaSha256'])
        if not isinstance(row['guid'], str) or not re.fullmatch('[a-f0-9]{32}', row['guid']) or not re.search(rb'^guid: '+row['guid'].encode()+rb'\r?$', meta, re.M):
            raise ValueError('Mapped asset GUID differs')
        row['key'] = key
    return spec


def generated(spec):
    entries = ',\n'.join('                { '+json.dumps(row['key'], ensure_ascii=True)+', '+json.dumps(row['asset'], ensure_ascii=True)+' }' for row in spec['bindings'])
    catalog = '''using System.Collections.Generic;
namespace Grea.Runtime.Assets {
    public static class GreaResourceLocations {
        public const string PackageName = PACKAGE;
        public static IReadOnlyDictionary<string,string> Create() {
            return new Dictionary<string,string>(System.StringComparer.Ordinal) {
ENTRIES
            };
        }
    }
}
'''.replace('PACKAGE', json.dumps(spec['packageName'])).replace('ENTRIES', entries)
    return {RUNTIME: Path(__file__).with_name('GreaYooAssetBackend.cs.txt').read_bytes(),
            CATALOG: catalog.encode(),
            ASSEMBLY: (json.dumps(dict(name='Grea.YooAssetBackend', references=['Grea.ResourceBindings', 'YooAsset'], autoReferenced=False), indent=2)+'\n').encode()}


def prepare(args):
    project, manifest = safe(args.project), safe(args.manifest)
    spec = inputs(project, manifest, args.expected_manifest)
    files = generated(spec)
    rows = []
    for asset, data in files.items():
        path = asset_path(project, asset, ROOT)
        before = digest(path.read_bytes()) if path.exists() else None
        meta = Path(str(path)+'.meta')
        revision = spec.get('sourceRevisions', {}).get(asset)
        if before is not None and before != digest(data):
            if revision is None or before != revision['sha256']:
                raise ValueError('Backend target occupied or modified: '+asset)
        if revision is not None:
            if before is None:
                raise ValueError('Revision target is missing')
            pinned(meta, revision['metaSha256'])
        if before is None and meta.exists():
            raise ValueError('Orphan backend metadata')
        rows.append(dict(asset=asset, before=before, after=digest(data), metaBefore=digest(meta.read_bytes()) if meta.exists() else None))
    out = new_output(args.output, [project, manifest])
    for asset, data in files.items():
        path = out/'candidate'/asset
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    plan = dict(schemaVersion=1, sourceManifest=str(manifest), sourceManifestSha256=args.expected_manifest, changes=rows,
                provider=spec['provider'], packageName=spec['packageName'], bindings=spec['bindings'],
                collectorBefore=spec.get('collectorBefore'),
                semantics='Target backend adapter; no source methods recovered, no business provider switched, no hot-code installation')
    write_json(out/'resource-backend.json', plan)
    (out/'ResourceBackendWriter.cs').write_bytes(Path(__file__).with_name('ResourceBackendWriter.cs.txt').read_bytes())
    return dict(status='prepared', report=str(out/'resource-backend.json'), projectChanged=False, bindings=len(spec['bindings']), native='not_run')


def apply(args):
    project, manifest = safe(args.project), safe(args.manifest)
    native_lock(project)
    plan = load(pinned(manifest, args.expected_manifest))
    spec = inputs(project, safe(plan['sourceManifest']), plan['sourceManifestSha256'])
    files = generated(spec)
    if plan.get('schemaVersion') != 1 or plan.get('bindings') != spec['bindings'] or plan.get('packageName') != spec['packageName'] or plan.get('provider') != spec['provider'] or plan.get('collectorBefore') != spec.get('collectorBefore'):
        raise ValueError('Backend plan differs from source manifest')
    if len(plan['changes']) != len(TARGETS) or {row['asset'] for row in plan['changes']} != TARGETS:
        raise ValueError('Unexpected backend target set')
    changes = []
    for row in plan['changes']:
        path = asset_path(project, row['asset'], ROOT)
        data = pinned(safe(manifest.parent/'candidate'/row['asset']), row['after'])
        if data != files[row['asset']]:
            raise ValueError('Backend candidate differs from supported template')
        before = digest(path.read_bytes()) if path.exists() else None
        if before not in (row['before'], row['after']):
            raise ValueError('Backend target changed: '+row['asset'])
        meta = Path(str(path)+'.meta')
        if row['metaBefore'] is not None:
            pinned(meta, row['metaBefore'])
        elif before is None and meta.exists():
            raise ValueError('Orphan backend metadata')
        changes.append((path, before, data))
    out = new_output(args.output, [project, manifest])
    write_json(out/'before.json', {str(p.relative_to(project)): h for p, h, _ in changes})
    actual = []
    for path, before, data in changes:
        if (digest(path.read_bytes()) if path.exists() else None) != before:
            raise ValueError('Concurrent backend edit')
        if before != digest(data):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            actual.append(dict(operation='resource-backend-source', asset=str(path.relative_to(project)), before=before, after=digest(data)))
    result = dict(status='code_staged', changes=actual, native='not_run', sourceMethodsRecovered=0, businessProviderSwitched=False,
                  report=str(out/'resource-backend-sources.json'))
    write_json(out/'resource-backend-sources.json', result)
    return result


def commands():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    def execute(args, operation):
        result, code = development_result(args, operation=operation)
        result['actualChanges'] = result.get('data', {}).get('changes', [])
        return result, code
    for action, operation in [('prepare-resource-backend', prepare), ('apply-resource-backend', apply)]:
        parser = argparse.ArgumentParser()
        for name in ('project', 'manifest', 'expected-manifest', 'output'):
            parser.add_argument('--'+name, required=True)
        yield Command('asset', action, (), parser, dict(command='asset', action=action),
                      'Prepare or stage a pinned YooAsset source-key adapter; native validation and business wiring remain explicit.',
                      structured(lambda a, op=operation: execute(a, op)))
