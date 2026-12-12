"""Synthetic v29 registrations bind specialized wrappers to their source method."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb
from recovery.code.wasm.test_wasm_state_methods import leb


def fixture(root,*,drop=False,nongeneric=False,wrong_method=False,changed_info=False,wrong_abi=False,extra_effect=False,cyclic=False,indirect=False,wrong_indirect_type=False,same_abi=False,registered_wrapper=False):
    root.mkdir(exist_ok=True);strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,parent,count)in enumerate([('Example','Host',1,3),('System','Object',-1,0)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,1,0,0 if i==0 else 3,0,0,0,-1,0,0,count,0,0,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name(n),0,2,ps,gc,0x06000001+i,flags,0,65535,pc)for i,(n,ps,pc,gc,flags)in enumerate([('Run',0,1,-1,6),('Echo',1,2,-1 if nongeneric else 0,0x16),('Other',1,2,1,0x16)]))
    parameters=b''.join(struct.pack('<IIi',name(n),0x08000001+i,ti)for i,(n,ti)in enumerate([('n',2),('value',2),('enabled',4)]))
    gp=b''.join(struct.pack('<iIhhHH',i,name('T'),0,0,0,0)for i in range(2));gc=b''.join(struct.pack('<iiii',i+1,1,1,i)for i in range(2))
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(10,parameters),(12,gp),(14,gc),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(1024)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*[v&0xffffffff for v in values])
    put(32+24,5,128);put(32+40,2,192);put(192,0,0)
    for i,kind in enumerate([18,28,8,1,2]):put(128+i*4,256+i*8);put(256+i*8,i if i<2 else 0,kind<<16|6)
    if not nongeneric:
        put(32+8,1,320);put(320,336);put(336,1,344);put(344,272)
        put(32+32,2,400);put(400,1,-1,0,2,-1,0)
        put(32+16,1,432);put(432,int(wrong_method),0,-1,-1)
        put(96+8,1,600);put(600,2 if registered_wrapper else 1);put(800,0xc0000001)
    usage=bytes.fromhex('4100')if nongeneric else b'\x41'+leb(800)+bytes.fromhex('280200')
    call=bytes([0x41,2,0x11,0 if same_abi or wrong_indirect_type else 2 if drop else 1,0])if indirect else bytes.fromhex('1002')
    caller=bytes.fromhex('002001')+(bytes.fromhex('4100')if same_abi else b'')+usage+call+(bytes.fromhex('4109')if drop else b'')+b'\x0b'
    wrapper=bytes.fromhex('0020004101')+(bytes.fromhex('4100')if changed_info else bytes.fromhex('2001'))+bytes.fromhex('1001')+(b'\x1a'if drop else b'')+(bytes.fromhex('41001a')if extra_effect else b'')+b'\x0b'
    if cyclic:wrapper=bytes.fromhex('002000200110020b')
    if same_abi:wrapper=bytes.fromhex('0020004101200210010b')
    bodies=[caller,bytes.fromhex('00200020016a0b'),wrapper]
    signatures=bytes.fromhex('0460037f7f7f017f60027f7f017f60027f7f0060037e7f7f017f')
    wasm=b'\0asm\1\0\0\0'+section(1,signatures)+section(3,bytes([3,0,3 if wrong_abi else 0,0 if same_abi else 2 if drop else 1]))+section(4,b'\1\x70\0\3')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b03000102'))+section(10,b'\3'+b''.join(uleb(len(v))+v for v in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public int Run(int n) { }
// RVA: ECHO_RVA
public static int EchoGENERIC(int value, bool enabled) { }
// RVA: -1
public static int Other<T>(int value, bool enabled) { }
}
// Namespace: System
public class Object // TypeDefIndex: 1
{
}
'''.replace('ECHO_RVA','0x1'if nongeneric else'-1').replace('GENERIC',''if nongeneric else'<T>')
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    request=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0])
    if not nongeneric:request['codeRegistrationAddress']=96
    p=pin('request.json',json.dumps(request).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def recovered(root,**options):
    return json.loads(Path(prepare(fixture(root,**options))['report']).read_text())


@pytest.mark.parametrize('nongeneric',[False,True])
@pytest.mark.parametrize('drop',[False,True])
@pytest.mark.parametrize('indirect',[False,True])
def test_exact_registered_target_and_fixed_argument_recover_the_call(tmp_path,nongeneric,drop,indirect):
    r=recovered(tmp_path,nongeneric=nongeneric,drop=drop,indirect=indirect);assert not r['blockedMethods'];m=r['methods'][0]
    assert 'Example.Host.@Echo'+(''if nongeneric else'<int>')+'(@n, (1 != 0))'in m['source']
    assert m['dependenciesNotClaimedRestored']==[1]
    proof=next(o for o in m['stateIR']['operations']if o['kind']=='source-call-adapter')
    assert proof['resultDropped']==drop and proof['source']['functionIndex']==2 and proof['callee']['functionIndex']==1
    assert proof['source']['sha256']!=proof['callee']['sha256']
    if not nongeneric:assert proof['methodSpecIndices']==[0]
    if drop:assert '_ = Example.Host.'in m['source'] and 'return unchecked((int)(9));'in m['source']


@pytest.mark.parametrize('option',['wrong_method','changed_info','wrong_abi','extra_effect'])
def test_generic_usage_alone_cannot_authorize_a_wrapper(tmp_path,option):
    r=recovered(tmp_path,**{option:True});assert not r['methods'] and r['blockedMethods']
    reasons=json.dumps(r['blockedMethods'])
    assert ('generic wrapper'in reasons or 'generic callee WASM signature differs'in reasons)


def test_generic_forwarding_cycle_stays_a_bounded_gap(tmp_path):
    r=recovered(tmp_path,cyclic=True)
    assert not r['methods']and 'generic forwarding chain is cyclic'in json.dumps(r['blockedMethods'])


@pytest.mark.parametrize('nongeneric',[False,True])
def test_outer_indirect_signature_must_match_the_exact_table_function(tmp_path,nongeneric):
    r=recovered(tmp_path,nongeneric=nongeneric,indirect=True,wrong_indirect_type=True)
    assert not r['methods']and r['blockedMethods']


@pytest.mark.parametrize('indirect',[False,True])
def test_equal_abi_wrapper_still_applies_proven_constant_replacement(tmp_path,indirect):
    r=recovered(tmp_path,same_abi=True,indirect=indirect);m=r['methods'][0]
    assert 'Echo<int>(@n, (1 != 0))'in m['source']
    assert any(o['kind']=='source-call-adapter'for o in m['stateIR']['operations'])


def test_registered_method_body_is_not_reinterpreted_as_a_transient_wrapper(tmp_path):
    r=recovered(tmp_path,same_abi=True,registered_wrapper=True);m=r['methods'][0]
    assert 'Echo<int>(@n, (0 != 0))'in m['source']
    assert not any(o['kind']=='source-call-adapter'for o in m['stateIR']['operations'])


@pytest.mark.parametrize('ambiguous',[False,True])
@pytest.mark.parametrize('indirect',[False,True])
def test_adapter_expands_arguments_before_shared_callee_selection(tmp_path,ambiguous,indirect):
    args=fixture(tmp_path,nongeneric=True,indirect=indirect)
    p=Path(args.manifest);spec=json.loads(p.read_text());raw=bytearray((tmp_path/'metadata').read_bytes())
    at,size=struct.unpack_from('<II',raw,8+10*8);parameters=raw[at:at+size]+raw[at+12:at+36]
    if not ambiguous:struct.pack_into('<i',parameters,len(parameters)-4,0)
    struct.pack_into('<II',raw,8+10*8,len(raw),len(parameters));raw.extend(parameters)
    methods=struct.unpack_from('<I',raw,8+5*8)[0];struct.pack_into('<ii',raw,methods+2*32+12,3,-1)
    (tmp_path/'metadata').write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('// RVA: -1\npublic static int Other<T>', '// RVA: 0x1\npublic static int Other')
    if not ambiguous:dump=dump.replace('Other(int value, bool enabled)','Other(int value, Example.Host enabled)')
    (tmp_path/'dump').write_text(dump, newline="\n");spec['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    p.write_text(json.dumps(spec));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest()
    r=json.loads(Path(prepare(args)['report']).read_text())
    if ambiguous:
        assert not r['methods']and 'types admit 2 of 2'in json.dumps(r['blockedMethods'])
    else:
        m=r['methods'][0];assert 'Echo(@n, (1 != 0))'in m['source']
        kinds={o['kind']for o in m['stateIR']['operations']}
        assert {'source-call-adapter','folded-callee-selected-by-types'}<=kinds
        assert m['dependenciesNotClaimedRestored']==[1]


def test_native_generated_wrapper_keeps_fixed_arguments_result_and_exception(tmp_path):
    from recovery.code.wasm.test_wasm_call_adapters import ordered_call
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    a=recovered(tmp_path/'return')['methods'][0]['source'];b=recovered(tmp_path/'drop',drop=True)['methods'][0]['source'];same=recovered(tmp_path/'same',same_abi=True)['methods'][0]['source']
    source='''namespace Example { public class Host {
      public static int Calls,Order; public static bool Fail;
      public static int Echo<T>(int n,bool enabled) { Calls++; if(Fail) throw new System.InvalidOperationException(); return unchecked(n+(enabled?1:0)); }
      public static int Left() { Order=Order*10+1; if(Fail) throw new System.InvalidOperationException(); return 3; }
      public static int Right() { Order=Order*10+2; return 4; }
      public static int Apply(int a,int b,int c) { Order=Order*10+3; return a*100+b*10+c; }
      public static int Reordered() { ORDERED_BODY }
      public int Return(int n) { RETURN_BODY }
      public int Drop(int n) { DROP_BODY }
      public int SameAbi(int n) { SAME_BODY }
      public static int Main() {
        var p=new Host();
        foreach(int n in new [] {int.MinValue,-10,0,10,int.MaxValue}) {
          Calls=0; if(p.Return(n)!=unchecked(n+1) || Calls!=1) return 1;
          Calls=0; if(p.Drop(n)!=9 || Calls!=1) return 2;
          Calls=0; if(p.SameAbi(n)!=unchecked(n+1) || Calls!=1) return 6;
        }
        if(Reordered()!=434 || Order!=123) return 3;
        Calls=0; Fail=true;
        try { p.Drop(42); return 3; } catch(System.InvalidOperationException) {}
        Order=0; try { Reordered(); return 4; } catch(System.InvalidOperationException) {}
        if(Order!=1) return 5;
        return Calls==1 ? 0 : 4;
      }
    }}'''.replace('RETURN_BODY',a).replace('DROP_BODY',b).replace('SAME_BODY',same).replace('ORDERED_BODY',ordered_call()['source'])
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
