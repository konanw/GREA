import pytest
from grea.recovery.code.wasm.wasm_state_constructors import base_only


def test_source_base_only_constructor_keeps_dependency_and_rejects_field_reordering():
    binding=dict(metadataMethodIndex=4,dispatch=dict(kind='direct',index=7,typeIndex=0))
    row=base_only(bytes.fromhex('002000410010070b'),binding)
    assert row['kind']=='source-base-constructor'and row['dependenciesNotClaimedRestored']==[4]
    for b in ['002000410010080b','002000410110070b','00200041013602082000410010070b','00200041001007200041013602080b']:
        with pytest.raises(ValueError):base_only(bytes.fromhex(b),binding)


def test_source_base_indirect_dispatch_must_match_table_and_abi():
    binding=dict(metadataMethodIndex=4,dispatch=dict(kind='indirect',index=7,typeIndex=3))
    assert base_only(bytes.fromhex('002000410041071103000b'),binding)['source']==''
    for b in ['002000410041071104000b','002000410041071103010b']:
        with pytest.raises(ValueError):base_only(bytes.fromhex(b),binding)


def test_constant_field_initialization_is_kept_before_base_not_in_body():
    from grea.recovery.code.wasm.wasm_state_constructors import constant_fields
    from grea.recovery.code.wasm.owner_candidates import render_owner
    binding=dict(metadataMethodIndex=4,dispatch=dict(kind='direct',index=7,typeIndex=0))
    fields={8:dict(storage='float',type='float',target='delay')}
    row=constant_fields(bytes.fromhex('00200041808080fe033602082000410010070b'),binding,fields)
    assert row['fieldInitializers']==[dict(name='delay',expression='System.BitConverter.Int32BitsToSingle(unchecked((int)0x3FC00000u))')]
    code,_=render_owner('public class Child : Parent','','public float delay; // 0x8',[dict(metadataMethodIndex=9,signature='public void .ctor() { }')],{9:''},field_initializers={'delay':row['fieldInitializers'][0]['expression']})
    assert 'public float delay = System.BitConverter'in code and 'public Child() {  }'in code
    for b in ['00200020013602082000410010070b','0020004101360208200041023602082000410010070b']:
        with pytest.raises(ValueError):constant_fields(bytes.fromhex(b),binding,fields)
