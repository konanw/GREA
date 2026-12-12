import pytest

from types import SimpleNamespace

from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods
from grea.recovery.code.wasm.state_fragment_types import TypeMethods
from grea.recovery.code.wasm.wasm_enumerator_loops import (ENUMERATOR_BEGIN, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE,
                                                           ENUMERATOR_NEXT, rewrite)
from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION
from grea.recovery.code.wasm.wasm_state_ir import local_webs

GET, MOVE, DISPOSE, USE, OTHER = 20, 21, 22, 23, 24
SIGNATURES = {GET: ([0x7F] * 3, []), MOVE: ([0x7F] * 2, [0x7F]), DISPOSE: ([0x7F] * 2, []), USE: ([0x7F] * 2, []), OTHER: ([0x7F] * 2, [])}
TYPES = {2: dict(params=[0x7F, 0x7F], results=[0x7F]), 3: dict(params=[0x7F, 0x7F], results=[])}
BINDING = dict(threw=9000, roles={}, invokes={}, type=TYPES.get,
               signature=lambda fn: dict(params=SIGNATURES[fn][0], results=SIGNATURES[fn][1]) if fn in SIGNATURES else None)
FP = (0x20, 2)                          # the frame pointer; `this` is local 0, the element local 3
HEAD = [(0x23, 0), (0x41, 64), (0x6B,), (0x21, 2), FP, (0x24, 0)]
TAIL = [FP, (0x41, 64), (0x6A,), (0x24, 0), (0x0B,)]
# default(E) for the local at fp+32 (16 bytes) and for the returned value at fp+8
FILLS = [FP, (0x42, 0), (0x37, 3, 40), FP, (0x42, 0), (0x37, 3, 32), FP, (0x41, 0), (0x36, 2, 8)]
COLLECTION = [(0x20, 0), (0x28, 2, 12)]
GET_ENUMERATOR = [FP, (0x41, 8), (0x6A,)] + COLLECTION + [(0x41, 5000), (0x28, 2, 0), (0x10, GET)]
COPY = [FP, FP, (0x29, 3, 16), (0x37, 3, 40), FP, FP, (0x29, 3, 8), (0x37, 3, 32)]
ADDRESS = [FP, (0x41, 32), (0x6A,)]
MOVE_NEXT = ADDRESS + [(0x41, 5004), (0x28, 2, 0), (0x41, 70), (0x11, 2, 0)]
CURRENT = [FP, (0x28, 2, 44)]
USE_ELEMENT = [(0x21, 3), (0x20, 3), (0x41, 6000), (0x10, USE)]
DISPOSE_CALL = ADDRESS + [(0x41, 5008), (0x28, 2, 0), (0x10, DISPOSE)]
EMPTY_DISPOSE = ADDRESS + [(0x1A,), (0x41, 5008), (0x28, 2, 0), (0x1A,)]
REGIONS = [dict(frameObject=48, captures=[32])]
RECORD = dict(region=0, frameOffset=32, size=16, resultOffset=8, getInfo=5000, getCall=('direct', GET, 0), moveInfo=5004,
              moveCalls=[('indirect', 70, 2)], reads=[(0x28, 2, 12)], disposeInfo=5008, disposeCall=('direct', DISPOSE, 0))


def method(fills=FILLS, initial=GET_ENUMERATOR + COPY, loop=MOVE_NEXT + [(0x45,), (0x0D, 1)] + CURRENT + USE_ELEMENT + [(0x0C, 0)],
           dispose=DISPOSE_CALL, after=()):
    return (HEAD + list(fills) + list(initial) + [(FINALLY_REGION, 0), (0x02,), (0x03,)] + list(loop) + [(0x0B,), (0x0B,), (0x02,)]
            + list(dispose) + [(0x0B,)] + list(after) + TAIL)


def run(code, regions=REGIONS):
    found = []
    return [tuple(r) for r in rewrite(code, (0x7F, 0x7F), 2, BINDING, regions, found, local_webs)[0]], found


class SplitEnumerator(LayoutMethods, TypeMethods):
    def __init__(self, thunk='00200020012002411e1101000b', stub='00100120002001200223001101000b'):
        def body(fn, raw):
            return dict(functionIndex=fn, typeSignature=dict(params=[127]*3, results=[]),
                        typeIndex=1, offset=0, bytes=len(raw), sha256=f'body-{fn}')

        thunk, stub = bytes.fromhex(thunk), bytes.fromhex(stub)
        wrapper, shadow, real = body(10, thunk), body(11, stub), body(12, b'')
        self.modules = dict(caller={10:wrapper}, original={11:shadow}, active={12:real})
        self.module_bytes = dict(caller=thunk, original=stub, active=b'')
        self.segment_slots = dict(caller={20:10}, original={20:11}, active={30:12})
        self.functions = {20:(wrapper, thunk, 'caller'), 30:(real, b'', 'active')}
        table = dict(module='env', name='dispatch', elementType=0x70)
        wait_global = dict(module='wasm_split', name='__wasm_split_waitTableId', type=127, mutable=1)
        self.binding_imports = {segment:dict(tables=[table.copy()], globals=[wait_global])
                                for segment in self.modules}
        self.imports = dict(original={1:dict(module='wasm_split', name='wait', signature=dict(params=[], results=[]))})
        self.declared_types = self.module_types = {segment:{1:wrapper['typeSignature']} for segment in self.modules}


def test_split_enumerator_forwarder_requires_an_identity_map_and_a_unique_destination():
    fixture = SplitEnumerator()
    target = fixture.enumerator_table_forwarder('caller', fixture.modules['caller'][10])
    assert target['callee']['functionIndex'] == 12 and target['callee']['segmentSha256'] == 'active'
    for thunk in ('00200120002002411e1101000b', '00200020012001411e1101000b',
                  '00200020014100411e1101000b', '00200020012002411e1101010b'):
        fixture = SplitEnumerator(thunk=thunk)
        assert fixture.enumerator_table_forwarder('caller', fixture.modules['caller'][10]) is None
    fixture = SplitEnumerator()
    fixture.segment_slots['original'][30] = 11
    assert fixture.enumerator_table_forwarder('caller', fixture.modules['caller'][10]) is None


def test_split_enumerator_call_requires_the_caller_abi_and_a_recognized_wait_stub():
    fixture = SplitEnumerator()
    assert fixture.active_split_table_entry('caller', 20, 1)['shadowedForwarders'][0]['functionIndex'] == 11
    assert fixture.active_split_table_entry('caller', 20, 2) is None
    fixture.binding_imports['original']['tables'][0]['name'] = 'other'
    assert fixture.active_split_table_entry('caller', 20, 1) is None
    fixture = SplitEnumerator(stub='00100120002001200023001101000b')
    assert fixture.active_split_table_entry('caller', 20, 1) is None


def test_forwarded_enumerator_factory_requires_registered_instantiation_and_complete_extent():
    from grea.recovery.code.wasm.wasm_generic_facts import arguments_key

    fixture = SplitEnumerator()
    payload = bytes.fromhex('00200042003703000b')
    fixture.module_bytes['active'] = payload
    fixture.modules['active'][12]['bytes'] = len(payload)
    fixture.modules['caller'][13] = dict(functionIndex=13, typeSignature=TYPES[2], sha256='move')
    item = dict(typeKind=18, typeDefinitionIndex=3, name='Example.Item')
    returned = dict(typeKind=21, name='Example.Collection`1.Enumerator<Example.Item>',
                    definition=dict(typeKind=17, typeDefinitionIndex=2, name='Example.Collection`1.Enumerator'),
                    arguments=[item])
    fixture.resolver = SimpleNamespace(name={1:'Example.Collection`1'}.__getitem__,
                                       registered_type={1:returned, 2:dict(typeKind=2)}.__getitem__)
    fixture.md = dict(methods=[
        dict(index=0, name='GetEnumerator', declaringType=1, flags=6,
             parameterCount=0, genericContainerIndex=-1, returnTypeIndex=1),
        dict(index=1, name='MoveNext', declaringType=2, flags=6,
             parameterCount=0, genericContainerIndex=-1, returnTypeIndex=2),
    ])
    fixture.value_type_definition = lambda ti: ti == 2
    fixture.collection_enumerator_value = lambda *_: None
    fixture.method_accessible = lambda *_: True
    fixture.shares = lambda source, target: arguments_key(source) == arguments_key(target)
    fixture.generic_specs = {('active', 12): [0], ('caller', 13): [1]}
    fixture.generic_slots = {0:30}
    fixture.method_spec = lambda spec: (spec, [item], [])
    usages = {key:dict(kind='generic-method', classArguments=[item], methodArguments=[], metadataMethodIndex=mi)
              for mi, key in enumerate(('getInfo', 'moveInfo'))}
    record = dict(getCall=('indirect',20,1), moveCalls=[('direct',13,0)], reads=[], size=8)
    proof = fixture.enumerator_loop(1, 'caller', record, usages)['evidence']['getEnumerator']
    assert proof['methodSpecIndex'] == 0
    assert proof['returnStorage']['functions'][12]['segmentSha256'] == 'active'
    with pytest.raises(ValueError, match='complete original enumerator return storage'):
        fixture.enumerator_loop(1, 'caller', dict(record, size=12), usages)
    fixture.generic_slots[0] = 20
    with pytest.raises(ValueError, match='active MethodSpec registration'):
        fixture.enumerator_loop(1, 'caller', record, usages)
    fixture.method_spec = lambda spec: (spec, [dict(typeKind=18, typeDefinitionIndex=4, name='Example.Other')], [])
    with pytest.raises(ValueError, match='callee does not implement'):
        fixture.enumerator_loop(1, 'caller', record, usages)


