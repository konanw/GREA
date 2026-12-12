"""Local and select joins keep the source use, its type, and its timing."""

import pytest

from grea.recovery.code.wasm.wasm_frame_lifetimes import private_call_effect
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed


INT = dict(identity='int', storage='int', type='int')
UINT = dict(identity='uint', storage='uint', type='uint')
BOOL = dict(identity='bool', storage='bool', type='bool')
STRING = dict(identity='string', storage='reference', type='string')
VOID = dict(identity='void', storage='void', type='void')
FIELDS = {8: dict(INT, target='First'), 12: dict(INT, target='Second')}
REF = dict(identity='18:1', storage='reference', type='Payload', typeDefinitionIndex=1, components=FIELDS)


def merged_read(load=(0x28,2,0), *, escape=False, unknown=False):
    # Evaluate the address, overwrite the source register, call an effect,
    # and only then load from the saved address.
    other = [(0x41,1234)] if unknown else [(0x20,1),(0x41,12),(0x6a,)]
    tail = [(0x20,4),(0x41,1),(0x6a,),(0x1a,)] if escape else []
    code = [(0x20,2),(0x04,), (0x20,0),(0x41,8),(0x6a,),(0x21,4),
            (0x05,), *other,(0x21,4),(0x0b,),
            (0x20,1),(0x21,0),(0x41,0),(0x10,7),
            *tail,(0x20,4),load,(0x0b,)]
    effect = dict(metadataMethodIndex=7, owner='Probe', name='Change', static=True,
                  parameters=[], result=VOID, evidence={})
    return lower(encode(code,1),{},[dict(REF,name='left'),dict(REF,name='right'),dict(INT,name='choice')],INT,
                 static=True,object_abi=True,calls={('direct',7,0):effect},force_definition_webs=True)


def test_join_captures_the_original_receiver_and_loads_after_the_effect(tmp_path):
    lifted = merged_read()
    assert any(row['kind']=='merged-location-read' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public int First, Second; }
    class Probe {
        static Payload item = new Payload();
        public static void Change() { item.First += 10; item.Second += 20; }
        static int Read(Payload left, Payload right, int choice) { BODY }
        static int Main() => Read(item,null,1)==10 && Read(null,item,0)==40 ? 0 : 1;
    }'''.replace('BODY',lifted['source']))


@pytest.mark.parametrize('options',[dict(load=(0x2a,2,0)),dict(escape=True),dict(unknown=True)])
def test_join_refuses_an_incompatible_read_an_escaping_pointer_or_an_unknown_address(options):
    with pytest.raises(ValueError):
        merged_read(**options)


def frame_location_join(*, write_second=True):
    fp = (0x20,3)
    other_write = [fp,(0x20,1),(0x36,2,12)] if write_second else []
    code = [(0x23,0),(0x41,16),(0x6b,),(0x22,3),(0x24,0),
            fp,(0x20,0),(0x36,2,8),*other_write,
            (0x20,0),(0x04,),fp,(0x41,8),(0x6a,),(0x21,4),
            (0x05,),fp,(0x41,12),(0x6a,),(0x21,4),(0x0b,),
            (0x20,4),(0x28,2,0),fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
    return lower(encode(code,2),{},[dict(INT,name='first'),dict(INT,name='second')],INT,
                 static=True,object_abi=True)


def test_address_without_a_managed_type_can_join_as_two_written_frame_slots(tmp_path):
    lifted = frame_location_join()
    assert any(row['kind']=='merged-location-read' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Probe {
        static int Read(int first, int second) { BODY }
        static int Main() => Read(-9,22)==-9 && Read(0,22)==22 ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='local merge lacks managed type'):
        frame_location_join(write_second=False)


def nested_select(*, load=(0x34,2,0), unsupported=False):
    code = [(0x20,0),(0x41,8),(0x6a,), (0x20,1),(0x41,8),(0x6a,),
            (0x20,2),(0x41,12),(0x6a,), (0x20,3),(0x1b,),
            (0x20,4),(0x1b,), *([(0x41,1),(0x1a,)] if unsupported else []), load,(0x0b,)]
    long = dict(identity='long',storage='long',type='long')
    return lower(encode(code,0),{},[dict(REF,name=name) for name in ('a','b','c')]
                 + [dict(INT,name='inner'),dict(INT,name='outer')],long,static=True,object_abi=True)


def test_nested_select_only_reads_the_chosen_address_and_sign_extends(tmp_path):
    lifted = nested_select()
    assert any(row['kind']=='selected-location-read' and row['locations']==3 for row in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public int First, Second; }
    class Probe {
        static long Read(Payload a, Payload b, Payload c, int inner, int outer) { BODY }
        static int Main() {
            var item = new Payload {First=-5, Second=-7};
            return Read(item,null,null,1,1)==-5 && Read(null,item,null,1,0)==-5
                && Read(null,null,item,0,0)==-7 ? 0 : 1;
        }
    }'''.replace('BODY',lifted['source']))
    for options in (dict(load=(0x29,3,0)),dict(unsupported=True)):
        with pytest.raises(ValueError,match='symbolic select requires exact location proof'):
            nested_select(**options)


