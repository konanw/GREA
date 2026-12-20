"""Which source components get a substitute, and what each one keeps of the source."""
import json

import pytest

from grea.recovery.targets import substitutes


def component(kind, node='n', convertible=False, **fields):
    return dict(sourceId=node + '/' + kind, type=kind, node=node, convertible=convertible, **fields)


def planned(*components, spine=True, sprites=('a:frame',)):
    substitutes.plan(list(components), lambda value: value, set(sprites), spine)
    return [row.get('substitute') for row in components]


@pytest.mark.parametrize('source,unity,dropped', [
    ('<color=#A24B12>Rich</c><color=#0fffff>Text</color>', '<color=#A24B12>Rich</color><color=#0fffff>Text</color>', []),
    ('<b>a<size=30>b</size></b>', '<b>a<size=30>b</size></b>', []),
    ('<color=red>a<color=#0f0>b</c></c>', '<color=#ff0000>a<color=#00ff00>b</color></color>', []),
    ('<outline color=#fff width=2>text</outline> end', 'text end', ['outline']),
    ("a<br/>b<img src='coin'/>", 'a\nb', ['img']),
    ('<color=#ffffff>open', '<color=#ffffff>open</color>', []),
    ('1 < 2', '1 < 2', []),
])
def test_creator_markup_becomes_unity_markup(source, unity, dropped):
    assert substitutes.markup(source) == (unity, dropped)


def test_text_without_its_font_is_shown_with_its_effects():
    label, outline, shadow, lonely = planned(
        component('cc.Label', font='a:font', text='x'), component('cc.LabelOutline'),
        component('cc.LabelShadow', shadowColor=[0, 0, 0, 255], shadowOffset=[2, -2], shadowBlur=2), component('cc.LabelOutline', node='other'))
    assert label['kind'] == 'text' and label['limits'] and outline['kind'] == 'outline'
    assert shadow == dict(kind='shadow', color=[0, 0, 0, 255], offset=[2, -2], limits=['阴影没有模糊'])
    assert lonely is None  # An outline without a label draws nothing in the source either.


def test_masks_keep_their_shape_and_unsupported_ones_stay_reported():
    fields = lambda **values: json.dumps(values)
    shapes = planned(
        component('cc.Mask', 'a', maskType=1, inverted=False, nativeSourceFields=fields(has_segments=True, v_segments=32)),
        component('cc.Mask', 'b', maskType=2, inverted=False, nativeSourceFields=fields(v_spriteFrame=dict(assetId='a:frame'))),
        component('cc.Mask', 'c', maskType=0, inverted=True),
        component('cc.Mask', 'd', maskType=2, inverted=False, nativeSourceFields=fields(v_spriteFrame=dict(assetId='a:absent'))),
        component('cc.Mask', 'e', maskType=1, inverted=True))
    assert [(row or {}).get('shape') for row in shapes] == ['ellipse', 'image', 'around', None, None]
    assert shapes[0]['segments'] == 32 and shapes[1]['sprite'] == 'a:frame'


def test_spine_needs_its_runtime_and_keeps_its_first_state():
    fields = json.dumps(dict(v_skeletonData=dict(assetId='a:hero'), v_defaultSkin='red', v_animation='idle', v_loop=False))
    found, = planned(component('sp.Skeleton', nativeSourceFields=fields))
    assert found['control'] == dict(kind='spine', skeleton='a:hero', skin='red', animation='idle', loop=False, premultipliedAlpha=True, timeScale=1)
    assert planned(component('sp.Skeleton', nativeSourceFields=fields), spine=False) == [None]


def test_a_node_draws_one_graphic():
    """The second text of a node would replace the first, so it is reported instead."""
    assert [bool(row) for row in planned(component('cc.Label', text='a'), component('cc.RichText', text='b'))] == [True, False]
    assert planned(component('cc.Sprite', convertible=True), component('cc.Label', text='a')) == [None, None]


def test_converted_and_natively_planned_components_are_left_alone():
    assert planned(component('cc.Label', convertible=True, text='a'), component('sp.Skeleton', 'm', nativeControl=dict(kind='spine')),
                   component('cc.ParticleSystem', 'p')) == [None, None, None]


def absent(code, sid, message=''):
    return dict(code=code, sourceId=sid, message=message)


