"""Recover SimpleSkinnedMeshRenderer baked animation from its float KTX texture.

LayaAir bakes a skinned animation into a floating-point texture: for each frame it
stores every bone's 4x4 skinning matrix as four RGBA pixels (one pixel per matrix
column). The ``.lani`` only carries ``simpleAnimatorOffset.x/y``, which locate the
frame inside the texture::

    frameBasePixel = round(x) + round(y) * boneCount * 4
    bone b uses pixels [frameBasePixel + b*4 .. +4), as the four matrix columns

The stored matrix times the inverse bind pose gives each bone's local transform,
which :func:`grea.recovery.scene3d.linalg.decompose` turns into translation/rotation/
scale. Pixels can hold NaN; those matrices are treated as identity and counted.
"""

import math
import struct

_FORMAT_CODE = {0x881A: "<e", 0x8814: "<f"}  # RGBA16F (half), RGBA32F (float)
_IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


class BakedTextureError(ValueError):
    """The bytes are not a float KTX of baked bone matrices."""


def read_float_ktx(data):
    """Read a floating-point KTX into ``(pixels, width, height, internalFormat)``.

    ``pixels`` is a flat list of RGBA tuples (row-major). Only RGBA16F and RGBA32F
    are accepted; any other internal format raises :class:`BakedTextureError`.
    """
    if data[:7] != b"\xabKTX 11":
        raise BakedTextureError("not a KTX 11 texture")
    internal_format = struct.unpack_from("<I", data, 28)[0]
    width = struct.unpack_from("<I", data, 36)[0]
    height = struct.unpack_from("<I", data, 40)[0]
    code = _FORMAT_CODE.get(internal_format)
    if code is None:
        raise BakedTextureError(f"internal format {internal_format:#x} is not a float KTX")
    key_value_bytes = struct.unpack_from("<I", data, 60)[0]
    start = 68 + key_value_bytes  # 64-byte header + key/value block + a u32 imageSize
    element = struct.calcsize(code)
    component_count = width * height * 4
    end = start + component_count * element
    if end > len(data):
        raise BakedTextureError("float KTX is shorter than its declared image")
    flat = struct.unpack_from(f"<{component_count}{code[1]}", data, start)
    pixels = [tuple(flat[i * 4 : i * 4 + 4]) for i in range(width * height)]
    return pixels, width, height, internal_format


def frame_base_pixel(offset_x, offset_y, bone_count):
    return round(offset_x) + round(offset_y) * bone_count * 4


def frame_matrices(pixels, base_pixel, bone_count):
    """Assemble one frame's per-bone 4x4 matrices (row-major) from the texture.

    The four pixels of a bone are the four columns of its matrix. Returns
    ``(matrices, invalid)`` where any matrix holding a non-finite value is replaced
    by identity and counted in ``invalid``.
    """
    matrices, invalid = [], 0
    for bone in range(bone_count):
        first = base_pixel + bone * 4
        if first + 4 > len(pixels):
            raise BakedTextureError("baked frame runs past the end of the texture")
        columns = pixels[first : first + 4]
        matrix = tuple(columns[column][row] for row in range(4) for column in range(4))
        if not all(math.isfinite(value) for value in matrix):
            matrix = _IDENTITY
            invalid += 1
        matrices.append(matrix)
    return matrices, invalid
