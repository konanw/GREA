# Derived from the original recovery tool's frozen source; MIT notice in licenses/RECOVERY-ORIGIN-MIT.txt.
"""Three-way, manifest-bound adoption of exported assets into an owned project.

Only native Editor backends mutate assets. Unknown project files and removed
source assets are retained. Candidate snapshots remain immutable.
"""
from pathlib import Path
from collections import Counter
import re
import uuid
import unicodedata
from grea.kernel.io import safe, inside, read, load, sha, encoded, write_json, new_output
from grea.kernel.candidate_snapshot import snapshot, verify
from grea.kernel.output_limits import digest_file, copy_verified, FILE_BYTES, MANIFEST_BYTES, MANIFEST_NODES
from grea.kernel.errors import fail
from grea.kernel.owned_fs import RootReader
from . import __version__
from grea.kernel.legacy_names import STATE_PATHS
from grea.kernel.unity_version import UNITY_EDITOR

STATE = '.grea-development/adoption/state.json'


def state_relative(target):
    """Current adoption state, or the state an earlier version wrote when only that exists."""
    legacy=STATE_PATHS[STATE]
    return legacy if not (target/STATE).exists() and (target/legacy).exists() else STATE
GUID = re.compile(rb'^guid:\s*([a-f0-9]{32})\s*$',re.M)


KERNEL_FILES=('candidate_snapshot.py','output_limits.py','owned_fs.py','io.py','errors.py','managed_metadata.py')


def algorithm_id():
    root=Path(__file__).parent
    names=['__init__.py','native_environment.py','adoption.py','process_identity.py','adoption_native.py','adoption_dependencies.py','adoption_assemblies.py','adoption_sdk.py','managed_metadata.py','transaction_fs.py','targets/GreaDevelopmentAdoption.cs']
    files={name:root/name for name in names}
    # Bounded I/O, snapshots and failures moved to grea.kernel in 1.2.0.
    files.update({'kernel/'+name:root.parent/'kernel'/name for name in KERNEL_FILES})
    return sha(encoded({name:digest_file(path) for name,path in files.items()}))


def asset_root(profile): return 'Assets' if profile.startswith('unity-') else 'assets'


def compile_operation(op):
    """Compiler inputs require a closed Editor boundary before resource import."""
    return any(p and Path(p).suffix.lower() in ('.cs','.asmdef','.asmref','.rsp','.dll')
               for p in (op['source'],op['target']))


def identity(meta, engine):
    if engine == 'Assets':
        found = GUID.search(meta)
        return found.group(1).decode() if found else None
    document = load(meta)
    value = document.get('uuid')
    return value if isinstance(value,str) and value else None


def inventory_assets(root,files,profile):
    """Bind root asset GUIDs to exact owned file/meta pairs; directories aren't assets."""
    prefix = asset_root(profile) + '/'; units = {}; paths = {}
    with RootReader(root) as view:
        for path,row in files.items():
            if not path.startswith(prefix) or path.endswith('.meta'): continue
            meta = files.get(path+'.meta')
            if meta:
                raw=view.read(path+'.meta')
                if sha(raw)!=meta['sha256']:fail('CANDIDATE_DRIFT',path+'.meta','Metadata changed during identity read')
                guid=identity(raw,prefix[:-1])
            else:guid=None
            key = 'guid:'+guid if guid else 'path:'+path
            if key in units: fail('ADOPT_DUPLICATE_IDENTITY',path,'Multiple owned assets have the same GUID/UUID')
            units[key] = dict(path=path,guid=guid,file=row,meta=meta)
            paths[path] = key
    return units


def project_files(root,profile):
    prefix=asset_root(profile); directory=inside(root,prefix)
    if not directory.is_dir():fail('ADOPT_TARGET_PROJECT',str(root),'Expected an existing native project')
    files={};folded={}
    with RootReader(root) as view:
        for path in sorted(directory.rglob('*')):
            if path.is_symlink():fail('SYMLINK_PATH',str(path),'Target contains a symbolic link')
            if not path.is_file(): continue
            relative=path.relative_to(root).as_posix();key=unicodedata.normalize('NFC',relative).casefold()
            if key in folded:fail('ADOPT_PATH_COLLISION',relative,'Case/Unicode collision in target')
            folded[key]=relative
            digest,size=view.digest(relative)
            files[relative]=dict(path=relative,sha256=digest,bytes=size)
    from grea.kernel.output_limits import check_project_inventory
    check_project_inventory(list(files.values()),str(root))
    return files


