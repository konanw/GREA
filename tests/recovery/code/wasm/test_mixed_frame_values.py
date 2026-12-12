import pytest

from grea.recovery.code.wasm.wasm_frame_records import FrameRecords
from grea.recovery.code.wasm.wasm_frame_zero import proves_fill, zero_wrapper
from grea.recovery.code.wasm.wasm_generic_facts import exact_closed_parent
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import mixed_record


def member(name, kind, typename=None):
    return dict(identity=typename or kind, storage=kind, type=typename or kind,
                sourceFieldVisibility=6, target=name)


FIELDS = {0: member('Tag', 'byte'), 4: member('Text', 'reference', 'string'), 8: member('Time', 'float')}
LAYOUT = mixed_record(FIELDS, 3, 12, 8)
FRAME = dict(local=2, size=32)


def test_reference_store_and_byref_require_the_same_closed_generic_type():
    name = 'Example.Box<Example.Entry>'
    store = dict(identity='generic:'+name, type=name, storage='reference', genericDefinitionIndex=7)
    signature = dict(store, identity='21:64')
    def seed(field):
        return 4, dict(alignment=4, size=4, fields={0:field})
    plan = FrameRecords([], FRAME, [seed(store), seed(signature)])
    assert plan.slots[4]['type'] == name
    for different in (dict(signature,type='Example.Box<Example.Other>'),dict(signature,genericDefinitionIndex=8)):
        with pytest.raises(ValueError,match='conflicting'):
            FrameRecords([], FRAME, [seed(store), seed(different)])


