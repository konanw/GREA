import json

import pytest

from grea.recovery.pipeline.creator_asset_graphs import _source_hierarchy, link_authored_assets
from grea.recovery.pipeline.creator_component_types import ROOT, authored_template, bindings, registrations, supported
from grea.recovery.sources.creator_component_state import authored_fields


def test_versioned_component_registration_and_class_state_are_separate():
    assert len(supported('24')) == 31
    assert len(supported('38')) == 29
    for version in ('24','38'):
        generated = registrations(version)
        assert generated.index('Register("cc.Button"') < generated.index('Register("cc.Toggle"')
        assert 'cc.Sprite.prototype.fillRange' in bindings(version)
        assert 'cc.Sprite.prototype.unspecified' not in bindings(version)
    assert 'cc.PhysicsPolygonCollider' in supported('24')
    assert 'cc.PolygonCollider2D' in supported('38')
    assert 'Register("cc.UITransform", "cc.Component", true, "cc.UITransformComponent")' in registrations('38')
    assert {'cc.UITransform.prototype.width','cc.UITransform.prototype.setContentSize',
            'cc.UITransform.prototype.convertToWorldSpaceAR'} <= bindings('38')
    assert {'cc.UITransformComponent','cc.UITransformComponent.prototype.width',
            'cc.UITransformComponent.prototype.setContentSize'} <= bindings('38')
    assert {'cc.Node.prototype._uiProps','cc.UITransform.prototype.__preload',
            'cc.UITransform.prototype.onDestroy'} <= bindings('38')
    assert 'cc.Node.prototype._uiProps' not in bindings('24')
    assert 'cc.UITransform' not in supported('24')
    assert 'cc.UIRenderer.prototype.color' in bindings('38')
    events = {'cc.Button.EventType.CLICK', 'cc.Toggle.EventType.CLICK', 'cc.Toggle.EventType.TOGGLE'}
    assert events <= bindings('38')
    assert events.isdisjoint(bindings('24'))
    for method in ('__preload', 'update', 'paused'):
        assert 'sp.Skeleton.prototype.' + method in bindings('24')


def test_spine_cache_modes_match_sdk_and_preserve_authored_mode():
    for version in ('24', '38'):
        paths = bindings(version)
        for method in ('setAnimationCacheMode', 'isAnimationCached', 'invalidAnimationCache'):
            assert f'sp.Skeleton.prototype.{method}' in paths
        assert 'sp.Skeleton.AnimationCacheMode.SHARED_CACHE' in paths
        assert ('sp.Skeleton.prototype.updateAnimationCache' in paths) == (version == '24')
        assert ('cc.sp.SpineAnimationCacheMode.UNSET' in paths) == (version == '38')
    for stored in ('_cacheMode', '_defaultCacheMode', 'defaultCacheMode'):
        fields = authored_fields({'__type__': 'sp.Skeleton', stored: 2}, 'main:skeleton', [])
        assert json.loads(fields) == {'has_defaultCacheMode': True, 'v_defaultCacheMode': 2}


def test_only_the_default_animation_of_a_skeleton_plays_by_itself():
    # The engine starts defaultAnimation; _animationName only remembers what the editor showed last.
    def animation(**stored):
        return json.loads(authored_fields({'__type__': 'sp.Skeleton', 'loop': False, **stored}, 'main:skeleton', [])).get('v_animation')
    assert animation(_animationName='roll') is None
    assert animation(_animationName='roll', defaultAnimation='idle') == 'idle'


def test_creator3_internal_spine_types_are_bound_to_native_adapters_only_for_creator3():
    aliases = {'cc.internal.SpineSkeleton', 'cc.internal.SpineSkeletonData'}
    assert aliases <= bindings('38')
    assert aliases.isdisjoint(bindings('24'))
    assert 'sp.Skeleton.prototype.updateSocketCaches' in bindings('38')
    assert 'sp.Skeleton.prototype.updateSocketCaches' not in bindings('24')


def test_creator24_camera_tracks_static_and_instance_members():
    static = {'cc.Camera.main', 'cc.Camera.cameras', 'cc.Camera.findCamera', 'cc.Camera.main.cullingMask'}
    assert static <= bindings('24')
    assert static.isdisjoint(bindings('38'))
    assert 'cc.Camera.prototype.containsNode' in bindings('24')


def test_spine_setup_pose_methods_are_bound_for_both_baselines():
    methods = ('setToSetupPose', 'setBonesToSetupPose', 'setSlotsToSetupPose')
    for version in ('24', '38'):
        assert {f'sp.Skeleton.prototype.{method}' for method in methods} <= bindings(version)


