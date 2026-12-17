"""Prove registered aggregate layouts and their AArch64 transfers."""

from dataclasses import dataclass, replace
import re
import struct
import json

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

from .closed_values import closed_value, inflated_fields
from .components import cs_name, encoded_slot, exact_body, qualified, storage_name
from .layout import ByReference, Gap, Pointer, WIDTH
from .padded_words import padded_transfer
from .player_calls import Operand, number, packed_color32
from .record_lanes import leaf_width, mark_lane, resolve_reference_field


@dataclass(frozen=True)
class RecordLeaf:
    offset: int
    path: tuple
    size: int

    @property
    def kind(self):
        return self.path[-1].kind

    def access(self, base):
        return base + "".join(".@" + field.name for field in self.path)


@dataclass(frozen=True)
class ValueRecord:
    size: int
    alignment: int
    leaves: tuple
    register_layout: bool
    typed_lanes: bool

    @property
    def hfa(self):
        first = self.leaves[0]
        if (1 <= len(self.leaves) <= 4 and first.kind in ("float", "double")
                and self.size == len(self.leaves) * first.size
                and all(leaf.kind == first.kind and leaf.offset == i * first.size for i, leaf in enumerate(self.leaves))):
            return first.kind
        return None

    def chunks(self):
        """Group complete fields per word. Consumers must check each field at its actual bit offset."""
        end = 0
        chunks = [[] for _ in range((self.size + 7) // 8)]
        for leaf in self.leaves:
            if (leaf.offset < end or leaf.offset != end and not self.register_layout or leaf.offset % 8 + leaf.size > 8
                    or leaf.offset + leaf.size > self.size):
                raise Gap("aggregate register contains unproven padding")
            chunks[leaf.offset // 8].append(leaf)
            end = leaf.offset + leaf.size
        if (any(not chunk or chunk[0].offset % 8 for chunk in chunks)
                or end != self.size and not (self.register_layout or self.typed_lanes)):
            raise Gap("aggregate register contains unproven padding")
        return chunks


def registered_value_record(layout, kind, active=()):
    """Check complete unboxed field intervals against IL2CPP's registered size."""
    closed = closed_value(layout, kind)
    owner = kind.definition if closed else kind
    if (not isinstance(owner, int) or layout.bits[owner] & 3 != 1 or kind in active or len(active) >= 8
            or not closed and layout.types[owner]["genericContainerIndex"] >= 0):
        raise Gap("non-scalar value layout")
    flags = layout.types[owner]["flags"] & 0x18
    explicit = flags == 0x10
    if explicit:
        from .explicit_words import explicit_word

        word = explicit_word(layout, owner)
        if word:
            # Take one snapshot of the shared bytes. Overlapping leaves
            # would duplicate both ABI inputs and differential writes.
            size = WIDTH[word.kind]
            return ValueRecord(size, size, (RecordLeaf(0, (word,), size),), True, False)
    default_packing = bool(layout.bits[owner] & 0x400)
    register_layout = flags == 8 and default_packing
    address = layout.elf.pointer(layout.size_ptrs + 8 * owner)
    if not address:
        raise Gap("unregistered value size")
    size = struct.unpack_from("<I", layout.elf.data, layout.elf.offset(address, 4))[0] - 16
    if not (closed and size == -16) and not 0 < size <= 4096:
        raise Gap("value size outside aggregate profile")
    leaves, alignment, end, typed_lanes = [], 1, 0, False
    fields = inflated_fields(layout, kind) if closed else sorted(layout.instance_fields(kind), key=lambda f: f.offset)
    for field in fields:
        field = resolve_reference_field(layout, field, include_values=True)
        width = leaf_width(layout, field.kind)
        if width is not None:
            align = width
            members = (RecordLeaf(0, (), width),)
            typed_lanes |= layout.is_ref(field.kind) or isinstance(field.kind, int) or field.kind in ("nint", "nuint")
        elif closed_value(layout, field.kind) or isinstance(field.kind, int) and layout.bits[field.kind] & 3 == 1:
            nested = registered_value_record(layout, field.kind, (*active, kind))
            width, align, members = nested.size, nested.alignment, nested.leaves
            register_layout &= nested.register_layout
            typed_lanes |= nested.typed_lanes
        else:
            raise Gap("non-scalar value layout")
        natural = (end + align - 1) & -align
        if closed:
            if field.offset not in (-16, natural) or not register_layout:
                raise Gap("unproven closed generic value ABI")
            field = replace(field, offset=natural)
        if field.offset < end:
            raise Gap("explicit layout may alias fields" if explicit else "overlapping value fields")
        if field.offset + width > (4096 if closed else size):
            raise Gap("value field exceeds registered size")
        if field.offset != natural:
            register_layout = False
        leaves.extend(RecordLeaf(field.offset + member.offset, (field, *member.path), member.size) for member in members)
        alignment = max(alignment, align)
        end = field.offset + width
    if not leaves:
        raise Gap("value layout has no proven fields")
    expected = (end + alignment - 1) & -alignment
    if closed:
        if size not in (-16, expected):
            raise Gap("unproven closed generic value ABI")
        size = expected
    register_layout &= size == expected
    return ValueRecord(size, alignment, tuple(leaves), register_layout, typed_lanes)


def abi_record(lowerer, kind):
    if closed_value(lowerer.layout, kind):
        return lowerer.layout.value_record(kind)
    if not isinstance(kind, int) or lowerer.layout.bits[kind] & 3 != 1:
        return None
    try:
        if lowerer.layout.payload(kind):
            return None
    except Gap:
        pass
    record = lowerer.layout.value_record(kind)
    if not record.register_layout:
        raise Gap("unproven aggregate ABI alignment")
    return record


def abi_registers(lowerer, kind, gp, fp, record):
    if record and record.hfa:
        bank = "s" if record.hfa == "float" else "d"
        end = fp + len(record.leaves)
        regs, fp = [bank + str(i) for i in range(fp, end)], end
    elif record or isinstance(kind, (ByReference, Pointer)):
        count = (record.size + 7) // 8 if record and record.size <= 16 else 1
        regs, gp = ["x" + str(i) for i in range(gp, gp + count)], gp + count
    else:
        scalar = lowerer.layout.scalar(kind)
        if scalar in ("float", "double"):
            regs, fp = [("s" if scalar == "float" else "d") + str(fp)], fp + 1
        else:
            if scalar not in WIDTH and not lowerer.layout.is_ref(scalar):
                raise Gap("unproven scalar ABI")
            regs, gp = [("x" if lowerer.layout.is_ref(scalar) or WIDTH[scalar] == 8 else "w") + str(gp)], gp + 1
    if max(gp, fp) > 8:
        raise Gap("stack argument")
    return regs, gp, fp


def abi_inputs(lowerer, kind, expression, record):
    from .lowering import ManagedAddress, Value

    if not record:
        if isinstance(kind, Pointer):
            lowerer.features.add("registered-pointer")
            return [Value(kind, expression, 64)]
        if isinstance(kind, ByReference):
            if isinstance(kind.element, int) and lowerer.layout.bits[kind.element] & 3 == 1:
                use_record(lowerer, lowerer.layout.value_record(kind.element))
            lowerer.features.add("managed-byref")
            return [Value(ManagedAddress(kind.element, kind.direction), expression, 64)]
        val = lowerer.unbox(kind, expression)
        if val.kind in ("float", "double"):
            return [val]
        storage = WIDTH.get(val.kind, 8) * 8
        return [replace(val, high_unknown=val.width < 64, defined_low=storage if storage < 32 else 0)]
    use_record(lowerer, record)
    if closed_value(lowerer.layout, kind):
        lowerer.features.add("closed-generic-value-abi")
    if record.hfa:
        lowerer.features.add("homogeneous-float-aggregate")
        return [Value(leaf.kind, leaf.access(expression), leaf.size * 8) for leaf in record.leaves]
    if record.size > 16:
        lowerer.features.add("indirect-value-argument")
        return [Value(ManagedAddress(kind, "byval"), expression, 64)]
    lowerer.features.add("integer-register-aggregate")
    return [pack_word(lowerer, chunk, [leaf.access(expression) for leaf in chunk]) for chunk in record.chunks()]


def pack_word(lowerer, leaves, expressions):
    from .lowering import Value, unsigned

    mask = booleans = 0
    parts = []
    for leaf, expression in zip(leaves, expressions, strict=True):
        mark_lane(lowerer, leaf)
        if lowerer.layout.is_ref(leaf.kind):
            if len(leaves) != 1 or leaf.offset % 8:
                raise Gap("managed reference does not occupy a full register lane")
            return Value(leaf.kind, expression, 64, reference_lane=True)
        val = lowerer.unbox(leaf.kind, expression)
        if leaf.kind in ("float", "double"):
            val = lowerer.bitcast(val, "w0" if leaf.size == 4 else "x0")
        unsigned_kind = {1: "byte", 2: "ushort", 4: "uint", 8: "ulong"}[leaf.size]
        bits = f"(ulong)({unsigned_kind})({unsigned(val, 64)})"
        shift = (leaf.offset - leaves[0].offset) * 8
        mask |= ((1 << (8 * leaf.size)) - 1) << shift
        if leaf.kind == "bool":
            booleans |= 1 << shift
        parts.append(f"({bits} << {shift})" if shift else bits)
    # Ordinary arithmetic can only rely on the consecutive low bits. An
    # explicit bit selection or a typed consumer can also read higher islands.
    low = (mask ^ (mask + 1)).bit_length() - 1
    return Value("ulong", "(" + " | ".join(parts) + ")", 64, defined_low=low if low < 64 else 0,
                 aggregate_mask=mask if mask >> low else 0, boolean_bytes=booleans)


def unpack_word(lowerer, value, leaf, offset, *, storage=False):
    from .lowering import Value, unsigned

    shift = (leaf.offset - offset) * 8
    if shift < 0 or not value.covers(((1 << (8 * leaf.size)) - 1) << shift):
        raise Gap("unproven aggregate result bits")
    mark_lane(lowerer, leaf)
    if lowerer.layout.is_ref(leaf.kind):
        if shift or leaf.offset % 8:
            raise Gap("managed reference does not occupy a full register lane")
        return lowerer.convert(value, leaf.kind)
    bits = unsigned(replace(value, defined_low=0), value.width)
    if shift:
        bits = f"({bits} >> {shift})"
    if leaf.kind == "bool":
        if value.immediate is not None and (value.immediate >> shift) & 255 in (0, 1):
            return "true" if (value.immediate >> shift) & 1 else "false"
        if value.boolean_bytes & (1 << shift):
            return f"((byte)({bits}) != 0)"
        raise Gap("unproven packed boolean byte")
    width = 32 if leaf.size < 8 else 64
    kind = "uint" if width == 32 else "ulong"
    raw = Value(kind, f"({kind})({bits})", width)
    if leaf.kind in ("float", "double"):
        if storage:
            from .player_blocks_support import scalar_field_bitcast

            raw = scalar_field_bitcast(lowerer, raw, leaf.size, True)
        else:
            raw = lowerer.bitcast(raw, "s0" if leaf.size == 4 else "d0")
    return lowerer.convert(raw, leaf.kind)


def use_record(lowerer, record):
    lowerer.fields.update(field for leaf in record.leaves for field in leaf.path)


def record_expression(lowerer, kind, record, values):
    use_record(lowerer, record)
    if record.hfa:
        expressions = [lowerer.convert(val, leaf.kind) for leaf, val in zip(record.leaves, values, strict=True)]
    else:
        expressions = [unpack_word(lowerer, values[leaf.offset // 8], leaf, leaf.offset & -8) for leaf in record.leaves]
    return record_initializer(lowerer, kind, record, expressions)


def record_initializer(lowerer, kind, record, expressions):
    initializer = {}
    for leaf, expression in zip(record.leaves, expressions, strict=True):
        node = initializer
        for field in leaf.path[:-1]:
            node = node.setdefault(field, {})
        node[leaf.path[-1]] = expression

    def build(tid, fields):
        members = ", ".join(f"@{field.name} = {build(field.kind, value) if isinstance(value, dict) else value}"
                            for field, value in fields.items())
        return f"new {lowerer.layout.type_name(tid)} {{ {members} }}"

    return build(kind, initializer)


def abi_result(lowerer, kind, record, regs):
    if record:
        lowerer.features.add("homogeneous-float-aggregate" if record.hfa else "integer-register-aggregate")
    names, _, _ = abi_registers(lowerer, kind, 0, 0, record)
    return abi_expression(lowerer, kind, record, names, regs)


def abi_expression(lowerer, kind, record, names, regs):
    from .lowering import read_reg

    if record and not record.hfa:
        # A short final chunk does not require unspecified upper bits.
        names = ["w" + name[1:] if chunk[-1].offset % 8 + chunk[-1].size <= 4 else name
                 for name, chunk in zip(names, record.chunks(), strict=True)]
    values = [read_reg(regs, name) for name in names]
    return record_expression(lowerer, kind, record, values) if record else lowerer.convert(values[0], kind)


def record_storage(lowerer, op, reg, receiver, offset, regs, lines, writes):
    from .lowering import storage_width

    address = receiver.kind
    record = lowerer.layout.value_record(address.element)
    store = op.startswith("st")
    if address.mode == "byval" and store:
        from .address_arguments import private_parameter

        if not private_parameter(lowerer, receiver) or record.size <= 16 or record.hfa or not record.register_layout:
            raise Gap("write to indirect by-value argument")
        lowerer.features.add("mutable-indirect-parameter")
    if address.mode == "in" and store:
        raise Gap("write to read-only managed address")
    checked = address.mode in ("out", "result")
    width = 16 if reg.startswith("q") else storage_width(op, reg)
    leaves = [leaf for leaf in record.leaves if offset <= leaf.offset < offset + width]
    owner = getattr(address.element, "definition", address.element)
    if checked and store:
        from .explicit_words import explicit_word

        if explicit_word(lowerer.layout, owner):
            # C# definite assignment tracks every alias. Set the whole
            # out value at the exact native write, never zero it on entry.
            if offset or width != record.size:
                raise Gap("aggregate access includes padding or a partial field")
            lowerer.access_storage(op, reg, owner, receiver.text, regs, lines)
            writes.add((receiver.text, 0))
            return
        # The x8 local starts at default. An out parameter, in contrast,
        # still requires definite assignment of all its overlapping views.
        if address.mode == "out" and any(
                len(leaf.path) > 1 and explicit_word(lowerer.layout, leaf.path[-1].owner) for leaf in leaves):
            raise Gap("explicit layout may alias fields")
    if (checked and store and record.register_layout and not lowerer.layout.bits[owner] & 0x10000
            and 0 <= offset <= record.size - width and sum(leaf.size for leaf in leaves) < width
            and not any(leaf.offset < offset < leaf.offset + leaf.size for leaf in record.leaves)
            and all(leaf.offset + leaf.size <= offset + width for leaf in leaves)):
        from .padded_words import clear_result

        # Padding of the zeroed x8 local has no member to write. Other outputs
        # must not drop a store that defines nothing.
        if (leaves or address.mode == "result") and clear_result(lowerer, reg, receiver.text, leaves, regs, lines):
            writes.update((receiver.text, leaf.offset) for leaf in leaves)
            return
    if (record.register_layout and not lowerer.layout.bits[owner] & 0x10000
            and 0 <= offset <= record.size - width
            and sum(leaf.size for leaf in leaves) < width
            and (not checked or store or all((receiver.text, leaf.offset) in writes for leaf in leaves))
            and padded_transfer(lowerer, op, reg, receiver.text, offset, width, leaves, regs, lines, live=True)):
        if checked and store:
            writes.update((receiver.text, leaf.offset) for leaf in leaves)
        return
    end = offset
    for leaf in leaves:
        if leaf.offset != end or end + leaf.size > offset + width:
            raise Gap("aggregate access includes padding or a partial field")
        if checked and not store and (receiver.text, end) not in writes:
            raise Gap("read of unassigned aggregate field")
        end += leaf.size
    if end != offset + width:
        raise Gap("aggregate access includes padding or a partial field")
    if len(leaves) == 1:
        leaf, = leaves
        mark_lane(lowerer, leaf)
        lowerer.access_storage(op, reg, leaf.kind, leaf.access(receiver.text), regs, lines)
    else:
        transfer_record_words(lowerer, op, reg, receiver.text, offset, width, leaves, regs, lines)
        lowerer.features.add("packed-value-memory-transfer")
    # Nested lanes name every containing member, so each must be declared.
    lowerer.fields.update(field for leaf in leaves for field in leaf.path)
    if checked and store:
        writes.update((receiver.text, leaf.offset) for leaf in leaves)


def transfer_record_words(lowerer, op, reg, base, offset, width, leaves, regs, lines):
    from .lowering import Value, integer, read_reg, reg_key
    from .player_blocks_support import scalar_field_bitcast

    if op not in ("ldr", "ldur", "str", "stur", "strh", "ldrh") or reg[0] not in "wxsdq":
        raise Gap("unsupported packed aggregate access")
    references = [leaf for leaf in leaves if lowerer.layout.is_ref(leaf.kind)]
    if references:
        if (width != 16 or reg[0] != "q" or offset % 8
                or any(leaf.size != 8 or leaf.offset % 8 for leaf in references)):
            raise Gap("packed aggregate access crosses a managed reference lane")
        lowerer.features.add("managed-vector-snapshot")
    chunks = [[leaf for leaf in leaves if start <= leaf.offset < start + 8] for start in range(offset, offset + width, 8)]
    if any(sum(leaf.size for leaf in chunk) != min(width, 8) for chunk in chunks):
        raise Gap("packed aggregate leaf crosses a word boundary")
    if op.startswith("ld"):
        values = []
        for chunk in chunks:
            value = pack_word(lowerer, chunk, [leaf.access(base) for leaf in chunk])
            lowerer.locals += 1
            name = f"{lowerer.local_prefix}{lowerer.locals}"
            lines.append(f"var {name} = {value.text};")
            values.append(replace(value, text=name))
        if width == 16:
            # Reference snapshots may only be copied as complete typed words.
            # Keep them out of scalar bitcasts and SIMD permutations.
            val = Value("vector-refs" if references else "vector-bits", "", 128, parts=tuple(values))
        elif width <= 4:
            val = Value("uint", f"(uint){values[0].text}", 32)
        else:
            val = values[0]
        if reg[0] in "sd":
            val = scalar_field_bitcast(lowerer, val, width, True)
        regs[reg_key(reg)] = val
        return
    if width == 16:
        source = regs.get(reg_key(reg))
        if (source is None or source.kind not in ("vector-bits", "simd-immediate", "vector-refs")
                or source.width != 128 or len(source.parts) != 2):
            raise Gap("unbound aggregate vector copy")
        values = source.parts
    else:
        value = read_reg(regs, reg)
        if reg[0] in "sd":
            value = scalar_field_bitcast(lowerer, value, width, False)
        values = (value,)
    for chunk, value in zip(chunks, values, strict=True):
        if lowerer.layout.is_ref(value.kind) and not lowerer.layout.is_ref(chunk[0].kind):
            raise Gap("managed reference lane cannot supply scalar bits")
        for leaf in chunk:
            if leaf.kind == "bool":
                if value.immediate is None:
                    raise Gap("unproven packed boolean byte")
                byte = value.immediate >> (8 * (leaf.offset - chunk[0].offset)) & 255
                expression = lowerer.convert(integer(byte, 32), "bool")
            else:
                expression = unpack_word(lowerer, value, leaf, chunk[0].offset, storage=True)
            lines.append(f"{leaf.access(base)} = {expression};")


def field_path(lowerer, owner, offset):
    if lowerer.layout.bits[owner] & 3 == 1:
        try:
            record = lowerer.layout.value_record(owner)
        except Gap:
            pass
        else:
            for leaf in record.leaves:
                if leaf.offset == offset:
                    mark_lane(lowerer, leaf)
                    if len(leaf.path) > 1:
                        lowerer.features.add("nested-value-field")
                        if any(closed_value(lowerer.layout, field.kind) for field in leaf.path):
                            lowerer.features.add("closed-generic-value-abi")
                    if lowerer.layout.types[owner]["flags"] & 0x18 == 0x10:
                        lowerer.features.add("explicit-word" if record.register_layout else "disjoint-explicit-layout")
                    return leaf.path
    fields = lowerer.layout.field_map(owner)
    field = fields.get(offset)
    if field and field.kind is None:
        field = resolve_reference_field(lowerer.layout, field)
        if field.kind is not None:
            lowerer.features.add("registered-reference-field")
    if field and field.kind is not None:
        try:
            lowerer.layout.scalar(field.kind)
            return (field,)
        except Gap:
            pass
    start = max((at for at in fields if at <= offset), default=None)
    outer = fields.get(start)
    if outer and outer.kind is None and lowerer.layout.is_ref(owner):
        outer = resolve_reference_field(lowerer.layout, outer, include_values=True)
        if closed_value(lowerer.layout, outer.kind):
            from .packed_fields import instance_leaves

            record = lowerer.layout.value_record(outer.kind)
            if start % record.alignment or not start <= offset < start + record.size:
                raise Gap("field layout or field type")
            # Recheck all preceding and following extents before projecting a
            # concretely inflated field into the containing class.
            instance_leaves(lowerer.layout, owner, start, start + record.size)
            lowerer.features.add("closed-generic-value-abi")
    if outer and (closed_value(lowerer.layout, outer.kind)
                  or isinstance(outer.kind, int) and lowerer.layout.bits[outer.kind] & 3 == 1):
        record = lowerer.layout.value_record(outer.kind)
        for leaf in record.leaves:
            if start + leaf.offset == offset:
                mark_lane(lowerer, leaf)
                lowerer.features.add("nested-value-field")
                return (outer, *leaf.path)
    raise Gap("field layout or field type")


def static_float_pair(flow,owner,offset):
    """Read a readonly engine vector through the public getter for that exact native field."""
    from .player_enumerators import operations
    layout=flow.layout
    if (not isinstance(owner,int) or layout.assembly[owner]!="UnityEngine.CoreModule"
            or layout.names[owner] not in (("UnityEngine","Vector2"),("UnityEngine","Vector3"))):
        return None
    lanes=out_vector_members(layout,owner)
    if lanes not in (("x","y"),("x","y","z")): return None
    field=flow.registration.static_fields(owner).get(offset)
    if (not field or field.kind!=owner or not field.name.endswith("Vector")
            or layout.descriptor(layout.fields[field.index]["typeIndex"])[1]&0x37!=0x31):
        return None
    prop=field.name.removesuffix("Vector")
    t=layout.types[owner]
    methods=[m for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
             if m["name"]=="get_"+prop and m["flags"]&0x17==0x16 and not m["parameterCount"]
             and flow.registration.kind(m["returnTypeIndex"])==owner]
    if len(methods)!=1: return None
    method,=methods
    address=layout.method_address(method)
    ops=operations(flow,address)
    field_load="s0, s1, [x8"+(f", #{offset:#x}" if offset else "")+"]"
    third=[("ldr",f"s2, [x8, #{offset+8:#x}]")] if len(lanes)==3 else []
    # Capstone spells the small offset 8 in decimal.
    if third and offset==0: third=[("ldr","s2, [x8, #8]")]
    if (len(ops)!=18+len(third) or ops[:2]!=[("str","x20, [sp, #-0x20]!"),("stp","x19, x30, [sp, #0x10]")]
            or [op for op,_ in ops[2:9]]!=["adrp","adrp","ldrb","ldr","tbnz","adrp","ldr"]
            or ops[6]!=("tbnz",f"w8, #0, #{address+48:#x}")
            or ops[9:11]!=[("bl",f"#{flow.helpers['initializeMetadata']:#x}"),("mov","w8, #1")]
            or ops[11]!=("strb",ops[4][1]) or ops[12:]!=[("ldr","x8, [x20]"),("ldp","x19, x30, [sp, #0x10]"),
                ("ldr","x8, [x8, #0xb8]"),("ldp",field_load),*third,("ldr","x20, [sp], #0x20"),("ret","")]): return None
    flag_page=re.fullmatch(r"x19, #(0x[0-9a-f]+)",ops[2][1])
    flag_field=re.fullmatch(r"w8, \[x19(?:, #(0x[0-9a-f]+))?\]",ops[4][1])
    if not flag_page or not flag_field or not layout.elf.zero_byte(int(flag_page[1],16)+int(flag_field[1] or "0",16)): return None
    source=encoded_slot(layout,ops[3][1],ops[5][1],"x20")
    if (source!=encoded_slot(layout,ops[7][1],ops[8][1],"x0") or source[1]!=1
            or flow.registration.kind(source[2])!=owner): return None
    flow.counter+=1
    local="nativeValue"+str(flow.counter)
    managed=qualified(layout,owner)
    expression = f"{managed}.{cs_name(prop)}"
    flow.lines.append(f"{managed} {local} = {expression};")
    if not third and flow.method["name"] == ".ctor":
        flow.prebase_initializer_values.add((local, expression))
    flow.calls.append(dict(pc=flow.pc,method=method["index"],target=address,inlined=True))
    return Operand("floatVectorPrefix",local,(owner,offset),width=64) if third else Operand("structValue",local,owner,width=64)

def indirect_size(flow,kind):
    layout=flow.layout
    if not isinstance(kind,int) or kind not in flow.owners or layout.bits[kind]&3!=1: return 0
    pointer=layout.elf.pointer(layout.size_ptrs+8*kind)
    size=struct.unpack_from("<I",layout.elf.data,layout.elf.offset(pointer,4))[0]-16 if pointer else 0
    if size<=16: return 0
    from .layout import WIDTH
    # Homogeneous floating/vector aggregates can still be passed in registers at this size.
    for field in layout.field_map(kind).values():
        if not field: continue
        member=field.kind
        if isinstance(member,int) and layout.bits[member]&3==3: member=layout.scalar(member)
        if layout.is_ref(member) or member in WIDTH and member not in ("float","double"):
            return size
    return 0


def record_members(layout,kind,size):
    """Prove the natural layout of a public record against its registered extent."""
    from .layout import WIDTH
    from .player_calls import integer_register_field
    members=[]
    end,alignment=0,1
    for offset,field in sorted(layout.field_map(kind).items()):
        if not field or layout.descriptor(layout.fields[field.index]["typeIndex"])[1]&0x37!=6:
            raise Gap("unproven assignable indirect argument field")
        field_kind=field.kind
        lanes=()
        if isinstance(field_kind,int) and layout.bits[field_kind]&3==1 and layout.assembly[field_kind].startswith("UnityEngine."):
            lanes=float_members(layout,field_kind)
            for lane in layout.field_map(field_kind).values():
                if layout.descriptor(layout.fields[lane.index]["typeIndex"])[1]&0x37!=6:
                    raise Gap("unproven writable homogeneous aggregate member")
            width,field_alignment=4*len(lanes),4
        else:
            width=8 if layout.is_ref(field_kind) or integer_register_field(layout, field_kind) else WIDTH.get(layout.scalar(field_kind))
            if not width: raise Gap("unsupported indirect argument field width")
            field_alignment=width
        if offset!=(end+field_alignment-1)&-field_alignment: raise Gap("unproven indirect argument field alignment")
        end=offset+width
        alignment=max(alignment,field_alignment)
        members.append((offset,field,width,lanes))
    if (end+alignment-1)&-alignment!=size: raise Gap("incomplete indirect argument record")
    return members


def out_record_size(layout,kind):
    """Recognize a complete value record that can be tracked through SIMD-sized copies."""
    if (not isinstance(kind,int) or layout.bits[kind]&3!=1 or
            layout.types[kind]["genericContainerIndex"]>=0):
        return 0
    pointer=layout.elf.pointer(layout.size_ptrs+8*kind)
    if not pointer: return 0
    instance,size=struct.unpack_from("<Ii",layout.elf.data,layout.elf.offset(pointer,8))
    if size<=16 or size%16 or instance!=16+size: return 0
    try:
        record_members(layout,kind,size)
    except Gap:
        return 0
    return size


def integer_record_fields(layout, kind, size):
    """Identify a complete sequential record consisting only of eight-byte integer words."""
    from .player_calls import integer_register_field

    if (not isinstance(kind, int) or layout.bits[kind] & 3 != 1
            or layout.types[kind]["flags"] & 0x18 != 8 or layout.types[kind]["genericContainerIndex"] >= 0):
        return ()
    pointer = layout.elf.pointer(layout.size_ptrs + 8 * kind)
    if not pointer or struct.unpack_from("<Ii", layout.elf.data, layout.elf.offset(pointer, 8)) != (size + 16, size):
        return ()
    members = layout.field_map(kind)
    if set(members) != set(range(0, size, 8)):
        return ()
    fields = []
    for member in members.values():
        if not member:
            return ()
        fields.append(member.index)
        if member.kind not in ("long", "ulong"):
            lane = integer_register_field(layout, member.kind)
            if lane is None:
                return ()
            fields.append(lane.index)
    return tuple(fields)


def static_record_copy(flow, pc):
    """Bind a complete native copy of a scalar record between registered fields."""
    method = getattr(flow, "method", {})
    if method.get("name") not in (".ctor", ".cctor") or flow.base_call is not None or flow.split_paths:
        return None
    memory = re.compile(r"([xq]\d+)(?:, (q\d+))?, \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]")

    def transfers(start, count, operations):
        result = {}
        base = None
        for address in range(start, start + count * 4, 4):
            op, operand = flow.ins.get(address, ("", ""))
            if op not in operations or not (match := memory.fullmatch(operand)):
                return None, {}
            first, second, register, offset = match.groups()
            if base is not None and register != base or bool(second) != (op in ("ldp", "stp")):
                return None, {}
            if second and not first.startswith("q") or first in result or second in result or first == second:
                return None, {}
            base = register
            width = 16 if first.startswith("q") else 8
            result[first] = (int(offset or "0", 0), width)
            if second:
                result[second] = (int(offset or "0", 0) + width, width)
        return base, result

    for count in (1, 2):
        end = pc + count * 8
        if any(lo < end and pc < hi for lo, hi, _, _ in flow.eh):
            continue
        source_reg, loads = transfers(pc, count, ("ldr", "ldur", "ldp"))
        destination_reg, stores = transfers(pc + count * 4, count, ("str", "stur", "stp"))
        if not loads or loads.keys() != stores.keys() or source_reg in loads or destination_reg in loads:
            continue
        start = min(offset for offset, _ in loads.values())
        destination = min(offset for offset, _ in stores.values())
        if any((destination + offset - start, size) != stores[register] for register, (offset, size) in loads.items()):
            continue
        cursor = start
        for offset, width in sorted(loads.values()):
            if offset != cursor:
                break
            cursor += width
        else:
            size = cursor - start
            if size not in (16, 24, 32):
                continue
            source = flow.regs.get("g" + source_reg[1:])
            receiver = flow.regs.get("g" + destination_reg[1:])
            if not source or source.kind != "static" or not isinstance(source.data, int) or not receiver:
                continue
            layout = flow.layout
            src_fields = flow.registration.static_fields(source.data)
            if method["name"] == ".cctor" and receiver == source and source.data == method["declaringType"]:
                dst_fields = src_fields
            elif method["name"] == ".ctor" and receiver.text == "this" and receiver.kind == method["declaringType"]:
                dst_fields = layout.field_map(receiver.kind)
            else:
                continue
            src, dst = src_fields.get(start), dst_fields.get(destination)
            if not src or not dst or src.kind != dst.kind:
                continue
            kind = src.kind
            flags = layout.descriptor(layout.fields[src.index]["typeIndex"])[1]
            if size != 16 and not flags & 0x20 or not (fields := integer_record_fields(layout, kind, size)):
                continue
            _, src_name = flow.get_field(source, start)
            _, dst_name = flow.get_field(receiver, destination)
            flow.fields.update((src.index, dst.index, *fields))
            flow.lines.append(f"{dst_name} = {src_name};")
            for register in loads:
                flow.regs.pop(("v" if register.startswith("q") else "g") + register[1:], None)
            return end
    return None


def indirect_integer_result(flow, kind, fields, expression):
    """Bind the X8 result destination of an AAPCS64 indirect value return."""
    destination = flow.read("x8")
    if destination.kind == "indirectResult" and destination.data == kind:
        flow.lines.append(f"{destination.text} = {expression};")
        flow.guards.add(("outWritten", destination.text))
    elif destination.kind == "stack" and flow.frame.sp <= destination.data <= -32:
        flow.counter += 1
        name = f"nativeRecord{flow.counter}"
        flow.lines.append(f"{qualified(flow.layout, kind)} {name} = {expression};")
        for offset in (0, 16):
            flow.frame.store(destination.data + offset, 16, Operand("recordPart", name, (kind, offset), 128))
    else:
        raise Gap("unproven indirect integer result destination")
    flow.fields.update(fields)


def transfer_integer_record_pair(flow, op, operands):
    """Use one typed assignment for two adjacent SIMD lanes of the same value."""
    from .layout import OutStruct

    match = re.fullmatch(r"q(\d+), q(\d+), \[(sp|x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]", operands)
    if not match:
        return False
    registers = ("v" + match[1], "v" + match[2])
    offset = int(match[4] or "0", 0)
    if match[3] == "sp":
        addresses = (flow.frame.sp + offset, flow.frame.sp + offset + 16)
        if op == "ldp" and match[1] != match[2]:
            values = [flow.frame.slots.get((address, 16)) for address in addresses]
            if all(value is not None and value.kind == "recordPart" for value in values):
                flow.regs.update(zip(registers, values))
                return True
        elif op == "stp":
            values = [flow.regs.get(register) for register in registers]
            if all(value is not None and value.width == 128 and value.kind in ("bits", "recordPart") for value in values):
                for address, value in zip(addresses, values):
                    flow.frame.store(address, 16, value)
                return True
        return False
    if op != "stp" or match[1] == match[2]:
        return False
    first, second = (flow.regs.get(register) for register in registers)
    if (not first or not second or first.kind != second.kind or first.kind != "recordPart"
            or first.data[1] != 0 or second.data != (first.data[0], 16) or first.text != second.text):
        return False
    kind = first.data[0]
    fields = integer_record_fields(flow.layout, kind, 32)
    if not fields:
        return False
    destination = flow.read(match[3])
    if not offset and (destination.kind == "indirectResult" and destination.data == kind
                       or destination.kind == "managedAddress" and destination.data == OutStruct(kind, 32)):
        label = destination.text
        flow.guards.add(("outWritten", label))
    else:
        field, label = flow.get_field(destination, offset)
        if field.kind != kind:
            raise Gap("incompatible indirect integer result field")
        flow.fields.add(field.index)
    flow.fields.update(fields)
    flow.lines.append(f"{label} = {first.text};")
    return True


def write_integer_out_word(flow, address, offset, value):
    """Track individual native writes to an exact out record until all words are assigned."""
    from .player_calls import as_value

    kind, size = address.data.definition, address.data.size
    layout = flow.layout
    if size != 32 or offset not in range(0, size, 8) or not (fields := integer_record_fields(layout, kind, size)):
        return False
    member = layout.field_map(kind)[offset]
    name = storage_name(layout.fields[member.index]["name"])
    flow.fields.update(fields)
    flow.lines.append(f"{address.text}.{name} = {as_value(layout, value, member.kind)};")
    flow.guards.add(("outWord", address.text, offset))
    if all(("outWord", address.text, word_offset) in flow.guards for word_offset in range(0, size, 8)):
        flow.guards.add(("outWritten", address.text))
    return True


def write_static_record_word(flow, address, offset, value):
    """Bind field writes made within the declaring class's initializer."""
    from .player_calls import as_value

    if (flow.method["name"] != ".cctor" or address.data != flow.method["declaringType"]):
        return False
    layout = flow.layout
    fields = flow.registration.static_fields(address.data)
    for start in range(offset, max(-1, offset - 32), -8):
        field = fields.get(start)
        if field is None:
            continue
        if not isinstance(field.kind, int):
            return False
        members = layout.field_map(field.kind)
        size = 8 * len(members)
        member = members.get(offset - start)
        if size not in (16, 24, 32) or not member or not (used := integer_record_fields(layout, field.kind, size)):
            return False
        _, label = flow.get_field(address, start)
        name = storage_name(layout.fields[member.index]["name"])
        flow.fields.update((field.index, *used))
        flow.lines.append(f"{label}.{name} = {as_value(layout, value, member.kind)};")
        return True
    return False


def write_static_record_prefix(flow, address, offset, value):
    if value.kind != "recordPart" or value.data[1] != 0 or address.data != flow.method["declaringType"]:
        return False
    layout, kind = flow.layout, value.data[0]
    field = flow.registration.static_fields(address.data).get(offset)
    fields = integer_record_fields(layout, kind, 24) if field and field.kind == kind else ()
    if not fields:
        return False
    _, target = flow.get_field(address, offset)
    for displacement in (0, 8):
        member = layout.field_map(kind)[displacement]
        name = storage_name(layout.fields[member.index]["name"])
        flow.lines.append(f"{target}.{name} = {value.text}.{name};")
    flow.fields.update((field.index, *fields))
    return True


def indirect_argument(flow,kind,address):
    """Materialize the selected AAPCS64 by-value record at its real frame address."""
    from .components import storage_name
    from .player_calls import as_value
    layout=flow.layout
    size=indirect_size(flow,kind)
    if not size: raise Gap("unproven indirect argument type")
    if address.kind=="byval" and address.data==kind: return address.text
    if address.kind!="stack" or not flow.frame.sp<=address.data<=-size: raise Gap("unproven indirect argument address")
    if size%16==0:
        parts=[flow.frame.slots.get((address.data+i,16)) for i in range(0,size,16)]
        if all(part and part.kind=="recordPart" and part.data==(kind,i*16) and part.text==parts[0].text for i,part in enumerate(parts)):
            return parts[0].text
    members=[]
    for offset,field,width,lanes in record_members(layout,kind,size):
        if lanes:
            values=[name+" = "+as_value(layout,flow.frame.load(address.data+offset+i*4,4),"float") for i,name in enumerate(lanes)]
            value="new "+qualified(layout,field.kind)+" { "+", ".join(values)+" }"
        else:
            value=as_value(layout,flow.frame.load(address.data+offset,width),field.kind)
        flow.fields.add(field.index)
        members.append(storage_name(layout.fields[field.index]["name"])+" = "+value)
    return "new "+qualified(layout,kind)+" { "+", ".join(members)+" }"


def adjacent_word_load(flow,base,offset):
    """Snapshot two consecutive 32-bit managed fields in one register."""
    fields=[flow.get_field(base,offset+i) for i in (0,4)]
    if any(field.kind not in ("int","uint","float") for field,_ in fields): raise Gap("unsupported adjacent field pair")
    words=[]
    for field,name in fields:
        flow.fields.add(field.index)
        bits=f"global::System.BitConverter.SingleToInt32Bits({name})" if field.kind=="float" else name
        words.append(f"(uint)({bits})")
    value=flow.local("ulong",f"unchecked((ulong){words[0]} | ((ulong){words[1]} << 32))")
    return Operand("ulong",value.text,("adjacent32",*(field.kind for field,_ in fields)))


def adjacent_vector_load(flow, base, offset):
    """Snapshot the registered fields in a 16-byte native SIMD load."""
    offset_in_vector = 0
    fields, lanes = [], []
    while offset_in_vector < 16:
        field, name = flow.get_field(base, offset + offset_in_vector)
        kind = field.kind
        if kind in ("int", "uint", "float"):
            width = 4
        elif kind in ("long", "ulong", "double") or flow.layout.is_ref(kind):
            width = 8
        else:
            raise Gap("unsupported adjacent SIMD field")
        if offset_in_vector + width > 16:
            raise Gap("adjacent SIMD load splits a registered field")
        fields.append((field, name))
        lanes.append((offset_in_vector, kind))
        offset_in_vector += width
    flow.fields.update(field.index for field, _ in fields)
    return vector_fields(flow, tuple(name for _, name in fields), tuple(lanes))


def vector_fields(flow, expressions, lanes):
    flow.counter += 1
    local = f"nativeValue{flow.counter}"
    flow.lines.append(f"var {local} = (" + ", ".join(expressions) + ");")
    return Operand("fieldVector", local, lanes, 128)


def extract_field_vector(flow, left, right, start):
    """Take a 16-byte slice across two typed SIMD field vectors."""
    if any(value.kind != "fieldVector" or start not in {part for part, _ in value.data} for value in (left, right)):
        raise Gap("SIMD shuffle would split a managed field")
    expressions, lanes = [], []
    for origin, value in zip((0, 16), (left, right)):
        for index, (part, kind) in enumerate(value.data, 1):
            offset = origin + part - start
            if 0 <= offset < 16:
                expressions.append(f"{value.text}.Item{index}")
                lanes.append((offset, kind))
    return vector_fields(flow, tuple(expressions), tuple(lanes))


def permute_field_lanes(flow, left, right, select):
    """Reorder complete 32-bit fields without reinterpreting their managed types."""
    offsets = (0, 4, 8, 12)
    if any(value.kind != "fieldVector" or tuple(part for part, _ in value.data) != offsets for value in (left, right)):
        raise Gap("SIMD shuffle would split a managed field")
    source = [(value, index, kind) for value in (left, right) for index, (_, kind) in enumerate(value.data, 1)]
    lanes = [source[index] for index in select]
    locations = tuple((part, lane[2]) for part, lane in zip(offsets, lanes))
    expressions = tuple(f"{value.text}.Item{index}" for value, index, _ in lanes)
    return vector_fields(flow, expressions, locations)


def spill_adjacent_words(flow,offset,value):
    for i,kind in enumerate(value.data[1:]):
        word=value.text if i==0 else f"({value.text} >> 32)"
        bits=f"unchecked(({'uint' if kind=='uint' else 'int'}){word})"
        if kind=="float": bits=f"global::System.BitConverter.Int32BitsToSingle({bits})"
        flow.frame.store(offset+4*i,4,flow.local(kind,bits))


def indirect_record_result(flow, kind, expression):
    """Copy a managed value return to the caller's AAPCS64 indirect result slot."""
    from .layout import WIDTH
    from .player_calls import native_width

    layout = flow.layout
    destination = flow.read("x8")
    size_ptr = layout.elf.pointer(layout.size_ptrs + 8 * kind)
    if destination.kind != "stack" or not size_ptr or kind not in flow.owners:
        raise Gap("unproven indirect record result destination")
    size = struct.unpack_from("<I", layout.elf.data, layout.elf.offset(size_ptr, 4))[0] - 16
    if size <= 16 or destination.data < flow.frame.sp or destination.data + size > 0:
        raise Gap("unproven indirect record result extent")
    members = []
    accounted = 0
    for offset, field in sorted(layout.field_map(kind).items()):
        if not field or offset != accounted:
            raise Gap("incomplete indirect record result layout")
        source = layout.fields[field.index]
        if layout.descriptor(source["typeIndex"])[1] & 7 != 6:
            raise Gap("indirect record result has a non-public field")
        scalar = layout.scalar(field.kind) if isinstance(field.kind, int) and layout.bits[field.kind] & 2 else field.kind
        width = 8 if layout.is_ref(field.kind) else WIDTH.get(scalar)
        if width is None or scalar in ("float", "double"):
            raise Gap("unsupported indirect record result field")
        members.append((offset, width, field, cs_name(source["name"])))
        accounted += width
    if accounted != size:
        raise Gap("incomplete indirect record result extent")
    flow.counter += 1
    value = "nativeRecord" + str(flow.counter)
    flow.lines.append(f"{qualified(layout, kind)} {value} = {expression};")
    for offset, width, field, name in members:
        flow.fields.add(field.index)
        member = Operand(field.kind, value + "." + name, width=native_width(layout, field.kind))
        flow.frame.store(destination.data + offset, width, member)


def integer_pair_members(layout, kind):
    """Prove a sixteen-byte sequential value with two complete integer-register members."""
    from .player_calls import integer_register_field

    if not isinstance(kind, int) or layout.bits[kind] & 3 != 1:
        return ()
    owner = layout.types[kind]
    if owner["genericContainerIndex"] >= 0 or owner["flags"] & 0x18 != 8:
        return ()
    start = owner["methodStart"]
    if any(method["name"] == ".ctor" and not method["parameterCount"]
           for method in layout.methods[start:start + owner["methodCount"]]):
        return ()
    pointer = layout.elf.pointer(layout.size_ptrs + 8 * kind)
    if not pointer or struct.unpack_from("<Ii", layout.elf.data, layout.elf.offset(pointer, 8)) != (32, 16):
        return ()
    fields = layout.field_map(kind)
    if set(fields) != {0, 8}:
        return ()
    members = (fields[0], fields[8])
    if any(not field or layout.descriptor(layout.fields[field.index]["typeIndex"])[1] & 0x37 != 6
           or not (field.kind in ("long", "ulong") or integer_register_field(layout, field.kind))
           for field in members):
        return ()
    return members


def integer_pair_field_lane(flow, base, offset, *, writable=False):
    """Identify a GPR-sized lane at a proven managed field address."""
    from .components import storage_name

    layout = flow.layout
    if base.kind == "static" and isinstance(base.data, int) and base.data in flow.owners:
        fields = flow.registration.static_fields(base.data)
    elif isinstance(base.kind, int) and base.kind in flow.owners and layout.is_ref(base.kind):
        fields = layout.field_map(base.kind)
    else:
        return None
    start = offset if offset in fields else offset - 8
    container = fields.get(start)
    members = integer_pair_members(layout, container.kind) if container else ()
    if not members:
        return None
    source = layout.fields[container.index]
    if writable and (layout.descriptor(source["typeIndex"])[1] & 0x20
                     or source["name"].endswith(">k__BackingField")):
        return None
    field, label = flow.get_field(base, start)
    lane = members[(offset - start) // 8]
    flow.fields.update((field.index, lane.index))
    return lane.kind, f"{label}.{storage_name(layout.fields[lane.index]['name'])}"


def integer_pair_expression(flow, kind, members, values):
    from .components import storage_name
    from .player_calls import as_value, integer_register_field

    layout = flow.layout
    assignments = []
    for field, value in zip(members, values, strict=True):
        name = storage_name(layout.fields[field.index]["name"])
        assignments.append(f"{name} = {as_value(layout, value, field.kind)}")
        flow.fields.add(field.index)
        if value.kind != field.kind and (wrapped := integer_register_field(layout, field.kind)):
            flow.fields.add(wrapped.index)
    return f"new {qualified(layout, kind)} {{ {', '.join(assignments)} }}"


def store_integer_pair(flow, field, label, value):
    """Assign a complete registered two-word record from a snapshot or two immediate words."""
    layout = flow.layout
    kind = field.kind
    members = integer_pair_members(layout, kind)
    if not members or value.width != 128:
        return False
    if value.kind == "structValue" and value.data == kind:
        expression = value.text
    elif value.kind == "bits":
        words = (number(value.data >> (64 * index), 64) for index in range(2))
        expression = integer_pair_expression(flow, kind, members, words)
    else:
        return False
    flow.fields.update((field.index, *(lane.index for lane in members)))
    flow.lines.append(f"{label} = {expression};")
    return True


def positional_integer_pair(flow, method, target):
    """Prove a value constructor that only writes its two argument registers."""
    if (method["name"] != ".ctor" or method["parameterCount"] != 2 or method["flags"] & 0x17 != 6
            or method["genericContainerIndex"] >= 0 or flow.registration.kind(method["returnTypeIndex"]) != "void"):
        return ()
    layout = flow.layout
    members = integer_pair_members(layout, method["declaringType"])
    if not members or tuple(kind for kind, _ in layout.parameters(method, flow.registration.kind)) != tuple(
            field.kind for field in members):
        return ()
    body = exact_body(layout, target)
    ops = [(op, args) for _, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(body, target)]
    return members if len(body) == 8 and ops == [("stp", "x1, x2, [x0]"), ("ret", "")] else ()


def positional_constructor(layout, method):
    kind=method["declaringType"]
    count=method["parameterCount"]
    if (method["name"]!=".ctor" or method["flags"]&0x17!=6 or not layout.bits[kind]&1 or
            not 1<=count<=4 or [k for k,_ in layout.parameters(method)]!=["float"]*count):
        return False
    fields=layout.field_map(kind)
    if set(fields)!={4*i for i in range(count)} or any(not f or f.kind!="float" for f in fields.values()):
        return False
    ptr=layout.elf.pointer(layout.size_ptrs+8*kind)
    if not ptr or struct.unpack_from("<I",layout.elf.data,layout.elf.offset(ptr,4))[0]!=16+4*count:
        return False
    address=layout.method_address(method)
    code=exact_body(layout,address)
    ops=[(op,s) for _,_,op,s in Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN).disasm_lite(code,address)]
    if len(ops)*4!=len(code) or ops[-1:]!=[("ret","")]: return False
    offsets=[]
    for op,s in ops[:-1]:
        m=re.fullmatch(r"s(\d+)(?:, s(\d+))?, \[x0(?:, #((?:0x)?[\da-f]+))?\]",s)
        if not m or op!=("stp" if m[2] else "str"): return False
        at=int(m[3] or "0",0)
        for i,reg in enumerate(r for r in (m[1],m[2]) if r is not None):
            if at+4*i!=int(reg)*4: return False
            offsets.append(int(reg))
    return sorted(offsets)==list(range(count))


def stack_integer_constructor(flow, method, target, receiver):
    from .player_calls import as_value, calls_without_gpr, native_width

    layout, owner = flow.layout, method["declaringType"]
    if (owner not in flow.owners or method["index"] not in flow.allowed or method["flags"] & 0x17 != 6
            or not (fields := integer_record_fields(layout, owner, 24)) or receiver.data % 8
            or not flow.frame.sp <= receiver.data <= -24 or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
        return False
    cctor = flow.has_static_ctor(owner)
    if cctor is not None and not (flow.method["declaringType"] == owner and flow.method["name"] == ".cctor"
                                 or ("ready", owner) in flow.guards):
        return False
    parameters = [kind for kind, _ in layout.parameters(method, flow.registration.kind)]
    if not 1 <= len(parameters) <= 6 or any(kind not in ("int", "uint", "long", "ulong") for kind in parameters):
        return False
    position = len(parameters) + 1
    if flow.regs.get(f"g{position}") != number(0, 64) and not flow.registration.ignores_receiver(
            target, argument=position, unary_helper=flow.helpers["initializeMetadata"],
            allocation_helper=flow.helpers["objectNew"], null_throw=flow.helpers["nullException"], void_return=True,
            calls_without_argument=calls_without_gpr(flow, target, position)):
        raise Gap("unproven value constructor MethodInfo")
    args = [as_value(layout, flow.read(("w" if native_width(layout, kind) == 32 else "x") + str(index)), kind)
            for index, kind in enumerate(parameters, 1)]
    flow.counter += 1
    name = f"nativeRecord{flow.counter}"
    declared = qualified(layout, owner)
    flow.lines.append(f"{declared} {name} = new {declared}({', '.join(args)});")
    flow.frame.store(receiver.data, 16, Operand("recordPart", name, (owner, 0), 128))
    last = layout.field_map(owner)[16]
    tail_name = storage_name(layout.fields[last.index]["name"])
    flow.frame.store(receiver.data + 16, 8, Operand(last.kind, f"{name}.{tail_name}", width=64))
    flow.fields.update(fields)
    return True


def stack_constructor(flow,method,target):
    receiver=flow.regs.get("g0")
    if not receiver or receiver.kind!="stack": return False
    from .player_calls import as_value, decimal_halves, framework_decimal, framework_tick_value
    layout=flow.layout
    owner=method["declaringType"]
    if (method["name"]==".ctor" and method["flags"]&0x17==6 and
            layout.names[owner]==("System","DateTime") and framework_tick_value(layout,owner) and
            method["parameterCount"]==3 and [k for k,_ in layout.parameters(method)]==["int"]*3 and
            layout.kind(method["returnTypeIndex"])=="void"):
        if (receiver.data%8 or flow.read("x4")!=number(0,64)
                or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
            raise Gap("unproven DateTime constructor storage or context")
        arguments=", ".join(as_value(layout,flow.read("w"+str(i)),"int") for i in (1,2,3))
        value=flow.local(owner,f"new {qualified(layout,owner)}({arguments})")
        flow.frame.store(receiver.data,8,value)
    elif method["name"] == ".ctor" and method["flags"] & 0x17 == 6 and framework_decimal(layout, owner):
        kinds = tuple(kind for kind, _ in layout.parameters(method))
        if (kinds not in (("long",), ("int", "int", "int", "bool", "byte"))
                or layout.kind(method["returnTypeIndex"]) != "void" or receiver.data % 8
                or flow.read("x" + str(len(kinds) + 1)) != number(0, 64)
                or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
            raise Gap("unproven Decimal constructor storage or context")
        arguments = ", ".join(as_value(layout, flow.read(("x" if kind == "long" else "w") + str(index)), kind)
                              for index, kind in enumerate(kinds, 1))
        value = flow.local(owner, f"new {qualified(layout, owner)}({arguments})")
        for index, half in enumerate(decimal_halves(owner, value.text)):
            flow.frame.store(receiver.data + 8 * index, 8, half)
    elif positional_constructor(layout,method):
        if flow.read("x1")!=number(0,64): raise Gap("positional value constructor has an unresolved context")
        for i in range(method["parameterCount"]):
            value=flow.read("s"+str(i))
            if value.kind!="float": raise Gap("unproven positional float constructor input")
            flow.frame.store(receiver.data+4*i,4,value)
    elif (members := positional_integer_pair(flow, method, target)):
        if (receiver.data % 8 or not flow.frame.sp <= receiver.data <= -16
                or flow.read("x3") != number(0, 64) or any(low <= flow.pc < high for low, high, _, _ in flow.eh)):
            raise Gap("unproven integer pair constructor storage or context")
        values = [flow.read(f"x{i}") for i in (1, 2)]
        for i, (field, value) in enumerate(zip(members, values)):
            if value.kind != field.kind:
                value = flow.local(field.kind, as_value(layout, value, field.kind))
            flow.fields.add(field.index)
            flow.frame.store(receiver.data + 8 * i, 8, value)
    elif not stack_integer_constructor(flow, method, target, receiver):
        return False
    flow.calls.append(dict(pc=flow.pc,method=method["index"],target=target))
    flow.clobber()
    return True


def float_getter(layout,method):
    if (method["flags"]&0x17!=6 or method["parameterCount"] or not method["name"].startswith("get_")
            or layout.descriptor(method["returnTypeIndex"])[1]&0x7fff0000!=12<<16): return None
    address=layout.method_address(method)
    if address not in layout.elf.extents or layout.elf.extents[address][1]!=8: return None
    ops=[(op,s) for _,_,op,s in Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN).disasm_lite(exact_body(layout,address),address)]
    if len(ops)!=2 or ops[1]!=("ret","") or ops[0][0]!="ldr": return None
    match=re.fullmatch(r"s0, \[x0(?:, #(0x[\da-f]+|\d+))?\]",ops[0][1])
    return int(match[1] or "0",0) if match else None


def clear_field_span(flow,target):
    """Translate a zero memset only when its entire destination is addressable primitive fields."""
    from .player_eh import plt_name
    layout=flow.layout
    destination=flow.regs.get("g0")
    fill=flow.regs.get("g1")
    length=flow.regs.get("g2")
    if (not destination or destination.kind!="managedAddress" or destination.text not in flow.this_addresses
            or not fill or fill.kind!="bits" or fill.data!=0 or not length or length.kind!="bits" or length.data<=0
            or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        return False
    try:
        symbol=plt_name(layout.elf,Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN),target)
    except (ValueError,IndexError):
        return False
    if symbol!="memset": return False
    obj,start=flow.this_addresses[destination.text]
    cursor=start
    end=start+length.data
    fields=[]
    while cursor<end:
        field,label=flow.get_field(obj,cursor)
        raw=layout.fields[field.index]
        width=WIDTH.get(field.kind)
        if (not width or field.kind in ("object","string") or layout.is_ref(field.kind) or cursor+width>end
                or layout.descriptor(raw["typeIndex"])[1]&0x70 or raw["name"].endswith(">k__BackingField")):
            raise Gap("memset spans non-writable, partial or non-scalar managed storage")
        fields.append((field.index,label))
        cursor+=width
    for index,label in fields:
        flow.fields.add(index)
        flow.lines.append(f"{label} = default;")
    flow.calls.append(dict(pc=flow.pc,target=target,nativeImport=symbol,fieldOffset=start,bytes=length.data,
                           fields=[index for index,_ in fields]))
    flow.clobber()
    flow.regs["g0"]=destination
    return True


def writable_float_storage(layout,kind):
    if not isinstance(kind,int) or layout.bits[kind]&3!=1: return {}
    fields=layout.field_map(kind)
    offsets=range(0,len(fields)*4,4)
    size=layout.elf.pointer(layout.size_ptrs+8*kind)
    if (not 2<=len(fields)<=4 or set(fields)!=set(offsets) or not size
            or struct.unpack_from("<I",layout.elf.data,layout.elf.offset(size,4))[0]!=16+4*len(fields)
            or any(not f or f.kind!="float" or layout.descriptor(layout.fields[f.index]["typeIndex"])[1]&0x77!=6 for f in fields.values())):
        return {}
    return {offset:fields[offset] for offset in offsets}


def float_members(layout,kind):
    fields=layout.field_map(kind)
    count=len(fields)
    size=layout.elf.pointer(layout.size_ptrs+8*kind)
    if (not 1<=count<=4 or set(fields)!={4*i for i in range(count)} or any(not f or f.kind!="float" for f in fields.values())
            or not size or struct.unpack_from("<I",layout.elf.data,layout.elf.offset(size,4))[0]!=16+4*count):
        raise Gap("unsupported native aggregate return layout")
    names={offset:cs_name(layout.fields[f.index]["name"]) for offset,f in fields.items() if layout.descriptor(layout.fields[f.index]["typeIndex"])[1]&7==6}
    t=layout.types[kind]
    for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]:
        at=float_getter(layout,m)
        if at in fields: names.setdefault(at,cs_name(m["name"][4:]))
    if set(names)!=set(fields): raise Gap("native aggregate has no proven public field accessors")
    return [names[i*4] for i in range(count)]


def out_vector_members(layout, kind, size=None):
    """Validate the actual writable float lanes before projecting a vector out parameter."""
    namespace, name = layout.names[kind]
    if layout.assembly[kind] != "UnityEngine.CoreModule" or namespace != "UnityEngine" or name not in ("Vector2", "Vector3", "Vector4"):
        return ()
    count = int(name[-1])
    fields = layout.field_map(kind)
    pointer = layout.elf.pointer(layout.size_ptrs + 8*kind)
    if (not pointer or struct.unpack_from("<I",layout.elf.data,layout.elf.offset(pointer,4))[0] != 16+4*count
            or size not in (None,4*count) or set(fields) != set(range(0,4*count,4))
            or any(not f or f.kind != "float" or layout.descriptor(layout.fields[f.index]["typeIndex"])[1]&0x37 != 6 for f in fields.values())):
        raise Gap("unproven writable vector out layout")
    return tuple(cs_name(layout.fields[fields[i*4].index]["name"]) for i in range(count))


def float_return(flow,kind,expression):
    layout=flow.layout
    members=float_members(layout,kind)
    flow.counter+=1
    name="nativeValue"+str(flow.counter)
    flow.lines.append(f"{qualified(layout,kind)} {name} = {expression};")
    return [Operand("float",name+"."+member,width=32) for member in members]


def managed_float_lane(flow,base,offset,writable=False):
    layout=flow.layout
    owner=base.data if base.kind=="static" else base.kind
    if not isinstance(owner,int) or owner not in flow.owners or not layout.is_ref(owner): return None
    fields=flow.registration.static_fields(owner) if base.kind=="static" else layout.field_map(owner)
    start=max((at for at in fields if at<=offset),default=None)
    member=fields.get(start)
    if (not member or not isinstance(member.kind,int) or layout.bits[member.kind]&3!=1 or
            not layout.assembly[member.kind].startswith("UnityEngine.") or packed_color32(layout, member.kind)): return None
    index,within=divmod(offset-start,4)
    names=float_members(layout,member.kind)
    if within or index>=len(names): return None
    lane=layout.field_map(member.kind)[index*4]
    if writable and layout.descriptor(layout.fields[lane.index]["typeIndex"])[1]&0x27!=6: return None
    field,label=flow.get_field(base,start)
    if writable and layout.descriptor(layout.fields[field.index]["typeIndex"])[1]&0x20: return None
    flow.fields.add(field.index)
    return label+"."+names[index]


def static_float_lane(flow,owner,offset):
    layout=flow.layout
    if not isinstance(owner,int) or not layout.assembly[owner].startswith("UnityEngine."): return None
    fields=flow.registration.static_fields(owner)
    start=max((at for at in fields if at<=offset),default=None)
    if start is None: return None
    field=fields[start]
    if not field: return None
    source=layout.fields[field.index]
    attributes = layout.descriptor(source["typeIndex"])[1]
    if (offset == start and field.kind == "float" and attributes & 0x77 == 0x36
            and layout.assembly[owner] == "UnityEngine.CoreModule" and layout.types[owner]["flags"] & 7 == 1
            and re.fullmatch(r"[A-Za-z_]\w*", source["name"])):
        return flow.local("float", f"{qualified(layout, owner)}.{cs_name(source['name'])}")
    if field.kind!=owner or layout.bits[owner]&3!=1 or attributes&0x30!=0x30: return None
    members=float_members(layout,owner)
    index,within=divmod(offset-start,4)
    if within or index>=len(members): return None
    declaring=qualified(layout,owner)
    flags="global::System.Reflection.BindingFlags."
    access="Public" if attributes&7==6 else "NonPublic"
    location=f"typeof({declaring}).GetField({json.dumps(source['name'])}, {flags}{access} | {flags}Static | {flags}DeclaredOnly)"
    return flow.local("float",f"(({declaring}){location}.GetValue(null)).{members[index]}")


def store_engine_float(flow,receiver,offset,value):
    """Bind an inlined store only to a public property whose whole setter is that store."""
    from .player_calls import as_value
    layout=flow.layout
    owner=receiver.kind
    field=layout.field_map(owner).get(offset)
    if not field or field.kind!="float": return False
    row=layout.types[owner]
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    matches=[]
    for m in layout.methods[row["methodStart"]:row["methodStart"]+row["methodCount"]]:
        if (not m["name"].startswith("set_") or m["flags"]&0x17!=6 or m["parameterCount"]!=1 or
                layout.descriptor(m["returnTypeIndex"])[1]>>16&255!=1 or
                [layout.descriptor(i)[1]&0x7fff0000 for i,_ in layout.parameters(m,lambda i:i)]!=[12<<16]): continue
        addr=layout.method_address(m)
        if addr not in layout.elf.extents or layout.elf.extents[addr][1]!=8: continue
        ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,addr),addr)]
        store=re.fullmatch(r"s0, \[x0(?:, #(0x[\da-f]+|\d+))?\]",ops[0][1])
        if ops[0][0]=="str" and ops[1]==("ret","") and store and int(store[1] or "0",0)==offset:
            matches.append((m,addr))
    if len(matches)!=1: return False
    setter,addr=matches[0]
    flow.lines.append(f"{receiver.text}.{cs_name(setter['name'][4:])} = {as_value(layout,value,'float')};")
    flow.calls.append(dict(pc=flow.pc,method=setter["index"],target=addr,inlined=True))
    return True


def stack_float_getter(flow,method,target):
    layout=flow.layout
    receiver=flow.regs.get("g0")
    owner=method["declaringType"]
    if (not receiver or receiver.kind!="stack" or not layout.assembly[owner].startswith("UnityEngine.") or layout.bits[owner]&3!=1): return False
    offset=float_getter(layout,method)
    if offset is None:
        if (method["flags"]&0x17!=6 or method["parameterCount"] or not method["name"].startswith("get_")
                or layout.descriptor(method["returnTypeIndex"])[1]&0x7fff0000!=12<<16
                or layout.elf.extents.get(target,(0,0))[1]!=16 or flow.read("x1")!=number(0,64)): return False
        decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,target),target)]
        if ops[2:]!=[("fadd","s0, s0, s1"),("ret","")]: return False
        offsets=[]
        for lane,(op,operands) in enumerate(ops[:2]):
            load=re.fullmatch(rf"s{lane}, \[x0(?:, #(0x[\da-f]+|\d+))?\]",operands)
            if op!="ldr" or not load: return False
            offsets.append(int(load[1] or "0",0))
        fields=layout.field_map(owner)
        if any(at not in fields or fields[at].kind!="float" for at in offsets): return False
        from .player_calls import as_value
        first,second=(as_value(layout,flow.frame.load(receiver.data+at,4),"float") for at in offsets)
        result=flow.local("float",f"({first} + {second})")
        flow.calls.append(dict(pc=flow.pc,method=method["index"],target=target,aggregateFieldOffsets=offsets))
        flow.clobber()
        flow.regs["v0"]=result
        return True
    field=layout.field_map(owner).get(offset)
    if not field or field.kind!="float" or flow.read("x1")!=number(0,64): raise Gap("unproven aggregate field access")
    value=flow.frame.load(receiver.data+offset,4)
    if value.kind!="float": raise Gap("unproven float aggregate stack field")
    flow.calls.append(dict(pc=flow.pc,method=method["index"],target=target,aggregateFieldOffset=offset))
    flow.clobber()
    flow.regs["v0"]=value
    return True
