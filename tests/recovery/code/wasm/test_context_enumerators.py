import pytest

from grea.recovery.code.wasm.wasm_context_enumerators import rewrite
from grea.recovery.code.wasm.wasm_enumerator_loops import (
    ENUMERATOR_BEGIN, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE, ENUMERATOR_NEXT,
)
from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION
from grea.recovery.code.wasm.wasm_state_ir import local_webs


def program(result, enumerator, spill, *, reverse=False, copy_gap=False, escape=None):
    frame = (0x20, 4)
    method = (0x20, 2)
    factory = [method, (0x28, 2, 28), (0x28, 2, 12)]
    reload = [frame, (0x28, 2, spill), (0x28, 2, 28)]
    lanes = [0, 8][::-1] if reverse else [0, 8]
    copy = []
    for delta in lanes:
        mismatch = 4 if copy_gap and delta == 8 else 0
        copy.extend([frame, frame, (0x29, 3, result+delta), (0x37, 3, enumerator+delta+mismatch)])
    return [
        frame, method, (0x36, 2, spill),
        frame, (0x42, 0), (0x37, 3, enumerator),
        frame, (0x42, 0), (0x37, 3, enumerator+8),
        (0x20, 1), (0x04,),
        frame, (0x41, result), (0x6A,), (0x20, 1),
        *factory, *factory, (0x28, 2, 4), (0x11, 0, 0), *copy,
        (FINALLY_REGION, 0), (0x02,),
        *reload, (0x28, 2, 24), (0x21, 3),
        frame, (0x41, enumerator), (0x6A,), (0x20, 3), (0x41, 89), (0x11, 1, 0), (0x1A,),
        *([frame, (0x28, 2, spill), (0x1A,)] if escape == 'frame' else []),
        *([(0x20, 3), (0x1A,)] if escape == 'temporary' else []),
        *reload, (0x28, 2, 16), (0x1A,), frame, (0x28, 2, enumerator+12), (0x1A,),
        (0x0B,), (0x02,),
        frame, (0x41, enumerator), (0x6A,), (0x1A,),
        frame, (0x41, spill), (0x6A,), (0x28, 2, 0), (0x28, 2, 28), (0x28, 2, 32), (0x1A,),
        (0x0B,), (0x0B,), (0x0B,),
    ]


def recover(source, enumerator, spill, bind):
    signatures = {0: dict(params=[127, 127, 127], results=[]), 1: dict(params=[127, 127], results=[127])}
    bindings = dict(type=signatures.get, signature=lambda _: None, threw=-1, roles={}, invokes={})
    return rewrite(source, dict(local=4, size=80), 2, bindings, [dict(captures=[spill, enumerator])], 0, bind, local_webs)


@pytest.mark.parametrize('result,enumerator,spill,reverse', [(8, 24, 44, True), (40, 56, 12, False)])
def test_context_spill_and_complete_value_copy(result, enumerator, spill, reverse):
    def bind(record, get, signature, move, current, dispose, proof):
        assert (get, move, current, dispose) == (3, 6, 4, 8)
        assert signature == dict(params=[127, 127, 127], results=[])
        assert record['moveCalls'] == [('indirect', 89, 1)]
        assert record['reads'] == [(0x28, 2, 12)]
        return proof

    code, record = recover(program(result, enumerator, spill, reverse=reverse), enumerator, spill, bind)
    proof = record['contextPlan']
    assert (proof['methodInfoOffset'], proof['resultOffset'], proof['enumeratorOffset'], proof['bytes']) == (
        spill, result, enumerator, 16)
    expected = [dict(sourceOffset=result+delta, destinationOffset=enumerator+delta, bytes=8) for delta in (0, 8)]
    assert proof['copies'] == (expected[::-1] if reverse else expected)
    assert [row[0] for row in code if row[0] in (ENUMERATOR_BEGIN, ENUMERATOR_NEXT, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE)] == [
        ENUMERATOR_BEGIN, ENUMERATOR_NEXT, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE]
    assert all(not (row[0] in (0x20, 0x21, 0x22) and row[1] == 4) for row in code)


@pytest.mark.parametrize('spill,copy_gap,escape', [(12, False, None), (44, True, None),
                                                   (44, False, 'frame'), (44, False, 'temporary')])
def test_context_spill_needs_disjoint_ranges_and_private_reads(spill, copy_gap, escape):
    source = program(8, 24, spill, copy_gap=copy_gap, escape=escape)

    def bind(*_):
        pytest.fail('An unproved frame reached managed binding')

    assert recover(source, 24, spill, bind) == (source, None)
