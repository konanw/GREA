import pytest

from grea.recovery.code.wasm.wasm_catch_regions import CAUGHT_EXCEPTION, rewrite
from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION


def test_joined_constructor_requires_the_same_exit_and_a_dead_receiver_on_failure():
    from grea.recovery.code.wasm.wasm_catch_regions import join_construction_regions
    from grea.recovery.code.wasm.wasm_state_ir import local_webs
    allocation = [(0x41,100),(0x28,2,0),(0x10,7),(0x21,4)]
    construction = [(0x20,4),(0x20,1),(0x41,12),(0x11,3,0)]
    exit_to_handler = (0x0c,1)
    def build(second_exit=exit_to_handler, tail=(), operands=construction, second_type=100):
        regions = [dict(usageAddress=i,tableSlot=slot,handler='jump') for i,slot in ((100,7),(second_type,12))]
        def guarded(index,body,exit_):
            return [(EXCEPTION_REGION,index),(0x04,),*body,(0x05,),exit_,(0x0b,)]
        raw = [(0x02,),(0x02,),*guarded(0,allocation,exit_to_handler),*guarded(1,operands,second_exit),
               (0x0c,1),(0x0b,),*tail,(0x0b,),(0x0b,)]
        return raw, join_construction_regions(raw,regions,local_webs), regions
    raw, fused, regions = build()
    assert len(fused)<len(raw) and (EXCEPTION_REGION,1) not in fused and regions[0]['protectedCallSlots']==[7,12]
    for options in (dict(second_exit=(0x0c,2)),dict(second_type=101),dict(tail=[(0x20,4),(0x1a,)]),
                    dict(operands=[(0x20,4),(0x10,8),*construction[1:]])):
        raw, fused, regions = build(**options)
        assert fused == raw and 'protectedCallSlots' not in regions[0]


@pytest.mark.parametrize('shared_cleanup', [False, True])
def test_joined_constructor_keeps_the_exception_capture_on_the_same_exit(shared_cleanup):
    from grea.recovery.code.wasm.wasm_catch_regions import join_construction_regions
    from grea.recovery.code.wasm.wasm_enclosing_cleanup import CLEANUP_CAPTURE

    operations = [(0x41, 100), (0x28, 2, 0), (0x10, 7), (0x21, 4)], [(0x20, 4), (0x41, 12), (0x11, 7, 0)]

    def build(second_capture):
        left, right = [dict(tableSlot=slot, usageAddress=100, handler='jump') for slot in (7, 12)]
        if shared_cleanup:
            left.update(handler='cleanup-jump', pendingCleanup=0)
            right.update(handler='cleanup-jump', pendingCleanup=second_capture)
            captures = [[(CLEANUP_CAPTURE, i)] for i in range(2)]
        else:
            captures = [[(CAUGHT_EXCEPTION, i), (0x21, local)] for i, local in enumerate((8, second_capture))]
        original = [(0x02,)]
        for i, (call, capture) in enumerate(zip(operations, captures)):
            original += [(EXCEPTION_REGION, i), (0x04,), *call, (0x05,), *capture, (0x0C, 1), (0x0B,)]
        original += [(0x0B,), (0x0B,)]
        return original, join_construction_regions(original, [left, right], local_webs), left

    matching = 0 if shared_cleanup else 8
    _, fused, region = build(matching)
    assert (EXCEPTION_REGION, 1) not in fused and region['protectedCallSlots'] == [7, 12]
    original, refused, _ = build(matching + 1)
    assert refused == original


def test_constructor_fusion_follows_empty_block_exits_and_checks_the_metadata_word():
    from grea.recovery.code.wasm.wasm_catch_regions import join_construction_regions
    from grea.recovery.code.wasm.wasm_enclosing_cleanup import CLEANUP_CAPTURE

    def candidate(tail=(), readable=True):
        allocation = [(0x41, 100), (0x28, 2, 0), (0x10, 7), (0x21, 4)]
        construction = [(0x20, 4), (0x41, 200), (0x28, 2, 0), (0x41, 12), (0x11, 7, 0), (0x0C, 2)]
        raw = ([(0x02,), (0x02,), (EXCEPTION_REGION, 0), (0x04,), *allocation, (0x05,),
                (CLEANUP_CAPTURE, 0), (0x0C, 1), (0x0B,), (EXCEPTION_REGION, 1), (0x04,), *construction,
                (0x05,), (CLEANUP_CAPTURE, 1), (0x0B,), (0x0C, 1), (0x0B,), *tail, (0x0B,), (0x0B,)])
        regions = [dict(tableSlot=slot, handler='cleanup-jump', pendingCleanup=0) for slot in (7, 12)]
        return raw, join_construction_regions(raw, regions, local_webs, lambda a: readable and a == 200), regions

    _, joined, regions = candidate()
    assert (EXCEPTION_REGION, 1) not in joined and regions[0]['protectedCallSlots'] == [7, 12]
    for options in (dict(readable=False), dict(tail=[(0x20, 1), (0x10, 9)])):
        raw, unchanged, _ = candidate(**options)
        assert raw == unchanged
from grea.recovery.code.wasm.wasm_state_ir import local_webs

