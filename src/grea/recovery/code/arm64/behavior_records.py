"""Describe record fixtures by registered field paths and AAPCS64 placement."""

from .behavior_references import reference_kind
from .layout import Gap


def record_description(layout, kind, *, in_memory=False, projected=None, namespace="GreaRecovered.Arm64"):
    if not isinstance(kind, int) or layout.bits[kind] & 3 != 1:
        return None
    record = layout.value_record(kind)
    if not in_memory:
        if not record.register_layout:
            raise Gap("Differential record ABI requires registered natural alignment")
        if not record.hfa and record.size <= 16:
            record.chunks()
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
    return dict(size=record.size, abi=abi, leaves=leaves, fieldIndices=sorted(indices))


def bank_size(kind, record):
    if kind in ("float", "double"):
        return 0, 1
    if kind != "record" or record["abi"] == "indirect":
        return 1, 0
    if record["abi"] == "hfa":
        return 0, len(record["leaves"])
    return (record["size"] + 7) // 8, 0
