"""Reconcile raw package JS and decoded Creator source objects with a pinned Unity export."""
import json
import os
import subprocess
import tempfile
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path

from grea.host.provider_tools import node_executable
from grea.recovery.io import inside, safe, sha, write_json
from grea.recovery.prefab.prefab_completeness import PREFAB_KINDS, serialized_records
from grea.recovery.sources.compiled import source_asset_key
from grea.recovery.sources.creator_component_state import EQUIVALENT, STORAGE


def unique(rows, key):
    indexed = {}
    for row in rows:
        identity = key(row)
        if identity in indexed:
            raise ValueError(f'Duplicate inventory identity: {identity}')
        indexed[identity] = row
    return indexed


def checked(path, digest):
    data = path.read_bytes()
    if sha(data) != digest:
        raise ValueError('Frozen input changed: ' + str(path))
    return data


class Candidate:
    def __init__(self, root, expected):
        self.root = root
        self.manifest = json.loads(checked(inside(root, 'manifest.json'), expected))
        self.files = unique(self.manifest['files'], lambda row: row['path'])
        self.verified = set()

    def document(self, name):
        return json.loads(checked(inside(self.root, name), self.files[name]['sha256']))

    def has_file(self, name):
        if name not in self.files:
            return False
        if name not in self.verified:
            checked(inside(self.root, name), self.files[name]['sha256'])
            self.verified.add(name)
        return True


def code_rows(raw, digest, report, candidate, emit):
    drafts = defaultdict(list)
    for row in (report or {}).get('functions', []):
        span = row.get('functionBytes') or row['sourceBytes']
        drafts[span['start'], span['end']].append(row)
    functions, calls = {}, defaultdict(list)
    reference = (report or {}).get('moduleRecoveryPlan')
    if reference:
        plan = candidate.document(reference['path'])
        if plan['sourceSha256'] != digest:
            raise ValueError('Module recovery plan source differs')
        functions = unique(plan['functions'], lambda r: (r['sourceBytes']['start'], r['sourceBytes']['end']))
        for function in functions.values():
            for call in function['calls']:
                span = call['sourceBytes']
                calls[span['start'], span['end']].append(dict(owner=function['id'], bindingId=call.get('bindingId')))
    parser = Path(__file__).parents[2] / 'sources/source-inventory.cjs'
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    with tempfile.TemporaryFile() as parsed:
        scan = subprocess.run([node_executable(), parser], input=raw, stdout=parsed, stderr=subprocess.PIPE,
                              timeout=240, env=env)
        if scan.returncode < 0:
            raise ValueError(f'Source parser interrupted: {scan.returncode}')
        if scan.returncode:
            emit('gaps', dict(source=digest, status='js_parse_failed', reason=scan.stderr.decode(errors='replace')[-1500:]))
            return
        parsed.seek(0)
        for line in parsed:
            entry = json.loads(line)
            entry['source'] = digest
            if entry.pop('kind') == 'call':
                entry['status'] = 'direct_source_function' if entry['direct'] is not None else 'callee_target_unverified'
                entry['lexicalEvidence'] = calls.pop((entry['start'], entry['end']), [])
                emit('calls', entry)
                continue
            extent = entry['start'], entry['end']
            function = functions.pop(extent, {})
            if function and sha(raw[extent[0]:extent[1]]) != function['sourceSha256']:
                raise ValueError('Module function bytes differ: ' + function['id'])
            matches = drafts.pop(extent, [])
            targets = []
            for match in matches:
                span = match['sourceBytes']
                if sha(raw[span['start']:span['end']]) != match['sourceSha256']:
                    raise ValueError('Method source differs: ' + match['methodId'])
                targets.append(dict(methodId=match['methodId'], path=match.get('targetPath'),
                                    symbol=match.get('targetMethod'), className=match.get('targetClass'),
                                    fileVerified=candidate.has_file(match.get('targetPath'))))
            status = 'source_method_without_draft'
            if len(matches) > 1:
                status = 'ambiguous_draft'
            elif targets:
                status = 'draft_located' if targets[0]['fileVerified'] else 'draft_file_missing'
            emission = function.get('emission', {})
            if not matches and function.get('flattened'):
                targets = [dict(item, fileVerified=candidate.has_file(item.get('path')))
                           for item in emission.get('occurrences', [])]
                status = ('flattened_draft_located' if targets and all(t['fileVerified'] for t in targets)
                          else 'flattened_execution_unverified')
            emit('methods', dict(entry, status=status, targets=targets, role=function.get('role'),
                 emission=emission.get('status'), sourceScope=function.get('scopeDisposition')))
    for extent in sorted(functions):
        emit('gaps', dict(source=digest, bytes=extent, status='module_plan_function_without_ast_range'))
    for extent in sorted(calls):
        emit('gaps', dict(source=digest, bytes=extent, status='module_plan_call_without_ast_range'))
    for span, matches in drafts.items():
        emit('gaps', dict(source=digest, bytes=span, status='draft_without_exact_ast_range',
                          methods=[row['methodId'] for row in matches]))


