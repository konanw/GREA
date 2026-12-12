import hashlib
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.state_fragment_events import EventMethods
from grea.recovery.code.wasm.wasm_state_ir import lower


INT = dict(identity='int', storage='int', type='int')
VOID = dict(identity='void', storage='void', type='void')


class CoordinateLayout(EventMethods, CallMethods):
    def __init__(self, *, getter_offset=4, setter_offset=4, setter_abi=0x7f):
        self.value_layouts = {}
        self.read_cache = {}
        self.write_cache = {}
        self.adapted_methods = set()
        self.raw = b'\0' * 8 + b'\1\0\0\0'
        self.pstart = 0
        self.resolver = SimpleNamespace(registered_type=lambda index: {'typeKind': 1 if index == 2 else 8})
        self.blocks = {1: '// RVA: 0x1\n// RVA: 0x2\n'}
        self.md = dict(types=[{}, dict(flags=8, genericContainerIndex=-1, parentTypeIndex=-1,
                                      methodStart=0, methodCount=2)], methods=[
            dict(index=0, name='get_Y', declaringType=1, returnTypeIndex=1, flags=0x806,
                 parameterCount=0, genericContainerIndex=-1),
            dict(index=1, name='set_Y', declaringType=1, returnTypeIndex=2, flags=0x806,
                 parameterCount=1, parameterStart=0, genericContainerIndex=-1),
        ])
        self.functions = {}
        self.modules = {'segment': {}}
        for fn, body, params, results in (
            (1, bytes([0, 0x20, 0, 0x28, 2, getter_offset, 0x0b]), [0x7f]*2, [0x7f]),
            (2, bytes([0, 0x20, 0, 0x20, 1, 0x36, 2, setter_offset, 0x0b]), [0x7f, setter_abi, 0x7f], []),
        ):
            entry = dict(functionIndex=fn, offset=0, bytes=len(body), sha256=hashlib.sha256(body).hexdigest(),
                         typeSignature=dict(params=params, results=results))
            self.functions[fn] = entry, body, 'segment'
            self.modules['segment'][fn] = entry
        self.lanes = {0: dict(INT, target='first', metadataFieldIndex=1, sourceFieldVisibility=6),
                      4: dict(INT, target='second', metadataFieldIndex=2, sourceFieldVisibility=1)}

    def decorate(self, field, owner):
        return field

    def value_type_definition(self, index):
        return index == 1

    def layout_for(self, index, owner, *, unboxed=False):
        assert index == 1 and unboxed
        return self.lanes

    def result_getters(self, ti):
        return {}

    def accessible(self, visibility, declaring, receiver, owner):
        return visibility == 6

    def method_accessible(self, visibility, declaring, owner):
        return visibility == 6

    def accessor_ancestors(self, index, arguments):
        return [(index, ())]

    def payload_size(self, index):
        return 8

    def descriptor(self, index, owner, generic=None):
        return INT if index == 1 else VOID

    def property_of(self, method, index, parameters):
        return dict(propertyName='Y', propertyKind='set' if parameters else 'get', propertyToken='0x17000001')

    def packed_field_accessor(self, *args):
        return None


def lower_lane(source, *, store=False):
    fields = {8: dict(identity='17:1', type='Example.Coordinate', storage='struct', typeDefinitionIndex=1,
                      target='position', metadataFieldIndex=0)}
    # Load or write the word at enclosing field +8 and value member +4.
    body = '002000410336020c0b' if store else '00200028020c0b'
    return lower(bytes.fromhex(body), fields, [], VOID if store else INT, object_abi=True, owner_index=0,
                 value_layout=lambda ti: source.value_layout(0, ti),
                 value_property_access=lambda ti, at, op, align, write: source.value_property_access(
                     0, ti, at, op, align, write, None))


def test_integer_subfield_lowered_at_registered_lane_through_exact_property():
    source = CoordinateLayout()
    read = lower_lane(source)
    write = lower_lane(source, store=True)
    assert 'this.@position.@Y' in read['source']
    assert 'this.@position.@Y = ' in write['source']
    assert list(source.value_layout(0, 1)) == [0]
    assert read['dependenciesNotClaimedRestored'] == [0]
    assert write['dependenciesNotClaimedRestored'] == [1]


def test_integer_accessor_keeps_reconstruction_fields_and_requires_exact_store():
    source = CoordinateLayout(setter_offset=0)
    assert 'this.@position.@Y' in lower_lane(source)['source']
    with pytest.raises(ValueError, match='Unproved source field offset'):
        lower_lane(source, store=True)
    assert list(source.value_layout(0, 1)) == [0]
    assert source.value_property_access(0, 1, 4, 0x28, 1, False, None) is None
    assert source.value_property_access(0, 1, 4, 0x28, 2, False, 0) is None


@pytest.mark.parametrize('mismatch', ['load-offset', 'store-offset', 'abi', 'readonly', 'explicit', 'generic', 'adapted'])
def test_integer_subfield_rejects_invalid_property_write(mismatch):
    source = CoordinateLayout(getter_offset=0 if mismatch == 'load-offset' else 4,
                              setter_offset=0 if mismatch == 'store-offset' else 4,
                              setter_abi=0x7d if mismatch == 'abi' else 0x7f)
    if mismatch == 'readonly':
        source.lanes[4]['sourceFieldReadonly'] = True
    if mismatch == 'explicit':
        source.md['types'][1]['flags'] = 0x10
    if mismatch == 'generic':
        source.md['types'][1]['genericContainerIndex'] = 0
    if mismatch == 'adapted':
        source.adapted_methods.add(1)
    with pytest.raises(ValueError, match='Unproved source field offset'):
        lower_lane(source, store=True)
