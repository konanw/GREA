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
        self.interfaces = [choice for s in self.sites.values()
                           for choice in (s, *s.get("alternatives", ())) if choice["mode"] == "interface"]
        self.invocations = {}
        self.lookups = {}
        self.interface_ids = {}
        addresses = set(self.sites)
        if self.interfaces:
            # Abstract interface declarations have no executable address.
            # Use intercepted, per-slot entries isolated from the input ELF.
            base = trace.base + 0x120000
            self.cpu.mem_map(base, 0x4000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
            targets = {}
            for site in self.interfaces:
                site["target"] = targets.setdefault(site["key"], base + 4 * len(targets))
                if len(targets) > 4096:
                    raise ValueError("Interface entries exceed the fixture code pages")
                self.interface_ids.setdefault(site["interface"], len(self.interface_ids))
                key = (site["lookupPc"] + 4, site["interface"], site["slot"])
                prior = self.lookups.setdefault(key, site)
                if (prior["key"], prior["lookupHelper"]) != (site["key"], site["lookupHelper"]):
                    raise ValueError("Conflicting interface fallback sites")
            for helper in {s["lookupHelper"] for s in self.interfaces}:
                self.cpu.hook_add(uc.UC_HOOK_CODE, self.lookup, begin=helper, end=helper)
        for pc, site in self.sites.items():
            for choice in (site, *site.get("alternatives", ())):
                for entry in (choice["entries"].values() if "entries" in choice else [choice["target"]]):
                    addresses.add(entry)
                    previous = self.invocations.setdefault((pc, entry), choice)
                    if previous is not choice:
                        # Multiple fallback PCs can reach the same interface slot.
                        # Their lookup sites were individually checked above.
                        # A joined receiver may also have several static types
                        # that name one virtual slot with the same entries.
                        ignored = ("alternatives", "receiverType")
                        same_slot = choice["mode"] == "vtable" and (
                            {k: v for k, v in previous.items() if k not in ignored}
                            == {k: v for k, v in choice.items() if k not in ignored})
                        if not same_slot and (choice["mode"] != "interface" or any(previous.get(k) != choice[k]
                                for k in ("mode", "key", "interface", "slot"))):
                            raise ValueError("Ambiguous native entry at virtual call site")
        for addr in addresses:
            self.cpu.hook_add(uc.UC_HOOK_CODE, self.hook, begin=addr, end=addr)

    def bind_exception(self, klass, kind):
        for site in self.sites.values():
            if "exceptionEntries" not in site:
                continue
            offset = site["vtableOffset"]
            entry = site["exceptionEntries"].get(kind)
            if not entry or offset + 32 > 4096:
                raise ValueError("Missing registered exception slot")
            self.cpu.mem_write(klass + offset, entry.to_bytes(8, "little") + (klass + offset + 8).to_bytes(8, "little"))

    def interface_tables(self):
        trace = self.trace
        for i, (name, obj) in enumerate(trace.object_specs.items()):
            if "interfaceLookup" not in obj:
                continue
            receiver = trace.object_addresses[name]
            if not obj.get("interfaceTargets", [None]):
                continue
            if name in trace.fixture_vtables:
                klass = trace.base + 0x60000 + i * 4096
            else:
                klass = trace.base + 0x140000 + i * 4096
                self.cpu.mem_map(klass, 4096, uc.UC_PROT_READ)
                trace.fixture_classes.add(klass)
                self.cpu.mem_write(receiver, klass.to_bytes(8, "little"))
            yield receiver, klass, obj, trace.fixture_vtables.get(name, {})
        if trace.heap is not None:
            for kind, spec in trace.heap.plan.get("interfaceClasses", {}).items():
                yield kind, trace.heap.classes[kind], spec, trace.heap.plan.get("vtables", {}).get(kind, {})

    def seed_interfaces(self, steps):
        keys = {key for step in steps for key in step["boundaries"]}
        trace = self.trace
        self.entries = {}
        # Publication precedes the null check in many callers. A null or
        # unselected receiver still needs its proven metadata guard.
        for site in self.interfaces:
            if site["key"] in keys:
                iface = trace.base + 0x170000 + self.interface_ids[site["interface"]] * 8
                trace.seed_elf_data(site["metadataSlot"], iface.to_bytes(8, "little"))
                for flag in site["flags"]:
                    trace.seed_elf_data(flag, b"\x01")
        for receiver, klass, obj, virtual in self.interface_tables():
            # Use a nonzero offset after a decoy pair to exercise the loop.
            contracts = obj.get("interfaceTargets", [obj.get("interfaceIdentity", obj.get("owner"))])
            # Preserve heap class initialization, static storage and ancestor data.
            data = bytearray(self.cpu.mem_read(klass, 4096))
            # Pack a decoy and the interface offsets before disjoint slot
            # ranges. The same slot number on two interfaces is independent.
            count = len(contracts) + 1
            table = max(0x138, max(map(int, virtual), default=0) + 16)
            if table + 16 * count > len(data):
                raise ValueError("Interface table exceeds fixture class page")
            data[0xb0:0xb8] = (klass + table).to_bytes(8, "little")
            if obj["interfaceLookup"] == "hit":
                data[0x12a:0x12c] = count.to_bytes(2, "little")
            base = (table - 0x138) // 16 + count + 1
            for ordinal, identity in enumerate(contracts, 1):
                iface = trace.base + 0x170000 + self.interface_ids[identity] * 8
                pair = table + 16 * ordinal
                data[pair:pair+8] = iface.to_bytes(8, "little")
                data[pair+8:pair+12] = base.to_bytes(4, "little")
                sites = [s for s in self.interfaces if s["interface"] == identity and s["key"] in keys]
                for site in sites:
                    at = 0x138 + 16 * (base + site["slot"])
                    if at + 16 > len(data):
                        raise ValueError("Interface slot exceeds fixture class page")
                    data[at:at+8] = site["target"].to_bytes(8, "little")
                    data[at+8:at+16] = (klass + at + 8).to_bytes(8, "little")
                    self.entries[receiver, site["key"]] = (iface, klass + at)
                base += max((s["slot"] for s in sites), default=-1) + 1
            self.cpu.mem_write(klass, bytes(data))

    def interface_receiver(self, address):
        """An allocation uses its recorded concrete class, never a guessed address."""
        heap = self.trace.heap
        if heap is not None and address in heap.instances:
            kind, _ = heap.instances[address]
            spec = heap.plan.get("interfaceClasses", {}).get(kind)
            if spec:
                if int.from_bytes(self.cpu.mem_read(address, 8), "little") != heap.classes[kind]:
                    raise ValueError("Interface receiver differs from its allocated class")
                return kind, spec
        return address, self.trace.object_specs.get(self.trace.object_names.get(address), {})

    def lookup(self, cpu, address, size, context):
        lr = cpu.reg_read(X[30])
        receiver, obj = self.interface_receiver(cpu.reg_read(X[0]))
        identities = obj.get("interfaceTargets", [obj.get("interfaceIdentity", obj.get("owner"))])
        iface = cpu.reg_read(X[1])
        identity = next((i for i in identities if i in self.interface_ids
                         and self.trace.base + 0x170000 + self.interface_ids[i] * 8 == iface), None)
        site = self.lookups.get((lr, identity, cpu.reg_read(X[2])))
        if not site or site["lookupHelper"] != address:
            raise ValueError("Unexpected interface fallback")
        entry = self.entries.get((receiver, site["key"]))
        if not entry or entry[0] != cpu.reg_read(X[1]) or obj.get("interfaceLookup") != "fallback":
            raise ValueError("Interface fallback arguments differ from the lookup")
        self.hits[self.method][lr - 4] += 1
        for i in range(1, 19):
            cpu.reg_write(X[i], POISON)
        for i in (*range(8), *range(16, 32)):
            cpu.reg_write(Q[i], POISON)
        cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
        cpu.reg_write(X[0], entry[1])
        cpu.reg_write(reg.UC_ARM64_REG_PC, lr)

    def start(self, step):
        self.expected = None
        self.method = step["method"]
        self.outcomes = step["boundaries"]
        self.calls = Counter()
        self.events = []
        self.identities = {}
        self.exceptions = {}
        self.pointers = []

    def hook(self, cpu, address, size, context):
        if self.expected is not None:
            pc, self.expected = self.expected, None
            site = self.invocations.get((pc, address))
            if site is None:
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
        if address in self.exceptions:
            return self.exceptions[address]
        if address == 0 or address in trace.object_names:
            name = trace.object_names.get(address)
            if name is not None and "payloadSize" in trace.object_specs[name]:
                raise ValueError("Unboxed payload escaped through an object reference")
            return name
        if address in trace.cached_strings:
            return "literal:" + trace.string(address)
        if trace.heap is not None:
            for name, identity in trace.heap.type_objects.items():
                if address == identity:
                    return "type:" + name
            if address in trace.heap.strings:
                return "literal:" + trace.heap.strings[address]
            if address in trace.heap.instances:
                identity = self.identities.setdefault(address, f"~{len(self.identities)}")
                kind, _ = trace.heap.instances[address]
                if "boxWidth" in trace.heap.plan["types"][kind]:
                    return f"{identity}:{kind}:{trace.heap.box_bits(address, kind)}"
                return identity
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
        if shape.get("unobservable"):
            self.pointers.append(None)
            return "unobservable"
        kind, names, slot = shape["kind"], shape["registers"], shape["stack"]
        if slot is not None and not shape["direction"] and kind == "record" and shape["record"]["abi"] in ("words", "hfa"):
            self.pointers.append(None)
            record = shape["record"]
            return self.read_record(record, self.cpu.mem_read(sp + slot, record["size"]))
        if slot is None:
            lanes = [self.register_bits(name) for name in names]
        else:
            lanes = [int.from_bytes(self.cpu.mem_read(sp + slot, 8), "little")]
        first = lanes[0]
        if shape.get("enumPayload"):
            width = self.trace.plan["widths"][kind]
            first = int.from_bytes(self.cpu.mem_read(first + 16, width), "little")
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

    @staticmethod
    def stack_bytes(target):
        end = 0
        for arg in target["args"]:
            if arg["stack"] is not None:
                record = arg.get("record")
                size = record["size"] if record and not arg["direction"] and record["abi"] != "indirect" else 8
                end = max(end, arg["stack"] + ((size + 7) & -8))
        return end

    def result_buffer(self, target, sp):
        """Check the actual x8 before clobbering volatile registers."""
        record = target["result"].get("record")
        if not record or record["abi"] != "indirect":
            return None
        start = self.register_bits("x8")
        end = start + record["size"]
        if not self.trace.stack <= sp <= start or end > self.trace.entry_sp or start % record["alignment"]:
            raise ValueError("Boundary x8 is not an aligned private result buffer")
        stack_end = sp + self.stack_bytes(target)
        for arg, pointer in zip(target["args"], self.pointers, strict=True):
            if arg.get("record", {}).get("abi") == "indirect" and pointer is None:
                pointer = (self.register_bits(arg["registers"][0]) if arg["stack"] is None else
                           int.from_bytes(self.cpu.mem_read(sp + arg["stack"], 8), "little"))
            if pointer is None:
                continue
            if "record" in arg:
                width = arg["record"]["size"]
            else:
                width = 8 if arg["kind"].startswith("ref:") else self.trace.plan["widths"][arg["kind"]]
            if pointer < end and start < pointer + width:
                raise ValueError("Boundary x8 overlaps an address argument")
        if start < stack_end + (8 if target["contextRegister"] == "x8" else 0):
            raise ValueError("Boundary x8 overlaps outgoing stack arguments")
        return start

    def result(self, shape, value, buffer=None):
        kind = shape["kind"]
        if kind == "void":
            return
        if kind == "record":
            record = shape["record"]
            if record["abi"] == "indirect":
                self.write(buffer, shape, value)
            elif record["abi"] == "scalar":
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

    def context_site(self, site):
        def pointer(address):
            return int.from_bytes(self.cpu.mem_read(address, 8), "little")

        actual = self.register_bits(site["contextRegister"])
        matches = []
        for choice in (site, *site.get("contexts", ())):
            klass = pointer(pointer(choice["metadataSlot"]) + 0x20)
            table = pointer(klass + 0xc0)
            slot = pointer(table + choice["rgctxSlot"] * 8)
            if slot and slot == actual and pointer(slot + 8) == choice["target"]:
                matches.append(choice)
        if len(matches) != 1:
            raise ValueError("Boundary entry lacks a unique inflated RGCTX MethodInfo")
        return matches[0]

    def entry(self, site):
        if site["mode"] == "class-rgctx":
            site = self.context_site(site)
        if "byAllocation" in site:
            heap = self.trace.heap
            latest = heap.last_object if heap is not None else None
            site = site["byAllocation"].get(str(latest[0])) if latest else None
            if site is None:
                raise ValueError("No delegate constructor for the actual allocation site")
        if "byCallback" in site:
            handle = self.register_bits("x2")
            matches = [item for slot, item in site["byCallback"].items()
                       if handle and int.from_bytes(self.cpu.mem_read(int(slot), 8), "little") == handle]
            if len(matches) != 1:
                raise ValueError("Ambiguous delegate MethodInfo at constructor join")
            site, = matches
        if site["mode"] in ("method-table", "shared-choice"):
            context = self.register_bits(site["contextRegister"])
            matches = [(int(slot), key) for slot, key in site["bySlot"].items()
                       if context and int.from_bytes(self.cpu.mem_read(int(slot), 8), "little") == context]
            if len(matches) != 1:
                raise ValueError("MethodInfo does not identify a unique guarded table slot")
            slot, key = matches[0]
            site = dict(site, key=key, metadataSlot=slot)
        if site["mode"] == "raise":
            address = self.register_bits("x0")
            heap = self.trace.heap
            if heap is None or address not in heap.instances:
                raise ValueError("Exception dispatch requires a known heap allocation")
            kind, _ = heap.instances[address]
            key = site["byType"].get(kind)
            if key is None or any(self.cpu.mem_read(address + 0x38, 16)):
                raise ValueError("Exception dispatch differs from its allocation or trace reset")
        else:
            key = site["key"]
        target = self.targets[key]
        if "hostAllocation" in site:
            heap = self.trace.heap
            if heap is None or heap.last_object != (site["hostAllocation"], self.register_bits("x0")):
                raise ValueError("Host constructor receiver differs from its allocation")
        if site.get("zeroContext") and self.register_bits(target["contextRegister"]):
            raise ValueError("Direct call has a nonzero MethodInfo")
        sp = self.cpu.reg_read(reg.UC_ARM64_REG_SP)
        if "stackEnum" in site:
            heap = self.trace.heap
            box = self.register_bits("x0")
            width = self.trace.plan["widths"][target["args"][0]["kind"]]
            if (heap is None or box != sp + site["stackOffset"] or box % 8
                    or not self.trace.stack <= sp <= box <= self.trace.entry_sp - 16 - width
                    or heap.plan["slots"].get(str(site["metadataSlot"]), {}).get("type") != site["stackEnum"]
                    or int.from_bytes(self.cpu.mem_read(box, 8), "little") != heap.classes[site["stackEnum"]]
                    or self.cpu.mem_read(box + 8, 8) != b"\xff" * 8):
                raise ValueError("Stack enum receiver differs from its registered class or private box")
        if site["mode"] == "vtable":
            name = target["contextRegister"]
            context = (int.from_bytes(self.cpu.mem_read(sp + self.stack_bytes(target), 8), "little")
                       if name == "x8" else self.register_bits(name))
            receiver = self.register_bits("x0")
            klass = int.from_bytes(self.cpu.mem_read(receiver, 8), "little")
            if "entries" in site:
                heap = self.trace.heap
                if "exceptionEntries" in site:
                    kind = self.exceptions.get(receiver, "").split(":")[-1]
                elif heap is not None:
                    kind = "string" if receiver in heap.strings else heap.instances.get(receiver, (None,))[0]
                    if kind is None and receiver in heap.type_objects.values():
                        kind = "System.Type"
                else:
                    kind = self.trace.object_specs.get(self.trace.object_names.get(receiver), {}).get("type")
                if site["entries"].get(kind) != self.cpu.reg_read(reg.UC_ARM64_REG_PC):
                    raise ValueError("Virtual call differs from the registered receiver implementation")
            slot = klass + site["vtableOffset"]
            expected = slot + 8
            if int.from_bytes(self.cpu.mem_read(slot, 8), "little") != self.cpu.reg_read(reg.UC_ARM64_REG_PC):
                raise ValueError("Boundary entry differs from the receiver slot")
            if not expected or context != expected:
                raise ValueError("Boundary entry has the wrong vtable MethodInfo")
        if site["mode"] == "type-test":
            heap = self.trace.heap
            if heap is None or "type" not in heap.plan["slots"].get(str(site["metadataSlot"]), {}):
                raise ValueError("Native type test requires a typed class slot")
            source = self.register_bits("x0")
        if site["mode"] == "diagnostic-throw":
            heap = self.trace.heap
            if (heap is None or str(site["metadataSlot"]) not in heap.plan["slots"]
                    or target["args"] and not self.register_bits("x0")):
                raise ValueError("Diagnostic throw lacks its metadata or source object")
        if site["mode"] == "delegate-ctor":
            heap = self.trace.heap
            receiver = self.register_bits("x0")
            if (heap is None or heap.last_object != (site["allocationPc"], receiver)
                    or (not site.get("unobservedMethodInfo") and self.register_bits("x3"))
                    or (site.get("nonnullTarget") and not self.register_bits("x1"))
                    or "metadataSlot" in site and heap.plan["slots"].get(
                        str(site["metadataSlot"]), {}).get("method") != site["callback"]):
                raise ValueError("Boundary entry lacks a fresh delegate or its constructor context")
            if "callbackOffset" in site:
                obj = self.register_bits("x1")
                klass = heap.classes[site["callbackOwner"]]
                if (not obj or int.from_bytes(self.cpu.mem_read(obj, 8), "little") != klass
                        or self.register_bits("x2") != klass + site["callbackOffset"] + 8):
                    raise ValueError("Delegate callback differs from its target vtable")
        elif site["mode"] == "interface":
            receiver, _ = self.interface_receiver(self.cpu.reg_read(X[0]))
            entry = self.entries.get((receiver, key))
            name = target["contextRegister"]
            context = (int.from_bytes(self.cpu.mem_read(sp + self.stack_bytes(target), 8), "little")
                       if name == "x8" else self.register_bits(name))
            if not entry or context != entry[1] + 8:
                raise ValueError("Interface receiver or MethodInfo differs from the lookup")
        if site["mode"] == "delegate":
            receiver = self.cpu.reg_read(X[0])
            name = self.trace.object_names.get(receiver)
            if (name is None or self.trace.object_specs[name].get("delegateEntry") != site["target"]
                    or self.register_bits(target["contextRegister"]) != receiver + 0x28):
                raise ValueError("Boundary entry has the wrong delegate or MethodInfo")
        if "contextRegister" in site and site["mode"] != "class-rgctx":
            slot = int.from_bytes(self.cpu.mem_read(site["metadataSlot"], 8), "little")
            if not slot or self.register_bits(site["contextRegister"]) != slot:
                raise ValueError("Boundary entry has the wrong shared MethodInfo context")
        self.pointers.clear()
        args = [self.read_argument(shape, sp) for shape in target["args"]]
        if site["mode"] == "libm":
            outputs = set()
            for arg, ptr in zip(target["args"], self.pointers, strict=True):
                if arg["direction"] == "out":
                    width = self.trace.plan["widths"][arg["kind"]]
                    if (not self.trace.stack <= sp <= ptr <= self.trace.entry_sp - width
                            or ptr % width or ptr in outputs):
                        raise ValueError("Invalid native math output slot")
                    outputs.add(ptr)
        self.events.append(dict(callee=key, args=args))
        if target["observe"]:
            return False
        buffer = self.result_buffer(target, sp)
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
            self.trace.raise_exception(outcome["exception"])
        else:
            for index in range(19):
                self.cpu.reg_write(X[index], POISON)
            for index in (*range(8), *range(16, 32)):
                self.cpu.reg_write(Q[index], POISON)
            self.cpu.reg_write(reg.UC_ARM64_REG_NZCV, 0)
            if site["mode"] == "type-test":
                self.cpu.reg_write(X[0], source if int(outcome["result"], 16) else 0)
            else:
                self.result(target["result"], outcome["result"], buffer)
            self.cpu.reg_write(reg.UC_ARM64_REG_PC, self.cpu.reg_read(X[30]))
        return True

    def runtime_event(self, key):
        """Record a boundary reached inside a modeled runtime helper.

        Returns False when the scripted outcome throws.
        """
        self.events.append(dict(callee=key, args=[]))
        index = self.calls[key]
        self.calls[key] += 1
        choices = self.outcomes[key]
        if index >= len(choices):
            raise ValueError(f"Too many calls at {key} for its planned outcomes")
        outcome = choices[index]
        for mutation in outcome["writes"]:
            if "staticOwner" in mutation:
                base = self.trace.heap.statics[mutation["staticOwner"]]
                field = mutation["shape"]
                self.write(base + field["offset"], field, mutation["value"])
                continue
            base, fields, _ = self.trace.objects[mutation["object"]]
            field = fields[mutation["field"]]
            self.write(base + field["offset"], field, mutation["value"])
        if outcome["exception"] is not None:
            self.trace.raise_exception(outcome["exception"])
            return False
        return True

    def finish(self):
        if self.expected is not None:
            raise ValueError("Native trace left a boundary branch without entering its target")
        return self.events
