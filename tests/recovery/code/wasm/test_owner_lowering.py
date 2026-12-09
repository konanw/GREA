import pytest
from grea.recovery.code.wasm.owner_lowering import generated_type_map, replace_generated_types, unavailable_base_initializers

def test_generated_display_names_are_source_indexed_and_owner_qualified():
    md=dict(types=[dict(index=3,name='<>c__DisplayClass2_0'),dict(index=5,name='<Run>d__2')],qualifiedNames={3:'N.Host.<>c__DisplayClass2_0',5:'N.Host.<Run>d__2'})
    names=generated_type_map(md)
    assert names=={'N.Host.<>c__DisplayClass2_0':'N.Host.GreaSourceType3'}
    assert replace_generated_types('ref Host.<>c__DisplayClass2_0 value',names)=='ref Host.GreaSourceType3 value'
    assert replace_generated_types('Other.<>c__DisplayClass2_0 value',names)=='Other.<>c__DisplayClass2_0 value'

def test_unknown_base_constructor_adapter_cannot_count_as_matched_behavior():
    base=dict(index=0,methodStart=0,methodCount=1)
    md=dict(types=[base],methods=[dict(index=0,name='.ctor',parameterCount=1,flags=6),dict(index=1,name='.ctor',parameterCount=1,flags=6)])
    blocks={0:('', '', '// RVA: 0x1\n public void .ctor(int value) { }')}
    rows=[dict(metadataMethodIndex=1,signature='public void .ctor(int value) { }')]
    resolve=lambda _:dict(typeDefinitionIndex=0)
    result=unavailable_base_initializers(md,dict(parentTypeIndex=0),rows,blocks,{},resolve)
    assert result[1].startswith(' : base(true ? throw new System.NotSupportedException(')
    with pytest.raises(ValueError,match='proven base-call'):unavailable_base_initializers(md,dict(parentTypeIndex=0),rows,blocks,{1:'this.value=value;'},resolve)


def delegate_fixture():
    md=dict(types=[dict(methodStart=0,methodCount=0,genericContainerIndex=-1,flags=1),dict(methodStart=0,methodCount=2,genericContainerIndex=-1,flags=0x100)],methods=[dict(index=i,name=n,declaringType=1,genericContainerIndex=-1,flags=f)for i,(n,f)in enumerate([('<Create>b__0',3),('<.cctor>b__1_0',0x13)])])
    return md


def test_proven_base_overload_is_not_replaced_by_available_default_constructor():
    md=dict(types=[dict(index=0,methodStart=0,methodCount=2)],methods=[dict(index=i,name='.ctor',parameterCount=0 if i==0 else 1,flags=6)for i in range(3)])
    blocks={0:('', '', '// RVA: 0x1\n public void .ctor() { }\n// RVA: 0x2\n public void .ctor(int value) { }')}
    rows=[dict(metadataMethodIndex=2,signature='public void .ctor(int value) { }')]
    result=unavailable_base_initializers(md,dict(parentTypeIndex=0),rows,blocks,{2:'this.value=value;'},lambda _:dict(typeDefinitionIndex=0),proven={2:' : base(@value)'})
    assert result=={2:' : base(@value)'}


def test_generated_delegates_keep_methoddef_identity_and_source_accessibility():
    from grea.recovery.code.wasm.owner_lowering import bind_method_group
    md=delegate_fixture();name=lambda i:'Game.GreaSourceType'+str(i)
    accessible=lambda vis,declaring,owner:vis in (3,6)
    group=bind_method_group(md,0,0,name,lambda _:None,accessible)
    assert group['name']=='GreaSourceMethod0'and group['generatedSourceName']=='<Create>b__0'
    assert bind_method_group(md,0,1,name,lambda _:None,accessible)['static']
    md['methods'][0]['flags']=1
    with pytest.raises(ValueError,match='accessible'):bind_method_group(md,0,0,name,lambda _:None,accessible)
    md['methods'][0]['flags']=3;md['types'][1]['genericContainerIndex']=0
    with pytest.raises(ValueError,match='generic method'):bind_method_group(md,0,0,name,lambda _:None,accessible)
    md['types'][1]['genericContainerIndex']=-1
    for m in md['methods']:m['name']='Overloaded'
    with pytest.raises(ValueError,match='overloaded'):bind_method_group(md,0,0,name,lambda _:None,accessible)


def test_local_function_capture_signature_and_binding_use_the_same_private_scope():
    from grea.recovery.code.wasm.owner_lowering import bind_method_group
    from grea.recovery.code.wasm.owner_candidates import render_owner
    md=delegate_fixture();md['methods'][0]['name']='<Run>g__Step|2_0'
    accessible=lambda vis,declaring,owner:vis==3 or vis==1 and declaring==owner
    with pytest.raises(ValueError,match='accessible'):bind_method_group(md,0,0,lambda _: 'Host',lambda _:None,accessible)
    group=bind_method_group(md,1,0,lambda _: 'Host',lambda _:None,accessible)
    code,_=render_owner('public class Host','','',[dict(metadataMethodIndex=0,signature='internal static void <Run>g__Step|2_0(ref Capture value) { }')],{},generated_names={0:(md['methods'][0]['name'],group['name'])})
    assert 'private static void GreaSourceMethod0(ref Capture value)'in code
