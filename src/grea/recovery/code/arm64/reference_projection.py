"""Exact reference conversions requiring additional standalone type declarations."""

from .components import projected_type_definitions
from .layout import ClosedReference, Gap
from .registered_fields import reference_ancestry


def equivalent_signature(source, target):
    """Two spellings of the same SZARRAY can also occur inside a MethodSpec."""
    from .array_elements import vector_element

    if source == target:
        return True
    if isinstance(source, ClosedReference) and isinstance(target, ClosedReference):
        return (source.definition == target.definition and len(source.arguments) == len(target.arguments)
                and all(equivalent_signature(a, b) for a, b in zip(source.arguments, target.arguments)))
    element = vector_element(source)
    other = vector_element(target)
    return element is not None and other is not None and equivalent_signature(element, other)


def definition(kind):
    return kind.definition if isinstance(kind, ClosedReference) else kind


def vector_conversion(lower, value, target):
    """Preserve array identity at a typed consumer, never reinterpret a byref slot."""
    from .array_elements import vector_element

    dest = vector_element(target)
    if dest is None or value.width != 64 or value.defined_low:
        return False
    if (value.kind == "object" and value.tested_vector is not None
            and equivalent_signature(value.tested_vector, target)):
        lower.features.add("tested-vector-conversion")
        return True
    source = vector_element(value.kind)
    if source is None or not lower.layout.is_ref(source) or not lower.layout.is_ref(dest):
        return False
    if dest != "object" and not (isinstance(source, (int, ClosedReference))
                                 and isinstance(dest, (int, ClosedReference))
                                 and project_upcast(lower, source, dest)):
        return False
    lower.features.add("covariant-vector-conversion")
    return True


def interface_only(layout, tid):
    """A projected interface supplies identity, never an implementation or storage."""
    entry = layout.types[tid]
    if entry.get("fieldCount") != 0 or entry.get("parentTypeIndex") != -1:
        return False
    first, count = entry["methodStart"], entry["methodCount"]
    return not count or (0 <= first <= len(layout.methods) - count and all(
        method["declaringType"] == tid and method["flags"] & 0x400
        for method in layout.methods[first:first + count]))


def declared_edge(layout, source, target, interface):
    """Check the closed edge and recover its declaration with positional type parameters."""
    registration = layout.signature_registration
    owner = definition(source)
    entry = layout.types[owner]
    if owner == definition(target):
        return None
    if entry["flags"] & 0x20:
        if not interface or not interface_only(layout, owner):
            return None
        # Reject cyclic declarations even when a different construction of
        # the same generic definition occurs on the return path.
        pending, seen = [target], set()
        while pending:
            base = pending.pop()
            tid = definition(base)
            if tid == owner or not isinstance(tid, int) or not layout.types[tid]["flags"] & 0x20:
                return None
            if tid not in seen:
                seen.add(tid)
                if layout.types[tid].get("interfacesCount"):
                    pending.extend(registration.interfaces(base))
    context = source
    if isinstance(source, ClosedReference):
        arity = len(registration.generic_parameters(owner)[1])
        if len(source.arguments) != arity:
            return None
        context = ClosedReference(owner, tuple(f"T{i}" for i in range(arity)))
    elif entry["genericContainerIndex"] >= 0:
        return None
    if interface:
        if not entry.get("interfacesCount") or not interface_only(layout, definition(target)):
            return None
        # Do not emit two interface constructions that could unify for some T.
        matches = [item for item in registration.interfaces(context) if definition(item) == definition(target)]
        if len(matches) == 1 and target in registration.interfaces(source):
            return matches[0]
    elif isinstance(source, ClosedReference):
        index = entry["parentTypeIndex"]
        if index >= 0 and registration.generic_type(index, source) == target:
            return registration.generic_type(index, context)
    return None


def project_upcast(lower, source, target):
    """Commit the declaration path only after reaching the exact target."""
    layout = lower.layout
    interface = bool(layout.types[definition(target)]["flags"] & 0x20)
    concrete, extra = {}, set()
    child = source
    chain = reference_ancestry(layout, source)
    try:
        while child != target:
            if interface and (edge := declared_edge(layout, child, target, True)) is not None:
                extra.add((definition(child), edge))
                break
            step = next(chain, None)
            if step is None:
                return False
            child, parent = step
            if isinstance(child, ClosedReference):
                edge = declared_edge(layout, child, parent, False)
                if edge is None or definition(edge) != definition(parent):
                    return False
                extra.add((child.definition, edge))
            else:
                concrete[child] = parent
            child = parent
    except Gap:
        return False
    lower.receiver_bases.update(concrete)
    lower.declared_bases.update(extra)
    lower.types.update(projected_type_definitions(target))
    if concrete:
        lower.features.add("reference-upcast")
    if interface:
        lower.features.add("interface-upcast")
    if any(not layout.types[definition(edge)]["flags"] & 0x20 for _, edge in extra):
        lower.features.add("generic-base-upcast")
    return True


def declaration_bases(layout, edges):
    """Keep the single class base first and interface names deterministic."""
    bases, interfaces = {}, set()
    for owner, edge in edges:
        if layout.types[owner]["flags"] & 0x20:
            interfaces.add(owner)
        if layout.types[definition(edge)]["flags"] & 0x20:
            interfaces.add(definition(edge))
        bases.setdefault(owner, []).append(edge)
    for items in bases.values():
        items.sort(key=lambda item: (definition(item) in interfaces, layout.type_name(item)))
    return bases, interfaces
