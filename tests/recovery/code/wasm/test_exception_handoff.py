import pytest

from grea.recovery.code.wasm import wasm_finally_regions as regions
from grea.recovery.code.wasm.wasm_enclosing_cleanup import dispatch_read
from grea.recovery.code.wasm.wasm_state_frames import extract
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower
from recovery.code.wasm import test_catch_regions as catches
from recovery.code.wasm import test_finally_regions as cleanup
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed

WORD = 0x7f
FP = (0x20, 2)
VOID = dict(identity='void', storage='void', type='void')
OBJECT = dict(identity='object', storage='reference', type='object')
BOOL = dict(identity='bool', storage='bool', type='bool')
WORD_LOAD = (0x28, 2, 0)
HANDOFF_SLOT = 81
ENTER, EXIT, RELEASE = 65, 66, 92
RECEIVER, FLAG = 60, 59
SEGMENT = 'a' * 64


def test_resume_accepts_both_wrapper_and_cleanup_handles():
    binding = catches.binding()
    code = [(0x41, catches.W), (0x10, catches.FIND), (0x21, 4), (0x10, catches.CLEANUP), (0x21, 4),
            (0x20, 4), (0x10, catches.RESUME)]
    assert dispatch_read(code, 5, {2, 4}, binding)
    assert not dispatch_read([*code[:-1], (0x10, catches.BEGIN)], 5, {2, 4}, binding)
    assert not dispatch_read([(0x41, 0), *code[1:]], 5, {2, 4}, binding)


def private_subframe():
    temp = (0x20, 6)
    return [(0x23, 0), (0x41, 16), (0x6b,), (0x21, 6), temp, (0x24, 0),
            temp, (0x41, 0), (0x3a, 0, 15), temp, temp, (0x2d, 0, 15), (0x3a, 0, 15),
            temp, (0x41, 16), (0x6a,), (0x24, 0)]


def test_discarded_private_subframe_must_not_read_other_bytes_or_publish_its_address():
    scratch = private_subframe()
    raw = cleanup.HEAD[:6] + scratch + cleanup.TAIL
    assert extract(raw)[0] == [(0x0b,)]
    variations = [scratch[:11] + [(0x2d, 0, 14)] + scratch[12:],
                  scratch + [(0x20, 6), (0x1a,)]]
    for changed in variations:
        with pytest.raises(ValueError, match='global access'):
            extract(cleanup.HEAD[:6] + changed + cleanup.TAIL)


def monitor_source(*, flag_first=False, second_call=None):
    receiver = [FP, (0x20, 0), (0x36, 2, RECEIVER)]
    flag = [FP, (0x41, 0), (0x3a, 0, FLAG)]
    setup = (flag + receiver if flag_first else receiver + flag) + [
             FP, (0x41, 0), (0x36, 2, 16), FP, FP, (0x41, FLAG), (0x6a,), (0x36, 2, 20),
             FP, FP, (0x41, RECEIVER), (0x6a,), (0x36, 2, 24)]
    invoke = [*cleanup.CLEAR, (0x41, ENTER), FP, (0x28, 2, RECEIVER), FP, (0x41, FLAG),
              (0x6a,), (0x41, 0), (0x10, cleanup.INVOKE_III), *catches.FLAG(3)]
    release = [FP, (0x41, 16), (0x6a,), (0x41, 77), (0x11, 7, 0), (0x1a,)]
    pad = cleanup.catch(16, [(16, 77)], [])
    protection = invoke + pad
    if second_call is not None:
        early = cleanup.catch(16, [(16, 77)], [(0x0c, 1)])
        protection = [(0x02,), *invoke, *early, *second_call, *pad, (0x0b,)]
    return [*cleanup.HEAD[:6], *setup, *protection, *release, *cleanup.TAIL]


