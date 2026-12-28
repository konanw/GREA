"""Stage Unity source evidence and resume interrupted candidate publication."""
import os
import re
import shutil
import unicodedata
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from uuid import uuid4

from grea.host.files import lock_descriptor, private_directory, publish_directory
from grea.recovery.io import encoded, inside, load, read, safe, sha
from grea.recovery.layout.standard import analysis_rel, find_analysis
from grea.recovery.providers.assetripper import TARGET_VERSION, fingerprint
from grea.recovery.sources.compiled import fail
from grea.recovery.sources.containers import relative
from grea.recovery.unity.unity_payloads import load_typed, validate_payloads
from grea.kernel.unity_version import UNITY_EDITOR

_MANIFEST = 'recovery-manifest.json'
_JOURNAL = 'freeze-journal.json'
_STAGE = '.freeze-stage'
_LEGACY_SCRATCH = '.grea-bulk-freeze-pending'
_WORKSPACE_PREFIX = '.grea-freeze-transaction-'
_RECEIPT = 'freeze-result.json'
_LIMIT = 128 * 1024**2
_TEXTURES = 'SourceRecovery/TextureCache/'
_HANDOFF = 'Docs/BULK-INITIAL-HANDOFF.md'
_LEDGERS = ('initial-handoff.json', 'full-input-disposition.json', 'all-texture-inputs.json')
_HANDOFF_TEXT = f"""# Editable Unity6 initial handoff

Start with Analysis/Tasks/initial-handoff.json, full-resource-handoff.json, full-input-disposition.json and code-evidence-handoff.json.
Every frozen original source file and acquired texture has retained byte/hash evidence; unused textures remain raw inputs. Retained archives, schema copies and metadata declarations are not extra native assets.
Assets contains what the prepared candidate held: the native resources that the ledger counts, signed-format source media and only proven nonempty schema C# fields. SourceRecovery retains original packages/code, all typed resource shards and named metadata declaration drafts; no method body is claimed implemented.
Large source Font.m_FontData and AssetBundle.m_PreloadTable may use UnityArrayChunks descriptors. All sealed chunks are under Analysis/Evidence/typed-data/ beside the typed JSON; preserve this complete closure. Ordinary references list inline PPtrs, while streamed table references must be read from their ordered, endian-tagged chunks. The typed document records parseLimits and parseUsage. These are development evidence, not a Player interpreter.
Exact source container paths map only to unique exported asset paths/GUIDs; unresolved mappings/references are explicit. Do not reuse by first matching name. Sprite localIDs/importer/Editor compilation and save/reload have not run for this candidate.
Texture inputs that could not be had, for example after HTTP 404, are named in all-texture-inputs.json; references to them stay unresolved and no placeholder pixels were fabricated. Source containers remain unchanged.
Runtime numeric configuration must use UTF-8 JSON as the sole editable source and be parsed at runtime. Raw binary/config evidence is retained; implement typed loaders without silent fallback before gameplay acceptance.
Open in Unity {UNITY_EDITOR} for development; this is an initial recovery project with missing dependency/field/runtime work. Editor, Player, visuals and gameplay remain separate unrun gates.
"""
_AGENTS_NOTE = "\nStart bulk development with Docs/BULK-INITIAL-HANDOFF.md. Formal runtime numeric data is UTF-8 JSON as sole editable source; parse it at runtime. Raw source/config evidence is immutable, and unavailable logic is an explicit TODO.\n"


def _check(condition, location, message, code='UNITY_BULK_FREEZE_INVALID'):
    if not condition:
        fail(code, str(location), message)


def _document(raw):
    return load(raw, max_nodes=16_000_000, max_depth=128)


def _field(document, name, check, location):
    value = document.get(name) if isinstance(document, dict) else None
    _check(check(value), location, 'Invalid or missing field: ' + name)
    return value


def _list(document, name, location):
    return _field(document, name, lambda value: isinstance(value, list), location)


def _string(document, name, location):
    return _field(document, name, lambda value: isinstance(value, str) and bool(value), location)


def _count(document, name, location):
    return _field(document, name, lambda value: type(value) is int and value >= 0, location)


def _digest(document, location):
    return _field(document, 'sha256',
                  lambda value: isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value), location)


