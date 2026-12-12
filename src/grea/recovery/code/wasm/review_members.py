"""Apply source-bound reviewed members to composed, generated C# files."""
from collections import defaultdict
import hashlib

from grea.host.reviewed_bodies import edit_sources, field_declarations
from grea.kernel.io import safe
from grea.recovery.code.wasm.unity_method_overlay import pinned

MIB = 1024**2


def review_pin(base, pin, limit):
    path = safe(base / pin["path"])
    if path.stat().st_size > limit:
        raise ValueError("Reviewed input exceeds its size budget")
    return pinned(path, pin["sha256"])


def review_text(base, review):
    evidence = review["evidence"]
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 64:
        raise ValueError("Bounded body and review evidence required")
    proof = [review_pin(base, pin, 8 * MIB) for pin in evidence]
    if any(not data.strip() for data in proof):
        raise ValueError("Bounded nonempty review evidence required")
    return review_pin(base, review["body"], MIB).decode("utf-8-sig"), proof


def read_member_edit(base, review, metadata, body, evidence):
    if "memberEdit" not in review:
        return None
    from grea.recovery.code.gap_work_packages import emitted_identity

    edit = review["memberEdit"]
    if (not isinstance(edit, dict) or set(edit) - {"declaration", "compact", "initializer", "initializerOnly"}
            or ("declaration" in edit and (not isinstance(edit["declaration"], str) or not edit["declaration"].strip()))
            or ("compact" in edit and type(edit["compact"]) is not bool)
            or ("initializerOnly" in edit and edit["initializerOnly"] is not True)):
        raise ValueError("Invalid reviewed member edit")
    index = review["metadataMethodIndex"]
    method = metadata["methods"][index]
    owner = method["declaringType"]
    identity = emitted_identity(dict(type=metadata["qualifiedNames"][owner], typeIndex=owner,
                                     name=method["name"], metadataMethodIndex=index))
    initializer = review_pin(base, edit["initializer"], MIB).decode("utf-8-sig") if "initializer" in edit else None
    fields = field_declarations(review["evidence"], evidence)
    if edit.get("initializerOnly") and (initializer is None or edit.get("compact") or fields):
        raise ValueError(f"Invalid initializer-only edit: {index}")
    return dict(identity, body=body, declaration=edit.get("declaration"), initializer=initializer,
                compact=edit.get("compact", False), fields=fields, initializerOnly=edit.get("initializerOnly", False))


def apply_member_edits(out, owners, metadata, edits):
    if not edits:
        return
    by_type = {owner["typeIndex"]: owner for owner in owners}
    jobs = defaultdict(list)
    affected = set()
    for index, edit in edits.items():
        owner = by_type[metadata["methods"][index]["declaringType"]]
        root = owner
        affected.add(root["typeIndex"])
        while root.get("memberFragment") and root.get("embeddedIn"):
            root = by_type[root["declaringTypeIndex"]]
            affected.add(root["typeIndex"])
        if not root.get("candidate") or root.get("memberFragment") or not owner.get("candidate"):
            raise ValueError(f"Reviewed member has no composed owner candidate: {index}")
        jobs[root["typeIndex"]].append(edit)
    paths = [out / by_type[index]["candidate"] for index in jobs]
    results = edit_sources("replay", [dict(text=path.read_text(), reviews=reviews)
                                      for path, reviews in zip(paths, jobs.values())])
    for root, path, result in zip(jobs, paths, results):
        content = result["text"].encode("utf-8")
        path.write_bytes(content)
        by_type[root]["candidateSha256"] = hashlib.sha256(content).hexdigest()
    # Integration receipts describe the published source after replay.
    for index in edits:
        owner = by_type[metadata["methods"][index]["declaringType"]]
        owner["missingMethods"] = [i for i in owner["missingMethods"] if i != index]
        if "emittedBodyMethodIndices" in owner:
            owner["emittedBodyMethodIndices"] = sorted(set(owner["emittedBodyMethodIndices"]) | {index})
        owner.get("unavailableBaseInitializers", {}).pop(index, None)
        for key in ("omittedPartialConstructors", "unloweredConstructors"):
            if key in owner:
                owner[key] = [row for row in owner[key] if row["metadataMethodIndex"] != index]

    def complete(index):
        owner = by_type[index]
        if index in affected:
            children = [complete(child) or by_type[child].get("runtimeDelegate", False)
                        for child in owner.get("embeddedTypeIndices", ())]
            owner["allBodiesPresent"] = not (owner["missingMethods"] or owner.get("runtimeDelegate")
                                             or owner.get("platformSurface")) and all(children)
        return owner["allBodiesPresent"]

    for root in jobs:
        complete(root)
