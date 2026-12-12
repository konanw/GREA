import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.runtime_dispatch import (RuntimeDispatch, dispatch_sites, factory_argument_sites,
                                                      factory_dispatch_sites, forwarded_factory_targets)


def test_interface_slots_use_the_receivers_own_offset_and_vtable():
    raw = bytearray(900)
    for section,start,size in ((17,600,48),(18,650,16),(19,216,352)):
        struct.pack_into('<II',raw,8+section*8,start,size)
    types=[dict(flags=flags,genericContainerIndex=-1,byvalTypeIndex=50+i,parentTypeIndex=-1)
           for i,flags in enumerate((0xa0,0,0,0))]
    for receiver,first,pair in ((1,0,0),(2,4,1),(3,8,-1)):
        header=216+88*receiver
        struct.pack_into('<ii',raw,header+56,first,pair)
        struct.pack_into('<HHH',raw,header+74,4,0,int(pair>=0))
    struct.pack_into('<iiii',raw,650,50,2,50,3)
    struct.pack_into('<I',raw,600+2*4,(3<<29)|3)
    struct.pack_into('<I',raw,600+7*4,(6<<29)|1)
    methods=[dict(token='def',slot=0,flags=0x440,declaringType=0),
             dict(flags=0x40),dict(flags=0x40)]
    reader=SimpleNamespace(raw_metadata=raw,metadata=dict(types=types,methods=methods),
                           spec_count=1,spec_table=400,image=SimpleNamespace(word=lambda address: 2 if address==400 else None))
    cases=RuntimeDispatch(reader,range(4))
    op=dict(kind='call',metadataMethodIndex=0,source=dict(dispatch='interface',slot=0,token='def'))
    site,=dispatch_sites(dict(stateIR=dict(operations=[op,op,dict(kind='other')])))
    proof=list(cases.implementations(site))
    assert [(x['receiverTypeIndex'],x['vtableSlot'],x['implementation']) for x in proof]==[(1,2,1),(2,3,2)]
    assert proof[1]['methodSpecIndex']==0
    assert list(cases.implementations(site,receiver=2)) == proof[1:]
    assert not list(cases.implementations(site,receiver=0))
    subset=RuntimeDispatch(reader,{1})
    assert list(subset.implementations(site,receiver=2)) == proof[1:]

    with pytest.raises(ValueError,match='declaration'):
        list(cases.implementations((0,'virtual',0,'def')))
    struct.pack_into('<i',raw,654,4)
    with pytest.raises(ValueError,match='outside'):
        list(cases.implementations(site))


def test_class_dispatch_excludes_unrelated_types_with_the_same_slot():
    raw = bytearray(1000)
    type_table = 216
    vtable = 800
    for section, start, size in ((17,vtable,20), (18,850,0), (19,type_table,440)):
        struct.pack_into('<II',raw,8+section*8,start,size)
    # Base, inheriting child, overriding child, unrelated class, open generic child.
    types = [dict(flags=0, genericContainerIndex=container, byvalTypeIndex=80+i, parentTypeIndex=parent)
             for i,(parent,container) in enumerate(((-1,-1),(80,-1),(80,-1),(-1,-1),(80,2)))]
    methods = [dict(token='base',slot=0,flags=0x40,declaringType=0),
               dict(flags=0x40),dict(flags=0x40)]
    for receiver, implementation in enumerate((0,0,1,2,1)):
        at = type_table + receiver*88
        struct.pack_into('<ii',raw,at+56,receiver,-1)
        struct.pack_into('<HHH',raw,at+74,1,0,0)
        struct.pack_into('<I',raw,vtable+4*receiver,(3<<29) | implementation<<1 | 1)
    reader = SimpleNamespace(raw_metadata=raw,metadata=dict(types=types,methods=methods),
                             registered_type=lambda i: {'typeDefinitionIndex':i-80})
    dispatch = RuntimeDispatch(reader,range(len(types)))
    result = dispatch.implementations((0,'virtual',0,'base'))
    assert [(row['receiverTypeIndex'],row['implementation']) for row in result] == [(0,0),(1,0),(2,1)]


