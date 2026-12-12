"""Orchestrate candidate gap work packages, reviewed edits, and fixed replay inputs."""
from collections import Counter, defaultdict
import json
import re
from types import SimpleNamespace

from grea.host.reviewed_bodies import edit_sources, field_declarations
from grea.kernel.io import load, new_output, safe, sha, write_json
from grea.recovery.code.gap_catalog import (
    MIB, candidate_path, path_for, pin_bytes, read_methods, read_pin, request, selected_gaps,
)
from grea.recovery.code.gap_work_packages import (
    emitted_identity, package_evidence, write_package,
)
from grea.recovery.code.wasm import candidate_corpus
from grea.recovery.code.wasm.corpus_replay import hash_file, read_spec
from grea.recovery.code.wasm.review_bindings import verify_collection
from grea.recovery.code.wasm.review_packages import merge_locator, package_bindings, package_review

GAP_SITE = re.compile(r"GreaGap\.Unrecovered|GREA unrecovered source method")


def finish(out, filename, args, status="prepared", **summary):
    result = dict(schemaVersion=1, status=status, inputSha256=args.expected_manifest,
                  report=str(out / filename), **summary)
    write_json(out / filename, result)
    return result


def ledger(base, spec):
    return read_methods(path_for(base, spec["methods"]), spec["methods"]["sha256"])


def packages(args):
    manifest, spec = request(args, "gap-packages")
    base = manifest.parent
    indices = set(spec["methodIndices"])
    root = safe(base / spec["corpusRoot"])
    wanted, callees = {}, defaultdict(list)
    for row in ledger(base, spec):
        index = row["metadataMethodIndex"]
        if index in indices:
            wanted[index] = row
        body = row.get("sourceBody")
        if body:
            key = (body.get("segmentSha256"), body.get("sha256"), body.get("functionIndex"))
            if len(callees[key]) < 3:
                callees[key].append(row["type"] + "." + row["name"])
    selected = selected_gaps(wanted.values(), indices)
    owners = {}
    jobs = defaultdict(list)
    for index, row in selected.items():
        if not row.get("target"):
            raise ValueError(f"Method {index} has no generated owner file")
        target = row["target"]
        path = candidate_path(root, target)
        if path not in owners:
            owners[path] = (target["sha256"], read_pin(path, target["sha256"], 8 * MIB).decode("utf-8-sig"))
        if owners[path][0] != target["sha256"]:
            raise ValueError(f"Conflicting owner fingerprints: {path}")
        jobs[path].append(emitted_identity(row))
    inputs = [manifest, root, path_for(base, spec["methods"]), path_for(base, spec["sourceRequest"])]
    blocks, decls, bound, wat = package_evidence(base, spec["sourceRequest"], selected, callees)
    for requests in jobs.values():
        for job in requests:
            job["sourceSignature"] = decls[job["index"]]["signature"]
    current = edit_sources("inspect", [
        dict(text=owners[path][1], reviews=reviews) for path, reviews in jobs.items()])
    by_index = {edit["index"]: edit for source in current for edit in source["edits"]}
    out = new_output(args.output, inputs)
    entries = []
    for path, reviews in jobs.items():
        for review in reviews:
            index = review["index"]
            row = selected[index]
            method = by_index[index]
            folder = out / str(index)
            current_text = method["text"] or "// Generated member location requires manual review."
            write_package(folder, row, decls[index], bound[index], wat[index], owners[path][1],
                          current_text + "\n", blocks[row["typeIndex"]])
            entries.append(dict(metadataMethodIndex=index, path=folder.name, sourceBody=bound[index],
                                currentDeclaration=method["declaration"],
                                files={f.name: hash_file(f) for f in sorted(folder.iterdir())}))
    counts = Counter(b["kind"] for b in bound.values())
    located = sum(e["currentDeclaration"] is not None for e in entries)
    status = "partial" if counts["unbound"] or located != len(entries) else "prepared"
    return finish(out, "packages.json", args, status,
                  packages=sorted(entries, key=lambda item: item["metadataMethodIndex"]),
                  sourceBodies=dict(counts), currentLocated=located)


