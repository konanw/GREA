from copy import deepcopy

import pytest

from recovery.code.wasm import test_shared_exception_cleanup as shared
from recovery.code.wasm import test_catch_regions as catches
from recovery.code.wasm import test_finally_regions as cleanups
from recovery.code.wasm.test_erased_receiver import run_managed
from grea.recovery.code.wasm.wasm_catch_regions import rewrite
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower


OUTER, INNER = 16, 24
OUTER_SLOT, INNER_SLOT = shared.DESTRUCTOR_SLOT, 78
FRAME_SIZE = 64
CAPTURE = 52
INNER_DISPOSE = 93
BLOCK, END = (0x02,), (0x0B,)
LOOKUP, TYPE, FAILED, FLAG, CLEAR = (shared.LOOKUP, shared.TYPE, shared.FAILED, shared.FLAG, shared.CLEAR)


def native_call(slot, frame):
    return CLEAR + [(0x41, slot), (0x20, 2), (0x41, frame), (0x6A,),
                    (0x10, catches.INVOKE_II), (0x1A,)] + FLAG(3)


def catch_prefix(frame):
    return (TYPE + [(0x0D, 0), (0x20, 2), (0x20, 4), (0x10, shared.BEGIN),
                    (0x28, 2, 0), (0x36, 2, frame)] + CLEAR + [(0x41, shared.END_SLOT), (0x10, catches.INVOKE_V)]
            + FLAG(3) + FAILED[:-1] + [(0x47,), (0x0D, 1)] + LOOKUP)


def source(*, inner_frame=INNER, prelude=()):
    prologue = shared.PROLOGUE[:1] + [(0x41, FRAME_SIZE)] + shared.PROLOGUE[2:]
    leave = shared.EPILOGUE[:1] + [(0x41, FRAME_SIZE)] + shared.EPILOGUE[2:]
    setup = ([(0x20, 2), (0x20, 0), (0x36, 2, CAPTURE)] + list(prelude)
             + cleanups.construct(OUTER, INNER, captured=CAPTURE))
    inner = ([BLOCK] * 2 + catches.SITE + FAILED[:-1] + [(0x47,), (0x0D, 1)] + LOOKUP
             + catch_prefix(inner_frame) + [END]
             + cleanups.release(inner_frame, INNER_SLOT) + [(0x0C, 1), END]
             + native_call(INNER_SLOT, inner_frame) + FAILED[:-1] + [(0x47,), (0x0D, 2)] + LOOKUP)
    normal = ([BLOCK] * 3 + cleanups.construct(inner_frame, 40, captured=CAPTURE) + inner + [END]
              + catch_prefix(OUTER) + [END]
              + cleanups.release(OUTER, OUTER_SLOT) + [(0x0C, 1), END]
              + native_call(OUTER_SLOT, OUTER) + FAILED + [(0x04,)] + LOOKUP
              + [(0x05,), (0x20, 0), (0x41, 0), (0x10, shared.MARK)] + leave + [END, END])
    pad = TYPE + catches.pad(3, 1, 0)[7:]
    handler = [(0x20, 0)] + catches.TOP + [(0x41, 0), (0x10, 90)]
    return catches._distinct(prologue + catches.STACK + [BLOCK] * 5 + setup + normal
                             + pad + handler + catches.POP + leave + [END] + catches.TAILS)


def binding():
    facts = shared.binding()
    resolve, signature = facts['slot_body'], facts['signature']
    inner = deepcopy(resolve(OUTER_SLOT))
    inner['code'] = [*shared.D_BODY[:-1], (0x10, INNER_DISPOSE), *cleanups.D_TAIL]
    inner['sha256'] = 'b' * 64
    facts['slot_body'] = lambda slot: inner if slot == INNER_SLOT else resolve(slot)
    facts['signature'] = lambda fn: signature(91) if fn == INNER_DISPOSE else signature(fn)
    return facts


def recovered():
    void = dict(identity='void', storage='void', type='void')
    exception = dict(identity='18:12', type='CleanupFailure', typeDefinitionIndex=12, storage='reference')

    def target(index, name, parameters=()):
        return dict(metadataMethodIndex=index, name=name, owner='NestedCleanupFixture', receiverIdentity='owner',
                    receiverTypeIndex=9, static=False, parameters=list(parameters), result=void, evidence={})

    return lower(
        shared.encode(source(), len(shared.LOCALS)), {}, [], void,
        object_abi=True, exceptions=binding(), owner_index=9, owner_type='NestedCleanupFixture',
        resolve_usage=lambda a: dict(kind='type-info', type=dict(name='CleanupFailure', typeDefinitionIndex=12)) if a == shared.USE else None,
        call_signatures=shared.TYPES,
        calls={('indirect', shared.BODY_SLOT, 3): target(1, 'Body'), ('direct', 91, 0): target(2, 'OuterDispose'),
               ('direct', INNER_DISPOSE, 0): target(5, 'InnerDispose'),
               ('direct', 90, 0): target(3, 'Handled', [exception]), ('direct', shared.MARK, 0): target(4, 'Mark')},
        receiver_compatible=lambda a, b: a == b, exception_root=11)


