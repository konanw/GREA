import hashlib
import pytest
from grea.recovery.code.wasm.wasm_array_initializers import allocation_initializer, constant_lengths, rectangular_initializer
from grea.recovery.code.wasm.wasm_state_ir import lower


TAIL = [(0x21, 2), (0x20, 2), (0x41, 40), (0x28, 2, 0), (0x41, 0), (0x10, 7)]
CALLEE = dict(arrayInitializer=True, metadataMethodIndex=17, evidence=dict(sha256='a'*64))


def field_blob(data):
    return dict(kind='static-array-blob', metadataFieldIndex=4, bytes=len(data),
                hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())


@pytest.mark.parametrize(('element','data','expected'), [
    ('bool', b'\x00\x01', 'false, true'), ('sbyte', b'\x80\x7f', '-128, 127'),
    ('short', b'\x00\x80', '-32768'), ('char', b'\xff\xff', '(char)65535'),
    ('ulong', b'\xff'*8, '18446744073709551615UL'), ('float', bytes.fromhex('00000080'), '0x80000000u'),
    ('double', bytes.fromhex('010000000000f87f'), '0x7ff8000000000001UL')])
def test_static_field_payload_is_decoded_in_source_byte_order(element, data, expected):
    count=2 if element in ('bool','sbyte') else 1
    expression,proof=allocation_initializer(TAIL,element,count,{('direct',7,0):CALLEE},lambda _:field_blob(data))
    assert expected in expression
    assert proof['metadataMethodIndex']==17 and proof['metadataFieldIndex']==4
    assert proof['payloadSha256']==hashlib.sha256(data).hexdigest()


def test_unrelated_lookahead_and_unproved_payloads_are_not_consumed():
    def unknown(_):
        raise ValueError('unbound')
    blob=field_blob(b'\0\1')
    calls={('direct',7,0):CALLEE}
    for tail in (TAIL[:-1], [*TAIL[:1],(0x20,3),*TAIL[2:]], [*TAIL[:-1],(0x11,7,0)]):
        assert allocation_initializer(tail,'byte',2,calls,lambda _:blob) is None
    for targets,usage in ((unknown,lambda _:blob),(calls,unknown),({('direct',7,0):dict(CALLEE,callAdapter=True)},lambda _:blob)):
        assert allocation_initializer(TAIL,'byte',2,targets,usage) is None
    for element,count,invalid in [('int',2,blob),('byte',2,dict(blob,sha256='0'*64)),('bool',1,field_blob(b'\xff'))]:
        with pytest.raises(ValueError):allocation_initializer(TAIL,element,count,calls,lambda _:invalid)


def test_object_ir_emits_one_allocation_and_retains_its_local_identity():
    # Allocate two signed integers, initialize from FieldInfo, then return the very same local.
    body=bytes.fromhex('01017f4120280200410210062102200241282802004100100720020b')
    values={32:dict(kind='type-info',type=dict(name='int[]')),40:field_blob(bytes.fromhex('ffffffff01000000'))}
    result=lower(body,{},[],dict(storage='reference',identity='array:int[]',type='int[]'),
                 object_abi=True,static_fields={},resolve_usage=values.__getitem__,
                 allocators={('direct',6,0):dict(kind='array',sourceHelper=dict(sha256='c'*64))},
                 calls={('direct',7,0):CALLEE})
    assert result['source'].count('new int[] { -1, 1 }')==1
    assert 'return ' in result['source'] and result['dependenciesNotClaimedRestored']==[17]
    assert any(op['kind']=='static-array-initializer' for op in result['stateIR']['operations'])


