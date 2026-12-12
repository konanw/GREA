import hashlib
import json

import pytest

from grea.recovery.code.wasm.wasm_exception_bindings import ROLE_ABIS, bind, fault_call

I32 = 0x7F
ROLE_NAMES = {role: chr(ord('a') + n) for n, role in enumerate(sorted(ROLE_ABIS))}


def test_fault_cleanup_requires_the_same_slot_global_forwarder_and_callee_abi():
    signature = dict(params=[I32, I32], results=[])
    indirect = (0x11, 2, 0)
    code = [(0x10, 8), (0x20, 0), (0x20, 1), (0x23, 3), indirect, (0x0b,)]
    stub = dict(code=code, typeSignature=signature, sha256='a' * 64)
    source = dict(type={2: signature}.get, slot_identity={88: ('foreign', 'target', 71)}.get,
                  slot_function={88: 10}.get, function={10: stub}.get, signature={8: dict(params=[], results=[])}.get)
    proof = dict(wasmParameterIndex=1, sha256='b' * 64)
    target = dict(signature={71: signature}.get, unused_trailing_argument={71: proof}.get)
    bindings = dict(source=source, target=target)
    call = [(0x41, 88), (0x24, 3), (0x41, 88), indirect]
    assert fault_call('source', call, bindings, 'target') == (
        [(0x10, 71)], dict(proof, tableSlot=88, selectorGlobal=3, forwardingSha256=stub['sha256']))
    for wrong in ([(0x41, 87), *call[1:]], [call[0], (0x24, 4), *call[2:]], [*call[:3], (0x11, 2, 1)]):
        assert fault_call('source', wrong, bindings, 'target') is None
    stub['code'] = [*code[:1], (0x10, 8), *code[1:]]
    assert fault_call('source', call, bindings, 'target') is None


def source(tmp_path, wide_abi=None):
    review = tmp_path / 'review.json'
    review.write_text('{"reviewed": true}\n')
    imports = {n: dict(module='env', name=ROLE_NAMES[role], functionIndex=n, signature=ROLE_ABIS[role])
               for n, role in enumerate(sorted(ROLE_ABIS))}
    imports[20] = dict(module='env', name='inv_iii', functionIndex=20, signature=dict(params=[I32, I32, I32], results=[I32]))
    imports[21] = dict(module='env', name='inv_vji', functionIndex=21,
                       signature=wide_abi or dict(params=[I32, I32, I32, I32], results=[]))
    helper = lambda index, params: dict(functionIndex=index, sha256=str(index) * 8, typeSignature=dict(params=params, results=[I32]))
    modules = dict(seg={50: helper(50, [I32]), 51: helper(51, [I32, I32])}, other={})
    contract = dict(
        threwAddress=5000, wrapperTypeInfoAddress=6000,
        imports=[dict(module='env', name=name, role=role) for role, name in ROLE_NAMES.items()]
        + [dict(module='env', name='inv_iii', role='invoke', signature='iii'), dict(module='env', name='inv_vji', role='invoke', signature='vji')],
        helpers=[dict(kind='catch-class', sourceHelper=dict(segmentSha256='seg', functionIndex=50, sha256='50' * 8)),
                 dict(kind='class-assignable', sourceHelper=dict(segmentSha256='seg', functionIndex=51, sha256='51' * 8))],
        reviewedEvidence=dict(path='review.json', sha256=hashlib.sha256(review.read_bytes()).hexdigest()))
    functions = {90: (modules['seg'][50], b'', 'seg'), 91: (modules['seg'][51], b'', 'seg'), 92: (None, b'', 'seg')}
    types = dict(seg={4: dict(params=[I32, I32], results=[I32]), 7: dict(params=[I32], results=[])}, other={})
    return contract, dict(base=tmp_path, modules=modules, imports=dict(seg=imports, other={}), functions=functions, module_types=types)


def test_binding_maps_roles_helpers_and_call_types_per_segment(tmp_path):
    contract, context = source(tmp_path)
    bound = bind(contract, **context)
    assert set(bound) == {'seg'}            # a segment without the imports has no regions to rewrite
    seg = bound['seg']
    assert (seg['threw'], seg['wrapper']) == (5000, 6000)
    assert set(seg['roles'].values()) == set(ROLE_ABIS) | {'invoke-wide'} and seg['roles'][21] == 'invoke-wide'
    assert seg['invokes'] == {20: dict(params=[I32, I32], results=[I32])}
    assert [seg['helper'](slot) for slot in (90, 91, 92, 93)] == ['catch-class', 'class-assignable', None, None]
    assert seg['type_index'](dict(params=[I32, I32], results=[I32])) == 4 and seg['type_index'](dict(params=[], results=[])) is None


