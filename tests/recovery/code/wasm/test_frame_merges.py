import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.state_fragment_types import TypeMethods
from grea.recovery.code.wasm.wasm_state_ir import _Lower, lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed


INT = dict(identity='int', storage='int', type='int')
SHORT = dict(identity='short', storage='short', type='short')
STRING = dict(identity='string', storage='reference', type='string')
VOID = dict(identity='void', storage='void', type='void')
REF = dict(identity='18:1', storage='reference', type='Payload', typeDefinitionIndex=1)


def copied_field_addresses(*, incompatible=False):
    fields = {8: dict(INT, target='First'),
              12: dict(INT if not incompatible else SHORT, target='Second')}
    code = [(0x20,0),(0x41,8),(0x6a,),(0x21,3),
            (0x20,0),(0x41,12),(0x6a,),(0x21,4),
            (0x20,1),(0x04,), (0x20,3),(0x21,5),
            (0x05,), (0x20,4),(0x21,5),(0x0b,),
            (0x20,0),(0x41,0),(0x10,7),
            (0x20,5),(0x28,2,0),(0x0b,)]
    change = dict(metadataMethodIndex=7, owner='Probe', name='Change', static=False,
                  receiverTypeIndex=0, receiverIdentity='owner', parameters=[], result=VOID, evidence={})
    return lower(encode(code,3),fields,[dict(INT,name='choice')],INT,
                 object_abi=True,owner_index=0,owner_type='Probe',calls={('direct',7,0):change},
                 force_definition_webs=True)


