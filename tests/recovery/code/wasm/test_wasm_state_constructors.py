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


def test_interleaved_component_initializers_require_each_source_word_once():
    from grea.recovery.code.wasm.wasm_state_constructors import constant_fields
    binding=dict(metadataMethodIndex=4,dispatch=dict(kind='direct',index=7,typeIndex=0))
    pair=dict(storage='struct',type='Pair',target='pair',components={
        0:dict(storage='int',type='int',target='x'),4:dict(storage='int',type='int',target='y')})
    fields={8:pair,16:dict(storage='bool',type='bool',target='flag')}
    x='20004101360208'; flag='200041013a0010'; y='2000410236020c'
    def run(stores):
        return constant_fields(bytes.fromhex('00'+stores+'2000410010070b'),binding,fields)
    row=run(x+flag+y)
    assert row['fields']==[8,16]
    assert row['fieldInitializers']==[
        dict(name='pair',expression='new Pair { @x = unchecked((int)0x00000001u), @y = unchecked((int)0x00000002u) }'),
        dict(name='flag',expression='true')]
    for invalid in (x+flag, x+x+y, x+flag+'2000410236020d'):
        with pytest.raises(ValueError):run(invalid)
    fields[12]=dict(storage='int',type='int',target='overlap')
    with pytest.raises(ValueError):run(x+y)


def test_inlined_parent_keeps_its_private_stores_and_owns_one_constructor_dependency():
    from grea.recovery.code.wasm.wasm_record_structures import instructions
    from grea.recovery.code.wasm.wasm_state_constructors import inlined_constant_base
    binding = dict(metadataMethodIndex=14, proof='inlined-constant-base-suffix')
    mine = {16:dict(storage='int',type='int',target='level')}
    parent = {12:dict(storage='int',type='int',target='privateId')}
    # Both original constructors use local 2. Their constants and offsets differ.
    locals_ = '01017f'
    own_store = '4107210220002002360210'
    parent_store = '410521022000200236020c'
    def run(child_ops, base_ops=parent_store, local_header=locals_):
        raw = bytes.fromhex(local_header+child_ops+'0b')
        ops, types = instructions(raw, state_constants=True, typed_locals=True, object_abi=True)
        return inlined_constant_base(ops, types, bytes.fromhex(local_header+base_ops+'0b'), binding, mine, parent)
    row = run(own_store+parent_store)
    assert row['baseConstructor'] == binding and row['dependenciesNotClaimedRestored'] == [14]
    assert row['fields'] == [16] and row['fieldInitializers'] == [dict(name='level',expression='unchecked((int)0x00000007u)')]
    assert 'privateId' not in row['source']
    assert run(parent_store)['fields'] == []
    for child, base in [(parent_store+own_store,parent_store), (own_store+parent_store.replace('4105','4104'),parent_store),
                        (own_store+'2000200236020c','2000200236020c'), (own_store+parent_store+'1007',parent_store+'1007'),
                        (parent_store+parent_store,parent_store)]:
        with pytest.raises(ValueError):
            run(child,base)
    with pytest.raises(ValueError):
        run(own_store+parent_store,local_header='01017e')


def test_overload_publishes_private_joined_reference_only_after_successful_construction():
    from grea.recovery.code.wasm.wasm_state_constructors import replace_empty_construction
    import pytest
    start='var fresh = new Thing();'
    copies=['joined = fresh;', 'var narrowed = ((Thing)joined);']
    before=[start,*copies,'var argument = @input;']
    replace_empty_construction(before,'fresh','Thing','argument',{'joined'},False)
    assert before==['var argument = @input;','var fresh = new Thing(argument);',*copies]
    for middle,args,guarded in [
        (['owner.Field = fresh;'],'arg',False), (copies+['Probe();'],'arg',False),
        (copies+['var x = Read(joined);'],'arg',False), (copies,'narrowed',False),
        (copies,'arg',True), (['foreign = fresh;'],'arg',False)
    ]:
        lines=[start,*middle]
        with pytest.raises(ValueError):
            replace_empty_construction(lines,'fresh','Thing',args,{'joined'},guarded)
        assert lines==[start,*middle]
