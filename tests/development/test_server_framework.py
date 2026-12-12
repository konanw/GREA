import json
import shutil

import pytest

from grea.development import server_framework as fw

pytestmark = pytest.mark.skipif(shutil.which('go') is None, reason='needs the Go toolchain')


def project(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / 'go.mod').write_text('module example.invalid/game\n\ngo 1.26.0\n', encoding='utf-8')
    return tmp_path


def test_sync_writes_copy_lock_and_replace(tmp_path):
    root = project(tmp_path)
    result = fw.sync(root, allow_dirty_source=True)
    assert result['status'] == 'ok' and result['files'] > 20
    lock = json.loads((root / fw.LOCK).read_text(encoding='utf-8'))
    assert lock['module'] == 'grea.dev/server' and lock['treeSha256'] == result['treeSha256']
    assert (root / fw.COPY / 'command' / 'pipeline.go').is_file() and (root / fw.COPY / 'LICENSE').is_file()
    gomod = (root / 'go.mod').read_text(encoding='utf-8')
    assert 'replace grea.dev/server => ./third_party/grea-server' in gomod
    assert fw.check(root)['status'] == 'ok'


def test_edited_copy_is_reported_and_blocks_resync(tmp_path):
    root = project(tmp_path)
    fw.sync(root, allow_dirty_source=True)
    edited = root / fw.COPY / 'kernel' / 'kernel.go'
    edited.write_text(edited.read_text(encoding='utf-8') + '\n// local edit\n', encoding='utf-8')
    (root / fw.COPY / 'extra.go').write_text('package x\n', encoding='utf-8')
    report = fw.check(root)
    assert report['status'] == 'modified'
    assert report['modified'] == ['kernel/kernel.go'] and report['extra'] == ['extra.go']
    with pytest.raises(ValueError, match='edited in the project'):
        fw.sync(root, allow_dirty_source=True)


def test_missing_lock(tmp_path):
    assert fw.check(project(tmp_path))['status'] == 'missing'


def test_build_local_accepts_the_locked_framework_copy_only(tmp_path):
    from grea.development.server_local import build
    root = project(tmp_path / 'p')
    (root / 'cmd' / 'app').mkdir(parents=True)
    (root / 'cmd' / 'app' / 'main.go').write_text('package main\n\nimport "grea.dev/server/kernel"\n\nfunc main() { _ = kernel.NewID() }\n')
    fw.sync(root, allow_dirty_source=True)
    receipt = build(root, './cmd/app', tmp_path / 'out')
    paths = {f['path'] for f in receipt['sourceFiles']}
    assert 'cmd/app/main.go' in paths and 'third_party/grea-server/kernel/kernel.go' in paths
    linked = {m['module']: m for m in receipt['notices']['modules']}
    assert linked['grea.dev/server']['license'] == 'MIT' and linked['grea.dev/server']['version'] == 'local copy'
    assert (tmp_path / 'out' / 'THIRD_PARTY_NOTICES.txt').is_file()
    edited = root / fw.COPY / 'kernel' / 'errors.go'
    edited.write_text(edited.read_text(encoding='utf-8') + '\n// edit\n', encoding='utf-8')
    with pytest.raises(ValueError, match='differs from its lock'):
        build(root, './cmd/app', tmp_path / 'out2')
