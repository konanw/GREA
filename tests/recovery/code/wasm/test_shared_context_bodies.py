import pytest
from types import SimpleNamespace

from grea.recovery.code.wasm.wasm_open_context import (
    CONTEXT_CALL,
    CONTEXT_VALUE,
    OpenContext,
    _definitions,
    _return_load,
)
from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_shared_bodies import GenericOwner


def ops(hex_body):
    code, _ = instructions(bytes.fromhex('00 ' + hex_body + ' 0b'), object_abi=True)
    return code


HEADER = '20 00 28 02 10 10 07 28 02 60 '
INDEX = '20 02 41 02 74 6a 28 02 00 '
DISPATCH = HEADER + INDEX + '28 02 04 21 03 20 01 ' + HEADER + INDEX + '20 03 11 01 00 21 04 '
SELECT = '20 05 04 40 41 03 21 02 05 41 04 21 02 0b '


def context():
    def check(fn):
        assert fn == 7
        return dict(functionIndex=fn)

    def method(slot, static=False):
        target = dict(name='Member' + str(slot), static=static)
        if static:
            target.update(parameters=[], result=dict(storage='reference'))
        return target, dict(methodSpecIndex=100 + slot)

    signatures = {1: dict(params=[127, 127], results=[127]), 2: dict(params=[127], results=[127])}
    return OpenContext(None, method, check, None, None, signatures, None)


def test_selector_preserves_receiver_and_each_original_context_method():
    ctx = context()
    code = ctx.rewrite(ops(SELECT + DISPATCH), None, 0)
    assert [row for row in code if row[0] == CONTEXT_CALL] == [(CONTEXT_CALL, 3), (CONTEXT_CALL, 4)]
    for i, row in enumerate(code):
        if row[0] == CONTEXT_CALL:
            assert code[i - 1 : i + 2] == [(0x20, 1), row, (0x21, 4)]
    assert [e['methodSpecIndex'] for e in ctx.proof] == [103, 104]
    one = ctx.rewrite(ops('41 06 21 02 ' + DISPATCH), None, 0)
    assert (0x04,) not in one and ctx.calls == {6: dict(name='Member6', static=False)}


@pytest.mark.parametrize(
    'body,reason',
    [
        ('20 05 21 02 ' + DISPATCH, 'constant'),
        ('20 05 04 40 41 03 21 02 0b ' + DISPATCH, 'constant'),
        (SELECT + DISPATCH + '20 03 1a ', 'escapes'),
        (SELECT + DISPATCH.replace('20 03 11', '20 02 11'), 'dispatch differ'),
        (SELECT + DISPATCH.replace('11 01 00', '11 05 00'), 'call ABI'),
        ('41 00 21 00 ' + SELECT + DISPATCH, 'overwritten'),
    ],
)
def test_selector_rejects_unproven_or_escaping_operands(body, reason):
    with pytest.raises(ValueError, match=reason):
        context().rewrite(ops(body), None, 0)


PRIVATE = '20 05 41 0c 6a 41 04 10 08 20 05 41 0c 6a 21 02 '
STATIC = '20 00 28 02 5c 41 04 6a 21 02 '
JOIN = '02 40 20 01 04 40 ' + PRIVATE + '0c 01 0b ' + STATIC + '0b 20 02 28 02 00'


def test_terminal_load_requires_private_zero_and_effect_free_exits():
    def normalize(body, allow_zero=True):
        proof = []
        code = ops(body)

        def zero(key, offset, size):
            assert (key, offset, size) == (('direct', 8, 0), 12, 4)
            return dict(functionIndex=8) if allow_zero else None

        result = _return_load(code, dict(local=5, size=16), _definitions(code), zero, proof)
        return result, proof

    lifted, proof = normalize(JOIN)
    assert (CONTEXT_VALUE, 'default') in lifted and (0x28, 2, 4) in lifted
    assert [e['kind'] for e in proof] == ['shared-default-return']
    with pytest.raises(ValueError, match='zero fill'):
        normalize(JOIN, False)
    with pytest.raises(ValueError, match='escapes'):
        normalize('20 05 1a ' + JOIN)
    for body in (JOIN.replace('0c 01', '20 02 1a 0c 01'), JOIN.replace(STATIC, '20 00 21 02 ')):
        unchanged, proof = normalize(body)
        assert unchanged == ops(body) and not proof


