"""Build bounded heap fixtures for differential tests of allocated values."""

import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from grea.recovery.code.il2cpp_arrays import PRIMITIVE_WIDTHS

from .behavior_evidence import call_kinds, metadata_guards, record_members
from .behavior_dispatch import checked_dispatch, checked_open_dispatch, concrete_entry, dispatch_witnesses
from .behavior_records import record_description
from .closed_values import closed_value
from .global_memory import string_literal
from .layout import ByReference, ClosedReference, Gap, ReferenceVector, WIDTH
from .runtime_allocations import vector_enum, vector_record
from .static_records import static_record


MAX_BYTES = 32768
# The backing allocator also enforces its 8 MiB per-sequence budget.
MAX_VECTOR_BYTES = 2 * 1024 * 1024


class HeapCases:
    def __init__(self, cases, roots):
        self.cases = cases
        self.layout = cases.layout
        self.inflated_bases = getattr(cases, "inflated_bases", ())
        self.types = {}
        self.slots = {}
        self.flags = set()
        self.helpers = {}
        self.store_runtime = None
        self.statics = {}
        self.vtables = {}
        self.virtual = {}
        self.receivers = set()
        self.payload_fields = set()
        self.owners = {}
        self.closed_classes = {}
        self.string_input = False
        self.visited = set()
        self.pending = list(roots)
        self.roots = set(self.pending)
        self.decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)

    def name(self, kind):
        if isinstance(kind, int):
            if not self.layout.is_ref(kind):
                raise Gap("Heap fixture requires a scalar or nominal reference")
            return self.cases.type_name(kind)
        if isinstance(kind, ReferenceVector):
            if kind.rank != 1:
                raise Gap("Heap fixture requires a vector")
            if isinstance(kind.element, int) and self.layout.bits[kind.element] & 3 == 1:
                # Naming a reference field never materializes its vector.
                # type() still checks the element ABI for actual allocations.
                self.layout.value_record(kind.element)
                return self.cases.type_name(kind.element) + "[]"
            if vector_enum(self.layout, kind.element) is not None:
                return self.cases.type_name(kind.element) + "[]"
            return self.name(kind.element) + "[]"
        if isinstance(kind, ClosedReference):
            # Allocated closed generics have only open members in the projection.
            if not self.layout.is_ref(kind):
                raise Gap("Heap fixture requires a nominal reference")
            return self.cases.namespace + "." + self.layout.type_name(kind)
        if kind not in WIDTH:
            raise Gap("Heap fixture requires a known scalar or reference")
        return kind

    def type(self, kind):
        name = self.name(kind)
        if name in self.types:
            return self.types[name]
        if isinstance(kind, ReferenceVector):
            record = vector_record(self.layout, kind.element)
            if record is not None:
                spec = dict(element=self.cases.type_name(kind.element), width=record.size, size=32,
                            record=record_description(self.layout, kind.element, in_memory=True))
            elif (scalar := vector_enum(self.layout, kind.element)) is not None:
                spec = dict(element=self.cases.type_name(kind.element), width=WIDTH[scalar], size=32)
            else:
                width = 8 if self.layout.is_ref(kind.element) else WIDTH[kind.element]
                spec = dict(element=self.name(kind.element), width=width, size=32)
                if self.layout.is_ref(kind.element):
                    spec["references"] = True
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
            if isinstance(kind, ClosedReference):
                self.closed_classes[kind] = spec
        self.types[name] = spec
        return spec

    def field_kind(self, field):
        if field.kind is None:
            return self.layout.signature_kind(self.layout.fields[field.index]["typeIndex"])
        return field.kind

    @property
    def projected_fields(self):
        if hasattr(self.cases, "projected_fields"):
            return self.cases.projected_fields
        return {i for row in self.cases.rows.values() for i in row.get("fields", ())}

    def field(self, field, spec, *, shared_receiver=False):
        kind = self.field_kind(field)
        record = None
        if (not field.static and self.cases.boundary_mode and
                (closed_value(self.layout, kind) or isinstance(kind, int) and self.layout.bits[kind] & 3 == 1)):
            record = record_description(self.layout, kind, in_memory=True,
                                        namespace=getattr(self.cases, "namespace", "GreaRecovered.Arm64"))
            if not set(record["fieldIndices"]) <= self.projected_fields:
                raise Gap("Heap fixture instance record has missing members")
            if any((field.offset + leaf["offset"]) % leaf["width"] for leaf in record["leaves"]):
                raise Gap("Misaligned heap record")
            kind = "record"
        elif (shared_receiver or field.static and static_record(self.layout, field)
                or not field.static and vector_record(self.layout, kind)):
            record = record_description(self.layout, kind, in_memory=True)
            kind = "record"
        elif not field.static and isinstance(kind, int) and self.layout.bits[kind] & 3 == 1:
            # A caller can copy a static record into a receiver. Snapshot
            # only complete, naturally aligned, pointer-free instances.
            record = record_description(self.layout, kind, in_memory=True)
            if (not set(record["fieldIndices"]) <= self.cases.projected_fields
                    or sum(leaf["width"] for leaf in record["leaves"]) != record["size"]
                    or any(leaf["kind"].startswith("ref:") or (field.offset + leaf["offset"]) % leaf["width"]
                           for leaf in record["leaves"])):
                raise Gap("Heap fixture requires a complete scalar instance record")
            kind = "record"
        elif self.layout.is_ref(kind):
            self.name(kind)
            kind = "reference"
        else:
            kind = self.cases.scalar(kind)
        width = record["size"] if record else 8 if kind == "reference" else WIDTH[kind]
        if field.offset < (0 if field.static else 16) or field.offset + width > spec["size"]:
            raise Gap("Heap fixture field is outside registered storage")
        fields = spec["fields"]
        if any(key != str(field.index) and field.offset < other["offset"] + other["width"]
               and other["offset"] < field.offset + width for key, other in fields.items()):
            raise Gap("Heap fixture fields overlap")
        fields[str(field.index)] = dict(name=field.name, offset=field.offset, kind=kind, width=width)
        if record:
            fields[str(field.index)]["record"] = record
        if not field.static:
            fields[str(field.index)]["declaringType"] = self.cases.type_name(field.owner)

    def allocated_fields(self, kind, indices):
        """Bind projected slots to this allocation's validated closed signature only."""
        from dataclasses import replace

        from .receiver_fields import closed_fields

        slots = closed_fields(self.layout, kind)
        members = {field.index: replace(field, kind=actual) for field, actual in slots.values()}
        if not indices <= members.keys():
            raise Gap("Heap fixture field lacks a closed allocation slot")
        if self.layout.bits[kind.definition] & 0xffc0 == 0xc00:
            size = self.layout.instance_layouts.instance(kind).size
        else:
            size = max((field.offset + WIDTH.get(field.kind, 8) for field in members.values()), default=16)
        if size > MAX_BYTES:
            raise Gap("Closed allocation exceeds the fixture size")
        storage = self.type(kind)
        storage["size"] = size
        for index in sorted(indices):
            self.field(members[index], storage)
            # HeapField uses DeclaredOnly on the actual closed runtime type.
            del storage["fields"][str(index)]["declaringType"]
        return {members[i].kind for i in indices if isinstance(members[i].kind, ClosedReference)
                and self.layout.is_ref(members[i].kind)}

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
        if spec.get("kind") == "object":
            self.type("object")
            return
        if "payloadSize" in spec:
            self.payload_fields.update(int(index) for path in spec["fields"] for index in path.split("."))
            return
        if spec.get("kind") == "string":
            self.string_input = True
            return
        if "boxedScalar" in spec:
            scalar = spec["boxedScalar"]
            width = WIDTH[scalar]
            self.type(scalar).update(size=16 + width, boxWidth=width, scalarElement=scalar)
            return
        if "recordElement" in spec:
            kind = ReferenceVector(spec["recordElement"])
            vector = self.type(kind)
            if (not set(vector["record"]["fieldIndices"]) <= self.projected_fields
                    or 32 + spec["length"] * vector["width"] > 4096):
                raise Gap("Record vector requires complete projected elements within its page")
            spec["heapType"] = self.name(kind)
            return
        if "scalarVector" in spec:
            kind = ReferenceVector(spec["scalarVector"])
            spec["heapType"] = self.name(kind)
            self.type(kind)
            return
        if "referenceElement" in spec:
            kind = ReferenceVector(spec["referenceElement"])
            spec["heapType"] = self.name(kind)
            vector = self.type(kind)
            if isinstance(kind.element, int):
                vector["elementBases"] = sorted(self.name(owner) for owner in self.cases.receiver_owners(kind.element)
                                                if self.layout.is_ref(owner))
            return
        if spec.get("boxed"):
            from .boxed_records import heap_record

            name, indices = heap_record(self, spec["owner"])
            if (name != spec["type"] or set(map(int, spec["fields"])) != indices
                    or not indices <= self.cases.projected_fields):
                raise Gap("Heap fixture requires all projected box fields")
            for key, field in spec["fields"].items():
                field["offset"] = self.types[name]["fields"][key]["offset"]
            return
        if "interfaceLookup" in spec:
            return
        if self.cases.boundary_mode and "signatureTypeIndex" in spec:
            from .delegate_dispatch import delegate_signature
            from .registered_fields import instance_size

            kind = self.layout.signature_kind(spec["signatureTypeIndex"])
            if isinstance(kind, ByReference):
                kind = kind.element
            if self.layout.signature_registration.delegate_invoke(kind) is None:
                spec["heapType"] = self.name(kind)
                self.allocated_fields(kind, set(map(int, spec["fields"])))
                return
            delegate_signature(self.layout, kind)
            size = instance_size(self.layout, self.layout.signature_registration.parent(kind.definition))
            if not 0x48 <= size <= MAX_BYTES:
                raise Gap("Delegate fixture has no proven base storage")
            spec["heapType"] = self.name(kind)
            self.type(kind)["size"] = size
            return
        self.receivers.add(spec["owner"])
        storage = self.type(spec["owner"])
        for index in spec["fields"]:
            self.bind_member(spec["owner"], int(index), storage)

    def bind_member(self, owner, index, storage):
        if self.cases.field_owners[index] in self.inflated_bases:
            name, field = self.cases.inflated_field(owner, index)
            self.field(field, storage)
            storage["fields"][str(index)]["declaringType"] = name
        else:
            self.field(self.instance_field(index), storage)

    def class_slot(self, row, slot, index):
        kind = self.layout.signature_kind(index)
        features = row.get("features", ())
        owner = kind.definition if isinstance(kind, ClosedReference) else kind
        if isinstance(owner, int) and self.layout.types[owner]["flags"] & 0x20:
            # Fixture interface classes are bound by the boundary runner. A type
            # test still needs the class identity even without a dispatch fixture.
            if isinstance(kind, int) and any(
                    c.get("metadataSlot") == slot and c.get("runtime") in ("IsInstance", "InvalidCastException")
                    for c in row.get("callBindings", ())):
                name = self.cases.type_name(kind)
                self.types.setdefault(name, dict(fields={}, size=16))
                self.slots[str(slot)] = dict(type=name)
            return
        if isinstance(kind, int) and not self.layout.is_ref(kind):
            # A value-type guard needs the class header alone. A proven
            # box binding will add the exact payload width below.
            name = self.cases.type_name(kind)
            self.types.setdefault(name, dict(fields={}, size=16))
        else:
            name = self.name(kind)
            spec = self.type(kind)
            if kind == "nint" and "framework-intptr-zero" in features:
                from .runtime_boxing import zero_storage

                zero_storage(self.layout, index)
                spec["zeroStorage"] = True
            elif kind == "string" and {"framework-string-empty", "string-class-test"} & set(features):
                from .runtime_string import empty_string_field

                empty_string_field(self.layout, index)
                if "framework-string-empty" in features:
                    spec["emptyString"] = True
                if "string-class-test" in features:
                    spec["classTest"] = True
        self.slots[str(slot)] = dict(type=name)

    def array_initializer(self, row, binding, index):
        from .array_initializers import initializer_blob, initializer_method

        slot, pc = binding["metadataSlot"], binding["pc"]
        mid, target = binding["methodIndex"], binding["target"]
        element, length = binding["element"], binding["length"]
        if type(element) not in (int, str) or type(element) is int and not 0 <= element < len(self.layout.types):
            raise Gap("Invalid array initializer enum type")
        scalar = vector_enum(self.layout, element) or element
        if (type(mid) is not int or not 0 <= mid < len(self.layout.methods)
                or not initializer_method(self.layout, self.layout.methods[mid])
                or self.layout.method_address(self.layout.methods[mid]) != target
                or scalar not in PRIMITIVE_WIDTHS or type(length) is not int or length <= 0
                or binding["allocationPc"] not in (pc - 16, pc - 24)
                or not any(call.get("runtime") == "arrayNew" and call["pc"] == binding["allocationPc"]
                           and call["length"] == length and call["arrayType"] == self.layout.type_name(element) + "[]"
                           for call in row["callBindings"])):
            raise Gap("Heap fixture lacks a matching vector allocation or initializer")
        blob = initializer_blob(self.layout, slot, index)
        if (binding["fieldRefIndex"] != index or binding["metadataFieldIndex"] != blob["metadataFieldIndex"]
                or binding["payloadSha256"] != blob["sha256"] or length * PRIMITIVE_WIDTHS[scalar] != blob["bytes"]):
            raise Gap("Heap fixture field payload differs from metadata")
        self.slots[str(slot)] = dict(field=index)
        helper = self.helpers.setdefault(str(target), dict(role="InitializeArray", sites={}))
        site = dict(slot=slot, kind=self.name(ReferenceVector(element)), length=length, data=blob["hex"],
                    allocationPc=binding["allocationPc"])
        if helper["role"] != "InitializeArray" or helper["sites"].setdefault(str(pc), site) != site:
            raise Gap("Conflicting heap fixture array initialization sites")

    def eager_initializer(self, evidence):
        owner = evidence["typeIndex"]
        item = self.layout.globals.eager_initializers.get(owner)
        if not item or item.evidence != evidence:
            raise Gap("Eager initializer differs from the registered startup walk")
        name = self.cases.type_name(owner)
        size, _ = self.layout.globals.static_layout(owner)
        spec = self.statics.setdefault(name, dict(size=size, fields={}))
        spec["eager"] = evidence
        self.flags.add(evidence["flag"])
        for slot in evidence["slots"]:
            self.slots[str(slot)] = dict(type=name)
        for field in item.fields:
            if field.static:
                self.field(field, spec)

    def add(self, mid):
        row = self.cases.rows[mid]
        owner = row["typeIndex"]
        self.visited.add(mid)
        eager = row.get("eagerInitializers", ())
        required = {owner for item in eager for owner in item.get("predecessors", ())}
        if (not required.issubset(item["typeIndex"] for item in eager)
                or any(item.get("dependencyOnly") and item["typeIndex"] not in required for item in eager)):
            raise Gap("Incomplete startup dependency evidence")
        for evidence in eager:
            self.eager_initializer(evidence)
        self.pending.extend(row.get("callees", ()))
        guarded = set()
        for flag, slots in metadata_guards(self.cases, row).items():
            flag = int(flag)
            if not self.layout.elf.zero_byte(flag):
                raise Gap("Heap fixture guard is not a zero-initialized byte")
            self.flags.add(flag)
            guarded.update(slots)
            for slot in slots:
                _, tag, index = self.layout.globals.direct_slot(slot)
                if tag == 1:
                    self.class_slot(row, slot, index)
                elif tag == 3 and {"delegate-allocation", "open-diagnostic-throw"}.intersection(row.get("features", ())):
                    self.slots[str(slot)] = dict(method=index)
                elif tag == 5:
                    data = string_literal(self.layout, index).encode("utf-16-le")
                    if len(data) > MAX_BYTES - 22:
                        raise Gap("Heap fixture string exceeds its size limit")
                    self.slots[str(slot)] = dict(string=data.hex())
        binding = self.cases.bindings.get(mid, {}) if mid in self.roots else {}
        records = binding.get("argumentRecords", {})
        argument_fields = {index for record in records.values() for index in record["fieldIndices"]}
        # Result members are already compared by the typed return fixture.
        # They are not separate nominal receiver objects on the heap.
        argument_fields.update(binding.get("resultRecord", {}).get("fieldIndices", ()))
        argument_fields.update(self.payload_fields)
        indices = {index for index in row.get("fields", ()) if index not in argument_fields
                   and not self.layout.bits[self.cases.field_owners[index]] & 2}
        if "record-vector-allocation" in row.get("features", ()):
            for call in row.get("callBindings", ()):
                if call.get("runtime") == "arrayNew":
                    _, _, index = self.layout.globals.direct_slot(call["metadataSlot"])
                    spec = self.type(self.layout.signature_kind(index))
                    indices.difference_update(spec.get("record", {}).get("fieldIndices", ()))
        for call in row.get("callBindings", ()):
            if call.get("runtime") == "box" and "boxField" in call:
                indices.discard(call["boxField"])  # Rebound against the boxed type below.
        statics = set()
        # Direct metadata resolution is rebound to its native call site
        # and the resolver's supported tags in the helper checks below.
        resolved = {b["metadataSlot"] for b in row.get("callBindings", ()) if b.get("runtime") == "resolveMetadata"}
        accesses = [(True, field) for field in row.get("initializerFields", ())]
        accesses.extend((False, field) for field in row.get("staticFields", ()))
        for own, field in accesses:
            slot, index, offset = field["slot"], field["field"], field["offset"]
            _, tag, type_index = self.layout.globals.direct_slot(slot)
            storage = self.cases.field_owners.get(index)
            kind = self.layout.signature_kind(type_index) if tag == 1 else None
            if (tag != 1 or storage is None or getattr(kind, "definition", kind) != storage
                    or (storage != owner if own else slot not in guarded and slot not in resolved)):
                raise Gap("Heap fixture static field has a different class slot")
            if isinstance(kind, ClosedReference):
                from .address_fixtures import object_type
                from .closed_statics import closed_slot

                if own or field.get("signatureTypeIndex") != type_index:
                    raise Gap("Heap fixture static field has a different closed class")
                guarded_init = any(b.get("runtime") == "classInit" and "classInitBoundary" in b
                                   and b.get("signatureTypeIndex") == type_index and b.get("metadataSlot") == slot
                                   for b in row.get("callBindings", ()))
                registered, _, _ = closed_slot(self.layout, kind, initialized=guarded_init)
                name, size = self.name(kind), 8
                spec = dict(size=size, fields={}, managedType=object_type(self.cases, kind))
            else:
                if "signatureTypeIndex" in field:
                    raise Gap("Heap fixture static field has a different closed class")
                size, _ = self.layout.globals.static_layout(storage)
                name = self.cases.type_name(storage)
                spec = dict(size=size, fields={})
                registered = self.layout.globals.static_field(storage, offset, initialization_proven=True,
                                                              own_initializer=own, read=True)
            if not 0 < size <= MAX_BYTES:
                raise Gap("Heap fixture static storage exceeds its size limit")
            self.slots[str(slot)] = dict(type=name)
            self.statics.setdefault(name, spec)
            if registered.index != index or registered.offset != offset or index not in indices:
                raise Gap("Heap fixture static field differs from its registration")
            shared = False
            if not own and "shared-static-receiver" in row.get("features", ()) and self.cases.boundary_mode:
                from .shared_records import static_getter_fields

                nested = static_getter_fields(self.layout, registered, row.get("callBindings", ()))
                statics.update(nested)
                shared = bool(nested)
            self.field(registered, self.statics[name], shared_receiver=shared)
            record = self.statics[name]["fields"][str(index)].get("record")
            if record:
                if not set(record["fieldIndices"]).issubset(row["fields"]):
                    raise Gap("Heap fixture static record has missing members")
                statics.update(record["fieldIndices"])
            statics.add(index)
        allocations = set()
        unboxed = set()
        for binding in row.get("callBindings", []):
            dispatch = binding.get("dispatch")
            if dispatch == "delegate-ctor" and "callbackSlot" in binding:
                # The constructor is direct. Its callback occupies the target object's vtable.
                callback = self.layout.methods[binding["callback"]]
                entry = dict(receiverType=binding["receiverType"], slot=binding["callbackSlot"],
                             method=callback["index"])
                if address := self.layout.method_address(callback):
                    entry["target"] = address  # An abstract declaration has no entry.
                dispatch = "open-vtable"
            else:
                entry = binding
            if dispatch in ("exact-vtable", "open-vtable"):
                if not self.cases.boundary_mode:
                    raise Gap("Typed heap fixtures do not model virtual dispatch")
                check = checked_open_dispatch if dispatch == "open-vtable" else checked_dispatch
                owner, _, offset, address = check(self.cases, entry)
                if dispatch == "open-vtable" and "pc" in entry:
                    self.virtual[entry["pc"], owner, offset] = entry
                    continue
                self.type(owner)
                table = self.vtables.setdefault(self.name(owner), {})
                if table.setdefault(str(offset), address) != address:
                    raise Gap("Conflicting typed heap vtable entries")
            role = binding.get("runtime")
            if role == "emptyArray":
                from .empty_array_receiver import bind_fixture

                bind_fixture(self, row, binding, guarded)
                continue
            if role not in ("objectNew", "arrayNew", "box", "unbox", "classInit", "resolveMetadata", "GetTypeFromHandle",
                            "InitializeArray", "arrayStoreCheck"):
                continue
            pc = binding["pc"]
            if pc % 4 or not row["rva"] <= pc < row["rva"] + row["byteLength"]:
                raise Gap("Heap fixture helper call site is outside its MethodDef")
            elf = self.layout.elf
            start = elf.offset(pc, 4)
            code = tuple(self.decoder.disasm_lite(elf.data[start:start + 4], pc))
            if len(code) != 1 or code[0][2] not in ("b", "bl") or int(code[0][3][1:], 0) != binding["target"]:
                raise Gap("Heap fixture helper call does not match its native instruction")
            if "classReadyPc" in binding or "classBranchPc" in binding:
                from .class_guard_join import check_ready_site

                check_ready_site(elf, self.decoder, row, binding)
            if role == "arrayStoreCheck":
                from .array_store_checks import bind_store_check
                from .image import RuntimeFunctions

                if self.store_runtime is None:
                    self.store_runtime = RuntimeFunctions(elf)
                bind_store_check(self, self.store_runtime, row, binding)
                continue
            slot = binding["metadataSlot"]
            _, tag, index = self.layout.globals.direct_slot(slot)
            if role == "InitializeArray":
                if code[0][2] != "bl" or tag != 4 or slot not in guarded:
                    raise Gap("Heap fixture requires a guarded FieldInfo call")
                self.array_initializer(row, binding, index)
                continue
            if role == "GetTypeFromHandle":
                from .global_lowering import framework_type, get_type_from_handle
                from .behavior_references import CLR

                index_method = binding.get("methodIndex")
                if type(index_method) is not int or not 0 <= index_method < len(self.layout.methods):
                    raise Gap("Invalid runtime type helper method index")
                method = self.layout.methods[index_method]
                if (not self.cases.boundary_mode or slot not in guarded or tag != 2
                        or self.layout.method_address(method) != binding["target"]
                        or not get_type_from_handle(self.layout, method)):
                    raise Gap("Unverified runtime type handle or registered helper")
                kind = self.layout.kind(index)
                name = framework_type(self.layout, kind)
                if name and name.startswith("global::"):
                    name = name.removeprefix("global::")
                elif isinstance(kind, int) and not name:
                    name = self.cases.type_name(kind)
                else:
                    primitive = CLR.get(name or kind)
                    if primitive is None:
                        raise Gap("Unsupported runtime type identity in heap fixture")
                    name = "System." + primitive
                self.slots[str(slot)] = dict(typeHandle=name)
                entry = self.helpers.setdefault(str(binding["target"]), dict(role=role, slots=[]))
                if entry["role"] != role:
                    raise Gap("Heap fixture has conflicting helper signatures")
                if binding.get("unusedMethodInfo"):
                    if not self.cases.unused_arguments.unused_method_info(binding["target"], 1):
                        raise Gap("Native type helper may observe its hidden context")
                    entry["unusedMethodInfo"] = True
                entry["slots"].append(slot)
                continue
            if role == "resolveMetadata":
                if tag == 1:
                    self.class_slot(row, slot, index)
                elif tag == 3:
                    self.slots[str(slot)] = dict(method=index)
                elif tag == 5:
                    data = string_literal(self.layout, index).encode("utf-16-le")
                    if len(data) > MAX_BYTES - 22:
                        raise Gap("Heap fixture string exceeds its size limit")
                    self.slots[str(slot)] = dict(string=data.hex())
                else:
                    raise Gap("Unsupported direct metadata resolver slot")
                entry = self.helpers.setdefault(str(binding["target"]), dict(role=role, slots={}))
                if entry["role"] != role or tag not in self.layout.globals.runtime.entry(binding["target"]):
                    raise Gap("Heap fixture metadata resolver lacks a matching registered tag")
                entry["slots"][str(slot)] = tag
                continue
            if "resolverPc" in binding and (role != "classInit" or binding["resolverPc"] != pc - 4
                    or not any(b.get("runtime") == "resolveMetadata" and b["metadataSlot"] == slot
                               and b["pc"] == pc - 4 for b in row["callBindings"])):
                raise Gap("Class initialization differs from its direct metadata resolver")
            if tag != 1 or str(slot) not in self.slots:
                raise Gap("Heap fixture missing a proven initialized class slot")
            from .runtime_boxing import initialization_kind

            kind = initialization_kind(self.layout, index) if role == "classInit" else self.layout.signature_kind(index)
            name = self.slots[str(slot)]["type"]
            if role == "objectNew" and isinstance(kind, int):
                self.receivers.add(kind)
            if role == "unbox" and "arrayPayloadBoundary" in binding:
                from .image import RuntimeFunctions
                from .scalar_unbox import bind_payload

                if self.store_runtime is None:
                    self.store_runtime = RuntimeFunctions(elf)
                key, scalar = bind_payload(self.layout, self.store_runtime, row, binding)
                if code[0][2] != "bl" or slot not in guarded:
                    raise Gap("Missing scalar unbox guard")
                self.type(scalar)
                self.type("string")["classTest"] = True
                self.types[name]["scalarElement"] = scalar
                entry = self.helpers.setdefault(str(binding["target"]), dict(role=role, sites={}))
                site = dict(scalar=scalar, boundary=key)
                if entry["role"] != role or entry["sites"].setdefault(str(pc + 4), site) != site:
                    raise Gap("Conflicting scalar unbox sites")
                continue
            if role == "unbox":
                from .boxed_records import heap_record

                if (code[0][2] != "bl" or kind != owner or binding["typeIndex"] != owner
                        or index != self.layout.types[owner]["byvalTypeIndex"] or binding["signatureTypeIndex"] != index
                        or slot not in guarded or "boxed-record-read" not in row.get("features", ())):
                    raise Gap("Heap fixture unbox differs from its registered class")
                registered, members = heap_record(self, owner)
                if registered != name or not members <= indices:
                    raise Gap("Heap fixture unbox requires complete record projection")
                unboxed.update(members)
                entry = self.helpers.setdefault(str(binding["target"]), dict(role=role, sites={}))
                if entry["role"] != role or entry["sites"].setdefault(str(pc + 4), name) != name:
                    raise Gap("Conflicting heap fixture unbox sites")
                continue
            if role == "box":
                from .runtime_boxing import box_payload

                trigger = "boxAllocationPc" in binding
                if trigger:
                    from .box_initialization import initializer
                    from .scalar_eh import unprotected
                    from .image import RuntimeFunctions

                    runtime = RuntimeFunctions(elf)
                    owner_id, _, site = initializer(self.layout, runtime, index)
                    if (binding["boxAllocationPc"] != site or binding.get("typeIndex") != owner_id
                            or code[0][2] != "bl" or row["rva"] in elf.exception_tables
                            and not unprotected(elf, row["rva"], row["byteLength"], pc)
                            or ("initializer" in binding) == ("classInitBoundary" in binding)):
                        raise Gap("Heap fixture differs from the box initialization site")
                elif "initializer" in binding or "classInitBoundary" in binding:
                    raise Gap("Heap fixture box lacks a proven initialization site")
                actual, scalar = box_payload(self.layout, index, identity_only=trigger)
                size = WIDTH[scalar]
                if (actual != kind or binding["signatureTypeIndex"] != index or binding["payload"] != scalar
                        or not 0 <= binding["stackOffset"] <= 65536 - size or binding["stackOffset"] % size):
                    raise Gap("Heap fixture box differs from its registered payload")
                member = self.layout.payload(kind) if isinstance(kind, int) and not self.layout.bits[kind] & 2 else None
                if (binding.get("boxField") != (member.index if member else None)
                        or member and member.index not in row["fields"]):
                    raise Gap("Heap fixture box differs from its registered field")
                if member:
                    self.types[name]["boxField"] = member.name
                self.types[name].update(size=16 + size, boxWidth=size)
                if not member:
                    self.types[name]["scalarElement"] = scalar
            elif role == "arrayNew":
                if not isinstance(kind, ReferenceVector) or self.layout.type_name(kind) != binding["arrayType"]:
                    raise Gap("Heap fixture array type differs from its slot")
                count = binding["length"]
                element = self.type(kind)
                budget = MAX_VECTOR_BYTES if element["element"] == "byte" else MAX_BYTES
                capacity = (budget - 32) // element["width"]
                if count is None:
                    maximum = binding.get("lengthMax")
                    if (code[0][2] != "bl" or type(maximum) is not int or not 0 <= maximum <= 0x7fffffff
                            or "dynamic-vector-length" not in row.get("features", ())):
                        raise Gap("Invalid heap fixture vector length bound")
                elif type(count) is not int or not 0 <= count <= capacity:
                    raise Gap("Heap fixture array exceeds its size limit")
                if "array-element-write" in row.get("features", ()) and (
                        "record" in self.types[name] or vector_enum(self.layout, kind.element)
                        or kind.element in WIDTH and not self.layout.is_ref(kind.element)):
                    self.types[name]["scalarWrites"] = True
            elif binding.get("eager"):
                if (role != "classInit" or binding["typeIndex"] != kind
                        or "eager" not in self.statics.get(name, {})):
                    raise Gap("Heap fixture class differs from its eager initialization")
            elif "classInitBoundary" in binding and isinstance(kind, int):
                if (binding["signatureTypeIndex"] != index or binding["typeIndex"] != kind
                        or role == "objectNew" and not self.layout.is_ref(kind)):
                    raise Gap("Heap fixture class initializer differs from its slot")
            elif "delegateCtorPc" in binding:
                from .delegate_construction import constructor_at

                if (not self.cases.boundary_mode or role != "objectNew" or binding["signatureTypeIndex"] != index
                        or not any(call.get("allocationPc") == pc and constructor_at(binding, call.get("pc"))
                                   and call.get("dispatch") == "delegate-ctor" for call in row["callBindings"])):
                    raise Gap("Heap fixture lacks a matching delegate constructor")
            elif "signatureTypeIndex" in binding:
                if binding["signatureTypeIndex"] != index or not isinstance(kind, ClosedReference):
                    raise Gap("Heap fixture class differs from its slot")
                self.type(kind)
                if role == "objectNew":
                    allocations.add(kind)
            elif (kind != binding["typeIndex"] or not self.layout.is_ref(kind) and not (
                    role == "classInit" and "initializer" in binding and isinstance(kind, int)
                    and self.layout.bits[kind] & 3 == 1)):
                raise Gap("Heap fixture class differs from its slot")
            entry = self.helpers.setdefault(str(binding["target"]), dict(role=role, types={}))
            if entry["role"] != role:
                raise Gap("Heap fixture has conflicting helper signatures")
            entry["types"].setdefault(name, [])
            if "initializer" in binding:
                from .runtime_class_init import class_initializer

                ctor = class_initializer(self.layout, binding["typeIndex"] if role == "box" else kind)
                address = self.layout.method_address(ctor) if ctor else None
                if ctor is None or ctor["index"] != binding["initializer"] or binding["initializer"] not in self.cases.rows:
                    raise Gap("Heap fixture class initializer differs from its registration")
                # Native Runtime::ClassInit executes this generated .cctor body.
                self.pending.append(binding["initializer"])
                inits = entry.setdefault("initializers", {})
                if inits.setdefault(name, address) != address:
                    raise Gap("Conflicting heap fixture class initializers")
            if "classInitBoundary" in binding:
                if not self.cases.boundary_mode:
                    raise Gap("Open class initialization requires --boundary")
                entry.setdefault("concreteClassInit", {})[name] = True
                inits = entry.setdefault("classInit", {})
                if inits.setdefault(name, binding["classInitBoundary"]) != binding["classInitBoundary"]:
                    raise Gap("Conflicting class initialization boundaries")
            if role == "box":
                # Joined arms may reach one box call with different private slots.
                offsets = entry.setdefault("spills", {}).setdefault(str(pc + 4), {}).setdefault(name, [])
                if binding["stackOffset"] not in offsets:
                    offsets.append(binding["stackOffset"])
            if role == "arrayNew":
                if count is None:
                    ranges = entry.setdefault("lengthBounds", {}).setdefault(str(pc + 4), {})
                    ranges[name] = max(ranges.get(name, 0), min(maximum, capacity))
                    if "overflowPc" in binding:
                        from .image import RuntimeFunctions
                        from .vector_overflow import overflow_escapes, overflow_site

                        if self.store_runtime is None:
                            self.store_runtime = RuntimeFunctions(elf)
                        if (maximum != 0x7fffffff or "checked-vector-length" not in row["features"]
                                or not overflow_escapes(elf, row["rva"], row["byteLength"], pc)
                                or type(binding["overflowPc"]) is not int
                                or binding["overflowPc"] != overflow_site(self.store_runtime, binding["target"])):
                            raise Gap("Unverified native vector overflow site")
                        entry.setdefault("overflowSites", {}).setdefault(str(pc + 4), {})[name] = binding["overflowPc"]
                else:
                    if count not in entry["types"][name]:
                        entry["types"][name].append(count)
                    if code[0][2] == "bl":
                        site = entry.setdefault("lengths", {}).setdefault(str(pc + 4), {})
                        site.setdefault(name, []).append(count)

        # An existing closed receiver can come from a projected field or
        # parameter instead of an allocation in this method. Rebind every
        # matching instantiation independently, never use generic zero offsets.
        if "closed-receiver-field" in row.get("features", ()):
            method = self.layout.methods[mid]
            kinds = [kind for kind, _ in self.layout.parameters(method, self.layout.signature_kind)]
            for index in indices:
                if self.layout.types[self.cases.field_owners[index]]["genericContainerIndex"] < 0:
                    kinds.append(self.layout.signature_kind(self.layout.fields[index]["typeIndex"]))
            if any(self.cases.field_owners[i] in self.inflated_bases or
                   self.layout.types[self.cases.field_owners[i]]["genericContainerIndex"] >= 0
                   for i in indices - statics):
                kinds.extend(call_kinds(self.cases, row))
            allocations.update(kind for kind in kinds if isinstance(kind, ClosedReference) and self.layout.is_ref(kind))
        bound = unboxed
        if "shared-field-address" in row.get("features", ()) and self.cases.boundary_mode:
            from .behavior_payloads import returned_members

            bound.update(returned_members(self, row))
        # Follow selected closed fields only, e.g. Container<T>.head -> Node<T>.
        # Rebind each construction, including different arguments of the same owner.
        pending = sorted(allocations, key=self.name, reverse=True)
        visited = set()
        while pending:
            kind = pending.pop()
            if kind in visited:
                continue
            if len(visited) >= 64:
                raise Gap("Too many closed allocation types")
            visited.add(kind)
            selected = {index for index in indices - statics if self.cases.field_owners.get(index) == kind.definition}
            if selected:
                nested = self.allocated_fields(kind, selected)
                pending.extend(sorted(nested - visited, key=self.name, reverse=True))
                bound.update(selected)
        # Visit object fields before their embedded value members. A member
        # is accounted for only by a complete, aligned scalar record snapshot.
        embedded = set()
        for index in sorted(indices - statics - bound):
            if not self.layout.is_ref(self.cases.field_owners[index]):
                continue
            declaring = self.cases.field_owners[index]
            if declaring in self.inflated_bases:
                owner = row["typeIndex"]
                if declaring not in self.cases.receiver_owners(owner):
                    # A closed edge can also belong to a generic intermediate
                    # class. Only a concrete leaf can own instance storage.
                    params = self.layout.parameters(self.layout.methods[mid], self.layout.signature_kind)
                    owners = {kind for kind, _ in params if isinstance(kind, int) and self.layout.is_ref(kind)
                              and declaring in self.cases.receiver_owners(kind)}
                    children = {child for child, _ in row.get("closedReceiverBases", ())
                                if self.layout.types[child]["genericContainerIndex"] < 0
                                and declaring in self.cases.receiver_owners(child)}
                    if not owners and children and self.cases.boundary_mode:
                        # Independent fields/allocations can use several closed
                        # constructions. Snapshot each one on its own class.
                        for child in sorted(children):
                            self.bind_member(child, index, self.type(child))
                        continue
                    if len(owners) != 1 or not owners <= children:
                        raise Gap("Heap fixture needs a concrete receiver for an inflated member")
                    owner, = owners
                self.bind_member(owner, index, self.type(owner))
                continue
            field = self.instance_field(index)
            storage = self.type(field.owner)
            self.field(field, storage)
            record = storage["fields"][str(index)].get("record")
            if record:
                if not set(record["fieldIndices"]).issubset(self.projected_fields):
                    raise Gap("Heap fixture instance record has missing members")
                embedded.update(record["fieldIndices"])
        remaining = indices - statics - bound - embedded
        members = {i for i in remaining if not self.layout.is_ref(self.cases.field_owners[i])}
        if members and self.cases.boundary_mode and row.get("methodIndex") == mid:
            members -= self.value_members(mid, row)
            from .behavior_records import cleanup_record_fields

            members -= cleanup_record_fields(self.cases, row)
        if members:
            raise Gap("Heap fixture field has no nominal reference owner")

    def value_members(self, mid, row):
        """Account for private ABI records, never as independent heap objects."""
        layout = self.layout
        method = layout.methods[mid]
        if method["declaringType"] != row["typeIndex"] or layout.method_address(method) != row["rva"]:
            raise Gap("Unverified heap closure MethodDef")
        kinds = []
        if mid not in self.roots or isinstance(self.cases.bindings.get(mid, {}).get("result"), dict):
            kinds.append(layout.signature_kind(method["returnTypeIndex"]))
        if mid not in self.roots:
            kinds.extend(kind for kind, _ in layout.parameters(method, layout.signature_kind))
            if not method["flags"] & 16:
                kinds.append(method["declaringType"])
        for call in row.get("callBindings", ()):
            if call.get("dispatch") == "open-framework" and "scalar-framework-receiver" in row.get("features", ()):
                from .framework_receivers import framework_signature

                target = layout.methods[call["method"]]
                framework_signature(layout, target, call["target"])
                if not layout.is_ref(target["declaringType"]):
                    kinds.append(target["declaringType"])
            if call.get("dispatch") == "open-interface" and "signatureTypeIndex" in call:
                from .interface_dispatch import closed_signature, declaration

                source = layout.signature_kind(call["signatureTypeIndex"])
                target = declaration(layout, source, call["slot"])
                if target["index"] != call["method"]:
                    raise Gap("Unverified interface record signature")
                params, result = closed_signature(layout, source, target)
                kinds.append(result)
                kinds.extend(kind for kind, _ in params)
            if call.get("dispatch") == "open-delegate":
                from .delegate_dispatch import delegate_signature

                target, parameters, result = delegate_signature(layout, layout.signature_kind(call["signatureTypeIndex"]))
                if target["index"] != call["method"]:
                    raise Gap("Unverified delegate record signature")
                kinds.extend(parameters)
                kinds.append(result)
            if call.get("stackReceiver"):
                target = layout.methods[call["method"]]
                if target["flags"] & 16 or layout.method_address(target) != call["target"]:
                    raise Gap("Unverified private value receiver")
                kinds.append(target["declaringType"])
        kinds.extend(call_kinds(self.cases, row))
        features = row.get("features", ())
        if "array-record-element" in features:
            kinds.extend(kind for kind, _ in layout.parameters(method, layout.signature_kind))
            for index in row.get("fields", ()):
                if self.layout.is_ref(self.cases.field_owners[index]):
                    try:
                        vector = layout.signature_kind(layout.fields[index]["typeIndex"])
                        if isinstance(vector, ReferenceVector):
                            kinds.append(vector)
                    except Gap:
                        continue  # Unresolved fields cannot justify a record.
            kinds.extend(kind.element for kind in tuple(kinds)
                         if isinstance(kind, ReferenceVector) and kind.rank == 1)
        return record_members(self.cases, kinds)

    def plan(self):
        from .behavior_boundary import MAX_METHODS
        from .image import RuntimeFunctions
        from .runtime_class_init import is_init_wrapper

        while self.pending:
            mid = self.pending.pop()
            if mid not in self.visited:
                if len(self.visited) >= MAX_METHODS:
                    raise Gap("Heap fixture call closure is too large")
                self.add(mid)
        virtual_entries = {}
        witnesses = dispatch_witnesses(self.cases, self.visited, self.receivers)
        for entry in self.virtual.values():
            if entry.get("typeReceiver"):
                from .type_dispatch import runtime_entry

                _, _, offset, _ = checked_open_dispatch(self.cases, entry)
                address = runtime_entry(self.layout, entry)
                table = self.vtables.setdefault("System.Type", {})
                if table.setdefault(str(offset), address) != address:
                    raise Gap("Conflicting System.Type fixture slots")
                virtual_entries.setdefault(str(entry["pc"]), {})[entry["openBoundary"]] = {"System.Type": address}
                continue
            if entry.get("stringReceiver"):
                self.type("string")["classTest"] = True
                receivers = ("string",)
            else:
                receivers = sorted(self.receivers)
            for actual in receivers:
                if actual != "string" and entry["receiverType"] not in self.cases.receiver_owners(actual):
                    continue
                witness = witnesses.get(actual)
                offset, address = (concrete_entry(self.cases, entry, actual) if witness is None else
                                   concrete_entry(self.cases, entry, witness, projected=actual))
                if witness is not None:
                    self.type(actual)["dispatchWitness"] = witness
                virtual_entries.setdefault(str(entry["pc"]), {}).setdefault(entry["openBoundary"], {})[
                    self.name(actual)] = address
                table = self.vtables.setdefault(self.name(actual), {})
                if not address or table.setdefault(str(offset), address) != address:
                    raise Gap("Missing or conflicting concrete heap vtable entry")
        class_tests = any("class-hierarchy-test" in self.cases.rows[mid].get("features", ())
                          for mid in self.visited)
        if class_tests:
            from .receiver_classes import hierarchy

            for owner, spec in (self.owners | self.closed_classes).items():
                spec["hierarchy"] = [self.name(kind) for kind in hierarchy(self.layout, owner)]
            # A boundary returning object can return an existing CLR string.
            # Its native header must then support the same depth lookup.
            if self.string_input or any("string" in slot for slot in self.slots.values()):
                from .runtime_string import empty_string_field

                owners = [tid for tid, name in self.layout.names.items() if name == ("System", "String")
                          and self.layout.assembly[tid] in ("mscorlib", "System.Private.CoreLib")]
                if len(owners) != 1:
                    raise Gap("unproven framework string class")
                owner, = owners
                empty_string_field(self.layout, self.layout.types[owner]["byvalTypeIndex"])
                if hierarchy(self.layout, owner) != ("object", owner):
                    raise Gap("unproven registered class hierarchy")
                self.type("string").update(classTest=True, hierarchy=["object", "string"])
        exact_tests = any("exact-class-test" in self.cases.rows[mid].get("features", ())
                          for mid in self.visited)
        if not (self.cases.boundary_mode and (self.payload_fields or any(spec.get("fields") for spec in self.types.values()))
                or class_tests or exact_tests or self.helpers or self.statics or self.types.get("string", {}).get("emptyString")
                or self.types.get("nint", {}).get("zeroStorage")
                or any({"open-diagnostic-throw", "open-runtime-type-test", "stack-enum-receiver",
                        "open-interface-invocation"} & set(self.cases.rows[mid].get("features", ()))
                       for mid in self.visited)
                or any("string" in slot or "emptyArray" in slot for slot in self.slots.values())):
            raise Gap("Heap fixture did not bind an allocation, static storage or string literal")
        runtime = RuntimeFunctions(self.layout.elf)
        for address, helper in self.helpers.items():
            if helper["role"] in ("resolveMetadata", "GetTypeFromHandle", "InitializeArray",
                                  "arrayStoreCheck", "arrayStoreMismatch"):
                continue  # Rebound to each slot tag in add().
            if helper["role"] == "classInit":
                matches = is_init_wrapper(runtime, int(address))
            else:
                matches = runtime.role(int(address)) == helper["role"]
            if not matches:
                raise Gap("Heap fixture helper differs from the native entry")
        if len(self.types) > 256 or len(self.slots) > 256 or len(self.flags) > 256:
            raise Gap("Heap fixture metadata exceeds its resource limit")
        # A projected derived receiver shares the proven base field offsets.
        own_fields = {owner: tuple(spec["fields"]) for owner, spec in self.owners.items()}
        store_checks = any(helper["role"] == "arrayStoreCheck" for helper in self.helpers.values())
        for owner, storage in self.owners.items():
            parents = self.cases.receiver_owners(owner) - {owner}
            if store_checks and parents:
                storage["storeBases"] = sorted(self.name(p) for p in parents if self.layout.is_ref(p))
            for parent in parents:
                for index in own_fields.get(parent, ()):
                    self.bind_member(owner, int(index), storage)
        return dict(types=self.types, slots=self.slots, flags=sorted(self.flags),
                    helpers=self.helpers, statics=self.statics, vtables=self.vtables, virtualEntries=virtual_entries)
