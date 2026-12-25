"""Pixels of Unity textures that the library cannot decode safely, or that are kept outside the bundle.

WeChat's texture tool for Unity mini games takes the pixels out of every texture and leaves a file name in their place:
one byte with its length, then ``<texture>.<hash>``. The pixels are an ordinary ASTC or PNG file of that name on the
server, and so in the download cache (``Assets/Textures/astc/<width>/<name>.txt``). The texture still states its old
format and size, and a native decoder that trusts them reads far beyond the few bytes there are.
"""

import contextlib

from grea.kernel.unity_texture_data import key, needed, stub

from .texture_files import ASTC, open_image

__all__ = ["PICTURES", "key", "needed", "safe_decoding", "stub"]
PICTURES = (ASTC, b"\x89PNG")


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
