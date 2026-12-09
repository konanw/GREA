"""Freeze a complete source-method workload into balanced, auditable batches."""
import argparse
import hashlib
import json
from collections import defaultdict, Counter

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29


def coverage(batch, generated, native_verified, adopted):
    """Account for fixed source IDs; callers must supply independently pinned receipts.

    This arithmetic does not manufacture native evidence. Duplicate receipts are
    idempotent, and unselected IDs can never be used to meet a batch threshold.
    """
    selected={m['metadataMethodIndex']for m in batch['methods']}
    stages=[set(generated),set(native_verified),set(adopted)]
    if any(not stage<=selected for stage in stages):raise ValueError('Receipt includes methods outside the fixed batch')
    if not stages[2]<=stages[1]<=stages[0]:raise ValueError('Adoption requires generation and native evidence for every source ID')
    return dict(targetMethods=len(selected),generatedMethods=len(stages[0]),nativeVerifiedMethods=len(stages[1]),adoptedMethods=len(stages[2]),
                pendingGeneration=sorted(selected-stages[0]),pendingNative=sorted(stages[0]-stages[1]),pendingAdoption=sorted(stages[1]-stages[2]),
                passed=stages[2]==selected)


def audit_coverage(batch, generation, native_rows, native_verified, adopted):
    """Account for every fixed ID, including failed generation and missing hosts.

    Receipts must be pinned by the caller. Signature inspection never supplies
    behavior evidence. Dependency matches remain candidates until adopted.
    """
    def indexed(rows,key):
        result={}
        for row in rows:
            i=row[key]
            if type(i)is not int or i<0 or i in result:raise ValueError('Duplicate or invalid audit identity')
            result[i]=row
        return result
    selected=indexed(batch['methods'],'metadataMethodIndex')
    matched=indexed(generation['matchedMethods'],'metadataMethodIndex')
    blocked=indexed(generation['blockedMethods'],'metadataMethodIndex')
    native=indexed(native_rows,'index')
    owners=indexed(generation['owners'],'typeIndex')
    if not selected or native.keys()!=selected.keys():raise ValueError('Native audit must cover the entire fixed batch exactly')
    if matched.keys()&blocked.keys():raise ValueError('Generation outcomes overlap')
    declarations={}
    for owner in owners.values():
        for row in owner['declaredMethods']:
            i=row['metadataMethodIndex']
            if i in declarations:raise ValueError('Duplicate declared source method')
            declarations[i]=(owner,row)
    verified=set(native_verified);adopted=set(adopted)
    summary=coverage(batch,matched.keys()&selected.keys(),verified,adopted)
    if any(native[i]['status']!='declared_signature_match'for i in verified):
        raise ValueError('Behavior receipt disagrees with current target signature audit')
    rows=[]
    for i,source in selected.items():
        if i not in declarations or declarations[i][0]['typeIndex']!=source['typeIndex']:
            raise ValueError('Missing or conflicting complete source host')
        owner,decl=declarations[i];match=matched.get(i);failure=blocked.get(i)
        if match:
            for key in ('typeIndex','token','sha256','segmentSha256','functionIndex'):
                if key in source and match.get(key)!=source[key]:raise ValueError('Generated source identity differs: '+key)
        if failure and 'sha256'in source and failure.get('sourceBody',{}).get('sha256')!=source['sha256']:
            raise ValueError('Blocked source body identity differs')
        deps=match.get('dependenciesNotClaimedRestored',[])if match else []
        rows.append(dict(metadataMethodIndex=i,typeIndex=source['typeIndex'],type=source['type'],token=source['token'],
            signature=decl['signature'],sourceBodyPresent='sha256'in source,sourceBodySha256=source.get('sha256'),
            generation='matched'if match else'blocked'if failure else'no_body_candidate',
            pattern=match.get('kind')if match else None,generationFailure=failure,
            originalNoop=bool(match and match['kind']in ('source-noop','empty-constructor','source-base-constructor')),
            hostCandidate=owner.get('candidate'),hostRenderBlocked=owner.get('renderBlocked'),
            dependencies=[dict(metadataMethodIndex=d,generated=d in matched,selected=d in selected,adopted=d in adopted)for d in deps],
            native=native[i],behaviorVerified=i in verified,adopted=i in adopted))
    groups=[]
    for ti in sorted({r['typeIndex']for r in rows}):
        group=[r for r in rows if r['typeIndex']==ti]
        groups.append(dict(typeIndex=ti,type=group[0]['type'],methods=len(group),generated=sum(r['generation']=='matched'for r in group),
            nativeStatuses=dict(Counter(r['native']['status']for r in group)),behaviorVerified=sum(r['behaviorVerified']for r in group),adopted=sum(r['adopted']for r in group)))
    return dict(schemaVersion=1,coverage=summary,auditedMethods=len(rows),sourceOwners=len(groups),
        allSelectedMethodsAudited=True,nativeStatuses=dict(Counter(r['native']['status']for r in rows)),
        generationStatuses=dict(Counter(r['generation']for r in rows)),methods=rows,owners=groups,
        semantics='Full-scope generation and target signature audit; only explicitly supplied independent behavior receipts count as native verified. A signature match is not recovered behavior or adoption.')


