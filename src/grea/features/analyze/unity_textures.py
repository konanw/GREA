"""Pixels of Unity textures that the library cannot decode safely, or that are kept outside the bundle.

WeChat's texture tool for Unity mini games takes the pixels out of every texture and leaves a file name in their place:
one byte with its length, then ``<texture>.<hash>``. The pixels are an ordinary ASTC or PNG file of that name on the
server, and so in the download cache (``Assets/Textures/astc/<width>/<name>.txt``). The texture still states its old
format and size, and a native decoder that trusts them reads far beyond the few bytes there are.
"""

import contextlib
import re
from urllib.parse import unquote

from .texture_files import ASTC, open_image

PICTURES = (ASTC, b"\x89PNG")
STUB = re.compile(r"(.+\.[0-9a-f]{8})(?:_\d*#+)?")
# Bytes of one 4x4 block by texture format number; the native decoders do not check the length of their input.
BLOCKS = {10: 8, 12: 16, 24: 16, 25: 16, 26: 8, 27: 16, 34: 8, 41: 8, 42: 8, 43: 16, 44: 16, 45: 8, 46: 8, 47: 16}
BITS = {30: 2, 31: 2, 32: 4, 33: 4}  # PVRTC


def key(name):
    """One spelling of a texture file name; the server's names are URL-encoded."""
    return unquote(name)


def stub(data):
    """The file name a texture holds instead of pixels, or None."""
    data = bytes(data[:260])
    if not 10 < len(data) < 258 or data[0] != len(data) - 1:
        return None
    try:
        match = STUB.fullmatch(data[1:].decode("utf-8"))
    except UnicodeDecodeError:
        return None
    return key(match[1]) if match else None


def needed(width, height, number):
    """The fewest bytes a texture of this size and format has, or 0 when its decoder checks for itself."""
    if number in BLOCKS:
        return (width + 3) // 4 * ((height + 3) // 4) * BLOCKS[number]
    return width * height * BITS.get(number, 0) // 8


@contextlib.contextmanager
def safe_decoding(files):
    """Let the library decode a texture only when its data is complete. ``files``: {name: callable returning the bytes}
    of the texture tool's pictures, which stand in for the names left in the textures."""
    from PIL import Image
    from UnityPy.export import Texture2DConverter

    original = Texture2DConverter.parse_image_data

    def parse(image_data, width, height, texture_format, *args, **kwargs):
        number = int(texture_format)
        if len(image_data) < needed(width, height, number):
            opener = files.get(stub(image_data))
            if opener is None:
                raise ValueError("the texture holds less data than its size needs")
            image = open_image(opener()).convert("RGBA")
            if image.size != (width, height):
                image = image.resize((width, height))
            # The texture tool keeps Unity's row order, bottom row first.
            flip = args[3] if len(args) > 3 else kwargs.get("flip", True)
            return image.transpose(Image.Transpose.FLIP_TOP_BOTTOM) if flip else image
        return original(image_data, width, height, texture_format, *args, **kwargs)

    Texture2DConverter.parse_image_data = parse
    try:
        yield
    finally:
        Texture2DConverter.parse_image_data = original
