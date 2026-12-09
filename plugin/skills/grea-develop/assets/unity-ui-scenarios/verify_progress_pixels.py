"""Check a left-to-right progress track in lossless Player screenshots against authored colors."""
import argparse
import json
import math
from pathlib import Path

from PIL import Image


def rgb(value):
    if not isinstance(value,list) or len(value)!=3 or any(type(x) is not int or not 0<=x<=255 for x in value):
        raise ValueError('Expected an RGB byte triplet')
    return tuple(value)


def distance(a,b):
    return max(abs(x-y) for x,y in zip(a,b))


def verify(contract_path):
    spec=json.loads(contract_path.read_bytes())
    width,height=spec['viewport']
    start,stop,y=spec['scanline']
    if not all(type(v) is int for v in (width,height,start,stop,y)) or not (0<=start<stop<=width and 0<=y<height):
        raise ValueError('Scanline must fit the declared viewport')
    fill,track=rgb(spec['fillRGB']),rgb(spec['trackRGB'])
    radius=spec['channelTolerance']
    if type(radius) is not int or radius<0 or 2*radius>=distance(fill,track):
        raise ValueError('Expected disjoint fill and track color ranges')
    tolerance=spec['fractionTolerance']
    if not 0<=tolerance<.5:
        raise ValueError('Progress tolerance must distinguish empty from full')
    results=[]
    for sample in spec['samples']:
        expected=sample['expected']
        if not math.isfinite(expected) or not 0<=expected<=1:
            raise ValueError('Expected a finite progress fraction')
        with Image.open(contract_path.parent/sample['file']) as image:
            if image.format!='PNG' or image.size!=(width,height):
                raise ValueError('Expected a lossless PNG at the stated viewport')
            pixels=image.convert('RGB').crop((start,y,stop,y+1))
            colors=[pixels.getpixel((i,0)) for i in range(stop-start)]
        filled=unknown=incorrect=0
        for i,color in enumerate(colors):
            is_fill=distance(color,fill)<=radius
            is_track=distance(color,track)<=radius
            filled+=is_fill
            unknown+=not(is_fill or is_track)
            wanted_fill=(i+.5)/len(colors)<expected
            incorrect+=not(is_fill if wanted_fill else is_track)
        fraction=filled/len(colors)
        results.append(dict(file=sample['file'],expected=expected,visibleFraction=fraction,
                            unknownPixels=unknown,wrongPixels=incorrect,
                            passed=incorrect/len(colors)<=tolerance and abs(fraction-expected)<=tolerance))
    if not results:
        raise ValueError('At least one screenshot is required')
    return dict(status='passed' if all(r['passed'] for r in results) else 'failed',samples=results)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('contract',type=Path)
    result=verify(parser.parse_args().contract)
    print(json.dumps(result,indent=2))
    raise SystemExit(result['status']!='passed')
