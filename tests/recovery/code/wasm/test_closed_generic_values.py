from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods
from grea.recovery.code.wasm.state_fragment_types import TypeMethods
from grea.recovery.code.wasm.wasm_closed_value_layouts import (
    dictionary_enumerator_layout, dictionary_view_enumerator_layout, pair_layout,
)
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_state_ir_values import csharp_type


INT = dict(name='int', typeKind=8)
WIDE = dict(name='ulong', typeKind=11)
REF = dict(name='Example.Node', typeKind=18, typeDefinitionIndex=7)
DICTIONARY = 'System.Collections.Generic.Dictionary`2'
PAIR = 'System.Collections.Generic.KeyValuePair`2'


def closed_layouts(args):
    def instance(index, kind):
        return dict(typeKind=21, definition=dict(typeKind=kind, typeDefinitionIndex=index), arguments=args)

    names = {1: DICTIONARY, 2: DICTIONARY + '.Enumerator', 3: PAIR}
    fields = {2: list(enumerate([instance(1, 18), INT, INT, instance(3, 17), INT], 10)),
              3: list(enumerate(args, 20))}
    opts = dict(name=names.__getitem__, image=lambda _: 'mscorlib.dll',
                members=lambda index, _: fields[index], reference=lambda td: td['typeKind'] == 18)
    return fields, opts


@pytest.mark.parametrize('args,size,current', [([WIDE, REF], 40, 16), ([INT, REF], 24, 12)])
def test_dictionary_enumerator_closes_the_pair_and_accounts_for_alignment(args, size, current):
    _, opts = closed_layouts(args)
    value = dictionary_enumerator_layout(2, 1, args, **opts)
    assert value['bytes'] == size
    assert value['current'] == dict(fieldIndex=13, offset=current, width=16 if size == 40 else 8)
    assert value['currentDefinitionIndex'] == 3


def test_dictionary_enumerator_rejects_different_owner_pair_and_layout():
    args = [WIDE, REF]
    fields, opts = closed_layouts(args)
    assert dictionary_enumerator_layout(2, 1, [WIDE, dict(REF, pinned=True)], **opts) is None
    assert dictionary_enumerator_layout(2, 1, args, **dict(opts, image=lambda _: 'Example.dll')) is None
    fields[3] = list(reversed(fields[3]))
    assert pair_layout(3, args, **opts) is None
    assert dictionary_enumerator_layout(2, 1, args, **opts) is None
    fields[3].reverse()
    fields[2][0][1]['arguments'] = [INT, REF]
    assert dictionary_enumerator_layout(2, 1, args, **opts) is None


@pytest.mark.parametrize('view,arg', [('KeyCollection', 0), ('ValueCollection', 1)])
def test_dictionary_view_uses_its_enclosing_generic_arguments_and_exact_current(view, arg):
    args = [INT, REF]
    view_name = DICTIONARY + '.' + view
    names = {1: DICTIONARY, 2: view_name, 3: view_name + '.Enumerator'}
    owner = dict(typeKind=21, definition=dict(typeKind=18, typeDefinitionIndex=1), arguments=args)
    fields = [owner, INT, INT, args[arg]]
    facts = dict(name=names.__getitem__, image=lambda _: 'mscorlib.dll',
                 members=lambda *_: list(enumerate(fields)), reference=lambda td: td['typeKind'] == 18)
    layout = dictionary_view_enumerator_layout(3, 2, 1, args, **facts)
    assert layout == dict(bytes=16, members=[dict(fieldIndex=n, offset=4*n, width=4) for n in range(4)])
    assert csharp_type(view_name + '<int,Example.Node>') == 'System.Collections.Generic.Dictionary<int, Example.Node>.' + view
    assert csharp_type(csharp_type(view_name + '<int,Example.Node>')) == csharp_type(view_name + '<int,Example.Node>')
    assert csharp_type(view_name + '<int>') is None
    assert dictionary_view_enumerator_layout(3, 2, 1, args, **dict(facts, image=lambda _: 'Example.dll')) is None
    assert dictionary_view_enumerator_layout(3, 2, 1, [INT, dict(REF, byRef=True)], **facts) is None
    fields[-1] = args[1 - arg]
    assert dictionary_view_enumerator_layout(3, 2, 1, args, **facts) is None
    fields[-1] = args[arg]
    fields[0] = dict(owner, arguments=[INT, INT])
    assert dictionary_view_enumerator_layout(3, 2, 1, args, **facts) is None


