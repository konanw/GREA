"""Plan, compile, and optionally publish a new Unity project with layer moves."""
from collections import defaultdict
from copy import deepcopy
import gzip
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from grea.common import GreaError
from grea.host.files import publish_directory
from grea.host.roslyn import build_helper, file_sha256, resolve_toolchain, short_output
from grea.kernel.errors import DevelopmentError, fail
from grea.kernel.io import sha, write_json

from . import layer_assets, layer_imports, layer_plan, layer_transforms
from .delift import HELPER, _check_graph, _inputs
from .lifecycle import framework_references

LAYER_HELPER = "GreaRewriteLayerMove.cs"
TRANSFORM_HELPER = "GreaLayerTransforms.cs"


def _write_plan(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".grea-layer-plan-", dir=path.parent) as folder:
        staged = Path(folder) / "plan.json"
        write_json(staged, value)
        os.replace(staged, path)


def _write_coupling(path, project, baseline):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".grea-layer-coupling-", dir=path.parent) as folder:
        staged = Path(folder) / "coupling.jsonl.gz"
        with gzip.open(staged, "wt", encoding="utf-8", compresslevel=3, newline="\n") as stream:
            def write(row):
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

            write(dict(schema="grea-rewrite-layer-coupling/1", project=str(project)))
            for profile, result in baseline.items():
                for assembly in result["assemblies"]:
                    imports = {file["path"]: file["edits"] for file in assembly["imports"]}
                    for file in assembly["files"]:
                        write(dict(profile=profile, assembly=assembly["name"], path=file["path"],
                                   sha256=file["sha256"], types=file["types"], uses=file.pop("coupling"),
                                   unusedEngineImports=imports.get(file["path"], [])))
        os.replace(staged, path)


def _profile(project, manifest, platform, layout, rules, chain):
    rows, framework = _inputs(project, manifest, complete=False, allow_empty=True)
    active = {}
    listed = set()
    for row in rows:
        name = row["name"]
        if name not in layout.graph:
            fail("LAYER_PROFILE", manifest, f"Unknown Unity assembly {name}")
        seen_editor = "UNITY_EDITOR" in row["defines"]
        if seen_editor != (platform == "Editor"):
            fail("LAYER_PROFILE", manifest, f"Incorrect UNITY_EDITOR define for {name} in {platform}")
        active[name] = row
        for source in row["files"]:
            path = source["logical"]
            if path is not None and layout.owner(path) != name:
                fail("LAYER_OWNERSHIP", path, f"Manifest names {name}; Unity scope is {layout.owner(path)}")
            listed.add(path)
    missing_targets = set(rules.layers.values()) - active.keys()
    if missing_targets:
        fail("LAYER_PROFILE", manifest, "Add rows for every destination, including empty asmdefs: "
             + ", ".join(sorted(missing_targets)))

    base_defines = set(active.get("Assembly-CSharp", rows[0])["defines"])
    for path in sorted((project / "Assets").rglob("*.cs")):
        logical = path.relative_to(project).as_posix()
        owner = layout.owner(logical)
        if owner is None:
            fail("LAYER_OWNERSHIP", logical, "Script is under an unresolved asmref")
        row = active.get(owner)
        definition = layout.definitions.get(owner, (None, {}))[1]
        include = definition.get("includePlatforms", [])
        exclude = definition.get("excludePlatforms", [])
        defines = set(row["defines"]) if row else base_defines
        enabled = (not layout.editor_only(owner) or platform == "Editor") and (not include or platform in include)
        enabled = enabled and platform not in exclude and all(
            any((entry[1:] not in defines if entry.startswith("!") else entry in defines)
                for entry in (term.strip() for term in clause.split("||")))
            for clause in definition.get("defineConstraints", []))
        if enabled != (logical in listed):
            outcome = "missing from" if enabled else "unexpectedly present in"
            fail("LAYER_PROFILE", manifest, f"{logical} is {outcome} {platform} compilation")
    return active, framework if framework is not None else framework_references(chain)