def _matches(path, row):
    return (not path.is_symlink() and path.is_file() and path.stat().st_size == row['bytes']
            and fingerprint(path) == row['sha256'])


def _identity(raw):
    return dict(bytes=len(raw), sha256=sha(raw))


def _path_key(relative_path):
    return unicodedata.normalize('NFC', relative_path).casefold()


def _destinations(root, paths):
    """Reject occupied paths, file parents, and colliding staged paths before publishing."""
    existing = {_path_key(p.relative_to(root).as_posix()): p.relative_to(root).as_posix()
                for p in root.rglob('*')}
    planned = {_path_key(rel) for rel in paths}
    parents = {}
    _check(len(planned) == len(paths), root, 'Duplicate freeze destination', 'UNITY_BULK_FREEZE_EXISTS')
    for rel in paths:
        target = inside(root, rel)
        _check(not target.exists() and _path_key(rel) not in existing, rel,
               'No existing frozen/manual handoff overwritten', 'UNITY_BULK_FREEZE_EXISTS')
        for parent in PurePosixPath(rel).parents:
            if parent == PurePosixPath('.'):
                break
            name = parent.as_posix()
            key = _path_key(name)
            path = root / name
            _check(key not in planned and existing.get(key, name) == name
                   and parents.setdefault(key, name) == name
                   and (not path.exists() or path.is_dir()), rel,
                   'Freeze destination has a conflicting parent', 'UNITY_BULK_FREEZE_EXISTS')


def _check_output(out, inputs):
    for item in inputs:
        _check(not (out.is_relative_to(item) or item.is_relative_to(out)), out,
               'Output overlaps an input', 'OUTPUT_OVERLAP')


def _summary(root, expected, named, payloads, originals, textures, additions):
    path = find_analysis(root, 'full-resource-handoff.json')
    resources = _document(read(path, max_bytes=_LIMIT))
    native = _list(resources, 'nativeFiles', path)
    mappings = _list(resources, 'sourceToTarget', path)
    mapped = 0
    for row in mappings:
        _check(isinstance(row, dict) and 'target' in row, path, 'Missing resource mapping target')
        target = row['target']
        _check(target is None or isinstance(target, dict), path, 'Invalid resource mapping target')
        mapped += target is not None
    named_path = find_analysis(root, 'code-evidence-handoff.json')
    types = _list(named, 'types', named_path)
    return dict(
        schemaVersion=1, status='editable-initial', previousManifestSha256=expected,
        targetVersion=TARGET_VERSION, originalInputFiles=len(originals), acquiredTextureFiles=len(textures),
        newlyRetainedUnusedTextures=len(additions), nativeResourceFiles=len(native),
        uniqueNativeGuids=_count(resources, 'uniqueNativeGuids', path),
        uniqueNativeContentHashes=len({_digest(row, path) for row in native}),
        nativeGuidPending=_count(resources, 'nativeFilesWithoutGuid', path),
        duplicateNativeGuids=len(_list(resources, 'duplicateNativeGuids', path)),
        sourceObjects=_count(resources, 'sourceObjects', path),
        unparsedSourceObjects=_count(resources, 'unparsedSourceObjects', path),
        mappedOriginalEntries=mapped, unmappedOriginalEntries=len(mappings) - mapped,
        metadataTypesIndexed=len(types),
        metadataDraftFiles=sum(_string(row, 'status', named_path) == 'declaration-draft' for row in types),
        declaredMethods=_count(named, 'declaredMethods', named_path),
        declaredFields=_count(named, 'declaredFields', named_path), implementedMethods=0,
        validation=dict(editor='not_run', player='not_run', visual='not_run', business='not_run'),
        rawCopiesNotNativeAssets=True, typedPayloadChunks=len(payloads),
        typedPayloadBytes=sum(row['bytes'] for row in payloads.values()),
        unresolvedAssetGuids=len(_list(resources, 'unresolvedAssetGuids', path))
        if 'unresolvedAssetGuids' in resources else 0,
        unresolvedAssetReferences=_count(resources, 'unresolvedAssetReferences', path)
        if 'unresolvedAssetReferences' in resources else 0,
    )