def partition(methods, batches, minimum, priority=()):
    if type(batches)is not int or not 1<=batches<=64 or type(minimum)is not int or minimum<1:raise ValueError('Bounded positive batch count and minimum required')
    if not isinstance(methods,list)or not 1<=len(methods)<=262144 or len(methods)<batches*minimum:raise ValueError('Workload cannot meet every batch minimum')
    ids=[m['metadataMethodIndex']for m in methods]
    if any(type(i)is not int or i<0 for i in ids)or len(set(ids))!=len(ids):raise ValueError('Distinct source method IDs required; duplicate bodies still retain distinct IDs')
    if not isinstance(priority,(list,tuple))or any(type(i)is not int for i in priority)or len(set(priority))!=len(priority):raise ValueError('Distinct priority owner indices required')
    groups=defaultdict(list)
    for m in methods:groups[m['typeIndex']].append(m)
    if not set(priority)<=groups.keys():raise ValueError('Priority owner outside selected workload')
    rank={v:i for i,v in enumerate(priority)}
    ordered=[m for ti in sorted(groups,key=lambda i:(rank.get(i,len(rank)),i))for m in sorted(groups[ti],key=lambda m:m['metadataMethodIndex'])]
    base,extra=divmod(len(ordered),batches);result=[];start=0
    for i in range(batches):
        count=base+(i<extra);rows=ordered[start:start+count];start+=count
        result.append(dict(batch=i+1,targetMethods=count,sourceOwners=len({m['typeIndex']for m in rows}),methods=rows,
                           sourceBodies=sum('sha256'in m for m in rows),abstractDeclarations=sum(bool(m.get('abstract'))for m in rows),
                           statusCounts=dict(Counter(m.get('status','unknown')for m in rows))))
    occurrences=Counter(ti for row in result for ti in {m['typeIndex']for m in row['methods']})
    for row in result:
        row['sharedOwners']=[ti for ti in sorted({m['typeIndex']for m in row['methods']})if occurrences[ti]>1]
    return result


def prepare(args):
    manifest=safe(args.manifest)
    if manifest.stat().st_size>1024**2:raise ValueError('Batch request exceeds budget')
    spec=json.loads(pinned(manifest,args.expected_manifest))
    if set(spec)!={'schemaVersion','inventory','metadata','batchCount','minimumMethods','priorityTypeIndices'}or spec['schemaVersion']!=1:raise ValueError('Explicit batch planning contract required')
    inv=safe(manifest.parent/spec['inventory']['path']);mdpath=safe(manifest.parent/spec['metadata']['path'])
    if inv.stat().st_size>256*1024**2 or mdpath.stat().st_size>128*1024**2:raise ValueError('Source workload exceeds budget')
    inventory=json.loads(pinned(inv,spec['inventory']['sha256']));md=_metadata_v29(pinned(mdpath,spec['metadata']['sha256']))
    methods=inventory['methods']
    for row in methods:
        i=row['metadataMethodIndex']
        if type(i)is not int or not 0<=i<len(md['methods']):raise ValueError('Workload method outside metadata')
        m=md['methods'][i]
        if row['typeIndex']!=m['declaringType']or row['token']!=m['token']or row['name']!=m['name']:raise ValueError('Workload method owner/token/name differs from raw metadata')
    batches=partition(methods,spec['batchCount'],spec['minimumMethods'],spec['priorityTypeIndices']);out=new_output(args.output,[manifest,inv,mdpath])
    summaries=[]
    for batch in batches:
        target=out/('batch-%02d.json'%batch['batch']);write_json(target,dict(schemaVersion=1,source=inventory.get('source'),inventory=spec['inventory'],**batch))
        summaries.append({**{k:v for k,v in batch.items()if k!='methods'},'manifest':str(target),'sha256':hashlib.sha256(target.read_bytes()).hexdigest()})
    report=dict(schemaVersion=1,source=spec,totalMethods=len(methods),batches=summaries,generatedMethods=0,nativeVerifiedMethods=0,adoptedMethods=0,
                projectChanged=False,status='planned',requirements=['Every batch keeps complete owner declarations/dependencies, including owners spanning batches. Only selected source IDs count.', 'Source bodies, abstract declarations and platform replacements must be reported separately. Source-less, blocked and unverified methods do not count as adopted.', 'A batch is accepted only when its entire selected workload has individual native evidence and an exact project adoption receipt. This plan supplies neither.'])
    write_json(out/'method-batches.json',report)
    return dict(status='planned',methods=len(methods),batches=len(batches),batchSizes=[b['targetMethods']for b in batches],report=str(out/'method-batches.json'),projectChanged=False,adoptedMethods=0)
