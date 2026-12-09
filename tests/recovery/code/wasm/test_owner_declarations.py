import struct
import pytest
from grea.recovery.code.wasm.owner_candidates import render_owner
from grea.recovery.code.wasm.owner_declarations import property_contracts, method_rows, enum_members
from recovery.code.wasm.test_owner_candidates import fixture
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29


def test_write_only_properties_require_exact_metadata_setter(tmp_path):
    spec,args=fixture(tmp_path);raw=bytearray((tmp_path/'metadata').read_bytes());po=struct.unpack_from('<I',raw,40)[0];struct.pack_into('<i',raw,po+4,-1);md=_metadata_v29(raw);t=md['types'][0];rows=[dict(metadataMethodIndex=0,signature='public object get_Value() { }'),dict(metadataMethodIndex=1,signature='public void set_Value(object value) { }')];props=property_contracts(raw,t,rows);code,missing=render_owner('public class Node','Example','',[rows[1]],{1:'backing=value;'},properties=props);assert 'public object Value { set { backing=value;'in code and not missing
    struct.pack_into('<i',raw,po+8,0)
    with pytest.raises(ValueError,match='identity differs'):property_contracts(raw,t,rows)


def test_interface_no_slot_members_and_static_class_render():
    rows=[dict(metadataMethodIndex=1,signature='public abstract void Start(string value);')]
    code,missing=render_owner('public interface I','N','',rows,{},properties={});assert 'void Start(string value);'in code and not missing and 'NotSupportedException'not in code
    code,missing=render_owner('public static class Utility','','',[dict(metadataMethodIndex=2,signature='private static void .cctor() { }')],{});assert 'static Utility()'in code and missing==[2]


def test_generic_struct_indexer_keeps_unknown_behavior_and_constraints():
    rows=[dict(metadataMethodIndex=1,signature='public T get_Item(int index) { }'),dict(metadataMethodIndex=2,signature='public void set_Item(int index, T value) { }')];props={'Item':dict(accessors={'get':1,'set':2})}
    code,missing=render_owner('public struct Fixed<T>','N','private T item; // 0x0',rows,{},properties=props,type_constraints='where T : struct')
    assert 'Fixed<T> where T : struct'in code and 'T this[int index]'in code and missing==[1,2]and code.count('NotSupportedException')==2
    rows[1]['signature']='public void set_Item(string index, T value) { }'
    with pytest.raises(ValueError,match='arguments differ'):render_owner('public struct Fixed<T>','N','',rows,{},properties=props)


def test_abstract_name_count_and_flags_are_bound_to_metadata(tmp_path):
    spec,args=fixture(tmp_path);md=_metadata_v29((tmp_path/'metadata').read_bytes());block=(tmp_path/'dump').read_text().split('// Namespace: System')[0];owner=md['types'][0]
    assert len(method_rows(md,owner,block))==3
    for bad in [block.replace('get_Value','get_Other'),block.replace('public object get_Value','public static object get_Value'),block.replace('set_Value(object value)','set_Value()')]:
        with pytest.raises(ValueError):method_rows(md,owner,bad)


def test_property_duplicate_accessor_and_out_of_owner_rejected(tmp_path):
    spec,args=fixture(tmp_path);raw=bytearray((tmp_path/'metadata').read_bytes());md=_metadata_v29(raw);owner=md['types'][0];po=struct.unpack_from('<I',raw,40)[0];rows=[dict(metadataMethodIndex=0,signature='public object get_Value() { }'),dict(metadataMethodIndex=1,signature='public void set_Value(object value) { }')]
    for setter in [0,10,-2]:
        altered=raw[:];struct.pack_into('<i',altered,po+8,setter)
        with pytest.raises(ValueError):property_contracts(altered,owner,rows)


