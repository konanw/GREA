"""Create a labelled contact sheet; optionally preserve every decoded source frame PTS.

Nominal mode samples at a fixed rate and labels approximate positions. Source-frame
mode labels presentation timestamps and writes their exact integer/time-base pairs;
a presentation timestamp is not proof of the time an input action occurred.
"""
import argparse
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import math
import re
import subprocess

from grea.host.files import is_link, temporary_directory
from grea.common import GreaError
from grea.host.paths import Path
from grea.features.evidence._artifact_common import digest
from PIL import Image, ImageDraw


_SHOWINFO_FRAME = re.compile(r"\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:\s*\S+.*?\bs:(\d+)x(\d+)")
_SHOWINFO_TIMEBASE = re.compile(r"config in time_base:\s*(\d+/\d+)")


def build_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--start', type=float, default=0, help='Seconds from the container start')
    p.add_argument('--duration', type=float, default=2)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--fps', type=float, help='Nominal samples per second (default 8)')
    mode.add_argument('--source-frames', action='store_true', help='Preserve every decoded frame and its source PTS')
    p.add_argument('--timestamps-output', type=Path, help='Required new JSON manifest in source-frame mode')
    p.add_argument('--max-frames', type=int, default=240, help='Source-frame limit; exceeding it fails without output')
    p.add_argument('--crop', nargs=4, type=int, metavar=('LEFT', 'TOP', 'RIGHT', 'BOTTOM'))
    p.add_argument('--columns', type=int, default=4)
    p.add_argument('--width', type=int, default=300)
    p.add_argument('--ffmpeg', default='ffmpeg')
    p.add_argument('--ffprobe', default='ffprobe', help='Probe used only in source-frame mode')
    p.add_argument('--timeout', type=float, default=300, help='Per media subprocess timeout in seconds')
    return p


