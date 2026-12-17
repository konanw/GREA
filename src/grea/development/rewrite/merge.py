"""Merge accepted rewrite items into the integration copy and apply the integration copy to the project."""
import contextlib
import hashlib
import json
import os
import posixpath
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path, PurePosixPath

from grea.host.files import file_lock
from grea.kernel.errors import fail

from . import measure, workspace

EXCLUDED = ':(exclude)GreaRewrite'
CHUNK_BYTES = 1024 * 1024


STRUCTURED = ('.json', '.asmdef', '.asmref')


class Unmergeable(Exception):
    pass


def structured_files(work):
    """Modified JSON records (export manifest, assembly definitions) are merged by structure, not by line:
    one-line JSON files and shared reference lists would otherwise conflict on every item."""
    workspace.git(work, 'add', '-A')
    rows = workspace.name_status(work, '--cached', 'HEAD', '--', '.', EXCLUDED)
    return sorted(path for status, path in rows if status == 'M' and path.endswith(STRUCTURED))


def patch(work, path):
    excluded = [':(exclude)' + p for p in structured_files(work)]
    diff = workspace.git(work, 'diff', '--cached', '--binary', '-M', 'HEAD', '--', '.', EXCLUDED, *excluded).stdout
    Path(path).write_text(diff, encoding='utf-8', newline="\n")
    return diff


class _Missing:
    """An absent key or list record, kept apart from a JSON null."""
    def __repr__(self):
        return '<missing>'


MISSING = _Missing()


def _key(value):
    if isinstance(value, dict) and isinstance(value.get('path'), str):
        return 'path:' + value['path']
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _same(a, b):
    """Equality that keeps JSON types apart (Python treats true == 1 and 1 == 1.0)."""
    if a is MISSING or b is MISSING:
        return a is b
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)


def _label(where, key):
    return f'{where}[{key[5:] if key.startswith("path:") else key}]'


def _index(values, where):
    """Elements by key; two records with the same path in one list cannot be merged safely."""
    index = {}
    for value in values:
        key = _key(value)
        if key in index and key.startswith('path:'):
            raise Unmergeable(f'{_label(where, key)} 重复的 path 记录')
        index[key] = value
    return index


def check_duplicates(value, where='$'):
    """Refuse lists that hold two records with one path anywhere in a document, before any shortcut skips them."""
    if isinstance(value, dict):
        for key, item in value.items():
            check_duplicates(item, f'{where}.{key}')
    elif isinstance(value, list):
        _index(value, where)
        for item in value:
            check_duplicates(item, _label(where, _key(item)))


def merge_values(base, ours, theirs, where='$'):
    """Three-way merge of JSON values. Objects merge key by key; lists merge as sets of elements, records with a
    "path" matched by path and merged field by field, keeping our order and appending their additions. Any value
    may be MISSING (absent). Edits of the same field on both sides, an edit against a removal, different additions
    under one key and a change of JSON type raise Unmergeable with the location instead of letting one side win."""
    if _same(theirs, base):
        return ours
    if _same(ours, base) or _same(ours, theirs):
        return theirs
    if base is MISSING:
        raise Unmergeable(f'{where} 两侧新增了不同的值')
    if isinstance(ours, dict) and isinstance(theirs, dict) and isinstance(base, dict):
        result = {}
        for key in list(ours) + [k for k in theirs if k not in ours]:
            merged = merge_values(base.get(key, MISSING), ours.get(key, MISSING), theirs.get(key, MISSING), f'{where}.{key}')
            if merged is not MISSING:
                result[key] = merged
        return result
    if isinstance(ours, list) and isinstance(theirs, list) and isinstance(base, list):
        before = _index(base, where)
        mine = _index(ours, where)
        after = _index(theirs, where)
        result, seen = [], set()
        for value in ours:
            key = _key(value)
            if key in seen:
                continue
            seen.add(key)
            merged = merge_values(before.get(key, MISSING), value, after.get(key, MISSING), _label(where, key))
            if merged is not MISSING:
                result.append(merged)
        for value in theirs:
            key = _key(value)
            if key in seen:
                continue
            seen.add(key)
            merged = merge_values(before.get(key, MISSING), mine.get(key, MISSING), value, _label(where, key))
            if merged is not MISSING:
                result.append(merged)
        return result
    if ours is MISSING or theirs is MISSING:
        raise Unmergeable(f'{where} 一侧删除、另一侧修改')
    raise Unmergeable(where)


