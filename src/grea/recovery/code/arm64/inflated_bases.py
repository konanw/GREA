"""ARM64 v29 instance layout, including closed bases of registered subclasses."""

from dataclasses import dataclass, replace

from .layout import ClosedReference, Gap, WIDTH
from .player_specializations import projected_signature_kind
from .registered_fields import instance_size


def aligned(offset, alignment):
    return (offset + alignment - 1) & -alignment


@dataclass(frozen=True)
class Instance:
    size: int
    alignment: int
    end: int  # The next subclass can reuse tail padding.
    fields: tuple


class InstanceLayouts:
    """Cache only complete, checked instances, scoped to one native image."""

    def __init__(self, layout):
        self.layout = layout
        self.checked = {}

    def resolve(self, index, context):
        return projected_signature_kind(self.layout.signature_registration, index, context=context)

    def storage(self, index, context, active):
        layout = self.layout
        _, flags = layout.descriptor(index)
        if flags & 0x7f000000:
            raise Gap("modified instance member")
        if flags >> 16 & 255 in (0x0f, 0x1b):
            # A native pointer occupies a word, but is never a projected slot.
            return None, 8, 8
        kind = self.resolve(index, context)
        if layout.is_ref(kind):
            return kind, 8, 8
        if kind in WIDTH:
            return kind, WIDTH[kind], WIDTH[kind]
        member = self.instance(kind, active)
        return kind, member.size, member.alignment

    def instance(self, kind, active=()):
        layout = self.layout
        if kind in self.checked:
            return self.checked[kind]
        closed = isinstance(kind, ClosedReference)
        tid = kind.definition if closed else kind
        if not isinstance(tid, int) or tid in active or len(active) >= 64:
            raise Gap("invalid or recursive instance layout")
        t = layout.types[tid]
        bits = layout.bits[tid]
        value = bool(bits & 1)
        explicit = t["flags"] & 0x18 == 0x10
        context = kind if closed else None
        if (t["genericContainerIndex"] >= 0) != closed or t["flags"] & 0x18 == 0x18:
            raise Gap("unbound instance declaration")
        if closed and (bits & 0xffc0 != 0xc00 or explicit
                       or len(layout.signature_registration.generic_parameters(tid)[1]) != len(kind.arguments)):
            raise Gap("unproven generic packing, size or arity")
        active = (*active, tid)
        end, alignment = (0, 1) if value else (16, 8)
        if not value and t["parentTypeIndex"] >= 0:
            parent = self.resolve(t["parentTypeIndex"], context)
            if parent != "object":
                base = parent.definition if isinstance(parent, ClosedReference) else parent
                if not isinstance(base, int) or not layout.is_ref(parent) or layout.types[base]["flags"] & 0x130:
                    raise Gap("invalid instance base")
                inherited = self.instance(parent, active)
                end, alignment = inherited.end, inherited.alignment
        pack = 0 if bits & 0x400 else (bits >> 6) & 15
        if pack > 8:
            raise Gap("invalid instance packing")
        registered = instance_size(layout, tid)
        fields = []
        members = layout.instance_fields(tid)
        expected = [i for i in range(t["fieldStart"], t["fieldStart"] + t["fieldCount"])
                    if not layout.descriptor(layout.fields[i]["typeIndex"])[1] & 0x50]
        if [f.index for f in members] != expected:
            raise Gap("missing registered instance members")
        for field in members:
            index = layout.fields[field.index]["typeIndex"]
            actual, width, natural = self.storage(index, context, active)
            step = min(natural, 1 << (pack - 1)) if pack else natural
            alignment = max(alignment, step)
            offset = field.offset if explicit else aligned(end, step)
            if offset < (0 if value else 16) or (field.offset != offset and not (
                    closed and field.offset == (-16 if value else 0))):
                raise Gap("conflicting registered instance offset")
            end = max(end, offset + width)
            fields.append(replace(field, kind=actual, offset=offset))
        size = aligned(max(1, end), alignment)
        # Explicit class sizes can include an opaque trailing buffer.
        if value and not bits & 0x800:
            size = registered - 16
        if (size < max(1, end) or size > 0xffffffff
                or (not closed or registered) and registered != size + (16 if value else 0)):
            raise Gap("conflicting registered instance size")
        result = Instance(size, alignment, end, tuple(fields))
        self.checked[kind] = result
        return result

    def audit(self):
        """Recompute every registered non-generic instance field, including derived offsets."""
        counts = dict(types=0, inferred=0, explicit=0)
        for tid, t in enumerate(self.layout.types):
            if t["genericContainerIndex"] >= 0 or not t["fieldCount"]:
                continue
            if not self.layout.instance_fields(tid) and all(
                    self.layout.descriptor(self.layout.fields[i]["typeIndex"])[1] & 0x50
                    for i in range(t["fieldStart"], t["fieldStart"] + t["fieldCount"])):
                continue
            try:
                instance = self.instance(tid)
            except Gap as error:
                raise Gap(f"TypeDef {tid}: {error}") from error
            counts["types"] += 1
            counts["explicit" if t["flags"] & 0x18 == 0x10 else "inferred"] += len(instance.fields)
        return counts

    def bases(self, owner):
        from .receiver_classes import hierarchy

        layout = self.layout
        if not hasattr(layout, "type_ptrs") or layout.types[owner]["genericContainerIndex"] >= 0:
            raise Gap("missing native type registration")
        path = hierarchy(layout, owner)
        self.instance(owner)  # Check through the concrete descendant, not just the prefix.
        for base in path[1:-1]:
            if isinstance(base, ClosedReference):
                yield base, self.instance(base).fields

    def field(self, owner, *, offset=None, index=None):
        for base, fields in self.bases(owner):
            for field in fields:
                if field.offset != offset and field.index != index:
                    continue
                kind = field.kind
                if not (kind in WIDTH or self.layout.is_ref(kind)
                        or isinstance(kind, int) and self.layout.bits[kind] & 2 and self.layout.scalar(kind) in WIDTH):
                    raise Gap("unsupported inflated member storage")
                labels = tuple(f"T{i}" for i in range(len(base.arguments)))
                if field.name in labels:
                    raise Gap("ambiguous generic field name")
                return base, field
        raise Gap("no matching inflated base slot")