def load_reviews(base, spec):
    reviews = {}
    files = []
    for item in spec["reviews"]:
        index = item["metadataMethodIndex"]
        if index in reviews:
            raise ValueError(f"Duplicate reviewed method: {index}")
        body = pin_bytes(base, item["body"], MIB)
        evidence = [pin_bytes(base, pin) for pin in item["evidence"]]
        if any(not data.strip() for data in evidence):
            raise ValueError(f"Empty review evidence for method {index}")
        initializer = pin_bytes(base, item["initializer"], MIB) if "initializer" in item else None
        pins = [item["body"], *item["evidence"]]
        if initializer is not None:
            pins.append(item["initializer"])
        files.extend(path_for(base, pin) for pin in pins)
        reviews[index] = (item, body, evidence, initializer)
    return reviews, files


def apply(args):
    manifest, spec = request(args, "apply-reviewed-bodies")
    base = manifest.parent
    root = safe(base / spec["scriptsRoot"])
    reviews, files = load_reviews(base, spec)
    selected = selected_gaps(ledger(base, spec), set(reviews))
    scripts, jobs = {}, defaultdict(list)
    for index, (item, body, evidence, initializer) in reviews.items():
        row = selected[index]
        target = item["target"]
        path = candidate_path(root, target)
        if path not in scripts:
            scripts[path] = (target["sha256"], read_pin(path, target["sha256"], 8 * MIB))
        if scripts[path][0] != target["sha256"]:
            raise ValueError(f"Conflicting target fingerprints: {path}")
        jobs[path].append(dict(emitted_identity(row),
                               body=body.decode("utf-8-sig"), declaration=item.get("declaration"),
                               initializer=initializer.decode("utf-8-sig") if initializer is not None else None,
                               compact=item.get("compact", False),
                               fields=field_declarations(item["evidence"], evidence)))
    results = edit_sources("apply", [dict(text=scripts[p][1].decode("utf-8-sig"), reviews=jobs[p]) for p in jobs])
    out = new_output(args.output, [manifest, root, path_for(base, spec["methods"]), *files])
    edits = []
    for path, result in zip(jobs, results):
        relative = path.relative_to(root)
        replacement = out / "Scripts" / relative
        replacement.parent.mkdir(parents=True, exist_ok=True)
        before, original = scripts[path]
        after = result["text"].encode("utf-8")
        if original.startswith(b"\xef\xbb\xbf"):
            after = b"\xef\xbb\xbf" + after
        replacement.write_bytes(after)
        edits.append(dict(path=relative.as_posix(), beforeSha256=before, afterSha256=sha(after),
                          replacement=replacement.relative_to(out).as_posix(), methods=result["edits"]))
    return finish(out, "applied.json", args, applied=len(reviews), files=edits,
                  fieldInitializers=sum(m["fields"] for entry in edits for m in entry["methods"]),
                  projectChanged=False)


def absolute_pins(value, base):
    """Rebase pinned paths when copying an existing request to a new directory."""
    if isinstance(value, list):
        return [absolute_pins(row, base) for row in value]
    if isinstance(value, dict):
        if "path" in value and "sha256" in value:
            return dict(value, path=str(path_for(base, value)))
        return {key: absolute_pins(row, base) for key, row in value.items()}
    return value


def source_request(base, pin):
    path = path_for(base, pin)
    source = read_spec(path, pin["sha256"])
    if not isinstance(source, dict) or source.get("schemaVersion") != 1:
        raise ValueError("Expected source request schemaVersion 1")
    result = candidate_corpus.source_inputs(source, path.parent,
                                            lambda row: dict(row, path=str(path_for(path.parent, row))))
    return path, result


