"""Join recovered code to literal component identities; aggregate work, retain detail."""
import re
from pathlib import Path
from grea.recovery.io import stage_document, read, load, write_json, sha
from grea.recovery.layout.standard import find_analysis, analysis
from grea.recovery.pipeline import creator_native_components


def script_identity(value):
    if not isinstance(value,str):return None
    if re.fullmatch('[0-9a-fA-F-]{36}',value):return value.lower()
    prefix=2 if len(value)==22 else 5 if len(value)==23 else None
    alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    if prefix and re.fullmatch('[0-9a-fA-F]{'+str(prefix)+'}[A-Za-z0-9+/]+',value):
        digits=value[:prefix]
        for i in range(prefix,len(value),2):
            a,b=alphabet.index(value[i]),alphabet.index(value[i+1])
            digits+=f'{a>>2:x}{((a&3)<<2)|(b>>4):x}{b&15:x}'
        return '-'.join((digits[:8],digits[8:12],digits[12:16],digits[16:20],digits[20:])).lower()
    return value


def _structured(out):
    stage=Path(out).resolve()/'Structured'
    normalized=stage/'validated-ir' if (stage/'validated-ir/manifest.json').exists() else stage/'normalize'
    ir=stage_document(normalized/'ir.json') if (normalized/'manifest.json').exists() else None
    inspected=stage_document(stage/'inspect/source-manifest.json') if (stage/'inspect/manifest.json').exists() else None
    return ir,inspected


def _input_rows(out,inspected,rows):
    """Link each inspected asset to its import document, sidecar and native payload."""
    by_tree={r['inputRoot']+'/'+r['localPath']:r for r in rows};result={}
    for asset in inspected['assets']:
        prefix=Path(inspected['sourceRoots'][asset.get('bundle',inspected['bundle'])]).relative_to(Path(out).resolve()/'InputTree').as_posix()
        prefix=''if prefix=='.'else prefix+'/'
        result[asset['sourceId']]={k:by_tree.get(prefix+asset[k]) for k in ('importPath','native') if asset.get(k)}
        if asset.get('ccon'):
            result[asset['sourceId']]['cconChunk'] = by_tree[prefix + asset['ccon']['chunk']['path']]
    return result


def alternate_native_inputs(out,rows):
    """Unselected declared encodings of one source image, keyed by input row identity."""
    _,inspected=_structured(out)
    if not inspected:return {}
    by_tree={r['inputRoot']+'/'+r['localPath']:r for r in rows};result={}
    for asset in inspected['assets']:
        selection=asset.get('nativeVariantSelection')
        if not selection:continue
        prefix=Path(inspected['sourceRoots'][asset.get('bundle',inspected['bundle'])]).relative_to(Path(out).resolve()/'InputTree').as_posix()
        prefix=''if prefix=='.'else prefix+'/'
        selected=by_tree.get(prefix+selection['selected'])
        for path in selection['available']:
            row=by_tree.get(prefix+path)
            if row and selected and row is not selected:
                result[row['sourceId']]=dict(sourceImage=asset['sourceId'],selected=selected['path'],policy=selection['policy'])
    return result


def structured_names(out):
    ir,_=_structured(out)
    return (ir or {}).get('sourceNames',{})


def consumed_inputs(out,rows):
    """Input rows whose payload a normalized native object already carries; their raw copy is evidence, not content."""
    ir,inspected=_structured(out)
    if not ir or not inspected:return set()
    carried={f['sourceId'] for f in ir['spriteFrames']}|{f['textureRef'] for f in ir['spriteFrames']}|{a['sourceId'] for a in ir['assets']}
    files=_input_rows(out,inspected,rows)
    return {row['sourceId'] for sid in carried for key,row in files.get(sid,{}).items() if key=='native' and row}


def component_registration_index(modules):
    lookup = {}
    for module in modules:
        for registration in module.get('rf', []):
            identity = script_identity(registration.get('identity'))
            if identity:
                lookup.setdefault(identity, set()).add(module['sourceId'])
    return lookup


def component_bindings(ir, modules):
    lookup = component_registration_index(modules)
    bindings, unresolved = [], []
    seen = set()
    for component in (ir or {}).get('components', []):
        identity = component['sourceId']
        if identity in seen:
            raise ValueError('Duplicate normalized component identity: ' + identity)
        seen.add(identity)
        row = dict(sourceComponent=identity, sourceNode=component.get('node'),
                   sourceAsset=identity.split('#')[0])
        matches = sorted(lookup.get(script_identity(component['type']), ()))
        if len(matches) == 1:
            bindings.append(dict(row, codeRegion=matches[0], evidence='exact_literal_script_identity',
                                 nativeComponent='not_implemented'))
        else:
            unresolved.append(dict(row, sourceType=component['type'], candidates=matches,
                                   reason='ambiguous_registration' if matches else 'no_literal_registration'))
    return dict(schemaVersion=1, scope='normalized_source_components',
                inventoryAvailable=ir is not None, componentCount=len(seen) if ir is not None else None,
                bindings=bindings, unmatched=unresolved)


def bound_pages(out, modules):
    ir, _ = _structured(out)
    pages = {}
    for row in component_bindings(ir, modules)['bindings']:
        pages.setdefault(row['codeRegion'], set()).add(row['sourceAsset'])
    return pages


