import struct

import pytest

from grea.recovery.code.wasm.owner_declarations import event_accessor_reader
from grea.recovery.code.wasm.wasm_event_accessors import checked_cast, update_shape
from recovery.code.wasm.test_wasm_state_scope import general


def reader(change):
    raw = bytearray(500)
    for table, start, size in [(19, 256, 88), (2, 344, 8), (3, 352, 24), (10, 400, 24)]:
        struct.pack_into('<II', raw, 8+table*8, start, size)
    struct.pack_into('<i', raw, 256+40, 0)
    struct.pack_into('<H', raw, 256+70, 1)
    raw[344:352] = b'Changed\0'
    struct.pack_into('<IiiiiI', raw, 352, 0, 3, 0, 1, -1, 0 if change=='token' else 0x14000001)
    for i in range(2):
        struct.pack_into('<i', raw, 408+i*12, 4 if i and change=='type' else 3)
    owner = dict(index=0, methodStart=0, methodCount=2, byvalTypeIndex=0)
    methods = [dict(index=i, declaringType=0, name=op+'_Changed', flags=0x806, parameterStart=i,
                    genericContainerIndex=-1, parameterCount=1, returnTypeIndex=1) for i, op in enumerate(('add','remove'))]
    if change=='flags':
        methods[1]['flags'] = 6
    if change=='return':
        methods[1]['returnTypeIndex'] = 0
    block = '\n'.join('// RVA: 0x1\npublic void '+m['name']+'(Callback value) { }' for m in methods)
    definition = dict(name='Callback', typeKind=18, typeDefinitionIndex=5)
    def handler(n):
        return dict(name='Callback<Thing>', typeKind=21, definition=definition,
                    arguments=[dict(name='Thing', typeKind=18, typeDefinitionIndex=n)])
    types = {0:dict(typeKind=18), 1:dict(typeKind=1), 3:handler(6), 4:handler(7)}
    return event_accessor_reader(raw, dict(types=[owner], methods=methods), {0:block},
                                 types.__getitem__, lambda ti: ti==5 and change!='delegate')


def test_event_pair_binds_both_source_ordinals_and_closed_handler_type():
    event = reader(None)
    assert [event(i)['operation'] for i in (0,1)] == ['add','remove']
    assert event(0)['accessors'] == event(1)['accessors'] == dict(add=0, remove=1)
    assert event(1)['sourceTypeIndex'] == 3 and event(0)['token'] == '0x14000001'


@pytest.mark.parametrize('change', ['token','flags','return','type','delegate'])
def test_inconsistent_event_pair_is_unavailable_to_both_accessors(change):
    event = reader(change)
    for i in (0,1):
        with pytest.raises(ValueError):
            event(i)


VOID = dict(identity='void', storage='void', type='void')
CALLBACK = dict(identity='18:42', storage='reference', type='System.Action', typeDefinitionIndex=42)


@pytest.mark.parametrize('static,structure,receiver', [(True,False,'Probe'), (False,False,'((Probe)(this))'), (False,True,'(this)')])
@pytest.mark.parametrize('op,symbol', [('add','+='), ('remove','-=')])
def test_original_event_call_uses_operator_and_declared_receiver(static,structure,receiver,op,symbol):
    mi = 8 if op=='add' else 9
    event = dict(name='Changed', operation=op, accessors=dict(add=8, remove=9), static=static, declaringValueType=structure)
    call = dict(metadataMethodIndex=mi, owner='Probe', name=op+'_Changed', static=static, parameters=[CALLBACK],
                result=VOID, evidence={}, eventAccessor=event, receiverIdentity='owner', receiverTypeIndex=5)
    body = '00' + ('' if static else '2000') + '2001410010080b'
    doc = general(body, VOID, [dict(CALLBACK, name='callback')], calls={('direct',8,0):call}, owner_index=5)
    assert doc['source'] == receiver+'.@Changed '+symbol+' @callback;'
    assert [r['event'] for r in doc['stateIR']['operations'] if r['kind']=='event-accessor'] == [event]
    call['metadataMethodIndex'] += 2
    with pytest.raises(ValueError):
        general(body, VOID, [dict(CALLBACK, name='callback')], calls={('direct',8,0):call}, owner_index=5)


