import pytest

from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION, rewrite
from grea.recovery.code.wasm.wasm_state_ir import local_webs

TH, W = 9000, 7000                      # the thrown flag and the wrapper type_info
FIND, TEMP, CLEANUP, BEGIN, RESUME, TYPEID = 0, 1, 4, 6, 7, 8
INVOKE_V, INVOKE_II, INVOKE_VII, END_CATCH = 5, 3, 11, 13
DESTRUCTOR, RETHROW, TERMINATE = 200, 150, 80
SIGNATURES = {FIND: ([0x7F], [0x7F]), TEMP: ([], [0x7F]), CLEANUP: ([], [0x7F]), BEGIN: ([0x7F], [0x7F]), RESUME: ([0x7F], []),
              TYPEID: ([0x7F], [0x7F]), INVOKE_V: ([0x7F], []), INVOKE_II: ([0x7F, 0x7F], [0x7F]), INVOKE_VII: ([0x7F, 0x7F, 0x7F], []),
              END_CATCH: ([], []), DESTRUCTOR: ([0x7F], [0x7F]), RETHROW: ([0x7F], []), TERMINATE: ([], []), 90: ([0x7F], []), 91: ([0x7F, 0x7F], [])}
TYPES = {0: dict(params=[], results=[]), 3: dict(params=[0x7F, 0x7F], results=[]), 7: dict(params=[0x7F], results=[0x7F])}
CLEAR = [(0x41, TH), (0x41, 0), (0x36, 2, 0)]
# D: this.done = true (through the first capture), then rethrow a pending exception.
D_BODY = [(0x20, 0), (0x28, 2, 4), (0x28, 2, 0), (0x21, 1), (0x20, 1), (0x41, 1), (0x3A, 0, 140)]
D_TAIL = [(0x20, 0), (0x28, 2, 0), (0x21, 1), (0x20, 1), (0x04,), (0x20, 1), (0x10, RETHROW), (0x00,), (0x0B,), (0x20, 0), (0x0F,), (0x0B,)]


def binding(destructor=D_BODY + D_TAIL, slots=None, **extra):
    slots = slots or {77: DESTRUCTOR, 262: END_CATCH}
    roles = {FIND: 'find-matching-catch', TEMP: 'temp-ret', CLEANUP: 'find-cleanup', BEGIN: 'begin-catch', RESUME: 'resume',
             TYPEID: 'type-id', END_CATCH: 'end-catch'}
    return dict(threw=TH, wrapper=W, roles=roles,
                invokes={INVOKE_V: dict(params=[], results=[]), INVOKE_II: dict(params=[0x7F], results=[0x7F]), INVOKE_VII: dict(params=[0x7F, 0x7F], results=[])},
                signature=lambda fn: dict(params=SIGNATURES[fn][0], results=SIGNATURES[fn][1]) if fn in SIGNATURES else None,
                type=TYPES.get, type_index=lambda signature: next((i for i, s in TYPES.items() if s == signature), None),
                slot_function=slots.get, slot_role=lambda slot: roles.get(slots.get(slot)),
                function=lambda fn: dict(code=destructor, locals=(0x7F,), typeSignature=dict(params=[0x7F], results=[0x7F]), sha256='d' * 64)
                if fn == DESTRUCTOR else None, **extra)


