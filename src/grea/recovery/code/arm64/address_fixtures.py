"""Explicit behavior fixtures for projected reference arguments and value fields."""

import re
from dataclasses import replace

from .layout import ByReference, ClosedReference, Gap, ReferenceVector, VECTOR_TYPES


FIELD_PATH = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){0,7}")


def object_type(cases, kind):
    if isinstance(kind, int) and cases.layout.is_ref(kind):
        return cases.type_name(kind)
    if isinstance(kind, ClosedReference) and cases.layout.is_ref(kind):
        return type_argument(cases, kind)
    if isinstance(kind, ReferenceVector) and kind.rank == 1 or isinstance(kind, str) and kind in VECTOR_TYPES:
        # Same spelling as the vector fixture declaration.
        from .behavior_references import reference_kind

        try:
            name = reference_kind(cases.layout, kind, cases.namespace)
        except Gap:
            return None
        return None if name == "ref:opaque" else name.removeprefix("ref:")
    return None


def type_argument(cases, kind):
    if isinstance(kind, int):
        return cases.type_name(kind)
    if isinstance(kind, ClosedReference):
        args = ",".join(type_argument(cases, part) for part in kind.arguments)
        return f"{cases.type_name(kind.definition)}<{args}>"
    if kind in ("string", "object"):
        return kind
    return object_type(cases, kind) or cases.scalar(kind)


def abi_kind(cases, kind, *, result=False):
    original = kind
    if isinstance(kind, ByReference):
        if result:
            raise Gap("Differential execution requires a non-byref result")
        kind = kind.element
        if not isinstance(kind, int) or cases.layout.bits[kind] & 3 != 1:
            member = cases.operand_kind(kind)
            if member == "ref:opaque":
                raise Gap("Byref fixture requires a concrete element signature")
            return dict(abi="slot", kind=member, type=type_argument(cases, kind))
    if kind in ("object", "string"):
        return cases.operand_kind(kind)
    name = object_type(cases, kind)
    if name:
        return "ref:" + name
    if not isinstance(kind, int):
        return cases.scalar(kind, result=result)
    if cases.layout.bits[kind] & 2:
        return cases.scalar(kind, result=result)
    record = cases.layout.value_record(kind)
    if isinstance(original, ByReference):
        abi = "byref"
    elif record.register_layout and record.hfa:
        abi = "hfa"
    elif record.register_layout and record.size > 16 and not result:
        abi = "indirect"
    else:
        raise Gap("Differential execution requires HFA or proven indirect record ABI")
    shape = dict(abi=abi, type=cases.type_name(kind), members=[
        dict(key=".".join(str(field.index) for field in leaf.path),
             path=[field.name for field in leaf.path],
             kind=cases.operand_kind(leaf.kind) if cases.layout.is_ref(leaf.kind) else leaf.kind)
        for leaf in record.leaves])
    if abi == "indirect":
        shape["size"] = record.size
    return shape


def register_counts(args, records=None):
    fp = sum(1 if kind in ("float", "double") else len(kind["members"])
             if isinstance(kind, dict) and kind["abi"] == "hfa" else 0 for kind in args)
    gp = sum(kind not in ("float", "double") and not (isinstance(kind, dict) and kind["abi"] == "hfa")
             for kind in args)
    for record in (records or {}).values():
        if record["abi"] == "hfa":
            gp -= 1
            fp += len(record["leaves"])
        elif record["abi"] == "words":
            gp += (record["size"] - 1) // 8
    return gp, fp


def fixture_value(kind, value, objects, scalar_bits):
    record = isinstance(kind, dict)
    if not record and not kind.startswith("ref:"):
        return scalar_bits(value, "int" if kind == "ref-int" else kind)
    if value is None and not record:
        return None
    target_type = kind["type"] if record else kind.removeprefix("ref:")
    if (not isinstance(value, dict) or set(value) != {"object"} or not isinstance(value["object"], str)
            or value["object"] not in objects or objects[value["object"]]["type"] != target_type):
        raise ValueError("Expected null or a matching fixture object for reference argument")
    if record and kind["abi"] == "hfa":
        expected = {leaf["key"] for leaf in kind["members"]}
        if expected != objects[value["object"]]["fields"].keys():
            raise ValueError("HFA fixture requires all registered fields")
    return value if record else value["object"]


