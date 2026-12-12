import pytest

from grea.recovery.code.wasm.state_fragment_methods import recheck_frame_receivers
from grea.recovery.code.wasm.wasm_frame_receivers import readonly_result_receiver, receiver_layout
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed


LONG = dict(identity='long', storage='long', type='long')
INT = dict(identity='int', storage='int', type='int')
VOID = dict(identity='void', storage='void', type='void')
PAIR = dict(identity='17:2', storage='struct', type='FramePair', typeDefinitionIndex=2)
WORD = dict(identity='17:3', storage='struct', type='FrameWord', typeDefinitionIndex=3)
FP = (0x20, 2)
HEAD = [(0x23,0),(0x41,48),(0x6b,),(0x21,2),FP,(0x24,0)]
TAIL = [FP,(0x41,48),(0x6a,),(0x24,0),(0x0b,)]


def field(desc, name, index):
    return dict(desc, target=name, metadataFieldIndex=index, sourceFieldVisibility=6)


def make_target(value, name, result):
    return dict(metadataMethodIndex=7, owner=value['type'], name=name, static=False,
                receiverIdentity=value['identity'], receiverTypeIndex=value['typeDefinitionIndex'],
                parameters=[], result=result, evidence={})


def pair_layout(**options):
    pair = {0:field(WORD,'First',11), 8:field(LONG,'Second',12)}
    leaf = dict(field(LONG,'Bits',13), **options)
    return {2:(16,pair), 3:(8,{0:leaf})}


def pair_body(*, missing=False, branch=False, layout=None, wrong_offset=False, stack_globals=frozenset({0})):
    make = dict(metadataMethodIndex=8, owner='Fixture', name='Make', static=True,
                parameters=[], result=dict(PAIR,components={0:dict(LONG,target='First.@Bits'),
                                                             8:dict(LONG,target='Second')}), evidence={})
    mutate = make_target(PAIR,'Adjust',VOID)
    second = [FP,(0x42,17),(0x37,3,24)]
    if branch:
        second = [(0x20,0),(0x04,),*second,(0x05,),
                  *([] if missing else [FP,(0x42,23),(0x37,3,24)]),(0x0b,)]
    init = ([FP,(0x42,-9),(0x37,3,16)] if missing else
            [FP,(0x41,16),(0x6a,),(0x41,0),(0x10,8)])
    code = [*HEAD,*init,*second,FP,(0x41,24 if wrong_offset else 16),(0x6a,),
            (0x41,0),(0x10,7),FP,(0x29,3,24),*TAIL]
    layouts = layout if layout is not None else pair_layout()
    return recheck_frame_receivers(
        lambda options: lower(encode(code,1),{},[dict(INT,name='choice')],LONG,object_abi=True,static=True,
                              calls={('direct',7,0):mutate,('direct',8,0):make},
                              value_descriptor={2:PAIR}.get, stack_globals=stack_globals, **options),
        lambda ti: receiver_layout(ti, lambda index: layouts.get(index,(0,{}))))


def test_component_result_and_branch_writes_share_mutable_receiver(tmp_path):
    lifted = pair_body(branch=True)
    proof, = [op for op in lifted['stateIR']['operations'] if op['kind']=='component-frame-receiver']
    assert proof['fields'] == [
        dict(offset=0,metadataFieldIndices=[11,13]), dict(offset=8,metadataFieldIndices=[12])]
    run_managed(tmp_path, '''struct FrameWord { public long Bits; }
        struct FramePair {
            public FrameWord First;
            public long Second;
            public void Adjust() { Second += First.Bits; }
        }
        class Fixture {
            static FramePair Make() => new FramePair { First = new FrameWord { Bits = -9 } };
            static long Run(int choice) { BODY }
            static int Main() => Run(1)==8 && Run(0)==14 ? 0 : 1;
        }'''.replace('BODY',lifted['source']))


def test_component_receiver_rejects_inaccessible_or_unwritten_bytes():
    assert pair_body(branch=True,missing=True) is None
    assert pair_body(wrong_offset=True) is None
    assert pair_body(layout=pair_layout(sourceFieldReadonly=True)) is None
    assert pair_body(layout=pair_layout(sourceExplicitLayout=True)) is None
    assert pair_body(layout={**pair_layout(), 3:(16,pair_layout()[3][1])}) is None
    assert pair_body(stack_globals=frozenset()) is None


