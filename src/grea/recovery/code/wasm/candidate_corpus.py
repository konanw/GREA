"""Export an entire pinned code scope before functional repair; never adopt it."""
import argparse,bisect,hashlib,json,re,time
from collections import Counter,defaultdict
from pathlib import Path
from types import SimpleNamespace
from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned, owner_names
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29

RUNTIME_SUPPORT={'wasm-float32':'GreaWasmFloat32.cs','grea-gap':'GreaGap.cs'}


def runtime_support(out,generated):
    """Carry the exact support sources required by full and partial bodies."""
    required=set()
    for entry in generated.values():
        row=entry['row'];required.update(row.get('requiredRuntimeSupport',[]))
        for attempt in row.get('attempts')or[]:
            required.update(attempt.get('partialBody',{}).get('requiredRuntimeSupport',[]))
    result=[]
    for key in sorted(required):
        if key not in RUNTIME_SUPPORT:raise ValueError('Unknown corpus runtime support')
        source=Path(__file__).resolve().parents[3]/'recovery/targets/unity_source'/RUNTIME_SUPPORT[key]
        dest=out/'Candidates'/'GreaRuntime'/source.name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(source.read_bytes())
        result.append(dict(builtin=key,path=str(dest.relative_to(out)),sha256=digest(dest),requiredInConsumingAssembly=True))
    return result


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def embedded_destinations(owners,destinations):
    """Resolve nested fragments through their parents, independent of TypeDef order."""
    candidates=defaultdict(list)
    for ti,o in owners.items():
        if o.get('candidate'):candidates[o['report'],o['candidate']].append(ti)
    visiting=set()
    def resolve(ti):
        if ti in destinations:return destinations[ti]
        if ti in visiting:raise ValueError('Cyclic embedded candidate ownership')
        o=owners[ti]
        parents=candidates.get((o['report'],o.get('embeddedIn')),[])
        if not o.get('embeddedIn')or len(parents)!=1:return None
        visiting.add(ti);parent=parents[0];target=resolve(parent);visiting.remove(ti)
        if target:destinations[ti]=dict(target,embeddedInTypeIndex=parent)
        return destinations.get(ti)
    for ti in owners:resolve(ti)


def classify(assembly,name,index,scope):
    if index in scope['_excluded']:return 'archive-only','excluded-minigames'
    if index in scope.get('_providers',{}):return 'third-party-provider',scope['_providers'][index]
    if assembly not in scope['assemblies']:return 'external-provider',assembly
    if '_selection'in scope and index not in scope['_selection']:return 'outside-selection',assembly
    for rule in scope.get('moduleRules',[]):
        if ('assembly'not in rule or rule['assembly']==assembly)and('typePrefix'not in rule or name.startswith(rule['typePrefix'])):
            return rule['category'],rule['module']
    return 'game-business',assembly


def partition_families(types,selected,max_types=512,max_methods=4096):
    byval={t['byvalTypeIndex']:t['index']for t in types};families=defaultdict(list)
    for ti in selected:
        root=ti;visited=set()
        while types[root]['declaringIl2CppTypeIndex']>=0:
            if root in visited:raise ValueError('Cyclic source declaring type')
            visited.add(root);parent=byval.get(types[root]['declaringIl2CppTypeIndex'])
            if parent is None:raise ValueError('Missing source declaring type')
            root=parent
        families[root].append(ti)
    batches=[];oversized=[];current=[];count=0
    for root,ids in sorted(families.items()):
        n=sum(types[i]['methodCount']for i in ids)
        if root not in selected or len(ids)>1024 or n>32768:
            oversized.extend(ids);continue
        if current and(len(current)+len(ids)>max_types or count+n>max_methods):batches.append(current);current=[];count=0
        current+=ids;count+=n
    if current:batches.append(current)
    return batches,oversized


def _atomic(path,value):
    tmp=path.with_suffix(path.suffix+'.tmp');write_json(tmp,value);tmp.replace(path)


