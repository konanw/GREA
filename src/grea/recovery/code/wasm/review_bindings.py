"""Resolve source-pinned reviews without adding generic bodies to automatic lifting."""
from collections import defaultdict

from .generic_instantiations import bind
from .unity_method_overlay import owner_names, pinned, source_evidence


def shared_slots(reviews):
    slots = {}
    for row in reviews:
        if "sharedInstance" in row:
            instance = row["sharedInstance"]
            if (not isinstance(instance, dict) or set(instance) != {"slot", "instance"}
                    or type(instance["slot"]) is not int or instance["slot"] < 0):
                raise ValueError("Invalid shared review identity")
            slots[instance["slot"]] = []
    return slots


def review_addresses(declarations):
    addresses = defaultdict(list)
    for (_, owner, _), (slot, ordinal) in declarations.items():
        addresses[owner, ordinal].append(slot)
    return addresses


def resolve_review(review, metadata, dump, addresses, functions, shared, *, collecting=False):
    index = review["metadataMethodIndex"]
    if type(index) is not int or not 0 <= index < len(metadata["methods"]):
        raise ValueError("Reviewed method is outside the original metadata")
    method = metadata["methods"][index]
    owner = method["declaringType"]
    ordinal = index - metadata["types"][owner]["methodStart"]
    if "sharedInstance" in review:
        instance = review["sharedInstance"]
        selection = dict(instance, typeIndex=owner, methodOrdinal=ordinal)
        bind(dump, metadata, owner_names(metadata["types"], {owner}), [selection])
        hits = shared[instance["slot"]]
        active, _, segment = functions.get(instance["slot"], (None, None, None))
        if len(hits) != 1 or active is None or segment != hits[0][1]:
            raise ValueError(f"Shared review slot does not identify a unique local WASM function: {index}")
        body, module = hits[0]
        if "functionIndex" not in review:
            raise ValueError(f"Shared review requires an exact WASM function index: {index}")
    else:
        slots = addresses.get((owner, ordinal), ())
        if not slots:
            return None
        if len(slots) != 1:
            raise ValueError(f"Reviewed method has ambiguous source declarations: {index}")
        body, _, module = functions.get(slots[0], (None, None, None))
    if (body is None or module != review["moduleSha256"] or body["sha256"] != review["bodySha256"]
            or ("functionIndex" in review and
                (type(review["functionIndex"]) is not int or review["functionIndex"] != body["functionIndex"]))):
        detail = "source body fingerprint differs" if collecting else "source body differs"
        raise ValueError(f"Reviewed {detail}: {index}")
    return dict(review, functionIndex=body["functionIndex"])


def verify_collection(base, source, rows, reviews):
    if not reviews:
        return {}
    shared = shared_slots(reviews.values())
    owners = {rows[index]["typeIndex"] for index in reviews}
    sizes = [(base / pin["path"]).stat().st_size for pin in source["segments"]]
    if (not 1 <= len(sizes) <= 8 or max(sizes) > 128 * 1024**2 or sum(sizes) > 256 * 1024**2
            or len({pin["sha256"] for pin in source["segments"]}) != len(sizes)
            or any((base / source[key]["path"]).stat().st_size > 128 * 1024**2 for key in ("metadata", "dump"))):
        raise ValueError("Reviewed source inputs exceed their size or identity budget")
    metadata, declarations, _, functions = source_evidence(base, source, owners, review_slots=shared)
    dump = pinned(base / source["dump"]["path"], source["dump"]["sha256"]).decode("utf-8-sig") if shared else ""
    addresses = review_addresses(declarations)
    verified = {}
    for index, review in reviews.items():
        row = rows[index]
        if (not 0 <= index < len(metadata["methods"])
                or metadata["methods"][index]["declaringType"] != row["typeIndex"]
                or metadata["methods"][index]["name"] != row["name"]
                or metadata["qualifiedNames"].get(row["typeIndex"]) != row["type"]):
            raise ValueError(f"Method ledger disagrees with original declaration: {index}")
        binding = resolve_review(review, metadata, dump, addresses, functions, shared, collecting=True)
        if binding is not None:
            verified[index] = binding
    return verified
