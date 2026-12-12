import pytest
from grea.recovery.code.wasm.wasm_record_codec import BufferCall
from grea.recovery.code.wasm.wasm_record_structures import lower, initialize, RecordCall, entry_reads, instructions, address, Expr
from recovery.code.wasm.test_wasm_forwarders import leb


def const(n):return b'\x41'+leb(n)
def get(n):return b'\x20'+bytes([n])
def set_(n):return b'\x21'+bytes([n])
READ=[BufferCall('direct',11,0,'read','int','readInt32')]
FIELDS={8:('int[]','Items')}
ACCESS=get(1)+get(0)+b'\x28\x02\x08'+get(3)+const(2)+b'\x74\x6a'+const(16)+b'\x6a'+const(0)+b'\x10\x0b'
LOOP=b'\0'+const(0)+set_(3)+b'\x02\x40\x03\x40'+get(3)+const(3)+b'\x48\x04\x40'+ACCESS+set_(2)+get(2)+b'\x0d\x02'+get(3)+const(1)+b'\x6a'+set_(3)+b'\x0c\x01\x0b\x0b'+const(0)+set_(2)+b'\x0b'+get(2)+b'\x0f\x0b'


def recover(body,fields=FIELDS,calls=READ,records=()):
    return lower(body,fields,calls,list(records),'read',error_type='Error.Code',buffer_name='buffer',version_name='version',stack_name='context')


def test_fixed_array_loop_has_typed_access_and_exact_early_error_branch():
    r=recover(LOOP);assert r['loops']==1
    assert 'buffer.readInt32(out this.@Items[greaLocal3])'in r['source']
    assert 'if (greaLocal2 != 0) goto greaLabel1;'in r['source']
    assert 'return (Error.Code)(greaLocal2);'in r['source']


def test_deep_nested_dispatch_preserves_every_branch_target_within_its_budget():
    from grea.recovery.code.wasm.wasm_exception_regions import flatten
    from grea.recovery.code.wasm.wasm_record_structures import MAX_CONTROL_DEPTH, tree
    def nested(depth):
        return [(0x02,)] * depth + [(0x0c, depth-1)] + [(0x0b,)] * (depth+1)
    for depth in (38,MAX_CONTROL_DEPTH):
        code=nested(depth)
        assert flatten(tree(code))+[(0x0b,)]==code
    with pytest.raises(ValueError,match='nesting exceeded'):
        tree(nested(MAX_CONTROL_DEPTH+1))


