"""Explicit behavior fixtures for projected reference arguments and value fields."""

import re

from .layout import ByReference, ClosedReference, Gap


FIELD_PATH = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){0,7}")


def object_type(cases, kind):
    if isinstance(kind, int) and cases.layout.is_ref(kind):
        return cases.type_name(kind)
    if isinstance(kind, ClosedReference) and cases.layout.is_ref(kind):
        name = cases.type_name(kind.definition)
        args = ",".join(type_argument(cases, part) for part in kind.arguments)
        return f"{name}<{args}>"
    return None


def type_argument(cases, kind):
    if isinstance(kind, int):
        return cases.type_name(kind)
    if kind == "string":
        return kind
    return object_type(cases, kind) or cases.scalar(kind)


def abi_kind(cases, kind, *, result=False):
    original = kind
    if isinstance(kind, ByReference):
        if result:
            raise Gap("Differential execution requires a non-byref result")
        kind = kind.element
    name = object_type(cases, kind)
    if name:
        return "ref:" + name
    if not isinstance(kind, int):
        if isinstance(original, ByReference):
            if kind == "int":
                return "ref-int"
            raise Gap("Scalar byref roots require explicit address alias fixtures")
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
    return dict(abi=abi, type=cases.type_name(kind), members=[
        dict(key=".".join(str(field.index) for field in leaf.path),
             path=[field.name for field in leaf.path], kind=leaf.kind)
        for leaf in record.leaves])


def register_counts(args):
    fp = sum(1 if kind in ("float", "double") else len(kind["members"])
             if isinstance(kind, dict) and kind["abi"] == "hfa" else 0 for kind in args)
    gp = sum(kind not in ("float", "double") and not (isinstance(kind, dict) and kind["abi"] == "hfa")
             for kind in args)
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
    for key in sorted(paths):
        kind, offset, names = owner, 0, []
        for step, index in enumerate(map(int, key.split("."))):
            if not isinstance(kind, int) or step and layout.is_ref(kind):
                raise Gap(f"Field path {key} crosses a reference or non-record field")
            if step:
                layout.value_record(kind)
            fields = layout.field_map(kind)
            field = next((item for item in fields.values() if item is not None and item.index == index), None)
            if field is None:
                raise Gap(f"Field path {key} lacks a registered slot")
            kind = field.kind
            offset += field.offset
            names.append(field.name)
        if kind is None:
            kind = layout.signature_kind(layout.fields[field.index]["typeIndex"])
        name = object_type(cases, kind)
        shape, width = ("ref:" + name, 8) if name else (cases.scalar(kind), None)
        span = set(range(offset, offset + (width or widths[shape])))
        if offset < 0 or max(span) >= object_bytes or occupied & span:
            raise Gap(f"Field path {key} has overlapping or out-of-bounds bytes")
        occupied.update(span)
        result[key] = dict(name=names[-1], path=names, kind=shape, offset=offset)
    return result


def check_closure(cases, mid, objects):
    """Check the selected fixture objects cover metadata fields used by the call graph."""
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
    supplied = {int(part) for obj in objects for key in obj["fields"] for part in key.split(".")}
    # A readonly scalar receiver copy lives in a projected temporary. Its lone
    # payload is populated by the caller's field fixture.
    for target in visited:
        row = cases.rows[target]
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
