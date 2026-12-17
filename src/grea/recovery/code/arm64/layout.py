"""Resolve v29 method slots and concrete field types against native registration."""

from collections import Counter
from dataclasses import dataclass
from functools import cached_property, lru_cache
import re
import struct

from grea.recovery.code.wasm.il2cpp_images import images
from grea.recovery.code.wasm.unity_method_overlay import owner_names
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29


class Gap(ValueError):
    """The input is valid but its semantics are outside the implemented subset."""


PRIMITIVE = {1: "void", 2: "bool", 3: "char", 4: "sbyte", 5: "byte", 6: "short", 7: "ushort",
             8: "int", 9: "uint", 10: "long", 11: "ulong", 12: "float", 13: "double",
             14: "string", 24: "nint", 25: "nuint", 28: "object"}
WIDTH = dict(bool=1, char=2, sbyte=1, byte=1, short=2, ushort=2, int=4, uint=4,
             long=8, ulong=8, nint=8, nuint=8, float=4, double=8, string=8, object=8)
VECTOR_ELEMENTS = frozenset(("object","bool","byte","int","uint","long","ulong","float","double","char","string"))
VECTOR_TYPES = frozenset(k+"[]" for k in VECTOR_ELEMENTS)
MATRIX_TYPES = frozenset(k+"[,]" for k in VECTOR_ELEMENTS)


def identifier(name):
    name = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    return ("_" + name if not name or name[0].isdigit() else name)


@dataclass(frozen=True)
class Field:
    index: int
    owner: int
    name: str
    kind: object
    offset: int
    static: bool = False


@dataclass(frozen=True)
class ClosedReference:
    definition: int
    arguments: tuple


@dataclass(frozen=True)
class OutStruct:
    definition: int
    size: int


@dataclass(frozen=True)
class ValueVector:
    element: int


@dataclass(frozen=True)
class ReferenceVector:
    element: object
    rank: int = 1


@dataclass(frozen=True)
class Pointer:
    element: str


@dataclass(frozen=True)
class ByReference:
    element: object
    direction: str


@dataclass(frozen=True)
class RefClass:
    definition: int | ClosedReference | ReferenceVector
    direction: str = "ref"


def list_enumerator(layout, tid):
    return (layout.assembly[tid]=="mscorlib" and layout.names[tid]==("System.Collections.Generic","List`1.Enumerator")
            and layout.bits[tid]&1 and layout.types[tid]["flags"]&7==2)


def hashset_enumerator(layout, tid):
    return (layout.assembly[tid] == "System.Core" and layout.names[tid] == ("System.Collections.Generic", "HashSet`1.Enumerator")
            and layout.bits[tid] & 3 == 1 and layout.types[tid]["flags"] & 7 == 2)


def dictionary_values_member(layout,tid):
    namespace,name=layout.names[tid]
    if (namespace!="System.Collections.Generic" or name not in ("Dictionary`2.ValueCollection","Dictionary`2.ValueCollection.Enumerator")
            or layout.assembly[tid]!="mscorlib"
            or layout.types[tid]["flags"]&7!=2): return False
    return (name=="Dictionary`2.ValueCollection" and not layout.bits[tid]&1 or
            name=="Dictionary`2.ValueCollection.Enumerator" and layout.bits[tid]&3==1)


def async_framework_type(layout, tid, namespace, name):
    return (isinstance(tid, int) and layout.assembly[tid] == "mscorlib"
            and layout.names[tid] == (namespace, name) and layout.types[tid]["flags"] & 7 == 1)


def task_awaiter(layout, kind):
    return (isinstance(kind, ClosedReference) and len(kind.arguments) == 1
            and async_framework_type(layout, kind.definition, "System.Runtime.CompilerServices", "TaskAwaiter`1"))