def _invoke(chain, dll, directory, assemblies, framework, *, analyse, coupling=False, imports=False, transform=None, split_files=None):
    directory.mkdir()
    request, result = directory / "input.json", directory / "result.json"
    write_json(request, dict(assemblies=_check_graph(assemblies.values()), frameworkReferences=framework,
                             work=str(directory / "emit"), analyse=analyse, coupling=coupling, imports=imports,
                             transform=transform, splitFiles=split_files))
    run = subprocess.run([chain["dotnet"], str(dll), str(request), str(result), "layer-move"],
                         capture_output=True, text=True)
    if run.returncode:
        diagnostic = run.stderr or run.stdout
        first = "\n".join(diagnostic.splitlines()[:8])
        fail("LAYER_HELPER", request, first[:2500] + "\n" + short_output(diagnostic))
    return layer_plan.read_json(result)


def _plan(project, layout, rules, profiles, baseline, by_path, by_guid, used, *, share_values=False):
    scripts, declarations, edges, groups = layer_plan.inventory(baseline)
    unknown = rules.overrides.keys() - declarations.keys()
    if unknown or any(scripts[min(declarations[key])].owner not in rules.sources for key in rules.overrides):
        fail("LAYER_OVERRIDES", project, "Override keys must belong to source assemblies: " + ", ".join(sorted(unknown)))
    global_using = defaultdict(set)
    for script in scripts.values():
        for name, row in script.profiles.items():
            if "global_using" in row["barriers"]:
                global_using[name].add(script.owner)
        if script.owner not in rules.sources:
            script.reason = "outside_source_assemblies"
            continue
    for script in scripts.values():
        if script.owner in rules.sources:
            guid = by_path.get(script.path)
            script.reason, script.detail = layer_plan.choose(
                script, layout, rules, profiles, guid, by_guid.get(guid) == [script.path], used[guid], global_using)
    shared = layer_plan.shared_values(scripts, declarations, edges, rules) if share_values else set()
    for key in sorted(shared):
        for path in declarations[key]:
            script = scripts[path]
            guid = by_path.get(path)
            script.target = script.destination = ""
            script.reason, script.detail = layer_plan.choose(
                script, layout, rules, profiles, guid, by_guid.get(guid) == [path], used[guid], global_using, shared)
    for group in groups.values():
        moving = {scripts[path].target for path in group if scripts[path].target}
        if moving and (len(moving) != 1 or any(not scripts[path].target for path in group)):
            for path in group:
                script = scripts[path]
                if script.target:
                    script.target = script.destination = ""
                    script.reason = "inseparable_group"
                    script.detail = group[0]

    return scripts, declarations, edges, groups, shared


def _stage_moves(project, work, scripts, types, by_path, by_guid):
    moves, redirects = [], defaultdict(dict)
    for row in types:
        if row["decision"] != "move":
            continue
        key = row["id"]
        parts = [(path, part) for path in row["files"] for part in scripts[path].declarations[key].values()]
        if not any(part["unityObject"] or part["serializable"] for _, part in parts):
            continue
        # Single declaration for a partial type. The exact byte offsets are Roslyn source spans.
        path, part = min(parts, key=lambda item: (item[0], item[1]["offset"]))
        redirects[path][part["offset"]] = (key, row["fromAssembly"])

    for path, script in sorted(scripts.items()):
        if not script.target:
            continue
        raw = (project / path).read_bytes()
        expected = {row["sha256"] for row in script.profiles.values()}
        if expected != {sha(raw)}:
            fail("LAYER_INPUT_CHANGED", path, "Source no longer matches both semantic inputs")
        guid = by_path[path]
        if by_guid[guid] != [path]:
            fail("LAYER_SCRIPT_GUID", path, f"MonoScript GUID {guid} is ambiguous")
        offset_bom = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
        for offset, (_, owner) in sorted(redirects[path].items(), reverse=True):
            at = offset + offset_bom
            attribute = ("[global::UnityEngine.Scripting.APIUpdating.MovedFrom(true, "
                         f"sourceAssembly: {json.dumps(owner, ensure_ascii=False)})] ").encode()
            raw = raw[:at] + attribute + raw[at:]
        staged = work / script.destination
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(raw)
        moves.append(dict(source=path, to=script.destination, fromAssembly=script.owner, assembly=script.target,
                          guid=guid, sha256=sha(raw), metaSha256=file_sha256(project / (path + ".meta")),
                          beforeSha256=next(iter(expected)),
                          movedFrom=sorted(key for key, _ in redirects[path].values())))
    return moves


