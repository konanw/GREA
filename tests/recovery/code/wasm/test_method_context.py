import pytest
from grea.recovery.code.wasm.wasm_method_context import MethodContext
from grea.recovery.code.wasm.wasm_open_context import CONTEXT_CALL

MI = 2            # the hidden MethodInfo argument of `static R M<T>(a, b)`
T = dict(name='T', typeKind=30)
TARGET = dict(metadataMethodIndex=77, name='GetComponent<T>')


def context(kinds, zero=None):
    def entry(slot, kind):
        if kinds.get(slot) != kind:
            raise ValueError('Generic context slot kind differs from its use')
        return (500 + slot if kind == 'method' else T), dict(contextIndex=slot)

    return MethodContext(entry, lambda specification, signature: dict(TARGET, specification=specification, signature=signature),
                         lambda fn: dict(functionIndex=fn) if fn == 61 else (_ for _ in ()).throw(ValueError('not a class lookup')),
                         zero or (lambda key, at, count: None), {7: dict(params=[0x7F, 0x7F], results=[0x7F])})


def slot(k):
    return [(0x20, MI), (0x28, 2, 28), (0x28, 2, 4 * k)]


def test_method_entry_becomes_one_call_of_its_specification():
    for scratch in ([], [(0x24, 3), (0x23, 3)]):
        c = context({1: 'method'})
        code = [(0x20, 0)] + slot(1) + slot(1) + [(0x28, 2, 4)] + scratch + [(0x11, 7, 0), (0x0F,), (0x0B,)]
        assert c.rewrite(code, None, MI) == [(0x20, 0), (CONTEXT_CALL, 1), (0x0F,), (0x0B,)]
        assert c.calls[1]['specification'] == 501 and c.calls[1]['signature'] == dict(params=[0x7F, 0x7F], results=[0x7F])
        assert c.proof == [dict(kind='method-context-call', metadataMethodIndex=77, contextIndex=1)]


def test_bare_method_spec_remains_a_handle_for_the_same_context_slot():
    ctx = context({1:'method', 2:'type'})
    handle = dict(kind='generic-method',methodSpecIndex=501,metadataMethodIndex=77,
                  classArguments=[T],methodArguments=[])
    def usage(index):
        value, proof = ctx.entry(index,'method' if index==1 else 'type')
        return (handle if index==1 else dict(kind='il2cpp-type',type=value)), proof
    ctx.value_usage = usage
    code = slot(1)+[(0x21,3)]+slot(2)+[(0x21,4),(0x0B,)]
    assert ctx.rewrite(code,None,MI)==[(0x41,-2),(0x28,2,0),(0x21,3),(0x41,-3),(0x28,2,0),(0x21,4),(0x0B,)]
    assert ctx.usage(-2)==handle and ctx.usage(-3)==dict(kind='il2cpp-type',type=T) and ctx.calls=={}
    assert [p['kind'] for p in ctx.proof]==['method-context-method-handle','method-context-type']
    with pytest.raises(ValueError,match='slot kind differs'):
        ctx.rewrite(slot(0)+[(0x21,3),(0x0B,)],None,MI)


