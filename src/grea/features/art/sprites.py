"""What replacing a picture file needs to know about it: its importer settings, read from the ``.meta`` text.

Only a PNG imported as one Sprite can be replaced in place. The Editor checks the same values again before it writes.
"""

import re

SPRITE_FILE_ID = 21300000  # the sprite of a texture imported in Single mode, the same in every project
PIVOTS = {0: (.5, .5), 1: (0, 1), 2: (.5, 1), 3: (1, 1), 4: (0, .5), 5: (1, .5), 6: (0, 0), 7: (.5, 0), 8: (1, 0)}
NUMBER = r"(-?[\d.]+(?:[eE][+-]?\d+)?)"
BORDER = re.compile(r"^  spriteBorder: \{x: " + NUMBER + ", y: " + NUMBER + ", z: " + NUMBER + ", w: " + NUMBER + r"\}", re.M)
PIVOT = re.compile(r"^  spritePivot: \{x: " + NUMBER + ", y: " + NUMBER + r"\}", re.M)


def _value(text, name, default=None):
    found = re.search(rf"^  {name}: {NUMBER}\s*$", text, re.M)
    return float(found[1]) if found else default


def unsupported(path, meta):
    """Why the file cannot be replaced in place, or None."""
    if not path.lower().endswith(".png"):
        return "不是 PNG"
    if meta is None or "\nTextureImporter:" not in meta:
        return "没有导入设置，先用 Unity 打开一次工程"
    if _value(meta, "textureType") != 8:
        return "没有导入成 Sprite"
    if _value(meta, "spriteMode") != 1:
        return "一张图里有多个 Sprite"
    return None


def contract(meta, width, height):
    """The sprite row of a theme mapping."""
    pivot = PIVOT.search(meta)
    border = BORDER.search(meta)
    alignment = int(_value(meta, "alignment", 0))
    return dict(mode="single", width=width, height=height, file_id=SPRITE_FILE_ID, pixels_per_unit=_value(meta, "spritePixelsToUnits", 100.0),
                pivot=[float(v) for v in (pivot.groups() if alignment == 9 and pivot else PIVOTS.get(alignment, PIVOTS[0]))],
                border=[float(v) for v in border.groups()] if border else [0.0, 0.0, 0.0, 0.0])
