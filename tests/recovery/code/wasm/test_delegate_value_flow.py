"""Delegate facts follow exact values, retaining snapshot identity and source ABI."""
import hashlib,json,struct,subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.test_wasm_code_sources import section, uleb

LONG=dict(identity='long',storage='long',type='long')
VOID=dict(identity='void',storage='void',type='void')
CONTRACT=dict(metadataMethodIndex=1,typeDefinitionIndex=4,parameters=[LONG],result=LONG,layout={12:'invoke_impl',20:'method',32:'method_code'})
CALLBACK=dict(identity='18:4',storage='reference',type='Example.Callback',typeDefinitionIndex=4,delegateContract=CONTRACT)


def fixture(root,*,wrong_layout=False,not_delegate=False,wrong_abi=False,mixed_receiver=False,generic=False,bad_arity=False,foreign_field=False):
    root.mkdir(exist_ok=True);strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,parent,ms,mc,fc)in enumerate([('Example','Host',1,0,1,0),('System','Object',-1,1,0,0),('System','Delegate',1,1,0,3),('System','MulticastDelegate',2,1,0,0),('Example','Callback',1 if not_delegate else 3,1,1,0)]+([('Example','Holder',1,2,0,1)]if foreign_field else[])):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n+'`1'if generic and i==4 else n),name(ns),10 if i==5 else i,-1,parent,-1,0 if generic and i==4 else -1,1,3 if i==5 else 0,ms,0,0,0,-1,0,0,mc,0,fc,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name(n),owner,8 if generic and i==1 else 6,ps,-1,0x06000001+i,flags,impl,65535,pc)for i,(n,owner,ps,pc,flags,impl)in enumerate([('Run',0,0,3,0x16,0),('Invoke',4,3,1,0x46,3)]))
    params=b''.join(struct.pack('<IIi',name(n),0x08000001+i,10 if foreign_field and i<2 else 9 if generic and i<2 else 8 if generic and i==3 else ti)for i,(n,ti)in enumerate([('a',4),('b',4),('value',6),('value',6)]))
    fields=b''.join(struct.pack('<IiI',name(n),5,0x04000001+i)for i,n in enumerate(['invoke_impl','method','method_code']))
    if foreign_field:fields+=struct.pack('<IiI',name('Callback'),9 if generic else 4,0x04000004)
    gp=struct.pack('<iIhhHH',0,name('T'),0,0,0,0)if generic else b'';gc=struct.pack('<iiii',4,1,0,0)if generic else b''
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(10,params),(11,fields),(12,gp),(14,gc),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(1024 if foreign_field else 512)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    put(56,11 if foreign_field else 10 if generic else 8,128);put(72,6 if foreign_field else 5,192);put(192,0,0,400,0,0);put(400,16 if wrong_layout else 12,20,32)
    for i,kind in enumerate([18]*5+[24,10,1]):put(128+i*4,256+i*8);put(256+i*8,i if i<5 else 0,kind<<16|6)
    if generic:
        put(128+8*4,320);put(320,0,19<<16|6);put(128+9*4,328);put(328,440,21<<16|6);put(440,256+4*8,460,0,0);put(460,2 if bad_arity else 1,468);put(468,256+6*8,256+6*8)
    if foreign_field:put(128+10*4,336);put(336,5,18<<16|6);put(192+5*4,500);put(500,8)
    body=bytes.fromhex('00200028022020022000280214200028020c1101000b')
    if foreign_field:body=bytes.fromhex('01017f20002802082104200428022020022004280214200428020c1101000b')
    if mixed_receiver:body=body.replace(bytes.fromhex('2000280214'),bytes.fromhex('2001280214'))
    sigs=[([0x7f,0x7f,0x7e,0x7f],[0x7e]),([0x7f,0x7f if wrong_abi else 0x7e,0x7f],[0x7e])]
    signatures=uleb(len(sigs))+b''.join(b'\x60'+uleb(len(p))+bytes(p)+uleb(len(r))+bytes(r)for p,r in sigs)
    wasm=b'\0asm\1\0\0\0'+section(1,signatures)+section(3,b'\2\0\1')+section(4,b'\1\x70\0\2')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b020001'))+section(10,b'\2'+uleb(len(body))+body+bytes.fromhex('040042000b'))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public static long Run(Example.Callback a, Example.Callback b, long value) { }
}
// Namespace: System
public class Object // TypeDefIndex: 1
{
}
// Namespace: System
public class Delegate // TypeDefIndex: 2
{
private IntPtr invoke_impl; // 0xc
private IntPtr method; // 0x14
private IntPtr method_code; // 0x20
}
// Namespace: System
public class MulticastDelegate // TypeDefIndex: 3
{
}
// Namespace: Example
public sealed class Callback : MulticastDelegate // TypeDefIndex: 4
{
// RVA: -1
public virtual long Invoke(long value) { }
}
'''
    if generic:dump=dump.replace('Example.Callback a, Example.Callback b','Example.Callback<long> a, Example.Callback<long> b').replace('class Callback :','class Callback<T> :').replace('long Invoke(long value)','T Invoke(T value)')
    if foreign_field:
        dump=dump.replace('Example.Callback<long> a, Example.Callback<long> b'if generic else'Example.Callback a, Example.Callback b','Example.Holder a, Example.Holder b')
        dump+='// Namespace: Example\npublic class Holder // TypeDefIndex: 5\n{\npublic '+('Callback<long>'if generic else'Callback')+' Callback; // 0x8\n}\n'
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    q=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0]);p=pin('request.json',json.dumps(q).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def test_raw_delegate_parameter_uses_original_invoke_and_long_abi(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text());assert not r['blockedMethods'],r['blockedMethods']
    m=r['methods'][0];assert '@a(@value)'in m['source'];assert m['dependenciesNotClaimedRestored']==[1]
    assert any(o['kind']=='delegate-invoke'and o['metadataMethodIndex']==1 for o in m['stateIR']['operations'])


@pytest.mark.parametrize('generic',[False,True])
def test_foreign_public_delegate_field_retains_source_invoke_contract(tmp_path,generic):
    r=json.loads(Path(prepare(fixture(tmp_path,foreign_field=True,generic=generic))['report']).read_text())
    assert not r['blockedMethods'],r['blockedMethods']
    m=r['methods'][0]
    assert m['source'].count('@a.@Callback')==1 and m['dependenciesNotClaimedRestored']==[1]
    assert any(o['kind']=='delegate-invoke'and o['metadataMethodIndex']==1 for o in m['stateIR']['operations'])


@pytest.mark.parametrize('generic',[False,True])
@pytest.mark.parametrize('bad',[dict(wrong_layout=True),dict(not_delegate=True),dict(wrong_abi=True)])
def test_foreign_field_does_not_bypass_delegate_evidence(tmp_path,generic,bad):
    r=json.loads(Path(prepare(fixture(tmp_path,foreign_field=True,generic=generic,**bad))['report']).read_text())
    assert not r['methods']and r['blockedMethods']


@pytest.mark.parametrize('bad',[dict(wrong_layout=True),dict(not_delegate=True),dict(wrong_abi=True),dict(mixed_receiver=True)])
def test_delegate_layout_hierarchy_abi_and_snapshot_are_not_guessed(tmp_path,bad):
    r=json.loads(Path(prepare(fixture(tmp_path,**bad))['report']).read_text());assert not r['methods']and r['blockedMethods']


def result_call_body():
    # Factory evaluated once, retained through a local, then invoked.
    return bytes.fromhex('01017f4100100821012001280220427f2001280214200128020c1101000b')


def result_target():return dict(metadataMethodIndex=8,name='Factory',owner='Example.Host',static=True,parameters=[],result=CALLBACK,evidence={})


def test_delegate_call_result_retains_contract_without_repeating_factory():
    r=lower(result_call_body(),{},[],LONG,static=True,object_abi=True,calls={('direct',8,0):result_target()},call_signatures={1:dict(params=[127,126,127],results=[126])})
    assert r['source'].count('Example.Host.@Factory()')==1 and r['dependenciesNotClaimedRestored']==[1,8]
    # Same type, different call result must not supply another invocation operand.
    body=result_call_body().replace(bytes.fromhex('2001280214'),bytes.fromhex('41001008280214'))
    with pytest.raises(ValueError,match='receiver'):lower(body,{},[],LONG,static=True,object_abi=True,calls={('direct',8,0):result_target()},call_signatures={1:dict(params=[127,126,127],results=[126])})


def test_delegate_dispatch_rebinds_a_registered_array_element():
    item = {key:value for key,value in CALLBACK.items() if key != 'delegateContract'}
    array = dict(identity='19:4', storage='reference', type='Example.Callback[]', name='items')
    # Read items[0] once, then read all three dispatch slots on this same value.
    body = bytes.fromhex('01017f200028021021012001280220427f2001280214200128020c1101000b')

    def recover(code, element=item, abi=None):
        return lower(code, {}, [array], LONG, static=True, object_abi=True,
                     array_element=lambda _: element,
                     delegate_of=lambda desc: CONTRACT if desc.get('typeDefinitionIndex') == 4 else None,
                     call_signatures={1: abi or dict(params=[127,126,127], results=[126])})

    result = recover(body)
    assert result['source'].count('@items[0]') == 1
    assert result['dependenciesNotClaimedRestored'] == [1]
    assert any(op['kind'] == 'delegate-invoke' for op in result['stateIR']['operations'])
    with pytest.raises(ValueError):
        recover(body, element=dict(item, typeDefinitionIndex=None))
    with pytest.raises(ValueError, match='ABI'):
        recover(body, abi=dict(params=[127,127,127], results=[126]))
    different_receiver = body.replace(bytes.fromhex('2001280214'), bytes.fromhex('2000280210280214'))
    with pytest.raises(ValueError, match='receiver'):
        recover(different_receiver)


def test_delegate_scalar_record_return_projects_original_bits():
    field=dict(LONG,target='Bits');record=dict(identity='17:5',storage='struct',type='Example.Record',scalarAbiField=field)
    callback=dict(CALLBACK,delegateContract=dict(CONTRACT,parameters=[],result=record))
    r=lower(bytes.fromhex('0020002802202000280214200028020c1101000b'),{},[dict(callback,name='callback')],record,static=True,object_abi=True,call_signatures={1:dict(params=[127,127],results=[126])})
    assert 'new Example.Record'in r['source']and '.@Bits'in r['source']


def test_generated_delegate_multicast_order_null_short_circuit_and_exception(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    report=json.loads(Path(prepare(fixture(tmp_path/'source'))['report']).read_text());run=report['methods'][0]['source'];factory=lower(result_call_body(),{},[],LONG,static=True,object_abi=True,calls={('direct',8,0):result_target()},call_signatures={1:dict(params=[127,126,127],results=[126])})['source']
    field=json.loads(Path(prepare(fixture(tmp_path/'field',foreign_field=True))['report']).read_text())['methods'][0]['source']
    closed_field=json.loads(Path(prepare(fixture(tmp_path/'closed-field',foreign_field=True,generic=True))['report']).read_text())['methods'][0]['source']
    # Loading the delegate target precedes argument evaluation in the original body.
    arg=dict(metadataMethodIndex=9,name='Arg',owner='Example.Host',static=True,parameters=[],result=LONG,evidence={})
    early=lower(bytes.fromhex('002000280220410010092000280214200028020c1101000b'),{},[dict(CALLBACK,name='callback')],LONG,static=True,object_abi=True,calls={('direct',9,0):arg},call_signatures={1:dict(params=[127,126,127],results=[126])})['source']
    code='''namespace Example {public delegate long Callback(long value);public delegate T Callback<T>(T value);
    public class Holder {public Callback Callback;} public class ClosedHolder {public Callback<long> Callback;}
    public class Host {
      static int Calls,Order;static Callback Current;
      public static Callback Factory(){Calls++;return Current;} public static long Arg(){Calls++;return long.MinValue;}
      static long Run(Callback a,Callback b,long value){RUN}
      static long FromFactory(){FACTORY} static long Early(Callback callback){EARLY}
      static long FromField(Holder a,Holder b,long value){FIELD}
      static long FromClosedField(ClosedHolder a,ClosedHolder b,long value){CLOSED}
      static int Main(){Callback first=v=>{Order=Order*10+1;return v;};Callback last=v=>{Order=Order*10+2;return ~v;};var chain=first+last;
      foreach(var v in new[]{long.MinValue,long.MaxValue,0L,-1L,0x123456789abcdefL}){Order=0;if(Run(chain,null,v)!=~v||Order!=12)return 1;}
      Current=last;Calls=0;if(FromFactory()!=0||Calls!=1)return 2;Calls=0;try{Early(null);return 3;}catch(System.NullReferenceException){}if(Calls!=0)return 4;
      foreach(var v in new[]{long.MinValue,long.MaxValue,0L,-1L}){
        Order=0;if(FromField(new Holder{Callback=chain},null,v)!=~v||Order!=12)return 7;
        if(FromClosedField(new ClosedHolder{Callback=x=>~x},null,v)!=~v)return 8;
      }
      try{FromField(new Holder(),null,0);return 9;}catch(System.NullReferenceException){}
      try{FromClosedField(null,null,0);return 10;}catch(System.NullReferenceException){}
      Order=0;Callback fail=v=>{Order=Order*10+3;throw new System.InvalidOperationException();};try{Run(first+fail+last,null,1);return 5;}catch(System.InvalidOperationException){}return Order==13?0:6;}}}'''.replace('RUN',run).replace('FACTORY',factory).replace('EARLY',early).replace('FIELD',field).replace('CLOSED',closed_field)
    p=tmp_path/'Probe.cs';p.write_text(code);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp';rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{x}"'for x in sorted(refs[-1].glob('*.dll'))],f'"{p}"']))
    c=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert c.returncode==0,c.stdout+c.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],capture_output=True,text=True,timeout=30);assert ran.returncode==0,ran.stdout+ran.stderr


def test_raw_closed_delegate_signature_keeps_original_generic_argument(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path,generic=True))['report']).read_text());assert not r['blockedMethods'],r['blockedMethods']
    assert '@a(@value)'in r['methods'][0]['source']and r['methods'][0]['dependenciesNotClaimedRestored']==[1]
    assert 'Example.Callback<long>'in r['methods'][0]['qualifiedSignature']


def test_wrong_closed_delegate_arity_cannot_supply_an_invoke_contract(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path,generic=True,bad_arity=True))['report']).read_text());assert not r['methods']and r['blockedMethods']


def test_hidden_record_delegate_result_and_argument_cover_all_fields():
    component=lambda name:dict(identity='float',storage='float',type='float',target=name)
    record=dict(identity='17:5',storage='struct',type='Example.Pair',components={0:component('x'),4:component('y')})
    contract=dict(CONTRACT,parameters=[record],result=record)
    callback=dict(CALLBACK,delegateContract=contract)
    body=bytes.fromhex('002000200128022020022001280214200128020c1101000b')
    r=lower(body,{},[dict(callback,name='callback'),dict(record,name='value')],record,static=True,object_abi=True,call_signatures={1:dict(params=[127]*4,results=[])})
    assert '@callback(@value)'in r['source']and 'greaResult.@x ='in r['source']and 'greaResult.@y ='in r['source']
    with pytest.raises(ValueError,match='ABI'):lower(body,{},[dict(callback,name='callback'),dict(record,name='value')],record,static=True,object_abi=True,call_signatures={1:dict(params=[127]*3,results=[])})


def test_double_delegate_keeps_f64_abi():
    double=dict(identity='double',storage='double',type='double');callback=dict(CALLBACK,delegateContract=dict(CONTRACT,parameters=[double],result=double))
    body=bytes.fromhex('00200028022020012000280214200028020c1101000b')
    r=lower(body,{},[dict(callback,name='callback'),dict(double,name='value')],double,static=True,object_abi=True,call_signatures={1:dict(params=[127,124,127],results=[124])})
    assert '@callback(@value)'in r['source']
    with pytest.raises(ValueError,match='ABI'):lower(body,{},[dict(callback,name='callback'),dict(double,name='value')],double,static=True,object_abi=True,call_signatures={1:dict(params=[127,125,127],results=[125])})
