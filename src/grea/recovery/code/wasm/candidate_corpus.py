"""Export an entire pinned code scope before functional repair; never adopt it."""
import argparse,bisect,hashlib,json,re,time
from collections import Counter,defaultdict
from pathlib import Path
from types import SimpleNamespace
from grea.kernel.io import encoded, safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, pinned, owner_names
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29

RUNTIME_SUPPORT={'wasm-float32':'GreaWasmFloat32.cs','grea-gap':'GreaGap.cs'}


def runtime_support(out,generated,supplemental=None):
    """Carry the exact support sources required by full and partial bodies.

    Bodies rendered into supplemental receiver owners come from their own batches; their requirements are
    recorded by supplemental_owners and count here as well."""
    required=set()
    for entry in generated.values():
        row=entry['row'];required.update(row.get('requiredRuntimeSupport',[]))
        for attempt in row.get('attempts')or[]:
            required.update(attempt.get('partialBody',{}).get('requiredRuntimeSupport',[]))
    for owner in (supplemental or {}).values():
        required.update(owner.get('runtimeSupport',[]))
    result=[]
    for key in sorted(required):
        if key not in RUNTIME_SUPPORT:raise ValueError('Unknown corpus runtime support')
        source=Path(__file__).resolve().parents[3]/'recovery/targets/unity_source'/RUNTIME_SUPPORT[key]
        dest=out/'Candidates'/'GreaRuntime'/source.name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(source.read_bytes())
        result.append(dict(builtin=key,path=dest.relative_to(out).as_posix(),sha256=digest(dest),requiredInConsumingAssembly=True))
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


def archived_initializers(scope, md, names, images, starts):
    """An archive exception selects exact initializer MethodDefs, never an entire feature."""
    result = defaultdict(set)
    if 'archivedInitializerMethods' not in scope:
        return result
    ids = scope['archivedInitializerMethods']
    if (not isinstance(scope.get('typeIndices'),list) or not isinstance(ids,list) or not 1<=len(ids)<=4096
            or any(type(i) is not int or not 0<=i<len(md['methods']) for i in ids) or len(set(ids))!=len(ids)):
        raise ValueError('Expected a bounded distinct initializer selection in an explicit type scope')
    for i in ids:
        m=md['methods'][i]
        ti=m['declaringType']
        assembly=images[bisect.bisect_right(starts,ti)-1][1]
        if (ti not in names or ti not in scope['_excluded'] or ti in scope['_providers'] or assembly not in scope['assemblies']
                or m['name'] not in ('.ctor','.cctor') or bool(m['flags']&0x10)!=(m['name']=='.cctor')):
            raise ValueError(f'Method {i} is not an archived source initializer in the selected assemblies')
        result[ti].add(i)
    return result


def archived_dispatch_members(scope,source_base,source,md,images,starts):
    """Rebind each archived member to the original virtual or interface slot on its concrete receiver."""
    result=defaultdict(set)
    if 'archivedDispatchBindings' not in scope:
        return result
    from .runtime_dispatch import RuntimeDispatch, source_resolver
    entries=scope['archivedDispatchBindings']
    if not isinstance(scope.get('typeIndices'),list) or not isinstance(entries,list) or not 1<=len(entries)<=4096:
        raise ValueError('Archived dispatch requires bounded original bindings in an explicit type selection')
    dispatch=RuntimeDispatch(source_resolver(source_base,source),())
    keys={'receiverTypeIndex','declaration','kind','slot','vtableSlot','implementation'}
    seen=set()
    for e in entries:
        if (not isinstance(e,dict) or not keys<=e.keys()<=keys|{'methodSpecIndex'} or e['kind'] not in ('interface','virtual')
                or any(type(e[k]) is not int or e[k]<0 for k in e if k!='kind')
                or e['receiverTypeIndex']>=len(md['types']) or max(e['declaration'],e['implementation'])>=len(md['methods'])):
            raise ValueError('Invalid frozen archived dispatch binding')
        target=e['implementation']
        ti=md['methods'][target]['declaringType']
        declaration_owner=md['methods'][e['declaration']]['declaringType']
        receiver=e['receiverTypeIndex']
        key=receiver,e['declaration']
        if (key in seen or ti not in scope['_excluded'] or ti in scope['_providers'] or receiver in scope['_providers']
                or declaration_owner in scope['_providers']
                or any(images[bisect.bisect_right(starts,v)-1][1] not in scope['assemblies'] for v in (ti,receiver,declaration_owner))):
            raise ValueError('Archived dispatch target or receiver falls outside its original assembly or archive policy')
        m=md['methods'][e['declaration']]
        actual=list(dispatch.implementations((e['declaration'],e['kind'],e['slot'],m['token']),receiver=receiver))
        if actual!=[e]:
            raise ValueError('Archived dispatch does not match the original receiver vtable')
        seen.add(key)
        result[ti].add(target)
    return result


