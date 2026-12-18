"""Errors of a rewrite workspace per assembly, folder and scope, past assemblies that fail.

The compile gate stops at the first broken assembly: everything that references it fails too, with no errors of
its own. While a cut is being rebuilt, many assemblies are broken at once, and each item needs its own errors.
This step compiles every assembly in memory with Roslyn, each against its references' declarations rather than
their build result, so an error is counted once, in the file that holds it. Assembly inputs are refreshed
through the same project generator as the compile gate.

A scope is a folder relative to the workspace; the result is `ok` when no error lies in any scope (or anywhere
when no scope is given). Errors are grouped by assembly and by folder (`depth` path segments). A scope that holds
no compiled file proves nothing: it is listed in `scopesWithoutFiles`, and the result is `not_checked` when no file
was compiled in any scope (or at all) and `partial` when only some scopes are empty.
"""
import contextlib
import json
import subprocess
import time
from collections import Counter
from importlib.resources import files
from pathlib import Path

from grea.kernel.errors import fail
from grea.host.files import file_lock

HELPER = 'GreaRewriteDiagnostics.cs'


def _relative(work, path):
    try:
        return Path(path).resolve().relative_to(work).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _within(path, scope):
    scope = scope.strip('/')
    return path == scope or path.startswith(scope + '/')


@contextlib.contextmanager
def _slot(config):
    slots = config.get('slots') or {}
    paths = [Path(slots['dir'], f'slot-{i}') for i in range(slots.get('count', 0))]
    paths = [p for p in paths if p.is_file()]
    while paths:
        for path in paths:
            with contextlib.ExitStack() as held:
                try:
                    held.enter_context(file_lock(path, blocking=False))
                except BlockingIOError:
                    continue
                yield
                return
        time.sleep(1)
    yield


def collect(work, scopes=(), depth=5, report_path=None, refresh=True, toolchain=None, limit=20, counts=False):
    from grea.development.csharp import _resolve_toolchain, build_roslyn_tool
    from grea.development.rewrite import lifecycle
    work = Path(work).resolve()
    if refresh or not (work / 'GreaRewrite' / '.build').is_dir():
        lifecycle.compile_workspace(work, projects_only=True)
    projects = lifecycle.projects(work)
    config_path = work / 'GreaRewrite/compile.json'
    config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.is_file() else {}
    chain = _resolve_toolchain(toolchain)
    source = files('grea.development').joinpath('targets', HELPER).read_text(encoding='utf-8')
    temp, dll, _ = build_roslyn_tool(source, HELPER, toolchain)
    try:
        root = Path(temp.name)
        request = dict(assemblies=projects,
                       frameworkReferences=config.get('frameworkReferences') or lifecycle.framework_references(chain))
        (root / 'input.json').write_text(json.dumps(request), encoding='utf-8', newline="\n")
        with _slot(config):
            done = subprocess.run([chain['dotnet'], str(dll), str(root / 'input.json'), str(root / 'output.json')],
                                  capture_output=True, text=True)
        if done.returncode != 0:
            fail('REWRITE_DIAGNOSTICS_HELPER', str(dll), (done.stderr or done.stdout)[-4000:])
        result = json.loads((root / 'output.json').read_text(encoding='utf-8'))
    finally:
        temp.cleanup()
    rows = []
    assemblies = []
    for assembly in result['assemblies']:
        for d in assembly['diagnostics']:
            rows.append(dict(d, path=_relative(work, d['path']) if d['path'] else '', assembly=assembly['name']))
        assemblies.append(dict(name=assembly['name'], files=assembly['files'], errors=assembly['errors']))
    folders = Counter('/'.join(r['path'].split('/')[:depth]) if r['path'] else '(no file)' for r in rows)
    ids = Counter(r['id'] for r in rows)
    scoped = [r for r in rows if any(_within(r['path'], s) for s in scopes)] if scopes else rows
    compiled = [_relative(work, path) for project in projects for path in project['files']]
    empty = [s for s in scopes if not any(_within(path, s) for path in compiled)]
    status = ('errors' if scoped else 'not_checked' if not compiled or scopes and len(empty) == len(scopes)
              else 'partial' if empty else 'ok')
    summary = dict(work=str(work), errors=len(rows), files=len(compiled), scopes=list(scopes), scopesWithoutFiles=empty,
                   scopeErrors=len(scoped),
                   assemblies=[a for a in sorted(assemblies, key=lambda a: (-a['errors'], a['name'])) if a['errors']],
                   cleanAssemblies=sorted(a['name'] for a in assemblies if not a['errors']),
                   folders=[dict(folder=f, errors=n) for f, n in folders.most_common()],
                   ids=[dict(id=i, errors=n) for i, n in ids.most_common(20)],
                   status=status)
    if report_path:
        Path(report_path).write_text(json.dumps(dict(summary, diagnostics=rows), ensure_ascii=False, indent=1),
                                     encoding='utf-8', newline="\n")
        summary['report'] = str(report_path)
    summary['sample'] = [f"{r['path']}:{r['line']} {r['id']} {r['message']}" for r in scoped[:limit]]
    summary['folders'] = summary['folders'][:40]
    if counts:
        summary['fileCounts'] = _counts(rows)
    return summary


