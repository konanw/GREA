"""Recover editable assets in a fresh, source-bound Unity candidate and reopen them natively."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from grea.features.config.binary_tables import decode_table, encode_table
from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.io import inside, load, new_output, read, safe, sha, write_json
from grea.recovery.prefab.unity.unity_prefab_script_tuples import rebind
from grea.recovery.providers.assetripper import fingerprint, TARGET_VERSION
from grea.recovery.unity.unity_editable_bindings import attach_tables, pin_missing_metadata, stable_guid
from grea.recovery.unity.unity_editable_sources import ConsumerSources, payload, require
from grea.recovery.unity.unity_editable_shaders import project_shaders
from grea.recovery.unity.unity_field_native import check_code
from grea.recovery.unity.unity_field_scripts import script_path
from grea.recovery.unity.unity_export_object_map import HEADER
from grea.recovery.unity.unity_native import owned
from grea.kernel.unity_version import require_project

TEMPLATES = Path(__file__).parent
ROOT = 'Assets/GreaEditableRecovery'
CONTENT = 'Assets/Game/Content/RecoveredConsumers'


def pin(row):
    path = safe(row['path'])
    require(path.is_file() and fingerprint(path) == row['sha256'], 'Input changed: '+str(path))
    return path


def template(name, folder):
    shutil.copyfile(TEMPLATES/(name+'.cs.txt'), folder/(name+'.cs'))


def sdk_files(spec, project):
    folder = project/ROOT/'Plugins'
    folder.mkdir(parents=True)
    found = {}
    for row in spec['assemblies']:
        source = pin(row)
        name = source.name
        require(name in ('spine-csharp.dll', 'spine-unity.dll') and name not in found, 'Expected two distinct Spine SDK assemblies')
        info = inspect_managed(source.read_bytes())
        require(info['name'] == source.stem, 'Spine SDK assembly name differs')
        found[name] = set(info['types'])
        shutil.copyfile(source, folder/name)
        require(fingerprint(folder/name)==row['sha256'], 'Spine SDK changed during copy')
        guid = stable_guid((folder/name).relative_to(project).as_posix())
        (folder/(name+'.meta')).write_text(
            f'fileFormatVersion: 2\nguid: {guid}\nPluginImporter:\n  externalObjects: {{}}\n  serializedVersion: 2\n'
            '  platformData:\n  - first:\n      Any:\n    second:\n      enabled: 1\n      settings: {}\n'
            '  - first:\n      Editor: Editor\n    second:\n      enabled: 1\n      settings:\n'
            '        CPU: AnyCPU\n        OS: AnyOS\n        DefaultValueInitialized: true\n', newline="\n")
    require({'Spine.Animation', 'Spine.SkeletonBinary'} <= found.get('spine-csharp.dll', set()) and
            {'Spine.Unity.SkeletonGraphic','Spine.Unity.SkeletonDataModifierAsset'} <= found.get('spine-unity.dll', set()),
            'Spine SDK is incomplete')
    shutil.copyfile(pin(spec['license']), folder/'Spine-LICENSE.txt')
    runtime = project/ROOT/'Spine'
    runtime.mkdir()
    template('GreaSpineBoneTimelines', runtime)
    write_json(runtime/'Grea.EditableSpine.asmdef', dict(name='Grea.EditableSpine', references=['UnityEngine.UI'],
               overrideReferences=True, precompiledReferences=sorted(found)))
    return ROOT+'/Plugins/spine-unity.dll'


def table_plan(sources, row, project, selected):
    key = sources.select(row['source'])
    obj = sources.lookup.objects[key]
    require(obj['type'] == 'TextAsset', 'Table must be a source TextAsset')
    schema = row['wire']
    for evidence in schema['evidence']:
        pin(evidence)
    raw = payload(obj['data']['m_Script'])
    data, header = decode_table(raw, schema)
    require(encode_table(json.loads(json.dumps(data)), schema, header) == raw, 'Table round trip differs')
    key_field, text_field = row['idField'], row['textField']
    types = {f['name']:f for f in schema['fields']}
    require('count' not in types[key_field] and types[key_field]['type'] in ('int16','uint16','int32','uint32') and
            'count' not in types[text_field] and types[text_field]['type']=='string32z', 'Expected scalar integral ID and UTF-8 text field')
    records = {r[key_field]:r[text_field] for r in data['rows']}
    require(len(records) == len(data['rows']), 'Duplicate configuration row ID')
    token = obj['rawSha256'][:20]
    type_name = 'GreaTableText'+token
    path = CONTENT+'/Tables/'+token+'.json'
    write_json(project/path, data)
    code = (TEMPLATES/'GreaTableText.cs.txt').read_text().replace('@TYPE@', type_name).replace('@KEY@','@'+key_field).replace('@TEXT@','@'+text_field)
    (project/ROOT/(type_name+'.cs')).write_text(code, newline="\n")
    bindings = []
    for bind in row['bindings']:
        consumer = sources.select(bind['component'])
        require(consumer[:2] in selected and type(bind['id']) is int and bind['id'] in records, 'Unknown configuration consumer or row')
        pin(bind['evidence'])
        fields = sources.lookup.objects[consumer]['data']
        require('m_FontData' in fields and 'm_Text' in fields, 'Table target is not a source text consumer')
        bindings.append(dict(target=sources.native(consumer), source=sources.identity(consumer), id=bind['id'],
                             value=records[bind['id']], evidenceSha256=bind['evidence']['sha256']))
    return dict(source=row['source'], payloadSha256=sha(raw), path=path, rows=len(records), type=type_name, bindings=bindings)


def source_job(src, spec, work):
    selected = set()
    for scene in spec['scenes']:
        found = [k for k,f in src.lookup.files.items() if f['name'] == scene['file'] and src.lookup.docs[k[0]]['source']['sha256'] == scene['container']]
        require(len(found) == 1 and found[0] not in selected, 'Expected distinct source scenes')
        selected.add(found[0])
    require(0 < len(selected) <= 64, 'Expected 1..64 selected serialized scenes')
    job = dict(atlases=[], images=[], fonts=[], fontCaches=[], skeletons=[], materials=[], scripts=[], scriptTargets=[], tables=[], scenes=[])
    atlas_keys = set()
    script_keys = set()
    mat_keys = set()
    for k,obj in src.lookup.objects.items():
        if k[:2] not in selected or obj['type'] != 'MonoBehaviour':
            continue
        d = obj.get('data', {})
        if (ptr := d.get('m_Sprite',{})).get('pathId','0') != '0':
            sprite = src.ref(k, ptr, 'Sprite')
            atlas_ptr = src.lookup.objects[sprite]['data'].get('m_SpriteAtlas', {})
            if atlas_ptr.get('pathId','0') != '0':
                atlas_keys.add(src.ref(sprite, atlas_ptr, 'SpriteAtlas'))
                job['images'].append(dict(source=src.identity(k), target=src.native(k), original=src.native(sprite)))
        font_ptr = d.get('m_FontData',{}).get('m_Font',{})
        if font_ptr.get('pathId','0') != '0':
            font = src.ref(k, font_ptr, 'Font')
            target = src.native(font)
            data = src.lookup.objects[font]['data']['m_FontData']
            expected = data['sha256'] if isinstance(data,dict) and data.get('$type') == 'UnityArrayChunks' else sha(payload(data))
            require(fingerprint(inside(src.project,target['asset'])) == expected, 'Exported typeface bytes differ')
            job['fonts'].append(dict(source=src.identity(k), target=src.native(k), fontSource=src.identity(font),
                                     font=target, fontSha256=expected, text=d['m_Text']))
        if src.lookup.type_name(k) == 'Spine.Unity.SkeletonGraphic':
            skeleton, scripts, materials = src.spine(k)
            skeleton['curvePath'] = CONTENT+'/Animation/'+skeleton['data']['guid']+'.asset'
            skeleton['curveGuid'] = stable_guid(skeleton['curvePath'])
            job['skeletons'].append(skeleton)
            script_keys.update(scripts)
            mat_keys.update(materials)
    for k in sorted(atlas_keys):
        dest = CONTENT+'/Atlases/'+src.lookup.objects[k]['rawSha256'][:20]
        atlas = src.atlas(k, work/dest, dest)
        atlas['guid'] = stable_guid(atlas['path'])
        job['atlases'].append(atlas)
    for k in sorted(script_keys):
        asm,ns,cls = src.lookup.script(k)
        move = src.lookup.moves[script_path(asm,ns,cls).as_posix()]
        row = dict(type=src.lookup.type_name(k), guid=move['guid'])
        job['scriptTargets'].append(dict(target=src.native(k), declaration=row['guid']))
        if row not in job['scripts']:
            job['scripts'].append(row)
    shaders = project_shaders(src, spec.get('shaders',[]), work, pin)
    job['shaders'] = list(shaders.values())
    if job['skeletons']:
        runtime = spec['spineRuntime']
        job['sdk'] = sdk_files(runtime, work)
        job['spineRuntime'] = dict(assemblies={Path(r['path']).name:r['sha256'] for r in runtime['assemblies']},
                                   licenseSha256=runtime['license']['sha256'])
        job['sdkAssemblies'] = [ROOT+'/Plugins/'+name for name in sorted(job['spineRuntime']['assemblies'])]
        for k in sorted(mat_keys):
            body = src.lookup.objects[k]['data']
            props = body['m_SavedProperties']
            shader = src.ref(k, body['m_Shader'], 'Shader')
            require(shader in shaders, 'Missing target ShaderLab for material '+src.lookup.objects[k]['name'])
            job['materials'].append(dict(source=src.identity(k), target=src.native(k), **shaders[shader],
                    floats=[dict(name=n,value=v) for n,v in props['m_Floats']],
                    colors=[dict(name=n,value=v) for n,v in props['m_Colors']]))
    for selection in spec.get('dynamicFontCaches',[]):
        k = src.select(selection)
        fields = src.lookup.objects[k]['data']
        require(src.lookup.type_name(k)=='TMPro.TMP_FontAsset' and fields['m_AtlasPopulationMode']==1 and
                not fields['m_GlyphTable'] and not fields['m_CharacterTable'] and len(fields['m_AtlasTextures'])==1,
                'Dynamic cache requires one original empty atlas and empty character/glyph tables')
        tex = src.ref(k, fields['m_AtlasTextures'][0], 'Texture2D')
        d = src.lookup.objects[tex]['data']
        require(d['m_Width']==d['m_Height']==d['m_CompleteImageSize']==0 and d['m_TextureFormat']==1 and
                d['m_MipCount']==1 and not payload(d['image data']), 'Original font page is not empty Alpha8')
        font = src.ref(k, fields['m_SourceFontFile'], 'Font')
        face = src.lookup.objects[font]['data']['m_FontData']
        target = src.native(font)
        digest = face['sha256'] if isinstance(face,dict) else sha(payload(face))
        require(fingerprint(inside(src.project,target['asset']))==digest, 'Dynamic font source typeface changed')
        mat = src.ref(k, fields['material'], 'Material')
        texenv = src.lookup.objects[mat]['data']['m_SavedProperties']['m_TexEnvs']
        main, = [v for n,v in texenv if n=='_MainTex']
        require(src.ref(mat,main['m_Texture'],'Texture2D')==tex, 'Dynamic font material points to another original page')
        font_asset = src.native(k)
        page_path = CONTENT+'/Fonts/'+font_asset['guid']+'.asset'
        job['fontCaches'].append(dict(source=selection,target=font_asset,page=src.identity(tex),pageName=src.lookup.objects[tex]['name'],
                    pagePath=page_path,pageGuid=stable_guid(page_path),
                    font=target,material=src.native(mat),width=fields['m_AtlasWidth'],height=fields['m_AtlasHeight'],
                    filter=d['m_TextureSettings']['m_FilterMode'],wrap=d['m_TextureSettings']['m_WrapU']))
    for row in spec.get('tables',[]):
        job['tables'].append(table_plan(src,row,work,selected))
    targets = [r['target'] for section in ('images','fonts','skeletons') for r in job[section]]
    job['scenes'] = sorted({t['asset'] for t in targets})
    require(len(job['scenes']) == len(selected) and all(p.endswith('.unity') for p in job['scenes']),
            'Selected input has no supported native scene consumers')
    keys = [(b['target']['asset'], b['target']['localId']) for t in job['tables'] for b in t['bindings']]
    require(len(set(keys)) == len(keys), 'Ambiguous table bindings for one consumer')
    require(len({t['path'] for t in job['tables']}) == len(job['tables']), 'Duplicate configuration table selection')
    attach_tables(work,job['tables'],ROOT)
    return job


def bind_scripts(work, job, native):
    bindings = {}
    for script in job['scripts']:
        match, = [s for s in native if s['type']==script['type']]
        bindings[script['guid']] = match['guid'],int(match['localId']),3
    by_asset = {}
    for row in job['scriptTargets']:
        target = row['target']
        by_asset.setdefault(target['asset'], {})[target['localId']] = row['declaration']
    for relative, wanted in by_asset.items():
        path = inside(work, relative)
        raw = path.read_bytes()
        headers = list(HEADER.finditer(raw))
        chunks = [raw[:headers[0].start()]] if headers else []
        seen = set()
        for i, header in enumerate(headers):
            part = raw[header.start():headers[i+1].start() if i+1 < len(headers) else len(raw)]
            local = header[2].decode()
            if local in wanted:
                guid = wanted[local]
                # The existing exact-PPtr rewriter requires Unity text format.
                doc = b'%YAML\n' + part
                fixed = rebind(doc,{(guid,11500000,3):bindings[guid]})
                require(fixed!=doc and local not in seen, 'Original component MonoScript differs: '+relative+'/'+local)
                seen.add(local)
                part = fixed[6:]
            chunks.append(part)
        require(seen == set(wanted), 'Original component is absent: '+relative)
        path.write_bytes(b''.join(chunks))


def pin_sheet_ids(work, atlases):
    # The multiple-Sprite importer also allocates an unused ID for the sheet root.
    # Keep it stable across exports while preserving all authored slice IDs.
    sheet_id = re.compile(rb'^    spriteID: [a-f0-9]{32}(?=\r?\n    internalID: 0\r?$)', re.M)
    for atlas in atlases:
        for item in atlas['members']:
            meta = inside(work,item['path']+'.meta')
            stable = stable_guid('sprite-sheet/'+item['path'])
            raw, count = sheet_id.subn(b'    spriteID: '+stable.encode(),meta.read_bytes())
            require(count == 1, 'Unrecognized Sprite importer sheet identity: '+item['path'])
            meta.write_bytes(raw)


def copy_editor_settings(authored, work, candidate, pack_atlases):
    # Unity also initializes unrelated product credentials and platform-wide defaults on first import.
    # Export only the pinned incoming settings, the shader remaps and the tested sprite packer setting.
    dest = candidate/'ProjectSettings'
    shutil.copytree(authored,dest)
    if pack_atlases:
        name = 'EditorSettings.asset'
        pattern = re.compile(rb'^  m_SpritePackerMode: (\d+)(?=\r?$)', re.M)
        native = (work/'ProjectSettings'/name).read_bytes()
        mode, = pattern.findall(native)
        if (dest/name).is_file():
            raw,count = pattern.subn(b'  m_SpritePackerMode: '+mode,(dest/name).read_bytes())
            require(count==1,'Expected exactly one incoming sprite packer setting')
        else:
            raw = native
        (dest/name).write_bytes(raw)


def freeze(original, inventory, work, out, parent_sha, request_sha, pack_atlases):
    candidate = out/'UnityProject'
    native = ('Assets','Packages','ProjectSettings')
    for name in ('Assets','Packages'):
        shutil.copytree(work/name,candidate/name)
    copy_editor_settings(out/'AuthoredSettings',work,candidate,pack_atlases)
    # Retain the parent's provenance, source snapshots and layout outside the Editor's import roots.
    for row in inventory:
        if row['path'].split('/')[0] in native:
            continue
        target = inside(candidate,row['path'])
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(inside(original,row['path']),target)
        require(fingerprint(target)==row['sha256'], 'Source evidence changed during copy: '+row['path'])
    audit = candidate/'Analysis/Readback'
    audit.mkdir(parents=True,exist_ok=True)
    sources = audit/'editable-consumer-sources.json'
    report = audit/'editable-consumer-native.json'
    require(not sources.exists() and not report.exists(), 'Occupied editable consumer readback path')
    shutil.copyfile(out/'job.json',sources)
    cold = json.loads((out/'cold.json').read_bytes())
    write_json(report,{key:cold[key] for key in ('phase','version','jobSha256','observations')})
    parent = json.loads((original/'recovery-manifest.json').read_bytes())
    frozen = {key:parent[key] for key in ('schemaVersion','targetVersion','source','sourceProfile','namespace','projectLayout','toolVersion') if key in parent}
    frozen['derivation'] = dict(operation='recover-unity-editable-consumers',parentManifestSha256=parent_sha,requestSha256=request_sha)
    original_rows = {row['path']:row for row in inventory}
    files = []
    for path in sorted(candidate.rglob('*')):
        if path.is_file():
            rel = path.relative_to(candidate).as_posix()
            files.append(dict(original_rows.get(rel,{}),path=rel,bytes=path.stat().st_size,sha256=fingerprint(path)))
    write_json(candidate/'recovery-manifest.json',dict(frozen,files=files))
    candidate_sha,_ = owned(candidate)
    return candidate,candidate_sha


def recover(request, expected, editor, output, budget):
    request = pin(dict(path=request,sha256=expected))
    raw = read(request,max_bytes=16*1024**2)
    require(sha(raw)==expected, 'Request changed while opening')
    spec = load(raw)
    require(isinstance(spec,dict) and set(spec) <= {'schemaVersion','project','manifestSha256','scenes','spineRuntime',
            'tables','shaders','dynamicFontCaches'}, 'Unexpected editable recovery request field')
    require(spec.get('schemaVersion')==1 and 30 <= budget <= 3600, 'Expected editable recovery v1 and 30..3600 seconds per phase')
    original = safe(spec['project'])
    manifest, inventory = owned(original)
    require(manifest == spec['manifestSha256'], 'Candidate manifest differs')
    check_code(original)
    editor = safe(editor)
    require(editor.is_file() and editor.name in ('Unity','Unity.exe'), 'Expected native Unity Editor executable')
    out = new_output(output, [request,original,editor])
    work = out/'NativeWork'
    for name in ('Assets','Packages','ProjectSettings'):
        shutil.copytree(original/name,work/name)
    for row in inventory:
        if row['path'].split('/')[0] in ('Assets','Packages','ProjectSettings'):
            require(fingerprint(inside(work,row['path']))==row['sha256'], 'Source changed while copying '+row['path'])
    for rel in [ROOT,CONTENT]:
        require(not (work/rel).exists() and not (work/(rel+'.meta')).exists(), 'Occupied recovery target '+rel)
    helper = work/ROOT/'Editor'
    helper.mkdir(parents=True)
    job = source_job(ConsumerSources(original), spec, work)
    shutil.copytree(work/'ProjectSettings',out/'AuthoredSettings')
    packages = work/'Packages/manifest.json'
    pm = json.loads(packages.read_bytes())
    if job['atlases']:
        require(pm['dependencies'].get('com.unity.2d.sprite','1.0.0')=='1.0.0', 'Sprite Editor package version differs')
        pm['dependencies']['com.unity.2d.sprite']='1.0.0'
    write_json(packages,pm)
    template('GreaEditableConsumers',helper)
    if job['atlases']:
        for name in ('VisualAssetReadback','SpriteAtlasRecovery'):
            template(name,helper)
        helper_code = helper/'GreaEditableConsumers.cs'
        helper_code.write_text('#define GREA_EDITABLE_SPRITES\n'+helper_code.read_text(), newline="\n")
    pin_missing_metadata(work,[a['path'] for a in job['atlases']] + sorted({r['curvePath'] for r in job['skeletons']}) +
                         [f['pagePath'] for f in job['fontCaches']])
    write_json(out/'job.json', job)
    phases = []
    def run(phase):
        log = out/(phase+'.log')
        env = dict(os.environ,GREA_EDITABLE_JOB=str(out/'job.json'),GREA_EDITABLE_PHASE=phase,GREA_EDITABLE_OUTPUT=str(out))
        try:
            require_project(work)
            proc = subprocess.run([str(editor),'-batchmode','-quit','-projectPath',str(work),'-executeMethod',
                               'Grea.VisualRecovery.EditableConsumers.Run','-logFile',str(log)],env=env,timeout=budget,check=False)
        except subprocess.TimeoutExpired as error:
            raise ValueError('Unity '+phase+' timed out; see '+str(log)) from error
        report = out/(phase+'.json')
        require(proc.returncode==0 and report.is_file(), 'Unity '+phase+' failed; see '+str(log))
        result=json.loads(report.read_bytes())
        require(result['phase']==phase and result['version']==TARGET_VERSION and result['jobSha256']==fingerprint(out/'job.json'),
                'Invalid Unity readback identity')
        phases.append(result)
        return result
    if job['scripts']:
        native=run('discover')['scripts']
        require(len(native)==len(job['scripts']), 'SDK discovery did not resolve all source scripts')
        bind_scripts(work,job,native)
    applied=run('apply')
    pin_sheet_ids(work,job['atlases'])
    cold=run('cold')
    require(len({r['pid'] for r in phases})==len(phases) and applied['observations']==cold['observations'],
            'Native save and independent reopen differ')
    shutil.rmtree(helper)
    helper.with_suffix('.meta').unlink(missing_ok=True)
    candidate,candidate_sha = freeze(original,inventory,work,out,manifest,expected,bool(job['atlases']))
    result = dict(status='verified',sourceRequestSha256=expected,parentManifestSha256=manifest,project=str(candidate),
                  candidateManifestSha256=candidate_sha,jobSha256=fingerprint(out/'job.json'),phases=[r['phase'] for r in phases],
                  native=cold['observations'],player='not_run',business='not_run')
    write_json(out/'editable-consumers.json',result)
    return result
