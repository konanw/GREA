"""Serialized listener -> original receiver -> IL2CPP method -> a source-bound C# body."""
import hashlib
import json
import struct
from pathlib import Path

import pytest

from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.unity_event_methods import select
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
from grea.recovery.unity.unity_batch import merged_model_inputs
from grea.recovery.unity.unity_code_model import model
from grea.recovery.unity.unity_events import inventory
from recovery.code.wasm.test_state_fragments import fixture


def digest(b):
    return hashlib.sha256(b).hexdigest()


def ptr(file_id, path_id):
    return {'$type': 'UnityPPtr', 'fileId': str(file_id), 'pathId': str(path_id)}


def node(name, typ, *children):
    return dict(name=name, type=typ, children=list(children))


def vector(name, element):
    return node(name, 'vector', node('Array', 'Array', node('size', 'int'), element))


def listener(mode=3, **overrides):
    value = dict(m_Target=ptr(1, -9007199254740993), m_TargetAssemblyTypeName='', m_MethodName='set_Value',
                 m_Mode=mode, m_CallState=2, m_Arguments=dict(m_IntArgument=42))
    return dict(value, **overrides)


def snapshot(calls):
    item = node('data', 'PersistentCall', node('m_Target', 'PPtr<$Object>'), node('m_MethodName', 'string'),
                node('m_Mode', 'int'), node('m_Arguments', 'ArgumentCache'), node('m_CallState', 'int'))
    event = node('changed', 'NestedEvent', node('m_PersistentCalls', 'PersistentCallGroup', vector('m_Calls', item)))
    schema = node('Base', 'Component', vector('entries', node('data', 'Entry', event)))
    def field(items):
        return dict(changed=dict(m_PersistentCalls=dict(m_Calls=items)))
    objects = [
        dict(file='0', pathId='101', rawSha256='1'*64, type='MonoBehaviour', status='parsed', borrowedSchemaId='layout',
             typeTreeSource='exact-frozen-bundle', schemaProvenance={'layoutSha256': '3'*64}, data=dict(entries=[field(calls), field([])])),
        dict(file='1', pathId='-9007199254740993', rawSha256='2'*64, type='MonoBehaviour', status='unparsed',
             nativePrefix=dict(status='prefix-only', fields=dict(m_Script=ptr(1, 10)))),
        dict(file='2', pathId='10', rawSha256='4'*64, type='MonoScript', status='parsed',
             data=dict(m_ClassName='Node', m_Namespace='Example', m_AssemblyName='Example.dll')),
    ]
    files = [dict(id=str(i), name=name, serializedFileSha256=digest(name.encode()),
                  externals=[dict(fileId='1', path=external)] if external else [])
             for i, (name, external) in enumerate([('scene', 'receiver.assets'), ('receiver.assets', 'script.assets'), ('script.assets', '')])]
    return dict(source={'sha256': 'a'*64}, files=files, objects=objects, borrowedSchemas={'layout': schema})


def event_pin(root, data, *, bulk=False):
    inspection = root/'SourceInspection'
    inspection.mkdir()
    typed = inspection/'typed-objects.json'
    typed.write_text(json.dumps(data))
    receipt = dict(source=data['source'], typedObjectsSha256=digest(typed.read_bytes()))
    (inspection/'inspection.json').write_text(json.dumps(receipt))
    if bulk:
        inspection = root/'merged'
        merged_model_inputs([(root/'container', receipt)], inspection, 'f'*64)
    result = model(inspection, root/'model', bulk=bulk)
    pin = json.loads(Path(result['report']).read_text())['unityEventCalls']
    pin['path'] = 'model/' + pin['path']
    return pin