def enrich(project,out,rows,code_index,tasks):
    project=Path(project).resolve();out=Path(out).resolve()
    ir,inspected=_structured(out)
    regions = [row for row in code_index if row.get('entryType') == 'module_candidate']
    by_code = {row['sourceId']: row for row in regions}
    if len(by_code) != len(regions):
        raise ValueError('Duplicate source code region identity')
    catalog = component_bindings(ir, regions)
    bindings = catalog['bindings']
    groups, by_region = {}, {}
    for row in bindings:
        groups.setdefault(row['sourceAsset'], []).append(row)
        by_region.setdefault(row['codeRegion'], []).append(row)
    if ir is not None:
        for region in regions:
            region['targetBindings'] = by_region.get(region['sourceId'], [])
    assigned = set(by_region)
    aggregates=[]
    for page,links in sorted(groups.items()):
        regions=sorted({b['codeRegion'] for b in links})
        aggregates.append(dict(taskId='view-'+sha(page.encode())[:16],module=page,rootCause='source-component-behavior',
                               sourceRefs=regions,bindings=links,codeState='draft_generated',nativeValidation='not_run',
                               nextAction='Restore this source view/module using its exact decoded objects and source regions; resolve shared dependencies before enabling behavior',
                               allowedPaths=['Assets/Game/','assets/Game/'],
                               verification=['native references/compile','affected view input','failure/unavailable behavior']))
    pool=sorted(set(by_code)-assigned)
    if pool:
        aggregates.append(dict(taskId='code-unclassified-pool',module='unclassified-source-context',sourceRefs=pool,
                               eligibleForDispatch=False,nextAction='Classify a coherent subset from dependency/resource evidence; this pool is not one Agent task per region',
                               allowedPaths=['SourceRecovery/Code/Drafts/'],verification=['module ownership and external wrapper context']))
    aggregates.extend(t for t in tasks if t['taskId'].startswith('resources-'))
    write_json(find_analysis(project,'agent-work-details.json'),dict(schemaVersion=1,tasks=tasks))
    write_json(find_analysis(project,'agent-work.json'),dict(schemaVersion=1,tasks=aggregates,
               detailIndex='Analysis/Tasks/agent-work-details.json',dispatchPolicy='coherent_module_batches_no_automatic_agents'))
    write_json(find_analysis(project,'code-index.json'),dict(schemaVersion=1,modules=code_index))
    write_json(find_analysis(project,'component-code-bindings.json'),catalog)
    from grea.recovery.names import Names, source_names
    naming=Names(source_names(inspected)) if inspected else Names()
    objects=[];files=_input_rows(out,inspected,rows) if inspected else {}
    frames={a['sourceId'] for a in ir['spriteFrames']} if ir else set()
    texture_sources={a['textureRef'] for a in ir['spriteFrames']} if ir else set()
    native={a['sourceId'] for a in ir['assets']} if ir else set()
    node_assets={n['sourceId'].split('#')[0] for n in ir['nodes']} if ir else set()
    quarantined={a['sourceId'] for a in ir.get('quarantinedAssets',[])} if ir else set()
    if inspected:
        for asset in inspected['assets']:
            source_ids=[r['sourceId'] for r in files[asset['sourceId']].values() if r]
            record=dict(sourceId=asset['sourceId'],kind=asset.get('kind'),sourceInputs=source_ids,logicalPath=asset.get('logicalPath'),
                        state='decoded_only' if asset.get('document') else 'unresolved',nativeValidation='not_run')
            if asset.get('sourceDocument'):record['sourceDocument']=asset['sourceDocument']
            if asset.get('document'):
                relative=naming.path(asset['sourceId'],'.json',analysis('Decoded'))
                dest=project/relative;dest.parent.mkdir(parents=True,exist_ok=True)
                evidence=dict(schemaVersion=1,sourceId=asset['sourceId'],kind=asset.get('kind'),document=asset['document'])
                if asset.get('ccon'):
                    evidence['ccon'] = asset['ccon']
                write_json(dest,evidence)
                record['decodedEvidence']=relative
            if ir:
                if asset['sourceId'] in frames:record['state']='normalized_sprite_frame'
                if asset['sourceId'] in texture_sources:record['state']='normalized_texture_dependency'
                if asset['sourceId'] in native:record['state']='normalized_native_payload'
                if asset['sourceId'] in node_assets:record['state']='normalized_node_graph'
                if asset['sourceId'] in quarantined:record['state']='quarantined_graph'
            objects.append(record)
    write_json(find_analysis(project,'decoded-name-map.json'),naming.report())
    write_json(find_analysis(project,'structured-objects.json'),dict(schemaVersion=1,objects=objects))
    summary = dict(codeRegionDetails=len(by_code),componentBindings=len(bindings),viewBatches=len(groups),unclassifiedRegions=len(pool),
                   aggregateTasks=len(aggregates),structuredObjects=len(objects))
    usage = creator_native_components.inventory(inspected) if inspected else None
    if usage is not None:
        write_json(project / creator_native_components.INDEX, usage)
        summary['nativeComponentUsage'] = dict(path=creator_native_components.INDEX, types=usage['sdkComponentTypes'],
                                               instances=usage['sdkComponentInstances'])
    return summary
