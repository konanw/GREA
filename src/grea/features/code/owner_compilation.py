"""Compile every renderable owner in one candidate-only workspace, without omission."""
import argparse,hashlib,json,re
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.development.csharp import inspect
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.recovery.code.wasm.method_type_owners import ordinary_types
from grea.recovery.code.wasm.method_companions import BUILTIN_SOURCES


def check(args):
    manifest=safe(args.manifest);spec=json.loads(pinned(manifest,args.expected_manifest));base=manifest.parent
    if spec.get('schemaVersion')!=1:raise ValueError('Expected owner compilation schemaVersion 1')
    rp=safe(base/spec['ownerReport']['path']);report=json.loads(pinned(rp,spec['ownerReport']['sha256']));providers=spec.get('sourceProviders',[]);references=spec['references'];defines=spec.get('defines',[])
    if not isinstance(providers,list)or len(providers)>128 or not isinstance(references,list)or not 1<=len(references)<=1024 or not isinstance(defines,list)or len(defines)>1024 or any(not isinstance(d,str)or not re.fullmatch(r'[A-Za-z_]\w*',d)for d in defines):raise ValueError('Bounded compiler inputs required')
    prepared=[];provided=set()
    for row in providers:
        path=safe(base/row['path']);raw=pinned(path,row['sha256']);names=ordinary_types(raw)
        if not names and 'declaredTypes' in row:
            selected=row['declaredTypes'];ev=row.get('reviewedEvidence',{})
            if not isinstance(selected,list)or not 1<=len(selected)<=64 or any(not isinstance(n,str)or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',n)for n in selected)or len(set(selected))!=len(selected):raise ValueError('Bounded explicit provider type identities required')
            if not ev or not pinned(safe(base/ev['path']),ev['sha256']).strip():raise ValueError('Conditional provider requires pinned review evidence')
            names=set(selected)
        if not names or names&provided:raise ValueError('Providers must have unique ordinary owner identities')
        prepared.append((path,raw));provided|=names
    refs=[str(safe(base/row['path']))for row in references]
    if len(set(refs))!=len(refs):raise ValueError('Duplicate compilation reference')
    reference_bytes=[pinned(Path(path),row['sha256'])for path,row in zip(refs,references)]
    out=new_output(args.output,[manifest]);src=out/'sources';src.mkdir();mapping=[];skipped=[]
    refdir=out/'references';refdir.mkdir();original_refs=list(refs);refs=[]
    for i,(path,data)in enumerate(zip(original_refs,reference_bytes)):
        frozen=refdir/(str(i)+'-'+Path(path).name);frozen.write_bytes(data);refs.append(str(frozen))
    def add(name,data,**identity):
        p=src/name
        if p.exists():raise ValueError('Duplicate compilation source')
        p.write_bytes(data);mapping.append(dict(path=str(p),sha256=hashlib.sha256(data).hexdigest(),**identity))
    for owner in report['owners']:
        if 'candidate'not in owner or owner.get('memberFragment'):continue
        if owner['type']in provided:skipped.append(dict(typeIndex=owner['typeIndex'],type=owner['type'],reason='explicit-fixed-native-provider'));continue
        data=pinned(rp.parent/owner['candidate'],owner['candidateSha256']);add(str(owner['typeIndex'])+'.cs',data,typeIndex=owner['typeIndex'],type=owner['type'],origin='source-generated-candidate')
    for i,(path,raw)in enumerate(prepared):add('provider-'+str(i)+'.cs',raw,original=str(path),origin='current-native-provider',recoveredSourceCredit=False)
    for key in spec.get('runtimeSupport',[]):
        if key not in BUILTIN_SOURCES:raise ValueError('Unknown runtime helper')
        path=BUILTIN_SOURCES[key];add(path.name,path.read_bytes(),origin='GREA-support',recoveredSourceCredit=False)
    toolchain=dict(assemblies=[dict(name='GreaRecoveredCandidateCheck',sourceFiles=[m['path']for m in mapping],references=refs,defines=defines,languageVersion='latest',allowUnsafe=True)])
    write_json(out/'toolchain.json',toolchain);write_json(out/'request.json',spec);write_json(out/'inputs.json',dict(sourceFiles=mapping,sourceProviderTypes=sorted(provided),providerReplacements=skipped,referenceHashes={p:row['sha256']for p,row in zip(refs,references)},originalReferences=original_refs,scope='Aggregate candidate compilation; not original assembly, behavior or adoption evidence.'))
    result=inspect(src,out/'result',toolchain);write_json(out/'receipt.json',result);return dict(result,inputs=str(out/'inputs.json'),projectChanged=False)


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','check-owner-candidates',(),parser,dict(command='code',action='check-owner-candidates'),'Compile all renderable original owner candidates with pinned references/providers; preserve every diagnostic and distinguish compilation from behavior/adoption.',structured(lambda args:development_result(args,operation=check)))