def fixture_fields(cases, owner, paths, widths, object_bytes):
    layout = cases.layout
    occupied, result = set(), {}
    if isinstance(owner, ClosedReference) and paths:
        from .receiver_fields import closed_fields

        try:
            slots = closed_fields(layout, owner)
            closed = {field.index: replace(field, kind=kind) for field, kind in slots.values()}
        except Gap:
            from .shared_records import returned_field

            field, kind, at = returned_field(layout, owner)
            closed = {field.index: replace(field, kind=kind, offset=at)}
    for key in sorted(paths):
        if isinstance(owner, ClosedReference):
            declaring = owner
        else:
            declaring = cases.field_owners.get(int(key.split(".")[0]))
            if declaring not in cases.receiver_owners(owner):
                raise Gap(f"Field path {key} lacks a registered declaring class")
        kind, offset, names = declaring, 0, []
        inflated = None
        for step, index in enumerate(map(int, key.split("."))):
            if not step and isinstance(owner, ClosedReference):
                field = closed.get(index)
            elif not step and declaring in getattr(cases, "inflated_bases", ()):
                inflated, field = cases.inflated_field(owner, index)
            elif step and isinstance(kind, ClosedReference) and not layout.is_ref(kind):
                field = next((leaf.path[0] for leaf in layout.value_record(kind).leaves
                              if leaf.path[0].index == index), None)
            elif not isinstance(kind, int) or step and layout.is_ref(kind):
                raise Gap(f"Field path {key} crosses a reference or non-record field")
            else:
                if step:
                    layout.value_record(kind)
                if not step and layout.is_ref(owner):
                    declaring = cases.field_owners.get(index)
                    if declaring not in cases.receiver_owners(owner):
                        raise Gap(f"Field path {key} lacks a registered slot")
                    kind = declaring
                fields = layout.field_map(kind)
                field = next((item for item in fields.values() if item is not None and item.index == index), None)
            if field is None:
                raise Gap(f"Field path {key} lacks a registered slot")
            kind = field.kind
            if kind is None:
                kind = layout.signature_kind(layout.fields[field.index]["typeIndex"])
            offset += field.offset
            names.append(field.name)
        name = {"string": "System.String", "object": "System.Object"}.get(kind) or object_type(cases, kind)
        shape, width = ("ref:" + name, 8) if name else (cases.scalar(kind), None)
        span = set(range(offset, offset + (width or widths[shape])))
        if offset < 0 or max(span) >= object_bytes or occupied & span:
            raise Gap(f"Field path {key} has overlapping or out-of-bounds bytes")
        occupied.update(span)
        result[key] = dict(name=names[-1], path=names, kind=shape, offset=offset)
        if declaring != owner:
            result[key]["declaringType"] = inflated or cases.type_name(declaring)
    return result


def check_closure(cases, mid, objects):
    """Check the selected fixture objects cover metadata fields used by the call graph."""
    from .behavior_records import cleanup_record_fields

    required = set()
    pending, visited = [mid], set()
    while pending:
        target = pending.pop()
        if target in visited:
            continue
        visited.add(target)
        row = cases.rows[target]
        required.update(row.get("fields", ()))
        pending.extend(row.get("callees", ()))
    required -= cases.enum_fields
    binding = getattr(cases, "bindings", {}).get(mid, {})
    records = [*binding.get("argumentRecords", {}).values(), binding.get("resultRecord")]
    for record in records:
        if record:
            required.difference_update(record["fieldIndices"])
    supplied = {int(part) for obj in objects for key in obj["fields"] for part in key.split(".")}
    # A readonly scalar receiver copy lives in a projected temporary. Its lone
    # payload is populated by the caller's field fixture.
    for target in visited:
        row = cases.rows[target]
        required -= cleanup_record_fields(cases, row)
        for call in row.get("callBindings", ()):
            if "receiverCopy" in call:
                from .address_arguments import proven_receiver_copy
                from .layout import WIDTH

                method = cases.layout.methods[call["method"]]
                payload = cases.layout.payload(method["declaringType"])
                if (not payload or payload.index != call["receiverCopy"]
                        or cases.layout.method_address(method) != call["target"]
                        or not proven_receiver_copy(cases.layout.elf, call["target"], WIDTH[payload.kind])):
                    raise Gap("Unverified scalar receiver copy")
                required.discard(payload.index)
            if call.get("stackReceiver"):
                # The private receiver is initialized by the generated body.
                owner = cases.layout.methods[call["method"]]["declaringType"]
                for leaf in cases.layout.value_record(owner).leaves:
                    required.difference_update(field.index for field in leaf.path)
        if "addressed-scalar-receiver" in row.get("features", ()):
            for callee in row.get("callees", ()):
                owner = cases.rows[callee]["typeIndex"]
                if cases.layout.bits[owner] & 3 == 1:
                    try:
                        payload = cases.layout.payload(owner)
                    except Gap:
                        continue
                    if payload:
                        required.discard(payload.index)
    if required - supplied:
        raise ValueError(f"MethodDef {mid} needs fixture fields {sorted(required - supplied)}")


def record_padding(layout, owner, fields):
    """Allow writes to ABI holes only when the entire enclosing value is compared."""
    holes = set()

    def include(kind, prefix, base):
        try:
            record = layout.value_record(kind)
        except Gap:
            return
        if not record.register_layout:
            return
        occupied = set()
        for leaf in record.leaves:
            key = prefix + ".".join(str(part.index) for part in leaf.path)
            if key not in fields or fields[key]["offset"] != base + leaf.offset:
                return
            occupied.update(range(leaf.offset, leaf.offset + leaf.size))
        holes.update(base + i for i in range(record.size) if i not in occupied)

    if not layout.is_ref(owner):
        include(owner, "", 0)
    elif isinstance(owner, int):
        for index in {int(key.split(".")[0]) for key in fields if "." in key}:
            # Field paths have already been resolved, including inherited fields.
            for field in layout.field_map(owner).values():
                if field is not None and field.index == index:
                    kind = field.kind
                    if kind is None:
                        kind = layout.signature_kind(layout.fields[index]["typeIndex"])
                    include(kind, f"{index}.", field.offset)
    return sorted(holes)
