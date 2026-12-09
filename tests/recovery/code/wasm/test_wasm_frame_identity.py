"""Frame type identity and conservative constructor emission, with native controls."""
import json
import subprocess
from pathlib import Path

import pytest

from grea.recovery.code.wasm.owner_lowering import unavailable_base_initializers
from grea.recovery.code.wasm.wasm_state_ir import lower, _lower
from recovery.code.wasm.test_wasm_state_ir import HELPER, INT, VOID
from recovery.code.wasm.test_wasm_state_methods import field, leb


def generic_frame(by_ref='ref', type_name='Bucket<int>', definition=12):
    value=dict(name='value',identity='generic:Bucket<int>',storage='reference',type='Bucket<int>',genericDefinitionIndex=12,genericArguments=[dict(name='int')])
    declared=dict(value,identity='21:500',type=type_name,genericDefinitionIndex=definition,genericArguments=501,byRef=by_ref)
    call=dict(metadataMethodIndex=6,name='Replace'if by_ref=='ref'else'Set',owner='Probe',static=True,parameters=[declared],result=VOID,evidence={})
    seen=[]
    def accessor(ti,at,op,align,generic):
        seen.append(generic)
        assert generic==(12,501)
        return dict(INT,target='Count',inlinedAccessor=dict(metadataMethodIndex=9))
    body='01017f230041106b2203240020032001360204200341046a41001006200328020428020c200341106a24000b'
    result=lower(bytes.fromhex(body),{},[value],INT,object_abi=True,calls={('direct',6,0):call},inlined_read=accessor)
    return result,seen


@pytest.mark.parametrize('by_ref',['ref','out'])
def test_frame_keeps_closed_generic_identity_for_by_ref_call_and_later_accessor(by_ref):
    result,seen=generic_frame(by_ref)
    assert seen and by_ref+' greaSlot4'in result['source'] and '.@Count'in result['source']
    for name,definition in [('Bucket<long>',12),('Bucket<int>',13)]:
        with pytest.raises(ValueError,match='by-ref frame local type differs'):generic_frame(by_ref,name,definition)


def boxed_constant(value,write=True):
    body=bytes.fromhex('01017f230041106b22022400')
    if write:body+=bytes.fromhex('200241')+leb(value)+bytes.fromhex('360204')
    body+=bytes.fromhex('41e400280200200241046a1009200241106a24000b')
    return lower(body,{},[],dict(identity='object',storage='reference',type='object'),object_abi=True,
        runtime_check=lambda key:dict(kind='box',sourceHelper=HELPER)if key==('direct',9,0)else None,
        resolve_usage=lambda _:dict(kind='type-info',type=dict(name='int',typeDefinitionIndex=12)),
        static_fields=lambda _:None,value_descriptor=lambda ti:dict(INT)if ti==12 else None)


@pytest.mark.parametrize('value',[0,-1,-2147483648,2147483647,1065353216,2143289367])
def test_boxed_scratch_constant_keeps_bits_and_requires_prior_write(value):
    assert 'SingleToInt32Bits(greaFrameWord4)'in boxed_constant(value)['source']
    with pytest.raises(ValueError,match='boxed frame value'):boxed_constant(value,False)


def wide_frame():
    value=dict(name='value',identity='ulong',storage='ulong',type='ulong')
    result=dict(identity='string',storage='reference',type='string')
    call=dict(metadataMethodIndex=6,name='ToString',owner='System.UInt64',static=False,parameters=[],result=result,evidence={},receiverIdentity='ulong',receiverTypeIndex=20)
    body='01017f230041106b2203240020032001370308200341086a41001006200341106a24000b'
    return lower(bytes.fromhex(body),{},[value],result,object_abi=True,calls={('direct',6,0):call},value_descriptor=lambda ti:dict(value)if ti==20 else None)


def symbolic_write():
    body='0002400340200104402000410c6a2100200041073602000b20002802000f0b0b0b'
    return _lower(bytes.fromhex(body),{12:field('int','int','Count','int')},[dict(INT,name='n')],INT,
                  object_abi=True,general=True,owner_type='Probe',owner_index=1,diagnostic=True,partial=True)


def test_symbolic_web_keeps_exact_field_write_and_rejects_unproved_merge():
    r=symbolic_write()
    assert r['partial'] and 'this.@Count = unchecked((int)(7));'in r['source']
    assert len(r['blockers'])==1 and r['blockers'][0]['reason']=='Object IR symbolic local crosses an unproved merge'


def array_join():
    result=dict(identity='18:0',storage='reference',type='System.Object',typeDefinitionIndex=0)
    return lower(bytes.fromhex('000240034020010440200221000b0c010b0b20000b'),{},
        [dict(INT,name='n'),dict(identity='array:string[]',storage='reference',type='string[]',name='values')],result,
        object_abi=True,owner_type='Probe',owner_index=1,common_reference=lambda a,b:dict(result))


