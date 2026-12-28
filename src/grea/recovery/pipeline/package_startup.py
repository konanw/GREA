"""Attach a source-proven Creator mini-game entry and its C# to a whole Unity export."""
import json
import re
from pathlib import Path, PurePosixPath

from grea.recovery.io import encoded, inside, sha
from grea.recovery.sources.containers import fingerprint
from .creator_api_families import WIDGET_PATHS
from .creator_package_surface import analyze
from . import creator_asset_packages, creator_node_hierarchy, creator_animation_playback, creator_system


from . import creator_component_types
from grea.recovery.pipeline.content_package import SHADERS

UNITY_NODE_PATHS = creator_component_types.bindings('24') | WIDGET_PATHS | creator_animation_playback.bindings('24') | creator_node_hierarchy.bindings('24') | creator_asset_packages.bindings('24') | creator_system.bindings('24') | {
    *('cc.Node.prototype.' + name for name in ('x', 'y', 'width', 'height', 'opacity', 'color', 'stopAllActions')),
    *('cc.' + cls + '.prototype.' + name for cls in ('Label', 'RichText') for name in
      ('string', 'horizontalAlign', 'verticalAlign', 'enableBold')),
    'cc.Widget.prototype.isAlignOnce', 'cc.find', 'cc.Sprite.prototype.spriteFrame', 'cc.ProgressBar.prototype.progress',
    'cc.game.setFrameRate', 'cc.game.end', 'cc.director.runSceneImmediate', 'cc.director.runScene', 'cc.director.getScheduler', 'cc.director.getDeltaTime', 'cc.director.getTotalFrames', 'cc.director.getTotalTime', 'cc.loader.getXMLHttpRequest',
    'cc.director.getCollisionManager', 'cc.CollisionManager', 'cc.CollisionManager.prototype.enabled',
    'cc.view.getScaleX', 'cc.view.getScaleY', 'cc.view.getDesignResolutionSize', 'cc.view.getVisibleSize',
    'cc.Director.EVENT_AFTER_SCENE_LAUNCH', 'cc.Director.EVENT_BEFORE_UPDATE', 'cc.Director.EVENT_AFTER_UPDATE'}
UNITY_NODE_PATHS.update('cc.audioEngine.' + name for name in (
    'AudioState AudioState.ERROR AudioState.INITIALZING AudioState.PLAYING AudioState.PAUSED AudioState.STOPPED '
    'play setLoop isLoop setVolume getVolume setCurrentTime getCurrentTime getDuration getState isPlaying setFinishCallback '
    'pause pauseAll resume resumeAll stop stopAll setMaxAudioInstance getMaxAudioInstance uncache uncacheAll '
    'playMusic stopMusic pauseMusic resumeMusic getMusicVolume setMusicVolume isMusicPlaying '
    'playEffect setEffectsVolume getEffectsVolume pauseEffect pauseAllEffects resumeEffect resumeAllEffects stopEffect stopAllEffects'
).split())
UNITY_NODE_PATHS.add('cc.audioEngine')
UNITY_NODE_PATHS.update('cc.Label.prototype.' + name for name in (
    '__preload', 'onEnable', 'onDisable', 'onDestroy', '_forceUpdateRenderData', '_resetAssembler', 'setVertsDirty',
))

def sources(scene, configs, rows):
    if not scene:
        return []
    configs_by_path = {c['ledgerPath']: c for c in configs}
    directories = set()
    for row in rows:
        config = configs_by_path.get(row['path'])
        if (config and row['sha256'] == scene['configSha256']
                and config['data'].get('name') == scene['sourceId'].partition(':')[0]
                and scene['sourceUrl'] in config['data'].get('scenes', {})):
            directories.add((row['inputRoot'], PurePosixPath(row['localPath']).parent))
    return [r for r in rows if r['category'] == 'Code' and r['suffix'] == '.js'
            and (r['inputRoot'], PurePosixPath(r['localPath']).parent) in directories]


def open_data_folders(rows, spool):
    """The folders of the open data context: a second application of the mini game, often with bundles of the same names."""
    folders = set()
    for row in rows:
        if PurePosixPath(row['localPath']).name not in ('app-config.json', 'game.json'):
            continue
        try:
            declared = json.loads((Path(spool) / row['sha256']).read_bytes())
        except ValueError:
            continue
        name = declared.get('openDataContext') if isinstance(declared, dict) else None
        if isinstance(name, str) and name.strip('./'):
            folders.add(name.strip('./') + '/')
    return folders


