import pytest

from grea.recovery.code.wasm.wasm_parameter_copies import copy_to_frame
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_frame_lifetimes import FP, INT, address, frame, target


PARAM = (0x20, 0)
ROW = dict(identity='17:9', storage='struct', type='Example.Row', typeDefinitionIndex=9, name='input')
ABI = dict(ROW, frameValueBytes=12)
HIGH = [FP, PARAM, (0x28, 2, 8), (0x36, 2, 24)]
LOW = [FP, PARAM, (0x28, 2, 0), (0xad,), PARAM, (0x28, 2, 4), (0xad,),
       (0x42, 32), (0x86,), (0x84,), (0x37, 3, 16)]


def test_copy_requires_all_bytes_with_same_source_and_destination_bias():
    direct = [FP, PARAM, (0x29, 3, 0), (0x37, 3, 16)]
    for code in (HIGH+LOW, LOW+HIGH, direct+HIGH):
        assert copy_to_frame(code, 0, 12) == (len(code), 16)
    for code in (LOW, HIGH+LOW[:-1], HIGH+LOW[:4]+[(0x20, 1)]+LOW[5:],
                 HIGH+LOW[:9]+[(0x83,)]+LOW[10:], HIGH+LOW[:-1]+[(0x37, 3, 24)],
                 HIGH+[(0x10, 7)]+LOW, direct+HIGH[:2]+[(0x28, 2, 4), (0x36, 2, 20)]):
        assert copy_to_frame(code, 0, 12) is None


def test_inline_parameter_copy_seeds_and_rechecks_a_whole_managed_frame_slot():
    head, tail = frame(32)
    body = encode([*head, *HIGH, *LOW, *address(16), (0x41, 0), (0x10, 7), *tail], 1)
    options = dict(static=True, object_abi=True,
                   calls={('direct', 7, 0): target('Use', [ABI], INT, 'Example.Owner', 7)},
                   value_copy_parameter=lambda _: ABI)
    hints, writes = [], {}
    lower(body, {}, [ROW], INT, diagnostic=True, frame_hints=hints, frame_write_hints=writes, **options)
    assert hints and all(hint == hints[0] for hint in hints) and hints[0][0] == 16
    result = lower(body, {}, [ROW], INT, frame_plan=hints, frame_write_hints=writes, **options)
    assert 'greaSlot16 = @input;' in result['source']
    assert '.@Use(greaSlot16)' in result['source']
    op, = [op for op in result['stateIR']['operations'] if op['kind'] == 'inline-parameter-frame-copy']
    assert (op['offset'], op['bytes'], op['parameter']) == (16, 12, 0)
    with pytest.raises(ValueError, match='field receiver lacks proved layout'):
        lower(body, {}, [ROW], INT, **dict(options, value_copy_parameter=lambda _: ROW))


HOLDER = dict(identity='18:5', storage='reference', type='Example.Holder', typeDefinitionIndex=5, name='holder')
MEMBER = dict(ROW, target='Record', metadataFieldIndex=42)
HIGH_FIELD = [FP, PARAM, (0x28, 2, 24), (0x36, 2, 24)]
LOW_FIELD = [FP, PARAM, (0x29, 3, 16), (0x37, 3, 16)]


def lift_member_copy(lanes, member, source_field_index):
    head, tail = frame(32)
    body = encode([*head, *lanes, *address(16), (0x41, 0), (0x10, 7), *tail], 1)

    def member_to_frame(key, offset, owner, source, size):
        assert (key, offset, owner, source, size) == (None, 16, 5, 16, 12)
        return ABI, dict(bytes=size, source=dict(target='Record', sourceFieldIndex=source_field_index))

    options = dict(static=True, object_abi=True,
                   calls={('direct', 7, 0): target('Use', [ABI], INT, 'Example.Owner', 7)},
                   reference_layout=lambda ti: {16: member} if ti == 5 else None,
                   member_to_frame=member_to_frame, value_copy_parameter=lambda _: ABI, inline_member_copies=True)
    hints, writes = [], {}
    lower(body, {}, [HOLDER], INT, diagnostic=True, frame_hints=hints, frame_write_hints=writes, **options)
    return lower(body, {}, [HOLDER], INT, frame_plan=hints, frame_write_plan=writes, **options)


def test_inline_field_copy_seeds_exact_slot_and_passes_the_whole_registered_value():
    result = lift_member_copy(HIGH_FIELD + LOW_FIELD, MEMBER, 42)
    assert 'greaSlot16 = @holder.@Record;' in result['source']
    assert '.@Use(greaSlot16)' in result['source']
    proof, = [entry for entry in result['stateIR']['operations'] if entry['kind'] == 'inline-member-frame-copy']
    assert (proof['bytes'], proof['offset'], proof['source']['sourceFieldIndex']) == (12, 16, 42)


@pytest.mark.parametrize('lanes,member,index', [
    (LOW_FIELD, MEMBER, 42),
    (LOW_FIELD + HIGH_FIELD[:-1] + [(0x36, 2, 28)], MEMBER, 42),
    (HIGH_FIELD + LOW_FIELD, MEMBER, 43),
    (HIGH_FIELD + LOW_FIELD, dict(MEMBER, sourceExplicitLayout=True), 42),
    (HIGH_FIELD + LOW_FIELD, dict(MEMBER, targetApiAdapter=True), 42),
])
def test_inline_field_copy_requires_original_field_and_contiguous_byte_coverage(lanes, member, index):
    with pytest.raises(ValueError):
        lift_member_copy(lanes, member, index)
