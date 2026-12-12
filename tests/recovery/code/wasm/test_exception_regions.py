import pytest

from grea.recovery.code.wasm.wasm_exception_regions import (
    EXCEPTION_REGION, flatten, invoke_import_abi, invoke_signature, rewrite)
from grea.recovery.code.wasm.wasm_record_structures import tree

THREW, WRAPPER, USAGE = 5000, 6000, 7000
FIND, CLEANUP, TEMP, TYPEID, BEGIN, END, RESUME, ALLOCATE, INVOKE_III, INVOKE_II, INVOKE_VIII, WIDE = range(1, 13)
CLASS_SLOT, ASSIGNABLE_SLOT, THROW_SLOT, TARGET_SLOT = 90, 91, 92, 40
CLEAR = [(0x41, THREW), (0x41, 0), (0x36, 2, 0)]
SAVE = lambda local: [(0x41, THREW), (0x28, 2, 0), (0x21, local)]
CALL = lambda index: (0x10, index)
I32 = 0x7F


def binding(**changes):
    roles = {FIND: 'find-matching-catch', CLEANUP: 'find-cleanup', TEMP: 'temp-ret', TYPEID: 'type-id', BEGIN: 'begin-catch',
             END: 'end-catch', RESUME: 'resume', ALLOCATE: 'allocate-exception', WIDE: 'invoke-wide'}
    invokes = {INVOKE_III: dict(params=[I32, I32], results=[I32]), INVOKE_II: dict(params=[I32], results=[I32]),
               INVOKE_VIII: dict(params=[I32, I32, I32], results=[])}
    base = dict(threw=THREW, wrapper=WRAPPER, roles=roles, invokes=invokes,
                helper={CLASS_SLOT: 'catch-class', ASSIGNABLE_SLOT: 'class-assignable'}.get,
                type_index=lambda signature: 9 if signature == dict(params=[I32, I32], results=[I32]) else None)
    return dict(base, **changes)


def pad(handler, class_slot=CLASS_SLOT, pop=True, extra_pop=False):
    # locals: 0 result/exception/wrapper, 1 exception stack, 2 flag and scratch, 3 scratch
    rows = [(0x41, WRAPPER), CALL(FIND), (0x21, 0), CALL(TEMP), (0x41, WRAPPER), CALL(TYPEID), (0x47,), (0x0D, 4),
            (0x20, 0), CALL(BEGIN), (0x21, 0),
            *CLEAR, (0x41, class_slot), (0x41, USAGE), CALL(INVOKE_II), (0x21, 2), *SAVE(3), *CLEAR, (0x20, 3), (0x41, 1), (0x46,), (0x0D, 2),
            (0x20, 0), (0x28, 2, 0), (0x28, 2, 0), (0x21, 3),
            *CLEAR, (0x41, ASSIGNABLE_SLOT), (0x20, 2), (0x20, 3), CALL(INVOKE_III), (0x21, 2), *SAVE(3), *CLEAR,
            (0x20, 3), (0x41, 1), (0x46,), (0x0D, 2), (0x20, 2), (0x45,), (0x0D, 1),
            (0x20, 1), (0x28, 2, 4), (0x21, 2), (0x20, 1), (0x20, 2), (0x41, 2), (0x74,), (0x6A,), (0x20, 0), (0x28, 2, 0), (0x36, 2, 0),
            (0x20, 1), (0x20, 2), (0x41, 1), (0x6A,), (0x36, 2, 4), CALL(END)]
    release = [(0x20, 1), (0x20, 1), (0x28, 2, 4), (0x41, 1), (0x6B,), (0x36, 2, 4)]
    return rows + (release if pop else []) + (release if extra_pop else []) + handler


def method(handler=((0x41, 0), (0x21, 0)), protected=None, rethrow=None, **options):
    protected = protected or [*CLEAR, (0x41, TARGET_SLOT), (0x20, 0), (0x41, 0), CALL(INVOKE_III), (0x21, 0), *SAVE(2), *CLEAR]
    rethrow = rethrow or [(0x41, 4), CALL(ALLOCATE), (0x21, 1), *CLEAR, (0x41, THROW_SLOT), (0x20, 1), (0x41, WRAPPER), (0x41, 0),
                          CALL(INVOKE_VIII), *SAVE(0), *CLEAR, (0x20, 0), (0x41, 1), (0x47,), (0x0D, 1)]
    nodes = [*protected,
             (0x02, [(0x02, [(0x02, [(0x02, [(0x20, 2), (0x41, 1), (0x46,), (0x04, pad(list(handler), **options), []),
                                             (0x20, 0), (0x0F,)], []),
                                     *rethrow], []),
                             CALL(CLEANUP), (0x21, 0), CALL(TEMP), (0x1A,), (0x41, 0), CALL(FIND), (0x1A,)], []),
                     (0x00,)], []),
             (0x20, 0), CALL(RESUME), (0x00,)]
    return flatten(nodes) + [(0x0B,)]