def test_enumerator_factory_and_copy_can_cross_a_block_under_shared_cleanup():
    from grea.recovery.code.wasm.wasm_enclosing_cleanup import CLEANUP_RELEASE, CLEANUP_RESET, CLEANUP_RETHROW

    # The first copy uses an explicit address for its destination. Its block
    # can only be entered immediately after the factory returns.
    copies = [FP, (0x41, 40), (0x6A,), FP, (0x29, 3, 16), (0x37, 3, 0), *COPY[4:]]
    cleanup = [(CLEANUP_RELEASE, 0), *ADDRESS, (0x1A,), (CLEANUP_RETHROW, 0)]
    loop = [*MOVE_NEXT, (0x45,), (0x0D, 0), *CURRENT, *USE_ELEMENT]
    fills = FILLS[:-3]

    def run_shared(factory, between=(), initial=None, suffix=()):
        init = copies + [(CLEANUP_RESET, 0)] if initial is None else initial
        raw = (HEAD + fills + list(factory) + list(between) + [(0x02,), *init, (0x0B,)]
               + [(0x02,), *loop, (0x0B,)] + cleanup + list(suffix) + TAIL)
        owners = [dict(cleanupOwner=dict(group=0, captures=[32]))]
        records = []
        code, types = rewrite(raw, (0x7F, 0x7F), 2, BINDING, [], records, local_webs, catches=owners)
        return raw, code, records

    _, code, records = run_shared(GET_ENUMERATOR)
    assert len(records) == 1 and records[0]['sharedCleanup'] == 0
    assert records[0]['size'] == 16 and records[0]['resultOffset'] == 8
    assert (ENUMERATOR_BEGIN, 0) in code and (ENUMERATOR_NEXT, 0, 0) in code
    assert (ENUMERATOR_CURRENT, 0, 0, 0x7F) in code
    for args in (dict(between=[(0x41, 1), (0x1A,)]), dict(suffix=[FP, (0x28, 2, 32), (0x1A,)])):
        original, result, records = run_shared(GET_ENUMERATOR, **args)
        assert original == result and not records


def test_frame_address_as_a_dead_trailing_argument_keeps_the_call_and_its_other_operands():
    from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter
    pin = dict(functionIndex=OTHER,wasmParameterIndex=1,sha256='b'*64)
    def recovered(first, last, body):
        def resolve(fn):
            return pin if fn==OTHER and unused_entry_parameter(bytes.fromhex(body),1,branch_joins=True) else None
        binding = dict(BINDING,unused_trailing_argument=resolve)
        records = []
        prefix = first + last + [(0x10,OTHER)]
        result, _ = rewrite(method(initial=prefix+GET_ENUMERATOR+COPY),(0x7f,0x7f),2,binding,REGIONS,records,local_webs)
        return result, records
    receiver = [(0x20,0)]
    address = [FP,(0x41,40),(0x6a,)]
    dead = '004100210120011a0b'
    result, records = recovered(receiver,address,dead)
    assert records[0]['unusedFrameArguments']==[dict(frameOffset=40,callee=pin)]
    call = result.index((0x10,OTHER))
    assert result[call-2:call]==receiver+[(0x41,0)]
    # The entry argument reaches one branch, or the frame address is also passed as a live argument.
    assert not recovered(receiver,address,'0020000440410021010b20011a0b')[1]
    assert not recovered(address,address,dead)[1]


def test_frame_alias_and_counter_initialization_before_cleanup_preserve_order():
    alias = [FP,(0x41,32),(0x6a,),(0x21,4)]
    copied = [(0x20,4),FP,(0x29,3,16),(0x37,3,8),FP,FP,(0x29,3,8),(0x37,3,32)]
    counter = [(0x41,9),(0x21,5)]
    code,records = run(method(initial=alias+GET_ENUMERATOR+copied+counter))
    assert len(records)==1 and records[0]['frameAliases']==[dict(local=4,frameOffset=32,uses=1)]
    start=code.index((ENUMERATOR_BEGIN,0))
    assert code[start+1:start+4]==counter+[(FINALLY_REGION,0)]
    changed=alias+[(0x20,0),(0x04,),(0x41,7),(0x21,4),(0x0b,)]
    assert run(method(initial=changed+GET_ENUMERATOR+copied+counter))[1]==[]


@pytest.mark.parametrize('expression', [
    [(0x20, 0), (0xac,)],
    [(0x20, 0), (0xad,)],
    [(0x20, 0), (0x41, 0), (0x4a,)],
])
def test_pure_local_assignment_between_copy_and_cleanup_keeps_its_position(expression):
    suffix = expression + [(0x21, 4)]
    out, records = run(method(initial=GET_ENUMERATOR + COPY + suffix))
    assert records == [RECORD]
    assert out == HEAD + COLLECTION + [(ENUMERATOR_BEGIN, 0)] + suffix + expected()[len(HEAD + COLLECTION) + 1:]


def test_frame_read_between_copy_and_cleanup_does_not_qualify_as_local_assignment():
    suffix = [FP, (0x28, 2, 8), (0x21, 4)]
    code = method(initial=GET_ENUMERATOR + COPY + suffix)
    assert run(code) == (code, [])


def test_only_dead_frame_operands_in_a_direct_calls_argument_suffix_are_erased():
    from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter

    address = [FP, (0x41, 40), (0x6a,)]
    live = [(0x20, 0)]

    def recover(arguments, callee):
        def unused(fn, index):
            if fn == OTHER and unused_entry_parameter(bytes.fromhex(callee), index, branch_joins=True):
                return dict(functionIndex=fn, wasmParameterIndex=index)
        records = []
        result, _ = rewrite(method(initial=arguments + [(0x10, OTHER)] + GET_ENUMERATOR + COPY),
                            (0x7f, 0x7f), 2, dict(BINDING, unused_frame_parameter=unused),
                            REGIONS, records, local_webs)
        return result, records

    # Overwrite the first parameter before any read and consume the second as supplied.
    code, records = recover(address + live, '004100210020011a0b')
    assert records[0]['unusedFrameArguments'] == [dict(frameOffset=40, callee=dict(functionIndex=OTHER, wasmParameterIndex=0))]
    call = code.index((0x10, OTHER))
    assert code[call-2:call] == [(0x41, 0), *live]
    # The first address is still live on the conditional path.
    assert not recover(address + live, '002001044020001a0b0b')[1]
    # A memory load evaluates even when the function ignores its result.
    assert not recover(address + [(0x28, 2, 0)] + live, '004100210020011a0b')[1]
    assert not recover(live + address, '004100210020011a0b')[1]


def test_literal_indirect_call_can_ignore_one_proved_dead_frame_operand():
    from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter

    slot, type_index = 81, 3
    address = [FP, (0x41, 40), (0x6a,)]
    receiver = [(0x20, 0)]
    selector = (0x41, slot)
    call = (0x11, type_index, 0)
    dead = bytes.fromhex('0020001a0b')  # Read the receiver only.
    live = bytes.fromhex('002000044020011a0b0b')  # One path reads argument 1.
    pin = dict(tableSlot=slot, typeIndex=type_index, wasmParameterIndex=1, segmentSha256='a'*64,
               functionIndex=OTHER, sha256='b'*64)

    def recover(arguments, select, dispatch, body=dead):
        def prove(target_slot, abi, parameter):
            if (target_slot, abi) == (slot, type_index) and unused_entry_parameter(body, parameter, branch_joins=True):
                return dict(pin, wasmParameterIndex=parameter)
        binding = dict(BINDING, unused_frame_parameter=lambda *_: None, unused_slot_parameter=prove)
        records = []
        prefix = arguments + [select, dispatch]
        result, _ = rewrite(method(initial=prefix + GET_ENUMERATOR + COPY), (0x7f, 0x7f), 2,
                            binding, REGIONS, records, local_webs)
        return result, records

    code, records = recover(receiver + address, selector, call)
    assert records[0]['unusedFrameArguments'] == [dict(frameOffset=40, callee=pin)]
    at = code.index(call)
    assert code[at-3:at+1] == receiver + [(0x41, 0), selector, call]
    assert not recover(receiver + address, selector, call, live)[1]
    assert not recover(address + address, selector, call)[1]
    assert not recover(receiver + address + [(0x28, 2, 0)], selector, call)[1]
    assert not recover(receiver + address, (0x20, 3), call)[1]
    assert not recover(receiver + address, (0x41, slot+1), call)[1]
    assert not recover(receiver + address, selector, (0x11, 2, 0))[1]
    assert not recover(receiver + address, selector, (0x11, type_index, 1))[1]


def expected(dispose=((ENUMERATOR_DISPOSE, 0),)):
    return (HEAD + COLLECTION + [(ENUMERATOR_BEGIN, 0), (FINALLY_REGION, 0), (0x02,), (0x03,), (ENUMERATOR_NEXT, 0, 0), (0x45,), (0x0D, 1),
                                 (ENUMERATOR_CURRENT, 0, 0, 0x7F)] + USE_ELEMENT + [(0x0C, 0), (0x0B,), (0x0B,), (0x02,)]
            + list(dispose) + [(0x0B,)] + TAIL)


def test_frame_enumerator_becomes_one_local_with_its_four_operations():
    out, found = run(method())
    assert out == expected() and found == [RECORD]
    # An empty Dispose is inlined: only its dropped operands remain, and nothing is called.
    out, found = run(method(dispose=EMPTY_DISPOSE))
    assert out == expected(dispose=()) and found == [dict(RECORD, disposeInfo=None, disposeCall=None)]
    # MoveNext called directly, a second read of another width, and no default initialization at all.
    direct = ADDRESS + [(0x41, 5004), (0x28, 2, 0), (0x10, MOVE)]
    out, found = run(method(fills=(), loop=direct + [(0x45,), (0x0D, 1), FP, (0x2D, 0, 36), (0x1A,)] + CURRENT + USE_ELEMENT + [(0x0C, 0)]))
    assert found == [dict(RECORD, moveCalls=[('direct', MOVE, 0)], reads=[(0x2D, 0, 4), (0x28, 2, 12)])]
    assert (ENUMERATOR_CURRENT, 0, 0, 0x7F) in out and (ENUMERATOR_CURRENT, 0, 1, 0x7F) in out and FILLS[0:3] not in [out[i:i + 3] for i in range(len(out))]


