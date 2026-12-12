"""Folded calls retain only source declarations proved by their operands and ABI."""

import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods
from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter
from grea.recovery.code.wasm.wasm_state_ir import lower


INT = dict(identity='int', storage='int', type='int')
VOID = dict(identity='void', storage='void', type='void')
MODE = dict(identity='17:21', storage='enum', type='Mode', typeDefinitionIndex=21,
            enumUnderlying='int', enumLayout=dict(underlyingKind=8))


@pytest.mark.parametrize('literal', [False, True])
def test_same_instance_body_binds_int_or_enum_from_full_width_operand(literal):
    source = dict(segmentSha256='s', functionIndex=6, sha256='b')
    common = dict(owner='Holder', receiverTypeIndex=12, receiverIdentity='owner', result=INT,
                  static=False, methodInfoUnused=True, sameOwnerDirectAliases=[8, 9])
    integer = dict(common, metadataMethodIndex=8, name='ReadInt', parameters=[INT], evidence=dict(source, slot=10))
    mode = dict(common, metadataMethodIndex=9, name='ReadMode', parameters=[MODE], evidence=dict(source, slot=14))
    params = [] if literal else [dict(MODE, name='mode')]
    operand = '4105' if literal else '2001'
    body = bytes.fromhex('002000' + operand + '410010060b')

    def lift(candidates):
        return lower(body, {}, params, INT, object_abi=True, owner_index=12, owner_type='Holder',
                     receiver_compatible=lambda a,b: a == b,
                     calls={('direct', 6, 0): dict(foldedCandidates=candidates)})

    result = lift([integer, mode])
    assert ('this.@ReadInt(unchecked((int)(5)))' if literal else 'this.@ReadMode(@mode)') in result['source']
    proof, = [op for op in result['stateIR']['operations'] if op['kind'] == 'equivalent-direct-instance-methods']
    assert proof['binding'] == 'full-width-word-parameters'
    assert proof['metadataMethodIndex'] == (8 if literal else 9)

    for changed in (
        dict(parameters=[dict(MODE, enumUnderlying='byte', enumLayout=dict(underlyingKind=5))]),
        dict(methodInfoUnused=False), dict(virtual=True), dict(sameOwnerDirectAliases=[8, 9, 11]),
        dict(result=dict(identity='bool', storage='bool', type='bool')),
        dict(evidence=dict(source, slot=14, functionIndex=7)),
    ):
        with pytest.raises(ValueError, match='types admit 2'):
            lift([integer, dict(mode, **changed)])


def test_lazy_folded_constructor_uses_pending_type_and_immediate_base():
    from recovery.code.wasm.test_wasm_state_ir import HELPER, THING, field, object_ir

    def constructor(ti):
        return dict(metadataMethodIndex=ti, name='.ctor', owner='Game.Thing', static=False, parameters=[],
                    result=VOID, evidence={}, constructor=True, receiverIdentity='18:12', receiverTypeIndex=ti)

    identities = [((ti, ti), ti, False, 0, True) for ti in range(10, 83)]
    folded = dict(foldedLazy=identities, foldedIdentities=len(identities), bind=lambda choice: constructor(choice[0]))
    calls = {('direct', 6, 0): folded}
    fields = {8: field('reference', '18:12', 'Item', 'Game.Thing')}
    allocation = dict(allocators={('direct', 5, 0): dict(sourceHelper=HELPER)},
                      allocation_facts=lambda _: dict(valueType=False, abstract=False, generic=False))
    new = '01017f 41e40028020010052202 41001006 200020023602080b'
    result = object_ir(new, fields, calls=calls, **allocation)
    assert 'new Game.Thing()' in result['source']
    assert result['dependenciesNotClaimedRestored'] == [12]
    with pytest.raises(ValueError, match='receiver admits none'):
        object_ir(new, fields, calls=calls, resolve=lambda _: dict(kind='type-info', type=dict(THING, typeDefinitionIndex=83)),
                  **allocation)

    def lift_base(parent):
        body = '00 200041001006 2000410136020c 0b'
        return object_ir(body, {12: field('int', 'int', 'Count', 'int')}, calls=calls,
                         constructor_kind='.ctor', base_constructor_of=parent)

    proof, = [op for op in lift_base(11)['stateIR']['operations'] if op['kind'] == 'implicit-base-constructor']
    assert proof['metadataMethodIndex'] == 11
    with pytest.raises(ValueError, match='receiver admits none'):
        lift_base(83)


