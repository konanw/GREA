import pytest

from grea.recovery.code.wasm.state_fragment_methods import recheck_private_frame_layout, recheck_private_narrow_frame
from grea.recovery.code.wasm.wasm_frame_records import COPY, FrameRecords, expand_frame_snapshots
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower
from grea.recovery.code.wasm.wasm_state_ir_values import frame_aggregate_cell


INT = dict(identity='int', storage='int', type='int')
FLOAT = dict(identity='float', storage='float', type='float')
VOID = dict(identity='void', storage='void', type='void')
PAIR = dict(identity='17:3', storage='struct', type='Pair', typeDefinitionIndex=3)
PAIR_FIELDS = {
    0: dict(FLOAT, target='X', metadataFieldIndex=11),
    4: dict(FLOAT, target='Y', metadataFieldIndex=12),
}
HEAD = '01017f 230041206b22012400'
TAIL = '200141206a2400 0b'
NARROW = '200141093a0009 20012c000a'


def invoke(code, result=INT, **options):
    return lower(bytes.fromhex(HEAD + code + TAIL), {}, [], result,
                 **(dict(static=True, object_abi=True, stack_globals=frozenset({0}),
                         private_frame_views=True) | options))


def test_narrow_store_in_an_initialized_integer_word_preserves_its_other_bytes():
    initial = '2001417f360208'
    lifted = invoke(initial + NARROW)
    assert '0xffff00ffu' in lifted['source']
    assert '(sbyte)((uint)greaFrameWord8 >> 16)' in lifted['source']
    views = [op for op in lifted['stateIR']['operations'] if op['kind'] == 'frame-integer-subword']
    assert [(op['offset'], op['bytes'], op['wordOffset'], op['store']) for op in views] == [
        (9, 1, 8, True), (10, 1, 8, False),
    ]
    with pytest.raises(ValueError):
        invoke(initial + NARROW, stack_globals=frozenset())


@pytest.mark.parametrize('code', [
    NARROW,
    '2001417f360208 20012f000b',  # Spans two words.
    '2001417f36021c 20012f001f',  # Crosses the actual frame end.
])
def test_subword_views_refuse_unwritten_and_crossing_accesses(code):
    with pytest.raises(ValueError):
        invoke(code)


def pair_options(fields=PAIR_FIELDS):
    parameter = dict(PAIR, byRef='ref', payloadBytes=8, components=PAIR_FIELDS)
    target = dict(metadataMethodIndex=9, name='Update', owner='Sink', static=True,
                  parameters=[parameter], result=VOID, evidence={})
    return dict(calls={('direct', 9, 0): target}, value_layout=lambda _: fields)


def test_exact_member_store_keeps_the_initialized_aggregate_and_ref_alias():
    clear = '20014200370308'
    replace_y = '2001430000803f38020c'
    call = '200141086a41001009'
    read = '20012a0208'
    hints = []
    opts = pair_options()
    invoke(clear + replace_y + call + read, FLOAT, frame_hints=hints, diagnostic=True, **opts)
    lifted = invoke(clear + replace_y + call + read, FLOAT, frame_plan=hints, **opts)
    statements = lifted['source'].splitlines()
    store = next(i for i, statement in enumerate(statements) if statement.startswith('greaSlot8.@Y = '))
    assert statements.index('greaSlot8 = default;') < store < statements.index('Sink.@Update(ref greaSlot8);')
    assert any(op['kind'] == 'aggregate-frame-member-write' and op['metadataFieldIndex'] == 12
               for op in lifted['stateIR']['operations'])
    with pytest.raises(ValueError):
        invoke(replace_y + call + read, FLOAT, frame_plan=hints, **opts)
    with pytest.raises(ValueError):
        invoke(clear + replace_y + call + read, FLOAT, frame_plan=hints,
               **pair_options(PAIR_FIELDS | {4: dict(PAIR_FIELDS[4], sourceFieldReadonly=True)}))
    with pytest.raises(ValueError):
        invoke(clear + replace_y.replace('38020c', '38020d') + call + read, FLOAT, frame_plan=hints, **opts)


def test_scalar_copy_of_one_member_does_not_seed_a_truncated_aggregate():
    fields = {0: dict(INT, target='X', metadataFieldIndex=11),
              4: dict(INT, target='Y', metadataFieldIndex=12)}
    clear = '20014200370308'
    copy_y = '2001200128020c360210'
    call = '200141086a41001009'
    read = '2001280210'
    opts = pair_options(fields)
    hints = []
    invoke(clear + copy_y + call + read, frame_hints=hints, diagnostic=True, **opts)
    with pytest.raises(ValueError, match='copy splits a managed field'):
        invoke(clear + copy_y + call + read, frame_plan=hints, private_frame_views=False, **opts)
    result = invoke(clear + copy_y + call + read, frame_plan=hints, **opts)
    assert 'greaSlot8.@Y' in result['source']
    assert 'Sink.@Update(ref greaSlot8);' in result['source']
    with pytest.raises(ValueError):
        invoke(clear + copy_y + call + read, frame_plan=hints, **pair_options({0: fields[0]}))
    with pytest.raises(ValueError, match='precedes definite write'):
        invoke(copy_y + call + read, frame_plan=hints, **opts)