def contains_source(root, path):
    return root == path or root.is_relative_to(path) or path.is_relative_to(root)


def check_source_overlap(output, value):
    """Guard transitive inputs before the output request is published."""
    if isinstance(value, list):
        for row in value:
            check_source_overlap(output, row)
    elif isinstance(value, dict):
        if "path" in value and "sha256" in value and contains_source(output, safe(value["path"])):
            raise ValueError("Output overlaps a pinned replay input")
        for row in value.values():
            check_source_overlap(output, row)


def replay_requests(base, recipe_pin, source_path, source_sha):
    recipe_path = path_for(base, recipe_pin)
    recipe = read_spec(recipe_path, recipe_pin["sha256"])
    export_pin = recipe["exportRequest"]
    export_path = path_for(recipe_path.parent, export_pin)
    export = read_spec(export_path, export_pin["sha256"])
    original = export["sourceRequest"]
    if path_for(export_path.parent, original) != source_path or original["sha256"] != source_sha:
        raise ValueError("Replay recipe does not pin the same source request")
    return ([recipe_path, export_path], absolute_pins(recipe, recipe_path.parent),
            absolute_pins(export, export_path.parent))


def review_binding(index, source_body, locator):
    binding = dict(metadataMethodIndex=index)
    if source_body:
        binding.update(moduleSha256=source_body["segmentSha256"], bodySha256=source_body["sha256"])
        if "functionIndex" in source_body:
            binding["functionIndex"] = source_body["functionIndex"]
    merge_locator(binding, locator, index)
    if "slot" in binding:
        binding["sharedInstance"] = {key: binding.pop(key) for key in ("slot", "instance")}
    needed = {"moduleSha256", "bodySha256"}
    if "sharedInstance" in binding:
        needed.add("functionIndex")
    if needed <= binding.keys():
        return binding
    if locator:
        raise ValueError(f"Incomplete WASM identity for review package: {index}")
    return None


