import pytest
from grea.recovery.code.wasm.owner_lowering import generated_type_map, replace_generated_types, unavailable_base_initializers

def test_generic_capture_header_preserves_parameters_and_checks_original_arity():
    from grea.recovery.code.wasm.owner_lowering import capture_header
    raw = '<>c__DisplayClass3_0`2'
    names = generated_type_map(dict(types=[dict(index=8,name=raw)],qualifiedNames={8:'Data.Factory.'+raw}))
    header = 'private sealed class Factory.<>c__DisplayClass3_0<K, V>'
    assert capture_header(header,raw,'GreaSourceType8') == 'private sealed class GreaSourceType8<K, V>'
    assert replace_generated_types(header,names) == 'private sealed class Factory.GreaSourceType8<K, V>'
    assert 'Other.<>c__DisplayClass3_0' in replace_generated_types(header.replace('Factory.','Other.'),names)
    with pytest.raises(ValueError,match='arity'):
        capture_header(header.replace('K, V','V'),raw,'GreaSourceType8')


def test_only_dependencies_from_an_original_method_group_on_the_lexical_capture_are_embedded():
    from grea.recovery.code.wasm.owner_lowering import capture_dependencies
    capture = dict(name='<>c__DisplayClass1_0`1',declaringIl2CppTypeIndex=12,genericContainerIndex=3)
    md = dict(types=[dict(byvalTypeIndex=12),capture,dict(capture,declaringIl2CppTypeIndex=21)],
              methods=[dict(declaringType=ti) for ti in (0,1,1,2,2)])
    row = dict(typeIndex=0,dependenciesNotClaimedRestored=[0,1,2,3,4],stateIR={'operations':[
        dict(kind='delegate-target',metadataMethodIndex=2,genericMethodBinding={'receiverTypeIndex':1}),
        dict(kind='delegate-target',metadataMethodIndex=4,genericMethodBinding={'receiverTypeIndex':2})]})
    assert capture_dependencies(md,row)=={1,2}
    assert capture_dependencies(md,row,{2})==set()
    row['stateIR']['operations'][0]['metadataMethodIndex']=4
    assert capture_dependencies(md,row)==set()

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


def test_override_and_its_base_declaration_are_one_method_group_member():
    from grea.recovery.code.wasm.owner_lowering import bind_method_group
    # 0: Base (declares virtual Check, NewSlot, slot 13); 1: Derived : Base (overrides Check in slot 13).
    def fixture(derived_flags, derived_slot=13, extra=()):
        rows=[('Check',0,0x1c6,13),('Check',1,derived_flags,derived_slot),*extra]
        types=[dict(methodStart=0,methodCount=1+len(extra),genericContainerIndex=-1,flags=0),dict(methodStart=1+len(extra),methodCount=1,genericContainerIndex=-1,flags=0)]
        methods=[dict(index=i,name=n,declaringType=t,genericContainerIndex=-1,flags=f,slot=s,parameterCount=0)for i,(n,t,f,s)in enumerate(rows)]
        methods.insert(1+len(extra),methods.pop(1))
        for i,m in enumerate(methods):m['index']=i
        return dict(types=types,methods=methods)
    name=lambda ti:'Game.T'+str(ti);base=lambda ti:0 if ti==1 else None;accessible=lambda *_:True
    md=fixture(0xc6)
    derived=next(m['index'] for m in md['methods'] if m['declaringType']==1)
    group=bind_method_group(md,1,derived,name,base,accessible)
    assert group['name']=='Check' and group['virtual'] and 'overloadBinding' not in group
    assert bind_method_group(md,1,0,name,base,accessible)['owner']=='Game.T0'   # ldvirtftn names the base declaration
    for hiding in (fixture(0x1c6,14),fixture(0xc6,extra=[('Check',0,0x86,0xffff)])):   # `new` member, real overload
        target=next(m['index'] for m in hiding['methods'] if m['declaringType']==1)
        with pytest.raises(ValueError,match='overloaded'):bind_method_group(hiding,1,target,name,base,accessible)


def test_local_function_capture_signature_and_binding_use_the_same_private_scope():
    from grea.recovery.code.wasm.owner_lowering import bind_method_group
    from grea.recovery.code.wasm.owner_candidates import render_owner
    md=delegate_fixture();md['methods'][0]['name']='<Run>g__Step|2_0'
    accessible=lambda vis,declaring,owner:vis==3 or vis==1 and declaring==owner
    with pytest.raises(ValueError,match='accessible'):bind_method_group(md,0,0,lambda _: 'Host',lambda _:None,accessible)
    group=bind_method_group(md,1,0,lambda _: 'Host',lambda _:None,accessible)
    code,_=render_owner('public class Host','','',[dict(metadataMethodIndex=0,signature='internal static void <Run>g__Step|2_0(ref Capture value) { }')],{},generated_names={0:(md['methods'][0]['name'],group['name'])})
    assert 'private static void GreaSourceMethod0(ref Capture value)'in code