def test_factory_dispatch_requires_a_single_consumed_producer_and_matching_call():
    producer=dict(kind='call',instruction=8,metadataMethodIndex=11,source=dict(methodSpecIndex=31,methodInfoAddress=40))
    call=dict(kind='call',instruction=15,metadataMethodIndex=12,source=dict(dispatch='interface',token='v',slot=2))
    receiver=dict(kind='constrained-interface-receiver',instruction=15,metadataMethodIndex=12,
                  receiverResultInstruction=8,receiverIdentity='method-var:7:0',interfaceTypeIndex=3)
    bound=[(11,31,None)]
    def facts(*ops, bindings=bound):
        return factory_dispatch_sites(dict(stateIR=dict(operations=ops)),bindings)
    assert facts(producer,receiver,call)==[(11,31,'method-var:7:0',3,8,15,(12,'interface',2,'v'),40)]
    assert not facts(producer,receiver,call,bindings=[(11,32,None)])
    assert not facts(dict(producer,source=dict(methodSpecIndex=31)),dict(producer,instruction=9),receiver,call)
    assert not facts(producer,dict(receiver,receiverResultInstruction=9),call)
    assert not facts(producer,dict(receiver,metadataMethodIndex=13),call)
    assert not facts(producer,receiver,call,dict(producer,metadataMethodIndex=13))
    assert not facts(producer,receiver,call,dict(call,metadataMethodIndex=13))
    assert not facts(producer,receiver,dict(call,source=dict(call['source'],dispatch='virtual')))
    assert not facts(dict(producer,instruction=18),dict(receiver,receiverResultInstruction=18),call)
    assert not facts(producer,{k:v for k,v in receiver.items() if k!='receiverResultInstruction'},call)


def test_factory_dispatch_through_a_local_that_several_definitions_reach():
    pooled=dict(kind='call',instruction=6,metadataMethodIndex=10,source=dict(methodSpecIndex=30,methodInfoAddress=36))
    producer=dict(kind='call',instruction=8,metadataMethodIndex=11,source=dict(methodSpecIndex=31,methodInfoAddress=40))
    call=dict(kind='call',instruction=15,metadataMethodIndex=12,source=dict(dispatch='interface',token='v',slot=2))
    receiver=dict(kind='constrained-interface-receiver',instruction=15,metadataMethodIndex=12,
                  receiverReachingResultInstructions=[6,8],receiverIdentity='class-var:7:0',interfaceTypeIndex=3)
    def facts(*ops, bindings=((11,31,None),)):
        return factory_dispatch_sites(dict(stateIR=dict(operations=ops)),bindings)
    site=(12,'interface',2,'v')
    # Only the reaching definition that is a proved factory call contributes a site.
    assert facts(pooled,producer,receiver,call)==[(11,31,'class-var:7:0',3,8,15,site,40)]
    assert facts(pooled,producer,receiver,call,bindings=((10,30,None),(11,31,None)))==[
        (10,30,'class-var:7:0',3,6,15,site,36),(11,31,'class-var:7:0',3,8,15,site,40)]
    assert not facts(pooled,producer,dict(receiver,receiverReachingResultInstructions=[6]),call)
    assert not facts(pooled,producer,dict(receiver,receiverReachingResultInstructions=[6,16]),call,bindings=())
    assert not facts(pooled,dict(producer,instruction=16),dict(receiver,receiverReachingResultInstructions=[6,16]),call)
    assert not facts(pooled,producer,receiver,dict(call,source=dict(call['source'],dispatch='virtual')))


