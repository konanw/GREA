import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_frame_lifetimes import FP, address, frame, lane, target


VOID = dict(identity='void', storage='void', type='void')
INT = dict(identity='int', storage='int', type='int')
FLOAT = dict(identity='float', storage='float', type='float')
LONG = dict(identity='long', storage='long', type='long')


def lift_result_copy(*, copies=(lane(24, 8), lane(16, 0)), result_offset=16,
                     producer_components=None, conditional=False, jump_over=False, jump_after=False):
    record = dict(identity='17:12', storage='struct', type='Row', typeDefinitionIndex=12,
                  components={0: dict(LONG, target='First'), 8: dict(LONG, target='Second')})
    returned = dict(record, components=producer_components) if producer_components is not None else record
    calls = {
        ('direct', 7, 0): target('Make', [], returned, 'Probe', 7),
        ('direct', 9, 0): target('Use', [record], VOID, 'Probe', 9),
    }
    head, tail = frame(32)
    produce = [*address(result_offset), (0x41, 0), (0x10, 7)]
    if conditional:
        produce = [(0x20, 0), (0x04,), *produce, (0x0b,)]
    jump = [(0x20, 0), (0x0d, 1)]
    if jump_over or jump_after:
        produce = [(0x02,), (0x02,), *(jump if jump_over else []), *produce,
                   *(jump if jump_after else []), (0x0b,), (0x0b,)]
    body = [*head, *produce, *(row for copy in copies for row in copy), FP, (0x41, 0), (0x10, 9), *tail]
    return lower(encode(body, 1), {}, [dict(INT, name='flag')], VOID,
                 static=True, object_abi=True, calls=calls)


def test_hidden_result_survives_reverse_lane_copy_and_integer_payloads(tmp_path):
    lifted = lift_result_copy()
    proof, = [o for o in lifted['stateIR']['operations'] if o['kind'] == 'struct-result-write']
    assert (proof['offset'], proof['bytes'], proof['componentOffsets']) == (16, 16, [0, 8])
    source = lifted['source']
    assert 'uint greaFrameWord16' in source and 'uint greaFrameWord0' in source
    assert 'System.BitConverter' not in source
    run_managed(tmp_path, '''
        struct Row { public long First; public long Second; }
        class Probe {
            const long First = 0x7f800001ff800001L;
            const long Second = unchecked((long)0xff8000037f800005UL);
            static Row Make() => new Row { First = First, Second = Second };
            static void Use(Row row) {
                if (row.First != First || row.Second != Second)
                    throw new System.Exception("Copied payload differed");
            }
            static void Recovered(int flag) { BODY }
            static int Main() { Recovered(1); return 0; }
        }'''.replace('BODY', source))


@pytest.mark.parametrize(('options','reason'), [
    (dict(copies=(lane(16, 0),)), 'precedes definite write'),
    (dict(conditional=True), 'precedes definite write'),
    (dict(jump_over=True), 'precedes definite write'),
    (dict(result_offset=20), 'exceeds its private frame'),
    (dict(producer_components={0: dict(LONG, target='First'), 4: dict(LONG, target='Second')}),
     'lack disjoint byte ranges'),
])
def test_hidden_result_requires_each_written_lane_and_exact_bounds(options, reason):
    with pytest.raises(ValueError, match=reason):
        lift_result_copy(**options)


def test_hidden_result_remains_definite_when_both_block_exits_follow_it():
    assert 'Probe.@Use(' in lift_result_copy(jump_after=True)['source']


def test_frame_words_keep_float_only_storage_and_convert_at_mixed_accesses():
    head, tail = frame(16)
    store_float = [FP, (0x20, 0), (0x38, 2, 0)]
    load_float = [FP, (0x2a, 2, 0)]
    sink = target('F', [FLOAT], VOID, 'Probe', 3)
    use_float = [*load_float, (0x41, 0), (0x10, 3)]
    def lift(instructions):
        body = [*head, *instructions, *tail]
        return lower(encode(body, 1), {}, [dict(FLOAT, name='value')], VOID, static=True,
                     object_abi=True, calls={('direct', 3, 0): sink})['source']

    float_only = lift(store_float + use_float)
    mixed = lift(store_float + [FP, (0x28, 2, 0), (0x1a,)] + use_float)
    assert 'float greaFrameWord0 = 0f;' in float_only and 'System.BitConverter' not in float_only
    assert 'uint greaFrameWord0 = 0u;' in mixed
    assert 'SingleToInt32Bits(@value)' in mixed
    assert 'Int32BitsToSingle(unchecked((int)greaFrameWord0))' in mixed


class Inheritance(CallMethods):
    def __init__(self, methods, chain, cast=True):
        self.chain = chain
        self.cast = cast
        starts = [sum(len(m) for m in methods[:i]) for i in range(len(methods))]
        self.md = dict(types=[dict(methodStart=start, methodCount=len(m))
                              for start,m in zip(starts,methods)],
                       methods=[method for group in methods for method in group])

    def accessor_ancestors(self, owner, arguments):
        return self.chain

    def exact_table_receiver_accessible(self, owner, method):
        return self.cast


def test_hidden_generic_base_binding_uses_the_registered_closed_ancestor(tmp_path):
    argument = dict(typeKind=18, typeDefinitionIndex=8, name='Item')
    method = dict(name='Apply', flags=6, declaringType=0, parameterCount=1)
    hidden = dict(method, declaringType=1)
    inheritance = Inheritance([[method], [hidden]], [(1, ()), (0, (argument,))])
    proof = inheritance.hidden_base_call(1, method, [argument])
    assert proof == dict(base=True, cast=True)
    assert inheritance.hidden_base_call(1, method, [dict(argument, typeDefinitionIndex=9)]) is None
    assert Inheritance([[method], []], inheritance.chain).hidden_base_call(1, method, [argument]) is None

    call = dict(target('Apply', [INT], INT, 'Parent<Item>', 13), static=False, receiverIdentity='owner',
                receiverTypeIndex=0, hiddenBaseCall=proof)
    lifted = lower(bytes.fromhex('00 2000 2001 4100 1003 0b'), {}, [dict(INT, name='arg')], INT,
                   object_abi=True, owner_index=1, calls={('direct', 3, 0): call})
    assert 'base.@Apply(' in lifted['source']
    run_managed(tmp_path, '''
        class Item {}
        class Parent<T> { public int Apply(int arg) => arg + 1; }
        class Child : Parent<Item> {
            public new int Apply(int arg) { BODY }
            static int Main() => new Child().Apply(4) == 5 ? 0 : 1;
        }'''.replace('BODY', lifted['source']))


def test_hidden_intermediate_member_requires_a_cast_without_virtual_dispatch():
    method = dict(name='Apply', flags=6, declaringType=0, parameterCount=0)
    middle = dict(method, declaringType=1)
    lineage = Inheritance([[method], [middle], []], [(2, ()), (1, ()), (0, ())])
    def lift(target_method):
        proof = lineage.hidden_base_call(2, target_method)
        call = dict(target('Apply', [], INT, 'Parent', 13), static=False, receiverIdentity='owner',
                    receiverTypeIndex=0, hiddenBaseCall=proof, virtual=bool(target_method['flags'] & 0x40))
        return lower(bytes.fromhex('00 2000 4100 1003 0b'), {}, [], INT,
                     object_abi=True, owner_index=2, calls={('direct', 3, 0): call})

    assert '((Parent)this).@Apply()' in lift(method)['source']
    with pytest.raises(ValueError, match='hidden base call has no exact C# qualifier'):
        lift(dict(method, flags=0x46))