def existing_parent_spellings(files):
    """Keep the exact spelling of directories already owned by the target."""
    result={}
    for path in files:
        parts=path.split('/')[:-1]
        for i in range(1,len(parts)+1):
            parent='/'.join(parts[:i]);key=unicodedata.normalize('NFC',parent).casefold()
            if key in result and result[key]!=parent:
                fail('ADOPT_PARENT_COLLISION',parent,'Existing directories differ only by case or Unicode spelling')
            result[key]=parent
    return result


def canonical_existing_parent(path,parents):
    parts=path.split('/')
    for i in range(len(parts)-1,0,-1):
        parent=parents.get(unicodedata.normalize('NFC','/'.join(parts[:i])).casefold())
        if parent is not None:return parent+'/'+ '/'.join(parts[i:])
    return path


def same_payload(left,right):
    def shape(unit):return tuple((unit.get(k) or {}).get('sha256') for k in ('file','meta')) if unit else None
    return shape(left)==shape(right)


def _unity_path_guid_collision(baseline, occupied, incoming):
    """Report an occupied Unity path without treating path equality as ownership."""
    if not occupied or not occupied['guid'] or not incoming['guid'] or occupied['guid'] == incoming['guid']:
        return None
    baseline_guid = baseline['guid'] if baseline else None
    same_identity = baseline_guid == occupied['guid']
    return dict(
        path=incoming['path'], targetGuid=occupied['guid'], incomingGuid=incoming['guid'], baselineGuid=baseline_guid,
        targetAssetChanged=(occupied['file']['sha256'] != baseline['file']['sha256']) if same_identity else None,
        targetMetaChanged=(occupied['meta']['sha256'] != baseline['meta']['sha256']) if same_identity else None,
    )


_PREFAB_DOCUMENT = re.compile(rb'^--- !u!([0-9]+) &(-?[0-9]+)( stripped)?\r?$', re.M)
_PREFAB_ASSET_POINTER = rb'\{fileID: (-?[0-9]+), guid: ([a-f0-9]{32}), type: ([0-9]+)\}'
_PREFAB_TEMPLATE = re.compile(rb'^  m_SourcePrefab: ' + _PREFAB_ASSET_POINTER + rb'\r?$', re.M)
_PREFAB_CORRESPONDENCE = re.compile(rb'^  m_CorrespondingSourceObject: ' + _PREFAB_ASSET_POINTER + rb'\r?$', re.M)
_PREFAB_INSTANCE = re.compile(rb'^  m_PrefabInstance: \{fileID: (-?[0-9]+)\}\r?$', re.M)


def _prefab_pointer(pattern, raw, start, end):
    matches = pattern.findall(raw, start, end)
    if len(matches) != 1:
        return None
    match = matches[0]
    local_id = match[0] if isinstance(match, tuple) else match
    return match if local_id != b'0' else None


def prefab_objects(root, asset):
    """Read saved document IDs and native instance lineage from Unity text Prefabs."""
    row = asset['file']
    raw = read(inside(root, asset['path']), max_bytes=FILE_BYTES)
    if len(raw) != row['bytes'] or sha(raw) != row['sha256']:
        fail('ADOPT_PREFAB_DRIFT', asset['path'], 'Prefab changed during local ID inspection')
    if not raw.startswith((b'%YAML 1.1\n', b'%YAML 1.1\r\n')):
        return None
    documents = list(_PREFAB_DOCUMENT.finditer(raw))
    if not documents or len(documents) != raw.count(b'\n--- !u!'):
        return None
    objects, relations = {}, {}
    for index, match in enumerate(documents):
        class_id, local_id, stripped = match.groups()
        if local_id == b'0' or local_id in objects:
            return None
        objects[local_id] = (class_id, bool(stripped))
        if not stripped and class_id != b'1001':
            continue
        end = documents[index + 1].start() if index + 1 < len(documents) else len(raw)
        if stripped:
            source = _prefab_pointer(_PREFAB_CORRESPONDENCE, raw, match.end(), end)
            owner = _prefab_pointer(_PREFAB_INSTANCE, raw, match.end(), end)
            if not source or not owner:
                return None
            relations[local_id] = (source, owner)
        else:
            template = _prefab_pointer(_PREFAB_TEMPLATE, raw, match.end(), end)
            if not template:
                return None
            relations[local_id] = template
    return objects, relations


