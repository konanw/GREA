import pytest

from grea.recovery.code.wasm.wasm_state_ir import lower


INT = dict(identity='int', storage='int', type='int')
VOID = dict(identity='void', storage='void', type='void')
FLAG = dict(identity='bool', storage='bool', type='bool', name='enabled')


def lift_selected_read(load, right=None):
    scalar = INT if load.startswith('28') else FLAG
    fields = {8: dict(scalar, target='First')}
    if right is not None:
        fields[12] = dict(right, target='Second')
    receiver = dict(identity='18:12', storage='reference', type='Record', typeDefinitionIndex=12, name='record')
    return lower(bytes.fromhex('00 2000 4108 410c 2001 1b 6a '+load+' 0b'), {}, [receiver, FLAG], scalar,
                 static=True, object_abi=True, reference_layout={12: fields}.get)


@pytest.mark.parametrize(('load', 'desc'), [('280200', INT), ('2d0000', FLAG)])
def test_select_offsets_reads_the_chosen_field_at_its_original_width(load, desc):
    result = lift_selected_read(load, desc)
    assert '(@enabled) ? @record.@First : @record.@Second' in result['source']
    assert any(op['kind'] == 'selected-field-read' and op['offsets'] == [8, 12]
               for op in result['stateIR']['operations'])


@pytest.mark.parametrize(('load', 'right'), [
    ('280200', None),
    ('280200', dict(identity='uint', storage='uint', type='uint')),
    ('2d0000', INT),
])
def test_select_offsets_refuses_unproved_fields_or_different_types(load, right):
    with pytest.raises(ValueError, match='Unproved source field offset|Selected field load has incompatible field types'):
        lift_selected_read(load, right)


def lift_saved_box(tail, *, desc=INT, result=INT):
    call = dict(metadataMethodIndex=23, name='Observe', owner='Audit', parameters=[], result=VOID,
                static=True, evidence={})
    obj = dict(identity='object', storage='reference', type='object', name='value')
    klass = dict(name=desc['type'], typeDefinitionIndex=12)
    return lower(bytes.fromhex('01017f 2000 410c 280200 100a 2103 '+tail+' 0b'), {}, [obj, FLAG], result,
                 static=True, object_abi=True, resolve_usage=lambda _: dict(kind='type-info', type=klass),
                 value_descriptor={12: desc}.get, calls={('direct', 11, 0): call},
                 runtime_check={('direct', 10, 0): dict(kind='unbox', sourceHelper={})}.get)


@pytest.mark.parametrize('desc', [INT, dict(identity='17:12', storage='enum', type='Mode',
                                           enumUnderlying='int', typeDefinitionIndex=12)])
def test_saved_unbox_reads_after_intervening_call_with_the_metadata_type(desc):
    result = lift_saved_box('4100 100b 2003 280200', desc=desc, result=desc)
    source = result['source']
    assert 'var greaUnboxCheck' in source
    assert source.index(' = ('+desc['type']+')greaBoxForRead') < source.index('Audit.@Observe()')
    assert source.index('Audit.@Observe()') < source.index(' = (('+desc['type']+')')
    assert any(op['kind'] == 'unbox-saved-address' and op['type'] == desc['type']
               for op in result['stateIR']['operations'])


@pytest.mark.parametrize('tail', [
    '2003 2d0000',                          # narrower read
    '2003 280204',                          # read past the payload
    '2003 1a 4100',                         # address use other than a read
    '2001 0440 4100 2103 0b 2003 280200',  # one read may see a different definition
])
def test_saved_unbox_requires_one_definition_and_uses_at_payload_width(tail):
    with pytest.raises(ValueError, match='unboxed value is not read at once'):
        lift_saved_box(tail)


def test_recovered_field_selection_and_saved_unbox_compile_and_preserve_evaluation(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    selected = lift_selected_read('280200', INT)['source']
    unboxed = lift_saved_box('4100 100b 2003 280200')['source']
    run_managed(tmp_path, '''
using System;
using System.Runtime.CompilerServices;
class Record { public int First = 31, Second = 43; }
class Audit {
    public static object Box = 17;
    public static int Calls;
    public static void Observe() { Calls++; Unsafe.Unbox<int>(Box) = 23; }
}
class Program {
    static int Select(Record record, bool enabled) { ''' + selected + ''' }
    static int Read(object value, bool _) { ''' + unboxed + ''' }
    static int Main() {
        var record = new Record();
        if (Select(record, true) != 31 || Select(record, false) != 43) return 1;
        try { Read("invalid", false); return 2; } catch (InvalidCastException) {}
        try { Read(null, false); return 3; } catch (NullReferenceException) {}
        if (Audit.Calls != 0) return 4;
        return Read(Audit.Box, false) == 23 && Audit.Calls == 1 ? 0 : 5;
    }
}''')
