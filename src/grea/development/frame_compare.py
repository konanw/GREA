"""Compare two frame sequences frame by frame: a reference (e.g. a phone recording exported to PNG frames) and a
test sequence (e.g. the play probe `capture-sequence` output).

Both sides are cut to a region (pixels or fractions, origin top-left; `fit-width`/`fit-height` cut the reference to
the test aspect around its centre, which drops safe-area bars and notch rows on taller phones), scaled to one
comparison size, and paired by time: test frame i is shown at i / testFps, the reference frame at the same time
after the aligned start. The start is given (`--align start`, a start frame on each side, e.g. the frame of the
tap) or searched (`--align auto`: the reference offset whose first frames look most like the test start).

Per pair: SSIM over 8x8 blocks of luminance, mean absolute RGB difference and the share of pixels differing by more
than 32. Writes frame-compare.json, a strip image (reference / test / difference per column, every N frames, the
worst pairs framed in red) and side-by-side images of the worst pairs. Pillow only; no numpy.
"""

import json
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageMath, ImageOps

CONTRACT = 'grea-ui-frame-compare/1'
BLOCK = 8
C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2


def frames_in(folder):
    """PNG frames of a folder in natural name order, and the folder's sequence.json (play probe) if present."""
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f'Not a frame folder: {folder}')
    key = lambda p: [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', p.name)]
    files = sorted((p for p in folder.iterdir() if p.suffix.lower() == '.png'), key=key)
    if not files:
        raise ValueError(f'No PNG frames in {folder}')
    manifest = folder / 'sequence.json'
    meta = json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else None
    return files, meta


def parse_region(text, size, aspect=None):
    """Pixel box (left, top, right, bottom) from 'x0,y0,x1,y1' (all <= 1: fractions), 'fit-width', 'fit-height'
    or None (whole frame). Fit modes need the test aspect (width / height)."""
    width, height = size
    if not text:
        return (0, 0, width, height)
    if text in ('fit-width', 'fit-height'):
        if not aspect:
            raise ValueError('fit regions need the test aspect')
        if text == 'fit-width':
            h = min(height, round(width / aspect))
            top = (height - h) // 2
            return (0, top, width, top + h)
        w = min(width, round(height * aspect))
        left = (width - w) // 2
        return (left, 0, left + w, height)
    try:
        values = [float(v) for v in text.split(',')]
    except ValueError:
        raise ValueError(f'Region must be x0,y0,x1,y1, fit-width or fit-height: {text!r}') from None
    if len(values) != 4:
        raise ValueError(f'Region must have four numbers: {text!r}')
    if all(0 <= v <= 1 for v in values):
        values = [values[0] * width, values[1] * height, values[2] * width, values[3] * height]
    box = tuple(int(round(v)) for v in values)
    if not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height):
        raise ValueError(f'Region {text!r} is outside the {width}x{height} frame')
    return box


def _float(image):
    return image.convert('L').convert('F')


def _blocks(image, size):
    return image.resize(size, Image.Resampling.BOX)


def ssim(a, b):
    """Mean SSIM over BLOCK x BLOCK blocks of the luminance of two same-size RGB images."""
    x, y = _float(a), _float(b)
    size = (max(1, a.width // BLOCK), max(1, a.height // BLOCK))
    mx, my = _blocks(x, size), _blocks(y, size)
    xx = _blocks(ImageMath.lambda_eval(lambda e: e['x'] * e['x'], x=x), size)
    yy = _blocks(ImageMath.lambda_eval(lambda e: e['y'] * e['y'], y=y), size)
    xy = _blocks(ImageMath.lambda_eval(lambda e: e['x'] * e['y'], x=x, y=y), size)
    value = ImageMath.lambda_eval(
        lambda e: ((e['mx'] * e['my'] * 2 + C1) * ((e['xy'] - e['mx'] * e['my']) * 2 + C2))
        / ((e['mx'] * e['mx'] + e['my'] * e['my'] + C1) * ((e['xx'] - e['mx'] * e['mx']) + (e['yy'] - e['my'] * e['my']) + C2)),
        mx=mx, my=my, xx=xx, yy=yy, xy=xy)
    return value.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))