def test_enum_dependency_is_complete_and_bounded():
    md={'fields':[{'name':'value__'},{'name':'A'}]};owner=dict(fieldStart=0,fieldCount=2,methodCount=0);block='public byte value__; // 0x0\npublic const E A = 255;'
    assert enum_members(md,owner,'E',block)==('byte',[('A','255')])
    for bad in [block.replace('255','256'),block.replace(' A ',' B ')]:
        with pytest.raises(ValueError):enum_members(md,owner,'E',bad)


def test_source_thread_storage_markers_are_retained():
    code,_=render_owner('public class State','','[ThreadStatic]\nprivate static int value; // 0x0\n[NonSerialized]\npublic object cache; // 0x8',[],{})
    assert '[ThreadStatic] private static int value;'in code and '[NonSerialized] public object cache;'in code
    with pytest.raises(ValueError,match='not static'):render_owner('public class State','','[ThreadStatic]\nprivate int value; // 0x8',[],{})


def test_nested_composition_is_bottom_up_even_when_request_order_is_parent_first(tmp_path):
    from grea.recovery.code.wasm.owner_candidates import embed_nested_candidates
    rows=[dict(typeIndex=1,candidate='Outer.cs',allBodiesPresent=True),dict(typeIndex=2,candidate='Mid.cs',declaringTypeIndex=1,memberFragment=True,allBodiesPresent=True),dict(typeIndex=3,candidate='Inner.cs',declaringTypeIndex=2,memberFragment=True,allBodiesPresent=False)]
    for name,text in [('Outer.cs','namespace N { public class Outer {} }'),('Mid.cs','private class Mid {}'),('Inner.cs','private class Inner { void Missing(){throw new System.NotSupportedException();} }')]:
        (tmp_path/name).write_text(text)
    embed_nested_candidates(tmp_path,rows,{1:'N',2:'N',3:'N'})
    text=(tmp_path/'Outer.cs').read_text();assert 'private class Mid {private class Inner'in text and not rows[0]['allBodiesPresent']
    assert rows[2]['embeddedIn']=='Mid.cs'and rows[1]['embeddedIn']=='Outer.cs'


def test_object_shorthand_is_qualified_per_metadata_member_not_file_alias():
    from grea.recovery.code.wasm.owner_declarations import qualify_object_types
    import struct
    raw=bytearray(200);struct.pack_into('<II',raw,8+10*8,160,12);struct.pack_into('<i',raw,168,3)
    owner=dict(fieldStart=0,fieldCount=2);md=dict(fields=[dict(name='engine',typeIndex=3),dict(name='managed',typeIndex=4)],methods=[dict(name='Run',returnTypeIndex=4,parameterStart=0)])
    block='public Object engine; // 0x8\npublic Object managed; // 0xc';rows=[dict(metadataMethodIndex=0,signature='public Object Run(Object value) { }')]
    block,rows,evidence=qualify_object_types(raw,md,owner,block,rows,lambda i:{3:'UnityEngine.Object',4:'object'}[i])
    assert 'UnityEngine.Object engine'in block and 'System.Object managed'in block
    assert rows[0]['signature']=='public System.Object Run(UnityEngine.Object value) { }'and len(evidence)==4


def test_bool_constants_and_pointer_declarations_keep_source_semantics():
    code,missing=render_owner('public class A','','private const bool Enabled = True;\nprivate const string Text = "True";\nprivate byte* buffer; // 0x8',[dict(metadataMethodIndex=1,signature='public void Read(byte* data) { }')],{})
    assert 'bool Enabled = true;'in code and 'string Text = "True";'in code
    assert 'unsafe private byte* buffer;'in code and 'unsafe public void Read(byte* data)'in code and missing==[1]


