"""Open containers built by Unity 6.7 for the search for original art, which must not miss anything.

Reading goes through ``unity_67_source`` like everywhere else. This module adds what the release check needs on top: only
the Unity version it was verified with is accepted, and every file of the container must have been opened. Everything else,
and every inconsistency, raises an error; the caller reports the file as not checked.
"""

import contextlib
import sys

from grea.kernel import unityfs_layout
from grea.recovery.unity import unity_67_source
from grea.recovery.unity.unity_source_formats import EXPORT_SERIALIZED_FORMAT, revision_key

REVISION = (6000, 7)
STREAMS = (".ress", ".resource")


class UnverifiedFile(ValueError):
    """Not the verified combination of formats, or not consistent in itself."""


def supported(facts):
    """Whether the container header names the verified formats (the files inside are checked when they are opened)."""
    return facts.get("bundleFormat") == unityfs_layout.NEW and revision_key(facts.get("unityRevision")) == REVISION


def _verify(container, names):
    """The files UnityPy made of a container are all there; it passes over what it does not recognise."""
    members = getattr(container, "files", None) or {}
    if len(members) != len(names):
        raise UnverifiedFile("the container's files were not all opened")
    for name in names:
        member = members.get(name)
        if not hasattr(member, "objects"):
            if member is None or not name.lower().endswith(STREAMS):
                raise UnverifiedFile(f"{name} is not a serialized file")
        elif member.header.version != EXPORT_SERIALIZED_FORMAT or revision_key(str(member.unity_version)) != REVISION or not member.objects:
            raise UnverifiedFile(f"{name}: serialized format {member.header.version} of Unity {member.unity_version}")


def open_file(raw, into=None):
    """The UnityPy environment of one file. ``into`` adds the file to an environment that needs it."""
    import UnityPy
    from UnityPy.helpers.CompressionHelper import decompress_lz4

    names = [name for name, _, _ in unityfs_layout.parse(raw, decompress_lz4).nodes]
    if len(set(names)) != len(names):
        raise UnverifiedFile("two files of the container share a name")
    converted = unity_67_source.rewrite(raw)
    # UnityPy prints what it cannot parse; keep that off the command's JSON output.
    with contextlib.redirect_stdout(sys.stderr):
        if into is None:
            into = UnityPy.load(converted)
            container = into.file
        else:
            container = into.load_file(converted)
    _verify(container, names)
    return into
