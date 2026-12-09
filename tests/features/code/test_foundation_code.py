import argparse
import hashlib
import json
from pathlib import Path

import pytest

from grea.recovery.code.wasm.foundation_audit import audit
from grea.recovery.code.wasm.rebase_overlay import prepare
from recovery.test_wasm_code_sources import fixture_metadata, fixture_module, section


def fixture(tmp_path):
    def pin(name,data):
        path=tmp_path/name;path.write_bytes(data)
        return dict(path=str(path),sha256=hashlib.sha256(data).hexdigest())
    wasm,body,_,_=fixture_module();at=wasm.index(section(10,bytes((1,len(body)))+body))
    wasm=wasm[:at]+section(9,bytes.fromhex('010041030b0100'))+wasm[at:]
    metadata=pin('metadata',fixture_metadata())
    dump=pin('dump',b'// Image 0: Game.dll - 0\n// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3 Offset: 0x3\npublic static FP op_Addition(FP x, FP y) { }\n}\n')
    original=b'public class FP {}';replacement=b'public class FP { /* reviewed */ }';source=pin('recovered.cs',replacement)
    project=tmp_path/'Unity';target=project/'Assets/FP.cs';target.parent.mkdir(parents=True);target.write_bytes(original)
    guid='a'*32;Path(str(target)+'.meta').write_text('guid: '+guid+'\n')
    method=dict(signature='public static FP op_Addition(FP x, FP y) { }',slot=3,metadataMethodIndex=0,sha256=hashlib.sha256(body).hexdigest(),token='0x06000001',segmentSha256=hashlib.sha256(wasm).hexdigest(),functionIndex=0)
    row=dict(type='SampleCore.FP',typeIndex=0,asset='Assets/FP.cs',guid=guid,before=hashlib.sha256(original).hexdigest(),after=source['sha256'],methods=[method])
    history=pin('history.json',json.dumps(dict(metadata=metadata,dump=dump,segments=[pin('segment',wasm)],scripts=[row])).encode())
    request=dict(schemaVersion=1,history=[history],mappings=[dict(type=row['type'],typeIndex=0,source=source,targets=[{k:row[k] for k in ('asset','guid','before')}])])
    def args(spec,name='out'):
        p=pin('request.json',json.dumps(spec).encode())
        return argparse.Namespace(manifest=p['path'],expected_manifest=p['sha256'],project=str(project),output=str(tmp_path/name))
    return request,args,target,metadata,dump,pin


def test_rebase_preserves_target_and_metadata_and_revalidates_source(tmp_path):
    spec,args,target,_,_,_=fixture(tmp_path);before=target.read_bytes();meta=Path(str(target)+'.meta').read_bytes()
    result=prepare(args(spec));assert result['uniqueMethods']==1 and result['sourceBodies']=='verified'
    assert target.read_bytes()==before and Path(str(target)+'.meta').read_bytes()==meta
    assert (tmp_path/'out/candidate/Assets/FP.cs.meta').read_bytes()==meta
    assert (tmp_path/'out/before/Assets/FP.cs').read_bytes()==before
    signatures=json.loads((tmp_path/'out/expected-method-signatures.json').read_text())['methods']
    assert len(signatures)==1 and signatures[0]['scriptGuid']=='a'*32
    assert signatures[0]['name']=='op_Addition' and signatures[0]['parameters']==['FP','FP']
    target.write_text('local modification')
    with pytest.raises(ValueError,match='fingerprint'):prepare(args(spec,'stale'))
    assert not (tmp_path/'stale').exists()


def test_rebase_rejects_wrong_source_body_before_output(tmp_path):
    spec,args,target,_,_,pin=fixture(tmp_path)
    doc=json.loads(Path(spec['history'][0]['path']).read_text());doc['scripts'][0]['methods'][0]['sha256']='0'*64
    spec['history']=[pin('bad-history.json',json.dumps(doc).encode())]
    with pytest.raises(ValueError,match='body mismatch'):prepare(args(spec))
    assert not (tmp_path/'out').exists()
    assert target.read_text()=='public class FP {}'