def test_label_layout_modes_include_source_defaults_and_explicit_wrap():
    for serialized in ('_overflow', '_N$overflow'):
        fields = json.loads(authored_fields(dict(__type__='cc.Label', **{
            serialized: 1, '_enableWrapText': False,
        }), 'main:prefab'))
        assert fields == dict(has_overflow=True, v_overflow=1,
                              has_fontSize=True, v_fontSize=40,
                              has_enableWrapText=True, v_enableWrapText=False)
    defaults = json.loads(authored_fields({'__type__': 'cc.Label'}, 'main:prefab'))
    assert defaults == dict(has_overflow=True, v_overflow=0,
                            has_fontSize=True, v_fontSize=40,
                            has_enableWrapText=True, v_enableWrapText=True)
    for size in (0, 14, 26):
        assert json.loads(authored_fields(dict(__type__='cc.Label', _fontSize=size), 'main:prefab'))['v_fontSize'] == size


def test_authored_values_preserve_compressed_color_size_scoped_references_and_callbacks():
    def values(type_, **fields):
        return json.loads(authored_fields(dict(__type__=type_,**fields),'bundle:tree',[
            dict(target={'__id__':7},_componentId='script',handler='accept',customEventData='value')]))
    assert values('cc.LabelOutline',_color={'__value_type__':4,'values':[0xff804020]})['v_color'] == dict(r=32,g=64,b=128,a=255)
    assert values('cc.Canvas',_designResolution={'__value_type__':5,'values':[320,480]})['v_designResolution'] == dict(width=320,height=480)
    assert values('sp.Skeleton',_skeletonData={'__uuid__':'data'})['v_skeletonData'] == dict(assetId='bundle:data')
    assert values('cc.Label',**{'_N$file': {'__uuid__':'bitmap'}})['v_font'] == dict(assetId='bundle:bitmap')
    assert values('cc.Button',clickEvents=[{'__id__':0}])['v_clickEvents'][0] == dict(
        target=dict(objectId='bundle:tree#7'),component='script',handler='accept',data='value')
    assert values('cc.ToggleContainer',_allowSwitchOff=True,checkEvents=[{'__id__':0}]) == dict(
        has_allowSwitchOff=True,v_allowSwitchOff=True,has_checkEvents=True,
        v_checkEvents=[dict(target=dict(objectId='bundle:tree#7'),component='script',handler='accept',data='value')])
    assert values('cc.Layout',_layoutType=3,_constraint=2,_constraintNum=4,_affectedByScale=True) == dict(
        has_type=True,v_type=3,has_constraint=True,v_constraint=2,has_constraintNum=True,v_constraintNum=4,
        has_affectedByScale=True,v_affectedByScale=True)
    assert authored_fields({'__type__':'custom.Script','_string':'text'},'bundle:tree') is None
    source=authored_template((ROOT/'targets/CreatorAuthored.cs').read_text())
    assert 'case "_string":' in source and '@@' not in source.replace('@@NAMESPACE@@','').replace('@@ADAPTER@@','')
    assert 'put("clickEvents",v_clickEvents ?? Array.Empty<Handler>())' in source


def test_rich_text_exports_its_wrapping_width_and_line_height():
    for width_key, height_key in (('_maxWidth', '_lineHeight'), ('_N$maxWidth', '_N$lineHeight')):
        fields = {'__type__': 'cc.RichText', width_key: 360, height_key: 36}
        assert json.loads(authored_fields(fields, 'bundle:tree')) == {
            'has_lineHeight': True, 'v_lineHeight': 36,
            'has_maxWidth': True, 'v_maxWidth': 360,
        }
    fields['__type__'] = 'cc.Label'
    assert 'maxWidth' not in authored_fields(fields, 'bundle:tree')
    assert 'sealed class RichTextValues' in authored_template((ROOT / 'targets/CreatorAuthored.cs').read_text())


def test_rich_text_keeps_its_own_font():
    fields = json.loads(authored_fields({'__type__': 'cc.RichText', '_N$font': {'__uuid__': 'bold-face'},
                                         '_isSystemFontUsed': False}, 'bundle:tree'))
    assert fields['v_font'] == {'assetId': 'bundle:bold-face'} and fields['v_useSystemFont'] is False


def test_deferred_hierarchy_retains_inline_and_indexed_native_identity():
    data={'sourceId':'main:tree','kind':'cc.Prefab','document':{'root':0,'instances':[
        {'__type__':'cc.Prefab','data':{'__id__':1}},
        {'__type__':'cc.Node','_components':[{'__id__':2},{'__type__':'cc.ParticleSystem','totalParticles':17}]},
        {'__type__':'cc.Label','_string':'body','node':{'__id__':1}}]}}
    root,nodes,components=_source_hierarchy(data)
    assert root=='main:tree#1'
    assert nodes[0]['components']==['main:tree#2','main:tree#1/components/1']
    assert [json.loads(c['nativeSourceFields']) for c in components]==[
        dict(has_string=True,v_string='body',has_overflow=True,v_overflow=0,has_fontSize=True,v_fontSize=40,
             has_enableWrapText=True,v_enableWrapText=True),
        dict(has_totalParticles=True,v_totalParticles=17)]


