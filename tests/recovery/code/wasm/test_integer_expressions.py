import pytest
from grea.recovery.code.wasm.integer_expressions import emit_i32


def test_stack_order_and_rotate_are_not_c_like_operator_precedence():
    row=emit_i32(bytes.fromhex('2000200120026a6b'),{0:'a',1:'b',2:'c'})
    assert row['statements']==['int _grea_i0 = unchecked((b + c));','int _grea_i1 = unchecked((a - _grea_i0));']
    for op,first,second in [('77','<<','>>'),('78','>>','<<')]:
        row=emit_i32(bytes.fromhex('20004104'+op),{0:'value'})
        assert row['statements']==['int _grea_i0 = unchecked((int)(((uint)value '+first+' (4 & 31)) | ((uint)value '+second+' ((-(4)) & 31))));']
    row=emit_i32(bytes.fromhex('2000200176'),{0:'value',1:'count'})
    assert row['statements']==['int _grea_i0 = unchecked((int)((uint)value >> (count & 31)));']


def test_array_load_requires_exact_layout_and_reads_element_once():
    layout=dict(objectLocal=0,fieldOffset=8,dataOffset=16,field='_keys')
    row=emit_i32(bytes.fromhex('200028020828021420014104776a'),{1:'value'},array=layout)
    assert row['statements'][:2]==['int[] _grea_a0 = _keys;','int _grea_i1 = _grea_a0[1];']
    assert row['statements'][2].count('value')==2
    assert row['statements'][3]=='int _grea_i3 = unchecked((_grea_i1 + _grea_i2));'
    assert row['operations'][-1]['offset']==len(bytes.fromhex('20002802082802142001410477'))


@pytest.mark.parametrize('raw',['','2000','20002001','200020012100','200020011000','200020016d','200020010b','200041','2000280200','2000280308','200028020828020c','2000280208280211'])
def test_rejects_partial_stack_unknown_memory_and_unsupported_control_flow(raw):
    with pytest.raises(ValueError):emit_i32(bytes.fromhex(raw),{1:'x'},array=dict(objectLocal=0,fieldOffset=8,dataOffset=16,field='keys'))


@pytest.mark.parametrize('parameters',[{True:'a'},{0:'a();'},{0:'a',1:'a'},{0:'_grea_i0'},{0:'@_grea_i0'},{0:'a',1:'@a'}])
def test_rejects_ambiguous_or_unsafe_names(parameters):
    with pytest.raises(ValueError):emit_i32(bytes.fromhex('2000'),parameters)


def test_constant_array_address_bias_is_reviewed_without_pointer_arithmetic_output():
    layout=dict(objectLocal=0,fieldOffset=8,dataOffset=16,field='keys')
    row=emit_i32(bytes.fromhex('200028020841106a280210'),{},array=layout)
    assert row['statements']==['int[] _grea_a0 = keys;','int _grea_i1 = _grea_a0[4];']
    with pytest.raises(ValueError):emit_i32(bytes.fromhex('200028020820016a280210'),{1:'offset'},array=layout)
    with pytest.raises(ValueError):emit_i32(bytes.fromhex('2000280208417c6a280210'),{},array=layout)
    row=emit_i32(bytes.fromhex('2001417c77'),{1:'value'})
    assert '((-(-4)) & 31)' in row['statements'][0]


def test_local_assignment_tracks_values_without_mutating_caller_parameters():
    row=emit_i32(bytes.fromhex('20014105732101200141016a'),{1:'value'})
    assert row['statements']==['int _grea_i0 = unchecked((value ^ 5));','int _grea_i1 = unchecked((_grea_i0 + 1));']
    row=emit_i32(bytes.fromhex('4105220141026a'),{1:'value'})
    assert row['statements']==['int _grea_i0 = unchecked((5 + 2));']
