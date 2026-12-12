from grea.recovery.pipeline.creator_native_components import inventory


def source(source_id, kind, components):
    return dict(sourceId=source_id, kind=kind, document=dict(root=0, instances=[
        {'__type__': 'cc.Scene' if kind == 'cc.SceneAsset' else 'cc.Node', '_components': components}]))


def test_source_identity_and_sdk_membership_are_independent_of_namespace_and_frequency():
    first = source('main:a', 'cc.Prefab', [{'__id__': 1}, {'__id__': 1}, {'__type__': 'sp.Skeleton'},
                                          {'__type__': 'cc.ProjectOrder'}, {'__type__': 'cc.SpriteFrame'},
                                          {'__type__': 'a-project-script-id'}, None])
    first['document']['instances'].append({'__type__': 'cc.Sprite'})
    second = source('main:b', 'cc.SceneAsset', [{'__type__': 'cc.Sprite'}])
    report = inventory(dict(sourceProfile='cocos-2.4.15-bundle', assets=[first, second, first]))
    assert report['sourceInstances'] == 6 and report['sourceTypes'] == 5
    assert report['sdkComponentTypes'] == 2 and report['sdkComponentInstances'] == 3
    assert [(r['type'], r['instances'], r['sourceAssets'], r['prefabs'], r['scenes'])
            for r in report['components']] == [('cc.Sprite', 2, 2, 1, 1), ('sp.Skeleton', 1, 1, 1, 0)]
    assert report['diagnostics'] == {'DUPLICATE_COMPONENT_REFERENCE': 1, 'DUPLICATE_SOURCE_ASSET_ID': 1,
                                     'EMPTY_COMPONENT_REFERENCE': 1}


def test_creator38_serialized_aliases_share_a_rank_and_count_each_asset_once():
    data = source('main:ui', 'cc.Prefab', [{'__type__': name} for name in
                  ('cc.Button', 'cc.ButtonComponent', 'cc.UITransform', 'cc.ProjectScope', 'cc.Sorting2D')])
    report = inventory(dict(sourceProfile='cocos-3.4.1-bundle', assets=[data]))
    assert report['sdkVersion'] == '3.8.8'
    assert [(r['type'], r['instances'], r['sourceAssets']) for r in report['components']] == [
        ('cc.Button', 2, 1), ('cc.Sorting2D', 1, 1), ('cc.UITransform', 1, 1)]
    legacy = inventory(dict(sourceProfile='cocos-2.4.11-bundle', assets=[data]))
    assert [(r['type'], r['instances']) for r in legacy['components']] == [('cc.Button', 1)]
