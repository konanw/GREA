"""Bind recovered bundle configuration and script identities to the default Unity player."""
import json
from pathlib import Path, PurePosixPath

from grea.recovery.io import encoded, sha
from grea.recovery.sources.engine_facts import inspect
from .creator_package_surface import analyze
from .creator_runtime_module import compile_unit

TARGETS = Path(__file__).parents[1] / 'targets'
from .content_package import enable as enable_content
# The source asset manager's configuration: package settings and one manifest per bundle, named after it.
PACKAGE_CONFIG = 'Assets/Game/Content/Config/ResourcePackages/'
RESOURCE = PACKAGE_CONFIG + 'Bundles/'
SETTINGS = PACKAGE_CONFIG + 'PackageSettings.json'
REMOTE_IMAGES = 'Assets/Game/Content/Images/Remote/'
REMOTE_DATA = 'Assets/Game/Content/Data/Remote/'
REPORT = 'Analysis/Code/Creator/bundle-cache.json'
CACHE = ('add','get','has','remove','clear','forEach','find','count','destroy')
BUNDLE = ('name','deps','base','init','get','getAssetInfo','getInfoWithPath','getDirWithPath','getSceneInfo','_destroy',
          'load','preload','loadDir','preloadDir','loadScene','preloadScene','release','releaseAll','releaseUnusedAssets')


def bindings(baseline):
    paths = {'cc.AssetManager.Cache','cc.AssetManager.Bundle','cc.AssetManager.BuiltinBundleName','cc.resources',
             'cc.assetManager.bundles','cc.assetManager.assets','cc.assetManager._files','cc.assetManager.getBundle',
             'cc.assetManager.removeBundle','cc.assetManager.loadBundle','cc.assetManager.main','cc.assetManager.resources'}
    for member in (*CACHE, *(('map',) if baseline=='38' else ())):
        paths.update(path+'.'+member for path in ('cc.AssetManager.Cache.prototype','cc.assetManager.bundles','cc.assetManager.assets','cc.assetManager._files'))
    paths.update('cc.AssetManager.Bundle.prototype.'+key for key in BUNDLE)
    paths.update('cc.resources.'+key for key in BUNDLE)
    paths.update('cc.loader.'+key for key in ('onProgress','loadRes','loadResArray','loadResDir','getItem',
                 'getRes','getResCount','releaseRes','releaseAsset','releaseAll'))
    paths.add('cc.EffectAsset')
    paths.update('cc.assetManager.'+key for key in ('loadAny','preloadAny','loadRemote','releaseAsset','releaseAll','releaseUnusedAssets'))
    paths.update('cc.assetManager.downloader.'+key for key in ('register','download','_downloaders','bundleVers',
                 'downloadDomImage','limited','appendTimeStamp','maxConcurrency','maxRetryCount','maxRequestsPerFrame','retryInterval'))
    paths.update(('cc.assetManager.parser.register','cc.assetManager.parser.parse','cc.assetManager.factory.register',
                  'cc.assetManager.factory.create','cc.assetManager._parsed'))
    if baseline=='24': paths.update(('cc.assetManager.internal','cc.assetManager.postLoadNative'))
    else:
        paths.update(('cc.AssetManager.Bundle.prototype.config','cc.assetManager.downloader.handlers'))
        paths.update(('cc.BufferAsset','cc.BufferAsset.prototype.buffer','cc.BufferAsset.prototype._nativeAsset'))
        paths.update('cc.EffectAsset.'+key for key in ('register','remove','get','getAll','isLayoutValid','setLayoutValid'))
        for kind, members in [('Downloader', ('register','download','handlers')), ('Parser', ('register','parse'))]:
            service = 'cc.AssetManager.' + kind
            paths.update((service, service + '.instance'))
            for member in members:
                paths.update((service + '.prototype.' + member, service + '.instance.' + member))
    common = ('getPixelFormat','setFilters','setWrapMode','destroy')
    uploads = ('initWithData','getImpl','update') if baseline=='24' else ('reset','uploadData','getGFXTexture')
    paths.update(('cc.Texture2D','cc.RenderTexture','cc.SpriteFrame'))
    render_methods = ('initWithSize','readPixels') if baseline=='24' else ('initialize','reset','resize','readPixels','getGFXTexture','destroy','window')
    frame_members = ('setTexture','getTexture','getRect','getOriginalSize','setFlipX','setFlipY') if baseline=='24' else ('texture','rect','flipUVX','flipUVY')
    paths.update('cc.RenderTexture.prototype.'+key for key in render_methods)
    paths.update('cc.SpriteFrame.prototype.'+key for key in frame_members)
    if baseline=='24':
        paths.update('cc.RenderTexture.DepthStencilFormat.'+key for key in ('RB_FMT_D16','RB_FMT_S8','RB_FMT_D24S8'))
    else:
        paths.add('cc.TextureBase')

    paths.update('cc.Texture2D.prototype.'+key for key in (*common,*uploads))
    for group, keys in [('PixelFormat', ('A8','RGB888','RGBA8888','RGBA32F')), ('Filter', ('NEAREST','LINEAR')), ('WrapMode', ('REPEAT','MIRRORED_REPEAT','CLAMP_TO_EDGE'))]:
        paths.update('cc.Texture2D.'+group+'.'+key for key in keys)
    return paths


