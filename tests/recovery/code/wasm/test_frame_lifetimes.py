import pytest

from grea.recovery.code.wasm.wasm_frame_records import COPY, FrameRecords, native_transfers
from grea.recovery.code.wasm.wasm_frame_zero import proves_fill, proves_member_copy, proves_transfer
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed

FP = (0x20, 2)
INT = dict(identity='int',storage='int',type='int')
FLOAT = dict(identity='float',storage='float',type='float')
ROW = dict(identity='17:9',storage='struct',type='FrameRow',typeDefinitionIndex=9,frameValueBytes=16)
OPTION = dict(identity='closed:System.Nullable<long>',storage='struct',type='System.Nullable<long>',
              typeDefinitionIndex=10,payloadBytes=16,frameValueBytes=16,nullableFrameLayout={'bytes':16})
ZERO_HELPER = bytes.fromhex('00 20002001360200 20002001360204 20002001360208 2000200136020c 20000b')
COPY_HELPER = bytes.fromhex('00 20002001280200360200 20002001280204360204 20002001280208360208 2000200128020c36020c 20000b')


def address(offset):
    return [FP,(0x41,offset),(0x6a,)] if offset else [FP]


def frame(size):
    return [(0x23,0),(0x41,size),(0x6b,),(0x22,2),(0x24,0)], [
        FP,(0x41,size),(0x6a,),(0x24,0),(0x0b,)]


def lane(src,dst):
    return [FP,FP,(0x29,3,src),(0x37,3,dst)]


def target(name,parameters,result,owner,method):
    return dict(metadataMethodIndex=method,name=name,owner=owner,static=True,
                parameters=parameters,result=result,evidence={})


def test_live_clear_can_preserve_the_original_typed_extent():
    from grea.recovery.code.wasm.wasm_frame_lifetimes import fold_private_zero_fills

    fp = dict(local=2, size=16)
    clear = [FP, (0x41,8), (0x10,7)]
    rest = [FP, (0x41,5), (0x36,2,4), FP, (0x10,8), (0x0b,)]
    rows = clear + rest
    transfers = {0: (3, None, 0, 8, dict(functionIndex=7))}
    signature = lambda fn: dict(params=[0x7f] * (2 if fn == 7 else 1), results=[])
    observe = lambda key, args: ([(0,0,8)], [], None) if key == ('direct',8,0) else None
    args = (rows, fp, transfers, signature, None, observe, local_webs)

    trimmed, proof = fold_private_zero_fills(*args)
    assert trimmed == [FP, (0x41,0), (0x36,2,0)] + rest
    assert proof[0]['retainedWords'] == [0]
    assert fold_private_zero_fills(*args, trim_live_clears=False) == (rows, [])
    assert fold_private_zero_fills(rows, fp, {}, *args[3:], trim_live_clears=False) == (rows, [])


def test_zeroed_record_with_exact_reference_member_and_whole_copy(tmp_path):
    text = dict(identity='string', storage='reference', type='string')
    member = dict(text, declaringTypeIndex=9, metadataFieldIndex=12, sourceFieldVisibility=6, target='Text')
    void = dict(identity='void', storage='void', type='void')
    head, tail = frame(32)
    body = [*head, *address(16), (0x41,16), (0x10,7),
            *address(16), (0x20,0), (0x36,2,4),
            *address(0), *address(16), (0x41,16), (0x10,8), (0x1a,),
            *address(0), (0x41,0), (0x10,9), *tail]
    calls = {('direct',9,0): target('Take',[ROW],void,'Probe',9)}
    signatures = {n: dict(params=[0x7f] * width, results=result)
                  for n, width, result in ((7, 2, []), (8, 3, [0x7f]), (9, 2, []))}

    def recover(fields):
        options = dict(static=True, object_abi=True, calls=calls.get, function_signature=signatures.get,
                       value_layout=lambda i: fields if i == 9 else {}, stack_globals=frozenset({0}),
                       frame_zero_payload_size=lambda _:16, trim_live_clears=False,
                       frame_zero=lambda key, at, count: dict(functionIndex=7)
                       if key == ('direct',7,0) and proves_fill(ZERO_HELPER, at, count) else None,
                       frame_transfer=lambda fn, size, dst, src, count: dict(functionIndex=8)
                       if fn == 8 and proves_transfer(COPY_HELPER, size, dst, src, count) else None)
        source = encode(body, 1)
        parameters = [dict(text, name='input')]
        hints, writes = [], {}
        lower(source, {}, parameters, void, **options, diagnostic=True, frame_hints=hints, frame_write_hints=writes)
        return lower(source, {}, parameters, void, **options, frame_plan=hints, frame_write_plan=writes)

    result = recover({4: member})
    assert any(op['kind'] == 'aggregate-frame-member-write' for op in result['stateIR']['operations'])
    run_managed(tmp_path, 'struct FrameRow { public int Code; public string Text; public long Count; } '
                'class Probe { static string expected; static void Take(FrameRow v) { '
                'if (!object.ReferenceEquals(v.Text, expected) || v.Code != 0 || v.Count != 0) '
                'throw new System.Exception(); } static void Read(string input) { ' + result['source'] +
                ' } static void Main() { expected = new string(\'x\', 1); Read(expected); expected = null; Read(null); } }')
    for wrong in ({0: member}, {4: dict(member, sourceFieldReadonly=True)},
                  {4: dict(member, sourceExplicitLayout=True)}, {4: dict(member, declaringTypeIndex=10)}):
        with pytest.raises(ValueError, match='conflicting frame value layouts'):
            recover(wrong)


