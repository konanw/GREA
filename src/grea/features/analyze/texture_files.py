"""Open a picture of a game package: ordinary pictures, and GPU textures in ASTC and KTX files, also zlib-packed ones.

Creator and Egret publish textures for the phone's GPU; the suffix says little, since ASTC data is also stored as
``.pvr``. Decoding needs ``texture2ddecoder``, which comes with the UnityPy environment.
"""

import io
import struct
import zlib
from pathlib import Path

SUFFIXES = (".astc", ".pvr", ".ktx", ".pkm")
ASTC, KTX, PKM, BASIS = b"\x13\xab\xa1\x5c", b"\xabKTX 11\xbb\r\n\x1a\n", b"PKM ", b"sB\x13\x00"
LIMIT = 256 * 1024 * 1024
# glInternalFormat of KTX files -> (decoder, bytes of one 4x4 block); ASTC formats are computed.
ETC = {0x8D64: ("decode_etc1", 8), 0x9274: ("decode_etc2", 8), 0x9276: ("decode_etc2a1", 8), 0x9278: ("decode_etc2a8", 16)}
ASTC_BLOCKS = ((4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8), (10, 5), (10, 6), (10, 8), (10, 10), (12, 10), (12, 12))
PKM_FORMATS = {0: 0x8D64, 1: 0x9274, 3: 0x9278, 4: 0x9276}


class Unsupported(ValueError):
    """The file is a texture of a kind that is not decoded here."""


def available():
    from importlib.util import find_spec

    return find_spec("texture2ddecoder") is not None


def open_image(source):
    """A PIL image of ``source`` (bytes or a path); GPU textures are decoded to RGBA."""
    from PIL import Image

    raw = source if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    if raw[:1] == b"\x78" and len(raw) > 2 and int.from_bytes(raw[:2], "big") % 31 == 0:
        unpacker = zlib.decompressobj()
        try:
            raw = unpacker.decompress(bytes(raw), LIMIT)
        except zlib.error as error:
            raise ValueError(f"the packed texture is damaged: {error}") from error
    texture = _texture(raw)
    if texture is None:
        return Image.open(io.BytesIO(raw))
    width, height, decoder, arguments, payload, needed = texture
    if not 0 < width <= 16384 or not 0 < height <= 16384 or len(payload) < needed:
        raise ValueError("the texture holds less data than its size needs")
    try:
        import texture2ddecoder
    except ImportError as error:
        raise Unsupported("texture2ddecoder is not installed") from error
    return Image.frombytes("RGBA", (width, height), getattr(texture2ddecoder, decoder)(bytes(payload[:needed]), width, height, *arguments),
                           "raw", "BGRA")


def _texture(raw):
    """(width, height, decoder, its arguments, data, bytes needed) of a GPU texture, or None for an ordinary picture."""
    if raw.startswith(ASTC):
        if len(raw) < 16:
            raise ValueError("the ASTC file is cut short")
        width, height = (int.from_bytes(raw[at:at + 3], "little") for at in (7, 10))
        return _astc(width, height, (raw[4], raw[5]), raw[16:])
    if raw.startswith(KTX):
        order = "<" if raw[12:16] == b"\x01\x02\x03\x04" else ">"
        number, _, width, height = struct.unpack_from(order + "4I", raw, 28)
        at = 64 + struct.unpack_from(order + "I", raw, 60)[0]
        size = struct.unpack_from(order + "I", raw, at)[0]
        return _format(number, width, height, raw[at + 4:at + 4 + size])
    if raw.startswith(PKM):
        kind, width, height = struct.unpack_from(">HHH", raw, 6)
        return _format(PKM_FORMATS.get(kind, 0), width, height, raw[16:])
    if raw.startswith(BASIS):
        raise Unsupported("Basis Universal textures are not decoded")
    return None


def _format(number, width, height, payload):
    for first in (0x93B0, 0x93D0):  # linear and sRGB ASTC
        if first <= number < first + len(ASTC_BLOCKS):
            return _astc(width, height, ASTC_BLOCKS[number - first], payload)
    if number not in ETC:
        raise Unsupported(f"texture format {number:#x} is not decoded")
    decoder, block = ETC[number]
    return width, height, decoder, (), payload, (width + 3) // 4 * ((height + 3) // 4) * block


def _astc(width, height, block, payload):
    if block not in ASTC_BLOCKS:
        raise ValueError("invalid ASTC block size")
    return width, height, "decode_astc", block, payload, -(-width // block[0]) * -(-height // block[1]) * 16
