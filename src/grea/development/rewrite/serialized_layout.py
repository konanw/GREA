"""Compare asset-bound script and managed-data identities using Roslyn source symbols."""
import json
import re
import subprocess
import time
from collections import Counter, defaultdict
from importlib.resources import files
from pathlib import Path

from grea.kernel.errors import fail

from . import lifecycle, workspace
from .serialized_types import ASSET_SUFFIXES, TYPE
from .source_inventory import guid, source_roots, source_tree, walk

HELPER = 'GreaRewriteSerializedLayout.cs'
CONTRACT = 'grea-rewrite-serialized-layout/1'
ASSETS = {suffix.lower() for suffix in ASSET_SUFFIXES} | {'.mask', '.preset', '.spriteatlas', '.mixer', '.lighting'}
SCRIPT = re.compile(rb'^[ \t]*m_Script:[ \t]*\{([^}\r\n]*)\}', re.M)
ASSET_GUID = re.compile(rb'\bguid:[ \t]*([0-9a-fA-F]{32})\b')
FILE_ID = re.compile(rb'\bfileID:[ \t]*(-?\d+)\b')


def asset_references(root):
    scripts, managed = Counter(), Counter()
    yaml_files = binary_files = 0
    for top in ('Assets', 'Packages'):
        for path in walk(root / top):
            if path.suffix.lower() not in ASSETS:
                continue
            with path.open('rb') as stream:
                if not stream.readline(512).removeprefix(b'\xef\xbb\xbf').startswith(b'%YAML'):
                    binary_files += 1
                    continue
                data = stream.read()
            yaml_files += 1
            for entry in SCRIPT.finditer(data):
                identifier = FILE_ID.search(entry[1])
                reference = ASSET_GUID.search(entry[1])
                if identifier and identifier[1] != b'0' and reference:
                    scripts[reference[1].decode('ascii').lower()] += 1
            for match in TYPE.finditer(data):
                cls, ns, asm = (g.decode('utf-8').strip() for g in match.groups())
                if cls and asm:
                    name = (ns + '.' if ns else '') + cls.replace('/', '+')
                    managed[asm, name] += 1
    return scripts, managed, dict(yamlFiles=yaml_files, binaryFiles=binary_files, scriptReferences=sum(scripts.values()),
                                  scriptGuids=len(scripts), managedReferences=sum(managed.values()), managedTypes=len(managed))


