"""A selected address is used at its original load, store or bound call."""

from importlib.resources import files

import pytest

from grea.recovery.code.wasm.wasm_location_choices import identical_metadata
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_state_ir_values import Value
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed


INT = dict(identity='int', storage='int', type='int')
UINT = dict(identity='uint', storage='uint', type='uint')
STRING = dict(identity='string', storage='reference', type='string')
FIELDS = {8: dict(INT, target='First'), 12: dict(UINT, target='Second')}
REF = dict(identity='18:1', storage='reference', type='Payload', typeDefinitionIndex=1, components=FIELDS)


def frame_store(*, store=0x37, lane=8, break_path=False, literal_select=False, alignment=2):
    fp = (0x20, 2)
    destination = (0x20, 3)
    choice = (0x20, 0)
    left = [fp, (0x41, 8), (0x6a,)]
    right = [fp, (0x41, 24), (0x6a,)]
    code = [(0x23, 0), (0x41, 48), (0x6b,), (0x22, 2), (0x24, 0)]
    if literal_select:
        code += [*left, *right, choice, (0x1b,), (0x21, 3)]
    else:
        code += [choice, (0x04,), *left, (0x21, 3), (0x05,), *right, (0x21, 3), (0x0b,)]
    code += [destination, (0x41, 4), (0x6a,), (0x42, 0x1234567855667788),
             (0x42, 0x2345678966778899), choice, (0x1b,), (store, alignment, 0)]
    if break_path:
        code += [choice, (0x04,), (0x0b,)]
    code += [destination, (0x28, 2, lane), fp, (0x41, 48), (0x6a,), (0x24, 0), (0x0b,)]
    return lower(encode(code, 2), {}, [dict(INT, name='choice')], INT, static=True, object_abi=True)


@pytest.mark.parametrize('store,lane,yes,no', [(0x37, 8, '0x12345678', '0x23456789'),
                                               (0x3e, 4, '0x55667788', '0x66778899')])
@pytest.mark.parametrize('literal_select', [False, True])
def test_only_the_written_frame_lanes_are_read(tmp_path, store, lane, yes, no, literal_select):
    lifted = frame_store(store=store, lane=lane, literal_select=literal_select)
    assert {'merged-location-write', 'merged-location-read'} <= {row['kind'] for row in lifted['stateIR']['operations']}
    run_managed(tmp_path, f'''class Probe {{
      static int Read(int choice) {{ {lifted['source']} }}
      static int Main() => Read(1)=={yes} && Read(0)=={no} ? 0 : 1;
    }}''')


@pytest.mark.parametrize('options', [dict(lane=0), dict(store=0x3e, lane=8),
                                     dict(break_path=True), dict(alignment=3)])
def test_missing_frame_write_or_alignment_keeps_the_gap(options):
    with pytest.raises(ValueError):
        frame_store(**options)


def saved_then_selected(*, bad_offset=False, escape=False):
    fallback = 9 if bad_offset else 8
    code = [(0x20, 0), (0x41, 8), (0x6a,), (0x20, 1), (0x41, 8), (0x6a,),
            (0x20, 3), (0x1b,), (0x21, 6)]
    if escape:
        code += [(0x20, 6), (0x41, 12), (0x6a,), (0x1a,)]
    code += [(0x20, 6), (0x20, 2), (0x41, fallback), (0x6a,),
             (0x20, 4), (0x41, 0), (0x47,), (0x1b,), (0x28, 2, 0), (0x0b,)]
    parameters = [dict(REF, name=n) for n in ('a', 'b', 'fallback')]
    parameters += [dict(INT, name=n) for n in ('inner', 'outer')]
    return lower(encode(code, 1), {}, parameters, INT, static=True, object_abi=True)


