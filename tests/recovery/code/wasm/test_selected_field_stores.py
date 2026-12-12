import pytest

from grea.recovery.code.wasm.wasm_inlined_effects import selected_field_stores
from grea.recovery.code.wasm.wasm_record_structures import tree
from grea.recovery.code.wasm.wasm_state_ir import lower


VOID = dict(identity='void', storage='void', type='void')
RECEIVER = dict(identity='sample', storage='reference', type='Gate', typeDefinitionIndex=17, name='owner')
FLAG = dict(identity='bool', storage='bool', type='bool', name='enabled')
WORD = dict(identity='ushort', storage='ushort', type='ushort', name='word')
VALUE = dict(identity='int', storage='int', type='int', name='value')
OPS = [(0x41,1),(0x20,0),(0x2d,0,12),(0x20,1),(0x1b,),(0x04,),
       (0x20,0),(0x20,2),(0x3b,1,16),(0x20,0),(0x20,1),(0x3a,0,12),(0x0b,),(0x0b,)]
TARGET = dict(name='Update', metadataMethodIndex=72, parameters=[FLAG,WORD], nodes=tree(OPS), result=VOID,
              receiverTypeIndex=17, selectedFieldStores=True, evidence=dict(functionIndex=121))
REGION = '4101 2000 2d000c 2001 1b 0440 2000 2002 3b0110 2000 2001 3a000c 0b'


def lift(body, targets=(TARGET,)):
    return lower(bytes.fromhex(body+' 0b'),{},[RECEIVER,FLAG,VALUE],VOID,static=True,object_abi=True,
                 inline_bodies=lambda index:targets if index==17 else [],receiver_compatible=lambda actual,want:actual==want)


def test_multi_field_setter_needs_the_private_flag_and_all_original_arguments():
    assert selected_field_stores(OPS,set(),2)
    assert not selected_field_stores(OPS,{12},2)
    assert not selected_field_stores(OPS,set(),3)
    for index,instruction in ((0,(0x20,1)),(1,(0x20,2)),(2,(0x2c,0,12)),(3,(0x20,3)),(4,(0x71,)),
                              (6,(0x20,1)),(7,(0x20,3)),(8,(0x3b,1,4)),(11,(0x10,4))):
        assert not selected_field_stores([*OPS[:index],instruction,*OPS[index+1:]],set(),2)
    assert not selected_field_stores([*OPS[:9],(0x10,5),*OPS[9:]],set(),2)


@pytest.mark.parametrize(('prefix','input_op','operand','source'),[
    ('00', '2002', [0x20,2], '@value'),
    ('00', '4100', [0x41,0], '(ushort)(0)'),
    ('00 4107 2102', '2002', [0x20,2], 'greaAlias2 = 7;'),
    ('01017f 2002 2104 2001 0440 4109 2104 0b', '2004', [0x20,4], ' = @value;'),
])
def test_selected_field_stores_use_reaching_values_and_the_original_overload(prefix,input_op,operand,source):
    result = lift(prefix+' '+REGION.replace('2002',input_op))
    assert result['dependenciesNotClaimedRestored']==[72]
    assert '.@Update((bool)(' in result['source'] and '(ushort)(' in result['source'] and source in result['source']
    event, = [op for op in result['stateIR']['operations'] if op['kind']=='inlined-method-body']
    assert event['source']==dict(functionIndex=121,selectedFieldStores=dict(
        guardLiteral=1,receiverLocal=0,argumentOperands=[[0x20,1],operand]))


def test_selected_field_stores_refuse_changed_control_receiver_writes_or_ambiguous_targets():
    for before,after in (('4101','4100'),('2d000c','2d000d'),('1b 0440','71 0440'),
                         ('3b0110','3b0112'),('3a000c','3a000e'),('2000 2002','2001 2002'),
                         ('2000 2001 3a000c','2000 2002 3a000c')):
        with pytest.raises(ValueError):
            lift('00 '+REGION.replace(before,after))
    with pytest.raises(ValueError):
        lift('00 '+REGION,[TARGET,dict(TARGET,metadataMethodIndex=73,name='Another')])
