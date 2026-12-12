"""Go server profile of the full-rewrite scheduler.

The items come from an architecture spec written for the project (JSON):

    {"schemaVersion": 1,
     "architecture": "docs/ARCHITECTURE.md",          # project-relative, handed to every agent
     "shared": ["go.mod", "go.sum"],                   # paths any item may touch
     "phases": ["core", "feature", "removal"],
     "items": [{"id": "C01-LegacySaves", "phase": "core", "title": "...",
                "goal": "markdown", "scope": ["internal/game/saves/", ...],
                "read": ["internal/services/runtime/"], "timeoutMinutes": 180}, ...]}

Every workspace is a git copy of the whole Go module. The gate builds, vets and tests offline with the
module cache read-only and a per-workspace build cache; the scope check keeps each item inside its folders;
the framework copy (third_party/grea-server) must stay byte-identical to its lock.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from grea.common import package_root
from grea.kernel.errors import fail

from . import ASSETS, workspace

PROFILE = 'go-server'
PROMPTS = Path('plugin/skills/grea-develop/assets/server-rewrite')
SKIP_DIRS = {'.git', 'node_modules', '.gocache', 'GreaRewrite'}
# Runtime output at the module root only; nested folders of these names (embedded rule data) are sources.
SKIP_ROOT = {'bin', 'data', '.private'}
SKIP_SUFFIXES = ('.sqlite3', '.sqlite3-wal', '.sqlite3-shm', '.log')
GITIGNORE = '/GreaRewrite/.gocache/\n/GreaRewrite/.gate/\n/bin/\n'
FRAMEWORK = 'third_party/grea-server'
FRAMEWORK_LOCK = 'grea-server.lock.json'
DEFAULTS = dict(agent='codex', model='gpt-6.2-sol', effort='high', jobs=4, timeoutMinutes=180, idleMinutes=25, reworkLimit=2)
ID = re.compile(r'^[A-Z][0-9]{2,3}-[A-Za-z0-9+-]{2,60}$')


def prompt_asset(name):
    path = package_root() / PROMPTS / name
    if not path.is_file():
        fail('REWRITE_ASSET_MISSING', str(path), 'GREA server-rewrite asset is missing')
    return path


def _spec(path):
    spec = json.loads(Path(path).read_text(encoding='utf-8'))
    if spec.get('schemaVersion') != 1 or not isinstance(spec.get('items'), list) or not spec['items']:
        fail('REWRITE_SPEC', str(path), 'Spec needs schemaVersion 1 and a non-empty items list')
    phases = spec.get('phases') or ['core', 'feature', 'removal']
    seen = set()
    for item in spec['items']:
        if not ID.match(item.get('id', '')) or item['id'] in seen:
            fail('REWRITE_SPEC', item.get('id', '?'), 'Item ids look like C01-Name and are unique')
        seen.add(item['id'])
        if item.get('phase') not in phases or not item.get('title') or not item.get('goal') or not item.get('scope'):
            fail('REWRITE_SPEC', item['id'], 'Items need phase (one of phases), title, goal and scope')
        if (item.get('removes') or item.get('keeps')) and item['phase'] != 'removal':
            fail('REWRITE_SPEC', item['id'], 'Only the removal item declares removes/keeps')
        for p in item['scope'] + item.get('read', []) + item.get('removes', []) + item.get('keeps', []):
            if p.startswith(('/', '..')):
                fail('REWRITE_SPEC', item['id'], f'Path {p!r} must be project-relative')
        for p in item['scope']:
            if p.startswith(FRAMEWORK) or p == FRAMEWORK_LOCK:
                fail('REWRITE_SPEC', item['id'], f'Scope path {p!r} may not include the framework copy (it is read only)')
    if 'removal' in phases and [i for i in spec['items'] if i['phase'] == 'removal'][1:]:
        fail('REWRITE_SPEC', 'removal', 'At most one removal item')
    return spec, phases


def snapshot(project, dest):
    """Copy the Go module (sources, configs, migrations, docs); skip build output, data and VCS."""
    project, dest = Path(project).resolve(), Path(dest)
    if not (project / 'go.mod').is_file():
        fail('REWRITE_PROJECT', str(project), 'Expected a Go module at --project')
    files = 0

    def internal_link(src):
        # A link that stays inside the module (shared config folders) is kept as the same relative link, so the
        # copy resolves it the same way; links leading outside the module are left out like other external data.
        target = os.readlink(src)
        return not os.path.isabs(target) and (src.parent / target).resolve().is_relative_to(project)

    for folder, dirs, names in os.walk(project):
        rel = Path(folder).relative_to(project)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (rel == Path('.') and d in SKIP_ROOT))
        for name in [d for d in dirs if (Path(folder) / d).is_symlink()] + names:
            if name.endswith(SKIP_SUFFIXES) or name == '.DS_Store':
                continue
            src = Path(folder) / name
            if src.is_symlink():
                if name in dirs:
                    dirs.remove(name)
                if internal_link(src):
                    (dest / rel).mkdir(parents=True, exist_ok=True)
                    os.symlink(os.readlink(src), dest / rel / name, target_is_directory=src.is_dir())
                    files += 1
                continue
            (dest / rel).mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel / name)
            files += 1
    return dict(files=files)


def link_externals(settings, work):
    """Tests may read repository files beside the module (for example ../Research). Each workspace gets a
    read-only symbolic link to them in its parent directory, so relative paths resolve as in the project."""
    for name, target in (settings.get('externals') or {}).items():
        link = Path(work).parent / name
        if not link.exists() and not link.is_symlink():
            link.symlink_to(target, target_is_directory=Path(target).is_dir())


def install(work, spec_text, architecture):
    target = Path(work) / 'GreaRewrite'
    target.mkdir(exist_ok=True)
    shutil.copy2(prompt_asset('gate.py'), target / 'gate.py')
    shutil.copy2(prompt_asset('RULES.md'), target / 'RULES.md')
    (target / 'spec.json').write_text(spec_text, encoding='utf-8', newline="\n")
    (target / 'ARCHITECTURE.path').write_text(architecture or '', encoding='utf-8', newline="\n")


def create(project, spec_path, output, settings=None):
    project, output = Path(project).resolve(), Path(output).resolve()
    if output.exists():
        fail('REWRITE_OUTPUT_EXISTS', str(output), 'Run directory already exists; choose a new one')
    spec, phases = _spec(spec_path)
    if spec.get('architecture') and not (project / spec['architecture']).is_file():
        fail('REWRITE_SPEC', spec['architecture'], 'The architecture document is not in the project')
    externals = {}
    for name in spec.get('externals', []):
        target = project.parent / name
        if '/' in name.strip('/') or not target.exists():
            fail('REWRITE_SPEC', name, 'externals are names of files or folders beside the module that exist')
        externals[name.strip('/')] = str(target.resolve())
    config = dict(DEFAULTS, **{k: v for k, v in (settings or {}).items() if v is not None}, profile=PROFILE,
                  architecture=spec.get('architecture'), externals=externals)
    output.mkdir(parents=True)
    base = output / 'base'
    copied = snapshot(project, base)
    install(base, Path(spec_path).read_text(encoding='utf-8'), spec.get('architecture'))
    (base / '.gitignore').write_text(GITIGNORE, encoding='utf-8', newline="\n")
    workspace.init(base)
    workspace.git(base, 'add', '-A')
    workspace.git(base, 'commit', '--quiet', '--allow-empty', '-m', 'GREA server rewrite baseline')
    commit = workspace.head(base)
    link_externals(config, base)
    baseline = gate(base)
    if not baseline['ok']:
        fail('REWRITE_BASELINE', str(project), 'The project does not pass the gate before rewriting: ' + '; '.join(baseline['errors'][:5]))
    workspace.clone(base, output / 'integration')
    items = []
    for item in spec['items']:
        items.append(dict(item, kind=item['phase'] if item['phase'] == 'removal' else item.get('kind', 'item'),
                          features=[], read=item.get('read', []), shared=spec.get('shared', [])))
    plan = dict(schemaVersion=1, contract='grea-rewrite-plan/1', createdAtUnix=time.time(), project=str(project),
                baseCommit=commit, settings=config, phases=phases, snapshot=copied, architecture=spec.get('architecture'),
                totals=dict(items={p: sum(1 for i in items if i['phase'] == p) for p in phases}), items=items,
                baselineGate=dict(seconds=baseline['seconds']))
    (output / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    state = dict(schemaVersion=1, phaseBases={}, merged=[], items={i['id']: dict(status='pending', attempts=0) for i in items})
    (output / 'state.json').write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    return dict(status='ok', run=str(output), report=str(output / 'plan.json'), totals=plan['totals'], baseCommit=commit,
                baselineGateSeconds=baseline['seconds'], firstItems=[i['id'] for i in items[:6]])


def gate(work, timeout=2400):
    """Run GreaRewrite/gate.py in the workspace (the same command the agent runs)."""
    started = time.time()
    try:
        result = subprocess.run([sys.executable, 'GreaRewrite/gate.py'], cwd=str(work), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return dict(ok=False, errors=['gate timeout'], seconds=round(time.time() - started))
    output = result.stdout + result.stderr
    errors = [l for l in output.splitlines() if l.startswith(('FAIL', '---', 'vet:', '#')) or ': error' in l or '.go:' in l][:80]
    return dict(ok=result.returncode == 0 and 'Build succeeded.' in output, errors=errors or [output[-1500:]],
                seconds=round(time.time() - started))


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def framework_changes(work):
    work = Path(work)
    lock = work / FRAMEWORK_LOCK
    if not lock.is_file():
        return []
    expected = {e['path']: e['sha256'] for e in json.loads(lock.read_text(encoding='utf-8'))['files']}
    copy = work / FRAMEWORK
    present = {p.relative_to(copy).as_posix() for p in copy.rglob('*') if p.is_file()} if copy.is_dir() else set()
    changed = [p for p in expected if p not in present or _sha(copy / p) != expected[p]]
    return sorted(changed + sorted(present - set(expected)))


MARKERS = re.compile(r'^(<{7}|>{7}) ', re.M)


def measure(work, item, settings):
    work = Path(work)
    rows = []
    workspace.git(work, 'add', '-A')
    for line in workspace.git(work, 'diff', '--cached', '--name-status', '-M', 'HEAD').stdout.splitlines():
        parts = line.split('\t')
        if any(p.startswith('GreaRewrite/') for p in parts[1:]):
            continue
        rows.append(dict(status=parts[0][0], path=parts[-1], before=parts[1] if len(parts) > 2 else None))
    failures = []
    result = gate(work)
    if not result['ok']:
        failures.append('门禁未通过（GreaRewrite/gate.py）：' + '; '.join(result['errors'][:12]))
    if not (work / 'GreaRewrite' / 'REPORT.md').is_file():
        failures.append('缺少 GreaRewrite/REPORT.md。')
    touched = sorted({r['path'] for r in rows} | {r['before'] for r in rows if r['before']})
    marked = [p for p in touched if (work / p).is_file() and p.endswith(('.go', '.proto', '.sql', '.json', '.md'))
              and MARKERS.search((work / p).read_text(encoding='utf-8', errors='replace'))]
    if marked:
        failures.append('文件中仍有冲突标记：' + ', '.join(marked[:10]))
    framework = framework_changes(work) + [p for p in touched if p == FRAMEWORK_LOCK]
    if framework:
        failures.append('修改了框架副本（框架问题回到 GREA 修，不改副本）：' + ', '.join(framework[:10]))
    allowed = list(item['scope']) + list(item.get('shared', []))
    if item['kind'] == 'removal':
        allowed = ['']
    outside = [p for p in touched if not p.startswith(FRAMEWORK) and p != FRAMEWORK_LOCK
               and not any(p == a or p.startswith(a) for a in allowed)]
    if outside:
        failures.append('修改了改写项范围之外的文件：' + ', '.join(outside[:12]))
    remaining = still_present(work, item)
    if remaining:
        failures.append('收尾项要求删除的路径仍存在（removes，keeps 除外）：' + ', '.join(remaining[:12]))
    added = [r['path'] for r in rows if r['status'] == 'A' and r['path'].endswith('.go')]
    lines = sum((work / p).read_text(encoding='utf-8', errors='replace').count('\n') for p in added if (work / p).is_file())
    metrics = dict(changedFiles=len(rows), gate=result, newGoFiles=len(added), linesInNewGoFiles=lines,
                   deleted=sum(1 for r in rows if r['status'] == 'D'), outOfScope=outside)
    return metrics, failures


def still_present(work, item):
    """Declared removal targets that still hold tracked-or-untracked files outside the kept paths."""
    keeps = item.get('keeps', [])
    found = []
    for target in item.get('removes', []):
        path = Path(work) / target
        files = [path] if path.is_file() else sorted(f for f in path.rglob('*') if f.is_file()) if path.is_dir() else []
        if any(not any(f.relative_to(work).as_posix().startswith(k) for k in keeps) for f in files):
            found.append(target)
    return found


def render(name, item, settings, failures=(), architecture=None):
    text = prompt_asset(name).read_text(encoding='utf-8')
    scope = '\n'.join(f'- `{p}`' for p in item['scope'])
    shared = '\n'.join(f'- `{p}`' for p in item.get('shared', [])) or '（无）'
    read = '\n'.join(f'- `{p}`' for p in item.get('read', [])) or '（无）'
    return (text.replace('{{ITEM}}', item['id']).replace('{{TITLE}}', item['title']).replace('{{GOAL}}', item['goal'])
            .replace('{{SCOPE}}', scope).replace('{{SHARED}}', shared).replace('{{READ}}', read)
            .replace('{{ARCHITECTURE}}', architecture or '（无）')
            .replace('{{FAILURES}}', '\n'.join(f'- {f}' for f in failures)))
