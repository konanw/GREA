"""Migrate exact root/type spellings and independently audit staged C# literals."""
from collections import defaultdict
from importlib.resources import files
import json
from pathlib import Path
import subprocess

from grea.host.roslyn import build_helper, resolve_toolchain
from grea.kernel.errors import fail
from .rename_assets import CLONE
from .rename_code import utf16_offsets
from .rename_path_audit import StagedOffsets, literals
from . import rename_runtime


def name_tables(windows):
    tables = {role: defaultdict(set) for role in ("rootName", "typeName")}
    for window in windows:
        if window["needsReview"]:
            continue
        for role, table in tables.items():
            old = window["old"].get(role)
            new = window["new"].get(role)
            if old and new:
                table[old].add(new)
    old_names = {old for table in tables.values() for old, targets in table.items() if targets != {old}}
    return tables, old_names


def matching(text, old_names):
    for start, end, value in literals(text):
        if value.removesuffix(CLONE) in old_names:
            yield start, end, value


def parsed_literals(sources, old_names, dotnet):
    if not old_names:
        return {}
    name = "GreaRewriteNameLiteralScan.cs"
    source = files("grea.development").joinpath("targets", name).read_text(encoding="utf-8")
    toolchain = resolve_toolchain(dotnet)
    temp, helper, _ = build_helper(toolchain, source, name)
    try:
        request = Path(temp.name) / "request.json"
        response = Path(temp.name) / "response.json"
        request.write_text(json.dumps(dict(Names=sorted(old_names),
                                           Sources={path: str(file) for path, file in sources.items()})), encoding="utf-8", newline="\n")
        run = subprocess.run([toolchain["dotnet"], str(helper), str(request), str(response)],
                             capture_output=True, text=True)
        if run.returncode:
            fail("RENAME_LITERAL_SCAN", request, (run.stderr or run.stdout)[-5000:])
        by_path = defaultdict(list)
        for hit in json.loads(response.read_bytes()):
            by_path[hit["Path"]].append((hit["Start"], hit["End"], hit["Value"]))
        result = {}
        for path, hits in by_path.items():
            offsets = utf16_offsets(sources[path].read_bytes().decode("utf-8-sig"))
            result[path] = sorted({(offsets[start], offsets[end], value) for start, end, value in hits})
        return result
    finally:
        temp.cleanup()


def retained_expression(value, old_names):
    # Prefer readable suffixes and keep both component literals out of the
    # legacy-name set. Parentheses preserve precedence at the use site.
    splits = [len(value) - 2, *range(1, len(value))]
    for split in splits:
        left, right = value[:split], value[split:]
        if left and right and all(part.removesuffix(CLONE) not in old_names for part in (left, right)):
            return f"({json.dumps(left)} + {json.dumps(right)})"
    fail("RENAME_LITERAL_REVIEW", value, "Cannot represent the retained key without a legacy literal")