def test_rebase_signatures_cover_each_assembly_carrier_without_double_counting(tmp_path):
    spec,args,target,_,_,_=fixture(tmp_path)
    second=target.parent/'Other/FP.cs';second.parent.mkdir();second.write_bytes(target.read_bytes())
    Path(str(second)+'.meta').write_text('guid: '+'b'*32+'\n')
    spec['mappings'][0]['targets'].append(dict(asset='Assets/Other/FP.cs',guid='b'*32,
                                             before=spec['mappings'][0]['targets'][0]['before']))
    result=prepare(args(spec))
    signatures=json.loads(Path(result['nativeSignatures']).read_text())['methods']
    assert result['scripts']==2 and result['uniqueMethods']==1
    assert {r['scriptGuid']for r in signatures}=={'a'*32,'b'*32}
    assert {r['index']for r in signatures}=={0}


def test_foundation_audit_keeps_history_separate_from_current_adoption(tmp_path):
    spec,args,_,metadata,dump,pin=fixture(tmp_path)
    request=dict(schemaVersion=1,metadata=metadata,dump=dump,history=spec['history'],assemblies=['Game'],gameAssemblies=['Game'],hostSchemas=pin('schemas.json',b'{}'))
    result=audit(args(request));assert result['historicalUniqueMethods']==1 and result['scopeUndelivered']==0
    report=json.loads(Path(result['report']).read_text())
    assert report['historicalScripts'][0]['exactCurrentFiles']==[] and report['native']=='not_run'


def test_foundation_audit_rejects_negative_historical_method_id(tmp_path):
    spec,args,_,metadata,dump,pin=fixture(tmp_path)
    history=json.loads(Path(spec['history'][0]['path']).read_text())
    history['scripts'][0]['methods'][0]['metadataMethodIndex']=-1
    request=dict(schemaVersion=1,metadata=metadata,dump=dump,
                 history=[pin('bad.json',json.dumps(history).encode())],assemblies=['Game'],
                 gameAssemblies=['Game'],hostSchemas=pin('schemas.json',b'{}'))
    with pytest.raises(ValueError,match='Invalid historical'):audit(args(request))
    assert not (tmp_path/'out').exists()


def test_metadata_retains_abstract_external_and_generic_flags():
    import struct
    from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
    raw=bytearray(fixture_metadata())
    offset,_=struct.unpack_from('<II',raw,8+5*8)
    struct.pack_into('<i',raw,offset+16,7)
    struct.pack_into('<HH',raw,offset+24,0x400,0x1000)
    method=_metadata_v29(bytes(raw))['methods'][0]
    assert method['flags']==0x400 and method['implementationFlags']==0x1000
    assert method['genericContainerIndex']==7


def test_runtime_support_is_additive_pinned_and_excluded_from_method_counts(tmp_path):
    from grea.features.code.overlay_apply import apply
    spec,args,target,_,_,pin=fixture(tmp_path)
    support=pin('Support.cs',b'public class Support {}')
    meta=pin('Support.cs.meta',b'guid: '+b'b'*32+b'\n')
    spec['companions']=[dict(source=support,meta=meta,asset='Assets/Runtime/Support.cs',guid='b'*32,role='reviewed-runtime-support')]
    result=prepare(args(spec));overlay=Path(result['overlay'])
    assert result['uniqueMethods']==1 and result['runtimeSupportFiles']==1
    project=target.parents[1];other=project/'Assets/Runtime/Support.cs';other.parent.mkdir();other.write_text('local work')
    with pytest.raises(ValueError,match='occupied'):apply(project,overlay)
    assert target.read_text()=='public class FP {}'
    other.unlink()
    assert apply(project,overlay)==apply(project,overlay)==dict(scripts=1,methods=1,runtimeSupportFiles=1)
    assert other.read_bytes()==Path(support['path']).read_bytes()
    assert Path(str(other)+'.meta').read_bytes()==Path(meta['path']).read_bytes()


