"""Index forms of published Creator bundles, and how far one unreadable part of a game reaches."""
import json

import pytest

from grea.recovery.code.js import class_shapes, native_methods
from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.sources import bundle as bundles
from grea.recovery.sources.bundle import Bundle
from grea.recovery.sources.compiled import ParseError

from recovery.fixtures import normal
from recovery.test_cocos38 import fixture38

KEYS = [f'00000000-0000-4000-8000-{n:012d}' for n in range(1, 5)]


def prefab(name):
    return normal([{'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
                   {'__type__': 'cc.Node', '_name': name, '_active': True, '_children': [], '_components': [],
                    '_contentSize': {'width': 40, 'height': 30}}])


def pack(*names):
    document = prefab(names[0])
    return [*document[:5], [prefab(name)[5:] for name in names]]


def bundle(root, name, *, uuids=KEYS[:2], packs=None, files=None, **fields):
    folder = root / 'assets' / name
    config = dict(name=name, engineVersion='2.4.15', uuids=list(uuids), types=['cc.Prefab'], packs=packs or {},
                  paths={str(i): [f'ui/{name}{i}', 0] for i in range(len(uuids))},
                  versions={'import': [x for key in [*range(len(uuids)), *(packs or {})] for x in (key, 'a')]}, **fields)
    folder.mkdir(parents=True)
    write_json(folder / 'config.json', config)
    for key, value in (files or {}).items():
        path = folder / 'import' / key[:2] / (key + '.a.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, value)
    return folder / 'config.json'


@pytest.mark.parametrize('members', [[0, 1], ['0', '1'], KEYS[:2]], ids=['numbers', 'digits', 'identities'])
def test_pack_members_in_every_written_form(tmp_path, members):
    read = Bundle(bundle(tmp_path, 'main', packs={'0aaaaaaa1': members}, files={'0aaaaaaa1': pack('Shop', 'Bag')}))
    names = [read.asset(index)['document']['instances'][1]['_name'] for index in (0, 1)]
    assert names == ['Shop', 'Bag']


def test_an_asset_in_two_packs_is_read_when_they_agree(tmp_path):
    packs = {'0aaaaaaa1': [0, 1], '0bbbbbbb1': [1, 0]}
    same = Bundle(bundle(tmp_path, 'same', packs=packs, files={'0aaaaaaa1': pack('Shop', 'Bag'), '0bbbbbbb1': pack('Bag', 'Shop')}))
    assert same.asset(0)['document']['instances'][1]['_name'] == 'Shop'
    differs = Bundle(bundle(tmp_path, 'differs', packs=packs, files={'0aaaaaaa1': pack('Shop', 'Bag'), '0bbbbbbb1': pack('Bag', 'Old')}))
    with pytest.raises(ParseError, match='AMBIGUOUS_PACK_CONTENTS'):
        differs.asset(0)
    assert differs.asset(1)['document']['instances'][1]['_name'] == 'Bag'


def test_a_refused_pack_is_parsed_once(tmp_path, monkeypatch):
    path = bundle(tmp_path, 'main', packs={'0aaaaaaa1': [0, 1]}, files={'0aaaaaaa1': pack('Shop', 'Bag')})
    read, parsed = Bundle(path), []

    def load(raw, **options):
        parsed.append(1)
        bundles.fail('BUDGET_EXCEEDED', '$', 'too large')
    monkeypatch.setattr(bundles, 'load', load)
    for index in (0, 1):
        with pytest.raises(ParseError, match='BUDGET_EXCEEDED'):
            read.asset(index)
    assert len(parsed) == 1


def test_one_unreadable_bundle_and_an_empty_one_do_not_end_the_conversion(tmp_path):
    source = tmp_path / 'source'
    bundle(source, 'aaa', uuids=[])
    bundle(source, 'private', uuids=['packed by the game itself / 1'])
    bundle(source, 'shop', uuids=KEYS[:1], files={KEYS[0]: prefab('Shop')})
    # More bundles than a small game has.
    for index in range(20):
        bundle(source, f'extra{index}', uuids=[f'00000000-0000-4000-9000-{index:012d}'],
               files={f'00000000-0000-4000-9000-{index:012d}': prefab(f'Extra{index}')})
    result = convert_package(source, 'unity6', tmp_path / 'out', offline=True)['structuredRecovery']
    assert result['status'] == 'partial' and result['normalized']['nodes'] == 21
    assert [row['location'] for row in result['skippedBundles']] == ['source/assets/private/config.json']
    manifest = json.loads((tmp_path / 'out/UnityProject/manifest.json').read_bytes())
    assert 'BUNDLE_INDEX_UNREADABLE' in {row['code'] for row in manifest['diagnostics']}


def test_an_input_of_only_unreadable_bundles_says_so(tmp_path):
    source = tmp_path / 'source'
    bundle(source, 'private', uuids=['packed by the game itself / 1'])
    result = convert_package(source, 'unity6', tmp_path / 'out', offline=True)['structuredRecovery']
    assert (result['status'], result['reason']) == ('failed', 'INVALID_UUID')


def test_a_script_that_cannot_be_converted_keeps_the_scenes(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    bundle(source, 'shop', uuids=KEYS[:1], files={KEYS[0]: prefab('Shop')})
    (source / 'game.js').write_text('cc._RF.push(module,"00000000-0000-4000-8000-000000000009","Shop");cc._RF.pop();')

    def refuse(*arguments):
        raise ValueError('the converter ended')
    monkeypatch.setattr(class_shapes, 'source_plan', refuse)
    result = convert_package(source, 'unity6', tmp_path / 'out', offline=True)['structuredRecovery']
    assert result['status'] == 'partial' and result['normalized']['nodes'] == 1
    plan = json.loads((tmp_path / 'out/Structured/UnityProject-plan/plan.json').read_bytes())
    row = next(row for row in plan['diagnostics'] if row['code'] == 'SOURCE_CLASSES_NOT_CONVERTED')
    assert 'the converter ended' in row['message']


def test_a_setter_without_a_parameter_stays_in_the_source_runtime():
    entry = dict(className='Fade', nativeMethods=[
        dict(name='level', kind='get', returns='double', params=[], body=''),
        dict(name='level', kind='set', returns='void', params=[], body='')], hostMethods=[])
    native_methods.settle_accessors(entry)
    assert entry['nativeMethods'] == []
    assert {(row['name'], row['kind']) for row in entry['hostMethods']} == {('level', 'get'), ('level', 'set')}


def test_creator38_pack_containers_and_standalone_animation_clips(tmp_path):
    config = fixture38(tmp_path / 'source')
    data = json.loads(config.read_bytes())
    clip, container = '10101010-0000-4000-8000-000000000001', '0aaaaaaa1'
    data['packs'][container] = data['packs'].pop('texpack')
    data['uuids'] += [clip, container]
    data['paths']['4'] = ['motion/intro', 4]
    data['types'].append('cc.AnimationClip')
    data['versions']['import'] += [4, 'v1']
    write_json(config, data)
    path = config.parent / 'import/10' / (clip + '.v1.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    document = [dict(__type__='cc.AnimationClip', _tracks=[{'__id__': 1}]),
                dict(__type__='cc.RealCurve', bytes=dict(__type__='TypedArrayRef', ctor='Uint8Array', offset=1, length=2))]
    write_json(path, dict(version=1, document=document, chunks=['.bin']))
    path.with_suffix('.bin').write_bytes(b'abcd')
    read = Bundle(config, 'cocos-3.8.7-bundle')
    assert read.asset(4)['document'] == dict(root=0, instances=document) and read.asset(4)['ccon']['chunk']['bytes'] == 4
    # The table of identities names the pack itself too; it is an envelope, not an unreadable object.
    assert (read.asset(5)['kind'], read.asset(5)['document']) == ('source-pack-container', None)


def test_geometry_beyond_a_32_bit_float_takes_the_default_of_that_value(tmp_path):
    source = tmp_path / 'source'
    document = [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
                {'__type__': 'cc.Node', '_name': 'Light', '_active': True, '_children': [], '_components': [],
                 '_contentSize': {'width': 40, 'height': 30}, '_anchorPoint': {'x': 7.358606184665294e+39, 'y': 0.25}}]
    bundle(source, 'shop', uuids=KEYS[:1], files={KEYS[0]: normal(document)})
    convert_package(source, 'unity6', tmp_path / 'out', offline=True)
    plan = json.loads((tmp_path / 'out/Structured/UnityProject-plan/plan.json').read_bytes())
    assert plan['nodes'][0]['anchor'] == [0.5, 0.25] and plan['nodes'][0]['size'] == [40, 30]
    assert 'SOURCE_GEOMETRY_OUT_OF_RANGE' in {row['code'] for row in plan['diagnostics']}


def test_a_component_repeated_on_a_node_becomes_native_once(tmp_path):
    source = tmp_path / 'source'
    button = {'__type__': 'cc.Button', 'node': {'__id__': 1}}
    document = [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
                {'__type__': 'cc.Node', '_name': 'Collect', '_active': True, '_children': [],
                 '_components': [{'__id__': 2}, {'__id__': 3}], '_contentSize': {'width': 40, 'height': 30}},
                dict(button, _enabled=False), dict(button, _enabled=True)]
    bundle(source, 'shop', uuids=KEYS[:1], files={KEYS[0]: normal(document)})
    convert_package(source, 'unity6', tmp_path / 'out', offline=True)
    plan = json.loads((tmp_path / 'out/Structured/UnityProject-plan/plan.json').read_bytes())
    rows = {row['sourceId'].rsplit('#')[1]: row['convertible'] for row in plan['components']}
    assert list(rows.values()) == [False, True], rows
    assert 'SOURCE_COMPONENT_REPEATED' in {row['code'] for row in plan['diagnostics']}


def test_a_button_beside_a_native_toggle_stays_a_handoff():
    from grea.recovery.targets.unity import settle_repeated
    components = [dict(sourceId=f's#{i}', node=node, type='cc.Button', convertible=True) for i, node in enumerate(('a', 'b', 'c'))]
    diagnostics = []
    settle_repeated(components, diagnostics, [dict(kind='cc.Toggle', sourceId='t#1', nodeSourceId='a'),
                                             dict(kind='cc.Toggle', sourceId='t#2', nodeSourceId='b', nativeBindingBlocked=True)])
    assert [row['convertible'] for row in components] == [False, True, True] and len(diagnostics) == 1
