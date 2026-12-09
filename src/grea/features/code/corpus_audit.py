"""Audit a pinned full-source catalog and optional dependencies without adoption."""
import argparse,hashlib,json,re
from collections import Counter,defaultdict
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned


def audit(args):
    manifest=safe(args.manifest);spec=json.loads(pinned(manifest,args.expected_manifest))
    if set(spec)-{'schemaVersion','corpusRoot','owners','methods','references','supportSources','assemblyGraph'}or not {'schemaVersion','corpusRoot','owners','methods'}<=set(spec)or spec['schemaVersion']!=1:raise ValueError('Explicit corpus audit inputs required')
    base=safe(manifest.parent/spec['corpusRoot'])
    def rows(key):
        p=safe(manifest.parent/spec[key]['path']);raw=pinned(p,spec[key]['sha256'])
        if len(raw)>512*1024**2:raise ValueError('Corpus audit index exceeds budget')
        return [json.loads(line)for line in raw.splitlines()]
    owners=rows('owners');methods=rows('methods')
    if len({o['typeIndex']for o in owners})!=len(owners)or len({m['metadataMethodIndex']for m in methods})!=len(methods):raise ValueError('Duplicate corpus source identities')
    paths={};mapping=defaultdict(list);source_assemblies={}
    for o in owners:
        if not o.get('target'):continue
        t=o['target'];p=safe(base/t['path'])
        if not p.is_relative_to(base):raise ValueError('Candidate outside corpus')
        if p in paths and paths[p]!=t['sha256']:raise ValueError('Conflicting candidate identity')
        paths[p]=t['sha256'];mapping[str(p.relative_to(base))].append(o['typeIndex'])
        if p in source_assemblies and source_assemblies[p]!=o.get('assembly'):raise ValueError('Candidate file crosses original assembly boundaries')
        source_assemblies[p]=o.get('assembly')
    candidate_count=len(paths)
    support=spec.get('supportSources',[])
    if not isinstance(support,list)or len(support)>1024:raise ValueError('Bounded audit support source list required')
    for item in support:
        if not isinstance(item,dict)or set(item)-{'path','sha256','assemblies'}or not {'path','sha256'}<=set(item):raise ValueError('Pinned audit support source required')
        if 'assemblies'in item and 'assemblyGraph'not in spec:raise ValueError('Support assembly membership requires an assembly graph')
        p=safe(manifest.parent/item['path'])
        if not p.is_relative_to(base)or p.suffix!='.cs':raise ValueError('Support source must be C# inside corpus')
        if p in paths:raise ValueError('Duplicate audit source identity')
        paths[p]=item['sha256']
    for p,sha in paths.items():pinned(p,sha)
    out=new_output(args.output,[manifest]);write_json(out/'request.json',spec)
    from grea.development.csharp import run_semantic
    refs=spec.get('references',[])
    if not isinstance(refs,list)or len(refs)>1024:raise ValueError('Bounded audit reference list required')
    reference_paths=[]
    for ref in refs:
        p=safe(manifest.parent/ref['path']);pinned(p,ref['sha256']);reference_paths.append(str(p))
    assemblies=[dict(name='CandidateSyntaxAudit',sources=[str(p)for p in sorted(paths)],references=reference_paths,defines=[],languageVersion='latest')]
    mode='syntax-audit'
    if 'assemblyGraph'in spec:
        graph=spec['assemblyGraph']
        if not isinstance(graph,list)or not 1<=len(graph)<=128:raise ValueError('Bounded original assembly graph required')
        names=[r.get('name')for r in graph if isinstance(r,dict)]
        if len(names)!=len(graph)or any(not isinstance(n,str)or not re.fullmatch(r'[A-Za-z0-9_.-]+',n)for n in names)or len(set(names))!=len(names):raise ValueError('Distinct assembly graph names required')
        known=set(names);assemblies=[]
        if any(n not in known for n in source_assemblies.values()):raise ValueError('Candidate owner missing from assembly graph')
        shared=defaultdict(list)
        for item in support:
            membership=item.get('assemblies',names)
            if not isinstance(membership,list)or not membership or len(set(membership))!=len(membership)or not set(membership)<=known:raise ValueError('Unknown or duplicate support assembly membership')
            for name in membership:shared[name].append(str(safe(manifest.parent/item['path'])))
        for row in graph:
            if set(row)!={'name','projectReferences'}:raise ValueError('Explicit assembly name and projectReferences required')
            deps=row['projectReferences']
            if not isinstance(deps,list)or len(set(deps))!=len(deps)or not set(deps)<=known or row['name']in deps:raise ValueError('Invalid assembly graph dependency')
            assemblies.append(dict(name=row['name'],sources=sorted([str(p)for p,n in source_assemblies.items()if n==row['name']]+shared[row['name']]),references=reference_paths,projectReferences=deps,defines=[],languageVersion='latest'))
        # Validate cycles before creating a compiler process.
        pending={r['name']:set(r['projectReferences'])for r in assemblies};done=set()
        while pending:
            ready={n for n,deps in pending.items()if deps<=done}
            if not ready:raise ValueError('Cyclic assembly graph')
            done.update(ready)
            for n in ready:pending.pop(n)
        mode='assembly-audit'
    syntax,toolchain=run_semantic(base,mode,assemblies)
    write_json(out/'syntax.json',syntax);write_json(out/'toolchain.json',toolchain)
    diagnostics=Counter();kinds=Counter();roots=Counter()
    for f in syntax['files']:
        roots[sum(not t['nested']for t in f['types'])]+=1
        kinds.update(t['kind']for t in f['types'])
        diagnostics.update(d['code']for d in f['diagnostics'])
    reasons=defaultdict(list);statuses=Counter(m['status']for m in methods);rendered=Counter(m['status']for m in methods if m.get('target'))
    # Empty fallback attempts must not erase the actual precondition diagnostic.
    reports={};primary=defaultdict(list)
    for m in methods:
        if m['status']!='unrestored_body':continue
        attempts=m.get('failure')
        if not isinstance(attempts,list)or not attempts:
            p=m.get('generationReport')
            if p not in reports:reports[p]={r['metadataMethodIndex']:r for r in json.loads(Path(p).read_text())['blockedMethods']}if p else{}
            original=reports[p].get(m['metadataMethodIndex'],{})
            attempts=[dict(pattern='precondition',reason=original.get('reason',str(attempts)))]
        for reason in {r['reason']for r in attempts}:reasons[reason].append(m['metadataMethodIndex'])
        chosen=next((r for r in attempts if r.get('pattern')=='typed-object-ir'),attempts[0])
        primary[chosen['reason']].append(m['metadataMethodIndex'])
    write_json(out/'gap-groups.json',dict(primary=[dict(reason=r,count=len(ids),methods=ids)for r,ids in sorted(primary.items(),key=lambda x:(-len(x[1]),x[0]))],allAttempts=[dict(reason=r,count=len(ids),methods=ids)for r,ids in sorted(reasons.items(),key=lambda x:(-len(x[1]),x[0]))]))
    concrete=len(methods)-statuses['abstract_declaration']
    result=dict(status='audited',files=len(paths),candidateFiles=candidate_count,supportFiles=len(support),sourceTypes=len(owners),sourceMethods=len(methods),statuses=dict(statuses),statusesWithCandidate=dict(rendered),
        fileRootTypeCounts=dict(roots),typeKinds=dict(kinds),syntaxErrors=dict(diagnostics),syntaxErrorFiles=sum(bool(f['diagnostics'])for f in syntax['files']),
        rates=dict(nonemptyRecognized=statuses['matched_nonempty']/concrete if concrete else None,includingOriginalNoops=(statuses['matched_nonempty']+statuses['matched_original_noop'])/concrete if concrete else None,nonemptyRendered=rendered['matched_nonempty']/concrete if concrete else None,denominatorConcreteMethods=concrete),
        semanticErrors=dict(Counter(d['code']for d in syntax.get('semanticDiagnostics',[]))),
        native='not_run',semanticCompilation=syntax['semanticCompilation'],projectChanged=False,limitations=['Syntax and source accounting do not prove semantic equivalence, usable dependencies, compilation or behavior.'],report=str(out/'audit.json'))
    if 'assemblies'in syntax:result['assemblies']=syntax['assemblies']
    write_json(out/'audit.json',result);return result


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','audit-candidate-corpus',(),parser,dict(command='code',action='audit-candidate-corpus'),'Audit pinned candidate files, original type/method coverage, Roslyn syntax, explicit recovery rates and ranked failure groups without adoption.',structured(lambda args:development_result(args,operation=audit)))
