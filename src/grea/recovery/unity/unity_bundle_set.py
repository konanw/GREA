"""The bundles of one source, and following references from one bundle into another.

A bundle refers to an object in another one by the name of the serialized file inside it. ``BundleSet`` finds that file:
in the same directory first, then anywhere in the source. ``OpenBundle`` is one package with whatever it refers to
loaded next to it, and is thrown away after the package, so a large source is never held in memory.
"""
import contextlib
import os
import sys
from pathlib import Path

from grea.kernel import unityfs_layout
from grea.recovery.unity import unity_67_source, unity_tuanjie
from grea.recovery.unity.unity_source_formats import REVISION_VARIABLE, _assume_revision, _members


class MissingReference(LookupError):
    """The object is in a file that is not part of the source."""


def cab_name(path):
    """The name a bundle member is referenced by: the last part of ``archive:/CAB-x/CAB-x``, in lower case."""
    return path.replace("\\", "/").rsplit("/", 1)[-1].lower()


@contextlib.contextmanager
def quiet():
    """UnityPy prints parse failures; keep them off a command's JSON output, as the source loader does."""
    with contextlib.redirect_stdout(sys.stderr), _assume_revision(os.environ.get(REVISION_VARIABLE)):
        yield


def _header_names(path):
    """The names of the files in a bundle, from its header alone."""
    from UnityPy.helpers.CompressionHelper import decompress_lz4, decompress_lzma

    with path.open("rb") as stream:
        start = unity_tuanjie.container_start(stream.read(unity_tuanjie.HEADER_BYTES), path.stat().st_size)
        if start is None:
            raise unityfs_layout.LayoutError("not a whole UnityFS container")
        return unityfs_layout.file_names(stream, start, decompress_lz4, decompress_lzma)


class BundleSet:
    """``entries`` is ``[(absolute_path, relative_name)]``, every readable bundle of the source.

    ``index`` is ``{serialized file name: [bundle, ...]}`` when it is known already; otherwise it is read from the headers when first needed."""

    def __init__(self, entries, index=None):
        self.paths = {relative: Path(absolute) for absolute, relative in entries}
        self.ambiguous = {}  # {file name: (bundle chosen first, how many hold it)}, of the references followed
        self._index = index

    def open(self, relative):
        return OpenBundle(self, relative)

    def same_directory(self, one, other):
        return self.paths[one].parent == self.paths[other].parent

    def neighbours(self, relative):
        """The other bundles of the same directory, by name."""
        return sorted(other for other in self.paths if other != relative and self.same_directory(relative, other))

    def _names(self, path):
        try:
            return _header_names(path)
        except (OSError, ValueError):
            pass  # another container or an unusual header: ask the reader, which decodes the whole file
        try:
            return [member.name for member in load_members(new_environment(), path)]
        except Exception:  # noqa: BLE001 - a bundle nothing can be found in; its own export reports it
            return []

    def find(self, name, near):
        """The bundle holding the serialized file ``name``, preferring the directory of the bundle ``near``."""
        if self._index is None:
            self._index = {}
            for relative in sorted(self.paths):
                for found in self._names(self.paths[relative]):
                    self._index.setdefault(cab_name(found), []).append(relative)
        holders = self._index.get(name)
        if not holders:
            raise MissingReference(f"{name} is in no bundle of the source")
        chosen = min(holders, key=lambda relative: (not self.same_directory(relative, near), relative))
        if len(holders) > 1:
            self.ambiguous.setdefault(name, (chosen, len(holders)))
        return chosen


def new_environment():
    import UnityPy

    # Without a path UnityPy searches the working directory for every reference it cannot resolve.
    return UnityPy.Environment(path="")


def load_members(environment, path):
    """The serialized files of one bundle, read into ``environment`` in the formats the reader knows."""
    data = unity_67_source.rewrite(unity_tuanjie.normalize(path.read_bytes()))
    return list(_members(environment.load_file(data, name=str(path))))


class OpenBundle:
    """One bundle of a set, with the bundles it refers to loaded on demand."""

    def __init__(self, bundles, relative):
        self._bundles = bundles
        self._environment = new_environment()
        self._files, self._sources, self._loaded = {}, {}, {}
        self.members = self.load(relative)

    def load(self, relative):
        if relative not in self._loaded:
            members = self._loaded[relative] = load_members(self._environment, self._bundles.paths[relative])
            for member in members:
                self._files.setdefault(cab_name(member.name), member)
                self._sources[id(member)] = relative
        return self._loaded[relative]

    def source(self, reader):
        """The bundle an object comes from."""
        return self._sources[id(reader.assets_file)]

    def follow(self, file, pointer):
        """The object a pointer in ``file`` names; raises MissingReference when the source does not hold it."""
        target = file
        if pointer.m_FileID:
            if not 0 < pointer.m_FileID <= len(file.externals):
                raise MissingReference(f"file {pointer.m_FileID} is not listed")
            name = cab_name(file.externals[pointer.m_FileID - 1].path)
            if name not in self._files:
                self.load(self._bundles.find(name, self._sources[id(file)]))
            target = self._files[name]
        if pointer.m_PathID not in target.objects:
            raise MissingReference(f"{target.name} holds no object {pointer.m_PathID}")
        return target.objects[pointer.m_PathID]
