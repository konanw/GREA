import pytest

from grea.recovery.code.wasm.wasm_boxed_parameters import comparable
from grea.recovery.code.wasm.wasm_generic_results import FORWARDED_ABI, RESULTS, result_body


def test_frameless_generic_call_requires_the_same_incoming_operands_and_bound_return():
    context = [(0x20,3),(0x28,2,28),(0x28,2,8)]
    init = [(0x41,56),(0x28,2,0),(0x10,17)]
    inputs = [(0x20,1),(0x20,2)]
    tail = context + context + [(0x28,2,4),(0x11,9,0),(0x0f,),(0x0b,)]
    def lift(code, kind, result_abi):
        sig = {9:dict(params=[127,127,127],results=[result_abi])}
        def forward(slot, params):
            assert slot == 2 and params == [127,127,127]
            return 83,dict(metadataMethodIndex=71,methodSpecIndex=83)
        return result_body(code,None,3,kind,sig,forward,None,None,None)
    expected = init + inputs + [(-11,2,83),(-14,),(0x0b,)]
    for kind in (2, 3, 4, 5, 6, 7, 28, 10, 12, 13):
        code, arms = lift(init+inputs+tail,kind,FORWARDED_ABI[kind])
        assert code == expected and arms == [dict(kind='forward',terminal=True,metadataMethodIndex=71,methodSpecIndex=83)]
    with pytest.raises(ValueError, match='frame layout'):
        result_body(inputs+tail, dict(local=4, globalIndex=0, size=16), 3, 2, {}, None, None, None, None)
    for code, abi in ((inputs+tail,126), (init+[(0x20,3),inputs[1]]+tail,127),
                      ([(0x0f,)]+inputs+tail,127), (inputs+context+context+[(0x28,2,8),*tail[-3:]],127)):
        with pytest.raises(ValueError):
            lift(code,28,abi)


def test_protected_cast_proves_the_saved_context_and_both_original_table_calls():
    from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION
    from grea.recovery.code.wasm.wasm_generic_results import protected_cast
    from grea.recovery.code.wasm.wasm_open_context import _definitions
    regions=[dict(tableSlot=70),dict(tableSlot=71)]
    checks=dict(regions=regions,pair=lambda slot,abi:{(70,4):20,(71,4):21}[slot,abi])
    header=[(0x20,2),(0x28,2,28),(0x21,2)]
    lookup=[(EXCEPTION_REGION,0),(0x04,),(0x20,2),(0x41,1),(0x41,70),(0x11,4,0),(0x21,3),
            (0x05,),(0x00,'managed-rethrow',0),(0x0b,)]
    convert=[(EXCEPTION_REGION,1),(0x04,),(0x20,1),(0x20,3),(0x41,71),(0x11,4,0),(0x21,1),
             (0x05,),(0x00,'managed-rethrow',1),(0x0b,),(0x0b,)]
    def run(prefix, clauses):
        program=[tuple(list(row)) for row in prefix+lookup+convert]
        return protected_cast(program,len(prefix)+len(lookup)+6,2,_definitions(program),dict(checks,regions=clauses),
                              lambda slot,lookup,convert,ref:dict(original=[slot,lookup,convert,ref]),False)
    start,slot,proof,entry=run(header,regions)
    assert (start,slot,entry)==(17,1,0) and proof['original']==[1,20,21,False]
    with pytest.raises(ValueError,match='another use'):
        run(header+[(0x20,2),(0x1a,)],regions)
    with pytest.raises(ValueError,match='catch table differs'):
        run(header,[regions[0],dict(tableSlot=77)])