def test_factory_result_passed_to_the_parameter_used_for_dispatch():
    producer = dict(kind='call', instruction=4, metadataMethodIndex=11, source=dict(methodSpecIndex=31,methodInfoAddress=40))
    origin = dict(producerInstruction=4,parameterIndex=1,typeIndex=8)
    helper = dict(kind='call',instruction=6,metadataMethodIndex=21,source={},referenceArguments=[origin])
    slot = dict(kind='call',instruction=13,metadataMethodIndex=12,source=dict(dispatch='interface',token='t',slot=2))
    proof = dict(wrapper=11,wrapperMethodSpec=31,typeIndex=8,caller=2,factoryMethod=32,factoryMethodSpec=44)
    def sites(*ops, **state):
        return factory_argument_sites(dict(stateIR=dict(operations=ops,**state)))
    transfers, _ = sites(producer,helper)
    _, receivers = sites(dict(slot,receiverParameterIndex=1),dict(slot,instruction=15,receiverParameterIndex=0))
    def implementations(site, *, receiver):
        assert site==(12,'interface',2,'t') and receiver==8
        yield dict(receiverTypeIndex=receiver,implementation=70)
    dispatch = SimpleNamespace(implementations=implementations)
    def targets(proofs, transfers=transfers, helpers=(21,), receivers=receivers):
        return list(forwarded_factory_targets(proofs,transfers,helpers,lambda h:receivers,dispatch))
    edge, = targets([proof])
    assert (edge['caller'],edge['helper'],edge['parameterIndex'],edge['implementation'])==(2,21,1,70)
    assert (edge['producerInstruction'],edge['argumentInstruction'],edge['dispatchInstruction'])==(4,6,13)
    assert not targets([dict(proof,typeIndex=9),dict(proof,wrapperMethodSpec=30)])
    assert not targets([{k:v for k,v in proof.items() if k!='factoryMethod'}])
    assert not targets([proof],helpers=(22,))
    assert not targets([proof],receivers=sites(dict(slot,receiverParameterIndex=0))[1])
    assert not sites(producer,producer,helper)[0]
    assert not sites(producer,helper,helper)[0]
    assert not sites(producer,dict(helper,referenceArguments=[dict(origin,producerInstruction=6)]))[0]
    assert not sites(dict(producer,source=dict(dispatch='virtual',methodSpecIndex=31,methodInfoAddress=40)),helper)[0]
    initializer = dict(usage=dict(kind='generic-method',metadataMethodIndex=11,methodSpecIndex=31),address=40)
    assert not sites(dict(producer,source=dict(binding='generic-method-table')),helper,metadataInitializers=[initializer])[0]


def test_dispatch_joins_the_factory_to_the_same_dictionary_and_current_value():
    from grea.recovery.code.wasm.runtime_dispatch import collection_dispatch_targets, collection_sites
    def call(at, method, **kwargs):
        return dict(instruction=at, kind='call', metadataMethodIndex=method, **kwargs)
    def sites(ops):
        return collection_sites(dict(stateIR=dict(operations=ops)))
    def direct(spec):
        return dict(methodSpecIndex=spec, methodInfoAddress=100+spec)
    caller = [call(2,11,receiverIsThis=True,source=direct(7)),
              dict(kind='enumerator-begin',instruction=5,dictionaryField=21,source=dict(metadataMethodIndex=33)),
              dict(kind='enumerator-current',instruction=8,member='Current.@Value',enumeratorInstruction=5,
                   source=dict(member=dict(metadataMethodIndex=34))),
              call(10,40,receiverResultInstruction=8,source=dict(dispatch='virtual',slot=3,token='token'))]
    wrapper = [call(2,12,source=direct(6)),
               call(4,32,dictionaryField=21,valueProducerInstruction=2,source=dict())]
    proof = dict(caller=10,wrapper=11,wrapperMethodSpec=7,factoryMethod=12,factoryMethodSpec=6,typeIndex=42)
    dispatch = SimpleNamespace(implementations=lambda site,receiver:[dict(receiverTypeIndex=receiver,implementation=48)]
                               if site==(40,'virtual',3,'token') else [])
    members = {(32,'Dictionary`2','Add',2), (33,'Dictionary`2','GetEnumerator',0), (34,'KeyValuePair`2','get_Value',0)}
    def resolve(a=caller,b=wrapper,known=members):
        return list(collection_dispatch_targets([proof],sites(a),lambda _:sites(b),lambda *m:m in known,dispatch))
    target, = resolve()
    assert (target['implementation'],target['fieldIndex'],target['producerInstruction'],target['valueInstruction']) == (48,21,2,8)
    for index, change in ((0,dict(receiverIsThis=False)),(0,dict(instruction=6)),(1,dict(dictionaryField=22)),
                          (2,dict(member='Current.@Key')),(3,dict(receiverResultInstruction=7))):
        changed = list(caller)
        changed[index] = dict(changed[index],**change)
        assert resolve(changed) == []
    assert resolve(b=wrapper+[wrapper[0]]) == []
    assert resolve(b=[wrapper[0],dict(wrapper[1],valueProducerInstruction=1)]) == []
    assert resolve(known=members-{(32,'Dictionary`2','Add',2)}) == []


