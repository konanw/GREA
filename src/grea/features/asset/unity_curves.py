"""Recover standalone curve data through Unity's native object serializer.

Curve values remain editable AnimationCurve assets, not approximated samples.
Only explicit embedded layouts containing curves and primitive fields are accepted.
"""
import argparse
import copy
import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.features.asset.pinned_bundles import pinned_bundles
from grea.features.config.unity_data import META
from grea.recovery.layout import LayoutPlanner
from grea.recovery.unity.unity_code_model import CS_KEYWORDS
from grea.recovery.unity.unity_source_formats import load as load_unity_source
from grea.kernel.unity_version import require_project


def curve_check(value):
    if set(value)!={'m_Curve','m_PreInfinity','m_PostInfinity','m_RotationOrder'}:
        raise ValueError('Unknown AnimationCurve layout')
    keys=value['m_Curve']
    if not 1<=len(keys)<=100000:raise ValueError('Expected bounded nonempty curve')
    previous=-math.inf
    for key in keys:
        if set(key)!={'time','value','inSlope','outSlope','weightedMode','inWeight','outWeight'}:
            raise ValueError('Unknown keyframe layout')
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in key.values()):
            raise ValueError('Nonfinite curve requires a separate native adapter')
        if key['weightedMode'] not in (0,1,2,3) or key['time']<=previous:
            raise ValueError('Invalid keyframe weight mode or unordered time')
        previous=key['time']
    if any(type(value[k])is not int for k in ('m_PreInfinity','m_PostInfinity','m_RotationOrder')):
        raise ValueError('Curve metadata must be integral')


def asset_fields(node,data):
    fields={};curves=[]
    for child in node.m_Children:
        name=child.m_Name;typ=child.m_Type
        if name in META or name=='m_Name':continue
        if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',name) or name in fields:
            raise ValueError('Unsupported curve field name')
        value=data[name]
        if typ=='AnimationCurve':curve_check(value);curves.append(name)
        elif typ=='float':
            if type(value)not in (int,float) or not math.isfinite(value):raise ValueError('Nonfinite scalar field')
        elif typ=='int':
            if type(value)is not int or not -(2**31)<=value<2**31:raise ValueError('Invalid integer field')
        elif typ=='bool':
            if type(value)is not bool:raise ValueError('Invalid bool field')
        elif typ=='string':
            if not isinstance(value,str):raise ValueError('Invalid string field')
        else:raise ValueError('Curve asset field needs an explicit adapter: '+typ)
        fields[name]=typ
    if not curves:raise ValueError('No AnimationCurve fields found')
    return fields,curves


