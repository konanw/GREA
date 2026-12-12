"""Unicorn call-boundary recorder, loaded only by the isolated native runner."""

from collections import Counter, defaultdict

import unicorn as uc
from unicorn import arm64_const as reg

X = [getattr(reg, f"UC_ARM64_REG_X{i}") for i in range(31)]
Q = [getattr(reg, f"UC_ARM64_REG_Q{i}") for i in range(32)]
POISON = 0xA5A5A5A5A5A5A5A5


class NativeBoundaries:
    def __init__(self, trace, plan):
        self.trace = trace
        self.cpu = trace.cpu
        self.sites = {int(pc): site for pc, site in plan["sites"].items()}
        self.targets = plan["targets"]
        self.hits = defaultdict(Counter)
        for addr in self.sites.keys() | {site["target"] for site in self.sites.values()}:
            self.cpu.hook_add(uc.UC_HOOK_CODE, self.hook, begin=addr, end=addr)

    def start(self, step):
        self.expected = None
        self.method = step["method"]
        self.outcomes = step["boundaries"]
        self.calls = Counter()
        self.events = []
        self.identities = {}
        self.pointers = []

    def hook(self, cpu, address, size, context):
        if self.expected is not None:
            pc, self.expected = self.expected, None
            site = self.sites[pc]
            if address != site["target"]:
                raise ValueError("Boundary call did not enter its registered target")
            self.hits[self.method][pc] += 1
            if self.entry(site):
                return
        if address in self.sites:
            self.expected = address

    def register_bits(self, name):
        bank = Q if name[0] in "sd" else X
        return self.cpu.reg_read(bank[int(name[1:])])

    def reference(self, address):
        trace = self.trace
        if address == 0 or address in trace.object_names:
            return trace.object_names.get(address)
        if address in trace.cached_strings:
            return "literal:" + trace.string(address)
        if trace.heap is not None:
            if address in trace.heap.strings:
                return "literal:" + trace.heap.strings[address]
            if address in trace.heap.instances:
                return self.identities.setdefault(address, f"~{len(self.identities)}")
        raise ValueError(f"Boundary reference escaped the fixture inventory at {address:#x}")

    def bits(self, kind, bits):
        if kind.startswith("ref:"):
            return self.reference(bits)
        width = self.trace.plan["widths"][kind]
        return f"{bits & ((1 << (8 * width)) - 1):x}"

    def read_record(self, record, data):
        return {leaf["key"]: self.bits(leaf["kind"], int.from_bytes(
                data[leaf["offset"]:leaf["offset"] + leaf["width"]], "little"))
                for leaf in record["leaves"]}

    def read_argument(self, shape, sp):
        kind, names, slot = shape["kind"], shape["registers"], shape["stack"]
        if slot is None:
            lanes = [self.register_bits(name) for name in names]
        else:
            lanes = [int.from_bytes(self.cpu.mem_read(sp + slot, 8), "little")]
        first = lanes[0]
        pointer = first if shape["direction"] else None
        self.pointers.append(pointer)
        if shape["direction"] == "out":
            return None
        if kind == "record":
            record = shape["record"]
            if pointer is not None or record["abi"] == "indirect":
                data = self.cpu.mem_read(first, record["size"])
            elif record["abi"] == "hfa":
                data = b"".join((lane & ((1 << (8 * leaf["width"])) - 1)).to_bytes(leaf["width"], "little")
                                for lane, leaf in zip(lanes, record["leaves"], strict=True))
            else:
                data = b"".join((lane & ((1 << 64) - 1)).to_bytes(8, "little") for lane in lanes)
            return self.read_record(record, data)
        if pointer is not None:
            width = 8 if kind.startswith("ref:") else self.trace.plan["widths"][kind]
            first = int.from_bytes(self.cpu.mem_read(pointer, width), "little")
        return self.bits(kind, first)

    def write(self, address, shape, value):
        kind = shape["kind"]
        if kind == "record":
            for leaf in shape["record"]["leaves"]:
                self.write(address + leaf["offset"], leaf, value[leaf["key"]])
            return
        width = 8 if kind.startswith("ref:") else self.trace.plan["widths"][kind]
        self.trace._checked_write(self.cpu, None, address, width, None, None)
        self.cpu.mem_write(address, self.trace.fixture_bits(kind, value).to_bytes(width, "little"))

    def result(self, shape, value):
        kind = shape["kind"]
        if kind == "void":
            return
        if kind == "record":
            record = shape["record"]
            if record["abi"] == "scalar":
                leaf, = record["leaves"]
                self.result(leaf, value[leaf["key"]])
            elif record["abi"] == "hfa":
                for index, leaf in enumerate(record["leaves"]):
                    self.cpu.reg_write(Q[index], self.trace.fixture_bits(leaf["kind"], value[leaf["key"]]))
            else:
                data = self.trace.record_bytes(record, value, bytes(record["size"]))
                for index in range(0, len(data), 8):
                    self.cpu.reg_write(X[index // 8], int.from_bytes(data[index:index + 8], "little"))
            return
        self.cpu.reg_write(Q[0] if kind in ("float", "double") else X[0], self.trace.fixture_bits(kind, value))

    def entry(self, site):
        key = site["key"]
        target = self.targets[key]
        if "contextRegister" in site:
            slot = int.from_bytes(self.cpu.mem_read(site["metadataSlot"], 8), "little")
            if not slot or self.register_bits(site["contextRegister"]) != slot:
                raise ValueError("Boundary entry has the wrong shared MethodInfo context")
        sp = self.cpu.reg_read(reg.UC_ARM64_REG_SP)
        self.pointers.clear()
        args = [self.read_argument(shape, sp) for shape in target["args"]]
        self.events.append(dict(callee=key, args=args))
        if target["observe"]:
            return False
        index = self.calls[key]
        self.calls[key] += 1
        choices = self.outcomes[key]
        if index >= len(choices):
            raise ValueError(f"Too many calls at {key} for its planned outcomes")
        outcome = choices[index]
        for mutation in outcome["writes"]:
            base, fields, _ = self.trace.objects[mutation["object"]]
            field = fields[mutation["field"]]
            self.write(base + field["offset"], field, mutation["value"])
        for arg, value in outcome["byref"].items():
            index = int(arg)
            self.write(self.pointers[index], target["args"][index], value)
        if outcome["exception"] is not None:
            self.trace.exception = outcome["exception"]
            self.cpu.emu_stop()
        else:
            for index in range(19):
                self.cpu.reg_write(X[index], POISON)
            for index in (*range(8), *range(16, 32)):
                self.cpu.reg_write(Q[index], POISON)
            self.cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
            self.result(target["result"], outcome["result"])
            self.cpu.reg_write(reg.UC_ARM64_REG_PC, self.cpu.reg_read(X[30]))
        return True

    def finish(self):
        if self.expected is not None:
            raise ValueError("Native trace left a boundary branch without entering its target")
        return self.events