def _request(tree, script_guids, managed, wanted, unity_managed, references, defines):
    root, scripts, definitions, resolve = tree
    sources, metas, paths_by_guid = defaultdict(list), {}, defaultdict(list)
    for path, assembly in scripts:
        rel = path.relative_to(root).as_posix()
        sources[assembly].append(rel)
        if value := guid(path):
            metas[rel] = value
            paths_by_guid[value].append(rel)
    config_path = root / 'GreaRewrite/compile.json'
    config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.is_file() else {}
    managed_folder = unity_managed or config.get('unityManaged')
    engine = sorted(Path(managed_folder).glob('UnityEngine*.dll')) if managed_folder else []
    plugins = [p for folder in source_roots(root) for p in walk(folder) if p.suffix == '.dll']
    external = [Path(p) for p in (*references, *config.get('references', []))]
    library = sorted((root / 'Library/ScriptAssemblies').glob('*.dll'))
    dlls = {}
    for dll in (*engine, *external, *plugins, *library):
        if dll.stem not in sources and dll.is_file():
            dlls.setdefault(dll.stem, dll.resolve())
    # An asmref must have an available source owner for analysis. Package-cache-only owners
    # are reported through unresolved project references instead of being read from outside the source tree.
    dangling = sorted(n for n in sources if n.startswith('GUID:'))
    if dangling:
        raise ValueError(f'Unresolved .asmref assembly owners in {root}: {", ".join(dangling)}')
    named_refs = {resolve(ref) for data in definitions.values() for ref in data.get('references', [])}
    engine_dlls = {p.stem for p in engine} | {n for n in dlls if n.startswith('UnityEngine.') and n.endswith('Module')}
    assemblies = []
    for name, paths in sorted(sources.items()):
        data = definitions.get(name)
        if data is None:
            projects = {n for n in definitions if definitions[n].get('autoReferenced', True)}
            if name in ('Assembly-CSharp', 'Assembly-CSharp-Editor'):
                projects.add('Assembly-CSharp-firstpass')
            if name == 'Assembly-CSharp-Editor':
                projects.update(('Assembly-CSharp', 'Assembly-CSharp-Editor-firstpass'))
            dll_names = set(dlls)
            engine_enabled = True
        else:
            projects = {resolve(r) for r in data.get('references', [])}
            precompiled = {Path(n).stem for n in data.get('precompiledReferences', [])}
            dll_names = projects | precompiled
            if not data.get('overrideReferences'):
                dll_names |= set(dlls) - named_refs
            engine_enabled = not data.get('noEngineReferences')
        if engine_enabled:
            dll_names |= engine_dlls
        else:
            dll_names -= engine_dlls
        assemblies.append(dict(name=name, files=paths, projects=sorted((projects & sources.keys()) - {name}),
                               references=[str(dlls[n]) for n in sorted(dll_names & dlls.keys())],
                               defines=sorted(set(config.get('defines', [])) | set(defines)),
                               stubUnity=engine_enabled and 'UnityEngine.CoreModule' not in dll_names))
    roots = {p for value in script_guids for p in paths_by_guid.get(value, [])}
    # Prefer the baseline's exact metadata identities even if a candidate no longer qualifies as serializable.
    wanted = [dict(name=t['metadataName'], assembly=t['assembly']) for t in wanted]
    wanted += [dict(name=n, assembly=a, managedRoot=True) for a, n in sorted(managed)]
    request = dict(root=str(root), assemblies=assemblies, metas=metas, scripts=sorted(roots), wanted=wanted)
    duplicates = {g: paths_by_guid[g] for g in script_guids if len(paths_by_guid.get(g, ())) > 1}
    return request, dict(mappedScriptGuids=len(set(script_guids) & paths_by_guid.keys()), duplicateScriptGuids=duplicates,
                         usesUnityStubs=any(a['stubUnity'] for a in assemblies)), set(paths_by_guid)


def _run(chain, helper, root, request):
    input_path, output_path = root / 'input.json', root / 'output.json'
    input_path.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8', newline="\n")
    started = time.monotonic()
    done = subprocess.run([chain['dotnet'], str(helper), str(input_path), str(output_path)],
                          cwd=root, text=True, capture_output=True)
    if done.returncode != 0:
        fail('REWRITE_LAYOUT_HELPER', request['root'], (done.stderr or done.stdout)[-4000:])
    result = json.loads(output_path.read_text(encoding='utf-8'))
    result['analysisSeconds'] = round(time.monotonic() - started, 3)
    return result


def _key(row):
    return row['assembly'], row['metadataName']


def _field_map(row):
    grouped = defaultdict(list)
    for field in row['fields']:
        grouped[field['name']].append(field)
    # Unity normally disallows hiding a serialized field. Preserve all declared fields in
    # a preexisting collision so the comparison cannot accidentally overwrite one.
    return {(name, f['declaringType'] if len(group) > 1 else ''): f
            for name, group in grouped.items() for f in group}


