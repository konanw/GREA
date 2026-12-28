"""Creator finds an asset by its UUID in every bundle, so a reference may leave the bundle that makes it."""
import json

from grea.recovery.normalize import borrowed_references, shipped_elsewhere


def asset(bundle, key, document=None, kind='cc.SpriteFrame', **more):
    return dict(sourceId=bundle + ':' + key, bundle=bundle, key=key, kind=kind if document else None, document=document, native=None, **more)


PICTURE = dict(root=0, value='picture')


def test_a_listed_asset_is_taken_from_the_bundle_that_contains_it():
    found = shipped_elsewhere([asset('game', 'aaaa'), asset('shared', 'aaaa', PICTURE)])
    assert found['aaaa']['sourceId'] == 'shared:aaaa'


def test_equal_copies_are_one_asset_and_different_ones_are_not_guessed():
    copies = [asset('one', 'aaaa', PICTURE), asset('two', 'aaaa', dict(PICTURE))]
    assert shipped_elsewhere(copies)['aaaa']['sourceId'] == 'one:aaaa'
    assert 'aaaa' not in shipped_elsewhere([*copies, asset('three', 'aaaa', dict(root=0, value='other'))])


def test_a_redirect_is_not_a_copy():
    redirect = dict(asset('game', 'aaaa', PICTURE), kind='redirect', redirectTarget='shared:aaaa')
    assert shipped_elsewhere([redirect]) == {}


def test_references_a_nested_prefab_brings_into_another_bundle_are_resolved():
    assets = [asset('shared', 'aaaa', PICTURE), asset('shared', 'lost'), asset('game', 'own1', PICTURE)]
    component = dict(sourceId='game:scene#1/components/0', node='game:scene#1', spriteFrame='game:aaaa', materials=['game:own1'],
                     nativeSourceFields=json.dumps(dict(v_icon=dict(assetId='game:lost'), v_note='game:aaaa is text')))
    found = borrowed_references([component], assets, {}, shipped_elsewhere(assets))
    # The asset without a file is still named, so the report can say that the source lacks it.
    assert found == {'game:aaaa': 'shared:aaaa', 'game:lost': 'shared:lost'}


def test_an_unknown_or_already_resolved_reference_stays_as_it_is():
    assets = [asset('game', 'own1', PICTURE), asset('shared', 'aaaa', PICTURE)]
    record = dict(a='game:nowhere', b='game:aaaa')
    assert borrowed_references([record], assets, {'game:aaaa': 'shared:aaaa'}, shipped_elsewhere(assets)) == {}


def test_an_asset_redirected_to_a_bundle_that_does_not_list_it_makes_no_cycle():
    # A downloaded language bundle sends the picture to the main bundle, and the main bundle does not have it.
    redirect = dict(asset('language', 'aaaa'), kind='redirect', redirectTarget='main:aaaa')
    assets = [redirect, asset('main', 'own1', PICTURE)]
    aliases = {'language:aaaa': 'main:aaaa'}
    assert borrowed_references([dict(spriteFrame='main:aaaa')], assets, aliases, shipped_elsewhere(assets)) == {}


def test_authored_fields_name_the_asset_where_it_is_found():
    """The compatibility code looks these IDs up in the project, where only the redirect's target exists."""
    from grea.recovery.targets.unity import follow_assets
    fields = json.dumps(dict(v_icon=dict(assetId='game:aaaa'), v_label='"assetId":"game:aaaa"', v_other=dict(assetId='game:own1')), separators=(',', ':'))
    followed = json.loads(follow_assets(fields, lambda value: {'game:aaaa': 'shared:aaaa'}.get(value, value)))
    assert followed == dict(v_icon=dict(assetId='shared:aaaa'), v_label='"assetId":"game:aaaa"', v_other=dict(assetId='game:own1'))
