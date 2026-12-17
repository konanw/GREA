"""Lower allocation at runtime entries whose native ABI has been identified."""

import re

from .components import projected_type_definitions
from .layout import ByReference, ClosedReference, Gap, ReferenceVector, WIDTH, method_name
from .lowering import Value, clobber_call_registers, read_reg, unsigned
from .vector_bounds import bound, INT_MAX


def class_operand(layout, index):
    # A1 already proves the slot's tag and initialization. Decode an SZARRAY
    # through the registered descriptor instead of treating it as a TypeDef.
    if layout.descriptor(index)[1] >> 16 & 255 == 0x1D:
        kind = layout.signature_kind(index)
        if isinstance(kind, ReferenceVector) and kind.rank == 1:
            return "metadata-array-class", kind
        raise Gap("unproven registered vector class")
    if layout.descriptor(index)[1] >> 16 & 255 == 0x15:
        # Keep all arguments for allocation and static storage identity.
        kind = layout.signature_kind(index)
        if isinstance(kind, ClosedReference) and layout.is_ref(kind):
            return "metadata-class", kind
    return "metadata-class", layout.kind(index)


def declared_methods(layout, owner):
    definition = layout.types[owner]
    start = definition["methodStart"]
    return layout.methods[start:start + definition["methodCount"]]


# Roots whose instances need runtime state beyond zeroed fields and a class.
_SPECIAL_ROOTS = {("mscorlib", "System", "Delegate"), ("mscorlib", "System", "MulticastDelegate"),
                  ("UnityEngine.CoreModule", "UnityEngine", "Object")}


def plain_ancestry(layout, kind):
    """Walk registered base types, substituting each closed class's actual arguments."""
    registration = layout.signature_registration
    seen = set()
    current = kind
    while True:
        owner = current.definition if isinstance(current, ClosedReference) else current
        if owner in seen:
            return False
        seen.add(owner)
        if isinstance(current, ClosedReference):
            index = layout.types[owner]["parentTypeIndex"]
            if index < 0:
                return False
            parent = registration.generic_type(index, current)
        else:
            parent = registration.parent(owner)
        if parent == "object":
            return True
        closed = isinstance(parent, ClosedReference)
        base = parent.definition if closed else parent
        if (not isinstance(base, int) or not layout.is_ref(parent)
                or (layout.types[base]["genericContainerIndex"] >= 0) != closed
                or layout.types[base]["flags"] & 0x120
                or (layout.assembly[base], *layout.names[base]) in _SPECIAL_ROOTS
                or any(member["name"] == "Finalize" for member in declared_methods(layout, base))):
            return False
        current = parent


def plain_object(layout, kind, method, *, initializer=False, inherited=False):
    # Object::New only zeroes the instance and stores its class. The
    # projection matches that for classes without finalizers. Base classes
    # are accepted when the caller opts in; a class constructor only when the
    # caller runs it explicitly.
    if kind == "object":
        return True
    if not isinstance(kind, int) or not layout.is_ref(kind):
        return False
    definition = layout.types[kind]
    if definition["flags"] & 0x10A0 or definition["genericContainerIndex"] >= 0:
        return False
    if layout.signature_registration.parent(kind) != "object" and not (inherited and plain_ancestry(layout, kind)):
        return False
    for member in declared_methods(layout, kind):
        if member["name"] == "Finalize":
            return False
        if member["name"] == ".cctor" and member["index"] != method["index"] and not initializer:
            return False
    return True


def closed_generic_object(layout, kind):
    """Return the .cctor MethodDef that Object::New runs for this closed class, or 0 if none.

    The projection declares the generic definition without members, so every
    constructor and member call stays an open boundary. Returns None if the
    class cannot be allocated in the projection at all.
    """
    if not isinstance(kind, ClosedReference) or not layout.is_ref(kind):
        return None
    definition = layout.types[kind.definition]
    if definition["flags"] & 0x10A0 or definition["genericContainerIndex"] < 0:
        return None
    if layout.signature_registration.parent(kind.definition) != "object" and not plain_ancestry(layout, kind):
        return None
    cctors = []
    for member in declared_methods(layout, kind.definition):
        if member["name"] == "Finalize":
            return None
        if member["name"] == ".cctor":
            cctors.append(member["index"])
    if len(cctors) > 1:
        return None
    return cctors[0] if cctors else 0


