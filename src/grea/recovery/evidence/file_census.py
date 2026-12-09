"""Read-only, streaming verification of historical file inventories.

Missing evidence is a result, not an omitted denominator. This checks bytes only;
no asset adoption, compilation or semantic correctness is inferred.
"""
import hashlib
from pathlib import Path


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def verify_files(root, records):
    root = Path(root).resolve()
    seen = set()
    result = []
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get('path'), str) or 'sha256' not in row:
            raise ValueError('Expected path and SHA256 for every inventory row')
        relative = row['path']
        if relative in seen:
            raise ValueError('Duplicate inventory path: ' + relative)
        seen.add(relative)
        path = root / relative
        if Path(relative).is_absolute() or '..' in Path(relative).parts or not path.resolve().is_relative_to(root):
            raise ValueError('Inventory path escapes root: ' + relative)
        if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != root and p.is_relative_to(root)):
            raise ValueError('Symbolic inventory path: ' + relative)
        expected = row['sha256']
        if not isinstance(expected, str) or len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
            raise ValueError('Invalid SHA256: ' + relative)
        if not path.is_file():
            result.append(dict(row, state='missing', actualSha256=None))
            continue
        before = path.stat()
        actual = digest(path)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Input changed during census: ' + relative)
        matches = actual == expected and ('bytes' not in row or after.st_size == row['bytes'])
        result.append(dict(row, state='matched' if matches else 'changed', actualSha256=actual))
    return result