@pytest.mark.parametrize('offset, described, payload, allowed', [
    (32, ROW, None, True),
    (36, ROW, None, False),
    (12, ROW, None, False),
    (32, dict(ROW, byRef='ref'), None, False),
    (32, dict(FLOAT, typeDefinitionIndex=9, components={0: FLOAT}), 16, True),
    (32, dict(FLOAT, typeDefinitionIndex=9, components={0: FLOAT}), 20, False),
    (32, dict(FLOAT, typeDefinitionIndex=9, components={0: FLOAT}), None, False),
])
def test_nested_call_bounds_cover_the_registered_argument_extent(offset, described, payload, allowed):
    from grea.recovery.code.wasm.wasm_finally_regions import _Unsupported
    from grea.recovery.code.wasm.wasm_frame_lifetimes import private_call_effect
    from grea.recovery.code.wasm.wasm_nested_frames import prove_nested_accesses

    prefix = [*address(offset), (0x41,0), (0x10,7)]
    abi = lambda _: dict(params=[0x7f, 0x7f], results=[])
    void = dict(identity='void', storage='void', type='void')
    calls = {('direct',7,0): target('Take',[described],void,'Probe',7)}

    def contract(key, args):
        return private_call_effect(key, args, calls.get, None, None, None, payload_size=lambda _: payload)

    def prove(*suffix):
        rows = [*prefix, *suffix, (0x0b,)]
        bounds = {i: 16 for i in range(len(rows) - 1)}
        prove_nested_accesses(rows, dict(local=2, size=48), bounds, {}, abi, None, contract, local_webs)

    if allowed:
        prove()
        load = [FP, (0x28,2,offset), (0x1a,)]
        with pytest.raises(_Unsupported):
            prove(*load)
        prove(FP, (0x41,0), (0x36,2,offset), *load)
    else:
        with pytest.raises(_Unsupported):
            prove()


def lifetime_body(*, stale_read=False):
    head,tail = frame(48)
    live = [*address(0),(0x41,0),(0x10,7),
            *address(16),*address(0),(0x41,16),(0x10,8),(0x1a,)]
    if stale_read:
        live += [FP,(0x29,3,8),(0x1a,)]
    live += [*address(16),(0x41,0),(0x10,9),(0x21,3)]
    other = [FP,(0x42,0),(0x37,3,0),*lane(0,32),
             FP,(0x2a,2,32),(0x41,0),(0x10,10),(0x21,3)]
    code = [*head,(0x20,0),(0x04,),*live,(0x05,),*other,(0x0b,),(0x20,3),*tail]
    owner='FrameLifetimeFixture'
    calls={('direct',7,0):target('Make',[],ROW,owner,7),
           ('direct',9,0):target('UseWhole',[ROW],INT,owner,9),
           ('direct',10,0):target('UseOther',[FLOAT],INT,owner,10)}
    signatures={n:dict(params=args,results=ret) for n,args,ret in (
        (7,[0x7f]*2,[]),(8,[0x7f]*3,[0x7f]),(9,[0x7f]*2,[0x7f]),(10,[0x7d,0x7f],[0x7f]))}
    def transfer(fn,length,dst,src,count):
        if fn==8 and proves_transfer(COPY_HELPER,length,dst,src,count):
            return dict(functionIndex=8)
    body = encode(code,2)
    caller = dict(INT,name='whole')
    options = dict(calls=calls.get,static=True,object_abi=True,function_signature=signatures.get,frame_transfer=transfer)
    hints,writes=[],{}
    lower(body,{},[caller],INT,diagnostic=True,frame_hints=hints,frame_write_hints=writes,**options)
    return lower(body,{},[caller],INT,frame_plan=hints,frame_write_hints=writes,**options)


def lifetime_fixture(entry):
    source="""struct FrameRow
{
    public long Head;
    public long Tail;
}
class FrameLifetimeFixture
{
    static FrameRow Make() => new FrameRow { Head = 3, Tail = long.MinValue };
    static int UseWhole(FrameRow row) => row.Head == 3 && row.Tail == long.MinValue ? 1 : -1;
    static int UseOther(float number) => System.BitConverter.SingleToInt32Bits(number) == 0 ? 2 : -2;
    static int Run(int whole) { BODY }
    public static int ENTRY() => Run(1) == 1 && Run(0) == 2 ? 0 : 1;
}
"""
    return source.replace('BODY',lifetime_body()['source']).replace('ENTRY',entry)


def test_result_snapshot_moves_only_with_dead_original_bytes(tmp_path):
    proof, = [o for o in lifetime_body()['stateIR']['operations'] if o['kind']=='frame-result-lifetime']
    assert (proof['sourceOffset'],proof['offset'],proof['bytes']) == (0,16,16)
    run_managed(tmp_path,lifetime_fixture('Main'))
    with pytest.raises(ValueError,match='splits a managed field'):
        lifetime_body(stale_read=True)


