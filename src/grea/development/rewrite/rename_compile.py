"""Compile a proposed rename with both explicit delift-format profiles."""
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
import json
from pathlib import Path
import re
import subprocess

from grea.host.roslyn import build_helper, resolve_toolchain
from grea.kernel.errors import fail
from .delift import _check_graph, _inputs, _sha256
from .lifecycle import framework_references

PROFILES = ("Standalone", "Editor")
ERROR = re.compile(r"\berror [A-Z]+\d*:")


def profiles(source, entries):
    result = {}
    for entry in entries:
        name, sep, filename = entry.partition("=")
        if not sep or name not in PROFILES or name in result or not filename:
            fail("RENAME_COMPILATION", entry, "Provide each NAME=MANIFEST once (Standalone and Editor)")
        manifest = Path(filename).resolve()
        assemblies, framework = _inputs(source, manifest, complete=False)
        for assembly in assemblies:
            if any(char in assembly["name"] for char in '/\\:"\r\n\0') or assembly["name"] in {".", ".."}:
                fail("RENAME_COMPILATION", assembly["name"], "Expected a safe assembly name")
        result[name] = (manifest, _check_graph(assemblies), framework)
    if result.keys() != set(PROFILES):
        fail("RENAME_COMPILATION", source, "--apply requires both Standalone and Editor compilation manifests")
    return result


def argument(option, value):
    value = str(value)
    if any(char in value for char in '"\r\n\0'):
        fail("RENAME_COMPILATION", option, "Unsupported character in compiler argument")
    return f'{option}:"{value}"'


def compile_profile(profile, work, project, overlays, moved, chain, *, deleted=()):
    manifest, assemblies, framework = profile
    if framework is None:
        framework = framework_references(chain)
    work.mkdir()
    results = {}
    for assembly in assemblies:
        name = assembly["name"]
        blocked = [dep for dep in assembly["projects"] if not results[dep]["passed"]]
        if blocked:
            results[name] = dict(passed=False, blockedBy=blocked)
            continue
        src_paths = []
        for row in assembly["files"]:
            source = Path(row["path"])
            logical = source.relative_to(project).as_posix() if source.is_relative_to(project) else None
            if logical not in deleted:
                src_paths.append(overlays / moved[logical] if logical in moved else source)
        dll = work / f"{name}.dll"
        rsp = work / f"{name}.rsp"
        flags = ["/nologo", "/nostdlib+", "/target:library", argument("/out", dll),
                 argument("/langversion", assembly["languageVersion"]), argument("/nullable", assembly["nullable"])]
        for key, flag in (("allowUnsafe", "unsafe"), ("checkOverflow", "checked"), ("optimize", "optimize")):
            flags.append(f'/{flag}{"+" if assembly[key] else "-"}')
        if assembly["defines"]:
            flags.append(argument("/define", ";".join(assembly["defines"])))
        refs = set(framework) | set(assembly["references"]) | {str(work / f"{dep}.dll") for dep in assembly["projects"]}
        flags.extend(argument("/reference", path) for path in sorted(refs))
        for path in src_paths:
            if any(char in str(path) for char in '"\r\n\0'):
                fail("RENAME_COMPILATION", path, "Unsupported compiler source path")
            flags.append(f'"{path}"')
        rsp.write_text("\n".join(flags) + "\n", encoding="utf-8", newline="\n")
        run = subprocess.run([chain["dotnet"], chain["compiler"], "/noconfig", "@" + str(rsp)],
                             cwd=project, capture_output=True, encoding="utf-8", errors="replace")
        errors = [line for line in (run.stdout + run.stderr).splitlines() if ERROR.search(line)]
        results[name] = dict(passed=run.returncode == 0 and not errors and dll.is_file(),
                             exitCode=run.returncode, errors=errors, sources=len(src_paths),
                             outputTail=(run.stdout + run.stderr).splitlines()[-15:] if run.returncode else [])
    return dict(passed=all(row["passed"] for row in results.values()), assemblies=results,
                errors=sum(len(row.get("errors", ())) for row in results.values()),
                manifest=str(manifest), manifestSha256=_sha256(manifest),
                compiler={"path": chain["compiler"], "version": chain["sdkVersion"], "sha256": chain["hashes"]["csc"]})


