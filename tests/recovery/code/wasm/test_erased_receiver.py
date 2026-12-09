"""Recover an optimized dead receiver only with a bound body and current owner."""
import hashlib
import json
from pathlib import Path
import subprocess
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section, uleb


@pytest.mark.parametrize('live',[False,True])
def test_source_body_must_prove_original_receiver_has_no_reads(tmp_path,live):
    spec,args=fixture(tmp_path,setter_body='002001410010020b')
    for name,key in [('metadata','metadata'),('dump','dump')]:
        p=tmp_path/name;data=p.read_bytes().replace(b'set_Value',b'WriteData').replace(b'.ctor',b'Reset');p.write_bytes(data);spec[key]['sha256']=hashlib.sha256(data).hexdigest()
    from grea.recovery.code.wasm.wasm_code_sources import _u32
    p=tmp_path/'module';raw=p.read_bytes();cursor=8;result=bytearray(raw[:8])
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;payload=raw[at:end]
        if kind==10:
            bodies=[bytes.fromhex(v)for v in ['0020002802080b','002001410010020b','0020002802081a0b'if live else'004107210020001a0b']]
            payload=b'\3'+b''.join(uleb(len(b))+b for b in bodies)
        result.extend(section(kind,payload));cursor=end
    p.write_bytes(result);spec['segments'][0]['sha256']=hashlib.sha256(result).hexdigest()
    report=json.loads(Path(prepare(args())['report']).read_text())
    method=next((x for x in report['methods']if x['metadataMethodIndex']==1),None)
    if live:
        assert method is None
        assert 'call receiver identity differs'in json.dumps(report['blockedMethods'])
    else:
        assert method['source']=='this.@Reset();' and method['dependenciesNotClaimedRestored']==[2]
        proof=next(x for x in method['stateIR']['operations']if x['kind']=='unused-instance-argument')
        assert proof['source']['token']=='0x06000003' and proof['source']['functionIndex']==2


def erased_call(*,unused=True,static=False,owner=12,virtual=False,invoker=False):
    integer=dict(identity='int',storage='int',type='int')
    other=dict(identity='18:30',storage='reference',type='Other',typeDefinitionIndex=30)
    evidence=dict(segmentSha256='a'*64,functionIndex=8,sha256='b'*64)
    target=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=False,parameters=[integer],result=integer,evidence=evidence,receiverIdentity='owner',receiverTypeIndex=12,receiverUnused=unused,virtual=virtual,invoker=invoker)
    factory=dict(metadataMethodIndex=6,name='Make',owner='Probe',static=True,parameters=[],result=other,evidence={})
    argument=dict(metadataMethodIndex=7,name='Next',owner='Probe',static=True,parameters=[],result=integer,evidence={})
    return lower(bytes.fromhex('004100100641001007410010080b'),{},[],integer,object_abi=True,static=static,owner_index=owner,owner_type='Probe',calls={('direct',6,0):factory,('direct',7,0):argument,('direct',8,0):target},receiver_compatible=lambda a,b:a==b)


@pytest.mark.parametrize('options',[dict(unused=False),dict(static=True),dict(owner=13),dict(virtual=True),dict(invoker='virtual')])
def test_no_substitution_without_same_owner_and_nonvirtual_dead_receiver(options):
    with pytest.raises(ValueError,match='call receiver identity differs'):erased_call(**options)


def test_native_dead_receiver_keeps_operand_effects_and_call_order(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    result=erased_call()
    assert any(o['kind']=='unused-instance-argument'for o in result['stateIR']['operations'])
    source='''public class Other {} public class Probe {
  public static int Order, Input; public static bool Fail;
  public static Other Make() { Order=Order*10+1; if(Fail) throw new System.InvalidOperationException(); return null; }
  public static int Next() { Order=Order*10+2; return Input; }
  public int Apply(int n) { Order=Order*10+3; return unchecked(n+7); }
  public int Run() { BODY }
  public static int Main() {
    var p=new Probe();
    foreach(int n in new [] { int.MinValue, -9, 0, 12, int.MaxValue }) {
      Order=0; Input=n; if(p.Run()!=unchecked(n+7) || Order!=123) return 1;
    }
    Order=0; Fail=true;
    try { p.Run(); return 2; } catch(System.InvalidOperationException) {}
    return Order==1 ? 0 : 3;
  }
}'''.replace('BODY',result['source'])
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