@pytest.mark.parametrize('receiver_used', [False, True])
def test_folded_call_uses_current_instance_only_when_receiver_is_dead(receiver_used):
    source = dict(segmentSha256='s', functionIndex=6, sha256='b', slot=10)
    common = dict(parameters=[INT], result=INT, static=False, methodInfoUnused=True,
                  receiverUnused=not receiver_used, evidence=source)
    local = dict(common, owner='Holder', receiverTypeIndex=12, receiverIdentity='owner',
                 metadataMethodIndex=8, name='Read', foldedUnusedReceiver=not receiver_used)
    foreign = dict(common, owner='Peer', receiverTypeIndex=13, receiverIdentity='18:13',
                   metadataMethodIndex=9, name='ReadPeer')
    def lift(candidates, *, static=False):
        body = bytes.fromhex('0041012000410010060b' if static else '0041012001410010060b')
        return lower(body, {}, [dict(INT, name='n')], INT, object_abi=True, static=static,
                     owner_index=12, owner_type='Holder', receiver_compatible=lambda a, b: a == b,
                     calls={('direct', 6, 0): dict(foldedCandidates=candidates)})

    if receiver_used:
        with pytest.raises(ValueError, match='types admit 0'):
            lift([local, foreign])
        return
    result = lift([local, foreign])
    assert 'this.@Read(@n)' in result['source']
    assert any(op['kind'] == 'unused-instance-argument' for op in result['stateIR']['operations'])
    with pytest.raises(ValueError, match='types admit 0'):
        lift([local, foreign], static=True)
    with pytest.raises(ValueError, match='types admit 0'):
        lift([dict(local, methodInfoUnused=False), foreign])
    with pytest.raises(ValueError, match='types admit 2'):
        lift([local, dict(local, name='Other', metadataMethodIndex=10)])


class ConstructorTable(CallMethods, LayoutMethods):
    key = ('indirect', 25, 3)
    signature = dict(params=[0x7f, 0x7f], results=[])
    entry = dict(typeSignature=signature, functionIndex=6, sha256='outer')

    def __init__(self, *, duplicate_slot=False, wrong_type=False, live_info=False, ambiguous=False):
        self.functions = {25: (self.entry, b'', 'module')}
        self.segment_slots = {'module': {25: 6}}
        if duplicate_slot:
            self.segment_slots['other'] = {25: 7}
        self.declared_types = {'module': {3: dict(params=[0x7f], results=[]) if wrong_type else self.signature}}
        self.body = bytes.fromhex('00 2000 ' + ('2001' if live_info else '4100') + '1007 0b')
        self.md = {'methods': [
            dict(name='.ctor', flags=6, parameterCount=0, declaringType=11),
            dict(name='.ctor', flags=6, parameterCount=0, declaringType=12),
            dict(name='.ctor', flags=6, parameterCount=0, declaringType=11 if ambiguous else 13),
        ]}

    def value_type_definition(self, ti):
        return False

    def source_call(self, owner, module_sha, key, object_abi, choice):
        assert (module_sha, key, object_abi) == ('module', ('direct', 6, 0), True)
        m = self.md['methods'][choice[0]]
        ti = m['declaringType']
        return dict(metadataMethodIndex=choice[0], name=m['name'], owner='Example.Item',
                    static=False, parameters=[], result=VOID, constructor=True,
                    receiverIdentity='18:'+str(ti), receiverTypeIndex=ti,
                    methodInfoUnused=unused_entry_parameter(self.body, 1),
                    evidence=dict(segmentSha256='module', functionIndex=6, sha256='outer', slot=choice[1]))

    def target(self):
        return self.unregistered_table_constructors(9, 'module', self.key, [(0, 30), (1, 31), (2, 32)])


