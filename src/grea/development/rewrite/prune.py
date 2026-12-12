"""Plan Unity C# reachability and publish only a two-profile compiled candidate."""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from grea.host.files import file_lock
from grea.host.roslyn import build_helper, resolve_toolchain, short_output
from grea.kernel.errors import fail
from grea.kernel.io import write_json

from . import layer_assets, layer_plan, rename_compile, serialized_layout
from .delift import HELPER, _replace_file, _sha256
from .lifecycle import framework_references
from .source_inventory import walk


SCHEMA = 'grea-rewrite-prune/1'
PRUNE_HELPER = 'GreaRewritePrune.cs'
CALLBACKS = re.compile(rb'^\s*(?:m_MethodName|functionName|m_FunctionName):\s*["\']?([\w]+)', re.M)
MANAGED_NAME = re.compile(rb'^[ \t]*m_TargetAssemblyTypeName:[ \t]*([^\r\n]+)', re.M)


def _keep(path):
    config = json.loads(Path(path).read_text(encoding='utf-8-sig')) if path else {}
    keys = {'types', 'members', 'files', 'assemblies', 'reflection'}
    if not isinstance(config, dict) or config.keys() - keys:
        fail('PRUNE_KEEP', path, 'Expected a JSON object with types, members, files, assemblies or reflection arrays')
    for key in keys:
        config.setdefault(key, [])
        if not isinstance(config[key], list):
            fail('PRUNE_KEEP', path, f'{key} must be an array')
        for value in config[key]:
            if key == 'reflection':
                valid = (isinstance(value, dict) and not value.keys() - {'origin', 'kind', 'names', 'derivedFrom', 'reason'}
                         and all(isinstance(value.get(k), str) and value[k].strip() for k in ('origin', 'kind', 'reason'))
                         and value['kind'] in {'type', 'method', 'property', 'field', 'member', 'nested'}
                         and ((isinstance(value.get('names'), list) and 'derivedFrom' not in value
                               and all(isinstance(name, str) and name.strip() for name in value['names']))
                              or (value['kind'] == 'type' and isinstance(value.get('derivedFrom'), str)
                                  and value['derivedFrom'].strip() and 'names' not in value)))
            elif key != 'types':
                valid = isinstance(value, str) and bool(value.strip())
            else:
                valid = (isinstance(value, dict) and not value.keys() - {'assembly', 'name', 'members'}
                         and isinstance(value.get('name'), str) and bool(value['name'].strip())
                         and ('assembly' not in value or isinstance(value['assembly'], str))
                         and isinstance(value.get('members', False), bool))
            if not valid:
                fail('PRUNE_KEEP', path, f'Invalid {key} entry: {value!r}')
    pairs = [(rule['origin'], rule['kind']) for rule in config['reflection']]
    if len(set(pairs)) != len(pairs):
        fail('PRUNE_KEEP', path, 'Duplicate reflection rule for the same origin and kind')
    return config


def _scan_assets(layout, by_guid):
    scripts, callbacks, types, link_assemblies = set(), set(), set(), set()
    binary = []
    counts = Counter()
    for scope in (*layout.roots, layout.root / 'ProjectSettings'):
        for path in walk(scope):
            if path.name == 'link.xml':
                for assembly in ET.parse(path).getroot().findall('assembly'):
                    name = assembly.attrib['fullname'].split(',', 1)[0]
                    definitions = assembly.findall('type')
                    if not definitions or assembly.get('preserve') in ('all', 'fields', 'methods'):
                        link_assemblies.add(name)
                    for node in definitions:
                        # Keep the complete named type for field/method and wildcard linker declarations.
                        target = node.attrib.get('fullname', '*').replace('/', '+')
                        types.add((name, target))
                counts['linkFiles'] += 1
                continue
            if path.suffix.lower() in {'.meta', '.cs', '.dll'}:
                continue
            with path.open('rb') as stream:
                head = stream.read(64).removeprefix(b'\xef\xbb\xbf')
                if not head.startswith((b'%YAML', b'--- !u!')):
                    if path.suffix.lower() in layer_assets.SERIALIZED_ASSETS:
                        binary.append(path.relative_to(layout.root).as_posix())
                    continue
                stream.seek(0)
                data = stream.read()
            counts['yamlFiles'] += 1
            for match in serialized_layout.ASSET_GUID.finditer(data):
                guid = match[1].decode('ascii').lower()
                scripts.update(owner for owner in by_guid.get(guid, ()) if owner.endswith('.cs'))
            for match in serialized_layout.TYPE.finditer(data):
                cls, namespace, assembly = (part.decode('utf-8').strip() for part in match.groups())
                if cls and assembly:
                    types.add((assembly, (namespace + '.' if namespace else '') + cls.replace('/', '+')))
            for raw in MANAGED_NAME.findall(data):
                name, _, assembly = raw.decode('utf-8').strip(' "\'').partition(',')
                if name and assembly:
                    types.add((assembly.split(',', 1)[0].strip(), name))
            callbacks.update(match.decode('utf-8') for match in CALLBACKS.findall(data))
    counts.update(scriptFiles=len(scripts), callbackNames=len(callbacks), namedTypes=len(types),
                  binaryAssets=len(binary))
    return scripts, callbacks, types, link_assemblies, dict(counts), binary