def collect(args):
    manifest, spec = request(args, "collect-reviewed")
    base = manifest.parent
    package_ids = {row["metadataMethodIndex"] for row in spec["reviews"] if "package" in row}
    normalized = [package_review(base, row) if "package" in row else row for row in spec["reviews"]]
    reviews, files = load_reviews(base, dict(reviews=normalized))
    replacement_ids = {i for i, (item, *_rest) in reviews.items() if "replaceExistingBodySha256" in item}
    selected = selected_gaps(ledger(base, spec), set(reviews), reviewed=replacement_ids)
    source_path, source = source_request(base, spec["sourceRequest"])
    existing = {row["metadataMethodIndex"]: row for row in source.get("reviewedMethods", [])}
    packages = {index: {path_for(base, pin).name: data for pin, data in zip(reviews[index][0]["evidence"], reviews[index][2])}
                for index in package_ids}
    locators = package_bindings(source_path.parent, source, selected, packages)
    bindings, skipped = {}, []
    for index, (item, _, evidence, _) in reviews.items():
        locator = item.get("sourceBinding", locators.get(index, {}))
        binding = review_binding(index, selected[index].get("sourceBody"), locator)
        if item.get("initializerOnly") and (index not in replacement_ids or "initializer" not in item
                or item.get("compact") or field_declarations(item["evidence"], evidence)):
            raise ValueError(f"Initializer-only update needs a replacement and a separate initializer: {index}")
        if index in replacement_ids:
            current = existing.get(index)
            if current is None or current["body"]["sha256"] != item["replaceExistingBodySha256"]:
                raise ValueError(f"Existing reviewed body fingerprint differs: {index}")
            if item.get("initializerOnly") and (item["body"]["sha256"] != current["body"]["sha256"]
                    or current.get("memberEdit") and not current["memberEdit"].get("initializerOnly")):
                raise ValueError(f"Initializer-only update requires the same inline reviewed body: {index}")
            if binding is None or any(
                binding.get(key) != current[key] for key in ("moduleSha256", "bodySha256", "functionIndex", "sharedInstance")
                if key in current
            ) or binding.get("sharedInstance") != current.get("sharedInstance"):
                raise ValueError(f"Replacement changes the original WASM identity: {index}")
            bindings[index] = binding
        elif index in existing:
            current = existing[index]
            options = current.get("memberEdit", {})
            if (current["body"]["sha256"] != item["body"]["sha256"]
                    or options.get("declaration") != item.get("declaration")
                    or options.get("compact", False) != item.get("compact", False)
                    or (options.get("initializer") or {}).get("sha256") != (item.get("initializer") or {}).get("sha256")
                    or field_declarations(item["evidence"], evidence) and
                    [pin["sha256"] for pin in current["evidence"]] != [pin["sha256"] for pin in item["evidence"]]
                    or locator and any(current.get(k) != binding[k] for k in binding if k != "metadataMethodIndex")):
                raise ValueError(f"Conflicting existing review for method {index}")
            skipped.append(dict(metadataMethodIndex=index, reason="already-collected"))
        elif binding is not None:
            bindings[index] = binding
        else:
            skipped.append(dict(metadataMethodIndex=index, reason="no-independent-source-body"))

    paths = [manifest, source_path, path_for(base, spec["methods"]), *files]
    check_source_overlap(safe(args.output), source)
    recipe = None
    if "recipe" in spec:
        recipe_paths, recipe, export = replay_requests(base, spec["recipe"], source_path, spec["sourceRequest"]["sha256"])
        paths.extend(recipe_paths)
        check_source_overlap(safe(args.output), [recipe, export])
    added = verify_collection(source_path.parent, source, selected, bindings)
    if replacement_ids - added.keys():
        raise ValueError(f"Cannot verify original WASM binding for replacement: {sorted(replacement_ids - added.keys())}")
    for index in sorted(bindings.keys() - added.keys()):
        skipped.append(dict(metadataMethodIndex=index, reason="no-independent-source-body"))
    if len(added.keys() | existing.keys()) > 4096:
        raise ValueError("Replay source supports at most 4096 reviewed methods")
    edit_sources("validate", [dict(reviews=[dict(index=index, body=reviews[index][1].decode("utf-8-sig"))])
                              for index in added])
    out = new_output(args.output, paths)
    all_reviews = [row for index, row in existing.items() if index not in replacement_ids]
    for index, binding in sorted(added.items()):
        item, body, evidence, initializer = reviews[index]
        dest = out / "reviewed" / str(index)
        dest.mkdir(parents=True)
        body_file = dest / "body.cs.txt"
        body_file.write_bytes(body)
        evidence_pins = []
        for number, data in enumerate(evidence, 1):
            name = path_for(base, item["evidence"][number - 1]).name
            pin = dest / f"{number:02d}-{name}"
            pin.write_bytes(data)
            evidence_pins.append(dict(path=pin.relative_to(out).as_posix(), sha256=sha(data)))
        edit = {key: item[key] for key in ("declaration", "compact", "initializerOnly") if key in item}
        if initializer is not None:
            initializer_file = dest / "initializer.txt"
            initializer_file.write_bytes(initializer)
            edit["initializer"] = dict(path=initializer_file.relative_to(out).as_posix(), sha256=sha(initializer))
        all_reviews.append(dict(binding, memberEdit=edit, evidence=evidence_pins,
                                body=dict(path=body_file.relative_to(out).as_posix(), sha256=sha(body))))
    source["reviewedMethods"] = all_reviews
    write_json(out / "source.json", source)
    output_files = dict(sourceRequest=dict(path="source.json", sha256=hash_file(out / "source.json")))
    if recipe is not None:
        export["sourceRequest"] = output_files["sourceRequest"]
        write_json(out / "export.json", export)
        recipe["exportRequest"] = dict(path="export.json", sha256=hash_file(out / "export.json"))
        write_json(out / "recipe.json", recipe)
        output_files.update(exportRequest=recipe["exportRequest"],
                            recipe=dict(path="recipe.json", sha256=hash_file(out / "recipe.json")))
    status = "partial" if any(row["reason"] != "already-collected" for row in skipped) else "prepared"
    amendment = {"replaced": sorted(replacement_ids)} if replacement_ids else {}
    return finish(out, "collected.json", args, status, added=sorted(added.keys() - replacement_ids), skipped=skipped,
                  **amendment,
                  totalReviews=len(all_reviews), **output_files)


