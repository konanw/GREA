"""Check native overload identity and cross-owner field storage through emitted C#."""
import pytest
from grea.recovery.code.wasm.owner_lowering import bind_method_group, exact_delegate_overload
from grea.recovery.code.wasm.wasm_instance_fields import internal_signature
from grea.recovery.code.wasm.wasm_receiver_bodies import collect, insert
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_erased_receiver import run_managed


VOID=dict(typeKind=1,name='void')
INT=dict(typeKind=8,name='int')
TEXT=dict(typeKind=14,name='string')
INTEGER=dict(identity='int',type='int',storage='int')
FIELD=dict(typeIndex=1,owner='Holder',assembly='Shop',metadataFieldIndex=41,registeredTypeIndex=7,offset=12,
           visibility=1,sourceName='value',target='value',type='int',member='GreaInstanceField41')


def test_inherited_nonzero_getter_replaces_only_a_truth_consumed_field(tmp_path):
    from grea.recovery.code.wasm.wasm_inlined_effects import nonzero_field_load

    load_field = (0x28,2,24)
    getter = [(0x20,0),load_field,(0x41,0),(0x47,),(0x0f,),(0x0b,)]
    assert nonzero_field_load(getter) == load_field
    assert nonzero_field_load(getter[:2]+[(0x45,),(0x45,),(0x0b,)]) == load_field
    for body in (getter[:2]+[(0x41,1)]+getter[3:], [(0x10,4)]+getter, getter[:2]+[(0x0f,)]+getter[2:]):
        assert nonzero_field_load(body) is None
    target = dict(metadataMethodIndex=29, name='get_HasData', propertyName='HasData', propertyKind='get',
                  nodes=getter[1:4], result=dict(storage='bool',identity='bool',type='bool'),
                  predicateLoad=load_field, receiverTypeIndex=2, evidence={})
    item = dict(name='item', identity='18:3', type='Item', storage='reference', typeDefinitionIndex=3)
    options = dict(static=True, object_abi=True, reference_layout=lambda ti, owner=None: {},
                   inlined_methods=lambda ti, first: [target] if ti==3 and first==load_field else [],
                   receiver_compatible=lambda actual, declaring: (actual,declaring)==(3,2))
    def body(tail, **extra):
        return lower(bytes.fromhex('002000280218'+tail),{},[item],INTEGER,**(options|extra))

    check=body('044041010f0b41000b')
    operation,=[op for op in check['stateIR']['operations'] if op['kind']=='inlined-nonzero-field-getter']
    assert (operation['offset'],operation['consumer'],operation['metadataMethodIndex'])==(24,4,29)
    inverted=body('450b')
    run_managed(tmp_path,'''class Base {
        readonly int count;
        protected Base(int n){count=n;}
        public bool HasData { get { return count!=0; } }
    }
    class Item : Base { public Item(int n) : base(n) {} }
    class Probe {
        static int Check(Item item){CHECK}
        static int Empty(Item item){EMPTY}
        public static int Main(){
            foreach(int n in new[]{int.MinValue,-1,0,7})
                if(Check(new Item(n))!=(n!=0?1:0) || Empty(new Item(n))!=(n==0?1:0)) return 1;
            try{Check(null);return 2;}catch(System.NullReferenceException){return 0;}
        }
    }'''.replace('CHECK',check['source']).replace('EMPTY',inverted['source']))
    for tail in ('0b','41016a0b'):
        with pytest.raises(ValueError):
            body(tail)
    with pytest.raises(ValueError):
        body('450b',inlined_methods=lambda *_:[target,dict(target,metadataMethodIndex=87)])


def test_overload_preserves_delegate_invocation_identity_and_removal(tmp_path):
    methods=[dict(index=i,name='Handle',declaringType=0,parameterCount=arity,flags=1,genericContainerIndex=-1)
             for i,arity in enumerate((1,2))]
    owner=dict(methodStart=0,methodCount=2,flags=1,genericContainerIndex=-1)
    md=dict(methods=methods,types=[owner])
    by_index={0:[VOID,TEXT],1:[VOID,TEXT,INT],2:[VOID,TEXT],3:[VOID,TEXT,INT]}
    def bind(index,arity):
        invoke=dict(index=index+2,parameterCount=arity)
        return bind_method_group(md,0,index,lambda _: 'Probe',lambda _:None,lambda *_:True,
            select_overload=lambda m,n:exact_delegate_overload(m,n,invoke,9,0,lambda i,a:by_index[i],()))
    one,two=bind(0,1),bind(1,2)
    assert one['overloadBinding']['overloads']==two['overloadBinding']['overloads']==[0,1]
    assert one['overloadBinding']['invokeMethodIndex']==2 and two['overloadBinding']['invokeMethodIndex']==3
    code='''using System;
public class Probe {
    public int Hits;
    private void Handle(string s) { Hits += s.Length; }
    private void Handle(string s, int count) { Hits += count; }
    Action<string> One() { return new Action<string>(this.@FIRST); }
    Action<string,int> Two() { return new Action<string,int>(this.@SECOND); }
    public static int Main() {
        var p=new Probe(); var one=p.One(); var two=p.Two(); one("abc"); two("x", 7);
        one-=p.One(); two-=p.Two();
        return p.Hits==10 && one==null && two==null ? 0 : 1;
    }
}'''
    run_managed(tmp_path,code.replace('FIRST',one['name']).replace('SECOND',two['name']))