def _editor_kind(executable):
    # Exact executable suffixes, never a substring of flattened argv.
    name=executable.replace('\\','/')
    if name.endswith('/Unity.app/Contents/MacOS/Unity') or name.endswith('/Unity.exe') or name.endswith('/Editor/Unity'):
        return 'unity'
    if name.endswith('/CocosCreator.app/Contents/MacOS/CocosCreator') or name.endswith('/CocosCreator.exe'):
        return 'creator'
    return None


def _editor_project(arguments,kind):
    flags={'-projectpath'} if kind=='unity' else {'--path','--project','-project'}
    projects=[]
    for i,arg in enumerate(arguments[1:],1):
        key,sep,value=arg.partition('=')
        if key.lower() not in flags:continue
        if not sep:
            if i+1>=len(arguments):return None
            value=arguments[i+1]
        if not value or not Path(value).is_absolute():return None
        projects.append(Path(value).resolve())
    if not projects or len(set(projects))!=1:return None
    return projects[0]


def native_lock(root):
    markers=[name for name in ('Temp/UnityLockfile','temp/editor.lock') if inside(root,name).exists()]
    if not markers:return
    # Retain stale markers. The Editor acquires its own OS lock; this check
    # only rejects an observed live Editor or an unresolved Editor identity.
    import subprocess
    from .process_identity import snapshot as process_snapshot
    try:
        rows=subprocess.run(['ps','-ww','-axo','pid=,comm='],stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,text=True,timeout=10,check=True).stdout.splitlines()
        candidates=[]
        for row in rows:
            if not row.strip():continue
            parts=row.strip().split(None,1)
            if len(parts)!=2 or not parts[0].isdigit() or int(parts[0])<=0:
                raise ValueError('invalid process inventory')
            pid,executable=int(parts[0]),parts[1]
            if _editor_kind(executable):candidates.append((pid,executable))
    except (OSError,subprocess.SubprocessError,ValueError):
        fail('ADOPT_EDITOR_STATE_UNKNOWN',str(root),'Cannot verify an existing Editor marker; preserve it and inspect the target')
    for pid,executable in candidates:
        observed=process_snapshot(pid)
        if observed['status']=='missing':continue
        if observed['status']!='verified' or observed['executablePath']!=executable:
            fail('ADOPT_EDITOR_STATE_UNKNOWN',str(root),'Cannot verify a possible Editor process; preserve the marker')
        kind=_editor_kind(observed['executablePath'])
        arguments=observed.get('arguments')
        project=_editor_project(arguments,kind) if isinstance(arguments,list) and all(isinstance(a,str) for a in arguments) else None
        if project is None:
            fail('ADOPT_EDITOR_STATE_UNKNOWN',str(root),'Cannot verify the open project of an Editor process; preserve the marker')
        if project==Path(root).resolve():
            fail('ADOPT_EDITOR_BUSY',str(root),'Target is open in an Editor; close it normally before adoption')


def project_requirements(incoming,target,profile,*,resolution=None):
    if resolution is not None:
        from .unity_package_requirements import resolve_requirements
        return resolve_requirements(incoming,target,profile,source_project=Path(resolution["sourceProject"]),editor_path=Path(resolution["editorPath"]),evidence=resolution["evidence"])
    observed={};conflicts=[];requirements={}
    if profile.startswith('unity-'):
        version_file=inside(target,'ProjectSettings/ProjectVersion.txt')
        version=version_file.read_text() if version_file.is_file() else ''
        if not re.search(r'^m_EditorVersion: '+re.escape(UNITY_EDITOR)+r'\s*$',version,re.M):
            conflicts.append(dict(identity='project-version',reason='target-editor-version',current=None,desired=UNITY_EDITOR))
        for relative in ('Packages/manifest.json','ProjectSettings/ProjectVersion.txt'):
            file=inside(target,relative);observed[relative]=digest_file(file) if file.is_file() else None
        source=inside(incoming,'Packages/manifest.json');local=inside(target,'Packages/manifest.json')
        required=load(read(source)).get('dependencies',{}) if source.is_file() else {}
        present=load(read(local)).get('dependencies',{}) if local.is_file() else {}
        requirements=required
        for name,version in required.items():
            if present.get(name)!=version:
                conflicts.append(dict(identity='package:'+name,reason='package-requirement',current=present.get(name),desired=version))
    else:
        file=inside(target,'package.json');document=load(read(file)) if file.is_file() else {}
        observed['package.json']=digest_file(file) if file.is_file() else None
        if document.get('creator',{}).get('version')!='3.8.8':
            conflicts.append(dict(identity='project-version',reason='target-editor-version',current=None,desired='3.8.8'))
    return dict(files=observed,packages=requirements,policy='preserve target settings; never install or overwrite dependencies'),conflicts