def test_assets_without_a_file_in_the_source_are_named_apart():
    """A picture, the frame cut from it, and the skeleton drawn with it: one file is missing, three kinds of object."""
    fields = lambda name, asset: json.dumps({'v_' + name: dict(assetId=asset)})
    components = [
        component('cc.Sprite', 'a', spriteFrame='a:frame'), component('cc.Sprite', 'b', spriteFrame='a:kept'),
        component('sp.Skeleton', 'c', nativeSourceFields=fields('skeletonData', 'a:hero')),
        component('sp.Skeleton', 'd', nativeSourceFields=fields('skeletonData', 'a:other')),
        component('Script', 'e', staticFieldBinding=dict(fields=[
            dict(sourceFieldName='icons', refValues=['a:kept', 'a:frame']), dict(sourceFieldName='icon', refValue='a:kept')]))]
    result = dict(components=components, diagnostics=[
        absent('MISSING_OR_AMBIGUOUS_FILE', 'a:picture'),
        absent('UNSUPPORTED_ASSET_SEMANTIC', 'a:frame', 'COCOS3_IMAGE_EDGE at a:picture: Exact source ImageAsset identity unavailable'),
        # Refused for another reason, although its picture is there: that stays a failure of the conversion.
        absent('UNSUPPORTED_ASSET_SEMANTIC', 'a:kept', 'COCOS3_FRAME_GEOMETRY at a:kept: Custom pivot needs a separate adapter')])
    asset = lambda sid, kind, *references, **more: dict(sourceId='a:' + sid, bundle='a', key=sid, kind=kind, references=list(references), **more)
    manifest = dict(assets=[
        asset('picture', None), asset('drawn', 'cc.ImageAsset', native='drawn.png'),
        asset('sheet', 'cc.Texture2D', 'picture', document={}), asset('page', 'cc.Texture2D', 'drawn', document={'root': 0}),
        asset('frame', 'cc.SpriteFrame', 'sheet', document={'root': 0}), asset('kept', 'cc.SpriteFrame', 'page', document={'root': 0}),
        asset('hero', 'sp.SkeletonData', 'sheet', native='hero.bin'), asset('other', 'sp.SkeletonData', 'page', native='other.bin')])
    substitutes.missing_from_source(result, lambda value: value, manifest)
    assert [row.get('missingSourceAsset') for row in components] == ['a:frame', None, 'a:hero', None, None]
    assert components[4]['missingSourceFields'] == ['icons']


def test_an_asset_another_bundle_contains_is_not_missing():
    result = dict(components=[component('sp.Skeleton', nativeSourceFields=json.dumps(dict(v_skeletonData=dict(assetId='a:hero'))))],
                  diagnostics=[absent('MISSING_OR_AMBIGUOUS_FILE', 'a:sheet')])
    manifest = dict(assets=[
        dict(sourceId='a:sheet', bundle='a', key='sheet', kind=None, references=[]),
        dict(sourceId='b:sheet', bundle='b', key='sheet', kind='cc.Texture2D', native='sheet.png', references=[]),
        dict(sourceId='a:hero', bundle='a', key='hero', kind='sp.SkeletonData', native='hero.bin', references=['sheet'])])
    substitutes.missing_from_source(result, lambda value: value, manifest)
    assert 'missingSourceAsset' not in result['components'][0]


def finding(code, sid, message='', **more):
    return dict(code=code, sourceId=sid, message=message, **more)


def test_only_what_the_missing_file_explains_is_marked():
    from grea.recovery.unity.unity_verification_contract import mark_missing_source_assets
    plan = dict(components=[
        dict(sourceId='s#1/components/0', missingSourceAsset='a:frame'), dict(sourceId='s#2/components/0', missingSourceAsset='a:frame'),
        dict(sourceId='s#3/components/0', missingSourceFields=['icon'])])
    coverage = dict(components=[
        dict(sourceId='s#1/components/0', nativeComponentReadback=dict(evidenceGap='sprite-missing')),
        dict(sourceId='s#2/components/0', nativeComponentReadback=dict(evidenceGap='color-differs'))])
    rows = mark_missing_source_assets([
        finding('NATIVE_STATIC_FIELD_READBACK_INCOMPLETE', 's#1/components/0'),
        finding('COMPONENT_NATIVE_ENABLED_MISMATCH', 's#1/components/0'),  # The missing file does not explain this one.
        finding('NATIVE_STATIC_FIELD_READBACK_INCOMPLETE', 's#2/components/0'),
        finding('STATIC_FIELD_NATIVE_MISMATCH', 'x', 'field differs: s#3/components/0/icon')], plan, coverage)
    assert [row.get('missingSourceAsset') for row in rows] == ['a:frame', None, None, 's#3/components/0']
    # The Prefab repeats the same components; one that is not explained keeps the whole row.
    repeated = lambda *names: finding('SOURCE_PREFAB_REFERENCE_MISMATCH', 's', 'Saved component references differ: ' + str(list(names)))
    rows = mark_missing_source_assets([repeated('s#1/components/0'), repeated('s#1/components/0', 's#9/components/0')], plan, coverage)
    assert [bool(row.get('missingSourceAsset')) for row in rows] == [True, False]
    # A second field of the same script fails for another reason: the script is no longer explained.
    rows = mark_missing_source_assets([
        finding('STATIC_FIELD_NATIVE_MISMATCH', 'x', 'field differs: s#3/components/0/icon'),
        finding('STATIC_FIELD_NATIVE_MISMATCH', 'x', 'field differs: s#3/components/0/speed')], plan, coverage)
    assert not any(row.get('missingSourceAsset') for row in rows)


def test_an_asset_of_a_bundle_that_was_not_given_is_missing():
    """The package lists the bundle and its redirects; the game downloads the bundle itself after it starts."""
    components = [component('cc.Sprite', 'a', spriteFrame='game:far'), component('cc.Sprite', 'b', spriteFrame='game:near'),
                  component('Script', 'c', staticFieldBinding=dict(fields=[dict(sourceFieldName='root', refValue='game:scene#4')]))]
    manifest = dict(assets=[dict(sourceId='game:near', bundle='game', key='near', kind='cc.SpriteFrame', document={'root': 0}, references=[])])
    substitutes.missing_from_source(dict(components=components, diagnostics=[]), lambda value: {'game:far': 'remote:far'}.get(value, value), manifest)
    assert [row.get('missingSourceAsset') for row in components] == ['game:far', None, None]
    assert 'missingSourceFields' not in components[2]  # An object of the scene is not an asset.