@pytest.mark.parametrize('name,code,regions', [
    ('bytes read after the loop', method(after=[FP, (0x28, 2, 36), (0x1A,)]), REGIONS),
    ('returned value read later', method(after=[FP, (0x28, 2, 8), (0x1A,)]), REGIONS),
    ('address passed to another call', method(loop=MOVE_NEXT + [(0x1A,)] + ADDRESS + [(0x41, 6000), (0x10, OTHER)]), REGIONS),
    ('address kept in a local across a branch',
     method(loop=MOVE_NEXT + [(0x1A,), FP, (0x41, 36), (0x6A,), (0x21, 3), (0x20, 0), (0x0D, 0), (0x20, 3), (0x28, 2, 0), (0x1A,)]), REGIONS),
    ('store into the enumerator', method(loop=MOVE_NEXT + [(0x1A,), FP, (0x41, 7), (0x36, 2, 36)]), REGIONS),
    ('nonzero fill', method(fills=[FP, (0x41, 1), (0x36, 2, 32)]), REGIONS),
    ('result not copied', method(initial=ADDRESS + COLLECTION + [(0x41, 5000), (0x28, 2, 0), (0x10, GET)]), REGIONS),
    ('copy does not start at the captured local', method(initial=GET_ENUMERATOR + COPY[:4]), REGIONS),
    ('copy overlaps the returned value', method(initial=[FP, (0x41, 24), (0x6A,)] + GET_ENUMERATOR[3:] + [FP, FP, (0x29, 3, 32), (0x37, 3, 40), FP, FP, (0x29, 3, 24), (0x37, 3, 32)]), REGIONS),
    ('two MoveNext methods', method(loop=MOVE_NEXT + [(0x1A,)] + ADDRESS + [(0x41, 5012), (0x28, 2, 0), (0x10, MOVE), (0x1A,)]), REGIONS),
    ('no MoveNext', method(loop=CURRENT + [(0x1A,)]), REGIONS),
    ('collection is not one value', method(initial=[FP, (0x41, 8), (0x6A,), (0x41, 5000), (0x28, 2, 0), (0x10, MOVE), (0x1A,)] + COPY), REGIONS),
    ('other code in the finally block', method(dispose=DISPOSE_CALL + [(0x20, 0), (0x41, 6000), (0x10, USE)]), REGIONS),
    ('two Dispose calls', method(dispose=DISPOSE_CALL + DISPOSE_CALL), REGIONS),
    ('finally block of user code', method(), [dict(frameObject=48, captures=[32, 36])]),
    ('another capture', method(), [dict(frameObject=48, captures=[36])]),
])
def test_anything_else_touching_the_enumerator_leaves_the_region_as_it_was(name, code, regions):
    out, found = run(code, regions)
    assert (out, found) == ([tuple(r) for r in code], []), name


def test_methods_without_a_finally_region_or_frame_are_returned_unchanged():
    code = method()
    assert rewrite(code, (0x7F, 0x7F), 2, BINDING, [], [], local_webs) == (code, (0x7F, 0x7F))
    assert rewrite(code[6:], (0x7F, 0x7F), 2, BINDING, REGIONS, [], local_webs) == (code[6:], (0x7F, 0x7F))


def test_cleanup_free_loop_reuses_only_definitely_overwritten_result_words():
    begin=HEAD+FILLS+GET_ENUMERATOR+COPY+[(0x03,)]+MOVE_NEXT+[(0x04,)]
    write=[FP,*CURRENT,(0x36,2,8)]
    read=[FP,(0x28,2,8),(0x1a,)]
    end=[(0x0c,1),(0x0b,),(0x0b,)]+TAIL
    code=begin+write+read+end
    out,records=run(code,[])
    assert records==[dict(RECORD,region=None,disposeInfo=None,disposeCall=None,valueSlots=[8])]
    assert (ENUMERATOR_BEGIN,0) in out and not any(r[0]==ENUMERATOR_DISPOSE for r in out)
    for invalid in (begin+read+write+end,begin+[(0x20,0),(0x04,)]+write+[(0x0b,)]+read+end,
                    begin+write+read+[FP,(0x41,8),(0x6a,),(0x41,6000),(0x10,OTHER)]+end,
                    begin+write+read+end[:-len(TAIL)]+DISPOSE_CALL+TAIL):
        assert run(invalid,[])==([tuple(r) for r in invalid],[])


def test_enumerator_copy_resolves_a_fixed_indirect_transfer():
    from grea.recovery.code.wasm.wasm_frame_zero import proves_transfer

    copier = bytes.fromhex('00 20002001280200360200 20002001280204360204 20002001280208360208 2000200128020c36020c 20000b')
    result = [FP, (0x41, 8), (0x6a,)]
    copy = ADDRESS + result + [(0x41, 16), (0x41, 80), (0x11, 4, 0), (0x1a,)]
    proof = dict(functionIndex=25, tableSlot=80)

    def resolve(key, frame_size, dst, src, size):
        if key == (80, 4) and proves_transfer(copier, frame_size, dst, src, size):
            return proof

    def recover(transfer, resolver):
        original = method(initial=GET_ENUMERATOR + transfer)
        records = []
        out, _ = rewrite(original, (0x7f, 0x7f), 2, dict(BINDING, frame_transfer_slot=resolver),
                         REGIONS, records, local_webs)
        return original, out, records

    _, out, (record,) = recover(copy, resolve)
    transfer, = record['nativeFrameTransfers']
    assert (transfer['source'], transfer['destination'], transfer['bytes'], transfer['helper']) == (8, 32, 16, proof)
    assert (ENUMERATOR_BEGIN, 0) in out and (ENUMERATOR_DISPOSE, 0) in out
    for bad, resolver in ((copy, None),
                          (copy[:-4] + [(0x41, 12), *copy[-3:]], resolve),
                          (copy[:-2] + [(0x11, 4, 1), (0x1a,)], resolve)):
        original, out, records = recover(bad, resolver)
        assert original == out and not records


@pytest.mark.parametrize('preheader', [[], [(0x20, 0), (0xac,), (0x21, 4)]])
def test_copied_enumerator_dominates_loop_and_trailing_current_in_next_block(preheader):
    prefix = HEAD + FILLS + GET_ENUMERATOR + COPY + preheader
    loop = [(0x02,), (0x03,), *MOVE_NEXT, (0x45,), (0x0d, 1), *CURRENT, *USE_ELEMENT, (0x0c, 0), (0x0b,)]
    trailing = CURRENT + USE_ELEMENT
    source = prefix + loop + trailing + [(0x0b,)] + TAIL
    out, (record,) = run(source, [])
    assert record['reads'] == [(0x28, 2, 12)]
    begin, block = out.index((ENUMERATOR_BEGIN, 0)), out.index((0x02,))
    assert begin < block and out[begin + 1:block] == preheader
    assert [r[0] for r in out].count(ENUMERATOR_CURRENT) == 2
    for bad in (prefix + loop + [(0x0b,)] + trailing + TAIL,
                prefix + loop + trailing + ADDRESS + [(0x41, 0), (0x10, OTHER), (0x0b,)] + TAIL):
        assert run(bad, []) == (bad, [])


def test_loop_preserves_preheader_effect_and_exact_live_half_of_wide_current():
    preheader = [(0x41, 9), (0x21, 3)]
    begin = HEAD + FILLS + GET_ENUMERATOR + COPY + preheader + [(0x03,)] + MOVE_NEXT + [(0x04,)]
    snapshot = [FP, FP, (0x29, 3, 40), (0x37, 3, 8)]
    read_high = [FP, (0x28, 2, 12), (0x1a,)]
    end = [(0x0c, 1), (0x0b,), (0x0b,)] + TAIL
    out, records = run(begin + snapshot + read_high + end, [])
    assert records == [dict(RECORD, region=None, disposeInfo=None, disposeCall=None, valueSlots=[12])]
    index = out.index((ENUMERATOR_BEGIN, 0))
    assert out[index+1:index+4] == preheader + [(0x03,)]
    assert out.count((ENUMERATOR_CURRENT, 0, 0, 0x7f)) == 1
    bad_address = [FP, (0x41, 8), (0x6a,), (0x41, 6000), (0x10, OTHER)]
    out_of_frame = [FP, FP, (0x29, 3, 8), (0x37, 2, 60)]
    for code in (begin + snapshot + read_high + bad_address + end,
                 begin + snapshot + out_of_frame + read_high + end):
        assert run(code, []) == (code, [])


def test_finally_preserves_reused_result_writes_and_keeps_the_original_disposal():
    guard = MOVE_NEXT + [(0x45,), (0x0d,1)]
    snapshot = [FP, *CURRENT, (0x36,2,8)]
    clear = [FP, (0x41,0), (0x36,2,8)]
    read = [FP, (0x28,2,8), (0x1a,)]

    def loop(body, **extras):
        return method(loop=guard+body+[(0x0c,0)], **extras)

    out, records = run(loop(snapshot+clear+read))
    assert records == [dict(RECORD, valueSlots=[8], reusedResultStorage=True)]
    assert (ENUMERATOR_DISPOSE,0) in out
    at = out.index((ENUMERATOR_CURRENT,0,0,0x7f))
    assert out[at+1:at+5] == [(0x21,4),(0x41,0),(0x21,4),(0x20,4)]

    escapes = [FP, (0x41,8), (0x6a,), (0x41,6000), (0x10,OTHER)]
    for bad in (loop(read+snapshot), loop([(0x20,0),(0x04,)]+snapshot+[(0x0b,)]+read),
                loop(snapshot+read,after=escapes), loop(snapshot+read,dispose=DISPOSE_CALL+escapes)):
        assert run(bad) == ([tuple(row) for row in bad], [])


