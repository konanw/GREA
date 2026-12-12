import pytest

from grea.recovery.code.wasm.wasm_value_field_return import lift
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed


ABI = dict(params=[0x7f] * 3, results=[])
RESULT = dict(identity='17:4', storage='struct', type='Entry', typeDefinitionIndex=4)
FIELD = dict(RESULT, declaringTypeIndex=2, metadataFieldIndex=6, target='entry')


def direct(source, destination):
    return [(0x20,0),(0x20,1),(0x28,2,source),(0x36,2,destination)]


def packed(source, destination):
    return [(0x20,1),(0x28,2,source),(0xad,),(0x20,1),(0x28,2,source+4),(0xad,),
            (0x42,32),(0x86,),(0x84,),(0x21,3),(0x20,0),(0x20,3),(0xa7,),
            (0x36,2,destination),(0x20,0),(0x20,3),(0x42,32),(0x88,),(0xa7,),(0x36,2,destination+4)]


def recognize(rows, *, abi=ABI, field=FIELD, size=12, local_type=0x7e):
    body = encode([*rows,(0x0b,)],1)
    body = body[:2] + bytes([local_type]) + body[3:]
    return lift(body, abi, {16:field}, RESULT, 2, lambda _: size)


def test_hidden_result_copy_preserves_reference_and_integer_members(tmp_path):
    restored = recognize([*direct(24,8),*packed(16,0)])
    assert restored['valueFieldReturn'] == dict(metadataFieldIndex=6, valueTypeIndex=4, offset=16, bytes=12)
    run_managed(tmp_path, '''struct Entry { public object Key; public int Index; public object Value; }
        class Fixture {
            private Entry entry;
            Entry Read() { BODY }
            static int Main() {
                var key = new object();
                var value = new object();
                var actual = new Fixture { entry = new Entry { Key = key, Index = -1, Value = value } }.Read();
                return actual.Key == key && actual.Index == -1 && actual.Value == value ? 0 : 1;
            }
        }'''.replace('BODY',restored['source']))


def test_hidden_result_copy_accepts_an_aligned_i64_lane():
    restored = recognize([(0x20,0),(0x20,1),(0x29,3,16),(0x37,3,0),*direct(24,8)])
    assert restored['source'] == 'return this.@entry;'


@pytest.mark.parametrize('rows,options', [
    (packed(16,0),{}),
    ([*packed(16,0),*direct(28,8)],{}),
    ([*packed(16,0),*direct(20,4),*direct(24,8)],{}),
    ([*packed(16,0),*direct(24,8),(0x10,5)],{}),
    ([*packed(16,0),*direct(24,8)],dict(abi=dict(params=[0x7f]*2,results=[0x7f]))),
    ([*packed(16,0),*direct(24,8)],dict(field=dict(FIELD,typeDefinitionIndex=5))),
    ([*packed(16,0),*direct(24,8)],dict(field=dict(FIELD,sourceExplicitLayout=True))),
    ([*packed(16,0),*direct(24,8)],dict(size=None)),
    ([*packed(16,0),*direct(24,8)],dict(local_type=0x7f)),
])
def test_hidden_result_copy_rejects_unproved_abi_or_movement(rows, options):
    with pytest.raises(ValueError):
        recognize(rows, **options)
