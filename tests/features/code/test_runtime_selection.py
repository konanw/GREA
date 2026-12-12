import json
import hashlib

import pytest

from grea.recovery.code.wasm.corpus_replay import hash_file
from grea.recovery.code.wasm.runtime_selection import expand


def test_runtime_selection_closes_families_and_pins_each_batch(tmp_path):
    def write(name, data, *, lines=False):
        path = tmp_path / name
        path.write_text(''.join(json.dumps(row) + '\n' for row in data) if lines else json.dumps(data))
        return hash_file(path)

    source = dict(metadata={'sha256': 'm'}, dump={'sha256': 'd'}, segments=[{'sha256': 's'}],
                  metadataRegistrationAddress=1, codeRegistrationAddress=2)
    methods = [dict(metadataMethodIndex=i, typeIndex=i, assembly='A', token=str(i), status='matched_nonempty',
                    sourceBody={'sha256': str(i)}, fragmentSha256=str(i)) for i in range(6)]
    owners = [dict(typeIndex=i, assembly='A', category='game-business', target={'path': f'type{max(1,i)}.cs'})
              for i in range(6)]
    usage = dict(usage=dict(methodArguments=[{'typeDefinitionIndex': 0}]))
    fragments = [dict(metadataMethodIndex=2, dependenciesNotClaimedRestored=[3], baseConstructor={'metadataMethodIndex': 4},
                      stateIR={'metadataInitializers': [usage]}),
                 dict(metadataMethodIndex=3, dependenciesNotClaimedRestored=[2, 5]), dict(metadataMethodIndex=4)]
    for i in (3,5):
        methods[i]['assembly'] = owners[i]['assembly'] = 'B'
    digest = write('method-fragments.json', {'methods': fragments})
    receipt = write('batch.json', {'artifacts': {'method-fragments.json': digest}})
    pins = {'identity.json': write('identity.json', {'source': source}),
            'plan.json': write('plan.json', {'batches': [{'batch': 1, 'typeIndices': list(range(6))}]}),
            'owners.jsonl': write('owners.jsonl', owners, lines=True), 'methods.jsonl': write('methods.jsonl', methods, lines=True)}
    corpus = write('corpus.json', dict(status='exported_candidates', catalogPins=pins,
                                       batches=[dict(batch=1, receipt='batch.json', sha256=receipt)]))
    selection = dict(corpus={'path': 'corpus.json', 'sha256': corpus}, rootMethods=[2], callDepth=1)
    baseline = dict(typeIndices=[8], assemblies=['A','B'])
    scope, audit = expand(selection, tmp_path, baseline, source)
    assert scope['typeIndices'] == [0, 1, 2, 3, 4, 8] and baseline['typeIndices'] == [8]
    assert audit['visitedMethods'] == [2, 3, 4] and audit['boundary'] == [dict(method=3, reason='call-depth', callees=[5])]
    assert audit['rootBodies']['2']['fragmentSha256'] == '2'
    mixed = dict(selection,rootMethods=[3,2],rootCallDepths={'3':0,'2':2})
    expanded, checked = expand(mixed,tmp_path,baseline,source)
    assert expanded['typeIndices']==[0,1,2,3,4,5,8]
    assert (2,3,'A','B') in {(e['caller'],e['callee'],e['callerAssembly'],e['calleeAssembly']) for e in checked['ordinaryCallEdges']}
    assert set(checked['ordinaryCallBodies'])=={'2','3','4','5'}
    assert checked['ordinaryCallBodies']['5']['fragmentSha256']=='5'
    # A reached method whose type no batch covers (an archived type) has no recorded facts; it is not an error.
    narrow = dict(pins, **{'plan.json': write('plan.json', {'batches': [{'batch': 1, 'typeIndices': list(range(5))}]})})
    uncovered = write('corpus.json', dict(status='exported_candidates', catalogPins=narrow,
                                          batches=[dict(batch=1, receipt='batch.json', sha256=receipt)]))
    reached, _ = expand(dict(mixed, corpus={'path': 'corpus.json', 'sha256': uncovered}), tmp_path, baseline, source)
    assert reached['typeIndices'] == expanded['typeIndices']
    write('plan.json', {'batches': [{'batch': 1, 'typeIndices': list(range(6))}]})
    assert write('corpus.json', dict(status='exported_candidates', catalogPins=pins,
                                     batches=[dict(batch=1, receipt='batch.json', sha256=receipt)])) == corpus
    for depths in ({'9':1},{'3':True},{'2':65}):
        with pytest.raises(ValueError,match='depths'):
            expand(dict(mixed,rootCallDepths=depths),tmp_path,baseline,source)
    with pytest.raises(ValueError, match='no complete body'):
        expand(selection, tmp_path, dict(baseline, assemblies=['B']), source)
    with pytest.raises(ValueError, match='registration differs'):
        expand(selection, tmp_path, baseline, dict(source, segments=[]))
    write('method-fragments.json', {'methods': []})
    with pytest.raises(ValueError, match='evidence digest differs'):
        expand(selection, tmp_path, baseline, source)