def _assembly_roots(layout, profiles, include_editor, include_tests):
    player = {row['name'] for row in profiles['Standalone'][1]}
    roots = set()
    for profile, rows, _ in profiles.values():
        for row in rows:
            name = row['name']
            data = layout.definitions.get(name, (None, {}))[1]
            test = ('TestAssemblies' in data.get('optionalUnityReferences', [])
                    or 'nunit.framework.dll' in data.get('precompiledReferences', [])
                    or bool({'UnityEngine.TestRunner', 'UnityEditor.TestRunner'} & layout.graph.get(name, set())))
            if (test and include_tests) or (not test and include_editor and name not in player):
                roots.add(name)
    return roots


def _source_digests(profiles):
    inputs = {path for manifest, rows, refs in profiles.values() for path in (
        str(manifest), *(refs or ()), *(ref for row in rows for ref in row['references']),
        *(file['path'] for row in rows for file in row['files']))}
    return {path: _sha256(Path(path)) for path in sorted(inputs)}


def _analyze(project, profiles, chain, request, work, sources):
    temp, dll, identity = build_helper(chain, sources[HELPER], HELPER,
                                      additional_sources={PRUNE_HELPER: sources[PRUNE_HELPER]})
    try:
        source, target = work / 'input.json', work / 'analysis.json'
        write_json(source, dict(request, work=str(work / 'baseline'), profiles=[
            dict(name=name, assemblies=assemblies,
                 frameworkReferences=framework if framework is not None else framework_references(chain))
            for name, (_, assemblies, framework) in profiles.items()]))
        with (work / 'analysis.log').open('w', encoding='utf-8', newline="\n") as log:
            run = subprocess.run([chain['dotnet'], str(dll), str(source), str(target), 'prune'],
                                 cwd=project, stdout=log, stderr=subprocess.STDOUT)
        if run.returncode:
            fail('PRUNE_HELPER_FAILED', project, short_output((work / 'analysis.log').read_text()))
        return json.loads(target.read_bytes()), identity['helperSha256']
    finally:
        temp.cleanup()


