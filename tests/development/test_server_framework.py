"""Projects require the Go server framework as a module; framework-sync works offline and migrates old copies."""
import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from grea.development import server_framework as fw
from grea.development import server_module as module
from grea.kernel.legacy_names import SERVER_FRAMEWORK_COPY, SERVER_FRAMEWORK_LOCK, SERVER_FRAMEWORK_MODULE

pytestmark = pytest.mark.skipif(shutil.which('go') is None, reason='needs the Go toolchain')
MAIN = 'package main\n\nimport (\n\t"fmt"\n\n\t"{module}/kernel"\n\t"google.golang.org/grpc/codes"\n)\n\nfunc main() {{ fmt.Println(len(kernel.NewID()), codes.OK) }}\n'


def project(root, path=module.MODULE):
    (root / 'cmd/app').mkdir(parents=True)
    (root / 'go.mod').write_text('module example.invalid/game\n\ngo 1.26.0\n', encoding='utf-8', newline='\n')
    (root / 'cmd/app/main.go').write_text(MAIN.format(module=path), encoding='utf-8', newline='\n')
    return root


def old_project(root):
    """A project as framework-sync of GREA 2.1 left it: a locked copy under the old module path and a replace."""
    project(root, SERVER_FRAMEWORK_MODULE)
    source, entries = module.framework_root(), []
    for rel in module.source_files(source):
        target = root / SERVER_FRAMEWORK_COPY / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        data = (source / rel).read_bytes().replace(module.MODULE.encode(), SERVER_FRAMEWORK_MODULE.encode())
        target.write_bytes(data)
        entries.append(dict(path=rel, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data)))
    (root / SERVER_FRAMEWORK_LOCK).write_text(json.dumps(dict(schemaVersion=1, files=entries)), encoding='utf-8')
    requires = fw.requirements((source / 'go.mod').read_text(encoding='utf-8'))
    (root / 'go.mod').write_text('module example.invalid/game\n\ngo 1.26.0\n\nrequire ' + SERVER_FRAMEWORK_MODULE + ' v0.0.0\n\nrequire (\n'
                                 + ''.join(f'\t{p} {v}\n' for p, v in requires.items()) + ')\n\nreplace '
                                 + SERVER_FRAMEWORK_MODULE + ' => ./' + SERVER_FRAMEWORK_COPY + '\n', encoding='utf-8', newline='\n')
    shutil.copyfile(source / 'go.sum', root / 'go.sum')
    return root


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}


def plain_go(root, *arguments):
    """Go as a user without GREA runs it, with the network switched off."""
    env = dict(os.environ, GOPROXY='off', GOSUMDB='off', GOFLAGS='-mod=readonly', GOWORK='off', GOTOOLCHAIN='local')
    return subprocess.run(['go', *arguments], cwd=root, env=env, capture_output=True, text=True, timeout=600)


def codes(report):
    return [issue['code'] for issue in report['issues']]


def test_every_framework_file_is_part_of_the_module():
    root = module.framework_root()
    if not (root.parents[2] / '.git').exists():
        pytest.skip('needs the git checkout')
    listed = subprocess.check_output(['git', 'ls-files', '-c', '-o', '--exclude-standard', '-z'], cwd=root, text=True)
    assert sorted(filter(None, listed.split('\0'))) == module.source_files(root)