def difference(a, b):
    delta = ImageChops.difference(a, b)
    gray = delta.convert('L')
    histogram = gray.histogram()
    total = a.width * a.height
    channels = delta.split()
    mean = sum(sum(i * n for i, n in enumerate(c.histogram())) for c in channels) / (3 * total)
    return mean, sum(histogram[33:]) / total, delta


class Side:
    def __init__(self, folder, region, size, aspect=None, fps=None):
        self.files, self.meta = frames_in(folder)
        with Image.open(self.files[0]) as first:
            self.frame_size = first.size
        self.box = parse_region(region, self.frame_size, aspect)
        self.size = size
        self.fps = fps or (self.meta or {}).get('fps')
        self.cache = {}

    @property
    def aspect(self):
        return (self.box[2] - self.box[0]) / (self.box[3] - self.box[1])

    def image(self, index, size=None):
        size = size or self.size
        key = (index, size)
        if key not in self.cache:
            with Image.open(self.files[index]) as frame:
                if frame.size != self.frame_size:
                    raise ValueError(f'Frame size changes within {self.files[index].parent}')
                self.cache[key] = frame.convert('RGB').crop(self.box).resize(size, Image.Resampling.LANCZOS)
            if len(self.cache) > 600:
                self.cache.pop(next(iter(self.cache)))
        return self.cache[key]


def _pairs(test, reference, test_start, reference_start, count=None):
    rows = []
    for i in range(test_start, len(test.files)):
        t = (i - test_start) / test.fps
        j = reference_start + round(t * reference.fps)
        if j >= len(reference.files) or (count is not None and len(rows) >= count):
            break
        rows.append((i, j, t))
    return rows


def auto_start(test, reference, test_start, search, probe_frames=8):
    """Reference start frame whose next frames look most like the test's first frames (mean SSIM, small size)."""
    small = (max(16, test.size[0] // 3), max(16, test.size[1] // 3))
    scores = []
    for offset in range(0, min(search, len(reference.files) - 1) + 1):
        pairs = _pairs(test, reference, test_start, offset, probe_frames)
        if not pairs:
            break
        score = sum(ssim(test.image(i, small), reference.image(j, small)) for i, j, _ in pairs) / len(pairs)
        scores.append((score, offset))
    if not scores:
        raise ValueError('No reference frames to align against')
    best = max(scores)
    return best[1], round(best[0], 4), [dict(offset=o, ssim=round(s, 4)) for s, o in scores]


def _label(image, text, color=(255, 255, 255)):
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, image.width, 12), fill=(0, 0, 0))
    draw.text((2, 0), text, fill=color)
    return image


