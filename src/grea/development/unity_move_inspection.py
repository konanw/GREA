"""Read-only inspection of a planned Unity asset move after interruption."""

from pathlib import PurePosixPath

from grea.kernel.errors import fail
from grea.kernel.io import encoded, inside, load, read, safe, sha
from grea.kernel.output_limits import digest_file

from .adoption import native_lock
from .unity import HELPER_ROOT, asset_folder_path, source_files, validate_spec


def _move_entries(plan):
    pairs = [(row["source"], row["target"]) for row in plan["spec"].get("moves", [])]
    files = pairs + [(old + ".meta", new + ".meta") for old, new in pairs]
    folders = []
    expected_roots = [(row["source"], row["target"]) for row in plan["spec"].get("directoryMoves", [])]
    manifests = plan.get("folderMoveManifest", [])
    if [(row["source"], row["target"]) for row in manifests] != expected_roots:
        fail("UNITY_MOVE_INSPECTION_PLAN", "transaction", "Directory move manifest differs from the declared moves")
    for manifest in manifests:
        source, target = manifest["source"], manifest["target"]
        for row in manifest["entries"]:
            old, new = row["source"], row["target"]
            asset_folder_path(old)
            asset_folder_path(new)
            if old == source + ".meta":
                expected = target + ".meta"
            else:
                suffix = PurePosixPath(old).relative_to(source)
                expected = (PurePosixPath(target) / suffix).as_posix()
            if new != expected:
                fail("UNITY_MOVE_INSPECTION_PLAN", old, "Entry is outside the declared path mapping")
            if row["kind"] == "folder":
                folders.append((old, new))
            else:
                files.append((old, new))
    return files, folders


def _matches_completed_move(journal, expected, current, before, files, folders, project):
    native = journal.get("nativeReadback", {})
    if (journal.get("status") != "complete" or current != journal.get("after")
            or native.get("status") != "verified" or native.get("planSha256") != expected):
        return False
    if any(inside(project, old).exists() or not inside(project, new).is_dir()
           for old, new in folders):
        return False
    return all(old not in current and current.get(new) == {**before[old], "path": new}
               for old, new in files)


def inspect_move(transaction, expected):
    stage = safe(transaction)
    plan_path = inside(stage, "unity-plan.json")
    plan = load(read(plan_path, max_bytes=128 * 1024**2), max_nodes=8_000_000)
    if sha(encoded(plan)) != expected or plan.get("contract") != "grea-development-unity/1":
        fail("UNITY_MOVE_INSPECTION_PLAN", str(plan_path), "Expected the exact immutable Unity plan")
    spec = plan["spec"]
    if spec.get("operation") != "assets.move":
        fail("UNITY_MOVE_INSPECTION_OPERATION", str(plan_path), "Expected an assets.move transaction")
    validate_spec(spec)
    before = plan["before"]
    if sha(encoded(before)) != plan.get("sourceSha256"):
        fail("UNITY_MOVE_INSPECTION_PLAN", str(plan_path), "The planned source snapshot identity does not match")

    journal_path = inside(stage, "journal.json")
    journal = load(read(journal_path, max_bytes=128 * 1024**2), max_nodes=8_000_000)
    project = safe(plan["projectRoot"])
    if (journal.get("planSha256"), journal.get("operation"), journal.get("projectRoot")) != (
        expected, "assets.move", str(project)
    ):
        fail("UNITY_MOVE_INSPECTION_JOURNAL", str(journal_path), "The journal belongs to another plan or project")

    files, folders = _move_entries(plan)
    images = {old for old, _ in files}
    if plan.get("sceneSettings"):
        images.add(plan["sceneSettings"]["path"])
    backups = inside(stage, "before")
    invalid_images = []
    for name in sorted(images):
        row = before.get(name)
        path = inside(backups, name)
        if (row is None or not path.is_file() or path.stat().st_size != row["bytes"]
                or digest_file(path) != row["sha256"]):
            invalid_images.append(name)

    native_lock(project)
    current = source_files(project)
    source_changes = sorted(path for path in before.keys() | current.keys() if before.get(path) != current.get(path))
    targets_clear = all(not inside(project, new).exists() for _, new in [*files, *folders])
    sources_present = all(inside(project, old).is_dir() for old, _ in folders)
    helper_present = any(inside(project, path).exists() for path in (HELPER_ROOT, HELPER_ROOT + ".meta"))
    source_matches = not source_changes and targets_clear and sources_present

    classification = "review_required"
    if not invalid_images and not helper_present:
        if journal.get("status") == "recovery-required" and source_matches:
            classification = "safe_to_replan"
        elif _matches_completed_move(journal, expected, current, before, files, folders, project):
            classification = "matches_completed_move"

    return {
        "status": "partial" if classification == "review_required" else "inspected",
        "operation": "assets.move.inspect",
        "classification": classification,
        "projectRoot": str(project),
        "transaction": str(stage),
        "planSha256": expected,
        "journalStatus": journal.get("status"),
        "sourceMatchesBefore": source_matches,
        "currentSourceSha256": sha(encoded(current)),
        "helperPresent": helper_present,
        "beforeImageCount": len(images),
        "invalidBeforeImageCount": len(invalid_images),
        "invalidBeforeImages": invalid_images[:100],
        "changedPathCount": len(source_changes),
        "changedPaths": source_changes[:100],
    }
