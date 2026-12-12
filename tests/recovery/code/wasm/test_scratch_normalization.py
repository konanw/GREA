import pytest

from grea.recovery.code.wasm.wasm_frame_addresses import rematerialize, split_word_snapshots
from grea.recovery.code.wasm.wasm_frame_records import FrameRecords, native_transfers
from grea.recovery.code.wasm.wasm_frame_zero import proves_transfer, returns_first_argument
from grea.recovery.code.wasm.wasm_state_ir import lower, local_webs


INT = dict(identity='int', storage='int', type='int', name='arg')
STRING = dict(identity='string', storage='reference', type='string')


def test_reused_frame_local_and_saved_restore_address_preserve_distinct_definitions(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    head = '01017f 230041206b210120012400'
    body = '20012102 20014107360200 41092101 2002280200 20016a'
    restore = '200241206a2400'

    def recover(code, globals_=frozenset({0})):
        return lower(bytes.fromhex(head+code+'0b'), {}, [INT], INT, static=True, object_abi=True,
                     stack_globals=globals_)

    source = recover(body+restore)
    assert any(op['kind']=='balanced-scratch-frame' for op in source['stateIR']['operations'])
    run_managed(tmp_path, 'class Probe { static int Read(int arg) { '+source['source']+
                ' } static int Main() => Read(17) == 16 ? 0 : 1; }')
    for unproved in (body+'200141206a2400', body+restore+'2002280200', '410104400f0b'+body+restore):
        with pytest.raises(ValueError, match='scratch frame'):
            recover(unproved)
    with pytest.raises(ValueError, match='scratch frame'):
        recover(body+restore, frozenset())


def test_large_frame_keeps_its_proven_bound():
    head = '00230041a0086b22012400'
    tail = '200141a0086a24000b'
    store = '2001410736029c08'
    read = '200128029c08'
    result = lower(bytes.fromhex(head+store+read+tail), {}, [INT], INT, static=True, object_abi=True,
                   stack_globals=frozenset({0}))
    assert any(op.get('size')==1056 for op in result['stateIR']['operations'])
    with pytest.raises(ValueError, match='frame access lacks typed bounds'):
        lower(bytes.fromhex(head+store.replace('9c08','a008')+read+tail), {}, [INT], INT, static=True,
              object_abi=True, stack_globals=frozenset({0}))


def test_large_frame_with_a_balanced_child_checks_both_reservations():
    head = '01027f 230041a0086b22012400'
    outer = '2001410536029c08'
    child = '230041106b22022400 2002410736020c 200228020c'
    release = '200241106a2400'
    tail = '200128029c086a 200141a0086a24000b'

    def recover(block):
        return lower(bytes.fromhex(head + outer + child + block + tail), {}, [INT], INT,
                     static=True, object_abi=True, stack_globals=frozenset({0}),
                     function_signature=lambda _: None)

    result = recover(release)
    proof = next(op for op in result['stateIR']['operations'] if op['kind'] == 'balanced-nested-scratch-frames')
    assert proof['frameBytes'] == 1072
    assert [r['liveBytes'] for r in proof['reservations']] == [1056, 1072]
    for bad in ('200241086a2400', release + '200228020c1a'):
        with pytest.raises(ValueError, match='scratch frame'):
            recover(bad)


def test_native_destination_alias_preserves_call_and_requires_the_original_result_on_every_exit():
    helper = '0020010440 20000f 0b 20000b'
    assert returns_first_argument(bytes.fromhex(helper))
    for changed in (helper.replace('20000f','20010f'), '004100210020000b',
                    '0041000c0020000b', '0041000e000020000b'):
        assert not returns_first_argument(bytes.fromhex(changed))

    get = (0x20,0)
    call = (0x10,7)
    code = [get,(0x20,1),(0x41,8),call,(0x21,1),(0x20,1),(0x28,2,4),(0x0b,)]
    frame = dict(local=0, size=16)
    changed, proof = rematerialize(code, frame, local_webs, copy_result=lambda key: {'functionIndex':7})
    assert changed == [*code[:4],(0x1a,),get,*code[6:]]
    assert proof[0]['source']['functionIndex'] == 7
    assert rematerialize(code, frame, local_webs, copy_result=lambda _:None) == (code, [])
    with_merge = [(0x20,2),(0x04,),*code[:5],(0x05,),(0x41,5),(0x21,1),(0x0b,),*code[5:]]
    # One execution writes the result, another writes a different i32.
    assert rematerialize(with_merge, frame, local_webs, copy_result=lambda _: {'functionIndex':7}) == (with_merge, [])


def test_frame_transfer_proves_both_address_intervals_when_unsigned_branch_changes():
    branch = '200041c000490440'
    write = '20002001280200360200'
    correct = bytes.fromhex('00'+branch+write+'05'+write+'0b20000b')
    assert proves_transfer(correct, 32, 0, 16, 4)
    for changed in (write.replace('280200','280201'), write.replace('360200','360204')):
        for left, right in ((changed,write), (write,changed)):
            assert not proves_transfer(bytes.fromhex('00'+branch+left+'05'+right+'0b20000b'), 32, 0, 16, 4)


def test_indirect_void_clear_and_untyped_words_require_exact_bounds_and_complete_cells():
    frame = dict(local=1, size=32)
    code = [(0x20,1),(0x41,8),(0x41,9),(0x11,3,0),(0x0b,)]
    proof = {'tableSlot':9}

    def resolve(key, at, size):
        return proof if (key,at,size) == (('indirect',9,3),0,8) else None

    transfers = native_transfers(code, frame, None, resolve_zero=resolve)
    assert transfers == {0:(4,None,0,8,proof)}
    assert not native_transfers([*code[:3],(0x11,3,1),code[-1]], frame, None, resolve_zero=resolve)
    assert not native_transfers(code, dict(frame,size=4), None, resolve_zero=resolve)
    assert not native_transfers(code, frame, None, resolve_zero=lambda *_:None)
    seed = (0,dict(size=4,alignment=4,fields={0:STRING}))
    with pytest.raises(ValueError, match='complete layout'):
        FrameRecords(code, frame, [seed], transfers)
    records = FrameRecords(code, frame, [seed], transfers, raw_zero_words=True)
    assert records.slots[0]['storage'] == 'reference'
    assert records.slots[4]['storage'] == 'uint'
    assert records.assign(0,8,set()) == ['greaSlot0 = default;', 'greaSlot4 = default;']
    registered = dict(identity='uint', storage='uint', type='uint', target='Bits', metadataFieldIndex=5)
    seed = (0, dict(size=4, alignment=4, fields={0:registered}))
    records = FrameRecords(code, frame, [seed], transfers, raw_zero_words=True)
    assert records.slots[0] == registered
    assert records.slots[4] == dict(identity='uint', storage='uint', type='uint', rawZeroWord=True)
    partial = (0,dict(size=1, alignment=1, fields={0:dict(identity='byte',storage='byte',type='byte')}))
    with pytest.raises(ValueError, match='complete layout'):
        FrameRecords(code, frame, [partial], transfers, raw_zero_words=True)


def test_wide_snapshot_uses_only_independent_lane_extractions():
    code = [(0x20,0),(0x29,3,0),(0x21,1),(0x20,1),(0xa7,),(0x1a,),
            (0x20,1),(0x42,32),(0x88,),(0xa7,),(0x0b,)]
    frame = dict(local=0,size=16)
    changed, proof = split_word_snapshots(code, frame, 2, local_webs)
    assert changed == [(0x20,0),(0x28,2,0),(0x21,2),(0x20,0),(0x28,2,4),(0x21,3),
                       (0x20,2),(0x1a,),(0x20,3),(0x0b,)]
    assert proof[0]['uses'] == [3,6]
    for changed in ([*code[:7],(0x42,31),*code[8:]], [*code[:8],(0x87,),*code[9:]]):
        assert split_word_snapshots(changed, frame, 2, local_webs) == (changed, [])
    assert split_word_snapshots(code, dict(frame,size=4), 2, local_webs) == (code, [])


def test_unknown_frame_call_observes_live_bytes_and_prevents_later_zero_folding():
    from grea.recovery.code.wasm.wasm_frame_lifetimes import fold_private_zero_fills

    frame = dict(local=0,size=16)
    get = (0x20,0)
    clear = [get,(0x41,4),(0x10,7)]
    overwrite = [get,(0x41,6),(0x36,2,0)]
    escape = [get,(0x10,8)]
    load = [get,(0x28,2,0)]

    def fold(code):
        code = [*code,(0x0b,)]
        transfers = native_transfers(code, frame, None, resolve_zero=lambda *args:{'source':7})
        return fold_private_zero_fills(code, frame, transfers,
                                       lambda fn: dict(params=[127]*(2 if fn == 7 else 1),results=[]),
                                       None, lambda *_:None, local_webs)

    recovered, proof = fold(clear+overwrite+escape+load)
    assert recovered == overwrite+escape+load+[(0x0b,)]
    assert len(proof) == 1
    for code in (clear+escape+load, escape+clear+load, escape+clear+overwrite+load):
        assert fold(code) == (code+[(0x0b,)], [])


def test_partial_zero_recheck_only_replaces_an_emitted_gap_with_evidence():
    from grea.recovery.code.wasm.state_fragment_methods import MethodSteps

    steps = MethodSteps()
    steps.target_members = lambda *_:None
    clear = dict(reason='Object IR zero fill needs a proven frame layout', instruction=5, root=True)
    other = dict(reason='Unproved source field offset', instruction=7, root=True)
    operations = [dict(kind='private-frame-zero-fill', offset=8, bytes=4)]
    result = dict(kind='partial-object-ir', source='proved; remaining_gap();', gaps=[other],
                  dependenciesNotClaimedRestored=[], stateIR=dict(operations=operations))

    def recheck(candidate):
        old = dict(source='gap(); remaining_gap();', gaps=[clear,other])
        attempts = [dict(pattern='typed-object-ir', partialBody=old), dict(pattern='private-frame-zero-fill')]
        steps.recheck_partial_zero_fill(attempts, lambda _: candidate, {}, [], {})
        return attempts

    assert recheck(result)[0]['partialBody']['source'] == result['source']
    for invalid in (dict(result, gaps=[other,clear]), dict(result, gaps=[dict(other,instruction=None)]),
                    dict(result, gaps=[dict(other,reason='New failure')]), dict(result,stateIR=dict(operations=[]))):
        assert recheck(invalid)[0]['partialBody']['gaps'] == [clear,other]


def test_disjoint_frame_transfer_rechecks_wrapper_and_native_body():
    from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods

    wrapper = bytes.fromhex('01017f 0240 20002001460d00 200020026a2103 200120036b410020024101746b4d '
                            '0440 20002001200210070f 0b 00 0b 20000f0b')
    helper = bytes.fromhex('00 20002001280200360200 20000b')
    signature = dict(params=[127]*3,results=[127])
    layouts = LayoutMethods()
    layouts.modules = {'part': {i: dict(offset=start, bytes=len(body), typeSignature=signature, sha256=str(i))
                               for i,start,body in ((6,0,wrapper),(7,len(wrapper),helper))}}
    layouts.module_bytes = {'part':wrapper+helper}
    assert layouts.frame_transfer('part',6,32,0,16,4)['disjointTarget']['functionIndex'] == 7
    assert layouts.frame_transfer('part',6,32,0,2,4) is None
    assert layouts.frame_transfer('part',6,32,0,16,8) is None
    layouts.module_bytes['part'] = wrapper+helper[:-3]+bytes.fromhex('20010b')
    assert layouts.frame_transfer('part',6,32,0,16,4) is None
