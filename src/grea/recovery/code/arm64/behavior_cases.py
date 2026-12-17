"""Bind differential cases to the exact MethodDefs and native field layouts."""

from collections import Counter, defaultdict
from functools import cached_property
import json
import random
import re
import struct

from grea.recovery.io import sha
from .behavior_dispatch import dispatch_witnesses, fixture_dispatch
from .behavior_records import bank_size, record_description
from .behavior_roots import inline_record, root_arguments, root_references
from .address_fixtures import FIELD_PATH, abi_kind, check_closure, fixture_fields, fixture_value, object_type, register_counts
from .behavior_references import reference_kind, reference_object, reference_value
from .global_memory import string_literal
from .indirect_dispatch import object_parent
from .layout import ByReference, ClosedReference, Gap, ReferenceVector, WIDTH, method_name
from .registered_fields import field_parent

SCALARS = {name: width for name, width in WIDTH.items() if name not in ("object", "string")}
MAX_STEPS = 100_000
MAX_OBJECTS = 32
OBJECT_BYTES = 4096


def _bits(value, kind):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{1,16}", value):
        raise ValueError("Expected raw scalar bits as a lowercase hexadecimal string")
    number = int(value, 16)
    if number >= 1 << (8 * SCALARS[kind]) or kind == "bool" and number > 1:
        raise ValueError(f"Bit pattern does not fit {kind}: {value}")
    return f"{number:x}"


def _generated_rows(ledger):
    rows = {}
    with ledger.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["status"] == "generated" or (row["status"] == "native-no-op" and
                                                  "noop-tail-chain" in row.get("features", ())):
                mid = row["methodIndex"]
                if type(mid) is not int or mid in rows:
                    raise ValueError("Invalid or duplicate generated MethodDef in ledger")
                rows[mid] = row
    return rows


