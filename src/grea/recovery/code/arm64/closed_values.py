"""Inflate sequential v29 value fields without treating open offsets as instance offsets."""

from dataclasses import replace

from .layout import ClosedReference, Gap, ReferenceVector
from .player_specializations import projected_signature_kind


def closed_value(layout, kind):
    return isinstance(kind, ClosedReference) and not layout.is_ref(kind)


def _member(layout, field, context):
    index = layout.fields[field.index]["typeIndex"]
    return projected_signature_kind(layout.signature_registration, index, context=context)


def byref_like(layout, kind):
    if isinstance(kind, ReferenceVector):
        return byref_like(layout, kind.element)
    if isinstance(kind, ClosedReference):
        return byref_like(layout, kind.definition) or any(byref_like(layout, arg) for arg in kind.arguments)
    return isinstance(kind, int) and bool(layout.bits[kind] & 0x10000)


def inflated_fields(layout, kind):
    owner = kind.definition
    # v29: sequential, default packing and class size, no specified packing
    # and a sealed value definition for stack-only records. A ref struct
    # may contain another ref struct but cannot itself be a type argument.
    stack_only = byref_like(layout, owner)
    if (layout.types[owner]["flags"] & 0x18 != 8 or layout.bits[owner] & 0xffc3 != 0xc01
            or stack_only and not layout.types[owner]["flags"] & 0x100
            or any(byref_like(layout, arg) for arg in kind.arguments)):
        raise Gap("unproven closed generic value ABI")
    _, parameters = layout.signature_registration.generic_parameters(owner)
    if len(kind.arguments) != len(parameters):
        raise Gap("mismatched generic class arity")
    labels = {f"T{i}" for i in range(len(parameters))}
    for field in layout.instance_fields(owner):
        if field.name in labels:
            raise Gap("ambiguous generic value member name")
        member = _member(layout, field, kind)
        if not stack_only and byref_like(layout, member):
            raise Gap("unproven closed generic value ABI")
        yield replace(field, kind=member)


def declaration_field(layout, field):
    """All instantiations share a single declaration using the original VAR ordinals."""
    owner = field.owner
    if not field.static and layout.types[owner]["genericContainerIndex"] >= 0:
        _, params = layout.signature_registration.generic_parameters(owner)
        context = ClosedReference(owner, tuple(f"T{i}" for i in range(len(params))))
        return replace(field, kind=_member(layout, field, context), offset=-16 if layout.bits[owner] & 1 else 0)
    return field