def export_scoped(args):
    manifest = safe(args.manifest)
    export = read_spec(manifest, args.expected_manifest)
    if set(export) != {"schemaVersion", "sourceRequest", "scope"} or export["schemaVersion"] != 1:
        raise ValueError("Expected a pinned full corpus export request")
    ids = args.type_index
    if not 1 <= len(ids) <= 32768 or min(ids) < 0 or len(set(ids)) != len(ids):
        raise ValueError("Distinct bounded type indices required")
    if not 1 <= args.jobs <= 32:
        raise ValueError("Scoped export jobs must be between 1 and 32")
    source_path, source = source_request(manifest.parent, export["sourceRequest"])
    scope = absolute_pins(export["scope"], manifest.parent)
    policy = candidate_corpus.source_scope_policy(manifest.parent, scope, source_path.parent, source)
    if not set(ids) <= policy.receiver_owners or not set(ids) <= set(scope.get("typeIndices", ids)):
        raise ValueError("Type indices are outside the permitted source scope")
    scope["typeIndices"] = sorted(ids)
    omitted_member_exceptions = [
        key for key in ("archivedInitializerMethods", "archivedDispatchBindings", "archivedOrdinaryCallBindings")
        if key in scope
    ]
    for key in omitted_member_exceptions:
        del scope[key]
    metadata = policy.metadata
    batches, missing = candidate_corpus.partition_families(metadata["types"], set(ids))
    if missing:
        raise ValueError(f"Type selection lacks its complete enclosing owner or exceeds a family budget: {sorted(missing)}")
    retained_types = {ti for batch in batches for ti in batch}
    reviews = source.get("reviewedMethods", [])
    if any(row["metadataMethodIndex"] >= len(metadata["methods"]) for row in reviews):
        raise ValueError("Reviewed method is outside the original metadata")
    source["reviewedMethods"] = [
        row for row in reviews if not args.drop_reviews
        and metadata["methods"][row["metadataMethodIndex"]]["declaringType"] in retained_types
    ]
    check_source_overlap(safe(args.output), [source, scope])
    out = new_output(args.output, [manifest, source_path])
    write_json(out / "source.json", source)
    narrowed = out / "request.json"
    write_json(narrowed, dict(schemaVersion=1, scope=scope,
                              sourceRequest=dict(path="source.json", sha256=hash_file(out / "source.json"))))
    corpus = out / "corpus"
    result = candidate_corpus.export(SimpleNamespace(manifest=narrowed, expected_manifest=hash_file(narrowed),
                                                     output=corpus, jobs=args.jobs, resume=False))
    statuses = Counter()
    with (corpus / "methods.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["typeIndex"] in retained_types:
                statuses[row["status"]] += 1
    files = {}
    for file in sorted((corpus / "Candidates").rglob("*.cs")):
        count = len(GAP_SITE.findall(file.read_text(encoding="utf-8")))
        if count:
            files[file.relative_to(corpus).as_posix()] = count
    status = "partial" if result["blockedBatches"] else result["status"]
    return finish(out, "summary.json", args, status, types=sorted(ids), statuses=dict(statuses),
                  gapSites=sum(files.values()), files=files, corpus=result,
                  omittedMemberExceptions=omitted_member_exceptions,
                  keptReviews=len(source["reviewedMethods"]), droppedReviews=len(reviews) - len(source["reviewedMethods"]))
