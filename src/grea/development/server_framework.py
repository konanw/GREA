"""Pin, upgrade and check the GREA Go server framework of a game server project.

A project requires the framework module at an exact version in go.mod; go.sum holds its checksum. Online, Go
downloads released versions from the GREA repository. `sync` needs no network: it takes the version this
installation carries from the local proxy (server_module) and leaves it in the Go module cache, so ordinary Go
commands in the project then work offline as well.

Projects made by GREA up to 2.1 hold a copy of the framework under another module path. `sync` migrates them
after checking the copy against its lock, and changes nothing when the copy was edited.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from grea.host.provider_tools import executable_or_install, go_environment
from grea.kernel.legacy_names import (SERVER_FRAMEWORK_COPY as OLD_COPY, SERVER_FRAMEWORK_LOCK as OLD_LOCK,
                                      SERVER_FRAMEWORK_MODULE as OLD_MODULE)

from .server_module import MODULE, framework_root, identity, offline_environment, provide

__all__ = ('MODULE', 'check', 'framework_root', 'pins', 'state', 'sync')

SKIP = {'.git', 'node_modules', 'vendor', '.gocache', 'GreaRewrite'}
# One import line: an optional alias, then the quoted path, as gofmt writes it.
OLD_IMPORT = re.compile(r'^(\s*(?:import\s+)?(?:[\w.]+\s+)?["`])' + re.escape(OLD_MODULE) + r'(?=[/"`])', re.M)
# What Go says about a module that is neither in the module cache nor in the offline proxy.
MISSING = 'module lookup disabled by GOPROXY=off'
OLD_MENTION = re.compile(r'(?<![\w.])' + re.escape(OLD_MODULE) + r'(?![\w.-])')
TEXT = ('.go', '.proto', '.sh', '.py', '.mk', '.yaml', '.yml', '.json', '.toml')


def _project(project):
    root = Path(project).expanduser().resolve()
    if not (root / 'go.mod').is_file():
        raise ValueError('Expected a Go module at --project')
    return root


def _directives(text, keyword):
    """The directives of one kind in a go.mod or go.work file, in single and block form, without comments."""
    block = False
    for raw in text.splitlines():
        line = raw.split('//')[0].strip()
        if block and line == ')':
            block = False
        elif re.fullmatch(keyword + r'\s*\(', line):
            block = True
        elif block and line:
            yield line
        elif not block and line.startswith(keyword + ' '):
            yield line[len(keyword):].strip()


def requirements(text):
    """Module path -> version of every require directive."""
    return dict(parts for parts in (line.split() for line in _directives(text, 'require')) if len(parts) == 2)


def replacements(text):
    """Module path -> target of every replace directive."""
    rows = (line.split('=>', 1) for line in _directives(text, 'replace') if '=>' in line)
    return {left.split()[0]: right.strip() for left, right in rows}


def pins(text):
    """What go.mod says about the framework. Rewrite items must leave it alone."""
    return dict(version=requirements(text).get(MODULE), replaced=replacements(text).get(MODULE))


def _version_key(version):
    """Order of canonical Go versions (semantic versioning)."""
    core, _, pre = version[1:].split('+')[0].partition('-')
    return ([int(n) for n in core.split('.')], not pre,
            [(not part.isdigit(), int(part) if part.isdigit() else 0, part) for part in pre.split('.')])


def _text_files(root):
    for folder, dirs, names in os.walk(root):
        rel = Path(folder).relative_to(root)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and (rel / d).as_posix() != OLD_COPY)
        for name in sorted(names):
            path = Path(folder) / name
            if (name.endswith(TEXT) or name == 'Makefile') and name != OLD_LOCK and not path.is_symlink():
                yield path


def _old_mentions(root):
    return [p.relative_to(root).as_posix() for p in _text_files(root)
            if OLD_MENTION.search(p.read_text(encoding='utf-8', errors='replace'))]


def _is_old(root, gomod):
    return ((root / OLD_COPY).exists() or (root / OLD_LOCK).exists()
            or OLD_MODULE in requirements(gomod) or OLD_MODULE in replacements(gomod))


def _workspace(root):
    """A go.work in the project or above it that swaps the framework for other sources."""
    for folder in (root, *root.parents):
        work = folder / 'go.work'
        if work.is_file():
            text = work.read_text(encoding='utf-8', errors='replace')
            used = [(folder / line.strip('"') / 'go.mod') for line in _directives(text, 'use')]
            swaps = MODULE in replacements(text) or any(
                m.is_file() and f'module {MODULE}' in m.read_text(encoding='utf-8', errors='replace').splitlines() for m in used)
            return str(work) if swaps else None
    return None


def _sums(root):
    path = root / 'go.sum'
    rows = [line.split() for line in path.read_text(encoding='utf-8').splitlines()] if path.is_file() else []
    return {(row[0], row[1]): row[2] for row in rows if len(row) == 3}


def state(project):
    """The framework of a project from its files alone; runs nothing."""
    root = _project(project)
    gomod = (root / 'go.mod').read_text(encoding='utf-8')
    carried = identity()
    pin, sums, issues = pins(gomod), _sums(root), []
    version = pin['version']

    def issue(code, detail):
        issues.append(dict(code=code, detail=detail))

    old = _is_old(root, gomod)
    if old:
        issue('old_copy', f'The project uses the framework copy of GREA 2.1 and earlier ({OLD_COPY}); run framework-sync to migrate it')
    elif version is None:
        issue('not_required', f'go.mod does not require {MODULE}; run framework-sync')
    if version:
        if pin['replaced']:
            issue('replaced', f'go.mod replaces the framework with {pin["replaced"]}')
        if workspace := _workspace(root):
            issue('workspace', f'{workspace} swaps the framework for other sources')
        recorded = sums.get((MODULE, version)), sums.get((MODULE, version + '/go.mod'))
        if None in recorded:
            issue('no_checksum', f'go.sum has no checksum for framework {version}; run framework-sync')
        elif version == carried['version'] and recorded != (carried['sum'], carried['goModSum']):
            issue('checksum_mismatch', f'go.sum does not match framework {version} as this GREA carries it')
        modules = root / 'vendor' / 'modules.txt'
        if modules.is_file() and f'# {MODULE} {version}' not in modules.read_text(encoding='utf-8', errors='replace').splitlines():
            issue('stale_vendor', 'vendor/ holds another framework version; run `go mod vendor`')
        if not old and (files := _old_mentions(root)):
            issue('old_paths', f'Files still name {OLD_MODULE}: ' + ', '.join(files[:10]))
    return dict(status='needs_action' if issues else 'ok', state='old_copy' if old else 'missing' if version is None else 'required',
                project=str(root), module=MODULE, version=version, carriedVersion=carried['version'],
                sameAsCarried=version == carried['version'], carriedIsReleased=carried['released'], issues=issues)


def check(project):
    """state(), and whether Go finds every module the project needs without network access."""
    found = state(project)
    if found['state'] == 'required':
        env = offline_environment(GOPROXY='off', GOFLAGS='-mod=readonly')
        done = _go(found['project'], env, 'list', '-deps', '-test', './...')
        if done.returncode:
            advice = 'Run `go mod download` in the project with network access. ' if MISSING in done.stderr else ''
            found['issues'].append(dict(code='offline_modules', detail=advice + done.stderr.strip()[-2000:]))
            found['status'] = 'needs_action'
    return found


def _go(root, env, *arguments, timeout=600):
    return subprocess.run([executable_or_install('go'), *arguments], cwd=root, env=env, capture_output=True, text=True, timeout=timeout)


def _sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _unedited_copy(root):
    """Refuse a migration that would lose project changes inside the old framework copy."""
    copy, lock = root / OLD_COPY, root / OLD_LOCK
    if not copy.exists():
        return
    if copy.is_symlink() or not copy.is_dir():
        raise ValueError(f'{OLD_COPY} is not the folder framework-sync wrote; remove it yourself, then sync again')
    if not lock.is_file():
        raise ValueError(f'{OLD_LOCK} is missing, so edits in {OLD_COPY} cannot be ruled out; restore the lock, '
                         'or remove the copy yourself, then sync again')
    expected = {e['path']: e['sha256'] for e in json.loads(lock.read_text(encoding='utf-8'))['files']}
    changed = []
    for path in sorted(copy.rglob('*')):
        rel = path.relative_to(copy).as_posix()
        if path.name == '.DS_Store' or path.is_dir() and not path.is_symlink():
            continue
        if path.is_symlink() or rel not in expected or _sha(path) != expected[rel]:
            changed.append(rel)
    if changed:
        raise ValueError('The framework copy was edited in the project (' + ', '.join(changed[:5]) +
                         '); move the change into GREA or into the project\'s own packages, then sync again. Nothing was changed')


def _rewritten_imports(root):
    """Go files with the old import paths replaced and formatted again (the new path sorts elsewhere)."""
    gofmt, out = executable_or_install('gofmt', 'go'), {}
    for path in _text_files(root):
        if path.suffix != '.go':
            continue
        before = path.read_bytes()
        after = OLD_IMPORT.sub(lambda m: m[1] + MODULE, before.decode('utf-8'))
        if after.encode() == before:
            continue
        done = subprocess.run([gofmt], input=after.encode(), capture_output=True, timeout=60, env=go_environment())
        if done.returncode:
            raise ValueError(f'{path.relative_to(root).as_posix()} is not valid Go: ' + done.stderr.decode(errors='replace').strip()[-500:])
        out[path] = done.stdout
    return out


def _wire(root, framework):
    """Point go.mod and go.sum at the framework version. Returns the project requirements that were raised."""
    gomod = (root / 'go.mod').read_text(encoding='utf-8')
    current, wanted = requirements(gomod), requirements((framework['dir'] / 'go.mod').read_text(encoding='utf-8'))
    # Every module that provides an imported package must be listed in the main go.mod, and none may be older
    # than the framework requires. Newer versions the project chose stay.
    raised = {path: dict(before=current[path], after=version) for path, version in wanted.items()
              if path in current and _version_key(current[path]) < _version_key(version)}
    edits = [f'-droprequire={OLD_MODULE}', f'-dropreplace={OLD_MODULE}', f'-dropreplace={MODULE}',
             f'-require={MODULE}@{framework["version"]}',
             *(f'-require={path}@{version}' for path, version in wanted.items() if path not in current or path in raised)]
    done = _go(root, offline_environment(), 'mod', 'edit', *edits, timeout=60)
    if done.returncode:
        raise ValueError('go mod edit failed: ' + done.stderr.strip()[-2000:])
    path = root / 'go.sum'
    lines = set(path.read_text(encoding='utf-8').splitlines()) if path.is_file() else set()
    lines = {line for line in lines if line.strip() and line.split()[0] not in (MODULE, OLD_MODULE)}
    lines |= set((framework['dir'] / 'go.sum').read_text(encoding='utf-8').splitlines())
    lines |= {f'{MODULE} {framework["version"]} {framework["sum"]}', f'{MODULE} {framework["version"]}/go.mod {framework["goModSum"]}'}
    path.write_text('\n'.join(sorted(lines)) + '\n', encoding='utf-8', newline='\n')
    return raised


def sync(project, version=None, *, build=True):
    """Require the framework version this GREA carries (or `version`, when the Go module cache has it), migrating
    a project that still uses a framework copy. With build, compile the project offline and report the errors."""
    root = _project(project)
    gomod = (root / 'go.mod').read_text(encoding='utf-8')
    before, old, replaced = pins(gomod), _is_old(root, gomod), replacements(gomod)
    _unedited_copy(root)
    framework = provide(version)
    files = _rewritten_imports(root)
    touched = [root / 'go.mod', root / 'go.sum', *files]
    saved = {path: path.read_bytes() if path.is_file() else None for path in touched}
    try:
        raised = _wire(root, framework)
        for path, data in files.items():
            path.write_bytes(data)
    except BaseException:
        for path, data in saved.items():
            path.unlink(missing_ok=True) if data is None else path.write_bytes(data)
        raise
    if old:
        # Every file in the copy matched its lock, so nothing of the project is in it.
        if (root / OLD_COPY).is_dir():
            shutil.rmtree(root / OLD_COPY)
            if not any((root / OLD_COPY).parent.iterdir()):
                (root / OLD_COPY).parent.rmdir()
        (root / OLD_LOCK).unlink(missing_ok=True)
    result = dict(status='ok', project=str(root), module=MODULE, version=framework['version'], previousVersion=before['version'],
                  released=framework['released'], sum=framework['sum'], migrated=old,
                  rewrittenFiles=sorted(p.relative_to(root).as_posix() for p in files), raisedRequirements=raised,
                  droppedReplacement=before['replaced'] or (None if replaced.get(OLD_MODULE) == './' + OLD_COPY else replaced.get(OLD_MODULE)),
                  remainingOldPaths=_old_mentions(root), networkAccess='disabled')
    if not framework['released']:
        result['note'] = ('This GREA carries framework sources that are not a released version. The project builds where this version is '
                          'in the Go module cache; after the next GREA release, run framework-sync again to require the released version')
    if build:
        done = _go(root, offline_environment(GOFLAGS='-mod=readonly'), 'build', '-o', 'NUL' if os.name == 'nt' else '/dev/null', './...')
        errors = done.stderr.strip().splitlines()[-40:]
        if done.returncode == 0:
            result['build'] = dict(status='ok')
        elif MISSING in done.stderr:
            result['build'] = dict(status='not_run', missing=[line for line in errors if MISSING in line])
            result.update(status='partial', next='The framework version is set. Other Go modules are not in the module cache yet: run '
                                                 '`go mod download` in the project with network access, then framework-check')
        else:
            result['build'] = dict(status='failed', errors=errors)
            result.update(status='failed', next='The framework version is set; the project code does not compile against it yet. Fix the errors in build.errors')
    return result