def test_saved_select_can_feed_a_later_select(tmp_path):
    lifted = saved_then_selected()
    assert any(row['kind'] == 'selected-location-read' and row['locations'] == 3
               for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public int First; }
    class Probe {
      static int Read(Payload a, Payload b, Payload fallback, int inner, int outer) { BODY }
      static int Main() {
        var item = new Payload { First = 67 };
        return Read(item,null,null,1,1)==67 && Read(null,item,null,0,1)==67
            && Read(null,null,item,1,0)==67 ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        saved_then_selected(bad_offset=True)
    with pytest.raises(ValueError):
        saved_then_selected(escape=True)


def test_direct_select_is_the_store_address_not_the_value(tmp_path):
    def lift(offset):
        code = [(0x20, 0), (0x41, 8), (0x6a,), (0x20, 1), (0x41, offset), (0x6a,),
                (0x20, 2), (0x1b,), (0x20, 3), (0x41, 1), (0x6a,), (0x36, 2, 0), (0x0b,)]
        parameters = [dict(REF, name=n) for n in ('left', 'right')]
        parameters += [dict(INT, name=n) for n in ('choice', 'value')]
        return lower(encode(code, 0), {}, parameters, dict(identity='void', storage='void', type='void'),
                     object_abi=True, static=True)
    lifted = lift(12)
    assert any(row['kind'] == 'merged-location-write' and row['locations'] == 2
               for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public int First; public uint Second; }
    class Probe {
      static void Write(Payload left, Payload right, int choice, int value) { BODY }
      static int Main() {
        var item = new Payload();
        Write(item,null,1,7); Write(null,item,0,-2);
        return item.First==8 && item.Second==uint.MaxValue ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        lift(9)


def test_numeric_select_of_initialised_literal_addresses_can_join_a_field_address(tmp_path):
    def lift(other):
        code = [(0x41, 200), (0x2d, 0, 0), (0x45,), (0x04,),
                (0x41, 300), (0x10, 9), (0x41, 304), (0x10, 9),
                (0x41, 200), (0x41, 1), (0x3a, 0, 0), (0x0b,),
                (0x20, 1), (0x04,), (0x41, 300), (0x41, other), (0x20, 2), (0x1b,), (0x21, 4),
                (0x05,), (0x20, 0), (0x41, 8), (0x6a,), (0x21, 4), (0x0b,),
                (0x20, 4), (0x28, 2, 0), (0x0b,)]
        literals = {300: 'first', 304: 'second'}
        return lower(encode(code, 1), {8: dict(STRING, target='Text')},
                     [dict(INT, name='literal'), dict(INT, name='choice')], STRING, object_abi=True,
                     owner_index=1, owner_type='Probe', initializer=dict(kind='direct', index=9, typeIndex=0),
                     resolve_usage=lambda addr: dict(kind='string-literal', text=literals[addr]) if addr in literals else {})
    lifted = lift(304)
    assert any(row['kind'] == 'merged-location-read' and row['locations'] == 3
               for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Probe {
      public string Text = "field";
      string Read(int literal, int choice) { BODY }
      static int Main() {
        var p = new Probe();
        return p.Read(1,1)=="first" && p.Read(1,0)=="second" && p.Read(0,1)=="field" ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        lift(308)


def test_loop_can_carry_the_root_of_one_exact_field(tmp_path):
    def lift(offset):
        code = [(0x20, 0), (0x41, 8), (0x6a,), (0x21, 4),
                (0x02,), (0x03,), (0x20, 4), (0x28, 2, 0), (0x21, 5),
                (0x20, 2), (0x45,), (0x0d, 1),
                (0x20, 1), (0x41, offset), (0x6a,), (0x21, 4),
                (0x41, 0), (0x21, 2), (0x0c, 0), (0x0b,), (0x0b,),
                (0x20, 5), (0x0b,)]
        parameters = [dict(REF, name=n) for n in ('first', 'second')] + [dict(INT, name='again')]
        return lower(encode(code, 2), {}, parameters, INT, static=True, object_abi=True)
    lifted = lift(8)
    assert 'greaLocationReceiver' in lifted['source']
    run_managed(tmp_path, '''class Payload { public int First; public uint Second; }
    class Probe {
      static int Read(Payload first, Payload second, int again) { BODY }
      static int Main() {
        var a = new Payload {First=3}; var b = new Payload {First=9};
        return Read(a,null,0)==3 && Read(a,b,1)==9 ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError, match='symbolic local crosses an unproved merge'):
        lift(9)


def test_loop_replays_the_back_edge_with_its_own_receiver_layout(tmp_path):
    other = dict(identity='18:2', storage='reference', type='Other', typeDefinitionIndex=2,
                 components={16: dict(INT, target='Second')})

    def lift(offset, *, escape=False):
        code = [(0x20, 0), (0x41, 8), (0x6a,), (0x21, 4),
                (0x02,), (0x03,), (0x20, 4), (0x28, 2, 0), (0x21, 5),
                (0x20, 2), (0x45,), (0x0d, 1),
                (0x20, 1), (0x41, offset), (0x6a,), (0x21, 4),
                (0x41, 0), (0x21, 2), (0x0c, 0), (0x0b,), (0x0b,)]
        if escape:
            code += [(0x20, 4), (0x45,), (0x1a,)]
        code += [(0x20, 5), (0x0b,)]
        return lower(encode(code, 2), {}, [dict(REF, name='first'), dict(other, name='second'),
                                          dict(INT, name='again')], INT, static=True, object_abi=True)

    lifted = lift(16)
    assert any(row['kind'] == 'merged-location-read' and row['locations'] == 2
               for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public int First; }
    class Other { public int Second; }
    class Probe {
      static int Read(Payload first, Other second, int again) { BODY }
      static int Main() {
        var a = new Payload {First=3}; var b = new Other {Second=9};
        return Read(a,null,0)==3 && Read(a,b,1)==9 ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError, match='symbolic local crosses an unproved merge'):
        lift(20)
    with pytest.raises(ValueError, match='symbolic local crosses an unproved merge'):
        lift(16, escape=True)


def test_selected_address_transfers_to_another_local_with_a_constant_offset(tmp_path):
    def lift(offset):
        code = [(0x20, 0), (0x41, 4), (0x6a,), (0x20, 1), (0x41, 8), (0x6a,),
                (0x20, 2), (0x1b,), (0x21, 4),
                (0x20, 4), (0x41, offset), (0x6a,), (0x21, 5),
                (0x20, 5), (0x28, 2, 0), (0x0b,)]
        return lower(encode(code, 2), {}, [dict(REF, name='a'), dict(REF, name='b'),
                                          dict(INT, name='pick')], INT, static=True, object_abi=True)

    lifted = lift(4)
    assert any(row['kind'] == 'transferred-location-choice' and row['displacement'] == 4
               for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public int First; public uint Second; }
    class Probe {
      static int Read(Payload a, Payload b, int pick) { BODY }
      static int Main() => Read(new Payload {First=3},null,1)==3
                         && Read(null,new Payload {Second=uint.MaxValue},0)==-1 ? 0 : 1;
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        lift(5)


def test_joined_float_store_can_read_the_same_selected_location(tmp_path):
    single = dict(identity='float', storage='float', type='float')
    owner = dict(REF, components={8: dict(single, target='First'), 12: dict(single, target='Second')})

    def lift(value_ops):
        code = [(0x20, 1), (0x04,), (0x20, 0), (0x41, 8), (0x6a,), (0x21, 4),
                (0x05,), (0x20, 0), (0x41, 12), (0x6a,), (0x21, 4), (0x0b,),
                (0x20, 4), *value_ops, (0x38, 2, 0), (0x0b,)]
        return lower(encode(code, 1), {}, [dict(owner, name='item'), dict(INT, name='pick'),
                                          dict(single, name='delta')],
                     dict(identity='void', storage='void', type='void'), static=True, object_abi=True)

    lifted = lift([(0x20, 4), (0x2a, 2, 0), (0x20, 2), (0x92,)])
    assert {'merged-location-write', 'merged-location-read'} <= {
        row['kind'] for row in lifted['stateIR']['operations']}
    support = files('grea.recovery').joinpath('targets/unity_source/GreaWasmFloat32.cs').read_text()
    run_managed(tmp_path, support + '\n' + '''class Payload { public float First = 20, Second = 40; }
    class Probe {
      static void Update(Payload item, int pick, float delta) { BODY }
      static int Main() {
        var item = new Payload();
        Update(item,1,1);
        if (item.First != 21 || item.Second != 40) return 1;
        Update(item,0,1);
        return item.First == 21 && item.Second == 41 ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        lift([(0x20, 1), (0x6a,), (0x20, 2)])


def test_location_web_preserves_a_single_origin_use_before_the_join(tmp_path):
    def lift(use):
        code = [(0x20, 2), (0x04,), (0x20, 0), (0x41, 8), (0x6a,), (0x21, 4),
                (0x20, 4), *use,
                (0x05,), (0x20, 1), (0x41, 8), (0x6a,), (0x21, 4), (0x0b,),
                (0x20, 4), (0x28, 2, 0), (0x0b,)]
        return lower(encode(code, 1), {}, [dict(REF, name='a'), dict(REF, name='b'),
                                          dict(INT, name='pick')], INT, static=True, object_abi=True)

    lifted = lift([(0x1a,)])
    assert any(row['kind'] == 'merged-location-read' and row['locations'] == 2
               for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public int First; }
    class Probe {
      static int Read(Payload a, Payload b, int pick) { BODY }
      static int Main() => Read(new Payload {First=3},null,1)==3
                         && Read(null,new Payload {First=5},0)==5 ? 0 : 1;
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        lift([(0x45,), (0x1a,)])


def test_null_branch_guards_the_exact_receiver_through_nested_blocks(tmp_path):
    owner = dict(REF, components={8: dict(STRING, target='Text')})

    def lift(overwrite=(), *, bypass=False):
        guard = [(0x20, 0), (0x45,), (0x0d, 0)]
        if bypass:
            guard = [(0x02,), (0x20, 2), (0x0d, 0), (0x20, 0), (0x45,), (0x0d, 1), (0x0b,)]
        code = [(0x41, 200), (0x2d, 0, 0), (0x45,), (0x04,), (0x41, 300), (0x10, 9),
                (0x41, 200), (0x41, 1), (0x3a, 0, 0), (0x0b,),
                (0x41, 300), (0x21, 4), (0x02,), *guard, *overwrite,
                (0x02,), (0x20, 0), (0x41, 8), (0x6a,), (0x21, 4), (0x0b,), (0x0b,),
                (0x20, 4), (0x28, 2, 0), (0x0b,)]
        return lower(encode(code, 1), {}, [dict(owner, name='a'), dict(owner, name='b'),
                                          dict(INT, name='skip')], STRING, static=True, object_abi=True,
                     initializer=dict(kind='direct', index=9, typeIndex=0),
                     resolve_usage=lambda addr: dict(kind='string-literal', text='fallback') if addr == 300 else {})

    lifted = lift()
    assert any(row['kind'] == 'merged-location-read' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public string Text = "field"; }
    class Probe {
      static string Read(Payload a, Payload b, int skip) { BODY }
      static int Main() => Read(new Payload(),null,0)=="field" && Read(null,null,0)=="fallback" ? 0 : 1;
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError):
        lift([(0x20, 1), (0x21, 0)])
    with pytest.raises(ValueError):
        lift(bypass=True)


@pytest.mark.parametrize('word,owner,expected', [('int', 'System.Int32', '-1'), ('uint', 'System.UInt32', '4294967295')])
def test_exact_readonly_numeric_receiver_preserves_the_selected_word(tmp_path, word, owner, expected):
    code = [(0x20, 0), (0x41, 8), (0x6a,), (0x20, 1), (0x41, 12), (0x6a,),
            (0x20, 2), (0x1b,), (0x41, 0), (0x10, 9), (0x0b,)]
    parameters = [dict(REF, name=n) for n in ('a', 'b')] + [dict(INT, name='choice')]
    target = dict(metadataMethodIndex=9, owner=owner, name='ToString', static=False,
                  parameters=[], result=STRING, integralReceiverRead=word, evidence={})
    def lift(binding):
        return lower(encode(code, 0), {}, parameters, STRING, object_abi=True, static=True,
                     calls={('direct', 9, 0): binding})
    lifted = lift(target)
    assert any(row['kind'] == 'selected-integral-receiver' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload { public int First; public uint Second; }
    class Probe {
      static string Read(Payload a, Payload b, int choice) { BODY }
      static int Main() {
        var item = new Payload { First = -1, Second = uint.MaxValue };
        return Read(item,null,1)=="EXPECTED" && Read(null,item,0)=="EXPECTED" ? 0 : 1;
      }
    }'''.replace('BODY', lifted['source']).replace('EXPECTED', expected))
    with pytest.raises(ValueError, match='symbolic select requires exact location proof'):
        lift(dict(target, integralReceiverRead=None))


def test_symbolic_metadata_join_requires_the_same_complete_identity():
    method = Value('sourceMethodInfo', 'method-info', 'metadata', constant=22,
                   method_usage={'methodSpecIndex': 13})
    assert identical_metadata([method, method]) is method
    assert identical_metadata([method, None]) is None
    assert identical_metadata([method, Value('sourceMethodInfo', 'method-info', 'metadata', constant=22,
                                              method_usage={'methodSpecIndex': 14})]) is None


@pytest.mark.parametrize('condition', ['select', 'equals', 'reversed', 'invalid'])
def test_truth_web_allows_only_uses_that_observe_zero(tmp_path, condition):
    code = [(0x20, 1), (0x04,), (0x20, 0), (0x21, 3),
            (0x05,), (0x41, 5), (0x21, 3), (0x0b,)]
    uses = {'select': [(0x41, 1), (0x41, 0), (0x20, 3), (0x1b,)],
            'equals': [(0x20, 3), (0x41, 0), (0x47,)],
            'reversed': [(0x41, 0), (0x20, 3), (0x47,)],
            'invalid': [(0x20, 3), (0x41, 1), (0x47,)]}
    parameters = [dict(REF, name='obj'), dict(INT, name='choice')]
    def lift():
        return lower(encode(code + uses[condition] + [(0x0b,)], 1), {}, parameters, INT,
                     object_abi=True, static=True, force_definition_webs=True)
    if condition == 'invalid':
        with pytest.raises(ValueError, match='control-flow local type differs'):
            lift()
        return
    lifted = lift()
    assert any(row['kind'] == 'local-zero-test-definition' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''class Payload {}
    class Probe {
      static int Read(Payload obj, int choice) { BODY }
      static int Main() => Read(null,1)==0 && Read(new Payload(),1)==1 && Read(null,0)==1 ? 0 : 1;
    }'''.replace('BODY', lifted['source']))
