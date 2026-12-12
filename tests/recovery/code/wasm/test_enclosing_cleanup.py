import pytest

from grea.recovery.code.wasm.wasm_enclosing_cleanup import (
    covers_inner_catches, dispatch_read, enclosing_destructor, outer_path,
)
from grea.recovery.code.wasm.wasm_exception_bindings import relocate_finally_calls
from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION
from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION, _Unsupported


def test_an_enclosing_cleanup_uses_the_surviving_exception_and_selector():
    wrapper, end_catch, destructor = 700, 80, 40
    binding = {
        'wrapper': wrapper,
        'slot_role': lambda slot: 'end-catch' if slot == end_catch else None,
        'function': lambda fn: {'sha256': 'a' * 64} if fn == destructor else None,
    }
    call = lambda kind, *args: ('call', kind, args, None)
    effects = [
        ('clear',), call('find-matching-catch', ('c', wrapper)), call('temp-ret'),
        call('begin-catch', ('res', 1)),  # An earlier handler's result must stay private.
        call('type-id', ('c', wrapper)), ('assume', ('typeid', 2, wrapper), True),
        call('begin-catch', ('res', 1)), ('store', 0x36, ('fp', 16), ('ld', 0x28, ('res', 6))),
        ('clear',), call('invoke', ('c', end_catch)), ('clear',), ('assume', ('threw', 0), False),
        ('call', destructor, (('fp', 16),), (0x10, destructor)),
    ]

    def recover(stream):
        return outer_path(stream, 1, 2, 4, 'destructor', binding)

    fact = recover(effects)
    proof = enclosing_destructor([({'outerCleanup': fact},)], binding)
    assert proof == {'frameObject': 16, 'destructorSha256': 'a' * 64}
    # A stale SSA definition, a different end-catch slot or an extra native write
    # cannot be represented by the verified outer handler.
    for position, other in [
        (5, ('assume', ('typeid', 3, wrapper), True)),
        (6, call('begin-catch', ('res', 3))),
        (9, call('invoke', ('c', end_catch + 1))),
    ]:
        with pytest.raises(_Unsupported):
            recover([*effects[:position], other, *effects[position + 1:]])
    with pytest.raises(_Unsupported):
        recover([*effects[:-1], effects[7], effects[-1]])
    with pytest.raises(_Unsupported):
        enclosing_destructor([({'outerCleanup': fact},), ({'outerCleanup': dict(fact, frameObject=24)},)], binding)


def test_typed_catch_must_be_inside_its_unique_proved_cleanup():
    proof = {'frameObject': 16, 'destructorSha256': 'a' * 64}
    cleanup = {'frameObject': 16, 'destructor': {'sha256': 'a' * 64}}
    catches = [{'enclosingCleanup': proof}]
    handler = [(EXCEPTION_REGION, 0), (0x04,), (0x0b,)]
    outer = [(FINALLY_REGION, 0, 'fault'), (0x02,)]
    end = [(0x0b,), (0x0b,)]
    assert covers_inner_catches(outer + handler + end, catches, [cleanup])
    assert not covers_inner_catches(handler + outer + end, catches, [cleanup])
    assert not covers_inner_catches(outer + handler + end, catches, [cleanup, cleanup])
    assert not covers_inner_catches(outer + handler + end, catches, [dict(cleanup, frameObject=24)])


def test_sibling_cleanups_can_reuse_the_frame_slot_and_destructor():
    cleanup = {'frameObject': 16, 'destructor': {'sha256': 'a' * 64}}
    catches = [{'enclosingCleanup': {'frameObject': 16, 'destructorSha256': 'a' * 64}}]
    handler = [(EXCEPTION_REGION, 0), (0x04,), (0x0b,)]
    first = [(FINALLY_REGION, 0), (0x02,)]
    second = [(FINALLY_REGION, 1), (0x02,)]
    end = [(0x0b,), (0x02,), (0x0b,)]
    assert covers_inner_catches(first + handler + end + second + end + [(0x0b,)], catches, [cleanup, cleanup])
    assert not covers_inner_catches(first + second + handler + end + end + [(0x0b,)], catches, [cleanup, cleanup])


def test_removed_handler_results_are_only_read_by_the_matching_outer_dispatch():
    binding = {'wrapper': 700, 'roles': {5: 'find-matching-catch', 6: 'begin-catch', 7: 'temp-ret', 8: 'type-id'}}
    ex = [(0x41, 700), (0x10, 5), (0x21, 2), (0x20, 2), (0x10, 6)]
    assert dispatch_read(ex, 3, {2}, binding)
    assert not dispatch_read([(0x41, 42), *ex[1:]], 3, {2}, binding)
    assert not dispatch_read(ex[:-1] + [(0x10, 80)], 3, {2}, binding)
    selector = [(0x10, 7), (0x21, 4), (0x41, 700), (0x10, 8), (0x20, 4), (0x46,), (0x0d, 0)]
    assert dispatch_read(selector, 4, {1}, binding)
    assert not dispatch_read(selector, 4, {1, 2}, binding)
    assert not dispatch_read(selector[:-1] + [(0x1a,)], 4, {1}, binding)


def test_cleanup_calls_are_relocated_with_their_source_identity_and_caller_signature():
    abi = {'params': [0x7f], 'results': []}
    body = {'typeSignature': abi, 'sha256': 'd' * 64}
    source = {'function': {30: body}.get, 'slot_body': {90: body}.get, 'type': {1: abi}.get}
    caller = {'slot_identity': {90: ('foreign', 'source', 30)}.get, 'type_index': lambda s: 8 if s == abi else None}

    def relocate(rows, slot=90):
        return relocate_finally_calls(rows, 'source', 'caller', {'source': source, 'caller': caller}, lambda *_: slot)

    for rows in ([(0x20, 0), (0x10, 30)], [(0x20, 0), (0x41, 90), (0x11, 1, 0)]):
        translated, evidence = relocate(rows)
        assert translated == [(0x20, 0), (0x41, 90), (0x11, 8, 0)]
        assert evidence == [dict(originalInstruction=list(rows[-1]), tableSlot=90, callerTypeIndex=8, targetSha256='d' * 64)]
    assert relocate([(0x10, 30)], slot=None) is None
    assert relocate([(0x10, 30)], slot=91) is None
    assert relocate([(0x41, 90), (0x11, 2, 0)]) is None
    assert relocate([(0x41, 90), (0x11, 1, 1)]) is None
    assert relocate([(0x20, 0), (0x11, 1, 0)]) is None
    assert relocate([(0x23, 0), (0x10, 30)]) is None
