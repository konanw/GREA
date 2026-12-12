"""Compare projected replay sources and apply hash-pinned changes to a Unity source layer."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from grea.development.adoption import native_lock
from grea.development.csharp import build_roslyn_tool
from grea.development.intake_asset_reuse import _target_guid_index
from grea.kernel.errors import fail
from grea.kernel.io import encoded, inside, load, new_output, read, safe, sha, write_json

OPERATION = "refresh-unity-sources"
ASSEMBLY_RECEIPT = "Analysis/Readback/unity-source-assembly.json"
GAPS = (b"GreaGap.Unrecovered", b"GREA unrecovered source method")
GUID = re.compile(rb"(?m)^guid: ([a-f0-9]{32})\r?$")
MIB = 1024 ** 2


@dataclass(frozen=True)
class ProjectedSources:
    hashes: dict
    files: dict


def relative(value, *, suffix=None):
    if (not isinstance(value, str) or "\\" in value or ":" in value
            or set(value.split("/")) & {"", ".", ".."} or suffix and not value.endswith(suffix)):
        raise ValueError(f"Expected a canonical relative path: {value}")
    return value


def pinned(path, expected, limit=32 * MIB):
    raw = read(path, max_bytes=limit)
    if sha(raw) != expected:
        fail("REFRESH_HASH_CHANGED", str(path), "SHA-256 differs from the pinned input", status="blocked")
    return raw


def project_scope(project, scripts_root, assemblies):
    root = inside(project, relative(scripts_root))
    if (not scripts_root.startswith("Assets/") or not root.is_dir() or not (project / "ProjectSettings").is_dir()
            or not isinstance(assemblies, list) or not assemblies
            or len({a.casefold() for a in assemblies}) != len(assemblies)):
        raise ValueError("Expected an existing Unity project and distinct assemblies below Assets")
    for assembly in assemblies:
        if "/" in relative(assembly) or not inside(root, assembly).is_dir():
            raise ValueError(f"Missing assembly root: {assembly}")
    return root


def inventory(root, assemblies):
    """In-scope source/meta pairs and the assembly configuration that owns them."""
    paths = {}
    for assembly in assemblies:
        workspace = inside(root, assembly)
        for directory, dirs, names in os.walk(workspace, followlinks=False):
            for name in dirs:
                if (Path(directory) / name).is_symlink():
                    raise ValueError(f"Symlink in assembly root: {Path(directory) / name}")
            for name in names:
                if name.endswith((".cs", ".cs.meta", ".asmdef", ".asmdef.meta", ".asmref", ".asmref.meta")):
                    file = Path(directory) / name
                    paths[file.relative_to(root).as_posix()] = sha(read(file))
    unique_paths(paths)
    return paths


def unique_paths(paths):
    folded = {}
    for path in sorted(paths):
        if folded.setdefault(path.casefold(), path) != path:
            raise ValueError(f"Case-insensitive source path collision: {folded[path.casefold()]} and {path}")


def file_meta(source):
    return source + ".meta"


def source_paths(inventory):
    return {p.removesuffix(".meta") for p in inventory if p.endswith((".cs", ".cs.meta"))}


def merge_members(jobs):
    if not jobs:
        return []
    name = "GreaSourceRefresh.cs"
    source = files("grea.development").joinpath("targets", name).read_text(encoding="utf-8")
    tmp, tool, identity = build_roslyn_tool(source, name)
    with tmp:
        try:
            result = subprocess.run([identity["dotnet"], str(tool)], cwd=tmp.name, text=True, encoding="utf-8",
                                    input=json.dumps(jobs), capture_output=True, timeout=180)
        except subprocess.TimeoutExpired as error:
            raise ValueError("C# source refresh timed out") from error
        if result.returncode:
            raise ValueError(result.stderr.strip()[-4096:] or "C# source refresh failed")
    return json.loads(result.stdout)


def pick_file(base, local, incoming):
    if local == incoming:
        return local, "same-source"
    if local == base:
        return incoming, "incoming-source"
    if incoming == base:
        return local, "local-source"
    if base is None or local is None or incoming is None:
        return local, "incompatible-file-add-or-delete"
    return None, "member-merge"


def classify(before, after, reason):
    if reason == "member-merge":
        return "merge"
    if before == after:
        return "retain"
    if before is None:
        return "add"
    return "delete" if after is None else "replace"


def prepare(project, scripts_root, assemblies, projected, layer, scoped_methods, meta_for, inputs, output):
    root = project_scope(project, scripts_root, assemblies)
    before = inventory(root, assemblies)
    old, new = (item.hashes for item in projected)
    old_files, new_files = (item.files for item in projected)
    paths = sorted(source_paths(before) | old.keys() | new.keys())
    unique_paths(paths)
    protected_files, protected_members = {}, defaultdict(list)
    for name, destination in (("files", protected_files), ("members", protected_members)):
        for row in layer[name]:
            path = relative(row["path"], suffix=".cs")
            if path not in before or before[path] != row["sha256"]:
                fail("REFRESH_LOCAL_PIN", path, "Declared local layer differs from the project", status="blocked")
            if name == "files":
                if path in destination:
                    raise ValueError("Duplicate protected file: " + path)
                destination[path] = row
            else:
                destination[path].append(row)
    if protected_files.keys() & protected_members.keys():
        raise ValueError("Use either file or member protection at each path")

    work = {}
    jobs = []
    conflicts = []
    for path in paths:
        base = old.get(path)
        incoming = new.get(path)
        current = before.get(path)
        if path in protected_files:
            after, reason = current, "declared-local-file"
        else:
            after, reason = pick_file(base, current, incoming)
        if reason == "incompatible-file-add-or-delete":
            conflicts.append(dict(path=path, reason=reason))
        if reason == "member-merge" or path in protected_members:
            if None in (base, current, incoming):
                conflicts.append(dict(path=path, reason="protected-member-needs-three-sources"))
            else:
                jobs.append((path, base, current, incoming))
        work[path] = (after, reason)

    methods = scoped_methods({row[0] for row in jobs}) if jobs else ({}, {})
    jobs = [dict(path=path, baseline=pinned(old_files[path], base).decode("utf-8"),
                 local=pinned(inside(root, path), current).decode("utf-8"),
                 incoming=pinned(new_files[path], incoming).decode("utf-8"),
                 oldMethods=methods[0].get(path, []), newMethods=methods[1].get(path, []),
                 protected=protected_members[path])
            for path, base, current, incoming in jobs]
    merged = {row["Path"]: row for row in merge_members(jobs)}
    rows, additions = [], {}
    totals = {name: {"before": [0, 0], "after": [0, 0]} for name in assemblies}
    stage = output / "Scripts"
    for path in paths:
        current = before.get(path)
        meta_path = file_meta(path)
        meta_before = before.get(meta_path)
        after, reason = work[path]
        decisions = []
        member_result = merged.get(path)
        if member_result is not None:
            decisions = member_result["decisions"]
            conflicts.extend(dict(conflict, path=path) for conflict in member_result["conflicts"])
            merged_text = member_result["text"]
            raw = merged_text.encode("utf-8") if merged_text is not None else pinned(inside(root, path), current)
            after = sha(raw) if raw is not None else current
            if reason != "member-merge" and after != current:
                reason = "member-merge"
        elif after is None:
            raw = None
        else:
            source = inside(root, path) if after == current else new_files[path]
            raw = pinned(source, after)

        meta_after = meta_before
        meta_rule = "preserved" if meta_before else None
        if after is None and current is not None:
            meta_after, meta_rule = None, "deleted-with-source"
        elif after is not None and current is None:
            if meta_before is not None:
                conflicts.append(dict(path=path, reason="new-source-occupies-local-meta"))
            else:
                meta, meta_rule = meta_for(path)
                guids = GUID.findall(meta)
                if len(guids) != 1:
                    raise ValueError("New source metadata requires one GUID: " + path)
                guid = guids[0].decode()
                if guid in additions:
                    conflicts.append(dict(path=path, reason="generated-guid-collision", other=additions[guid]))
                additions[guid] = scripts_root + "/" + meta_path
                meta_after = sha(meta)
                dest = inside(stage, meta_path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(meta)
        if meta_before is not None and meta_after == meta_before:
            dest = inside(stage, meta_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(pinned(inside(root, meta_path), meta_before))
        if raw is not None:
            dest = inside(stage, path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        total = totals[path.split("/")[0]]
        original = pinned(inside(root, path), current) if current and after != current else raw
        if original:
            total["before"] = [n + original.count(marker) for n, marker in zip(total["before"], GAPS)]
        if raw:
            total["after"] = [n + raw.count(marker) for n, marker in zip(total["after"], GAPS)]
        rows.append(dict(path=path, category=classify(current, after, reason), reason=reason,
                         baseline=old.get(path), incoming=new.get(path), before=current, after=after,
                         meta=dict(before=meta_before, after=meta_after, rule=meta_rule), members=decisions))

    for guid, existing in _target_guid_index(project, additions).items() if additions else ():
        if existing:
            conflicts.append(dict(path=additions[guid], reason="project-guid-collision", existing=existing))
    guards = {p: before[p] for p in sorted(before.keys() - {k for path in paths for k in (path, file_meta(path))})}
    for path, digest in guards.items():
        dest = inside(stage, path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(pinned(inside(root, path), digest))
    if inventory(root, assemblies) != before:
        fail("REFRESH_PROJECT_CHANGED", str(project), "Scoped files changed during planning", status="blocked")
    plan = dict(schemaVersion=1, operation=OPERATION, project=str(project), scriptsRoot=scripts_root,
                assemblies=assemblies, guards=guards, inputs=inputs, files=rows, conflicts=conflicts,
                counts=dict(Counter(row["category"] for row in rows)), gapCounts=totals)
    write_json(output / "plan.json", plan)
    return dict(status="blocked" if conflicts else "planned", report=str(output / "plan.json"),
                planSha256=sha(encoded(plan)), stagedScripts=str(stage), counts=plan["counts"],
                conflicts=len(conflicts))


def snapshot(plan, field):
    result = dict(plan["guards"])
    for row in plan["files"]:
        for path, digest in ((row["path"], row[field]), (file_meta(row["path"]), row["meta"][field])):
            if digest is not None:
                result[path] = digest
    return result


def atomic_write(path, data, mode):
    descriptor, temporary = tempfile.mkstemp(prefix=".grea-refresh-", dir=path.parent)
    temp = Path(temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_transaction_json(path, value):
    atomic_write(path, encoded(value), 0o644)


def install(path, source, digest, mode, created):
    if digest is None:
        path.unlink()
        return
    missing = []
    for parent in path.parents:
        if parent.exists():
            break
        missing.append(parent)
    for parent in reversed(missing):
        parent.mkdir()
        created.append(parent)
    atomic_write(path, pinned(source, digest), mode)


def describe_drift(actual, expected):
    return ", ".join(p for p in sorted(actual.keys() | expected.keys()) if actual.get(p) != expected.get(p))[:600]


def apply(plan_file, expected, output):
    plan_file = safe(plan_file)
    plan = load(pinned(plan_file, expected), max_nodes=4_000_000)
    if plan.get("schemaVersion") != 1 or plan.get("operation") != OPERATION:
        raise ValueError("Expected a Unity source refresh plan")
    if plan["conflicts"]:
        fail("REFRESH_CONFLICTS", str(plan_file), "Resolve plan conflicts before applying", status="blocked")
    project = safe(plan["project"])
    assemblies = plan["assemblies"]
    root = project_scope(project, plan["scriptsRoot"], assemblies)
    before, after = (snapshot(plan, field) for field in ("before", "after"))
    for path in before.keys() | after.keys():
        if (relative(path).split("/")[0] not in assemblies
                or not path.endswith((".cs", ".cs.meta", ".asmdef", ".asmdef.meta", ".asmref", ".asmref.meta"))):
            raise ValueError("Plan path falls outside its assemblies: " + path)
    stage = inside(plan_file.parent, "Scripts")
    changes = [p for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)]
    if any(not p.endswith((".cs", ".cs.meta")) for p in changes):
        raise ValueError("Refresh plans can only change source and source metadata files")
    out = new_output(output, [project, plan_file.parent])
    temporary = out / "Staged"
    lock = inside(project, ".grea-source-refresh")
    try:
        lock.mkdir()
    except FileExistsError:
        fail("REFRESH_LOCKED", str(lock), "Another refresh owns this project", status="blocked")
    journal = dict(schemaVersion=1, planSha256=expected, plan=str(plan_file), project=str(project),
                   paths=changes, status="preparing", pid=os.getpid())
    attempted, created, modes = [], [], {}
    try:
        native_lock(project)
        pinned(inside(project, ASSEMBLY_RECEIPT), plan["inputs"]["assemblyReceiptSha256"])
        actual = inventory(root, assemblies)
        if before != actual:
            fail("REFRESH_PROJECT_CHANGED", str(root), describe_drift(actual, before), status="blocked")
        staged = inventory(stage, [name for name in assemblies if (stage / name).is_dir()])
        if staged != after:
            fail("REFRESH_STAGE_CHANGED", str(stage), describe_drift(staged, after), status="blocked")
        for rel in changes:
            path = inside(root, rel)
            modes[rel] = stat.S_IMODE(path.stat().st_mode) if rel in before else 0o644
            for state, source, folder in ((before, root, "Before"), (after, stage, "Staged")):
                if rel in state:
                    saved = inside(out / folder, rel)
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(saved, pinned(inside(source, rel), state[rel]), modes[rel])
        added_guids = {}
        for rel in changes:
            if rel.endswith(".cs.meta") and rel not in before and rel in after:
                guid, = GUID.findall(pinned(inside(temporary, rel), after[rel]))
                added_guids[guid.decode()] = rel
        if added_guids and any(_target_guid_index(project, added_guids).values()):
            fail("REFRESH_GUID_CHANGED", str(project), "A planned new GUID now exists", status="blocked")
        actual = inventory(root, assemblies)
        if before != actual:
            fail("REFRESH_PROJECT_CHANGED", str(root), describe_drift(actual, before), status="blocked")
        journal.update(status="writing", modes=modes)
        write_transaction_json(out / "journal.json", journal)
        write_transaction_json(lock / "transaction.json", dict(output=str(out), planSha256=expected, pid=os.getpid()))
        for rel in changes:
            path = inside(root, rel)
            if rel in before:
                pinned(path, before[rel])
            elif path.exists():
                raise ValueError("Destination appeared during refresh: " + rel)
            attempted.append(rel)
            install(path, inside(temporary, rel), after.get(rel), modes[rel], created)
        actual = inventory(root, assemblies)
        if after != actual:
            raise ValueError("Applied project differs from the plan: " + describe_drift(actual, after))
        receipt = dict(journal, status="applied", report=str(out / "receipt.json"),
                       counts=plan["counts"], gapCounts=plan["gapCounts"],
                       changes=[dict(path=p, before=before.get(p), after=after.get(p)) for p in changes],
                       members=[dict(path=r["path"], decisions=r["members"]) for r in plan["files"] if r["members"]],
                       editor="not_run", player="not_run")
        write_transaction_json(out / "journal.json", dict(journal, status="verified"))
        write_transaction_json(out / "receipt.json", receipt)
    except BaseException:
        try:
            for rel in reversed(attempted):
                path = inside(root, rel)
                observed = sha(read(path)) if path.exists() else None
                if observed == before.get(rel):
                    continue
                if observed != after.get(rel):
                    raise ValueError("Cannot restore a file changed outside the transaction: " + rel)
                install(path, inside(out / "Before", rel), before.get(rel), modes[rel], [])
            for directory in reversed(created):
                if not any(directory.iterdir()):
                    directory.rmdir()
        except BaseException:
            write_transaction_json(out / "journal.json", dict(journal, status="recovery_required"))
            raise
        try:
            write_transaction_json(out / "journal.json", dict(journal, status="rolled_back" if attempted else "rejected"))
        finally:
            (lock / "transaction.json").unlink(missing_ok=True)
            lock.rmdir()
        raise
    (lock / "transaction.json").unlink(missing_ok=True)
    lock.rmdir()
    return receipt
