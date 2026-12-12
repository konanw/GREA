"""Close the declarations of an exported candidate corpus; never adopt it.

A candidate corpus contains the owners inside the selected scope. Types it
references outside that scope (excluded features, embedded third-party code,
platform SDKs) have no source, so the corpus cannot be compiled as a whole.
This step compiles one diagnostic context per source assembly and renders the
missing types from pinned declaration assemblies as declaration-only C#:
exact signatures, every body throws. It records the assembly references the
bodies actually need and writes matching Unity assembly definitions.

Nothing is executed or recovered here. A closed corpus is a compilation
result, not a behaviour, Play Mode or adoption receipt.
"""
import hashlib
import json
import re
import unicodedata
from pathlib import Path, PureWindowsPath

from grea.kernel.io import encoded, inside, safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned

TOOL = 'CandidateCorpusClosure.cs'
MAX_ASSEMBLIES = 64
MAX_SOURCES = 200_000
MAX_REFERENCES = 1024
DEEP_NESTING = 128
PREDEFINED_ASSEMBLIES = frozenset(('Assembly-CSharp', 'Assembly-CSharp-firstpass', 'Assembly-CSharp-Editor', 'Assembly-CSharp-Editor-firstpass'))
_KEYS = {'schemaVersion', 'assemblies', 'sharedSourceRoots', 'references', 'declarationAssemblies',
         'declarationReferences', 'defines', 'maxIterations', 'assemblyGraph', 'providerSurfaces'}


def tool_source():
    path = Path(__file__).resolve().parents[2] / 'targets' / 'unity_source' / TOOL
    return path.read_text(encoding='utf-8') + '\n' + path.with_name('CorpusProviderSurface.cs').read_text(encoding='utf-8')


def _implicit_reference(name):
    return (name in ('UnityEngine', 'UnityEditor', 'mscorlib', 'netstandard') or name.endswith('Module')
            or name.startswith(('System', 'Microsoft.', 'Mono.')))


def _check_assembly_name(name, seen):
    if (not isinstance(name, str) or not name or name.endswith((' ', '.'))
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', name) or PureWindowsPath(name + '.asmdef').is_reserved()):
        raise ValueError(f'Unsafe assembly name: {name!r}')
    key = unicodedata.normalize('NFC', name).casefold()
    if key in seen:
        raise ValueError(f'Duplicate assembly name: {name!r}')
    seen.add(key)


def assembly_definitions(rows):
    """Unity assembly definitions that mirror the diagnostic compilations.

    Yields ``(name, definition or None, row)``. Engine modules and the base class
    library are implicit; other used references are listed by name so package
    definitions resolve (precompiled plugins are referenced automatically).
    Unity's predefined assemblies get no definition and only see definitions
    that are auto-referenced, so their direct references are marked as such.
    """
    def wanted(row):
        return sorted(set(row['references']) | {n for n in row.get('usedTargetReferences', []) if not _implicit_reference(n)})
    seen = set()
    for row in rows:
        _check_assembly_name(row['name'], seen)
    automatic = {name for row in rows if row['name'] in PREDEFINED_ASSEMBLIES for name in wanted(row)}
    for row in rows:
        if row['name'] in PREDEFINED_ASSEMBLIES:
            yield row['name'], None, row
        else:
            yield row['name'], dict(name=row['name'], references=wanted(row), allowUnsafeCode=bool(row.get('unsafeCode', True)),
                                    autoReferenced=row['name'] in automatic, overrideReferences=False), row


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pinned_files(base, rows, label, *, required):
    if not isinstance(rows, list) or len(rows) > MAX_REFERENCES or (required and not rows):
        raise ValueError(label + ' requires a bounded list of pinned files')
    result = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'path', 'sha256'}:
            raise ValueError(label + ' entries require exactly path and sha256')
        path = safe(base / row['path'])
        pinned(path, row['sha256'])
        result.append(path)
    if len({p.stem for p in result}) != len(result):
        raise ValueError(label + ' contains duplicate assembly names')
    return result


def _sources(base, roots, label):
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        raise ValueError(label + ' requires source root paths')
    files = []
    for root in roots:
        path = safe(base / root)
        if path.is_dir():
            files += sorted(safe(p) for p in path.rglob('*.cs') if p.is_file())
        elif path.is_file() and path.suffix == '.cs':
            files.append(path)
        else:
            raise ValueError(label + ' root is not a C# file or directory: ' + root)
    return files


def assembly_graph(rows, selected):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ASSEMBLIES:
        raise ValueError('A bounded assembly graph is required')
    graph, seen = {}, set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'name', 'projectReferences'}:
            raise ValueError('Expected an assembly name and its direct project references')
        name, refs = row['name'], row['projectReferences']
        _check_assembly_name(name, seen)
        if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs) or len(refs) != len(set(refs)):
            raise ValueError('Invalid project references for ' + name)
        graph[name] = sorted(refs)
    if not set(selected) <= graph.keys() or any(set(refs) - graph.keys() for refs in graph.values()):
        raise ValueError('Source assembly or project reference is absent from the pinned graph')
    done = set()

    def visit(name, visiting):
        if name in visiting:
            raise ValueError('Cyclic assembly graph: ' + name)
        if name not in done:
            for dep in graph[name]:
                visit(dep, visiting | {name})
            done.add(name)
    for name in graph:
        visit(name, set())
    return [dict(name=name, projectReferences=graph[name]) for name in sorted(graph)]


