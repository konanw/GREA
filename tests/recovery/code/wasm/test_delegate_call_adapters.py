"""A fresh runtime delegate constructor may have a proved NULL-argument wrapper."""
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


def fixture(root,*,wrong_receiver=False,changed_info=False,wrong_abi=False,not_delegate=False):
    strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,parent,ms,mc)in enumerate([('Example','Host',3,0,2),('Example','Callback',3 if not_delegate else 2,2,2),('System','MulticastDelegate',3,4,0),('System','Object',-1,4,0)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,1,0,ms,0,0,0,-1,0,0,mc,0,0,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name(n),owner,ret,ps,-1,0x06000001+i,6,0,65535,pc)for i,(n,owner,ret,ps,pc)in enumerate([('Build',0,1,0,0),('Handle',0,5,2,1),('.ctor',1,4,0,2),('Invoke',1,5,2,1)]))
    params=b''.join(struct.pack('<IIi',name(n),0x08000001+i,ti)for i,(n,ti)in enumerate([('target',3),('method',6),('n',5)]))
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(10,params),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(1024)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    put(32+24,7,128);put(32+40,4,192);put(192,0,0,0,0)
    for i,kind in enumerate([18,18,18,28,1,8,24]):put(128+i*4,256+i*8);put(256+i*8,i if i<4 else 0,kind<<16|6)
    put(800,0x20000003,0x60000003)
    build=bytes.fromhex('01017f41')+leb(800)+bytes.fromhex('2802001004')+(bytes.fromhex('21022000')if wrong_receiver else bytes.fromhex('2202'))+bytes.fromhex('200041')+leb(804)+bytes.fromhex('280200100220020b')
    wrapper=bytes.fromhex('0020002001200241')+leb(int(changed_info))+bytes.fromhex('10030b')
    bodies=[build,bytes.fromhex('00200141036a0b'),wrapper,bytes.fromhex('000b'),bytes.fromhex('0041000b')]
    wasm=b'\0asm\1\0\0\0'+section(1,bytes.fromhex('0560027f7f017f60037f7f7f017f60037f7f7f0060047f7f7f7f0060017f017f'))+section(3,bytes([5,0,1,2,2 if wrong_abi else 3,4]))+section(4,b'\1\x70\0\5')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b050001020304'))+section(10,b'\5'+b''.join(uleb(len(v))+v for v in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public Callback Build() { }
// RVA: 0x1
public int Handle(int n) { }
}
// Namespace: Example
public class Callback : MulticastDelegate // TypeDefIndex: 1
{
// RVA: -1
public void .ctor(object target, IntPtr method) { }
// RVA: -1
public int Invoke(int n) { }
}
// Namespace: System
public class MulticastDelegate : Object // TypeDefIndex: 2
{
}
// Namespace: System
public class Object // TypeDefIndex: 3
{
}
'''
    if not_delegate:dump=dump.replace('Callback : MulticastDelegate','Callback : Object')
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    segment=pin('module',wasm);review=pin('allocator-review',b'Synthetic allocator ABI, source bytes pinned; no original game execution.')
    request=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[segment],metadataRegistrationAddress=32,methods=[0],allocatorBindings=[dict(moduleSha256=segment['sha256'],dispatch=dict(kind='direct',index=4,typeIndex=0),sourceHelper=dict(segmentSha256=segment['sha256'],functionIndex=4,sha256=hashlib.sha256(bodies[4]).hexdigest()),reviewedEvidence=review)])
    p=pin('request.json',json.dumps(request).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def test_fresh_delegate_wrapper_keeps_receiver_and_original_callback(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text());assert not r['blockedMethods'];m=r['methods'][0]
    assert 'new Example.Callback(this.@Handle)'in m['source']
    assert m['dependenciesNotClaimedRestored']==[1,2]
    proof=next(o for o in m['stateIR']['operations']if o['kind']=='source-call-adapter')
    assert proof['arguments']==[dict(parameter=i)for i in range(3)]+[dict(constant=0,wasmType=0x7f)]
    assert proof['source']['functionIndex']==2 and proof['callee']['functionIndex']==3


@pytest.mark.parametrize('option',['wrong_receiver','changed_info','wrong_abi','not_delegate'])
def test_delegate_wrapper_cannot_change_receiver_contract_or_hidden_value(tmp_path,option):
    r=json.loads(Path(prepare(fixture(tmp_path,**{option:True}))['report']).read_text())
    assert not r['methods']and r['blockedMethods']


def test_native_delegate_wrapper_retains_new_delegate_and_target(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text());body=r['methods'][0]['source']
    source='''namespace Example {
      public delegate int Callback(int n);
      public class Host {
        public int Handle(int n) { return unchecked(n+3); }
        public Callback Build() { BODY }
        public static int Main() {
          var host=new Host();var first=host.Build();var second=host.Build();
          if(object.ReferenceEquals(first,second) || !object.ReferenceEquals(first.Target,host) || !object.ReferenceEquals(second.Target,host)) return 1;
          foreach(int n in new [] {int.MinValue,-9,0,12,int.MaxValue}) if(first(n)!=unchecked(n+3) || second(n)!=unchecked(n+3)) return 2;
          return 0;
        }
      }
    }'''.replace('BODY',body)
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
