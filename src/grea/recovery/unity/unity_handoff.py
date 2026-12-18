"""Count actual native files separately from source objects and retained evidence."""
import collections
import re
from pathlib import Path
from grea.recovery.io import read, load, sha, write_json
from grea.recovery.layout.standard import VERSION, find_analysis
from grea.recovery.unity.unity_payloads import load_typed


def reference_gaps(project):
    """Account missing YAML GUIDs, including code deliberately kept outside Assets."""
    project=Path(project);assets=project/'Assets';available=set();quarantined={}
    for root,excluded in ((assets,False),(project/'SourceRecovery/Code/Provider',True)):
        for path in root.rglob('*.meta'):
            match=re.search(rb'^guid: ([0-9a-f]{32})\r?$',read(path),re.M)
            if match:
                guid=match[1].decode()
                if excluded:quarantined[guid]=path.relative_to(project).as_posix()
                else:available.add(guid)
    package_scripts = set()
    manifest = project/'Packages/manifest.json'
    if manifest.is_file():
        from grea.recovery.unity.unity_field_scripts import CATALOG
        catalog = load(read(CATALOG))
        if load(read(manifest)).get('dependencies', {}).get(catalog['package']) == catalog['version']:
            package_scripts = {value for assembly in catalog['assemblies'].values() for value in assembly.values()}
    missing=collections.defaultdict(collections.Counter)
    for path in assets.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in ('.prefab','.unity','.asset','.mat','.controller','.overridecontroller','.anim','.mixer','.shadervariants'):continue
        raw=read(path,max_bytes=128*1024**2)
        if not raw.startswith(b'%YAML'):continue
        for match in re.finditer(rb'\bguid: ([0-9a-f]{32})\b',raw):
            guid=match[1].decode()
            if (guid in package_scripts and raw[max(0, match.start()-19):match.start()].endswith(b'fileID: 11500000, ')
                    and raw[match.end():match.end()+10].startswith(b', type: 3}')):
                continue
            if guid in available or guid=='0'*32 or re.fullmatch(r'0{16}[ef]0{15}',guid):continue
            missing[guid][path.relative_to(project).as_posix()]+=1
    return [dict(guid=g,references=sum(paths.values()),paths=[dict(path=p,references=n) for p,n in sorted(paths.items())],
                 reason='quarantined-provider-code' if g in quarantined else 'unavailable-asset-or-package',
                 retainedMeta=quarantined.get(g)) for g,paths in sorted(missing.items())]


