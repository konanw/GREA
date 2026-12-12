"""Inventory the progression driver's selector fields and their relative roots."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from grea.kernel.errors import fail
from .rename_assets import CLONE, matches, under

ROOT_FIELDS = ("root", "observe", "waitClickRoot")
ROOT_TARGETS = {
    "click": "root", "within": "root", "inputTarget": "root", "scrollTarget": "root",
    "waitClick": "waitClickRoot", "waitClickPriority": "waitClickRoot",
    "subtree": "observe", "textPath": "observe", "textTarget": "observe", "active": "observe",
    "visible": "observe", "hidden": "observe", "toggle": "observe", "slider": "observe",
    "clickHidden": "root", "clickGraphic": "root",
}
ARRAY_FIELDS = {"waitClickPriority", "active", "visible", "hidden"}
RELATIVE_FIELDS = {"clickHidden": "click", "clickGraphic": "click", "textTarget": "textPath"}
EXACT_FIELDS = {"clickHidden", "clickGraphic", "textPath"}
NON_SELECTORS = set("""
    absentText battleAttack battleBuild battleCard calendar captureViewport checkCard checkDiamond
    clickOccurrence clickOffset clickSprite clickText coreId count diamond dismissWaitClickRoot
    guild gun holdFrames input inputText item itemText label matchIndex note occurrence rank
    sampleClickArea scroll sliderValue star text timeout toggleOn ultraId ultraLevel ultraModel
    ultraStar wait waitClickDelay waitClosed waitForText wheel withinCard
