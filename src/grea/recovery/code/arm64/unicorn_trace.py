"""Isolated Unicorn provider entry point. Depends only on the locked Unicorn wheel."""

from bisect import bisect_left
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
from runpy import run_path
import struct
import sys

import unicorn as uc
from unicorn import arm64_const as reg

PAGE = 4096
STACK = 64 * 1024
MAX_STACK_ARGUMENTS = 64
LIMIT = 200_000
X = [getattr(reg, f"UC_ARM64_REG_X{i}") for i in range(31)]
Q = [getattr(reg, f"UC_ARM64_REG_Q{i}") for i in range(32)]


class NativeHeap:
    """Model allocation at evidenced runtime entries; execute callers and constructors natively."""

    def __init__(self, trace, plan):
        self.trace, self.plan = trace, plan
        self.cpu = trace.cpu
        self.limit = trace.base + 0xA00000
        self.next = trace.base + 0x200000
        if not trace.heap_mapped:
            self.cpu.mem_map(self.next, self.limit - self.next, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
            trace.heap_mapped = True
        self.classes, self.instances, self.statics, self.strings = {}, {}, {}, {}
        self.writable = []
        self.calls = Counter()
        self.returns = []
        self.failed_initializers = {}
        self.last_object = None
        self.trampoline = trace.base + 0xA00000
        if not getattr(trace, "trampoline_mapped", False):
            self.cpu.mem_map(self.trampoline, PAGE, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
            trace.trampoline_mapped = True
        hooks = getattr(trace, "trampoline_hook", None)
        if hooks is not None:
            self.cpu.hook_del(hooks)
        trace.trampoline_hook = self.cpu.hook_add(uc.UC_HOOK_CODE, self.resume_allocation,
                                                  begin=self.trampoline, end=self.trampoline)
        for kind in sorted(plan["types"].keys() | plan["statics"].keys() | plan.get("vtables", {}).keys()):
            table = plan.get("vtables", {}).get(kind, {})
            size = max(0x140, max(map(int, table), default=0) + 16)
            if kind in plan.get("interfaceClasses", {}):
                size = max(size, PAGE)
            address = self.reserve(size)
            self.classes[kind] = address
            for offset, target in table.items():
                # Each heap vtable slot has its own opaque MethodInfo identity.
                context = address + int(offset) + 8
                self.cpu.mem_write(address + int(offset), struct.pack("<QQ", target, context))
        self.element_classes = {}
        for kind, spec in plan["types"].items():
            if "element" in spec or "scalarElement" in spec:
                element = spec.get("element", spec.get("scalarElement"))
                if element not in self.element_classes:
                    self.element_classes[element] = self.classes.get(element) or self.reserve(8)
                self.cpu.mem_write(self.classes[kind] + 0x40, struct.pack("<Q", self.element_classes[element]))
            else:
                self.cpu.mem_write(self.classes[kind] + 0x40, struct.pack("<Q", self.classes[kind]))
        # Distinct class identities even for ancestors without fixture objects.
        identities = self.classes.copy()
        for kind, spec in plan["types"].items():
            chain = spec.get("hierarchy")
            if not chain:
                continue
            if not 1 <= len(chain) <= 255 or chain[-1] != kind:
                raise ValueError("Invalid fixture class hierarchy")
            table = self.reserve(8 * len(chain))
            for i, ancestor in enumerate(chain):
                if ancestor not in identities:
                    identities[ancestor] = self.reserve(8)
                self.cpu.mem_write(table + 8 * i, struct.pack("<Q", identities[ancestor]))
            self.cpu.mem_write(self.classes[kind] + 0xC8, struct.pack("<Q", table))
            self.cpu.mem_write(self.classes[kind] + 0x12C, bytes([len(chain)]))
        for kind, spec in plan["statics"].items():
            address = self.reserve(spec["size"])
            self.cpu.mem_write(self.classes[kind] + 0xB8, address.to_bytes(8, "little"))
            self.statics[kind] = address
            self.allow_fields(address, spec)
        if plan["types"].get("nint", {}).get("zeroStorage"):
            self.cpu.mem_write(self.classes["nint"] + 0xB8, struct.pack("<Q", self.reserve(8)))
        if plan["types"].get("string", {}).get("emptyString"):
            # The core library owns this immutable singleton. Reuse the
            # fixture identity when an empty string was supplied explicitly.
            empty = next((trace.objects[name][0] for name, obj in trace.object_specs.items()
                          if obj.get("kind") == "string" and obj["utf16"] == ""), None)
            if empty is None:
                empty = self.reserve(22)
                self.strings[empty] = ""
            storage = self.reserve(8)
            self.cpu.mem_write(self.classes["string"] + 0xB8, struct.pack("<Q", storage))
            self.cpu.mem_write(storage, struct.pack("<Q", empty))
        for flag in plan["flags"]:
            trace.seed_elf_data(flag, b"\x01")
        self.type_objects = {}
        self.type_handles = {}
        self.field_handles = {}
        self.last_array = None
        singletons = {}
        for slot, spec in plan["slots"].items():
            if "emptyArray" in spec:
                # Warm MethodInfo -> RGCTX[0] -> EmptyArray<T> -> static Value.
                # All MethodSpecs for one T must see the same array identity.
                kind = spec["emptyArray"]
                if kind not in singletons:
                    klass = singletons[kind] = self.reserve(0x140)
                    storage, array = self.reserve(8), self.reserve(32)
                    self.cpu.mem_write(klass + 0x132, b"\x01")
                    self.cpu.mem_write(klass + 0xe0, struct.pack("<I", 1))
                    self.cpu.mem_write(klass + 0xb8, struct.pack("<Q", storage))
                    self.cpu.mem_write(storage, struct.pack("<Q", array))
                    self.cpu.mem_write(array, struct.pack("<Q", self.classes[kind]) + bytes(24))
                    self.instances[array] = kind, 0
                address = self.reserve(0x48)
                self.cpu.mem_write(address + 0x38, struct.pack("<QQ", address + 0x40, singletons[kind]))
            elif "type" in spec:
                address = self.classes[spec["type"]]
            elif "typeHandle" in spec:
                address = self.reserve(8)
                self.type_handles[address] = int(slot), spec["typeHandle"]
            elif "field" in spec:
                address = self.reserve(8)
                self.field_handles[address] = int(slot)
            elif "method" in spec:
                address = self.reserve(8)  # Unique opaque MethodInfo identity.
            else:
                text = bytes.fromhex(spec["string"])
                address = self.reserve(22 + len(text))
                self.cpu.mem_write(address + 16, struct.pack("<I", len(text) // 2) + text)
                self.strings[address] = spec["string"]
            trace.seed_elf_data(int(slot), address.to_bytes(8, "little"))
        for name, (address, _, _) in trace.objects.items():
            fixture = trace.object_specs[name]
            if fixture.get("kind") == "string":
                self.strings[address] = fixture["utf16"]
                continue
            if "payloadSize" in fixture:
                continue
            kind = fixture.get("heapType", fixture["type"])
            spec = plan["types"][kind]
            if spec["size"] > PAGE and spec["size"] > trace.object_spans.get(address, PAGE):
                raise ValueError("Receiver fixture exceeds its registered storage")
            self.cpu.mem_write(address, self.classes[kind].to_bytes(8, "little"))
            count = fixture.get("length")
            self.instances[address] = kind, count
            if count is not None:
                width = spec["width"]
                if (not spec.get("references") and "record" not in spec and fixture.get("scalarVector") != spec["element"]
                        or 32 + count * width > PAGE):
                    raise ValueError("Invalid typed vector fixture")
                self.writable.append((address + 32, address + 32 + count * width))
            elif "boxedScalar" in fixture:
                bits = int(fixture["bits"], 16)
                self.cpu.mem_write(address + 16, bits.to_bytes(spec["boxWidth"], "little"))
            else:
                self.allow_fields(address, spec)

        if plan["types"].get("string", {}).get("classTest"):
            for address in self.strings:
                self.cpu.mem_write(address, struct.pack("<Q", self.classes["string"]))

    def reserve(self, size):
        address = self.next
        self.next += (size + 15) & -16
        if self.next > self.limit:
            raise ValueError("Native heap fixture exceeded its memory limit")
        self.cpu.mem_write(address, bytes(self.next - address))
        return address

    def allow_fields(self, address, spec):
        for field in spec["fields"].values():
            start = address + field["offset"]
            self.writable.append((start, start + field["width"]))

    def enter_initializer(self, address):
        for index in range(0, 19):
            self.cpu.reg_write(X[index], 0 if index == 0 else 0xA5A5A5A5A5A5A5A5)
        self.cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
        self.cpu.reg_write(reg.UC_ARM64_REG_PC, address)

    def resume_allocation(self, cpu, address, size, context):
        result, link = self.returns.pop()
        cpu.reg_write(X[0], result)
        cpu.reg_write(reg.UC_ARM64_REG_PC, link)

    def initialize_once(self, key, klass):
        if klass in self.failed_initializers:
            self.trace.exception = self.failed_initializers[klass]
            self.cpu.emu_stop()
            return False
        if not self.trace.boundary.runtime_event(key):
            self.failed_initializers[klass] = self.trace.exception
            return False
        self.cpu.mem_write(klass + 0xE0, struct.pack("<I", 1))
        return True

    def call(self, address):
        helper = self.plan["helpers"].get(str(address))
        if helper is None:
            return
        klass = self.cpu.reg_read(X[0])
        if helper["role"] in ("arrayStoreCheck", "arrayStoreMismatch"):
            pc = self.cpu.reg_read(X[30]) - 4
            site = helper["sites"].get(str(pc))
            if site is None:
                raise ValueError("Unregistered native array check site")
            if helper["role"] == "arrayStoreMismatch":
                self.calls[helper["role"]] += 1
                self.trace.raise_exception("ArrayTypeMismatchException")
                return
            actual = "string" if klass in self.strings else self.instances.get(klass, (None,))[0]
            expected = next((k for k, v in self.element_classes.items() if v == self.cpu.reg_read(X[1])), None)
            if actual is None or expected is None:
                raise ValueError("Unknown array element class or stored reference")
            if site != expected:
                bases = self.plan["types"][expected + "[]"].get("elementBases", ())
                if site not in bases:
                    raise ValueError("Array store needs a registered runtime subtype")
                if actual == site:
                    # An exact base instance cannot enter a proper subtype vector.
                    self.return_value(helper, 0)
                    return
            if expected not in ("object", actual) and expected not in self.plan["types"].get(actual, {}).get("storeBases", ()):
                raise ValueError("Unexpected native array value class")
            self.return_value(helper, klass)
            return
        if helper["role"] == "unbox":
            kind = helper["sites"].get(str(self.cpu.reg_read(X[30])))
            if isinstance(kind, dict):
                actual, count = self.instances.get(klass, (None, None))
                spec = self.plan["types"].get(actual, {})
                scalar = kind["scalar"]
                if (actual is None or int.from_bytes(self.cpu.mem_read(klass, 8), "little") != self.classes[actual]
                        or (spec.get("element") if count is not None else spec.get("scalarElement")) != scalar):
                    raise ValueError("Unexpected scalar unbox receiver")
                if count is not None:
                    if any(self.cpu.mem_read(klass + 16, 8)):
                        raise ValueError("Expected a vector with null bounds")
                    boundary = self.trace.boundary
                    key = kind["boundary"]
                    boundary.events.append(dict(callee=key, args=[boundary.reference(klass)]))
                    boundary.calls[key] += 1
                    if boundary.calls[key] > len(boundary.outcomes[key]):
                        raise ValueError(f"Too many calls at {key} for its planned outcomes")
                self.return_value(helper, klass + 16)
                return
            if (kind is None or self.instances.get(klass) != (kind, None)
                    or int.from_bytes(self.cpu.mem_read(klass, 8), "little") != self.classes[kind]):
                raise ValueError("Unexpected boxed receiver at native unbox site")
            self.return_value(helper, klass + 16)
            return
        if helper["role"] == "InitializeArray":
            pc = self.cpu.reg_read(X[30]) - 4
            site = helper["sites"].get(str(pc))
            if (not site or self.last_array != (site["allocationPc"], klass)
                    or self.instances.get(klass) != (site["kind"], site["length"])
                    or self.field_handles.get(self.cpu.reg_read(X[1])) != site["slot"]
                    or self.cpu.reg_read(X[2]) != 0):
                raise ValueError("Native vector, FieldInfo or hidden context differs from initializer")
            data = bytes.fromhex(site["data"])
            if len(data) != self.plan["types"][site["kind"]]["width"] * site["length"]:
                raise ValueError("Native vector size differs from field data")
            self.cpu.mem_write(klass + 32, data)
            self.last_array = None
            self.return_value(helper, 0)
            return
        if helper["role"] == "GetTypeFromHandle":
            slot, name = self.type_handles.get(klass, (None, None))
            if slot not in helper["slots"] or (not helper.get("unusedMethodInfo") and self.cpu.reg_read(X[1]) != 0):
                raise ValueError("Unexpected native type handle or MethodInfo")
            if name not in self.type_objects:
                self.type_objects[name] = self.reserve(16)
                if "System.Type" in self.classes:
                    self.cpu.mem_write(self.type_objects[name], struct.pack("<Q", self.classes["System.Type"]))
            self.return_value(helper, self.type_objects[name])
            return
        if helper["role"] == "resolveMetadata":
            if str(klass) not in helper["slots"]:
                raise ValueError("Direct metadata resolver consumed an undeclared slot")
            result = int.from_bytes(self.cpu.mem_read(klass, 8), "little")
            self.return_value(helper, result)
            return
        kind = next((kind for kind in helper["types"] if self.classes[kind] == klass), None)
        if kind is None:
            raise ValueError(f"Unregistered native allocation class at {address:#x}")
        initializer = helper.get("initializers", {}).get(kind)
        ready = int.from_bytes(self.cpu.mem_read(klass + 0xE0, 4), "little")
        init = helper.get("classInit", {}).get(kind)
        if helper["role"] == "classInit":
            if init is None:
                self.cpu.mem_write(klass + 0xE0, struct.pack("<I", 1))
            elif not ready and not self.initialize_once(init, klass):
                self.calls[helper["role"]] += 1
                return
            if initializer is not None and not ready:
                # Runtime::ClassInit marks the class, then runs its .cctor.
                # The .cctor returns straight to the guarded caller.
                self.enter_initializer(initializer)
                self.calls[helper["role"]] += 1
                return
            result = 0
        else:
            spec = self.plan["types"][kind]
            size, count = spec["size"], None
            if helper["role"] == "arrayNew":
                count = self.cpu.reg_read(X[1]) & 0xFFFFFFFF
                site = str(self.cpu.reg_read(X[30]))
                if count >> 31 and kind in helper.get("overflowSites", {}).get(site, {}):
                    self.calls["arrayNewOverflow"] += 1
                    self.trace.raise_exception("OverflowException")
                    return
                maximum = helper.get("lengthBounds", {}).get(site, {}).get(kind)
                fixed = helper.get("lengths", {}).get(site, {}).get(kind, [])
                if maximum is None and not fixed:
                    fixed = helper["types"][kind]  # Tail calls have no local return PC.
                if count not in fixed and (maximum is None or count > maximum):
                    raise ValueError("Unexpected native array allocation length")
                size += count * spec["width"]
            result = self.reserve(size)
            self.cpu.mem_write(result, klass.to_bytes(8, "little"))
            if helper["role"] == "box":
                pointer = self.cpu.reg_read(X[1])
                offsets = helper["spills"].get(str(self.cpu.reg_read(X[30])), {}).get(kind, ())
                sp = self.cpu.reg_read(reg.UC_ARM64_REG_SP)
                if (pointer - sp not in offsets or sp < self.trace.stack
                        or pointer + spec["boxWidth"] > self.trace.stack + STACK):
                    raise ValueError("Box payload differs from its private spill")
                self.cpu.mem_write(result + 16, bytes(self.cpu.mem_read(pointer, spec["boxWidth"])))
            elif count is None:
                self.allow_fields(result, spec)
            else:
                self.cpu.mem_write(result + 0x18, struct.pack("<Q", count))
                if spec.get("scalarWrites") or spec.get("references"):
                    # Only the exact element span is writable. The snapshot
                    # compares these bytes, excluding alignment padding.
                    self.writable.append((result + 32, result + size))
                elif spec["element"] in ("byte", "bool") and spec["width"] == 1 and spec["size"] == 32:
                    # Both heap snapshots compare every payload byte. Keep the
                    # header and allocation rounding outside the writable range.
                    self.writable.append((result + 32, result + 32 + count))
            self.instances[result] = kind, count
            if helper["role"] == "arrayNew":
                self.last_array = self.cpu.reg_read(X[30]) - 4, result
            if helper["role"] == "objectNew":
                self.last_object = self.cpu.reg_read(X[30]) - 4, result
            concrete = kind in helper.get("concreteClassInit", {})
            if init is not None and not (concrete and ready):
                # Object::New ends with Runtime::ClassInit for this class.
                success = self.initialize_once(init, klass) if concrete else self.trace.boundary.runtime_event(init)
                if not success:
                    self.calls[helper["role"]] += 1
                    return
            if initializer is not None and not ready:
                # Object::New runs Runtime::ClassInit after allocating; the
                # trampoline hands the object back once the .cctor returns.
                self.cpu.mem_write(klass + 0xE0, struct.pack("<I", 1))
                self.returns.append((result, self.cpu.reg_read(X[30])))
                self.cpu.reg_write(X[30], self.trampoline)
                self.enter_initializer(initializer)
                self.calls[helper["role"]] += 1
                return
        self.return_value(helper, result)

    def return_value(self, helper, result):
        for index in range(1, 19):
            self.cpu.reg_write(X[index], 0xA5A5A5A5A5A5A5A5)
        for index in (*range(8), *range(16, 32)):
            self.cpu.reg_write(Q[index], 0xA5A5A5A5A5A5A5A5)
        self.cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
        self.calls[helper["role"]] += 1
        self.cpu.reg_write(X[0], result)
        self.cpu.reg_write(reg.UC_ARM64_REG_PC, self.cpu.reg_read(X[30]))

    def box_bits(self, address, kind):
        data = self.cpu.mem_read(address + 16, self.plan["types"][kind]["boxWidth"])
        return format(int.from_bytes(data, "little"), "x")

    def snapshot(self, result, reference_result, record=None, byref=()):
        seen = {}

        def reference(address):
            if not address:
                return None
            if address in self.strings:
                if address in self.trace.object_names:
                    return {"string": self.trace.string(address), "object": self.trace.object_names[address]}
                return {"string": self.strings[address]}
            if address in seen:
                return {"ref": seen[address]}
            if address not in self.instances:
                raise ValueError("Native trace returned an unknown heap reference")
            if len(seen) >= 4096:
                raise ValueError("Native heap graph exceeds the fixture limit")
            kind, count = self.instances[address]
            spec = self.plan["types"][kind]
            identity = len(seen)
            seen[address] = identity
            if count is not None:
                header = int.from_bytes(self.cpu.mem_read(address + 0x18, 8), "little")
                if header != count:
                    raise ValueError("Native array length changed")
                raw = self.cpu.mem_read(address + 32, count * spec["width"])
                if spec.get("references"):
                    items = [reference(pointer) for pointer, in struct.iter_unpack("<Q", raw)]
                    return dict(id=identity, type=kind, length=count, items=items)
                if len(raw) > 32768 and spec["element"] == "byte":
                    # Lossless: the exact length and all bytes through the final
                    # nonzero element define the complete zero-padded tail.
                    return dict(id=identity, type=kind, length=count, prefix=raw.rstrip(b"\0").hex())
                return dict(id=identity, type=kind, length=count, data=bytes(raw).hex())
            if "boxWidth" in spec:
                return dict(id=identity, type=kind, payload=self.box_bits(address, kind))
            return dict(id=identity, type=kind, fields=fields(address, spec))

        def fields(address, spec):
            values = {}
            for index, field in sorted(spec["fields"].items()):
                raw = self.cpu.mem_read(address + field["offset"], field["width"])
                if "record" in field:
                    values[index] = self.trace.record_values(field["record"], raw, reference)
                    continue
                bits = int.from_bytes(raw, "little")
                values[index] = reference(bits) if field["kind"] == "reference" else f"{bits:x}"
            return values

        if record and result is not None:
            result = self.trace.record_values(record, result, reference)
        elif reference_result:
            result = reference(result)
        objects = {}
        for name, (address, members, _) in self.trace.objects.items():
            if "payloadSize" not in self.trace.object_specs[name]:
                objects[name] = reference(address)
                continue
            values = {}
            for key, member in sorted(members.items()):
                kind = member["kind"]
                ref = kind.startswith("ref:")
                width = 8 if ref else self.trace.plan["widths"][kind]
                bits = int.from_bytes(self.cpu.mem_read(address + member["offset"], width), "little")
                values[key] = reference(bits) if ref else f"{bits:x}"
            objects[name] = dict(payload=values)
        statics = {kind: fields(address, self.plan["statics"][kind]) for kind, address in self.statics.items()}
        row = dict(result=result, objects=objects, statics=statics)
        if byref:
            row["byref"] = self.trace.writebacks(byref, reference)
        return row


class NativeTrace:
    def __init__(self, image, plan):
        self.cpu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        self.image = image
        self.plan = plan
        self.segments = plan["segments"]
        self.relocations = {address: value for address, value in plan["relocations"]}
        self.dynamic = sorted(address for address, value in self.relocations.items() if value is None)
        self.relocation_addresses = sorted(self.relocations)
        self.pages = set()
        # BSS guard flags can be beyond the last file-backed byte.
        upper = max(plan.get("imageEnd", 0), *(end for _, end, _, _ in self.segments))
        self.base = (upper + 0x10000) & -0x10000
        self.stack = self.base + 0x100000
        self.stop = self.stack + STACK + PAGE
        # The trampoline occupies the first page after the bounded heap.
        self.method_pages = self.base + 0xA00000 + PAGE
        # Above all 256 MethodInfo pages, keep one guard page between
        # independent large receivers. Map only their registered spans.
        self.large_objects = self.base + 0xC00000
        self.object_spans = {}
        if self.large_objects + 32 * 9 * PAGE >= 1 << 48:
            raise ValueError("No isolated address range for the test stack and objects")
        self.cpu.mem_map(self.stack, STACK, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        # Execute the original Android stack protector, including its compare.
        self.tls = self.stack + STACK + 3 * PAGE
        self.cpu.mem_map(self.tls, PAGE, uc.UC_PROT_READ)
        self.cpu.mem_write(self.tls + 0x28, bytes.fromhex("00ac6152e73bcf19"))
        self.cpu.reg_write(reg.UC_ARM64_REG_TPIDR_EL0, self.tls)
        self.cpu.hook_add(uc.UC_HOOK_MEM_READ_UNMAPPED | uc.UC_HOOK_MEM_FETCH_UNMAPPED, self._map_page)
        self.cpu.hook_add(uc.UC_HOOK_MEM_READ, self._checked_read)
        self.cpu.hook_add(uc.UC_HOOK_MEM_WRITE, self._checked_write)
        self.cpu.hook_add(uc.UC_HOOK_INTR, self._interrupt)
        self.stack_zero = bytes(STACK)
        self.calls = 0
        self.objects = {}
        self.mapped_objects = 0
        self.metadata_original = []
        self.cached_strings = {}
        self.heap = None
        self.heap_mapped = False
        self.heap_hooks = {}
        self.heap_calls = Counter()
        self.heap_methods = {}
        self.fixture_classes = set()
        self.record_pages = set()
        self.record_spans = {}
        self.record_result = None
        self.exception = None
        self.handlers = None
        if plan.get("handlers"):
            handlers = run_path(str(Path(__file__).with_name("native_handlers.py")))["NativeHandlers"]
            self.handlers = handlers(self, plan["handlers"])
        self.boundary = None
        if "boundary" in plan:
            boundary = run_path(str(Path(__file__).with_name("native_boundary.py")))["NativeBoundaries"]
            self.boundary = boundary(self, plan["boundary"])
        for address, role in plan.get("throws", {}).items():
            self.cpu.hook_add(uc.UC_HOOK_CODE, self._throw, role, begin=int(address), end=int(address))

        for address, calls in plan.get("recordCopies", {}).items():
            self.cpu.hook_add(uc.UC_HOOK_CODE, self._record_copy, calls, begin=int(address), end=int(address))

    def _record_copy(self, cpu, address, size, calls):
        lr = cpu.reg_read(X[30])
        site = calls.get(str(lr))
        dst, src, count = (cpu.reg_read(r) for r in X[:3])
        if not site or count not in site["counts"]:
            raise ValueError("Unexpected libc copy site or size")
        symbol = site["symbol"]
        sp = cpu.reg_read(reg.UC_ARM64_REG_SP)
        if site["private"] and not self.stack <= sp <= dst <= self.entry_sp - count:
            raise ValueError("Expected a private copy destination")
        self._checked_write(cpu, None, dst, count, 0, None)
        if symbol == "memset":
            if src & 255:
                raise ValueError("Expected a zero fill")
            data = bytes(count)
        else:
            if symbol == "memcpy" and abs(dst - src) < count:
                raise ValueError("Overlapping memcpy ranges")
            self._checked_read(cpu, None, src, count, 0, None)
            data = bytes(cpu.mem_read(src, count))
        cpu.mem_write(dst, data)
        for r in (*X[1:19], *Q[:8], *Q[16:]):
            cpu.reg_write(r, 0xA5A5A5A5A5A5A5A5)
        cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
        cpu.reg_write(reg.UC_ARM64_REG_PC, lr)

    def _throw(self, cpu, address, size, role):
        self.raise_exception(role)

    def raise_exception(self, role):
        if self.handlers and self.handlers.land(role):
            return
        self.exception = role
        self.cpu.emu_stop()

    def _interrupt(self, cpu, number, context):
        raise ValueError(f"Unsupported native interrupt {number}")

    def _checked_read(self, cpu, access, address, size, value, context):
        if address == self.tls + 0x28 and size == 8:
            return
        if self.stack <= address and address + size <= self.stack + STACK:
            return
        for name, (base, _, _) in self.objects.items():
            span = self.object_specs[name].get("payloadSize", self.object_spans.get(base, PAGE))
            if base <= address and address + size <= base + span:
                return
        if any(at <= address and address + size <= at + 22 + length for at, length in self.cached_strings.items()):
            return
        if any(at <= address and address + size <= at + len(original) for at, original in self.metadata_original):
            return
        if self.heap is not None and self.base + 0x200000 <= address and address + size <= self.heap.next:
            return
        class_page = address & -PAGE
        if class_page in self.fixture_classes and address + size <= class_page + PAGE:
            return
        if class_page in self.record_spans and address + size <= class_page + self.record_spans[class_page]:
            return
        if not any(start <= address and address + size <= end for start, end, _, _ in self.segments):
            raise ValueError(f"Read outside file-backed ELF or test memory at {address:#x}")
        i = bisect_left(self.dynamic, address - 7)
        if i < len(self.dynamic) and self.dynamic[i] < address + size:
            raise ValueError(f"Read of an unresolved ELF relocation at {self.dynamic[i]:#x}")

    def _checked_write(self, cpu, access, address, size, value, context):
        if self.stack <= address and address + size <= self.stack + STACK:
            return
        if self.heap is not None and all(any(start <= byte < end for start, end in self.heap.writable)
                                         for byte in range(address, address + size)):
            return
        if self.record_result is not None:
            result, width = self.record_result
            if result <= address and address + size <= result + width:
                return
        # The native callee owns its AAPCS64 indirect argument copies.
        page = address & -PAGE
        if page in self.record_spans and address + size <= page + self.record_spans[page]:
            return
        for name, (base, _, writable) in self.objects.items():
            if base <= address < base + PAGE:
                if all(offset in writable for offset in range(address - base, address - base + size)):
                    return
                raise ValueError(f"Native method wrote undeclared object bytes in {name}")
        raise ValueError(f"Native method wrote outside test stack and objects at {address:#x}")

    def _map_page(self, cpu, access, address, size, value, context):
        page = address & -PAGE
        if not page or page in self.pages:
            return False
        if not any(start <= address < end for start, end, _, _ in self.segments):
            return False
        content = bytearray(PAGE)
        perms = 0
        for start, end, offset, flags in self.segments:
            left, right = max(start, page), min(end, page + PAGE)
            if left >= right:
                continue
            content[left - page:right - page] = self.image[offset + left - start:offset + right - start]
            if flags & 4:
                perms |= uc.UC_PROT_READ
            if flags & 1:
                perms |= uc.UC_PROT_EXEC
        first = bisect_left(self.relocation_addresses, page)
        last = bisect_left(self.relocation_addresses, page + PAGE)
        for at in self.relocation_addresses[first:last]:
            resolved = self.relocations[at]
            if resolved is not None:
                if not 0 <= resolved < 1 << 64 or at + 8 > page + PAGE:
                    raise ValueError(f"Unsupported ELF relative relocation at {at:#x}")
                struct.pack_into("<Q", content, at - page, resolved)
        cpu.mem_map(page, PAGE, perms)
        cpu.mem_write(page, bytes(content))
        self.pages.add(page)
        return True

    def seed_cached_metadata(self, fixture, methods):
        for address, original in reversed(self.metadata_original):
            self.cpu.mem_write(address, original)
        self.metadata_original.clear()
        self.cached_strings.clear()
        flags = set(fixture["flags"] if fixture else ()) | set(methods["flags"] if methods else ())
        for address in sorted(flags):
            self.seed_elf_data(address, b"\x01")
        for index, (slot, data) in enumerate(fixture["strings"].items() if fixture else ()):
            address = self.base + 0x80000 + index * PAGE
            if address not in self.pages:
                self.cpu.mem_map(address, PAGE, uc.UC_PROT_READ)
                self.pages.add(address)
            raw = bytes.fromhex(data)
            self.cpu.mem_write(address, bytes(16) + struct.pack("<I", len(raw) // 2) + raw + b"\x00\x00")
            self.cached_strings[address] = len(raw)
            self.seed_elf_data(int(slot), struct.pack("<Q", address))
        if methods:
            if len(methods["slots"]) > 256:
                raise ValueError("Too many MethodInfo pages")
            for index, slot in enumerate(methods["slots"]):
                # Ordinary MethodInfo pointers stay unmapped. Only proven
                # RGCTX chains get a read-only fixture page per source slot.
                address = self.method_pages + index * PAGE
                self.seed_elf_data(slot, struct.pack("<Q", address))
                table = methods.get("contexts", {}).get(str(slot))
                if table:
                    data = bytearray(PAGE)
                    struct.pack_into("<Q", data, 0x20, address + 0x100)
                    struct.pack_into("<Q", data, 0x1c0, address + 0x400)
                    for position, target in table.items():
                        offset = 0x800 + int(position) * 16
                        struct.pack_into("<Q", data, 0x400 + int(position) * 8, address + offset)
                        struct.pack_into("<Q", data, offset + 8, target)
                    self.cpu.mem_map(address, PAGE, uc.UC_PROT_READ)
                    self.cpu.mem_write(address, bytes(data))
                    self.fixture_classes.add(address)

    def seed_elf_data(self, address, value):
        page = address & -PAGE
        if page not in self.pages:
            mapped = next((max(page, start) for start, end, _, _ in self.segments
                           if start < page + PAGE and page < end), None)
            if mapped is None:
                self.cpu.mem_map(page, PAGE, uc.UC_PROT_READ)
                self.pages.add(page)
            else:
                self._map_page(self.cpu, None, mapped, len(value), None, None)
        original = bytes(self.cpu.mem_read(address, len(value)))
        self.metadata_original.append((address, original))
        self.cpu.mem_write(address, value)

    def start(self, objects, cached_strings=None, cached_methods=None, *, heap=None, vtables=None):
        self.heap = None
        self.object_specs = objects
        self.fixture_vtables = vtables or {}
        for address in self.fixture_classes:
            self.cpu.mem_unmap(address, PAGE)
        self.fixture_classes.clear()
        self.seed_cached_metadata(cached_strings, cached_methods)
        while self.mapped_objects > len(objects):
            self.mapped_objects -= 1
            self.cpu.mem_unmap(self.base + self.mapped_objects * 2 * PAGE, PAGE)
        self.objects = {}
        addresses = {name: self.base + index * 2 * PAGE for index, name in enumerate(objects)}
        for base, size in self.object_spans.items():
            self.cpu.mem_unmap(base, (size + PAGE - 1) & -PAGE)
        self.object_spans.clear()
        for i, (name, spec) in enumerate(objects.items()):
            if not heap or "payloadSize" in spec or spec.get("kind") in ("string", "vector") or "interfaceLookup" in spec:
                continue
            kind = spec.get("heapType", spec["type"])
            size = heap["types"][kind]["size"]
            if size <= PAGE:
                continue
            if size > 8 * PAGE or i >= 32:
                raise ValueError("Large receiver exceeds its fixture budget")
            base = addresses[name] = self.large_objects + i * 9 * PAGE
            self.object_spans[base] = size
            self.cpu.mem_map(base, (size + PAGE - 1) & -PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        self.object_addresses = addresses
        self.object_names = {address: name for name, address in addresses.items()}
        self.fixture_strings = {}
        for index, (name, spec) in enumerate(objects.items()):
            address = addresses[name]
            if index >= self.mapped_objects:
                self.cpu.mem_map(self.base + index * 2 * PAGE, PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
                self.mapped_objects += 1
            virgin = bytearray(PAGE)
            writable = set(spec.get("padding", ()))
            slots = (vtables or {}).get(name)
            if slots:
                klass = self.base + 0x60000 + index * PAGE
                data = bytearray(PAGE)
                for offset, target in slots.items():
                    struct.pack_into("<QQ", data, int(offset), target, klass + int(offset) + 8)
                self.cpu.mem_map(klass, PAGE, uc.UC_PROT_READ)
                self.cpu.mem_write(klass, bytes(data))
                self.fixture_classes.add(klass)
                struct.pack_into("<Q", virgin, 0, klass)
            if "delegateEntry" in spec:
                # The intercepted thunk sees a distinct context per delegate.
                struct.pack_into("<Q", virgin, 0x18, spec["delegateEntry"])
                struct.pack_into("<Q", virgin, 0x28, address + 0x28)
                struct.pack_into("<Q", virgin, 0x40, address)
            if spec.get("kind") == "vector":
                struct.pack_into("<Q", virgin, 0x18, spec["length"])
                elements = spec.get("elements")
                if "referenceItems" in spec or "recordItems" in spec:
                    width = 8 if "referenceItems" in spec else spec["recordItems"]["size"]
                    writable.update(range(32, 32 + width * spec["length"]))
                if elements is not None:
                    width = self.plan["widths"][elements["kind"]]
                    if 0x20 + width * spec["length"] > PAGE:
                        raise ValueError("Vector fixture exceeds one page")
                    for i, bits in enumerate(elements["data"]):
                        at = 0x20 + i * width
                        virgin[at:at + width] = (int(bits, 16) & ((1 << 8 * width) - 1)).to_bytes(width, "little")
                    writable.update(range(0x20, 0x20 + width * spec["length"]))
            elif spec.get("kind") == "string":
                raw = bytes.fromhex(spec["utf16"])
                struct.pack_into("<I", virgin, 0x10, len(raw) // 2)
                virgin[0x14:0x14 + len(raw)] = raw
                self.fixture_strings[address] = len(raw)
            for field in spec["fields"].values():
                offset = field["offset"]
                kind = field["kind"]
                if kind == "record":
                    record = field["record"]
                    width = record["size"]
                    data = self.record_bytes(record, field["value"], bytes(width))
                else:
                    width = 8 if kind.startswith("ref:") else self.plan["widths"][kind]
                    data = self.fixture_bits(kind, field["value"]).to_bytes(width, "little")
                virgin[offset:offset + width] = data
                writable.update(range(offset, offset + width))
            self.cpu.mem_write(address, bytes(virgin))
            self.objects[name] = address, spec["fields"], writable
        if heap is not None:
            self.heap = NativeHeap(self, heap)
            for address in map(int, heap["helpers"]):
                if address not in self.heap_hooks:
                    self.heap_hooks[address] = self.cpu.hook_add(
                        uc.UC_HOOK_CODE, self._heap_call, begin=address, end=address)

            eager = [(spec["eager"]["ordinal"], kind, spec["eager"]["rva"])
                     for kind, spec in heap["statics"].items() if "eager" in spec]
            for _, kind, address in sorted(eager):
                self.run_eager_initializer(kind, address)

    def run_eager_initializer(self, kind, address):
        # Execute the registered stores, independent of the C# module initializer.
        sp = self.stack + STACK - 16
        self.cpu.mem_write(self.stack, self.stack_zero)
        for register in (*X, *Q, reg.UC_ARM64_REG_NZCV, reg.UC_ARM64_REG_FPCR, reg.UC_ARM64_REG_FPSR):
            self.cpu.reg_write(register, 0)
        self.cpu.reg_write(reg.UC_ARM64_REG_SP, sp)
        self.cpu.reg_write(reg.UC_ARM64_REG_LR, self.stop)
        self.cpu.emu_start(address, self.stop, count=LIMIT)
        if self.cpu.reg_read(reg.UC_ARM64_REG_PC) != self.stop or self.cpu.reg_read(reg.UC_ARM64_REG_SP) != sp:
            raise ValueError("Eager initializer failed to restore SP and return")
        self.cpu.mem_write(self.heap.classes[kind] + 0xe0, struct.pack("<I", 1))

    def _heap_call(self, cpu, address, size, context):
        if self.heap is not None:
            self.heap.call(address)

    def fixture_bits(self, kind, value):
        if not kind.startswith("ref:"):
            return int(value, 16)
        return 0 if value is None else self.object_addresses[value]

    def record_bytes(self, record, values, initial):
        data = bytearray(initial)
        for leaf in record["leaves"]:
            left, width = leaf["offset"], leaf["width"]
            bits = self.fixture_bits(leaf["kind"], values[leaf["key"]])
            data[left:left + width] = bits.to_bytes(width, "little")
        return data

    def record_values(self, record, data, heap_reference=None):
        values = {}
        for leaf in record["leaves"]:
            start = leaf["offset"]
            bits = int.from_bytes(data[start:start + leaf["width"]], "little")
            if leaf["kind"].startswith("ref:"):
                values[leaf["key"]] = heap_reference(bits) if heap_reference else self.reference(bits, leaf["kind"])
            else:
                values[leaf["key"]] = f"{bits:x}"
        return values

    def record_buffer(self, index, data):
        if not 0 < len(data) <= PAGE:
            raise ValueError("Record fixture exceeds one page")
        # Keep copies, alias cells and x8 disjoint, below the private stack.
        address = self.base + 0xc0000 + index * PAGE
        if not 0 <= index < 64 or address >= self.stack:
            raise ValueError("Record fixtures exceed the isolated page budget")
        if address not in self.record_pages:
            self.cpu.mem_map(address, PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
            self.record_pages.add(address)
        self.cpu.mem_write(address, bytes(data))
        self.record_spans[address] = len(data)
        return address

    def reference(self, address, kind):
        if kind in ("ref:System.String", "ref:System.Object") and address in self.cached_strings:
            return "literal:" + self.string(address)
        if address and address not in self.object_names:
            raise ValueError("Native reference escaped the fixture inventory")
        return self.object_names.get(address)

    def string(self, address):
        if not address:
            return None
        length = self.cached_strings.get(address, self.fixture_strings.get(address))
        if length is None or int.from_bytes(self.cpu.mem_read(address + 16, 4), "little") * 2 != length:
            raise ValueError("Native string does not identify a declared cached object")
        return bytes(self.cpu.mem_read(address + 20, length)).hex()

    def writebacks(self, slots, reference):
        values = []
        for address, kind, width in slots:
            bits = int.from_bytes(self.cpu.mem_read(address, width), "little")
            values.append(reference(bits) if kind.startswith("ref:") else f"{bits:x}")
        return values

    def step(self, step):
        cpu = self.cpu
        method = self.plan["methods"][str(step["method"])]
        for register in (*X, *Q, reg.UC_ARM64_REG_NZCV, reg.UC_ARM64_REG_FPCR, reg.UC_ARM64_REG_FPSR):
            cpu.reg_write(register, 0)
        cpu.mem_write(self.stack, self.stack_zero)
        stack_pointer = self.stack + STACK - MAX_STACK_ARGUMENTS * 8 - 16
        self.entry_sp = stack_pointer
        cpu.reg_write(reg.UC_ARM64_REG_SP, stack_pointer)
        cpu.reg_write(reg.UC_ARM64_REG_LR, self.stop)
        gp = fp = 0
        self.record_spans.clear()
        self.record_result = None
        result_record = method.get("resultRecord")
        if result_record and result_record["abi"] == "indirect":
            size = result_record["size"]
            address = self.record_buffer(8, bytes(size))
            self.record_result = address, size
            cpu.reg_write(X[8], address)
        if method["instance"]:
            receiver = step["receiver"]
            payload = 16 if self.object_specs[receiver].get("boxed") else 0
            cpu.reg_write(X[0], self.objects[receiver][0] + payload)
            gp = 1
        rng = random.Random(step["method"] + 91 * self.calls)
        byref, slots = [], {}
        stack_slot = 0

        def address_argument(pointer):
            nonlocal gp, stack_slot
            if gp < 8:
                cpu.reg_write(X[gp], pointer)
                gp += 1
            else:
                if stack_slot >= MAX_STACK_ARGUMENTS:
                    raise ValueError("Too many address stack arguments")
                cpu.mem_write(stack_pointer + stack_slot * 8, pointer.to_bytes(8, "little"))
                stack_slot += 1

        for index, (kind, text) in enumerate(zip(method["args"], step["args"])):
            if isinstance(kind, dict) and kind["abi"] == "slot":
                member, slot = kind["kind"], text["slot"]
                width = 8 if member.startswith("ref:") else self.plan["widths"][member]
                if slot not in slots:
                    bits = self.fixture_bits(member, text["value"])
                    slots[slot] = self.record_buffer(9 + index, bits.to_bytes(width, "little"))
                address_argument(slots[slot])
                byref.append((slots[slot], member, width))
                continue
            if isinstance(kind, dict):
                base, fields, _ = self.objects[text["object"]]
                if kind["abi"] == "hfa":
                    lanes = [cpu.mem_read(base + fields[leaf["key"]]["offset"], self.plan["widths"][leaf["kind"]])
                             for leaf in kind["members"]]
                    if fp + len(lanes) > 8:
                        fp = 8
                        data = b"".join(lanes)
                        if stack_slot + (len(data) + 7) // 8 > MAX_STACK_ARGUMENTS:
                            raise ValueError("Too many HFA stack arguments")
                        cpu.mem_write(stack_pointer + stack_slot * 8, data)
                        stack_slot += (len(data) + 7) // 8
                    else:
                        for bits in lanes:
                            cpu.reg_write(Q[fp], int.from_bytes(bits, "little"))
                            fp += 1
                else:
                    if kind["abi"] == "indirect":
                        # A byref uses the fixture itself. A by-value argument
                        # is copied anew for each argument and each invocation.
                        base = self.record_buffer(9 + index, cpu.mem_read(base, kind["size"]))
                    address_argument(base)
                continue
            if kind == "record":
                record = method["argumentRecords"][str(index)]
                size, abi = record["size"], record["abi"]
                data = self.record_bytes(record, text, rng.randbytes(size))
                if abi == "indirect":
                    address_argument(self.record_buffer(9 + index, data))
                elif ((abi == "hfa" and fp + len(record["leaves"]) > 8)
                      or (abi == "words" and gp + (size + 7) // 8 > 8)):
                    if abi == "hfa":
                        fp = 8
                    else:
                        gp = 8
                    data.extend(rng.randbytes((-size) % 8))
                    if stack_slot + len(data) // 8 > MAX_STACK_ARGUMENTS:
                        raise ValueError("Too many aggregate stack arguments")
                    cpu.mem_write(stack_pointer + stack_slot * 8, bytes(data))
                    stack_slot += len(data) // 8
                elif abi == "hfa":
                    for leaf in record["leaves"]:
                        left = leaf["offset"]
                        cpu.reg_write(Q[fp], int.from_bytes(data[left:left + leaf["width"]], "little"))
                        fp += 1
                else:
                    data.extend(rng.randbytes((-size) % 8))
                    for offset in range(0, size, 8):
                        cpu.reg_write(X[gp], int.from_bytes(data[offset:offset + 8], "little"))
                        gp += 1
                continue
            floating = kind in ("float", "double")
            if kind == "ref-int":
                value = self.stack + 8 * len(byref)
                cpu.mem_write(value, struct.pack("<I", int(text, 16)))
                byref.append((value, "int", 4))
                width = 64
            elif kind.startswith("ref:"):
                value, width = self.fixture_bits(kind, text), 64
                if str(index) in method.get("pointerBuffers", {}):
                    value += 32  # same declared vector payload as the fixed CLR array
            else:
                value, width = int(text, 16), self.plan["widths"][kind] * 8
            if floating and fp < 8:
                cpu.reg_write(Q[fp], value)
                fp += 1
            elif not floating and gp < 8:
                value |= rng.getrandbits(64 - width) << width
                cpu.reg_write(X[gp], value)
                gp += 1
            else:
                if stack_slot >= MAX_STACK_ARGUMENTS:
                    raise ValueError("Too many scalar stack arguments")
                value |= rng.getrandbits(64 - width) << width
                cpu.mem_write(stack_pointer + stack_slot * 8, value.to_bytes(8, "little"))
                stack_slot += 1
        self.exception = None
        if self.boundary is not None:
            self.boundary.start(step)
        cpu.emu_start(method["rva"], self.stop, count=LIMIT)
        if self.handlers:
            self.handlers.finish()
        if self.exception is None and (cpu.reg_read(reg.UC_ARM64_REG_PC) != self.stop
                                       or cpu.reg_read(reg.UC_ARM64_REG_SP) != stack_pointer):
            raise ValueError("Native call exceeded the instruction limit or failed to restore SP and return")
        result = None
        kind = method["result"]
        if self.exception is None and isinstance(kind, dict):
            result = [f"{cpu.reg_read(Q[i]) & ((1 << (8 * self.plan['widths'][leaf['kind']])) - 1):x}"
                      for i, leaf in enumerate(kind["members"])]
        elif self.exception is None and (kind == "string" or kind.startswith("ref:")):
            address = cpu.reg_read(X[0])
            if self.heap is not None:
                result = address
            else:
                result = self.string(address) if kind == "string" else self.reference(address, kind)
        elif self.exception is None and kind == "record":
            size, abi = result_record["size"], result_record["abi"]
            if abi == "indirect":
                data = cpu.mem_read(self.record_result[0], size)
            elif abi == "hfa":
                data = b"".join((cpu.reg_read(Q[i]) & ((1 << (8 * leaf["width"])) - 1)).to_bytes(
                    leaf["width"], "little") for i, leaf in enumerate(result_record["leaves"]))
            else:
                data = b"".join(cpu.reg_read(X[i]).to_bytes(8, "little") for i in range((size + 7) // 8))
            result = data if self.heap is not None else self.record_values(result_record, data)
        elif self.exception is None and kind != "void":
            bits = 8 * self.plan["widths"][kind]
            register = Q[0] if kind in ("float", "double") else X[0]
            result = f"{cpu.reg_read(register) & ((1 << bits) - 1):x}"
        self.calls += 1
        if self.heap is not None:
            self.heap_calls.update(self.heap.calls)
            if self.heap.calls:
                self.heap_methods.setdefault(step["method"], set()).update(self.heap.calls)
            self.heap.calls.clear()
            reference_result = isinstance(kind, str) and (kind == "string" or kind.startswith("ref:"))
            row = self.heap.snapshot(result, reference_result and result is not None, result_record, byref)
        else:
            states = {}
            for name, (address, fields, _) in self.objects.items():
                state = cpu.mem_read(address, PAGE)
                states[name] = {}
                for key, field in fields.items():
                    left = field["offset"]
                    kind = field["kind"]
                    if kind == "record":
                        record = field["record"]
                        states[name][key] = self.record_values(record, state[left:left + record["size"]])
                        continue
                    if kind.startswith("ref:"):
                        states[name][key] = self.reference(int.from_bytes(state[left:left + 8], "little"), kind)
                    else:
                        right = left + self.plan["widths"][kind]
                        bits = int.from_bytes(state[left:right], "little")
                        states[name][key] = f"{bits:x}"
                spec = self.object_specs[name]
                if spec.get("kind") == "string":
                    states[name]["utf16"] = self.string(address)
                if "referenceItems" in spec:
                    states[name]["elements"] = [
                        self.reference(struct.unpack_from("<Q", state, 32 + i * 8)[0], "ref:System.Object")
                        for i in range(spec["length"])]
                elif "recordItems" in spec:
                    record = spec["recordItems"]
                    states[name]["elements"] = [self.record_values(record, state[32 + i * record["size"]:])
                                                for i in range(spec["length"])]
                elements = spec.get("elements")
                if elements is not None:
                    width = self.plan["widths"][elements["kind"]]
                    states[name]["elements"] = [
                        f"{int.from_bytes(state[0x20 + i * width:0x20 + (i + 1) * width], 'little'):x}"
                        for i in range(self.object_specs[name]["length"])]
            row = dict(result=result, objects=states)
        if self.exception is not None:
            row["exception"] = self.exception
        if byref and self.heap is None:
            row["byref"] = self.writebacks(byref, lambda bits: self.reference(bits, "ref:System.String"))
        if self.boundary is not None:
            row["boundary"] = self.boundary.finish()
        return row


def main():
    plan_path, binary, trace, *shared = map(Path, sys.argv[1:])
    plan = json.loads(plan_path.read_bytes())
    if shared:
        table, = shared
        raw = table.read_bytes()
        if hashlib.sha256(raw).hexdigest() != plan["relocationsSha256"]:
            raise ValueError("ELF relocations changed before Unicorn execution")
        plan["relocations"] = json.loads(raw)["entries"]
        del raw
    image = binary.read_bytes()
    if hashlib.sha256(image).hexdigest() != plan["binarySha256"]:
        raise ValueError("Native image changed before Unicorn execution")
    runner = NativeTrace(image, plan)
    with trace.open("x", encoding="utf-8", newline="\n") as stream:
        for i, sequence in enumerate(plan["sequences"]):
            runner.start(sequence["objects"], sequence.get("cachedStrings"),
                         sequence.get("cachedMethodSpecs"), heap=sequence.get("heap"), vtables=sequence.get("vtables"))
            if runner.boundary is not None and runner.boundary.interfaces:
                runner.boundary.seed_interfaces(sequence["steps"])
            for step in sequence["steps"]:
                try:
                    row = runner.step(step)
                except (uc.UcError, ValueError) as error:
                    raise ValueError(f"Sequence {i}, MethodDef {step['method']}: {error}") from error
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
    summary = dict(unicorn=uc.__version__, calls=runner.calls)
    if runner.boundary is not None:
        summary["boundaryHits"] = runner.boundary.hits
    if runner.heap_calls:
        summary.update(heapCalls=dict(runner.heap_calls),
                       heapMethods={mid: sorted(roles) for mid, roles in sorted(runner.heap_methods.items())})
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