def preload24(settings, rows, spool, scene_bundle):
    # The stock Creator 2.4 adapter loads the start-scene bundle last. An adapter
    # shipped with the game may publish a different explicit order.
    standard = ['internal']
    if settings.get('hasResourcesBundle'):
        standard.append('resources')
    standard.append('main')
    if settings.get('hasStartSceneBundle'):
        standard.append('start-scene')
    orders = set()
    for digest in {r['sha256'] for r in rows if r['category'] == 'Code' and r['suffix'] == '.js'}:
        raw = (spool/digest).read_bytes()
        if not all(token in raw for token in (b'BuiltinBundleName', b'loadBundle', b'hasResourcesBundle')):
            continue
        try:
            plans = analyze('creator24-bundle-preload.cjs', raw)
        except ValueError:
            continue
        for plan in plans:
            orders.add(tuple(step['name'] for step in plan if not step.get('flag') or settings.get(step['flag'])))
    order = next(iter(orders)) if len(orders) == 1 else standard
    return list(dict.fromkeys([*order, scene_bundle]))


def bundle_settings(baseline, rows, spool, scene):
    if baseline == '24':
        evidence = (scene or {}).get('settings',{})
        digest = evidence.get('scriptSha256')
        if digest:
            for row in inspect(spool/digest,include_settings=True)['settings']:
                if row['sha256']==evidence['assignmentSha256']:
                    data=row['data']
                    return data, preload24(data, rows, spool, scene['sourceId'].partition(':')[0]), evidence
        return {}, [scene['sourceId'].partition(':')[0]] if scene else [], {}
    configs=[]
    for row in rows:
        path=PurePosixPath(row['localPath'])
        if path.name.startswith('settings.') and path.suffix=='.json':
            try: data=json.loads((spool/row['sha256']).read_bytes())
            except (ValueError,UnicodeError): continue
            if isinstance(data,dict) and str(data.get('CocosEngine','')).startswith('3.'): configs.append((row,data))
    if len(configs)!=1: return {},[],{}
    row,data=configs[0]
    assets=data.get('assets')
    if assets is None and any(key in data for key in ('bundleVers','remoteBundles','server','subpackages')):
        # Earlier Creator 3 publishes downloader settings at the document root.
        # Its application script controls preload order, so do not invent one here.
        assets={key:data[key] for key in ('bundleVers','remoteBundles','server','subpackages') if key in data}
        if not isinstance(assets.get('bundleVers',{}),dict): assets['bundleVers']={}
        for key in ('remoteBundles','subpackages'):
            if not isinstance(assets.get(key,[]),list): assets[key]=[]
        if not isinstance(assets.get('server',''),str): assets['server']=''
        return assets,[],dict(path=row['path'],sha256=row['sha256'])
    if assets is None: assets={}
    if not isinstance(assets,dict): return {},[],{}
    roots=['internal'] if isinstance(data.get('engine',{}).get('builtinAssets'),list) else []
    roots.extend(v['bundle'] for v in assets.get('preloadBundles',[]) if isinstance(v,dict) and isinstance(v.get('bundle'),str))
    return assets,list(dict.fromkeys(roots)),dict(path=row['path'],sha256=row['sha256'])