def check(profiles_by_name, work, project, overlays, moved, toolchain, *, deleted=()):
    chain = resolve_toolchain(toolchain)
    with ThreadPoolExecutor(max_workers=len(PROFILES)) as workers:
        futures = {name: workers.submit(compile_profile, profiles_by_name[name], work / name,
                                        project, overlays, moved, chain, deleted=deleted) for name in PROFILES}
        return {name: future.result() for name, future in futures.items()}


def source_analysis(profiles_by_name, project, windows, toolchain, *, infer_paths=False):
    requested, issues = {}, []
    for window in windows:
        old, new = window["old"], window["new"]
        if window["needsReview"] or "typeName" not in old or old["typeName"] == new["typeName"]:
            continue
        path = old["typeSource"]
        row = dict(sourceFile=path, oldName=old["typeName"], newName=new["typeName"])
        if requested.setdefault(path, row) != row:
            issues.append(dict(code="TYPE_RENAME_DISAGREEMENT", path=path))
    if issues:
        return [], {}, issues, {}
    if not requested and not infer_paths:
        return [], {}, [], {}
    chain = resolve_toolchain(toolchain)
    targets = files("grea.development").joinpath("targets")
    primary, additional = "GreaRewriteDelift.cs", "GreaRewriteRenameTypes.cs"
    helpers = (additional, "GreaRewriteRenamePaths.cs", "GreaRewriteRenameNames.cs")
    temp, dll, _ = build_helper(chain, targets.joinpath(primary).read_text(encoding="utf-8"), primary,
                                additional_sources={name: targets.joinpath(name).read_text(encoding="utf-8")
                                                    for name in helpers})
    edits, moves, issues, matched, sites = [], {}, [], set(), {}
    try:
        work = Path(temp.name)
        for name in PROFILES:
            _, assemblies, framework = profiles_by_name[name]
            assemblies = [{**assembly, "files": [dict(path=row["path"],
                         logical=Path(row["path"]).relative_to(project).as_posix()
                         if Path(row["path"]).is_relative_to(project / "Assets") else None)
                         for row in assembly["files"]]} for assembly in assemblies]
            source = work / f"{name}.request.json"
            target = work / f"{name}.result.json"
            source.write_text(json.dumps(dict(assemblies=assemblies, work=str(work / name), windowTypes=list(requested.values()), inferPaths=infer_paths,
                                               frameworkReferences=framework if framework is not None else framework_references(chain))),
                              encoding="utf-8", newline="\n")
            run = subprocess.run([chain["dotnet"], str(dll), str(source), str(target)],
                                 capture_output=True, text=True)
            if run.returncode:
                fail("RENAME_TYPE_HELPER", name, (run.stderr or run.stdout)[-5000:])
            data = json.loads(target.read_bytes())
            edits.extend(data["edits"])
            for row in data.get("pathSites") or ():
                key = (row["path"], row["argumentStart"], row["argumentEnd"], row["method"], row["parameter"],
                       row["start"], row["end"], row["global"], tuple(row.get("nameRoles", ())))
                if row.get("receiverSource"):
                    receiver = Path(row["receiverSource"])
                    if receiver.is_relative_to(project):
                        receiver = receiver.relative_to(project)
                    row["receiverSource"] = receiver.as_posix() if receiver.is_relative_to("Assets") else None
                key = (*key, bool(row.get("writesGameObjectName")), row.get("receiverSource"),
                       row.get("receiverPath"), row.get("receiverResource"))
                sites.setdefault(key, dict(row, profiles=[]))["profiles"].append(name)
            for row in data["moves"]:
                path = row["path"]
                moves[path] = Path(path).with_name(row["name"] + ".cs").as_posix()
            matched.update(data["targets"])
            issues.extend(dict(profile=name, **issue) for issue in data["issues"])
    finally:
        temp.cleanup()
    issues.extend(dict(code="TYPE_PROFILE_MISSING", path=path) for path in sorted(requested.keys() - matched))
    return edits, moves, issues, sites
