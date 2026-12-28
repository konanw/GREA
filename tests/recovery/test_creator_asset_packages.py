from base64 import b64decode, b64encode
import json
import subprocess

import pytest

from grea.recovery.io import sha
from grea.recovery.pipeline import creator_asset_packages, creator_loadable_assets


@pytest.mark.parametrize('root_is_tree', [True, False])
def test_buffer_asset_uses_inspected_root_and_exact_native_bytes(tmp_path, root_is_tree):
    project = tmp_path/'UnityProject'
    (project/'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    spool = tmp_path/'InputCache'
    spool.mkdir()
    source_root = tmp_path/'InputTree' if root_is_tree else tmp_path/'InputTree/cdn/remote/ui'
    native = 'cdn/remote/ui/native/01/data.bin' if root_is_tree else 'native/01/data.bin'
    actual, decoy = b'actual\x00buffer', b'unrelated file with a matching relative path'
    for data in (actual, decoy):
        (spool/sha(data)).write_bytes(data)
    rows = [dict(inputRoot='cdn', localPath='remote/ui/native/01/data.bin',
                 path='cdn/remote/ui/native/01/data.bin', sha256=sha(actual)),
            dict(inputRoot='native', localPath='01/data.bin', path='native/01/data.bin', sha256=sha(decoy))]
    source = dict(bundle='ui', sourceRoots={'ui': str(source_root)}, conversionBaseline='3.8', assets=[
        dict(kind='cc.BufferAsset', sourceId='ui:buffer', bundle='ui', key='buffer', native=native),
        dict(kind='cc.BufferAsset', sourceId='ui:missing', bundle='ui', key='missing', native='native/missing.bin'),
    ])

    report = creator_loadable_assets.install(project, source, rows, spool, [])
    entry, = json.loads((project/report['index']).read_bytes())['entries']
    # Binary data is a native file in its type folder, named after the source; no hashed payload copy.
    assert (entry['uuid'], entry['storage']) == ('buffer', 'buffer') and 'resource' not in entry
    assert entry['path'] == 'Assets/Game/Content/Data/UI/buffer.bytes'
    assert (project/entry['path']).read_bytes() == actual
    assert report['pending'] == {'cc.BufferAsset': 1}

    (spool/sha(actual)).write_bytes(b'tampered')
    with pytest.raises(ValueError, match='Creator source buffer changed'):
        creator_loadable_assets.install(project, source, rows, spool, [])


@pytest.mark.parametrize('baseline', ['2.4', '3.8'])
def test_bundle_sprite_uses_primary_frame_when_untrimmed_variant_shares_source_id(tmp_path, baseline):
    source_id = 'ui:icon'
    primary = 'Assets/Game/Content/Images/Icon.png'
    untrimmed = 'Assets/Game/Content/Images/Icon_untrimmed.png'
    frame = dict(id=source_id, path=primary, size=[12, 18], offset=[2, -1], originalSize=[20, 24], border=[1, 2, 3, 4])

    def write(path, content):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    for path in (primary, untrimmed):
        write(path, 'sprite payload')
    (tmp_path / 'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    write('Assets/Game/Editor/Conversion/import-plan.json', json.dumps(dict(textures=[
        frame, dict(id=source_id + '@original', path=untrimmed),
    ])))
    write('Analysis/Mappings/resource-paths.json', json.dumps(dict(assets=[
        dict(sourceId=sid, type='sprite', path=path)
        for sid in (source_id, 'ui:ambiguous') for path in (untrimmed, primary)
    ])))
    source = dict(conversionBaseline=baseline, assets=[
        dict(kind='cc.SpriteFrame', sourceId='ui:' + key, bundle='ui', key=key,
             logicalPath='sprites/ink_wash/original_' + key)
        for key in ('icon', 'ambiguous')
    ])

    report = creator_loadable_assets.install(tmp_path, source, [], tmp_path, [])
    entries = json.loads((tmp_path / report['index']).read_bytes())['entries']

    assert len(entries) == 1
    assert entries[0]['uuid'] == 'icon'
    assert entries[0]['path'] == primary
    assert entries[0]['logicalPath'] == 'sprites/ink_wash/original_icon'
    assert entries[0]['storage'] == 'sprite'
    assert entries[0]['size'] == frame['size']
    assert entries[0]['original'] == frame['originalSize']
    assert entries[0]['offset'] == frame['offset']
    assert entries[0]['border'] == frame['border']
    assert report['pending'] == {'cc.SpriteFrame': 1}
    assert not (tmp_path/'Assets/Game/Scripts/SourcePackage/Unity/CreatorGraphImage.cs').exists()