TH, W, USAGE = 9000, 7000, 6100         # the thrown flag, the wrapper type_info, the usage of the caught class
FIND, TEMP, CLEANUP, BEGIN, RESUME, TYPEID, END_CATCH, ALLOCATE, TERMINATE = 0, 1, 4, 6, 7, 8, 13, 15, 80
INVOKE_V, INVOKE_II, INVOKE_III, INVOKE_VII, INVOKE_VIII = 5, 3, 2, 11, 9
SIGNATURES = {FIND: ([0x7F], [0x7F]), TEMP: ([], [0x7F]), CLEANUP: ([], [0x7F]), BEGIN: ([0x7F], [0x7F]), RESUME: ([0x7F], []),
              TYPEID: ([0x7F], [0x7F]), END_CATCH: ([], []), ALLOCATE: ([0x7F], [0x7F]), TERMINATE: ([], []),
              INVOKE_V: ([0x7F], []), INVOKE_II: ([0x7F, 0x7F], [0x7F]), INVOKE_III: ([0x7F, 0x7F, 0x7F], [0x7F]),
              INVOKE_VII: ([0x7F, 0x7F, 0x7F], []), INVOKE_VIII: ([0x7F, 0x7F, 0x7F, 0x7F], []), 90: ([0x7F], [])}
TYPES = {3: dict(params=[0x7F, 0x7F], results=[])}
CLEAR = [(0x41, TH), (0x41, 0), (0x36, 2, 0)]
FLAG = lambda local: [(0x41, TH), (0x28, 2, 0), (0x21, local)] + CLEAR
PROLOGUE = [(0x23, 0), (0x41, 16), (0x6B,), (0x21, 2), (0x20, 2), (0x24, 0)]
EPILOGUE = [(0x20, 2), (0x41, 16), (0x6A,), (0x24, 0), (0x0F,)]
LOCALS = (0x7F,) * 6                    # locals 2..7; parameters are this and the MethodInfo


def binding():
    roles = {FIND: 'find-matching-catch', TEMP: 'temp-ret', CLEANUP: 'find-cleanup', BEGIN: 'begin-catch', RESUME: 'resume',
             TYPEID: 'type-id', END_CATCH: 'end-catch', ALLOCATE: 'allocate-exception'}
    return dict(threw=TH, wrapper=W, roles=roles,
                invokes={INVOKE_V: dict(params=[], results=[]), INVOKE_II: dict(params=[0x7F], results=[0x7F]),
                         INVOKE_III: dict(params=[0x7F, 0x7F], results=[0x7F]), INVOKE_VII: dict(params=[0x7F, 0x7F], results=[]),
                         INVOKE_VIII: dict(params=[0x7F, 0x7F, 0x7F], results=[])},
                signature=lambda fn: dict(params=SIGNATURES[fn][0], results=SIGNATURES[fn][1]) if fn in SIGNATURES else None,
                type=TYPES.get, type_index=lambda signature: next((i for i, s in TYPES.items() if s == signature), None),
                helper={61: 'catch-class', 62: 'class-assignable'}.get, slot_role={262: 'end-catch'}.get)


SITE = CLEAR + [(0x41, 50), (0x20, 0), (0x41, 0), (0x10, INVOKE_VII)] + FLAG(3)       # call(this, 0) through slot 50
CALLED = [(0x20, 0), (0x41, 0), (0x41, 50), (0x11, 3, 0)]
STACK = [(0x20, 2), (0x41, 8), (0x6A,), (0x21, 6), (0x20, 6), (0x41, 0), (0x36, 2, 4)]  # the active exceptions at fp + 8, none yet
POP = [(0x20, 6), (0x20, 6), (0x28, 2, 4), (0x41, 1), (0x6B,), (0x36, 2, 4)]
TOP = [(0x20, 6), (0x28, 2, 4), (0x41, 2), (0x74,), (0x20, 6), (0x6A,), (0x41, 4), (0x6B,), (0x28, 2, 0)]


def pad(to_resume, to_leave, to_rethrow, usage=USAGE, extra=()):
    """The C++ handler up to end_catch; the three depths are those of its exits from where it stands."""
    return ([(0x41, W), (0x10, FIND), (0x21, 4), (0x10, TEMP), (0x41, W), (0x10, TYPEID), (0x47,), (0x0D, to_resume),
             (0x20, 4), (0x10, BEGIN), (0x21, 4)]
            + CLEAR + [(0x41, 61), (0x41, usage), (0x10, INVOKE_II), (0x21, 5)] + FLAG(7) + [(0x20, 7), (0x41, 1), (0x46,), (0x0D, to_leave),
                                                                                         (0x20, 4), (0x28, 2, 0), (0x28, 2, 0), (0x21, 7)]
            + CLEAR + [(0x41, 62), (0x20, 5), (0x20, 7), (0x10, INVOKE_III), (0x21, 5)] + FLAG(7) + [(0x20, 7), (0x41, 1), (0x46,), (0x0D, to_leave),
                                                                                                    (0x20, 5), (0x45,), (0x0D, to_rethrow)]
            + list(extra) +
            [(0x20, 6), (0x28, 2, 4), (0x21, 5), (0x20, 6), (0x20, 5), (0x41, 2), (0x74,), (0x6A,), (0x20, 4), (0x28, 2, 0), (0x36, 2, 0),
             (0x20, 6), (0x20, 5), (0x41, 1), (0x6A,), (0x36, 2, 4), (0x10, END_CATCH)])


RETHROW = ([(0x41, 4), (0x10, ALLOCATE), (0x21, 5), (0x20, 5), (0x20, 4), (0x28, 2, 0), (0x36, 2, 0)]
           + CLEAR + [(0x41, 63), (0x20, 5), (0x41, W), (0x41, 0), (0x10, INVOKE_VIII)] + FLAG(7))
