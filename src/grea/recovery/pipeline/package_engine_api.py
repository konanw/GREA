"""Convert source-backed Creator engine definitions onto the game's own generated C# runtime."""
import json
import os
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from grea.host.provider_tools import node_executable
from grea.recovery.code.js import code_host_canvas, code_host_cocos24, code_host_storage
from grea.recovery.io import encoded, sha
from grea.recovery.sources.creator_component_state import SORT_QUEUE24

REPORT_PATH = 'Analysis/Code/creator-engine-api.json'
_SCRIPT = Path(__file__).parents[1] / 'sources/cocos-api-modules.cjs'


def definitions(drafts):
    candidates = defaultdict(list)
    for item in drafts:
        report = item['report']
        raw = item['files'][report['sourcePath']]
        if b'ENGINE_VERSION' not in raw or b'cc.' not in raw:
            continue
        env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
        run = subprocess.run([node_executable(), '--max-old-space-size=512', str(_SCRIPT)], input=raw,
                             env=env, capture_output=True, timeout=90)
        if run.returncode:
            continue
        data = json.loads(run.stdout)
        if data['sourceSha256'] != report['source']['sha256']:
            raise ValueError('Creator engine projection source differs from the package')
        for row in data['rows']:
            for span in [row['evidence'], *row.get('linkedSources', [])]:
                if sha(raw[span['start']:span['end']]) != span['sha256']:
                    raise ValueError('Creator engine definition source span differs')
            candidates[row['path']].append(dict(row, sourceSha256=data['sourceSha256']))
    # Multiple engine copies of different identities cannot establish the one used by this package.
    rows = {path: values[0] for path, values in candidates.items() if len(values) == 1}
    if len({r['sourceSha256'] for values in candidates.values() for r in values}) > 1:
        return [], sorted(candidates)
    unresolved = set(candidates) - set(rows)
    # Install providers before their consumers. A missing, ambiguous or cyclic dependency
    # also invalidates every class or alias that would close over it.
    remaining = sorted(rows.values(), key=lambda r: (r['kind'] in ('alias','module','function'), r['path']))
    installed = {}
    while remaining:
        ready = [r for r in remaining if all(dep in installed for dep in r['dependencies'])]
        if not ready:
            unresolved.update(r['path'] for r in remaining)
            break
        installed.update((r['path'], r) for r in ready)
        remaining = [r for r in remaining if r['path'] not in installed]
    for row in installed.values():
        if row['kind'] == 'alias':
            target = installed[row['dependencies'][0]]
            row['paths'] += [row['path'] + p[len(target['path']):] for p in target['paths'][1:]]
    return list(installed.values()), sorted(unresolved)


def compile_definitions(rows, host):
    from grea.recovery.code.js.code_drafts import prepare
    statements = [r['code'] if r['kind'] == 'module' else r['path'] + '=' + r['code'] + ';' for r in rows]
    module = 'creator-engine-bindings.js'
    text = 'define("' + module + '",function(require,module,exports){\n"use strict";\n' + '\n'.join(statements) + '\n});\nrequire("' + module + '");\n'
    with tempfile.TemporaryDirectory(prefix='grea-engine-api-') as temp:
        path = Path(temp).resolve() / module
        path.write_bytes(text.encode())
        draft = prepare(path, host_profile=code_host_cocos24.PROFILE_NAME, shared_runtime=host)
    profile = draft['report']['hostProfile']
    factory, = profile['rootFactories']
    prefix = draft['report']['draftRoot'] + '/'
    files = {'Assets/Game/Scripts/SourcePackage/Engine/' + p[len(prefix):]: data
             for p, data in draft['files'].items() if p.startswith(prefix) and p.endswith('.cs') and not p.startswith(prefix+'Support/')}
    if not files or any(b'#error ' in data for data in files.values()):
        raise ValueError('Creator engine definition could not be compiled to C#')
    # Intermediate namespaces/class identities must exist before assigning their source-defined members.
    declarations = [f'            V.DeclareHostPath({json.dumps(r["path"])});' for r in rows]
    init = '\n'.join([*declarations, '            V.CallFunction(' + profile['namespace'] + '.' +
                       factory['targetClass'] + '.Create(), V.Undefined, V.ModuleRequire("' + module +
                       '"), V.Undefined, V.Undefined);'])
    files['SourceRecovery/Code/Engine/' + module] = text.encode()
    return files, init


