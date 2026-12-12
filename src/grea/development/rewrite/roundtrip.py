"""Compile and stage a source-layout-preserving ILSpy round trip."""
import json
import os
import subprocess
import time
from collections import Counter
from fnmatch import fnmatchcase
from importlib.resources import files
from pathlib import Path

from grea.host.roslyn import build_helper, resolve_toolchain
from grea.kernel.errors import fail
from . import complexity
from .delift import _check_graph, _inputs, _publish, _sha256
from .lifecycle import framework_references

HELPER = "GreaRewriteRoundtrip.cs"
MEMBERS_HELPER = "GreaRoundtripMembers.cs"
ILSPY_VERSION = "9.1.0.7988"
MARKERS = ("greaStateValue", "greaAlias", "greaVar", "greaLocal", "greaSlot",
           "greaFrameWord", "goto grea", "unchecked((")
GAP_MARKERS = ("GreaGap", 'NotSupportedException("GREA', "GreaGapException")
DEFAULT_LOCAL_NAMES = "pdb-except-lifted"
LOCAL_NAMES = ("pdb", "generated", DEFAULT_LOCAL_NAMES)


def _decompiler():
    cache = Path(os.environ.get("NUGET_PACKAGES") or Path.home() / ".nuget/packages")
    dll = cache / "icsharpcode.decompiler" / ILSPY_VERSION / "lib/netstandard2.0/ICSharpCode.Decompiler.dll"
    if not dll.is_file():
        fail("ROUNDTRIP_DECOMPILER_MISSING", dll,
             f"Restore ICSharpCode.Decompiler {ILSPY_VERSION} to the local NuGet package cache")
    return dll.resolve()


