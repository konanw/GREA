import pytest

from grea.recovery.code.wasm.wasm_catch_regions import CAUGHT_EXCEPTION
from grea.recovery.code.wasm.wasm_enumerator_fields import COPY_TO_ENUMERATOR_FIELD, hoisted_copies
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm import test_enumerator_loops as loops
from recovery.code.wasm.test_erased_receiver import run_managed

OWNER = 7
DEFINITION = 8
MEMBER_OFFSET = 24
COLLECTION = 'System.Collections.Generic.List<string>'
ENUM_TYPE = COLLECTION + '.Enumerator'
STRING = dict(type='string', identity='string', storage='reference')
INT = dict(type='int', identity='int', storage='int')
BOOL = dict(type='bool', identity='bool', storage='bool')
VOID = dict(type='void', identity='void', storage='void')
ELEMENT = dict(name='string', typeKind=14)
ENUM = dict(type=ENUM_TYPE, identity='closed:' + ENUM_TYPE, storage='struct', typeDefinitionIndex=DEFINITION,
            payloadBytes=16, genericArguments=[ELEMENT], enumeratorLayout=dict(collectionDefinitionIndex=9))
FIELD = dict(ENUM, offset=MEMBER_OFFSET, declaringTypeIndex=OWNER, metadataFieldIndex=3, target='Saved')
FRAME = dict(local=3, size=64)
FP = (0x20, FRAME['local'])
GET, MOVE, UNBOX = 30, 31, 33


def snapshot():
    load_owner = [FP, (0x28, 2, 56), (0x21, 6)]
    first, second = [], []
    for source, dest, local in ((24, 40, 4), (16, 32, 5)):
        get = (0x20, local)
        first.extend([FP, (0x29, 3, source), (0x21, local), FP, get, (0x37, 3, dest)])
        at = MEMBER_OFFSET + dest - 32
        second.extend([(0x20, 6), get, (0xa7,), (0x36, 2, at),
                       (0x20, 6), get, (0x42, 32), (0x88,), (0xa7,), (0x36, 2, at+4)])
    return first + load_owner + second


def test_caught_object_value_stays_on_the_operand_stack_in_an_enumerator_loop():
    body = loops.MOVE_NEXT + [(0x45,), (0x0d, 1), (CAUGHT_EXCEPTION, 0), (0x21, 3)]
    body += loops.CURRENT + loops.USE_ELEMENT + [(0x0c, 0)]
    _, records = loops.run(loops.method(loop=body))
    assert len(records) == 1 and records[0]['size'] == 16


def test_hoisted_snapshot_requires_all_words_from_the_same_two_frame_copies():
    raw = snapshot()
    fields = {MEMBER_OFFSET: FIELD}
    assert hoisted_copies(raw, FRAME, fields) == raw[:15] + [(0x20, 6), (COPY_TO_ENUMERATOR_FIELD, 32, MEMBER_OFFSET)]
    for index, replacement in ((2, (0x21, 1)), (7, (0x29, 3, 8)), (32, (0x87,)), (26, (0x20, 4))):
        changed = raw[:]
        changed[index] = replacement
        assert hoisted_copies(changed, FRAME, fields) == changed
    assert hoisted_copies(raw[:-1], FRAME, fields) == raw[:-1]