def test_template_offsets_require_unique_widths_and_zero_static_size():
    words = {
        40: 1,
        44: 100,
        100: 112,
        112: 0,
        116: 0,
        28: 200,
        200: 300,
        204: 320,
        304: 0x11,
        324: 0x11,
        48: 1,
        52: 152,
        152: 180,
        188: 0,
    }
    image = SimpleNamespace(word=words.__getitem__, words=lambda at, n: [words[at + 4 * i] for i in range(n)])
    owner = GenericOwner.__new__(GenericOwner)
    owner.row = dict(index=0, flags=0, fieldStart=0, fieldCount=2)
    owner.md = dict(
        types=[owner.row],
        fields=[dict(typeIndex=i, index=i, name=name) for i, name in enumerate(('flag', 'current'))],
    )
    types = [dict(type='bool', storage='bool'), dict(type='T', storage='reference')]
    owner.type = types.__getitem__
    dump = 'private static bool flag; // 0x0\nprivate static T current; // 0x0'
    fields, source = owner.static_fields(image, 0, dump)
    assert source == 'zero-sized-template-distinct-widths' and fields[4]['target'] == 'current'
    words[188] = 8
    with pytest.raises(ValueError, match='ambiguous'):
        owner.static_fields(image, 0, dump)
    words[116] = 4
    assert owner.static_fields(image, 0, dump[:-1] + '4')[1] == 'registered-offsets'
    words[116] = words[188] = 0
    types[0] = types[1]
    with pytest.raises(ValueError, match='ambiguous'):
        owner.static_fields(image, 0, dump)


SLOT = '28 02 08 '
STATIC_CALL = HEADER + SLOT + '28 02 04 21 03 ' + HEADER + SLOT + '20 03 24 03 23 03 11 02 00 21 04 '


def test_static_context_method_receives_only_its_method_info():
    ctx = context()
    code = ctx.rewrite(ops(STATIC_CALL + '20 04 1a '), None, 0)
    assert code[:2] == [(CONTEXT_CALL, 2), (0x21, 4)] and (0x11, 2, 0) not in code
    assert ctx.calls == {2: dict(name='Member2', static=True, parameters=[], result=dict(storage='reference'))}
    assert [(e['kind'], e['methodSpecIndex']) for e in ctx.proof] == [('shared-context-static-method', 102)]
    direct = ctx.rewrite(ops(STATIC_CALL.replace('24 03 23 03 ', '')), None, 0)
    assert direct[:2] == [(CONTEXT_CALL, 2), (0x21, 4)]


def test_constant_context_member_receives_source_arguments_before_the_matched_method_info():
    ctx = context()
    ctx.method = lambda idx,static: (dict(static=static,parameters=[dict(storage='reference')],
                                          result=dict(storage='void')), dict(methodSpecIndex=200+idx))
    ctx.signatures[4] = dict(params=[127,127], results=[])
    body = HEADER + SLOT + '28 02 04 21 03 20 01 ' + HEADER + SLOT + '20 03 11 04 00 '
    assert ctx.rewrite(ops(body),None,0) == [(0x20,1),(CONTEXT_CALL,2),(0x0b,)]
    assert ctx.proof[0]['methodSpecIndex'] == 202
    for changed in (body.replace('20 01 ','20 01 20 01 '), body.replace('11 04 00','11 01 00')):
        with pytest.raises(ValueError, match='call ABI'):
            ctx.rewrite(ops(changed),None,0)
    with pytest.raises(ValueError, match='pointer escapes'):
        ctx.rewrite(ops(body.replace('20 01 ','20 03 ')),None,0)