def test_unregistered_table_uses_outer_ctor_before_call_adapter():
    from recovery.code.wasm.test_wasm_state_ir import HELPER, field, object_ir

    table = ConstructorTable()
    fallback = dict(name='UnusedInner', owner='Example.Item', static=False, parameters=[], result=VOID,
                    metadataMethodIndex=80, methodInfoUnused=True, evidence={}, receiverTypeIndex=9,
                    callAdapter=dict(inputSignature=table.signature, resultDropped=False,
                                     arguments=[dict(parameter=0), dict(parameter=1)]))
    calls = {table.key: dict(fallback, tableConstructor=table.target())}
    base = '00 2000 4100 4119 110300 2000 4101 36020c 0b'
    lifted = object_ir(base, {12: field('int', 'int', 'Count', 'int')}, calls=calls,
                       constructor_kind='.ctor', base_constructor_of=11)
    operations = {op['kind']: op for op in lifted['stateIR']['operations']}
    assert operations['implicit-base-constructor']['metadataMethodIndex'] == 0
    assert operations['unregistered-table-constructor']['source']['tableConstructor']['dispatchSlot'] == 25
    assert 'source-call-adapter' not in operations

    allocation = dict(allocators={('direct', 5, 0): dict(sourceHelper=HELPER)},
                      allocation_facts=lambda _: dict(valueType=False, abstract=False, generic=False))
    fresh = '01017f 41e40028020010052202 2000 4119 110300 200020023602080b'
    lifted = object_ir(fresh, {8: field('reference', '18:12', 'Item', 'Game.Thing')}, calls=calls, **allocation)
    assert 'new Game.Thing()' in lifted['source']
    assert lifted['dependenciesNotClaimedRestored'] == [1]

    lifted = object_ir(base, {12: field('int', 'int', 'Count', 'int')}, calls=calls)
    assert 'this.@UnusedInner()' in lifted['source']
    assert any(op['kind'] == 'source-call-adapter' for op in lifted['stateIR']['operations'])


@pytest.mark.parametrize('options', [dict(duplicate_slot=True), dict(wrong_type=True)])
def test_unregistered_table_ctor_requires_unique_entry_with_exact_abi(options):
    assert ConstructorTable(**options).target() is None


@pytest.mark.parametrize('options,parent', [
    (dict(live_info=True), 11),
    (dict(ambiguous=True), 11),
    ({}, 19),
    ({}, None),
])
def test_unregistered_table_ctor_rejects_wrong_receiver_or_hidden_context(options, parent):
    from recovery.code.wasm.test_wasm_state_ir import field, object_ir

    table = ConstructorTable(**options)
    other = dict(metadataMethodIndex=4, name='.ctor', owner='Example.Other', static=False,
                 parameters=[], result=VOID, evidence={}, constructor=True, receiverTypeIndex=23)
    calls = {table.key: dict(tableConstructor=table.target(), foldedCandidates=[other])}
    with pytest.raises(ValueError, match='types admit 0'):
        object_ir('00 2000 4100 4119 110300 2000 4101 36020c 0b',
                  {12: field('int', 'int', 'Count', 'int')}, calls=calls,
                  constructor_kind='.ctor', base_constructor_of=parent)


