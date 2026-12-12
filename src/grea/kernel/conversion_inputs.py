"""Pinned local inputs shared by the conversion batch commands."""
import hashlib
from pathlib import PureWindowsPath
import re

from grea.kernel.errors import fail
from grea.kernel.io import load, read, safe, sha


def manifest(path, expected):
    path = safe(path)
    raw = read(path)
    if sha(raw) != expected:
        fail("CONVERSION_MANIFEST_CHANGED", path, "Exact manifest SHA-256 required")
    return path, _document(path, raw)


def document(path):
    return _document(path, read(path))


def _document(path, raw):
    data = load(raw)
    if not isinstance(data, dict) or type(data.get("schemaVersion")) is not int or data["schemaVersion"] != 1:
        fail("CONVERSION_SCHEMA", path, "Expected a schemaVersion 1 object")
    return data


def identity(path):
    with path.open("rb") as stream:
        size = path.stat().st_size
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(path=str(path), bytes=size, sha256=digest)


def local_path(parent, value):
    if not isinstance(value, str) or not value or "\x00" in value:
        fail("CONVERSION_PATH", parent, "Expected a literal local path")
    if isinstance(parent, PureWindowsPath):
        path = PureWindowsPath(value)
        drive_absolute = path.is_absolute() and re.fullmatch(r"[A-Za-z]:", path.drive)
        if (path.anchor or "\\" in value) and not drive_absolute:
            fail("CONVERSION_PATH", parent, "Expected a literal local path")
    elif "\\" in value:
        fail("CONVERSION_PATH", parent, "Expected a literal local path")
    return safe(parent / value)


def pinned_file(parent, row, *, verify=True):
    path = local_path(parent, row["path"])
    size, digest = row["bytes"], row["sha256"]
    if (type(size) is not int or size < 0 or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest) or not path.is_file()):
        fail("CONVERSION_FILE_IDENTITY", path, "Expected a regular file, bytes and SHA-256")
    if path.stat().st_size != size or (verify and identity(path)["sha256"] != digest):
        fail("CONVERSION_FILE_CHANGED", path, "File differs from pinned bytes")
    return path


def rows(data, key, *, empty=False):
    value = data.get(key)
    if not isinstance(value, list) or (not value and not empty):
        fail("CONVERSION_SCHEMA", key, f"Expected {'a' if empty else 'a nonempty'} list")
    return value
