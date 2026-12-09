import pytest

from grea.recovery.code.wasm.owner_candidates import render_owner
from grea.recovery.code.wasm.wasm_static_accessors import copied_static_offset
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_wasm_state_methods import field, leb


def getter(words=3, first=12):
    body=bytearray.fromhex('01017e41')+leb(101)+bytes.fromhex('2d000045044041')+leb(100)+bytes.fromhex('100941')+leb(101)+bytes.fromhex('41013a00000b41')+leb(100)+bytes.fromhex('28020028025c2101')
    for i in range(0,words,2):
        if i+1==words:
            body+=bytes.fromhex('200020012802')+bytes([first+4*i])+bytes.fromhex('3602')+bytes([4*i])
        else:
            body+=bytes.fromhex('20012802')+bytes([first+4*i])+bytes.fromhex('ad20012802')+bytes([first+4*i+4])+bytes.fromhex('ad42208684210220002002a73602')+bytes([4*i])
            body+=bytes.fromhex('20002002422088a73602')+bytes([4*i+4])
    return bytes(body)+bytes.fromhex('0b')


def resolve(address):
    assert address==100
    return dict(kind='type-info',type=dict(typeDefinitionIndex=7))


@pytest.mark.parametrize('words,offset',[(2,0),(3,12),(4,16)])
def test_static_getter_preserves_every_bit_through_packed_words(words,offset):
    options=dict(size=words*4,type_index=7,resolve_usage=resolve,initializer=dict(kind='direct',index=9))
    body=getter(words,offset)
    assert copied_static_offset(body,**options)==offset
    with pytest.raises(ValueError):copied_static_offset(body,**dict(options,initializer=None))
    with pytest.raises(ValueError):copied_static_offset(body,**dict(options,type_index=8))
    with pytest.raises(ValueError):copied_static_offset(body.replace(bytes.fromhex('422088'),bytes.fromhex('421088'),1),**options)
    with pytest.raises(ValueError):copied_static_offset(body.replace(bytes.fromhex('1009'),bytes.fromhex('100a'),1),**options)


def layout(proof=True):
    value=dict(identity='17:7',storage='struct',type='Vec',target='hidden',sourceFieldVisibility=1,sourceFieldReadonly=True,declaringTypeIndex=7,
        components={0:field('float','float','x','float'),4:field('float','float','y','float')})
    if proof:value['accessViaSourceGetter']=dict(metadataMethodIndex=9,property='Origin',sha256='a'*64)
    return {7:dict(type='Vec',fields={12:value})}


def test_external_component_read_uses_proved_getter_without_self_recursion():
    body=bytes.fromhex('0041e40028020028025c2a020c0b')
    opts=dict(object_abi=True,static_fields=layout(),resolve_usage=resolve,owner_index=1)
    result=dict(identity='float',storage='float',type='float')
    r=lower(body,{},[],result,**opts)
    assert 'Vec.@Origin.@x'in r['source'] and r['dependenciesNotClaimedRestored']==[9]
    assert 'Vec.@hidden.@x'in lower(body,{},[],result,**dict(opts,owner_index=7))['source']
    with pytest.raises(ValueError,match='proven original accessor'):lower(body,{},[],result,**dict(opts,static_fields=layout(False)))


def test_readonly_fields_require_their_own_constructor_and_interface_needs_ancestry():
    f=dict(field('int','int','Value','int'),sourceFieldReadonly=True,declaringTypeIndex=7)
    body=bytes.fromhex('00200041013602080b');void=dict(identity='void',storage='void',type='void')
    opts=dict(object_abi=True,owner_type='Probe',owner_index=7)
    assert 'this.@Value ='in lower(body,{8:f},[],void,**opts,constructor_kind='.ctor')['source']
    for extra in [dict(),dict(constructor_kind='.cctor'),dict(constructor_kind='.ctor',owner_index=8)]:
        with pytest.raises(ValueError,match='readonly field store'):lower(body,{8:f},[],void,**(opts|extra))
    target=dict(identity='interface:9',storage='reference',type='ISink',interface=True,typeDefinitionIndex=9)
    for name in ['string','Widget']:
        with pytest.raises(ValueError,match='identities differ'):
            lower(bytes.fromhex('0020010b'),{},[dict(identity='source',storage='reference',type=name,name='value',typeDefinitionIndex=7)],target,
                object_abi=True,receiver_compatible=lambda a,b:False)


def test_float_constant_declarations_retain_csharp_literal_type():
    source,_=render_owner('public class Probe','','public const float Rate = 1E-05;\nprivate const float Step = 0.15;\npublic const string Label = "0.15";',[],{})
    assert 'float Rate = 1E-05f;'in source and 'float Step = 0.15f;'in source
    assert 'string Label = "0.15";'in source


def test_generated_capture_fields_use_identity_and_unknown_names_stay_unrepresentable():
    from grea.recovery.code.wasm.owner_lowering import generated_field_name
    for name in ['CS$<>8__locals1','<>9__2','<>9__2_3','<>7__wrap1','<value>5__3']:
        assert generated_field_name(name,41)=='recoveredField41'
    for name in ['normal','CS$unknown','<>arbitrary','<value>unknown']:
        assert generated_field_name(name,41)==name


def test_select_preserves_closed_generic_identity_for_reference_conversion():
    source=dict(identity='closed:list',type='List<Item>',storage='reference',name='items',genericDefinitionIndex=7,genericArguments=[dict(name='Item',typeDefinitionIndex=8)])
    target=dict(identity='closed:interface',type='IEnumerable<Item>',storage='reference',genericDefinitionIndex=9)
    seen=[]
    def compatible(actual,expected):
        seen.append(actual)
        return actual['genericDefinitionIndex']==7 and actual['genericArguments']==source['genericArguments']
    result=lower(bytes.fromhex('002001410041011b0b'),{},[source],target,object_abi=True,reference_assignable=compatible)
    assert seen and 'closed-reference-conversion'in str(result['stateIR'])
    with pytest.raises(ValueError,match='identities differ'):
        lower(bytes.fromhex('002001410041011b0b'),{},[source],target,object_abi=True,reference_assignable=lambda a,b:False)
