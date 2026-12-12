"""Turn the legacy code of an exported project into ordered rewrite items.

Phases: one service item creates the typed shared services; component classes used by many prefabs form the
shared layer; the other component classes are grouped into features by their class-name prefix and by the
prefabs that use them together; the plain source classes (records) follow in source order; the legacy layer
is removed last. Oversized groups are split, small ones are packed, so every item stays within one agent run.
A features file may pin any grouping explicitly.
"""
import collections
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

from grea.kernel.errors import fail

from . import workspace

OWNERS = 'Analysis/Code/native-class-owners.json'
BINDINGS = 'Analysis/Code/component-code-bindings.json'
SCRIPTS = 'Assets/Game/Scripts/'
COMPONENTS = SCRIPTS + 'Presentation/Components/'
PREFIX = re.compile(r'[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)?')
RECORDS = COMPONENTS + 'Records/'
PHASES = ('service', 'core', 'feature', 'record', 'removal')
DEFAULTS = dict(agent='codex', model='gpt-6.2-sol', effort='high', jobs=4, timeoutMinutes=120, idleMinutes=20,
                reworkLimit=2, tween='keep', maxItemLines=3000, minItemLines=800, commonPrefabs=4, compileSlots=None)


def prefix(name):
    match = PREFIX.match(name)
    return match.group(0) if match else re.sub(r'\W', '', name) or 'Feature'


def components(project):
    path = Path(project) / OWNERS
    if not path.is_file():
        fail('REWRITE_ANALYSIS_MISSING', str(path), 'The project has no GREA class ownership analysis')
    rows = []
    for owner in json.loads(path.read_text(encoding='utf-8'))['classes']:
        file = owner.get('path', '')
        if owner.get('kind') == 'record' or not file.startswith(COMPONENTS) or '/Records/' in file:
            continue
        source = Path(project) / file
        lines = source.read_text(encoding='utf-8', errors='replace').count('\n') if source.is_file() else 0
        rows.append(dict(className=owner['className'], path=file, lines=lines))
    return sorted(rows, key=lambda r: r['className'])


def records(project):
    """Plain source classes in source order (their position in the source bundle keeps related code together)."""
    path = Path(project) / OWNERS
    rows = []
    for owner in json.loads(path.read_text(encoding='utf-8'))['classes']:
        file = owner.get('path', '')
        if owner.get('kind') != 'record' or not file.startswith(RECORDS):
            continue
        source = Path(project) / file
        lines = source.read_text(encoding='utf-8', errors='replace').count('\n') if source.is_file() else 0
        span = owner.get('classSpan') or [0]
        rows.append(dict(className=owner['className'], path=file, lines=lines, offset=span[0]))
    return sorted(rows, key=lambda r: (r['offset'], r['className']))


def record_items(rows, limit):
    """Consecutive records packed into items of at most `limit` lines; a larger record is an item of its own."""
    chunks, chunk, size = [], [], 0
    for row in rows:
        if chunk and size + row['lines'] > limit:
            chunks.append(chunk); chunk, size = [], 0
        chunk.append(row); size += row['lines']
    if chunk:
        chunks.append(chunk)
    return chunks


def prefab_usage(project):
    path = Path(project) / BINDINGS
    usage = collections.defaultdict(set)
    if path.is_file():
        for binding in json.loads(path.read_text(encoding='utf-8')).get('bindings', []):
            match = re.search(r'#([^@#/]+)@\d+$', binding.get('codeRegion', ''))
            if match and binding.get('sourceAsset'):
                usage[match.group(1)].add(binding['sourceAsset'])
    return usage


class Groups:
    def __init__(self, names):
        self.parent = {n: n for n in names}

    def find(self, name):
        while self.parent[name] != name:
            self.parent[name] = self.parent[self.parent[name]]
            name = self.parent[name]
        return name

    def join(self, names):
        names = [n for n in names if n in self.parent]
        for name in names[1:]:
            self.parent[self.find(name)] = self.find(names[0])

    def sets(self):
        result = collections.defaultdict(list)
        for name in self.parent:
            result[self.find(name)].append(name)
        return sorted((sorted(v) for v in result.values()), key=lambda v: v[0])


def pack(groups, limit):
    """Pack (name, rows) groups into items of at most `limit` lines, keeping each group whole."""
    items, current, size = [], [], 0
    for name, rows in groups:
        lines = sum(r['lines'] for r in rows)
        if current and size + lines > limit:
            items.append(current); current, size = [], 0
        current.append((name, rows)); size += lines
    if current:
        items.append(current)
    return items