def fixture_source():
    method = recovered()
    assert method['kind'] == 'typed-object-ir' and not method['requiredRuntimeSupport']
    assert sum(op['kind'] == 'shared-exception-cleanup' for op in method['stateIR']['operations']) == 2
    return '''using System;
using System.Runtime.CompilerServices;

sealed class CleanupFailure : Exception { }
sealed class BodyFailure : Exception { }

sealed class NestedCleanupFixture {
    Exception bodyFailure, observed;
    string events = "";
    ProbeEnumerator inner, outer;

    struct ProbeEnumerator : IDisposable {
        readonly NestedCleanupFixture owner;
        readonly string name;
        readonly Exception failure;
        bool disposed;
        public ProbeEnumerator(NestedCleanupFixture owner, string name, Exception failure) {
            this.owner = owner;
            this.name = name;
            this.failure = failure;
            this.disposed = false;
        }
        public void Dispose() {
            if (disposed) throw new InvalidOperationException("repeated cleanup");
            disposed = true;
            owner.events += name + " ";
            if (failure != null) throw failure;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    void Body() {
        events += "body ";
        if (bodyFailure != null) throw bodyFailure;
    }

    void InnerDispose() { inner.Dispose(); }
    void OuterDispose() { outer.Dispose(); }

    void Handled(CleanupFailure exception) {
        events += "catch ";
        observed = exception;
    }

    void Mark() { events += "return "; }

    void Run() {
''' + method['source'] + '''
    }

    string Check(Exception body, Exception innerFailure, Exception outerFailure, bool caught,
                 string expectedEvents, Exception expected) {
        bodyFailure = body;
        inner = new ProbeEnumerator(this, "inner", innerFailure);
        outer = new ProbeEnumerator(this, "outer", outerFailure);
        observed = null;
        events = "";
        Exception escaped = null;
        try { Run(); } catch (Exception e) { escaped = e; }
        if (events != expectedEvents)
            return "events=" + events + " expected=" + expectedEvents;
        if (!ReferenceEquals(caught ? observed : escaped, expected) || (caught ? escaped : observed) != null)
            return "exception identity or dispatch";
        if (expected != null && expected == body && (expected.StackTrace?.Contains("NestedCleanupFixture.Body") != true))
            return "original throw frame=" + expected.StackTrace;
        return null;
    }

    public static int Main() {
        var fixture = new NestedCleanupFixture();
        var normal = "body inner outer return ";
        var caught = "body inner outer catch ";
        var escapes = "body inner outer ";
        var body = new BodyFailure();
        var matching = new CleanupFailure();
        var inner = new CleanupFailure();
        var outer = new CleanupFailure();
        var unhandled = new BodyFailure();
        string[] failures = {
            fixture.Check(null, null, null, false, normal, null),
            fixture.Check(body, null, null, false, escapes, body),
            fixture.Check(matching, null, null, true, caught, matching),
            fixture.Check(null, inner, null, true, caught, inner),
            fixture.Check(body, inner, outer, true, caught, outer),
            fixture.Check(null, inner, unhandled, false, escapes, unhandled),
            fixture.Check(null, null, null, false, normal, null)
        };
        for (int i = 0; i < failures.Length; i++)
            if (failures[i] != null) {
                Console.WriteLine("nested cleanup case " + (i + 1) + " " + failures[i]);
                return i + 1;
            }
        return 0;
    }
}
'''


def test_nested_cleanup_preserves_order_and_exception_identity_with_reused_storage(tmp_path):
    run_managed(tmp_path, fixture_source())


@pytest.mark.parametrize('escape', [False, True])
def test_a_prior_callee_may_use_the_future_cleanup_address_only_without_escape(escape):
    consume = 94
    if escape:
        traffic = [(0x41, 3000), (0x20, 0), (0x36, 2, 0)]
    else:
        traffic = [(0x20, 0), (0x41, 7), (0x36, 2, 0)]
    sig = dict(params=[0x7f], results=[])
    fn = dict(code=[*traffic, (0x0b,)], typeSignature=sig, locals=(), sha256='c' * 64)
    facts = binding()
    get_fn, get_sig = facts['function'], facts['signature']
    facts.update(function=lambda index: fn if index == consume else get_fn(index),
                 signature=lambda index: sig if index == consume else get_sig(index),
                 localCallSlots=True, enclosingCleanup=True, sharedCleanup=True)
    raw = source(prelude=[(0x20, 2), (0x41, OUTER), (0x6a,), (0x10, consume), (0x20, 2), (0x28, 2, OUTER), (0x1a,)])
    regions = []
    changed, _ = rewrite(raw, shared.LOCALS, 2, facts, regions, local_webs)
    assert (changed != raw) == (not escape)
    assert sum('cleanupOwner' in region for region in regions) == (0 if escape else 2)


def test_nested_cleanup_refuses_to_overwrite_live_outer_capture():
    raw = source(inner_frame=OUTER + 4)
    regions = []
    facts = dict(binding(), localCallSlots=True, enclosingCleanup=True, sharedCleanup=True)
    assert rewrite(raw, shared.LOCALS, 2, facts, regions, local_webs) == (raw, shared.LOCALS)
    assert not regions
