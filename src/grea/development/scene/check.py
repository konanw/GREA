"""Count what the 3D scenes of a Unity project cost and stop what is over the budget, without Unity and without a build."""
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from grea.contracts.scene_budget import REPORT, RULES
from grea.kernel.errors import fail
from grea.kernel.io import new_output, write_json

from . import textures
from .budget import Judge, matches, read_budget
from .files import Project, Unreadable
from .look import Look
from .models import Uncounted
from .page import write as write_page
from .survey import Survey

SHOWN, SHOWN_ALONE = 20, 200    # findings printed with and without a report


def _chosen(project, budget):
    """(scenes, Prefabs) that are looked at, as paths from the project folder."""
    found = {".unity": [], ".prefab": []}
    for path in sorted(project.paths.values()):
        suffix = Path(path).suffix.lower()
        if suffix in found and path.startswith("Assets/") and not matches(path, budget["exclude"]):
            patterns = budget["scenes" if suffix == ".unity" else "prefabs"]
            if patterns is None or matches(path, patterns):
                found[suffix].append(path)
    return found[".unity"], found[".prefab"]


def _survey(project, look, paths, picture, gaps):
    """Facts of every file that draws something, or has a light or an effect."""
    survey, found = Survey(project, look), []
    for path in paths:
        try:
            facts = survey.survey(path, picture)
        except (Unreadable, Uncounted, OSError) as error:
            gaps.append(dict(path=path, reason=str(error), unread=True))
            continue
        if facts["parts"] or facts["lights"] or facts["effects"] or facts["uncounted"]:
            found.append(facts)
            gaps += [dict(path=path, **row) for row in facts["uncounted"]]
    return found


def _textures(project, facts, budget, gaps):
    """({path: texture}, {path: who uses it})."""
    users, found = defaultdict(list), {}
    for row in facts:
        for path in row["textures"]:
            users[path].append(row["path"])
    for path in sorted(users):
        if matches(path, budget["exclude"]):
            continue
        try:
            if Path(path).suffix.lower() in (".asset", ".cubemap", ".rendertexture"):
                body = next((body for kind, _, _, body in project.objects(path) if kind in (28, 84, 86, 89, 187)), "")
                found[path] = asdict(textures.stored(path, body))
            else:
                found[path] = asdict(textures.imported(project.root, path, budget["platform"], budget["packing"]))
        except (textures.Unmeasured, Unreadable, OSError) as error:
            gaps.append(dict(path=path, reason=str(error)))
    return found, users


def _short(facts, used):
    """The sums of one scene for the report; the single things stay out of it."""
    parts = facts["parts"]
    return dict(path=facts["path"], kind=facts["kind"], triangles=sum(part["triangles"] for part in parts), draws=sum(part["draws"] for part in parts), materials=len(facts["materials"]),
                textureMB=round(sum(used[name]["bytes"] for name in facts["textures"] if name in used) / 1024 ** 2, 1), lights=len(facts["lights"]),
                shadowLights=sum(row["shadows"] for row in facts["lights"]), effects=len(facts["effects"]), transparent=sum(part["clear"] for part in parts),
                particles=sum(part["particles"] for part in parts), bones=max((part["bones"] for part in parts), default=0), hidden=facts["hidden"])


def check(output=None, budget=None, project=None, platform=None):
    """Write scene-check.json and index.html: every scene next to its budget, and everything over it with what it comes from."""
    settings = read_budget(budget, platform)
    root = Path(project).resolve() if project else (Path(budget).resolve().parent / settings["project"]).resolve() if budget else fail("CLI_USAGE", "--project", "Name the Unity project")
    if not (root / "Assets").is_dir():
        fail("SCENE_PROJECT", str(root), "This is no Unity project; it has no Assets folder")
    out, files, gaps = new_output(output, [root]) if output else None, Project(root), []
    scenes, prefabs = _chosen(files, settings)
    look = Look(files)
    picture = look.picture(settings["platform"])
    facts = _survey(files, look, [*scenes, *prefabs], picture, gaps)
    used, users = _textures(files, facts, settings, gaps)
    gaps += [dict(path=path, reason=reason) for path, reason in sorted(files.problems.items())]
    judge = Judge(settings, used)
    judge_scenes, judge_prefabs = ([row for row in facts if row["kind"] == kind] for kind in ("scene", "prefab"))
    for row in judge_scenes:
        judge.scene(row, picture)
    blamed = judge.meshes(facts)
    for row in judge_prefabs:
        judge.prefab(row, blamed)
    for path, row in used.items():
        judge.texture(row, users[path])
    over, known, lower = judge.sort()
    report = dict(contract=REPORT, budget=settings, project=str(root), platform=settings["platform"], picture=picture, scenes=[_short(row, used) for row in judge_scenes],
                  prefabs=len(judge_prefabs), textures=len(used), over=over, known=known, canLower=lower, notChecked=gaps, running="not_run",
                  allowedNow=[dict(match=[row["path"]], rule=row["rule"], value=row["value"], reason="there before the budget") for row in over])
    if out:
        write_json(out / "scene-check.json", report)
        write_page(report, out / "index.html")
    counts = {rule: count for rule in RULES if (count := sum(row["rule"] == rule for row in over))}
    return dict(status="not_checked" if not facts else "partial" if over or any(row.get("unread") for row in gaps) else "ok", report=str(out / "scene-check.json") if out else None, page=str(out / "index.html") if out else None, platform=settings["platform"],
                scenes=len(judge_scenes), prefabs=len(judge_prefabs), textures=len(used), over=counts,
                first=[dict(rule=row["rule"], path=row["path"], value=row["value"], limit=row["limit"], mostly=[item["name"] for item in row["items"][:3]]) for row in over[:SHOWN if out else SHOWN_ALONE]],
                known=len(known), canLower=len(lower), notChecked=len(gaps), running="not_run")
