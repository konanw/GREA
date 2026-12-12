"""Bind differential cases to the exact MethodDefs and native field layouts."""

from collections import Counter, defaultdict
from functools import cached_property
import json
import random
import re
import struct

from grea.recovery.io import sha
from .behavior_dispatch import fixture_dispatch
from .behavior_records import bank_size, record_description
from .address_fixtures import FIELD_PATH, abi_kind, check_closure, fixture_fields, fixture_value, object_type, register_counts
from .behavior_references import reference_kind, reference_object, reference_value
from .global_memory import string_literal
from .layout import ByReference, Gap, WIDTH, method_name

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
    def __init__(self, layout, ledger, namespace):
        self.layout = layout
        self.rows = _generated_rows(ledger)
        self.namespace = namespace
        self.bindings = {}
        self.projected_fields = {index for row in self.rows.values() for index in row.get("fields", ())}
        self.address_fixtures = False
        self.boundary_mode = False
        self.enum_fields = {index for tid, definition in enumerate(layout.types) if layout.bits[tid] & 2
                            for index in range(definition["fieldStart"], definition["fieldStart"] + definition["fieldCount"])}
        self.receiver_bases = {}
        for row in self.rows.values():
            for child, parent in row.get("receiverBases", ()):
                if (not layout.is_ref(child) or not layout.is_ref(parent)
                        or layout.kind(layout.types[child]["parentTypeIndex"]) != parent
                        or self.receiver_bases.setdefault(child, parent) != parent):
                    raise ValueError("Recovery ledger does not bind to registered receiver ancestry")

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
        return owners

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
        if self.address_fixtures:
            return fixture_value(kind, value, objects, _bits)
        return self.boundary_value(value, kind, objects, record)

    def fields(self, owner, indices):
        if not indices:
            return {}
        fields = {field.index: field for tid in self.receiver_owners(owner)
                  for field in self.layout.field_map(tid).values() if field is not None}
        result = {}
        occupied = set()
        for index in sorted(indices):
            field = fields.get(index)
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
                result[str(index)]["declaringType"] = self.type_name(field.owner)
            if record:
                result[str(index)]["record"] = record
            elif kind.startswith("ref:") and (isinstance(registered, int) or registered == "object"):
                result[str(index)]["referenceType"] = registered
        return result

    def bind(self, mid, *, heap=False):
        if self.rows.get(mid, {}).get("closure") == "open" and not self.boundary_mode:
            raise ValueError(f"MethodDef {mid} requires --boundary")
        if mid not in self.bindings:
            self.bindings[mid] = self._bind_method(mid)
        binding = self.bindings[mid]
        if not (heap or self.address_fixtures) and "fields" not in binding:
            self._bind_fields(binding, self.rows[mid])
        return binding

    def _bind_method(self, mid):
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
        definitions = [kind for kind, _ in layout.parameters(method, layout.signature_kind)]
        records = {str(i): record for i, kind in enumerate(definitions)
                   if not self.address_fixtures and (record := record_description(layout, kind, namespace=self.namespace))}
        args = ([abi_kind(self, kind) for kind in definitions] if self.address_fixtures else
                ["record" if str(i) in records else self.operand_kind(kind) for i, kind in enumerate(definitions)])
        kind = layout.signature_kind(method["returnTypeIndex"])
        result_record = None if self.address_fixtures else record_description(layout, kind, namespace=self.namespace)
        if result_record is not None:
            result = "record"
        elif kind == "string" and "metadata-string" in row.get("features", ()):
            result = "string"
        elif self.address_fixtures:
            result = abi_kind(self, kind, result=True)
        else:
            result = "void" if kind == "void" else self.operand_kind(kind)
        instance = not method["flags"] & 16
        if self.address_fixtures:
            gp, fp = register_counts(args)
        else:
            banks = [bank_size(k, records.get(str(i))) for i, k in enumerate(args)]
            gp, fp = sum(gp for gp, _ in banks), sum(fp for _, fp in banks)
        overflow = max(0, fp - 8) + max(0, gp + instance - 8)
        if overflow > 64 or overflow and (records or self.address_fixtures):
            raise Gap(f"MethodDef {mid} exceeds the differential stack argument budget")
        binding = dict(method=mid, rva=address, byteLength=expected[1], bodySha256=row["bodySha256"],
                       assembly=row["assembly"], owner=owner, type=self.type_name(owner),
                       name=method_name(method), args=args, result=result, instance=instance, nativeNoop=noop)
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
        for addresses in (flags, slots):
            if (not isinstance(addresses, list) or not 0 < len(addresses) <= 32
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
        pending = [step["method"] for step in steps]
        image = self.layout.elf
        while pending:
            mid = pending.pop()
            if mid in seen:
                continue
            seen.add(mid)
            row = self.rows[mid]
            pending.extend(row.get("callees", ()))
            for call in row.get("callBindings", ()):
                if "tailChain" not in call and not (self.boundary_mode and "methodSpec" in call and "openBoundary" in call):
                    continue
                slot = call["metadataSlot"]
                if self.layout.globals.direct_slot(slot) != (slot, 6, call["methodSpec"]):
                    raise ValueError("Cached MethodSpec differs from the native slot")
                slots.add(slot)
                flags.update(call.get("metadataGuardFlags", ()))
        if optional and not slots:
            return None
        if not 0 < len(slots) <= 32 or len(flags) > 32:
            raise ValueError("Expected a bounded inventory of proven shared contexts")
        if any(not image.zero_byte(flag) or any(start <= flag < end for start, end in image.relro)
               or flag // 8 * 8 in slots for flag in flags):
            raise ValueError("Cached MethodSpec guard is not isolated writable storage")
        return dict(flags=sorted(flags), slots=sorted(slots))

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
                fixture = reference_object(self, entry)
                if fixture is not None:
                    if heap and (not self.boundary_mode or fixture["kind"] != "string"):
                        raise ValueError("Typed heap object declarations need a registered nominal type")
                    objects[key] = fixture
                    continue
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
                if self.layout.bits[owner] & 2:
                    raise ValueError("Enums are scalar values and cannot be receiver objects")
                name = self.type_name(owner)
                if "signatureTypeIndex" in entry:
                    index = entry["signatureTypeIndex"]
                    if type(index) is not int or not 0 <= index < self.layout.type_count:
                        raise ValueError("Invalid fixture signature type index")
                    kind = self.layout.signature_kind(index)
                    if getattr(kind, "definition", None) != owner or entry["fields"]:
                        raise ValueError("A closed generic fixture must declare its matching definition and no fields")
                    name = object_type(self, kind)
                    if name is None:
                        raise ValueError("Unsupported closed fixture type")
                fields = (fixture_fields(self, owner, entry["fields"], SCALARS, OBJECT_BYTES)
                          if self.address_fixtures else self.fields(owner, map(int, entry["fields"])))
                objects[key] = dict(owner=owner, type=name, fields=fields)
            if sum(obj.get("utf16") == "" for obj in objects.values()) > 1:
                raise ValueError("Use one fixture for the CLR empty string")

            for key, obj in objects.items():
                for index, field in obj["fields"].items():
                    value = declarations[key]["fields"][index]
                    if heap and field["kind"].startswith("ref:") and isinstance(value, dict):
                        if set(value) != {"ref"} or not isinstance(value["ref"], str):
                            raise ValueError("A heap reference must name a declared receiver")
                        value = value["ref"]
                    field["value"] = self.fixture_value(value, field["kind"], objects, field.get("record"))
            fixture = self.cached_strings(sequence["cachedStrings"]) if "cachedStrings" in sequence else None
            steps = []
            vtables = {}
            for step in calls:
                step_keys = {"method", "args", "receiver"} | ({"boundaryOutcomes"} if self.boundary_mode else set())
                if (not isinstance(step, dict) or not {"method", "args"} <= step.keys() <= step_keys
                        or type(step["method"]) is not int or not isinstance(step["args"], list)
                        or "receiver" in step and not isinstance(step["receiver"], str)):
                    raise ValueError("Invalid behavior call")
                mid = step["method"]
                binding = self.bind(mid, heap=heap)
                if not heap and binding["result"] == "string" and fixture is None:
                    raise ValueError(f"MethodDef {mid} needs an explicit cached string fixture")
                receiver = step.get("receiver")
                if binding["instance"]:
                    if receiver not in objects or objects[receiver].get("owner") != binding["owner"]:
                        raise ValueError(f"MethodDef {mid} needs a matching receiver object")
                elif receiver is not None:
                    raise ValueError(f"Static MethodDef {mid} takes no receiver")
                if heap and binding.get("resultRecord"):
                    raise Gap("Typed heap fixtures do not model record returns")
                if not heap:
                    scope = self.reachable(mid) if self.boundary_mode else (mid,)
                    for target in scope:
                        fixture_dispatch(self, target, objects, vtables)
                if not (heap or self.address_fixtures) and self._closure_fields(mid) - {
                        index for obj in objects.values() for index in obj["fields"]}:
                    raise ValueError(f"MethodDef {mid} needs all fields accessed by its call closure")
                if len(step["args"]) != len(binding["args"]):
                    raise ValueError(f"Wrong argument count for MethodDef {mid}")
                args = [self.fixture_value(value, kind, objects, binding.get("argumentRecords", {}).get(str(i)))
                        for i, (value, kind) in enumerate(zip(step["args"], binding["args"]))]
                if self.address_fixtures and not heap:
                    used = {arg["object"] if isinstance(arg, dict) else arg
                            for arg, kind in zip(args, binding["args"])
                            if isinstance(arg, dict) or isinstance(kind, str) and kind.startswith("ref:") and arg is not None}
                    referenced = [arg["object"] for arg, kind in zip(args, binding["args"])
                                  if isinstance(kind, dict) and kind["abi"] == "byref"]
                    if (len(referenced) != len(set(referenced)) or receiver in referenced
                            or any(sum(arg == {"object": name} for arg in args) != 1 for name in referenced)):
                        raise ValueError("Aggregate byref fixtures require distinct storage")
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