LEAVE = ([(0x10, CLEANUP), (0x21, 4), (0x10, TEMP), (0x1A,)] + CLEAR + [(0x41, 262), (0x10, INVOKE_V)] + FLAG(5))
DIE = [(0x41, 0), (0x10, FIND), (0x1A,), (0x10, TEMP), (0x1A,), (0x10, TERMINATE)]


TAILS = (RETHROW + [(0x20, 7), (0x41, 1), (0x47,), (0x0D, 1), (0x0B,)]                # not thrown: cannot happen
         + LEAVE + [(0x20, 5), (0x41, 1), (0x47,), (0x0D, 1)] + DIE + [(0x0B,), (0x00,), (0x0B,)]
         + [(0x20, 4), (0x10, RESUME), (0x00,), (0x0B,)])


def _distinct(rows):
    return [tuple(list(r)) for r in rows]


def method(handler=(), site=SITE, **options):
    """void M(this) { try { call(this, 0); } catch (T) { handler } }  with the pad behind a branch on `not thrown`."""
    return _distinct(PROLOGUE + STACK + [(0x02,), (0x02,), (0x02,), (0x02,), (0x02,)]
                     + list(site) + [(0x20, 3), (0x41, 1), (0x47,), (0x0D, 0)]
                     + pad(4, 2, 1, **options) + list(handler) + POP + [(0x0B,)]
                     + EPILOGUE + [(0x0B,)] + TAILS)


def run(code):
    regions = []
    out, locals_ = rewrite(code, LOCALS, 2, binding(), regions, local_webs)
    return [tuple(r) for r in out], locals_, regions


def taken(handler=(), sites=1):
    """The same with the pad behind the block the calls are in: each test branches there when its call threw."""
    calls = []
    for _ in range(sites):
        calls += list(SITE) + [(0x20, 3), (0x41, 1), (0x46,), (0x0D, 0)]
    return _distinct(PROLOGUE + STACK + [(0x02,), (0x02,), (0x02,), (0x02,), (0x02,)]
                     + calls + EPILOGUE + [(0x0B,)]
                     + pad(3, 1, 0) + list(handler) + POP + EPILOGUE + [(0x0B,)] + TAILS)


def armed(handler=(), usual=(), sunk=False):
    """The same with the pad and the handler as the arm of an `if` on the flag; `sunk` opens the pad's blocks behind the call."""
    opened = [(0x02,), (0x02,), (0x02,), (0x02,)]
    test = [(0x20, 3), (0x41, 1), (0x46,), (0x04,)] + pad(4, 2, 1) + list(handler) + POP + ([(0x05,)] + list(usual) if usual else []) + [(0x0B,)]
    return _distinct(PROLOGUE + STACK + (list(SITE) + opened if sunk else opened + list(SITE)) + test + EPILOGUE + [(0x0B,)] + TAILS)


REGION = dict(usageAddress=USAGE, tableSlot=50, handler='jump')
HANDLER = [(0x20, 0), (0x10, 90)]       # handle(this)
TRY = lambda number, behind=(), clause=(): [(EXCEPTION_REGION, number), (0x04,)] + CALLED + list(behind) + ([(0x05,)] + list(clause) if clause else []) + [(0x0B,)]


def test_a_test_that_branches_when_nothing_was_thrown_ends_the_try_with_that_branch():
    out, locals_, regions = run(method(handler=HANDLER))
    # { try { call; goto end; } catch (T) { }  handler }  end: return
    assert out == PROLOGUE + [(0x02,)] + TRY(0, behind=[(0x0C, 1)]) + HANDLER + [(0x0B,)] + EPILOGUE + [(0x0B,)]
    assert locals_ == LOCALS and regions == [REGION]


def test_local_call_slot_keeps_its_operand_and_requires_the_verified_catch_and_abi():
    site = [(0x20, 1) if row == (0x41, 50) else row for row in SITE]
    facts = dict(binding(), localCallSlots=True)
    regions = []
    out, _ = rewrite(method(site=site), LOCALS, 2, facts, regions, local_webs)
    called = [(0x20, 0), (0x41, 0), (0x20, 1), (0x11, 3, 0)]
    assert any(list(out[i:i+4]) == called for i in range(len(out)-3))
    assert regions == [dict(usageAddress=USAGE, tableSlotLocal=1, handler='jump')]
    for missing in (dict(type_index=lambda s: None), dict(helper=lambda slot: None), dict(localCallSlots=False)):
        original, rejected = method(site=site), []
        assert rewrite(original, LOCALS, 2, dict(facts, **missing), rejected, local_webs) == (original, LOCALS)
        assert not rejected


def test_a_test_that_branches_when_the_call_threw_becomes_the_jump_of_the_clause():
    out, _, regions = run(taken(handler=HANDLER, sites=2))
    # Both calls of the try block share one pad: each gets its own try, and both clauses jump to the handler.
    assert out == (PROLOGUE + [(0x02,)] + TRY(0, clause=[(0x0C, 1)]) + TRY(1, clause=[(0x0C, 1)]) + EPILOGUE + [(0x0B,)]
                   + HANDLER + EPILOGUE + [(0x0B,)])
    assert regions == [REGION, REGION]


