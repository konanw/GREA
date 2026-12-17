"""Exact-byte resource consumers after all selected compiler code is retained.

This is a new owning selection, never an omission claim about the parent export.
Unselected code and retained non-MonoScript support remain explicitly accounted
for in pinned semantic/native lineage. Ordinary intake still checks the result.
"""
from copy import deepcopy
from pathlib import Path

from grea.kernel.candidate_snapshot import snapshot, verify
from grea.kernel.errors import DevelopmentError, fail
from grea.kernel.io import read, safe, write_json
from grea.kernel.legacy_names import INTAKE_BATCH_NAMESPACE
from grea.kernel.output_limits import copy_verified, digest_file
from . import __version__
from .implementation import identity
from .intake import COMPILER, guid, preview
from .intake_binding_dependencies import closure, document
from .intake_contract import validate_spec

ROOT = 'Analysis/GreaDevelopmentIntakeBindings/'


def _bad(path, message):
    fail('INTAKE_CONSUMER_SELECTION', str(path), message)


def _pin(path, expected):
    file = safe(path)
    if file.is_symlink() or not file.is_file() or digest_file(file) != expected:
        _bad(path, 'Existing dependency proof or retained compiler input changed')


def _inputs(incoming, files, manifest_sha, evidence, spec):
    if (evidence.get('contract') != 'grea-development-intake-dependencies/1'
            or evidence.get('implementationSha256') != identity()
            or evidence.get('candidateManifestSha256') != manifest_sha
            or evidence.get('blockingInputs') or evidence.get('dependencyGroups')
            or spec.get('newScripts') or spec.get('candidateManifestSha256') != manifest_sha):
        _bad(incoming, 'Current exact candidate analysis with no new or unresolved compiler inputs required')
    for area in ('contextPins', 'retainedCompilerPins'):
        for path, expected in evidence[area].items():
            _pin(path, expected)
    for row in evidence['targetMetadata'].values():
        _pin(row['path'], row['sha256'])
    semantic_pin = evidence['semanticReport']
    _pin(semantic_pin['path'], semantic_pin['sha256'])
    semantic = document(safe(semantic_pin['path']))
    if semantic.get('status') != 'ok' or semantic.get('unknownCompileInputs'):
        _bad(semantic_pin['path'], 'Resolved original source semantics required')
    graph, semantic_rows = {}, {}
    for assembly in semantic['assemblies']:
        for source in assembly['sources']:
            if source['path'] not in files or files[source['path']]['sha256'] != source['sha256']:
                _bad(source['path'], 'Semantic source differs from parent inventory')
        for row in assembly['sourceSemantics']:
            if row['path'] in graph:
                _bad(row['path'], 'One semantic compilation scope required')
            semantic_rows[row['path']] = row
            graph[row['path']] = {dep['path'] for dep in row['dependencies']}
    compiler = {p for p in files if p.startswith('Assets/') and Path(p).suffix.lower() in COMPILER}
    scripts = {p for p in compiler if p.endswith('.cs')}
    rows = evidence['compilerClassifications']
    classified = {row['path']: row for row in rows}
    if len(classified) != len(rows) or set(classified) != scripts:
        _bad(incoming, 'Every parent C# source needs one exact classification')
    by_guid = {guid(read(incoming / (p + '.meta')), p): p for p in scripts}
    oracle = document(incoming / (ROOT + 'serialized-oracle.json'))
    roots = {by_guid[prop['reference']['guid']]
             for prefab in oracle['prefabs'] for owner in prefab['owners']
             for prop in owner['properties'] if prop['path'] == 'm_Script'
             and prop.get('reference') and prop['reference']['guid'] in by_guid}
    selected = closure(roots, graph)
    if (set(evidence['selectedNativeRoots']) != roots
            or set(evidence['selectedCompilerClosure']) != selected
            or any(p not in semantic_rows or semantic_rows[p]['unresolved'] for p in selected)):
        _bad(incoming, 'Selected closure must equal the actual native roots and resolved semantic graph')
    retained = []
    deferred = []
    support = []
    for path, row in classified.items():
        if (row['sha256'] != files[path]['sha256'] or row['inSelectedClosure'] != (path in selected)
                or row.get('lateBoundDependencies')):
            _bad(path, 'Exact source identity, closure membership and resolved dependencies required')
        category = row['category']
        if category == 'retained_script_same_identity' and path in selected:
            retained.append(row['externalScriptDeclaration'])
        elif category == 'retained_compiler_support' and path in selected:
            item = row['retainedSupport']
            if not item.get('types') or not item.get('target') or not item.get('assembly'):
                _bad(path, 'Retained support needs actual source and compiled type identities')
            pins = evidence['retainedCompilerPins']
            matches = [p for p, h in pins.items() if h == files[path]['sha256']
                       and Path(p).as_posix().endswith('/' + item['target'])]
            if len(matches) != 1:
                _bad(path, 'Retained compiler support must have one exact target source pin')
            if (matches[0] + '.meta' not in pins or item['asmdef'] not in pins
                    or item['assembly'] not in evidence['targetMetadata']):
                _bad(path, 'Retained support metadata, assembly definition and compiled snapshot required')
            support.append(dict(path=path, sha256=files[path]['sha256'], retained=item,
                                policy='retained target dependency; not imported and not a MonoScript omission'))
        elif category == 'editor_only_importer_scope' and path not in selected and row['scope']['editorOnly']:
            deferred.append(dict(path=path, category=category, sha256=files[path]['sha256']))
        elif category == 'outside_selected_static_dependency_closure' and path not in selected:
            deferred.append(dict(path=path, category=category, sha256=files[path]['sha256']))
        elif category not in ('verified_retained_script_binding', 'preparation_replaced_original_script'):
            _bad(path, 'Unverified compiler classifications cannot be removed from a consumer')
    result = deepcopy(spec)
    declared = {r['source']: r for r in result['externalScripts']}
    for row in retained:
        if row['source'] in declared and declared[row['source']] != row:
            _bad(row['source'], 'Explicit and observed retained declarations disagree')
        if row['source'] not in declared:
            result['externalScripts'].append(row)
            declared[row['source']] = row
    chosen = set(declared) | {r['path'] for r in result['omittedCompilerInputs']}
    removed = {r['path'] for r in deferred + support}
    if chosen & removed or chosen | removed != compiler:
        _bad(incoming, 'Exact compiler partition required; unsupported assembly inputs remain blocked')
    for path in selected - {r['path'] for r in support}:
        if path not in declared:
            _bad(path, 'Every selected MonoScript requires an actual retained declaration')
    return result, chosen, removed, deferred, support