def archived_ordinary_members(scope, policy, manifest, source, admitted):
    """Replay each frozen call site, including delegate construction, and prove it reaches an admitted caller."""
    from .runtime_dispatch import ordinary_call_sites
    from .runtime_selection import source_initializers

    result = defaultdict(set)
    if 'archivedOrdinaryCallBindings' not in scope:
        return result
    entries = scope['archivedOrdinaryCallBindings']
    if '_selection' not in scope or not isinstance(entries, list) or not 1 <= len(entries) <= 4096:
        raise ValueError('Archived ordinary calls require bounded original bindings in an explicit type selection')
    by_caller = defaultdict(set)
    methods = policy.metadata['methods']
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {'caller','callee','instruction','kind'}
                or any(type(entry[k]) is not int or not 0 <= entry[k] < len(methods) for k in ('caller','callee'))
                or type(entry['instruction']) is not int or entry['instruction'] < 0
                or entry['kind'] not in ('call','delegate-target','virtual-declaration')):
            raise ValueError('Invalid archived ordinary call binding')
        caller, callee = entry['caller'], entry['callee']
        owner = methods[callee]['declaringType']
        caller_owner = methods[caller]['declaringType']
        site = callee, entry['instruction'], entry['kind']
        if (site in by_caller[caller] or owner not in scope['_excluded'] or methods[callee]['name'] in ('.ctor','.cctor')
                or any(t in scope['_providers'] or t in policy.supplied_types or
                       policy.images[bisect.bisect_right(policy.starts,t)-1][1] not in scope['assemblies']
                       for t in (owner,caller_owner))):
            raise ValueError('Archived ordinary call falls outside its original assembly or member scope')
        by_caller[caller].add(site)
        result[owner].add(callee)
    frontier = {i for i in by_caller if methods[i]['declaringType'] in scope['_selection']
                or i in admitted.get(methods[i]['declaringType'], ())}
    reached = set()
    while frontier:
        reached.update(frontier)
        frontier = {j for i in frontier for j,_,_ in by_caller[i] if j in by_caller and j not in reached}
    if reached != by_caller.keys():
        raise ValueError('Archived ordinary caller is unreachable from the selected members')
    callers = sorted(reached)
    for begin in range(0, len(callers), 1024):
        batch = callers[begin:begin+1024]
        rows = source_initializers(manifest, source, batch, receiver_owners=policy.receiver_owners)
        for i in batch:
            if i not in rows or not by_caller[i] <= ordinary_call_sites(rows[i]):
                raise ValueError(f'Archived ordinary binding differs from the original instructions of method {i}')
    return result


def captured_declaration_types(types, names, declarations, eligible):
    """Find nested capture types named in their own parent's original member signatures."""
    parents = {t['byvalTypeIndex']:i for i,t in enumerate(types)}
    result = set()
    for ti in eligible:
        t = types[ti]
        if not re.fullmatch(r'<>c(?:__DisplayClass\d+_\d+)?', t['name']):
            continue
        parent = parents.get(t['declaringIl2CppTypeIndex'])
        if parent is None:
            continue
        namespace, owner = names[ti]
        spellings = {owner, '.'.join(filter(None, (namespace, owner)))}
        declaration = declarations.get(parent, '')
        if any(re.search(r'(?<![\w.])'+re.escape(name)+r'(?!\w)', declaration) for name in spellings):
            result.add(ti)
    return result