def test_enumerator_with_affine_current_and_reused_return_buffer_has_an_independent_outer_finally():
    guard = MOVE_NEXT + [(0x45,), (0x0d, 1)]
    temporary = (0x20, 4)
    snapshot = [*ADDRESS, (0x28, 2, 8), (0xad,), *ADDRESS, (0x28, 2, 12), (0xad,),
                (0x42, 32), (0x86,), (0x84,), (0x21, 4),
                FP, temporary, (0xa7,), (0x36, 2, 8),
                FP, temporary, (0x42, 32), (0x88,), (0xa7,), (0x36, 2, 12)]
    read = [FP, (0x28, 2, 8), (0x1a,)]
    inner = method(loop=guard + snapshot + read + [(0x0c, 0)])[len(HEAD):-len(TAIL)]
    regions = REGIONS + [dict(captures=[60, 59])]

    def wrap(cleanup):
        return HEAD + [(FINALLY_REGION, 1), (0x02,), *inner, (0x0b,), (0x02,),
                       *cleanup, (0x0b,)] + TAIL

    def recover(raw):
        records = []
        code, _ = rewrite(raw, (0x7f, 0x7f, 0x7e), 2, BINDING, regions, records, local_webs)
        return code, records

    outer_cleanup = [(0x20, 0), (0x41, 0), (0x10, OTHER)]
    code, (record,) = recover(wrap(outer_cleanup))
    assert record['reusedResultStorage'] and record['affineCurrentCopies'] == [
        dict(sourceOffsets=[40, 44], destinationOffsets=[8, 12])]
    assert (ENUMERATOR_DISPOSE, 0) in code and (FINALLY_REGION, 1) in code
    assert code[-len(TAIL)-4:-len(TAIL)-1] == outer_cleanup
    escaping = wrap([FP, (0x41, 8), (0x6a,), (0x41, 0), (0x10, OTHER)])
    assert recover(escaping) == (escaping, [])


def test_snapshot_promotion_allows_scalar_boxing_only_after_the_copied_word_dies():
    guard = MOVE_NEXT + [(0x45,), (0x0d, 1)]
    snapshot = [FP,FP,(0x28,2,40),(0x36,2,0), FP,FP,(0x28,2,44),(0x36,2,4)]
    copy = [FP,FP,(0x29,3,0),(0x37,3,48)]
    box = [FP,(0x41,23),(0x36,2,0),(0x41,6000),(0x28,2,0),FP,(0x41,90),(0x11,2,0),(0x1a,)]
    output = [FP,(0x28,2,48),(0x1a,),FP,(0x28,2,52),(0x1a,)]
    boxed = dict(valueType='int',tableSlot=90)

    def recover(after_box=(), *, reviewed=True):
        raw = method(loop=guard+snapshot+copy+box+list(after_box)+output+[(0x0c,0)])
        binding = dict(BINDING,scalar_box=lambda *args:None,scalar_slot_box=lambda slot,abi,usage,op:
                       boxed if reviewed and (slot,abi,usage,op)==(90,2,6000,0x36) else None)
        records = []
        code, _ = rewrite(raw,(0x7f,0x7f),2,binding,REGIONS,records,local_webs)
        return code, records[0]

    out, record = recover()
    assert record['boxedSnapshotAccesses'] == [dict(boxed,frameOffset=0,bytes=4)]
    assert record['valueSlots'] == [0,4,48,52]
    assert (0x29,3,0) not in out and (0x11,2,0) in out
    assert 'valueSlots' not in recover(reviewed=False)[1]
    assert 'valueSlots' not in recover([FP,(0x28,2,0),(0x1a,)])[1]


def test_nested_enumerators_clobber_only_their_own_return_range():
    # The outer value and the inner factory both use fp+8. A snapshot moved to fp+24 survives.
    inner_copy = [FP, FP, (0x29,3,16), (0x37,3,56), FP, FP, (0x29,3,8), (0x37,3,48)]
    inner_address = [FP, (0x41,48), (0x6a,)]
    inner = (GET_ENUMERATOR + inner_copy + [(FINALLY_REGION,1), (0x02,), (0x03,)]
             + inner_address + MOVE_NEXT[3:] + [(0x45,), (0x0d,1)]
             + [FP, (0x28,2,60), (0x1a,), (0x0c,0), (0x0b,), (0x0b,), (0x02,)]
             + inner_address + DISPOSE_CALL[3:] + [(0x0b,)])
    outer = MOVE_NEXT + [(0x45,), (0x0d,1)]
    capture = [FP, FP, (0x29,3,40), (0x37,3,8)]
    copy = [FP, FP, (0x29,3,8), (0x37,3,24)]
    def check(before, after):
        code = method(fills=FILLS[:-2]+[(0x42,0),(0x37,3,8)], loop=outer + before + inner + after + [(0x0c,0)])
        records = []
        out, types = rewrite(code,(0x7f,0x7f),2,BINDING,REGIONS+[dict(captures=[48])],records,local_webs)
        return out, types, records

    out, types, records = check(capture+copy, [FP, (0x29,3,24), (0x1a,)])
    assert [(r['frameOffset'],r['resultOffset'],r['valueSlots']) for r in records] == [(32,8,[8,24]),(48,8,[8,24])]
    assert types == (0x7f,0x7f,0x7e,0x7e)
    assert records[0]['reads'] == [(0x29,3,8)] and records[1]['reads'] == [(0x28,2,12)]
    assert out.count((ENUMERATOR_DISPOSE,0)) == out.count((ENUMERATOR_DISPOSE,1)) == 1
    overlaps = [FP,(0x41,0),(0x36,2,12)]
    for before, after in ((capture, [FP,(0x29,3,8),(0x1a,)]),
                          (capture+overlaps+copy, [FP,(0x29,3,24),(0x1a,)]),
                          (capture+copy, [FP,(0x28,2,28),(0x1a,),FP,(0x29,3,24),(0x1a,)])):
        assert not any(r.get('reusedResultStorage') for r in check(before,after)[2])


def test_nested_enumerator_binds_after_the_outer_current_is_saved_to_a_local():
    inner_address = [FP, (0x41, 48), (0x6a,)]
    inner_copy = [FP, FP, (0x29, 3, 16), (0x37, 3, 56), FP, FP, (0x29, 3, 8), (0x37, 3, 48)]
    inner_factory = GET_ENUMERATOR[:3] + [(0x20, 3)] + GET_ENUMERATOR[5:]
    inner = (inner_factory + inner_copy + [(FINALLY_REGION, 1), (0x02,), (0x03,)]
             + inner_address + MOVE_NEXT[3:] + [(0x45,), (0x0d, 1)]
             + [FP, (0x28, 2, 60), (0x1a,), (0x0c, 0), (0x0b,), (0x0b,), (0x02,)]
             + inner_address + DISPOSE_CALL[3:] + [(0x0b,)])
    outer = MOVE_NEXT + [(0x45,), (0x0d, 1)] + CURRENT + [(0x21, 3)]
    code = method(loop=outer + inner + [(0x0c, 0)])
    out, records = run(code, REGIONS + [dict(captures=[48])])
    assert [r['frameOffset'] for r in records] == [32, 48]
    at = out.index((ENUMERATOR_CURRENT, 0, 0, 0x7f))
    assert out[at + 1:at + 4] == [(0x21, 3), (0x20, 3), (ENUMERATOR_BEGIN, 1)]
    assert (ENUMERATOR_DISPOSE, 0) in out and (ENUMERATOR_DISPOSE, 1) in out


def test_frame_getter_requires_its_exact_load_and_preserves_the_metadata_read():
    from grea.recovery.code.wasm.wasm_enumerator_loops import _frame_accesses

    abi = dict(params=[0x7f,0x7f],results=[0x7e])
    native = [(0x20,0),(0x29,3,8),(0x0f,),(0x0b,)]
    pin = dict(sha256='c'*64,tableSlot=100,wasmParameterIndex=1)
    address = [FP,(0x41,16),(0x6a,)]
    meta = [(0x41,6100),(0x28,2,0)]
    caller = HEAD + address + meta + [(0x41,100),(0x11,21,0),(0x1a,)] + TAIL
    def project(rows, body=native, signature=abi, proof=pin, locals_=()):
        binding = dict(BINDING,type={21:abi}.get,
                       unused_slot_parameter=lambda slot,t,i:proof if (slot,t,i)==(100,21,1) else None,
                       slot_body=lambda _:dict(code=body,locals=locals_,typeSignature=signature,sha256=pin['sha256']))
        return _frame_accesses(rows,2,binding)
    result, cases = project(caller)
    assert project(caller, locals_=[]) == (result, cases)
    assert project(caller, locals_=None) == (caller, [])
    assert result == HEAD + meta + [(0x1a,),FP,(0x29,3,24),(0x1a,)] + TAIL
    assert cases == [dict(instruction=len(HEAD),frameOffset=16,memberOffset=8,bytes=8,metadataAddress=6100,callee=pin)]
    for raw, sig, proof in (([(0x20,1),*native[1:]],abi,pin),(native[:2]+[(0x10,GET),*native[2:]],abi,pin),
                            (native,dict(params=[0x7f]*2,results=[0x7f]),pin),(native,abi,None),
                            ([(0x20,0),(0x29,3,48),*native[2:]],abi,pin)):
        assert project(caller,raw,sig,proof) == (caller, [])
    source = [FP,(0x41,8),(0x6a,)]
    copy = HEAD+address+source+[(0x29,3,8),(0x37,3,0)]+TAIL
    assert project(copy) == (HEAD+[FP,FP,(0x29,3,16),(0x37,3,16)]+TAIL, [])


