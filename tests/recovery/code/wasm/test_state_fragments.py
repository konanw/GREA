"""Pinned source-to-native member production; synthetic v29 and WASM only."""
import argparse
import hashlib
import json
import struct
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb


def fixture(tmp_path, *, field_offset=8, parameter_type=1, field_kind=18, kind3=8, setter_abi='7f', setter_body='00200020013602080b',
            getter_name='get_Value', getter_body='0020002802080b', final_name='.ctor', final_body='000b'):
    strings=bytearray();names={}
    def name(v):
        if v not in names:names[v]=len(strings);strings.extend(v.encode()+b'\0')
        return names[v]
    types=[]
    for i,(ns,n,fs,fc,ms,mc,parent)in enumerate([('Example','Node',0,1,0,3,1),('System','Object',1,0,3,0,-1)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,1,fs,ms,0,0,0,-1,0,0,mc,0,fc,0,0,0,0,0,0,0x02000001+i))
    methods=[]
    for i,(n,ret,pc)in enumerate([(getter_name,1,0),('set_Value',2,1),(final_name,2,0)]):methods.append(struct.pack('<IiiiiIHHHH',name(n),0,ret,0,-1,0x06000001+i,6,0,65535,pc))
    fields=struct.pack('<IiI',name('backing'),1,0x04000001);parameters=struct.pack('<IIi',name('value'),0x08000001,parameter_type)
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,content in [(2,strings),(5,b''.join(methods)),(10,parameters),(11,fields),(19,b''.join(types))]:pairs[table]=(len(raw),len(content));raw.extend(content)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(512)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    put(32+24,4,128);put(32+40,2,192)
    for i,kind in enumerate([18,28 if field_kind==18 else field_kind,1,kind3]):put(128+i*4,256+i*8);put(256+i*8,i if i<2 else 0,kind<<16|6)
    put(192,400,404);put(400,field_offset)
    bodies=[bytes.fromhex(v)for v in [getter_body,setter_body,final_body]]
    wasm=b'\0asm\1\0\0\0'+section(1,bytes.fromhex('0360027f7f017f60037f'+setter_abi+'7f0060027f7f00'))+section(3,b'\3\0\1\2')+section(4,b'\1\x70\0\3')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b03000102'))+section(10,b'\3'+b''.join(uleb(len(b))+b for b in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Namespace: Example