def test_exact_instance_delegate_hides_inherited_candidates(tmp_path):
    methods = [dict(index=i, name='Handle', declaringType=i, parameterCount=1,
                    flags=4, genericContainerIndex=-1) for i in range(2)]
    types = [dict(methodStart=i, methodCount=1, flags=0, genericContainerIndex=-1) for i in range(2)]
    invoke = dict(index=2, parameterCount=1)

    def bind(receiver, args=INT):
        signatures = [[VOID, INT], [VOID, args], [VOID, INT]]
        return bind_method_group(dict(methods=methods, types=types), 1, 1, lambda _: 'Derived',
            lambda i: 0 if i == 1 else None, lambda *_: True,
            select_overload=lambda method, named: exact_delegate_overload(
                method, named, invoke, 3, receiver, lambda i, _: signatures[i], ()))

    group = bind(1)
    assert group['overloadBinding']['overloads'] == [1]
    assert group['overloadBinding']['shadowedBaseMethods'] == [0]
    run_managed(tmp_path, '''using System;
class Base { protected int Hits; protected void Handle(int n) { Hits += 100; } }
class Derived : Base {
    private new void Handle(int n) { Hits += n; }
    Action<int> Bind() { return new Action<int>(this.@METHOD); }
    public static int Main() {
        var d = new Derived(); var action = d.Bind(); action(3); action -= d.Bind();
        return d.Hits == 3 && action == null ? 0 : 1;
    }
}'''.replace('METHOD', group['name']))
    with pytest.raises(ValueError, match='method group overloaded'):
        bind(0)
    with pytest.raises(ValueError, match='method group overloaded'):
        bind(1, TEXT)


@pytest.mark.parametrize('variation',['return','arity','ambiguous','hidden','generic','receiver','byref','conversion'])
def test_overload_requires_the_same_closed_source_signature(variation):
    wanted=dict(index=1,parameterCount=1,flags=1,declaringType=4,genericContainerIndex=-1)
    other=dict(wanted,index=2)
    signatures={1:[VOID,INT],2:[VOID,TEXT],3:[VOID,INT]}
    invoke=dict(index=3,parameterCount=1)
    receiver=4
    if variation=='return':signatures[3][0]=INT
    if variation=='arity':invoke['parameterCount']=2
    if variation=='ambiguous':signatures[2]=[TEXT,INT]
    if variation=='hidden':other['declaringType']=5
    if variation=='generic':other['genericContainerIndex']=0
    if variation=='receiver':receiver=6
    if variation=='byref':signatures[1][1]=dict(INT,byRef=True)
    if variation=='conversion':signatures[3][1]=dict(typeKind=5,name='byte')
    assert exact_delegate_overload(wanted,[wanted,other],invoke,7,receiver,lambda i,a: signatures[i],()) is None


def test_field_access_read_write_ref_alias_and_receiver_identity(tmp_path):
    ref=dict(identity='18:2',type='Derived',storage='reference',typeDefinitionIndex=2,name='item')
    desc=dict(INTEGER,fieldAccessor=FIELD)
    options=dict(object_abi=True,static=True,owner_index=3,instance_field=lambda ti,at:desc if (ti,at)==(2,12) else None)
    # The same derived instance is written then read at the registered base-field offset.
    lifted=lower(bytes.fromhex('002000410736020c200028020c0b'),{},[ref],INTEGER,**options)
    assert [op['store'] for op in lifted['stateIR']['operations'] if op['kind']=='source-instance-field-access']==[True,False]
    owners=collect([lifted,lifted]);assert owners=={1:{('field',41):FIELD}}
    source='public class Holder {\n    private int value;\n    public int Original() { return value; }\n}\n'
    holder=insert(source,'Holder',owners[1])
    assert insert(holder,'Holder',owners[1])==holder
    program=holder+'''public class Derived : Holder { public int value=99; }
class Probe {
    static int Round(Derived item) { BODY }
    public static int Main() {
        var d=new Derived(); if(Round(d)!=7 || d.Original()!=7 || d.value!=99) return 1;
        ref int cell=ref d.GreaInstanceField41; cell=31;
        try { Round(null); return 2; } catch (System.NullReferenceException) {}
        return d.Original()==31 && d.value==99 ? 0 : 3;
    }
}'''
    run_managed(tmp_path,program.replace('BODY',lifted['source']))
    # a byte-wide read of the int field observes its low byte
    assert 'unchecked((byte)(' in lower(bytes.fromhex('0020002d000c0b'),{},[ref],INTEGER,**options)['source']
    with pytest.raises(ValueError,match='width or alignment'):
        lower(bytes.fromhex('00200041013a000c0b'),{},[ref],VOID,**options)
    with pytest.raises(ValueError,match='declara'):
        insert(source.replace('private int value','private bool value'),'Holder',owners[1])
    with pytest.raises(ValueError,match='collides'):
        insert(source.replace('private int value','private int GreaInstanceField41; private int value'),'Holder',owners[1])