def build_plan(candidate,target,baseline=None,lineage=None,sdk_migration=None,expected_sdk_migration_sha256=None):
    incoming,im,ifiles,ih=snapshot(candidate);verify(incoming,ifiles)
    from .adoption_dependencies import validate_dependencies
    dependencies=validate_dependencies(im,ifiles)
    target=safe(target)
    if target==incoming or target.is_relative_to(incoming) or incoming.is_relative_to(target):
        fail('OUTPUT_OVERLAP',str(target),'Adoption target and candidate must be independent')
    recovery_state=any(inside(target,p).exists() for p in ('.grea-recovery/adoption/state.json',STATE_PATHS['.grea-recovery/adoption/state.json']))
    if recovery_state and not inside(target,state_relative(target)).exists():
        fail('ADOPT_LEGACY_STATE',str(target),'Recovery-adoption state is retained and is not reinterpreted. Continue old transactions with grea recover adopt and use an explicit independent baseline in a fresh owned copy')
    if lineage and not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',lineage):fail('ADOPT_LINEAGE',str(lineage),'Expected explicit stable project namespace')
    state_path=inside(target,state_relative(target));state=load(read(state_path,max_bytes=MANIFEST_BYTES),max_nodes=MANIFEST_NODES) if state_path.exists() else None
    explicit_lineage=lineage or (state or {}).get('lineageOverride')
    if explicit_lineage:
        if im['_manifestName']!='recovery-manifest.json' or 'namespace' in load(read(incoming/im['_manifestName'],max_bytes=MANIFEST_BYTES),max_nodes=MANIFEST_NODES):
            fail('ADOPT_LINEAGE',str(incoming),'An existing declared namespace cannot be overridden')
        im['namespace']=explicit_lineage
    if state and state.get('namespace')!=im['namespace']:fail('ADOPT_LINEAGE',str(target),'Saved project namespace differs')
    if baseline:
        old,bm,bfiles,bh=snapshot(baseline)
        if old not in (incoming,target):verify(old,bfiles)
        if old==target or old.is_relative_to(target) or target.is_relative_to(old):fail('OUTPUT_OVERLAP',str(old),'Baseline must be an immutable independent export')
        if explicit_lineage and bm['_manifestName']=='recovery-manifest.json':bm['namespace']=explicit_lineage
        if (bm['namespace'],bm['targetProfile'])!=(im['namespace'],im['targetProfile']):
            fail('ADOPT_LINEAGE',str(old),'Baseline and candidate target/namespace differ')
        before=inventory_assets(old,bfiles,bm['targetProfile'])
        if state and state.get('incomingManifestSha256')!=bh:
            fail('ADOPT_BASELINE_STALE',str(old),'Baseline differs from the previous adopted generation')
    elif state:
        if state.get('targetRoot')!=str(target) or (state.get('namespace'),state.get('targetProfile'))!=(im['namespace'],im['targetProfile']):
            fail('ADOPT_LINEAGE',str(target),'Saved adoption state belongs to another project/namespace')
        before=state['generation'];bh=state['incomingManifestSha256']
    else:fail('ADOPT_BASELINE_REQUIRED',str(target),'First adoption requires an explicit frozen baseline')
    profile=im['targetProfile'];actual=project_files(target,profile);current=inventory_assets(target,actual,profile);desired=inventory_assets(incoming,ifiles,profile)
    requirements,conflicts=project_requirements(incoming,target,profile)
    from .adoption_sdk import validate_spec
    sdk_spec=validate_spec(sdk_migration,expected_sdk_migration_sha256,incoming,ih,ifiles,target,actual)
    sdk_variants={v['path']:v for pair in (sdk_spec or {}).get('assemblies',[]) for v in pair['variants']}
    if len(sdk_variants)!=sum(len(pair['variants']) for pair in (sdk_spec or {}).get('assemblies',[])):
        fail('ADOPT_SDK_SPEC','assemblies','A DLL path is assigned to multiple canonical roles')
    operations=[];preserved=[];removed=[];used=set();parents=existing_parent_spellings(actual)
    unity = profile.startswith('unity-')
    before_by_path = {row['path']: row for row in before.values()} if unity else {}
    current_by_path = {row['path']: row for row in current.values()} if unity else {}
    def conflict(key,reason,left,right):
        row = dict(identity=key,reason=reason,current=left.get('path') if left else None,desired=right.get('path') if right else None)
        if unity and reason in ('unowned-destination-or-identity', 'occupied-destination'):
            path = right['path']
            collision = _unity_path_guid_collision(before_by_path.get(path), current_by_path.get(path), right)
            if collision:
                row['pathGuidCollision'] = collision
        conflicts.append(row)
    for key,unit in sorted(desired.items()):
        base=before.get(key);live=current.get(key);dest=unit['path']
        canonical=canonical_existing_parent(dest,parents)
        if canonical!=dest:
            conflict(key,'existing-parent-path-spelling',dict(path=canonical),unit);continue
        sdk_variant=sdk_variants.get(dest)
        if live:used.add(live['path'])
        # A missing source meta has no proven identity. Its existing path may not
        # be claimed under a newly invented GUID after native import.
        if live is None and key.startswith('path:') and dest in actual:
            live=dict(path=dest,guid=None,file=actual[dest],meta=actual.get(dest+'.meta'));used.add(dest)
        if sdk_variant and sdk_variant['action']=='reuse':
            if not live or live['path']!=dest or not same_payload(live,unit):
                conflict(key,'managed-sdk-reuse-drift',live,unit);continue
            preserved.append(dict(identity=key,path=dest,reason='explicit-sdk-reuse',present=True));continue
        if sdk_variant and sdk_variant['action']=='replace-preserve-guid':
            if (not live or live['path']!=dest or live['guid']!=sdk_variant['after']['guid']
                    or live['file']['sha256']!=sdk_variant['before']['sha256']
                    or (live.get('meta') or {}).get('sha256')!=sdk_variant['before']['metaSha256']):
                conflict(key,'managed-sdk-canonical-before-image-drift',live,unit);continue
            operations.append(dict(action='update',identity=key,source=dest,target=dest,guid=sdk_variant['after']['guid'],before=live,after=unit,sdkMigrationRole=sdk_variant['pairRole'],sdkDomain=sdk_variant['domain']));continue
        if base and unit['path']==base['path'] and same_payload(base,unit):
            preserved.append(dict(identity=key,path=live['path'] if live else base['path'],reason='incoming-unchanged',present=live is not None));continue
        if unit['file'].get('owner')!='generated' or base and base['file'].get('owner') in ('manual','retained'):
            conflict(key,'non-generated-owner',live,unit);continue
        if not base:
            if live or dest in actual or dest+'.meta' in actual:
                conflict(key,'unowned-destination-or-identity',live,unit);continue
            operations.append(dict(action='add',identity=key,source=None,target=dest,guid=unit['guid'],before=None,after=unit));continue
        if not live:
            conflict(key,'locally-deleted',None,unit);continue
        if live['path']!=base['path'] and live['path']!=dest:
            conflict(key,'locally-moved',live,unit);continue
        if not same_payload(live,base):
            if live['path']==dest and same_payload(live,unit):
                preserved.append(dict(identity=key,path=dest,reason='already-applied',present=True));continue
            conflict(key,'locally-modified',live,unit);continue
        if dest!=live['path'] and (dest in actual or dest+'.meta' in actual):
            conflict(key,'occupied-destination',live,unit);continue
        if not unit['guid'] and dest!=live['path']:
            conflict(key,'unproven-move-identity',live,unit);continue
        if (profile.startswith('unity-') and dest.lower().endswith('.prefab')
                and live['file']['sha256'] != unit['file']['sha256']):
            old_prefab = prefab_objects(target, live)
            new_prefab = prefab_objects(incoming, unit)
            if old_prefab is None or new_prefab is None:
                conflict(key, 'prefab-local-identities-unverified', live, unit);continue
            old_objects, old_relations = old_prefab
            new_objects, new_relations = new_prefab
            if any(new_objects.get(local_id) != kind for local_id, kind in old_objects.items()):
                conflict(key, 'prefab-local-identities-changed', live, unit);continue
            if any(new_relations.get(local_id) != relation for local_id, relation in old_relations.items()):
                conflict(key, 'prefab-instance-lineage-changed', live, unit);continue
        operations.append(dict(action='move' if dest!=live['path'] else 'update',identity=key,source=live['path'],target=dest,guid=unit['guid'],before=live,after=unit))
    for key,unit in before.items():
        if key not in desired:
            live=current.get(key);removed.append(dict(identity=key,path=live['path'] if live else unit['path'],present=live is not None))
    for op in operations:
        if compile_operation(op) and (not op['after']['meta'] or not op['guid'] or op['before'] and not op['before']['meta']):
            conflicts.append(dict(identity=op['identity'],reason='compiler-input-requires-owned-metadata',current=op['source'],desired=op['target']))
    if sdk_spec:
        operation_by_target={op['target']:op for op in operations}
        for retained in (sdk_spec.get('retainedInactiveAssemblies') or {}).get('assemblies',[]):
            if any(op['source']==retained['path'] or op['target']==retained['path'] for op in operations):
                conflicts.append(dict(identity='managed-sdk-retained-inactive:'+retained['path'],reason='managed-sdk-retained-inactive-must-remain-untouched',current=retained['path'],desired=retained['path']))
        for op in operations:
            if op['target'].lower().endswith('.unity'):
                conflicts.append(dict(identity='managed-sdk-scene:'+op['target'],reason='managed-sdk-scene-reference-inventory-unsupported',current=op['target'],desired=op['target']))
        for pair in sdk_spec['assemblies']:
            for variant in pair['variants']:
                op=operation_by_target.get(variant['path'])
                if variant['action']=='replace-preserve-guid' and (not op or not op.get('before') or op['guid']!=variant['after']['guid']):
                    conflicts.append(dict(identity='managed-sdk:'+pair['role'],reason='managed-sdk-canonical-replacement-not-planned',current=variant['path'],desired=variant['path']))
                if variant['action']=='add' and op and op.get('before'):
                    conflicts.append(dict(identity='managed-sdk:'+pair['role'],reason='managed-sdk-add-destination-owned',current=variant['path'],desired=variant['path']))
        for reference in sdk_spec['references']:
            if reference['root']=='candidate' and reference['action']=='map':
                op=operation_by_target.get(reference['assetPath'])
                if not op or op.get('after',{}).get('file',{}).get('sha256')!=reference['assetSha256']:
                    conflicts.append(dict(identity='managed-sdk-reference:'+reference['assetPath'],reason='managed-sdk-reference-map-needs-owned-operation',current=reference['assetPath'],desired=reference['assetPath']))
            if reference['root']=='target' and reference['assetPath'] in operation_by_target:
                conflicts.append(dict(identity='managed-sdk-reference:'+reference['assetPath'],reason='managed-sdk-reference-target-must-be-untouched',current=reference['assetPath'],desired=reference['assetPath']))
    from .adoption_assemblies import inspect_compatibility
    assembly_compatibility=inspect_compatibility(incoming,target,im,desired,current,operations,profile,sdk_spec)
    conflicts.extend(assembly_compatibility['conflicts'])
    # Moving parent directories is deliberately not implicit: each asset has its
    # own native move and folder GUIDs owned by the developer stay untouched.
    return dict(schemaVersion=1,contract='grea-development-adopt/1',producer=dict(name='grea',version=__version__),algorithmSha256=algorithm_id(),targetRoot=str(target),candidateRoot=str(incoming),
                candidateManifestName=im['_manifestName'],incomingManifestSha256=ih,beforeManifestSha256=bh,
                targetProfile=profile,namespace=im['namespace'],lineageOverride=explicit_lineage,projectRequirements=requirements,targetStateSha256=digest_file(state_path) if state else None,
                targetFiles=actual,generation=desired,operations=operations,conflicts=conflicts,preserved=preserved,adoptionDependencies=dependencies,managedAssemblyCompatibility=assembly_compatibility,
                managedAssemblyMigration=sdk_spec,managedAssemblyMigrationSpecPath=sdk_spec['path'] if sdk_spec else None,managedAssemblyMigrationSpecSha256=sdk_spec['sha256'] if sdk_spec else None,
                executionPolicy='compiler-inputs-closed-editor-then-resources; independent-reopen; single-commit',
                retainedRemoved=removed,counts=dict(operations=len(operations),conflicts=len(conflicts),preserved=len(preserved),retainedRemoved=len(removed)),
                identityReadback='pending-native',business='not_run',visual='not_run')


