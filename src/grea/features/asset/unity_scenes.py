"""Native scene reconstruction from explicit, source-bound object plans.

Plans retain original IDs as evidence. Unity owns all Scene serialization and new
local IDs. This operation never executes source assemblies or invents methods.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from grea.kernel.io import safe, new_output
from grea.kernel.unity_version import require_project


def native_version_reorder(before,after):
    """Accept only Unity moving one root serializedVersion key, no value edits."""
    pattern=rb'^  serializedVersion: [0-9]+\r?$'
    a=before.splitlines(keepends=True);b=after.splitlines(keepends=True)
    av=[line for line in a if re.match(pattern,line.rstrip(b'\r\n'))]
    bv=[line for line in b if re.match(pattern,line.rstrip(b'\r\n'))]
    return len(av)==len(bv)==1 and av==bv and [x for x in a if x not in av]==[x for x in b if x not in bv]


def content_target(path, suffixes=None):
    parts = Path(path).parts
    if not path.startswith("Assets/Game/Content/") or ".." in parts or "\\" in path or (suffixes and Path(path).suffix not in suffixes):
        raise ValueError("Unsafe native content path")
    return path


def validate_hierarchy(rows):
    transforms = {r["id"]: r for r in rows if r["type"] in ("Transform", "RectTransform")}
    positions = set()
    for key, row in transforms.items():
        parent = row.get("parent", "0")
        if parent != "0" and parent not in transforms:
            raise ValueError("Hierarchy parent missing")
        if "order" in row:
            position = (parent, row["order"])
            if not isinstance(row["order"], int) or row["order"] < 0 or position in positions:
                raise ValueError("Invalid or duplicate hierarchy position")
            positions.add(position)
        seen = {key}
        while parent != "0":
            if parent in seen:
                raise ValueError("Source hierarchy cycle")
            seen.add(parent)
            ancestor = transforms.get(parent)
            if ancestor is None:
                raise ValueError("Hierarchy parent missing")
            parent = ancestor.get("parent", "0")


def validate_plan(doc,project):
    scenes=doc.get('scenes',[])
    if doc.get('schemaVersion')!=1 or not 1<=len(scenes)<=100:raise ValueError('Expected 1..100 source scenes')
    if doc.get('compatibility'):raise ValueError('Arbitrary field exclusions are not supported')
    paths=set()
    for scene in scenes:
        path=scene['target'];dest=safe(project/path)
        if not path.startswith('Assets/Game/Scenes/') or dest.suffix!='.unity' or not dest.is_relative_to(project/'Assets/Game/Scenes') or '..' in Path(path).parts or path in paths:raise ValueError('Unsafe or duplicate scene path')
        paths.add(path)
        if not 1<=len(scene['objects'])<=100000:raise ValueError('Scene object budget exceeded')
        ids=set()
        for obj in scene['objects']:
            if obj['type']=='NavMeshSettings' and obj.get('data')!={'m_NavMeshData':{'$ref':None},'serializedVersion':2}:raise ValueError('Nonempty source navigation requires a native NavMesh adapter')
            key=obj['id']
            if not isinstance(key,str) or not key.lstrip('-').isdigit() or key in ids:raise ValueError('Invalid or duplicate source object ID')
            ids.add(key)
            if len(obj.get('sourceSha256',''))!=64:raise ValueError('Source object hash required')
        validate_hierarchy(scene['objects'])
        object_types={row['id']:row['type']for row in scene['objects']}
        for obj in scene['objects']:
            if obj.get('scriptPath') and (not obj['scriptPath'].startswith('Assets/Game/') or '..'in Path(obj['scriptPath']).parts or Path(obj['scriptPath']).suffix!='.cs'):raise ValueError('Unsafe scene script path')
            if obj.get('assetPath') and (not obj['assetPath'].startswith('Assets/Game/Content/') or '..'in Path(obj['assetPath']).parts):raise ValueError('Unsafe scene data path')
            if obj['type'] not in ('GameObject','RenderSettings','LightmapSettings','NavMeshSettings','LightingSettings'):
                if object_types.get(obj.get('gameObject'))!='GameObject':raise ValueError('Component owner missing')
        if not scene.get('sourceBundleSha256') or not scene.get('sourceFile'):raise ValueError('Scene source identity required')
    for asset in doc.get('dataAssets',[]):
        path=content_target(asset['target'],('.asset','.physicsMaterial2D'));dest=safe(project/path)
        if not path.startswith('Assets/Game/Content/') or not dest.is_relative_to(project/'Assets/Game/Content') or '..'in Path(path).parts or dest.suffix not in ('.asset','.physicsMaterial2D','.physicMaterial') or path in paths:raise ValueError('Unsafe or duplicate native data path')
        paths.add(path)
    for pin in doc.get('dependencies',[]):
        path=safe(project/pin['path'])
        if not pin['path'].startswith('Assets/') or not path.is_relative_to(project/'Assets'):raise ValueError('Unsafe dependency path')
        current=path.read_bytes()
        if hashlib.sha256(current).hexdigest()!=pin['sha256']:
            origin=safe(Path(doc.get('dependencyProject',project))/pin['path'])
            before=origin.read_bytes() if origin.is_file() else b''
            if path.suffix!='.renderTexture' or hashlib.sha256(before).hexdigest()!=pin['sha256'] or not native_version_reorder(before,current):raise ValueError('Scene dependency changed: '+pin['path'])
            doc.setdefault('nativeDependencyNormalizations',[]).append(dict(path=pin['path'],beforeSha256=pin['sha256'],afterSha256=hashlib.sha256(current).hexdigest(),change='native-root-version-key-order-only'))
    return scenes


def verify(args):
    project,plan,editor=map(safe,(args.project,args.plan,args.unity_editor))
    if (project/'Temp/UnityLockfile').exists():raise ValueError('Close project before scene operation')
    raw=plan.read_bytes()
    if len(raw)>128*1024**2 or hashlib.sha256(raw).hexdigest()!=args.expected_plan:raise ValueError('Scene plan pin or budget differs')
    doc=json.loads(raw);scenes=validate_plan(doc,project)
    if not editor.is_file() or not (project/'ProjectSettings/ProjectVersion.txt').is_file():raise ValueError('Unity Editor/project required')
    if not 30<=args.budget_seconds<=7200:raise ValueError('Invalid native budget')
    for scene in scenes:
        exists=(project/scene['target']).exists()
        if exists!=(args.phase=='cold'):raise ValueError('Scene create/cold phase does not match asset presence')
    probe=project/'Assets/Game/Editor/Validators/SceneReadback.cs';template=Path(__file__).with_name('SceneReadback.cs.txt').read_bytes()
    if probe.exists() or Path(str(probe)+'.meta').exists():raise ValueError('Scene validator path occupied')
    out=new_output(args.output,[project,plan,editor]);(out/'scene-plan.json').write_bytes(raw)
    (out/'dependency-normalizations.json').write_text(json.dumps(doc.get('nativeDependencyNormalizations',[]),indent=2), newline="\n")
    created=[];parent=probe.parent
    while not parent.exists():
        if Path(str(parent)+'.meta').exists():raise ValueError('Orphan validator metadata')
        created.append(parent);parent=parent.parent
    try:
        for folder in reversed(created):folder.mkdir()
        probe.write_bytes(template)
        with (out/'process.log').open('wb') as log:
            require_project(project)
            r=subprocess.run([str(editor),'-batchmode','-projectPath',str(project),'-executeMethod','Grea.SceneRecovery.SceneReadback.Run','-logFile',str(out/'unity.log')],env=dict(os.environ,GREA_SCENE_OUT=str(out),GREA_SCENE_PHASE=args.phase),stdout=log,stderr=subprocess.STDOUT,timeout=args.budget_seconds)
        if r.returncode:raise ValueError('Native scene validation failed: '+str(out))
        result=json.loads((out/'result.json').read_bytes())
        if result.get('error') or result.get('scenes')!=len(scenes):raise ValueError('Incomplete native scene verification')
        return dict(status='ok',report=str(out/'result.json'),scenes=len(scenes),nativeReadback='source-fields-references-hierarchy-and-play-mode',business='not_verified')
    except subprocess.TimeoutExpired as e:raise ValueError('Native scene operation timed out: '+str(out)) from e
    finally:
        if probe.exists() and probe.read_bytes()==template:probe.unlink();Path(str(probe)+'.meta').unlink(missing_ok=True)
        for folder in created:
            if folder.is_dir() and not any(folder.iterdir()):folder.rmdir();Path(str(folder)+'.meta').unlink(missing_ok=True)


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ['project','plan','expected-plan','unity-editor','output']:parser.add_argument('--'+name,required=True)
    parser.add_argument('--phase',choices=['create','cold'],required=True)
    parser.add_argument('--budget-seconds',type=int,default=1800)
    return Command('asset','recover-unity-scenes',(),parser,dict(command='asset',action='recover-unity-scenes'),'Create and validate source-bound scenes using native Unity APIs.',structured(lambda a:development_result(a,operation=verify)))
