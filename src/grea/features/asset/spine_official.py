"""Batch Spine skeleton upgrades through the user's own licensed Spine editor command line.

Each source skeleton is imported into a project with the editor version that
exported it, then exported as JSON and/or binary with the target editor version
(GREA's standard is Spine 4.3; a 3.8 project exports directly to 4.3).  Files
run in batches, one editor process per step and batch; every file keeps its own
numbered directory (the editor treats an ``-e`` argument that names an existing
directory as a settings path), results are appended to ``results.jsonl`` and
finished files are skipped on rerun.
No project path is built in; the editor executable is always supplied.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SUFFIXES = (".skel.bytes", ".skel")
FORMATS = dict(json=("json", ".json"), binary=("binary", ".skel"))
RESULTS = "results.jsonl"
# GREA's Spine standard: data and runtime are Spine 4.3 (spine-unity 4.3 builds on Unity 6000.6; 4.2 does not).
STANDARD_VERSION = "4.3.26"
FILE_SECONDS = 60  # editor step allowance per file of a batch, on top of --timeout
RECEIPT = "spine-upgrade-official.json"


def source_stem(path):
    name = path.name
    for suffix in SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[:-len(suffix)]
    return None


def discover(root, listing=None, named_stem=source_stem):
    """Return sorted (relative directory, stem, source path) for skeleton sources.

    A directory scan takes binary skeletons only; ``named_stem`` decides which files named one by one
    (as the input or in the listing) are accepted.
    """
    root = Path(root).resolve()
    if root.is_file():
        stem = named_stem(root)
        if stem is None:
            raise ValueError(f"Not a Spine skeleton (.skel or .skel.bytes): {root}")
        return [(Path("."), stem, root)]
    if not root.is_dir():
        raise ValueError(f"Input does not exist: {root}")
    if listing:
        names = [line.strip() for line in Path(listing).read_text(encoding="utf-8").splitlines() if line.strip()]
        candidates = []
        for name in names:
            path = (root / name).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError(f"Listed source is missing or outside the input directory: {name}")
            candidates.append(path)
    else:
        candidates = sorted(p for p in root.rglob("*") if p.is_file() and source_stem(p))
    items, seen = [], set()
    for path in candidates:
        stem = named_stem(path)
        if stem is None:
            raise ValueError(f"Not a Spine skeleton: {path}")
        rel_dir = path.parent.relative_to(root)
        key = (rel_dir.as_posix(), stem.casefold())
        if key in seen:
            raise ValueError(f"Two sources map to the same output name: {rel_dir / stem}")
        seen.add(key)
        items.append((rel_dir, stem, path))
    return items


def output_files(output, rel_dir, stem, formats):
    return {fmt: output / FORMATS[fmt][0] / rel_dir / (stem + FORMATS[fmt][1]) for fmt in formats}


def completed(output):
    done = {}
    path = output / RESULTS
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            done[row.get("path")] = row
    return done


def run_step(command, cwd, log, timeout):
    log.write(("$ " + " ".join(command) + "\n").encode("utf-8"))
    log.flush()
    # The launcher starts the versioned editor as a child process; on timeout the whole group is stopped so
    # no editor is left running.
    group = os.name != "nt"
    proc = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=group)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if group:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        proc.wait()
        return "timeout"


def batch_timeout(step_seconds, files):
    """One editor step for a batch: the editor start budget plus a minute per file, so a hung start
    (seen with older editor versions under translation) fails the batch in minutes, not hours."""
    return step_seconds + FILE_SECONDS * files


def convert_batch(editor, args, output, batch_index, items, formats):
    """Import then export one batch of skeletons with one editor process per step.

    The editor runs each ``-i/-o`` pair of one command line in turn, so a batch costs one editor start per
    step instead of one per file. Every file keeps its own numbered directory under the batch's work
    directory (an ``-e`` argument naming a directory of the working directory is read as a settings path).
    """
    work = output / "work" / f"batch-{batch_index:05d}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    log_path = output / "logs" / f"batch-{batch_index:05d}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    entries = []
    for ordinal, (rel_dir, stem, source) in enumerate(items):
        folder = work / f"{ordinal:04d}"
        folder.mkdir()
        skel = folder / (stem + ".skel")
        shutil.copyfile(source, skel)
        entries.append(dict(rel_dir=rel_dir, stem=stem, source=source, folder=folder, skel=skel,
                            project=folder / (stem + ".spine"),
                            row=dict(path=(rel_dir / source.name).as_posix(), source=str(source), stem=stem,
                                     log=str(log_path))))
    with log_path.open("wb") as log:
        command = [str(editor), "-u", args.from_version]
        for e in entries:
            command += ["-i", str(e["skel"]), "-o", str(e["project"]), "-r"]
        code = run_step(command, work, log, batch_timeout(args.timeout, len(entries)))
        for e in entries:
            e["row"]["import"] = code
            if not e["project"].is_file():
                e["row"].update(status="failed", reason="import timed out" if code == "timeout" else "import failed")
        for fmt in formats:
            ready = [e for e in entries if "status" not in e["row"]]
            if not ready:
                break
            command = [str(editor), "-u", args.to_version]
            for e in ready:
                e["staging"] = e["folder"] / ("export-" + fmt)
                e["staging"].mkdir()
                command += ["-i", str(e["project"]), "-o", str(e["staging"]), "-e", FORMATS[fmt][0]]
            code = run_step(command, work, log, batch_timeout(args.timeout, len(ready)))
            for e in ready:
                produced = e["staging"] / (e["stem"] + FORMATS[fmt][1])
                exports = e["row"].setdefault("exports", {})
                if not produced.is_file():
                    exports[fmt] = code
                    e["row"].update(status="failed", reason=f"{fmt} export failed" + (" (timeout)" if code == "timeout" else ""))
                    continue
                target = output_files(output, e["rel_dir"], e["stem"], [fmt])[fmt]
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(produced, target)
                exports[fmt] = 0
    seconds = round((time.monotonic() - started) / max(1, len(entries)), 1)
    rows = []
    for e in entries:
        e["row"].setdefault("status", "ok")
        e["row"]["seconds"] = seconds
        rows.append(e["row"])
    if all(r["status"] == "ok" for r in rows) and not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    return rows


def upgrade(args):
    editor = Path(args.editor)
    if not editor.is_file() or not os.access(editor, os.X_OK):
        raise ValueError(f"Spine editor executable not found: {editor}")
    if not 1 <= args.jobs <= 32:
        raise ValueError("--jobs must be 1..32")
    if not 1 <= args.batch <= 256:
        raise ValueError("--batch must be 1..256")
    formats = ["json", "binary"] if args.format == "both" else [args.format]
    source_root = Path(args.input).resolve()
    output = Path(args.output).resolve()
    root_dir = source_root if source_root.is_dir() else source_root.parent
    if output == root_dir or output.is_relative_to(root_dir) or root_dir.is_relative_to(output):
        raise ValueError("Output directory must be outside the input directory")
    items = discover(source_root, args.list)
    output.mkdir(parents=True, exist_ok=True)
    previous = completed(output)
    pending, skipped = [], 0
    for rel_dir, stem, source in items:
        rel = (rel_dir / source.name).as_posix()
        files = output_files(output, rel_dir, stem, formats)
        if previous.get(rel, {}).get("status") == "ok" and all(f.is_file() for f in files.values()):
            skipped += 1
        else:
            pending.append((rel_dir, stem, source))
    lock = threading.Lock()
    rows = []
    started = time.monotonic()

    def task(numbered):
        batch_index, batch = numbered
        try:
            produced = convert_batch(editor, args, output, batch_index, batch, formats)
        except OSError as error:
            produced = [dict(path=(rel_dir / source.name).as_posix(), status="failed",
                             reason=f"{type(error).__name__}: {error}") for rel_dir, _, source in batch]
        with lock:
            with (output / RESULTS).open("a", encoding="utf-8", newline="\n") as stream:
                for row in produced:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows.extend(produced)
        return produced

    batches = [pending[i:i + args.batch] for i in range(0, len(pending), args.batch)]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(task, enumerate(batches)))
    failed = [r for r in rows if r.get("status") != "ok"]
    final = completed(output)
    ok_total = sum(1 for rel_dir, stem, source in items
                   if final.get((rel_dir / source.name).as_posix(), {}).get("status") == "ok")
    receipt = dict(schemaVersion=1, operation="asset.spine-upgrade-official", editor=str(editor),
                   fromVersion=args.from_version, toVersion=args.to_version, formats=formats,
                   input=str(source_root), output=str(output), jobs=args.jobs, batch=args.batch, sources=len(items),
                   skipped=skipped, attempted=len(rows), succeeded=len(rows) - len(failed), failed=len(failed),
                   completeTotal=ok_total, seconds=round(time.monotonic() - started, 1),
                   failures=[dict(path=r["path"], reason=r.get("reason"), log=r.get("log")) for r in failed],
                   results=str(output / RESULTS),
                   licensing="Runs the user's own Spine editor; exported data is used under the user's Spine license.")
    report = output / RECEIPT
    report.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    status = "ok" if ok_total == len(items) else "partial"
    return dict(status=status, report=str(report), sources=len(items), skipped=skipped, attempted=len(rows),
                failed=len(failed), completeTotal=ok_total, native="spine-editor")


def build_parser():
    p = argparse.ArgumentParser(description="Upgrade Spine binary skeletons with the user's licensed Spine editor")
    p.add_argument("--editor", required=True, help="Spine launcher executable (supports -u <version>)")
    p.add_argument("--from", dest="from_version", default="3.8.99",
                   help="Editor version that exported the source binaries (import must use it)")
    p.add_argument("--to", dest="to_version", default=STANDARD_VERSION,
                   help="Editor version used for export (GREA standard: Spine " + STANDARD_VERSION + ")")
    p.add_argument("--input", required=True, help="Source .skel/.skel.bytes file or directory (searched recursively)")
    p.add_argument("--output", required=True, help="Output directory; reruns skip files already exported")
    p.add_argument("--format", choices=("json", "binary", "both"), default="both")
    p.add_argument("--jobs", type=int, default=4, help="Parallel editor processes (1..32)")
    p.add_argument("--batch", type=int, default=16,
                   help="Skeletons per editor process (1..256); one editor start per step and batch")
    p.add_argument("--list", help="UTF-8 file of source paths relative to --input to process instead of a full scan")
    p.add_argument("--timeout", type=int, default=600,
                   help="Seconds allowed for one editor step, plus 60 per file in its batch")
    p.add_argument("--keep-work", action="store_true", help="Keep per-file work directories of successful files")
    return p


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result

    return Command("asset", "spine-upgrade-official", (), build_parser(),
                   {"command": "asset", "action": "spine-upgrade-official"},
                   "Upgrade Spine binary skeletons by importing and re-exporting them with the user's Spine editor.",
                   structured(lambda args: development_result(args, operation=upgrade)))