def code_fixture(root, kind=8, spelling='int', abi='7f', *, store=False):
    spec, args = fixture(root, parameter_type=3, field_kind=kind, kind3=kind, setter_abi=abi,
                         setter_body='00200020013602080b' if store else '000b')
    # Give the fixture's TypeDefs an actual v29 image name and ownership range.
    raw = bytearray((root/'metadata').read_bytes())
    strings, size = struct.unpack_from('<II', raw, 8 + 2*8)
    # The image filename intentionally differs from the managed assembly identity.
    image_name = b'Module.dll\0'
    strings_with_image = raw[strings:strings+size] + image_name + b'Example\0'
    struct.pack_into('<II', raw, 8 + 2*8, len(raw), len(strings_with_image))
    raw.extend(strings_with_image)
    struct.pack_into('<II', raw, 8 + 20*8, len(raw), 40)
    raw.extend(struct.pack('<IiiI6I', size, 0, 0, 2, 0, 0, 0, 0, 0, 0))
    struct.pack_into('<II', raw, 8 + 21*8, len(raw), 64)
    raw.extend(struct.pack('<16I', 0, 0x20000001, 0, 0, size+len(image_name), *([0]*11)))
    type_start = struct.unpack_from('<I', raw, 8 + 19*8)[0]
    struct.pack_into('<i', raw, type_start + 16, 4)       # Node's parent is System.Object.
    struct.pack_into('<i', raw, type_start + 88 + 8, 4)   # System.Object TypeDef's byval index.
    (root/'metadata').write_bytes(raw)
    spec['metadata']['sha256'] = digest(raw)
    module = bytearray((root/'module').read_bytes())
    memory = len(module) - 512
    struct.pack_into('<I', module, memory + 32 + 24, 5)
    struct.pack_into('<I', module, memory + 128 + 4*4, 288)
    struct.pack_into('<II', module, memory + 288, 1, 18 << 16)
    (root/'module').write_bytes(module)
    spec['segments'][0]['sha256'] = digest(module)
    dump = root/'dump'
    dump.write_text(dump.read_text().replace('object', spelling), newline="\n")
    spec['dump']['sha256'] = digest(dump.read_bytes())
    del spec['methods']
    return spec, args


@pytest.mark.parametrize('bulk', [False, True])
def test_fragment_from_nested_event_slots_and_stripped_external_receiver(tmp_path, bulk):
    calls = [listener(), listener(), listener(m_CallState=0), listener(m_Target=ptr(0, 0)),
             listener(m_MethodName=''), listener(mode=0), listener(mode=2), listener(mode=5),
             listener(m_MethodName='Missing'), listener(m_Target=ptr(0, 0), m_TargetAssemblyTypeName='Example.Node, Example')]
    spec, args = code_fixture(tmp_path, store=True)
    spec['unityEventCalls'] = event_pin(tmp_path, snapshot(calls), bulk=bulk)
    result = prepare(args())
    assert result['status'] == 'partial' and result['methods'] == 1 and result['blockedMethods'] == 0
    report = json.loads(Path(result['report']).read_bytes())
    facts = json.loads((tmp_path/spec['unityEventCalls']['path']).read_bytes())
    assert facts['fields'][1]['calls'] == [] and facts['coverage'] == dict(inspectedComponents=1, uninspectedComponents=1)
    first = facts['fields'][0]['calls'][0]
    assert first['target']['pathId'] == '-9007199254740993' and first['script']['file'] == '2'
    assert first['m_Arguments'] == dict(m_IntArgument=42) and first['receiverEvidence'] == 'native-component-prefix'
    rows = report['eventSelection']['calls']
    assert [r['slot'] for r in rows] == list(range(len(calls)))
    assert all(r['path'] == ['entries', 0, 'changed'] for r in rows)
    assert [r['status'] for r in rows[:5]] == ['selected', 'selected', 'disabled', 'null-target', 'empty-method']
    assert [r['metadataMethodIndex'] for r in rows[:2]] == [1, 1]
    assert [r['bodyStatus'] for r in rows[:2]] == ['emitted'] * 2
    assert report['eventSelection']['methodCounts'] == {'emitted': 1}
    assert [r['reason'] for r in rows[5:]] == ['listener-mode-unverified', 'listener-mode-unverified', 'exact-overload-unavailable',
                                              'exact-instance-method-unavailable', 'static-receiver-unverified']
    generated = report['methods'][0]
    assert generated['source'] == 'this.@backing = @value;'
    assert generated['source'] in (tmp_path/'out'/generated['fragment']).read_text()
    assert report['native'] == 'not_run'