def test_two_address_choices_feed_an_outer_select_without_eager_loads(tmp_path):
    def lift(last_offset):
        first = [(0x20,0),(0x41,8),(0x6a,), (0x20,1),(0x41,8),(0x6a,), (0x20,4),(0x1b,)]
        second = [(0x20,2),(0x41,8),(0x6a,), (0x20,3),(0x41,last_offset),(0x6a,), (0x20,4),(0x1b,)]
        code = first + second + [(0x20,5),(0x1b,),(0x34,2,0),(0x0b,)]
        params = [dict(REF,name=n) for n in ('a','b','c','d')] + [dict(INT,name=n) for n in ('inner','outer')]
        result = dict(identity='long',storage='long',type='long')
        return lower(encode(code,0),{},params,result,static=True,object_abi=True)

    lifted = lift(12)
    assert any(op['kind']=='selected-location-read' and op['locations']==4 for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public int First, Second; }
    class Probe {
        static long Read(Payload a, Payload b, Payload c, Payload d, int inner, int outer) { BODY }
        static int Main() {
            var item = new Payload {First=-5, Second=-7};
            return Read(item,null,null,null,1,1)==-5 && Read(null,item,null,null,0,1)==-5
                && Read(null,null,item,null,1,0)==-5 && Read(null,null,null,item,0,0)==-7 ? 0 : 1;
        }
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='symbolic select requires exact location proof'):
        lift(20)


def test_joined_integer_field_reads_preserve_the_word_through_a_constant_offset(tmp_path):
    def lift(second):
        code = [(0x20,2),(0x04,), (0x20,0),(0x41,8),(0x6a,),(0x21,4),
                (0x05,),(0x20,1),(0x41,8),(0x6a,),(0x21,4),(0x0b,),
                (0x20,4),(0x41,4),(0x6a,),(0x28,2,0),(0x0b,)]
        other = dict(REF,identity='18:2',type='Other',typeDefinitionIndex=2,
                     components={12:dict(second,target='Bits')})
        params = [dict(REF,name='a'),dict(other,name='b'),dict(INT,name='pick')]
        return lower(encode(code,1),{},params,INT,static=True,object_abi=True)

    lifted = lift(UINT)
    assert any(op['kind']=='merged-location-read' and op['displacement']==4 for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public int First, Second; }
    class Other { public uint Bits; }
    class Probe {
        static int Read(Payload a, Other b, int pick) { BODY }
        static int Main() => Read(new Payload { Second=-3 },null,1)==-3
            && Read(null,new Other { Bits=0x80000000u },0)==int.MinValue ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='symbolic local crosses an unproved merge'):
        lift(STRING)


def test_joined_field_store_updates_only_the_selected_receiver(tmp_path):
    def lift(offset):
        code = [(0x20,2),(0x04,), (0x20,0),(0x41,8),(0x6a,),(0x21,5),
                (0x05,),(0x20,1),(0x41,offset),(0x6a,),(0x21,5),(0x0b,),
                (0x20,5),(0x20,3),(0x36,2,0),(0x0b,)]
        params = [dict(REF,name='a'),dict(REF,name='b'),dict(INT,name='pick'),dict(INT,name='value')]
        return lower(encode(code,1),{},params,VOID,static=True,object_abi=True)

    lifted = lift(12)
    assert any(op['kind']=='merged-location-write' and op['locations']==2 for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public int First, Second; }
    class Probe {
        static void Write(Payload a, Payload b, int pick, int value) { BODY }
        static int Main() {
            var item = new Payload();
            Write(item,null,1,-19);
            Write(null,item,0,17);
            return item.First == -19 && item.Second == 17 ? 0 : 1;
        }
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='symbolic local crosses an unproved merge'):
        lift(9)


