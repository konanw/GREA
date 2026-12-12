import pytest
from grea.recovery.code.wasm.candidate_corpus import archived_nested_declarations, classify, partition_families
import hashlib,json
from pathlib import Path
from types import SimpleNamespace
from grea.recovery.code.wasm.candidate_corpus import export, runtime_support
from recovery.code.wasm.test_owner_candidates import fixture


def test_archived_declaration_keeps_named_nested_family_without_selecting_behaviour():
    types = [dict(byvalTypeIndex=i+10,declaringIl2CppTypeIndex=parent,name=name)
             for i,(name,parent) in enumerate([('Owner',-1),('Entry',10),('Leaf`1',11),('<>c',10),
                                               ('Elsewhere',-1),('Entry',14),('Provided',10)])]
    bodies = {0:{30},2:{40}}
    assert archived_nested_declarations(types,bodies,{0,1,2,3,4,5})=={1}
    assert archived_nested_declarations(types,{0:{30}},{0,1,2,3,4,5})=={1,2}
    assert bodies=={0:{30},2:{40}}


def test_archived_capture_declaration_must_belong_to_the_parent_signature():
    from grea.recovery.code.wasm.candidate_corpus import captured_declaration_types
    from grea.recovery.code.wasm.unity_method_overlay import owner_names

    types = [dict(index=i, byvalTypeIndex=i+10, declaringIl2CppTypeIndex=parent, name=name, namespace=ns)
             for i,(name,parent,ns) in enumerate([
                 ('Outer',-1,'Game'), ('<>c__DisplayClass1_0',10,''), ('<>c',10,''),
                 ('Outer',-1,'Other'), ('<>c__DisplayClass1_0',13,''), ('<Run>d__3',10,'')])]
    names = owner_names(types, range(len(types)))
    declarations = {0:'void M(ref Outer.<>c__DisplayClass1_0 x) {}', 3:'void M(Game.Outer.<>c__DisplayClass1_0 x) {}'}
    eligible = set(range(len(types)))
    captures = captured_declaration_types(types,names,declarations,eligible)
    assert captures == {1}
    assert archived_nested_declarations(types,{0:{10},3:{20}},eligible,captures) == {1}
    assert captured_declaration_types(types,names,declarations,eligible-{1}) == set()
    declarations[3] = 'int Read(Other.Outer.<>c__DisplayClass1_0 x) {}'
    assert captured_declaration_types(types,names,declarations,eligible) == {1,4}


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


def test_runtime_support_includes_bodies_rendered_into_supplemental_owners(tmp_path):
    # A lookup-reader target rendered in its original declaring type is a partial body there; without its gap
    # helper the consuming assembly resolves the helper from unrelated references (CS0433) or not at all.
    rows={0:dict(row=dict(requiredRuntimeSupport=['wasm-float32']))}
    assert {r['builtin'] for r in runtime_support(tmp_path,rows)}=={'wasm-float32'}
    supplemental={7:dict(methods=[3],runtimeSupport=['grea-gap']),8:dict(methods=[4])}
    result=runtime_support(tmp_path,rows,supplemental)
    assert [r['builtin'] for r in result]==['grea-gap','wasm-float32']
    assert (tmp_path/'Candidates/GreaRuntime/GreaGap.cs').is_file()


def test_dependency_batch_support_counts_only_requested_bodies():
    from grea.recovery.code.wasm.wasm_receiver_bodies import requested_runtime_support
    partial=lambda need: dict(attempts=[dict(), dict(partialBody=dict(requiredRuntimeSupport=need))])
    report=dict(matchedMethods=[dict(metadataMethodIndex=1,requiredRuntimeSupport=['wasm-float32']),
                                dict(metadataMethodIndex=2,requiredRuntimeSupport=['unknown-elsewhere'])],
                blockedMethods=[dict(metadataMethodIndex=3,**partial(['grea-gap'])),
                                dict(metadataMethodIndex=4,**partial(['not-requested']))])
    assert requested_runtime_support(report,{1,3})==['grea-gap','wasm-float32']
    assert requested_runtime_support(report,{3})==['grea-gap']
    assert requested_runtime_support(report,set())==[]
    assert requested_runtime_support(dict(),{1})==[]