def split(name, rows, limit, small=0, keep_name=False):
    """Split an oversized feature into items of at most `limit` lines. The pieces regroup by class-name prefix
    (small ones by first word) and are named after it, because a cluster joined through shared prefabs can
    hold unrelated features; `keep_name` keeps one folder name (the shared layer)."""
    by_prefix = collections.defaultdict(list)
    for row in rows:
        by_prefix[name if keep_name else prefix(row['className'])].append(row)
    groups = sorted(by_prefix.items())
    if not keep_name:
        groups = [g for g in groups if sum(r['lines'] for r in g[1]) >= small] + \
            merge_small([g for g in groups if sum(r['lines'] for r in g[1]) < small], small)
    pieces = []
    for label, part in sorted(groups, key=lambda g: g[0]):
        chunk, size = [], 0
        for row in sorted(part, key=lambda r: r['className']):
            if chunk and size + row['lines'] > limit:
                pieces.append((label, chunk)); chunk, size = [], 0
            chunk.append(row); size += row['lines']
        pieces.append((label, chunk))
    items = []
    for item in pack(pieces, limit):
        merged = collections.OrderedDict()
        for label, piece in item:
            merged.setdefault(label, []).extend(piece)
        items.append(list(merged.items()))
    return items


def merge_small(features, small):
    """Small features sharing their first name word (GuideHand, GuideMask) become one feature (Guide)."""
    first = collections.defaultdict(list)
    for name, rows in features:
        word = re.match(r'[A-Z][a-z0-9]+', name)
        first[word.group(0) if word else name].append((name, rows))
    merged = []
    for word, members in sorted(first.items()):
        if len(members) == 1:
            merged.append(members[0])
        else:
            merged.append((word, sorted((r for _, rows in members for r in rows), key=lambda r: r['className'])))
    names = collections.Counter(n for n, _ in merged)
    return sorted(((n if names[n] == 1 else f'{n}{i}', r) for i, (n, r) in enumerate(merged)), key=lambda f: f[0])