def method(protected=None, pad_extra=(), after_try=()):
    """void M(this) { capture this; try { call(this) } finally { D } }  with fp in local 2, flags in 3 and 5, exception in 4."""
    protected = protected or (CLEAR + [(0x41, 50), (0x20, 0), (0x41, 0), (0x10, INVOKE_VII), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR)
    return _distinct([(0x23, 0), (0x41, 32), (0x6B,), (0x21, 2), (0x20, 2), (0x24, 0),
             (0x02,), (0x02,),
             (0x20, 2), (0x20, 0), (0x36, 2, 28),                               # fp[28] = this
             (0x20, 2), (0x20, 2), (0x41, 28), (0x6A,), (0x36, 2, 8),           # lambda { &this }
             (0x20, 2), (0x41, 0), (0x36, 2, 16),                               # F.exception = null
             (0x20, 2), (0x20, 2), (0x28, 2, 8), (0x36, 2, 20)]                 # F.captures = lambda
            + list(protected) +
            [(0x20, 3), (0x41, 1), (0x46,), (0x04,),
             (0x41, W), (0x10, FIND), (0x21, 4),
             (0x10, TEMP), (0x41, W), (0x10, TYPEID), (0x47,), (0x0D, 2),       # a foreign exception: clean up and resume
             (0x20, 2), (0x20, 4), (0x10, BEGIN), (0x28, 2, 0), (0x36, 2, 16)]  # F.exception = wrapper->ex
            + list(pad_extra) + CLEAR +
            [(0x41, 262), (0x10, INVOKE_V), (0x41, TH), (0x28, 2, 0), (0x21, 5)] + CLEAR +
            [(0x20, 5), (0x41, 1), (0x46,), (0x0D, 1),
             (0x0B,)]
            + list(after_try) +
            [(0x20, 2), (0x41, 16), (0x6A,), (0x10, DESTRUCTOR), (0x1A,),
             (0x20, 2), (0x41, 32), (0x6A,), (0x24, 0), (0x0F,),
             (0x0B,),
             (0x10, CLEANUP), (0x21, 4), (0x10, TEMP), (0x1A,),
             (0x0B,)]
            + CLEAR + [(0x41, 77), (0x20, 2), (0x41, 16), (0x6A,), (0x10, INVOKE_II), (0x1A,), (0x41, TH), (0x28, 2, 0), (0x21, 5)] + CLEAR +
            [(0x20, 5), (0x41, 1), (0x47,), (0x04,), (0x20, 4), (0x10, RESUME), (0x00,), (0x0B,),
             (0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE), (0x00,),
             (0x0B,)])


def _distinct(rows):
    # Decoded instructions are separate objects; equal literals in this file are not.
    return [tuple(list(r)) for r in rows]


def test_destructor_at_frame_base_still_requires_the_frame_operand_and_a_dropped_result():
    from grea.recovery.code.wasm.wasm_finally_regions import _destructor_call, _Unsupported
    direct=[(0x20,2),(0x10,DESTRUCTOR),(0x1a,)]
    assert _destructor_call(direct,1,2)==(0,0,3)
    for rows in ([(0x20,1),*direct[1:]], [*direct[:2],(0x21,3)]):
        with pytest.raises(_Unsupported):
            _destructor_call(rows,1,2)


LOCALS = (0x7F, 0x7F, 0x7F, 0x7F)       # locals 2..5; parameters are this and the MethodInfo
EXPECTED = [(0x23, 0), (0x41, 32), (0x6B,), (0x21, 2), (0x20, 2), (0x24, 0),
            (0x20, 2), (0x20, 0), (0x36, 2, 28),
            (FINALLY_REGION, 0),
            (0x02,), (0x20, 0), (0x41, 0), (0x41, 50), (0x11, 3, 0), (0x0B,),
            (0x02,), (0x20, 2), (0x41, 28), (0x6A,), (0x28, 2, 0), (0x21, 6), (0x20, 6), (0x41, 1), (0x3A, 0, 140), (0x0B,),
            (0x20, 2), (0x41, 32), (0x6A,), (0x24, 0), (0x0F,),
            (0x0B,)]


def run(code, **options):
    regions = []
    out, locals_ = rewrite(code, LOCALS, 2, binding(**options), regions, local_webs)
    return [tuple(r) for r in out], locals_, regions


def test_try_finally_is_rebuilt_from_the_finally_object_and_its_destructor():
    out, locals_, regions = run(method())
    assert out == EXPECTED and locals_ == LOCALS + (0x7F,)
    assert regions == [dict(frameObject=16, protectedCalls=1, destructor=dict(functionIndex=DESTRUCTOR, sha256='d' * 64),
                            rethrowFunction=dict(functionIndex=RETHROW), captures=[28])]


def test_normal_exception_flag_can_join_two_invoke_captures():
    def invoke(slot):
        return CLEAR + [(0x41, slot), (0x20, 0), (0x41, 0), (0x10, INVOKE_VII),
                        (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR

    def source(alternative):
        return method(protected=[(0x20, 0), (0x04,), *invoke(50), (0x05,), *alternative, (0x0B,)])

    out, _, regions = run(source(invoke(51)))
    assert regions[0]['protectedCalls'] == 2 and regions[0]['normalFlagDataflow']
    assert (FINALLY_REGION, 0) in out
    assert (0x41, TH) not in out and (0x21, 3) not in out
    original = source([(0x41, 1), (0x21, 3)])
    assert run(original) == (original, LOCALS, [])


def test_normal_flag_analysis_prunes_dead_dispatch_reads_and_rejects_live_reads():
    from grea.recovery.code.wasm.wasm_exception_regions import flatten
    from grea.recovery.code.wasm.wasm_finally_regions import _fold_normal_flag_captures, _Unsupported

    flag = tuple([0x21, 3])
    unbound = tuple([0x20, 3])
    nodes = [(0x41, 0), flag, (0x20, 3), (0x04, [unbound, (0x1A,)], []), (0x01,)]
    assert flatten(_fold_normal_flag_captures(nodes.copy(), {id(flag)}, local_webs, binding())) == [(0x01,)]
    call = [(0x41, 0), flag, unbound, (0x10, 90)]
    verified = binding(unused_frame_parameter=lambda fn, index: fn == 90 and index == 0)
    assert _fold_normal_flag_captures(call.copy(), {id(flag)}, local_webs, verified) == [(0x41, 0), (0x10, 90)]
    with pytest.raises(_Unsupported):
        _fold_normal_flag_captures(call.copy(), {id(flag)}, local_webs, binding())
    mixed = [(0x20, 0), (0x04, [(0x41, 0), flag], [(0x41, 1), tuple([0x21, 3])]), unbound, (0x1A,)]
    with pytest.raises(_Unsupported):
        _fold_normal_flag_captures(mixed, {id(flag)}, local_webs, binding())


def test_finally_pad_uses_a_separate_copy_of_the_same_destructor():
    base = method()
    close = next(i+4 for i in range(len(base)-4)
                 if base[i:i+5] == [(0x20,5),(0x41,1),(0x46,),(0x0d,1),(0x0b,)])
    call = [(0x20,2),(0x41,16),(0x6a,),(0x10,DESTRUCTOR),(0x1a,)]

    def split(copy=call, normal=base[close:]):
        return _distinct(base[:close] + copy + [(0x00,)] + normal)

    def prove_rethrow(segment, rows, *, rethrow):
        if segment is None and rethrow and rows == [(0x10,RETHROW)]:
            return [], dict(functionIndex=RETHROW)

    output, locals_, regions = run(split(), fault_call=prove_rethrow)
    assert output == EXPECTED and locals_ == LOCALS + (0x7f,)
    assert regions[0]['normalCleanupCopy'] and regions[0]['destructor']['functionIndex'] == DESTRUCTOR
    assert run(split()) == (split(), LOCALS, [])
    for invalid in (
        split(copy=[call[0],(0x41,20),*call[2:]]),
        split(normal=[base[close],*call,*base[close+1:]]),
        split(normal=[*base[close:close+4],(0x10,90),*base[close+5:]]),
    ):
        assert run(invalid, fault_call=prove_rethrow) == (invalid, LOCALS, [])


def test_separate_pad_and_multiple_normal_copies_require_proven_exits():
    release = [(0x20, 2), (0x41, 16), (0x6A,), (0x10, DESTRUCTOR), (0x1A,)]
    restore = [(0x20, 2), (0x41, 32), (0x6A,), (0x24, 0)]

    def source(effect=()):
        early = [(0x20, 0), (0x04,), *release, *effect, *restore, (0x0F,), (0x0B,)]
        body = method(after_try=early)
        split = next(i + 4 for i in range(len(body) - 4) if body[i:i + 5] ==
                     [(0x20, 5), (0x41, 1), (0x46,), (0x0D, 1), (0x0B,)])
        return _distinct([*body[:split], *release, (0x00,), *body[split:]])

    def prove_rethrow(segment, rows, *, rethrow):
        if segment is None and rethrow and rows == [(0x10, RETHROW)]:
            return [], dict(functionIndex=RETHROW)

    out, _, regions = run(source(), fault_call=prove_rethrow)
    assert regions[0]['normalCleanupCopy'] and regions[0]['earlyExits'] == 1
    assert (0x10, DESTRUCTOR) not in out
    invalid = source([(0x20, 0), (0x10, 90)])
    assert run(invalid, fault_call=prove_rethrow) == (invalid, LOCALS, [])


def test_indirect_cleanup_copy_requires_the_exact_table_abi_and_selector():
    from grea.recovery.code.wasm.wasm_finally_regions import _normal_cleanup_copy, _Unsupported

    call = (0x11,7,0)
    native = [(0x20,2),(0x41,16),(0x6a,),(0x41,77),(0x24,3),(0x41,77),call,(0x1a,)]
    facts = binding(cleanupDispatchGlobal=3)
    assert _normal_cleanup_copy(native,call,2,16,('slot',77),facts) is call
    for i, bad in ((4,(0x24,2)), (5,(0x41,76)), (6,(0x11,3,0)), (6,(0x11,7,1))):
        with pytest.raises(_Unsupported):
            _normal_cleanup_copy([*native[:i],bad,*native[i+1:]],call,2,16,('slot',77),facts)


def test_protected_call_may_reuse_a_flag_as_a_proven_dead_incoming_argument():
    from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter

    # A previous capture of THREW in local 5 is the last argument of a protected call.
    capture = CLEAR + [(0x41, TH), (0x28, 2, 0), (0x21, 5)]
    proof = dict(tableSlot=50, typeIndex=3, functionIndex=90, wasmParameterIndex=1,
                 segmentSha256='e' * 64, sha256='a' * 64)

    def recover(callee, slot=(0x41, 50), arguments=((0x20, 0), (0x20, 5))):
        def verify(slot, signature, index):
            if (slot, signature, index) == (50, 3, 1) and unused_entry_parameter(callee, index, branch_joins=True):
                return proof

        call = CLEAR + [slot, *arguments, (0x10, INVOKE_VII), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR
        code = method(protected=capture + call)
        regions = []
        out, _ = rewrite(code, LOCALS, 2, dict(binding(), unused_slot_parameter=verify), regions, local_webs)
        return code, list(map(tuple, out)), regions

    # Callee overwrites its second parameter and reads the new value.
    dead = bytes.fromhex('00 41 10 21 01 20 01 1a 0b')
    _, result, regions = recover(dead)
    assert result == EXPECTED and regions[0]['unusedFlagArguments'] == [proof]
    live = bytes.fromhex('00 20 01 1a 41 10 21 01 0b')
    for code, result, regions in (recover(live), recover(dead, slot=(0x20, 1)),
                                  recover(dead, arguments=((0x20, 5), (0x20, 0)))):
        assert result == code and regions == []


def test_fault_cleanup_only_runs_for_a_stored_managed_exception():
    from grea.recovery.code.wasm.wasm_exception_bindings import fault_call
    get, load = (0x20, 0), (0x28, 2, 0)
    body = [get, load, (0x04,), get, (0x41, 4), (0x6a,), (0x21, 1),
            (0x20, 1), load, load, (0x20, 1), (0x10, 91),
            get, load, (0x10, RETHROW), (0x00,), (0x0b,), get, (0x0f,), (0x0b,)]
    dead = dict(functionIndex=91, wasmParameterIndex=1, sha256='a' * 64, segmentSha256='local')
    raise_proof = dict(functionIndex=RETHROW, sha256='b' * 64)

    def recover(rows, **overrides):
        made = binding(destructor=rows)
        made.update(unused_trailing_argument=lambda fn: dead if fn == 91 else None,
                    rethrow=lambda fn: raise_proof if fn == RETHROW else None)
        made.update(overrides)
        made['fault_call'] = lambda owner, call, rethrow=False: fault_call(owner, call, {'local': made}, 'local', rethrow=rethrow)
        return lowered(method(), made)

    out, _, regions = recover(body)
    assert (FINALLY_REGION, 0, 'fault') in out
    assert [(0x20, 2), (0x41, 28), (0x6a,), load, (0x41, 0), (0x10, 91)] == out[out.index((0x10, 91))-5:out.index((0x10, 91))+1]
    assert regions[0]['cleanupCall'] == dead and regions[0]['handler'] == 'fault'
    assert regions[0]['rethrowFunction'] == dict(raise_proof, segmentSha256='local')
    for invalid in (body[:12] + [(0x10, TERMINATE)] + body[12:],
                    body[:13] + [(0x28, 2, 4)] + body[14:],
                    body[:-3] + [(0x10, TERMINATE)] + body[-3:]):
        assert recover(invalid)[2] == []
    assert recover(body, unused_trailing_argument=lambda _: None)[2] == []
    assert recover(body, rethrow=lambda _: None)[2] == []


def test_rethrow_through_its_table_slot_and_inlined_protected_code():
    # The destructor may rethrow through a table slot.
    indirect = D_BODY + D_TAIL[:6] + [(0x41, 88), (0x11, 0, 0)] + D_TAIL[7:]
    out, _, regions = run(method(), destructor=indirect)
    assert out == EXPECTED and regions[0]['rethrowFunction'] == dict(tableSlot=88)
    # A protected call inlined into code that cannot throw still leaves its flag test behind.
    inert = (CLEAR + [(0x20, 0), (0x28, 2, 12), (0x21, 5), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR
             + [(0x20, 3), (0x41, 1), (0x46,), (0x04,), (0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE), (0x00,), (0x0B,)])
    out, _, _ = run(method(protected=inert + method()[23:36]))
    # Statements before the first protected call cannot reach the finally block: they stay in front of the try.
    at = EXPECTED.index((FINALLY_REGION, 0))
    assert out == EXPECTED[:at] + [(0x20, 0), (0x28, 2, 12), (0x21, 5)] + EXPECTED[at:]


def test_an_invoke_of_a_bound_runtime_helper_slot_calls_the_helper():
    regions = []
    helper = dict(binding(), runtime_helper=lambda slot, type_index: 91 if (slot, type_index) == (50, 3) else None)
    out, _ = rewrite(method(), LOCALS, 2, helper, regions, local_webs)
    at = EXPECTED.index((0x41, 50))
    assert [tuple(r) for r in out] == EXPECTED[:at] + [(0x10, 91)] + EXPECTED[at + 2:] and len(regions) == 1


def test_anything_outside_the_scheme_leaves_the_method_untouched():
    cases = dict(
        extra_effect_on_the_thrown_path=method(pad_extra=[(0x20, 0), (0x10, 90)]),
        exception_stored_elsewhere=[(0x36, 2, 24) if r == (0x36, 2, 16) and i > 40 else r for i, r in enumerate(method())],
        second_destructor_call=method(after_try=[(0x20, 2), (0x41, 16), (0x6A,), (0x10, DESTRUCTOR), (0x1A,)]),
        return_inside_the_try=method(protected=method()[23:36] + [(0x20, 0), (0x45,), (0x04,), (0x0F,), (0x0B,)]),
    )
    for name, code in cases.items():
        out, locals_, regions = run(code)
        assert (out, locals_, regions) == ([tuple(r) for r in code], LOCALS, []), name
    # The cleanup must run this destructor, and end_catch must be the import behind its slot.
    for slots in ({77: 999, 262: END_CATCH}, {77: DESTRUCTOR, 262: 999}):
        assert run(method(), slots=slots)[2] == []
    # A destructor with its own frame, or one that returns early, is not inlined.
    for body in ([(0x23, 0), (0x1A,)] + D_BODY, D_BODY + [(0x20, 1), (0x04,), (0x20, 0), (0x0F,), (0x0B,)]):
        assert run(method(), destructor=body + D_TAIL)[2] == []
    # F's own slots belong to the scheme inside the region.
    touching = method()[23:36] + [(0x20, 2), (0x28, 2, 16), (0x1A,)]
    assert run(method(protected=touching))[2] == []


# ---------------------------------------------------------------------------------------------------------
# Several regions, destructors behind table slots, flag reads that can only be zero.

OUTER = 201                             # a second destructor, behind slot 78
INVOKE_III = 14


def wide(destructor=D_BODY + D_TAIL, **extra):
    made = binding(destructor=destructor, slots={77: DESTRUCTOR, 78: OUTER, 262: END_CATCH})
    made['invokes'][INVOKE_III] = dict(params=[0x7F, 0x7F], results=[0x7F])
    plain, body = made['signature'], made['function']
    made.update(signature=lambda fn: dict(params=[0x7F], results=[0x7F]) if fn == OUTER else plain(fn),
                function=lambda fn: body(DESTRUCTOR) if fn == OUTER else body(fn), **extra)
    return made


def call(slot, flag=3):
    return CLEAR + [(0x41, slot), (0x20, 0), (0x41, 0), (0x10, INVOKE_VII), (0x41, TH), (0x28, 2, 0), (0x21, flag)] + CLEAR


def construct(frame_object, lambda_object, captured=28):
    fp = (0x20, 2)
    return [fp, fp, (0x41, captured), (0x6A,), (0x36, 2, lambda_object),
            fp, (0x41, 0), (0x36, 2, frame_object),
            fp, fp, (0x28, 2, lambda_object), (0x36, 2, frame_object + 4)]


def release(frame_object, slot):
    """Run a destructor on a cleanup path: `D(&F)` through its slot; if that throws, terminate."""
    return (CLEAR + [(0x41, slot), (0x20, 2), (0x41, frame_object), (0x6A,), (0x10, INVOKE_II), (0x1A,), (0x41, TH), (0x28, 2, 0), (0x21, 5)] + CLEAR
            + [(0x20, 5), (0x41, 1), (0x46,), (0x04,), (0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE), (0x00,), (0x0B,)])


def catch(frame_object, slots, leave):
    """if (flag == 1) { the landing pad of a call inside the try of F; `slots` are the destructors to run for an
    exception that passes through, innermost first }. Control leaves the `if` towards F's destructor call."""
    foreign = [row for slot_frame in slots for row in release(*slot_frame)] + [(0x20, 4), (0x10, RESUME), (0x00,)]
    return ([(0x20, 3), (0x41, 1), (0x46,), (0x04,),
             (0x41, W), (0x10, FIND), (0x21, 4),
             (0x10, TEMP), (0x41, W), (0x10, TYPEID), (0x47,), (0x04,)] + foreign + [(0x0B,),
             (0x20, 2), (0x20, 4), (0x10, BEGIN), (0x28, 2, 0), (0x36, 2, frame_object)]
            + CLEAR + [(0x41, 262), (0x10, INVOKE_V), (0x41, TH), (0x28, 2, 0), (0x21, 5)] + CLEAR +
            [(0x20, 5), (0x41, 1), (0x46,), (0x04,), (0x10, CLEANUP), (0x21, 4), (0x10, TEMP), (0x1A,)] + foreign + [(0x0B,)]
            + list(leave) + [(0x0B,)])


HEAD = [(0x23, 0), (0x41, 64), (0x6B,), (0x21, 2), (0x20, 2), (0x24, 0), (0x20, 2), (0x20, 0), (0x36, 2, 28)]
TAIL = [(0x20, 2), (0x41, 64), (0x6A,), (0x24, 0), (0x0B,)]
FINALLY_BODY = lambda local: [(0x20, 2), (0x41, 28), (0x6A,), (0x28, 2, 0), (0x21, local), (0x20, local), (0x41, 1), (0x3A, 0, 140)]


def lowered(code, made=None, locals_=LOCALS):
    regions = []
    out, new = rewrite(_distinct(code), locals_, 2, made or wide(), regions, local_webs)
    return [tuple(r) for r in out], new, regions


def test_consecutive_regions_reuse_the_same_frame_slots():
    direct = lambda: [(0x20, 2), (0x41, 16), (0x6A,), (0x10, DESTRUCTOR), (0x1A,)]
    one = lambda slot: construct(16, 8) + call(slot) + catch(16, [(16, 77)], []) + direct()
    code = HEAD + one(50) + [(0x20, 0), (0x41, 7), (0x36, 2, 12)] + one(51) + TAIL
    out, locals_, regions = lowered(code)
    region = lambda number, slot, local: ([(FINALLY_REGION, number), (0x02,), (0x20, 0), (0x41, 0), (0x41, slot), (0x11, 3, 0), (0x0B,),
                                           (0x02,)] + FINALLY_BODY(local) + [(0x0B,)])
    assert out == HEAD + region(0, 50, 6) + [(0x20, 0), (0x41, 7), (0x36, 2, 12)] + region(1, 51, 7) + TAIL
    assert locals_ == LOCALS + (0x7F, 0x7F) and [r['frameObject'] for r in regions] == [16, 16] and regions[0] == regions[1]
    # The second region may not run the first one's exception through another object.
    wrong = HEAD + one(50) + construct(16, 8) + call(51) + catch(16, [(40, 77)], []) + direct() + TAIL
    assert lowered(wrong)[2] == []


def test_a_destructor_called_through_its_table_slot():
    one = lambda through: construct(16, 8) + call(50) + catch(16, [(16, 77)], []) + [(0x20, 2), (0x41, 16), (0x6A,)] + through + [(0x1A,)]
    expected = (HEAD + [(FINALLY_REGION, 0), (0x02,), (0x20, 0), (0x41, 0), (0x41, 50), (0x11, 3, 0), (0x0B,), (0x02,)] + FINALLY_BODY(6) + [(0x0B,)] + TAIL)
    # The slot alone, and the slot first written to a global for the other module's trampoline.
    for through in ([(0x41, 77), (0x11, 7, 0)], [(0x41, 77), (0x24, 3), (0x41, 77), (0x11, 7, 0)]):
        out, _, regions = lowered(HEAD + one(through) + TAIL)
        assert out == expected and regions[0]['destructor'] == dict(tableSlot=77, sha256='d' * 64)
    # The cleanup path must run the function behind that slot.
    assert lowered(HEAD + one([(0x41, 78), (0x11, 7, 0)]) + TAIL, wide(slot_identity=lambda slot: ('fn', {77: DESTRUCTOR, 78: OUTER}[slot])))[2] == []
    # A body that lives in the other module is used only when it calls nothing: its indices mean nothing here.
    foreign = lambda body: wide(slot_body=lambda slot: dict(code=body + D_TAIL, locals=(0x7F,), typeSignature=dict(params=[0x7F], results=[0x7F]),
                                                             sha256='e' * 64, foreign='f' * 64))
    out, _, regions = lowered(HEAD + one([(0x41, 77), (0x11, 7, 0)]) + TAIL, foreign(D_BODY))
    assert out == expected and regions[0]['destructor'] == dict(tableSlot=77, segmentSha256='f' * 64, sha256='e' * 64)
    assert lowered(HEAD + one([(0x41, 77), (0x11, 7, 0)]) + TAIL, foreign(D_BODY + [(0x41, 1), (0x10, 90)]))[2] == []


def test_nested_regions_run_their_destructors_inside_out():
    # try { try { call } finally { D(F at 16) } } finally { D'(F' at 40) }: the inner destructor call is itself a
    # protected call of the outer region, and a foreign exception at the inner call runs both destructors.
    outer_call = [(0x20, 2), (0x41, 40), (0x6A,), (0x10, OUTER), (0x1A,)]
    inner_release = (CLEAR + [(0x41, 77), (0x20, 2), (0x41, 16), (0x6A,), (0x10, INVOKE_II), (0x1A,), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR)
    def nested(inner_foreign=((16, 77), (40, 78))):
        return (HEAD + construct(40, 32) + construct(16, 8)
                + call(50) + catch(16, list(inner_foreign), [])
                + inner_release + catch(40, [(40, 78)], [])
                + outer_call + TAIL)
    out, locals_, regions = lowered(nested())
    assert out == (HEAD + [(FINALLY_REGION, 1), (0x02,),
                           (FINALLY_REGION, 0), (0x02,), (0x20, 0), (0x41, 0), (0x41, 50), (0x11, 3, 0), (0x0B,),
                           (0x02,)] + FINALLY_BODY(6) + [(0x0B,),
                           (0x0B,), (0x02,)] + FINALLY_BODY(7) + [(0x0B,)] + TAIL)
    assert [(r['frameObject'], r['protectedCalls'], r['destructor']) for r in regions] == [
        (16, 1, dict(tableSlot=77, sha256='d' * 64)), (40, 1, dict(functionIndex=OUTER, sha256='d' * 64))]
    # A foreign exception at the inner call that skipped a destructor, or ran them outside in, is not this scheme.
    for order in ([(16, 77)], [(40, 78), (16, 77)], [(16, 78), (40, 78)]):
        assert lowered(nested(order))[2] == []


def test_retained_exception_selector_is_consistent_after_cleanup():
    # The foreign path runs its destructor, then tests the same selector again.
    pad = catch(16,[(16,77)],[])
    ending = [(0x20,2),(0x41,16),(0x6a,),(0x10,DESTRUCTOR),(0x1a,)]
    def check(rows):
        return lowered(HEAD+construct(16,8)+call(50)+rows+ending+TAIL,locals_=LOCALS+(0x7f,))
    reference, _, proof = check(pad)
    assert proof
    def repeated(wrapper=W, selector=(0x20,6), comparison=0x46):
        rows=list(pad)
        rows.insert(rows.index((0x10,TEMP))+1,(0x22,6))
        at=rows.index((0x10,RESUME))-1
        return rows[:at]+[selector,(0x41,wrapper),(0x10,TYPEID),(comparison,),
                          (0x04,),(0x00,),(0x0b,)]+rows[at:]
    matched,_,details=check(repeated())
    assert matched==reference and details==proof
    for altered in (repeated(W+4),repeated(selector=(0x10,TEMP)),repeated(comparison=0x47)):
        assert check(altered)[2]==[]


def test_a_flag_read_that_can_only_be_zero_is_folded_through_control_flow():
    pad = [(0x20, 3), (0x41, 1), (0x46,), (0x04,), (0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE), (0x00,), (0x0B,)]
    reread = [(0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR
    # A protected call was replaced by its inlined, non-throwing body: `if (this) local = 0`.
    inlined = [(0x20, 0), (0x04,), (0x41, 0), (0x21, 5), (0x0B,)]
    out, _, regions = run(method(protected=CLEAR + inlined + reread + pad + method()[23:36]))
    at = EXPECTED.index((0x02,)) + 1
    assert out == EXPECTED[:at] + inlined + EXPECTED[at:] and len(regions) == 1
    # A call between the clear and the read may have set the flag; so may a loop that comes back after one.
    for unknown in ([(0x20, 0), (0x10, 90)],
                    [(0x03,), (0x20, 0), (0x04,), (0x20, 0), (0x10, 90), (0x0C, 1), (0x0B,), (0x0B,)]):
        code = method(protected=CLEAR + unknown + reread + pad + method()[23:36])
        assert run(code) == ([tuple(r) for r in code], LOCALS, [])


def test_frame_addresses_written_as_a_subtraction_get_the_usual_spelling():
    from grea.recovery.code.wasm.wasm_finally_regions import _frame_addresses
    head = [(0x23, 0), (0x41, -64), (0x6A,), (0x21, 2), (0x20, 2), (0x24, 0)]
    code = head + [(0x20, 2), (0x41, -64), (0x6B,), (0x42, 0), (0x37, 3, 0),          # fp[64..72] = 0
                   (0x20, 2), (0x41, -64), (0x6B,), (0x28, 2, 4), (0x1A,),            # load fp[68]
                   (0x20, 2), (0x41, -72), (0x6B,), (0x20, 0), (0x36, 2, 0),          # fp[72] = this: the address stays
                   (0x20, 2), (0x41, 8), (0x6B,), (0x1A,),                            # fp - 8 is not a frame slot
                   (0x20, 2), (0x41, -64), (0x6B,), (0x24, 0), (0x0B,)]
    assert _frame_addresses(code, 2) == head + [
        (0x20, 2), (0x42, 0), (0x37, 3, 64), (0x20, 2), (0x28, 2, 68), (0x1A,),
        (0x20, 2), (0x41, 72), (0x6A,), (0x20, 0), (0x36, 2, 0),
        (0x20, 2), (0x41, 8), (0x6B,), (0x1A,),
        (0x20, 2), (0x41, 64), (0x6A,), (0x24, 0), (0x0B,)]


# ---------------------------------------------------------------------------------------------------------
# Leaving the try block early.

FIVE = (0x7F,) * 5                      # locals 2..6
DIRECT = [(0x20, 2), (0x41, 16), (0x6A,), (0x10, DESTRUCTOR), (0x1A,)]
PROTECTED = [(0x20, 0), (0x41, 0), (0x41, 50), (0x11, 3, 0)]
# A protected call whose landing pad, once the exception is stored, jumps past the rows that follow it.
GUARDED = lambda past=1: [(0x02,)] + call(50) + catch(16, [(16, 77)], [(0x0C, past)]) + [(0x0B,)]


def test_a_return_inside_the_try_block_is_a_jump_out_of_it():
    # try { call(); if (this) { this.f = 5; result = 7; leave } } finally { .. }  this.f = 9;
    # At the early exit the compiler runs the destructor there and then jumps; the jump alone runs the finally block.
    def early(transfer, release=DIRECT):
        return (HEAD + [(0x02,)] + construct(16, 8) + [(0x02,)] + GUARDED(2)
                + [(0x20, 0), (0x04,), (0x20, 0), (0x41, 5), (0x36, 2, 12)] + list(release) + list(transfer) + [(0x0B,), (0x0B,)]
                + DIRECT + [(0x20, 0), (0x41, 9), (0x36, 2, 12), (0x0B,)] + TAIL)
    out, locals_, regions = lowered(early([(0x41, 7), (0x21, 6), (0x0C, 2)]), locals_=FIVE)
    assert out == (HEAD + [(0x02,), (FINALLY_REGION, 0), (0x02,)] + PROTECTED
                   + [(0x20, 0), (0x04,), (0x20, 0), (0x41, 5), (0x36, 2, 12), (0x41, 7), (0x21, 6), (0x0C, 2), (0x0B,), (0x0B,),
                      (0x02,)] + FINALLY_BODY(7) + [(0x0B,), (0x20, 0), (0x41, 9), (0x36, 2, 12), (0x0B,)] + TAIL)
    assert locals_ == FIVE + (0x7F,) and regions[0]['earlyExits'] == 1
    # `return` with the stack pointer restored first is the same thing.
    out, _, regions = lowered(early([(0x20, 2), (0x41, 64), (0x6A,), (0x24, 0), (0x0F,)]), locals_=FIVE)
    assert regions[0]['earlyExits'] == 1 and (0x0F,) in out
    for name, transfer in dict(
            writes_memory_after_the_destructor=[(0x20, 0), (0x41, 1), (0x36, 2, 12), (0x0C, 2)],
            calls_after_the_destructor=[(0x20, 0), (0x10, 90), (0x0C, 2)],
            reads_memory_after_the_destructor=[(0x20, 0), (0x28, 2, 12), (0x21, 6), (0x0C, 2)],
            goes_on_inside_the_try_block=[(0x41, 7), (0x21, 6)],
            jumps_to_a_place_inside_the_try_block=[(0x0C, 0)],
            jumps_to_the_other_destructor_call=[(0x0C, 1)]).items():
        assert lowered(early(transfer), locals_=FIVE)[2] == [], name
    # Another function run on the object inside the try block is not this region's destructor.
    other = [(0x20, 2), (0x41, 16), (0x6A,), (0x10, OUTER), (0x1A,)]
    assert lowered(early([(0x0C, 2)], release=other), locals_=FIVE)[2] == []


def test_a_try_block_left_by_jumps_to_where_its_destructor_call_is():
    # block { if (this) { F built here; call(); leave } this.f = 3; return }  D(F); this.f = 9
    def deep(leave=((0x0C, 1),), rest=((0x20, 0), (0x41, 3), (0x36, 2, 12), (0x0F,))):
        return (HEAD + [(0x02,), (0x20, 0), (0x04,)] + construct(16, 8) + GUARDED() + list(leave) + [(0x0B,)]
                + list(rest) + [(0x0B,)] + DIRECT + [(0x20, 0), (0x41, 9), (0x36, 2, 12)] + TAIL)
    out, locals_, regions = lowered(deep())
    assert out == (HEAD + [(0x02,), (0x20, 0), (0x04,), (FINALLY_REGION, 0), (0x02,)] + PROTECTED + [(0x0C, 2), (0x0B,),
                           (0x02,)] + FINALLY_BODY(6) + [(0x0B,), (0x0B,), (0x20, 0), (0x41, 3), (0x36, 2, 12), (0x0F,), (0x0B,),
                           (0x20, 0), (0x41, 9), (0x36, 2, 12)] + TAIL)
    assert len(regions) == 1 and 'earlyExits' not in regions[0]
    # Other rows that can arrive at the destructor call, or a try block that runs on into other rows, are refused.
    assert lowered(deep(rest=((0x20, 0), (0x41, 3), (0x36, 2, 12))))[2] == []
    assert lowered(deep(rest=((0x20, 0), (0x0D, 0), (0x0F,))))[2] == []
    assert lowered(deep(leave=()))[2] == []
    assert lowered(deep(leave=((0x0C, 0),)))[2] == []


def test_distinct_block_exits_preserve_their_local_continuations_and_common_cleanup():
    exits = [(0x20, 0), (0x0e, (0,), 1)]
    carry = [(0x20, 1), (0x21, 0)]

    def source(suffix=carry, branches=exits, before=()):
        return (HEAD + [(0x02,), *before, (0x02,)] + construct(16, 8) + GUARDED(2)
                + branches + [(0x0b,)] + suffix + [(0x0b,)] + DIRECT + TAIL)

    out, _, regions = lowered(source())
    assert regions[0]['nestedExitBlocks'] == 2
    # The first target runs the assignment. The default skips it. Both reach the same finally.
    assert out == (HEAD + [(FINALLY_REGION, 0), (0x02,), (0x02,), (0x02,)] + PROTECTED
                   + exits + [(0x0b,)] + carry + [(0x0b,), (0x0b,), (0x02,)] + FINALLY_BODY(6) + [(0x0b,)] + TAIL)
    for invalid in (source(suffix=[(0x20, 1), (0x28, 2, 0), (0x21, 0)]),
                    source(branches=[(0x20, 0), (0x0e, (0,), 2)]),
                    source(before=[(0x20, 0), (0x0d, 0)])):
        assert lowered(invalid)[2] == []


def test_tail_loop_keeps_its_back_edge_and_trims_a_nested_block_exit():
    from grea.recovery.code.wasm.wasm_finally_regions import _trim_tail_branches

    block = (0x02, [(0x41, 1), (0x1a,), (0x0c, 0)], [])
    loop = (0x03, [block, (0x0c, 0)], [])
    _trim_tail_branches([loop], set(), tail_loops=True)
    assert block[1] == [(0x41, 1), (0x1a,)]
    assert loop[1][-1] == (0x0c, 0)


def test_private_inert_cleanup_can_join_two_constructions(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_enumerator_loops import encode
    from recovery.code.wasm.test_erased_receiver import run_managed
    from recovery.code.wasm.test_wasm_state_methods import field

    condition = [(0x20, 0), (0x28, 2, 8), (0x04,)]
    left = construct(16, 8)
    right = construct(16, 8, captured=32)
    destroy = [(0x20, 0), (0x41, 9), (0x36, 2, 12)]
    tail = [(0x20, 0), (0x41, 7), (0x36, 2, 8)]
    neutral = [(0x20, 0), (0x28, 2, 4), (0x1a,)]
    proof = dict(functionIndex=RETHROW, sha256='b' * 64)

    def verify(owner, instructions, *, rethrow=False):
        if owner is None and rethrow and instructions == [(0x10, RETHROW)]:
            return [], proof

    def source(other=right, additional=(), after=tail):
        pad = catch(16, [(16, 77)], [(0x0c, 1)])
        return _distinct(HEAD[:6] + condition + left + call(50) + pad + [(0x05,)]
                         + other + list(additional) + call(51) + pad + [(0x0b,)] + DIRECT + after + TAIL)

    def bindings(destructor, resolver, resolved, unique=True):
        return wide(destructor=destructor + D_TAIL, fault_call=resolver,
                    slot_identity=lambda slot: ('fn', resolved) if slot == 77 else None,
                    unique_slot_body=lambda slot, typ: unique and (slot, typ) == (77, 7))

    def recover(code, destructor=neutral, resolver=verify, resolved=DESTRUCTOR, unique=True):
        elisions = []
        out, locals_ = rewrite(code, LOCALS, 2, bindings(destructor, resolver, resolved, unique), [], local_webs, elisions=elisions)
        assert locals_ == LOCALS
        return out, elisions

    out, elisions = recover(source())
    assert out == (HEAD[:6] + condition + PROTECTED + [(0x05,)]
                   + [(0x20, 0), (0x41, 0), (0x41, 51), (0x11, 3, 0)] + [(0x0b,)] + tail + TAIL)
    assert elisions == [dict(kind='inert-cleanup', frameObject=16, destructor=dict(functionIndex=DESTRUCTOR, sha256='d' * 64),
                             rethrow=proof, captures=[[28], [32]], discardedReads=[],
                             normalCopies=1, protectedCalls=2)]

    invalid = (
        source(other=[]),
        source(additional=[(0x20, 2), (0x41, 1), (0x3a, 0, 17)]),
        source(after=[(0x20, 2), (0x2d, 0, 17), (0x1a,)]),
        source(other=construct(16, 8, captured=64)),
    )
    for code in invalid:
        assert recover(code) == (code, [])
    original = source()
    assert recover(original, destructor=destroy + neutral) == (original, [])
    assert recover(original, resolver=lambda *args, **kwargs: None) == (original, [])
    assert recover(original, resolved=OUTER) == (original, [])
    assert recover(original, unique=False) == (original, [])

    void = dict(identity='void', storage='void', type='void')
    targets = {
        ('indirect', slot, 3): dict(name=name, owner='Fixture', static=False, receiverIdentity='owner',
                                   parameters=[], result=void, metadataMethodIndex=slot, evidence={'slot': slot})
        for slot, name in [(50, 'Left'), (51, 'Right')]
    }
    fields = {8: field('int', 'int', 'Choice', 'int')}
    result = lower(encode(original, len(LOCALS)), fields, [], void, object_abi=True, calls=targets,
                   exceptions=bindings(neutral, verify, DESTRUCTOR))
    assert any(op['kind'] == 'inert-cleanup' for op in result['stateIR']['operations'])
    run_managed(tmp_path, """
class Fixture {
    static readonly System.Exception Failure = new System.Exception();
    int Choice, Calls;
    bool Fail;
    void Left() { Calls += 1; if (Fail) throw Failure; }
    void Right() { Calls += 10; if (Fail) throw Failure; }
    void Run() { """ + result['source'] + """ }
    static int Main() {
        var probe = new Fixture();
        probe.Run();
        if (probe.Choice != 7 || probe.Calls != 10) return 1;
        probe.Run();
        if (probe.Choice != 7 || probe.Calls != 11) return 2;
        probe.Choice = 1; probe.Fail = true;
        try { probe.Run(); }
        catch (System.Exception exception) {
            return object.ReferenceEquals(exception, Failure) && probe.Choice == 1 && probe.Calls == 12 ? 0 : 3;
        }
        return 4;
    }
}""")


def test_equivalent_split_cleanup_preserves_returns_and_exception_identity(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_enumerator_loops import encode
    from recovery.code.wasm.test_erased_receiver import run_managed
    from recovery.code.wasm.test_wasm_state_methods import field

    readable = 6000
    inspect_word = [(0x41, readable), (0x28, 2, 0), (0x1a,)]
    neutral = [(0x20, 0), (0x28, 2, 4), (0x1a,), *inspect_word]
    outcome = [(0x20, 0), (0x41, 1), (0x36, 2, 12)]
    original = (HEAD[:6] + construct(16, 8) + [(0x02,), (0x02,), (0x02,)] + call(50)
                + catch(16, [(16, 77)], [(0x0c, 1)])
                + [(0x20, 0), (0x28, 2, 8), (0x0d, 1), (0x0b,)]
                + DIRECT + outcome + [(0x0c, 1), (0x0b,)] + DIRECT + [(0x0b,)] + TAIL)
    throw_proof = dict(functionIndex=RETHROW, sha256='b' * 64)

    def verify(owner, rows, *, rethrow=False):
        if owner is None and rows == [(0x10, RETHROW)] and rethrow:
            return [], throw_proof

    binding = wide(destructor=neutral + D_TAIL, readable_word=lambda at: at == readable, fault_call=verify)
    out, _, regions = lowered(original, binding)
    assert len(regions) == 1
    assert regions[0]['splitCleanup'] == dict(rethrow=throw_proof, discardedReads=[readable])
    assert (0x10, DESTRUCTOR) not in out
    assert (0x0d, 1) in out

    for other in (dict(binding, readable_word=lambda _: False), dict(binding, fault_call=lambda *_, **__: None),
                  wide(destructor=D_BODY + D_TAIL, readable_word=binding['readable_word'], fault_call=verify)):
        assert lowered(original, other)[2] == []

    void = dict(identity='void', storage='void', type='void')
    fields = {8: field('int', 'int', 'Choose', 'int'), 12: field('int', 'int', 'Continued', 'int')}
    target = dict(name='Check', owner='Fixture', static=False, receiverIdentity='owner', parameters=[],
                  result=void, metadataMethodIndex=1, evidence={'slot': 50})
    executable = wide(destructor=neutral[:-len(inspect_word)] + D_TAIL, fault_call=verify)
    result = lower(encode(original, len(LOCALS)), fields, [], void, object_abi=True, exceptions=executable,
                   calls={('indirect', 50, 3): target})
    run_managed(tmp_path, """
class Fixture {
    static readonly System.Exception Failure = new System.Exception();
    int Choose, Continued, Calls;
    bool Fail;
    void Check() { ++Calls; if (Fail) throw Failure; }
    void Run() { """ + result['source'] + """ }
    static int Main() {
        var test = new Fixture();
        test.Run();
        if (test.Calls != 1 || test.Continued != 1) return 1;
        test.Choose = 1;
        test.Continued = 0;
        test.Run();
        if (test.Calls != 2 || test.Continued != 0) return 2;
        test.Fail = true;
        try { test.Run(); }
        catch (System.Exception ex) {
            return object.ReferenceEquals(ex, Failure) && test.Calls == 3 && test.Continued == 0 ? 0 : 3;
        }
        return 4;
    }
}""")


@pytest.mark.parametrize('handler', ['finally', 'fault'])
def test_a_try_block_left_only_by_jumps_still_gets_its_cleanup(monkeypatch, tmp_path, handler):
    # block { try { if (this.Flag == 0) leave; this.Flag = 1; leave } finally { this.Count = 0 } }  this.Count = 5
    # The try block never falls through; the rows after it are its finally block all the same.
    import grea.recovery.code.wasm.wasm_finally_regions as passes
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_wasm_state_methods import field
    marker = (FINALLY_REGION, 0, 'fault') if handler == 'fault' else (FINALLY_REGION, 0)
    rows = [(0x02,), marker, (0x02,),
            (0x20, 0), (0x28, 2, 8), (0x45,), (0x0D, 1), (0x20, 0), (0x41, 1), (0x36, 2, 8), (0x0C, 1), (0x0B,),
            (0x02,), (0x20, 0), (0x41, 0), (0x36, 2, 12), (0x0B,),
            (0x0B,), (0x20, 0), (0x41, 5), (0x36, 2, 12), (0x0B,)]

    def recovered(code, local_types, first_local, binding, regions, local_webs, *, extend=False):
        record = dict(frameObject=16, protectedCalls=1, earlyExits=1)
        if handler == 'fault':
            record['handler'] = handler
        regions.append(record)
        return _distinct(rows), local_types

    monkeypatch.setattr(passes, 'rewrite', recovered)
    fields = {8: field('int', 'int', 'Flag', 'int'), 12: field('int', 'int', 'Count', 'int')}
    result = lower(bytes.fromhex('000b'), fields, [], dict(identity='void', storage='void', type='void'), object_abi=True,
                   exceptions=dict(roles={}, invokes={}, threw=1))
    text = ' '.join(result['source'].split())
    clause = '} catch {' if handler == 'fault' else '} finally {'
    assert text.index('try {') < text.index('this.@Flag = ') < text.index(clause) < text.index('this.@Count = unchecked((int)(0))')
    assert text.count('goto greaBlock') == 2 and text.index(clause) < text.index('_end: ;') < text.index('this.@Count = unchecked((int)(5))')
    assert ('throw; }' in text) == (handler == 'fault')
    assert [o for o in result['stateIR']['operations'] if o['kind'] == handler + '-region'][0]['earlyExits'] == 1
    if handler == 'fault':
        from recovery.code.wasm.test_erased_receiver import run_managed
        run_managed(tmp_path, """
class Case {
    static readonly System.Exception failure = new System.Exception();
    bool fail;
    int cleanups, completions;
    int Flag { get { return 1; } set { if (fail) throw failure; } }
    int Count { set { if (value == 0) ++cleanups; else if (value == 5) ++completions; } }
    void Run() { """ + result['source'] + """ }
    static int Main() {
        var test = new Case();
        test.Run();
        if (test.cleanups != 0 || test.completions != 1) return 1;
        test.fail = true;
        try { test.Run(); }
        catch (System.Exception ex) {
            return object.ReferenceEquals(ex, failure) && test.cleanups == 1 && test.completions == 1 ? 0 : 2;
        }
        return 3;
    }
}""")


# Calls the optimizer proved unable to throw, and statements between the clear and a call's operands.

def test_a_flag_read_after_a_call_that_cannot_throw_is_zero():
    pad = [(0x20, 3), (0x41, 1), (0x46,), (0x04,), (0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE), (0x00,), (0x0B,)]
    reread = [(0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR
    # The call is no protected call any more, and it comes first: it stays in front of the try.
    at = EXPECTED.index((FINALLY_REGION, 0))
    # The invoke became a plain call of its callee, directly or through the slot the other module fills.
    for plain, target in (([(0x20, 0), (0x10, 90)], ('fn', 90)), ([(0x20, 0), (0x41, 300), (0x11, 7, 0), (0x1A,)], ('slot', 300))):
        code = method(protected=CLEAR + plain + reread + pad + method()[23:36])
        asked = []
        out, _, regions = run(code, ), None, None
        regions = []
        proved = dict(binding(), cannot_throw=lambda call: asked.append(call) or call == target)
        out, _ = rewrite(code, LOCALS, 2, proved, regions, local_webs)
        assert [tuple(r) for r in out] == EXPECTED[:at] + plain + EXPECTED[at:] and len(regions) == 1 and target in asked
        # Without the proof the flag is unknown after the call and the method stays as it is.
        refused = dict(binding(), cannot_throw=lambda call: False)
        assert [tuple(r) for r in rewrite(code, LOCALS, 2, refused, [], local_webs)[0]] == [tuple(r) for r in code]
    # A slot that is computed names no function.
    code = method(protected=CLEAR + [(0x20, 0), (0x20, 1), (0x11, 7, 0), (0x1A,)] + reread + pad + method()[23:36])
    assert [tuple(r) for r in rewrite(code, LOCALS, 2, dict(binding(), cannot_throw=lambda call: True), [], local_webs)[0]] == [tuple(r) for r in code]


def test_statements_between_the_clear_and_the_operands_of_a_call_stay_in_front_of_it():
    # An argument passed by value is copied into the frame first: fp[40] = this, then invoke(50, this, 0).
    copied = [(0x20, 2), (0x20, 0), (0x36, 2, 40)]
    site = CLEAR + copied + [(0x41, 50), (0x20, 0), (0x41, 0), (0x10, INVOKE_VII), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR
    out, _, regions = run(method(protected=site))
    at = EXPECTED.index((FINALLY_REGION, 0))
    # A statement in front of the first protected call cannot reach the finally block: it stays in front of the try.
    assert out == EXPECTED[:at] + copied + EXPECTED[at:] and len(regions) == 1
    # A call or a read of the flag among those statements is not such a copy.
    for other in ([(0x20, 0), (0x10, 90)], [(0x41, TH), (0x28, 2, 0), (0x21, 5)]):
        broken = method(protected=CLEAR + other + site[3:])
        assert run(broken) == ([tuple(r) for r in broken], LOCALS, [])


@pytest.mark.parametrize('frame,argument,ignored,recorded', [
    (2, (0x20, 2), True, True),       # the frame pointer, and the callee never reads that parameter
    (2, (0x20, 2), False, False),     # the callee reads it
    (None, (0x20, 2), True, False),   # the strategy is not asked for
    (2, (0x20, 4), True, False),      # another local is not the frame pointer
])
def test_protected_call_may_receive_the_frame_pointer_as_a_proven_unused_final_argument(frame, argument, ignored, recorded):
    from grea.recovery.code.wasm.wasm_finally_regions import _normal_path, _sites

    proof = dict(tableSlot=50, typeIndex=3, functionIndex=90, wasmParameterIndex=1)

    def verify(slot, type_index, index):
        if ignored and (slot, type_index, index) == (50, 3, 1):
            return proof

    made = dict(binding(), unused_slot_parameter=verify)
    rows = _distinct(CLEAR + [(0x41, 50), (0x20, 0), argument, (0x10, INVOKE_VII), (0x41, TH), (0x28, 2, 0), (0x21, 3)]
                     + CLEAR + [(0x0F,)])
    sites = _sites(rows, made)
    lowered, _ = _normal_path(rows, sites, made, local_webs, frame_local=frame)
    assert [tuple(r) for r in lowered] == [(0x20, 0), (0x41, 0) if recorded else argument, (0x41, 50), (0x11, 3, 0), (0x0F,)]
    assert sites[0].get('unusedFrameArgument') == (proof if recorded else None)
    assert 'unusedFlagArgument' not in sites[0]


def _tail_exit_tree(exit_branch=(0x0D, 2), after_normal=((0x0C, 2),), tail_end=((0x0C, 1),), tail_object=16, tail_call=(0x10, 77)):
    fp = (0x20, 1)
    loop = (0x03, [(0x20, 5), exit_branch, (0x20, 6), (0x0D, 1), (0x0C, 0)], [])
    body = [(0x02, [loop], [])]
    rows = body + [fp, (0x41, 16), (0x6A,), (0x10, 77), (0x1A,), *after_normal]
    parent = [(0x02, rows, []), fp, (0x41, tail_object), (0x6A,), tail_call, (0x1A,), *tail_end]
    return [(0x02, parent, []), (0x0F,)], parent, rows, body, loop


def test_an_exit_whose_cleanup_copy_follows_the_regions_block_moves_to_the_branch():
    from grea.recovery.code.wasm.wasm_finally_regions import _sink_tail_exits
    nodes, parent, rows, body, loop = _tail_exit_tree()
    assert _sink_tail_exits(nodes, rows, body, 1, 16, ('fn', 77), {}) == 1
    # The tail stood one node above the region's block; inside the new `if` its branch crosses four more nodes.
    assert loop[1][1] == (0x04, [(0x20, 1), (0x41, 16), (0x6A,), (0x10, 77), (0x1A,), (0x0C, 5)], [])
    assert parent == [(0x02, rows, [])] and loop[1][3] == (0x0D, 1)
    nodes, parent, rows, body, loop = _tail_exit_tree(exit_branch=(0x0C, 2))
    assert _sink_tail_exits(nodes, rows, body, 1, 16, ('fn', 77), {}) == 1
    assert loop[1][1:7] == [(0x20, 1), (0x41, 16), (0x6A,), (0x10, 77), (0x1A,), (0x0C, 4)] and len(parent) == 1
    nodes, parent, rows, body, loop = _tail_exit_tree(tail_end=((0x20, 3), (0x21, 4), (0x0F,)))
    assert _sink_tail_exits(nodes, rows, body, 1, 16, ('fn', 77), {}) == 1
    assert loop[1][1][1][-3:] == [(0x20, 3), (0x21, 4), (0x0F,)]


@pytest.mark.parametrize('change', [
    dict(after_normal=()),                                  # the block is also left by falling through
    dict(after_normal=((0x0C, 0),)),                        # or by a branch from behind the try body
    dict(exit_branch=(0x0E, (2,), 0)),                      # a table branch is not a single exit
    dict(exit_branch=(0x0D, 0)),                            # no branch leaves the block at all
    dict(tail_object=24),                                   # the cleanup of another region
    dict(tail_call=(0x10, 78)),                             # another function on this object
    dict(tail_end=((0x0D, 1), (0x0C, 1))),                  # the tail does more than transfer control
    dict(tail_end=((0x10, 5), (0x0C, 1))),
    dict(tail_end=((0x20, 3), (0x21, 4))),                  # and must end by leaving
])
def test_a_tail_that_is_not_only_this_regions_exit_stays_where_it_is(change):
    import copy
    from grea.recovery.code.wasm.wasm_finally_regions import _sink_tail_exits
    nodes, parent, rows, body, loop = _tail_exit_tree(**change)
    before = copy.deepcopy(nodes)
    assert _sink_tail_exits(nodes, rows, body, 1, 16, ('fn', 77), {}) == 0
    assert nodes == before
    assert _sink_tail_exits(nodes, list(rows), body, 1, 16, ('fn', 77), {}) == 0   # rows that no block of the tree owns
