"""Check a project's sources against its own rules: length, one statement a line, words and references it does not want."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase
import os
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from grea.contracts.style_check import CONFIG, CONTRACT, RULES
from grea.development.merge_check import changed_files, git
from grea.development.source_text import Source
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

SHOWN = 200
SKIPPED = {"library", "temp", "obj", "logs", "node_modules"}


def _configuration(path):
    path = safe(path)
    document = load(read(path))
    if error := next(Draft202012Validator(CONFIG).iter_errors(document), None):
        fail("STYLE_CHECK_CONFIG", ".".join(map(str, error.absolute_path)) or "$", error.message)
    names = [group["id"] for group in document["groups"]]
    if len(names) != len(set(names)):
        fail("STYLE_CHECK_CONFIG", "groups", "Duplicate id")
    for index, group in enumerate(document["groups"]):
        rows = [*(dict(pattern=pattern) for pattern in group.get("forbiddenNames", ())), *group.get("forbiddenText", ()), *group.get("forbiddenUse", ())]
        for row in rows:
            try:
                re.compile(row["pattern"])
            except re.error as error:
                fail("STYLE_CHECK_CONFIG", f"groups.{index}", f"{row['pattern']}: {error}")
    root = safe(path.parent / document.get("root", "."))
    if not root.is_dir():
        fail("STYLE_CHECK_CONFIG", "root", f"There is no folder {root}")
    return document, root


def project_files(root):
    """Relative paths of the project's files. In a Git working tree ignored files do not count."""
    listed = git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    if listed is not None:
        return sorted({name for name in os.fsdecode(listed).split("\0") if name and (root / name).is_file()})
    found = []
    for folder, names, files in os.walk(root):
        names[:] = [name for name in names if not name.startswith(".") and name.lower() not in SKIPPED]
        found += [(Path(folder) / name).relative_to(root).as_posix() for name in files]
    return sorted(found)


def fits(name, patterns):
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def inspect(root, name, group):
    """``[(rule, line, text)]`` of one file."""
    found = [("file-name", None, f"The path fits {pattern}") for pattern in group.get("forbiddenNames", ()) if re.search(pattern, name)]
    raw = (root / name).read_bytes()
    if b"\0" in raw[:4096]:
        return found
    text = raw.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    lines, test = text.split("\n"), fits(name, group.get("tests", ()))
    source = Source(text, Path(name).suffix.lower())
    if limit := group.get("maxLine"):
        found += [("long-line", number, f"{len(line)} characters, at most {limit}") for number, line in enumerate(lines, 1) if len(line) > limit]
    if group.get("oneStatementPerLine"):
        found += [("crowded-line", number, "More than one statement on a line") for number in source.crowded()]
    if test:
        return found
    size = len(lines) - (not lines[-1])
    if (limit := group.get("maxFile")) and size > limit:
        found.append(("long-file", None, f"{size} lines, at most {limit}"))
    if limit := group.get("maxFunction"):
        found += [("long-function", first, f"{last - first + 1} lines, at most {limit}") for first, last in source.functions() if last - first + 1 > limit]
    for rule in group.get("forbiddenText", ()):
        if fits(name, rule.get("exclude", ())):
            continue
        where = rule.get("where", "all")
        rows = source.strings if where == "strings" else enumerate((source.code if where == "code" else text).split("\n"), 1)
        for number, line in rows:
            if hit := re.search(rule["pattern"], line):
                found.append(("forbidden-text", number + line.count("\n", 0, hit.start()), f"{hit[0][:80]}: {rule['reason']}"))
    for rule in group.get("forbiddenUse", ()):
        if fits(name, rule["files"]):
            found += [("forbidden-use", number, f"{used}: {rule['reason']}") for number, used in source.uses() if re.search(rule["pattern"], used)]
    return found


def check(config, *, changed=None, output=None):
    document, root = _configuration(config)
    names = project_files(root)
    if changed is not None:
        edited = changed_files(root, changed)
        names = [name for name in names if (root / name).resolve() in edited]
    out = new_output(output, [root]) if output else None
    problems, groups = [], []
    with ThreadPoolExecutor(4) as pool:
        for group in document["groups"]:
            mine = [name for name in names if fits(name, group["files"]) and not fits(name, group.get("exclude", ()))]
            rows = [dict(group=group["id"], rule=rule, file=name, line=line, text=text)
                    for name, found in zip(mine, pool.map(lambda name: inspect(root, name, group), mine)) for rule, line, text in found]
            counts, allowed = Counter(row["rule"] for row in rows), group.get("allowed", {})
            over = {rule for rule, count in counts.items() if count > allowed.get(rule, 0)}
            problems += [row for row in rows if row["rule"] in over]
            groups.append(dict(id=group["id"], files=len(mine), found={rule: counts[rule] for rule in RULES if counts[rule]}, over=sorted(over),
                               canLower={rule: counts[rule] for rule, limit in allowed.items() if counts[rule] < limit} if changed is None else {}))
    if changed is None and (empty := [group["id"] for group in groups if not group["files"]]):
        fail("STYLE_CHECK_CONFIG", ", ".join(empty), "No file fits this group; a check that looks at nothing must not pass")
    problems.sort(key=lambda row: (RULES.index(row["rule"]), row["file"], row["line"] or 0))
    result = dict(status="partial" if problems else "ok", outcome="issues" if problems else "clean", root=str(root), changed=changed, problemCount=len(problems), groups=groups, problems=problems[:SHOWN])
    if len(problems) > SHOWN:
        result["more"] = len(problems) - SHOWN
    if out:
        write_json(out / "style-check.json", dict(result, contract=CONTRACT, problems=problems))
        result["report"] = str(out / "style-check.json")
    return result
