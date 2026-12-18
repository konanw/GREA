"""Lower complete ARM64 bodies. Unknown inputs or effects reject the whole method."""

from dataclasses import dataclass, replace
import re

from . import vector_bounds
from .address_arguments import (
    address_argument, address_step, finish_address_call, value_receiver,
)
from .components import projected_type_definitions
from .frame import Frame
from .layout import ByReference, ClosedReference, Gap, Pointer, ReferenceVector, WIDTH, method_name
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
    exact_loop_class: int | None = None
    # Array proofs: the SZARRAY whose length this value holds, the array
    # text this index is proven below (unsigned), and whether a 64-bit value
    # is the sign or zero extension of its own low 32 bits.
    length_of: str | None = None
    matrix_columns: str | None = None
    positive_length: bool = False
    below: str | None = None
    prior_bounds: frozenset[str] = frozenset()
    ext32: bool = False
    # Length of an SZARRAY this method allocated with a constant count.
    vector_length: int | None = None
    # Runtime SZARRAY kind on the successful edge of an exact type check.
    exact_vector: object | None = None
    known_null: bool = False
    # An S load/write clears bits 63:32. An incoming float has no such proof.
    cleared_upper_lane: bool = False
    # Lower bound on this path, independent of an exact allocation length.
    minimum_length: int = 0
    # Exact W expression copied by an unshifted SXTW/UXTW.
    extended_word: str | None = None
    equal_word: str | None = None  # CMP W equality edge, no high-bit claim.
    excluded_length: int | None = None
    # Exact source snapshot and header bias of an X subtraction.
    index_origin: tuple["Value", int] | None = None
    counter_max: int | None = None
    at_most_length: str | None = None
    # Full X relations modulo 2**64: bias + index * stride, and local + delta.
    array_offset: tuple[str, int, int] | None = None
    loop_delta: tuple[str, int] | None = None
    # Low word is source + delta modulo 2**32. No high bits implied.
    word_delta: tuple[str, int] | None = None
    induced_index: bool = False
    # Origin of a reference returned by a uniquely bound direct call.
    direct_result_pc: int | None = None
    # Only an aligned whole reference member can travel in a Q copy.
    reference_lane: bool = False
    tail_padding: int = 0
    # Only exact copies retain non-contiguous aggregate bits and canonical bool bytes.
    aggregate_mask: int = 0
    boolean_bytes: int = 0
    word_max: int | None = None  # Inclusive unsigned bound on bits 31:0 only.
    length_tail: tuple[str, int, int] | None = None  # (array, distance from end, left shift)
    tested_vector: ReferenceVector | None = None  # Only the result of a guarded IsInstance.
    tested_class: int | ClosedReference | None = None
    type_owner: int | None = None  # Core System.Type for a verified typeof expression.
    store_pair: tuple[int, str, str] | None = None

    def covers(self, mask):
        if mask >> self.width:
            return False
        return not self.defined_low or not (mask >> self.defined_low) or not (mask & ~self.aggregate_mask)


@dataclass(frozen=True)
class ManagedAddress:
    element: object
    mode: str
    field_origin: tuple[Value, int] | None = None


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
            if 8 <= int(key[1:]) < 16 and value.kind == "simd-immediate":
                regs[key] = replace(value, width=64, parts=())
            else:
                del regs[key]