def test_frame_read_uses_only_writes_on_the_selected_address_path(tmp_path):
    def lift(omit_high_word=False):
        fp = (0x20,3)
        # Only the frame arm initializes its buffer. A chosen field address
        # must not make the uninitialized buffer observable.
        high = [] if omit_high_word else [fp,(0x41,-1),(0x36,2,12)]
        code = [(0x23,0),(0x41,16),(0x6b,),(0x22,3),(0x24,0),
                (0x20,1),(0x04,),fp,(0x41,-3),(0x36,2,8),*high,
                fp,(0x41,8),(0x6a,),(0x21,4),(0x05,),
                (0x20,0),(0x41,8),(0x6a,),(0x21,4),(0x0b,),
                (0x41,0),(0x10,7),(0x20,4),(0x29,3,0),fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
        long = dict(identity='long',storage='long',type='long')
        receiver = dict(REF,name='item',components={8:dict(long,target='Bits')})
        effect = dict(metadataMethodIndex=7,owner='Probe',name='Effect',static=True,parameters=[],result=VOID,evidence={})
        return lower(encode(code,2),{},[receiver,dict(INT,name='pick')],long,static=True,object_abi=True,
                     calls={('direct',7,0):effect})

    lifted = lift()
    assert any(op['kind']=='merged-location-read' and op['locations']==2 for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public long Bits; }
    class Probe {
        public static void Effect() {}
        static long Read(Payload item, int pick) { BODY }
        static int Main() => Read(null,1)==-3 && Read(new Payload {Bits=0x3200000001},0)==0x3200000001 ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='symbolic local crosses an unproved merge|branch local identity merge is unproved'):
        lift(omit_high_word=True)


def test_frame_store_does_not_initialize_the_unchosen_range(tmp_path):
    def lift(read_direct=False, initialize=False):
        fp = (0x20,3)
        initial = [fp,(0x41,3),(0x36,2,8),fp,(0x41,5),(0x36,2,12)] if initialize else []
        read = [fp,(0x28,2,12)] if read_direct else [fp,(0x28,2,8)]
        code = [(0x23,0),(0x41,16),(0x6b,),(0x22,3),(0x24,0),*initial,
                (0x20,0),(0x04,),fp,(0x41,8),(0x6a,),(0x21,4),
                (0x05,),fp,(0x41,12),(0x6a,),(0x21,4),(0x0b,),
                (0x20,4),(0x20,1),(0x36,2,0),*read,fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
        return lower(encode(code,2),{},[dict(INT,name='pick'),dict(INT,name='value')],INT,
                     static=True,object_abi=True)

    lifted = lift(initialize=True)
    assert any(op['kind']=='merged-location-write' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Probe {
        static int Read(int pick, int value) { BODY }
        static int Main() => Read(1,-31)==-31 && Read(0,42)==3 ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='local merge lacks managed type'):
        lift(read_direct=True)


@pytest.mark.parametrize('indirect', [False, True])
def test_selected_metadata_is_consumed_only_by_its_bound_delegate_constructor(tmp_path, indirect):
    def lift(*, declaring=1, native_ctor=True):
        callback = dict(identity='18:2',storage='reference',type='Callback',typeDefinitionIndex=2)
        ctor = dict(metadataMethodIndex=60,name='.ctor',owner='Callback',static=False,
                    parameters=[dict(identity='object',storage='reference',type='object'),
                                dict(identity='method-pointer',storage='method-pointer',type='System.IntPtr')],
                    result=VOID,evidence={},constructor=True,delegateConstructor=native_ctor,
                    receiverIdentity='18:2',receiverTypeIndex=2,methodInfoUnused=True)
        usages = {100:dict(kind='type-info',type=dict(typeDefinitionIndex=2,name='Callback')),
                  200:dict(kind='method-definition',metadataMethodIndex=77),
                  204:dict(kind='method-definition',metadataMethodIndex=78)}
        groups = {i:dict(metadataMethodIndex=i,name=name,static=False,owner='Payload',
                         declaringType=declaring if i==78 else 1,virtual=False,sealed=False)
                  for i,name in ((77,'First'),(78,'Second'))}
        call = [(0x41, 6), (0x11, 1, 0)] if indirect else [(0x10, 6)]
        key = ('indirect', 6, 1) if indirect else ('direct', 6, 0)
        code = [(0x41,100),(0x28,2,0),(0x10,5),(0x21,3),(0x20,3),(0x20,0),
                (0x41,200),(0x28,2,0),(0x41,204),(0x28,2,0),(0x20,1),(0x1b,),
                (0x41,0),*call,(0x20,3),(0x0b,)]
        return lower(encode(code,1),{},[dict(REF,name='item'),dict(INT,name='pick')],callback,static=True,
                     object_abi=True,calls={key:ctor},resolve_usage=usages.__getitem__,
                     allocators={('direct',5,0):dict(sourceHelper=dict(functionIndex=5))},
                     allocation_facts=lambda _:dict(valueType=False,abstract=False,generic=False),
                     receiver_compatible=lambda a,b:a==b,method_group=groups.__getitem__)

    lifted = lift()
    assert any(op['kind']=='selected-delegate-target' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''delegate int Callback(int x);
    class Payload { public int First(int x) => x - 1; public int Second(int x) => x + 1; }
    class Probe {
        static Callback Build(Payload item, int pick) { BODY }
        static int Main() {
            var item = new Payload();
            var a = Build(item,1); var b = Build(item,0);
            return object.ReferenceEquals(a.Target,item) && object.ReferenceEquals(b.Target,item)
                && a(7)==6 && b(7)==8 ? 0 : 1;
        }
    }'''.replace('BODY',lifted['source']))
    for options in (dict(declaring=3),dict(native_ctor=False)):
        with pytest.raises(ValueError,match='symbolic select requires exact location proof'):
            lift(**options)


def saved_select(*, unrelated_guard=False, escape=False):
    # Register the string before it can participate in the address choice.
    code = [(0x41,200),(0x2d,0,0),(0x45,),(0x04,),
            (0x41,300),(0x10,9),(0x41,200),(0x41,1),(0x3a,0,0),(0x0b,),
            (0x20,0),(0x41,8),(0x6a,), (0x41,300),
            (0x20,1 if unrelated_guard else 0),(0x1b,),(0x21,3),
            (0x41,0),(0x10,7),
            (0x20,3), *([(0x1a,),(0x20,3)] if escape else []), (0x28,2,0),(0x0b,)]
    ref = dict(REF, components={8:dict(STRING,target='Name')})
    effect = dict(metadataMethodIndex=7, owner='Probe', name='Change', static=True,
                  parameters=[], result=VOID, evidence={})
    return lower(encode(code,1),{},[dict(ref,name='item'),dict(INT,name='test')],STRING,
                 static=True,object_abi=True,calls={('direct',7,0):effect},
                 initializer=dict(kind='direct',index=9,typeIndex=0),
                 resolve_usage=lambda address: dict(kind='string-literal',text='empty') if address==300 else {})


def test_saved_guarded_select_loads_the_field_after_the_original_effect(tmp_path):
    lifted = saved_select()
    assert any(row['kind']=='merged-location-read' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public string Name; }
    class Probe {
        private static Payload item = new Payload {Name="before"};
        public static void Change() { item.Name = "after"; }
        static string Read(Payload item, int test) { BODY }
        static int Main() => Read(item,0)=="after" && Read(null,1)=="empty" ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    for options in (dict(unrelated_guard=True),dict(escape=True)):
        with pytest.raises(ValueError,match='symbolic select requires exact location proof'):
            saved_select(**options)


def truth_web(use=0x45):
    code = [(0x20,1),(0x04,), (0x20,0),(0x21,3), (0x05,),
            (0x41,-7),(0x21,3),(0x0b,), (0x20,3),(use,),(0x0b,)]
    return lower(encode(code,1),{},[dict(REF,name='item'),dict(INT,name='choice')],BOOL,
                 object_abi=True,static=True)


def test_reference_and_nonzero_word_can_join_when_only_zero_is_observed(tmp_path):
    lifted = truth_web()
    assert sum(row['kind']=='local-zero-test-definition' for row in lifted['stateIR']['operations']) == 2
    run_managed(tmp_path,'''class Payload {}
    class Probe {
        static bool Missing(Payload item, int choice) { BODY }
        static int Main() => Missing(null,1) && !Missing(new Payload(),1) && !Missing(null,0) ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='control-flow local type differs'):
        truth_web(use=0x67)  # i32.clz observes the original bits


def test_or_of_mixed_local_and_reference_can_feed_a_zero_test(tmp_path):
    def lift(*, test_zero):
        code = [(0x20,2),(0x04,), (0x20,0),(0x21,4), (0x05,),
                (0x41,-8),(0x21,4),(0x0b,), (0x20,4),(0x20,1),(0x72,),
                (0x45,) if test_zero else (0x67,), (0x0b,)]
        return lower(encode(code,1),{},[dict(REF,name='item'),dict(REF,name='other'),dict(INT,name='pick')],
                     BOOL if test_zero else INT,object_abi=True,static=True)

    lifted = lift(test_zero=True)
    assert any(op['kind']=='mixed-word-zero-test' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload {}
    class Probe {
        static bool BothZero(Payload item, Payload other, int pick) { BODY }
        static int Main() => BothZero(null,null,1) && !BothZero(null,null,0)
            && !BothZero(new Payload(),null,1) && !BothZero(null,new Payload(),1) ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='control-flow local type differs'):
        lift(test_zero=False)


def formatter(*, proved=True, written=True):
    target = dict(metadataMethodIndex=7, owner='System.UInt32', name='ToString', static=False,
                  receiverTypeIndex=2, receiverIdentity='uint', parameters=[], result=STRING, evidence={})
    if proved:
        target['integralReceiverRead'] = 'uint'
    fp = (0x20,2)
    store = [fp,(0x20,0),(0x36,2,12)] if written else []
    code = [(0x23,0),(0x41,16),(0x6b,),(0x22,2),(0x24,0),*store,
            fp,(0x41,12),(0x6a,),(0x41,0),(0x10,7),fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
    return lower(encode(code,1),{},[dict(INT,name='value')],STRING,static=True,object_abi=True,
                 calls={('direct',7,0):target},value_descriptor=lambda index: UINT if index==2 else None)


def test_formatter_reads_the_exact_word_with_the_callee_signedness(tmp_path):
    lifted = formatter()
    assert any(row['kind']=='frame-integral-receiver' for row in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Probe {
        static string Format(int value) { BODY }
        static int Main() => Format(-1)=="4294967295" && Format(42)=="42" ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='value receiver type differs'):
        formatter(proved=False)
    with pytest.raises(ValueError,match='not a written typed local'):
        formatter(written=False)


def test_frame_analysis_marks_only_the_bound_formatter_receiver_as_a_read():
    key = ('direct',7,0)
    args = [('fp',12),('c',0)]
    target = dict(static=False,parameters=[],result=STRING,integralReceiverRead='uint')
    assert private_call_effect(key,args,lambda _: target,None,None,None) == ([(0,0,4)],[],None)
    del target['integralReceiverRead']
    assert private_call_effect(key,args,lambda _: target,None,None,None) is None


def scalar_spill(*, may_skip=False, misaligned=False):
    payload = dict(identity='long',storage='long',type='long',target='Bits')
    scalar = dict(identity='17:2',storage='struct',type='PayloadWord',typeDefinitionIndex=2,
                  scalarAbiField=payload,scalarFrameBytes=8)
    result = dict(identity='long',storage='long',type='long')
    target = dict(metadataMethodIndex=7,owner='PayloadWord',name='Read',static=False,
                  receiverTypeIndex=2,receiverIdentity=scalar['identity'],parameters=[],result=result,evidence={})
    fp = (0x20,2)
    guard = [(0x20,0),(0x0d,1)] if may_skip else []
    store_offset = 4 if misaligned else 8
    code = [(0x23,0),(0x41,16),(0x6b,),(0x22,2),(0x24,0),
            (0x02,),(0x03,), *guard, fp,(0x42,-8),(0x42,1),(0x85,),(0x37,3,store_offset),
            (0x0c,1),(0x0b,),(0x0b,),
            fp,(0x41,8),(0x6a,),(0x41,0),(0x10,7),fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
    body = encode(code,1)
    params = [dict(INT,name='skip')]
    options = dict(object_abi=True,static=True,calls={('direct',7,0):target},
                   value_descriptor=lambda index: scalar if index==2 else None)
    layout, producers = [], {}
    lower(body,{},params,result,diagnostic=True,frame_hints=layout,**options)
    lower(body,{},params,result,diagnostic=True,frame_plan=layout,frame_write_hints=producers,**options)
    return lower(body,{},params,result,frame_plan=layout,frame_write_plan=producers,**options)


def test_scalar_store_establishes_the_exact_cell_across_a_label(tmp_path):
    lifted = scalar_spill()
    assert any(row['kind']=='managed-scalar-spill' and row['offset']==8 for row in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''struct PayloadWord { public long Bits; public long Read() => Bits; }
    class Probe {
        static long Read(int skip) { BODY }
        static int Main() => Read(0)==(-8L^1L) ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    for options in (dict(may_skip=True),dict(misaligned=True)):
        with pytest.raises(ValueError):
            scalar_spill(**options)