def merge_documents(base, ours, theirs):
    """merge_values over whole parsed documents, refusing duplicate path records in any of the three first."""
    for document in (base, ours, theirs):
        if document is not MISSING:
            check_duplicates(document)
    return merge_values(base, ours, theirs)


SIDECARS = 'GreaRewrite/.baseline'


def resolution_note(integration, path):
    """GreaRewrite/.baseline/<path>.resolution.md: why a structured conflict kept a value different from the item's."""
    return Path(integration) / SIDECARS / (path + '.resolution.md')


def merge_structured(work, integration, folder):
    """Apply each modified JSON record of the item onto the integration copy. Returns [(path, message)] for the
    records that could not be merged; the item's version is kept beside the integration copy for the merge agent."""
    failed = []
    for path in structured_files(work):
        base = workspace.git(work, 'show', 'HEAD:' + path).stdout
        theirs = (Path(work) / path).read_text(encoding='utf-8')
        target = Path(integration) / path
        try:
            if not target.is_file():
                raise Unmergeable('集成副本已删除该文件，本项修改了它')
            ours = target.read_text(encoding='utf-8')
            merged = merge_documents(json.loads(base), json.loads(ours), json.loads(theirs))
        except (ValueError, Unmergeable) as error:
            keep = Path(integration) / SIDECARS / (path + '.theirs')
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text(theirs, encoding='utf-8', newline="\n")
            failed.append((path, f'{path}（{error}；本项的版本见 {SIDECARS}/{path}.theirs。解决后若最终取值与本项不同，'
                                 f'在 {SIDECARS}/{path}.resolution.md 写明理由）'))
            continue
        one_line = '\n' not in ours.strip()
        text = json.dumps(merged, ensure_ascii=False, separators=(',', ':')) if one_line else json.dumps(merged, ensure_ascii=False, indent=2)
        target.write_text(text + ('\n' if ours.endswith('\n') else ''), encoding='utf-8', newline="\n")
    return failed


def unresolved_structured(work, integration, paths):
    """Structured conflicts the merge agent left open: a record counts as resolved when merging the item's version
    into the current integration copy now changes nothing, or when a non-empty resolution note explains the choice."""
    open_paths = []
    for path in paths:
        note = resolution_note(integration, path)
        if note.is_file() and note.read_text(encoding='utf-8').strip():
            continue
        target = Path(integration) / path
        try:
            base = json.loads(workspace.git(work, 'show', 'HEAD:' + path).stdout)
            theirs = json.loads((Path(work) / path).read_text(encoding='utf-8'))
            current = json.loads(target.read_text(encoding='utf-8')) if target.is_file() else MISSING
            if _same(merge_documents(base, current, theirs), current):
                continue
        except (ValueError, Unmergeable):
            pass
        open_paths.append(path)
    return open_paths


def staged_changes(integration):
    """True when the integration copy differs from its HEAD outside the GreaRewrite folder."""
    workspace.git(integration, 'add', '-A')
    return bool(workspace.name_status(integration, '--cached', 'HEAD', '--', '.', EXCLUDED))


def conflicts(integration):
    """Files that still carry conflict markers; staging first clears git's unmerged entries."""
    workspace.git(integration, 'add', '-A')
    marked = []
    for _, path in workspace.name_status(integration, '--cached', 'HEAD'):
        text = measure.read(integration, path)
        if text and measure.MARKERS.search(text):
            marked.append(path)
    return sorted(marked)


def apply_patch(integration, patch_file):
    workspace.git(integration, 'update-index', '-q', '--refresh', check=False)
    result = workspace.git(integration, 'apply', '--3way', '--index', '--whitespace=nowarn', str(patch_file), check=False)
    return result.returncode == 0, (result.stderr or result.stdout)[-2000:]


def reset(integration):
    workspace.git(integration, 'reset', '--hard', '--quiet', 'HEAD')
    workspace.git(integration, 'clean', '-fdq')


def commit(integration, message):
    workspace.git(integration, 'add', '-A')
    workspace.git(integration, 'commit', '--quiet', '--allow-empty', '-m', message)
    return workspace.head(integration)