def _compile_candidate(chain, dll, work, profiles, frameworks, moves, additions, baseline, attempt):
    by_source = {row["source"]: row for row in moves}
    results = {}
    for profile, active in profiles.items():
        if not all(row["success"] for row in baseline[profile]["assemblies"]):
            results[profile] = dict(status="baseline_failed", assemblies=[])
            continue
        if not moves:
            results[profile] = dict(status="ok", assemblies=baseline[profile]["assemblies"])
            continue
        candidate = deepcopy(active)
        for name, row in active.items():
            kept = []
            for source in row["files"]:
                change = by_source.get(source["logical"])
                if change:
                    destination = change["to"]
                    candidate[change["assembly"]]["files"].append(dict(path=str(work / "stage" / destination),
                                                                       logical=destination))
                else:
                    kept.append(source)
            # Preserve moved sources already queued from a different assembly.
            incoming = candidate[name]["files"][len(row["files"]):]
            candidate[name]["files"] = kept + incoming

        for name, dependency in additions:
            if name in candidate and dependency in candidate and dependency not in candidate[name]["projects"]:
                candidate[name]["projects"].append(dependency)
        result = _invoke(chain, dll, work / f"{profile}-candidate-{attempt}", candidate, frameworks[profile], analyse=False)
        results[profile] = dict(status="ok" if all(row["success"] for row in result["assemblies"]) else "blocked",
                                assemblies=result["assemblies"])
    return results


def _retain_compile_failures(scripts, edges, trial):
    """Use concrete compiler errors to keep the implicated groups together in their old assembly."""
    moved = {script.destination: script for script in scripts.values() if script.target}
    rejected = {}
    for profile, result in trial.items():
        for assembly in result["assemblies"]:
            for error in assembly["errors"]:
                if error["id"] == "DEPENDENCY_FAILED":
                    continue
                path = error["path"]
                if path in moved:
                    affected = [moved[path]]
                else:
                    affected = [scripts[target] for _, target in edges.get((profile, path), ())
                                if target and scripts[target].target]
                    if not affected:
                        # Namespace changes and assembly diagnostics may lack a specific moved type.
                        name = assembly["name"]
                        affected = [script for script in moved.values() if name in (script.owner, script.target)]
                for script in affected:
                    rejected.setdefault(script.group[0], (script.group, profile, error))

    for group, profile, error in rejected.values():
        for path in group:
            script = scripts[path]
            script.target = script.destination = ""
            script.reason = "candidate_compile_error"
            script.detail = f'{profile}: {error["id"]} {error["message"]} ({error["path"]}:{error["line"]})'
    return sorted(rejected)


def _report_compile(results):
    return {profile: dict(status=result.get("status", "ok" if all(a["success"] for a in result["assemblies"]) else "blocked"),
                          errors=sum(len(a["errors"]) for a in result["assemblies"]),
                          assemblies=[{key: row[key] for key in ("name", "success", "errors")}
                                      for row in result["assemblies"]])
            for profile, result in results.items()}


def _copy(source, target):
    # Use APFS clones when possible, with the platform-independent file copy as fallback.
    if sys.platform == "darwin":
        command = ["/bin/cp", "-c", "-p", str(source), str(target)]
        # Clone the large payloads without introducing one subprocess per ordinary source file.
        if Path(source).stat().st_size >= 1024 * 1024 and subprocess.run(command, capture_output=True).returncode == 0:
            return target
    return shutil.copy2(source, target)


