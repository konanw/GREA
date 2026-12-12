"""Project-wide Agent handoff. A fresh runtime tree has explicit input kinds."""
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from grea.host.provider_tools import node_executable
from grea.recovery.io import inside, new_output, read, safe, sha, stage_manifest, write_json

CONTENT = {'Images': {'.png', '.jpg', '.jpeg'}, 'Audio': {'.wav', '.ogg', '.mp3'},
           'Fonts': {'.otf', '.ttf'}, 'Config': {'.json'}}
UNITY_TYPES = {'cc.Node': 'UnityEngine.Transform', 'cc.Prefab': 'UnityEngine.GameObject',
               'cc.SpriteFrame': 'UnityEngine.Sprite', 'cc.AudioClip': 'UnityEngine.AudioClip',
               'cc.Texture2D': 'UnityEngine.Texture2D', 'cc.AnimationClip': 'UnityEngine.AnimationClip'}
IDENT = re.compile(r'[A-Za-z_][A-Za-z_0-9]*\Z')


def copy_verified(source, dest, item):
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with source.open('rb') as incoming, dest.open('xb') as outgoing:
        for chunk in iter(lambda: incoming.read(1024 * 1024), b''):
            digest.update(chunk)
            outgoing.write(chunk)
    if dest.stat().st_size != item['bytes'] or digest.hexdigest() != item['sha256']:
        raise ValueError('File differs from the frozen export: ' + item['path'])


def title(value):
    name = ''.join(word[0].upper() + word[1:] for word in re.findall('[A-Za-z0-9]+', value))
    return '_' + name if name[:1].isdigit() else name


