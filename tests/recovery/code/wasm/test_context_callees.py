import pytest

from grea.recovery.code.wasm.wasm_context_callees import (
    closed_callee_arguments, forwarder_tail, method_context_forwarder, receiver_field_site,
)

STRING = dict(name='string', typeKind=14)
THING = dict(name='Game.Thing', typeKind=18, typeDefinitionIndex=7)


def parameter(number, container=3, kind=19, **extra):
    return dict(name='T' + str(number), typeKind=kind, genericParameterIndex=40 + number,
                genericContainerIndex=container, number=number, **extra)


def test_slot_arguments_close_over_the_inlined_method_class_arguments():
    assert closed_callee_arguments([parameter(0)], 3, [STRING]) == [STRING]
    # Key and value may be reordered or mixed with an already closed argument.
    assert closed_callee_arguments([parameter(1), THING, parameter(0)], 3, [STRING, THING]) == [THING, THING, STRING]
    assert closed_callee_arguments([], 3, [STRING]) == []


@pytest.mark.parametrize('class_inst,arguments,reason', [
    ([parameter(0, container=4)], [STRING], 'caller class parameters'),      # another type's parameter
    ([parameter(0, kind=30)], [STRING], 'caller class parameters'),          # a method parameter
    ([parameter(1)], [STRING], 'caller class parameters'),                   # outside the instantiation
    ([parameter(0, byRef=True)], [STRING], 'caller class parameters'),
    ([dict(name='Game.Box<T0>', typeKind=21, definition=dict(typeDefinitionIndex=9), arguments=[parameter(0)])],
     [STRING], 'caller class parameters'),                                   # nested open type is not rewritten
    ([parameter(0)], [parameter(0)], 'not closed'),
    ([parameter(0)], [], 'not closed'),
])
def test_open_foreign_or_nested_slot_arguments_are_refused(class_inst, arguments, reason):
    with pytest.raises(ValueError, match=reason):
        closed_callee_arguments(class_inst, 3, arguments)


def test_void_forwarder_may_only_drop_its_callee_result():
    drop = [(0x1A,)]
    assert forwarder_tail(drop, [], [0x7F]) and forwarder_tail(drop, [], [0x7E])
    assert not forwarder_tail([], [], [0x7F])                 # result left on the stack
    assert not forwarder_tail(drop + drop, [], [0x7F])
    assert not forwarder_tail([(0x41, 0), (0x1A,)], [], [0x7F])
    assert not forwarder_tail(drop, [0x7F], [0x7F])           # a returning forwarder cannot drop
    assert not forwarder_tail(drop, [], [0x7F, 0x7F])
    assert not forwarder_tail(drop, [0x7E], [0x7F])           # different result types never forward


def test_returning_forwarder_keeps_only_a_short_pure_i32_tail():
    assert forwarder_tail([], [0x7F], [0x7F]) and forwarder_tail([], [], [])
    compare = [(0x41, 0), (0x4E,)]                             # FindEntry(key) >= 0
    assert forwarder_tail(compare, [0x7F], [0x7F])
    assert not forwarder_tail(compare, [0x7E], [0x7E])
    assert not forwarder_tail([(0x20, 0), (0x28, 2, 8)], [0x7F], [0x7F])   # a field read is not pure
    assert not forwarder_tail(compare * 7, [0x7F], [0x7F])


def test_method_context_substitutes_only_its_own_method_parameters():
    assert closed_callee_arguments([parameter(0,kind=30)],3,[THING],parameter_kind=30)==[THING]
    for foreign in (parameter(0),parameter(0,container=4,kind=30)):
        with pytest.raises(ValueError,match='caller method parameters'):
            closed_callee_arguments([foreign],3,[THING],parameter_kind=30)


def test_method_context_forwarder_uses_the_same_slot_and_all_parameters_in_order():
    operands = [(0x20, 0), (0x41, 0), (0x20, 1)]
    entry = [(0x20, 2), (0x28, 2, 28), (0x28, 2, 8)]
    rows = [*operands, *entry, *entry, (0x28, 2, 4), (0x11, 3, 0), (0x0b,)]
    assert method_context_forwarder(rows, [127]*3, 3, 8, 3) == [('param', 0), ('const', 0), ('param', 1)]
    for index, replacement in ((0, (0x20, 1)), (1, (0x10, 9)), (2, (0x20, 2)),
                               (5, (0x28, 2, 12)), (6, (0x20, 1)), (10, (0x11, 3, 1))):
        changed = list(rows)
        changed[index] = replacement
        assert method_context_forwarder(changed, [127]*3, 3, 8, 3) is None
    assert method_context_forwarder(rows[:-1] + [(0x1a,), rows[-1]], [127]*3, 3, 8, 3) is None


