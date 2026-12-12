"""Build bounded heap fixtures for differential tests of allocated values."""

import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .behavior_dispatch import checked_dispatch
from .global_memory import string_literal
from .layout import Gap, ReferenceVector, WIDTH


MAX_BYTES = 32768


class HeapCases:
    def __init__(self, cases, roots):
        self.cases = cases
        self.layout = cases.layout
        self.types = {}
        self.slots = {}
        self.flags = set()
        self.helpers = {}
        self.statics = {}
        self.vtables = {}
        self.owners = {}
        self.visited = set()
        self.pending = list(roots)
        self.decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)

    def name(self, kind):
        if isinstance(kind, int):
            if not self.layout.is_ref(kind):
                raise Gap("Heap fixture requires a scalar or nominal reference")
            return self.cases.type_name(kind)
        if isinstance(kind, ReferenceVector):
            if kind.rank != 1:
                raise Gap("Heap fixture requires a vector")
            return self.name(kind.element) + "[]"
        if kind not in WIDTH:
            raise Gap("Heap fixture requires a known scalar or reference")
        return kind

    def type(self, kind):
        name = self.name(kind)
        if name in self.types:
            return self.types[name]
        if isinstance(kind, ReferenceVector):
            width = 8 if self.layout.is_ref(kind.element) else WIDTH[kind.element]
            spec = dict(element=self.name(kind.element), width=width, size=32)
        elif isinstance(kind, int):
            address = self.layout.elf.pointer(self.layout.size_ptrs + kind * 8)
            elf = self.layout.elf
            size, = struct.unpack_from("<I", elf.data, elf.offset(address, 4))
            if not 16 <= size <= MAX_BYTES:
                raise Gap("Native object exceeds the fixture size")
            spec = dict(fields={}, size=size)
            self.owners[kind] = spec
        else:
            spec = dict(fields={}, size=16)
        self.types[name] = spec
        return spec

    def field_kind(self, field):
        if field.kind is None:
            return self.layout.signature_kind(self.layout.fields[field.index]["typeIndex"])
        return field.kind

    def field(self, field, spec):
        kind = self.field_kind(field)
        if self.layout.is_ref(kind):
            self.name(kind)
            kind = "reference"
        else:
            kind = self.cases.scalar(kind)
        width = 8 if kind == "reference" else WIDTH[kind]
        if field.offset < (0 if field.static else 16) or field.offset + width > spec["size"]:
            raise Gap("Heap fixture field is outside registered storage")
        fields = spec["fields"]
        if any(key != str(field.index) and field.offset < other["offset"] + other["width"]
               and other["offset"] < field.offset + width for key, other in fields.items()):
            raise Gap("Heap fixture fields overlap")
        fields[str(field.index)] = dict(name=field.name, offset=field.offset, kind=kind, width=width)
        if not field.static:
            fields[str(field.index)]["declaringType"] = self.cases.type_name(field.owner)

    def instance_field(self, index):
        owner = self.cases.field_owners.get(index)
        if owner is None or not self.layout.is_ref(owner):
            raise Gap("Heap fixture field has no nominal reference owner")
        field = next((f for f in self.layout.field_map(owner).values()
                      if f is not None and f.index == index), None)
        if field is None:
            raise Gap("Heap fixture field is outside the registered owner layout")
        return field

    def add_object(self, spec):
        if spec.get("kind") == "string":
            return
        storage = self.type(spec["owner"])
        for index in spec["fields"]:
            self.field(self.instance_field(int(index)), storage)

    def add(self, mid):
        row = self.cases.rows[mid]
        owner = row["typeIndex"]
        self.visited.add(mid)
        self.pending.extend(row.get("callees", ()))
        for flag, slots in row.get("metadataGuards", {}).items():
            flag = int(flag)
            if not self.layout.elf.zero_byte(flag):
                raise Gap("Heap fixture guard is not a zero-initialized byte")
            self.flags.add(flag)
            for slot in slots:
                _, tag, index = self.layout.globals.direct_slot(slot)
                if tag == 1:
                    kind = self.layout.signature_kind(index)
                    if self.layout.is_ref(kind):
                        self.type(kind)
                        self.slots[str(slot)] = dict(type=self.name(kind))
                elif tag == 5:
                    data = string_literal(self.layout, index).encode("utf-16-le")
                    if len(data) > MAX_BYTES - 22:
                        raise Gap("Heap fixture string exceeds its size limit")
                    self.slots[str(slot)] = dict(string=data.hex())
        records = self.cases.bindings.get(mid, {}).get("argumentRecords", {})
        argument_fields = {index for record in records.values() for index in record["fieldIndices"]}
        indices = {index for index in row.get("fields", ()) if index not in argument_fields
                   and not self.layout.bits[self.cases.field_owners[index]] & 2}
        for field in row.get("initializerFields", []):
            slot, index, offset = field["slot"], field["field"], field["offset"]
            _, tag, type_index = self.layout.globals.direct_slot(slot)
            if tag != 1 or self.layout.kind(type_index) != owner:
                raise Gap("Heap fixture static field has a different class slot")
            size, _ = self.layout.globals.static_layout(owner)
            if not 0 < size <= MAX_BYTES:
                raise Gap("Heap fixture static storage exceeds its size limit")
            name = self.cases.type_name(owner)
            self.slots[str(slot)] = dict(type=name)
            self.statics.setdefault(name, dict(size=size, fields={}))
            registered = self.layout.globals.scalar_static_field(owner, offset, initialization_proven=True)
            if registered.index != index or index not in indices:
                raise Gap("Heap fixture static field differs from its registration")
            self.field(registered, self.statics[name])
            indices.remove(index)
        for index in sorted(indices):
            field = self.instance_field(index)
            self.field(field, self.type(field.owner))
        for binding in row.get("callBindings", []):
            if binding.get("dispatch") == "exact-vtable":
                if not self.cases.boundary_mode:
                    raise Gap("Typed heap fixtures do not model virtual dispatch")
                owner, _, offset, address = checked_dispatch(self.cases, binding)
                self.type(owner)
                table = self.vtables.setdefault(self.name(owner), {})
                if table.setdefault(str(offset), address) != address:
                    raise Gap("Conflicting typed heap vtable entries")
            role = binding.get("runtime")
            if role not in ("objectNew", "arrayNew", "classInit"):
                continue
            pc = binding["pc"]
            if pc % 4 or not row["rva"] <= pc < row["rva"] + row["byteLength"]:
                raise Gap("Heap fixture helper call site is outside its MethodDef")
            elf = self.layout.elf
            start = elf.offset(pc, 4)
            code = tuple(self.decoder.disasm_lite(elf.data[start:start + 4], pc))
            if len(code) != 1 or code[0][2] not in ("b", "bl") or int(code[0][3][1:], 0) != binding["target"]:
                raise Gap("Heap fixture helper call does not match its native instruction")
            slot = binding["metadataSlot"]
            _, tag, index = self.layout.globals.direct_slot(slot)
            if tag != 1 or str(slot) not in self.slots:
                raise Gap("Heap fixture missing a proven initialized class slot")
            kind = self.layout.signature_kind(index)
            name = self.name(kind)
            if role == "arrayNew":
                if not isinstance(kind, ReferenceVector) or self.layout.type_name(kind) != binding["arrayType"]:
                    raise Gap("Heap fixture array type differs from its slot")
                count = binding["length"]
                if not 0 <= count <= (MAX_BYTES - 32) // self.type(kind)["width"]:
                    raise Gap("Heap fixture array exceeds its size limit")
            elif not self.layout.is_ref(kind) or kind != binding["typeIndex"]:
                raise Gap("Heap fixture class differs from its slot")
            entry = self.helpers.setdefault(str(binding["target"]), dict(role=role, types={}))
            if entry["role"] != role:
                raise Gap("Heap fixture has conflicting helper signatures")
            entry["types"].setdefault(name, [])
            if role == "arrayNew" and count not in entry["types"][name]:
                entry["types"][name].append(count)

    def plan(self):
        from .image import RuntimeFunctions
        from .runtime_class_init import is_init_wrapper

        while self.pending:
            mid = self.pending.pop()
            if mid not in self.visited:
                if len(self.visited) >= 256:
                    raise Gap("Heap fixture call closure is too large")
                self.add(mid)
        if not (self.helpers or self.statics):
            raise Gap("Heap fixture did not bind an allocation or static initialization")
        runtime = RuntimeFunctions(self.layout.elf)
        for address, helper in self.helpers.items():
            if helper["role"] == "classInit":
                matches = is_init_wrapper(runtime, int(address))
            else:
                matches = runtime.role(int(address)) == helper["role"]
            if not matches:
                raise Gap("Heap fixture helper differs from the native entry")
        if len(self.types) > 64 or len(self.slots) > 256 or len(self.flags) > 256:
            raise Gap("Heap fixture metadata exceeds its resource limit")
        # A projected derived receiver shares the proven base field offsets.
        own_fields = {owner: tuple(spec["fields"]) for owner, spec in self.owners.items()}
        for owner, storage in self.owners.items():
            for parent in self.cases.receiver_owners(owner) - {owner}:
                for index in own_fields.get(parent, ()):
                    self.field(self.instance_field(int(index)), storage)
        return dict(types=self.types, slots=self.slots, flags=sorted(self.flags),
                    helpers=self.helpers, statics=self.statics, vtables=self.vtables)