def test_initialization_closure_uses_refreshed_root_and_keeps_scope_boundaries(tmp_path):
    source = dict(metadata={'sha256':'m'}, dump={'sha256':'d'}, segments=[{'sha256':'s'}],
                  metadataRegistrationAddress=1, codeRegistrationAddress=2)
    owners = [(1,'game-business'), (2,'game-business'), (3,'game-business'), (4,'archive-only')]
    def corpus(folder, refreshed, segment='s', stale=(), empty=()):
        folder.mkdir(exist_ok=True)
        def emit(name, value):
            p = folder/name
            p.write_text(''.join(json.dumps(r)+'\n' for r in value) if name.endswith('.jsonl') else json.dumps(value))
            return hash_file(p)
        methods = []
        for i,ti,name in [(10,1,'Run'),(20,2,'.ctor'),(21,2,'.cctor'),(30,3,'Helper'),
                          (40,4,'.ctor'),(41,4,'Update'),(42,4,'.cctor')]:
            status = 'archive-only' if ti==4 else 'partial_body' if i==10 and not refreshed else 'matched_nonempty'
            if i in stale:
                status='unrestored_body'
            methods.append(dict(metadataMethodIndex=i,typeIndex=ti,assembly='A',token=str(i),name=name,status=status,
                                sourceBody=dict(sha256=str(i),segmentSha256=segment),fragmentSha256=str(i)+str(refreshed)))
            if i in empty:
                methods[-1].update(name='.ctor',status='matched_original_noop',fragmentSha256=hashlib.sha256(b'').hexdigest())
                methods[-1]['sourceBody']['functionIndex']=100+i
        init = dict(kind='class-initialization',typeIndex=2,implicitInSource=True)
        fragments = [dict(metadataMethodIndex=10,dependenciesNotClaimedRestored=[20,30,40] if refreshed else []),
                     dict(metadataMethodIndex=20), dict(metadataMethodIndex=21,dependenciesNotClaimedRestored=[20],
                                                        stateIR=dict(operations=[init]))]
        block = emit('method-fragments.json',dict(methods=fragments))
        receipt = emit('receipt.json',dict(artifacts={'method-fragments.json':block}))
        pins = {'identity.json':emit('identity.json',dict(source=source)),
                'plan.json':emit('plan.json',dict(batches=[dict(batch=1,typeIndices=[1,2,3,4])])),
                'owners.jsonl':emit('owners.jsonl',[dict(typeIndex=i,category=k,assembly='A',
                                                      target=dict(path=str(i)) if i!=4 else None) for i,k in owners]),
                'methods.jsonl':emit('methods.jsonl',methods)}
        sha = emit('corpus.json',dict(status='exported_candidates',catalogPins=pins,
                                      batches=[dict(batch=1,receipt='receipt.json',sha256=receipt)]))
        return dict(path=str((folder/'corpus.json').relative_to(tmp_path)),sha256=sha)
    full = corpus(tmp_path/'full',False)
    selection = dict(corpus=full,rootCorpus=corpus(tmp_path/'latest',True),rootMethods=[10],
                     callDepth=0,includeInitializationDependencies=True)
    scope = dict(typeIndices=[1],assemblies=['A'])
    expanded,audit = expand(selection,tmp_path,scope,source)
    assert expanded['typeIndices']==[1,2] and scope['typeIndices']==[1]
    assert audit['visitedMethods']==[10,20,21,40]
    assert {(r['caller'],r['callee'],r['kind']) for r in audit['initializationEdges']}=={
        (10,20,'constructor'),(10,40,'constructor'),(20,21,'constructed-type-initializer'),
        (21,20,'constructor'),(21,21,'source-class-initialization')}
    assert set(audit['initializationBodies'])=={'20','21'}
    assert audit['rootBodies']['10']['fragmentSha256']=='10True'
    assert audit['initializationBodies']['20']['fragmentSha256']=='20False'
    assert dict(method=10,reason='call-depth',callees=[30]) in audit['boundary']
    assert dict(method=40,reason='outside-selected-assemblies-or-no-owner',typeIndex=4,sourceStatus='archive-only') in audit['boundary']
    assert expand(dict(selection,callDepth=1),tmp_path,scope,source)[0]['typeIndices']==[1,2,3]
    archive = dict(selection,includeArchivedInitializers=True)
    requested = []
    def raw(ids):
        requested.extend(ids)
        return {i:dict(metadataMethodIndex=i,typeIndex=4,token=str(i),segmentSha256='s',
                       functionIndex=i+100,sha256=str(i),source='Bind();' if i==40 else '',
                       dependenciesNotClaimedRestored=[41] if i==40 else []) for i in ids}
    selected, proof = expand(archive,tmp_path,scope,source,read_archived=raw)
    assert selected == dict(typeIndices=[1,2],assemblies=['A'],archivedInitializerMethods=[40,42])
    assert requested==[40,42] and proof['archivedInitializerMethods']==[40,42] and 'archivedInitializerMethods' not in scope
    assert dict(caller=40,callee=42,kind='constructed-type-initializer') in proof['initializationEdges']
    assert proof['initializationBodies']['40']['sourceBody']==dict(functionIndex=140,segmentSha256='s',sha256='40')
    assert proof['initializationBodies']['42']['status']=='matched_original_noop'
    assert dict(method=40,reason='call-depth',callees=[41]) in proof['boundary']
    with pytest.raises(ValueError,match='matching source body'):
        expand(archive,tmp_path,scope,source,read_archived=lambda ids:{})
    with pytest.raises(ValueError,match='matching source body'):
        expand(archive,tmp_path,scope,source,read_archived=lambda ids:{i:dict(r,segmentSha256='other') for i,r in raw(ids).items()})
    with pytest.raises(ValueError,match='raw source'):
        expand(archive,tmp_path,scope,source)
    with pytest.raises(ValueError,match='initialization dependencies'):
        expand(dict(archive,includeInitializationDependencies=False),tmp_path,scope,source,read_archived=raw)
    with pytest.raises(ValueError,match='differs from the original'):
        expand(dict(selection,rootCorpus=corpus(tmp_path/'other',True,'other')),tmp_path,scope,source)
    with pytest.raises(ValueError,match='call depth'):
        expand(dict(selection,includeInitializationDependencies=False),tmp_path,scope,source)
    stale=dict(selection,refreshInitializerBodies=True,corpus=corpus(tmp_path/'stale',False,stale=(20,21)))
    calls=[]
    def recovered(ids):
        calls.extend(ids)
        return {i:dict(metadataMethodIndex=i,typeIndex=2,token=str(i),segmentSha256='s',sha256=str(i),
                       functionIndex=100+i,source='Init();' if i==20 else '',dependenciesNotClaimedRestored=[21] if i==20 else [])
                for i in ids}
    selected,proof=expand(stale,tmp_path,scope,source,read_archived=recovered)
    assert set(calls)=={20,21} and len(calls)==2 and selected['typeIndices']==[1,2]
    assert proof['refreshedInitializerMethods']==[20,21] and proof['initializationBodies']['21']['status']=='matched_original_noop'
    _,failed=expand(stale,tmp_path,scope,source,read_archived=lambda ids:{})
    assert failed['refreshedInitializerMethods']==[] and not failed['initializationBodies']
    assert dict(method=20,reason='unrestored_body') in failed['boundary']

    # A prior generator emitted a real empty constructor with no base edge.
    # The current source reader proves it without changing its pinned body.
    old_empty=corpus(tmp_path/'empty',True,empty=(20,30))
    revisit=dict(corpus=old_empty,rootMethods=[20],callDepth=0,includeInitializationDependencies=True,
                 refreshInitializerBodies=True)
    child=dict(metadataMethodIndex=20,typeIndex=2,token='20',segmentSha256='s',functionIndex=120,
               sha256='20',source='',baseConstructor=dict(metadataMethodIndex=30))
    selected,proof=expand(revisit,tmp_path,scope,source,read_archived=lambda ids:{20:child} if 20 in ids else {})
    assert dict(caller=20,callee=30,kind='constructor') in proof['initializationEdges']
    assert proof['initializationBodies']['30']['status']=='matched_original_noop' and 3 in selected['typeIndices']
    with pytest.raises(ValueError,match='pinned body'):
        expand(revisit,tmp_path,scope,source,read_archived=lambda ids:{20:dict(child,functionIndex=900)})


