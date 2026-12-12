"""Lower complete ARM64 bodies. Unknown inputs or effects reject the whole method."""

from dataclasses import dataclass, replace
import re

from .address_arguments import (
    address_argument, address_step, finish_address_call, value_receiver,
)
from .components import projected_type_definitions
from .frame import Frame
from .layout import ByReference, ClosedReference, Gap, ReferenceVector, WIDTH, method_name
from .player_aggregates import (
    abi_expression, abi_inputs, abi_record, abi_registers, abi_result, field_path, record_storage, use_record,
)


@dataclass(frozen=True)
class Value:
    kind: object
    text: str
    width: int = 0
    immediate: int | None = None
    receiver: bool = False
    high_unknown: bool = False
    defined_low: int = 0
    address: int | None = None
    method_spec: tuple[int, int] | None = None
    nonnull: bool = False
    one_bit: bool = False
    literal_slot: int | None = None
    parts: tuple = ()
    max_unsigned: int | None = None
    choice: tuple[str, int, int] | None = None
    allocation: int | None = None


@dataclass(frozen=True)
class ManagedAddress:
    element: object
    mode: str


def integer(number, width):
    number &= (1 << width) - 1
    return Value("uint" if width == 32 else "ulong", str(number) + ("u" if width == 32 else "UL"), width, number)


def reg_width(reg):
    if not re.fullmatch(r"[wxsd](?:[0-9]+|zr)", reg):
        raise Gap("unsupported register")
    return 32 if reg[0] in "ws" else 64


