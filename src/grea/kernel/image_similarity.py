"""Model-free picture similarity: hashes, grey differences, masked SSIM, edge overlap and colour histograms.

Used to cut recordings into scenes and to pair recorded screens with rendered interface pictures. Every measure is
deterministic, lies in 0..1 where a higher value means more alike (except the grey difference and the Hamming distance),
and works on small pictures, so the scores explain themselves and stay cheap. Pillow only; no numpy.
"""

from PIL import Image, ImageChops, ImageFilter, ImageMath

C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2


def fit(image, aspect):
    """The largest centred part of ``image`` with ``aspect`` (width / height)."""
    width, height = image.size
    if not aspect or abs(width / height - aspect) < 1e-3:
        return image
    if width / height > aspect:
        w = max(1, round(height * aspect))
        left = (width - w) // 2
        return image.crop((left, 0, left + w, height))
    h = max(1, round(width / aspect))
    top = (height - h) // 2
    return image.crop((0, top, width, top + h))


def grey(image, size):
    return image.convert("L").resize(size, Image.Resampling.BOX)


def mean_difference(a, b):
    """Mean absolute grey difference of two same-size L pictures, 0..255."""
    histogram = ImageChops.difference(a, b).histogram()
    return sum(i * n for i, n in enumerate(histogram)) / max(1, sum(histogram))


def colour_change(a, b, size, threshold=24):
    """(share of pixels that changed, mean change 0..255) of two pictures at ``size``. A pixel counts by the channel that
    moved most, so a button that only turns from red to blue has changed; transparency counts as a channel."""
    def sample(image):
        rgba = image.convert("RGBA").resize(size, Image.Resampling.BOX)
        return (*flatten(rgba).split(), rgba.getchannel("A"))

    worst = None
    for one, two in zip(sample(a), sample(b)):
        difference = ImageChops.difference(one, two)
        worst = difference if worst is None else ImageChops.lighter(worst, difference)
    histogram = worst.histogram()
    return sum(histogram[threshold:]) / sum(histogram), sum(i * n for i, n in enumerate(histogram)) / sum(histogram)


def dhash(image, bits=8):
    """Difference hash of ``bits`` x ``bits`` bits: is each cell brighter than its right neighbour."""
    small = image.convert("L").resize((bits + 1, bits), Image.Resampling.BOX)
    pixels = small.tobytes()
    value = 0
    for row in range(bits):
        line = pixels[row * (bits + 1):(row + 1) * (bits + 1)]
        for left, right in zip(line, line[1:]):
            value = value << 1 | (left > right)
    return value


def hamming(a, b):
    return bin(a ^ b).count("1")


def mask_of(image, size, threshold=128):
    """L mask (0 or 255) of the opaque pixels of an RGBA picture at ``size``; all 255 without alpha."""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return Image.new("L", size, 255)
    alpha = image.convert("RGBA").getchannel("A").resize(size, Image.Resampling.BOX)
    return alpha.point(lambda v: 255 if v >= threshold else 0)


def share(mask):
    histogram = mask.histogram()
    return histogram[255] / max(1, sum(histogram))


def flatten(image, mask=None, background=(128, 128, 128)):
    """RGB picture with transparent pixels (or pixels outside ``mask``) set to a neutral grey."""
    rgba = image.convert("RGBA")
    base = Image.new("RGB", rgba.size, background)
    base.paste(rgba.convert("RGB"), (0, 0), rgba.getchannel("A") if mask is None else mask)
    return base


def _f(image):
    return image.convert("L").convert("F")


def _mean(image, weight=None):
    """Mean of an F picture, optionally weighted by an F picture of the same size."""
    if weight is None:
        return image.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
    total = weight.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
    if total <= 0:
        return 0.0
    product = ImageMath.lambda_eval(lambda e: e["a"] * e["w"], a=image, w=weight)
    return product.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) / total


def ssim(a, b, mask=None, block=4):
    """Mean SSIM of the luminance over ``block`` x ``block`` blocks, weighted by the share of mask in each block."""
    x, y = _f(a), _f(b)
    size = (max(1, a.width // block), max(1, a.height // block))
    pool = lambda image: image.resize(size, Image.Resampling.BOX)
    mx, my = pool(x), pool(y)
    xx = pool(ImageMath.lambda_eval(lambda e: e["x"] * e["x"], x=x))
    yy = pool(ImageMath.lambda_eval(lambda e: e["y"] * e["y"], y=y))
    xy = pool(ImageMath.lambda_eval(lambda e: e["x"] * e["y"], x=x, y=y))
    value = ImageMath.lambda_eval(
        lambda e: ((e["mx"] * e["my"] * 2 + C1) * ((e["xy"] - e["mx"] * e["my"]) * 2 + C2))
        / ((e["mx"] * e["mx"] + e["my"] * e["my"] + C1)
           * ((e["xx"] - e["mx"] * e["mx"]) + (e["yy"] - e["my"] * e["my"]) + C2)),
        mx=mx, my=my, xx=xx, yy=yy, xy=xy)
    weight = None if mask is None else pool(mask.convert("F"))
    return max(0.0, min(1.0, _mean(value, weight)))


def edges(image, threshold=40):
    """Binary L edge map (0 or 255)."""
    return image.convert("L").filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v >= threshold else 0)


def edge_overlap(a, b, mask=None, grow=1):
    """Intersection over union of two edge maps inside the mask. Each map is widened by ``grow`` pixels first, so an edge
    one pixel off still counts."""
    ea, eb = edges(a), edges(b)
    if grow:
        ea, eb = ea.filter(ImageFilter.MaxFilter(2 * grow + 1)), eb.filter(ImageFilter.MaxFilter(2 * grow + 1))
    if mask is not None:
        ea, eb = ImageChops.multiply(ea, mask), ImageChops.multiply(eb, mask)
    union = ImageChops.lighter(ea, eb).histogram()[255]
    if not union:
        return 1.0 if not ea.histogram()[255] and not eb.histogram()[255] else 0.0
    return ImageChops.multiply(ea, eb).histogram()[255] / union


def colour_histogram(image, mask=None, bins=4):
    """Normalised HSV histogram with ``bins`` levels per channel, counted inside the mask."""
    step = 256 // bins
    h, s, v = image.convert("RGB").convert("HSV").split()
    index = ImageChops.add(ImageChops.add(h.point(lambda x: x // step * bins * bins), s.point(lambda x: x // step * bins)),
                           v.point(lambda x: x // step))
    counts = index.histogram(mask=mask)[:bins ** 3]
    total = sum(counts)
    return [n / total for n in counts] if total else [0.0] * bins ** 3


def histogram_overlap(p, q):
    return sum(min(a, b) for a, b in zip(p, q))


def shifted(image, dx, dy):
    """``image`` moved by (dx, dy) pixels; uncovered pixels are black."""
    if not dx and not dy:
        return image
    width, height = image.size
    return image.crop((-dx, -dy, width - dx, height - dy))