def archived_nested_declarations(types, members, eligible, captures=()):
    """Keep nested declaration dependencies under the original parent without adopting their methods."""
    children = defaultdict(list)
    for ti in sorted(eligible):
        t = types[ti]
        if t['declaringIl2CppTypeIndex'] >= 0 and (ti in captures or re.fullmatch(r'[A-Za-z_]\w*(?:`\d+)?',t['name'])):
            children[t['declaringIl2CppTypeIndex']].append(ti)
    found = set()
    pending = list(members)
    while pending:
        parent = pending.pop()
        for ti in children.get(types[parent]['byvalTypeIndex'],()):
            if ti not in members and ti not in found:
                found.add(ti)
                pending.append(ti)
    return found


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


def stored_batch(job):
    receipt=job/'receipt.json'
    if not receipt.exists():return None
    result=json.loads(receipt.read_bytes())
    for path,sha in result.get('artifacts',{}).items():
        if digest(job/path)!=sha:raise ValueError('Corpus checkpoint artifact changed')
    return result


def _run_batch(job,source,ids,receiver_owners=None):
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
        result=prepare(SimpleNamespace(manifest=str(p),expected_manifest=digest(p),output=str(target)),receiver_owners=receiver_owners)
        result['artifacts']={str(f.relative_to(job)):digest(f)for f in target.rglob('*')if f.is_file()}
    except (ValueError,KeyError,IndexError,TypeError,OverflowError,NotImplementedError)as error:
        result=dict(status='blocked',error=type(error).__name__+': '+str(error),typeIndices=ids,artifacts={})
    _atomic(receipt,result)
    return result['status']


def source_inputs(spec, base, transform):
    """Visit every file the WASM lowering reads, including explicit runtime and target API evidence."""
    from copy import deepcopy
    from grea.recovery.code.wasm.source_adapter import expand
    source = expand(deepcopy(spec), base)
    keys = ('schemaVersion','metadata','dump','segments','metadataRegistrationAddress','codeRegistrationAddress',
            'delegateBindings','classInitializerBindings','allocatorBindings','runtimeCheckBindings',
            'staticMemoryInitialization','exceptionBindings','targetApiBindings','nestedStateTypes','reviewedMethods')
    source = {k: source[k] for k in keys if k in source}
    for field in ('metadata', 'dump'):
        source[field] = transform(source[field])
    source['segments'] = [transform(row) for row in source['segments']]
    for group in ('delegateBindings', 'classInitializerBindings', 'allocatorBindings', 'runtimeCheckBindings'):
        for row in source.get(group, []):
            row['reviewedEvidence'] = transform(row['reviewedEvidence'])
    if 'staticMemoryInitialization' in source:
        init = source['staticMemoryInitialization']
        init['reviewedEvidence'] = transform(init['reviewedEvidence'])
    if 'exceptionBindings' in source:
        handling = source['exceptionBindings']
        handling['reviewedEvidence'] = transform(handling['reviewedEvidence'])
    for kind in ('methods', 'fields'):
        for row in source.get('targetApiBindings', {}).get(kind, []):
            row['evidence'] = [transform(ev) for ev in row['evidence']]
    if 'sources' in source.get('targetApiBindings', {}):
        source['targetApiBindings']['sources'] = [transform(row) for row in source['targetApiBindings']['sources']]
    reviews = source.get('reviewedMethods', [])
    if not isinstance(reviews, list) or len(reviews)>4096:
        raise ValueError('Expected bounded source method reviews')
    seen = set()
    for row in reviews:
        index = row['metadataMethodIndex']
        if type(index) is not int or index < 0 or index in seen:
            raise ValueError('Expected distinct reviewed source method indices')
        seen.add(index)
        row['body'] = transform(row['body'])
        if not isinstance(row['evidence'], list) or not 1 <= len(row['evidence']) <= 64:
            raise ValueError('Expected bounded method review evidence')
        row['evidence'] = [transform(ev) for ev in row['evidence']]
        if 'memberEdit' in row and 'initializer' in row['memberEdit']:
            row['memberEdit']['initializer'] = transform(row['memberEdit']['initializer'])
    return source