def bind(inventory, *, semantic, dotnet):
    tables, old_names = name_tables(inventory.windows.values())
    paths = [path for path in inventory.source_paths if path != inventory.navigation_source]
    runtime_aliases = rename_runtime.alias_index(inventory.windows.values())
    # Include already rewritten spellings so a prior run's prefab root at an
    # object-name sink cannot hide from the semantic check.
    watched = old_names | runtime_aliases.keys()
    parsed = parsed_literals({path: inventory.project / path for path in paths}, watched, dotnet) if semantic else {}
    decisions = {}
    for decision in inventory.approved.get("nameLiteralDecisions", ()):
        try:
            key = decision["sourceFile"], tuple(decision["span"])
            valid = (decision["classification"] in {"runtimeName", "rootName", "typeName", "persistentKey"}
                     and decision["reason"].strip() and key not in decisions)
        except (TypeError, KeyError, AttributeError):
            valid = False
        if not valid:
            fail("RENAME_LITERAL_REVIEW", inventory.project, "Each literal decision needs a unique span, classification and reason")
        decisions[key] = decision

    by_span = defaultdict(list)
    for row in inventory.references:
        if "span" in row and (row["old"] or "").removesuffix(CLONE) in watched:
            by_span[row["sourceFile"], tuple(row["span"])].append(row)

    replaced, additions = set(), []
    for path in paths:
        text = inventory.read(path).decode("utf-8-sig")
        sites = defaultdict(list)
        offsets = None
        for site in inventory.path_sites.get(path, ()):
            value = site["old"]
            if not value or value.removesuffix(CLONE) not in watched or not (site["global"] or site.get("nameRoles")):
                continue
            if offsets is None:
                offsets = utf16_offsets(text)
            if offsets.get(site["start"]) is not None and offsets.get(site["end"]) is not None:
                sites[offsets[site["start"]], offsets[site["end"]]].append(site)

        hits = parsed.get(path, ()) if semantic else matching(text, watched)
        for start, end, old in hits:
            span = (start, end)
            key = path, span
            legacy = by_span[key]
            decision = decisions.pop(key, None)
            if decision and decision.get("old") != old:
                fail("RENAME_LITERAL_REVIEW", path, f"Expected a different literal at {start}:{end}")
            roles = {role for site in sites[span] for role in site.get("nameRoles", ())}
            if any(row["kind"] == "nodePath" for row in legacy):
                # A child path may have the same spelling as an unrelated window.
                # Its receiver and hierarchy determine what happens to the literal.
                if decision:
                    fail("RENAME_LITERAL_REVIEW", path, f"Node lookup requires a receiver-specific binding at {start}:{end}")
                if roles or any(row["kind"] != "nodePath" for row in legacy):
                    for item in legacy:
                        item.update(needsReview=True, reason="source span is shared with an unresolved lookup")
                continue
            if any(site["global"] for site in sites[span]) or any(
                    row["kind"] == "globalObject" or (not semantic and row["kind"] == "unclassifiedNodeName")
                    for row in legacy):
                roles.add("runtimeName")
            specific = roles - {"nameConstant"}
            base = old.removesuffix(CLONE)
            if base not in old_names and "runtimeName" not in specific and not decision:
                continue
            if not decision and "runtimeName" not in specific and legacy and all(
                    not row["needsReview"] and row["new"] != old for row in legacy):
                if all(row["kind"] in {"windowId", "nodePath"} for row in legacy):
                    continue
            if decision:
                classification = decision["classification"]
                classification = "runtimeName" if classification == "rootName" else classification
                if "runtimeName" in specific and classification != "runtimeName":
                    fail("RENAME_LITERAL_REVIEW", path, f"Decision contradicts an object-name sink at {start}:{end}")
                specific = {classification}
            kind = next(iter(specific)) if len(specific) == 1 else "nameConstant"
            row = dict(sourceFile=path, span=list(span), token=text[start:end], old=old, new=old, kind=kind,
                       api=", ".join(sorted({site["api"] for site in sites[span]})) or "exact literal",
                       line=text.count("\n", 0, start) + 1, needsReview=False)
            if decision:
                row.update(reviewClassification=kind, reviewReason=decision["reason"])
            if kind == "persistentKey":
                # The value is an external key. Preserve its compiled value without
                # leaving an exact legacy name literal in the source.
                row["replacementExpression"] = retained_expression(old, old_names)
            elif kind == "runtimeName" and base in runtime_aliases:
                rename_runtime.bind_name(row, runtime_aliases[base], inventory.runtime_name_rule)
            else:
                candidate_roles = specific & tables.keys() if specific else tables.keys()
                candidates = set().union(*(tables[role].get(base, ()) for role in candidate_roles))
                compatible = True
                if kind == "nameConstant" and base in runtime_aliases:
                    rule = inventory.runtime_name_rule
                    runtime_candidates = {rename_runtime.projected_root(window, rule)
                                          for window in runtime_aliases[base].values()} if rule else set()
                    runtime_candidates = {value.removesuffix(CLONE) for value in runtime_candidates if value}
                    compatible = candidates == runtime_candidates
                    candidates |= runtime_candidates
                if (roles or decision) and compatible and len(specific) <= 1 and len(candidates) == 1 and base not in candidates:
                    row["new"] = next(iter(candidates)) + old[len(base):]
                else:
                    row.update(kind="unclassifiedNameLiteral", needsReview=True, candidateNames=sorted(candidates),
                               reason="exact legacy name needs a proven runtime name, type name, or persistent key classification")
            if kind == "runtimeName" and any(item.get("unsafeConstant") for item in legacy):
                row.update(kind="unclassifiedNameLiteral", needsReview=True,
                           reason="runtime object name shares its literal with another lookup or consumer")
            replaced.add(key)
            additions.append(row)
    if decisions:
        path, span = next(iter(decisions))
        fail("RENAME_LITERAL_REVIEW", path, f"Literal decision has no matching source at {span}")
    inventory.references = [row for row in inventory.references
                            if (row["sourceFile"], tuple(row.get("span", ()))) not in replaced] + additions
    for row in inventory.references:
        if row["kind"] != "globalObject" or not row["old"]:
            continue
        head, tail, _ = rename_runtime.split_root(row["old"])
        if tail and head in runtime_aliases:
            rename_runtime.bind_name(row, runtime_aliases[head], inventory.runtime_name_rule)