def _delete_rows(project, layout, graph, profiles, protected):
    deleted = {path: 'no_reachable_top_level_type' for path in graph['files']}
    edits, updated_asmdefs = defaultdict(set), {}
    for row in graph['removed']:
        for span in row['spans']:
            if span['path'] not in deleted:
                edits[span['path']].add((span['start'], span['end']))
    by_assembly = defaultdict(set)
    for root in layout.roots:
        for path in walk(root):
            if path.suffix == '.cs':
                relative = path.relative_to(project).as_posix()
                by_assembly[layout.owner(relative)].add(relative)
    candidates = {name for name, sources in by_assembly.items() if sources and sources <= deleted.keys()}
    removed_assemblies = set()
    for name, (relative, _) in sorted(layout.definitions.items()):
        if name not in candidates or name in protected or not relative.is_relative_to('Assets'):
            continue
        owners = [layout.definitions[owner][0] for owner, dependencies in layout.graph.items() if name in dependencies]
        aliases = [folder for folder, owner in layout.scopes.items() if owner == name and folder != relative.parent]
        if any(not path.is_relative_to('Assets') for path in (*owners, *aliases)):
            continue
        removed_assemblies.add(name)
        deleted[relative.as_posix()] = 'empty_assembly'
        for folder in aliases:
            for alias in (project / folder).glob('*.asmref'):
                deleted[alias.relative_to(project).as_posix()] = 'reference_to_removed_empty_assembly'
    for name, (relative, definition) in sorted(layout.definitions.items()):
        if name in removed_assemblies or not layout.graph[name].intersection(removed_assemblies):
            continue
        # Match both assembly name and GUID references using the original layout.
        remaining = [ref for ref in definition.get('references', []) if layout.resolve(ref) not in removed_assemblies]
        updated_asmdefs[relative.as_posix()] = dict(definition, references=remaining)
    active = {row['name'] for _, rows, _ in profiles.values() for row in rows if row['files']}
    empty = (candidates & active) | {name for name in active if all(
        file['logical'] in deleted for _, rows, _ in profiles.values() for row in rows if row['name'] == name
        for file in row['files'])}
    remaining_definitions = {name for name, (path, _) in layout.definitions.items() if path.as_posix() not in deleted}
    # Preserve assemblies that still have a definition and are referenced by a candidate compile.
    empty -= remaining_definitions & {dep for _, rows, _ in profiles.values() for row in rows for dep in row['projects']}
    for path in tuple(deleted):
        if (project / (path + '.meta')).is_file():
            deleted[path + '.meta'] = 'metadata_for_deleted_file'
    return deleted, edits, empty, updated_asmdefs


def _candidate(project, deleted, edits, overlay, protected_guids, updated_asmdefs):
    by_file, changed = [], {}
    for path in sorted(deleted.keys() | edits.keys() | updated_asmdefs.keys()):
        original = (project / path).read_bytes()
        if path in deleted:
            if path.endswith('.meta') and any(guid.decode().lower() in protected_guids
                    for guid in layer_assets.META_GUID.findall(original)):
                fail('PRUNE_REFERENCED_GUID', path, 'An existing asset references this metadata GUID')
            final = None
            reason = deleted[path]
        elif path in updated_asmdefs:
            final = (json.dumps(updated_asmdefs[path], ensure_ascii=False, indent=4) + '\n').encode()
            reason = 'reference_to_removed_empty_assembly'
        else:
            spans = []
            for start, end in sorted(edits[path], key=lambda p: (p[0], -p[1])):
                if not 0 <= start < end <= len(original):
                    fail('PRUNE_PLAN_SPAN', path, 'Deletion extends outside the analyzed source bytes')
                if spans and start < spans[-1][1]:
                    if end > spans[-1][1]:
                        fail('PRUNE_CONFLICT', path, 'Overlapping profile edits disagree on declaration boundaries')
                    continue
                spans.append((start, end))
            final = original
            for start, end in reversed(spans):
                final = final[:start] + final[end:]
            reason = 'unreachable_declarations'
        if final is not None:
            target = overlay / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(final)
            changed[path] = path
        before_lines = len(original.splitlines())
        after_lines = len(final.splitlines()) if final is not None else 0
        by_file.append(dict(path=path, reason=reason, linesBefore=before_lines, linesAfter=after_lines,
                            linesRemoved=before_lines - after_lines, beforeSha256=hashlib.sha256(original).hexdigest(),
                            afterSha256=hashlib.sha256(final).hexdigest() if final is not None else None))
    return by_file, changed


def _publish(project, overlay, entries, work, finish=lambda: None):
    applied = []
    for row in entries:
        relative = row['path']
        original = project / relative
        if original.resolve() != original or _sha256(original) != row['beforeSha256']:
            fail('PRUNE_INPUT_CHANGED', original, 'Source changed while the candidate was compiling')
        if row['afterSha256'] is not None and _sha256(overlay / relative) != row['afterSha256']:
            fail('PRUNE_CANDIDATE_CHANGED', relative, 'Candidate changed after verification')
        backup = work / 'originals' / relative
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, backup)
    try:
        for row in entries:
            relative = row['path']
            path = project / relative
            if row['afterSha256'] is None:
                path.unlink()
            else:
                _replace_file(path, overlay / relative)
            applied.append(relative)
        finish()
    except BaseException:
        # Restore both removed and modified files if any in-place operation fails.
        for relative in reversed(applied):
            _replace_file(project / relative, work / 'originals' / relative)
        raise