def rewrite(source, manifest, report, *, output=None, in_place=False, dry_run=False, markers=None,
            local_names=DEFAULT_LOCAL_NAMES, exclude_assembly=(), exclude_glob=(), allow_errors_in=(),
            gap_markers=None, toolchain=None, max_expression_depth=complexity.DEFAULT_EXPRESSION_DEPTH,
            max_binary_chain=complexity.DEFAULT_BINARY_CHAIN, max_statement_depth=complexity.DEFAULT_STATEMENT_DEPTH):
    started = time.monotonic()
    source, manifest, report = (Path(p).resolve() for p in (source, manifest, report))
    if not source.is_dir():
        fail("ROUNDTRIP_INPUT_MISSING", source, "Expected a source directory")
    if sum((bool(output), bool(in_place), bool(dry_run))) != 1:
        fail("ROUNDTRIP_DESTINATION", source, "Choose exactly one of dry-run, output or in-place")
    destination = Path(output).resolve() if output else source
    if output and (Path(output).is_symlink() or destination.exists() or destination.is_relative_to(source)
                   or source.is_relative_to(destination)):
        fail("ROUNDTRIP_DESTINATION", destination, "Output must be a new directory outside the input tree")
    if report.is_relative_to(source) or (output and report.is_relative_to(destination)):
        fail("ROUNDTRIP_DESTINATION", report, "Report must be outside the source and output trees")

    markers = list(dict.fromkeys(MARKERS if markers is None else markers))
    if not markers or any(not marker for marker in markers):
        fail("ROUNDTRIP_MARKER", source, "Specify nonempty literal residue markers")
    gap_markers = list(dict.fromkeys(GAP_MARKERS if gap_markers is None else gap_markers))
    if not gap_markers or any(not marker for marker in gap_markers):
        fail("ROUNDTRIP_GAP_MARKER", source, "Specify nonempty literal gap markers")
    if local_names not in LOCAL_NAMES:
        fail("ROUNDTRIP_LOCAL_NAMES", source, "Choose pdb, generated or pdb-except-lifted")
    limits = complexity.request_limits(max_expression_depth, max_binary_chain, max_statement_depth)
    assemblies, framework = _inputs(source, manifest)
    assemblies = _check_graph(assemblies)
    readonly = {manifest, *map(Path, framework or ())}
    for assembly in assemblies:
        name = assembly["name"]
        if name in (".", "..") or any(c in name for c in '/\\:\0'):
            fail("ROUNDTRIP_ASSEMBLY_NAME", name, "Assembly name must be a plain file name")
        readonly.update(map(Path, assembly["references"]))
        for row in assembly["files"]:
            readonly.add(Path(row["path"]))
            path = row["logical"]
            if path is None:
                row["skip"] = "external_source"
            elif any(fnmatchcase(name, pattern) for pattern in exclude_assembly):
                row["skip"] = "excluded_assembly"
            elif any(fnmatchcase(path, pattern) for pattern in exclude_glob):
                row["skip"] = "excluded_path"
            row["allowGap"] = path is not None and any(fnmatchcase(path, pattern) for pattern in allow_errors_in)
    if report in readonly:
        fail("ROUNDTRIP_DESTINATION", report, "Report must not overwrite a compilation input")

    chain = resolve_toolchain(toolchain)
    decompiler = _decompiler()
    targets = files("grea.development").joinpath("targets")
    code = targets.joinpath(HELPER).read_text(encoding="utf-8")
    additional = {name: targets.joinpath(name).read_text(encoding="utf-8")
                  for name in (MEMBERS_HELPER, complexity.HELPER)}
    temp, dll, identity = build_helper(chain, code, HELPER,
                                       additional_sources=additional, references=[decompiler])
    try:
        work = Path(temp.name)
        staged = work / "staged"
        request = dict(assemblies=assemblies, staged=str(staged), work=str(work), markers=markers, localNames=local_names,
                       gapMarkers=gap_markers, complexityLimits=limits,
                       frameworkReferences=framework if framework is not None else framework_references(chain))
        (work / "request.json").write_text(json.dumps(request), encoding="utf-8", newline="\n")
        run = subprocess.run([chain["dotnet"], str(dll), str(work / "request.json"), str(work / "result.json")],
                             capture_output=True, text=True)
        if run.returncode:
            fail("ROUNDTRIP_HELPER_FAILED", source, (run.stderr or run.stdout)[-6000:])
        result = json.loads((work / "result.json").read_text(encoding="utf-8"))
        rows = [row for assembly in result["assemblies"] for row in assembly["files"]
                if row["reason"] != "external_source"]
        changed = [row for row in rows if row["changed"]]
        member_counts = Counter(member["action"] for row in rows for member in (row.get("members") or ()))
        summaries = []
        for assembly in result["assemblies"]:
            summary = {key: value for key, value in assembly.items()
                       if key not in ("files", "diagnosticsBefore", "diagnosticsAfter", "newErrors", "typeMismatches")}
            files_in_scope = [row for row in assembly["files"] if row["reason"] != "external_source"]
            summary.update(fileCount=len(files_in_scope),
                           changedFiles=sum(row["changed"] for row in files_in_scope),
                           skipped=dict(Counter(row["reason"] for row in files_in_scope if not row["changed"])),
                           errorCountBefore=len(assembly["diagnosticsBefore"]),
                           errorCountAfter=len(assembly["diagnosticsAfter"]),
                           typeMismatchCount=len(assembly["typeMismatches"]))
            summaries.append(summary)
        verified = all(a["verified"] for a in summaries)
        skipped = Counter(row["reason"] for row in rows if not row["changed"])
        summary = dict(status="ok" if verified else "blocked", dryRun=dry_run, source=str(source),
                       output=None, report=str(report), fileCount=len(rows), changedFiles=len(changed),
                       skipped=dict(skipped), markers=markers, gapMarkers=gap_markers, members=dict(member_counts),
                       localNames=local_names, complexityLimits=limits, assemblies=summaries,
                       compiler={"sdkVersion": chain["sdkVersion"], "hashes": chain["hashes"],
                                 "helperSha256": identity["helperSha256"]},
                       decompiler={"version": ILSPY_VERSION, "sha256": _sha256(decompiler)})
        report.parent.mkdir(parents=True, exist_ok=True)
        if verified and not dry_run:
            destination.parent.mkdir(parents=True, exist_ok=True)
            _publish(source, destination, staged, rows, changed)
            summary["output"] = str(destination)
        summary["elapsedSeconds"] = round(time.monotonic() - started, 3)
        report.write_text(json.dumps(dict(summary=summary, **result), ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8", newline="\n")
        return summary
    finally:
        temp.cleanup()
