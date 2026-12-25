"""Put a reference and our own picture or recording of the same moment next to each other, for a person to look at.

Pictures stand left and right at one width. Recordings are cut from the second in which the same event begins on each
side, so equal columns are equal times: a strip shows the pace, a short video shows the movement. Nothing is judged."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import os
from pathlib import Path
import subprocess
import tempfile

from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw, ImageFont, ImageOps

from grea.contracts.side_by_side import CONTRACT, PLAN
from grea.host.provider_tools import executable_or_install
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

VIDEOS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
SECONDS, FRAMES = 2, 8
GAP, HEAD, FOOT = 24, 52, 28
STRIP = 1920  # width a strip aims at
BACK, INK = (244, 244, 244), (30, 30, 30)
WORKERS = 4
STYLE = ("body{font:15px sans-serif;margin:24px;background:#f4f4f4;color:#222}section{background:#fff;padding:12px 16px;margin:0 0 20px}"
         "h2{font-size:17px;margin:0 0 4px}p{margin:0 0 8px;color:#555}img,video{max-width:100%;display:block;margin-top:8px}.x{color:#b00}")


class Unusable(Exception):
    """One pair cannot be shown; the others still are."""


def _digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            value.update(block)
    return value.hexdigest()


def _cut(picture, crop):
    if not crop:
        return picture
    left, top, right, bottom = crop
    if not (left < right <= picture.width and top < bottom <= picture.height):
        raise Unusable(f"The crop does not fit into {picture.width}x{picture.height} pixels")
    return picture.crop(crop)


def _fit(picture, width):
    return picture.resize((width, max(1, round(picture.height * width / picture.width))), Image.LANCZOS)


def _still(path, side):
    try:
        with Image.open(path) as source:
            return _cut(ImageOps.exif_transpose(source).convert("RGB"), side.get("crop"))
    except (OSError, Image.DecompressionBombError) as error:
        raise Unusable(f"The picture cannot be read: {error}") from error


def _ffmpeg(arguments):
    try:
        return subprocess.run([executable_or_install("ffmpeg"), "-nostdin", "-v", "error", *arguments], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as error:
        raise Unusable("ffmpeg needed more than 300 seconds") from error


def _moments(path, side, times, folder):
    """The first frame at or after each moment. Every one seeks for itself, so a long recording is not decoded."""
    found = []
    for index, time in enumerate(times):
        target = folder / f"{index}.png"
        done = _ffmpeg(["-ss", f"{side.get('at', 0) + time:.3f}", "-i", str(path), "-frames:v", "1", str(target)])
        if not target.is_file():
            said = done.stderr.strip().splitlines()
            raise Unusable(said[-1][:300] if said else f"The recording has no picture {side.get('at', 0) + time:.2f} seconds after its start")
        found.append(_still(target, side))
    return found


class Pen:
    """Text on the pictures. The built-in font has no Chinese, so names and titles need a font of the caller."""

    def __init__(self, font):
        self.any = font is not None
        self.big, self.small = (ImageFont.truetype(str(font), size) if font else ImageFont.load_default(size=size) for size in (26, 17))

    def write(self, draw, place, words, small=False):
        if self.any or words.isascii():
            draw.text(place, words, font=self.small if small else self.big, fill=INK)


def _beside(sides, names, width, pen):
    sides = [_fit(one, width) for one in sides]
    sheet = Image.new("RGB", (width * 2 + GAP, HEAD + max(one.height for one in sides)), BACK)
    draw = ImageDraw.Draw(sheet)
    for index, (one, name) in enumerate(zip(sides, names)):
        pen.write(draw, (index * (width + GAP) + 6, 10), name)
        sheet.paste(one, (index * (width + GAP), HEAD))
    return sheet


def _strip(rows, times, names, width, pen):
    """Reference above, ours below; one column is one moment."""
    tile = max(120, min(width, STRIP // len(times)))
    rows = [[_fit(one, tile) for one in row] for row in rows]
    heights = [max(one.height for one in row) for row in rows]
    sheet = Image.new("RGB", ((tile + 4) * len(times) - 4, sum(heights) + HEAD * 2 + FOOT), BACK)
    draw, top = ImageDraw.Draw(sheet), 0
    for row, height, name in zip(rows, heights, names):
        pen.write(draw, (6, top + 10), name)
        for index, one in enumerate(row):
            sheet.paste(one, (index * (tile + 4), top + HEAD))
        top += HEAD + height
    for index, time in enumerate(times):
        pen.write(draw, (index * (tile + 4) + 6, top + 4), f"{time:.2f}s", small=True)
    return sheet


def _video(paths, pair, sizes, width, target):
    """Both recordings playing together from the same event. None when this ffmpeg cannot encode H.264."""
    seconds, graph, inputs = pair.get("seconds", SECONDS), [], []
    high = max(-(-height * width // wide) for wide, height in sizes)
    high += high % 2
    for index, (path, name) in enumerate(zip(paths, ("reference", "candidate"))):
        side = pair[name]
        inputs += ["-ss", f"{side.get('at', 0):.3f}", "-t", f"{seconds:.3f}", "-i", str(path)]
        crop = f"crop={side['crop'][2] - side['crop'][0]}:{side['crop'][3] - side['crop'][1]}:{side['crop'][0]}:{side['crop'][1]}," if side.get("crop") else ""
        graph.append(f"[{index}:v:0]{crop}scale={width}:-2,fps=30,setsar=1,pad={width}:{high}:0:0[v{index}]")
    done = _ffmpeg([*inputs, "-filter_complex", ";".join([*graph, "[v0][v1]hstack=shortest=1[out]"]), "-map", "[out]", "-an",
                    "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(target)])
    if done.returncode == 0 and target.is_file():
        return target.name
    target.unlink(missing_ok=True)
    return None


def _pair(pair, folder, out, options):
    width, pen, names, digests = options
    paths = [folder / pair[name]["file"] for name in ("reference", "candidate")]
    row = {key: pair[key] for key in ("id", "title", "note") if key in pair}
    try:
        for path, name in zip(paths, names):
            if not path.is_file():
                raise Unusable(f"{name}: there is no file {path}")
        moving = [path.suffix.lower() in VIDEOS for path in paths]
        if moving[0] != moving[1]:
            raise Unusable("One side is a picture and the other a recording")
        for path, name in zip(paths, ("reference", "candidate")):
            row[name] = dict(pair[name], file=str(path), sha256=digests[path])
        if moving[0]:
            count = pair.get("frames", FRAMES)
            times = [index * pair.get("seconds", SECONDS) / count for index in range(count)]
            with tempfile.TemporaryDirectory(prefix="grea-side-by-side-") as spare:
                rows = []
                for index, name in enumerate(("reference", "candidate")):
                    place = Path(spare) / str(index)
                    place.mkdir()
                    try:
                        rows.append(_moments(paths[index], pair[name], times, place))
                    except Unusable as error:
                        raise Unusable(f"{names[index]}: {error}") from error
            sheet, row["times"] = _strip(rows, times, names, width, pen), [round(time, 3) for time in times]
            row["video"] = _video(paths, pair, [side[0].size for side in rows], width - width % 2, out / f"{pair['id']}.mp4")
        else:
            sides = [_still(path, pair[name]) for path, name in zip(paths, ("reference", "candidate"))]
            row["sizes"] = [list(one.size) for one in sides]
            sheet = _beside(sides, names, width, pen)
        row["picture"] = f"{pair['id']}.jpg"
        sheet.save(out / row["picture"], quality=88)
    except Unusable as error:
        row["problem"] = str(error)
    return row


def _page(rows, names):
    body = [f"<!doctype html><meta charset=utf-8><title>{html.escape(' / '.join(names))}</title><style>{STYLE}</style>"]
    for row in rows:
        body.append(f"<section><h2>{html.escape(row['title'])}</h2><p>{html.escape(row.get('note', ''))}</p>")
        if "problem" in row:
            body.append(f"<p class=x>{html.escape(row['problem'])}</p>")
        else:
            body.append(f"<p>{html.escape(names[0])} / {html.escape(names[1])}</p><img loading=lazy src=\"{row['picture']}\">")
            if row.get("video"):
                body.append(f"<video controls loop muted preload=metadata src=\"{row['video']}\"></video>")
        body.append("</section>")
    return "\n".join(body) + "\n"


def read_plan(path):
    path = safe(path)
    document = load(read(path))
    if error := next(Draft202012Validator(PLAN).iter_errors(document), None):
        fail("SIDE_BY_SIDE_PLAN", ".".join(map(str, error.absolute_path)) or "$", error.message)
    names = [pair["id"].casefold() for pair in document["pairs"]]
    if len(names) != len(set(names)):
        fail("SIDE_BY_SIDE_PLAN", "pairs", "Duplicate id")
    return document, path.parent


def compare(document, folder, output, *, width=540, font=None):
    """Write one sheet for every pair, a page with all of them, and side-by-side.json with sources and times."""
    folder, names = Path(folder), document.get("names", ["Reference", "Candidate"])
    if not 200 <= width <= 2000:
        fail("SIDE_BY_SIDE_WIDTH", str(width), "Expected 200 to 2000 pixels")
    try:
        pen = Pen(font)
    except OSError as error:
        fail("SIDE_BY_SIDE_FONT", str(font), str(error))
    out = new_output(output)
    sources = sorted({folder / pair[name]["file"] for pair in document["pairs"] for name in ("reference", "candidate")})
    with ThreadPoolExecutor(min(WORKERS, os.cpu_count() or 1)) as pool:
        present = [path for path in sources if path.is_file()]
        digests = dict(zip(present, pool.map(_digest, present)))  # one long recording usually serves many pairs
        rows = list(pool.map(lambda pair: _pair(pair, folder, out, (width, pen, names, digests)), document["pairs"]))
    (out / "index.html").write_text(_page(rows, names), encoding="utf-8", newline="\n")
    missing = [dict(id=row["id"], title=row["title"], problem=row["problem"]) for row in rows if "problem" in row]
    silent = [row["id"] for row in rows if "times" in row and not row["video"]]
    write_json(out / "side-by-side.json", dict(contract=CONTRACT, names=names, pairs=rows))
    result = dict(status="partial" if missing else "ok", shown=len(rows) - len(missing), notShown=missing, page=str(out / "index.html"),
                  report=str(out / "side-by-side.json"), pictures=[row["picture"] for row in rows if "picture" in row],
                  videos=[row["video"] for row in rows if row.get("video")])
    if silent:
        result["withoutVideo"] = dict(pairs=silent, reason="This ffmpeg could not write H.264; the strips are complete")
    return result


def single(reference, candidate, options):
    """The plan of one pair given on the command line."""
    sides = {}
    for name, path in (("reference", reference), ("candidate", candidate)):
        sides[name] = dict(file=str(Path(path).absolute()))
        for key in ("at", "crop"):
            if options.get(f"{name}_{key}") is not None:
                sides[name][key] = options[f"{name}_{key}"]
    pair = dict(id="pair", title=f"{Path(reference).name} / {Path(candidate).name}", **sides)
    pair.update({key: options[key] for key in ("seconds", "frames") if options.get(key) is not None})
    document = dict(contract=CONTRACT, pairs=[pair])
    if error := next(Draft202012Validator(PLAN).iter_errors(document), None):
        fail("SIDE_BY_SIDE_INPUT", ".".join(list(map(str, error.absolute_path))[2:]) or "$", error.message)
    return document