def test_collection_registration_and_virtual_dispatch_through_two_ordinary_helpers():
    from grea.recovery.code.wasm.runtime_dispatch import CollectionRegistration, collection_dispatch_targets, collection_sites

    def call(method, at, source=None, **origin):
        return dict(kind='call', metadataMethodIndex=method, instruction=at, source=source or {}, **origin)

    def facts(*ops):
        return collection_sites(dict(stateIR=dict(operations=ops)))

    register = call(11, 2, receiverIsThis=True)
    begin = dict(kind='enumerator-begin', instruction=5, dictionaryField=21, source=dict(metadataMethodIndex=33))
    current = dict(kind='enumerator-current', instruction=8, member='Current.@Value', enumeratorInstruction=5,
                   source=dict(member=dict(metadataMethodIndex=34)))
    forward = call(12, 10, receiverResultInstruction=8)
    virtual_call = call(40, 3, dict(dispatch='virtual', slot=2, token='original'), receiverIsThis=True)
    factory = call(14, 4, dict(methodSpecIndex=9, methodInfoAddress=100))
    insert = call(32, 7, dictionaryField=21, valueProducerInstruction=4)
    wrapper_call = call(13, 25, dict(methodSpecIndex=8, methodInfoAddress=80), receiverIsThis=True)
    registrar = facts(wrapper_call)
    proof = dict(caller=11, wrapper=13, wrapperMethodSpec=8, factoryMethod=14, factoryMethodSpec=9, typeIndex=42)
    members = {(32,'Dictionary`2','Add',2), (33,'Dictionary`2','GetEnumerator',0), (34,'KeyValuePair`2','get_Value',0)}
    dispatch = SimpleNamespace(implementations=lambda site,receiver: [dict(implementation=49, receiverTypeIndex=receiver)]
                               if site == (40, 'virtual', 2, 'original') else [])

    def resolve(reg=register, element=current, passed=forward, inner=virtual_call, stored=insert, registration=registrar):
        return list(collection_dispatch_targets([proof], facts(reg, begin, element, passed),
                    lambda _: facts(factory, stored), lambda *m: m in members, dispatch,
                    registration=CollectionRegistration(10, 11, reg['instruction'], registration),
                    receiver_sites=lambda method: facts(inner).this_dispatch if method == 12 else ()))

    edge, = resolve()
    assert [edge[k] for k in ('caller','registrationMethod','registrationInstruction','wrapperInstruction','fieldIndex',
                              'receiverInstruction','receiverHelper','dispatchInstruction','implementation')] == [
                                  10,11,2,25,21,10,12,3,49]
    assert not resolve(reg=dict(register, receiverIsThis=False))
    assert not resolve(reg=dict(register, instruction=7))
    assert not resolve(element=dict(current, member='Current.@Key'))
    assert not resolve(passed=dict(forward, receiverResultInstruction=9))
    assert not resolve(inner=dict(virtual_call, receiverIsThis=False))
    assert not resolve(stored=dict(insert, dictionaryField=22))
    assert not resolve(registration=facts(dict(wrapper_call, receiverIsThis=False)))