@pytest.mark.parametrize('receiver_unused', [True, False])
def test_exact_table_alias_can_use_current_instance_only_for_dead_receiver(receiver_unused):
    common = dict(metadataMethodIndex=8, name='Read', owner='Holder', receiverTypeIndex=12,
                  receiverIdentity='owner', parameters=[INT], result=INT, static=False,
                  methodInfoUnused=True, receiverUnused=receiver_unused, foldedUnusedReceiver=True,
                  exactTableAliasReceiver=True, inaccessibleTableReceiver=13, evidence={},
                  tableAliasEvidence=dict(dispatchSlot=25, methodSlot=30))
    def lift(target, owner=12, static=False):
        return lower(bytes.fromhex('0041004107410041191103000b'), {}, [], INT, object_abi=True,
                     owner_index=owner, owner_type='Holder', static=static, receiver_compatible=lambda a,b: a == b,
                     calls={('indirect', 25, 3): dict(foldedCandidates=[target])})

    if receiver_unused:
        result = lift(common)
        assert 'this.@Read(unchecked((int)(7)))' in result['source']
        assert any(op['kind'] == 'unused-instance-argument' for op in result['stateIR']['operations'])
        for target, owner, static in ((common, 13, False), (common, 12, True),
                                      (dict(common, methodInfoUnused=False), 12, False),
                                      (dict(common, virtual=True), 12, False)):
            with pytest.raises(ValueError, match='types admit 0'):
                lift(target, owner, static)
    else:
        with pytest.raises(ValueError, match='types admit 0'):
            lift(common)


@pytest.mark.parametrize('duplicate_slot, different_parameter, virtual, hidden_context, expected', [
    (False, False, False, False, True),
    (True, False, False, False, False),
    (False, True, False, False, False),
    (False, False, True, False, False),
    (False, False, False, True, False),
])
def test_table_alias_requires_physical_dispatch_and_same_metadata_signature(
        duplicate_slot, different_parameter, virtual, hidden_context, expected):
    import struct

    class AliasTable(ConstructorTable):
        def table_instance_alias(self, owner, module_sha, key, choice):
            if hidden_context:
                return None
            return dict(receiverTypeIndex=12, parameters=[INT], result=INT, receiverUnused=True,
                        methodInfoUnused=True, virtual=virtual, tableAliasEvidence=dict(dispatchSlot=25))

    table = AliasTable(duplicate_slot=duplicate_slot)
    signature = dict(params=[0x7f]*3, results=[0x7f])
    table.functions[25] = (dict(typeSignature=signature), b'', 'module')
    table.declared_types['module'][3] = signature
    table.receiver_owners = {12}
    table.raw = struct.pack('<IIiIIi', 0, 0, 7, 0, 0, 8 if different_parameter else 7)
    table.pstart, table.psize = 0, len(table.raw)
    table.md = {'methods': [
        dict(index=0, name='Read', flags=1, parameterCount=1, parameterStart=0,
             declaringType=11, genericContainerIndex=-1, returnTypeIndex=7),
        dict(index=1, name='Read', flags=1, parameterCount=1, parameterStart=1,
             declaringType=12, genericContainerIndex=-1, returnTypeIndex=7),
    ]}
    target = table.inaccessible_table_targets(12, 'module', table.key, (0, 25), [(0, 25), (1, 30)], signature)
    assert bool(target and target['foldedCandidates'][0].get('foldedUnusedReceiver')) is expected