def test_nested_cleanup_free_loop_consumes_only_private_dominating_zeroes():
    body = GET_ENUMERATOR + COPY + [(0x03,)] + MOVE_NEXT + [(0x04,)] + CURRENT + USE_ELEMENT + [(0x0c,1),(0x0b,),(0x0b,)]
    blocks = [(0x02,),(0x02,)]
    end = [(0x0b,),(0x0b,)] + TAIL
    code = HEAD + FILLS + blocks + body + end
    out, records = run(code,[])
    assert records == [dict(RECORD,region=None,disposeInfo=None,disposeCall=None)]
    assert sum(r[0]==ENUMERATOR_BEGIN for r in out)==1 and (0x37,3,32) not in out
    escape = ADDRESS + [(0x41,6000),(0x10,OTHER)]
    partial = [FP,(0x42,0),(0x37,2,28)]
    for invalid in (HEAD+FILLS+escape+blocks+body+end, HEAD+partial+blocks+body+end,
                    HEAD+blocks+body+FILLS+end, HEAD+FILLS+[FP,(0x21,2)]+blocks+body+end):
        assert run(invalid,[]) == ([tuple(r) for r in invalid],[])


def test_cleanup_free_loop_inside_a_conditional_consumes_the_zeroes_before_it():
    body = GET_ENUMERATOR + COPY + [(0x03,)] + MOVE_NEXT + [(0x04,)] + CURRENT + USE_ELEMENT + [(0x0c,1),(0x0b,),(0x0b,)]
    guard = [(0x20,0),(0x28,2,16),(0x04,)]
    after = [(0x20,0),(0x41,6000),(0x10,USE)]
    for arms in ((guard+body+[(0x0b,)]), (guard+after+[(0x05,)]+body+[(0x0b,)]),
                 (guard+[(0x02,)]+body+[(0x0b,),(0x0b,)]), ([(0x02,)]+guard+body+[(0x0b,),(0x0b,)])):
        code = HEAD + FILLS + arms + after + TAIL
        out, records = run(code,[])
        assert records == [dict(RECORD,region=None,disposeInfo=None,disposeCall=None)]
        assert sum(r[0]==ENUMERATOR_BEGIN for r in out)==1 and (0x37,3,32) not in out and (0x37,3,40) not in out
        assert out[-len(after)-len(TAIL):] == [tuple(r) for r in after+TAIL]
    escape = ADDRESS + [(0x41,6000),(0x10,OTHER)]
    inside = guard+body+[(0x0b,)]
    for invalid in (HEAD+FILLS+escape+inside+TAIL,                     # the cleared bytes escape before the conditional
                    HEAD+inside+FILLS+TAIL,                            # cleared after the loop, not before it
                    HEAD+FILLS+inside+[FP,(0x28,2,32),(0x1a,)]+TAIL,   # the enumerator's bytes are read afterwards
                    HEAD+FILLS+[FP,(0x21,2)]+inside+TAIL):             # the frame pointer is rewritten
        assert run(invalid,[]) == ([tuple(r) for r in invalid],[])


def test_return_buffer_extent_follows_original_stores_and_rejects_pointer_escape():
    from grea.recovery.code.wasm.wasm_enumerator_loops import result_storage
    sig=dict(params=[0x7f]*3,results=[])
    store='0020004100360200200041003602040b'
    bodies={1:'0020002001200210020b',2:store}
    def describe(fn):
        return (sig,bytes.fromhex(bodies[fn]),dict(functionIndex=fn)) if fn in bodies else None
    def prove(size):
        return result_storage(1,size,describe,lambda *_:None)
    assert prove(8)==dict(bytes=8,functions={1:dict(functionIndex=1),2:dict(functionIndex=2)})
    assert prove(4) is None and prove(12) is None
    for invalid in ('00200120003602000b','0020002001200210010b','0020002802001a0b'):
        bodies[2]=invalid
        assert prove(8) is None


def test_return_buffer_extent_verifies_both_shapes_of_cross_module_zero_fill():
    from grea.recovery.code.wasm.wasm_enumerator_loops import result_storage

    sig = dict(params=[0x7f]*3, results=[])
    types = {0: dict(params=[0x7f]*3, results=[0x7f]), 1: dict(params=[0x7f]*2, results=[])}
    # Fill bytes 0..8 through the destination-returning memset and 8..16
    # through the void zero-fill wrapper reached by a different table slot.
    code = '0020004100410841281100001a200041086a410841291101000b'

    def prove(raw=code, memset=True, zero=True):
        def describe(fn):
            return (sig, bytes.fromhex(raw), dict(functionIndex=fn))

        def fill(key, space, dest, src, size):
            if memset and (key, space, dest, src, size) == ((40, 0), 16, 0, None, 8):
                return dict(tableSlot=40)

        def clear(key, dest, size):
            if zero and (key, dest, size) == ((41, 1), 8, 8):
                return dict(tableSlot=41)

        return result_storage(1, 16, describe, lambda *_: None, types=types.get,
                              indirect_fill=fill, indirect_zero=clear)

    assert prove() == dict(bytes=16, functions={1: dict(functionIndex=1)},
                           tableTransfers=[dict(tableSlot=40), dict(tableSlot=41)])
    assert prove(memset=False) is None and prove(zero=False) is None
    assert prove(code.replace('41004108', '41014108')) is None
    assert prove(code.replace('110100', '110101')) is None


@pytest.mark.parametrize('protected', [False, True])
def test_scalar_box_reuses_only_fully_overwritten_hidden_result_bytes(protected):
    box, clock = 30, 31
    signature = {box: dict(params=[0x7f, 0x7f], results=[0x7f]), clock: dict(params=[], results=[0x7d])}
    proof = dict(valueType='float', usageAddress=7000)
    def resolve(fn, usage, op):
        return proof if (fn, usage, op) == (box, 7000, 0x38) else None
    binding = dict(BINDING, scalar_box=resolve, signature=lambda fn: signature.get(fn) or BINDING['signature'](fn))
    loop = (GET_ENUMERATOR + COPY + [(0x03,)] + MOVE_NEXT + [(0x04,)] + CURRENT + USE_ELEMENT
            + [(0x0c, 1), (0x0b,), (0x0b,)])
    start = HEAD + FILLS + [(0x20, 0), (0x04,)] + loop + [(0x0b,)]
    def recover(after):
        records = []
        source = method(after=after) if protected else start + after + TAIL
        result, _ = rewrite(source, (0x7f, 0x7f), 2, binding, REGIONS if protected else [], records, local_webs)
        return result, records
    addr = [FP, (0x41, 8), (0x6a,)]
    store = [FP, (0x10, clock), (0x38, 2, 8)]
    read = [(0x41, 7000), (0x28, 2, 0)] + addr + [(0x10, box), (0x1a,)]
    result, records = recover(store + read)
    assert records[0]['boxedResultAccesses'] == [dict(frameOffset=8, bytes=4, **proof)]
    assert (ENUMERATOR_BEGIN, 0) in result and result[-len(TAIL+store+read):-len(TAIL)] == store + read
    after = store + [(0x20, 0), (0x41, 11)] + read + [(0x1a,), (0x1a,)]
    result, records = recover(after)
    assert records[0]['boxedResultAccesses'] == [dict(frameOffset=8, bytes=4, **proof)]
    assert result[-len(TAIL + after):-len(TAIL)] == after
    _, records = recover(store + [(0x10, clock), (0x1a,)] + read)
    assert not records
    stale = [FP, (0x28, 2, 8), (0x1a,)]
    for bad in (stale + store + read, store + read + stale,
                store + [(0x41, 7004)] + read[1:],
                [FP, (0x10, clock), (0x38, 1, 8)] + read,
                [FP, (0x41, 1), (0x3a, 0, 8)] + read,
                [(0x20, 0), (0x04,)] + store + [(0x0b,)] + read,
                [FP, *addr, (0xbe,), (0x38, 2, 8)] + read,
                store + read[:2] + ADDRESS + read[-2:],
                store + read[:-2] + [(0x10, OTHER)]):
        assert not recover(bad)[1]


# ---------------------------------------------------------------------------------------------------------
# End to end: the whole invoke scheme in bytes, lowered to C#.

def _leb(value, signed=False):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        done = (value == 0 and not byte & 0x40 or value == -1 and byte & 0x40) if signed else value == 0
        out.append(byte | (0 if done else 0x80))
        if done:
            return bytes(out)


def encode(rows, locals_):
    out = bytearray([1, locals_, 0x7F])
    for row in rows:
        op = row[0]
        out.append(op)
        if op in (0x02, 0x03, 0x04):
            out.append(0x40)
        elif op in (0x41, 0x42):
            out += _leb(row[1], signed=True)
        elif op == 0x11:
            out += _leb(row[1]) + b'\x00'
        elif len(row) > 1:
            out += b''.join(_leb(v) for v in row[1:])
    return bytes(out)


