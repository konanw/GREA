"""Strip the variable-length prefix Tuanjie writes before a standard UnityFS AssetBundle.

Tuanjie (a Unity fork) ships some AssetBundles with a random prefix of K bytes (K is 0..63 and differs
per file) placed before an otherwise byte-complete standard UnityFS container. Removing the prefix yields
the exact standard UnityFS bytes, which the pinned reader then reads unchanged; no key, AES or XOR is
involved, and the block data is not encrypted.

The prefix is found by locating the UnityFS signature and confirming the container's own recorded size
reaches exactly the end of the file. That size check is strict: it refuses any offset that does not
reconstruct a whole container, so a signature that merely appears inside the payload is never mistaken
for the start, and a truncated or padded file is refused rather than cut at the wrong place.

The module is pure byte handling with no Unity library; ``normalize`` is a no-op for bytes that are not a
(possibly prefixed) UnityFS container, mirroring ``unity_67_source.rewrite``.
"""
import struct

SIGNATURE = b"UnityFS\0"
# The signature sits after at most a 63-byte prefix; the window keeps the search near the start so a
# signature deep inside block data is never considered. The size check below is the real guard.
SEARCH_LIMIT = 519
WINDOW = SEARCH_LIMIT + len(SIGNATURE)
HEADER_BYTES = WINDOW + 256  # the signature at its last place, then the version strings and the size
_SIZE = struct.Struct(">q")  # the container size, big-endian, after the version strings


def _recorded_size(raw, magic):
    """The container size recorded in the UnityFS header at offset ``magic``, or None when it is cut off."""
    at = magic + len(SIGNATURE) + 4  # the signature, then the format version (big-endian u32)
    generation = raw.find(b"\0", at, at + 64)  # the "5.x.x" generation string
    if generation < 0:
        return None
    revision = raw.find(b"\0", generation + 1, generation + 1 + 64)  # the engine revision string
    if revision < 0 or revision + 1 + _SIZE.size > len(raw):
        return None
    return _SIZE.unpack_from(raw, revision + 1)[0]


def prefix_length(raw):
    """How many bytes precede a whole standard UnityFS container, or None when ``raw`` is not one.

    Returns 0 when the container already starts at the first byte. A positive length is only returned
    when the container's recorded size reaches exactly the end of the file, so the result always names a
    byte-complete container with nothing before or after it.
    """
    return container_start(raw, len(raw))


def container_start(header, file_size):
    """:func:`prefix_length` of a file from its first bytes and its size; ``HEADER_BYTES`` of them are enough."""
    magic = header.find(SIGNATURE, 0, SEARCH_LIMIT)
    if magic < 0:
        return None
    size = _recorded_size(header, magic)
    if size is None or magic + size != file_size:
        return None
    return magic


def strip_prefix(raw):
    """The standard UnityFS bytes with any Tuanjie prefix removed, or None when ``raw`` is not a
    (possibly prefixed) UnityFS container whose recorded size matches the file."""
    magic = prefix_length(raw)
    if magic is None:
        return None
    return raw if magic == 0 else raw[magic:]


def looks_prefixed(header):
    """Whether the start of a file carries a UnityFS signature after a non-empty prefix.

    A cheap pre-check for callers that would otherwise read a whole large file for nothing; it never
    confirms the container, so ``strip_prefix`` still has to validate the size against the whole file.
    """
    return 0 < header.find(SIGNATURE, 0, SEARCH_LIMIT)


def normalize(raw):
    """``raw`` with a validated Tuanjie prefix removed, or ``raw`` unchanged when there is none."""
    magic = prefix_length(raw)
    return raw[magic:] if magic else raw
