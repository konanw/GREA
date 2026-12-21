#!/usr/bin/env python3
"""Turn the raw pictures of generate.py into the pictures of the game: cut the magenta off, split the sheets, scale, and draw the simple shapes.

Needs NumPy, which GREA itself does not use: uv run --with numpy python examples/firefly-ferry/art/cut.py --raw <folder>
It also writes the digests of all pictures into scripts/self-made-images.json, without which the public tree check refuses them.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import numpy
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
IMAGES = HERE.parent / 'Project/Assets/Game/Content/Images'
# Folder and longest side of the pictures of each sheet.
PLACES = {'logo': ('Logo', 620), 'boat': ('Battle', 420), 'mists': ('Mists', 256), 'boss': ('Mists', 460), 'icons-items': ('Icons', 144), 'icons-skills': ('Skills', 144),
          'icons-boons': ('Boons', 144), 'icons-gear': ('Gear', 168), 'icons-controls': ('Controls', 112), 'icons-store': ('Icons', 168), 'ui-kit': ('Ui', 0), 'fx-': ('Fx', 0)}
# The effects are drawn large and soft; the longest side each needs.
EFFECTS = dict(burst=256, flash=224, slash=224, swirl=256, seal=320, shock=256, flame=224, comet=256, sparks=208, lotus=224, waves=176, crack=208, wisp=208, curl=176, shreds=176,
               column=320, wave=256, foam=256, drops=160, spray=208, vortex=256, arrow=144, net=224, firefly=72, stone=128, leaf=72, eye=128, splinter=80, scrap=72)
EFFECTS |= {'puff-1': 176, 'puff-2': 176, 'puff-3': 176, 'puff-4': 176, 'mist-ring': 240, 'crown-small': 160, 'crown-tall': 224}


def keyed(image):
    """The picture without its magenta ground; edge pixels lose their share of magenta."""
    pixels = numpy.asarray(image.convert('RGB')).astype(numpy.float32)
    magenta = numpy.minimum(pixels[..., 0], pixels[..., 2]) - pixels[..., 1]
    alpha = numpy.clip((185 - magenta) / (185 - 85), 0, 1)
    ground = numpy.array([255, 0, 255], numpy.float32)
    colour = (pixels - (1 - alpha[..., None]) * ground) / numpy.maximum(alpha[..., None], .05)
    edge = alpha < 1  # What is left of the ground in half-covered pixels must not shine.
    for band in (0, 2):
        colour[..., band] = numpy.where(edge, numpy.minimum(colour[..., band], colour[..., 1] + 30), colour[..., band])
    return Image.fromarray(numpy.dstack([numpy.clip(colour, 0, 255), alpha * 255]).astype(numpy.uint8), 'RGBA')


def lit(image):
    """White light from a picture painted on black: what is bright is seen, and the game gives it its colour."""
    light = numpy.asarray(image.convert('L')).astype(numpy.float32)
    alpha = numpy.clip((light - 10) / 235, 0, 1)
    return Image.fromarray(numpy.dstack([numpy.full(alpha.shape, 255.)] * 3 + [alpha * 255]).astype(numpy.uint8), 'RGBA')


def faded(image, edge=.06):
    """The same picture, gone before it reaches its border: a cut edge would show when it is drawn large."""
    ys, xs = (numpy.minimum(numpy.arange(size) + .5, size - numpy.arange(size) - .5) / (size * edge) for size in (image.height, image.width))
    pixels = numpy.asarray(image).copy()
    pixels[..., 3] = pixels[..., 3] * numpy.minimum(1, numpy.minimum(ys[:, None], xs[None]))
    return Image.fromarray(pixels, 'RGBA')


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


def split(image, columns, rows):
    solid = numpy.asarray(image)[..., 3] > 24
    for top, bottom in bands(solid.any(axis=1), rows):
        for left, right in bands(solid[top:bottom].any(axis=0), columns):
            yield trimmed(image.crop((left, top, right, bottom)))


def trimmed(image):
    solid = numpy.asarray(image)[..., 3] > 24
    rows, columns = (numpy.flatnonzero(solid.sum(axis=axis) > 3) for axis in (1, 0))  # Single specks do not count.
    return image.crop((columns[0], rows[0], columns[-1] + 1, rows[-1] + 1))


def scaled(image, longest):
    share = longest / max(image.size) if longest else 1
    return image.resize((max(1, round(image.width * share)), max(1, round(image.height * share))), Image.LANCZOS) if share < 1 else image


def squared(image):
    side = max(image.size)
    canvas = Image.new('RGBA', (side, side))
    canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
    return canvas


def looped(image, overlap):
    """A river that can scroll without an end: its top fades into its bottom."""
    width, height = image.size
    body, tail = image.crop((0, 0, width, height - overlap)), image.crop((0, height - overlap, width, height))
    mask = Image.linear_gradient('L').transpose(Image.FLIP_TOP_BOTTOM).resize((width, overlap))
    body.paste(Image.composite(tail, body.crop((0, 0, width, overlap)), mask), (0, 0))
    return body


def shapes():
    """Light, rings and bars: white, coloured in the game."""
    def field(size, value):
        ys, xs = numpy.mgrid[0:size[1], 0:size[0]]
        alpha = value((xs + .5) / size[0] * 2 - 1, (ys + .5) / size[1] * 2 - 1)
        return Image.fromarray(numpy.dstack([numpy.full(alpha.shape, 255)] * 3 + [numpy.clip(alpha, 0, 1) * 255]).astype(numpy.uint8), 'RGBA')

    yield 'glow', field((128, 128), lambda x, y: numpy.clip(1 - numpy.hypot(x, y), 0, 1) ** 2)
    yield 'spark', field((48, 48), lambda x, y: numpy.clip(1 - numpy.abs(x * y) * 30 - numpy.hypot(x, y) * .9, 0, 1) + numpy.clip(1 - numpy.hypot(x, y) * 3, 0, 1))
    yield 'ring', field((256, 256), lambda x, y: numpy.exp(-((numpy.hypot(x, y) - .82) / .07) ** 2) + .25 * numpy.clip(numpy.hypot(x, y), 0, 1) ** 3 * (numpy.hypot(x, y) < .82))
    yield 'beam', field((128, 256), lambda x, y: numpy.clip(1 - (x / (.35 + .6 * (1 - y) / 2)) ** 2, 0, 1) * (.25 + .75 * (y + 1) / 2))
    yield 'streak', field((24, 96), lambda x, y: numpy.clip(1 - numpy.abs(x), 0, 1) ** 1.5 * numpy.clip((1 + y) / 2, 0, 1) ** 1.2 * numpy.clip((1 - y) * 8, 0, 1))
    yield 'ripple', field((160, 20), lambda x, y: numpy.clip(1 - (y / (1 - x * x + .01)) ** 2, 0, 1) * (1 - x * x))
    yield 'puff', field((128, 128), lambda x, y: sum(share * numpy.clip(1 - numpy.hypot(x - dx, y - dy) / r, 0, 1) ** 1.3 for dx, dy, r, share in (
        (0, 0, .95, .5), (-.35, .1, .6, .35), (.38, .02, .58, .35), (.05, -.36, .58, .35), (-.1, .4, .52, .3))))
    yield 'shade', field((8, 128), lambda x, y: (y + 1) / 2)
    # The simple ones among the effects; "Fx/" because effects share one picture sheet.
    yield 'Fx/glow', field((128, 128), lambda x, y: numpy.clip(1 - numpy.hypot(x, y), 0, 1) ** 2.2)
    yield 'Fx/ray', field((64, 128), lambda x, y: (numpy.exp(-(x / .32) ** 2) - numpy.exp(-(1 / .32) ** 2)) * numpy.clip((1 - numpy.abs(y)) * 2.5, 0, 1) ** 1.5)
    yield 'Fx/spark', field((64, 64), lambda x, y: numpy.clip(1 - numpy.abs(x * y) * 40 - numpy.hypot(x, y), 0, 1) + numpy.clip(1 - numpy.hypot(x, y) * 3.4, 0, 1) ** 1.5)
    yield 'Fx/dot', field((32, 32), lambda x, y: numpy.clip((1 - numpy.hypot(x, y)) * 3, 0, 1))
    yield 'Fx/ring', field((256, 256), lambda x, y: numpy.exp(-((numpy.hypot(x, y) - .86) / .035) ** 2) + .35 * numpy.clip(numpy.hypot(x, y) / .86, 0, 1) ** 6 * (numpy.hypot(x, y) < .86))
    yield 'Fx/chevron', field((128, 64), lambda x, y: numpy.clip(1.6 - numpy.abs(y - .55 + 1.1 * numpy.abs(x)) * 5, 0, 1) * numpy.clip((1 - numpy.abs(x)) * 5, 0, 1))
    for name, size, radius in (('bar', (64, 32), 16), ('round', (64, 64), 22), ('dot', (48, 48), 24)):
        big = Image.new('RGBA', (size[0] * 4, size[1] * 4), (255, 255, 255, 0))
        ImageDraw.Draw(big).rounded_rectangle((0, 0, size[0] * 4 - 1, size[1] * 4 - 1), radius * 4, (255, 255, 255, 255))
        yield name, big.resize(size, Image.LANCZOS)
    outline = Image.new('RGBA', (256, 256), (255, 255, 255, 0))
    ImageDraw.Draw(outline).rounded_rectangle((6, 6, 249, 249), 84, None, (255, 255, 255, 255), 20)
    yield 'outline', outline.resize((64, 64), Image.LANCZOS)
    yield 'softbox', soft()


def soft():
    mask = Image.new('L', (96, 96))
    ImageDraw.Draw(mask).rounded_rectangle((20, 20, 75, 75), 14, 255)
    image = Image.new('RGBA', (96, 96), (255, 255, 255, 0))
    image.putalpha(mask.filter(ImageFilter.GaussianBlur(8)))
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--only', nargs='+', help='Names from prompts.json, or shapes; the other pictures stay as they are')
    parser.add_argument('--pngquant', default=shutil.which('pngquant'))
    args = parser.parse_args()
    written = []

    def save(folder, name, image):
        path = IMAGES / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, **(dict(quality=88, optimize=True) if path.suffix == '.jpg' else dict(optimize=True)))
        if path.suffix == '.png' and args.pngquant:  # A third of the size; not visible at the size they are shown.
            subprocess.run([args.pngquant, '--force', '--skip-if-larger', '--strip', '--quality', '80-98', '--ext', '.png', path], check=False)
        written.append(path)

    for name, request in json.loads((HERE / 'prompts.json').read_text(encoding='utf-8'))['pictures'].items():
        if args.only and name not in args.only:
            continue
        raw = Image.open(args.raw / f'{name}.png')
        if name.startswith('bg-'):
            width = 800
            image = raw.convert('RGB').resize((width, round(raw.height * width / raw.width)), Image.LANCZOS)
            save('Backgrounds', name[3:] + '.jpg', looped(image, 150) if 'river' in name else image)
            continue
        image = lit(raw) if request.get('light') else keyed(raw)
        pieces = list(split(image, *request['grid'])) if 'grid' in request else [trimmed(image)]
        names = request.get('names', [name])
        if name.startswith('crew-'):
            portrait, chibi = pieces
            member = name[5:]
            save('Crew', member + '.png', scaled(portrait, 520))
            save('Crew', member + '-back.png', scaled(chibi, 176))
            continue
        folder, longest = next(place for key, place in PLACES.items() if name.startswith(key))
        for piece, title in zip(pieces, names):
            piece = scaled(piece, EFFECTS[title] if folder == 'Fx' else longest)
            if request.get('light'):
                piece = faded(piece)
            save(folder, title + '.png', squared(piece) if folder in ('Icons', 'Skills', 'Boons', 'Gear', 'Controls') else piece)
            if title == 'star':
                grey = piece.convert('LA').convert('RGBA')
                save(folder, 'star-off.png', Image.merge('RGBA', [*(band.point(lambda value: value * 45 // 100) for band in grey.split()[:3]), piece.getchannel('A')]))
    for name, image in shapes() if not args.only or 'shapes' in args.only else ():
        folder, _, title = name.rpartition('/')
        save(folder or 'Shapes', title + '.png', image)

    for name in ('coin', 'pearl'):  # They also fly about, and all effects come from one sheet.
        save('Fx', name + '.png', scaled(Image.open(IMAGES / 'Icons' / f'{name}.png').convert('RGBA'), 64))

    book = ROOT / 'scripts/self-made-images.json'
    pinned = {key: value for key, value in json.loads(book.read_text(encoding='utf-8')).items() if args.only or not (key.startswith('examples/firefly-ferry/') and '/Images/' in key)}
    pinned.update((path.relative_to(ROOT).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()) for path in written)
    book.write_text(json.dumps(dict(sorted(pinned.items())), indent=2) + '\n', encoding='utf-8', newline='\n')
    print(len(written), 'pictures', round(sum(path.stat().st_size for path in written) / 1e6, 1), 'MB')


if __name__ == '__main__':
    main()