def verify(inventory, staged, edits, dotnet):
    _, old_names = name_tables(inventory.windows.values())
    issues = []
    paths = [path for path in inventory.source_paths if path != inventory.navigation_source]
    sources = {path: staged.get(path, inventory.project / path) for path in paths}
    preserved_paths = defaultdict(set)
    for row in inventory.references:
        if row["kind"] == "nodePath" and "span" in row and (row["needsReview"] or row["old"] == row["new"]):
            path = row["sourceFile"]
            preserved_paths[path].add((row["span"][0], row["old"]))
    for path, hits in parsed_literals(sources, old_names, dotnet).items():
        text = sources[path].read_bytes().decode("utf-8-sig")
        offsets = StagedOffsets(edits.get(path, ()))
        allowed = {(offsets.at(start), value) for start, value in preserved_paths[path]}
        for start, end, value in hits:
            if (start, value) in allowed:
                continue
            issues.append(dict(code="LEGACY_NAME_LITERAL_AFTER", path=path, old=value,
                               line=text.count("\n", 0, start) + 1, span=[start, end]))
    remaining = len(issues)
    checked_runtime = audit_runtime_names(inventory, sources, edits, dotnet, issues)
    return dict(checkedSources=len(paths), remainingLiterals=remaining, checkedRuntimeNames=checked_runtime,
                excludedSource=inventory.navigation_source), issues


def audit_runtime_names(inventory, sources, edits, dotnet, issues):
    windows = {row["id"]: row for row in inventory.windows.values()}
    by_path = defaultdict(list)
    watched = set(rename_runtime.alias_index(windows.values()))
    for row in inventory.references:
        if row["needsReview"] or not row.get("runtimeWindowId"):
            continue
        window = windows[row["runtimeWindowId"]]
        root = rename_runtime.projected_root(window, inventory.runtime_name_rule)
        _, tail, prefix = rename_runtime.split_root(row["new"])
        expected = prefix + root + tail
        watched.add(expected.removesuffix(CLONE))
        by_path[row["sourceFile"]].append((row, expected))
    if not by_path:
        return 0
    staged_hits = parsed_literals({path: sources[path] for path in by_path}, watched, dotnet)
    checked = 0
    for path, rows in by_path.items():
        hits = {start: value for start, _, value in staged_hits.get(path, ())}
        offsets = StagedOffsets(edits.get(path, ()))
        for row, expected in rows:
            actual = hits.get(offsets.at(row["span"][0]))
            if actual != expected:
                issues.append(dict(code="RUNTIME_WINDOW_NAME_AFTER", path=path, line=row["line"],
                                   windowId=row["runtimeWindowId"], expected=expected, actual=actual))
            checked += 1
    return checked