def reused_result_case():
    source = 'ReusedResultFixture'
    row = dict(ROW,type='ReusedIterator',enumeratorLayout={'members':[]},genericArguments=[],
               payloadBytes=16,returnStorage={'bytes':16})
    current = dict(ROW,type='ReusedEntry',identity='17:10',typeDefinitionIndex=10,
                   frameValueBytes=12,returnStorage={'bytes':12})
    input_value = dict(ROW,type='ReusedInput',identity='17:11',typeDefinitionIndex=11,
                       components={0:dict(INT,target='First'),4:dict(INT,target='Last')})
    del input_value['frameValueBytes']
    boolean = dict(identity='bool',storage='bool',type='bool')
    void = dict(identity='void',storage='void',type='void')
    iterator = dict(owner=row['type'],static=False,receiverTypeName=row['type'],
                    receiverTypeIndex=9,valueReceiver=row)
    calls = {
        6:target('ReadInput',[],input_value,source,6),
        7:target('Make',[INT],row,source,7),
        9:dict(target('MoveNext',[],boolean,source,9),**iterator),
        10:target('Record',[INT],void,source,10),
        11:dict(target('get_Current',[],current,source,11),propertyKind='get',propertyName='Current',**iterator),
        12:target('Result',[],INT,source,12),
    }
    signatures = {n:dict(params=[0x7f]*count,results=[0x7f]*results)
                  for n,count,results in ((6,2,0),(7,3,0),(8,3,1),(9,2,1),(10,2,0),(11,3,0),(12,1,1))}
    first = [*address(24),(0x41,0),(0x10,6),FP,(0x28,2,24),(0x41,0),(0x10,10)]
    factory = [*address(24),(0x20,0),(0x41,0),(0x10,7),*address(56),*address(24),
               (0x41,16),(0x10,8),(0x1a,)]
    step = [*address(56),(0x41,0),(0x10,9),(0x45,),(0x0d,1)]
    snapshot = [*address(24),*address(56),(0x41,0),(0x10,11),FP,(0x28,2,24),(0x41,0),(0x10,10)]
    loop = [(0x02,),(0x03,),*step,*snapshot,(0x0c,0),(0x0b,),(0x0b,)]
    end = [(0x41,0),(0x10,12)]

    def transfer(fn,size,dst,src,count):
        if fn==8 and proves_transfer(COPY_HELPER,size,dst,src,count):
            return dict(functionIndex=8)

    options = dict(calls=lambda key:calls.get(key[1]),static=True,object_abi=True,
                   function_signature=signatures.get,frame_transfer=transfer,
                   value_descriptor={9:row,10:current}.get,
                   value_layout=lambda ti:{0:dict(INT,target='Value')} if ti==10 else None)
    return first, factory, loop, end, options


def reused_result_fixture(entry):
    first,factory,loop,end,options = reused_result_case()
    head,tail = frame(96)
    body = encode([*head,*first,*factory,*loop,*end,*tail],1)
    result = lower(body,{},[dict(INT,name='count')],INT,frame_lifetimes=True,**options)
    proof, = [op for op in result['stateIR']['operations'] if op['kind']=='reaching-frame-result-lifetimes']
    assert {(r['sourceOffset'],r['bytes']) for r in proof['results']}=={(24,8),(24,16),(24,12)}
    assert proof['results'][0]['offset']==56 and proof['results'][1]['offset']==96
    assert result['stateIR']['scratchFrame']['size']==proof['sourceFrameBytes']==96
    assert proof['results'][1]['virtualLocal']
    return ("""
struct ReusedInput { public int First, Last; }
struct ReusedEntry { public int Value, Spare, Third; }
struct ReusedIterator
{
    public int Limit, Index;
    public int Extra, Reserved;
    public bool MoveNext() => ++Index <= Limit;
    public ReusedEntry Current => new ReusedEntry { Value = 10 * Index, Spare = -1, Third = -2 };
}
class ReusedResultFixture
{
    static int total;
    static int failOn;
    static ReusedInput ReadInput() => new ReusedInput { First = 3, Last = -42 };
    static ReusedIterator Make(int count) => new ReusedIterator { Limit = count };
    static void Record(int value)
    {
        if (value == failOn)
            throw new System.InvalidOperationException();
        total += value;
    }
    static int Result() => total;
    static int Run(int count) { BODY }
    public static int ENTRY()
    {
        total = 0;
        if (Run(0) != 3) return 1;
        total = 0;
        if (Run(3) != 63) return 2;
        total = 0;
        failOn = 20;
        try { Run(3); return 3; }
        catch (System.InvalidOperationException) { if (total != 13) return 4; }
        finally { failOn = 0; }
        total = 0;
        return Run(2) == 33 ? 0 : 5;
    }
}
""".replace('BODY',result['source']).replace('ENTRY',entry))


def test_reused_result_definitions_in_a_loop(tmp_path):
    run_managed(tmp_path,reused_result_fixture('Main'))


def test_reused_result_lifetimes_refuse_stale_bytes_and_cleanup_observers():
    from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION
    from grea.recovery.code.wasm.wasm_frame_lifetimes import private_call_effect, split_result_lifetimes
    from grea.recovery.code.wasm.wasm_state_ir import local_webs

    first,factory,loop,end,options = reused_result_case()
    f = dict(local=2,size=96)
    def recover(protected,cleanup=(),capture=56):
        body = [*first,*factory,(FINALLY_REGION,0),(0x02,),*protected,(0x0b,),
                (0x02,),*cleanup,(0x0b,),*end,(0x0b,)]
        code = [tuple(list(row)) for row in body]
        transfers = native_transfers(code,f,options['frame_transfer'])
        return split_result_lifetimes(code,f,transfers,options['function_signature'],lambda _:None,
                                      lambda k,a:private_call_effect(k,a,options['calls'],None,None,None),
                                      local_webs,cleanups=[dict(captures=[capture])])

    result = recover(loop)
    assert result and result[3][0]['cleanupConsumers']
    assert result[3][0]['cleanupConsumers'][0] in result[3][0]['destinationConsumers']
    stale = [FP,(0x28,2,24),(0x1a,)]
    assert recover(loop,cleanup=stale) is None
    assert recover(loop, capture=24) is None
    # The loop exit can see either the factory or the last Current.
    assert recover([*loop,*stale]) is None


