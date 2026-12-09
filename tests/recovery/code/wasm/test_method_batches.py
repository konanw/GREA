import pytest
from grea.recovery.code.wasm.method_batches import partition


def test_thousand_scale_complete_disjoint_balanced_and_shared_owner_visible():
    methods=[dict(metadataMethodIndex=i,typeIndex=i//271,status='needs-review',sha256='same-body')for i in range(3252)]
    batches=partition(methods,3,1000,[4]);assert [b['targetMethods']for b in batches]==[1084]*3
    ids=[m['metadataMethodIndex']for b in batches for m in b['methods']];assert len(ids)==len(set(ids))==3252 and set(ids)==set(range(3252));assert batches[0]['methods'][0]['typeIndex']==4
    assert all(b['sourceBodies']==1084 for b in batches)
    # Deliberately split a host: generation must retain the whole declaration.
    batches=partition(methods[:3001],3,1000);assert any(b['sharedOwners']for b in batches)


@pytest.mark.parametrize('batches,minimum',[(0,1),(65,1),(3,1001),(True,1),(1,False)])
def test_impossible_minimum_or_unbounded_plan_is_refused(batches,minimum):
    with pytest.raises(ValueError):partition([dict(metadataMethodIndex=i,typeIndex=0)for i in range(3000)],batches,minimum)


def test_duplicate_ids_and_unselected_priority_are_refused():
    m=[dict(metadataMethodIndex=1,typeIndex=1)]
    with pytest.raises(ValueError):partition(m+m,1,1)
    with pytest.raises(ValueError):partition(m,1,1,[2])


def test_small_success_and_duplicate_receipts_cannot_pass_thousand_method_gate():
    from grea.recovery.code.wasm.method_batches import coverage
    batch=dict(methods=[dict(metadataMethodIndex=i)for i in range(1084)])
    r=coverage(batch,range(278),range(58),list(range(58))*20)
    assert r['adoptedMethods']==58 and not r['passed'] and len(r['pendingGeneration'])==806
    assert coverage(batch,range(1084),range(1084),range(1084))['passed']
    with pytest.raises(ValueError):coverage(batch,range(1084),range(1084),[5000])
    with pytest.raises(ValueError):coverage(batch,range(10),range(20),range(10))


def test_pinned_batch_command_checks_raw_method_identity_and_never_changes_inventory(tmp_path):
    import json,hashlib,argparse
    from recovery.code.wasm.test_state_fragments import fixture
    from grea.recovery.code.wasm.method_batches import prepare
    spec,_=fixture(tmp_path);inv=tmp_path/'inventory.json';inv.write_text(json.dumps(dict(methods=[dict(metadataMethodIndex=i,typeIndex=0,token='0x0600000'+str(i+1),name=n)for i,n in enumerate(['get_Value','set_Value','.ctor'])])))
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();request=dict(schemaVersion=1,metadata=spec['metadata'],inventory=dict(path='inventory.json',sha256=sha(inv)),batchCount=3,minimumMethods=1,priorityTypeIndices=[]);p=tmp_path/'batch-request.json';p.write_text(json.dumps(request));r=prepare(argparse.Namespace(manifest=str(p),expected_manifest=sha(p),output=str(tmp_path/'batches')));assert r['batchSizes']==[1,1,1]and r['adoptedMethods']==0 and sha(inv)==request['inventory']['sha256']
    d=json.loads(inv.read_text());d['methods'][0]['token']='0x06000099';inv.write_text(json.dumps(d));request['inventory']['sha256']=sha(inv);p.write_text(json.dumps(request))
    with pytest.raises(ValueError,match='differs'):prepare(argparse.Namespace(manifest=str(p),expected_manifest=sha(p),output=str(tmp_path/'bad')))
    assert not(tmp_path/'bad').exists()


def audit_fixture():
    batch=dict(methods=[dict(metadataMethodIndex=i,typeIndex=i//2,type='Host'+str(i//2),token=str(i),sha256=str(i))for i in range(6)])
    generation=dict(matchedMethods=[dict(batch['methods'][i],kind='source-noop'if i==0 else'typed-object-ir',dependenciesNotClaimedRestored=[5,10]if i==1 else[])for i in range(3)],blockedMethods=[dict(metadataMethodIndex=3,sourceBody=dict(sha256='3'),reason='missing callee')],owners=[dict(typeIndex=ti,declaredMethods=[dict(metadataMethodIndex=i,signature='void Run() {}')for i in range(ti*2,ti*2+2)])for ti in range(3)])
    native=[dict(index=i,status='declared_signature_match'if i<4 else'missing_type')for i in range(6)]
    return batch,generation,native


def test_full_batch_audit_covers_missing_hosts_and_never_counts_signatures_as_behavior():
    from grea.recovery.code.wasm.method_batches import audit_coverage
    batch,generation,native=audit_fixture();r=audit_coverage(batch,generation,native,[0],[0])
    assert r['allSelectedMethodsAudited']and r['auditedMethods']==6 and r['sourceOwners']==3
    assert r['coverage']['generatedMethods']==3 and r['coverage']['adoptedMethods']==1 and not r['coverage']['passed']
    assert r['nativeStatuses']==dict(declared_signature_match=4,missing_type=2)
    assert r['generationStatuses']==dict(matched=3,blocked=1,no_body_candidate=2)
    assert r['methods'][1]['dependencies']==[dict(metadataMethodIndex=5,generated=False,selected=True,adopted=False),dict(metadataMethodIndex=10,generated=False,selected=False,adopted=False)]
    assert sum(m['behaviorVerified']for m in r['methods'])==1


@pytest.mark.parametrize('case',['missing_native','extra_native','duplicate_native','missing_owner','wrong_body','wrong_blocked_body','overlap','unproven_adoption'])
def test_full_batch_audit_rejects_incomplete_or_conflicting_evidence(case):
    from grea.recovery.code.wasm.method_batches import audit_coverage
    batch,generation,native=audit_fixture();adopted=[0]
    if case=='missing_native':native.pop()
    elif case=='extra_native':native.append(dict(index=999,status='declared_signature_match'))
    elif case=='duplicate_native':native.append(native[0])
    elif case=='missing_owner':generation['owners'].pop()
    elif case=='wrong_body':generation['matchedMethods'][0]['sha256']='wrong'
    elif case=='wrong_blocked_body':generation['blockedMethods'][0]['sourceBody']['sha256']='wrong'
    elif case=='overlap':generation['blockedMethods'].append(dict(metadataMethodIndex=0))
    else:adopted=[1]
    with pytest.raises(ValueError):audit_coverage(batch,generation,native,[0],adopted)


def test_behavior_evidence_requires_current_target_signature_and_accepts_iterators():
    from grea.recovery.code.wasm.method_batches import audit_coverage
    batch,generation,native=audit_fixture()
    assert audit_coverage(batch,generation,native,iter([0]),iter([0]))['methods'][0]['behaviorVerified']
    native[0]['status']='missing_type'
    with pytest.raises(ValueError,match='current target'):audit_coverage(batch,generation,native,[0],[0])