def read_reg(regs, reg):
    width = reg_width(reg)
    if reg in ("wzr", "xzr"):
        return integer(0, width)
    if reg_key(reg) not in regs:
        raise Gap("unbound register")
    val = regs[reg_key(reg)]
    if reg[0] in "sd":
        if val.kind == "vector-bits" and len(val.parts) == 2:
            kind, signed, func = ("float", "int", "Int32BitsToSingle") if width == 32 else ("double", "long", "Int64BitsToDouble")
            bits = unsigned(val.parts[0], 64)
            return Value(kind, f"System.BitConverter.{func}(unchecked(({signed})({bits})))", width)
        if val.kind == "simd-immediate":
            kind, signed, func = ("float", "int", "Int32BitsToSingle") if width == 32 else ("double", "long", "Int64BitsToDouble")
            bits = integer(val.immediate, width).text
            return Value(kind, f"System.BitConverter.{func}(unchecked(({signed}){bits}))", width)
        if width == 32 and val.kind == "double" and val.width == 64:
            # S aliases the low word of D, with no FP conversion.
            bits = f"System.BitConverter.DoubleToInt64Bits({val.text})"
            return Value("float", f"System.BitConverter.Int32BitsToSingle(unchecked((int){bits}))", 32)
        if val.kind != ("float" if width == 32 else "double"):
            raise Gap("floating register width mismatch")
    elif val.known_null and width == 32:
        return integer(0, 32)
    elif val.width != width:
        if width > val.width and val.high_unknown:
            raise Gap("unspecified high bits of incoming argument")
        # A W write zeroes the upper 32 bits, even for a negative signed input.
        if val.immediate is not None:
            return integer(val.immediate, width)
        bits = unsigned(replace(val, defined_low=0), min(val.width, width))
        val = Value("uint" if width == 32 else "ulong", f"({'uint' if width == 32 else 'ulong'})({bits})", width,
                    defined_low=val.defined_low if val.defined_low < width else 0, one_bit=val.one_bit,
                    word_max=val.word_max, below=val.below, prior_bounds=val.prior_bounds,
                    induced_index=val.induced_index, ext32=width == 64,
                    length_of=val.length_of, at_most_length=val.at_most_length,
                    aggregate_mask=val.aggregate_mask & ((1 << width) - 1),
                    boolean_bytes=val.boolean_bytes & ((1 << width) - 1))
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
        if cond in ("vs", "vc"):
            unordered = f"({a.kind}.IsNaN({a.text}) || {a.kind}.IsNaN({b.text}))"
            return unordered if cond == "vs" else "!" + unordered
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
    if cond in ("mi", "pl", "vs", "vc"):
        from .scalar_instructions import integer_condition

        return integer_condition((a, b, width, "sub-flags"), cond)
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
    probes = None
    join_loops = False
    join_branches = False
    graph_joins = False
    region_joins = False
    converge = False
    loop_graph = False  # Prefer the same joins within loops, where paths may share no address.
    exit_inputs = False  # Carry explicit loop writes that only a side exit reads.
    exit_candidates = False
    repeated_targets = ()
    tail_joins = None
    split_budget = False
    # Only an isolated exception factory probe collects normal return values.
    allocation_returns = None

    def __init__(self, layout, owner, method, instructions, targets, noops, bindings=None,
                 *, signature=None, local_prefix="v", null_helper=None, receivers=None):
        self.layout, self.owner, self.method = layout, owner, method
        self.code = instructions
        self.pc = {address: i for i, (address, _, _) in enumerate(instructions)}
        self.fields = set()
        self.types = {owner}
        self.locals = 0
        self.steps = 0
        self.visited = set()
        self.expansion = None
        self.throw_exits = {}
        self.return_exits = {}
        self.loop_slot_types = {}
        self.loop_slot_candidates = {}
        self.loop_spill_candidates = {}
        self.loop_register_facts = frozenset()
        self.loop_register_candidates = set()
        self.loop_zero_inputs = {}
        self.list_snapshots = {}
        self.step_limit = 384 if len(instructions) <= 1024 else len(instructions)
        self.features = set()
        self.fp_ops = set()
        self.targets, self.noops = targets, noops
        self.null_helper = null_helper
        self.receivers = receivers
        self.receiver_bases = {}
        self.declared_bases = set()
        self.dependencies = set()
        self.folded_noops = set()
        self.bindings = bindings
        self.call_bindings = []
        self.exception_sites = {}
        self.receiver_forms = {}
        self.open_specs = {}
        self.allocation_constructors = set()
        self.initializer_fields = set()
        self.class_inits = set()
        self.metadata_guards = {}
        self.local_prefix = local_prefix
        self.signature_kind = layout.signature_kind
        self.indirect_result = None
        self.check_result_order = False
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
        if isinstance(kind, Pointer):
            from .registered_pointers import pointer_expression

            self.features.add("registered-pointer")
            return pointer_expression(val, kind)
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
            if val.immediate == 0 or val.known_null: return "null"
            if val.kind == kind or (kind == "object" and self.layout.is_ref(val.kind)): return val.text
            upcast = self.reference_upcast(val, kind)
            if upcast is not None:
                return upcast
            from .loop_values import suggest_reference

            suggest_reference(self, val, kind)
            raise Gap("unproven managed reference conversion")
        if kind in ("float", "double"):
            raise Gap("incompatible floating return or store")
        if kind == "bool":
            # The managed ABI consumes exactly one byte, including STRB.
            if val.immediate is not None and val.immediate & 255 in (0, 1):
                return "true" if val.immediate & 255 else "false"
            from .player_blocks_support import scalar_is_one_bit

            if scalar_is_one_bit(val) or val.one_bit and val.width == 32 and not val.defined_low:
                return f"({unsigned(val, val.width)} != 0)"
            if val.boolean_bytes & 1 or val.word_max in (0, 1):
                bits = unsigned(replace(val, defined_low=0), val.width)
                return f"((byte)({bits}) != 0)"
            raise Gap("unproven boolean value")
        return f"({kind})({unsigned(replace(val, defined_low=0), val.width)})"

    def reference_upcast(self, val, kind):
        """Keep the native identity and the exact declared argument type."""
        from .reference_projection import equivalent_signature, project_upcast, vector_conversion

        if not val.text or not self.layout.is_ref(val.kind) or not self.layout.is_ref(kind):
            return None
        if equivalent_signature(val.kind, kind):
            self.features.add("equivalent-vector-signature")
            return val.text
        if (val.kind == "object" and val.width == 64 and val.tested_class is not None
                and equivalent_signature(val.tested_class, kind)):
            self.features.add("tested-class-conversion")
            return f"(({self.layout.type_name(kind)})({val.text}))"
        if vector_conversion(self, val, kind):
            return f"(({self.layout.type_name(kind)})({val.text}))"
        if (isinstance(val.kind, (int, ClosedReference)) and isinstance(kind, (int, ClosedReference))
                and project_upcast(self, val.kind, kind)):
            return f"(({self.layout.type_name(kind)})({val.text}))"
        return None

    def lower(self):
        if self.method["genericContainerIndex"] >= 0 or self.layout.types[self.owner]["genericContainerIndex"] >= 0:
            raise Gap("generic method or owner")
        return self.lower_entry()

    def lower_entry(self):
        from .scalar_stack import incoming_record, parameter_location

        if self.result in ("nint", "nuint") or any(kind in ("nint", "nuint") for kind, _ in self.params):
            self.features.add("native-integer-signature")
        if isinstance(self.result, Pointer):
            self.features.add("registered-pointer")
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
            if slot is not None and record and (record.hfa or record.size <= 16):
                incoming_record(self, frame, slot, record, "@" + name)
            elif slot is None:
                inputs = abi_inputs(self, kind, "@" + name, record)
                for reg, val in zip(names, inputs, strict=True):
                    registers[reg_key(reg)] = val
            else:
                val, = abi_inputs(self, kind, "@" + name, record)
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
                from .indirect_result import field_snapshot, stores_only

                if snapshot := field_snapshot(self):
                    return [snapshot]
                if not stores_only(self.code):
                    # Pure memory copies require the stricter byte-for-byte
                    # proof above. For computed results check each exit path.
                    if all(op in ("ldr", "ldur", "ldp", "str", "stur", "stp", "ret") for _, op, _ in self.code):
                        raise Gap("unproven indirect result aliasing")
                    self.check_result_order = True
                    self.features.add("ordered-indirect-result")
            use_record(self, self.result_record)
            self.features.add("indirect-value-result")
            self.indirect_result = Value(ManagedAddress(self.result, "result"), f"{self.local_prefix}0", 64)
            registers["g8"] = self.indirect_result
            prefix.append(f"{self.layout.type_name(self.result)} {self.indirect_result.text} = default;")
        from .player_blocks import scalar_loops

        self.loops = scalar_loops(self)
        if self.repeated_targets:
            from .shared_tails import shared_tails

            self.tail_joins = shared_tails(self, registers)
        body = self.path(0, registers, None, 0, frame)
        if self.tail_joins is not None and self.probes is None:
            body = self.tail_joins.finish(self, None, body, 0, export=self.tail_joins.export)
        return prefix + body

    def direct_call(self, pc, addr, regs, lines, frame, *, allow_address=True):
        if "delegate-allocation" in self.features:
            from .delegate_construction import emit_constructor

            if emit_constructor(self, pc, addr, regs, lines):
                return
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
        if self.global_memory is not None and self.global_memory.call(addr, regs, pc=pc):
            return
        if addr not in self.targets and self.receivers is not None and self.receivers.check_thunk(
                self, pc, addr, regs, frame, lines):
            return
        if addr not in self.targets and self.bindings is not None:
            handled = self.bindings.emit(self, pc, addr, regs, lines, frame if allow_address else None)
            if handled is not None:
                return handled
            from .runtime_class_init import direct_class_init

            if direct_class_init(self, pc, addr, regs, frame, lines):
                return
        if target is None and allow_address and frame is not None:
            from .record_copy import emit_copy

            if emit_copy(self, pc, addr, regs, frame, lines):
                return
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
        from .unused_arguments import default_argument, self_receiver

        unread = (self_receiver(self, target, addr)
                  if not target["flags"] & 16 and default_argument(self, addr, owner, "x0", regs) else None)
        if getattr(self.bindings, "open_closure", False) and unread is None:
            from .enum_receiver import emit_enum_receiver
            from .framework_receivers import emit_framework_call
            from .unused_arguments import emit_without_receiver

            if emit_without_receiver(self, target, pc, addr, regs, frame, lines, allow_address):
                return
            if allow_address and emit_enum_receiver(self, target, pc, addr, regs, lines, frame):
                return
            if emit_framework_call(self, target, pc, addr, regs, lines, frame=frame if allow_address else None):
                return
        gp = 0
        this = None
        stack_temps = {}
        if target["flags"] & 16:
            receiver = self.layout.type_name(owner)
        else:
            try:
                this = unread or read_reg(regs, "x0")
                if this.kind == owner and (this.receiver or this.nonnull):
                    if self.layout.bits[owner] & 3 == 1 and getattr(self.bindings, "open_closure", False):
                        # An open receiver may read or replace every member of this value.
                        try:
                            use_record(self, self.layout.value_record(owner))
                        except Gap as gap:
                            # Forwarding this to its own generated body needs only
                            # the members accessed by the two bodies. Never let
                            # the linker replace that body with an opaque call.
                            if (str(gap) != "unproven closed generic value ABI"
                                    or not this.receiver or owner != self.owner or this.text != "this"):
                                raise
                            self.call_bindings.append(dict(pc=pc, target=addr, method=target["index"],
                                                           requiresReceiverBody=True))
                    receiver = this.text
                    interior = False
                else:
                    receiver = allow_address and value_receiver(self, target, addr, this, frame, lines, stack_temps, pc=pc)
                    interior = bool(receiver)
                    if not interior:
                        if self.receivers is None:
                            raise Gap("unproven non-null call receiver")
                        receiver = self.receivers.receiver(self, this, owner, pc, addr, lines)
            except Gap:
                # X0 can also hold an unrelated leftover. Prefer the body call,
                # but never rename a possibly null object of the right class.
                if getattr(regs.get("g0"), "kind", owner) != owner:
                    unread = self_receiver(self, target, addr)
                if unread is None and allow_address and getattr(self.bindings, "open_closure", False) and self.receivers is not None:
                    from .nullable_receiver import emit_nullable_receiver
                    from .unused_receiver import emit_unused_receiver

                    if (emit_unused_receiver(self, target, pc, addr, regs, lines, frame)
                            or emit_nullable_receiver(self, target, pc, addr, regs, lines, frame)):
                        return
                if unread is None:
                    raise
                this, receiver, interior = unread, unread.text, False
            if self.receiver_forms.setdefault(pc, "instance") != "instance":
                raise Gap("mixed direct receiver forms at one call site")
            if not (this.receiver or interior):
                if self.bindings is not None:
                    from .scalar_eh import check_escape

                    check_escape(self, pc, "guarded direct call has a native exception landing pad")
                self.features.add("guarded-call-receiver")
            gp = 1
        self.types.add(owner)
        if stack_temps:
            self.call_bindings.append(dict(pc=pc, target=addr, method=target["index"], stackReceiver=True))
        from .indirect_result import reserve_result

        result = self.signature_kind(target["returnTypeIndex"])
        buffer = reserve_result(self, result, regs, frame if allow_address else None, stack_temps)
        unused = [0] if unread else []
        args = self.call_arguments(self.layout.parameters(target, self.signature_kind), regs, gp,
                                   frame=frame, lines=lines, allow_address=allow_address, stack_temps=stack_temps,
                                   entry=addr, unused=unused, result_buffer=buffer)
        if unused:
            self.features.add("unused-call-argument")
            self.call_bindings.append(dict(pc=pc, target=addr, method=target["index"], unusedArguments=unused))
        if this is not None and target["name"] == ".ctor":
            from .runtime_allocations import fuse_constructor

            if fuse_constructor(self, pc, target, this, args, regs, lines):
                return
        self.dependencies.add(target["index"])
        call = receiver + "." + method_name(target) + "(" + ", ".join(args) + ")"
        self.features.add("direct-call")
        self.call_result(result, call, regs, lines, result_buffer=buffer)
        if isinstance(result, int) and self.layout.is_ref(result) and getattr(self.bindings, "open_closure", False):
            regs["g0"] = replace(regs["g0"], direct_result_pc=pc)

    def call_arguments(self, params, regs, gp=0, *, frame=None, lines=None, allow_address=True, stack_temps=None,
                       entry=None, unused=None, result_buffer=None):
        from .unused_arguments import default_argument
        from .scalar_stack import outgoing_record, parameter_location, stack_argument_value

        params = tuple(params)
        first = gp
        fp, offset, args, values = 0, 0, [], []
        if stack_temps is None:
            stack_temps = {}
        if allow_address and len(params) == 2:
            from .stack_records import nested_ref_pair

            regs = nested_ref_pair(self, params, regs, gp, frame, lines, stack_temps)
        outgoing = set()
        for kind, _ in params:
            if isinstance(kind, Pointer):
                self.features.add("registered-pointer")
            value = None
            record = abi_record(self, kind)
            names, gp, fp, slot, offset = parameter_location(self, kind, gp, fp, record, offset)
            if isinstance(kind, ByReference) or record and not record.hfa and record.size > 16:
                from .array_elements import element_argument

                if slot is None:
                    value = read_reg(regs, names[0])
                else:
                    if frame is None or frame.sp + slot > -8:
                        raise Gap("stack argument crosses the call frame")
                    at = frame.sp + slot
                    value = frame.slots.get((at, 8))
                    if value is None or value.width != 64 or value.defined_low:
                        raise Gap("unproven outgoing address slot")
                    outgoing.add(at)
                    self.features.add("outgoing-stack-address")
                element = element_argument(value, kind)
                if element is not None:
                    self.features.add("array-element-byref")
                    args.append(element)
                elif allow_address:
                    args.append(address_argument(self, value, kind, frame, lines, stack_temps))
                else:
                    raise Gap("unproven address argument at call")
            elif slot is None and not record and default_argument(self, entry, kind, names[0], regs):
                unused.append(first + len(args))
                args.append("default")
            elif slot is None:
                args.append(abi_expression(self, kind, record, names, regs))
            else:
                if frame is None:
                    raise Gap("stack argument")
                at = frame.sp + slot
                if record:
                    args.append(outgoing_record(self, frame, at, kind, record))
                elif (entry is not None and self.receivers is not None and frame.sp <= at <= -8
                        and (kind in WIDTH or self.layout.is_ref(kind))
                        and not any(pos < at + 8 and pos + size > at for pos, size in frame.slots)
                        and self.receivers.unused.proven(entry, slot, bank="stack")):
                    unused.append(first + len(args))
                    args.append("default")
                else:
                    args.append(self.convert(stack_argument_value(self, frame, at, kind), kind))
                outgoing.update(range(at, frame.sp + offset, 8))
                self.features.add("outgoing-stack-argument")
            values.append(value)
            self.types.update(projected_type_definitions(kind))
        if frame is not None and gp == 8 and (result_buffer is not None or stack_temps):
            # The hidden MethodInfo also owns a slot after the explicit arguments.
            outgoing.add(frame.sp + offset)
        if frame is not None and frame.guard:
            for at, size in stack_temps:
                frame.check_guard(at, size)
            # Even an unread hidden MethodInfo can own an outgoing stack slot.
            if gp == 8:
                frame.check_guard(frame.sp, offset + 8)
        if outgoing:
            # Callees own their stack argument slots and may reuse them.
            def overlaps_outgoing(key):
                return any(key[0] < slot + 8 and slot < sum(key) for slot in outgoing)

            if any(overlaps_outgoing(key) for key in stack_temps):
                raise Gap("address argument overlaps outgoing stack argument")
            frame.slots = {key: value for key, value in frame.slots.items() if not overlaps_outgoing(key)}
        finish_address_call(self, params, values, frame, stack_temps)
        return args

    def call_result(self, result, call, regs, lines, *, result_buffer=None):
        clobber_call_registers(regs)
        if result == "void":
            lines.append(call + ";")
        else:
            self.locals += 1
            name = f"{self.local_prefix}{self.locals}"
            self.call_local = name, result
            lines.append(f"var {name} = {call};")
            record = abi_record(self, result)
            if isinstance(result, ByReference):
                raise Gap("unproven address result at call")
            if record and not record.hfa and record.size > 16:
                from .indirect_result import publish_result

                publish_result(self, result_buffer, record, name)
                self.types.update(projected_type_definitions(result))
                return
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
        from .address_selection import StringTableAddress, read_table_address
        from .boxed_records import BoxInterior, read_member
        from .scalar_unbox import ScalarInterior, read_scalar
        from .empty_array_receiver import EmptyArrayClass, read_empty

        if isinstance(receiver.kind, EmptyArrayClass):
            regs[reg_key(reg)] = read_empty(receiver.kind, op, reg, offset)
            return
        if isinstance(receiver.kind, Pointer):
            from .registered_pointers import pointer_memory

            pointer_memory(self, op, reg, receiver, offset, regs, lines)
            return
        if isinstance(receiver.kind, ScalarInterior):
            read_scalar(self, receiver.kind, op, reg, offset, regs, lines)
            return
        if isinstance(receiver.kind, BoxInterior):
            read_member(self, receiver.kind, op, reg, offset, regs, lines)
            return
        if displaced_stack(op, reg, receiver, offset, regs, frame):
            self.features.add("private-stack-address")
            return
        if isinstance(receiver.kind, StringTableAddress):
            regs[reg_key(reg)] = read_table_address(self, receiver.kind, op, reg, offset, frame)
            return
        if isinstance(receiver.kind, IndexedStringSlot):
            select_string_slot(self, op, reg, receiver, offset, regs, lines)
            return
        from .array_elements import ArrayData, ArrayElement, PendingElement, constant_data_element, element_access
        from .matrix_elements import matrix_memory
        from .record_cursor import RecordCursor

        if matrix_memory(self, op, reg, receiver, offset, regs, lines):
            return
        if isinstance(receiver.kind, RecordCursor):
            offset += receiver.kind.displacement
            receiver = receiver.kind.address()
        if isinstance(receiver.kind, PendingElement):
            receiver = receiver.kind.resolve(self, regs)
        if isinstance(receiver.kind, ArrayElement):
            if not element_access(self, op, reg, receiver, offset, regs, lines):
                raise Gap("array element access outside its element")
            return
        if isinstance(receiver.kind, ArrayData):
            return constant_data_element(self, op, reg, receiver.kind, offset, regs, lines)
        from .array_elements import constant_element

        if constant_element(self, op, reg, receiver, offset, regs, lines):
            return
        if op in ("ldr", "ldur") and reg.startswith("x"):
            from .indirect_dispatch import dispatch_load

            if dispatch_load(self, op, reg, receiver, offset, regs):
                return
        width = 16 if reg.startswith("q") else storage_width(op, reg)
        if isinstance(receiver.kind, ManagedAddress) and receiver.kind.field_origin is not None:
            from .packed_fields import field_transfer_base

            receiver, offset = field_transfer_base(self, receiver, offset, width)
        from .closed_values import closed_value

        if isinstance(receiver.kind, ManagedAddress) and (
                closed_value(self.layout, receiver.kind.element) or
                isinstance(receiver.kind.element, int) and self.layout.bits[receiver.kind.element] & 3 == 1):
            record_storage(self, op, reg, receiver, offset, regs, lines, frame.writes)
            return
        if reg.startswith("q"):
            from .packed_fields import vector_literal

            if vector_literal(self, op, reg, receiver, offset, regs):
                return
            if receiver.kind == "static-storage" and self.global_memory is not None:
                self.global_memory.static_memory(op, reg, receiver, offset, regs, lines, frame.initialized)
                return
            if not isinstance(receiver.kind, int):
                raise Gap("unproven vector memory transfer")
        if receiver.address is not None:
            if self.bindings is not None and op == "ldr" and reg.startswith("x") and receiver.kind in ("literal-address", "method-spec"):
                value = self.bindings.read_method_context(receiver, offset)
                if value is not None:
                    if value.address is None and receiver.address in frame.initialized:
                        value = replace(value, literal_slot=receiver.address)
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
            from .receiver_fields import closed_access

            if closed_access(self, receiver, op, reg, offset, regs, lines):
                return
            if self.receivers is not None and self.receivers.length(self, receiver, op, reg, offset, regs, lines):
                return
            raise Gap("unproven field receiver")
        if loop and self.layout.is_ref(receiver.kind) and not (receiver.receiver or receiver.nonnull):
            raise Gap("unproven loop field receiver")
        from .registered_pointers import pointer_field

        if pointer_field(self, op, reg, receiver, offset, regs, lines):
            return
        base = receiver.text
        try:
            path = field_path(self, receiver.kind, offset)
        except Gap as gap:
            if str(gap) != "field layout or field type":
                raise
            from .registered_fields import inherited_storage
            from .scalar_storage import interior_integer_load

            if interior_integer_load(self, op, reg, receiver, offset, width, regs, lines):
                return
            path, edges, declaring = inherited_storage(self, receiver.kind, offset, width)
            self.receiver_bases.update(edges)
            self.features.add("inherited-instance-field")
            base = f"(({self.layout.type_name(declaring)})({base}))"
        self.fields.update(path)
        self.features.add("field-write" if op.startswith("st") else "field-read")
        kind = path[-1].kind
        self.types.update(projected_type_definitions(kind))
        target = base + "".join(".@" + field.name for field in path)
        if hasattr(self.layout, "size_ptrs") and width > WIDTH.get(self.layout.scalar(kind), 8):
            from .packed_fields import packed_instance

            packed_instance(self, op, reg, base, path[0].owner, offset, width, regs, lines,
                            live=receiver.receiver or receiver.nonnull)
        else:
            self.access_storage(op, reg, kind, target, regs, lines)
        if self.layout.is_ref(receiver.kind):
            from .player_flow import scalar_mark_nonnull

            scalar_mark_nonnull(regs, frame, receiver)

    def access_storage(self, op, reg, kind, target, regs, lines):
        primitive = self.layout.scalar(kind)
        width = storage_width(op, reg)
        storage = 8 if self.layout.is_ref(primitive) else WIDTH[primitive]
        cross_bank = (reg[0] in "sd") != (primitive in ("float", "double"))
        if width < storage and (kind == primitive or isinstance(kind, int) and self.layout.bits[kind] & 2):
            from .scalar_storage import field_prefix

            if field_prefix(self, op, reg, primitive, target, regs, lines, width):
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
            kind = "int" if reg[0] == "w" else "long"
            val = Value(kind, f"({kind})({signed})({val.text})", reg_width(reg), ext32=reg.startswith("x"))
        regs[reg_key(reg)] = replace(val, cleared_upper_lane=True) if reg.startswith("s") else val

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

    def paired_fields(self, op, text, regs, lines, frame, *, loop=False):
        match = re.fullmatch(r"([wxsdq](?:\d+|zr)), ([wxsdq](?:\d+|zr)), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]", text)
        if not match:
            raise Gap("unsupported paired addressing")
        first, second, base, displacement = match.groups()
        if op == "ldpsw" and first[0] != "x":
            raise Gap("invalid signed paired load")
        if first[0] != second[0] or (op in ("ldp", "ldpsw") and first == second):
            raise Gap("overlapping paired registers")
        offset = int(displacement or "0", 0)
        receiver = read_reg(regs, base)
        access = {"ldp": "ldr", "ldpsw": "ldrsw", "stp": "str"}[op]
        for reg in (first, second):
            self.memory(access, f"{reg}, [{base}, #{offset}]", regs, lines, base_value=receiver, frame=frame, loop=loop)
            offset += 16 if reg.startswith("q") else storage_width(access, reg)
        regs.pop("gzr", None)

    def target(self, text, pos, stop=None):
        target = self.pc.get(int(text.removeprefix("#"), 0))
        if target is None:
            raise Gap("external branch or tail call")
        if target <= pos:
            from .player_blocks import scalar_backward_return
            from .scalar_control_flow import LoopScope, cannot_reenter, throw_target

            if isinstance(stop, LoopScope) and stop.latch < pos <= stop.extent and target in stop.rejoins:
                self.features.add("out-of-line-loop-arm")
                return target
            loop = self.loops.get(target)
            if loop and loop.side_entry and (pos == loop.latch or pos in loop.early_latches):
                # A partial first iteration arrived here outside LoopScope.
                # path() will start a fresh typed loop at the actual header.
                self.features.add("peeled-loop-entry")
            elif target in self.throw_exits or throw_target(self, target):
                self.features.add("backward-exit")
            elif scalar_backward_return(self.code, target, pos):
                self.features.add("backward-return")
            elif cannot_reenter(self.code, self.pc, target, pos, lower=self):
                self.features.add("backward-exit")
            else:
                raise Gap("loop or backward branch")
        return target

    def path(self, pos, regs, flags, depth, frame, *, stop=None):
        from .player_blocks import scalar_loop
        from .player_blocks_support import (scalar_branch_test, scalar_condition, scalar_extension, scalar_is_one_bit,
                                            scalar_movi, scalar_simd_copy, scalar_stack_access, scalar_tst)

        from .scalar_eh import call_supported
        from .scalar_catch import wrap_call
        from .scalar_finally import prepare_monitor, finish_monitor
        from .scalar_addressing import conditional_reference, refine_array_bound, refine_unsigned_bound, stack_address
        from .scalar_float import scalar_float
        from .scalar_lanes import scalar_lanes
        from .scalar_instructions import (arithmetic_operand, conditional_compare, conditional_word, flag_arithmetic,
                                          masked_immediate, partial_word, reverse_halfword, scalar_word_result, shift_count, shifted_register)
        from .player_flow import scalar_mark_nonnull, scalar_refine_nonnull
        from .indirect_dispatch import direct_tail, invoke
        from .receiver_classes import exact_class_test, hierarchy_branch, sealed_select
        from .receiver_fields import conditional_field_load
        from .relative_switch import add_delta, emit_switch, load_delta, masked_index, upper_bound
        from .address_selection import table_address
        from .array_elements import (element_address as array_element_address, length_tail, multiplied_element,
                                     refine_constant_bound)
        from .scalar_control_flow import LoopScope, reusable_return, guarded_loop, return_state
        from .branch_join import JoinEnd, join_branch

        lines = []
        epilogue = None
        ready_load = None
        if isinstance(stop, JoinEnd):
            scope, end = stop.scope, stop.position
            in_loop = scope is not None
        else:
            scope = stop if isinstance(stop, LoopScope) else None
            end, in_loop = stop, stop is not None
        chunked = self.graph_joins or self.snapshot_on_rejection or len(self.code) > 4096
        if depth > (24 if self.graph_joins else 12):
            raise Gap("branch depth")
        while pos < len(self.code):
            if stop is None and self.probes is not None and self.probes.defer(self, pos, regs, flags, frame):
                return lines
            if (stop is None and self.tail_joins is not None and self.probes is None
                    and pos in self.tail_joins.targets):
                return [*lines, self.tail_joins.arrive(pos, regs.copy(), flags, frame.copy())]
            # The opt-in diagnostics pass restores instruction inputs on failure.
            checkpoint = (regs.copy(), flags, frame.copy()) if self.snapshot_on_rejection else None
            if pos != end and frame.guard and pos in (frame.guard.load, frame.guard.store, frame.guard.check):
                from .stack_guard import consume

                if pos == frame.guard.check:
                    flags = None
                pos = consume(frame.guard, pos, frame, regs)
                continue
            if self.check_result_order:
                from .indirect_result import check_result_tail

                check_result_tail(self, pos, regs, frame, stop)
            if pos == end:
                return lines, regs, flags
            if isinstance(stop, JoinEnd) and scope is not None:
                if self.converge and not scope.head <= pos <= scope.extent:
                    # An exit from this loop cannot feed an internal join.
                    # Lower it to completion, including any parent latch.
                    return [*lines, *self.path(pos, regs, flags, depth, frame, stop=scope.parent)]
                if (not scope.head <= pos < scope.latch or pos in scope.early_latches
                        or pos in self.loops):
                    raise Gap("branch arm terminated before its join")
            if isinstance(stop, LoopScope):
                if stop.joins is not None and pos in stop.joins.targets:
                    return [*lines, stop.joins.arrive(pos, regs, flags, frame)]
                if pos == stop.latch or pos in stop.early_latches:
                    return [*lines, *stop.finish(pos, regs, flags, depth, frame)]
                if (stop.parent and pos == stop.parent.latch and stop.head < pos < stop.latch
                        and stop.parent.extent == stop.latch):
                    return [*lines, *stop.parent.finish(pos, regs, flags, depth, frame, inner=stop)]
                if not stop.head <= pos <= stop.extent:
                    return [*lines, *self.path(pos, regs, flags, depth, frame, stop=stop.parent)]
                if pos != stop.head and pos not in stop.rejoins and pos in self.loops:
                    return [*lines, *scalar_loop(self, pos, regs, depth, frame, parent=stop)]
            if stop is None and pos in self.loops:
                if self.code[0][0] in getattr(self.layout.elf, "exception_tables", ()):
                    from .scalar_regions import protected_loop

                    region = protected_loop(self, pos, regs, depth, frame)
                    if region is not None:
                        return [*lines, *region]
                return [*lines, *scalar_loop(self, pos, regs, depth, frame)]
            if pos in self.throw_exits:
                self.features.add("shared-throw-exit")
                return [*lines, self.throw_exits[pos]]
            pc, op, text = self.code[pos]
            if stop is None and epilogue is None and op in ("mov", "ldr", "ldp", "ret") and reusable_return(self, pos):
                state = return_state(regs, frame)
                cached = self.return_exits.get(pos)
                if cached is not None and cached[0] == state:
                    self.features.add("shared-return-exit")
                    if op in ("ldr", "ldp") and self.result != "void":
                        # Only the stack/link proof is common. The scalar
                        # result still comes from this predecessor's X0/W0.
                        return [*lines, f"return {abi_result(self, self.result, None, regs)};"]
                    return [*lines, cached[1]]
                epilogue = pos, state
            self.steps += 1
            if chunked and pos in self.visited:
                if self.expansion is None:
                    from .branch_graph import ExpansionBudget

                    # Continued scans discard the output. Bound their extra
                    # exploration more tightly than an actual lowering retry.
                    if self.snapshot_on_rejection:
                        self.expansion = ExpansionBudget(768, chunk_limit=640)
                    elif self.region_joins:
                        self.expansion = ExpansionBudget(2048, chunk_limit=1024)
                    else:
                        self.expansion = ExpansionBudget()
                self.expansion.revisit(pos)
            self.visited.add(pos)
            if not chunked:
                repeats = self.steps - len(self.visited)
                if (repeats > 384 if self.split_budget else repeats and self.steps > self.step_limit):
                    raise Gap("control-flow expansion limit")
            args = text.split(", ") if text else []
            if op == "mrs" and "tpidr_el0" in text:
                from .stack_guard import recognize

                if following := recognize(self, pos, frame, regs):
                    pos = following
                    continue
            if op == "and" and frame.switch_bound is not None:
                op, args = masked_index(args, frame.switch_bound)
            if op in ("sturb", "sturh", "ldurb", "ldurh", "ldursb", "ldursh", "ldursw"):
                # Capstone already reports the unscaled displacement in bytes.
                op = op.replace("ur", "r")
                self.features.add("unscaled-narrow-memory")
            if op in ("br", "blr") and text == "xzr":
                raise Gap("indirect branch through zero register")
            if (op == "ldrh" and text.endswith(", #0x12a]")
                    and (stop is None or isinstance(stop, LoopScope))):
                from .interface_dispatch import lookup, split_lookup

                # A single proven search rejoins before invocation. Resume in
                # the same outer loop, with its normal latch and exit proofs.
                if text == "w9, [x8, #0x12a]":
                    split = split_lookup(self, pos, regs, flags, frame, depth, scope)
                    if split is not None:
                        return [*lines, *split]
                resume = lookup(self, pos, regs, frame, lines, flags)
                if resume is not None:
                    pos, flags = resume, None
                    continue
            if op == "br" and (stop is None or isinstance(stop, LoopScope)):
                switch = emit_switch(self, pos, text, regs, flags, depth, frame, scope=scope)
                if switch is not None:
                    return [*lines, *switch]
                entry = direct_tail(self, pos, text, regs)
                if entry is not None:
                    op, args = "b", [f"#{entry:#x}"]
            call_start = len(lines)
            unwind = None
            if op in ("bl", "blr") and self.code[0][0] in getattr(self.layout.elf, "exception_tables", ()):
                unwind = regs.copy(), frame.copy()
            region = getattr(self, "cleanup_region", None)
            if region and op in ("bl", "blr"):
                region.prepare(pc, regs, frame)
            if op in ("br", "blr") and invoke(self, pos, text, regs, lines, frame):
                if (skip := wrap_call(self, pc, lines, call_start, unwind, depth)) is None:
                    return lines
                pos += skip
                if op == "blr":
                    regs.pop("g30", None)
                    flags = None
                    pos += 1
                    continue
                op, args = "ret", []
            if op in ("b", "bl"):
                target = int(args[0][1:], 0)
                if op == "bl" or target not in self.pc:
                    if target not in self.noops and not call_supported(self, pos, regs):
                        raise Gap("direct call covered by native exception handler")
                    if (op == "bl" and pos == len(self.code) - 1 and target in self.targets
                            and getattr(self.bindings, "open_closure", False)):
                        from .terminal_throw import emit_terminal_throw

                        if emit_terminal_throw(self, pc, target, regs, lines):
                            return lines
                    if pc in self.exception_sites:
                        prepare_monitor(self, pc, regs, frame, lines)
                    if self.direct_call(pc, target, regs, lines, frame):
                        handler = self.exception_sites.get(pc, {})
                        if handler.get("kind") == "empty-cleanup-rethrow":
                            wrap_call(self, pc, lines, call_start, unwind, depth)
                        site = self.call_bindings[-1]
                        if site.get("pc") == pc and site.get("runtime") in (
                                "NullReferenceException", "IndexOutOfRangeException"):
                            if handler.get("kind") == "catch-return":
                                # The handler can use live saved values. Rebuild it for
                                # each incoming edge, never cache the bare throw.
                                if handler.get("runtimeThrow") != site["runtime"]:
                                    raise Gap("protected throw differs from its proven runtime helper")
                                wrap_call(self, pc, lines, call_start, unwind, depth)
                            elif not handler.keys() & {"wrapperSpill", "payloadSpill", "stackReloads", "outerCleanups"}:
                                self.throw_exits[pos] = lines[-1]
                        return lines
                    if region and pc in (region.move, region.normal):
                        region.capture(self, pc, lines, call_start)
                    if self.exception_sites.get(pc, {}).get("enter") == pc:
                        finish_monitor(self, pc, regs, frame, lines, call_start, depth)
                        return lines
                    if (skip := wrap_call(self, pc, lines, call_start, unwind, depth)) is None:
                        return lines
                    pos += skip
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
                    if isinstance(kind.element, int) and self.layout.bits[kind.element] & 3 == 1:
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
                    if self.allocation_returns is not None:
                        self.allocation_returns.append(first)
                    self.ordinary_return = True
                    if self.result_gap is not None:
                        raise Gap(self.result_gap)
                    record = abi_record(self, self.result) if self.metadata_result else self.result_record
                    lines.append(f"return {abi_result(self, self.result, record, regs)};")
                if epilogue is not None:
                    start, state = epilogue
                    self.return_exits[start] = state, lines[-1]
                return lines
            if op in ("sub", "add") and args[:2] == ["sp", "sp"] and len(args) == 3 and args[2].startswith("#"):
                frame.adjust(int(args[2][1:], 0) * (1 if op == "add" else -1))
            elif op in ("add", "mov") and (address := stack_address(op, text, frame)) is not None:
                register, value = address
                regs[register] = value
            elif stop is None and op == "add" and (selected := conditional_field_load(self, pos, regs, frame, lines)):
                pos, flags = selected
                continue
            elif address_step(self, op, args, regs, frame, loop=in_loop):
                pass
            elif op in ("stp", "ldp", "stnp", "ldnp", "str", "ldr", "stur", "ldur",
                        "strb", "strh", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw") and ", [sp" in text:
                if scalar_stack_access(frame, op, text, regs, lower=self):
                    self.features.add("stack-zero-register")
            elif op in ("stp", "ldp", "stnp", "ldnp", "ldpsw"):
                self.paired_fields(op.replace("np", "p"), text, regs, lines, frame, loop=in_loop)
                if "zr, " in text:
                    self.features.add("paired-zero-register")
            elif op in ("ldr", "ldur", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw", "str", "stur", "strb", "strh"):
                if op == "ldr" and self.global_memory and text.endswith(", #0x40]"):
                    from .scalar_unbox import inline_unbox

                    if after_unbox := inline_unbox(self, pos, regs, frame, lines, end, scope):
                        pos, flags = after_unbox, None
                        continue
                if self.global_memory and op == "ldr" and text.endswith(", #0x38]"):
                    from .empty_array_receiver import inline_empty

                    limit = end
                    if scope is not None:
                        limit = min(i for i in (end, scope.latch, *scope.early_latches, len(self.code))
                                    if isinstance(i, int) and i > pos)
                    if after_empty := inline_empty(self, pos, regs, frame, lines, limit=limit, loop=in_loop):
                        pos, flags = after_empty, None
                        continue
                if op == "ldr" and len(args) == 2 and args[0].startswith("x"):
                    from .array_store_checks import checked_store

                    if after_check := checked_store(self, pos, regs, lines, end=end, scope=scope):
                        pos, flags = after_check, None
                        continue
                if stop is None and op == "ldr" and self.global_memory and text.endswith("tw #3]"):
                    from .metadata_tables import method_table

                    if table := method_table(self, pos, regs, flags, depth, frame):
                        return [*lines, *table]
                if stop is None and op == "ldr" and args[0] == "x1" and self.global_memory:
                    from .array_initializers import initialize_array

                    if after_initializer := initialize_array(self, pos, regs, frame, lines):
                        pos, flags = after_initializer, None
                        continue
                if op == "ldrb" and text.endswith(", #0x12c]"):
                    branch = hierarchy_branch(self, pos, regs, frame, depth, stop=stop)
                    if isinstance(branch, tuple):
                        block, pos, regs, flags = branch
                        lines.extend(block)
                        continue
                    if branch is not None:
                        return [*lines, *branch]
                if not load_delta(getattr(self.layout, "elf", None), op, text, regs, frame.switch_bound):
                    self.memory(op, text, regs, lines, frame=frame, loop=in_loop)
                    if op == "ldr" and args[0].startswith("w") and text.endswith(", #0xe0]"):
                        ready_load = pos, regs.get(reg_key(args[0])), len(lines)
            elif op in ("adrp", "adr"):
                address = int(args[1][1:], 0)
                regs[reg_key(args[0])] = Value("literal-address", "", 64, address=address)
            elif op == "add" and len(args) == 3 and args[0].startswith("x") and args[2].startswith("#") and read_reg(regs, args[1]).kind == "literal-address":
                addr = read_reg(regs, args[1]).address + int(args[2][1:], 0)
                regs[reg_key(args[0])] = Value("literal-address", "", 64, address=addr)
            elif scalar_lanes(self, op, args, regs, lines):
                self.features.add("simd-" + op)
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
                if (op == "mov" and dest.startswith("x") and re.fullmatch(r"x\d+", source)
                        and (raw := regs.get(reg_key(source))) is not None and raw.high_unknown):
                    # A register copy does not observe the upper half. Preserve
                    # the incoming ABI width until an actual consumer reads it.
                    val = raw
                elif op == "fmov" and source.startswith("#"):
                    number = float(source[1:])
                    kind = "float" if dest.startswith("s") else "double"
                    val = Value(kind, repr(number) + ("f" if kind == "float" else "d"), width)
                else:
                    val = operand(regs, source, width)
                    if (dest[0] in "sd") != (val.kind in ("double", "float")):
                        if op != "fmov" or width != val.width:
                            raise Gap("cross-bank move")
                        val = self.bitcast(val, dest)
                if dest.startswith("s"):
                    val = replace(val, cleared_upper_lane=True)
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
            elif op == "cmp" and len(args) == 3:
                width = reg_width(args[0])
                right = arithmetic_operand(regs, args[1], args[2], width)
                flags = read_reg(regs, args[0]), right, width
                self.features.add("modified-comparison")
            elif op in ("ccmp", "fccmp") and len(args) == 4:
                flags = conditional_compare(op, args, regs, flags, self.layout)
                self.features.add("conditional-comparison")
            elif op == "cmp" and len(args) == 2:
                width = reg_width(args[0])
                flags = read_reg(regs, args[0]), operand(regs, args[1], width), width
                if (stop is None or isinstance(stop, LoopScope)) and width == 64:
                    block = exact_class_test(self, pos, flags, regs, frame, depth, stop=stop)
                    if block is not None:
                        return [*lines, *block]
            elif op in ("adds", "subs", "cmn", "negs") and (arithmetic := flag_arithmetic(op, args, regs)) is not None:
                val, flags = arithmetic
                if op != "cmn" and args[0] not in ("wzr", "xzr"):
                    regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("integer-condition-flags")
            elif op in ("ands", "bics"):
                if op == "ands":
                    val, zero, width, _ = scalar_tst(regs, args[1:])
                else:
                    val, _ = scalar_word_result("bic", args, regs)
                    width = val.width
                    zero = integer(0, width)
                val = self.local_if_long(val, lines)
                flags = val, zero, width, "tst"
                if args[0] not in ("wzr", "xzr"):
                    regs[reg_key(args[0])] = val
                self.features.add("logical-condition-flags")
            elif op == "tst":
                flags = scalar_tst(regs, args)
                self.features.add("bit-test")
            elif op == "fcmp" and len(args) == 2:
                a = read_reg(regs, args[0])
                b = Value(a.kind, "0.0" + ("f" if a.width == 32 else "d"), a.width) if args[1] in ("#0.0", "#0.00000000") else read_reg(regs, args[1])
                flags = a, b, a.width
            elif scalar_float(self, op, args, regs, lines):
                pass
            elif op in ("fadd", "fsub", "fmul", "fdiv") and len(args) == 3:
                dest, first, second = args
                a, b = read_reg(regs, first), read_reg(regs, second)
                if dest[0] not in "sd" or a.kind != b.kind or reg_width(dest) != a.width:
                    raise Gap("non-scalar floating arithmetic")
                # The helpers apply the A64 NaN rules, which x64 hosts do not share.
                operation = op.capitalize()
                self.fp_ops.add((a.kind, operation))
                self.locals += 1
                name = f"{self.local_prefix}{self.locals}"
                lines.append(f"var {name} = NativeFloat.{operation}({a.text}, {b.text});")
                regs[reg_key(dest)] = Value(a.kind, name, a.width)
                self.features.add("floating-arithmetic")
            elif op in ("cset", "csel", "fcsel", "csetm", "cinc", "cneg", "cinv", "csinc", "csneg", "csinv") and flags is None:
                raise Gap("unbound conditional select flags")
            elif op == "csel" and sealed_select(self, flags, args, regs, frame):
                pass  # The comparison flags survive CSEL.
            elif op in ("cset", "csel", "fcsel"):
                test = scalar_condition(flags, args[-1], self.layout)
                if op == "cset":
                    val = Value("bool", test, reg_width(args[0]))
                else:
                    if op == "csel" and "empty-shared-cleanup" in self.features:
                        from .unwind_regions import selector_taken

                        edge = selector_taken(regs, flags, "b." + args[-1], ())
                        if edge is not None:
                            source = args[1] if edge else args[2]
                            regs[reg_key(args[0])] = read_reg(regs, source)
                            self.features.add("constant-cleanup-exit")
                            pos += 1
                            continue
                    yes, no = read_reg(regs, args[1]), read_reg(regs, args[2])
                    bits = reg_width(args[0])
                    if op == "fcsel" and (yes.kind != no.kind or yes.width != bits or no.width != bits
                                         or yes.kind not in ("float", "double")):
                        raise Gap("floating select width mismatch")
                    if op == "csel" and bits == 64 and stop is None and yes.kind == no.kind == "method-spec":
                        from .metadata_tables import selected_method

                        return [*lines, *selected_method(self, pos, regs, flags, depth, frame, test, yes, no)]
                    if op == "csel" and (yes.defined_low or no.defined_low):
                        low = min(yes.defined_low or bits, no.defined_low or bits)
                        left, right = (unsigned(replace(v, defined_low=0), bits) for v in (yes, no))
                        val = Value("uint" if bits == 32 else "ulong", f"({test} ? {left} : {right})", bits,
                                    defined_low=low, boolean_bytes=yes.boolean_bytes & no.boolean_bytes)
                        if low >= 8 and all(v.kind == "bool" or scalar_is_one_bit(v) for v in (yes, no)):
                            val = replace(val, boolean_bytes=val.boolean_bytes | 1)
                    elif (op == "csel" and bits == 64
                          and (selected := conditional_reference(self, yes, no, test, frame, lines, pos, flags)) is not None):
                        val = selected
                    elif yes.kind == no.kind and not (yes.receiver or no.receiver):
                        if (yes.address is not None or no.address is not None or yes.kind == "link"
                                or not yes.text or not no.text or isinstance(yes.kind, ManagedAddress)
                                or (yes.defined_low or no.defined_low) and yes.kind not in (
                                    "byte", "sbyte", "short", "ushort", "char", "bool")
                                or yes.literal_slot is not None or no.literal_slot is not None):
                            raise Gap("unproven conditional value")
                        defined = min(yes.defined_low or bits, no.defined_low or bits)
                        val = Value(yes.kind, f"({test} ? {yes.text} : {no.text})", bits,
                                    defined_low=defined if defined < bits else 0)
                        if op == "csel" and yes.immediate is not None and no.immediate is not None:
                            val = replace(val, choice=(test, yes.immediate, no.immediate))
                    else:
                        val = Value("uint" if bits == 32 else "ulong", f"({test} ? {unsigned(yes,bits)} : {unsigned(no,bits)})", bits)
                    if op == "csel" and bits == 32 and not val.defined_low:
                        val = vector_bounds.with_bound(val, vector_bounds.merged_bound(yes, no, flags, args[-1]))
                    if op == "csel" and scalar_is_one_bit(yes) and scalar_is_one_bit(no):
                        val = replace(val, one_bit=True)
                regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("condition")
            elif op in ("csetm", "cinc", "cneg", "cinv", "csinc", "csneg", "csinv"):
                test = scalar_condition(flags, args[-1], self.layout)
                val = conditional_word(op, args, regs, test)
                regs[reg_key(args[0])] = self.local_if_long(val, lines)
                self.features.add("conditional-" + op)
            elif op == "b":
                pos = self.target(args[0], pos, stop)
                continue
            elif op in ("cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
                if op in ("tbnz", "cbnz", "cbz") and self.global_memory is not None:
                    guard = self.global_memory.guard(pos, args, regs, frame)
                    if guard is not None:
                        pos, frame.initialized = guard
                        flags = None
                        continue
                if op in ("cbz", "cbnz") and self.global_memory is not None:
                    from .runtime_class_init import class_guard

                    guard = class_guard(self, pos, args, regs, frame.initialized, lines, frame=frame,
                                        recent=ready_load, depth=depth, stop=stop)
                    if guard is not None:
                        pos, frame.initialized = guard
                        flags = None
                        continue
                if op in ("cbz", "cbnz") and args[0].startswith("x") and reg_key(args[0]) in regs:
                    # An explicit zero on one predecessor cannot reach the live receiver arm.
                    tested = regs[reg_key(args[0])]
                    if tested.kind == "managed-type" and tested.nonnull and tested.type_owner is not None:
                        pos = self.target(args[-1], pos, stop) if op == "cbnz" else pos + 1
                        continue
                    if (tested.kind in ("uint", "ulong") and tested.immediate == 0
                            and not tested.defined_low and not tested.high_unknown):
                        pos = self.target(args[-1], pos, stop) if op == "cbz" else pos + 1
                        continue
                if "empty-shared-cleanup" in self.features:
                    from .unwind_regions import selector_taken

                    edge = selector_taken(regs, flags, op, args)
                    if edge is not None:
                        pos = self.target(args[-1], pos, stop) if edge else pos + 1
                        self.features.add("constant-cleanup-exit")
                        continue
                refinement = scalar_refine_nonnull(self.layout, regs, flags, op, args)
                if refinement is not None and op in ("cbz", "cbnz"):
                    value, on_taken = refinement
                    if value.nonnull != value.known_null:
                        pos = self.target(args[-1], pos, stop) if value.nonnull == on_taken else pos + 1
                        continue
                test = scalar_branch_test(regs, flags, op, args, self.layout)
                to = self.target(args[-1], pos, stop)
                self.features.add("branch")
                taken_regs, taken_frame = regs.copy(), frame.copy()
                if op == "b.hi":
                    frame.switch_bound = upper_bound(flags)
                elif op == "b.ls":
                    taken_frame.switch_bound = upper_bound(flags)
                if not in_loop:
                    refine_unsigned_bound(op, flags, taken_regs, regs)
                    vector_bounds.refine(op, args, flags, taken_regs, regs)
                refine_array_bound(op, flags, taken_regs, regs)
                refine_constant_bound(op, args, flags, taken_regs, regs)
                if refinement is not None:
                    value, on_taken = refinement
                    scalar_mark_nonnull(taken_regs if on_taken else regs, taken_frame if on_taken else frame, value)
                    # On the opposite edge the full pointer, hence also its W view,
                    # is zero. Keep the typed reference for consumers of X.
                    null_regs = regs if on_taken else taken_regs
                    for key, current in null_regs.items():
                        if current is value:
                            null_regs[key] = replace(value, known_null=True)
                    self.features.add("nonnull-branch")
                if self.join_loops and stop is None:
                    joined = guarded_loop(self, pos, to, regs, taken_regs, flags, depth, frame, taken_frame, test)
                    if joined is not None:
                        block, regs = joined
                        lines.extend(block)
                        flags, pos = None, to
                        continue
                # Only refine independent paths. A shared loop tail has both predecessors.
                if op in ("cbz", "cbnz") and args[0].startswith("w"):
                    zero_arm = taken_regs if op == "cbz" else regs
                    key = reg_key(args[0])
                    current = zero_arm.get(key)
                    if current and current.width == 32 and current.kind in ("int", "uint"):
                        # W == 0 says nothing about the incoming X high half.
                        zero_arm[key] = replace(current, one_bit=True)
                if self.join_branches and (not in_loop or self.region_joins and scope is not None and scope.joins is None):
                    joined = join_branch(self, pos, to, regs, taken_regs, flags, depth, frame, taken_frame, test, stop)
                    if joined is not None:
                        block, pos, regs, flags = joined
                        lines.extend(block)
                        continue
                taken = self.path(to, taken_regs, flags, depth + 1, taken_frame, stop=scope)
                lines.extend([f"if ({test})", "{", *("    " + s for s in taken), "}"])
            elif op == "add" and add_delta(op, args, regs):
                pass
            elif op == "add" and (table := table_address(args, regs)) is not None:
                regs[reg_key(args[0])] = table
            elif op == "madd" and (element := multiplied_element(self, args, regs)) is not None:
                regs[reg_key(args[0])] = element
            elif op == "add" and (element := array_element_address(self, args, regs, pos)) is not None:
                regs[reg_key(args[0])] = element
            elif (not (op == "and" and args[0].startswith("x") and len(args) == 3 and args[2] == "#0xffffffff"
                       and getattr(regs.get(reg_key(args[1])), "length_of", None))
                  and (masked := masked_immediate(op, args, regs)) is not None):
                # A masked array length keeps its W identity below.

                regs[reg_key(args[0])] = self.local_if_long(masked, lines)
                self.features.add("arithmetic")
            elif op in ("add", "sub", "mul", "and", "orr", "eor", "lsl", "lsr", "asr") and (len(args) == 3 or op in ("add", "sub", "and", "orr", "eor") and len(args) == 4):
                dest, first, second = args[:3]
                width = reg_width(dest)
                a = read_reg(regs, first)
                if len(args) == 4 and op in ("add", "sub") and second.startswith("#"):
                    b = arithmetic_operand(regs, second, args[3], width)
                    self.features.add("shifted-immediate")
                elif len(args) == 4:
                    b = shifted_register(regs, second, args[3], width)
                    if b is None:
                        if op not in ("add", "sub"):
                            raise Gap("unsupported logical shift")
                        b = scalar_extension(regs, second, args[3], width)
                        self.features.add("register-extension")
                    else:
                        self.features.add("shifted-register")
                elif op in ("lsl", "lsr", "asr") and not second.startswith("#"):
                    b = shift_count(regs, second, width)
                else:
                    b = operand(regs, second, width)
                if op == "and" and b.immediate == 1 and a.kind == "bool":
                    val = replace(a, defined_low=0, high_unknown=False)
                elif (a.defined_low or b.defined_low) and op in ("add", "sub", "mul", "and", "orr", "eor"):
                    val = partial_word(op, a, b, width)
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
                if op == "and" and width == 64 and a.length_of and b.immediate == 0xffffffff:
                    # The masked X register is also exactly a zero-extended W
                    # write. A loop latch may reload the length through W.
                    val = Value("uint", f"(uint)({a.text})", 32, length_of=a.length_of)
                if (width == 64 and a.loop_delta and op in ("add", "sub")
                        and not a.defined_low and b.immediate is not None):
                    name, delta = a.loop_delta
                    step = b.immediate if op == "add" else -b.immediate
                    val = replace(val, loop_delta=(name, delta + step))
                if (op == "sub" and width == 64 and (a.ext32 or a.counter_max is not None) and not a.defined_low
                        and b.immediate in (1, 4, 8, 16, 32) and first != "xzr"):
                    val = replace(val, index_origin=(regs[reg_key(first)], b.immediate))
                if (op == "add" and width == 64 and a.counter_max is not None
                        and a.counter_max < 0xffffffff and b.immediate == 1):
                    val = replace(val, counter_max=a.counter_max + 1, ext32=True)
                # An index below an array length (< 2**31) plus a small constant
                # stays below 2**32, so the X register remains its low word.
                if (op == "add" and width == 64 and a.below and a.ext32 and b.immediate is not None
                        and 0 <= b.immediate < 1 << 31):
                    val = replace(val, ext32=True, at_most_length=a.below if b.immediate == 1 else None)
                if op in ("add", "sub") and width == 32 and b.immediate == 1 and not a.defined_low:
                    val = replace(val, word_delta=(unsigned(a, 32), 1 if op == "add" else -1))
                if op == "add" and width == 32 and a.below and b.immediate == 1:
                    val = replace(val, at_most_length=a.below)
                if tail := length_tail(op, args, regs, a, b, width):
                    val = replace(val, length_tail=tail)
                # OR below bit 31 changes neither the sign bit nor its extension.
                # The changed index still requires its own bounds check.
                if op == "orr" and width == 64 and a.ext32 and b.immediate is not None and b.immediate < 1 << 31:
                    val = replace(val, ext32=True)
                if not val.defined_low:
                    val = vector_bounds.with_bound(val, vector_bounds.arithmetic_bound(op, a, b, width))
                one_bit = (op == "and" and (scalar_is_one_bit(a) or scalar_is_one_bit(b))
                           or op == "lsr" and (b.immediate == width - 1 or scalar_is_one_bit(a)
                                               or a.kind == "byte" and b.immediate == 7)
                           or op in ("orr", "eor") and scalar_is_one_bit(a) and scalar_is_one_bit(b))
                regs[reg_key(dest)] = self.local_if_long(replace(val, one_bit=True) if one_bit else val, lines)
                self.features.add("arithmetic")
            elif op == "rev" and stop is None and pos + 1 < len(self.code) and (
                    reversed_half := reverse_halfword(args, self.code[pos + 1], regs)) is not None:
                dest, value = reversed_half
                regs.pop(reg_key(args[0]), None)  # Other bits of the intermediate are unknown.
                regs[reg_key(dest)] = value
                self.features.add("reversed-halfword")
                pos += 1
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