def closed_list_frame_body(*, split_zero=True, partial_write=False, explicit_zero=False, late_zero=False):
    fp = (0x20,3)
    # An entry store may reclaim the trailing MethodInfo parameter as scratch.
    slot = 2 if explicit_zero or late_zero else 4
    read_slot = (0x20,slot)
    write_slot = (0x21,slot)
    entry = [(0x41,0),write_slot] if explicit_zero else []
    type_args = [dict(name='ClosedListFixtureItem',typeKind=18,typeDefinitionIndex=12)]
    list_type = 'System.Collections.Generic.List<ClosedListFixtureItem>'
    result = dict(type=list_type,identity='closed:'+list_type,storage='reference',
                  genericDefinitionIndex=13,genericArguments=type_args)
    packed = dict(type='ulong',identity='ulong',storage='ulong')
    void = dict(type='void',identity='void',storage='void')
    value = dict(type='ClosedListFramePair',identity='17:41',storage='struct',typeDefinitionIndex=41,
                 components={0:dict(FLOAT,target='First'),4:dict(FLOAT,target='Second')})
    narrower = dict(value,components={0:value['components'][0]})

    def call_with_output(method):
        return [fp,(0x41,16),(0x6a,),read_slot,(0x41,0),(0x10,method)]

    code = [(0x23,0),(0x41,32),(0x6b,),(0x22,3),(0x24,0),*entry,
            (0x20,0),(0x28,2,12),(0x21,5),
            *([(0x41,0),write_slot] if late_zero else []),(0x20,5),(0x04,),
            (0x02,),(0x03,),read_slot,(0x20,5),(0x4e,),(0x0d,1),
            (0x20,1),(0x04,),*call_with_output(6),(0x05,),*call_with_output(7),(0x0b,),
            fp,(0x29,3,16),(0x41,0),(0x10,8),read_slot,(0x41,1),(0x6a,),write_slot,(0x0c,0),(0x0b,),(0x0b,),
            (0x20,0),write_slot,(0x0b,),read_slot,fp,(0x41,32),(0x6a,),(0x24,0),(0x0b,)]
    name = 'ClosedListFrameFixture'
    calls = {('direct',6,0):target('Forward',[INT],value,name,6),
             ('direct',7,0):target('Alternate',[INT],narrower if partial_write else value,name,7),
             ('direct',8,0):target('Record',[packed],void,name,8)}
    signatures = {6:dict(params=[0x7f]*3,results=[]),7:dict(params=[0x7f]*3,results=[]),
                  8:dict(params=[0x7e,0x7f],results=[])}

    def getter(ti,offset,op,align,generic=None):
        if (ti,offset,op,align,generic)==(None,12,0x28,2,(13,type_args)):
            return dict(INT,target='Count',inlinedAccessor=dict(metadataMethodIndex=90))

    return lower(encode(code,3),{},[dict(result,name='items'),dict(INT,name='choice')],result,
                 static=True,object_abi=True,calls=calls.get,function_signature=signatures.get,
                 inlined_read=getter,split_zero_locals=split_zero,split_zero_assignments=late_zero and split_zero,
                 verify_frame_reads=True)