def edited(tmp_path, change):
    contract, context = source(tmp_path)
    contract = json.loads(json.dumps(contract))
    change(contract, context)
    return contract, context


@pytest.mark.parametrize('change,reason', [
    (lambda c, x: c.pop('helpers'), 'require the throw flag'),
    (lambda c, x: c.update(threwAddress=0), 'distinct positive'),
    (lambda c, x: c.update(wrapperTypeInfoAddress=5000), 'distinct positive'),
    (lambda c, x: c['reviewedEvidence'].update(sha256='0' * 64), None),
    (lambda c, x: c['imports'].pop(0), 'bound once'),
    (lambda c, x: c['imports'].append(dict(c['imports'][0], name='zz')), 'Unknown or repeated'),
    (lambda c, x: c['imports'].append(dict(c['imports'][0])), 'Repeated or unnamed'),
    (lambda c, x: c['imports'][-2].pop('signature'), 'signature letters'),
    (lambda c, x: c['imports'][-2].update(signature='iq'), 'Invalid invoke signature'),
    (lambda c, x: c['imports'][-2].update(signature='vii'), 'ABI differs from its role'),
    (lambda c, x: c['imports'].append(dict(module='env', name='gone', role='invoke', signature='v')), 'absent from the source'),
    (lambda c, x: c['helpers'].pop(), 'each be bound once'),
    (lambda c, x: c['helpers'][1].update(kind='catch-class'), 'Invalid exception helper'),
    (lambda c, x: c['helpers'][0]['sourceHelper'].update(sha256='other'), 'source or ABI differs'),
    (lambda c, x: c['helpers'][0]['sourceHelper'].update(functionIndex=51, sha256='51' * 8), 'source or ABI differs'),
    (lambda c, x: x['imports']['seg'][0].update(signature=dict(params=[], results=[])), 'ABI differs from its role'),
])
def test_contract_that_the_source_does_not_confirm_is_refused(tmp_path, change, reason):
    contract, context = edited(tmp_path, change)
    with pytest.raises(ValueError, match=reason):
        bind(contract, **context)


def test_split_64_bit_import_must_have_the_split_abi(tmp_path):
    contract, context = source(tmp_path, wide_abi=dict(params=[I32, 0x7E, I32], results=[]))
    with pytest.raises(ValueError, match='ABI differs from its role'):
        bind(contract, **context)


# A 64-bit value crosses to JavaScript in halves: the function around the import is the invoke.

from grea.recovery.code.wasm.wasm_exception_bindings import cannot_throw, fixed_wide_invoke, wide_invoke

I64 = 0x7E
WIDE_ROLES = {300: 'invoke-wide', 1: 'temp-ret'}
SPLIT = lambda index: [(0x20, index), (0xA7,), (0x20, index), (0x42, 32), (0x88,), (0xA7,)]
JOIN = [(0xAD,), (0x10, 1), (0xAD,), (0x42, 32), (0x86,), (0x84,)]


def test_the_function_around_a_wide_invoke_import_is_recognised_with_its_callee_signature():
    # long f(int, int): the import returns the low half, the high half comes from temp-ret
    returns = [(0x20, 0), (0x20, 1), (0x20, 2), (0x10, 300)] + JOIN + [(0x0F,), (0x0B,)]
    abi = lambda fn: dict(params=[I32, I32, I32], results=[I32])
    assert wide_invoke(returns, dict(params=[I32, I32, I32], results=[I64]), WIDE_ROLES, abi) == dict(params=[I32, I32], results=[I64])
    # void f(int, long, int): the argument is passed as low and high
    takes = [(0x20, 0), (0x20, 1)] + SPLIT(2) + [(0x20, 3), (0x10, 300), (0x0B,)]
    abi = lambda fn: dict(params=[I32, I32, I32, I32, I32], results=[])
    own = dict(params=[I32, I32, I64, I32], results=[])
    assert wide_invoke(takes, own, WIDE_ROLES, abi) == dict(params=[I32, I64, I32], results=[])
    # Anything else is an ordinary function: other rows, another import, another ABI, no 64-bit value at all.
    assert wide_invoke(takes[:2] + [(0x20, 2), (0xA7,)] + takes[2:], own, WIDE_ROLES, abi) is None
    assert wide_invoke(takes, own, {300: 'invoke', 1: 'temp-ret'}, abi) is None
    assert wide_invoke(takes, own, WIDE_ROLES, lambda fn: dict(params=[I32, I32, I32, I32], results=[])) is None
    assert wide_invoke([(0x20, 0), (0x20, 1), (0x10, 300), (0x0B,)], dict(params=[I32, I32], results=[]), WIDE_ROLES, abi) is None
    assert wide_invoke(returns[:4] + [(0x0B,)], dict(params=[I32, I32, I32], results=[I64]), WIDE_ROLES, abi) is None


