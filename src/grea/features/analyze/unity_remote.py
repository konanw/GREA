"""Unity files a game downloaded after start, read beside its package.

A mini game keeps its Player data and bundles on a server; the WeChat runtime stores them in ``__GAME_FILE_CACHE`` under
their own names, already decompressed. A cache, an index of URLs or a mirror of the server holds the same files, so they
are handed to the Unity reader like files of the package. A cache only holds what was played, and may keep older
versions of a bundle beside the current one: the files come newest first, and the reader takes each bundle once.
"""

from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from . import unity_files, unity_textures
from .package_reader import MAX_MEMBERS, Member, _directory_members

CONTAINER = "remote"
HEADS = (b"UnityFS\0", *unity_files.WEB_DATA)


def is_remote(member):
    """Whether a member was downloaded, or is part of a downloaded file."""
    return member.container.split("!", 1)[0] == CONTAINER


def _data_name(name):
    """The name of WebGL Player data without its compression suffix, or None: the same build keeps it everywhere."""
    lower = name.lower()
    return lower[:lower.index(".data.unityweb")] if ".data.unityweb" in lower else None


def members(remote):
    """(Unity members of the remote files, {name: member} of the texture tool's pictures, files seen, their bytes)."""
    files, skipped = {}, []
    for root in remote.mirrors:
        for member in _directory_members(root, skipped):
            files.setdefault(root / member.path, member)
    for url, (path, size) in remote.files.items():
        if path not in files and len(files) < MAX_MEMBERS:
            name = str(PurePosixPath(unquote(urlsplit(url).path).lstrip("/")))
            files[path] = Member(name, size, "", lambda limit, path=path: _read(path, limit), lambda path=path: path.open("rb"))
    found, textures = [], {}
    for path, member in files.items():
        head = member.read(18) if member.size > 32 else b""
        if head.startswith(HEADS) or _data_name(member.name):
            member.container, member.head = CONTAINER, head
            found.append((path.stat().st_mtime, member))
        elif head.startswith(unity_textures.PICTURES) and member.name.endswith(".txt"):
            textures[unity_textures.key(member.name[:-4])] = member
    found.sort(key=lambda row: (-row[0], row[1].path))
    return [member for _, member in found], textures, len(files), sum(member.size for member in files.values())


def _read(path, limit):
    with path.open("rb") as stream:
        return stream.read() if limit is None else stream.read(limit)


def unique_data(rows):
    """The WebGL data files among ``rows`` without a second copy of the same build; a plain copy wins over a packed one."""
    chosen = {}
    for member in rows:
        key = _data_name(member.name) or member.location
        plain = member.read(18).startswith(unity_files.WEB_DATA)
        if key not in chosen or plain and not chosen[key][1]:
            chosen[key] = (member, plain)
    return [member for member, _ in chosen.values()]
