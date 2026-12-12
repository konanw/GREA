"""Stage and compile a conservative Roslyn rewrite of assembly-organized C# source."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from importlib.resources import files
from pathlib import Path

from grea.host.files import file_lock, publish_directory
from grea.kernel.errors import fail

HELPER = "GreaRewriteDelift.cs"
ASSEMBLY_FIELDS = {"name", "sourceFiles", "projectReferences", "references", "defines", "languageVersion",
                   "nullable", "allowUnsafe", "checkOverflow", "optimize"}


def _input_path(path, base):
    value = (base / path).resolve()
    if not value.is_file():
        fail("DELIFT_INPUT_MISSING", value, "Expected an existing file")
    return str(value)


def _paths(row, key):
    result = row.get(key, [])
    if not isinstance(result, list) or any(not isinstance(s, str) or not s for s in result):
        fail("DELIFT_INPUT_INVALID", key, "Expected an array of nonempty strings")
    return result


def _inputs(source, manifest, *, complete=True, allow_empty=False):
    try:
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        fail("DELIFT_INPUT_INVALID", manifest, str(error))
    rows = data.get("assemblies") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        fail("DELIFT_INPUT_INVALID", manifest, "Expected a nonempty assemblies array")
    if set(data) - {"assemblies", "frameworkReferences"}:
        fail("DELIFT_INPUT_INVALID", manifest, "Unknown compilation manifest fields")
    names = [row.get("name") for row in rows]
    if any(not isinstance(name, str) or not name for name in names) or len(set(names)) != len(names):
        fail("DELIFT_INPUT_INVALID", manifest, "Assembly names must be nonempty and unique")
    claimed = set()
    result = []
    base = manifest.parent
    for row in sorted(rows, key=lambda row: row["name"]):
        extras = set(row) - ASSEMBLY_FIELDS
        if extras:
            fail("DELIFT_INPUT_INVALID", row["name"], "Unsupported compiler inputs: " + ", ".join(sorted(extras)))
        raw = _paths(row, "sourceFiles")
        paths = sorted(set(_input_path(path, source) for path in raw))
        if (not paths and not allow_empty) or len(paths) != len(raw):
            fail("DELIFT_INPUT_INVALID", row["name"], "Expected distinct explicit C# source files")
        if any(Path(path).suffix.lower() != ".cs" for path in paths) or claimed.intersection(paths):
            fail("DELIFT_INPUT_INVALID", row["name"], "Each C# file must have one assembly owner")
        claimed.update(paths)
        projects = sorted(set(_paths(row, "projectReferences")))
        if row["name"] in projects or set(projects) - set(names):
            fail("DELIFT_INPUT_INVALID", row["name"], "Invalid source assembly reference")
        nullable = row.get("nullable", "disable")
        language = row.get("languageVersion", "9.0")
        if nullable not in ("disable", "enable", "warnings", "annotations") or not isinstance(language, str):
            fail("DELIFT_INPUT_INVALID", row["name"], "Invalid compiler language or nullable setting")
        for key in ("allowUnsafe", "checkOverflow", "optimize"):
            if key in row and not isinstance(row[key], bool):
                fail("DELIFT_INPUT_INVALID", row["name"], f"{key} must be boolean")
        sources = []
        for path in map(Path, paths):
            logical = path.relative_to(source).as_posix() if path.is_relative_to(source) else None
            sources.append(dict(path=str(path), logical=logical))
        result.append(dict(name=row["name"], files=sources, projects=projects,
                           references=sorted(set(_input_path(path, base) for path in _paths(row, "references"))),
                           defines=sorted(set(_paths(row, "defines"))), languageVersion=language, nullable=nullable,
                           allowUnsafe=row.get("allowUnsafe", False), checkOverflow=row.get("checkOverflow", False),
                           optimize=row.get("optimize", True)))

    # The edit scope must be fully assigned. Linked files could otherwise send an in-place write outside it.
    for path in source.rglob("*") if complete else ():
        if path.is_symlink():
            fail("DELIFT_SYMLINK", path, "Use a source tree without symbolic links")
        if path.is_file() and path.suffix.lower() == ".cs" and str(path) not in claimed:
            fail("DELIFT_INPUT_INVALID", path, "C# file is missing from the assembly manifest")
    framework = ([_input_path(path, base) for path in _paths(data, "frameworkReferences")]
                 if "frameworkReferences" in data else None)
    return result, framework


def _check_graph(assemblies):
    pending = {row["name"]: set(row["projects"]) for row in assemblies}
    result = []
    by_name = {row["name"]: row for row in assemblies}
    while pending:
        ready = sorted(name for name, projects in pending.items() if not projects)
        if not ready:
            fail("DELIFT_ASSEMBLY_CYCLE", ", ".join(pending), "Source assembly references contain a cycle")
        for name in ready:
            result.append(by_name[name])
            del pending[name]
        for projects in pending.values():
            projects.difference_update(ready)
    return result


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _verify_sources(source, rows):
    expected = {row["path"]: row["beforeSha256"] for row in rows}
    actual = set()
    for path in source.rglob("*"):
        if path.is_symlink():
            fail("DELIFT_INPUT_CHANGED", path, "Source now contains a symbolic link")
        if path.is_file() and path.suffix.lower() == ".cs":
            logical = path.relative_to(source).as_posix()
            if expected.get(logical) != _sha256(path):
                fail("DELIFT_INPUT_CHANGED", path, "Source changed since it was compiled")
            actual.add(logical)
    if actual != expected.keys():
        fail("DELIFT_INPUT_CHANGED", source, "A compiled source file is missing")


def _publish(source, destination, staged, rows, changed):
    for row in changed:
        if _sha256(staged / row["path"]) != row["afterSha256"]:
            fail("DELIFT_STAGING_CHANGED", row["path"], "Staged bytes differ from the compiled candidate")
    if destination != source:
        with tempfile.TemporaryDirectory(prefix=".grea-delift-", dir=destination.parent) as work:
            tree = Path(work) / "source"
            shutil.copytree(source, tree, symlinks=True)
            _verify_sources(tree, rows)
            for row in changed:
                _replace_file(tree / row["path"], staged / row["path"])
            publish_directory(tree, destination)
        return

    # Lock cooperating in-place runs on the same source and preserve the originals on a write error.
    lock_name = "grea-delift-" + hashlib.sha256(os.fsencode(source)).hexdigest() + ".lock"
    lock = Path(tempfile.gettempdir()) / lock_name
    lock.touch(exist_ok=True)
    with file_lock(lock):
        _verify_sources(source, rows)
        backups = staged.parent / "originals"
        for row in changed:
            path = backups / row["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / row["path"], path)
        applied = []
        try:
            for row in changed:
                path = row["path"]
                _replace_file(source / path, staged / path)
                applied.append(path)
        except OSError:
            for path in reversed(applied):
                _replace_file(source / path, backups / path)
            raise


def _replace_file(path, replacement):
    handle, name = tempfile.mkstemp(prefix=".grea-delift-", dir=path.parent)
    os.close(handle)
    try:
        shutil.copyfile(replacement, name)
        shutil.copymode(path if path.exists() else replacement, name)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def rewrite(source, manifest, report, *, output=None, in_place=False, dry_run=False, toolchain=None):
    return rewrite_source(source, manifest, report, output=output, in_place=in_place, dry_run=dry_run,
                          toolchain=toolchain)


def rewrite_source(source, manifest, report, *, output, in_place, dry_run, toolchain,
                   rules=None, name_map=None, helpers=(), complexity_limits=None):
    from grea.development.csharp import _resolve_toolchain, build_roslyn_tool
    from grea.development.rewrite.lifecycle import framework_references

    started = time.monotonic()
    source, manifest = Path(source).resolve(), Path(manifest).resolve()
    report = Path(report).resolve()
    if not source.is_dir():
        fail("DELIFT_INPUT_MISSING", source, "Expected a source directory")
    invalid_destination = (bool(output) == bool(in_place) and not dry_run if rules is None
                           else sum(map(bool, (output, in_place, dry_run))) != 1)
    if invalid_destination:
        fail("DELIFT_DESTINATION", source, "Choose a new output directory or explicit in-place application")
    destination = Path(output).resolve() if output else source
    if output and (Path(output).is_symlink() or destination.exists() or destination.is_relative_to(source)
                   or source.is_relative_to(destination)):
        fail("DELIFT_DESTINATION", destination, "Output must be a new directory outside the input tree")
    if report.is_relative_to(source) or (output and report.is_relative_to(destination)):
        fail("DELIFT_DESTINATION", report, "Report must be outside the input and output trees")
    if report == manifest:
        fail("DELIFT_DESTINATION", report, "Report must be separate from the compilation manifest")
    assemblies, framework = _inputs(source, manifest)
    read_only = set(framework or ())
    for assembly in assemblies:
        read_only.update(assembly["references"])
        read_only.update(row["path"] for row in assembly["files"])
    if str(report) in read_only:
        fail("DELIFT_DESTINATION", report, "Report must not overwrite a compilation input")
    if name_map is not None:
        name_map = Path(name_map).resolve()
        if (name_map in (report, manifest) or str(name_map) in read_only or name_map.is_relative_to(source)
                or (output and name_map.is_relative_to(destination))):
            fail("TIDY_DESTINATION", name_map, "Name map must be separate from the report and compilation inputs")
    assemblies = _check_graph(assemblies)
    chain = _resolve_toolchain(toolchain)
    targets = files("grea.development").joinpath("targets")
    code = targets.joinpath(HELPER).read_text(encoding="utf-8")
    extra = {name: targets.joinpath(name).read_text(encoding="utf-8") for name in helpers}
    temp, dll, identity = build_roslyn_tool(code, HELPER, chain, additional_sources=extra)
    try:
        work = Path(temp.name)
        staged = work / "staged"
        request = dict(assemblies=assemblies, staged=str(staged), work=str(work),
                       frameworkReferences=framework if framework is not None else framework_references(chain))
        if rules is not None:
            request["tidyRules"] = rules
            request["complexityLimits"] = complexity_limits
        (work / "input.json").write_text(json.dumps(request), encoding="utf-8", newline="\n")
        run = subprocess.run([chain["dotnet"], str(dll), str(work / "input.json"), str(work / "report.json")],
                             capture_output=True, text=True)
        if run.returncode:
            fail("TIDY_HELPER_FAILED" if rules is not None else "DELIFT_HELPER_FAILED", source, (run.stderr or run.stdout)[-6000:])
        result = json.loads((work / "report.json").read_text(encoding="utf-8"))
        rows = [f for a in result["assemblies"] for f in a["files"]]
        changed = [f for f in rows if f["changed"]]
        summaries = [{k: v for k, v in a.items() if k not in ("files", "diagnosticsBefore", "diagnosticsAfter")}
                     for a in result["assemblies"]]
        totals = Counter()
        skipped = Counter()
        for row in summaries:
            totals.update(row["counts"])
            skipped.update(row["skipped"])
        verified = all(a["compiledBefore"] and a["compiledAfter"] for a in summaries)
        summary = dict(status="ok" if verified else "blocked", dryRun=dry_run, source=str(source),
                       output=str(destination) if not dry_run and verified else None, report=str(report),
                       fileCount=len(rows), changedFiles=len(changed), counts=dict(totals), skipped=dict(skipped),
                       assemblies=summaries, compiler={"sdkVersion": chain["sdkVersion"],
                                                     "helperSha256": identity["helperSha256"],
                                                     "hashes": chain["hashes"]},
                       elapsedSeconds=round(time.monotonic() - started, 3))
        report.parent.mkdir(parents=True, exist_ok=True)
        receipt = dict(summary=summary, assemblies=result["assemblies"])
        if rules is not None:
            evidence = result["tidy"]
            summary.update(rules=rules, complexityLimits=complexity_limits, counts={rule: totals[rule] for rule in rules},
                           skippedByRule={rule: sum(count for key, count in skipped.items()
                                                    if key.startswith(rule + ":")) for rule in rules},
                           nameMap=str(name_map), nameMapCount=len(evidence["names"]))
            receipt["methodSamples"] = evidence["samples"]
            name_map.parent.mkdir(parents=True, exist_ok=True)
            name_map.write_text(json.dumps(dict(verified=verified, names=evidence["names"]),
                                           ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        output_report = json.dumps(receipt, ensure_ascii=False, indent=1) + "\n"
        if verified and not dry_run:
            destination.parent.mkdir(parents=True, exist_ok=True)
            _publish(source, destination, staged, rows, changed)
        report.write_text(output_report, encoding="utf-8", newline="\n")
        return summary
    finally:
        temp.cleanup()