def problems(integration, settings=None):
    found = [f'冲突文件：{p}' for p in conflicts(integration)]
    if (settings or {}).get('profile') == 'go-server':
        from . import goserver
        gated = goserver.gate(integration)
        if not gated['ok']:
            found.append('合并后门禁未通过：' + '; '.join(gated['errors'][:10]))
        return found
    compiled = workspace.compile_work(integration)
    if not compiled['ok']:
        found.append('合并后编译未通过：' + '; '.join(compiled['errors'][:10]))
    return found


EXECUTABLE_BIT = os.name != 'nt'  # Windows files have none, so a project there cannot differ in it


def _identity(path):
    """Kind, executable bit and content of a project entry: 'link:<sha>', 'exec:<sha>', 'file:<sha>' or None."""
    path = Path(path)
    if path.is_symlink():
        return 'link:' + hashlib.sha256(os.fsencode(os.readlink(path).replace(os.sep, '/'))).hexdigest()
    if not path.is_file():
        return None
    kind = 'exec:' if EXECUTABLE_BIT and path.stat().st_mode & 0o111 else 'file:'
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(CHUNK_BYTES), b''):
            digest.update(chunk)
    return kind + digest.hexdigest()


def _entry_identity(mode, digest):
    kind = {'120000': 'link:', '100755': 'exec:' if EXECUTABLE_BIT else 'file:'}.get(mode, 'file:')
    return kind + digest


# State keys written only by apply; a running scheduler preserves them when it saves. writtenOverrides holds the
# identity apply wrote where it differs from the integration commit (managed-reference migrations), so the next
# apply accepts that content as the project's original instead of reporting it as edited by hand.
APPLY_STATE_KEYS = ('appliedCommit', 'applies', 'writtenOverrides')
WRITABLE_MODES = ('100644', '100755', '120000')


@contextlib.contextmanager
def state_lock(run):
    """Serializes every read-modify-write of state.json between the scheduler and rewrite-apply."""
    lock = Path(run) / 'state.lock'
    lock.touch(exist_ok=True)
    with file_lock(lock):
        yield


@contextlib.contextmanager
def _exclusive(lock, code, message):
    lock = Path(lock)
    lock.touch(exist_ok=True)
    try:
        with file_lock(lock, blocking=False):
            yield
    except BlockingIOError:
        fail(code, str(lock), message)


def _project_lock(project):
    """One lock per project path across every run directory, kept outside the project."""
    digest = hashlib.sha256(os.fsencode(str(project))).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / f'grea-rewrite-apply-{digest}.lock'


def _tree(repo, commit_id):
    """{path: (mode, object id)} of every blob, link or submodule in a commit, read with -z."""
    out = subprocess.run(['git', '-C', str(repo), 'ls-tree', '-r', '-z', '--full-tree', commit_id],
                         capture_output=True, check=True).stdout
    entries = {}
    for record in out.split(b'\0'):
        if record:
            meta, path = record.split(b'\t', 1)
            mode, _, oid = meta.decode().split(' ')
            entries[os.fsdecode(path)] = (mode, oid)
    return entries


def _blob_digests(repo, oids, staged, content_dir):
    """Hash Git objects in chunks, spooling the requested target contents under their SHA-256."""
    found = {}
    unique = dict.fromkeys(oids)
    if not unique:
        return found
    pending = content_dir / 'git-blob'
    # A file for the requests lets Git stream results without contending with a second pipe for input.
    with tempfile.TemporaryFile() as requests:
        requests.writelines((oid + '\n').encode('ascii') for oid in unique)
        requests.seek(0)
        with subprocess.Popen(['git', '-C', str(repo), 'cat-file', '--batch'],
                              stdin=requests, stdout=subprocess.PIPE) as process:
            try:
                for oid in unique:
                    header = process.stdout.readline().split()
                    if len(header) != 3:
                        fail('REWRITE_GIT', oid, 'object is missing from the integration repository')
                    remaining = int(header[2])
                    digest = hashlib.sha256()
                    with pending.open('wb') if oid in staged else contextlib.nullcontext() as output:
                        while remaining:
                            chunk = process.stdout.read(min(remaining, CHUNK_BYTES))
                            if not chunk:
                                fail('REWRITE_GIT', oid, 'truncated object from the integration repository')
                            digest.update(chunk)
                            if output is not None:
                                output.write(chunk)
                            remaining -= len(chunk)
                    if process.stdout.read(1) != b'\n':
                        fail('REWRITE_GIT', oid, 'invalid object terminator from git cat-file')
                    found[oid] = digest.hexdigest()
                    if oid in staged:
                        pending.replace(content_dir / found[oid])
                if process.wait():
                    fail('REWRITE_GIT', str(repo), 'git cat-file failed')
            finally:
                if process.poll() is None:
                    process.terminate()
    return found