def test_prefab_dependencies_follow_bundle_redirects_and_never_guess_ambiguous_uuids(tmp_path):
    graph=tmp_path/'view.creatorgraph'
    fields=dict(v_spriteFrame={'assetId':'scene:frame'},v_clip={'assetId':'scene:shared'})
    graph.write_text(json.dumps(dict(components=[dict(nativeSourceFields=json.dumps(fields))])))
    (tmp_path/'image.png').touch()
    entries=[dict(bundle='scene',uuid='view',kind='cc.Prefab',graph=graph.name),
             *[dict(bundle=bundle,uuid=uid,kind='cc.SpriteFrame',path='image.png') for bundle,uid in
               (('art','frame'),('other','shared'),('art','shared'))]]
    link_authored_assets(tmp_path,entries,{'scene:frame':'art:frame'})
    assert json.loads(graph.read_text())['nativeAssets']==[
        dict(id='scene:frame',kind='cc.SpriteFrame',path='image.png',border=[])]


def test_spine_skeletons_are_upgraded_to_the_4_3_standard_for_the_runtime(tmp_path):
    # Recovered 3.8 binaries become 4.3 JSON next to them; the 3.8 source and atlas keep names
    # spine-unity 4.3 does not auto-import.
    from grea.recovery.pipeline.creator_spine43 import UPGRADED_SUFFIX, upgrade_skeleton
    from tests.features.asset.spine38_builder import build
    from tests.features.asset.spine38_sample import sample
    folder = tmp_path / 'Assets/Game/Content/Spine/Actor'
    folder.mkdir(parents=True)
    (folder / 'actor.skel38.bytes').write_bytes(build(sample()))
    record = dict(sourceId='ui:actor', skeletonPath='Assets/Game/Content/Spine/Actor/actor.skel38.bytes',
                  skeletonSource='native-binary')
    target = upgrade_skeleton(tmp_path, record)
    assert target.name == 'actor' + UPGRADED_SUFFIX and '.skel' not in target.stem
    data = json.loads((tmp_path / target).read_text())
    assert data['skeleton']['spine'].startswith('4.3.') and 'constraints' in data
    # An inline JSON skeleton of the same model gives the same data.
    from tests.features.asset import spine38_json
    (folder / 'inline.json38.bytes').write_text(json.dumps(spine38_json.build(sample())))
    inline = upgrade_skeleton(tmp_path, dict(record, skeletonPath='Assets/Game/Content/Spine/Actor/inline.json38.bytes',
                                             skeletonSource='inline-json'))
    assert inline.name == 'inline' + UPGRADED_SUFFIX and json.loads((tmp_path / inline).read_text()) == data
    with pytest.raises(ValueError):
        upgrade_skeleton(tmp_path, dict(record, skeletonSource='unknown'))


