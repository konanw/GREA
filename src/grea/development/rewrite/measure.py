"""Measure one rewrite workspace against its base commit and decide which acceptance checks fail."""
import re
from pathlib import Path

from . import workspace

DYNAMIC = re.compile(r'SourceServices\.Current\.|(?<![\w.])(?:S|Nodes)\.(?=[A-Z])')
FIELD = re.compile(r'^\s*(?:\[[^\]]*\]\s*)*public\s+(?!static|const|override|void|class|sealed|abstract|readonly struct|event)'
                   r'([\w.<>\[\],]+)\s+\w+\s*(?:=[^;]*)?;', re.M)
MARKERS = re.compile(r'^(<{7}|>{7}) ', re.M)
GLUE = ('NativeMethodForwards.cs', 'NativeFieldOwners.cs')
SCRIPTS = 'Assets/Game/Scripts/'
COMPONENTS = SCRIPTS + 'Presentation/Components/'
RECORDS = COMPONENTS + 'Records/'


def boundary(path):
    return 'LegacyBoundary' in Path(path).name


def stats(text):
    fields = FIELD.findall(text)
    return dict(dynamic=len(DYNAMIC.findall(text)), fields=len(fields), objectFields=sum(1 for f in fields if f == 'object'))


def changes(work):
    with workspace.scratch_index(work) as env:
        workspace.git(work, 'add', '-A', env=env)
        listed = workspace.git(work, 'diff', '--cached', '--name-status', '-M', 'HEAD', env=env).stdout
    rows = []
    for line in listed.splitlines():
        parts = line.split('\t')
        if any(p.startswith('GreaRewrite/') for p in parts[1:]):
            continue
        rows.append(dict(status=parts[0][0], path=parts[-1], before=parts[1] if len(parts) > 2 else None))
    return rows


def guid(text):
    match = re.search(r'^guid:\s*([0-9a-f]{32})', text or '', re.M)
    return match.group(1) if match else None


def at_base(work, path):
    result = workspace.git(work, 'show', 'HEAD:' + path, check=False)
    return result.stdout if result.returncode == 0 else None


def read(work, path):
    file = Path(work) / path
    return file.read_text(encoding='utf-8', errors='replace') if file.is_file() else None


def scope(item):
    """Folders an item may write. Gameplay/Core and Domain/Core belong to the service item alone."""
    folders = []
    for feature in item['features']:
        for layer in ('Domain', 'Gameplay', 'Presentation'):
            folders.append(f'{SCRIPTS}{layer}/{feature["name"]}/')
    return folders


def placement(work, item, changed, failures):
    """Component classes move with their .meta to Presentation/<feature>/; plain records stay where they are
    (the legacy prototypes forward to them) and become entries into the typed code. Returns (placed, kept)."""
    placed, kept = [], []
    for feature in item['features']:
        target = f'{SCRIPTS}Presentation/{feature["name"]}/'
        for cls in feature['classes']:
            name = Path(cls['path']).name
            if item['kind'] == 'record':
                where = cls['path'] if (work / cls['path']).is_file() else None
                missing = f'普通类 {cls["className"]} 的入口文件 {cls["path"]} 必须保留在原位置。'
            else:
                hits = [r['path'] for r in changed if Path(r['path']).name == name and r['path'].startswith(target)]
                where = hits[0] if hits else (target + name if (work / target / name).is_file() else None)
                missing = f'组件 {cls["className"]} 没有连同 .meta 移到 {target}。'
            if not where:
                failures.append(missing)
                continue
            placed.append(cls['className'])
            if guid(read(work, where + '.meta')) and guid(read(work, where + '.meta')) == guid(at_base(work, cls['path'] + '.meta')):
                kept.append(cls['className'])
            else:
                failures.append(f'{cls["className"]} 的 .meta guid 与改写前不同或缺失。')
    return placed, kept


CONTEXT_FREE = re.compile(r'\.ConfigureAwait\(\s*false\s*\)')


def off_main_thread(texts):
    """Changed game code that lets an await resume off Unity's main thread, where the source runtime's job
    queue and Unity objects are not safe. The networking runtime is the one place that does it on purpose."""
    return sorted(p for p, t in texts.items() if p.endswith('.cs') and t and '/Services/Networking/' not in p
                  and CONTEXT_FREE.search(t))


META_GUID = re.compile(r'^guid: ([0-9a-f]{32})[ \t]*$', re.M)


