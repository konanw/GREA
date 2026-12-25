"""Views of a scene that were measured in a running game: what the Player is told, and what it wrote down.

GreaSceneMeter.cs counts, photographs and draws a map of see-through layers. Here the map becomes a picture anyone can read:
the more layers lie over a point, the redder it is."""
from collections import Counter
import json
from pathlib import Path

from PIL import Image

from grea.contracts.qa_progression import RESULT_CONTRACT as SUITE
from grea.contracts.scene_budget import MEASURED
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, sha, write_json

VARIABLE, FOLDER, JOURNAL, MARK = "GREA_STEPS_SCENE", "scene", "views.jsonl", "GREA-SCENE "
PEAK = .05          # share of the screen that lies above the peak
SECONDS = 3         # for writing the pictures of one view
# Layers from which a colour begins: nothing stays grey, one or two are pale, many are deep red.
COLOURS = ((0, (150, 150, 150), 0), (1, (255, 224, 130), .45), (3, (255, 160, 60), .65), (5, (240, 80, 40), .8), (9, (190, 0, 20), .92))


def settings(budget, solid=()):
    """What the Player needs to know of a budget."""
    keys = ("id", "at", "scene", "after", "camera", "position", "rotation", "fieldOfView")
    if not budget["views"] and not budget["idle"]:
        fail("SCENE_BUDGET", "views", "The budget names no view and no idle time to measure")
    return dict(settleSeconds=budget["settleSeconds"], samples=budget["samples"], solid=list(solid), views=[{key: row[key] for key in keys if key in row} for row in budget["views"]],
                **(dict(idle=budget["idle"]) if budget["idle"] else {}))


def _labels(path):
    """Labels of the steps of a scenario that photograph the game."""
    scenario = json.loads(Path(path).read_bytes())
    return {step.get("label") for part in (scenario, *(scenario.get("cases") or ())) for step in part.get("steps") or () if step.get("captureViewport")}


def prepare(cases, folder, options):
    """Tell every case what to measure and give it the time that takes. A view at a step that no case has is refused before a Player starts."""
    labels = set().union(*(_labels(owner["scenario"]) for case in cases for owner in (case, case.get("cold")) if owner))
    for row in (*options["views"], options.get("idle", {})):
        if row.get("at") and row["at"] not in labels:
            fail("SCENE_BUDGET", f"views.{row.get('id', 'idle')}.at", f"No selected scenario has a step \"{row['at']}\" with captureViewport")
    folder.mkdir(parents=True, exist_ok=True)
    place, idle = folder / "settings.json", options.get("idle", {})
    write_json(place, options)
    turn = options["settleSeconds"] + options["samples"] / 10 + SECONDS
    rest = idle.get("after", 10) + idle.get("seconds", 10) if idle else 0
    copies = []
    for case in cases:
        case = {**case, "env": {**case.get("env", {}), VARIABLE: str(place)}, "captureSeconds": case.get("captureSeconds", 0) + turn * len(options["views"]) + rest}
        copies.append(case)
    return copies


# ---------- reading ----------

def _lines(path):
    """Results in a views.jsonl, or in the log of a device, where each begins with a mark."""
    rows, broken = [], 0
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            at = line.find(MARK)
            text = line[at + len(MARK):].strip() if at >= 0 else line.strip() if line.startswith("{") else ""
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                broken += 1     # a device can cut a long line
                continue
            if isinstance(row, dict) and row.get("contract") == MEASURED and not row.get("finished"):
                rows.append(dict(row, folder=str(path.parent)))
    return rows, broken


def _suite(path):
    """[(case, its journal)] of a suite's results."""
    document = load(read(path, 256 * 1024 ** 2))
    if not isinstance(document, dict) or document.get("contract") != SUITE:
        fail("SCENE_MEASURED", str(path), "Expected the results of a progression suite")
    return [(row["id"], path.parent / row["runDir"] / FOLDER / JOURNAL) for row in document["cases"] if row.get("runDir")]


def collect(source):
    """(measured rows, lines that cannot be read) of a suite, a folder with views.jsonl, such a file, or a log."""
    path = Path(source).resolve()
    if path.is_dir() and (path / "results.json").is_file():
        path = path / "results.json"
    if path.is_dir():
        path = path / JOURNAL
    if path.name == "results.json":
        found, broken = [], 0
        for case, journal in _suite(path):
            if journal.is_file():
                rows, more = _lines(journal)
                found, broken = found + [dict(row, case=case) for row in rows], broken + more
        return found, broken
    if not path.is_file():
        fail("SCENE_MEASURED", str(source), "Expected the output of qa progression-suite --scene-budget, a views.jsonl or a log with GREA-SCENE lines")
    return _lines(path)