class ScalarValueMetadata(LayoutMethods):
    name = 'Example.WideWord'
    argument = dict(name=name, typeKind=17, typeDefinitionIndex=0)
    value = dict(type=name, identity='17:0', storage='struct', typeDefinitionIndex=0)
    field = dict(storage='long', type='long', identity='long', target='Value', offset=0)
    md = dict(types=[dict(genericContainerIndex=-1, flags=8, fieldStart=0, fieldCount=1, byvalTypeIndex=0)],
              fields=[dict(typeIndex=0)])
    image = SimpleNamespace(word=lambda _: 0)
    type_table = 0
    open_method_arguments = {}
    closed_primitives = ()

    def __init__(self, *, fields=None, size=8):
        self.fields = {0: self.field} if fields is None else fields
        self.size = size

    def value_type_definition(self, _):
        return True

    def payload_size(self, _):
        return self.size

    def layout_for(self, *_, **_kw):
        return self.fields

    def descriptor(self, *_):
        return self.value

    def decorate(self, desc, _):
        return dict(desc, scalarAbiField=self.field)


def test_whole_payload_size_requires_every_byte_to_belong_to_a_field():
    long = ScalarValueMetadata.field
    padded = ScalarValueMetadata(fields={0:dict(storage='int'), 8:long}, size=16)
    padded.md = dict(types=[dict(ScalarValueMetadata.md['types'][0],fieldCount=2)],
                     fields=[dict(typeIndex=0),dict(typeIndex=1)])
    assert padded.compact_value_size(0, allow_wide=True) == 16
    assert padded.compact_value_size(0, allow_wide=True, no_padding=True) is None
    compact = ScalarValueMetadata()
    assert compact.compact_value_size(0, allow_wide=True, no_padding=True) == 8


def test_closed_wide_record_reference_requires_the_complete_registered_layout():
    md = ScalarValueMetadata()
    assert md.compact_value_size(0) is None  # The narrower enumerator layout remains four-aligned.
    desc = md.closed_descriptor(md.argument, 0, False, by_ref='out', wide_generic_reference=True)
    assert desc['payloadBytes'] == 8
    assert desc['identity'] == md.value['identity'] and desc['closedValueReference']
    for bad in (ScalarValueMetadata(size=16), ScalarValueMetadata(fields={4: md.field}, size=16),
                ScalarValueMetadata(fields={0: dict(md.field, sourceExplicitLayout=True)})):
        with pytest.raises(ValueError, match='separate lowering'):
            bad.closed_descriptor(md.argument, 0, False, by_ref='out', wide_generic_reference=True)


def test_closed_wide_scalar_requires_the_native_lane_and_eight_byte_layout():
    md = ScalarValueMetadata()
    desc = md.closed_descriptor(md.argument, 0, True, scalar_generic=True)
    assert desc['scalarAbiField'] == md.field
    with pytest.raises(ValueError, match='separate lowering'):
        md.closed_descriptor(md.argument, 0, True)
    with pytest.raises(ValueError, match='separate lowering'):
        md.closed_descriptor(dict(md.argument, pinned=True), 0, True, scalar_generic=True)
    with pytest.raises(ValueError, match='separate lowering'):
        ScalarValueMetadata(size=16).closed_descriptor(md.argument, 0, True, scalar_generic=True)


