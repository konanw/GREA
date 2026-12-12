"""Freeze and replay one complete export and per-assembly compilation from portable, hash-bound inputs."""
import hashlib
import json
from pathlib import Path
import re
from types import SimpleNamespace

from grea.kernel.io import encoded, inside, new_output, safe, write_json
from grea.recovery.code.wasm import candidate_corpus, corpus_closure
from grea.recovery.code.wasm.unity_method_overlay import pinned


def hash_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def hash_value(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def read_spec(path, expected):
    if path.stat().st_size > 8*1024**2:
        raise ValueError('Corpus request exceeds 8 MiB')
    return json.loads(pinned(path, expected))


def file_pin(pin):
    if (not isinstance(pin, dict) or set(pin) != {'path', 'sha256'} or not isinstance(pin['path'], str)
            or not re.fullmatch('[a-f0-9]{64}', str(pin['sha256']))):
        raise ValueError('Expected path and SHA-256 for each corpus replay input')
    return pin


def generator_identity():
    return dict(export=hash_value(candidate_corpus.generator_sources()),
                closure=hashlib.sha256(corpus_closure.tool_source().encode()).hexdigest())


def compilation_declarations(compilation):
    return dict(assemblies=compilation['declarationAssemblies'],
                references=compilation.get('declarationReferences', []))


def freeze(args, compiler):
    manifest = safe(args.manifest)
    recipe = read_spec(manifest, args.expected_manifest)
    if set(recipe) - {'runtimeSelection'} != {'schemaVersion', 'exportRequest', 'compilation'} or recipe['schemaVersion'] != 1:
        raise ValueError('Expected a pinned export request and a compilation profile')
    compilation = recipe['compilation']
    allowed = (corpus_closure._KEYS - {'schemaVersion', 'assemblies', 'sharedSourceRoots'}) | {'supportSources', 'referenceSources'}
    if not isinstance(compilation, dict) or set(compilation)-allowed or not {'references','declarationAssemblies','assemblyGraph'} <= set(compilation):
        raise ValueError('Expected target and declaration references and an explicit assembly graph')
    root = manifest.parent
    export_pin = file_pin(recipe['exportRequest'])
    export_file = safe(root/export_pin['path'])
    export = read_spec(export_file, export_pin['sha256'])
    if set(export) - {'compilationReferences', 'compilationDeclarations'} != {'schemaVersion','sourceRequest','scope'} or export['schemaVersion'] != 1:
        raise ValueError('Unsupported candidate corpus request')
    if 'compilationReferences' in export:
        supplied = [(safe(export_file.parent / file_pin(pin)['path']), pin['sha256'])
                    for pin in export['compilationReferences']]
        actual = [(safe(root / file_pin(pin)['path']), pin['sha256']) for pin in compilation['references']]
        if supplied != actual:
            raise ValueError('Export reference pins must match the replay compilation references')
    if 'compilationDeclarations' in export:
        supplied = export['compilationDeclarations']
        if not isinstance(supplied, dict) or set(supplied) != {'assemblies', 'references'}:
            raise ValueError('Expected pinned compilation declaration assemblies and references')
        for group, pins in compilation_declarations(compilation).items():
            actual = [(safe(root / file_pin(pin)['path']), pin['sha256']) for pin in pins]
            requested = [(safe(export_file.parent / file_pin(pin)['path']), pin['sha256']) for pin in supplied[group]]
            if requested != actual:
                raise ValueError('Export declaration pins must match the replay compilation profile')
    source_pin = file_pin(export['sourceRequest'])
    source_file = safe(export_file.parent/source_pin['path'])
    source = read_spec(source_file, source_pin['sha256'])
    out = new_output(args.output, [manifest, export_file, source_file])
    files, origins = {}, {}

    def copy(base, pin):
        file_pin(pin)
        old = safe(base/pin['path'])
        if old.is_relative_to(out):
            raise ValueError('Replay input overlaps its output')
        rel = 'Inputs/' + pin['sha256'] + '/' + old.name
        dest = inside(out, rel)
        if (old, pin['sha256']) not in origins:
            data = pinned(old, pin['sha256'])
            if rel not in files:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open('xb') as stream:
                    stream.write(data)
            files[rel] = pin['sha256']
            origins[old, pin['sha256']] = rel
        return dict(path=rel, sha256=pin['sha256'])

    if 'sourceAdapter' in source:
        # The adapter's exact signed input remains available alongside the expanded portable request.
        copy(source_file.parent, source['sourceAdapter'])
    source = candidate_corpus.source_inputs(source, source_file.parent, lambda pin: copy(source_file.parent, pin))
    write_json(out/'source.json', source)
    files['source.json'] = hash_file(out/'source.json')
    export['sourceRequest'] = dict(path='source.json', sha256=files['source.json'])
    scope = export['scope']
    if 'runtimeSelection' in recipe:
        from grea.recovery.code.wasm.runtime_selection import expand, source_initializers
        receiver_owners=None
        def read_reached(ids):
            nonlocal receiver_owners
            if receiver_owners is None:
                receiver_owners=candidate_corpus.source_scope_policy(export_file.parent,scope,out,source).receiver_owners
            return source_initializers(out/'source.json',source,ids,receiver_owners=receiver_owners)
        scope, selection = expand(recipe['runtimeSelection'], root, scope, source, source_root=out,
                                  read_archived=read_reached)
        export['scope'] = scope
        write_json(out/'runtime-selection.json', selection)
        files['runtime-selection.json'] = hash_file(out/'runtime-selection.json')
    for name in ('exclusions', 'standardProviders'):
        if name in scope:
            scope[name] = copy(export_file.parent, scope[name])
    compilation['assemblyGraph'] = corpus_closure.assembly_graph(compilation['assemblyGraph'], scope['assemblies'])
    for name in ('references', 'declarationAssemblies', 'declarationReferences'):
        rows = compilation.get(name, [])
        corpus_closure._pinned_files(root, rows, name, required=name != 'declarationReferences')
        compilation[name] = [copy(root, row) for row in rows]
    export['compilationReferences'] = compilation['references']
    export['compilationDeclarations'] = compilation_declarations(compilation)
    write_json(out/'export.json', export)
    files['export.json'] = hash_file(out/'export.json')
    support, seen = [], set()
    for row in compilation.get('supportSources', []):
        if (not isinstance(row, dict) or set(row) != {'assembly', 'path', 'sha256'} or row['assembly'] not in scope['assemblies']
                or Path(row['path']).suffix != '.cs' or (row['assembly'], row['sha256']) in seen):
            raise ValueError('Expected distinct pinned support sources assigned to selected assemblies')
        seen.add((row['assembly'], row['sha256']))
        support.append(dict(assembly=row['assembly'], **copy(root, {k: row[k] for k in ('path','sha256')})))
    compilation['supportSources'] = support
    # Sources the recipe declares a referenced assembly was built from. They are not compiled here and the
    # assembly is not checked against them: the declaration is the recipe's, and the replay records it.
    declared, referenced = [], {Path(row['path']).stem for row in compilation['references']}
    for row in compilation.get('referenceSources', []):
        if (not isinstance(row, dict) or set(row) != {'assembly', 'path', 'sha256'} or row['assembly'] not in referenced
                or Path(row['path']).suffix != '.cs' or (row['assembly'], row['sha256']) in seen):
            raise ValueError('Expected distinct pinned sources assigned to referenced assemblies')
        seen.add((row['assembly'], row['sha256']))
        declared.append(dict(assembly=row['assembly'], **copy(root, {k: row[k] for k in ('path','sha256')})))
    if declared or 'referenceSources' in compilation:
        compilation['referenceSources'] = declared
    # Generation trusts these sources for which members a dependency type has: they must be what is compiled,
    # or what a referenced assembly is declared to be built from.
    if ({row['sha256'] for row in source.get('targetApiBindings', {}).get('sources', [])}
            - {row['sha256'] for row in support} - {row['sha256'] for row in declared}):
        raise ValueError('Target sources named by the source request must be compiled support sources')
    refs = [inside(out, r['path']) for r in compilation['references']]
    for row in compilation.get('providerSurfaces', []):
        for name in ('original', 'review'):
            row[name] = copy(root, row[name])
    corpus_closure.provider_surfaces(out, compilation.get('providerSurfaces', []), refs)
    helpers = {}
    for name in sorted(set(candidate_corpus.RUNTIME_SUPPORT.values())):
        path = Path(candidate_corpus.__file__).resolve().parents[2]/'targets/unity_source'/name
        helpers[name] = copy(path.parent, dict(path=name, sha256=hash_file(path)))
    lock = dict(schemaVersion=1, exportRequest=dict(path='export.json', sha256=files['export.json']),
                sourceAssemblies=scope['assemblies'], runtimeSupport=helpers, compilation=compilation, compiler=compiler,
                generator=generator_identity(), files=files)
    # The runnable lock contains only relative paths. Provenance of the original requests is kept separately.
    write_json(out/'replay-inputs.json', lock)
    write_json(out/'provenance.json', dict(recipe=args.expected_manifest, exportRequest=export_pin['sha256'],
                                          sourceRequest=source_pin['sha256']))
    return dict(status='ok', manifest=str(out/'replay-inputs.json'), sha256=hash_file(out/'replay-inputs.json'),
                files=len(files), sourceAssemblies=len(scope['assemblies']), compiler=compiler)


def locked_manifest(path, expected, compiler):
    lock = read_spec(path, expected)
    if (set(lock) != {'schemaVersion','exportRequest','sourceAssemblies','runtimeSupport','compilation','compiler','generator','files'}
            or lock.get('schemaVersion') != 1):
        raise ValueError('Unsupported corpus replay lock')
    if lock['compiler'] != compiler or lock['generator'] != generator_identity():
        raise ValueError('Corpus generator or Roslyn binaries differ from the frozen inputs')
    root = path.parent
    for name, digest in lock['files'].items():
        if hash_file(inside(root, name)) != digest:
            raise ValueError('Frozen input differs: '+name)

    def check(pin):
        file_pin(pin)
        inside(root, pin['path'])
        if lock['files'].get(pin['path']) != pin['sha256']:
            raise ValueError('Unowned input in corpus replay: '+pin['path'])
        return pin

    export = read_spec(inside(root, check(lock['exportRequest'])['path']), lock['exportRequest']['sha256'])
    if export.get('compilationReferences') != lock['compilation']['references']:
        raise ValueError('Frozen export and compilation reference pins differ')
    if export.get('compilationDeclarations') != compilation_declarations(lock['compilation']):
        raise ValueError('Frozen export and compilation declaration pins differ')
    scope = export['scope']
    if lock['sourceAssemblies'] != scope['assemblies']:
        raise ValueError('Frozen corpus scope differs')
    for name in ('exclusions','standardProviders'):
        if name in scope:
            check(scope[name])
    source_pin = check(export['sourceRequest'])
    source = read_spec(inside(root, source_pin['path']), source_pin['sha256'])
    if 'sourceAdapter' in source:
        raise ValueError('Expected expanded portable source bindings')
    candidate_corpus.source_inputs(source, root, check)
    for group in ('references', 'declarationAssemblies', 'declarationReferences'):
        for pin in lock['compilation'][group]:
            check(pin)
    for row in lock['compilation']['supportSources'] + lock['compilation'].get('referenceSources', []):
        check({k:row[k] for k in ('path','sha256')})
    for row in lock['compilation'].get('providerSurfaces', []):
        check(row['original'])
        check(row['review'])
    for pin in lock['runtimeSupport'].values():
        check(pin)
    return lock


def index_methods(corpus, out, report, root_bodies=None):
    # The full corpus ledger additionally lists every excluded metadata method.
    catalog = corpus/'methods.jsonl'
    if hash_file(catalog) != report['catalogPins']['methods.jsonl']:
        raise ValueError('Method catalog differs from its export receipt')
    output = out/'methods.jsonl'
    records, candidates, statuses = {}, {}, {}
    pending = dict(root_bodies or {})
    with catalog.open(encoding='utf-8') as src:
        for line in src:
            row = json.loads(line)
            if row['category'] not in ('game-business','platform-basic','generated-protocol','runtime-initializer','runtime-dispatch','runtime-ordinary-call'):
                continue
            index = row['metadataMethodIndex']
            if index in records:
                raise ValueError('Duplicate original method index')
            record = {k: row[k] for k in ('metadataMethodIndex','typeIndex','assembly','token','name','status')}
            record.update(sourceBody=row['sourceBody'], fragmentSha256=row.get('fragmentSha256'),
                          gapSha256=hash_value(row['failure']) if row.get('failure') else None)
            expected = pending.pop(str(index), None)
            if expected and any(record[key] != value for key, value in expected.items()):
                raise ValueError(f'Selected runtime root {index} differs from the proven body')
            target = row['target']
            record['candidate'] = target['path'] if target else None
            if target and target['sha256'] != candidates.setdefault(target['path'], target['sha256']):
                raise ValueError('Methods disagree on their candidate file identity')
            records[index] = (json.dumps(record, sort_keys=True, separators=(',', ':'))+'\n').encode()
            statuses[row['status']] = statuses.get(row['status'], 0)+1
    if pending:
        raise ValueError('Selected runtime roots missing from replay: ' + ', '.join(pending))
    if len(records) != report['selectedMethods']:
        raise ValueError('Method comparison denominator differs from the export')
    # Metadata owners (including nested types) may enumerate disjoint method ranges out of order.
    with output.open('xb') as dst:
        dst.writelines(records[index] for index in sorted(records))
    return dict(path=output.name, sha256=hash_file(output), count=len(records), statuses=statuses)


def check_binaries(root, rows, name_field='name'):
    binaries = {}
    for row in rows:
        name = row[name_field]
        path = inside(root, row['path'])
        if name in binaries or path.name != name+'.dll' or hash_file(path) != row['sha256']:
            raise ValueError('Invalid emitted assembly: ' + name)
        binaries[name] = row['sha256']
    return binaries


def compare(current, out, baseline):
    import itertools
    base = safe(baseline)
    prior = json.loads(base.read_bytes())
    if prior['scopeIdentity'] != current['scopeIdentity']:
        raise ValueError('Comparison requires the same original metadata and method selection')
    old = inside(base.parent, prior['methods']['path'])
    if hash_file(old) != prior['methods']['sha256']:
        raise ValueError('Comparison method ledger differs from its receipt')
    changes, total = 0, 0
    diff = out/'method-differences.jsonl'
    with old.open('rb') as a, (out/'methods.jsonl').open('rb') as b, diff.open('x', encoding='utf-8', newline="\n") as delta:
        for left, right in itertools.zip_longest(a, b):
            total += 1
            if left == right:
                continue
            x, y = json.loads(left) if left else {}, json.loads(right) if right else {}
            if any(x.get(k) != y.get(k) for k in ('metadataMethodIndex','assembly','typeIndex','token','name')):
                raise ValueError('Original method identity differs between replay catalogs')
            changes += 1
            delta.write(json.dumps(dict(before=x, after=y), separators=(',', ':'))+'\n')
    old_dlls = check_binaries(base.parent, prior['binaries'])
    new_dlls = check_binaries(out, current['binaries'])
    old_providers = check_binaries(base.parent, prior['providerSurfaces'], 'assembly')
    new_providers = check_binaries(out, current['providerSurfaces'], 'assembly')
    return dict(baselineSha256=hash_file(base), comparedMethods=total, changedMethods=changes, differences=diff.name,
                candidateSourcesIdentical=prior['candidatesSha256'] == current['candidatesSha256'],
                compilerSourcesIdentical=prior['compileSources']['portableSha256'] == current['compileSources']['portableSha256'],
                providerReferencesIdentical=old_providers == new_providers,
                identicalAssemblies=sorted(k for k in old_dlls.keys() & new_dlls.keys() if old_dlls[k] == new_dlls[k]),
                allAssemblyBinariesIdentical=bool(old_dlls) and old_dlls == new_dlls)


def replay(args, compiler, run_tool, *, run_reference_tool=None):
    path = safe(args.manifest)
    root = path.parent
    lock = locked_manifest(path, args.expected_manifest, compiler)
    export = lock['exportRequest']
    inputs = [root] + ([safe(args.compare_to)] if getattr(args, 'compare_to', None) else [])
    out = new_output(args.output, inputs)
    corpus = out/'Corpus'
    report = candidate_corpus.export(SimpleNamespace(manifest=inside(root, export['path']), expected_manifest=export['sha256'],
                                                    output=corpus, jobs=args.jobs, resume=False),
                                     run_tool=run_reference_tool or run_tool)
    receipt = out/'replay.json'
    result = dict(schemaVersion=1, status='partial', inputSha256=args.expected_manifest, compiler=compiler,
                  batches=len(report['batches']), blockedBatches=report['blockedBatches'], corpus='Corpus/corpus.json',
                  supersededReviewedMethods=report['supersededReviewedMethods'],
                  native='not_run', adoptedMethods=0)
    write_json(receipt, result)
    if result['blockedBatches']:
        return dict(result, report=str(receipt))

    request = json.loads((root/export['path']).read_bytes())
    source = json.loads((root/request['sourceRequest']['path']).read_bytes())
    result['scopeIdentity'] = hash_value([source['metadata']['sha256'], request['scope']])
    roots = None
    if 'runtime-selection.json' in lock['files']:
        selection = json.loads(pinned(root/'runtime-selection.json', lock['files']['runtime-selection.json']))
        roots = {**selection.get('ordinaryCallBodies', {}), **selection.get('initializationBodies', {}),
                 **selection.get('archivedDispatchBodies', {}), **selection.get('archivedOrdinaryCallBodies', {}),
                 **selection['rootBodies']}
        for group in ('emittedFactoryCallerBodies','emittedConstructorCallerBodies'):
            for i, pin in selection.get(group, {}).items():
                if roots.setdefault(i, pin) != pin:
                    raise ValueError(f'Emitted caller conflicts with a runtime body: {i}')
        result['runtimeRootMethods'] = selection['rootMethods']
        if 'ordinaryCallBodies' in selection:
            result['runtimeOrdinaryCallMethods'] = sorted(map(int, selection['ordinaryCallBodies']))
        if 'archivedInitializerMethods' in selection:
            result['archivedInitializerMethods'] = selection['archivedInitializerMethods']
        if 'archivedDispatchBodies' in selection:
            result['archivedDispatchMethods']=sorted(map(int,selection['archivedDispatchBodies']))
        if 'archivedOrdinaryCallBodies' in selection:
            result['archivedOrdinaryCallMethods'] = sorted(map(int, selection['archivedOrdinaryCallBodies']))
        if 'initializationBodies' in selection:
            result['runtimeInitializationMethods'] = sorted(map(int, selection['initializationBodies']))
    result['methods'] = index_methods(corpus, out, report, roots)
    candidates = corpus/'Candidates'
    paths = {p.relative_to(corpus).as_posix():hash_file(p) for p in sorted(candidates.rglob('*.cs'))}
    expected_sources = {str(corpus / relative): digest for relative, digest in paths.items()}
    owners = corpus/'owners.jsonl'
    if hash_file(owners) != report['catalogPins']['owners.jsonl']:
        raise ValueError('Owner catalog differs from its receipt')
    exported = set()
    with owners.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            target = row.get('target')
            if target:
                if (paths.get(target['path']) != target['sha256'] or
                        Path(target['path']).parts[:2] != ('Candidates', row['assembly'])):
                    raise ValueError('Candidate differs from its original owner or source hash')
                exported.add(target['path'])
    shared = []
    for row in report['runtimeSupport']:
        name = Path(row['path']).name
        if paths.get(row['path']) != row['sha256'] or lock['runtimeSupport'][name]['sha256'] != row['sha256']:
            raise ValueError('Generated runtime support differs from the frozen source')
        shared.append(str(inside(corpus, row['path'])))
    if len(exported) != report['candidateFiles'] or set(paths) != exported | {r['path'] for r in report['runtimeSupport']}:
        raise ValueError('Native compiler must consume the entire exported source set')
    plan = json.loads((corpus/'plan.json').read_bytes())
    if hash_file(corpus/'plan.json') != report['catalogPins']['plan.json']:
        raise ValueError('Source owner plan differs from its export receipt')
    result.update(candidateFiles=len(exported), candidatesSha256=hash_value(paths),
                  selectedTypes=report['selectedTypes'], skippedTypeOwners=plan['oversizedOrMissingParentTypes'])
    if not exported:
        result['reason'] = 'The selected scope produced no candidate source files'
        write_json(receipt, result)
        return dict(result, report=str(receipt))
    spec = dict(lock['compilation'])
    spec.pop('referenceSources', None)
    assembly_roots = {name: [str(inside(candidates, name))] for name in lock['sourceAssemblies'] if (candidates/name).is_dir()}
    for row in spec.pop('supportSources'):
        relative = Path('Support')/row['assembly']/row['sha256']/Path(row['path']).name
        dest = inside(out, relative.as_posix())
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(pinned(inside(root, row['path']), row['sha256']))
        expected_sources[str(dest)] = row['sha256']
        assembly_roots.setdefault(row['assembly'], []).append(str(dest))

    def absolute(pin):
        return dict(path=str(inside(root, pin['path'])), sha256=pin['sha256'])
    for group in ('references','declarationAssemblies','declarationReferences'):
        spec[group] = [absolute(pin) for pin in spec[group]]
    spec['providerSurfaces'] = [dict(row, original=absolute(row['original']), review=absolute(row['review']))
                                for row in spec.get('providerSurfaces', [])]
    spec.update(schemaVersion=1, assemblies=[dict(name=k, roots=v) for k,v in sorted(assembly_roots.items())], sharedSourceRoots=shared)
    compilation = out/'compile-request.json'
    write_json(compilation, spec)
    closed = corpus_closure.close(SimpleNamespace(manifest=compilation, expected_manifest=hash_file(compilation), output=out/'Compilation'),
                                  run_tool=run_tool, corpus_root=out)
    used_compiler = closed['tool']['toolchain']
    if {k:used_compiler[k] for k in compiler} != compiler:
        raise ValueError('Executed compiler differs from the frozen toolchain')
    compiler_report = closed['toolReport']
    actual = json.loads(pinned(inside(out/'Compilation', compiler_report['path']), compiler_report['sha256']))
    if actual['sourceHashes'] != expected_sources:
        raise ValueError('Roslyn consumed different candidate or support sources than the verified export')
    binaries = [dict(r, path='Compilation/'+r['path']) for r in closed['binaries']]
    check_binaries(out, binaries)
    surfaces = [dict(r, path='Compilation/'+r['path']) for r in closed['providerSurfaces']]
    check_binaries(out, surfaces, 'assembly')
    missing = sorted({r['name'] for r in spec['assemblyGraph']} - {r['name'] for r in binaries})
    result.update(closure='Compilation/closure.json', compileSources=closed['sources'], remainingErrors=closed['remainingErrors'],
                  initialErrors=closed['iterations'][0]['errors'], declarations=closed['declarations']['types'],
                  binaries=binaries, providerSurfaces=surfaces, missingAssemblies=missing,
                  status='ok' if closed['status'] == 'closed' and not missing and not result['skippedTypeOwners'] else 'partial')
    if result['status'] == 'ok' and {r['name'] for r in result['binaries']} != {r['assembly'] for r in closed['assemblyDefinitions']}:
        raise ValueError('Missing emitted assembly in a closed compilation')
    locked_manifest(path, args.expected_manifest, compiler)
    if getattr(args, 'compare_to', None):
        result['comparison'] = compare(result, out, args.compare_to)
        proof = result['comparison']
        if not (proof['changedMethods'] == 0 and proof['candidateSourcesIdentical'] and proof['compilerSourcesIdentical']
                and proof['allAssemblyBinariesIdentical'] and proof['providerReferencesIdentical']):
            result['status'] = 'partial'
    write_json(receipt, result)
    return dict(status=result['status'], report=str(receipt), candidateFiles=result['candidateFiles'],
                methods=result['methods']['count'], remainingErrors=result['remainingErrors'], assemblies=len(result['binaries']),
                comparison=result.get('comparison'))