def test_field_signature_checks_all_generic_arguments_and_nested_visibility():
    types=[dict(flags=1,declaringIl2CppTypeIndex=-1),dict(flags=0,declaringIl2CppTypeIndex=-1),
           dict(flags=2,declaringIl2CppTypeIndex=6),dict(flags=3,declaringIl2CppTypeIndex=6)]
    td=lambda i:dict(typeKind=18,typeDefinitionIndex=i,name='N.Type'+str(i))
    generic=lambda i:dict(typeKind=21,definition=td(0),arguments=[td(i)])
    eligible=lambda x,a:internal_signature(x,a,types,lambda _: 'same',{6:1})
    assert eligible(generic(2),'same') and not eligible(generic(2),'foreign') and not eligible(generic(3),'same')
    assert not eligible(dict(TEXT,byRef=True),'same')
    assert not internal_signature(generic(2),'same',types,lambda _: 'same',{6:1},public=True)
    assert internal_signature(generic(0),'same',types,lambda _: 'same',{6:1},public=True)


def test_narrow_registered_field_uses_wasm_signedness_at_full_width(tmp_path):
    receiver=dict(name='item',identity='18:2',type='Input',storage='reference',typeDefinitionIndex=2)
    fields=[]
    functions=[]
    calls=[]
    cases=[('short',0x2f,1,'short.MinValue',32768),('ushort',0x2e,1,'ushort.MaxValue',-1),
           ('char',0x2e,1,'(char)0xffff',-1),('sbyte',0x2d,0,'-128',128),('byte',0x2c,0,'255',-1)]
    for i,(kind,op,align,initial,expected) in enumerate(cases):
        name=f'Value{i}'
        member=dict(type=kind,storage=kind,identity=kind,target=name,metadataFieldIndex=10+i)
        def emit(code, field=member):
            return lower(bytes([0,0x20,0,*code,0x0b]),{},[receiver],INTEGER,static=True,object_abi=True,
                         owner_index=3,reference_layout=lambda owner:{12:field} if owner==2 else None)
        lifted=emit((op,align,12))
        proof,=[a for a in lifted['stateIR']['operations'] if a['kind']=='extending-field-read']
        assert proof['metadataFieldIndex']==10+i and proof['stored']==kind
        fields.append(f'public {kind} {name}={initial};')
        functions.append('static int Read'+str(i)+'(Input item) { '+lifted['source']+' }')
        calls.append(f'Read{i}(item)!={expected}')
        with pytest.raises(ValueError):
            emit((op,1-align,12))
        with pytest.raises(ValueError):
            emit((op,align,13))
    run_managed(tmp_path,'class Input {'+' '.join(fields)+'} class Run {'+' '.join(functions)
                +' static int Main() { var item=new Input(); return '+' || '.join(calls)+' ? 1 : 0; }}')


def test_cross_assembly_load_uses_value_getter_on_the_original_private_field(tmp_path):
    getter=dict(FIELD,member='GreaReadField41',valueGetter=True)
    ref=dict(identity='18:2',type='Derived',storage='reference',typeDefinitionIndex=2,name='item')
    options=dict(object_abi=True,static=True,owner_index=3,
                 instance_field=lambda ti,at:dict(INTEGER,fieldAccessor=getter) if (ti,at)==(2,12) else None)
    read=lower(bytes.fromhex('00200028020c0b'),{},[ref],INTEGER,**options)
    fields=collect([read,dict(requiredFieldAccessors=[FIELD])])
    assert fields[1]=={('field-read',41):getter,('field',41):FIELD}
    source='public class Holder {\n    private int value;\n    public Holder(int n) { value=n; }\n}\n'
    library=insert(source,'Holder',fields[1])
    assert insert(library,'Holder',fields[1])==library and 'public ref' not in library
    library+='public class Derived : Holder { public int value=99; public Derived(int n):base(n) {} }'
    run_managed(tmp_path,'''class Probe {
        static int Read(Derived item) { BODY }
        public static int Main() {
            var d=new Derived(-71); if(Read(d)!=-71 || d.value!=99) return 1;
            try { Read(null); return 2; } catch (System.NullReferenceException) { return 0; }
        }
    }'''.replace('BODY',read['source']),library_source=library)
    with pytest.raises(ValueError):
        lower(bytes.fromhex('002000410736020c0b'),{},[ref],dict(identity='void',storage='void',type='void'),**options)


