"""Bind guarded FieldInfo loads to RuntimeHelpers.InitializeArray on fresh vectors."""

import re
import struct

from grea.recovery.code.il2cpp_arrays import PRIMITIVE_WIDTHS, array_items

from .layout import Gap, ReferenceVector
from .lowering import clobber_call_registers, integer, reg_key
from .runtime_allocations import vector_enum


def initializer_method(layout, method):
    if not method or method["name"] != "InitializeArray":
        return False
    owner = method["declaringType"]
    assembly = layout.assembly[owner]
    if (assembly not in ("mscorlib", "System.Private.CoreLib")
            or layout.names[owner] != ("System.Runtime.CompilerServices", "RuntimeHelpers")
            or layout.types[owner]["genericContainerIndex"] >= 0
            or method["flags"] & 0x17 != 0x16 or method["genericContainerIndex"] >= 0
            or method["parameterCount"] != 2 or layout.kind(method["returnTypeIndex"]) != "void"):
        return False
    parameters = [k for k, _ in layout.parameters(method)]
    return (all(isinstance(k, int) and layout.assembly[k] == assembly for k in parameters)
            and [layout.names[k] for k in parameters] == [("System", "Array"), ("System", "RuntimeFieldHandle")]
            and layout.is_ref(parameters[0]) and layout.bits[parameters[1]] & 3 == 1
            and (payload := layout.payload(parameters[1])) is not None and payload.kind == "nint")


def initializer_blob(layout, slot, index):
    """Cross-check the hashed field default against native registered storage."""
    blob = layout.signature_registration.static_array_blob(slot, index)
    signature = layout.fields[blob["metadataFieldIndex"]]["typeIndex"]
    _, flags = layout.descriptor(signature)
    if flags & 0x170 != 0x130:  # static, initonly, has RVA, not literal
        raise Gap("array initializer requires a readonly RVA field")
    kind = layout.kind(signature)
    size = PRIMITIVE_WIDTHS.get(kind)
    if isinstance(kind, int) and layout.bits[kind] & 3 == 1 and not layout.types[kind]["fieldCount"]:
        elf = layout.elf
        pointer = elf.pointer(layout.size_ptrs + 8 * kind)
        if pointer:
            boxed, native = struct.unpack_from("<Ii", elf.data, elf.offset(pointer, 8))
            if boxed == 16 + native:
                size = native
    if size != blob["bytes"]:
        raise Gap("array initializer field storage size differs from payload")
    return blob


def initialize_array(lower, pos, regs, frame, lines):
    """Recognize a FieldInfo load before or after the private array alias is saved."""
    array = regs.get("g0")
    pc, _, text = lower.code[pos]
    if (array is None or array.allocation not in (pc - 4, pc - 20) or not array.nonnull
            or not isinstance(array.kind, ReferenceVector) or array.kind.rank != 1
            or array.vector_length is None
            or not lines or lower.code[0][0] in getattr(lower.layout.elf, "exception_tables", ())
            or not (load := re.fullmatch(r"x1, \[(x\d+)\]", text))):
        return False
    base = regs.get(reg_key(load[1]))
    if (base is None or base.kind != "literal-address" or base.address not in frame.initialized
            or pos + 1 >= len(lower.code)):
        return False
    slot, tag, index = lower.layout.globals.direct_slot(base.address)
    if tag != 4:
        return False
    late = array.allocation == pc - 20
    if late:
        if pos < 5:
            return False
        # The ordinary lowerer already executed the GOT reload and alias
        # save. Require those exact effects and the same live arguments.
        page, pointer, clear, save = lower.code[pos - 4:pos]
        if (page[1] != "adrp" or pointer[1] != "ldr" or regs.get("g2") != integer(0, 64)
                or save[1] != "mov"):
            return False
        call = lower.code[pos + 1]
    elif pos + 3 < len(lower.code):
        clear, save, call = lower.code[pos + 1:pos + 4]
    else:
        return False
    if clear[1:] != ("mov", "x2, xzr") or call[1] != "bl":
        return False
    target = int(call[2][1:], 0)
    method = lower.targets.get(target)
    if target in lower.noops or not initializer_method(lower.layout, method):
        return False
    element, count = array.kind.element, array.vector_length
    scalar = vector_enum(lower.layout, element) or element
    spelling = lower.layout.type_name(element)
    if scalar not in PRIMITIVE_WIDTHS or lines[-1] != f"var {array.text} = new {spelling}[{count}];":
        return False
    blob = initializer_blob(lower.layout, slot, index)
    try:
        items = array_items(scalar, count, blob)
        if element != scalar:
            items = [f"({spelling})({item})" for item in items]
    except ValueError as exc:
        raise Gap(str(exc)) from exc
    if save[1] == "mov" and (move := re.fullmatch(r"(x(?:19|2[0-9])), x0", save[2])):
        if late and regs.get(reg_key(move[1])) != array:
            return False
        regs[reg_key(move[1])] = array
    elif save[1] == "str" and (spill := re.fullmatch(r"x0, \[sp(?:, #(0x[\da-f]+|\d+))?\]", save[2])):
        frame.store_slot(frame.sp + int(spill[1] or "0", 0), 8, array)
    else:
        return False
    # Only an unobservable private alias intervenes. Keep a single allocation.
    lines[-1] = f"var {array.text} = new {spelling}[] {{ {', '.join(items)} }};"
    lower.features.update(("metadata-field", "vector-field-initializer"))
    lower.call_bindings.append(dict(pc=call[0], target=target, runtime="InitializeArray",
                                    methodIndex=method["index"], metadataSlot=slot, fieldRefIndex=index,
                                    metadataFieldIndex=blob["metadataFieldIndex"], payloadSha256=blob["sha256"],
                                    allocationPc=array.allocation, element=element, length=count))
    clobber_call_registers(regs)
    regs.pop("g30", None)
    return pos + (2 if late else 4)
