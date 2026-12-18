"""Open files built by Unity 6.7 for the search for original art, and for nothing else.

UnityPy 1.25.4 does not know them: the container is UnityFS 9, the serialized files are format 26 and the type trees are
format 33. The container is rewritten as format 8, and objects are read by UnityPy's own class layouts; the new type
trees are skipped by their recorded length. That is enough for textures, sprites, atlases and text assets, which must use
up exactly the bytes recorded for them, and not for scripts. Recovery and analysis therefore do not use this module.

Only that one combination is verified. Everything else, and every inconsistency, raises an error; the caller reports the
file as not checked.
"""

import contextlib
import sys
import threading

from grea.kernel import unityfs_layout
from grea.recovery.unity.unity_source_formats import revision_key

REVISION, SERIALIZED, TYPE_TREE = (6000, 7), 26, 33
STREAMS = (".ress", ".resource")
ALIGNMENT = 16
_LOCK = threading.Lock()
_ACTIVE = threading.local()


class UnverifiedFile(ValueError):
    """Not the verified combination of formats, or not consistent in itself."""


def supported(facts):
    """Whether the container header names the verified formats (the files inside are checked when they are opened)."""
    return facts.get("bundleFormat") == unityfs_layout.NEW and revision_key(facts.get("unityRevision")) == REVISION


@contextlib.contextmanager
def _type_trees_skipped():
    """UnityPy steps over format 33 type trees while this thread opens a file. Other threads, and everything afterwards,
    use its own function."""
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    original = TypeTreeNode.__dict__["parse_blob"]

    def parse_blob(cls, reader, version):
        if not getattr(_ACTIVE, "open", False):
            return original.__func__(cls, reader, version)
        start = reader.Position
        reader.Position = start - 4
        size = reader.read_int()
        magic, found = reader.read_bytes(4), reader.read_int()
        if version != SERIALIZED or magic != b"mhtt" or found != TYPE_TREE:
            raise UnverifiedFile(f"type tree format {found} in serialized format {version}")
        if not 8 < size <= reader.Length - start:
            raise UnverifiedFile("a type tree does not fit the file")
        reader.Position = start + size
        return None

    with _LOCK:
        TypeTreeNode.parse_blob = classmethod(parse_blob)
        _ACTIVE.open = True
        try:
            yield
        finally:
            _ACTIVE.open = False
            TypeTreeNode.parse_blob = original


def _verify(container, nodes):
    """The files UnityPy made of a container are all there and whole; it passes over what it does not recognise."""
    members = getattr(container, "files", None) or {}
    if len(members) != len(nodes):
        raise UnverifiedFile("the container's files were not all opened")
    for name, _, size in nodes:
        member = members.get(name)
        if not hasattr(member, "objects"):
            if member is None or not name.lower().endswith(STREAMS):
                raise UnverifiedFile(f"{name} is not a serialized file")
            continue
        if member.header.version != SERIALIZED or revision_key(str(member.unity_version)) != REVISION:
            raise UnverifiedFile(f"{name}: serialized format {member.header.version} of Unity {member.unity_version}")
        _verify_objects(name, member, size)


def _verify_objects(name, file, size):
    """Objects lie one after the other from the start of the data to the end of the file, so none is missing."""
    header = file.header
    if header.file_size != size or not 0 < header.data_offset <= size:
        raise UnverifiedFile(f"{name} has another size than recorded")
    end = header.data_offset
    for start, length in sorted((obj.byte_start, obj.byte_size) for obj in file.objects.values()):
        if not end <= start < end + ALIGNMENT or length < 0:
            raise UnverifiedFile(f"{name}: the objects do not follow each other")
        end = start + length
    if not end <= size < end + ALIGNMENT or not file.objects:
        raise UnverifiedFile(f"{name}: objects are missing")


def open_file(raw, into=None):
    """The UnityPy environment of one file. ``into`` adds the file to an environment that needs it."""
    import UnityPy
    from UnityPy.helpers.CompressionHelper import decompress_lz4

    nodes = unityfs_layout.parse(raw, decompress_lz4).nodes
    if len({name for name, _, _ in nodes}) != len(nodes):
        raise UnverifiedFile("two files of the container share a name")
    converted = unityfs_layout.to_format_8(raw, decompress_lz4)
    # UnityPy prints what it cannot parse; keep that off the command's JSON output.
    with _type_trees_skipped(), contextlib.redirect_stdout(sys.stderr):
        if into is None:
            into = UnityPy.load(converted)
            container = into.file
        else:
            container = into.load_file(converted)
    _verify(container, nodes)
    return into
