"""Install Creator 38 System modules and SDK-backed API methods into the default Unity player."""
import json
from collections import Counter
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.code.js.code_host_tween import PATHS as TWEEN_PATHS
from grea.recovery.io import encoded, inside, sha
from . import creator_component_types, creator38_modules, creator38_generators, creator_api_families, creator_package_surface, creator_node_hierarchy, creator_asset_packages, creator_animation_playback, creator_system, creator_member_evidence
from .creator_runtime_module import VIEW_PATHS, compile_unit, launch_document, viewport
from grea.recovery.pipeline.content_package import SHADERS

TARGETS = Path(__file__).parents[1]/'targets'
ROOT = 'Assets/Game/Scripts/SourcePackage'
ASSEMBLY = 'GreaRecovery.SourcePackage'
VALUE_TYPES = ('Vec2','Vec3','Vec4','Quat','Size','Rect','Mat4','Color')
HOST_PATHS = {'cc.'+key for key in (*VALUE_TYPES,'v2','v3','v4','quat','size','rect','mat4','screen','view','cclegacy','legacyCC','_RF','_decorator')}
HOST_PATHS.add('cc.Size.prototype.clone')
HOST_PATHS.update(('cc.isDisplayStats','cc.setDisplayStats'))
HOST_PATHS.update(('cc.screen.windowSize','cc.screen.devicePixelRatio'))
HOST_PATHS.update(('cc.EventTarget', *('cc.EventTarget.prototype.'+key for key in
                   ('on','once','off','hasEventListener','targetOff','removeAll','emit','clear','_registerOffCallback'))))
HOST_PATHS.update(('cc.Enum','cc.Enum.update','cc.Enum.isEnum','cc.Enum.getList','cc.color','cc.Color.prototype.fromHEX','cc._decorator.type',
                   'cc.Integer','cc.CCInteger','cc.Float','cc.CCFloat','cc.Boolean','cc.CCBoolean','cc.String','cc.CCString'))
HOST_PATHS.update(('cc.director.loadScene','cc.director.runSceneImmediate','cc.Director.EVENT_BEFORE_SCENE_LOADING'))
HOST_PATHS.update(('cc.game.frameRate','cc.game.frameTime','cc.game.setFrameRate','cc.game.getFrameRate'))
HOST_PATHS.update(('cc.Director.instance','cc.director.getScheduler','cc.director.setScheduler','cc.Scheduler',
                   'cc.Scheduler.enableForTarget','cc.macro.REPEAT_FOREVER'))
HOST_PATHS.update((*TWEEN_PATHS, 'cc.easing.elasticOutIn', 'cc.tweenProgress',
                   'cc.tweenProgress.bezier', 'cc.tweenProgress.catmullRom'))


def wrapper(name, expression):
    q = json.dumps(name)
    return ('define('+q+',function(require,module){module.exports='+expression+';});\nrequire('+q+');\n').encode()


def common_runtime():
    with TemporaryDirectory(prefix='grea-creator38-') as temp:
        path = Path(temp).resolve()/'exports.js'
        path.write_bytes((TARGETS/'Creator38Exports.js').read_bytes())
        draft = prepare(path,host_profile='cocos-2.4-registration')
    prefix = draft['report']['draftRoot']+'/'
    host = draft['report']['hostProfile']
    files = {ROOT+'/Creator38/'+p[len(prefix):]: data for p,data in draft['files'].items()
             if p.startswith(prefix) and p.endswith('.cs')}
    factory, = host['rootFactories']
    register = ['            V.DefineModule("grea/creator38/exports", (object)'+host['namespace']+'.'+factory['targetClass']+'.Create());']
    return host,files,register


