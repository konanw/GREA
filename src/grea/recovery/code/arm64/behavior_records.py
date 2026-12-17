"""Describe record fixtures by registered field paths and AAPCS64 placement."""

from .behavior_references import reference_kind
from .closed_values import byref_like, closed_value
from .layout import Gap


def record_description(layout, kind, *, in_memory=False, projected=None, namespace="GreaRecovered.Arm64"):
    if not closed_value(layout, kind) and (not isinstance(kind, int) or layout.bits[kind] & 3 != 1):
        return None
    record = layout.value_record(kind)
    if not in_memory:
        # value_record has already checked every registered unboxed offset,
        # extent and overlap. A byte copy can straddle an x-register boundary.
        # For auto layout require a complete scalar payload, never infer holes.
        if not record.register_layout:
            flags = layout.types[kind]["flags"] & 0x18
            if flags != 8 and sum(leaf.size for leaf in record.leaves) != record.size:
                raise Gap("Differential record has unproven layout gaps")
            if any(layout.is_ref(leaf.kind) and leaf.offset % 8 for leaf in record.leaves):
                raise Gap("Differential record contains an unaligned reference")
    leaves = []
    indices = set()
    for leaf in record.leaves:
        path = [field.index for field in leaf.path]
        if projected is not None and any(index not in projected for index in path):
            continue
        indices.update(path)
        reference = layout.is_ref(leaf.kind)
        member = dict(key=".".join(map(str, path)), path=[field.name for field in leaf.path],
                      offset=leaf.offset, width=leaf.size,
                      kind=reference_kind(layout, leaf.kind, namespace) if reference else layout.scalar(leaf.kind))
        if reference and (isinstance(leaf.kind, int) or leaf.kind == "object"):
            member["referenceType"] = leaf.kind
        leaves.append(member)
    if not leaves:
        raise Gap("Record has no observable fields in the managed projection")
    abi = "hfa" if record.hfa else "indirect" if record.size > 16 else "words"
    shape = dict(size=record.size, alignment=record.alignment, abi=abi, leaves=leaves, fieldIndices=sorted(indices))
    if byref_like(layout, kind):
        from .stack_fixtures import snapshot

        if in_memory:
            raise Gap("Stack-only fixtures require a by-value signature")
        shape["snapshot"], shape["snapshots"] = snapshot(layout, kind, record)
    return shape


def bank_size(kind, record):
    if kind in ("float", "double"):
        return 0, 1
    if kind != "record" or record["abi"] == "indirect":
        return 1, 0
    if record["abi"] == "hfa":
        return 0, len(record["leaves"])
    return (record["size"] + 7) // 8, 0


def cleanup_record_fields(cases, row):
    """A protected shared ref receiver is covered by its boundary record snapshot."""
    from .shared_calls import SharedCalls

    if not getattr(cases, "boundary_mode", False) or "private-stack-record-ref" not in row.get("features", ()):
        return set()
    layout = cases.layout
    members = set()
    for call in row.get("callBindings", ()):
        handler = call.get("exceptionHandler", {})
        if ("cleanupSpec" not in handler or "methodSpec" not in call
                or call.get("openBoundary") != f"MethodSpec_{call['methodSpec']}"):
            continue
        shared = SharedCalls(layout.signature_registration, None)
        move = shared.signature(call["target"], call["methodSpec"])
        if not move or not (closed_value(layout, move.receiver) or
                            isinstance(move.receiver, int) and layout.bits[move.receiver] & 3 == 1):
            continue
        cleanup = shared.signature(handler["cleanupTarget"], handler["cleanupSpec"])
        if not cleanup or cleanup.receiver != move.receiver or cleanup.parameters or cleanup.result != "void":
            continue
        record = layout.value_record(move.receiver)
        fields = {f.index for leaf in record.leaves for f in leaf.path}
        if record.register_layout and fields <= set(row["fields"]) and fields <= cases.projected_fields:
            members.update(fields)
    return members
