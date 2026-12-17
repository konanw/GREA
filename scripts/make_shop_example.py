#!/usr/bin/env python3
"""Draw examples/cocos-shop, a small self-made Cocos Creator 2.4 package.

Every picture is drawn here; glyphs come from Aileron (CC0), which ships with Pillow. The output contains no game
material. After a change, update scripts/self-made-images.json with the digests this script prints.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FONT_SIZE = 40
ITEMS = (('Coins x100', 'coin', '6'), ('Gems x10', 'gem', '30'), ('Gems x60', 'gem', '128'))


def uuid(number):
    return '00000000-0000-4000-8000-%012d' % number


def rounded(size, radius, fill, line=None, width=0):
    image = Image.new('RGBA', (size * 4, size * 4))
    ImageDraw.Draw(image).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), radius * 4, fill, line, width * 4)
    return image.resize((size, size), Image.LANCZOS)


def icon(draw):
    image = Image.new('RGBA', (256, 256))
    draw(ImageDraw.Draw(image))
    return image.resize((64, 64), Image.LANCZOS)


def coin(draw):
    draw.ellipse((8, 8, 247, 247), (214, 150, 40, 255))
    draw.ellipse((36, 36, 219, 219), (250, 205, 90, 255))
    draw.rectangle((112, 80, 143, 175), (214, 150, 40, 255))


def gem(draw):
    draw.polygon([(128, 16), (236, 104), (128, 240), (20, 104)], (80, 170, 240, 255))
    draw.polygon([(128, 16), (172, 104), (128, 240), (84, 104)], (150, 215, 255, 255))


def glyphs(text):
    font = ImageFont.load_default(FONT_SIZE)
    height = sum(font.getmetrics())
    atlas = Image.new('RGBA', (256, 256), (255, 255, 255, 0))
    draw, entries, x, y = ImageDraw.Draw(atlas), {}, 2, 2
    for char in sorted(set(text)):
        left, top, right, bottom = (int(v) for v in font.getbbox(char))
        width, tall = max(1, right - left), max(1, bottom - top)
        if x + width + 2 > 256:
            x, y = 2, y + height + 2
        draw.text((x - left, y - top), char, (255, 255, 255, 255), font)
        entries[str(ord(char))] = dict(rect=dict(x=x, y=y, width=width, height=tall), xOffset=left, yOffset=top,
                                       xAdvance=round(font.getlength(char)))
        x += width + 3
    return atlas, dict(fontSize=FONT_SIZE, commonHeight=height, atlasName='font.png', fontDefDictionary=entries,
                       kerningDict={})


def asset(kind, data, depends=()):
    """The published form of one asset that only depends on other assets."""
    count = len(depends)
    return [1, list(depends), [], [kind], [], [data], [0], [], [0] * count, ['texture'] * count, list(range(count))]


def graph(objects):
    """The published form of an object graph: field names and values are stored apart."""
    classes, masks, values = [], [], []
    for index, item in enumerate(objects):
        keys = [key for key in item if key != '__type__']
        classes.append([item['__type__'], keys, len(keys) + 1])
        masks.append([index, *range(len(keys)), len(keys) + 1])
        values.append([index, *[item[key] for key in keys]])
    return [1, [], [], classes, masks, values, [], [], [], [], []]


class Scene:
    """Nodes and components of the shop window."""

    def __init__(self, frames, font):
        self.frames, self.font = frames, font
        self.objects = [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}}]

    def node(self, name, size, position=(0, 0), parent=None):
        index = len(self.objects)
        self.objects.append(dict(
            __type__='cc.Node', _name=name, _parent={'__id__': parent} if parent else None, _children=[], _active=True,
            _components=[], _contentSize=dict(width=size[0], height=size[1]), _anchorPoint=dict(x=.5, y=.5),
            _trs=[*position, 0, 0, 0, 0, 1, 1, 1, 1]))
        if parent:
            self.objects[parent]['_children'].append({'__id__': index})
        return index

    def component(self, node, kind, **fields):
        self.objects[node]['_components'].append({'__id__': len(self.objects)})
        self.objects.append(dict(__type__=kind, node={'__id__': node}, **fields))

    def sprite(self, node, frame, sliced=False):
        self.component(node, 'cc.Sprite', _spriteFrame={'__uuid__': self.frames[frame]}, _type=int(sliced), _sizeMode=0)

    def label(self, node, text, size):
        self.component(node, 'cc.Label', **{
            '_string': text, '_N$string': text, '_fontSize': size, '_lineHeight': size + 8, '_isSystemFontUsed': False,
            '_N$file': {'__uuid__': self.font}, '_N$horizontalAlign': 1, '_N$verticalAlign': 1})

    def shop(self):
        window = self.node('Shop', (600, 520))
        self.sprite(window, 'panel', True)
        self.label(self.node('Title', (300, 60), (0, 205), window), 'SHOP', 40)
        for index, (name, picture, price) in enumerate(ITEMS):
            row = self.node('Item%d' % (index + 1), (540, 110), (0, 105 - index * 125), window)
            self.sprite(row, 'row', True)
            self.sprite(self.node('Icon', (72, 72), (-215, 0), row), picture)
            self.label(self.node('Name', (220, 50), (-50, 0), row), name, 28)
            buy = self.node('Buy', (140, 60), (180, 0), row)
            self.sprite(buy, 'button', True)
            self.label(self.node('Price', (130, 50), parent=buy), price, 28)
        return self.objects


def build(root):
    atlas, font = glyphs(' SHOP' + ''.join(name + price for name, _, price in ITEMS))
    pictures = dict(panel=(rounded(64, 18, (38, 50, 74, 255), (92, 122, 170, 255), 3), 22),
                    row=(rounded(48, 12, (56, 72, 104, 255)), 16),
                    button=(rounded(48, 14, (70, 170, 110, 255), (130, 220, 160, 255), 2), 18),
                    coin=(icon(coin), 0), gem=(icon(gem), 0), font=(atlas, 0))
    uuids, paths, frames = [], {}, {}

    def write(key, data):
        path = root / 'import' / key[:2] / (key + '.a.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8', newline='\n')

    def publish(key, name, kind):
        paths[str(len(uuids))] = ['shop/' + name, kind]
        uuids.append(key)

    for index, (name, (image, border)) in enumerate(pictures.items()):
        frame, texture = uuid(10 + index), uuid(30 + index)
        frames[name] = frame
        width, height = image.size
        write(frame, asset('cc.SpriteFrame', dict(name=name, rect=[0, 0, width, height], originalSize=[width, height],
                                                  offset=[0, 0], capInsets=[border] * 4), [texture]))
        write(texture, asset('cc.Texture2D', '0,9729,9729,33071,33071,0,0,1'))
        path = root / 'native' / texture[:2] / (texture + '.b.png')
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, optimize=True)
        publish(frame, name, 0)
        uuids.append(texture)
    write(uuid(60), graph([dict(__type__='cc.BitmapFont', _name='shop-font', fontSize=FONT_SIZE,
                                spriteFrame={'__uuid__': frames['font']}, _fntConfig=font)]))
    publish(uuid(60), 'shop-font', 2)
    write(uuid(50), graph(Scene(frames, uuid(60)).shop()))
    publish(uuid(50), 'Shop', 1)
    config = dict(name='sample', engineVersion='2.4.15', uuids=uuids, paths=paths, packs={},
                  types=['cc.SpriteFrame', 'cc.Prefab', 'cc.BitmapFont'],
                  versions={'import': [v for i in range(len(uuids)) for v in (i, 'a')],
                            'native': [v for i in range(1, len(pictures) * 2, 2) for v in (i, 'b')]})
    (root / 'config.json').write_text(json.dumps(config, indent=1) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'examples/cocos-shop')
    target = parser.parse_args().out
    shutil.rmtree(target, ignore_errors=True)
    build(target)
    for picture in sorted(target.rglob('*.png')):
        print(hashlib.sha256(picture.read_bytes()).hexdigest(), picture.relative_to(target).as_posix())
