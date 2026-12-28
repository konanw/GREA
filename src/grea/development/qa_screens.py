"""Photograph every page on several screens, find what does not fit, and put the pictures next to each other.

GreaStepScreens.cs turns the emulated screen of a running Player and writes down where texts, buttons and backgrounds lie.
Here that is judged by the project's limits. A finding is a place for a person to look at, not a verdict; a page or screen
without a picture is listed as missing and never counts as fine."""

from collections import Counter, defaultdict
from fnmatch import fnmatchcase
import html
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw

from grea.contracts.qa_progression import RESULT_CONTRACT as SUITE
from grea.contracts.qa_screens import CONTRACT, DEFAULT_LIMITS, DEFAULT_SHAPES, KINDS, RESULT_CONTRACT, SETTINGS
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json
from . import qa_captures
from .side_by_side import BACK, INK, STYLE, Pen

JOURNAL, ENV = "screens.jsonl", "GREA_STEPS_SCREENS"    # GreaStepRunner.ScreensEnv
SKIPPED = " screens skipped detail="
WIDE, BASE = 500, 750       # width of one picture on a sheet; screen width the pixel limits are given for
GAP, HEAD, NOTE, MARGIN = 16, 48, 24, 8
RED, SHADE = (214, 30, 30), (20, 20, 20, 90)
MOST_NOTES = 40             # lines under a sheet; the page and the JSON hold all
TITLES = {
    "under-notch": "covered by the notch, a corner or the bar", "text-over-text": "text over text", "text-off-screen": "text beyond the screen",
    "text-out-of-frame": "text beyond its frame", "text-cut": "letters are missing", "edge-gap": "background stops before the edge",
    "edge-seam": "background breaks off near the edge", "button-covered": "button cannot be tapped", "button-small": "button is too small",
    "button-off-screen": "button beyond the screen",
}
assert tuple(TITLES) == KINDS


# ---------- settings ----------

def settings(config=None):
    """Complete the settings of a manifest or file and check what the schema cannot."""
    config = dict(config or {})
    shapes = [dict(row) for row in config.get("shapes", DEFAULT_SHAPES)]
    names = [row["id"].casefold() for row in shapes]
    if len(names) != len(set(names)):
        fail("QA_SCREENS_SETTINGS", "shapes", "Duplicate id")
    for row in shapes:
        left, top, right, bottom = row.setdefault("safe", [0, 0, 0, 0])
        if left + right >= row["width"] or top + bottom >= row["height"]:
            fail("QA_SCREENS_SETTINGS", f"shapes.{row['id']}.safe", "The insets leave no room")
    return {**config, "shapes": shapes, "settleSeconds": config.get("settleSeconds", 0.5), "pages": list(config.get("pages", ())),
            "limits": {**DEFAULT_LIMITS, **config.get("limits", {})}, "ignore": list(config.get("ignore", ()))}


def read_settings(path):
    document = load(read(safe(path)))
    if error := next(Draft202012Validator(SETTINGS).iter_errors(document), None):
        fail("QA_SCREENS_SETTINGS", ".".join(map(str, error.absolute_path)) or "$", error.message)
    return settings(document)


def check_font(font):
    try:
        return Pen(font)
    except OSError as error:
        fail("QA_SCREENS_FONT", str(font), str(error))


def prepare(cases, folder, options):
    """Tell every case which screens to show and give it the time that takes. ``cases`` are the photographing copies."""
    folder.mkdir(parents=True, exist_ok=True)
    first, place = options["shapes"][0], folder / "settings.json"
    write_json(place, dict(settleSeconds=options["settleSeconds"],
                           shapes=[{key: row[key] for key in ("id", "width", "height", "safe")} for row in options["shapes"]]))
    turn = len(options["shapes"]) * (options["settleSeconds"] + 1) + options["settleSeconds"]
    for case in cases:
        case["env"] = {**case.get("env", {}), ENV: str(place), "GREA_VIEWPORT": f"{first['width']}x{first['height']}",
                       "GREA_VIEWPORT_SAFE": ",".join(f"{value:g}" for value in first["safe"])}
        for owner in filter(None, (case, case.get("cold"))):
            scenario = json.loads(Path(owner["scenario"]).read_bytes())
            pictures = sum(bool(step.get("captureViewport")) for row in qa_captures.step_lists(scenario) for step in row["steps"])
            owner["captureSeconds"] = owner.get("captureSeconds", 0) + pictures * turn
    return cases