def provider_surfaces(base, rows, references):
    if not isinstance(rows, list) or len(rows) > MAX_ASSEMBLIES:
        raise ValueError('Expected a bounded provider surface list')
    targets = {p.stem: p for p in references}
    result, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'assembly', 'original', 'review', 'types'}:
            raise ValueError('A provider surface requires explicit original declarations, review and types')
        name = row['assembly']
        _check_assembly_name(name, seen)
        types = row['types']
        if (name not in targets or not isinstance(types, list) or not 1 <= len(types) <= 128 or
                not all(isinstance(t, str) and re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:`[1-9][0-9]*)?', t) for t in types)
                or len(set(types)) != len(types)):
            raise ValueError('Invalid visibility migration for ' + name)
        original, = _pinned_files(base, [row['original']], 'Original provider declarations', required=True)
        review = row['review']
        if not isinstance(review, dict) or set(review) != {'path', 'sha256'} or not pinned(safe(base/review['path']), review['sha256']).strip():
            raise ValueError('Pinned nonempty provider migration review required')
        result.append(dict(target=str(targets[name]), targetSha256=_digest(targets[name]), original=str(original),
                           originalSha256=row['original']['sha256'], reviewSha256=review['sha256'], types=sorted(types)))
    return result


def close(args, *, run_tool, corpus_root=None):
    """Validate the pinned request, run the Roslyn closure tool and write the receipt.

    ``run_tool(source_text, request_path)`` is supplied by the caller that owns
    the local .NET toolchain; it returns the tool identity.
    """
    manifest = safe(args.manifest)
    raw = pinned(manifest, args.expected_manifest)
    if len(raw) > 8 * 1024 ** 2:
        raise ValueError('Corpus closure request exceeds budget')
    spec = json.loads(raw)
    if (not isinstance(spec, dict) or set(spec) - _KEYS or spec.get('schemaVersion') != 1
            or not {'assemblies', 'references', 'declarationAssemblies'} <= set(spec)):
        raise ValueError('Explicit corpus assemblies, target references and declaration assemblies required')
    base = manifest.parent
    rows = spec['assemblies']
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ASSEMBLIES:
        raise ValueError('1..%d source assemblies required' % MAX_ASSEMBLIES)
    assemblies, seen, total = [], set(), 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'name', 'roots'}:
            raise ValueError('Each source assembly requires a unique name and source roots')
        _check_assembly_name(row['name'], seen)
        files = _sources(base, row['roots'], 'Assembly ' + row['name'])
        if not files:
            raise ValueError('Source assembly has no C# files: ' + row['name'])
        total += len(files)
        assemblies.append(dict(name=row['name'], sources=files))
    shared = _sources(base, spec.get('sharedSourceRoots', []), 'Shared sources')
    if total + len(shared) * len(assemblies) > MAX_SOURCES:
        raise ValueError('Corpus closure source budget exceeded')
    owned = [str(p) for a in assemblies for p in a['sources']]
    source_paths = owned + [str(p) for p in shared]
    if len(set(source_paths)) != len(source_paths):
        raise ValueError('A source file belongs to more than one assembly')
    references = _pinned_files(base, spec['references'], 'Target references', required=True)
    declarations = _pinned_files(base, spec['declarationAssemblies'], 'Declaration assemblies', required=True)
    context = _pinned_files(base, spec.get('declarationReferences', []), 'Declaration references', required=False)
    provided = {p.stem for p in references} & {p.stem for p in declarations}
    if provided:
        raise ValueError('Declaration assemblies already provided by target references: ' + ', '.join(sorted(provided)))
    defines = spec.get('defines', [])
    limit = spec.get('maxIterations', 16)
    if (not isinstance(defines, list) or len(defines) > 64 or not all(isinstance(d, str) and d.isidentifier() for d in defines)
            or type(limit) is not int or not 1 <= limit <= 64):
        raise ValueError('Invalid defines or iteration budget')

    roots = [safe(base / root) for row in rows for root in row['roots']] + [safe(base / root) for root in spec.get('sharedSourceRoots', [])]
    out = new_output(args.output, [manifest, *roots])
    request = out / 'tool-request.json'
    extra = {}
    if 'assemblyGraph' in spec:
        extra['assemblyGraph'] = assembly_graph(spec['assemblyGraph'], [a['name'] for a in assemblies])
    if 'providerSurfaces' in spec:
        extra['providerSurfaces'] = provider_surfaces(base, spec['providerSurfaces'], references)
    if corpus_root:
        extra.update(emitAssemblies=True, logicalPaths={p: Path(p).relative_to(corpus_root).as_posix() for p in source_paths})
    write_json(request, dict(**extra, output=str(out), maxIterations=limit, defines=defines,
                             references=[str(p) for p in references],
                             assemblies=[dict(name=a['name'], sources=[str(p) for p in a['sources']]) for a in assemblies],
                             sharedSources=[str(p) for p in shared],
                             declarationAssemblies=[str(p) for p in declarations],
                             declarationReferences=[str(p) for p in context]))
    source = tool_source()
    tool = run_tool(source, request)
    report_path = out / 'closure-report.json'
    if not report_path.is_file():
        raise ValueError('Corpus closure tool produced no report')
    report = json.loads(report_path.read_text(encoding='utf-8'))

    compiled = report['sourceHashes']
    if set(compiled) != set(source_paths):
        raise ValueError('Compiler input inventory differs from the requested sources')
    rolled = hashlib.sha256()
    for item in sorted(source_paths):
        if compiled[item] != _digest(safe(item)):
            raise ValueError(f'Source changed during compilation: {item}')
        rolled.update(item.encode() + b'\0' + compiled[item].encode() + b'\n')

    definitions = []
    for name, definition, row in assembly_definitions(report['assemblies']):
        entry = dict(assembly=name, closureOnly=row['closureOnly'], referencesObservedInBodies=row['referencesObservedInBodies'],
                     usedTargetReferences=[n for n in row.get('usedTargetReferences', []) if not _implicit_reference(n)])
        if definition is None:
            # Unity compiles these names itself; their sources go under Assets without a definition.
            entry.update(predefined=True, path=None, requiredReferences=sorted(set(row['references']) | set(entry['usedTargetReferences'])),
                         allowUnsafeCodeRequired=bool(row.get('unsafeCode', False)))
        else:
            path = inside(out / 'AssemblyDefinitions', name + '.asmdef')
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as stream:
                stream.write(encoded(definition))
            entry.update(predefined=False, path=str(path.relative_to(out)), sha256=_digest(path))
        definitions.append(entry)
    declared = sorted(p for p in (out / 'DeclarationClosure').rglob('*.cs')) if (out / 'DeclarationClosure').is_dir() else []
    receipt = dict(
        schemaVersion=1, status=report['status'], report=str(out / 'closure.json'),
        request=dict(path=str(manifest), sha256=args.expected_manifest),
        sources=dict(assemblies=len(assemblies), files=total, sharedFiles=len(shared), sha256=rolled.hexdigest()),
        tool=dict(name=TOOL, sha256=hashlib.sha256(source.encode('utf-8')).hexdigest(), toolchain=tool),
        declarations=dict(types=len(report['declarations']), files=len(declared), byAssembly=report['declarationsByAssembly'],
                          root='DeclarationClosure', closureOnlyAssemblies=sorted(r['name'] for r in report['assemblies'] if r['closureOnly'])),
        assemblyDefinitions=definitions,
        iterations=report['iterations'],
        remainingErrors=report['remainingErrors'], remainingFiles=report['remainingFiles'],
        remainingByCode=[dict(code=r['code'], count=r['count'], files=r['files'], example=r['example']) for r in report['remainingByCode']],
        unresolvedNames=report['unresolvedNames'],
        # Unity's compiler runs with a smaller stack than this diagnostic compilation.
        deepNesting=[dict(assembly=r['name'], depth=r['deepestNesting']['depth'], file=r['deepestNesting']['file'])
                     for r in report['assemblies'] if r.get('deepestNesting', {}).get('depth', 0) > DEEP_NESTING],
        toolReport=dict(path='closure-report.json', sha256=_digest(report_path)),
        native='not_run', adoptedMethods=0, formalProjectChanged=False,
        limitations=[
            'Declarations carry exact signatures from the pinned declaration assemblies; every declared body throws and none is recovered logic.',
            'One diagnostic compilation per source assembly with the listed references; this is not a Unity import, Play Mode or adoption receipt.',
            'Declaration-only assemblies stand in for providers that were not supplied as target references; supply the real provider to run their members.',
            'Remaining errors are reported with their codes and are not hidden by generated declarations.',
            'Bodies nested deeper than %d braces are listed in deepNesting: a host compiler with a smaller stack may reject them (CS8078) although this compilation accepts them.' % DEEP_NESTING,
        ])
    if corpus_root:
        receipt['binaries'] = report['binaries']
        generated = {p.relative_to(out).as_posix(): _digest(p) for p in declared}
        if generated != report['generatedSourceHashes']:
            raise ValueError('Generated declarations differ from the sources Roslyn compiled')
        logical = {extra['logicalPaths'][p]: compiled[p] for p in source_paths}
        logical.update(generated)
        receipt['sources']['portableSha256'] = hashlib.sha256(encoded(sorted(logical.items()))).hexdigest()
    if 'providerSurfaces' in extra:
        receipt['providerSurfaces'] = report['providerSurfaces']
    write_json(out / 'closure.json', receipt)
    return receipt