""".split())


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def pointer(*parts):
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def json_value(path):
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8-sig")), digest(raw)


def relative_path(root, item):
    value = Path(item)
    if value.is_absolute() or ".." in value.parts or not value.parts:
        fail("RENAME_PATH", item, "Expected a relative file path below the selected input root")
    full = root / value
    if full.resolve() != full or not full.is_file():
        fail("RENAME_PATH", full, "Expected a real file below the selected input root")
    return full


def scenario_inputs(suite_path, root, recorded_root):
    suite, sha = json_value(suite_path)
    cases = suite.get("cases") if isinstance(suite, dict) else None
    if not isinstance(cases, list) or not cases:
        fail("RENAME_SUITE", suite_path, "Expected a non-empty array of cases")
    owners, case_ids = defaultdict(set), set()
    primary, paths_by_case = set(), {}

    def collect(entry, case_id, depth=0):
        if not isinstance(entry, dict):
            return
        for field, value in entry.items():
            if field == "scenario":
                if not isinstance(value, str) or not value:
                    fail("RENAME_SUITE", suite_path, f"Invalid scenario reference in case {case_id}")
                path = Path(value)
                if path.is_absolute():
                    if not path.is_relative_to(recorded_root):
                        fail("RENAME_SUITE", suite_path, "An absolute scenario path is outside --suite-path-root")
                    path = path.relative_to(recorded_root)
                path = relative_path(root, path).relative_to(root).as_posix()
                owners[path].add(case_id)
                paths_by_case.setdefault(case_id, set()).add(path)
                if depth == 0:
                    primary.add(path)
            elif isinstance(value, dict):
                collect(value, case_id, depth + 1)
            elif isinstance(value, list):
                for child in value:
                    collect(child, case_id, depth + 1)

    for case in cases:
        case_id = case.get("id") if isinstance(case, dict) else None
        if not isinstance(case_id, str) or not case_id or case_id in case_ids:
            fail("RENAME_SUITE", suite_path, "Expected nonempty, unique case IDs")
        case_ids.add(case_id)
        collect(case, case_id)
        if case_id not in paths_by_case:
            fail("RENAME_SUITE", suite_path, f"Case has no scenario: {case_id}")
    scenarios = {}
    for path, ids in sorted(owners.items()):
        document, sha256 = json_value(relative_path(root, path))
        scenarios[path] = dict(document=document, sha256=sha256, caseIds=sorted(ids))
    info = dict(path=suite_path.relative_to(root).as_posix(), sha256=sha, caseCount=len(case_ids),
                primaryScenarioCount=len(primary), scenarioCount=len(scenarios),
                cases=[dict(id=case, scenarioPaths=sorted(paths_by_case[case])) for case in sorted(case_ids)])
    return info, scenarios


def steps(document, parts=()):
    if not isinstance(document, dict):
        raise ValueError(f"{pointer(*parts)} must be a scenario object")
    for field in ("steps", "cases"):
        entries = document.get(field, [])
        if not isinstance(entries, list):
            raise ValueError(f"{pointer(*parts, field)} must be an array")
        for index, entry in enumerate(entries):
            location = (*parts, field, index)
            if field == "cases":
                yield from steps(entry, location)
            elif not isinstance(entry, dict):
                raise ValueError(f"{pointer(*location)} must be a step object")
            else:
                yield location, entry


def runtime_selector(field, value, step):
    if value.startswith(("@", "text:")):
        return "text"
    if value.startswith("ornament:") or (field == "click" and step.get("coreId")):
        return "business"
    return None


def selector_rows(location, step, bind_root, bind_node, *, review=None):
    """Resolve against the same relationships in the old and projected hierarchies."""
    resolved = {}
    order = (*ROOT_FIELDS, "within", "textPath", "click",
             *(field for field in ROOT_TARGETS if field not in {"within", "textPath", "click"}))
    for field in order:
        value = step.get(field)
        if value is None or value == "":
            continue
        values = value if isinstance(value, list) and field in ARRAY_FIELDS else [value]
        for index, old in enumerate(values):
            parts = (*location, field, index) if values is value else (*location, field)
            row = dict(pointer=pointer(*parts), field=field, old=old, new=old)
            if not isinstance(old, str) or not old or (field in ARRAY_FIELDS and not isinstance(value, list)):
                yield {**row, "kind": "invalid", "needsReview": True, "reason": "invalid selector value"}
                continue
            kind = runtime_selector(field, old, step)
            if kind:
                yield {**row, "kind": kind, "needsReview": False, "verification": "runtime only"}
                continue
            approved = review(row["pointer"]) if review else None
            if field in ROOT_FIELDS:
                target, result = bind_root(old, review=approved)
            else:
                root_field = ROOT_TARGETS[field]
                anchor = RELATIVE_FIELDS.get(field)
                root = resolved.get(root_field)
                if root_field == "observe" and not step.get("observe"):
                    root = resolved.get("root")
                if anchor and step.get(anchor):
                    root = resolved.get(anchor)
                contextual_field = anchor if anchor and step.get(anchor) else root_field
                if contextual_field == "observe" and not step.get("observe"):
                    contextual_field = "root"
                if root is None:
                    context = resolved.get((contextual_field, "evidence"))
                    if context and context.get("factorySources"):
                        target, result = None, dict(kind="dynamicFactory", verification="runtime only",
                                                    factorySources=context["factorySources"])
                    else:
                        target, result = None, dict(reason="selector root or anchor is unresolved")
                else:
                    asset, node = root
                    containers = resolved.get("within") if field == "click" and step.get("within") else None
                    candidates = matches(asset, node, old, exact=field in EXACT_FIELDS)
                    if containers and containers[0] is asset:
                        candidates = [n for n in candidates if under(asset, n, containers[1])]
                    target, result = bind_node(asset, node, candidates, old, review=approved, step=step,
                                               field=field, exact=field in EXACT_FIELDS)
                    if field == "click" and step.get("withinCard") and not target:
                        result["reason"] = "runtime item context requires review"
            if target is not None and not isinstance(value, list):
                resolved[field] = target
            if not isinstance(value, list):
                resolved[field, "evidence"] = result
            kind = result.pop("kind", "cloneTemplateName" if CLONE in old else "nodePath")
            yield {**row, "kind": kind, **result, "needsReview": "reason" in result}
    for field in sorted(set(step) - set(order) - NON_SELECTORS):
        yield dict(pointer=pointer(*location, field), field=field, old=step[field], new=step[field],
                   kind="unknownField", reason="step field has no selector semantics", needsReview=True)