def _preflight(root, pool_path, source_manifest, source_root, out, expected):
    from grea.recovery.unity.unity_native import owned

    actual, files = owned(root)
    _check(actual == expected, root, 'Exact complete owned source candidate required',
           'UNITY_BULK_FREEZE_CHANGED')
    manifest_raw = read(root / _MANIFEST, max_bytes=_LIMIT)
    _check(sha(manifest_raw) == expected, root, 'Original manifest changed', 'UNITY_BULK_FREEZE_CHANGED')
    previous = {row['path']: row for row in files}
    agents_raw = read(root / 'AGENTS.md', max_bytes=_LIMIT) if 'AGENTS.md' in previous else None
    if agents_raw is not None:
        _check(sha(agents_raw) == previous['AGENTS.md']['sha256'], root, 'Original AGENTS.md changed')

    payloads = {}
    typed = find_analysis(root, 'unity-typed-objects.json')
    for path in [typed, *sorted(typed.parent.glob('dependency-typed-*.json'))]:
        for row in validate_payloads(typed.parent, load_typed(path)):
            payloads[row['path']] = row
    named = _document(read(find_analysis(root, 'code-evidence-handoff.json'), max_bytes=_LIMIT))
    source_raw, pool_raw = read(source_manifest), read(pool_path)
    source, pool = load(source_raw), load(pool_raw)
    source_sha, pool_sha = sha(source_raw), sha(pool_raw)
    retained = {}
    for row in files:
        if row['path'].startswith('SourceRecovery/'):
            retained.setdefault(row['sha256'], []).append(row['path'])

    textures, additions, seen = [], {}, set()
    for row in _list(pool, 'files', pool_path):
        logical = relative(_string(row, 'logicalPath', pool_path))
        _check(_path_key(logical) not in seen, logical, 'Duplicate texture destination',
               'UNITY_BULK_FREEZE_EXISTS')
        seen.add(_path_key(logical))
        path = safe(pool_path.parent / _string(row, 'path', pool_path))
        identity = dict(bytes=_count(row, 'bytes', pool_path), sha256=_digest(row, pool_path))
        _check_output(out, [path])
        _check(_matches(path, identity), logical, 'Frozen cache changed', 'UNITY_BULK_TEXTURE_CHANGED')
        rel = _TEXTURES + logical
        target = inside(root, rel)
        if target.exists():
            _check(rel in previous and _matches(target, identity), target, 'Preserved raw texture changed',
                   'UNITY_BULK_TEXTURE_TARGET_CHANGED')
            disposition = 'already-retained'
        else:
            additions[rel] = (path, identity)
            disposition = 'unreferenced-raw-retained'
        retained.setdefault(identity['sha256'], []).append(rel)
        textures.append(dict(logicalPath=logical, path=rel, disposition=disposition, **identity))

    originals = []
    for row in _list(source, 'files', source_manifest):
        rel = _string(row, 'path', source_manifest)
        path = inside(source_root, rel)
        identity = dict(bytes=_count(row, 'bytes', source_manifest), sha256=_digest(row, source_manifest))
        _check(row.get('status') == 'frozen' and _matches(path, identity), rel,
               'Original frozen source changed', 'UNITY_BULK_SOURCE_CHANGED')
        candidates = sorted(set(retained.get(identity['sha256'], [])))
        _check(candidates, rel, 'No exact retained original byte evidence in project',
               'UNITY_BULK_INPUT_NOT_RETAINED')
        originals.append(dict(sourcePath=rel, sourceRole=_string(row, 'role', source_manifest),
                              evidencePaths=candidates, disposition='original-bytes-retained',
                              nativeAssetCount='separate-resource-ledger', **identity))

    summary = _summary(root, expected, named, payloads, originals, textures, additions)
    ledgers = [analysis_rel(root, name) for name in _LEDGERS]
    new_paths = [*additions, *ledgers, _HANDOFF, _LEGACY_SCRATCH]
    if agents_raw is None:
        new_paths.append('AGENTS.md')
    _destinations(root, new_paths)
    documents = dict(zip(ledgers, (
        encoded(summary),
        encoded(dict(schemaVersion=1, originalManifestSha256=source_sha, files=originals,
                     sourceCodeExecuted=False)),
        encoded(dict(schemaVersion=1, manifestSha256=pool_sha, files=textures)),
    )))
    documents[_HANDOFF] = _HANDOFF_TEXT.replace('\n', os.linesep).encode('utf-8')
    documents['AGENTS.md'] = (agents_raw or b'') + _AGENTS_NOTE.replace('\n', os.linesep).encode('utf-8')
    preview = dict(sourceFiles=len(originals), textureInputs=len(textures),
                   additionalRawCopies=len(additions), sourceManifestSha256=source_sha)
    writes = [dict(path=rel, **identity) for rel, (_, identity) in additions.items()]
    writes.extend(dict(path=rel, bytes=len(raw), sha256=sha(raw)) for rel, raw in documents.items())
    manifest = encoded(_project_manifest(_document(manifest_raw), writes, summary))
    _check(len(manifest) <= _LIMIT, out, 'Frozen manifest exceeds byte budget')
    load(manifest, max_nodes=8_000_000)  # the strict candidate reader must be able to read it
    inputs = _input_digests(expected, source_sha, pool_sha)
    return manifest_raw, agents_raw, additions, documents, preview, writes, manifest, inputs