def assembly_folder_problems(work):
    """Folders holding more than one assembly definition or reference: Unity refuses to compile the project
    ("contains multiple assembly definition files"), which a per-assembly compile gate cannot see. Two items that
    each add a test assembly to the same folder only collide once both are merged."""
    folders = {}
    assets = Path(work) / 'Assets'
    if not assets.is_dir():
        return []
    for pattern in ('*.asmdef', '*.asmref'):
        for path in assets.rglob(pattern):
            folders.setdefault(path.parent.relative_to(work).as_posix(), []).append(path.name)
    crowded = sorted((folder, names) for folder, names in folders.items() if len(names) > 1)
    return [f'目录 {folder} 中有多个程序集定义（{"、".join(sorted(names))}）：Unity 要求每个目录最多一个 .asmdef 或 .asmref，'
            '把多出的程序集连同其源文件移到各自的子目录。' for folder, names in crowded[:10]]


def meta_problems(work, rows):
    """Added or changed .meta files Unity would reject: Unity ignores an asset whose .meta has no valid
    32-digit guid line, and keeps only one of two assets sharing a guid, so the script silently vanishes."""
    work = Path(work)
    metas = [r['path'] for r in rows if r['status'] != 'D' and r['path'].endswith('.meta')]
    if not metas:
        return []
    invalid, owners = [], {}
    for path in metas:
        text = read(work, path) or ''
        match = META_GUID.search(text)
        if not text.startswith('fileFormatVersion:') or not match:
            invalid.append(path)
        else:
            owners.setdefault(match[1], []).append(path)
    failures = []
    if invalid:
        failures.append('.meta 文件没有有效的 guid（须为一行 `guid: ` 加 32 位小写十六进制）：' + ', '.join(invalid[:10]))
    changed = set(metas)
    for other in (work / 'Assets').rglob('*.meta'):
        relative = other.relative_to(work).as_posix()
        if relative in changed:
            continue
        match = META_GUID.search(other.read_text(encoding='utf-8', errors='replace')[:400])
        if match and match[1] in owners:
            owners[match[1]].append(relative)
    duplicated = sorted(', '.join(paths) for paths in owners.values() if len(paths) > 1)
    if duplicated:
        failures.append('.meta guid 重复（Unity 只保留其中一个资源）：' + '; '.join(duplicated[:5]))
    return failures


def legacy_residue(work):
    """The removal item ends with no source runtime: no SourcePackage code, no SourceServices callers and no
    forwarding/wiring files. Anything left is reported so the item is reworked, never merged as done."""
    work = Path(work)
    scripts = work / SCRIPTS
    out = []
    package = sorted(p.relative_to(work).as_posix() for p in (scripts / 'SourcePackage').rglob('*.cs')) if (scripts / 'SourcePackage').is_dir() else []
    if package:
        out.append(f'遗留层仍在：SourcePackage/ 下还有 {len(package)} 个 C# 文件（例如 {package[0]}）。')
    callers = sorted(p.relative_to(work).as_posix() for p in (work / 'Assets').rglob('*.cs')
                     if 'SourcePackage' not in p.parts and re.search(r'\bSourceServices\b', p.read_text(encoding='utf-8', errors='replace')))
    if callers:
        out.append(f'仍有 {len(callers)} 个文件调用 SourceServices：' + ', '.join(callers[:8]))
    wiring = [n for n in ('NativeMethodForwards.cs', 'NativeFieldOwners.cs') if any((work / 'Assets').rglob(n))]
    if wiring:
        out.append('遗留接线文件仍在：' + ', '.join(wiring))
    return out


