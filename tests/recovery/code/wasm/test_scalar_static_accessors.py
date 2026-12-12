"""Private static reads require an unchanged original accessor, including init order."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.wasm_static_accessors import direct_static_read
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb
from recovery.code.wasm.test_wasm_state_methods import leb


def usage(address):
    if address!=32:raise ValueError('Unknown usage')
    return dict(kind='type-info',type=dict(typeDefinitionIndex=1))

READ=bytes.fromhex('00412028020028025c2802040f0b')
HELPER={('direct',8,0):dict(allowedTypes=[1],sourceHelper=dict(sha256='a'*64))}


def test_exact_static_read_with_metadata_and_owner_initializer():
    guard=bytes.fromhex('41102d000045044041201007411041013a00000b')
    init=bytes.fromhex('41202802001008')
    r=direct_static_read(b'\0'+guard+init+READ[1:],1,(0x28,2),usage,dict(kind='direct',index=7,typeIndex=0),HELPER)
    assert r['offset']==4 and len(r['metadataInitializers'])==1 and r['classInitialization']==[HELPER['direct',8,0]['sourceHelper']]
    assert direct_static_read(READ,1,(0x28,2),usage)['classInitialization']==[]


@pytest.mark.parametrize('body',[
    bytes.fromhex('00200028020028025c2802040b'), # hidden context is not a type token
    READ[:-2]+bytes.fromhex('41016a0b'), # transformed value
    bytes.fromhex('00412028020028025c41013602040b'), # write
    READ[:-2]+bytes.fromhex('412028020010080b'), # init after read changes failure order
    bytes.fromhex('0041202802001009412028020028025c2802040b'), # unrelated call
    bytes.fromhex('00412028020028025c2802041a412028020028025c2802040b'), # extra read
    bytes.fromhex('00412028020028025c2802042802000b'), # follows reference into another field
])
def test_non_accessors_never_authorize_private_read(body):
    with pytest.raises(ValueError):direct_static_read(body,1,(0x28,2),usage,class_initializers=HELPER)


def test_wrong_type_width_initialization_and_local_abi_stay_blocked():
    for options in (dict(type_index=2),dict(load=(0x29,3)),dict(resolve_usage=lambda _:dict(kind='method-definition'))):
        with pytest.raises(ValueError):direct_static_read(READ,**(dict(type_index=1,load=(0x28,2),resolve_usage=usage)|options))
    body=bytes.fromhex('0041202802001008412028020028025c2802040b')
    for helpers in ({},{('direct',8,0):dict(allowedTypes=[2],sourceHelper={})}):
        with pytest.raises(ValueError):direct_static_read(body,1,(0x28,2),usage,class_initializers=helpers)
    aliased=bytes.fromhex('01017f412028020028025c210120012802040b')
    assert direct_static_read(aliased,1,(0x28,2),usage)['offset']==4
    with pytest.raises(ValueError,match='local ABI'):direct_static_read(aliased.replace(b'\1\1\x7f',b'\1\1\x7e',1),1,(0x28,2),usage)


def fixture(root,*,kind='int',property_=False,private=False,ambiguous=False,wrong_offset=False,wrong_type=False,wrong_abi=False,
            base_getter=False, unrelated=False, narrow_result=False, internal=False, different_assembly=False):
    strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    ctype='Host'if kind=='reference'else kind
    ts=[]
    for i,(n,fs,fc,ms,mc,pc)in enumerate([('Host',0,0,0,1,0),('Store',0,1,1,2 if ambiguous else 1,int(property_)),('Object',1,0,3 if ambiguous else 2,0,0)]):
        parent = 1 if i==0 and base_getter and not unrelated else 2 if i<2 else -1
        ts.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name('Example'if i<2 else'System'),i,-1,parent,-1,-1,1,fs,ms,0,0,0,-1,0,0,mc,pc,fc,0,0,0,0,0,0,0x02000001+i))
    methods=[]
    visibility, access = (1,'private') if private else (3,'internal') if internal else (6,'public')
    for i,n in enumerate(['Run','get_Value'if property_ else'Read']+(['Other']if ambiguous else[])):
        ret = 1 if base_getter and (i>0 or not narrow_result) else 5 if i>0 and wrong_type else 3
        methods.append(struct.pack('<IiiiiIHHHH',name(n),0 if i==0 else 1,ret,0,-1,0x06000001+i,0x10|(visibility if i>0 else 6),0,65535,0))
    fields=struct.pack('<IiI',name('hidden'),4,0x04000001)
    props=struct.pack('<IiiII',name('Value'),0,-1,0,0x17000001)if property_ else b''
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(4,props),(5,b''.join(methods)),(11,fields),(19,b''.join(ts))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,p in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*p)
    memory=bytearray(512)
    def put(at,*v):struct.pack_into('<'+'I'*len(v),memory,at,*v)
    put(56,6,128);put(72,3,192);put(192,0,400,0);put(400,4);put(480,0x20000003)
    k={'int':8,'long':10,'double':13,'bool':2,'reference':18}[kind]
    for i,t in enumerate([18,18,28,k,k,9]):
        put(128+i*4,256+i*8);put(256+i*8,i if i<3 else 0,t<<16|(0x11 if i==4 else 6))
    op,align,abi={'int':(0x28,2,0x7f),'long':(0x29,3,0x7e),'double':(0x2b,3,0x7c),'bool':(0x2d,0,0x7f),'reference':(0x28,2,0x7f)}[kind]
    prefix=b'\0\x41'+leb(480)+bytes.fromhex('28020028025c')
    bodies=[prefix+bytes([op,align,4,15,11]),prefix+bytes([op,align,8 if wrong_offset else 4,15,11])]
    if ambiguous:bodies.append(bodies[1])
    count=len(bodies);signatures=bytes([2,0x60,1,0x7f,1,abi,0x60,1,0x7f,1,0x7d if wrong_abi else abi])
    wasm=b'\0asm\1\0\0\0'+section(1,signatures)+section(3,bytes([count,0])+b'\1'*(count-1))+section(4,bytes([1,0x70,0,count]))+section(5,b'\1\0\1')+section(9,b'\1\0\x41\0\x0b'+bytes([count])+bytes(range(count)))+section(10,bytes([count])+b''.join(uleb(len(x))+x for x in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public static TYPE Run() { }
}
// Namespace: Example
public class Store // TypeDefIndex: 1
{
private static TYPE hidden; // 0x4
PROP
// RVA: 0x1
VIS static RET READ() { }
EXTRA
}
// Namespace: System
public class Object // TypeDefIndex: 2
{
}
'''.replace('TYPE',ctype).replace('PROP',access+' static '+ctype+' Value { get; }'if property_ else'').replace('VIS',access).replace('RET','uint'if wrong_type else ctype).replace('READ','get_Value'if property_ else'Read').replace('EXTRA','// RVA: 0x2\npublic static '+ctype+' Other() { }'if ambiguous else'')
    if different_assembly:
        dump = dump.replace('// Image 0: Game.dll - 0\n', '// Image 0: Game.dll - 0\n// Image 1: Other.dll - 1\n')
    if base_getter:
        assert kind=='reference' and property_
        if not unrelated:dump=dump.replace('class Host //','class Host : Store //')
        if not narrow_result:dump=dump.replace('Host Run()', 'Store Run()')
        dump=dump.replace('Host Value {','Store Value {').replace('Host get_Value()', 'Store get_Value()')
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    q=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0,1])
    p=pin('request.json',json.dumps(q).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


@pytest.mark.parametrize('kind,property_',[('int',False),('long',True),('double',False),('reference',True),('bool',False)])
def test_raw_static_accessors_keep_original_type_and_field_identity(tmp_path,kind,property_):
    r=json.loads(Path(prepare(fixture(tmp_path,kind=kind,property_=property_))['report']).read_text());assert not r['blockedMethods'];m=next(m for m in r['methods']if m['metadataMethodIndex']==0)
    assert ('Store.@Value'if property_ else'Store.@Read()')in m['source']and '@hidden'not in m['source']
    proof=next(x for x in m['stateIR']['operations']if x['kind']=='inlined-static-getter')
    assert proof['metadataMethodIndex']==1 and proof['sourceFieldIndex']==0 and proof['readProof']['offset']==4
    assert m['dependenciesNotClaimedRestored']==[1]
    own=next(m for m in r['methods']if m['metadataMethodIndex']==1);assert '@hidden'in own['source']and '@Read()'not in own['source']


@pytest.mark.parametrize('bad',['private','ambiguous','wrong_offset','wrong_type','wrong_abi'])
def test_unproved_original_static_accessor_never_opens_field(tmp_path,bad):
    r=json.loads(Path(prepare(fixture(tmp_path,**{bad:True}))['report']).read_text());assert not any(m['metadataMethodIndex']==0 for m in r['methods'])


@pytest.mark.parametrize('different_assembly', [False, True])
def test_internal_static_getter_requires_a_caller_in_its_source_assembly(tmp_path,different_assembly):
    report = prepare(fixture(tmp_path,property_=True,internal=True,different_assembly=different_assembly))
    methods = json.loads(Path(report['report']).read_text())['methods']
    caller = next((row for row in methods if row['metadataMethodIndex']==0),None)
    if different_assembly:
        assert caller is None
    else:
        assert 'Example.Store.@Value' in caller['source']
        proof, = [op for op in caller['stateIR']['operations'] if op['kind']=='inlined-static-getter']
        assert proof['metadataMethodIndex']==1 and proof['sourceFieldIndex']==0


@pytest.mark.parametrize(('unrelated','narrow'), [(False,False), (True,False), (False,True)])
def test_static_getter_can_expose_its_exact_field_under_a_managed_base_type(tmp_path,unrelated,narrow):
    args = fixture(tmp_path,kind='reference',property_=True,base_getter=True,unrelated=unrelated,narrow_result=narrow)
    rows = json.loads(Path(prepare(args)['report']).read_text())['methods']
    caller = next((r for r in rows if r['metadataMethodIndex']==0),None)
    if unrelated or narrow:
        assert caller is None
    else:
        assert 'Example.Store.@Value' in caller['source']
        proof, = [op for op in caller['stateIR']['operations'] if op['kind']=='inlined-static-getter']
        assert proof['exposedReference']['typeDefinitionIndex']==1 and proof['sourceFieldIndex']==0


def test_native_static_reads_keep_identity_bits_initialization_and_failure(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    declarations=[]
    for kind in ('int','long','double','reference','bool'):
        root=tmp_path/kind;root.mkdir();r=json.loads(Path(prepare(fixture(root,kind=kind))['report']).read_text());bodies={m['metadataMethodIndex']:m['source']for m in r['methods']};ns='N'+kind;ctype='Host'if kind=='reference'else kind
        declarations.append(('namespace NS {public class Host { public static TYPE Run(){CALLER} } public class Store {private static TYPE hidden; public static int Starts; static Store(){Starts++;} public static TYPE Read(){GETTER} public static void Set(TYPE v){hidden=v;} }}').replace('NS',ns).replace('TYPE',ctype).replace('CALLER',bodies[0].replace('Example.',ns+'.')).replace('GETTER',bodies[1].replace('Example.',ns+'.')))
    failing=declarations[0].replace('Nint','Nfail').replace('Starts++;','Starts++; throw new System.InvalidOperationException();')
    source='\n'.join(declarations+[failing])+'''class Probe {static int Main(){
      foreach(int n in new[]{int.MinValue,-1,0,1,int.MaxValue}){Nint.Store.Set(n);if(Nint.Host.Run()!=n)return 1;}
      foreach(long n in new[]{long.MinValue,-1L,0L,1L,long.MaxValue}){Nlong.Store.Set(n);if(Nlong.Host.Run()!=n)return 2;}
      foreach(long bits in new[]{0L,long.MinValue,0x7ff0000000000000L,0x7ff8000000000042L}){Ndouble.Store.Set(System.BitConverter.Int64BitsToDouble(bits));if(System.BitConverter.DoubleToInt64Bits(Ndouble.Host.Run())!=bits)return 3;}
      var item=new Nreference.Host();Nreference.Store.Set(item);if(!object.ReferenceEquals(item,Nreference.Host.Run()))return 4;Nreference.Store.Set(null);if(Nreference.Host.Run()!=null)return 5;
      Nbool.Store.Set(true);if(!Nbool.Host.Run())return 6;Nbool.Store.Set(false);if(Nbool.Host.Run())return 7;
      if(Nint.Store.Starts!=1)return 8;try{Nfail.Host.Run();return 9;}catch(System.TypeInitializationException ex){if(!(ex.InnerException is System.InvalidOperationException))return 10;}return 0;
    }}'''
    cs=tmp_path/'Probe.cs';cs.write_text(source);dll=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp';rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{dll}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{cs}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30);assert ran.returncode==0,ran.stdout+ran.stderr


def test_read_proof_cannot_authorize_store_or_writable_reference():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    desc=dict(identity='int',storage='int',type='int')
    field=dict(desc,target='hidden',sourceFieldVisibility=1,declaringTypeIndex=1,accessViaSourceGetter=dict(metadataMethodIndex=1,property='Read()'))
    opts=dict(object_abi=True,owner_index=0,owner_type='Probe',resolve_usage=usage,static_fields={1:dict(type='Store',fields={4:field})})
    void=dict(identity='void',storage='void',type='void')
    with pytest.raises(ValueError,match='proven original accessor'):
        lower(bytes.fromhex('00412028020028025c41053602040b'),{},[],void,**opts)
    target=dict(metadataMethodIndex=2,name='Change',owner='Store',static=True,parameters=[dict(desc,byRef='ref')],result=void,evidence={})
    with pytest.raises(ValueError,match='proven original accessor'):
        lower(bytes.fromhex('00412028020028025c41046a410010090b'),{},[],void,**opts,calls=lambda _:target)