def test_typed_catch_at_its_protected_call_becomes_a_marked_branch():
    regions = []
    code = rewrite(method(), binding(), regions)
    assert regions == [dict(usageAddress=USAGE, tableSlot=TARGET_SLOT)]
    # The call keeps its arguments and becomes an ordinary indirect call of the same table slot and type.
    assert tree(code) == [(EXCEPTION_REGION, 0),
                          (0x04, [(0x20, 0), (0x41, 0), (0x41, TARGET_SLOT), (0x11, 9, 0), (0x21, 0)], [(0x41, 0), (0x21, 0)]),
                          (0x20, 0), (0x0F,)]
    # A method without exception imports is returned unchanged, object and all.
    plain = [(0x20, 0), (0x0F,), (0x0B,)]
    assert rewrite(plain, binding(), regions) is plain and len(regions) == 1


@pytest.mark.parametrize('change', [
    dict(handler=((0x20, 0), (0x21, 3))),                  # handler reads what the call or the pad wrote
    dict(handler=((0x20, 1), (0x1A,))),                    # handler touches the exception stack
    dict(pop=False),                                       # active exception never released
    dict(extra_pop=True),                                  # released twice
    dict(class_slot=ASSIGNABLE_SLOT),                      # another helper in place of the catch class
    dict(rethrow=[(0x41, 1), (0x21, 0), (0x0C, 1)]),       # a class that is not assignable does something else
    dict(protected=[*CLEAR, (0x41, TARGET_SLOT), (0x20, 0), (0x28, 2, 8), (0x41, 0), CALL(INVOKE_III), (0x21, 0), *SAVE(2), *CLEAR]),
    dict(protected=[(0x41, TARGET_SLOT), (0x20, 0), (0x41, 0), CALL(INVOKE_III), (0x21, 0), *SAVE(2), *CLEAR]),   # flag not cleared first
    dict(protected=[*CLEAR, (0x41, TARGET_SLOT), (0x20, 0), (0x41, 0), CALL(WIDE), (0x21, 0), *SAVE(2), *CLEAR]),  # 64-bit split call
])
def test_any_other_use_of_the_exception_imports_is_refused(change):
    with pytest.raises(ValueError, match='shape is not recovered'):
        rewrite(method(**change), binding(), [])


def test_missing_call_type_and_unbalanced_source_are_refused():
    with pytest.raises(ValueError, match='call type is absent'):
        rewrite(method(), binding(type_index=lambda signature: None), [])
    lone = [(0x41, 7), CALL(INVOKE_II), (0x1A,), (0x0B,)]
    with pytest.raises(ValueError, match='shape is not recovered'):
        rewrite(lone, binding(), [])


def test_invoke_letters_give_the_target_and_the_split_import_abi():
    assert invoke_signature('viii') == dict(params=[I32, I32, I32], results=[])
    assert invoke_signature('fid') == dict(params=[I32, 0x7C], results=[0x7D])
    assert invoke_import_abi('iii') == dict(params=[I32, I32, I32], results=[I32])
    # A 64-bit value crosses JavaScript as two i32, in parameters and in the result.
    assert invoke_import_abi('vji') == dict(params=[I32, I32, I32, I32], results=[])
    assert invoke_import_abi('ji') == dict(params=[I32, I32], results=[I32])
    for letters in ('', 'x', 'iv', 'iq'):
        with pytest.raises(ValueError):
            invoke_signature(letters)


def encode(code, locals_prefix='01027f'):
    def leb(value, signed=False):
        out = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            done = (value == 0 and not byte & 0x40) or (value == -1 and byte & 0x40) if signed else value == 0
            out.append(byte | (0 if done else 0x80))
            if done:
                return bytes(out)
    out = bytearray.fromhex(locals_prefix)
    for op, *args in code:
        out.append(op)
        if op in (0x02, 0x03, 0x04):
            out.append(0x40)
        elif op == 0x41:
            out += leb(args[0], True)
        else:
            for value in args:
                out += leb(value)
    return bytes(out)


def test_marked_branch_is_printed_as_try_and_typed_catch():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    text = dict(identity='string', storage='reference', type='string')
    flag = dict(identity='bool', storage='bool', type='bool')
    exists = dict(metadataMethodIndex=70, name='Exists', owner='System.IO.File', static=True, parameters=[dict(text)], result=dict(flag), evidence={})
    usage = lambda address: dict(kind='type-info', type=dict(name='System.Exception' if address == USAGE else 'Game.Other'))
    run = lambda code, resolve=usage, **kw: lower(encode(code), {}, [dict(text, name='path')], dict(flag), static=True, object_abi=True,
                                                 exceptions=binding(), calls={('indirect', TARGET_SLOT, 9): exists}, resolve_usage=resolve, **kw)
    lifted = run(method())
    source = lifted['source']
    assert source.index('try {') < source.index('System.IO.File.@Exists(@path)') < source.index('} catch (System.Exception) {') < source.index('return ')
    assert [(e['catchType'], e['tableSlot'], e['usageAddress']) for e in lifted['stateIR']['operations'] if e['kind'] == 'exception-region'] == [
        ('System.Exception', TARGET_SLOT, USAGE)]
    # A closed generic or unresolved catch class is not printed as a catch clause.
    with pytest.raises(ValueError, match='plain source class'):
        run(method(), resolve=lambda address: dict(kind='type-info', type=dict(name='Game.Box`1<int>', arguments=[dict(name='int')])))
    # Without the binding the imports stay unmapped calls, as before.
    with pytest.raises(ValueError):
        lower(encode(method()), {}, [dict(text, name='path')], dict(flag), static=True, object_abi=True,
              calls={('indirect', TARGET_SLOT, 9): exists}, resolve_usage=usage)