def test_creator341_graph_retains_source_profile_and_mask_mapping(tmp_path):
    from grea.recovery.pipeline.package import convert_package
    from tests.recovery.fixtures import PREFAB, normal
    from tests.recovery.test_cocos38 import fixture38

    source = tmp_path/'source'
    config = fixture38(source)
    engine = source/'cocos-js/engine.js'; engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    settings = source/'settings.test.json'
    settings.write_text(json.dumps({'CocosEngine':'3.4.1'}))
    bundle = json.loads(config.read_bytes()); bundle['engineVersion'] = '3.4.1'
    config.write_text(json.dumps(bundle))
    objects = [{'__type__':'cc.Prefab','data':{'__id__':1}},
               {'__type__':'cc.Node','_name':'Clipped','_components':[{'__id__':2}]},
               {'__type__':'cc.Mask','node':{'__id__':1},'_type':0,'_inverted':False}]
    next((source/'import').rglob(PREFAB+'.*.json')).write_text(json.dumps(normal(objects)))
    out = tmp_path/'candidate'
    result = convert_package(source,'unity6',out,offline=True)
    assert result['completed']
    project = out/'UnityProject'
    plan = json.loads((project/'Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    graph, = (project/'SourceRecovery/Graphs').rglob('*.creatorgraph')
    # A graph is a conversion input: Unity neither imports nor ships it.
    assert not list((project/'Assets').rglob('*.creatorgraph'))
    graph = json.loads(graph.read_bytes())
    assert graph['sourceProfile'] == plan['sourceProfile'] == 'cocos-3.4.1-bundle'
    mask, = (c for c in graph['components'] if c['type']=='cc.Mask')
    assert (mask['convertible'], mask['nativeType'], mask['maskType'], mask['inverted']) == (
        True, 'UnityEngine.UI.RectMask2D', 0, False)


def test_creator24_earlier_patch_exports_and_rehydrates_authored_component_fields(tmp_path):
    from grea.recovery.pipeline.package import convert_package
    from grea.recovery.prefab.static.prefab_static_pipeline import ensure_static_fields
    from tests.recovery.fixtures import PREFAB, fixture, normal

    source = tmp_path / 'source'
    config = fixture(source)
    bundle = json.loads(config.read_bytes())
    bundle['engineVersion'] = '2.4.11'
    config.write_text(json.dumps(bundle))
    (source/'game.js').write_text('cc.ENGINE_VERSION="2.4.11";')
    ref = lambda i: {'__id__':i}
    objects = [{'__type__':'cc.Prefab','data':ref(1)},
               {'__type__':'cc.Node','_name':'View','_components':[ref(2),ref(3)]},
               {'__type__':'cc.Label','node':ref(1),'_string':'initial'},
               {'__type__':'ScriptBinding','node':ref(1),'label':ref(2),'caption':'authored'}]
    next((source/'import').rglob(PREFAB+'.*.json')).write_text(json.dumps(normal(objects)))
    out = tmp_path/'candidate'
    result = convert_package(source,'unity',out,offline=True)
    assert result['completed'] and result['creatorEngine']['baselineId']=='24'
    ir = json.loads((out/'Structured/normalize/ir.json').read_bytes())
    row = next(c for c in ir['components'] if c['type']=='ScriptBinding')
    snapshot = row.pop('staticFieldSnapshot')
    assert {f['name']:(f['kind'],f['value']) for f in snapshot['fields']} == {
        'caption':('string','authored'), 'label':('component_ref',row['sourceId'].rsplit('#',1)[0]+'#2')}
    assert any('class StaticFields_ScriptBinding_' in p.read_text()
               for p in (out/'UnityProject/Assets').rglob('*ScriptBinding*.cs'))
    ir.pop('staticFieldPreservation')
    ensure_static_fields(ir)
    assert row['staticFieldSnapshot']==snapshot


def test_nested_authored_slots_preserve_order_and_explicit_redirect_ownership(tmp_path):
    graph = tmp_path / 'view.creatorgraph'
    refs = ['scene:valid', 'scene:broken', 'scene:cycle', 'scene:legacy', 'scene:valid']
    values = {'items': [{'icon': {'assetId': key}} for key in refs]}
    graph.write_text(json.dumps({'components': [{'sourceId': 'view#3', 'nativeSourceFields': json.dumps(values)}]}))
    (tmp_path / 'target.png').touch()
    entries = [dict(bundle='scene', uuid='view', kind='cc.Prefab', graph=graph.name)]
    entries.extend(dict(bundle='art', uuid=name, kind='cc.SpriteFrame', path='target.png')
                   for name in ['frame', 'broken', 'cycle', 'legacy'])
    redirects = {'scene:valid': 'alias:valid', 'alias:valid': 'art:frame',
                 'scene:broken': 'art:removed', 'scene:cycle': 'alias:cycle', 'alias:cycle': 'scene:cycle'}
    slots = link_authored_assets(tmp_path, entries, redirects)
    assert [row['field'] for row in slots] == [['items', i, 'icon'] for i in range(len(refs))]
    assert all(row['component'] == 'view#3' for row in slots)
    assert [row['status'] for row in slots] == [
        'import_planned', 'redirect_target_missing', 'redirect_cycle', 'import_planned', 'import_planned']
    assert [row['id'] for row in json.loads(graph.read_bytes())['nativeAssets']] == ['scene:legacy', 'scene:valid']

def test_authored_font_slot_only_plans_existing_native_truetype(tmp_path):
    graph = tmp_path / 'label.creatorgraph'
    keys = ('dynamic-font', 'bitmap', 'missing')
    refs = {key: {'assetId': 'ui:' + key} for key in keys}
    graph.write_text(json.dumps({'components': [{'sourceId': 'label#1', 'nativeSourceFields': json.dumps(refs)}]}))
    (tmp_path / 'ui.ttf').touch()
    entries = [
        dict(bundle='ui', uuid='label', kind='cc.Prefab', graph=graph.name),
        dict(bundle='ui', uuid=keys[0], kind='cc.TTFFont', path='ui.ttf'),
        dict(bundle='ui', uuid=keys[1], kind='cc.BitmapFont', path='absent.asset'),
        dict(bundle='ui', uuid=keys[2], kind='cc.TTFFont', path='absent.ttf'),
    ]
    slots = link_authored_assets(tmp_path, entries, {})
    assert [s['status'] for s in slots] == ['import_planned', 'target_file_missing', 'target_file_missing']
    assert [s['path'] for s in json.loads(graph.read_bytes())['nativeAssets']] == ['ui.ttf']