def rewrite(project, compilation, report, *, apply=False, keep=None, include_editor=True, include_tests=True, dotnet=None):
    project, report = Path(project).resolve(), Path(report).resolve()
    if not (project / 'Assets').is_dir() or report.is_relative_to(project):
        fail('PRUNE_PATH', project, 'Expected a Unity project and a report path outside it')
    reviewed = json.loads(report.read_bytes()) if apply and report.is_file() else None
    if apply and (not reviewed or reviewed.get('schema') != SCHEMA or reviewed.get('status') not in ('ok', 'failed')
                  or reviewed.get('published')):
        fail('PRUNE_PLAN_REQUIRED', report, 'Run --plan and review its report before --apply')
    lock = Path(tempfile.gettempdir()) / ('grea-prune-' + hashlib.sha256(os.fsencode(project)).hexdigest() + '.lock')
    lock.touch(exist_ok=True)
    with file_lock(lock), tempfile.TemporaryDirectory(prefix='grea-prune-') as temp:
        result = _rewrite(project, compilation, reviewed, keep, include_editor, include_tests, dotnet, Path(temp), report)
        if not result['published']:
            _write_report(report, result)
    return dict(report=str(report), status=result['status'], mode='apply' if apply else 'plan',
                published=result['published'], counts=result.get('counts', {}),
                compilation={name: {key: row[key] for key in ('passed', 'errors')}
                             for name, row in result.get('compilation', {}).items()})