def test_runtime_support_rejects_guid_collision_before_emitting_candidate(tmp_path):
    spec,args,_,_,_,pin=fixture(tmp_path)
    spec['companions']=[dict(source=pin('support.cs',b'class Support {}'),meta=pin('support.meta',b'guid: '+b'a'*32+b'\n'),asset='Assets/Support.cs',guid='a'*32,role='reviewed-runtime-support')]
    with pytest.raises(ValueError,match='GUID already'):prepare(args(spec))
    assert not(tmp_path/'out').exists()


def test_provider_api_includes_unaddressed_and_generic_methods():
    from grea.recovery.code.wasm.provider_api import expectations
    metadata=dict(types=[dict(index=0,namespace='UI',name='Host',byvalTypeIndex=0,
                             declaringIl2CppTypeIndex=-1,methodStart=0,methodCount=3)],methods=[
        dict(index=0,declaringType=0,name='Run',token='0x06000001',flags=0x406,genericContainerIndex=-1,parameterCount=1),
        dict(index=1,declaringType=0,name='.ctor',token='0x06000002',flags=6,genericContainerIndex=-1,parameterCount=0),
        dict(index=2,declaringType=0,name='Find',token='0x06000003',flags=0x16,genericContainerIndex=0,parameterCount=0)])
    dump='''// Namespace: UI
public class Host // TypeDefIndex: 0
{
// RVA: -1 Offset: -1
public abstract void Run(ref int value);
// RVA: 0x1 Offset: 0x1
public void .ctor() { }
// RVA: -1 Offset: -1
public static T Find<T>() { }
}
'''
    hosts=[dict(typeIndex=0,source='UI/UI/Host')]
    rows=expectations(metadata,dump,hosts)['methods']
    assert len(rows)==3
    assert rows[0]['parameters']==['ref int'] and rows[0]['preparation']=='ready'
    assert rows[1]['name']=='.ctor' and rows[1]['result']=='void'
    assert rows[2]['preparation']=='ready' and rows[2]['index']==2
    assert rows[2]['name']=='Find' and rows[2]['genericArity']==1
    with pytest.raises(ValueError,match='Incomplete'):expectations(metadata,dump.replace('// RVA: -1 Offset: -1\npublic static T Find<T>() { }',''),hosts)
    with pytest.raises(ValueError,match='disagrees'):expectations(metadata,dump.replace('Run(ref','Wrong(ref'),hosts)


def test_rebase_correction_requires_review_identity_and_keeps_source_evidence(tmp_path):
    spec,args,target,_,_,pin=fixture(tmp_path)
    corrected=pin('corrected.cs',b'public class FP { /* corrected reviewed translation */ }')
    evidence=pin('evidence.txt',b'Pinned static source instructions and reviewed rationale')
    spec['mappings'][0]['correction']=dict(source=corrected,methodIds=[0],reason='Fix reviewed operation order',evidence=[evidence])
    result=prepare(args(spec));assert result['reviewedCorrections']==1 and result['uniqueMethods']==1
    overlay=json.loads(Path(result['overlay']).read_text());assert overlay['scripts'][0]['after']==corrected['sha256']
    assert overlay['reviewedCorrections'][0]['historicalSource']==spec['mappings'][0]['source']
    assert overlay['reviewedCorrections'][0]['evidence']==[evidence]
    assert target.read_text()=='public class FP {}'
    Path(evidence['path']).write_text('changed review evidence')
    from grea.features.code.overlay_apply import apply
    with pytest.raises(ValueError,match='fingerprint'):
        apply(target.parents[1],Path(result['overlay']))
    assert target.read_text()=='public class FP {}'
    with pytest.raises(ValueError,match='fingerprint'):prepare(args(spec,'changed'))
    assert not(tmp_path/'changed').exists()


