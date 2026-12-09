import pytest
from grea.recovery.code.wasm.candidate_corpus import classify, partition_families
import hashlib,json
from pathlib import Path
from types import SimpleNamespace
from grea.recovery.code.wasm.candidate_corpus import export, runtime_support
from recovery.code.wasm.test_owner_candidates import fixture


def test_runtime_support_collects_full_and_partial_requirements_once(tmp_path):
    rows={0:dict(row=dict(requiredRuntimeSupport=['wasm-float32'])),
          1:dict(row=dict(attempts=[dict(partialBody=dict(requiredRuntimeSupport=['grea-gap','wasm-float32']))]))}
    result=runtime_support(tmp_path,rows)
    assert {r['builtin']for r in result}=={'grea-gap','wasm-float32'}
    for row in result:
        assert row['requiredInConsumingAssembly']
        assert hashlib.sha256((tmp_path/row['path']).read_bytes()).hexdigest()==row['sha256']
    with pytest.raises(ValueError,match='Unknown corpus runtime support'):
        runtime_support(tmp_path,{0:dict(row=dict(requiredRuntimeSupport=['unknown']))})


def test_scope_exclusions_win_and_external_providers_are_not_business():
    scope={'assemblies':['Game'],'_excluded':{3},'moduleRules':[{'typePrefix':'SDK.','module':'sdk','category':'third-party-provider'}]}
    assert classify('Game','SDK.Foo',3,scope)==('archive-only','excluded-minigames')
    assert classify('System','Foo',4,scope)==('external-provider','System')
    assert classify('Game','SDK.Foo',4,scope)==('third-party-provider','sdk')
    assert classify('Game','Game.Foo',5,scope)==('game-business','Game')
    scope['_providers']={3:'sdk',5:'sdk'}
    assert classify('Game','SDK.Foo',3,scope)==('archive-only','excluded-minigames')
    assert classify('Game','Game.Foo',5,scope)==('third-party-provider','sdk')
    assert classify('Game','Game.FooAdapter',6,scope)==('game-business','Game')


def test_family_partition_keeps_nested_owners_together_and_accounts_oversized():
    types=[dict(index=i,byvalTypeIndex=100+i,declaringIl2CppTypeIndex=p,methodCount=n)for i,(p,n)in enumerate([(-1,3),(100,4),(-1,2),(-1,40000)])]
    batches,gaps=partition_families(types,{0,1,2,3},max_types=2,max_methods=5)
    assert batches==[[0,1],[2]]and gaps==[3]
    assert partition_families(types,{1})==([],[1])
    types[0]['declaringIl2CppTypeIndex']=101
    with pytest.raises(ValueError,match='Cyclic'):partition_families(types,{0,1})


def test_deep_embedded_targets_resolve_before_parent_order_and_stay_report_scoped():
    from grea.recovery.code.wasm.candidate_corpus import embedded_destinations
    owners={1:dict(report='a',candidate='child',embeddedIn='middle'),2:dict(report='a',candidate='middle',embeddedIn='root'),3:dict(report='a',candidate='root'),4:dict(report='b',candidate='root'),5:dict(report='b',candidate='orphan',embeddedIn='middle')}
    targets={3:dict(path='A.cs',sha256='a'*64),4:dict(path='B.cs',sha256='b'*64)}
    embedded_destinations(owners,targets)
    assert targets[1]==dict(path='A.cs',sha256='a'*64,embeddedInTypeIndex=2)
    assert targets[2]['embeddedInTypeIndex']==3 and 5 not in targets
    owners[2]['embeddedIn']='child'
    with pytest.raises(ValueError,match='Cyclic'):embedded_destinations(owners,{3:targets[3]})


def test_ambiguous_embedded_parent_does_not_acquire_an_arbitrary_target():
    from grea.recovery.code.wasm.candidate_corpus import embedded_destinations
    owners={1:dict(report='a',candidate='child',embeddedIn='parent'),2:dict(report='a',candidate='parent'),3:dict(report='a',candidate='parent')}
    targets={2:dict(path='A.cs',sha256='a'*64)}
    embedded_destinations(owners,targets)
    assert 1 not in targets


