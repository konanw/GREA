"""Stage exact Unity object pointer replacements from a reviewed Editor map."""

import re

from grea.kernel.errors import fail
from grea.kernel.io import inside, load, new_output, read, safe, sha, write_json

from .intake_engine import PPTR


GUID = re.compile(r"[0-9a-f]{32}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
META_GUID = re.compile(rb"^guid: ([0-9a-f]{32})\r?$", re.MULTILINE)
MAX_ASSET_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024


def _asset_path(project, value):
    if not isinstance(value, str) or not value.startswith("Assets/") or "\\" in value:
        fail("NATIVE_REFERENCE_ASSET_PATH", str(value), "Expected a Unity Assets-relative path")
    path = inside(project, value)
    if path.relative_to(project).as_posix() != value or not path.is_file():
        fail("NATIVE_REFERENCE_ASSET_PATH", value, "Expected an existing canonical asset file")
    return path


def _valid_id(value):
    return type(value) is int and -(2**63) <= value < 2**63 and value != 0


def _read_map(project, rows, retired):
    resolved = {}
    target_guids = {}
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100_000:
        fail("NATIVE_REFERENCE_MAP", "objects", "Expected 1–100000 rebind rows")
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "sourceGuid", "sourceLocalId", "targetPath", "targetGuid", "targetLocalId", "targetType",
        }:
            fail("NATIVE_REFERENCE_MAP", "objects", "Object mapping fields differ from the declared schema")
        origin = (row["sourceGuid"], row["sourceLocalId"])
        guid = row["targetGuid"]
        if (not isinstance(origin[0], str) or origin[0] not in retired or not _valid_id(origin[1]) or
            not isinstance(guid, str) or not GUID.fullmatch(guid) or guid in retired or
            not _valid_id(row["targetLocalId"]) or type(row["targetType"]) is not int or row["targetType"] not in (2, 3)):
            fail("NATIVE_REFERENCE_MAP", "objects", "Invalid source identity, target identity, or pointer type")
        if origin in resolved:
            fail("NATIVE_REFERENCE_MAP", "objects", f"Duplicate source object {origin[0]}:{origin[1]}")
        path = row["targetPath"]
        if not isinstance(path, str):
            fail("NATIVE_REFERENCE_TARGET", "targetPath", "Expected a Unity asset path")
        if path not in target_guids:
            target = _asset_path(project, path)
            meta = target.with_name(target.name + ".meta")
            match = META_GUID.search(read(meta)) if meta.is_file() else None
            target_guids[path] = match[1].decode() if match else None
        if target_guids[path] != guid:
            fail("NATIVE_REFERENCE_TARGET", path, "Target asset GUID does not match the native map")
        resolved[origin] = row
    return resolved


def stage(project, specification, output):
    root = safe(project)
    spec = safe(specification)
    raw = read(spec)
    doc = load(raw)
    if (not isinstance(doc, dict) or set(doc) != {"schemaVersion", "retiredGuids", "objects", "consumers"} or
        type(doc["schemaVersion"]) is not int or doc["schemaVersion"] != 1):
        fail("NATIVE_REFERENCE_SPEC", str(spec), "Expected native reference staging spec version 1")
    guids = doc["retiredGuids"]
    if (not isinstance(guids, list) or not 1 <= len(guids) <= 100_000 or
        any(not isinstance(guid, str) or not GUID.fullmatch(guid) or guid == "0" * 32 for guid in guids) or
        len(set(guids)) != len(guids)):
        fail("NATIVE_REFERENCE_SPEC", "retiredGuids", "Expected unique Unity asset GUIDs")
    retired = set(guids)
    objects = _read_map(root, doc["objects"], retired)
    consumers = doc["consumers"]
    if not isinstance(consumers, list) or not 1 <= len(consumers) <= 10_000:
        fail("NATIVE_REFERENCE_SPEC", "consumers", "Expected 1–10000 pinned consumer paths")

    paths = {}
    for consumer in consumers:
        if (not isinstance(consumer, dict) or set(consumer) != {"path", "sha256"} or
            not isinstance(consumer["sha256"], str) or not SHA256.fullmatch(consumer["sha256"])):
            fail("NATIVE_REFERENCE_SPEC", "consumers", "Expected a path and a SHA256 for every consumer")
        asset = _asset_path(root, consumer["path"])
        if asset in paths:
            fail("NATIVE_REFERENCE_SPEC", str(asset), "Consumer path is duplicated")
        paths[asset] = consumer

    out = new_output(output, (root, spec))
    receipts = []
    total_bytes = 0
    for asset, consumer in paths.items():
        data = read(asset, MAX_ASSET_BYTES)
        total_bytes += len(data)
        if total_bytes > MAX_TOTAL_BYTES:
            fail("NATIVE_REFERENCE_BUDGET", str(asset), "Consumer bytes exceed the staging budget")
        path = consumer["path"]
        if not data.startswith(b"%YAML ") or sha(data) != consumer["sha256"]:
            fail("NATIVE_REFERENCE_CONSUMER", path, "Consumer is not the pinned Unity YAML asset")
        count = 0

        def replace(pointer):
            nonlocal count
            guid = pointer[2].decode("ascii", errors="replace")
            if guid not in retired:
                return pointer[0]
            local_id = int(pointer[1])
            row = objects.get((guid, local_id))
            if row is None:
                fail("NATIVE_REFERENCE_UNMAPPED", path, f"No native object for {guid}:{local_id}")
            count += 1
            if row["targetPath"] == path:
                return f"{{fileID: {row['targetLocalId']}}}".encode("ascii")
            return (f"{{fileID: {row['targetLocalId']}, guid: {row['targetGuid']}, "
                    f"type: {row['targetType']}}}").encode("ascii")

        updated = PPTR.sub(replace, data)
        if not count:
            fail("NATIVE_REFERENCE_CONSUMER", path, "Consumer has no declared retiring pointers")
        target = out / "candidate" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(updated)
        receipts.append(dict(path=path, sourceSha256=consumer["sha256"], candidateSha256=sha(updated), references=count))

    report = out / "reference-stage.json"
    write_json(report, dict(schemaVersion=1, status="staged", specSha256=sha(raw), consumers=receipts,
                            nativeVerification="not_run"))
    return dict(status="staged", report=str(report), consumers=len(receipts),
                references=sum(row["references"] for row in receipts), nativeVerification="not_run")
