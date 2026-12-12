"""State recovery rejects ambiguous types/control flow before native adoption."""
import pytest
from grea.recovery.code.wasm.wasm_state_methods import scalar, struct_accessor, resource_transition
from recovery.code.wasm.test_wasm_forwarders import leb


def field(storage='reference',identity='owner',name='Value',type='Example.Node'):
    return dict(storage=storage,identity=identity,target=name,type=type)


def test_reference_accessor_preserves_identity_and_escapes_parameter():
    fields={8:field()};p=[dict(identity='owner',name='event')]
    assert scalar(bytes.fromhex('0020002802080b'),fields,[],'owner')['source']=='return this.@Value;'
    assert scalar(bytes.fromhex('00200020013602080b'),fields,p,'void')['source']=='this.@Value = @event;'
    for identity in ['int','other-class','struct']:
        with pytest.raises(ValueError):scalar(bytes.fromhex('00200020013602080b'),fields,[dict(p[0],identity=identity)],'void')
    with pytest.raises(ValueError):scalar(bytes.fromhex('0020002802080b'),fields,[],'different-result')


@pytest.mark.parametrize('body',['00200028020c0b','0020002d00080b','00200020013802080b','00200020023602080b','00200020013601080b'])
def test_unknown_field_width_alignment_and_method_info_are_refused(body):
    with pytest.raises((ValueError,IndexError)):scalar(bytes.fromhex(body),{8:field()},[dict(identity='owner',name='value')],'void')


def test_constructor_store_order_null_master_and_empty_evidence():
    fields={8:field(),12:field(identity='string',type='string',name='Path')}
    b=bytes.fromhex('00200020013602082000200128020c36020c0b')
    code=scalar(b,fields,[dict(identity='owner',name='master')],'void',constructor=True)['source']
    assert code=='this.@Value = @master;\nthis.@Path = @master.@Path;'
    assert scalar(bytes.fromhex('000b'),{},[],'void',constructor=True)['kind']=='empty-constructor'
    assert scalar(bytes.fromhex('000b'),{},[],'void')['kind']=='source-noop'
    with pytest.raises(ValueError):scalar(b,fields,[dict(identity='other',name='master')],'void',constructor=True)


@pytest.mark.parametrize('value',[0,1,2,-1,256])
def test_constructor_bool_constants_are_canonical(value):
    b=b'\0\x20\0\x41'+leb(value)+b'\x3a\0\x08\x0b'
    if value in (0,1):assert scalar(b,{8:field('bool','bool',type='bool')},[],'void',constructor=True)['source'].endswith(('true;'if value else'false;'))
    else:
        with pytest.raises(ValueError):scalar(b,{8:field('bool','bool',type='bool')},[],'void',constructor=True)


def test_enum_predicate_keeps_exact_integer_comparison():
    b=bytes.fromhex('0020002802204105460b');fields={32:field('enum','enum-1',type='Example.State')}
    assert scalar(b,fields,[],'bool')['source']=='return unchecked((int)this.@Value) == 5;'
    with pytest.raises(ValueError):scalar(b,{32:field()},[],'bool')


def packed(words=3,getter=True):
    source=12 if getter else 0;dest=0 if getter else 12;b=bytearray.fromhex('01017e')
    for offset in range(0,words-1,2):
        for n in range(2):b.extend(bytes.fromhex('20012802')+bytes([source+4*(offset+n)])+b'\xad')
        b.extend(bytes.fromhex('422086842103'))
        for half in range(2):b.extend(bytes.fromhex('20002003'if half==0 else'20002003422088')+bytes.fromhex('a73602')+bytes([dest+4*(offset+half)]))
    if words%2:b.extend(bytes.fromhex('200020012802')+bytes([source+4*(words-1)])+bytes.fromhex('3602')+bytes([dest+4*(words-1)]))
    return bytes(b)+b'\x0b'