def _project_manifest(original, writes, summary):
    files = {row['path']: {key: row[key] for key in ('path', 'bytes', 'sha256')}
             for row in original['files']}
    files.update((row['path'], row) for row in writes)
    return dict(original, files=[files[rel] for rel in sorted(files, key=Path)], bulkInitialHandoff=summary)


def _input_digests(candidate, source, pool):
    return dict(candidateManifestSha256=candidate, sourceManifestSha256=source,
                textureCacheManifestSha256=pool)


def _workspace(root, transaction):
    return inside(root.parent, _WORKSPACE_PREFIX + transaction)


@contextmanager
def _attempt(parent, prefix):
    directory = private_directory(parent, prefix)
    yield directory
    # Publication moves owned entries out. Leave all entries intact if the
    # attempt stopped on a collision or otherwise left files to inspect.
    if not any(directory.iterdir()):
        directory.rmdir()


def _write_staged(path, raw):
    with path.open('xb') as stream:
        stream.write(raw)


def _copy_staged(source, target):
    with source.open('rb') as reader, target.open('xb') as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)
    shutil.copystat(source, target)


def _prepare_output(root, out, request, plan):
    manifest_raw, agents_raw, additions, documents, preview, writes, manifest, inputs = plan
    transaction = uuid4().hex
    workspace = _workspace(root, transaction)
    journal = encoded(dict(schemaVersion=2, request=request, transactionId=transaction, writes=writes,
                           manifestSha256=sha(manifest), inputDigests=inputs))
    _check_output(workspace, [out, root])
    _check(root.parent.stat().st_dev == root.stat().st_dev, root,
           'Freeze workspace and candidate must be on the same volume')
    out.parent.mkdir(parents=True, exist_ok=True)
    with (_attempt(out.parent, f'.freeze-{transaction}-') as directory,
          _attempt(root.parent, f'.freeze-{transaction}-') as local):
        prepared = directory / 'output'
        prepared.mkdir()
        files = local / 'files'
        files.mkdir(mode=0o700)
        stage = files / _STAGE
        stage.mkdir()
        _write_staged(files / 'owner', sha(journal).encode('ascii'))
        _write_staged(prepared / _JOURNAL, journal)
        _write_staged(prepared / 'original-recovery-manifest.json', manifest_raw)
        if agents_raw is not None:
            _write_staged(prepared / 'original-AGENTS.md', agents_raw)
        _write_staged(prepared / 'input-preview.json', encoded(preview))
        for rel, (source, identity) in additions.items():
            target = stage / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_staged(source, target)
            _check(_matches(target, identity), source, 'Texture changed during staging',
                   'UNITY_BULK_TEXTURE_CHANGED')
        for rel, raw in documents.items():
            target = stage / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_staged(target, raw)
        _write_staged(stage / _MANIFEST, manifest)
        # Stage on the candidate volume first. A crash before the journal is
        # published never authorizes a subsequent transaction to use these files.
        publish_directory(files, workspace)
        publish_directory(prepared, out)