def packed_source(scene, configs, rows, spool):
    """The start-up bundle's script when it was packed into the mini game's own game.js together with the engine.

    The result is a copy of that file with everything but the script blanked out, so that every offset recorded for the
    original still fits, and a last line that runs it, as a separately published bundle script has.
    """
    bundle = scene['sourceId'].partition(':')[0] if scene else None
    if not bundle or not any(c['data'].get('name') == bundle for c in configs):
        return []
    ending = re.compile(r'(?:^|/)(?:assets|src/scripts)/' + re.escape(bundle) + r'/index\.js$')
    apart = open_data_folders(rows, spool)
    found = {}
    for row in rows:
        if row['category'] != 'Code' or row['suffix'] != '.js':
            continue
        raw = (Path(spool) / row['sha256']).read_bytes()
        if ('/' + bundle + '/index.js').encode() not in raw:
            continue
        try:
            entries = analyze('creator24-bundle-entries.cjs', raw)
        except ValueError:
            continue
        for entry in entries:
            if ending.search(entry['id']) and not entry['id'].startswith(tuple(apart)):
                found[row['sha256'], entry['id']] = row, raw, entry
    if len(found) != 1:
        return []
    (row, raw, entry), = found.values()
    blank = re.compile(rb'[^\r\n]')
    body = (blank.sub(b' ', raw[:entry['start']]) + raw[entry['start']:entry['end']] + blank.sub(b' ', raw[entry['end']:])
            + b';\nrequire(' + json.dumps(entry['id']).encode() + b');\n')
    digest = sha(body)
    (Path(spool) / digest).write_bytes(body)
    return [dict(row, sha256=digest, bytes=len(body), localPath=entry['id'], originalSha256=row['sha256'],
                 originalSpan=[entry['start'], entry['end']])]