# ---------- rectangles: left, top, right, bottom in pixels of the picture ----------

def _size(area):
    return max(0, area[2] - area[0]) * max(0, area[3] - area[1])


def _both(one, other):
    return [max(one[0], other[0]), max(one[1], other[1]), min(one[2], other[2]), min(one[3], other[3])]


def covered(shape):
    """Whether something of the device lies over a point: the notch, a round corner or the bar at the bottom."""
    width, height, corner = shape["width"], shape["height"], shape.get("corner", 0)
    left, top, right, bottom = shape["safe"]
    holes = shape.get("cutouts")
    if holes is None:
        holes = [row for row in ([0, 0, width, top], [0, height - bottom, width, height], [0, 0, left, height],
                                 [width - right, 0, width, height]) if _size(row) > 0]

    def test(x, y):
        if any(row[0] <= x < row[2] and row[1] <= y < row[3] for row in holes):
            return True
        beside, above = corner - min(x, width - x), corner - min(y, height - y)
        return beside > 0 and above > 0 and beside ** 2 + above ** 2 > corner ** 2
    return test


def _covered_share(area, test, steps=16):
    if _size(area) <= 0:
        return 0
    wide, high = (area[2] - area[0]) / steps, (area[3] - area[1]) / steps
    return sum(test(area[0] + wide * (x + .5), area[1] + high * (y + .5)) for x in range(steps) for y in range(steps)) / steps ** 2


# ---------- the four checks ----------

def _name(row):
    return f"\"{row['text']}\"" if row.get("text") else row["node"].rsplit("/", 1)[-1]


def _texts(row, limits, scale, test):
    screen, slack = [0, 0, *row["size"]], limits["textPixels"] * scale
    texts = [text for text in row["texts"] if _size(_both(text["seen"], screen)) > 0 or _size(text["seen"]) > 0]
    for text in texts:
        letters, seen, frame = text["letters"], text["seen"], text.get("frame")
        beyond = max(-seen[0], -seen[1], seen[2] - screen[2], seen[3] - screen[3])
        if beyond > slack:
            yield "text-off-screen", text, seen, f"{_name(text)} reaches {beyond:.0f} px beyond the screen"
        elif (share := _covered_share(seen, test)) > limits["notchShare"]:
            yield "under-notch", text, seen, f"{share:.0%} of the text {_name(text)} is covered"
        if text["cut"]:
            yield "text-cut", text, seen, f"{_name(text)} does not fit into its box, so letters are left out"
        if frame and _size(frame) < .6 * _size(screen):
            # A caption that was placed beside or below its picture is no overflow, so the middle of the box has to lie in the frame.
            box, over = text["box"], []
            for low, side in ((0, "wide"), (1, "high")):
                middle = [(box[at] + box[at + 2]) / 2 for at in (0, 1)]
                # A box that sticks out on one side only was put across the border on purpose, like a badge.
                aside = (box[low] < frame[low] - slack) != (box[low + 2] > frame[low + 2] + slack)
                if not aside and all(frame[at] <= middle[at] <= frame[at + 2] for at in (0, 1)):
                    over.append((max(frame[low] - letters[low], letters[low + 2] - frame[low + 2]), side))
            if over and max(over)[0] > slack:
                yield "text-out-of-frame", text, seen, f"{_name(text)} is {max(over)[0]:.0f} px too {max(over)[1]} for {text['frameNode'].rsplit('/', 1)[-1]}"
    for index, one in enumerate(texts):
        for other in texts[index + 1:]:
            shared = _both(one["seen"], other["seen"])
            wide, high = shared[2] - shared[0], shared[3] - shared[1]
            lower = min(text["seen"][3] - text["seen"][1] for text in (one, other))
            # The same words twice, a little apart, are a shadow.
            if wide > limits["textOverlapPixels"] * scale and high > lower * limits["textOverlap"] and one["text"] != other["text"]:
                yield "text-over-text", dict(other, place=one["node"]), shared, f"{_name(one)} and {_name(other)} lie over each other"


