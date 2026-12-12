import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

from grea.common import GreaError
from grea.recovery.io import load, sha, write_json
from grea.recovery.layout.standard import find_analysis
from grea.recovery.providers.assetripper import TARGET_VERSION
from grea.recovery.unity import unity_bulk_freeze
from grea.recovery.unity.unity_native import owned


def _write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return dict(bytes=len(raw), sha256=sha(raw))


def _seal(root):
    manifest = root / 'recovery-manifest.json'
    write_json(manifest, dict(targetVersion=TARGET_VERSION, files=[
        dict(path=path.relative_to(root).as_posix(), bytes=path.stat().st_size,
             sha256=sha(path.read_bytes()))
        for path in sorted(root.rglob('*')) if path.is_file() and path != manifest
    ]))
    return owned(root)[0]


@pytest.fixture
def candidate(tmp_path):
    root = tmp_path / 'candidate'
    (root / 'Docs').mkdir(parents=True)
    _write(root / 'AGENTS.md', b'Existing text with CRLF.\r\n')
    raw_source = b'original container'
    _write(root / 'SourceRecovery/Original/source.bin', raw_source)
    for name, document in {
        'unity-typed-objects.json': dict(objects=[]),
        'code-evidence-handoff.json': dict(types=[], declaredMethods=0, declaredFields=0),
        'full-resource-handoff.json': dict(nativeFiles=[], uniqueNativeGuids=0,
            nativeFilesWithoutGuid=0, duplicateNativeGuids=[], sourceObjects=0,
            unparsedSourceObjects=0, sourceToTarget=[]),
    }.items():
        write_json(find_analysis(root, name), document)
    expected = _seal(root)
    source_root = tmp_path / 'source'
    source = dict(path='source.bin', status='frozen', role='container',
                  **_write(source_root / 'source.bin', raw_source))
    source_manifest = tmp_path / 'original.json'
    write_json(source_manifest, dict(files=[source]))
    pool = tmp_path / 'texture-cache.json'
    texture = dict(path='cache/texture.bin', logicalPath='Assets/Textures/astc/texture.bin',
                   **_write(tmp_path / 'cache/texture.bin', b'acquired texture'))
    write_json(pool, dict(files=[texture]))
    return root, pool, source_manifest, source_root, tmp_path / 'freeze', expected


@pytest.mark.parametrize('bad_input', ['missing-resource', 'malformed-resource', 'target-conflict',
                                       'duplicate-texture', 'prefix-conflict', 'case-conflict'])
def test_preflight_leaves_candidate_and_output_untouched(candidate, bad_input):
    root, pool, *rest = candidate
    resources = find_analysis(root, 'full-resource-handoff.json')
    if bad_input == 'missing-resource':
        resources.unlink()
    elif bad_input == 'malformed-resource':
        write_json(resources, dict(nativeFiles=[{}]))
    elif bad_input == 'target-conflict':
        (root / 'SourceRecovery/TextureCache/Assets/Textures').mkdir(parents=True)
        (root / 'SourceRecovery/TextureCache/Assets/Textures/astc').write_bytes(b'not a directory')
    else:
        texture = load(pool.read_bytes())['files'][0]
        second = dict(texture)
        if bad_input == 'prefix-conflict':
            second['logicalPath'] += '/child.bin'
        if bad_input == 'case-conflict':
            second['logicalPath'] = 'Assets/Textures/ASTC/another.bin'
        write_json(pool, dict(files=[texture, second]))
    expected = _seal(root)
    with pytest.raises((ValueError, OSError)):
        unity_bulk_freeze.freeze(root, pool, *rest[:-1], expected)
    assert owned(root)[0] == expected
    assert not candidate[-2].exists()


