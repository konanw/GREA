"""Repair and open a LayaAir config-table package.

LayaAir stores batched configuration JSON in a ZIP whose leading byte ``'P'``
(0x50) has been dropped, so the file begins ``4b 03 04 14`` instead of
``50 4b 03 04 14``. Prepending the byte restores a standard ZIP whose entries are
configuration JSON files.
"""

import io
import json
import zipfile

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_ENTRY_BYTES = 32 * 1024 * 1024


class ConfigArchiveError(ValueError):
    """The bytes look like a headless config ZIP but could not be opened."""


def repaired_bytes(data):
    """Prepend the dropped ``'P'`` so the buffer is a standard ZIP."""
    return b"\x50" + bytes(data)


def entries(data):
    """Yield ``(name, raw, document)`` for each file in a repaired config archive.

    ``document`` is the parsed JSON when the entry decodes as JSON, otherwise
    ``None``. Directory members and oversized entries are skipped. Names are kept
    relative; any absolute or parent path makes the archive invalid.
    """
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ConfigArchiveError("config archive exceeds the byte budget")
    try:
        archive = zipfile.ZipFile(io.BytesIO(repaired_bytes(data)))
    except zipfile.BadZipFile as error:
        raise ConfigArchiveError(f"not a repairable config ZIP: {error}")
    with archive:
        names = archive.namelist()
        if len(names) > MAX_ENTRIES:
            raise ConfigArchiveError(f"config archive has {len(names)} entries, over the limit")
        for name in names:
            if name.endswith("/"):
                continue
            if name.startswith("/") or name.startswith("\\") or ".." in name.replace("\\", "/").split("/"):
                raise ConfigArchiveError(f"unsafe entry path {name!r} in config archive")
            info = archive.getinfo(name)
            if info.file_size > MAX_ENTRY_BYTES:
                raise ConfigArchiveError(f"config entry {name!r} exceeds the byte budget")
            raw = archive.read(name)
            try:
                document = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                document = None
            yield name, raw, document