def scheme(element_use):
    """void M(this) { foreach over this.Items; the enumerator at fp+40, its returned value at fp+24, F at fp+16 }"""
    from recovery.code.wasm.test_finally_regions import (BEGIN, CLEANUP, CLEAR, DESTRUCTOR, FIND, INVOKE_II, INVOKE_V, RESUME, TEMP,
                                                         TERMINATE, TH, TYPEID, W)
    fp = (0x20, 2)
    return ([(0x23, 0), (0x41, 64), (0x6B,), (0x21, 2), fp, (0x24, 0),
             (0x02,), (0x02,),
             fp, (0x42, 0), (0x37, 3, 48), fp, (0x42, 0), (0x37, 3, 40),
             fp, (0x41, 24), (0x6A,), (0x20, 0), (0x28, 2, 12), (0x41, 5000), (0x28, 2, 0), (0x10, GET),
             fp, fp, (0x29, 3, 32), (0x37, 3, 48), fp, fp, (0x29, 3, 24), (0x37, 3, 40),
             fp, fp, (0x41, 40), (0x6A,), (0x36, 2, 8),                         # lambda { &e }
             fp, (0x41, 0), (0x36, 2, 16),                                      # F.exception = null
             fp, fp, (0x28, 2, 8), (0x36, 2, 20)]                               # F.captures = lambda
            + [(0x02,)]                                                         # left by a caught exception, straight to the destructor
            + CLEAR + [(0x41, 70), fp, (0x41, 40), (0x6A,), (0x41, 5004), (0x28, 2, 0), (0x10, 14), (0x21, 6), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR +
            [(0x20, 3), (0x41, 1), (0x46,), (0x04,),
             (0x41, W), (0x10, FIND), (0x21, 4),
             (0x10, TEMP), (0x41, W), (0x10, TYPEID), (0x47,), (0x0D, 3),
             fp, (0x20, 4), (0x10, BEGIN), (0x28, 2, 0), (0x36, 2, 16)]
            + CLEAR + [(0x41, 262), (0x10, INVOKE_V), (0x41, TH), (0x28, 2, 0), (0x21, 5)] + CLEAR +
            [(0x20, 5), (0x41, 1), (0x46,), (0x0D, 2),
             (0x0C, 1),
             (0x0B,),
             (0x20, 6), (0x04,)] + list(element_use) + [(0x0B,),
             (0x0B,),
             fp, (0x41, 16), (0x6A,), (0x10, DESTRUCTOR), (0x1A,),
             fp, (0x41, 64), (0x6A,), (0x24, 0), (0x0F,),
             (0x0B,),
             (0x10, CLEANUP), (0x21, 4), (0x10, TEMP), (0x1A,),
             (0x0B,)]
            + CLEAR + [(0x41, 77), fp, (0x41, 16), (0x6A,), (0x10, INVOKE_II), (0x1A,), (0x41, TH), (0x28, 2, 0), (0x21, 5)] + CLEAR +
            [(0x20, 5), (0x41, 1), (0x47,), (0x04,), (0x20, 4), (0x10, RESUME), (0x00,), (0x0B,),
             (0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE), (0x00,),
             (0x0B,)])


def test_foreach_over_a_struct_enumerator_lowers_to_one_enumerator_local():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_finally_regions import D_TAIL, binding
    from recovery.code.wasm.test_wasm_state_methods import field
    LIST = 'System.Collections.Generic.List<Game.Thing>'
    thing = dict(identity='18:12', storage='reference', type='Game.Thing', typeDefinitionIndex=12)
    exceptions = binding(destructor=[(0x20, 0), (0x28, 2, 4), (0x1A,)] + D_TAIL)
    exceptions['invokes'][14] = dict(params=[0x7F, 0x7F], results=[0x7F])
    base, types = exceptions['signature'], {0: dict(params=[], results=[]), 7: dict(params=[0x7F], results=[0x7F]), **TYPES}
    exceptions.update(signature=lambda fn: dict(params=[0x7F] * 3, results=[0x7F]) if fn == 14 else dict(params=[0x7F] * 3, results=[]) if fn == GET else base(fn),
                      type=types.get, type_index=lambda signature: next((i for i, s in types.items() if s == signature), None))
    usages = {5000: dict(kind='generic-method', metadataMethodIndex=50, methodSpecIndex=1, classArguments=[dict(name='Game.Thing')], methodArguments=[]),
              5004: dict(kind='generic-method', metadataMethodIndex=51, methodSpecIndex=2, classArguments=[dict(name='Game.Thing')], methodArguments=[])}
    seen = []

    def plan(record, resolved):
        seen.append((record, resolved))
        return dict(target=dict(receiverTypeName=LIST, receiverTypeIndex=30, receiverClassArguments=[dict(name='Game.Thing')]),
                    enumeratorType=LIST + '.Enumerator', current=[dict(thing, target='Current', inlinedAccessor=dict(metadataMethodIndex=52))],
                    evidence=dict(getEnumerator=dict(metadataMethodIndex=50), moveNext=[dict(metadataMethodIndex=51)]))

    fields = {12: field('reference', 'generic:' + LIST, 'Items', LIST), 16: field('reference', '18:12', 'Last', 'Game.Thing')}
    options = dict(object_abi=True, exceptions=exceptions, resolve_usage=usages.__getitem__, owner_index=9, call_signatures=types)
    body = encode(scheme([(0x20, 0), (0x20, 2), (0x28, 2, 52), (0x36, 2, 16)]), 6)          # this.Last = e.Current
    r = lower(body, fields, [], dict(identity='void', storage='void', type='void'), enumerator_loop=plan, **options)
    text = ' '.join(r['source'].split())
    name = [w for w in text.split() if w.startswith('greaEnumerator')][0]
    assert 'var ' + name + ' = ' in text and '.GetEnumerator(); try {' in text and name + '.MoveNext();' in text
    assert name + '.@Current;' in text and 'this.@Last = ' in text and 'finally { }' in text
    assert text.index('.GetEnumerator();') < text.index('try {') < text.index('.MoveNext();') < text.index('.@Current;') < text.index('finally {')
    kinds = [o['kind'] for o in r['stateIR']['operations']]
    assert [k for k in kinds if k.startswith(('enumerator', 'finally'))] == ['enumerator-begin', 'finally-region', 'enumerator-move-next', 'enumerator-current']
    assert r['dependenciesNotClaimedRestored'] == [50, 51, 52]
    record, resolved = seen[-1]
    assert (record['frameOffset'], record['size'], record['resultOffset'], record['reads']) == (40, 16, 24, [(0x28, 2, 12)])
    assert record['getCall'] == ('direct', GET, 0) and record['moveCalls'] == [('indirect', 70, 2)] and resolved == dict(getInfo=usages[5000], moveInfo=usages[5004])
    # The binder's refusal, a collection of another type, and a method without the binder all stay unrecovered.
    def refuse(record, resolved):
        raise ValueError('Object IR enumerator: callee does not implement the method specification')
    with pytest.raises(ValueError, match='enumerator'):
        lower(body, fields, [], dict(identity='void', storage='void', type='void'), enumerator_loop=refuse, **options)
    other = {**fields, 12: field('reference', 'generic:Other', 'Items', 'System.Collections.Generic.List<Game.Other>')}
    with pytest.raises(ValueError, match='not proven to be'):
        lower(body, other, [], dict(identity='void', storage='void', type='void'), enumerator_loop=plan, **options)
    with pytest.raises(ValueError):
        lower(body, fields, [], dict(identity='void', storage='void', type='void'), **options)


def protected_set_frame_fixture(entry):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_finally_regions import D_TAIL, binding
    from recovery.code.wasm.test_wasm_state_methods import field

    collection = 'System.Collections.Generic.HashSet<uint>'
    unsigned = dict(identity='uint',storage='uint',type='uint')
    box = 30
    exceptions = binding(destructor=[(0x20,0),(0x28,2,4),(0x1a,),*D_TAIL])
    exceptions['invokes'][14] = dict(params=[0x7f,0x7f],results=[0x7f])
    base, types = exceptions['signature'], {0:dict(params=[],results=[]),7:dict(params=[0x7f],results=[0x7f]),**TYPES}
    signatures = {14:dict(params=[0x7f]*3,results=[0x7f]),GET:dict(params=[0x7f]*3,results=[]),
                  box:dict(params=[0x7f]*2,results=[0x7f])}
    exceptions.update(signature=lambda fn: signatures.get(fn) or base(fn),
                      type=types.get,type_index=lambda sig:next((i for i, s in types.items() if s==sig),None),
                      scalar_box=lambda fn, info, op:dict(valueType='uint') if (fn, info, op)==(box,7000,0x36) else None)
    closed = [dict(name='uint')]
    usages = {5000:dict(kind='generic-method',metadataMethodIndex=50,methodSpecIndex=1,classArguments=closed,methodArguments=[]),
              5004:dict(kind='generic-method',metadataMethodIndex=51,methodSpecIndex=2,classArguments=closed,methodArguments=[]),
              7000:dict(kind='type-info',type=dict(name='uint',typeDefinitionIndex=12))}
    def plan(record, resolved):
        assert record['size']==16 and record['boxedResultAccesses']==[dict(frameOffset=24,bytes=4,valueType='uint')]
        return dict(target=dict(receiverTypeName=collection,receiverTypeIndex=30,receiverClassArguments=closed),
                    enumeratorType=collection+'.Enumerator',current=[dict(unsigned,target='Current',inlinedAccessor=dict(metadataMethodIndex=52))],
                    evidence=dict(getEnumerator=dict(metadataMethodIndex=50),moveNext=[dict(metadataMethodIndex=51)]))
    fields = {12:field('reference','generic:'+collection,'Items',collection),
              16:field('uint','uint','Last','uint'),20:field('reference','object','Boxed','object')}
    after = [(0x20,0),FP,(0x41,33),(0x36,2,24),(0x41,7000),(0x28,2,0),
             FP,(0x41,24),(0x6a,),(0x10,box),(0x36,2,20)]
    body = encode(scheme([(0x20,0),FP,(0x28,2,52),(0x36,2,16),*after]),6)
    result = lower(body,fields,[],dict(identity='void',storage='void',type='void'),
                   object_abi=True,exceptions=exceptions,resolve_usage=usages.__getitem__,owner_index=9,
                   call_signatures=types,enumerator_loop=plan,
                   runtime_check=lambda key:dict(kind='box',sourceHelper={}) if key==('direct',box,0) else None,
                   value_descriptor=lambda ti:unsigned if ti==12 else None)
    return ("""
using System.Collections.Generic;
class ProtectedSetFrameFixture
{
    HashSet<uint> Items = new HashSet<uint>();
    uint Last = 77;
    object Boxed;
    void Run() { BODY }
    public static int ENTRY()
    {
        var fixture = new ProtectedSetFrameFixture();
        fixture.Run();
        if (fixture.Last != 77 || fixture.Boxed != null) return 1;
        fixture.Items.Add(uint.MaxValue);
        fixture.Run();
        if (fixture.Last != uint.MaxValue || !(fixture.Boxed is uint filled) || filled != 33) return 2;
        fixture.Items = null;
        try { fixture.Run(); return 3; }
        catch (System.NullReferenceException) { return 0; }
    }
}
""".replace('BODY',result['source']).replace('ENTRY',entry))


def test_closed_set_enumerator_and_reused_box_storage_run_in_managed_code(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    run_managed(tmp_path,protected_set_frame_fixture('Main'))


# ---------------------------------------------------------------------------------------------------------
# Several enumerators, and values copied out of one.

def test_consecutive_loops_share_the_enumerator_bytes():
    def loop(number, info):
        move = ADDRESS + [(0x41, info), (0x28, 2, 0), (0x10, MOVE)]
        return (GET_ENUMERATOR + COPY + [(FINALLY_REGION, number), (0x02,), (0x03,)] + move + [(0x45,), (0x0D, 1)] + CURRENT + USE_ELEMENT
                + [(0x0C, 0), (0x0B,), (0x0B,), (0x02,)] + EMPTY_DISPOSE + [(0x0B,)])
    code = HEAD + FILLS + loop(0, 5004) + loop(1, 5012) + TAIL
    out, found = run(code, REGIONS + REGIONS)
    assert [(r['region'], r['frameOffset'], r['moveInfo']) for r in found] == [(0, 32, 5004), (1, 32, 5012)]
    assert sum(r[0] == ENUMERATOR_BEGIN for r in out) == 2 and (ENUMERATOR_NEXT, 1, 0) in out and (ENUMERATOR_CURRENT, 1, 0, 0x7F) in out
    assert not any(r == FP for r in out[6:-5])              # no frame access is left between prologue and epilogue
    # One loop that also lets the address out spoils both: the bytes are no longer the enumerators' alone.
    leaking = HEAD + FILLS + loop(0, 5004) + loop(1, 5012)[:-1] + ADDRESS + [(0x41, 6000), (0x10, OTHER), (0x0B,)] + TAIL
    assert run(leaking, REGIONS + REGIONS) == ([tuple(r) for r in leaking], [])


def test_a_pair_copied_out_of_the_enumerator_becomes_locals():
    # var pair = e.Current (two words at +12 and +16, through one 64-bit temporary) into fp[0..8], copied whole
    # to fp[48..56]; then pair.Value is read from fp[52].
    wide_copy = [FP, FP, (0x29, 3, 24), (0x37, 3, 48), FP, FP, (0x29, 3, 16), (0x37, 3, 40), FP, FP, (0x29, 3, 8), (0x37, 3, 32)]
    pack = [FP, (0x28, 2, 44), (0xAD,), FP, (0x28, 2, 48), (0xAD,), (0x42, 32), (0x86,), (0x84,), (0x21, 4),
            FP, (0x20, 4), (0xA7,), (0x36, 2, 0), FP, (0x20, 4), (0x42, 32), (0x88,), (0xA7,), (0x36, 2, 4)]
    use = [FP, FP, (0x29, 3, 0), (0x37, 3, 56), FP, (0x28, 2, 60)] + USE_ELEMENT
    def method_with(extra=()):
        return (HEAD + GET_ENUMERATOR + wide_copy + [(FINALLY_REGION, 0), (0x02,), (0x03,)] + MOVE_NEXT + [(0x45,), (0x0D, 1)] + pack + use + list(extra)
                + [(0x0C, 0), (0x0B,), (0x0B,), (0x02,)] + EMPTY_DISPOSE + [(0x0B,)] + TAIL)
    found = []
    out, locals_ = rewrite(method_with(), (0x7F, 0x7F, 0x7E), 2, BINDING, REGIONS, found, local_webs)
    out = [tuple(r) for r in out]
    assert locals_ == (0x7F, 0x7F, 0x7E) + (0x7F,) * 4 and found[0]['valueSlots'] == [0, 4, 56, 60] and found[0]['size'] == 24
    at = out.index((ENUMERATOR_NEXT, 0, 0))
    assert out[at + 3:at + 12] == [(ENUMERATOR_CURRENT, 0, 0, 0x7F), (0x21, 5), (ENUMERATOR_CURRENT, 0, 1, 0x7F), (0x21, 6),
                                   (0x20, 5), (0x21, 7), (0x20, 6), (0x21, 8), (0x20, 8)]
    # A slot whose address goes somewhere else stays a frame slot; the loop is still rewritten.
    found = []
    out, locals_ = rewrite(method_with(extra=[FP, (0x41, 56), (0x6A,), (0x41, 6000), (0x10, OTHER)]), (0x7F, 0x7F, 0x7E), 2, BINDING, REGIONS, found, local_webs)
    assert locals_ == (0x7F, 0x7F, 0x7E) and 'valueSlots' not in found[0] and (0x37, 3, 56) in [tuple(r) for r in out]
    # The 64-bit temporary read anywhere else is not a private copy.
    found = []
    out, _ = rewrite(method_with(extra=[(0x20, 4), (0x1A,)]), (0x7F, 0x7F, 0x7E), 2, BINDING, REGIONS, found, local_webs)
    assert (0xAD,) in [tuple(r) for r in out] and 'valueSlots' not in found[0]


def test_value_getter_is_recognised_by_its_copy():
    from grea.recovery.code.wasm.wasm_enumerator_loops import value_copy
    packed = [(0x20, 1), (0x28, 2, 12), (0xAD,), (0x20, 1), (0x28, 2, 16), (0xAD,), (0x42, 32), (0x86,), (0x84,), (0x21, 3),
              (0x20, 0), (0x20, 3), (0xA7,), (0x36, 2, 0), (0x20, 0), (0x20, 3), (0x42, 32), (0x88,), (0xA7,), (0x36, 2, 4), (0x0B,)]
    assert value_copy(packed) == (12, 8)
    assert value_copy(packed, strict=True) == (12, 8)
    assert value_copy([(0x0f,), *packed], strict=True) is None
    assert value_copy([(0x20, 2), (0x28, 2, 0), (0x21, 4), *packed], strict=True) is None
    assert value_copy([(0x20, 0), (0x20, 1), (0x29, 3, 16), (0x37, 3, 0), (0x20, 0), (0x20, 1), (0x29, 3, 24), (0x37, 3, 8), (0x0B,)]) == (16, 16)
    for other in ([(0x20, 0), (0x20, 1), (0x29, 3, 16), (0x37, 3, 8), (0x0B,)],                    # does not start at the result
                  [(0x20, 0), (0x20, 1), (0x28, 2, 16), (0x36, 2, 0), (0x20, 0), (0x20, 1), (0x28, 2, 24), (0x36, 2, 4), (0x0B,)],   # not one range
                  [(0x20, 0), (0x41, 7), (0x36, 2, 0), (0x0B,)],                                    # a constant, not a copy
                  [(0x20, 0), (0x20, 2), (0x28, 2, 0), (0x36, 2, 0), (0x0B,)],                      # from another argument
                  [(0x20, 0), (0x20, 1), (0x28, 2, 12), (0x36, 2, 0), (0x20, 1), (0x41, 0), (0x36, 2, 12), (0x0B,)]):  # writes the receiver
        assert value_copy(other) is None


def test_current_copy_projects_float_bits_only_from_the_registered_field():
    from grea.recovery.code.wasm.wasm_enumerator_loops import copied_value_member

    field = dict(target='Y', identity='float', type='float', storage='float',
                 sourceFieldVisibility=6, declaringTypeIndex=7, metadataFieldIndex=91)
    native = copied_value_member(field, 7, 8, 4, 0x2a, 2)
    as_bits = copied_value_member(field, 7, 8, 4, 0x28, 2)
    assert native['type'] == 'float' and not native.get('readFloatBits')
    assert as_bits['type'] == 'int' and as_bits['readFloatBits']
    assert as_bits['inlinedAccessor'] == dict(metadataFieldIndex=91, typeDefinitionIndex=7, offset=4, storage='float')
    for changed in (dict(field, sourceExplicitLayout=True), dict(field, declaringTypeIndex=8),
                    dict(field, sourceFieldVisibility=1), dict(field, getter={'method': 100})):
        assert copied_value_member(changed, 7, 8, 4, 0x28, 2) is None
    assert copied_value_member(field, 7, 8, 5, 0x28, 2) is None
    assert copied_value_member(field, 7, 8, 4, 0x29, 3) is None


def test_enumerator_obtained_in_front_of_the_block_the_region_opens():
    # A region with an early exit sits in a block of its own; GetEnumerator and its copy are in front of that block.
    loop = MOVE_NEXT + [(0x45,), (0x0D, 1)] + CURRENT + USE_ELEMENT + [(0x20, 3), (0x0D, 3), (0x0C, 0)]
    code = (HEAD + FILLS + GET_ENUMERATOR + COPY + [(0x02,), (FINALLY_REGION, 0), (0x02,), (0x03,)] + loop + [(0x0B,), (0x0B,), (0x02,)]
            + EMPTY_DISPOSE + [(0x0B,), (0x20, 0), (0x41, 6000), (0x10, USE), (0x0B,)] + TAIL)
    out, found = run(code)
    assert found == [dict(RECORD, disposeInfo=None, disposeCall=None)]
    assert out == (HEAD + COLLECTION + [(ENUMERATOR_BEGIN, 0), (0x02,), (FINALLY_REGION, 0), (0x02,), (0x03,), (ENUMERATOR_NEXT, 0, 0), (0x45,), (0x0D, 1),
                                        (ENUMERATOR_CURRENT, 0, 0, 0x7F)] + USE_ELEMENT + [(0x20, 3), (0x0D, 3), (0x0C, 0), (0x0B,), (0x0B,), (0x02,), (0x0B,),
                                        (0x20, 0), (0x41, 6000), (0x10, USE), (0x0B,)] + TAIL)
    # Rows between the block's start and the region belong to neither.
    moved = code[:code.index((FINALLY_REGION, 0))] + [(0x20, 0), (0x1A,)] + code[code.index((FINALLY_REGION, 0)):]
    assert run(moved)[1] == []


def test_single_advance_preserves_both_exits_without_repeating_the_body():
    guard = [(0x45,), (0x0d, 0)]
    first = [(0x20, 0), (0x45,), (0x0d, 0)]
    begin = HEAD + FILLS + [(0x02,)] + first + GET_ENUMERATOR + COPY
    use = CURRENT + USE_ELEMENT
    code = begin + MOVE_NEXT + guard + use + [(0x0b,)] + TAIL
    out, records = run(code, [])
    assert len(records) == 1 and records[0]['region'] is None
    assert out == HEAD + [(0x02,)] + first + COLLECTION + [(ENUMERATOR_BEGIN,0), (ENUMERATOR_NEXT,0,0)] + guard + [
        (ENUMERATOR_CURRENT,0,0,0x7f)] + USE_ELEMENT + [(0x0b,)] + TAIL
    for suffix in (MOVE_NEXT + [(0x45,), (0x0d,1)] + use,
                   MOVE_NEXT + guard + [*ADDRESS,(0x41,0),(0x10,OTHER)] + use):
        bad = begin + suffix + [(0x0b,)] + TAIL
        assert run(bad, []) == (bad, [])


# After the loop another call returns a 16-byte value through GetEnumerator's hidden return buffer at fp+8,
# and both of its lanes are then copied into `this`.
REUSE_CALL = [FP, (0x41, 8), (0x6A,), (0x20, 0), (0x10, OTHER)]
REUSE_READS = [(0x20, 0), FP, (0x29, 3, 8), (0x37, 3, 24), (0x20, 0), FP, (0x29, 3, 16), (0x37, 3, 32)]


@pytest.mark.parametrize('after,shared', [
    (REUSE_CALL + REUSE_READS, True),
    (REUSE_READS, False),                                               # nothing writes the buffer again
    ([FP, (0x41, 0), (0x36, 2, 8)] + REUSE_CALL + REUSE_READS, False),  # code stores into it
    ([FP, (0x41, 12), (0x6A,), (0x20, 0), (0x10, OTHER)] + REUSE_READS, False),  # a call gets an inner address
    (REUSE_CALL + [FP, (0x41, 8), (0x6A,), (0x21, 4)] + REUSE_READS, False),     # its address is kept
])
def test_a_later_call_may_reuse_the_hidden_return_buffer_only_when_lowering_asks(after, shared):
    code = method(after=after)
    unchanged, found = run(code)
    assert unchanged == [tuple(r) for r in code] and found == []
    found = []
    converted = [tuple(r) for r in rewrite(code, (0x7F, 0x7F), 2, dict(BINDING, sharedResultBuffer=True), REGIONS, found,
                                           local_webs)[0]]
    if shared:
        assert [record['residualResultBuffer'] for record in found] == [dict(offset=8, bytes=16)]
        assert (ENUMERATOR_BEGIN, 0) in converted and (0x10, GET) not in converted
        tail = [tuple(r) for r in after]
        assert any(converted[i:i + len(tail)] == tail for i in range(len(converted)))
    else:
        assert found == [] and converted == [tuple(r) for r in code]


def test_a_32_bit_read_inside_a_64_bit_member_is_that_member_shifted():
    from grea.recovery.code.wasm.wasm_enumerator_loops import wide_word_read
    members = {(16, 0x29, 3): dict(identity='ulong', storage='ulong', type='ulong', target='Current.@Key', inlinedAccessor=dict(metadataMethodIndex=7)),
               (32, 0x29, 3): dict(identity='long', storage='long', type='long', target='Stamp', inlinedAccessor=dict(metadataMethodIndex=8)),
               (24, 0x28, 2): dict(identity='int', storage='int', type='int', target='Count', inlinedAccessor=dict(metadataMethodIndex=9)),
               (40, 0x29, 3): dict(identity='double', storage='double', type='double', target='Ratio', inlinedAccessor=dict(metadataMethodIndex=10))}
    asked = []
    def find(offset, op, align):
        asked.append((offset, op, align))
        return members.get((offset, op, align))
    high = wide_word_read(0x28, 2, 20, find)
    assert (high['target'], high['type'], high['storage'], high['wideWord']) == ('Current.@Key', 'uint', 'uint', dict(storage='ulong', shift=32))
    assert high['inlinedAccessor'] == dict(metadataMethodIndex=7) and asked == [(20, 0x29, 3), (16, 0x29, 3)]
    low = wide_word_read(0x28, 2, 32, find)
    assert (low['target'], low['type'], low['wideWord']) == ('Stamp', 'int', dict(storage='long', shift=0))
    assert wide_word_read(0x28, 2, 36, find)['wideWord'] == dict(storage='long', shift=32)
    # Not a half of a 64-bit integer: another width, a member that is not an integer, no member at all.
    assert wide_word_read(0x29, 3, 16, find) is None and wide_word_read(0x2D, 0, 20, find) is None
    assert wide_word_read(0x28, 2, 44, find) is None and wide_word_read(0x28, 2, 28, find) is None
    assert wide_word_read(0x28, 2, 0, find) is None


def test_foreach_reads_the_high_word_of_a_wide_current_member():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_finally_regions import D_TAIL, binding
    from recovery.code.wasm.test_wasm_state_methods import field
    LIST = 'System.Collections.Generic.Dictionary<ulong, Game.Thing>'
    exceptions = binding(destructor=[(0x20, 0), (0x28, 2, 4), (0x1A,)] + D_TAIL)
    exceptions['invokes'][14] = dict(params=[0x7F, 0x7F], results=[0x7F])
    base, types = exceptions['signature'], {0: dict(params=[], results=[]), 7: dict(params=[0x7F], results=[0x7F]), **TYPES}
    exceptions.update(signature=lambda fn: dict(params=[0x7F] * 3, results=[0x7F]) if fn == 14 else dict(params=[0x7F] * 3, results=[]) if fn == GET else base(fn),
                      type=types.get, type_index=lambda signature: next((i for i, s in types.items() if s == signature), None))
    usages = {5000: dict(kind='generic-method', metadataMethodIndex=50, methodSpecIndex=1, classArguments=[dict(name='ulong'), dict(name='Game.Thing')], methodArguments=[]),
              5004: dict(kind='generic-method', metadataMethodIndex=51, methodSpecIndex=2, classArguments=[dict(name='ulong'), dict(name='Game.Thing')], methodArguments=[])}

    def plan(word):
        def bind(record, resolved):
            return dict(target=dict(receiverTypeName=LIST, receiverTypeIndex=30, receiverClassArguments=usages[5000]['classArguments']),
                        enumeratorType=LIST + '.Enumerator',
                        current=[dict(identity='uint', storage='uint', type='uint', target='Current.@Key', inlinedAccessor=dict(metadataMethodIndex=52), wideWord=word)],
                        evidence=dict(getEnumerator=dict(metadataMethodIndex=50), moveNext=[dict(metadataMethodIndex=51)]))
        return bind

    fields = {12: field('reference', 'generic:' + LIST, 'Items', LIST), 16: field('uint', 'uint', 'Last', 'uint')}
    options = dict(object_abi=True, exceptions=exceptions, resolve_usage=usages.__getitem__, owner_index=9, call_signatures=types)
    body = encode(scheme([(0x20, 0), (0x20, 2), (0x28, 2, 52), (0x36, 2, 16)]), 6)          # this.Last = (uint)(e.Current.Key >> 32)
    void = dict(identity='void', storage='void', type='void')
    r = lower(body, fields, [], void, enumerator_loop=plan(dict(storage='ulong', shift=32)), **options)
    text = ' '.join(r['source'].split())
    name = [w for w in text.split() if w.startswith('greaEnumerator')][0]
    assert 'unchecked((uint)(' + name + '.@Current.@Key >> 32));' in text and 'this.@Last = ' in text
    current, = [o for o in r['stateIR']['operations'] if o['kind'] == 'enumerator-current']
    assert current['member'] == 'Current.@Key' and current['wideWord'] == dict(storage='ulong', shift=32)
    low = lower(body, fields, [], void, enumerator_loop=plan(dict(storage='ulong', shift=0)), **options)
    assert 'unchecked((uint)(' + name + '.@Current.@Key));' in ' '.join(low['source'].split())
    with pytest.raises(ValueError, match='unsupported word of a wide member'):
        lower(body, fields, [], void, enumerator_loop=plan(dict(storage='ulong', shift=16)), **options)
