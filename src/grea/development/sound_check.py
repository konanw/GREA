"""Pick the sounds a person should listen to: from the files alone, and from a recording of the game that says how often each is heard.

A sound that is fine once can be unbearable every second. So a sound that the recording repeats is held to stricter
limits and comes first. A finding is a reason to listen, never a verdict; what a person accepted is kept in the rules."""
from concurrent.futures import ProcessPoolExecutor
from collections import Counter, defaultdict
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
import shutil
from statistics import median

from jsonschema import Draft202012Validator

from grea.common import GreaError
from grea.contracts.sound_check import CONTRACT, LIMITS, RECORDING, REPORT, RULES, SCHEMA
from grea.host.provider_tools import executable_or_install
from grea.kernel.asset_census import EXTENSIONS
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json

from . import sound_measure, sound_trace
from .sound_page import write as write_page

WORKERS, FEW = 4, 12   # below so many files new processes cost more time than they save
ENOUGH = 5             # sounds a group needs before its middle says anything
SHOWN = 20
NOT_GIVEN = ("files", "recording", "no-mix")   # parts of the check nobody asked for
BANKS = {".bank", ".bnk", ".wem", ".acb", ".awb", ".resource"}   # hold many sounds in a format of their own


def _over(base, more):
    """``more`` laid over ``base``. Of a limit with several parts only the given ones change."""
    return {**base, **{key: _over(base[key], value) if isinstance(value, dict) and isinstance(base.get(key), dict) else value for key, value in more.items()}}


def read_rules(path=None):
    """The rules of a file laid over the defaults."""
    document = load(read(path)) if path else dict(contract=CONTRACT)
    if error := next(Draft202012Validator(SCHEMA).iter_errors(document), None):
        fail("SOUND_RULES", ".".join(map(str, error.absolute_path)) or "$", error.message)
    limits = _over(LIMITS, document.get("limits", {}))
    groups = [dict(name=row["name"], match=row["match"], loop=row.get("loop", False), limits=_over(limits, row.get("limits", {})))
              for row in document.get("groups", ())]
    return dict(limits=limits, groups=groups, recording=_over(RECORDING, document.get("recording", {})), accepted=document.get("accepted", []),
                source=str(path) if path else None)


def _matches(row, patterns):
    return any(fnmatchcase(name, sound_trace.plain(pattern)) for pattern in patterns for name in (row["path"], row["path"].rsplit("/", 1)[-1], row["sound"]))


def _files(sources):
    """(every sound file once as {sound, path, file}, paths of sound banks). A path is relative to the folder it was found in."""
    found, banks = {}, []
    for source in sources:
        root = Path(source).resolve()
        if not root.exists():
            fail("SOUND_FILES", str(source), "There is no such file or folder")
        paths = [root] if root.is_file() else sorted(path for path in root.rglob("*") if path.suffix.lower() in EXTENSIONS["audio"] and path.is_file())
        for path in paths:
            name = path.name if path == root else path.relative_to(root).as_posix()
            if path.suffix.lower() in BANKS:
                banks.append(name)
                continue
            found.setdefault(path, dict(sound=sound_trace.plain(path.stem), path=sound_trace.plain(name), file=str(path)))
    return list(found.values()), banks


def _measured(path, ffmpeg):
    try:
        return sound_measure.measure(path, ffmpeg)
    except (sound_measure.Unreadable, OSError) as error:
        return dict(problem=str(error))


def _ffmpeg(paths):
    """Its path. It is installed only when there are files that cannot be read without it."""
    if all(path.suffix.lower() == ".wav" for path in paths):
        return shutil.which("ffmpeg")
    try:
        return executable_or_install("ffmpeg")
    except (GreaError, OSError):
        return None


def _measure_all(files):
    paths = [Path(row["file"]) for row in files]
    work = partial(_measured, ffmpeg=_ffmpeg(paths))
    if len(paths) > FEW:
        try:
            with ProcessPoolExecutor(WORKERS) as pool:
                return list(pool.map(work, paths, chunksize=4))
        except (OSError, RuntimeError):  # some sandboxes allow no worker processes
            pass
    return [work(path) for path in paths]


def _rings(row, limits, often):
    """A bell has a high spike and a high pitch. For a sound that is heard all the time one of them is enough."""
    ring = limits["ring"]
    if not ring or row["hertz"] < ring["lowest"]:
        return None
    if row["spike"] > ring["spike"] and row["pitch"] > ring["pitch"]:
        return dict(spike=ring["spike"], pitch=ring["pitch"], both=True)
    if often and (row["spike"] > often["spike"] or row["pitch"] > often["pitch"]):
        return dict(spike=often["spike"], pitch=often["pitch"], both=False)
    return None