def group(rows, usage, pinned, settings):
    by_name = {r['className']: r for r in rows}
    unknown = sorted(c for classes in pinned.values() for c in classes if c not in by_name)
    if unknown:
        fail('REWRITE_FEATURES_UNKNOWN', ','.join(unknown[:10]), 'Pinned classes are not component classes of the project')
    taken = {c for classes in pinned.values() for c in classes}
    common = sorted(c for c in by_name if c not in taken and len(usage.get(c, ())) >= settings['commonPrefabs'])
    free = [c for c in by_name if c not in taken and c not in common]
    sets = Groups(free)
    by_prefix = collections.defaultdict(list)
    for name in free:
        by_prefix[prefix(name)].append(name)
    for names in by_prefix.values():
        sets.join(names)
    by_prefab = collections.defaultdict(list)
    for name in free:
        for prefab in usage.get(name, ()):
            by_prefab[prefab].append(name)
    for names in by_prefab.values():
        sets.join(sorted(names))
    features, used = [], collections.Counter()
    for names in sets.sets():
        weight = collections.Counter()
        for n in names:
            weight[prefix(n)] += by_name[n]['lines'] + 1
        label = sorted(weight.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        used[label] += 1
        features.append((label if used[label] == 1 else f'{label}{used[label]}', [by_name[n] for n in names]))
    features += [(name, [by_name[c] for c in sorted(classes)]) for name, classes in sorted(pinned.items())]
    return [by_name[c] for c in common], sorted(features, key=lambda f: f[0])


LETTERS = dict(service='S', core='C', feature='F', record='D', removal='R')


def items(rows, usage, pinned, settings, plain=()):
    common, features = group(rows, usage, pinned, settings)
    limit, small = settings['maxItemLines'], settings['minItemLines']
    result = []

    def add(phase, kind, parts, label=None):
        number = sum(1 for i in result if i['phase'] == phase) + 1
        names = [n for n, _ in parts]
        label = label or (names[0] if len(names) == 1 else names[0] + f'+{len(names) - 1}')
        result.append(dict(id=f'{LETTERS[phase]}{number:03d}-{label}', phase=phase, kind=kind,
                           features=[dict(name=n, classes=r) for n, r in parts],
                           lines=sum(x['lines'] for _, r in parts for x in r)))
    # The shared services come first and alone: every later item calls them instead of writing its own boundary.
    result.append(dict(id='S001-CoreServices', phase='service', kind='service',
                       features=[dict(name='Core', classes=[])], lines=0))
    for chunk in split('Common', common, limit, small) if common else []:
        add('core', 'core', chunk)
    large = [(n, r) for n, r in features if sum(x['lines'] for x in r) > limit]
    normal = [(n, r) for n, r in features if small <= sum(x['lines'] for x in r) <= limit]
    tiny = merge_small([(n, r) for n, r in features if sum(x['lines'] for x in r) < small], small)
    for name, rows_ in large:
        for chunk in split(name, rows_, limit, small):
            add('feature', 'feature', chunk)
    for name, rows_ in normal:
        add('feature', 'feature', [(name, rows_)])
    for part in pack(tiny, limit):
        add('feature', 'feature', part)
    for index, chunk in enumerate(record_items(plain, limit), 1):
        add('record', 'record', [(f'Shared{index:02d}', chunk)], label=f'Shared{index:02d}')
    result.append(dict(id='R001-LegacyRemoval', phase='removal', kind='removal', features=[], lines=0))
    # Items run in parallel, so no two may write the same feature folder: a feature split across items keeps
    # its name in the first and is numbered in the others.
    claimed, duplicates = set(), []
    for feature in (f for i in result for f in i['features']):
        (duplicates.append(feature) if feature['name'] in claimed else claimed.add(feature['name']))
    for feature in duplicates:
        name, number = feature['name'], 2
        while f'{name}{number}' in claimed:
            number += 1
        feature['name'] = f'{name}{number}'
        claimed.add(feature['name'])
    return result


def feature_folders(base, plan_items):
    """Write the folder .meta of every target feature folder once, with a GUID derived from its path, so
    parallel items that create the same folder never disagree on its GUID."""
    names = {f['name'] for i in plan_items for f in i['features']}
    paths = [f'{SCRIPTS}{layer}/{name}' for name in sorted(names) for layer in ('Domain', 'Gameplay', 'Presentation')]
    paths += [SCRIPTS + 'Gameplay/Core', SCRIPTS + 'Domain/Core']
    written = 0
    for path in paths:
        meta = Path(base) / (path + '.meta')
        if meta.exists() or (Path(base) / path).exists() or not meta.parent.is_dir():
            continue
        guid = hashlib.md5(('grea-rewrite-folder:' + path).encode('utf-8')).hexdigest()
        meta.write_text(f'fileFormatVersion: 2\nguid: {guid}\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {{}}\n'
                        '  userData: \n  assetBundleName: \n  assetBundleVariant: \n', encoding='utf-8', newline="\n")
        written += 1
    return written


def create(project, output, *, unity_editor=None, references=(), features=None, settings=None, compile_command=None):
    """Plan a full rewrite of `project` into the new run directory `output`."""
    project, output = Path(project).resolve(), Path(output).resolve()
    if output.exists():
        fail('REWRITE_OUTPUT_EXISTS', str(output), 'Run directory already exists; choose a new one')
    config = dict(DEFAULTS, **{k: v for k, v in (settings or {}).items() if v is not None})
    if not config.get('compileSlots'):
        config['compileSlots'] = max(2, (os.cpu_count() or 8) // 4)
    pinned = json.loads(Path(features).read_text(encoding='utf-8')) if features else {}
    rows = components(project)
    if not rows:
        fail('REWRITE_NO_COMPONENTS', str(project / COMPONENTS), 'No legacy component classes were found')
    plain = records(project)
    plan_items = items(rows, prefab_usage(project), pinned, config, plain)
    if not unity_editor and not compile_command:
        fail('REWRITE_COMPILER', str(project), 'Give the Unity Editor path or an explicit compile command')
    managed, extra = workspace.unity_managed(unity_editor) if unity_editor else (None, [])
    output.mkdir(parents=True)
    base = output / 'base'
    copied = workspace.snapshot(project, base)
    refs = output / 'refs'
    refs.mkdir()
    for dll in [*extra, *workspace.project_references(project, base), *map(Path, references)]:
        if not Path(dll).is_file():
            fail('REWRITE_REFERENCE_MISSING', str(dll), 'Reference assembly does not exist')
        if not (refs / Path(dll).name).exists():
            shutil.copy2(dll, refs / Path(dll).name)
    # Compile slots are shared by every workspace of the run; agents open them read-only and lock one, so
    # parallel agents never run more compilers at once than the machine can serve.
    slots = output / 'compile-slots'
    slots.mkdir()
    for index in range(config['compileSlots']):
        (slots / f'slot-{index}').write_text('', encoding='utf-8', newline="\n")
    compile_config = dict(unityManaged=str(managed) if managed else None,
                          references=sorted(str(p) for p in refs.glob('*.dll')), defines=[], langVersion='9.0',
                          slots=dict(dir=str(slots), count=config['compileSlots']))
    if compile_command:
        compile_config['command'] = list(compile_command)
    workspace.install_tools(base, compile_config)
    folders = feature_folders(base, plan_items)
    commit = workspace.baseline(base, 'GREA rewrite baseline')
    workspace.clone(base, output / 'integration')
    plan = dict(schemaVersion=1, contract='grea-rewrite-plan/1', createdAtUnix=time.time(), project=str(project),
                baseCommit=commit, settings=config, compile=compile_config, snapshot=copied, folderMetas=folders,
                totals=dict(components=len(rows), records=len(plain),
                            lines=sum(r['lines'] for r in rows) + sum(r['lines'] for r in plain),
                            items={p: sum(1 for i in plan_items if i['phase'] == p) for p in PHASES}),
                items=plan_items)
    (output / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    state = dict(schemaVersion=1, phaseBases={}, merged=[], items={i['id']: dict(status='pending', attempts=0)
                                                                  for i in plan_items})
    (output / 'state.json').write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    return dict(status='ok', run=str(output), report=str(output / 'plan.json'), totals=plan['totals'],
                baseCommit=commit, firstItems=[i['id'] for i in plan_items[:5]])