@pytest.mark.parametrize('sunk', [False, True])
def test_a_handler_in_the_arm_of_the_test_gets_a_block_to_jump_to(sunk):
    usual = [(0x20, 1), (0x10, 90)]
    out, _, regions = run(armed(handler=HANDLER, usual=() if sunk else usual, sunk=sunk))
    # { { try { call } catch (T) { goto handler; }  usual; goto end; }  handler }  end:
    assert out == (PROLOGUE + [(0x02,), (0x02,)] + TRY(0, clause=[(0x0C, 1)]) + ([] if sunk else usual) + [(0x0C, 1), (0x0B,)]
                   + HANDLER + [(0x0B,)] + EPILOGUE + [(0x0B,)])
    assert regions == [REGION]


def test_a_handler_that_uses_the_exception_reads_a_local_the_clause_fills():
    out, locals_, _ = run(method(handler=TOP + [(0x21, 5), (0x20, 5), (0x10, 90)]))
    caught = 2 + len(LOCALS)
    assert locals_ == LOCALS + (0x7F,)
    assert out == (PROLOGUE + [(0x02,)] + TRY(0, behind=[(0x0C, 1)], clause=[(CAUGHT_EXCEPTION, 0), (0x21, caught)])
                   + [(0x20, caught), (0x21, 5), (0x20, 5), (0x10, 90), (0x0B,)] + EPILOGUE + [(0x0B,)])


def test_frame_split_retains_the_original_pointer_and_later_exception_register_separately():
    from grea.recovery.code.wasm.wasm_catch_regions import _split_reused_frame
    from grea.recovery.code.wasm.wasm_finally_regions import _Unsupported
    before=[(0x20,2),(0x41,4),(0x6a,),(0x21,3)]
    after=[(0x20,0),(0x21,2),(0x20,2),(0x1a,),(0x20,3),(0x1a,),(0x0b,)]
    out,types=_split_reused_frame(_distinct(PROLOGUE+before+after),LOCALS,2,local_webs)
    fresh=2+len(LOCALS)
    assert types==LOCALS+(0x7f,) and out[3:5]==[(0x21,fresh),(0x20,fresh)]
    assert out[6:10]==[(0x20,fresh),*before[1:]] and out[10:]==after
    merged=PROLOGUE+[(0x20,0),(0x04,),(0x20,1),(0x21,2),(0x0b,),(0x20,2),(0x1a,),(0x0b,)]
    with pytest.raises(_Unsupported):
        _split_reused_frame(_distinct(merged),LOCALS,2,local_webs)


def test_exception_stack_address_can_cross_two_copies_and_a_reused_parameter():
    original = method(handler=HANDLER)
    start = len(PROLOGUE)
    copies = [(0x21, 1), (0x20, 1), (0x21, 5), (0x20, 5), (0x21, 6)]
    once = original[:start+3] + _distinct(copies) + original[start+4:]
    assert run(once) == run(original)
    # Local 1 can instead be another address at this read.
    other = [(0x20, 0), (0x04,), (0x41, 16), (0x21, 1), (0x0B,)]
    merged = once[:start+4] + _distinct(other) + once[start+4:]
    assert run(merged)[2] == []


def test_typed_catch_preserves_disjoint_frame_updates_and_proved_call_reads():
    fp = (0x20, 2)
    signature = dict(params=[0x7f, 0x7f], results=[0x7f])
    body = [(0x20, 0), (0x28, 2, 0), (0x21, 0), (0x20, 0), (0x0b,)]
    target = dict(code=body, typeSignature=signature)
    slot, type_index = 120, 17
    update = [fp, fp, (0x28, 2, 12), (0x41, 1), (0x6a,), (0x36, 2, 12)]
    call = [fp, (0x41, 8), (0x6a,), (0x41, 0), (0x41, slot), (0x11, type_index, 0), (0x1a,)]
    discarded_arg = [fp, (0x10, 90)]

    def rewrite_handler(handler, callee=target, unused=True):
        code = method(handler=handler)
        # Put the active exception words at frame offsets 0 and 4.
        del code[len(PROLOGUE):len(PROLOGUE)+4]
        code = _distinct([fp if row == (0x20, 6) else row for row in code])
        facts = dict(binding(), type={**TYPES, type_index: signature}.get,
                     unique_slot_body=lambda i, t: callee if (i, t) == (slot, type_index) else None,
                     unused_frame_parameter=lambda fn, arg: unused and (fn, arg) == (90, 0))
        regions = []
        output, _ = rewrite(code, LOCALS, 2, facts, regions, local_webs)
        return code, output, regions

    _, output, regions = rewrite_handler(update + call + discarded_arg)
    assert regions == [REGION]
    assert output[output.index((0x28, 2, 12))-2:][:len(update)] == update
    assert (0x11, type_index, 0) in output and (0x10, 90) in output
    for label, handler, callee, unused in (
        ('overlap', update[:-1]+[(0x36, 2, 5)]+call, target, True),
        ('out of bounds', call, dict(target, code=[body[0], (0x28, 2, 8), *body[2:]]), True),
        ('address escape', call, dict(target, code=[body[0], (0x0b,)]), True),
        ('different ABI', call, dict(target, typeSignature=dict(params=[0x7f], results=[0x7f])), True),
        ('unknown argument use', call+discarded_arg, target, False),
    ):
        code, output, regions = rewrite_handler(handler, callee, unused)
        assert output == code and not regions, label


