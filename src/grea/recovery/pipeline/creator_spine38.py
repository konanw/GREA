"""Import 3.8 skeleton closures with a separately installed, manifest-verified Spine Unity provider."""
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from grea.recovery.io import sha
from grea.recovery.layout.standard import find_analysis
from grea.recovery.prefab.spine.prefab_spine_native_stage import _meta_payload
from grea.recovery.targets.unity import generated_meta

TARGETS = Path(__file__).parents[1] / 'targets'
RUNTIME = 'Assets/Plugins/Spine38'
LIBS = ('spine-csharp.dll','spine-unity.dll')


def skeleton_input(project, source):
    if source.suffix.lower() != '.json':
        return source
    document=json.loads((project/source).read_bytes())
    pending=[document.get('animations', {})]
    changed=False
    while pending:
        node=pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            points=node.get('curve')
            if isinstance(points, list) and len(points)==4 and all(type(v) in (int,float) for v in points):
                # SkeletonJson 3.8 reads the same cubic control points from four numeric fields.
                for key,value in zip(('curve','c2','c3','c4'),points):
                    if key!='curve' and key in node and node[key]!=value:
                        raise ValueError(f'Conflicting Spine curve fields in {source}')
                    node[key]=value
                changed=True
            pending.extend(node.values())
    if not changed:
        return source
    path=source.with_suffix('.spine38.json')
    (project/path).write_text(json.dumps(document,ensure_ascii=False,separators=(',',':')),encoding='utf-8', newline='\n')
    return path


def install(project, *, receipt=None):
    report=find_analysis(project,'spine-closures.json')
    if not report.is_file():
        return {}
    skeletons=[r for r in json.loads(report.read_bytes())['skeletons'] if r.get('status')=='closure_recovered'
               and re.match(r'^3\.8(?:[.\-]|$)',str(r.get('skeletonVersion','')))]
    if not skeletons:
        return {}
    if receipt is not None:
        receipt.update(closures=len(skeletons))
    configured=os.environ.get('GREA_SPINE38_RUNTIME')
    provider=Path(configured) if configured else Path(__file__).resolve().parents[4]/'.private/providers/spine/Spine38/UnityRuntime'
    if not (provider/'manifest.json').is_file():
        if configured:
            raise ValueError('Missing configured Spine 3.8 runtime manifest')
        if receipt is not None:
            receipt.update(status='provider_missing', configuration='GREA_SPINE38_RUNTIME',
                           pending=[s['sourceId'] for s in skeletons])
        return {}
    manifest=(provider/'manifest.json').read_bytes()
    metadata=json.loads(manifest)
    if not str(metadata.get('sourceVersion','')).startswith('3.8.'):
        raise ValueError('Spine Unity runtime manifest does not declare a 3.8 source version')
    files=metadata['files']
    with TemporaryDirectory(prefix='grea-spine-meta-') as temp:
        for rel in (*LIBS,'Shaders/Spine-SkeletonGraphic.shader','LICENSE',*('EditorRuntime/'+n for n in LIBS)):
            data=(provider/rel).read_bytes()
            if sha(data)!=files.get(rel):
                raise ValueError('Spine Unity runtime differs from its manifest: '+rel)
            dest=project/RUNTIME/rel
            dest.parent.mkdir(parents=True,exist_ok=True)
            if dest.exists() and dest.read_bytes()!=data:
                raise ValueError('Existing Spine Unity runtime file differs: '+rel)
            dest.write_bytes(data)
            if dest.suffix == '.shader':
                generated_meta(dest, 'spine-renderer-shader', rel)
            if rel.endswith('.dll'):
                scope='editor_only' if rel.startswith('EditorRuntime/') else 'player_exclude_editor'
                gen=_meta_payload('creator-spine38',RUNTIME+'/'+rel,Path(temp).resolve(),'plugin',plugin_scope=scope)
                dest.with_suffix('.dll.meta').write_bytes((Path(temp)/gen['source']).read_bytes())
    package_manifest=project/'Packages/manifest.json'
    if package_manifest.is_file():
        packages=json.loads(package_manifest.read_bytes())
        dependencies=packages.setdefault('dependencies',{})
        for name in ('imageconversion','jsonserialize'):
            dependencies.setdefault('com.unity.modules.'+name,'1.0.0')
        package_manifest.write_text(json.dumps(packages,indent=2,sort_keys=True)+'\n',encoding='utf-8', newline='\n')
    editor=project/'Assets/Game/Editor/Conversion/CreatorSpine38Importer.cs'
    editor.parent.mkdir(parents=True,exist_ok=True)
    editor.write_bytes((TARGETS/'CreatorSpine38Importer.cs').read_bytes())
    runtime=project/'Assets/Game/Scripts/Domain'
    runtime.mkdir(parents=True,exist_ok=True)
    for name in ('CreatorSpinePlayback.cs','CreatorSpine38Driver.cs','CreatorSpine38DataAsset.cs','CreatorSpine38FrameCache.cs'):
        (runtime/name).write_bytes((TARGETS/name).read_bytes())
    paths={}
    for s in skeletons:
        binary=Path(s['skeletonPath'])
        dest=binary.with_suffix('.creatorspine')
        atlas=Path(s['atlasPath'])
        pages=[(atlas.parent/d['targetPage']).as_posix() for d in s['dependencies']]
        (project/dest).write_text(json.dumps(dict(skeleton=skeleton_input(project,binary).as_posix(),atlas=atlas.as_posix(),pages=pages),
                                            ensure_ascii=False,separators=(',',':')), newline='\n')
        generated_meta(project/dest, 'spine-descriptor', dest.as_posix())
        paths[s['sourceId']]=dest.as_posix()
    if receipt is not None:
        receipt.update(status='descriptor_generated', providerManifestSha256=sha(manifest),
                       sourceVersion=metadata['sourceVersion'], descriptors=len(paths))
    return paths