def test_clear_replay_and_receiver_share_a_proven_frame(tmp_path):
    from grea.recovery.code.wasm.wasm_frame_zero import proves_fill, zero_wrapper

    clear = encode([(0x20,0),(0x42,0),(0x37,3,0),
                    (0x20,0),(0x42,0),(0x37,3,8),
                    (0x20,0),(0x42,0),(0x37,3,16),(0x20,0),(0x0b,)],0)
    wrapper = encode([(0x20,0),(0x41,0),(0x20,1),(0x10,9),(0x1a,),(0x0b,)],0)
    read = make_target(PAIR,'Read',LONG)
    rows = [*HEAD, FP,(0x41,16),(0x6a,),(0x41,24),(0x10,8),
            FP,(0x41,16),(0x6a,),(0x41,0),(0x10,7),*TAIL]
    def bind_clear(key, start, size):
        if key==('direct',8,0) and size==24 and zero_wrapper(wrapper)==9 and proves_fill(clear,start,size):
            return dict(sha256='zero-body')
    def recover(enable_clear):
        options = dict(frame_zero_payload_size=lambda _: 16) if enable_clear else {}
        return recheck_frame_receivers(
            lambda attempt: lower(encode(rows,1),{},[dict(INT,name='choice')],LONG,
                                  object_abi=True,static=True,calls={('direct',7,0):read},
                                  value_descriptor={2:PAIR}.get,stack_globals=frozenset({0}),
                                  frame_zero=bind_clear,**attempt),
            lambda ti: receiver_layout(ti, pair_layout().__getitem__), **options)
    assert recover(False) is None
    lifted = recover(True)
    assert any(op['kind']=='managed-frame-clear' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path, '''struct FrameWord { public long Bits; }
        struct FramePair {
            public FrameWord First;
            public long Second;
            public long Read() => First.Bits + Second;
        }
        class Fixture {
            static long Run(int choice) { BODY }
            static int Main() => Run(0)==0 ? 0 : 1;
        }'''.replace('BODY',lifted['source']))


def scalar_body(*, wrong_type=False, skip_out=False):
    scalar = dict(WORD,scalarFrameBytes=8,scalarAbiField=field(LONG,'Bits',13))
    read = make_target(scalar,'Read',LONG)
    written = dict(WORD,byRef='out',payloadBytes=8)
    if wrong_type:
        written.update(PAIR)
    fill = dict(metadataMethodIndex=9,owner='Fixture',name='Fill',static=True,
                parameters=[written],result=VOID,evidence={})
    call_fill = [FP,(0x41,16),(0x6a,),(0x41,0),(0x10,9)]
    init = [(0x20,0),(0x04,),*call_fill,(0x05,),*([] if skip_out else call_fill),(0x0b,)]
    code = [*HEAD,*init,FP,(0x41,16),(0x6a,),(0x41,0),(0x10,7),*TAIL]
    return recheck_frame_receivers(
        lambda options: lower(encode(code,1),{},[dict(INT,name='choice')],LONG,object_abi=True,static=True,
                              calls={('direct',7,0):read,('direct',9,0):fill},
                              value_descriptor={3:scalar,2:PAIR}.get, stack_globals=frozenset({0}), **options),
        lambda ti: receiver_layout(ti, lambda _: (8,{0:field(LONG,'Bits',13)})) if ti == 3 else None)


def test_exact_out_assignment_can_feed_scalar_receiver(tmp_path):
    lifted = scalar_body()
    out_sites = [op for op in lifted['stateIR']['operations'] if op['kind']=='scalar-frame-out']
    assert len(out_sites) == 2
    assert all(op['offset'] == 16 and op['metadataFieldIndex'] == 13 for op in out_sites)
    assert lifted['source'].count('FrameWord greaSlot16 = default;') == 1
    assert lifted['source'].count('Fixture.@Fill(out greaSlot16);') == 2
    run_managed(tmp_path, '''struct FrameWord {
            public long Bits;
            public long Read() => Bits;
        }
        class Fixture {
            static void Fill(out FrameWord word) { word = new FrameWord { Bits = long.MinValue }; }
            static long Run(int choice) { BODY }
            static int Main() => Run(1)==long.MinValue && Run(0)==long.MinValue ? 0 : 1;
        }'''.replace('BODY',lifted['source']))
    assert scalar_body(wrong_type=True) is None
    assert scalar_body(skip_out=True) is None