def test_wide_switch_uses_distinct_case_labels_for_depth_and_instruction_credit():
    from grea.recovery.code.wasm.wasm_exception_regions import flatten
    from grea.recovery.code.wasm.wasm_inspection import leb as unsigned
    from grea.recovery.code.wasm.wasm_record_structures import MAX_CONTROL_DEPTH, MAX_RECORD_INSTRUCTIONS, tree

    cases = MAX_CONTROL_DEPTH + 10
    table = b'\x0e' + unsigned(cases-1) + b''.join(unsigned(i) for i in range(cases))
    # A selector followed by a large case body and several empty sibling cases.
    body = (b'\0' + b'\x02\x40' * cases + get(0) + table + b'\x0b'
            + (get(0) + b'\x1a') * (MAX_RECORD_INSTRUCTIONS // 2) + b'\x0b' * cases)
    with pytest.raises(ValueError, match='instruction budget'):
        instructions(body, object_abi=True)
    code, _ = instructions(body, object_abi=True, wide_switch=True)
    assert flatten(tree(code, wide_switch=True)) + [(0x0b,)] == code
    with pytest.raises(ValueError, match='nesting exceeded'):
        tree(code)
    # Repeating one target, including the default, does not earn per-case credit.
    repeated = body.replace(table, b'\x0e' + unsigned(cases-1) + b'\0' * cases)
    with pytest.raises(ValueError, match='instruction budget'):
        instructions(repeated, object_abi=True, wide_switch=True)


def test_deep_control_away_from_switch_keeps_original_nesting_limit():
    from grea.recovery.code.wasm.wasm_record_structures import MAX_CONTROL_DEPTH, MAX_SWITCH_BLOCKS, tree

    count = MAX_CONTROL_DEPTH + 1
    def ladder(n):
        return [(0x02,)] * n + [(0x20, 0), (0x0e, tuple(range(n-1)), n-1)] + [(0x0b,)] * n
    unrelated = [(0x04,)] * count + [(0x0b,)] * count
    with pytest.raises(ValueError, match='nesting exceeded'):
        tree(ladder(count) + unrelated + [(0x0b,)], wide_switch=True)
    with pytest.raises(ValueError, match='nesting exceeded'):
        tree(ladder(MAX_SWITCH_BLOCKS + 1) + [(0x0b,)], wide_switch=True)


@pytest.mark.parametrize('old,new',[(const(16)+b'\x6a',const(12)+b'\x6a'),(const(2)+b'\x74',const(1)+b'\x74'),(b'\x0d\x02',b'\x0d\x05'),(b'\x10\x0b',b'\x10\x0c')])
def test_wrong_header_stride_branch_or_helper_is_refused(old,new):
    with pytest.raises(ValueError):recover(LOOP.replace(old,new))


def test_unsigned_version_comparison_keeps_original_parameter():
    body=b'\0'+get(2)+const(10)+b'\x49\x04\x40'+const(-7)+b'\x0f\x0b'+const(0)+b'\x0f\x0b'
    r=recover(body);assert r['branches']==1
    assert 'unchecked((int)version)'in r['source']and 'unchecked((uint)(greaLocal2))'in r['source']
    assert 'return (Error.Code)(-7);'in r['source']


def test_nested_call_ignores_poison_only_with_callee_parameter_evidence():
    body=b'\0'+get(0)+b'\x28\x02\x08'+get(1)+const(1)+get(1)+get(1)+b'\x10\x0c\x0f\x0b'
    fields={8:('Example.Child','Child')}
    binding=RecordCall('direct',12,0,'Example.Child','unpack',False)
    assert 'this.@Child.unpack(buffer, unchecked((uint)(1)), null)'in recover(body,fields,records=[binding])['source']
    with pytest.raises(ValueError):recover(body,fields,records=[RecordCall('direct',12,0,'Example.Child','unpack',True)])
    with pytest.raises(ValueError):recover(body,fields,records=[RecordCall('direct',12,0,'Example.Other','unpack',False)])
    with pytest.raises(ValueError):recover(body,fields,records=[RecordCall('direct',12,0,'Example.Child','pack',False)])


def test_entry_reads_does_not_assume_conditional_writes_happened():
    assert 3 not in entry_reads(LOOP)
    body=b'\0'+get(2)+b'\x04\x40'+const(0)+set_(3)+b'\x0b'+get(3)+b'\x0f\x0b'
    assert 3 in entry_reads(body)


def test_source_array_allocation_identity_and_length_are_required():
    guard=const(40)+b'\x2d\0\0\x45\x04\x40'+const(80)+b'\x10\x05'+const(40)+const(1)+b'\x3a\0\0\x0b'
    body=b'\0'+guard+get(0)+const(80)+b'\x28\x02\0'+const(3)+b'\x10\x06\x36\x02\x08\x0b'
    usage=lambda _:dict(kind='type-info',type=dict(name='int[]'))
    args=dict(fields=FIELDS,helpers=dict(initializeMetadata=5,newArray=6),resolve_usage=usage,constructors={})
    assert initialize(body,**args)['source']=='this.@Items = new int[3];'
    with pytest.raises(ValueError):initialize(body,**dict(args,resolve_usage=lambda _:dict(kind='type-info',type=dict(name='uint[]'))))
    with pytest.raises(ValueError):initialize(body.replace(const(3)+b'\x10',const(-1)+b'\x10'),**args)
    with pytest.raises(ValueError):initialize(body,**dict(args,helpers={}))


def test_extra_bytes_and_unmapped_memory_writes_are_refused():
    with pytest.raises(ValueError):recover(LOOP+b'\x01')
    with pytest.raises(ValueError):recover(b'\0'+get(0)+const(0)+b'\x36\x02\x08'+const(0)+b'\x0b')
    for n in range(len(LOOP)):
        with pytest.raises((ValueError,IndexError)):recover(LOOP[:n])


def test_packed_integer_bits_preserve_float_initializers():
    from grea.recovery.code.wasm.wasm_record_structures import data_initializer
    # One i64 local; 1.0f and 0.5f packed into low/high words.
    body=b'\1\1\x7e\x42'+leb(0x3f0000003f800000)+set_(2)+get(0)+get(2)+b'\xa7\x36\x02\x08'+get(0)+get(2)+b'\x42'+leb(32)+b'\x88\xa7\x36\x02\x0c\x0b'
    fields={8:('float','X'),12:('float','Y')}
    r=data_initializer(body,fields,{},None,[])
    assert r['source']=='this.@X = 1.0f;\nthis.@Y = 0.5f;'
    with pytest.raises(ValueError):data_initializer(body,fields,{},None,[('int','arg')])


def test_constructor_argument_store_and_unknown_call_rejection():
    from grea.recovery.code.wasm.wasm_record_structures import data_initializer
    body=b'\0'+get(0)+get(1)+b'\x36\x02\x08\x0b'
    assert data_initializer(body,{8:('string','Path')},{},None,[('string','path')])['source']=='this.@Path = path;'
    with pytest.raises(ValueError):data_initializer(body,{8:('int','Path')},{},None,[('string','path')])
    with pytest.raises(ValueError):data_initializer(body[:-1]+b'\x10\x07\x0b',{8:('string','Path')},{},None,[('string','path')])


def test_object_array_allocations_are_distinct_and_source_bound():
    guard=const(40)+b'\x2d\0\0\x45\x04\x40'+const(80)+b'\x10\x05'+const(84)+b'\x10\x05'+const(40)+const(1)+b'\x3a\0\0\x0b'
    allocate=get(0)+const(80)+b'\x28\x02\0'+const(3)+b'\x10\x06\x36\x02\x08'
    loop=get(0)+set_(1)+const(0)+set_(0)+b'\x03\x40'+get(0)+const(3)+b'\x48\x04\x40'+get(1)+b'\x28\x02\x08'+set_(2)+const(84)+b'\x28\x02\0\x10\x07'+set_(3)+get(2)+get(3)+b'\x10\x08'+get(2)+get(0)+const(2)+b'\x74\x6a'+get(3)+b'\x36\x02\x10'+get(0)+const(1)+b'\x6a'+set_(0)+b'\x0c\x01\x0b\x0b'
    body=b'\1\2\x7f'+guard+allocate+loop+b'\x0b'
    args=dict(fields={8:('Example.Child[]','Items')},helpers=dict(initializeMetadata=5,newArray=6,newObject=7,arrayTypeCheck=8),resolve_usage=lambda at:dict(kind='type-info',type=dict(name='Example.Child[]'if at==80 else'Example.Child')),constructors={},empty_constructors={'Example.Child'})
    r=initialize(body,**args);assert 'new Example.Child[3]'in r['source']and '] = new Example.Child();'in r['source']
    assert r['operations'][-1]['initializedElements']==3
    with pytest.raises(ValueError):initialize(body,**dict(args,empty_constructors=set()))
    with pytest.raises(ValueError):initialize(body.replace(b'\x10\x08',b'\x10\x09'),**args)


def test_copy_ref_target_preserves_bit_width_and_refuses_cross_field_copy():
    from grea.recovery.code.wasm.wasm_record_structures import copy_fields
    guard=const(40)+b'\x2d\0\0\x45\x04\x40'+const(80)+b'\x10\x05'+const(40)+const(1)+b'\x3a\0\0\x0b'
    allocation=get(1)+b'\x28\x02\0'+set_(2)+get(2)+b'\x45\x04\x40'+get(1)+const(80)+b'\x28\x02\0\x10\x07\x36\x02\0'+get(1)+b'\x28\x02\0'+set_(2)+b'\x0b'
    body=b'\0'+guard+allocation+get(2)+get(0)+b'\x2f\x01\x08\x3b\x01\x08\x0b'
    args=dict(fields={8:('short','Value')},helpers=dict(initializeMetadata=5,newObject=7),resolve_usage=lambda _:dict(kind='type-info',type=dict(name='Example.Row')),owner='Example.Row',parameter='other',empty_constructors={'Example.Row'})
    assert copy_fields(body,**args)['source']=='if (other == null) other = new Example.Row();\nother.@Value = this.@Value;'
    with pytest.raises(ValueError):copy_fields(body.replace(b'\x3b\x01\x08',b'\x3b\x01\x0c'),**args)
    with pytest.raises(ValueError):copy_fields(body,**dict(args,empty_constructors=set()))


def test_array_touch_does_not_turn_access_into_empty_success():
    from grea.recovery.code.wasm.wasm_record_structures import array_touches
    body=b'\0'+const(0)+set_(1)+b'\x03\x40'+get(1)+const(3)+b'\x48\x04\x40'+get(0)+b'\x28\x02\x08'+get(1)+const(2)+b'\x74\x6a\x28\x02\x10\x1a'+get(1)+const(1)+b'\x6a'+set_(1)+b'\x0c\x01\x0b\x0b\x0b'
    r=array_touches(body,{8:('Example.Child[]','Items')});assert '_ = this.@Items['in r['source']
    with pytest.raises(ValueError):array_touches(body.replace(b'\x28\x02\x10',b'\x28\x02\x0c'),{8:('Example.Child[]','Items')})