def _judge_file(row, group, middle, often):
    """(rule, what the finding needs to be understood) for one measured file. ``often`` is given for sounds that are heard all the time."""
    limits, loop = group["limits"], row["loop"]
    if "problem" in row:
        return [("unreadable", dict(problem=row["problem"]))]
    if "empty" in row:
        return [("empty", dict(problem=row["empty"]))]
    found = []
    if limits["longest"] and row["seconds"] > limits["longest"] and not loop:
        found.append(("too-long", dict(seconds=row["seconds"], limit=limits["longest"])))
    elif not loop:  # the other checks are about short sounds; music belongs into a group of its own
        if ring := _rings(row, limits, often):
            found.append(("ring", dict(spike=row["spike"], pitch=row["pitch"], hertz=row["hertz"], limit=ring)))
        for rule, value in (("starts-with-step", row["start"]), ("ends-with-step", row["end"])):
            if limits["step"] is not None and value > limits["step"]:
                found.append((rule, dict(share=value, limit=limits["step"])))
    elif limits["step"] is not None and row["seam"] > limits["step"]:
        found.append(("loop-step", dict(share=row["seam"], limit=limits["step"])))
    if often and row["high"] > often["high"]:
        found.append(("sharp", dict(high=row["high"], limit=often["high"])))
    if limits["clipped"] and row["flatTops"] >= limits["clipped"]:
        found.append(("clipped", dict(places=row["flatTops"], limit=limits["clipped"])))
    if limits["loudest"] is not None and row["loudness"] > limits["loudest"]:
        found.append(("too-loud", dict(loudness=row["loudness"], limit=limits["loudest"])))
    elif limits["quietest"] is not None and row["loudness"] < limits["quietest"]:
        found.append(("too-quiet", dict(loudness=row["loudness"], limit=limits["quietest"])))
    elif limits["apart"] and middle is not None and abs(row["loudness"] - middle) > limits["apart"]:
        found.append(("uneven", dict(loudness=row["loudness"], middle=middle, limit=limits["apart"])))
    return found


def _judge_heard(heard, limits):
    """The same for how a recording plays one sound."""
    found, row = [], limits["row"]
    if limits["perMinute"] and heard["perMinute"] is not None and heard["perMinute"] > limits["perMinute"]:
        found.append(("too-often", dict(perMinute=heard["perMinute"], at=heard["busiestFrom"], limit=limits["perMinute"])))
    if row and heard["row"] >= row["count"]:
        found.append(("in-a-row", dict(row=heard["row"], at=heard["rowFrom"], until=heard["rowTo"], limit=row)))
    if limits["same"] and heard["same"] >= limits["same"]:
        found.append(("same-together", dict(count=heard["same"], at=heard["sameAt"], limit=limits["same"])))
    return found


def _listen(path, limits):
    """The runs of a recording, and for every clip the run that plays it most."""
    if path is None:
        return [], {}
    gap = (limits["row"] or RECORDING["row"])["gap"]
    runs, clips = [], defaultdict(list)
    for folder in sound_trace.folders(path):
        run = sound_trace.read(folder)
        for name, heard in sound_trace.count(run, gap).items():
            clips[name].append(heard)
        runs.append(run)
    return runs, {name: max(rows, key=lambda row: (row["perMinute"] or 0, row["row"], row["starts"])) for name, rows in clips.items()}


def _judge_run(run, limits, clipped):
    """Findings about a whole run instead of one sound."""
    count, at = sound_trace.most_at_once([row for row in run["starts"] if not row["loop"]])
    run["together"] = dict(count=count, at=round(at, 2))
    if limits["together"] and count >= limits["together"]:
        names = Counter(row["clip"] for row in run["starts"] if not row["loop"] and row["at"] <= at < row["at"] + row["seconds"])
        yield "together", dict(count=count, at=round(at, 2), sounds=[name for name, _ in names.most_common()], limit=limits["together"])
    if mix := run["mix"]:
        if mix["seconds"] and mix["peak"] < -70 and run["starts"]:
            yield "empty", dict(problem="the recording is silent although sounds were started", starts=len(run["starts"]))
        if clipped and mix["flatTops"] >= clipped:
            yield "clipped", dict(places=mix["flatTops"], at=round(mix["at"][0] + run["mixBegins"], 2), limit=clipped)


def _not_checked(files, banks, runs, clips, trace):
    """What nobody may take for checked."""
    gaps = []
    if banks:
        gaps.append(dict(what="banks", sounds=banks, reason="a sound bank must be exported to sound files first"))
    if not files:
        gaps.append(dict(what="files", reason="no sound files were given or found; only how often sounds are played was checked"))
    if trace is None:
        gaps.append(dict(what="recording", reason="no recording was given; how often a sound is heard is unknown"))
    names = {row["sound"] for row in files}
    if files and (missing := sorted(set(clips) - names)):
        gaps.append(dict(what="played-without-file", sounds=missing, reason="these were played, but no file of that name was given"))
    for run in runs:
        if not run["starts"]:
            gaps.append(dict(what="run", run=run["name"], reason="the trace names no sound; it cannot see PlayOneShot"))
        elif run["end"] - run["begin"] < sound_trace.SHORTEST:
            gaps.append(dict(what="per-minute", run=run["name"], reason=f"the recording is shorter than {sound_trace.SHORTEST} seconds"))
        if "mixProblem" in run:
            gaps.append(dict(what="mix", run=run["name"], reason=run["mixProblem"]))
        elif not run["mix"]:
            gaps.append(dict(what="no-mix", run=run["name"], reason="there is no mix.wav; clipping in the mix is unknown"))
        if run["brokenLines"]:
            gaps.append(dict(what="lines", run=run["name"], count=run["brokenLines"], reason="some lines of clips.jsonl cannot be read"))
    return gaps


