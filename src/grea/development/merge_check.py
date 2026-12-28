"""Check a Unity project after a merge for damage that Git, the compiler and unit tests do not see. Read-only."""
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from fnmatch import fnmatchcase
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

from jsonschema import Draft202012Validator

from grea.contracts.merge_check import CONFIG, CONTRACT, RULES
from grea.development import merge_check_text as reader
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

ROOTS = ("Assets", "Packages", "ProjectSettings")
PREFABS = {".prefab", ".unity"}
TEXTS = reader.STRICT | {".cs", ".js", ".jslib", ".java", ".kt", ".gradle", ".m", ".mm", ".h", ".c", ".cpp", ".shader", ".hlsl", ".cginc", ".compute",
                         ".uxml", ".uss", ".txt", ".csv", ".xml", ".rsp", ".plist", ".spriteatlasv2", ".spriteatlas", ".playable", ".overridecontroller",
                         ".mask", ".rendertexture", ".physicmaterial", ".physicsmaterial2d", ".preset", ".lighting", ".mixer", ".terrainlayer", ".brush",
                         ".cubemap", ".flare", ".fontsettings", ".guiskin", ".signal", ".scenetemplate"}
GUID = re.compile(r"^ *guid: ([0-9a-f]{32})\s*$", re.M)  # some packages ship it indented
POOL_BYTES = 48 * 1024 * 1024  # below this, starting more processes costs more than it saves
WORKERS = 8
SHOWN = 200

FIXES = {
    "conflict": "Decide between both sides, remove the markers and stage the file. For a Prefab or .meta file take one whole side.",
    "duplicate-field": "Unity reads only one of them. Compare both versions in Git, then restore one whole version of the file and repeat the other change in Unity.",
    "duplicate-id": "Two objects were merged under one ID. Restore one whole version of the file and repeat the other change in Unity.",
    "broken-structure": "Part of the file was lost or moved by the merge. Restore one whole version of the file and repeat the other change in Unity.",
    "missing-object": "One side deleted an object that the other side still uses. Restore one whole version of the file and repeat the other change in Unity.",
    "torn-override": "Every override needs target, propertyPath, value and objectReference. Restore one whole version of the file and repeat the other change in Unity.",
    "duplicate-override": "Both sides changed the same property. Keep the override with the right value and delete the other one.",
    "stale-override": "Set the value again on the object that replaced it, then remove this override (in Unity: Prefab > Unused Overrides).",
    "broken-meta": "Restore the .meta file from Git. A new one would get a new GUID and break every reference.",
    "duplicate-guid": "Find out which asset the references mean. Delete the .meta of the copy and let Unity create a new one.",
    "meta-without-asset": "Restore the asset if it was lost in the merge; otherwise delete the .meta file.",
    "asset-without-meta": "Restore the .meta file from Git. Only for a new asset, open the project in Unity once and commit the .meta it creates.",
}


