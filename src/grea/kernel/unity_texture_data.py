"""Whether a Unity texture holds the pixels its format and size call for. Pure checks, no Unity library.

A native decoder trusts the stated size and reads past data that is shorter, which ends the process. Mini-game packages
do contain such textures: WeChat's texture tool takes the pixels out and leaves a file name in their place, one byte with
its length and then ``<texture>.<hash>``. Check first, decode after.
"""
import re
import struct
from urllib.parse import unquote

STUB = re.compile(r"(.+\.[0-9a-f]{8})(?:_\d*#+)?")
LARGEST_SIDE = 16384
# Bytes of one 4x4 block by texture format number; the native decoders do not check the length of their input.
BLOCKS = {10: 8, 11: 16, 12: 16, 24: 16, 25: 16, 26: 8, 27: 16, 34: 8, 35: 8, 36: 16, 41: 8, 42: 8, 43: 16, 44: 16, 45: 8,
          46: 8, 47: 16, 60: 8, 61: 8}
PVRTC = {30: 2, 31: 2, 32: 4, 33: 4}  # bits per pixel
PIXELS = {1: 1, 2: 2, 3: 3, 4: 4, 5: 4, 6: 16, 7: 2, 8: 3, 9: 2, 13: 2, 14: 4, 15: 2, 16: 4, 17: 8, 18: 4, 19: 8, 20: 16,
          22: 4, 62: 2, 63: 1, 72: 4, 73: 6, 74: 8, 75: 1, 76: 2, 77: 3, 78: 4, 79: 2, 80: 4, 81: 6, 82: 8}  # bytes per pixel
ASTC_SIDES = (4, 5, 6, 8, 10, 12)  # of the square blocks of formats 48-53, 54-59 and 66-71; a block has 16 bytes
CRUNCHED = {28, 29, 64, 65}
CRUNCH_HEADER = struct.Struct(">2sHHIHHH")  # magic, header size and check, data size and check, width, height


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
    """The fewest bytes a texture of this size and format has, or 0 for a format whose size is not fixed or not known."""
    if number in BLOCKS:
        return (width + 3) // 4 * ((height + 3) // 4) * BLOCKS[number]
    for first in (48, 54, 66):
        if first <= number < first + len(ASTC_SIDES):
            side = ASTC_SIDES[number - first]
            return -(-width // side) * -(-height // side) * 16
    return width * height * PVRTC.get(number, 0) // 8 or width * height * PIXELS.get(number, 0)


def problem(data, width, height, number):
    """Why these bytes must not be handed to a decoder, or None when they are complete."""
    if not 0 < width <= LARGEST_SIDE or not 0 < height <= LARGEST_SIDE:
        return f"the texture states a size of {width}x{height}"
    if number in CRUNCHED:
        if len(data) < CRUNCH_HEADER.size:
            return "the packed texture is cut short"
        magic, _, _, size, _, found_width, found_height = CRUNCH_HEADER.unpack_from(data)
        if magic != b"Hx" or not CRUNCH_HEADER.size < size <= len(data) or (found_width, found_height) != (width, height):
            return "the packed texture is damaged or cut short"
        return None
    least = needed(width, height, number)
    if not least:
        return f"texture format {number} is not decoded"
    if len(data) < least:
        name = stub(data)
        return (f"the pixels were moved out of the package; only the file name {name} is left" if name else
                f"the texture holds {len(data)} bytes, its size and format need {least}")
    return None