def preview(candidate,target,output,baseline=None,lineage=None,sdk_migration=None,expected_sdk_migration_sha256=None):
    plan=build_plan(candidate,target,baseline,lineage,sdk_migration,expected_sdk_migration_sha256)
    out=new_output(output,[safe(candidate),safe(target),*([safe(baseline)] if baseline else []),*([safe(sdk_migration)] if sdk_migration else [])])
    write_json(out/'adoption-plan.json',plan)
    identity=sha(encoded(plan));write_json(out/'plan-identity.json',dict(schemaVersion=1,sha256=identity))
    result=dict(status='blocked' if plan['conflicts'] else 'planned',counts=plan['counts'],planSha256=identity,report=str(out/'adoption-plan.json'))
    write_json(out/'adoption-result.json',result);return result


def checked_plan(path,expected=None):
    path=safe(path);raw=read(path,max_bytes=MANIFEST_BYTES);plan=load(raw,max_nodes=MANIFEST_NODES)
    saved=load(read(path.parent/'plan-identity.json'))
    if saved.get('sha256')!=sha(raw) or expected and expected!=sha(raw):fail('ADOPT_PLAN_CHANGED',str(path),'Plan identity differs')
    if plan.get('contract')!='grea-development-adopt/1':fail('ADOPT_PLAN_CONTRACT',str(path),'Unknown adoption contract')
    return plan,sha(raw)