def git(folder, *arguments):
    try:
        done = subprocess.run(["git", "-C", str(folder), *arguments], stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _paths(top, raw):
    return {top / os.fsdecode(name) for name in raw.split(b"\0") if name}


def changed_files(project, revision):
    """Absolute paths that differ between a revision and the working tree, or inside a range A..B."""
    top = git(project, "rev-parse", "--show-toplevel")
    if top is None:
        fail("MERGE_CHECK_GIT", str(project), "--changed needs a Git working tree and the git program")
    top = Path(os.fsdecode(top.rstrip(b"\r\n"))).resolve()
    found = None if revision.startswith("-") else git(top, "diff", "--name-only", "--no-renames", "-z", revision, "--")
    if found is None:
        fail("MERGE_CHECK_REVISION", revision, "Git does not know this revision or range")
    files = _paths(top, found)
    if ".." not in revision:
        files |= _paths(top, git(top, "ls-files", "--others", "--exclude-standard", "-z") or b"")
    return files


def unresolved(project):
    rows = git(project, "ls-files", "--unmerged", "-z") or b""  # relative to the project
    return {os.fsdecode(row.split(b"\t", 1)[1]).replace("\\", "/") for row in rows.split(b"\0") if b"\t" in row}


def _hidden(name):
    """Names that Unity does not import."""
    return name.startswith(".") or name.endswith("~") or name.lower() == "cvs" or name.lower().endswith(".tmp")


def inventory(project):
    """{relative path: is a folder} of everything Unity imports, and the project settings."""
    found = {}
    for root in ROOTS:
        for folder, names, files in os.walk(project / root):
            names[:] = sorted(name for name in names if not _hidden(name))
            base = Path(folder).relative_to(project).as_posix()
            found.update((f"{base}/{name}", True) for name in names)
            found.update((f"{base}/{name}", False) for name in files if not _hidden(name))
    return found


def _needs_meta(path):
    parts = path.split("/")
    # Files directly in Packages and the package folders themselves have no .meta.
    return parts[0] == "Assets" and len(parts) > 1 or parts[0] == "Packages" and len(parts) > 2


def inspect(task):
    """Everything one file tells: problems, GUID of a .meta, and the Prefab links. ``full`` is False for a file that did
    not change and is read only for its links."""
    path, relative, full = task
    suffix = path.suffix.lower()
    try:
        raw = path.read_bytes()
    except OSError as error:
        return relative, [("broken-structure", None, f"The file cannot be read: {error.strerror}")], None, [], []
    yaml = raw.startswith(reader.YAML_HEAD)
    if not (yaml or suffix in TEXTS) or b"\0" in raw[:1024]:
        return relative, [], None, [], []
    text = raw.decode("utf-8-sig", "replace")
    marked = full and reader.conflict(text, suffix)
    if marked:  # everything else in this file follows from it
        line, count = marked
        return relative, [("conflict", line, f"{count} conflict marker line{'s' if count > 1 else ''} left in the file")], None, [], []
    problems, guid, sources, targets = [], None, [], []
    if full and (yaml or suffix == ".meta"):
        problems += reader.structure(text)
    if suffix == ".meta":
        guids = list(GUID.finditer(text))
        if guids:
            guid = guids[0][1], reader.line_at(text, guids[0].start()), "\nfolderAsset: yes" in text
        elif full:
            problems.append(("broken-meta", 1, "The .meta file has no valid GUID"))
    elif yaml and suffix in PREFABS:
        links, sources, targets = reader.hierarchy(text)
        if full:
            problems += links
    return relative, problems, guid, sources, targets


def _run(tasks):
    size = 0
    for path, _, _ in tasks:
        try:
            size += path.stat().st_size
        except OSError:
            pass
    workers = min(WORKERS, os.cpu_count() or 1)
    if size > POOL_BYTES and workers > 1:
        try:
            with ProcessPoolExecutor(workers) as pool:
                return list(pool.map(inspect, tasks, chunksize=64))
        except (OSError, RuntimeError):  # some sandboxes allow no worker processes
            pass
    return [inspect(task) for task in tasks]


class _Prefabs:
    """Object IDs that exist in each Prefab. A nested object has the ID of its instance XOR its own ID in the source."""

    def __init__(self, project, files, sources):
        self.project, self.files, self.sources, self.found = project, files, sources, {}

    def ids(self, guid):
        if guid not in self.found:
            self.found[guid] = set()  # ends a Prefab that contains itself
            path = self.files[guid]
            text = (self.project / path).read_text(encoding="utf-8-sig", errors="replace")
            if not text.startswith("%YAML"):
                self.found[guid] = None  # saved in binary form, or only a Git LFS pointer
                return None
            ids = {int(match[2]) for match in reader.HEADER.finditer(text)}
            for instance, source in self.sources.get(path, ()):
                if source not in self.files:
                    self.found[guid] = None  # a model or a package outside the project: its IDs are not known here
                    return None
                inner = self.ids(source)
                if inner is None:
                    self.found[guid] = None
                    return None
                ids |= {(instance ^ ident) & reader.MASK for ident in inner}
            self.found[guid] = ids
        return self.found[guid]


def _affected(changed_guids, files, sources):
    """The changed Prefabs and every Prefab that contains one of them."""
    users = defaultdict(set)
    guid_of = {path: guid for guid, path in files.items()}
    for path, rows in sources.items():
        for _, source in rows:
            if path in guid_of:
                users[source].add(guid_of[path])
    found, waiting = set(), list(changed_guids)
    while waiting:
        guid = waiting.pop()
        if guid not in found:
            found.add(guid)
            waiting += users[guid]
    return found


def _stale(project, guids, rows, chosen, damaged):
    files = {guid: paths[0] for guid, paths in guids.items() if len(paths) == 1 and paths[0].endswith(".prefab") and paths[0] not in damaged}
    sources = {row[0]: row[3] for row in rows if row[3]}
    prefabs = _Prefabs(project, files, sources)
    affected = None if chosen is None else _affected([guid for guid, path in files.items() if path in chosen], files, sources)
    for path, _, _, _, targets in rows:
        for line, ident, guid, name in targets:
            if guid not in files or affected is not None and path not in chosen and guid not in affected:
                continue
            ids = prefabs.ids(guid)
            if ids is not None and ident not in ids:
                what = f"The override of {name}" if name else "An object added to a nested Prefab"
                yield "stale-override", path, line, f"{what} points to object {ident}, which is no longer in {files[guid]}"


def _ignored(project, paths):
    """The paths that .gitignore leaves out; missing ones too, since a rule may cover an asset kept elsewhere."""
    if not paths:
        return set()
    try:
        done = subprocess.run(["git", "-C", str(project), "check-ignore", "-z", "--stdin"], capture_output=True, timeout=600,
                              input=b"\0".join(os.fsencode(path) for path in sorted(paths)))
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {os.fsdecode(path) for path in done.stdout.split(b"\0") if path}


def _pairs(project, files, metas, chosen, counts):
    """Assets and .meta files without their other half."""
    folded = {path.casefold() for path in files}  # Unity pairs them the way the file system does
    lone = []
    for path, folder in files.items():
        if path.endswith(".meta") and not folder:
            asset = path[:-5]
            if asset.casefold() in folded or not _needs_meta(asset) or chosen is not None and not {path, asset} & chosen:
                continue
            if metas.get(path, (None, None, False))[2]:
                counts["metaOfEmptyFolder"] += 1  # Git keeps no empty folders; Unity creates it again
                continue
            lone.append((path, asset, "meta-without-asset", f"The asset {asset.rsplit('/', 1)[-1]} of this .meta file does not exist"))
        elif _needs_meta(path) and f"{path}.meta".casefold() not in folded and (chosen is None or {path, f"{path}.meta"} & chosen):
            lone.append((path, path, "asset-without-meta", "The folder has no .meta file" if folder else "The asset has no .meta file"))
    # A folder counts only for the files in it that are part of the project.
    inside = {asset: [] for _, asset, rule, _ in lone if rule == "asset-without-meta" and files.get(asset)}
    for name, folder in files.items() if inside else ():
        if not folder:
            for parent in PurePosixPath(name).parents:
                if (path := parent.as_posix()) in inside:
                    inside[path].append(name)
    skipped = _ignored(project, {asset for _, asset, _, _ in lone} | {name for names in inside.values() for name in names})
    for path, asset, rule, reason in lone:
        if asset in skipped or asset in inside and all(name in skipped for name in inside[asset]):
            counts["ignoredByGit"] += 1
        else:
            yield rule, path, None, reason


def _configuration(path):
    if path is None:
        return {}, None
    path = safe(path)
    document = load(read(path))
    if error := next(Draft202012Validator(CONFIG).iter_errors(document), None):
        fail("MERGE_CHECK_CONFIG", ".".join(map(str, error.absolute_path)) or "$", error.message)
    names = [row["id"] for row in document.get("generated", ())]
    if len(names) != len(set(names)):
        fail("MERGE_CHECK_CONFIG", "generated", "Duplicate id")
    return document, safe(path.parent / document.get("root", "."))


def _accepted(problem, rules):
    return any(problem["rule"] in rule.get("rules", RULES) and any(fnmatchcase(problem["file"], glob) for glob in rule["files"]) for rule in rules)


def check(project, *, changed=None, config=None, run_generators=False, output=None):
    project = safe(project)
    if not (project / "Assets").is_dir():
        fail("MERGE_CHECK_PROJECT", str(project), "Expected a Unity project with an Assets folder")
    settings, root = _configuration(config)
    edited = None if changed is None else changed_files(project, changed)
    chosen = None if edited is None else {path.relative_to(project).as_posix() for path in edited if path.is_relative_to(project)}
    out = new_output(output, [project, *([config] if config else [])]) if output else None
    files, counts = inventory(project), Counter()
    tasks = [(project / path, path, chosen is None or path in chosen) for path, folder in files.items()
             if not folder and (chosen is None or path in chosen or path.endswith((".meta", ".prefab", ".unity")))]
    rows = _run(tasks)
    found = [(rule, path, line, reason) for path, problems, _, _, _ in rows for rule, line, reason in problems]
    marked = {path for rule, path, _, _ in found if rule == "conflict"}
    found += [("conflict", path, None, "Git still lists this file as unresolved") for path in unresolved(project) - marked
              if path.split("/")[0] in ROOTS]
    metas = {path: guid for path, _, guid, _, _ in rows if guid}
    guids = defaultdict(list)
    for path, (guid, _, _) in sorted(metas.items()):
        if path[:-5] in files:
            guids[guid].append(path[:-5])
    for guid, owners in guids.items():
        if len(owners) > 1 and (chosen is None or any({path, path + ".meta"} & chosen for path in owners)):
            fresh = [path for path in owners if chosen and {path, path + ".meta"} & chosen] or owners[1:]
            others = [path for path in owners if path != fresh[-1]]
            found.append(("duplicate-guid", fresh[-1] + ".meta", metas[fresh[-1] + ".meta"][1], f"{guid} is also the GUID of {', '.join(others[:3])}"))
    found += _pairs(project, files, metas, chosen, counts)
    damaged = {path for rule, path, _, _ in found if rule in ("conflict", "duplicate-id", "broken-structure")}
    found += _stale(project, guids, rows, chosen, damaged)
    problems = [dict(rule=rule, file=path, line=line, reason=reason, fix=FIXES[rule]) for rule, path, line, reason in found]
    not_checked = []
    if settings.get("generated"):
        from grea.development.merge_check_generated import compare
        for item in settings["generated"]:
            if run_generators:
                problems += compare(item, root, project, edited, counts)
            else:
                not_checked.append(item["id"])
    kept = [problem for problem in problems if not _accepted(problem, settings.get("ignore", ()))]
    kept.sort(key=lambda row: (RULES.index(row["rule"]), row["file"], row["line"] or 0))
    result = dict(status="partial" if kept else "ok", outcome="issues" if kept else "clean", project=str(project), changed=changed,
                  checkedFiles=sum(task[2] for task in tasks), problemCount=len(kept), byRule=dict(Counter(row["rule"] for row in kept)),
                  accepted=len(problems) - len(kept), generatedNotChecked=not_checked, skipped=dict(counts), problems=kept[:SHOWN])
    if len(kept) > SHOWN:
        result["more"] = len(kept) - SHOWN
    if out:
        write_json(out / "merge-check.json", dict(result, contract=CONTRACT, problems=kept))
        (out / "merge-check.md").write_text(_page(result, kept), encoding="utf-8", newline="\n")
        result["report"], result["markdown"] = str(out / "merge-check.json"), str(out / "merge-check.md")
    return result


def _page(result, problems):
    lines = ["# Merge check", "", f"{result['checkedFiles']} files checked, {len(problems)} problems."]
    if result["generatedNotChecked"]:
        lines += ["", f"Generated files not compared (use --run-generators): {', '.join(result['generatedNotChecked'])}."]
    for rule in RULES:
        rows = [row for row in problems if row["rule"] == rule]
        if rows:
            lines += ["", f"## {rule} ({len(rows)})", "", rows[0]["fix"], ""]
            lines += [f"- `{row['file']}{':' + str(row['line']) if row['line'] else ''}` {row['reason']}" for row in rows]
    return "\n".join(lines) + "\n"
