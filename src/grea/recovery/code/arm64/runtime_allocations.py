"""Lower allocation at runtime entries whose native ABI has been identified."""

import re

from .components import projected_type_definitions
from .layout import ByReference, Gap, ReferenceVector, WIDTH, method_name
from .lowering import Value, clobber_call_registers, read_reg


def class_operand(layout, index):
    # A1 already proves the slot's tag and initialization. Decode an SZARRAY
    # through the registered descriptor instead of treating it as a TypeDef.
    if layout.descriptor(index)[1] >> 16 & 255 == 0x1D:
        kind = layout.signature_kind(index)
        if isinstance(kind, ReferenceVector) and kind.rank == 1:
            return "metadata-array-class", kind
        raise Gap("unproven registered vector class")
    return "metadata-class", layout.kind(index)


def declared_methods(layout, owner):
    definition = layout.types[owner]
    start = definition["methodStart"]
    return layout.methods[start:start + definition["methodCount"]]


def plain_object(layout, kind, method):
    # The standalone projection has no inherited CLR layout, finalizer, or
    # implicit class constructor. Reject classes that need any of those.
    if kind == "object":
        return True
    if not isinstance(kind, int) or not layout.is_ref(kind):
        return False
    definition = layout.types[kind]
    if definition["flags"] & 0x10A0 or definition["genericContainerIndex"] >= 0:
        return False
    if layout.signature_registration.parent(kind) != "object":
        return False
    for member in declared_methods(layout, kind):
        if member["name"] == "Finalize":
            return False
        if member["name"] == ".cctor" and member["index"] != method["index"]:
            return False
    return True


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
        if klass.kind != "metadata-class" or not plain_object(layout, kind, lower.method):
            raise Gap("unproven projected object allocation type or initialization")
        expression = f"new {layout.type_name(kind)}()"
        evidence = {"typeIndex": kind}
    else:
        kind = klass.address
        if klass.kind != "metadata-array-class" or not array_element(layout, kind.element):
            raise Gap("unproven projected vector element type")
        # The identified Array::New adapter clears x1's upper half. Outside
        # the positive signed-int domain CLR and IL2CPP limits can diverge.
        count = read_reg(regs, "w1").immediate
        if count is None or not 0 <= count <= 0x7FFFFFFF:
            raise Gap("unproven nonnegative native vector length")
        spelling = layout.type_name(kind)
        element = spelling
        while element.endswith("[]"):
            element = element[:-2]
        expression = f"new {element}[{count}]{spelling[len(element) + 2:]}"
        evidence = {"length": count, "arrayType": spelling}
    lower.types.update(projected_type_definitions(kind))
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"var {name} = {expression};")
    clobber_call_registers(regs)
    regs["g0"] = Value(kind, name, 64, nonnull=True, allocation=pc)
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
