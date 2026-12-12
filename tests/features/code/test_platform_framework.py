import argparse
import hashlib
import json
import struct
from pathlib import Path

import pytest

from grea.recovery.code.wasm.platform_framework import prepare, explicit_signature
from recovery.code.wasm.test_method_fragments import fixture


def platform_fixture(tmp_path):
    spec,_=fixture(tmp_path)
    raw=bytearray((tmp_path/'metadata').read_bytes());off,_=struct.unpack_from('<II',raw,8+19*8)
    struct.pack_into('<I',raw,off+28,1) # public, nongeneric, fieldless class
    struct.pack_into('<H',raw,off+68,0)
    meth,_=struct.unpack_from('<II',raw,8+5*8);struct.pack_into('<H',raw,meth+24,0x16)
    raw=raw.replace(b'op_Addition',b'PlatformApi');(tmp_path/'metadata').write_bytes(raw)
    (tmp_path/'dump').write_text('// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3 Offset: 0x3\npublic static int PlatformApi() { }\n}\n', newline="\n")
    for key in ('metadata','dump'):spec[key]['sha256']=hashlib.sha256((tmp_path/key).read_bytes()).hexdigest()
    spec.pop('methods');spec.update(scope='interfaces-and-basic-implementation',usingNamespaces=['System'],types=[dict(type='SampleCore.FP',typeIndex=0,asset='Assets/Game/Scripts/Main/SampleCore/FP.cs',guid='a'*32,targetAssembly='Recovered.Main')],unsupportedMethods=[],reviewedMethods=[])
    def args(name='out'):
        f=tmp_path/'request.json';f.write_text(json.dumps(spec));return argparse.Namespace(manifest=str(f),expected_manifest=hashlib.sha256(f.read_bytes()).hexdigest(),output=str(tmp_path/name))
    return spec,args


def test_platform_basic_preparation_preserves_source_identity_and_scoped_counts(tmp_path):
    spec,args=platform_fixture(tmp_path);result=prepare(args());out=tmp_path/'out'
    doc=json.loads((out/'platform-framework.json').read_text());overlay=json.loads((out/'overlay.json').read_text())
    assert result['sourceMethods']==1 and result['unsupportedPlatformMethods']==0
    assert not result['projectChanged'] and doc['native']=='not_run' and doc['platformSDK']=='not_integrated'
    method=doc['methods'][0];assert method['metadataMethodIndex']==0 and method['bodyHex']=='0041010b' and method['source']=='return 1;'
    row=overlay['scripts'][0];assert row['guid']=='a'*32 and row['before']is None and row['create']
    assert '/*wasm:0*/' in (out/row['translation']).read_text()
    assert Path(overlay['metadata']['path']).is_absolute()


def test_platform_unsupported_entry_never_counts_as_restored(tmp_path):
    spec,args=platform_fixture(tmp_path);spec['unsupportedMethods']=[0]
    # A class with only unsupported entries is deliberately not exported as recovery.
    with pytest.raises(ValueError,match='at least one source-bound'):prepare(args())
    assert not(tmp_path/'out').exists()