public class Node // TypeDefIndex: 0
{
private object backing; // 0x8
// RVA: 0x0 Offset: 0x0
public object get_Value() { }
// RVA: 0x1 Offset: 0x1
public void set_Value(object value) { }
// RVA: 0x2 Offset: 0x2
public void .ctor() { }
}
// Namespace: System
public class Object // TypeDefIndex: 1
{
}
'''.replace('get_Value(', getter_name + '(').replace('.ctor(', final_name + '(')
    def pin(n,content):
        (tmp_path/n).write_bytes(content);return dict(path=n,sha256=hashlib.sha256(content).hexdigest())
    spec=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0,1,2])
    def args(spec=spec,output='out'):
        p=tmp_path/'request.json';p.write_text(json.dumps(spec));return argparse.Namespace(manifest=str(p),expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest(),output=str(tmp_path/output))
    return spec,args


def test_source_members_and_independent_validation_plan_are_emitted(tmp_path):
    spec,args=fixture(tmp_path);r=prepare(args());assert r['methods']==3 and r['blockedMethods']==0
    report=json.loads(Path(r['report']).read_text());assert not report['originalTypesEmitted']and not report['projectChanged'];assert report['native']=='not_run'
    methods=report['methods'];assert methods[0]['fieldBindings'][0]['sourceName']=='backing'
    assert methods[1]['source']=='this.@backing = @value;'
    plan=json.loads((tmp_path/'out/state-validation-plan.json').read_text());assert len(plan['accessors'])==2;assert plan['accessors'][0]['field']=='backing'
    assert hashlib.sha256((tmp_path/'out/GreaStateValidation.cs').read_bytes()).hexdigest()==plan['helperSha256']


def test_target_field_adapter_survives_foreign_receiver_layout_without_renaming_own_field(tmp_path):
    spec,args=fixture(tmp_path,setter_body='00200141073602080b')
    raw=bytearray((tmp_path/'metadata').read_bytes())
    strings,size=struct.unpack_from('<II',raw,8+2*8);names=raw[strings:strings+size]+b'flag\0'
    struct.pack_into('<II',raw,8+2*8,len(raw),len(names));raw.extend(names)
    at,size_fields=struct.unpack_from('<II',raw,8+11*8)
    fields=raw[at:at+size_fields]+struct.pack('<IiI',size,3,0x04000002)
    struct.pack_into('<II',raw,8+11*8,len(raw),len(fields));raw.extend(fields)
    types=struct.unpack_from('<I',raw,8+19*8)[0];struct.pack_into('<H',raw,types+88+68,1)
    (tmp_path/'metadata').write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    module=bytearray((tmp_path/'module').read_bytes());memory=len(module)-512
    struct.pack_into('<I',module,memory+268,18<<16|6);struct.pack_into('<I',module,memory+404,8)
    (tmp_path/'module').write_bytes(module);spec['segments'][0]['sha256']=hashlib.sha256(module).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('object','System.Object').replace('public class Object // TypeDefIndex: 1\n{','public class Object // TypeDefIndex: 1\n{\npublic int flag; // 0x8')
    (tmp_path/'dump').write_text(dump, newline="\n");spec['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    proof=tmp_path/'api-review';proof.write_text('Exact target field property adapter')
    evidence=[dict(path=str(proof),sha256=hashlib.sha256(proof.read_bytes()).hexdigest())]
    spec['targetApiBindings']=dict(fields=[dict(metadataFieldIndex=1,declaringTypeIndex=1,name='flag',type='int',targetMember='Flag',evidence=evidence),dict(metadataFieldIndex=0,declaringTypeIndex=0,name='backing',type='System.Object',targetMember='Backing',evidence=evidence)])
    spec['methods']=[0,1]
    report=json.loads(Path(prepare(args())['report']).read_text())
    methods={m['metadataMethodIndex']:m for m in report['methods']}
    assert 'this.@backing'in methods[0]['source']and '@Backing'not in methods[0]['source']
    assert '@value.@Flag ='in methods[1]['source']and 'target-api-field'in str(methods[1])


@pytest.mark.parametrize('options', [{'field_offset':12},{'parameter_type':3},{'field_kind':17}])
def test_incompatible_source_offset_or_type_stays_blocked(tmp_path,options):
    spec,args=fixture(tmp_path,**options);r=prepare(args());assert r['blockedMethods']>=1;assert not r['projectChanged']


@pytest.mark.parametrize('kind,spelling,abi', [(3,'char','7f'),(4,'sbyte','7f'),(10,'long','7e'),(11,'ulong','7e'),(13,'double','7c')])
def test_extended_primitive_parameters_bind_only_with_their_wasm_abi(tmp_path,kind,spelling,abi):
    # A setter that ignores its char/sbyte/long/ulong/double argument is a plain
    # source no-op once the type table knows the primitive and its WASM width.
    def run(wasm_abi,output):
        spec,args=fixture(tmp_path,parameter_type=3,kind3=kind,setter_abi=wasm_abi,setter_body='000b')
        dump=tmp_path/'dump';dump.write_text(dump.read_text().replace('set_Value(object value)','set_Value('+spelling+' value)'), newline="\n")
        spec['dump']['sha256']=hashlib.sha256(dump.read_bytes()).hexdigest()
        r=prepare(args(spec,output));return r,json.loads(Path(r['report']).read_text())
    r,report=run(abi,'out');assert r['blockedMethods']==0
    assert any(m['metadataMethodIndex']==1 for m in report['methods'])
    wrong='7f' if abi!='7f' else '7e'
    r,report=run(wrong,'wrong');assert r['blockedMethods']==1 and not r['projectChanged']


def test_unknown_profile_duplicate_ids_and_pins_are_rejected(tmp_path):
    spec,args=fixture(tmp_path)
    for patch in [dict(profile='guess-state'),dict(methods=[0,0]),dict(methods=[99]),dict(schemaVersion=2),dict(metadata={**spec['metadata'],'sha256':'0'*64}),dict(stateBindings=[dict(metadataMethodIndex=2,virtualMethodIndex=-1)])]:
        with pytest.raises(ValueError):prepare(args(dict(spec,**patch)))
    assert not(tmp_path/'out').exists()


def test_oversized_nested_layout_remains_opaque_without_aborting_other_methods(tmp_path):
    spec,args=fixture(tmp_path)
    p=tmp_path/'metadata';raw=bytearray(p.read_bytes())
    field_at,field_bytes=struct.unpack_from('<II',raw,8+11*8)
    original=raw[field_at:field_at+field_bytes]
    struct.pack_into('<II',raw,8+11*8,len(raw),len(original)*8194)
    raw.extend(original*8194)
    types_at=struct.unpack_from('<I',raw,8+19*8)[0]
    struct.pack_into('<H',raw,types_at+88+68,8193)
    p.write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    module=tmp_path/'module';data=module.read_bytes();before=bytes.fromhex('0100000006001c00')
    assert data.count(before)==1
    data=data.replace(before,bytes.fromhex('0100000006001200'));module.write_bytes(data)
    spec['segments'][0]['sha256']=hashlib.sha256(data).hexdigest()
    dump=tmp_path/'dump';dump.write_text(dump.read_text().replace('object','System.Object'), newline="\n")
    spec['dump']['sha256']=hashlib.sha256(dump.read_bytes()).hexdigest()
    spec['nestedStateTypes']=[1]
    result=prepare(args(spec));report=json.loads(Path(result['report']).read_text())
    assert result['methods']==3 and result['blockedMethods']==0
    assert any(g['typeIndex']==1 and g['field']is None and 'field count exceeds budget'in g['reason']for g in report['fieldGaps'])


def test_direct_call_is_bound_by_raw_method_and_wasm_signature(tmp_path):
    spec,args=fixture(tmp_path)
    metadata=tmp_path/'metadata';data=metadata.read_bytes().replace(b'set_Value\0',b'WriteData\0').replace(b'.ctor\0',b'Reset\0');metadata.write_bytes(data);spec['metadata']['sha256']=hashlib.sha256(data).hexdigest()
    dump=tmp_path/'dump';data=dump.read_bytes().replace(b'set_Value(',b'WriteData(').replace(b'.ctor(',b'Reset(');dump.write_bytes(data);spec['dump']['sha256']=hashlib.sha256(data).hexdigest()
    from grea.recovery.code.wasm.wasm_code_sources import _u32
    module=tmp_path/'module';raw=module.read_bytes();cursor=8;result=bytearray(raw[:8])
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;payload=raw[at:end]
        if kind==10:
            bodies=[bytes.fromhex(v)for v in ['0020002802080b','00200020013602080b','0020004100410010010b']]
            payload=b'\3'+b''.join(uleb(len(b))+b for b in bodies)
        result.extend(section(kind,payload));cursor=end
    module.write_bytes(result);spec['segments'][0]['sha256']=hashlib.sha256(result).hexdigest()
    r=prepare(args());report=json.loads(Path(r['report']).read_text());call=next(x for x in report['methods']if x['metadataMethodIndex']==2)
    assert call['source']=='this.@WriteData(null);'and call['dependenciesNotClaimedRestored']==[1]
    evidence=call['stateIR']['operations'][0]['source'];assert evidence['token']=='0x06000002'and evidence['functionIndex']==1


@pytest.mark.parametrize('failure', [None, 'live-info', 'wrong-name', 'wrong-receiver', 'name-collision'])
def test_direct_instance_local_function_uses_emitted_methoddef_name(tmp_path, failure):
    name = '<Use>g__Read|2_0' if failure != 'wrong-name' else '<Use>g__Read|2'
    receiver = '4100' if failure == 'wrong-receiver' else '2000'
    _, args = fixture(tmp_path, getter_name=name,
                      getter_body='0020011a20002802080b' if failure == 'live-info' else '0020002802080b',
                      final_name='GreaSourceMethod0' if failure == 'name-collision' else 'Use',
                      final_body='00' + receiver + '410010001a0b')
    report = json.loads(Path(prepare(args())['report']).read_text())
    caller = next((m for m in report['methods'] if m['metadataMethodIndex'] == 2), None)
    if failure:
        assert caller is None
    else:
        assert 'this.@GreaSourceMethod0()' in caller['source']
        proof, = [op['source']['sourceLocalFunction'] for op in caller['stateIR']['operations']
                  if op['kind'] == 'call']
        assert proof == dict(sourceName=name, nativeName='GreaSourceMethod0', declaringTypeIndex=0, instance=True)


@pytest.mark.parametrize('display_name', ['<>c__DisplayClass2_0', 'Ordinary'])
def test_single_ordinal_local_function_requires_display_class_typedef(display_name):
    from grea.recovery.code.wasm.state_fragment_calls import CallMethods

    binder = CallMethods()
    method = dict(index=0, name='<Use>g__Read|2', declaringType=1, flags=3)
    declaring = dict(name=display_name, declaringIl2CppTypeIndex=7,
                     methodStart=0, methodCount=1, fieldStart=0, fieldCount=0)
    binder.md = dict(types=[{}, declaring], methods=[method], fields=[])
    binder.receiver_owners = {1}
    binder.within = lambda caller, callee: caller == callee
    binder.value_type_definition = lambda _: False
    assert binder.instance_local_function(1, method) == display_name.startswith('<>')
    assert not binder.instance_local_function(0, method)


def test_body_that_calls_a_member_the_target_source_lacks_stays_blocked(tmp_path,monkeypatch):
    test_direct_call_is_bound_by_raw_method_and_wasm_signature(tmp_path)
    request=tmp_path/'request.json'
    run=lambda output:prepare(argparse.Namespace(manifest=str(request),expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest(),output=str(tmp_path/output)))
    import grea.recovery.code.wasm.target_api as target_api
    monkeypatch.setattr(target_api,'unavailable',lambda spec,base,metadata:lambda index:'Target source for Vendor.Writer does not declare method WriteData'if index==1 else None)
    report=json.loads(Path(run('guarded')['report']).read_text())
    assert sorted(x['metadataMethodIndex']for x in report['methods'])==[0,1]
    gap=next(x for x in report['blockedMethods']if x['metadataMethodIndex']==2)
    assert gap['reason']=='Target source for Vendor.Writer does not declare method WriteData'


def test_generated_body_recognition_is_separate_from_native_registration(tmp_path):
    spec,args=fixture(tmp_path)
    for name,key in [('metadata','metadata'),('dump','dump')]:
        path=tmp_path/name;data=path.read_bytes().replace(b'.ctor',b'<X>g_');path.write_bytes(data);spec[key]['sha256']=hashlib.sha256(data).hexdigest()
    result=prepare(args());report=json.loads(Path(result['report']).read_text());row=next(x for x in report['methods']if x['metadataMethodIndex']==2)
    assert row['kind']=='source-noop' and 'nativeBindingGap'in row and 'native'not in row