class _Interrupted(Exception):
    def __init__(self, reason, path):
        super().__init__(reason)
        self.reason, self.path = reason, path


def apply(run, project, *, dry_run=False, expect_plan=None):
    """Copy one integration commit into the Unity project, from the commit applied last time (the plan baseline at
    first), so phases can be applied and verified in Unity one by one.

    The target commit is fixed when the call starts and every written byte, link and mode comes from that commit,
    never from the integration working tree a running scheduler may be editing. Every touched project file must still
    hold its previous content. For a Unity project the managed-reference assembly edits the new code needs are planned
    against the project as it will be. The preview returns every operation and a planSha256; passing it back as
    expect_plan refuses an apply whose operations differ from what was reviewed.

    Writing is a transaction in its own directory under the run: the operations and backups are recorded first, each
    file is checked against its expected original right before it is replaced, replaced atomically and read back.
    Any mismatch or failure restores every file already written and leaves the run state unchanged. One apply runs
    per run directory and per project at a time."""
    run, project = Path(run).resolve(), Path(project).resolve()
    with _exclusive(run / 'apply.lock', 'REWRITE_APPLY_ACTIVE', 'Another rewrite-apply is writing this run; wait for it to finish'):
        with _exclusive(_project_lock(project), 'REWRITE_APPLY_ACTIVE', 'Another rewrite-apply is writing this project; wait for it to finish'):
            with tempfile.TemporaryDirectory(prefix='grea-rewrite-content-') as folder:
                return _apply(run, project, dry_run, expect_plan, Path(folder))


def _overlay_source(path, target, deleted, project, content_dir, depth=0):
    """Resolve a planned file or link to its readable source within the project view."""
    mode, digest = target[path]
    source = content_dir / digest
    if mode != '120000':
        return source
    link = os.fsdecode(source.read_bytes())
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), link))
    if depth > 8 or link.startswith('/') or resolved == '..' or resolved.startswith('../'):
        return None
    if resolved in target:
        return _overlay_source(resolved, target, deleted, project, content_dir, depth + 1)
    current = project / resolved
    if resolved in deleted or current.is_symlink() or not current.is_file():
        return None
    return current


