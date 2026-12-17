"""Bind the single reference slot of a v29 closed generic class."""

from dataclasses import replace
from hashlib import sha256

from .layout import Gap, identifier
from .runtime_allocations import declared_methods


def closed_slot(layout, closed, *, initialized=False):
    """Keep the shared declaration distinct from the actual type at a use."""
    owner = closed.definition
    definition = layout.types[owner]
    if (not layout.is_ref(closed) or definition["genericContainerIndex"] < 0
            or definition["flags"] & 0x20 or definition["flags"] & 0x18 == 0x10):
        raise Gap("unproven static field layout")
    if not initialized and (layout.bits[owner] & 8 or any(
            m["name"] == ".cctor" for m in declared_methods(layout, owner))):
        raise Gap("static field requires managed class initialization")
    start = definition["fieldStart"]
    members = layout.fields[start:start + definition["fieldCount"]]
    statics = []
    for member in members:
        datum, flags = layout.descriptor(member["typeIndex"])
        if flags & 0x50 == 0x10:
            statics.append((member, datum, flags))
    if len(statics) != 1:
        raise Gap("unproven static field layout")
    member, datum, flags = statics[0]
    if flags & 0x7f000100 or flags >> 16 & 255 != 0x13:
        raise Gap("unsupported registered static field storage")
    registration = layout.signature_registration
    first, params = registration.generic_parameters(owner)
    ordinal = datum - first
    if not 0 <= ordinal < len(params) or len(params) != len(closed.arguments):
        raise Gap("unbound generic static field parameter")
    kind = closed.arguments[ordinal]
    # Open definitions may register zero size. Only a sole, non-thread
    # static reference can be placed at zero without a preceding extent.
    size, _ = layout.globals.static_layout(owner)
    slots = registration.inflated_static_fields(closed)
    if (size not in (0, 8) or not layout.is_ref(kind) or slots.keys() != {0}
            or slots[0].index != member["index"] or slots[0].kind != kind):
        raise Gap("unproven static field layout")
    names = {identifier(f["name"]) for f in members}
    name = f"__GreaStatic_{member['index']}"
    while name in names:
        name += "_"
    field = replace(slots[0], name=name, static=True)
    return field, replace(field, kind=f"T{ordinal}"), bool(flags & 0x20)


def initializer_body(layout, closed, ctor):
    """Match a unique registered .cctor specialization, keeping the exact closed identity."""
    registration = layout.signature_registration
    owner = closed.definition
    if (not layout.bits[owner] & 8 or not layout.is_ref(closed)
            or layout.types[owner]["flags"] & 0x20
            or len(registration.generic_parameters(owner)[1]) != len(closed.arguments)):
        raise Gap("unproven closed class initialization")
    exact, shared = [], []
    canonical = registration.canonical_arguments(closed.arguments)
    for address in registration.implementations(ctor["index"]):
        for spec, (method, instance, args) in registration.bodies[address]:
            if method != ctor["index"] or instance < 0 or args != -1:
                continue
            actual = registration.instance_arguments(instance)
            if actual == closed.arguments:
                exact.append((spec, address))
            elif actual == canonical:
                shared.append((spec, address))
    matches = exact or shared
    if len(matches) != 1 or matches[0][1] not in layout.elf.extents:
        raise Gap("unproven closed initializer registration")
    spec, address = matches[0]
    off, size = layout.elf.extents[address]
    return dict(methodSpec=spec, rva=address, shared=not exact,
                bodySha256=sha256(layout.elf.data[off:off+size]).hexdigest())


def emit_closed_init(lower, pc, target, klass, lines):
    from .open_closure import Boundary
    from .runtime_class_init import class_initializer

    owner = klass.address
    ctor = class_initializer(lower.layout, owner.definition)
    _, tag, index = lower.layout.globals.direct_slot(klass.literal_slot)
    if (not ctor or not getattr(lower.bindings, "open_closure", False) or lines is None
            or tag != 1 or lower.layout.signature_kind(index) != owner):
        raise Gap("unproven closed class initialization")
    body = initializer_body(lower.layout, owner, ctor)
    boundary = Boundary(ctor["index"], class_init=index)
    lower.open_specs[boundary] = ("void", ())
    lines.append(f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}();")
    lower.features.update(("open-class-initialization", "managed-class-initialization", "closed-class-guard"))
    return dict(pc=pc, target=target, runtime="classInit", metadataSlot=klass.literal_slot,
                signatureTypeIndex=index, typeIndex=owner.definition, initializerBody=body,
                classInitBoundary=boundary.key)