def test_narrow_nullable_requires_the_registered_closed_constructor_and_both_native_lanes():
    class NullableMetadata(CallMethods, LayoutMethods):
        image = SimpleNamespace(word=lambda _: 0)
        type_table = 0
        boolean = dict(typeKind=2)
        variable = dict(typeKind=19, number=0)
        enum = dict(typeKind=17, typeDefinitionIndex=2, name='Example.Choice', byRef=False, pinned=False)
        md = dict(types=[dict(flags=8, fieldStart=0, fieldCount=2, methodStart=0, methodCount=1)],
                  fields=[dict(name='hasValue', typeIndex=1), dict(name='value', typeIndex=2)],
                  methods=[dict(index=8, name='.ctor', parameterCount=1, flags=6)])

        def __init__(self, raw, *, slot=5, kind=8, shared_kind=None):
            self.kind = kind
            self.shared_kind = shared_kind
            self.resolver = SimpleNamespace(registered_type=[dict(typeKind=21, byRef=False, pinned=False,
                definition=dict(name='System.Nullable`1', typeKind=17, typeDefinitionIndex=0),
                arguments=[self.enum]), self.boolean, self.variable].__getitem__)
            body = dict(functionIndex=7, bytes=len(raw), offset=0, sha256='body',
                        typeSignature=dict(params=[127]*3, results=[]))
            self.modules = {'main': {7: body}}
            self.module_bytes = {'main': raw}
            self.module_types = self.imports = self.binding_imports = {}
            self.spec_entries = {8: [(4, 0, 'main', 7)]}
            self.generic_slots = {4: slot}
            self.functions = {5: (body, raw, 'main')}

        def assembly_of(self, _):
            return 'mscorlib.dll'

        def enum_storage(self, td):
            return dict(underlyingKind=self.kind if td == self.enum else self.shared_kind)

        def sequential_generic_members(self, _, args):
            return [(0, self.boolean), (1, args[0])]

        def index_class_instantiations(self):
            pass

        def method_spec(self, _):
            registered = (dict(self.enum, name='Example.SharedChoice', typeDefinitionIndex=3)
                          if self.shared_kind is not None else self.enum)
            return 8, [registered], []

    raw = bytes.fromhex('00 2000 4101 3a0000 2000 2001 360204 0b')
    value = NullableMetadata(raw).nullable_frame_parameter(0)
    assert value['type'] == 'System.Nullable<Example.Choice>'
    assert value['frameValueBytes'] == 8
    assert value['nullableFrameLayout']['valueOffset'] == 4
    assert NullableMetadata(raw, shared_kind=8).nullable_frame_parameter(0) == value
    assert NullableMetadata(raw, shared_kind=9).nullable_frame_parameter(0) is None
    assert NullableMetadata(raw, slot=6).nullable_frame_parameter(0) is None
    assert NullableMetadata(raw, kind=4).nullable_frame_parameter(0) is None
    assert NullableMetadata(raw.replace(b'\x36\x02\x04', b'\x36\x02\x08')).nullable_frame_parameter(0) is None


def test_queue_enumerator_requires_its_closed_reference_current_and_sequential_template():
    queue = 'System.Collections.Generic.Queue`1'
    parent = dict(name=queue, typeKind=18, typeDefinitionIndex=0)
    closed_queue = dict(typeKind=21, definition=parent, arguments=[REF])

    class Metadata(LayoutMethods):
        md = dict(types=[{}, dict(flags=8, fieldStart=0, fieldCount=4, declaringIl2CppTypeIndex=4)],
                  fields=[dict(index=i, typeIndex=i) for i in range(4)])
        type_table = 0
        image = SimpleNamespace(word=lambda _: 0)
        owner_images = [(0, 'mscorlib.dll')]

        def value_type_definition(self, idx):
            return idx == 1

        def closed_reference(self, td):
            return td['typeKind'] == 18

        def sequential_generic_members(self, _ti, _args):
            return list(enumerate(types[:4]))

    types = [closed_queue, INT, INT, REF, parent]
    metadata = Metadata()
    metadata.resolver = SimpleNamespace(name=lambda _: queue + '.Enumerator', registered_type=types.__getitem__)
    value = metadata.collection_enumerator_value(1, [REF])
    assert value['payloadBytes'] == 16
    assert value['type'] == 'System.Collections.Generic.Queue<Example.Node>.Enumerator'
    assert value['enumeratorLayout']['members'][-1] == dict(fieldIndex=3, offset=12, width=4)
    assert metadata.collection_enumerator_value(1, [INT]) is None
    types[0] = dict(closed_queue, arguments=[INT])
    assert metadata.collection_enumerator_value(1, [REF]) is None


