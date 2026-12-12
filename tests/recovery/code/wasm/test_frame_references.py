from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods
from grea.recovery.code.wasm.state_fragment_methods import MethodSteps, recheck_private_narrow_frame
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key
from grea.recovery.code.wasm.wasm_state_frames import stack_pointer_globals
from grea.recovery.code.wasm.wasm_state_ir import lower


VOID = dict(identity='void', storage='void', type='void')
INT = dict(identity='int', storage='int', type='int')
FLOAT = dict(identity='float', storage='float', type='float')
FIELDS = {0: dict(FLOAT, target='X', sourceFieldVisibility=6),
          4: dict(FLOAT, target='Y', sourceFieldVisibility=6)}
PAIR = dict(identity='17:3', storage='struct', type='Pair', typeDefinitionIndex=3)
PROLOGUE = '01 01 7f 230041206b22012400'
RESTORE = '200141206a2400'
PAIR_ARGUMENT = '200141086a41001009'
STACK_GLOBALS = stack_pointer_globals(dict(globals=[dict(module='env', name='__stack_pointer', type=127, mutable=1)]))


def parameter(mode, *, size=8, flags=8, generic=-1):
    layouts = LayoutMethods()
    layouts.value_cache = {3: FIELDS}
    layouts.scalar_value_cache = {3: None}
    layouts.md = {'types': {3: dict(flags=flags, genericContainerIndex=generic, name='Pair', fieldStart=0,
                                    fieldCount=0, declaringIl2CppTypeIndex=-1)},
                  'fields': []}
    layouts.payload_size = lambda _: size
    # A by-ref record also gets the out-member and frame-reference layouts from its verified fields.
    layouts.layout_for = lambda ti, owner, unboxed=False: FIELDS
    return layouts.decorate(dict(PAIR, byRef=mode), 0)


def target(param):
    return dict(metadataMethodIndex=9, name='Set', owner='Sink', static=True,
                parameters=[param], result=VOID, evidence={})


def invoke_pair(code, *, mode='out', hints=None, plan=None, read=True):
    body = bytes.fromhex(PROLOGUE + code + ('20012a020c' if read else '') + RESTORE + '0b')
    return lower(body, {}, [], FLOAT if read else VOID, static=True, object_abi=True,
                 stack_globals=STACK_GLOBALS,
                 calls={('direct', 9, 0): target(parameter(mode))},
                 frame_hints=hints, frame_plan=plan, diagnostic=hints is not None,
                 frame_zero=lambda key, at, width: {'zeroWrapper': 10}
                 if (key, at, width) == (('direct', 10, 0), 8, 8) else None,
                 value_layout=lambda ti: FIELDS if ti == 3 else None)


@pytest.mark.parametrize('clear', [
    '200141086a4108100a',  # Reviewed two-argument zero wrapper.
    '20014100360208 2001410036020c',  # Consecutive stores cover exactly the payload.
])
def test_registered_component_ref_accepts_an_exact_clear_and_preserves_the_mutated_fields(clear):
    for mode in ('ref', 'out'):
        hints = []
        invoke_pair(clear + PAIR_ARGUMENT, mode=mode, hints=hints)
        result = invoke_pair(clear + PAIR_ARGUMENT, mode=mode, plan=hints)
        source = result['source']
        assert 'Pair greaSlot8 = default;' in source
        assert '\ngreaSlot8 = default;' in source
        assert 'Sink.@Set('+mode+' greaSlot8);' in source
        assert 'greaSlot8.@Y' in source


@pytest.mark.parametrize('invalid', [
    dict(size=12),  # Registered padding cannot be inferred from the component list.
    dict(flags=16),  # Explicit layout.
    dict(generic=1),  # Size of an open generic cannot prove a closed instance.
])
def test_component_ref_needs_the_exact_registered_layout(invalid):
    assert 'payloadBytes' not in parameter('out', **invalid)


