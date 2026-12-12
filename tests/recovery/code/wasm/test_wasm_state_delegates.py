import pytest
from grea.recovery.code.wasm.wasm_state_delegates import recognize
from recovery.code.wasm.test_wasm_state_methods import field
from recovery.code.wasm.test_wasm_forwarders import leb
from recovery.test_wasm_code_sources import uleb


def fixture():
    binding={key:dict(kind='direct',index=index,typeIndex=0)for key,index in [('initializer',7),('allocator',8),('constructor',9)]}
    b=bytes.fromhex('0041302d00004504404120')+b'\x10'+uleb(7)+b'\x41'+leb(36)+b'\x10'+uleb(7)+bytes.fromhex('413041013a00000b2000410336020c412028020010082101200120004124280200200010092000200136021020000f0b')
    fields={12:field('enum','enum',type='Mode'),16:field(name='Callback')};return b,fields,binding


def test_exact_closed_delegate_shape_and_initializer_addresses():
    b,f,bind=fixture();r=recognize(b,f,bind);assert r['typeAddress']==32 and r['methodAddress']==36 and r['fields']==[12,16]
    assert r['stateSource']=='this.@Value = unchecked((Mode)(3));'


def test_byte_enum_fluent_assignment_checks_width_and_managed_identity():
    original, fields, binding = fixture()
    narrow = original.replace(bytes.fromhex('410336020c'), bytes.fromhex('41033a000c'))
    fields[12] = dict(field('byte', '17:3', type='Mode'), enumUnderlying='byte')
    assert recognize(narrow, fields, binding)['stateSource'] == 'this.@Value = unchecked((Mode)(3));'
    with pytest.raises(ValueError):
        recognize(original, fields, binding)
    fields[12] = field('byte', 'byte', type='byte')
    with pytest.raises(ValueError, match='exact i32 source enum'):
        recognize(narrow, fields, binding)


def test_changed_runtime_helper_foreign_receiver_or_extra_effect_is_refused():
    b,f,bind=fixture()
    for key in bind:
        with pytest.raises(ValueError):recognize(b,f,{**bind,key:{**bind[key],'index':25}})
    for bad in [b.replace(bytes.fromhex('20002001360210'),bytes.fromhex('20012001360210')),b.replace(bytes.fromhex('20000f0b'),bytes.fromhex('20010f0b')),b+b'\x0b']:
        with pytest.raises((ValueError,IndexError)):recognize(bad,f,bind)
    for i in range(len(b)):
        with pytest.raises((ValueError,IndexError)):recognize(b[:i],f,bind)


def test_multiple_registrations_preserve_individual_metadata_and_store_order():
    b,f,bind=fixture();b=b.replace(bytes.fromhex('4124100741304101'),bytes.fromhex('412410074128100741304101'))
    tail=bytes.fromhex('4120280200100821012001200041282802002000100920002001360214')
    b=b.replace(bytes.fromhex('20000f0b'),tail+bytes.fromhex('20000f0b'));f[20]=field(name='Other')
    r=recognize(b,f,bind,registrations=2)
    assert [(x['methodAddress'],x['fieldOffset'])for x in r['bindings']]==[(36,16),(40,20)]
    with pytest.raises(ValueError):recognize(b,f,bind)
