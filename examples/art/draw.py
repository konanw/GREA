#!/usr/bin/env python3
"""Draw the picture that a request asks for, and write result.json. Stands for the artist in the user guide's example.

    uv run python examples/art/draw.py --request outputs/icon-request --output outputs/icon-result

The request comes from `grea art request`; the example replaces one icon of examples/firefly-ferry.
"""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw

GOLD, LIGHT, DARK, RIBBON = (226, 160, 52, 255), (255, 226, 140, 255), (122, 70, 24, 255), (30, 130, 120, 255)


def medal(size):
    """A round medal with a ribbon, four times as large as needed and then scaled down."""
    big = size * 4
    image = Image.new('RGBA', (big, big))
    pen, at = ImageDraw.Draw(image), lambda *values: [round(value * big) for value in values]
    for side in (-1, 1):
        pen.polygon(at(.5, .30, .5 + side * .16, .05, .5 + side * .36, .05, .5 + side * .13, .46), RIBBON, DARK, round(big * .012))
    pen.ellipse(at(.17, .30, .83, .96), DARK)
    pen.ellipse(at(.19, .32, .81, .94), LIGHT)
    pen.ellipse(at(.23, .36, .77, .90), GOLD)
    pen.regular_polygon((round(big * .5), round(big * .63), round(big * .16)), 5, 0, LIGHT)
    pen.regular_polygon((round(big * .5), round(big * .63), round(big * .10)), 5, 36, DARK)
    return image.resize((size, size), Image.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--request', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New folder for the picture and result.json')
    args = parser.parse_args()
    request = json.loads((args.request / 'request.json').read_text(encoding='utf-8'))
    args.output.mkdir(parents=True)
    items = []
    for item in request['items']:
        picture = args.output / f"{item['id']}.png"
        medal(item['width']).save(picture)
        items.append(dict(id=item['id'], files=[dict(path=picture.name, sha256=hashlib.sha256(picture.read_bytes()).hexdigest(), fit='visible')],
                          provenance=dict(method='human', creator='GREA contributors', license='MIT', licenseReference='LICENSE of the GREA repository')))
    (args.output / 'result.json').write_text(json.dumps(dict(contract='grea-art-result/1', batch=request['batch'], items=items), indent=2) + '\n', encoding='utf-8')
    print(args.output / 'result.json')


if __name__ == '__main__':
    main()
