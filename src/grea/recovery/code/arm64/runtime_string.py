"""Recognize only the framework-owned System.String.Empty storage."""

from .layout import Gap
from .runtime_class_init import declared_methods


def empty_string_field(layout, index):
    owner, bits = layout.descriptor(index)
    if (bits != 0x0E0000 or owner >= len(layout.types) or layout.types[owner]["byvalTypeIndex"] != index
            or layout.assembly[owner] not in ("mscorlib", "System.Private.CoreLib")
            or layout.names[owner] != ("System", "String") or layout.bits[owner] & 1
            or layout.types[owner]["genericContainerIndex"] >= 0
            or any(m["name"] == ".cctor" for m in declared_methods(layout, owner))):
        raise Gap("unproven framework string class")
    size, members = layout.globals.static_layout(owner)
    if size != 8 or len(members) != 1:
        raise Gap("unproven framework string static layout")
    (offset, field, attrs), = members
    # Public static initonly string. Reject RVA storage, literals, modifiers
    # and descriptors that name another type despite the primitive code.
    if (offset != 0 or field["name"] != "Empty" or attrs != 0x0E0036
            or layout.descriptor(field["typeIndex"]) != (owner, attrs)):
        raise Gap("unproven framework empty string field")
    return field["index"]