def closed_list_frame_fixture(entry, *, test_late_zero=False):
    lifted = closed_list_frame_body()
    explicit = closed_list_frame_body(explicit_zero=True)
    late = closed_list_frame_body(late_zero=True) if test_late_zero else None
    if late:
        shared, = [o for o in late['stateIR']['operations'] if o['kind']=='shared-local-zero-write']
        assert (shared['nativeLocal'],shared['webs']) == (2,2)
    proof, = [o for o in lifted['stateIR']['operations'] if o['kind']=='definite-frame-reads']
    zero, = [o for o in explicit['stateIR']['operations'] if o['kind']=='source-zero-local-entry']
    assert zero['nativeLocals'] == [2]
    read, = proof['reads']
    assert read['ranges']==[dict(offset=16,bytes=8)]
    assert set(read['reachingWrites']) == {w['sourceInstruction'] for w in proof['writes']}
    assert '.@Count' in lifted['source'] and 90 in lifted['dependenciesNotClaimedRestored']
    return ("""
using System;
using System.Collections.Generic;

sealed class ClosedListFixtureItem {}
struct ClosedListFramePair { public float First, Second; }
class ClosedListFrameFixture
{
    static int total;
    static ClosedListFramePair Forward(int i) => new ClosedListFramePair { First = i + 1, Second = i + 4 };
    static ClosedListFramePair Alternate(int i) => new ClosedListFramePair { First = -i - 1, Second = 3 };
    static void Record(ulong pair)
    {
        int low = unchecked((int)pair);
        int high = unchecked((int)(pair >> 32));
        total += (int)BitConverter.Int32BitsToSingle(low) + 10 * (int)BitConverter.Int32BitsToSingle(high);
    }
    static List<ClosedListFixtureItem> Run(List<ClosedListFixtureItem> items, int choice) { IMPLICIT_BODY }
    static List<ClosedListFixtureItem> RunExplicit(List<ClosedListFixtureItem> items, int choice) { EXPLICIT_BODY }
    LATE_METHOD
    static int Check(Func<List<ClosedListFixtureItem>, int, List<ClosedListFixtureItem>> run)
    {
        total = 0;
        var items = new List<ClosedListFixtureItem>();
        if (run(items, 0) != null || total != 0) return 1;
        items.Add(new ClosedListFixtureItem());
        if (!ReferenceEquals(run(items, 0), items) || total != 29) return 2;
        total = 0;
        items.Add(new ClosedListFixtureItem());
        items.Add(new ClosedListFixtureItem());
        if (!ReferenceEquals(run(items, 1), items) || total != 156) return 3;
        try { run(null, 1); return 4; }
        catch (NullReferenceException) { return 0; }
    }
    public static int ENTRY()
    {
        int implicitResult = Check(Run);
        if (implicitResult != 0) return implicitResult;
        int explicitResult = Check(RunExplicit);
        if (explicitResult != 0) return 4 + explicitResult;
        LATE_CHECK
    }
}
""".replace('IMPLICIT_BODY',lifted['source']).replace('EXPLICIT_BODY',explicit['source']).replace('ENTRY',entry)
        .replace('LATE_METHOD', 'static List<ClosedListFixtureItem> RunLate(List<ClosedListFixtureItem> items, int choice) { '
                 + late['source'] + ' }' if late else '')
        .replace('LATE_CHECK', 'int lateResult = Check(RunLate); return lateResult == 0 ? 0 : 8 + lateResult;'
                 if late else 'return 0;'))


def test_closed_list_count_and_loop_index_do_not_inherit_the_returned_reference(tmp_path):
    run_managed(tmp_path,closed_list_frame_fixture('Main',test_late_zero=True))
    with pytest.raises(ValueError,match='reference ordering'):
        closed_list_frame_body(split_zero=False)
    with pytest.raises(ValueError,match='control-flow local type differs'):
        closed_list_frame_body(split_zero=False,late_zero=True)


def test_definite_frame_writes_require_both_lanes_even_on_the_first_iteration():
    with pytest.raises(ValueError,match='read precedes definite write on a reaching path'):
        closed_list_frame_body(partial_write=True)


def test_frame_read_after_block_exit_uses_the_writing_predecessor(tmp_path):
    head,tail = frame(32)
    writes = [FP,(0x41,27),(0x36,2,8)]
    exits = [(0x05,),(0x41,0),*tail[:-1],(0x0f,),(0x0b,),(0x0b,)]
    read = [FP,(0x28,2,8)]
    code = [*head,(0x02,),(0x20,0),(0x04,),*writes,(0x0c,1),*exits,*read,*tail]
    options = dict(static=True,object_abi=True,function_signature=lambda _:None)
    arg = dict(INT,name='choice')
    result = lower(encode(code,1),{},[arg],INT,**options)
    assert lower(encode(code,1),{},[arg],INT,verify_frame_reads=True,**options)['source'] == result['source']
    run_managed(tmp_path,'''class Probe {
        static int Run(int choice) { BODY }
        static int Main() => Run(0)==0 && Run(1)==27 ? 0 : 1;
    }'''.replace('BODY',result['source']))
    bad = [*head,(0x02,),(0x20,0),(0x04,),*writes,(0x0c,1),(0x0b,),(0x0b,),*read,*tail]
    with pytest.raises(ValueError,match='frame read precedes definite write'):
        lower(encode(bad,1),{},[arg],INT,**options)
    with pytest.raises(ValueError,match='read precedes definite write on a reaching path'):
        lower(encode(bad,1),{},[arg],INT,verify_frame_reads=True,**options)


def narrow_frame_result(*, skip_alternate_write=False):
    from grea.recovery.code.wasm.state_fragments import recheck_narrow_frame_layout

    boolean = dict(identity='bool',storage='bool',type='bool')
    void = dict(identity='void',storage='void',type='void')
    owner = 'NarrowFrameFixture'
    mutate = target('Mutate',[dict(f,byRef='ref') for f in (boolean,boolean,FLOAT)],void,owner,7)
    finish = target('Finish',[boolean,boolean,FLOAT],INT,owner,8)
    head,tail = frame(16)
    alternate = [] if skip_alternate_write else [FP,(0x41,0),(0x3a,0,15)]
    code = [*head, FP,(0x41,0),(0x3a,0,14), (0x20,0),(0x04,),
            FP,(0x41,1),(0x3a,0,15),(0x05,),*alternate,(0x0b,),
            FP,(0x41,0),(0x36,2,8),
            *address(15),*address(14),*address(8),(0x41,0),(0x10,7),
            FP,(0x2d,0,15),FP,(0x2d,0,14),FP,(0x2a,2,8),(0x41,0),(0x10,8),*tail]
    calls = {('direct',7,0):mutate,('direct',8,0):finish}
    options = dict(static=True,object_abi=True,calls=calls.get)
    raw = encode(code,1)
    def lift(extra):
        return lower(raw,{},[dict(INT,name='choice')],INT,**(options | extra))
    return recheck_narrow_frame_layout(lift,{})


