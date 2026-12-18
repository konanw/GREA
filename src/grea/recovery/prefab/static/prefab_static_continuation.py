"""Immutable, pinned continuation of component families in an existing plan."""
from pathlib import Path,PurePosixPath
import re

from grea.recovery import __version__, io
from grea.recovery.output_limits import check_inventory, copy_verified
from grea.recovery.sources.compiled import fail
from grea.kernel.unity_version import UNITY_PROFILE


SCHEMA='grea-recovery-static-prefab-continuation/1'
_SHA=re.compile(r'^[0-9a-f]{64}$')
_FAMILIES={'materials','animation','mask','sort','layout','text','controls'}
# The Spine 3.8 continuation is retired: Spine uses the 4.3 runtime of the package conversion.
_RETIRED_SPINE_KEYS=('spineRuntime','spineRendering','spineSourceEngine','retainUnassignedSpine')


def _source_engine(request,paths,raws):
    evidence=request.get('sourceEngineEvidence')
    if (not isinstance(evidence,dict)or set(evidence)!={'sourceVersion','files'}
            or evidence['sourceVersion']!='2.4.15'or not isinstance(evidence['files'],list)
            or not 1<=len(evidence['files'])<=32):
        fail('STATIC_CONTINUATION_ENGINE_EVIDENCE_INVALID','sourceEngineEvidence','Expected exact version and bounded source-file pins')
    result=[];seen=set()
    for spec in evidence['files']:
        if (not isinstance(spec,dict)or set(spec)-{'logicalPath','path','sha256','originUrl'}
                or not isinstance(spec.get('logicalPath'),str)or not spec['logicalPath']
                or '\\'in spec['logicalPath']or PurePosixPath(spec['logicalPath']).is_absolute()
                or any(part in ('.','..')for part in spec['logicalPath'].split('/'))
                or PurePosixPath(spec['logicalPath']).as_posix()!=spec['logicalPath']
                or spec['logicalPath']in seen):
            fail('STATIC_CONTINUATION_ENGINE_EVIDENCE_INVALID','sourceEngineEvidence.files','Duplicate or unsafe logical source identity')
        seen.add(spec['logicalPath']);key='engine:'+spec['logicalPath']
        paths[key],raws[key]=_input({'file':{'path':spec.get('path'),'sha256':spec.get('sha256')}},'file')
        result.append(dict(spec,bytes=len(raws[key])))
    return dict(sourceVersion='2.4.15',sourceProfile='cocos-2.4.15-bundle',files=result)


def _summary(result):
    """Keep CLI output bounded; full family evidence remains in the plan."""
    detail=result.get('continuation',result.get('rendering',{}))
    keys=('componentCount','componentReferenceCount','clipSlotCount','sourceEvidenceAssetCount',
          'convertedCurveSlotCount','partialOrEvidenceOnlyCurveSlotCount','sourceDataAssetCount')
    nested=detail.get('summary',{})
    spine_keys=('sourceSpineComponentCount','syncInstanceComponentCount','sourceSkeletonDataAssetCount',
                'missingSourceSkeletonDataReferenceCount','missingSourceObjectReferenceCount',
                'sourceAstcPagesCopiedOpaque','sourceAstcPagesDecoded','rendered','animated',
                'sourceComponentCount','eligibleComponentCount','sourceVisibleEligibleCount','decodedPageCount','dataAssetCount')
    return {'schema':result.get('schema')or detail.get('schema')or detail.get('contract'),'status':result.get('status'),
            **{key:detail[key]for key in keys if key in detail},
            **{key:nested[key]for key in spine_keys if key in nested}}


