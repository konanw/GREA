"""Cut gameplay recordings into scenes and keep one steady keyframe per scene.

Each recording is decoded once, at a low sample rate, through a pipe; nothing is written but the keyframes. A scene
starts where a sample differs much from the previous one (a cut) or has drifted far from the scene's first sample (a
fade, a slide or a scroll). Scenes shorter than ``min_segment`` are transitions and keep no keyframe. Inside a scene the
keyframe is the sample after the settle time that differs least from its neighbours. Keyframes that look alike are one
screen that was visited more than once. What the recording shows besides the game (another app, a message) can be left
out by time or by screen id: those pictures are deleted, and the other screens keep their ids. Every threshold is in the result, and the same input gives the same result.
"""

import json
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from grea import __version__
from grea.contracts.analysis_captures import KEYFRAMES
from grea.kernel import image_similarity as similar

DEFAULTS = dict(sampleFps=2.0, frameWidth=540, thumbWidth=36, cut=18.0, drift=28.0, minSegment=1.0, settle=0.5,
                sameHash=6, sameDifference=10.0, autoCropSeconds=30.0, autoCropTolerance=10)
MAX_SIDE = 1334


class MediaError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _seconds(text):
    """Seconds of '95', '95.5', '1:35' or '0:01:35'."""
    value = 0.0
    for part in text.split(":"):
        value = value * 60 + float(part)
    return value


def parse_exclude(values):
    """(screen ids, [(start, end) in seconds]) of --exclude values: S012, S012-S015, 12:30-12:45 or 750-765."""
    ids, spans = [], []
    clock = r"\d+(?::\d{1,2}){0,2}(?:\.\d+)?"
    for value in values or []:
        text = value.strip()
        if found := re.fullmatch(r"S(\d+)(?:-S(\d+))?", text):
            first, last = int(found[1]), int(found[2] or found[1])
            if first <= last:
                ids += [f"S{number:03d}" for number in range(first, last + 1)]
                continue
        elif found := re.fullmatch(f"({clock})-({clock})", text):
            start, end = _seconds(found[1]), _seconds(found[2])
            if start < end:
                spans.append((start, end))
                continue
        raise MediaError("RECORDING_EXCLUDE", f"--exclude takes a screen (S012), screens (S012-S015) or a time span (12:30-12:45): {value!r}")
    return ids, spans