def component_copy_body(*, skip_producer=False, wrong_width=False):
    scalar = dict(WORD,scalarFrameBytes=8,scalarAbiField=field(LONG,'Bits',13))
    read = make_target(scalar,'Read',LONG)
    first = INT if wrong_width else LONG
    make = dict(metadataMethodIndex=8, owner='Fixture', name='Make', static=True,
                parameters=[], result=dict(PAIR,components={0:dict(first,target='First.@Bits'),
                                                             8:dict(LONG,target='Second')}), evidence={})
    produce = [FP,(0x41,32),(0x6a,),(0x41,0),(0x10,8)]
    if skip_producer:
        produce = [(0x20,0),(0x04,),*produce,(0x0b,)]
    code = [*HEAD,*produce,(0x02,),(0x03,),
            FP,FP,(0x29,3,32),(0x37,3,16),
            (0x20,0),(0x0d,1),(0x41,1),(0x21,0),(0x0c,0),(0x0b,),(0x0b,),
            FP,(0x41,16),(0x6a,),(0x41,0),(0x10,7),*TAIL]
    return recheck_frame_receivers(
        lambda options: lower(encode(code,1),{},[dict(INT,name='choice')],LONG,object_abi=True,static=True,
                              calls={('direct',7,0):read,('direct',8,0):make},
                              value_descriptor={3:scalar}.get, stack_globals=frozenset({0}), **options),
        lambda _: None)


def test_exact_hidden_result_component_survives_copy_and_loop(tmp_path):
    restored = component_copy_body()
    source = restored['source']
    assert 'greaSlot32.@Bits = ' in source
    assert 'greaSlot16 = greaSlot32;' in source
    run_managed(tmp_path, '''struct FrameWord { public long Bits; public long Read() => Bits; }
        struct FramePair { public FrameWord First; public long Second; }
        class Fixture {
            static FramePair Make() => new FramePair { First = new FrameWord { Bits = long.MinValue } };
            static long Run(int choice) { BODY }
            static int Main() => Run(0)==long.MinValue && Run(1)==long.MinValue ? 0 : 1;
        }'''.replace('BODY',source))
    assert component_copy_body(skip_producer=True) is None
    assert component_copy_body(wrong_width=True) is None


def double_body(*, skip_store=False, read_first=False):
    floating = dict(identity='double',storage='double',type='double',typeDefinitionIndex=4)
    read = make_target(floating,'ToString',dict(identity='string',storage='reference',type='string'))
    code = [*HEAD]
    if read_first:
        code += [FP,(0x2b,3,16),(0x1a,)]
    if not skip_store:
        code += [FP,(0x20,0),(0x39,3,16)]
    code += [FP,(0x41,16),(0x6a,),(0x41,0),(0x10,7),*TAIL]
    return recheck_frame_receivers(
        lambda options: lower(encode(code,1),{},[dict(floating,name='input')],read['result'],
                              object_abi=True,static=True,calls={('direct',7,0):read},
                              value_descriptor={4:floating}.get,stack_globals=frozenset({0}), **options),
        lambda _: None)


