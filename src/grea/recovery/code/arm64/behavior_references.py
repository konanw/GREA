"""Bounded reference fixtures for ARM64 differential cases."""

import re

from .layout import ClosedReference, Gap, ReferenceVector, VECTOR_TYPES

CLR = dict(bool="Boolean", char="Char", sbyte="SByte", byte="Byte", short="Int16", ushort="UInt16",
           int="Int32", uint="UInt32", long="Int64", ulong="UInt64", float="Single", double="Double",
           string="String", object="Object")
MAX_LENGTH = 64


def reference_kind(layout, kind, namespace):
    if isinstance(kind, ReferenceVector) and kind.rank == 1:
        member = reference_kind(layout, kind.element, namespace)
        return member if member == "ref:opaque" else member + "[]"
    if isinstance(kind, str) and kind in VECTOR_TYPES:
        return reference_kind(layout, kind[:-2], namespace) + "[]"
    if isinstance(kind, str) and kind in CLR:
        return "ref:System." + CLR[kind]
    if isinstance(kind, int) and 0 <= kind < len(layout.types):
        if layout.types[kind]["genericContainerIndex"] < 0:
            return "ref:" + namespace + "." + layout.type_name(kind)
    if isinstance(kind, (ClosedReference, ReferenceVector)) and layout.is_ref(kind):
        return "ref:opaque"
    raise Gap("Differential execution requires a concrete reference fixture type")


def reference_object(cases, entry):
    if not isinstance(entry, dict):
        return None
    if set(entry) == {"plainObject"} and entry["plainObject"] is True:
        return dict(kind="object", type="System.Object", fields={})
    if set(entry) == {"utf16"}:
        raw = entry["utf16"]
        if not isinstance(raw, str) or not re.fullmatch(r"(?:[0-9a-f]{4}){0,64}", raw):
            raise ValueError("Expected bounded lowercase UTF-16LE bytes")
        return dict(kind="string", type="System.String", utf16=raw, fields={})
    if set(entry) in ({"element", "length"}, {"element", "length", "data"}):
        element, length = entry["element"], entry["length"]
        if (type(length) is not int or not 0 <= length <= MAX_LENGTH
                or type(element) not in (int, str)):
            raise ValueError("Expected a bounded zero-initialized vector")
        type_name = reference_kind(cases.layout, element, cases.namespace).removeprefix("ref:") + "[]"
        spec = dict(kind="vector", type=type_name, length=length, fields={})
        # Scalar elements are initialized from `data` (default zero) and
        # compared after every call on both runners.
        try:
            scalar = cases.scalar(element) if not cases.layout.is_ref(element) else None
        except Gap:
            scalar = None
        data = entry.get("data", ["0"] * length)
        if scalar is not None:
            if (not isinstance(data, list) or len(data) != length
                    or any(not isinstance(bits, str) or not re.fullmatch(r"[0-9a-f]{1,16}", bits) for bits in data)):
                raise ValueError("Expected one lowercase hexadecimal value per vector element")
            spec["elements"] = dict(kind=scalar, data=data)
        elif "data" in entry:
            raise ValueError("Only scalar vector elements take fixture data")
        return spec
    return None


def reference_value(cases, objects, value, kind):
    if value is None:
        return None
    if isinstance(value, str) and value in objects:
        obj = objects[value]
        accepted = {obj["type"], "System.Object"}
        if "owner" in obj and cases.layout.is_ref(obj["owner"]):
            accepted.update(cases.type_name(owner) for owner in cases.receiver_owners(obj["owner"]))
        elif obj.get("boxed"):
            accepted = {"System.Object"}
        elif "owner" in obj:
            raise ValueError("Reference fixture cannot use an unboxed value")
        elif isinstance(obj.get("referenceElement"), int):
            accepted.update(cases.type_name(owner) + "[]" for owner in cases.receiver_owners(obj["referenceElement"])
                            if cases.layout.is_ref(owner))
        if kind.removeprefix("ref:") in accepted:
            return value
    raise ValueError(f"Expected a matching named reference or null for {kind}")