def test_inlined_method_context_recovers_only_the_active_accessible_wrapper():
    from grea.recovery.code.wasm.state_fragment_events import EventMethods

    wrapper = bytes.fromhex('00200041002001' '200228021c280208' '200228021c280208280204' '1103000b')
    outer_abi = dict(params=[127]*3, results=[])
    inner_abi = dict(params=[127]*4, results=[])
    result = dict(identity='void', storage='void', type='void')
    target = dict(metadataMethodIndex=0, static=False, parameters=[dict(type='int')], result=result)
    usage = dict(metadataMethodIndex=0, methodSpecIndex=5, methodArguments=[STRING], classArguments=[])

    class Metadata(EventMethods):
        def method_accessible(self, visibility, declaring, owner):
            return visibility == 6 or declaring == owner

        def closed_reference(self, arg):
            return arg == STRING

        def context_callee(self, owner, *args, **kwargs):
            assert owner == 1
            return dict(target=dict(metadataMethodIndex=1, receiverTypeIndex=1, static=False),
                        evidence=dict(contextMethodSpecIndex=7))

        def shares(self, implemented, called):
            return implemented == called

        def method_spec(self, spec):
            return 0, [], [STRING]

        def generic_call(self, owner, segment, key, usage):
            assert (owner, segment, key) == (2, 'source', ('direct', 7, 0))
            return target

    def bind(slot, *, flags=6, signature=inner_abi):
        model = Metadata()
        model.md = dict(methods=[dict(declaringType=1, flags=flags), dict(declaringType=1, flags=1)])
        model.method_context_specs = {0: [(5, 0)]}
        model.spec_functions = {5: [('source', 7)]}
        model.generic_slots = {5: slot}
        body = dict(functionIndex=7, bytes=len(wrapper), offset=0, sha256='wrapper', typeSignature=outer_abi)
        model.functions = {10: (body, wrapper, 'source')}
        model.modules = {'source': {7: body}}
        model.module_bytes = {'source': wrapper}
        model.module_types = {'source': {3: inner_abi}}
        model.imports = model.binding_imports = {}
        return model.inlined_method_context_forwarder(2, usage, 8, 3, signature)

    assert bind(10)['target'] == target
    assert bind(11) is None
    assert bind(10, flags=6 | 0x40) is None
    assert bind(10, signature=dict(params=[127, 126, 127, 127], results=[])) is None


def test_getter_keeps_the_same_receiver_after_void_dispatch_and_optional_private_frame_address():
    receiver = (0x20, 4)
    context = [(0x20, 1), (0x28, 2, 16), (0x28, 2, 96), (0x28, 2, 12)]
    dispatch = [receiver, *context, *context, (0x28, 2, 4), (0x11, 3, 0)]
    field = (0x28, 2, 32)
    tail = [receiver, field]
    address = [(0x20, 5), (0x41, 4), (0x6a,)]
    frame = dict(local=5, size=16)
    for middle in ([], address, [(0x20,2),(0x41,1)], [(0x20,2),*address]):
        rows = dispatch + middle + tail
        assert receiver_field_site(rows, 10, 12, field, frame) == (id(rows), 11 + len(middle))
        body = middle + tail
        nested = dispatch + [(0x02, [(0x02, body, [])], [])]
        assert receiver_field_site(nested, 10, 12, field, frame) == (id(body), len(middle))
    for entry in ((0x03, tail, []), (0x04, tail, []), (0x02, [(0x0c,0), *tail], []),
                  (0x02, [(0x20,3),field], [])):
        with pytest.raises(ValueError, match='differs after dispatch'):
            receiver_field_site(dispatch+[entry], 10, 12, field, frame)
    for middle in ([*address, (0x1a,)], [(0x20, 6), *address[1:]],
                   [address[0], (0x41, 3), address[2]], [address[0], (0x41, 16), address[2]],
                   [(0x10, 9)], [(0x0c, 0)]):
        with pytest.raises(ValueError, match='differs after dispatch'):
            receiver_field_site(dispatch + middle + tail, 10, 12, field, frame)
    for suffix in ([(0x20, 3), field], [receiver, (0x28, 2, 28)]):
        with pytest.raises(ValueError, match='differs after dispatch'):
            receiver_field_site(dispatch + suffix, 10, 12, field, None)
    with pytest.raises(ValueError, match='unproved at dispatch'):
        receiver_field_site([*dispatch[:5], (0x20, 2), *dispatch[6:], *tail], 10, 12, field, None)
    key = [(0x20,2),(0xad,),(0x20,3),(0xad,),(0x42,32),(0x86,),(0x84,),(0x21,6)]
    pointer = [(0x41,80),(0x28,2,0),(0x21,1)]
    rows = dispatch + key + pointer + tail
    assert receiver_field_site(rows,10,12,field,None,lambda addr: addr==80)==(id(rows),22)
    for invalid in (key[:-1]+[(0x21,4)], [(0x21,6)], [(0x86,)], key+pointer):
        with pytest.raises(ValueError, match='differs after dispatch'):
            receiver_field_site(dispatch+invalid+tail,10,12,field,None,lambda _:False)


def test_store_forwarder_requires_unique_arguments_identical_receivers_and_pure_reads():
    from grea.recovery.code.wasm.wasm_context_callees import forwarder_stores, store_arguments_at
    receiver, value = (0x20,0), (0x20,1)
    tail = [receiver, (0x20,3), (0x36,2,24), receiver, (0x20,2), (0x36,2,28)]
    stores = forwarder_stores(tail, 2, [127]*4)
    assert stores == [(3,(0x36,2,24)), (2,(0x36,2,28))]
    assert forwarder_stores(tail[3:], 2, [127]*4, unused=[3]) == [(2,(0x36,2,28))]
    assert forwarder_stores(tail[3:], 2, [127]*4, unused=[2]) is None
    assert forwarder_stores(tail[3:], 2, [127]*4) is None
    assert forwarder_stores(tail[:4]+[tail[1],tail[5]], 2, [127]*4) is None
    assert forwarder_stores(tail, 2, [127,127,126,127]) is None
    chain = [(0x20,4), (0x28,2,16), (0x28,2,96), (0x28,2,12)]
    caller = [receiver, value, *chain, *chain, (0x28,2,4), (0x11,3,0),
              receiver, (0x41,0), tail[2], receiver, value, tail[5]]
    assert store_arguments_at(caller, 11, 12, 2, stores) == [(3,(0x41,0)), (2,value)]
    for index, change in ((12,value), (13,(0x10,9)), (17,(0x36,2,32)), (6,(0x20,5))):
        altered = list(caller)
        altered[index] = change
        with pytest.raises(ValueError, match='post-call store'):
            store_arguments_at(altered, 11, 12, 2, stores)
