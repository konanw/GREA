import hashlib
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.state_fragment_methods import MethodSteps
from grea.recovery.code.wasm.wasm_state_ir import lower


REFERENCE = dict(identity='18:3', storage='reference', type='Example.Node', typeDefinitionIndex=3)
LONG = dict(identity='long', storage='long', type='long')


class Accessors(CallMethods):
    def __init__(self, *, scalar=False):
        names = ['Item'] if scalar else ['OldItem', 'Item']
        self.md = dict(types=[dict(methodStart=0,methodCount=0),dict(flags=0,methodStart=0,methodCount=len(names)),dict(flags=8)],
                       methods=[dict(index=i,declaringType=1,name='get_'+name,returnTypeIndex=3,flags=6,
                                     parameterCount=0,genericContainerIndex=-1) for i,name in enumerate(names)])
        self.blocks = {
            0: 'public class Leaf : Base {}',
            1: ('// Properties\n'
                + ('' if scalar else '    [Obsolete("Use Item")]\n    public Node OldItem { get; }\n')
                + '    public Node Item { get; }\n    // Methods\n'
                + ''.join('// RVA: 0x'+str(i)+'\n' for i in range(len(names)))),
        }
        body = bytes.fromhex('0020002903100f0b' if scalar else '0020002802100f0b')
        entry = dict(bytes=len(body), offset=0, sha256=hashlib.sha256(body).hexdigest(), functionIndex=23,
                     typeSignature=dict(params=[127,127],results=[126 if scalar else 127]))
        self.functions = {i:(entry,body,'source') for i in range(len(names))}
        self.result = (dict(identity='17:2', storage='struct', type='Example.Number', typeDefinitionIndex=2,
                            scalarAbiField=dict(LONG,target='bits',metadataFieldIndex=11))
                       if scalar else REFERENCE)
        self.fields = {16:dict(storage='struct', typeDefinitionIndex=2, metadataFieldIndex=9)}
        self.size = 8
        self.read_cache = {}
        self.adapted_methods = set()
        self.target_fields = {}

    def accessor_ancestors(self, ti, args):
        return [(0,()),(1,())]

    def method_accessible(self, visibility, declaring, owner):
        return visibility == 6

    def descriptor(self, index, owner, generic=None):
        return self.result

    def decorate(self, desc, owner):
        return desc

    def property_of(self, method, index, parameters):
        return dict(propertyName=method['name'][4:],propertyKind='get')

    def packed_field_accessor(self, *args):
        return None

    def layout_for(self, declaring, owner):
        return self.fields

    def payload_size(self, ti):
        return self.size


def lift(accessors, storage, op):
    param = dict(identity='18:0', storage='reference', type='Example.Leaf', typeDefinitionIndex=0, name='leaf')
    return lower(bytes.fromhex('002000'+op+'0b'), {}, [param], storage, static=True, object_abi=True,
                 reference_layout=lambda ti: {},
                 inlined_read=lambda ti,ofs,op,align: accessors.inlined_read(0,ti,ofs,op,align))


def test_inherited_private_field_uses_proved_nonobsolete_getter_from_folded_aliases():
    result = lift(Accessors(), REFERENCE, '280210')
    assert '.@Item' in result['source'] and 'OldItem' not in result['source']
    proof, = [op for op in result['stateIR']['operations'] if op['kind']=='inlined-accessor']
    assert proof['equivalentGetterMethods']==[0,1]
    assert result['dependenciesNotClaimedRestored']==[1]


@pytest.mark.parametrize('mismatch', ['distinct-body','distinct-result','hidden','virtual','adapted'])
def test_folded_field_getters_refuse_unproved_aliases(mismatch):
    source = Accessors()
    if mismatch == 'distinct-body':
        entry, body, segment = source.functions[0]
        source.functions[0] = (dict(entry,functionIndex=24),body,segment)
    elif mismatch == 'distinct-result':
        source.md['methods'][0]['returnTypeIndex'] = 7
    elif mismatch == 'hidden':
        source.blocks[0] = 'public Node Item { get; }'
    elif mismatch == 'virtual':
        source.md['methods'][1]['flags'] |= 0x40
        # A singleton legacy accessor is a separate path. Verify the alias
        # proof itself rejects virtual getter declarations.
        entry, _, segment = source.functions[1]
        matches = [(m,entry,segment,()) for m in source.md['methods']]
        assert source.folded_field_getter(matches, source.accessor_ancestors(0, ())) is None
        return
    else:
        source.adapted_methods.add(1)
    with pytest.raises(ValueError, match='Unproved source field offset'):
        lift(source, REFERENCE, '280210')