def _copy_project(project, candidate):
    transient = {"Library", "Temp", "Logs", "obj", ".git", "UserSettings"}
    shutil.copytree(project, candidate, symlinks=True, copy_function=_copy,
                    ignore=lambda path, names: transient.intersection(names) if Path(path) == project else {".git"} & set(names))
    if (project / "Library/PackageCache").is_dir():
        shutil.copytree(project / "Library/PackageCache", candidate / "Library/PackageCache",
                        symlinks=True, copy_function=_copy)


def _publish(project, target, stage, moves, additions, layout, rules, scripts, accepted_baseline):
    with tempfile.TemporaryDirectory(prefix=".grea-layer-", dir=target.parent) as folder:
        candidate = Path(folder) / "project"
        _copy_project(project, candidate)
        before_layout = layer_plan.Layout(candidate)
        if before_layout.graph != layout.graph:
            raise ValueError("Assembly references changed since the dependency check")
        for path, script in scripts.items():
            if Path(path).is_absolute():
                continue
            if file_sha256(candidate / path) != next(iter(script.profiles.values()))["sha256"]:
                fail("LAYER_INPUT_CHANGED", path, "Copied source differs from compiled input")

        for move in moves:
            old, new = candidate / move["source"], candidate / move["to"]
            old_meta, new_meta = Path(str(old) + ".meta"), Path(str(new) + ".meta")
            if new.exists() or new_meta.exists() or file_sha256(old_meta) != move["metaSha256"]:
                fail("LAYER_INPUT_CHANGED", old, "Source meta or destination changed during staging")
            if file_sha256(stage / move["to"]) != move["sha256"]:
                fail("LAYER_INPUT_CHANGED", new, "The staged file differs from the compiled candidate")
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(stage / move["to"], new)
            shutil.copymode(old, new)
            old_meta.rename(new_meta)
            old.unlink()

        references = defaultdict(list)
        for owner, dependency in additions:
            if owner not in layer_plan.PREDEFINED:
                references[owner].append(dependency)
        for owner, dependencies in references.items():
            path, original = layout.definitions[owner]
            data = deepcopy(original)
            refs = data.setdefault("references", [])
            # Preserve each existing reference and follow the asmdef's reference format.
            guid_style = any(ref.startswith("GUID:") for ref in refs)
            by_name = {name: guid for guid, name in layout.by_guid.items()}
            existing = {layout.resolve(ref) for ref in refs}
            refs.extend("GUID:" + by_name[name] if guid_style and name in by_name else name
                        for name in dependencies if name not in existing)
            write_json(candidate / path, data)

        checked_layout = layer_plan.Layout(candidate)
        _, by_guid = layer_assets.metas(checked_layout)
        audit, _ = layer_assets.references(checked_layout, by_guid, {row["guid"] for row in moves},
                                          baseline=accepted_baseline)
        layer_assets.verify_pairs(by_guid, moves)
        if audit["status"] != "ok":
            return audit
        if any(checked_layout.owner(row["to"]) != row["assembly"] for row in moves):
            fail("LAYER_PUBLICATION_CHECK", candidate, "Copied Unity assets or assembly ownership failed readback")
        problems = layer_plan.graph_problems({name: deps & checked_layout.graph.keys()
                                              for name, deps in checked_layout.graph.items()}, checked_layout, rules)
        if problems:
            fail("LAYER_PUBLICATION_CHECK", candidate, "\n".join(problems))
        try:
            publish_directory(candidate, target)
        except GreaError as error:
            fail("LAYER_PUBLICATION_FAILED", target, str(error))
        return audit


