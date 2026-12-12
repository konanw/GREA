from recovery.code.wasm import test_catch_regions as catches
from recovery.code.wasm import test_finally_regions as cleanups
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed
import pytest

from grea.recovery.code.wasm.wasm_catch_regions import rewrite
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower

TYPES = dict(catches.TYPES)
TYPES.update(cleanups.TYPES)
DESTRUCTOR, RAISE, MARK = cleanups.DESTRUCTOR, cleanups.RETHROW, 92
USE = catches.USAGE
FRAME = 16
W, FIND, TEMP, TYPEID, BEGIN, RESUME = (catches.W, catches.FIND, catches.TEMP, catches.TYPEID, catches.BEGIN, catches.RESUME)
CLEAR, FLAG, BODY_SLOT, END_SLOT, DESTRUCTOR_SLOT = catches.CLEAR, catches.FLAG, 50, 262, 77
LOCALS = catches.LOCALS + (0x7F,)
PROLOGUE = catches.PROLOGUE[:1] + [(0x41, 48)] + catches.PROLOGUE[2:]
EPILOGUE = catches.EPILOGUE[:1] + [(0x41, 48)] + catches.EPILOGUE[2:]
D_BODY = [(0x20, 0), (0x28, 2, 4), (0x28, 2, 0), (0x41, 0), (0x10, 91)]
LOOKUP = [(0x41, W), (0x10, FIND), (0x21, 4), (0x10, TEMP), (0x21, 8)]
TYPE = [(0x20, 8), (0x41, W), (0x10, TYPEID), (0x47,)]
FAILED = [(0x20, 3), (0x41, 1), (0x46,)]


def source(*, unwind_slot=DESTRUCTOR_SLOT, unwind_frame=FRAME, after_setup=()):
    setup = [(0x20, 2), (0x20, 0), (0x36, 2, 36)] + cleanups.construct(FRAME, 24, captured=36) + list(after_setup)
    normal = (CLEAR + [(0x41, DESTRUCTOR_SLOT), (0x20, 2), (0x41, FRAME), (0x6A,),
                       (0x10, catches.INVOKE_II), (0x1A,)] + FLAG(3))
    save = [(0x20, 2), (0x20, 4), (0x10, BEGIN), (0x28, 2, 0), (0x36, 2, FRAME)]
    end = CLEAR + [(0x41, END_SLOT), (0x10, catches.INVOKE_V)] + FLAG(3)
    # Reuse the outer catch's type test with the actual exception/selector
    # from the failed end_catch, or the original foreign exception.
    inner = ([(0x02,), (0x02,)] + catches.SITE + FAILED[:-1] + [(0x47,), (0x0D, 1)]
             + LOOKUP + TYPE + [(0x0D, 0)] + save + end + FAILED[:-1] + [(0x47,), (0x0D, 1)] + LOOKUP
             + [(0x0B,)] + cleanups.release(unwind_frame, unwind_slot) + [(0x0C, 1), (0x0B,)])
    run = normal + FAILED + [(0x04,)] + LOOKUP + [(0x05,), (0x20, 0), (0x41, 0), (0x10, MARK)] + EPILOGUE + [(0x0B,), (0x0B,)]
    pad = TYPE + catches.pad(3, 1, 0)[7:]
    handler = [(0x20, 0)] + catches.TOP + [(0x41, 0), (0x10, 90)]
    return catches._distinct(PROLOGUE + catches.STACK + [(0x02,)] * 5
                             + setup + inner + run + pad + handler + catches.POP + EPILOGUE
                             + [(0x0B,)] + catches.TAILS)


def binding():
    made = catches.binding()
    cleanup = cleanups.binding(destructor=D_BODY + cleanups.D_TAIL)
    record = cleanup['function'](DESTRUCTOR)
    original = made['signature']
    signatures = {91: dict(params=[0x7F, 0x7F], results=[]), MARK: dict(params=[0x7F, 0x7F], results=[]),
                  90: dict(params=[0x7F, 0x7F, 0x7F], results=[])}
    made.update(function=cleanup['function'], slot_body=lambda slot: record if slot == DESTRUCTOR_SLOT else None,
                slot_function=cleanup['slot_function'], signature=lambda fn: signatures.get(fn) or original(fn),
                type=TYPES.get, type_index=lambda sig: next((i for i, s in TYPES.items() if sig == s), None))
    made['fault_call'] = lambda owner, rows, rethrow=False: (rows, dict(functionIndex=RAISE, sha256='a' * 64)) if (
        owner is None and rethrow and rows == [(0x10, RAISE)]) else None
    return made


