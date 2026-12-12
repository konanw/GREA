import pytest

from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import opaque_i64_payload, opaque_method_abi
from recovery.code.wasm.test_erased_receiver import run_managed


FIELD = dict(storage='long', identity='long', type='long', target='Bits',
             sourceFieldVisibility=1, declaringTypeIndex=1, metadataFieldIndex=7)
NUMBER = dict(storage='struct', identity='17:1', type='Number', typeDefinitionIndex=1,
              opaqueI64=7)
LONG = dict(storage='long', identity='long', type='long')
BOOLEAN = dict(storage='bool', identity='bool', type='bool')


def bind_abi(parameters, result, signature, static=True, owner=1, fields=None):
    return opaque_method_abi(parameters, result, signature, static, owner,
                             {0: FIELD} if fields is None else fields,
                             has_class_initializer=lambda _: False)


def test_declaring_type_projects_and_constructs_its_exact_private_payload(tmp_path):
    assert opaque_i64_payload({0: FIELD}, 1, 8, 0x08) == NUMBER['opaqueI64']
    parameters = [dict(NUMBER, name='left'), dict(NUMBER, name='right')]
    signature = dict(params=[0x7e, 0x7e, 0x7f], results=[0x7e])
    arguments, result = bind_abi(parameters, NUMBER, signature)
    add = lower(bytes.fromhex('00200020017c0b'), {}, arguments, result,
                static=True, object_abi=True)['source']
    arguments, result = bind_abi(parameters, BOOLEAN, dict(signature, results=[0x7f]))
    compare = lower(bytes.fromhex('0020002001530b'), {}, arguments, result,
                    static=True, object_abi=True)['source']
    assert 'new Number { @Bits' in add
    assert '@left.@Bits' in compare and '@right.@Bits' in compare
    run_managed(tmp_path, '''
struct Number {
    private long Bits;
    static Number Add(Number left, Number right) { ADD }
    static bool Less(Number left, Number right) { COMPARE }
    static int Main() {
        var min = new Number { Bits = long.MinValue };
        var max = new Number { Bits = long.MaxValue };
        var one = new Number { Bits = 1 };
        return Add(max, one).Bits == long.MinValue && Less(min, max) && !Less(max, min) ? 0 : 1;
    }
}
'''.replace('ADD', add).replace('COMPARE', compare))


def test_foreign_payload_needs_a_proved_access_path():
    parameters = [dict(NUMBER, name='value')]
    signature = dict(params=[0x7e, 0x7f], results=[0x7e])
    arguments, result = bind_abi(parameters, LONG, signature, owner=2)
    assert arguments[0]['storage'] == 'managed-i64'
    code = bytes.fromhex('00200042017c0b')
    with pytest.raises(ValueError, match='numeric operand is not i64'):
        lower(code, {}, arguments, result, static=True, object_abi=True)
    proof = dict(method=4, storage='long', metadataFieldIndex=7)
    lifted = lower(code, {}, arguments, result, static=True, object_abi=True,
                   value_descriptor=lambda ti: dict(NUMBER, scalarPayloadConversions={'toBits': proof}))
    assert lifted['dependenciesNotClaimedRestored'] == [4]
    assert '.@Bits' not in lifted['source']


@pytest.mark.parametrize(('params', 'results'), [
    ([0x7f, 0x7f], [0x7e]), ([0x7e, 0x7e], [0x7e]), ([0x7e, 0x7f], [0x7f]),
    ([0x7e], [0x7e]), ([0x7e, 0x7f], []), ([0x7e, 0x7f], [0x7e, 0x7e]),
])
def test_unproved_method_abi_is_not_partially_rebound(params, results):
    parameters = [dict(NUMBER, name='value')]
    assert bind_abi(parameters, NUMBER, dict(params=params, results=results)) == (parameters, NUMBER)


@pytest.mark.parametrize('parameter', [
    dict(NUMBER, byRef='in'),
    {key: value for key, value in NUMBER.items() if key != 'opaqueI64'},
])
def test_byref_and_unregistered_payloads_do_not_gain_numeric_abi(parameter):
    signature = dict(params=[0x7e, 0x7f], results=[0x7e])
    assert bind_abi([parameter], LONG, signature) == ([parameter], LONG)


def test_readonly_payload_can_be_read_but_not_written():
    field = dict(FIELD, sourceFieldReadonly=True)
    signature = dict(params=[0x7e, 0x7f], results=[0x7e])
    arguments, result = bind_abi([NUMBER], NUMBER, signature, fields={0: field})
    assert arguments[0]['scalarAbiField'] == field
    assert 'scalarAbiField' not in result


def test_foreign_payload_conversion_must_not_trigger_type_initialization():
    params = [dict(NUMBER, name='value')]
    signature = dict(params=[0x7e, 0x7f], results=[0x7e])
    assert opaque_method_abi(params, NUMBER, signature, True, 2, {},
                             has_class_initializer=lambda ti: ti == 1) == (params, NUMBER)
