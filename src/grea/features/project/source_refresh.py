"""Resolve sealed replay and assembly inputs for the Unity source refresh transaction."""
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import re

from grea.development import source_refresh as refresh
from grea.features.project.source_assembly import guard_editor_overrides, quarantined_slots, source_slot
from grea.kernel.io import inside, load, new_output, read, safe, sha
from grea.recovery.code.gap_work_packages import emitted_identity
from grea.recovery.code.wasm.corpus_replay import hash_file
from grea.recovery.unity.unity_editable_bindings import stable_guid
from grea.recovery.unity.unity_replay_sources import replay_inputs, require, verified


def project_replay(base, spec, assemblies, output):
    require(set(spec) == {"receipt", "inputs", "methods", "candidates"}, "Expected pinned replay inputs")
    root, _, _, receipt, metadata, groups, shared = replay_inputs(base, dict(replay=spec["receipt"], inputs=spec["inputs"]))
    require(safe(base / spec["candidates"]) == root / "Corpus/Candidates", "Candidates must belong to the sealed replay")
    corpus = load(read(inside(root, receipt["corpus"])))
    ledger = verified(base, spec["methods"])
    require(ledger == root / "Corpus/methods.jsonl" and spec["methods"]["sha256"] == corpus["catalogPins"]["methods.jsonl"],
            "Corpus method ledger differs from its replay catalog")
    compact = verified(root, {k: receipt["methods"][k] for k in ("path", "sha256")})
    require(set(assemblies) <= {row["name"] for row in receipt["binaries"]}, "Assembly is absent from replay")
    files, raw_hashes = {}, {}
    for assembly in assemblies:
        sources = list(groups.get(assembly, [])) + [(Path("GreaRuntime") / rel, path, digest) for rel, path, digest in shared]
        for rel, source, digest in sources:
            path = refresh.relative(f"{assembly}/{rel.as_posix()}", suffix=".cs")
            require(path not in files, "Duplicate replay source path: " + path)
            dest = inside(output, path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(refresh.pinned(source, digest))
            files[path] = dest
            if source.is_relative_to(root / "Corpus"):
                raw_hashes[path] = digest
    refresh.unique_paths(files)
    guarded = {row["path"] for row in guard_editor_overrides(files.values())}
    hashes = {path: hash_file(file) if file in guarded or path not in raw_hashes else raw_hashes[path]
              for path, file in files.items()}
    return refresh.ProjectedSources(hashes, files), (ledger, spec["methods"]["sha256"], compact,
                                                         receipt["methods"]["sha256"], raw_hashes), (receipt["scopeIdentity"], metadata["sha256"])


def chosen_methods(pin, wanted):
    ledger, ledger_sha, compact, compact_sha, raw_hashes = pin
    checked = {}
    # The compact ledger is sealed directly by the replay receipt. Bind the richer
    # catalog owner names to its entries before any status can decide a merge.
    for row in ledger_rows(compact, compact_sha, wanted, "candidate"):
        idx = row["metadataMethodIndex"]
        require(idx not in checked, f"Duplicate replay method index: {idx}")
        checked[idx] = row
    methods = defaultdict(list)
    seen = set()
    for row in ledger_rows(ledger, ledger_sha, wanted, "target"):
        idx = row["metadataMethodIndex"]
        path = row["target"]["path"].removeprefix("Candidates/")
        proof = checked.get(idx)
        require(idx not in seen and row["target"]["sha256"] == raw_hashes[path],
                f"Ambiguous or changed candidate method target: {idx}")
        seen.add(idx)
        if proof is None:
            # Some embedded declarations have no credited body in the replay.
            continue
        require(all(row[k] == proof[k] for k in ("assembly", "name", "typeIndex", "token", "status"))
                and row["target"]["path"] == proof["candidate"], f"Replay method identity differs: {idx}")
        label = emitted_identity(row)
        methods[path].append(dict(label, token=row["token"], status=proof["status"]))
    return {path: sorted(items, key=lambda item: item["index"]) for path, items in methods.items()}


def ledger_rows(path, expected, wanted, field):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            target = row.get(field)
            if field == "target" and target:
                target = target["path"]
            if target and target.startswith("Candidates/") and target.removeprefix("Candidates/") in wanted:
                yield row
    require(digest.hexdigest() == expected, "Method ledger changed while reading: " + str(path))


def local_layer(base, pin):
    if pin is None:
        return dict(files=[], members=[])
    path = verified(base, pin)
    layer = load(refresh.pinned(path, pin["sha256"]))
    require(set(layer) == {"schemaVersion", "files", "members"} and layer["schemaVersion"] == 1,
            "Expected a local source layer manifest")
    for name in ("files", "members"):
        require(isinstance(layer[name], list), "Expected local layer entries")
        for row in layer[name]:
            required = {"path", "sha256", "reason"}
            keys = set(row) - required
            require(required <= set(row) and (not keys if name == "files" else
                    keys in ({"member"}, {"metadataMethodIndex"})), "Invalid local layer entry")
            require(isinstance(row["reason"], str) and row["reason"] and re.fullmatch(r"[a-f0-9]{64}", row["sha256"]),
                    "Local layer entry requires a reason and SHA-256")
            if "member" in row:
                require(isinstance(row["member"], str) and row["member"], "Expected an exact member key")
            if "metadataMethodIndex" in row:
                index = row["metadataMethodIndex"]
                require(type(index) is int and index >= 0, "Expected a metadata method index")
    return layer


def plan(request, expected, output):
    request = safe(request)
    spec = load(refresh.pinned(request, expected, 8 * refresh.MIB))
    required = {"schemaVersion", "project", "scriptsRoot", "assemblies", "old", "new"}
    require(required <= spec.keys() <= required | {"localLayer"} and spec["schemaVersion"] == 1,
            "Invalid source refresh request")
    base = request.parent
    project = safe(base / spec["project"])
    scripts_root, assemblies = spec["scriptsRoot"], spec["assemblies"]
    refresh.project_scope(project, scripts_root, assemblies)
    assemblies = sorted(assemblies)
    assembly_report = inside(project, refresh.ASSEMBLY_RECEIPT)
    report_bytes = read(assembly_report)
    report = load(report_bytes)
    require(report.get("operation") == "assemble-unity-sources" and report.get("scriptsRoot") == scripts_root
            and set(assemblies) <= report["assemblies"].keys(), "Project and scope must match its Unity source assembly receipt")
    layer = local_layer(base, spec.get("localLayer"))
    pins = [project, request]
    for version in ("old", "new"):
        pins.extend(safe(base / spec[version][key]["path"]).parent for key in ("receipt", "inputs", "methods"))
        pins.append(safe(base / spec[version]["candidates"]))
    if spec.get("localLayer"):
        pins.append(safe(base / spec["localLayer"]["path"]))
    with TemporaryDirectory(prefix="grea-source-projection-") as temporary:
        pairs = [project_replay(base, spec[version], assemblies, Path(temporary).resolve() / version) for version in ("old", "new")]
        old, new = pairs
        require(old[2] == new[2] and old[2][1] == report["metadataSha256"],
                "The old, new and assembled scopes must have the same source metadata identity")
        out = new_output(output, pins)
        slots = None

        def meta_for(path):
            nonlocal slots
            if slots is None:
                slots = quarantined_slots(project)
            assembly, rel = path.split("/", 1)
            slot = source_slot(slots, assembly, rel)
            if slot is not None:
                return read(slot), "quarantined-script-slot"
            guid = stable_guid(scripts_root + "/" + path)
            return f"fileFormatVersion: 2\nguid: {guid}\n".encode(), "editable-assets-path-guid"

        def methods_for(paths):
            return tuple(chosen_methods(pin, paths) for _, pin, _ in pairs)

        inputs = dict(requestSha256=expected, assemblyReceiptSha256=sha(report_bytes), old=spec["old"], new=spec["new"])
        if "localLayer" in spec:
            inputs["localLayer"] = spec["localLayer"]
        return refresh.prepare(project, scripts_root, assemblies, (old[0], new[0]), layer, methods_for, meta_for, inputs, out)