def test_generic_call_mutates_the_exact_initialized_ref_cell(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_erased_receiver import run_managed
    text = dict(identity='string',storage='reference',type='string')
    number = dict(identity='int',storage='int',type='int')
    target = dict(metadataMethodIndex=77,name='Set<T>',owner='Probe',static=True,parameters=[dict(text,byRef='ref')],
                  result=dict(identity='void',type='void',storage='void'),methodInfoParameter=False,evidence={})
    ctx = MethodContext(lambda slot,kind:(20,dict(contextIndex=slot)),lambda *_:target,None,None,
                        {0:dict(params=[127,127],results=[])})
    slot = '200128021c280200'
    entry = '01027f230041106b21022002240002402000450d00'
    initialize = '2002410036020c'
    # Take the address of the same private cell before fetching the closed method from RGCTX.
    call = '2002410c6a'+slot+slot+'280204110000'
    exit_ = '200228020c4521030b200241106a240020030b'
    def emit(init):
        return lower(bytes.fromhex(entry+init+call+exit_),{},[dict(number,name='active')],number,
                     static=True,object_abi=True,open_context=ctx,
                     frame_plan=[(12,dict(size=4,alignment=4,fields={0:text}))])
    body=emit(initialize)
    assert 'ref greaSlot12' in body['source'] and 77 in body['dependenciesNotClaimedRestored']
    with pytest.raises(ValueError,match='before definite write|precedes definite write'):
        emit('')
    run_managed(tmp_path,'''class Probe {
        static int calls;
        static void Set<T>(ref string item) { ++calls; if(item!=null) throw new System.Exception(); item="done"; }
        static int Test<T>(int active) { BODY }
        static int Main() { return Test<string>(0)==0 && calls==0 && Test<string>(1)==0 && calls==1 ? 0 : 1; }
    }'''.replace('BODY',body['source']))


def test_class_and_type_entries_become_metadata_usages():
    c = context({0: 'class', 3: 'type'})
    code = [(0x20, 0), (0x20, MI), (0x28, 2, 28), (0x41, 0), (0x10, 61), (0x10, 9)] + slot(3) + [(0x21, 3), (0x0B,)]
    out = c.rewrite(code, None, MI)
    assert out == [(0x20, 0), (0x41, -1), (0x28, 2, 0), (0x10, 9), (0x41, -4), (0x28, 2, 0), (0x21, 3), (0x0B,)]
    assert c.usage(-1) == dict(kind='type-info', type=T) and c.usage(-4) == dict(kind='il2cpp-type', type=T) and c.usage(-2) is None
    assert [p['kind'] for p in c.proof] == ['method-context-class', 'method-context-type']
    # The state of one attempt does not leak into the next.
    c.rewrite([(0x0B,)], None, MI)
    assert c.usages == {} and c.proof == [] and c.calls == {}


def test_reference_default_is_a_proven_zero_fill_read_back():
    frame = dict(local=3, size=16)
    fill = [(0x20, 3), (0x41, 12), (0x6A,), (0x41, 4), (0x10, 86), (0x20, 3), (0x28, 2, 12)]
    proven = context({}, lambda key, at, count: dict(functionIndex=key[1]) if (key, at, count) == (('direct', 86, 0), 12, 4) else None)
    code = [(0x20, 3), (0x41, 0), (0x36, 2, 12)] + fill + [(0x21, 0), (0x0B,)]
    assert proven.rewrite(code, frame, MI) == [(0x20, 3), (0x41, 0), (0x36, 2, 12), (0x41, 0), (0x21, 0), (0x0B,)]
    assert proven.proof == [dict(kind='method-default-value', offset=12, source=dict(functionIndex=86))]
    # An unproven fill is left for the ordinary frame rules.
    assert context({}).rewrite(code, frame, MI) == code
    # Another read of the slot would see a fill that is no longer there.
    with pytest.raises(ValueError, match='Generic default frame slot has another use'):
        proven.rewrite(code[:-1] + [(0x20, 3), (0x28, 2, 12), (0x1A,), (0x0B,)], frame, MI)
    with pytest.raises(ValueError, match='Generic default frame slot has another use'):
        proven.rewrite(code[:-1] + [(0x20, 3), (0x41, 12), (0x6A,), (0x1A,), (0x0B,)], frame, MI)


def test_argument_slot_reused_as_a_temporary_is_left_alone():
    c = context({1: 'type'})
    code = slot(1) + [(0x1A,), (0x41, 5), (0x21, MI), tuple([0x20, MI]), (0x1A,), (0x0B,)]
    assert c.rewrite(code, None, MI) == [(0x41, -2), (0x28, 2, 0), (0x1A,), (0x41, 5), (0x21, MI), (0x20, MI), (0x1A,), (0x0B,)]


def test_cached_context_table_keeps_the_same_slot_across_branches_and_register_reuse():
    c = context({1:'method', 0:'type'})
    save = [(0x20,MI),(0x28,2,28),(0x21,3)]
    cached_method = [(0x20,3),(0x28,2,4)]
    call = [(0x28,2,4),(0x11,7,0)]
    # One predecessor keeps the table; another overwrites that physical local and returns.
    guard = [(0x20,0),(0x04,),(0x41,5),(0x21,3),(0x0f,),(0x0b,)]
    code = save + guard + [(0x20,0)] + slot(1) + cached_method + call + [(0x1a,),(0x0b,)]
    assert c.rewrite(code,None,MI) == guard+[(0x20,0),(CONTEXT_CALL,1),(0x1a,),(0x0b,)]
    cached = c.proof[-1]
    assert cached['kind']=='method-context-table-local' and cached['definitions']==[dict(instruction=2,local=3)]
    assert cached['reads']==[dict(instruction=len(save)+len(guard)+4,definitions=[2])]
    # A copied context can still resolve a token after the hidden argument has itself been reused.
    use = [(0x41,5),(0x21,MI),(0x20,3),(0x28,2,0),(0x1a,),(0x20,MI),(0x1a,),(0x0b,)]
    assert c.rewrite(save+use,None,MI) == use[:2]+[(0x41,-1),(0x28,2,0)]+use[4:]
    with pytest.raises(ValueError,match='merges'):
        c.rewrite(save+guard[:4]+guard[5:]+cached_method+[(0x1a,),(0x0b,)],None,MI)
    with pytest.raises(ValueError,match='unsupported source shape'):
        c.rewrite(save+[(0x20,3),(0x24,1),(0x0b,)],None,MI)
    with pytest.raises(ValueError,match='slot kind'):
        c.rewrite(save+[(0x20,0)]+slot(1)+[(0x20,3),(0x28,2,8)]+call+[(0x0b,)],None,MI)


def test_other_uses_of_the_method_info_are_refused():
    cases = {
        'unsupported source shape': [(0x20, MI), (0x28, 2, 16), (0x1A,), (0x0B,)],                           # methodInfo->klass
        'pointer and MethodInfo dispatch differ': slot(1) + slot(1) + [(0x28, 2, 4), (0x1A,), (0x1A,), (0x0B,)],
        'slot kind differs from its use': slot(2) + [(0x1A,), (0x0B,)],                                       # no such type entry
        'not a class lookup': [(0x20, MI), (0x28, 2, 28), (0x41, 0), (0x10, 62), (0x1A,), (0x0B,)],
        'overwritten on this path': [(0x20, 0), (0x04,), (0x41, 1), (0x21, MI), (0x0B,)] + slot(1) + [(0x1A,), (0x0B,)],
    }
    for message, code in cases.items():
        with pytest.raises(ValueError, match=message):
            context({1: 'method', 0: 'class'}).rewrite(code, None, MI)
    with pytest.raises(ValueError, match='two different kinds'):
        c = context({1: 'type'})
        c.entry = lambda k, kind: (T, {})          # the table would answer both questions for one slot
        c.rewrite([(0x20, MI), (0x28, 2, 28), (0x41, 1), (0x10, 61), (0x1A,)] + slot(1) + [(0x1A,), (0x0B,)], None, MI)


def test_reused_methodinfo_register_binds_only_the_registered_class_lookup_slot():
    c=context({3:'class'})
    def lookup(slot,abi):
        if (slot,abi)!=(62,7):
            raise ValueError('different class helper')
        return dict(tableSlot=slot)
    c.table_lookup=lookup
    save=[(0x20,MI),(0x28,2,28),(0x21,MI)]
    query=[(0x20,MI),(0x41,3),(0x41,62),(0x11,7,0),(0x21,MI)]
    ordinary=[(0x20,MI),(0x1a,),(0x0b,)]
    assert c.rewrite(save+query+ordinary,None,MI)==[(0x41,-4),(0x28,2,0),(0x21,MI)]+ordinary
    assert c.proof[0]['lookup']==dict(tableSlot=62)
    with pytest.raises(ValueError,match='different class helper'):
        c.rewrite(save+query[:2]+[(0x41,63)]+query[3:]+ordinary,None,MI)
    with pytest.raises(ValueError,match='overwritten'):
        c.rewrite([(0x20,0),(0x04,)]+save+[(0x0b,)]+query+ordinary,None,MI)


def test_constrained_entry_may_only_be_loaded_and_dropped():
    kinds = {1: 'type', 3: 'constrained-method'}
    c = context(kinds)
    code = [(0x20, 0)] + slot(3) + [(0x1A,)] + slot(1) + [(0x21, 3), (0x0B,)]
    assert c.rewrite(code, None, MI) == [(0x20, 0), (0x41, -2), (0x28, 2, 0), (0x21, 3), (0x0B,)]
    assert c.proof[0] == dict(kind='method-context-unused-constrained-entry', contextIndex=3)
    with pytest.raises(ValueError, match='slot kind differs'):
        context(kinds).rewrite(slot(3) + [(0x21, 3), (0x0B,)], None, MI)
    # An entry of no known kind stays refused, and a described entry keeps its usage when dropped.
    with pytest.raises(ValueError, match='slot kind differs'):
        context(kinds).rewrite(slot(2) + [(0x1A,), (0x0B,)], None, MI)
    assert context(kinds).rewrite(slot(1) + [(0x1A,), (0x0B,)], None, MI) == [(0x41, -2), (0x28, 2, 0), (0x1A,), (0x0B,)]


def test_far_entry_addressed_by_an_explicit_offset_is_the_same_slot():
    def far(k, add=False):
        return [(0x20, MI), (0x28, 2, 28), (0x41, 4 * k if add else -4 * k), (0x6A,) if add else (0x6B,), (0x28, 2, 0)]
    for add in (False, True):
        c = context({16: 'method'})
        code = [(0x20, 0)] + far(16, add) + far(16, add) + [(0x28, 2, 4), (0x11, 7, 0), (0x0F,), (0x0B,)]
        assert c.rewrite(code, None, MI) == [(0x20, 0), (CONTEXT_CALL, 16), (0x0F,), (0x0B,)]
        assert c.proof == [dict(kind='method-context-call', metadataMethodIndex=77, contextIndex=16)]
    # The two reads of one call have to name the same entry, and the offset has to be a whole entry.
    with pytest.raises(ValueError):
        context({16: 'method', 17: 'method'}).rewrite(far(16) + far(17) + [(0x28, 2, 4), (0x11, 7, 0), (0x0B,)], None, MI)
    with pytest.raises(ValueError, match='unsupported source shape'):
        context({16: 'method'}).rewrite([(0x20, MI), (0x28, 2, 28), (0x41, -66), (0x6B,), (0x28, 2, 0), (0x1A,), (0x0B,)], None, MI)
    with pytest.raises(ValueError, match='unsupported source shape'):
        context({16: 'method'}).rewrite([(0x20, MI), (0x28, 2, 28), (0x41, 64), (0x6B,), (0x28, 2, 0), (0x1A,), (0x0B,)], None, MI)