def leave_out(segments, screens, output, ids, spans):
    """Drop the excluded scenes: their pictures are deleted, a screen without any scene left goes, the others keep their
    ids. A scene that only touches an excluded time span goes as a whole. Returns the screens that stay."""
    unknown = sorted(set(ids) - {screen["id"] for screen in screens})
    if unknown:
        raise MediaError("RECORDING_EXCLUDE", "No such screen in this recording: " + ", ".join(unknown[:10]))
    for row in segments:
        if row.get("screen") in ids or any(row["start"] < end and row["end"] > start for start, end in spans):
            row["excluded"] = True
            row.pop("screen", None)
            if keyframe := row.pop("keyframe", None):
                (output / keyframe["image"]).unlink()
    kept = []
    for screen in screens:
        left = [index for index in screen["segments"] if not segments[index].get("excluded")]
        if left and len(left) < len(screen["segments"]):
            rows = [segments[index] for index in left]
            screen.update(image=rows[0]["keyframe"]["image"], firstSeen=rows[0]["start"], segments=left,
                          seconds=sum(row["end"] - row["start"] for row in rows))
        if left:
            kept.append(screen)
    return kept


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path):
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def probe(path, ffprobe, timeout=120):
    """Duration and displayed size (after rotation) of the first video stream."""
    result = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                             "format=duration:stream=width,height:stream_side_data=rotation:stream_tags=rotate",
                             "-of", "json", str(path)], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise MediaError("RECORDING_UNREADABLE", f"{path.name}: {result.stderr.strip()[-400:]}")
    details = json.loads(result.stdout or "{}")
    streams = details.get("streams") or []
    if not streams:
        raise MediaError("RECORDING_NO_VIDEO", f"{path.name} has no video stream")
    stream = streams[0]
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise MediaError("RECORDING_NO_VIDEO", f"{path.name} has no picture size")
    rotation = 0
    for row in stream.get("side_data_list") or []:
        if "rotation" in row:
            rotation = int(float(row["rotation"]))
    rotation = rotation or int(float((stream.get("tags") or {}).get("rotate", 0) or 0))
    if abs(rotation) % 180 == 90:
        width, height = height, width
    try:
        duration = float(details.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        duration = None
    return dict(width=width, height=height, duration=duration)


def decoded_size(width, height, frame_width):
    w = min(frame_width, width)
    w -= w % 2
    h = max(2, round(w * height / width / 2) * 2)
    if h > MAX_SIDE:
        h = MAX_SIDE - MAX_SIDE % 2
        w = max(2, round(h * width / height / 2) * 2)
    return w, h


def samples(path, ffmpeg, fps, size, timeout):
    """RGB pictures at ``fps`` samples a second, scaled to ``size``, in order."""
    width, height = size
    frame = width * height * 3
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-an", "-sn", "-vf",
                                    f"fps={fps},scale={width}:{height}:flags=area,format=rgb24", "-f", "rawvideo",
                                    "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=errors)
        deadline = time.monotonic() + timeout
        try:
            while True:
                data = process.stdout.read(frame)
                if len(data) < frame:
                    break
                yield Image.frombytes("RGB", size, data)
                if time.monotonic() > deadline:
                    raise MediaError("RECORDING_TIMEOUT", f"{path.name} took longer than {timeout:g} s to decode")
        finally:
            if process.poll() is None:
                process.kill()
            process.stdout.close()
            code = process.wait()
        if code not in (0, -9):
            errors.seek(0)
            raise MediaError("RECORDING_DECODE_FAILED", f"{path.name}: {errors.read().decode(errors='replace')[-400:]}")


def parse_crop(text, size):
    """(left, top, right, bottom) in decoded pixels from 'l,t,r,b' as fractions (all <= 1) of the picture."""
    try:
        values = [float(v) for v in text.split(",")]
    except ValueError:
        values = []
    if len(values) != 4 or not all(0 <= v <= 1 for v in values):
        raise MediaError("RECORDING_CROP", f"--crop must be four fractions l,t,r,b between 0 and 1, or auto: {text!r}")
    width, height = size
    box = (round(values[0] * width), round(values[1] * height), round(values[2] * width), round(values[3] * height))
    if not (box[0] < box[2] and box[1] < box[3]):
        raise MediaError("RECORDING_CROP", f"--crop {text!r} is empty")
    return box


def auto_crop(pictures, tolerance):
    """Box inside the borders that are one plain colour in every picture (letterbox and pillarbox bars)."""
    width, height = pictures[0].size
    greys = [picture.convert("L") for picture in pictures]

    def plain(box):
        extrema = [g.crop(box).getextrema() for g in greys]
        return max(hi for _, hi in extrema) - min(lo for lo, _ in extrema) <= tolerance

    top = 0
    while top < height // 2 and plain((0, top, width, top + 1)):
        top += 1
    bottom = height
    while bottom > height // 2 and plain((0, bottom - 1, width, bottom)):
        bottom -= 1
    if bottom - top < 0.4 * height:
        return (0, 0, width, height)
    left = 0
    while left < width // 2 and plain((left, top, left + 1, bottom)):
        left += 1
    right = width
    while right > width // 2 and plain((right - 1, top, right, bottom)):
        right -= 1
    if (right - left) < 0.4 * width or (bottom - top) < 0.4 * height:
        return (0, 0, width, height)
    return (left, top, right, bottom)


class _Scene:
    def __init__(self, index, recording, start, anchor):
        self.index, self.recording, self.start, self.anchor = index, recording, start, anchor
        self.last = None  # (time, thumb, picture, difference to the sample before)
        self.best = None  # (stability, time, thumb, picture)
        self.count = 0

    def add(self, t, thumb, picture, before, settle):
        if self.last is not None:
            self._consider(*self.last, after=before, settle=settle)
        self.last = (t, thumb, picture, before if self.count else None)
        self.count += 1

    def _consider(self, t, thumb, picture, before, after, settle):
        sides = [d for d in (before, after) if d is not None]
        stability = 2 * sides[0] if len(sides) == 1 else sum(sides) if sides else 0.0
        if t - self.start + 1e-9 < settle:
            return
        if self.best is None or stability < self.best[0]:
            self.best = (stability, t, thumb, picture)

    def close(self, settle):
        if self.last is not None:
            self._consider(*self.last, after=None, settle=settle)
            if self.best is None:  # shorter than the settle time: keep its last sample
                t, thumb, picture, before = self.last
                self.best = (2 * before if before is not None else 0.0, t, thumb, picture)


def extract(recordings, output, *, ffmpeg, ffprobe, crop=None, exclude=None, timeout=3600, **options):
    """Write keyframes and return the keyframes document. ``exclude``: see ``parse_exclude``."""
    ids, spans = parse_exclude(exclude)
    p = dict(DEFAULTS, **{k: v for k, v in options.items() if v is not None})
    frames_dir = output / "frames"
    frames_dir.mkdir()
    started = time.monotonic()
    rows, segments, screens, offset = [], [], [], 0.0
    follow = []

    def finish(scene, end):
        """Record a closed scene; its keyframe goes to disk at once, so only small thumbs stay in memory."""
        row = dict(index=scene.index, recording=scene.recording, start=round(scene.start, 3), end=round(end, 3),
                   transition=end - scene.start + 1e-9 < p["minSegment"])
        if not row["transition"]:
            stability, t, thumb, picture = scene.best
            name = f"frames/{scene.index:05d}.png"
            picture.save(output / name, compress_level=1)
            row["keyframe"] = dict(time=round(t, 3), image=name, stability=round(stability, 3))
            code = similar.dhash(picture)
            match = None
            for screen in screens:
                distance = similar.hamming(code, screen["hash"])
                difference = similar.mean_difference(thumb, screen["thumb"]) if thumb.size == screen["thumb"].size else 255
                if distance <= p["sameHash"] and difference <= p["sameDifference"]:
                    if match is None or difference < match[0]:
                        match = (difference, screen)
            if match is None:
                screen = dict(id=f"S{len(screens) + 1:03d}", image=name, firstSeen=row["start"], seconds=0.0,
                              segments=[], hash=code, thumb=thumb)
                screens.append(screen)
            else:
                screen = match[1]
            screen["segments"].append(scene.index)
            screen["seconds"] += end - scene.start
            row["screen"] = screen["id"]
        scene.best = scene.last = None
        segments.append(row)

    for number, path in enumerate(recordings):
        info = probe(path, ffprobe)
        size = decoded_size(info["width"], info["height"], int(p["frameWidth"]))
        stream = samples(path, ffmpeg, p["sampleFps"], size, timeout)
        method, box, buffered = "none", (0, 0, *size), []
        if crop == "auto":
            method = "auto"
            limit = max(1, int(p["autoCropSeconds"] * p["sampleFps"]))
            for picture in stream:
                buffered.append(picture)
                if len(buffered) >= limit:
                    break
            if buffered:
                box = auto_crop(buffered, p["autoCropTolerance"])
        elif crop:
            method, box = "given", parse_crop(crop, size)
        cropped_size = (box[2] - box[0], box[3] - box[1])
        thumb_size = (int(p["thumbWidth"]), max(8, min(256, round(p["thumbWidth"] * cropped_size[1] / cropped_size[0]))))

        def pictures():
            while buffered:
                yield buffered.pop(0)
            yield from stream

        count, previous, scene = 0, None, None
        for count, picture in enumerate(pictures(), 1):
            t = offset + (count - 1) / p["sampleFps"]
            if box != (0, 0, *size):
                picture = picture.crop(box)
            thumb = similar.grey(picture, thumb_size)
            before = None if previous is None else similar.mean_difference(previous, thumb)
            if scene is None or before > p["cut"] or similar.mean_difference(scene.anchor, thumb) > p["drift"]:
                if scene is not None:
                    scene.close(p["settle"])
                    finish(scene, t)
                scene = _Scene(len(segments), number, t, thumb)
            scene.add(t, thumb, picture, before, p["settle"])
            previous = thumb
        duration = info["duration"] if info["duration"] else count / p["sampleFps"]
        if scene is not None:
            scene.close(p["settle"])
            finish(scene, offset + max(duration, count / p["sampleFps"]))
        if not count:
            follow.append(dict(code="RECORDING_EMPTY", message=f"{path.name} gave no pictures"))
        rows.append(dict(name=path.name, sha256=_sha256(path), bytes=path.stat().st_size, offset=round(offset, 3),
                         duration=round(duration, 3), size=list(size), crop=list(box), cropMethod=method, samples=count))
        offset += duration
    if ids or spans:
        screens = leave_out(segments, screens, output, ids, spans)
        p["exclude"] = list(exclude)
    for screen in screens:
        screen.pop("hash")
        screen.pop("thumb")
        screen["seconds"] = round(screen["seconds"], 3)
    status = "ok" if screens else "not_checked"
    if not screens:
        follow.append(dict(code="RECORDING_NO_STEADY_SCENE",
                           message="No scene stayed steady long enough to keep a keyframe; check the recording or lower minSegment"))
    return dict(contract=KEYFRAMES, greaVersion=__version__, status=status, generatedUtc=_now(), recordings=rows,
                parameters=p, segments=segments, screens=screens, followUps=follow,
                limitations=["时间是按采样率推算的名义时间，不是录屏里每帧的原始时间戳。",
                             "同一画面的判断只看画面相似，数据不同（数字、名字）的同一界面会被归为一类。",
                             "自动裁边只去掉纯色黑边，状态栏和刘海区域需要用 --crop 指定。"],
                timings=dict(totalSeconds=round(time.monotonic() - started, 2)))