def recover_fixture():
    options = dict(object_abi=True, owner_index=OWNER, owner_type='ClosedEnumeratorFixture')
    member = {MEMBER_OFFSET: FIELD}
    collection = dict(type=COLLECTION, identity='list-string', storage='reference', name='items')

    def target(index, name, owner, ret):
        return dict(metadataMethodIndex=index, name=name, owner=owner, static=False, parameters=[],
                    result=ret, receiverIdentity='list-string', evidence={})

    get = target(GET, 'GetEnumerator', COLLECTION, dict(ENUM, frameValueBytes=16))
    fp_alloc = [(0x23, 0), (0x41, 64), (0x6b,), (0x21, 3), FP, (0x24, 0)]
    save = fp_alloc + [FP, (0x20, 0), (0x36, 2, 56), FP, (0x41, 16), (0x6a,), (0x20, 1), (0x41, 0), (0x10, GET)]
    save += snapshot() + [FP, (0x41, 64), (0x6a,), (0x24, 0), (0x0b,)]
    frame_enum = {k: ENUM[k] for k in ('type','identity','typeDefinitionIndex','payloadBytes','genericArguments','enumeratorLayout')}
    frame_enum['storage'] = 'managed-value'
    local_types = bytes([3, 1, 0x7f, 2, 0x7e, 1, 0x7f])
    save = lower(local_types + loops.encode(save, 4)[3:], member, [collection], VOID, **options,
                 calls={('direct', GET, 0): get},
                 frame_plan=[(16, dict(size=16, alignment=4, fields={0:frame_enum}))])
    operations = save['stateIR']['operations']
    assert any(op['kind']=='managed-frame-copy' and op['bytes']==16 for op in operations)
    assert any(op['kind']=='closed-enumerator-field-copy' and op['offset']==MEMBER_OFFSET for op in operations)
    address = [(0x20, 0), (0x41, MEMBER_OFFSET), (0x6a,)]
    move = dict(target(MOVE, 'MoveNext', ENUM_TYPE, BOOL), valueReceiver=ENUM, receiverTypeIndex=DEFINITION)
    step = lower(loops.encode(address + [(0x41, 0), (0x10, MOVE), (0x0b,)], 0), member, [], BOOL, **options,
                 calls={('direct', MOVE, 0): move}, value_descriptor=lambda _: None)
    def accessor(ti, at, op, align, generic):
        if (ti, at, op, align, generic) == (DEFINITION, 12, 0x28, 2, (DEFINITION, [ELEMENT])):
            return dict(STRING, target='Current', inlinedAccessor=dict(metadataMethodIndex=11))

    current = lower(loops.encode([(0x20, 0), (0x28, 2, MEMBER_OFFSET+12), (0x0b,)], 0), member, [], STRING,
                    **options, inlined_read=accessor)
    return save['source'], step['source'], current['source']


def recover_unbox(read=(0x28, 2, 0)):
    obj = dict(identity='object', storage='reference', type='object', name='value')
    long = dict(type='long', identity='long', storage='long')
    boxed = dict(name='System.Int64', typeDefinitionIndex=12)
    raw = [(0x02,), (0x20, 0), (0x41, 100), (0x28, 2, 0), (0x10, UNBOX), (0x21, 2),
           (0x0c, 0), (0x0b,), (0x20, 2), read, (0x0b,)]
    return lower(loops.encode(raw, 1), {}, [obj], INT, object_abi=True, static=True,
                 resolve_usage=lambda address: dict(kind='type-info', type=boxed) if address==100 else None,
                 runtime_check={('direct', UNBOX, 0):dict(kind='unbox', sourceHelper={})}.get,
                 value_descriptor=lambda ti: long if ti==12 else None)


def test_saved_unbox_refuses_an_out_of_payload_read():
    with pytest.raises(ValueError,match='unboxed value is not read at once'):
        recover_unbox((0x28, 2, 8))


def fixture_source(entry='Main'):
    save, step, current = recover_fixture()
    unbox = recover_unbox()['source']
    return '''
using System;
using System.Collections.Generic;

sealed class ClosedEnumeratorFixture {
    List<string>.Enumerator Saved;
    void Save(List<string> items) { ''' + save + ''' }
    bool Step() { ''' + step + ''' }
    string Current() { ''' + current + ''' }
    static int LowWord(object value) { ''' + unbox + ''' }

    public static int ''' + entry + '''() {
        var instance = new ClosedEnumeratorFixture();
        instance.Save(new List<string> { "first", null, "last" });
        if (!instance.Step() || instance.Current() != "first") return 1;
        if (!instance.Step() || instance.Current() != null) return 2;
        if (!instance.Step() || instance.Current() != "last" || instance.Step()) return 3;
        instance.Save(new List<string>());
        if (instance.Step()) return 4;

        var changing = new List<string> { "before" };
        instance.Save(changing);
        changing.Add("changed");
        bool failedMove = false;
        try { instance.Step(); } catch (InvalidOperationException) { failedMove = true; }
        if (!failedMove) return 5;

        instance.Save(new List<string> { "kept" });
        bool failedSave = false;
        try { instance.Save(null); } catch (NullReferenceException) { failedSave = true; }
        if (!failedSave || !instance.Step() || instance.Current() != "kept") return 6;

        if (LowWord(0x7123456789ABCDEFL) != unchecked((int)0x89ABCDEFu)) return 7;
        try { LowWord(2); return 8; }
        catch (InvalidCastException) { return 0; }
    }
}
'''


def test_managed_snapshot_preserves_state_and_exceptions_across_calls(tmp_path):
    run_managed(tmp_path, fixture_source())
