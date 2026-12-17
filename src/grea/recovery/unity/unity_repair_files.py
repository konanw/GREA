"""File handling shared by the repairs that compare a converted project with its source bundles."""
import fnmatch
import hashlib
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

from grea.recovery.unity.unity_bundle_provider import ReaderError, bundle_reader, in_process


def bundle_files(directories, include="*"):
    """Every bundle in the directories, in name order."""
    paths = [Path(d) / n for d in directories for n in sorted(os.listdir(d)) if fnmatch.fnmatch(n, include)]
    return [p for p in paths if p.is_file() and p.suffix != ".json"]


def map_bundles(read, bundles, jobs, python=None):
    """Yield (path, read(path) or None, error or None) for every bundle, in order.

    `python` is the UnityPy provider, used when this process cannot import UnityPy itself."""
    def rows(results):
        for path, result in results:
            try:
                yield path, result(), None
            except ReaderError as error:
                yield path, None, str(error)[:200]
            except Exception as error:  # one damaged bundle must not hide the others
                yield path, None, f"{type(error).__name__}: {error}"[:200]
    if not in_process(python):
        with bundle_reader(python) as call, ThreadPoolExecutor(jobs) as pool:
            yield from rows([(path, pool.submit(call, read, path).result) for path in bundles])
        return
    if jobs == 1:
        yield from rows((path, lambda path=path: read(path)) for path in bundles)
        return
    with ProcessPoolExecutor(jobs) as pool:
        yield from rows([(path, pool.submit(read, path).result) for path in bundles])


class Changes:
    """Replacements inside one project. `write=False` only plans them; `keep` receives the original files."""

    def __init__(self, project, write, keep=None):
        self.project, self.write, self.keep = Path(project), write, keep

    def replace(self, path, old, new):
        """Record of one replacement; `old` is None for a file that does not exist yet."""
        relative = path.relative_to(self.project).as_posix()
        if self.write:
            if self.keep is not None and old is not None:
                kept = self.keep / relative
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_bytes(old)
            path.write_bytes(new)
        return dict(path=relative, sha256=None if old is None else hashlib.sha256(old).hexdigest(),
                    newSha256=hashlib.sha256(new).hexdigest())