def test_nested_namespace_dependencies_reach_outer_compilation_unit(tmp_path):
    from grea.recovery.code.wasm.owner_candidates import embed_nested_candidates
    rows=[dict(typeIndex=1,candidate='Outer.cs',allBodiesPresent=True),dict(typeIndex=2,candidate='Middle.cs',declaringTypeIndex=1,memberFragment=True,allBodiesPresent=True),dict(typeIndex=3,candidate='Inner.cs',declaringTypeIndex=2,memberFragment=True,allBodiesPresent=True,usingNamespaces=['System.Runtime.CompilerServices'])]
    for name,text in [('Outer.cs','namespace N { public class Outer {} }'),('Middle.cs','private class Middle {}'),('Inner.cs','private class Inner : IAsyncStateMachine {}')]: (tmp_path/name).write_text(text)
    embed_nested_candidates(tmp_path,rows,{1:'N',2:'N',3:'N'})
    text=(tmp_path/'Outer.cs').read_text();assert text.startswith('using System.Runtime.CompilerServices;\n')and text.count('using System.Runtime.CompilerServices;')==1


def test_qualified_types_preserve_same_simple_name_with_different_source_identity():
    from grea.recovery.code.wasm.owner_declarations import qualify_named_types
    raw=bytearray(300);struct.pack_into('<II',raw,8+10*8,200,12);struct.pack_into('<i',raw,208,2)
    owner=dict(index=0,fieldStart=0,fieldCount=1,parentTypeIndex=-1)
    md=dict(fields=[dict(name='value',typeIndex=1)],methods=[dict(index=0,returnTypeIndex=1,parameterStart=0)])
    h,b,ms,proof,gaps=qualify_named_types(raw,md,owner,'public class Owner','private IThing value; // 0x8',[dict(metadataMethodIndex=0,signature='public IThing Get(IThing input) { }')],lambda i:{1:'A.IThing',2:'B.IThing'}[i])
    assert not gaps and 'A.IThing value'in b and ms[0]['signature']=='public A.IThing Get(B.IThing input) { }'
    assert len(proof)==3


def test_event_member_requires_metadata_pair_and_retains_unknown_behavior():
    event=dict(Changed=dict(accessors=dict(add=1,remove=2)))
    rows=[dict(metadataMethodIndex=1,signature='public void add_Changed(Action value) { }'),dict(metadataMethodIndex=2,signature='public void remove_Changed(Action value) { }')]
    code,missing=render_owner('public class A','','private Action Changed; // 0x8',rows,{},events=event)
    assert 'private Action recoveredEvent_Changed;'in code and 'public event Action Changed'in code and missing==[1,2]
    with pytest.raises(ValueError,match='source event'):render_owner('public class A','','',rows,{},events={})


def test_event_backing_access_requires_original_event_table_and_field_type():
    from grea.recovery.code.wasm.owner_declarations import event_backing_fields
    raw=bytearray(400);struct.pack_into('<II',raw,8+19*8,256,88);struct.pack_into('<i',raw,256+40,0);struct.pack_into('<H',raw,256+70,1)
    struct.pack_into('<II',raw,8+2*8,344,8);raw[344:352]=b'Changed\0';struct.pack_into('<II',raw,8+3*8,352,24)
    struct.pack_into('<IiiiiI',raw,352,0,5,0,1,-1,0x14000001)
    owner=dict(index=0,methodCount=2,methodStart=0,fieldCount=1,fieldStart=0)
    md=dict(fields=[dict(index=9,name='Changed',typeIndex=5)],methods=[dict(index=i,name=k+'_Changed',flags=6,parameterCount=1)for i,k in enumerate(['add','remove'])])
    block='// RVA: 0x0\npublic void add_Changed(Action value) { }\n// RVA: 0x1\npublic void remove_Changed(Action value) { }'
    resolve=lambda i:{5:'System.Action',6:'System.Func<int>'}[i]
    assert event_backing_fields(raw,md,owner,block,resolve)=={9:dict(target='recoveredEvent_Changed',sourceEventIndex=0,sourceEventToken='0x14000001')}
    md['fields'][0]['typeIndex']=6
    assert event_backing_fields(raw,md,owner,block,resolve)=={}
    with pytest.raises(ValueError,match='method name'):event_backing_fields(raw,md,owner,block.replace('add_Changed','add_Other'),resolve)
