"""Bind registered async state machines to the managed runtime's async builder."""

import re
import struct

from .components import cs_name, exact_body, qualified, storage_name
from .layout import ClosedReference, Gap, WIDTH, async_framework_type, task_awaiter
from .player_calls import Operand, as_value, number


COMPILER_SERVICES = "System.Runtime.CompilerServices"
BUILDER = "AsyncVoidMethodBuilder"
STATE_MACHINE = "IAsyncStateMachine"


def compiler_service(layout, tid, name):
    return async_framework_type(layout, tid, COMPILER_SERVICES, name)


def state_machine_slots(registration, tid):
    layout = registration.layout
    if not isinstance(tid, int) or layout.bits[tid] & 3 != 1:
        return None, {}
    interface = next((i for i in registration.interfaces(tid)
                      if compiler_service(layout, i, STATE_MACHINE)), None)
    if interface is None:
        return None, {}
    declaration = layout.types[interface]
    methods = layout.methods[declaration["methodStart"]:declaration["methodStart"] + declaration["methodCount"]]
    expected = {"MoveNext": (), "SetStateMachine": (interface,)}
    slots = {}
    for method in methods:
        name = method["name"]
        if name not in expected:
            return None, {}
        target = layout.methods[registration.interface_target(tid, interface, method["slot"])]
        for binding in (method, target):
            if (binding["name"].rsplit(".", 1)[-1] != name or binding["flags"] & 16
                    or binding["genericContainerIndex"] >= 0 or registration.kind(binding["returnTypeIndex"]) != "void"
                    or tuple(k for k, _ in layout.parameters(binding, registration.kind)) != expected[name]):
                return None, {}
        if target["declaringType"] != tid or name in slots:
            return None, {}
        slots[name] = target
    return (interface, slots) if slots.keys() == expected.keys() else (None, {})


def state_machine_surface(registration, tid, selected):
    interface, slots = state_machine_slots(registration, tid)
    if interface is None or any(m["index"] not in selected for m in slots.values()):
        return None, {}
    layout = registration.layout
    interface_name = qualified(layout, interface)
    return interface, {
        method["index"]: f"void {interface_name}.{name}("
        + ", ".join(f"{qualified(layout, kind)} {cs_name(parameter)}"
                    for kind, parameter in layout.parameters(method, registration.kind)) + ")"
        for name, method in slots.items()
    }


def value_size(layout, tid):
    pointer = layout.elf.pointer(layout.size_ptrs + 8 * tid)
    return struct.unpack_from("<I", layout.elf.data, layout.elf.offset(pointer, 4))[0] - 16 if pointer else 0


def builder_address(flow, base, offset):
    if base.text != "this" or not isinstance(base.kind, int) or flow.layout.bits[base.kind] & 3 != 1:
        return None
    field = flow.layout.field_map(base.kind).get(offset)
    if field is None or not compiler_service(flow.layout, field.kind, BUILDER):
        return None
    field, label = flow.get_field(base, offset)
    flow.fields.add(field.index)
    flow.this_addresses[label] = (base, offset)
    return Operand("managedAddress", label, field.kind)


def generic_byref_parameters(layout, method, arity):
    offset, size = layout.tables[14]
    container = method["genericContainerIndex"]
    if not 0 <= container < size // 16:
        return False
    owner, count, is_method, first = struct.unpack_from("<4i", layout.raw, offset + 16 * container)
    parameters = layout.parameters(method, layout.descriptor)
    return (owner == method["index"] and is_method == 1 and count == arity
            and tuple(kind for kind, _ in parameters) == tuple((first + i, 0x201e0000) for i in range(arity)))


def supported_generic(layout, method, class_arguments, arguments):
    arity = {"Start": 1, "AwaitUnsafeOnCompleted": 2}.get(method["name"])
    return (not class_arguments and arity == len(arguments) and arity > 0
            and compiler_service(layout, method["declaringType"], BUILDER)
            and generic_byref_parameters(layout, method, arity))


def zero_bytes(frame, start, count):
    return all(frame.slots.get((position, 1)) == number(0, 8) for position in range(start, start + count))


