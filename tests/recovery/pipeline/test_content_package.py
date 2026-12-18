import json

import pytest

from grea.recovery.pipeline import content_package


def test_enable_pins_yooasset_once_and_references_it_from_the_source_runtime(tmp_path):
    (tmp_path / 'Packages').mkdir()
    (tmp_path / 'Packages/manifest.json').write_text(json.dumps(dict(dependencies={'com.unity.ugui': '2.7.0'})))
    asmdef = tmp_path / 'Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef'
    asmdef.parent.mkdir(parents=True)
    asmdef.write_text(json.dumps(dict(name='GreaRecovery.SourcePackage', references=['Grea.Gameplay.Callbacks'])))
    for _ in range(2):  # idempotent: a second call changes nothing
        content_package.enable(tmp_path)
    manifest = json.loads((tmp_path / 'Packages/manifest.json').read_text())
    assert manifest['dependencies'] == {'com.unity.ugui': '2.7.0', 'com.tuyoogame.yooasset': (
        'https://github.com/tuyoogame/YooAsset.git?path=Assets/YooAsset#3b4cfb36cc2e81b9558ab74d65fee2cf2eac2804')}
    assert json.loads(asmdef.read_text())['references'] == ['Grea.Gameplay.Callbacks', 'YooAsset']
    assert '3b4cfb36cc2e81b9558ab74d65fee2cf2eac2804' in (tmp_path / 'Docs/THIRD-PARTY.md').read_text()
    assert 'BuildContentForActiveTarget' in (tmp_path / 'Docs/RUNTIME-CONTENT.md').read_text()
    # A different YooAsset already pinned by the project is never silently replaced.
    manifest['dependencies']['com.tuyoogame.yooasset'] = '3.0.7'
    (tmp_path / 'Packages/manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='already pins'):
        content_package.enable(tmp_path)


def test_any_resources_folder_under_game_content_is_refused(tmp_path):
    (tmp_path / 'Assets/Game/Content/SourceData/CreatorLoad').mkdir(parents=True)
    (tmp_path / 'Assets/TextMesh Pro/Resources').mkdir(parents=True)  # package-owned, outside Assets/Game
    content_package.assert_no_resources(tmp_path)
    (tmp_path / 'Assets/Game/Scripts/Services/Resources/Runtime').mkdir(parents=True)
    with pytest.raises(ValueError, match='Resources'):
        content_package.assert_no_resources(tmp_path)
    assert content_package.resources_paths(tmp_path)[0] == 'Assets/Game/Scripts/Services/Resources'


def test_creator_runtime_templates_never_load_from_resources():
    from pathlib import Path
    targets = Path(content_package.__file__).parents[1] / 'targets'
    # UnityRecoveryInventory reads a source Unity project's own Resources keys; it is not Creator runtime.
    offenders = [p.name for p in targets.glob('Creator*.cs') if 'Resources.Load' in p.read_text()]
    assert offenders == []


def test_typed_folders_never_name_a_unity_resources_folder():
    from grea.recovery.pipeline.creator_loadable_assets import typed_folder
    folder, suffix = typed_folder('cc.SpriteAtlas', 'miniGameRes', 'Texture/Garden/Resources/Art/AutoAtlas')
    assert folder == 'Assets/Game/Content/Atlases/MiniGameRes/Texture/Garden/SourceResources/Art/' and suffix == '.asset'


def test_player_opens_the_content_package_by_stepping_the_pinned_scheduler():
    from pathlib import Path
    content = (Path(content_package.__file__).parents[1] / 'targets/CreatorContent.cs').read_text()
    player = content[content.index('#else'):]
    # YooAsset 3.0.6 package initialization does not support WaitForCompletion; it would fail every Player start.
    assert 'init.WaitForCompletion' not in player and 'manifest.WaitForCompletion' not in player
    assert all(f'Complete({step},' in player for step in ('init', 'version', 'manifest'))
    assert 'typeof(YooAssets).GetMethod("Update"' in player


def test_runtime_images_are_imported_assets_in_the_content_package():
    from pathlib import Path
    targets = Path(content_package.__file__).parents[1] / 'targets'
    index = (targets / 'CreatorAssetIndex.cs').read_text()
    build = (targets / 'CreatorAssetBuild.cs').read_text()
    loaded = (targets / 'CreatorLoadedAssets.cs').read_text()
    # Frames and textures are the imported Sprite and Texture2D, not raw PNG bytes decoded at runtime.
    assert 'CreatorContent.Load<Sprite>(e.path)' in index and 'CreatorContent.Load<Texture2D>(e.path)' in index
    assert 'ImageConversion.LoadImage' not in index and 'streamingAssetsPath' not in index
    # The whole Images folder is packed; no raw copy goes to StreamingAssets.
    assert '"Images"' in build and 'AddAdditionalPathToStreamingAssets' not in build
    # Imported images are not CPU-readable: custom-shader samplers flip rows on the GPU.
    assert 'GetPixels32' not in loaded and 'Graphics.Blit(image, sampler' in loaded