def source_index(evidence, *, extract_views=True):
    catalog = evidence / 'Analysis/Code'
    rows = json.loads((catalog / 'code-index.json').read_bytes())['modules']
    regions = [r for r in rows if r.get('entryType') == 'module_candidate']
    if len({row['sourceId'] for row in regions}) != len(regions):
        raise ValueError('Duplicate registration region identity')
    spans = defaultdict(list)
    for r in regions:
        p = r['source_bytes']
        spans[r['sourceFile']].append((p['start'], p['end'], r['sourceId']))
    for entries in spans.values():
        entries.sort()
    records, sources = [], {}
    summary = json.loads((catalog / 'package-csharp-drafts.json').read_bytes())
    source_hashes = set()
    if summary.get('sourceFiles', len(summary['sources'])) != len(summary['sources']):
        raise ValueError('Source inventory count differs')
    for item in summary['sources']:
        identity = item['source']['sha256']
        if identity in source_hashes:
            raise ValueError('Duplicate frozen source: ' + identity)
        source_hashes.add(identity)
        report = json.loads(inside(evidence, item['reportPath']).read_bytes())
        raw = inside(evidence, report['sourcePath']).read_bytes()
        if sha(raw) != item['source']['sha256'] or report.get('coverageUnknown'):
            raise ValueError('Incomplete or changed source: ' + report['sourcePath'])
        for member in item['sourceMembers']:
            if member in sources:
                raise ValueError('Duplicate source member: ' + member)
            sources[member] = raw
        ranges = sorted({s for member in item['sourceMembers'] for s in spans[member]})
        starts = [p[0] for p in ranges]
        unique = set()
        for row in report['functions']:
            extent = row['sourceBytes']
            start, end = extent['start'], extent['end']
            if not 0 <= start < end <= len(raw) or sha(raw[start:end]) != row['sourceSha256']:
                raise ValueError('Function extent differs: ' + row['methodId'])
            if row['methodId'] in unique:
                raise ValueError('Duplicate function: ' + row['methodId'])
            unique.add(row['methodId'])
            at = bisect_right(starts, start) - 1
            region = ranges[at][2] if at >= 0 and end <= ranges[at][1] else None
            target = row.get('targetPath')
            if not target or not inside(evidence, target).is_file():
                raise ValueError('Missing function draft: ' + str(target))
            records.append(dict(source=item['source']['sha256'], id=row['methodId'], name=row['sourceName'],
                                bytes=[start, end], sha256=row['sourceSha256'], region=region, draft=target,
                                marker=row.get('targetLocationMarker')))
        coverage = item['coverage']
        if report.get('coverage', coverage) != coverage:
            raise ValueError('Source report and summary coverage differ: ' + report['sourcePath'])
        if 'indexedMethodsInSource' in coverage:
            indexed = sum(r.get('kind') == 'indexed_method' for r in report['functions'])
            if (indexed != coverage['indexedMethodFunctionsEmitted'] or
                    indexed + coverage.get('indexedMethodsExcluded', 0) != coverage['indexedMethodsInSource']):
                raise ValueError('Indexed source method coverage differs: ' + report['sourcePath'])
        if len(unique) != coverage['functionsMapped']:
            raise ValueError('Function count differs: ' + report['sourcePath'])
    requests = []
    for r in regions:
        p = r['source_bytes']
        source = sources[r['sourceFile']][p['start']:p['end']]
        if sha(source) != r['sha256']:
            raise ValueError('Registration extent differs: ' + r['sourceId'])
        if extract_views:
            requests.append(dict(id=r['sourceId'], source=source.decode('utf-8')))
    if not extract_views:
        return regions, [], records, summary
    script = Path(__file__).parents[2] / 'sources/unity-view-bindings.cjs'
    env = {k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    output = subprocess.run([node_executable(), str(script)], input=json.dumps(requests),
                            text=True, capture_output=True, check=True, timeout=240, env=env)
    extracted = json.loads(output.stdout)
    if [row['id'] for row in extracted] != [r['sourceId'] for r in regions]:
        raise ValueError('Registration scan did not cover the requested regions')
    return regions, extracted, records, summary


def native_method(source, fields):
    """Only operations on the live component or explicitly typed node slots."""
    expression = source.get('write') or source.get('read') or ''
    path = expression.split('.')
    if path[:1] != ['this'] or len(path) not in (2, 3):
        return None
    slot = path[1]
    if len(path) == 2 and source.get('read') and slot in fields:
        return fields[slot], 'return this.@' + slot + ';'
    if len(path) == 3 and path[2] == 'active':
        if slot == 'node' and slot not in fields:
            receiver = 'gameObject'
        elif fields.get(slot) == 'UnityEngine.Transform':
            receiver = 'this.@' + slot + '.gameObject'
        else:
            return None
        if 'write' in source:
            return 'void', receiver + '.SetActive(' + str(source['value']).lower() + ');'
        return 'bool', 'return ' + receiver + '.activeSelf;'
    return None


def write_views(project, regions, extracted):
    results = []
    destinations = set()
    for row, contract in zip(regions, extracted):
        name = title(row['name']) + 'ViewBindings'
        module = [title(piece) for piece in row['codeModule'].split('/')]
        if not all(IDENT.fullmatch(piece) for piece in [name, *module]):
            raise ValueError('Invalid mapped module or type: ' + row['sourceId'])
        path = 'Assets/Game/Scripts/Presentation/' + '/'.join(module) + '/' + name + '.cs'
        if path.casefold() in destinations:
            name += '_' + sha(row['sourceId'].encode())[:10]
            path = str(Path(path).with_name(name + '.cs'))
        fields = {}
        counts = Counter(field['name'] for field in contract['fields'])
        for field in contract['fields']:
            key = field['name']
            original = field['type'] or ''
            native = UNITY_TYPES.get(original.removesuffix('[]'))
            if native and IDENT.fullmatch(key) and counts[key] == 1 and key != name:
                fields[key] = native + ('[]' if original.endswith('[]') else '')
        methods = {}
        for behavior in contract['behaviors']:
            key = behavior['name']
            # Public calls are explicit. Unity lifecycle callbacks need full component adoption.
            mapped = 'Apply' + title(key)
            if not IDENT.fullmatch(mapped) or mapped in (*fields, name):
                continue
            method = native_method(behavior, fields)
            if method:
                methods[mapped] = (method, key) if mapped not in methods else None
        methods = {k:v for k,v in methods.items() if v}
        receipt = dict(id=row['sourceId'], name=row['name'], module=row['codeModule'],
                       sourcePath=row['sourceEvidence'], sourceSha256=row['sha256'],
                       serializedFields=fields, declaredFields=contract['fields'],
                       methods={k:v[1] for k,v in methods.items()}, target=None,
                       sceneBinding='pending', parseError=contract.get('parseError'))
        if fields or methods:
            destinations.add(path.casefold())
            namespace = 'Game.Presentation.' + '.'.join(module)
            lines = ['using UnityEngine;', '', 'namespace ' + namespace, '{',
                     '    public sealed class ' + name + ' : MonoBehaviour', '    {']
            for key, kind in fields.items():
                lines.append('        [SerializeField] private ' + kind + ' @' + key + ';')
            for mapped, ((returns, statement), _) in methods.items():
                lines.extend(['', '        public ' + returns + ' ' + mapped + '()', '        {',
                              '            ' + statement, '        }'])
            file = inside(project, path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('\n'.join([*lines, '    }', '}', '']), encoding='utf-8', newline="\n")
            identity = sha(('unity-view-bindings/1:' + row['sourceId']).encode())[:32]
            file.with_suffix('.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + identity + '\n', newline="\n")
            receipt['target'] = path
        results.append(receipt)
    return results


def export(candidate, expected, output, purpose, *, runtime_project=None):
    purpose = purpose.strip()
    if not purpose:
        raise ValueError('An export verification objective is required')
    candidate, destination = safe(candidate), safe(output)
    if sha(read(candidate / 'manifest.json', max_bytes=128*1024*1024)) != expected:
        raise ValueError('Frozen project manifest SHA256 differs')
    manifest = stage_manifest(candidate)
    if not manifest.get('targetProfile','').startswith('unity-') or not manifest.get('codeDrafts'):
        raise ValueError('A complete Unity package export with source drafts is required')
    if destination.exists() or destination.is_relative_to(candidate) or candidate.is_relative_to(destination):
        raise ValueError('Use a fresh output outside the pinned input')
    if runtime_project is not None:
        runtime_project = safe(runtime_project)
        if destination == runtime_project or destination.is_relative_to(runtime_project) or runtime_project.is_relative_to(destination):
            raise ValueError('Runtime input and export directory overlap')
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Publish only after every selected input and function has been checked.
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        root = new_output(Path(staging) / 'export')
        evidence, project = root / 'AgentSource', root / 'Unity'
        content = Counter()
        files = {item['path']: item for item in manifest['files']}
        if len(files) != len(manifest['files']):
            raise ValueError('Duplicate file in the frozen export manifest')
        native_assets = {}
        for rel in files:
            parts = Path(rel).parts
            if len(parts) >= 5 and parts[:3] == ('Assets', 'Game', 'Content'):
                kind = parts[3]
                if Path(rel).suffix.lower() in CONTENT.get(kind, set()):
                    native_assets[rel] = kind
        version = 'ProjectSettings/ProjectVersion.txt'
        if version not in files:
            raise ValueError('Missing Unity project version')
        for rel, item in files.items():
            source = inside(candidate, rel)
            asset = rel.removesuffix('.meta')
            native = runtime_project is None and (asset in native_assets or rel == version)
            dest = project if native else evidence
            copy_verified(source, inside(dest, rel), item)
            if rel in native_assets:
                content[native_assets[rel]] += 1
        copy_verified(candidate / 'manifest.json', evidence / 'manifest.json',
                      dict(path='manifest.json', bytes=(candidate / 'manifest.json').stat().st_size, sha256=expected))
        regions, extracted, records, summary = source_index(evidence, extract_views=runtime_project is None)
        write_json(evidence / 'functions.json', records)
        if runtime_project is not None:
            from .playable_project import copy_project
            details = copy_project(runtime_project, project, evidence)
            details.update(mode='adopted_runtime', runtimeStartup='enabled_build_scenes')
        else:
            write_json(project / 'Packages/manifest.json', {'dependencies': {
                'com.unity.modules.audio':'1.0.0', 'com.unity.modules.animation':'1.0.0'}})
            views = write_views(project, regions, extracted)
            write_json(evidence / 'components.json', views)
            details = dict(mode='native_scaffold', nativeViewTypes=sum(bool(v['target']) for v in views),
                           serializedFields=sum(len(v['serializedFields']) for v in views),
                           nativeMethodBodies=sum(len(v['methods']) for v in views),
                           passiveAssets=dict(content), runtimeStartup='pending_native_implementation')
        binding_path = evidence / 'Analysis/Code/component-code-bindings.json'
        bindings = json.loads(binding_path.read_bytes()) if binding_path.is_file() else {}
        has_inventory = bindings.get('inventoryAvailable') is not False
        binding_counts = dict(sourceScope=bindings.get('scope'), sourceComponents=bindings.get('componentCount'),
                              exactSourceBindings=len(bindings['bindings']) if has_inventory and 'bindings' in bindings else None,
                              unmatchedSourceBindings=len(bindings['unmatched']) if has_inventory and 'unmatched' in bindings else None)
        result = dict(schemaVersion=1, status='partial', candidateSha256=expected,
                      exportDirectory=str(destination), unityProject=str(destination / 'Unity'),
                      agentSource=str(destination / 'AgentSource'), verificationPurpose=purpose,
                      accountedInputFiles=len(files), sources=len(summary['sources']), functions=len(records),
                      registrations=len(regions), outsideRegistration=sum(r['region'] is None for r in records),
                      sourceBindingInventory=binding_counts, runtimeCallersVerified=None, nativeAdoption='not_verified',
                      businessValidation='not_run', compilation='not_run', **details)
        write_json(root / 'refactor-export.json', result)
        if destination.exists():
            raise ValueError('Output was created concurrently')
        root.rename(destination)
    return dict(result, report=str(destination / 'refactor-export.json'))
