"""Open the picture files of a package and cut the single pictures out of its atlases."""

import struct
from functools import lru_cache
from io import BytesIO

from PIL import Image

MAX_PIXELS = 64_000_000
# glInternalFormat of KTX files: ASTC LDR and sRGB block sizes, and the two ETC families.
ASTC = ((4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8), (10, 5), (10, 6), (10, 8), (10, 10), (12, 10), (12, 12))
ETC = {0x8D64: ("decode_etc1", 8), 0x9274: ("decode_etc2", 8), 0x9275: ("decode_etc2", 8), 0x9278: ("decode_etc2a8", 16), 0x9279: ("decode_etc2a8", 16)}


class PictureProblem(ValueError):
    """The file is no picture this module can open."""


def _blocks(raw, size, block, decoder, *arguments):
    import texture2ddecoder

    width, height = size
    needed = ((width + block[0] - 1) // block[0]) * ((height + block[1] - 1) // block[1]) * block[2]
    if min(size) < 1 or width * height > MAX_PIXELS or len(raw) < needed:
        raise PictureProblem(f"A compressed picture of {width}x{height} does not match its {len(raw)} bytes")
    return Image.frombytes("RGBA", size, getattr(texture2ddecoder, decoder)(raw[:needed], width, height, *arguments), "raw", "BGRA")


def _ktx(raw):
    order = raw[12:16]
    if order not in (b"\x01\x02\x03\x04", b"\x04\x03\x02\x01") or len(raw) < 68:
        raise PictureProblem("Damaged KTX header")
    mark = "<" if order == b"\x01\x02\x03\x04" else ">"
    _, _, _, kind, _, width, height, depth, layers, faces, _, notes = struct.unpack(mark + "12I", raw[16:64])
    if depth > 1 or layers > 1 or faces > 1:
        raise PictureProblem("Only flat KTX pictures are supported")
    start = 64 + notes
    size = struct.unpack(mark + "I", raw[start:start + 4])[0]
    data = raw[start + 4:start + 4 + size]
    for first in (0x93B0, 0x93D0):
        if first <= kind < first + len(ASTC):
            block = ASTC[kind - first]
            return _blocks(data, (width, height), (*block, 16), "decode_astc", *block)
    if kind in ETC:
        name, size = ETC[kind]
        return _blocks(data, (width, height), (4, 4, size), name)
    raise PictureProblem(f"KTX format 0x{kind:x} is not supported")


def open_picture(raw):
    """Any picture file a package may point to, as RGBA."""
    if raw[:7] == b"\xabKTX 11":
        return _ktx(raw)
    if raw[:4] == b"\x13\xab\xa1\x5c" and len(raw) > 16:
        width, height = (int.from_bytes(raw[start:start + 3], "little") for start in (7, 10))
        return _blocks(raw[16:], (width, height), (raw[4], raw[5], 16), "decode_astc", raw[4], raw[5])
    try:
        image = Image.open(BytesIO(raw))
        if image.format not in ("PNG", "JPEG", "WEBP") or image.size[0] * image.size[1] > MAX_PIXELS:
            raise PictureProblem(f"{image.format} picture of {image.size[0]}x{image.size[1]} is not supported")
        return image.convert("RGBA")
    except (OSError, SyntaxError) as error:
        raise PictureProblem("Not a picture file") from error


@lru_cache(maxsize=4)
def atlas_picture(path, alpha=None):
    """An atlas file. The last few stay open: pictures are cut package by package.

    ``alpha`` is a second file with the opacity as grey, which publishers for phones write when the format of the atlas has none."""
    picture = open_picture(path.read_bytes())
    if alpha:
        opacity = open_picture(alpha.read_bytes()).getchannel("G")
        picture.putalpha(opacity if opacity.size == picture.size else opacity.resize(picture.size, Image.LANCZOS))
    return picture


def cut(atlas, sprite, recorded=None):
    """One picture from its atlas, turned back and with its transparent border restored.

    ``recorded`` is the atlas size the package was published with: a game may ship the atlas at another scale."""
    x, y, width, height = sprite["rect"]
    if recorded and all(recorded) and tuple(recorded) != atlas.size:
        across, down = atlas.size[0] / recorded[0], atlas.size[1] / recorded[1]
        box = (round(x * across), round(y * down), round((x + width) * across), round((y + height) * down))
        piece = atlas.crop(box)
        if width and height:
            piece = piece.resize((width, height), Image.LANCZOS)
    else:
        if x < 0 or y < 0 or x + width > atlas.size[0] or y + height > atlas.size[1]:
            raise PictureProblem(f"The picture at {x},{y} of {width}x{height} lies outside its atlas of {atlas.size[0]}x{atlas.size[1]}")
        piece = atlas.crop((x, y, x + width, y + height))
    if sprite["rotated"]:
        piece = piece.transpose(Image.ROTATE_90 if sprite["turn"] == "clockwise" else Image.ROTATE_270)
    size, offset = tuple(sprite["size"]), tuple(sprite["offset"])
    if piece.size == size and offset == (0, 0):
        return piece
    whole = Image.new("RGBA", size)
    whole.paste(piece, offset)
    return whole