def vector_record(layout, element):
    """Only project records with a primitive field covering every byte."""
    if not isinstance(element, int) or layout.bits[element] & 3 != 1:
        return None
    record = layout.value_record(element)
    if (not record.register_layout or sum(leaf.size for leaf in record.leaves) != record.size
            or any(layout.is_ref(leaf.kind) or leaf.kind in ("nint", "nuint")
                   or any(layout.bits[field.owner] & 0x10000 for field in leaf.path)
                   or isinstance(leaf.kind, int) and vector_enum(layout, leaf.kind) is None
                   for leaf in record.leaves)):
        raise Gap("unproven packed primitive vector record")
    return record


def vector_enum(layout, kind):
    if not isinstance(kind, int) or layout.bits[kind] & 3 != 3:
        return None
    scalar = layout.scalar(kind)
    if scalar not in ("sbyte", "byte", "short", "ushort", "int", "uint", "long", "ulong"):
        raise Gap("unproven vector enum underlying type")
    return scalar


def array_element(layout, kind):
    # Each element must already have a standalone representation with known
    # zero initialization. Standalone value records can omit native members.
    return kind in WIDTH or (isinstance(kind, int) and layout.is_ref(kind)) or (
        isinstance(kind, ReferenceVector) and kind.rank == 1 and array_element(layout, kind.element))


def emit_allocation(lower, pc, target, role, regs, lines):
    klass = read_reg(regs, "x0")
    layout = lower.layout
    if role == "objectNew":
        kind = klass.address
        from .delegate_construction import allocation_site

        delegate = allocation_site(lower, pc, klass)
        if delegate is not None:
            evidence = delegate
            lower.features.add("delegate-allocation")
        elif klass.kind == "metadata-class" and isinstance(kind, ClosedReference):
            cctor = closed_generic_object(layout, kind)
            if cctor is None:
                raise Gap("unproven projected object allocation type or initialization")
            _, _, type_index = layout.globals.direct_slot(klass.literal_slot)
            evidence = {"signatureTypeIndex": type_index}
            if cctor:
                # Object::New runs Runtime::ClassInit after allocation. The
                # host implements this unrecovered initializer.
                if lower.bindings is None or not getattr(lower.bindings, "open_closure", False):
                    raise Gap("closed generic allocation requires an open class initializer")
                from .open_closure import Boundary

                boundary = Boundary(cctor, class_init=type_index)
                lines.append(f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}();")
                lower.open_specs[boundary] = ("void", ())
                lower.features.add("open-class-initialization")
                evidence["classInitBoundary"] = boundary.key
            lower.features.add("closed-generic-allocation")
        elif klass.kind != "metadata-class" or not plain_object(layout, kind, lower.method, initializer=True, inherited=True):
            from .host_allocation import host_constructor

            evidence = host_constructor(lower, pc, klass)
            if evidence is None:
                raise Gap("unproven projected object allocation type or initialization")
            lower.features.add("host-object-constructor")
        else:
            evidence = {"typeIndex": kind}
            from .runtime_class_init import class_initializer, run_initializer, trivial_initializer

            ctor = class_initializer(layout, kind) if isinstance(kind, int) else None
            # Object::New ends with Runtime::ClassInit; inside its own .cctor
            # that call returns at once, as the holder's recursive Run does.
            if ctor is not None and ctor["index"] != lower.method["index"] and not trivial_initializer(lower, ctor):
                run_initializer(lower, kind, ctor, lines)
                evidence["initializer"] = ctor["index"]
        expression = f"new {layout.type_name(kind)}()"
    else:
        kind = klass.address
        if klass.kind != "metadata-array-class":
            raise Gap("unproven projected vector element type")
        record = vector_record(layout, kind.element)
        if record is not None:
            from .player_aggregates import use_record

            use_record(lower, record)
            lower.features.add("record-vector-allocation")
        elif vector_enum(layout, kind.element) is not None:
            lower.features.add("enum-vector-allocation")
        elif not array_element(layout, kind.element):
            raise Gap("unproven projected vector element type")
        # The identified Array::New adapter clears x1's upper half.
        word = read_reg(regs, "w1")
        maximum = bound(word)
        spelling = layout.type_name(kind)
        count = word.immediate
        overflow = None
        if maximum is None or not 0 <= maximum <= INT_MAX:
            from .vector_overflow import overflow_escapes, overflow_site

            if (not word.defined_low and lower.code[lower.pc[pc]][1] == "bl"
                    and overflow_escapes(layout.elf, lower.code[0][0], len(lower.code) * 4, pc)):
                overflow = overflow_site(lower.bindings.runtime, target)
            if overflow is None:
                raise Gap("unproven nonnegative native vector length")
            maximum, count = INT_MAX, None
        evidence = {"length": count, "arrayType": spelling}
        if count is None:
            # The differential fixture binds this range to the actual BL return PC.
            if lower.code[lower.pc[pc]][1] != "bl":
                raise Gap("dynamic vector length requires a direct allocation call")
            count = f"unchecked((int)({unsigned(word, 32)}))"
            if overflow is not None:
                from .vector_overflow import MESSAGE

                lower.locals += 1
                local = f"{lower.local_prefix}{lower.locals}"
                lines.append(f"int {local} = {count};")
                lines.append(f'if ({local} < 0) throw new global::System.OverflowException("{MESSAGE}");')
                count = local
                evidence["overflowPc"] = overflow
                lower.features.add("checked-vector-length")
            evidence["lengthMax"] = maximum
            lower.features.add("dynamic-vector-length")
        element = spelling
        while element.endswith("[]"):
            element = element[:-2]
        expression = f"new {element}[{count}]{spelling[len(element) + 2:]}"
    lower.types.update(projected_type_definitions(kind))
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    if pc in getattr(lower, "exception_sites", {}):
        lower.call_local = name, kind
    lines.append(f"var {name} = {expression};")
    clobber_call_registers(regs)
    regs["g0"] = Value(kind, name, 64, nonnull=True, allocation=pc,
                       exact_vector=kind if role == "arrayNew" else None,
                       vector_length=evidence.get("length") if role != "objectNew" else None)
    lower.features.add("object-allocation" if role == "objectNew" else "vector-allocation")
    lower.call_bindings.append(dict(pc=pc, target=target, runtime=role, metadataSlot=klass.literal_slot, **evidence))