def test_rebase_correction_cannot_claim_unrelated_source_methods(tmp_path):
    spec,args,_,_,_,pin=fixture(tmp_path)
    spec['mappings'][0]['correction']=dict(source=pin('fix.cs',b'class FP{}'),methodIds=[999],reason='reviewed',evidence=[pin('proof',b'proof')])
    with pytest.raises(ValueError,match='historical method IDs'):prepare(args(spec))
    assert not(tmp_path/'out').exists()


def test_foundation_explicit_archive_scope_preserves_original_denominators(tmp_path):
    spec,args,target,metadata,dump,pin=fixture(tmp_path)
    decision=pin('scope-decision.json',b'{"decision":"archive only"}')
    request=dict(schemaVersion=1,metadata=metadata,dump=dump,history=spec['history'],assemblies=['Game'],gameAssemblies=['Game'],hostSchemas=pin('schemas.json',b'{}'),
                 excludedTypes=[dict(type='SampleCore.FP',typeIndex=0,disposition='archive-only',reason='Explicit user scope decision',evidence=[decision])])
    before=target.read_bytes();result=audit(args(request));report=json.loads(Path(result['report']).read_text())
    assert result['scopeDeclarations']==1 and result['historicalUniqueMethods']==1
    assert result['activeScopeDeclarations']==0 and result['excludedScopeDeclarations']==1
    assert result['activeHistoricalUniqueMethods']==0 and result['excludedHistoricalUniqueMethods']==1
    assert report['excludedHistoricalMethodIds']==[0] and report['excludedMethods'][0]['index']==0
    assert report['declarations'][0]['disposition']=='archive-only'
    assert report['historicalBodyVerification'].startswith('not_run') and target.read_bytes()==before


@pytest.mark.parametrize('kind',['wrong-type','wrong-index','duplicate','no-evidence','changed-evidence','wrong-disposition','empty-reason','not-game'])
def test_foundation_scope_rejects_unbound_or_ambiguous_exclusions(tmp_path,kind):
    spec,args,target,metadata,dump,pin=fixture(tmp_path);decision=pin('scope-decision.json',b'{}')
    row=dict(type='SampleCore.FP',typeIndex=0,disposition='archive-only',reason='User exclusion',evidence=[decision])
    request=dict(schemaVersion=1,metadata=metadata,dump=dump,history=spec['history'],assemblies=['Game'],gameAssemblies=['Game'],hostSchemas=pin('schemas.json',b'{}'),excludedTypes=[row])
    if kind=='wrong-type':row['type']='Other.FP'
    if kind=='wrong-index':row['typeIndex']=-1
    if kind=='duplicate':request['excludedTypes'].append(dict(row))
    if kind=='no-evidence':row['evidence']=[]
    if kind=='changed-evidence':Path(decision['path']).write_text('changed')
    if kind=='wrong-disposition':row['disposition']='restored'
    if kind=='empty-reason':row['reason']=' '
    if kind=='not-game':request['gameAssemblies']=[]
    with pytest.raises(ValueError):audit(args(request))
    assert not(tmp_path/'out').exists()


def test_provider_expectation_uses_declaring_chain_and_pinned_target_assembly():
    from grea.recovery.code.wasm.provider_api import expectations
    metadata=dict(types=[dict(index=0,namespace='UI',name='Outer',byvalTypeIndex=10,declaringIl2CppTypeIndex=-1,methodStart=0,methodCount=0),dict(index=1,namespace='',name='Inner',byvalTypeIndex=11,declaringIl2CppTypeIndex=10,methodStart=0,methodCount=1)],methods=[dict(index=0,declaringType=1,name='Run',token='0x06000001',flags=6,genericContainerIndex=-1,parameterCount=0)])
    dump='// Namespace: \nprivate class Outer.Inner // TypeDefIndex: 1\n{\n// RVA: 0x1 Offset: 0x1\npublic void Run() { }\n}\n'
    r=expectations(metadata,dump,[dict(typeIndex=1,source='Game/UI/Outer.Inner',targetAssembly='Recovered.Game')])['methods'][0]
    assert r['owner']=='UI.Outer+Inner'and r['targetAssembly']=='Recovered.Game'and r['preparation']=='ready'