def _input(request, name):
    spec=request.get(name)
    if not isinstance(spec,dict) or set(spec)!={'path','sha256'}:
        fail('STATIC_CONTINUATION_INPUT_INVALID',name,'Expected absolute path and exact SHA-256')
    if not isinstance(spec['path'],str) or not Path(spec['path']).is_absolute():
        fail('STATIC_CONTINUATION_INPUT_INVALID',name,'Expected an absolute path')
    if not isinstance(spec['sha256'],str) or not _SHA.fullmatch(spec['sha256']):
        fail('STATIC_CONTINUATION_INPUT_INVALID',name,'Expected a lowercase SHA-256')
    path=io.safe(spec['path']);raw=io.read(path,max_bytes=128*1024*1024)
    if io.sha(raw)!=spec['sha256']:
        fail('STATIC_CONTINUATION_INPUT_CHANGED',str(path),'Input differs from its pin')
    return path,raw


def _materials(plan, manifest_path, ir_path, output):
    from grea.recovery.prefab.static.prefab_static_time_materials import prepare as prepare_materials, attach
    relative='Continuation/StaticTimeMaterials'
    prepared=prepare_materials(manifest_path,ir_path,'unity',output/relative)
    if prepared.get('diagnostics'):
        fail('STATIC_CONTINUATION_MATERIAL_GAP','materials',str(prepared['diagnostics']))
    spec=prepared.get('spec')
    if spec is None:
        return plan,{'status':'no_matching_profile','components':0}
    for payload in spec['payloads']:
        payload['source']=relative+'/'+payload['source']
    plan=attach(plan,spec,'unity')
    return plan,{'status':'prepared','components':sum(len(row['spriteBindings'])for row in plan['staticTimeMaterials']['materials']),
                 'materials':len(spec['materials']),'sourceTimeSeconds':0.0,'dynamicBehaviorRecovered':False}