def monitor_binding(*, same_module=False):
    get = (0x20, 0)
    code = [get, (0x28, 2, 4), (0x2d, 0, 0), (0x04,), get, (0x28, 2, 8), WORD_LOAD,
            (0x41, 0), (0x10, RELEASE), (0x0b,), *cleanup.D_TAIL]
    fn = dict(code=code, locals=(WORD,), typeSignature=dict(params=[WORD], results=[WORD]),
              sha256='c' * 64)
    owner = None if same_module else SEGMENT
    if owner:
        fn['foreign'] = owner
    identity = ('foreign', SEGMENT, RELEASE) if owner else ('fn', RELEASE)
    binding = cleanup.wide(slot_body=lambda slot: fn if slot == 77 else None,
                           slot_identity=lambda slot: identity if slot == EXIT else None,
                           relocate_finally=lambda rows, owner: None,
                           monitor_acquire=lambda key: dict(tableSlot=ENTER) if key == ('indirect', ENTER, 5) else None,
                           monitor_release=lambda sha, index, kind: (EXIT, dict(sha256='b' * 64)) if
                           (sha, index, kind) == (owner, RELEASE, 3) else None)
    binding['invokes'][cleanup.INVOKE_III] = dict(params=[WORD] * 3, results=[])
    signature = binding['signature']
    binding['signature'] = lambda fn: dict(params=[WORD] * 4, results=[]) if fn == cleanup.INVOKE_III else signature(fn)
    binding['types'] = {**cleanup.TYPES, 5: dict(params=[WORD] * 3, results=[])}
    binding['type'] = binding['types'].get
    binding['type_index'] = lambda sign: next((i for i, value in binding['types'].items() if value == sign), None)
    return binding


def transparent_source():
    outer_release = [FP, (0x41, 40), (0x6a,), (0x10, cleanup.OUTER), (0x1a,)]
    invoke = list(cleanup.release(16, 77)[:16])
    invoke = invoke[:invoke.index((0x20, 5))]
    invoke[invoke.index((0x21, 5))] = (0x21, 3)
    return [*cleanup.HEAD, *cleanup.construct(40, 32), *cleanup.construct(16, 8),
            *cleanup.call(50), *cleanup.catch(16, [(16, 77), (40, 78)], []),
            *invoke, *cleanup.catch(40, [(40, 78)], []), *outer_release, *cleanup.TAIL]


def transparent_binding():
    tag = (0x41, 6000)
    tail = list(cleanup.D_TAIL)
    tail[6:7] = [(0x41, HANDOFF_SLOT), (0x11, 8, 0)]
    inner = [(0x20, 0), (0x28, 2, 4), (0x1a,), tag, WORD_LOAD, (0x1a,), *tail]
    outer = [(0x20, 0), (0x28, 2, 4), WORD_LOAD, (0x41, 0), (0x10, 91), *cleanup.D_TAIL]
    made = cleanup.wide(destructor=outer, transparentChildren=True, readable_word=lambda at: at == tag[1])
    original = made['function']
    other = dict(original(cleanup.DESTRUCTOR), code=inner, sha256='d' * 64)
    made['slot_body'] = lambda slot: other if slot == 77 else original(cleanup.OUTER) if slot == 78 else None
    made['fault_call'] = lambda owner, rows, *, rethrow: ([], dict(tableSlot=HANDOFF_SLOT)) if (
        owner is None and rethrow and rows == [(0x41, HANDOFF_SLOT), (0x11, 8, 0)]) else None
    return made


def test_folded_release_requires_the_same_capture_and_unmodified_receiver():
    raw = monitor_source()
    binding = monitor_binding()
    assert cleanup.lowered(raw, binding, cleanup.LOCALS + (WORD,))[2][0]['relocatedCalls'][0]['tableSlot'] == EXIT
    at = raw.index((0x10, cleanup.INVOKE_III))
    start = raw[:at].index((0x28, 2, RECEIVER))
    changed = [*raw[:start], (0x28, 2, RECEIVER - 4), *raw[start + 1:]]
    overwrite = [FP, (0x41, 0), (0x36, 2, RECEIVER - 1)]
    tail = len(raw) - len(cleanup.TAIL) - 6
    for candidate in (changed, [*raw[:tail], *overwrite, *raw[tail:]]):
        assert not cleanup.lowered(candidate, binding, cleanup.LOCALS + (WORD,))[2]