def _open_workspace(root, out, journal, raw):
    legacy = journal['schemaVersion'] == 1
    transaction = sha(raw + os.fsencode(out))[:32] if legacy else _field(
        journal, 'transactionId', lambda value: isinstance(value, str) and re.fullmatch('[0-9a-f]{32}', value),
        out / _JOURNAL)
    workspace = _workspace(root, transaction)
    _check_output(workspace, [out, root])
    owner = sha(raw).encode('ascii')
    if legacy and not workspace.exists():
        if os.path.lexists(out / _RECEIPT):
            return workspace, inside(out, _STAGE)
        with _attempt(root.parent, f'.freeze-{transaction}-') as local:
            prepared = local / 'files'
            prepared.mkdir(mode=0o700)
            _write_staged(prepared / 'owner', owner)
            publish_directory(prepared, workspace)
    owner_path = inside(workspace, 'owner')
    _check(owner_path.is_file() and read(owner_path, max_bytes=64) == owner, workspace,
           'Freeze workspace does not belong to this journal', 'UNITY_BULK_FREEZE_EXISTS')
    return workspace, inside(out if legacy else workspace, _STAGE)


def _check_displaced(displaced, target, original):
    if not _matches(displaced, original):
        if not os.path.lexists(target):
            # A writer may have changed the target between verification and
            # capture. Restore that version only if the name is still free.
            publish_directory(displaced, target)
        fail('UNITY_BULK_FREEZE_CHANGED', str(target), f'Original file changed during freeze (capture: {displaced})')


def _publish_file(source, target, identity, workspace, *, original=None):
    _check(_matches(source, identity), source, 'Staged freeze file changed or is missing')
    target.parent.mkdir(parents=True, exist_ok=True)
    _check(workspace.stat().st_dev == target.parent.stat().st_dev, target,
           'Freeze workspace and candidate target must be on the same volume')
    if original is not None:
        displaced = inside(workspace, 'original-' + target.name)
        if not os.path.lexists(displaced):
            _check(_matches(target, original), target, 'Original file changed before freeze publication',
                   'UNITY_BULK_FREEZE_CHANGED')
            # Validate the actual entry moved away from the live pathname. Keep
            # it, including any subsequent writes through an already-open handle.
            publish_directory(target, displaced)
        _check_displaced(displaced, target, original)

    if source.stat().st_dev == target.parent.stat().st_dev:
        publish_directory(source, target)
    else:
        # Only legacy journals stage under the output directory, which can be on
        # another volume. A fresh private attempt never reuses a partial copy.
        with _attempt(workspace, '.copy-') as directory:
            local = directory / identity['sha256']
            _copy_staged(source, local)
            _check(_matches(local, identity), local, 'Staged freeze copy changed')
            publish_directory(local, target)


def _saved_inputs(journal, root, stage, writes, expected):
    if journal['schemaVersion'] == 2:
        inputs = journal.get('inputDigests')
        keys = _input_digests(None, None, None)
        _check(isinstance(inputs, dict) and inputs.keys() == keys.keys()
               and inputs['candidateManifestSha256'] == expected, stage, 'Invalid freeze input digests')
        for value in inputs.values():
            _digest({'sha256': value}, stage)
        return inputs

    digests = []
    for name, field in zip(_LEDGERS[1:], ('originalManifestSha256', 'manifestSha256')):
        rel = analysis_rel(root, name)
        path = inside(stage, rel)
        if not path.exists():
            path = inside(root, rel)
        raw = read(path, max_bytes=_LIMIT)
        _check(_identity(raw) == {key: writes[rel][key] for key in ('bytes', 'sha256')}, path,
               'Staged freeze ledger changed')
        digests.append(_digest({'sha256': _document(raw).get(field)}, path))
    return _input_digests(expected, *digests)