def test_folded_aggregate_call_binds_receiver_after_hidden_result_pointer():
    from recovery.code.wasm.test_wasm_state_ir import field

    components = {0: field('float', 'float', 'X', 'float')}
    result = dict(identity='Point', storage='struct', type='Point', components=components)
    owner = dict(metadataMethodIndex=7, owner='Holder', name='Read', receiverIdentity='owner',
                 receiverTypeIndex=12, static=False, parameters=[], result=result, methodInfoUnused=True,
                 evidence=dict(segmentSha256='module', functionIndex=7, sha256='body', slot=70))
    peer = dict(owner, metadataMethodIndex=8, owner='Peer', receiverTypeIndex=13)
    field_result = dict(identity='float', storage='float', type='float')
    frame = '01017f230041106b210120012400'
    call = '2001200041001007'
    tail = '20012a0200200141106a24000b'

    def lift(candidates, instruction=call, **options):
        return lower(bytes.fromhex(frame+instruction+tail), {}, [], field_result, object_abi=True,
                     owner_index=12, owner_type='Holder', receiver_compatible=lambda a,b: a == b,
                     calls={('direct', 7, 0): dict(foldedCandidates=candidates)}, **options)

    lifted = lift([owner, peer])
    assert 'this.@Read()' in lifted['source']
    assert {'folded-aggregate-call', 'struct-result-write'} <= {op['kind'] for op in lifted['stateIR']['operations']}
    for targets in ([peer], [dict(owner, methodInfoUnused=False)], [dict(owner, virtual=True)],
                    [owner, dict(owner, metadataMethodIndex=8)], [owner, dict(peer, evidence={})]):
        with pytest.raises(ValueError, match='types admit 0'):
            lift(targets)
    wide = dict(result, components={0: components[0], 4: dict(components[0], target='Y')})
    with pytest.raises(ValueError, match='exceeds its private frame'):
        lift([dict(owner, result=wide), dict(peer, result=wide)], '2001410c6a200041001007')
    with pytest.raises(ValueError, match='types admit 0'):
        lift([owner, peer], '4100200041001007')

    dead = dict(owner, receiverUnused=True, foldedAggregateUnusedReceiver=True)
    erased_call = '2001200141001007'
    recovered = lift([dead, peer], erased_call)
    assert 'this.@Read()' in recovered['source']
    assert 'unused-instance-argument' in {op['kind'] for op in recovered['stateIR']['operations']}
    for rejected in ([owner, peer], [dict(dead, receiverUnused=False), peer],
                     [dict(dead, methodInfoUnused=False), peer],
                     [dead, dict(peer, result=wide)], [dead, dict(dead, metadataMethodIndex=9)],
                     [dead, dict(peer, static=True)], [dead, dict(peer, evidence={})]):
        with pytest.raises(ValueError, match='types admit 0'):
            lift(rejected, erased_call)
    with pytest.raises(ValueError, match='types admit 0'):
        lift([dead, peer], erased_call, static=True)


def test_folded_aggregate_argument_keeps_layout_and_definite_write_checks():
    from recovery.code.wasm.test_wasm_state_ir import field

    components = {0: field('float', 'float', 'X', 'float')}
    point = dict(identity='Point', storage='struct', type='Point', components=components)
    target = dict(metadataMethodIndex=8, owner='Holder', name='Accept', receiverIdentity='owner',
                  receiverTypeIndex=12, static=False, parameters=[point], result=VOID, methodInfoUnused=True,
                  evidence=dict(segmentSha256='module', functionIndex=8, sha256='body', slot=80))
    other = dict(target, metadataMethodIndex=9, owner='Peer', receiverTypeIndex=13)
    prologue = '00230041106b210120012400'
    write = '200120002a0208380200'
    call = '2000200141001008'
    epilogue = '200141106a24000b'

    def lift(candidates, initialization=write):
        return lower(bytes.fromhex(prologue+initialization+call+epilogue), {8: components[0]}, [], VOID,
                     object_abi=True, owner_index=12, owner_type='Holder', receiver_compatible=lambda a,b: a == b,
                     calls={('direct', 8, 0): dict(foldedCandidates=candidates)})

    assert 'this.@Accept(((Point)(new Point { @X = greaFrameWord0 })))' in lift([target, other])['source']
    with pytest.raises(ValueError, match='precedes definite write'):
        lift([target, other], '')
    wrong_record = dict(point, identity='OtherPoint', type='OtherPoint')
    with pytest.raises(ValueError, match='types admit 0'):
        lift([target, dict(target, metadataMethodIndex=9, parameters=[wrong_record])])


