import json

import pytest
from PIL import Image, ImageDraw

from grea.development.frame_compare import compare, parse_region, ssim


def scene(size, t, notch=0, shift=0):
    """A window that slides in: a white panel whose top edge moves with t (0..1), on a dark background.
    `notch` adds bars above and below (a taller phone), `shift` moves the panel (a visual defect)."""
    width, height = size
    image = Image.new('RGB', (width, height + 2 * notch), (10, 10, 30))
    draw = ImageDraw.Draw(image)
    top = notch + int(height * (1 - 0.6 * t)) + shift
    bottom = notch + height - height // 10
    if top < bottom:
        draw.rectangle((width // 8, top, width * 7 // 8, bottom), fill=(240, 240, 240))
        draw.ellipse((width // 3, top + 5, width * 2 // 3, top + 5 + width // 3), fill=(200, 60, 40))
    if notch:
        draw.rectangle((0, 0, width, notch), fill=(0, 0, 0))
        draw.rectangle((0, notch + height, width, height + 2 * notch), fill=(0, 0, 0))
    return image


def write(folder, frames):
    folder.mkdir()
    for i, frame in enumerate(frames):
        frame.save(folder / f'frame-{i:05d}.png')
    return folder


def test_ssim_bounds():
    a = scene((150, 267), 0.5)
    assert ssim(a, a) == pytest.approx(1.0, abs=1e-4)
    assert ssim(a, scene((150, 267), 0.0)) < 0.9


def test_regions():
    assert parse_region(None, (100, 200)) == (0, 0, 100, 200)
    assert parse_region('0,0.25,1,0.75', (100, 200)) == (0, 50, 100, 150)
    assert parse_region('10,20,60,120', (100, 200)) == (10, 20, 60, 120)
    # A 1290x2796 recording cut to a 750x1334 aspect around its centre.
    box = parse_region('fit-width', (1290, 2796), 750 / 1334)
    assert box[0] == 0 and box[2] == 1290 and abs((box[3] - box[1]) - 1290 * 1334 / 750) <= 1 and box[1] == 2796 - box[3]
    with pytest.raises(ValueError):
        parse_region('0,0,200,10', (100, 100))


def test_identical_runs_and_resolution_alignment(tmp_path):
    # Reference: a taller, larger recording at 30 fps that starts 6 frames before the event; test: 60 fps.
    reference = write(tmp_path / 'ref', [scene((300, 534), 0)] * 6 + [scene((300, 534), min(1, i / 15), notch=0) for i in range(16)])
    test = write(tmp_path / 'test', [scene((150, 267), min(1, i / 30)) for i in range(30)])
    (test / 'sequence.json').write_text(json.dumps(dict(fps=60, frames=[])))
    result = compare(str(reference), str(test), str(tmp_path / 'out'), reference_fps=30, reference_start=6, width=120)
    # Odd 60 fps frames fall between two 30 fps frames; the pairing still keeps every pair close.
    assert result['summary']['minSsim'] > 0.8 and result['summary']['meanSsim'] > 0.93 and result['status'] == 'passed'
    report = json.loads((tmp_path / 'out' / 'frame-compare.json').read_text())
    assert report['test']['fps'] == 60 and report['frames'][2]['reference'] == 7
    assert (tmp_path / 'out' / 'strip.png').is_file() and report['worst'][0]['image'].startswith('worst-01')
    # Two equal runs: every pair identical.
    again = write(tmp_path / 'again', [scene((150, 267), min(1, i / 30)) for i in range(30)])
    same = compare(str(test), str(again), str(tmp_path / 'same'), reference_fps=60, test_fps=60)
    assert same['summary']['identicalPairs'] == 30 and same['summary']['minSsim'] == pytest.approx(1.0, abs=1e-4)


def test_auto_alignment_with_notch_bars_and_defect(tmp_path):
    reference = write(tmp_path / 'ref', [scene((150, 267), 0, notch=40)] * 9
                      + [scene((150, 267), min(1, i / 20), notch=40) for i in range(25)])
    test = write(tmp_path / 'test', [scene((150, 267), min(1, i / 20), shift=30 if 12 <= i <= 14 else 0) for i in range(20)])
    result = compare(str(reference), str(test), str(tmp_path / 'out'), reference_region='fit-width', reference_fps=60,
                     test_fps=60, align='auto', search=20, width=120)
    assert result['alignment']['referenceStart'] == 9
    report = json.loads((tmp_path / 'out' / 'frame-compare.json').read_text())
    assert {w['test'] for w in report['worst'][:3]} == {12, 13, 14}