def _buttons(row, limits, scale, test):
    screen = [0, 0, *row["size"]]
    # Buttons of the page behind an open window are out of reach on purpose, unless nothing in front of them takes a tap.
    front = [button for button in row["buttons"] if not button.get("behind")]
    if row["buttons"] and not front:
        shade = row["buttons"][0]["behind"]
        yield "button-covered", dict(node=shade), screen, f"{shade.rsplit('/', 1)[-1]} lies over every button of the page, and nothing in front of it can be tapped"
    for button in front:
        area, seen = button["area"], button["seen"]
        whole, visible = _size(area), _both(area, screen)
        if whole <= 0 or _size(seen) < .5 * whole:
            continue        # scrolled out of its list; it is judged where it can be scrolled to
        if all(area[at] <= 1 and area[at + 2] >= screen[at + 2] - 1 for at in (0, 1)):
            continue        # the whole screen, to close a window by tapping beside it
        beyond = 1 - _size(visible) / whole
        if beyond > limits["buttonOffScreen"]:
            yield "button-off-screen", button, visible if _size(visible) > 0 else area, f"{beyond:.0%} of the button {_name(button)} lies beyond the screen"
            continue
        if button["tries"] and button["hit"] / button["tries"] < limits["buttonHit"]:
            over = button.get("over")
            why = f"{over} lies over it" if over else "nothing there takes a tap"
            yield "button-covered", button, area, f"{button['hit']} of {button['tries']} taps reach the button {_name(button)}: {why}"
        if (side := min(area[2] - area[0], area[3] - area[1])) < limits["buttonPixels"] * scale - .5:
            yield "button-small", button, area, f"the button {_name(button)} is {side:.0f} px on its shorter side"
        touches = area[0] <= 1 or area[1] <= 1 or area[2] >= screen[2] - 1 or area[3] >= screen[3] - 1
        allowed = limits["notchShareAtEdge" if touches else "notchShare"]
        if (share := _covered_share(visible, test)) > allowed:
            yield "under-notch", button, area, f"{share:.0%} of the button {_name(button)} is covered"


def _turned(area, size, side):
    """An area seen from one side of the screen, as if that side were the top."""
    width, height = size
    left, top, right, bottom = area
    return {"top": [left, top, right, bottom], "bottom": [left, height - bottom, right, height - top],
            "left": [top, left, bottom, right], "right": [top, width - right, bottom, width - left]}[side]


def _length(parts):
    total = end = 0
    for low, high in sorted(parts):
        total += max(0, high - max(low, end))
        end = max(end, high)
    return total


def _layers(plates, height):
    """[(from, to, covered width)] of the strips between the edges of all plates, from the top down."""
    edges = sorted({0, height, *(value for plate in plates for value in (plate[1], plate[3]) if 0 < value < height)})
    return [(low, high, _length([(p[0], p[2]) for p in plates if p[1] <= low and p[3] >= high])) for low, high in zip(edges, edges[1:])]