def body(kind, *, cast=False, other_ref=False, modify=None, prove_zero=True):
    abi, load, align = RESULTS[kind]
    size = 1 << align
    offset = 16-size
    fp = (0x20,3)
    pointer = [fp,(0x41,offset),(0x6a,)]
    indirect = cast and kind != 28
    dest = 0 if kind == 28 or indirect else 5
    frame = [fp, (0x42 if size == 8 else 0x41,0), (0x37 if size == 8 else 0x36,align,offset)]
    if other_ref:
        frame += [fp,(0x41,0),(0x6a,),(0x41,100),(0x28,2,0),(0x10,25),(0x1a,)]
    prefix = [(0x02,),(0x02,),(0x20,1),(0x45,),(0x0d,0),(0x20,0)]
    header = [(0x20,2),(0x28,2,28)]
    if cast:
        success = header+[(0x41,1),(0x10,20),(0x10,21 if kind == 28 else 22)]
    else:
        entry = header+[(0x28,2,4)]
        success = entry+entry+[(0x28,2,4),(0x11,7,0)]
    missing = pointer+[(0x41,size),(0x10,23)]+(pointer if indirect else [fp,(load,align,offset)])
    code = frame+prefix+success+[(0x21,dest),(0x0c,1),(0x0b,)]+missing+[(0x21,dest),(0x0b,),(0x20,dest)]
    if indirect:
        code += [(load,align,0),(0x21,5),(0x20,5)]
    code += [(0x0f,),(0x0b,)]
    if modify:
        modify(code)
    def forward(slot,ps):
        assert slot == 1 and ps == [127,127]
        return 62, dict(target=62)
    def convert(slot,lookup,helper,ref):
        assert (slot,lookup,helper) == (1,20,21 if ref else 22)
        return dict(evidence=helper)
    def zero(fn,at,n):
        return prove_zero and (fn,at,n) == (23,offset,size)
    sig = dict(params=[127]*3,results=[abi])
    code, proofs = result_body([tuple(list(v)) for v in code],dict(size=16,globalIndex=0,local=3),2,kind,
                               {7:dict(params=[127,127],results=[abi])},forward,convert,zero,
                               lambda fn,address:(fn,address)==(25,100))
    shape = comparable(code,sig,(127,127,abi),lambda k:('seg',dict(functionIndex=k[1],sha256='callee')),{})
    return shape, proofs


def test_reference_integer_and_floating_returns_forward_the_same_registered_generic_method():
    base, _ = body(28,other_ref=True)
    for kind in (8,10,11,12,13):
        candidate, arms = body(kind,other_ref=True)
        assert candidate == base
        assert [r['kind'] for r in arms] == ['forward','default']
        assert arms[1]['bytes'] == 1 << RESULTS[kind][2]
    def invert(code):
        code[code.index((0x45,))] = (0x01,)
    assert body(10,other_ref=True,modify=invert)[0] != base


def test_checked_reference_cast_and_terminal_load_from_unboxed_value_have_the_same_return():
    reference, _ = body(28,cast=True)
    value, proof = body(10,cast=True)
    assert value == reference
    assert proof[0] == dict(kind='cast',evidence=22)


def test_generic_result_refuses_changed_width_or_helper_and_observable_address_lifetimes():
    def replace(code, old, new):
        i = code.index(old)
        code[i:i+1] = new
    for change in (
        lambda code:replace(code,(0x29,3,0),[(0x28,2,0)]),
        lambda code:replace(code,(0x0c,1),[(0x20,0),(0x1a,),(0x0c,1)]),
        lambda code:replace(code,(0x0c,1),[(0x10,42),(0x0c,1)]),
        lambda code:replace(code,(0x02,),[(0x20,3),(0x1a,),(0x02,)]),
        lambda code:replace(code,(0x10,23),[(0x41,1),(0x10,23)]),
        lambda code:replace(code,(0x02,),[(0x20,2),(0x1a,),(0x02,)]),
    ):
        with pytest.raises(ValueError):
            body(10,cast=True,modify=change)
    with pytest.raises(ValueError,match='zero helper'):
        body(28,prove_zero=False)
    with pytest.raises(ValueError,match='by-reference'):
        body(10,other_ref=True,modify=lambda code:replace(code,(0x41,100),[(0x41,101)]))