@pytest.mark.parametrize('words,typename',[(2,'Vector2'),(3,'Vector3'),(4,'Quaternion'),(4,'Color')])
@pytest.mark.parametrize('getter',[True,False])
def test_full_struct_copy_and_mutation_controls(words,typename,getter):
    b=packed(words,getter);fields={12:field('struct','value-type',type='UnityEngine.'+typename)};args=[]if getter else[dict(identity='value-type',name='value')];result='value-type'if getter else'void'
    assert struct_accessor(b,fields,args,result)['kind']==('struct-getter'if getter else'struct-setter')
    with pytest.raises(ValueError):struct_accessor(b,fields,args,'other-result')
    with pytest.raises(ValueError):struct_accessor(b.replace(b'\x28\x02',b'\x28\x01',1),fields,args,result)
    for cut in range(len(b)):
        with pytest.raises((ValueError,IndexError)):struct_accessor(b[:cut],fields,args,result)


def test_record_copy_uses_the_complete_proved_payload_for_a_user_value_type():
    fields={12:field('struct','17:4',type='Example.Measures')}
    assert struct_accessor(packed(3,True),fields,[],'17:4',payload_words=3)['fields']==[12]
    with pytest.raises(ValueError):struct_accessor(packed(2,True),fields,[],'17:4',payload_words=3)
    with pytest.raises(ValueError):struct_accessor(packed(3,True),fields,[],'17:4')


REPLACE=bytes.fromhex('00200028021c2102200220014704402000411c6a21002002044041072002100b200041003602000b200020013602000b0b')
DISPOSE=bytes.fromhex('00200028021c21012001044041072001100b2000411c6a41003602000b200041053602200b')
FIELDS={28:field(identity='request'),32:field('enum','state',name='State',type='Example.State')}
BIND=dict(slot=7,functionIndex=11,fieldOffset=28,method='Dispose',stateOffset=32,stateValue=5)


@pytest.mark.parametrize('body,args',[(REPLACE,[dict(identity='request',name='request')]),(DISPOSE,[])])
def test_resource_identity_dispose_order_exceptions_and_reentrancy_are_preserved(body,args):
    source=resource_transition(body,FIELDS,args,'void',BIND)['source']
    assert 'object.ReferenceEquals(greaPrevious, null)'in source
    assert source.index('greaPrevious.Dispose()')<source.index('this.@Value = null')
    if args:assert 'object.ReferenceEquals(greaPrevious, @request)'in source
    else:assert source.index('this.@Value = null')<source.index('this.@State =')
    for key,value in [('slot',6),('functionIndex',12),('fieldOffset',24),('method','Bad.Name')]:
        with pytest.raises(ValueError):resource_transition(body,FIELDS,args,'void',dict(BIND,**{key:value}))
    with pytest.raises(ValueError):resource_transition(body.replace(b'\x10\x0b',b'\x10\x0c'),FIELDS,args,'void',BIND)
    for cut in range(len(body)):
        with pytest.raises((ValueError,IndexError)):resource_transition(body[:cut],FIELDS,args,'void',BIND)


def test_fluent_writes_preserve_order_and_require_returning_original_receiver():
    f={8:field('uint','uint','Id','uint'),12:field('bool','bool','Enabled','bool')};p=[dict(identity='uint',name='id')]
    b=bytes.fromhex('0020002001360208200041003a000c20000f0b')
    r=scalar(b,f,p,'owner');assert r['kind']=='fluent-stores';assert r['source']=='this.@Id = @id;\nthis.@Enabled = false;\nreturn this;'
    for bad in [b.replace(bytes.fromhex('20000f0b'),bytes.fromhex('20010f0b')),b[:-1],b+b'\x01',b.replace(bytes.fromhex('3a000c'),bytes.fromhex('36020c'))]:
        with pytest.raises((ValueError,IndexError)):scalar(bad,f,p,'owner')
    with pytest.raises(ValueError):scalar(b,f,p,'another-owner')