def test_component_ref_rejects_partial_initialization_outside_frame_and_bypassed_restore():
    hints = []
    invoke_pair(PAIR_ARGUMENT, hints=hints)
    with pytest.raises(ValueError, match='before definite write'):
        invoke_pair(PAIR_ARGUMENT, mode='ref', plan=hints)
    with pytest.raises(ValueError, match='exposes part of an opaque value'):
        invoke_pair('20014100360208' + PAIR_ARGUMENT, plan=hints)
    with pytest.raises(ValueError, match='complete private frame value'):
        invoke_pair('2001411c6a41001009', plan=hints)
    early_return = '410104400f0b'
    with pytest.raises(ValueError, match='scratch frame restoration is unproved'):
        invoke_pair(early_return + PAIR_ARGUMENT, plan=hints, read=False)


def test_component_reference_can_return_a_scalar_saved_before_stack_restoration():
    call = PAIR_ARGUMENT
    saved = '20012a020c2102'
    head = '02 01 7f 01 7d' + PROLOGUE.removeprefix('01 01 7f')
    tail = RESTORE + '20020f0b'
    options = dict(static=True, object_abi=True, stack_globals=STACK_GLOBALS,
                   calls={('direct', 9, 0): target(parameter('out'))},
                   value_layout=lambda ti: FIELDS if ti == 3 else None)
    hints = []
    body = bytes.fromhex(head + call + saved + tail)
    lower(body, {}, [], FLOAT, diagnostic=True, frame_hints=hints, **options)
    result = lower(body, {}, [], FLOAT, frame_plan=hints, **options)
    assert 'Sink.@Set(out greaSlot8);' in result['source']
    assert 'greaSlot8.@Y' in result['source']
    with pytest.raises(ValueError, match='scratch frame restoration is unproved'):
        lower(bytes.fromhex(head + call + RESTORE + '20010f0b'), {}, [], INT, frame_plan=hints, **options)


def test_void_zero_helper_establishes_typed_writes_across_a_branch():
    clear = '200141086a4108100a'
    hints = []
    invoke_pair(clear + PAIR_ARGUMENT, mode='ref', hints=hints)
    # Only the first void helper dominates both arms. Neither arm may borrow a
    # write from the other or from the default declaration of the managed local.
    result = invoke_pair(clear + '41010440' + PAIR_ARGUMENT + '0b', mode='ref', plan=hints)
    assert 'Sink.@Set(ref greaSlot8);' in result['source']
    assert '\ngreaSlot8 = default;' in result['source']
    with pytest.raises(ValueError, match='definite write'):
        invoke_pair('41010440' + clear + '0b' + PAIR_ARGUMENT, mode='ref', plan=hints)


@pytest.mark.parametrize('mode', ['ref', 'out', 'in'])
def test_scalar_frame_reference_shares_one_record_with_its_i64_payload(mode):
    bits = dict(identity='long', storage='long', type='long', target='Bits')
    record = dict(identity='17:8', storage='struct', type='Scalar', typeDefinitionIndex=8)
    scalar = dict(record, scalarFrameBytes=8, scalarAbiField=bits)
    callee = target(dict(record, byRef=mode, payloadBytes=8))
    write = '20012000370308'
    call = PAIR_ARGUMENT
    read = '2001290308'

    def recover(code, **extra):
        body = bytes.fromhex(PROLOGUE + code + RESTORE + '0b')
        return lower(body, {}, [dict(bits, name='bits')], bits, static=True, object_abi=True,
                     calls={('direct', 9, 0): callee}, stack_globals=STACK_GLOBALS, **extra)

    def descriptor(index):
        return scalar if index == 8 else None

    code = ('' if mode == 'out' else write) + call + read
    hints = []
    recover(code, diagnostic=True, frame_hints=hints, value_descriptor=descriptor)
    result = recover(code, frame_plan=hints, value_descriptor=descriptor)
    assert f'Sink.@Set({mode} greaSlot8);' in result['source']
    assert 'greaSlot8.@Bits' in result['source']
    assert any(op['kind'] == 'scalar-frame-reference' for op in result['stateIR']['operations'])
    with pytest.raises(ValueError):
        recover(code, frame_plan=hints, value_descriptor=lambda _: dict(scalar, identity='17:9'))
    with pytest.raises(ValueError):
        recover(write + '2001410c6a41001009' + read, frame_plan=hints, value_descriptor=descriptor)
    if mode != 'out':
        with pytest.raises(ValueError, match='before definite write'):
            recover(call + read, frame_plan=hints, value_descriptor=descriptor)