def storage_width(op, reg):
    return {"ldrb": 1, "ldrsb": 1, "strb": 1, "ldrh": 2, "ldrsh": 2, "strh": 2, "ldrsw": 4}.get(op, reg_width(reg) // 8)


def reg_key(reg):
    return ("v" if reg[0] in "sdq" else "g") + reg[1:]


def unsigned(value, width):
    if value.defined_low and width > value.defined_low:
        raise Gap("unspecified argument extension")
    if value.kind not in WIDTH or value.kind in ("float", "double", "string", "object") or value.receiver:
        raise Gap("integer operation on non-integer ABI value")
    target = "uint" if width == 32 else "ulong"
    if value.immediate is not None:
        return integer(value.immediate, width).text
    if value.kind == "bool":
        suffix = "u" if width == 32 else "UL"
        return f"({value.text} ? 1{suffix} : 0{suffix})"
    if value.kind == target:
        return value.text
    return f"({target})({value.text})"


def clobber_call_registers(regs):
    for key, value in list(regs.items()):
        if key[1:] == "zr":
            del regs[key]
        elif key[0] == "g" and int(key[1:]) < 19:
            del regs[key]
        elif key[0] == "v" and (not 8 <= int(key[1:]) < 16 or value.width > 64):
            del regs[key]


def read_reg(regs, reg):
    width = reg_width(reg)
    if reg in ("wzr", "xzr"):
        return integer(0, width)
    if reg_key(reg) not in regs:
        raise Gap("unbound register")
    val = regs[reg_key(reg)]
    if reg[0] in "sd":
        if val.kind == "simd-immediate":
            kind, signed, func = ("float", "int", "Int32BitsToSingle") if width == 32 else ("double", "long", "Int64BitsToDouble")
            bits = integer(val.immediate, width).text
            return Value(kind, f"System.BitConverter.{func}(unchecked(({signed}){bits}))", width)
        if val.kind != ("float" if width == 32 else "double"):
            raise Gap("floating register width mismatch")
    elif val.width != width:
        if width > val.width and val.high_unknown:
            raise Gap("unspecified high bits of incoming argument")
        # A W write zeroes the upper 32 bits, even for a negative signed input.
        if val.immediate is not None:
            return integer(val.immediate, width)
        bits = unsigned(replace(val, defined_low=0), min(val.width, width))
        val = Value("uint" if width == 32 else "ulong", f"({'uint' if width == 32 else 'ulong'})({bits})", width,
                    defined_low=val.defined_low if val.defined_low < width else 0, one_bit=val.one_bit)
    return val


def operand(regs, text, width):
    return integer(int(text[1:], 0), width) if text.startswith("#") else read_reg(regs, text)


def comparison(a, b, cond, width, layout):
    if a.defined_low or b.defined_low:
        raise Gap("unspecified argument extension")
    if a.kind in ("float", "double") or b.kind in ("float", "double"):
        if a.kind != b.kind:
            raise Gap("floating comparison width")
        # FCMP unordered sets NZCV=0011. Negated ordered comparisons retain
        # the unordered outcome for the corresponding integer flag test.
        simple = {"eq": "==", "ne": "!=", "mi": "<", "lo": "<", "cc": "<", "ls": "<=",
                  "gt": ">", "ge": ">="}
        inverted = {"lt": ">=", "le": ">", "pl": "<", "hi": "<=", "hs": "<", "cs": "<"}
        if cond in simple:
            return f"({a.text} {simple[cond]} {b.text})"
        if cond in inverted:
            return f"!({a.text} {inverted[cond]} {b.text})"
        raise Gap("unsupported floating condition")
    if layout.is_ref(a.kind) or layout.is_ref(b.kind) or a.receiver or b.receiver:
        if ((a.literal_slot is not None or b.literal_slot is not None)
                and a.literal_slot != b.literal_slot and a.immediate != 0 and b.immediate != 0):
            raise Gap("unproven native string reference identity")
        if cond not in ("eq", "ne"):
            raise Gap("ordered reference comparison")
        def reference(v):
            if layout.is_ref(v.kind):
                return v.text
            if v.immediate == 0:
                return "null"
            raise Gap("non-reference value in reference comparison")
        equal = f"object.ReferenceEquals({reference(a)}, {reference(b)})"
        return equal if cond == "eq" else "!" + equal
    operators = {"eq": "==", "ne": "!=", "ge": ">=", "lt": "<", "gt": ">", "le": "<=",
                 "hs": ">=", "cs": ">=", "lo": "<", "cc": "<", "hi": ">", "ls": "<="}
    if cond not in operators:
        raise Gap("unsupported condition flags")
    if a.kind == "bool" and b.immediate in (0, 1) and cond in ("eq", "ne"):
        return a.text if (b.immediate == 1) == (cond == "eq") else f"!({a.text})"
    signed_kind = "int" if width == 32 else "long"
    if cond in ("eq", "ne", "ge", "lt", "gt", "le") and a.kind == signed_kind:
        if b.kind == signed_kind or (b.immediate is not None and b.immediate < 1 << (width-1)):
            return f"({a.text} {operators[cond]} {b.immediate if b.immediate is not None else b.text})"
    left, right = unsigned(a, width), unsigned(b, width)
    if cond in ("ge", "lt", "gt", "le"):
        signed = "int" if width == 32 else "long"
        left, right = f"({signed})({left})", f"({signed})({right})"
    return f"({left} {operators[cond]} {right})"


class Lowerer:
    snapshot_on_rejection = False

    def __init__(self, layout, owner, method, instructions, targets, noops, bindings=None,
                 *, signature=None, local_prefix="v", null_helper=None, receivers=None):
        self.layout, self.owner, self.method = layout, owner, method
        self.code = instructions
        self.pc = {address: i for i, (address, _, _) in enumerate(instructions)}
        self.fields = set()
        self.types = {owner}
        self.locals = 0
        self.steps = 0
        # Keep the established allowance for the original extent profile.
        # Longer bodies get at most one extent's worth of visits across all paths.
        self.step_limit = 384 if len(instructions) <= 1024 else len(instructions)
        self.features = set()
        self.fp_ops = set()
        self.targets, self.noops = targets, noops
        self.null_helper = null_helper
        self.receivers = receivers
        self.receiver_bases = {}
        self.dependencies = set()
        self.folded_noops = set()
        self.bindings = bindings
        self.call_bindings = []
        self.open_specs = {}
        self.allocation_constructors = set()
        self.initializer_fields = set()
        self.metadata_guards = {}
        self.local_prefix = local_prefix
        self.signature_kind = layout.signature_kind
        self.indirect_result = None
        if signature is None:
            self.result = self.signature_kind(method["returnTypeIndex"])
            self.params = list(layout.parameters(method, self.signature_kind))
            self.static = bool(method["flags"] & 16)
        else:
            self.result, self.params = signature
            self.static = True
        self.global_memory = None
        self.managed_result = None
        self.ordinary_return = False
        if hasattr(layout, "globals"):
            from .global_lowering import GlobalLowering
            self.global_memory = GlobalLowering(self, layout.globals)

    def unbox(self, kind, expression):
        field = self.layout.payload(kind)
        if field:
            self.fields.add(field)
            if self.layout.bits[kind] & 2:
                expression = f"({field.kind})({expression})"
            else:
                expression += ".@" + field.name
            kind = field.kind
        width = 64 if self.layout.is_ref(kind) or WIDTH.get(kind) == 8 else 32
        return Value(kind, expression, width)

    def convert(self, val, kind):
        field = self.layout.payload(kind)
        if field:
            self.fields.add(field)
            expr = self.convert(val, field.kind)
            typ = self.layout.type_name(kind)
            return f"({typ})({expr})" if self.layout.bits[kind] & 2 else f"new {typ} {{ @{field.name} = {expr} }}"
        if val.defined_low and WIDTH.get(kind, 8) * 8 > val.defined_low:
            raise Gap("unspecified argument extension")
        if val.kind == kind and not val.receiver:
            return val.text
        if self.layout.is_ref(kind):
            if val.immediate == 0: return "null"
            if val.kind == kind or (kind == "object" and self.layout.is_ref(val.kind)): return val.text
            raise Gap("unproven managed reference conversion")
        if kind in ("float", "double"):
            raise Gap("incompatible floating return or store")
        if kind == "bool":
            if val.immediate in (0, 1): return "true" if val.immediate else "false"
            from .player_blocks_support import scalar_is_one_bit

            if scalar_is_one_bit(val):
                return f"({unsigned(val, val.width)} != 0)"
            raise Gap("unproven boolean value")
        return f"({kind})({unsigned(replace(val, defined_low=0), val.width)})"

    def lower(self):
        if self.method["genericContainerIndex"] >= 0 or self.layout.types[self.owner]["genericContainerIndex"] >= 0:
            raise Gap("generic method or owner")
        return self.lower_entry()

    def lower_entry(self):
        from .scalar_stack import parameter_location

        registers = {"g30": Value("link", "", 64)}
        frame = Frame()
        gp, fp, offset = 0, 0, 0
        if not self.static:
            registers["g0"] = Value(self.owner, "this", 64, receiver=True)
            gp += 1
        for kind, name in self.params:
            if isinstance(kind, (ClosedReference, ReferenceVector)):
                self.features.add("registered-reference-signature")
            record = abi_record(self, kind)
            names, gp, fp, slot, offset = parameter_location(self, kind, gp, fp, record, offset)
            inputs = abi_inputs(self, kind, "@" + name, record)
            if slot is None:
                for reg, val in zip(names, inputs, strict=True):
                    registers[reg_key(reg)] = val
            else:
                val, = inputs
                width = WIDTH.get(val.kind, 8)
                frame.incoming[slot, width] = val
                self.features.add("incoming-stack-argument")
            self.types.update(projected_type_definitions(kind))
        if isinstance(self.result, ByReference):
            raise Gap("unproven byref return lifetime")
        if isinstance(self.result, (ClosedReference, ReferenceVector)):
            self.features.add("registered-reference-signature")
        self.types.update(projected_type_definitions(self.result))
        # Runtime handles can be projected from a proven metadata identity
        # without interpreting their native pointer fields as a managed record.
        from .global_lowering import framework_type

        projected = self.global_memory and framework_type(self.layout, self.result)
        self.metadata_result = projected in ("global::System.RuntimeTypeHandle", "global::System.RuntimeMethodHandle")
        self.result_record = None
        self.result_gap = None
        if not self.metadata_result:
            try:
                self.result_record = abi_record(self, self.result)
            except Gap as gap:
                # A method that terminates in a proven throw never supplies a
                # native return value. Every reachable return still needs its ABI.
                self.result_gap = str(gap)
        prefix = []
        if self.result_record and not self.result_record.hfa and self.result_record.size > 16:
            if not self.static or any(isinstance(k, ByReference) or self.layout.is_ref(k) for k, _ in self.params):
                raise Gap("unproven indirect result aliasing")
            use_record(self, self.result_record)
            self.features.add("indirect-value-result")
            self.indirect_result = Value(ManagedAddress(self.result, "result"), f"{self.local_prefix}0", 64)
            registers["g8"] = self.indirect_result
            prefix.append(f"{self.layout.type_name(self.result)} {self.indirect_result.text} = default;")
        from .player_blocks import scalar_loops

        self.loops = scalar_loops(self.code, self.pc)
        return prefix + self.path(0, registers, None, 0, frame)

    def direct_call(self, pc, addr, regs, lines, frame, *, allow_address=True):
        if addr in self.noops:
            # A proven single RET with a void signature leaves every register untouched.
            self.folded_noops.add(self.targets[addr]["index"])
            return
        if self.receivers is not None and (path := self.receivers.noop_path(addr)):
            # The thunks have no managed effects. Their volatile register
            # changes still invalidate native values after a linked call.
            clobber_call_registers(regs)
            self.folded_noops.update(self.targets[entry]["index"] for entry in path)
            self.call_bindings.append(dict(pc=pc, target=addr, noopTailChain=path))
            self.features.add("noop-tail-chain")
            return
        target = self.targets.get(addr)
        if self.global_memory is not None and self.global_memory.call(addr, regs):
            return
        if addr not in self.targets and self.bindings is not None:
            handled = self.bindings.emit(self, pc, addr, regs, lines)
            if handled is not None:
                return handled
        if addr not in self.targets and self.null_helper and self.null_helper(addr):
            self.features.add("null-exception")
            self.call_bindings.append(dict(pc=pc, target=addr, runtime="NullReferenceException"))
            lines.append("throw new System.NullReferenceException();")
            return True
        if target is None or target["genericContainerIndex"] >= 0:
            raise Gap("unbound or shared direct call")
        owner = target["declaringType"]
        if self.layout.types[owner]["genericContainerIndex"] >= 0:
            raise Gap("generic call owner")
        self.dependencies.add(target["index"])
        self.types.add(owner)
        gp = 0
        this = None
        if target["flags"] & 16:
            receiver = self.layout.type_name(owner)
        else:
            this = read_reg(regs, "x0")
            if this.kind == owner and (this.receiver or this.nonnull):
                receiver = this.text
                interior = False
            else:
                receiver = allow_address and value_receiver(self, target, addr, this)
                interior = bool(receiver)
                if not interior:
                    if self.receivers is None:
                        raise Gap("unproven non-null call receiver")
                    receiver = self.receivers.receiver(self, this, owner, pc, addr, lines)
            if not (this.receiver or interior):
                if self.bindings is not None and self.code[0][0] in self.layout.elf.exception_tables:
                    raise Gap("guarded direct call has a native exception landing pad")
                self.features.add("guarded-call-receiver")
            gp = 1
        args = self.call_arguments(self.layout.parameters(target, self.signature_kind), regs, gp,
                                   frame=frame, lines=lines, allow_address=allow_address)
        if this is not None and target["name"] == ".ctor":
            from .runtime_allocations import fuse_constructor

            if fuse_constructor(self, pc, target, this, args, regs, lines):
                return
        call = receiver + "." + method_name(target) + "(" + ", ".join(args) + ")"
        self.features.add("direct-call")
        self.call_result(self.signature_kind(target["returnTypeIndex"]), call, regs, lines)

    def call_arguments(self, params, regs, gp=0, *, frame=None, lines=None, allow_address=True):
        from .scalar_stack import parameter_location, stack_argument_value

        params = tuple(params)
        fp, offset, args, values, stack_temps = 0, 0, [], [], {}
        outgoing = set()
        for kind, _ in params:
            value = None
            record = abi_record(self, kind)
            names, gp, fp, slot, offset = parameter_location(self, kind, gp, fp, record, offset)
            if isinstance(kind, ByReference) or record and not record.hfa and record.size > 16:
                if not allow_address:
                    raise Gap("unproven address argument at call")
                value = read_reg(regs, names[0])
                args.append(address_argument(self, value, kind, frame, lines, stack_temps))
            elif slot is None:
                args.append(abi_expression(self, kind, record, names, regs))
            else:
                if frame is None:
                    raise Gap("stack argument")
                args.append(self.convert(stack_argument_value(self, frame, frame.sp + slot, kind), kind))
                outgoing.add(frame.sp + slot)
                self.features.add("outgoing-stack-argument")
            values.append(value)
            self.types.update(projected_type_definitions(kind))
        if outgoing:
            # Callees own their stack argument slots and may reuse them.
            def overlaps_outgoing(key):
                return any(key[0] < slot + 8 and slot < sum(key) for slot in outgoing)

            if any(overlaps_outgoing(key) for key in stack_temps):
                raise Gap("address argument overlaps outgoing stack argument")
            frame.slots = {key: value for key, value in frame.slots.items() if not overlaps_outgoing(key)}
        finish_address_call(self, params, values, frame, stack_temps)
        return args

    def call_result(self, result, call, regs, lines):
        clobber_call_registers(regs)
        if result == "void":
            lines.append(call + ";")
        else:
            self.locals += 1
            name = f"{self.local_prefix}{self.locals}"
            lines.append(f"var {name} = {call};")
            record = abi_record(self, result)
            if isinstance(result, ByReference) or record and not record.hfa and record.size > 16:
                raise Gap("unproven address result at call")
            names, _, _ = abi_registers(self, result, 0, 0, record)
            for reg, val in zip(names, abi_inputs(self, result, name, record), strict=True):
                regs[reg_key(reg)] = val
            self.types.update(projected_type_definitions(result))

    def memory(self, op, text, regs, lines, *, frame, base_value=None, loop=False):
        parsed = re.fullmatch(r"([wxsdq](?:\d+|zr)), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]", text)
        from .scalar_addressing import (IndexedStringSlot, displaced_stack, indexed_memory, rebase,
                                        select_string_slot, writeback_memory)

        if not parsed:
            if (indexed_memory(self, op, text, regs, lines, frame, loop)
                    or writeback_memory(self, op, text, regs, lines, frame, loop)):
                return
            raise Gap("unsupported memory addressing")
        reg, base, displacement = parsed.groups()
        receiver = base_value if base_value is not None else read_reg(regs, base)
        receiver, offset = rebase(receiver, int(displacement or "0", 0))
        if displaced_stack(op, reg, receiver, offset, regs, frame):
            self.features.add("private-stack-address")
            return
        if isinstance(receiver.kind, IndexedStringSlot):
            select_string_slot(self, op, reg, receiver, offset, regs, lines)
            return
        if op in ("ldr", "ldur") and reg.startswith("x"):
            from .indirect_dispatch import dispatch_load

            if dispatch_load(self, op, reg, receiver, offset, regs):
                return
        if isinstance(receiver.kind, ManagedAddress) and isinstance(receiver.kind.element, int):
            record_storage(self, op, reg, receiver, offset, regs, lines, frame.writes)
            return
        if reg.startswith("q"):
            raise Gap("unproven vector memory transfer")
        if receiver.address is not None:
            if self.bindings is not None and op == "ldr" and reg.startswith("x") and receiver.kind in ("literal-address", "method-spec"):
                value = self.bindings.read_method_context(receiver, offset)
                if value is not None:
                    regs[reg_key(reg)] = value
                    return
            if self.global_memory is not None and self.global_memory.memory(
                    op, reg, receiver, offset, regs, lines, frame.initialized):
                return
            if op not in ("ldr", "ldur"):
                raise Gap("unsupported global memory access")
            width = reg_width(reg)
            bits = (self.layout.elf.constant(receiver.address + offset, width//8)
                    if self.global_memory is None else None)
            if bits is None:
                raise Gap("global load outside immutable scalar data")
            val = integer(bits, width)
            if reg[0] in "sd":
                val = self.bitcast(val, reg)
            regs[reg_key(reg)] = val
            self.features.add("read-only-literal")
            return
        if isinstance(receiver.kind, ManagedAddress):
            address = receiver.kind
            if offset:
                raise Gap("byref access outside its referent")
            key = (receiver.text, 0)
            if address.mode in ("in", "byval") and op.startswith("st"):
                raise Gap("write to read-only managed address")
            if address.mode == "out" and not op.startswith("st") and key not in frame.writes:
                raise Gap("read of unassigned out parameter")
            self.access_storage(op, reg, address.element, receiver.text, regs, lines)
            if op.startswith("st"):
                frame.writes.add(key)
            return
        if not isinstance(receiver.kind, int) or not (receiver.receiver or self.layout.is_ref(receiver.kind)):
            if self.receivers is not None and self.receivers.length(self, receiver, op, reg, offset, regs, lines):
                return
            raise Gap("unproven field receiver")
        if loop and self.layout.is_ref(receiver.kind) and not (receiver.receiver or receiver.nonnull):
            raise Gap("unproven loop field receiver")
        base = receiver.text
        try:
            path = field_path(self, receiver.kind, offset)
        except Gap as gap:
            if str(gap) != "field layout or field type":
                raise
            from .registered_fields import inherited_field

            path, edges = inherited_field(self, receiver.kind, offset)
            self.receiver_bases.update(edges)
            self.features.add("inherited-instance-field")
            base = f"(({self.layout.type_name(path[0].owner)})({base}))"
        self.fields.update(path)
        self.features.add("field-write" if op.startswith("st") else "field-read")
        kind = path[-1].kind
        self.types.update(projected_type_definitions(kind))
        target = base + "".join(".@" + field.name for field in path)
        self.access_storage(op, reg, kind, target, regs, lines)
        if self.layout.is_ref(receiver.kind):
            from .player_flow import scalar_mark_nonnull

            scalar_mark_nonnull(regs, frame, receiver)

    def access_storage(self, op, reg, kind, target, regs, lines):
        primitive = self.layout.scalar(kind)
        width = storage_width(op, reg)
        storage = 8 if self.layout.is_ref(primitive) else WIDTH[primitive]
        cross_bank = (reg[0] in "sd") != (primitive in ("float", "double"))
        if width < storage and kind == primitive:
            from .scalar_storage import field_prefix

            if field_prefix(self, op, reg, kind, target, regs, lines, width):
                return
        if width != storage or cross_bank and (op not in ("ldr", "ldur", "str", "stur") or primitive not in (
                "int", "uint", "long", "ulong", "float", "double")):
            raise Gap("field access width or bank")
        if cross_bank:
            self.features.add("bitwise-field-transfer")
        if op.startswith("st"):
            val = read_reg(regs, reg)
            if cross_bank:
                from .player_blocks_support import scalar_field_bitcast

                val = scalar_field_bitcast(self, val, width, primitive in ("float", "double"))
            lines.append(f"{target} = {self.convert(val, kind)};")
            return
        self.locals += 1
        name = f"{self.local_prefix}{self.locals}"
        lines.append(f"var {name} = {target};")
        val = self.unbox(kind, name)
        if cross_bank:
            from .player_blocks_support import scalar_field_bitcast

            val = scalar_field_bitcast(self, val, width, reg[0] in "sd")
        if primitive in ("sbyte", "short", "int") and op in ("ldrb", "ldrh"):
            val = Value("uint", f"({'byte' if width == 1 else 'ushort'})({val.text})", 32)
        if op in ("ldrsb", "ldrsh", "ldrsw"):
            signed = {1: "sbyte", 2: "short", 4: "int"}[width]
            if val.kind not in ("byte", "sbyte", "short", "ushort", "char", "int", "uint"):
                raise Gap("unproven signed load")
            val = Value("int" if reg[0] == "w" else "long", f"({signed})({val.text})", reg_width(reg))
        regs[reg_key(reg)] = val

    def bitcast(self, val, dest):
        width = reg_width(dest)
        if dest[0] in "sd":
            kind, signed, func = ("float", "int", "Int32BitsToSingle") if width == 32 else ("double", "long", "Int64BitsToDouble")
            return Value(kind, f"System.BitConverter.{func}(({signed})({unsigned(val, width)}))", width)
        if val.kind != ("float" if width == 32 else "double"):
            raise Gap("floating bitcast width")
        kind, func = ("uint", "SingleToInt32Bits") if width == 32 else ("ulong", "DoubleToInt64Bits")
        return Value(kind, f"({kind})System.BitConverter.{func}({val.text})", width)

    def local_if_long(self, value, lines):
        # ARM registers have bounded storage. Binding reused expressions also
        # prevents repeated doubling of source text in straight-line arithmetic.
        if len(value.text) <= 160:
            return value
        self.locals += 1
        name = f"{self.local_prefix}{self.locals}"
        lines.append(f"var {name} = {value.text};")
        return replace(value, text=name)

    def paired_fields(self, op, text, regs, lines, frame):
        match = re.fullmatch(r"([wxsdq](?:\d+|zr)), ([wxsdq](?:\d+|zr)), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]", text)
        if not match:
            raise Gap("unsupported paired addressing")
        first, second, base, displacement = match.groups()
        if first[0] != second[0] or (op == "ldp" and first == second):
            raise Gap("overlapping paired registers")
        offset = int(displacement or "0", 0)
        receiver = read_reg(regs, base)
        for reg in (first, second):
            self.memory("ldr" if op == "ldp" else "str", f"{reg}, [{base}, #{offset}]", regs, lines,
                        base_value=receiver, frame=frame)
            offset += 16 if reg.startswith("q") else reg_width(reg)//8
        regs.pop("gzr", None)

    def target(self, text, pos):
        target = self.pc.get(int(text.removeprefix("#"), 0))
        if target is None:
            raise Gap("external branch or tail call")
        if target <= pos:
            from .player_blocks import scalar_backward_return

            if not scalar_backward_return(self.code, target, pos):
                raise Gap("loop or backward branch")
            self.features.add("backward-return")
        return target

    def path(self, pos, regs, flags, depth, frame, *, stop=None):
        from .player_blocks import scalar_loop
        from .player_blocks_support import (scalar_branch_test, scalar_condition, scalar_extension, scalar_is_one_bit,
                                            scalar_movi, scalar_simd_copy, scalar_stack_access, scalar_tst)

        from .player_eh import scalar_exception_escapes
        from .scalar_addressing import refine_unsigned_bound, stack_address
        from .scalar_instructions import conditional_word, flag_arithmetic, scalar_word_result, shifted_register
        from .player_flow import scalar_mark_nonnull, scalar_refine_nonnull
        from .indirect_dispatch import invoke
        from .relative_switch import add_delta, emit_switch, load_delta, upper_bound

        lines = []
        if depth > 12:
            raise Gap("branch depth")
        while pos < len(self.code):
            if pos == stop:
                return lines, regs, flags
            # The opt-in diagnostics pass restores instruction inputs on failure.
            checkpoint = (regs.copy(), flags, frame.copy()) if self.snapshot_on_rejection else None
            if stop is None and pos in self.loops:
                return [*lines, *scalar_loop(self, pos, regs, depth, frame)]
            self.steps += 1
            if self.steps > self.step_limit:
                raise Gap("control-flow expansion limit")
            pc, op, text = self.code[pos]
            args = text.split(", ") if text else []
            if op == "br" and stop is None:
                switch = emit_switch(self, pos, text, regs, flags, depth, frame)
                if switch is not None:
                    return [*lines, *switch]
            if op in ("br", "blr") and invoke(self, pos, text, regs, lines):
                if op == "blr":
                    regs.pop("g30", None)
                    flags = None
                    pos += 1
                    continue
                op, args = "ret", []
            if op in ("b", "bl"):
                target = int(args[0][1:], 0)
                if op == "bl" or target not in self.pc:
                    if target not in self.noops and not scalar_exception_escapes(self.layout.elf, self.code, pos):
                        raise Gap("direct call covered by native exception handler")
                    if self.direct_call(pc, target, regs, lines, frame, allow_address=stop is None):
                        return lines
                    if op == "bl":
                        regs.pop("g30", None)
                        flags = None
                        pos += 1
                        continue
                    op, args = "ret", []
            if op == "ret" and not args:
                if frame.sp or regs.get("g30") != Value("link", "", 64):
                    raise Gap("unrestored stack or link register")
                for kind, name in self.params:
                    if not isinstance(kind, ByReference) or kind.direction != "out":
                        continue
                    offsets = (0,)
                    if isinstance(kind.element, int):
                        offsets = tuple(leaf.offset for leaf in self.layout.value_record(kind.element).leaves)
                    if any(("@" + name, at) not in frame.writes for at in offsets):
                        raise Gap("return with unassigned out parameter")
                if self.result == "void":
                    lines.append("return;")
                elif self.indirect_result:
                    if any((self.indirect_result.text, leaf.offset) not in frame.writes for leaf in self.result_record.leaves):
                        raise Gap("indirect result has unassigned fields")
                    lines.append(f"return {self.indirect_result.text};")
                else:
                    first = regs.get("g0")
                    if self.global_memory is not None and first is not None and first.kind in (
                            "managed-type", "type-handle", "method-handle"):
                        from .global_lowering import framework_type
                        result = self.global_memory.managed_return(first)
                        if result is None or self.ordinary_return:
                            raise Gap("unproven managed metadata return")
                        self.managed_result = framework_type(self.layout, self.result)
                        lines.append(f"return {result};")
                        return lines
                    if self.managed_result is not None:
                        raise Gap("mixed projected and managed metadata returns")
                    self.ordinary_return = True
                    if self.result_gap is not None:
                        raise Gap(self.result_gap)
                    record = abi_record(self, self.result) if self.metadata_result else self.result_record
                    lines.append(f"return {abi_result(self, self.result, record, regs)};")
                return lines
            if op in ("sub", "add") and args[:2] == ["sp", "sp"] and len(args) == 3 and args[2].startswith("#"):
                frame.adjust(int(args[2][1:], 0) * (1 if op == "add" else -1))
            elif op in ("add", "mov") and (address := stack_address(op, text, frame)) is not None:
                register, value = address
                regs[register] = value
            elif stop is None and address_step(self, op, args, regs):
                pass
            elif op in ("stp", "ldp", "stnp", "ldnp", "str", "ldr", "stur", "ldur",
                        "strb", "strh", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw") and ", [sp" in text:
                if scalar_stack_access(frame, op, text, regs):
                    self.features.add("stack-zero-register")
            elif op in ("stp", "ldp", "stnp", "ldnp"):
                self.paired_fields(op.replace("np", "p"), text, regs, lines, frame)
                if "zr, " in text:
                    self.features.add("paired-zero-register")
            elif op in ("ldr", "ldur", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw", "str", "stur", "strb", "strh"):
                if not load_delta(getattr(self.layout, "elf", None), op, text, regs, frame.switch_bound):
                    self.memory(op, text, regs, lines, frame=frame, loop=stop is not None)
            elif op in ("adrp", "adr"):
                address = int(args[1][1:], 0)
                regs[reg_key(args[0])] = Value("literal-address", "", 64, address=address)
            elif op == "add" and len(args) == 3 and args[0].startswith("x") and args[2].startswith("#") and read_reg(regs, args[1]).kind == "literal-address":
                addr = read_reg(regs, args[1]).address + int(args[2][1:], 0)
                regs[reg_key(args[0])] = Value("literal-address", "", 64, address=addr)
            elif op == "movi":
                register, value = scalar_movi(text)
                regs[register] = value
                self.features.add("simd-immediate")
            elif op == "mov" and scalar_simd_copy(regs, text):
                self.features.add("simd-copy")
            elif op in ("sxtb", "sxth", "sxtw", "uxtb", "uxth", "uxtw") and len(args) == 2:
                regs[reg_key(args[0])] = scalar_extension(regs, args[1], op, reg_width(args[0]))
                self.features.add("register-extension")
            elif op in ("mov", "fmov") and len(args) == 2:
                dest, source = args
                width = reg_width(dest)
                if op == "fmov" and source.startswith("#"):
                    number = float(source[1:])
                    kind = "float" if dest.startswith("s") else "double"
                    val = Value(kind, repr(number) + ("f" if kind == "float" else "d"), width)
                else:
                    val = operand(regs, source, width)
                    if (dest[0] in "sd") != (val.kind in ("double", "float")):
                        if op != "fmov" or width != val.width:
                            raise Gap("cross-bank move")
                        val = self.bitcast(val, dest)
                regs[reg_key(dest)] = replace(val, high_unknown=False) if dest.startswith("w") else val
            elif op == "movk" and len(args) in (2, 3):
                dest, value = args[:2]
                width = reg_width(dest)
                shift = int(args[2].removeprefix("lsl #"), 0) if len(args) == 3 else 0
                if shift not in range(0, width, 16):
                    raise Gap("invalid move-wide shift")
                before = read_reg(regs, dest)
                mask = ((1 << width) - 1) ^ (65535 << shift)
                literal = int(value[1:], 0) << shift
                if before.immediate is not None:
                    val = integer((before.immediate & mask) | literal, width)
                else:
                    v = unsigned(before, width)
                    val = Value("uint" if width == 32 else "ulong", f"(({v} & {integer(mask, width).text}) | {integer(literal, width).text})", width)
                regs[reg_key(dest)] = self.local_if_long(val, lines)
            elif op == "cmp" and len(args) == 2:
                width = reg_width(args[0])
                flags = read_reg(regs, args[0]), operand(regs, args[1], width), width
            elif op in ("adds", "subs", "cmn") and (arithmetic := flag_arithmetic(op, args, regs)) is not None:
                val, flags = arithmetic
                if op != "cmn" and args[0] not in ("wzr", "xzr"):
                    regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("integer-condition-flags")
            elif op == "tst":
                flags = scalar_tst(regs, args)
                self.features.add("bit-test")
            elif op == "fcmp" and len(args) == 2:
                a = read_reg(regs, args[0])
                b = Value(a.kind, "0.0" + ("f" if a.width == 32 else "d"), a.width) if args[1] in ("#0.0", "#0.00000000") else read_reg(regs, args[1])
                flags = a, b, a.width
            elif op in ("fadd", "fsub", "fmul", "fdiv") and len(args) == 3:
                dest, first, second = args
                a, b = read_reg(regs, first), read_reg(regs, second)
                if dest[0] not in "sd" or a.kind != b.kind or reg_width(dest) != a.width:
                    raise Gap("non-scalar floating arithmetic")
                operation = {"fadd": "Add", "fsub": "Subtract", "fmul": "Multiply", "fdiv": "Divide"}[op]
                self.fp_ops.add((a.kind, operation))
                self.locals += 1
                name = f"{self.local_prefix}{self.locals}"
                lines.append(f"var {name} = NativeFloat.{operation}({a.text}, {b.text});")
                regs[reg_key(dest)] = Value(a.kind, name, a.width)
                self.features.add("floating-arithmetic")
            elif op in ("cset", "csel", "fcsel") and flags is not None:
                test = scalar_condition(flags, args[-1], self.layout)
                if op == "cset":
                    val = Value("bool", test, reg_width(args[0]))
                else:
                    yes, no = read_reg(regs, args[1]), read_reg(regs, args[2])
                    bits = reg_width(args[0])
                    if op == "fcsel" and (yes.kind != no.kind or yes.width != bits or no.width != bits
                                         or yes.kind not in ("float", "double")):
                        raise Gap("floating select width mismatch")
                    if yes.kind == no.kind and not (yes.receiver or no.receiver):
                        if (yes.address is not None or no.address is not None or yes.kind == "link"
                                or not yes.text or not no.text or isinstance(yes.kind, ManagedAddress)
                                or yes.defined_low or no.defined_low
                                or yes.literal_slot is not None or no.literal_slot is not None):
                            raise Gap("unproven conditional value")
                        val = Value(yes.kind, f"({test} ? {yes.text} : {no.text})", bits)
                        if op == "csel" and yes.immediate is not None and no.immediate is not None:
                            val = replace(val, choice=(test, yes.immediate, no.immediate))
                    else:
                        val = Value("uint" if bits == 32 else "ulong", f"({test} ? {unsigned(yes,bits)} : {unsigned(no,bits)})", bits)
                regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("condition")
            elif op in ("csetm", "cinc", "cneg", "cinv", "csinc", "csneg", "csinv") and flags is not None:
                test = scalar_condition(flags, args[-1], self.layout)
                val = conditional_word(op, args, regs, test)
                regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("conditional-" + op)
            elif op == "b":
                pos = self.target(args[0], pos)
                continue
            elif op in ("cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
                if op == "tbnz" and self.global_memory is not None:
                    guard = self.global_memory.guard(pos, args, regs, frame.initialized)
                    if guard is not None:
                        pos, frame.initialized = guard
                        flags = None
                        continue
                if op == "cbnz" and self.global_memory is not None:
                    from .runtime_class_init import class_guard

                    guard = class_guard(self, pos, args, regs, frame.initialized)
                    if guard is not None:
                        pos, frame.initialized = guard
                        flags = None
                        continue
                refinement = scalar_refine_nonnull(self.layout, regs, flags, op, args)
                if refinement is not None and refinement[0].nonnull and op in ("cbz", "cbnz"):
                    pos = self.target(args[-1], pos) if refinement[1] else pos + 1
                    continue
                test = scalar_branch_test(regs, flags, op, args, self.layout)
                to = self.target(args[-1], pos)
                self.features.add("branch")
                taken_regs, taken_frame = regs.copy(), frame.copy()
                if op == "b.hi":
                    frame.switch_bound = upper_bound(flags)
                if stop is None:
                    refine_unsigned_bound(op, flags, taken_regs, regs)
                if refinement is not None:
                    value, on_taken = refinement
                    scalar_mark_nonnull(taken_regs if on_taken else regs, taken_frame if on_taken else frame, value)
                    self.features.add("nonnull-branch")
                taken = self.path(to, taken_regs, flags, depth + 1, taken_frame)
                lines.extend([f"if ({test})", "{", *("    " + s for s in taken), "}"])
            elif op == "add" and add_delta(op, args, regs):
                pass
            elif op in ("add", "sub", "mul", "and", "orr", "eor", "lsl", "lsr", "asr") and (len(args) == 3 or op in ("add", "sub", "and", "orr", "eor") and len(args) == 4):
                dest, first, second = args[:3]
                width = reg_width(dest)
                a = read_reg(regs, first)
                if len(args) == 4:
                    b = shifted_register(regs, second, args[3], width)
                    if b is None:
                        if op not in ("add", "sub"):
                            raise Gap("unsupported logical shift")
                        b = scalar_extension(regs, second, args[3], width)
                        self.features.add("register-extension")
                    else:
                        self.features.add("shifted-register")
                else:
                    b = operand(regs, second, width)
                if op == "and" and a.defined_low and b.immediate is not None and b.immediate < 1 << a.defined_low:
                    source = replace(a, defined_low=0, high_unknown=False)
                    val = source if b.immediate == 1 and a.kind == "bool" else Value("uint", f"({unsigned(source, 32)} & {b.text})", width)
                elif op == "and" and b.immediate == 1 and a.kind == "bool":
                    val = a
                elif (op in ("add", "sub", "mul", "and", "orr", "eor") and a.kind in ("int", "uint", "long", "ulong")
                      and WIDTH[a.kind]*8 == width and (a.kind == b.kind or b.immediate is not None and b.immediate < (1 << (width-1)))):
                    rhs = b.text if b.immediate is None else str(b.immediate)
                    if a.kind == "uint" and b.immediate is not None: rhs += "u"
                    if a.kind == "ulong" and b.immediate is not None: rhs += "UL"
                    symbol = {"add": "+", "sub": "-", "mul": "*", "and": "&", "orr": "|", "eor": "^"}[op]
                    val = Value(a.kind, f"({a.text} {symbol} {rhs})", width)
                else:
                    left = unsigned(a, width)
                    right = unsigned(b, width)
                    symbol = {"add": "+", "sub": "-", "mul": "*", "and": "&", "orr": "|", "eor": "^",
                              "lsl": "<<", "lsr": ">>", "asr": ">>"}[op]
                    if op in ("lsl", "lsr", "asr"):
                        right = f"(int)({right})"
                    if op == "asr":
                        left = f"({'int' if width == 32 else 'long'})({left})"
                    kind = "uint" if width == 32 else "ulong"
                    val = Value(kind, f"({kind})({left} {symbol} {right})", width)
                one_bit = (op == "and" and b.immediate == 1
                           or op == "lsr" and b.immediate == width - 1
                           or op == "eor" and b.immediate == 1 and scalar_is_one_bit(a))
                regs[reg_key(dest)] = self.local_if_long(replace(val, one_bit=True) if one_bit else val, lines)
                self.features.add("arithmetic")
            elif op == "nop":
                pass
            elif (result := scalar_word_result(op, args, regs)) is not None:
                val, feature = result
                regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("integer-" + feature)
            else:
                raise Gap("instruction " + op)
            pos += 1
        raise Gap("control flow falls through method extent")