def test_cross_assembly_direct_store_pairs_a_setter_with_the_original_getter(tmp_path):
    getter=dict(FIELD,member='GreaReadField41',valueGetter=True)
    setter=dict(FIELD,member='GreaWriteField41',valueSetter=True)
    receiver=dict(identity='18:2',type='Derived',storage='reference',typeDefinitionIndex=2,name='item')
    storage=dict(INTEGER,fieldAccessor=getter,fieldValueSetter=setter)
    options=dict(object_abi=True,static=True,instance_field=lambda ti,at:storage if (ti,at)==(2,12) else None)
    code=bytes.fromhex('002000410736020c200028020c0b')
    result=lower(code,{},[receiver],INTEGER,**options)
    owners=collect([result])
    assert set(owners[1])=={('field-read',41),('field-write',41)}
    source='public class Holder {\n    private int value;\n    public int Value => value;\n}\n'
    library=insert(source,'Holder',owners[1])
    assert insert(library,'Holder',owners[1])==library and 'public ref' not in library
    library+='public class Derived : Holder { public int value=21; }'
    run_managed(tmp_path,'''class Probe {
        static int Write(Derived item) { BODY }
        public static int Main() {
            var d=new Derived(); if (Write(d)!=7 || d.Value!=7 || d.value!=21) return 1;
            try { Write(null); return 2; } catch (System.NullReferenceException) { return 0; }
        }
    }'''.replace('BODY',result['source']),library_source=library)
    with pytest.raises(ValueError):
        insert(source.replace('private int value;', 'private readonly int value;'),'Holder',owners[1])
    storage.pop('fieldValueSetter')
    with pytest.raises(ValueError):
        lower(code,{},[receiver],INTEGER,**options)


def test_private_buffer_loads_keep_the_array_reference_and_two_scalar_fields(tmp_path):
    from recovery.code.wasm.test_enumerator_loops import encode

    owner = 'PrivateBuffer'
    buffer = dict(identity='18:1',type=owner,storage='reference',typeDefinitionIndex=1,name='buffer')
    array = dict(identity='byte[]',type='byte[]',storage='reference')
    members = {}
    for index, (offset, name, desc) in enumerate(((8,'bytes',array),(12,'used',INTEGER),(16,'capacity',INTEGER)),40):
        proof = dict(FIELD,metadataFieldIndex=index,typeIndex=1,owner=owner,offset=offset,target=name,sourceName=name,
                     type=desc['type'],member='GreaReadField'+str(index),valueGetter=True)
        members[offset] = dict(desc,fieldAccessor=proof)
    call = dict(metadataMethodIndex=60,name='Check',owner='Probe',static=True,
                parameters=[array,INTEGER,INTEGER],result=INTEGER,evidence={})
    options = dict(object_abi=True,static=True,instance_field=lambda ti,at:members.get(at) if ti==1 else None,
                   calls={('direct',7,0):call})
    reads = [row for at in (8,12,16) for row in [(0x20,0),(0x28,2,at)]]
    tail = [(0x41,0),(0x10,7),(0x0b,)]
    fragment = lower(encode(reads+tail,1),{},[buffer],INTEGER,**options)
    exact = collect([fragment])
    assert set(exact[1])=={('field-read',i) for i in (40,41,42)}
    library = insert('''public class PrivateBuffer {
    private byte[] bytes = { 7, 9, 11 };
    private int used = 2;
    private int capacity = 3;
    public byte[] Original => bytes;
}''',owner,exact[1])
    run_managed(tmp_path,'''class Probe {
    static byte[] expected;
    static int Check(byte[] bytes, int used, int capacity)
        => object.ReferenceEquals(bytes, expected) && used == 2 && capacity == 3 ? bytes[used-1] : 0;
    static int Read(PrivateBuffer buffer) { BODY }
    public static int Main()
    {
        var buffer = new PrivateBuffer();
        expected = buffer.Original;
        return Read(buffer) == 9 ? 0 : 1;
    }
}'''.replace('BODY',fragment['source']),library_source=library)
    reads[3] = (0x2d,0,12)   # the low byte of `used`
    assert 'unchecked((byte)(' in lower(encode(reads+tail,1),{},[buffer],INTEGER,**options)['source']
    reads[3] = (0x29,3,12)   # wider than the field
    with pytest.raises(ValueError):
        lower(encode(reads+tail,1),{},[buffer],INTEGER,**options)