def test_opaque_scalar_spill_checks_the_owning_methods_registered_return_abi():
    value = dict(identity='17:8', storage='struct', type='Snapshot', typeDefinitionIndex=8, opaqueI64=9)
    constructor = dict(metadataMethodIndex=9, name='Create', owner='Sink', static=True, parameters=[],
                       result=dict(value, storage='managed-i64'), evidence={})
    blob = bytes.fromhex(PROLOGUE + '200141001009370308 2001290308' + RESTORE + '0b')
    options = dict(static=True, object_abi=True, stack_globals=STACK_GLOBALS,
                   calls={('direct', 9, 0): constructor})
    hints = []
    lower(blob, {}, [], value, frame_hints=hints, diagnostic=True, **options)
    lifted = lower(blob, {}, [], value, frame_plan=hints, **options)
    assert 'greaSlot8 = ' in lifted['source']
    assert 'return greaStateValue' in lifted['source']

    class Recorder(MethodSteps):
        def folded_base_constructor(self, *args):
            return None

        def target_members(self, *args):
            return None

    recorder = Recorder()
    recorder.rows = []
    recorder.md = dict(qualifiedNames={1: 'Fixture'})
    signature = dict(params=[0x7f], results=[0x7e])

    def record(abi, desc=value, result=lifted):
        method = SimpleNamespace(body=dict(typeSignature=abi, functionIndex=9, sha256='a' * 64),
                                 fields={}, generic_method=None, m=dict(name='Read', flags=0x10, token=6),
                                 owner=1, parameters=[], result=value['identity'], ret=desc, sh='b' * 64,
                                 signature='Snapshot Read() { }', slot=9, source=blob, lifted=result)
        recorder.record_method(method, 1)

    record(signature)
    assert recorder.rows[0]['source'] == lifted['source']
    for abi, desc, result in (
        (dict(signature, params=[]), value, lifted),
        (dict(signature, results=[0x7d]), value, lifted),
        (signature, {k: v for k, v in value.items() if k != 'opaqueI64'}, lifted),
        (signature, dict(value, typeDefinitionIndex=23), lifted),
    ):
        with pytest.raises(ValueError, match='State method WASM ABI differs'):
            record(abi, desc, result)


@pytest.mark.parametrize('write,read,kind,extended', [
    ('200120003a0007', '20012c0007', 'byte', 'sbyte'),
    ('200120003b0106', '20012e0106', 'ushort', 'short'),
])
def test_private_narrow_frame_preserves_truncation_and_sign_extension(write, read, kind, extended):
    def lower_code(code, options, stack_globals=STACK_GLOBALS):
        body = bytes.fromhex(PROLOGUE + code + RESTORE + '0b')
        return lower(body, {}, [dict(INT, name='value')], INT, static=True, object_abi=True,
                     stack_globals=stack_globals, **options)

    result = recheck_private_narrow_frame(lambda opts: lower_code(write + read, opts), [])
    assert kind + ' greaSlot' in result['source']
    assert 'unchecked((' + kind + ')' in result['source']
    assert 'unchecked((' + extended + ')greaSlot' in result['source']
    for bad in (read, '20000440' + write + '0b' + read,
                '20012000360204' + write + read, write + '2001280204', write + '20012c0020'):
        assert recheck_private_narrow_frame(lambda opts: lower_code(bad, opts), []) is None
    assert recheck_private_narrow_frame(lambda opts: lower_code(write + read, opts, frozenset()), []) is None