def test_platform_rejects_incomplete_hierarchy_stale_reviews_and_unused_policy(tmp_path):
    spec,args=platform_fixture(tmp_path)
    spec['reviewedMethods']=[dict(metadataMethodIndex=0,sha256='0'*64)]
    with pytest.raises(ValueError,match='Reviewed method body'):prepare(args())
    spec['reviewedMethods']=[];spec['unsupportedMethods']=[1]
    with pytest.raises(ValueError,match='Unused method policy'):prepare(args())
    spec['unsupportedMethods']=[];p=tmp_path/'dump';p.write_text(p.read_text().replace('class FP //','class FP : MissingApi //'), newline="\n");spec['dump']['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='inheritance disagrees'):prepare(args())
    assert not(tmp_path/'out').exists()


def test_platform_reviewed_code_requires_pinned_evidence_and_is_not_called_automatic(tmp_path):
    spec,args=platform_fixture(tmp_path)
    def pin(name,text):
        f=tmp_path/name;f.write_text(text);return dict(path=name,sha256=hashlib.sha256(f.read_bytes()).hexdigest())
    body=bytes.fromhex('0041010b');spec['reviewedMethods']=[dict(metadataMethodIndex=0,sha256=hashlib.sha256(body).hexdigest(),implementation=pin('impl','return 1;'),evidence=pin('evidence','Reviewed the complete constant body.'))]
    result=prepare(args());doc=json.loads(Path(result['report']).read_text());assert doc['methods'][0]['kind']=='caller-reviewed'
    (tmp_path/'evidence').write_text('changed')
    with pytest.raises(ValueError,match='fingerprint'):prepare(args('out2'))
    assert not(tmp_path/'out2').exists()


def test_platform_signature_retains_defaults_and_rejects_unhandled_properties():
    signature,defaults=explicit_signature('public void Run(bool value = False, string path) { }')
    assert signature=='public void Run(bool value, string path) { }' and defaults==[dict(parameter='value',sourceDefault='False')]
    with pytest.raises(ValueError):explicit_signature('public int get_Value() { }')
    with pytest.raises(ValueError):explicit_signature('public void Run(int x = SomeConstant) { }')


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
def test_complete_interface_is_joined_to_raw_metadata_and_exported(tmp_path,newline):
    spec,args=platform_fixture(tmp_path)
    old=(tmp_path/'metadata').read_bytes();tables=[]
    for i in range(31):
        start,size=struct.unpack_from('<II',old,8+i*8);tables.append(old[start:start+size])
    name_offset=len(tables[2]);tables[2]+=b'IApi\0'
    type0=bytearray(tables[19]);struct.pack_into('<i',type0,52,0);struct.pack_into('<H',type0,76,1)
    type1=bytearray(tables[19]);struct.pack_into('<I',type1,0,name_offset);struct.pack_into('<i',type1,8,2);struct.pack_into('<I',type1,28,0xa1);struct.pack_into('<i',type1,36,1);struct.pack_into('<I',type1,84,0x02000002)
    method0=bytearray(tables[5]);struct.pack_into('<H',method0,24,0x1e6)
    method1=bytearray(method0);struct.pack_into('<i',method1,4,1);struct.pack_into('<I',method1,20,0x06000002);struct.pack_into('<H',method1,24,0x5c6)
    tables[19]=bytes(type0+type1);tables[5]=bytes(method0+method1);tables[16]=struct.pack('<i',2)
    raw=bytearray(old[:256])
    for i,table in enumerate(tables):struct.pack_into('<II',raw,8+i*8,len(raw),len(table));raw+=table
    (tmp_path/'metadata').write_bytes(raw)
    (tmp_path/'dump').write_text('// Namespace: SampleCore\npublic class FP : IApi // TypeDefIndex: 0\n{\n// RVA: 0x3 Offset: 0x3\npublic int PlatformApi() { }\n}\n// Namespace: SampleCore\npublic interface IApi // TypeDefIndex: 1\n{\n// RVA: -1 Offset: -1 Slot: 0\npublic abstract int PlatformApi();\n}\n', newline=newline)
    for key in ('metadata','dump'):spec[key]['sha256']=hashlib.sha256((tmp_path/key).read_bytes()).hexdigest()
    spec['types'].append(dict(type='SampleCore.IApi',typeIndex=1,asset='Assets/Game/Scripts/Main/SampleCore/IApi.cs',guid='b'*32,targetAssembly='Recovered.Main'))
    result=prepare(args());assert result['sourceMethods']==1 and result['abstractDeclarations']==1
    d=json.loads(Path(result['report']).read_text());assert d['interfaces'][0]['metadataMethodIndex']==1
    spec['types'].pop()
    with pytest.raises(ValueError,match='dependency was not selected'):prepare(args('incomplete'))
    assert not(tmp_path/'incomplete').exists()


def generic_fixture():
    raw = bytearray(256)
    struct.pack_into('<II',raw,0,0xFAB11BAF,29)
    for n, data in [(2, b'T\0U\0'), (12, struct.pack('<iIhhHH',0,0,-1,0,0,0)+struct.pack('<iIhhHH',0,2,-1,0,1,0)), (14, struct.pack('<iiii',7,2,1,0))]:
        struct.pack_into('<II',raw,8+n*8,len(raw),len(data));raw+=data
    return raw,dict(index=7,name='Call',genericContainerIndex=0),dict(name='Call<T,U>')


def test_generic_platform_contract_checks_raw_owner_names_and_arity():
    from grea.recovery.code.wasm.platform_framework import generic_contract
    raw,method,shape=generic_fixture()
    assert generic_contract(raw,method,shape)
    assert shape['name']=='Call' and shape['genericArity']==2 and shape['genericConstraintsKnown']
    assert shape['genericParameters']==[dict(name=n,position=i,flags=0,constraints=[])for i,n in enumerate(['T','U'])]
    assert not generic_contract(raw,dict(genericContainerIndex=-1),dict(name='Call'))
    with pytest.raises(ValueError,match='no source container'):
        generic_contract(raw,dict(genericContainerIndex=-1),dict(name='Call<T>'))


@pytest.mark.parametrize('mutation', ['container-owner','container-kind','container-range','parameter-owner','parameter-order','parameter-name','constraint','flags','signature-name','signature-arity'])
def test_generic_platform_contract_rejects_unproved_or_constrained_declarations(mutation):
    from grea.recovery.code.wasm.platform_framework import generic_contract
    raw,method,shape=generic_fixture();co=struct.unpack_from('<I',raw,8+14*8)[0];po=struct.unpack_from('<I',raw,8+12*8)[0]
    if mutation=='container-owner':struct.pack_into('<i',raw,co,8)
    elif mutation=='container-kind':struct.pack_into('<i',raw,co+8,0)
    elif mutation=='container-range':method['genericContainerIndex']=1
    elif mutation=='parameter-owner':struct.pack_into('<i',raw,po,1)
    elif mutation=='parameter-order':struct.pack_into('<H',raw,po+12,1)
    elif mutation=='parameter-name':struct.pack_into('<I',raw,po+4,2)
    elif mutation=='constraint':struct.pack_into('<h',raw,po+10,1)
    elif mutation=='flags':struct.pack_into('<H',raw,po+14,4)
    elif mutation=='signature-name':shape['name']='Other<T,U>'
    elif mutation=='signature-arity':shape['name']='Call<T>'
    with pytest.raises(ValueError):generic_contract(raw,method,shape)


def test_platform_generic_gap_is_emitted_without_invented_body_or_restored_count(tmp_path):
    spec,args=platform_fixture(tmp_path);old=(tmp_path/'metadata').read_bytes();tables=[]
    for i in range(31):
        start,size=struct.unpack_from('<II',old,8+i*8);tables.append(old[start:start+size])
    name=len(tables[2]);tables[2]+=b'Unsupported\0';parameter_name=len(tables[2]);tables[2]+=b'T\0'
    extra=bytearray(tables[5]);struct.pack_into('<I',extra,0,name);struct.pack_into('<i',extra,16,0);struct.pack_into('<I',extra,20,0x06000002)
    tables[5]+=extra;typ=bytearray(tables[19]);struct.pack_into('<H',typ,64,2);tables[19]=typ
    tables[12]=struct.pack('<iIhhHH',0,parameter_name,-1,0,0,0);tables[14]=struct.pack('<iiii',1,1,1,0)
    raw=bytearray(old[:256])
    for i,table in enumerate(tables):struct.pack_into('<II',raw,8+i*8,len(raw),len(table));raw+=table
    (tmp_path/'metadata').write_bytes(raw);d=tmp_path/'dump';d.write_text(d.read_text().replace('\n}\n','\n// RVA: -1 Offset: -1\npublic static T Unsupported<T>() { }\n}\n'), newline="\n")
    for key in ('metadata','dump'):spec[key]['sha256']=hashlib.sha256((tmp_path/key).read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='explicit unsupported policy'):prepare(args('missing-policy'))
    spec['unsupportedMethods']=[1];result=prepare(args());report=json.loads(Path(result['report']).read_text());overlay=json.loads(Path(result['overlay']).read_text());api=json.loads((tmp_path/'out/expected-platform-api.json').read_text())
    assert result['sourceMethods']==1 and result['unsupportedPlatformMethods']==1
    assert report['methods'][1]['genericDeclaration'] and not report['methods'][1]['sourceRestored']
    assert len(overlay['scripts'][0]['methods'])==1
    assert api['methods'][1]['name']=='Unsupported' and api['methods'][1]['genericArity']==1
    emitted=(tmp_path/'out'/overlay['scripts'][0]['translation']).read_text()
    assert 'T Unsupported<T>() { throw new System.NotSupportedException' in emitted


def target_adapter_fixture(tmp_path):
    spec,args=platform_fixture(tmp_path)
    old=(tmp_path/'metadata').read_bytes();tables=[]
    for i in range(31):
        start,size=struct.unpack_from('<II',old,8+i*8);tables.append(old[start:start+size])
    name=len(tables[2]);tables[2]+=b'AdapterApi\0'
    extra=bytearray(tables[5]);struct.pack_into('<I',extra,0,name);struct.pack_into('<I',extra,20,0x06000002)
    tables[5]+=extra;typ=bytearray(tables[19]);struct.pack_into('<H',typ,64,2);tables[19]=typ
    raw=bytearray(old[:256])
    for i,table in enumerate(tables):struct.pack_into('<II',raw,8+i*8,len(raw),len(table));raw+=table
    (tmp_path/'metadata').write_bytes(raw)
    d=tmp_path/'dump';d.write_text(d.read_text().replace('\n}\n','\n// RVA: 0x3 Offset: 0x3\npublic static int AdapterApi() { }\n}\n'), newline="\n")
    for key in ('metadata','dump'):spec[key]['sha256']=hashlib.sha256((tmp_path/key).read_bytes()).hexdigest()
    def pin(name,text):
        path=tmp_path/name;path.write_text(text);return dict(path=name,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    spec['reviewedMethods']=[dict(metadataMethodIndex=1,sha256=hashlib.sha256(bytes.fromhex('0041010b')).hexdigest(),implementationKind='target-basic-adapter',implementation=pin('adapter.cs','return 2;'),evidence=pin('adapter-review.md','Authorized target substitute; differs from original constant one.'))]
    return spec,args


def test_target_basic_adapter_preserves_api_but_never_inflates_recovered_count(tmp_path):
    spec,args=target_adapter_fixture(tmp_path);result=prepare(args())
    report=json.loads(Path(result['report']).read_text());overlay=json.loads(Path(result['overlay']).read_text())
    assert result['sourceMethods']==1 and result['targetBasicMethods']==1
    assert report['methods'][1]['kind']=='target-basic-adapter' and not report['methods'][1]['sourceRestored']
    assert report['methods'][1]['metadataMethodIndex']==1 and report['methods'][1]['sha256']==spec['reviewedMethods'][0]['sha256']
    assert [m['metadataMethodIndex']for m in overlay['scripts'][0]['methods']]==[0]
    api=json.loads((tmp_path/'out/expected-platform-api.json').read_text())
    assert {m['name']for m in api['methods']}=={'PlatformApi','AdapterApi'}
    source=(tmp_path/'out'/overlay['scripts'][0]['translation']).read_text()
    assert 'AdapterApi() { return 2; }'in source and '/*wasm:0*/'in source


@pytest.mark.parametrize('mutation',['kind','body','evidence','implementation','adapter-only'])
def test_target_basic_adapter_still_requires_exact_source_and_review_pins(tmp_path,mutation):
    spec,args=target_adapter_fixture(tmp_path);review=spec['reviewedMethods'][0]
    if mutation=='kind':review['implementationKind']='recovered-target'
    elif mutation=='body':review['sha256']='0'*64
    elif mutation=='evidence':(tmp_path/'adapter-review.md').write_text('changed')
    elif mutation=='implementation':(tmp_path/'adapter.cs').write_text('return 3;')
    else:spec['reviewedMethods'].append(dict(review,metadataMethodIndex=0))
    with pytest.raises(ValueError):prepare(args())
    assert not(tmp_path/'out').exists()


def property_fixture(tmp_path, global_namespace=False):
    spec,args=platform_fixture(tmp_path);old=(tmp_path/'metadata').read_bytes();tables=[]
    for i in range(31):
        at,size=struct.unpack_from('<II',old,8+i*8);tables.append(old[at:at+size])
    getter_name=len(tables[2]);tables[2]+=b'get_Value\0';property_name=len(tables[2]);tables[2]+=b'Value\0';empty_name=len(tables[2]);tables[2]+=b'\0'
    typ=bytearray(tables[19]);struct.pack_into('<I',typ,28,0xa1);struct.pack_into('<i',typ,44,0);struct.pack_into('<H',typ,66,1)
    if global_namespace:struct.pack_into('<I',typ,4,empty_name)
    tables[19]=typ;method=bytearray(tables[5]);struct.pack_into('<I',method,0,getter_name);struct.pack_into('<H',method,24,0xdc6);tables[5]=method;tables[4]=struct.pack('<IiiII',property_name,0,-1,0,0x17000001)
    raw=bytearray(old[:256])
    for i,table in enumerate(tables):struct.pack_into('<II',raw,8+i*8,len(raw),len(table));raw+=table
    (tmp_path/'metadata').write_bytes(raw);ns=''if global_namespace else'SampleCore';full='FP'if global_namespace else'SampleCore.FP';(tmp_path/'dump').write_text('// Namespace: '+ns+'\npublic interface FP // TypeDefIndex: 0\n{\npublic abstract int Value { get; }\n// RVA: -1 Offset: -1 Slot: 0\npublic abstract int get_Value();\n}\n', newline="\n");spec['types'][0]['type']=full
    for key in ('metadata','dump'):spec[key]['sha256']=hashlib.sha256((tmp_path/key).read_bytes()).hexdigest()
    return spec,args


@pytest.mark.parametrize('global_namespace',[False,True])
def test_interface_property_is_bound_to_metadata_and_companion_only_overlay_applies(tmp_path,global_namespace):
    from grea.features.code.overlay_apply import apply
    spec,args=property_fixture(tmp_path,global_namespace);result=prepare(args());report=json.loads(Path(result['report']).read_text());overlay=json.loads(Path(result['overlay']).read_text());assert result['sourceMethods']==0 and result['abstractDeclarations']==1
    row=report['interfaces'][0];assert row['property']['propertyIndex']==0 and row['property']['token']=='0x17000001'
    assert overlay['scripts']==[] and len(overlay['companions'])==1
    code=(tmp_path/'out'/overlay['companions'][0]['translation']).read_text();assert 'int Value { get; }'in code and 'get_Value();'not in code
    assert ('namespace SampleCore'in code)!=global_namespace
    project=tmp_path/'Unity';(project/'Assets').mkdir(parents=True)
    assert apply(project,result['overlay'])==dict(scripts=0,methods=0,runtimeSupportFiles=1)
    assert apply(project,result['overlay'])==dict(scripts=0,methods=0,runtimeSupportFiles=1)
    target=project/overlay['companions'][0]['asset'];assert target.read_text()==code
    target.write_text('user change')
    with pytest.raises(ValueError,match='occupied'):apply(project,result['overlay'])
    assert target.read_text()=='user change'


@pytest.mark.parametrize('mutation',['getter','setter','name','token','special','table','start'])
def test_property_metadata_disagreement_rejects_candidate_without_output(tmp_path,mutation):
    spec,args=property_fixture(tmp_path);raw=bytearray((tmp_path/'metadata').read_bytes());table=struct.unpack_from('<I',raw,8+4*8)[0];typ=struct.unpack_from('<I',raw,8+19*8)[0];meth=struct.unpack_from('<I',raw,8+5*8)[0]
    if mutation=='getter':struct.pack_into('<i',raw,table+4,1)
    elif mutation=='setter':struct.pack_into('<i',raw,table+8,0)
    elif mutation=='name':struct.pack_into('<I',raw,table,0x7fffffff)
    elif mutation=='token':struct.pack_into('<I',raw,table+16,0x06000001)
    elif mutation=='special':struct.pack_into('<H',raw,meth+24,0x5c6)
    elif mutation=='table':struct.pack_into('<I',raw,8+4*8+4,19)
    elif mutation=='start':struct.pack_into('<i',raw,typ+44,-1)
    (tmp_path/'metadata').write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError):prepare(args())
    assert not(tmp_path/'out').exists()


def disposable_fixture(tmp_path):
    spec,args=property_fixture(tmp_path);old=(tmp_path/'metadata').read_bytes();tables=[]
    for i in range(31):
        at,size=struct.unpack_from('<II',old,8+i*8);tables.append(old[at:at+size])
    name=len(tables[2]);tables[2]+=b'IDisposable\0';ns=len(tables[2]);tables[2]+=b'System\0';dispose=len(tables[2]);tables[2]+=b'Dispose\0'
    type0=bytearray(tables[19]);struct.pack_into('<i',type0,52,0);struct.pack_into('<H',type0,76,1)
    type1=bytearray(type0);struct.pack_into('<I',type1,0,name);struct.pack_into('<I',type1,4,ns);struct.pack_into('<i',type1,8,2);struct.pack_into('<i',type1,36,1);struct.pack_into('<H',type1,66,0);struct.pack_into('<H',type1,76,0);struct.pack_into('<I',type1,84,0x02000002)
    tables[19]=bytes(type0+type1);method=bytearray(tables[5]);struct.pack_into('<I',method,0,dispose);struct.pack_into('<i',method,4,1);struct.pack_into('<H',method,24,0x5c6);struct.pack_into('<I',method,20,0x06000002);tables[5]+=method;tables[16]=struct.pack('<i',2)
    raw=bytearray(old[:256])
    for i,table in enumerate(tables):struct.pack_into('<II',raw,8+i*8,len(raw),len(table));raw+=table
    (tmp_path/'metadata').write_bytes(raw);p=tmp_path/'dump';p.write_text(p.read_text().replace('interface FP //','interface FP : IDisposable //')+'\n// Namespace: System\npublic interface IDisposable // TypeDefIndex: 1\n{\n// RVA: -1 Offset: -1 Slot: 0\npublic abstract void Dispose();\n}\n', newline="\n")
    for key in ('metadata','dump'):spec[key]['sha256']=hashlib.sha256((tmp_path/key).read_bytes()).hexdigest()
    spec['frameworkInterfaces']=['System.IDisposable'];return spec,args


def test_framework_disposable_requires_explicit_source_matched_dependency(tmp_path):
    spec,args=disposable_fixture(tmp_path);result=prepare(args());report=json.loads(Path(result['report']).read_text());assert report['abstractDeclarations']==1 and report['types'][0]['sourceParentNames']=='IDisposable'
    assert 'System.IDisposable'not in [r['type']for r in report['types']]
    spec['frameworkInterfaces']=[]
    with pytest.raises(ValueError,match='not selected'):prepare(args('no-policy'))
    spec['frameworkInterfaces']=['System.IComparable']
    with pytest.raises(ValueError,match='Only explicit'):prepare(args('wrong-policy'))


def test_framework_policy_cannot_claim_unused_or_wrong_dispose_contract(tmp_path):
    spec,args=property_fixture(tmp_path);spec['frameworkInterfaces']=['System.IDisposable']
    with pytest.raises(ValueError,match='Unused framework'):prepare(args())
    folder=tmp_path/'different';folder.mkdir();spec,args=disposable_fixture(folder);p=folder/'dump';p.write_text(p.read_text().replace('void Dispose();','int Dispose();'), newline="\n");spec['dump']['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='dump identity'):prepare(args())