def test_typed_catch_keeps_disjoint_narrow_cells_before_a_nonzero_exception_stack():
    fp = (0x20,2)
    cell = [fp,(0x41,17),(0x3a,0,7)]
    code = method(handler=cell + [fp,(0x2d,0,7),(0x1a,)])
    output, _, regions = run(code)
    assert regions == [REGION]
    assert output[output.index((0x41,17))-1:][:3] == cell

    for handler in ([*cell[:-1],(0x3b,0,7)],
                    [fp,(0x41,8),(0x6a,),(0x10,90)], [fp,(0x2f,0,7),(0x1a,)]):
        original = method(handler=handler)
        assert run(original) == (original, LOCALS, [])


def test_disjoint_frame_call_arguments_are_counted_after_scalar_loads():
    from grea.recovery.code.wasm.wasm_catch_regions import _frame_operand_read_windows

    abi = dict(params=[127,127], results=[])
    target = dict(code=[(0x20,0),(0x28,2,4),(0x1a,),(0x0b,)],typeSignature=abi)
    facts = dict(binding(), type=lambda _: abi, unique_slot_body=lambda slot,_: target if slot==120 else None)
    suffix = [(0x41,70),(0x28,2,0),(0x41,120),(0x11,17,0)]
    widths = {0x28:4}
    assert _frame_operand_read_windows(suffix,0,facts,local_webs,widths) == [(4,4)]
    for changed in (suffix[1:], [*suffix[:-1],(0x11,17,1)], [*suffix[:2],(0x41,121),suffix[-1]],
                    [*suffix[:2],(0x1a,),*suffix[2:]]):
        assert _frame_operand_read_windows(changed,0,facts,local_webs,widths) is None


def test_catch_preserves_post_invoke_defaults_on_both_paths_after_argument_reads():
    defaults = [(0x41, 0), (0x21, 0), (0x41, 77), (0x21, 1)]
    out, _, regions = run(method(site=SITE + defaults))
    assert regions == [REGION]
    assert out == (PROLOGUE + [(0x02,)] + TRY(0, behind=defaults + [(0x0C, 1)], clause=defaults)
                   + [(0x0B,)] + EPILOGUE + [(0x0B,)])
    for unsafe in ([(0x41, 1), (0x21, 3)], [(0x20, 0), (0x10, 90)]):
        assert run(method(site=SITE + unsafe))[2] == []


def test_wrapper_only_rethrow_preserves_the_caught_object_at_the_original_catch():
    from grea.recovery.code.wasm.wasm_catch_regions import _fold_rethrows
    from grea.recovery.code.wasm.wasm_exception_bindings import rethrow_helper
    wrapper=[(0x41,4),(0x10,15),(0x21,1),(0x20,1),(0x20,0),(0x36,2,0),
             (0x20,1),(0x41,W),(0x41,0),(0x10,61),(0x00,),(0x0b,)]
    def rec(code,params,sha):
        return dict(code=code,locals=(127,),typeSignature=dict(params=[127]*params,results=[]),sha256=sha)
    bodies={51:rec(wrapper,1,'wrap'),52:rec([(0x20,0),(0x20,1),(0x10,53),(0x00,),(0x0b,)],2,'raise'),
            53:rec([(0x20,0),(0x20,1),(0x10,60)]+wrapper,2,'core')}
    bound=dict(binding(),function=bodies.get,signature=lambda fn:dict(params=[127]*3,results=[]) if fn==61 else None)
    bound['rethrow']=lambda fn:rethrow_helper(fn,bound,[dict(functionIndex=52,sha256='raise')])
    regions=[dict(REGION)]
    handler=TRY(0,behind=[(0x0c,1)],clause=[(CAUGHT_EXCEPTION,0),(0x21,8)])
    def program(extra):
        return _distinct([(0x02,)]+handler+extra+[(0x20,8),(0x10,51),(0x00,),(0x0b,),(0x0b,)])
    folded=_fold_rethrows(program([]),bound,regions)
    assert (0x00,'managed-rethrow',0) in folded and (0x10,51) not in folded
    assert regions[0]['rethrow']['forwardingSha256']=='core'
    more=program([(0x10,90)])
    assert _fold_rethrows(more,bound,[dict(REGION)])==more
    bodies[51]=rec(wrapper[:5]+[(0x36,2,4)]+wrapper[6:],1,'other')
    source=program([])
    assert _fold_rethrows(source,bound,[dict(REGION)])==source


