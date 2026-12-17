import hashlib
import pytest
from grea.recovery.evidence.file_census import verify_files


def test_inventory_retains_missing_and_changed(tmp_path):
    (tmp_path/'same').write_bytes(b'content')
    (tmp_path/'changed').write_bytes(b'other')
    h = hashlib.sha256(b'content').hexdigest()
    result = verify_files(tmp_path, [dict(path=p, sha256=h) for p in ['same','changed','missing']])
    assert [r['state'] for r in result] == ['matched','changed','missing']


def test_reject_escape_and_duplicate(tmp_path):
    h = '0'*64
    for paths in [['../outside'], ['/absolute'], ['a','a']]:
        with pytest.raises(ValueError):
            verify_files(tmp_path, [dict(path=p, sha256=h) for p in paths])


def test_reject_symlink_and_invalid_record(tmp_path):
    (tmp_path/'real').mkdir()
    (tmp_path/'real/file').write_bytes(b'x')
    (tmp_path/'alias').symlink_to(tmp_path/'real', target_is_directory=True)
    h = hashlib.sha256(b'x').hexdigest()
    with pytest.raises(ValueError):
        verify_files(tmp_path, [dict(path='alias/file', sha256=h)])
    for row in [None, {}, dict(path='real/file', sha256=None)]:
        with pytest.raises(ValueError):
            verify_files(tmp_path, [row])


def test_an_inventory_without_files_is_not_verified(tmp_path):
    from argparse import Namespace
    from grea.features.source.file_census import run
    from grea.kernel.io import sha

    manifest = tmp_path / 'files.json'
    manifest.write_bytes(b'{"schemaVersion":1,"files":[]}')
    (tmp_path / 'source').mkdir()
    arguments = Namespace(manifest=str(manifest), expected_manifest=sha(manifest.read_bytes()), root=str(tmp_path / 'source'),
                          output=str(tmp_path / 'out'))
    assert run(arguments)['status'] == 'not_checked'