def _publish(root, out, request, *, replayed):
    from grea.recovery.unity.unity_native import owned

    journal_path = inside(out, _JOURNAL)
    _check(journal_path.is_file(), out, 'Use a fresh candidate directory', 'OUTPUT_EXISTS')
    raw = read(journal_path, max_bytes=_LIMIT)
    journal = _document(raw)
    _check(isinstance(journal, dict) and journal.get('schemaVersion') in (1, 2)
           and journal.get('request') == request, out,
           'Freeze output belongs to a different request', 'OUTPUT_EXISTS')
    legacy = journal['schemaVersion'] == 1
    scratch = root / _LEGACY_SCRATCH
    _check(not os.path.lexists(scratch), scratch, 'Unowned freeze scratch path', 'UNITY_BULK_FREEZE_EXISTS')
    workspace, stage = _open_workspace(root, out, journal, raw)
    expected, updated = request['expectedManifestSha256'], _digest(
        {'sha256': journal.get('manifestSha256')}, journal_path)
    original_raw = read(inside(out, 'original-recovery-manifest.json'), max_bytes=_LIMIT)
    original_identity = _identity(original_raw)
    _check(original_identity['sha256'] == expected, out, 'Original manifest backup changed')
    original = _document(original_raw)
    before = {row['path']: row for row in original['files']}

    manifest_path = inside(root, _MANIFEST)
    manifest_backup = inside(workspace, 'original-' + _MANIFEST)
    if manifest_path.exists():
        current = sha(read(manifest_path, max_bytes=_LIMIT))
        _check(current in (expected, updated), root, 'Candidate manifest changed', 'UNITY_BULK_FREEZE_CHANGED')
    else:
        _check(os.path.lexists(manifest_backup), root, 'Candidate manifest is missing', 'UNITY_BULK_FREEZE_CHANGED')
        _check_displaced(manifest_backup, manifest_path, original_identity)
        current = None  # interrupted after safely capturing the original
    new_raw = read(manifest_path if current == updated else inside(stage, _MANIFEST), max_bytes=_LIMIT)
    new_identity = _identity(new_raw)
    _check(new_identity['sha256'] == updated, out, 'Staged freeze manifest changed')
    manifest = _document(new_raw)
    summary = manifest['bulkInitialHandoff']
    writes = _list(journal, 'writes', journal_path)
    pending = {}
    fixed_paths = {_HANDOFF, 'AGENTS.md', *(analysis_rel(root, name) for name in _LEDGERS)}
    for row in writes:
        rel = relative(_string(row, 'path', journal_path))
        _count(row, 'bytes', journal_path)
        _digest(row, journal_path)
        _check((rel in fixed_paths or rel.startswith(_TEXTURES)) and rel not in pending
               and (rel == 'AGENTS.md' or rel not in before), rel, 'Unexpected freeze journal destination')
        pending[rel] = row
    _check(fixed_paths <= pending.keys() and summary['previousManifestSha256'] == expected
           and manifest == _project_manifest(original, writes, summary), out,
           'Journal does not describe the frozen manifest')
    if 'AGENTS.md' in before:
        _check(_matches(inside(out, 'original-AGENTS.md'), before['AGENTS.md']), out,
               'Original text backup changed')

    receipt = inside(out, _RECEIPT)
    result = dict(status='frozen-initial', candidate=str(root), manifestSha256=updated,
                  files=len(manifest['files']), bytes=sum(row['bytes'] for row in manifest['files']),
                  summary=summary)
    if current == updated:
        _check(owned(root)[0] == updated, root, 'Published candidate changed')
        if not legacy:
            for rel in (*pending, _MANIFEST):
                _check(not os.path.lexists(inside(stage, rel)), rel,
                       'Freeze destination already exists while its staged file is still pending',
                       'UNITY_BULK_FREEZE_EXISTS')
    if receipt.exists():
        saved = load(read(receipt))
        if isinstance(saved, dict) and type(saved.get('replayed')) is bool:
            result.update(replayed=saved['replayed'], inputDigests=_saved_inputs(journal, root, stage, pending, expected))
        _check(current == updated and saved == result and (legacy or 'replayed' in result), receipt,
               'Freeze result changed')
        return saved

    old_receipt_stage = stage / 'result.pending'
    if legacy and os.path.lexists(old_receipt_stage):
        _check(read(old_receipt_stage) == encoded(result), old_receipt_stage,
               'Unowned legacy receipt staging file', 'UNITY_BULK_FREEZE_EXISTS')
    result.update(replayed=replayed, inputDigests=_saved_inputs(journal, root, stage, pending, expected))

    if current != updated:
        remaining = set(before)
        for path in root.rglob('*'):
            path = safe(path)
            if path == manifest_path or path.is_dir():
                continue
            rel = path.relative_to(root).as_posix()
            if rel in pending and _matches(path, pending[rel]):
                _check(legacy or not os.path.lexists(inside(stage, rel)), path,
                       'Freeze destination already exists while its staged file is still pending',
                       'UNITY_BULK_FREEZE_EXISTS')
                del pending[rel]
            else:
                _check(rel in before and _matches(path, before[rel]), path,
                       'Unexpected candidate modification during freeze', 'UNITY_BULK_FREEZE_CHANGED')
            remaining.discard(rel)
        agents_backup = inside(workspace, 'original-AGENTS.md')
        if 'AGENTS.md' in remaining and os.path.lexists(agents_backup):
            _check_displaced(agents_backup, root / 'AGENTS.md', before['AGENTS.md'])
            remaining.remove('AGENTS.md')
        _check(not remaining, root, 'Original candidate files are missing', 'UNITY_BULK_FREEZE_CHANGED')
        _check(workspace.stat().st_dev == root.stat().st_dev, workspace,
               'Freeze workspace and candidate must be on the same volume')
        _destinations(root, [rel for rel in pending if rel not in before])
        for rel, row in pending.items():
            _check(_matches(inside(stage, rel), row), rel, 'Staged freeze file changed or is missing')
        for rel, row in pending.items():
            _publish_file(inside(stage, rel), inside(root, rel), row, workspace, original=before.get(rel))
        _publish_file(inside(stage, _MANIFEST), manifest_path, new_identity, workspace, original=original_identity)
        _check(owned(root)[0] == updated, root, 'Published manifest differs from staged identity')

    for rel, original in ((_MANIFEST, original_identity), ('AGENTS.md', before.get('AGENTS.md'))):
        displaced = inside(workspace, 'original-' + rel)
        if original is not None and (not legacy or os.path.lexists(displaced)):
            _check(_matches(displaced, original), displaced, 'Captured original changed', 'UNITY_BULK_FREEZE_CHANGED')
    _check(not os.path.lexists(scratch), scratch, 'Unowned freeze scratch path', 'UNITY_BULK_FREEZE_EXISTS')
    transaction = workspace.name.removeprefix(_WORKSPACE_PREFIX)
    receipt_raw = encoded(result)
    receipt_identity = _identity(receipt_raw)
    with _attempt(out, f'.receipt-{transaction}-') as directory:
        temporary = directory / (receipt_identity['sha256'] + '.pending')
        _write_staged(temporary, receipt_raw)
        _check(_matches(temporary, receipt_identity), temporary, 'Staged freeze receipt changed')
        publish_directory(temporary, receipt)
    _check(_matches(receipt, receipt_identity), receipt, 'Published freeze receipt changed')
    return result