def _counts(rows):
    out = Counter(r['path'] or '@assembly/' + r['assembly'] for r in rows)
    return dict(out)


def baseline(work, cache, sha=None):
    """Errors per file at a commit of the workspace (HEAD by default), computed once in a detached worktree and
    cached by commit; parallel callers wait for the one that computes it."""
    from grea.development.rewrite import workspace
    from grea.host.files import lock_descriptor
    work = Path(work).resolve()
    sha = sha or workspace.head(work)
    cache = Path(cache)
    target = cache / f'{sha}.json'
    if target.is_file():  # agents check from a sandbox that may not write here; the scheduler fills the cache
        return json.loads(target.read_text(encoding='utf-8'))
    cache.mkdir(parents=True, exist_ok=True)
    with open(cache / f'{sha}.lock', 'w', newline="\n") as lock:
        lock_descriptor(lock.fileno(), write=True)
        if target.is_file():
            return json.loads(target.read_text(encoding='utf-8'))
        tree = cache / f'tree-{sha}'
        if tree.exists():
            workspace.git(work, 'worktree', 'remove', '--force', str(tree), check=False)
            if tree.exists():
                import shutil
                shutil.rmtree(tree)
        workspace.git(work, 'worktree', 'add', '--detach', str(tree), sha)
        try:
            summary = collect(tree, report_path=cache / f'{sha}.full.json')
            rows = json.loads((cache / f'{sha}.full.json').read_text(encoding='utf-8'))['diagnostics']
            counts = _counts(rows)
        finally:
            workspace.git(work, 'worktree', 'remove', '--force', str(tree), check=False)
            workspace.git(work, 'worktree', 'prune', check=False)
        result = dict(commit=sha, errors=summary['errors'], files=counts)
        target.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8', newline="\n")
        return result


def regressions(work, scopes, cache, limit=10):
    """The scoped gate for rebuilding after a cut: no error inside the scopes; outside them, no file that compiled
    at the workspace's base commit gets an error, and the outside total does not grow. A file that already had
    errors may change: a shared item that gives a member a typed signature moves errors onto callers that their
    own items rebuild anyway. Returns (metrics, failures)."""
    work = Path(work).resolve()
    base = baseline(work, cache)
    summary = collect(work, scopes=tuple(scopes), limit=limit, counts=True)
    failures = []
    if summary['scopeErrors']:
        failures.append(f'范围内仍有 {summary["scopeErrors"]} 个编译错误：' + '; '.join(summary['sample'][:limit]))
    current = summary['fileCounts']
    outside = lambda counts: {p: n for p, n in counts.items() if not any(_within(p, s) for s in scopes)}
    now, before = outside(current), outside(base['files'])
    broken = sorted((p, n) for p, n in now.items() if not before.get(p))
    if broken:
        failures.append(f'范围外有 {len(broken)} 个原本无错的文件出现编译错误（改动影响了别处）：'
                        + '; '.join(f'{p} 0→{n}' for p, n in broken[:limit]))
    total_now, total_before = sum(now.values()), sum(before.values())
    if total_now > total_before:
        grown = sorted(((p, before.get(p, 0), n) for p, n in now.items() if n > before.get(p, 0)),
                       key=lambda row: row[1] - row[2])
        failures.append(f'范围外的编译错误合计从 {total_before} 增至 {total_now}：'
                        + '; '.join(f'{p} {b}→{n}' for p, b, n in grown[:limit]))
    shifted = sorted((p, before[p], n) for p, n in now.items() if before.get(p) and n > before[p])
    metrics = dict(baseCommit=base['commit'], baseErrors=base['errors'], errors=summary['errors'],
                   scopeErrors=summary['scopeErrors'], outsideErrors=total_now, outsideBase=total_before,
                   brokenOutside=len(broken), shiftedOutside=[f'{p} {b}→{n}' for p, b, n in shifted[:limit]],
                   fileCounts=current)
    return metrics, failures


def remember(cache, sha, metrics):
    """Store the counts a gate just measured as the baseline of the commit made from that tree."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f'{sha}.json'
    if not target.is_file():
        target.write_text(json.dumps(dict(commit=sha, errors=metrics['errors'], files=metrics['fileCounts']),
                                     ensure_ascii=False), encoding='utf-8', newline="\n")
