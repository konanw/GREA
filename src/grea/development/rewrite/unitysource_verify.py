"""Prompt and acceptance checks specific to Unity-source rewrite items."""
import json
from collections import defaultdict
from pathlib import Path

from . import assemblies, measure, unitysource, unityspec, workspace
from .plan import SCRIPTS
from .unitysource_index import LIFTED, syntax


def render(item, failures=(), *, merging=False):
    refs = item['read']
    inventory = json.loads(Path(refs[0]).read_text(encoding='utf-8'))
    shell_ids = item['componentShells']
    shells = [inventory['shells'][i] for i in shell_ids]
    lines = [f'# 改写项 {item["id"]}：{item["title"]}', '', '先读 `GreaRewrite/RULES.md`。', '',
             item['goal'], '', '## 可写范围', '']
    scope = item['scope']
    if len(scope) > 100:
        lines += [f'完整清单见 `{Path(refs[0]).parent.parent / "plan.json"}` 中本项的 `scope`（{len(scope)} 条）。', '']
        scope = sorted(set(item['removedPaths']) | {p for p in scope if p.endswith('/')})
    lines += [f'- `{path}`' for path in scope]
    if item['shared']:
        lines += ['', '## 可共享修改的程序集定义', ''] + [f'- `{path}`' for path in item['shared']]
    lines += ['', '## 冻结参照', ''] + [f'- `{path}`' for path in refs]
    related = {r for path in item['sourceFiles'] for r in inventory['files'][path]['references']}
    related.difference_update(item['sourceFiles'])
    if related:
        lines += ['', '类型引用候选的定义文件（按静态名称匹配，完整信息在索引内）', '']
        lines += [f'- `{Path(refs[0]).parent / path}`' for path in sorted(related)[:30]]
    lines += ['', f'## 必须保留的组件外壳（{len(shells)}）', '']
    if item['phase'] == 'removal':
        lines += ['逐一核对索引中 `shells` 的保留契约。本项再次检查涉及的外壳与原生启动接线。']
    else:
        for shell in shells:
            fields = '、'.join(f'`{f["declaringType"]}.{f["name"]}: {f["type"]}`' for f in shell['fields']) or '无'
            lines.append(f'- `{shell["type"]}`（`{shell["path"]}`，GUID `{shell["guid"] or "无元数据"}`）。'
                         f'字段 {fields}。')
    if item['removedPaths']:
        lines += ['', '## 本项必须删除的原文件', ''] + [f'- `{path}`' for path in item['removedPaths']]
    if failures:
        lines += ['', '## 待修正的检查结果', ''] + [f'- {reason}' for reason in failures]
    if merging:
        lines += ['', '处理集成副本中的冲突与检查结果，保持本项范围与已合并结果。']
    else:
        lines += ['', '写 `GreaRewrite/REPORT.md`，运行 `python3 GreaRewrite/self_check.py` 并修正失败项。']
    return '\n'.join(lines) + '\n'


def _shell_failures(work, shells, rows, changes, defines):
    touched = {path for r in changes for path in (r['path'], r['before']) if path}
    touched_scripts = {p.removesuffix('.meta') for p in touched if p.endswith(('.cs', '.cs.meta'))}
    live = {p for p in touched_scripts if (work / p).is_file()}
    live_guids = {p: measure.guid(measure.read(work, p + '.meta')) for p in live}
    touched_guids = {guid for guid in live_guids.values() if guid}
    for path in touched_scripts - rows.keys():
        if guid := measure.guid(measure.at_base(work, path + '.meta')):
            touched_guids.add(guid)
    affected = []
    for shell in shells:
        original = set(shell['declarations']) | {b['path'] for b in shell['baseDeclarations']}
        if original & touched_scripts or any(rows[p]['guid'] in touched_guids for p in original):
            affected.append((shell, original))
    if not affected:
        return []
    missing = set()
    for _, original in affected:
        live.update(p for p in original if (work / p).is_file())
        missing.update(rows[p]['guid'] for p in original if not (work / p).is_file() and rows[p]['guid'])
    if missing - touched_guids:
        # An earlier item moved a different partial/base declaration. Look up its unchanged GUID in HEAD,
        # relative to this clone, before checking the complete serialization contract.
        pattern = '^guid: *(' + '|'.join(sorted(missing - touched_guids)) + ')'
        matches = workspace.git(work, '-c', 'core.quotePath=false', 'grep', '-E', '-l', pattern,
                                'HEAD', '--', '*.cs.meta', check=False).stdout
        live.update(p.removeprefix('HEAD:').removesuffix('.meta') for p in matches.splitlines())
    live = {p for p in live if (work / p).is_file()}
    parsed = {Path(row['path']).relative_to(work).as_posix(): row['types']
              for row in syntax(sorted(work / p for p in live), defines)}
    by_type, by_guid = defaultdict(list), defaultdict(list)
    for path, decls in parsed.items():
        guid = measure.guid(measure.read(work, path + '.meta'))
        if guid:
            by_guid[guid].append(path)
        for decl in decls:
            by_type[decl['fullName']].append((path, guid, decl))
    found = []
    for shell, original in affected:
        path, name, guid = shell['path'], shell['type'], shell['guid']
        entry = by_guid.get(guid, []) if guid else [path]
        if len(entry) != 1 or not any(d['fullName'] == name and d['kind'] == 'class'
                                     for d in parsed.get(entry[0], [])):
            found.append(f'组件外壳丢失或类型/GUID 改变：{name}（{path}，{guid}）')
            continue
        owner_paths, owner_guids = defaultdict(set), defaultdict(set)
        for p in original:
            for d in rows[p]['types']:
                owner_paths[d['fullName']].add(p)
                if rows[p]['guid']:
                    owner_guids[d['fullName']].add(rows[p]['guid'])
        available = defaultdict(set)
        for owner in {name} | {f['declaringType'] for f in shell['fields']}:
            for p, matched_guid, decl in by_type[owner]:
                if p not in owner_paths[owner] and matched_guid not in owner_guids[owner]:
                    continue
                available[owner].update((f['name'], f['type'], f['managedReference']) for f in decl['fields'])
        for field in shell['fields']:
            owner = field['declaringType']
            if (field['name'], field['type'], field['managedReference']) not in available[owner]:
                found.append(f'序列化字段丢失或类型/模式改变：{owner}.{field["name"]}（{field["path"]}）')
        original_bases = {b.rsplit('.', 1)[-1] for p in shell['declarations'] for d in rows[p]['types']
                          if d['fullName'] == name for b in d['bases']}
        current_bases = {b.rsplit('.', 1)[-1] for p, matched_guid, d in by_type[name]
                         if p in original or matched_guid in owner_guids[name] for b in d['bases']}
        if shell['kind'] in ('MonoBehaviour', 'ScriptableObject') and original_bases and not original_bases & current_bases:
            found.append(f'组件外壳的继承契约改变：{name}（{path}）')
    return list(dict.fromkeys(found))


