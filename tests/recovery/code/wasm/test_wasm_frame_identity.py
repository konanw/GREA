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


@pytest.mark.parametrize('value',[0,-1,-2147483648,2147483647,1065353216,2143289367,2139095041])
def test_boxed_scratch_constant_keeps_bits_and_requires_prior_write(value):
    source = boxed_constant(value)['source']
    assert 'uint greaFrameWord4 = 0u;' in source
    assert 'System.BitConverter' not in source
    with pytest.raises(ValueError,match='boxed frame value'):boxed_constant(value,False)


def box_typed_cell(source, target, write, *, initialized=True):
    source_desc = dict(identity=source, storage=source, type=source, name='value')
    target_desc = dict(identity=target, storage=target, type=target)
    obj = dict(identity='object', storage='reference', type='object')
    body = '01017f 230041106b22032400 '
    if initialized:
        body += '20032000'+write+' '
    body += '41e400280200200341046a1009 200341106a24000b'
    return lower(bytes.fromhex(body),{},[source_desc,dict(INT,name='unused')],obj,
                 static=True,object_abi=True,static_fields=lambda _:None,
                 runtime_check={('direct',9,0):dict(kind='box',sourceHelper=HELPER)}.get,
                 resolve_usage=lambda _:dict(kind='type-info',type=dict(name=target,typeDefinitionIndex=12)),
                 value_descriptor={12:target_desc}.get)


@pytest.mark.parametrize(('source','target','write','input_value','check'), [
    ('ushort','short','3b0104','65535','value== -1'),
    ('sbyte','byte','3a0004','-1','value==255'),
    ('uint','float','360204','0x7fc12345u','BitConverter.SingleToInt32Bits(value)==0x7fc12345'),
    ('int','float','360204','int.MinValue','BitConverter.SingleToInt32Bits(value)==int.MinValue'),
])
def test_box_typed_frame_cell_uses_target_klass_and_exact_bits(tmp_path, source, target, write, input_value, check):
    from recovery.code.wasm.test_erased_receiver import run_managed

    result = box_typed_cell(source,target,write)
    assert any(op['kind']=='boxed-frame-scalar-bits' for op in result['stateIR']['operations'])
    run_managed(tmp_path, f'''using System;
class Probe {{
    static object Box({source} value, int unused) {{ {result['source']} }}
    static int Main() => Box({input_value}, 0) is {target} value && {check} ? 0 : 1;
}}''')


@pytest.mark.parametrize(('source','target','write','initialized'), [
    ('ushort','int','3b0104',True),
    ('byte','bool','3a0004',True),
    ('int','float','360204',False),
])
def test_box_typed_frame_cell_refuses_unknown_bits_or_noncanonical_booleans(source, target, write, initialized):
    with pytest.raises(ValueError,match='boxed frame value'):
        box_typed_cell(source,target,write,initialized=initialized)