def test_aggregate_ref_and_field_ref_share_the_same_managed_storage(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    left = member('First','reference','string')
    right = member('Second','reference','object')
    fields = {0:left,4:right}
    assert mixed_record(fields,2,8,8) is None
    assert mixed_record(fields,2,8,0,include_reference_only=True) is None
    assert mixed_record(fields,2,8,16,include_reference_only=True,allow_auto=True) is None
    layout = mixed_record(fields,2,8,0,include_reference_only=True,allow_auto=True)
    cell = dict(identity='17:5',storage='managed-value',type='Packet',typeDefinitionIndex=5,payloadBytes=8)
    capture = (8, dict(size=8,alignment=4,fields={0:cell},referenceLayout=layout))
    narrow = (8, dict(size=4,alignment=4,fields={0:left}))
    plan = [narrow,capture]
    assert FrameRecords([],FRAME,plan).addressable(8,cell,layout)
    assert not FrameRecords([],FRAME,[capture]).addressable(8,cell,layout)
    wrong = dict(narrow[1],fields={0:dict(left,type='Other')})
    with pytest.raises(ValueError,match='conflicting'):
        FrameRecords([],FRAME,[(8,wrong),capture])

    aggregate = dict(cell,storage='struct',byRef='ref',frameReferenceLayout=layout)
    target = dict(metadataMethodIndex=9,name='Accept',owner='Sink',static=True,
                  parameters=[aggregate,dict(left,byRef='ref')],result=dict(identity='void',storage='void',type='void'),
                  evidence={})
    start = '01017f 230041106b210320032400 '
    first = '20032000360208 '
    second = '2003200136020c '
    call = '200341086a200341086a41001009 '
    end = '2003280208 200341106a24000f0b'
    def recover(middle):
        return lower(bytes.fromhex(start+middle+call+end),{},
                     [dict(left,name='input'),dict(right,name='other')],left,static=True,object_abi=True,
                     calls={('direct',9,0):target},frame_plan=plan)

    output = recover('20034200370308 '+first+second)
    source = output['source']
    assert 'ref string greaSlot8 = ref greaFrameValue8.@First;' in source
    assert 'ref object greaSlot12 = ref greaFrameValue8.@Second;' in source
    assert 'Sink.@Accept(ref greaFrameValue8, ref greaSlot8);' in source
    proof, = [op for op in output['stateIR']['operations'] if op.get('sharedFrameFields')]
    assert [m['offset'] for m in proof['sharedFrameFields']] == [8,12]
    with pytest.raises(ValueError,match='before definite write'):
        recover(first)
    run_managed(tmp_path,'''struct Packet {
        public string First;
        public object Second;
    }
    static class Sink {
        public static void Accept(ref Packet capture, ref string field) {
            if (capture.First != "original" || capture.Second == null)
                throw new System.Exception("capture changed");
            capture.First = "whole";
            if (field != "whole") throw new System.Exception("alias lost");
            field = "field";
            if (capture.First != "field") throw new System.Exception("field detached");
        }
    }
    class Probe {
        static string Read(string input, object other) { BODY }
        static int Main() => Read("original", new object()) == "field" ? 0 : 1;
    }'''.replace('BODY',source))


def test_f64_store_and_load_preserve_both_words_of_a_reused_scratch_pair():
    value=dict(identity='double',storage='double',type='double',name='input')
    start='01017f 230041106b210220022400 20024300000000380208 '
    write='20022000390308 '
    read='20022b0308 '
    end='200241106a24000f0b'
    result=lower(bytes.fromhex(start+write+read+end),{},[value],value,static=True,object_abi=True)
    assert 'DoubleToInt64Bits' in result['source'] and 'Int64BitsToDouble' in result['source']
    assert {op['kind'] for op in result['stateIR']['operations']} >= {'frame-double-write','frame-double-read'}
    with pytest.raises(ValueError,match='precedes definite write'):
        lower(bytes.fromhex(start+read+end),{},[value],value,static=True,object_abi=True)


def test_mixed_layout_requires_natural_alignment_and_all_writable_instance_fields():
    assert LAYOUT == dict(fields=FIELDS, size=12, alignment=4)
    assert mixed_record(FIELDS, 4, 12, 8) is None
    assert mixed_record(FIELDS, 3, 16, 8) is None
    assert mixed_record(FIELDS, 3, 12, 16) is None
    assert mixed_record({0:FIELDS[0], 1:FIELDS[4], 5:FIELDS[8]}, 3, 12, 8) is None
    for flags in (dict(sourceFieldReadonly=True), dict(sourceFieldVisibility=1), dict(byRef='out')):
        assert mixed_record({**FIELDS, 4:dict(FIELDS[4], **flags)}, 3, 12, 8) is None


def copy(src, dst, wide):
    return [(0x20,2), (0x20,2), (0x29 if wide else 0x28,3 if wide else 2,src),
            (0x37 if wide else 0x36,3 if wide else 2,dst)]


def test_private_opaque_value_requires_a_consecutive_complete_clear_or_copy():
    from grea.recovery.code.wasm.wasm_frame_records import COPY, ZERO
    field = dict(identity='17:8', storage='managed-value', type='Example.Token', payloadBytes=16)
    hints = [(0, dict(size=16, alignment=4, fields={0: field}))]
    def clear(at):
        return [(0x20, 2), (0x42, 0), (0x37, 3, at)]
    prefix = clear(8) + clear(0)
    code = prefix + copy(8, 24, True) + copy(0, 16, True)
    plan = FrameRecords(code, FRAME, hints)
    assert plan.rewrite(code) == [(ZERO, 0, 16), (COPY, 0, 16, 16)]
    assert plan.assign(16, 16, {0}, 0) == ['greaSlot16 = greaSlot0;']
    for incomplete in (clear(0), clear(8)+clear(8), clear(0)+[(0x01,)]+clear(8),
                       prefix+copy(0, 16, True), prefix+copy(0, 8, True)):
        with pytest.raises(ValueError):
            FrameRecords(incomplete, FRAME, hints)


def test_copy_propagates_field_identity_across_padding_and_rejects_conflicts():
    code = copy(0,16,True) + copy(8,24,False)
    plan = FrameRecords(code, FRAME, [(16,LAYOUT)])
    assert plan.window(0,12) == [0,4,8]
    assert plan.window(1,3) == []
    with pytest.raises(ValueError, match='splits'):
        plan.window(5,3)
    with pytest.raises(ValueError, match='before definite write'):
        plan.assign(16,8,{0},0)
    assert plan.assign(16,8,{0,4},0) == ['greaSlot16 = greaSlot0;', 'greaSlot20 = greaSlot4;']
    wrong = dict(LAYOUT,fields={**FIELDS,4:member('Other','int')})
    with pytest.raises(ValueError, match='conflicting'):
        FrameRecords(code, FRAME, [(16,LAYOUT),(0,wrong)])


def test_strict_replay_passes_an_independent_native_value_to_the_callee():
    desc = dict(identity='17:1',storage='struct',type='Packet',components=FIELDS,mixedRecord=LAYOUT)
    void = dict(identity='void', storage='void', type='void')
    target = dict(metadataMethodIndex=9, name='Accept', owner='Sink', static=True, parameters=[desc], result=void, evidence={})
    prefix = '01017f 230041206b22022400 20024200370300'
    init = '20024100360208'
    rest = ('20022000360204 20022002290300370310 20022002280208360218 '
            '200241106a41001009 200241206a24000b')

    def run(body):
        return lower(bytes.fromhex(body),{},[dict(FIELDS[4],name='message')],void,static=True,object_abi=True,
                     calls={('direct',9,0):target},frame_plan=[(16,LAYOUT)])

    result = run(prefix+init+rest)
    assert 'greaSlot4 = @message;' in result['source']
    assert 'Sink.@Accept(new Packet { @Tag = greaSlot16, @Text = greaSlot20, @Time = greaSlot24 });' in result['source']
    assert sum(op['kind']=='managed-frame-copy' for op in result['stateIR']['operations']) == 2
    with pytest.raises(ValueError, match='before definite write'):
        run(prefix+rest)
    with pytest.raises(ValueError):
        run(prefix+init+'200228020141016a1a'+rest)  # Raw bits starting in padding.


def test_zero_call_requires_exact_wrapper_and_complete_bounded_zero_stores():
    hex_body = bytes.fromhex
    assert zero_wrapper(hex_body('00 20004100200110071a0b')) == 7
    assert zero_wrapper(hex_body('00 20004101200110071a0b')) is None
    # The else path carries an unknown call. Only a proved branch can skip it.
    body = hex_body('00 0240 20002001360200 20024105490d00 1007 0b 20000f0b')
    assert proves_fill(body,8,4)
    assert not proves_fill(body,8,8)
    assert not proves_fill(hex_body('00 20004101360200 20000b'),8,4)
    assert not proves_fill(hex_body('00 200020013a0000 20000b'),8,4)
    assert not proves_fill(hex_body('00 20002001360201 20000b'),8,4)
    assert not proves_fill(hex_body('00 20002001360200 41000b'),8,4)
    assert not proves_fill(hex_body('00 20002001360200 200010071a20000b'),8,4)


def test_zero_fill_proof_rejects_an_unproved_incoming_stack_alignment():
    only_aligned = bytes.fromhex('00 0240 2000410f710d00 20002001360200 0b 20000b')
    assert not proves_fill(only_aligned,16,4)


def test_direct_fill_clears_a_managed_reference_only_for_an_exact_private_zero_transfer():
    from grea.recovery.code.wasm.wasm_frame_zero import proves_transfer

    helper = bytes.fromhex('00 20002001360200 20000b')
    reference = dict(identity='string', storage='reference', type='string', name='input')
    start = '01017f 230041106b210220022400 20022000360208 '
    end = ' 2002280208 200241106a24000f0b'

    def bound(fn, size, dst, src, count):
        if fn == 7 and src is None and proves_transfer(helper, size, dst, src, count):
            return dict(functionIndex=fn)

    def run(fill):
        return lower(bytes.fromhex(start+fill+end), {}, [reference], reference,
                     static=True, object_abi=True, frame_transfer=bound)

    result = run('200241086a4100410410071a')
    operation, = [op for op in result['stateIR']['operations'] if op['kind']=='source-frame-zero-fill']
    assert (operation['offset'], operation['bytes'], operation['managedSlots'], operation['rawWords']) == (8,4,[8],[])
    assert operation['source'] == {'functionIndex':7}
    assert 'greaSlot8 = @input;\ngreaSlot8 = default;' in result['source']
    for unproved in ('200241086a4101410410071a', '2002410e6a4100410410071a',
                     '200241086a4100410410081a', '200241086a4100410410072102'):
        with pytest.raises(ValueError):
            run(unproved)


def test_word_clear_partitions_gaps_and_rejects_partial_or_overlapping_fields():
    from grea.recovery.code.wasm.wasm_frame_records import zero_word_layout

    slots = {8:member('Text','reference','string'), 16:member('Time','double')}
    assert zero_word_layout(4, 20, 32, slots) == ([8,16],[4,12])
    assert zero_word_layout(20, 4, 32, slots) is None
    assert zero_word_layout(8, 12, 32, slots) is None
    assert zero_word_layout(4, 20, 32, {**slots,20:member('Count','int')}) is None
    for start, count in ((-4,8),(0,0),(2,4),(4,7),(28,8)):
        assert zero_word_layout(start, count, 32, slots) is None


def test_native_fill_can_clear_raw_words_beside_a_managed_record():
    from grea.recovery.code.wasm.wasm_frame_zero import proves_transfer
    helper=bytes.fromhex('00 20002001360200 20000b')
    def bound(fn,size,dst,src,count):
        if fn==7 and src is None and proves_transfer(helper,size,dst,src,count):
            return dict(functionIndex=fn)
    body=bytes.fromhex('01017f 230041106b210120012400 200141086a4100410410071a 20012a0208 200141106a24000f0b')
    result=lower(body,{},[],dict(identity='float',type='float',storage='float'),static=True,object_abi=True,
                 frame_transfer=bound,frame_plan=[(0,dict(size=4,alignment=4,fields={0:member('Ref','reference','string')}))])
    op,=[r for r in result['stateIR']['operations'] if r['kind']=='source-frame-zero-fill']
    assert op['rawWords']==[8] and op['managedSlots']==[]
    with pytest.raises(ValueError):
        lower(body.replace(b'\x41\x08\x6a',b'\x41\x02\x6a'),{},[],dict(identity='float',type='float',storage='float'),
              static=True,object_abi=True,frame_transfer=bound,frame_plan=[(0,LAYOUT)])


def test_native_wide_copy_preserves_a_reference_and_scalar_after_two_definite_writes():
    reference = dict(identity='string',storage='reference',type='string',name='text')
    integer = dict(identity='int',storage='int',type='int',name='number')
    start = '01017f 230041106b210320032400 '
    low, high = '20032000360200 ', '20032001360204 '
    copy = '20032003290300370308 '
    end = '2003280208 200341106a24000f0b'

    def run(middle, **options):
        return lower(bytes.fromhex(start+middle+end), {}, [reference,integer], reference,
                     static=True, object_abi=True, **options)

    hints = []
    with pytest.raises(ValueError):
        run(low+high+copy, frame_hints=hints)
    origin, layout = hints[0]
    assert origin == 0 and {k:f['type'] for k,f in layout['fields'].items()} == {0:'string',4:'int'}
    result = run(low+high+copy, frame_plan=hints)
    assert 'greaSlot8 = greaSlot0;\ngreaSlot12 = greaSlot4;' in result['source']
    for other in (low+copy, low+high+copy.replace('370308','370204')):
        pending = []
        with pytest.raises(ValueError):
            run(other, frame_hints=pending)
        assert pending == []


def test_enumerator_current_assigns_a_typed_slot_only_on_paths_that_reach_the_write():
    from grea.recovery.code.wasm.wasm_frame_records import COPY
    from grea.recovery.code.wasm.wasm_enumerator_loops import ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE
    from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION

    field = member('Text','reference','string')
    layout = dict(size=4, alignment=4, fields={0:field})
    current = [(0x20,2),(ENUMERATOR_CURRENT,0,0,0x7f),(0x36,2,0)]
    plan = FrameRecords(current, FRAME, [(0,layout),(8,layout)])
    origin = plan.rewrite(current)
    marker, dispose = (FINALLY_REGION,0), (ENUMERATOR_DISPOSE,0)
    move = (COPY,0,8,4)
    protected, cleanup = (0x02,origin,[]), (0x02,[dispose],[])
    assert plan.writes_at_entry([marker,protected,cleanup,move])[id(move)] == {0}
    # The cleanup can use typed cells, but can run before the protected write.
    with pytest.raises(ValueError, match='before definite write'):
        plan.writes_at_entry([marker,protected,(0x02,[dispose,move],[])])
    assert plan.writes_at_entry([*origin,marker,(0x02,[],[]),(0x02,[dispose,move],[])])[id(move)] == {0}
    with pytest.raises(ValueError, match='before definite write'):
        plan.writes_at_entry([marker,(0x02,[(0x0d,0),*origin],[]),cleanup,move])


def test_protected_static_requires_exact_closed_base_identity():
    a = dict(typeKind=18,typeDefinitionIndex=1,name='Arg')
    b = dict(a,typeDefinitionIndex=2)
    parent = dict(typeKind=21,definition=dict(typeKind=18,typeDefinitionIndex=4),arguments=[a])
    assert exact_closed_parent(parent,4,[a])
    assert not exact_closed_parent(parent,5,[a])
    assert not exact_closed_parent(parent,4,[b])
    assert not exact_closed_parent(dict(parent,arguments=[dict(typeKind=19,genericParameterIndex=0)]),4,[a])


def test_hidden_record_result_preserves_reference_in_typed_scratch_slot():
    text = member('Text', 'reference', 'string')
    components = {0: text, 4: member('Count', 'int')}
    target = dict(metadataMethodIndex=9, name='Read', owner='Source', static=True,
                  parameters=[], result=dict(identity='17:9', storage='struct', type='Row',
                                             components=components), evidence={})
    # Allocate sixteen bytes, call with that destination, then return the reference slot.
    def run(load, offset=0):
        body = '00 230041106b210120012400 200141%02x6a41001009 2001%s 200141106a24000b' % (offset, load)
        return lower(bytes.fromhex(body), {}, [], text, object_abi=True, calls={('direct',9,0):target})

    source = run('280200')['source']
    assert 'string greaSlot0 = default;' in source and '.@Text;' in source
    with pytest.raises(ValueError):
        run('2a0200')  # A raw float load cannot reinterpret a managed reference.
    with pytest.raises(ValueError):
        run('280200', offset=1)


def test_unstructured_frame_replay_needs_every_cell_cleared_before_the_first_edge():
    from grea.recovery.code.wasm.wasm_frame_records import ZERO
    scalar=dict(identity='short',type='short',storage='short')
    layout=dict(size=2,alignment=2,fields={0:scalar})
    record=FrameRecords([],dict(size=16,local=1),[(12,layout),(14,layout)])
    first,second=(ZERO,12,2),(ZERO,14,2)
    assert record.cleared_before_branch([first,second,(0x02,)])
    assert not record.cleared_before_branch([first,(0x0d,0),second])
    assert not record.cleared_before_branch([(0x03,),first,second])
    with pytest.raises(ValueError,match='splits a managed field'):
        record.cleared_before_branch([(ZERO,12,1)])


def test_spilled_record_preserves_both_fields_at_each_destination_and_rejects_other_uses():
    from grea.recovery.code.wasm.wasm_frame_records import COPY
    fields = {0: member('Name', 'reference', 'string'), 4: member('Count', 'int')}
    layout = dict(size=8, alignment=4, fields=fields)
    load = [(0x20, 2), (0x29, 3, 16), (0x21, 3)]
    def store_to(at):
        return [(0x20, 2), (0x20, 3), (0x37, 2, at)]

    stores = store_to(8) + store_to(0)
    later_definition = [(0x42, 17), (0x21, 3), (0x20, 3), (0x1a,), (0x0b,)]
    code = load + stores + later_definition
    plan = FrameRecords(code, FRAME, [(0, layout)])
    assert plan.rewrite(code) == [(COPY, 16, 8, 8), (COPY, 16, 0, 8)] + later_definition
    assert plan.slots == {n + offset: f for n in (0, 8, 16) for offset, f in fields.items()}
    # An observed raw value, overlap with the source, or a conditional replacement
    # reaching another use prevents the original snapshot from being split up.
    for tail in (stores + [(0x20, 3), (0x1a,)], store_to(12) + store_to(0),
                 store_to(32) + store_to(0), stores + [(0x41, 0), (0x04,), (0x42, 1), (0x21, 3),
                                                       (0x0b,), (0x20, 3), (0x1a,)]):
        raw = load + tail + [(0x0b,)]
        assert FrameRecords(raw, FRAME, [(0, layout)]).rewrite(raw) == raw


def test_loop_and_exception_edges_require_a_field_write_on_every_incoming_path():
    from grea.recovery.code.wasm.wasm_frame_records import COPY, ZERO
    from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION
    layout = dict(size=8, alignment=4, fields={0:member('Name','reference','string'), 4:member('Count','int')})
    plan = FrameRecords([], FRAME, [(0, layout), (8, layout)])
    clear, move, read = (ZERO, 0, 8), (COPY, 0, 8, 8), (0x28, 2, 8)
    loop = (0x03, [clear, move, read, (0x0c, 0)], [])
    assert plan.writes_at_entry([loop])[id(read)] == {0, 4, 8, 12}
    assert plan.writes_at_entry([(0x04, [clear, move, read], [read])])[id(read)] == set()
    for body in (
        [(0x02, [(0x0d, 0), clear], []), move],
        [(EXCEPTION_REGION, 0), (0x04, [clear], []), move],
        [(0x03, [move, clear, (0x0c, 0)], [])],
        [(ZERO, 0, 4), move],
    ):
        with pytest.raises(ValueError, match='before definite write'):
            plan.writes_at_entry(body)


def test_typed_producer_rechecks_instruction_destination_and_definite_write_on_all_paths():
    from grea.recovery.code.wasm.wasm_frame_records import COPY, FrameWriteSites
    field = dict(identity='17:9', storage='managed-value', type='Row', payloadBytes=16)
    layout = dict(size=16, alignment=4, fields={0:field})
    direct, indirect, move = (0x10, 9), (0x11, 3, 0), (COPY, 0, 16, 16)
    code = [direct, indirect, move]
    records = FrameRecords([], FRAME, [(0,layout),(16,layout)])
    candidates = {}
    discover = FrameWriteSites(code,candidates,None)
    for call in (direct,indirect):
        discover.observe(call,0,field)
    final = FrameWriteSites(code,None,candidates)
    final.bind(records)
    assert records.writes_at_entry([(0x04,[direct],[indirect]),move])[id(move)] == {0}
    with pytest.raises(ValueError,match='before definite write'):
        records.writes_at_entry([(0x04,[direct],[]),move])
    final.observe(direct,0,field)
    final.observe(indirect,16,field)
    with pytest.raises(ValueError,match='not proved'):
        final.verify()
    final.observe(indirect,0,field)
    final.verify()
    with pytest.raises(ValueError,match='differs'):
        FrameWriteSites([direct,(0x11,4,0),move],None,candidates).bind(records)
    shared = {}
    aliases = FrameWriteSites([direct,indirect,direct],shared,None)
    aliases.observe(direct,0,field)
    assert not shared
    with pytest.raises(ValueError,match='differs'):
        FrameWriteSites([direct,indirect,direct],None,candidates).bind(records)
    both = {}
    discover = FrameWriteSites(code,both,None)
    discover.observe(direct,0,field,argument=0)
    discover.observe(direct,16,field,argument=1)
    final = FrameWriteSites(code,None,both)
    final.bind(records)
    assert records.writes_at_entry([direct,move])[id(move)] == {0,16}
    final.observe(direct,0,field,argument=0)
    final.observe(direct,16,field,argument=0)
    with pytest.raises(ValueError,match='not proved'):
        final.verify()
    final.observe(direct,16,field,argument=1)
    final.verify()


def aggregate_reference_body(*, write_other_branch=True, field_read=(0x28,2,32), early_ref=False):
    from recovery.code.wasm.test_enumerator_loops import encode

    members = {0: member('Text', 'reference', 'string'), 4: member('Count', 'int'),
               8: member('Stamp', 'long')}
    number = dict(member('Value','int'),name='value')
    row = dict(identity='17:9',storage='struct',type='AggregateRow',typeDefinitionIndex=9,payloadBytes=16)
    void = dict(identity='void',storage='void',type='void')

    def target(name, parameters):
        return dict(metadataMethodIndex=len(name),name=name,owner='AggregateReferenceFixture',static=True,
                    parameters=parameters,result=void,evidence={})

    fp = (0x20,2)
    write = [fp,(0x41,16),(0x6a,),fp,(0x41,32),(0x6a,),(0x20,0),(0x41,0),(0x10,7)]
    mutate = [fp,(0x41,16),(0x6a,),(0x41,0),(0x10,8)]
    code = [(0x23,0),(0x41,48),(0x6b,),(0x22,2),(0x24,0)]
    if early_ref:
        code += mutate
    code += [(0x20,0),(0x04,),*write,(0x05,),*(write if write_other_branch else []),(0x0b,),
             *copy(16,0,True),*copy(24,8,True),*mutate,
             fp,fp,(0x41,16),(0x6a,),(0x20,0),(0x41,0),(0x10,9),
             fp,field_read,fp,(0x41,48),(0x6a,),(0x24,0),(0x0b,)]
    calls = {('direct',7,0):target('Fill',[dict(row,byRef='out'),dict(row,byRef='out'),number]),
             ('direct',8,0):target('Mutate',[dict(row,byRef='ref')]),
             ('direct',9,0):target('Compare',[dict(row,frameValueBytes=16),dict(row,frameValueBytes=16),number])}
    def run(**plans):
        return lower(encode(code,1),{},[number],members[0],calls=calls,value_layout={9:members}.get,
                     object_abi=True,static=True,force_definition_webs=True,**plans)
    layout = dict(size=16,alignment=4,fields={0:dict(row,storage='managed-value')})
    writes = {}
    run(frame_plan=[(16,layout),(32,layout)],frame_write_hints=writes)
    assert sorted((argument,proof[1]) for (_,argument),proof in writes.items()) == [(0,16),(0,16),(1,32),(1,32)]
    return run(frame_plan=[(16,layout),(32,layout)],frame_write_plan=writes)


def aggregate_reference_fixture(entry):
    source = """struct AggregateRow
{
    public string Text;
    public int Count;
    public long Stamp;
}
class AggregateReferenceFixture
{
    static void Fill(out AggregateRow first, out AggregateRow second, int value)
    {
        first = new AggregateRow { Text = "original", Count = value, Stamp = long.MinValue + value };
        if (value < 0) throw new System.InvalidOperationException("producer failed");
        second = new AggregateRow { Text = value == 0 ? null : "result" };
    }
    static void Mutate(ref AggregateRow item)
    {
        item.Text = "changed";
        item.Count++;
    }
    static void Compare(AggregateRow original, AggregateRow changed, int value)
    {
        if (original.Text != "original" || original.Count != value ||
            changed.Text != "changed" || changed.Count != value + 1 ||
            original.Stamp != long.MinValue + value || changed.Stamp != original.Stamp)
            throw new System.Exception("frame copy or alias");
    }
    static string Read(int value)
    {
        BODY
    }
    public static int ENTRY()
    {
        if (Read(0) != null || Read(5) != "result") return 1;
        try { Read(-1); }
        catch (System.InvalidOperationException ex) { return ex.Message == "producer failed" ? 0 : 2; }
        return 3;
    }
}
"""
    return source.replace('BODY',aggregate_reference_body()['source']).replace('ENTRY',entry)


def test_aggregate_out_slots_keep_independent_definite_writes_and_copy(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    result = aggregate_reference_body()
    operations = result['stateIR']['operations']
    assert {(op['offset'],op['byRef']) for op in operations if op['kind']=='frame-aggregate-reference'} == {
        (16,'out'),(32,'out'),(16,'ref')}
    assert [(op['offset'],op['bytes']) for op in operations if op['kind']=='aggregate-frame-member'] == [(32,4)]
    run_managed(tmp_path,aggregate_reference_fixture('Main'))
    for change, message in (
        (dict(write_other_branch=False),'before definite write'),
        (dict(early_ref=True),'before definite write'),
        (dict(field_read=(0x29,3,48)),'frame'),
        (dict(field_read=(0x28,2,46)),'not aligned'),
    ):
        with pytest.raises(ValueError,match=message):
            aggregate_reference_body(**change)


def test_native_transfer_requires_exact_bytes_return_and_source_and_destination_bounds():
    from grea.recovery.code.wasm.wasm_frame_zero import proves_transfer
    copy = bytes.fromhex('00 20002001280200360200 20000b')
    assert proves_transfer(copy,32,16,0,4)
    assert not proves_transfer(copy,32,2,0,4)
    assert not proves_transfer(copy,32,30,0,4)
    assert not proves_transfer(copy,32,16,0,8)
    for mutation in ('00 20002001280201360200 20000b', '00 20002001280200360200 20010b',
                     '00 20002001280200360200 200141003a0000 20000b'):
        assert not proves_transfer(bytes.fromhex(mutation),32,16,0,4)


def test_native_copy_propagates_layout_only_from_exact_private_frame_operands():
    from grea.recovery.code.wasm.wasm_frame_records import COPY, native_transfers
    frame = dict(size=32,local=1)
    get = (0x20,1)
    code = [get,(0x41,16),(0x6a,),get,(0x41,12),(0x10,7),(0x1a,),(0x0b,)]
    def resolve(fn, size, dst, src, count):
        assert (fn,size,dst,src,count) == (7,32,16,0,12)
        return dict(sha256='source')
    sites = native_transfers(code, frame, resolve)
    records = FrameRecords(code, frame, [(0,LAYOUT)], sites)
    row, _ = records.rewrite(code)
    assert row == (COPY,0,16,12) and records.native_helpers[id(row)] == dict(sha256='source')
    with pytest.raises(ValueError, match='before definite write'):
        records.assign(16,12,set(),0)
    for change in (code[:3]+[(0x20,0)]+code[4:],code[:6]+[(0x21,2)]+code[7:]):
        assert not native_transfers(change,frame,resolve)