def test_generated_frame_views_compile_and_preserve_bits_and_aliases(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    initial = '2001417f360208'
    signed = invoke(initial + NARROW)['source']
    whole = invoke(initial + '200141093a0009 2001280208')['source']
    pair = '20014200370308 2001430000803f38020c 200141086a41001009 20012a0208'
    hints = []
    invoke(pair, FLOAT, frame_hints=hints, diagnostic=True, **pair_options())
    aggregate = invoke(pair, FLOAT, frame_plan=hints, **pair_options())['source']

    run_managed(tmp_path, """
struct Pair { public float X, Y; }
static class Sink {
    public static void Update(ref Pair pair) {
        if (pair.X != 0f || pair.Y != 1f) throw new System.Exception();
        pair.X = 42f;
    }
}
static class Program {
    static int Signed() { """ + signed + """ }
    static int Whole() { """ + whole + """ }
    static float Aggregate() { """ + aggregate + """ }
    static int Main() => Signed() == -1 && Whole() == unchecked((int)0xffff09ffu)
                         && Aggregate() == 42f ? 0 : 1;
}
""")


def test_fanout_from_private_lane_snapshots_restores_both_exact_aggregates():
    fp = (0x20, 1)
    load_top = [fp, (0x29, 3, 24), (0x21, 2)]
    load_bottom = [fp, (0x29, 3, 16), (0x21, 3)]
    code = [*load_top, fp, (0x20, 2), (0x37, 3, 40),
            *load_bottom, fp, (0x20, 3), (0x37, 3, 32),
            fp, (0x41, -48), (0x6b,), (0x20, 2), (0x37, 3, 8),
            fp, (0x20, 3), (0x37, 3, 48), (0x0b,)]
    frame = dict(local=1, size=64)
    cell = frame_aggregate_cell(PAIR, 16)
    hints = [(16, dict(size=16, alignment=4, fields={0: cell}))]
    normalized, evidence = expand_frame_snapshots(code, frame, local_webs)
    assert [entry['sourceOffset'] for entry in evidence] == [24, 16]
    records = FrameRecords(normalized, frame, hints, private_frame_views=True)
    assert records.rewrite(normalized) == [(COPY, 16, 32, 16), (COPY, 16, 48, 16), (0x0b,)]
    assert records.assign(48, 16, {16}, src=16) == ['greaSlot48 = greaSlot16;']
    with pytest.raises(ValueError, match='before definite write'):
        records.assign(48, 16, set(), src=16)


@pytest.mark.parametrize('middle, extra_use', [
    ([(0x20, 1), (0x42, 0), (0x37, 3, 16)], []),
    ([(0x20, 0), (0x42, 0), (0x37, 3, 16)], []),
    ([(0x10, 9)], []),
    ([(0x02,), (0x0b,)], []),
    ([], [(0x20, 2), (0x1a,)]),
])
def test_snapshot_keeps_original_read_across_effects_or_live_consumers(middle, extra_use):
    fp = (0x20, 1)
    code = [fp, (0x29, 3, 16), (0x21, 2), *middle,
            fp, (0x20, 2), (0x37, 3, 32), *extra_use, (0x0b,)]
    assert expand_frame_snapshots(code, dict(local=1, size=64), local_webs) == (code, [])


def test_raw_halfword_and_byte_share_little_endian_storage(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    # Initialize a halfword, replace its high byte, and use a signed extending load.
    code = '20014189343b0108 2001417f3a0009 20012e0108'
    result = recheck_private_narrow_frame(lambda opts: invoke(code, **opts), [])
    assert result
    assert 'greaSlot8 | (greaSlot9 << 8)' in result['source']
    assert [op['store'] for op in result['stateIR']['operations'] if op['kind']=='frame-split-halfword'] == [True, False]
    run_managed(tmp_path, 'static class Program { static int Read() { ' + result['source'] +
                ' } static int Main() => Read() == unchecked((short)0xff09) ? 0 : 1; }')
    with pytest.raises(ValueError, match='definite byte writes'):
        invoke('2001417f3a0009 20012e0108', frame_plan=[
            (at, dict(size=1, alignment=1, fields={0: dict(
                type='byte', storage='byte', identity='raw-narrow-byte', rawNarrowByte=True)})) for at in (8, 9)
        ])


def test_bound_narrow_receiver_supplies_exact_primitive_slot():
    char = dict(identity='char', storage='char', type='char')
    string = dict(identity='string', storage='reference', type='string')
    target = dict(metadataMethodIndex=9, name='ToString', owner='char', static=False,
                  parameters=[], result=string, receiverTypeIndex=3, valueReceiver=char, evidence={})
    options = dict(calls={('direct', 9, 0): target}, value_descriptor={3: char}.get)
    store = '200141003b0108'
    call = '200141086a41001009'
    result = recheck_private_narrow_frame(lambda opts: invoke(store+call, string, **options, **opts), [])
    assert result
    assert 'char greaSlot8' in result['source']
    assert 'greaSlot8.@ToString()' in result['source']
    assert recheck_private_narrow_frame(lambda opts: invoke(
        store+call.replace('4108', '4109'), string, **options, **opts), []) is None
    assert recheck_private_narrow_frame(lambda opts: invoke(
        store+call, string, **options, stack_globals=frozenset(), **opts), []) is None


def test_private_recheck_rebinds_producers_when_member_lowering_exposes_a_layout():
    slot = (8, dict(size=8, alignment=4, fields={0: frame_aggregate_cell(PAIR, 8)}))
    result = {'kind': 'typed-object-ir'}
    producer = {(4, 0): ((0x10, 9), 8, PAIR['identity'], 'managed-value', 8)}

    def replay(options, *, matches=True):
        assert options['private_frame_views']
        if options.get('diagnostic'):
            options['frame_hints'].append(slot)
            if options['frame_plan']:
                options['frame_write_hints'].update(producer)
            return {'kind': 'diagnostic'}
        if options['frame_plan'] == [slot] and options['frame_write_plan'] == producer and matches:
            return result
        raise ValueError('Object IR aggregate reference lacks a complete private frame value')

    assert recheck_private_frame_layout(replay, [], dict(private_frame_views=True)) is result
    assert recheck_private_frame_layout(lambda options: replay(options, matches=False),
                                        [], dict(private_frame_views=True)) is None