def test_component_reference_accepts_scalar_return_after_frame_restoration():
    hints = []
    invoke_pair(PAIR_ARGUMENT, hints=hints)
    start = PROLOGUE+PAIR_ARGUMENT
    result = lower(bytes.fromhex(start+RESTORE+'410341046a0f0b'), {}, [], INT, static=True, object_abi=True,
                   frame_plan=hints, stack_globals=STACK_GLOBALS, calls={('direct',9,0):target(parameter('out'))})
    assert 'Sink.@Set(out greaSlot8);' in result['source']
    assert 'return ' in result['source']
    with pytest.raises(ValueError, match='scratch frame restoration'):
        lower(bytes.fromhex(start+RESTORE+'410341046a0f0b'), {}, [], INT, static=True, object_abi=True,
              frame_plan=hints, calls={('direct',9,0):target(parameter('out'))})
    with pytest.raises(ValueError, match='scratch frame restoration'):
        lower(bytes.fromhex(start+RESTORE+'20012802080f0b'), {}, [], INT, static=True, object_abi=True,
              frame_plan=hints, stack_globals=STACK_GLOBALS, calls={('direct',9,0):target(parameter('out'))})


def fold_zero(code, *, verified=True, stack_globals=STACK_GLOBALS, **options):
    body = bytes.fromhex(PROLOGUE + code + RESTORE + '0b')
    return lower(body, {}, [dict(INT, name='flag')], INT, static=True, object_abi=True, frame_zero_payload_size=lambda _: 0,
                 stack_globals=stack_globals,
                 function_signature=lambda fn: {10: dict(params=[127, 127], results=[]),
                                                11: dict(params=[127], results=[])}.get(fn),
                 frame_zero=lambda key, at, width: {'zeroWrapper': 10}
                 if verified and key == ('direct', 10, 0) else None, **options)


def test_zero_fill_can_be_folded_when_all_reaching_bytes_are_zero():
    clear = '200141086a4108100a'
    read = '200128020c'
    result = fold_zero('20000440' + clear + '05' + clear + '0b' + read)
    assert 'return unchecked((int)(0));' in result['source']
    evidence = [op for op in result['stateIR']['operations'] if op['kind'] == 'private-frame-zero-fill']
    assert [(op['offset'], op['bytes']) for op in evidence] == [(8, 8), (8, 8)]
    with pytest.raises(ValueError, match='proven frame layout'):
        fold_zero(clear + read, stack_globals=frozenset())


def test_zero_fill_folds_an_exact_displaced_load():
    clear = '200141086a4108100a'
    result = fold_zero(clear + '2001410c6a280200')
    assert 'return unchecked((int)(0));' in result['source']
    with pytest.raises(ValueError):
        fold_zero(clear + '200141066a280100')  # Read straddles the clear boundary.


def test_zero_fill_retains_only_the_word_with_a_reaching_observer():
    clear = '200141086a4108100a'
    code = clear + '20000440 2001410736020c 0b 200128020c'
    result = fold_zero(code)
    evidence = next(op for op in result['stateIR']['operations'] if op['kind'] == 'private-frame-zero-fill')
    assert evidence['retainedWords'] == [12]
    assert 'greaFrameWord12 = unchecked((uint)(unchecked((int)(0))));' in result['source']
    assert 'greaFrameWord12 = unchecked((uint)(unchecked((int)(7))));' in result['source']
    # An opaque call can observe any part of the original clear.
    with pytest.raises(ValueError, match='proven frame layout'):
        fold_zero(clear + '2001100b 20000440 2001410736020c 0b 200128020c')


def test_zero_fill_layout_keeps_the_identity_of_a_later_reference_store():
    string = dict(identity='string', storage='reference', type='string')
    clear = '200341086a4104100a'
    code = '20010440 20032000360208 0b'

    def recover(inner, **options):
        body = bytes.fromhex('01017f 230041206b22032400' + clear + inner + '2003280208 200341206a24000b')
        return lower(body, {}, [dict(string, name='value'), dict(INT, name='flag')], string,
                     object_abi=True, static=True, stack_globals=STACK_GLOBALS,
                     frame_zero_payload_size=lambda _: 0,
                     frame_zero=lambda key, at, width: {'zeroWrapper': 10} if (at, width) == (8, 4) else None,
                     function_signature=lambda _: dict(params=[127, 127], results=[]), **options)

    hints = []
    recover(code, diagnostic=True, frame_hints=hints)
    result = recover(code, frame_plan=hints)
    assert '\ngreaSlot8 = default;' in result['source']
    assert 'greaSlot8 = @value;' in result['source']
    with pytest.raises(ValueError):
        recover(code + '20034101360208', frame_plan=hints)


