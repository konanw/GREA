"""Read the atlas text beside a Spine skeleton, in the old and the new form, and cut the parts out of its pages.

Written from Esoteric Software's public page: https://esotericsoftware.com/spine-atlas-format
"""

import re

from .binary38 import SpineFormatError

_PAGE = re.compile(r"\.(png|jpe?g|webp|tga|bmp|pvr|ktx|astc|pkm)$", re.IGNORECASE)
_TURNS = {"true": 90, "false": 0}


def _whole(text, count, what):
    try:
        values = [int(float(part)) for part in text.split(",")]
    except ValueError:
        values = []
    if len(values) != count:
        raise SpineFormatError(f"Invalid {what} in the atlas: {text[:40]!r}")
    return values


def read(text):
    """``[dict(name, size, regions=[dict(name, index, position, size, original, offset, turned)])]``.

    ``size`` is that of the part as it is drawn, ``original`` with the transparent border that was cut off, ``offset`` the border on the
    left and at the bottom. ``turned`` is in degrees, counterclockwise in the page."""
    pages, region, fresh = [], None, True
    for line in text.lstrip("\ufeff").splitlines():
        if not line.strip():
            fresh, region = True, None
            continue
        name, mark, value = line.partition(":")
        if not mark:
            if not pages or fresh and _PAGE.search(line.strip()):
                pages.append(dict(name=line.strip(), size=None, regions=[]))
                region = None
            else:
                region = dict(name=line.strip(), index=-1, position=None, size=None, original=None, offset=[0, 0], turned=0)
                pages[-1]["regions"].append(region)
            fresh = False
            continue
        fresh, name, value = False, name.strip(), value.strip()
        if not pages:
            raise SpineFormatError("The atlas does not begin with a page")
        if region is None:
            if name == "size":
                pages[-1]["size"] = _whole(value, 2, "page size")
        elif name == "rotate":
            region["turned"] = _TURNS[value] if value in _TURNS else _whole(value, 1, "rotation")[0] % 360
        elif name == "index":
            region["index"] = _whole(value, 1, "index")[0]
        elif name == "bounds":
            values = _whole(value, 4, "bounds")
            region.update(position=values[:2], size=values[2:])
        elif name == "offsets":
            values = _whole(value, 4, "offsets")
            region.update(offset=values[:2], original=values[2:])
        elif name in ("xy", "size", "orig", "offset"):
            region[{"xy": "position", "orig": "original"}.get(name, name)] = _whole(value, 2, name)
    if not pages:
        raise SpineFormatError("The atlas has no page")
    for page in pages:
        for region in page["regions"]:
            if not region["position"] or not region["size"]:
                raise SpineFormatError(f"The part {region['name']!r} of the atlas has no place")
            region["original"] = region["original"] or list(region["size"])
    return pages


def cut(page, region, recorded=None):
    """One part from its page (an RGBA picture), upright and with its transparent border.

    ``recorded`` is the size the page has in the atlas; a game may ship the picture at another scale."""
    from PIL import Image

    (x, y), (width, height), turned = region["position"], region["size"], region["turned"]
    if turned not in (0, 90, 180, 270):
        raise SpineFormatError(f"The part {region['name']!r} is turned by {turned} degrees, which is not supported")
    lying = (height, width) if turned in (90, 270) else (width, height)
    across, down = (page.width / recorded[0], page.height / recorded[1]) if recorded and all(recorded) else (1, 1)
    box = (round(x * across), round(y * down), round((x + lying[0]) * across), round((y + lying[1]) * down))
    if min(box) < 0 or box[2] > page.width or box[3] > page.height:
        raise SpineFormatError(f"The part {region['name']!r} lies outside of its page of {page.width}x{page.height}")
    piece = page.crop(box)
    if (across, down) != (1, 1):
        piece = piece.resize((max(lying[0], 1), max(lying[1], 1)), Image.LANCZOS)
    if turned:
        piece = piece.transpose({90: Image.ROTATE_270, 180: Image.ROTATE_180, 270: Image.ROTATE_90}[turned])
    whole, (left, bottom) = tuple(region["original"]), region["offset"]
    if whole == (width, height):
        return piece
    result = Image.new("RGBA", whole)
    result.paste(piece, (left, whole[1] - height - bottom))
    return result