@pytest.mark.parametrize('mode,kind,spelling,abi', [(4, 12, 'float', '7d'), (5, 14, 'string', '7f'), (6, 2, 'bool', '7f')])
def test_exact_primitive_parameter_selects_original_body(tmp_path, mode, kind, spelling, abi):
    spec, args = code_fixture(tmp_path, kind, spelling, abi)
    spec['unityEventCalls'] = event_pin(tmp_path, snapshot([listener(mode)]))
    result = prepare(args())
    assert result['methods'] == 1 and result['blockedMethods'] == 0
    assert json.loads(Path(result['report']).read_bytes())['methods'][0]['metadataMethodIndex'] == 1


def test_changed_inventory_exclusive_selection_and_unknown_assembly(tmp_path):
    spec, args = code_fixture(tmp_path)
    data = snapshot([listener()])
    data['objects'][2]['data']['m_AssemblyName'] = 'Module.dll'
    pin = event_pin(tmp_path, data)
    spec['unityEventCalls'] = pin
    result = prepare(args())
    assert result['status'] == 'partial' and result['methods'] == 0
    rows = json.loads(Path(result['report']).read_bytes())['eventSelection']['calls']
    assert rows[0]['reason'] == 'receiver-type-unavailable'
    with pytest.raises(ValueError, match='either'):
        prepare(args(dict(spec, methods=[1]), 'both'))
    with pytest.raises(ValueError, match='instance-state-v1'):
        prepare(args({k:v for k,v in spec.items() if k != 'profile'}, 'legacy'))
    with (tmp_path/pin['path']).open('ab') as file:
        file.write(b' ')
    with pytest.raises(ValueError, match='fingerprint'):
        prepare(args(spec, 'changed'))


def test_inexact_layout_and_ambiguous_external_never_bind_by_name():
    data = snapshot([listener()])
    def inspect():
        objects = {(o['file'], o['pathId']): o for o in data['objects']}
        return inventory(data, objects, 'a'*64)
    data['files'].append(dict(data['files'][1], id='3'))
    assert inspect()['fields'][0]['calls'][0]['reason'] == 'managed-target-unavailable'
    data['objects'][0]['schemaProvenance'] = {}
    assert inspect()['fields'] == [] and inspect()['coverage']['uninspectedComponents'] == 2


def bind(root, raw, pin):
    md = _metadata_v29(raw)
    image = DataImage()
    image.add((root/'module').read_bytes())
    resolver = Resolver(image, md, 32, raw)
    return select(root, pin, raw, md, resolver)


@pytest.mark.parametrize('duplicate', [False, True])
def test_overloads_require_one_exact_non_generic_void_instance_signature(tmp_path, duplicate):
    code_fixture(tmp_path)
    pin = event_pin(tmp_path, snapshot([listener()]))
    raw = bytearray((tmp_path/'metadata').read_bytes())
    methods, size = struct.unpack_from('<II', raw, 8 + 5*8)
    definitions = raw[methods:methods+size]
    overload = definitions[32:64]  # A second one-argument method with the same name.
    struct.pack_into('<i', overload, 12, 1)
    struct.pack_into('<I', overload, 20, 0x06000004)
    struct.pack_into('<II', raw, 8 + 5*8, len(raw), size+32)
    raw.extend(definitions+overload)
    params, size = struct.unpack_from('<II', raw, 8 + 10*8)
    parameters = raw[params:params+size]
    other = bytearray(parameters)
    struct.pack_into('<Ii', other, 4, 0x08000002, 3 if duplicate else 4)
    struct.pack_into('<II', raw, 8 + 10*8, len(raw), 24)
    raw.extend(parameters+other)
    start = struct.unpack_from('<I', raw, 8 + 19*8)[0]
    struct.pack_into('<H', raw, start+64, 4)
    ids, result = bind(tmp_path, raw, pin)
    if duplicate:
        assert ids == [] and result['calls'][0]['reason'] == 'ambiguous-method'
    else:
        assert ids == [1] and result['calls'][0]['token'] == '0x06000002'