def test_zero_filled_raw_words_preserve_bytes_and_load_signedness():
    clear = '200141086a4104100a'
    store = '200120003a0009'
    read = '20012c0009 2001280208 6a'
    result = fold_zero(clear + store + read, frame_plan=[])
    assert 'greaSlot8 & 0xffff00ffu' in result['source']
    assert 'unchecked((sbyte)(greaSlot8 >> 8))' in result['source']
    assert '<< 8' in result['source']
    with pytest.raises(ValueError):
        fold_zero(clear + '200120003b000b' + read, frame_plan=[])
    with pytest.raises(ValueError):
        fold_zero(clear + store + read, frame_plan=[(8, dict(size=4, alignment=4, fields={0: INT}))])


@pytest.mark.parametrize('code,verified', [
    ('200141086a4108100a 200128020c', False),  # No proof of the helper.
    ('2001411c6a4108100a 200128020c', True),  # Crosses the frame end.
    ('200141086a4108100a 2001280204', True),  # Read lies outside the filled range.
    ('200141086a4108100a 2001100b 200128020c', True),  # Unproved escape to a call.
    ('20000440 200141086a4108100a 0b 200128020c', True),  # Bypass reaches load.
])
def test_zero_fill_folding_requires_bounded_private_bytes_and_complete_reaching_writes(code, verified):
    with pytest.raises(ValueError):
        fold_zero(code, verified=verified)


def test_delayed_byte_frame_preserves_other_definitions_of_its_local():
    frame = '230041106b210020002400 200041003a000f 200020002d000f3a000f 200041106a2400'
    # The parameter is live before the frame. Its saved copy is read afterwards.
    incoming = '20002102'
    after = '2002'
    result = lower(bytes.fromhex('01017f' + incoming + frame + after + '0b'),
                   {}, [dict(INT, name='arg')], INT, static=True, object_abi=True, stack_globals=STACK_GLOBALS)
    assert 'isolated-private-byte-frame' in str(result['stateIR']['operations'])
    assert '@arg' in result['source']
    for invalid, tail in ((frame, '2000'), (frame.replace('2d000f', '2d000e'), after),
                          (frame.replace('41106a2400', '41086a2400'), after)):
        with pytest.raises(ValueError, match='scratch frame prologue'):
            lower(bytes.fromhex('01017f' + incoming + invalid + tail + '0b'),
                  {}, [dict(INT, name='arg')], INT, static=True, object_abi=True, stack_globals=STACK_GLOBALS)
    with pytest.raises(ValueError, match='scratch frame prologue'):
        lower(bytes.fromhex('01017f' + incoming + frame + after + '0b'),
              {}, [dict(INT, name='arg')], INT, static=True, object_abi=True)


def test_entry_byte_frame_can_release_a_local_before_reusing_it():
    frame = '230041106b210020002400 200041003a000f 200020002d000f3a000f 200041106a2400'
    tail = '4107210020000b'
    result = lower(bytes.fromhex('00' + frame + tail), {}, [], INT, static=True, object_abi=True,
                   stack_globals=STACK_GLOBALS)
    assert any(op['kind'] == 'isolated-private-byte-frame' for op in result['stateIR']['operations'])
    with pytest.raises(ValueError, match='frame local rewritten'):
        lower(bytes.fromhex('00' + frame + '20001a' + tail), {}, [], INT, static=True, object_abi=True,
              stack_globals=STACK_GLOBALS)


def nested_frame(code, *, release='200241106a2400', stack_globals=STACK_GLOBALS):
    head = '01027f' + PROLOGUE.removeprefix('01 01 7f')
    outer = '2001410536020c'
    child = '230041106b22022400'
    return lower(bytes.fromhex(head + outer + child + code + release + RESTORE + '0b'), {}, [], INT,
                 object_abi=True, static=True, stack_globals=stack_globals,
                 function_signature=lambda _: dict(params=[127], results=[]))