def constructor_marker(method):
    return "GreaConstructor_M" + str(method["index"])


def fuse_constructor(lower, pc, target, receiver, arguments, regs, lines):
    # Only merge if the native interval emitted no intervening effects and
    # no constructor argument refers to the allocated (preconstruction) object.
    kind = receiver.kind
    if kind != target["declaringType"] or receiver.allocation is None:
        return False
    typename = lower.layout.type_name(kind)
    raw = f"var {receiver.text} = new {typename}();"
    if not lines or lines[-1] != raw or target["flags"] & 0x1C10 != 0x1800:
        return False
    if any(isinstance(param, ByReference) for param, _ in lower.layout.parameters(target, lower.signature_kind)):
        return False
    if any(re.search(r"\b" + re.escape(receiver.text) + r"\b", arg) for arg in arguments):
        return False
    if "host-object-constructor" in lower.features:
        from .host_allocation import emit_host_constructor

        if emit_host_constructor(lower, pc, target, receiver, arguments, regs, lines):
            clobber_call_registers(regs)
            return True
    lower.dependencies.add(target["index"])
    marker = f"default({typename}.{constructor_marker(target)})"
    lines[-1] = f"var {receiver.text} = new {typename}({', '.join([marker, *arguments])});"
    lower.allocation_constructors.add(target["index"])
    lower.features.add("fused-object-constructor")
    lower.call_bindings.append(dict(pc=pc, target=lower.layout.method_address(target),
                                    constructor=target["index"], allocationPc=receiver.allocation))
    clobber_call_registers(regs)
    return True


def render_constructors(layout, owner, constructors):
    if not constructors:
        return []
    name = layout.type_name(owner)
    lines = [f"        public {name}() {{ }}"]
    for mid in sorted(constructors):
        method = layout.methods[mid]
        marker = constructor_marker(method)
        params = list(layout.parameters(method, layout.signature_kind))
        # Give every native signature a distinct overload, while keeping the
        # parameterless projection constructor for raw Object::New.
        tag = "_greaConstructor"
        while any(p == tag for _, p in params):
            tag += "_"
        declaration = ", ".join([f"{marker} @{tag}", *(f"{layout.type_name(k)} @{p}" for k, p in params)])
        arguments = ", ".join("@" + p for _, p in params)
        lines.extend([f"        internal readonly struct {marker} {{ }}",
                      f"        internal {name}({declaration}) => {method_name(method)}({arguments});"])
    return lines
