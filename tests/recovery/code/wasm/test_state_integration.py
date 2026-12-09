import pytest
from grea.recovery.code.wasm.state_integration import integrate


def test_only_exact_owner_overload_body_is_replaced_and_comments_are_kept():
    text='namespace X { class A { // preserve\n public A Set(int value) { return null; } public A Set(string value) { return null; } } class B { public A Set(int value) { return null; } } }'
    method=dict(signature='public A Set(int value) { }',source='return this;')
    result=integrate(text,'X.A',[method]);assert result.count('return this;')==1 and result.count('return null;')==2 and '// preserve'in result
    with pytest.raises(ValueError):integrate(text,'X.C',[method])
    with pytest.raises(ValueError):integrate(text,'X.A',[method,method])


def test_auto_property_expansion_requires_both_source_accessors_and_exact_field():
    text='namespace X { class A {public Action Value { get; set; }} }';field=dict(type='System.Action',target='recoveredBacking_Value',sourceName='<Value>k__BackingField')
    g=dict(signature='public Action get_Value() { }',source='return recoveredBacking_Value;',fields=[8],fieldBindings=[field]);s=dict(signature='public void set_Value(Action value) { }',source='recoveredBacking_Value=value;',fields=[8])
    result=integrate(text,'X.A',[g,s]);assert 'private System.Action recoveredBacking_Value;'in result
    with pytest.raises(ValueError):integrate(text,'X.A',[g])
    with pytest.raises(ValueError):integrate(text.replace('get;','get {return null;}'),'X.A',[g,s])
    assert 'return recoveredBacking_Value;'in integrate(text.replace('get;','get {return null;}'),'X.A',[g])
    with pytest.raises(ValueError):integrate(text,'X.A',[g,dict(s,fields=[12])])


def test_existing_null_default_is_preserved_without_confusing_overloads():
    text='class A { public A Set(object value = null) { return null; } }'
    r=integrate(text,'A',[dict(signature='public A Set(object value) { }',source='return this;')]);assert 'value = null'in r and 'return this;'in r


def test_generated_callback_is_rebound_only_at_source_proven_registration():
    text='namespace X { class A { private System.Action recoveredBacking_Init; public A Set() {this.Init = ()=>{Old();}; this.Other = ()=>{Keep();};return this;} } }'
    row=dict(signature='private void <Set>b__1_0() { }',source='New();',metadataMethodIndex=17,native=dict(owner='X.A',name='GreaSourceMethod17',isStatic=False),registrationBinding=dict(signature='public A Set() { }',property='Init',field='recoveredBacking_Init'))
    r=integrate(text,'X.A',[row]);assert 'this.@recoveredBacking_Init = this.@GreaSourceMethod17;'in r and 'Keep();'in r and 'Old();'not in r and 'private void GreaSourceMethod17()'in r
    with pytest.raises(ValueError):integrate(text.replace('()=>','(x)=>'),'X.A',[row])
    with pytest.raises(ValueError):integrate(text,'X.A',[row,row])
    with pytest.raises(ValueError):integrate(text,'X.A',[dict(row,native=dict(owner='X.A',name='Arbitrary',isStatic=False))])


def test_recovered_pair_requires_selected_dependencies_and_updates_existing_helpers():
    source='class A { private System.Action recoveredBacking_Init; public A Set() { this.@recoveredBacking_Init = this.@GreaSourceMethod17; return this; } private void GreaSourceMethod17() { Old(); } }'
    helper=dict(signature='private void <Set>b__1_0() { }',source='New();',metadataMethodIndex=17,native=dict(owner='A',name='GreaSourceMethod17',isStatic=False),registrationBinding=dict(metadataMethodIndex=18,signature='public A Set() { }',property='Init',field='recoveredBacking_Init'))
    pair=dict(metadataMethodIndex=18,kind='fluent-delegate-pair',signature='public A Set() { }',source='this.@recoveredBacking_Init = this.@GreaSourceMethod17; return this;',dependenciesNotClaimedRestored=[17])
    with pytest.raises(ValueError,match='both selected'):integrate(source,'A',[pair])
    result=integrate(source,'A',[pair,helper]);assert result.count('private void GreaSourceMethod17')==1 and 'New();'in result and 'Old();'not in result
