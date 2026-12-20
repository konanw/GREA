import hashlib
import json
import pytest

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.prefab.static import prefab_static_mask_continuation as masks
from grea.recovery.prefab.static.prefab_static_mask_sort import StaticMaskSortError, _redirected_mask_frame
from grea.recovery.shader import shader_profiles
from recovery.fixtures import normal
from recovery.prefab.static.test_prefab_static_mask_continuation import FRAGMENT_SHA, VERTEX_SHA, _effect_root


def test_whole_package_emits_source_bound_masks_with_a_compiled_engine(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    prefab, material, effect, other_prefab, dependent = [
        f'00000000-0000-4000-8000-{n:012d}' for n in range(1, 6)]
    node = {'__type__': 'cc.Node', '_name': 'Viewport', '_active': True, '_children': [],
            '_contentSize': {'width': 60, 'height': 40}, '_components': [{'__id__': 2}]}
    objects = [
        (prefab, [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}}, node,
                  {'__type__': 'cc.Mask', 'node': {'__id__': 1}}]),
        (material, [{'__type__': 'cc.Material', '_name': 'builtin-2d-sprite', '_effectAsset': {'__uuid__': effect},
                     '_techniqueData': {'0': {'defines': {'USE_TEXTURE': True}}}}]),
        (effect, [_effect_root()]),
        (other_prefab, [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
                        dict(node, _name='Independent', _components=[])]),
        (dependent, [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
                     dict(node, _name='Dependent', _components=[], template={'__uuid__': prefab})]),
    ]
    for uid, rows in objects:
        path = source / 'import' / uid[:2] / (uid + '.a.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, normal(rows))
    write_json(source / 'config.json', {
        'name': 'internal', 'engineVersion': '2.4.15',
        'uuids': [prefab, material, effect, other_prefab, dependent], 'packs': {},
        'paths': {'0': ['ui/Viewport', 0], '1': ['materials/builtin-2d-sprite', 1], '2': ['effects/sprite', 2],
                  '3': ['ui/Independent', 0], '4': ['ui/Dependent', 0]},
        'types': ['cc.Prefab', 'cc.Material', 'cc.EffectAsset'],
        'versions': {'import': [0,'a',1,'a',2,'a',3,'a',4,'a']}})

    factory = b'function(){cc.Class({name:"cc.Mask"});throw Error("source must never run");}'
    script = b'/* UTF-8: \xe9\x81\xae */ (' + factory + b')();'
    (source / 'engine.js').write_bytes(script)
    digest = hashlib.sha256(factory).hexdigest()
    monkeypatch.setattr(masks, 'COMPILED_MASK_FACTORY_SHA256', digest)
    monkeypatch.setattr(shader_profiles, 'VERTEX_SHA256', VERTEX_SHA)
    monkeypatch.setattr(shader_profiles, 'FRAGMENT_SHA256', FRAGMENT_SHA)
    out = tmp_path / 'export'
    receipt = convert_package(source, 'unity6', out, offline=True)
    assert receipt['structuredRecovery']['projects']
    instruction = json.loads((out/'UnityProject/Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    assert instruction['staticMasksPresent']
    contract = instruction['staticMasks']
    proof = contract['sourceEngine']['compiledFactory']
    assert proof['sha256'] == digest
    assert script[proof['sourceBytes']['start']:proof['sourceBytes']['end']] == factory
    row, = contract['masks']
    assert row['sourceOriginId'] == row['sourceId']
    assert row['sourceMaterialResolution'] == 'engine-default-builtin'
    assert row['resolvedSourceMaterialId'] == 'internal:' + material
    assert masks.validate_import_contract(instruction)['sourceMaskCount'] == 1
    proof['sha256'] = '0' * 64
    with pytest.raises(masks.StaticMaskContinuationError, match='STATIC_MASK_IMPORT_CONTRACT_INVALID'):
        masks.validate_import_contract(instruction)

    # Without the proven engine, a plain rectangle still clips from its own serialized fields and no Prefab is lost.
    (source / 'engine.js').write_bytes(script.replace(b'cc.Class', b'cc.Other'))
    declared = convert_package(source, 'unity6', tmp_path/'declared', offline=True)
    assert declared['structuredRecovery']['projects']
    plan = json.loads((tmp_path/'declared/Structured/UnityProject-plan/plan.json').read_bytes())
    mask, = [c for c in plan['components'] if c['type'] == 'cc.Mask']
    assert (plan['declaredMasks'], mask['nativeType'], mask['convertible']) == (True, 'UnityEngine.UI.RectMask2D', True)
    assert len(plan['sourcePrefabs']) == 3 and 'staticMasks' not in plan
    instruction = json.loads((tmp_path/'declared/UnityProject/Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    assert masks.validate_import_contract(instruction)['status'] == 'source-declaration'
    bound = next(c for c in instruction['components'] if c['type'] == 'cc.Mask')
    with pytest.raises(masks.StaticMaskContinuationError, match='DECLARED_MASK_SOURCE_BINDING_MISMATCH'):
        masks.validate_import_contract(dict(instruction, components=[dict(bound, inverted=True)]))

    # With the proven engine, a mask whose material is not in the package keeps its graph and its users out.
    (source / 'engine.js').write_bytes(script)
    write_json(source / 'import' / prefab[:2] / (prefab + '.a.json'), normal([
        objects[0][1][0], node, {'__type__': 'cc.Mask', 'node': {'__id__': 1}, '_materials': [{'__uuid__': prefab[:-1] + '9'}]}]))
    other = convert_package(source, 'unity6', tmp_path/'other', offline=True)
    assert other['structuredRecovery']['projects']
    other_plan = json.loads((tmp_path/'other/Structured/UnityProject-plan/plan.json').read_bytes())
    assert other_plan['excludedMaskGraphs'] == ['internal:' + prefab, 'internal:' + dependent]
    assert [p['sourceId'] for p in other_plan['sourcePrefabs']] == ['internal:' + other_prefab]
    assert any(d['code'] == 'SOURCE_MASK_GRAPH_EXCLUDED' for d in other_plan['diagnostics'])
    assert any(d['code'] == 'SOURCE_MASK_DEPENDENCY_EXCLUDED' for d in other_plan['diagnostics'])


def test_image_mask_redirect_is_bound_to_the_original_bundle_and_frame():
    source = {'sourceId': 'ui:frame', 'kind': 'redirect', 'redirectTarget': 'art:frame'}
    target = {'sourceId': 'art:frame', 'kind': 'cc.SpriteFrame'}
    manifest = {'assets': [source, target, {'sourceId': 'unrelated:frame', 'kind': 'cc.SpriteFrame'}]}
    assert _redirected_mask_frame(manifest, 'ui:template#4', 'frame') == 'art:frame'
    assert _redirected_mask_frame(manifest, 'unrelated:template#4', 'frame') is None
    source['redirectTarget'] = 'other:frame'
    with pytest.raises(StaticMaskSortError, match='redirect target missing'):
        _redirected_mask_frame(manifest, 'ui:template#4', 'frame')