def initial_state(flow, kind, builder, address, receiver):
    layout = flow.layout
    state_size, builder_size = value_size(layout, kind), value_size(layout, builder)
    if (address.kind != "stack" or receiver.kind != "stack" or builder_size <= 16 or builder_size % 16
            or not 0 < state_size <= 1024 or not flow.frame.sp <= address.data <= -state_size):
        raise Gap("unproven async state-machine frame")
    instance = qualified(layout, kind)
    fields = sorted(layout.field_map(kind).items())
    end = address.data
    assignments = []
    used_fields = set()
    builder_member = None
    found_state = False
    for (offset, field), (next_offset, _) in zip(fields, fields[1:] + [(state_size, None)], strict=True):
        start = address.data + offset
        width = next_offset - offset
        if not field or width <= 0 or not zero_bytes(flow.frame, end, start - end):
            raise Gap("unproven async state-machine storage")
        end = start + width
        source = layout.fields[field.index]
        member = storage_name(source["name"])
        if field.kind == builder:
            if builder_member is not None or receiver.data != start or width < builder_size:
                raise Gap("async Start receiver differs from its state-machine builder")
            parts = [flow.frame.load(start + i, 16) for i in range(0, builder_size, 16)]
            if any(part.kind != "recordPart" or part.data != (builder, i * 16) or part.text != parts[0].text
                   for i, part in enumerate(parts)):
                raise Gap("unproven async builder copy")
            expression, consumed = parts[0].text, builder_size
            builder_member = member
        elif source["name"] == "<>1__state" and field.kind == "int":
            if flow.frame.load(start, 4) != number(-1, 32):
                raise Gap("async state machine does not start in its original entry state")
            expression, consumed = "-1", 4
            found_state = True
        elif zero_bytes(flow.frame, start, width):
            continue
        else:
            signature = flow.registration.kind(source["typeIndex"])
            scalar = layout.scalar(signature) if isinstance(signature, int) and layout.bits[signature] & 2 else signature
            consumed = 8 if layout.is_ref(signature) else WIDTH.get(scalar)
            if not consumed or consumed > width:
                raise Gap("unproven captured async argument layout")
            expression = as_value(layout, flow.frame.load(start, consumed), signature)
        if not zero_bytes(flow.frame, start + consumed, width - consumed):
            raise Gap("unproven async state-machine field padding")
        used_fields.add(field.index)
        assignments.append(f"{member} = {expression}")
    if not builder_member or not found_state:
        raise Gap("incomplete async state-machine initialization")
    flow.fields.update(used_fields)
    flow.counter += 1
    variable = f"nativeStateMachine{flow.counter}"
    flow.lines.append(f"{instance} {variable} = new {instance} {{ {', '.join(assignments)} }};")
    return variable, builder_member


def generic_builder_call(flow, target, method, arguments, spec):
    layout = flow.layout
    kind = arguments[-1]
    interface, _ = state_machine_surface(flow.registration, kind, flow.allowed)
    if (interface is None or kind not in flow.owners or method["flags"] & 0x17 != 6
            or flow.registration.kind(method["returnTypeIndex"]) != "void"
            or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
        raise Gap("async builder requires its original selected state-machine implementations")
    receiver = flow.read("x0")
    if method["name"] == "Start":
        variable, builder = initial_state(flow, kind, method["declaringType"], flow.read("x1"), receiver)
        flow.lines.append(f"{variable}.{builder}.Start<{qualified(layout, kind)}>(ref {variable});")
    else:
        awaiter, _ = arguments
        address = flow.read("x1")
        state = flow.read("x2")
        if (receiver.kind != "managedAddress" or receiver.data != method["declaringType"] or address.kind != "stack"
                or state.kind != kind or state.text != "this" or flow.method["declaringType"] != kind
                or not task_awaiter(layout, awaiter)):
            raise Gap("unproven references for async continuation")
        slot = flow.frame.load(address.data, 8)
        if slot.kind != awaiter or not re.fullmatch(r"(?:nativeValue[0-9]+|input_[0-9]+_[0-9]+)", slot.text):
            raise Gap("async continuation requires a typed writable awaiter")
        flow.lines.append(f"{receiver.text}.AwaitUnsafeOnCompleted<{qualified(layout, awaiter)}, "
                          f"{qualified(layout, kind)}>(ref {slot.text}, ref this);")
    flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target, methodSpec=spec))
    flow.clobber()