def test_reached_ordinary_body_supplies_new_edges_and_records_unbound_methods(tmp_path, monkeypatch):
    source=dict(metadata={'sha256':'m'}, dump={'sha256':'d'}, segments=[{'sha256':'s'}],
                metadataRegistrationAddress=1,codeRegistrationAddress=2)
    def corpus(name, records, fragments):
        base=tmp_path/name
        base.mkdir()
        def write(path,data):
            file=base/path
            file.write_text(''.join(json.dumps(r)+'\n' for r in data) if path.endswith('.jsonl') else json.dumps(data))
            return hash_file(file)
        owners=[dict(typeIndex=i,assembly=a,category='game-business',target={'path':f'{i}.cs'}) for i,a in enumerate('AABBA')]
        pins={'identity.json':write('identity.json',dict(source=source)),
              'plan.json':write('plan.json',dict(batches=[dict(batch=0,typeIndices=list(range(5)))])),
              'owners.jsonl':write('owners.jsonl',owners),'methods.jsonl':write('methods.jsonl',records)}
        evidence=write('method-fragments.json',dict(methods=fragments))
        receipt=write('receipt.json',dict(artifacts={'method-fragments.json':evidence}))
        digest=write('corpus.json',dict(status='exported_candidates',catalogPins=pins,
                                        batches=[dict(batch=0,receipt='receipt.json',sha256=receipt)]))
        return dict(path=f'{name}/corpus.json',sha256=digest)
    def fragment(i, calls):
        return dict(metadataMethodIndex=i,typeIndex=i,token=str(i),segmentSha256='s',functionIndex=i+10,
                    sha256=f'body{i}',source=f'Call{i}();',dependenciesNotClaimedRestored=calls)
    fresh=fragment(1,[2,3])
    def record(i,complete):
        src=fragment(i,[])
        return dict(metadataMethodIndex=i,typeIndex=i,assembly='AABBA'[i],token=str(i),name=f'Run{i}',
                    status='matched_nonempty' if complete else 'unrestored_body',
                    sourceBody={k:src[k] for k in ('segmentSha256','functionIndex','sha256')} if complete else None,
                    fragmentSha256=hashlib.sha256(src['source'].encode()).hexdigest() if complete else None)
    original=corpus('old',[record(i,i in (0,2)) for i in range(5)],[fragment(0,[1]),fragment(2,[0])])
    updated=corpus('new',[record(i,True) for i in (0,1,2)],[fragment(0,[1]),fresh,fragment(2,[0])])
    sel=dict(corpus=original,rootMethods=[0],callDepth=3,refreshOrdinaryBodies=True)
    scope=dict(assemblies=['A','B'],typeIndices=[0])
    batches=[]
    def read(ids):
        batches.append(ids)
        return {1:fresh} if 1 in ids else {}
    for selection in (sel,dict(sel,rootCorpus=updated)):
        batches.clear()
        expanded,audit=expand(selection,tmp_path,scope,source,read_archived=read)
        assert expanded['typeIndices']==[0,1,2,3] and batches==[[1],[3]]
        assert audit['refreshedOrdinaryMethods']==[1] and audit['boundary']==[dict(method=3,reason='unrestored_body')]
        assert [(e['caller'],e['callee']) for e in audit['ordinaryCallEdges']]==[(0,1),(1,2),(1,3),(2,0)]
        assert audit['ordinaryCallBodies']['1']['sourceBody']['functionIndex']==11
        assert audit['ordinaryCallEdges'][1]['calleeAssembly']=='B'
    assert expand(dict(sel,refreshOrdinaryBodies=False),tmp_path,scope,source)[1]['visitedMethods']==[0,1]

    # A complete callee can have a corrected expression and new ordinary edges.
    baseline=corpus('complete-old',[record(i,True) for i in range(5)],
                    [fragment(0,[2]),fragment(2,[1]),fragment(1,[]),fragment(3,[]),fragment(4,[])])
    revised=dict(fragment(2,[3]),source='return -1;')
    new_pin=dict(record(2,True),fragmentSha256=hashlib.sha256(revised['source'].encode()).hexdigest())
    def follow(name, pin, **options):
        latest=corpus(name,[pin if i==2 else record(i,True) for i in range(5)],
                      [fragment(0,[2]),revised,fragment(1,[]),fragment(3,[]),fragment(4,[])])
        return expand(dict(sel,corpus=baseline,rootCorpus=latest,**options),tmp_path,scope,source,read_archived=read)[1]
    latest=follow('complete-new',new_pin)
    assert latest['visitedMethods']==[0,2,3]
    assert latest['ordinaryCallBodies']['2']['fragmentSha256']==new_pin['fragmentSha256']
    assert set(latest['ordinaryCallBodies'])=={'2','3'}
    assert follow('old-edges',new_pin,refreshOrdinaryBodies=False)['visitedMethods']==[0,1,2]
    for key in ('functionIndex','sha256','segmentSha256'):
        with pytest.raises(ValueError,match='pinned original'):
            follow('mismatched-'+key,dict(new_pin,sourceBody=dict(new_pin['sourceBody'],**{key:'other'})))
    with pytest.raises(ValueError,match='pinned original'):
        follow('other-token',dict(new_pin,token='other'))
    roots=dict(sel,rootCorpus=updated,rootMethods=[1])
    assert expand(roots,tmp_path,scope,source,read_archived=read)[1]['rootBodies']['1']==audit['ordinaryCallBodies']['1']
    for row in (dict(fresh,token='other'),dict(fresh,segmentSha256='other'),dict(fresh,source='Different();')):
        with pytest.raises(ValueError,match='matching source body|pinned source'):
            expand(roots,tmp_path,scope,source,read_archived=lambda ids:{1:row})
    with pytest.raises(ValueError,match='matching source body'):
        expand(roots,tmp_path,scope,source,read_archived=lambda ids:{})
    with pytest.raises(ValueError,match='raw source'):
        expand(sel,tmp_path,scope,source)
    with pytest.raises(ValueError,match='original metadata'):
        expand(dict(sel,includeVirtualDispatchDependencies=True),tmp_path,scope,source,read_archived=read)
    from grea.recovery.code.wasm import runtime_selection
    class Dispatch:
        def __init__(self,reader,receivers):
            assert reader is source and receivers=={0}

        def implementations(self,site):
            assert site==(3,'interface',1,'3')
            yield dict(declaration=3,kind='interface',slot=1,vtableSlot=6,receiverTypeIndex=0,implementation=4)
    monkeypatch.setattr(runtime_selection,'source_resolver',lambda path,identity:identity)
    monkeypatch.setattr(runtime_selection,'RuntimeDispatch',Dispatch)
    op=dict(kind='call',metadataMethodIndex=3,source=dict(dispatch='interface',slot=1,token='3'))
    raw={1:dict(fresh,stateIR=dict(operations=[op])),4:fragment(4,[2])}
    args=dict(read_archived=lambda ids:{i:raw[i] for i in ids if i in raw},source_root=tmp_path)
    nested=dict(sel,includeInitializationDependencies=True,callDepth=1)
    assert 4 not in expand(nested,tmp_path,scope,source,**args)[1]['visitedMethods']
    _,result=expand(dict(nested,includeVirtualDispatchDependencies=True),tmp_path,scope,source,**args)
    assert result['refreshedOrdinaryMethods']==[1,4] and result['virtualDispatchTargets'][0]['caller']==1
    assert result['initializationEdges']==[dict(caller=1,callee=4,kind='virtual-dispatch')]
    assert result['initializationBodies']['4']['sourceBody']['sha256']=='body4'