def select(candidate, target, spec, dependency_report, output, *, package_evidence=None,
           expected_package_evidence=None):
    incoming, manifest, files, manifest_sha = snapshot(candidate)
    verify(incoming, files)
    evidence_path = safe(dependency_report)
    evidence = document(evidence_path)
    result, chosen, removed, deferred, support = _inputs(incoming, files, manifest_sha, evidence, spec)
    leaf = ROOT + 'selected-consumer-lineage.json'
    if leaf in files:
        _bad(leaf, 'A selected consumer cannot replace an existing lineage file')
    # The caller owns this new output; neither the parent export nor target is edited.
    out = Path(output)
    if out.exists():
        _bad(out, 'New independent selection output required')
    for protected in (incoming, safe(target)):
        if out == protected or out.is_relative_to(protected) or protected.is_relative_to(out):
            _bad(out, 'Independent selected consumer required')
    out.mkdir(parents=True)
    view = out / 'candidate'
    view.mkdir()
    dropped = removed | {p + '.meta' for p in removed}
    inventory = []
    for path, pin in sorted(files.items()):
        if path in dropped:
            continue
        copy_verified(incoming / path, view / path, pin['sha256'], pin['bytes'])
        inventory.append(dict(pin, path=path, owner='generated'))
    lineage = dict(parentCandidate=str(incoming), parentManifestSha256=manifest_sha,
                   dependencyEvidence=str(evidence_path), dependencyEvidenceSha256=digest_file(evidence_path),
                   selectedCompilerInputs=sorted(chosen), deferredCompilerInputs=deferred,
                   retainedCompilerSupport=support,
                   policy='exact native/semantic resource selection; parent unchanged; deferred sources not adopted; no native or gameplay acceptance')
    write_json(view / leaf, lineage)
    inventory.append(dict(path=leaf, sha256=digest_file(view / leaf), bytes=(view / leaf).stat().st_size, owner='generated'))
    doc = {k: v for k, v in manifest.items() if k not in ('files', '_manifestName', 'limits', 'namespace', 'producer', 'selection')}
    doc.update(namespace=INTAKE_BATCH_NAMESPACE + manifest_sha + '/resource-consumer', scopeMode='selection',
               files=inventory, producer=dict(name='grea', version=__version__, implementationSha256=identity()),
               selection=lineage)
    write_json(view / 'manifest.json', doc)
    _, _, view_files, view_sha = snapshot(view)
    verify(view, view_files)
    result['candidateManifestSha256'] = view_sha
    result['evidence'].extend([dict(path=str(evidence_path), sha256=digest_file(evidence_path)),
                               dict(path=str(view / leaf), sha256=digest_file(view / leaf))])
    validate_spec(result)
    write_json(out / 'intake-spec.json', result)
    try:
        plan = preview(view, target, out / 'intake-spec.json', out / 'consumer-plan', package_evidence, expected_package_evidence)
        status = 'planned'
    except DevelopmentError as error:
        plan = dict(status=error.status, error=error.as_dict())
        status = error.status
    verify(incoming, files)
    return dict(status=status, candidate=str(view), candidateManifestSha256=view_sha,
                spec=str(out / 'intake-spec.json'), specSha256=digest_file(out / 'intake-spec.json'),
                intakePlan=plan, deferredCompilerInputs=len(deferred), retainedCompilerSupport=len(support),
                parentCandidateUnchanged=True, targetWrites=False, native='not_run')
