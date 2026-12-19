"""Simulate Windows sharing and read-only errors on any test host."""
import os
import stat
import tempfile
import threading
import time
from types import SimpleNamespace

import pytest

from grea.development.ui_smoke_run import _atomic
from grea.host import files
from grea.kernel.io import encoded
from grea.recovery.unity.unity_visual_repair import replace_file, write_owned


def permission_error(code):
    error = PermissionError("simulated Windows filesystem error")
    error.winerror = code
    return error


@pytest.mark.parametrize("write, value, expected, action", [
    (replace_file, b"source", b"source", "replace"),
    (write_owned, b"asset", b"asset", "link"),
    (_atomic, {"status": "ok"}, encoded({"status": "ok"}), "replace"),
])
def test_file_is_closed_before_publication(tmp_path, monkeypatch, write, value, expected, action):
    opened = []
    make_temp = tempfile.NamedTemporaryFile
    publish = getattr(os, action)

    def track_temp(*args, **kwargs):
        stream = make_temp(*args, **kwargs)
        opened.append(stream)
        return stream

    def require_closed(source, destination):
        if not opened[-1].closed:
            raise permission_error(32)
        publish(source, destination)

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", track_temp)
    monkeypatch.setattr(os, action, require_closed)
    target = tmp_path / "target"
    if action == "replace":
        target.write_bytes(b"previous contents")
    write(target, value)
    assert target.read_bytes() == expected
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("code, retries, succeeds", [(32, 1, True), (32, 3, False), (5, 1, True), (5, 3, False), (19, 0, False)])
def test_atomic_replace_retries_only_temporary_windows_sharing_errors(
    tmp_path, monkeypatch, code, retries, succeeds,
):
    attempts = []
    error = permission_error(code)
    target = tmp_path / "target"
    target.write_bytes(b"old contents")

    def replace(source, destination):
        attempts.append(source)
        assert target.read_bytes() == b"old contents"
        if not succeeds or len(attempts) == 1:
            raise error
        os.replace(source, destination)

    monkeypatch.setattr(files, "os", SimpleNamespace(name="nt", replace=replace))
    if succeeds:
        replace_file(target, b"new contents")
        assert target.read_bytes() == b"new contents"
    else:
        with pytest.raises(PermissionError) as raised:
            replace_file(target, b"new contents")
        assert raised.value is error
        assert target.read_bytes() == b"old contents"
    assert len(attempts) == retries + 1
    assert len(set(attempts)) == 1
    assert list(tmp_path.iterdir()) == [target]


def test_a_file_being_read_can_still_be_replaced(tmp_path):
    # On Windows the replacement is refused while the reader has the file open; elsewhere it succeeds at once.
    target = tmp_path / "state.json"
    target.write_bytes(b"old")
    opened = threading.Event()

    def read():
        with target.open("rb") as stream:
            opened.set()
            time.sleep(0.1)
            assert stream.read() == b"old"

    reader = threading.Thread(target=read)
    reader.start()
    opened.wait()
    files.atomic_write(target, b"new", durable=True)
    reader.join()
    assert target.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("attributes, code, removed", [
    (stat.FILE_ATTRIBUTE_READONLY, 5, True),
    (0, 5, False),
    (stat.FILE_ATTRIBUTE_READONLY | stat.FILE_ATTRIBUTE_REPARSE_POINT, 5, False),
    (stat.FILE_ATTRIBUTE_READONLY, 32, False),
])
def test_remove_tree_only_clears_readonly_for_an_owned_file(
    tmp_path, monkeypatch, attributes, code, removed,
):
    entry = tmp_path / "object"
    entry.write_bytes(b"git data")
    changed = []
    error = permission_error(code)

    def chmod(path, mode):
        assert path == str(entry)
        changed.append(mode)

    def unlink(path):
        assert changed == [stat.S_IWRITE]
        os.unlink(path)

    def rmtree(path, *, onexc=None, onerror=None):
        assert path == tmp_path
        if onexc is not None:
            onexc(unlink, str(entry), error)
        else:
            onerror(unlink, str(entry), (type(error), error, None))

    monkeypatch.setattr(files, "os", SimpleNamespace(
        name="nt", unlink=unlink, rmdir=os.rmdir, chmod=chmod,
        lstat=lambda path: SimpleNamespace(st_file_attributes=attributes),
    ))
    monkeypatch.setattr(files, "shutil", SimpleNamespace(rmtree=rmtree))
    if removed:
        files.remove_tree(tmp_path)
    else:
        with pytest.raises(PermissionError) as raised:
            files.remove_tree(tmp_path)
        assert raised.value is error
        assert not changed
    assert entry.exists() is not removed


@pytest.mark.skipif(os.name != "nt", reason="Windows read-only deletion semantics")
def test_remove_tree_with_native_readonly_file(tmp_path):
    tree = tmp_path / "owned"
    tree.mkdir()
    entry = tree / "object"
    entry.write_bytes(b"git data")
    entry.chmod(stat.S_IREAD)
    assert entry.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    files.remove_tree(tree)
    assert not tree.exists()
