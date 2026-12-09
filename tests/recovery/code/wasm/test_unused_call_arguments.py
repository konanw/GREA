"""Dead source references may use typed defaults without discarding evaluation."""
import hashlib,json,subprocess
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section, uleb

INT=dict(identity='int',storage='int',type='int')
REF=dict(identity='18:30',storage='reference',type='Other',typeDefinitionIndex=30)
VOID=dict(identity='void',storage='void',type='void')


@pytest.mark.parametrize('body,unused',[
    ('00200041003602080b',True),
    ('00200020013602080b',False),
    ('0020010440200020013602080b0b',False),
    ('0041002101200020013602080b',True),
    ('00024020010d00200041003602080b0b',False),
])
@pytest.mark.parametrize('indirect',[False,True])
def test_source_entry_reads_prove_reference_substitution(tmp_path,body,unused,indirect):
    spec,args=fixture(tmp_path,parameter_type=0,setter_body=body)
    for name,key in [('metadata','metadata'),('dump','dump')]:
        p=tmp_path/name;data=p.read_bytes().replace(b'set_Value',b'SetThingX')
        if name=='dump':data=data.replace(b'SetThingX(object value)',b'SetThingX(Node value)')
        p.write_bytes(data);spec[key]['sha256']=hashlib.sha256(data).hexdigest()
    from grea.recovery.code.wasm.wasm_code_sources import _u32
    p=tmp_path/'module';raw=p.read_bytes();cursor=8;result=bytearray(raw[:8])
    caller=bytes.fromhex('00200041294100'+('4101110100'if indirect else'1001')+'0b')
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;payload=raw[at:end]
        if kind==10:
            bodies=[bytes.fromhex('0020002802080b'),bytes.fromhex(body),caller]
            payload=b'\3'+b''.join(uleb(len(b))+b for b in bodies)
        result.extend(section(kind,payload));cursor=end
    p.write_bytes(result);spec['segments'][0]['sha256']=hashlib.sha256(result).hexdigest();spec['methods']=[2]
    report=json.loads(Path(prepare(args())['report']).read_text())
    if unused:
        method=report['methods'][0]
        assert 'this.@SetThingX(default(Example.Node));'in method['source']
        proof=next(x for x in method['stateIR']['operations']if x['kind']=='unused-reference-argument')
        assert proof['parameterIndex']==0 and proof['wasmParameterIndex']==1
        assert proof['source']['functionIndex']==1 and proof['source']['sha256']==hashlib.sha256(bytes.fromhex(body)).hexdigest()
        assert method['dependenciesNotClaimedRestored']==[1]
    else:assert not report['methods']and report['blockedMethods']


def argument_call(*,folded=False,unused=True,byref=False,wide=False,ambiguous=False):
    target=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=True,parameters=[dict(REF,**({'byRef':'ref'}if byref else{})),INT],result=INT,evidence=dict(sha256='a'*64),unusedReferenceParameters=[0]if unused else[])
    operand=dict(identity='long',storage='long',type='long')if wide else INT
    factory=dict(metadataMethodIndex=6,name='Make',owner='Probe',static=True,parameters=[],result=operand,evidence={})
    argument=dict(factory,metadataMethodIndex=7,name='Next',result=INT)
    if folded:target=dict(foldedCandidates=[target]+([dict(target,metadataMethodIndex=9,name='OtherApply')]if ambiguous else[]),foldedIdentities=2)
    return lower(bytes.fromhex('004100100641001007410010080b'),{},[],INT,object_abi=True,static=True,calls={('direct',6,0):factory,('direct',7,0):argument,('direct',8,0):target})


@pytest.mark.parametrize('folded',[False,True])
def test_dead_reference_keeps_original_operand_snapshots(folded):
    r=argument_call(folded=folded);s=r['source']
    assert s.count('.@Make()')==s.count('.@Next()')==1
    assert s.index('.@Make()')<s.index('.@Next()')<s.index('.@Apply(default(Other),')
    assert r['dependenciesNotClaimedRestored']==[6,7,8]


@pytest.mark.parametrize('options',[dict(unused=False),dict(byref=True),dict(wide=True),dict(folded=True,ambiguous=True)])
def test_live_byref_wide_or_ambiguous_parameters_stay_gaps(options):
    with pytest.raises(ValueError):argument_call(**options)


@pytest.mark.parametrize('lazy',[False,True])
@pytest.mark.parametrize('valid',[False,True])
def test_shared_dead_receiver_uses_only_the_existing_exact_owner(lazy,valid):
    target=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=False,parameters=[],result=VOID,evidence={},receiverTypeIndex=12,receiverIdentity='owner',receiverUnused=valid)
    factory=dict(metadataMethodIndex=6,name='Make',owner='Probe',static=True,parameters=[],result=REF,evidence={})
    folded=dict(foldedLazy=[((8,8),12,False,0)],foldedIdentities=100,bind=lambda c:target)if lazy else dict(foldedCandidates=[target],foldedIdentities=2)
    def run():return lower(bytes.fromhex('0041001006410010080b'),{},[],VOID,object_abi=True,owner_index=12,owner_type='Probe',calls={('direct',6,0):factory,('direct',8,0):folded},receiver_compatible=lambda a,b:a==b)
    if valid:
        r=run();assert 'this.@Apply();'in r['source']and r['source'].count('.@Make()')==1
        assert any(o['kind']=='unused-instance-argument'for o in r['stateIR']['operations'])
    else:
        with pytest.raises(ValueError,match='types admit 0'):run()


def test_native_dead_reference_keeps_effects_exception_and_integer_boundary(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    source='''public class Other {} public class Probe {
      public static int Order,Input; public static bool Fail;
      public static int Make() { Order=Order*10+1; if(Fail) throw new System.InvalidOperationException(); return 123; }
      public static int Next() { Order=Order*10+2; return Input; }
      public static int Apply(Other ignored,int n) { Order=Order*10+3; return unchecked(n+7); }
      public static int Run() { BODY }
      public static int Main() {
        foreach(int n in new [] {int.MinValue,-9,0,12,int.MaxValue}) {
          Order=0; Input=n; if(Run()!=unchecked(n+7) || Order!=123) return 1;
        }
        Order=0; Fail=true; try { Run(); return 2; } catch(System.InvalidOperationException) {}
        return Order==1 ? 0 : 3;
      }
    }'''.replace('BODY',argument_call(folded=True)['source'])
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