def private_chain_body(*, mixed_receiver=False, escaping_alias=False):
    from grea.recovery.code.wasm.wasm_instance_fields import scalar_read_chain
    from recovery.code.wasm.test_enumerator_loops import encode

    def reference(i,name):
        return dict(identity='18:'+str(i),storage='reference',type=name,typeDefinitionIndex=i)

    envelope=reference(10,'ChainEnvelope')
    context=reference(11,'ChainContext')
    timer=reference(12,'ChainTimer')
    column=reference(13,'ChainColumn')
    fields={(12,16):dict(column,declaringTypeIndex=12,metadataFieldIndex=52),
            (12,12):dict(column,declaringTypeIndex=12,metadataFieldIndex=53),
            (13,16):dict(INTEGER,declaringTypeIndex=13,metadataFieldIndex=54)}
    native=[(0x20,0),(0x28,2,16),(0x28,2,16),(0x20,0),(0x28,2,12),(0x28,2,16),(0x6a,)]
    chain=scalar_read_chain(native,12,lambda ti,at:fields.get((ti,at)))
    assert [(e['receiverTypeIndex'],e['offset'],e['type']) for e in chain]==[
        (12,16,'ChainColumn'),(13,16,'int'),(12,12,'ChainColumn'),(13,16,'int')]
    assert scalar_read_chain(native,11,lambda ti,at:fields.get((ti,at))) is None
    root=dict(FIELD,metadataFieldIndex=40,typeIndex=10,owner='ChainEnvelope',offset=16,sourceName='context',
              target='context',type='ChainContext',valueGetter=True,member='GreaReadField40')
    method=dict(metadataMethodIndex=60,name='CountAll',receiverTypeIndex=12,type='int',fieldReads=chain,source={})
    projection=dict(FIELD,metadataFieldIndex=41,typeIndex=11,owner='ChainContext',offset=108,
                    sourceName='timer',target='timer',type=timer['type'],visibility=3,valueGetter=True,
                    readMethod=method,member='GreaReadField41Method60')
    candidate=dict(INTEGER,nativeBody=native,fieldAccessor=projection)
    code=[(0x20,0),(0x28,2,16),(0x28,2,108),(0x21,2),
          (0x20,2),*native[1:3],(0x20,0 if mixed_receiver else 2),*native[4:]]
    if escaping_alias:
        code.extend([(0x20,2),(0x1a,)])
    raw=encode(code+[(0x0b,)],1)
    return lower(raw,{},[dict(envelope,name='input')],INTEGER,object_abi=True,static=True,force_definition_webs=True,
                 instance_field=lambda ti,at:dict(context,fieldAccessor=root) if (ti,at)==(10,16) else None,
                 instance_field_methods=lambda ti,at:[candidate] if (ti,at)==(11,108) else ())


def private_chain_fixture(entry):
    body=private_chain_body()
    assert body['dependenciesNotClaimedRestored']==[60]
    proof,=[e for e in body['stateIR']['operations'] if e['kind']=='source-instance-field-method']
    assert (proof['receiverTypeIndex'],proof['offset'])==(11,108)
    owners=collect([body])
    core="""
public sealed class ChainEnvelope {
    private ChainContext context;
    public ChainEnvelope(int a, int b, int path) {
        if (path != 1) context = new ChainContext(a,b,path);
    }
}
public sealed class ChainContext {
    internal ChainTimer timer;
    public ChainContext(int a, int b, int path) {
        if (path != 2) timer = new ChainTimer(a,b);
    }
}
internal sealed class ChainTimer {
    private ChainColumn first, second;
    internal ChainTimer(int a, int b) { first = new ChainColumn(a); second = new ChainColumn(b); }
    public int CountAll() => unchecked(first.Count + second.Count);
}
internal sealed class ChainColumn {
    private int count;
    internal ChainColumn(int value) { count = value; }
    internal int Count => count;
}
"""
    for idx,name in ((10,'ChainEnvelope'),(11,'ChainContext')):
        core=insert(core,name,owners[idx])
        assert insert(core,name,owners[idx])==core
    runtime="""
class PrivateChainFixture
{
    static int Run(ChainEnvelope input) { BODY }
    public static int ENTRY()
    {
        if (Run(new ChainEnvelope(3,9,0)) != 12) return 1;
        if (Run(new ChainEnvelope(int.MaxValue,1,0)) != int.MinValue) return 2;
        try { Run(new ChainEnvelope(1,2,1)); return 3; }
        catch (System.NullReferenceException) {}
        try { Run(new ChainEnvelope(1,2,2)); return 4; }
        catch (System.NullReferenceException) { return 0; }
    }
}
"""
    return runtime.replace('BODY',body['source']).replace('ENTRY',entry),core


def test_private_field_chain_reuses_exact_typed_receiver_inside_its_assembly(tmp_path):
    runtime,core=private_chain_fixture('Main')
    run_managed(tmp_path,runtime,library_source=core)
    for options in (dict(mixed_receiver=True),dict(escaping_alias=True)):
        with pytest.raises(ValueError,match='field receiver lacks proved layout'):
            private_chain_body(**options)


def test_direct_by_value_field_write_keeps_the_callers_struct_copy(tmp_path):
    cell=dict(INTEGER,target='Number')
    arg=dict(identity='17:1',type='Record',storage='struct',typeDefinitionIndex=1,
             components={0:cell,4:dict(cell,target='Other')},name='record')
    body=bytes.fromhex('002000410736020020002802000b')
    options=dict(static=True,object_abi=True)
    result=lower(body,{},[arg],INTEGER,**options)
    assert any(op['kind']=='by-value-parameter-field-write' for op in result['stateIR']['operations'])
    run_managed(tmp_path,'''public struct Record { public int Number,Other; }
class Probe {
    static int Change(Record record) { BODY }
    public static int Main() { var r=new Record {Number=3}; return Change(r)==7 && r.Number==3 ? 0 : 1; }
}'''.replace('BODY',result['source']))
    with pytest.raises(ValueError):
        lower(body,{},[dict(arg,components={**arg['components'],0:dict(cell,sourceFieldReadonly=True)})],INTEGER,**options)
    alias=bytes.fromhex('01017f200021022002410736020020002802000b')
    with pytest.raises(ValueError):
        lower(alias,{},[arg],INTEGER,**options)


