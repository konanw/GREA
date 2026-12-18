"""Source-pinned audio key/routing catalog; scheduling remains explicit caller policy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from grea.kernel.io import safe, new_output, write_json
from grea.development.configuration_v3 import generate_sources, check_schema, schema_errors, parse_json
from .recovered_layout import copy_asset
from grea.kernel.unity_version import require_project

CONFIG='Assets/Game/Content/Config/Audio/AudioSettings.json'
CATALOG='Assets/Game/Content/Audio/Common/AudioCatalog.asset'
DOMAIN='Assets/Game/Scripts/Domain/Audio'
SERVICE='Assets/Game/Scripts/Services/Audio/AudioCatalog.cs'
SHARED='Assets/Game/Scripts/Domain/Configuration/ConfigurationJsonRuntime.g.cs'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pinned(path, expected):
    path=safe(path)
    if path.stat().st_size>32*1024**2 or digest(path)!=expected:raise ValueError('Pinned audio input changed or exceeds budget')
    return json.loads(path.read_bytes())


def schema():
    def obj(props):return dict(type='object',properties=props,required=list(props),additionalProperties=False)
    def integer():return dict(type='integer',bits=32)
    def number():return dict(type='decimal')
    def string():return dict(type='string')
    pair=obj({'x':number(),'y':number()})
    clip=obj({'Path':string(),'Weight':integer(),'Volume':number()})
    setting=obj(dict(key=string(),Volume=pair,MiniGameVolume=pair,Pitch=pair,PlayMode=integer(),
        ClipPaths=dict(type='array',items=clip),MixerGroup=integer(),EndPauseTime=number(),
        MaxPlayNumOnce=integer(),FadeOutTime=number(),FadeInTime=number(),AudioLevel=integer()))
    return dict(schemaVersion=2,id='AudioSettings',namespace='Game.Audio.Configuration',rootName='AudioSettingsDocument',
        root=obj(dict(schemaVersion=dict(type='integer',minimum=1,maximum=1),settings=dict(type='array',items=setting))))


def group_paths(groups):
    by_id={g['groupId']:g for g in groups};parents={}
    if len(by_id)!=len(groups):raise ValueError('Duplicate Mixer group identity')
    for g in groups:
        for child in g['children']:
            if child not in by_id or child in parents:raise ValueError('Invalid Mixer hierarchy')
            parents[child]=g['groupId']
    def path(gid,seen):
        if gid in seen:raise ValueError('Cyclic Mixer hierarchy')
        return ((path(parents[gid],seen|{gid})+'/') if gid in parents else '')+by_id[gid]['name']
    result={}
    for gid,g in by_id.items():
        full=path(gid,set());relative=full.partition('/')[2]
        if relative in result:raise ValueError('Ambiguous Mixer path')
        result[relative]=dict(path=full,fileId=g['fileId'],groupId=gid)
    return result


def prepare(args):
    project=safe(args.project)
    if (project/'Temp/UnityLockfile').exists():raise ValueError('Close the source candidate')
    audio=pinned(args.audio_plan,args.expected_audio_plan)
    mixer=pinned(args.mixer_plan,args.expected_mixer_plan)
    spec=pinned(args.spec,args.expected_spec)
    if spec.get('schemaVersion')!=1 or not 1<=len(spec['clips'])<=10000 or not 1<=len(spec['settings'])<=10000:
        raise ValueError('Bounded audio routing spec required')
    for evidence in spec['evidence']:
        p=safe(Path(args.spec).parent/evidence['path'])
        if digest(p)!=evidence['sha256']:raise ValueError('Audio source evidence changed')
    if not 1<=len(spec['evidence'])<=100:raise ValueError('Bounded source routing evidence required')
    if not 1<=len(spec['routes'])<=1024:raise ValueError('Bounded Mixer routes required')
    rows={r['identity']:r for r in audio['records']};clips=[];keys=set();paths={}
    if audio.get('failures') or not 1<=len(rows)==len(audio['records'])<=10000:raise ValueError('Complete unique audio plan required')
    for item in spec['clips']:
        if not item['key'] or item['key'] in keys or item['identity'] not in rows:raise ValueError('Unknown clip identity or duplicate key')
        keys.add(item['key']);row=rows[item['identity']];rel=row['target'];p=safe(project/rel)
        if not rel.startswith('Assets/Game/Content/Audio/') or not p.is_relative_to(project) or digest(p)!=row['sha256']:raise ValueError('Changed or invalid prepared audio')
        if not safe(str(p)+'.meta').is_file():raise ValueError('Audio must be natively imported first')
        if rel in paths and paths[rel]!=row['sha256']:raise ValueError('Conflicting audio target identity')
        paths[rel]=row['sha256'];clips.append(dict(item,target=rel,sha256=row['sha256']))
    rel=mixer['target'];p=safe(project/rel)
    if not rel.startswith('Assets/Game/Content/Audio/') or not p.is_relative_to(project) or digest(p)!=mixer['sha256']:raise ValueError('Changed Mixer')
    paths[rel]=mixer['sha256'];available=group_paths(mixer['verified']['groups']);routes=[];enums=set()
    for r in spec['routes']:
        if type(r['enum']) is not int or r['enum'] in enums or r['path'] not in available:raise ValueError('Unknown or duplicate Mixer route')
        enums.add(r['enum']);routes.append(dict(r,**{k:v for k,v in available[r['path']].items() if k!='path'},fullPath=available[r['path']]['path']))
    metadata={rel:digest(safe(str(project/rel)+'.meta')) for rel in paths}
    if sum((project/rel).stat().st_size for rel in paths)>8*1024**3:raise ValueError('Audio routing assets exceed 8 GiB')
    config=dict(schemaVersion=1,settings=spec['settings']);definition=schema();check_schema(definition)
    problems,_=schema_errors(definition,parse_json(json.dumps(config).encode(),'audio settings'))
    if problems:raise ValueError('Invalid audio settings: '+str(problems)[:600])
    names=set();empty=[]
    for row in spec['settings']:
        if not row['key'] or row['key'] in names or row['MixerGroup'] not in enums:raise ValueError('Duplicate setting or missing route')
        names.add(row['key'])
        for pair in ('Volume','MiniGameVolume','Pitch'):
            if row[pair]['x']>row[pair]['y']:raise ValueError('Inverted audio range')
        for index,c in enumerate(row['ClipPaths']):
            if not c['Path']:empty.append(dict(key=row['key'],index=index))
            elif c['Path'] not in keys:raise ValueError('Unknown clip key: '+c['Path'])
    out=new_output(args.output,[project,safe(args.spec),safe(args.audio_plan),safe(args.mixer_plan)])
    dest=out/'Unity'
    for rel,sha in paths.items():
        for suffix in ('','.meta'):
            source=project/(rel+suffix);target=dest/(rel+suffix);target.parent.mkdir(parents=True,exist_ok=True)
            copy_asset(source,target)
        if digest(dest/rel)!=sha or digest(Path(str(dest/rel)+'.meta'))!=metadata[rel]:raise ValueError('Audio or metadata changed during copying')
    generated=generate_sources(definition)
    scripts=dest/DOMAIN;scripts.mkdir(parents=True)
    (scripts/'AudioSettingsDtos.g.cs').write_text(generated['ConfigurationDtos.g.cs'].replace('auto-generated by GreaDevelopment','auto-generated by GREA'), newline="\n")
    runtime=generated['ConfigurationJsonRuntime.g.cs'].replace('namespace Game.Audio.Configuration {','namespace Game.Configuration {').replace('auto-generated by GreaDevelopment','auto-generated by GREA')
    p=dest/SHARED;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(runtime, newline="\n")
    catalog=Path(__file__).with_name('AudioCatalog.cs.txt').read_text().replace('__SCHEMA__',json.dumps(json.dumps(definition,separators=(',',':'))))
    service=dest/SERVICE;service.parent.mkdir(parents=True,exist_ok=True);service.write_text(catalog, newline="\n")
    write_json(dest/CONFIG,config)
    write_json(dest/'Packages/manifest.json',dict(dependencies={'com.unity.modules.audio':'1.0.0','com.unity.modules.jsonserialize':'1.0.0','com.unity.nuget.newtonsoft-json':'3.2.2'}))
    version=(project/'ProjectSettings/ProjectVersion.txt').read_text();p=dest/'ProjectSettings/ProjectVersion.txt';p.parent.mkdir();p.write_text(version, newline="\n")
    plan=dict(schemaVersion=1,clips=clips,routes=routes,mixer=mixer['target'],mixerSha256=mixer['sha256'],config=CONFIG,configSha256=digest(dest/CONFIG),catalog=CATALOG,
        settings=len(names),slots=sum(len(r['ClipPaths']) for r in spec['settings']),emptySlots=empty,
        inputs=dict(spec=args.expected_spec,audio=args.expected_audio_plan,mixer=args.expected_mixer_plan),
        generated=[dict(path=p.relative_to(dest).as_posix(),sha256=digest(p)) for p in [scripts/'AudioSettingsDtos.g.cs',dest/SERVICE,dest/SHARED]],
        scope='Native key, settings and Mixer bindings; original selection, fading, concurrency and business triggers are not restored')
    write_json(out/'routing-plan.json',plan)
    return dict(status='prepared',project=str(dest),report=str(out/'routing-plan.json'),settings=len(names),clips=len(clips),routes=len(routes),emptySlots=empty)


def verify(args):
    project,editor=safe(args.project),safe(args.unity_editor)
    plan=pinned(args.plan,args.expected_plan)
    if plan.get('schemaVersion')!=1 or not 1<=len(plan['clips'])<=10000 or not 1<=plan['settings']<=10000 or not 1<=len(plan['routes'])<=1024:raise ValueError('Bounded routing plan required')
    if (project/'Temp/UnityLockfile').exists() or not editor.is_file():raise ValueError('Closed Unity project and installed Editor required')
    if not 30<=args.budget_seconds<=7200:raise ValueError('Invalid Editor budget')
    for row in [*plan['clips'],dict(target=plan['config'],sha256=plan['configSha256']),dict(target=plan['mixer'],sha256=plan['mixerSha256']),*[dict(target=r['path'],sha256=r['sha256']) for r in plan['generated']]]:
        p=safe(project/row['target'])
        if not row['target'].startswith('Assets/Game/') or not p.is_relative_to(project) or digest(p)!=row['sha256']:raise ValueError('Routing input changed or escaped project')
    probe=project/'Assets/Game/Editor/Validators/AudioRoutingReadback.cs'
    if probe.exists() or Path(str(probe)+'.meta').exists():raise ValueError('Probe path occupied')
    out=new_output(args.output,[project,editor,safe(args.plan)]);write_json(out/'plan.json',plan)
    raw=Path(__file__).with_name('AudioRoutingReadback.cs.txt').read_bytes();created=[];parent=probe.parent
    while not parent.exists():
        if Path(str(parent)+'.meta').exists():raise ValueError('Orphan probe folder metadata')
        created.append(parent);parent=parent.parent
    try:
        for p in reversed(created):p.mkdir()
        probe.write_bytes(raw)
        with (out/'process.log').open('wb') as log:
            require_project(project)
            run=subprocess.run([str(editor),'-batchmode','-projectPath',str(project),'-logFile',str(out/'unity.log'),'-executeMethod','Grea.AudioRecovery.AudioRoutingReadback.Run'],
                env=dict(os.environ,GREA_AUDIO_ROUTING_OUT=str(out),GREA_AUDIO_ROUTING_PHASE=args.phase),stdout=log,stderr=log,timeout=args.budget_seconds)
        if run.returncode:raise ValueError('Native routing verification failed: '+str(out))
        result=json.loads((out/'result.json').read_bytes())
        if result.get('error') or result['clips']!=len(plan['clips']) or result['settings']!=plan['settings'] or result['routes']!=len(plan['routes']) or result['played']!=plan['slots']-len(plan['emptySlots']) or result['empty']!=len(plan['emptySlots']) or not all(result[k] for k in ('editReload','badConfigRejected','unknownKeyRejected')):
            raise ValueError('Incomplete routing validation')
        return dict(status='ok',report=str(out/'result.json'),**result,scope=plan['scope'])
    finally:
        if probe.exists() and probe.read_bytes()==raw:probe.unlink();Path(str(probe)+'.meta').unlink(missing_ok=True)
        for p in created:
            if p.exists() and not any(p.iterdir()):p.rmdir();Path(str(p)+'.meta').unlink(missing_ok=True)


def commands():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    for action,operation in [('prepare-audio-routing',prepare),('verify-audio-routing',verify)]:
        p=argparse.ArgumentParser()
        flags=('project','audio-plan','expected-audio-plan','mixer-plan','expected-mixer-plan','spec','expected-spec','output') if operation==prepare else ('project','plan','expected-plan','unity-editor','output')
        for flag in flags:p.add_argument('--'+flag,required=True)
        if operation==verify:
            p.add_argument('--phase',choices=('import','cold'),required=True);p.add_argument('--budget-seconds',type=int,default=1800)
        yield Command('asset',action,(),p,dict(command='asset',action=action),'Prepare or verify source-pinned JSON audio settings and native clip/Mixer routing.',structured(lambda a,op=operation:development_result(a,operation=op)))
