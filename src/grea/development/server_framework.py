"""Sync the GREA Go server framework into a game server project as a hash-locked copy.

The copy lives at <project>/third_party/grea-server and go.mod replaces the
module path grea.dev/server with it, so builds (local, Docker, Unity
packaging) never need the network or the GREA checkout. The lock file
records every file's SHA-256; a modified copy is refused on the next sync and
reported by the check, so framework fixes go back to GREA, not into the copy.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from grea.host.provider_tools import executable_or_install

MODULE = 'grea.dev/server'
COPY = 'third_party/grea-server'
LOCK = 'grea-server.lock.json'
SUFFIXES = ('.go', '.proto', '.md', '.sh', '.mod', '.sum')
NAMES = ('LICENSE',)


def framework_root():
    root = Path(__file__).resolve().parents[3] / 'tools' / 'server-go' / 'framework'
    if not (root / 'go.mod').is_file():
        raise ValueError('The GREA server framework sources are not available in this installation')
    return root


def _files(root):
    out = []
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not path.is_symlink() and (path.name.endswith(SUFFIXES) or path.name in NAMES) and not rel.startswith('.'):
            out.append(rel)
    return out


def _sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _tree(entries):
    h = hashlib.sha256()
    for e in entries:
        h.update(f"{e['path']}\0{e['sha256']}\n".encode())
    return h.hexdigest()


def _source_commit(root):
    try:
        r = subprocess.run(['git', '-C', str(root), 'log', '-1', '--format=%H', '--', '.'], capture_output=True, text=True, timeout=20)
        dirty = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--', '.'], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    return (r.stdout.strip() or None), bool(dirty.stdout.strip())


def _project(project):
    root = Path(project).expanduser().resolve()
    if not (root / 'go.mod').is_file():
        raise ValueError('Expected a Go module at --project')
    return root


def check(project):
    """Compare the copy with its lock. Returns status ok / modified / missing."""
    root = _project(project)
    lock_path = root / LOCK
    if not lock_path.is_file():
        return dict(status='missing', project=str(root), reason='no ' + LOCK)
    lock = json.loads(lock_path.read_text(encoding='utf-8'))
    copy = root / COPY
    expected = {e['path']: e['sha256'] for e in lock['files']}
    present = set(_files(copy)) if copy.is_dir() else set()
    modified = sorted(p for p in expected if p in present and _sha(copy / p) != expected[p])
    missing = sorted(p for p in expected if p not in present)
    extra = sorted(present - set(expected))
    gomod = (root / 'go.mod').read_text(encoding='utf-8')
    replaced = f'{MODULE} => ./{COPY}' in gomod
    ok = not modified and not missing and not extra and replaced
    return dict(status='ok' if ok else 'modified', project=str(root), version=lock.get('version'),
                sourceCommit=lock.get('sourceCommit'), treeSha256=lock.get('treeSha256'),
                modified=modified, missing=missing, extra=extra, goModReplace=replaced)


def sync(project, *, allow_dirty_source=False):
    """Copy the framework into the project, write the lock, and point go.mod at the copy."""
    root, source = _project(project), framework_root()
    commit, dirty = _source_commit(source)
    if dirty and not allow_dirty_source:
        raise ValueError('The framework sources have uncommitted changes; commit them first so the lock names a real revision')
    current = check(root)
    if current['status'] == 'modified' and (current['modified'] or current['extra']):
        raise ValueError('The framework copy was edited in the project (' + ', '.join((current['modified'] + current['extra'])[:5]) +
                         '); move the change into GREA, then sync again')
    files = _files(source)
    target = root / COPY
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.grea-server-', dir=target.parent))
    try:
        entries = []
        for rel in files:
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / rel, dest)
            entries.append(dict(path=rel, sha256=_sha(dest), bytes=dest.stat().st_size))
        if target.exists():
            old = target.with_name(target.name + '.previous')
            if old.exists():
                shutil.rmtree(old)
            os.replace(target, old)
            os.replace(staging, target)
            shutil.rmtree(old)
        else:
            os.replace(staging, target)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    version = json.loads((Path(__file__).resolve().parents[3] / 'plugin' / 'version.json').read_text(encoding='utf-8'))['version']
    lock = dict(schemaVersion=1, module=MODULE, copy=COPY, version=version, sourceCommit=commit,
                sourceDirty=bool(dirty), files=entries, treeSha256=_tree(entries))
    (root / LOCK).write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline="\n")
    _wire_go_mod(root, source)
    return dict(status='ok', project=str(root), files=len(entries), treeSha256=lock['treeSha256'], sourceCommit=commit,
                next='Run `go mod tidy` in the project when the framework added dependencies; build offline with GOFLAGS=-mod=mod GOPROXY=off.')


def _requirements(gomod):
    """Module path -> version of every require line (single and block form)."""
    out, block = {}, False
    for raw in Path(gomod).read_text(encoding='utf-8').splitlines():
        line = raw.split('//')[0].strip()
        if line.startswith('require ('):
            block = True
            continue
        if block and line == ')':
            block = False
            continue
        if line.startswith('require '):
            line = line[len('require '):].strip()
        elif not block:
            continue
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = parts[1]
    return out


def _wire_go_mod(root, source):
    go = executable_or_install('go')
    env = dict(os.environ, GOFLAGS='', GOWORK='off', GOPROXY='off', GOTOOLCHAIN='local')
    subprocess.run([go, 'mod', 'edit', f'-require={MODULE}@v0.0.0', f'-replace={MODULE}=./{COPY}'], cwd=root, env=env,
                   check=True, capture_output=True, timeout=60)
    # Carry the framework's dependency checksums so offline builds verify them.
    project_sum = root / 'go.sum'
    lines = set(project_sum.read_text(encoding='utf-8').splitlines()) if project_sum.is_file() else set()
    lines |= set((source / 'go.sum').read_text(encoding='utf-8').splitlines())
    project_sum.write_text('\n'.join(sorted(l for l in lines if l.strip())) + '\n', encoding='utf-8', newline="\n")
    # Module graph pruning needs every module providing an imported package listed in the main go.mod.
    # Add the framework's requirements the project lacks; never change a version the project already pins.
    current = _requirements(root / 'go.mod')
    missing = [f'-require={path}@{version}' for path, version in _requirements(source / 'go.mod').items() if path not in current]
    if missing:
        subprocess.run([go, 'mod', 'edit', *missing], cwd=root, env=env, check=True, capture_output=True, timeout=60)