def _apply(run, project, dry_run, expect_plan, content_dir):
    plan = json.loads((run / 'plan.json').read_text(encoding='utf-8'))
    state_file = run / 'state.json'
    state = json.loads(state_file.read_text(encoding='utf-8'))
    integration = run / 'integration'
    if Path(plan['project']).resolve() != project:
        fail('REWRITE_PROJECT_MISMATCH', str(project), 'Apply to the project the plan was made from: ' + plan['project'])
    base = state.get('appliedCommit') or plan['baseCommit']
    overrides = dict(state.get('writtenOverrides') or {})
    target_commit = workspace.head(integration)
    if base == target_commit:
        return dict(status='ok', changes=0, appliedCommit=base, note='Nothing merged since the last apply')
    tree, base_tree = _tree(integration, target_commit), _tree(integration, base)
    folders_in_tree = {parent.as_posix() for path in tree for parent in PurePosixPath(path).parents}
    changes = workspace.name_status(integration, base, target_commit, '--', '.', EXCLUDED)
    # A folder .meta without its folder would be deleted by Unity; planned folder .meta files that were never
    # used stay out, and the ones whose folder now exists are added.
    changes = [(s, p) for s, p in changes if s == 'D' or not p.endswith('.meta') or p[:-5] in tree or p[:-5] in folders_in_tree]
    folders = sorted({parent.as_posix() for s, p in changes if s != 'D' for parent in PurePosixPath(p).parents
                      if len(parent.parts) > 1 and parent.parts[0] == 'Assets'})
    changes += [('A', d + '.meta') for d in folders if d + '.meta' in tree
                and not (project / (d + '.meta')).exists() and ('A', d + '.meta') not in changes]
    unusable = [p for s, p in changes if s != 'D' and (p not in tree or tree[p][0] not in WRITABLE_MODES)]
    if unusable:
        return dict(status='blocked', reason='target commit entries are neither files nor links', paths=unusable[:20])
    unity = 'go.mod' not in tree
    targets = {p: tree[p] for s, p in changes if s != 'D'}
    target_oids = dict.fromkeys(oid for _, oid in targets.values())
    original_oids = [base_tree[p][1] for s, p in changes if s != 'A' and p in base_tree and not overrides.get(p)]
    staged_oids = target_oids if unity or not dry_run else ()
    digests = _blob_digests(integration, [*target_oids, *original_oids], staged_oids, content_dir)
    target = {p: (mode, digests[oid]) for p, (mode, oid) in targets.items()}
    # An addition (including a folder .meta held back until its folder exists) expects no file in the project.
    original = {p: overrides.get(p) or _entry_identity(base_tree[p][0], digests[base_tree[p][1]])
                for s, p in changes if s != 'A' and p in base_tree}

    # Files the project already holds in their final form (adopted by hand or by an earlier tool step that was
    # mirrored into the integration copy) need no write and no baseline check.
    current = {p: _identity(project / p) for _, p in changes}
    def current_already(status, path):
        return current[path] is None if status == 'D' else current[path] == _entry_identity(*target[path])
    already = {p for s, p in changes if current_already(s, p)}
    changes = [(s, p) for s, p in changes if p not in already]
    stale = [p for s, p in changes if current[p] != original.get(p)]
    if stale:
        return dict(status='blocked', reason='project files changed since the plan', stale=stale[:50], staleCount=len(stale))

    edits, serialized = {}, None
    if unity:
        # Types the code moved into another assembly keep loading from scenes and prefabs.
        from . import serialized_types
        deleted = {p for s, p in changes if s == 'D'}
        overlay = {p: (None if s == 'D' else _overlay_source(p, target, deleted, project, content_dir)) for s, p in changes}
        planned = serialized_types.plan(project, overlay, content_dir=None if dry_run else content_dir)
        edits = {e['path']: e for e in planned['edits']}
        serialized = serialized_types.summary(planned, True)

    operations = []
    for status, path in changes:
        if status == 'D':
            operations.append(dict(path=path, action='delete', reason='git-D', before=current[path], after=None))
            continue
        mode, digest = target[path]
        migrated = path in edits and mode != '120000'
        if migrated:
            digest = edits[path]['after']
        operations.append(dict(path=path, action='link' if mode == '120000' else 'write', mode=mode,
                               reason='git-' + status + ('+serialized' if migrated else ''),
                               before=current[path], after=_entry_identity(mode, digest), source=content_dir / digest))
    changed = {p for _, p in changes}
    for path, edit in sorted(edits.items()):
        if path in changed:
            continue
        before = _identity(project / path)
        if before is None or before[5:] != edit['before']:
            return dict(status='blocked', reason='asset files changed while the apply was planned', stale=[path], staleCount=1)
        kind = before[:5]
        operations.append(dict(path=path, action='write', mode='100755' if kind == 'exec:' else '100644', reason='serialized',
                               before=before, after=kind + edit['after'], source=content_dir / edit['after']))
    listing = [{k: op[k] for k in ('path', 'action', 'reason', 'before', 'after')} for op in operations]
    plan_sha = hashlib.sha256(json.dumps(dict(project=str(project), fromCommit=base, appliedCommit=target_commit,
                                              operations=listing), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    counts = {s: sum(1 for c, _ in changes if c == s) for s in 'AMD'}
    counts['serializedOnly'] = sum(1 for op in operations if op['reason'] == 'serialized')
    if dry_run:
        serialized = dict(serialized, dryRun=True) if serialized else None
        return dict(status='ok', dryRun=True, fromCommit=base, appliedCommit=target_commit, planSha256=plan_sha,
                    changes=len(changes), alreadyCurrent=len(already), counts=counts, serializedTypes=serialized,
                    operations=listing)
    if expect_plan and expect_plan != plan_sha:
        return dict(status='blocked', reason='the apply differs from the reviewed preview', expected=expect_plan,
                    planSha256=plan_sha, fromCommit=base, appliedCommit=target_commit)

    transaction = run / f'apply-{time.strftime("%Y%m%d-%H%M%S")}-{uuid.uuid4().hex[:8]}'
    transaction.mkdir()
    backup = transaction / 'backup'
    for op in operations:
        source = project / op['path']
        if op['before'] is not None:
            (backup / op['path']).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, backup / op['path'], follow_symlinks=False)
    journal = dict(status='prepared', project=str(project), fromCommit=base, appliedCommit=target_commit,
                   planSha256=plan_sha, backup=str(backup), operations=listing)
    (transaction / 'journal.json').write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    done = []
    try:
        with (transaction / 'progress.log').open('a', encoding='utf-8', newline="\n") as progress:
            for op in operations:
                path = project / op['path']
                if _identity(path) != op['before']:
                    raise _Interrupted('project file changed during the apply', op['path'])
                _write(path, op)
                done.append(op)
                if _identity(path) != op['after']:
                    raise _Interrupted('written file does not read back as planned', op['path'])
                progress.write(op['path'] + '\n')
                progress.flush()
    except (_Interrupted, OSError) as error:
        restored = _rollback(project, backup, done)
        reason, path = (error.reason, error.path) if isinstance(error, _Interrupted) else (f'write failed: {error}', getattr(error, 'filename', None))
        journal.update(status='rolled-back', reason=reason, path=str(path) if path else None, restored=restored)
        (transaction / 'journal.json').write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        return dict(status='blocked', reason=reason, path=str(path) if path else None, restored=restored,
                    journal=str(transaction / 'journal.json'), fromCommit=base, appliedCommit=target_commit)

    receipt = dict(status='ok', project=str(project), fromCommit=base, appliedCommit=target_commit, planSha256=plan_sha,
                   serializedTypes=dict(serialized, dryRun=False) if serialized else None,
                   backup=str(backup), changes=[dict(status=s, path=p) for s, p in changes], operations=listing,
                   alreadyCurrent=len(already), counts=counts,
                   next=('Open the project in Unity, let it import, then run the field and call probes against the baseline.'
                         if unity else
                         'Run the gate (go build, vet, test) and the end-to-end scenario in the project, then commit.'))
    (transaction / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    journal['status'] = 'applied'
    (transaction / 'journal.json').write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    with state_lock(run):
        state = json.loads(state_file.read_text(encoding='utf-8'))
        written = dict(state.get('writtenOverrides') or {})
        for op in operations:
            target_entry = target.get(op['path'])
            if op['after'] is not None and (target_entry is None or op['after'] != _entry_identity(*target_entry)):
                written[op['path']] = op['after']
            else:
                written.pop(op['path'], None)
        state['writtenOverrides'] = written
        state['appliedCommit'] = target_commit
        state.setdefault('applies', []).append(dict(fromCommit=base, toCommit=target_commit, receipt=str(transaction / 'receipt.json')))
        temporary = run / 'state.json.apply.tmp'
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        os.replace(temporary, state_file)
    return dict(receipt, report=str(transaction / 'receipt.json'), changes=len(changes))


def _write(path, op):
    """Replace one project entry atomically: a temporary sibling is written, given its mode and renamed over."""
    if op['action'] == 'delete':
        if path.is_symlink() or path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.grea-apply-{uuid.uuid4().hex[:8]}')
    try:
        if op['action'] == 'link':
            # Git stores link targets with forward slashes, which Windows does not resolve.
            target = os.fsdecode(op['source'].read_bytes()).replace('/', os.sep)
            os.symlink(target, temporary, target_is_directory=(path.parent / target).is_dir())
        else:
            shutil.copyfile(op['source'], temporary)
            temporary.chmod(0o755 if op['mode'] == '100755' else 0o644)
        os.replace(temporary, path)
    finally:
        if temporary.is_symlink() or temporary.exists():
            temporary.unlink()


def _rollback(project, backup, done):
    """Put back every entry an interrupted apply touched: backed-up originals are restored, new entries removed."""
    restored = []
    for op in reversed(done):
        path, saved = project / op['path'], backup / op['path']
        if path.is_symlink() or path.exists():
            path.unlink()
        if saved.is_symlink() or saved.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            if saved.is_symlink():
                os.symlink(os.readlink(saved), path)
            else:
                shutil.copy2(saved, path)
        restored.append(op['path'])
    return restored
