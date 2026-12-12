"""Lower the v29 lazy metadata prologue and its scalar consumers."""

from functools import lru_cache
from hashlib import sha256
import json
import re

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .global_memory import string_literal
from .layout import Gap, ReferenceVector, WIDTH, method_name
from .lowering import Value, clobber_call_registers, integer, read_reg, reg_key, reg_width
from .player_eh import plt_name


ADDRESS = re.compile(r"(x\d+), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]")
COLD_STORE = re.compile(r"(w\d+), \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]")
FRAMEWORK_TYPES = {
    ("System", "Type"): "global::System.Type",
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


def string_expression(text):
    # JSON and C# agree on UTF-16 escapes, except that JSON does not escape DEL.
    return json.dumps(text, ensure_ascii=True).replace("\x7f", r"\u007f")


class GlobalLowering:
    def __init__(self, lower, index):
        self.lower = lower
        self.layout = lower.layout
        self.index = index
        self.code = lower.code
        self.elf = index.elf
        self.runtime = index.runtime
        self.method_spec_guards = {}

    def flag(self, address):
        return (not self.elf.unread_relocations and not any(start <= address < end for start, end in self.elf.relro)
                and self.elf.zero_byte(address))

    def guard(self, pos, args, regs, initialized):
        if len(args) != 3 or args[1] != "#0" or not args[0].startswith("w"):
            return None
        flag = regs.get(reg_key(args[0]))
        if flag is None or flag.kind != "metadata-flag":
            return None
        stop = self.lower.target(args[-1], pos)
        block = self.code[pos+1:stop]
        if len(block) < 3 or block[-1][1] != "strb" or not (store := COLD_STORE.fullmatch(block[-1][2])):
            raise Gap("unproven metadata initialization guard")
        base = read_reg(regs, store[2])
        if base.address is None or base.address + number(store[3] or "0") != flag.address:
            raise Gap("metadata guard reads and writes distinct bytes")
        cold = regs.copy()
        slots = set()
        changed = set()
        for _, op, text in block[:-1]:
            if op == "bl":
                pointer = cold.get("g0")
                slots.add(self.initialize(number(text), pointer))
                clobber_call_registers(cold)
                cold.pop("g30", None)
            elif op in ("adrp", "adr") and text.startswith("x0, #"):
                cold["g0"] = Value("literal-address", "", 64, address=number(text.split(", ")[-1]))
            elif op == "add" and re.fullmatch(r"x0, x0, #(?:0x[0-9a-f]+|\d+)", text):
                base = read_reg(cold, "x0")
                if base.address is None:
                    raise Gap("metadata initializer address cannot be rebased")
                cold["g0"] = Value("literal-address", "", 64, address=base.address+number(text.split(", ")[-1]))
            elif op == "ldr" and (load := ADDRESS.fullmatch(text)) and load[1] == "x0":
                base = read_reg(cold, load[2])
                if base.address is None:
                    raise Gap("metadata initializer load lacks a proven address")
                slot = self.index.relocated_slot(base.address + number(load[3] or "0"))
                cold["g0"] = Value("metadata-slot", "", 64, address=slot[0])
            elif op == "mov" and re.fullmatch(r"x0, x(?:19|2[0-8])", text):
                cold["g0"] = read_reg(cold, text.split(", ")[-1])
            elif op == "mov" and text == f"{store[1]}, #1":
                changed.add(reg_key(store[1]))
                cold[reg_key(store[1])] = integer(1, 32)
            else:
                raise Gap("metadata guard has unsupported native effects")
        if (not slots or read_reg(cold, store[1]).immediate != 1
                or read_reg(cold, store[2]) != regs[reg_key(store[2])]):
            raise Gap("unproven metadata initialization guard store")
        # Keep only equal register values at the cold/hot join. Neither path
        # may use a caller-saved value killed by an initializer.
        for key in set(regs) | changed:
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
            if not isinstance(owner, (int, ReferenceVector)) and owner != "object":
                raise Gap("metadata class has no concrete TypeDef storage")
            return Value(kind, "", 64, address=owner, literal_slot=address)
        if tag == 2:
            return Value("type-handle", "", 64, address=index)
        if tag == 3:
            return Value("method-handle", "", 64, address=index)
        if tag == 6:
            return Value("method-spec", "", 64, method_spec=(index, address))
        reason = {4: "field metadata", 7: "field RVA metadata"}[tag]
        raise Gap(reason + " has no proven scalar consumer")

    def memory(self, op, reg, base, offset, regs, lines, initialized):
        if base.kind == "metadata-class" and isinstance(base.address, int):
            if op == "ldr" and reg.startswith("x") and offset == 0xb8:
                regs[reg_key(reg)] = Value("static-storage", "", 64, address=base.address,
                                           literal_slot=base.literal_slot)
                return True
            if op == "ldr" and reg.startswith("w") and offset == 0xe0:
                regs[reg_key(reg)] = Value("metadata-class-ready", "", 32, address=base.address,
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
                return False
            if op in ("ldrsb", "ldrsh", "ldrsw"):
                bits -= (1 << (width*8)) if bits >> (width*8-1) else 0
            value = integer(bits, reg_width(reg))
            if reg[0] in "sd":
                value = self.lower.bitcast(value, reg)
            self.lower.features.add("read-only-literal")
        regs[reg_key(reg)] = value
        return True

    def static_memory(self, op, reg, storage, offset, regs, lines, initialized):
        from .runtime_class_init import owns_initializer, ready_key

        owner = storage.address
        own_initializer = owns_initializer(self.lower, owner)
        field = self.index.scalar_static_field(owner, offset,
                                               initialization_proven=own_initializer or ready_key(owner) in initialized)
        if own_initializer:
            self.lower.features.add("own-static-initializer-storage")
            self.lower.initializer_fields.add((storage.literal_slot, field.index, offset))
        kind = field.kind
        width = {"ldrb": 1, "ldrsb": 1, "strb": 1, "ldrh": 2, "ldrsh": 2,
                 "strh": 2, "ldrsw": 4}.get(op, reg_width(reg)//8)
        if width != WIDTH[kind] or (reg[0] in "sd") != (kind in ("float", "double")):
            raise Gap("static field access width or bank")
        self.lower.fields.add(field)
        target = f"{self.layout.type_name(owner)}.@{field.name}"
        if op.startswith("st"):
            self.lower.features.add("static-field-write")
            lines.append(f"{target} = {self.lower.convert(read_reg(regs, reg), kind)};")
            return
        self.lower.features.add("static-field-read")
        self.lower.locals += 1
        name = f"{self.lower.local_prefix}{self.lower.locals}"
        lines.append(f"var {name} = {target};")
        value = self.lower.unbox(kind, name)
        if kind in ("sbyte", "short") and op in ("ldrb", "ldrh"):
            cast = "byte" if width == 1 else "ushort"
            value = Value("uint", f"({cast})({name})", 32)
        if op in ("ldrsb", "ldrsh", "ldrsw"):
            cast = {1:"sbyte", 2:"short", 4:"int"}[width]
            result = "int" if reg.startswith("w") else "long"
            if kind == "bool":
                raise Gap("unsupported signed load of static Boolean")
            value = Value(result, f"({cast})({name})", reg_width(reg))
        regs[reg_key(reg)] = value

    def type_expression(self, index):
        kind = self.layout.kind(index)
        if isinstance(kind, int):
            # Use the emitted nominal type identity for types in this projection.
            self.lower.types.add(kind)
        return "typeof(" + (framework_type(self.layout, kind) or self.layout.type_name(kind)) + ")"

    def call(self, target, regs):
        first = regs.get("g0")
        if first is None:
            return False
        if first.kind == "type-handle":
            callee = self.lower.targets.get(target)
            if (callee and callee["name"] == "GetTypeFromHandle"
                    and framework_type(self.layout, callee["declaringType"]) == "global::System.Type"
                    and callee["flags"] & 0x17 == 0x16 and callee["parameterCount"] == 1
                    and self.layout.kind(callee["returnTypeIndex"]) == callee["declaringType"]
                    and framework_type(self.layout, next(iter(self.layout.parameters(callee)))[0]) == "global::System.RuntimeTypeHandle"):
                if regs.get("g1") != integer(0, 64):
                    raise Gap("unproven hidden context for GetTypeFromHandle")
                expression = self.type_expression(first.address)
                clobber_call_registers(regs)
                regs["g0"] = Value("managed-type", expression, 64)
                self.lower.features.add("typeof")
                return True
            raise Gap("type handle has no proven scalar consumer")
        if first.kind == "literal-address" and target not in self.lower.targets and self.runtime.entry(target):
            slot = self.initialize(target, first)
            value = self.slot_value(slot[0])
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
