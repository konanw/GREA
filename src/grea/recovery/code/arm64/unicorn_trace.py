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
        for kind in sorted(plan["types"].keys() | plan["statics"].keys()):
            table = plan.get("vtables", {}).get(kind, {})
            size = max(0x140, max(map(int, table), default=0) + 16)
            address = self.reserve(size)
            self.classes[kind] = address
            for offset, target in table.items():
                self.cpu.mem_write(address + int(offset), struct.pack("<QQ", target, trace.stop + PAGE))
        for kind, spec in plan["statics"].items():
            address = self.reserve(spec["size"])
            self.cpu.mem_write(self.classes[kind] + 0xB8, address.to_bytes(8, "little"))
            self.statics[kind] = address
            self.allow_fields(address, spec)
        for flag in plan["flags"]:
            trace.seed_elf_data(flag, b"\x01")
        for slot, spec in plan["slots"].items():
            if "type" in spec:
                address = self.classes[spec["type"]]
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
            kind = fixture["type"]
            spec = plan["types"][kind]
            if spec["size"] > PAGE:
                raise ValueError("Receiver fixture exceeds one page")
            self.cpu.mem_write(address, self.classes[kind].to_bytes(8, "little"))
            self.instances[address] = kind, None
            self.allow_fields(address, spec)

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

    def call(self, address):
        helper = self.plan["helpers"].get(str(address))
        if helper is None:
            return
        klass = self.cpu.reg_read(X[0])
        kind = next((kind for kind in helper["types"] if self.classes[kind] == klass), None)
        if kind is None:
            raise ValueError(f"Unregistered native allocation class at {address:#x}")
        if helper["role"] == "classInit":
            # The recovery side only accepts absent or verified empty .cctor.
            self.cpu.mem_write(klass + 0xE0, struct.pack("<I", 1))
            result = 0
        else:
            spec = self.plan["types"][kind]
            size, count = spec["size"], None
            if helper["role"] == "arrayNew":
                count = self.cpu.reg_read(X[1]) & 0xFFFFFFFF
                if count not in helper["types"][kind]:
                    raise ValueError("Unexpected native array allocation length")
                size += count * spec["width"]
            result = self.reserve(size)
            self.cpu.mem_write(result, klass.to_bytes(8, "little"))
            if count is None:
                self.allow_fields(result, spec)
            else:
                self.cpu.mem_write(result + 0x18, struct.pack("<Q", count))
            self.instances[result] = kind, count
        for index in range(1, 19):
            self.cpu.reg_write(X[index], 0xA5A5A5A5A5A5A5A5)
        for index in (*range(8), *range(16, 32)):
            self.cpu.reg_write(Q[index], 0xA5A5A5A5A5A5A5A5)
        self.cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
        self.calls[helper["role"]] += 1
        self.cpu.reg_write(X[0], result)
        self.cpu.reg_write(reg.UC_ARM64_REG_PC, self.cpu.reg_read(X[30]))

    def snapshot(self, result, reference_result):
        seen = {}

        def reference(address):
            if not address:
                return None
            if address in self.strings:
                return {"string": self.strings[address]}
            if address in seen:
                return {"ref": seen[address]}
            if address not in self.instances or len(seen) >= 128:
                raise ValueError("Native trace returned an unknown or unbounded heap graph")
            kind, count = self.instances[address]
            spec = self.plan["types"][kind]
            identity = len(seen)
            seen[address] = identity
            if count is not None:
                header = int.from_bytes(self.cpu.mem_read(address + 0x18, 8), "little")
                if header != count:
                    raise ValueError("Native array length changed")
                raw = self.cpu.mem_read(address + 32, count * spec["width"])
                return dict(id=identity, type=kind, length=count, data=bytes(raw).hex())
            return dict(id=identity, type=kind, fields=fields(address, spec))

        def fields(address, spec):
            values = {}
            for index, field in sorted(spec["fields"].items()):
                raw = self.cpu.mem_read(address + field["offset"], field["width"])
                bits = int.from_bytes(raw, "little")
                values[index] = reference(bits) if field["kind"] == "reference" else f"{bits:x}"
            return values

        result = reference(result) if reference_result else result
        objects = {name: reference(address) for name, (address, _, _) in self.trace.objects.items()}
        statics = {kind: fields(address, self.plan["statics"][kind]) for kind, address in self.statics.items()}
        return dict(result=result, objects=objects, statics=statics)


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
        if self.base + 0xA00000 >= 1 << 48:
            raise ValueError("No isolated address range for the test stack and objects")
        self.cpu.mem_map(self.stack, STACK, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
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
        self.boundary = None
        if "boundary" in plan:
            boundary = run_path(str(Path(__file__).with_name("native_boundary.py")))["NativeBoundaries"]
            self.boundary = boundary(self, plan["boundary"])
        for address, role in plan.get("throws", {}).items():
            self.cpu.hook_add(uc.UC_HOOK_CODE, self._throw, role, begin=int(address), end=int(address))

    def _throw(self, cpu, address, size, role):
        self.exception = role
        cpu.emu_stop()

    def _interrupt(self, cpu, number, context):
        raise ValueError(f"Unsupported native interrupt {number}")

    def _checked_read(self, cpu, access, address, size, value, context):
        if self.stack <= address and address + size <= self.stack + STACK:
            return
        for base, _, _ in self.objects.values():
            if base <= address and address + size <= base + PAGE:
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
            for index, slot in enumerate(methods["slots"]):
                # Deliberately leave these addresses unmapped. A native callee
                # reading a MethodInfo instead of ignoring it must fail the trace.
                self.seed_elf_data(slot, struct.pack("<Q", self.base + 0xa0000 + index * PAGE))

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
        self.seed_cached_metadata(cached_strings, cached_methods)
        for address in self.fixture_classes:
            self.cpu.mem_unmap(address, PAGE)
        self.fixture_classes.clear()
        while self.mapped_objects > len(objects):
            self.mapped_objects -= 1
            self.cpu.mem_unmap(self.base + self.mapped_objects * 2 * PAGE, PAGE)
        self.objects = {}
        addresses = {name: self.base + index * 2 * PAGE for index, name in enumerate(objects)}
        self.object_addresses = addresses
        self.object_names = {address: name for name, address in addresses.items()}
        self.fixture_strings = {}
        for index, (name, spec) in enumerate(objects.items()):
            address = addresses[name]
            if index >= self.mapped_objects:
                self.cpu.mem_map(address, PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
                self.mapped_objects += 1
            virgin = bytearray(PAGE)
            writable = set()
            slots = (vtables or {}).get(name)
            if slots:
                klass = self.base + 0x60000 + index * PAGE
                data = bytearray(PAGE)
                for offset, target in slots.items():
                    struct.pack_into("<QQ", data, int(offset), target, self.stop + PAGE)
                self.cpu.mem_map(klass, PAGE, uc.UC_PROT_READ)
                self.cpu.mem_write(klass, bytes(data))
                self.fixture_classes.add(klass)
                struct.pack_into("<Q", virgin, 0, klass)
            if spec.get("kind") == "vector":
                struct.pack_into("<Q", virgin, 0x18, spec["length"])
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

    def record_values(self, record, data):
        values = {}
        for leaf in record["leaves"]:
            start = leaf["offset"]
            bits = int.from_bytes(data[start:start + leaf["width"]], "little")
            values[leaf["key"]] = self.reference(bits, leaf["kind"]) if leaf["kind"].startswith("ref:") else f"{bits:x}"
        return values

    def record_buffer(self, index, data):
        address = self.base + 0xc0000 + index * PAGE
        if address not in self.record_pages:
            self.cpu.mem_map(address, PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
            self.record_pages.add(address)
        self.cpu.mem_write(address, bytes(data))
        self.record_spans[address] = len(data)
        return address

    def reference(self, address, kind):
        if kind == "ref:System.String" and address in self.cached_strings:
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

    def step(self, step):
        cpu = self.cpu
        method = self.plan["methods"][str(step["method"])]
        for register in (*X, *Q, reg.UC_ARM64_REG_NZCV, reg.UC_ARM64_REG_FPCR, reg.UC_ARM64_REG_FPSR):
            cpu.reg_write(register, 0)
        cpu.mem_write(self.stack, self.stack_zero)
        stack_pointer = self.stack + STACK - MAX_STACK_ARGUMENTS * 8 - 16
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
            cpu.reg_write(X[0], self.objects[step["receiver"]][0])
            gp = 1
        rng = random.Random(step["method"] + 91 * self.calls)
        byref = []
        stack_slot = 0
        for index, (kind, text) in enumerate(zip(method["args"], step["args"])):
            if isinstance(kind, dict):
                base, fields, _ = self.objects[text["object"]]
                if kind["abi"] == "hfa":
                    for leaf in kind["members"]:
                        field = fields[leaf["key"]]
                        bits = cpu.mem_read(base + field["offset"], self.plan["widths"][field["kind"]])
                        cpu.reg_write(Q[fp], int.from_bytes(bits, "little"))
                        fp += 1
                else:
                    cpu.reg_write(X[gp], base)
                    gp += 1
                continue
            if kind == "record":
                record = method["argumentRecords"][str(index)]
                size, abi = record["size"], record["abi"]
                data = self.record_bytes(record, text, rng.randbytes(size))
                if abi == "indirect":
                    cpu.reg_write(X[gp], self.record_buffer(gp, data))
                    gp += 1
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
                byref.append(value)
                width = 64
            elif kind.startswith("ref:"):
                value, width = self.fixture_bits(kind, text), 64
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
            result = self.record_values(result_record, data)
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
            row = self.heap.snapshot(result, reference_result and result is not None)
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
            row = dict(result=result, objects=states)
        if self.exception is not None:
            row["exception"] = self.exception
        if byref:
            row["byref"] = [f"{int.from_bytes(cpu.mem_read(slot, 4), 'little'):x}" for slot in byref]
        if self.boundary is not None:
            row["boundary"] = self.boundary.finish()
        return row


def main():
    plan_path, binary, trace = map(Path, sys.argv[1:])
    plan = json.loads(plan_path.read_bytes())
    image = binary.read_bytes()
    if hashlib.sha256(image).hexdigest() != plan["binarySha256"]:
        raise ValueError("Native image changed before Unicorn execution")
    runner = NativeTrace(image, plan)
    with trace.open("x", encoding="utf-8", newline="\n") as stream:
        for i, sequence in enumerate(plan["sequences"]):
            runner.start(sequence["objects"], sequence.get("cachedStrings"),
                         sequence.get("cachedMethodSpecs"), heap=sequence.get("heap"), vtables=sequence.get("vtables"))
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