def test_local_folded_release_pairs_with_one_enter_in_a_multi_call_region():
    binding = monitor_binding(same_module=True)
    raw = monitor_source(flag_first=True, second_call=cleanup.call(50))
    record, = cleanup.lowered(raw, binding, cleanup.LOCALS + (WORD,))[2]
    assert record['protectedCalls'] == 2
    release, = record['relocatedCalls']
    assert (release['tableSlot'], release['receiverFrameOffset'], release['lockTakenFrameOffset']) == (EXIT, RECEIVER, FLAG)
    # A second acquisition invalidates the pairing even when its operands match.
    start = raw.index((0x41, ENTER)) - len(cleanup.CLEAR)
    enter = raw[start:raw.index((0x10, cleanup.INVOKE_III)) + 1] + catches.FLAG(3)
    duplicate = monitor_source(flag_first=True, second_call=enter)
    assert not any(proof.get('relocatedCalls') for proof in cleanup.lowered(duplicate, binding, cleanup.LOCALS + (WORD,))[2])


def test_transparent_child_requires_a_live_constructor_and_pinned_rethrow():
    raw, binding = transparent_source(), transparent_binding()
    records = cleanup.lowered(raw, binding)[2]
    assert len(records) == 1
    assert records[0]['transparentChildren'][0]['frameObject'] == 16
    start = raw.index((0x10, cleanup.INVOKE_VII)) - 6
    rewrite = regions._rewrite
    for alternate, facts in (
        (raw, dict(binding, readable_word=lambda _: False)),
        ([*raw[:start], FP, (0x41, 0), (0x3a, 0, 17), *raw[start:]], binding),
    ):
        with pytest.raises(regions._Unsupported):
            rewrite(cleanup._distinct(alternate), cleanup.LOCALS, 2, facts, [], local_webs)


def fixture_source(entry='Main'):
    def target(index, name, owner, params=(), static=False):
        return dict(metadataMethodIndex=index, name=name, owner=owner, static=static,
                    receiverIdentity='owner', parameters=list(params), result=VOID, evidence={})

    lock = monitor_binding()
    monitor = 'System.Threading.Monitor'
    guarded = lower(encode(monitor_source(), len(cleanup.LOCALS) + 1), {}, [dict(OBJECT, name='gate')], VOID,
                    static=True, object_abi=True, exceptions=lock, call_signatures=lock['types'],
                    frame_plan=[(FLAG, dict(size=1, alignment=1, fields={0: BOOL}))],
                    calls={('indirect', ENTER, 5): target(1, 'Enter', monitor, [OBJECT, dict(BOOL, byRef='ref')], True),
                           ('indirect', EXIT, 3): target(2, 'Exit', monitor, [OBJECT], True)})
    owner = dict(OBJECT, identity='owner', type='ExceptionHandoffFixture', typeDefinitionIndex=9)
    nested = lower(encode(transparent_source(), len(cleanup.LOCALS)), {}, [], VOID, object_abi=True,
                   owner_index=9, owner_type=owner['type'], exceptions=transparent_binding(),
                   frame_plan=[(28, dict(size=4, alignment=4, fields={0: owner}))], calls={
                       ('indirect', 50, 3): target(3, 'Body', 'ExceptionHandoffFixture'),
                       ('direct', 91, 0): target(4, 'Cleanup', 'ExceptionHandoffFixture')})
    assert all(r['kind'] == 'typed-object-ir' and not r['requiredRuntimeSupport'] for r in (guarded, nested))
    return '''
sealed class ExceptionHandoffFixture {
    System.Exception failure;
    int calls, cleanups;
    void Body() { calls++; if (failure != null) throw failure; }
    void Cleanup() { cleanups++; }
    void Run() { ''' + nested['source'] + ''' }
    static void Guarded(object gate) { ''' + guarded['source'] + ''' }
    public static int ''' + entry + '''() {
        var gate = new object();
        Guarded(gate);
        if (System.Threading.Monitor.IsEntered(gate)) return 1;
        try { Guarded(null); return 2; } catch (System.ArgumentNullException) { }
        var fixture = new ExceptionHandoffFixture();
        fixture.Run();
        if (fixture.calls != 1 || fixture.cleanups != 1) return 3;
        var failure = new System.InvalidOperationException();
        fixture.failure = failure;
        try { fixture.Run(); return 4; }
        catch (System.Exception e) {
            return object.ReferenceEquals(e, failure) && fixture.calls == 2 && fixture.cleanups == 2 ? 0 : 5;
        }
    }
}
'''


def test_recovered_lock_and_cleanup_preserve_normal_and_exceptional_exits(tmp_path):
    run_managed(tmp_path, fixture_source())