def generator_sources():
    from grea.recovery.code.wasm.provider_reference import TOOL
    root = Path(__file__).resolve().parents[3]
    paths = [p for folder in (root/'features/code', root/'recovery') for p in folder.rglob('*.py')]
    paths.append(TOOL)
    paths.extend(root/'recovery/targets/unity_source'/name for name in RUNTIME_SUPPORT.values())
    paths.extend(root/'host'/name for name in ('reviewed_bodies.py', 'GreaReviewedBodies.cs', 'roslyn.py'))
    return {p.relative_to(root).as_posix(): digest(p) for p in paths}


def matched_body_status(row):
    # A C# constructor implicitly executes the bound base constructor, even
    # when it has no statements between its braces.
    if row.get('implicitBaseCall') or row.get('source','').strip():
        return 'matched_nonempty'
    return 'matched_original_noop'


def source_scope_policy(base,scope,source_base,source):
    """Use the same original assembly, archive and provider eligibility for lifting and exporting."""
    ep=safe(base/scope['exclusions']['path']);excluded=json.loads(pinned(ep,scope['exclusions']['sha256'])).get('excludedTypes')
    if not isinstance(excluded,list)or len(excluded)>32768:raise ValueError('Explicit pinned excluded type list required')
    categories={'game-business','third-party-provider','platform-basic','generated-protocol'}
    for rule in scope.get('moduleRules',[]):
        if set(rule)-{'assembly','typePrefix','category','module'}or not {'category','module'}<=set(rule)or not('assembly'in rule or'typePrefix'in rule)or rule['category']not in categories or not re.fullmatch(r'[A-Za-z0-9_.-]+',rule['module']):raise ValueError('Invalid explicit functional module rule')
    metadata=source['metadata'];dump_source=source['dump']
    md=_metadata_v29(pinned(safe(source_base/metadata['path']),metadata['sha256']))
    dump=decode_dump(pinned(safe(source_base/dump_source['path']),dump_source['sha256']))
    names=owner_names(md['types'],range(len(md['types'])))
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
    scope=dict(scope,_excluded=excluded_ids,_providers=providers)
    supplied=set()
    if 'sources' in source.get('targetApiBindings',{}):
        from grea.recovery.code.wasm.target_api import source_types
        supplied=set(source_types(source['targetApiBindings']['sources'],source_base,md['types']))
    permitted=set()
    provider_owners={}
    for ti,parts in names.items():
        assembly=images[bisect.bisect_right(starts,ti)-1][1]
        category,_=classify(assembly,'.'.join(filter(None,parts)),ti,scope)
        # Provider types compiled from this corpus's own source assemblies get their declarations
        # from the declaration closure or support sources; only binary references are fixed surfaces.
        if category in ('third-party-provider','external-provider') and assembly not in scope['assemblies']:
            provider_owners[ti]=(assembly, category == 'external-provider')
        if ti not in supplied and category in ('game-business','platform-basic','generated-protocol'):
            permitted.add(ti)
    return SimpleNamespace(scope=scope,metadata=md,names=names,images=images,starts=starts,dump=dump,
                           exclusion_file=ep,supplied_types=supplied,receiver_owners=frozenset(permitted),
                           provider_owners=provider_owners)