def test_copied_field_choices_read_after_the_same_intervening_call(tmp_path):
    lifted = copied_field_addresses()
    assert any(op['kind']=='merged-field-address-read' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Probe {
        int First = 1, Second = 2;
        void Change() { First += 10; Second += 20; }
        int Read(int choice) { BODY }
        static int Main() => new Probe().Read(1)==11 && new Probe().Read(0)==22 ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='symbolic local crosses an unproved merge'):
        copied_field_addresses(incompatible=True)


def test_narrow_load_can_follow_identical_effect_free_exits():
    fields = {8: dict(SHORT,target='First'),12: dict(SHORT,target='Second')}
    code = [(0x20,1),(0x04,), (0x20,0),(0x41,8),(0x6a,),(0x21,3),
            (0x05,), (0x20,0),(0x41,12),(0x6a,),(0x21,3),(0x0b,),
            (0x20,3),(0x2e,1,0),(0x0b,)]
    lifted = lower(encode(code,1),{},[dict(REF,name='input',components=fields),dict(INT,name='choice')],INT,
                   static=True,object_abi=True,force_definition_webs=True)
    assert '@input.@First' in lifted['source'] and '@input.@Second' in lifted['source']
    code[code.index((0x2e,1,0))] = (0x29,3,0)
    with pytest.raises(ValueError):
        lower(encode(code,1),{},[dict(REF,name='input',components=fields),dict(INT,name='choice')],INT,
              static=True,object_abi=True,force_definition_webs=True)


def selected_fields(*, incompatible=False):
    fields = {8: dict(INT,target='First'),12: dict(INT if not incompatible else SHORT,target='Second')}
    code = [(0x20,0),(0x41,8),(0x6a,),
            (0x20,1),(0x41,12),(0x6a,),
            (0x20,2),(0x41,0),(0x10,7),(0x1b,),(0x28,2,0),(0x0b,)]
    test = dict(metadataMethodIndex=7,owner='Probe',name='Test',static=True,
                parameters=[INT],result=INT,evidence={})
    return lower(encode(code,0),{},[dict(REF,name='left',components=fields),
                                   dict(REF,name='right',components=fields),dict(INT,name='choice')],INT,
                 static=True,object_abi=True,calls={('direct',7,0):test})


def test_select_reads_only_the_chosen_field_after_evaluating_its_condition(tmp_path):
    lifted = selected_fields()
    assert any(op['kind']=='selected-managed-location-read' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''class Payload { public int First, Second; }
    class Probe {
        static Payload item = new Payload();
        static int Test(int choice) { item.First += 7; item.Second += 13; return choice; }
        static int Read(Payload left, Payload right, int choice) { BODY }
        static int Main() => Read(item,null,1)==7 && Read(null,item,0)==26 ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='symbolic select requires exact location proof'):
        selected_fields(incompatible=True)


def test_only_a_real_wasm_i32_entry_can_supply_an_implicit_null():
    # On the first pass through the loop local 3 still holds its initial zero.
    # The back edge writes the input reference, and no numeric nonzero reaches it.
    code = [(0x02,),(0x03,), (0x20,3),(0x0d,1),
            (0x20,0),(0x21,3),(0x0c,0),(0x0b,),(0x0b,),
            (0x20,3),(0x0b,)]
    params = [dict(REF,name='item'),dict(INT,name='unused')]
    lifted = lower(encode(code,1),{},params,REF,static=True,object_abi=True)
    assert 'Payload greaVar3_' in lifted['source'] and ' = null;' in lifted['source']
    for bad in (1,2):
        bad_code = [(row[0],bad) if row in ((0x20,3),(0x21,3)) else row for row in code]
        reason = 'control-flow local type differs|identities differ' if bad == 1 else 'MethodInfo'
        with pytest.raises(ValueError,match=reason):
            lower(encode(bad_code,1),{},params,REF,static=True,object_abi=True)


def test_common_interface_requires_two_assignability_proofs_and_a_unique_choice():
    graph = TypeMethods()
    graph.iface_start = 0
    graph.raw = struct.pack('<4i',2,3,2,3)
    graph.iface_size = len(graph.raw)
    graph.md = dict(types=[
        dict(flags=1,genericContainerIndex=-1,parentTypeIndex=-1,interfacesStart=0,interfacesCount=2,byvalTypeIndex=0),
        dict(flags=1,genericContainerIndex=-1,parentTypeIndex=-1,interfacesStart=2,interfacesCount=2,byvalTypeIndex=1),
        dict(flags=0x21,genericContainerIndex=-1,parentTypeIndex=-1,byvalTypeIndex=2),
        dict(flags=0x21,genericContainerIndex=-1,parentTypeIndex=-1,byvalTypeIndex=3),
    ])
    descs = [dict(REF,type=name,typeDefinitionIndex=index,identity='18:'+str(index))
             for index,name in enumerate(('Left','Right','IShared','IOther'))]
    graph.definition_of = lambda index: index
    graph.descriptor = lambda index,owner: descs[index]
    graph.reference_assignable = lambda actual,wanted: wanted['type']=='IShared'
    assert graph.common_reference(descs[0],descs[1],0) == descs[2]
    graph.reference_assignable = lambda actual,wanted: actual['type']!='Right'
    assert graph.common_reference(descs[0],descs[1],0) is None
    graph.reference_assignable = lambda actual,wanted: actual in descs[:2]
    assert graph.common_reference(descs[0],descs[1],0) is None
    assert graph.common_reference(descs[2],descs[1],0) == dict(identity='object',storage='reference',type='object')


def test_frame_cell_requires_full_width_at_the_original_access():
    lifter = _Lower()
    lifter.frame_written = set()
    slot = dict(SHORT)
    lifter.frame_records = SimpleNamespace(slots={8:slot},window=lambda at,width: [at])
    lifter.field_size = lambda _: 2
    lifter.active_frame_reads = {8,9}
    assert lifter.typed_frame_cell_written(8,slot)
    assert not lifter.typed_frame_cell_written(8,INT)
    lifter.active_frame_reads = {8}
    assert not lifter.typed_frame_cell_written(8,slot)


def enum_frame_receiver(*, formatter=True, skip_store=False):
    enum = dict(identity='17:1',storage='enum',type='ProbeCode',typeDefinitionIndex=1)
    target = dict(metadataMethodIndex=7,owner='System.Int32',name='ToString',static=False,
                  receiverTypeIndex=2,receiverIdentity='int',parameters=[],result=STRING,evidence={})
    if formatter:
        target['integralReceiverRead'] = 'int'
    fp = (0x20,2)
    store = [] if skip_store else [fp,(0x20,0),(0x36,2,12)]
    code = [(0x23,0),(0x41,16),(0x6b,),(0x22,2),(0x24,0),
            *store,fp,(0x41,12),(0x6a,),(0x41,0),(0x10,7),
            fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
    return lower(encode(code,1),{},[dict(enum,name='value')],STRING,static=True,object_abi=True,
                 calls={('direct',7,0):target},value_descriptor=lambda index: INT if index == 2 else None)


def test_enum_spill_used_by_the_original_integer_formatter_keeps_numeric_text(tmp_path):
    lifted = enum_frame_receiver()
    assert any(op['kind']=='enum-frame-integral-receiver' for op in lifted['stateIR']['operations'])
    run_managed(tmp_path,'''enum ProbeCode { Named = -7 }
    class Probe {
        static string Read(ProbeCode value) { BODY }
        static int Main() => Read(ProbeCode.Named)=="-7" ? 0 : 1;
    }'''.replace('BODY',lifted['source']))
    with pytest.raises(ValueError,match='value receiver type differs'):
        enum_frame_receiver(formatter=False)
    with pytest.raises(ValueError,match='not a written typed local'):
        enum_frame_receiver(skip_store=True)
