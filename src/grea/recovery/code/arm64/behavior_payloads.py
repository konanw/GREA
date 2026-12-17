"""Addressable value storage alongside the typed reference graph."""

from .address_fixtures import fixture_fields, record_padding
from .behavior_evidence import metadata_guards
from .layout import Gap


def payload(cases, owner, fields, widths, limit):
    """An unboxed this/ref points at byte zero. Never publish it as an object."""
    layout = cases.layout
    record = layout.value_record(owner)
    if not 0 < record.size <= limit:
        raise Gap("Value payload exceeds the fixture page")
    leaves = {".".join(str(f.index) for f in leaf.path): leaf for leaf in record.leaves}
    if not fields.keys() <= leaves.keys():
        raise Gap("Unknown value payload member")
    paths = {key for key, leaf in leaves.items() if all(f.index in cases.projected_fields for f in leaf.path)}
    if not fields.keys() <= paths or not paths:
        raise Gap("Value payload lacks a projected field")
    bound = fixture_fields(cases, owner, paths, widths, record.size)
    for key, field in bound.items():
        kind = field["kind"]
        width = 8 if kind.startswith("ref:") else widths[kind]
        if (field["offset"], width) != (leaves[key].offset, leaves[key].size):
            raise Gap("Value payload field differs from its registered layout")
        if key not in fields:
            field["value"] = None if kind.startswith("ref:") else "0"
    return dict(fields=bound, payloadSize=record.size, padding=record_padding(layout, owner, bound))


def literal_cache(cases, scope):
    """A MethodSpec guard can also publish string slots used by the same body."""
    flags, slots = set(), set()
    for mid in scope:
        row = cases.rows[mid]
        if "metadata-string" not in row.get("features", ()):
            continue
        for flag, group in metadata_guards(cases, row).items():
            for slot in group:
                if cases.layout.globals.direct_slot(slot)[1] == 5:
                    slots.add(slot)
                    flags.add(int(flag))
    if slots:
        return cases.cached_strings(dict(guardFlags=sorted(flags), stringSlots=sorted(slots)))
    return None


def returned_members(heap, row):
    """Bind an interior getter to its actual closed holder, never its open TypeDef."""
    from dataclasses import replace

    from .behavior_boundary import BoundaryCases
    from .layout import ByReference, ClosedReference
    from .shared_records import returned_field

    layout = heap.layout
    receiver = row["typeIndex"]
    if layout.is_ref(receiver):
        return set()
    record = layout.value_record(receiver)
    bound = set()
    for call in row.get("callBindings", ()):
        if "returnedField" not in call:
            continue
        signature = BoundaryCases(heap.cases).bindings.shared.signature(call["target"], call["methodSpec"])
        if not signature or not isinstance(signature.result, ByReference):
            raise Gap("Unverified instance getter signature")
        for leaf in record.leaves:
            holder = leaf.kind
            if (len(leaf.path) < 2 or leaf.path[-2].kind != signature.receiver
                    or not isinstance(holder, ClosedReference) or not layout.is_ref(holder)):
                continue
            slot, kind, offset = returned_field(layout, holder)
            if slot.index != call["returnedField"] or kind != signature.result.element:
                raise Gap("Instance getter differs from its registered holder")
            value = layout.value_record(kind)
            storage = heap.type(holder)
            storage["size"] = offset + value.size
            heap.field(replace(slot, kind=kind, offset=offset), storage)
            del storage["fields"][str(slot.index)]["declaringType"]
            bound.add(slot.index)
            bound.update(f.index for member in value.leaves for f in member.path)
    return bound


def seed_factories(cases, row, sequence):
    """Supply distinct typed exceptions to direct open factories, one per step."""
    from .raise_boundary import trace_fields

    calls = row.get("callBindings", ())
    objects = sequence["objects"]
    for call in calls:
        if "factoryPc" not in call or not call.get("factoryAllocations"):
            continue
        factory = next((c for c in calls if c["pc"] == call["factoryPc"]
                        and c.get("method") == call["factoryMethod"] and "openBoundary" in c), None)
        if factory is None:
            continue  # A closed factory executes its own allocation.
        owner = call["raiseType"]
        method = cases.layout.methods[factory["method"]]
        if (cases.layout.method_address(method) != factory["target"]
                or cases.layout.signature_kind(method["returnTypeIndex"]) not in cases.receiver_owners(owner)):
            raise Gap("Exception factory lacks a matching return type")
        trace, text = trace_fields(cases.layout, owner)
        key = factory["openBoundary"]
        # Nonzero preimages make both stores of the native raise thunk observable.
        objects.setdefault("traceText", dict(utf16="7800"))
        for i, step in enumerate(sequence["steps"]):
            name = f"error_{call['factoryPc']}_{i}"
            objects[name] = dict(typeIndex=owner, fields={str(trace.index): None, str(text.index): None})
            writes = [dict(object=name, field=str(f.index), value="traceText") for f in (trace, text)]
            step.setdefault("boundaryOutcomes", {}).setdefault(key, []).append({"return": name, "writes": writes})
