"""Audit complete pinned draft corpora; count source identities, never error lines."""
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
import os
from grea.recovery.io import safe, read, load, sha, write_json, new_output
from grea.recovery.sources.compiled import fail


def audit(manifest, expected_manifest, output, *, compile_runner=None):
    """``compile_runner(root, mode, assemblies) -> (response, identity)`` runs requested compiler audits."""
    request_path = safe(manifest)
    raw = read(request_path)
    if sha(raw) != expected_manifest:
        fail('CODE_DRAFT_AUDIT_IDENTITY', str(manifest), 'Request SHA differs')
    request = load(raw)
    specification = request.get('compiler')
    profile = specification.get('profile', False) if isinstance(specification, dict) else False
    if type(profile) is not bool:
        fail('CODE_DRAFT_AUDIT_INPUT', 'compiler.profile', 'Expected a boolean profile switch')
    if specification is not None and compile_runner is None:
        fail('CODE_DRAFT_AUDIT_INPUT', 'compiler', 'Compiler audit requested but no compiler runner was supplied')
    candidates = request.get('candidates')
    if request.get('schemaVersion') != 1 or not isinstance(candidates, list) or not 1 <= len(candidates) <= 64:
        fail('CODE_DRAFT_AUDIT_INPUT', '$', 'Expected 1..64 pinned source candidates')
    totals, statuses, ownership = Counter(), Counter(), Counter()
    issues = defaultdict(lambda: dict(functions=set(), methods=set(), fields=set(), files=set(), examples=[]))
    sources, seen = [], set()
    csharp_inputs = []
    emission_sources = []
    omissions = {'unsupported_expression', 'unsupported_statement', 'renderer_budget_omission',
                 'method_body_missing', 'empty_draft_body_blocked', 'statement_renderer_recovery',
                 'ast_fragment_unavailable', 'renderer_exception', 'destructuring_local_omitted'}
    for candidate in candidates:
        root = safe(candidate['path'])
        manifest_raw = read(root/'manifest.json', max_bytes=128*1024**2)
        if sha(manifest_raw) != candidate['manifestSha256']:
            fail('CODE_DRAFT_AUDIT_IDENTITY', str(root), 'Candidate manifest differs')
        inventory = load(manifest_raw)
        if inventory.get('candidateKind') != 'full-source-csharp-drafts':
            fail('CODE_DRAFT_AUDIT_INPUT', str(root), 'Expected whole-source C# draft candidate')
        files = {}
        for item in inventory['files']:
            path = item['path'];parts = PurePosixPath(path).parts
            if not parts or str(PurePosixPath(path)) != path or path.startswith('/') or any(x in ('.','..') for x in parts) or '\\' in path or path in files:
                fail('CODE_DRAFT_AUDIT_PATH', path, 'Invalid or duplicate owned path')
            current = root
            for part in parts:
                current /= part
                if current.is_symlink():fail('CODE_DRAFT_AUDIT_PATH', path, 'Symlinks are not evidence')
            data = read(current, max_bytes=128*1024**2)
            if len(data) != item['bytes'] or sha(data) != item['sha256']:
                fail('CODE_DRAFT_AUDIT_DRIFT', path, 'Owned candidate bytes differ')
            files[path] = item
            if path.endswith('.cs'):
                csharp_inputs.append((current, item['sha256']))
                totals['csharpFiles'] += 1;totals['csharpBytes'] += len(data)
                totals['csharpLines'] += len(data.splitlines())
        reports = [x for x in files if x.endswith('/csharp-drafts.json')]
        if len(reports) != 1:fail('CODE_DRAFT_AUDIT_INPUT', str(root), 'One full-source report required')
        # Full-corpus ownership/call indexes are larger than individual detail
        # pages. Keep a separate bounded budget, without raising global readers.
        report = load(read(root/reports[0], max_bytes=128*1024**2), max_nodes=8_000_000)
        source = report['source']['sha256']
        if source in seen:fail('CODE_DRAFT_AUDIT_DUPLICATE', source, 'Do not count one source twice')
        seen.add(source)
        emission_sources.append((root, report))
        totals['indexedMethodsInSource'] += report['coverage']['indexedMethodsInSource']
        totals['indexedMethodsExcluded'] += report['coverage'].get('indexedMethodsExcluded', 0)
        totals['indexedMethodsExported'] += report['coverage']['indexedMethodFunctionsEmitted']
        ownership['literalClasses'] += sum(bool(r.get('classId')) for r in report['classes'])
        ownership['unresolvedOwnerGroups'] += sum(not r.get('classId') for r in report['classes'])
        source_rows = source_methods = 0
        identities = set()
        for part_path in sorted(p for p in files if '/Details/Part' in p and p.endswith('.json')):
            part = load(read(root/part_path, max_bytes=128*1024**2))
            for row in part['records']:
                record = row.get('record')
                if record not in ('function', 'field'):continue
                rid = row.get('methodId') if record == 'function' else row.get('fieldId')
                if not isinstance(rid, str) or (record, rid) in identities:
                    fail('CODE_DRAFT_AUDIT_DUPLICATE', str(rid), 'Each source function/field must have exactly one detail record')
                identities.add((record, rid))
                key = source + ':' + str(rid)
                codes = {str(d.get('code', 'unspecified')) for d in row.get('diagnostics', [])}
                indexed = record == 'function' and row.get('kind') == 'indexed_method'
                if record == 'function':
                    source_rows += 1;source_methods += indexed
                    status = row.get('status')
                    quality = ('source_excerpt_fallback' if status == 'fallback_original_source_excerpt' else
                               'embedded_unverified' if status == 'embedded_in_owner' else
                               'body_with_omissions' if codes & omissions else
                               'body_with_diagnostics' if codes else 'body_without_diagnostics_unverified')
                    statuses[quality] += 1
                    if indexed:statuses['indexed:'+quality] += 1
                for code in codes:
                    issue = issues[code]
                    issue['functions' if record == 'function' else 'fields'].add(key)
                    if indexed:issue['methods'].add(key)
                    if row.get('targetPath'):issue['files'].add(source+':'+row['targetPath'])
                    if len(issue['examples']) < 4:
                        issue['examples'].append(dict(sourceSha256=source,sourceId=rid,sourceName=row.get('sourceName'),
                                                      targetPath=row.get('targetPath'),detailsPath=part_path))
        if source_methods != report['coverage']['indexedMethodFunctionsEmitted'] or source_rows != report['coverage']['functionsMapped']:
            fail('CODE_DRAFT_AUDIT_COVERAGE', source, 'Detail records do not cover the complete exported source inventory')
        totals['functionRecordsExported'] += source_rows
        sources.append(dict(path=str(root),sourceSha256=source,manifestSha256=candidate['manifestSha256'],coverage=report['coverage']))
    ranked = [dict(code=code,affectedIndexedMethods=len(r['methods']),affectedFunctions=len(r['functions']),
                   affectedFields=len(r['fields']),affectedFiles=len(r['files']),examples=r['examples']) for code,r in issues.items()]
    ranked.sort(key=lambda r:(-r['affectedIndexedMethods'],-r['affectedFunctions'],-r['affectedFields'],r['code']))
    if totals['indexedMethodsExported']+totals['indexedMethodsExcluded'] != totals['indexedMethodsInSource']:
        fail('CODE_DRAFT_AUDIT_COVERAGE', '$', 'Source denominator not closed')
    compiler = None
    if request.get('compiler') is not None:
        specification = request['compiler']
        references = specification.get('references')
        if not isinstance(references, list) or not 1 <= len(references) <= 1024 or not csharp_inputs:
            fail('CODE_DRAFT_AUDIT_INPUT', 'compiler.references', 'Expected pinned local references and nonempty C# corpus')
        paths = []
        for reference in references:
            path = safe(reference['path'])
            if sha(read(path, max_bytes=128*1024**2)) != reference['sha256']:
                fail('CODE_DRAFT_AUDIT_IDENTITY', str(path), 'Compiler reference differs')
            paths.append(str(path))
        common = Path(os.path.commonpath([str(p.parent) for p, _ in csharp_inputs]))
        assemblies = [dict(name='FullDraftAudit', sources=[str(p) for p, _ in csharp_inputs],
                           references=paths, defines=[], languageVersion='latest')]
        response, toolchain = compile_runner(common, 'syntax-audit-profile' if profile else 'syntax-audit-summary', assemblies)
        for path, expected in csharp_inputs:
            if sha(read(path, max_bytes=128*1024**2)) != expected:
                fail('CODE_DRAFT_AUDIT_DRIFT', str(path), 'Candidate changed during compiler audit')
        if len(response['files']) != len(csharp_inputs):
            fail('CODE_DRAFT_AUDIT_COVERAGE', '$', 'Compiler did not cover every C# file')
        syntax = Counter()
        for item in response['files']:
            syntax.update({d['code']: d['count'] for d in item['diagnostics']})
        compiler_ranked = sorted(response['semanticDiagnostics'], key=lambda r: (-r['count'], -r['affectedFiles'], r['code']))
        compiler = dict(response=response, toolchain=toolchain, references=references,
                        topTen=compiler_ranked[:10],
                        summary=dict(files=len(csharp_inputs), syntaxErrors=dict(syntax),
                                     totalErrors=sum(d['count'] for d in compiler_ranked),
                                     syntaxErrorFiles=sum(bool(f['diagnostics']) for f in response['files']),
                                     semanticErrors={d['code']: d['count'] for d in response['semanticDiagnostics']}),
                        boundary='Aggregate candidate Roslyn diagnostics; no DLL emitted, no Unity import or behavior validation. All errors counted; up to three examples per code.')
        if profile:
            compiler['sourceEmission'] = _source_emission(common, emission_sources, response['diagnosticProfile'])
    result=dict(schemaVersion=1,status='audited_candidates_not_adopted',requestSha256=sha(raw),sources=sources,
                totals=dict(totals),bodyStatus=dict(statuses),fileOwnership=dict(ownership),issues=ranked,topTen=ranked[:10],
                compiler=compiler,
                validation=dict(compiled='aggregate_roslyn_diagnostics' if compiler else 'not_run_by_this_audit',behavior='not_run',nativeAdoptedMethods=0),
                boundary='Diagnostic-free draft text is not a recovered/compilable method. Methods and auxiliary functions have separate denominators. Unknown source ownership remains included. Counts across issue codes overlap.')
    out=new_output(output,[request_path,*[safe(c['path'])for c in candidates]])
    write_json(out/'draft-audit.json',result)
    return dict(status=result['status'],report=str(out/'draft-audit.json'),totals=result['totals'],topTen=result['topTen'],
                compilerTopTen=compiler['topTen'] if compiler else [],
                compilerTotalErrors=compiler['summary']['totalErrors'] if compiler else None)