def _changed(picture, one, other, color):
    """Share of a row's points whose colour differs from another row of the picture."""
    width, pixels = picture.width, picture.load()
    points = range(0, width, max(1, width // 200))
    return sum(max(abs(a - b) for a, b in zip(pixels[x, one], pixels[x, other])) > color for x in points) / len(points)


def _view(picture, side):
    """The picture with one of its sides turned to the top, matching ``_turned``."""
    turn = {"bottom": Image.Transpose.FLIP_TOP_BOTTOM, "left": Image.Transpose.TRANSPOSE, "right": Image.Transpose.ROTATE_90}.get(side)
    return picture if turn is None else picture.transpose(turn)


def _strip(depth, size, side):
    width, height = size
    return {"top": [0, 0, width, depth], "bottom": [0, height - depth, width, height],
            "left": [0, 0, depth, height], "right": [width - depth, 0, width, height]}[side]


def _edges(row, shape, limits, scale, picture):
    size = row["size"]
    plates = row["plates"]
    filled = sum(wide * (high - low) for low, high, wide in _layers([plate["area"] for plate in plates], size[1]))
    if filled < .6 * size[0] * size[1]:
        return          # no background of its own: the world is behind these windows
    for side in ("top", "bottom", "left", "right"):
        turned = [(_turned(plate["area"], size, side), plate) for plate in plates]
        across, deep = (size if side in ("top", "bottom") else size[::-1])
        view = _view(picture, side)
        free, depth = 0, None
        for low, _, wide in _layers([area for area, _ in turned], deep):
            if wide >= .98 * across:
                depth = low
                break
            free = max(free, wide)
        if depth and depth > limits["edgePixels"] * scale and free <= .5 * across and depth < deep / 2:
            at = round(depth)
            reach = [(_size(area), plate) for area, plate in turned if area[1] <= depth + 1 < area[3] and plate["page"]]
            if reach and _changed(view, max(0, at - 3), min(deep - 1, at + 3), limits["seamColor"]) > .5:
                node = max(reach, key=lambda one: one[0])[1]
                yield "edge-gap", dict(node, place=side), _strip(at, size, side), f"{node['node'].rsplit('/', 1)[-1]} leaves {at} px free at the {side}"
            continue
        inset = shape["safe"][1 if side == "top" else 3] if side in ("top", "bottom") else 0
        if side in ("top", "bottom") and (at := _seam(view, inset, scale, limits["seamColor"])) is not None:
            near = [(abs(area[edge] - at), _size(area), plate) for area, plate in turned for edge in (1, 3)
                    if abs(area[edge] - at) <= 5 * scale and area[2] - area[0] >= .95 * across]
            node = min(near, key=lambda one: one[:2])[2] if near else dict(node="", page=True)
            if node["page"]:
                name = node["node"].rsplit("/", 1)[-1] or "the picture"
                yield "edge-seam", dict(node, place=side), _strip(at, size, side), f"the colour breaks off {at} px from the {side}, at {name}"


def _seam(view, inset, scale, color):
    """Where a whole row changes colour behind the notch or the bar. A thin line that the background goes on after is none."""
    rim, beyond, rows = round(6 * scale), round(24 * scale), 3
    thin = max(rows, round(11 * scale))
    until = min(view.height - 1, round(inset) + beyond)
    for row in range(rim, until - rows):
        if all(_changed(view, one, other, color) > .95 for one, other in
               ((row, row + rows), (row, min(row + thin, until)), (max(row + rows - thin, 0), row + rows))):
            return row + rows
    return None


def _like(name):
    """The name without what tells the rows of a list apart, so that a defect of the row is one finding and not forty."""
    return re.sub(r"\d+", "#", name.replace("(Clone)", ""))


def examine(row, shape, limits, picture):
    """[{kind, node, place, detail, nodes, areas}] of one page on one screen. The rows of a list are one finding."""
    limits, scale, test = {**limits, **shape.get("limits", {})}, row["size"][0] / BASE, covered(shape)
    buttons = [*_buttons(row, limits, scale, test)]
    # A button that is out of place takes its words with it; naming it once is enough.
    placed = {(kind.replace("button-", "text-"), node["node"]) for kind, node, _, _ in buttons}
    texts = [one for one in _texts(row, limits, scale, test) if not any(kind == one[0] and one[1]["node"].startswith(node + "/") for kind, node in placed)]
    unique = {}
    for kind, node, area, detail in [*texts, *buttons, *_edges(row, shape, limits, scale, picture)]:
        place = node.get("place", "")     # the side of the screen, or the other text
        one = unique.setdefault((kind, _like(node["node"]), _like(place)), dict(kind=kind, node=node["node"], place=place, detail=detail, nodes=[], areas=[]))
        one["nodes"].append(node["node"])
        one["areas"].append([round(value) for value in area])
    return sorted(unique.values(), key=lambda one: KINDS.index(one["kind"]))


# ---------- what was photographed ----------

def _journal(path):
    rows = []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
        except ValueError:
            if number == len(lines):
                break       # cut off by a crash
            fail("QA_SCREENS_JOURNAL", f"{path}:{number}", "Unreadable line")
        if not isinstance(row, dict) or row.get("contract") != CONTRACT:
            fail("QA_SCREENS_JOURNAL", f"{path}:{number}", f"Expected {CONTRACT}")
        rows.append(row)
    return rows


def _skipped(log):
    if not log.is_file():
        return None
    with log.open(encoding="utf-8", errors="replace") as stream:
        return next((line.partition(SKIPPED)[2].strip() for line in stream if line.startswith("GREA-STEPS") and SKIPPED in line), None)


def gather(place):
    """({page key: {title, page, label, case, why}}, {(page key, screen): row}) of a suite folder or one journal."""
    place = safe(place)
    pages, rows = {}, {}

    def take(journal, case, phase):
        for row in _journal(journal) if journal.is_file() else ():
            key = (case, phase, row["scenario"], row["step"])
            pages.setdefault(key, dict(page=row["page"], label=row.get("label") or "", case=case, why=None))
            rows[key, row["screen"]] = row
    results = place / "results.json" if place.is_dir() else place
    if place.is_dir() and not results.is_file():
        results = place / JOURNAL
    if results.name == JOURNAL or results.suffix == ".jsonl":
        if not results.is_file():
            fail("QA_SCREENS_INPUT", str(place), f"Expected results.json of a suite or a {JOURNAL}")
        take(results, "", "main")
        return pages, rows
    document = load(read(results))
    if not isinstance(document, dict) or document.get("contract") != SUITE:
        fail("QA_SCREENS_INPUT", str(results), "Expected results.json of qa progression-suite")
    for row, phase, run, scenario in qa_captures.scenes(document["cases"], results.parent):
        try:
            parts = qa_captures.step_lists(json.loads(Path(scenario or "").read_bytes()))
        except (OSError, ValueError):
            parts = []
        why = _skipped(run / "player.log") or (None if row["status"] == "passed" else f"the case ended as {row['status']} before it")
        for part in parts:
            for index, step in enumerate(part["steps"]):
                if step.get("captureViewport"):
                    pages[row["id"], phase, str(part.get("id")), index] = dict(
                        page=step.get("observe") or step["root"], label=step.get("label") or "", case=row["id"], why=why)
        take(run / JOURNAL, row["id"], phase)
    for row in document["cases"]:
        if not row.get("runDir") and row["status"] != "passed":
            pages[row["id"], "main", "", 0] = dict(page=f"(all pages of {row['id']})", label="", case=row["id"], why=row.get("diagnostic") or "the case never ran")
    return pages, rows


def merge(found, screen, one):
    """Add a finding, or the screen to the same finding on another one; returns its number, which is the same on all pictures."""
    key = one["kind"], _like(one["node"]), _like(one["place"])
    row = next((row for row in found if (row["kind"], _like(row["node"]), _like(row["place"])) == key), None)
    if row is None:
        row = dict(number=len(found) + 1, kind=one["kind"], node=one["node"], place=one["place"], detail=one["detail"], alike=0, screens={})
        found.append(row)
    row["screens"][screen] = {key: one[key] for key in ("detail", "nodes", "areas")}
    row["alike"] = max(row["alike"], len(one["nodes"]) - 1)
    return row["number"]


def _said(one):
    return one["detail"] + (f" (and {one['alike']} more like it)" if one["alike"] else "")


def _ignored(entry, page, screen, one):
    given = dict(kind=one["kind"], page=page, screen=screen, node=one["node"])
    return all(fnmatchcase(given[key], entry[key]) for key in given if key in entry)


def _wanted(one, page, screen, entries, ignored):
    """The finding without the nodes that are left out on purpose, or None when nothing remains."""
    kept = []
    for node, area in zip(one["nodes"], one["areas"]):
        if entry := next((entry for entry in entries if _ignored(entry, page, screen, dict(one, node=node))), None):
            ignored[entry["reason"]] += 1
        else:
            kept.append((node, area))
    return dict(one, node=kept[0][0], nodes=[node for node, _ in kept], areas=[area for _, area in kept]) if kept else None


# ---------- sheets ----------

def _written(pen, words, instead):
    """What stands on a sheet: without a font of the caller only ASCII can be drawn. The page shows every name."""
    return words if words and (pen.any or words.isascii()) else instead


def _tile(picture, shape, notes):
    """One picture at sheet width, with what the device covers darkened and every finding framed and numbered."""
    scale = WIDE / picture.width
    tile = picture.resize((WIDE, max(1, round(picture.height * scale))), Image.LANCZOS).convert("RGBA")
    test = covered(shape)
    cells = 4
    shade = Image.new("L", ((tile.width + cells - 1) // cells, (tile.height + cells - 1) // cells))
    shade.putdata([SHADE[3] if test((x + .5) * cells / scale, (y + .5) * cells / scale) else 0 for y in range(shade.height) for x in range(shade.width)])
    if shade.getbbox():
        over = Image.new("RGBA", tile.size, SHADE[:3] + (0,))
        over.putalpha(shade.resize((shade.width * cells, shade.height * cells), Image.NEAREST).crop((0, 0, *tile.size)))
        tile = Image.alpha_composite(tile, over)
    tile = tile.convert("RGB")
    draw, pen = ImageDraw.Draw(tile), Pen(None)
    for number, area in ((number, area) for number, one in notes for area in one["areas"]):
        left, top, right, bottom = (round(value * scale) for value in area)
        left, top = min(max(left - 2, 0), tile.width - 12), min(max(top - 2, 0), tile.height - 12)
        right, bottom = min(max(right + 2, left + 10), tile.width - 1), min(max(bottom + 2, top + 10), tile.height - 1)
        draw.rectangle((left, top, right, bottom), outline=RED, width=3)
        wide = 12 + 10 * len(str(number))
        x, y = min(left, tile.width - wide), top - 20 if top >= 20 else min(bottom + 1, tile.height - 20)
        draw.rectangle((x, y, x + wide, y + 20), fill=RED)
        draw.text((x + 6, y), str(number), font=pen.small, fill="white")
    return tile


def _sheet(title, tiles, notes, pen):
    """The screens of one page in a row. A screen without a picture keeps its place, so nobody takes it for seen."""
    shown = notes[:MOST_NOTES]
    high = max([tile.height for _, tile, _ in tiles if tile] or [200])
    lines = [f"{one['number']}  {', '.join(one['screens'])}: {_said(one)}" for one in shown]
    if len(notes) > len(shown):
        lines.append(f"... and {len(notes) - len(shown)} more")
    sheet = Image.new("RGB", ((WIDE + GAP) * len(tiles) - GAP, HEAD * 2 + high + NOTE * len(lines) + MARGIN), BACK)
    draw = ImageDraw.Draw(sheet)
    pen.write(draw, (6, 10), title)
    for index, (name, tile, dark) in enumerate(tiles):
        left = index * (WIDE + GAP)
        pen.write(draw, (left + 6, HEAD + 10), name)
        if dark:
            pen.write(draw, (left + 250, HEAD + 16), "dark: covered by the device", small=True)
        if tile:
            sheet.paste(tile, (left, HEAD * 2))
        else:
            draw.rectangle((left, HEAD * 2, left + WIDE - 1, HEAD * 2 + high - 1), outline=INK)
            pen.write(draw, (left + 12, HEAD * 2 + 12), "not photographed", small=True)
    for index, line in enumerate(lines):
        words = line if pen.any or line.isascii() else line.encode("ascii", "replace").decode()
        draw.text((6, HEAD * 2 + high + 4 + index * NOTE), words, font=pen.small, fill=RED)
    return sheet


def _page(result, pages):
    escape = html.escape
    counts = result["counts"]
    body = [f"<!doctype html><meta charset=utf-8><title>Pages on several screens</title><style>{STYLE}</style>",
            f"<p>{counts['pages']} pages, {counts['pictures']} pictures, {counts['findings']} places to look at, {counts['missing']} pictures missing. "
            "A place to look at was found by measuring; whether it is a defect is for a person to say. "
            "The darkened parts are what the device covers, not the game.</p>"]
    if result["missing"]:
        body.append("<section><h2>Not photographed</h2><ul>")
        body += [f"<li class=x>{escape(row['page'])} {escape(row['case'])}, {escape(', '.join(row['screens']))}: {escape(row['why'])}</li>" for row in result["missing"]]
        body.append("</ul></section>")
    for page in pages:
        body.append(f"<section><h2>{escape(page['title'])}</h2><p>{escape(page['case'])}</p>")
        body += [f"<p class=x>{one['number']} · {escape(', '.join(one['screens']))} · {escape(TITLES[one['kind']])}: {escape(_said(one))} "
                 f"<small>{escape(one['node'])}</small></p>" for one in page["findings"]]
        body.append(f"<img loading=lazy src=\"{escape(page['sheet'])}\"></section>" if page["sheet"] else "</section>")
    return "\n".join(body) + "\n"


def report(inputs, output, config=None, *, font=None, extra=()):
    """Judge the pictures of one or more runs and write sheets, index.html, findings.md and screens.json.

    Several runs are put together, for a game that takes its screen only at the start: one run for every screen.
    ``config`` comes from ``settings`` or ``read_settings``."""
    options = config or settings()
    pen = check_font(font)
    pages, rows = {}, {}
    for place in inputs:
        more, taken = gather(place)
        for key, page in more.items():
            if key not in pages or pages[key]["why"]:
                pages[key] = page
        rows.update({key: row for key, row in taken.items() if row.get("picture") or key not in rows})
    out = new_output(output, [Path(place) for place in inputs if not Path(output).absolute().is_relative_to(Path(place).absolute())])
    shapes = {row["id"]: row for row in options["shapes"]}
    shown, missing, ignored, listed = [], [], Counter(), Counter(page["page"] for page in pages.values())
    for number, (key, page) in enumerate(sorted(pages.items(), key=lambda one: (one[1]["page"], str(one[0]))), 1):
        title = page["page"] + (f" · {page['label']}" if page["label"] not in ("", page["page"], f"capture {page['page']}") else "")
        tiles, found, absent = [], [], defaultdict(list)
        for ident, shape in shapes.items():
            row, name = rows.get((key, ident)), _written(pen, shape.get("title"), ident)
            picture, why = None, page["why"] or "the step was not reached"
            if row is not None:
                why = row.get("problem")
                if why is None and row["size"] != [shape["width"], shape["height"]]:
                    why = f"it was taken at {row['size'][0]}x{row['size'][1]}"
                if why is None:
                    try:
                        with Image.open(row["picture"]) as source:
                            picture = source.convert("RGB")
                        if list(picture.size) != row["size"]:
                            picture, why = None, "the picture has another size than the screen"
                    except OSError as error:
                        why = f"the picture cannot be read: {error}"
            if picture is None:
                absent[why].append(ident)
                tiles.append((name, None, False))
                continue
            notes = []
            for one in examine(row, shape, options["limits"], picture):
                one = _wanted(one, page["page"], ident, options["ignore"], ignored)
                if one is None:
                    continue
                notes.append((merge(found, ident, one), one))
            tiles.append((name, _tile(picture, shape, notes), any(shape['safe']) or bool(shape.get('corner') or shape.get('cutouts'))))
        missing += [dict(page=page["page"], case=page["case"], screens=names, why=why) for why, names in absent.items()]
        sheet = None
        if any(tile for _, tile, _ in tiles):
            sheet = f"{number:03d}.jpg"
            _sheet(_written(pen, title, f"page {number:03d}"), tiles, found, pen).save(out / sheet, quality=88)
        shown.append(dict(title=title, page=page["page"], case=page["case"], sheet=sheet, findings=found,
                          pictures={ident: rows[key, ident]["picture"] for ident, (_, tile, _) in zip(shapes, tiles) if tile}))
    every = list(shapes)
    missing += [dict(page=row["window"], case=", ".join(row["cases"][:3]), screens=every, why=row["detail"]) for row in extra if not listed[row["window"]]]
    named = {row["page"] for row in missing}
    missing += [dict(page=name, case="", screens=every, why="no step photographs it") for name in options["pages"] if not listed[name] and name not in named]
    findings = [one for page in shown for one in page["findings"]]
    counts = dict(pages=len(shown), pictures=sum(len(page["pictures"]) for page in shown), findings=len(findings),
                  missing=sum(len(row["screens"]) for row in missing), kinds=dict(Counter(one["kind"] for one in findings)))
    status = "partial" if missing else "not_checked" if not shown else "review" if findings else "ok"
    result = dict(contract=RESULT_CONTRACT, status=status, counts=counts, missing=missing,
                  ignored=[dict(reason=reason, findings=count) for reason, count in ignored.items()],
                  shapes=options["shapes"], limits=options["limits"], pages=shown,
                  notChecked=["pictures of the game world and sprites outside a canvas", "texts that are part of a picture",
                              "whether a figure or picture is covered in an ugly place"])
    write_json(out / "screens.json", result)
    lines = ["# Places to look at", "", f"{status}: {counts['pages']} pages, {counts['pictures']} pictures, {counts['findings']} places, {counts['missing']} pictures missing.", ""]
    for page in (page for page in shown if page["findings"]):
        lines += [f"## {page['title']}", "", f"[{page['sheet']}]({page['sheet']}) `{page['case']}`", "",
                  *(f"{one['number']}. {', '.join(one['screens'])}, {TITLES[one['kind']]}: {_said(one)} (`{one['node'] or '—'}`)" for one in page["findings"]), ""]
    if missing:
        lines += ["## Not photographed", "", *(f"- {row['page']} `{row['case']}` on {', '.join(row['screens'])}: {row['why']}" for row in missing), ""]
    if ignored:
        lines += ["## Left out on purpose", "", *(f"- {reason}: {count}" for reason, count in ignored.items()), ""]
    (out / "findings.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    (out / "index.html").write_text(_page(result, shown), encoding="utf-8", newline="\n")
    return dict(status=status, **counts, notPhotographed=missing[:50], page=str(out / "index.html"), findingsFile=str(out / "findings.md"),
                report=str(out / "screens.json"))