def problems(work, item, run, *, merging=False):
    work = Path(work).resolve()
    inventory_path = Path(run.plan['sourceIndex'])
    inventory = json.loads(inventory_path.read_text(encoding='utf-8'))
    changes = measure.changes(work)
    found = _shell_failures(work, inventory['shells'], inventory['files'], changes, run.plan['compile']['defines'])
    if merging:
        outside, protected = unityspec.scope_problems(item, changes)
        if protected:
            found.append('集成修改了保护目录：' + '、'.join(protected[:10]))
        if outside:
            found.append('集成修改了项范围之外的文件：' + '、'.join(outside[:10]))
        found.extend(measure.meta_problems(work, changes))
    kept = {p for u in inventory['groups'] if u['phase'] == 'keep' for p in u['files']}
    for row in changes:
        for path in (row['path'], row['before']):
            if path and path.removesuffix('.meta') in kept:
                found.append(f'修改了规格标记为保留的源文件：{path}')
    removed = [p for p in item.get('removedPaths', []) if (work / p).exists() or (work / (p + '.meta')).exists()]
    if removed:
        found.append('仍有明确要求删除的旧脚本或元数据：' + '、'.join(removed[:10]))
    # Earlier source files remain as dependencies. Check this item's sources and changed scripts.
    candidates = {p for p in item['sourceFiles'] if (work / p).is_file()}
    candidates.update(r['path'] for r in changes if r['path'].endswith('.cs') and r['status'] != 'D')
    if item['phase'] == 'removal':
        originals = [p for u in inventory['groups'] if u['phase'] != 'keep' for p in u['files']
                     if (work / p).is_file()]
        if originals:
            found.append(f'仍有 {len(originals)} 个已纳入重写的脚本留在原目录：' + '、'.join(originals[:10]))
        candidates.update(path.relative_to(work).as_posix() for layer in unitysource.LAYERS
                          for path in (work / SCRIPTS / layer).rglob('*.cs'))
    lifted = [p for p in sorted(candidates) if LIFTED.search(measure.read(work, p) or '')]
    if lifted:
        found.append(f'仍有 {len(lifted)} 个文件含机器提升写法：' + '、'.join(lifted[:10]))
    layer_names = {f'Grea.{layer}' for layer in unitysource.LAYERS}
    original_names = {a['name'] for a in inventory['assemblies'] if a['asmdefs']} - layer_names
    definitions = [(a['name'], p) for a in inventory['assemblies'] for p in a['asmdefs']]
    definitions += [(f'Grea.{layer}', p) for layer, p in unitysource.layer_paths().items()]
    by_guid = {guid: name for name, path in definitions if (guid := measure.guid(measure.read(work, path + '.meta')))}
    for layer, rel in unitysource.layer_paths().items():
        path = work / rel
        data = assemblies._json(path) or {}
        if data.get('name') != f'Grea.{layer}' or not measure.guid(measure.read(work, rel + '.meta')):
            found.append(f'目标层程序集定义或 GUID 缺失：{rel}')
            continue
        refs = {by_guid.get(ref[5:], ref) if ref.startswith('GUID:') else ref
                for ref in data.get('references') or []}
        allowed = {f'Grea.{name}' for name in unitysource.LAYERS[layer]}
        if layer in ('Domain', 'Gameplay') and not data.get('noEngineReferences'):
            found.append(f'{layer} 必须设置 noEngineReferences')
        forbidden = refs & (original_names | (layer_names - allowed))
        if forbidden:
            found.append(f'{layer} 包含不允许的项目程序集依赖：' + '、'.join(sorted(forbidden)))
    return found
