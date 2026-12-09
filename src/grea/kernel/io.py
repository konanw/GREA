"""Bounded immutable reads, strict JSON and create-only output directories.

Derived from the original recovery tool's frozen source; MIT notice in licenses/RECOVERY-ORIGIN-MIT.txt.
"""
import hashlib
import json
from pathlib import Path

from grea.kernel.errors import budget, fail

MAX_BYTES = 32 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + '\n').encode('utf-8')


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(value))


class BoundedIO:
    """Path, read and JSON helpers bound to one failure domain.

    ``relocate`` optionally maps an absolute input path before link checks
    (recovery uses it for declared input relocation).
    """

    sha = staticmethod(sha)
    encoded = staticmethod(encoded)
    write_json = staticmethod(write_json)

    def __init__(self, fail, budget, relocate=None):
        self.fail, self.budget, self.relocate = fail, budget, relocate

    def safe(self, path):
        path = Path(path).absolute()
        if self.relocate is not None:
            path = self.relocate(path)
        if any(p.is_symlink() for p in (path, *path.parents)):
            self.fail('SYMLINK_PATH', str(path), 'Symbolic links are not accepted')
        return path.resolve()

    def inside(self, root, relative):
        if not isinstance(relative, str) or Path(relative).is_absolute():
            self.fail('UNSAFE_PATH', str(relative), 'Expected relative path')
        path = self.safe(root / relative)
        if not path.is_relative_to(root):
            self.fail('UNSAFE_PATH', relative, 'Path escapes root')
        return path

    def read(self, path, max_bytes=MAX_BYTES):
        path = self.safe(path)
        with path.open('rb') as stream:
            raw = stream.read(max_bytes + 1)
        if len(raw) > max_bytes:
            self.fail('BYTE_BUDGET', str(path), 'Input exceeds declared byte budget')
        return raw

    def load(self, raw, max_nodes=3_000_000, max_depth=96):
        fail = self.fail

        def pairs(items):
            out = {}
            for key, value in items:
                if key in out:
                    fail('DUPLICATE_KEY', '$', key)
                out[key] = value
            return out
        result = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs,
                            parse_constant=lambda x: fail('NONFINITE_NUMBER', '$', x))
        self.budget(result, max_nodes=max_nodes, max_depth=max_depth)
        from grea.kernel.legacy_names import normalize
        return normalize(result)  # documents of earlier versions use retired contract names

    def new_output(self, path, inputs=()):
        path = self.safe(path)
        for item in inputs:
            item = self.safe(item)
            if path == item or path.is_relative_to(item) or item.is_relative_to(path):
                self.fail('OUTPUT_OVERLAP', str(path), 'Output overlaps an input')
        if path.exists():
            self.fail('OUTPUT_EXISTS', str(path), 'Use a fresh candidate directory')
        path.mkdir(parents=True, exist_ok=False)
        return path


_default = BoundedIO(fail, budget)
safe, inside, read, load, new_output = _default.safe, _default.inside, _default.read, _default.load, _default.new_output