# ---------- the map of layers ----------

def layers(path):
    """(layers on average, layers that a twentieth of the screen exceeds, share of the screen with more than four)."""
    with Image.open(path) as image:
        counts = image.convert("L").histogram()
    whole, above, peak = sum(counts), 0, 0
    for value in range(255, 0, -1):
        above += counts[value]
        if above > whole * PEAK:
            peak = value
            break
    return round(sum(value * count for value, count in enumerate(counts)) / whole, 2), peak, round(sum(counts[5:]) / whole, 3)


def heat(picture, map_, target):
    """The view in grey with its see-through layers over it, the redder the more."""
    with Image.open(map_) as image:
        counts = image.convert("L")
    if picture:
        with Image.open(picture) as image:
            ground = image.convert("L").convert("RGB")
    else:
        ground = Image.new("RGB", (counts.width * 2, counts.height * 2), (150, 150, 150))
    counts = counts.resize(ground.size, Image.NEAREST)
    shade = [max((row for row in COLOURS if row[0] <= value), key=lambda row: row[0]) for value in range(256)]
    colour = Image.merge("RGB", [counts.point([row[1][channel] for row in shade]) for channel in range(3)])
    Image.composite(colour, ground, counts.point([round(row[2] * 255) for row in shade])).save(target, quality=88)


def views(rows, out):
    """Every view once, the last one measured, with its pictures copied into the report. ``out`` may be None."""
    found = {(row["view"], row.get("case")): row for row in rows if "view" in row}
    often = Counter(view for view, _ in found)
    done = []
    for row in found.values():
        # A view that several cases measured is told apart by the case.
        row = dict(row, name=f"{row['case']}/{row['view']}" if often[row["view"]] > 1 else row["view"])
        if "problem" in row:
            done.append(row)
            continue
        folder, name = Path(row["folder"]), row["name"].replace("/", "-")
        picture = folder / row["picture"] if row.get("picture") else None
        picture = picture if picture and picture.is_file() else None
        if row.get("layers") and (folder / row["layers"]).is_file():
            row["layersMean"], row["layersPeak"], row["layersShare"] = layers(folder / row["layers"])
            if out:
                heat(picture, folder / row["layers"], out / f"{name}-layers.jpg")
                row["heat"] = f"{name}-layers.jpg"
        if picture and out:
            with Image.open(picture) as image:
                image.convert("RGB").save(out / f"{name}.jpg", quality=88)
            row["shown"] = f"{name}.jpg"
        done.append(row)
    return done


def performance(row, settings):
    """The times of one view as a run for ``grea qa performance-compare``; None when nothing was timed."""
    times, device = row["ms"]["draw"] or row["ms"]["processor"], row["device"]
    if not times or len(times) < 2:
        return None
    text = lambda value: sha(encoded(value))
    counter = lambda value, unit: dict(supported=value is not None, value=value, unit=unit)
    identity = dict(workload_sha256=text([row["view"], row["camera"]]), device=f"{device['model']}, {device['graphics']}", platform=device["platform"], viewport="{}x{}".format(*row["size"]),
                    quality=device["quality"], seed="none", input_sha256=text(settings), measurement="camera.Render of every camera" if row["ms"]["draw"] else "main thread of a frame")
    return dict(schema_version=1, candidate_sha256=text(device["build"]), identity=identity,
                samples=[dict(frame=index, phase="steady", focused=True, valid=True, frame_ms=value) for index, value in enumerate(times)],
                counters={name: counter(value[1] if value else None, "count") for name, value in row["counters"].items()})


def same(one, two):
    """Which counts differ between two runs: [(view, name, first, second)]. Times are left out; they always do."""
    # Particles are never twice in the same place, so their faces are taken out.
    rows = lambda source: [dict(row, counters={**row["counters"], "triangles": [value - row["seen"]["particles"] for value in row["counters"]["triangles"]]}
                                if row["counters"].get("triangles") else row["counters"]) for row in source if "counters" in row]
    one, two = rows(one), rows(two)
    first, second = ({(row["view"], row.get("case")): row for row in rows if "view" in row and "problem" not in row} for rows in (one, two))
    different = []
    for key in sorted(first.keys() & second.keys(), key=str):
        a, b = first[key], second[key]
        for name in a["counters"]:
            if a["counters"][name] != b["counters"][name]:
                different.append((key[0], name, a["counters"][name], b["counters"][name]))
        for name in ("materials", "textureBytes", "meshBytes"):
            if a[name] != b[name]:
                different.append((key[0], name, a[name], b[name]))
    return different

