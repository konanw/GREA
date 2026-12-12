"""Prepare pinned owner overlays; project mappings are data, adoption stays shared."""
import argparse,bisect,hashlib,json,re
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned, native_signature


def prepare(args):
    manifest=safe(args.manifest);spec=json.loads(pinned(manifest,args.expected_manifest));base=manifest.parent;project=safe(args.project)
    if spec.get('schemaVersion')!=1:raise ValueError('Expected owner overlay schemaVersion 1')
    rp=safe(base/spec['ownerReport']['path']);report=json.loads(pinned(rp,spec['ownerReport']['sha256']))
    source={k:dict(v) if isinstance(v,dict) else [dict(x)for x in v] for k,v in report['source'].items()}
    for value in [source['metadata'],source['dump'],*source['segments']]:value['path']=str(safe(rp.parent/value['path']));pinned(Path(value['path']),value['sha256'])
    dump=Path(source['dump']['path']).read_text();images=[(int(i),n.removesuffix('.dll'))for n,i in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M)]
    if not images or images!=sorted(images)or images[0][0]!=0:raise ValueError('Invalid source assembly map')
    roots=spec['assemblies'];selections=spec['owners']
    if not isinstance(selections,list)or not 1<=len(selections)<=128 or len({x['typeIndex']for x in selections})!=len(selections):raise ValueError('Distinct bounded owner selection required')
    owners={o['typeIndex']:o for o in report['owners']};matched={m['metadataMethodIndex']:m for m in report['matchedMethods']};out=new_output(args.output,[manifest]);overlay=dict(source,scripts=[],companions=[],assemblyDefinitions=[]);signatures=[];seen=set();used=set();support=set()
    from .wasm_receiver_bodies import collect, insert
    selected_types={v['typeIndex'] for v in selections}
    emitted={i for v in selections for i in owners[v['typeIndex']].get('emittedBodyMethodIndices',v['methods'])}
    requirements=collect(r for r in [*matched.values(),*report.get('blockedMethods',[])] if r['metadataMethodIndex'] in emitted)
    for ti,bodies in requirements.items():
        if ti in selected_types:continue
        body=next(iter(bodies.values()))
        rel=Path(roots[body['assembly']]['asset']).parent/Path(body['owner'].replace('.','/')+'.cs')
        if rel.is_absolute() or '..' in rel.parts or not rel.as_posix().startswith('Assets/Game/Scripts/'):
            raise ValueError('Invalid receiver-independent owner path')
        path=project/rel
        if not path.is_file() or any(p.is_symlink() for p in (path,*path.parents)):
            raise ValueError('Overlay needs the declaring type for its receiver-independent call')
        existing=path.read_text()
        if insert(existing,body['owner'],bodies)!=existing:
            raise ValueError('Installed declaring type lacks the verified receiver-independent body')
    for item in selections:
        ti=item['typeIndex'];owner=owners[ti];name=owner['type'];ids=item['methods'];assembly=images[bisect.bisect_right([i for i,_ in images],ti)-1][1];config=roots[assembly];asm=Path(config['asset']);root=asm.parent
        if owner.get('memberFragment')or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',name):raise ValueError('Only complete ordinary owner roots supported')
        if not isinstance(ids,list)or len(set(ids))!=len(ids)or any(i in seen or i not in matched or matched[i]['typeIndex']!=ti for i in ids):raise ValueError('Selected method lacks unique matched original owner')
        seen.update(ids);used.add(assembly)
        for i in owner.get('emittedBodyMethodIndices',ids):
            for key in matched.get(i,{}).get('requiredRuntimeSupport',[]):support.add((assembly,key))
        asset=root/Path(name.replace('.','/')+'.cs')
        if root.is_absolute()or '..'in root.parts or '\\'in config['asset'] or not root.as_posix().startswith('Assets/Game/Scripts/'):raise ValueError('Invalid source assembly root')
        target=project/asset;meta=Path(str(target)+'.meta')
        if any(p.is_symlink()for p in [target,*target.parents]):raise ValueError('Symbolic owner destination')
        data=pinned(rp.parent/owner['candidate'],owner['candidateSha256']);cp=out/(str(ti)+'.cs');cp.write_bytes(data);mp=out/(str(ti)+'.cs.meta')
        if target.exists()!=meta.exists():raise ValueError('Incomplete existing script identity')
        if target.exists():mb=meta.read_bytes();before=hashlib.sha256(target.read_bytes()).hexdigest()
        else:
            guid=hashlib.md5(('grea:'+source['metadata']['sha256']+':source-type:'+str(ti)).encode()).hexdigest();mb=('fileFormatVersion: 2\nguid: '+guid+'\nMonoImporter:\n  externalObjects: {}\n  serializedVersion: 2\n  defaultReferences: []\n  executionOrder: 0\n  icon: {instanceID: 0}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n').encode();before=None
        mp.write_bytes(mb);gm=re.search(rb'^guid: ([a-f0-9]{32})\r?$',mb,re.M)
        if not gm:raise ValueError('Source GUID missing')
        row=dict(asset=asset.as_posix(),after=hashlib.sha256(data).hexdigest(),translation=str(cp),metaTranslation=str(mp),metaSha256=hashlib.sha256(mb).hexdigest(),guid=gm[1].decode())
        if ids:
            row.update(type=name,typeIndex=ti,before=before,create=before is None,methods=[{k:matched[i][k]for k in ('type','typeIndex','signature','qualifiedSignature','metadataMethodIndex','token','slot','segmentSha256','functionIndex','sha256','native')if k in matched[i]}for i in ids]);overlay['scripts'].append(row);signatures.extend(native_signature(row,m)for m in row['methods'])
        else:
            row.update(role='reviewed-runtime-support',sourceTypes=[dict(type=name,typeIndex=ti)])
            if before is not None:row['before']=before
            overlay['companions'].append(row)
    from grea.recovery.code.wasm.method_companions import BUILTIN_SOURCES
    for assembly,key in sorted(support):
        if key not in BUILTIN_SOURCES:raise ValueError('Unsupported required runtime helper')
        builtin=BUILTIN_SOURCES[key];asset=Path(roots[assembly]['asset']).parent/builtin.name;target=project/asset;meta=Path(str(target)+'.meta');data=builtin.read_bytes();h=hashlib.sha256(data).hexdigest()
        if target.exists() and (hashlib.sha256(target.read_bytes()).hexdigest()!=h or not meta.is_file()):raise ValueError('Existing runtime helper differs from pinned tool source')
        if target.exists():mb=meta.read_bytes()
        else:
            if meta.exists():raise ValueError('Runtime helper metadata occupied')
            guid=hashlib.md5(('grea-runtime:'+asset.as_posix()).encode()).hexdigest();mb=('fileFormatVersion: 2\nguid: '+guid+'\n').encode()
        mp=out/(assembly+'-'+builtin.name+'.meta');mp.write_bytes(mb)
        overlay['companions'].append(dict(asset=asset.as_posix(),after=h,builtin=key,role='reviewed-runtime-support',metaTranslation=str(mp),metaSha256=hashlib.sha256(mb).hexdigest(),guid=re.search(rb'^guid: ([a-f0-9]{32})\r?$',mb,re.M)[1].decode()))
    for assembly in sorted(used):
        config=roots[assembly];asset=config['asset'];target=project/asset;data=pinned(target,config['sha256']);value=json.loads(data);mp=Path(str(target)+'.meta');meta=mp.read_bytes();refs=config.get('addReferences',[])
        if not isinstance(refs,list)or any(not isinstance(v,str)for v in refs):raise ValueError('Explicit assembly references required')
        original_value=json.loads(data);value['references']=list(dict.fromkeys(value.get('references',[])+refs));cp=out/(assembly+'.asmdef')
        if value==original_value:cp.write_bytes(data)
        else:write_json(cp,value)
        mcopy=out/(assembly+'.asmdef.meta');mcopy.write_bytes(meta)
        overlay['assemblyDefinitions'].append(dict(sourceAssembly=assembly,asset=asset,before=config['sha256'],after=hashlib.sha256(cp.read_bytes()).hexdigest(),translation=str(cp),guid=re.search(rb'^guid: ([a-f0-9]{32})\r?$',meta,re.M)[1].decode(),metaTranslation=str(mcopy),metaSha256=hashlib.sha256(meta).hexdigest()))
    from grea.recovery.code.wasm.source_type_forwarders import prepare as prepare_forwarders
    overlay['companions'].extend(prepare_forwarders(project,out,spec.get('enumTypeForwarders',[]),source,images,roots))
    write_json(out/'overlay.json',overlay);write_json(out/'expected-method-signatures.json',dict(methods=signatures));write_json(out/'request.json',spec)
    result=dict(status='prepared',methods=len(signatures),scripts=len(overlay['scripts']),uncreditedDeclarationFiles=sum(bool(r.get('sourceTypes'))for r in overlay['companions']),runtimeSupportFiles=len(overlay['companions']),report=str(out/'overlay.json'),native='not_run',projectChanged=False);write_json(out/'result.json',result);return result