def prepare(args):
    import UnityPy
    from UnityPy.helpers.TypeTreeHelper import write_typetree
    from UnityPy.streams import EndianBinaryWriter
    manifest,sources=pinned_bundles(args.manifest,args.expected_manifest)
    spec=json.loads(manifest.read_bytes());selection=spec.get('objects',[])
    if not 1<=len(selection)<=1000:raise ValueError('Select 1..1000 curve objects')
    selected={r['identity']:r for r in selection}
    if len(selected)!=len(selection):raise ValueError('Duplicate selected curve identity')
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+[abfp][0-9]+',args.editor_version):raise ValueError('Exact Editor version required')
    records=[];types={};seen=set();planner=LayoutPlanner('unity')
    for path,pin in sources:
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pin['sha256']:raise ValueError('Source changed')
        env=load_unity_source(raw)
        scripts={(o.assets_file.name,o.path_id):o.read_typetree() for o in env.objects if o.type.name=='MonoScript'}
        for obj in env.objects:
            identity=obj.assets_file.name.lower()+':'+str(obj.path_id)
            if identity not in selected:continue
            if identity in seen:raise ValueError('Repeated source identity')
            seen.add(identity)
            if obj.type.name!='MonoBehaviour' or not obj.serialized_type.node:raise ValueError('Embedded curve data TypeTree required')
            data=obj.read_typetree();ptr=data['m_Script']
            if data['m_GameObject']['m_PathID'] or ptr['m_FileID']:raise ValueError('Only standalone data with local type identity is supported')
            script=scripts.get((obj.assets_file.name,ptr['m_PathID']))
            if not script:raise ValueError('Missing source MonoScript')
            typ='.'.join(filter(None,[script['m_Namespace'],script['m_ClassName']]))
            if typ!=selected[identity]['sourceType']:raise ValueError('Selected curve type differs')
            if any(not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',part) or part in CS_KEYWORDS for part in typ.split('.')):raise ValueError('Unsupported source class name')
            fields,curves=asset_fields(obj.serialized_type.node,data)
            if typ in types and types[typ]!=fields:raise ValueError('Conflicting curve class layouts')
            types[typ]=fields
            writer=EndianBinaryWriter(endian=obj.reader.endian)
            write_typetree(data,obj.serialized_type.node,writer,obj.assets_file)
            if writer.bytes!=obj.get_raw_data():raise ValueError('Source curve binary roundtrip differs')
            target=planner.path(identity,'animation','.asset',metadata={'sourceName':data['m_Name'],'logicalPath':'Animations/Curves/'+data['m_Name']})
            payload={k:v for k,v in data.items() if k not in META}
            native=copy.deepcopy(payload)
            for child in obj.serialized_type.node.m_Children:
                if child.m_Name not in curves:continue
                vector=next(c for c in child.m_Children if c.m_Name=='m_Curve')
                keyframe=vector.m_Children[0].m_Children[1]
                if child.m_Version!=2 or keyframe.m_Version!=3:raise ValueError('Unsupported native curve serialization version')
                native[child.m_Name]['serializedVersion']=child.m_Version
                for key in native[child.m_Name]['m_Curve']:key['serializedVersion']=keyframe.m_Version
            records.append(dict(identity=identity,sourceType=typ,typeName='Game.RecoveredAssets.'+typ,target=target,
                sourceBundleSha256=pin['sha256'],sourceObjectSha256=hashlib.sha256(obj.get_raw_data()).hexdigest(),
                data=payload,nativeData=native,curves=curves,fields=fields))
    if set(selected)!=seen:raise ValueError('Selected curve object not found')
    if len(json.dumps(records,allow_nan=False).encode())>64*1024**2:raise ValueError('Curve plan exceeds 64 MiB')
    out=new_output(args.output,[manifest,*(p for p,_ in sources)]);project=out/'Unity'
    (project/'Packages').mkdir(parents=True);(project/'ProjectSettings').mkdir()
    write_json(project/'Packages/manifest.json',dict(dependencies={'com.unity.nuget.newtonsoft-json':'3.2.2','com.unity.modules.jsonserialize':'1.0.0'}))
    (project/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: '+args.editor_version+'\n', newline="\n")
    for typ,fields in types.items():
        namespace,_,name=typ.rpartition('.');namespace='Game.RecoveredAssets'+('.'+namespace if namespace else '')
        path=project/'Assets/Game/Scripts/Services/RecoveredAssets'/typ.replace('.','/')/(name+'.cs')
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text('using UnityEngine;\nnamespace '+namespace+' {\n public sealed class '+name+' : ScriptableObject {\n'+''.join('  public '+t+' @'+n+';\n' for n,t in fields.items())+' }\n}\n', newline="\n")
    write_json(out/'curve-plan.json',dict(schemaVersion=1,sourceManifestSha256=args.expected_manifest,project=str(project),records=records,native='not_run',business='not_verified'))
    return dict(status='prepared',report=str(out/'curve-plan.json'),project=str(project),assets=len(records),curves=sum(len(r['curves']) for r in records),native='not_run')


def verify(args):
    project,plan,editor=safe(args.project),safe(args.plan),safe(args.unity_editor)
    if (project/'Temp/UnityLockfile').exists():raise ValueError('Close the project before curve verification')
    if not (project/'ProjectSettings/ProjectVersion.txt').is_file() or not editor.is_file():raise ValueError('Unity project and Editor required')
    if not 30<=args.budget_seconds<=7200:raise ValueError('Invalid Editor budget')
    raw=plan.read_bytes()
    if len(raw)>64*1024**2 or hashlib.sha256(raw).hexdigest()!=args.expected_plan:raise ValueError('Curve plan changed or exceeds budget')
    doc=json.loads(raw)
    if not 1<=len(doc['records'])<=1000:raise ValueError('Bounded curve plan required')
    for row in doc['records']:
        path=safe(project/row['target'])
        if not row['target'].startswith('Assets/Game/Content/Animations/') or path.suffix!='.asset' or not path.is_relative_to(project):raise ValueError('Unsafe curve asset path')
    probe=project/'Assets/Game/Editor/Validators/CurveReadback.cs'
    if probe.exists() or Path(str(probe)+'.meta').exists():raise ValueError('Temporary curve probe path occupied')
    template=Path(__file__).with_name('CurveReadback.cs.txt').read_bytes()
    out=new_output(args.output,[project,plan,editor]);(out/'curve-plan.json').write_bytes(raw)
    created=[];parent=probe.parent
    while not parent.exists():
        if Path(str(parent)+'.meta').exists():raise ValueError('Orphan metadata occupies probe path')
        created.append(parent);parent=parent.parent
    try:
        for folder in reversed(created):folder.mkdir()
        probe.write_bytes(template)
        with (out/'process.log').open('wb') as log:
            require_project(project)
            result=subprocess.run([str(editor),'-batchmode','-nographics','-projectPath',str(project),'-executeMethod','Grea.CurveVerification.CurveReadback.Run','-logFile',str(out/'unity.log')],env=dict(os.environ,GREA_CURVE_OUT=str(out),GREA_CURVE_PHASE=args.phase),stdout=log,stderr=subprocess.STDOUT,timeout=args.budget_seconds)
        if result.returncode:raise ValueError('Native curve verification failed; inspect '+str(out))
        report=json.loads((out/'result.json').read_bytes())
        if report.get('error') or report['assets']!=len(doc['records']):raise ValueError('Incomplete curve verification')
        return dict(status='ok',report=str(out/'result.json'),assets=report['assets'],curves=report['curves'],samples=report['samples'],nativeReadback='curve-fields-and-play-mode-evaluation',business='not_verified')
    except subprocess.TimeoutExpired as error:raise ValueError('Curve verification timed out; inspect '+str(out)) from error
    finally:
        if probe.exists() and probe.read_bytes()==template:probe.unlink();Path(str(probe)+'.meta').unlink(missing_ok=True)
        for folder in created:
            if folder.is_dir() and not any(folder.iterdir()):folder.rmdir();Path(str(folder)+'.meta').unlink(missing_ok=True)


def commands():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    for action,operation in [('prepare-curve-data',prepare),('verify-curve-data',verify)]:
        parser=argparse.ArgumentParser()
        required=('manifest','expected-manifest','editor-version','output') if operation is prepare else ('project','plan','expected-plan','unity-editor','output')
        for flag in required:parser.add_argument('--'+flag,required=True)
        if operation is verify:
            parser.add_argument('--phase',choices=('import','cold'),required=True);parser.add_argument('--budget-seconds',type=int,default=1800)
        yield Command('asset',action,(),parser,dict(command='asset',action=action),
            'Recover source-bound AnimationCurve data.' if operation is prepare else 'Verify native curve fields and Play Mode evaluation.',
            structured(lambda a,op=operation:development_result(a,operation=op)))
