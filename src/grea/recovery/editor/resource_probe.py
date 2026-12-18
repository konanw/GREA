"""Prepare a minimal, frozen resource-only Unity shader probe from an owned candidate."""

from grea.recovery.io import safe, inside, read, load, sha, stage_manifest, write_json, new_output, finish
from grea.recovery.sources.containers import fingerprint
from grea.recovery.sources.compiled import fail
from grea.recovery.layout.standard import find_analysis
from grea.kernel.unity_version import UNITY_PROFILE


def prepare_shader(candidate,expected_manifest,source_id,output):
    """Select an exact preserved Effect from a frozen candidate; no game adoption."""
    from grea.recovery.shader.shader_profiles import describe, export_profile, prepare_probe
    root=safe(candidate)
    if fingerprint(root/'manifest.json')!=expected_manifest:fail('RESOURCE_PROBE_IDENTITY',str(root),'Expected exact frozen manifest')
    manifest=stage_manifest(root);owned={f['path']:f for f in manifest['files']}
    def selected(relative):
        raw=read(inside(root,relative),max_bytes=32*1024*1024);entry=owned.get(relative,{})
        if sha(raw)!=entry.get('sha256') or len(raw)!=entry.get('bytes'):fail('RESOURCE_PROBE_SOURCE_CHANGED',relative,'Exact selected candidate bytes required')
        return raw
    catalog_path=find_analysis(root,'resource-catalog.json').relative_to(root).as_posix();catalog=load(selected(catalog_path))
    matches=[r for r in catalog.get('shaders',[])if r.get('sourceId')==source_id]
    if len(matches)!=1:fail('RESOURCE_PROBE_SHADER_IDENTITY',source_id,'One exact catalog identity required')
    effects=[f for f in matches[0].get('files',[])if f['path'].endswith('/EffectDescription.json')]
    if len(effects)!=1:fail('RESOURCE_PROBE_SHADER_IDENTITY',source_id,'Exact preserved EffectDescription required')
    raw=selected(effects[0]['path']);effect=load(raw)
    profile=describe(effect,effect_sha256=sha(raw))
    if sha(raw)!=effects[0]['sha256'] or not profile['supported'] or profile['sourceId']!=source_id:
        fail('RESOURCE_PROBE_SHADER_PROFILE',source_id,'Only the exact supported program and macro assignment may be probed')
    out=new_output(output,[root]);subset=out/'UnityCandidate';(subset/'Assets').mkdir(parents=True)
    exported=export_profile(effect,subset,'resource-probe-'+expected_manifest[:12],source_id,effect_sha256=sha(raw))
    if not exported['written']:fail('RESOURCE_PROBE_SHADER_PROFILE',source_id,'Source identity is unsupported; original candidate was not modified')
    proof=dict(schemaVersion=1,sourceCandidateManifestSha256=expected_manifest,sourceId=source_id,effectSha256=sha(raw),
               catalogSha256=fingerprint(root/catalog_path),originalSourceCodeExecuted=False,sourceHierarchyIncluded=False,gameplayIncluded=False)
    write_json(subset/'Analysis/Evidence/resource-probe-input.json',proof)
    finish(subset,dict(schemaVersion=1,targetProfile=UNITY_PROFILE,scopeMode='resource-probe-only',diagnostics=[]))
    plan=prepare_probe(subset,exported['profile'],source_id,out/'NativeProbe')
    receipt=dict(proof,status='prepared',profile=exported['profile']['profile'],candidate=str(subset),
                 candidateManifestSha256=fingerprint(subset/'manifest.json'),probeProject=plan['probeProject'],method=plan['method'],editorValidation='not_run')
    write_json(out/'resource-probe.json',receipt)
    return dict(status='prepared',candidate=str(subset),probeProject=plan['probeProject'],method=plan['method'],report=str(out/'resource-probe.json'))