def test_direct_i64_getter_exposes_only_the_complete_registered_scalar_payload():
    result = lift(Accessors(scalar=True), LONG, '290310')
    assert '.@Item.@bits' in result['source']
    proof, = [op for op in result['stateIR']['operations'] if op['kind']=='inlined-accessor']
    assert (proof['accessorShape'],proof['sourceFieldIndex'],proof['componentFieldIndex']) == ('scalar-value-getter',9,11)


@pytest.mark.parametrize('mismatch', ['wrong-offset','wrong-type','wrong-abi','padding','explicit','hidden'])
def test_direct_i64_getter_requires_field_identity_and_exact_value_abi(mismatch):
    source = Accessors(scalar=True)
    op = '290310'
    if mismatch == 'wrong-offset':
        op = '290318'
    elif mismatch == 'wrong-type':
        source.fields[16]['typeDefinitionIndex'] = 8
    elif mismatch == 'wrong-abi':
        source.functions[0][0]['typeSignature']['results'] = [127]
    elif mismatch == 'padding':
        source.size = 16
    elif mismatch == 'explicit':
        source.md['types'][2]['flags'] = 0x10
    else:
        source.blocks[0] = 'public long Item { get; }'
    with pytest.raises(ValueError, match='Unproved source field offset'):
        lift(source, LONG, op)


@pytest.mark.parametrize('accessible', [True, False])
def test_internal_i64_getter_requires_access_from_the_calling_assembly(accessible):
    source = Accessors(scalar=True)
    source.md['methods'][0]['flags'] = 3
    source.method_accessible = lambda visibility, declaring, caller: accessible and visibility == 3
    if accessible:
        assert '.@Item.@bits' in lift(source, LONG, '290310')['source']
    else:
        with pytest.raises(ValueError, match='Unproved source field offset'):
            lift(source, LONG, '290310')


def test_return_before_field_read_is_not_a_getter():
    source = Accessors()
    for index, (entry, _, segment) in source.functions.items():
        body = bytes.fromhex('0020000f2802100b')
        source.functions[index] = dict(entry, sha256=hashlib.sha256(body).hexdigest()), body, segment
    with pytest.raises(ValueError, match='Unproved source field offset'):
        lift(source, REFERENCE, '280210')


@pytest.mark.parametrize('refusal', [None, 'non-field-first', 'wrong-method-abi'])
def test_first_offset_gap_preserves_partial_body_with_later_independent_failures(refusal):
    integer = dict(identity='int', type='int', storage='int')
    field = dict(integer, target='Known')
    receiver = dict(REFERENCE, name='node')
    function_signatures = dict.fromkeys((1, 2, 3), dict(typeSignature=dict(params=[], results=[])))

    def unbound(key):
        raise ValueError('Unbound source callee ' + str(key[1]))

    def object_body(method, segment, body, fields, params, result, options):
        # Keep the normal lowering engine and synthesize only the frozen source bindings.
        return lower(body, fields, params, result, static=True, object_abi=True, calls=unbound,
                     reference_layout=lambda ti: {8: field}, **(options or {}))

    steps = MethodSteps()
    vars(steps).update(bound={}, bound_calls=lambda *args: {}, delegates={},
                       modules={'module': function_signatures}, resolver=SimpleNamespace(usage=None),
                       object_body=object_body, target_members=lambda targets, operations=(): None,
                       instance_accessor=lambda *args, **kwargs: None)
    # Known field read, unknown field read, then three separately unbound calls.
    code = ('1001' if refusal == 'non-field-first' else '') + '20002802081a200028020c1a10011002100341070b'
    state = SimpleNamespace(attempts=[], fields={}, generic_method=None, owner=0, sh='module',
                            body=dict(typeSignature=dict(params=[0x7e, 0x7f] if refusal == 'wrong-method-abi'
                                                         else [0x7f, 0x7f], results=[0x7f])),
                            m=dict(name='Read', flags=0x10), parameters=[receiver], result='int',
                            ret=integer, source=bytes.fromhex('00'+code))
    with pytest.raises(ValueError):
        steps.lift_method(state, 0)
    failure = next(attempt for attempt in state.attempts if attempt['pattern'] == 'typed-object-ir')
    assert len(failure['blockers']) == 4
    if refusal:
        assert 'partialBody' not in failure
    else:
        partial = failure['partialBody']
        assert '@node.@Known' in partial['source']
        assert partial['source'].count('GreaGap.Unrecovered(') == 4
        assert partial['gaps'][0]['reason'].startswith('Unproved source field offset: ')
        assert all(gap['root'] for gap in partial['gaps'])