def _judge(files, clips, rules):
    """Findings about single sounds, before anything accepted is taken out."""
    limits, plain = rules["recording"], dict(name=None, limits=rules["limits"], loop=False)
    for row in files:
        row["group"] = next((group for group in rules["groups"] if _matches(row, group["match"])), plain)
        row["played"] = clips.get(row["sound"])
        row["loop"] = row["group"]["loop"] or bool(row["played"] and row["played"]["loop"])
    levels = defaultdict(list)
    for row in files:
        if "loudness" in row and not row["loop"]:
            levels[row["group"]["name"]].append(row["loudness"])
    middles = {name: round(median(values), 1) for name, values in levels.items() if len(values) >= ENOUGH}
    found = []
    for row in files:
        heard = row["played"]
        often = limits["often"] if limits["often"] and heard and (heard["perMinute"] or 0) >= limits["often"]["perMinute"] else None
        found += [dict(rule=rule, sound=row["sound"], path=row["path"], often=bool(often), **more)
                  for rule, more in _judge_file(row, row["group"], None if row["loop"] else middles.get(row["group"]["name"]), often)]
    paths = {row["sound"]: row["path"] for row in reversed(files)}
    for name, heard in clips.items():
        found += [dict(rule=rule, sound=name, path=paths.get(name, name), often=True, run=heard["run"], **more) for rule, more in _judge_heard(heard, limits)]
    return found


def _sort(found, accepted):
    """(to listen to, accepted with the reason, entries of the rules that fit nothing any more)."""
    open_, kept, used = [], [], set()
    for row in found:
        fitting = next((index for index, entry in enumerate(accepted) if "sound" in row and _matches(row, entry["match"]) and row["rule"] in entry.get("rules", RULES)), None)
        if fitting is None:
            open_.append(row)
        else:
            used.add(fitting)
            kept.append(dict(row, reason=accepted[fitting]["reason"]))
    return open_, kept, [entry for index, entry in enumerate(accepted) if index not in used]


def check(sounds, trace, output, rules=None):
    """Measure the files, count the recording, and write sound-check.json and index.html with everything a person should listen to."""
    if not sounds and trace is None:
        fail("CLI_USAGE", "--sounds --trace", "Give sound files, a recording of the game, or both")
    settings = read_rules(rules)
    files, banks = _files(sounds)
    runs, clips = _listen(trace, settings["recording"])
    out = new_output(output, [Path(one).resolve() for one in (*sounds, *([trace] if trace else ()))])
    for row, more in zip(files, _measure_all(files)):
        row.update(more)
    found = _judge(files, clips, settings)
    found += [dict(rule=rule, run=run["name"], often=True, **more) for run in runs for rule, more in _judge_run(run, settings["recording"], settings["limits"]["clipped"])]
    per_minute = {name: heard["perMinute"] for name, heard in clips.items()}
    found.sort(key=lambda row: (not row["often"], -(per_minute.get(row.get("sound")) or 0), RULES.index(row["rule"]), row.get("path", "")))
    found, accepted, unused = _sort(found, settings["accepted"])
    gaps = _not_checked(files, banks, runs, clips, trace)
    for row in files:
        row["group"] = row["group"]["name"]
    for run in runs:
        run["starts"] = len(run["starts"])
    report = dict(contract=REPORT, rules=settings, findings=found, accepted=accepted, acceptedWithoutUse=unused, notChecked=gaps, runs=runs,
                  clips=clips, files=files, listening="not_judged")
    write_json(out / "sound-check.json", report)
    write_page(report, out / "index.html")
    counts = Counter(row["rule"] for row in found)
    looked = any("problem" not in row for row in files) or any(run["starts"] for run in runs)
    holes = [row for row in gaps if row["what"] not in NOT_GIVEN]
    return dict(status="not_checked" if not looked else "partial" if found or holes else "ok", report=str(out / "sound-check.json"), page=str(out / "index.html"),
                files=len(files), runs=len(runs), toListen=len({row.get("sound") or row["run"] for row in found}), findings={rule: counts[rule] for rule in RULES if counts[rule]},
                first=[{**{key: row[key] for key in ("rule", "sound", "path", "run", "at") if key in row}, "perMinute": per_minute.get(row.get("sound"))}
                       for row in found[:SHOWN]],
                accepted=len(accepted), acceptedWithoutUse=len(unused), notChecked=gaps, listening="not_judged")