def source_frames(a, tmp):
    """Extract a bounded sequence without resampling and return exact source PTS."""
    initial = a.source.stat()
    source_hash = digest(a.source)
    probe = subprocess.run([a.ffprobe, '-v', 'error',
                            '-show_entries', 'format=start_time:stream=codec_type,time_base,start_pts,width,height',
                            '-of', 'json', str(a.source)], capture_output=True, text=True,
                           timeout=a.timeout, check=True)
    details = json.loads(probe.stdout)
    streams = details.get('streams', [])
    video = next((stream for stream in streams if stream.get('codec_type') == 'video'), None)
    if video is None:
        raise ValueError('A video stream is required')
    try:
        origin = Decimal(details['format']['start_time'])
        if not origin.is_finite():
            raise ValueError('Container start time must be finite')
    except (KeyError, InvalidOperation, TypeError) as error:
        raise ValueError('Source-frame mode requires a known container start time') from error
    try:
        source_width, source_height = int(video['width']), int(video['height'])
        stream_base = Fraction(video['time_base'])
        if min(source_width, source_height) <= 0:
            raise ValueError('Source video dimensions must be positive')
        if stream_base <= 0:
            raise ValueError('Source video time base must be positive')
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        raise ValueError('Source video dimensions or time base are unavailable') from error
    origins = []
    for stream in streams:
        try:
            value = int(stream['start_pts']) * Fraction(stream['time_base'])
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        origins.append(value)
    # ffprobe's format start is printed to microseconds and can round past a
    # real first frame. Use the exact stream PTS when it agrees with that start.
    if not origins or abs(min(origins)-Fraction(origin)) > Fraction(1, 1_000_000):
        raise ValueError('Exact container start is not supported by the stream timestamps')
    exact_origin = min(origins)
    first = exact_origin + Fraction(str(a.start))
    last = first + Fraction(str(a.duration))
    if last <= 0:
        raise ValueError('Source-frame interval must end at a positive source timestamp')
    first_pts, end_pts = math.ceil(first/stream_base), math.ceil(last/stream_base)
    if not (-(2**63) <= first_pts < end_pts <= 2**63-1):
        raise ValueError('Requested source frame interval cannot be represented')
    # Downscale each temporary frame during decoding; retaining hundreds of
    # full-resolution PNGs can otherwise exhaust the user's disk.
    # Output-side -to may round to a frame after the requested end. Trim in
    # source PTS before showinfo so every reported record is exactly one tile.
    video_filter = f'trim=start_pts={first_pts}:end_pts={end_pts},showinfo,format=rgb24'
    if a.crop:
        left, top, right, bottom = a.crop
        if not (0 <= left < right and 0 <= top < bottom):
            raise ValueError('Crop must have nonnegative origin and positive dimensions')
        video_filter += f',crop={right-left}:{bottom-top}:{left}:{top}:exact=1'
        ratio = (bottom-top)/(right-left)
    else:
        # The decoded image may be autorotated by the container metadata.
        ratio = max(source_width/source_height, source_height/source_width)
    if a.width * math.ceil(a.width * ratio) * (a.max_frames+1) > 100_000_000:
        raise ValueError('Temporary frame budget exceeded; reduce --width or --max-frames')
    video_filter += f',scale={a.width}:-1:flags=lanczos'
    command = [a.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'info']
    # Seek before the requested boundary so microsecond seek rounding cannot
    # discard the first frame; trim below performs the exact PTS selection.
    if a.start > 1:
        command += ['-ss', str(Decimal(str(a.start))-Decimal(1))]
    command += ['-copyts', '-i', str(a.source), '-map', '0:v:0',
               '-vf', video_filter, '-fps_mode', 'passthrough', '-frames:v', str(a.max_frames + 1),
               '-start_number', '0', str(Path(tmp) / '%06d.png')]
    result = subprocess.run(command, capture_output=True, text=True, timeout=a.timeout, check=True)
    frames = sorted(Path(tmp).glob('*.png'))
    if len(frames) > a.max_frames:
        raise ValueError(f'Selected interval exceeds --max-frames ({a.max_frames})')
    if not frames:
        raise ValueError('No frames decoded in the selected interval')
    timebases = _SHOWINFO_TIMEBASE.findall(result.stderr)
    records = _SHOWINFO_FRAME.findall(result.stderr)
    if len(timebases) != 1 or len(records) != len(frames):
        raise ValueError('Could not associate decoded frames with presentation timestamps')
    try:
        base = Fraction(timebases[0])
    except (KeyError, ValueError, TypeError, ZeroDivisionError) as error:
        raise ValueError('Source video has no usable time base') from error
    if base != stream_base or base <= 0 or any(int(row[0]) != i for i, row in enumerate(records)):
        raise ValueError('Invalid or discontinuous source frame timestamps')
    dimensions = [(int(row[2]), int(row[3])) for row in records]
    if any(size != dimensions[0] for size in dimensions):
        raise ValueError('Recording dimensions changed within the selected interval')
    if a.crop and (a.crop[2] > dimensions[0][0] or a.crop[3] > dimensions[0][1]):
        raise ValueError('Crop exceeds recording bounds')
    pts = [int(row[1]) for row in records]
    if any(a > b for a, b in zip(pts, pts[1:])):
        raise ValueError('Source presentation timestamps are not monotonic')
    if any(not first <= value * base < last for value in pts):
        raise ValueError('A decoded frame fell outside the requested source interval')
    after = a.source.stat()
    if (initial.st_dev, initial.st_ino, initial.st_size, initial.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('Source changed during extraction')
    data = {
        'schemaVersion': 1,
        'source': {'path': str(a.source.resolve()), 'sha256': source_hash, 'bytes': initial.st_size,
                   'containerStartSeconds': str(origin),
                   'containerStartRational': f'{exact_origin.numerator}/{exact_origin.denominator}'},
        'selection': {'startSecondsFromContainerStart': a.start, 'durationSeconds': a.duration,
                      'sourceDimensions': list(dimensions[0]), 'crop': list(a.crop) if a.crop else None,
                      'tileWidth': a.width, 'maxFrames': a.max_frames},
        'timestampMeaning': 'decoded source presentation timestamps, not input action timestamps',
        'timeBase': str(base.numerator) + '/' + str(base.denominator),
        'frames': [{'tile': i, 'pts': value} for i, value in enumerate(pts)],
    }
    return frames, [f'PTS {float(value * base):.3f}s' for value in pts], data


def main(argv=None):
    from grea.host.provider_tools import executable_or_install
    p = build_parser()
    a = p.parse_args(argv)
    rate = 8 if a.fps is None else a.fps
    if not all(math.isfinite(v) for v in (a.start, a.duration, rate, a.timeout)) or min(a.duration, rate, a.columns, a.width, a.timeout) <= 0 or a.start < 0:
        p.error('Dimensions, rate, timeout and duration must be positive and finite; start must be nonnegative')
    if a.source_frames != bool(a.timestamps_output):
        p.error('--source-frames requires --timestamps-output, which is only valid in that mode')
    if not 1 <= a.max_frames <= 5000:
        p.error('--max-frames must be between 1 and 5000')
    if not a.source.is_file() or (a.source_frames and a.source.is_symlink()):
        p.error('Source must be an existing regular file; source-frame evidence must not be a symlink')
    if a.columns > 256 or a.width > 8192:
        p.error('Columns or tile width exceed the supported limit')
    for path in (a.output, a.timestamps_output):
        if path and (path.exists() or is_link(path)):
            p.error('Output already exists')
    if a.timestamps_output and a.output.resolve() == a.timestamps_output.resolve():
        p.error('Sheet and timestamp manifest must be different files')
    with temporary_directory(prefix='game-frames-') as tmp:
        try:
            manifest = None
            if a.ffmpeg == 'ffmpeg':
                a.ffmpeg = executable_or_install('ffmpeg')
            if a.source_frames and a.ffprobe == 'ffprobe':
                a.ffprobe = executable_or_install('ffprobe')
            if a.source_frames:
                frames, labels, manifest = source_frames(a, tmp)
            else:
                subprocess.run([a.ffmpeg, '-nostdin', '-v', 'error', '-ss', str(a.start), '-i', str(a.source),
                                '-t', str(a.duration), '-vf', f'fps={rate}', str(Path(tmp)/'%06d.png')],
                               check=True, timeout=a.timeout)
                frames = sorted(Path(tmp).glob('*.png'))
                labels = [f'~{a.start+i/rate:.3f}s' for i in range(len(frames))]
            if not frames:
                p.error('No frames decoded')
            with Image.open(frames[0]) as source:
                source_size = source.size
            if a.crop and not a.source_frames:
                l, t, r, b = a.crop
                if not (0 <= l < r <= source_size[0] and 0 <= t < b <= source_size[1]):
                    p.error('Crop exceeds recording bounds')
                source_size = (r-l, b-t)
            tile_height = round(source_size[1]*a.width/source_size[0])
            if tile_height < 1:
                p.error('Tile height is zero; choose a wider tile')
            height = tile_height+24
            if a.columns*a.width * math.ceil(len(frames)/a.columns)*height > 100_000_000:
                p.error('Contact sheet exceeds the 100 million pixel limit; reduce width, columns or duration')
            sheet = Image.new('RGB', (a.columns*a.width, math.ceil(len(frames)/a.columns)*height), '#172033')
            draw = ImageDraw.Draw(sheet)
            for i, (frame, label) in enumerate(zip(frames, labels)):
                with Image.open(frame) as source:
                    im = source.convert('RGB')
                if a.crop and not a.source_frames:
                    if a.crop[2] > im.width or a.crop[3] > im.height:
                        p.error('Crop exceeds recording bounds')
                    im = im.crop(a.crop)
                if im.size != source_size:
                    p.error('Recording dimensions changed within the selected interval')
                im = im.resize((a.width, tile_height))
                x, y = i % a.columns*a.width, i//a.columns*height
                sheet.paste(im, (x, y))
                draw.text((x+8, y+height-20), label, fill='white')
            a.output.parent.mkdir(parents=True, exist_ok=True)
            if a.timestamps_output:
                a.timestamps_output.parent.mkdir(parents=True, exist_ok=True)
            # Reserve exclusive outputs before writing so existing evidence is never overwritten.
            created = []
            try:
                with a.output.open('xb') as output:
                    created.append(a.output)
                    sheet.save(output, format=Image.registered_extensions().get(a.output.suffix.lower()))
                if manifest is not None:
                    with a.timestamps_output.open('x', encoding='utf-8') as output:
                        created.append(a.timestamps_output)
                        json.dump(manifest, output, ensure_ascii=False, indent=2, allow_nan=False)
                        output.write('\n')
            except Exception:
                for path in created:
                    path.unlink(missing_ok=True)
                raise
        except (GreaError, OSError, ValueError, subprocess.SubprocessError) as error:
            p.error(str(error))


if __name__ == '__main__':
    main()