@pytest.mark.parametrize(
    'body,reason',
    [
        (STATIC_CALL.replace('11 02 00', '11 01 00'), 'call ABI'),
        (STATIC_CALL.replace(SLOT + '20 03', '28 02 0c 20 03'), 'dispatch differ'),
        (STATIC_CALL.replace('20 03 24', '20 05 24'), 'dispatch differ'),
        (STATIC_CALL.replace('11 02 00', '1a 1a'), 'dispatch differ'),
        (STATIC_CALL + '20 03 1a ', 'escapes'),
    ],
)
def test_static_context_method_rejects_other_pointers_and_abis(body, reason):
    with pytest.raises(ValueError, match=reason):
        context().rewrite(ops(body), None, 0)


def open_owner(monkeypatch, flags):
    from grea.recovery.code.wasm import wasm_shared_bodies as shared

    monkeypatch.setattr(
        shared, 'type_parameters', lambda raw, t: [dict(name='T', position=0, flags=flags, constraintTypeIndices=[])]
    )
    row = dict(index=3, declaringIl2CppTypeIndex=-1, genericContainerIndex=9, methodStart=40)
    instantiations = {
        1: [dict(name='Game.Cache', typeDefinitionIndex=5)],
        2: [dict(name='int')],
        3: [dict(name='T', genericParameterIndex=4)],
    }
    resolver = SimpleNamespace(name=lambda index: 'Game.Holder`1', inst=instantiations.__getitem__)
    return shared, row, resolver


def test_new_only_parameter_is_reference_only_through_every_source_instantiation(monkeypatch):
    shared, row, resolver = open_owner(monkeypatch, 16)
    with pytest.raises(ValueError, match='unique reference class bound'):
        shared.GenericOwner(row, b'', {}, resolver, None)
    owner = shared.GenericOwner(row, b'', {}, resolver, None, admit_unbounded=True)
    assert owner.unbounded == [0] and owner.arguments[0]['typeDefinitionIndex'] is None
    with pytest.raises(ValueError, match='reference constraint'):
        open_owner(monkeypatch, 8)[0].GenericOwner(row, b'', {}, resolver, None, admit_unbounded=True)
    shared, row, resolver = open_owner(monkeypatch, 4)
    assert shared.GenericOwner(row, b'', {}, resolver, None, admit_unbounded=True).unbounded == []

    def recover(rows):
        shared, row, resolver = open_owner(monkeypatch, 16)
        method = dict(index=41, name='get_Instance', flags=0x16, parameterCount=0, genericContainerIndex=-1)
        return shared.recover(
            method, row, raw=b'', md={}, image=None, registration=0, resolver=resolver, block='', descriptor=None,
            compatible=None, entries=[(7, 1, 'sha', 2)], slots={}, unavailable=set(),
            closed_reference=lambda td: td['name'] == 'Game.Cache', modules={}, module_bytes={}, module_types={},
            read_context=None, method_spec=None, runtime_checks={}, frame_zero=None, method_accessible=None,
            property_of=lambda *a: True, object_body=None, specifications=lambda index: rows[index],
        )

    for rows, reason in (
        ({41: []}, 'bounded source instantiations'),
        ({41: [(7, 1), (8, 2)]}, 'not a reference'),
        ({41: [(7, 1), (9, 3)]}, 'not a reference'),
    ):
        with pytest.raises(ValueError, match=reason):
            recover(rows)
    # Reference-only instantiations pass the proof and reach the first later use of the return type.
    with pytest.raises(KeyError, match='returnTypeIndex'):
        recover({41: [(7, 1)]})