def compare(reference, test, out, reference_region=None, test_region=None, reference_fps=None, test_fps=None,
            align='start', reference_start=0, test_start=0, search=120, width=180, strip_every=None, top=5,
            ssim_threshold=0.8):
    from grea.kernel.io import safe

    out = safe(out)
    if out.exists():
        raise ValueError(f'Output exists: {out}')
    probe = Side(test, test_region, (1, 1))
    height = max(BLOCK, round(width / probe.aspect))
    size = (width, height)
    test_side = Side(test, test_region, size, fps=test_fps)
    test_side.fps = test_side.fps or 60
    reference_side = Side(reference, reference_region, size, aspect=test_side.aspect, fps=reference_fps)
    reference_side.fps = reference_side.fps or test_side.fps
    alignment = dict(mode=align, testStart=test_start)
    if align == 'auto':
        reference_start, score, curve = auto_start(test_side, reference_side, test_start, search)
        alignment.update(searchedFrames=len(curve), startSsim=score, curve=curve)
    elif align != 'start':
        raise ValueError('align must be start or auto')
    alignment['referenceStart'] = reference_start
    pairs = _pairs(test_side, reference_side, test_start, reference_start)
    if not pairs:
        raise ValueError('No frame pairs after alignment')
    rows, deltas = [], {}
    for i, j, t in pairs:
        a, b = reference_side.image(j), test_side.image(i)
        score = ssim(a, b)
        mean, changed, delta = difference(a, b)
        deltas[i] = delta
        rows.append(dict(test=i, reference=j, time=round(t, 4), testFile=test_side.files[i].name,
                         referenceFile=reference_side.files[j].name, ssim=round(score, 4),
                         meanAbsDiff=round(mean, 3), changedFraction=round(changed, 4)))
    worst = sorted(rows, key=lambda r: (r['ssim'], -r['meanAbsDiff']))[:top]
    from grea.kernel.io import new_output

    out = new_output(out, [reference, test])
    # Strip: one column every N pairs (at most 40 columns), reference / test / difference.
    step = strip_every or max(1, -(-len(rows) // 40))
    columns = rows[::step]
    worst_ids = {r['test'] for r in worst}
    for row in worst:
        if row not in columns:
            columns.append(row)
    columns.sort(key=lambda r: r['test'])
    thumb = (min(width, 120), round(min(width, 120) / test_side.aspect))
    strip = Image.new('RGB', (thumb[0] * len(columns), thumb[1] * 3 + 14), (32, 32, 32))
    for k, row in enumerate(columns):
        x = k * thumb[0]
        cells = (reference_side.image(row['reference']), test_side.image(row['test']),
                 ImageOps.autocontrast(deltas[row['test']].convert('L')).convert('RGB'))
        for n, cell in enumerate(cells):
            strip.paste(cell.resize(thumb), (x, 14 + n * thumb[1]))
        draw = ImageDraw.Draw(strip)
        bad = row['test'] in worst_ids
        draw.text((x + 2, 1), f"{row['test']}:{row['ssim']:.2f}", fill=(255, 80, 80) if bad else (230, 230, 230))
        if bad:
            draw.rectangle((x, 14, x + thumb[0] - 1, strip.height - 1), outline=(255, 0, 0), width=2)
    strip.save(out / 'strip.png')
    worst_files = []
    for rank, row in enumerate(worst, 1):
        a = reference_side.image(row['reference']).resize((width * 2, height * 2))
        b = test_side.image(row['test']).resize((width * 2, height * 2))
        d = ImageOps.autocontrast(deltas[row['test']].convert('L')).convert('RGB').resize((width * 2, height * 2))
        sheet = Image.new('RGB', (width * 6, height * 2))
        for n, cell in enumerate((_label(a, f"ref {row['reference']}"), _label(b, f"test {row['test']}"), _label(d, f"ssim {row['ssim']:.3f}"))):
            sheet.paste(cell, (n * width * 2, 0))
        name = f'worst-{rank:02d}-test{row["test"]:05d}.png'
        sheet.save(out / name)
        worst_files.append(name)
    scores = [r['ssim'] for r in rows]
    report = dict(contract=CONTRACT,
                  reference=dict(folder=str(Path(reference)), frames=len(reference_side.files), frameSize=list(reference_side.frame_size),
                                 region=list(reference_side.box), fps=reference_side.fps),
                  test=dict(folder=str(Path(test)), frames=len(test_side.files), frameSize=list(test_side.frame_size),
                            region=list(test_side.box), fps=test_side.fps),
                  compareSize=list(size), aspectDifference=round(abs(reference_side.aspect / test_side.aspect - 1), 4),
                  alignment=alignment, pairs=len(rows),
                  summary=dict(meanSsim=round(sum(scores) / len(scores), 4), minSsim=min(scores),
                               maxMeanAbsDiff=max(r['meanAbsDiff'] for r in rows),
                               identicalPairs=sum(1 for r in rows if r['meanAbsDiff'] == 0),
                               belowThreshold=sum(1 for s in scores if s < ssim_threshold), ssimThreshold=ssim_threshold),
                  worst=[dict(r, image=f) for r, f in zip(worst, worst_files)], strip='strip.png', stripEvery=step, frames=rows,
                  scope='Luminance SSIM over 8x8 blocks and RGB differences at the comparison size; regions are '
                        'stretched to one size, so a reference region of another aspect distorts the comparison.')
    (out / 'frame-compare.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline="\n")
    status = 'passed' if report['summary']['belowThreshold'] == 0 else 'issues'
    return dict(status=status, pairs=len(rows), summary=report['summary'], alignment={k: v for k, v in alignment.items() if k != 'curve'},
                report=str(out / 'frame-compare.json'), strip=str(out / 'strip.png'))
