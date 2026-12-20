#!/usr/bin/env python3
"""Cut Noto Sans SC down to the characters the game shows, in two weights.

Needed after a text uses a new character (a test says so). The source is NotoSansSC[wght].ttf from https://github.com/google/fonts/tree/main/ofl/notosanssc:
uv run --with fonttools==4.63.0 python examples/firefly-ferry/font.py --source NotoSansSC.ttf
"""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTENT = HERE / 'Project/Assets/Game/Content'
WEIGHTS = {'FerrySans-Medium.ttf': 500, 'FerrySans-Heavy.ttf': 800}


def characters():
    texts = ''.join(''.join(json.loads(path.read_text(encoding='utf-8')).values()) for path in sorted((CONTENT / 'Labels').glob('*.json')))
    return sorted({*map(chr, range(0x20, 0x7F)), *'，。、：；！？（）《》“”‘’…—·×％＋－／‰', *(one for one in texts if one >= ' ')})


def main():
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--source', required=True, type=Path)
    args = parser.parse_args()
    book = HERE.parents[1] / 'scripts/self-made-images.json'
    pinned = json.loads(book.read_text(encoding='utf-8'))
    for name, weight in WEIGHTS.items():
        # First the characters, then the weight: the other way round takes a minute.
        font = TTFont(args.source)
        options = subset.Options(layout_features=['kern'], hinting=False, notdef_outline=True, name_IDs=['*'], recalc_timestamp=False)
        cutter = subset.Subsetter(options)
        cutter.populate(text=''.join(characters()))
        cutter.subset(font)
        font = instancer.instantiateVariableFont(font, {'wght': weight})
        # The licence asks for a name of its own.
        for record in font['name'].names:
            if record.nameID in (1, 3, 4, 6, 16):
                record.string = name[:-4] if record.nameID in (3, 4, 6) else 'Ferry Sans'
        path = CONTENT / 'Fonts' / name
        path.parent.mkdir(exist_ok=True)
        font.save(path)
        pinned[path.relative_to(book.parents[1]).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        print(name, len(font.getGlyphOrder()), 'glyphs', path.stat().st_size, 'bytes')
    book.write_text(json.dumps(dict(sorted(pinned.items())), indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