def narrow_frame_fixture(entry):
    lifted = narrow_frame_result()
    refs = [op for op in lifted['stateIR']['operations'] if op['kind']=='narrow-frame-reference']
    assert [(r['offset'],r['bytes'],r['byRef']) for r in refs] == [(15,1,'ref'),(14,1,'ref')]
    return ("""
class NarrowFrameFixture
{
    static void Mutate(ref bool first, ref bool second, ref float number)
    {
        second = first;
        first = !first;
        number += second ? 5f : 3f;
    }
    static int Finish(bool first, bool second, float number)
        => (first ? 100 : 0) + (second ? 10 : 0) + (int)number;
    static int Run(int choice) { BODY }
    public static int ENTRY()
    {
        if (Run(0) != 103) return 1;
        if (Run(1) != 15) return 2;
        return 0;
    }
}
""".replace('BODY',lifted['source']).replace('ENTRY',entry))


def test_adjacent_frame_bytes_require_independent_ref_assignment(tmp_path):
    run_managed(tmp_path,narrow_frame_fixture('Main'))
    assert narrow_frame_result(skip_alternate_write=True) is None


def same_address_body(other_offset=16):
    def save(offset):
        return [(0x20,0),(0x41,offset),(0x6a,),(0x21,3)]

    code = [(0x20,1),(0x04,),*save(16),(0x05,),*save(other_offset),(0x0b,),
            (0x20,3),(0x28,2,0),(0x21,4),
            (0x20,0),(0x41,0),(0x10,15),
            (0x20,3),(0x28,2,4),(0x20,4),(0x6a,),(0x0b,)]
    void = dict(identity='void',storage='void',type='void')
    callee = dict(target('Bump',[],void,'SameAddressFixture',15),static=False,
                  receiverTypeIndex=1,receiverIdentity='owner')
    fields = {16:dict(INT,target='First'),20:dict(INT,target='Last'),24:dict(INT,target='Other')}
    return lower(encode(code,2),fields,[dict(INT,name='choice')],INT,object_abi=True,owner_index=1,
                 calls=lambda key:callee if key==('direct',15,0) else None,owner_type='SameAddressFixture',
                 force_definition_webs=True,distribute_loads=True,rematerialize_addresses=True)


def same_address_fixture(entry):
    result = same_address_body()
    ops = result['stateIR']['operations']
    proof, = [op for op in ops if op['kind']=='equivalent-receiver-address']
    assert (proof['offset'],proof['reads'])==(16,2)
    return ("""
class SameAddressFixture
{
    int First = 4, Last = -3, Other = 100;
    void Bump() { First += 13; Last += 2; }
    int Run(int choice) { BODY }
    public static int ENTRY()
    {
        return new SameAddressFixture().Run(0)==3 && new SameAddressFixture().Run(1)==3 ? 0 : 1;
    }
}
""".replace('BODY',result['source']).replace('ENTRY',entry))


def test_identical_receiver_addresses_keep_each_read_after_its_original_effect(tmp_path):
    distinct = same_address_body(20)
    assert all(op['kind']!='equivalent-receiver-address' for op in distinct['stateIR']['operations'])
    fixture = same_address_fixture('Main')
    marker = '    public static int Main()'
    fixture = fixture.replace(marker, '    int RunDistinct(int choice) { '+distinct['source']+' }\n'+marker)
    run_managed(tmp_path,fixture.replace('new SameAddressFixture().Run(1)==3 ?',
        'new SameAddressFixture().Run(1)==3 && new SameAddressFixture().RunDistinct(0)==97 && '
        'new SameAddressFixture().RunDistinct(1)==3 ?'))


def nullable_transfer_body():
    head,tail = frame(80)
    source = dict(identity='18:11',storage='reference',type='FrameInput',typeDefinitionIndex=11,name='input')
    source_member = dict(OPTION,target='Value',sourceFieldVisibility=6)
    code = [*head, *address(64),(0x41,0),(0x41,16),(0x41,70),(0x11,3,0),(0x1a,),
            *address(48),(0x20,0),(0x41,8),(0x6a,),(0x41,16),(0x41,71),(0x11,3,0),(0x1a,),
            *lane(56,32),*lane(72,16),*lane(48,24),*lane(64,8),
            *address(24),*address(8),(0x41,0),(0x10,9),*tail]
    calls={('direct',9,0):target('Measure',[OPTION,OPTION],INT,'NullableTransferFixture',9)}
    def indirect(key,size,dst,src,count):
        if key==(70,3) and src is None and proves_transfer(ZERO_HELPER,size,dst,src,count):
            return dict(tableSlot=70,typeIndex=3)
    def member(key,dst,ti,at,count):
        if key==('indirect',71,3) and ti==11 and (at,count)==(8,16) and proves_member_copy(COPY_HELPER,dst,at,count):
            return OPTION,dict(source=dict(target='Value'),helper=dict(tableSlot=71),bytes=16)
    body=encode(code,1)
    options=dict(calls=calls,static=True,object_abi=True,frame_transfer_slot=indirect,member_to_frame=member,
                 reference_layout=lambda ti:{8:source_member} if ti==11 else None)
    hints,writes=[],{}
    lower(body,{},[source],INT,diagnostic=True,frame_hints=hints,frame_write_hints=writes,**options)
    return lower(body,{},[source],INT,frame_plan=hints,frame_write_hints=writes,frame_write_plan=writes,**options)