def test_inaccessible_aggregate_slot_binds_only_the_fixed_current_receiver():
    from recovery.code.wasm.test_wasm_state_ir import field

    float_ = dict(identity='float', storage='float', type='float')
    point = dict(identity='Point', storage='struct', type='Point',
                 components={0: field('float', 'float', 'X', 'float')})

    class AggregateTable(ConstructorTable):
        signature = dict(params=[0x7f]*3, results=[])
        entry = dict(typeSignature=signature, functionIndex=6, sha256='same')

        def source_call(self, owner, module, key, object_abi, choice):
            assert (owner, module, key, object_abi, choice) == (12, 'module', self.key, True, (1, 30))
            return self.alternate

    def table(**options):
        result = AggregateTable(**options)
        stub = bytes.fromhex('00 1005 200020012002 2300 110300 0b')
        result.module_bytes = {'other': stub}
        result.modules = {'module': {6: result.entry},
                          'other': {7: dict(result.entry, offset=0, bytes=len(stub), sha256='stub')}}
        result.declared_types['other'] = {3: result.signature}
        result.imports = {'other': {5: dict(module='wasm_split', name='different',
                                          signature=dict(params=[], results=[]))}}
        binding = dict(tables=[dict(module='primary', name='table', elementType=0x70)],
                       globals=[dict(module='wasm_split', name='__wasm_split_waitTableId', type=127, mutable=1)])
        result.binding_imports = {'module': binding, 'other': binding}
        result.md = dict(methods=[
            dict(index=i, name='Read', flags=1, declaringType=ti, genericContainerIndex=-1,
                 returnTypeIndex=4, parameterCount=0) for i, ti in enumerate((11, 12))])
        result.alternate = dict(metadataMethodIndex=1, owner='Holder', name='Read', static=False,
                                receiverTypeIndex=12, receiverIdentity='owner', parameters=[], result=point,
                                methodInfoUnused=True, tableAliasEvidence=dict(dispatchSlot=25, methodSlot=30),
                                evidence=dict(segmentSha256='module', functionIndex=6, sha256='same', slot=30))
        return result

    def bind(table):
        return table.inaccessible_aggregate_table_target(12, 'module', table.key, (0, 25), [(0, 25), (1, 30)])

    def lift(entry, receiver='2000'):
        body = '00 230041106b210120012400 2001'+receiver+'41004119110300 20012a0200200141106a24000b'
        return lower(bytes.fromhex(body), {}, [], float_, object_abi=True, owner_index=12,
                     owner_type='Holder', calls={AggregateTable.key: entry})

    target = bind(table())
    result = lift(target)
    assert 'this.@Read()' in result['source']
    proof, = [op for op in result['stateIR']['operations'] if op['kind'] == 'original-table-function-alias']
    assert proof['originalTableMethodIndex'] == 0
    with pytest.raises(ValueError, match='types admit 0'):
        lift(target, receiver='4100')
    split = table(duplicate_slot=True)
    assert bind(split) is None
    split.imports['other'][5]['name'] = 'wait'
    alias = bind(split)['foldedCandidates'][0]['tableAliasEvidence']
    assert alias['shadowedDispatch'][0]['sha256'] == 'stub'
    split.binding_imports['other'] = dict(tables=[], globals=[])
    assert bind(split) is None
    assert bind(table(wrong_type=True)) is None
    invalid = table()
    invalid.alternate['methodInfoUnused'] = False
    assert bind(invalid) is None
    invalid = table()
    invalid.md['methods'][1]['returnTypeIndex'] = 9
    assert bind(invalid) is None
    invalid = table()
    invalid.alternate['evidence']['sha256'] = 'different'
    assert bind(invalid) is None