def asset_rows(source, candidate, emit, prefab_targets=None, origins=None):
    maps = candidate.document('Analysis/Mappings/source-map.json')
    mapped = unique(maps['components'], lambda row: row['sourceId'])
    bindings = candidate.document('Analysis/Code/component-code-bindings.json')
    registrations = unique(bindings['bindings'] + bindings.get('unmatched', []), lambda r: r['sourceComponent'])
    paths = defaultdict(set)
    for row in [*maps.get('assets', []), *candidate.document('Analysis/Mappings/resource-paths.json')['assets']]:
        if row.get('path'):
            paths[row['sourceId']].add(row['path'])
    runtime_paths = {}
    runtime_index = candidate.manifest.get('sourceStartup', {}).get('assetLoading', {}).get('index')
    if runtime_index:
        runtime_paths = unique(candidate.document(runtime_index)['entries'], lambda r: r['bundle'] + ':' + r['uuid'])
        for key, row in runtime_paths.items():
            if row.get('path'):
                paths[key].add(row['path'])
    slot_index = defaultdict(list)
    slot_file = 'Analysis/Mappings/authored-asset-slots.json'
    if slot_file in candidate.files:
        for slot in candidate.document(slot_file)['slots']:
            slot_index[slot['component'], slot['assetId']].append(slot)
    diagnostics = defaultdict(list)
    for issue in source.get('diagnostics', []):
        diagnostics[issue.get('sourceId')].append(issue['code'])
    assets = unique(source['assets'], lambda row: row['sourceId'])

    def diagnose(code, identity, message):
        emit('gaps', dict(status=code, owner=identity, reason=message))

    observed = defaultdict(Counter)
    source_components = set()
    def walk(value, field, owner, identities, bundle, consumers):
        if isinstance(value, dict):
            if id(value) in identities:
                owner, field = identities[id(value)], ()
            if '__uuid__' in value:
                target = bundle + ':' + value['__uuid__']
                observed[owner.split('#', 1)[0]][target] += 1
                resolved = target
                seen = set()
                while resolved in assets and assets[resolved].get('redirectTarget') and resolved not in seen:
                    seen.add(resolved)
                    resolved = assets[resolved]['redirectTarget']
                options = [p for p in sorted(paths.get(resolved, ())) if candidate.has_file(p)]
                plans = slot_index.get((owner, target), [])
                exact = []
                component = consumers.get(owner)
                for plan in plans:
                    destination = plan['field']
                    if not component or not destination or not str(destination[0]).startswith('v_'):
                        continue
                    family = (component['sourceType'] or '').rsplit('.', 1)[-1]
                    prop = destination[0][2:]
                    keys = STORAGE.get((EQUIVALENT.get(family, family), prop), (prop, '_' + prop, '_N$' + prop))
                    key = next((k for k in keys if k in component['sourceObject']), None)
                    if field == (key, *destination[1:]):
                        exact.append(plan)
                state = ('redirect_cycle' if resolved in seen else 'asset_missing_from_source' if resolved not in assets
                         else 'candidate_asset_located' if options else 'candidate_asset_unlocated')
                emit('resource-fields', dict(owner=owner, field=field, resource=target, resolved=resolved,
                     status=state, candidatePaths=options, fieldPlans=exact,
                     bindingStatus='field_plan_located' if exact else 'field_binding_unverified'))
            if isinstance(value.get('handler'), str) and value['handler'] and ('_componentId' in value or 'component' in value):
                emit('callbacks', dict(owner=owner, field=field, handler=value['handler'], component=value.get('_componentId') or value.get('component'),
                                       target=value.get('target'), status='serialized_handler_target_unverified'))
            for key, child in value.items():
                walk(child, (*field, key), owner, identities, bundle, consumers)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, (*field, index), owner, identities, bundle, consumers)

    for sid, asset in assets.items():
        document = asset.get('document')
        if not document:
            emit('assets', dict(sourceId=sid, status='explicit_redirect' if asset.get('redirectTarget') else
                                'opaque_source_asset', target=asset.get('redirectTarget'), kind=asset.get('kind'), reasons=diagnostics[sid]))
            continue
        representation = runtime_paths.get(sid, {})
        destinations = [p for p in sorted(paths.get(sid, ())) if candidate.has_file(p)]
        emit('assets', dict(sourceId=sid, status='decoded', kind=asset.get('kind'), source=asset.get('importPath'),
                            candidatePaths=destinations, runtimeStorage=representation.get('storage'),
                            runtimeResource=representation.get('resource'), importPlan=(prefab_targets or {}).get(sid),
                            disposition='candidate_file_located' if destinations else 'runtime_index_entry' if representation
                            else 'import_plan_only' if (prefab_targets or {}).get(sid) else 'target_unverified'))
        if asset['kind'] == 'cc.AnimationClip':
            root_index = document['root']
            for ordinal, event in enumerate(document['instances'][root_index].get('events', [])):
                if isinstance(event, dict) and event.get('func'):
                    emit('callbacks', dict(owner=f'{sid}#{root_index}', field=['events', ordinal, 'func'],
                         handler=event['func'], frame=event.get('frame'), status='animation_handler_target_unverified'))
        ids, consumers = {}, {}
        if asset['kind'] in PREFAB_KINDS:
            nodes, components = serialized_records([asset], diagnose)
            ids = {id(r['sourceObject']): r['sourceId'] for r in [*nodes, *components]}
            for component in components:
                key = component['sourceId']
                source_components.add(key)
                consumers[key] = component
                plan = mapped.pop(key, None)
                registration = registrations.pop(key, {})
                emit('components', dict(sourceId=key, type=component['sourceType'], edges=component['referenceEdges'],
                     status='target_planned' if plan else 'component_without_plan', plan=plan,
                     prefabOrScenePlan=(prefab_targets or {}).get(sid),
                     script=registration.get('codeRegion'), registration=registration.get('reason') or registration.get('evidence'),
                     candidates=registration.get('candidates')))
        for index, obj in enumerate(document['instances']):
            walk(obj, (), f'{sid}#{index}', ids, asset['bundle'], consumers)
    for key in sorted(mapped.keys() | registrations.keys()):
        chain = []
        template = key
        while template in (origins or {}) and template not in chain:
            chain.append(template)
            template = origins[template]
        if template in source_components:
            emit('derived-components', dict(sourceId=key, template=template, via=chain[1:], plan=mapped.get(key),
                                            status='linked_to_template'))
        else:
            emit('gaps', dict(owner=key, template=template, via=chain[1:],
                              status='template_cycle' if template in chain else 'target_component_without_source_attachment'))
    return observed