def test_double_receiver_uses_original_store_width(tmp_path):
    lifted = double_body()
    assert 'double greaSlot16' in lifted['source']
    run_managed(tmp_path, '''class Fixture {
        static string Run(double input) { BODY }
        static int Main() => Run(-1.25) == (-1.25).ToString() ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    assert double_body(skip_store=True) is None
    assert double_body(read_first=True) is None


FLOAT = dict(identity='float', storage='float', type='float')
FLOAT_PAIR = dict(identity='17:4', storage='struct', type='FloatPair', typeDefinitionIndex=4)


def test_receiver_allows_scalar_expression_after_frame_release():
    read = make_target(WORD, 'Read', LONG)
    word = dict(WORD, scalarFrameBytes=8, scalarAbiField=field(LONG, 'Bits', 13))
    rows = [*HEAD, FP, (0x42,17), (0x37,3,16), FP, (0x41,16), (0x6a,),
            (0x41,0), (0x10,7), *TAIL[:-1], (0x42,3), (0x7c,), (0x0f,), (0x0b,)]
    def recover(code):
        return recheck_frame_receivers(
            lambda options: lower(encode(code,1),{},[dict(INT,name='choice')],LONG,
                                  object_abi=True,static=True,calls={('direct',7,0):read},
                                  value_descriptor={3:word}.get,stack_globals=frozenset({0}),**options),
            lambda _: None)
    assert recover(rows)['source'].count('greaSlot16.@Read()') == 1
    unsafe = [*rows[:-4], FP, (0x29,3,16), *rows[-3:]]
    assert recover(unsafe) is None


def readonly_body(*, write_to_receiver=False, unknown_call=False, incomplete=False):
    rows = [(0x20,1 if write_to_receiver else 0), (0x20,1), (0x2a,2,0),
            (0x20,1), (0x2a,2,4), (0x92,), (0x38,2,0)]
    if not incomplete:
        rows += [(0x20,0), (0x20,1), (0x2a,2,4), (0x38,2,4)]
    if unknown_call:
        rows += [(0x20,1),(0x10,8)]
    return encode([*rows,(0x0b,)],0)


def test_snapshot_classifier_rejects_mutation_escape_and_incomplete_result():
    abi = dict(params=[0x7f]*3,results=[])
    assert readonly_result_receiver(readonly_body(), abi, 8, 8) == list(range(8))
    assert readonly_result_receiver(readonly_body(write_to_receiver=True), abi, 8, 8) is None
    assert readonly_result_receiver(readonly_body(unknown_call=True), abi, 8, 8) is None
    assert readonly_result_receiver(readonly_body(incomplete=True), abi, 8, 8) is None
    assert readonly_result_receiver(readonly_body(), abi, 4, 8) is None
    assert readonly_result_receiver(readonly_body(), dict(params=[0x7f]*2,results=[]), 8, 8) is None


def test_readonly_snapshot_keeps_bound_call_and_rejects_missing_or_aliasing_writes(tmp_path):
    result = dict(FLOAT_PAIR, components={0:dict(FLOAT,target='Left'),4:dict(FLOAT,target='Right')})
    getter = dict(make_target(FLOAT_PAIR,'get_Sum',result),propertyKind='get',
                  propertyName='Sum', propertyIndexParameters=0)
    fields = {o:dict(f,getter=dict(method=20+o),setter=dict(method=21+o))
              for o,f in result['components'].items()}
    getter['frameReceiverSnapshot'] = dict(receiverBytes=8,resultBytes=8,reads=list(range(8)),fields=fields)
    def recover(*, missing=False, alias=False, rooted=True):
        init = [FP,(0x41,0x3fc00000),(0xbe,),(0x38,2,16)]
        if not missing:
            init += [FP,(0x41,-0x40000000),(0xbe,),(0x38,2,20)]
        code = [*HEAD,*init,FP,(0x41,16 if alias else 24),(0x6a,),FP,(0x41,16),(0x6a,),
                (0x41,0),(0x10,7),FP,(0x2a,2,24),*TAIL]
        return recheck_frame_receivers(
            lambda options: lower(encode(code,1),{},[dict(INT,name='choice')],FLOAT,
                                  object_abi=True,static=True,calls={('direct',7,0):getter},
                                  value_descriptor={4:FLOAT_PAIR}.get,stack_globals=frozenset({0} if rooted else ()),
                                  **options),
            lambda _: None)
    lifted = recover()
    assert 'new FloatPair {' in lifted['source'] and '.@Sum' in lifted['source']
    assert [op['reads'] for op in lifted['stateIR']['operations'] if op['kind']=='frame-receiver-snapshot'] == [list(range(8))]
    run_managed(tmp_path, '''struct FloatPair {
        public float Left { get; set; }
        public float Right { get; set; }
        public FloatPair Sum => new FloatPair { Left = Left+Right, Right = Right };
    }
    class Fixture {
        static float Run(int choice) { BODY }
        static int Main() => Run(0)==-0.5f ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    assert recover(missing=True) is None
    assert recover(alias=True) is None
    assert recover(rooted=False) is None