@pytest.mark.parametrize('step', ['copy', 'text', 'manifest', 'receipt'])
def test_freeze_retries_after_interrupted_publication(candidate, monkeypatch, step):
    root, _, _, _, out, expected = candidate
    original_manifest = (root / 'recovery-manifest.json').read_bytes()
    original_agents = (root / 'AGENTS.md').read_bytes()
    copy = unity_bulk_freeze._copy_staged
    write = unity_bulk_freeze._write_staged
    publish = unity_bulk_freeze.publish_directory

    def stop():
        raise OSError('injected freeze interruption')

    def fail_copy(src, dst):
        if step == 'copy' and Path(dst).name == 'texture.bin':
            write(dst, b'partial')
            stop()
        return copy(src, dst)

    def fail_write(path, raw):
        if step == 'text' and path.name == 'AGENTS.md':
            write(path, raw[:10])
            stop()
        return write(path, raw)

    def fail_publish(src, dst):
        if ((step == 'manifest' and Path(src) == root / 'recovery-manifest.json')
                or (step == 'receipt' and Path(dst) == out / 'freeze-result.json')):
            stop()
        return publish(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(unity_bulk_freeze, '_copy_staged', fail_copy)
        patch.setattr(unity_bulk_freeze, '_write_staged', fail_write)
        patch.setattr(unity_bulk_freeze, 'publish_directory', fail_publish)
        with pytest.raises(OSError, match='injected freeze interruption'):
            unity_bulk_freeze.freeze(*candidate)

    assert not (out / 'freeze-result.json').exists()
    if step in ('copy', 'text'):
        assert owned(root)[0] == expected
    else:
        assert (out / 'freeze-journal.json').is_file()
    if step == 'manifest':
        assert (root / 'recovery-manifest.json').read_bytes() == original_manifest
    if step == 'receipt':
        assert owned(root)[0] != expected

    result = unity_bulk_freeze.freeze(*candidate)
    identity, files = owned(root)
    assert result['status'] == 'frozen-initial'
    assert result['replayed'] == (step in ('manifest', 'receipt'))
    assert result['manifestSha256'] == identity
    assert result['summary']['previousManifestSha256'] == expected
    assert result['files'] == len(files)
    assert result['bytes'] == sum(row['bytes'] for row in files)
    assert (out / 'original-recovery-manifest.json').read_bytes() == original_manifest
    assert (out / 'original-AGENTS.md').read_bytes() == original_agents
    agents = (root / 'AGENTS.md').read_bytes()
    assert agents.startswith(original_agents)
    assert agents.count(b'Start bulk development') == 1
    assert load((out / 'freeze-result.json').read_bytes()) == result


@pytest.mark.parametrize('name', ['texture.bin', 'AGENTS.md', 'recovery-manifest.json', 'freeze-result.json',
                                  'original-AGENTS.md', 'original-recovery-manifest.json'])
def test_public_cli_resumes_after_abrupt_process_exit(candidate, name):
    root, pool, source_manifest, source_root, out, expected = candidate
    args = ['source', 'freeze-unity-handoff', '--candidate', str(root), '--texture-cache', str(pool),
            '--source-manifest', str(source_manifest), '--source-root', str(source_root),
            '--output', str(out), '--expected-manifest', expected]
    script = '''
import os
import sys
from pathlib import Path
from grea.cli import main
from grea.recovery.unity import unity_bulk_freeze

name = sys.argv.pop(1)
publish = unity_bulk_freeze.publish_directory
def interrupt(src, dst):
    publish(src, dst)
    if Path(dst).name == name:
        os._exit(37)

unity_bulk_freeze.publish_directory = interrupt
raise SystemExit(main())
'''
    interrupted = subprocess.run([sys.executable, '-c', script, name, *args],
                                 capture_output=True, text=True, timeout=20)
    assert interrupted.returncode == 37, interrupted.stderr
    assert (out / 'freeze-journal.json').is_file()
    assert (out / 'freeze-result.json').exists() == (name == 'freeze-result.json')

    resumed = subprocess.run([sys.executable, '-m', 'grea.cli', *args],
                             capture_output=True, text=True, timeout=20)
    assert resumed.returncode == 0, resumed.stderr
    envelope = load(resumed.stdout.encode())
    assert envelope['status'] == 'ok'
    result = envelope['result']
    assert result['replayed'] == (name != 'freeze-result.json')
    assert load((out / 'freeze-result.json').read_bytes()) == result
    assert owned(root)[0] == result['manifestSha256']
    assert (root / 'AGENTS.md').read_bytes().count(b'Start bulk development') == 1


def test_candidate_files_are_staged_on_candidate_volume(candidate, monkeypatch):
    root, _, _, _, out, _ = candidate
    publish = unity_bulk_freeze.publish_directory

    def cross_volume(src, dst):
        if src.is_relative_to(out) and dst.is_relative_to(root):
            raise OSError(errno.EXDEV, 'simulated cross-volume rename')
        return publish(src, dst)

    monkeypatch.setattr(unity_bulk_freeze, 'publish_directory', cross_volume)
    result = unity_bulk_freeze.freeze(*candidate)
    assert owned(root)[0] == result['manifestSha256']


def test_retry_refuses_to_overwrite_an_external_edit(candidate, monkeypatch):
    root, _, _, _, out, _ = candidate
    publish = unity_bulk_freeze.publish_directory

    def fail_publish(src, dst):
        if src == root / 'recovery-manifest.json':
            raise OSError('injected manifest failure')
        return publish(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(unity_bulk_freeze, 'publish_directory', fail_publish)
        with pytest.raises(OSError, match='injected manifest failure'):
            unity_bulk_freeze.freeze(*candidate)
    agents = root / 'AGENTS.md'
    original_published = agents.read_bytes()
    agents.write_bytes(b'external edit')
    with pytest.raises(ValueError, match='Unexpected candidate modification'):
        unity_bulk_freeze.freeze(*candidate)
    assert agents.read_bytes() == b'external edit'
    assert not (out / 'freeze-result.json').exists()

    agents.write_bytes(original_published)
    assert unity_bulk_freeze.freeze(*candidate)['manifestSha256'] == owned(root)[0]


def _interrupt_after_staging(candidate, monkeypatch):
    with monkeypatch.context() as patch:
        def interrupt(*args, **kwargs):
            raise OSError('injected interruption after staging')

        patch.setattr(unity_bulk_freeze, '_publish', interrupt)
        with pytest.raises(OSError, match='after staging'):
            unity_bulk_freeze.freeze(*candidate)


def test_retry_preserves_foreign_legacy_scratch(candidate, monkeypatch):
    root, _, _, _, out, _ = candidate
    _interrupt_after_staging(candidate, monkeypatch)
    scratch = root / '.grea-bulk-freeze-pending'
    scratch.write_bytes(b'external scratch')

    with pytest.raises(ValueError, match='scratch'):
        unity_bulk_freeze.freeze(*candidate)

    assert scratch.read_bytes() == b'external scratch'
    assert not (out / 'freeze-result.json').exists()


@pytest.mark.parametrize('reoccupied', [False, True])
def test_freeze_preserves_external_text_written_after_candidate_check(candidate, monkeypatch, reoccupied):
    root, _, _, _, out, _ = candidate
    agents = root / 'AGENTS.md'
    original = agents.read_bytes()
    external = b'external text after validation\n'
    publish = unity_bulk_freeze.publish_directory

    def edit_during_capture(source, target):
        if source == agents and target.name == 'original-AGENTS.md':
            agents.write_bytes(external)
            publish(source, target)
            if reoccupied:
                agents.write_bytes(b'second external edit')
        else:
            publish(source, target)

    monkeypatch.setattr(unity_bulk_freeze, 'publish_directory', edit_during_capture)
    with pytest.raises(ValueError, match='changed'):
        unity_bulk_freeze.freeze(*candidate)

    assert agents.read_bytes() == (b'second external edit' if reoccupied else external)
    if reoccupied:
        transaction = load((out / 'freeze-journal.json').read_bytes())['transactionId']
        workspace = root.parent / (unity_bulk_freeze._WORKSPACE_PREFIX + transaction)
        assert (workspace / 'original-AGENTS.md').read_bytes() == external
    assert (out / 'original-AGENTS.md').read_bytes() == original
    assert not (out / 'freeze-result.json').exists()


def test_publish_refuses_a_new_destination_created_after_preflight(candidate, monkeypatch):
    root, _, _, _, out, _ = candidate
    publish = unity_bulk_freeze.publish_directory
    external = b'concurrent destination'

    def create_destination(source, target):
        if target.name == 'texture.bin' and target.is_relative_to(root):
            target.write_bytes(external)
        return publish(source, target)

    monkeypatch.setattr(unity_bulk_freeze, 'publish_directory', create_destination)
    with pytest.raises(GreaError, match='Atomic publication refused'):
        unity_bulk_freeze.freeze(*candidate)

    texture = next(root.rglob('texture.bin'))
    assert texture.read_bytes() == external
    assert not (out / 'freeze-result.json').exists()


def test_receipt_staging_collision_preserves_foreign_file(candidate, monkeypatch):
    _, _, _, _, out, _ = candidate
    write = unity_bulk_freeze._write_staged

    def create_foreign_file(path, raw):
        if path.parent.name.startswith('.receipt-'):
            path.write_bytes(b'foreign receipt staging')
        write(path, raw)

    with monkeypatch.context() as patch:
        patch.setattr(unity_bulk_freeze, '_write_staged', create_foreign_file)
        with pytest.raises(FileExistsError):
            unity_bulk_freeze.freeze(*candidate)

    foreign = next(out.glob('.receipt-*/*.pending'))
    assert foreign.read_bytes() == b'foreign receipt staging'
    assert not (out / 'freeze-result.json').exists()
    assert unity_bulk_freeze.freeze(*candidate)['replayed'] is True
    assert foreign.read_bytes() == b'foreign receipt staging'


def test_retry_resumes_legacy_journal_with_partially_published_files(candidate, monkeypatch):
    root, pool, source_manifest, _, out, expected = candidate
    _interrupt_after_staging(candidate, monkeypatch)
    journal_path = out / 'freeze-journal.json'
    journal = load(journal_path.read_bytes())
    transaction = journal.pop('transactionId')
    journal.pop('inputDigests')
    journal['schemaVersion'] = 1
    workspace = root.parent / (unity_bulk_freeze._WORKSPACE_PREFIX + transaction)
    stage = out / '.freeze-stage'
    (workspace / '.freeze-stage').rename(stage)
    write_json(journal_path, journal)
    texture = next(path for path in stage.rglob('texture.bin'))
    target = root / texture.relative_to(stage)
    target.parent.mkdir(parents=True)
    texture.rename(target)
    expected_inputs = dict(candidateManifestSha256=expected, sourceManifestSha256=sha(source_manifest.read_bytes()),
                           textureCacheManifestSha256=sha(pool.read_bytes()))

    result = unity_bulk_freeze.freeze(*candidate)

    assert result['replayed'] is True
    assert result['inputDigests'] == expected_inputs
    assert result['manifestSha256'] == owned(root)[0]
    assert unity_bulk_freeze.freeze(*candidate) == result


def test_retry_reports_the_digests_of_the_replayed_inputs(candidate, monkeypatch):
    _, pool, source_manifest, _, out, expected = candidate
    original = dict(candidateManifestSha256=expected, sourceManifestSha256=sha(source_manifest.read_bytes()),
                    textureCacheManifestSha256=sha(pool.read_bytes()))
    _interrupt_after_staging(candidate, monkeypatch)
    pool.write_bytes(b'changed cache manifest')
    source_manifest.write_bytes(b'changed source manifest')

    result = unity_bulk_freeze.freeze(*candidate)

    assert result['replayed'] is True
    assert result['inputDigests'] == original
    assert load((out / 'freeze-result.json').read_bytes()) == result
    assert unity_bulk_freeze.freeze(*candidate) == result


def test_conversion_manifest_failure_keeps_incomplete_receipt(tmp_path, monkeypatch):
    from grea.recovery.unity import recover_unity

    source = tmp_path / 'source.bundle'
    source_identity = _write(source, b'UnityFS\0fixture')
    provider = tmp_path / 'providers/provider'
    _write(provider, b'provider fixture')
    out = tmp_path / 'conversion'
    project = out / 'UnityProject'
    manifest_path = project / 'recovery-manifest.json'

    def inspect(source, python, stage, budget, **options):
        write_json(stage / 'typed-objects.json', dict(files=[], objects=[]))
        return dict(status='inspected', source=source_identity, sourceUnchanged=True,
                    processExited=True, summary=dict(unparsed=0, externalTextureTokens=0))

    def model(stage, output):
        write_json(output / 'unity-code-model.json', dict(classes=[],
                   unityEventCalls=dict(path='unity-event-calls.json', sha256=sha(b'{}'))))
        _write(output / 'unity-event-calls.json', b'{}')
        return {}

    def export(source, exe, stage, budget, **options):
        write_json(stage / 'project/Packages/manifest.json', dict(dependencies={}))
        _write(stage / 'project/Assets/Scenes/Start.unity', b'%YAML fixture')
        return dict(status='exported_partial', sourceUnchanged=True, processExited=True,
                    project='project', targetVersion=TARGET_VERSION)

    write_bytes, replace = Path.write_bytes, os.replace

    def fail_write(path, raw):
        if path == manifest_path:
            raise OSError('injected conversion manifest failure')
        return write_bytes(path, raw)

    def fail_replace(src, dst, *args, **kwargs):
        if Path(dst) == manifest_path:
            raise OSError('injected conversion manifest failure')
        return replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(recover_unity, 'inspect_unity', inspect)
    monkeypatch.setattr(recover_unity, 'code_model', model)
    monkeypatch.setattr(recover_unity, 'export_unity', export)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'write_bytes', fail_write)
        patch.setattr(os, 'replace', fail_replace)
        with pytest.raises(OSError, match='injected conversion manifest failure'):
            recover_unity.convert(source, out, provider, provider)
    assert load((out / 'conversion-result.json').read_bytes())['completed'] is False
    assert not manifest_path.exists()

    retry = tmp_path / 'conversion-retry'
    result = recover_unity.convert(source, retry, provider, provider)
    assert result['completed'] is True
    assert load((retry / 'conversion-result.json').read_bytes()) == result
    assert owned(retry / 'UnityProject')[1]