def audit(export_root, expected, output, purpose):
    root, output = safe(export_root), safe(output)
    if not purpose.strip() or output.exists() or output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError('Supply a verification purpose and a new independent output directory')
    candidate = Candidate(root / 'UnityProject', expected)
    source_digest = candidate.manifest['sourceManifestSha256']
    source = json.loads(checked(inside(root, 'Structured/inspect/source-manifest.json'), source_digest))
    if source['sourceProfile'] != 'cocos-2.4.15-bundle':
        raise ValueError('Inventory requires the Creator 2.4.15 bundle serialization profile')
    tree = root / 'InputTree'
    ledger = candidate.document('Analysis/Ledger/resource-ledger.json')
    by_path = unique(ledger['files'], lambda row: row['inputRoot'] + '/' + row['localPath'])
    snapshot = {p.relative_to(tree).as_posix() for p in tree.rglob('*') if p.is_file()}
    if snapshot != by_path.keys():
        raise ValueError('Snapshot membership differs from the candidate source ledger')
    summaries = candidate.document('Analysis/Code/package-csharp-drafts.json')['sources']
    reports = unique(summaries, lambda row: row['source']['sha256'])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / 'inventory'
        stage.mkdir()
        counts = defaultdict(Counter)
        breakdown = defaultdict(Counter)
        with ExitStack() as stack:
            sinks = {name: stack.enter_context((stage / (name + '.jsonl')).open('x', encoding='utf8', newline="\n"))
                     for name in ('files','methods','calls','assets','components','resource-fields','callbacks','derived-components','gaps')}
            def emit(name, item):
                counts[name][item['status']] += 1
                if name == 'resource-fields':
                    breakdown['fieldPlan'][item['bindingStatus']] += 1
                if name == 'components':
                    breakdown['scriptRegistration'][item.get('registration') or 'unverified'] += 1
                if name == 'assets':
                    breakdown['assetDestination'][item.get('disposition') or item['status']] += 1
                if name == 'calls':
                    resolved = any(row['bindingId'] for row in item['lexicalEvidence'])
                    breakdown['callBinding']['lexical_binding_located' if resolved else 'no_proven_lexical_binding'] += 1
                if name == 'calls' and item.get('dynamicApi'):
                    breakdown['dynamicApiNames'][item['dynamicApi']] += 1
                sinks[name].write(json.dumps(item, ensure_ascii=False, separators=(',', ':')) + '\n')

            code = {}
            packages = []
            declared = set()
            bundle_roots = {}
            for rel in sorted(snapshot):
                row = by_path[rel]
                raw = checked(inside(tree, rel), row['sha256'])
                emit('files', dict(path=rel, sha256=row['sha256'], status=row['disposition'], target=row.get('target')))
                if rel.lower().endswith(('.js', '.mjs', '.cjs')):
                    code.setdefault(row['sha256'], []).append(rel)
                if Path(rel).name in ('game.json', 'app-config.json'):
                    settings = json.loads(raw)
                    if isinstance(settings, dict):
                        for package in settings.get('subPackages', settings.get('subpackages', [])):
                            if isinstance(package, dict) and isinstance(package.get('root'), str):
                                packages.append(dict(config=rel, name=package.get('name'), root=package['root'].strip('/')))
                if row.get('category') == 'Bundle':
                    config = json.loads(raw)
                    bundle = config['name']
                    selected_root = Path(source['sourceRoots'][bundle])
                    relative = Path(rel).parent
                    if selected_root.parts[-len(relative.parts):] == relative.parts:
                        bundle_roots[bundle] = relative
                    for value in config['uuids']:
                        declared.add(config['name'] + ':' + source_asset_key(value, rel, config['uuids']))
            for package in packages:
                prefix = package['root'] + '/'
                package['sourceScripts'] = sorted(name for name, row in by_path.items() if row['localPath'].startswith(prefix)
                                                  and row['localPath'].lower().endswith(('.js', '.cjs', '.mjs')))
                if not package['sourceScripts']:
                    emit('gaps', dict(package, status='declared_subpackage_script_not_observed'))
            inspected = {asset['sourceId'] for asset in source['assets']}
            for identity in sorted(declared - inspected):
                emit('gaps', dict(owner=identity, status='declared_asset_missing_from_inspection'))
            for digest, members in code.items():
                summary = reports.pop(digest, None)
                report = candidate.document(summary['reportPath']) if summary else None
                if report and report['source']['sha256'] != digest:
                    raise ValueError('Draft report source identity differs')
                code_rows(checked(inside(tree, members[0]), digest), digest, report, candidate, emit)
            for digest in reports:
                emit('gaps', dict(source=digest, status='draft_source_outside_input_js_files'))
            prefab_targets, origins = {}, {}
            if candidate.manifest.get('planSha256'):
                plan = json.loads(checked(inside(root, 'Structured/UnityProject-plan/plan.json'), candidate.manifest['planSha256']))
                for prefab in plan.get('sourcePrefabs', []):
                    prefab_targets[prefab['sourceId']] = prefab['path']
                launch = plan.get('launchScene') or {}
                if launch.get('path'):
                    prefab_targets[launch['sourceId']] = launch['path']
                for relation in plan.get('syncPrefabBindings', []):
                    for origin in relation['componentOrigins']:
                        key, value = origin['instanceSourceId'], origin['templateSourceId']
                        if key in origins and origins[key] != value:
                            raise ValueError('Conflicting Prefab template origins: ' + key)
                        origins[key] = value
                del plan
            observed = asset_rows(source, candidate, emit, prefab_targets, origins)
            from .source_dependencies import compare
            dependency_counts = compare(source, bundle_roots, by_path, tree, observed, emit)
        files = {p.name:dict(rows=sum(counts[p.stem].values()), sha256=sha(p.read_bytes())) for p in sorted(stage.glob('*.jsonl'))}
        result = dict(schemaVersion=1, status='partial' if counts['gaps']['js_parse_failed'] or dependency_counts.get('assetsWithDifferences') else 'passed', purpose=purpose, candidate=str(candidate.root),
                      candidateSha256=expected, sourceManifestSha256=source_digest, output=str(output),
                      declaredSubpackages=packages, declaredAssetIds=len(declared), serializedDependencyCheck=dependency_counts, jsSources=code, counts=dict(counts), breakdown=dict(breakdown), files=files,
                      methodAndCallTotalsKnown=not counts['gaps']['js_parse_failed'],
                      resourceFieldScope='Decoded serialized __uuid__ leaves; opaque asset internals unknown',
                      callScope='Explicit JS calls, construction, imports and tagged templates; serialized event handlers listed separately',
                      nativeAdoption='not_verified', businessValidation='not_run')
        write_json(stage / 'inventory.json', result)
        if output.exists():
            raise ValueError('Output directory appeared during audit')
        stage.rename(output)
    return dict(result, report=str(output / 'inventory.json'))