def prepare(plan_path,output,expected=None):
    """Recheck, stage bounded immutable payloads and before-images before Editor launch."""
    plan,identity_hash=checked_plan(plan_path,expected);target=safe(plan['targetRoot']);native_lock(target)
    if plan['conflicts']:fail('ADOPT_CONFLICT',str(plan_path),'Resolve conflicts with a new reviewed generation before execution')
    if plan.get('algorithmSha256')!=algorithm_id():fail('ADOPT_ALGORITHM_CHANGED',str(plan_path),'Adoption implementation changed; generate a new preview')
    incoming,m,files,h=snapshot(plan['candidateRoot'])
    if h!=plan['incomingManifestSha256']:fail('ADOPT_SOURCE_CHANGED',str(incoming),'Candidate manifest changed')
    verify(incoming,files)
    for relative,expected in plan['projectRequirements']['files'].items():
        file=inside(target,relative)
        if (digest_file(file) if file.is_file() else None)!=expected:fail('ADOPT_STALE_TARGET',relative,'Target project settings changed after preview')
    actual=project_files(target,plan['targetProfile'])
    if actual!=plan['targetFiles']:fail('ADOPT_STALE_TARGET',str(target),'Target changed after preview')
    from .adoption_sdk import validate_spec
    sdk_spec=validate_spec(plan.get('managedAssemblyMigrationSpecPath'),plan.get('managedAssemblyMigrationSpecSha256'),incoming,h,files,target,actual)
    if sdk_spec!=plan.get('managedAssemblyMigration'):
        fail('ADOPT_SDK_SPEC_DRIFT',str(plan_path),'SDK migration spec or native inputs differ from the frozen plan')
    state=inside(target,state_relative(target))
    if (digest_file(state) if state.exists() else None)!=plan['targetStateSha256']:fail('ADOPT_BASELINE_STALE',str(target),'Adoption state changed')
    out=new_output(output,[target,incoming,safe(plan_path).parent,*([safe(plan['managedAssemblyMigrationSpecPath'])] if plan.get('managedAssemblyMigrationSpecPath') else [])])
    write_json(out/'adoption-plan.json',plan);write_json(out/'plan-identity.json',dict(schemaVersion=1,sha256=identity_hash))
    for index,op in enumerate(plan['operations']):
        for kind,suffix in (('file',''),('meta','.meta')):
            after=op['after'].get(kind)
            if after:copy_verified(inside(incoming,op['target']+suffix),out/f'after/{index}/{kind}',after['sha256'],after['bytes'])
            before=(op.get('before') or {}).get(kind)
            if before:copy_verified(inside(target,op['source']+suffix),out/f'before/{index}/{kind}',before['sha256'],before['bytes'])
    if state.exists():copy_verified(state,out/'before-state.json',digest_file(state),state.stat().st_size)
    journal=dict(schemaVersion=1,contract='grea-development-adopt/1',planSha256=identity_hash,state='prepared',targetRoot=str(target),written=[],restored=[],processExited=True)
    write_json(out/'journal.json',journal)
    return out,plan,journal