def install(item, drafts, host, native_paths=(), *, bind_unity_viewport=False, bind_unity_components=False):
    surface = json.loads(item['files'][item['report']['hostSurface']['path']])
    rows, ambiguous = definitions(drafts)
    sort_adapters = {r['path']: r for r in rows if r['kind'] == 'unity_sort_queue'}
    sort_queue = bind_unity_components and sort_adapters.keys() == SORT_QUEUE24.keys()
    if sort_queue:
        native_paths = set(native_paths) | sort_adapters.keys() | {'cc.SortOrder.prototype.sortOrder'}
    rows = [r for r in rows if r['kind'] != 'unity_sort_queue']
    converted = {path: r['path'] for r in rows for path in r['paths']}
    instances = {path: r['path'] for r in rows for path in r.get('instanceValues', [])}
    groups = {r['path']: {k: v for k, v in r.items() if k != 'code'} for r in rows}
    files, init = compile_definitions(rows, host) if rows else ({}, '')
    managed = set(host['boundPaths'])
    platform = set(code_host_canvas.PATHS) | set(code_host_storage.PATHS) | {'cc.sys.isBrowser','cc.sys.platform','cc.sys.os','cc.sys.isNative'}
    bind_input = bind_unity_viewport and 'cc.internal.inputManager.getTouchesByEvent' in groups
    if bind_input and 'cc.ResolutionPolicy.FIXED_WIDTH' in groups and 'cc.ResolutionPolicy.FIXED_HEIGHT' in groups:
        from .creator_runtime_module import viewport, VIEW_PATHS
        outputs, register = viewport(host)
        files.update(outputs)
        init += '\n' + register
        native_paths = set(native_paths) | VIEW_PATHS
        has_resolution = True
    else:
        has_resolution = False
    if bind_input:
        native_paths = set(native_paths) | {'cc.game.canvas'}
        platform.add('cc.sys.browserType')
    from grea.recovery.pipeline import creator_package_surface
    package_files, package_init, whole = creator_package_surface.assemble(drafts, item, host, converted, instances, managed, native_paths, platform,
        {k:v for row in rows for k,v in row.get('returnTypes', {}).items()}, native_probe=bind_unity_components)
    package_members = {r['path']: r for r in json.loads(package_files[whole['path']])['members']}
    from .creator_member_evidence import editor_probe
    if bind_unity_components:
        files.update(editor_probe(host, '24', package_files[creator_package_surface.INDEX]))
    files.update(package_files)
    init = '\n'.join(i for i in (init, package_init) if i)
    inventory = []
    table = next((g for g in surface['globals'] if g['name'] == 'cc'), {})
    for member in sorted(table.get('members', []), key=lambda m: m['path']):
        path = member['path']
        owner, _, leaf = path.rpartition('.')
        inherited = instances[owner] + '.prototype.' + leaf if owner in instances else None
        definition = converted.get(path) or converted.get(inherited)
        status = ('source_definition' if definition else 'unity_binding' if path in native_paths
                  else 'host_profile' if path in managed else 'platform_binding' if path in platform else 'requires_adapter')
        entry = dict(member, family=path.split('.')[1] if '.' in path else 'cc', conversion=status)
        linked = package_members.get(path, {})
        if status == 'requires_adapter' and linked.get('conversion') in ('source_member_projection', 'source_module_lookup'):
            entry.update({key: linked[key] for key in ('conversion', 'provider', 'factory', 'factories') if key in linked})
        if 'bindingAssessment' in linked:
            entry['bindingAssessment'] = linked['bindingAssessment']
        if definition:
            entry['definition'] = definition
            if inherited and path not in converted:
                entry['prototypeMember'] = inherited
        inventory.append(entry)
    summary = dict(path=REPORT_PATH, sourcePaths=table.get('distinctPaths', 0), inventoriedPaths=len(inventory),
                   sourceReferences=table.get('references', 0), definitions=len(rows),
                   observedByConversion=dict(sorted(Counter(r['conversion'] for r in inventory).items())))
    summary['wholePackage'] = whole
    if bind_input:
        summary['unityInputViewport'] = True
    if has_resolution:
        summary['unityDesignResolution'] = True
    if sort_queue:
        summary['unitySortQueue24'] = True
    files[REPORT_PATH] = encoded(dict(schemaVersion=1, packageSha256=item['report']['source']['sha256'], summary=summary,
        sourceDefinitions=groups, sourceNativeAdapters={path: {k: v for k, v in r.items() if k not in ('code', 'dependencies')}
            for path,r in sort_adapters.items()} if sort_queue else {}, ambiguousOrMissingDependency=ambiguous, members=inventory,
        boundary=surface['boundary']+' Conversion describes installed bindings at the exact member path; runtime coverage is measured separately.'))
    return files, init, summary