def test_creator34_atlas_uses_ordered_source_members_and_blocks_missing_frames(tmp_path):
    (tmp_path/'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    frames=['00000000-0000-0000-0000-000000000010@a1234','00000000-0000-0000-0000-000000000011@b1234']
    missing='00000000-0000-0000-0000-000000000012@c1234'
    def compressed(value):
        base,suffix=value.split('@');raw=bytes.fromhex(base.replace('-',''))
        return raw[:1].hex()+b64encode(raw[1:]).decode()+'@'+suffix
    def asset(kind, key, body=None):
        row=dict(kind=kind,sourceId='ui:'+key,bundle='ui',key=key)
        if body is not None:row['document']=dict(root=0,instances=[body])
        return row
    source=dict(sourceProfile='cocos-3.4.1-bundle',conversionBaseline='3.8',assets=[
        asset('cc.SpriteAtlas','atlas',{'data':{'name':'actual-name','spriteFrames':['zeta',compressed(frames[0]),'2',compressed(frames[1]),'alpha',compressed(frames[0])]}}),
        asset('cc.SpriteAtlas','missing',{'data':{'spriteFrames':['lost',compressed(missing)]}}),
        asset('cc.SpriteAtlas','invalid',{'data':{'spriteFrames':['dangling']}}),
        *[asset('cc.SpriteFrame',identity) for identity in frames],
    ])
    mappings=[];textures=[]
    for i,identity in enumerate(frames):
        path='Assets/Game/Images/frame'+str(i)+'.png';target=tmp_path/path
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b'frame')
        mappings.append(dict(sourceId='ui:'+identity,type='sprite',path=path))
        textures.append(dict(id='ui:'+identity,path=path,size=[1,1],offset=[0,0],originalSize=[1,1],border=[0]*4))
    for path,body in [('Analysis/Mappings/resource-paths.json',{'assets':mappings}),
                      ('Assets/Game/Editor/Conversion/import-plan.json',{'textures':textures})]:
        target=tmp_path/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(body))
    report=creator_loadable_assets.install(tmp_path,source,[],tmp_path,[])
    entries={item['uuid']:item for item in json.loads((tmp_path/report['index']).read_text())['entries']}
    atlas=entries['atlas'];assert atlas['name']=='actual-name' and atlas['deps']==frames
    # A native atlas asset the full import saves with the frames' Sprites; no name-to-UUID table is written.
    assert atlas['path'].startswith('Assets/Game/Content/Atlases/') and atlas['path'].endswith('.asset')
    assert not (tmp_path/atlas['path']).exists() and not list((tmp_path/'Assets/Game/Content/Atlases').rglob('*.json'))
    row,=json.loads((tmp_path/'Assets/Game/Editor/Conversion/named-sprite-atlases.json').read_text())['atlases']
    assert row['path']==atlas['path'] and row['sourceId']=='ui:atlas'
    assert [(f['name'],f['sourceUuid'],f['path']) for f in row['frames']]==[
        ('zeta',frames[0],'Assets/Game/Images/frame0.png'),('2',frames[1],'Assets/Game/Images/frame1.png'),
        ('alpha',frames[0],'Assets/Game/Images/frame0.png')]
    assert (tmp_path/'Assets/Game/Editor/Conversion/UnityNamedSpriteAtlasImporter.cs').is_file()
    assert (tmp_path/'Assets/Game/Scripts/SourcePackage/Unity/CreatorNamedSpriteAtlas.cs').is_file()
    assert 'missing' not in entries and 'invalid' not in entries
    assert report['pending']['cc.SpriteAtlas']==2
    assert report['pendingAtlasFrames34']['ui:missing']['missing']==[{'name':'lost','uuid':missing}]
    assert 'invalid Creator 3.4 atlas frame table' in report['pendingAtlasFrames34']['ui:invalid']['reason']


