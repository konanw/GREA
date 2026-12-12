import pytest

from grea.recovery.code.wasm.wasm_generic_facts import reference_representation
from grea.recovery.code.wasm.wasm_state_ir import lower


VOID = dict(type='void', storage='void', identity='void')
LONG = dict(type='long', storage='long', identity='long')


def test_selected_receiver_offset_reads_only_the_chosen_field():
    fields = {8: dict(LONG, target='First'), 16: dict(LONG, target='Second')}
    # this + select(8, 16, (this.Second == 0)), followed by one i64 load.
    body = bytes.fromhex('002000410841102000290310501b6a2903000f0b')
    result = lower(body, fields, [], LONG, object_abi=True)
    assert '? this.@First : this.@Second' in result['source']
    assert any(r.get('kind') == 'selected-field-read' for r in result['stateIR']['operations'])
    with pytest.raises(ValueError):
        lower(body, {16:fields[16]}, [], LONG, object_abi=True)


def test_nullable_field_and_boolean_reference_pair_use_only_the_selected_value(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    receiver=dict(type='Box',storage='reference',identity='18:9',typeDefinitionIndex=9,name='a')
    other=dict(receiver,name='b')
    string=dict(type='string',storage='reference',identity='string')
    slots={80:'fallback',84:'present'}
    guard='41e4002d000045044041d000100941d400100941e40041013a00000b'
    options=dict(static=True,object_abi=True,initializer=dict(kind='direct',index=9,typeIndex=0),
                 resolve_usage=lambda n:dict(kind='string-literal',text=slots[n]),
                 reference_layout=lambda ti:{8:dict(string,target='Name')} if ti==9 else {})
    selected='200041086a41d00020001b280200'
    disjunction='41d40041d00020002001721b280200'
    def lift(code):
        return lower(bytes.fromhex('00'+guard+code+'0b'),{},[receiver,other],string,**options)
    field=lift(selected)
    present=lift(disjunction)
    assert any(op['kind']=='guarded-string-field' for op in field['stateIR']['operations'])
    assert any(op['kind']=='either-reference-nonnull' for op in present['stateIR']['operations'])
    run_managed(tmp_path,'''class Box { public string Name; }
class Probe {
    static string Read(Box a, Box b) { FIELD }
    static string Present(Box a, Box b) { PRESENT }
    public static int Main() {
        var b=new Box { Name="source" };
        return Read(null,b)=="fallback" && Read(b,null)=="source" && Read(new Box(),null)==null
            && Present(null,null)=="fallback" && Present(b,null)=="present" && Present(null,b)=="present" ? 0 : 1;
    }
}'''.replace('FIELD',field['source']).replace('PRESENT',present['source']))
    with pytest.raises(ValueError):
        lift(selected.replace('20001b','20011b'))
    with pytest.raises(ValueError):
        lower(bytes.fromhex('0020002001720b'),{},[receiver,other],dict(identity='int',storage='int',type='int'),**options)


def test_merged_field_address_reads_after_an_intervening_write():
    number = dict(type='int', storage='int', identity='int')
    flag = dict(type='bool', storage='bool', identity='bool', name='flag')
    fields = {8: dict(number, target='First'), 12: dict(number, target='Second')}
    # p = flag ? &this.First : &this.Second; this.First = 33; return *p;
    body = bytes.fromhex('01017f20010440200041086a2103052000410c6a21030b2000412136020820032802000f0b')
    def recover(code, members=fields):
        return lower(code, members, [flag], number, object_abi=True, force_definition_webs=True)
    result = recover(body)
    selected, = [e for e in result['stateIR']['operations'] if e['kind']=='merged-field-address-read']
    assert selected['offsets'] == [8, 12] and selected['displacement'] == 0
    assert result['source'].index('this.@First =') < result['source'].index('? this.@First : this.@Second')
    with pytest.raises(ValueError):
        recover(body, {8:fields[8], 12:dict(LONG,target='Other')})
    # Storing through this address would require its own write proof.
    with pytest.raises(ValueError):
        recover(body.replace(bytes.fromhex('2003280200'), bytes.fromhex('200341053602004100')))


def test_throw_preserves_the_exception_instance_and_requires_its_method_info():
    exception = dict(type='Problem', storage='reference', identity='18:7', typeDefinitionIndex=7, name='problem')
    body = bytes.fromhex('00200041202802001009000b')
    def run(index=4, subtype=True, code=body):
        return lower(code, {}, [exception], VOID, static=True, object_abi=True, source_method=4, exception_root=2,
                     receiver_compatible=lambda i, j: subtype and (i,j)==(7,2),
                     resolve_usage=lambda _: dict(kind='method-definition', metadataMethodIndex=index),
                     runtime_check=lambda key: dict(kind='raise-exception',sourceHelper={'functionIndex':9}) if key==('direct',9,0) else None)
    assert 'throw @problem;' in run()['source']
    for kwargs in ({'index':3}, {'subtype':False}, {'code':body[:-2]+b'\x0b'}):
        with pytest.raises(ValueError):
            run(**kwargs)


def test_open_nested_argument_does_not_change_a_class_into_a_value():
    var = dict(typeKind=19, genericParameterIndex=3, genericContainerIndex=8, number=0)
    cls = dict(typeKind=21, definition=dict(typeKind=18, typeDefinitionIndex=12), arguments=[var])
    def ref(t):
        return t.get('definition', {}).get('typeKind') == 18
    assert reference_representation(cls, ref)
    assert not reference_representation(dict(cls, definition=dict(typeKind=17, typeDefinitionIndex=12)), ref)
    assert not reference_representation(var, ref)
    assert not reference_representation(dict(cls, arguments=[dict(var, byRef=True)]), ref)


def test_float_getter_has_only_the_receiver_load_and_return():
    from grea.recovery.code.wasm.wasm_value_abi import float_getter_offset
    for tail in ('0b', '0f0b'):
        assert float_getter_offset(bytes.fromhex('0020002a020c' + tail)) == 12
    for body in ('0020012a020c0b', '0020002a010c0b', '0020002a020c10020b', '01017f20002a020c0b'):
        assert float_getter_offset(bytes.fromhex(body)) is None


def test_byref_frame_slot_keeps_its_value_type_on_a_later_store():
    ref = dict(type='string', storage='reference', identity='string')
    target = dict(metadataMethodIndex=8, name='Fill', owner='Store', static=True, parameters=[dict(ref, byRef='out')],
                  result=VOID, evidence={})
    # Fill(out slot); slot = value; return slot;
    body = bytes.fromhex('01017f230041106b22022400200241001008200220003602002002280200200241106a24000f0b')
    result = lower(body, {}, [dict(ref,name='value')], ref, static=True, object_abi=True, calls={('direct',8,0):target})
    assert 'Store.@Fill(out greaSlot0);' in result['source']
    assert 'greaSlot0 = @value;' in result['source']


def test_iterator_disposal_keeps_dispatch_and_rejects_frame_escape():
    from grea.recovery.code.wasm.wasm_iterator_cleanup import ITERATOR_CLEANUP, rewrite
    fp, this, load, store = (0x20,1), (0x20,0), 0x28, 0x36
    dispatch = [(0x02,), (0x02,), this, (load,2,8), (0x0e,(0,1,0),1), (0x0b,)]
    ctx = [fp,fp,(0x41,28),(0x6a,),(store,2,8),fp,(0x41,0),(store,2,16),
           fp,fp,(load,2,8),(store,2,20),fp,(0x41,20),(0x6a,),(0x21,0),
           this,(load,2,0),(load,2,0),this,(0x10,4),fp,(load,2,16),(0x21,0),this,
           (0x04,),this,(0x10,3),(0x00,),(0x0b,),fp,(load,2,28),(0x21,0)]
    clean = [(0x0b,),fp,(load,2,28),(0x41,-2),(store,2,8),(0x0b,)]
    body = [fp,this,(store,2,28)] + dispatch + ctx + clean
    frame = dict(local=1,size=32)
    bind = lambda fn: dict(metadataMethodIndex=8,nativeName='Clean') if fn == 4 else None
    normalized, facts = rewrite(body, frame, bind)
    assert normalized == dispatch + [(ITERATOR_CLEANUP,), (0x0b,),this,(0x41,-2),(store,2,8),(0x0b,)]
    assert facts['metadataMethodIndex'] == 8 and facts['frameOffsets'] == [28,8,16,20]
    for invalid in (body[:-len(clean)-3]+clean, body[:-1]+[fp,(0x10,8),(0x0b,)],
                    [r if r != (store,2,16) else (store,2,20) for r in body]):
        assert rewrite(invalid, frame, bind) == (invalid, None)
    assert rewrite(body, frame, lambda _: None) == (body, None)