class Cases:
    heap_field_snapshots = True
    inline_heap_records = True
    heap_payloads = True

    def __init__(self, layout, ledger, namespace):
        self.layout = layout
        self.rows = _generated_rows(ledger)
        self.namespace = namespace
        self.bindings = {}
        self._replayed_guards = {}
        self.projected_fields = {index for row in self.rows.values() for index in row.get("fields", ())}
        self.address_fixtures = False
        self.boundary_mode = False
        self.enum_fields = {index for tid, definition in enumerate(layout.types) if layout.bits[tid] & 2
                            for index in range(definition["fieldStart"], definition["fieldStart"] + definition["fieldCount"])}
        self.receiver_bases = {}
        self.inflated_bases = set()
        for row in self.rows.values():
            for child, parent in row.get("receiverBases", ()):
                registered = layout.kind(layout.types[child]["parentTypeIndex"])
                if registered == "object":
                    registered = object_parent(layout, child)
                if (not layout.is_ref(child) or not layout.is_ref(parent) or registered != parent
                        or self.receiver_bases.setdefault(child, parent) != parent):
                    raise ValueError("Recovery ledger does not bind to registered receiver ancestry")

            if "inherited-through-generic-base" in row.get("features", ()):
                for child, name in row.get("closedReceiverBases", ()):
                    base = field_parent(layout, child)
                    if (not isinstance(base, ClosedReference) or not layout.is_ref(base)
                            or layout.type_name(base) != name
                            or self.receiver_bases.setdefault(child, base.definition) != base.definition):
                        raise ValueError("Recovery ledger does not bind to registered generic ancestry")
                    if "inflated-base-field" in row["features"]:
                        self.inflated_bases.add(base.definition)

    @cached_property
    def field_owners(self):
        return {index: tid for tid, definition in enumerate(self.layout.types)
                for index in range(definition["fieldStart"], definition["fieldStart"] + definition["fieldCount"])}

    def type_name(self, owner):
        return self.namespace + "." + self.layout.type_name(owner)

    def receiver_owners(self, owner):
        owners = {owner}
        while owner in self.receiver_bases:
            owner = self.receiver_bases[owner]
            if owner in owners:
                raise ValueError("Cyclic projected receiver ancestry")
            owners.add(owner)
        return {tid for tid in owners if tid == owner or tid in self.inflated_bases
                or self.layout.types[tid]["genericContainerIndex"] < 0}

    def inflated_field(self, owner, index):
        declaring = self.field_owners[index]
        if declaring not in self.inflated_bases or declaring not in self.receiver_owners(owner):
            raise Gap("Unbound generic fixture ancestry")
        base, field = self.layout.instance_layouts.field(owner, index=index)
        if field.owner != declaring or index not in self.projected_fields:
            raise Gap("Unbound generic fixture member")
        return object_type(self, base), field

    @cached_property
    def unused_arguments(self):
        from .corpus import call_targets
        from .image import RuntimeFunctions
        from .unused_arguments import UnusedArguments

        targets, _ = call_targets(self.layout, self.layout.elf)
        return UnusedArguments(self.layout, targets, RuntimeFunctions(self.layout.elf))

    def scalar(self, kind, *, result=False):
        if isinstance(kind, int) and self.layout.bits[kind] & 2:
            kind = self.layout.scalar(kind)
        if kind in SCALARS or result and kind == "void":
            return kind
        raise Gap("Differential execution requires primitive scalars or scalar enums")

    def operand_kind(self, kind):
        if kind == ByReference("int", "ref"):
            return "ref-int"
        if self.layout.is_ref(kind):
            if self.boundary_mode and (name := object_type(self, kind)):
                return "ref:" + name
            return reference_kind(self.layout, kind, self.namespace)
        return self.scalar(kind)

    def reference_value(self, value, kind, objects):
        if value == "null" and value not in objects:
            value = None
        elif isinstance(value, str) and value.startswith("@"):
            value = value[1:]
        return reference_value(self, objects, value, kind)

    def boundary_value(self, value, kind, objects, record=None):
        if kind == "record":
            leaves = record["leaves"]
            if not isinstance(value, dict) or value.keys() != {leaf["key"] for leaf in leaves}:
                raise ValueError("Expected a fixture value for each registered record field path")
            return {leaf["key"]: self.boundary_value(value[leaf["key"]], leaf["kind"], objects) for leaf in leaves}
        if kind.startswith("ref:"):
            return self.reference_value(value, kind, objects)
        return _bits(value, "int" if kind == "ref-int" else kind)

    def fixture_value(self, value, kind, objects, record=None):
        if self.address_fixtures and kind != "record":
            if (kind == "ref:System.Object" and isinstance(value, dict) and value.keys() == {"object"}
                    and isinstance(value["object"], str)):
                return reference_value(self, objects, value["object"], kind)
            return fixture_value(kind, value, objects, _bits)
        return self.boundary_value(value, kind, objects, record)

    def fields(self, owner, indices):
        if not indices:
            return {}
        fields = {field.index: field for tid in self.receiver_owners(owner) if tid not in self.inflated_bases
                  for field in self.layout.field_map(tid).values() if field is not None}
        result = {}
        occupied = set()
        for index in sorted(indices):
            field = fields.get(index)
            declaring = None
            if self.field_owners.get(index) in self.inflated_bases:
                declaring, field = self.inflated_field(owner, index)
            if field is None:
                raise Gap(f"FieldDef {index} does not have an unaliased receiver instance slot")
            registered = field.kind
            if registered is None:
                registered = self.layout.signature_kind(self.layout.fields[index]["typeIndex"])
            record = record_description(self.layout, registered, in_memory=True,
                                        projected=self.projected_fields, namespace=self.namespace)
            kind = "record" if record else self.operand_kind(registered)
            width = record["size"] if record else SCALARS.get(kind, 8)
            addresses = set(range(field.offset, field.offset + width))
            if field.offset < 0 or not addresses or max(addresses) >= OBJECT_BYTES or occupied & addresses:
                raise Gap(f"FieldDef {index} has an overlapping or out-of-bounds receiver slot")
            occupied.update(addresses)
            result[str(index)] = dict(name=field.name, kind=kind, offset=field.offset)
            if field.owner != owner:
                result[str(index)]["declaringType"] = declaring or self.type_name(field.owner)
            if record:
                result[str(index)]["record"] = record
            elif kind.startswith("ref:") and (isinstance(registered, int) or registered == "object"):
                result[str(index)]["referenceType"] = registered
        return result

    def bind(self, mid, *, heap=False):
        if self.rows.get(mid, {}).get("closure") == "open" and not self.boundary_mode:
            raise ValueError(f"MethodDef {mid} requires --boundary")
        if mid not in self.bindings:
            self.bindings[mid] = self._bind_method(mid, heap=heap)
        binding = self.bindings[mid]
        if not (heap or self.address_fixtures) and "fields" not in binding:
            self._bind_fields(binding, self.rows[mid])
        return binding

    def _bind_method(self, mid, *, heap=False):
        if type(mid) is not int or not 0 <= mid < len(self.layout.methods) or mid not in self.rows:
            raise ValueError(f"MethodDef {mid} has no generated body in this run")
        layout = self.layout
        row, method = self.rows[mid], layout.methods[mid]
        noop = row["status"] == "native-no-op"
        owner = method["declaringType"]
        address = layout.method_address(method)
        extent = layout.elf.extents.get(address)
        expected = (row["fileOffset"], row["byteLength"])
        if (extent != expected or row["rva"] != address or row["typeIndex"] != owner
                or row["assembly"] != layout.assembly[owner] or row["token"] != method["token"]
                or not noop and (row["generatedMethod"] != method_name(method) or row["generatedType"] != layout.type_name(owner))
                or row["bodySha256"] != sha(layout.elf.data[expected[0]:sum(expected)])):
            raise ValueError(f"Recovery ledger does not bind to native MethodDef {mid}")
        from .registered_pointers import pointer_buffers

        parameters = list(layout.parameters(method, layout.signature_kind))
        buffers = pointer_buffers(layout, row, method, parameters)
        definitions = [ReferenceVector(buffers[str(i)]["element"]) if str(i) in buffers else kind
                       for i, (kind, _) in enumerate(parameters)]
        records, args = {}, []
        for i, kind in enumerate(definitions):
            record = (inline_record(self, kind, heap=heap) if self.address_fixtures else
                      record_description(layout, kind, namespace=self.namespace))
            if record:
                records[str(i)] = record
                args.append("record")
            else:
                args.append(abi_kind(self, kind) if self.address_fixtures else self.operand_kind(kind))
        kind = layout.signature_kind(method["returnTypeIndex"])
        if not self.address_fixtures or "shared-field-address" in row.get("features", ()):
            result_record = record_description(layout, kind, namespace=self.namespace)
        else:
            result_record = inline_record(self, kind, result=True)
        if result_record is not None:
            result = "record"
        elif kind == "string" and {"metadata-string", "framework-string-empty"}.intersection(row.get("features", ())):
            result = "string"
        elif self.address_fixtures:
            result = abi_kind(self, kind, result=True)
        else:
            result = "void" if kind == "void" else self.operand_kind(kind)
        instance = not method["flags"] & 16
        if instance and layout.bits[owner] & 0x10000:
            raise Gap("Stack-only receivers cannot be boxed for reflection")
        if self.address_fixtures:
            gp, fp = register_counts(args, records)
            # A spilled aggregate moves entirely to the stack. Count all lanes
            # in a spilling bank as a conservative upper bound on stack usage.
            overflow = (fp if fp > 8 else 0) + (gp + instance if gp + instance > 8 else 0)
        else:
            gp, fp, overflow = int(instance), 0, 0
            for i, arg in enumerate(args):
                record = records.get(str(i))
                ng, nf = bank_size(arg, record)
                if gp + ng > 8 or fp + nf > 8:
                    if record and record["abi"] == "indirect":
                        raise Gap("Differential indirect argument needs an address register")
                    overflow += (record["size"] + 7) // 8 if record else 1
                gp, fp = min(8, gp + ng), min(8, fp + nf)
        if overflow > 64:
            raise Gap(f"MethodDef {mid} exceeds the differential stack argument budget")
        binding = dict(method=mid, rva=address, byteLength=expected[1], bodySha256=row["bodySha256"],
                       assembly=row["assembly"], owner=owner, type=self.type_name(owner),
                       name=method_name(method), args=args, result=result, instance=instance, nativeNoop=noop)
        if buffers:
            binding["pointerBuffers"] = buffers
        if records:
            binding["argumentRecords"] = records
        if result_record:
            binding["resultRecord"] = result_record
        binding["argumentReferenceTypes"] = {str(i): kind for i, kind in enumerate(definitions)
                                             if isinstance(args[i], str) and args[i].startswith("ref:")
                                             and (isinstance(kind, int) or kind == "object")}
        return binding

    def _bind_fields(self, binding, row):
        owner = binding["owner"]
        receivers = self.receiver_owners(owner) if binding["instance"] else set()
        indices = [index for index in row.get("fields", ()) if index not in self.enum_fields]
        local_fields = self.fields(owner, [index for index in indices if self.field_owners[index] in receivers])
        records = [*binding.get("argumentRecords", {}).values(), binding.get("resultRecord")]
        records.extend(field["record"] for field in local_fields.values() if field["kind"] == "record")
        declared = {index for record in records if record for index in record["fieldIndices"]}
        external = defaultdict(list)
        for index in indices:
            field_owner = self.field_owners[index]
            if field_owner not in receivers and index not in declared:
                external[field_owner].append(index)
        binding["fields"] = local_fields
        binding["externalFields"] = {str(tid): self.fields(tid, members) for tid, members in external.items()}

    def reachable(self, root):
        pending, seen = [root], set()
        while pending:
            mid = pending.pop()
            if mid not in seen:
                seen.add(mid)
                yield mid
                pending.extend(self.rows[mid].get("callees", ()))

    def _closure_fields(self, root):
        pending = [root]
        visited = set()
        fields = set()
        while pending:
            mid = pending.pop()
            if mid in visited:
                continue
            visited.add(mid)
            binding = self.bind(mid)
            if "fields" not in binding:
                self._bind_fields(binding, self.rows[mid])
            fields.update(binding["fields"])
            for members in binding["externalFields"].values():
                fields.update(members)
            pending.extend(self.rows[mid].get("callees", ()))
        return fields

    def cached_strings(self, fixture):
        """Seed a bounded hot-path fixture from proven v29 slots and normalized literals."""
        if not isinstance(fixture, dict) or set(fixture) != {"guardFlags", "stringSlots"}:
            raise ValueError("Expected guardFlags and stringSlots for cached strings")
        flags, slots = fixture["guardFlags"], fixture["stringSlots"]
        # Up to 64 string pages at +0x80000, below the +0xc0000 record buffers.
        for addresses in (flags, slots):
            if (not isinstance(addresses, list) or not 0 < len(addresses) <= 64
                    or any(type(address) is not int or not 0 < address < 1 << 48 for address in addresses)
                    or len(set(addresses)) != len(addresses)):
                raise ValueError("Expected distinct, bounded metadata fixture RVAs")
        image = self.layout.elf
        if image.unread_relocations or any(not image.zero_byte(flag) or
                any(start <= flag < end for start, end in image.relro) for flag in flags):
            raise ValueError("Cached string guard flag is not zero-initialized writable storage")
        strings = {}
        for slot in slots:
            _, tag, index = self.layout.globals.direct_slot(slot)
            if tag != 5 or any(slot <= flag < slot + 8 for flag in flags):
                raise ValueError("Cached string fixture needs a tagged string slot disjoint from guard bytes")
            data = string_literal(self.layout, index).encode("utf-16-le")
            if len(data) > 4096 - 22:
                raise ValueError("Cached string fixture exceeds one native object page")
            strings[str(slot)] = data.hex()
        return dict(flags=flags, strings=strings)

    def cached_method_specs(self, steps, *, optional=False):
        """Seed opaque contexts for proven shared bodies and intercepted calls."""
        flags, slots, seen = set(), set(), set()
        contexts = {}
        pending = [step["method"] for step in steps]
        image = self.layout.elf
        while pending:
            mid = pending.pop()
            if mid in seen:
                continue
            seen.add(mid)
            row = self.rows[mid]
            pending.extend(row.get("callees", ()))
            # Inlined generic field operations can retain a MethodSpec guard
            # without a corresponding call. Seed only fully tagged groups.
            features = row.get("features", ())
            generic_fields = "closed-receiver-field" in features or "inflated-base-field" in features
            if ("closed-generic-value-abi" in features or generic_fields and self.address_fixtures) and self.boundary_mode:
                for flag, group in row.get("metadataGuards", {}).items():
                    if group and all(self.layout.globals.direct_slot(slot)[1] == 6 for slot in group):
                        flags.add(int(flag))
                        slots.update(group)
            for call in row.get("callBindings", ()):
                if call.get("dispatch") == "open-vtable":
                    continue
                if "tailChain" not in call and "returnedField" not in call and not (
                        self.boundary_mode and "methodSpec" in call and "openBoundary" in call):
                    continue
                slot = call["metadataSlot"]
                source = call["methodSpec"]
                if call.get("dispatch") == "class-rgctx":
                    source = call["rgctxSpec"]
                    index = call["rgctxSlot"]
                    table = contexts.setdefault(str(slot), {})
                    if not 0 <= index < 128 or table.setdefault(str(index), call["target"]) != call["target"]:
                        raise Gap("Unsupported or conflicting class RGCTX fixture slot")
                if self.layout.globals.direct_slot(slot) != (slot, 6, source):
                    raise ValueError("Cached MethodSpec differs from the native slot")
                slots.add(slot)
                flags.update(call.get("metadataGuardFlags", ()))
        if optional and not slots:
            return None
        # The isolated runner reserves 256 distinct MethodInfo pages above
        # its heap trampoline, disjoint from strings, records and the stack.
        if not 0 < len(slots) <= 256 or len(flags) > 256:
            raise ValueError("Expected a bounded inventory of proven shared contexts")
        if any(not image.zero_byte(flag) or any(start <= flag < end for start, end in image.relro)
               or flag // 8 * 8 in slots for flag in flags):
            raise ValueError("Cached MethodSpec guard is not isolated writable storage")
        plan = dict(flags=sorted(flags), slots=sorted(slots))
        if contexts:
            plan["contexts"] = contexts
        return plan

    def explicit(self, suite):
        if (not isinstance(suite, dict) or not {"schemaVersion", "sequences"} <= suite.keys()
                <= {"schemaVersion", "sequences", "addressFixtures"} | ({"observeCallees"} if self.boundary_mode else set())
                or suite["schemaVersion"] != 1 or not isinstance(suite["sequences"], list)
                or not suite["sequences"] or type(suite.get("addressFixtures", False)) is not bool):
            raise ValueError("Expected a nonempty v1 behavior suite")
        self.address_fixtures = suite.get("addressFixtures", False)
        sequences = []
        total = 0
        for sequence in suite["sequences"]:
            required = {"objects", "steps"}
            optional = {"cachedStrings", "cachedMethodSpecs", "typedHeap"}
            if self.boundary_mode:
                optional.add("interfaceLookup")
            if isinstance(sequence, dict) and sequence.get("interfaceLookup", "hit") not in ("hit", "fallback"):
                raise ValueError("Expected an interface lookup hit or fallback")
            if not isinstance(sequence, dict) or not required <= sequence.keys() <= required | optional:
                raise ValueError("Each sequence needs objects and steps")
            heap = sequence.get("typedHeap", False)
            if type(heap) is not bool or heap and "cachedStrings" in sequence:
                raise ValueError("A typed heap fixture supplies its own metadata")
            declarations, calls = sequence["objects"], sequence["steps"]
            if (not isinstance(declarations, dict) or len(declarations) > MAX_OBJECTS
                    or not isinstance(calls, list) or not calls):
                raise ValueError("A sequence requires nonempty steps and a bounded object inventory")
            total += len(calls)
            if total > MAX_STEPS:
                raise ValueError("Behavior suite exceeds the step budget")
            objects = {}
            for key, entry in declarations.items():
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", key):
                    raise ValueError(f"Invalid object declaration: {key}")
                if heap and self.boundary_mode and isinstance(entry, dict) and set(entry) == {"boxedScalar", "bits"}:
                    from .scalar_unbox import scalar_fixture

                    objects[key] = scalar_fixture(self.layout, entry, _bits)
                    continue
                fixture = reference_object(self, entry)
                if fixture is not None:
                    if heap and self.boundary_mode and fixture["kind"] == "object":
                        fixture["heapType"] = "object"
                    elif heap and self.boundary_mode and fixture["kind"] == "vector" and self.layout.is_ref(entry["element"]):
                        fixture["referenceElement"] = entry["element"]
                    elif (heap and self.boundary_mode and fixture["kind"] == "vector"
                          and entry["element"] in SCALARS and "elements" in fixture):
                        fixture["scalarVector"] = entry["element"]
                    elif (heap and self.boundary_mode and fixture["kind"] == "vector"
                          and isinstance(entry["element"], int) and self.layout.bits[entry["element"]] & 3 == 1):
                        fixture["recordElement"] = entry["element"]
                    elif heap and (not self.boundary_mode or fixture["kind"] != "string"):
                        raise ValueError("Typed heap object declarations need a registered nominal type")
                    if (not heap and self.boundary_mode and self.address_fixtures
                            and fixture["kind"] == "vector" and "elements" not in fixture):
                        element = entry["element"]
                        if self.layout.is_ref(element):
                            fixture["referenceItems"] = True
                        elif isinstance(element, int) and self.layout.bits[element] & 3 == 1:
                            from .runtime_allocations import vector_record

                            try:
                                record = vector_record(self.layout, element)
                            except Gap:
                                record = None
                            # Unsupported element layouts remain read-only as before.
                            if (record and 32 + record.size * fixture["length"] <= OBJECT_BYTES
                                    and all(leaf.path[0].index in self.projected_fields for leaf in record.leaves)):
                                fixture["recordItems"] = record_description(self.layout, element, in_memory=True)
                    objects[key] = fixture
                    continue
                boxed = heap and isinstance(entry, dict) and entry.get("boxed") is True
                if boxed:
                    entry = dict(entry)
                    del entry["boxed"]
                    if self.address_fixtures or set(entry) != {"typeIndex", "fields"}:
                        raise ValueError("Boxed fixtures require nominal value fields")
                # A closed value wrapper may be the only registered signature
                # that names the concrete holder of the returned field.
                field_index = None
                if (self.address_fixtures and not heap and isinstance(entry, dict)
                        and "signatureTypeIndex" in entry and "signatureField" in entry):
                    entry = entry.copy()
                    field_index = entry.pop("signatureField")
                    if type(field_index) is not int:
                        raise ValueError("Invalid fixture signature field")
                if (not isinstance(entry, dict)
                        or not {"typeIndex", "fields"} <= entry.keys() <= (
                            {"typeIndex", "fields", "signatureTypeIndex"} if self.address_fixtures or self.boundary_mode else {"typeIndex", "fields"})
                        or type(entry["typeIndex"]) is not int
                        or not 0 <= entry["typeIndex"] < len(self.layout.types)
                        or not isinstance(entry["fields"], dict)
                        or any(not (FIELD_PATH.fullmatch(index) if self.address_fixtures
                                    else re.fullmatch(r"0|[1-9][0-9]{0,8}", index)) for index in entry["fields"])):
                    raise ValueError(f"Invalid object declaration: {key}")
                owner = entry["typeIndex"]
                if boxed and self.layout.bits[owner] & 3 != 1:
                    raise ValueError("Expected a boxed value record")
                if self.layout.bits[owner] & 2:
                    raise ValueError("Enums are scalar values and cannot be receiver objects")
                if self.layout.types[owner]["flags"] & 0x20:
                    if "interfaceLookup" not in sequence or entry["fields"] or field_index is not None:
                        raise ValueError("Interfaces have no object layout and cannot be fixture objects")
                    objects[key] = dict(owner=owner, type=self.type_name(owner), fields={},
                                        interfaceLookup=sequence["interfaceLookup"])
                    if self.layout.types[owner]["genericContainerIndex"] >= 0:
                        index = entry.get("signatureTypeIndex")
                        if type(index) is not int or not 0 <= index < self.layout.type_count:
                            raise ValueError("Missing closed interface signature")
                        kind = self.layout.signature_kind(index)
                        if isinstance(kind, ByReference):
                            kind = kind.element
                        if not isinstance(kind, ClosedReference) or kind.definition != owner or not self.layout.is_ref(kind):
                            raise ValueError("Invalid closed interface fixture")
                        objects[key].update(type=object_type(self, kind), interfaceIdentity=f"{owner}_S{index}")
                    elif "signatureTypeIndex" in entry:
                        raise ValueError("Unexpected closed interface signature")
                    continue
                name = self.type_name(owner)
                field_owner = owner
                if "signatureTypeIndex" in entry:
                    index = entry["signatureTypeIndex"]
                    if type(index) is not int or not 0 <= index < self.layout.type_count:
                        raise ValueError("Invalid fixture signature type index")
                    kind = self.layout.signature_kind(index)
                    if isinstance(kind, ByReference):
                        kind = kind.element
                    if field_index is not None:
                        record = self.layout.value_record(kind)
                        if (len(record.leaves) != 1 or len(record.leaves[0].path) != 1
                                or record.leaves[0].path[0].index != field_index):
                            raise Gap("Invalid fixture signature field")
                        kind = record.leaves[0].kind
                    if getattr(kind, "definition", None) != owner or entry["fields"] and (not self.address_fixtures or heap):
                        raise ValueError("Closed generic fields require a matching address fixture")
                    field_owner = kind
                    name = object_type(self, kind)
                    if name is None:
                        raise ValueError("Unsupported closed fixture type")
                if heap and self.address_fixtures and self.boundary_mode and not self.layout.is_ref(field_owner):
                    from .behavior_payloads import payload

                    objects[key] = dict(owner=owner, type=name,
                                        **payload(self, field_owner, entry["fields"], SCALARS, OBJECT_BYTES))
                    continue
                fields = (fixture_fields(self, field_owner, entry["fields"], SCALARS, OBJECT_BYTES)
                          if self.address_fixtures else self.fields(owner, map(int, entry["fields"])))
                objects[key] = dict(owner=owner, type=name, fields=fields)
                if self.address_fixtures and fields and not heap:
                    from .address_fixtures import record_padding

                    padding = record_padding(self.layout, field_owner, fields)
                    if padding and padding[-1] < OBJECT_BYTES:
                        objects[key]["padding"] = padding
                if boxed:
                    objects[key]["boxed"] = True
                if heap and self.boundary_mode and "signatureTypeIndex" in entry:
                    objects[key]["signatureTypeIndex"] = entry["signatureTypeIndex"]
            if sum(obj.get("utf16") == "" for obj in objects.values()) > 1:
                raise ValueError("Use one fixture for the CLR empty string")

            for key, obj in objects.items():
                for index, field in obj["fields"].items():
                    if "value" in field:
                        continue  # Zero-initialized projected payload member.
                    value = declarations[key]["fields"][index]
                    if heap and not self.address_fixtures and field["kind"].startswith("ref:") and isinstance(value, dict):
                        if set(value) != {"ref"} or not isinstance(value["ref"], str):
                            raise ValueError("A heap reference must name a declared receiver")
                        value = value["ref"]
                    field["value"] = self.fixture_value(value, field["kind"], objects, field.get("record"))
            fixture = self.cached_strings(sequence["cachedStrings"]) if "cachedStrings" in sequence else None
            steps = []
            vtables = {}
            witnesses = {}
            if self.boundary_mode and not heap and all(
                    isinstance(step, dict) and type(step.get("method")) is int and step["method"] in self.rows
                    for step in calls):
                from .behavior_payloads import literal_cache

                # A receiver has one class for its whole lifetime, even across steps.
                scope = {target for step in calls for target in self.reachable(step["method"])}
                receivers = {obj["owner"] for obj in objects.values() if "owner" in obj}
                witnesses = dispatch_witnesses(self, scope, receivers)
                if self.address_fixtures and fixture is None:
                    fixture = literal_cache(self, scope)
            for step in calls:
                step_keys = {"method", "args", "receiver"} | ({"boundaryOutcomes"} if self.boundary_mode else set())
                if (not isinstance(step, dict) or not {"method", "args"} <= step.keys() <= step_keys
                        or type(step["method"]) is not int or not isinstance(step["args"], list)
                        or "receiver" in step and not isinstance(step["receiver"], str)):
                    raise ValueError("Invalid behavior call")
                mid = step["method"]
                binding = self.bind(mid, heap=heap)
                if not heap and any({"eager-class-initialization", "closed-class-guard"}.intersection(
                        self.rows[target].get("features", ())) for target in self.reachable(mid)):
                    raise Gap("Class initialization requires a typed heap fixture")
                if not heap and any("open-diagnostic-throw" in self.rows[target].get("features", ())
                                    for target in self.reachable(mid)):
                    raise Gap("Diagnostic throws require a typed heap fixture")
                if not heap and any({"class-hierarchy-test", "exact-class-test", "array-store-type-check",
                                     "open-runtime-type-test"}.intersection(self.rows[target].get("features", ()))
                                    for target in self.reachable(mid)):
                    raise Gap("Class identity tests require a typed heap fixture")
                if not heap and any({"framework-intptr-zero", "scalar-box", "stack-enum-receiver", "delegate-allocation"}.intersection(
                        self.rows[target].get("features", ())) for target in self.reachable(mid)):
                    raise Gap("Scalar boxes, delegate allocation and native zero storage require a typed heap fixture")
                if not heap and any("framework-empty-array" in self.rows[target].get("features", ())
                                    for target in self.reachable(mid)):
                    raise Gap("Framework empty arrays require a typed heap fixture")
                if not heap and any("framework-string-empty" in self.rows[target].get("features", ())
                                    for target in self.reachable(mid)):
                    raise Gap("Framework empty strings require a typed heap fixture")
                if not heap and binding["result"] == "string" and fixture is None:
                    raise ValueError(f"MethodDef {mid} needs an explicit cached string fixture")
                receiver = step.get("receiver")
                if binding["instance"]:
                    if receiver not in objects or objects[receiver].get("owner") != binding["owner"]:
                        raise ValueError(f"MethodDef {mid} needs a matching receiver object")
                elif receiver is not None:
                    raise ValueError(f"Static MethodDef {mid} takes no receiver")
                if not heap:
                    scope = tuple(self.reachable(mid)) if self.boundary_mode else (mid,)
                    for target in scope:
                        fixture_dispatch(self, target, objects, vtables, witnesses)
                if not (heap or self.address_fixtures) and self._closure_fields(mid) - {
                        index for obj in objects.values() for index in obj["fields"]}:
                    raise ValueError(f"MethodDef {mid} needs all fields accessed by its call closure")
                if len(step["args"]) != len(binding["args"]):
                    raise ValueError(f"Wrong argument count for MethodDef {mid}")
                args = root_arguments(self, binding, step["args"], objects)
                for index, spec in binding.get("pointerBuffers", {}).items():
                    obj = objects.get(args[int(index)], {})
                    if (heap or obj.get("elements", {}).get("kind") != spec["element"]
                            or obj["length"] < spec["length"]):
                        raise Gap("Pointer fixture requires a sufficiently large typed vector")
                if self.address_fixtures:
                    referenced = [arg["object"] for arg, kind in zip(args, binding["args"])
                                  if isinstance(kind, dict) and kind["abi"] == "byref"]
                    if (len(referenced) != len(set(referenced)) or receiver in referenced
                            or any(sum(arg == {"object": name} for arg in args) != 1 for name in referenced)):
                        raise ValueError("Aggregate byref fixtures require distinct storage")
                if self.address_fixtures and not heap:
                    used = set(root_references(args, binding))
                    if receiver is not None:
                        used.add(receiver)
                    pending = list(used)
                    while pending:
                        name = pending.pop()
                        for field in objects[name]["fields"].values():
                            value = field["value"]
                            if field["kind"].startswith("ref:") and value is not None and value not in used:
                                used.add(value)
                                pending.append(value)
                    check_closure(self, mid, [objects[name] for name in used])
                planned = dict(method=mid, receiver=receiver, args=args)
                if "boundaryOutcomes" in step:
                    planned["boundaryOutcomes"] = step["boundaryOutcomes"]
                steps.append(planned)
            live = {arg for step in steps for arg, kind in zip(step["args"], self.bindings[step["method"]]["args"])
                    if isinstance(kind, str) and kind.startswith("ref:") and arg is not None}
            live.update(field["value"] for obj in objects.values() for field in obj["fields"].values()
                        if field["kind"].startswith("ref:") and field["value"] is not None)
            for step in steps:
                for i, record in self.bindings[step["method"]].get("argumentRecords", {}).items():
                    live.update(step["args"][int(i)][leaf["key"]] for leaf in record["leaves"]
                                if leaf["kind"].startswith("ref:") and step["args"][int(i)][leaf["key"]] is not None)
            for obj in objects.values():
                for field in obj["fields"].values():
                    if field["kind"] == "record":
                        live.update(field["value"][leaf["key"]] for leaf in field["record"]["leaves"]
                                    if leaf["kind"].startswith("ref:") and field["value"][leaf["key"]] is not None)
            noop_receivers = set()
            for step in steps:
                if step["receiver"] is not None:
                    (noop_receivers if self.bindings[step["method"]]["nativeNoop"] else live).add(step["receiver"])
            for key in noop_receivers - live:
                if not objects[key]["fields"]:
                    objects[key]["noopOnly"] = True
            sequence_plan = dict(objects=objects, steps=steps)
            if "interfaceLookup" in sequence or self.boundary_mode and self.address_fixtures and any(
                    "concrete-interface-invocation" in self.rows[target].get("features", ())
                    for step in steps for target in self.reachable(step["method"])):
                # A concrete fixture keeps its own fields and CLR class. Only
                # the boundary binder can authorize its native interface slots.
                sequence_plan["interfaceLookup"] = sequence.get("interfaceLookup", "hit")
            if "cachedMethodSpecs" in sequence:
                if sequence["cachedMethodSpecs"] is not True:
                    raise ValueError("cachedMethodSpecs must be true when supplied")
                sequence_plan["cachedMethodSpecs"] = self.cached_method_specs(steps)
            elif self.boundary_mode:
                contexts = self.cached_method_specs(steps, optional=True)
                if contexts is not None:
                    sequence_plan["cachedMethodSpecs"] = contexts
            if fixture is not None:
                sequence_plan["cachedStrings"] = fixture
            if heap:
                from .behavior_allocations import HeapCases

                builder = HeapCases(self, (step["method"] for step in steps))
                for spec in objects.values():
                    builder.add_object(spec)
                sequence_plan["heap"] = builder.plan()
            if vtables:
                sequence_plan["vtables"] = vtables
            sequences.append(sequence_plan)
        return sequences

    def automatic(self, assemblies):
        if not assemblies or len(set(assemblies)) != len(assemblies):
            raise ValueError("Pass one or more distinct assembly names")
        covered = Counter()
        skipped = Counter()
        sequences = []
        for mid, row in self.rows.items():
            if row.get("closure") == "open":
                skipped["open call boundary"] += row["assembly"] in assemblies
                continue
            if row["assembly"] not in assemblies:
                continue
            if row["status"] != "generated":
                continue
            if row["callees"]:
                skipped["direct call closure"] += 1
                continue
            try:
                method = self.bind(mid)
                if method["result"] == "string":
                    raise Gap("Cached string result needs an explicit fixture")
                if (method["result"] != "void" and method["result"] not in SCALARS
                        or method["externalFields"] or any(kind not in SCALARS for kind in method["args"])
                        or any(field["kind"] not in SCALARS for field in method["fields"].values())):
                    raise Gap("Reference arguments or fields need explicit fixtures")
            except Gap as error:
                skipped[str(error)] += 1
                continue
            for variant in range(3):
                rng = random.Random(91 * mid + variant)

                def value(kind):
                    width = SCALARS[kind]
                    if kind == "bool":
                        return f"{variant & 1:x}"
                    if kind in ("float", "double"):
                        number = [0.0, -0.0, rng.uniform(-8, 8)][variant]
                        encoded = struct.pack("<f" if kind == "float" else "<d", number)
                        return f"{int.from_bytes(encoded, 'little'):x}"
                    return f"{[0, (1 << (width * 8)) - 1, rng.getrandbits(width * 8)][variant]:x}"

                fields = {index: dict(field, value=value(field["kind"])) for index, field in method["fields"].items()}
                objects = {"receiver": dict(owner=method["owner"], type=method["type"], fields=fields)} if method["instance"] else {}
                args = []
                for kind in method["args"]:
                    args.append(value(kind))
                    # Preserve the seed stream used for unspecified upper integer register bits.
                    bits = SCALARS[kind] * 8
                    if bits < 64 and kind not in ("float", "double"):
                        rng.getrandbits(64 - bits)
                sequences.append(dict(objects=objects, steps=[
                    dict(method=mid, receiver="receiver" if method["instance"] else None, args=args)]))
            covered[row["assembly"]] += 1
            if len(sequences) > MAX_STEPS:
                raise ValueError("Automatic vectors exceed the step budget; select a smaller run or explicit suite")
        missing = sorted(set(assemblies) - covered.keys())
        if missing:
            raise ValueError("No supported scalar cases for assemblies: " + ", ".join(missing))
        return sequences, dict(skipped)
