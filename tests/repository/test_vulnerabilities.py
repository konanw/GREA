"""The release check of locked dependencies: what it reads, and that nothing open or outdated passes."""
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageMath

from grea.development import frame_compare
from grea.kernel import image_similarity

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('check_vulnerabilities', ROOT / 'scripts/check_vulnerabilities.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

FILES = {
    'uv.lock': '[[package]]\nname = "pictures"\nversion = "1.0"\nsource = { registry = "https://pypi.org/simple" }\n\n'
               '[[package]]\nname = "own"\nversion = "1"\nsource = { editable = "." }\n',
    'site/package-lock.json': json.dumps(dict(packages={'': dict(version='0'), 'node_modules/a/node_modules/@s/b': dict(version='2.0.0')})),
    'server/go.mod': 'module example.com/x\n\ngo 1.26.0\n\nrequire example.com/one v0.1.0\n\nrequire (\n\texample.com/two/v2 v2.3.4 // indirect\n'
                     '\tgithub.com/konanw/GREA/tools/server-go/framework v0.2.1\n)\n',
    'server/Dockerfile.tmpl': 'FROM golang:1.26.12-alpine@sha256:00 AS build\n',
    'providers.lock.json': json.dumps(dict(providers=[dict(tool_id='go', version='1.26.11'), dict(tool_id='protoc', version='34.1')])),
}


@pytest.fixture
def root(tmp_path):
    for name, text in {**FILES, audit.ACCEPTED: json.dumps(dict(accepted=[]))}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding='utf-8')
    return tmp_path


def accept(root, *rows):
    (root / audit.ACCEPTED).write_text(json.dumps(dict(accepted=rows)), encoding='utf-8')


def osv(known):
    """Answers like OSV, one vulnerability a page. known: {package name: [ids]}"""
    def ask(path, body=None):
        if body is None:
            return dict(summary='bad', affected=[dict(package=dict(name='pictures'), ranges=[dict(type='ECOSYSTEM', events=[dict(introduced='0'), dict(fixed='1.1')])])])
        results = []
        for query in body['queries']:
            ids, at = known.get(query['package']['name'], []), int(query.get('page_token', 0))
            results.append({**(dict(vulns=[dict(id=ids[at])]) if ids else {}), **(dict(next_page_token=str(at + 1)) if at + 1 < len(ids) else {})})
        return dict(results=results)
    return ask


def test_every_lock_file_is_read(root):
    assert set(audit.locked(root, FILES)) == {
        ('PyPI', 'pictures', '1.0'), ('npm', '@s/b', '2.0.0'), ('Go', 'example.com/one', '0.1.0'), ('Go', 'example.com/two/v2', '2.3.4'),
        ('Go', 'stdlib', '1.26.12'), ('Go', 'stdlib', '1.26.11')}


def test_an_image_without_its_full_version_is_refused(root):
    (root / 'server/Dockerfile.tmpl').write_text('FROM golang:1.26-alpine@sha256:00 AS build\n')
    with pytest.raises(ValueError, match='full Go version'):
        audit.locked(root, FILES)


def test_open_findings_fail_and_name_the_fix(root):
    result = audit.check(root, FILES, osv({'pictures': ['V-1', 'V-2']}))
    assert not result['ok'] and [row['id'] for row in result['findings'][0]['vulnerabilities']] == ['V-1', 'V-2'], 'the second page counts too'
    assert result['findings'][0]['files'] == ['uv.lock'] and result['findings'][0]['vulnerabilities'][0]['fixed'] == ['1.1']


def test_accepted_findings_pass_only_for_their_version(root):
    row = dict(package='pictures', version='1.0', ids=['V-1'], reason='not used')
    accept(root, row)
    assert audit.check(root, FILES, osv({'pictures': ['V-1']}))['ok']
    assert not audit.check(root, FILES, osv({'pictures': ['V-1', 'V-2']}))['ok']
    accept(root, dict(row, version='0.9'))
    assert not audit.check(root, FILES, osv({'pictures': ['V-1']}))['ok']


def test_an_acceptance_that_is_no_longer_needed_fails(root):
    accept(root, dict(package='pictures', version='1.0', ids=['V-1'], reason='not used'))
    result = audit.check(root, FILES, osv({}))
    assert not result['ok'] and result['acceptedButNotFound'] == ['pictures 1.0 V-1']


def test_an_acceptance_needs_a_reason(root):
    accept(root, dict(package='pictures', version='1.0', ids=['V-1'], reason=' '))
    with pytest.raises(ValueError, match='reason'):
        audit.check(root, FILES, osv({}))


def test_the_repository_names_its_dependencies_and_go_versions():
    files = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-z'], text=True).split('\0')[:-1]
    found = audit.locked(ROOT, files)
    assert {package[0] for package in found} == {'PyPI', 'npm', 'Go'} and len(found) > 300
    assert len({version for _, name, version in found if name == 'stdlib'}) == 1, 'the installed Go and the server image have the same version'


def test_no_network_is_not_a_pass(monkeypatch, capsys):
    def offline(*_):
        raise OSError('offline')
    monkeypatch.setattr(audit, 'vulnerabilities', offline)
    assert audit.main() == 2 and json.loads(capsys.readouterr().out)['status'] == 'not_checked'


@pytest.mark.parametrize('module', [frame_compare, image_similarity])
def test_picture_arithmetic_stays_in_floating_point(module, monkeypatch):
    """The reason given for accepting GHSA-rr9w-vmjp-9cg9: integer division in ImageMath can crash the process."""
    modes, evaluate = set(), ImageMath.lambda_eval

    def watched(expression, **pictures):
        modes.update(picture.mode for picture in pictures.values())
        return evaluate(expression, **pictures)
    monkeypatch.setattr(ImageMath, 'lambda_eval', watched)
    module.ssim(Image.new('RGB', (16, 16), 'white'), Image.new('RGB', (16, 16), 'black'))
    assert modes == {'F'}
    used = {path.relative_to(ROOT / 'src').as_posix() for path in (ROOT / 'src').rglob('*.py') if 'ImageMath' in path.read_text(encoding='utf-8')}
    assert used == {'grea/development/frame_compare.py', 'grea/kernel/image_similarity.py'}