def test_by_value_pair_load_requires_the_closed_accessor_and_rejects_writes():
    integer = dict(type='int', identity='int', storage='int')
    name = 'System.Collections.Generic.KeyValuePair<int, string>'
    args = [INT, dict(name='string', typeKind=14)]
    param = dict(name='pair', type=name, identity='closed:' + name, storage='struct', typeDefinitionIndex=3,
                 genericDefinitionIndex=3, genericArguments=args, payloadBytes=8, closedValueParameter=True)

    def read(_, at, op, align, generic):
        if (at, op, align, generic) == (0, 0x28, 2, (3, args)):
            return dict(integer, target='Key', inlinedAccessor=dict(metadataMethodIndex=8))

    def restore(code, *, reader=read):
        return lower(bytes.fromhex(code), {}, [param], integer, static=True, object_abi=True, inlined_read=reader)

    assert '@pair.@Key' in restore('0020002802000b')['source']
    with pytest.raises(ValueError, match='lacks proved layout'):
        restore('0020002802040b')
    with pytest.raises(ValueError, match='foreign receiver mutation'):
        restore('002000410036020041000b')
    with pytest.raises(ValueError, match='lacks proved layout'):
        restore('0020002802000b', reader=lambda *_: None)


class Factory(TypeMethods):
    # The combined fragment class also mixes in CallMethods; these fixtures declare no hiding ancestor.
    def hidden_base_call(self, owner, method, class_arguments=()):
        return None

    def __init__(self, *, name='GetEnumerator', size=40, abi=None, bound=True, unique_slot=True):
        self.size = size
        self.unique_slot = unique_slot
        self.resolver = SimpleNamespace(name=lambda ti: DICTIONARY,
                                        registered_type=lambda _: self.returned)
        self.md = dict(methods={9: dict(name=name, declaringType=1, parameterCount=0, flags=6,
                                       returnTypeIndex=4, token='0x06000001')})
        self.generic_cache = {}
        self.generic_specs = {('main', 7): [2]} if bound else {}
        self.modules = {'main': {7: dict(functionIndex=7,
                                       typeSignature=abi or dict(params=[127]*3, results=[]), sha256='body')}}
        self.functions = {8: (self.modules['main'][7], None, 'main')}
        self.returned = dict(definition=dict(typeDefinitionIndex=2, typeKind=17), arguments=[WIDE, REF])

    def method_spec(self, _):
        return 9, [WIDE, REF], []

    def shares(self, source, target):
        return arguments_key(source) == arguments_key(target)

    def sharing_proofs(self, *_):
        return []

    def forwarded(self, *_):
        return None

    def unique_table_entry(self, module, key, *, native=False):
        if self.unique_slot and native and (module, key) == ('main', (8, 4)):
            return self.modules['main'][7], 'main'

    def call_adapter(self, *_):
        return None

    def method_accessible(self, *_):
        return True

    def collection_enumerator_value(self, ti, args):
        if ti == 2 and arguments_key(args) == arguments_key([WIDE, REF]):
            return dict(identity='closed:enumerator', storage='struct', type='Example.Enumerator',
                        genericArguments=args, payloadBytes=40, enumeratorLayout=dict(collectionDefinitionIndex=1),
                        requireExactSlot=True)

    def substitute(self, td, _):
        return td

    def aggregate_result_storage(self, sh, fn, width):
        assert (sh, fn, width) == ('main', 7, 40)
        return dict(bytes=width) if width == self.size else None

    def descriptor(self, _index, _owner, *, generic_record, generic, return_buffer=False):
        if self.md['methods'][9]['name'] == 'Read' and return_buffer:
            return dict(identity='17:3', storage='struct', type='Example.Record', frameValueBytes=24)
        raise ValueError('aggregate ABI unproved')

    def decorate(self, desc, _owner):
        return desc

    def bind(self, args=(WIDE, REF), key=('direct', 7, 0), *, opaque_results=True):
        usage = dict(methodSpecIndex=2, metadataMethodIndex=9, classArguments=args, methodArguments=[])
        return self.generic_call(1, 'main', key, usage, opaque_results=opaque_results)


