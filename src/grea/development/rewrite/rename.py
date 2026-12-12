"""Plan and gate a coordinated Unity window, node, source and QA rename."""
from collections import Counter, defaultdict
from contextlib import ExitStack
from copy import copy, deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from grea.development.transaction_fs import atomic, lock
from grea.kernel.errors import fail
from . import rename_compile, rename_names, rename_navigation, rename_path_audit, rename_runtime
from .rename_assets import CLONE, folded, read_asset, matches
from .rename_code import utf16_offsets
from .rename_inventory import Inventory, source_text
from .rename_review import review_gate
from .rename_scenarios import digest, json_value, scenario_inputs, selector_rows, steps


def write_json(path, document):
    atomic(path, (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def unpack_pointer(document, pointer):
    fields = [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]
    for field in fields[:-1]:
        document = document[int(field) if isinstance(document, list) else field]
    return document, int(fields[-1]) if isinstance(document, list) else fields[-1]


def patch_text(raw, edits, path):
    text = source_text(raw)
    stop = len(text)
    chunks = []
    for start, end, old, new in sorted(set(edits), reverse=True):
        if not 0 <= start <= end <= stop or text[start:end] != old:
            fail("RENAME_EDIT_DRIFT", path, f"Conflicting or stale edit at offsets {start}:{end}")
        chunks.extend((text[end:stop], new))
        stop = start
    chunks.append(text[:stop])
    return (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + "".join(reversed(chunks)).encode("utf-8")


def stage(inventory, scenarios, type_rows, type_moves, navigation_edits):
    project_edits, moves = defaultdict(list), {}
    changes = Counter()
    for row in inventory.windows.values():
        if row["needsReview"]:
            continue
        old, new = row["old"], row["new"]
        if old["prefabPath"] != new["prefabPath"]:
            moves[old["prefabPath"]] = new["prefabPath"]
            moves[old["prefabPath"] + ".meta"] = new["prefabPath"] + ".meta"
            changes["prefabs"] += 1
        changes["windowIds"] += old["windowName"] != new["windowName"]
        changes["resourceKeys"] += old["contentKey"] != new["contentKey"]

    for path, asset in inventory.assets.items():
        changed = [(node, inventory.new_names[path, node.file_id]) for node in asset.nodes.values()
                   if (path, node.file_id) in inventory.new_names and inventory.new_names[path, node.file_id] != node.name]
        if changed:
            text = source_text(inventory.read(path))
            for node, new in changed:
                start, end = node.span
                project_edits[path].append((start, end, text[start:end], new))
            changes["sceneNodes" if path.endswith(".unity") else "prefabNodes"] += len(changed)

    for row in inventory.references:
        if row["needsReview"] or (row["old"] == row["new"] and "replacementExpression" not in row):
            continue
        path = row["sourceFile"]
        start, end = row["span"]
        replacement = row.get("replacementExpression", json.dumps(row["new"], ensure_ascii=True))
        project_edits[path].append((start, end, row["token"], replacement))
        changes["codeReferenceSites"] += 1
    for row in inventory.serialized_refs:
        if row["new"] != row["old"]:
            start, end = row["span"]
            kind = row.get("kind")
            scalar = row["new"] if kind == "serializedPathHash" else json.dumps(row["new"], ensure_ascii=True)
            project_edits[row["assetPath"]].append((start, end, row["token"], scalar))
            changes["serializedPaths" if kind in {"serializedPath", "serializedPathHash"} else "serializedKeys"] += 1
    for path, rows in group(type_rows, "path").items():
        offsets = utf16_offsets(source_text(inventory.read(path)))
        for row in rows:
            project_edits[path].append((offsets[row["start"]], offsets[row["end"]], row["old"], row["new"]))
        changes["typeSymbolEdits"] += len({(r["start"], r["end"], r["new"]) for r in rows})
    for path, target in type_moves.items():
        for suffix in ("", ".meta"):
            moves[path + suffix] = target + suffix
    changes["scriptFiles"] = len(type_moves)
    if navigation_edits:
        project_edits[inventory.navigation_source].extend(navigation_edits)
        changes["navigationEdits"] = len(navigation_edits)

    documents = {path: deepcopy(row["document"]) for path, row in scenarios.items()}
    changed_scenarios = set()
    for row in inventory.selectors:
        if row["needsReview"] or row["old"] == row["new"]:
            continue
        filename = row["scenarioPath"]
        container, key = unpack_pointer(documents[filename], row["pointer"])
        if container[key] != row["old"]:
            fail("RENAME_SELECTOR_DRIFT", filename, row["pointer"])
        container[key] = row["new"]
        changed_scenarios.add(filename)
        changes["selectors"] += 1
    project_payload = {}
    for path in sorted(project_edits.keys() | moves.keys()):
        raw = inventory.read(path)
        project_payload[path] = (moves.get(path, path), patch_text(raw, project_edits[path], path))
    changes["codeStringSpans"] = (sum(len(set(edits)) for path, edits in project_edits.items() if path.endswith(".cs"))
                                  - changes["typeSymbolEdits"] - changes["navigationEdits"])
    changes["projectFiles"] = len(project_payload)
    changes["scenarioFiles"] = len(changed_scenarios)
    return project_payload, documents, changed_scenarios, dict(changes), project_edits


def group(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def verify_staged(inventory, payload, documents, edits):
    """Re-read the proposed YAML and check every statically bound old identity in the new tree."""
    issues, assets = [], {}
    aliases = defaultdict(list)
    nodes_by_leaf = defaultdict(list)
    templates = defaultdict(list)
    for path, original in inventory.assets.items():
        if path in payload:
            dest, candidate = payload[path]
            asset = read_asset(dest, source_text(candidate), original.guid)
            asset.path = path
            old_graph = {fid: (node.parent, node.scripts) for fid, node in original.nodes.items()}
            new_graph = {fid: (node.parent, node.scripts) for fid, node in asset.nodes.items()}
            if old_graph != new_graph:
                issues.append(dict(code="STAGED_HIERARCHY_DRIFT", path=path))
            if path + ".meta" in payload and digest(payload[path + ".meta"][1]) != inventory.hashes[path + ".meta"]:
                issues.append(dict(code="META_IDENTITY_DRIFT", path=path))
        else:
            asset = original
        assets[path] = asset
        for node in asset.nodes.values():
            nodes_by_leaf[node.name].append((asset, node))
        for root in asset.roots:
            templates[root.name].append((asset, root))
        window = inventory.windows.get(path)
        for root_id in inventory.scoped.get(path, ()):
            root = asset.nodes[root_id]
            name = window["id"] if window and not window["needsReview"] else root.name
            aliases[name].append((asset, root))
            if name != root.name:
                aliases[root.name].append((asset, root))

    staged_inventory = copy(inventory)
    staged_inventory.assets = assets
    staged_inventory.templates = templates
    staged_inventory.projected_paths = {(path, node.file_id): node.path
                                        for path, asset in assets.items() for node in asset.nodes.values()}

    def target_root(name, *, review=None):
        first, sep, tail = name.lstrip("/").partition("/")
        found = aliases.get(first.removesuffix(CLONE), ())
        if not found and not name.startswith("/"):
            found = nodes_by_leaf.get(first.removesuffix(CLONE), ())
        if sep:
            found = [(asset, node) for asset, anchor in found for node in matches(asset, anchor, tail, exact=True)]
        if len(found) != 1:
            return None, dict(reason=f"new root matches {len(found)} objects")
        asset, node = found[0]
        return found[0], dict(assetGuid=asset.guid, gameObjectFileId=node.file_id)

    def target_node(asset, root, candidates, name, *, review=None, step=None, field=None, exact=False):
        if not candidates and (located := staged_inventory.template_target(asset, root, name, exact=exact)):
            asset, _, node, _ = located
            return (asset, node), dict(assetGuid=asset.guid, gameObjectFileId=node.file_id)
        if len(candidates) != 1:
            return None, dict(reason=f"new selector matches {len(candidates)} nodes")
        node = candidates[0]
        return (asset, node), dict(assetGuid=asset.guid, gameObjectFileId=node.file_id)

    checked_selectors = 0
    expected = {(r["scenarioPath"], r["pointer"]): r for r in inventory.selectors
                if not r["needsReview"] and "gameObjectFileId" in r}
    for path, document in documents.items():
        if path not in inventory.steps:
            continue
        for location, step in steps(document):
            for row in selector_rows(location, step, target_root, target_node):
                old = expected.pop((path, row["pointer"]), None)
                if old is None:
                    continue
                if row["needsReview"] or any(row.get(k) != old.get(k) for k in ("assetGuid", "gameObjectFileId")):
                    issues.append(dict(code="SELECTOR_AFTER", path=path, pointer=row["pointer"], new=row["old"],
                                       reason=row.get("reason", "selector resolves to a different identity")))
                else:
                    checked_selectors += 1
    issues.extend(dict(code="SELECTOR_AFTER_MISSING", path=path, pointer=pointer) for path, pointer in expected)

    checked_code = 0
    for row in inventory.references:
        if row["needsReview"]:
            continue
        if "verification" in row:
            continue
        kind = row["kind"]
        if kind == "resourceKey":
            asset = assets[row["assetPath"]]
            if asset.resources is None or folded(asset.resources) != folded(row["new"]):
                issues.append(dict(code="RESOURCE_KEY_AFTER", path=row["sourceFile"], line=row["line"], new=row["new"]))
                continue
        checked_code += 1
    checked_paths = 0
    for row in inventory.serialized_refs:
        if row.get("kind") != "serializedPath":
            continue
        for target in row["targets"]:
            asset = assets[target["assetPath"]]
            anchor = asset.nodes[target["relativeToFileId"]]
            nodes = matches(asset, anchor, row["new"], exact=True)
            if len(nodes) != 1 or nodes[0].file_id != target["gameObjectFileId"]:
                issues.append(dict(code="SERIALIZED_PATH_AFTER", path=row["assetPath"], new=row["new"]))
            else:
                checked_paths += 1
    path_audit, path_issues = rename_path_audit.verify(inventory, assets, payload, edits)
    issues.extend(path_issues)
    return dict(pathLiteralAudit=path_audit, checkedSelectors=checked_selectors, checkedCodeReferences=checked_code,
                checkedSerializedPaths=checked_paths, issues=issues)


def checked_destination(path, project, scenario_root):
    result = Path(path).resolve()
    if result.is_relative_to(project) or result.is_relative_to(scenario_root):
        fail("RENAME_OUTPUT", result, "Outputs must be outside the project and scenario trees")
    return result


def publish(project, scenario_root, inventory, project_payload, scenarios, documents, changed_scenarios, suite):
    updated = {}
    for old, (new, data) in project_payload.items():
        updated[project / old] = (project / new, data)
    for path in sorted(changed_scenarios):
        raw = (scenario_root / path).read_bytes()
        bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
        data = bom + (json.dumps(documents[path], ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        updated[scenario_root / path] = (scenario_root / path, data)

    with ExitStack() as locks:
        for directory in sorted({project, scenario_root}):
            locks.enter_context(lock(directory))
        for path, sha in inventory.hashes.items():
            if digest((project / path).read_bytes()) != sha:
                fail("RENAME_STALE", path, "Project inputs changed before publication")
        for path, row in scenarios.items():
            if digest((scenario_root / path).read_bytes()) != row["sha256"]:
                fail("RENAME_STALE", path, "Scenario input changed before publication")
        if digest((scenario_root / suite["path"]).read_bytes()) != suite["sha256"]:
            fail("RENAME_STALE", suite["path"], "Suite input changed before publication")
        before = {path: (path.read_bytes(), path.stat().st_mode & 0o777) for path in updated}
        journal = []
        try:
            for path, (target, data) in updated.items():
                if path != target:
                    # Reserve the new spelling without overwriting a concurrent file or a case-fold alias.
                    with target.open("xb") as stream:
                        journal.append((path, target))
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    target.chmod(before[path][1])
                    path.unlink()
                else:
                    journal.append((path, target))
                    atomic(path, data)
                    path.chmod(before[path][1])
        except BaseException:
            for path, target in reversed(journal):
                if path != target:
                    target.unlink(missing_ok=True)
                raw, mode = before[path]
                atomic(path, raw)
                path.chmod(mode)
            raise


def rewrite(project, suite, scenario_root, map_path, report, *, apply=False, suite_path_root=None,
            source_commit=None, resource_prefix=None, domain=None, window_bases=(), source=None, compilation=(),
            dotnet=None, review_path=None, allow_review=False, navigation_source=None):
    project, suite, scenario_root = (Path(path).resolve() for path in (project, suite, scenario_root))
    if not (project / "Assets").is_dir() or not suite.is_file() or not suite.is_relative_to(scenario_root):
        fail("RENAME_INPUT", project, "Expected an Assets directory and a suite JSON inside --scenario-root")
    if project.is_relative_to(scenario_root) or scenario_root.is_relative_to(project):
        fail("RENAME_INPUT", scenario_root, "Use separate project and scenario trees")
    map_path, report = (checked_destination(path, project, scenario_root) for path in (map_path, report))
    review_path = checked_destination(review_path or report.with_name("review-by-window.json"), project, scenario_root)
    outputs = {map_path, report, review_path}
    if len(outputs) != 3:
        fail("RENAME_OUTPUT", report, "Map, report and grouped review must be different files")
    reserved = {Path(raw.partition("=")[2]).resolve() for raw in compilation if "=" in raw}
    if outputs & reserved:
        fail("RENAME_OUTPUT", report, "Outputs must not overwrite compilation manifests")
    assigned = None
    if apply:
        assigned, _ = json_value(map_path)
        if not isinstance(assigned, dict) or assigned.get("schemaVersion") != 1 or not isinstance(assigned.get("rules"), dict):
            fail("RENAME_MAP", map_path, "Expected a schemaVersion 1 window-naming map")
        if source_commit is not None and source_commit != assigned.get("sourceCommit"):
            fail("RENAME_STALE", map_path, "Source commit differs from the recorded map")
        source_commit = assigned.get("sourceCommit")
        resource_prefix = resource_prefix or assigned["rules"]["resourcePrefix"]
        domain = domain or assigned["rules"]["domain"]
        window_bases = window_bases or assigned["rules"]["windowBases"]
        navigation_source = navigation_source or assigned["rules"].get("navigationSource")
    if navigation_source:
        navigation_path = project / navigation_source
        if (navigation_path.resolve() != navigation_path or not navigation_path.is_relative_to(project / "Assets")
                or navigation_path.suffix != ".cs" or not navigation_path.is_file()):
            fail("RENAME_NAVIGATION", navigation_path, "Expected a C# navigation source below Assets")
        navigation_source = navigation_path.relative_to(project).as_posix()
    prefix = (resource_prefix or "UI").strip("/") + "/"
    recorded = Path(suite_path_root).absolute() if suite_path_root else scenario_root
    info, scenarios = scenario_inputs(suite, scenario_root, recorded)
    if apply and (assigned.get("suite") != info or assigned.get("scenarios") !=
                  [dict(scenarioPath=path, sha256=row["sha256"], caseIds=row["caseIds"]) for path, row in scenarios.items()]):
        fail("RENAME_STALE", map_path, "Suite or scenario digests differ from the recorded map")
    source = Path(source).resolve() if source else project
    if not source.is_dir() or not source.is_relative_to(project):
        fail("RENAME_COMPILATION", source, "Compilation source base must be inside the project")
    profiles = rename_compile.profiles(source, compilation) if apply or compilation else {}
    compiler_inputs = {Path(row["path"]) for _, assemblies, _ in profiles.values()
                       for assembly in assemblies for row in assembly["files"]}
    compiler_inputs.update(Path(path) for _, assemblies, framework in profiles.values()
                           for path in [*(framework or ()), *(r for assembly in assemblies for r in assembly["references"])])
    if outputs & compiler_inputs:
        fail("RENAME_OUTPUT", report, "Outputs must not overwrite compiler inputs")
    path_sites = {}
    path_issues = []
    if profiles:
        _, _, path_issues, sites = rename_compile.source_analysis(profiles, project, (), dotnet, infer_paths=True)
        path_sites = group(sites.values(), "path")
    inventory = Inventory(project, scenarios, prefix=prefix, default_domain=domain,
                          window_bases=sorted(set(window_bases or ("UIWindow",))), approved=assigned,
                          navigation_source=navigation_source, path_sites=path_sites).build(scenarios)
    inventory.runtime_name_rule = rename_runtime.resolve(inventory)
    rename_names.bind(inventory, semantic=bool(profiles), dotnet=dotnet)
    review_classes, unclassified = review_gate(inventory)
    inventory.issues.extend(path_issues)
    nav_edits = []
    if navigation_source:
        nav_edits, nav_issues = rename_navigation.navigation_edits(navigation_source,
            source_text(inventory.read(navigation_source)), inventory.windows.values())
        inventory.issues.extend(nav_issues)
    plan = inventory.map(info, scenarios, source_commit)
    plan["rules"]["runtimeWindowNames"] = inventory.approved.get("rules", {}).get("runtimeWindowNames")
    plan["runtimeWindowNameRule"] = inventory.runtime_name_rule
    grouped_review = inventory.review_by_window()
    data = dict(status="ok", mode="apply" if apply else "plan", report=str(report), map=str(map_path),
                runtimeWindowNameRule=inventory.runtime_name_rule,
                counts=plan["counts"], staticIssueCounts=plan["staticIssueCounts"], published=False,
                review=str(review_path), reviewGroups=len(grouped_review),
                reviewItems=sum(map(len, grouped_review.values())),
                reviewClassifications=review_classes, unclassifiedReviewItems=len(unclassified))
    if not apply:
        write_json(map_path, plan)
        write_json(review_path, dict(windows=grouped_review, issues=plan["staticIssues"]))
        write_json(report, data)
        return data
    recorded_rules = {"navigationSource": None, "runtimeWindowNames": None, **assigned["rules"]}
    if assigned.get("inputsSha256") != plan["inputsSha256"] or recorded_rules != plan["rules"]:
        fail("RENAME_STALE", map_path, "Project inventory or naming rules differ from the recorded map")

    type_edits, type_moves, type_issues = [], {}, []
    review_allowed = not plan["counts"]["needsReview"] or (allow_review and not unclassified)
    # Stage even when an unclassified item blocks publication so the independent
    # literal audit reports the exact surviving source values.
    if allow_review or not plan["counts"]["needsReview"]:
        type_edits, type_moves, type_issues, _ = rename_compile.source_analysis(profiles, project, plan["windows"], dotnet)
        for path in tuple(type_moves):
            if not (project / (path + ".meta")).is_file():
                type_issues.append(dict(code="SCRIPT_META_MISSING", path=path))
                del type_moves[path]
    payload, documents, changed_scenarios, changes, edits = stage(inventory, scenarios, type_edits, type_moves, nav_edits)
    static = verify_staged(inventory, payload, documents, edits)
    issues = static["issues"]
    issues.extend(type_issues)
    issues.extend(plan["staticIssues"])
    issues.extend(unclassified)
    destinations = set()
    for old, (new, _) in payload.items():
        key = folded(new)
        if key in destinations or (key in inventory.paths and inventory.paths[key] != old):
            issues.append(dict(code="STAGED_DESTINATION_COLLISION", path=new))
        if new != old and key == folded(old):
            issues.append(dict(code="CASE_ONLY_MOVE_REQUIRES_REVIEW", path=new))
        destinations.add(key)
        if old.endswith(".cs") and project / old not in compiler_inputs:
            issues.append(dict(code="SOURCE_WITHOUT_COMPILATION_PROFILE", path=old))

    covered_types = (allow_review or not plan["counts"]["needsReview"]) and not type_issues
    static["pendingInventoryItems"] = plan["counts"]["needsReview"]
    static["typeBindingsEvaluated"] = covered_types
    data.update(static=static, stagedChanges=changes, actualChanges={},
                planSha256=digest(map_path.read_bytes()))
    with TemporaryDirectory(prefix="grea-rewrite-rename-") as temp:
        root = Path(temp)
        overlay = root / "overlay"
        staged_sources = {}
        staged_paths = {}
        for old, (new, raw) in payload.items():
            if not old.endswith(".cs"):
                continue
            dest = overlay / new
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            staged_sources[old] = new
            staged_paths[old] = dest
        name_audit, name_issues = rename_names.verify(inventory, staged_paths, edits, dotnet)
        static["nameLiteralAudit"] = name_audit
        issues.extend(name_issues)
        static["passed"] = review_allowed and not issues
        data["compilation"] = rename_compile.check(profiles, root, project, overlay, staged_sources, dotnet)
    publishable = static["passed"] and all(row["passed"] for row in data["compilation"].values())
    data["status"] = "ok" if publishable else "blocked"
    if publishable:
        publish(project, scenario_root, inventory, payload, scenarios, documents, changed_scenarios, info)
        data.update(published=True, actualChanges=changes)
    write_json(review_path, dict(windows=grouped_review, issues=issues))
    write_json(report, data)
    return data