def scripts24(rows,spool):
    entries={}
    for row in rows:
        if row['category']!='Code' or row['suffix']!='.js': continue
        raw=(spool/row['sha256']).read_bytes()
        if b'define(' not in raw or not (b'/index.js' in raw or b'/game.js' in raw): continue
        try: found=analyze('creator24-bundle-entries.cjs',raw)
        except ValueError: continue
        for item in found:
            body=raw[item['start']:item['end']]
            entries.setdefault(item['id'],{})[sha(body)]=(body,dict(path=row['path'],sourceSha256=row['sha256'],
                    start=item['start'],end=item['end'],sha256=sha(body)))
    return {key:next(iter(v.values())) for key,v in entries.items() if len(v)==1}


def enable_image_module(project):
    # Unity 6 exposes PNG/JPEG decoding through a built-in UPM module.
    path=project/'Packages/manifest.json'
    manifest=json.loads(path.read_bytes())
    dependencies=manifest.setdefault('dependencies',{})
    for module in ('imageconversion', 'jsonserialize', 'audio', 'physics2d', 'particlesystem'):
        dependencies.setdefault('com.unity.modules.'+module, '1.0.0')
    path.write_bytes(encoded(manifest))
    enable_content(project)


def captured_images(rows, spool, configs, catalog, output, project=None):
    """Map exact original image URLs to an imported texture: the native image with the same bytes, or a new file."""
    directories = [(PurePosixPath(c['ledgerPath']).parent,c['data']['name']) for c in configs]
    native = {}
    if project is not None and (Path(project)/'Assets/Game/Content/Images').is_dir():
        for f in (Path(project)/'Assets/Game/Content/Images').rglob('*'):
            if f.suffix.lower() in ('.png','.jpg','.jpeg') and f.is_file():
                native.setdefault(sha(f.read_bytes()), f.relative_to(project).as_posix())
    aliases, written = {}, {}
    for row in rows:
        if row['suffix'] not in ('.png','.jpg','.jpeg'): continue
        digest=row['sha256']
        if digest not in written:
            raw=(spool/digest).read_bytes()
            if not (raw.startswith(b'\x89PNG\r\n\x1a\n') or raw.startswith(b'\xff\xd8\xff')): continue
            if sha(raw)!=digest: raise ValueError('Creator image differs from source inventory')
            path=native.get(digest)
            if not path:
                name=PurePosixPath(row['localPath']).name
                path=REMOTE_IMAGES+name
                if path in output and output[path]!=raw: path=REMOTE_IMAGES+digest[:12]+'_'+name
                output[path]=raw
            written[digest]=path
        path=PurePosixPath(row['path'])
        urls={row['path'],row['localPath']}
        for directory,name in directories:
            if path.is_relative_to(directory) and name in catalog:
                urls.add(catalog[name]['base']+str(path.relative_to(directory)))
        for url in urls: aliases.setdefault(url,set()).add(written[digest])
    return {url:next(iter(ids)) for url,ids in sorted(aliases.items()) if len(ids)==1}


