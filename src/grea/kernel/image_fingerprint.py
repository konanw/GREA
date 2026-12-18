"""Recognise a picture after a build: an exact hash of what is visible, and a small likeness that survives compression.

A build keeps no picture file. The visible hash ignores the colour of fully transparent pixels, which an engine rewrites
on import, and finds uncompressed pictures. The likeness is taken twice, from the whole canvas and from the visible part
alone: compression moves the visible edge of a small picture, and an atlas may lose the canvas. Pillow only; no model.
"""

import bisect
import hashlib
import math

from PIL import Image, ImageChops, ImageStat

from grea.kernel import image_similarity as similar

VERSION = 1
SIDE = 24  # a likeness is SIDE x SIDE pixels: RGB over grey, then alpha
BITS = 12
VISIBLE = 16  # alpha below this is no part of the visible area
PICTURE_BYTES = SIDE * SIDE * 4
SMALL, FLAT = 24, 8.0  # a picture this small, or with this little detail, resembles unrelated ones by chance
TRIED = 8
TIE = 0.02  # originals this close to the best one are told apart by name, not by the score
# How far a picture can be checked: by likeness, by its exact pixels only, or not at all (one colour says nothing).
CHECKS = ("likeness", "exact", "none")


def visible_hash(image):
    """SHA-256 of size and pixels, with fully transparent pixels cleared."""
    rgba = image.convert("RGBA")
    kept = Image.new("RGBA", rgba.size)
    kept.paste(rgba, (0, 0), rgba.getchannel("A").point(lambda v: 255 if v else 0))
    digest = hashlib.sha256(f"{rgba.width}x{rgba.height}:".encode())
    digest.update(kept.tobytes())
    return digest.hexdigest()


def visible_box(image):
    """(left, top, right, bottom) of the visible part, or None for a fully transparent picture."""
    return image.convert("RGBA").getchannel("A").point(lambda v: 255 if v >= VISIBLE else 0).getbbox()


def likeness(rgba):
    """The small picture of an RGBA image: SIDE x SIDE RGB over grey followed by the alpha."""
    small = rgba.resize((SIDE, SIDE), Image.Resampling.BOX)
    return similar.flatten(small, small.getchannel("A")).tobytes() + small.getchannel("A").tobytes()


def _parts(raw):
    cut = SIDE * SIDE * 3
    return Image.frombytes("RGB", (SIDE, SIDE), raw[:cut]), Image.frombytes("L", (SIDE, SIDE), raw[cut:])


class View:
    """One likeness with what a comparison needs of it."""

    __slots__ = ("width", "height", "aspect", "raw", "code", "colour", "alpha", "grey")

    def __init__(self, width, height, raw):
        self.width, self.height, self.raw = width, height, raw
        self.aspect = math.log(width / height)
        self.colour, self.alpha = _parts(raw)
        self.grey = self.colour.convert("L")
        self.code = similar.dhash(self.colour, BITS)

    def detail(self):
        return ImageStat.Stat(self.grey).stddev[0] + ImageStat.Stat(self.alpha).stddev[0] / 4


class Fingerprint:
    __slots__ = ("width", "height", "box", "pixels", "whole", "part")

    def __init__(self, width, height, box, pixels, whole, part):
        self.width, self.height, self.box, self.pixels, self.whole, self.part = width, height, box, pixels, whole, part

    @property
    def check(self):
        detail = self.whole.detail()
        if max(self.width, self.height) <= 2 or detail < 0.5:
            return "none"
        return "exact" if max(self.width, self.height) <= SMALL or detail < FLAT else "likeness"


def take(image):
    """Fingerprint of a picture, or None when nothing of it is visible."""
    rgba = image.convert("RGBA")
    box = visible_box(rgba)
    if box is None:
        return None
    whole = View(rgba.width, rgba.height, likeness(rgba))
    part = whole if box == (0, 0, *rgba.size) else View(box[2] - box[0], box[3] - box[1], likeness(rgba.crop(box)))
    return Fingerprint(rgba.width, rgba.height, box, visible_hash(rgba), whole, part)


def restore(width, height, box, pixels, whole, part=None):
    """A fingerprint from its stored parts; ``part`` is None when the whole canvas is visible."""
    view = View(width, height, whole)
    return Fingerprint(width, height, tuple(box), pixels, view,
                       view if part is None else View(box[2] - box[0], box[3] - box[1], part))


def score(one, two):
    """How alike two views are, at most 1: structure, less the differences of colour and of shape."""
    colour = sum(ImageStat.Stat(ImageChops.difference(one.colour, two.colour)).mean) / 3
    alpha = ImageStat.Stat(ImageChops.difference(one.alpha, two.alpha)).mean[0]
    return similar.ssim(one.grey, two.grey, block=3) - (colour + alpha) / 100


class Index:
    """Originals ordered by aspect ratio, so that a lookup only touches pictures of about the same shape."""

    def __init__(self, entries):
        """``entries``: (key, fingerprint, sizes) of every original that can be checked by likeness. ``sizes`` are the
        sizes an import setting stretches the picture to; a likeness does not depend on the size, so it is kept as it is."""
        rows = {"whole": [], "part": []}
        for key, mark, sizes in entries:
            rows["whole"] += [(key, mark.whole), *((key, View(*size, mark.whole.raw)) for size in sizes)]
            rows["part"].append((key, mark.part))
        self.views = {}
        for name, members in rows.items():
            members.sort(key=lambda row: row[1].aspect)
            self.views[name] = [view.aspect for _, view in members], members

    def best(self, mark):
        """[(score, key)] of the closest original and those just as close, best first; empty when none is of this shape.
        Apart from the stretched sizes a build only shrinks pictures, so a clearly smaller original is no candidate."""
        found = {}
        tolerance = max(0.06, 1.6 / min(mark.width, mark.height))
        for name, (aspects, rows) in self.views.items():
            view = getattr(mark, name)
            first, last = bisect.bisect_left(aspects, view.aspect - tolerance), bisect.bisect_right(aspects, view.aspect + tolerance)
            near = [(similar.hamming(view.code, other.code), position) for position, (_, other) in enumerate(rows[first:last], first)
                    if view.width <= other.width * 1.1 + 2 and view.height <= other.height * 1.1 + 2]
            for _, position in sorted(near)[:TRIED]:
                key, other = rows[position]
                found[key] = max(score(other, view), found.get(key, -1))
        ranked = sorted(((round(min(1.0, max(0.0, value)), 4), key) for key, value in found.items()), key=lambda row: -row[0])
        return [row for row in ranked if row[0] >= ranked[0][0] - TIE]
