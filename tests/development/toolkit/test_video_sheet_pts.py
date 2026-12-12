"""Verify source-frame extraction against ffprobe using a real offset VFR clip."""
import json
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image


pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='ffmpeg and ffprobe are required')


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / 'variable-offset.mp4'
    subprocess.run([
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
        'testsrc=size=96x64:rate=10:duration=4', '-vf',
        "select='eq(n,0)+eq(n,1)+eq(n,3)+eq(n,6)+eq(n,9)+eq(n,22)+eq(n,29)+eq(n,36)',setpts=PTS+3/TB",
        '-fps_mode', 'vfr', '-c:v', 'mpeg4', '-y', str(path),
    ], check=True, timeout=30)
    return path


def cli(*args):
    return subprocess.run([sys.executable, '-m', 'grea.cli', 'evidence', 'video-sheet', *map(str, args)],
                          capture_output=True, text=True, timeout=60)


def test_source_pts_are_the_decoded_vfr_frames_with_a_nonzero_origin(recording, tmp_path):
    output, times = tmp_path/'sheet.png', tmp_path/'frames.json'
    result = cli(recording, '--output', output, '--source-frames', '--timestamps-output', times,
                 '--start', '0.1', '--duration', '0.7', '--crop', '0', '0', '48', '64',
                 '--columns', '2', '--width', '96')
    assert result.returncode == 0, result.stderr
    manifest = json.loads(times.read_text())
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames',
                            '-show_entries', 'frame=pts:stream=time_base', '-of', 'json', str(recording)],
                           capture_output=True, text=True, check=True, timeout=30)
    probed = json.loads(probe.stdout)
    base = Fraction(probed['streams'][0]['time_base'])
    expected = [int(f['pts']) for f in probed['frames']
                if Fraction(31, 10) <= int(f['pts'])*base < Fraction(38, 10)]
    assert [f['pts'] for f in manifest['frames']] == expected
    assert [f['tile'] for f in manifest['frames']] == list(range(len(expected)))
    assert len(expected) == 3 and expected[1]-expected[0] != expected[2]-expected[1]
    assert Fraction(manifest['timeBase']) == base
    assert manifest['source']['containerStartSeconds'] == '3.000000'
    assert manifest['selection']['sourceDimensions'] == [96, 64]
    assert len(manifest['source']['sha256']) == 64
    assert 'not input action' in manifest['timestampMeaning']
    with Image.open(output) as sheet:
        assert sheet.size == (192, 304)


def test_limits_and_existing_outputs_fail_without_writing(recording, tmp_path):
    sheet, times = tmp_path/'limited.png', tmp_path/'limited.json'
    result = cli(recording, '--output', sheet, '--source-frames', '--timestamps-output', times,
                 '--duration', '1', '--max-frames', '2')
    assert result.returncode != 0 and 'max-frames' in (result.stdout + result.stderr)
    assert not sheet.exists() and not times.exists()
    times.write_text('existing evidence')
    result = cli(recording, '--output', sheet, '--source-frames', '--timestamps-output', times)
    assert result.returncode != 0 and not sheet.exists()
    assert times.read_text() == 'existing evidence'
    result = cli(recording, '--output', sheet, '--source-frames')
    assert result.returncode != 0
    result = cli(recording, '--output', sheet, '--source-frames', '--fps', '8', '--timestamps-output', tmp_path/'x.json')
    assert result.returncode != 0
    result = cli(recording, '--output', sheet, '--start', 'nan')
    assert result.returncode != 0 and not sheet.exists()
    result = cli(recording, '--output', sheet, '--source-frames', '--timestamps-output', tmp_path/'crop.json',
                 '--crop', '0', '0', '1000', '1000')
    assert result.returncode != 0 and not sheet.exists() and not (tmp_path/'crop.json').exists()
    result = cli(recording, '--output', sheet, '--source-frames', '--timestamps-output', tmp_path/'budget.json',
                 '--width', '8192', '--max-frames', '5000')
    assert result.returncode != 0 and 'budget' in (result.stdout + result.stderr)
    assert not sheet.exists() and not (tmp_path/'budget.json').exists()


def test_source_pts_use_an_inclusive_start_and_exclusive_end(recording, tmp_path):
    sheet, times = tmp_path/'boundary.png', tmp_path/'boundary.json'
    result = cli(recording, '--output', sheet, '--source-frames', '--timestamps-output', times,
                 '--start', '0.1', '--duration', '0.2', '--columns', '2', '--width', '96')
    assert result.returncode == 0, result.stderr
    manifest = json.loads(times.read_text())
    base = Fraction(manifest['timeBase'])
    assert [item['pts'] * base for item in manifest['frames']] == [Fraction(31, 10)]