def test_empty_shared_constructor_keeps_an_empty_body_and_rejects_other_shapes(monkeypatch):
    shared, row, resolver = open_owner(monkeypatch, 16)
    resolver.registered_type = lambda index: dict(typeKind=1, name='void')
    monkeypatch.setattr(shared, 'method_rows', lambda md, t, block: [None, dict(signature='public void .ctor() { }')])
    method = dict(index=41, name='.ctor', flags=0x1886, parameterCount=0, genericContainerIndex=-1,
                  returnTypeIndex=0, token='0x06000001')

    def recover(body, signature=dict(params=[127, 127], results=[])):
        function = dict(bytes=len(body), typeSignature=signature, offset=0, sha256='body')
        return shared.recover(
            method, row, raw=b'', md=dict(qualifiedNames={3: 'Game.Holder`1'}), image=None, registration=0,
            resolver=resolver, block='', descriptor=lambda index, owner: dict(storage='void', identity='void'),
            compatible=None, entries=[(7, 1, 'sha', 2)], slots={7: 5}, unavailable=set(),
            closed_reference=lambda td: True, modules=dict(sha={2: function}), module_bytes=dict(sha=body),
            module_types=dict(sha={}), read_context=None, method_spec=None, runtime_checks={}, frame_zero=None,
            method_accessible=None, property_of=None, object_body=None, specifications=lambda index: [(7, 1)],
        )

    lifted = recover(bytes.fromhex('00 0b'))
    assert (lifted['kind'], lifted['source'], lifted['slot']) == ('empty-constructor', '', 5)
    assert lifted['openParameterProof']['methodSpecIndices'] == [7]
    assert recover(bytes.fromhex('00 20 00 1a 0b')) is None
    with pytest.raises(ValueError, match='ABI differs'):
        recover(bytes.fromhex('00 0b'), dict(params=[127], results=[]))


def test_shared_static_member_uses_the_original_parameter_and_proves_hidden_context_is_unused(monkeypatch):
    import struct
    from grea.recovery.code.wasm.wasm_state_ir import lower

    shared, row, resolver = open_owner(monkeypatch, 4)
    row['methodCount'] = 1
    method = dict(index=40, name='Echo', flags=0x16, parameterCount=1, parameterStart=0,
                  genericContainerIndex=-1, returnTypeIndex=0, token='0x06000029')
    raw = bytearray(112)
    struct.pack_into('<II', raw, 8+10*8, 100, 12)
    struct.pack_into('<i', raw, 108, 0)
    md = dict(qualifiedNames={3:'Game.Holder`1'}, methods=[None]*40+[method])
    resolver.registered_type = lambda i: dict(typeKind=8, name='int')
    def desc(index, owner, spelling='int'):
        assert index == 0 and owner == 3 and spelling == 'int'
        return dict(type='int',storage='int',identity='8')

    def lift(method, segment, body, fields, parameters, result, options, owner):
        return lower(body,fields,parameters,result,static=True,object_abi=True,owner_type=owner,
                     open_context=options['open_context'])

    def run(body, signature):
        fn = dict(bytes=len(body), typeSignature=signature, offset=0, sha256='body')
        return shared.recover(method,row,raw=bytes(raw),md=md,image=None,registration=0,resolver=resolver,
            block='// RVA: -1 Offset: -1\npublic static int Echo(int input) { }',descriptor=desc,compatible=None,
            entries=[(7,1,'sha',2)],slots={7:5},unavailable=set(),closed_reference=lambda td:True,
            modules={'sha':{2:fn}},module_bytes={'sha':body},module_types={'sha':{}},read_context=None,
            method_spec=None,runtime_checks={},frame_zero=None,method_accessible=None,property_of=None,object_body=lift,
            methodinfo_live=lambda code,n:any(r==(0x20,n) for r in code))

    abi = dict(params=[127,127], results=[127])
    body = bytes.fromhex('00 20 00 0f 0b')
    result = run(body, abi)
    assert 'input' in result['source'] and result['parameterBindings'] == [dict(sourceName='input',nativeName='input')]
    assert result['sharedImplementations'][0]['context'] == [dict(kind='unused-shared-method-info',parameter=1)]
    with pytest.raises(ValueError, match='ABI differs'):
        run(body,dict(params=[127],results=[127]))