def measure(work, item, settings):
    """Return (metrics, failures). Failures are plain sentences that also form the rework prompt."""
    work = Path(work)
    rows = changes(work)
    failures = []
    compiled = workspace.compile_work(work)
    if not compiled['ok']:
        failures.append('编译未通过：' + '; '.join(compiled['errors'][:10]))
    if not (work / 'GreaRewrite/REPORT.md').is_file():
        failures.append('缺少 GreaRewrite/REPORT.md。')
    changed = [r for r in rows if r['status'] != 'D']
    texts = {r['path']: read(work, r['path']) for r in changed if r['path'].endswith(('.cs', '.asmdef', '.asmref'))}
    marked = sorted(p for p, t in texts.items() if t and MARKERS.search(t))
    if marked:
        failures.append('文件中仍有冲突标记：' + ', '.join(marked[:10]))
    touched = [r['path'] for r in rows] + [r['before'] for r in rows if r['before']]
    # An item may be granted named protected paths (allowProtected), e.g. an embedded official package it installs.
    granted = tuple(item.get('allowProtected', ()))
    protected = sorted({p for p in touched if p.startswith(('Packages/', 'Analysis/', 'ProjectSettings/'))
                        and not (granted and p.startswith(granted))})
    if protected:
        failures.append('修改了不允许修改的目录：' + ', '.join(protected[:10]))
    threaded = off_main_thread(texts)
    if threaded:
        failures.append('游戏代码不得使用 ConfigureAwait(false)（续延会离开 Unity 主线程）：' + ', '.join(threaded[:10]))
    failures.extend(meta_problems(work, rows))
    if settings.get('tween') != 'dotween':
        tweened = sorted(p for p, t in texts.items() if t and 'DG.Tweening' in t)
        if tweened:
            failures.append('工程未安装 DOTween，下列文件引用了它：' + ', '.join(tweened[:10]))
    metrics = dict(changedFiles=len(rows), compile=compiled)
    if item['kind'] == 'removal':
        from .assemblies import problems as assembly_problems
        remaining = sum(stats(t)['dynamic'] for t in texts.values() if t)
        # The one-assembly compile gate cannot see assembly boundaries; check the definition graph.
        found, graph = assembly_problems(work)
        failures.extend(found)
        failures.extend(legacy_residue(work))
        metrics.update(dynamicInChanged=remaining, assemblies=graph['assemblies'], asmrefs=graph['asmrefs'])
        return metrics, failures
    folders = scope(item)
    owned = {c['path'] for f in item['features'] for c in f['classes']}
    before, after = dict(dynamic=0, fields=0, objectFields=0), dict(dynamic=0, fields=0, objectFields=0)
    for cls in (c for f in item['features'] for c in f['classes']):
        for key, value in stats(at_base(work, cls['path']) or '').items():
            before[key] += value
    placed, kept = placement(work, item, changed, failures)
    if item['kind'] == 'service':
        folders = folders + [SCRIPTS + 'Gameplay/Core/', SCRIPTS + 'Domain/Core/']
    in_scope = [p for p in texts if p.endswith('.cs') and any(p.startswith(f) for f in folders)]
    for path in in_scope:
        for key, value in stats(texts[path] or '').items():
            after[key] += value
    # Component files must be free of legacy calls. A record entry file stays outside the checked folders: it
    # may keep them to convert the legacy source object for the typed code (it is that record's boundary).
    entries = owned if item['kind'] == 'record' else set()
    leaking = sorted(p for p in in_scope if not boundary(p) and stats(texts[p] or '')['dynamic']
                     and ('/Domain/' in p or '/Gameplay/' in p or Path(p).name in {Path(o).name for o in owned}))
    if leaking:
        failures.append('边界类以外仍有 SourceServices 调用（应集中到名称含 LegacyBoundary 的边界类）：' + ', '.join(leaking[:10]))
    glue = sorted(p for p in touched if p.endswith('.cs') and (Path(p).name in GLUE or '/SourcePackage/' in p))
    others = sorted({p for p in touched if p.endswith('.cs') and p not in glue and p not in owned
                     and not any(p.startswith(f) for f in folders)})
    if others:
        failures.append('修改了改写项范围之外的代码：' + ', '.join(others[:10]))
    added = [r['path'] for r in rows if r['status'] == 'A' and r['path'].endswith('.cs')]
    missing_meta = sorted(p for p in added if not (work / (p + '.meta')).is_file())
    if missing_meta:
        failures.append('新文件缺少 .meta：' + ', '.join(missing_meta[:10]))
    lines = sum((texts.get(p) or '').count('\n') for p in added)
    metrics.update(classes=len(owned), placed=len(placed), guidKept=len(kept), before=before, after=after,
                   dynamicOutsideBoundary=sum(stats(texts[p] or '')['dynamic'] for p in in_scope
                                              if not boundary(p) and p not in entries),
                   dynamicInEntries=sum(stats(texts[p] or '')['dynamic'] for p in entries if texts.get(p)),
                   newFiles=len(added), linesInNewFiles=lines, glueFiles=glue, outOfScope=others)
    return metrics, failures