def install(project, scene, candidates, drafts, identity, *, rows, spool, configs):
    by_hash = {item['report']['source']['sha256']: item for item in drafts}
    matches = []
    for row in candidates:
        item = by_hash[row['sha256']]
        host = item['report'].get('hostProfile') or {}
        entry = host.get('entry')
        if not entry:
            continue
        module = entry['packageId']
        factories = host['rootFactories']
        ids = [f['packageId'] for f in factories]
        parts = module.split('/')
        if (not all(p and p not in ('.', '..') for p in parts) or '\\' in module
                or module not in ids or len(ids) != len(set(ids))
                or not (row['localPath'] == module or row['localPath'].endswith('/' + module))):
            continue
        raw = item['files'][item['report']['sourcePath']]
        span = entry['sourceBytes']
        if sha(raw[span['start']:span['end']]) != entry['sha256']:
            raise ValueError('Source package entry bytes changed')
        matches.append((row, item, host))
    if len(matches) != 1:
        return dict(status='pending', reason='SOURCE_PACKAGE_ENTRY_UNRESOLVED',
                    sourceScene=scene['sourceId'], matchingEntries=len(matches))
    row, item, host = matches[0]
    prefix = item['report']['draftRoot'] + '/'
    root = 'Assets/Game/Scripts/SourcePackage'
    writes = {root + '/Generated/' + p[len(prefix):]: data for p, data in item['files'].items()
              if p.startswith(prefix) and p.endswith('.cs')}
    if (not writes or any(re.search(rb'(?m)^\s*#error\b', body) for body in writes.values())):
        return dict(status='pending', reason='SOURCE_PACKAGE_CSHARP_INCOMPLETE',
                    sourceScene=scene['sourceId'], sourceSha256=row['sha256'])
    assembly = 'GreaRecovery.SourcePackage'
    from grea.recovery.targets.unity import FRAMEWORK_REFERENCES
    # The engine services build on the standard framework (com.grea.framework), which every exported project embeds.
    writes[root + '/' + assembly + '.asmdef'] = encoded(dict(name=assembly, references=FRAMEWORK_REFERENCES))
    writes[root + '/csc.rsp'] = b'-r:Microsoft.CSharp.dll\n-nowarn:0162\n'
    template = Path(__file__).parents[1] / 'targets/SourcePackageStartup.cs'
    # Keep the store stable across source updates and separate unrelated applications.
    storage_id = sha((identity.get('appId') or (str(scene['sourceId']) + '/' + host['entry']['packageId'])).encode())[:24]
    from .creator_runtime_module import launch_document
    constants = dict(LAUNCH_DOCUMENT=json.dumps(launch_document(rows)), NAMESPACE=host['namespace'], ADAPTER=host['valueAdapter'], PROFILE=host['targetClass'],
                     PACKAGE=json.dumps(host['entry']['packageId']), STORAGE=json.dumps(storage_id),
                     SOURCE_HASH=json.dumps(row['sha256']), SCENE_PATH=json.dumps(scene['path']),
                     REGISTER='\n'.join('            V.DefineModule(' + json.dumps(f['packageId']) +
                              ', (object)' + f['targetClass'] + '.Create());' for f in host['rootFactories']))
    from grea.recovery.pipeline import package_engine_api
    engine_files, constants['ENGINE_API'], engine_api = package_engine_api.install(item, drafts, host, UNITY_NODE_PATHS,
        bind_unity_viewport=True, bind_unity_components=True)
    constants['COMPONENT_TYPES'] = creator_component_types.registrations('24', sort_queue=engine_api.get('unitySortQueue24', False))
    input_view = engine_api.get('unityInputViewport', False)
    design = bool(engine_api.get('unityDesignResolution'))
    constants['DESIGN_RESOLUTION'] = 'true' if design else 'false'
    constants['INPUT_VIEW'] = ('                SourceEngineInput.Open(Host.ScreenCanvas, false, CreatorCanvasProjection.Apply);' if design
                               else '                SourceEngineInput.Open(Host.ScreenCanvas);' if input_view else '')
    constants['INPUT_RESIZE'] = '            SourceEngineInput.SyncViewport();' if input_view else ''
    assets, asset_register, bundle_receipt = creator_asset_packages.install('24', host, rows, spool, configs, scene=scene, project=project)
    animation_files, animation_register, playback = creator_animation_playback.install('24', host)
    render_files, render_register = creator_component_types.render_module('24',host)
    writes.update(render_files)
    asset_register += '\n' + render_register
    writes.update(animation_files)
    writes[SHADERS+'Mask/CreatorMaskAlpha.shader'] = (creator_component_types.ROOT/'targets/materials/creator_mask/CreatorMaskAlpha.shader').read_bytes()
    writes.update(assets)
    constants['ANIMATION'] = animation_register + '\n                CreatorAnimationPlayback.Open("24");'
    constants['ASSETS'] = asset_register + '\n                CreatorAssetPackages.Open("24", Host, id => (object)V.RequireModule(id,null));'
    native_sources = [*creator_node_hierarchy.templates('24'), *creator_system.templates('24'), 'CreatorAssetPackages.cs', 'CreatorLoadedAssets.cs', 'CreatorRuntimeTexture.cs', 'CreatorRenderTextures.cs', 'CreatorRuntimeFrames.cs', 'Creator24Texture.cs',
                      'CreatorRenderOutput.cs', 'CreatorLaunchLocation.cs', 'CreatorAnimationPlayback.cs', 'CreatorAnimationCurves.cs', 'NativeEulerAnimation.cs', 'CreatorNetworkValues.cs',
                      'CreatorHttpRequests.cs', 'CreatorWebSockets.cs', 'Creator24AudioEngine.cs', 'SourceComponentTimers.cs', 'CreatorLocalStorage.cs']
    if input_view:
        native_sources.append('SourceEngineInput.cs')
    for filename in native_sources:
        native = template.with_name(filename).read_text()
        for name in ('NAMESPACE', 'ADAPTER', 'PROFILE'):
            native = native.replace('@@' + name + '@@', constants[name])
        writes[root + '/Unity/' + filename] = native.encode()
    for name in ('RecoveredSourceNode', 'SourceSceneLifecycle', 'Creator24Scheduler', 'Creator24Director', 'CreatorFieldSnapshots', 'SourceComponentViews', 'CreatorCanvasProjection', 'CreatorWidget', 'CreatorComponentTypes', 'Creator24CollisionManager',
                 'CreatorFrameImage', 'CreatorSpriteMaterial', 'CreatorSpineMaterial', 'CreatorSubtreeCamera', 'CreatorCamera24', 'CreatorCustomGraphic', 'CreatorComponentState', 'CreatorComponentVisuals', 'CreatorRichMarkup', 'CreatorComponentControls', 'CreatorComponentMedia', 'CreatorDrawing', 'CreatorMaskShape', 'CreatorSpinePlayback', 'CreatorAuthored'):
        body = template.with_name(name + '.cs').read_text()
        if name == 'CreatorAuthored':
            body = creator_component_types.authored_template(body)
        for key in ('NAMESPACE', 'ADAPTER', 'PROFILE', 'COMPONENT_TYPES'):
            body = body.replace('@@' + key + '@@', constants[key])
        writes['Assets/Game/Scripts/Domain/' + name + '.cs'] = body.encode()
    writes['Assets/Game/Editor/Conversion/SourceComponentImporter.cs'] = template.with_name('SourceComponentImporter.cs').read_bytes()
    writes.update(engine_files)
    body = template.read_text()
    for k, v in constants.items():
        body = body.replace('@@' + k + '@@', v)
    writes['Assets/Game/Scripts/Domain/SourcePackageStartup.cs'] = body.encode()
    # The recovered uGUI scene and Creator input bridge use Unity's Input Manager.
    writes['ProjectSettings/ProjectSettings.asset'] = (
        '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!129 &1\nPlayerSettings:\n'
        '  m_ObjectHideFlags: 0\n  serializedVersion: 30\n  companyName: GreaRecovery\n'
        '  productName: Recovered-' + storage_id + '\n  activeInputHandler: 0\n'
        '  apiCompatibilityLevelPerPlatform:\n    Standalone: 3\n').encode()
    from grea.recovery.layout import standard
    from grea.recovery.pipeline.export_plan import read_import_instruction
    from grea.recovery.sources.launch_scene import import_instruction
    from grea.recovery.io import stage_manifest
    manifest = stage_manifest(project)
    instruction, plan_hash = read_import_instruction(project, manifest, standard.locate(manifest, 'importPlan'))
    launch = import_instruction(instruction)
    scene_plan = 'Analysis/Launch/source-scene-plan.json' if launch else None
    if launch:
        writes[scene_plan] = encoded(dict(launch, wholeImportPlanSha256=plan_hash))
    from grea.recovery.code.js.typed_decisions import lower, REPORT
    code_index = project / 'Analysis/Code/code-index.json'
    regions = json.loads(code_index.read_bytes())['modules'] if code_index.is_file() else []
    native_decisions = lower(writes, item['files'][item['report']['sourcePath']], row['path'], item['report'], regions)
    from grea.recovery.code.js import component_callbacks
    if host['targetClass'].endswith('Cocos24Registration'):
        from .business_scripts import Layout
        layout = Layout(regions, row['path'])
        from grea.recovery.code.js import native_fields, native_methods
        origin = row.get('originalSha256', row['sha256']), row.get('originalSpan')
        converted = frozenset(m['start'] for c in (native_fields.source_owners(project, *origin) or {}).get('classes', [])
                              for m in c.get('methods', []))
        component_callbacks.lower(writes, item['files'][item['report']['sourcePath']], host, item['report'], native_decisions,
                                  placement=layout.operation_namespace, converted=converted)
        owners = native_fields.emit(writes, project, host, *origin)
        # Converted methods: the host drafts keep only a forward to the component that now owns the method.
        native_methods.lower(writes, (owners or {}).get('classes', []), host)
        # Data tables: each source decode now also rebuilds the C# table of the same shape (batch 4).
        from grea.recovery.code.js import data_tables
        tables, table_gaps, dispatchers = data_tables.lower(writes, item['files'][item['report']['sourcePath']],
                                                            host['namespace'] + '.' + host['valueAdapter'])
        writes = layout.project(writes)
        writes.update(data_tables.files(tables, dispatchers))
        if tables or table_gaps:
            writes[data_tables.REPORT] = encoded(data_tables.report(tables, table_gaps, dispatchers))
    for path, data in writes.items():
        target = inside(project, path)
        if target.exists() and fingerprint(target) != sha(data):
            raise ValueError('Source package file already exists: ' + path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    creator_asset_packages.enable_image_module(project)
    guide = project / 'Docs/START-HERE.md'
    from grea.recovery.layout.records import add_note
    guide.write_bytes(add_note(guide.read_bytes() if guide.exists() else b'',
        '桌面版 Player：生成的 SourcePackage 程序集会在第一个场景之前运行原游戏的入口，原文件和调用位置见 `manifest.json` 的 '
        '`sourceStartup`。导入后构建已启用的场景即可运行；Player 日志会记下入口和第一次停下的位置。'))
    if scene_plan:
        guide.write_bytes(add_note(guide.read_bytes(),
            '只导入启动场景：复制一份工程，用 Unity 批处理运行 `-batchmode -projectPath <副本> -executeMethod '
            'Grea.GreaRecoveryImporter.ImportLaunchSceneBatch`，保存后的结果见 `Analysis/Readback/launch-scene-readback.json`。'))
    return dict(status='installed', sourceScene=scene['sourceId'], scenePath=scene['path'],
                sourceMember=row['path'], sourceSha256=row['sha256'], entry=host['entry'],
                assembly=assembly, nativeDecisions=dict(report=REPORT, methods=native_decisions['nativeMethods']), animationPlayback=playback, bundleCache=bundle_receipt, hostProfile=host['name'], engineApi=engine_api, generatedSources=sum(p.endswith('.cs') and '/Generated/' in p for p in writes),
                launchImportPlan=scene_plan, componentLifecycle='source-registered-creator-2.4',
                rootFactories=host['rootFactories'], runtimeValidation='not_run')