def export(args, *, run_tool=None):
    manifest=safe(args.manifest);raw=pinned(manifest,args.expected_manifest)
    if len(raw)>8*1024**2:raise ValueError('Corpus request exceeds budget')
    spec=json.loads(raw)
    if set(spec)-{'compilationReferences','compilationDeclarations'}!={'schemaVersion','sourceRequest','scope'}or spec['schemaVersion']!=1:raise ValueError('Explicit corpus source request and scope required')
    if 'compilationDeclarations' in spec and ('compilationReferences' not in spec or spec['compilationDeclarations'] is None):
        raise ValueError('Compilation declarations require pinned compilation references and declaration inputs')
    base=manifest.parent;rp=safe(base/spec['sourceRequest']['path']);source=json.loads(pinned(rp,spec['sourceRequest']['sha256']))
    def verify(row):
        path = safe(rp.parent / row['path'])
        pinned(path, row['sha256'])
        return dict(row, path=str(path))
    source = source_inputs(source, rp.parent, verify)
    scope=spec['scope']
    if set(scope)-{'assemblies','exclusions','standardProviders','moduleRules','typeIndices','archivedInitializerMethods','archivedDispatchBindings','archivedOrdinaryCallBindings'}or not isinstance(scope.get('assemblies'),list)or not scope['assemblies']or len(set(scope['assemblies']))!=len(scope['assemblies']):raise ValueError('Distinct source assemblies required')
    policy=source_scope_policy(base,scope,rp.parent,source)
    scope,md,names=policy.scope,policy.metadata,policy.names
    images,starts=policy.images,policy.starts
    owners=[];selected=set()
    if 'typeIndices'in scope:
        ids=scope['typeIndices']
        if not isinstance(ids,list)or not 1<=len(ids)<=32768 or any(type(i)is not int or i not in names for i in ids)or len(ids)!=len(set(ids)):raise ValueError('Distinct bounded corpus type selection required')
        for ti in ids:
            assembly=images[bisect.bisect_right(starts,ti)-1][1]
            category,_=classify(assembly,'.'.join(filter(None,names[ti])),ti,scope)
            if category not in ('game-business','platform-basic','generated-protocol'):raise ValueError('Corpus type selection is outside the selected game scope')
        scope['_selection']=set(ids)
    archive_members=archived_initializers(scope,md,names,images,starts)
    initializer_ids=set().union(*archive_members.values())
    dispatch_members=archived_dispatch_members(scope,rp.parent,source,md,images,starts)
    dispatch_ids=set().union(*dispatch_members.values())
    for ti,ids in dispatch_members.items():
        archive_members[ti].update(ids)
    call_members = archived_ordinary_members(scope, policy, rp, source, archive_members)
    call_ids = set().union(*call_members.values())
    for ti, ids in call_members.items():
        archive_members[ti].update(ids)
    archive_ids=initializer_ids|dispatch_ids|call_ids
    originals={int(m[2]):block for block in re.split(r'^// Namespace: ',policy.dump,flags=re.M)[1:]if(m:=re.search(r'^(.*) // TypeDefIndex: (\d+)$',block,re.M))}
    eligible_nested = scope['_excluded']-scope['_providers'].keys()-policy.supplied_types
    captures = captured_declaration_types(md['types'],names,originals,eligible_nested) if archive_members else set()
    nested_declarations = archived_nested_declarations(md['types'],archive_members,eligible_nested,captures) if archive_members else set()
    for ti in nested_declarations:
        archive_members[ti] = set()
    selected.update(archive_members)
    for t in md['types']:
        ti=t['index'];assembly=images[bisect.bisect_right(starts,ti)-1][1];name='.'.join(filter(None,names[ti]));category,module=classify(assembly,name,ti,scope)
        owners.append(dict(typeIndex=ti,type=name,assembly=assembly,category=category,module=module,sourceMethods=t['methodCount']))
        if category not in ('archive-only','external-provider','third-party-provider','outside-selection'):selected.add(ti)
    selected_methods = sum(len(archive_members[ti]) if ti in archive_members else md['types'][ti]['methodCount'] for ti in selected)
    if policy.supplied_types&selected:raise ValueError('Target source must define a dependency type, not an emitted source type')
    receiver_owners=policy.receiver_owners
    batches,oversized=partition_families(md['types'],selected)
    reviews = {r['metadataMethodIndex']: r for r in source.get('reviewedMethods', [])}
    eligible = set().union(*batches) - archive_members.keys() if reviews else set()
    if any(i >= len(md['methods']) or md['methods'][i]['declaringType'] not in eligible for i in reviews):
        raise ValueError('Reviewed method is outside the selected corpus batches')
    def batch_source(ids):
        result = dict(source)
        if reviews:
            selected_types=set(ids)
            result['reviewedMethods']=[r for i,r in reviews.items() if md['methods'][i]['declaringType'] in selected_types]
        if any(ti in archive_members for ti in ids):
            bodies=[]
            for ti in ids:
                t=md['types'][ti]
                bodies.extend(archive_members[ti] if ti in archive_members else range(t['methodStart'],t['methodStart']+t['methodCount']))
            result['bodyMethodIndices']=sorted(bodies)
        return result
    # Freeze implementation identity: resuming a different generator requires a
    # new corpus directory, not silently mixing candidate versions.
    identity=dict(requestSha256=args.expected_manifest,source=source,toolSources=generator_sources())
    out=safe(args.output)
    provider_data = None
    if 'compilationReferences' in spec:
        from grea.recovery.code.wasm.provider_reference import inventory
        provider_data = inventory(base, spec['compilationReferences'], policy, run_tool, spec.get('compilationDeclarations'))
        index = out/'provider-reference-index.json'
        identity['providerReferenceIndexSha256'] = hashlib.sha256(encoded(provider_data)).hexdigest()
    if getattr(args,'resume',False):
        previous=json.loads((out/'identity.json').read_text())
        if previous!=identity:raise ValueError('Corpus resume source/tool identity changed')
    else:
        out=new_output(out,[manifest,rp,policy.exclusion_file]);write_json(out/'identity.json',identity);write_json(out/'request.json',spec)
    if provider_data is not None:
        _atomic(index, provider_data)
        source = dict(source, providerReferenceIndex=dict(path=str(index), sha256=identity['providerReferenceIndexSha256']))
    write_json(out/'plan.json',dict(types=len(owners),methods=len(md['methods']),selectedTypes=len(selected),selectedMethods=selected_methods,batches=[dict(batch=i+1,typeIndices=ids,methods=sum(md['types'][j]['methodCount']for j in ids))for i,ids in enumerate(batches)],oversizedOrMissingParentTypes=oversized,categories=dict(Counter(o['category']for o in owners))))
    evidence=out/'OriginalDeclarations';evidence.mkdir(exist_ok=True)
    for ti in sorted(selected):
        if ti in originals:(evidence/(str(ti)+'.txt')).write_text(originals[ti], newline="\n")
    receipts=[];generated={};native_owners={};started=time.monotonic()
    jobs=int(getattr(args,'jobs',1)or 1)
    if not 1<=jobs<=32:raise ValueError('Corpus export jobs must be 1-32')
    pending=[]
    for number,ids in enumerate(batches,1):
        job=out/'batches'/('%04d'%number);job.mkdir(parents=True,exist_ok=True)
        if stored_batch(job) is None:pending.append((number,str(job),ids))
    if jobs>1 and len(pending)>1:
        # Batches are independent complete families; each worker writes only its
        # own batch directory and receipt, so completion order cannot change output.
        import concurrent.futures,multiprocessing
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(jobs,len(pending)),mp_context=multiprocessing.get_context('spawn'))as pool:
            futures={pool.submit(_run_batch,job,batch_source(ids),ids,receiver_owners):number for number,job,ids in pending}
            for future in concurrent.futures.as_completed(futures):
                status=future.result()
                print(json.dumps(dict(corpusBatch=futures[future],totalBatches=len(batches),status=status,seconds=round(time.monotonic()-started,2))),flush=True)
    else:
        for number,job,ids in pending:
            status=_run_batch(job,batch_source(ids),ids,receiver_owners)
            print(json.dumps(dict(corpusBatch=number,totalBatches=len(batches),status=status,seconds=round(time.monotonic()-started,2))),flush=True)
    for number,ids in enumerate(batches,1):
        job=out/'batches'/('%04d'%number);receipt=job/'receipt.json';result=json.loads(receipt.read_text())
        receipts.append(dict(batch=number,receipt=str(receipt.relative_to(out)),sha256=digest(receipt),status=result['status'],
                             supersededReviewedMethods=result.get('supersededReviewedMethods', 0)))
        if 'report'in result:
            report=json.loads(Path(result['report']).read_text())
            for o in report['owners']:
                ti=o['typeIndex']
                if ti in archive_members and (not o.get('candidate') or set(o.get('emittedBodyMethodIndices',[]))!=archive_members[ti]
                        or o.get('unloweredConstructors')):
                    raise ValueError(f'Archived member selection could not be rendered exactly for type {ti}')
                native_owners[ti]=dict(o,report=result['report'])
            for m in report['matchedMethods']:
                if m['typeIndex'] not in archive_members or m['metadataMethodIndex'] in archive_ids:
                    generated[m['metadataMethodIndex']]=dict(status='matched',row=m,report=result['report'])
            for m in report['blockedMethods']:
                if md['methods'][m['metadataMethodIndex']]['declaringType'] in archive_members:
                    if m['metadataMethodIndex'] in archive_ids:
                        raise ValueError(f"Archived method {m['metadataMethodIndex']} has no complete source body")
                    continue
                if m['metadataMethodIndex']in generated:raise ValueError('Repeated corpus method identity')
                generated[m['metadataMethodIndex']]=dict(status='blocked',row=m,report=result['report'])
            for index in report.get('reviewedMethodIds', []):
                entry = generated[index]
                if entry['status'] != 'blocked' or index not in reviews:
                    raise ValueError('Method review lacks the original unmatched body')
                body = reviews[index]['body']
                entry.update(status='reviewed', row=dict(entry['row'], source=pinned(Path(body['path']),body['sha256']).decode('utf-8')))
            for owner in report['owners']:
                if not owner.get('candidate') or (owner.get('memberFragment') and not owner.get('embeddedIn')):
                    continue
                for proof in owner.get('runtimeDelegateMethods',[]):
                    i=proof['metadataMethodIndex']
                    if i in generated and generated[i]['status']=='blocked' and owner['typeIndex'] not in archive_members:
                        generated[i]=dict(status='runtime_delegate',row=proof,report=result['report'])
    _atomic(out/'progress.json',dict(status='collected',completedBatches=len(batches),totalBatches=len(batches),generatedMatches=sum(r['status']=='matched'for r in generated.values()),seconds=round(time.monotonic()-started,2),native='not_run',formalProjectChanged=False))
    from .wasm_receiver_bodies import collect, insert
    projections=collect(
        (e['row'] for e in generated.values() if e['status'] in ('matched','blocked','reviewed')),
        reviewed={i: e['row']['source'] for i, e in generated.items() if e['status']=='reviewed'},
    )
    from .wasm_receiver_bodies import supplemental_owners
    supplemental=supplemental_owners(out,projections,native_owners,receiver_owners,source,md,_run_batch,stored_batch,partition_families)
    destinations={};paths=set()
    for ti,o in sorted(native_owners.items()):
        if not o.get('candidate')or o.get('memberFragment'):continue
        metadata=owners[ti];parts=metadata['type'].split('.');safe_parts=[re.sub(r'[^A-Za-z0-9_.-]','_',part)or'Unnamed'for part in parts]
        rel=Path('Candidates')/metadata['assembly']/Path(*safe_parts[:-1])/(safe_parts[-1]+'.cs')
        if rel.as_posix().casefold() in paths:
            rel = rel.with_name(rel.stem+'__TypeDef'+str(ti)+'.cs')
        paths.add(rel.as_posix().casefold())
        p = out/rel
        p.parent.mkdir(parents=True, exist_ok=True)
        content=pinned(Path(o['report']).parent/o['candidate'], o['candidateSha256'])
        if ti in projections:
            content=insert(content.decode(),metadata['type'],projections[ti]).encode()
        p.write_bytes(content)
        destinations[ti] = dict(path=rel.as_posix(), sha256=digest(p))
    embedded_destinations(native_owners,destinations)
    summary=Counter();modules=defaultdict(Counter)
    with(out/'methods.jsonl').open('w', newline="\n")as mf,(out/'owners.jsonl').open('w', newline="\n")as of:
        for o in owners:
            ti=o['typeIndex'];native=native_owners.get(ti,{});target=destinations.get(ti);of.write(json.dumps(dict(o,target=target,renderGap=native.get('renderBlocked'),originalDeclaration=str(Path('OriginalDeclarations')/(str(ti)+'.txt'))if ti in selected else None),ensure_ascii=False)+'\n')
            t=md['types'][ti];integration_gaps={g['metadataMethodIndex']:g for g in native.get('unloweredConstructors',[])}
            for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                archived_sibling = ti in archive_members and m['index'] not in archive_ids
                entry=generated.get(m['index']);row=entry['row']if entry else{};status=o['category']if ti not in selected or archived_sibling else 'partial_body'if entry and entry['status']=='blocked'and any(a.get('partialBody')for a in row.get('attempts')or[])else matched_body_status(row)if entry and entry['status']=='matched'else'abstract_declaration'if m['flags']&0x400 else'unrestored_body'
                if entry and entry['status']=='reviewed' and target:
                    status='reviewed_body'
                if entry and entry['status']=='runtime_delegate' and target and ti in selected and not archived_sibling:
                    status='runtime_delegate'
                record=dict(metadataMethodIndex=m['index'],typeIndex=ti,type=o['type'],assembly=o['assembly'],name=m['name'],token=m['token'],category=o['category'],module=o['module'],compilerGenerated='<'in o['type']or'<'in m['name'],status=status,target=target,generationReport=entry['report']if entry else None,sourceBody={k:row[k]for k in ('segmentSha256','functionIndex','sha256')if k in row}or row.get('sourceBody'),failure=(row.get('attempts')or row.get('reason')) if entry and entry['status']=='blocked'else None,nativeVerified=False,adopted=False)
                if archived_sibling:
                    record['target']=None
                elif ti in archive_members:
                    if not target or not entry or entry['status']!='matched':raise ValueError('Missing archived source member')
                    if m['index'] in dispatch_ids:
                        record['category'] = 'runtime-dispatch'
                    elif m['index'] in call_ids:
                        record['category'] = 'runtime-ordinary-call'
                    else:
                        record['category'] = 'runtime-initializer'
                if 'externalCalls' in row:
                    record['externalCalls'] = row['externalCalls']
                fragment = row.get('source')
                if fragment is None:
                    fragment = next((a['partialBody']['source'] for a in row.get('attempts') or [] if a.get('partialBody')), None)
                if fragment is not None:
                    record['fragmentSha256'] = hashlib.sha256(fragment.encode('utf-8')).hexdigest()
                if ti in selected and m['index']in integration_gaps:
                    gap=integration_gaps[m['index']];record.update(recognizedBodyStatus=status,integrationGap=gap,status='unrestored_body',failure=[dict(pattern='constructor-integration',reason=gap['reason'])]);status=record['status']
                mf.write(json.dumps(record,ensure_ascii=False)+'\n');summary[status]+=1;modules[o['module']][status]+=1
    support=runtime_support(out,generated,supplemental)
    result=dict(status='exported_candidates',totalSourceTypes=len(owners),totalSourceMethods=len(md['methods']),selectedTypes=len(selected),selectedMethods=selected_methods,candidateFiles=len(paths),sourceTypesWithCandidate=len(destinations),statuses=dict(summary),modules={k:dict(v)for k,v in modules.items()},batches=receipts,blockedBatches=sum(r['status']=='blocked'for r in receipts),native='not_run',formalProjectChanged=False,adoptedMethods=0,limitations=['Every metadata method is accounted for; unsupported bodies remain explicit gaps, not recovered logic.','Candidate text is not a compilation, Play Mode, or adoption receipt.','External providers and excluded minigames retain source identities; they are not regenerated as application code.','Previously adopted methods retain their original receipts; this corpus does not replace formal project source.'],report=str(out/'corpus.json'))
    result['supersededReviewedMethods'] = sum(r['supersededReviewedMethods'] for r in receipts)
    if initializer_ids:
        result['archivedInitializerMethods']=sorted(initializer_ids)
        result['limitations'][2]='Only the selected original initializer bodies were emitted for archived types. Their other members remain archived.'
    if dispatch_ids:
        result['archivedDispatchMethods']=sorted(dispatch_ids)
        result['limitations'][2]='Archived types contribute only selected original initializers and verified concrete interface implementations.'
    if call_ids:
        result['archivedOrdinaryCallMethods'] = sorted(call_ids)
        result['limitations'][2] = 'Archived types contribute methods selected through verified initialization, dispatch and original call sites.'
    if nested_declarations:result['archivedNestedDeclarations']=sorted(nested_declarations)
    if supplemental:result['supplementalReceiverOwners']=supplemental
    result['runtimeSupport']=support
    result['catalogPins']={name:digest(out/name)for name in ('identity.json','plan.json','owners.jsonl','methods.jsonl')};write_json(out/'corpus.json',result);_atomic(out/'progress.json',dict(status='exported_candidates',completedBatches=len(batches),totalBatches=len(batches),counts=dict(summary),formalProjectChanged=False));return result