def test_proxy_checksums_are_the_ones_go_computes(tmp_path, monkeypatch):
    monkeypatch.setenv('GREA_TOOLS_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('GOMODCACHE', str(tmp_path / 'modules'))
    monkeypatch.setenv('GOFLAGS', '-modcacherw')
    found, given = module.identity(), module.provide()
    assert (given['sum'], given['goModSum']) == (found['sum'], found['goModSum'])
    archive, = (tmp_path / 'home/go-proxy').rglob('*.zip')
    with zipfile.ZipFile(archive) as z:
        assert {n.split('@', 1)[1].split('/', 1)[1] for n in z.namelist()} == set(found['files'])
    with pytest.raises(ValueError, match='not in the Go module cache'):
        module.provide('v9.9.9')
    subprocess.run(['go', 'clean', '-modcache'], env=dict(os.environ, GOMODCACHE=str(tmp_path / 'modules')), check=True, timeout=60)


def framework_copy(tmp_path, **record):
    root = tmp_path / 'framework'
    shutil.copytree(module.framework_root(), root)
    (tmp_path / module.RECORD).write_text(json.dumps(dict(dict(schemaVersion=1, module=module.MODULE, version='v0.3.1', sum=None), **record)))
    return root


def test_only_the_recorded_release_content_uses_its_version(tmp_path):
    root = framework_copy(tmp_path)
    before = module.identity(root)
    assert before['version'].startswith('v0.3.1-dev.h') and not before['released']
    files = {n: (root / n).read_bytes() for n in module.source_files(root)}
    (tmp_path / module.RECORD).write_text(json.dumps(dict(schemaVersion=1, module=module.MODULE, version='v0.3.1',
                                                          sum=module.module_sums(files, 'v0.3.1')[0])))
    released = module.identity(root)
    assert released['version'] == 'v0.3.1' and released['released']
    (root / 'README.md').write_text('changed\n')
    after = module.identity(root)
    assert after['version'].startswith('v0.3.2-dev.h') and after['version'].split('.h')[1] != before['version'].split('.h')[1]


@pytest.mark.parametrize('record', [dict(version='0.1.0'), dict(version='v2.0.0'), dict(module='example.invalid/x'), dict(sum='h1:x')])
def test_invalid_version_records_are_refused(tmp_path, record):
    with pytest.raises(ValueError):
        module.identity(framework_copy(tmp_path, **record))


def test_sync_requires_the_carried_version_and_plain_go_builds_offline(tmp_path):
    root = project(tmp_path / 'p')
    assert codes(fw.check(root)) == ['not_required'] and fw.check(root)['status'] == 'needs_action'
    result = fw.sync(root)
    carried = module.identity()
    assert result['status'] == 'ok' and result['version'] == carried['version'] and not result['migrated'], result
    assert fw.pins((root / 'go.mod').read_text()) == dict(version=carried['version'], replaced=None)
    assert f'{module.MODULE} {carried["version"]} {carried["sum"]}' in (root / 'go.sum').read_text().splitlines()
    assert sorted(p.name for p in root.iterdir()) == ['cmd', 'go.mod', 'go.sum']
    built = plain_go(root, 'run', './cmd/app')
    assert built.returncode == 0 and built.stdout.strip() == '32 OK', built.stderr
    report = fw.check(root)
    assert report['status'] == 'ok' and report['sameAsCarried'] and report['issues'] == [], report
    before = tree(root)
    assert fw.sync(root)['previousVersion'] == carried['version'] and tree(root) == before


def test_sync_raises_older_requirements_and_keeps_newer_ones(tmp_path):
    root = project(tmp_path / 'p')
    (root / 'go.mod').write_text('module example.invalid/game\n\ngo 1.26.0\n\nrequire (\n\tgithub.com/google/uuid v1.5.0 // indirect\n\tgolang.org/x/text v0.999.0\n)\n')
    result = fw.sync(root, build=False)
    assert result['raisedRequirements'] == {'github.com/google/uuid': dict(before='v1.5.0', after='v1.6.0')}
    assert fw.requirements((root / 'go.mod').read_text())['golang.org/x/text'] == 'v0.999.0'


def test_version_order_follows_semantic_versioning():
    ordered = ['v0.0.0-20230129092748-24d4a6f8daec', 'v0.1.0-dev.2', 'v0.1.0-dev.10', 'v0.1.0-dev.h1', 'v0.1.0', 'v0.1.1-dev.h0', 'v0.10.0', 'v1.0.0']
    assert sorted(reversed(ordered), key=fw._version_key) == ordered


def test_check_names_everything_that_bypasses_the_pinned_version(tmp_path):
    root = project(tmp_path / 'p')
    fw.sync(root, build=False)
    source = module.framework_root().as_posix()
    gomod = (root / 'go.mod').read_text()
    (root / 'go.mod').write_text(gomod + f'\nreplace {module.MODULE} => {source}\n')
    (tmp_path / 'go.work').write_text(f'go 1.26.0\n\nuse (\n\t./p\n\t{source}\n)\n')
    (root / 'vendor').mkdir()
    (root / 'vendor/modules.txt').write_text(f'# {module.MODULE} v0.0.1\n')
    (root / 'gen.sh').write_text(f'protoc --go_opt=Mx.proto={SERVER_FRAMEWORK_MODULE}/api/serverv1\n')
    sums = (root / 'go.sum').read_text()
    (root / 'go.sum').write_text(sums.replace(module.identity()['sum'], 'h1:' + 'A' * 43 + '='))
    assert codes(fw.state(root)) == ['replaced', 'workspace', 'checksum_mismatch', 'stale_vendor', 'old_paths']
    (root / 'go.sum').write_text('\n'.join(l for l in sums.splitlines() if not l.startswith(module.MODULE)) + '\n')
    assert 'no_checksum' in codes(fw.state(root))


def test_old_copy_is_migrated(tmp_path):
    root = old_project(tmp_path / 'p')
    (root / 'internal/x').mkdir(parents=True)
    (root / 'internal/x/x.go').write_text('package x\n\nimport k "' + SERVER_FRAMEWORK_MODULE + '/kernel" // ids\n\n'
                                          'const Note = "see ' + SERVER_FRAMEWORK_MODULE + ' docs"\n\nvar _ = k.NewID\n')
    assert plain_go(root, 'build', '-o', os.devnull, './...').returncode == 0
    assert codes(fw.check(root)) == ['old_copy']
    result = fw.sync(root)
    assert result['status'] == 'ok' and result['migrated'] and result['build'] == dict(status='ok'), result
    assert result['rewrittenFiles'] == ['cmd/app/main.go', 'internal/x/x.go']
    # Only imports are rewritten; other mentions are reported.
    assert result['remainingOldPaths'] == ['internal/x/x.go']
    assert not (root / 'third_party').exists() and not (root / SERVER_FRAMEWORK_LOCK).exists()
    gomod = (root / 'go.mod').read_text()
    assert SERVER_FRAMEWORK_MODULE not in gomod and 'replace' not in gomod
    assert subprocess.check_output(['gofmt', '-l', '.'], cwd=root, text=True) == ''
    assert plain_go(root, 'run', './cmd/app').stdout.strip() == '32 OK'


@pytest.mark.parametrize('edit', ['changed', 'added', 'no-lock'])
def test_migration_refuses_an_edited_copy_and_changes_nothing(tmp_path, edit):
    root = old_project(tmp_path / 'p')
    copy = root / SERVER_FRAMEWORK_COPY
    if edit == 'changed':
        with (copy / 'kernel/kernel.go').open('a') as f:
            f.write('\n// local edit\n')
    elif edit == 'added':
        (copy / 'kernel/notes.sql').write_text('a file type the framework does not have\n')
    else:
        (root / SERVER_FRAMEWORK_LOCK).unlink()
    before = tree(root)
    with pytest.raises(ValueError, match='lock' if edit == 'no-lock' else 'edited in the project'):
        fw.sync(root)
    assert tree(root) == before


def test_migration_restores_files_when_go_mod_cannot_be_edited(tmp_path):
    root = old_project(tmp_path / 'p')
    (root / 'go.mod').write_text((root / 'go.mod').read_text() + '\nnonsense here\n')
    before = tree(root)
    with pytest.raises(ValueError, match='go mod edit failed'):
        fw.sync(root)
    assert tree(root) == before


def test_migration_reports_code_that_does_not_compile(tmp_path):
    root = old_project(tmp_path / 'p')
    main = root / 'cmd/app/main.go'
    main.write_text(main.read_text().replace('kernel.NewID()', 'kernel.Gone()'))
    result = fw.sync(root)
    assert result['status'] == 'failed' and result['migrated'] and 'kernel.Gone' in '\n'.join(result['build']['errors'])


def test_a_new_machine_is_told_to_download_the_other_modules(tmp_path, monkeypatch):
    root = project(tmp_path / 'p')
    (root / 'cmd/app/main.go').write_text('package main\n\nimport (\n\t_ "' + module.MODULE + '/kernel"\n)\n\nfunc main() {}\n')
    ready = subprocess.check_output(['go', 'env', 'GOMODCACHE'], text=True).strip()
    monkeypatch.setenv('GOMODCACHE', str(tmp_path / 'modules'))
    result = fw.sync(root)
    assert result['status'] == 'partial' and result['build']['status'] == 'not_run' and 'go mod download' in result['next'], result
    report = fw.check(root)
    assert codes(report) == ['offline_modules'] and 'go mod download' in report['issues'][0]['detail']
    # The network stands for the filled cache here; the framework itself is already in the new one.
    env = dict(os.environ, GOPROXY=(Path(ready) / 'cache/download').as_uri(), GOSUMDB='off', GOFLAGS='-modcacherw', GOWORK='off')
    needed = ['google.golang.org/grpc', 'google.golang.org/protobuf', 'golang.org/x/sys', 'google.golang.org/genproto/googleapis/rpc']
    done = subprocess.run(['go', 'mod', 'download', *needed], cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr
    assert plain_go(root, 'build', '-o', os.devnull, './...').returncode == 0
    assert fw.sync(root)['build'] == dict(status='ok')
    subprocess.run(['go', 'clean', '-modcache'], check=True, timeout=120)  # GOMODCACHE is the temporary one


def test_build_local_records_the_framework_version_and_refuses_other_sources(tmp_path):
    from grea.development.server_local import build
    root = project(tmp_path / 'p')
    fw.sync(root, build=False)
    receipt = build(root, './cmd/app', tmp_path / 'out')
    version = module.identity()['version']
    assert receipt['framework'] == version
    assert {f['path'] for f in receipt['sourceFiles']} == {'go.mod', 'go.sum', 'cmd/app/main.go'}
    linked = {m['module']: m for m in receipt['notices']['modules']}
    assert linked[module.MODULE]['license'] == 'MIT' and linked[module.MODULE]['version'] == version
    with (root / 'go.mod').open('a') as f:
        f.write(f'\nreplace {module.MODULE} => {module.framework_root().as_posix()}\n')
    with pytest.raises(ValueError, match='mutable local module replacement'):
        build(root, './cmd/app', tmp_path / 'out2')
    with pytest.raises(ValueError, match='run framework-sync to migrate'):
        build(old_project(tmp_path / 'old'), './cmd/app', tmp_path / 'out3')