def nullable_transfer_fixture(entry):
    source="""class FrameInput
{
    public long? Value;
}
class NullableTransferFixture
{
    static int Measure(long? copied, long? cleared)
    {
        if (cleared.HasValue) return 3;
        if (!copied.HasValue) return 0;
        return copied.Value == long.MinValue ? 1 : copied.Value == 0 ? 2 : 4;
    }
    static int Run(FrameInput input) { BODY }
    public static int ENTRY() => Run(new FrameInput()) == 0 &&
                                 Run(new FrameInput { Value = long.MinValue }) == 1 &&
                                 Run(new FrameInput { Value = 0 }) == 2 ? 0 : 1;
}
"""
    return source.replace('BODY',nullable_transfer_body()['source']).replace('ENTRY',entry)


def test_indirect_transfers_and_interleaved_closed_arguments(tmp_path):
    result = nullable_transfer_body()
    ops = result['stateIR']['operations']
    assert {(o['sourceOffset'],o['offset'],o['bytes']) for o in ops if o['kind']=='managed-frame-copy'} == {
        (48,24,16),(64,8,16)}
    clear, = [o for o in ops if o['kind']=='managed-frame-clear']
    assert clear['sourceHelper']['tableSlot']==70
    member, = [o for o in ops if o['kind']=='member-to-frame-copy']
    assert member['helper']['tableSlot']==71
    run_managed(tmp_path,nullable_transfer_fixture('Main'))


def test_interleaved_copies_reject_observable_partial_values_and_overlap():
    cell=dict(OPTION,storage='managed-value',opaqueClosedValue=True)
    layout=dict(size=16,alignment=4,fields={0:cell})
    hints=[(n,layout) for n in (8,24,48,64)]
    code=[*lane(56,32),*lane(72,16),*lane(48,24),*lane(64,8)]
    result=FrameRecords(code,dict(local=2,size=80),hints).rewrite(code)
    assert result==[(COPY,48,24,16),(COPY,64,8,16)]
    for changed in (code[:8]+[(0x01,)]+code[8:],code[:-4],code[:8]+lane(48,8)+code[12:]):
        with pytest.raises(ValueError):
            FrameRecords(changed,dict(local=2,size=80),hints)


def test_indirect_fill_needs_table_zero_literal_and_dropped_result():
    f=dict(local=2,size=48)
    body=[*address(16),(0x41,0),(0x41,16),(0x41,70),(0x11,3,0),(0x1a,)]
    assert native_transfers(body,f,None,resolve_slot=lambda *args:args)=={
        0:(8,None,16,16,((70,3),48,16,None,16))}
    for args in ((0x11,3,1),(0x10,3)):
        assert not native_transfers([*body[:-2],args,body[-1]],f,None,resolve_slot=lambda *p:p)
    for change in ([*body[:-3],(0x20,0),*body[-2:]],body[:-1]+[(0x21,3)]):
        assert not native_transfers(change,f,None,resolve_slot=lambda *p:p)


def test_private_value_lanes_reassemble_add_and_subtract_frame_addresses():
    field = dict(ROW, storage='managed-value', payloadBytes=16)
    frame_info = dict(local=2,size=32)
    layout = [(16,dict(size=16,alignment=4,fields={0:field}))]
    code = [FP, *address(16), (0x29,3,0),(0x37,3,0),
            FP, FP, (0x41,-16),(0x6b,), (0x29,3,8),(0x37,3,8)]
    assert FrameRecords(code,frame_info,layout).rewrite(code) == [(COPY,16,0,16)]
    for second in (0, -8, -24):
        different = [*code[:8],(0x41,second),*code[9:]]
        with pytest.raises(ValueError):
            FrameRecords(different,frame_info,layout)


def test_live_native_result_cannot_be_folded_into_a_larger_frame_write():
    field = dict(ROW,storage='managed-value',payloadBytes=16)
    layout = [(16,dict(size=16,alignment=4,fields={0:field}))]
    code = [(0x01,), (0x01,), *lane(24,8)]
    native = {0:(2,16,0,8,dict(functionIndex=7))}
    with pytest.raises(ValueError,match='live result must move a complete frame value'):
        FrameRecords(code,dict(local=2,size=32),layout,native,{0:[FP]})


def test_merged_private_addresses_snapshot_only_across_independent_effects():
    from grea.recovery.code.wasm.wasm_address_loads import distribute
    from grea.recovery.code.wasm.wasm_exception_regions import flatten
    from grea.recovery.code.wasm.wasm_record_structures import tree
    from grea.recovery.code.wasm.wasm_state_ir import local_webs

    read = (0x20,3)
    f = dict(local=2,size=80)
    prefix = [(0x20,0),(0x04,),*address(32),(0x21,3),(0x05,),*address(48),(0x21,3),(0x0b,)]
    move = [FP,read,(0x28,2,8),(0x36,2,8), FP,read,(0x28,2,0),(0xad,),
            read,(0x28,2,4),(0xad,),(0x42,32),(0x86,),(0x84,),(0x37,3,0)]

    def snapshot(rows):
        nodes = tree([tuple(list(row)) for row in [*prefix,*rows,(0x0b,)]])
        return distribute(nodes,local_webs(nodes)[2],f,fresh_slot=iter(range(4,7)).__next__)

    rewritten, events, _ = snapshot(move)
    assert events == [dict(kind='merged-frame-address-snapshot',local=3,
                           addressOffsets=[32,48],readDisplacements=[8,0,4])]
    assert [row[2] for row in flatten(rewritten) if row[0]==0x28] == [40,32,36,56,48,52]
    assert not snapshot([*move[:3],(0x36,2,32),*move[4:]])[1]
    assert not snapshot([*move[:4],(0x10,100),*move[4:]])[1]


