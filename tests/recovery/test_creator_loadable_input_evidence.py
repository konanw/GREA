"""Source-to-runtime evidence must not promote candidate assets into native acceptance."""
import json
import plistlib
from pathlib import Path

from grea.recovery.io import sha, write_json
from grea.recovery.assets.creator_atlas import INDEX as NAMED_ATLASES
from grea.recovery.pipeline.creator_loadable_assets import INDEX, ROOT, install, link_input_evidence
from grea.recovery.pipeline.package import convert_package
from recovery.test_cocos38 import fixture38


def test_source_animation_asset_without_component_owner_is_indexed(tmp_path):
    clip = dict(__type__='cc.AnimationClip', _name='Independent',
                curveData={'props': {'x': [{'frame': 0, 'value': 5}]}})
    path = 'Assets/Game/Content/Animations/Independent.anim'
    native = tmp_path/path
    native.parent.mkdir(parents=True)
    native.write_bytes(b'candidate clip')
    write_json(tmp_path/'Assets/Game/Editor/Conversion/import-plan.json',
               {'animations': [dict(id='main:clip@source-asset', sourceClipId='main:clip',
                                    root=None, path=path, convertible=True, assetOnly=True)]})
    source={'assets': [dict(sourceId='main:clip', bundle='main', key='clip', kind='cc.AnimationClip',
                            document={'root': 0, 'instances': [clip]})]}
    install(tmp_path, source, [], tmp_path/'spool', {})
    entry,=json.loads((tmp_path/ROOT/INDEX).read_bytes())['entries']
    assert (entry['uuid'],entry['storage'],entry['path'])==('clip','native',path)


def test_runtime_input_evidence_validates_identity_redirects_and_geometry(tmp_path):
    root=tmp_path/'project';base=root/ROOT;base.mkdir(parents=True)
    texture=b'candidate texture';texture_path='Assets/Game/Content/Images/test.png'
    (root/texture_path).parent.mkdir(parents=True);(root/texture_path).write_bytes(texture)
    buffer=b'buffer bytes';buffer_path='Assets/Game/Content/Data/Main/buffer.bytes'
    (root/buffer_path).parent.mkdir(parents=True);(root/buffer_path).write_bytes(buffer)
    animation=b'source animation';animation_chunk=b'source animation chunk';animation_path='Assets/Game/Content/Animations/test.creatorclip'
    (root/animation_path).parent.mkdir(parents=True)
    write_json(root/animation_path,{'id':'main:anim','sourceDocumentSha256':sha(animation),'sourceSha256':sha(animation_chunk),'convertible':True})
    atlas=plistlib.dumps({'frames':{'hero.jpg':{'spriteSize':'{4,6}','spriteOffset':'{1,-2}',
                                               'spriteSourceSize':'{8,10}','textureRotated':False}}})
    atlas_path='Assets/Game/Content/Atlases/Main/hero.asset'
    write_json(root/NAMED_ATLASES,{'schemaVersion':1,'atlases':[{'sourceId':'main:atlas','bundle':'main','key':'hero','path':atlas_path,
        'frames':[{'name':'hero','path':'Assets/Game/Content/Images/hero.png','sourceUuid':'frame'}]}]})
    write_json(base/INDEX,{'entries':[
        {'bundle':'main','uuid':'buffer','kind':'cc.BufferAsset','storage':'buffer','path':buffer_path},
        {'bundle':'main','uuid':'anim','kind':'cc.AnimationClip','storage':'native','path':animation_path},
        {'bundle':'main','uuid':'atlas','kind':'cc.SpriteAtlas','storage':'atlas','path':atlas_path},
        {'bundle':'other','uuid':'real','kind':'cc.SpriteFrame','storage':'sprite','size':[4,6],'offset':[1,-2],'original':[8,10]},
    ],'redirects':[{'source':'main:frame','target':'other:real'}]})
    texture_source=b'encoded source';bad_atlas=plistlib.dumps({'frames':{'hero.jpg':{
        'spriteSize':'{4,6}','spriteOffset':'{9,-2}','spriteSourceSize':'{8,10}'}}})
    records=[{'path':'image.astc','inputRoot':'source','localPath':'image.astc','sha256':sha(texture_source),'suffix':'.astc','disposition':'unconverted'},
             {'path':'source/buffer.bin','sha256':sha(buffer),'suffix':'.bin','disposition':'unconverted'},
             {'path':'source/animation.bin','sha256':sha(animation),'suffix':'.bin','disposition':'unconverted'},
             {'path':'source/chunk.bin','sha256':sha(animation_chunk),'suffix':'.bin','disposition':'unconverted'},
             {'path':'source/atlas.plist','sha256':sha(atlas),'suffix':'.plist','disposition':'unconverted'},
             {'path':'source/bad.plist','sha256':sha(bad_atlas),'suffix':'.plist','disposition':'unconverted'}]
    assets=[{'sourceId':'main:buffer','sourceFiles':['source/buffer.bin']},
            {'sourceId':'main:anim','sourceFiles':['source/animation.bin','source/chunk.bin']},
            {'sourceId':'main:atlas','sourceFiles':['source/atlas.plist','source/bad.plist']}]
    catalog={'textures':[{'sourceId':'main:img','sourcePath':'source/image.astc','sourceSha256':sha(texture_source),
                          'path':texture_path,'sha256':sha(texture)}]}
    originals={sha(atlas):atlas,sha(bad_atlas):bad_atlas}
    summary=link_input_evidence(root,records,assets,catalog,originals.__getitem__)
    assert summary=={'sourceInputsMatched':5,'sourceInputsByKind':{'animation':2,'atlas':1,'buffer':1,'texture':1},
                    'sourceInputsByDisposition':{'unconverted':5},'nativeValidation':'not_run'}
    assert all(r['disposition']=='unconverted' for r in records)
    for record,kind in zip(records[:5],('texture','buffer','animation','animation','atlas')):
        link,=record['runtimeCandidateRepresentations']
        assert link['kind']==kind and link['sha256']==sha((root/link['path']).read_bytes())
        assert link['nativeValidation']=='not_run'
    assert records[3]['runtimeCandidateRepresentations'][0]['match']=='source_payload_sha256'
    atlas_link=records[4]['runtimeCandidateRepresentations'][0]
    assert atlas_link['frames']==1 and atlas_link['match']=='frame_names_sizes_offsets_only'
    assert set(atlas_link['notCompared'])=={'textureRect','textureRotated','pixels'}
    assert 'runtimeCandidateRepresentations' not in records[5]
    assert records[0]['runtimeCandidateRepresentations'][0]['sourcePath']=='source/image.astc'

    # The source alias alone cannot validate a modified or unpinned candidate.
    probe={k:v for k,v in records[0].items() if k!='runtimeCandidateRepresentations'}
    (root/texture_path).write_bytes(b'tampered')
    assert link_input_evidence(root,[probe],assets,catalog,originals.__getitem__)['sourceInputsMatched']==0
    (root/texture_path).write_bytes(texture)
    catalog['textures'][0].pop('sha256')
    assert link_input_evidence(root,[probe],assets,catalog,originals.__getitem__)['sourceInputsMatched']==0


