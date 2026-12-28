import hashlib
import json
import re

from grea.recovery.candidate_snapshot import snapshot
from grea.recovery.io import write_json
from grea.recovery.pipeline import package_engine_api, package_startup
from grea.recovery.pipeline.package_modules import cached_drafts, prepare_drafts
from grea.recovery.pipeline.package import convert_package
from grea.recovery.targets.unity import launch_scene_readback
from recovery.fixtures import LAUNCH_SCENE, LAUNCH_URL, creator34_launch_fixture, normal


def test_a_start_up_script_packed_into_the_mini_game_entry_is_run_alone(tmp_path):
    """The usual mini-game build: the bundle lies in assets/<name>, its script in the game's own game.js."""
    source, uid, url = tmp_path/'source', '00000000-0000-4000-8000-000000000001', 'db://assets/home.fire'
    bundle = source/'assets/main'
    file = bundle/'import'/uid[:2]/(uid+'.a.json')
    file.parent.mkdir(parents=True)
    write_json(file, normal([{'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
        {'__type__': 'cc.Scene', '_name': 'Home', '_children': [{'__id__': 2}], '_components': []},
        {'__type__': 'cc.Node', '_name': 'Content', '_id': 'content', '_parent': {'__id__': 1}, '_children': [], '_components': []}]))
    write_json(bundle/'config.json', dict(name='main', engineVersion='2.4.11', uuids=[uid], paths={}, types=[], packs={},
        scenes={url: 0}, versions={'import': [0, 'a']}))
    script = 'define("assets/main/index.js",function(require,module,exports){wx.log("名");module.exports={started:true};});'
    game = ('var pages={};define("engine.js",function(r,m){throw Error("the engine must not run");});' + script +
            'define("src/settings.js",function(){window._CCSettings={launchScene:"'+url+'"};});\n'
            'define("game.js",function(require){pages.open=1;require("engine.js");});require("game.js");')
    (source/'game.js').write_text(game)
    # The open data context is a second application with settings of its own.
    (source/'subContext.js').write_text('window._CCSettings={launchScene:"db://assets/rank.fire"};'
        'define("open/assets/main/index.js",function(require,module,exports){throw Error("the ranking must not run");});')
    write_json(source/'app-config.json', dict(openDataContext='open/'))
    receipt = convert_package(source, 'unity6', tmp_path/'out', offline=True)
    assert receipt['creatorEngine']['sourceVersion'] == '2.4.11'
    project = tmp_path/'out/UnityProject'
    startup = json.loads((project/'manifest.json').read_bytes())['sourceStartup']
    assert startup['status'] == 'installed' and startup['entry']['packageId'] == 'assets/main/index.js'
    assert [f['packageId'] for f in startup['rootFactories']] == ['assets/main/index.js']
    kept = next(project.glob('SourceRecovery/Code/Source/'+startup['sourceSha256'][:12]+'/Source.js')).read_text()
    # Everything else is blank, and what is left keeps the byte offsets of the original.
    assert kept.split() == [script[:-1], ';', 'require("assets/main/index.js");']
    assert kept.encode().index(script[:-1].encode()) == game.encode().index(script.encode())


def test_package_uses_the_declared_scene_instead_of_the_first_bundle_entry(tmp_path):
    source = tmp_path/'source'
    source.mkdir()
    uuids = ['00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002']
    urls = ['db://assets/scenes/test.fire', 'db://assets/scenes/home.fire']
    for name, uid in zip(['Test', 'Home'], uuids):
        file = source/'import'/uid[:2]/(uid+'.a.json')
        file.parent.mkdir(exist_ok=True, parents=True)
        write_json(file, normal([{'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
            {'__type__': 'cc.Scene', '_name': name, '_children': [{'__id__': 2}], '_components': []},
            {'__type__': 'cc.Node', '_name': 'Content', '_id': 'published-id', '_zIndex': -4, '_parent': {'__id__': 1}, '_children': [], '_components': []}]))
    write_json(source/'config.json', dict(name='levels', engineVersion='2.4.15', uuids=uuids,
        paths={}, types=[], packs={}, scenes=dict(zip(urls, [0, 1])), versions={'import': [0,'a',1,'a']}))
    assignment = ('window._CCSettings={launchScene:'+json.dumps(urls[1])+'}').encode()
    script = b'/* \xe5\x85\xa5 */ '+assignment+b'; throw Error("untrusted script");'
    (source/'app.js').write_bytes(script)
    game = b'define("game.js",function(require,module,exports){module.exports={started:true,clone:function(template){return cc.instantiate(template);}};});require("game.js");'
    (source/'game.js').write_bytes(game)
    def export(folder):
        out = tmp_path/folder
        receipt = convert_package(source, 'unity6', out, offline=True)
        assert receipt['structuredRecovery']['projects']
        return json.loads((out/'Structured/UnityProject-plan/plan.json').read_bytes()), out/'UnityProject'

    plan, project = export('one')
    scene = plan['launchScene']
    assert scene['sourceUrl'] == urls[1] and scene['bundleIndex'] == 1
    assert scene['sourceId'] == 'levels:'+uuids[1] and scene['nodeCount'] == 2
    span = scene['settings']['sourceBytes']
    assert script[span['start']:span['end']] == assignment
    assert hashlib.sha256(assignment).hexdigest() == scene['settings']['assignmentSha256']
    assert hashlib.sha256((source/'config.json').read_bytes()).hexdigest() == scene['configSha256']
    instruction = json.loads((project/'Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    assert instruction['launchScene'] == scene
    candidate = json.loads((project/'manifest.json').read_bytes())
    assert candidate['generatedCodeRootNamespace'] == 'Grea'
    for source_file in (project/'Assets/Game').rglob('*.cs'):
        spaces = re.findall(r'^\s*namespace\s+([\w.]+)', source_file.read_text(), re.MULTILINE)
        assert spaces and all(space.split('.')[0]=='Grea' for space in spaces), source_file
    startup = candidate['sourceStartup']
    loading = startup['assetLoading']
    index = json.loads((project/loading['index']).read_bytes())
    scenes = [a for a in index['entries'] if a['kind'] == 'cc.SceneAsset']
    assert scenes and all((project/a['graph']).is_file() for a in scenes)
    assert {a['uuid'] for a in scenes} == set(uuids)
    # Both scenes can be entered: the director loads a scene by the Unity scene it was saved as.
    assert {a['path'] for a in scenes} == {s['path'] for s in plan['sourceScenes']} and all(a['path'].endswith('.unity') for a in scenes)

    assert startup['status'] == 'installed' and startup['sourceSha256'] == hashlib.sha256(game).hexdigest()
    entry = startup['entry']
    assert game[entry['sourceBytes']['start']:entry['sourceBytes']['end']] == b'require("game.js")'
    assembly = project/'Assets/Game/Scripts/SourcePackage'
    assert len(list((assembly/'Generated').rglob('*.cs'))) == startup['generatedSources'] > 1
    assert 'RuntimeInitializeLoadType.BeforeSceneLoad' in (project/'Assets/Game/Scripts/Bootstrap/SourcePackageStartup.cs').read_text()
    assert json.loads((project/startup['launchImportPlan']).read_bytes())['launchScene'] == scene
    assert json.loads((project/'Packages/manifest.json').read_bytes())['dependencies']['com.unity.modules.imageconversion']=='1.0.0'
    packages = project/'Assets/Game/Content/Config/ResourcePackages'
    catalog = json.loads((packages/'PackageSettings.json').read_bytes())
    assert startup['bundleCache']['preloaded'] == catalog['preload'] == ['levels']
    assert catalog['configs']['levels']['resource'] == 'levels'
    assert catalog['configs']['levels']['sourceSha256'] == scene['configSha256']
    assert (packages/'Bundles/levels.json').read_bytes() == (source/'config.json').read_bytes()
    scripts = project/'Assets/Game/Scripts'
    placement = json.loads((project/'Analysis/Code/script-layout.json').read_bytes())['files']
    assert {r['path'] for r in placement} == {f.relative_to(project).as_posix() for f in scripts.rglob('*.cs')}
    for record in placement:
        if '/Scripts/SourcePackage/' in record['path']:
            assert record['role'] in {'unresolved_source_execution','unresolved_member_binding','source_execution_dependency'}
        if record['role']=='unity_template':
            assert '/Scripts/SourcePackage/' not in record['path']
    hierarchy = scripts/'Presentation/SceneGraph/Runtime'
    assert all((hierarchy/f).is_file() for f in ('SourceEngineNodes.cs','CreatorNodeHierarchy.cs','Creator24NodeHierarchy.cs'))
    assert (scripts/'Services/Networking/Runtime/CreatorHttpRequests.cs').is_file()
    startup_source = (project/'Assets/Game/Scripts/Bootstrap/SourcePackageStartup.cs').read_text()
    assert startup_source.index('CreatorHttpRequests.Open(') < startup_source.index('V.RequireModule(PackageId')
    assert 'CreatorHttpRequests.Advance();' in startup_source
    assert 'cc.loader.getXMLHttpRequest' in startup_source
    assert not (hierarchy/'Creator38NodeHierarchy.cs').exists()
    content = next(n for n in instruction['nodes'] if n['name']=='Content')
    assert (content['nodeUuid'],content['zIndex']) == ('published-id',-4)
    assert startup['componentLifecycle'] == 'source-registered-creator-2.4'
    for name in ('RecoveredSourceNode', 'SourceSceneLifecycle', 'CreatorFieldSnapshots', 'SourceComponentViews'):
        assert '@@' not in next(scripts.rglob(name+'.cs')).read_text()
    assert (project/'Assets/Game/Editor/Conversion/SourceComponentImporter.cs').is_file()
    assert 'installNative: SourceEngineNodes.Install' in (project/'Assets/Game/Scripts/Bootstrap/SourcePackageStartup.cs').read_text()
    assert startup['engineApi']['observedByConversion']['unity_binding'] == 1
    assert not list(assembly.rglob('*.dll'))
    assert (project/'Assets/Game/Editor/Conversion/UnityLaunchScene.cs').is_file()
    assert launch_scene_readback(instruction, {}, project)[0]['code'] == 'SOURCE_LAUNCH_SCENE_READBACK'
    root, manifest, owned, _ = snapshot(project)
    cached = cached_drafts(root, manifest, owned)
    main = cached[startup['sourceSha256']]
    evidence_dir = 'Analysis/Code/Drafts/' + startup['sourceSha256'][:12] + '/'
    evidence = {p for p in manifest['codeDrafts']['files'] if p.startswith(evidence_dir)}
    assert evidence and all(main['files'][p] == (project/p).read_bytes() for p in evidence)
    # The normal cache path reattaches the current source members before installing the host.
    host_sources = {digest for digest, draft in cached.items() if draft['report'].get('hostProfile')}
    batch = prepare_drafts([(source/name, name) for name in ('app.js', 'game.js')],
                           reuse=cached, host_sources=host_sources)
    assert all(draft['stageReuse']['mode'] == 'verified_full_draft_stage' for draft in batch)
    entry_draft = next(draft for draft in batch if draft['report']['source']['sha256'] == startup['sourceSha256'])
    restored, _, _ = package_engine_api.install(
        entry_draft, batch, entry_draft['report']['hostProfile'], package_startup.UNITY_NODE_PATHS,
        bind_unity_viewport=True, bind_unity_components=True)
    index_path = 'Analysis/Code/Creator/package-members.json'
    sdk_path = json.loads(restored[index_path])['summary']['memberEvidence']['path']
    for path in (startup['engineApi']['path'], index_path, sdk_path,
                 'Assets/Game/Editor/Conversion/CreatorMemberVerification.cs'):
        assert restored[path] == (project/path).read_bytes()
    (source/'other.js').write_text('window._CCSettings={launchScene:"'+urls[0]+'"};')
    ambiguous, _ = export('two')
    assert 'launchScene' not in ambiguous
    assert any(d['code'] == 'SOURCE_LAUNCH_SETTINGS_UNRESOLVED' for d in ambiguous['diagnostics'])


def test_creator34_published_entry_resolves_the_declared_redirect(tmp_path):
    source = tmp_path / 'source'
    settings = creator34_launch_fixture(source)
    output = tmp_path / 'converted'
    result = convert_package(source, 'unity6', output, offline=True)
    plan = json.loads((output / 'Structured/UnityProject-plan/plan.json').read_bytes())
    launch = plan['launchScene']
    assert launch['sourceId'] == 'start:' + LAUNCH_SCENE
    assert launch['bundleIndex'] == 0
    assert launch['sourceUrl'] == LAUNCH_URL
    assert launch['path'].endswith('/relay.unity')
    assert launch['nodeCount'] == 2
    assert launch['settings']['settingsSha256'] == hashlib.sha256(settings.read_bytes()).hexdigest()
    assert launch['configSha256'] == hashlib.sha256((source / 'assets/start/config.sample.json').read_bytes()).hexdigest()
    import_plan = json.loads((output / 'UnityProject/Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    assert import_plan['launchScene'] == launch
    assert result['structuredRecovery']['projects']['unity-6000.7.1f1-ugui']['launchScene'] == launch


def test_creator34_unresolved_published_redirect_blocks_launch_scene_selection(tmp_path):
    source = tmp_path / 'source'
    creator34_launch_fixture(source)
    config = source / 'assets/main/config.sample.json'
    data = json.loads(config.read_bytes())
    data['deps'] = ['missing']
    write_json(config, data)
    output = tmp_path / 'converted'
    convert_package(source, 'unity6', output, offline=True)
    plan = json.loads((output / 'Structured/UnityProject-plan/plan.json').read_bytes())
    assert 'launchScene' not in plan
    assert any(row['code'] == 'SOURCE_LAUNCH_REDIRECT_UNRESOLVED' for row in plan['diagnostics'])


def test_scene_import_keeps_only_its_materials_and_mask_default_evidence():
    from grea.recovery.sources.launch_scene import import_instruction
    plan = dict(launchScene={'sourceId':'home','nodes':['home#1']},
                nodes=[{'sourceId':'home#1'},{'sourceId':'item#1'}],
                components=[{'node':'home#1','sourceId':'home#c','convertible':True,'spriteFrame':'frame'},
                            {'node':'item#1','sourceId':'item#c','convertible':True}],
                textures=[{'id':'frame'},{'id':'frame@original'},{'id':'other'},{'id':'fontAtlas'}],
                bitmapFonts=[{'id':'font','atlasId':'fontAtlas'}], assets=[{'id':'font'}],
                animations=[], prefabInstances=[], sourcePrefabs=[],
                materialBinding={'spriteBindings':[{'sourceId':'home#c'},{'sourceId':'item#c'}]},
                staticMasks={'masks':[{'node':'home#1','sourceId':'home#c'},{'node':'item#1','sourceId':'item#c'}],
                             'sourceDefaults':[{'field':'maskType','sourceIds':['home#c','item#c']},
                                               {'field':'inverted','sourceIds':['item#c']}]})
    launch = import_instruction(plan)
    assert launch['materialBinding']['spriteBindings'] == [{'sourceId':'home#c'}]
    assert launch['staticMasks']['sourceDefaults'] == [{'field':'maskType','sourceIds':['home#c']}]
    assert launch['textures'] == [{'id':'frame'},{'id':'frame@original'},{'id':'fontAtlas'}]
    assert launch['bitmapFonts'] == plan['bitmapFonts']
    assert launch['assets'] == [{'id':'font'}]
    assert len(plan['staticMasks']['masks']) == 2