def _source_emission(common, sources, profile):
    """Join pinned source mappings to all actual C# definitions, including old drafts.

    Render metadata cannot prove uniqueness: generated expressions may expand
    one recorded marker more than once. The compiler supplies parsed trivia and
    method declarations; strings/comments containing source text are not bodies.
    """
    roots = {}
    mappings = {}
    copies = Counter()
    direct = defaultdict(list)
    for definition in profile['methodDefinitions']:
        direct[(definition['path'], definition['owner'], definition['method'])].append(definition)
    factories = set()
    for root, report in sources:
        digest = report['source']['sha256']
        for cls in report['classes']:
            if cls.get('sourceBytes'):
                factories.add((digest, 'function@'+str(cls['sourceBytes']['start'])))
        for row in report['functions']:
            key = (digest, row['methodId'])
            relative = (root/row['targetPath']).relative_to(common).as_posix()
            roots[relative] = digest
            mappings[key] = row
            copies[key] = 0
            if row['status'] != 'embedded_in_owner':
                # New candidates have direct syntax markers. Older candidates
                # are joined to their exact pinned owner/name declaration.
                copies[key] += sum(not r['marker'] for r in direct[(relative,row['targetClass'],row['targetMethod'])])
        for cls in report['classes']:
            roots[(root/cls['targetPath']).relative_to(common).as_posix()] = digest
        for module in report.get('moduleEnvironments', []):
            for path in module['targetPaths']:
                roots[(root/path).relative_to(common).as_posix()] = digest
    unknown, factory_copies = [], 0
    for marker in profile['emissionMarkers']:
        key = (roots.get(marker['path']), marker['marker'])
        if key in copies:
            copies[key] += marker['copies']
        elif key in factories:
            factory_copies += marker['copies']
        else:
            unknown.append(marker)
    repeated = [(key,count) for key,count in copies.items() if count > 1]
    missing = [key for key,count in copies.items() if count == 0]
    return dict(sourceFunctions=len(mappings), parsedSourceDefinitions=sum(copies.values()),
                repeatedFunctions=len(repeated), extraDefinitions=sum(count-1 for _,count in repeated),
                repeatedIndexedMethods=sum(mappings[key]['kind']=='indexed_method' for key,_ in repeated),
                missingDefinitions=[dict(sourceSha256=key[0],sourceId=key[1]) for key in missing],
                repeatedDefinitions=[dict(sourceSha256=key[0],sourceId=key[1],copies=count,
                    targetPath=mappings[key]['targetPath']) for key,count in repeated],
                factoryDefinitions=factory_copies, unknownMarkers=unknown,
                unboundMarkerOccurrences=profile['unboundMarkerOccurrences'],
                uniqueAndComplete=not repeated and not missing and not unknown and not profile['unboundMarkerOccurrences'],
                boundary='Actual parsed source-definition coverage only; retained fallback/unsupported bodies remain unverified. Unique source emission is not behavior, native Unity or adoption acceptance.')