def test_rectangular_lengths_are_the_constants_stored_right_before_the_allocation_operands():
    fp=(0x20,1)
    klass=[(0x41,100),(0x28,2,0)]
    at8=[fp,(0x41,8),(0x6a,)]
    wide=[fp,(0x42,(4<<32)|5),(0x37,3,8)]
    assert constant_lengths([(0x20,0),*wide,*klass,*at8],1,8,2)==[5,4]
    words=[fp,(0x41,3),(0x36,2,4),fp,(0x41,2),(0x36,2,0),fp,(0x41,6),(0x36,2,8)]
    assert constant_lengths([*words,*klass,fp],1,0,3)==[2,3,6]
    assert constant_lengths([*words,*klass,fp,(0x41,0),(0x6a,)],1,0,3)==[2,3,6]
    for rows,at,rank in (
            ([*wide,*klass,fp],8,2),                                   # the address is not the stored range
            ([*wide,(0x20,0),*klass,*at8],8,2),                        # another operand between the stores and the class
            ([*wide,*klass,(0x20,2),(0x41,8),(0x6a,)],8,2),            # lengths read through another local
            ([fp,(0x20,3),(0x36,2,8),fp,(0x41,4),(0x36,2,12),*klass,*at8],8,2),   # a length that is not a constant
            ([fp,(0x41,5),(0x36,2,8),*klass,*at8],8,2),                # one length is missing
            ([fp,(0x41,5),(0x36,2,8),fp,(0x41,4),(0x36,2,8),*klass,*at8],8,2),    # the same word twice
            ([fp,(0x41,5),(0x36,2,8),fp,(0x41,4),(0x36,2,16),*klass,*at8],8,2),   # a store outside the range
            ([fp,(0x41,0),(0x36,2,8),fp,(0x41,4),(0x36,2,12),*klass,*at8],8,2),   # an empty dimension
            ([fp,(0x41,-1),(0x36,2,8),fp,(0x41,4),(0x36,2,12),*klass,*at8],8,2)):
        assert constant_lengths(rows,1,at,rank) is None


def test_rectangular_payload_is_nested_in_row_major_order():
    data=b''.join(n.to_bytes(4,'little') for n in range(1,7))
    calls={('direct',7,0):CALLEE}
    expression,proof=rectangular_initializer(TAIL,'int',[2,3],calls,lambda _:field_blob(data))
    assert expression=='new int[,] { { 1, 2, 3 }, { 4, 5, 6 } }'
    assert proof['lengths']==[2,3] and proof['count']==6 and proof['payloadSha256']==hashlib.sha256(data).hexdigest()
    cube,_=rectangular_initializer(TAIL,'byte',[2,1,2],calls,lambda _:field_blob(b'\1\2\3\4'))
    assert cube=='new byte[,,] { { { 1, 2 } }, { { 3, 4 } } }'
    assert rectangular_initializer(TAIL[:-1],'int',[2,3],calls,lambda _:field_blob(data)) is None
    with pytest.raises(ValueError):
        rectangular_initializer(TAIL,'int',[2,2],calls,lambda _:field_blob(data))


def test_object_ir_folds_a_rectangular_allocation_and_its_static_payload():
    data=b''.join(n.to_bytes(4,'little',signed=True) for n in (-1,2,3,4,5,6))
    values={100:dict(kind='type-info',type=dict(typeKind=20,name='int[,]',rank=2)),40:field_blob(data)}
    # this = local 0, MethodInfo = local 1, frame pointer = local 2, the array = local 3
    frame='01027f 230041106b 2102 2002 2400'
    lengths='2002 4102 360200 2002 4103 360204'
    allocate='41e400 280200 2002 1005 2103'
    tail='2003 4128 280200 4100 1007'
    finish='2003 2002 4110 6a 2400 0b'
    def run(body,**extra):
        options=dict(object_abi=True,static_fields={},resolve_usage=values.__getitem__,calls={('direct',7,0):CALLEE},
                     allocators={('direct',5,0):dict(kind='rectangular-array',sourceHelper=dict(sha256='c'*64),runtimeTarget=dict(functionIndex=8))})
        return lower(bytes.fromhex(body),{},[],dict(storage='reference',identity='array:int[,]',type='int[,]'),**(options|extra))
    result=run(frame+lengths+allocate+tail+finish)
    assert result['source'].count('new int[,] { { -1, 2, 3 }, { 4, 5, 6 } }')==1 and 'return ' in result['source']
    proof,=[op for op in result['stateIR']['operations'] if op['kind']=='static-array-initializer']
    assert proof['lengths']==[2,3] and result['dependenciesNotClaimedRestored']==[17]
    # Without the initializer call the allocation keeps the lengths it reads from the frame.
    plain=run(frame+lengths+allocate+finish)
    assert 'new int[unchecked((int)(' in plain['source'] and '{ {' not in plain['source']
    assert not [op for op in plain['stateIR']['operations'] if op['kind']=='static-array-initializer']
    # The payload has to be exactly the product of the lengths.
    with pytest.raises(ValueError,match='differs from its original field payload'):
        run(frame+lengths.replace('4103','4104')+allocate+tail+finish)
