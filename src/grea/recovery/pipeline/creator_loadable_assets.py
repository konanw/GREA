"""Publish runtime identities from the inspected Creator objects and their actual Unity targets."""
import json
from collections import Counter
from pathlib import Path

from .creator_asset_graphs import index_playback_motions, link_authored_assets, write_graph
from .creator_materials import asset_guid, authored, builtin as builtin_effect, gray_shader, write_material
from grea.recovery.assets.creator_atlas import INDEX as NAMED_ATLASES, install_package as install_named_atlases
from grea.recovery.byte_budgets import GENERATED_DOCUMENT_NODES, STAGE_DOCUMENT
from grea.recovery.io import encoded, sha, write_json

TARGETS = Path(__file__).parents[1]/'targets'
from .content_package import SHADERS
# The asset index is the source asset manager's configuration: it maps source keys to native files.
ROOT = 'Assets/Game/Content/Config/ResourcePackages/'
INDEX = 'AssetIndex.json'
CURVES = 'AnimationCurves.json'
# Native data files that an exported source asset may already be (same bytes).
NATIVE_DATA = ('.json', '.txt', '.bytes', '.png', '.jpg', '.jpeg')


def curve_keyframe(frame):
    """One source keyframe as the typed record CreatorCurveKeyframe reads; unknown shapes stay as JSON text."""
    value = frame.get('value')
    row = dict(frame=frame.get('frame', 0), kind='json', numbers=[], flag=False, uuid='', valueType=0, json='',
               hasCurve='curve' in frame, easing='', bezier=[], motionPath='')
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if value is None:
        row['kind'] = 'null'
    elif isinstance(value, bool):
        row.update(kind='bool', flag=value)
    elif number(value):
        row.update(kind='number', numbers=[value])
    elif isinstance(value, list) and all(number(v) for v in value):
        row.update(kind='array', numbers=value)
    elif isinstance(value, dict) and set(value) == {'__value_type__', 'values'} and all(number(v) for v in value['values']):
        row.update(kind='vector', valueType=value['__value_type__'], numbers=value['values'])
    elif isinstance(value, dict) and set(value) == {'__uuid__'}:
        row.update(kind='asset', uuid=value['__uuid__'])
    else:
        row['json'] = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    curve = frame.get('curve')
    if isinstance(curve, str):
        row['easing'] = curve
    elif isinstance(curve, list) and all(number(v) for v in curve):
        row['bezier'] = curve
    elif 'curve' in frame:
        row['easing'] = json.dumps(curve, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    if 'motionPath' in frame:
        row['motionPath'] = json.dumps(frame['motionPath'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return row


def curve_tracks(data):
    """Flatten Creator 2.x curveData ({props, comps, paths: {node: {props, comps}}}) into typed tracks."""
    tracks = []

    def add(path, component, props):
        for prop, frames in (props or {}).items():
            if isinstance(frames, list):
                tracks.append(dict(path=path, component=component, property=prop,
                                   keyframes=[curve_keyframe(f) for f in frames if isinstance(f, dict)]))

    def node(path, body):
        add(path, '', body.get('props'))
        for component, props in (body.get('comps') or {}).items():
            add(path, component, props)
    node('', data)
    for path, body in (data.get('paths') or {}).items():
        if isinstance(body, dict):
            node(path, body)
    return tracks


def curve_document(source_curves):
    """The animation-curve data asset: typed tracks for rewritten code and the original curve data as JSON text
    (keys sorted, as the runtime has always parsed it) for legacy code reading `clip.curveData`."""
    return dict(schemaVersion=1, clips=[dict(sourceId=sid, tracks=curve_tracks(data),
                                             source=json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')))
                                        for sid, data in sorted(source_curves.items())])


def typed_folder(kind, bundle, logical):
    """Folder by asset type and source location, PascalCase, for data with no native file yet."""
    from grea.recovery.layout.casing import pascal
    parts = [p for p in logical.split('/')[:-1] if p]
    if kind == 'cc.BufferAsset' and parts[:1] == ['Config']:
        root, suffix = ['Config', 'Packs', bundle], '.bytes'
    elif kind == 'cc.BufferAsset' and parts[:1] == ['MovieClip']:
        root, suffix = ['Animations', 'MovieClip'], '.bytes'
    elif kind == 'cc.BufferAsset':
        root, suffix = ['Data', bundle, *parts], '.bytes'
    elif kind == 'cc.TextAsset':
        root, suffix = ['Text', bundle, *parts], '.txt'
    elif kind == 'cc.JsonAsset':
        root, suffix = ['Config', bundle, *parts], '.json'
    elif kind == 'cc.Material':
        root, suffix = ['Materials', bundle, *parts], '.mat'
    elif kind == 'cc.SpriteAtlas':
        root, suffix = ['Atlases', bundle, *parts], '.asset'
    else:
        root, suffix = ['Data', bundle, *parts], '.json'
    # A source folder called Resources would become a Unity Resources folder; keep its meaning, not its name.
    names = [(pascal(p) or p) for p in root]
    names = ['SourceResources' if n.lower() == 'resources' else n for n in names]
    return 'Assets/Game/Content/' + ''.join(n + '/' for n in names), suffix


def safe_stem(name):
    import re
    stem = re.sub(r'[^\w.\-]+', '_', name).strip('._') or 'asset'
    return stem[:96]


def shader_destination(folder, name, technique):
    """Shader asset path without extension: inside the effect's folder, named after the effect or material."""
    from grea.recovery.layout.casing import pascal
    stem = pascal(name) or safe_stem(name)
    if technique:
        stem += 'Technique' + str(technique)
    return (folder or SHADERS.rstrip('/') + '/Generated') + '/' + stem
KINDS = {
    'cc.SpriteFrame': ('sprite',), 'cc.Texture2D': ('texture',), 'cc.ImageAsset': ('texture',),
    'cc.AudioClip': ('music', 'sfx'), 'cc.Prefab': ('prefab',), 'cc.Material': ('material',),
    'cc.AnimationClip': ('animation',), 'cc.TTFFont': ('font',), 'cc.Font': ('font',),
    'cc.BitmapFont': ('font-asset',), 'sp.SkeletonData': ('spine',)
}


def root_object(asset):
    doc = asset.get('document') or {}
    instances = doc.get('instances') or []
    index = doc.get('root', 0)
    if isinstance(index, int) and 0 <= index < len(instances) and isinstance(instances[index], dict):
        return instances[index]
    return {}


def creator34_atlas_members(body):
    """Read the source _deserialize alternating name/UUID table in source order."""
    from grea.recovery.sources.compiled import asset_key
    data = body.get('data')
    values = data.get('spriteFrames') if isinstance(data, dict) else None
    if not isinstance(values, list) or len(values) % 2:
        raise ValueError('invalid Creator 3.4 atlas frame table')
    members = {}
    for name, identity in zip(values[::2], values[1::2]):
        if not isinstance(name, str) or not isinstance(identity, str):
            raise ValueError('invalid Creator 3.4 atlas frame name or identity')
        members[name] = asset_key(identity, 'atlas.spriteFrames')
    return members


def install(project, source, rows, spool, configs, *, fragment_origins=None):
    project = Path(project)
    from .creator_spine43 import install as spine_assets
    spine_receipt={}
    skeleton_paths=spine_assets(project, receipt=spine_receipt)
    def document(path):
        target = project/path
        if not target.is_file():
            return {}
        # These are generated Unity plans. A whole-game plan may exceed the source-input budget.
        with target.open(encoding="utf-8") as stream:
            return json.load(stream)
    mappings = document('Analysis/Mappings/resource-paths.json').get('assets', [])
    paths = {}
    for row in mappings:
        paths.setdefault(row['sourceId'], {}).setdefault(row['type'], set()).add(row['path'])
    # Native paths are relative to the inspected source root, which can be the
    # entire input tree when several captured bundle locations are combined.
    # Resolve against the same provenance mapping used by the handoff ledger.
    native_inputs = {}
    if any((asset.get('kind') == 'cc.BufferAsset' and asset.get('native')) or
           (asset.get('kind') == 'cc.AnimationClip' and asset.get('ccon')) for asset in source.get('assets', [])):
        from .handoff_package import _input_rows
        native_inputs = _input_rows(project.parent, source, rows)
    plan = document('Assets/Game/Editor/Conversion/import-plan.json')
    frames = {v['id']:v for v in plan.get('textures', [])}
    for clip in plan.get('animations', []):
        if not clip.get('convertible') or not clip.get('path'):
            continue
        source_id = clip.get('sourceClipId')
        if not source_id and clip.get('root'):
            legacy_id, owner, component = clip['id'].rpartition('@'+clip['root'])
            if owner and component.startswith('/components/'):
                source_id = legacy_id
        if source_id:
            paths.setdefault(source_id, {}).setdefault('animation', set()).add(clip['path'])
    clips_by_owner = index_playback_motions(plan)
    contract = plan.get('staticMasks') or {}
    mask_context = (contract, {m['sourceId']:m for m in contract.get('masks', [])}, frames, plan.get('staticSortQueue') or [])
    launch = plan.get('launchScene') or {}
    node_by_id = {n['sourceId']: n for n in plan.get('nodes', [])}
    component_by_id = {c['sourceId']: c for c in plan.get('components', [])}
    trees = {p['sourceId']: p for p in plan.get('sourcePrefabs', [])}
    if launch:
        trees[launch['sourceId']] = launch
    if (source.get('conversionBaseline') or '2.4') == '2.4':
        # Every scene is saved as a Unity scene, which the 2.4 director enters by its path.
        trees.update((s['sourceId'], s) for s in plan.get('sourceScenes', []) if s.get('path'))
    published_clips, pending_clips = {}, {}
    if source.get('conversionBaseline') == '3.8':
        from .creator38_animation_clips import install as clips38
        published_clips, pending_clips = clips38(project, source['assets'], rows, spool, configs, input_rows=native_inputs)
    redirects = {a['sourceId']:a['redirectTarget'] for a in source.get('assets', []) if a.get('redirectTarget')}
    entries, payloads, missing = [], set(), Counter()

    # Each source asset resolves to one native file: an existing one with the same bytes, or a new file in the
    # folder of its type, named after the source. No copy of source serialization is kept for native assets.
    content = {}
    def existing(data):
        if not content:
            for f in (project/'Assets/Game/Content').rglob('*'):
                if f.is_file() and f.suffix.lower() in NATIVE_DATA and f.stat().st_size <= 32*1024*1024:
                    content.setdefault(sha(f.read_bytes()), f.relative_to(project).as_posix())
            content.setdefault('', '')
        return content.get(sha(data))

    def place(kind, bundle, logical, name, data):
        found = existing(data)
        if found:
            return found
        folder, suffix = typed_folder(kind, bundle, logical)
        stem = safe_stem(logical.rsplit('/', 1)[-1] or name)
        path = folder + stem + suffix
        if path in payloads:
            path = folder + stem + '_' + sha(data)[:8] + suffix
        target = project/path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        payloads.add(path)
        content[sha(data)] = path
        return path

    def routed(routes, suffix):
        found = sorted(p for ps in routes.values() for p in ps if p.endswith(suffix) and (project/p).is_file())
        return found[0] if len(found) == 1 else None

    effects={asset['sourceId']:root_object(asset) for asset in source.get('assets',[]) if asset['kind']=='cc.EffectAsset'}
    fragment_origins = fragment_origins or {}
    unsupported_origins = set(fragment_origins) - {sid for sid, effect in effects.items() if not builtin_effect(effect)}
    if unsupported_origins or (fragment_origins and source.get('conversionBaseline') != '2.4'):
        raise ValueError('Fragment texture origins require identified custom Creator 2.4 effects: ' +
                         ', '.join(sorted(unsupported_origins or fragment_origins)))

    def texture_origin(effect_id):
        origin = fragment_origins.get(effect_id)
        return dict(fragment_texture_origin=origin) if origin else {}
    # The layout already gives every effect a folder (EffectDescription.json and its programs); its shaders go there.
    effect_folders={sid:next(iter(paths[sid]['shader'])) for sid in effects if len(paths.get(sid,{}).get('shader',()))==1}
    creator34 = source.get('sourceProfile') == 'cocos-3.4.1-bundle'
    translated34 = 0
    pending_effects={}
    pending_techniques={}
    pending_atlases, pending_atlas_frames = [], {}
    pending_textures = {}
    source_curves = {}
    materials = []
    for asset in source.get('assets', []):
        kind, sid, bundle = asset['kind'], asset['sourceId'], asset['bundle']
        body = root_object(asset)
        if source.get('conversionBaseline') != '3.8' and kind == 'cc.AnimationClip' and isinstance(body.get('curveData'), dict):
            source_curves[sid] = body['curveData']
        logical = asset.get('logicalPath') or ''
        spec = dict(bundle=bundle, uuid=asset['key'], kind=kind,
                    name=body.get('_name') or logical.rsplit('/',1)[-1] or asset['key'],
                    deps=asset.get('references') or [])
        if logical:
            spec['logicalPath'] = logical
        if sid in skeleton_paths:
            spec.update(storage='native',path=skeleton_paths[sid])
            entries.append(spec)
            continue
        if sid in published_clips:
            kind = 'cc.AnimationClip'
            spec.update(kind=kind,name=published_clips[sid]['name'],storage='native',path=published_clips[sid]['path'],
                        clipSpeed=published_clips[sid]['speed'],clipSpeedKnown=True)
            euler_paths=sorted({track['path'] for track in published_clips[sid]['tracks'] if track['nativeType']=='NativeEulerAnimation'})
            if euler_paths:spec['eulerPaths']=euler_paths
            entries.append(spec)
            continue
        routes = paths.get(sid, {})
        frame = frames.get(sid, {})
        path = next((next(iter(routes[t])) for t in KINDS.get(kind, ()) if len(routes.get(t, ()))==1), None)
        # The runtime SpriteFrame owns the primary texture in the import plan.
        # The untrimmed rendering variant can share its source ID in resource-paths.
        if kind == 'cc.SpriteFrame' and frame.get('path') in routes.get('sprite', ()):
            path = frame['path']
        if creator34 and kind == 'cc.Texture2D':
            from grea.recovery.sources.cocos34 import texture as texture34
            try:
                sampler,image=texture34(body.get('data'),sid)
                values=[int(value) for value in sampler.split(',')]
                if (values[0] not in (1,2) or values[1]!=values[0] or values[2] not in (0,1,2) or
                        values[3] not in (0,1,2) or values[4:] != [0,0]):
                    raise ValueError('unsupported Creator 3.4 texture sampler')
                image_key=bundle+':'+image;seen=set()
                while image_key in redirects and image_key not in seen:
                    seen.add(image_key);image_key=redirects[image_key]
                candidates=paths.get(image_key,{}).get('texture',())
                if image_key in seen or len(candidates)!=1:
                    raise ValueError('source image has no unique Unity texture path')
                path=next(iter(candidates));spec.update(sampler=values,imageId=image)
            except ValueError as error:
                path=None;pending_textures[sid]=str(error)
        elif not path and kind == 'cc.Texture2D':
            image = (body.get('data') or {}).get('image') if isinstance(body.get('data'), dict) else None
            if isinstance(image, dict) and isinstance(image.get('__uuid__'), str):
                candidates = paths.get(bundle+':'+image['__uuid__'], {}).get('texture', ())
                if len(candidates) == 1:
                    path = next(iter(candidates))
        if kind == 'cc.JsonAsset' and 'json' in body:
            spec.update(storage='json', path=routed(routes, '.json') or place(kind, bundle, logical, spec['name'], encoded(body['json'])))
        elif kind == 'cc.TextAsset' and isinstance(body.get('text'),str):
            spec.update(storage='text', path=place(kind, bundle, logical, spec['name'], body['text'].encode()))
        elif kind == 'cc.BufferAsset' and asset.get('native'):
            row = native_inputs.get(sid, {}).get('native')
            if row:
                data = (spool/row['sha256']).read_bytes()
                if sha(data)!=row['sha256']: raise ValueError('Creator source buffer changed: '+sid)
                spec.update(storage='buffer', path=place(kind, bundle, logical, spec['name'], data))
        elif kind in ('cc.Texture2D','cc.ImageAsset','cc.SpriteFrame') and path and (project/path).is_file():
            spec.update(storage='sprite' if kind=='cc.SpriteFrame' else 'texture', path=path,
                        border=frame.get('border') or [0]*4, size=frame.get('size') or [],
                        offset=frame.get('offset') or [0,0], original=frame.get('originalSize') or [])
            if kind == 'cc.SpriteFrame':
                data = body.get('data', body)
                texture = (data.get('texture') or data.get('_textureSource') or data.get('_texture')) if isinstance(data, dict) else None
                if isinstance(texture, dict):
                    texture = texture.get('__uuid__')
                if not texture and len(spec['deps']) == 1:
                    texture = spec['deps'][0]
                if isinstance(texture, str):
                    spec['textureId'] = texture
        elif kind=='cc.EffectAsset' and isinstance(body.get('techniques'),list) and isinstance(body.get('shaders'),list):
            effect_folder = effect_folders.get(sid)
            description = effect_folder+'/EffectDescription.json' if effect_folder and (project/effect_folder/'EffectDescription.json').is_file() else None
            spec.update(storage='effect', path=description or place(kind, bundle, logical, spec['name'], encoded(body)))
            native = builtin_effect(body)
            if native and (source.get('conversionBaseline')!='3.8' or creator34):
                # Unity renders Creator's built-in 2D effects itself: no translated copy.
                spec['techniqueShaders']=[gray_shader(project) if native=='gray' else '']*len(body['techniques'])
                spec['unityBuiltin']=native
            elif source.get('conversionBaseline')!='3.8' or creator34:
                if creator34:
                    from .creator34_effects import translate
                else:
                    from .creator24_effects import translate
                shaders=[]
                for technique in range(len(body['techniques'])):
                    try:
                        shader=translate(project,{'_techIdx' if creator34 else '_techniqueIndex':technique},body,
                                         destination=shader_destination(effect_folder, spec['name'], technique),
                                         **texture_origin(sid))
                    except ValueError as error:
                        pending_techniques.setdefault(sid,{})[str(technique)]=str(error)
                        shader=''
                    shaders.append(shader)
                spec['techniqueShaders']=shaders
        elif kind=='cc.Material' and not path and (source.get('conversionBaseline')!='3.8' or creator34) and isinstance(body.get('_effectAsset'),dict):
            effect_id=bundle+':'+str(body['_effectAsset'].get('__uuid__') or '')
            effect_sid=redirects.get(effect_id,effect_id)
            effect=effects.get(effect_sid)
            if effect:
                if creator34:
                    from .creator34_effects import translate
                else:
                    from .creator24_effects import translate
                native = builtin_effect(effect)
                pass_data = (body.get('_techniqueData') or {}).get('0') or {}
                spec.update(effect=effect_sid.partition(':')[2],
                            technique=body.get('_techIdx' if creator34 else '_techniqueIndex', 0) or 0,
                            definesJson=json.dumps(body.get('_defines') if creator34 else pass_data.get('defines') or {},
                                                   sort_keys=True, separators=(',', ':')))
                try:
                    shader = ('' if native == 'ui' else gray_shader(project) if native == 'gray' else
                              translate(project,body,effect,destination=shader_destination(
                                  effect_folders.get(effect_sid), spec['name'], None), **texture_origin(effect_sid)))
                except ValueError as error:
                    pending_effects[sid]=str(error)
                else:
                    # A material on a built-in UI effect is Unity's default UI material: nothing to write.
                    spec.update(storage='material', shader=shader)
                    if native:
                        spec['unityBuiltin']=native
                    if shader:
                        materials.append((spec, logical, {} if creator34 else pass_data.get('props') or {}))
                    if creator34:
                        translated34 += 1
        elif creator34 and kind=='cc.SpriteAtlas' and isinstance(body.get('data'),dict):
            try:
                members=creator34_atlas_members(body)
            except ValueError as error:
                pending_atlas_frames[sid]=dict(reason=str(error),missing=[])
                missing[kind]+=1
            else:
                if isinstance(body['data'].get('name'),str):spec['name']=body['data']['name']
                pending_atlases.append((sid,bundle,spec,members,logical))
            continue
        elif kind=='cc.SpriteAtlas' and isinstance(body.get('_spriteFrames'),dict):
            members={k:v['__uuid__'] for k,v in body['_spriteFrames'].items() if isinstance(v,dict) and '__uuid__' in v}
            if len(members)==len(body['_spriteFrames']):
                pending_atlases.append((sid,bundle,spec,members,logical))
            else:
                missing[kind]+=1
            continue
        elif kind in ('cc.SceneAsset', 'cc.Prefab'):
            tree = trees.get(sid)
            graph = write_graph(project, asset, tree, node_by_id, component_by_id, mask_context, clips_by_owner, published_clips, redirects,
                                plan.get('sourceProfile')) if plan else None
            if tree or graph or path:
                spec.update(storage='scene' if kind == 'cc.SceneAsset' else 'native', graph=graph,
                            path=(tree or {}).get('path') or path, hierarchyOnly=tree is None)
        elif path:
            if kind=='sp.SkeletonData':
                target=project/path
                if target.is_dir():
                    matches=[p for p in target.glob('*_SkeletonData.asset') if p.is_file()]
                    path=matches[0].relative_to(project).as_posix() if len(matches)==1 else None
                elif not target.is_file():
                    path=None
            if path:
                spec.update(storage='native', path=path)
        if 'storage' in spec:
            entries.append(spec)
        else:
            missing[kind or 'unknown']+=1
    by_source={entry['bundle']+':'+entry['uuid']:entry for entry in entries}
    # A sprite atlas is a native asset holding its frames' Sprites by name, saved by the full import once the frame
    # images are Sprites. The frame's source UUID stays beside each Sprite while source scripts request frames by UUID.
    named_atlases=[]
    for sid,bundle,spec,members,logical in pending_atlases:
        absent,frames=[],[]
        for name,identity in members.items():
            key=bundle+':'+identity;seen=set()
            while key in redirects and key not in seen:
                seen.add(key);key=redirects[key]
            target=by_source.get(key)
            if key in seen or not target or target.get('kind')!='cc.SpriteFrame' or target.get('storage')!='sprite':
                absent.append(dict(name=name,uuid=identity))
            else:
                frames.append(dict(name=name,path=target['path'],sourceUuid=identity))
        if absent:
            pending_atlas_frames[sid]=dict(reason='source frame unavailable in Unity asset index',missing=absent)
            missing['cc.SpriteAtlas']+=1
            continue
        folder,suffix=typed_folder('cc.SpriteAtlas',bundle,logical)
        path=folder+safe_stem(logical.rsplit('/',1)[-1] or spec['name'])+suffix
        if path in payloads:
            path=folder+safe_stem(logical.rsplit('/',1)[-1] or spec['name'])+'_'+sha(sid.encode())[:8]+suffix
        payloads.add(path)
        # Frame order is the source table's; source scripts see the same keys as before.
        named_atlases.append(dict(sourceId=sid,bundle=bundle,key=logical or spec['name'],path=path,frames=frames))
        spec.update(storage='atlas',path=path,deps=list(dict.fromkeys(members.values())))
        entries.append(spec)
    if named_atlases:
        install_named_atlases(project,named_atlases)
    # Materials are written once every texture they may reference has its native path.
    images = {}
    for entry in entries:
        if entry.get('storage') in ('texture', 'sprite') and entry.get('path'):
            images.setdefault((entry['bundle'], entry['uuid']), entry['path'])
            images.setdefault(entry['uuid'], entry['path'])
    pending_material_props = {}
    for spec, logical, props in materials:
        values, colors, unresolved = authored(project, spec['shader'], props,
                                              lambda uuid, b=spec['bundle']: images.get((b, uuid)) or images.get(uuid))
        folder, suffix = typed_folder('cc.Material', spec['bundle'], logical)
        path = folder + safe_stem(logical.rsplit('/', 1)[-1] or spec['name']) + suffix
        if path in payloads:
            path = folder + safe_stem(logical.rsplit('/', 1)[-1] or spec['name']) + '_' + sha(spec['uuid'].encode())[:8] + suffix
        payloads.add(path)
        write_material(project, path, spec['name'], asset_guid(project, spec['shader'], 'creator-effect-shader'),
                       values, spec['bundle'] + ':' + spec['uuid'])
        spec['path'] = path
        if colors:
            spec['colorProps'] = colors
        if unresolved:
            pending_material_props[spec['bundle'] + ':' + spec['uuid']] = unresolved
    entries.sort(key=lambda e:(e['bundle'],e['uuid']))
    index=project/ROOT/INDEX
    if spine_receipt.get('pending'):
        pending=spine_receipt['pending']
        spine_receipt['pending']=[sid for sid in pending if sid not in by_source]
        spine_receipt['existingNativeAssets']=len(pending)-len(spine_receipt['pending'])
    pending_spines = {sid: 'native_spine_provider_missing' for sid in spine_receipt.get('pending', ())}
    slots = link_authored_assets(project, entries, redirects, pending_spines)
    slot_report = 'Analysis/Mappings/authored-asset-slots.json'
    write_json(project / slot_report, dict(schemaVersion=1, scope='emitted_graph_nativeSourceFields', slots=slots))
    write_json(index,dict(entries=entries, redirects=[dict(source=k,target=v) for k,v in sorted(redirects.items())]))
    names = ['CreatorContent.cs','CreatorAssetIndex.cs']
    # The loaded-asset service reads native atlases; a compiled-atlas export may already carry the type.
    if not (project/'Assets/Game/Scripts/SourcePackage/Unity/CreatorNamedSpriteAtlas.cs').is_file():
        names.append('CreatorNamedSpriteAtlas.cs')
    for name in names:
        dest=project/'Assets/Game/Scripts/SourcePackage/Unity'/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((TARGETS/name).read_bytes())
    if any(e.get('graph') for e in entries):
        dest = project/'Assets/Game/Editor/Conversion/NativeAssetAdoption.cs'
        dest.write_bytes((TARGETS/dest.name).read_bytes())
    dest=project/'Assets/Game/Editor/Conversion/CreatorAssetBuild.cs'
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_bytes((TARGETS/dest.name).read_bytes())
    report=dict(authoredAssetSlots=slot_report, authoredSlotStates=dict(Counter(s['status'] for s in slots)),
                index=ROOT+INDEX, indexSha256=sha(index.read_bytes()), indexed=len(entries),
                hierarchyOnly=sum(1 for e in entries if e.get('hierarchyOnly')),
                # Source trees the full import gives no native prefab or scene: only their graph exists, so they cannot load.
                withoutNativeAsset=[dict(bundle=e['bundle'], uuid=e['uuid'], kind=e['kind'], name=e.get('name'), graph=e['graph'])
                                    for e in entries if e.get('graph') and not e.get('path')],
                representations=dict(Counter(r['storage'] for r in entries)),pending=dict(sorted(missing.items())))
    if pending_effects:report['pendingEffectPasses34' if creator34 else 'pendingEffectPasses24']=pending_effects
    if fragment_origins: report['fragmentTextureOrigins'] = fragment_origins
    if pending_material_props:report['pendingMaterialProperties']=pending_material_props
    builtins = Counter(e['unityBuiltin'] for e in entries if e.get('unityBuiltin'))
    if builtins:report['unityBuiltinEffects']=dict(builtins)
    if pending_techniques:report['pendingDefaultEffectTechniques34' if creator34 else 'pendingDefaultEffectTechniques24']=pending_techniques
    if pending_atlas_frames:report['pendingAtlasFrames34']=pending_atlas_frames
    if pending_textures:report['pendingTextures34']=pending_textures
    if translated34:
        report['creator34MaterialShaders']=dict(translated=translated34,runtimeBinding='not_run',nativeBinding='not_run')
    if spine_receipt:report['spineProvider']=spine_receipt
    if skeleton_paths:
        report['spineDataAssets'] = len(skeleton_paths)
    if source_curves:
        curves = project/ROOT/CURVES
        write_json(curves, curve_document(source_curves))
        report['animationCurveArchive'] = dict(path=curves.relative_to(project).as_posix(), count=len(source_curves), sha256=sha(curves.read_bytes()))
    if published_clips or pending_clips:
        report['animationClips38'] = dict(imported=len(published_clips),pending=pending_clips)
    write_json(project/'Analysis/Code/Creator/asset-loads.json',report)
    return report


def link_input_evidence(project, records, assets, catalog, source_bytes):
    """Bind source input identities to existing Creator runtime candidates without changing dispositions."""
    import math
    import plistlib
    import re
    from collections import defaultdict
    from xml.parsers.expat import ExpatError
    from grea.recovery.io import inside, load, read
    from grea.recovery.sources.containers import fingerprint

    project=Path(project).resolve()
    index_path=project/ROOT/INDEX
    index=load(read(index_path,max_bytes=STAGE_DOCUMENT),max_nodes=GENERATED_DOCUMENT_NODES) if index_path.is_file() else {'entries':[],'redirects':[]}
    entries=defaultdict(list)
    for entry in index.get('entries',[]):
        entries[(entry.get('bundle'),entry.get('uuid'))].append(entry)
    redirects=defaultdict(list)
    for row in index.get('redirects',[]):redirects[row.get('source')].append(row.get('target'))
    def resolve(source_id):
        seen=set()
        while source_id in redirects:
            if source_id in seen or len(redirects[source_id])!=1:raise ValueError('ambiguous or cyclic redirect')
            seen.add(source_id);source_id=redirects[source_id][0]
        if not isinstance(source_id,str) or ':' not in source_id:raise ValueError('invalid source identity')
        found=entries.get(tuple(source_id.split(':',1)),[])
        if len(found)!=1:raise ValueError('runtime identity absent or ambiguous')
        return found[0]
    def output(path, expected=None):
        if not isinstance(path,str) or not path.startswith('Assets/'):raise ValueError('unsupported candidate path')
        target=inside(project,path)
        if not target.is_file():raise ValueError('candidate file absent')
        digest=fingerprint(target)
        if expected is not None and digest!=expected:raise ValueError('candidate file differs')
        return dict(path=path,sha256=digest)
    def resource(entry):
        path=entry.get('path')
        if not isinstance(path,str) or not path.startswith('Assets/Game/Content/'):raise ValueError('unsupported content path')
        return path
    def pair(value):
        if not isinstance(value,str):raise ValueError('unsupported source geometry')
        parts=re.findall(r'-?\d+(?:\.\d+)?',value)
        if len(parts)!=2:raise ValueError('unsupported source geometry')
        result=[float(x) for x in parts]
        if not all(math.isfinite(x) for x in result):raise ValueError('non-finite source geometry')
        return result
    def atlas(record, entry):
        raw=source_bytes(record['sha256'])
        if len(raw)>16*1024*1024 or sha(raw)!=record['sha256']:raise ValueError('atlas source bytes differ or exceed budget')
        source=plistlib.loads(raw)
        frames=source.get('frames') if isinstance(source,dict) else None
        if not isinstance(frames,dict) or len(frames)>100_000:raise ValueError('unsupported atlas frame table')
        target=output(NAMED_ATLASES)
        plan=load(read(inside(project,NAMED_ATLASES),max_bytes=64*1024*1024))
        rows=[row for row in plan.get('atlases',[]) if row.get('path')==entry.get('path')]
        if len(rows)!=1:raise ValueError('candidate atlas plan absent or ambiguous')
        mapping={frame.get('name'):frame.get('sourceUuid') for frame in rows[0].get('frames',[])}
        names={}
        for source_name in frames:
            if not isinstance(source_name,str):raise ValueError('unsupported source frame name')
            suffix=Path(source_name).suffix.lower()
            if suffix not in ('.png','.jpg','.jpeg'):raise ValueError('unsupported source frame extension')
            name=source_name[:-len(suffix)]
            if name in names:raise ValueError('ambiguous source frame name')
            names[name]=source_name
        if set(names)!=set(mapping):raise ValueError('source and candidate frame names differ')
        for name,uid in mapping.items():
            frame=frames[names[name]]
            if not isinstance(frame,dict) or not isinstance(uid,str):raise ValueError('unsupported frame entry')
            sprite=resolve(entry['bundle']+':'+uid)
            if sprite.get('kind')!='cc.SpriteFrame':raise ValueError('candidate frame identity differs')
            for source_key,target_key in (('spriteSize','size'),('spriteOffset','offset'),('spriteSourceSize','original')):
                left=pair(frame.get(source_key));right=sprite.get(target_key)
                if not isinstance(right,list) or len(right)!=2 or any(not isinstance(v,(int,float)) or not math.isfinite(v) for v in right):raise ValueError('candidate frame geometry absent')
                if any(abs(a-b)>1e-4 for a,b in zip(left,right)):raise ValueError('source and candidate frame geometry differ')
        return target | dict(match='frame_names_sizes_offsets_only',frames=len(mapping),
                             notCompared=['textureRect','textureRotated','pixels'],nativeValidation='not_run')

    by_path=defaultdict(list)
    for asset in assets:
        for path in asset.get('sourceFiles',[]):by_path[path].append(asset)
    textures=defaultdict(list)
    for texture in (catalog or {}).get('textures',[]):
        textures[(texture.get('sourcePath'),texture.get('sourceSha256'))].append(texture)
    matched=Counter();by_disposition=Counter();total=0
    for record in records:
        links=[]
        paths={record.get('path')}
        root=record.get('inputRoot');local=record.get('localPath')
        if isinstance(root,str) and root and isinstance(local,str) and local:paths.add(root+'/'+local)
        for source_path in sorted(p for p in paths if isinstance(p,str)):
            for item in textures.get((source_path,record.get('sha256')),[]):
                expected=item.get('sha256')
                if not isinstance(expected,str) or not re.fullmatch('[0-9a-f]{64}',expected):continue
                try:target=output(item.get('path'),expected)
                except (OSError,ValueError):continue
                links.append(target | dict(kind='texture',sourceId=item.get('sourceId'),sourcePath=source_path,match='source_path_and_sha256',nativeValidation='not_run'))
            for asset in by_path.get(source_path,[]):
                try:
                    entry=resolve(asset['sourceId']);kind=entry.get('kind');storage=entry.get('storage')
                    if kind=='cc.BufferAsset' and storage=='buffer':
                        target=output(resource(entry),record['sha256'])
                        links.append(target | dict(kind='buffer',sourceId=asset['sourceId'],sourcePath=source_path,match='identical_bytes',nativeValidation='not_run'))
                    elif kind=='sp.SkeletonData' and storage=='native' and str(entry.get('path','')).endswith('.creatorspine'):
                        descriptor_path=entry['path'];descriptor=output(descriptor_path)
                        spine=load(read(inside(project,descriptor_path),max_bytes=65536))
                        if not isinstance(spine,dict):raise ValueError('unsupported Spine descriptor')
                        target=output(spine.get('skeleton'),record['sha256'])
                        links.append(target | dict(kind='spine_skeleton',sourceId=asset['sourceId'],sourcePath=source_path,
                                                   match='identical_bytes',descriptor=descriptor,
                                                   notCompared=['atlas','texture_pages','native_import','playback'],
                                                   nativeValidation='not_run'))
                    elif kind=='cc.AnimationClip' and storage=='native':
                        path=entry.get('path');target=output(path);clip=load(read(inside(project,path),max_bytes=16*1024*1024))
                        if clip.get('id')!=entry['bundle']+':'+entry['uuid'] or not clip.get('convertible'):continue
                        if clip.get('sourceDocumentSha256')==record['sha256']:match='source_document_sha256'
                        elif clip.get('sourceSha256')==record['sha256']:match='source_payload_sha256'
                        else:continue
                        links.append(target | dict(kind='animation',sourceId=asset['sourceId'],sourcePath=source_path,match=match,nativeValidation='not_run'))
                    elif kind=='cc.SpriteAtlas' and storage=='atlas' and record.get('suffix')=='.plist':
                        links.append(atlas(record,entry) | dict(kind='atlas',sourceId=asset['sourceId'],sourcePath=source_path))
                except (OSError,ValueError,KeyError,TypeError,ExpatError,plistlib.InvalidFileException):
                    continue
        if not links:continue
        unique={(x['kind'],x.get('sourceId'),x['path']):x for x in links}
        record['runtimeCandidateRepresentations']=sorted(unique.values(),key=lambda x:(x['kind'],x.get('sourceId') or '',x['path']))
        total+=1;by_disposition[record.get('disposition','unknown')]+=1
        matched.update({x['kind'] for x in unique.values()})
    return dict(sourceInputsMatched=total,sourceInputsByKind=dict(sorted(matched.items())),
                sourceInputsByDisposition=dict(sorted(by_disposition.items())),nativeValidation='not_run')