def install(project,rows,spool,*,configs,remote_assets=()):
    modules,entries,providers,packages,uses,possible,files,faults,resolution,containers = creator38_modules.sources(rows,spool)
    startup_scripts = creator38_modules.startup_scripts(rows,spool,containers)
    for item in startup_scripts:
        item['status'] = 'not_installed'
    native,methods,scheduled,provider_reports = set(), {}, {}, []
    installed, installed_containers, verified_containers, failed_containers = set(), set(), set(), set()
    status = 'pending'
    bootstrap = None
    bundle_receipt = playback = None
    generator_report = dict(provider=None, units=[])
    canonical={key:creator38_modules.resolve_commonjs(key,'') for key in containers}
    identity_counts=Counter(canonical.values())
    unique_containers={path:key for key,path in canonical.items() if identity_counts[path]==1}
    blocked_containers={key:('reserved runtime module identity' if path.startswith('grea/') else 'ambiguous normalized CommonJS identity')
                        for key,path in canonical.items() if path.startswith('grea/') or identity_counts[path]>1}
    has_sources=bool(modules or any('cocos-js' not in PurePosixPath(path).parts for path in canonical.values()))
    if has_sources:
        if not providers:
            providers = creator38_modules.sdk_provider()
        if not providers:
            faults.append(dict(reason='No package engine or Creator 38 SDK found for source method projection',
                               sdkEnvironment='GREA_CREATOR38_ENGINE'))
        methods,ambiguous = creator38_modules.method_index(providers)
        for row,doc in providers:
            provider_reports.append(dict(path=row['path'],sha256=doc['sourceSha256'],version=row.get('version'),
                provider='creator38-sdk' if row.get('sdk') else 'source-package',modules=len(doc['modules']),
                extractedMethodCandidates=len(doc['candidates'])))
        faults.extend(dict(path=path,reason='ambiguous public method') for path in ambiguous)
        host,runtime,register = common_runtime()
        files.update(runtime)
        def unit(name,data,folder,*,generators=False,provenance=()):
            lowered = None
            if generators:
                if generator_report['provider'] is None:
                    info = creator38_generators.provider()
                    if info is None:
                        raise ValueError('Generator lowering requires a Babel provider; set GREA_BABEL_MODULES')
                    for runtime_name,runtime_data in creator38_generators.runtime_files(info):
                        unit(runtime_name,runtime_data,'GeneratorRuntime/'+sha(runtime_name.encode())[:24])
                    for key,filename in (('babelLicense','Babel-MIT.txt'),('regeneratorLicense','Regenerator-MIT.txt')):
                        raw=(info['root']/info['paths'][key]).read_bytes()
                        if sha(raw)!=info['hashes'][key]: raise ValueError('Babel license changed during conversion')
                        files['Licenses/'+filename]=raw
                    for key in ('runtimeSource','typeofSource'):
                        raw=(info['root']/info['paths'][key]).read_bytes()
                        if sha(raw)!=info['hashes'][key]: raise ValueError('Babel runtime source changed during conversion')
                        files['SourceRecovery/Code/ThirdParty/Babel/'+sha(raw)+'.js']=raw
                    generator_report['provider']=dict(path=str(info['root']),versions=info['versions'],sha256=info['hashes'])
                else:
                    info = creator38_generators.provider()
                    if info is None or info['hashes'] != generator_report['provider']['sha256']:
                        raise ValueError('Babel provider changed during conversion')
                original=data
                data,mapping=creator38_generators.lower(original,info)
                digest=sha(original)
                base=creator_package_surface.ROOT+'/Generators/'+digest
                files[base+'.input.js']=original
                files[base+'.js']=data
                files[base+'.map.json']=encoded(mapping)
                lowered=dict(id=name,status='lowered',sources=list(provenance),inputSha256=digest,outputSha256=sha(data),input=base+'.input.js',
                    transformed=base+'.js',sourceMap=base+'.map.json',sourceMapSha256=sha(files[base+'.map.json']))
                generator_report['units'].append(lowered)
            emitted,registration = compile_unit(data,name,host,'Creator38/'+folder)
            files.update(emitted)
            register.append(registration)
            if lowered is not None: lowered['status']='compiled'
        def call(name, receiver):
            return '                V.CallFunction((object)V.RequireModule('+json.dumps(name)+', null), V.Undefined, '+receiver+');'

        unit('grea/creator38/modules',(TARGETS/'Creator38Modules.js').read_bytes(),'Modules')
        unit('grea/creator38/director',(TARGETS/'Creator38Director.js').read_bytes(),'Director')
        unit('grea/creator38/scheduler',(TARGETS/'Creator38Scheduler.js').read_bytes(),'Scheduler')
        unit('grea/creator38/event-target',(TARGETS/'Creator38EventTarget.js').read_bytes(),'EventTarget')
        unit('grea/creator38/value-exports',(TARGETS/'Creator38ValueExports.js').read_bytes(),'ValueExports')
        service,binding = viewport(host)
        files.update(service)
        register.append(binding)
        native = creator_component_types.bindings('38') | creator_api_families.WIDGET_PATHS | {'cc.Widget.prototype.alignFlags', 'cc.Widget.prototype.setDirty'} | HOST_PATHS | VIEW_PATHS | creator_animation_playback.bindings('38') | creator_node_hierarchy.bindings('38') | creator_asset_packages.bindings('38') | creator_system.bindings('38')
        init,register_modules = [],[]
        # Declare intermediate class objects before assigning exact method bodies. A source
        # constructor whose state is unknown still raises a missing-host error on construction.
        methods = {key: value for key,value in methods.items() if key not in native}
        paths = sorted(methods)
        def emit_methods(batch,label):
            name = 'grea/creator38/api/'+label
            body = 'function(cc){\n'+'\n'.join(p+'='+methods[p]['code']+';' for p in batch)+'\n}'
            try:
                unit(name,wrapper(name,body),'API/'+label)
            except ValueError as error:
                if len(batch)==1:
                    method=methods.pop(batch[0])
                    faults.append(dict(path=batch[0],location=method['valueEvidence'],reason=str(error)))
                else:
                    middle=len(batch)//2
                    emit_methods(batch[:middle],label+'a')
                    emit_methods(batch[middle:],label+'b')
                return
            init.extend('                V.DeclareHostPath('+json.dumps(p)+', true);' for p in batch)
            init.append(call(name,'Exports'))
        for offset in range(0,len(paths),24):
            emit_methods(paths[offset:offset+24],str(offset))
        def compile_container(key):
            if key in installed_containers:
                return True
            if key in failed_containers:
                return False
            item = containers[key]
            if key in blocked_containers:
                failed_containers.add(key)
                faults.append(dict(container=key, path=item['path'], location=item['declaration'], reason=blocked_containers[key]))
                return False
            try:
                code = (item['code']+';\nrequire('+json.dumps(key)+');\n').encode()
                unit(key,code,'CommonJS/'+sha(key.encode())[:24],generators=bool(item.get('generatorCount')),
                     provenance=[dict(container=key,path=item['path'],sourceSha256=item['sourceSha256'],declaration=item['declaration'])])
            except ValueError as error:
                failed_containers.add(key)
                faults.append(dict(container=key, path=item['path'], location=item['declaration'], reason=str(error)))
                return False
            installed_containers.add(key)
            return True
        def ensure_container(key, active, pending=None):
            root = pending is None
            if root:
                pending = set()
            key = unique_containers.get(creator38_modules.resolve_commonjs(key,''),key)
            if key in verified_containers or key in active:
                return True
            item = containers.get(key)
            if not item:
                faults.append(dict(container=key, reason='required CommonJS container not found'))
                return False
            if item.get('dynamicRequires'):
                faults.append(dict(container=key, path=item['path'], reason='dynamic CommonJS requirement cannot be resolved statically'))
                return False
            active.add(key)
            ready = all(ensure_container(creator38_modules.resolve_commonjs(r['request'],key),active,pending) for r in item['requires'])
            active.remove(key)
            if not ready:
                return False
            if not compile_container(key):
                return False
            pending.add(key)
            if root:
                verified_containers.update(pending)
            return True
        groups = {}
        for key,m in sorted(modules.items()):
            if m.get('unsupportedCaptures') and not m.get('registrationOnly'):
                faults.append(dict(module=key,path=m['path'],location=m['factory'],
                                   reason='unsupported container lexical captures',captures=m['unsupportedCaptures']))
                continue
            captured = bool(m.get('captures')) and not m.get('registrationOnly')
            group = ('container',m['container']) if captured else ('module',key)
            groups.setdefault(group,[]).append((key,m))
        for group, items in sorted(groups.items()):
            bindings = {}
            for _,m in items:
                for capture in m.get('captures',[]) if not m.get('registrationOnly') else []:
                    target = creator38_modules.resolve_commonjs(capture['request'],m['container'])
                    bindings.setdefault(capture['name'],set()).add(target)
            if any(len(targets)!=1 for targets in bindings.values()):
                faults.append(dict(container=group[1],reason='conflicting container lexical captures'))
                continue
            targets = {name:next(iter(values)) for name,values in bindings.items()}
            if not all(ensure_container(target,set()) for target in targets.values()):
                for key,m in items:
                    faults.append(dict(module=key,path=m['path'],location=m['factory'],
                                       reason='captured CommonJS requirement could not be installed'))
                continue
            name = 'grea/creator38/source/'+sha((group[0]+'\0'+group[1]).encode())[:24]
            prefix = ''.join('var '+key+'=require('+json.dumps(target)+');' for key,target in sorted(targets.items()))
            calls = []
            for key,m in sorted(items,key=lambda pair:pair[1]['registration']['start']):
                arguments = ','.join([json.dumps(key),json.dumps(m['dependencies']),json.dumps(m['resolved']),m['code']])
                calls.append('loader.add('+arguments+');')
            try:
                unit(name,wrapper(name,'function(loader){'+prefix+''.join(calls)+'}'),'Source/'+name.rsplit('/',1)[1],
                     generators=any(m.get('generatorCount') and not m.get('registrationOnly') for _,m in items),
                     provenance=[dict(module=key,path=m['path'],sourceSha256=m['sourceSha256'],factory=m['factory']) for key,m in items])
            except ValueError as error:
                for key,m in items:
                    faults.append(dict(module=key,path=m['path'],location=m['factory'],reason=str(error)))
                continue
            installed.update(key for key,_ in items)
            register_modules.append(call(name,'Modules'))

        for item in startup_scripts:
            key = item.get('id')
            if key and ensure_container(key,set()):
                item['status'] = 'compiled'
            else:
                item['status'] = 'pending'
                faults.append(dict(path=item['settingsPath'], script=item['request'],
                                   reason='startup CommonJS script could not be installed'))

        # Compile every independently identified project wrapper into the shared
        # runtime, including currently unreachable or dynamically required code.
        # Registration is lazy: only the original startup/dependency path calls it.
        # Engine provider containers are covered by the engine adapter instead.
        for key in sorted(containers):
            if 'cocos-js' not in PurePosixPath(canonical[key]).parts:
                compile_container(key)

        def reachable(key,seen):
            if key=='cc' or key in seen: return True
            if key not in installed: return False
            seen.add(key)
            return all(reachable(child,seen) for child in modules[key]['resolved'])
        for e in entries:
            key = e['id']
            if e.get('kind') == creator38_modules.COMMONJS_ENTRY:
                if not e.get('blockedReason') and ensure_container(key,set()):
                    scheduled[(creator38_modules.COMMONJS_ENTRY,key)] = 'V.RequireModule('+json.dumps(key)+', null);'
            elif reachable(key,set()) and key!='cc':
                scheduled[('system',key)] = 'Run('+json.dumps(key)+');'
            else:
                faults.append(dict(path=e['path'],entry=key,reason='missing entry or static dependency'))
        assets, asset_register, bundle_receipt = creator_asset_packages.install('38', host, rows, spool, configs, modules=installed,remote_assets=remote_assets,project=project)
        animation_files, animation_register, playback = creator_animation_playback.install('38',host)
        render_files, render_register = creator_component_types.render_module('38',host)
        files.update(render_files)
        register.append(render_register)
        files.update(animation_files)
        files[SHADERS+'Mask/CreatorMaskAlpha.shader'] = (creator_component_types.ROOT/'targets/materials/creator_mask/CreatorMaskAlpha.shader').read_bytes()
        register.append(animation_register)
        files.update(assets)
        register.append(asset_register)
        template = (TARGETS/'Creator38Startup.cs').read_text()
        constants = dict(LAUNCH_DOCUMENT=json.dumps(launch_document(rows)), NAMESPACE=host['namespace'],ADAPTER=host['valueAdapter'],PROFILE=host['targetClass'],
                         RESOLUTION=('                V.InvokeMember((object)V.Index(Exports,"view"),"setDesignResolutionSize", new object[] {'
                                     + ','.join(str(resolution[k]) for k in ('width','height','policy')) + '});' if resolution else ''),
                         REGISTER='\n'.join(register),ENGINE='\n'.join(init),MODULES='\n'.join(register_modules),
                         ENTRY='\n'.join('                '+statement for statement in scheduled.values()))
        for filename in ('Creator38Startup.cs','SourceEngineInput.cs','CreatorRenderOutput.cs','CreatorCanvasProjection.cs','CreatorAssetPackages.cs',
                         'CreatorLoadedAssets.cs', 'CreatorRuntimeTexture.cs', 'CreatorRenderTextures.cs', 'CreatorRuntimeFrames.cs', 'Creator38Texture.cs','CreatorLaunchLocation.cs','CreatorAnimationPlayback.cs', 'CreatorAnimationCurves.cs','NativeEulerAnimation.cs',
                         'CreatorNetworkValues.cs','CreatorHttpRequests.cs','CreatorWebSockets.cs','SourceComponentTimers.cs','CreatorLocalStorage.cs',
                         *creator_node_hierarchy.templates('38'), *creator_system.templates('38')):
            body = template if filename=='Creator38Startup.cs' else (TARGETS/filename).read_text()
            for key,value in constants.items(): body=body.replace('@@'+key+'@@',value)
            files[ROOT+'/Unity/'+filename] = body.encode()
        constants['COMPONENT_TYPES'] = creator_component_types.registrations('38')
        for filename in ('CreatorWidget.cs', 'Creator38ComponentLifecycle.cs', 'CreatorComponentTypes.cs', 'RecoveredSourceNode.cs',
                         'SourceSceneLifecycle.cs', 'CreatorFieldSnapshots.cs', 'SourceComponentViews.cs',
                         'CreatorFrameImage.cs', 'CreatorSpriteMaterial.cs', 'CreatorSpineMaterial.cs', 'CreatorSubtreeCamera.cs', 'CreatorCamera24.cs', 'CreatorCustomGraphic.cs', 'CreatorComponentState.cs', 'CreatorComponentVisuals.cs', 'CreatorRichMarkup.cs', 'CreatorComponentControls.cs', 'CreatorComponentMedia.cs', 'CreatorDrawing.cs', 'CreatorMaskShape.cs', 'CreatorSpinePlayback.cs', 'CreatorAuthored.cs'):
            body = (TARGETS/filename).read_text()
            if filename == 'CreatorAuthored.cs':
                body = creator_component_types.authored_template(body)
            for key, value in constants.items():
                body = body.replace('@@'+key+'@@', value)
            files['Assets/Game/Scripts/Domain/'+filename] = body.encode()
        from grea.recovery.targets.unity import FRAMEWORK_REFERENCES
        files[ROOT+'/'+ASSEMBLY+'.asmdef'] = encoded(dict(name=ASSEMBLY,references=['UnityEngine.UI',*FRAMEWORK_REFERENCES]))
        files[ROOT+'/csc.rsp'] = b'-r:Microsoft.CSharp.dll\n-nowarn:0162\n'
        project_settings = 'ProjectSettings/ProjectSettings.asset'
        if not (project/project_settings).exists():
            files[project_settings] = ('%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!129 &1\nPlayerSettings:\n'
                '  m_ObjectHideFlags: 0\n  serializedVersion: 30\n  companyName: GreaRecovery\n'
                '  productName: Creator38-'+sha(encoded(sorted(modules)))[:20]+'\n  activeInputHandler: 0\n'
                '  apiCompatibilityLevelPerPlatform:\n    Standalone: 3\n').encode()
        if scheduled and not (project/'ProjectSettings/EditorBuildSettings.asset').exists():
            # A code-only entry still needs an enabled Unity scene for standalone builds.
            # A recovered scene may replace this host in the normal native import.
            from grea.recovery.targets.unity import guid
            bootstrap = 'Assets/Game/Scenes/Creator38Entry.unity'
            scene_guid = guid('creator38',bootstrap)
            files[bootstrap] = (b'%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
                b'--- !u!1660057539 &9223372036854775807\nSceneRoots:\n  m_ObjectHideFlags: 0\n  m_Roots: []\n')
            files[bootstrap+'.meta'] = ('fileFormatVersion: 2\nguid: '+scene_guid+'\nDefaultImporter:\n'
                '  externalObjects: {}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n').encode()
            files['ProjectSettings/EditorBuildSettings.asset'] = ('%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
                '--- !u!1045 &1\nEditorBuildSettings:\n  m_ObjectHideFlags: 0\n  serializedVersion: 2\n  m_Scenes:\n'
                '  - enabled: 1\n    path: '+bootstrap+'\n    guid: '+scene_guid+'\n  m_configObjects: {}\n').encode()
        if not list(project.glob('Assets/**/RecoveredSourceScene.cs')):
            files['Assets/Game/Scripts/Domain/RecoveredSourceScene.cs'] = (TARGETS/'RecoveredSourceScene.cs').read_bytes()
        files['Assets/Game/Editor/Conversion/SourceComponentImporter.cs'] = (TARGETS/'SourceComponentImporter.cs').read_bytes()
        status = 'installed' if scheduled else 'modules_installed_entry_pending'
    records = [dict(path=key,uses=sum(origins.values()),sources=dict(origins),
                    conversion='unity_binding' if key in native else 'source_definition' if key in methods else 'pending')
               for key,origins in sorted(uses.items())]
    family_data,family_summary = creator_api_families.inventory(records,possible,packages,[],methods,native,(),(),baseline='3.8')
    files[creator_api_families.INDEX] = family_data
    index = dict(path=creator_package_surface.INDEX, baseline='3.8', baselineId='38', references=sum(m['uses'] for m in records),
                 memberExpressions=len(records),sourceModuleCount=len(modules),sourceMethods=len(methods),apiFamilies=family_summary)
    index['memberEvidence'] = creator_member_evidence.attach('38', records, packages, files, lambda digest: (spool/digest).read_bytes(), native_probe=has_sources)
    files[creator_package_surface.INDEX] = encoded(dict(schemaVersion=1,summary=index,sources=packages,members=records,
                                        possibleMembers=creator_member_evidence.possible_members(possible)))
    if has_sources:
        files.update(creator_member_evidence.editor_probe(host, '38', files[creator_package_surface.INDEX]))
    scheduled_ids = [key for _,key in scheduled]
    files[creator38_modules.MODULES] = encoded(dict(schemaVersion=1,baseline='3.8',providers=provider_reports,
        modules=[{k:v for k,v in m.items() if k!='code'} for _,m in sorted(modules.items())],
        containers=[dict({k:v for k,v in m.items() if k!='code'},
                         compilation='compiled' if key in installed_containers else 'blocked' if key in blocked_containers else 'engine_provider' if 'cocos-js' in PurePosixPath(canonical[key]).parts else 'pending',
                         dependencyValidation='verified_static' if key in verified_containers else 'not_run')
                    for key,m in sorted(containers.items())],
        generatorLowering=generator_report,startupScripts=startup_scripts,sourceEntries=entries,
        scheduledEntries=scheduled_ids, designResolution=resolution, methods={p:{k:v for k,v in m.items() if k!='code'} for p,m in methods.items()},pending=faults))
    for relative,data in files.items():
        target = inside(project,relative)
        if target.exists() and sha(target.read_bytes()) != sha(data):
            raise ValueError('Creator 38 generated file already exists: '+relative)
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
    if bundle_receipt:
        creator_asset_packages.enable_image_module(project)
    entry_kinds = {e.get('kind') for e in entries}
    if entry_kinds == {'bundle-prerequisite'}:
        scope = 'preloaded_bundle_scripts'
    elif entry_kinds == {creator38_modules.COMMONJS_ENTRY}:
        scope = 'explicit_commonjs_entry'
    else:
        scope = 'explicit_module_entries'
    return dict(status=status,baselineId='38',startupScope=scope,assembly=ASSEMBLY if has_sources else None,entries=scheduled_ids,
                modules=len(modules),compiledModules=len(installed),
                compiledContainers=len(installed_containers),
                startupScripts=dict(total=len(startup_scripts),compiled=sum(i['status']=='compiled' for i in startup_scripts)),
                bundleCache=bundle_receipt,animationPlayback=playback,engineMethods=len(methods),bootstrapScene=bootstrap,evidence=creator38_modules.MODULES,
                declaredOnlyEngineTypes=['cc.MeshRenderData','cc.RenderData'] if has_sources else [],runtimeValidation='not_run'),index