def recovered():
    void = dict(identity='void', storage='void', type='void')
    exception = dict(identity='18:12', type='CleanupFailure', typeDefinitionIndex=12, storage='reference')

    def target(index, name, parameters=()):
        return dict(metadataMethodIndex=index, name=name, owner='CleanupFixture', receiverIdentity='owner',
                    receiverTypeIndex=9, static=False, parameters=list(parameters), result=void, evidence={})

    return lower(
        encode(source(), len(LOCALS)), {}, [], void, object_abi=True, exceptions=binding(),
        resolve_usage=lambda a: dict(kind='type-info', type=dict(name='CleanupFailure', typeDefinitionIndex=12)) if a == USE else None,
        owner_index=9, owner_type='CleanupFixture', call_signatures=TYPES,
        calls={('indirect', BODY_SLOT, 3): target(1, 'Body'), ('direct', 91, 0): target(2, 'Dispose'),
               ('direct', 90, 0): target(3, 'Handled', [exception]), ('direct', MARK, 0): target(4, 'Mark')},
        receiver_compatible=lambda a, b: a == b, exception_root=11)


def fixture_source():
    method = recovered()
    assert method['kind'] == 'typed-object-ir' and not method['requiredRuntimeSupport']
    operations = method['stateIR']['operations']
    assert [op['captures'] for op in operations if op['kind'] == 'shared-exception-cleanup'] == [[36]]
    return '''using System;
using System.Runtime.CompilerServices;

sealed class CleanupFailure : Exception { }
sealed class BodyFailure : Exception { }

sealed class CleanupFixture {
    Exception bodyFailure, cleanupFailure, observed;
    string events = "";

    [MethodImpl(MethodImplOptions.NoInlining)]
    void Body() {
        events += "body ";
        if (bodyFailure != null) throw bodyFailure;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    void Dispose() {
        events += "dispose ";
        if (cleanupFailure != null) throw cleanupFailure;
    }

    void Handled(CleanupFailure exception) {
        events += "catch ";
        observed = exception;
    }

    void Mark() { events += "return "; }

    void Run() {
''' + method['source'] + '''
    }

    string Check(Exception body, Exception cleanup, bool caught, string expectedEvents, Exception expected) {
        bodyFailure = body;
        cleanupFailure = cleanup;
        observed = null;
        events = "";
        Exception escaped = null;
        try { Run(); } catch (Exception e) { escaped = e; }
        if (events != expectedEvents)
            return "events=" + events + " expected=" + expectedEvents;
        if (!ReferenceEquals(caught ? observed : escaped, expected) || (caught ? escaped : observed) != null)
            return "exception identity or dispatch";
        if (expected != null && expected == body && (expected.StackTrace?.Contains("CleanupFixture.Body") != true))
            return "original throw frame=" + expected.StackTrace;
        return null;
    }

    public static int Main() {
        var fixture = new CleanupFixture();
        var normal = "body dispose return ";
        var caught = "body dispose catch ";
        var escaping = "body dispose ";
        var original = new BodyFailure();
        var matchedBody = new CleanupFailure();
        var replacement = new CleanupFailure();
        var unhandledCleanup = new BodyFailure();
        string[] failures = {
            fixture.Check(null, null, false, normal, null),
            fixture.Check(null, replacement, true, caught, replacement),
            fixture.Check(original, null, false, escaping, original),
            fixture.Check(matchedBody, null, true, caught, matchedBody),
            fixture.Check(original, replacement, true, caught, replacement),
            fixture.Check(matchedBody, unhandledCleanup, false, escaping, unhandledCleanup),
            fixture.Check(null, null, false, normal, null)
        };
        for (int i = 0; i < failures.Length; i++)
            if (failures[i] != null) {
                Console.WriteLine("cleanup case " + (i + 1) + " " + failures[i]);
                return i + 1;
            }
        return 0;
    }
}
'''



@pytest.mark.parametrize('options, verify_rethrow', [
    ({'unwind_slot': DESTRUCTOR_SLOT + 1}, True),
    ({'unwind_frame': FRAME + 4}, True),
    ({'after_setup': [(0x20, 2), (0x42, 0), (0x37, 2, FRAME - 4)]}, True),
    ({}, False),
])
def test_shared_cleanup_requires_the_same_unwind_object_and_verified_rethrow(options, verify_rethrow):
    raw = source(**options)
    facts = dict(binding(), localCallSlots=True, enclosingCleanup=True, sharedCleanup=True)
    if not verify_rethrow:
        facts['fault_call'] = lambda *args, **kwargs: None
    regions = []
    assert rewrite(raw, LOCALS, 2, facts, regions, local_webs) == (raw, LOCALS)
    assert regions == []


def test_shared_cleanup_preserves_order_exception_dispatch_and_reentry(tmp_path):
    run_managed(tmp_path, fixture_source())
