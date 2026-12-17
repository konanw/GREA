"""Index IL2CPP v29 usage slots and their registered identities."""

from collections import Counter, defaultdict
from functools import cached_property, lru_cache
import hashlib
import json
import struct

from .layout import Field, Gap, identifier
from .static_records import static_extent


USAGES = {1: "typeInfo", 2: "typeHandle", 3: "methodDef", 4: "fieldInfo",
          5: "stringLiteral", 6: "methodSpec", 7: "fieldRva"}


def string_literal(layout, index):
    table, size = layout.tables[0]
    if not 0 <= index < size // 8:
        raise Gap("string literal index outside metadata")
    count, offset = struct.unpack_from("<II", layout.raw, table + 8 * index)
    data, available = layout.tables[1]
    if offset + count > available:
        raise Gap("string literal exceeds data heap")
    try:
        return layout.raw[data + offset:data + offset + count].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Gap("string literal is not normalized UTF-8") from exc


class GlobalIndex:
    def __init__(self, layout):
        self.layout = layout
        self.elf = layout.elf
        self.direct_slot = lru_cache(maxsize=None)(self.direct_slot)
        self.static_layout = lru_cache(maxsize=None)(self.static_layout)
        self.observed_slots = set()
        self.initializers = {}

    @cached_property
    def eager_initializers(self):
        from .eager_statics import discover

        return discover(self.layout)

    @cached_property
    def runtime(self):
        from .global_lowering import RuntimeMetadata
        return RuntimeMetadata(self)

    @cached_property
    def method_specs(self):
        return self.elf.table(self.layout.meta_reg + 0x40, 12)

    @cached_property
    def generic_instances(self):
        return self.elf.table(self.layout.meta_reg + 0x10, 8)

    @cached_property
    def generic_method_addresses(self):
        elf = self.elf
        count, functions = elf.table(self.layout.meta_reg + 0x20, 16)
        pointer_count, pointers = elf.table(self.layout.code_reg + 0x10, 8)
        result = {}
        for i in range(count):
            at = elf.offset(functions + i*16, 16)
            spec, entry, _, _ = struct.unpack_from("<iiii", elf.data, at)
            if not 0 <= entry < pointer_count:
                continue
            target = elf.pointer(pointers + entry*8)
            result[spec] = target if result.get(spec, target) == target else None
        return result

    @cached_property
    def type_indices(self):
        return {self.elf.pointer(self.layout.type_ptrs + i*8): i
                for i in range(self.layout.type_count)}

    @cached_property
    def usage_table(self):
        return self.elf.table(self.layout.meta_reg + 0x70, 8)

    def direct_slot(self, address):
        elf = self.elf
        if elf.unread_relocations or address % 8 or not any(start <= address and address + 8 <= backed
                                  for start, backed, _ in elf.writable):
            raise Gap("metadata slot is not aligned writable file data")
        if any(address + i in elf.relocations for i in range(-7, 8)):
            raise Gap("metadata slot overlaps a dynamic relocation")
        if any(start < address + 8 and address < end for start, end in elf.relro):
            raise Gap("metadata slot overlaps read-only after relocation data")
        word = elf.u64(address)
        tag, index = word >> 29, (word & 0x1fffffff) >> 1
        if tag not in USAGES or not word & 1:
            raise Gap("not a tagged v29 metadata use")
        count = {1: self.layout.type_count, 2: self.layout.type_count, 3: len(self.layout.methods),
                 4: self.layout.tables[22][1] // 8, 5: self.layout.tables[0][1] // 8,
                 7: self.layout.tables[22][1] // 8}.get(tag)
        if count is None:
            count = self.method_specs[0]
        if index >= count:
            raise Gap("tagged metadata index is outside its table")
        return address, tag, index

    def relocated_slot(self, address):
        target = self.pointer(address)
        if target is None:
            raise Gap("metadata slot lacks an immutable relative relocation")
        return self.direct_slot(target)

    def pointer(self, address):
        """A proven immutable pointer can be used to load bytes, never as an integer."""
        if self.elf.readonly_pointer(address):
            return self.elf.relocations[address]
        return None

    def static_layout(self, owner):
        """Return the native class storage size and its registered static members."""
        layout, elf = self.layout, self.elf
        definition = layout.types[owner]
        offsets = elf.pointer(layout.offset_ptrs + 8*owner)
        sizes = elf.pointer(layout.size_ptrs + 8*owner)
        size = struct.unpack_from("<I", elf.data, elf.offset(sizes + 8, 4))[0] if sizes else 0
        fields = []
        for ordinal in range(definition["fieldCount"] if offsets else 0):
            field = layout.fields[definition["fieldStart"] + ordinal]
            _, attrs = layout.descriptor(field["typeIndex"])
            if attrs & 0x10 and not attrs & 0x40:
                offset, = struct.unpack_from("<i", elf.data, elf.offset(offsets + 4*ordinal, 4))
                if offset >= 0:
                    fields.append((offset, field, attrs))
        return size, fields

    def static_field(self, owner, offset, *, initialization_proven=False, own_initializer=False, read=False):
        """Find the containing member and exclude overlap across its entire registered extent."""
        layout = self.layout
        definition = layout.types[owner]
        if definition["genericContainerIndex"] >= 0 or layout.bits[owner] & 2:
            raise Gap("static storage requires a concrete nongeneric class")
        first = definition["methodStart"]
        if not (initialization_proven or own_initializer) and (layout.bits[owner] & 8 or any(
                m["name"] == ".cctor" for m in layout.methods[first:first + definition["methodCount"]])):
            raise Gap("static field requires managed class initialization")
        size, members = self.static_layout(owner)
        base = max((start for start, _, _ in members if start <= offset), default=None)
        matches = [(field, attrs) for start, field, attrs in members if start == base]
        if len(matches) != 1 or definition["flags"] & 0x18 == 0x10:
            raise Gap("unproven static field layout")
        field, attrs = matches[0]
        # A guarded read observes the current field, including during
        # recursive initialization. Never fold initonly into a constant.
        # Unguarded reads need either a proven startup initializer or
        # a class with no declared initializer.
        if attrs & 0x100 or attrs & 0x20 and not (own_initializer or read):
            raise Gap("unsupported registered static field storage")
        try:
            kind = layout.kind(field["typeIndex"])
        except Gap:
            kind = layout.signature_kind(field["typeIndex"])
            if not layout.is_ref(kind):
                raise
        width = static_extent(layout, kind)
        if width is None or base + width > size or layout.is_ref(kind) and base % 8:
            raise Gap("unsupported registered static field storage")
        if offset != base and (offset >= base + width or not isinstance(kind, int) or layout.bits[kind] & 3 != 1):
            raise Gap("unproven static field layout")
        for start, other, _ in members:
            if other is field or start >= base + width:
                continue
            other_kind = layout.signature_kind(other["typeIndex"])
            other_width = static_extent(layout, other_kind)
            if other_width is None or base < start + other_width:
                raise Gap("static field may alias another member")
        names = {identifier(f["name"]) for f in layout.fields[definition["fieldStart"]:
                                                definition["fieldStart"] + definition["fieldCount"]]}
        name = f"__GreaStatic_{field['index']}"
        while name in names:
            name += "_"
        return Field(field["index"], owner, name, kind, base, static=True)

    def scalar_static_field(self, owner, offset, **options):
        field = self.static_field(owner, offset, **options)
        if isinstance(field.kind, int) and self.layout.bits[field.kind] & 3 == 1:
            raise Gap("unsupported registered static field storage")
        return field

    def instance(self, index):
        count, table = self.generic_instances
        if not 0 <= index < count:
            raise Gap("generic instance index outside registration")
        address = self.elf.pointer(table + 8*index)
        count, types = self.elf.table(address, 8)
        arguments = [self.type_indices.get(self.elf.pointer(types + 8*i)) for i in range(count)]
        return {"index": index, "rva": address, "typeIndices": arguments}

    def entity(self, tag, index):
        layout, elf = self.layout, self.elf
        if tag in (1, 2):
            ptr = elf.pointer(layout.type_ptrs + 8*index)
            datum, bits = layout.descriptor(index)
            entity = {"typeIndex": index, "descriptorRva": ptr, "typeCode": bits >> 16 & 255}
            if entity["typeCode"] in (0x11, 0x12) and datum < len(layout.types):
                entity["typeDefinitionIndex"] = datum
                if tag == 1:
                    size, fields = self.static_layout(datum)
                    if fields:
                        entity["staticStorage"] = {"classPointerOffset": 0xb8, "size": size,
                                                   "fields": [{"offset": offset, "fieldIndex": f["index"],
                                                               "name": f["name"], "typeIndex": f["typeIndex"]}
                                                              for offset, f, _ in fields]}
            elif entity["typeCode"] == 0x15:
                generic = elf.pointer(ptr)
                entity["genericClassRva"] = generic
                entity["genericDefinitionTypeIndex"] = self.type_indices.get(elf.pointer(generic))
                args = elf.pointer(generic + 8)
                if args:
                    count, items = elf.table(args, 8)
                    entity["genericInstance"] = {"rva": args, "typeIndices": [
                        self.type_indices.get(elf.pointer(items + 8*i)) for i in range(count)]}
            return entity
        if tag == 5:
            return {"stringLiteralIndex": index, "value": string_literal(layout, index)}
        if tag in (4, 7):
            table, _ = layout.tables[22]
            owner, ordinal = struct.unpack_from("<ii", layout.raw, table + 8*index)
            if not 0 <= owner < layout.type_count:
                raise Gap("field reference owner is outside registration")
            datum, bits = layout.descriptor(owner)
            if bits >> 16 & 255 == 0x15:
                desc = elf.pointer(layout.type_ptrs + 8*owner)
                generic = elf.pointer(desc)
                definition_index = self.type_indices.get(elf.pointer(generic))
                if definition_index is not None:
                    datum, bits = layout.descriptor(definition_index)
            if bits >> 16 & 255 not in (0x11, 0x12) or not datum < len(layout.types):
                raise Gap("field reference has no concrete declaring TypeDef")
            definition = layout.types[datum]
            if not 0 <= ordinal < definition["fieldCount"]:
                raise Gap("field reference is outside its declaring TypeDef")
            field = layout.fields[definition["fieldStart"] + ordinal]
            return {"fieldRefIndex": index, "declaringTypeIndex": owner, "fieldIndex": field["index"],
                    "typeDefinitionIndex": datum, "name": field["name"], "token": field["token"]}
        entity = {}
        if tag == 6:
            _, table = self.method_specs
            spec_index = index
            index, cls, method = struct.unpack_from("<iii", elf.data, elf.offset(table + 12*index, 12))
            if not 0 <= index < len(layout.methods):
                raise Gap("MethodSpec refers to an invalid MethodDef")
            entity = {"methodSpecRva": table + 12*spec_index, "classInstance": self.instance(cls) if cls != -1 else None,
                      "methodInstance": self.instance(method) if method != -1 else None,
                      "registeredGenericBodyRva": self.generic_method_addresses.get(spec_index)}
        method = layout.methods[index]
        return entity | {"methodIndex": index, "declaringTypeDefinitionIndex": method["declaringType"],
                         "name": method["name"], "token": method["token"], "methodRva": layout.method_address(method)}

    def write_receipt(self, output):
        aliases = defaultdict(list)
        for address in self.elf.relocations:
            try:
                slot = self.relocated_slot(address)
            except (ValueError, struct.error):
                continue
            aliases[slot].append(address)
        count, table = self.usage_table
        registered = set()
        skipped = 0
        for i in range(count):
            try:
                slot = self.direct_slot(self.elf.pointer(table + 8*i))
            except (ValueError, struct.error):
                skipped += 1
                continue
            aliases[slot]
            registered.add(slot[0])
        for slot in self.observed_slots:
            aliases[slot]
        totals = Counter()
        digest = hashlib.sha256()
        name = "global-addresses.jsonl"
        with (output / name).open("wb") as handle:
            for (address, tag, index), locations in sorted(aliases.items()):
                row = {"rva": address, "kind": USAGES[tag], "index": index, "relocationRvas": sorted(locations),
                       "registrationEntry": address in registered,
                       "observedByLowering": (address, tag, index) in self.observed_slots}
                try:
                    row["entity"] = self.entity(tag, index)
                except (ValueError, struct.error) as exc:
                    row["reason"] = str(exc)
                totals[row["kind"]] += 1
                data = (json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n").encode()
                handle.write(data)
                digest.update(data)
        return {"schemaVersion": 1, "ledger": name, "sha256": digest.hexdigest(),
                "counts": dict(totals), "codeRegistration": self.layout.code_reg,
                "metadataRegistration": self.layout.meta_reg,
                "initializers": [self.initializers[address] for address in sorted(self.initializers)],
                "usageTable": {"rva": table, "count": count, "unresolved": skipped}}