def awaiter_call(flow, target, method, owner, spec):
    layout, registration = flow.layout, flow.registration
    name = method["name"]
    task = async_framework_type(layout, owner.definition, "System.Threading.Tasks", "Task`1")
    awaiter = task_awaiter(layout, owner)
    if not (task and name in ("GetAwaiter", "get_Result") or awaiter and name in ("get_IsCompleted", "GetResult")):
        return False
    if (len(owner.arguments) != 1 or method["flags"] & 0x17 != 6 or method["genericContainerIndex"] >= 0
            or method["parameterCount"] or flow.read("x1") != Operand("spec", data=spec)
            or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
        raise Gap("unproven task awaiter method context")
    result = registration.generic_type(method["returnTypeIndex"], owner)
    receiver = flow.read("x0")
    if task and name == "get_Result":
        if receiver.kind != owner or result != owner.arguments[0] or not layout.is_ref(result):
            raise Gap("unsupported task result register layout")
        call = f"{receiver.text}.Result"
    elif task:
        if (receiver.kind != owner or not task_awaiter(layout, result) or result.arguments != owner.arguments
                or exact_body(layout, target) != b"\xc0\x03\x5f\xd6"):
            raise Gap("unproven task awaiter value return")
        call = f"{receiver.text}.GetAwaiter()"
    else:
        if receiver.kind != "stack" or result != ("bool" if name == "get_IsCompleted" else owner.arguments[0]):
            raise Gap("unproven task awaiter receiver or result")
        slot = flow.frame.load(receiver.data, 8)
        if slot.kind != owner:
            raise Gap("unproven task awaiter storage")
        call = slot.text + (".IsCompleted" if name == "get_IsCompleted" else ".GetResult()")
    value = flow.local(result, call)
    flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target, methodSpec=spec))
    flow.clobber()
    flow.regs["g0"] = value
    return True


def direct_builder_call(flow, target, method):
    layout = flow.layout
    builder = method["declaringType"]
    if not compiler_service(layout, builder, BUILDER):
        return False
    name = method["name"]
    if name not in ("Create", "SetStateMachine", "SetResult", "SetException"):
        return False
    if method["genericContainerIndex"] >= 0:
        raise Gap("unproven generic async builder call")
    parameters = tuple(k for k, _ in layout.parameters(method, flow.registration.kind))
    result = flow.registration.kind(method["returnTypeIndex"])
    if name == "Create":
        destination = flow.read("x8")
        size = value_size(layout, builder)
        if (result != builder or parameters or method["flags"] & 0x17 != 0x16
                or flow.read("x0") != number(0, 64) or flow.eh or destination.kind != "stack"
                or size <= 16 or size % 16 or not flow.frame.sp <= destination.data <= -size):
            raise Gap("unproven async builder result storage")
        flow.counter += 1
        builder_type = qualified(layout, builder)
        variable = f"nativeBuilder{flow.counter}"
        flow.lines.append(f"{builder_type} {variable} = {builder_type}.Create();")
        for offset in range(0, size, 16):
            flow.frame.store(destination.data + offset, 16, Operand("recordPart", variable, (builder, offset), 128))
    else:
        receiver = flow.read("x0")
        expected = {"SetResult": None, "SetStateMachine": (COMPILER_SERVICES, STATE_MACHINE),
                    "SetException": ("System", "Exception")}[name]
        if (result != "void" or method["flags"] & 0x17 != 6 or receiver.kind != "managedAddress"
                or receiver.data != builder or flow.read("x" + str(1 + len(parameters))) != number(0, 64)
                or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)
                or (expected is None and parameters)
                or (expected is not None and (len(parameters) != 1 or not async_framework_type(layout, parameters[0], *expected)))):
            raise Gap("unproven async builder receiver or signature")
        arguments = ", ".join(as_value(layout, flow.read(f"x{i}"), kind) for i, kind in enumerate(parameters, 1))
        flow.lines.append(f"{receiver.text}.{name}({arguments});")
    flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target))
    flow.clobber()
    return True
