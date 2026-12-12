import pytest

from grea.recovery.code.wasm.wasm_byte_stores import split_field_clear
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_wasm_state_ir import object_ir


def member(offset, name, **traits):
    return dict(storage='uint', identity='uint', type='uint', target=name, offset=offset,
                metadataFieldIndex=70 + offset, declaringTypeIndex=12, **traits)


def write(offset, op=0x3a, value=0, receiver=0):
    return [(0x20, receiver), (0x41, value), (op, {0x3a: 0, 0x3b: 1, 0x36: 2}[op], offset)]


def test_interleaved_fields_and_overlapping_word_execute_as_managed_resets(tmp_path):
    fields = {8: member(8, 'First'), 12: member(12, 'Second'), 16: member(16, 'Retained')}
    nodes = [row for i in range(9, 16) for row in write(i)] + write(8, 0x36)
    raw = bytes([0] + [b for row in nodes for b in row] + [0x0b])
    recovered = object_ir(raw.hex(), fields)
    proof = [v for v in recovered['stateIR']['operations'] if v['kind'] == 'split-field-clear']
    assert [v['metadataFieldIndex'] for v in proof] == [82, 78]
    assert [[(w['offset'], w['width']) for w in v['writes']] for v in proof] == [
        [(i, 1) for i in range(12, 16)], [(9, 1), (10, 1), (11, 1), (8, 4)]]
    run_managed(tmp_path, '''class Value {
        public uint First, Second, Retained;
        public void Reset() { ''' + recovered['source'] + ''' }
        static int Main() {
            var v = new Value { First = 0xFEDCBA98u, Second = 0x76543210u, Retained = 0xFACECABu };
            v.Reset(); v.Reset();
            return v.First == 0 && v.Second == 0 && v.Retained == 0xFACECABu ? 0 : 1;
        }
    }''')


def test_halfword_store_requires_complete_zero_bits_and_one_receiver():
    fields = {8: member(8, 'Value')}
    half = write(10, 0x3b)
    final = write(8, 0x3b)
    assert split_field_clear(half + final, 2, fields) == (8, [(2, 10, 2), (5, 8, 2)])
    for tail in (half, write(8, 0x3b, value=1), write(8, 0x3b, receiver=1),
                 [(0x10, 4)] + final, [(0x20, 0), (0x28, 2, 8)] + final,
                 [(0x41, 0), (0x21, 0)] + final, [(0x02, 0x40)] + final,
                 write(12) + final, [(0x20, 0), (0x20, 1), (0x3b, 1, 8)]):
        assert split_field_clear(half + tail, 2, fields) is None
    for trait in ('sourceFieldVolatile', 'sourceFieldReadonly', 'sourceExplicitLayout', 'callSetter',
                  'accessViaSourceSetter', 'getter', 'byRef'):
        assert split_field_clear(half + final, 2, {8: member(8, 'Value', **{trait: True})}) is None
    for fields in ({8: dict(member(8, 'Value'), storage='reference')},
                   {8: member(8, 'Value'), 10: member(10, 'Overlap')},
                   {8: dict(member(8, 'Value'), metadataFieldIndex=None)}):
        assert split_field_clear(half + final, 2, fields) is None


def test_incomplete_or_observable_store_sequence_cannot_be_exported():
    layout = {8: member(8, 'Value')}
    for body in ('00 2000 4100 3a0009 0b', '00 2000 4100 3a0009 2000 280208 1a 2000 4100 360208 0b'):
        with pytest.raises(ValueError):
            object_ir(body, layout)