def corpus_request(tmp_path,disposition=None):
    spec,_=fixture(tmp_path)
    dump=tmp_path/'dump'
    dump.write_text('// Image 0: Game.dll - 0\n// Image 1: mscorlib.dll - 1\n'+dump.read_text())
    spec['dump']['sha256']=hashlib.sha256(dump.read_bytes()).hexdigest()
    def pin(name,data):
        p=tmp_path/name;p.write_text(json.dumps(data));return dict(path=name,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    excluded=[dict(typeIndex=0,type='Example.Node',disposition='archive-only')]if disposition=='archive-only'else[]
    scope=dict(assemblies=['Game'],exclusions=pin('exclusions.json',dict(excludedTypes=excluded)))
    if disposition=='standard-provider':scope['standardProviders']=pin('providers.json',dict(types=[dict(typeIndex=0,type='Example.Node',provider='standard-sdk')]))
    request=pin('corpus-request.json',dict(schemaVersion=1,sourceRequest=pin('source-request.json',spec),scope=scope))
    return SimpleNamespace(manifest=str(tmp_path/request['path']),expected_manifest=request['sha256'],output=str(tmp_path/'corpus'),resume=False)


def test_full_corpus_accounts_source_and_resumes_only_unchanged_artifacts(tmp_path):
    args=corpus_request(tmp_path);result=export(args);out=Path(args.output)
    assert result['selectedTypes']==1 and result['selectedMethods']==3
    assert result['candidateFiles']==1 and result['blockedBatches']==0
    assert result['statuses']=={'matched_nonempty':2,'matched_original_noop':1}
    assert not result['formalProjectChanged']and result['native']=='not_run'
    owners=[json.loads(line)for line in(out/'owners.jsonl').read_text().splitlines()]
    assert owners[1]['category']=='external-provider'and owners[1]['target']is None
    assert not(out/'OriginalDeclarations/1.txt').exists()
    methods=[json.loads(line)for line in(out/'methods.jsonl').read_text().splitlines()]
    assert [m['metadataMethodIndex']for m in methods]==[0,1,2]
    assert all(not m['adopted']and not m['nativeVerified']for m in methods)
    args.resume=True
    assert export(args)==result
    assert len(list((out/'batches/0001').glob('attempt-*')))==1
    receipt=json.loads((out/'batches/0001/receipt.json').read_text())
    artifact=out/'batches/0001'/next(iter(receipt['artifacts']))
    artifact.write_bytes(artifact.read_bytes()+b' ')
    with pytest.raises(ValueError,match='checkpoint artifact changed'):export(args)


def test_unlowered_recognized_constructor_keeps_owner_but_counts_as_unrestored(tmp_path):
    from recovery.code.wasm.test_folded_base_constructor import fixture as constructor_fixture
    original=constructor_fixture(tmp_path,different_body=True)
    def pin(path):return dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    excluded=tmp_path/'exclusions.json';excluded.write_text(json.dumps(dict(excludedTypes=[])))
    request=tmp_path/'corpus-request.json';request.write_text(json.dumps(dict(schemaVersion=1,sourceRequest=pin(Path(original.manifest)),scope=dict(assemblies=['Game'],typeIndices=[0,1],exclusions=pin(excluded)))))
    args=SimpleNamespace(manifest=str(request),expected_manifest=pin(request)['sha256'],output=str(tmp_path/'corpus'),resume=False)
    result=export(args);out=Path(args.output)
    rows=[json.loads(line)for line in(out/'methods.jsonl').read_text().splitlines()];child=rows[0]
    assert result['selectedMethods']==2 and result['statuses']=={'unrestored_body':1,'matched_nonempty':1}
    assert child['status']=='unrestored_body'and child['recognizedBodyStatus']=='matched_nonempty'and child['target']
    assert child['failure'][0]['pattern']=='constructor-integration'and child['sourceBody']['sha256']
    report=json.loads(Path(child['generationReport']).read_text())
    assert any(m['metadataMethodIndex']==0 and m['source']=='this.@stored = @value;'for m in report['matchedMethods'])
    assert not report['owners'][0]['allBodiesPresent']and report['owners'][0]['missingMethods']==[0]


def test_target_api_evidence_is_resolved_before_batch_requests_move(tmp_path):
    args=corpus_request(tmp_path);source=tmp_path/'source-request.json';spec=json.loads(source.read_text())
    proof=tmp_path/'target-review';proof.write_text('Pinned target dependency adapter review')
    spec['targetApiBindings']=dict(fields=[dict(metadataFieldIndex=0,declaringTypeIndex=0,name='backing',type='object',targetMember='TargetField',evidence=[dict(path='target-review',sha256=hashlib.sha256(proof.read_bytes()).hexdigest())])])
    source.write_text(json.dumps(spec));request=Path(args.manifest);request_spec=json.loads(request.read_text())
    request_spec['sourceRequest']['sha256']=hashlib.sha256(source.read_bytes()).hexdigest();request.write_text(json.dumps(request_spec));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    result=export(args)
    assert result['blockedBatches']==0 and result['statuses']=={'matched_nonempty':2,'matched_original_noop':1}
    batch=json.loads((Path(args.output)/'batches/0001/request.json').read_text())
    assert batch['targetApiBindings']['fields'][0]['evidence'][0]['path']==str(proof)


@pytest.mark.parametrize('disposition,category',[('archive-only','archive-only'),('standard-provider','third-party-provider')])
def test_excluded_and_standard_owners_are_indexed_without_code(tmp_path,disposition,category):
    args=corpus_request(tmp_path,disposition);result=export(args);out=Path(args.output)
    assert result['selectedTypes']==0 and result['selectedMethods']==0 and result['candidateFiles']==0
    assert result['statuses']=={category:3}
    assert not list((out/'OriginalDeclarations').iterdir())
    assert not(out/'Candidates').exists()
    owners=[json.loads(line)for line in(out/'owners.jsonl').read_text().splitlines()]
    assert owners[0]['category']==category and owners[0]['target']is None


def test_stale_provider_identity_cannot_silently_exclude_a_game_type(tmp_path):
    args=corpus_request(tmp_path,'standard-provider');p=tmp_path/'providers.json'
    data=json.loads(p.read_text());data['types'][0]['type']='Example.NotNode';p.write_text(json.dumps(data))
    request=Path(args.manifest);spec=json.loads(request.read_text())
    spec['scope']['standardProviders']['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
    request.write_text(json.dumps(spec));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='provider type identity differs'):export(args)
    assert not Path(args.output).exists()


def test_explicit_owner_subset_preserves_unselected_source_identity(tmp_path):
    args=corpus_request(tmp_path);request=Path(args.manifest);spec=json.loads(request.read_text())
    spec['scope']['assemblies']=['Game','mscorlib'];spec['scope']['typeIndices']=[0]
    request.write_text(json.dumps(spec));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    result=export(args);out=Path(args.output)
    assert result['selectedTypes']==1 and result['selectedMethods']==3
    owners=[json.loads(line)for line in(out/'owners.jsonl').read_text().splitlines()]
    assert owners[1]['category']=='outside-selection'and owners[1]['target']is None
    assert not(out/'OriginalDeclarations/1.txt').exists()


@pytest.mark.parametrize('selection',[[],[True],[0,0],[99],[1]])
def test_invalid_or_outside_scope_owner_subset_is_rejected_before_export(tmp_path,selection):
    args=corpus_request(tmp_path);request=Path(args.manifest);spec=json.loads(request.read_text())
    spec['scope']['typeIndices']=selection
    request.write_text(json.dumps(spec));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    with pytest.raises(ValueError):export(args)
    assert not Path(args.output).exists()


def test_parallel_batches_match_serial_export(tmp_path,monkeypatch):
    import grea.recovery.code.wasm.candidate_corpus as corpus
    monkeypatch.setattr(corpus,'partition_families',lambda types,selected,**_:([[i]for i in sorted(selected)],[]))
    def run(name,jobs):
        (tmp_path/name).mkdir(exist_ok=True);args=corpus_request(tmp_path/name);request=Path(args.manifest);spec=json.loads(request.read_text())
        spec['scope']['assemblies']=['Game','mscorlib'];request.write_text(json.dumps(spec))
        args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest();args.jobs=jobs
        result=export(args);out=Path(args.output)
        rows=[json.loads(line)for line in(out/'methods.jsonl').read_text().splitlines()]
        return result,[(r['metadataMethodIndex'],r['status'],r['target'],r['sourceBody'],r['failure'])for r in rows]
    serial,serial_rows=run('serial',1);parallel,parallel_rows=run('parallel',2)
    assert len(serial['batches'])==2 and serial['blockedBatches']==0
    assert parallel_rows==serial_rows and parallel['statuses']==serial['statuses']
    assert [b['status']for b in parallel['batches']]==[b['status']for b in serial['batches']]
    with pytest.raises(ValueError,match='jobs'):run('bad',33)