def freeze(candidate, texture_cache, source_manifest, source_root, output, expected_manifest):
    root, pool, source, original, out = map(safe, (candidate, texture_cache, source_manifest,
                                                  source_root, output))
    lock_path = safe(root.parent / ('.grea-bulk-freeze-' + sha(os.fsencode(root.name))[:24] + '.lock'))
    _check_output(out, [root, pool, source, original, lock_path])
    request = dict(candidate=str(root), textureCache=str(pool), sourceManifest=str(source),
                   sourceRoot=str(original), expectedManifestSha256=expected_manifest)
    if not out.exists():
        plan = _preflight(root, pool, source, original, out, expected_manifest)
    else:
        _check(out.is_dir() and inside(out, _JOURNAL).is_file(), out,
               'Use a fresh candidate directory', 'OUTPUT_EXISTS')
        plan = None

    # A stable sibling lock covers different output choices without creating an
    # unowned file in the candidate. A process exit releases it automatically.
    with lock_path.open('a+b') as lock:
        lock_descriptor(lock.fileno())
        replayed = out.exists()
        if not replayed:
            _check(plan is not None and sha(read(root / _MANIFEST, max_bytes=_LIMIT)) == expected_manifest,
                   root, 'Candidate changed before staging', 'UNITY_BULK_FREEZE_CHANGED')
            _prepare_output(root, out, request, plan)
        return _publish(root, out, request, replayed=replayed)