def by_value_member_location(*, offset=8, member_changes=None, formal_type=INTEGER, size=16):
    cell = dict(INTEGER, target='Count', offset=8, declaringTypeIndex=1,
                sourceFieldVisibility=6, metadataFieldIndex=10)
    cell.update(member_changes or {})
    argument = dict(identity='17:1', storage='struct', type='Record', typeDefinitionIndex=1,
                    name='record', components={8: cell})
    target = dict(metadataMethodIndex=3, name='Update', owner='Probe', static=True, result=INTEGER,
                  parameters=[dict(formal_type, byRef='ref')], evidence={})
    code = bytes.fromhex('00200041') + bytes([offset]) + bytes.fromhex('6a410010030b')
    return lower(code, {}, [argument], INTEGER, object_abi=True, static=True,
                 calls={('direct', 3, 0): target}, value_layout=lambda ti: {8: cell} if ti == 1 else None,
                 value_copy_parameter=lambda p: dict(p, frameValueBytes=size))


def test_pass_address_of_original_member_in_by_value_copy(tmp_path):
    result = by_value_member_location()
    proof, = [op for op in result['stateIR']['operations'] if op['kind'] == 'value-parameter-member-address']
    assert (proof['metadataFieldIndex'], proof['offset'], proof['bytes']) == (10, 8, 4)
    run_managed(tmp_path, '''
public struct Record { public long Head; public int Count, Tail; }
class Probe {
    static int Update(ref int cell) { return ++cell; }
    static int Change(Record record) { BODY }
    public static int Main() { var record = new Record { Count = 7 };
        return Change(record) == 8 && record.Count == 7 ? 0 : 1; }
}'''.replace('BODY', result['source']))


@pytest.mark.parametrize('options', [
    {'offset': 9}, {'size': 10}, {'member_changes': {'sourceFieldReadonly': True}},
    {'member_changes': {'sourceExplicitLayout': True}},
    {'formal_type': dict(identity='uint', storage='uint', type='uint')},
])
def test_unproved_aggregate_member_location_is_rejected(options):
    with pytest.raises(ValueError):
        by_value_member_location(**options)


def test_boolean_scaled_value_parameter_selects_exactly_one_writable_field(tmp_path):
    a=dict(INTEGER,target='A')
    b=dict(INTEGER,target='B')
    body='00 20002001454102746a2002360200 200028020041e4006c20002802046a0b'
    def generate(code,second=b):
        record=dict(identity='17:5',storage='struct',type='Pair',typeDefinitionIndex=5,name='p',components={0:a,4:second})
        return lower(bytes.fromhex(code),{},[record,dict(INTEGER,name='dir'),dict(INTEGER,name='value')],
                     INTEGER,static=True,object_abi=True)
    result=generate(body)
    assert any(op['kind']=='boolean-indexed-parameter-store' and op['offsets']==[0,4] for op in result['stateIR']['operations'])
    run_managed(tmp_path,'''struct Pair { public int A,B; } class Probe {
        static int Change(Pair p,int dir,int value) { BODY }
        public static int Main() {
            var pair=new Pair {A=2,B=5};
            return Change(pair,0,7)==207 && Change(pair,9,7)==705 && pair.A==2 && pair.B==5 ? 0 : 1;
        }
    }'''.replace('BODY',result['source']))
    for code,second in ((body.replace('20014541','200141'),b),(body.replace('410274','410374'),b),
                        (body,dict(b,sourceFieldReadonly=True)),(body,dict(b,identity='uint',type='uint'))):
        with pytest.raises(ValueError):
            generate(code,second)


