"""The Go framework's recorded version, its checksum and its tag have to agree before a release."""
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('framework_version', ROOT / 'scripts/framework_version.py')
versions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(versions)


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / 'repo/tools/server-go'
    shutil.copytree(ROOT / 'tools/server-go/framework', folder / 'framework')
    (folder / versions.module.RECORD).write_text(json.dumps(dict(schemaVersion=1, module=versions.module.MODULE, version='v0.1.0', sum=None)))
    root = tmp_path / 'repo'
    git(root, 'init', '-q')
    commit(root)
    return root


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.com',
                           '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false', *args], check=True, capture_output=True, text=True).stdout


def commit(root):
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'fixture')


def tag(root, version):
    git(root, 'tag', versions.module.TAG_PREFIX + version)


def edit(root):
    with (root / 'tools/server-go/framework/README.md').open('a') as f:
        f.write('changed\n')


def test_release_needs_the_recorded_content_and_its_tag(repo):
    assert not versions.inspect(repo)['released']
    with pytest.raises(ValueError, match='--write'):
        versions.inspect(repo, release=True)
    assert versions.write('v0.1.0', repo)['released']
    commit(repo)
    with pytest.raises(ValueError, match='Missing tag tools/server-go/framework/v0.1.0'):
        versions.inspect(repo, release=True)
    tag(repo, 'v0.1.0')
    assert versions.inspect(repo, release=True)['tagged']
    # A later GREA release without framework changes keeps the version and its older tag.
    (repo / 'other.txt').write_text('x')
    commit(repo)
    assert versions.inspect(repo, release=True)['version'] == 'v0.1.0'
    with pytest.raises(ValueError, match='higher one'):
        versions.write('v0.1.0', repo)


def test_changed_sources_need_a_new_version(repo):
    versions.write('v0.1.0', repo)
    commit(repo)
    tag(repo, 'v0.1.0')
    with pytest.raises(ValueError, match='has not changed'):
        versions.write('v0.2.0', repo)
    edit(repo)
    commit(repo)
    assert not versions.inspect(repo)['released']  # ordinary development
    with pytest.raises(ValueError, match='--write'):
        versions.inspect(repo, release=True)
    with pytest.raises(ValueError, match='higher one'):
        versions.write('v0.1.0', repo)
    assert versions.write('v0.2.0', repo)['version'] == 'v0.2.0'


def test_a_tag_on_other_content_is_refused(repo):
    tag(repo, 'v0.1.0')
    with pytest.raises(ValueError, match='records no checksum'):
        versions.inspect(repo)
    edit(repo)
    record = repo / 'tools/server-go' / versions.module.RECORD
    source = record.parent / 'framework'
    files = {n: (source / n).read_bytes() for n in versions.module.source_files(source)}
    record.write_text(json.dumps(dict(json.loads(record.read_text()), sum=versions.module.module_sums(files, 'v0.1.0')[0])))
    commit(repo)
    with pytest.raises(ValueError, match='holds other content'):
        versions.inspect(repo)


def test_this_repository_is_consistent():
    if not (ROOT / '.git').exists():
        pytest.skip('needs the git checkout')
    assert versions.inspect()['module'] == versions.module.MODULE