def test_rounded_container_start_does_not_drop_the_first_frame(tmp_path):
    source = tmp_path/'rounded-start.mp4'
    subprocess.run([
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
        'testsrc=size=96x64:rate=60000/1001:duration=1', '-vf',
        "settb=1/600,select='not(eq(mod(n,7),0))',setpts=PTS+134.5/TB",
        '-fps_mode', 'passthrough', '-enc_time_base', '1/600', '-c:v', 'mpeg4',
        '-video_track_timescale', '600', '-y', str(source),
    ], check=True, timeout=30)
    probe = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames',
        '-show_entries', 'frame=pts:stream=time_base,start_pts', '-of', 'json', str(source),
    ], text=True, timeout=30))
    sheet, times = tmp_path/'first.png', tmp_path/'first.json'
    result = cli(source, '--output', sheet, '--source-frames', '--timestamps-output', times,
                 '--start', '0', '--duration', '0.1', '--columns', '2', '--width', '96')
    assert result.returncode == 0, result.stderr
    manifest = json.loads(times.read_text())
    base = Fraction(probe['streams'][0]['time_base'])
    first = int(probe['frames'][0]['pts'])
    assert manifest['frames'][0]['pts'] == first
    assert Fraction(manifest['source']['containerStartRational']) == first*base


def test_legacy_nominal_sampling_remains_available(recording, tmp_path):
    output = tmp_path/'nominal.jpg'
    result = cli(recording, '--output', output, '--start', '0.1', '--duration', '0.7', '--fps', '8', '--width', '96')
    assert result.returncode == 0, result.stderr
    with Image.open(output) as sheet:
        assert sheet.width == 384 and sheet.height > 0


def test_checkpoint_order_vfr_gaps_and_pixels_match_independent_decode(recording, tmp_path):
    offsets = [2.21, 0.125, 0.3, 0, 2.2]
    output, times = tmp_path / 'points.png', tmp_path / 'points.json'
    result = cli(recording, '--output', output, '--at', *offsets, '--timestamps-output', times,
                 '--columns', len(offsets), '--width', 96)
    assert result.returncode == 0, result.stdout + result.stderr
    manifest = json.loads(times.read_text())
    assert manifest['selection']['mode'] == 'first_frame_at_or_after_each_offset'
    probe = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames',
        '-show_entries', 'frame=pts:stream=time_base,start_pts', '-of', 'json', str(recording),
    ], timeout=30))
    clock = Fraction(probe['streams'][0]['time_base'])
    origin = int(probe['streams'][0]['start_pts']) * clock
    pts = [int(frame['pts']) for frame in probe['frames']]
    rgb = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(recording), '-map', '0:v:0',
                                   '-fps_mode', 'passthrough', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
                                  timeout=30)
    assert len(rgb) == len(pts) * 96 * 64 * 3
    assert Fraction(manifest['timeBase']) == clock
    assert len(manifest['frames']) == len(offsets)
    with Image.open(output) as sheet:
        for tile, seconds in enumerate(offsets):
            index = next(i for i, p in enumerate(pts) if p * clock >= origin + Fraction(str(seconds)))
            assert manifest['frames'][tile] == {'tile': tile, 'pts': pts[index], 'requestedSeconds': seconds}
            size = 96 * 64 * 3
            actual = sheet.crop((tile * 96, 0, (tile + 1) * 96, 64)).tobytes()
            assert actual == rgb[index * size:(index + 1) * size]


@pytest.mark.parametrize(('options', 'message'), [
    (['--at', '0.1', '8'], 'No frames decoded'),
    (['--at', '-1'], 'nonnegative'),
    (['--at', 'nan'], 'finite'),
    (['--at', '0', '0.2', '--max-frames', '1'], 'max-frames'),
    (['--at', '0.2', '--start', '1'], 'separate interval'),
    (['--at', '0.2', '--fps', '2'], 'not allowed'),
])
def test_invalid_checkpoints_leave_no_partial_evidence(recording, tmp_path, options, message):
    sheet, times = tmp_path / 'points.png', tmp_path / 'points.json'
    result = cli(recording, '--output', sheet, '--timestamps-output', times, *options)
    assert result.returncode != 0 and message in result.stdout + result.stderr
    assert not sheet.exists() and not times.exists()