def test_private_record_and_readonly_array_keep_original_storage(tmp_path):
    receiver=dict(name='item',identity='18:2',type='Derived',storage='reference',typeDefinitionIndex=2)
    values=dict(FIELD,readonly=True,type='int[]')
    array=dict(type='int[]',identity='29:1',storage='reference',fieldAccessor=values)
    pair=dict(FIELD,metadataFieldIndex=42,member='GreaInstanceField42',target='pair',sourceName='pair',offset=16,type='Pair')
    members={12:array}
    for n,name in enumerate(('X','Y')):
        component=dict(target=name,metadataFieldIndex=51+n,offset=4*n,readonly=False)
        members[16+4*n]=dict(INTEGER,fieldAccessor=pair,accessorComponent=component)
    def recover(body,result=INTEGER):
        return lower(bytes.fromhex(body),{},[receiver],result,static=True,object_abi=True,owner_index=3,
                     instance_field=lambda ti,at:members.get(at) if ti==2 else None,
                     array_element=lambda name:INTEGER if name=='int[]' else None)
    # Mutate the array element, then change only the second lane of a private struct.
    array_body=recover('00200028020c410b360210200028020c2802100b')
    pair_body=recover('002000410d36021420002802100b')
    owners=collect([array_body,pair_body])
    source='''public struct Pair { public int X,Y; }
public class Holder {
    private readonly int[] value=new int[]{3};
    private Pair pair=new Pair{X=7,Y=8};
    public bool Verify() { return value[0]==11 && pair.X==7 && pair.Y==13; }
}
'''
    holder=insert(source,'Holder',owners[1])
    assert 'internal ref readonly int[] GreaInstanceField41' in holder
    assert 'internal ref Pair GreaInstanceField42' in holder
    code=holder+'''public class Derived : Holder {}
class Probe {
    static int Array(Derived item) { ARRAY }
    static int Lane(Derived item) { LANE }
    public static int Main() {
        var d=new Derived(); return Array(d)==11 && Lane(d)==7 && d.Verify() ? 0 : 1;
    }
}'''
    run_managed(tmp_path,code.replace('ARRAY',array_body['source']).replace('LANE',pair_body['source']))
    with pytest.raises(ValueError):
        recover('002000410036020c41000b')
    with pytest.raises(ValueError,match='declaration'):
        insert(source.replace('readonly int[]','int[]'),'Holder',owners[1])
    members[20]=dict(members[20],accessorComponent=dict(members[20]['accessorComponent'],readonly=True))
    with pytest.raises(ValueError):
        recover('002000410d36021441000b')


def test_struct_property_reads_and_writes_use_the_verified_accessor_for_each_operation(tmp_path):
    real=dict(identity='float',type='float',storage='float')
    record=dict(type='Pair',identity='17:9',storage='struct',typeDefinitionIndex=9,target='pair')
    proof=dict(method=61,sha256='a'*64,segmentSha256='b'*64)
    setter=dict(metadataMethodIndex=62,sha256='c'*64,segmentSha256='b'*64)
    lane=dict(real,target='First',getter=proof,readOnly=True,valueSetter=dict(target='Assign',source=setter))
    def recover(body):
        return lower(bytes.fromhex(body),{8:record},[],real,object_abi=True,owner_index=0,value_layout=lambda ti:{0:lane} if ti==9 else None)
    body='002000430000104138020820002a02080b'
    result=recover(body)
    assert result['dependenciesNotClaimedRestored']==[61,62]
    kinds={op['kind'] for op in result['stateIR']['operations']}
    assert {'value-field-getter','value-field-setter'} <= kinds
    code='''struct Pair {
    float first;
    public float First { get { return first; } }
    public float Assign { set { first=value; } }
}
class Probe {
    Pair pair;
    float Round() { BODY }
    public static int Main() { return new Probe().Round()==9f ? 0 : 1; }
}'''
    run_managed(tmp_path,code.replace('BODY',result['source']))
    del lane['valueSetter']
    with pytest.raises(ValueError):recover(body)
    with pytest.raises(ValueError):recover('0020002802080b')


@pytest.mark.parametrize('storage', ['int', 'uint'])
def test_private_word_inside_struct_is_written_through_its_property(tmp_path, storage):
    word = dict(type=storage, identity=storage, storage=storage)
    record = dict(type='Mask', identity='17:9', storage='struct', typeDefinitionIndex=9, target='mask')
    getter = dict(method=61, sha256='a'*64, segmentSha256='b'*64)
    setter = dict(metadataMethodIndex=62, sha256='c'*64, segmentSha256='b'*64)
    lane = dict(word, target='Value', getter=getter, readOnly=True, valueSetter=dict(target='Value', source=setter))
    body = bytes.fromhex('0020002001360208 20002802080b')
    def recover(bytes_, members):
        return lower(bytes_, {8:record}, [dict(word, name='bits')], word, object_abi=True,
                     owner_index=0, value_layout=lambda ti: members if ti == 9 else None)

    result = recover(body, {0:lane})
    assert result['dependenciesNotClaimedRestored'] == [61, 62]
    program = '''struct Mask {
        WORD bits;
        public WORD Value { get { return bits; } set { bits=value; } }
    }
    class Probe {
        Mask mask;
        WORD Round(WORD bits) { BODY }
        public static int Main() {
            var p=new Probe();
            foreach (var bits in new WORD[] { 0, 7, unchecked((WORD)0x80000000), unchecked((WORD)0xffffffff) })
                if (p.Round(bits)!=bits || p.mask.Value!=bits) return 1;
            return 0;
        }
    }'''
    run_managed(tmp_path, program.replace('WORD', storage).replace('BODY', result['source']))
    for rejected in ({}, {4:lane}, {0:{k:v for k,v in lane.items() if k != 'valueSetter'}}):
        with pytest.raises(ValueError):
            recover(body, rejected)