def rewrite(project, standalone, editor, config, plan, *, platform, overrides=None, script_baseline=None,
            output=None, toolchain=None, preserve_dependencies=False, coupling_evidence=None, transforms=None,
            _transformed=None):
    project = Path(project).resolve()
    plan = Path(plan).resolve()
    inputs = [Path(path).resolve() for path in (standalone, editor, config)]
    overrides = Path(overrides).resolve() if overrides else None
    script_baseline = Path(script_baseline).resolve() if script_baseline else None
    evidence = Path(coupling_evidence).resolve() if coupling_evidence else None
    transforms = Path(transforms).resolve() if transforms else None
    target = Path(output).resolve() if output else None
    if not (project / "Assets").is_dir():
        fail("LAYER_PROJECT", project, "A Unity project with an Assets directory is required")
    if target and (target.exists() or Path(output).is_symlink() or target.is_relative_to(project)
                   or project.is_relative_to(target) or plan.is_relative_to(target)):
        fail("LAYER_OUTPUT", target, "Choose a new directory separate from the project and plan")
    reports = (plan, evidence) if evidence else (plan,)
    for report in reports:
        if (report.is_relative_to(project) or report in (*inputs, overrides, script_baseline, transforms)
                or target and report.is_relative_to(target)):
            fail("LAYER_OUTPUT", report, "Reports must be separate from the project, output and input files")
    if evidence and (evidence.is_relative_to(plan) or plan.is_relative_to(evidence)):
        fail("LAYER_OUTPUT", evidence, "Coupling evidence and plan must be separate files")

    baseline_keys = set()
    if script_baseline:
        try:
            baseline_keys = layer_assets.baseline_keys(layer_plan.read_json(script_baseline))
        except ValueError as error:
            fail("LAYER_SCRIPT_BASELINE", script_baseline, str(error))
    layout = layer_plan.Layout(project)
    rules = layer_plan.Rules.load(inputs[2], overrides, layout)
    transform_config = layer_transforms.options(transforms, rules) if transforms else None
    for scope in layout.roots:
        if any(path.is_symlink() for path in scope.rglob("*")):
            fail("LAYER_PROJECT", scope, "Use a Unity asset tree without symbolic links")
    chain = resolve_toolchain(toolchain)
    profiles, frameworks = {}, {}
    for name, manifest, profile in zip(("Standalone", "Editor"), inputs, (platform, "Editor")):
        profiles[name], frameworks[name] = _profile(project, manifest, profile, layout, rules, chain)
    for name, rows in profiles.items():
        readonly = {path for row in rows.values() for path in row["references"]}
        readonly.update(frameworks[name])
        readonly.update(source["path"] for row in rows.values() for source in row["files"])
        for report in reports:
            if str(report) in readonly:
                fail("LAYER_OUTPUT", report, "Report would replace a compilation input")

    sources = files("grea.development").joinpath("targets")
    temp, dll, identity = build_helper(chain, sources.joinpath(HELPER).read_text(encoding="utf-8"), HELPER,
                                      additional_sources={name: sources.joinpath(name).read_text(encoding="utf-8")
                                                          for name in (LAYER_HELPER, TRANSFORM_HELPER)})
    with temp, tempfile.TemporaryDirectory(prefix="grea-layer-") as folder:
        work = Path(folder)
        if transform_config:
            return _rewrite_transforms(project, plan, inputs[2], platform, target, evidence,
                                       preserve_dependencies, layout, rules, baseline_keys, chain, dll, work,
                                       profiles, frameworks, transform_config)
        baseline = {}
        for profile, rows in profiles.items():
            result = _invoke(chain, dll, work / f"{profile}-baseline", rows, frameworks[profile], analyse=True,
                             coupling=bool(evidence))
            for assembly in result["assemblies"]:
                rows[assembly["name"]]["external"] = set(assembly["externalNames"])
            baseline[profile] = result
        if evidence:
            _write_coupling(evidence, project, baseline)
        # The additional external identity set is for dependency planning only.
        by_path, by_guid = layer_assets.metas(layout)
        assets, used = layer_assets.references(layout, by_guid, baseline=baseline_keys)
        scripts, type_index, edges, groups, shared = _plan(
            project, layout, rules, profiles, baseline, by_path, by_guid, used,
            share_values=bool(_transformed and _transformed["shareValues"]))
        preferred = {path for key in shared for path in type_index[key]}
        candidate_profiles = {profile: {name: {k: v for k, v in row.items() if k != "external"}
                                        for name, row in rows.items()} for profile, rows in profiles.items()}
        retries = []
        while True:
            graph, additions = layer_plan.resolve_moves(scripts, groups, edges, profiles, layout, rules,
                                                        preserve_dependencies=preserve_dependencies, preferred=preferred)
            type_rows, stats = layer_plan.type_receipt(scripts, type_index, rules)
            moves = _stage_moves(project, work / "stage", scripts, type_rows, by_path, by_guid)
            after = _compile_candidate(chain, dll, work, candidate_profiles, frameworks, moves, additions, baseline,
                                       len(retries))
            rejected = _retain_compile_failures(scripts, edges, after)
            if not rejected:
                break
            retries.append(dict(retainedGroups=rejected, compilation=_report_compile(after)))
        problems = layer_plan.graph_problems(graph, layout, rules)
        assets["counts"]["movedPointers"] = sum(used[row["guid"]] for row in moves)
        before_summary, after_summary = _report_compile(baseline), _report_compile(after)
        ok = not problems and assets["status"] == "ok" and all(row["status"] == "ok" for row in after_summary.values())
        publication = "not_requested" if target is None else "pending" if ok else "blocked"
        result = dict(schema=layer_plan.SCHEMA, status="ok" if ok else "blocked", project=str(project), dryRun=not target,
                      output=None, publication=publication, overrides=rules.overrides, summary=stats, types=type_rows, moves=moves,
                      identityStrategy="MovedFrom source assembly plus unchanged MonoScript GUID/fileID",
                      compilation=dict(baseline=before_summary, candidate=after_summary, retries=retries, toolchain=identity),
                      dependencies=dict(status="blocked" if problems else "ok", problems=problems,
                                        addedReferences=[dict(assembly=name, reference=dep) for name, dep in additions]),
                      serialization=assets)
        if _transformed:
            result["project"] = _transformed["project"]
            _transformed["sharedValues"] = [row["id"] for row in type_rows if row["id"] in shared]
            domain = rules.layers.get("Domain")
            numeric = [row for row in _transformed["numeric"]
                       if row["decision"] == "merge" and row["assembly"] == domain]
            if numeric:
                counts = stats["layers"]["Domain"]
                counts["movedTypes"] += len(numeric)
                counts["movedLines"] += sum(row["lines"] for row in numeric)
                stats["movedTypes"] += len(numeric)
            result["transforms"] = _transformed
        if preserve_dependencies:
            result["preserveDependencies"] = True
        if evidence:
            result["couplingEvidence"] = str(evidence)
        _write_plan(plan, result)
        if target and ok:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                accepted_baseline = {tuple(row[field] for field in layer_assets.BASELINE_FIELDS)
                                     for row in assets["knownBaselineProblems"]}
                outcome = _publish(project, target, work / "stage", moves, additions, layout, rules, scripts,
                                   accepted_baseline)
            except (DevelopmentError, OSError, ValueError) as error:
                result.update(status="blocked", publication="blocked", publicationError=str(error))
                _write_plan(plan, result)
                raise
            result["publicationReadback"] = outcome
            if outcome["status"] == "ok":
                result.update(output=str(target), publication="published")
            else:
                result.update(status="blocked", publication="blocked")
            _write_plan(plan, result)
    return dict(status=result["status"], report=str(plan), output=result["output"], summary=stats,
                compilation={name: row["status"] for name, row in after_summary.items()},
                dependencies=result["dependencies"]["status"],
                serialization=result.get("publicationReadback", assets)["status"])


