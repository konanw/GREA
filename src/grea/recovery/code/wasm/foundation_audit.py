"""Reconcile a code milestone against exact metadata, history and current scripts."""
import argparse
import bisect
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, owner_names, pinned
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29


def audit(args):
    manifest=safe(args.manifest)
    raw=manifest.read_bytes()
    if len(raw)>8*1024**2 or hashlib.sha256(raw).hexdigest()!=args.expected_manifest:
        raise ValueError('Code scope manifest identity or budget differs')
    spec=json.loads(raw)
    if spec.get('schemaVersion')!=1:raise ValueError('Unknown code scope schema')
    def read(pin,limit=128*1024**2):
        path=safe(manifest.parent/pin['path'])
        if path.stat().st_size>limit:raise ValueError('Code evidence budget exceeded')
        return pinned(path,pin['sha256'])
    metadata_raw=read(spec['metadata'])
    metadata=_metadata_v29(metadata_raw)
    dump=decode_dump(read(spec['dump']))
    images=[(int(start),name.removesuffix('.dll'))for name,start in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M)]
    if not images or images[0][0]!=0 or images!=sorted(images) or len(set(i[1]for i in images))!=len(images):
        raise ValueError('Invalid source assembly boundaries')
    starts=[i[0]for i in images]
    def assembly(index):return images[bisect.bisect_right(starts,index)-1][1]
    names=owner_names(metadata['types'],range(len(metadata['types'])))
    scope=set(spec['assemblies']);game=set(spec['gameAssemblies'])
    if not scope or not scope<=game<=set(i[1]for i in images):raise ValueError('Unknown scope assembly')
    # Explicit, source-bound scope decisions do not erase original denominators.
    exclusions=spec.get('excludedTypes',[])
    if not isinstance(exclusions,list) or len(exclusions)>10000:
        raise ValueError('Bounded explicit excludedTypes required')
    excluded={}
    for row in exclusions:
        index=row.get('typeIndex')
        if type(index)is not int or index not in names or index in excluded:
            raise ValueError('Invalid or duplicate excluded type index')
        name='.'.join(filter(None,names[index]))
        if row.get('type')!=name:
            raise ValueError('Excluded type identity differs')
        if row.get('disposition')!='archive-only' or not isinstance(row.get('reason'),str) or not row['reason'].strip():
            raise ValueError('Explicit archive-only reason required')
        evidence=row.get('evidence',[])
        if not isinstance(evidence,list) or not 1<=len(evidence)<=16:
            raise ValueError('Excluded type decision evidence required')
        for pin in evidence:read(pin,8*1024**2)
        excluded[index]=dict(row,assembly=assembly(index))
    history={};history_scripts=[]
    for pin in spec.get('history',[]):
        path=safe(manifest.parent/pin['path']);doc=json.loads(read(pin))
        if doc['metadata']['sha256']!=spec['metadata']['sha256'] or doc['dump']['sha256']!=spec['dump']['sha256']:
            raise ValueError('Historical code belongs to different metadata/dump')
        for script in doc['scripts']:
            ids=[]
            for method in script['methods']:
                mi=method['metadataMethodIndex'];owner=method.get('typeIndex',script['typeIndex'])
                if type(mi) is not int or not 0 <= mi < len(metadata['methods']) or type(owner) is not int or owner not in names:
                    raise ValueError('Invalid historical method or owner index')
                m=metadata['methods'][mi]
                name='.'.join(filter(None,names[owner]))
                if m['declaringType']!=owner or m['token']!=method['token'] or name!=method.get('type',script['type']):raise ValueError('Historical method identity differs')
                identity={k:method[k]for k in ('metadataMethodIndex','token','segmentSha256','functionIndex','sha256')}
                if mi in history and history[mi]['source']!=identity:raise ValueError('Conflicting historical method body')
                history[mi]=dict(source=identity,type=name,typeIndex=owner,assembly=assembly(owner));ids.append(mi)
            history_scripts.append(dict(type=script['type'],typeIndex=script['typeIndex'],methodIds=ids,history=str(path),target=script['asset'],sha256=script['after']))
    declarations=[];totals=Counter();outside=Counter()
    for m in metadata['methods']:
        index=m['declaringType'];asm=assembly(index);totals[asm]+=1
        if asm not in game:outside[asm]+=1
        if asm in scope:
            declarations.append(dict(index=m['index'],assembly=asm,typeIndex=index,type='.'.join(filter(None,names[index])),name=m['name'],token=m['token'],history='source-bound-history'if m['index']in history else 'not-delivered'))
    project=safe(args.project);files=[]
    for path in (project/'Assets').rglob('*.cs'):
        data=safe(path).read_bytes();meta=Path(str(path)+'.meta');match=re.search(rb'^guid: ([a-f0-9]{32})\r?$',safe(meta).read_bytes(),re.M)if meta.is_file()else None
        files.append(dict(path=str(path.relative_to(project)),sha256=hashlib.sha256(data).hexdigest(),guid=match[1].decode()if match else None))
    by_sha={}
    for row in files:by_sha.setdefault(row['sha256'],[]).append(row['path'])
    for row in history_scripts:row['exactCurrentFiles']=by_sha.get(row['sha256'],[])
    schemas=json.loads(read(spec['hostSchemas']));host_rows=[]
    lookup={assembly(t['index'])+'/'+t['namespace']+'/'+t['name']:t for t in metadata['types']}
    for key,value in schemas.items():
        if value.get('asset'):continue
        t=lookup.get(key)
        if t is None:raise ValueError('Source host type missing '+key)
        if assembly(t['index'])in game:continue
        host_rows.append(dict(source=key,typeIndex=t['index'],methods=t['methodCount'],provider='requires-native-provider-verification'))
    from grea.recovery.code.wasm.provider_api import expectations
    provider_api=expectations(metadata,dump,host_rows,metadata_raw)
    for row in declarations:
        row['disposition']='archive-only'if row['typeIndex']in excluded else'active'
    excluded_methods=[dict(index=m['index'],typeIndex=m['declaringType'],
                           type=excluded[m['declaringType']]['type'],name=m['name'],token=m['token'])
                      for m in metadata['methods']if m['declaringType']in excluded]
    active=[r for r in declarations if r['disposition']=='active']
    excluded_history=[mi for mi,row in history.items()if row['typeIndex']in excluded]
    out=new_output(args.output,[manifest,project])
    write_json(out/'expected-provider-api.json',provider_api)
    report=dict(schemaVersion=1,sourceMetadataSha256=spec['metadata']['sha256'],sourceDumpSha256=spec['dump']['sha256'],assemblies=dict(totals),scopeDeclarations=len(declarations),scopeUndelivered=sum(r['history']=='not-delivered'for r in declarations),historicalUniqueMethods=len(history),externalDeclarations=sum(outside.values()),externalAssemblies=dict(outside),externalHosts=host_rows,declarations=declarations,historicalScripts=history_scripts,currentScripts=files,historicalBodyVerification='not_run; metadata identities and manifest claims only',native='not_run',business='not_verified',sourceCodeExecuted=False)
    report.update(activeScopeDeclarations=len(active),excludedScopeDeclarations=len(declarations)-len(active),
                  activeScopeUndelivered=sum(r['history']=='not-delivered'for r in active),
                  activeHistoricalUniqueMethods=len(history)-len(excluded_history),
                  excludedHistoricalUniqueMethods=len(excluded_history),excludedHistoricalMethodIds=sorted(excluded_history),
                  excludedTypes=list(excluded.values()),excludedMethods=excluded_methods,
                  excludedExternalDeclarations=sum(assembly(r['typeIndex'])not in game for r in excluded_methods),
                  activeExternalDeclarations=sum(outside.values())-sum(assembly(r['typeIndex'])not in game for r in excluded_methods),
                  excludedExternalHostTypes=[r['typeIndex']for r in host_rows if r['typeIndex']in excluded],
                  scopeDecision='Explicit archive-only exclusions; not restored, not native verified; no project assets removed or moved')
    write_json(out/'foundation-audit.json',report)
    return dict(status='audited',scopeDeclarations=report['scopeDeclarations'],scopeUndelivered=report['scopeUndelivered'],historicalUniqueMethods=len(history),activeScopeDeclarations=len(active),excludedScopeDeclarations=len(declarations)-len(active),activeHistoricalUniqueMethods=len(history)-len(excluded_history),excludedHistoricalUniqueMethods=len(excluded_history),externalDeclarations=report['externalDeclarations'],externalHostTypes=len(host_rows),externalHostMethods=sum(r['methods']for r in host_rows),report=str(out/'foundation-audit.json'),providerApiExpectations=str(out/'expected-provider-api.json'),native='not_run')