def test_hidden_enumerator_destination_requires_exact_closed_identity_and_extent():
    result = Factory().bind()['result']
    assert result['frameValueBytes'] == 40
    assert result['returnStorage']['bytes'] == 40
    with pytest.raises(ValueError, match='aggregate ABI unproved'):
        Factory(size=24).bind()
    with pytest.raises(ValueError, match='caller method specification'):
        Factory().bind((INT, REF))
    with pytest.raises(ValueError, match='aggregate ABI unproved'):
        Factory(bound=False).bind()
    byref = Factory()
    byref.returned['byRef'] = True
    with pytest.raises(ValueError, match='aggregate ABI unproved'):
        byref.bind()
    factory = Factory()
    assert factory.bind(key=('indirect', 8, 4))['result']['frameValueBytes'] == 40
    with pytest.raises(ValueError, match='caller ABI'):
        factory.bind(key=('indirect', 8, 5))
    with pytest.raises(ValueError, match='unique indirect target'):
        Factory(unique_slot=False).bind(key=('indirect', 8, 4))


def test_closed_named_result_uses_sret_only_with_a_registered_output_abi():
    factory = Factory(name='Read')
    assert factory.bind()['result']['frameValueBytes'] == 24
    with pytest.raises(ValueError, match='aggregate ABI unproved'):
        factory.bind(opaque_results=False)
    for facts in (dict(bound=False), dict(abi=dict(params=[127, 127], results=[127])),
                  dict(abi=dict(params=[126, 127, 127], results=[])),
                  dict(abi=dict(params=[127, 127], results=[]))):
        with pytest.raises(ValueError, match='aggregate ABI unproved'):
            Factory(name='Read', **facts).bind()


@pytest.mark.parametrize('as_result', [False, True])
def test_generic_scalar_uses_only_its_own_registered_native_lane(as_result):
    class ScalarFactory(Factory):
        def __init__(self, *, lane=126, **facts):
            params = [127, 127] if as_result else [127, lane, 127]
            results = [lane] if as_result else []
            super().__init__(name='Read' if as_result else 'Write', abi=dict(params=params, results=results), **facts)
            self.raw = bytes(12)
            self.pstart = 0
            self.psize = len(self.raw)
            self.md['methods'][9].update(parameterCount=int(not as_result), parameterStart=0)

        def descriptor(self, index, _owner, **options):
            if not as_result and index == 4:
                return dict(identity='void', storage='void', type='void')
            return ScalarValueMetadata().closed_descriptor(ScalarValueMetadata.argument, 0, True,
                                                           scalar_generic=options.get('scalar_generic', False))

    target = ScalarFactory().bind(key=('indirect', 8, 4))
    desc = target['result'] if as_result else target['parameters'][0]
    assert desc['scalarAbiField'] == ScalarValueMetadata.field
    for facts in (dict(lane=127), dict(bound=False), dict(unique_slot=False)):
        with pytest.raises(ValueError, match='separate lowering'):
            ScalarFactory(**facts).bind(key=('indirect', 8, 4))


def test_pair_current_requires_the_entire_closed_member_copy():
    receiver = dict(closedAggregateCurrent=dict(offset=16, width=16, typeDefinitionIndex=3, fieldIndex=4))
    method = dict(name='get_Current', parameterCount=0, returnTypeIndex=4)
    raw = bytes.fromhex('0020002001290310370300200020012903183703080b')

    class Metadata(TypeMethods):
        def substitute(self, td, _):
            return td

        def closed_pair_value(self, ti, args):
            assert ti == 3 and args == [WIDE, REF]
            return dict(payloadBytes=16, storage='struct')

    def bind(code, definition=3):
        metadata = Metadata()
        metadata.modules = {'main': {7: dict(typeSignature=dict(params=[127]*3, results=[]), offset=0, bytes=len(code))}}
        metadata.module_bytes = {'main': code}
        metadata.resolver = SimpleNamespace(registered_type=lambda _: dict(
            definition=dict(typeDefinitionIndex=definition, typeKind=17), arguments=[WIDE, REF]))
        return metadata.closed_current_return('main', 7, method, receiver, [WIDE, REF], [], 1)

    assert bind(raw)['frameValueBytes'] == 16
    assert bind(raw, definition=2) is None
    assert bind(bytes.fromhex('00200020012903103703000b')) is None
    assert bind(raw.replace(bytes.fromhex('290318'), bytes.fromhex('290320'))) is None