def test_owner_and_review_contracts_require_the_pinned_original_and_emitted_body():
    from grea.recovery.code.wasm.runtime_selection import check_contract_body
    bytecode=dict(segmentSha256='segment',functionIndex=31,sha256='raw')
    old=dict(assembly='A',typeIndex=7,token='0x06000001',status='partial_body',sourceBody=bytecode,fragmentSha256=None)
    declaration='public delegate void Notify(int value);'
    fingerprint=hashlib.sha256(declaration.encode()).hexdigest()
    latest=dict(old,status='runtime_delegate',fragmentSha256=fingerprint)
    proof=dict(**bytecode,kind='runtime-delegate-invoke',typeIndex=7,token=old['token'],source=declaration,metadataMethodIndex=10)
    check_contract_body(10,old,latest,{'segment'},proof,None)
    for changed in (dict(proof,kind='matched'),dict(proof,source='different'),dict(proof,functionIndex=32),dict(proof,metadataMethodIndex=9)):
        with pytest.raises(ValueError,match='delegate proof'):
            check_contract_body(10,old,latest,{'segment'},changed,None)
    with pytest.raises(ValueError,match='original method'):
        check_contract_body(10,dict(old,sourceBody=dict(bytecode,sha256='another')),latest,{'segment'},proof,None)
    with pytest.raises(ValueError,match='original method'):
        check_contract_body(10,dict(old,sourceBody=dict(bytecode,functionIndex=32)),latest,{'segment'},proof,None)
    reviewed=dict(latest,status='reviewed_body')
    review=dict(metadataMethodIndex=10,moduleSha256='segment',bodySha256='raw',body={'sha256':fingerprint})
    check_contract_body(10,old,reviewed,{'segment'},None,review)
    with pytest.raises(ValueError,match='method review'):
        check_contract_body(10,old,reviewed,{'segment'},None,dict(review,bodySha256='changed'))