def _write_report(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.grea-prune-report-', dir=path.parent) as temp:
        staged = Path(temp) / 'report.json'
        write_json(staged, result)
        os.replace(staged, path)


def _rewrite(project, compilation, reviewed, keep, include_editor, include_tests, dotnet, work, report):
    config = _keep(keep)
    profiles = rename_compile.profiles(project, compilation)
    for name, (_, rows, _) in profiles.items():
        if any(('UNITY_EDITOR' in row['defines']) != (name == 'Editor') for row in rows):
            fail('PRUNE_PROFILE', name, 'UNITY_EDITOR defines must match each profile name')
    layout = layer_plan.Layout(project)
    by_path, by_guid = layer_assets.metas(layout)
    scripts, callbacks, named, link, assets, binary = _scan_assets(layout, by_guid)
    result = dict(schema=SCHEMA, status='blocked', project=str(project), published=False, assetRoots=assets)
    if binary:
        result['binaryAssets'] = binary
        return result
    paths = {file['logical'] for _, rows, _ in profiles.values() for row in rows for file in row['files']}
    all_sources = {path.relative_to(project).as_posix() for path in walk(project / 'Assets') if path.suffix == '.cs'}
    if all_sources - paths:
        result['unmodeledSources'] = sorted(all_sources - paths)
        # A source excluded from both profiles may bind to a declaration active in either profile.
        return result
    protected = _assembly_roots(layout, profiles, include_editor, include_tests) | link | set(config['assemblies'])
    unknown_files = set(config['files']) - paths
    unknown_assemblies = set(config['assemblies']) - {row['name'] for _, rows, _ in profiles.values() for row in rows}
    if unknown_files or unknown_assemblies:
        fail('PRUNE_KEEP', keep, f'Unknown files or assemblies: {sorted(unknown_files | unknown_assemblies)}')
    managed = [dict(assembly=assembly, name=name, members=True) for assembly, name in sorted(named)]
    request = dict(scriptFiles=sorted(scripts), callbacks=sorted(callbacks), assemblies=sorted(protected),
                   types=managed + config['types'], files=config['files'], members=config['members'],
                   reflection=config['reflection'])
    chain = resolve_toolchain(dotnet)
    profiles = {name: (manifest, rows, refs if refs is not None else framework_references(chain))
                for name, (manifest, rows, refs) in profiles.items()}
    digests = _source_digests(profiles)
    targets = files('grea.development').joinpath('targets')
    sources = {name: targets.joinpath(name).read_text(encoding='utf-8') for name in (HELPER, PRUNE_HELPER)}
    inputs = dict(sources=sources, compiler=chain['hashes'], compilationDigests=digests, roots=request,
                  assemblies={name: (path.as_posix(), data) for name, (path, data) in layout.definitions.items()},
                  assetGuids={path: by_path.get(path) for path in sorted(scripts)})
    input_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    result['inputsSha256'] = input_hash
    if reviewed is None:
        data, helper = _analyze(project, profiles, chain, request, work, sources)
        result.update(baseline=data['compilation'], helperSha256=helper)
        if not all(row['passed'] for row in data['compilation']):
            result['status'] = 'failed'
            return result
        graph = data['plan']
    else:
        if reviewed.get('inputsSha256') != input_hash:
            # Keep the reviewed plan available so callers can audit the invalidated fingerprint.
            return dict(reviewed, status='blocked', reason='reviewed_plan_inputs_changed', currentInputsSha256=input_hash)
        result.update(baseline=reviewed['baseline'], helperSha256=reviewed['helperSha256'])
        graph = reviewed['analysis']
        spans = {span['path'] for row in graph['removed'] for span in row['spans']}
        if (spans | set(graph['files'])) - all_sources:
            fail('PRUNE_PLAN_PATH', project, 'A deletion span references a file outside the analyzed source scope')
    requested = {(row.get('assembly') or '*') + '|' + row['name'] for row in config['types']} | set(config['members'])
    requested.update(rule['origin'] + '|' + rule['kind'] for rule in config['reflection'])
    if requested.intersection(graph['unusedKeep']):
        fail('PRUNE_KEEP', keep, f'Unresolved explicit roots: {sorted(requested.intersection(graph["unusedKeep"]))}')
    deleted, edits, empty, updated_asmdefs = _delete_rows(project, layout, graph, profiles, protected)
    overlay = work / 'candidate'
    entries, moved = _candidate(project, deleted, edits, overlay,
                                {by_path[path] for path in scripts if path in by_path}, updated_asmdefs)
    counts = dict(types=sum(row['kind'] == 'type' for row in graph['removed']),
                  members=sum(row['kind'] != 'type' for row in graph['removed']),
                  files=sum(not path.endswith('.meta') for path in deleted), modifiedFiles=len(moved),
                  metas=sum(path.endswith('.meta') for path in deleted),
                  assemblies=sum(path.endswith('.asmdef') for path in deleted),
                  lines=sum(row['linesRemoved'] for row in entries if row['path'].endswith('.cs')))
    fingerprint = dict(inputs=input_hash, changes=entries, empty=sorted(empty))
    plan_id = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
    result.update(status='ok', planSha256=plan_id, counts=counts, files=entries, analysis=graph)
    if reviewed is None:
        return result
    if reviewed.get('planSha256') != plan_id:
        return dict(reviewed, status='blocked', reason='reviewed_plan_changed', currentPlanSha256=plan_id)
    filtered = deepcopy(profiles)
    for name, (manifest, rows, framework) in filtered.items():
        rows = [row for row in rows if row['name'] not in empty]
        for row in rows:
            row['projects'] = [dep for dep in row['projects'] if dep not in empty]
        filtered[name] = (manifest, rows, framework)
    artifacts = work / 'verify'
    artifacts.mkdir()
    compiled = rename_compile.check(filtered, artifacts, project, overlay, moved, dotnet, deleted=deleted)
    result['compilation'] = compiled
    if not all(row['passed'] for row in compiled.values()):
        result.update(status='failed', reason='candidate_compile_failed', rolledBack=True)
        return result
    _, current_guids = layer_assets.metas(layout)
    if (digests != _source_digests(profiles) or layer_plan.Layout(project).definitions != layout.definitions
            or _scan_assets(layout, current_guids) != (scripts, callbacks, named, link, assets, binary)):
        fail('PRUNE_INPUT_CHANGED', project, 'Compilation or asset roots changed during validation')
    result['published'] = True
    _publish(project, overlay, entries, work, finish=lambda: _write_report(report, result))
    return result
