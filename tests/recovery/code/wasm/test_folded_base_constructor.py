"""A synthetic source constructor is folded into its direct base function."""
import hashlib,json,struct
from pathlib import Path
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.owner_candidates import prepare
from recovery.test_wasm_code_sources import section, uleb


def fixture(root,*,different_body=False,different_parameter=False,private_base=False,enum_parameter=False):
    strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    ts=[]
    definitions=[('Example','Child',1,0,0,0,1),('Example','Parent',2,0,1,1,1),('System','Object',-1,1,0,2,0)]
    if enum_parameter:definitions += [('Example','Mode',7,1,1,2,0),('System','Enum',2,2,0,2,0)]
    for i,(ns,n,parent,fs,fc,ms,mc)in enumerate(definitions):
        ts.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i if i<3 else i+3,-1,parent,-1,-1,1,fs,ms,0,0,0,-1,0,0,mc,0,fc,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name('.ctor'),i,3,i,-1,0x06000001+i,1 if i==1 and private_base else 6,0,65535,1)for i in range(2))
    params=struct.pack('<IIi',name('value'),0x08000001,6 if enum_parameter else 4)+struct.pack('<IIi',name('input'),0x08000002,5 if different_parameter else 4)
    fields=struct.pack('<IiI',name('stored'),4,0x04000001)
    if enum_parameter:fields+=struct.pack('<IiI',name('value__'),4,0x04000002)
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(10,params),(11,fields),(19,b''.join(ts))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(512)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    kinds=[18,18,28,1,8,9]+([17,18]if enum_parameter else[])
    put(32+24,len(kinds),128);put(32+40,len(ts),192);put(192,0,400,0);put(400,8)
    if enum_parameter:put(204,412,0);put(412,0)
    for i,kind in enumerate(kinds):put(128+i*4,256+i*8);put(256+i*8,i if i<3 else i-3 if i>=6 else 0,kind<<16|4)
    bodies=[bytes.fromhex('00200020013602080b')]
    if different_body:bodies.append(bytes.fromhex('00200041093602080b'))
    wasm=b'\0asm\1\0\0\0'+section(1,bytes.fromhex('0160037f7f7f00'))+section(3,uleb(len(bodies))+b'\0'*len(bodies))+section(4,b'\1\x70\0\2')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b0200')+bytes([int(different_body)]))+section(10,uleb(len(bodies))+b''.join(uleb(len(b))+b for b in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Child : Parent // TypeDefIndex: 0
{
// RVA: 0x0
public void .ctor(int value) { }
}
// Namespace: Example
public class Parent // TypeDefIndex: 1
{
protected int stored; // 0x8
// RVA: 0x1
VIS void .ctor(TYPE input) { }
}
// Namespace: System
public class Object // TypeDefIndex: 2
{
}
'''.replace('VIS','private'if private_base else'public').replace('TYPE','uint'if different_parameter else'int')
    if enum_parameter:dump=dump.replace('.ctor(int value)','.ctor(Mode value)')+'''// Namespace: Example
public enum Mode // TypeDefIndex: 3
{
public int value__; // 0x0
}
// Namespace: System
public class Enum // TypeDefIndex: 4
{
}
'''
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    spec=dict(schemaVersion=1,metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,typeIndices=[0,1])
    p=pin('request.json',json.dumps(spec).encode())
    return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def test_identical_base_function_retains_original_arguments_and_no_duplicate_field_writes(tmp_path):
    result=prepare(fixture(tmp_path));r=json.loads(Path(result['report']).read_text())
    child=r['owners'][0];method=next(m for m in r['matchedMethods']if m['metadataMethodIndex']==0)
    assert method['source']=='this.@stored = @value;'
    assert method['baseConstructor']['metadataMethodIndex']==1
    assert method['dependenciesNotClaimedRestored']==[1]
    code=(Path(result['report']).parent/child['candidate']).read_text()
    assert 'public Child(int value) : base(@value) {  }'in code
    assert 'stored ='not in code


@pytest.mark.parametrize('option',['different_body','different_parameter','private_base'])
def test_same_abi_alone_cannot_prove_base_constructor(tmp_path,option):
    r=json.loads(Path(prepare(fixture(tmp_path,**{option:True}))['report']).read_text())
    assert 'baseConstructor'not in next(m for m in r['matchedMethods']if m['metadataMethodIndex']==0)
    if option!='private_base':
        child=r['owners'][0]
        assert child['unloweredConstructors']==[dict(metadataMethodIndex=0,reason='Recognized constructor lacks proven base-call lowering',emitted='throwing-base-initializer')]
        assert 0 in child['missingMethods'] and not child['allBodiesPresent']
        assert 'candidate'in child and 'renderBlocked'not in child


def test_folded_enum_parameter_uses_proven_int32_bits_in_base_initializer(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path,enum_parameter=True))['report']).read_text())
    m=next(m for m in r['matchedMethods']if m['metadataMethodIndex']==0)
    assert m['baseConstructor']['initializer']==' : base(unchecked((int)(@value)))'
    assert m['baseConstructor']['parameterAdaptations']==[dict(parameter=0,sourceType='Example.Mode',baseType='int',conversion='enum-int32-bits')]


def test_native_constructor_values_and_generated_delegate_invocation(tmp_path):
    import subprocess
    from grea.recovery.code.wasm.owner_lowering import bind_method_group
    from grea.recovery.code.wasm.owner_candidates import render_owner
    from recovery.code.wasm.test_owner_lowering import delegate_fixture
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text())
    sources=[tmp_path/'out'/o['candidate']for o in r['owners']]
    md=delegate_fixture();groups=[bind_method_group(md,0,i,lambda t:'Game.GreaSourceType'+str(t),lambda _:None,lambda vis,*_:vis==3)for i in range(2)]
    rows=[dict(metadataMethodIndex=i,signature='internal '+('static 'if i else'')+'int '+m['name']+'(int value) { }')for i,m in enumerate(md['methods'])]
    cache,_=render_owner('internal sealed class GreaSourceType1','Game','',rows,{0:'return value + 3;',1:'return value - 4;'},generated_names={i:(m['name'],groups[i]['name'])for i,m in enumerate(md['methods'])})
    # Owner emission carries unused Unity namespace imports; this fixture has no engine API calls.
    source=cache+'''namespace UnityEngine {} namespace UnityEngine.UI {} namespace UnityEngine.Events {} namespace UnityEngine.EventSystems {}
public class Probe : Example.Child {
  public Probe(int n) : base(n) {} public int Read() { return stored; }
  public static int Main() {
    foreach(int n in new [] { int.MinValue, -9, 0, 12, int.MaxValue }) if(new Probe(n).Read()!=n) return 1;
    var cache=new Game.GreaSourceType1();
    System.Func<int,int> first=cache.'''+groups[0]['name']+''';
    System.Func<int,int> second=Game.GreaSourceType1.'''+groups[1]['name']+''';
    for(int n=-100;n<=100;n++) if(first(n)!=n+3 || second(n)!=n-4) return 2;
    return 0;
  }
}'''
    probe=tmp_path/'Probe.cs';probe.write_text(source);sources.append(probe);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],*[f'"{p}"'for p in sources]]))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