def exchange():
    # One type initializer, address of the field, initial read, then a conditional
    # store and retry by reference identity. The three calls have distinct slots.
    return bytes.fromhex('01047f 410a2d0000450440 41141001 410a41013a00000b '
        '2000410c6a2102 200028020c2100 0340 20002105 2000200141001002 '
        '41142802001003 2106 20022802002103 20002003462104 '
        '20022006200320041b360200 2000200320041b2100 20052000470d000b0b')


def shape(body):
    return update_shape(body, dict(kind='direct', index=1, typeIndex=0), lambda a:dict(kind='type-info', address=a))


def test_event_exchange_binds_field_cast_operation_and_initializer():
    offset, init, operation, cast = shape(exchange())
    assert (offset, init['address'], operation, cast) == (12, 20, ('direct',2,None), ('direct',3,None))
    indirect = exchange().replace(bytes.fromhex('1002'),bytes.fromhex('4107110400')).replace(bytes.fromhex('1003'),bytes.fromhex('4108110200'))
    assert shape(indirect)[2:] == (('indirect',7,4), ('indirect',8,2))


@pytest.mark.parametrize('old,new', [('28020c','280208'), ('41142802','41152802'), ('21062002','21052002'),
                                   ('200620032004','200320062004'), ('360200','360204'),
                                   ('470d00','460d00'), ('470d00','470d01'), ('1001410a','1001410b')])
def test_unproved_event_update_stays_unrecovered(old,new):
    with pytest.raises(ValueError):
        shape(exchange().replace(bytes.fromhex(old),bytes.fromhex(new)))


CAST = bytes.fromhex('01017f 0240 20004504400c010b 200020011005210220020d00 200020011006000b20020f0b')
SEALED_CAST = bytes.fromhex('01017f 0240 2000450d00 20000440 2000410020002802002001461b2102 '
                           '05410021020b20020d00 200020011006000b20020f0b')


def cast(body, *, sealed=False, known=True):
    return checked_cast(body, lambda i:dict(kind='isinst', sourceHelper=dict(functionIndex=i)) if i==5 and known else None,
                        lambda i:dict(params=[127,127], results=[]) if i==6 else None, sealed)


def test_checked_delegate_cast_requires_exact_null_success_and_failure_paths():
    assert cast(CAST)['isinst'] == dict(functionIndex=5)
    assert cast(SEALED_CAST, sealed=True)['check'] == 'sealed-object-class'
    for body in [SEALED_CAST, CAST.replace(b'\x10\x06', b'\x10\x07'), CAST.replace(b'\x0c\x01', b'\x0c\x00')]:
        with pytest.raises(ValueError):
            cast(body)
    with pytest.raises(ValueError):
        cast(CAST, known=False)


@pytest.mark.parametrize('proof,dead,accepted', [(True,True,True), (True,False,False), (False,True,False)])
def test_final_instance_call_can_discard_only_proved_dead_enum_receiver(proof,dead,accepted):
    level = dict(type='Level', storage='enum', identity='enum:21', typeDefinitionIndex=21, name='level')
    target = dict(metadataMethodIndex=8, owner='Probe', name='Report', static=False, parameters=[], result=VOID,
                  evidence=dict(directFinalReceiver=proof), receiverTypeIndex=5, receiverIdentity='owner',
                  virtual=True, sealedDispatch=True, receiverUnused=dead)
    def run():
        return general('002001410010080b', VOID, [level], calls={('direct',8,0):target}, owner_index=5)
    if accepted:
        assert run()['source'] == 'this.@Report();'
    else:
        with pytest.raises(ValueError):
            run()