def _rewrite_transforms(project, plan, config, platform, target, evidence, preserve_dependencies,
                        layout, rules, baseline_keys, chain, dll, work, profiles, frameworks, settings):
    """Run both semantic proofs before staging. The regular publisher verifies the transformed project."""
    baseline = {}
    for profile, rows in profiles.items():
        transform = dict(settings, frameworkReferences=frameworks[profile])
        baseline[profile] = _invoke(chain, dll, work / f"{profile}-transform", rows, frameworks[profile],
                                    analyse=False, transform=transform)
    by_path, by_guid = layer_assets.metas(layout)
    assets, used = layer_assets.references(layout, by_guid, baseline=baseline_keys)
    before = _report_compile(baseline)
    proof = dict(project=str(project), inputCompilation=before, inputSerialization=assets,
                 shareValues=settings["shareValues"])

    def blocked(problems, compilation):
        _write_plan(plan, dict(schema=layer_plan.SCHEMA, status="blocked", project=str(project), output=None,
                               publication="blocked" if target else "not_requested", transforms=proof,
                               compilation=dict(baseline=before, candidate=compilation), serialization=assets,
                               dependencies=dict(status="blocked" if problems else "ok", problems=problems)))
        return dict(status="blocked", report=str(plan), output=None)

    if assets["status"] != "ok" or any(row["status"] != "ok" for row in before.values()):
        return blocked([], {})
    staged = work / "transformed"
    _copy_project(project, staged)
    try:
        active, split_files, changes = layer_transforms.stage(
            staged, [result["transform"] for result in baseline.values()], layout, rules, profiles, settings,
            by_path, by_guid, used)
    except ValueError as error:
        fail("LAYER_TRANSFORMS", project, str(error))
    proof.update(changes)
    prepared = layer_plan.Layout(staged)
    graph = {name: deps & prepared.graph.keys() for name, deps in prepared.graph.items()}
    for rows in active.values():
        for name, row in rows.items():
            graph[name].update(row["projects"])
    problems = layer_plan.graph_problems(graph, prepared, rules)
    if problems:
        return blocked(problems, {})

    if split_files:
        # Remove ordinary imports from split data only when both staged compilations prove them unused.
        candidates = {profile: _invoke(chain, dll, work / f"{profile}-split-imports", rows, frameworks[profile],
                                       analyse=False, split_files=split_files)
                      for profile, rows in active.items()}
        compiled = _report_compile(candidates)
        if any(row["status"] != "ok" for row in compiled.values()):
            return blocked([], compiled)
        for row in layer_imports.common_edits(*candidates.values()):
            if row["path"] in split_files:
                path = staged / row["path"]
                path.write_bytes(layer_imports.apply_edits(path.read_bytes(), row))

    # Preserve the old assembly for each generated codec, including codecs with empty method bodies.
    fixed = dict(rules.overrides)
    for row in changes["codecs"]:
        if row["decision"] == "split":
            assembly = row["id"].split("::", 1)[0]
            fixed[assembly + "::" + row["codec"].removeprefix("global::").replace("@", "")] = None
    for row in changes["numeric"]:
        if row["decision"] == "merge" and row["assembly"] in rules.sources:
            fixed[row["assembly"] + "::" + row["name"]] = None
    accepted = work / "script-baseline.json"
    approved = [{field: row[field] for field in layer_assets.BASELINE_FIELDS}
                for row in assets["knownBaselineProblems"]]
    write_json(accepted, dict(unresolvedScripts=approved))
    overrides = work / "overrides.json"
    write_json(overrides, dict(overrides=fixed))
    manifests = []
    for profile, rows in active.items():
        path = work / f"transformed-{profile}.json"
        layer_transforms.manifest(path, rows, frameworks[profile])
        manifests.append(path)
    return rewrite(staged, *manifests, config, plan, platform=platform, overrides=overrides,
                   script_baseline=accepted, output=target, toolchain=chain["dotnet"],
                   preserve_dependencies=preserve_dependencies, coupling_evidence=evidence, _transformed=proof)
