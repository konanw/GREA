import pytest

from grea.recovery.code.wasm.wasm_control_paths import entry_slice
from grea.recovery.code.wasm.wasm_memory_paths import CallSite, backward_paths, prefix_effects, source_calls
from grea.recovery.code.wasm.wasm_memory_writes import Write, literal, walk_effects


def test_first_reads_cut_off_later_effects_and_branches_that_return_early():
    code = [(0x02,), (0x20, 0), (0x04,), (0x10, 5), (0x0f,), (0x05,), (0x10, 6),
            (0x0b,), (0x03,), (0x20, 0), (0x0d, 1), (0x10, 7), (0x0c, 0),
            (0x0b,), (0x0b,), (0x28, 2, 0), (0x10, 8), (0x28, 2, 0), (0x0b,)]
    # The return arm can never precede the observed read. A back edge may.
    kept = entry_slice(code, {15,17}, stop={15,17})
    assert kept & {3,6,11,15,16,17} == {6,11,15}
    assert entry_slice([(0x02,), (0x0e, (0,1), 1), (0x10, 9), (0x0b,), (0x0b,)], {4}) == {0,1,4}
    with pytest.raises(ValueError, match='label outside'):
        entry_slice([(0x0c, 1), (0x0b,)], {1})


def test_related_returning_calls_contribute_writes_and_preserve_open_dispatch():
    source = 'source'
    upstream, reader, helper, late, trap = ((source,i) for i in range(5))
    code = {
        upstream: [(0x10, 1), (0x0b,)],
        reader: [(0x10, 2), (0x11, 0, 0), (0x28, 2, 0), (0x10, 3), (0x0b,)],
        helper: [(0x02,), (0x20, 0), (0x0d, 0), (0x36, 2, 0), (0x10, 4),
                 (0x00,), (0x0b,), (0x36, 2, 0), (0x0b,)],
        late: [(0x36, 2, 0), (0x0b,)],
        trap: [(0x36, 2, 0), (0x0b,)],
    }
    calls = {
        upstream: (CallSite(0,reader,'direct',1),),
        reader: (CallSite(0,helper,'direct',2), CallSite(1,None,'indirect',0), CallSite(3,late,'direct',3)),
        helper: (CallSite(4,trap,'direct',4),),
    }
    incoming = {reader:[(upstream,calls[upstream][0])]}
    toward = backward_paths(incoming, [reader])
    assert toward[upstream].callee == reader
    def decode(key):
        return code[key], [(i,i+1) for i in range(len(code[key]))], calls.get(key,())
    def effects(key):
        return [(i,'store32',Write(literal(200),literal(4))) for i,row in enumerate(code[key]) if row[0]==0x36]
    result = prefix_effects([upstream], {reader:{2}}, toward, decode, effects)
    assert result['functions'].keys() == {upstream,reader,helper}
    ((owner,offset,_),effect), = result['writes'].items()
    assert (owner,offset) == (helper,7) and effect.relation(201,204) == 'overlap-if-reached'
    assert list(result['boundaries']) == [(reader,1)] and not result['pending'] and not result['errors']
    assert prefix_effects([upstream], {reader:{2}}, toward, decode, effects, max_contexts=1)['pending']==1


def test_initial_dispatch_checks_abi_and_uses_a_dominating_local_ordinal():
    sig = dict(params=[], results=[])
    rows = [(0x41, 6), (0x21, 0), (0x02,), (0x20, 0), (0x11, 0, 0), (0x0b,), (0x0b,)]
    modules = {'one':{},'two':{3:dict(typeSignature=sig)}}
    types = {'one':{0:sig}}
    def dispatch(rows):
        ordinals = {}
        intervals = [(i,i+1) for i in range(len(rows))]
        list(walk_effects(rows,[0x7f],intervals,sig,{},types['one'],indirect_ordinals=ordinals))
        found, = source_calls(rows,'one',modules,{},types,{'one':{6:('two',3)}},{},ordinals)
        return found
    call = dispatch(rows)
    assert call.callee == ('two',3) and call.slot_range == (6,6) and call.kind == 'initial-table'
    amended = rows[:3] + [(0x41, 8),(0x21, 0)] + rows[3:]
    assert dispatch(amended).callee is None
    types['one'][0] = dict(params=[0x7f],results=[])
    assert dispatch(rows).callee is None


def test_dispatch_uses_the_latest_global_write_and_drops_it_at_alias_boundaries():
    sig = dict(params=[], results=[])
    prefix = [(0x41, 42), (0x24, 3)]
    suffix = [(0x23, 3), (0x11, 0, 0), (0x0b,)]
    def ordinal(intervening):
        rows = prefix + intervening + suffix
        spans = [(i,i+1) for i in range(len(rows))]
        ordinals = {}
        list(walk_effects(rows,[],spans,sig,{7:sig},{0:sig},indirect_ordinals=ordinals))
        return ordinals[len(rows)-2]
    assert ordinal([]) == literal(42)
    for between in ([(0x10, 7)], [(0x41, 10), (0x24, 4)], [(0x02,), (0x0b,)]):
        assert ordinal(between).origin == 'global:3'