def install(baseline, host, rows, spool, configs, *, scene=None, modules=(), remote_assets=(), project=None):
    settings,preload,evidence=bundle_settings(baseline,rows,spool,scene)
    output, registrations, catalog, origins={},[],{},{}
    def unit(name,raw,folder):
        files,register=compile_unit(raw,name,host,folder)
        output.update(files)
        registrations.append(register)
    unit('grea/creator-assets',(TARGETS/'CreatorAssetManager.js').read_bytes(),'AssetManager')
    unit('grea/creator-asset-loading',(TARGETS/'CreatorAssetLoading.js').read_bytes(),'AssetLoading')
    unit('grea/creator'+baseline+'/assets',(TARGETS/('Creator'+baseline+'AssetManager.js')).read_bytes(),'Creator'+baseline+'/AssetManager')
    entries=scripts24(rows,spool) if baseline=='24' else {}
    rows_by_path={r['path']:r for r in rows}
    versions=settings.get('bundleVers',{})
    if not isinstance(versions,dict): versions={}
    for config in sorted(configs,key=lambda c:c['ledgerPath']):
        row=rows_by_path[config['ledgerPath']]
        data=config['data'];name=data['name']
        if name in catalog: continue
        path=PurePosixPath(row['localPath'])
        base=str(path.parent).strip('/')+'/' if path.parent!=PurePosixPath('.') else ''
        if name in settings.get('remoteBundles',[]) and settings.get('server'):
            base=settings['server'].rstrip('/')+'/remote/'+name+'/'
        elif name in settings.get('subpackages',[]): base='subpackages/'+name+'/'
        elif not base: base='assets/'+name+'/'
        digest=row['sha256']
        raw=(spool/digest).read_bytes()
        if sha(raw)!=digest: raise ValueError('Creator bundle configuration changed: '+row['path'])
        output[RESOURCE+name+'.json']=raw
        origin=dict(path=row['path'],sha256=digest)
        script=None
        if baseline=='24':
            if scene and digest==scene['configSha256']:
                script=host['entry']['packageId']
                origin['startupEntry']=script
            else:
                base_dir=str(path.parent)
                keys={base_dir+'/index.js','src/scripts/'+name+'/index.js',base_dir+'/game.js'}
                matches=sorted(k for k in keys if k in entries)
                if len(matches)==1:
                    key=matches[0];body,source=entries[key]
                    try: unit(key,body+b';\nrequire('+json.dumps(key).encode()+b');','Creator24/Bundles/'+sha(key.encode())[:16])
                    except ValueError as error: origin['scriptPending']=str(error)
                    else: script=key;origin['script']=source
        else:
            alias='virtual:///prerequisite-imports/'+name
            if alias in modules: script=alias
            elif data.get('hasPreloadScript') is False: script=''
            elif name=='internal' and not data.get('hasPreloadScript'): script=''
        version=versions.get(name)
        filename=path.name.split('.')
        if len(filename)==3 and filename[0]=='config': version=filename[1]
        catalog[name]=dict(resource=name,base=base,version=version,script=script,sourceSha256=digest)
        origins[name]=origin
    loaded=[name for name in preload if name in catalog and catalog[name]['script'] is not None]
    images=captured_images(rows,spool,configs,catalog,output,project)
    remote_buffers={};remote_sources=[]
    for item in remote_assets:
        row=rows_by_path.get(item['sourcePath'])
        if not row or row['sha256']!=item['sha256'] or item['kind']!='cc.BufferAsset':
            raise ValueError('Captured remote buffer differs from source inventory: '+item['sourcePath'])
        raw=(spool/row['sha256']).read_bytes()
        if sha(raw)!=item['sha256']:raise ValueError('Captured remote buffer changed: '+item['sourcePath'])
        resource='buffer-'+'-'.join(item['sha256'][i:i+16] for i in range(0,64,16))
        name=PurePosixPath(item['sourcePath']).name or resource
        path=REMOTE_DATA+name+'.bytes'
        if path in output and output[path]!=raw: path=REMOTE_DATA+resource+'.bytes'
        output[path]=raw
        remote_buffers[item['url']]=path
        remote_sources.append(dict(url=item['url'],sourcePath=item['sourcePath'],sha256=item['sha256'],kind=item['kind']))
    manifest=dict(configs=catalog,versions=versions,preload=loaded,images=images,
                  remoteBuffers=remote_buffers,startup=host['entry']['packageId'] if baseline=='24' else None)
    if baseline == '24' and isinstance(settings.get('groupList'), list):
        manifest['groups'] = settings['groupList']
    if baseline == '24' and isinstance(settings.get('collisionMatrix'), list):
        manifest['collisionMatrix'] = settings['collisionMatrix']
    output[SETTINGS]=encoded(manifest)
    report=dict(baseline=baseline,settings=evidence,preloaded=loaded,configs=origins,capturedImages=len(set(images.values())),
                capturedRemoteBuffers=len(remote_buffers),remoteBufferSources=remote_sources,
                scriptsPending=[k for k,v in catalog.items() if v['script'] is None])
    output[REPORT]=encoded(report)
    return output,'\n'.join(registrations),dict(path=REPORT,configs=len(catalog),preloaded=loaded,capturedRemoteBuffers=len(remote_buffers))