def _field_diffs(old, new):
    before, after = _field_map(old), _field_map(new)
    removed, added = before.keys() - after.keys(), after.keys() - before.keys()
    # A matching FormerlySerializedAs is explicit rename evidence. Otherwise a missing name
    # is reported as missing, with newly added names listed separately in the report.
    for key in sorted(removed):
        prev = before[key]
        renamed = [after[k] for k in sorted(added) if prev['name'] in after[k]['formerlySerializedAs']]
        if len(renamed) == 1:
            yield dict(code='fieldRenamed', field=prev['name'], before=prev, after=renamed[0])
        else:
            yield dict(code='fieldMissing', field=prev['name'], before=prev)
    for key in sorted(before.keys() & after.keys()):
        prev, curr = before[key], after[key]
        if (prev['typeIdentity'], prev['unresolved']) != (curr['typeIdentity'], curr['unresolved']):
            yield dict(code='fieldTypeChanged', field=prev['name'], before=prev, after=curr)
        attrs = ('serializeField', 'serializeReference', 'formerlySerializedAs')
        if any(prev[attr] != curr[attr] for attr in attrs):
            yield dict(code='fieldAttributesChanged', field=prev['name'], before=prev, after=curr)


def _differences(before, after, bindings):
    current = {_key(t): t for t in after}
    by_guid, by_name = defaultdict(list), defaultdict(list)
    for row in after:
        if row['guid']:
            by_guid[row['guid']].append(row)
        by_name[row['metadataName']].append(row)
    changes, additions = [], []
    for old in sorted(before, key=_key):
        row = dict(type=old['type'], assembly=old['assembly'], path=old['path'], guid=old['guid'])
        new = current.get(_key(old))
        if new is None:
            same_guid = by_guid.get(old['guid'], [])
            same_name = by_name[old['metadataName']]
            bound = bindings.get(old['guid'])
            candidates = ([t for t in same_guid if t['metadataName'] == old['metadataName']]
                          or ([current[_key(bound)]] if bound and old['kind'] == bound['kind'] else [])
                          or same_name or same_guid)
            if len(candidates) == 1:
                new = candidates[0]
        if new is None:
            changes.append(dict(row, code='typeMissing'))
            continue
        for key, code in (('metadataName', 'typeNameChanged'), ('assembly', 'assemblyChanged'),
                          ('guid', 'scriptGuidChanged'), ('kind', 'serializationKindChanged')):
            if old[key] != new[key]:
                changes.append(dict(row, code=code, before=old[key], after=new[key], currentPath=new['path']))
        changes.extend(dict(row, **change) for change in _field_diffs(old, new))
        new_fields = _field_map(new)
        additions.extend(dict(row, field=new_fields[k]['name']) for k in sorted(new_fields.keys() - _field_map(old).keys()))
    return changes, additions


def _binding_differences(before, after, changes):
    current = {row['guid']: row for row in after}
    reported = {(row.get('guid'), row['code']) for row in changes}
    for old in before:
        new = current.get(old['guid'])
        if not new and not any((old['guid'], code) in reported for code in ('scriptGuidChanged', 'typeMissing')):
            yield dict(old, code='scriptBindingMissing')
        if new and _key(old) != _key(new) and not any(
                (old['guid'], code) in reported for code in ('typeNameChanged', 'assemblyChanged')):
            yield dict(old, code='scriptBindingChanged', before=_key(old), after=_key(new), currentPath=new['path'])


def _snapshot(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('contract') != CONTRACT or data.get('status') != 'ok'
            or data['baseline'] != data['project']
            or data['typesCompared'] != len(data['baselineLayout'])
            or data['baselineCoverage']['scriptBindings'] != len(data['baselineBindings'])):
        raise ValueError(f'{path} is not a successful detailed self-comparison of a Unity project')
    return data


def _coverage(data, source):
    types = data['types']
    fields = [field for t in types for field in t['fields']]
    return dict(source, files=data['files'], lines=data['lines'], analysisSeconds=data['analysisSeconds'],
                types=len(types), scriptBindings=len(data['scriptBindings']),
                components=sum(t['kind'] in ('UnityEngine.MonoBehaviour', 'UnityEngine.ScriptableObject') for t in types),
                serializable=sum(t['kind'] == 'serializable' for t in types),
                fields=len(fields), unresolvedFieldTypes=sum(f['unresolved'] for f in fields),
                unresolvedManagedRoots=data['unresolvedManagedRoots'])