def object_interface(type_name='object',partial=True):
    fields={8:dict(field('reference','18:2','Sink','ISink'),interface=True,typeDefinitionIndex=2),12:field('int','int','Count','int')}
    body=bytes.fromhex('002000410736020c200020013602080b')
    return lower(body,fields,[dict(name='value',identity='18:0',storage='reference',type=type_name,typeDefinitionIndex=0)],VOID,
        object_abi=True,receiver_compatible=lambda a,b:a==b,diagnostic=partial,partial=partial)


@pytest.mark.parametrize('type_name',['object','System.Object'])
def test_root_object_cannot_implicitly_downcast_to_an_interface(type_name):
    with pytest.raises(ValueError,match='identities differ'):object_interface(type_name,False)
    result=object_interface(type_name)
    assert result['partial'] and 'this.@Count = unchecked((int)(7));'in result['source']
    assert 'this.@Sink ='not in result['source'] and len(result['blockers'])==1


def unavailable_partial_constructor(partial=True):
    base=dict(index=0,methodStart=0,methodCount=1)
    md=dict(types=[base],methods=[dict(index=0,name='.ctor',parameterCount=1,flags=6),dict(index=1,name='.ctor',parameterCount=1,flags=6)])
    blocks={0:('', '', '// RVA: 0x1\n public void .ctor(int value) { }')}
    rows=[dict(metadataMethodIndex=1,signature='public void .ctor(int value) { }')]
    bodies={1:'Probe.Effects++;',2:'return 7;'};omitted=[]
    unlowered=[]
    initializers=unavailable_base_initializers(md,dict(parentTypeIndex=0),rows,blocks,bodies,
        lambda _:dict(typeDefinitionIndex=0),partial_methods={1}if partial else(),omitted=omitted,unlowered_methods=()if partial else{1},unlowered=unlowered)
    assert bodies=={2:'return 7;'} and (omitted if partial else unlowered)[0]['metadataMethodIndex']==1
    return initializers[1]


def test_native_frame_bits_by_ref_updates_and_constructor_adapter(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    methods=['public static int Ref(Bucket<int> value) { '+generic_frame()[0]['source']+' }',
             'public static int Out(Bucket<int> value) { '+generic_frame('out')[0]['source']+' }',
             'public static string Wide(ulong value) { '+wide_frame()['source']+' }',
             'public int Symbolic(int n) { '+symbolic_write()['source']+' }',
             'public object ArrayJoin(int n, string[] values) { '+array_join()['source']+' }',
             'public void ObjectInterface(object value) { '+object_interface()['source']+' }']
    values=[0,-1,-2147483648,2147483647,1065353216,2143289367]
    for i,value in enumerate(values):methods.append('public static object Box'+str(i)+'() { '+boxed_constant(value)['source']+' }')
    source='''using System;
public interface ISink {}
public class Bucket<T> { public int Count; public Bucket(int n) { Count=n; } }
public class Parent { public Parent(int n) { Probe.Effects++; } }
public class Child : Parent { public Child(int n)'''+unavailable_partial_constructor()+''' { throw new NotSupportedException("unrecovered constructor"); } }
public class RecognizedChild : Parent { public RecognizedChild(int n)'''+unavailable_partial_constructor(False)+''' { throw new NotSupportedException("unrecovered constructor"); } }
public class Probe {
  public int Count=3; public static int Effects; public ISink Sink;
  public static void Replace(ref Bucket<int> value) { value=new Bucket<int>(value.Count+4); }
  public static void Set(out Bucket<int> value) { value=new Bucket<int>(17); }
  static void Check(bool ok) { if(!ok) throw new Exception("Frame behavior differs"); }
'''+ '\n'.join(methods)+'''
  public static int Main() {
    var bucket=new Bucket<int>(5); Check(Ref(bucket)==9 && bucket.Count==5); Check(Out(bucket)==17);
    foreach(ulong n in new [] { 0UL,1UL,0xffffffff00000000UL,ulong.MaxValue,0x7fc0000100000000UL }) Check(Wide(n)==n.ToString());
    var p=new Probe(); try { p.Symbolic(1); return 1; } catch(Grea.Recovery.GreaGapException) {} Check(p.Count==7);
    p.Count=3; try { p.Symbolic(0); return 1; } catch(Grea.Recovery.GreaGapException) {} Check(p.Count==3);
    var array=new [] { "one" }; Check(ReferenceEquals(p.ArrayJoin(0,array),p) && ReferenceEquals(p.ArrayJoin(1,array),array));
    p.Count=3; try { p.ObjectInterface(new object()); return 1; } catch(Grea.Recovery.GreaGapException) {} Check(p.Count==7 && p.Sink==null);
    try { new Child(42); return 1; } catch(NotSupportedException) {} Check(Effects==0);
    try { new RecognizedChild(42); return 1; } catch(NotSupportedException) {} Check(Effects==0);
'''+ '\n'.join('Check(Box'+str(i)+'() is int && (int)Box'+str(i)+'()=='+str(v)+');'for i,v in enumerate(values))+'''
    return 0;
  }
}'''
    code=tmp_path/'Probe.cs';code.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    gap=Path(__file__).resolve().parents[4]/'src/grea/recovery/targets/unity_source/GreaGap.cs'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{code}"',f'"{gap}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
