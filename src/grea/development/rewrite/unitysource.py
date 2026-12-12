"""Plan the first direct-takeover rewrite of an assembly-organized Unity source tree."""
import hashlib
import json
import os
import re
import shutil
import time
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from grea.kernel.errors import fail

from . import diagnostics, lifecycle, plan, unitysource_index as source_index, workspace

PROFILE = 'unity-source'
LAYERS = {
    'Domain': (), 'Gameplay': ('Domain',), 'Presentation': ('Domain', 'Gameplay'),
    'Services': ('Domain', 'Gameplay'), 'Bootstrap': ('Domain', 'Gameplay', 'Presentation', 'Services'),
}
PHASES = ('foundation', *plan.PHASES)
LETTERS = dict(zip(PHASES, 'BSCFDR'))
ROLE = re.compile(r'(?:DataMgr|Manager|Mgr|System|Sys|Service|Controller|Presenter|Window|Panel|View|UI)(?=$|[A-Z_0-9])')
FEATURE_ROLE = re.compile(r'(?:DataMgr|System|Sys|Controller|Presenter|Window|Panel|UI)(?=$|[A-Z_0-9])')
CORE = re.compile(r'^(?:Audio|Clock|Config|Event|Input|Localization|Log|Network|Resource|Save|Storage|Time)(?:Service|Provider|Manager|Mgr|System|Sys)$')
GROUP_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,59}')
MARK = 'source-index.json'
RECOVERY_HELPERS = {'GreaGap', 'GreaGapException', 'GreaWasmFloat32', 'GreaInstanceField'}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline="\n")


def root_paths(project, paths):
    roots = paths or (['Assets/Game/Scripts'] if (project / 'Assets/Game/Scripts').is_dir() else ['Assets'])
    result = []
    for path in roots:
        rel = PurePosixPath(path)
        if not rel.parts or rel.parts[0] != 'Assets' or '..' in rel.parts or not (project / rel).is_dir():
            fail('REWRITE_UNITY_SOURCE_ROOT', path, 'Source root must be an existing project-relative Assets folder')
        if (project / rel).resolve() != project / rel:
            fail('REWRITE_UNITY_SOURCE_ROOT', path, 'Source root must not point through a symbolic link')
        result.append(rel.as_posix() + '/')
    return sorted(set(result))