ROW_FIELD = dict(identity='17:9', storage='struct', type='FrameRow', typeDefinitionIndex=9, metadataFieldIndex=5,
                 target='Row', sourceFieldVisibility=6)
FIRST_LANE = [(0x20,0),FP,(0x29,3,0),(0x37,3,8)]
SECOND_LANE = [(0x20,0),FP,(0x29,3,8),(0x37,3,16)]


def lane_copy_body(lanes=FIRST_LANE+SECOND_LANE, field=ROW_FIELD):
    """holder.Row = Make();  The private value moves into the field as two i64 lanes."""
    head,tail = frame(16)
    holder = dict(identity='18:11',storage='reference',type='LaneHolder',typeDefinitionIndex=11,name='holder')
    code = [*head,*address(0),(0x41,0),(0x10,7),*lanes,*tail]
    owner = 'LaneCopyFixture'
    options = dict(calls={('direct',7,0):target('Make',[],ROW,owner,7)}.get,static=True,object_abi=True,
                   function_signature={7:dict(params=[0x7f]*2,results=[])}.get,
                   reference_layout=lambda ti:{8:field} if ti==11 else None)
    void = dict(identity='void',storage='void',type='void')
    body = encode(code,1)
    hints,writes = [],{}
    lower(body,{},[holder],void,diagnostic=True,frame_hints=hints,frame_write_hints=writes,**options)
    return lower(body,{},[holder],void,frame_plan=hints,frame_write_hints=writes,frame_write_plan=writes,**options)


def test_two_lane_copy_assigns_a_whole_private_value_to_a_field_of_the_same_type(tmp_path):
    result = lane_copy_body()
    assert '@holder.@Row = greaSlot0;' in result['source']
    copy, = [o for o in result['stateIR']['operations'] if o['kind']=='aggregate-lane-field-copy']
    assert (copy['offset'],copy['fieldOffset'],copy['bytes'],copy['metadataFieldIndex']) == (0,8,16,5)
    run_managed(tmp_path, """struct FrameRow
{
    long first, second;
    public FrameRow(long a, long b) { first = a; second = b; }
    public bool Is(long a, long b) => first == a && second == b;
}
class LaneHolder
{
    public FrameRow Row;
}
class LaneCopyFixture
{
    static FrameRow Make() => new FrameRow(long.MinValue, 7);
    static void Run(LaneHolder holder) { BODY }
    public static int Main()
    {
        var holder = new LaneHolder();
        Run(holder);
        return holder.Row.Is(long.MinValue, 7) ? 0 : 1;
    }
}
""".replace('BODY', result['source']))


@pytest.mark.parametrize('lanes,field', [
    (FIRST_LANE, ROW_FIELD),                                                  # one lane only
    (FIRST_LANE+[(0x20,0),FP,(0x29,3,8),(0x37,3,24)], ROW_FIELD),             # the second lane lands elsewhere
    (FIRST_LANE+[(0x20,0),FP,(0x29,3,0),(0x37,3,16)], ROW_FIELD),             # the same lane twice
    (FIRST_LANE+SECOND_LANE, dict(ROW_FIELD,typeDefinitionIndex=8,identity='17:8')),  # another value type
    (FIRST_LANE+SECOND_LANE, dict(ROW_FIELD,sourceFieldReadonly=True)),       # a readonly field
])
def test_two_lane_copy_requires_both_lanes_into_one_field_of_the_same_writable_type(lanes, field):
    with pytest.raises(ValueError):
        lane_copy_body(lanes, field)


def test_field_range_is_tiled_by_whole_fields_only():
    from grea.recovery.code.wasm.wasm_frame_zero import tiled_fields
    slots = {8:['a'],12:['b'],16:['c'],24:['d']}
    assert tiled_fields(slots,8,8,28)==[(8,'a'),(12,'b')]
    # The padding behind the last field belongs to it; the end of the instance closes the range.
    assert tiled_fields(slots,12,16,28)==[(12,'b'),(16,'c'),(24,'d')]
    assert tiled_fields(slots,16,8,28)==[(16,'c')]
    for offset, size in ((10,6),(8,6),(8,0),(12,20),(24,8),(4,8)):
        assert tiled_fields(slots,offset,size,28) is None
    assert tiled_fields({**slots,12:['b','overlay']},8,8,28) is None
    assert tiled_fields({},8,8,28) is None


def test_transfer_proof_keeps_its_size_bound_unless_the_caller_raises_it():
    # A byte loop storing the value argument from the destination up to destination + count.
    fill = bytes.fromhex('01017f 2000 2103 0340 2003 2001 3a0000 2003 4101 6a 2203 2000 2002 6a 47 0d00 0b 2000 0b')
    assert proves_transfer(fill,1024,0,None,1024) and proves_transfer(fill,1048,8,None,1024)
    assert not proves_transfer(fill,1040,0,None,1040)
    assert proves_transfer(fill,1040,0,None,1040,limit=2048)
    assert not proves_transfer(fill,4096,0,None,4096,limit=2048)
