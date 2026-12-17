"""Check that every identifier a project uses exists in the table that should define it.

A missing text ID, error code or item ID raises no error: the game shows a bare number, or nothing. Code, Prefabs,
configuration and the server each hold such identifiers in their own format, so a request names where the identifiers are
defined and where they are used, and the audit lists what is used but never defined."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from grea.contracts.reference_audit import CONTRACT, REQUEST
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

MAXIMUM = 256 * 1024 * 1024
LISTED = 5  # places kept per identifier
SHOWN = 100  # rows per table in the readable report


def files(root, patterns):
    """Matching files below root, without hidden folders and links."""
    found = {}
    for pattern in patterns:
        folder = Path(pattern)
        base, rest = root, folder.parts
        if folder.is_absolute():
            base, rest = Path(folder.anchor), folder.parts[1:]
        fixed = []
        for part in rest:
            if any(sign in part for sign in "*?["):
                break
            fixed.append(part)
        start, tail = base.joinpath(*fixed), rest[len(fixed):]
        if not tail:
            matches = [start] if start.is_file() else []
        else:
            matches = _walk(start, tail)
        for path in matches:
            found[path] = None
    return sorted(found)


def _walk(start, tail):
    glob = re.compile("/".join(_segment(part) for part in tail).replace("(?:.*/)?/", "(?:.*/)?") + "$")
    for folder, names, entries in os.walk(start):
        names[:] = sorted(name for name in names if not name.startswith("."))
        for name in sorted(entries):
            path = Path(folder) / name
            if glob.match(path.relative_to(start).as_posix()) and not path.is_symlink():
                yield path


def _segment(part):
    if part == "**":
        return "(?:.*/)?"
    return "".join("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c) for c in part)


def _json_fields(value, field):
    if isinstance(value, dict):
        for key, item in value.items():
            values = item if isinstance(item, list) else [item]
            if field.fullmatch(key) and all(isinstance(v, (str, int)) and not isinstance(v, bool) for v in values):
                yield from ((str(v), key) for v in values)
            else:
                yield from _json_fields(item, field)
    elif isinstance(value, list):
        for item in value:
            yield from _json_fields(item, field)


def extract(source, path):
    """(identifier, name or None, line or None) of every occurrence in one file."""
    if "pattern" not in source:
        document = json.loads(read(path, MAXIMUM))
        if source.get("jsonKeys"):
            rows = ((key, None) for key in document) if isinstance(document, dict) else ()
        else:
            rows = _json_fields(document, source["jsonField"])
        yield from ((value, name, None) for value, name in rows)
        return
    pattern = source["pattern"]
    text = read(path, MAXIMUM).decode("utf-8", "replace")
    line, at = 1, 0
    for match in pattern.finditer(text):
        line, at = line + text.count("\n", at, match.start()), match.start()
        groups = match.groupdict()
        yield groups.get("value") or match[1], groups.get("name"), line


def _compile(source, location):
    try:
        row = {**source, "ignore": [re.compile(p) for p in source.get("ignore", ())]}
        if "jsonField" in source:
            row["jsonField"] = re.compile(source["jsonField"])
        if "pattern" in source:
            row["pattern"] = re.compile(source["pattern"], re.M)
            if not row["pattern"].groups:
                fail("REFERENCE_AUDIT_PATTERN", location, "The pattern needs a group for the identifier")
        return row
    except re.error as error:
        fail("REFERENCE_AUDIT_PATTERN", location, f"Invalid pattern: {error}")


def _collect(root, source, kind):
    paths = files(root, source["files"])
    if not paths:
        # A renamed folder would otherwise read as "nothing is missing".
        fail("REFERENCE_AUDIT_FILES", f"{kind}.{source['id']}", "No file matches")
    found, read_count = defaultdict(lambda: dict(names=set(), places=[], count=0)), 0
    for path in paths:
        try:
            rows = list(extract(source, path))
        except (ValueError, UnicodeError) as error:
            fail("REFERENCE_AUDIT_FILE", str(path), f"Unreadable: {error}")
        read_count += len(rows)
        relative = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        for value, name, line in rows:
            if any(pattern.search(value) for pattern in source["ignore"]):
                continue
            entry = found[value]
            entry["count"] += 1
            if name:
                entry["names"].add(name)
            if len(entry["places"]) < LISTED:
                entry["places"].append(f"{relative}:{line}" if line else relative)
    return len(paths), found, read_count


def _order(value):
    return (0, int(value), value) if value.isdecimal() else (1, 0, value)


def audit(request, output):
    path = safe(request)
    document = load(read(path))
    if error := next(Draft202012Validator(REQUEST).iter_errors(document), None):
        fail("REFERENCE_AUDIT_REQUEST", ".".join(map(str, error.absolute_path)) or "$", error.message)
    root = safe(Path(path.parent, document["root"]))
    defined, tables = {}, []
    for index, source in enumerate(document["definitions"]):
        if source["id"] in defined:
            fail("REFERENCE_AUDIT_REQUEST", f"definitions.{index}", "Duplicate id")
        count, found, _ = _collect(root, _compile(source, f"definitions.{index}"), "definitions")
        defined[source["id"]] = found.keys()
        tables.append(dict(id=source["id"], files=count, identifiers=len(found)))
    checks, reached, unread = [], defaultdict(set), []
    for index, source in enumerate(document["uses"]):
        if unknown := [name for name in source["definedIn"] if name not in defined]:
            fail("REFERENCE_AUDIT_REQUEST", f"uses.{index}.definedIn", f"Unknown definitions: {', '.join(unknown)}")
        count, found, identifiers = _collect(root, _compile(source, f"uses.{index}"), "uses")
        if not identifiers:
            unread.append(source["id"])  # a pattern that matches nothing would read as "nothing is missing"
        known = set().union(*(defined[name] for name in source["definedIn"]))
        for name in source["definedIn"]:
            reached[name].update(found.keys())
        missing = [dict(found[value], value=value, names=sorted(found[value]["names"]))
                   for value in sorted(found.keys() - known, key=_order)]
        checks.append(dict(id=source["id"], files=count, identifiers=len(found), definedIn=source["definedIn"], missing=missing))
    unused = {source["id"]: sorted(set(defined[source["id"]]) - reached[source["id"]], key=_order)
              for source in document["definitions"] if source.get("reportUnused")}
    out = new_output(output, [path, root])
    total = len({(tuple(row["definedIn"]), item["value"]) for row in checks for item in row["missing"]})
    outcome = "issues" if total else "not_checked" if len(unread) == len(checks) else "partly_checked" if unread else "clean"
    write_json(out / "reference-audit.json", dict(contract=CONTRACT, status=outcome, request=str(path), notChecked=unread,
                                                  definitions=tables, uses=checks, unused=unused))
    lines = ["# Reference audit", "", "| Definitions | Files | Identifiers |", "| --- | ---: | ---: |"]
    lines += [f"| {row['id']} | {row['files']} | {row['identifiers']} |" for row in tables]
    lines += ["", "| Uses | Files | Identifiers | Not defined |", "| --- | ---: | ---: | ---: |"]
    lines += [f"| {row['id']} | {row['files']} | {row['identifiers']} | {len(row['missing'])} |" for row in checks]
    if unread:
        lines += ["", f"Not checked, no identifier found: {', '.join(unread)}. Check the pattern or field of these uses."]
    for row in checks:
        if row["missing"]:
            groups = Counter((", ".join(item["names"][:2]), re.sub(r":\d+$", "", item["places"][0])) for item in row["missing"])
            lines += ["", f"## {row['id']}: not defined in {', '.join(row['definedIn'])}", "",
                      "| Values | Name | First file |", "| ---: | --- | --- |"]
            lines += [f"| {count} | {name} | {place} |" for (name, place), count in groups.most_common(SHOWN)]
            lines += ["", "| Value | Name | Uses | First place |", "| --- | --- | ---: | --- |"]
            lines += [f"| {item['value']} | {', '.join(item['names'][:2])} | {item['count']} | {item['places'][0]} |"
                      for item in row["missing"][:SHOWN]]
            if len(row["missing"]) > SHOWN:
                lines += ["", f"{len(row['missing']) - SHOWN} more in reference-audit.json"]
    for name, values in unused.items():
        lines += ["", f"## {name}: defined but not used ({len(values)})", "", ", ".join(values[:200]) or "none"]
    (out / "reference-audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return dict(status={"clean": "ok", "not_checked": "not_checked"}.get(outcome, "partial"), outcome=outcome, notChecked=unread, report=str(out / "reference-audit.json"),
                markdown=str(out / "reference-audit.md"), missing={row["id"]: len(row["missing"]) for row in checks},
                unused={name: len(values) for name, values in unused.items()})


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True, help=f"{CONTRACT} JSON: where identifiers are defined and used")
    parser.add_argument("--out", required=True, help="New directory for reference-audit.json and reference-audit.md")
    return Command("config", "reference-audit", (), parser, {"command": "config", "action": "reference-audit"},
                   "List text IDs, error codes and other identifiers that code, tables or the server use but no table defines.",
                   structured(lambda a: development_result(a, operation=lambda args: audit(args.request, args.out))))
