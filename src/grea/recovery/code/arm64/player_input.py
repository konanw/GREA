"""Recover Unity's legacy touch value through its registered ARM64 ABI."""

import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

from .components import exact_body, immediate, qualified
from .layout import Gap, ValueVector
from .player_calls import Operand, as_value, number
from .player_eh import plt_name


TOUCH_BYTES = 68
TOUCH_BINDING = "unity-legacy-touch-provider"


def touch_type(layout, kind):
    if (not isinstance(kind, int) or layout.assembly[kind] != "UnityEngine.InputLegacyModule"
            or layout.names[kind] != ("UnityEngine", "Touch") or layout.bits[kind] & 3 != 1):
        return False
    elf = layout.elf
    size = elf.pointer(layout.size_ptrs + 8 * kind)
    return bool(size and struct.unpack_from("<I", elf.data, elf.offset(size, 4))[0] == 16 + TOUCH_BYTES)


def get_touch_wrapper(flow, target):
    """The icall fills a private record that the wrapper copies to incoming X8."""
    elf = flow.layout.elf
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    ops = [(op, operands) for _, _, op, operands in decoder.disasm_lite(exact_body(flow.layout, target), target)]
    if (len(ops) != 28 or ops[:3] != [
            ("sub", "sp, sp, #0x70"), ("stp", "x21, x20, [sp, #0x50]"),
            ("stp", "x19, x30, [sp, #0x60]")]
            or ops[4] != ("mov", "x19, x8") or ops[6:11] != [
                ("mov", "w20, w0"), ("movi", "v0.2d, #0000000000000000"), ("str", "wzr, [sp, #0x40]"),
                ("stp", "q0, q0, [sp, #0x20]"), ("stp", "q0, q0, [sp]")]
            or ops[11] != ("cbnz", f"x8, #{target + 68:#x}")
            or ops[14][0] != "bl" or ops[15][0] != "mov" or ops[15][1] != "x8, x0"
            or ops[17:23] != [("mov", "x1, sp"), ("mov", "w0, w20"), ("blr", "x8"),
                              ("mov", "x1, sp"), ("mov", "w2, #0x44"), ("mov", "x0, x19")]
            or ops[23][0] != "bl" or ops[24:] != [
                ("ldp", "x19, x30, [sp, #0x60]"), ("ldp", "x21, x20, [sp, #0x50]"),
                ("add", "sp, sp, #0x70"), ("ret", "")]):
        return False
    cache_page = re.fullmatch(r"x21, (#[^,]+)", ops[3][1]) if ops[3][0] == "adrp" else None
    cache_load = re.fullmatch(r"x8, (\[x21, #[^,]+\])", ops[5][1]) if ops[5][0] == "ldr" else None
    page = re.fullmatch(r"x0, (#[^,]+)", ops[12][1]) if ops[12][0] == "adrp" else None
    delta = re.fullmatch(r"x0, x0, (#[^,]+)", ops[13][1]) if ops[13][0] == "add" else None
    return bool(cache_page and cache_load and ops[16] == ("str", "x0, " + cache_load[1])
                and page and delta
                and elf.name(immediate(page[1]) + immediate(delta[1])) == (
                    "UnityEngine.Input::GetTouch_Injected(System.Int32,UnityEngine.Touch&)")
                and plt_name(elf, decoder, immediate(ops[23][1])) == "memcpy")


def touch_expression(flow, original, suffix=""):
    if TOUCH_BINDING not in getattr(flow.registration, "engine_bindings", ()):
        return original, {}
    flow.counter += 1
    provider = f"legacyTouchSource{flow.counter}"
    expression = (
        f'(global::System.AppDomain.CurrentDomain.GetData("GREA.Unity.LegacyTouches") '
        f'is global::System.Func<global::UnityEngine.Touch[]> {provider} '
        f'? {provider}(){suffix} : {original})'
    )
    return expression, {"engineBinding": TOUCH_BINDING}


