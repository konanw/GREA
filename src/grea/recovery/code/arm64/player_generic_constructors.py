"""Project parameterless generic constructors whose registered bodies agree across instantiations."""

import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

from grea.recovery.io import sha
from .components import encoded_slot, exact_body, immediate, qualified, storage_name
from .layout import ClosedReference, Gap, WIDTH
from .player_constructors import supported_base


def registered_base_field(registration, owner, offset):
    """Find an inherited field using the native offsets of a nongeneric base."""
    layout = registration.layout
    seen = set()
    current = owner
    while isinstance(current, (int, ClosedReference)) and current not in seen:
        seen.add(current)
        if isinstance(current, ClosedReference):
            declaration = layout.types[current.definition]
            if declaration["flags"] & 0x18:
                break
            parent = declaration["parentTypeIndex"]
            current = registration.generic_type(parent, current) if parent >= 0 else None
        elif layout.is_ref(current) and not layout.types[current]["flags"] & 32:
            if layout.field_map(current).get(offset) is not None:
                return current
            current = registration.parent(current)
        else:
            break
    return None


def value_storage_shape(layout, kind, seen=()):
    """Return size and natural alignment from a complete registered sequential value layout."""
    if kind in WIDTH and not layout.is_ref(kind):
        return WIDTH[kind], WIDTH[kind]
    if not isinstance(kind, int) or kind in seen or len(seen) >= 8 or not layout.bits[kind] & 1:
        raise Gap("unsupported generic value field layout")
    if layout.bits[kind] & 2:
        width = WIDTH[layout.scalar(kind)]
        return width, width
    declared = layout.types[kind]
    if (declared["genericContainerIndex"] >= 0 or declared["flags"] & 0x18 != 8
            or layout.bits[kind] & 0xc00 != 0xc00):
        raise Gap("unsupported generic value field packing")
    end, alignment = 0, 1
    for offset, field in sorted(layout.field_map(kind).items()):
        if not field:
            raise Gap("ambiguous generic value field layout")
        width, align = value_storage_shape(layout, field.kind, (*seen, kind))
        if offset != (end + align - 1) & -align:
            raise Gap("unproven generic value field alignment")
        end, alignment = offset + width, max(alignment, align)
    size = (end + alignment - 1) & -alignment
    pointer = layout.elf.pointer(layout.size_ptrs + 8 * kind)
    if (not size or not pointer
            or struct.unpack_from("<Ii", layout.elf.data, layout.elf.offset(pointer, 8)) != (16 + size, size)):
        raise Gap("incomplete generic value field layout")
    return size, alignment


def reference_fields(registration, owner, *, through=None):
    """Lay out supported fields with their AArch64 alignment in each class."""
    layout=registration.layout
    current=owner
    hierarchy=[]
    while isinstance(current,ClosedReference) and current.definition not in [entry.definition for entry in hierarchy]:
        hierarchy.append(current)
        current=registration.generic_type(layout.types[current.definition]["parentTypeIndex"],current)
    if current!="object": raise Gap("unproven generic constructor hierarchy")
    return reference_prefix(registration, reversed(hierarchy), 16, through)


def reference_prefix(registration, classes, offset, through, *, resolve=None):
    """Lay out classes in base-first order after a proven instance prefix."""
    layout = registration.layout
    fields={}
    for current in classes:
        t=layout.types[current.definition]
        if t["flags"]&0x18: raise Gap("explicit or sequential generic class layout")
        for field in layout.fields[t["fieldStart"]:t["fieldStart"]+t["fieldCount"]]:
            if through is not None and offset > through:
                return fields
            _,attributes=layout.descriptor(field["typeIndex"])
            if attributes&0x50: continue
            kind = (resolve or registration.generic_type)(field["typeIndex"], current)
            if layout.is_ref(kind):
                width = alignment = 8
            else:
                width, alignment = value_storage_shape(layout, kind)
            offset = (offset + alignment - 1) & -alignment
            fields[offset]=(field,kind,current.definition)
            offset+=width
        offset=(offset+7)&~7
    return fields