def test_folded_dead_word_argument_requires_exact_native_slot_and_current_receiver():
    ref = dict(identity='18:23', storage='reference', type='Peer', typeDefinitionIndex=23)
    member = dict(metadataMethodIndex=8, name='Accept', owner='Holder', static=False, parameters=[INT],
                  result=VOID, methodInfoUnused=True, receiverTypeIndex=12, receiverIdentity='owner',
                  evidence=dict(segmentSha256='module', functionIndex=8, sha256='body', slot=81))
    peer = dict(member, metadataMethodIndex=9, owner='Peer', receiverTypeIndex=23)
    body = '00 2000200141001008 0b'
    factory = dict(metadataMethodIndex=6, name='Read', owner='Holder', static=True,
                   parameters=[], result=ref, evidence={})

    def lift(candidates, proof=lambda *args: args == ('module', 8, 'body', 1), source=body):
        return lower(bytes.fromhex(source), {}, [dict(ref, name='peer')], VOID, object_abi=True, owner_index=12,
                     owner_type='Holder', calls={('direct', 8, 0): dict(foldedCandidates=candidates),
                                                 ('direct', 6, 0): factory}, unused_word_argument=proof)

    body_with_effect = '00 20004100100641001008 0b'
    result = lift([member, peer], source=body_with_effect)
    assert result['source'].count('Holder.@Read()') == 1
    assert result['source'].index('Holder.@Read()') < result['source'].index('this.@Accept(((int)(default(int))))')
    proof, = [row for row in result['stateIR']['operations'] if row['kind'] == 'unused-word-argument']
    assert proof['wasmParameterIndex'] == 1
    for targets in ([dict(member, virtual=True), peer], [dict(member, methodInfoUnused=False), peer],
                    [member, dict(member, metadataMethodIndex=9)],
                    [member, dict(peer, parameters=[dict(INT, storage='uint')])],
                    [member, dict(peer, evidence=dict(peer['evidence'], sha256='different'))]):
        with pytest.raises(ValueError, match='types admit 0'):
            lift(targets)
    with pytest.raises(ValueError, match='types admit 0'):
        lift([member, peer], proof=lambda *_: False)
    with pytest.raises(ValueError, match='types admit 0'):
        lift([member, peer], source='00 2001200141001008 0b')


def test_folded_parameterized_constructor_keeps_base_arguments_and_initialization_order():
    from recovery.code.wasm.test_wasm_state_ir import field

    source = dict(segmentSha256='module', functionIndex=6, sha256='body', slot=60)
    base = dict(metadataMethodIndex=8, owner='Parent', receiverTypeIndex=13, name='.ctor',
                static=False, constructor=True, methodInfoUnused=True, parameters=[INT], result=VOID,
                evidence=source)
    peer = dict(base, metadataMethodIndex=9, owner='Peer', receiverTypeIndex=14)
    owned = dict(field('int', 'int', 'Initial', 'int'), declaringTypeIndex=12, metadataFieldIndex=10)
    later = dict(owned, target='Later', metadataFieldIndex=11)
    before = '20004101360208'
    call = '2000200141001006'
    after = '2000200136020c'

    def lift(candidates=(base, peer), *, parent=13, prefix=before, invoke=call, suffix=after, allowed=True):
        return lower(bytes.fromhex('00'+prefix+invoke+suffix+'0b'), {8: owned, 12: later},
                     [dict(INT, name='value')], VOID, object_abi=True, owner_index=12, owner_type='Child',
                     calls={('direct', 6, 0): dict(foldedCandidates=candidates)}, constructor_kind='.ctor',
                     base_constructor_of=parent, field_initializers_allowed=allowed)

    result = lift()
    assert result['baseConstructor']['metadataMethodIndex'] == 8
    assert result['baseConstructor']['initializer'] == ' : base(((int)(@value)))'
    assert [f['name'] for f in result['fieldInitializers']] == ['Initial']
    assert result['constructorBody'] == 'this.@Later = @value;'
    assert result['dependenciesNotClaimedRestored'] == [8]
    assert lift(prefix='', suffix='')['constructorBody'] == ''
    for options in (
        dict(parent=15), dict(invoke='4100200141001006'), dict(candidates=(dict(base, methodInfoUnused=False), peer)),
        dict(candidates=(base, dict(base, metadataMethodIndex=9))),
    ):
        with pytest.raises(ValueError, match='types admit 0'):
            lift(**options)
    with pytest.raises(ValueError, match='follows other effects'):
        lift(allowed=False)
    with pytest.raises(ValueError, match='field declaration order'):
        lift(prefix='2000410236020c'+before)
    with pytest.raises(ValueError, match='unconditional'):
        lift(prefix='20010440', suffix='0b'+after)