def test_reviewed_body_keeps_only_original_projections_it_still_references():
    from grea.recovery.code.wasm.wasm_receiver_bodies import collect

    used = dict(typeIndex=2, metadataMethodIndex=10, member='GreaDirectCall10')
    obsolete = dict(typeIndex=2, metadataMethodIndex=11, member='GreaDirectCall11')
    field = dict(typeIndex=2, metadataFieldIndex=12, member='GreaInstanceField12')
    reader = dict(typeIndex=2, metadataMethodIndex=13, member='GreaLookupReader13')
    partial = dict(requiredReceiverBodies=[used, obsolete], requiredFieldAccessors=[field],
                   requiredLookupReaders=[reader])
    row = dict(metadataMethodIndex=3, attempts=[dict(partialBody=partial)])
    body = '''// GreaDirectCall11
    var text = "GreaLookupReader13";
    this.@GreaInstanceField12 = GreaDirectCall10.Invoke();
    '''
    assert collect([row], reviewed={3: body}) == {2: {10: used, ('field', 12): field}}
    assert set(collect([row])[2]) == {10, 11, ('field', 12), ('lookup-reader', 13)}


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


def corpus_request(tmp_path,disposition=None,*,newline='\n',**fixture_options):
    spec,_=fixture(tmp_path,**fixture_options)
    dump=tmp_path/'dump'
    dump.write_text('// Image 0: Game.dll - 0\n// Image 1: mscorlib.dll - 1\n'+dump.read_text(), newline=newline)
    spec['dump']['sha256']=hashlib.sha256(dump.read_bytes()).hexdigest()
    def pin(name,data):
        p=tmp_path/name;p.write_text(json.dumps(data));return dict(path=name,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    excluded=[dict(typeIndex=0,type='Example.Node',disposition='archive-only')]if disposition=='archive-only'else[]
    scope=dict(assemblies=['Game'],exclusions=pin('exclusions.json',dict(excludedTypes=excluded)))
    if disposition=='standard-provider':scope['standardProviders']=pin('providers.json',dict(types=[dict(typeIndex=0,type='Example.Node',provider='standard-sdk')]))
    request=pin('corpus-request.json',dict(schemaVersion=1,sourceRequest=pin('source-request.json',spec),scope=scope))
    return SimpleNamespace(manifest=str(tmp_path/request['path']),expected_manifest=request['sha256'],output=str(tmp_path/'corpus'),resume=False)


def with_method_reviews(args, implementations):
    request_path = Path(args.manifest)
    request = json.loads(request_path.read_bytes())
    source_path = request_path.parent / request['sourceRequest']['path']
    source = json.loads(source_path.read_bytes())
    evidence_path = source_path.with_name('method-review.txt')
    evidence = b'Synthetic review evidence.'
    evidence_path.write_bytes(evidence)
    reviews = []
    for index, wasm_body, reviewed_body in implementations:
        body_path = source_path.with_name(f'{index}.cs.txt')
        body_path.write_bytes(reviewed_body)
        reviews.append(dict(
            metadataMethodIndex=index,
            moduleSha256=source['segments'][0]['sha256'],
            bodySha256=hashlib.sha256(bytes.fromhex(wasm_body)).hexdigest(),
            body=dict(path=body_path.name, sha256=hashlib.sha256(reviewed_body).hexdigest()),
            evidence=[dict(path=evidence_path.name, sha256=hashlib.sha256(evidence).hexdigest())],
        ))
    source['reviewedMethods'] = reviews
    source_path.write_text(json.dumps(source))
    request['sourceRequest']['sha256'] = hashlib.sha256(source_path.read_bytes()).hexdigest()
    request_path.write_text(json.dumps(request))
    args.expected_manifest = hashlib.sha256(request_path.read_bytes()).hexdigest()


@pytest.mark.parametrize('disposition,expected',[(None,{0}),('archive-only',set()),('standard-provider',set())])
def test_raw_dependency_proofs_share_the_export_policy(tmp_path,disposition,expected,monkeypatch):
    from grea.recovery.code.wasm.candidate_corpus import source_scope_policy
    from grea.recovery.code.wasm.runtime_selection import source_initializers
    from grea.recovery.code.wasm import state_fragments
    args=corpus_request(tmp_path,disposition)
    recipe=json.loads(Path(args.manifest).read_bytes())
    src=tmp_path/recipe['sourceRequest']['path']
    source=json.loads(src.read_bytes())
    permitted=source_scope_policy(tmp_path,recipe['scope'],tmp_path,source).receiver_owners
    assert permitted==expected
    original=state_fragments.prepare
    def checked(args,spec,*,receiver_owners):
        assert receiver_owners==permitted
        return original(args,spec,receiver_owners=receiver_owners)
    monkeypatch.setattr(state_fragments,'prepare',checked)
    assert 0 in source_initializers(src,source,[0],receiver_owners=permitted)


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
def test_full_corpus_accounts_source_and_resumes_only_unchanged_artifacts(tmp_path,newline):
    args=corpus_request(tmp_path,newline=newline);result=export(args);out=Path(args.output)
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


def test_scoped_export_emits_an_archived_parent_constructor_from_its_own_body(tmp_path):
    from recovery.code.wasm.test_folded_base_constructor import fixture as constructor_fixture
    original=constructor_fixture(tmp_path)
    def pin(path):
        return dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    excluded=tmp_path/'exclusions.json'
    excluded.write_text(json.dumps(dict(excludedTypes=[dict(typeIndex=1,type='Example.Parent',disposition='archive-only')])))
    scope=dict(assemblies=['Game'],typeIndices=[0],exclusions=pin(excluded),archivedInitializerMethods=[1])
    req=tmp_path/'export.json'
    req.write_text(json.dumps(dict(schemaVersion=1,sourceRequest=pin(Path(original.manifest)),scope=scope)))
    args=SimpleNamespace(manifest=str(req),expected_manifest=pin(req)['sha256'],output=str(tmp_path/'corpus'),resume=False)
    result=export(args)
    rows=[json.loads(line) for line in (Path(args.output)/'methods.jsonl').read_text().splitlines()]
    assert result['selectedMethods']==2 and result['archivedInitializerMethods']==[1]
    assert (rows[1]['category'],rows[1]['status'])==('runtime-initializer','matched_nonempty')
    assert 'this.@stored = @input;' in (Path(args.output)/rows[1]['target']['path']).read_text()
    scope['archivedInitializerMethods']=[0]
    req.write_text(json.dumps(dict(schemaVersion=1,sourceRequest=pin(Path(original.manifest)),scope=scope)))
    args.expected_manifest=pin(req)['sha256']
    with pytest.raises(ValueError,match='not an archived source initializer'):
        export(args)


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


def test_method_reviews_freeze_all_evidence_and_require_a_selected_method(tmp_path):
    from grea.recovery.code.wasm.candidate_corpus import source_inputs
    args = corpus_request(tmp_path)
    source_path = tmp_path/'source-request.json'
    source = json.loads(source_path.read_bytes())
    def pin(name, data):
        p = tmp_path/name
        p.write_bytes(data)
        return dict(path=name,sha256=hashlib.sha256(data).hexdigest())
    body = pin('body.cs.txt', b'return;')
    proof = pin('review.json', b'{"matchedImport":true}')
    source['reviewedMethods']=[dict(metadataMethodIndex=100,body=body,evidence=[proof],
                                    bodySha256='0'*64,moduleSha256='1'*64)]
    frozen=source_inputs(source,tmp_path,lambda p:dict(p,path='Inputs/'+p['sha256']))
    review=frozen['reviewedMethods'][0]
    assert review['body']['path']=='Inputs/'+body['sha256'] and review['evidence'][0]['path']=='Inputs/'+proof['sha256']
    req=json.loads(Path(args.manifest).read_bytes())
    req['sourceRequest']=pin(source_path.name,json.dumps(source).encode())
    args.expected_manifest=pin(Path(args.manifest).name,json.dumps(req).encode())['sha256']
    with pytest.raises(ValueError,match='outside the selected corpus'):
        export(args)


def test_corpus_supersedes_complete_body_and_uses_review_for_partial_body(tmp_path):
    # The setter's first store is known. Reading offset 12 remains a gap.
    setter_body = '0020002001360208200028020c1a0b'
    args = corpus_request(tmp_path, setter_body=setter_body)
    with_method_reviews(args, [
        (0, '0020002802080b', b'return null;\n'),
        (1, setter_body, b'this.backing = value;'),
    ])
    result = export(args)
    out = Path(args.output)
    assert result['blockedBatches'] == 0 and result['supersededReviewedMethods'] == 1
    batch, = result['batches']
    assert batch['supersededReviewedMethods'] == 1
    receipt = json.loads((out / batch['receipt']).read_bytes())
    assert receipt['reviewedMethods'] == 1
    report = json.loads(Path(receipt['report']).read_bytes())
    expected = dict(metadataMethodIndex=0,
                    reviewedBodySha256=hashlib.sha256(b'return null;\n').hexdigest(),
                    generatedBodySha256=hashlib.sha256(b'return this.@backing;').hexdigest())
    assert report['supersededReviews'] == receipt['supersededReviews'] == [expected]
    assert report['reviewedMethodIds'] == [1]
    blocked, = report['blockedMethods']
    assert blocked['metadataMethodIndex'] == 1
    assert any('partialBody' in attempt for attempt in blocked['attempts'])

    rows = {r['metadataMethodIndex']: r for r in map(json.loads, (out / 'methods.jsonl').read_text().splitlines())}
    assert rows[0]['status'] == 'matched_nonempty' and rows[0]['fragmentSha256'] == expected['generatedBodySha256']
    assert rows[1]['status'] == 'reviewed_body'
    candidate = (out / rows[0]['target']['path']).read_text()
    assert 'get { return this.@backing; }' in candidate
    assert 'set { this.backing = value; }' in candidate
    assert 'return null;' not in candidate and 'GreaGap.Unrecovered' not in candidate


def with_target_source(tmp_path,args):
    """Name a C# source that defines Example.Node as what the target has for that type."""
    stand_in=tmp_path/'Node.cs';stand_in.write_text('namespace Example { public class Node { public void Keep() { } } }')
    source=tmp_path/'source-request.json';spec=json.loads(source.read_text())
    spec['targetApiBindings']=dict(sources=[dict(path='Node.cs',sha256=hashlib.sha256(stand_in.read_bytes()).hexdigest())])
    source.write_text(json.dumps(spec));request=Path(args.manifest);request_spec=json.loads(request.read_text())
    request_spec['sourceRequest']['sha256']=hashlib.sha256(source.read_bytes()).hexdigest();request.write_text(json.dumps(request_spec))
    args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    return stand_in


def test_target_source_stands_in_for_a_provider_type_only(tmp_path):
    provider=tmp_path/'provider';provider.mkdir();args=corpus_request(provider,'standard-provider');with_target_source(provider,args)
    assert export(args)['statuses']=={'third-party-provider':3}
    emitted=tmp_path/'emitted';emitted.mkdir();args=corpus_request(emitted);with_target_source(emitted,args)
    with pytest.raises(ValueError,match='dependency type, not an emitted source type'):export(args)
    assert not Path(args.output).exists()


def test_provider_surface_checks_only_binary_reference_assemblies(tmp_path):
    """A third-party type compiled from a source assembly is declared by the closure, not a pinned DLL."""
    from grea.recovery.code.wasm.candidate_corpus import source_scope_policy
    args=corpus_request(tmp_path)
    recipe=json.loads(Path(args.manifest).read_bytes())
    source=json.loads((tmp_path/recipe['sourceRequest']['path']).read_bytes())
    plain=source_scope_policy(tmp_path,recipe['scope'],tmp_path,source)
    assert plain.provider_owners=={1:('mscorlib',True)}
    scope=dict(recipe['scope'],moduleRules=[dict(assembly='Game',category='third-party-provider',module='vendor')])
    vendored=source_scope_policy(tmp_path,scope,tmp_path,source)
    assert vendored.provider_owners=={1:('mscorlib',True)}
