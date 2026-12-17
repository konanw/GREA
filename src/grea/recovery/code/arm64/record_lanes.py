"""Classify enum and managed reference leaves without interpreting native pointers as scalars."""

from dataclasses import replace

from .layout import ClosedReference, Gap, WIDTH


def resolve_reference_field(layout, field, *, include_values=False):
    if field.kind is None:
        try:
            kind = layout.signature_kind(layout.fields[field.index]["typeIndex"])
        except Gap:
            return field
        if layout.is_ref(kind) or include_values and isinstance(kind, ClosedReference):
            return replace(field, kind=kind)
    return field


def leaf_width(layout, kind):
    if layout.is_ref(kind):
        return 8
    if kind in WIDTH:
        return WIDTH[kind]
    if isinstance(kind, int) and layout.bits[kind] & 2:
        return WIDTH[layout.scalar(kind)]
    return None


def mark_lane(lowerer, leaf):
    if lowerer.layout.is_ref(leaf.kind):
        lowerer.features.add("reference-value-lane")
    elif isinstance(leaf.kind, int) and lowerer.layout.bits[leaf.kind] & 2:
        lowerer.features.add("enum-value-lane")
