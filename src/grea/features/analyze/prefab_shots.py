"""Render the chosen main windows of a converted project to transparent pictures, offscreen, in a copy of the project.

The project is never written: it is cloned into the output directory first (an APFS clone on macOS takes seconds and
no space, Library included, so nothing is imported again), the renderer script goes into the copy, and Unity runs in
batch mode without a window, so the user's desktop and focus are untouched. Each Prefab is placed under a Screen Space
- Camera canvas with the project's reference resolution and rendered to a portrait picture (750 x 1334 by default)
whose transparent pixels are outside the interface. A Prefab that fails is recorded and the batch goes on.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from grea import __version__
from grea.contracts.analysis_captures import SHOTS
from grea.kernel.unity_version import require_project

SCRIPT = Path(__file__).with_name("targets") / "GreaAnalyzePrefabShots.cs"
TARGET = Path("Assets/GreaAnalyze/Editor/GreaAnalyzePrefabShots.cs")


class ShotError(Exception):
    def __init__(self, code, where, message, details=None):
        super().__init__(message)
        self.code, self.where, self.message, self.details = code, where, message, details


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clone(project, copy):
    """Copy ``project`` to ``copy``: an APFS clone where possible, else a plain copy. Returns the method used."""
    skip = {"Temp", "Logs", "obj", ".git"}
    copy.mkdir()
    method = "clone"
    for item in sorted(Path(project).iterdir()):
        if item.name in skip:
            continue
        target = copy / item.name
        if sys.platform == "darwin" and method == "clone":
            done = subprocess.run(["cp", "-c", "-R", str(item), str(target)], capture_output=True, text=True)
            if done.returncode == 0:
                continue
            shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
            method = "copy"
        if item.is_dir():
            shutil.copytree(item, target, symlinks=True)
        else:
            shutil.copy2(item, target)
    return method


def select(candidates, limit, every=False):
    """The chosen main windows, or with ``every`` all interface Prefabs, best first, at most ``limit``."""
    rows = [row for row in candidates["prefabs"] if row.get("key") or every]
    return rows[:limit], max(0, len(rows) - limit)


def opaque(path):
    with Image.open(path) as image:
        if "A" not in image.getbands():
            return 1.0
        histogram = image.getchannel("A").histogram()
    return round(sum(histogram[128:]) / max(1, sum(histogram)), 4)


def picture_facts(path):
    """(detail, spread, band) of a rendered picture. detail: the share of the opaque part that lies on an edge, ignoring
    the outline of the opaque area, so a plain panel or a bare window frame has little. spread: the share of the mostly
    opaque cells of a 15 x 27 grid with at least 2% edge pixels, so content placed across the screen counts even when it
    is flat. band: "top" or "bottom" when at least 85% of the opaque pixels lie in the outer 22% of the height and the
    band is at least 80% wide, else None."""
    from PIL import ImageChops, ImageFilter

    spread = _spread(path)

    with Image.open(path) as image:
        small = image.convert("RGBA").resize((188, 334), Image.Resampling.BOX)
    mask = small.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
    opaque_pixels = mask.histogram()[255]
    if not opaque_pixels:
        return 0.0, spread, None
    flat = Image.new("RGB", small.size, (0, 0, 0))
    flat.paste(small.convert("RGB"), (0, 0), mask)
    edges = flat.convert("L").filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v >= 40 else 0)
    edges = ImageChops.multiply(edges, mask.filter(ImageFilter.MinFilter(5)))
    detail = round(edges.histogram()[255] / opaque_pixels, 4)
    width, height = mask.size
    rows = [mask.crop((0, y, width, y + 1)).histogram()[255] for y in range(height)]
    band = int(height * 0.22)
    for name, part in (("top", rows[:band]), ("bottom", rows[-band:])):
        if sum(part) >= 0.85 * opaque_pixels and max(part) >= 0.8 * width:
            return detail, spread, name
    return detail, spread, None


def _spread(path, columns=15, rows=27):
    from PIL import ImageChops, ImageFilter

    with Image.open(path) as image:
        image = image.convert("RGBA").resize((375, 667), Image.Resampling.BOX)
    mask = image.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
    flat = Image.new("RGB", image.size, (0, 0, 0))
    flat.paste(image.convert("RGB"), (0, 0), mask)
    edges = flat.convert("L").filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v >= 40 else 0)
    edges = ImageChops.multiply(edges, mask.filter(ImageFilter.MinFilter(7)))
    # Cell means by resizing: a cell is opaque when at least half of it is, and has content with 2% edge pixels.
    cells = mask.resize((columns, rows), Image.Resampling.BOX).tobytes()
    marks = edges.resize((columns, rows), Image.Resampling.BOX).tobytes()
    opaque_cells = [i for i, value in enumerate(cells) if value >= 128]
    if not opaque_cells:
        return 0.0
    return round(sum(1 for i in opaque_cells if marks[i] >= 0.02 * 255) / len(opaque_cells), 4)


def _stop(code, where, message):
    raise ShotError(code, where, message)


def subset(document, paths):
    """The shots document limited to the Prefabs in ``paths`` (the same picture files)."""
    import copy

    chosen = copy.deepcopy(document)
    chosen["shots"] = [s for s in chosen["shots"] if s.get("prefab") in paths]
    chosen["selection"] = dict(chosen.get("selection", {}), every=False)
    return chosen


def render(project, candidates, output, *, editor, limit=500, size=(750, 1334), every=False, timeout=None,
           keep_copy=False):
    """Write shots/, prefab-shots.json and editor.log into ``output``; return the shots document."""
    from grea.features.workflow.editors import log_failure

    started = time.monotonic()
    require_project(project, _stop)
    chosen, left_out = select(candidates, limit, every)
    if not chosen:
        raise ShotError("SHOTS_NOTHING_TO_RENDER", str(project),
                        "No credible main window was chosen (see ui-candidates.json); --all renders every interface Prefab")
    follow = []
    if left_out:
        follow.append(dict(code="SHOTS_LIMIT", message=f"{left_out} Prefabs were left out by --limit",
                           count=left_out))
    copy = output / "project"
    method = clone(project, copy)
    copied = time.monotonic() - started
    script = copy / TARGET
    script.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SCRIPT, script)
    canvas = candidates.get("canvas", {})
    reference = canvas.get("reference") or [750, 1334]
    spec = dict(output=str(output), width=size[0], height=size[1], referenceWidth=reference[0],
                referenceHeight=reference[1], match=canvas.get("match", 0.5), prefabs=[row["path"] for row in chosen])
    (output / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    log = output / "editor.log"
    budget = timeout or (600 + 3 * len(chosen))
    command = [editor, "-batchmode", "-projectPath", str(copy), "-executeMethod", "GreaAnalyzePrefabShots.Run",
               "-logFile", str(log), "-greaAnalyzeSpec", str(output / "spec.json")]
    timed_out = False
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=budget)
        code = result.returncode
    except subprocess.TimeoutExpired:
        timed_out, code = True, None
    rendered = time.monotonic() - started - copied
    lines = (output / "shots.jsonl").read_text(encoding="utf-8").splitlines() if (output / "shots.jsonl").is_file() else []
    native = {row["index"]: row for row in map(json.loads, filter(None, lines))}
    if not native:
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        reason = log_failure(text)
        if not keep_copy:
            shutil.rmtree(copy, ignore_errors=True)
        if timed_out:
            raise ShotError("SHOTS_TIMEOUT", str(log), f"Unity rendered nothing within {budget} s")
        raise ShotError(reason["code"] if reason else "SHOTS_EDITOR_FAILED", str(log),
                        reason["message"] if reason else f"Unity exited with {code} before rendering any Prefab",
                        reason.get("details") if reason else None)
    by_path = {row["path"]: row for row in chosen}
    shots = []
    for index, row in enumerate(chosen):
        found = native.get(index)
        shot = dict(id=Path(row["path"]).with_suffix("").as_posix().removeprefix("Assets/"), prefab=row["path"])
        if found and found.get("status") == "ok":
            shot.update(status="ok", image=found["image"], size=list(size), opaqueShare=opaque(output / found["image"]))
            shot["detail"], shot["spread"], band = picture_facts(output / found["image"])
            if band:
                shot["band"] = band
            for key in ("nodes", "missingScripts", "bounds", "texts"):
                if found.get(key) not in (None, [], ""):
                    shot[key] = found[key]
        else:
            message = (found or {}).get("error") or ("Unity stopped before this Prefab" if timed_out or code else "Not rendered")
            shot.update(status="failed", error=dict(code="SHOT_FAILED", message=message))
        source = by_path[row["path"]]
        shot.update(rank=source["rank"], key=source["key"], score=source["score"])
        if source.get("feature"):
            shot["feature"] = source["feature"]
        for key in ("emptyImages", "missingPictures"):
            if source.get(key):
                shot[key] = source[key]
        shots.append(shot)
    each = sum(row.get("milliseconds", 0) for row in native.values()) / 1000
    failed = [s for s in shots if s["status"] != "ok"]
    if failed:
        follow.append(dict(code="SHOTS_FAILED", message="Some Prefabs could not be rendered", count=len(failed),
                           details=[f"{s['prefab']}: {s['error']['message']}" for s in failed[:20]]))
    if timed_out:
        follow.append(dict(code="SHOTS_TIMEOUT", message=f"Unity was stopped after {budget} s"))
    if not keep_copy:
        shutil.rmtree(copy, ignore_errors=True)
    ok = len(shots) - len(failed)
    stopped = timed_out or bool(code) or len(native) < len(chosen)
    if stopped and not timed_out:
        follow.append(dict(code="SHOTS_EDITOR_STOPPED", message=f"Unity stopped after {len(native)} of {len(chosen)} Prefabs (exit {code})"))
    status = "ok" if ok and not stopped else "partial" if ok else "not_checked"
    features = [{k: f[k] for k in ("feature", "system", "prefabs", "main", "selected", "reason") if f.get(k) is not None}
                for f in candidates.get("features", [])]
    return dict(contract=SHOTS, greaVersion=__version__, status=status, generatedUtc=_now(),
                canvas=dict(size=list(size), reference=[round(v) for v in reference]), shots=shots, features=features,
                selection=dict(windows=candidates.get("parameters", {}).get("key"), every=every),
                project=dict(path=str(Path(project).resolve()), copy=method, kept=keep_copy), followUps=follow,
                limitations=["截图是编辑器里的静态第一帧：动画、粒子、Spine 和运行时才填的数据不在图里。",
                             "Prefab 的脚本在编辑器里不运行（除非脚本本身声明在编辑器中执行）。"],
                timings=dict(copySeconds=round(copied, 2), editorSeconds=round(rendered, 2),
                             prefabSeconds=round(each, 2), startupSeconds=round(max(0.0, rendered - each), 2),
                             perPrefabSeconds=round(each / max(1, len(native)), 3),
                             totalSeconds=round(time.monotonic() - started, 2)))