def constructor_graph(registration, method, helpers, targets, selected, owners, address, operations):
    """Lift a registered generic constructor under its declaring type's open parameters."""
    from .player_blocks import Blocks
    from .player_calls import Operand
    from .player_eh import protected_sites
    from .player_flow import PlayerFlow

    layout = registration.layout
    owner = method["declaringType"]
    if owners is None or registration.parent(owner) != "object" or protected_sites(layout.elf, address, 4 * len(operations)):
        raise Gap("generic constructor requires a proven empty base and no managed exception regions")
    specs = [spec for spec, (mid, cls, args) in registration.bodies[address]
             if mid == method["index"] and cls >= 0 and args < 0]
    if not specs:
        raise Gap("missing constructor MethodSpec for the registered body")
    spec = min(specs)
    _, parameters = registration.generic_parameters(owner)
    instructions = [(address + 4 * index, op, args) for index, (op, args) in enumerate(operations)]
    flow = PlayerFlow(registration, helpers, targets, method, selected, owners.copy(), instructions,
                      {spec: {"classArguments": parameters}}, spec)
    flow.regs["g0"] = Operand(flow.closed_instance, "this")
    graph = Blocks(flow)
    lines = graph.run()
    if flow.gaps:
        raise Gap(flow.gaps[0]["reason"])
    bases = [call for call in flow.calls if call.get("pc") == flow.base_call
             and supported_base(layout, targets.get(call.get("target")), "object")]
    if len(bases) != 1:
        raise Gap("generic constructor has no single recovered base call")
    base = bases[0]["pc"]
    throws = {helpers[key] for key in ("nullException", "indexOutOfRangeException", "arrayTypeMismatchException") if key in helpers}
    for pc, op, args in instructions:
        if pc < base and op in ("ret", "br"):
            raise Gap("generic constructor can exit before the managed base call")
        if op not in ("b", "cbz", "cbnz", "tbz", "tbnz") and not op.startswith("b."):
            continue
        destination = immediate(args.rsplit(", ", 1)[-1])
        if pc < base < destination or pc < base and not address <= destination < flow.end:
            target_op, target_args = flow.ins.get(destination, ("", ""))
            if target_op != "bl" or immediate(target_args) not in throws:
                raise Gap("generic constructor can branch around the managed base call")
        if pc > base >= destination >= address:
            raise Gap("generic constructor can re-enter the managed base call")
    normalized = tuple(re.sub(r"\bblock_[0-9a-f]+_(\d+)\b", r"block_\1", line) for line in lines)
    details = dict(baseMethod=bases[0]["method"], basicBlocks=len(graph.states), methodSpec=spec)
    return (tuple(sorted(flow.fields)), normalized), details, flow.owners