def test_dispatch_joins_values_constructed_in_the_same_method_to_the_enumerated_dictionary():
    from grea.recovery.code.wasm.runtime_dispatch import collection_sites, constructed_collection_targets
    def call(at, method, **kwargs):
        return dict(instruction=at, kind='call', metadataMethodIndex=method, source=dict(), **kwargs)
    body = [dict(instruction=3, kind='construct', metadataMethodIndex=60),
            call(5, 32, dictionaryField=21, valueConstructInstruction=3, valueTypeIndex=42),
            dict(instruction=7, kind='construct-inlined-empty', metadataMethodIndex=61),
            call(9, 32, dictionaryField=21, valueConstructInstruction=7, valueTypeIndex=43),
            dict(kind='enumerator-begin', instruction=12, dictionaryField=21, source=dict(metadataMethodIndex=33)),
            dict(kind='enumerator-current', instruction=15, member='Current.@Value', enumeratorInstruction=12,
                 source=dict(member=dict(metadataMethodIndex=34))),
            dict(instruction=18, kind='call', metadataMethodIndex=40, receiverResultInstruction=15,
                 source=dict(dispatch='virtual', slot=4, token='token'))]
    members = {(32, 'Dictionary`2', 'Add', 2), (33, 'Dictionary`2', 'GetEnumerator', 0), (34, 'KeyValuePair`2', 'get_Value', 0)}
    implementations = {42: 70, 43: 71}
    dispatch = SimpleNamespace(implementations=lambda site, receiver: [dict(receiverTypeIndex=receiver, implementation=implementations[receiver],
                                                                              declaration=40, kind='virtual', slot=4, vtableSlot=4)]
                               if site == (40, 'virtual', 4, 'token') and receiver in implementations else [])
    def resolve(ops=body, known=members):
        return list(constructed_collection_targets(9, collection_sites(dict(stateIR=dict(operations=ops))), lambda *m: m in known, dispatch))
    first, second = resolve()
    assert (first['caller'], first['receiverTypeIndex'], first['implementation'], first['constructInstruction'], first['insertInstruction']) == (9, 42, 70, 3, 5)
    assert (second['receiverTypeIndex'], second['implementation'], second['fieldIndex'], second['enumeratorInstruction'],
            second['valueInstruction'], second['dispatchInstruction']) == (43, 71, 21, 12, 15, 18)
    assert collection_sites(dict(stateIR=dict(operations=body))).constructed == ((21, 32, 42, 3, 5), (21, 32, 43, 7, 9))
    # Another dictionary, an insertion behind the enumeration, a key instead of a value, a receiver that is not
    # the enumerated value, a class without an implementation of the slot, and a collection that is not a dictionary.
    def changed(index, **fields):
        ops = list(body)
        ops[index] = dict(ops[index], **fields)
        return ops
    assert [e['receiverTypeIndex'] for e in resolve(changed(1, dictionaryField=22))] == [43]
    assert [e['receiverTypeIndex'] for e in resolve(changed(1, instruction=13))] == [43]
    assert resolve(changed(5, member='Current.@Key')) == [] and resolve(changed(6, receiverResultInstruction=14)) == []
    assert [e['receiverTypeIndex'] for e in resolve(changed(3, valueTypeIndex=44))] == [42]
    assert resolve(known=members - {(32, 'Dictionary`2', 'Add', 2)}) == []
    assert resolve(known=members - {(34, 'KeyValuePair`2', 'get_Value', 0)}) == []
    # A value that came from a call is the factory case, and one without a proved class is nothing.
    assert collection_sites(dict(stateIR=dict(operations=changed(1, valueTypeIndex=None)))).constructed == ((21, 32, 43, 7, 9),)