def touch_call(flow, method, target):
    layout, owner = flow.layout, method["declaringType"]
    name = method["name"]
    if any(start <= flow.pc < end for start, end, _, _ in flow.eh):
        return False
    input_type = layout.names[owner] == ("UnityEngine", "Input")
    if (input_type and name in ("get_touchCount", "get_touches")
            and TOUCH_BINDING in getattr(flow.registration, "engine_bindings", ())):
        kind = flow.registration.kind(method["returnTypeIndex"])
        valid_return = (kind == "int" if name == "get_touchCount" else
                        isinstance(kind, ValueVector) and touch_type(layout, kind.element))
        if (method["flags"] & 0x817 != 0x816 or method["parameterCount"] or method["genericContainerIndex"] >= 0
                or not valid_return or flow.read("x0") != number(0, 64)):
            raise Gap("unproven Unity legacy touch query")
        original = "global::UnityEngine.Input." + name[4:]
        expr, binding = touch_expression(flow, original, ".Length" if kind == "int" else "")
        value = flow.local(kind, expr)
        flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target, **binding))
        flow.clobber()
        flow.regs["g0"] = value
        return True
    if input_type and name == "GetTouch":
        kind = flow.registration.kind(method["returnTypeIndex"])
        destination = flow.regs.get("g8")
        if (method["flags"] & 0x17 != 0x16 or method["genericContainerIndex"] >= 0
                or [k for k, _ in layout.parameters(method, flow.registration.kind)] != ["int"]
                or not touch_type(layout, kind) or not destination or destination.kind != "stack"
                or flow.read("x1") != number(0, 64) or not get_touch_wrapper(flow, target)):
            raise Gap("unproven legacy touch struct return")
        index = as_value(layout, flow.read("w0"), "int")
        expr, binding = touch_expression(flow, f"global::UnityEngine.Input.GetTouch({index})", f"[{index}]")
        flow.counter += 1
        value = f"nativeValue{flow.counter}"
        flow.lines.append(f"{qualified(layout, kind)} {value} = {expr};")
        flow.frame.store(destination.data, TOUCH_BYTES, Operand("byval", value, kind, TOUCH_BYTES * 8))
        flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target, indirectReturnBytes=TOUCH_BYTES, **binding))
        flow.clobber()
        return True
    if name not in ("get_phase", "get_position") or not touch_type(layout, owner):
        return False
    receiver = flow.regs.get("g0")
    if receiver and receiver.kind == "stack":
        receiver = flow.frame.slots.get((receiver.data, TOUCH_BYTES))
    if not receiver or receiver.kind != "byval" or receiver.data != owner:
        return False
    prop = flow.registration.declared_property(method)
    field_offset = 36 if name == "get_phase" else 4
    field = layout.field_map(owner).get(field_offset)
    expected_field = "m_Phase" if name == "get_phase" else "m_Position"
    expected_load = ("ldr", "w0, [x0, #0x24]") if name == "get_phase" else ("ldp", "s0, s1, [x0, #4]")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    ops = [(op, operands) for _, _, op, operands in decoder.disasm_lite(exact_body(layout, target), target)]
    if (method["flags"] & 0x17 != 6 or not prop or prop.getter != method["index"]
            or not field or field.name != expected_field or prop.kind != field.kind
            or flow.read("x1") != number(0, 64) or ops != [expected_load, ("ret", "")]):
        raise Gap("unproven direct touch value getter")
    expr = f"{receiver.text}.{prop.name}"
    if name == "get_phase":
        result = {"g0": flow.local(field.kind, expr)}
    else:
        from .player_aggregates import float_return

        result = {f"v{i}": value for i, value in enumerate(float_return(flow, field.kind, expr))}
    flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target, touchGetterOffset=field_offset))
    flow.clobber()
    flow.regs.update(result)
    return True


def copy_touch(flow, target):
    """Preserve a memcpy between two disjoint private touch records."""
    dest, src, count = (flow.regs.get(key) for key in ("g0", "g1", "g2"))
    if not (dest and src and dest.kind == src.kind == "stack" and count == number(TOUCH_BYTES, 32)):
        return False
    value = flow.frame.slots.get((src.data, TOUCH_BYTES))
    if (not value or value.kind != "byval" or not touch_type(flow.layout, value.data)
            or abs(dest.data - src.data) < TOUCH_BYTES
            or any(start <= flow.pc < end for start, end, _, _ in flow.eh)):
        return False
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    if plt_name(flow.layout.elf, decoder, target) != "memcpy":
        return False
    flow.frame.store(dest.data, TOUCH_BYTES, value)
    flow.calls.append(dict(pc=flow.pc, target=target, indirectRecordCopyBytes=TOUCH_BYTES))
    flow.clobber()
    flow.regs["g0"] = dest
    return True
