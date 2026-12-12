"""Bounded, read-only Unity project inspection and non-executable inspection plans."""
import hashlib
import json
from pathlib import PurePosixPath
from grea.host.paths import Path
import re
import unicodedata
from collections import deque

from jsonschema import Draft202012Validator
from .common import GreaError, digest
from .unity_project_files import KEYWORDS, Reader, overlaps, relative, strict_json  # noqa: F401  (public names)
from .unity_generation import build_recipe, load_profile, plan_generation
from grea.contracts.unity_project import PROFILE, REPORT, PLAN, REFERENCE, STANDARD_VERSION, PLANNER_VERSION, LEGACY_TEMPLATE, ASSET_ONLY_TEMPLATE, ASSET_ONLY_REFERENCE, documents

LIMITATIONS = [
    'Static filesystem observations only; no Editor, package restore, imports, code execution or project writes.',
    'This operation is read-only; use plan_unity_generation and generate_unity_project for the separate create-only recipe.',
    'GUID text and assembly references do not prove fileID bindings, dynamic loading, compilation or gameplay parity.',
    'Editor, PlayMode, Player and existing-game behavior acceptance remain not_run.',
    'Exceptions are recorded but do not suppress findings in static inspection.',
    'A supplied baseline is hashed as caller-provided evidence; its behavioral claims are not verified.',
]
def _inspect(project_root, profile, mode, scope, baseline, max_files, max_bytes, cancel):
    reader = Reader(project_root, max_files, max_bytes, cancel)
    profile = relative(profile)
    p = strict_json(reader.read(profile, json_file=True), profile)
    errors = list(Draft202012Validator(PROFILE).iter_errors(p))
    if errors:
        first = sorted(errors, key=lambda e: str(list(e.path)))[0]
        raise GreaError('INVALID_PROFILE', 'Profile does not match unity-project schema v1.',
                        details={'path': list(first.path), 'validator': first.validator})
    if any(x in KEYWORDS for x in p['namespace'].split('.')) or any(x['name'] in KEYWORDS for x in p['modules']):
        raise GreaError('INVALID_PROFILE', 'C# namespace and module identifiers cannot be reserved keywords.')
    paths = p['paths']
    unity = relative(paths['unityProject'], allow_dot=True)
    def at(value):
        return str(PurePosixPath(unity) / value)
    managed = [at(x) for x in ('Assets', 'Packages', 'ProjectSettings')]
    for key in ('evidenceRoot', 'buildRoot'):
        relative(paths[key])
        if any(overlaps(paths[key], x) for x in managed) or overlaps(paths[key], profile):
            raise GreaError('INVALID_PROFILE', 'Evidence/build paths must not overlap managed inputs or profile.')
        reader.path(paths[key])
    if overlaps(paths['evidenceRoot'], paths['buildRoot']):
        raise GreaError('INVALID_PROFILE', 'Evidence and build roots must be separate.')
    if any(overlaps(profile, x) for x in managed):
        raise GreaError('INVALID_PROFILE', 'Profile must be outside Unity managed input trees.')
    for value in p['scenes'].values():
        relative(value)
        if not value.startswith('Assets/') or not value.endswith('.unity'):
            raise GreaError('INVALID_PROFILE', 'Scenes must use explicit Assets-relative .unity paths.')
        reader.path(at(value))
    asset_only = p['template'] == ASSET_ONLY_TEMPLATE
    if asset_only and mode == 'new':
        raise GreaError('UNSUPPORTED_TEMPLATE', 'Recovered asset collections can only be inspected as existing projects.')
    if not asset_only and p['scenes']['bootstrap'] == p['scenes']['entry']:
        raise GreaError('INVALID_PROFILE', 'Bootstrap and content scene must be distinct in the reference profile.')
    if p['saveNamespace'] == p['qaSaveNamespace']:
        raise GreaError('INVALID_PROFILE', 'QA and player save namespaces must be distinct.')
    for module in p['modules']:
        relative(module['name'])
    module_names = [unicodedata.normalize('NFC', x['name']).casefold() for x in p['modules']]
    if len(set(module_names)) != len(module_names):
        raise GreaError('INVALID_PROFILE', 'Module names collide after portable normalization.')
    if not asset_only and ('lifecycle' not in p['features'] or ('ui' in p['features'] and 'resources' not in p['features'])):
        raise GreaError('INVALID_PROFILE', 'Lifecycle is required; UI also requires resources.')
    for exception in p['exceptions']:
        relative(exception['scope']); reader.path(at(exception['scope']))
    if mode == 'refactor' and (not scope or not baseline):
        raise GreaError('BASELINE_REQUIRED', 'Refactor planning requires explicit Unity-relative scope and an existing evidence baseline file.')
    roots = scope or ['Assets', 'Packages', 'ProjectSettings']
    roots = sorted(set(relative(x) for x in roots))
    if any(PurePosixPath(x).parts[0] not in ('Assets', 'Packages', 'ProjectSettings') for x in roots):
        raise GreaError('INVALID_PROJECT_PATH', 'Scope is restricted to Assets, Packages and ProjectSettings.')
    if any(overlaps(a, b) for i, a in enumerate(roots) for b in roots[i+1:]):
        raise GreaError('INVALID_PROJECT_PATH', 'Scope entries must not overlap.')
    findings = []
    def finding(code, path, message, rule='STR-01', severity='error'):
        if len(findings) >= 10000:
            raise GreaError('RESOURCE_LIMIT', 'Finding budget exceeded; inspection is incomplete.')
        findings.append({'code': code, 'severity': severity, 'path': path, 'message': message[:1024], 'ruleId': rule})
    target = reader.path(unity)
    if target.exists() and not target.is_dir():
        raise GreaError('PATH_CONFLICT', 'Unity target is not a directory.')
    if mode == 'new':
        if target.exists() and reader.children(unity):
            finding('TARGET_NOT_EMPTY', unity, 'New mode requires an absent or empty Unity target; nothing will be overwritten.')
        if any(p['dependencyLock'].values()):
            finding('INVALID_NEW_LOCK', profile, 'New projects declare package versions but cannot claim existing lock fingerprints.', 'GEN-01')
    else:
        for name in ('Assets', 'Packages', 'ProjectSettings'):
            if not reader.path(at(name)).is_dir():
                finding('MISSING_PROJECT_DIRECTORY', at(name), 'An adopted project requires this Unity directory.')
    for rel in roots:
        reader.scan(at(rel))
        if rel.startswith('Assets/') and not rel.endswith('.meta') and reader.path(at(rel)+'.meta').is_file():
            reader.read(at(rel)+'.meta')
        if mode == 'refactor' and not reader.path(at(rel)).exists():
            finding('MISSING_SCOPE', at(rel), 'Requested refactor scope does not exist.')
    # Version and dependency locks always participate, even in a narrow refactor scope.
    specials = ['ProjectSettings/ProjectVersion.txt', 'Packages/manifest.json', 'Packages/packages-lock.json']
    for rel in specials:
        path = at(rel)
        if reader.path(path).is_file():
            reader.read(path, json_file=rel.endswith('.json'))
        elif mode != 'new':
            finding('MISSING_DEPENDENCY', path, 'Required version/lock input is missing.', 'GEN-01')
    base_identity = None
    if baseline:
        relative(baseline)
        if not PurePosixPath(baseline).is_relative_to(PurePosixPath(paths['evidenceRoot'])):
            raise GreaError('INVALID_PROJECT_PATH', 'Baseline must be an explicit file within evidenceRoot.')
        reader.read(baseline)
        base_identity = reader.identities[baseline]
    generated = False
    if mode == 'adopt' and scope is None and reader.path(at('Tools/Generated/manifests/project.json')).is_file():
        generated = plan_generation(project_root, profile, cancel=cancel)['action'] == 'verify'
    version_path = at(specials[0])
    if version_path in reader.data:
        match = re.search(rb'^m_EditorVersion: ([^\r\n]+)', reader.data[version_path], re.M)
        if not match or match[1].decode('utf-8') != p['toolchain']['editorVersion']:
            finding('EDITOR_VERSION_MISMATCH', version_path, 'Declared and recorded Editor versions differ.', 'GEN-01')
    manifest_path, lock_path = at(specials[1]), at(specials[2])
    for rel, field in [(manifest_path, 'manifestSha256'), (lock_path, 'packagesLockSha256')]:
        if rel in reader.data and reader.identities[rel]['sha256'] != p['dependencyLock'][field] and not (generated and p['dependencyLock'][field] is None):
            finding('DEPENDENCY_LOCK_MISMATCH', rel, 'Profile fingerprint does not match this dependency input.', 'GEN-01')
    if manifest_path in reader.data and lock_path in reader.data:
        manifest = strict_json(reader.data[manifest_path], manifest_path)
        lock = strict_json(reader.data[lock_path], lock_path)
        dependencies = manifest.get('dependencies') if isinstance(manifest, dict) else None
        locked = lock.get('dependencies') if isinstance(lock, dict) else None
        if not isinstance(dependencies, dict) or not isinstance(locked, dict):
            finding('INVALID_DEPENDENCIES', manifest_path, 'Manifest and lock must contain dependency objects.', 'GEN-01')
        else:
            for name, locked_item in locked.items():
                if not isinstance(locked_item, dict) or (locked_item.get('source') not in ('registry', 'builtin') and not (generated and name.startswith('com.grea.') and locked_item.get('source') == 'embedded')):
                    finding('UNSUPPORTED_DEPENDENCY_SOURCE', lock_path, 'Lock entry has no supported registry/builtin source: '+name, 'STR-04')
            for name, expected in p['toolchain']['packages'].items():
                item = locked.get(name)
                if dependencies.get(name) != expected or not isinstance(item, dict) or item.get('version') != expected:
                    finding('MISSING_OR_MISMATCHED_PACKAGE', manifest_path, 'Required package does not match profile: '+name, 'GEN-01')
            for name, version in dependencies.items():
                if not isinstance(version, str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', version):
                    finding('UNSUPPORTED_DEPENDENCY_SOURCE', manifest_path, 'Static inspection does not resolve local, Git or unpinned dependency: '+name, 'STR-04')
                elif not isinstance(locked.get(name), dict) or locked[name].get('version') != version:
                    finding('MISSING_LOCK_ENTRY', lock_path, 'Direct package is absent or mismatched in lock: '+name, 'GEN-01')
    template_ok = p['template'] in (REFERENCE['template'], LEGACY_TEMPLATE, ASSET_ONLY_TEMPLATE)
    if not template_ok:
        finding('UNKNOWN_TEMPLATE', profile, 'Unknown Unity project template.', 'GEN-01')
    known = template_ok and p['toolchain'] == REFERENCE['toolchain'] and p['assetBackend'] == REFERENCE['assetBackend']
    if asset_only:
        expected = ASSET_ONLY_REFERENCE['toolchain']
        known = (all(p['toolchain'][k] == v for k, v in expected.items() if k != 'packages')
                 and p['assetBackend'] == ASSET_ONLY_REFERENCE['assetBackend']
                 and all(p['toolchain']['packages'].get(k) == v for k, v in expected['packages'].items()))
    if not known:
        finding('UNSUPPORTED_COMBINATION', profile, 'This combination is not in the static reference matrix; it will not be substituted.', 'GEN-01')
    if p['frameworkPackages']:
        finding('FRAMEWORK_OVERRIDE_UNSUPPORTED', profile, 'Explicit framework overrides are not resolved by this static operation; bundled recipe packages are verified by ownership.', 'CMP-01')
    if mode != 'new':
        for value in p['scenes'].values():
            rel = at(value)
            if not reader.path(rel).is_file():
                finding('MISSING_SCENE', rel, 'Declared scene input is missing; no scene will be synthesized.', 'PFB-04')
            else:
                reader.read(rel)
    _inventory_findings(reader, finding, at('Assets'))
    _assembly_findings(reader, finding, p['namespace'])
    reader.recheck()
    findings = list({digest(f): f for f in findings}.values())
    inventory = sorted(reader.identities.values(), key=lambda x: x['path'])
    snapshot = digest({'inventory': inventory, 'directories': reader.directories, 'absent': sorted(reader.missing)})
    combination = ASSET_ONLY_REFERENCE if asset_only else REFERENCE
    capability = {'id': combination['id'] if known else None, 'staticPlanning': 'supported' if known else 'unsupported',
                  'editor': 'not_run', 'playMode': 'not_run', 'player': 'not_run', 'generation': 'not_run'}
    report = {'schemaVersion': 1, 'standardVersion': STANDARD_VERSION, 'plannerVersion': PLANNER_VERSION,
              'mode': mode, 'profileSha256': reader.identities[profile]['sha256'], 'snapshotSha256': snapshot,
              'scope': roots, 'inventory': inventory, 'findings': findings,
              'checks': [{'id': 'A0', 'status': 'fail' if any(f['severity']=='error' for f in findings) else 'pass', 'reason': 'Declared inputs, paths and explicit assembly metadata only.'},
                         *[{'id': level, 'status': 'not_run', 'reason': 'Not implemented or executed in static inspection.'} for level in ('A1', 'A2', 'A3', 'A4', 'A5')]],
              'capability': capability, 'staticStatus': 'fail' if any(f['severity']=='error' for f in findings) else 'pass',
              'compliance': 'not_assessed', 'limitations': LIMITATIONS}
    Draft202012Validator(REPORT).validate(report)
    return p, report, reader, at, base_identity


def _inventory_findings(reader, finding, assets_root):
    portable, guids = {}, {}
    for rel, row in sorted(reader.identities.items()):
        normalized = unicodedata.normalize('NFC', rel).casefold()
        if normalized in portable and portable[normalized] != rel:
            finding('PATH_COLLISION', rel, 'Portable path collides with '+portable[normalized])
        portable[normalized] = rel
        if row['guid']:
            if row['guid'] in guids:
                finding('DUPLICATE_GUID', rel, 'GUID duplicates '+guids[row['guid']], 'PFB-04')
            guids[row['guid']] = rel
        if rel.endswith('.meta') and PurePosixPath(rel).is_relative_to(PurePosixPath(assets_root)):
            if not row['guid']:
                finding('INVALID_META_GUID', rel, 'Meta input has no canonical GUID.', 'STR-03')
            if not reader.path(rel[:-5]).exists():
                finding('ORPHAN_META', rel, 'Meta file has no adjacent asset.', 'STR-03')
        if PurePosixPath(rel).is_relative_to(PurePosixPath(assets_root)) and rel != assets_root and not rel.endswith('.meta'):
            meta = rel+'.meta'
            if meta not in reader.identities:
                finding('MISSING_META', rel, 'Inspected asset has no inspected adjacent meta file.', 'STR-03')


def _assembly_findings(reader, finding, namespace):
    assemblies, by_guid = {}, {}
    for rel in sorted(reader.data):
        if not rel.endswith('.asmdef'):
            continue
        data = strict_json(reader.read(rel, json_file=True), rel)
        if (not isinstance(data, dict) or not isinstance(data.get('name'), str) or not data['name'] or len(data['name']) > 256
                or not isinstance(data.get('references', []), list) or len(data.get('references', [])) > 1000 or not all(isinstance(x, str) and 0 < len(x) <= 256 for x in data.get('references', []))
                or not isinstance(data.get('includePlatforms', []), list) or not all(isinstance(x, str) for x in data.get('includePlatforms', []))):
            finding('INVALID_ASSEMBLY_DEFINITION', rel, 'Assembly name, references or platforms have an invalid shape.', 'ARC-02')
            continue
        name = data['name']
        if name in assemblies:
            finding('DUPLICATE_ASSEMBLY', rel, 'Assembly name is not unique: '+name, 'ARC-01')
        assemblies[name] = (rel, data)
        guid = reader.identities.get(rel+'.meta', {}).get('guid')
        if guid:
            by_guid[guid] = name
        if (name == 'Grea.Foundation.Contracts' or any(name == namespace+'.'+role or name.startswith(namespace+'.'+role+'.') for role in ('Domain','Gameplay'))) and data.get('noEngineReferences') is not True:
            finding('ENGINE_DEPENDENT_RULES', rel, 'Pure rule/contract assemblies must declare noEngineReferences.', 'ARC-02')
        if 'Editor' in PurePosixPath(rel).parts and data.get('includePlatforms') != ['Editor']:
            finding('EDITOR_ASSEMBLY_NOT_ISOLATED', rel, 'Editor assembly must be restricted to Editor.', 'ARC-02')
    graph = {name: set() for name in assemblies}
    for name, (rel, data) in assemblies.items():
        for ref in data.get('references', []):
            target = by_guid.get(ref[5:]) if ref.startswith('GUID:') else ref
            if target not in assemblies:
                finding('UNRESOLVED_ASSEMBLY_REFERENCE', rel, 'Reference needs package/Editor resolution: '+ref, 'ARC-02', 'warning')
                continue
            graph[name].add(target)
            target_path, target_data = assemblies[target]
            source_editor = data.get('includePlatforms') == ['Editor']
            source_test = 'Tests' in PurePosixPath(rel).parts
            if not source_editor and not source_test and (target_data.get('includePlatforms') == ['Editor'] or 'Tests' in PurePosixPath(target_path).parts):
                finding('RUNTIME_EDITOR_TEST_REFERENCE', rel, 'Runtime references Editor/test assembly: '+target, 'ARC-02')
            if name.startswith('Grea.') and target.startswith(namespace+'.'):
                finding('FRAMEWORK_PROJECT_REFERENCE', rel, 'Shared framework cannot depend on project assemblies.', 'ARC-01')
            role = name.removeprefix(namespace+'.').split('.')[0]
            target_role = target.removeprefix(namespace+'.').split('.')[0]
            allowed = {'Domain': set(), 'Gameplay': {'Domain'}, 'Presentation': {'Gameplay', 'Domain'},
                       'Services': {'Gameplay', 'Domain'}, 'Diagnostics': {'Gameplay', 'Domain'}}
            if name.startswith(namespace+'.') and target.startswith(namespace+'.') and role in allowed and target_role not in allowed[role]:
                finding('ASSEMBLY_LAYER_VIOLATION', rel, 'Layer dependency is not allowed: '+target, 'ARC-01')
    indegree = {n: 0 for n in graph}
    for deps in graph.values():
        for dep in deps:
            indegree[dep] += 1
    queue = deque(n for n, degree in indegree.items() if degree == 0)
    while queue:
        for dep in graph[queue.popleft()]:
            indegree[dep] -= 1
            if indegree[dep] == 0:
                queue.append(dep)
    if any(indegree.values()):
        finding('ASSEMBLY_CYCLE', '', 'Explicit inspected assembly references contain a cycle.', 'ARC-01')


def validate_project(project_root, profile='grea-project.json', mode='adopt', scope=None, baseline=None,
                     max_files=2000, max_bytes=67108864, cancel=None):
    return _inspect(project_root, profile, mode, scope, baseline, max_files, max_bytes, cancel)[1]


def plan_project(project_root, profile='grea-project.json', mode='adopt', scope=None, baseline=None,
                 expected_plan_id=None, max_files=2000, max_bytes=67108864, cancel=None):
    p, report, reader, at, base = _inspect(project_root, profile, mode, scope, baseline, max_files, max_bytes, cancel)
    items = []
    def item(target, logical, owner, bindings=()):
        path = reader.path(target)
        before = reader.identities.get(target)
        if path.exists() and before is None:
            # Target-specific reads outside selected refactor scope are never implicit.
            return
        if mode == 'new' and not path.exists():
            action = 'create'
        else:
            action = 'preserve' if mode == 'adopt' else 'review'
        items.append({'action': action, 'logicalId': logical, 'target': target,
                      'expectedBeforeHash': before['sha256'] if before else None, 'owner': owner,
                      'preserveGuid': True, 'requiredBindings': list(bindings),
                      'reason': 'Design intent only; this operation does not write, move, delete or overwrite this target.',
                      'validationIds': ['GEN-02', 'GEN-03', 'PFB-04']})
    if mode == 'new' and report['staticStatus'] == 'pass' and p['template'] == REFERENCE['template']:
        recipe = build_recipe(load_profile(reader, profile))
        for name in sorted(recipe):
            item(at(name), 'recipe:'+name, 'package' if name.startswith('Packages/') else 'seed-once')
        for name, path in p['scenes'].items():
            item(at(path), 'scene:'+name, 'generated', ['Editor-generated bindings'])
    elif mode == 'new' and report['staticStatus'] == 'pass':
        item(at('ProjectSettings/ProjectVersion.txt'), 'project:editor', 'generated')
        item(at('Packages/manifest.json'), 'project:packages', 'generated')
        item(at('Assets/Game/Scripts/Bootstrap/Bootstrap.cs'), 'project:bootstrap', 'seed-once')
        for module in p['modules']:
            for layer in sorted(module['layers']):
                item(at(f'Assets/Game/Scripts/{layer}/{module["name"]}/{module["name"]}.cs'), 'module:'+module['name']+':'+layer, 'seed-once')
        for name, path in p['scenes'].items():
            item(at(path), 'scene:'+name, 'generated', ['Bootstrap scope'] if name == 'bootstrap' else ['Content entry'])
    else:
        for row in report['inventory']:
            if any(PurePosixPath(row['path']).is_relative_to(PurePosixPath(at(s))) for s in report['scope']):
                item(row['path'], 'existing:'+hashlib.sha256(row['path'].encode()).hexdigest(), 'human')
    reader.recheck()
    inputs = {'profile': report['profileSha256'], 'snapshot': report['snapshotSha256'], 'scope': report['scope'],
              'mode': mode, 'baseline': base, 'reference': REFERENCE, 'planner': PLANNER_VERSION,
              'implementation': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'contracts': digest(documents())}
    result = {'schemaVersion': 1, 'standardVersion': STANDARD_VERSION, 'plannerVersion': PLANNER_VERSION,
              'mode': mode, 'projectId': p['projectId'], 'profileSha256': report['profileSha256'],
              'snapshotSha256': report['snapshotSha256'], 'inputsSha256': digest(inputs),
              'template': p['template'], 'scope': report['scope'], 'baseline': base, 'items': items,
              'blockers': sorted(set(['USE_GENERATION_PLAN'] + [f['code'] for f in report['findings']])),
              'generationReady': False, 'report': report}
    result['planId'] = digest(result)
    if expected_plan_id is not None and expected_plan_id != result['planId']:
        raise GreaError('STALE_PLAN', 'Current inputs no longer match the supplied plan identity.', details={'current_plan_id': result['planId']})
    Draft202012Validator(PLAN).validate(result)
    return result