def test_creator34_texture_follows_source_image_and_keeps_supported_sampler(tmp_path):
    (tmp_path/'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    image='00000000-0000-0000-0000-000000000020'
    def texture(identity,sampler):
        return dict(kind='cc.Texture2D',sourceId='ui:'+identity,bundle='ui',key=identity,
                    document=dict(root=0,instances=[{'data':{'base':sampler,'mipmaps':[image]}}]))
    target=tmp_path/'Assets/Game/Images/image.png';target.parent.mkdir(parents=True);target.write_bytes(b'image')
    mapping=tmp_path/'Analysis/Mappings/resource-paths.json';mapping.parent.mkdir(parents=True)
    mapping.write_text(json.dumps({'assets':[dict(sourceId='ui:'+image,type='texture',path=target.relative_to(tmp_path).as_posix())]}))
    source=dict(sourceProfile='cocos-3.4.1-bundle',conversionBaseline='3.8',assets=[
        texture('first','2,2,2,2,0,0'),texture('second','2,2,0,0,0,0'),texture('unsupported','1,2,2,2,0,0')])
    report=creator_loadable_assets.install(tmp_path,source,[],tmp_path,[])
    entries={item['uuid']:item for item in json.loads((tmp_path/report['index']).read_text())['entries']}
    assert entries['first']['path']==entries['second']['path']==target.relative_to(tmp_path).as_posix()
    assert entries['first']['sampler']==[2,2,2,2,0,0] and entries['second']['sampler']==[2,2,0,0,0,0]
    assert entries['first']['imageId']==image
    assert 'unsupported' not in entries
    assert 'unsupported Creator 3.4 texture sampler' in report['pendingTextures34']['ui:unsupported']


def test_native_payload_request_is_declared_for_creator24():
    method = 'cc.assetManager.postLoadNative'
    assert method in creator_asset_packages.bindings('24')
    assert method not in creator_asset_packages.bindings('38')


def test_creator3_flat_settings_preserve_remote_bundle_identity(tmp_path, monkeypatch):
    settings = dict(CocosEngine='3.4.1', bundleVers={'main':'v1'}, remoteBundles=['main'],
                    server='https://assets.example.org/release/', subpackages=[], hasResourcesBundle=True)
    config = dict(name='main', hasPreloadScript=False, uuids=[], paths={}, types=[], deps=[])
    settings_raw=json.dumps(settings).encode()
    config_raw=json.dumps(config).encode()
    rows=[dict(path='app/src/settings.json',localPath='src/settings.test.json',suffix='.json',
               category='Other',sha256=sha(settings_raw)),
          dict(path='cdn/main/config.v1.json',localPath='main/config.v1.json',suffix='.json',
               category='Bundle',sha256=sha(config_raw))]
    for data in (settings_raw,config_raw):
        (tmp_path/sha(data)).write_bytes(data)
    monkeypatch.setattr(creator_asset_packages,'compile_unit',lambda *args,**kwargs:({},''))
    output,_,receipt=creator_asset_packages.install('38',{},rows,tmp_path,
        [dict(ledgerPath=rows[1]['path'],data=config)])
    catalog=json.loads(output[creator_asset_packages.SETTINGS])
    assert catalog['configs']['main']['resource']=='main' and creator_asset_packages.RESOURCE+'main.json' in output
    assert catalog['versions']=={'main':'v1'}
    assert catalog['preload']==[] and receipt['preloaded']==[]
    assert catalog['configs']['main']['base']=='https://assets.example.org/release/remote/main/'
    assert catalog['configs']['main']['version']=='v1'
    assert catalog['configs']['main']['script']==''


def test_creator3_builtin_preload_without_assets_settings_is_retained(tmp_path):
    data=json.dumps(dict(CocosEngine='3.8.7',engine={'builtinAssets':[]})).encode()
    digest=sha(data)
    (tmp_path/digest).write_bytes(data)
    row=dict(path='settings.test.json',localPath='settings.test.json',sha256=digest)
    _,roots,_=creator_asset_packages.bundle_settings('38',[row],tmp_path,None)
    assert roots==['internal']


def test_creator24_retains_source_curves_for_clips_with_multiple_native_paths(tmp_path):
    source_id = 'ui:damage'
    curves = {'paths': {'Label': {'props': {'opacity': [{'frame': 0, 'value': 0}, {'frame': 0.5, 'value': 255}]}}}}
    (tmp_path / 'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    mappings = tmp_path / 'Analysis/Mappings/resource-paths.json'
    mappings.parent.mkdir(parents=True)
    mappings.write_text(json.dumps({'assets': [
        {'sourceId': source_id, 'type': 'animation', 'path': f'Assets/{name}.anim'}
        for name in ('DamageLeft', 'DamageRight')
    ]}))
    clip = {'__type__': 'cc.AnimationClip', '_name': 'Damage', 'curveData': curves}
    source = {'conversionBaseline': '2.4', 'assets': [{
        'kind': 'cc.AnimationClip', 'sourceId': source_id, 'bundle': 'ui', 'key': 'damage',
        'document': {'root': 1, 'instances': [{}, clip]},
    }]}

    report = creator_loadable_assets.install(tmp_path, source, [], tmp_path, [])

    assert json.loads((tmp_path / report['index']).read_bytes())['entries'] == []
    recorded = report['animationCurveArchive']
    # The curves are a data asset of the content package (loaded on every platform), not a StreamingAssets file.
    assert recorded['path'] == 'Assets/Game/Content/Config/ResourcePackages/AnimationCurves.json'
    assert not (tmp_path / 'Assets/StreamingAssets').exists()
    data = (tmp_path / recorded['path']).read_bytes()
    assert (recorded['count'], recorded['sha256']) == (1, sha(data))
    [clip] = json.loads(data)['clips']
    assert (clip['sourceId'], json.loads(clip['source'])) == (source_id, curves)
    [track] = clip['tracks']
    assert (track['path'], track['component'], track['property']) == ('Label', '', 'opacity')
    assert [(k['frame'], k['kind'], k['numbers']) for k in track['keyframes']] == [(0, 'number', [0]), (0.5, 'number', [255])]


def test_creator24_curve_keyframes_keep_every_value_shape():
    frames = [{'frame': 0, 'value': True}, {'frame': 0, 'value': [1, 2, 3], 'curve': 'quadIn'},
              {'frame': 0, 'value': {'__value_type__': 1, 'values': [1, 1, 1]}, 'curve': [0.1, 0.2, 0.3, 0.4]},
              {'frame': 0, 'value': {'__uuid__': 'abc'}}, {'frame': 0, 'value': None, 'motionPath': [[1, 2]]},
              {'frame': 1, 'value': {'r': 1}}]
    data = {'props': {'opacity': frames[:1]}, 'comps': {'cc.Sprite': {'spriteFrame': frames[3:5]}},
            'paths': {'Icon': {'props': {'position': frames[1:3], 'color': frames[5:]}}}}
    [clip] = creator_loadable_assets.curve_document({'ui:clip': data})['clips']
    tracks = {(t['path'], t['component'], t['property']): t['keyframes'] for t in clip['tracks']}
    assert tracks[('', '', 'opacity')][0]['kind'] == 'bool'
    asset, empty = tracks[('', 'cc.Sprite', 'spriteFrame')]
    assert (asset['kind'], asset['uuid'], empty['kind'], empty['motionPath']) == ('asset', 'abc', 'null', '[[1,2]]')
    array, vector = tracks[('Icon', '', 'position')]
    assert (array['kind'], array['numbers'], array['easing'], array['hasCurve']) == ('array', [1, 2, 3], 'quadIn', True)
    assert (vector['kind'], vector['valueType'], vector['bezier']) == ('vector', 1, [0.1, 0.2, 0.3, 0.4])
    assert tracks[('Icon', '', 'color')][0] == dict(tracks[('Icon', '', 'color')][0], kind='json', json='{"r":1}', hasCurve=False)
    assert json.loads(clip['source']) == data


def test_sync_prefabs_include_template_motion_with_instance_targets():
    from grea.recovery.pipeline.creator_asset_graphs import index_playback_motions

    def origin(template, instance):
        return {'templateSourceId': template, 'instanceSourceId': instance}

    pulse = {'id': 'ui:pulse@ui:template#animation', 'root': 'ui:template#root',
             'path': 'Assets/Pulse.anim', 'convertible': True,
             'tracks': [{'node': 'ui:template#icon', 'path': 'Icon', 'nativeProperty': 'm_Alpha'}]}
    plan = {'animations': [pulse], 'syncPrefabBindings': [
        {'origins': [origin('ui:template#root', 'ui:first#root'), origin('ui:template#icon', 'ui:first#icon')],
         'componentOrigins': [origin('ui:template#animation', 'ui:first#animation')]},
        {'origins': [origin('ui:first#root', 'ui:second#root'), origin('ui:first#icon', 'ui:second#icon')],
         'componentOrigins': [origin('ui:first#animation', 'ui:second#animation')]},
    ]}

    indexed = index_playback_motions(plan)
    assert indexed['ui:template#animation'] == [pulse]
    for owner in ('ui:first', 'ui:second'):
        [motion] = indexed[owner + '#animation']
        assert motion['id'] == 'ui:pulse@' + owner + '#animation'
        assert motion['root'] == owner + '#root'
        assert motion['path'] == 'Assets/Pulse.anim'
        assert motion['tracks'] == [{'node': owner + '#icon', 'path': 'Icon', 'nativeProperty': 'm_Alpha'}]


def test_render_target_and_sprite_frame_bindings_match_their_lts_api():
    legacy = creator_asset_packages.bindings('24')
    modern = creator_asset_packages.bindings('38')
    shared = {'cc.RenderTexture', 'cc.SpriteFrame', 'cc.RenderTexture.prototype.readPixels'}
    assert shared <= legacy & modern
    for member in ('cc.RenderTexture.prototype.initWithSize', 'cc.RenderTexture.DepthStencilFormat.RB_FMT_S8',
                   'cc.SpriteFrame.prototype.getTexture', 'cc.SpriteFrame.prototype.setFlipY'):
        assert member in legacy - modern
    for member in ('cc.TextureBase', 'cc.RenderTexture.prototype.initialize', 'cc.RenderTexture.prototype.resize',
                   'cc.RenderTexture.prototype.window', 'cc.SpriteFrame.prototype.texture', 'cc.SpriteFrame.prototype.flipUVY'):
        assert member in modern - legacy


def test_effect_constructor_state_is_reported_only_for_an_installed_provider():
    from grea.recovery.pipeline.creator_api_families import class_contracts

    for version, field in (('2.4', 'properties'), ('3.8', 'combinations')):
        native = creator_asset_packages.bindings(version.replace('.', ''))
        contract = class_contracts(version, native)['cc.EffectAsset']
        assert contract['constructor'] == 'CreatorAssetPackages'
        assert field in contract['instanceState']
        assert 'cc.EffectAsset' not in class_contracts(version, set())


def test_creator_lts_bundle_cache_and_registered_dispatch(tmp_path):
    script = tmp_path/'exercise.cjs'
    script.write_text("""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const root=process.argv[2], modules={}, queue=[];
const sandbox={define:(key,fn)=>{const m={};fn(null,m);modules[key]=m.exports;},require:()=>{},
               setTimeout:fn=>queue.push(fn)};
for(const file of ['CreatorAssetManager','Creator24AssetManager','Creator38AssetManager']){
    vm.runInNewContext(fs.readFileSync(root+'/'+file+'.js','utf8'),sandbox);
}
function drain(){while(queue.length)queue.shift()();}
for(const baseline of ['24','38']){
    const cc={},manager={},down={},types={},runs=[];
    const meta={name:'main',deps:[],uuids:['item','scene'],paths:{0:['icons/frame',0,1]},types:['cc.SpriteFrame'],
                scenes:{['db://assets/home.'+(baseline==='24'?'fire':'scene')]:1}};
    const manifest={preload:['main'],configs:{main:{resource:'one',base:'assets/main/',script:'entry',version:'v'}},
                    startup:'entry',versions:{main:'v'},images:{'icons/one.png':'captured-png'}};
    const sprite=function Sprite(){};
    function decode(image,url,digest){
        if(digest!=='captured-png')throw new Error('uncaptured image');
        image.width=image.naturalWidth=32;image.height=image.naturalHeight=16;
    }
    modules['grea/creator-assets'](cc,manager,down,types,modules['grea/creator'+baseline+'/assets'],manifest,
        key=>{assert.equal(key,'one');return JSON.stringify(meta);},name=>sprite,id=>{runs.push(id);},decode);
    if(baseline==='38'){
        cc.assetManager=manager;cc.AssetManager=types;manager.downloader=down;
        modules['grea/creator38/assets'].linkServices(cc);
        assert.equal(types.Downloader.instance,down);assert.ok(down instanceof types.Downloader);
        assert.equal(types.Downloader.prototype.register,down.register);assert.equal(types.Parser.instance,manager.parser);
    }
    const main=manager.main;
    assert.equal(manager.getBundle('main'),main);
    assert.equal(manager.getBundle('missing'),baseline==='24'?undefined:null);
    assert.equal(main.getInfoWithPath('./icons/frame',sprite),main.getAssetInfo('item'));
    assert.equal(main.getSceneInfo('home'),main.getAssetInfo('scene'));
    manager.removeBundle(main);assert.equal(manager.bundles.has('main'),false);
    let reloaded;
    manager.loadBundle('main',{maxRetryCount:0},(err,b)=>{assert.equal(err,null);reloaded=b;});
    assert.equal(reloaded,undefined);drain();assert.equal(reloaded,manager.main);assert.notEqual(reloaded,main);
    assert.deepEqual(runs,['entry']);
    let calls=0,resolve;const values=[];
    const cache=new types.Cache();
    cache.add('__proto__',false);cache.add('zero',0);cache.add('zero','');assert.equal(cache.count,2);
    assert.equal(cache.remove('zero'),'');assert.equal(cache.find(v=>v===false),false);
    down.register('.test',()=>assert.fail('overwritten handler'));
    down.register({'.test':(url,opts,cb)=>{calls++;assert.equal(url,'local');resolve=cb;}});
    for(let i=0;i<2;i++)down.download('id','local','.test',{},(err,data)=>values.push(data));
    assert.equal(calls,1);assert.deepEqual(values,[]);resolve(null,'body');
    down.download('id','other','.test',{},(err,data)=>values.push(data));assert.deepEqual(values,['body','body','body']);
    let reads=0;const inherited=Object.create({get '.getter'(){reads++;return (url,opts,cb)=>cb(null,'from getter');}});
    down.register(inherited);assert.equal(reads,0);
    down.download('getter','local','.getter',{},(err,data)=>assert.equal(data,'from getter'));assert.equal(reads,1);
    if(baseline==='38')assert.equal(down.handlers,down._downloaders);
    let retry=0,result;
    down.register('.retry',(url,opts,done)=>{if(++retry===1)done(new Error('first'));else done(null,'ok');});
    down.download('retry','local','.retry',{maxRetryCount:1},(err,data)=>result=data);
    drain();assert.equal(retry,2);assert.equal(result,'ok');
    const started=[], finishes=[];
    down.maxConcurrency=1;
    down.register('.queue',(url,opts,done)=>{started.push(url);finishes.push(done);});
    for(const [id,priority] of [['busy',0],['low',1],['high',4]]){
        down.download(id,id,'.queue',{priority},(err,value)=>assert.equal(value,id));
    }
    assert.deepEqual(started,['busy']);finishes.shift()(null,'busy');drain();
    assert.deepEqual(started,['busy','high']);finishes.shift()(null,'high');drain();
    assert.deepEqual(started,['busy','high','low']);finishes.shift()(null,'low');drain();
    manager.parser.register('.picture',down.downloadDomImage);
    let image,problem;
    manager.parser.parse('picture','./icons/one.png?v=1','.picture',{},(err,value)=>{assert.equal(err,null);image=value;});
    assert.equal(image,undefined);drain();assert.equal(image.complete,true);assert.equal(image.naturalWidth,32);
    manager.parser.parse('picture','unused','.picture',{},(err,value)=>assert.equal(value,image));
    manager._files.add('missing-picture','stale-file');
    manager.parser.parse('missing-picture','absent.png','.picture',{},err=>{problem=err;});
    drain();assert.match(problem.message,/uncaptured/);assert.equal(manager._files.has('missing-picture'),false);
    manager.factory.register('.picture',(key,data,opts,done)=>done(null,new sprite()));
    let asset;
    manager.factory.create('sprite-id',image,'.picture',{},(err,value)=>{assert.equal(err,null);asset=value;});
    assert.equal(asset._uuid,'sprite-id');assert.equal(manager.assets.get('sprite-id'),asset);
}
""")
    subprocess.run(['node', str(script), str(creator_asset_packages.TARGETS)], check=True)


def test_only_top_level_creator24_bundle_factories_are_registered(tmp_path):
    source = b'define("src/scripts/one/index.js",function(r,m){m.exports=42;});'
    nested = b'function wrap(){const captured=1; define("src/scripts/two/index.js",function(r,m){m.exports=captured;});}'
    # A bundle published as a subpackage keeps its script in that subpackage's game.js; the game's own entry is not one.
    subpackage = b'define("subpackages/three/game.js",function(require,module,exports){module.exports=7;});'
    raw=source+nested+subpackage+b'define("game.js",function(r,m){m.exports=1;});'
    (tmp_path/sha(raw)).write_bytes(raw)
    found=creator_asset_packages.scripts24([dict(category='Code',suffix='.js',path='game.js',sha256=sha(raw))],tmp_path)
    assert set(found)=={'src/scripts/one/index.js','subpackages/three/game.js'}
    body,evidence=found['src/scripts/one/index.js']
    assert source.startswith(body) and evidence['sha256']==sha(raw[evidence['start']:evidence['end']])


def test_creator24_preloads_main_and_respects_the_published_adapter_order(tmp_path):
    flags = dict(hasStartSceneBundle=True, hasResourcesBundle=True)
    stock = creator_asset_packages.preload24(flags, [], tmp_path, 'start-scene')
    assert stock == ['internal', 'resources', 'main', 'start-scene']
    source = b'''function boot(settings) {
        var names=cc.AssetManager.BuiltinBundleName, first=names.INTERNAL, game=names.MAIN;
        var roots=[first,game];
        settings.hasStartSceneBundle && roots.push(names.START_SCENE);
        settings.hasResourcesBundle && roots.push(names.RESOURCES);
        for(var i=0;i<roots.length;i++)cc.assetManager.loadBundle(roots[i]);
    }'''
    digest = sha(source)
    (tmp_path/digest).write_bytes(source)
    rows = [dict(category='Code', suffix='.js', sha256=digest)]
    assert creator_asset_packages.preload24(flags, rows, tmp_path, 'start-scene') == [
        'internal', 'main', 'start-scene', 'resources']
    assert creator_asset_packages.preload24({}, rows, tmp_path, 'levels') == ['internal', 'main', 'levels']


def test_captured_images_resolve_source_urls_and_omit_conflicting_local_paths(tmp_path):
    red = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC')
    green = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNg+M8AAAICAQB7CYF4AAAAAElFTkSuQmCC')
    rows = []
    for path, data in [('local/ui/icon.png', red), ('remote/ui/icon.png', green),
                       ('local/ui/copy.png', red), ('local/ui/broken.png', b'not an image')]:
        digest = sha(data)
        (tmp_path/digest).write_bytes(data)
        rows.append(dict(path=path, localPath=path.split('/', 1)[1], suffix='.png', sha256=digest))
    configs = [dict(ledgerPath='remote/ui/config.json', data={'name': 'ui'})]
    catalog = {'ui': {'base': 'https://cdn.example/assets/ui/'}}
    files = {}
    # An image already imported with the same bytes is reused; others become real image files by their own name.
    project = tmp_path / 'project'
    native = project / 'Assets/Game/Content/Images/Ui/Icon.png'
    native.parent.mkdir(parents=True)
    native.write_bytes(red)
    urls = creator_asset_packages.captured_images(rows, tmp_path, configs, catalog, files, project)
    remote = creator_asset_packages.REMOTE_IMAGES + 'icon.png'
    assert urls == {'local/ui/icon.png': 'Assets/Game/Content/Images/Ui/Icon.png',
                    'local/ui/copy.png': 'Assets/Game/Content/Images/Ui/Icon.png',
                    'ui/copy.png': 'Assets/Game/Content/Images/Ui/Icon.png',
                    'remote/ui/icon.png': remote, 'https://cdn.example/assets/ui/icon.png': remote}
    assert files == {remote: green}


def test_source_load_callbacks_and_cache_semantics_on_both_lts(tmp_path):
    script = tmp_path/'load.cjs'
    script.write_text("""
const fs=require('fs'), vm=require('vm'), assert=require('assert/strict');
const units={},queue=[],completions=[],sandbox={define:(id,fn)=>{const m={};fn(null,m);units[id]=m.exports;},
    require:()=>{},setTimeout:fn=>queue.push(fn)};
for(const name of ['CreatorAssetManager','CreatorAssetLoading','Creator24AssetManager','Creator38AssetManager'])
    vm.runInNewContext(fs.readFileSync(process.argv[2]+'/'+name+'.js','utf8'),sandbox);
function loadWork(){while(queue.length)queue.shift()();}
function drain(){while(queue.length || completions.length){loadWork();completions.splice(0).forEach(fn=>fn());}}
for(const lts of ['24','38']){
    class Asset{} class Json extends Asset{} class Atlas extends Asset{} class Frame extends Asset{} class Effect extends Asset{}
    const xhr=()=>{},cc={loader:{getXMLHttpRequest:xhr},Asset,EffectAsset:Effect},types={},down={},manager={downloader:down},reads=[];
    const ctors={'cc.Asset':Asset,'cc.JsonAsset':Json,'cc.SpriteAtlas':Atlas,'cc.SpriteFrame':Frame,'cc.EffectAsset':Effect};
    const config={name:'main',uuids:['a','b','s','f','t'],types:['cc.JsonAsset','cc.SpriteAtlas','cc.SpriteFrame'],
       paths:{0:['cfg/a',0],1:['cfg/b',0],3:['images/f',2],4:['images/atlas',1]},
       scenes:{['db://assets/first.'+(lts==='24'?'fire':'scene')]:2}};
    const resourceConfig={name:'resources',uuids:['program','dotted'],types:['cc.EffectAsset'],
        paths:{0:['effects/a',0],1:['effects/a.legacy',0]}};
    const manifest={configs:{main:{resource:'key',script:'',base:'assets/main/'},resources:{resource:'res',base:'assets/resources/'}},
        versions:{},preload:['main','resources']};
    function open(bundle,id,pre){reads.push([bundle,id,pre]);if(pre)return 'file-'+id;
        let a={_uuid:id,_name:'first',name:'first',refCount:0,__sourceDependencies:[],
          addRef(){this.refCount++;return this;},decRef(){if(this.refCount)this.refCount--;return this;}};
        Object.setPrototypeOf(a,bundle==='resources'?Effect.prototype:Asset.prototype);
        if(bundle==='resources')a.name=id;
        if(id==='s')a.scene={};
        if(id==='f'){a.texture={id:'source-texture'};a.getTexture=()=>a.texture;}
        if(id==='t'){a.__sourceFrames={frame:'f'};a.__sourceDependencies=['f'];}
        return a;
    }
    units['grea/creator-assets'](cc,manager,down,types,units['grea/creator'+lts+'/assets'],manifest,
        key=>JSON.stringify(key==='res'?resourceConfig:config),name=>ctors[name],()=>{},()=>{},
        units['grea/creator-asset-loading'],open,undefined,fn=>completions.push(fn));
    const main=manager.main;
    let first;
    main.load('cfg/a',Json,(error,asset)=>{assert.ifError(error);first=asset;assert.equal(asset.refCount,0);});
    loadWork();
    assert.equal(first,undefined);
    assert.equal(completions.length,1);
    const retained=main.get('cfg/a',Json);
    assert.equal(retained.refCount,1);
    main.releaseUnusedAssets();
    assert.equal(main.get('cfg/a',Json),retained);
    completions.shift()();
    assert.equal(first,retained);
    main.release('cfg/a',Json);
    function run(owner,fn,...args){let calls=0,value,err;
        owner[fn](...args,(e,v)=>{calls++;err=e;value=v;});assert.equal(calls,0);drain();
        assert.equal(calls,1);assert.ifError(err);return value;
    }
    const loader=cc.loader, updates=[], globalProgress=(i,n,item)=>updates.push(item.uuid);
    assert.equal(loader.getXMLHttpRequest,xhr);
    loader.onProgress=globalProgress;
    assert.equal(loader.onProgress,lts==='24'?globalProgress:undefined);
    const effect=run(loader,'loadRes','effects/a.effect',Effect);
    assert.ok(effect instanceof Asset);
    assert.equal(loader.getItem('program').content,effect);
    assert.equal(loader.getRes('program'),effect);
    assert.equal(cc.resources.get('effects/a',Effect),effect);
    assert.equal(loader.getResCount(),1);
    assert.deepEqual(updates,['program']);
    const urls=['effects/a.effect','effects/a.legacy'];
    let batchProgress=[];const batch=run(loader,'loadResArray',urls,Asset,(i,n,item)=>batchProgress.push([i,n,item.uuid]));
    assert.deepEqual(urls,['effects/a',lts==='24'?'effects/a':'effects/a.legacy']);
    assert.equal(batch[0],effect);
    assert.equal(batch[1]===effect,lts==='24');
    assert.deepEqual(batchProgress,[[1,2,'program'],[2,2,lts==='24'?'program':'dotted']]);
    let dirCalls=0;loader.loadResDir('effects',Effect,(err,assets,paths)=>{
        assert.ifError(err);assert.deepEqual(Array.from(paths),['effects/a','effects/a.legacy']);
        assert.deepEqual(Array.from(assets).map(a=>a._uuid),['program','dotted']);dirCalls++;
    });assert.equal(dirCalls,0);drain();assert.equal(dirCalls,1);
    let fail=0;loader.loadRes('effects/a',Frame,(err,value)=>{assert.ok(err);assert.equal(value,undefined);fail++;});
    drain();assert.equal(fail,1);
    if(lts==='38'){
        assert.equal(Effect.get('program'),effect);assert.equal(Effect.getAll().dotted,batch[1]);
        assert.equal(Effect.isLayoutValid(),false);Effect.setLayoutValid();assert.ok(Effect.isLayoutValid());
    }
    loader.releaseRes('effects/a',Effect);assert.equal(loader.getItem('program'),null);
    if(lts==='38')assert.equal(Effect.get('program'),null);
    assert.notEqual(run(loader,'loadRes','effects/a'),effect);
    loader.releaseAsset(loader.getRes('program'));loader.releaseAll();assert.equal(loader.getResCount(),0);
    loader.onProgress=null;
    const pre=run(main,'preload','cfg/a',Json);
    assert.equal(pre.length,1);assert.equal(pre[0].uuid,'a');assert.equal(pre[0].file,'file-a');
    assert.equal(main.get('cfg/a',Json),lts==='24'?undefined:null);
    let progress=[];let a=run(main,'load','cfg/a',Json,(i,n,item)=>progress.push([i,n,item.uuid]));
    assert.deepEqual(progress,[[1,1,'a']]);assert.equal(run(manager,'loadAny','a'),a);
    assert.equal(run(main,'load',['cfg/a'],Json)[0],a);
    assert.equal(run(main,'loadDir','cfg',Json).length,2);assert.equal(run(main,'preloadDir','cfg',Json).length,2);
    assert.equal(run(main,'loadDir','absent').length,0);
    const sc=run(main,'loadScene','first');assert.equal(sc.scene[lts==='24'?'_id':'id'],'s');
    assert.equal(run(main,'preloadScene','first'),undefined);assert.equal(manager.assets.has('s'),false);
    const t=run(main,'load','images/atlas',Atlas);const f=t.getSpriteFrame('frame');
    assert.equal(f,t.getSpriteFrames()[0]);assert.equal(f,main.get('images/f',Frame));assert.equal(t.getSpriteFrame('no'),null);
    assert.equal(t.getTexture(),f.texture);
    if(lts==='38'){
        assert.deepEqual(Array.from(t.spriteFrameKeys),['frame']);assert.equal(t.spriteFrames.frame,f);
        assert.equal(t.isFrameIn('frame'),true);assert.equal(t.isFrameIn('absent'),false);
        t.spriteFrames.frame=null;assert.equal(t.isFrameIn('frame'),false);assert.equal(t.getSpriteFrame('frame'),null);
        t.spriteFrames.frame=f;assert.equal(t.getSpriteFrame('frame'),f);
    }
    a.addRef();main.releaseUnusedAssets();assert.equal(main.get('cfg/a',Json),a);a.decRef();drain();
    assert.equal(manager.assets.has('a'),false);const again=run(main,'load','cfg/a',Json);assert.notEqual(again,a);
    let misses=0;main.load('absent',(e,v)=>{assert.match(e.message,/not found/);assert.equal(v,undefined);misses++;});drain();assert.equal(misses,1);
    down.register('.custom',(url,options,cb)=>cb(null,'bytes-'+url));
    manager.parser.register('.custom',(data,options,cb)=>cb(null,{data}));
    manager.factory.register('.custom',(url,data,options,cb)=>cb(null,{value:data.data}));
    assert.equal(run(manager,'loadAny',{url:'raw.custom'}).data,'bytes-raw.custom');
    assert.equal(run(manager,'loadRemote','raw.custom').value,'bytes-raw.custom');
    let callbacks=0;main.load('cfg/a',Json,()=>{callbacks++;throw Error('original callback failed');});
    assert.throws(drain,/original callback failed/);assert.equal(callbacks,1);
}
""")
    subprocess.run(['node', str(script), str(creator_asset_packages.TARGETS)], check=True)


def test_spine_closure_directory_never_becomes_a_native_asset(tmp_path, monkeypatch):
    from grea.recovery.pipeline import creator_spine43
    from grea.recovery.pipeline.creator_asset_graphs import link_authored_assets
    from grea.recovery.io import write_json

    project=tmp_path/'UnityProject'
    scripts=project/'Assets/Game/Scripts/SourcePackage/Unity'
    scripts.mkdir(parents=True)
    art='Assets/Game/Content/Spine/Actor'
    (project/art).mkdir(parents=True)
    sid='ui:skeleton'
    write_json(project/'Analysis/Evidence/spine-closures.json', {'skeletons':[{
        'sourceId':sid,'status':'closure_recovered','skeletonVersion':'3.8.99'}]})
    write_json(project/'Analysis/Mappings/resource-paths.json', {'assets':[
        {'sourceId':sid,'type':'spine','path':art}]})
    monkeypatch.delenv('GREA_SPINE43_RUNTIME',raising=False)
    monkeypatch.setattr(creator_spine43,'__file__',str(tmp_path/'isolated/src/grea/recovery/pipeline/creator_spine43.py'))
    source={'conversionBaseline':'2.4','assets':[dict(kind='sp.SkeletonData',sourceId=sid,bundle='ui',key='skeleton')]}
    report=creator_loadable_assets.install(project,source,[],tmp_path,[])
    assert json.loads((project/report['index']).read_bytes())['entries']==[]
    assert report['pending']=={'sp.SkeletonData':1}
    assert report['spineProvider']['pending']==[sid]
    assert report['spineProvider']['status']=='provider_missing'
    graph=project/'owner.creatorgraph'
    graph.write_text(json.dumps({'components':[dict(sourceId='node#1',nativeSourceFields=json.dumps(
        {'v_skeletonData':{'assetId':'scene:forward'}}))]}))
    owner=dict(kind='cc.Prefab',bundle='ui',uuid='view',graph=graph.name)
    slot,=link_authored_assets(project,[owner],{'scene:forward':sid},{sid:'native_spine_provider_missing'})
    assert slot['status']=='native_spine_provider_missing' and slot['target'] is None

    # A separately materialized native SkeletonDataAsset in the same mapped directory remains loadable.
    (project/art/'Actor_SkeletonData.asset').touch()
    report=creator_loadable_assets.install(project,source,[],tmp_path,[])
    row,=json.loads((project/report['index']).read_bytes())['entries']
    assert row['path']==art+'/Actor_SkeletonData.asset' and row['storage']=='native'
    assert report['spineProvider']['pending']==[] and report['spineProvider']['existingNativeAssets']==1