def _source_issues(data, coverage, side):
    yield from (dict(row, code='unresolvedScript', side=side) for row in data['unresolvedScripts'])
    yield from (dict(code='duplicateScriptGuid', side=side, guid=g, paths=p)
                for g, p in coverage['duplicateScriptGuids'].items())


def compare(baseline, project, *, unity_editor=None, unity_managed=None, references=(), defines=(), report_path=None):
    from grea.development.csharp import _resolve_toolchain, build_roslyn_tool

    started = time.monotonic()
    baseline = Path(baseline).resolve()
    project = Path(project).resolve()
    snapshot = _snapshot(baseline) if baseline.is_file() else None
    same_tree = baseline == project
    current_tree = source_tree(project, unity=same_tree)
    if unity_editor:
        unity_managed, extra = workspace.unity_managed(unity_editor)
        references = (*references, *extra)
    for path in references:
        if not Path(path).is_file():
            raise ValueError(f'Managed reference file does not exist: {path}')
    chain = _resolve_toolchain()
    source = files('grea.development').joinpath('targets', HELPER).read_text(encoding='utf-8')
    temp, helper, _ = build_roslyn_tool(source, HELPER, chain)
    issues = []
    try:
        framework = lifecycle.framework_references(chain)

        def analyse(tree, script_guids, managed, wanted=()):
            request, scope, guids = _request(tree, script_guids, managed, wanted, unity_managed, references, defines)
            data = _run(chain, helper, Path(temp.name), dict(request, frameworkReferences=framework))
            return data, _coverage(data, scope), guids

        if snapshot:
            before = dict(types=snapshot['baselineLayout'], scriptBindings=snapshot['baselineBindings'])
            assets = snapshot['assets']
            base_coverage = snapshot['baselineCoverage']
            base_owned = {b['guid'] for b in before['scriptBindings']}
        else:
            base_tree = current_tree if same_tree else source_tree(baseline, unity=True)
            scripts, managed, assets = asset_references(baseline)
            if not assets['yamlFiles']:
                fail('REWRITE_LAYOUT_ASSETS', str(baseline), 'Baseline needs readable Unity YAML assets with script binding evidence')
            before, base_coverage, base_guids = analyse(base_tree, scripts, managed)
            base_owned = set(scripts) & base_guids
            unowned = {g: scripts[g] for g in sorted(set(scripts) - base_guids)}
            assets.update(unownedScriptGuids=unowned, unownedScriptReferences=sum(unowned.values()))
            issues.extend(_source_issues(before, base_coverage, 'baseline'))

        if same_tree:
            after, current_coverage = before, base_coverage
        else:
            # Code-only rewrite clones inherit the binding set from the fixed baseline.
            after, current_coverage, _ = analyse(current_tree, base_owned, (), before['types'])
            issues.extend(_source_issues(after, current_coverage, 'candidate'))
    finally:
        temp.cleanup()

    current_bindings = {row['guid']: row for row in after['scriptBindings']}
    changes, additions = _differences(before['types'], after['types'], current_bindings)
    changes.extend(_binding_differences(before['scriptBindings'], after['scriptBindings'], changes))
    changes.extend(issues)
    result = dict(contract=CONTRACT, status='partial' if changes else 'ok',
                  baseline=snapshot['baseline'] if snapshot else str(baseline), project=str(project),
                  baselineReport=str(baseline) if snapshot else None, assets=assets, baselineCoverage=base_coverage,
                  candidateCoverage=current_coverage, typesCompared=len(before['types']),
                  changeCounts=dict(sorted(Counter(c['code'] for c in changes).items())),
                  changes=changes, addedFields=additions, seconds=round(time.monotonic() - started, 3))
    if report_path:
        result['report'] = str(report_path)
        Path(report_path).write_text(json.dumps(dict(result, baselineLayout=before['types'], candidateLayout=after['types'],
                                                     baselineBindings=before['scriptBindings'], candidateBindings=after['scriptBindings']),
                                                ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline="\n")
    return result