@pytest.mark.parametrize('unsigned',[False,True])
def test_float_spill_reuses_exact_integer_frame_bits(tmp_path,unsigned):
    cell=dict(identity='uint' if unsigned else 'int',type='uint' if unsigned else 'int',storage='uint' if unsigned else 'int')
    real=dict(name='value',identity='float',storage='float',type='float')
    adjust=dict(metadataMethodIndex=3,name='Borrow',owner='Probe',static=True,parameters=[dict(cell,byRef='ref')],
                result=dict(identity='void',type='void',storage='void'),evidence={})
    body=bytes.fromhex('01017f230041106b22032400 20034100360208 200341086a41001006 '
                       '20032001380208 2003280208 200341106a24000b')
    options=dict(object_abi=True,calls={('direct',6,0):adjust})
    hints=[]
    lower(body,{},[real],cell,diagnostic=True,frame_hints=hints,**options)
    result=lower(body,{},[real],cell,frame_plan=hints,**options)
    assert [(e['offset'],e['targetType']) for e in result['stateIR']['operations']
            if e['kind']=='float-bits-frame-store']==[(8,cell['type'])]
    code='''class Probe {
    static void Borrow(ref INTEGRAL bits) { bits=0; }
    INTEGRAL Round(float value) { BODY }
    public static int Main() {
        var p=new Probe();
        foreach(int bits in new int[]{unchecked((int)0x80000000),0x7fc00021,0x3fa00000})
            if(unchecked((int)p.Round(System.BitConverter.Int32BitsToSingle(bits)))!=bits)return 1;
        return 0;
    }
}'''
    run_managed(tmp_path,code.replace('INTEGRAL',cell['type']).replace('BODY',result['source']))
    with pytest.raises(ValueError):
        lower(body.replace(bytes.fromhex('380208'),bytes.fromhex('380108')),{},[real],cell,frame_plan=hints,**options)


def test_i32_join_keeps_signed_values_from_non_comparison_paths(tmp_path):
    # One reaching definition is the result of i32.gt_s, the other is an arbitrary i32.
    body=bytes.fromhex('01017f 2000200147 0440 200020014a2104 05 20022104 0b 2004 0b')
    parameters=[dict(INTEGER,name=n) for n in ('x','y','fallback')]
    result=lower(body,{},parameters,INTEGER,static=True,object_abi=True,force_definition_webs=True)
    program='''class Probe {
        static int Round(int x, int y, int fallback) { BODY }
        public static int Main() {
            return Round(2,1,-99)==1 && Round(1,2,-99)==0 &&
                   Round(3,3,-1)==-1 && Round(3,3,37)==37 ? 0 : 1;
        }
    }'''
    run_managed(tmp_path,program.replace('BODY',result['source']))


def test_private_internal_reference_stays_in_its_assembly_for_consecutive_scalar_loads(tmp_path):
    receiver=dict(identity='18:1',type='Holder',storage='reference',typeDefinitionIndex=1,name='item')
    leaf=dict(identity='byte',storage='byte',type='byte')
    path=dict(metadataFieldIndex=42,declaringTypeIndex=2,registeredTypeIndex=5,offset=8,target='number',type='byte')
    proof=dict(FIELD,type='Hidden',member='GreaReadField41Member42',valueGetter=True,readPath=path)
    def bind(ti,at,load):
        if (ti,at,load)==(1,12,(0x2d,0,8)):
            return dict(leaf,fieldAccessor=proof)
    opts=dict(static=True,object_abi=True,instance_field_path=bind)
    original='00200028020c2d00080b'
    out=lower(bytes.fromhex(original),{},[receiver],leaf,**opts)
    assert out['requiredFieldAccessors']==[proof]
    assert any(op['kind']=='source-instance-field-path' and op['readPath']==path for op in out['stateIR']['operations'])
    declaration='''internal class Hidden { public byte number; }
public class Holder {
    private readonly Hidden value;
    public Holder(bool active) { value=active ? new Hidden { number=211 } : null; }
}'''
    with pytest.raises(ValueError):
        insert(declaration,'Holder',collect([out])[1])
    source=declaration.replace('private readonly Hidden value;', 'private Hidden value;')
    library=insert(source,'Holder',collect([out])[1])
    assert 'public byte GreaReadField41Member42' in library and 'return this.@value.@number;' in library
    run_managed(tmp_path,'''class Probe {
        static byte Read(Holder item) { BODY }
        public static int Main() {
            if (Read(new Holder(true))!=211) return 1;
            foreach (var item in new Holder[] { null, new Holder(false) }) {
                try { Read(item); return 2; } catch (System.NullReferenceException) {}
            }
            return 0;
        }
    }'''.replace('BODY',out['source']),library_source=library)
    for changed in (original.replace('2d0008','2c0008'),original.replace('2d0008','2d0009'),
                    original.replace('2d0008','41036a2d0005'),original.replace('2d0008','41013a00084100')):
        with pytest.raises(ValueError):
            lower(bytes.fromhex(changed),{},[receiver],leaf,**opts)
