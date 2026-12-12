"""Original closed parent declarations, method specs and bytes prove inherited reads."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_metadata import Resolver
from recovery.test_wasm_code_sources import section, uleb


def fixture(root,*,shared=True,wrong_argument=False,wrong_offset=False,wrong_abi=False,virtual=False,ambiguous=False,missing_spec=False,exact_conflict=False,cycle=False,setter=False):
    strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    # Registered parent types 8/9 close Leaf -> Mid<Host> -> Base<T>.
    for i,(n,parent,gc,fs,fc,ms,mc,ps,pc)in enumerate([
        ('Host',4,-1,0,0,0,1,0,0),('Leaf',8,-1,0,0,1,0,0,0),
        ('Mid`1',8 if cycle else 9,0,0,0,1,0,0,0),('Base`1',4,1,0,1,1,2 if ambiguous else 1,0,2 if ambiguous else 1),('Object',-1,-1,1,0,3 if ambiguous else 2,0,0,0)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name('Example'if i<4 else'System'),i,-1,parent,-1,gc,1,fs,ms,0,ps,0,-1,0,0,mc,pc,fc,0,0,0,0,0,0,0x02000001+i))
    methods=[struct.pack('<IiiiiIHHHH',name('Run'),0,5 if setter else 0,0,-1,0x06000001,6,0,65535,1)]
    for i,n in enumerate(['get_Value','get_Other']if ambiguous else['get_Value']):
        flags=6|(0x40 if virtual else 0)|(0x800 if setter else 0)
        methods.append(struct.pack('<IiiiiIHHHH',name(n.replace('get_', 'set_') if setter else n),3,5 if setter else 7,1,-1,0x06000002+i,flags,0,65535,int(setter)))
    props=b''.join(struct.pack('<IiiII',name(n),-1 if setter else i,i if setter else -1,0,0x17000001+i)for i,n in enumerate(['Value','Other']if ambiguous else['Value']))
    params=struct.pack('<IIi',name('node'),0x08000001,1)
    if setter:
        params+=struct.pack('<IIi',name('value'),0x08000002,7)
    fields=struct.pack('<IiI',name('backing'),7,0x04000001)
    gp=b''.join(struct.pack('<iIhhHH',i,name('T'),0,0,0,0)for i in range(2));gc=b''.join(struct.pack('<iiii',i+2,1,0,i)for i in range(2))
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(4,props),(5,b''.join(methods)),(10,params),(11,fields),(12,gp),(14,gc),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(2048)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*[v&0xffffffff for v in values])
    def addr(i):return 320+i*8
    put(32+24,14,128);put(32+40,5,192);put(192,0,0,0,440,0);put(440,8)
    for i in range(14):put(128+i*4,addr(i))
    for i in range(5):put(addr(i),i,18<<16|6)
    for i,(data,kind)in enumerate([(0,1),(0,19),(1,19),(500,21),(520,21),(540,21),(0,8),(560,21)],5):put(addr(i),data,kind<<16|(1 if i==7 else 6))
    # Generic class contexts: Mid<Host/int>, Base<Mid.T>, Base<object>, Base<Host>.
    for at,definition,inst in [(500,2,700),(520,3,716),(540,3,732),(560,3,748)]:put(at,addr(definition),inst,0,0)
    put(addr(13),0,28<<16|6)
    for at,arg in [(700,11 if wrong_argument else 0),(716,6),(732,13),(748,0)]:put(at,1,at+8);put(at+8,addr(arg))
    put(32+8,4,680);put(680,700,716,732,748)
    specs=[(1,2 if shared else 3,-1)]
    if ambiguous:specs.append((2,2 if shared else 3,-1))
    if exact_conflict:specs.append((1,3,-1))
    put(32+32,len(specs),800)
    for i,spec in enumerate(specs):put(800+12*i,*spec)
    put(32+16,len(specs),900)
    for i in range(len(specs)):put(900+16*i,i,i,-1,-1)
    put(96+8,len(specs),1000)
    for i in range(len(specs)):put(1000+4*i,1+i)
    body=bytes.fromhex('0020012802080b');getter=bytes.fromhex('0020002802'+('0c'if wrong_offset else'08')+'0f0b')
    if setter:
        body=bytes.fromhex('00200120003602080b')
        getter=bytes.fromhex('00200020013602'+('0c' if wrong_offset else '08')+'0b')
    bodies=[body,getter]+([getter]if ambiguous else[])+([bytes.fromhex('00200028020c0b')]if exact_conflict else[])
    count=len(bodies)
    signatures=bytes.fromhex('0260037f7f7f017f60027f7f01'+('7c'if wrong_abi else'7f'))
    if setter:
        signatures=bytes.fromhex('0260037f7f7f0060037f'+('7c' if wrong_abi else '7f')+'7f00')
    wasm=b'\0asm\1\0\0\0'+section(1,signatures)+section(3,bytes([count,0])+b'\1'*(count-1))+section(4,bytes([1,0x70,0,count]))+section(5,b'\1\0\1')+section(9,b'\1\0\x41\0\x0b'+bytes([count])+bytes(range(count)))+section(10,bytes([count])+b''.join(uleb(len(v))+v for v in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public Host Run(Leaf node) { }
}
// Namespace: Example
public class Leaf : Mid<Host> // TypeDefIndex: 1
{
}
// Namespace: Example
public class Mid<T> : Base<T> // TypeDefIndex: 2
{
}
// Namespace: Example
public class Base<T> // TypeDefIndex: 3
{
private T backing; // 0x8
public T Value { get; }
// RVA: -1
public T get_Value() { }
EXTRA
}
// Namespace: System
public class Object // TypeDefIndex: 4
{
}
'''.replace('EXTRA','public T Other { get; }\n// RVA: -1\npublic T get_Other() { }'if ambiguous else'')
    if setter:
        dump=dump.replace('public Host Run(', 'public void Run(').replace('{ get; }','{ set; }')
        for n in ('Value','Other'):
            dump=dump.replace(f'public T get_{n}()',f'public void set_{n}(T value)')
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    q=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0])
    if not missing_spec:q['codeRegistrationAddress']=96
    p=pin('request.json',json.dumps(q).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def test_type_expansion_budget_is_scoped_to_each_proof(tmp_path, monkeypatch):
    def get_source(directory, methods, limit):
        root = tmp_path / directory
        root.mkdir()
        opts = fixture(root)
        manifest = Path(opts.manifest)
        request = json.loads(manifest.read_bytes())
        request['methods'] = methods
        manifest.write_text(json.dumps(request))
        opts.expected_manifest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        monkeypatch.setattr(Resolver, 'TYPE_VISIT_BUDGET', limit)
        report = json.loads(Path(prepare(opts)['report']).read_bytes())
        return next((m['source'] for m in report['methods'] if m['metadataMethodIndex'] == 0), None)

    source = get_source('alone', [0], 8)
    assert source and '@Value' in source
    assert get_source('first', [0, 1], 8) == get_source('last', [1, 0], 8) == source
    assert get_source('over-limit', [0], 7) is None


@pytest.mark.parametrize('shared',[False,True])
def test_closed_parent_chain_substitutes_original_getter_result(tmp_path,shared):
    r=json.loads(Path(prepare(fixture(tmp_path,shared=shared))['report']).read_text())
    assert not r['blockedMethods'];m=r['methods'][0]
    assert '@Value'in m['source']and '@backing'not in m['source']
    proof=next(o for o in m['stateIR']['operations']if o['kind']=='inlined-accessor')
    assert proof['metadataMethodIndex']==1 and proof['genericClassArguments']==['Example.Host']
    assert proof['receiverAncestry']==[dict(typeDefinitionIndex=i,classArguments=[]if i==1 else['Example.Host'])for i in (1,2,3)]
    assert m['dependenciesNotClaimedRestored']==[1]


@pytest.mark.parametrize('option',['wrong_argument','wrong_offset','wrong_abi','virtual','ambiguous','missing_spec','exact_conflict','cycle'])
def test_unproved_or_ambiguous_inherited_accessor_stays_blocked(tmp_path,option):
    r=json.loads(Path(prepare(fixture(tmp_path,**{option:True}))['report']).read_text())
    assert not r['methods'] and r['blockedMethods']


@pytest.mark.parametrize('shared',[True,False])
def test_source_setter_on_closed_inherited_receiver(tmp_path,shared):
    result=json.loads(Path(prepare(fixture(tmp_path,setter=True,shared=shared))['report']).read_bytes())
    assert not result['blockedMethods']
    method,=result['methods']
    assert '@node.@Value = this;' in method['source']
    proof,=[op for op in method['stateIR']['operations'] if op.get('accessorKind')=='setter']
    assert proof['metadataMethodIndex']==1 and proof['genericClassArguments']==['Example.Host']


@pytest.mark.parametrize('option',['wrong_argument','wrong_offset','wrong_abi','virtual','ambiguous','missing_spec','cycle'])
def test_unproved_generic_setter_does_not_replace_private_field_write(tmp_path,option):
    result=json.loads(Path(prepare(fixture(tmp_path,setter=True,**{option:True}))['report']).read_bytes())
    assert not result['methods'] and result['blockedMethods']


def test_native_closed_inherited_read_preserves_identity_and_null_failure(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text())
    source='''namespace Example {
      public class Base<T> { private T backing; public Base(T value) { backing=value; } public T Value { get { return backing; } } }
      public class Mid<T> : Base<T> { public Mid(T value) : base(value) {} }
      public class Leaf : Mid<Host> { public Leaf(Host value) : base(value) {} }
      public class Host {
        public Host Run(Leaf node) { BODY }
        public static int Main() {
          var host=new Host();
          if(!object.ReferenceEquals(host,host.Run(new Leaf(host)))) return 1;
          if(host.Run(new Leaf(null))!=null) return 2;
          try { host.Run(null); return 3; } catch(System.NullReferenceException) { return 0; }
        }
      }
    }'''.replace('BODY',r['methods'][0]['source'])
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