def prepare(request_path, expected_request_sha256, output):
    if not isinstance(expected_request_sha256,str) or not _SHA.fullmatch(expected_request_sha256):
        fail('STATIC_CONTINUATION_REQUEST_HASH',str(request_path),'Expected a lowercase SHA-256')
    request_path=io.safe(request_path);raw=io.read(request_path,max_bytes=1024*1024)
    if io.sha(raw)!=expected_request_sha256:
        fail('STATIC_CONTINUATION_REQUEST_HASH',str(request_path),'Request differs from its pin')
    request=io.load(raw)
    allowed={'schema','schemaVersion','plan','planManifest','ir','sourceManifest','families','sourceEngineEvidence'}
    if isinstance(request,dict) and ('spine' in (request.get('families') or []) or set(request)&set(_RETIRED_SPINE_KEYS)):
        fail('SPINE_38_STAGE_RETIRED','families','The Spine 3.8 static continuation is retired; Spine uses the 4.3 runtime of the package conversion')
    if (not isinstance(request,dict)or set(request)-allowed or request.get('schema')!=SCHEMA
            or type(request.get('schemaVersion'))is not int or request['schemaVersion']!=1):
        fail('STATIC_CONTINUATION_REQUEST_INVALID',str(request_path),'Unsupported continuation request')
    families=request.get('families',['materials','animation'])
    if (not isinstance(families,list)or not families or any(not isinstance(x,str)or x not in _FAMILIES for x in families)
            or len(set(families))!=len(families)):
        fail('STATIC_CONTINUATION_FAMILIES_INVALID','families','Expected distinct supported component families')
    paths={};raws={}
    for name in ('plan','planManifest','ir','sourceManifest'):
        paths[name],raws[name]=_input(request,name)
    source_engine=None
    if set(families)&{'mask','layout','text'}:
        source_engine=_source_engine(request,paths,raws)
    elif 'sourceEngineEvidence'in request:
        source_engine=_source_engine(request,paths,raws)
    if paths['planManifest']!=paths['plan'].parent/'manifest.json':
        fail('STATIC_CONTINUATION_SOURCE_MISMATCH','planManifest','Expected the plan owning stage manifest')
    plan=io.stage_document(paths['plan']);ir=io.stage_document(paths['ir'])
    manifest=io.load(raws['sourceManifest'],max_nodes=8_000_000)
    if not all(isinstance(value,dict)for value in (plan,ir,manifest)):
        fail('STATIC_CONTINUATION_INPUT_INVALID','inputs','Expected JSON objects')
    if (plan.get('targetProfile')!=UNITY_PROFILE or plan.get('schemaVersion')!=1
            or ir.get('sourceProfile')!='cocos-2.4.15-bundle' or manifest.get('sourceProfile')!=ir.get('sourceProfile')
            or manifest.get('sourceVersion')!='2.4.15'):
        fail('STATIC_CONTINUATION_PROFILE_UNSUPPORTED','profile','Expected the Cocos 2.4.15 to native Unity UI profile')
    if (plan.get('sourceIrSha256')!=io.sha(raws['ir'])
            or plan.get('sourceManifestSha256')!=io.sha(raws['sourceManifest'])
            or ir.get('sourceManifestSha256')!=io.sha(raws['sourceManifest'])
            or io.safe(plan.get('sourceManifestPath',''))!=paths['sourceManifest']):
        fail('STATIC_CONTINUATION_SOURCE_MISMATCH','inputs','Plan, IR and source manifest do not share exact pins')
    inventory=io.load(raws['planManifest'],max_nodes=8_000_000)
    check_inventory(inventory['files'],inventory,str(paths['plan']))
    out=io.new_output(output,[request_path,*[p.parent for p in paths.values()]])
    stage=out/'plan';stage.mkdir()
    for row in inventory['files']:
        if row['path']==paths['plan'].name:continue
        copy_verified(io.inside(paths['plan'].parent,row['path']),io.inside(stage,row['path']),row['sha256'],row['bytes'])
    results={}
    if 'materials'in families:
        plan,results['materials']=_materials(plan,paths['sourceManifest'],paths['ir'],stage)
    if 'animation'in families:
        from grea.recovery.prefab.static.prefab_static_animation_continuation import prepare as prepare_animation
        result=prepare_animation(plan,ir,manifest,stage)
        plan=result['plan'];results['animation']=_summary(result)
    if 'controls' in families:
        from grea.recovery.prefab.static.prefab_static_controls import prepare as prepare_controls
        plan['staticControls'] = prepare_controls(plan, manifest)
        results['controls'] = dict(status='prepared', componentCount=len(plan['staticControls']['bindings']),
                                   behavior='disabled-static-data-only', sourceBusinessExecuted=False)
    for family in ('mask','sort','layout','text'):
        if family not in families:continue
        if family=='mask':from grea.recovery.prefab.static.prefab_static_mask_continuation import prepare as prepare_family
        elif family=='sort':from grea.recovery.prefab.static.prefab_static_sort_continuation import prepare as prepare_family
        elif family=='layout':from grea.recovery.prefab.static.prefab_static_layout_continuation import prepare as prepare_family
        else:from grea.recovery.prefab.static.prefab_static_text_continuation import prepare as prepare_family
        result=prepare_family(plan,ir,manifest,stage,source_evidence=source_engine)
        plan=result['plan'];results[family]=result['summary']
    if (io.sha(io.read(request_path,max_bytes=1024*1024))!=expected_request_sha256
            or any(io.sha(io.read(path,max_bytes=128*1024*1024))!=io.sha(raws[name])for name,path in paths.items())):
        fail('STATIC_CONTINUATION_INPUT_CHANGED','inputs','A frozen input changed during continuation; output is incomplete')
    plan['toolVersion']=__version__
    plan['staticContinuation']={'schema':SCHEMA,'parentPlanSha256':io.sha(raws['plan']),
                                'families':families,'sourceBusinessExecuted':False,'native':'not_run'}
    io.write_json(stage/'plan.json',plan);io.finish(stage,plan)
    report={'schema':SCHEMA,'schemaVersion':1,'toolVersion':__version__,'preparationStatus':'prepared',
            'requestSha256':expected_request_sha256,'inputs':{name:{'path':str(path),'sha256':io.sha(raws[name])}for name,path in paths.items()},
            'planPath':str(stage/'plan.json'),'familyResults':results,'native':'not_run','visual':'not_run',
            'sourceBusinessExecuted':False,'diagnostics':[]}
    io.finish(out,report)
    return report
