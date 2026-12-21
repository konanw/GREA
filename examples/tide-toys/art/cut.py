#!/usr/bin/env python3
"""Turn the raw pictures of generate.py into the pictures of the game: cut the magenta off, split the sheets, scale, and draw the panels and buttons.

uv run --no-project --with numpy --with pillow --with scipy python examples/tide-toys/art/cut.py --raw <folder>
It also writes the digests of all pictures into scripts/self-made-images.json, without which the public tree check refuses them.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import numpy
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ASSETS = HERE.parent / 'Project/assets'
STYLES = ('coral', 'mint', 'sunny')
CHAIN = lambda name, count: [f'{name}{n}' for n in range(1, count + 1)]
BUILDING = lambda name: [f'{name}-0', f'{name}-1', f'{name}-2', *(f'{name}-{style}' for style in STYLES)]
# Sheet: folder, columns, rows, longest side, names from left to right and top to bottom.
SHEETS = {
    'items-gear': ('common/items', 4, 2, 168, CHAIN('gear', 8)),
    'items-cloth': ('common/items', 4, 2, 168, CHAIN('cloth', 8)),
    'items-shell': ('common/items', 4, 2, 168, CHAIN('shell', 8)),
    'items-extra': ('common/items', 3, 2, 160, [*CHAIN('snack', 3), *CHAIN('coin', 3)]),
    'sources': ('common/items', 3, 3, 176, [*CHAIN('toolbox', 3), *CHAIN('basket', 3), *CHAIN('bucket', 3)]),
    'items-wood': ('common/items', 4, 2, 168, CHAIN('wood', 8)),
    'items-paper': ('common/items', 4, 2, 168, CHAIN('paper', 8)),
    'items-glass': ('common/items', 4, 2, 168, CHAIN('glass', 8)),
    'sources-2': ('common/items', 3, 3, 176, [*CHAIN('bench', 3), *CHAIN('press', 3), *CHAIN('kiln', 3)]),
    'specials': ('common/items', 3, 2, 160, ['glue1', 'scissors1', 'bag1', 'common/icons/bag-open', 'common/icons/map', 'common/icons/calendar']),
    'customers-2': ('board/people', 2, 2, 260, ['diver', 'painter', 'captain', 'boy']),
    'building-juice': ('market/buildings', 3, 2, 340, BUILDING('juice')),
    'building-kites': ('market/buildings', 3, 2, 340, BUILDING('kites')),
    'building-stage': ('market/buildings', 3, 2, 340, BUILDING('stage')),
    'building-treehouse': ('market/buildings', 3, 2, 340, BUILDING('treehouse')),
    'building-windmill': ('bay/buildings', 3, 2, 340, BUILDING('windmill')),
    'building-wheel': ('bay/buildings', 3, 2, 340, BUILDING('wheel')),
    'building-aquarium': ('bay/buildings', 3, 2, 340, BUILDING('aquarium')),
    'building-balloon': ('bay/buildings', 3, 2, 340, BUILDING('balloon')),
    'parts-2': ('common/parts', 4, 3, 170, ['bay/parts/sails', 'bay/parts/ring', 'bay/parts/cabin', 'bay/parts/balloon', 'market/parts/kite', 'market/parts/parrot', 'market/parts/crab', 'bay/parts/dolphin', 'market/parts/ball', 'market/parts/lantern', 'bay/parts/cloud', 'market/parts/note']),
    'sand': ('common/items', 3, 2, 150, CHAIN('sand', 6)),
    'customers': ('board/people', 2, 2, 260, ['fisher', 'girl', 'post', 'baker']),
    'keeper': ('common/people', 2, 1, 420, ['keeper', 'keeper-happy']),
    'building-boat': ('pier/buildings', 3, 2, 372, BUILDING('boat')),
    'building-shop': ('pier/buildings', 3, 2, 372, BUILDING('shop')),
    'building-lighthouse': ('pier/buildings', 3, 2, 372, BUILDING('lighthouse')),
    'building-carousel': ('pier/buildings', 3, 2, 372, BUILDING('carousel')),
    'parts': ('pier/parts', 4, 3, 150, ['horse', 'elephant', 'turtle', 'duck', 'key', 'gull', 'sailboat', 'buoy', 'chest', 'chest-open', '', '']),
    'icons-a': ('common/icons', 4, 4, 104, ['energy', 'coin', 'star', 'house', 'tools', 'basket', 'list', 'cog', 'tick', 'cross', 'lock', 'clock', 'gift', 'book', 'note', 'globe']),
    'icons-b': ('common/icons', 3, 3, 104, ['sound', 'coins', 'purse', 'medal', 'hand', 'back', 'idea', 'heart', 'flag']),
    'logo-zh': ('boot/pictures', 1, 1, 640, ['logo-zh']),
    'logo-en': ('boot/pictures', 1, 1, 640, ['logo-en']),
}
# Every level of a chain is drawn a little larger, so that a merge is seen from far away.
GROWTH = [.68, .78, .84, .88, .92, .95, .98, 1]
EFFECTS = ['burst', 'ring', 'sparkle', 'dust', 'puff', 'sand', 'comet', 'splash', 'twinkle']
BACKGROUNDS = {'bg-title': 'boot/pictures', 'bg-shop': 'board/pictures', 'bg-pier': 'pier/pictures', 'bg-market': 'market/pictures', 'bg-bay': 'bay/pictures'}
# The postcards on the map: finished buildings from left to right, and where the strip of background behind them begins.
VIEWS = {'harbor': (['boat-coral', 'lighthouse-sunny', 'shop-mint', 'carousel-coral'], 90), 'market': (['juice-coral', 'kites-sunny', 'stage-mint', 'treehouse-coral'], 60), 'bay': (['windmill-coral', 'aquarium-sunny', 'balloon-mint', 'wheel-coral'], 60)}
# Turning parts are drawn larger than the others.
LARGE = {'bay/parts/sails': 330, 'bay/parts/ring': 340, 'bay/parts/balloon': 280}
CORAL, MINT, SUNNY, SKY, CREAM, WOOD, GREY = (243, 111, 82), (96, 196, 150), (250, 196, 68), (92, 170, 226), (255, 246, 228), (219, 158, 92), (186, 186, 180)


def keyed(image):
    """The picture without its magenta ground; edge pixels lose their share of magenta."""
    pixels = numpy.asarray(image.convert('RGB')).astype(numpy.float32)
    magenta = numpy.minimum(pixels[..., 0], pixels[..., 2]) - pixels[..., 1]
    alpha = numpy.clip((185 - magenta) / 100, 0, 1)
    colour = (pixels - (1 - alpha[..., None]) * numpy.array([255, 0, 255], numpy.float32)) / numpy.maximum(alpha[..., None], .05)
    for band in (0, 2):  # What is left of the ground in half-covered pixels must not shine.
        colour[..., band] = numpy.where(alpha < 1, numpy.minimum(colour[..., band], colour[..., 1] + 30), colour[..., band])
    return Image.fromarray(numpy.dstack([numpy.clip(colour, 0, 255), alpha * 255]).astype(numpy.uint8), 'RGBA')


def glass(image):
    """Glass that was painted on magenta: what shines through it loses the colour and half of its weight."""
    pixels = numpy.asarray(image).astype(numpy.float32)
    tint = numpy.clip(numpy.minimum(pixels[..., 0], pixels[..., 2]) - pixels[..., 1] - 6, 0, None)
    for band in (0, 2):
        pixels[..., band] -= tint
    pixels[..., 3] *= 1 - numpy.clip(tint / 60, 0, .55)
    return Image.fromarray(numpy.clip(pixels, 0, 255).astype(numpy.uint8), 'RGBA')


def lit(image):
    """White light from a picture painted on black; it is gone before it reaches the border."""
    light = numpy.asarray(image.convert('L')).astype(numpy.float32)
    alpha = numpy.clip((light - 10) / 235, 0, 1)
    ys, xs = (numpy.minimum(1, numpy.minimum(numpy.arange(size) + .5, size - numpy.arange(size) - .5) / (size * .06)) for size in light.shape)
    return Image.fromarray(numpy.dstack([numpy.full(alpha.shape, 255.)] * 3 + [alpha * numpy.minimum(ys[:, None], xs[None]) * 255]).astype(numpy.uint8), 'RGBA')


def bands(filled, count):
    """Split a line of filled or empty cells into count bands at the widest gap near each even division."""
    size, cuts = len(filled), [0]
    for number in range(1, count):
        middle, reach = size * number // count, size // (count * 2) - 2
        runs, start = [], None
        for at in range(middle - reach, middle + reach + 1):
            if at < middle + reach and not filled[at]:
                start = at if start is None else start
            elif start is not None:
                runs.append((at - start, (at + start) // 2))
                start = None
        if not runs:
            raise SystemExit(f'no gap near {number}/{count}: draw the sheet again')
        cuts.append(max(runs)[1])
    return list(zip(cuts, [*cuts[1:], size]))


def trimmed(image):
    return image.crop(image.getchannel('A').point(lambda value: 255 * (value > 24)).getbbox())


def crowded(image, columns, rows):
    """The pictures of a sheet whose rows reach into each other: every connected shape belongs to the cell its middle is in."""
    from scipy import ndimage
    pixels = numpy.asarray(image)
    shapes, count = ndimage.label(pixels[..., 3] > 24)
    owner = numpy.zeros(count + 1, int) - 1
    for number, (y, x) in enumerate(ndimage.center_of_mass(shapes > 0, shapes, range(1, count + 1)), 1):
        owner[number] = int(y * rows / image.height) * columns + int(x * columns / image.width)
    for cell in range(columns * rows):
        yield Image.fromarray(numpy.where((owner[shapes] == cell)[..., None], pixels, 0).astype(numpy.uint8), 'RGBA')


def split(image, columns, rows):
    solid = numpy.asarray(image)[..., 3] > 24
    for top, bottom in bands(solid.any(axis=1), rows):
        for left, right in bands(solid[top:bottom].any(axis=0), columns):
            yield image.crop((left, top, right, bottom))


def scaled(image, side):
    rate = side / max(image.size)
    return image.resize((max(1, round(image.width * rate)), max(1, round(image.height * rate))), Image.LANCZOS)


def on_square(image, side, fit):
    """Centred on a square, so that all items sit alike in their cells."""
    small, square = scaled(image, round(side * fit)), Image.new('RGBA', (side, side))
    square.paste(small, ((side - small.width) // 2, (side - small.height) // 2))
    return square


def together(images, side):
    """Pictures of one building on canvases of the same size, standing on the same ground."""
    rate = side / max(max(one.size) for one in images)
    small = [one.resize((round(one.width * rate), round(one.height * rate)), Image.LANCZOS) for one in images]
    width = max(one.width for one in small)
    for one in small:
        canvas = Image.new('RGBA', (width, side))
        canvas.paste(one, ((width - one.width) // 2, side - one.height))
        yield canvas


def clay(width, height, radius, colour, rim=None, thick=0, lift=6, shadow=True, soft=2.2):
    """A slab of clay with rounded corners: lit from above, darker below, and with a shadow that belongs to the picture."""
    big, pad = 4, 6 if shadow else 1
    w, h, r = width * big, height * big, radius * big
    ys, xs = numpy.mgrid[0:h, 0:w].astype(numpy.float32) + .5
    left, top, right, bottom = pad * big, pad * big, w - pad * big, h - (pad + (4 if shadow else 0)) * big
    qx, qy = numpy.abs(xs - (left + right) / 2) - (right - left) / 2 + r, numpy.abs(ys - (top + bottom) / 2) - (bottom - top) / 2 + r
    distance = numpy.hypot(numpy.maximum(qx, 0), numpy.maximum(qy, 0)) + numpy.minimum(numpy.maximum(qx, qy), 0) - r
    cover = numpy.clip(.5 - distance, 0, 1)
    body = numpy.repeat(numpy.array(colour, numpy.float32)[None, None], h, 0).repeat(w, 1)
    if rim:
        inside = numpy.clip((distance + thick * big) / big + .5, 0, 1)[..., None]
        body = body * (1 - inside) + numpy.array(rim, numpy.float32) * inside
    gradient_y = numpy.gradient(distance, axis=0)
    slope = numpy.clip(1 + distance / (lift * big), 0, 1) ** soft
    light = -gradient_y * slope
    body = body + numpy.where(light > 0, light, 0)[..., None] * (255 - body) * .55 + numpy.where(light < 0, light, 0)[..., None] * body * .30
    slab = Image.fromarray(numpy.dstack([numpy.clip(body, 0, 255), cover * 255]).astype(numpy.uint8), 'RGBA')
    if shadow:
        ground = Image.new('RGBA', (w, h), (92, 58, 36, 0))
        alpha = Image.fromarray((cover * 96).astype(numpy.uint8), 'L')
        ground.putalpha(Image.fromarray(numpy.roll(numpy.asarray(alpha), 4 * big, 0)).filter(ImageFilter.GaussianBlur(2.2 * big)))
        slab = Image.alpha_composite(ground, slab)
    return slab.resize((width, height), Image.LANCZOS)


def tint(colour, share, to=(255, 255, 255)):
    return tuple(round(a + (b - a) * share) for a, b in zip(colour, to))


def panels():
    dark = lambda colour: tint(colour, .28, (120, 50, 20))
    yield 'panel', clay(120, 120, 34, CREAM, rim=CORAL, thick=9, lift=5)
    yield 'panel-inner', clay(80, 80, 20, (250, 232, 204), lift=3, shadow=False, soft=1.5)
    yield 'title', clay(120, 84, 30, CORAL, rim=tint(CORAL, .35), thick=5, lift=8)
    for name, colour in (('coral', CORAL), ('mint', MINT), ('sunny', SUNNY), ('sky', SKY), ('grey', GREY)):
        yield 'button-' + name, clay(100, 92, 30, colour, rim=dark(colour), thick=3, lift=10)
    yield 'round', clay(104, 104, 45, CREAM, rim=WOOD, thick=5, lift=9)
    yield 'capsule', clay(76, 64, 26, CREAM, rim=tint(WOOD, .1), thick=4, lift=5)
    yield 'card', clay(96, 96, 26, CREAM, rim=tint(WOOD, .3), thick=4, lift=5)
    yield 'card-ready', clay(96, 96, 26, (232, 250, 226), rim=MINT, thick=6, lift=5)
    yield 'card-festive', clay(96, 96, 26, (255, 243, 196), rim=SUNNY, thick=7, lift=5)
    yield 'tray', clay(128, 128, 34, (238, 214, 172), rim=WOOD, thick=15, lift=8)
    yield 'cell-a', clay(56, 56, 14, (255, 249, 236), lift=2, shadow=False, soft=1.2)
    yield 'cell-b', clay(56, 56, 14, (222, 241, 226), lift=2, shadow=False, soft=1.2)
    yield 'bar-back', clay(48, 34, 14, (196, 158, 118), lift=3, shadow=False)
    yield 'bar-fill', clay(44, 26, 11, MINT, lift=6, shadow=False)
    yield 'bubble', clay(96, 96, 30, (255, 252, 244), rim=tint(SKY, .3), thick=4, lift=4)
    yield 'badge', clay(44, 44, 17, (235, 70, 60), rim=(255, 255, 255), thick=3, lift=6)
    for name, colour, at in (('switch-off', GREY, 6), ('switch-on', MINT, 50)):
        switch = clay(104, 60, 24, colour, lift=5)
        switch.alpha_composite(clay(48, 50, 19, (255, 252, 244), lift=6), (at, 5))
        yield name, switch
    # The outline of the chosen cell.
    frame = numpy.asarray(clay(60, 60, 15, SUNNY, rim=CORAL, thick=5, lift=3, shadow=False)).copy()
    hole = numpy.asarray(clay(60, 60, 15, (0, 0, 0), rim=(255, 255, 255), thick=6, lift=1, shadow=False).convert('RGB').convert('L'))
    frame[..., 3] = (frame[..., 3].astype(numpy.float32) * numpy.clip((hole - 60.) / 150, 0, 1)).astype(numpy.uint8)
    yield 'chosen', Image.fromarray(frame, 'RGBA')
    yield 'plain', Image.new('RGBA', (8, 8), (255, 255, 255, 255))


def lights():
    """Soft shapes that are easier to compute than to paint."""
    size = 256
    ys, xs = (numpy.mgrid[0:size, 0:size] + .5 - size / 2) / (size / 2)
    far, turn = numpy.hypot(xs, ys), numpy.arctan2(ys, xs)
    white = lambda alpha: Image.fromarray(numpy.dstack([numpy.full(alpha.shape, 255.)] * 3 + [numpy.clip(alpha, 0, 1) * 255]).astype(numpy.uint8), 'RGBA')
    yield 'glow', white(numpy.clip(1 - far, 0, 1) ** 2).resize((128, 128), Image.LANCZOS)
    fan = numpy.clip(numpy.cos(turn * 12) * 2.2 + .3, 0, 1) * numpy.clip(1 - far, 0, 1) ** .9 * numpy.clip(far * 5, 0, 1)
    yield 'rays', white(fan)
    beam = numpy.clip(1 - numpy.abs(ys) / (.12 + (xs + 1) * .42), 0, 1) ** 1.3 * numpy.clip(1 - (xs + 1) / 2, 0, 1) ** 1.1
    yield 'beam', white(beam)
    yield 'paper', Image.new('RGBA', (14, 20), (255, 255, 255, 255))
    # A wave of pressure: a crisp front with light trailing behind it.
    front = numpy.clip((.95 - far) / .03, 0, 1)
    yield 'shock', white(front * (numpy.exp(-(.95 - far).clip(0) / .1) + .05 * numpy.clip((far - .3) / .6, 0, 1)))
    # Needles of different lengths, thick near the middle.
    chance, spikes = numpy.random.default_rng(11), numpy.zeros((size, size))
    for spike in range(18):
        middle, reach, wide = spike / 18 * 2 * numpy.pi + chance.uniform(-.1, .1), chance.uniform(.55, .97), chance.uniform(.028, .05)
        along, across = xs * numpy.cos(middle) + ys * numpy.sin(middle), numpy.abs(ys * numpy.cos(middle) - xs * numpy.sin(middle))
        part = (along - .2) / (reach - .2)
        spikes = numpy.maximum(spikes, numpy.where((part > 0) & (part < 1), numpy.clip((wide * numpy.sin(numpy.clip(part, 0, 1) ** .6 * numpy.pi) - across) / .012, 0, 1), 0))
    yield 'spikes', white(spikes)
    # The flash of the first frame: a hot core with long thin arms.
    arm = lambda along, across, reach: numpy.exp(-(across / .022) ** 2) * numpy.clip(1 - numpy.abs(along) / reach, 0, 1) ** 1.6
    yield 'flare', white(numpy.exp(-(far / .17) ** 2) * 1.3 + arm(xs, ys, 1) + arm(ys, xs, .7) + .5 * arm((xs + ys) / 2 ** .5, (xs - ys) / 2 ** .5, .45) + .5 * arm((xs - ys) / 2 ** .5, (xs + ys) / 2 ** .5, .45))
    yield 'streak', white(numpy.exp(-(xs / .3) ** 2) * numpy.sin(numpy.clip((ys + 1) / 2, 0, 1) * numpy.pi) ** 1.5).resize((64, 128), Image.LANCZOS)


def scraps():
    """Small solid things that fly out of a merge, one kind for every chain. Grey, so that the game can give them any colour."""
    size = 256
    ys, xs = (numpy.mgrid[0:size, 0:size] + .5 - size / 2) / (size / 2)
    far, turn = numpy.hypot(xs, ys), numpy.arctan2(ys, xs)

    def clay(inside, light=None):
        """inside is positive within the shape and grows towards its middle."""
        edge = numpy.clip(inside / .24, 0, 1)
        shade = 168 + 72 * edge ** .7 - 46 * numpy.clip((xs * .5 + ys * .85), -.2, 1) + 60 * numpy.exp(-(((xs + .3) / .22) ** 2 + ((ys + .36) / .15) ** 2)) * (edge > .3)
        if light is not None:
            shade = light
        grey = numpy.clip(shade, 90, 255)
        return Image.fromarray(numpy.dstack([grey] * 3 + [numpy.clip(inside / .02, 0, 1) * 255]).astype(numpy.uint8), 'RGBA').resize((64, 64), Image.LANCZOS)

    def shape(corners, radius=.07):
        """A polygon with round corners as a distance to its edge."""
        inside, least = numpy.zeros((size, size), bool), numpy.full((size, size), 9.)
        for (ax, ay), (bx, by) in zip(corners, corners[1:] + corners[:1]):
            part = numpy.clip(((xs - ax) * (bx - ax) + (ys - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2), 0, 1)
            least = numpy.minimum(least, numpy.hypot(xs - ax - part * (bx - ax), ys - ay - part * (by - ay)))
            if ay != by:
                inside ^= ((ys < ay) != (ys < by)) & (xs < (bx - ax) * (ys - ay) / (by - ay) + ax)
        return numpy.where(inside, least, -least) + radius

    round_star = [(numpy.sin(one * numpy.pi / 5) * (.4 if one % 2 else .82), -numpy.cos(one * numpy.pi / 5) * (.4 if one % 2 else .82)) for one in range(10)]
    yield 'bit-star', clay(shape(round_star, .12))
    yield 'bit-gear', clay(numpy.minimum(.76 + .13 * numpy.clip(numpy.cos(turn * 8) * 3, -1, 1) - far, far - .3))
    holes = numpy.minimum(numpy.hypot(numpy.abs(xs) - .2, ys) - .11, .9 - far)
    yield 'bit-button', clay(holes)
    yield 'bit-bubble', white_bubble(xs, ys, far)
    yield 'bit-chip', clay(shape([(-.85, -.2), (.55, -.4), (.85, .05), (-.4, .42)], .06))
    yield 'bit-scrap', clay(shape([(-.7, -.6), (.5, -.75), (.75, .5), (-.5, .7)], .03), 250 - 70 * (xs + ys > .1) + 0 * xs)
    facets = 235 - 80 * (ys > xs * .6) + 20 * (xs < -.1)
    yield 'bit-shard', clay(shape([(-.15, -.9), (.5, -.1), (.1, .88), (-.5, .15)], .02), facets)


def white_bubble(xs, ys, far):
    """A soap bubble: a bright rim, a clear middle and one highlight."""
    alpha = numpy.clip((.92 - far) / .03, 0, 1) * (.22 + .78 * numpy.clip((far - .5) / .4, 0, 1) ** 2) + numpy.exp(-(((xs + .38) / .17) ** 2 + ((ys + .42) / .12) ** 2)) * (far < .9)
    grey = numpy.full(far.shape, 255.)
    return Image.fromarray(numpy.dstack([grey] * 3 + [numpy.clip(alpha, 0, 1) * 255]).astype(numpy.uint8), 'RGBA').resize((64, 64), Image.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--pngquant', default=shutil.which('pngquant'))
    args = parser.parse_args()
    written = []

    def write(folder, name, image, **options):
        path = ASSETS / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, optimize=True, **options)
        if args.pngquant and path.suffix == '.png' and path.stat().st_size > 4096:  # A third of the size; not visible at the size they are shown.
            subprocess.run([args.pngquant, '--force', '--skip-if-larger', '--strip', '--quality', '60-86' if folder.startswith(('pier', 'market', 'bay')) else '80-98', '--ext', '.png', path], check=False)
        written.append(path)

    for sheet, (folder, columns, rows, side, names) in SHEETS.items():
        ground = keyed(Image.open(args.raw / f'{sheet}.png'))
        pieces = [trimmed(one) for one in (crowded if sheet.startswith('sources') else split)(glass(ground) if sheet == 'building-aquarium' else ground, columns, rows)]
        if folder == 'common/items':
            fits = [.98] * 6 if sheet in ('sand', 'specials') else GROWTH if len(names) == 8 else [.76, .9, 1] * 3
            pieces = [scaled(one, 104) if '/' in name else on_square(one, side, fit) for one, fit, name in zip(pieces, fits, names)]
        elif folder.endswith('/buildings'):
            pieces = list(together(pieces, side))
        else:
            pieces = [scaled(one, LARGE.get(name, side)) for one, name in zip(pieces, names)]
        for name, piece in zip(names, pieces, strict=True):
            if name:
                place, _, own = name.rpartition('/')
                write(place or folder, f'{own}.png', piece)
    for name, piece in zip(EFFECTS, effects(args.raw / 'fx.png'), strict=True):
        write('common/fx', f'{name}.png', piece)
    for name, piece in [*lights(), *scraps()]:
        write('common/fx', f'{name}.png', piece)
    for name, piece in panels():
        write('common/ui', f'{name}.png', piece)
    for name, folder in BACKGROUNDS.items():
        write(folder, f'{name}.jpg', Image.open(args.raw / f'{name}.png').convert('RGB').resize((900, 1600), Image.LANCZOS), quality=86, progressive=False)
    # Small views of the areas for the map.
    for area, name in (('harbor', 'bg-pier'), ('market', 'bg-market'), ('bay', 'bg-bay')):
        houses, top = VIEWS[area]
        view = Image.open(args.raw / f'{name}.png').convert('RGB').resize((750, 1333), Image.LANCZOS).crop((0, top, 750, top + 240)).resize((1120, 358), Image.LANCZOS).crop((0, 58, 1120, 358))
        for at, building in enumerate(houses):
            house = trimmed(Image.open(ASSETS / BACKGROUNDS[name].partition('/')[0] / f'buildings/{building}.png').convert('RGBA'))
            house = scaled(house, 236)
            view.paste(house, (140 + at * 280 - house.width // 2, 290 - house.height), house)
        write('common/views', f'{area}.jpg', view.resize((560, 150), Image.LANCZOS), quality=90)

    book = ROOT / 'scripts/self-made-images.json'
    pinned = {name: digest for name, digest in json.loads(book.read_text(encoding='utf-8')).items()
              if not name.startswith('examples/tide-toys/') or not name.endswith(('.png', '.jpg'))}
    pinned |= {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in written}
    book.write_text(json.dumps(dict(sorted(pinned.items())), indent=2) + '\n', encoding='utf-8', newline='\n')
    print(len(written), 'pictures,', sum(path.stat().st_size for path in written) // 1024, 'KB')


def effects(path):
    sheet = Image.open(path)
    cell = sheet.width // 3, sheet.height // 3
    for row in range(3):
        for column in range(3):
            yield lit(sheet.crop((column * cell[0], row * cell[1], (column + 1) * cell[0], (row + 1) * cell[1]))).resize((224, 224), Image.LANCZOS)


if __name__ == '__main__':
    main()
