import pytest
from grea.recovery.code.wasm.wasm_record_codec import BufferCall, lift, structured, verify_short_circuit
from recovery.code.wasm.test_wasm_forwarders import leb


def c(n):return b'\x41'+leb(n)
def get(n):return b'\x20'+bytes([n])
def set_(n):return b'\x21'+bytes([n])
def call(offset,limit=None,read=True):
    access=c(offset)+b'\x6a'if read else b'\x28\x02'+bytes([offset])
    return get(1)+get(0)+access+(b''if limit is None else c(limit))+c(0)+b'\x10'+bytes([11 if limit is None else 12])
FIELDS={8:('uint','ID'),12:('string','Name')}
CALLS=[BufferCall('direct',11,0,'read','uint','readUInt32'),BufferCall('direct',12,0,'read','string','readString',True)]
FIRST=call(8)+set_(2)
LAST=call(12,32)+set_(2)
BLOCK=b'\0'+FIRST+b'\x02\x40'+get(2)+b'\x0d\0'+LAST+b'\x0b'+get(2)+b'\x0f\x0b'
IF=b'\0'+FIRST+get(2)+b'\x45\x04\x40'+LAST+b'\x0b'+get(2)+b'\x0f\x0b'


def recover(body,**overrides):
    kwargs=dict(fields=FIELDS,calls=CALLS,direction='read',error_type='E.Code',buffer_name='source')
    kwargs.update(overrides)
    return lift(body,**kwargs)


@pytest.mark.parametrize('body',[BLOCK,IF])
def test_exact_source_read_chain_preserves_order_width_and_limit(body):
    r=recover(body)
    assert r['kind']=='field-codec'
    assert [(x['field'],x['limit'])for x in r['operations']]==[('ID',None),('Name',32)]
    assert 'source.readUInt32(out this.@ID)'in r['source']
    assert 'source.readString(out this.@Name, 32)'in r['source']
    assert r['source'].count('if ((int)greaResult != 0) return greaResult;')==2


def test_write_load_kind_is_checked():
    body=b'\0'+call(8,read=False)+b'\x0f\x0b'
    calls=[BufferCall('direct',11,0,'write','uint','writeUInt32')]
    assert recover(body,calls=calls,direction='write')['operations'][0]['field']=='ID'
    with pytest.raises(ValueError):recover(body.replace(b'\x28\x02',b'\x2e\x01'),calls=calls,direction='write')


def test_constant_enum_preserves_nonimplementation_error():
    r=recover(b'\0'+c(-25)+b'\x0f\x0b')
    assert r['source']=='return (E.Code)-25;' and r['operations']==[]


@pytest.mark.parametrize('body',[
    IF.replace(b'\x45\x04\x40',b'\x04\x40'), # inverted success guard
    BLOCK.replace(b'\x0d\0',b'\x01\x01'), # consumes/executes past error
    b'\0'+FIRST+LAST+get(2)+b'\x0f\x0b', # unconditional second call
    b'\0'+get(3)+b'\x04\x40'+FIRST+b'\x0b'+get(2)+b'\x0f\x0b', # input-dependent gate
    b'\0'+c(5)+set_(0)+FIRST+get(2)+b'\x0f\x0b', # reassigned receiver
    b'\0'+c(5)+set_(1)+FIRST+get(2)+b'\x0f\x0b', # reassigned buffer
    BLOCK.replace(b'\x10\x0c',b'\x10\x0d'), # unknown helper
    BLOCK.replace(c(12)+b'\x6a',c(16)+b'\x6a'), # unknown field
    BLOCK.replace(get(2)+b'\x0f',c(0)+b'\x0f'), # swallowed error
    BLOCK+b'\x01', # extra bytes
])
def test_refuses_unproved_control_identity_or_effect(body):
    with pytest.raises(ValueError):recover(body)


def test_indirect_type_and_table_are_part_of_call_identity():
    body=b'\0'+call(8).replace(b'\x10\x0b',c(333)+b'\x11\x04\0')+b'\x0f\x0b'
    calls=[BufferCall('indirect',333,4,'read','uint','readUInt32')]
    assert recover(body,calls=calls)['kind']=='field-codec'
    with pytest.raises(ValueError):recover(body.replace(b'\x11\x04\0',b'\x11\x04\1'),calls=calls)


def test_symbolic_error_identity_not_just_error_boolean():
    # A branch that returns a fixed -11 instead of the actual error must fail.
    with pytest.raises(ValueError):
        verify_short_circuit([('operation',0),(0x21,2),(0x20,2),(0x04,[(0x41,-11),(0x0f,)],[]),(0x41,0)],1)


def test_many_fields_all_first_failure_paths():
    nodes=[('operation',0),(0x21,2)]
    inner=[]
    for i in range(1,100):inner += [(0x20,2),(0x0d,0),('operation',i),(0x21,2)]
    nodes += [(0x02,inner,[]),(0x20,2),(0x0f,)]
    verify_short_circuit(nodes,100)
    with pytest.raises(ValueError):verify_short_circuit(nodes,99)


def test_all_truncated_bodies_fail_and_temporary_name_is_explicit():
    for end in range(len(BLOCK)):
        with pytest.raises((ValueError,IndexError)):recover(BLOCK[:end])
    assert 'E.Code greaResult_;'in recover(BLOCK,local_name='greaResult_')['source']


def test_invalid_i32_and_out_of_range_local_rejected():
    with pytest.raises(ValueError,match='i32'):recover(b'\0'+c(2**31)+b'\x0b')
    with pytest.raises(ValueError,match='local index'):recover(BLOCK.replace(b'\x21\x02',b'\x21\x05').replace(get(2),get(5)))