def read_overrides(features, spec):
    if features and spec:
        fail('REWRITE_UNITY_SOURCE_SPEC', str(spec), 'Choose --features or --spec')
    if not (features or spec):
        return {}, [], []
    try:
        data = json.loads(Path(features or spec).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        fail('REWRITE_UNITY_SOURCE_SPEC', str(features or spec), str(error))
    if isinstance(data, dict) and features:
        data = dict(schemaVersion=1, groups={name: dict(phase='feature', members=members)
                                              for name, members in data.items()})
    if (not isinstance(data, dict) or data.get('schemaVersion') != 1 or
            data.keys() - {'schemaVersion', 'groups', 'keep', 'remove'}):
        fail('REWRITE_UNITY_SOURCE_SPEC', str(spec), 'Expected schemaVersion 1 with groups, keep and/or remove')
    groups, keep, remove = (data.get(k, default) for k, default in [('groups', {}), ('keep', []), ('remove', [])])
    if not isinstance(groups, dict):
        fail('REWRITE_UNITY_SOURCE_SPEC', str(spec), 'groups must be a JSON object')
    for name, group in groups.items():
        if (not GROUP_NAME.fullmatch(name) or not isinstance(group, dict) or
                group.keys() != {'phase', 'members'} or group['phase'] not in plan.PHASES[:-1]):
            fail('REWRITE_UNITY_SOURCE_SPEC', name, 'Group needs a safe name, phase (service/core/feature/record) and members')
    for members in [keep, remove, *(g['members'] for g in groups.values())]:
        if not isinstance(members, list) or any(not isinstance(s, str) or not s.strip() for s in members):
            fail('REWRITE_UNITY_SOURCE_SPEC', str(features or spec), 'Selectors must be arrays of nonempty strings')
    if any(not g['members'] for g in groups.values()):
        fail('REWRITE_UNITY_SOURCE_SPEC', str(features or spec), 'Groups must have members')
    return groups, keep, remove


def units(rows):
    """Files are indivisible. All source parts of a partial type also stay in one item."""
    groups = plan.Groups(rows)
    partials = defaultdict(list)
    for path, row in rows.items():
        for decl in row['types']:
            if decl['partial']:
                partials[source_index.type_key(row, decl)].append(path)
    for paths in partials.values():
        groups.join(paths)
    return [dict(path=paths[0], files=paths, lines=sum(rows[p]['lines'] for p in paths)) for paths in groups.sets()]


def select_overrides(rows, owners, overrides):
    names, sections = defaultdict(set), defaultdict(set)
    for path, row in rows.items():
        names[path].add(owners[path])
        sections['assembly:' + row['assembly']].add(owners[path])
        for parent in PurePosixPath(path).parents:
            sections[parent.as_posix() + '/'].add(owners[path])
        for decl in row['types']:
            for key in (decl['name'], decl['fullName'], row['assembly'] + '::' + decl['fullName']):
                names[key].add(owners[path])
    groups, keep, remove = overrides
    assigned = {}
    for phase, name, members in [('keep', 'Keep', keep), ('removal', 'Removal', remove), *(
            (g['phase'], name, g['members']) for name, g in groups.items())]:
        for selector in members:
            found = sections.get(selector) if phase in ('keep', 'removal') and selector in sections else names.get(selector)
            if not found or (phase not in ('keep', 'removal') and len(found) != 1):
                fail('REWRITE_UNITY_SOURCE_SELECTOR', selector, 'Selector must resolve to exactly one source file or partial type')
            if selector not in sections and len(found) != 1:
                fail('REWRITE_UNITY_SOURCE_SELECTOR', selector, 'Ambiguous type; use assembly::full.type or a source path')
            for unit in found:
                rule = phase, name, 'override'
                if unit in assigned and assigned[unit] != rule:
                    fail('REWRITE_UNITY_SOURCE_SELECTOR', selector, 'Source file or partial type is selected by conflicting overrides')
                assigned[unit] = rule
    return assigned


def family(row):
    primary = next((t for t in row['types'] if not t['nested'] and t['name'] == Path(row['path']).stem), None)
    name = (primary or {}).get('name', Path(row['path']).stem)
    feature = name[2:] if re.match(r'^UI[A-Z][a-z]', name) else name
    match = ROLE.search(feature)
    stem = feature[:match.start()] if match and match.start() else ''
    namespace = (primary or {}).get('ns', '').split('.')
    if stem:
        return stem, name
    if len(namespace) > 2 and namespace[-1] and namespace[-1] not in ('Runtime', 'Generated', 'Common'):
        return namespace[-1], name
    return plan.prefix(feature), name


def recovery_helper(unit, rows):
    types = [d for path in unit['files'] for d in rows[path]['types'] if not d['nested']]
    return bool(types) and all(d['name'] in RECOVERY_HELPERS and
                               (d['ns'] == 'Grea.Recovery' or d['ns'].startswith('Grea.Recovery.')) for d in types)


def classify(rows, shells, all_units, roots, overrides, common_prefabs):
    owned = {p: u['path'] for u in all_units for p in u['files']}
    assigned = select_overrides(rows, owned, overrides)
    shell_paths = {p for shell in shells for p in shell['declarations']}
    preserved = shell_paths | {b['path'] for shell in shells for b in shell['baseDeclarations']}
    shell_usage = defaultdict(set)
    for shell in shells:
        for path in shell['declarations']:
            shell_usage[owned[path]].update(a for a in shell['assets'] if a.endswith('.prefab'))
    planned = [u for u in all_units if u['path'] in assigned or any(p.startswith(tuple(roots)) for p in u['files'])]
    feature_families = {family(rows[p])[0].casefold() for u in planned for p in u['files'] if p in shell_paths}
    callers = defaultdict(set)
    for unit in planned:
        key, _ = family(rows[unit['path']])
        if key.casefold() in feature_families:
            for path in unit['files']:
                for target in rows[path]['references']:
                    if owned[target] != unit['path']:
                        callers[owned[target]].add(key.casefold())

    for unit in planned:
        path = unit['path']
        key, name = family(rows[path])
        bound = bool(shell_paths.intersection(unit['files']))
        if path in assigned:
            phase, group, reason = assigned[path]
        elif not preserved.intersection(unit['files']) and recovery_helper(unit, rows):
            phase, group, reason = 'removal', 'RecoveryHelpers', 'recoveryHelper'
        elif CORE.fullmatch(name):
            phase, group, reason = 'service', key, 'serviceName'
        elif len(shell_usage[path]) >= common_prefabs or (not bound and len(callers[path]) >= 2 and
                                                         name.endswith(('Helper', 'Utility', 'Utils', 'Provider'))):
            phase, group, reason = 'core', key, 'sharedUsage'
        elif bound or FEATURE_ROLE.search(name) or (ROLE.search(name) and key.casefold() in feature_families):
            phase, group, reason = 'feature', key, 'componentOrFamily'
        else:
            phase, group, reason = 'record', key, 'namespaceOrPrefix'
        if phase == 'removal' and preserved.intersection(unit['files']):
            fail('REWRITE_UNITY_SOURCE_REMOVE', path, 'Removal selects a component shell or a retained base declaration')
        unit.update(phase=phase, group=group, reason=reason, assembly=rows[path]['assembly'])
    return planned


def batches(planned, config, phase):
    groups = defaultdict(list)
    for unit in planned:
        if unit['phase'] == phase:
            assembly = '' if unit['reason'] == 'override' else unit['assembly']
            groups[assembly, unit['group'].casefold(), unit['reason'] == 'override'].append(unit)
    pending = defaultdict(list)
    for (assembly, _, explicit), members in sorted(groups.items()):
        for chunk in plan.record_items(members, config['maxItemLines']):
            size = sum(u['lines'] for u in chunk)
            if explicit or size >= config['minItemLines']:
                yield chunk
            else:
                pending[assembly].append((chunk, size))
    for groups in pending.values():
        items = [dict(lines=size, chunk=chunk) for chunk, size in groups]
        for packed in plan.record_items(items, config['maxItemLines']):
            yield [u for item in packed for u in item['chunk']]


def layer_paths():
    return {name: f'{plan.SCRIPTS}{name}/Grea.{name}.asmdef' for name in LAYERS}


def folder_name(group):
    clean = re.sub(r'[^a-zA-Z0-9_]', '', group).strip('_')[:60]
    return clean if clean and clean[0].isalpha() else 'Module' + clean


def make_items(planned, shells, rows, config, references, asmdefs):
    shell_by_file = defaultdict(list)
    for i, shell in enumerate(shells):
        for path in set(shell['declarations']) | {f['path'] for f in shell['fields']} | {
                b['path'] for b in shell['baseDeclarations']}:
            shell_by_file[path].append(i)
    by_phase = {phase: list(batches(planned, config, phase)) for phase in plan.PHASES[:-1]}
    by_phase['foundation'] = [[]]
    by_phase['removal'] = [[u for u in planned if u['phase'] == 'removal']]
    active = [p for u in planned if u['phase'] != 'keep' for p in u['files']]
    common = layer_paths()
    items = []
    for phase in PHASES:
        for i, members in enumerate(by_phase[phase], 1):
            foundation = phase == 'foundation'
            group = 'Foundation' if foundation else 'Removal' if phase == 'removal' else folder_name(members[0]['group'])
            item_id = f'{LETTERS[phase]}{i:03d}-{group}'
            paths = sorted(p for u in members for p in u['files'])
            lines = sum(u['lines'] for u in members)
            relevant = active if phase == 'removal' else paths
            shell_ids = sorted({s for path in relevant for s in shell_by_file[path]})
            own_asmdefs = sorted({path for p in paths for path in asmdefs.get(rows[p]['assembly'], ())})
            layer_folders = [f'{plan.SCRIPTS}{layer}/{group}/{LETTERS[phase]}{i:03d}/' for layer in LAYERS
                             if layer != 'Bootstrap' or phase == 'service']
            scope = paths + layer_folders
            if foundation:
                scope = list(common.values()) + [f'{plan.SCRIPTS}{layer}/Core/' for layer in LAYERS]
            if phase == 'removal':
                scope = sorted(set(active)) + [f'{plan.SCRIPTS}{layer}/' for layer in LAYERS]
                own_asmdefs = sorted({path for p in active for path in asmdefs.get(rows[p]['assembly'], ())})
            shared = [] if foundation else sorted(set(own_asmdefs) | set(common.values()))
            items.append(dict(id=item_id, title=group, phase=phase, kind='service' if foundation else phase, gate='scoped',
                              lines=lines, sourceFiles=paths, scope=scope, shared=shared,
                              strictScope=True,
                              read=[str(references / MARK)] + [str(references / p) for p in paths],
                              componentShells=shell_ids, foundation=foundation,
                              removedPaths=paths if phase == 'removal' else [],
                              groups=sorted({m['group'] for m in members}),
                              goal=goal(phase, foundation),
                              timeoutMinutes=max(config['timeoutMinutes'], int(30 + lines * 0.015))))
    return items


def goal(phase, foundation):
    if foundation:
        return ('审查预置的 Domain、Gameplay、Presentation、Services、Bootstrap 程序集边界。'
                '按参照证据建立共用端口和组合根，标明各 Core 服务的实现归属。')
    return {
        'service': '建立原生 Core 服务，保持原存档、协议和时序契约，由 Bootstrap 装配。',
        'core': '先实现被多个功能复用的共用入口。向功能项提供有类型、无恢复辅助依赖的接口。',
        'feature': '从参照 C# 重建完整功能。Unity 生命周期和序列化由原身份的组件外壳承接。',
        'record': '整理普通类、数据、配置和协议。按实际消费边界迁移，保持外部格式与仍在使用的调用签名。',
        'removal': '收口分层与原生启动接线，删除本项明确列出的旧文件和已证实无引用的接替残留。'
                   '查明每个剩余恢复缺口的去向，保留组件外壳及资产绑定。',
    }[phase]


def prepare_references(project, base, refs, managed_extra, references):
    refs.mkdir()
    for dll in [*managed_extra, *workspace.project_references(project, base), *map(Path, references)]:
        target = refs / dll.name
        if not target.exists():
            shutil.copy2(dll, target)
    return sorted(str(path) for path in refs.glob('*.dll'))


def cached_compile_context(project, managed, packages, assembly_names):
    """Use one cached Player response set for references omitted from asmdef source tables.

    Only use package names that can be resolved to a copied DLL and framework paths inside the selected Unity.
    The planned source list and project-to-project dependencies still come from current asmdef/asmref files.
    """
    cache = project / 'Library/Bee/artifacts'
    package_names = {p.stem for p in packages}
    candidates = []
    for folder in sorted(cache.glob('*.dag')):
        rsp = [folder / (name + '.rsp') for name in sorted(assembly_names)]
        rsp = [p for p in rsp if p.is_file()]
        if rsp:
            candidates.append((len(rsp), max(p.stat().st_mtime_ns for p in rsp), folder, rsp))
    framework_root = managed.parent.parent / 'UnityReferenceAssemblies'
    for _, _, folder, response_files in sorted(candidates, reverse=True):
        hints, frameworks = {}, []
        for path in response_files:
            text = path.read_text(encoding='utf-8-sig')
            if re.search(r'^-define:UNITY_EDITOR(?:\s|$)', text, re.M):
                break
            refs = [Path(match.strip('"')) for match in re.findall(r'^-r:(.+)$', text, re.M)]
            packages = sorted({p.name.removesuffix('.ref.dll') for p in refs
                               if p.parent.name == folder.name and p.name.endswith('.ref.dll')} & package_names)
            if packages:
                hints[path.stem] = packages
            framework = sorted(str(p) for p in refs if p.is_absolute() and
                               p.resolve().is_relative_to(framework_root) and p.is_file())
            if framework:
                frameworks.append(framework)
        else:
            config = dict(assemblyReferenceHints=hints, cachedResponseSet=folder.name)
            if len(frameworks) == len(response_files) and all(row == frameworks[0] for row in frameworks):
                config['frameworkReferences'] = frameworks[0]
            return config
    return {}


def create(project, output, *, unity_editor, references=(), features=None, spec=None, settings=None, roots=(), defines=()):
    started = time.monotonic()
    project, output = Path(project).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(project):
        fail('REWRITE_OUTPUT_EXISTS', str(output), 'Choose a new run directory outside the project')
    roots = root_paths(project, roots)
    overrides = read_overrides(features, spec)
    config = dict(plan.DEFAULTS, **{k: v for k, v in (settings or {}).items() if v is not None})
    if (not 0 <= config['minItemLines'] <= config['maxItemLines'] or config['maxItemLines'] <= 0 or
            config['commonPrefabs'] <= 0 or config['jobs'] <= 0 or (config['compileSlots'] or 1) <= 0):
        fail('REWRITE_UNITY_SOURCE_SETTINGS', str(output), 'Invalid item size, job, compile slot or prefab threshold')
    config.update(profile=PROFILE, compileSlots=config['compileSlots'] or max(2, (os.cpu_count() or 8) // 4))
    if not unity_editor:
        fail('REWRITE_COMPILER', str(project), 'Unity source planning requires --unity-editor for the scoped gate')
    managed, extra = workspace.unity_managed(unity_editor)
    for path in map(Path, references):
        if not path.is_file() or path.suffix.lower() != '.dll':
            fail('REWRITE_REFERENCE_MISSING', str(path), 'Expected a reference DLL')
    if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name) for name in defines):
        fail('REWRITE_UNITY_SOURCE_SETTINGS', str(output), 'Defines must be C# preprocessor identifiers')
    for path in layer_paths().values():
        folder = (project / path).parent
        if folder.is_dir() and any(f.suffix in ('.asmdef', '.asmref') for f in folder.iterdir()):
            fail('REWRITE_UNITY_SOURCE_LAYER', str(folder), 'Target layer already has an assembly definition or reference')

    base = output / 'base'
    copied = workspace.snapshot(project, base, link_analysis=False)
    snapshotted = time.monotonic()
    asmdefs = defaultdict(list)
    for asmdef in sorted((base / 'Assets').rglob('*.asmdef')):
        name = json.loads(asmdef.read_text(encoding='utf-8-sig')).get('name')
        asmdefs[name].append(asmdef.relative_to(base).as_posix())
    slots = output / 'compile-slots'
    slots.mkdir()
    for i in range(config['compileSlots']):
        (slots / f'slot-{i}').touch()
    compile_config = dict(unityManaged=str(managed), defines=sorted(set(defines)), langVersion='9.0',
                          assemblyBoundaries=True, slots=dict(dir=str(slots), count=config['compileSlots']),
                          references=prepare_references(project, base, output / 'refs', extra, references))
    packages = [p for p in (project / 'Library/ScriptAssemblies').glob('*.dll') if p.stem not in asmdefs]
    compile_config.update(cached_compile_context(project, managed, packages, set(asmdefs) | {'Assembly-CSharp'}))
    workspace.install_tools(base, compile_config)
    shutil.copy2(workspace.asset('unity-source-rules.md'), base / 'GreaRewrite' / 'RULES.md')
    ok, log = lifecycle.compile_workspace(base, projects_only=True)
    if not ok:
        fail('REWRITE_UNITY_SOURCE_COMPILE_FAILED', str(base), log[-4000:])
    projects = lifecycle.projects(base)
    rows, shells, usage = source_index.index(project, base, projects, compile_config['defines'])
    indexed = time.monotonic()
    planned = classify(rows, shells, units(rows), roots, overrides, config['commonPrefabs'])
    if not any(u['phase'] != 'keep' for u in planned):
        fail('REWRITE_UNITY_SOURCE_EMPTY', str(project), 'No runtime source files selected for rewrite')
    source_refs = output / 'source-reference'
    source_refs.mkdir()
    for path in rows:
        for suffix in ('', '.meta'):
            original = base / (path + suffix)
            if original.is_file():
                target = source_refs / (path + suffix)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, target)
                target.chmod(0o444)
    for rel in sorted(p for paths in asmdefs.values() for p in paths):
        for original in (base / rel, base / (rel + '.meta')):
            if original.is_file():
                target = source_refs / original.relative_to(base)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, target)
                target.chmod(0o444)
    inventory = dict(files=rows, shells=shells, groups=planned, assetScan=usage,
                     assemblies=[dict(name=p['name'], asmdefs=asmdefs[p['name']], references=p['projects'])
                                 for p in projects])
    write_json(source_refs / MARK, inventory)
    (source_refs / MARK).chmod(0o444)
    plan_items = make_items(planned, shells, rows, config, source_refs, asmdefs)
    commit = workspace.baseline(base, 'GREA Unity source rewrite baseline')
    workspace.clone(base, output / 'integration')
    selected = {p for unit in planned if unit['phase'] != 'keep' for p in unit['files']}
    totals = dict(files=len(selected), lines=sum(rows[p]['lines'] for p in selected),
                  indexedFiles=len(rows), indexedLines=sum(r['lines'] for r in rows.values()),
                  components=len(shells), assetBoundComponents=sum(bool(s['assets']) for s in shells),
                  keptFiles=sum(len(u['files']) for u in planned if u['phase'] == 'keep'),
                  items={p: sum(i['phase'] == p for i in plan_items) for p in PHASES})
    prepared = time.monotonic()
    cache = output / 'diagnostics'
    cache.mkdir()
    baseline = diagnostics.collect(base, report_path=cache / f'{commit}.full.json', counts=True)
    diagnostics.remember(cache, commit, baseline)
    measured = time.monotonic()
    saved = dict(schemaVersion=1, contract='grea-rewrite-plan/1', createdAtUnix=time.time(), project=str(project),
                 baseCommit=commit, settings=config, compile=compile_config, snapshot=copied, totals=totals,
                 sourceRoots=roots, sourceIndex=str(source_refs / MARK), baselineErrors=baseline['errors'],
                 timingsSeconds=dict(snapshot=round(snapshotted - started, 3),
                                     inputIndex=round(indexed - snapshotted, 3),
                                     planAndReferences=round(prepared - indexed, 3),
                                     scopedBaseline=round(measured - prepared, 3)),
                 phases=list(PHASES), items=plan_items)
    write_json(output / 'state.json', dict(schemaVersion=1, phaseBases={}, merged=[],
                                          items={i['id']: dict(status='pending', attempts=0) for i in plan_items}))
    write_json(output / 'plan.json', saved)
    return dict(status='ok', run=str(output), report=str(output / 'plan.json'), baseCommit=commit,
                baselineErrors=baseline['errors'], totals=totals)


def seed(work, item):
    """The first item adds layer definitions as ordinary changes, so apply also delivers them."""
    if not item.get('foundation'):
        return
    for name, rel in layer_paths().items():
        path = Path(work) / rel
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, dict(name=f'Grea.{name}', rootNamespace=f'Grea.{name}',
                                  references=[f'Grea.{layer}' for layer in LAYERS[name]],
                                  noEngineReferences=name in ('Domain', 'Gameplay')))
        meta = work / (rel + '.meta')
        if not meta.exists():
            guid = hashlib.md5(('grea-rewrite-assembly:' + rel).encode('utf-8')).hexdigest()
            meta.write_text(f'fileFormatVersion: 2\nguid: {guid}\nAssemblyDefinitionImporter:\n'
                            '  externalObjects: {}\n', encoding='utf-8', newline="\n")