class Layout:
    def __init__(self, raw, elf, code_reg, meta_reg):
        self.raw, self.elf = raw, elf
        self.meta_reg, self.code_reg = meta_reg, code_reg
        # Keep caches tied to this input. A long-lived MCP server may recover
        # several unrelated binaries in the same process.
        for attr in ("descriptor", "instance_fields", "field_map", "payload", "signature_kind", "value_record"):
            setattr(self, attr, lru_cache(maxsize=None)(getattr(self, attr)))
        data = _metadata_v29(raw)
        self.types, self.fields, self.methods = data["types"], data["fields"], data["methods"]
        self.names = owner_names(self.types, range(len(self.types)))
        self.tables = [struct.unpack_from("<II", raw, 8 + 8*i) for i in range(31)]
        self.assembly = {}
        self.module = {}
        self.assemblies = []
        for i, (name, indices, _, _) in enumerate(images(raw, len(self.types))):
            image_name_idx = struct.unpack_from("<I", raw, self.tables[20][0] + i*40)[0]
            module = self.string(image_name_idx)
            self.assemblies.append(name)
            for tid in indices:
                self.assembly[tid], self.module[tid] = name, module
        if len(self.assembly) != len(self.types):
            raise ValueError("Some type definitions have no image")
        self.bits = [struct.unpack_from("<I", raw, self.tables[19][0] + 88*i + 80)[0] for i in range(len(self.types))]
        self.type_count, self.type_ptrs = elf.table(meta_reg + 0x30, 8)
        offset_count, self.offset_ptrs = elf.table(meta_reg + 0x50, 8)
        sizes_count, self.size_ptrs = elf.table(meta_reg + 0x60, 8)
        if offset_count != len(self.types) or sizes_count != len(self.types):
            raise ValueError("TypeDefs disagree with the native field/size tables")
        # v29 and v29.1 differ by two pointer entries before codeGenModules.
        candidates = []
        module_addresses = []
        expected = {self.string(struct.unpack_from("<I", raw, self.tables[20][0] + i*40)[0])
                    for i in range(len(self.assemblies))}
        for pair in (0x68, 0x78):
            if elf.u64(code_reg + pair) != len(expected):
                continue
            count, array = elf.table(code_reg + pair, 8)
            modules = {}
            addresses = {}
            for i in range(count):
                module = elf.pointer(array + i*8)
                name = elf.name(elf.pointer(module))
                modules[name] = elf.table(module+8,8)
                addresses[name] = module
            if set(modules) == expected:
                candidates.append(modules)
                module_addresses.append(addresses)
        if len(candidates) != 1:
            raise ValueError("Cannot bind a unique code module array to metadata images")
        self.slots = candidates[0]
        self.module_addresses = module_addresses[0]

    @cached_property
    def globals(self):
        from .global_memory import GlobalIndex
        return GlobalIndex(self)

    def string(self, index):
        start, size = self.tables[2]
        if not 0 <= index < size:
            raise ValueError("Metadata name index outside heap")
        stop = self.raw.find(b"\0", start + index, start + size)
        if stop < 0:
            raise ValueError("Unterminated metadata name")
        return self.raw[start + index:stop].decode()

    def descriptor(self, idx):
        if not 0 <= idx < self.type_count:
            raise ValueError("Invalid registered type index")
        addr = self.elf.pointer(self.type_ptrs + idx*8)
        return struct.unpack_from("<QI", self.elf.data, self.elf.offset(addr, 12))

    def kind(self, idx):
        datum, bits = self.descriptor(idx)
        if bits & 0x7F000000:
            raise Gap("byref, pinned or modified type")
        code = bits >> 16 & 255
        if code in PRIMITIVE:
            return PRIMITIVE[code]
        if code in (0x11, 0x12) and datum < len(self.types):
            if bool(self.bits[datum] & 1) != (code == 0x11):
                raise Gap("unproven value/reference layout")
            if self.types[datum]["genericContainerIndex"] < 0:
                return datum
        raise Gap("unsupported registered signature type")

    def type_name(self, kind):
        if isinstance(kind, str):
            return kind
        if isinstance(kind, Pointer):
            return kind.element + "*"
        if isinstance(kind, ByReference):
            return kind.direction + " " + self.type_name(kind.element)
        if isinstance(kind, ReferenceVector):
            return self.type_name(kind.element) + "[" + "," * (kind.rank - 1) + "]"
        if isinstance(kind, ClosedReference):
            return self.type_name(kind.definition) + "<" + ", ".join(map(self.type_name, kind.arguments)) + ">"
        return identifier(self.types[kind]["name"]) + "_T" + str(kind)

    @cached_property
    def signature_registration(self):
        from .player_registration import PlayerRegistration

        return PlayerRegistration(self)

    @cached_property
    def instance_layouts(self):
        from .inflated_bases import InstanceLayouts

        return InstanceLayouts(self)

    def signature_kind(self, idx):
        from .player_specializations import projected_signature_kind

        return projected_signature_kind(self.signature_registration, idx)

    def value_record(self, kind):
        from .player_aggregates import registered_value_record

        return registered_value_record(self, kind)

    def is_ref(self, kind):
        if isinstance(kind,(ReferenceVector,ValueVector)): return True
        if isinstance(kind,ClosedReference):
            return not self.bits[kind.definition]&1
        return (kind in ("string", "object") or isinstance(kind,str) and (kind in VECTOR_TYPES or kind in MATRIX_TYPES)
                or isinstance(kind,int) and not self.bits[kind]&1)

    def field_map(self, owner):
        if self.types[owner]["flags"] & 0x18 == 0x10:
            raise Gap("explicit layout may alias fields")
        result = {}
        for field in self.instance_fields(owner):
            result[field.offset] = field if field.offset not in result else None
        return result

    def instance_fields(self, owner):
        t = self.types[owner]
        ptr = self.elf.pointer(self.offset_ptrs + owner*8)
        if not ptr:
            return ()
        fields = []
        names = Counter()
        for number in range(t["fieldCount"]):
            field = self.fields[t["fieldStart"] + number]
            _, flags = self.descriptor(field["typeIndex"])
            if flags & (0x10 | 0x40):  # static and literal fields are not part of the instance
                continue
            offset = struct.unpack_from("<i", self.elf.data, self.elf.offset(ptr + number*4, 4))[0]
            if self.bits[owner] & 1:
                offset -= 16  # unbox the two pointer-sized object header members
            safe_name = identifier(field["name"])
            names[safe_name] += 1
            try:
                kind = self.kind(field["typeIndex"])
            except Gap:
                kind = None
            name = safe_name if names[safe_name] == 1 else safe_name + "_F" + str(field["index"])
            fields.append(Field(field["index"], owner, name, kind, offset))
        return tuple(fields)

    def payload(self, kind):
        """A single scalar in an unboxed, exactly-sized value type occupies the corresponding ABI register."""
        if not isinstance(kind, int) or not self.bits[kind] & 1:
            return None
        if self.types[kind]["flags"] & 0x18 == 0x10:
            from .explicit_words import explicit_word

            word = explicit_word(self, kind)
            if word:
                return word
        values = self.field_map(kind)
        field = values.get(0)
        if len(values) != 1 or not field or field.kind not in WIDTH or self.is_ref(field.kind):
            raise Gap("non-scalar value layout")
        ptr = self.elf.pointer(self.size_ptrs + kind*8)
        if not ptr or struct.unpack_from("<I", self.elf.data, self.elf.offset(ptr, 4))[0] != 16 + WIDTH[field.kind]:
            raise Gap("padded value layout")
        return field

    def scalar(self, kind):
        field = self.payload(kind)
        return field.kind if field else kind

    def method_address(self, method):
        owner = method["declaringType"]
        count, table = self.slots[self.module[owner]]
        slot = int(method["token"], 16) & 0xFFFFFF
        if not 1 <= slot <= count:
            raise ValueError("Method token exceeds module pointer table")
        return self.elf.pointer(table + 8*(slot - 1))

    def parameters(self, method, resolve=None):
        start, size = self.tables[10]
        first, count = method["parameterStart"], method["parameterCount"]
        if count and (first < 0 or first + count > size // 12):
            raise ValueError("Invalid method parameter range")
        seen = set()
        for i in range(count):
            name, _, idx = struct.unpack_from("<IIi", self.raw, start + 12*(first+i))
            label = identifier(self.string(name))
            if re.fullmatch(r"v\d+", label) or label == "this":
                label += "_arg"
            if label in seen:
                label += "_P" + str(i)
            seen.add(label)
            yield (resolve or self.kind)(idx), label


def method_name(method):
    return identifier(method["name"]) + "_M" + str(method["index"])
