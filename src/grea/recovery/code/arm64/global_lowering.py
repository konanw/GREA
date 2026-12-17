"""Lower the v29 lazy metadata prologue and its scalar consumers."""

from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
import json
import re

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .global_memory import USAGES, string_literal
from .layout import ClosedReference, Gap, ReferenceVector, WIDTH, method_name
from .lowering import Value, clobber_call_registers, integer, read_reg, reg_key, reg_width, storage_width
from .metadata_effects import MetadataEffects
from .player_eh import plt_name


ADDRESS = re.compile(r"(x\d+), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]")
COLD_STORE = re.compile(r"(w\d+), \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]")
FRAMEWORK_TYPES = {
    ("System", "Type"): "global::System.Type",
    ("System", "Array"): "global::System.Array",
    ("System", "String"): "string",
    ("System", "RuntimeTypeHandle"): "global::System.RuntimeTypeHandle",
    ("System", "RuntimeMethodHandle"): "global::System.RuntimeMethodHandle",
}


def number(text):
    return int(text.removeprefix("#"), 0)


class RuntimeMetadata:
    """Identify the v29 tagged resolver through its thunk and native dataflow."""

    def __init__(self, index):
        self.index = index
        self.elf = index.elf
        self.decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        self.entry = lru_cache(maxsize=None)(self.entry)
        self.resolver = lru_cache(maxsize=None)(self.resolver)
        self.effects = MetadataEffects(self)

    def body(self, address, maximum):
        offset, size = self.elf.extents.get(address, (0, 0))
        if not 0 < size <= maximum or size % 4 or address in self.elf.exception_tables:
            return []
        code = [(op, text) for _, _, op, text in self.decoder.disasm_lite(self.elf.data[offset:offset+size], address)]
        return code if len(code)*4 == size else []

    def entry(self, address):
        entry = address
        thunk = self.body(address, 8)
        if len(thunk) == 1 and thunk[0][0] == "b":
            address = number(thunk[0][1])
            thunk = self.body(address, 8)
        if len(thunk) != 2 or thunk[0] != ("mov", "w1, #1") or thunk[1][0] != "b":
            return frozenset()
        implementation = number(thunk[1][1])
        tags = self.resolver(implementation)
        if tags:
            offset, size = self.elf.extents[implementation]
            self.index.initializers[entry] = {
                "rva": entry, "wrapperRva": address, "implementationRva": implementation,
                "implementationSha256": sha256(self.elf.data[offset:offset+size]).hexdigest(),
                "usageTags": sorted(tags),
            }
        return tags

    def resolver(self, address):
        code = self.body(address, 1024)
        head = [("mov", "x19, x0"), ("ldaxr", "x0, [x19]"), ("stlxr", "w8, x0, [x19]")]
        pc = next((i for i in range(min(12, len(code))) if code[i:i+3] == head), None)
        if pc is None or len(code) < pc+18:
            return frozenset()
        prologue = [("sub", "sp, sp, #0x60"), ("stp", "x27, x26, [sp, #0x10]"),
                    ("stp", "x25, x24, [sp, #0x20]"), ("stp", "x23, x22, [sp, #0x30]"),
                    ("stp", "x21, x20, [sp, #0x40]"), ("stp", "x19, x30, [sp, #0x50]")]
        if code[:pc] != prologue:
            return frozenset()
        def pos(i):
            return address + i*4

        expected = [
            ("cbnz", f"w8, #{pos(pc+1):#x}"), ("dmb", "ish"),
            ("tbz", None), ("ubfx", "x8, x0, #0x1d, #3"), ("sub", "w8, w8, #1"),
            ("cmp", None), ("b.hi", None), ("adrp", None), ("add", None),
            ("adr", None), ("ldrb", "w11, [x9, x8]"), ("add", "x10, x10, x11, lsl #2"),
            ("ubfx", "w20, w0, #1, #0x1c"), ("br", "x10"),
        ]
        if any(op != actual or args is not None and args != text
               for (op, args), (actual, text) in zip(expected, code[pc+3:pc+17], strict=True)):
            return frozenset()
        clear = re.fullmatch(r"w0, #0, (#[0-9a-fx]+)", code[pc+5][1])
        limit = {"w8, #5": 6, "w8, #6": 7}.get(code[pc+8][1])
        table_page = re.fullmatch(r"x9, (#[0-9a-fx]+)", code[pc+10][1])
        table_low = re.fullmatch(r"x9, x9, (#[0-9a-fx]+)", code[pc+11][1])
        table_code = re.fullmatch(r"x10, (#[0-9a-fx]+)", code[pc+12][1])
        if not all((clear, limit, table_page, table_low, table_code)):
            return frozenset()
        done = (number(clear[1]) - address)//4
        if not pc+17 <= done < len(code) or code[done-1] != ("str", "x0, [x19]"):
            return frozenset()
        # The fast path returns the already published value. The epilogue
        # cannot run arbitrary native effects.
        end = next((i for i in range(done, len(code)) if code[i] == ("ret", "")), None)
        if end is None:
            return frozenset()
        epilogue = [("ldp", text) for _, text in reversed(prologue[1:])] + [("add", "sp, sp, #0x60")]
        if code[done:end] != epilogue:
            return frozenset()
        table = number(table_page[1]) + number(table_low[1])
        base = number(table_code[1])
        if (base - address) % 4 or any(self.elf.scalar_data(table+i, 1) is None for i in range(limit)):
            return frozenset()
        entries = [(base - address)//4 + self.elf.scalar_data(table+i, 1) for i in range(limit)]
        if any(not pc+17 <= entry < done-1 for entry in entries):
            return frozenset()
        # TypeHandle resolves through Il2CppMetadataRegistration.types.
        type_case = code[entries[1]:entries[1]+4]
        if ([op for op, _ in type_case] != ["adrp", "ldr", "ldr", "ldr"]
                or type_case[2:] != [("ldr", "x8, [x8, #0x38]"), ("ldr", "x0, [x8, w20, uxtw #3]")]):
            return frozenset()
        tags = set()
        for tag, entry in enumerate(entries, 1):
            limit_at = min([other for other in set(entries) | {done-1} if other > entry])
            case = code[entry:limit_at]
            # Recognize the initial operations of the known runtime ABI cases
            # and the shared publication edge (strings may publish via a cache).
            publish = ("cbnz", f"x0, #{pos(done-1):#x}") in case
            if (tag == 1 and publish and case[:2] == [("and", "w1, w1, #1"), ("mov", "w0, w20")]
                    and case[2][0] == "bl" and self.type_info_lookup(number(case[2][1]))):
                tags.add(tag)
            if tag == 2 and publish:
                tags.add(tag)
            if tag in (3, 6) and publish and case[0][0] == "bl":
                tags.add(tag)
            if tag == 4 and publish and ("ldr", "x8, [x0, #0x80]") in case:
                tags.add(tag)
            if tag == 5 and self.string_lookup(case):
                tags.add(tag)
            if tag == 7 and ("ldr", "x8, [x0, #0x80]") in case:
                tags.add(tag)
        return frozenset(tags) if {1, 2, 3, 5, 6} <= tags else frozenset()

    def type_info_lookup(self, address):
        code = self.body(address, 256)
        # The v29 TypeInfo helper reads the per-index class cache, constructs
        # from the registered Il2CppType on a miss and publishes to that cache.
        return all(pair in code for pair in [
            ("ldr", "x8, [x8, w0, sxtw #3]"),
            ("ldr", "x8, [x8, #0x38]"),
            ("ldr", "x0, [x8, x21, lsl #3]"),
            ("str", "x0, [x8, x21, lsl #3]"),
        ]) and sum(op == "bl" for op, _ in code) == 2

    def string_lookup(self, code):
        # The normalized v29 input supplies decoded literal bytes. Bind the
        # native case to the per-index string cache and its metadata heaps.
        if not all(pair in code for pair in [
            ("ldr", "x0, [x8, w20, uxtw #3]"), ("lsl", "x27, x20, #3"),
            ("ldrsw", "x8, [x24, #4]"), ("ldrsw", "x8, [x24, #0xc]"),
            ("ldrsw", "x9, [x26, x27]"), ("ldr", "w2, [x23]"),
        ]):
            return False
        calls = [number(text) for op, text in code if op == "bl"]
        try:
            return [plt_name(self.elf, self.decoder, call) for call in calls] == ["malloc", "memcpy"]
        except ValueError:
            return False


def framework_type(layout, kind):
    if isinstance(kind, int) and layout.assembly[kind] in ("mscorlib", "System.Private.CoreLib"):
        return FRAMEWORK_TYPES.get(layout.names[kind])
    return None


def get_type_from_handle(layout, callee):
    return (callee and callee["name"] == "GetTypeFromHandle" and callee["genericContainerIndex"] < 0
            and framework_type(layout, callee["declaringType"]) == "global::System.Type"
            and callee["flags"] & 0x17 == 0x16 and callee["parameterCount"] == 1
            and layout.kind(callee["returnTypeIndex"]) == callee["declaringType"]
            and framework_type(layout, next(iter(layout.parameters(callee)))[0]) == "global::System.RuntimeTypeHandle")


def string_expression(text):
    # JSON and C# agree on UTF-16 escapes, except that JSON does not escape DEL.
    return json.dumps(text, ensure_ascii=True).replace("\x7f", r"\u007f")


@dataclass(frozen=True)
class StringResolverInput:
    pc: int
    target: int
    slots: tuple[int, int]


class GlobalLowering:
    def __init__(self, lower, index):
        self.lower = lower
        self.layout = lower.layout
        self.index = index
        self.code = lower.code
        self.elf = index.elf
        self.runtime = index.runtime
        self.method_spec_guards = {}
        self.static_fields = set()
        self.eager = set()
        self.checking_startup = False
        self.literal_bits = {}

    def flag(self, address):
        return (not self.elf.unread_relocations and not any(start <= address < end for start, end in self.elf.relro)
                and self.elf.zero_byte(address))

    def guard(self, pos, args, regs, frame):
        # LDRB zero-extends the flag. CBNZ tests the complete byte, TBNZ bit 0.
        if not args[0].startswith("w") or not (len(args) == 2 or len(args) == 3 and args[1] == "#0"):
            return None
        flag = regs.get(reg_key(args[0]))
        branch = self.code[pos][1]
        allowed = {"cbz": ("metadata-inverted-retest",), "cbnz": ("metadata-flag", "metadata-retest"),
                   "tbnz": ("metadata-flag",)}
        if flag is None or flag.kind not in allowed.get(branch, ()):
            return None
        stop = self.lower.target(args[-1], pos)
        block = self.code[pos+1:stop]
        # A cold arm may branch across another predecessor of the hot join.
        jump = next((i for i, (_, op, text) in enumerate(block) if op == "b" and text == args[-1]), None)
        if jump is not None:
            block = block[:jump]
        storage = None
        if len(block) >= 4 and block[-2][1] == "strb" and block[-1][1] == "ldr":
            storage = ADDRESS.fullmatch(block[-1][2])
            if storage and int(storage[3] or "0", 0) == 0xb8:
                block = block[:-1]
        if len(block) < 3 or block[-1][1] != "strb" or not (store := COLD_STORE.fullmatch(block[-1][2])):
            raise Gap("unproven metadata initialization guard")
        from .player_blocks_support import scalar_simd_copy, scalar_stack_access

        cold = regs.copy()
        initialized = frame.initialized
        spill = None
        slots = set()
        for i, (_, op, text) in enumerate(block[:-1]):
            if op == "bl":
                pointer = cold.get("g0")
                slots.add(self.initialize(number(text), pointer))
                clobber_call_registers(cold)
                cold.pop("g30", None)
            elif (op in ("str", "stp") and re.fullmatch(
                    r"[sdq]\d+(?:, [sdq]\d+)?, \[sp(?:, #(?:0x[\da-f]+|\d+))?\]", text)
                  and i + 2 < len(block) and block[i+1][1] == "bl"
                  and block[i+2][1:] == ("ldr" if op == "str" else "ldp", text)):
                spill = frame.copy()
                scalar_stack_access(spill, op, text, cold)
                if not frame.slots.items() <= spill.slots.items():
                    raise Gap("metadata guard spill overlaps live storage")
            elif op in ("ldr", "ldp") and spill is not None:
                scalar_stack_access(spill, op, text, cold)
                spill = None
            elif (op == "ldr" and slots and (reload := re.fullmatch(
                    r"[sdqx]\d+, \[sp(?:, #(0x[\da-f]+|\d+))?\]", text))
                  and frame.sp + number(reload[1] or "0") < 0):
                # A spill made before the guard exists on both paths.
                scalar_stack_access(frame, op, text, cold)
            elif op == "mov" and scalar_simd_copy(cold, text):
                # clobber_call_registers preserves only the ABI low lanes.
                pass
            elif op == "fmov" and re.fullmatch(r"s\d+, wzr|d\d+, xzr", text):
                reg = text.split(", ")[0]
                zero = self.lower.bitcast(integer(0, reg_width(reg)), reg)
                cold[reg_key(reg)] = replace(zero, cleared_upper_lane=reg.startswith("s"))
            elif op in ("adrp", "adr") and (page := re.fullmatch(r"(x\d+), (#[0-9a-fx]+)", text)):
                cold[reg_key(page[1])] = Value("literal-address", "", 64, address=number(page[2]))
            elif op == "add" and (add := re.fullmatch(r"(x\d+), (x\d+), (#[0-9a-fx]+)", text)):
                base = read_reg(cold, add[2])
                if base.kind != "literal-address":
                    raise Gap("metadata initializer address cannot be rebased")
                cold[reg_key(add[1])] = Value("literal-address", "", 64, address=base.address + number(add[3]))
            elif op == "ldr" and (load := ADDRESS.fullmatch(text)):
                base = read_reg(cold, load[2])
                if base.kind != "literal-address":
                    raise Gap("metadata initializer load lacks a proven address")
                address = base.address + number(load[3] or "0")
                hot = regs.get(reg_key(load[1]))
                if address in initialized and slots and (any(slot[0] == address for slot in slots)
                                                         or hot and hot.literal_slot == address):
                    # A nested guard can also refresh a different published
                    # slot when the hot destination already names that slot.
                    cold[reg_key(load[1])] = self.slot_value(address)
                    continue
                slot = self.index.relocated_slot(address)
                # Use the hot path's representation so a GOT reload can
                # re-establish the exact same slot after the final call.
                cold[reg_key(load[1])] = Value("literal-address", "", 64, address=slot[0])
            elif op == "mov" and (move := re.fullmatch(r"([wx]\d+), ([wx]\d+)", text)):
                value = read_reg(cold, move[2])
                if (value.kind == "method-spec" and value.address is not None
                        and value.method_spec and self.index.direct_slot(value.address) == (
                            value.address, 6, value.method_spec[0]) and value.method_spec[1] == value.address):
                    # A GOT load before the guard denotes the slot address,
                    # unlike a dereferenced MethodInfo (address is None).
                    value = Value("literal-address", "", 64, address=value.address)
                # A callee-saved copy may preserve a scalar or managed argument.
                # Only initialize() can consume the value as a slot pointer.
                if (value.kind not in ("literal-address", "metadata-slot")
                        and (move[1] == "x0" or move[1][0] != move[2][0]
                             or not value.text or value.receiver or value.defined_low
                             or value.kind not in WIDTH and not self.layout.is_ref(value.kind))):
                    raise Gap("metadata guard move lacks a proven address")
                cold[reg_key(move[1])] = value
            elif op == "mov" and text == f"{store[1]}, #1":
                cold[reg_key(store[1])] = integer(1, 32)
            else:
                raise Gap("metadata guard has unsupported native effects")
        # The cold arm may rematerialize the flag page after the call.
        base = read_reg(cold, store[2])
        if base.kind != "literal-address" or base.address + number(store[3] or "0") != flag.address:
            raise Gap("metadata guard reads and writes distinct bytes")
        if not slots or read_reg(cold, store[1]).immediate != 1:
            raise Gap("unproven metadata initialization guard store")
        if flag.kind != "metadata-flag" and any(slot[0] not in initialized for slot in slots):
            raise Gap("unproven metadata initialization guard")
        if storage:
            klass = read_reg(cold, storage[2])
            dest = reg_key(storage[1])
            if (klass.kind != "metadata-class" or klass.literal_slot not in initialized
                    or not any(slot[0] == klass.literal_slot and slot[1] == 1 for slot in slots)):
                raise Gap("unproven metadata initialization guard")
            value = Value("static-storage", "", 64, address=klass.address, literal_slot=klass.literal_slot)
            if regs.get(dest) != value:
                raise Gap("unproven metadata initialization guard")
            cold[dest] = value
            self.lower.features.add("metadata-guard-static-reload")
        # Keep only equal register values at the cold/hot join. Neither path
        # may use a caller-saved value killed by an initializer.
        for key in tuple(regs):
            if key not in cold or cold[key] != regs.get(key):
                regs.pop(key, None)
        self.lower.features.add("metadata-init-guard")
        self.lower.metadata_guards.setdefault(flag.address, set()).update(slot[0] for slot in slots)
        for slot, tag, _ in slots:
            if tag == 6:
                self.method_spec_guards.setdefault(slot, set()).add(flag.address)
        return stop, initialized | {slot[0] for slot in slots}

    def initialize(self, target, pointer):
        if pointer is None or pointer.kind not in ("literal-address", "metadata-slot"):
            raise Gap("metadata initializer has no proven slot argument")
        slot = self.index.direct_slot(pointer.address)
        if target in self.lower.targets or slot[1] not in self.runtime.entry(target):
            raise Gap("metadata initialization helper is outside the proven v29 ABI")
        self.index.observed_slots.add(slot)
        return slot

    def slot_value(self, address):
        slot = self.index.direct_slot(address)
        _, tag, index = slot
        self.index.observed_slots.add(slot)
        self.lower.features.add("metadata-" + {1:"class", 2:"type-handle", 3:"method-handle",
                                               4:"field", 5:"string", 6:"method-spec", 7:"field-rva"}[tag])
        if tag == 5:
            bits = string_expression(string_literal(self.layout, index))
            return Value("string", bits, 64, literal_slot=address)
        if tag == 1:
            from .runtime_allocations import class_operand

            kind, owner = class_operand(self.layout, index)
            if owner == "string":
                from .runtime_string import empty_string_field

                field = empty_string_field(self.layout, index)
                return Value("framework-string-class", "", 64, address=field, literal_slot=address)
            if owner in WIDTH and owner != "object":
                from .runtime_boxing import initialization_kind, scalar_class
                from .runtime_allocations import declared_methods

                scalar = scalar_class(self.layout, index, identity_only=True)
                tid, _ = self.layout.descriptor(index)
                if any(m["name"] == ".cctor" for m in declared_methods(self.layout, tid)):
                    owner = initialization_kind(self.layout, index)
                    return Value("scalar-init-class", "", 64, address=owner, literal_slot=address)
                return Value("scalar-class", "", 64, address=scalar, literal_slot=address)
            if not isinstance(owner, (int, ReferenceVector, ClosedReference)) and owner != "object":
                raise Gap("metadata class has no concrete TypeDef storage")
            return Value(kind, "", 64, address=owner, literal_slot=address)
        if tag == 2:
            return Value("type-handle", "", 64, address=index, literal_slot=address)
        if tag == 3:
            return Value("method-handle", "", 64, address=index, literal_slot=address)
        if tag == 6:
            return Value("method-spec", "", 64, method_spec=(index, address), literal_slot=address)
        reason = {4: "field metadata", 7: "field RVA metadata"}[tag]
        raise Gap(reason + " has no proven scalar consumer")

    def memory(self, op, reg, base, offset, regs, lines, initialized):
        if base.kind == "scalar-class" and base.address == "nint" and offset == 0xb8:
            from .runtime_boxing import zero_storage

            if op != "ldr" or not reg.startswith("x"):
                raise Gap("unproven native integer class access")
            _, _, index = self.index.direct_slot(base.literal_slot)
            field = zero_storage(self.layout, index)
            regs[reg_key(reg)] = Value("native-zero-storage", "", 64, address=field, literal_slot=base.literal_slot)
            self.lower.features.add("framework-intptr-zero")
            return True
        if base.kind == "native-zero-storage":
            if op != "ldr" or not reg.startswith("x") or offset:
                raise Gap("unproven native integer zero access")
            regs[reg_key(reg)] = Value("nint", "global::System.IntPtr.Zero", 64)
            return True
        if base.kind in ("framework-string-class", "framework-string-statics"):
            klass = base.kind == "framework-string-class"
            if op != "ldr" or not reg.startswith("x") or offset != (0xB8 if klass else 0):
                raise Gap("unproven framework string class access")
            if klass:
                value = Value("framework-string-statics", "", 64, address=base.address, literal_slot=base.literal_slot)
            else:
                self.lower.features.add("framework-string-empty")
                value = Value("string", "global::System.String.Empty", 64, nonnull=True, literal_slot=base.literal_slot)
            regs[reg_key(reg)] = value
            return True
        if base.kind == "scalar-init-class" and not (op == "ldr" and reg.startswith("w") and offset == 0xe0):
            raise Gap("unproven scalar class identity or initialization")
        if base.kind in ("metadata-class", "scalar-init-class") and isinstance(base.address, (int, ClosedReference)):
            if op == "ldr" and reg.startswith("x") and offset == 0xb8:
                regs[reg_key(reg)] = Value("static-storage", "", 64, address=base.address,
                                           literal_slot=base.literal_slot)
                return True
            if isinstance(base.address, ClosedReference) and not (
                    op == "ldr" and reg.startswith("w") and offset == 0xe0
                    and getattr(self.lower.bindings, "open_closure", False)):
                raise Gap("metadata operand cannot be dereferenced as a raw address")
            if op == "ldr" and reg.startswith("w") and offset == 0xe0:
                from .runtime_class_init import ready_key

                # A flag cached before an initializer call is not a fresh check.
                kind = "metadata-class-recheck" if ready_key(base.address) in initialized else "metadata-class-ready"
                regs[reg_key(reg)] = Value(kind, "", 32, address=base.address,
                                           literal_slot=base.literal_slot)
                return True
            raise Gap("unproven native class member access")
        if base.kind == "static-storage":
            self.static_memory(op, reg, base, offset, regs, lines, initialized)
            return True
        if base.kind not in ("literal-address", "metadata-slot"):
            raise Gap("metadata operand cannot be dereferenced as a raw address")
        address = base.address + offset
        if op.startswith("st"):
            return False
        width = {"ldrb": 1, "ldrsb": 1, "ldrh": 2, "ldrsh": 2, "ldrsw": 4}.get(op, reg_width(reg)//8)
        if address in initialized and op in ("ldr", "ldur") and reg.startswith("x"):
            value = self.slot_value(address)
        elif op in ("ldr", "ldur") and reg.startswith("x") and (target := self.index.pointer(address)) is not None:
            # Keep the address symbolic, so no process pointer is emitted as a C# number.
            value = Value("literal-address", "", 64, address=target)
        elif op == "ldrb" and reg.startswith("w") and self.flag(address):
            value = Value("metadata-flag", "", 32, address=address)
        else:
            bits = self.elf.scalar_data(address, width)
            if bits is None:
                if base.kind == "metadata-slot" or address in self.index.elf.relocations:
                    raise Gap("global pointer is not proven to reference immutable scalar data")
                if op == "ldr" and reg.startswith("x"):
                    try:
                        _, tag, _ = self.index.direct_slot(address)
                    except Gap:
                        if any(backed <= address <= end - 8 for _, backed, end in self.elf.writable):
                            raise Gap("global load outside immutable scalar data (unproven BSS writers)") from None
                    else:
                        raise Gap(f"global load outside immutable scalar data (unpublished {USAGES[tag]} slot)")
                return False
            if op in ("ldrsb", "ldrsh", "ldrsw"):
                bits -= (1 << (width*8)) if bits >> (width*8-1) else 0
            value = integer(bits, reg_width(reg))
            if reg[0] in "sd":
                value = self.lower.bitcast(value, reg)
                self.literal_bits[value] = bits
            self.lower.features.add("read-only-literal")
        regs[reg_key(reg)] = value
        return True

    def startup_ready(self, owner):
        if (self.checking_startup or self.lower.bindings is None or not isinstance(owner, int)
                or not self.layout.bits[owner] & 8
                or owner not in self.index.eager_initializers):
            return False
        evidence = self.index.eager_initializers[owner].evidence
        if evidence.get("dependencyOnly"):
            return False
        self.eager.update(evidence.get("predecessors", ()))
        self.eager.add(owner)
        self.lower.features.update(("eager-class-initialization", "managed-class-initialization"))
        return True

    def checked_field(self, storage, offset, initialized, *, read):
        """Return the storage slot, its projected declaration and initializer ownership."""
        from .runtime_class_init import owns_initializer, ready_key

        owner = storage.address
        own = owns_initializer(self.lower, owner)
        if isinstance(owner, ClosedReference):
            from .closed_statics import closed_slot
            from .components import projected_type_definitions

            field, declaration, readonly = closed_slot(
                self.layout, owner, initialized=ready_key((owner, storage.literal_slot)) in initialized)
            if offset != field.offset or readonly and not read:
                raise Gap("unsupported registered static field storage")
            self.lower.types.update(projected_type_definitions(owner))
            self.lower.features.add("closed-generic-static")
            return field, declaration, own
        ready = own or ready_key(owner) in initialized or read and self.startup_ready(owner)
        field = self.index.static_field(owner, offset, own_initializer=own, read=read,
                                        initialization_proven=ready)
        return field, field, own

    def field_argument(self, storage, offset, initialized):
        from .lowering import ManagedAddress
        from .record_lanes import leaf_width

        if isinstance(storage.address, ClosedReference):
            raise Gap("unproven static field argument layout")
        field, _, own = self.checked_field(storage, offset, initialized, read=False)
        size = leaf_width(self.layout, field.kind)
        if not size or offset != field.offset or offset % size or field.kind in ("nint", "nuint"):
            raise Gap("unproven static field argument layout")
        self.record_static_field(storage, field, own)
        self.lower.features.add("static-field-byref")
        target = f"{self.layout.type_name(field.owner)}.@{field.name}"
        return Value(ManagedAddress(field.kind, "ref"), target, 64)

    def static_memory(self, op, reg, storage, offset, regs, lines, initialized):
        from .static_records import access_static_record, static_record

        owner = storage.address
        field, declaration, own_initializer = self.checked_field(storage, offset, initialized, read=op.startswith("ld"))
        if self.checking_startup and own_initializer == op.startswith("ld"):
            raise Gap("startup projection requires own writes and predecessor reads")
        target = f"{self.layout.type_name(owner)}.@{field.name}"
        record = static_record(self.layout, field)
        if reg.startswith("q") and not record:
            raise Gap("unproven vector memory transfer")
        if record:
            access_static_record(self.lower, field, record, target, offset, op, reg, regs, lines, own_initializer)
        else:
            self.scalar_memory(op, reg, storage, offset, regs, lines, field, target, own_initializer, initialized)
        self.record_static_field(storage, field, own_initializer, declaration)
        self.lower.features.add("static-field-write" if op.startswith("st") else "static-field-read")

    def record_static_field(self, storage, field, own_initializer, declaration=None):
        if own_initializer:
            self.lower.features.add("own-static-initializer-storage")
            self.lower.initializer_fields.add((storage.literal_slot, field.index, field.offset))
        else:
            self.static_fields.add((storage.literal_slot, field.index, field.offset))
        self.lower.fields.add(declaration or field)

    def scalar_memory(self, op, reg, storage, offset, regs, lines, field, target, own_initializer, initialized):
        width = storage_width(op, reg)
        primitive = self.layout.scalar(field.kind)
        if self.layout.is_ref(primitive):
            if op not in ("ldr", "str") or not reg.startswith("x"):
                raise Gap("static field access width or bank")
        elif width != WIDTH[primitive]:
            if width < WIDTH[primitive] and offset % WIDTH[primitive] == 0:
                from .scalar_storage import field_prefix

                if field_prefix(self.lower, op, reg, primitive, target, regs, lines, width):
                    self.lower.features.add("static-integer-prefix")
                    return
            if own_initializer and op.startswith("st") and width > WIDTH[primitive]:
                self.packed_initializer(reg, regs, storage, offset, width, lines)
                return
            if width > WIDTH[primitive] and isinstance(storage.address, int):
                from .packed_fields import packed_static

                packed_static(self, storage, offset, width, op, reg, regs, lines, initialized)
                return
            raise Gap("static field access width or bank")
        self.lower.access_storage(op, reg, field.kind, target, regs, lines)

    def packed_initializer(self, reg, regs, storage, offset, width, lines):
        """Split a constant store in the owning .cctor only at exact field boundaries."""
        from .player_blocks_support import scalar_field_bitcast

        # MOVI already carries its low 64 bits. read_reg converts it to
        # a floating expression, which would discard the raw immediate.
        value = regs.get(reg_key(reg))
        if value is None or value.kind != "simd-immediate":
            value = read_reg(regs, reg)
        bits = value.immediate if value.immediate is not None else self.literal_bits.get(value)
        if bits is None or value.defined_low and value.defined_low < width * 8:
            raise Gap("packed static initializer lacks constant bits")
        end = offset + width
        while offset < end:
            field = self.index.scalar_static_field(storage.address, offset, own_initializer=True)
            kind = self.layout.scalar(field.kind)
            size = WIDTH.get(kind)
            if self.layout.is_ref(kind) or not size or offset + size > end:
                raise Gap("packed static initializer crosses reference or partial field")
            lane = integer(bits & ((1 << (8 * size)) - 1), 32)
            if kind == "float":
                lane = scalar_field_bitcast(self.lower, lane, size, True)
            target = f"{self.layout.type_name(storage.address)}.@{field.name}"
            lines.append(f"{target} = {self.lower.convert(lane, field.kind)};")
            self.lower.fields.add(field)
            self.lower.initializer_fields.add((storage.literal_slot, field.index, offset))
            offset += size
            bits >>= 8 * size
        self.lower.features.update(("own-static-initializer-storage", "packed-static-initializer", "static-field-write"))

    def type_expression(self, index):
        kind = self.layout.kind(index)
        if isinstance(kind, int):
            # Use the emitted nominal type identity for types in this projection.
            self.lower.types.add(kind)
        return "typeof(" + (framework_type(self.layout, kind) or self.layout.type_name(kind)) + ")"

    def selected_string(self, pos, slots, test, lines):
        # An unresolved address is useful only as X0 immediately before
        # the resolver. Neither slot becomes unconditionally initialized.
        if pos + 1 >= len(self.code) or self.code[pos+1][1] != "bl":
            return None
        pc, _, text = self.code[pos+1]
        target = number(text)
        if target in self.lower.targets or 5 not in self.runtime.entry(target):
            return None
        if any(self.index.direct_slot(slot)[1] != 5 for slot in slots):
            raise Gap("unproven conditional string slots")
        left, right = (self.slot_value(slot).text for slot in slots)
        self.lower.locals += 1
        name = f"{self.lower.local_prefix}{self.lower.locals}"
        lines.append(f"var {name} = ({test} ? {left} : {right});")
        return Value(StringResolverInput(pc, target, slots), name, 64, literal_slot=-self.lower.locals)

    def call(self, target, regs, *, pc=None):
        first = regs.get("g0")
        if first is None:
            return False
        if isinstance(first.kind, StringResolverInput):
            choice = first.kind
            if (pc, target) != (choice.pc, choice.target):
                raise Gap("conditional string resolver call site changed")
            for slot in dict.fromkeys(choice.slots):
                self.lower.call_bindings.append(dict(pc=pc, target=target, runtime="resolveMetadata",
                                                     metadataSlot=slot))
            clobber_call_registers(regs)
            regs["g0"] = replace(first, kind="string")
            self.lower.features.add("conditional-string-resolver")
            return True
        if first.kind == "type-handle":
            callee = self.lower.targets.get(target)
            if get_type_from_handle(self.layout, callee):
                context = {}
                if regs.get("g1") != integer(0, 64):
                    receivers = self.lower.receivers
                    if ("g1" in regs or receivers is None
                            or not receivers.unused.unused_method_info(target, 1)):
                        raise Gap("unproven hidden context for GetTypeFromHandle")
                    context["unusedMethodInfo"] = True
                expression = self.type_expression(first.address)
                clobber_call_registers(regs)
                regs["g0"] = Value("managed-type", expression, 64, nonnull=True, type_owner=callee["declaringType"])
                self.lower.features.add("typeof")
                if pc is not None:
                    self.lower.call_bindings.append(dict(pc=pc, target=target, runtime="GetTypeFromHandle",
                                                         methodIndex=callee["index"], metadataSlot=first.literal_slot, **context))
                return True
            raise Gap("type handle has no proven scalar consumer")
        if first.kind == "literal-address" and target not in self.lower.targets and self.runtime.entry(target):
            slot = self.initialize(target, first)
            value = self.slot_value(slot[0])
            if pc is not None and slot[1] in (1, 3, 5):
                self.lower.call_bindings.append(dict(pc=pc, target=target, runtime="resolveMetadata",
                                                     metadataSlot=slot[0]))
                if value.kind in ("metadata-class", "method-handle"):
                    # This proves only the returned pointer, not a subsequent reload.
                    value = replace(value, direct_result_pc=pc)
            clobber_call_registers(regs)
            regs["g0"] = value
            return True
        return False

    def managed_return(self, value):
        result = framework_type(self.layout, self.lower.result)
        if value.kind == "managed-type" and result == "global::System.Type":
            return value.text
        if value.kind == "type-handle" and result == "global::System.RuntimeTypeHandle":
            return self.type_expression(value.address) + ".TypeHandle"
        if value.kind == "method-handle" and result == "global::System.RuntimeMethodHandle":
            method = self.layout.methods[value.address]
            owner = method["declaringType"]
            if (method["genericContainerIndex"] >= 0 or self.layout.types[owner]["genericContainerIndex"] >= 0
                    or method["name"] in (".ctor", ".cctor") or not self.layout.method_address(method)):
                raise Gap("method handle has no proven projected MethodDef")
            self.lower.dependencies.add(method["index"])
            self.lower.types.add(owner)
            name = method_name(method)
            return f'typeof({self.layout.type_name(owner)}).GetMethod("{name}").MethodHandle'
        return None