def test_package_publishes_runtime_input_evidence_with_candidate_coverage(tmp_path):
    source=tmp_path/'source';config=fixture38(source);settings=json.loads(config.read_text())
    settings['engineVersion']='3.4.1';settings['hasPreloadScript']=False;write_json(config,settings)
    write_json(source/'settings.test.json',{'CocosEngine':'3.4.1'})
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    result=convert_package(source,'unity6',tmp_path/'out',offline=True)
    project=tmp_path/'out/UnityProject';ledger=json.loads((project/'Analysis/Ledger/resource-ledger.json').read_bytes())
    manifest=json.loads((project/'manifest.json').read_bytes())
    evidence=ledger['coverage']['resourceCatalog']['runtimeInputEvidence']
    assert evidence['sourceInputsMatched']>0 and evidence['nativeValidation']=='not_run'
    assert evidence==result['projects'][0]['coverage']['resourceCatalog']['runtimeInputEvidence']
    assert evidence==manifest['coverage']['resourceCatalog']['runtimeInputEvidence']
    assert sum('runtimeCandidateRepresentations' in row for row in ledger['files'])==evidence['sourceInputsMatched']


def test_spine_binary_link_requires_exact_candidate_bytes_and_safe_descriptor(tmp_path):
    root=tmp_path/'project';base=root/ROOT;base.mkdir(parents=True)
    binary=b'original skeleton bytes';skeleton='Assets/Spine/hero.skel.bytes';descriptor='Assets/Spine/hero.creatorspine'
    (root/skeleton).parent.mkdir(parents=True);(root/skeleton).write_bytes(binary)
    write_json(root/descriptor,{'skeleton':skeleton,'atlas':'Assets/Spine/hero.atlas.txt','pages':[]})
    write_json(base/INDEX,{'entries':[{'bundle':'main','uuid':'hero','kind':'sp.SkeletonData',
                                             'storage':'native','path':descriptor}],'redirects':[]})
    assets=[{'sourceId':'main:hero','sourceFiles':['source/hero.bin']}]
    def record():
        return {'path':'source/hero.bin','sha256':sha(binary),'suffix':'.bin','disposition':'unconverted'}
    row=record();result=link_input_evidence(root,[row],assets,None,{}.__getitem__)
    assert result['sourceInputsByKind']=={'spine_skeleton':1}
    link,=row['runtimeCandidateRepresentations']
    assert link['path']==skeleton and link['sha256']==sha(binary) and link['match']=='identical_bytes'
    assert link['descriptor']['path']==descriptor and link['descriptor']['sha256']==sha((root/descriptor).read_bytes())
    assert link['nativeValidation']=='not_run' and row['disposition']=='unconverted'
    assert set(link['notCompared'])=={'atlas','texture_pages','native_import','playback'}

    (root/skeleton).write_bytes(b'altered skeleton')
    assert link_input_evidence(root,[record()],assets,None,{}.__getitem__)['sourceInputsMatched']==0
    write_json(root/descriptor,{'skeleton':'../outside.skel.bytes'})
    assert link_input_evidence(root,[record()],assets,None,{}.__getitem__)['sourceInputsMatched']==0
