"""Prepare source scenes and exact reference plans without serializing Unity YAML."""
import argparse,hashlib,json,re
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.features.asset.pinned_bundles import pinned_bundles
from grea.features.asset.recovered_layout import copy_asset
from grea.recovery.layout import LayoutPlanner
from .unity_scenes import content_target, validate_hierarchy
from grea.recovery.unity.unity_source_formats import load as load_unity_source


def prepare(args):
    import UnityPy
    manifest,sources=pinned_bundles(args.manifest,args.expected_manifest)
    spec=json.loads(manifest.read_bytes());selected=spec['scenes'];bindings=spec.get('bindings',{});types=spec.get('componentTypes',{})
    project=safe(args.project)
    files={};source_hash={};keep=[];scene_files={r['file'].lower() for r in selected};data_selections=spec.get('dataAssets',[]);raw_selections=spec.get('textAssets',[])
    if spec.get('compatibility'):raise ValueError('Arbitrary field exclusions are not supported')
    targets=[content_target(i['target'],('.asset','.physicsMaterial2D'))for i in data_selections]+[content_target(i['target'],('.txt','.bytes','.json'))for i in raw_selections]
    if len(set(targets))!=len(targets):raise ValueError('Duplicate native content targets')
    for item in data_selections+raw_selections:
        key=item['file'].lower()+':'+str(item['id']);bindings[key]=dict(path=item['target'],fileId='4900000' if item in raw_selections else ('6200000'if item.get('runtimeType')=='UnityEngine.PhysicsMaterial2D'else '11400000'))
    for path,pin in sources:
        env=load_unity_source(path.read_bytes());keep.append(env)
        for f in env.assets:
            key=f.name.lower()
            if key in files:raise ValueError('Ambiguous source serialized file '+key)
            files[key]=f;source_hash[key]=pin['sha256']
    evidence={}
    def normalize(value):
        if isinstance(value,dict):
            if value.get('$type')=='UnityPPtr':return dict(m_FileID=int(value['fileId']),m_PathID=int(value['pathId']))
            return {k:normalize(v)for k,v in value.items()}
        if isinstance(value,list):return [normalize(v)for v in value]
        return value
    for pin in spec.get('inspections',[]):
        path=safe(manifest.parent/pin['path']);raw=path.read_bytes()
        if len(raw)>128*1024**2 or hashlib.sha256(raw).hexdigest()!=pin['sha256']:raise ValueError('Scene inspection evidence changed')
        doc=json.loads(raw);file_names={r['id']:r['name']for r in doc.get('files',[])}
        for row in doc.get('objects',doc.get('records',[])):
            if not row.get('data'):continue
            name=file_names.get(row['file'],row['file']).lower();key=(name,str(row['pathId']))
            record=dict(data=normalize(row['data']),sha=row.get('rawSha256',row.get('sourceObjectSha256')))
            if key in evidence and evidence[key]!=record:raise ValueError('Conflicting source inspection data')
            evidence[key]=record
    def read(obj):
        if obj.type.name=='MonoBehaviour' and not obj.serialized_type.node:
            key=(obj.assets_file.name.lower(),str(obj.path_id));row=evidence.get(key)
            if not row or row['sha']!=hashlib.sha256(obj.get_raw_data()).hexdigest():raise ValueError('Scene component needs pinned exact inspection data '+str(key))
            return json.loads(json.dumps(row['data']))
        return obj.read_typetree()
    def pointer(f,value):
        pid=value['m_PathID'];fid=value['m_FileID']
        if not pid:return None
        name=f.name.lower() if not fid else f.externals[fid-1].path.rsplit('/',1)[-1].lower()
        if name in scene_files and files[name].objects[pid].type.name!='Cubemap':return {'scene':str(pid)}
        key=name+':'+str(pid)
        if key not in bindings:
            if name in ['unity default resources','unity_builtin_extra']:
                bindings[key]=dict(path='Library/unity default resources' if name=='unity default resources' else 'Resources/unity_builtin_extra',fileId=str(pid))
            else:raise ValueError('Missing exact source asset binding '+key)
        return {'asset':key}
    def convert(f,value):
        if isinstance(value,dict):
            if set(value)=={'m_FileID','m_PathID'}:return {'$ref':pointer(f,value)}
            return {k:convert(f,v) for k,v in value.items()}
        if isinstance(value,list):return [convert(f,v) for v in value]
        if isinstance(value,bytes):return list(value)
        return value
    def versions(node,value):
        if isinstance(value,dict):
            if node.m_Version>1:value['serializedVersion']=node.m_Version
            children={c.m_Name:c for c in node.m_Children}
            for k,v in list(value.items()):
                if k in children:versions(children[k],v)
        elif isinstance(value,list):
            children=node.m_Children
            array=next((c for c in children if c.m_Type=='Array'),None)
            if array is not None:
                item=next((c for c in array.m_Children if c.m_Name=='data'),None)
                if item is not None:
                    for v in value:versions(item,v)
    records=[];data_records=[];text_records=[];needed=set();generated={};planner=LayoutPlanner('unity')
    for selection in selected:
        f=files[selection['file'].lower()];rows=[];sibling_orders={};component_orders={};root_order=0
        for obj in f.objects.values():
            if obj.type.name in ('Transform','RectTransform'):
                value=read(obj)
                if not value['m_Father']['m_PathID']:sibling_orders[str(obj.path_id)]=root_order;root_order+=1
                for index,child in enumerate(value.get('m_Children',[])):
                    key=str(child['m_PathID'])
                    if key in sibling_orders:raise ValueError('Duplicate source hierarchy child')
                    sibling_orders[key]=index
            elif obj.type.name=='GameObject':
                for index,component in enumerate(read(obj)['m_Component']):
                    ptr=component.get('component',component);component_orders[str(ptr['m_PathID'])]=index
        for obj in f.objects.values():
            if obj.type.name=='Cubemap':continue
            d=read(obj);versions(obj._get_typetree_node(),d);kind=obj.type.name
            row=dict(id=str(obj.path_id),type=kind,sourceSha256=hashlib.sha256(obj.get_raw_data()).hexdigest())
            if kind=='MonoBehaviour':
                p=d['m_Script'];sf=f if not p['m_FileID'] else files[f.externals[p['m_FileID']-1].path.rsplit('/',1)[-1].lower()]
                s=sf.objects[p['m_PathID']].read_typetree();typ='.'.join(filter(None,[s['m_Namespace'],s['m_ClassName']]))
                if typ not in types:raise ValueError('Scene source type needs a declared native/carrier binding '+typ)
                if set(types[typ])-{'runtimeType','scriptPath','schemaCarrier','carrierFields'}:raise ValueError('Unexpected component binding fields')
                row.update(types[typ]);row['sourceType']=typ
                if row.pop('schemaCarrier',False):
                    field_names=set(d)-{'m_GameObject','m_Enabled','m_Script','m_Name','serializedVersion'}
                    fields=row.pop('carrierFields',{})
                    if set(fields)!=field_names:raise ValueError('New scene carrier fields differ from source layout')
                    for field,cs in fields.items():
                        if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',field):raise ValueError('Invalid carrier field name')
                        if cs not in ('string','string[]','UnityEngine.GameObject','UnityEngine.UI.Text','UnityEngine.UI.Slider','Game.RecoveredScenes.ReleaseConfirmBehaviour'):raise ValueError('Unsupported scene carrier field type')
                    if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',s['m_ClassName']):raise ValueError('Unsupported scene carrier class')
                    name=s['m_ClassName'];row['scriptPath']='Assets/Game/Scripts/Services/RecoveredScenes/'+name+'.cs'
                    generated[row['scriptPath']]='// Source schema only; original callbacks are unavailable.\nnamespace Game.RecoveredScenes { public sealed class '+name+' : UnityEngine.MonoBehaviour { '+''.join('public '+cs+' '+field+'; 'for field,cs in fields.items())+'} }\n'
                d.pop('m_Script')
                if row.get('scriptPath') and row['scriptPath'] not in generated:needed.add(row['scriptPath'])
            if kind not in ['GameObject','RenderSettings','LightmapSettings','NavMeshSettings','LightingSettings']:
                row['gameObject']=str(d['m_GameObject']['m_PathID']);row['componentIndex']=component_orders[str(obj.path_id)];d.pop('m_GameObject')
            if kind in ['Transform','RectTransform']:
                row['parent']=str(d['m_Father']['m_PathID']);row['order']=sibling_orders[str(obj.path_id)]
                d.pop('m_Father');d.pop('m_Children',None)
            if kind=='GameObject':
                d.pop('m_Component');tag=d.pop('m_Tag')
                builtins={0:'Untagged',1:'Respawn',2:'Finish',3:'EditorOnly',5:'MainCamera',6:'Player',7:'GameController'}
                tags={**builtins,**{int(k):v for k,v in spec.get('tags',{}).items()}}
                if tag not in tags:raise ValueError('Source tag index has no proven name: '+str(tag))
                d['m_TagString']=tags[tag]
            if kind=='LightingSettings':row['assetPath']='Assets/Game/Content/Data/SceneLighting/'+selection['name'].lower()+'.lighting'
            row['data']=convert(f,d);rows.append(row)
        validate_hierarchy(rows)
        target=planner.path(f.name,'scene','.unity',metadata={'sourceName':selection['name'],'logicalPath':'Scenes/'+selection['name']})
        records.append(dict(sourceFile=f.name,sourceBundleSha256=source_hash[f.name.lower()],target=target,objects=rows))
    for selection in data_selections:
        f=files[selection['file'].lower()];obj=f.objects[int(selection['id'])]
        if obj.type.name=='PhysicsMaterial2D':
            if selection['runtimeType']!='UnityEngine.'+obj.type.name:raise ValueError('Native physics type differs')
            data_records.append(dict(type=obj.type.name,id=str(obj.path_id),sourceFile=f.name,sourceSha256=hashlib.sha256(obj.get_raw_data()).hexdigest(),runtimeType=selection['runtimeType'],target=selection['target'],data=read(obj)));continue
        if obj.type.name!='MonoBehaviour':raise ValueError('Standalone data layout required')
        d=read(obj);versions(obj._get_typetree_node(),d)
        if d['m_GameObject']['m_PathID']:raise ValueError('Expected standalone data asset')
        p=d.pop('m_Script');sf=f if not p['m_FileID'] else files[f.externals[p['m_FileID']-1].path.rsplit('/',1)[-1].lower()]
        sd=sf.objects[p['m_PathID']].read_typetree();typ='.'.join(filter(None,[sd['m_Namespace'],sd['m_ClassName']]))
        if typ!=selection['runtimeType'] or typ not in ('TMPro.TMP_FontAsset','TMPro.TMP_SpriteAsset','TMPro.TMP_StyleSheet','TMPro.TMP_Settings','Spine.Unity.SkeletonDataAsset','Spine.Unity.SpineAtlasAsset'):raise ValueError('Only explicit native TMP/Spine data types are supported')
        d.pop('m_GameObject');data_records.append(dict(type='MonoBehaviour',id=str(obj.path_id),sourceFile=f.name,sourceSha256=hashlib.sha256(obj.get_raw_data()).hexdigest(),runtimeType=typ,target=selection['target'],data=convert(f,d)))
    used=set()
    def scan(v):
        if isinstance(v,dict):
            if '$ref'in v and v['$ref'] and 'asset'in v['$ref']:used.add(v['$ref']['asset'])
            else:
                for x in v.values():scan(x)
        elif isinstance(v,list):
            for x in v:scan(x)
    scan(records);scan(data_records)
    new_paths={s['target']for s in data_selections+raw_selections}
    for key in used:
        path=bindings[key]['path']
        if path.startswith('Assets/') and path not in new_paths:needed.add(path)
    # Explicit additional code dependencies preserve original script GUIDs.
    needed.update(spec.get('codeDependencies',[]))
    index={}
    for meta in ((project/'Assets').rglob('*.meta') if needed else []):
        m=re.search(rb'^guid: ([a-f0-9]{32})$',meta.read_bytes(),re.M)
        if m:index[m[1].decode()]=str(meta.relative_to(project))[:-5]
    queue=list(needed);done=set();pins=[]
    while queue:
        name=queue.pop()
        if name in done:continue
        p=safe(project/name)
        if not name.startswith('Assets/') or not p.is_relative_to(project) or not p.is_file():raise ValueError('Missing/unsafe scene dependency '+name)
        done.add(name);raw=p.read_bytes();pins.append((name,p,hashlib.sha256(raw).hexdigest()))
        meta=Path(str(p)+'.meta')
        if not meta.is_file():raise ValueError('Scene dependency lacks GUID '+name)
        pins.append((name+'.meta',meta,hashlib.sha256(meta.read_bytes()).hexdigest()))
        if raw.startswith(b'%YAML') or p.suffix in ('.shader','.cginc','.hlsl'):
            for guid in re.findall(rb'guid: ([a-f0-9]{32})',raw):
                if guid.decode() in index:queue.append(index[guid.decode()])
    out=new_output(args.output,[manifest,project,*(p for p,_ in sources)]);candidate=out/'Unity'
    generated['Assets/Game/Scripts/Services/SceneLighting/SceneEnvironment.cs']=Path(__file__).with_name('SceneEnvironment.cs.txt').read_text()
    for name,code in generated.items():
        dest=candidate/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(code, newline="\n")
    from .unity_text import text_payload
    for selection in raw_selections:
        obj=files[selection['file'].lower()].objects[int(selection['id'])]
        if obj.type.name!='TextAsset':raise ValueError('Expected source TextAsset')
        item,payload=text_payload(obj);text_records.append(dict(target=selection['target'],sourceFile=obj.assets_file.name,sourceObjectId=str(obj.path_id),sourceObjectSha256=hashlib.sha256(obj.get_raw_data()).hexdigest(),sha256=hashlib.sha256(payload).hexdigest(),bytes=len(payload)));dest=safe(candidate/selection['target'])
        if not dest.is_relative_to(candidate/'Assets/Game/Content') or dest.suffix not in ('.txt','.bytes','.json'):raise ValueError('Unsafe native TextAsset path')
        dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(payload);pins.append((selection['target'],dest,hashlib.sha256(payload).hexdigest()))
    for name,p,sha in pins:dest=candidate/name;dest.parent.mkdir(parents=True,exist_ok=True);copy_asset(p,dest) if p!=dest else None
    for name in ['Packages/manifest.json','ProjectSettings/ProjectVersion.txt','ProjectSettings/TagManager.asset']:
        p=project/name
        if p.exists():dest=candidate/name;dest.parent.mkdir(parents=True,exist_ok=True);copy_asset(p,dest) if p!=dest else None
    result=dict(schemaVersion=1,dependencyProject=str(project),identity=hashlib.sha256(manifest.read_bytes()).hexdigest(),scenes=records,dataAssets=data_records,textAssets=text_records,assets={k:bindings[k]for k in sorted(used)},dependencies=[dict(path=n,sha256=s)for n,p,s in pins]+[dict(path=n,sha256=hashlib.sha256(code.encode()).hexdigest())for n,code in generated.items()],compatibility=spec.get('compatibility',{}),sourceManifestSha256=args.expected_manifest,sourceCodeExecuted=False,business='not_verified')
    write_json(out/'scene-plan.json',result)
    return dict(status='prepared',project=str(candidate),report=str(out/'scene-plan.json'),scenes=len(records),dependencies=len(done),native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ['manifest','expected-manifest','project','output']:parser.add_argument('--'+name,required=True)
    return Command('asset','prepare-unity-scenes',(),parser,dict(command='asset',action='prepare-unity-scenes'),'Prepare source scene objects and exact native reference bindings.',structured(lambda a:development_result(a,operation=prepare)))