@pytest.mark.parametrize('indirect', [False, True])
def test_constant_wide_invoke_replays_its_arguments_in_order(indirect):
    from grea.recovery.code.wasm.wasm_finally_regions import _normal_path, _sites
    from grea.recovery.code.wasm.wasm_state_ir import local_webs
    from recovery.code.wasm.test_finally_regions import TH, binding, CLEAR

    slot, wrapper = 80, 301
    own = dict(params=[I32, I64, I32], results=[I64])
    split_abi = lambda fn: dict(params=[I32] * 6, results=[I32]) if fn == 300 else None
    prefix = [(0x41, slot), (0x41, 28)]
    code = prefix + [(0x20, 0)] + SPLIT(1) + [(0x20, 2), (0x10, 300)] + JOIN + [(0x0F,), (0x0B,)]
    target, fixed = fixed_wide_invoke(code, own, WIDE_ROLES, split_abi)
    assert target == dict(params=[I32, I32, I64, I32], results=[I64])
    assert fixed == (slot, 28)
    assert fixed_wide_invoke(code[:2] + [(0x20, 4)] + code[3:], own, WIDE_ROLES, split_abi) is None
    assert fixed_wide_invoke(code, own, WIDE_ROLES, lambda _: None) is None

    proof = dict(functionIndex=wrapper, fixedArguments=fixed)
    made = binding()
    made['invokes'][wrapper] = target
    made.update(fixedInvokes={wrapper: proof}, invoke_wrapper=lambda s, t: (target, proof) if (s, t) == (99, 5) else None,
                type_index=lambda signature: 7 if signature == target else None)
    arguments = [(0x20, 0), (0x42, 3), (0x41, 0)]
    call = [(0x41, 99), (0x11, 5, 0)] if indirect else [(0x10, wrapper)]
    rows = CLEAR + arguments + call + [(0x21, 2), (0x41, TH), (0x28, 2, 0), (0x21, 3)] + CLEAR + [(0x20, 2), (0x0F,)]
    sites = _sites(rows, made)
    assert len(sites) == 1 and sites[0]['wrapper'] == proof
    lowered, _ = _normal_path(rows, sites, made, local_webs)
    assert lowered == [prefix[1], *arguments, prefix[0], (0x11, 7, 0), (0x21, 2), (0x20, 2), (0x0F,)]


def test_a_call_cannot_throw_when_nothing_beneath_it_reaches_an_import_a_slot_or_the_flag():
    bodies = {
        'leaf': [(0x20, 0), (0x41, 1), (0x6A,), (0x0B,)],
        'caller': [(0x20, 0), (0x10, 'leaf'), (0x10, 'caller'), (0x0B,)],              # recursion is fine
        'through-slot': [(0x20, 0), (0x41, 40), (0x11, 0, 0), (0x0B,)],
        'computed-slot': [(0x20, 0), (0x20, 1), (0x11, 0, 0), (0x0B,)],
        'imports': [(0x10, 'leaf'), (0x10, 'imported'), (0x0B,)],
        'sets-flag': [(0x41, 5000), (0x41, 1), (0x36, 2, 0), (0x0B,)],
        'deep': [(0x10, 'imports'), (0x0B,)],
    }
    decode = lambda key: (bodies[key], lambda callee: callee) if key in bodies else None
    slots = {40: 'leaf', 41: 'imports'}.get
    known = {}
    check = lambda first, **options: cannot_throw(first, decode, slots, 5000, known, **options)
    assert check('leaf') and check('caller') and check('through-slot')
    assert not check('computed-slot') and not check('imports') and not check('sets-flag') and not check('deep') and not check('imported')
    assert known['leaf'] is True and known['deep'] is False
    # A slot that leads to something that can throw, and a tree larger than the budget.
    bodies['bad-slot'] = [(0x41, 41), (0x11, 0, 0), (0x0B,)]
    bodies.update({('chain', n): [(0x10, ('chain', n + 1)), (0x0B,)] for n in range(8)})
    bodies['chain', 8] = [(0x0B,)]
    assert not check('bad-slot') and not check(('chain', 0), limit=4) and cannot_throw(('chain', 0), decode, slots, 5000, {}, limit=16)
