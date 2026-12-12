"""Sharing proofs preserve closed source identities, ABI and original bodies."""
import hashlib,json,struct,subprocess
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_generic_sharing import argument_proofs
from recovery.code.wasm.test_source_call_adapters import fixture as wrapper_fixture
from recovery.test_wasm_code_sources import section, uleb


def fixture(root,*,wrong_parent=False,wrong_underlying=False,missing_value=False,byref=False,reference_kind=False,nested=False,typed_parameter=False,underlying_kind=8,**options):
    args=wrapper_fixture(root,**options);p=Path(args.manifest);q=json.loads(p.read_text());raw=bytearray((root/'metadata').read_bytes())
    def table(i):
        at,size=struct.unpack_from('<II',raw,8+i*8);return raw[at:at+size]
    def replace(i,data):
        struct.pack_into('<II',raw,8+i*8,len(raw),len(data));raw.extend(data)
    strings=table(2)
    def name(n):
        at=len(strings);strings.extend(n.encode()+b'\0');return at
    types=table(19)
    for i,n,ns,byval,parent,fs,fc in [(2,'SharedCode','Example',5,8,0,1),(3,'ActualCode','Example',6,1 if wrong_parent else 8,1,1),(4,'Enum','System',8,1,2,0)]:
        types.extend(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),byval,-1,parent,-1,-1,1,fs,3,0,0,0,-1,0,0,0,0,fc,0,0,0,0,0,1 if i<4 else 0,0x02000001+i))
    if nested:
        for i,n,ns,byval,parent,gc in [(5,'Box`1','Example',10,15,2),(6,'ValueType','System',15,1,-1)]:
            types.extend(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),byval,-1,parent,-1,gc,1,2,3,0,0,0,-1,0,0,0,0,0,0,0,0,0,0,int(i==5),0x02000001+i))
        replace(12,table(12)+struct.pack('<iIhhHH',2,name('T'),0,0,0,0));replace(14,table(14)+struct.pack('<iiii',5,1,0,2))
    fields=b''.join(struct.pack('<IiI',name('notValue'if missing_value and i else'value__'),7 if i==0 else 9,0x04000001+i)for i in range(2));replace(2,strings);replace(11,fields);replace(19,types)
    if typed_parameter:
        params=table(10);struct.pack_into('<i',params,8,12 if nested else 6);struct.pack_into('<i',params,20,3);replace(10,params)
    (root/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    wasm=(root/'module').read_bytes();pos=8;out=bytearray(wasm[:8])
    def integer(data,at):
        v=shift=0
        while True:
            x=data[at];at+=1;v|=(x&127)<<shift
            if not x&128:return v,at
            shift+=7
    while pos<len(wasm):
        tag=wasm[pos];size,start=integer(wasm,pos+1);data=wasm[start:start+size];pos=start+size
        if tag==11:
            memory=bytearray(data[-1024:])
            def put(at,*xs):struct.pack_into('<'+'I'*len(xs),memory,at,*[x&0xffffffff for x in xs])
            put(56,10,128);put(72,5,192);put(192,0,0,224,228,0);put(224,8,8)
            for i,at,value,kind in [(5,896,2,17),(6,904,3,18 if reference_kind else 17),(7,912,0,underlying_kind),(8,920,4,18),(9,928,0,underlying_kind ^ 1 if wrong_underlying else underlying_kind)]:
                put(128+i*4,at);put(at,value,kind<<16|6|((1<<29)if byref and i==6 else 0))
            put(40,2,320);put(320,336,348);put(336,1,344);put(344,896);put(348,1,356);put(356,904)
            put(64,3,640);put(640,1,-1,0,2,-1,0,1,-1,1);put(800,0xc0000005)
            if typed_parameter:put(280,0,30<<16|6)
            if nested:
                memory.extend(bytes(1024));put(56,16,128);put(72,7,192);put(212,0,0)
                for i,at,value,kind in [(10,1040,5,17),(11,1056,1100,21),(12,1064,1140,21),(13,1080,0,28),(14,1088,0,14),(15,1096,6,18)]:
                    put(128+i*4,at);put(at,value,kind<<16|6)
                # Avoid overlapping the ValueType descriptor with class data.
                put(128+15*4,1200);put(1200,6,18<<16|6)
                put(1100,1040,1120,0,0);put(1120,1,1128);put(1128,1080)
                put(1140,1040,1160,0,0);put(1160,1,1168);put(1168,1088)
                put(344,1056);put(356,1064)
                data=b'\1\0\x41\0\x0b'+uleb(len(memory))+memory
            else:
                data=data[:-1024]+memory
        out.extend(section(tag,data))
    (root/'module').write_bytes(out);q['segments'][0]['sha256']=hashlib.sha256(out).hexdigest()
    dump=(root/'dump').read_text()+'''\n// Namespace: Example
public enum SharedCode // TypeDefIndex: 2
{
public int value__; // 0x8
}
// Namespace: Example
public enum ActualCode // TypeDefIndex: 3
{
public int value__; // 0x8
}
// Namespace: System
public class Enum // TypeDefIndex: 4
{
}
'''
    if underlying_kind!=8:dump=dump.replace('public int value__','public '+{4:'sbyte',5:'byte',6:'short',7:'ushort',9:'uint',10:'long',11:'ulong'}[underlying_kind]+' value__')
    if nested:dump+='''// Namespace: Example
public struct Box<T> // TypeDefIndex: 5
{
}
// Namespace: System
public class ValueType // TypeDefIndex: 6
{
}
'''
    if typed_parameter:dump=dump.replace('Run(int n)','Run('+('Box<string>'if nested else'ActualCode')+' n)').replace('Echo<T>(int value','Echo<T>(T value')
    (root/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest();p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest();return args


def recovered(root,**options):return json.loads(Path(prepare(fixture(root,**options))['report']).read_text())


@pytest.mark.parametrize('registered_wrapper',[False,True])
def test_original_enum_underlying_type_and_registration_keep_closed_call(tmp_path,registered_wrapper):
    r=recovered(tmp_path,registered_wrapper=registered_wrapper,same_abi=registered_wrapper);assert not r['blockedMethods'];m=r['methods'][0]
    assert '@Echo<Example.ActualCode>'in m['source']and 'SharedCode'not in m['source']
    assert m['dependenciesNotClaimedRestored']==[1]
    proof=next(o['source']['genericSharing']for o in m['stateIR']['operations']if o['kind']=='call')
    assert proof['registeredMethodSpecIndex']==0
    enum=proof['methodArguments'][0];assert enum['kind']=='shared-enum'and enum['implemented']['typeDefinitionIndex']==2 and enum['called']['typeDefinitionIndex']==3


def test_source_registered_nested_value_argument_preserves_closed_reference(tmp_path):
    r=recovered(tmp_path,nested=True);assert not r['blockedMethods'];m=r['methods'][0]
    assert '@Echo<Example.Box<string>>'in m['source']
    proof=next(o['source']['genericSharing']for o in m['stateIR']['operations']if o['kind']=='call')['methodArguments'][0]
    assert proof==dict(kind='shared-instance',definitionIndex=5,arguments=[dict(kind='shared-reference')])


def test_shared_enum_as_actual_generic_parameter_keeps_enum_value_identity(tmp_path):
    r=recovered(tmp_path,typed_parameter=True);assert not r['blockedMethods'];m=r['methods'][0]
    assert '@Echo<Example.ActualCode>(@n,'in m['source']


@pytest.mark.parametrize('kind', [4,5,6,7,9])
def test_sharing_checks_the_signed_backing_even_when_both_arguments_use_i32(tmp_path, kind):
    positive = recovered(tmp_path/'equal', underlying_kind=kind, typed_parameter=True)
    assert not positive['blockedMethods']
    call, = (op for op in positive['methods'][0]['stateIR']['operations'] if op['kind']=='call')
    proof, = call['source']['genericSharing']['methodArguments']
    assert proof['implemented']['underlyingKind'] == proof['called']['underlyingKind'] == kind
    negative = recovered(tmp_path/'different', underlying_kind=kind, typed_parameter=True, wrong_underlying=True)
    assert negative['blockedMethods'] and not negative['methods']


def test_nested_value_generic_parameter_never_becomes_a_reference(tmp_path):
    r=recovered(tmp_path,nested=True,typed_parameter=True)
    assert not r['methods']and r['blockedMethods']


def test_repeated_call_gap_preserves_partial_body_without_claiming_completion(tmp_path):
    from recovery.code.wasm.test_table_function_aliases import fixture as alias_fixture
    from recovery.code.wasm.test_closed_generic_facts import edit_module, save
    args=alias_fixture(tmp_path,different_body=True);q=json.loads(Path(args.manifest).read_text())
    # Four independent calls have the same unbound receiver identity. Each
    # occurrence must retain a throwing gap; the single root cause is bounded.
    edit_module(tmp_path,q,body=b'\0'+bytes.fromhex('20012002410041021101001a')*4+bytes.fromhex('41070b'));save(args,q)
    r=json.loads(Path(prepare(args)['report']).read_text())
    assert not any(m['metadataMethodIndex']==0 for m in r['methods'])
    blocked=next(m for m in r['blockedMethods']if m['metadataMethodIndex']==0)
    attempt=next(a for a in blocked['attempts']if a['pattern']=='typed-object-ir')
    assert len(attempt['blockers'])==1
    partial=attempt['partialBody'];assert sum(g['root']for g in partial['gaps'])==4
    assert 'grea-gap'in partial['requiredRuntimeSupport']and 'GreaGap'in partial['source']


@pytest.mark.parametrize('option',['wrong_parent','wrong_underlying','missing_value','byref','reference_kind','wrong_method','wrong_abi','changed_info'])
def test_unknown_enum_storage_registration_or_abi_is_not_shared(tmp_path,option):
    r=recovered(tmp_path,**{option:True});assert not r['methods']and r['blockedMethods']


def test_nested_closed_instance_keeps_definition_and_each_argument_proof():
    obj=dict(name='object',typeKind=28);s=dict(name='string',typeKind=14)
    integer=dict(name='int',typeKind=8);definition=dict(typeKind=17,typeDefinitionIndex=5)
    box=lambda args:dict(typeKind=21,definition=definition,arguments=args)
    ref=lambda t:t.get('typeKind')in(14,28)
    proof=argument_proofs([box([integer,obj])],[box([integer,s])],ref,lambda _:None)
    assert proof[0]['kind']=='shared-instance'and proof[0]['definitionIndex']==5
    assert proof[0]['arguments']==[dict(kind='exact'),dict(kind='shared-reference')]
    for bad in [box([obj,s]),dict(box([integer,s]),definition=dict(definition,typeDefinitionIndex=6)),dict(box([integer,s]),byRef=True),box([integer,dict(typeKind=19,genericParameterIndex=0)])]:
        assert argument_proofs([box([integer,obj])],[bad],ref,lambda _:None)is None
    # Equal-width primitives are not enum or reference sharing evidence.
    assert argument_proofs([integer],[dict(typeKind=9,name='uint')],ref,lambda _:None)is None


def test_native_closed_enum_call_keeps_type_order_and_exception(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtime=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not compilers or not refs or not runtime:pytest.skip('Installed .NET SDK unavailable')
    m=recovered(tmp_path/'source')['methods'][0];nested=recovered(tmp_path/'nested',nested=True)['methods'][0];typed=recovered(tmp_path/'typed',typed_parameter=True)['methods'][0]
    source='''namespace Example {public enum ActualCode {Zero,One}public struct Box<T>{}public class Host {
    public static int Calls;public static bool Fail;public static System.Type Expected=typeof(ActualCode);
    public static int Echo<T>(int n,bool enabled){Calls++;if(typeof(T)!=Expected)throw new System.Exception("wrong type");if(Fail)throw new System.InvalidOperationException();return unchecked(n+(enabled?1:0));}
    public static int Echo<T>(T n,bool enabled){return Echo<T>(System.Convert.ToInt32(n),enabled);}
    public int Run(int n){BODY}
    public int Nested(int n){NESTED}
    public int Typed(ActualCode n){TYPED}
    public static int Main(){var h=new Host();foreach(int n in new[]{int.MinValue,-1,0,1,int.MaxValue}){Calls=0;if(h.Run(n)!=unchecked(n+1)||Calls!=1)return 1;Calls=0;if(h.Typed((ActualCode)n)!=unchecked(n+1)||Calls!=1)return 5;}Expected=typeof(Box<string>);Calls=0;if(h.Nested(13)!=14||Calls!=1)return 4;Expected=typeof(ActualCode);Fail=true;Calls=0;try{h.Run(7);return 2;}catch(System.InvalidOperationException){}return Calls==1?0:3;}}}'''.replace('BODY',m['source']).replace('NESTED',nested['source']).replace('TYPED',typed['source'])
    p=tmp_path/'Probe.cs';p.write_text(source);dll=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp';rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{dll}"',*[f'-r:"{x}"'for x in sorted(refs[-1].glob('*.dll'))],f'"{p}"']))
    cp=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert cp.returncode==0,cp.stdout+cp.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtime[-1].name)))))
    cp=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30);assert cp.returncode==0,cp.stdout+cp.stderr