def _run_batch(job,source,ids):
    """Generate one complete-family batch into its own directory and receipt."""
    from grea.recovery.code.wasm.owner_candidates import prepare
    job=Path(job);receipt=job/'receipt.json'
    request=dict(source,typeIndices=ids);p=job/'request.json';write_json(p,request)
    # Each attempted run has its own directory. A crash can be resumed
    # without deleting incomplete evidence or trusting it as a receipt.
    attempt=1
    while(job/('attempt-%02d'%attempt)).exists():attempt+=1
    target=job/('attempt-%02d'%attempt)
    try:
        result=prepare(SimpleNamespace(manifest=str(p),expected_manifest=digest(p),output=str(target)))
        result['artifacts']={str(f.relative_to(job)):digest(f)for f in target.rglob('*')if f.is_file()}
    except (ValueError,KeyError,IndexError,TypeError,OverflowError,NotImplementedError)as error:
        result=dict(status='blocked',error=type(error).__name__+': '+str(error),typeIndices=ids,artifacts={})
    _atomic(receipt,result)
    return result['status']


def export(args):
    manifest=safe(args.manifest);raw=pinned(manifest,args.expected_manifest)
    if len(raw)>8*1024**2:raise ValueError('Corpus request exceeds budget')
    spec=json.loads(raw)
    if set(spec)!={'schemaVersion','sourceRequest','scope'}or spec['schemaVersion']!=1:raise ValueError('Explicit corpus source request and scope required')
    base=manifest.parent;rp=safe(base/spec['sourceRequest']['path']);source=json.loads(pinned(rp,spec['sourceRequest']['sha256']))
    from grea.recovery.code.wasm.source_adapter import expand
    source=expand(source,rp.parent)
    source={k:source[k]for k in ('schemaVersion','metadata','dump','segments','metadataRegistrationAddress','codeRegistrationAddress','delegateBindings','classInitializerBindings','allocatorBindings','runtimeCheckBindings','staticMemoryInitialization','targetApiBindings','nestedStateTypes')if k in source}
    for k in ('metadata','dump'):
        source[k]=dict(source[k],path=str(safe(rp.parent/source[k]['path'])));pinned(Path(source[k]['path']),source[k]['sha256'])
    source['segments']=[dict(p,path=str(safe(rp.parent/p['path'])))for p in source['segments']]
    for p in source['segments']:pinned(Path(p['path']),p['sha256'])
    # Source adapter review pins were relative to the original request.
    for k in ('delegateBindings','classInitializerBindings','allocatorBindings','runtimeCheckBindings'):
        for r in source.get(k,[]):
            ev=r['reviewedEvidence'];ev['path']=str(safe(rp.parent/ev['path']));pinned(Path(ev['path']),ev['sha256'])
    if 'staticMemoryInitialization'in source:
        ev=source['staticMemoryInitialization']['reviewedEvidence'];ev['path']=str(safe(rp.parent/ev['path']));pinned(Path(ev['path']),ev['sha256'])
    for group in ('methods','fields'):
        for binding in source.get('targetApiBindings',{}).get(group,[]):
            for ev in binding['evidence']:
                ev['path']=str(safe(rp.parent/ev['path']));pinned(Path(ev['path']),ev['sha256'])
    scope=spec['scope']
    if set(scope)-{'assemblies','exclusions','standardProviders','moduleRules','typeIndices'}or not isinstance(scope.get('assemblies'),list)or not scope['assemblies']or len(set(scope['assemblies']))!=len(scope['assemblies']):raise ValueError('Distinct source assemblies required')
    ep=safe(base/scope['exclusions']['path']);excluded=json.loads(pinned(ep,scope['exclusions']['sha256'])).get('excludedTypes')
    if not isinstance(excluded,list)or len(excluded)>32768:raise ValueError('Explicit pinned excluded type list required')
    categories={'game-business','third-party-provider','platform-basic','generated-protocol'}
    for rule in scope.get('moduleRules',[]):
        if set(rule)-{'assembly','typePrefix','category','module'}or not {'category','module'}<=set(rule)or not('assembly'in rule or'typePrefix'in rule)or rule['category']not in categories or not re.fullmatch(r'[A-Za-z0-9_.-]+',rule['module']):raise ValueError('Invalid explicit functional module rule')
    md=_metadata_v29(Path(source['metadata']['path']).read_bytes());dump=Path(source['dump']['path']).read_text(encoding='utf-8-sig');names=owner_names(md['types'],range(len(md['types'])))
    images=[(int(i),n.removesuffix('.dll'))for n,i in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M)]
    if not images or images[0][0]!=0 or images!=sorted(images)or not set(scope['assemblies'])<={n for _,n in images}:raise ValueError('Invalid source assembly inventory')
    starts=[i for i,_ in images];excluded_ids=set()
    for r in excluded:
        i=r['typeIndex']
        if i in excluded_ids or i not in names or r['type']!='.'.join(filter(None,names[i]))or r.get('disposition')!='archive-only':raise ValueError('Excluded type identity differs')
        excluded_ids.add(i)
    providers={}
    if 'standardProviders'in scope:
        pp=safe(base/scope['standardProviders']['path']);data=json.loads(pinned(pp,scope['standardProviders']['sha256']))
        for r in data['types']:
            ti=r['typeIndex']
            if ti not in names or ti in providers or r['type']!='.'.join(filter(None,names[ti]))or not re.fullmatch(r'[A-Za-z0-9_.-]+',r['provider']):raise ValueError('Standard provider type identity differs')
            providers[ti]=r['provider']
    scope=dict(scope,_excluded=excluded_ids,_providers=providers);owners=[];selected=set()
    if 'typeIndices'in scope:
        ids=scope['typeIndices']
        if not isinstance(ids,list)or not 1<=len(ids)<=32768 or any(type(i)is not int or i not in names for i in ids)or len(ids)!=len(set(ids)):raise ValueError('Distinct bounded corpus type selection required')
        for ti in ids:
            assembly=images[bisect.bisect_right(starts,ti)-1][1]
            category,_=classify(assembly,'.'.join(filter(None,names[ti])),ti,scope)
            if category not in ('game-business','platform-basic','generated-protocol'):raise ValueError('Corpus type selection is outside the selected game scope')
        scope['_selection']=set(ids)
    for t in md['types']:
        ti=t['index'];assembly=images[bisect.bisect_right(starts,ti)-1][1];name='.'.join(filter(None,names[ti]));category,module=classify(assembly,name,ti,scope)
        owners.append(dict(typeIndex=ti,type=name,assembly=assembly,category=category,module=module,sourceMethods=t['methodCount']))
        if category not in ('archive-only','external-provider','third-party-provider','outside-selection'):selected.add(ti)
    batches,oversized=partition_families(md['types'],selected)
    # Freeze implementation identity: resuming a different generator requires a
    # new corpus directory, not silently mixing candidate versions.
    root=Path(__file__).resolve().parents[3]
    toolpins={str(p.relative_to(root)):digest(p)for folder in [root/'features/code',root/'recovery']for p in folder.rglob('*.py')}
    toolpins.update({str(p.relative_to(root)):digest(p)for name in RUNTIME_SUPPORT.values()for p in [root/'recovery/targets/unity_source'/name]})
    identity=dict(requestSha256=args.expected_manifest,source=source,toolSources=toolpins)
    out=safe(args.output)
    if getattr(args,'resume',False):
        previous=json.loads((out/'identity.json').read_text())
        if previous!=identity:raise ValueError('Corpus resume source/tool identity changed')
    else:
        out=new_output(out,[manifest,rp,ep]);write_json(out/'identity.json',identity);write_json(out/'request.json',spec)
    write_json(out/'plan.json',dict(types=len(owners),methods=len(md['methods']),selectedTypes=len(selected),selectedMethods=sum(md['types'][i]['methodCount']for i in selected),batches=[dict(batch=i+1,typeIndices=ids,methods=sum(md['types'][j]['methodCount']for j in ids))for i,ids in enumerate(batches)],oversizedOrMissingParentTypes=oversized,categories=dict(Counter(o['category']for o in owners))))
    originals={int(m[2]):block for block in re.split(r'^// Namespace: ',dump,flags=re.M)[1:]if(m:=re.search(r'^(.*) // TypeDefIndex: (\d+)$',block,re.M))}
    evidence=out/'OriginalDeclarations';evidence.mkdir(exist_ok=True)
    for ti in sorted(selected):
        if ti in originals:(evidence/(str(ti)+'.txt')).write_text(originals[ti])
    receipts=[];generated={};native_owners={};started=time.monotonic()
    jobs=int(getattr(args,'jobs',1)or 1)
    if not 1<=jobs<=32:raise ValueError('Corpus export jobs must be 1-32')
    pending=[]
    for number,ids in enumerate(batches,1):
        job=out/'batches'/('%04d'%number);job.mkdir(parents=True,exist_ok=True)
        if (job/'receipt.json').exists():
            result=json.loads((job/'receipt.json').read_text())
            for path,sha in result.get('artifacts',{}).items():
                if digest(job/path)!=sha:raise ValueError('Corpus checkpoint artifact changed')
        else:pending.append((number,str(job),ids))
    if jobs>1 and len(pending)>1:
        # Batches are independent complete families; each worker writes only its
        # own batch directory and receipt, so completion order cannot change output.
        import concurrent.futures,multiprocessing
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(jobs,len(pending)),mp_context=multiprocessing.get_context('spawn'))as pool:
            futures={pool.submit(_run_batch,job,source,ids):number for number,job,ids in pending}
            for future in concurrent.futures.as_completed(futures):
                status=future.result()
                print(json.dumps(dict(corpusBatch=futures[future],totalBatches=len(batches),status=status,seconds=round(time.monotonic()-started,2))),flush=True)
    else:
        for number,job,ids in pending:
            status=_run_batch(job,source,ids)
            print(json.dumps(dict(corpusBatch=number,totalBatches=len(batches),status=status,seconds=round(time.monotonic()-started,2))),flush=True)
    for number,ids in enumerate(batches,1):
        job=out/'batches'/('%04d'%number);receipt=job/'receipt.json';result=json.loads(receipt.read_text())
        receipts.append(dict(batch=number,receipt=str(receipt.relative_to(out)),sha256=digest(receipt),status=result['status']))
        if 'report'in result:
            report=json.loads(Path(result['report']).read_text())
            for o in report['owners']:native_owners[o['typeIndex']]=dict(o,report=result['report'])
            for m in report['matchedMethods']:generated[m['metadataMethodIndex']]=dict(status='matched',row=m,report=result['report'])
            for m in report['blockedMethods']:
                if m['metadataMethodIndex']in generated:raise ValueError('Repeated corpus method identity')
                generated[m['metadataMethodIndex']]=dict(status='blocked',row=m,report=result['report'])
    _atomic(out/'progress.json',dict(status='collected',completedBatches=len(batches),totalBatches=len(batches),generatedMatches=sum(r['status']=='matched'for r in generated.values()),seconds=round(time.monotonic()-started,2),native='not_run',formalProjectChanged=False))
    destinations={};paths=set()
    for ti,o in sorted(native_owners.items()):
        if not o.get('candidate')or o.get('memberFragment'):continue
        metadata=owners[ti];parts=metadata['type'].split('.');safe_parts=[re.sub(r'[^A-Za-z0-9_.-]','_',part)or'Unnamed'for part in parts]
        rel=Path('Candidates')/metadata['assembly']/Path(*safe_parts[:-1])/(safe_parts[-1]+'.cs')
        if str(rel).casefold()in paths:rel=rel.with_name(rel.stem+'__TypeDef'+str(ti)+'.cs')
        paths.add(str(rel).casefold());p=out/rel;p.parent.mkdir(parents=True,exist_ok=True);data=pinned(Path(o['report']).parent/o['candidate'],o['candidateSha256']);p.write_bytes(data);destinations[ti]=dict(path=str(rel),sha256=digest(p))
    embedded_destinations(native_owners,destinations)
    summary=Counter();modules=defaultdict(Counter)
    with(out/'methods.jsonl').open('w')as mf,(out/'owners.jsonl').open('w')as of:
        for o in owners:
            ti=o['typeIndex'];native=native_owners.get(ti,{});target=destinations.get(ti);of.write(json.dumps(dict(o,target=target,renderGap=native.get('renderBlocked'),originalDeclaration=str(Path('OriginalDeclarations')/(str(ti)+'.txt'))if ti in selected else None),ensure_ascii=False)+'\n')
            t=md['types'][ti];integration_gaps={g['metadataMethodIndex']:g for g in native.get('unloweredConstructors',[])}
            for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                entry=generated.get(m['index']);row=entry['row']if entry else{};status=o['category']if ti not in selected else 'partial_body'if entry and entry['status']=='blocked'and any(a.get('partialBody')for a in row.get('attempts')or[])else 'matched_nonempty'if entry and entry['status']=='matched'and row.get('source','').strip()else 'matched_original_noop'if entry and entry['status']=='matched'else'abstract_declaration'if m['flags']&0x400 else'unrestored_body'
                record=dict(metadataMethodIndex=m['index'],typeIndex=ti,type=o['type'],assembly=o['assembly'],name=m['name'],token=m['token'],category=o['category'],module=o['module'],compilerGenerated='<'in o['type']or'<'in m['name'],status=status,target=target,generationReport=entry['report']if entry else None,sourceBody={k:row[k]for k in ('segmentSha256','functionIndex','sha256')if k in row}or row.get('sourceBody'),failure=(row.get('attempts')or row.get('reason')) if entry and entry['status']=='blocked'else None,nativeVerified=False,adopted=False)
                if ti in selected and m['index']in integration_gaps:
                    gap=integration_gaps[m['index']];record.update(recognizedBodyStatus=status,integrationGap=gap,status='unrestored_body',failure=[dict(pattern='constructor-integration',reason=gap['reason'])]);status=record['status']
                mf.write(json.dumps(record,ensure_ascii=False)+'\n');summary[status]+=1;modules[o['module']][status]+=1
    support=runtime_support(out,generated)
    result=dict(status='exported_candidates',totalSourceTypes=len(owners),totalSourceMethods=len(md['methods']),selectedTypes=len(selected),selectedMethods=sum(md['types'][i]['methodCount']for i in selected),candidateFiles=len(paths),sourceTypesWithCandidate=len(destinations),statuses=dict(summary),modules={k:dict(v)for k,v in modules.items()},batches=receipts,blockedBatches=sum(r['status']=='blocked'for r in receipts),native='not_run',formalProjectChanged=False,adoptedMethods=0,limitations=['Every metadata method is accounted for; unsupported bodies remain explicit gaps, not recovered logic.','Candidate text is not a compilation, Play Mode, or adoption receipt.','External providers and excluded minigames retain source identities; they are not regenerated as application code.','Previously adopted methods retain their original receipts; this corpus does not replace formal project source.'],report=str(out/'corpus.json'))
    result['runtimeSupport']=support
    result['catalogPins']={name:digest(out/name)for name in ('identity.json','plan.json','owners.jsonl','methods.jsonl')};write_json(out/'corpus.json',result);_atomic(out/'progress.json',dict(status='exported_candidates',completedBatches=len(batches),totalBatches=len(batches),counts=dict(summary),formalProjectChanged=False));return result
