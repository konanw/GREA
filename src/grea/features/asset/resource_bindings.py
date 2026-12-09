"""Pinned, lazy source-key references without relocating original Unity assets."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from grea.development.adoption import native_lock
from grea.kernel.io import safe, inside, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned, digest

RUNTIME='Assets/Game/Scripts/Services/Resources/GreaAssetBinding.cs'
MATERIAL_RUNTIME='Assets/Game/Scripts/Services/Resources/GreaMaterialInstance.cs'
REQUEST_RUNTIME='Assets/Game/Scripts/Services/Resources/GreaAssetRequest.cs'
ASSEMBLY='Assets/Game/Scripts/Services/Resources/Grea.ResourceBindings.asmdef'
NAME='Grea.ResourceBindings'
BINDINGS='Assets/Game/Content/Config/ResourceBindings/Resources/Grea/AssetBindings/'


def normalize_key(key):
    if not isinstance(key,str) or not key or len(key)>1024:
        raise ValueError('Bounded resource key required')
    key=key.replace('\\','/').translate(str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'))
    if any(p in ('','.','..')or ':'in p for p in key.split('/')):
        raise ValueError('Invalid source resource key')
    return key


def asset_path(project, asset, prefix):
    if not isinstance(asset, str) or not asset.startswith(prefix) or "\\" in asset or any(x in ("", ".", "..") for x in asset.split("/")):
        raise ValueError("Noncanonical asset path")
    return inside(project, asset)


def target_for(key):
    return BINDINGS+hashlib.sha256(normalize_key(key).encode()).hexdigest()+'.asset'


def prepare(args):
    project=safe(args.project);manifest=safe(args.manifest)
    raw=pinned(manifest,args.expected_manifest)
    if len(raw)>16*1024**2:raise ValueError('Resource binding manifest exceeds budget')
    spec=json.loads(raw)
    if spec.get('schemaVersion')!=1 or not 1<=len(spec['bindings'])<=10000 or not 1<=len(spec['evidence'])<=64:
        raise ValueError('Bounded bindings and source evidence required')
    for pin in spec['evidence']:pinned(safe(manifest.parent/pin['path']),pin['sha256'])
    rows=[];keys=set()
    for item in spec['bindings']:
        key=normalize_key(item['key']);asset=item['asset'];path=asset_path(project,asset,'Assets/Game/')
        if key in keys or not asset.startswith('Assets/Game/Content/')or path.suffix=='.meta':raise ValueError('Duplicate key or invalid source asset')
        keys.add(key);pinned(path,item['sha256']);meta=pinned(Path(str(path)+'.meta'),item['metaSha256'])
        if not re.fullmatch('[a-f0-9]{32}',item['guid'])or not re.search(rb'^guid: '+item['guid'].encode()+rb'\r?$',meta,re.M):raise ValueError('Source asset GUID differs')
        rows.append(dict(item,key=key,target=target_for(key)))
    generated={RUNTIME:Path(__file__).with_name('GreaAssetBinding.cs.txt').read_bytes(),
               MATERIAL_RUNTIME:Path(__file__).with_name('GreaMaterialInstance.cs.txt').read_bytes(),
               ASSEMBLY:(json.dumps(dict(name=NAME,autoReferenced=False,references=[]),indent=2)+'\n').encode()}
    features = spec.get('runtimeFeatures', [])
    if not isinstance(features, list) or any(feature != 'asset-request' for feature in features) or len(features) != len(set(features)):
        raise ValueError('Unknown or repeated resource runtime feature')
    if 'asset-request' in features:
        generated[REQUEST_RUNTIME] = Path(__file__).with_name('GreaAssetRequest.cs.txt').read_bytes()
    for item in spec.get('consumers',[]):
        asset=item['asset'];path=asset_path(project,asset,'Assets/Game/')
        if not asset.startswith('Assets/Game/Scripts/')or path.suffix!='.asmdef'or asset in generated:raise ValueError('Invalid consumer assembly')
        data=pinned(path,item['sha256']);definition=json.loads(data);references=definition.setdefault('references',[])
        if not isinstance(references,list):raise ValueError('Invalid assembly references')
        if NAME not in references:references.append(NAME)
        generated[asset]=(json.dumps(definition,ensure_ascii=False,indent=2)+'\n').encode()
    changes=[]
    for asset,data in generated.items():
        path=asset_path(project,asset,'Assets/Game/');before=digest(path.read_bytes())if path.exists()else None
        if asset in (RUNTIME,ASSEMBLY,MATERIAL_RUNTIME,REQUEST_RUNTIME)and before is not None and before!=digest(data):raise ValueError('Runtime binding source occupied or modified')
        changes.append(dict(asset=asset,before=before,after=digest(data),metaBefore=digest(Path(str(path)+'.meta').read_bytes())if Path(str(path)+'.meta').exists()else None))
    out=new_output(args.output,[manifest,project])
    for asset,data in generated.items():
        path=out/'candidate'/asset;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    plan=dict(schemaVersion=1,sourceManifest=str(manifest),sourceManifestSha256=args.expected_manifest,bindings=rows,changes=changes,
              sourceEvidence=spec['evidence'],semantics='Runtime reference adapter; source asset identities preserved; not original resource manager recovery')
    write_json(out/'resource-bindings.json',plan)
    (out/'ResourceBindingWriter.cs').write_bytes(Path(__file__).with_name('ResourceBindingWriter.cs.txt').read_bytes())
    return dict(status='prepared',bindings=len(rows),sourceFiles=len(changes),report=str(out/'resource-bindings.json'),native='not_run',projectChanged=False)


def apply_sources(args):
    project=safe(args.project);manifest=safe(args.manifest);native_lock(project)
    plan=json.loads(pinned(manifest,args.expected_manifest));source=safe(plan['sourceManifest'])
    pinned(source,plan['sourceManifestSha256'])
    for pin in plan['sourceEvidence']:pinned(safe(source.parent/pin['path']),pin['sha256'])
    changes=[]
    for item in plan['bindings']:
        if item['target'] != target_for(item['key']) or item['key'] != normalize_key(item['key']):raise ValueError('Resource binding identity differs')
        path=asset_path(project,item['asset'],'Assets/Game/Content/');pinned(path,item['sha256']);pinned(Path(str(path)+'.meta'),item['metaSha256'])
    for row in plan['changes']:
        path=asset_path(project,row['asset'],'Assets/Game/');candidate=safe(manifest.parent/'candidate'/row['asset']);data=pinned(candidate,row['after'])
        if row['asset']not in (RUNTIME,ASSEMBLY,MATERIAL_RUNTIME,REQUEST_RUNTIME)and not(row['asset'].startswith('Assets/Game/Scripts/')and path.suffix=='.asmdef'):raise ValueError('Unexpected resource binding code target')
        current=digest(path.read_bytes())if path.exists()else None
        if current not in (row['before'],row['after']):raise ValueError('Resource binding code changed: '+row['asset'])
        meta=Path(str(path)+'.meta')
        if row['metaBefore']is not None:pinned(meta,row['metaBefore'])
        elif row['before']is None and current is None and meta.exists():raise ValueError('Orphan runtime metadata')
        changes.append((path,current,data))
    out=new_output(args.output,[project,manifest])
    write_json(out/'before.json',{str(p.relative_to(project)):h for p,h,_ in changes})
    for path,before,data in changes:
        current=digest(path.read_bytes())if path.exists()else None
        if current!=before:raise ValueError('Concurrent resource code edit')
        if current!=digest(data):path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    written=[dict(operation='resource-binding-source',asset=str(path.relative_to(project)),before=before,after=digest(data)) for path,before,data in changes if before!=digest(data)]
    result=dict(changes=written,status='code_staged',bindings=len(plan['bindings']),sourceFiles=len(changes),native='not_run',resourceAssetsCreated=0,
                semantics='Source/assembly wiring only; run trusted ResourceBindingWriter.Build and verify in Unity before acceptance')
    write_json(out/'resource-binding-sources.json',result)
    return dict(result,report=str(out/'resource-binding-sources.json'))


def commands():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    def execute(args, operation):
        result,code=development_result(args,operation=operation)
        result['actualChanges']=result.get('data',{}).get('changes',[])
        return result,code
    for action,operation in [('prepare-resource-bindings',prepare),('apply-resource-binding-sources',apply_sources)]:
        parser=argparse.ArgumentParser()
        for name in ('project','manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
        yield Command('asset',action,(),parser,dict(command='asset',action=action),'Prepare or stage pinned lazy source-key asset references; native materialization remains explicit.',structured(lambda a,op=operation:execute(a,op)))
