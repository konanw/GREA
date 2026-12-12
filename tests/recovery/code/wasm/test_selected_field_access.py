import pytest

from grea.recovery.code.wasm.wasm_state_ir import lower


INT = dict(identity='int', storage='int', type='int')
UINT = dict(identity='uint', storage='uint', type='uint')
LONG = dict(identity='long', storage='long', type='long')
BOOL = dict(identity='bool', storage='bool', type='bool')
VOID = dict(identity='void', storage='void', type='void')
RECORD = dict(identity='18:12', storage='reference', type='Record', typeDefinitionIndex=12, name='record')
FIELDS = {offset: dict(INT, target=target) for offset, target in ((8, 'A'), (12, 'B'), (16, 'C'), (20, 'D'))}


def lift(body, result, *, fields=FIELDS, receiver=RECORD, array_element=None):
    params = [receiver, dict(BOOL, name='first'), dict(BOOL, name='second'), dict(INT, name='value')]
    return lower(bytes.fromhex('00 '+body+' 0b'), {}, params, result, static=True, object_abi=True,
                 reference_layout={12: fields}.get, array_element=array_element)


OFFSETS = '4108 410c 2001 1b'
NESTED = OFFSETS+' 4110 4114 2001 1b 2002 1b'


@pytest.mark.parametrize(('opcode', 'expected'), [('340200', ['-1L', '-17L']), ('350200', ['4294967295L', '4294967279L'])])
def test_extended_load_of_selected_word_preserves_signedness(tmp_path, opcode, expected):
    from recovery.code.wasm.test_erased_receiver import run_managed

    fields = dict(FIELDS)
    fields[12] = dict(UINT, target='B')
    result = lift('2000 '+OFFSETS+' 6a '+opcode, LONG, fields=fields)
    operation, = [op for op in result['stateIR']['operations'] if op['kind']=='selected-offset-read']
    assert operation['offsets']==[8,12]
    run_managed(tmp_path, '''
class Record { public int A = -1; public uint B = 4294967279U; }
class Program {
    static long Read(Record record, bool first, bool second, int value) { '''+result['source']+''' }
    static int Main() {
        var record = new Record();
        return Read(record, true, false, 0) == '''+expected[0]+''' &&
               Read(record, false, false, 0) == '''+expected[1]+''' ? 0 : 1;
    }
}''')


def test_nested_offset_load_and_store_cover_all_arms_and_both_add_orders(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    read = lift(NESTED+' 2000 6a 280200', INT)
    write = lift('2000 '+NESTED+' 6a 2003 360200', VOID)
    for name, lifted in [('read', read), ('write', write)]:
        event, = [op for op in lifted['stateIR']['operations'] if op['kind']=='selected-offset-'+name]
        assert event['offsets']==[8,12,16,20]
    run_managed(tmp_path, '''
class Record { public int A = 10, B = 20, C = 30, D = 40; }
class Program {
    static int Read(Record record, bool first, bool second, int value) { '''+read['source']+''' }
    static void Write(Record record, bool first, bool second, int value) { '''+write['source']+''' }
    static int Main() {
        for (int index = 0; index < 4; ++index) {
            var record = new Record();
            bool first = index % 2 == 0, second = index < 2;
            if (Read(record, first, second, 0) != 10 * (index + 1)) return 1;
            Write(record, first, second, -99);
            int[] fields = {record.A, record.B, record.C, record.D};
            for (int check = 0; check < 4; ++check)
                if (fields[check] != (check == index ? -99 : 10 * (check + 1))) return 2;
        }
        return 0;
    }
}''')


def test_choice_between_sequence_length_and_element_needs_separate_bounds_proof():
    array = dict(identity='int[]', storage='reference', type='int[]', name='record')
    with pytest.raises(ValueError, match='array element address differs from element size'):
        lift('410c 4110 2001 1b 2000 6a 280200', INT, receiver=array, array_element={'int[]': INT}.get)


@pytest.mark.parametrize(('body', 'fields', 'reason'), [
    ('2000 '+NESTED+' 6a 280200', {8: FIELDS[8], 12: FIELDS[12], 16: FIELDS[16]},
     'Unproved source field offset'),
    ('2000 '+OFFSETS+' 6a 340200', {8: FIELDS[8], 12: dict(BOOL, target='B')}, 'width or alignment differs'),
    ('2000 '+OFFSETS+' 6a 2003 360300', FIELDS, 'width or alignment differs'),
    ('2000 '+OFFSETS+' 6a 2003 360200', dict(FIELDS) | {12: dict(FIELDS[12], readOnly=True)},
     'readonly|read-only'),
    ('2000 '+OFFSETS+' 6a 4100 46', FIELDS, 'numeric operand is not integer'),
    ('2000 4108 2003 2001 1b 6a 280200', FIELDS, 'numeric operand is not integer'),
    ('2000 417c 410c 2001 1b 6a 340200', FIELDS, 'outside the managed offset range'),
])
def test_selected_address_requires_exact_layout_and_non_escaping_consumer(body, fields, reason):
    with pytest.raises(ValueError, match=reason):
        lift(body, VOID if ' 36' in body else INT, fields=fields)


def test_selected_offset_proof_stops_at_local_writes():
    # One predecessor chooses registered offsets, but the other can put
    # any integer into the local read after the merge.
    prefix = '01017f 2002 0440 '+OFFSETS+' 2105 05 2003 2105 0b'
    params = [RECORD, dict(BOOL, name='first'), dict(BOOL, name='second'), dict(INT, name='value')]
    body = bytes.fromhex(prefix+' 2000 2005 6a 340200 0b')
    with pytest.raises(ValueError, match='numeric operand is not integer'):
        lower(body,{},params,LONG,static=True,object_abi=True,reference_layout={12: FIELDS}.get)


def test_selected_boolean_store_requires_canonical_source_byte():
    fields = {8: dict(BOOL, target='A'), 12: dict(BOOL, target='B')}
    assert '@record.@A = (1 != 0);' in lift('2000 '+OFFSETS+' 6a 4101 3a0000', VOID, fields=fields)['source']
    with pytest.raises(ValueError, match='requires canonical source bits'):
        lift('2000 '+OFFSETS+' 6a 418002 3a0000', VOID, fields=fields)  # 256 truncates to byte 0.