def inventory(project,inspections,exported,relocation=None):
    # Container paths name the provider export; relocated files are matched through their original export path.
    from grea.recovery.shader.shader_handoff import shader_artifact
    from grea.recovery.shader.shader_content import classify
    origin={new:old for old,new in (relocation or {}).items()}
    native=[];by_path={};guids=collections.defaultdict(list)
    for p in sorted((project/'Assets').rglob('*')):
        if not p.is_file()or p.suffix.lower()in ('.meta','.cs','.dll','.asmdef','.asmref','.js','.wasm'):continue
        rel=p.relative_to(project).as_posix();meta=p.with_suffix(p.suffix+'.meta')
        guid=None
        if meta.is_file():
            found=re.findall(rb'^guid: ([0-9a-f]{32})\r?$',read(meta),re.M)
            if len(found)==1:guid=found[0].decode()
        raw=read(p,max_bytes=128*1024**2)
        row=dict(path=rel,bytes=p.stat().st_size,sha256=sha(raw),guid=guid,kind=p.suffix.lower()or'extensionless',nativeImport='not_run')
        if shader_artifact(rel,raw[:1024]):
            content=classify(raw,p.suffix)if len(raw)<=16*1024**2 else dict(classification='unknown',dialect=None,platforms=[],evidence=[dict(code='SHADER_CLASSIFICATION_BUDGET',message='Content classification deferred; file exceeds 16 MiB')])
            category=content['classification']
            row['shaderEvidence']=dict(content,nativeCompilation='not_run',runtimeDisposition='source-review'if category=='source-text'else'evidence-only'if category in('platform-compiled','recovered-binary')else'blocked')
        native.append(row);by_path.setdefault(origin.get(rel,rel).casefold(),[]).append(row)
        if guid:guids[guid].append(row)
    roots=[];objects=0;unparsed=0;containers=[]
    for index,(source,receipt)in enumerate(inspections):
        stage=project.parent/('SourceInspection'if index==0 else'DependencyInspection-'+str(index-1));d=load_typed(stage/'typed-objects.json')
        files={f['id']:f for f in d['files']};objects+=len(d['objects']);unparsed+=sum(o['status']!='parsed'for o in d['objects'])
        containers.append(dict(source=receipt['source'],disposition='submitted-to-native-provider',nativeProviderStatus=exported['status']))
        for o in d['objects']:
            if o['type']!='AssetBundle'or o['status']!='parsed':continue
            for entry in o['data'].get('m_Container',[]):
                if not isinstance(entry,list)or len(entry)!=2 or not isinstance(entry[0],str):continue
                logical,value=entry;ptr=value.get('asset',{})if isinstance(value,dict)else{}
                original=dict(containerSha256=receipt['source']['sha256'],file=files[o['file']]['name'],pathId=ptr.get('pathId'),fileId=ptr.get('fileId'),logicalPath=logical)
                matches=by_path.get(logical.casefold(),[])
                roots.append(dict(source=original,status='exact-original-container-path-candidate'if len(matches)==1 and matches[0]['guid']else'unmapped-original-asset-path',
                                  target=matches[0]if len(matches)==1 and matches[0]['guid']else None))
    unique_roots={(r['source']['file'],r['source']['fileId'],r['source']['pathId'])for r in roots}
    counts=dict(collections.Counter(r['kind']for r in native));duplicates=[dict(guid=g,paths=[r['path']for r in rows])for g,rows in guids.items()if len(rows)>1]
    missing=reference_gaps(project)
    shader_rows=[r for r in native if 'shaderEvidence'in r]
    report=dict(schemaVersion=1,containers=containers,sourceObjects=objects,unparsedSourceObjects=unparsed,
                originalContainerEntries=len(roots),uniqueOriginalContainerReferences=len(unique_roots),sourceToTarget=roots,
                nativeFiles=native,uniqueNativeGuids=len(guids),nativeFilesWithoutGuid=sum(r['guid']is None for r in native),
                duplicateNativeGuids=duplicates,unresolvedAssetGuids=missing,unresolvedAssetReferences=sum(r['references'] for r in missing),counts=counts,native='not_run',business='not_run',
                shaderPolicy=dict(schema='grea-recovery-shader-handoff/1',counts=dict(collections.Counter(r['shaderEvidence']['classification']for r in shader_rows)),nativeCompilation='not_run',
                                  defaultRuntimeAdoption='hold-all-unverified-shaders',requiresConsumerBuildFilter=True,assetFilesAreNotRuntimeApproval=True),
                mappingScope='Only unique exact original AssetBundle container path -> exported Assets path; no name-only fallback',
                sourceObjectCountIsNotNativeAssetCount=True)
    write_json(find_analysis(project,'full-resource-handoff.json'),report)
    from grea.kernel.unity_version import UNITY_EDITOR
    from grea.recovery.layout.records import start_here, unity_steps
    start_here(project,
        ['GREA 从 Unity 游戏的全部资源包恢复出的可编辑工程。原包里每个容器都原样保留在 `SourceRecovery/Original`；'
         f'导出的资源按目录规范（{VERSION}）放进 `Assets/Game`，GUID 不变。脚本只有能确定的字段，没有恢复业务逻辑。',
         '它还不是能玩的游戏。'],
        [unity_steps(UNITY_EDITOR,'')[0]+'第一次打开要等 Unity 导入全部资源。',
         '先读 `Analysis/Tasks/full-resource-handoff.json`：实际导出的文件和 GUID、原包里的逻辑资源、没能对应上的条目分开列出。',
         '按记录里的原始身份补齐缺失的脚本、包、Shader 和 Spine 依赖；不要按名字猜，也不要用假数据代替未知的逻辑。',
         'Shader 先按 `Analysis/Tasks/full-resource-handoff.json` 里的来源判断保留还是复查，再决定能否在运行时使用。'],
        ['业务逻辑没有恢复：只有字段声明的脚本不代表功能可用，空的或不支持的方法都要重新实现。',
         '导入编译、编辑器保存后重新打开、Player 和玩法都没有验证过。'],
        [('Analysis/Tasks/full-resource-handoff.json','资源交接：导出的文件、原包资源和没对应上的条目'),
         ('Analysis/Code/unity-code-model.json','恢复出的字段'),
         ('Analysis/Mappings/unity-relocation.json','导出路径到工程路径的对应'),
         ('Docs/PROJECT-STRUCTURE.md',f'目录结构（{VERSION}）和模块')])
    return dict(nativeFiles=len(native),uniqueNativeGuids=len(guids),nativeCounts=counts,sourceObjects=objects,
                originalContainerEntries=len(roots),uniqueOriginalContainerReferences=len(unique_roots),mappedOriginalEntries=sum(r['target']is not None for r in roots),
                duplicateNativeGuids=len(duplicates),unresolvedAssetGuids=len(missing),unresolvedAssetReferences=sum(r['references'] for r in missing),
                report='Analysis/Tasks/full-resource-handoff.json',native='not_run')