def recover(registration, method, helpers, targets, selected, shared=None, *, owners=None):
    layout=registration.layout
    owner=method["declaringType"]
    if (method["name"]!=".ctor" or method["flags"]&0x410 or method["parameterCount"] or method["genericContainerIndex"]>=0
            or layout.types[owner]["genericContainerIndex"]<0 or registration.kind(method["returnTypeIndex"])!="void"):
        raise Gap("unsupported generic constructor signature")
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    projections=set()
    evidence=[]
    graph_owners = set()
    for address in registration.implementations(method["index"]):
        raw=exact_body(layout,address)
        ops=[(op,s) for _,_,op,s in decoder.disasm_lite(raw,address)]
        if len(ops)*4!=len(raw): raise Gap("incomplete registered constructor extent")
        note=dict(rva=address,bytes=len(raw),bodySha256=sha(raw))
        if len(ops)==2 and ops[0]==("mov","x1, xzr") and ops[1][0]=="b":
            base=targets.get(immediate(ops[1][1]))
            if registration.parent(owner)!="object" or not supported_base(layout,base,"object"):
                raise Gap("generic constructor does not forward to the empty object constructor")
            projections.add((None,"return;"))
            note["baseMethod"]=base["index"]
        elif len(ops)==4 and ops[1]==("mov","x1, xzr") and ops[2][0]=="strb" and ops[3][0]=="b":
            value=re.fullmatch(r"(w(?:[89]|1[0-7])), #([01])",ops[0][1])
            field=re.fullmatch(r"(w\d+), \[x0, #(0x[0-9a-f]+|\d+)\]",ops[2][1])
            base=targets.get(immediate(ops[3][1]))
            if (ops[0][0]!="mov" or not value or not field or value[1]!=field[1]
                    or registration.parent(owner)!="object" or not supported_base(layout,base,"object")):
                raise Gap("unproven generic boolean initializer")
            fields=set()
            for spec,(mid,_,_) in registration.bodies[address]:
                if mid!=method["index"]: continue
                closed=registration.method_class(spec)
                if not isinstance(closed,ClosedReference) or closed.definition!=owner:
                    raise Gap("unbound generic boolean initializer")
                member=reference_fields(registration,closed).get(int(field[2],0))
                if not member or member[1:]!=("bool",owner):
                    raise Gap("generic boolean initializer differs from field layout")
                fields.add(member[0]["index"])
            if len(fields)!=1: raise Gap("inconsistent generic boolean field")
            index=fields.pop()
            name=storage_name(layout.fields[index]["name"])
            projections.add((index,f"this.{name} = {'true' if value[2]=='1' else 'false'};"))
            note.update(baseMethod=base["index"],field=index)
        elif (len(ops)==5 and ops[:2]==[("ldr","x8, [x1, #0x20]"),("ldr","x8, [x8, #0xc0]")]
                and ops[3:]==[("ldr","x2, [x1, #8]"),("br","x2")] and ops[2][0]=="ldr"
                and (match:=re.fullmatch(r"x1, \[x8(?:, #(0x[\da-f]+|\d+))?\]",ops[2][1]))):
            displacement=int(match[1] or "0",0)
            if displacement%8: raise Gap("unaligned generic base method context")
            base_methods=set()
            for spec,(mid,_,_) in registration.bodies[address]:
                if mid!=method["index"]: continue
                closed=registration.method_class(spec)
                if not isinstance(closed,ClosedReference): raise Gap("unbound generic constructor receiver")
                parent=registration.generic_type(layout.types[owner]["parentTypeIndex"],closed)
                tag,entry=registration.context_operand(closed,displacement//8)
                if tag!="contextMethod" or not isinstance(parent,ClosedReference): raise Gap("unbound generic base method")
                _,mid,arguments,generics=entry
                base=layout.methods[mid]
                if (mid not in selected or generics or arguments!=parent.arguments or base["declaringType"]!=parent.definition
                        or base["name"]!=".ctor" or base["parameterCount"] or base["flags"]&16):
                    raise Gap("different or unselected generic base constructor")
                base_methods.add(mid)
            if len(base_methods)!=1: raise Gap("inconsistent generic base dispatch")
            projections.add((None,"return;"))
            note.update(baseMethod=base_methods.pop(),baseContextSlot=displacement//8)
        elif len(ops) == 46 or (len(ops) == 61 and isinstance(registration.parent(owner), ClosedReference)):
            effect,details=collection_registration(registration,method,address,ops,helpers,targets,selected,shared or {})
            projections.add(effect)
            note.update(details)
        elif len(ops)==43:
            effect,details=collection_initializers(registration,method,address,ops,helpers,targets,selected)
            projections.add(effect)
            note.update(details)
        else:
            try:
                effect,details=type_initializer(registration,method,address,ops,helpers,targets,selected)
            except Gap:
                effect, details, dependencies = constructor_graph(registration, method, helpers, targets, selected, owners, address, ops)
                graph_owners.update(dependencies)
            projections.add(effect)
            note.update(details)
        evidence.append(note)
    if len(projections)!=1: raise Gap("generic constructor instantiations have different effects")
    field,line=projections.pop()
    first=evidence[0]
    proof=dict(**{key:first[key] for key in ("rva","bytes","bodySha256")},registeredConstructorBodies=evidence,status="translated")
    lines=list(line) if isinstance(line,tuple) else [line]
    fields = field if isinstance(field, tuple) else () if field is None else (field,)
    if graph_owners:
        owners.update(graph_owners)
    elif fields:
        lines.append("return;")
    return lines,proof,fields


def collection_initializers(registration, method, address, ops, helpers, targets, selected):
    """Prove both RGCTX-resolved collection initializers and the empty object base."""
    layout = registration.layout
    owner = method["declaringType"]
    base = targets.get(immediate(ops[41][1])) if ops[41][0] == "b" else None
    if registration.parent(owner) != "object" or not supported_base(layout, base, "object"):
        raise Gap("generic collection constructor has a different base")
    if "classSetup" not in helpers:
        raise Gap("unproven generic collection class setup")
    def branch(op, prelude, index):
        return op, f"{prelude}#{address + 4*index:#x}"
    class_setup = ("bl", f"#{helpers['classSetup']:#x}")
    new = ("bl", f"#{helpers['objectNew']:#x}")
    null = branch("cbz", "x0, ", 42)
    resolve = [("ldr", "x8, [x20, #0x20]"), ("mov", "x21, x0"), ("ldr", "x8, [x8, #0xc0]")]
    invoke = [("ldr", "x8, [x1, #8]"), ("blr", "x8")]

    def displacement(index, opcode, register, base_register):
        op, operands = ops[index]
        match = re.fullmatch(rf"{register}, \[{base_register}(?:, #(0x[\da-f]+|\d+))?\]", operands)
        if op != opcode or not match or (offset := int(match[1] or "0", 0)) % 8:
            raise Gap("unproven generic collection operand")
        return offset

    members = [
        (displacement(21, "str", "x21", "x19"), displacement(6, "ldr", "x8", "x8") // 8,
         displacement(18, "ldr", "x1", "x8") // 8),
        (displacement(36, "str", "x21", "x19"), displacement(24, "ldr", "x0", "x8") // 8,
         displacement(33, "ldr", "x1", "x8") // 8),
    ]
    if members[0][0] == members[1][0]:
        raise Gap("generic collection initializers alias")
    expected = [
        ("stp", "x21, x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"),
        ("ldr", "x8, [x1, #0x20]"), ("mov", "x20, x1"), ("mov", "x19, x0"),
        ("ldr", "x8, [x8, #0xc0]"), ops[6], ("ldrb", "w9, [x8, #0x132]"),
        branch("tbnz", "w9, #0, ", 12), ("mov", "x0, x8"), class_setup, ("mov", "x8, x0"), ("mov", "x0, x8"),
        new, null, *resolve, ops[18], *invoke, ops[21],
        ("ldr", "x8, [x20, #0x20]"), ("ldr", "x8, [x8, #0xc0]"), ops[24],
        ("ldrb", "w8, [x0, #0x132]"), branch("tbnz", "w8, #0, ", 28), class_setup,
        new, null, *resolve, ops[33], *invoke, ops[36],
        ("mov", "x0, x19"), ("ldp", "x19, x30, [sp, #0x10]"), ("mov", "x1, xzr"),
        ("ldp", "x21, x20, [sp], #0x20"), ops[41], ("bl", f"#{helpers['nullException']:#x}"),
    ]
    if ops != expected:
        raise Gap("unproven two-collection initializer")
    _, formal = registration.generic_parameters(owner)
    projections = set()
    constructor_ids = set()
    for spec, (mid, _, _) in registration.bodies[address]:
        if mid != method["index"]:
            continue
        closed = registration.method_class(spec)
        if not isinstance(closed, ClosedReference) or closed.definition != owner:
            raise Gap("unbound generic collection receiver")
        fields = reference_fields(registration, closed)
        assignments, indexes, constructors = [], [], []
        for offset, type_slot, constructor_slot in members:
            member, kind, declaring = fields.get(offset, (None, None, None))
            if (not member or declaring != owner or not isinstance(kind, ClosedReference)
                    or registration.context_operand(closed, type_slot) != ("class", kind)):
                raise Gap("generic collection allocation differs from its field")
            tag, entry = registration.context_operand(closed, constructor_slot)
            if tag != "contextMethod":
                raise Gap("unproven generic collection constructor context")
            _, constructor, arguments, method_arguments = entry
            callee = layout.methods[constructor]
            framework_collection = (layout.assembly[kind.definition] == "mscorlib"
                                    and layout.names[kind.definition] in (("System.Collections.Generic", "List`1"),
                                                                         ("System.Collections.Generic", "Dictionary`2")))
            if (callee["declaringType"] != kind.definition or arguments != kind.arguments or method_arguments
                    or callee["name"] != ".ctor" or callee["parameterCount"] or callee["flags"] & 0x17 != 6
                    or not (framework_collection or constructor in selected and constructor != method["index"])):
                raise Gap("generic collection constructors differ from their allocation")
            open_kind = registration.generic_type(member["typeIndex"], ClosedReference(owner, formal))
            assignments.append(f"this.{storage_name(member['name'])} = new {qualified(layout, open_kind)}();")
            indexes.append(member["index"])
            constructors.append(constructor)
        projections.add((tuple(indexes), tuple(assignments)))
        constructor_ids.add(tuple(constructors))
    if len(projections) != 1 or len(constructor_ids) != 1:
        raise Gap("registered collection initializers disagree")
    fields, assignments = projections.pop()
    return (fields, assignments), dict(fields=list(fields), baseMethod=base["index"],
                                       collectionConstructors=list(constructor_ids.pop()))


def collection_registration(registration, method, address, ops, helpers, targets, selected, shared):
    """Recover context-allocated collection fields that precede an empty base call and registration."""
    layout = registration.layout
    end = len(ops) - 1
    tail = end - 15
    null = ("cbz", f"x0, #{address + 4 * end:#x}")
    prefix = {
        0: ("str", "x22, [sp, #-0x30]!"), 1: ("stp", "x21, x20, [sp, #0x10]"),
        2: ("stp", "x19, x30, [sp, #0x20]"), 5: ("mov", "x20, x1"), 6: ("mov", "x19, x0"),
        7: ("tbnz", f"w8, #0, #{address + 52:#x}"), 10: ("bl", f"#{helpers['initializeMetadata']:#x}"),
        11: ("mov", "w8, #1"), 12: ("strb", ops[4][1]),
    }
    flag = re.fullmatch(r"x21, #(0x[0-9a-f]+)", ops[3][1])
    byte = re.fullmatch(r"w8, \[x21, #(0x[0-9a-f]+|\d+)\]", ops[4][1])
    if (any(ops[index] != expected for index, expected in prefix.items())
            or [ops[index][0] for index in (3, 4, 8, 9)] != ["adrp", "ldrb", "adrp", "ldr"]
            or not flag or not byte or not layout.elf.zero_byte(int(flag[1], 0) + int(byte[1], 0))):
        raise Gap("unrecognized generic collection constructor")
    getter_slot = encoded_slot(layout, ops[8][1], ops[9][1], "x0")
    if getter_slot[1] != 6:
        raise Gap("constructor registration lacks its getter MethodSpec")

    def context_slot(instruction, register):
        op, operands = instruction
        match = re.fullmatch(rf"{register}, \[x8(?:, #(0x[0-9a-f]+|\d+))?\]", operands)
        if op != "ldr" or not match or (displacement := int(match[1] or "0", 0)) % 8:
            raise Gap("unproven generic constructor context slot")
        return displacement // 8

    storage = []
    cursor = 13
    getter_load = False
    while cursor < tail:
        expected_setup = {
            0: ("ldr", "x8, [x20, #0x20]"), 1: ("ldr", "x8, [x8, #0xc0]"),
            3: ("ldrb", "w8, [x0, #0x132]"), 4: ("tbnz", f"w8, #0, #{address + 4 * (cursor + 6):#x}"),
            5: ("bl", f"#{helpers.get('classSetup', 0):#x}"), 6: ("bl", f"#{helpers['objectNew']:#x}"),
            7: null, 8: ("ldr", "x8, [x20, #0x20]"),
        }
        if cursor + 15 > tail or any(ops[cursor + index] != expected for index, expected in expected_setup.items()):
            raise Gap("unrecognized generic collection allocation")
        allocation = context_slot(ops[cursor + 2], "x0")
        getter_load = cursor + 17 == tail
        call = cursor + 9
        if getter_load:
            if (ops[call][0] != "adrp" or ops[call + 5][0] != "ldr"
                    or encoded_slot(layout, ops[call][1], ops[call + 5][1], "x22") != getter_slot):
                raise Gap("different metadata slots for generic constructor registration")
            call += 1
        if (ops[call:call + 2] != [("mov", "x21, x0"), ("ldr", "x8, [x8, #0xc0]")]
                or ops[call + 3] != ("ldr", "x8, [x1, #8]")):
            raise Gap("unproven generic collection construction")
        constructor = context_slot(ops[call + 2], "x1")
        dispatch = call + 4 + int(getter_load)
        op, operands = ops[dispatch + 1]
        field = re.fullmatch(r"x21, \[x19, #(0x[0-9a-f]+|\d+)\]", operands)
        if ops[dispatch] != ("blr", "x8") or op != "str" or not field:
            raise Gap("unproven generic collection field store")
        storage.append((allocation, constructor, int(field[1], 0)))
        cursor = dispatch + 2
    if cursor != tail or not getter_load or len({offset for _, _, offset in storage}) != len(storage):
        raise Gap("incomplete or overlapping generic collection stores")

    tail_ops = {
        0: ("ldr", "x8, [x20, #0x20]"), 1: ("mov", "x0, x19"), 2: ("ldr", "x8, [x8, #0xc0]"),
        4: ("ldr", "x8, [x1, #8]"), 5: ("blr", "x8"), 6: ("ldr", "x0, [x22]"),
        8: null, 9: ("mov", "x1, x19"), 10: ("ldp", "x19, x30, [sp, #0x20]"),
        11: ("ldp", "x21, x20, [sp, #0x10]"), 12: ("mov", "x2, xzr"), 13: ("ldr", "x22, [sp], #0x30"),
        15: ("bl", f"#{helpers['nullException']:#x}"),
    }
    if (any(ops[tail + index] != expected for index, expected in tail_ops.items())
            or ops[tail + 7][0] != "bl" or ops[tail + 14][0] != "b"):
        raise Gap("unproven base call or generic registration tail")
    base_slot = context_slot(ops[tail + 3], "x1")
    getter = shared.get(getter_slot[2])
    target = targets.get(immediate(ops[tail + 14][1]))
    if (not getter or getter["rva"] != immediate(ops[tail + 7][1]) or not target or target["index"] not in selected
            or target["flags"] & 0x57 != 6 or target["parameterCount"] != 1 or registration.kind(target["returnTypeIndex"]) != "void"):
        raise Gap("unselected generic constructor registration target")
    getter_method = layout.methods[getter["method"]]
    host = registration.method_class(getter_slot[2])
    if (getter_method["flags"] & 0x17 != 0x16 or getter_method["parameterCount"]
            or registration.generic_type(getter_method["returnTypeIndex"], host) != target["declaringType"]):
        raise Gap("generic constructor registration getter returns a different receiver")
    owner = method["declaringType"]
    argument, _ = next(layout.parameters(target, registration.kind))
    if argument not in registration.interfaces(owner):
        raise Gap("generic registration receiver lacks its original interface")
    _, formal = registration.generic_parameters(owner)
    open_owner = ClosedReference(owner, formal)

    def context_constructor(closed, slot, expected):
        tag, entry = registration.context_operand(closed, slot)
        if tag != "contextMethod" or not isinstance(expected, ClosedReference):
            raise Gap("unproven generic collection constructor context")
        _, idx, arguments, types = entry
        called = layout.methods[idx]
        if (called["declaringType"] != expected.definition or arguments != expected.arguments or types
                or called["name"] != ".ctor" or called["parameterCount"] or called["flags"] & 16):
            raise Gap("different constructor at registered class context slot")
        return idx

    families = {
        ("mscorlib", "System.Collections.Generic", "List`1"),
        ("mscorlib", "System.Collections.Generic", "Queue`1"),
        ("System.Core", "System.Collections.Generic", "HashSet`1"),
    }
    proofs = set()
    for spec, (mid, _, _) in registration.bodies[address]:
        if mid != method["index"]:
            continue
        closed = registration.method_class(spec)
        parent = registration.generic_type(layout.types[owner]["parentTypeIndex"], closed)
        base_id = context_constructor(closed, base_slot, parent)
        if base_id not in selected or recover(registration, layout.methods[base_id], helpers, targets, set())[0] != ["return;"]:
            raise Gap("generic base initializer has observable effects")
        fields = reference_fields(registration, closed)
        writes = []
        for allocation, constructor, offset in storage:
            member, kind, declaring = fields.get(offset, (None, None, None))
            if (not member or declaring != owner or not isinstance(kind, ClosedReference)
                    or registration.context_operand(closed, allocation) != ("class", kind)
                    or (layout.assembly[kind.definition], *layout.names[kind.definition]) not in families):
                raise Gap("generic constructor allocation or field type differs from its registration")
            ctor = context_constructor(closed, constructor, kind)
            if layout.methods[ctor]["flags"] & 0x17 != 6:
                raise Gap("generic collection constructor is not publicly callable")
            open_field = registration.generic_type(member["typeIndex"], open_owner)
            assignment = f"this.{storage_name(member['name'])} = new {qualified(layout, open_field)}();"
            writes.append((member["index"], offset, assignment, ctor))
        proofs.add((base_id, tuple(writes)))
    if len(proofs) != 1:
        raise Gap("registered generic collection constructors disagree")
    base_id, writes = proofs.pop()
    register = f"{qualified(layout, host)}.{getter['emittedName']}().{storage_name(target['name'])}(this);"
    fields = tuple(index for index, _, _, _ in writes)
    statements = tuple(assignment for _, _, assignment, _ in writes) + (register,)
    evidence = dict(baseMethod=base_id, getterMethodSpec=getter_slot[2], registrationMethod=target["index"])
    if len(writes) == 1:
        index, offset, _, ctor = writes[0]
        evidence.update(field=index, fieldOffset=offset, collectionConstructor=ctor)
    else:
        evidence["collectionFields"] = [dict(field=index, fieldOffset=offset, collectionConstructor=ctor)
                                         for index, offset, _, ctor in writes]
    return (fields, statements), evidence

def type_initializer(registration, method, address, ops, helpers, targets, selected):
    layout=registration.layout
    if len(ops)!=38: raise Gap("unrecognized registered generic constructor")
    fixed={0:("stp","x23, x22, [sp, #-0x30]!"),1:("stp","x21, x20, [sp, #0x10]"),2:("stp","x19, x30, [sp, #0x20]"),
           9:("mov","x20, x1"),10:("mov","x19, x0"),11:("tbnz",f"w8, #0, #{address+80:#x}"),
           14:("bl",f"#{helpers['initializeMetadata']:#x}"),17:("bl",f"#{helpers['initializeMetadata']:#x}"),18:("mov","w8, #1"),
           20:("ldr","x0, [x22]"),21:("ldr","x21, [x21]"),22:("ldr","w8, [x0, #0xe0]"),23:("cbnz",f"w8, #{address+100:#x}"),
           24:("bl",f"#{helpers['classInit']:#x}"),25:("mov","x0, x21"),26:("mov","x1, xzr"),29:("ldr","x8, [x20, #0x20]"),
           30:("mov","x0, x19"),31:("ldp","x19, x30, [sp, #0x20]"),32:("ldp","x21, x20, [sp, #0x10]"),
           33:("ldr","x8, [x8, #0xc0]"),35:("ldr","x2, [x1, #8]"),36:("ldp","x23, x22, [sp], #0x30"),37:("br","x2")}
    field=re.fullmatch(r"x0, \[x19, #(0x[0-9a-f]+)\]",ops[28][1])
    context=re.fullmatch(r"x1, \[x8, #(0x[0-9a-f]+)\]",ops[34][1])
    if (any(ops[i]!=expected for i,expected in fixed.items()) or ops[3][0]!="adrp" or not re.fullmatch(r"x23, #0x[0-9a-f]+",ops[3][1])
            or ops[6][0]!="ldrb" or not re.fullmatch(r"w8, \[x23, #(?:0x[0-9a-f]+|[0-9]+)\]",ops[6][1]) or ops[19]!=("strb",ops[6][1])
            or ops[27][0]!="bl" or ops[28][0]!="str" or not field or ops[34][0]!="ldr" or not context):
        raise Gap("unproven generic constructor instructions")
    def slot(first,second,register):
        if (ops[first][0],ops[second][0])!=("adrp","ldr"): raise Gap("unbound constructor metadata load")
        return encoded_slot(layout,ops[first][1],ops[second][1],register)
    type_slot,class_slot=slot(4,7,"x21"),slot(5,8,"x22")
    if type_slot!=slot(15,16,"x0") or class_slot!=slot(12,13,"x0") or type_slot[1]!=2 or class_slot[1]!=1:
        raise Gap("constructor metadata guards differ from type operands")
    runtime_type=registration.kind(class_slot[2])
    if not isinstance(runtime_type,int) or layout.assembly[runtime_type]!="mscorlib" or layout.names[runtime_type]!=("System","Type"):
        raise Gap("unproven runtime type class")
    handle=registration.kind(type_slot[2])
    getter=targets.get(immediate(ops[27][1]))
    if not getter or (getter["declaringType"],getter["name"],getter["flags"]&0x17,getter["parameterCount"])!=(runtime_type,"GetTypeFromHandle",0x16,1):
        raise Gap("unproven runtime type lookup")
    param,_=next(layout.parameters(getter,registration.kind))
    if (registration.kind(getter["returnTypeIndex"])!=runtime_type or not isinstance(param,int) or layout.assembly[param]!="mscorlib"
            or layout.names[param]!=("System","RuntimeTypeHandle")): raise Gap("different runtime type handle signature")
    offset=int(field[1],16)
    slot_offset=int(context[1],16)
    if slot_offset%8: raise Gap("misaligned constructor RGCTX operand")
    projections=set()
    for spec,(mid,_,_) in registration.bodies[address]:
        if mid!=method["index"]: continue
        closed=registration.method_class(spec)
        if not isinstance(closed,ClosedReference): raise Gap("missing closed constructor owner")
        parent=registration.generic_type(layout.types[closed.definition]["parentTypeIndex"],closed)
        tag,entry=registration.context_operand(closed,slot_offset//8)
        if tag!="contextMethod" or not isinstance(parent,ClosedReference): raise Gap("unproven generic base call")
        _,base_id,base_args,args=entry
        base=layout.methods[base_id]
        if (base_id not in selected or base["name"]!=".ctor" or base["parameterCount"] or args or base_args!=parent.arguments
                or base["declaringType"]!=parent.definition): raise Gap("unselected or different closed base constructor")
        # Moving the direct base call before the assignment is valid only for the empty object forwarding body.
        base_lines,_,_=recover(registration,base,helpers,targets,set())
        if base_lines!=["return;"]: raise Gap("generic base constructor has observable effects")
        member,kind,owner=reference_fields(registration,closed).get(offset,(None,None,None))
        if not member or kind!=runtime_type or owner!=closed.definition or layout.descriptor(member["typeIndex"])[1]&0x30!=0x20:
            raise Gap("unproven readonly type field at the native store offset")
        projections.add((member["index"],f"this.{storage_name(member['name'])} = typeof({qualified(layout,handle)});",base_id))
    if len(projections)!=1: raise Gap("unproven generic constructor field or base identity")
    field,line,base_id=projections.pop()
    return (field,line),dict(field=field,fieldOffset=offset,baseMethod=base_id,baseContextSlot=slot_offset//8,typeMethod=getter["index"])
