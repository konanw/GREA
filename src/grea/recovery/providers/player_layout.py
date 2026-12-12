"""Materialize an explicit UnityWebData player and its managed type layouts."""

import re
import struct


def player_members(raw):
    signature = b"UnityWebData1.0\0"
    cursor = len(signature) + 4
    if not raw.startswith(signature) or len(raw) < cursor:
        raise ValueError("Managed layout export requires a UnityWebData1.0 player snapshot")
    end, = struct.unpack_from("<I", raw, len(signature))
    if not cursor <= end <= len(raw):
        raise ValueError("Invalid player snapshot header")
    entries = {}
    paths = set()
    while cursor < end:
        if cursor + 12 > end or len(entries) >= 4096:
            raise ValueError("Invalid player snapshot directory")
        offset, size, length = struct.unpack_from("<III", raw, cursor)
        cursor += 12
        if not 1 <= length <= 512 or cursor + length > end or not end <= offset <= len(raw) - size:
            raise ValueError("Invalid player snapshot entry")
        name = raw[cursor:cursor + length].decode("utf-8")
        cursor += length
        parts = name.split("/")
        if any(part in ("", ".", "..") or not re.fullmatch(r"[A-Za-z0-9_ .-]+", part)
               or part.endswith((" ", "."))
               or re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part, re.I)
               for part in parts):
            raise ValueError("Unsafe player snapshot member")
        key = name.casefold()
        if key in paths:
            raise ValueError("Conflicting player snapshot members")
        paths.add(key)
        entries[name] = offset, size
    if "globalgamemanagers" not in entries or not any(n.startswith("Managed/") and n.endswith(".dll") for n in entries):
        raise ValueError("Player snapshot requires globalgamemanagers and Managed assemblies")
    previous = end
    for offset, size in sorted(entries.values()):
        if offset < previous:
            raise ValueError("Overlapping player snapshot data")
        previous = offset + size
    if any(any("/".join(n.split("/")[:i]) in paths for i in range(1, len(n.split("/")))) for n in paths):
        raise ValueError("File/directory collision in player snapshot")
    return entries


def stage_player(raw, directory):
    entries = player_members(raw)
    directory.mkdir()
    for name, (offset, size) in entries.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(memoryview(raw)[offset:offset + size])
    return len(entries)