def test_only_a_proved_factory_may_reopen_an_archived_interface_target(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from grea.recovery.code.wasm import runtime_selection as selection

    def write(name,rows):
        (tmp_path/name).write_text(''.join(json.dumps(row)+'\n' for row in rows))
    owners=[dict(typeIndex=i,assembly='App',category='archive-only' if i else 'game-business',
                 target=None if i else dict(path='Start.cs')) for i in (0,1)]
    write('owners.jsonl',owners)
    methods=[dict(metadataMethodIndex=i,typeIndex=ti,assembly='App',token=str(i),name=name,
                  status='archive-only' if ti else 'matched_nonempty',sourceBody={'sha256':str(i)},fragmentSha256=str(i))
             for i,(name,ti) in enumerate((('Dispatch',0),('Make',0),('Run',1),('.ctor',1),('Start',0),('Sibling',1),('IRun',0)))]
    write('methods.jsonl',methods)
    edge=dict(declaration=6,receiverTypeIndex=1,kind='interface',slot=0,vtableSlot=4,implementation=2)
    def facts(ti,i):
        sites=[(6,'interface',0,'6')] if i==0 else []
        return set(),set(),set(),[],sites,[(1,)] if i==1 else [],False
    class Factory:
        def __init__(self,*args,**options):pass
        def discover(self,i,calls,lookup):
            return [dict(factoryMethod=1,wrapper=1,constructor=3)] if i==4 else []
        def dispatch_targets(self,proof,sites,virtual,selected):
            assert sites and 0 in selected and 1 not in selected
            yield dict(edge,caller=4,wrapper=1)
    class Dispatch:
        def __init__(self,*args):pass
        def implementations(self,site):
            return [edge]
    monkeypatch.setattr(selection,'open_corpus',lambda *args:(lambda name:tmp_path/name,facts))
    monkeypatch.setattr(selection,'source_resolver',lambda *args:SimpleNamespace(metadata={'methods':methods}))
    monkeypatch.setattr(selection,'RuntimeDispatch',Dispatch)
    monkeypatch.setattr(selection,'ImplicitConstructors',Factory)
    scope=dict(typeIndices=[0],assemblies=['App'])
    request=dict(corpus=dict(path='base.json',sha256='a'*64),rootMethods=[0,4],callDepth=0,
                 includeInitializationDependencies=True,includeArchivedInitializers=True,includeActivatorConstructors=True,
                 includeVirtualDispatchDependencies=True)
    def raw(ids):
        return {i:dict(metadataMethodIndex=i,typeIndex=1,token=str(i),segmentSha256='source',sha256=str(i),functionIndex=i+10,
                       source='Handle();' if i==2 else '') for i in ids}
    def expand_case(opts,reader=raw):
        return expand(opts,tmp_path,scope,dict(segments=[{'sha256':'source'}]),read_archived=reader,source_root=tmp_path)
    _,off=expand_case(request)
    assert 'archivedDispatchBodies' not in off and any(e['method']==2 for e in off['boundary'])
    enabled=dict(request,includeArchivedFactoryDispatch=True)
    frozen,audit=expand_case(enabled)
    assert frozen['archivedDispatchBindings']==[edge] and audit['archivedInitializerMethods']==[3]
    assert set(audit['archivedDispatchBodies'])=={'2'} and audit['archivedDispatchBodies']['2']['sourceBody']['functionIndex']==12
    assert 5 not in audit['visitedMethods'] and all(e['method']!=2 for e in audit['boundary'])
    missing,audit=expand_case(enabled,lambda ids:{i:r for i,r in raw(ids).items() if i!=2})
    assert 'archivedDispatchBindings' not in missing and any(e['method']==2 for e in audit['boundary'])
    for option in ('includeActivatorConstructors','includeVirtualDispatchDependencies','includeArchivedInitializers'):
        with pytest.raises(ValueError,match='factory interfaces'):
            expand_case(dict(enabled,**{option:False}))


def test_archived_calls_follow_source_calls_and_callbacks_at_the_configured_depth(tmp_path, monkeypatch):
    from grea.recovery.code.wasm import runtime_selection as selection
    from grea.recovery.code.wasm.runtime_dispatch import ordinary_call_sites

    owners = [dict(typeIndex=0, assembly='App', category='game-business', target=dict(path='Start.cs')),
              dict(typeIndex=1, assembly='Content', category='archive-only', target=None),
              dict(typeIndex=2, assembly='Engine', category='external-provider', target=None)]
    rows = [dict(metadataMethodIndex=i, typeIndex=ti, assembly=owners[ti]['assembly'], token=str(i),
                 name='Method'+str(i), status='matched_nonempty' if i==0 else owners[ti]['category'],
                 sourceBody=None, fragmentSha256=None) for i,ti in enumerate((0,1,1,1,1,2))]
    for name, records in (('owners',owners),('methods',rows)):
        (tmp_path/(name+'.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in records))
    def fragment(i, dependencies, ops):
        return dict(metadataMethodIndex=i,typeIndex=rows[i]['typeIndex'],token=str(i),source='Body();',
                    sha256='b'*64,segmentSha256='source',functionIndex=i+2,
                    dependenciesNotClaimedRestored=dependencies,stateIR=dict(operations=ops))
    start = fragment(0,[1,2,4,5],[
        dict(kind='call',instruction=8,metadataMethodIndex=1,source=dict(token='1')),
        dict(kind='delegate-target',instruction=11,metadataMethodIndex=2),
        dict(kind='call',instruction=12,metadataMethodIndex=5,source=dict(token='5'))])
    nested = fragment(1,[3],[dict(kind='call',instruction=4,metadataMethodIndex=3,
                                  source=dict(token='3',dispatch='virtual'))])
    records = {0:start,1:nested,2:fragment(2,[],[]),3:fragment(3,[],[])}
    def facts(ti, i, *, call_sites=False):
        return ordinary_call_sites(records[i]) if call_sites else selection.fragment_facts(records[i])
    monkeypatch.setattr(selection,'open_corpus',lambda *args:(lambda name:tmp_path/name,facts))
    scope = dict(typeIndices=[0],assemblies=['App','Content'])
    options = dict(corpus=dict(path='baseline.json',sha256='a'*64),rootMethods=[0],callDepth=2)
    def select(options):
        return selection.expand(options,tmp_path,scope,dict(segments=[dict(sha256='source')]),
                                read_archived=lambda ids:{i:records[i] for i in ids if i in records})

    off, _ = select(options)
    assert 'archivedOrdinaryCallBindings' not in off
    enabled = dict(options, includeArchivedOrdinaryCalls=True)
    frozen, audit = select(enabled)
    assert frozen['archivedOrdinaryCallBindings'] == [
        dict(caller=0,callee=1,instruction=8,kind='call'),dict(caller=0,callee=2,instruction=11,kind='delegate-target'),
        dict(caller=1,callee=3,instruction=4,kind='virtual-declaration')]
    assert set(audit['archivedOrdinaryCallBodies']) == {'1','2','3'}
    assert {r['method'] for r in audit['boundary'] if r['reason']=='outside-selected-assemblies-or-no-owner'} == {4,5}
    assert set(select(dict(enabled,callDepth=1))[1]['archivedOrdinaryCallBodies']) == {'1','2'}
    assert set(select(dict(enabled,callDepth=1,includeSameTypeArchivedCalls=True))[1]['archivedOrdinaryCallBodies']) == {'1','2','3'}
    owners.append(dict(typeIndex=3,assembly='Content',category='archive-only',target=None))
    rows[3]['typeIndex'] = 3
    records[3]['typeIndex'] = 3
    for name, entries in (('owners',owners),('methods',rows)):
        (tmp_path/(name+'.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in entries))
    cross = dict(enabled,callDepth=1,includeSameTypeArchivedCalls=True)
    assert set(select(cross)[1]['archivedOrdinaryCallBodies']) == {'1','2'}
    assert set(select(dict(cross,callDepth=2))[1]['archivedOrdinaryCallBodies']) == {'1','2','3'}


def test_newly_complete_callers_follow_their_edges_at_the_requested_depth(tmp_path):
    source = dict(metadata={'sha256':'metadata'}, dump={'sha256':'dump'}, segments=[{'sha256':'segment'}],
                  metadataRegistrationAddress=1, codeRegistrationAddress=2)

    def corpus(name, statuses, changed=False):
        base = tmp_path/name
        base.mkdir()
        def write(path, value, lines=False):
            (base/path).write_text(''.join(json.dumps(row)+'\n' for row in value) if lines else json.dumps(value))
            return hash_file(base/path)
        owners = [dict(typeIndex=i,assembly='A',category='game-business',target={'path':f'Candidates/A/T{i}.cs'})
                  for i in range(4)]
        rows = [dict(metadataMethodIndex=i,typeIndex=i,assembly='A',token=i+11,name=f'M{i}',status=status,
                     target=owners[i]['target'],sourceBody=dict(segmentSha256='segment',sha256=f'body{i}',functionIndex=100+i),
                     fragmentSha256=f'fragment{i}') for i,status in enumerate(statuses)]
        if changed:
            rows[1]['sourceBody']['sha256'] = 'different'
        fragment = write('method-fragments.json', dict(methods=[
            dict(metadataMethodIndex=i,dependenciesNotClaimedRestored=([2] if i==1 else [])) for i in range(4)]))
        receipt = write('receipt.json',dict(artifacts={'method-fragments.json':fragment}))
        pins = {'identity.json':write('identity.json',{'source':source}), 'owners.jsonl':write('owners.jsonl',owners,True),
                'methods.jsonl':write('methods.jsonl',rows,True),
                'plan.json':write('plan.json',{'batches':[dict(batch=1,typeIndices=list(range(4)))]})}
        sha = write('corpus.json',dict(status='exported_candidates',catalogPins=pins,batches=[dict(batch=1,receipt='receipt.json',sha256=receipt)]))
        return dict(path=f'{name}/corpus.json',sha256=sha)
    complete = 'matched_nonempty'
    before = corpus('before',[complete,'partial_body',complete,'outside-selection'])
    after = corpus('after',[complete]*4)
    scope = dict(typeIndices=[0,1],assemblies=['A'])
    delta = dict(baselineCorpus=before,callDepth=1)
    options = dict(corpus=before,rootCorpus=after,rootMethods=[0],callDepth=1,newlyCompleteCallers=delta)
    expanded, proof = expand(options,tmp_path,scope,source)
    assert expanded['typeIndices']==[0,1,2] and proof['rootMethods']==[0,1] and options['rootMethods']==[0]
    assert proof['newlyCompleteCallers']==dict(baselineCorpusSha256=before['sha256'],callDepth=1,methods=[1])
    assert proof['ordinaryCallEdges']==[dict(caller=1,callee=2,callerAssembly='A',calleeAssembly='A')]
    with pytest.raises(ValueError,match='differs from its original method'):
        expand(dict(options,rootCorpus=corpus('changed',[complete]*4,True)),tmp_path,scope,source)
    with pytest.raises(ValueError,match='rootCorpus'):
        expand({k:v for k,v in options.items() if k!='rootCorpus'},tmp_path,scope,source)


def test_emitted_constructor_sites_require_matching_generated_and_original_bodies(tmp_path):
    import hashlib
    import json
    import pytest
    from grea.recovery.code.wasm.runtime_selection import emitted_constructor_calls
    def digest(data):
        return hashlib.sha256(data).hexdigest()
    source=dict(functionIndex=9,segmentSha256='a'*64,sha256='b'*64)
    packet=dict(functionIndex=17,segmentSha256='c'*64,sha256='d'*64)
    member='return new Request();'
    target=tmp_path/'Holder.cs'
    target.write_text('class Holder {}')
    ledger=dict(metadataMethodIndex=0,typeIndex=2,token='0x06000001',assembly='Example',
                target=dict(path=target.name,sha256=digest(target.read_bytes())),status='matched_nonempty',
                sourceBody=source,fragmentSha256=digest(member.encode()))
    catalog=tmp_path/'methods.jsonl'
    catalog.write_text(json.dumps(ledger)+'\n')
    record=dict(source=member,metadataMethodIndex=0,typeIndex=2,token=ledger['token'],**source,
                dependenciesNotClaimedRestored=[1],stateIR=dict(operations=[
                    dict(kind='construct',instruction=4,metadataMethodIndex=1,source=packet),
                    dict(kind='construct-inlined-empty',instruction=13,metadataMethodIndex=1,source=source,constructor=packet)]))
    metadata=[dict(token=ledger['token']),dict(name='.ctor',flags=6)]
    def bind(row=record,selected=None):
        return emitted_constructor_calls(lambda name: tmp_path/name,tmp_path,{0},{2} if selected is None else selected,
                                         {2:'Example'},metadata,lambda ids:{0:row})
    sites,pins=bind()
    assert [(e['instruction'],e['kind'],e['source']) for e in sites] == [
        (4,'construct',packet),(13,'construct-inlined-empty',packet)]
    assert pins[0]['sourceBody']==source
    for row in (dict(record,sha256='e'*64),dict(record,source='return null;'),dict(record,dependenciesNotClaimedRestored=[])):
        with pytest.raises(ValueError):bind(row)
    with pytest.raises(ValueError):bind(selected=set())
    target.write_text('class Other {}')
    with pytest.raises(ValueError):bind()


def test_base_classes_of_selected_types_are_selected_with_their_families(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from grea.recovery.code.wasm import runtime_selection as selection

    def write(name, rows):
        (tmp_path/name).write_text(''.join(json.dumps(row)+'\n' for row in rows))
    files = {0: 'Start.cs', 1: 'Base.cs', 2: 'Root_1.cs', 3: 'Other.cs', 5: 'Base.cs', 6: 'Plugin.cs'}
    owners = [dict(typeIndex=i, assembly='App', category='game-business', target=dict(path=path)) for i, path in files.items()]
    owners.append(dict(typeIndex=4, assembly='App', category='archive-only', target=None))
    write('owners.jsonl', owners)
    methods = [dict(metadataMethodIndex=0, typeIndex=0, assembly='App', token='0', name='Run', status='matched_nonempty',
                    sourceBody={'sha256': '0'}, fragmentSha256='0')]
    write('methods.jsonl', methods)
    # Start : Base : Root<Start> : object; Base shares its file with a nested type; Plugin : an archived class.
    parents = {0: 10, 1: 11, 2: 12, 3: 12, 4: 12, 5: 12, 6: 13}
    registered = {10: dict(typeDefinitionIndex=1), 11: dict(definition=dict(typeDefinitionIndex=2), arguments=[]),
                  12: dict(typeKind=28, name='object'), 13: dict(typeDefinitionIndex=4)}
    resolver = SimpleNamespace(metadata=dict(methods=methods, types=[dict(parentTypeIndex=parents[i]) for i in range(7)]),
                               registered_type=lambda index: registered[index])
    monkeypatch.setattr(selection, 'open_corpus',
                        lambda *args: (lambda name: tmp_path/name, lambda ti, i, **kw: (set(), set(), set(), [], [], [], False)))
    monkeypatch.setattr(selection, 'source_resolver', lambda *args: resolver)
    scope = dict(typeIndices=[0, 6], assemblies=['App'])
    request = dict(corpus=dict(path='base.json', sha256='a'*64), rootMethods=[0], callDepth=1)
    source = dict(segments=[{'sha256': 'source'}])
    plain, audit = expand(request, tmp_path, scope, source, source_root=tmp_path)
    assert plain['typeIndices'] == [0, 6] and 'inheritedBaseTypes' not in audit
    widened, audit = expand(dict(request, includeBaseTypes=True), tmp_path, scope, source, source_root=tmp_path)
    assert widened['typeIndices'] == [0, 1, 2, 5, 6]
    assert audit['inheritedBaseTypes'] == [dict(typeIndex=1, derivedTypeIndex=0), dict(typeIndex=2, derivedTypeIndex=1)]
    assert audit['addedTypeIndices'] == [1, 2, 5]
    with pytest.raises(ValueError, match='original metadata'):
        expand(dict(request, includeBaseTypes=True), tmp_path, scope, source)
    with pytest.raises(ValueError, match='original metadata'):
        expand(dict(request, includeBaseTypes=1), tmp_path, scope, source, source_root=tmp_path)


def test_archived_generic_helpers_are_read_before_their_caller_is_asked_what_they_construct():
    from grea.recovery.code.wasm.runtime_selection import read_wrappers

    reads, cache = [], {}
    rows = {7: dict(metadataMethodIndex=7, token='a'), 8: dict(metadataMethodIndex=8, token='stale')}
    def read(ids):
        reads.append(list(ids))
        return {i: rows[i] for i in ids if i in rows}
    usable = lambda i, row: row['token'] == 'a'
    facts = lambda row: ('facts', row['metadataMethodIndex'])
    sites = [(7, 40, None), (8, 41, 1024), (9, 42, None), (7, 43, None), (5, None, None), (6, 44, None)]
    read_wrappers(sites, {7, 8, 9}, cache, read, usable, facts)
    # One batch for the caller: generic sites only, archived members only, each helper once.
    assert reads == [[7, 8, 9]]
    # A body that differs from the archived declaration, or that could not be lowered, yields no facts.
    assert cache == {7: ('facts', 7), 8: None, 9: None}
    read_wrappers(sites, {7, 8, 9}, cache, read, usable, facts)
    assert reads == [[7, 8, 9]]
    read_wrappers([(5, None, None)], {5}, cache, read, usable, facts)
    assert reads == [[7, 8, 9]]
    full = {i: None for i in range(1024)}
    with pytest.raises(ValueError, match='wrapper budget'):
        read_wrappers([(2000, 1, None)], {2000}, full, read, usable, facts)


def test_a_request_is_read_with_the_methods_expected_next_and_alone_when_that_row_is_not_accepted():
    from grea.recovery.code.wasm.runtime_selection import AheadReads

    reads = []
    def read(ids):
        reads.append(list(ids))
        if 13 in ids and len(ids) > 1:
            raise RuntimeError('one unrequested method cannot be lowered')
        # Method 3 comes back differently in a batch; method 4 has no row at all.
        return {i: dict(method=i, batch=len(ids)) for i in ids if i != 4 and (i != 9 or len(ids) == 1)}
    upcoming = {1: [3, 2, 2, 1, 4], 5: [1, 2], 6: [13, 7], 8: [7, 9]}
    rows = AheadReads(read, lambda i: upcoming.get(i, ()))
    alone = lambda row: row['batch'] == 1
    whatever = lambda row: True

    assert rows.get(1, whatever) == dict(method=1, batch=4)
    assert reads == [[1, 2, 3, 4]]
    # Rows already read are answered without another read, also when a later request names them again.
    assert rows.get(2, whatever) == dict(method=2, batch=4) and rows.get(5, whatever) == dict(method=5, batch=1)
    assert reads == [[1, 2, 3, 4], [5]]
    # A row that was read ahead and is not the accepted one is read again alone, once.
    assert rows.get(3, alone) == dict(method=3, batch=1) and rows.get(3, alone) == dict(method=3, batch=1)
    assert reads[2:] == [[3]]
    # So is a row the batch did not return; the single read decides, as it did before.
    assert rows.get(4, whatever) is None and rows.get(4, whatever) is None
    assert reads[3:] == [[4]]
    # A batch that fails is not evidence about the request, and its other members are not tried again.
    assert rows.get(6, whatever) == dict(method=6, batch=1)
    assert reads[4:] == [[6, 7, 13], [6]]
    assert rows.get(8, whatever) == dict(method=8, batch=2) and reads[6:] == [[8, 9]]
    assert rows.get(9, whatever) == dict(method=9, batch=1) and reads[7:] == [[9]]
    # A read never exceeds one batch, and nothing is read ahead once enough rows are held.
    wide = AheadReads(read, lambda i: range(100, 100 + 3 * AheadReads.BATCH))
    wide.get(20, whatever)
    assert len(reads[-1]) == AheadReads.BATCH and reads[-1][0] == 20
    wide.rows.update((i, None) for i in range(10**6, 10**6 + AheadReads.HELD))
    wide.get(21, whatever)
    assert reads[-1] == [21]


@pytest.mark.parametrize('site_method,constructing_method', [(0, 4), (4, 0)])
def test_a_constructed_archived_class_supplies_the_slots_selected_code_dispatches_on(tmp_path, monkeypatch, site_method,
                                                                                    constructing_method):
    from types import SimpleNamespace
    from grea.recovery.code.wasm import runtime_selection as selection

    def write(name, rows):
        (tmp_path/name).write_text(''.join(json.dumps(row)+'\n' for row in rows))
    write('owners.jsonl', [dict(typeIndex=i, assembly='App', category='archive-only' if i else 'game-business',
                                target=None if i else dict(path='Start.cs')) for i in (0, 1, 2)])
    methods = [dict(metadataMethodIndex=i, typeIndex=ti, assembly='App', token=str(i), name=name,
                    status='archive-only' if ti else 'matched_nonempty', sourceBody={'sha256': str(i)}, fragmentSha256=str(i))
               for i, (name, ti) in enumerate((('Tick', 0), ('Make', 0), ('Run', 1), ('.ctor', 1), ('Start', 0), ('Sibling', 1),
                                               ('IRun', 0), ('.ctor', 2), ('Run', 2), ('Step', 2)))]
    write('methods.jsonl', methods)
    site = (6, 'interface', 0, '6')
    edge = dict(declaration=6, receiverTypeIndex=1, kind='interface', slot=0, vtableSlot=4, implementation=2)
    inner = dict(declaration=6, receiverTypeIndex=2, kind='interface', slot=0, vtableSlot=4, implementation=8)
    own = dict(declaration=9, receiverTypeIndex=2, kind='virtual', slot=1, vtableSlot=1, implementation=9)
    def facts(ti, i):
        return set(), set(), set(), [], [list(site)] if i == site_method else [], [], False
    class Factory:
        def __init__(self, *args, **options): pass
        def discover(self, i, calls, lookup):
            return [dict(factoryMethod=1, constructor=3)] if i == constructing_method else []
    class Dispatch:
        def __init__(self, *args): pass
        def implementations(self, asked, *, receiver=None):
            if tuple(asked) == (9, 'virtual', 1, '9'):
                return [own] if receiver == 2 else []
            assert tuple(asked) == site
            return [edge] if receiver == 1 else [inner] if receiver == 2 else []
    monkeypatch.setattr(selection, 'open_corpus', lambda *args: (lambda name: tmp_path/name, facts))
    monkeypatch.setattr(selection, 'source_resolver', lambda *args: SimpleNamespace(metadata={'methods': methods}))
    monkeypatch.setattr(selection, 'RuntimeDispatch', Dispatch)
    monkeypatch.setattr(selection, 'ImplicitConstructors', Factory)
    scope = dict(typeIndices=[0], assemblies=['App'])
    request = dict(corpus=dict(path='base.json', sha256='a'*64), rootMethods=[0, 4], callDepth=0,
                   includeInitializationDependencies=True, includeArchivedInitializers=True, includeActivatorConstructors=True,
                   includeVirtualDispatchDependencies=True, includeArchivedFactoryDispatch=True)
    def raw(ids):
        # The archived member constructs a second archived class and calls a slot that class declares.
        step = dict(kind='call', metadataMethodIndex=9, source=dict(dispatch='virtual', slot=1, token='9'))
        return {i: dict(metadataMethodIndex=i, typeIndex=methods[i]['typeIndex'], token=str(i), segmentSha256='source', sha256=str(i),
                        functionIndex=i+10, source='Handle();' if i == 2 else '', dependenciesNotClaimedRestored=[7] if i == 2 else [],
                        stateIR=dict(operations=[step] if i == 2 else []))
                for i in ids}
    def expand_case(options, reader=raw):
        return expand(options, tmp_path, scope, dict(segments=[{'sha256': 'source'}]), read_archived=reader, source_root=tmp_path)

    # The class is constructed and its constructor generated, but nothing proves which object the call receives.
    frozen, audit = expand_case(request)
    assert 'archivedDispatchBindings' not in frozen and audit['archivedInitializerMethods'] == [3]
    assert 2 not in audit['visitedMethods']
    assert any(e['reason'] == 'no-proved-virtual-receiver' and e['method'] == site_method for e in audit['boundary'])

    frozen, audit = expand_case(dict(request, includeInstantiatedArchivedDispatch=True))
    assert frozen['archivedDispatchBindings'] == [edge, own]
    assert audit['instantiatedDispatchTargets'] == [dict(edge, caller=site_method), dict(own, caller=2)]
    assert set(audit['archivedDispatchBodies']) == {'2', '9'} and 5 not in audit['visitedMethods']
    # The class the archived member constructs answers the slot it declares itself, but not the selected
    # interface: only a class that selected code constructs answers that.
    assert audit['archivedInitializerMethods'] == [3, 7] and 8 not in audit['visitedMethods']
    assert dict(caller=site_method, callee=2, kind='instantiated-type-dispatch') in audit['initializationEdges']
    # A member that cannot be generated stays out, with its binding.
    frozen, audit = expand_case(dict(request, includeInstantiatedArchivedDispatch=True),
                                lambda ids: {i: r for i, r in raw(ids).items() if i != 2})
    assert 'archivedDispatchBindings' not in frozen and any(e['method'] == 2 for e in audit['boundary'])
    with pytest.raises(ValueError, match='instantiated archived types'):
        expand_case(dict(request, includeInstantiatedArchivedDispatch=True, includeArchivedFactoryDispatch=False))


def test_a_class_that_only_archived_members_construct_is_reported_when_its_constructor_cannot_be_generated(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from grea.recovery.code.wasm import runtime_selection as selection

    def write(name, rows):
        (tmp_path/name).write_text(''.join(json.dumps(row)+'\n' for row in rows))
    write('owners.jsonl', [dict(typeIndex=i, assembly='App', category='archive-only' if i else 'game-business',
                                target=None if i else dict(path='Start.cs')) for i in (0, 1, 2)])
    methods = [dict(metadataMethodIndex=i, typeIndex=ti, assembly='App', token=str(i), name=name,
                    status='archive-only' if ti else 'matched_nonempty', sourceBody={'sha256': str(i)}, fragmentSha256=str(i))
               for i, (name, ti) in enumerate((('Start', 0), ('.ctor', 1), ('.ctor', 2)))]
    write('methods.jsonl', methods)
    calls = {0: {1}}
    monkeypatch.setattr(selection, 'open_corpus', lambda *args: (lambda name: tmp_path/name,
                                                                lambda ti, i: (calls.get(i, set()), set(), set(), [], [], [], False)))
    request = dict(corpus=dict(path='base.json', sha256='a'*64), rootMethods=[0], callDepth=0,
                   includeInitializationDependencies=True, includeArchivedInitializers=True)
    def raw(ids):
        # The first archived constructor is generated and constructs the second, which cannot be.
        return {i: dict(metadataMethodIndex=i, typeIndex=1, token=str(i), segmentSha256='source', sha256=str(i), functionIndex=i+10,
                        source='', dependenciesNotClaimedRestored=[2]) for i in ids if i == 1}
    frozen, audit = expand(request, tmp_path, dict(typeIndices=[0], assemblies=['App']), dict(segments=[{'sha256': 'source'}]),
                           read_archived=raw)
    assert frozen['archivedInitializerMethods'] == [1]
    assert [e for e in audit['boundary'] if e['method'] == 2] == [dict(method=2, reason='archived-initializer-unrecovered', callers=[1],
                                                                    typeIndex=2, sourceStatus='archive-only')]
    # A class the selected code itself constructs still needs its constructor.
    with pytest.raises(ValueError, match='Method 1 lacks a complete matching source body'):
        expand(request, tmp_path, dict(typeIndices=[0], assemblies=['App']), dict(segments=[{'sha256': 'source'}]),
               read_archived=lambda ids: {})