@pytest.mark.parametrize('bits',[0,0x80000000,1,0x7f800000,0xff800000,0x7fc00017])
def test_f32_literals_keep_source_bits_including_nan_and_negative_zero(bits):
    import struct
    b=b'\0\x20\0\x43'+struct.pack('<I',bits)+bytes.fromhex('38020820000b')
    r=scalar(b,{8:field('float','float',type='float')},[],'owner');assert '%08X'%bits in r['source']
    with pytest.raises(ValueError):scalar(b,{8:field('uint','uint',type='uint')},[],'owner')


def test_nested_writes_require_registered_accessible_member_and_same_type():
    inner=field(identity='callback',name='Callback',type='System.Action');outer=dict(field(identity='options',name='Options'),members={12:inner});b=bytes.fromhex('002000280208200136020c20000b');p=[dict(identity='callback',name='value')]
    assert scalar(b,{8:outer},p,'owner')['source']=='this.@Options.@Callback = @value;\nreturn this;'
    for f in [{8:field()}, {8:dict(outer,members={16:inner})}, {8:dict(outer,members={12:field(identity='different')})}]:
        with pytest.raises((ValueError,IndexError)):scalar(b,f,p,'owner')


def test_proved_noop_literal_and_argument_return_do_not_ignore_extra_effects():
    assert scalar(bytes.fromhex('000f0b'),{},[],'void',static=True)['kind']=='source-noop'
    assert scalar(bytes.fromhex('0041000b'),{},[],'18:7',result_storage='reference')['source']=='return null;'
    assert scalar(bytes.fromhex('0020000b'),{},[dict(identity='string',name='value')],'string',static=True)['source']=='return @value;'
    for b in ['0041010b','0041001a0b','0020002802080b']:
        with pytest.raises((ValueError,IndexError)):scalar(bytes.fromhex(b),{},[],'18:7',static=True,result_storage='reference')


def _word_getter(groups):
    """Encode `local.get 0; local.get 1; [i32.const -k; i32.sub;] i64.load a; i64.store b` groups."""
    def leb(value, signed=False):
        out = bytearray()
        while True:
            byte = value & 0x7f
            value >>= 7
            done = (value == 0 and not byte & 0x40) or (value == -1 and byte & 0x40) if signed else value == 0
            out.append(byte if done else byte | 0x80)
            if done:
                return bytes(out)
    code = bytearray(b'\x00')
    for load, store, bias in groups:
        code += b'\x20\x00\x20\x01'
        if bias:
            code += b'\x41' + leb(-bias, signed=True) + b'\x6b'
        code += b'\x29\x03' + leb(load) + b'\x37\x03' + leb(store)
    return bytes(code + b'\x0b')


def test_word_copy_getter_proves_a_reordered_whole_value_copy():
    from grea.recovery.code.wasm.wasm_state_methods import word_copy_getter
    # EntityTransform.get_position: x, z (+64 through the -64 subtraction form), y.
    body = _word_getter([(48, 0, 0), (0, 16, 64), (56, 8, 0)])
    assert word_copy_getter(body, 24) == 48
    assert word_copy_getter(_word_getter([(8, 0, 0)]), 8) == 8


@pytest.mark.parametrize('groups,size', [
    ([(48, 0, 0), (56, 8, 0)], 24),                # one word missing
    ([(48, 0, 0), (0, 16, 64), (64, 8, 0)], 24),   # y read from the wrong field
    ([(48, 0, 0), (48, 0, 0), (56, 8, 0)], 24),    # one destination stored twice
    ([(0, 0, 0)], 8),                              # object header, not an instance field
    ([(48, 0, 0), (0, 16, 64), (56, 8, 0)], 20),   # not a whole number of words
])
def test_word_copy_getter_rejects_partial_or_foreign_copies(groups, size):
    from grea.recovery.code.wasm.wasm_state_methods import word_copy_getter
    with pytest.raises(ValueError):
        word_copy_getter(_word_getter(groups), size)