def test_nested_frames_keep_simultaneously_live_words_disjoint():
    inner = '2002410736020c 200228020c'
    result = nested_frame(inner + '200128020c6a')
    proof = next(op for op in result['stateIR']['operations'] if op['kind'] == 'balanced-nested-scratch-frames')
    assert proof['frameBytes'] == 48
    assert [r['liveBytes'] for r in proof['reservations']] == [32, 48]
    assert 'greaFrameWord12' in result['source']
    assert 'greaFrameWord28' in result['source']


@pytest.mark.parametrize('code,release', [
    ('2002410736020c 200228020c', '200241086a2400'),  # Different release size.
    ('410104400f0b 2002410736020c 200228020c', '200241106a2400'),  # Bypass release.
    ('2002100b 2002410736020c 200228020c', '200241106a2400'),  # Escaping native operand.
    ('20024104360230 2002280230', '200241106a2400'),  # Outside the live interval.
    ('2002410736020c', '200241106a2400 200228020c'),  # Use after release.
])
def test_nested_frames_reject_unproved_stack_accesses(code, release):
    with pytest.raises(ValueError, match='scratch frame'):
        nested_frame(code, release=release)


def array_reference(at, param):
    body = bytes.fromhex(f'00 200041{at:02x}6a410010090b')
    array = dict(identity='29:8', storage='reference', type='int[]', name='items')
    return lower(body, {}, [array], VOID, static=True, object_abi=True,
                 array_element=lambda typename: INT if typename == 'int[]' else None,
                 calls={('direct', 9, 0): target(param)})


def test_constant_array_reference_requires_the_exact_element_address_and_type():
    result = array_reference(20, dict(INT, byRef='ref'))
    assert 'Sink.@Set(ref @items[1]);' in result['source']
    for at in (12, 18):  # Length header and interior of element zero.
        with pytest.raises(ValueError, match='by-ref array element address differs'):
            array_reference(at, dict(INT, byRef='ref'))
    with pytest.raises(ValueError, match='by-ref argument type differs'):
        array_reference(20, dict(FLOAT, byRef='ref'))


def test_generic_field_ref_uses_registered_type_arguments_and_writable_field():
    item = dict(typeKind=18, typeDefinitionIndex=7, name='Item')
    field = dict(identity='21:43', storage='reference', type='Box<Item>', target='Value',
                 genericDefinitionIndex=4, genericArgumentKeys=arguments_key([item]), metadataFieldIndex=5)
    formal = dict(identity='closed:Box<Item>', storage='reference', type='Box<Item>',
                  genericDefinitionIndex=4, genericArguments=[item], byRef='out')

    def recover(member, param):
        return lower(bytes.fromhex('00 200041086a410010090b'), {8: member}, [], VOID,
                     object_abi=True, calls={('direct', 9, 0): target(param)})

    result = recover(field, formal)
    assert 'Sink.@Set(out this.@Value);' in result['source']
    assert any(op.get('metadataFieldIndex') == 5 and op['kind'] == 'closed-field-reference'
               for op in result['stateIR']['operations'])
    with pytest.raises(ValueError, match='by-ref argument type differs'):
        recover(field, dict(formal, genericArguments=[dict(item, typeDefinitionIndex=8)]))
    for member in (dict(field, genericArgumentKeys=None), dict(field, sourceFieldReadonly=True)):
        with pytest.raises(ValueError, match='by-ref argument type differs'):
            recover(member, formal)


def test_emitted_frame_local_and_constant_element_are_writable_locations(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    code = '200141086a4108100a' + PAIR_ARGUMENT
    hints = []
    invoke_pair(code, mode='ref', hints=hints)
    frame = invoke_pair(code, mode='ref', plan=hints)['source']
    array = array_reference(20, dict(INT, byRef='ref'))['source']
    run_managed(tmp_path, """
struct Pair { public float X, Y; }
static class Sink {
    public static void Set(ref Pair pair) {
        if (pair.X != 0f || pair.Y != 0f) throw new System.Exception();
        pair.Y = 42f;
    }
    public static void Set(ref int value) { value += 10; }
}
static class Program {
    static float Frame() { """ + frame + """ }
    static void Element(int[] items) { """ + array + """ }
    static int Main() {
        var items = new[] { 5, 20 };
        Element(items);
        return Frame() == 42f && items[0] == 5 && items[1] == 30 ? 0 : 1;
    }
}
""")