def test_inherited_receiver_and_unsupported_method_flags(tmp_path):
    code_fixture(tmp_path)
    data = snapshot([listener()])
    pin = event_pin(tmp_path, data)
    raw = bytearray((tmp_path/'metadata').read_bytes())
    types = struct.unpack_from('<I', raw, 8 + 19*8)[0]
    methods = struct.unpack_from('<I', raw, 8 + 5*8)[0]
    # The fixture base becomes another user-defined type; move both trailing methods into it.
    struct.pack_into('<I', raw, types+88, struct.unpack_from('<I', raw, types+88+4)[0])
    struct.pack_into('<H', raw, types+64, 1)
    struct.pack_into('<i', raw, types+88+36, 1)
    struct.pack_into('<H', raw, types+88+64, 2)
    for i in (1, 2):
        struct.pack_into('<i', raw, methods+i*32+4, 1)
    ids, result = bind(tmp_path, raw, pin)
    assert ids == [1] and (result['calls'][0]['receiverTypeIndex'], result['calls'][0]['declaringTypeIndex']) == (0, 1)
    for offset, fmt, value in [(24, 'H', 0x16), (24, 'H', 0x406), (16, 'i', 0), (8, 'i', 3)]:
        altered = raw.copy()
        struct.pack_into('<'+fmt, altered, methods+32+offset, value)
        ids, result = bind(tmp_path, altered, pin)
        assert ids == [] and result['calls'][0]['reason'] == 'unsupported-listener-signature'


def test_selected_method_with_an_incompatible_wasm_body_stays_blocked(tmp_path):
    spec, args = code_fixture(tmp_path, abi='7d')
    spec['unityEventCalls'] = event_pin(tmp_path, snapshot([listener()]))
    result = prepare(args())
    report = json.loads(Path(result['report']).read_bytes())
    assert result['status'] == 'partial' and result['methods'] == 0 and result['blockedMethods'] == 1
    assert report['eventSelection']['calls'][0]['bodyStatus'] == 'blocked'
    assert report['eventSelection']['methodCounts'] == {'blocked': 1}


def test_no_argument_listener_recovers_an_original_empty_body(tmp_path):
    spec, args = code_fixture(tmp_path)
    raw = (tmp_path/'metadata').read_bytes().replace(b'.ctor\0', b'Reset\0')
    (tmp_path/'metadata').write_bytes(raw)
    spec['metadata']['sha256'] = digest(raw)
    dump = tmp_path/'dump'
    dump.write_text(dump.read_text().replace('void .ctor()', 'void Reset()'), newline="\n")
    spec['dump']['sha256'] = digest(dump.read_bytes())
    spec['unityEventCalls'] = event_pin(tmp_path, snapshot([listener(1, m_MethodName='Reset')]))
    result = prepare(args())
    report = json.loads(Path(result['report']).read_bytes())
    assert result['methods'] == 1 and report['methods'][0]['metadataMethodIndex'] == 2
    assert report['eventSelection']['calls'][0]['bodyStatus'] == 'emitted'


def test_duplicate_serialized_id_cannot_supply_a_receiver(tmp_path):
    data = snapshot([listener()])
    data['objects'].append(dict(data['objects'][1]))
    with pytest.raises(ValueError, match='Multiple objects'):
        event_pin(tmp_path, data)
    assert not (tmp_path/'model').exists()