def test_box_boolean_over_a_live_word_preserves_the_other_three_bytes(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    obj=dict(identity='object',storage='reference',type='object')
    boolean=dict(identity='bool',storage='bool',type='bool')
    sink=dict(metadataMethodIndex=11,name='Record',owner='Probe',static=True,parameters=[obj],result=VOID,evidence={})
    body='01017f 230041106b22032400 20032000360204 20032001453a0004 41e400280200200341046a1009 4100100b 2003280204 200341106a24000b'
    def generate(code):
        return lower(bytes.fromhex(code),{},[dict(INT,name='word'),dict(INT,name='flag')],INT,static=True,
                     object_abi=True,calls={('direct',11,0):sink},static_fields=lambda _:None,
                     runtime_check=lambda key:dict(kind='box',sourceHelper=HELPER) if key==('direct',9,0) else None,
                     resolve_usage=lambda _:dict(kind='type-info',type=dict(name='bool',typeDefinitionIndex=1)),
                     value_descriptor=lambda _:boolean)
    result=generate(body)
    assert any(op['kind']=='boxed-boolean-frame-byte' and op['offset']==4 for op in result['stateIR']['operations'])
    run_managed(tmp_path,'''class Probe {
        static object observed;
        static void Record(object value) { observed=value; }
        static int Change(int word,int flag) { BODY }
        public static int Main() {
            if(Change(unchecked((int)0x89abcdef),0)!=unchecked((int)0x89abcd01) || !(observed is true)) return 1;
            return Change(0x12345678,1)==0x12345600 && observed is false ? 0 : 2;
        }
    }'''.replace('BODY',result['source']))
    for changed in (body.replace('2001453a','20013a'),body.replace('3a0004 41','3a0004 20031a 41'),
                    body.replace('200341046a1009','200341086a1009')):
        with pytest.raises(ValueError):
            generate(changed)


def test_box_uint64_over_an_enum_word_keeps_both_lanes(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    mode=dict(identity='17:3',type='Mode',storage='enum',typeDefinitionIndex=3,enumUnderlying='int')
    wide=dict(identity='ulong',type='ulong',storage='ulong')
    result=dict(identity='object',storage='reference',type='object')
    body='01017f 230041106b22032400 20032000360208 20032001370308 41e400280200200341086a1009 200341106a24000b'
    def generate(code,enum):
        return lower(bytes.fromhex(code),{},[dict(mode,name='before'),dict(wide,name='bits')],result,
                     static=True,object_abi=True,static_fields=lambda _:None,
                     runtime_check=lambda key:dict(kind='box',sourceHelper=HELPER) if key==('direct',9,0) else None,
                     resolve_usage=lambda _:dict(kind='type-info',type=dict(name='ulong',typeDefinitionIndex=4)),
                     value_descriptor=lambda ti:{3:enum,4:wide}[ti])
    lifted=generate(body,mode)
    assert any(op['kind']=='boxed-frame-words' and op['bytes']==8 for op in lifted['stateIR']['operations'])
    assert 'uint greaSlot12' in lifted['source'] and 'Int32BitsToSingle' not in lifted['source']
    run_managed(tmp_path,'''enum Mode { Default=-1 } class Probe {
        static object Box(Mode before,ulong bits) { BODY }
        public static int Main() {
            foreach(var bits in new ulong[] {0,1,0xffffffff,0xffb123457fc01234UL,ulong.MaxValue})
                if(!(Box(Mode.Default,bits) is ulong value) || bits!=value) return 1;
            return 0;
        }
    }'''.replace('BODY',lifted['source']))
    for code,enum in ((body.replace('370308','3e0208'),mode),(body,dict(mode,enumUnderlying='short'))):
        with pytest.raises(ValueError):
            generate(code,enum)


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


def test_merge_of_one_field_address_from_every_path_is_that_field():
    # if (n) { ...; p = &this.Count } else { ...; p = &this.Count }  *p = 7   (LLVM sinks the shared store)
    def lift(second):
        body='01017f'+'2001'+'0440'+'2000410c6a2102'+'05'+'2000'+second+'6a2102'+'0b'+'2002'+'4107'+'360200'+'0b'
        return _lower(bytes.fromhex(body),{12:field('int','int','Count','int'),16:field('int','int','Limit','int')},
                      [dict(INT,name='n')],VOID,object_abi=True,general=True,owner_type='Probe',owner_index=1,diagnostic=True,partial=True)
    r=lift('410c')
    assert not r['blockers'] and r['source'].rstrip().endswith('this.@Count = unchecked((int)(7));')
    assert any(e['kind']=='same-address-merge' and e['offset']==12 for e in r['stateIR']['operations'])
    r=lift('4110')   # different fields on the two paths stay unproved
    assert r['blockers'][0]['reason']=='Object IR symbolic local crosses an unproved merge'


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


def test_exact_class_select_uses_the_guarded_object_and_registered_class():
    base = dict(name='value', identity='18:8', storage='reference', type='Example.Base', typeDefinitionIndex=8)
    leaf = dict(identity='18:12', storage='reference', type='Example.Leaf', typeDefinitionIndex=12)
    body = '01017f 41e4002802002100 41002103 0240 2001450d00 2001410020012802002000461b2103 0b20030b'
    def run(code, value_type=False):
        return lower(bytes.fromhex(code), {}, [base], leaf, object_abi=True, force_definition_webs=True,
                     resolve_usage=lambda _: dict(kind='type-info',type=dict(name=leaf['type'],typeDefinitionIndex=12)),
                     static_fields=lambda _: None, allocation_facts=lambda _: dict(valueType=value_type))
    result = run(body)
    assert result['source'].index('object.ReferenceEquals(@value, null)') < result['source'].index('.GetType() == typeof(Example.Leaf)')
    operation, = [op for op in result['stateIR']['operations'] if op['kind']=='exact-class-select']
    assert operation['headerOffset']==0 and operation['typeDefinitionIndex']==12
    for mutation in (body.replace('41002001280200','41002000280200'),body.replace('2001450d00','20011a0101')):
        with pytest.raises(ValueError):
            run(mutation)
    with pytest.raises(ValueError, match='registered reference type'):
        run(body, True)


def test_value_constructor_writes_only_its_registered_aligned_local():
    value = dict(identity='17:7', storage='struct', type='Example.Instant', typeDefinitionIndex=7, opaqueI64=51)
    cell = dict(identity=value['identity'], storage='managed-i64', type=value['type'], typeDefinitionIndex=7)
    target = dict(metadataMethodIndex=18, name='.ctor', owner=value['type'], static=False, constructor=True,
                  receiverTypeIndex=7, receiverIdentity=value['identity'], parameters=[INT], result=VOID, evidence={})
    body = '01017f 230041106b22022400 200241086a410741001006 200241106a24000b'
    def run(code, slot):
        return lower(bytes.fromhex(code), {}, [], VOID, object_abi=True, calls={('direct',6,0):target},
                     value_descriptor=lambda _: value, frame_plan=[(slot, dict(size=8,alignment=8,fields={0:cell}))])
    result = run(body,8)
    assert 'greaSlot8 = new Example.Instant(unchecked((int)(7)));' in result['source']
    op, = [v for v in result['stateIR']['operations'] if v['kind']=='frame-value-constructor']
    assert (op['metadataMethodIndex'],op['payloadField'])==(18,51)
    with pytest.raises(ValueError, match='matching private frame slot'):
        run(body,0)
    with pytest.raises(ValueError, match='aligned frame storage'):
        run(body.replace('41086a','41046a'),4)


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


def test_scalar_record_frame_receiver_preserves_mutation_and_raw_bits(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    payload = dict(identity='long', storage='long', type='long', target='Bits')
    value = dict(identity='17:7', storage='struct', type='Scalar', typeDefinitionIndex=7,
                 scalarAbiField=payload, scalarFrameBytes=8)
    target = dict(metadataMethodIndex=18, name='Bump', owner='Scalar', static=False,
                  receiverTypeIndex=7, receiverIdentity=value['identity'], parameters=[], result=VOID, evidence={})
    options = dict(static=True, object_abi=True, calls={('direct',6,0): target}, value_descriptor=lambda ti: value)
    body = ('01017f 230041106b22022400 20022000370308 200241086a41001006 '
            '20022903082100 200241106a2400 20000f0b')
    operand = dict(payload, name='number')
    def recover(blob, **extra):
        return lower(bytes.fromhex(blob), {}, [operand], payload, **options, **extra)
    hints = []
    recover(body, diagnostic=True, frame_hints=hints)
    assert hints and hints[0][0] == 8 and hints[0][1]['fields'][0]['scalarAbiField'] == payload
    code = recover(body, frame_plan=hints)['source']
    run_managed(tmp_path, '''struct Scalar { public long Bits; public void Bump() { Bits=unchecked(Bits+1); } }
        class Probe { static long Run(long number) { BODY }
        public static int Main() { return Run(-3)==-2 && Run(long.MaxValue)==long.MinValue ? 0 : 1; } }'''.replace('BODY',code))
    with pytest.raises(ValueError):
        recover(body.replace('20022000370308',''), frame_plan=hints)
    with pytest.raises(ValueError):
        recover(body.replace('2002290308','2002290304'), frame_plan=hints)


def test_folded_base_call_only_initializes_the_immediate_parent_on_this():
    target = dict(metadataMethodIndex=43, name='.ctor', owner='Unrelated', static=False, constructor=True,
                  receiverTypeIndex=3, receiverIdentity='18:3', parameters=[], result=VOID, evidence=dict(slot=40))
    parent = dict(metadataMethodIndex=18, receiverTypeIndex=2, evidence=dict(slot=17))
    options = dict(object_abi=True, constructor_kind='.ctor', base_constructor_of=2, owner_index=1)
    body = bytes.fromhex('00 2000 4100 1006 2000 4107 360208 0b')
    def recover(registered, **overrides):
        return lower(body, {8:dict(INT,target='Count')}, [], VOID, calls={('direct',6,0): dict(target, foldedBaseConstructor=registered)},
                     **{**options, **overrides})
    result = recover(parent)
    evidence, = [op for op in result['stateIR']['operations'] if op['kind']=='implicit-base-constructor']
    assert evidence['foldedCall']['slot']==40 and evidence['originalBase']['slot']==17
    assert result['dependenciesNotClaimedRestored']==[18]
    for wrong in (None, dict(parent, receiverTypeIndex=4)):
        with pytest.raises(ValueError):
            recover(wrong)
    with pytest.raises(ValueError):
        recover(parent, constructor_kind=None)
