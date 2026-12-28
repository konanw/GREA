"""Pictures of several layers: cube maps, texture arrays and volume textures, and pictures that hold real numbers.

A layer is a ``.png``. Where the values go beyond 0 to 1, as in light and position maps, a PNG cannot hold them: it is then only for looking
at, and the values themselves are in a ``.npy`` next to it (32-bit floats, height x width x channels, top row first).
"""
import array
import struct
import sys

from grea.kernel import unity_texture_data
from grea.recovery.unity.unity_image_files import TextureError

FACES = ("right", "left", "top", "bottom", "front", "back")  # +X, -X, +Y, -Y, +Z, -Z
# Formats that hold real numbers: struct code and channels.
REAL = {15: ("e", 1), 16: ("e", 2), 17: ("e", 4), 18: ("f", 1), 19: ("f", 2), 20: ("f", 4)}


def pixel_bytes(reader, tree):
    """The stored pixels of a texture, from the file itself or from the resource file next to it."""
    from UnityPy.helpers.ResourceReader import get_resource_data

    data = tree.get("image data") or b""
    if not data:
        place = tree["m_StreamData"]
        if not place["path"]:
            raise TextureError("the texture holds no pixels")
        data = get_resource_data(place["path"], reader.assets_file, place["offset"], place["size"])
    return bytes(data)


def _numbers(data, width, height, number):
    code, channels = REAL[number]
    count = width * height * channels
    values = array.array("f", struct.unpack_from(f"<{count}{code}", data))
    return values, channels


def npy(values, width, height, channels):
    """``values`` as a NumPy file, first row on top."""
    if sys.byteorder != "little":
        values = array.array("f", values)
        values.byteswap()
    header = "{'descr': '<f4', 'fortran_order': False, 'shape': (%d, %d, %d), }" % (height, width, channels)
    header += " " * (-(len(header) + 11) % 64) + "\n"
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header.encode("latin-1") + values.tobytes()


def _shown(values, channels, width, height):
    """A picture of real numbers: as they are up to 1, brighter ones pressed together, negative ones by stretching the whole range."""
    from PIL import Image

    finite = [value for value in values if value == value and abs(value) != float("inf")]
    low, high = min(finite, default=0.0), max(finite, default=0.0)
    if low < 0:
        span = (high - low) or 1.0
        level = bytes(int(255 * min(max((value - low) / span, 0), 1)) if value == value else 0 for value in values)
    elif high > 1:
        level = bytes(int(255 * value / (1 + value)) if value == value and value != float("inf") else 255 for value in values)
    else:
        level = bytes(int(255 * min(max(value, 0), 1) + 0.5) if value == value else 0 for value in values)
    if channels == 2:
        level = bytes(part for i in range(0, len(level), 2) for part in (level[i], level[i + 1], 0))
    return Image.frombytes({1: "L", 2: "RGB", 4: "RGBA"}[channels], (width, height), level), low < 0 or high > 1


def picture(data, width, height, number, reader, flip):
    """``(image, values as .npy or None)`` of one layer; Unity stores the bottom row first, except in cube maps."""
    from PIL import Image
    from UnityPy.export.Texture2DConverter import parse_image_data

    reason = unity_texture_data.problem(data, width, height, number)
    if reason:
        raise TextureError(reason)
    if number not in REAL:
        image = parse_image_data(data, width, height, number, reader.version, reader.platform, None, flip)
        return (image if image.mode in ("L", "RGB", "RGBA") else image.convert("RGBA")), None
    values, channels = _numbers(data, width, height, number)
    if flip:
        row = width * channels
        values = array.array("f", b"".join(values[y * row:(y + 1) * row].tobytes() for y in reversed(range(height))))
    image, wide = _shown(values, channels, width, height)
    if channels == 4 and image.getchannel("A").getextrema()[1] == 0:
        image.putalpha(Image.new("L", image.size, 255))  # nothing would be seen otherwise
    return image, npy(values, width, height, channels) if wide else None


def _format(tree, reader, data):
    """The texture format number; an array names it by another list since Unity 2019."""
    if tree.get("m_TextureFormat") is not None:
        return int(tree["m_TextureFormat"])
    from UnityPy.enums.GraphicsFormat import GRAPHICS_TO_TEXTURE_MAP, GraphicsFormat

    number = int(tree["m_Format"])
    if reader.version[0] < 2019:
        return number
    try:
        found = GRAPHICS_TO_TEXTURE_MAP.get(GraphicsFormat(number))
    except ValueError:
        found = None
    if found is None:
        raise TextureError(f"graphics format {number} is not decoded")
    return int(found)


def layers(reader, tree):
    """Yields ``(name of the layer, image, .npy or None)``, and raises TextureError when the layers cannot be told apart."""
    kind, width, height = reader.type.name, tree["m_Width"], tree["m_Height"]
    data = pixel_bytes(reader, tree)
    number = _format(tree, reader, data)
    if kind in ("Cubemap", "CubemapArray"):
        count = max(6, tree.get("m_ImageCount") or 6)
        names = [FACES[i % 6] if count == 6 else f"{i // 6:02d}-{FACES[i % 6]}" for i in range(count)]
        if number in unity_texture_data.CRUNCHED and data[:2] == b"Hx" and data[17:18] > b"\1":
            # All faces are in one packed stream. The decoder knows only single pictures and would write past its memory.
            raise TextureError("the faces are packed into one crunched stream, which is not decoded")
        size = len(data) // count
    else:
        count = tree["m_Depth"]
        names = [f"{i:03d}" for i in range(count)]
        # The smaller versions of an array follow each layer; those of a volume follow the whole of the first one.
        size = len(data) // count if kind == "Texture2DArray" else unity_texture_data.needed(width, height, number)
    if not 0 < count <= 4096 or not size:
        raise TextureError(f"{count} layers of {size} bytes")
    for i, name in enumerate(names):
        yield name, *picture(data[i * size:(i + 1) * size], width, height, number, reader, not kind.startswith("Cube"))
