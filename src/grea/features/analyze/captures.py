"""Commands of the second analysis phase: recording keyframes, pairing with interface pictures and confirming pairs."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from grea import __version__

from grea.contracts.analysis import EXIT
from grea.contracts.analysis_captures import KEYFRAMES_DOCUMENT, PAIRS_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import new_output


def _recordings(values):
    paths = []
    for value in values:
        path = Path(value).expanduser().resolve()
        if path.is_symlink() or not path.is_file():
            fail("RECORDING_NOT_FILE", str(value), "A recording must be an existing regular file")
        if path in paths:
            fail("RECORDING_DUPLICATE", str(value), "The same recording is given twice")
        paths.append(path)
    return paths


def video_keyframes(args):
    from grea.host.provider_tools import executable_or_install

    from .keyframes import MediaError, extract

    recordings = _recordings(args.recording)
    output = new_output(args.output, recordings)
    try:
        document = extract(recordings, output, ffmpeg=executable_or_install("ffmpeg"),
                           ffprobe=executable_or_install("ffprobe"), crop=args.crop, exclude=args.exclude, timeout=args.timeout,
                           sampleFps=args.sample_fps, frameWidth=args.frame_width, minSegment=args.min_segment,
                           cut=args.cut, drift=args.drift)
    except MediaError as error:
        fail(error.code, str(output), error.message)
    Draft202012Validator(KEYFRAMES_DOCUMENT).validate(document)
    path = output / "keyframes.json"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    segments = document["segments"]
    result = dict(status=document["status"], keyframes=str(path), screens=len(document["screens"]),
                  segments=len(segments), transitions=sum(row["transition"] for row in segments),
                  seconds=round(sum(row["duration"] for row in document["recordings"]), 3),
                  timings=document["timings"], followUps=document["followUps"],
                  next=["grea", "analyze", "pair-screens", "--keyframes", str(path), "--shots", "SHOTS",
                        "--output", str(output.parent / (output.name + "-pairs"))])
    return result, EXIT[document["status"]]


def pair_screens(args):
    from .pairing import PairError, pair, write

    keyframes, shots = Path(args.keyframes).expanduser().resolve(), Path(args.shots).expanduser().resolve()
    output = new_output(args.output, [keyframes.parent if keyframes.is_file() else keyframes,
                                      shots.parent if shots.is_file() else shots])
    try:
        document = pair(keyframes, shots, output, top=args.top, prefilter=args.prefilter)
    except PairError as error:
        fail(error.code, error.where, error.message)
    Draft202012Validator(PAIRS_DOCUMENT).validate(document)
    write(output, document)
    result = dict(status=document["status"], pairs=str(output / "pairs.json"), page=str(output / "compare.html"),
                  summary=document["summary"], timings=document["timings"], followUps=document["followUps"],
                  next=["grea", "analyze", "confirm-pairs", "--pairs", str(output / "pairs.json"), "--decisions",
                        "decisions.json", "--output", str(output.parent / (output.name + "-confirmed"))])
    return result, EXIT[document["status"]]


def confirm_pairs(args):
    from .pairing import PairError, confirm

    pairs, decisions = Path(args.pairs).expanduser().resolve(), Path(args.decisions).expanduser().resolve()
    output = new_output(args.output, [pairs.parent if pairs.is_file() else pairs, decisions])
    try:
        document = confirm(pairs, decisions, output)
    except PairError as error:
        fail(error.code, error.where, error.message)
    Draft202012Validator(PAIRS_DOCUMENT).validate(document)
    return dict(status=document["status"], pairs=str(output / "pairs.json"), page=str(output / "compare.html"),
                summary=document["summary"]), EXIT[document["status"]]


ALL_LIMIT = 2000


def main_window_shots(project, document, shots_dir, editor, windows, keyframes_path=None, system_of=None, **render_options):
    """Render every interface once, match them roughly against the recording when there is one, then choose the main
    windows from text, pictures and recording. Writes all-shots.json, coarse-pairs.json (with a recording) and
    prefab-shots.json (the main windows only, the same picture files) into ``shots_dir``; returns (main windows document,
    timings). ``document`` (the candidates) is updated in place with the choice."""
    import time

    from . import main_windows
    from .pairing import pair
    from .prefab_shots import render, subset

    began = time.monotonic()
    every = render(project, document, shots_dir, editor=editor, limit=ALL_LIMIT, every=True, **render_options)
    _write(shots_dir / "all-shots.json", every)
    timings = dict(renderSeconds=round(time.monotonic() - began, 1))
    facts = main_windows.picture_facts(every, shots_dir)
    if keyframes_path:
        began = time.monotonic()
        coarse_dir = shots_dir / "coarse"
        coarse_dir.mkdir()
        coarse = pair(keyframes_path, shots_dir / "all-shots.json", coarse_dir, thumbnails=False, prefilter=10, shift=0)
        _write(shots_dir / "coarse-pairs.json", coarse)
        coarse_dir.rmdir()
        keyframes = json.loads(Path(keyframes_path).read_text(encoding="utf-8"))
        main_windows.recording_facts(coarse, keyframes, facts, {s["id"]: s.get("prefab") for s in every["shots"]})
        timings["coarsePairSeconds"] = round(time.monotonic() - began, 1)
    table, selected, missing = main_windows.select(document["prefabs"], windows, facts, system_of)
    main_windows.apply(document, table, selected, missing, windows)
    chosen = subset(every, selected)
    keep = {"feature", "system", "prefabs", "classes", "main", "selected", "reason", "role", "why", "seen", "replaced", "doubts"}
    chosen["features"] = [{k: v for k, v in f.items() if k in keep and v is not None} for f in table]
    chosen["selection"] = dict(windows=windows, every=False, recording=bool(keyframes_path))
    chosen["coreMissing"] = missing
    _write(shots_dir / "prefab-shots.json", chosen)
    return chosen, timings


def _systems():
    """The class-name systems of the package analysis, when this GREA has them; else features group by top folder."""
    try:
        from .game_code import system_of
    except ImportError:
        return None
    return system_of


def _project(value):
    project = Path(value).expanduser().resolve()
    if not (project / "Assets").is_dir() or not (project / "ProjectSettings").is_dir():
        fail("PROJECT_NOT_UNITY", str(project), "Expected a Unity project with Assets/ and ProjectSettings/")
    return project


def _write(path, document):
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def ui_candidates(args):
    from grea.contracts.analysis_captures import CANDIDATES_DOCUMENT

    from .ui_candidates import candidates

    project = _project(args.project)
    code = [Path(p).expanduser().resolve() for p in args.code or []]
    for folder in code:
        if not folder.is_dir():
            fail("CODE_NOT_FOLDER", str(folder), "--code must be a folder")
    output = new_output(args.output, [project, *code])
    document = candidates(project, code=code, key=args.windows, system_of=_systems())
    Draft202012Validator(CANDIDATES_DOCUMENT).validate(document)
    path = output / "ui-candidates.json"
    _write(path, document)
    return dict(status=document["status"], candidates=str(path), interfaces=document["project"]["interfaces"],
                features=len(document["features"]), windows=sum(row["key"] for row in document["prefabs"]),
                withoutMain=sum(1 for f in document["features"] if f.get("reason") == "noCredibleMain"),
                canvas=document["canvas"],
                followUps=document["followUps"],
                next=["grea", "analyze", "prefab-shots", "--project", str(project), "--candidates", str(path),
                      "--output", str(output.parent / (output.name + "-shots"))]), EXIT[document["status"]]


def prefab_shots(args):
    from grea.contracts.analysis_captures import SHOTS_DOCUMENT
    from grea.features.workflow.editors import declared_editor, find_editor, missing_editor
    from grea.kernel.io import load, read

    from .prefab_shots import ShotError, render
    from .ui_candidates import candidates

    project = _project(args.project)
    try:
        width, height = (int(v) for v in args.size.lower().split("x"))
    except ValueError:
        fail("SHOTS_SIZE", args.size, "--size must be WIDTHxHEIGHT, for example 750x1334")
    if not (64 <= width <= 4096 and 64 <= height <= 4096):
        fail("SHOTS_SIZE", args.size, "Width and height must be 64..4096")
    if args.limit < 1:
        fail("SHOTS_LIMIT", str(args.limit), "--limit must be at least 1")
    editor = declared_editor(args.editor_path) if args.editor_path else find_editor()
    if not editor:
        reason = missing_editor()
        return dict(status="blocked", reason=reason, next=reason.get("command")), EXIT["blocked"]
    inputs = [project]
    if args.candidates:
        path = Path(args.candidates).expanduser().resolve()
        document = load(read(path / "ui-candidates.json" if path.is_dir() else path, max_bytes=256 * 1024 * 1024))
        inputs.append(path)
    output = new_output(args.output, inputs)
    if not args.candidates:
        document = candidates(project, key=args.windows, system_of=_systems())
        _write(output / "ui-candidates.json", document)
    try:
        if args.all:
            shots = render(project, document, output, editor=editor, limit=args.limit, size=(width, height),
                           every=True, timeout=args.timeout, keep_copy=args.keep_copy)
            _write(output / "prefab-shots.json", shots)
        else:
            shots, _ = main_window_shots(project, document, output, editor, args.windows, None, _systems(), size=(width, height),
                                         timeout=args.timeout, keep_copy=args.keep_copy)
            _write(output / "ui-candidates.json", document)
    except ShotError as error:
        fail(error.code, error.where, error.message)
    Draft202012Validator(SHOTS_DOCUMENT).validate(shots)
    path = output / "prefab-shots.json"
    ok = sum(row["status"] == "ok" for row in shots["shots"])
    return dict(status=shots["status"], shots=str(path), rendered=ok, failed=len(shots["shots"]) - ok,
                timings=shots["timings"], followUps=shots["followUps"],
                next=["grea", "analyze", "pair-screens", "--keyframes", "KEYFRAMES", "--shots", str(path),
                      "--output", str(output.parent / (output.name + "-pairs"))]), EXIT[shots["status"]]


CONVERTIBLE = ("cocos2", "cocos3")


def _convert(source, output, editor_path):
    """Convert a Cocos package with workflow to-project; (project path or None, issue or None)."""
    import os
    import subprocess
    import sys

    argv = [sys.executable, "-m", "grea.cli", "workflow", "to-project", "--source", str(source), "--output", str(output)]
    if editor_path:
        argv += ["--editor-path", editor_path]
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONUTF8="1"))
    try:
        result = json.loads(done.stdout)["result"]
    except (ValueError, KeyError, TypeError):
        return None, dict(code="PROJECT_CONVERT_FAILED", message="workflow to-project gave no readable result",
                          details=done.stderr[-1000:])
    path = (result.get("product") or {}).get("path")
    if result.get("status") in ("ok", "partial") and path:
        return path, None
    reason = result.get("reason") or {}
    return None, dict(code=reason.get("code", "PROJECT_CONVERT_FAILED"), message=reason.get("message", "The package was not converted"),
                      command=["grea", "workflow", "run-resume", "--run", str(output)])


def captures(args):
    """Interface pictures and recording in one command: candidates, pictures, keyframes and pairs, as far as covered."""
    import time

    from grea.contracts.analysis_captures import (CANDIDATES_DOCUMENT, CAPTURES, CAPTURES_DOCUMENT, SHOTS_DOCUMENT)
    from grea.features.workflow.editors import declared_editor, find_editor, missing_editor
    from grea.kernel.io import load, read

    from .keyframes import MediaError, extract, parse_exclude
    from .pairing import PairError, pair, write
    from .prefab_shots import ShotError, render
    from .ui_candidates import candidates

    started = time.monotonic()
    analysis = None
    inputs = []
    if args.analysis:
        path = Path(args.analysis).expanduser().resolve()
        analysis = load(read(path, max_bytes=512 * 1024 * 1024), max_nodes=50_000_000)
        inputs.append(path)
    recordings = _recordings(args.recording or [])
    try:
        parse_exclude(args.exclude)
    except MediaError as error:
        fail(error.code, "--exclude", error.message)
    project = _project(args.project) if args.project else None
    source = Path(args.source).expanduser().resolve() if args.source else None
    output = new_output(args.output, [*inputs, *recordings, *([project] if project else []), *([source] if source else [])])
    engine = (analysis or {}).get("engine", {}).get("name")
    steps, follow = {}, []

    def step(name, status, path=None, reason=None, seconds=None):
        steps[name] = {k: v for k, v in dict(status=status, path=path, reason=reason, seconds=seconds).items() if v is not None}
        if reason:
            follow.append(reason)

    if not project and engine in CONVERTIBLE and source:
        began = time.monotonic()
        converted, reason = _convert(source, output / "project-run", args.editor_path)
        step("project", "ok" if converted else "blocked", path="project-run", reason=reason, seconds=round(time.monotonic() - began, 1))
        project = Path(converted) if converted else None
    elif not project:
        why = (f"引擎 {engine} 不能转成 Unity 工程，界面截图未覆盖。" if engine and engine not in ("unity",) + CONVERTIBLE else
               "Unity 原包需要用 --project 给出已恢复的工程才能截图。" if engine == "unity" else
               "没有给出工程（--project）或可转换的原包（--source），界面截图未覆盖。")
        step("project", "not_covered", reason=dict(code="SHOTS_NOT_COVERED", message=why))
    else:
        step("project", "ok", path=str(project))

    keyframes_path = None
    if recordings:
        from grea.host.provider_tools import executable_or_install

        began = time.monotonic()
        (output / "keyframes").mkdir()
        try:
            document = extract(recordings, output / "keyframes", ffmpeg=executable_or_install("ffmpeg"),
                               ffprobe=executable_or_install("ffprobe"), crop=args.crop, exclude=args.exclude)
            Draft202012Validator(KEYFRAMES_DOCUMENT).validate(document)
            _write(output / "keyframes" / "keyframes.json", document)
            keyframes_path = output / "keyframes" / "keyframes.json"
            follow.extend(document["followUps"])
            step("keyframes", document["status"], path="keyframes/keyframes.json", seconds=round(time.monotonic() - began, 1))
        except MediaError as error:
            step("keyframes", "blocked", reason=dict(code=error.code, message=error.message))
    else:
        step("keyframes", "not_run")
    usable_keyframes = keyframes_path if keyframes_path and steps["keyframes"]["status"] == "ok" else None

    shots_path = None
    if project:
        began = time.monotonic()
        (output / "candidates").mkdir()
        document = candidates(project, key=args.windows, system_of=_systems())
        step("candidates", document["status"], path="candidates/ui-candidates.json", seconds=round(time.monotonic() - began, 1))
        editor = declared_editor(args.editor_path) if args.editor_path else find_editor()
        if document["status"] != "ok":
            step("shots", "not_checked")
        elif not editor:
            step("shots", "blocked", reason=missing_editor())
        else:
            began = time.monotonic()
            (output / "shots").mkdir()
            try:
                shots, timings = main_window_shots(project, document, output / "shots", editor, args.windows,
                                                   usable_keyframes, _systems())
                Draft202012Validator(SHOTS_DOCUMENT).validate(shots)
                shots_path = output / "shots" / "prefab-shots.json"
                follow.extend(shots["followUps"])
                step("shots", shots["status"], path="shots/prefab-shots.json", seconds=round(time.monotonic() - began, 1))
                steps["shots"]["timings"] = timings
            except ShotError as error:
                step("shots", "blocked", reason=dict(code=error.code, message=error.message), seconds=round(time.monotonic() - began, 1))
        Draft202012Validator(CANDIDATES_DOCUMENT).validate(document)
        _write(output / "candidates" / "ui-candidates.json", document)
    else:
        step("candidates", "not_covered")
        step("shots", "not_covered")

    main = None
    if shots_path and usable_keyframes:
        began = time.monotonic()
        (output / "pairs").mkdir()
        try:
            document = pair(usable_keyframes, shots_path, output / "pairs")
            Draft202012Validator(PAIRS_DOCUMENT).validate(document)
            write(output / "pairs", document)
            main = "pairs/pairs.json"
            step("pairs", document["status"], path=main, seconds=round(time.monotonic() - began, 1))
        except PairError as error:
            step("pairs", "blocked", reason=dict(code=error.code, message=error.message))
    else:
        step("pairs", "not_run")
    main = main or (steps["keyframes"].get("path") if keyframes_path else None) or (steps["shots"].get("path") if shots_path else None)
    covered = steps["shots"]["status"] not in ("not_covered",)
    statuses = [row["status"] for row in steps.values()]
    if not main:
        status = "not_covered" if not covered else "blocked" if "blocked" in statuses else "not_checked"
    elif "blocked" in statuses or not covered or "partial" in statuses:
        status = "partial"
    else:
        status = "ok"
    document = dict(contract=CAPTURES, greaVersion=__version__, status=status, generatedUtc=_utc(), engine=engine,
                    main=main, steps=steps, followUps=follow, timings=dict(totalSeconds=round(time.monotonic() - started, 1)))
    Draft202012Validator(CAPTURES_DOCUMENT).validate(document)
    _write(output / "captures.json", document)
    code = {"ok": 0, "partial": 1, "not_checked": 3, "not_covered": 3, "blocked": 3}[status]
    return dict(status=status, captures=str(output / "captures.json"), main=str(output / main) if main else None,
                steps={k: v["status"] for k, v in steps.items()}, followUps=follow), code


def _utc():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