def commit_state(stage,plan,journal,readback,*,canonicalize_existing_parents=False):
    target=safe(plan['targetRoot']);after=project_files(target,plan['targetProfile']);changed=set()
    aliases={};parents=existing_parent_spellings(plan['targetFiles'])
    if canonicalize_existing_parents:
        for op in plan['operations']:
            canonical=canonical_existing_parent(op['target'],parents)
            if canonical!=op['target']:
                if op['action']!='add' or op['source'] is not None:
                    fail('ADOPT_PATH_RECONCILIATION',op['target'],'Only added files under a preexisting parent can be reconciled')
                aliases[op['target']]=canonical
    sdk_mutations={r['assetPath'] for r in (plan.get('managedAssemblyMigration') or {}).get('references',[]) if r['root']=='candidate' and r['action']=='map'}
    native_apply=None
    if sdk_mutations:
        native_apply=load(read(stage/'native-apply.json',max_bytes=128*1024**2),max_nodes=8_000_000)
        if native_apply.get('status')!='verified' or native_apply.get('planSha256')!=journal['planSha256']:
            fail('ADOPT_SDK_READBACK','native-apply.json','SDK reference migration lacks a verified same-plan native report')
        observed={row.get('path'):row for row in native_apply.get('observedAfter',[])}
        for path in sdk_mutations:
            if path not in observed or path not in after or observed[path].get('fileHash')!=after[path]['sha256'] or observed[path].get('metaHash')!=(after.get(path+'.meta') or {}).get('sha256'):
                fail('ADOPT_SDK_READBACK',path,'Native SDK reference result differs from its saved readback')
    for relative,expected in plan['projectRequirements']['files'].items():
        file=inside(target,relative)
        if (digest_file(file) if file.is_file() else None)!=expected:fail('ADOPT_PROJECT_DRIFT',relative,'Target project settings changed during adoption')
    for op in plan['operations']:
        for kind,suffix in (('file',''),('meta','.meta')):
            expected=op['after'].get(kind)
            if expected:
                path=aliases.get(op['target'],op['target'])+suffix;changed.add(path)
                if path not in after or after[path]['sha256']!=expected['sha256']:
                    if not (kind=='file' and op['target'] in sdk_mutations and native_apply):
                        fail('ADOPT_READBACK',path,'Applied file differs from staged candidate')
            if op['source']:changed.add(op['source']+suffix)
    for path,before in plan['targetFiles'].items():
        if path not in changed and after.get(path)!=before:fail('ADOPT_MANUAL_DRIFT',path,'Untouched target file changed during adoption')
    generation={key:dict(value) for key,value in plan['generation'].items()}
    for op in plan['operations']:
        if op['target'] in sdk_mutations or op['target'] in aliases:
            item=generation.get(op['identity'])
            if item is None:fail('ADOPT_SDK_READBACK',op['target'],'Mapped reference asset is absent from the adoption generation')
            path=aliases.get(op['target'],op['target']);item['path']=path
            item['file']=dict(after[path],owner=item['file']['owner'])
            meta=after.get(path+'.meta')
            item['meta']=dict(meta) if meta else None
    state=dict(schemaVersion=1,targetRoot=str(target),namespace=plan['namespace'],lineageOverride=plan.get('lineageOverride'),targetProfile=plan['targetProfile'],
               incomingManifestSha256=plan['incomingManifestSha256'],generation=generation,planSha256=journal['planSha256'],
               retainedRemoved=plan['retainedRemoved'],transaction=str(stage),nativeReadback=readback,resolvedTargetPaths=aliases)
    from .transaction_fs import atomic
    atomic(inside(target,STATE),encoded(state))
    journal.update(state='complete',resolvedTargetPaths=aliases,afterStateSha256=sha(encoded(state)),targetFilesAfter=after,readback=readback)
    write_json(stage/'journal.json',journal)
    return dict(status='adopted',counts=plan['counts'],transaction=str(stage),planSha256=journal['planSha256'],nativeReadback=readback,report=str(stage/'journal.json'))
