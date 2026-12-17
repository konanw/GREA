import hashlib
import plistlib

import pytest

from grea.recovery import io
from grea.recovery.assets.creator_atlas import INDEX, READBACK, project, verify_readback
from grea.recovery.pipeline.package import convert_package
from .fixtures import FRAME as FIXTURE_FRAME, normal
from .test_cocos34 import fixture34


FRAME = '01010101-0101-4101-8101-010101010101@abcde'


def atlas_input(root, name='normal'):
    file=root/'icons.test.plist'
    raw=plistlib.dumps({'frames':{'normal.png':{}},'metadata':{'format':3}}); file.write_bytes(raw)
    sid='menu:'+FRAME
    manifest=dict(inputs=[dict(bundle='menu',path=file.name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))],
                  sourceRoots={'menu':str(root)},assets=[dict(sourceId='menu:icons',bundle='menu',key='icons',kind='cc.SpriteAtlas',
                  logicalPath='ui/icons',native=file.name,document=dict(root=0,instances=[{'__type__':'cc.SpriteAtlas','data':{'spriteFrames':[name,FRAME]}}])),
                  dict(kind='redirect',sourceId=sid,redirectTarget='shared:'+FRAME)])
    return manifest, [dict(id='shared:'+FRAME, path='Assets/Game/Content/Images/Icon.png')], {sid:'shared:'+FRAME}


def test_verified_atlas_links_lookup_name_and_cross_bundle_sprite(tmp_path):
    manifest,textures,aliases=atlas_input(tmp_path.resolve())
    out=project(manifest,textures,aliases)
    assert not out['gaps']
    atlas,=out['atlases']; assert atlas['key']=='ui/icons'
    assert atlas['frames']==[dict(name='normal',sourceId='menu:'+FRAME,targetSourceId='shared:'+FRAME,path=textures[0]['path'])]
    assert atlas['plistSha256']==manifest['inputs'][0]['sha256']


def test_missing_frame_and_changed_catalog_are_distinguishable(tmp_path):
    manifest,textures,aliases=atlas_input(tmp_path.resolve())
    assert not project(manifest,[],aliases)['atlases']
    manifest['assets'][0]['document']['instances'][0]['data']['spriteFrames'][0]='different'
    assert 'names differ' in project(manifest,textures,aliases)['gaps'][0]['reason']
    (tmp_path/'icons.test.plist').write_bytes(b'changed')
    with pytest.raises(ValueError,match='bytes changed'):
        project(manifest,textures,aliases)


def published_atlas_fixture(root):
    config = fixture34(root)
    spec = io.load(config.read_bytes())
    atlas_id = '00000000-0000-4000-8000-000000000084'
    index = len(spec['uuids'])
    spec['uuids'].append(atlas_id)
    spec['paths'][str(index)] = ['ui/tiles', len(spec['types'])]
    spec['types'].append('cc.SpriteAtlas')
    spec['versions']['import'] += [index, 'a']
    spec['versions']['native'] += [index, 'b']
    io.write_json(config, spec)
    io.write_json(root / 'import/00' / (atlas_id + '.a.json'), normal([
        {'__type__': 'cc.SpriteAtlas', '_native': '.plist',
         'data': {'name': 'tiles', 'spriteFrames': ['sample-tile', FIXTURE_FRAME + '@f9941']}}
    ]))
    (root / 'native/00' / (atlas_id + '.b.plist')).write_bytes(plistlib.dumps({
        'frames': {'sample-tile.png': {}}, 'metadata': {'format': 3}
    }))
    return root


def test_package_export_pins_atlas_import_and_readback(tmp_path):
    root = tmp_path.resolve()
    result = convert_package(published_atlas_fixture(root / 'source'), 'unity6', root / 'candidate')
    assert result['structuredRecovery']['status'] != 'failed', result
    project_root = root / 'candidate/UnityProject'
    manifest = io.stage_manifest(project_root)
    pin = manifest['namedSpriteAtlases']
    raw = (project_root / INDEX).read_bytes()
    assert pin == {'path': INDEX, 'sha256': io.sha(raw), 'atlases': 1, 'frames': 1}
    member, = io.load(raw)['atlases'][0]['frames']
    assert member['name'] == 'sample-tile'
    assert (project_root / member['path']).is_file()
    assert verify_readback(project_root, pin)[0]['code'] == 'NAMED_SPRITE_ATLAS_READBACK_MISSING'
    io.write_json(project_root / READBACK, dict(manifestSha256=pin['sha256'], atlases=1, frames=0))
    assert verify_readback(project_root, pin)
    io.write_json(project_root / READBACK, dict(manifestSha256=pin['sha256'], atlases=1, frames=1))
    assert not verify_readback(project_root, pin)
    (project_root / INDEX).write_bytes(b'{}')
    assert verify_readback(project_root, pin)


def test_named_atlas_type_is_installed_in_the_source_package_assembly(tmp_path):
    # CreatorLoadedAssets (GreaRecovery.SourcePackage asmdef) reads this type; an asmdef cannot see Assembly-CSharp.
    from grea.recovery.assets.creator_atlas import install
    install(tmp_path, dict(atlases=[dict(path='Assets/Game/Content/Atlases/A.asset', frames=[])], gaps=[]))
    assert (tmp_path / 'Assets/Game/Scripts/SourcePackage/Unity/CreatorNamedSpriteAtlas.cs').is_file()
    assert not (tmp_path / 'Assets/Game/Scripts/Conversion/CreatorNamedSpriteAtlas.cs').exists()


def test_package_atlas_rows_replace_compiled_rows_for_the_same_source(tmp_path):
    # Two rows for one source would give the native importer the same atlas GUID twice.
    from grea.recovery import io
    from grea.recovery.assets.creator_atlas import install, install_package
    compiled = dict(sourceId='b:atlas', bundle='b', key='k', path='Assets/Game/Content/NamedSpriteAtlases/x.asset', frames=[])
    install(tmp_path, dict(atlases=[compiled, dict(compiled, sourceId='b:other', path='Assets/Game/Content/NamedSpriteAtlases/y.asset')], gaps=[]))
    package = dict(sourceId='b:atlas', bundle='b', key='k', path='Assets/Game/Content/Atlases/B/k.asset', frames=[])
    install_package(tmp_path, [package])
    rows = io.load(io.read(tmp_path / INDEX))['atlases']
    assert [r['sourceId'] for r in rows] == ['b:atlas', 'b:other']
    assert rows[0]['path'] == package['path']


def test_expectation_follows_the_index_after_the_package_merge(tmp_path):
    # The manifest pins the index the importer reads; the package merge rewrites it after the Unity plan.
    from grea.recovery import io
    from grea.recovery.assets.creator_atlas import expectation, install, install_package
    frame = dict(name='f', sprite='s')
    planned = install(tmp_path, dict(atlases=[dict(sourceId='b:a', bundle='b', key='k', path='Assets/x.asset', frames=[frame])], gaps=[]))
    install_package(tmp_path, [dict(sourceId='b:a', bundle='b', key='k', path='Assets/Game/Content/Atlases/B/k.asset', frames=[frame])])
    pinned = expectation(tmp_path, planned)
    assert pinned['sha256'] == io.sha(io.read(tmp_path / INDEX)) != planned['sha256']
    assert (pinned['path'], pinned['atlases'], pinned['frames']) == (planned['path'], 1, 1)