def test_late_rethrow_preserves_the_observed_exception_and_its_original_stack(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_enumerator_loops import encode
    from recovery.code.wasm.test_erased_receiver import run_managed
    void=dict(identity='void',storage='void',type='void')
    caught=dict(identity='18:12',type='System.Exception',typeDefinitionIndex=12,storage='reference')
    run_method=dict(metadataMethodIndex=70,name='Run',owner='Worker',static=False,parameters=[],result=void,evidence={})
    observe=dict(metadataMethodIndex=71,name='Observe',owner='Worker',static=True,parameters=[caught],result=void,evidence={})
    handler=TOP+[(0x21,5),(0x20,5),(0x41,0),(0x10,91)]
    program=method(handler=handler)
    end=next(i+len(handler)+len(POP) for i in range(len(program)) if program[i:i+len(handler)+len(POP)]==handler+POP)
    code=encode(program[:end]+[(0x20,5),(0x10,51),(0x00,)]+program[end:],6)
    bound=binding()
    bound['rethrow']=lambda fn:dict(functionIndex=51) if fn==51 else None
    options=dict(object_abi=True,exceptions=bound,resolve_usage=lambda _:dict(kind='type-info',type=dict(name='System.Exception',typeDefinitionIndex=12)),
                 owner_index=9,call_signatures=TYPES,calls={('indirect',50,3):run_method,('direct',91,0):observe},
                 exception_root=12,receiver_compatible=lambda a,b:a==b)
    result=lower(code,{},[],void,**options)
    assert any(op['kind']=='managed-caught-rethrow' for op in result['stateIR']['operations'])
    run_managed(tmp_path,'''using System;
using System.Runtime.CompilerServices;
class Worker {
    static readonly Exception Original=new Exception();
    static Exception Observed;
    [MethodImpl(MethodImplOptions.NoInlining)] void Run() { throw Original; }
    static void Observe(Exception value) { Observed=value; }
    void Handle() { BODY }
    public static int Main() {
        try { new Worker().Handle(); return 1; }
        catch (Exception e) { return ReferenceEquals(e,Original) && ReferenceEquals(e,Observed) && e.StackTrace.Contains("Worker.Run") ? 0 : 2; }
    }
}'''.replace('BODY',result['source']))
    bound['rethrow']=lambda fn:None
    with pytest.raises(ValueError):
        lower(code,{},[],void,**options)


def test_a_call_with_a_result_and_copied_arguments_keeps_them():
    # fp[4] = this (an argument copied into the frame), then local 5 = call(this) through slot 51
    site = CLEAR + [(0x20, 2), (0x20, 0), (0x36, 2, 4), (0x41, 51), (0x20, 0), (0x10, INVOKE_II), (0x21, 5)] + FLAG(3)
    made = binding()
    types = {7: dict(params=[0x7F], results=[0x7F])}
    made.update(type=types.get, type_index=lambda signature: next((i for i, s in types.items() if s == signature), None))
    regions = []
    out, _ = rewrite(method(handler=HANDLER, site=site), LOCALS, 2, made, regions, local_webs)
    at = len(PROLOGUE) + 1
    assert [tuple(r) for r in out][at:at + 10] == [(0x20, 2), (0x20, 0), (0x36, 2, 4), (EXCEPTION_REGION, 0), (0x04,), (0x20, 0), (0x41, 51), (0x11, 7, 0), (0x21, 5), (0x0C, 1)]
    assert regions == [dict(REGION, tableSlot=51)]


@pytest.mark.parametrize('name,code', [
    # The handler reads what only the pad wrote: the wrapper, or the class it looked up.
    ('pad local', method(handler=[(0x20, 4), (0x10, 90)])),
    # The active exceptions are used in another way than a pop or a read of the top.
    ('stack word', method(handler=[(0x20, 6), (0x10, 90)])),
    ('stack store', method(handler=[(0x20, 6), (0x20, 0), (0x36, 2, 0)])),
    # The pad does something the scheme does not.
    ('pad call', method(handler=HANDLER, extra=[(0x20, 0), (0x10, 90)])),
    ('pad store', method(handler=HANDLER, extra=[(0x20, 0), (0x41, 1), (0x36, 2, 8)])),
    # The helper asked is not the catch-class helper; the class asked about is not the one that was looked up.
    ('other helper', [((0x41, 62) if tuple(r) == (0x41, 61) else r) for r in method(handler=HANDLER)]),
])
def test_anything_outside_the_scheme_leaves_the_method_untouched(name, code):
    assert run(code) == ([tuple(r) for r in code], LOCALS, []), name


def test_a_protected_call_that_is_not_explained_stays_for_the_caller_to_refuse():
    # The handler holds a call of its own whose flag test leads nowhere the scheme knows.
    code = method(handler=list(SITE) + [(0x20, 3), (0x41, 1), (0x46,), (0x04,), (0x00,), (0x0B,)])
    out, _, regions = run(code)
    # The first call got its clause; the invoke of the second is still there, so the method is not complete.
    assert regions == [REGION] and sum(r == (0x10, INVOKE_VII) for r in out) == 1 and (0x41, TH) in out


def test_methods_without_exception_imports_are_not_looked_at():
    code = _distinct(PROLOGUE + HANDLER + EPILOGUE + [(0x0B,)])
    out, locals_ = rewrite(code, LOCALS, 2, binding(), [], local_webs)
    assert out is code and locals_ == LOCALS


def test_erased_landing_pad_register_only_feeds_proven_dead_call_arguments():
    source = armed(usual=[(0x20, 3), (0x20, 3), (0x10, 91)])
    original_binding = binding()
    signature = original_binding['signature']
    pinned = dict(functionIndex=91, segmentSha256='a'*64, sha256='b'*64)
    bound = dict(original_binding, signature=lambda fn: dict(params=[0x7f,0x7f], results=[]) if fn==91 else signature(fn))
    for dead in ({0,1}, {0}, {1}, set()):
        bound['unused_frame_parameter'] = lambda fn, idx: dict(pinned, wasmParameterIndex=idx) if fn==91 and idx in dead else None
        regions = []
        output, _ = rewrite(source, LOCALS, 2, bound, regions, local_webs)
        if dead == {0,1}:
            at = output.index((0x10, 91))
            assert output[at-2:at] == [(0x41,0), (0x41,0)]
            operands = regions[0]['unusedCallOperands']
            assert [x['wasmParameterIndex'] for x in operands] == [0,1]
            assert all(x['sha256'] == pinned['sha256'] and x['localIndex']==3 for x in operands)
            assert operands[1]['normalizedInstruction'] == operands[0]['normalizedInstruction']+1
        else:
            assert output is source and regions == []


def test_zero_flag_discards_only_the_unreachable_matcher_after_a_typed_catch():
    from grea.recovery.code.wasm.wasm_catch_regions import _fold_zero_tests
    pure = [(0x20, 0), (0x28, 2, 12), (0x1a,)]
    normal = [(0x41, 5), (0x1a,)]
    clause = [(0x41, W), (0x10, FIND), (0x1a,)]
    test = [(0x20, 3), (0x41, 1), (0x46,), (0x04,)] + clause + [(0x05,)] + normal + [(0x0b,)]
    code = _distinct(TRY(0) + CLEAR + pure + FLAG(3) + test + [(0x0b,)])
    folded = _fold_zero_tests(code, binding(), local_webs)
    assert [r for r in folded if r[0] in (EXCEPTION_REGION, 0x10, 0x11)] == [(EXCEPTION_REGION, 0), (0x11, 3, 0)]
    assert all(r in folded for r in pure + normal) and (0x41, TH) not in folded
    for before, middle, captured, after in (
        ([], pure, FLAG(3), test),
        (CLEAR, [(0x20, 0), (0x41, 1), (0x36, 2, 0)], FLAG(3), test),
        (CLEAR, [(0x10, 90)], FLAG(3), test),
        (CLEAR, pure, FLAG(3)[:3], test),
        (CLEAR, pure, FLAG(3), test + [(0x20, 3), (0x1a,)]),
        (CLEAR, pure, FLAG(3), test + clause),
        (CLEAR, pure, FLAG(3), test + [(0x41, TH), (0x1a,)]),
        (CLEAR, pure, FLAG(3), test + [(0x10, TEMP), (0x1a,)]),
    ):
        unsafe = _distinct(TRY(0) + before + middle + captured + after + [(0x0b,)])
        assert _fold_zero_tests(unsafe, binding(), local_webs) == unsafe


def test_zero_flag_survives_nested_read_only_expression_with_internal_exit():
    from grea.recovery.code.wasm.wasm_catch_regions import _fold_zero_tests
    clause=[(0x41,W),(0x10,FIND),(0x1a,)]
    test=[(0x20,3),(0x41,1),(0x46,),(0x04,),*clause,(0x05,),(0x41,5),(0x1a,),(0x0b,)]
    read=[(0x20,0),(0x28,2,8)]
    def sequence(body):
        return _distinct(TRY(0)+CLEAR+[(0x02,),(0x20,0),(0x04,),*body,(0x0b,),(0x0b,)]+FLAG(3)+test+[(0x0b,)])
    source=sequence([*read,(0x0d,1)])
    folded=_fold_zero_tests(source,binding(),local_webs)
    assert all(r in folded for r in read) and (0x41,TH) not in folded and (0x10,FIND) not in folded
    assert [r for r in folded if r[0] in (EXCEPTION_REGION,0x11)]==[(EXCEPTION_REGION,0),(0x11,3,0)]
    for other in ([*read,(0x0d,2)],[(0x20,0),(0x41,1),(0x3a,0,0)],[(0x10,90)],[(0x03,),(0x0b,)],
                  [(0x41,TH),(0x1a,)],[(0x41,1),(0x24,0)]):
        original=sequence(other)
        assert _fold_zero_tests(original,binding(),local_webs)==original


def test_catch_preserves_private_stack_writes_between_flag_clear_and_read():
    from grea.recovery.code.wasm.wasm_catch_regions import _fold_zero_tests
    clause = [(0x41, W), (0x10, FIND), (0x1a,)]
    test = [(0x20, 3), (0x41, 1), (0x46,), (0x04,), *clause, (0x0b,)]

    def source(pointer, offset, tail=()):
        store = [pointer, (0x20, 0), (0xb2,), (0x38, 2, offset)]
        return _distinct(PROLOGUE + TRY(0) + CLEAR + store + FLAG(3) + test + list(tail) + EPILOGUE + [(0x0b,)])

    raw = source((0x20, 2), 12)
    folded = _fold_zero_tests(raw, binding(), local_webs)
    assert (0x41, TH) not in folded and (0x10, FIND) not in folded
    assert [(0x20, 2), (0x20, 0), (0xb2,), (0x38, 2, 12)] in [folded[i:i+4] for i in range(len(folded))]
    for raw in (source((0x20, 0), 12), source((0x20, 2), 13), source((0x41, TH), 0),
                source((0x20, 2), 0, [(0x20, 0), (0x21, 2)])):
        assert _fold_zero_tests(raw, binding(), local_webs) == raw


def test_forwarded_result_writes_keep_the_call_and_the_live_catch():
    from grea.recovery.code.wasm.wasm_catch_regions import _fold_zero_tests

    sig = dict(params=[0x7f, 0x7f], results=[])
    leaf = [(0x20, 0), (0x20, 1), (0x36, 2, 4)]
    # Pass the destination second, then first, so reversing the WASM stack order would write outside the frame.
    forward = [(0x20, 1), (0x20, 0), (0x10, 112), (0x0f,), (0x0b,)]
    outer = [(0x20, 0), (0x20, 2), (0x41, 8), (0x6a,), (0x10, 111)]
    flag_test = [(0x20, 3), (0x41, 1), (0x46,), (0x04,), (0x41, W), (0x10, FIND), (0x1a,), (0x0b,)]
    original = _distinct(PROLOGUE + TRY(0) + CLEAR + outer + FLAG(3) + flag_test + EPILOGUE + [(0x0b,)])

    def fold(body, *, callee_sig=sig, quiet=True, zero=None):
        facts = binding()
        existing = facts['signature']
        bodies = {111: dict(typeSignature=sig, code=forward), 112: dict(typeSignature=callee_sig, code=body)}
        facts.update(signature=lambda fn: sig if fn in bodies or fn == 113 else existing(fn), function=bodies.get,
                     cannot_throw=lambda target: quiet and target == ('fn', 111), frame_zero=zero)
        return _fold_zero_tests(original, facts, local_webs)

    folded = fold(leaf + [(0x0b,)])
    assert [r for r in folded if r[0] in (EXCEPTION_REGION, 0x10, 0x11)] == [
        (EXCEPTION_REGION, 0), (0x11, 3, 0), (0x10, 111)]
    assert (0x41, TH) not in folded
    for body in (
        [(0x20, 1), (0x20, 0), (0x36, 2, 4)],  # external destination
        [(0x20, 0), (0x20, 1), (0x36, 2, 5)],  # extends one byte beyond the caller's frame
        [(0x41, TH), (0x28, 2, 0), (0x1a,)], [(0x20, 0), (0x24, 0)],
        [(0x20, 0), (0x20, 1), (0x10, 111)], [(0x20, 0), (0x10, 90)],
        [(0x20, 0), (0x20, 1), (0x41, 0), (0x11, 3, 0)], [(0x0f,), *leaf],
        [(0x41, 0), (0x1a,)] * 165,
    ):
        assert fold(body + [(0x0b,)]) == original
    assert fold(leaf + [(0x0b,)], callee_sig=dict(params=[0x7f], results=[])) == original
    assert fold(leaf + [(0x0b,)], quiet=False) == original
    def fill(size):
        return [(0x20, 0), (0x41, size), (0x10, 113), (0x0b,)]
    def verified_zero(fn, at, size):
        return fn == 113 and at == 8 and size > 0
    assert fold(fill(8), zero=verified_zero) == folded
    assert fold(fill(8)) == original
    assert fold(fill(9), zero=verified_zero) == original


def test_typed_catch_binds_an_invoke_wrapper_in_the_shared_table():
    wrapper_slot, wrapper_type = 240, 17
    proof = dict(tableSlot=wrapper_slot, functionIndex=47, segmentSha256='a'*64, sha256='b'*64)
    def wrapped(site, resolve, table=0):
        indirect = []
        for row in site:
            indirect.extend([(0x41, wrapper_slot), (0x11, wrapper_type, table)] if row == (0x10, INVOKE_VII) else [row])
        original = method(site=indirect)
        regions = []
        out, _ = rewrite(original, LOCALS, 2, dict(binding(), invoke_wrapper=resolve), regions, local_webs)
        return original, out, regions

    def resolve(slot, index):
        if (slot, index) == (wrapper_slot, wrapper_type):
            return binding()['invokes'][INVOKE_VII], proof

    _, recovered, regions = wrapped(SITE, resolve)
    assert regions == [dict(REGION, invokeWrapper=proof)]
    assert (0x41, wrapper_slot) not in recovered and (0x41, 50) in recovered
    for missing, table in ((lambda *_: None, 0), (resolve, 1)):
        original, unchanged, regions = wrapped(SITE, missing, table)
        assert unchanged == original and not regions


def test_recovered_clauses_are_printed_with_their_class_and_the_object_they_caught():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_enumerator_loops import encode
    from recovery.code.wasm.test_wasm_state_methods import field
    void = dict(identity='void', storage='void', type='void')
    target = dict(metadataMethodIndex=70, name='Run', owner='Game.Worker', static=False, parameters=[], result=dict(void), evidence={})
    fields = {16: field('reference', '18:12', 'Last', 'Game.Failure')}
    again = [(0x20, 0), (0x41, 0), (0x41, 50), (0x11, 3, 0)]                    # this.Run() in the handler
    keep = [(0x20, 0)] + TOP + [(0x36, 2, 16)]                                  # this.Last = the caught object

    def lifted(handler, caught='Game.Failure'):
        usage = lambda address: dict(kind='type-info', type=dict(name=caught, typeDefinitionIndex=12))
        made = lower(encode(method(handler=handler), 6), fields, [], dict(void), object_abi=True, exceptions=binding(), resolve_usage=usage,
                     owner_index=9, call_signatures=TYPES, calls={('indirect', 50, 3): target})
        return ' '.join(made['source'].split()), made

    text, made = lifted(again)
    assert 'try { this.@Run(); } catch (Game.Failure) { this.@Run(); }' in text
    assert [(e['catchType'], e['tableSlot'], e['handler']) for e in made['stateIR']['operations'] if e['kind'] == 'exception-region'] == [('Game.Failure', 50, 'jump')]
    assert made['dependenciesNotClaimedRestored'] == [70]
    # The handler uses the exception: the clause names it and hands it on.
    text, _ = lifted(keep)
    assert '} catch (Game.Failure greaCaught0) {' in text and ' = greaCaught0;' in text and 'this.@Last = ' in text
    # A clause for every object is the bare one; it has no object to hand on.
    text, _ = lifted(again, caught='object')
    assert 'try { this.@Run(); } catch { this.@Run(); }' in text
    with pytest.raises(ValueError, match='catches every object and uses it'):
        lifted(keep, caught='object')
