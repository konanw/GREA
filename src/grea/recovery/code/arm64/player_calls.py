"""Typed managed calls at IL2CPP AAPCS64 call sites in Player components."""

from dataclasses import dataclass, replace
import re
import struct

from .components import cs_name, exact_body, framework_type, immediate, qualified, storage_name
from .layout import ClosedReference, OutStruct, RefClass, ReferenceVector, ValueVector, Gap, MATRIX_TYPES, VECTOR_TYPES, WIDTH, async_framework_type, task_awaiter
from grea.recovery.io import sha
from .player_flow_signals import Return

PARSE_TYPES = {"Int32": ("int", 8), "Int64": ("long", 10), "UInt64": ("ulong", 11), "Double": ("double", 13)}


@dataclass(frozen=True)
class Operand:
    kind: object
    text: str = ""
    data: object = None
    width: int = 64


def number(value, width):
    return Operand("bits", data=value & ((1 << width) - 1), width=width)


def method_name(method):
    # Keep Unity messages by name. Accessor MethodDefs do not require a
    # reconstructed PropertyDef to be callable from another generated class.
    return cs_name(method["name"])


def result_type(layout, method, arguments, registration=None):
    return method_type(layout,method,arguments,method["returnTypeIndex"],registration)


def method_type(layout, method, arguments, idx, registration=None):
    datum, descriptor = layout.descriptor(idx)
    modifier = descriptor & 0x7f000000
    if descriptor >> 16 & 255 == 0x1d and not descriptor & 0x7f000000 and registration is not None:
        pointer=layout.elf.pointer(layout.type_ptrs+idx*8)
        element=registration.type_pointers.get(layout.elf.pointer(pointer))
        if element is not None and layout.descriptor(element)[1] >> 16 & 255 == 0x1e:
            kind=method_type(layout,method,arguments,element,registration)
            if isinstance(kind,int) and layout.is_ref(kind): return ReferenceVector(kind)
        return registration.kind(idx)
    if descriptor >> 16 & 255 == 0x15 and registration is not None:
        return registration.generic_type(idx,None,lambda i:method_type(layout,method,arguments,i,registration))
    if descriptor >> 16 & 255 != 0x1e or modifier not in (0, 0x20000000):
        return layout.kind(idx)
    container = method["genericContainerIndex"]
    start, size = layout.tables[14]  # Il2CppGenericContainer
    if not 0 <= container < size // 16:
        raise Gap("unregistered method type parameter")
    owner, arity, is_method, first = struct.unpack_from("<4i", layout.raw, start + container*16)
    if owner != method["index"] or not is_method or arity != len(arguments) or not first <= datum < first + arity:
        raise Gap("generic return parameter outside the MethodDef container")
    argument = arguments[datum-first]
    if not modifier:
        return argument
    if descriptor & 3 or not layout.is_ref(argument):
        raise Gap("unsupported by-reference method type argument")
    if isinstance(argument, (int, ClosedReference, ReferenceVector)):
        return RefClass(argument)
    if isinstance(argument, str):
        return "ref " + argument
    raise Gap("unrepresentable by-reference method type argument")


def calls_without_gpr(flow,target,position,chain=()):
    """Prove which direct callees cannot observe the incoming scalar register."""
    from .player_enumerators import operations
    layout, registration = flow.layout, flow.registration
    result=set()
    for op,operand in operations(flow,target):
        if op not in ("bl","b"): continue
        address=int(operand[1:],0)
        method=flow.targets.get(address)
        if address==flow.helpers.get("classInit") and position>=1:
            result.add(address)
            continue
        if method is None and position>=1:
            bodies=flow.registration.bodies.get(address,())
            if len(bodies)==1:
                specialization=flow.layout.methods[bodies[0][1][0]]
                if specialization["flags"]&0x2010==16 and not specialization["implementationFlags"]&3 and not specialization["parameterCount"]:
                    result.add(address)
            continue
        if method and position >= 3 and unity_set_active_wrapper(flow, method, address):
            result.add(address)
            continue
        if (method is None or method["index"] not in flow.allowed or method["genericContainerIndex"]>=0
                or layout.types[method["declaringType"]]["genericContainerIndex"]>=0
                or method["flags"]&0x2000 or method["implementationFlags"]&3): continue
        try: parameters=tuple(k for k,_ in layout.parameters(method,registration.kind))
        except Gap: continue
        if not all(k in WIDTH or layout.is_ref(k) or isinstance(k,int) and layout.bits[k]&2
                   or isinstance(k,(RefClass,OutStruct)) or isinstance(k,str) and k.startswith(("ref ","out ")) for k in parameters):
            continue
        first = int(not method["flags"] & 16)
        parameter = position - first
        if parameter > len(parameters):
            result.add(address)
        elif (position >= 2 and 0 <= parameter < len(parameters) and not {"float", "double"}.intersection(parameters)
                and (layout.is_ref(parameters[parameter]) or parameters[parameter] in ("int", "uint"))
                and address != target and address not in chain and len(chain) < 6
                and address in layout.elf.extents):
            try: returns = registration.kind(method["returnTypeIndex"])
            except Gap: continue
            if not (returns == "void" or returns in WIDTH or layout.is_ref(returns)
                    or isinstance(returns, int) and layout.bits[returns] & 2):
                continue
            nested = calls_without_gpr(flow, address, position, (*chain, target))
            if registration.ignores_receiver(address, argument=position, void_return=True,
                    unary_helper=flow.helpers.get("initializeMetadata"), null_throw=flow.helpers.get("nullException"),
                    range_throw=flow.helpers.get("indexOutOfRangeException"), calls_without_argument=nested):
                result.add(address)
    return tuple(sorted(result))


def unity_set_active_wrapper(flow, method, address):
    """Verify the public call preserves only the receiver and Boolean argument."""
    from .player_enumerators import operations

    layout = flow.layout
    owner = method["declaringType"]
    if (method.get("name") != "SetActive" or layout.assembly[owner] != "UnityEngine.CoreModule"
            or layout.names[owner] != ("UnityEngine", "GameObject") or method["flags"] & 0x17 != 6
            or method["genericContainerIndex"] >= 0 or flow.registration.kind(method["returnTypeIndex"]) != "void"
            or [kind for kind, _ in layout.parameters(method, flow.registration.kind)] != ["bool"]):
        return False
    ops = operations(flow, address)
    if (len(ops) != 17 or ops[:2] != [("stp", "x21, x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]")]
            or ops[2][0] != "adrp" or not ops[2][1].startswith("x21, ")
            or ops[3][0] != "ldr" or not ops[3][1].startswith("x2, [x21, ")
            or ops[4:7] != [("mov", "w19, w1"), ("mov", "x20, x0"), ("cbnz", f"x2, #{address + 48:#x}")]
            or ops[7][0] != "adrp" or not ops[7][1].startswith("x0, ")
            or ops[8][0] != "add" or not ops[8][1].startswith("x0, x0, ") or ops[9][0] != "bl"
            or ops[10:12] != [("mov", "x2, x0"), ("str", "x0, " + ops[3][1][4:])]
            or ops[12:] != [("and", "w1, w19, #1"), ("ldp", "x19, x30, [sp, #0x10]"),
                            ("mov", "x0, x20"), ("ldp", "x21, x20, [sp], #0x20"), ("br", "x2")]):
        return False
    symbol = immediate(ops[7][1].split(", ")[-1]) + immediate(ops[8][1].split(", ")[-1])
    return layout.elf.name(symbol) == "UnityEngine.GameObject::SetActive(System.Boolean)"


def accepts(layout, source, target):
    if source == target:
        return True
    if target=="object[]" and (source=="string[]" or isinstance(source,ReferenceVector) and layout.is_ref(source.element)):
        return True
    if (isinstance(target,ClosedReference) and layout.assembly[target.definition]=="mscorlib"
            and layout.types[target.definition]["flags"]&32
            and layout.names[target.definition] in (("System.Collections.Generic","IReadOnlyList`1"),
                                                   ("System.Collections.Generic","IReadOnlyCollection`1"),
                                                   ("System.Collections.Generic","IEnumerable`1"))):
        if isinstance(source,(ReferenceVector,ValueVector)) or source in VECTOR_TYPES:
            element=source.element if isinstance(source,(ReferenceVector,ValueVector)) else source[:-2]
            return target.arguments==(element,)
        if (isinstance(source,ClosedReference) and layout.assembly[source.definition]=="mscorlib"
                and layout.names[source.definition]==("System.Collections.Generic","List`1")):
            return target.arguments==source.arguments
    if source=="string" and isinstance(target,int) and layout.assembly[target]=="mscorlib" and layout.names[target]==("System","String"):
        return True
    if (isinstance(source,str) and source.endswith("[]") and layout.is_ref(source) and isinstance(target,int)
            and layout.assembly[target]=="mscorlib" and layout.names[target]==("System","Array")):
        return True
    if target == "object" and layout.is_ref(source):
        return True
    if isinstance(target,int) and layout.types[target]["flags"] & 32 and isinstance(source,int):
        if layout.types[source]["flags"]&32:
            # Interface declarations record their own bases separately from concrete vtable offsets.
            pending,seen=[source],set()
            offset,size=layout.tables[16]
            while pending:
                iface=pending.pop()
                if iface==target: return True
                if iface in seen: continue
                seen.add(iface)
                decl=layout.types[iface]
                first,count=decl["interfacesStart"],decl["interfacesCount"]
                if not count: continue
                if not 0<=first<=size//4-count: raise Gap("invalid base-interface range")
                for n in range(first,first+count):
                    idx=struct.unpack_from("<i",layout.raw,offset+4*n)[0]
                    base,flags=layout.descriptor(idx)
                    if flags>>16&255==0x12 and layout.types[base]["flags"]&32: pending.append(base)
            return False
        pos,_ = layout.tables[19]
        row = struct.unpack_from("<16i8HII",layout.raw,pos+88*source)
        start,size = layout.tables[18]
        if not row[23]:
            return False
        if not 0<=row[15]<=size//8-row[23]:
            raise Gap("invalid implemented interface range")
        for i in range(row[15],row[15]+row[23]):
            index = struct.unpack_from("<i",layout.raw,start+i*8)[0]
            data,flags = layout.descriptor(index)
            if flags>>16 & 255==0x12 and data==target:
                return True
        return False
    visited = set()
    if isinstance(source, ClosedReference):
        source = source.definition
    while isinstance(source, int) and source not in visited:
        visited.add(source)
        parent = layout.types[source]["parentTypeIndex"]
        if parent < 0:
            break
        _,bits = layout.descriptor(parent)
        if bits >> 16 & 255 == 0x15:
            klass = layout.elf.pointer(layout.elf.pointer(layout.type_ptrs+8*parent))
            definition = layout.elf.pointer(klass)
            source,flags = struct.unpack_from("<QI",layout.elf.data,layout.elf.offset(definition,12))
            if flags >> 16 & 255 != 0x12 or source>=len(layout.types):
                raise Gap("unproven generic base type")
        else:
            source = layout.kind(parent)
        if source == target:
            return True
    return False


def framework_tick_value(layout,kind):
    if not isinstance(kind,int) or layout.assembly[kind]!="mscorlib": return False
    scalar={("System","DateTime"):"ulong",("System","TimeSpan"):"long"}.get(layout.names[kind])
    return scalar is not None and layout.scalar(kind)==scalar


def framework_decimal(layout, kind):
    if (not isinstance(kind, int) or layout.names[kind] != ("System", "Decimal")
            or layout.assembly[kind] != "mscorlib" or layout.bits[kind] & 3 != 1):
        return False
    sizes = layout.elf.pointer(layout.size_ptrs + 8 * kind)
    return bool(sizes and struct.unpack_from("<Ii", layout.elf.data, layout.elf.offset(sizes, 8)) == (32, 16))


def decimal_halves(kind, text):
    return tuple(Operand("recordPart", text, (kind, offset), width=64) for offset in (0, 8))


def decimal_argument(flow, kind, start):
    if start > 6 or start % 2:
        raise Gap("unproven Decimal register pair")
    first, second = (flow.read("x" + str(start + index)) for index in range(2))
    if not first.text or (first, second) != decimal_halves(kind, first.text):
        raise Gap("Decimal register halves do not identify the same value")
    return first.text


def integer_register_field(layout, kind):
    """Identify an exact eight-byte integer record with publicly assignable storage."""
    if not isinstance(kind, int) or layout.bits[kind] & 3 != 1:
        return None
    try:
        field = layout.payload(kind)
    except Gap:
        return None
    if field is None or field.kind not in ("long", "ulong"):
        return None
    _, flags = layout.descriptor(layout.fields[field.index]["typeIndex"])
    if flags & 0xb7 != 6:
        return None
    owner = layout.types[kind]
    start = owner["methodStart"]
    if any(m["name"] == ".ctor" and not m["parameterCount"] for m in layout.methods[start:start + owner["methodCount"]]):
        return None
    return field


def packed_color32(layout, kind):
    """Prove the four public byte lanes of Unity's explicit integer union."""
    if (not isinstance(kind, int) or layout.bits[kind] & 3 != 1
            or getattr(layout, "names", {}).get(kind) != ("UnityEngine", "Color32")
            or layout.assembly[kind] != "UnityEngine.CoreModule"):
        return False
    declaration = layout.types[kind]
    if declaration["flags"] & 0x18 != 0x10 or declaration["fieldCount"] != 5:
        return False
    elf = layout.elf
    size = elf.pointer(layout.size_ptrs + kind * 8)
    offsets = elf.pointer(layout.offset_ptrs + kind * 8)
    if not size or not offsets or struct.unpack_from("<I", elf.data, elf.offset(size, 4))[0] != 20:
        return False
    names = ("rgba", "r", "g", "b", "a")
    for i, name in enumerate(names):
        field = layout.fields[declaration["fieldStart"] + i]
        _, flags = layout.descriptor(field["typeIndex"])
        offset = struct.unpack_from("<i", elf.data, elf.offset(offsets + i * 4, 4))[0]
        if (field["name"] != name or flags & 0x17 != (6 if i else 1)
                or layout.kind(field["typeIndex"]) != ("byte" if i else "int")
                or offset != 16 + max(0, i - 1)):
            return False
    return True


def native_width(layout, kind):
    if isinstance(kind, int) and layout.bits[kind] & 2:
        kind = layout.scalar(kind)
    if packed_color32(layout, kind):
        return 32
    if framework_tick_value(layout,kind) or integer_register_field(layout, kind):
        return 64
    if framework_decimal(layout, kind):
        return 128
    if layout.is_ref(kind) or task_awaiter(layout, kind):
        return 64
    if kind not in WIDTH:
        raise Gap("unbound non-scalar argument layout")
    return max(32, WIDTH[kind]*8)


def as_value(layout, operand, kind):
    if isinstance(kind,RefClass):
        if operand.kind=="managedAddress" and operand.data==kind.definition: return kind.direction+" "+operand.text
        if operand.kind=="fieldAddress" and operand.data[1]==kind.definition: return kind.direction+" "+operand.text+"."+operand.data[2]
        raise Gap("managed ref class requires addressable storage of the exact registered type")
    if operand.kind=="fieldAddress" and isinstance(kind,str) and kind.startswith(("ref ","out ")):
        _,field_kind,member=operand.data
        return as_value(layout,Operand("managedAddress",operand.text+"."+member,field_kind),kind)
    if isinstance(kind,str) and kind.startswith(("ref ","out ")) and operand.kind=="managedAddress" and operand.data==kind.split()[1]:
        return kind.split()[0]+" "+operand.text
    if (kind in ("ref byte", "out byte") and operand.kind == "primitiveElement"
            and operand.data in (("byte", 0), ("byte", 32))):
        index = f"{operand.text}.Item2"
        if operand.data[1]:
            index = f"unchecked({index} - {operand.data[1]})"
        return f"{kind.split()[0]} {operand.text}.Item1[{index}]"
    if operand.kind == "bits":
        n = operand.data
        if kind=="float" and operand.width==32:
            return f"global::System.BitConverter.Int32BitsToSingle(unchecked((int)0x{n & 0xffffffff:08x}u))"
        if kind=="double" and operand.width==64:
            return f"global::System.BitConverter.Int64BitsToDouble(unchecked((long)0x{n & 0xffffffffffffffff:016x}UL))"
        if layout.is_ref(kind) and n == 0:
            return "null"
        if n == 0 and operand.width == 64 and task_awaiter(layout, kind):
            return f"default({qualified(layout, kind)})"
        if isinstance(kind, int) and layout.bits[kind] & 2:
            base = as_value(layout, operand, layout.scalar(kind))
            return f"({qualified(layout, kind)})({base})"
        if kind == "bool" and n in (0, 1):
            return "true" if n else "false"
        if kind in ("int","uint","long","ulong","sbyte","byte","short","ushort","char"):
            width = WIDTH[kind]*8
            value = n & ((1 << width)-1)
            if kind in ("int","long","sbyte","short") and value >= 1 << (width-1):
                value -= 1 << width
            suffix = {"uint":"u", "long":"L", "ulong":"UL"}.get(kind, "")
            return f"({kind}){value}" if kind == "char" else f"{value}{suffix}"
    if operand.text and accepts(layout, operand.kind, kind):
        return operand.text
    if operand.width == 32 and operand.kind in ("bits", "int", "uint") and packed_color32(layout, kind):
        if operand.kind == "bits":
            channels = [str((operand.data >> shift) & 0xff) for shift in (0, 8, 16, 24)]
        else:
            bits = as_value(layout, operand, "uint")
            channels = [f"unchecked((byte)(({bits}) >> {shift}))" for shift in (0, 8, 16, 24)]
        assignments = ", ".join(f"{name} = {channel}" for name, channel in zip("rgba", channels))
        return f"new {qualified(layout, kind)} {{ {assignments} }}"
    if operand.width == 64 and operand.kind in ("bits", "long", "ulong") and (field := integer_register_field(layout, kind)):
        member = storage_name(layout.fields[field.index]["name"])
        return f"new {qualified(layout, kind)} {{ {member} = {as_value(layout, operand, field.kind)} }}"
    if operand.kind=="bool" and operand.width==32 and kind in ("byte","int","uint"):
        suffix="u" if kind=="uint" else ""
        word=f"({operand.text} ? 1{suffix} : 0{suffix})"
        return "(byte)"+word if kind=="byte" else word
    if operand.kind in ("byte","ushort","char") and operand.width == 32 and kind in ("int","uint"):
        return f"({kind})({operand.text})"
    if kind=="char" and operand.width==32 and operand.kind in ("int","uint","short","ushort"):
        return f"unchecked((char)({operand.text}))"
    if kind=="bool" and operand.kind in ("uint","ulong") and operand.data==("singleBit",):
        return f"({operand.text} != 0)"
    if (operand.kind,kind) in (("uint","int"),("int","uint"),("ulong","long"),("long","ulong")):
        return f"unchecked(({kind})({operand.text}))"
    if kind in ("byte","sbyte","short","ushort") and operand.width==32:
        scalar=layout.scalar(operand.kind) if isinstance(operand.kind,int) and layout.bits[operand.kind]&2 else operand.kind
        if scalar in ("byte","sbyte","short","ushort","int","uint"):
            return f"unchecked(({kind})({operand.text}))"
    if (isinstance(operand.kind,int) and layout.bits[operand.kind]&2 and kind in ("int","uint")
            and layout.scalar(operand.kind) in ("int","uint") and operand.width==32):
        return f"unchecked(({kind})({operand.text}))"
    if isinstance(kind,int) and layout.bits[kind]&2 and operand.kind in ("byte","ushort","int","uint") and layout.scalar(kind) in ("int","uint"):
        return f"unchecked(({qualified(layout,kind)})({operand.text}))"
    if isinstance(kind,int) and layout.bits[kind]&2 and operand.kind=="bool" and layout.scalar(kind) in ("int","uint"):
        return f"({qualified(layout,kind)})({operand.text} ? 1 : 0)"
    raise Gap("register value incompatible with managed type " + str(kind))


def reference_argument(flow, address, signature):
    if isinstance(signature,OutStruct):
        from .player_aggregates import out_vector_members, record_members
        if signature.size>16:
            if signature.size%16: raise Gap("unproven out record copy extent")
            fields=record_members(flow.layout,signature.definition,signature.size)
            flow.fields.update(field.index for _,field,_,_ in fields)
        if address.kind=="managedAddress" and address.data==signature: return "out "+address.text
        if address.kind=="fieldAddress" and address.data[1]==signature.definition:
            return "out "+address.text+"."+address.data[2]
        if address.kind=="managedAddress" and address.data==signature.definition: return "out "+address.text
        if (address.kind!="stack" or not (hasattr(flow,"blocks") or getattr(flow, "indirect_result", None)) or
                not flow.frame.sp<=address.data<=-signature.size):
            raise Gap("unproven aggregate out argument storage")
        variable,out=out_local(flow,signature.definition)
        if signature.size>16:
            for offset in range(0,signature.size,16):
                flow.frame.store(address.data+offset,16,Operand("recordPart",variable,(signature.definition,offset),128))
        elif members:=out_vector_members(flow.layout,signature.definition,signature.size):
            for i,name in enumerate(members):
                flow.frame.store(address.data+4*i,4,Operand("float",variable+"."+name,width=32))
        else: flow.frame.store(address.data,signature.size,Operand("structValue",variable,signature.definition,8*signature.size))
        return out
    direction,kind=(signature.direction,signature.definition) if isinstance(signature,RefClass) else signature.split()
    if address.kind=="static":
        field,label=flow.get_field(address,0)
        if field.kind!=kind or flow.layout.fields[field.index]["name"].endswith(">k__BackingField"):
            raise Gap("static by-reference argument has no matching addressable field")
        flow.fields.add(field.index)
        address=Operand("managedAddress",label,data=kind)
    if address.kind=="stack":
        size=8 if flow.layout.is_ref(kind) else WIDTH[kind]
        if direction=="out":
            variable,out=out_local(flow,kind)
            value=Operand(kind,variable,width=native_width(flow.layout,kind))
            flow.frame.store(address.data,size,value)
            return out
        else:
            saved=flow.frame.load(address.data,size)
            if saved is None: raise Gap("uninitialized by-reference stack local")
            value=flow.local(kind,as_value(flow.layout,saved,kind))
        flow.frame.store(address.data,size,value)
        address=Operand("managedAddress",value.text,data=kind)
    return as_value(flow.layout,address,signature)


def out_local(flow,kind):
    flow.counter+=1
    name=f"nativeValue{flow.counter}"
    declared=f"{qualified(flow.layout,kind)} {name}"
    if hasattr(flow,"blocks"):
        flow.blocks.declarations.append(declared+";")
        return name,"out "+name
    return name,"out "+declared


def invoke_delegate(flow, code):
    kind,mid=code.data
    method=flow.layout.methods[mid]
    def resolve(index):
        return flow.registration.generic_type(index,kind) if isinstance(kind,ClosedReference) else flow.registration.kind(index)
    if flow.read("x0") != Operand("delegateReceiver", code.text, code.data):
        raise Gap("unproven managed delegate receiver")
    if any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh):
        raise Gap("unresolved managed delegate exception landing pad")
    gp,fp,args=1,0,[]
    for arg,_ in flow.layout.parameters(method,resolve):
        if arg in ("float","double"):
            if fp>=8: raise Gap("stack-based delegate argument")
            register=("s" if arg=="float" else "d")+str(fp)
            fp+=1
        else:
            if gp>=7: raise Gap("stack-based delegate context")
            register=("w" if native_width(flow.layout,arg)==32 else "x")+str(gp)
            gp+=1
        args.append(as_value(flow.layout,flow.read(register),arg))
    if flow.read("x"+str(gp))!=Operand("delegateInfo",code.text,code.data):
        raise Gap("managed delegate MethodInfo differs from the call target")
    result=resolve(method["returnTypeIndex"])
    expr=f"{code.text}.Invoke({', '.join(args)})"
    flow.calls.append(dict(pc=flow.pc,delegateInvoke=mid,declaringType=qualified(flow.layout,kind)))
    flow.clobber()
    if result=="void": flow.lines.append(expr+";")
    else: flow.regs["v0" if result in ("float","double") else "g0"]=flow.local(result,expr)


def hfa(flow, kind, first):
    layout = flow.layout
    fields = sorted(layout.field_map(kind).items())
    if not 1 <= len(fields) <= 4 or first + len(fields) > 8:
        raise Gap("unsupported AAPCS64 aggregate")
    if any(field and layout.descriptor(layout.fields[field.index]["typeIndex"])[1]&7!=6 for _,field in fields):
        from .player_aggregates import positional_constructor
        t=layout.types[kind]
        if any(positional_constructor(layout,m) for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]):
            args=[as_value(layout,flow.read("s"+str(first+i)),"float") for i in range(len(fields))]
            return f"new {qualified(layout,kind)}({', '.join(args)})",len(fields)
    names = []
    for i, (offset, field) in enumerate(fields):
        if (not field or field.kind != "float" or offset != 4*i
                or layout.descriptor(layout.fields[field.index]["typeIndex"])[1] & 7 != 6):
            raise Gap("unproven public homogeneous float aggregate")
        names.append(cs_name(layout.fields[field.index]["name"]) + " = " + as_value(layout, flow.read("s"+str(first+i)), "float"))
    ptr = layout.elf.pointer(layout.size_ptrs + kind*8)
    if not ptr or struct.unpack_from("<I", layout.elf.data, layout.elf.offset(ptr,4))[0] != 16 + len(fields)*4:
        raise Gap("padded homogeneous float aggregate")
    return "new " + qualified(layout,kind) + " { " + ", ".join(names) + " }", len(fields)


def inherited_engine_call(flow,code,receiver):
    """Bind a public Unity virtual call when every original receiver inherits its implementation."""
    layout=flow.layout
    reg=flow.registration
    method=layout.methods[code.data]
    owner=method["declaringType"]
    tid=receiver.kind
    if (not isinstance(tid,int) or not receiver.text or code.text!=receiver.text
            or not layout.assembly[owner].startswith("UnityEngine.") or method["flags"]&0x457!=0x46
            or method["genericContainerIndex"]>=0 or layout.types[tid]["genericContainerIndex"]>=0
            or not accepts(layout,tid,owner) or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)
            or not reg.single_engine_target(tid,code.data)):
        return False
    result=reg.kind(method["returnTypeIndex"])
    aggregate=isinstance(result,int) and layout.bits[result]&3==1 and layout.assembly[result].startswith("UnityEngine.")
    if result!="void" and not (aggregate or layout.is_ref(result) or result in WIDTH):
        return False
    gp,fp=1,0
    args=[]
    for kind,_ in layout.parameters(method,reg.kind):
        if kind in ("float","double"):
            if fp>=8: return False
            args.append(as_value(layout,flow.read(("s" if kind=="float" else "d")+str(fp)),kind))
            fp+=1
        elif isinstance(kind,int) and layout.bits[kind]&3==1:
            value,count=hfa(flow,kind,fp)
            if fp+count>8: return False
            args.append(value)
            fp+=count
        elif layout.is_ref(kind) or kind in WIDTH:
            if gp>=7: return False
            args.append(as_value(layout,flow.read(("w" if native_width(layout,kind)==32 else "x")+str(gp)),kind))
            gp+=1
        else:
            return False
    if flow.read("x"+str(gp))!=Operand("virtualInfo",code.text,data=code.data):
        raise Gap("unmatched inherited Unity virtual MethodInfo")
    if method["flags"]&0x800:
        prop=reg.declared_property(method)
        if not prop: return False
        expression=receiver.text+"."+cs_name(prop.name)
        if prop.setter==code.data: expression+=" = "+args[0]
    else:
        expression=f"{receiver.text}.{cs_name(method['name'])}({', '.join(args)})"
    if result=="void":
        flow.lines.append(expression+";")
        value=None
    elif aggregate:
        from .player_aggregates import float_return
        value=float_return(flow,result,expression)
    else:
        value=flow.local(result,expression)
    flow.calls.append(dict(pc=flow.pc,virtualMethod=code.data,slot=method["slot"],inheritedEngineReceiver=tid))
    flow.clobber()
    if aggregate:
        flow.regs.update({"v"+str(i):operand for i,operand in enumerate(value)})
    elif value is not None:
        flow.regs["v0" if result in ("float","double") else "g0"]=value
    return True


def direct_engine_base_call(flow, method, receiver):
    """Verify that C# base member lookup reaches the directly called engine member."""
    caller = flow.method
    owner = method["declaringType"]
    dispatch = method["flags"] & 0x2450
    if (receiver is None or receiver.text != "this" or receiver.kind != caller["declaringType"]
            or caller["flags"] & 16 or dispatch not in (0, 0x40) or method["genericContainerIndex"] >= 0):
        return False
    reg = flow.registration
    parent = reg.parent(receiver.kind)
    if not isinstance(parent, int) or parent == receiver.kind:
        return False
    if dispatch == 0x40:
        if not 0 <= method["slot"] < 65535:
            return False
        name = method["name"]
    else:
        if not method["flags"] & 0x800:
            return False
        prop = reg.declared_property(method)
        if prop is None or method["name"] not in ("get_" + prop.name, "set_" + prop.name):
            return False
        name = prop.name
    member_names = {name, "get_" + name, "set_" + name, "add_" + name, "remove_" + name}
    ancestor, seen = parent, {receiver.kind}
    while ancestor != owner:
        if not isinstance(ancestor, int) or ancestor in seen:
            return False
        seen.add(ancestor)
        declaration = flow.layout.types[ancestor]
        first_method = declaration["methodStart"]
        methods = flow.layout.methods[first_method:first_method + declaration["methodCount"]]
        first_field = declaration["fieldStart"]
        fields = flow.layout.fields[first_field:first_field + declaration["fieldCount"]]
        if any(candidate["name"] in member_names for candidate in methods) or any(field["name"] == name for field in fields):
            return False
        ancestor = reg.parent(ancestor)
    if not dispatch:
        return True
    try:
        return reg.virtual_method(parent, method["slot"]) == method
    except Gap:
        return False


def instantiate_context(flow,method,cls,arguments):
    """Locate MethodInfo for registered parented clones with optional position/rotation HFAs."""
    layout=flow.layout
    owner=method["declaringType"]
    if (layout.assembly[owner]!="UnityEngine.CoreModule" or layout.names[owner]!=("UnityEngine","Object") or
            method["name"]!="Instantiate" or method["flags"]&0x17!=0x16 or cls or len(arguments)!=1 or
            not isinstance(arguments[0],int) or not accepts(layout,arguments[0],owner) or
            result_type(layout,method,arguments,flow.registration)!=arguments[0]):
        return None
    kinds=[k for k,_ in layout.parameters(method,lambda idx:method_type(layout,method,arguments,idx,flow.registration))]
    if not kinds or kinds[0]!=arguments[0] or not all(isinstance(k,int) and layout.assembly[k]=="UnityEngine.CoreModule" for k in kinds[1:]):
        return None
    names=[layout.names[k] for k in kinds[1:]]
    if names in ([("UnityEngine","Transform")],[("UnityEngine","Vector3"),("UnityEngine","Quaternion"),("UnityEngine","Transform")]):
        return 2


def unity_component_query(registration, method, class_arguments, method_arguments):
    """Match registered Unity component lookups with scalar or caller-owned list results."""
    layout=registration.layout
    owner,name=method["declaringType"],method["name"]
    if (layout.assembly[owner]!="UnityEngine.CoreModule" or
            layout.names[owner] not in (("UnityEngine","GameObject"),("UnityEngine","Component")) or
            name not in ("GetComponentInParent","GetComponentsInChildren") or
            method["flags"]&0x17!=6 or class_arguments or len(method_arguments)!=1):
        return False
    element,=method_arguments
    if not isinstance(element,int) or not layout.is_ref(element):
        return False
    resolve=lambda index:method_type(layout,method,method_arguments,index,registration)
    try:
        parameters=tuple(kind for kind,_ in layout.parameters(method,resolve))
        result=resolve(method["returnTypeIndex"])
    except Gap:
        return False
    if name=="GetComponentInParent":
        return parameters==("bool",) and result==element
    if parameters==("bool",):
        return result==ReferenceVector(element)
    if len(parameters)!=2 or parameters[0]!="bool" or result!="void":
        return False
    destination=parameters[1]
    return (isinstance(destination,ClosedReference) and destination.arguments==(element,) and
            layout.assembly[destination.definition]=="mscorlib" and
            layout.names[destination.definition]==("System.Collections.Generic","List`1"))


def guid_string_wrapper(flow):
    """Prove the complete AAPCS64 spill of a Guid result into its instance formatter."""
    layout,method=flow.layout,flow.method
    if (flow.eh or flow.spec is not None or flow.end-flow.low!=44 or not method["flags"]&16 or
            method["parameterCount"] or method["genericContainerIndex"]>=0):
        return False
    ops=tuple(flow.ins.get(flow.low+4*i) for i in range(11))
    if (ops[:3]!=(("sub","sp, sp, #0x20"),("str","x30, [sp, #0x10]"),("mov","x0, xzr")) or
            ops[4:7]!=(("stp","x0, x1, [sp]"),("mov","x0, sp"),("mov","x1, xzr")) or
            ops[8:]!=(("ldr","x30, [sp, #0x10]"),("add","sp, sp, #0x20"),("ret","")) or
            not all(ops[i] and ops[i][0]=="bl" for i in (3,7))):
        return False
    create_address,format_address=(immediate(ops[i][1]) for i in (3,7))
    create,formatter=(flow.targets.get(address) for address in (create_address,format_address))
    if not create or not formatter:
        return False
    owner=create["declaringType"]
    if (owner!=formatter["declaringType"] or layout.assembly[owner]!="mscorlib" or
            layout.names[owner]!=("System","Guid") or layout.bits[owner]&3!=1 or
            (create["name"],formatter["name"])!=("NewGuid","ToString") or
            create["flags"]&0x17!=0x16 or formatter["flags"]&0x17!=6 or
            any(target["parameterCount"] or target["genericContainerIndex"]>=0 for target in (create,formatter)) or
            layout.kind(create["returnTypeIndex"])!=owner or layout.kind(formatter["returnTypeIndex"])!="string" or
            layout.kind(method["returnTypeIndex"])!="string"):
        return False
    flow.lines.append("return global::System.Guid.NewGuid().ToString();")
    flow.calls.extend((dict(pc=flow.low+12,method=create["index"],target=create_address),
                       dict(pc=flow.low+28,method=formatter["index"],target=format_address)))
    return True


class _CallLocals:
    """Names the steps of one call() share (the former locals of the call)."""
    __slots__ = (
        'base_ctor', 'core', 'engine', 'generics', 'layout', 'm', 'mid', 'name', 'owner', 'spec', 'value',
        'variable',
    )

def call(flow, target):
    cs = _CallLocals()
    cs.layout = flow.layout
    handled = _special_target_call(cs, flow, target)
    if handled is not None:
        return handled.value
    handled = _framework_value_call(cs, flow, target)
    if handled is not None:
        return handled.value
    handled = _ordinary_call(cs, flow, target)
    if handled is not None:
        return handled.value


def _special_target_call(cs, flow, target):
    """Constructor prologue, input, builder and string helpers, array initializers, and calls whose target is
    not a bound method."""
    from .player_async import supported_generic as async_generic, awaiter_call, direct_builder_call, generic_builder_call
    layout = cs.layout
    if flow.method["name"] == ".ctor":
        from .player_constructors import base_call
        if base_call(flow,target):
            return Return(None)
    cs.m = flow.targets.get(target)
    if cs.m and layout.assembly[cs.m["declaringType"]] == "UnityEngine.InputLegacyModule":
        from .player_input import touch_call
        if touch_call(flow, cs.m, target):
            return Return(None)
    if cs.m and direct_builder_call(flow, target, cs.m):
        return Return(None)
    if cs.m and (receiver:=flow.regs.get("g0")) and receiver.kind=="stack" and cs.m["name"].startswith("get_"):
        from .player_aggregates import stack_float_getter
        if stack_float_getter(flow,cs.m,target): return Return(None)
    if (cs.m and layout.names[cs.m["declaringType"]]==("System","String") and layout.assembly[cs.m["declaringType"]]=="mscorlib"
            and cs.m["name"]=="CreateString" and not cs.m["flags"]&16 and flow.read("x0")==number(0,64)
            and layout.kind(cs.m["returnTypeIndex"])=="string"):
        from .player_enumerators import operations
        kinds=tuple(k for k,_ in layout.parameters(cs.m,flow.registration.kind))
        moves={("char[]",):[("mov","x0, x1")],("char","int"):[("mov","w0, w1"),("mov","w1, w2")]}
        ops=operations(flow,target)
        ctor=(flow.targets.get(int(ops[-1][1][1:],0)) if kinds in moves and ops[:-1]==moves[kinds] and ops[-1][0]=="b" else None)
        if (not ctor or ctor["name"]!="Ctor" or ctor["declaringType"]!=cs.m["declaringType"] or not ctor["flags"]&16 or
                flow.read("x"+str(1+len(kinds)))!=number(0,64) or layout.kind(ctor["returnTypeIndex"])!="string"
                or tuple(k for k,_ in layout.parameters(ctor,flow.registration.kind))!=kinds):
            raise Gap("unproven managed string-constructor forwarding body")
        args=[as_value(layout,flow.read(("x" if layout.is_ref(k) else "w")+str(i)),k) for i,k in enumerate(kinds,1)]
        cs.value=flow.local("string",f"new string({', '.join(args)})")
        flow.calls.append(dict(pc=flow.pc,method=cs.m["index"],target=target,forwardedConstructor=ctor["index"]))
        flow.clobber()
        flow.regs["g0"]=cs.value
        return Return(None)
    if (cs.m and cs.m["name"]=="InitializeArray" and layout.assembly[cs.m["declaringType"]]=="mscorlib"
            and layout.names[cs.m["declaringType"]]==("System.Runtime.CompilerServices","RuntimeHelpers")):
        from grea.recovery.code.il2cpp_arrays import array_items, PRIMITIVE_WIDTHS
        array=flow.read("x0")
        handle=flow.read("x1")
        element=array.kind.split("[",1)[0] if array.kind in VECTOR_TYPES or array.kind in MATRIX_TYPES else None
        params=[k for k,_ in layout.parameters(cs.m,flow.registration.kind)]
        if (cs.m["flags"]&0x17!=0x16 or cs.m["genericContainerIndex"]>=0 or layout.kind(cs.m["returnTypeIndex"])!="void"
                or len(params)!=2 or any(not isinstance(k,int) or layout.assembly[k]!="mscorlib" for k in params)
                or [layout.names[k] for k in params]!=[("System","Array"),("System","RuntimeFieldHandle")]
                or element not in PRIMITIVE_WIDTHS
                or array.text not in flow.arrays or handle.kind!="fieldBlob" or flow.read("x2")!=number(0,64)):
            raise Gap("unproven managed static array initializer")
        address,_,index=handle.data
        blob=flow.registration.static_array_blob(address,index)
        count=flow.arrays[array.text]
        try:
            items=array_items(element,count,blob)
        except ValueError as ex:
            raise Gap(str(ex)) from ex
        source=f"new {element}[] {{ {', '.join(items)} }}"
        if array.kind in MATRIX_TYPES:
            flow.lines.append(f"global::System.Buffer.BlockCopy({source}, 0, {array.text}, 0, {blob['bytes']});")
        else:
            flow.lines.append(f"global::System.Array.Copy({source}, {array.text}, {count});")
        flow.calls.append(dict(pc=flow.pc,method=cs.m["index"],target=target,metadataFieldIndex=blob["metadataFieldIndex"],
                               fieldRefIndex=index,element=element,count=count,payloadSha256=blob["sha256"]))
        flow.clobber()
        return Return(None)
    if cs.m and cs.m["name"]==".ctor":
        from .player_constructors import delegate_call, inline_object_constructor
        from .player_aggregates import stack_constructor
        if delegate_call(flow,cs.m,target) or stack_constructor(flow,cs.m,target) or inline_object_constructor(flow,cs.m,target): return Return(None)
    cs.generics = ()
    cs.spec = None
    if not cs.m:
        klass = flow.regs.get("g0")
        if (klass and klass.kind == "class" and isinstance(klass.data, int)
                and flow.registration.thread_static_accessor(target)):
            cs.owner = klass.data
            flow.include_reference(cs.owner)
            if (not flow.registration.thread_static_fields(cs.owner) or flow.has_static_ctor(cs.owner) is not None
                    or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
                raise Gap("unproven registered thread-static storage access")
            flow.clobber()
            flow.regs["g0"] = Operand("threadStatic", data=cs.owner)
            flow.calls.append(dict(pc=flow.pc, target=target, threadStaticType=cs.owner,
                                   bodySha256=sha(exact_body(layout, target))))
            return Return(None)
        if target not in layout.elf.extents:
            from .player_aggregates import clear_field_span
            from .player_input import copy_touch
            if copy_touch(flow, target) or clear_field_span(flow,target): return Return(None)
        from .player_constructors import shared_delegate_constructor
        if shared_delegate_constructor(flow,target): return Return(None)
        matches = []
        for i in range(8):
            operand = flow.regs.get("g"+str(i))
            if operand is None or operand.kind != "spec":
                continue
            try:
                candidate, cls, args = flow.registration.generic_call(operand.data, target)
            except Gap:
                continue
            expected=candidate["parameterCount"]+int(not candidate["flags"]&16)
            owner_id=candidate["declaringType"]
            unity_event=(layout.assembly[owner_id]=="UnityEngine.CoreModule" and layout.names[owner_id]==("UnityEngine.Events","UnityEvent`1")
                and candidate["name"] in ("AddListener","RemoveListener") and candidate["flags"]&0x57==6
                and candidate["parameterCount"]==1 and len(cls)==1 and not args)
            engine_asset=(layout.assembly[owner_id]=="UnityEngine.AssetBundleModule" and layout.names[owner_id]==("UnityEngine","AssetBundle")
                and candidate["name"]=="LoadAsset" and candidate["flags"]&0x17==6 and len(args)==1 and not cls
                and isinstance(args[0],int) and layout.is_ref(args[0])
                and [k for k,_ in layout.parameters(candidate)]==["string"] and result_type(layout,candidate,args)==args[0])
            components=unity_component_query(flow.registration,candidate,cls,args)
            java_object=(layout.assembly[owner_id]=="UnityEngine.AndroidJNIModule" and layout.names[owner_id]==("UnityEngine","AndroidJavaObject")
                and not cls and (args==(owner_id,) and candidate["name"] in ("GetStatic","CallStatic") or
                                 args==("string[]",) and candidate["name"]=="GetStatic" or
                                 args==("bool",) and candidate["name"] in ("Call","CallStatic"))
                and candidate["flags"]&0x17==6 and result_type(layout,candidate,args,flow.registration)==args[0]
                and [k for k,_ in layout.parameters(candidate,flow.registration.kind)]==
                    (["string"] if candidate["name"]=="GetStatic" else ["string","object[]"]))
            if (cls and not args and layout.assembly[owner_id]=="mscorlib" and layout.names[owner_id]==("System.Collections.Generic","Dictionary`2")
                    and candidate["name"]=="set_Item" and len(cls)==2 and cls[1] in ("float","double") and candidate["flags"]&0x17==6):
                expected=2
            if (len(cls)==1 and not args and layout.assembly[owner_id]=="mscorlib" and layout.names[owner_id]==("System.Collections.Generic","List`1")
                    and candidate["name"] in ("Add","set_Item") and candidate["flags"]&0x17==6):
                from .player_collections import float_pair
                if float_pair(layout,cls[0]): expected-=1
            instantiate=instantiate_context(flow,candidate,cls,args)
            if instantiate is not None: expected=instantiate
            collection_ctor=(cls and not args and (layout.assembly[owner_id],*layout.names[owner_id]) in (
                           ("mscorlib","System.Collections.Generic","List`1"),("mscorlib","System.Collections.Generic","Dictionary`2"),
                           ("mscorlib","System.Collections.Generic","Queue`1"),
                           ("mscorlib","System.Collections.Generic","Stack`1"),
                           ("System.Core","System.Collections.Generic","HashSet`1"))
                       and candidate["name"]==".ctor" and candidate["parameterCount"]==1)
            if i==expected and (not candidate["parameterCount"] or cls and candidate["name"] in ("set_Item","TryGetValue","Add","AddRange","Remove","RemoveAt","RemoveAll","Contains","ContainsKey","get_Item","set_Capacity","Sort","IndexOf") or engine_asset or components or unity_event or java_object or instantiate or collection_ctor or async_generic(layout, candidate, cls, args) or operand.data in flow.shared):
                matches.append((candidate,cls,args,operand.data))
        if len(matches) != 1:
            raise Gap(f"unresolved native call {target:#x}")
        cs.m, owner_arguments, cs.generics, cs.spec = matches[0]
        if async_generic(layout, cs.m, owner_arguments, cs.generics):
            generic_builder_call(flow, target, cs.m, cs.generics, cs.spec)
            return Return(None)
        if owner_arguments and not cs.generics and awaiter_call(flow, target, cs.m, ClosedReference(cs.m["declaringType"], owner_arguments), cs.spec):
            return Return(None)
        if cs.spec in flow.shared and (flow.shared[cs.spec].get("methodArguments") or flow.shared[cs.spec].get("classArguments")):
            from .player_specializations import invoke
            invoke(flow,cs.spec)
            return Return(None)
        if owner_arguments and cs.spec in flow.shared:
            selected = flow.shared[cs.spec]
            if selected["rva"] != target or selected["method"] != cs.m["index"] or not cs.m["flags"] & 16 or cs.m["parameterCount"]:
                raise Gap("closed method registration differs from selected specialization")
            if any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh):
                raise Gap("closed method call has an unresolved exception landing pad")
            cs.owner = flow.registration.method_class(cs.spec)
            result = flow.registration.generic_type(cs.m["returnTypeIndex"],cs.owner)
            cs.value = flow.local(result,qualified(layout,cs.owner)+"."+selected["emittedName"]+"()")
            flow.calls.append(dict(pc=flow.pc,method=cs.m["index"],methodSpec=cs.spec,target=target))
            flow.clobber()
            flow.regs["g0"] = cs.value
            return Return(None)
        if owner_arguments:
            closed = ClosedReference(cs.m["declaringType"], owner_arguments)
            if (layout.assembly[closed.definition]=="UnityEngine.CoreModule" and layout.names[closed.definition]==("UnityEngine.Events","UnityEvent`1")
                    and cs.m["name"] in ("AddListener","RemoveListener") and cs.m["flags"]&0x57==6 and not cs.generics):
                registered=lambda index:flow.registration.generic_type(index,closed)
                params=[k for k,_ in layout.parameters(cs.m,registered)]
                args=flow.read("x1")
                if (registered(cs.m["returnTypeIndex"])!="void" or len(params)!=1 or not isinstance(params[0],ClosedReference)
                        or params[0].arguments!=closed.arguments or layout.names[params[0].definition]!=("UnityEngine.Events","UnityAction`1")
                        or layout.assembly[params[0].definition]!="UnityEngine.CoreModule" or args.kind!=params[0]
                        or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
                    raise Gap("unproven registered Unity event listener signature")
                receiver=flow.read("x0")
                if receiver.kind!=closed and not (isinstance(receiver.kind,int) and flow.registration.parent(receiver.kind)==closed):
                    raise Gap("unproven closed Unity event receiver")
                flow.lines.append(f"{receiver.text}.{cs.m['name']}({args.text});")
                flow.calls.append(dict(pc=flow.pc,method=cs.m["index"],methodSpec=cs.spec,target=target))
                flow.clobber()
                return Return(None)
            from .player_enumerators import call as enumerator_call
            if enumerator_call(flow,target,cs.m,closed,cs.spec):
                return Return(None)
            from .player_constructors import collection_call
            if collection_call(flow,target,cs.m,closed,cs.spec):
                return Return(None)
            from .player_collections import framework_member
            if framework_member(flow,target,cs.m,closed,cs.spec):
                return Return(None)
            from .player_aggregates import indirect_argument,indirect_size
            if (layout.assembly[closed.definition]=="mscorlib" and layout.names[closed.definition]==("System.Collections.Generic","Dictionary`2")
                    and cs.m["name"]=="set_Item" and cs.m["flags"]&0x17==6 and len(owner_arguments)==2 and not cs.generics
                    and cs.m["parameterCount"]==2 and layout.kind(cs.m["returnTypeIndex"])=="void"
                    and not any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
                from .player_specializations import register_scalar

                kinds = [k for k, _ in layout.parameters(cs.m, lambda i: flow.registration.generic_type(i, closed))]
                if tuple(kinds) != owner_arguments or not all(
                        layout.is_ref(kind) or register_scalar(layout, kind) in ("bool", "int", "uint", "long", "ulong")
                        or i == 2 and (kind in ("float", "double") or indirect_size(flow, kind))
                        for i, kind in enumerate(kinds, 1)):
                    raise Gap("unproven dictionary indexer ABI")
                obj = as_value(layout, flow.read("x0"), closed)
                args = []
                for i, kind in enumerate(kinds, 1):
                    if indirect_size(flow, kind):
                        args.append(indirect_argument(flow, kind, flow.read(f"x{i}")))
                    else:
                        register = {"float": "s0", "double": "d0"}.get(
                            kind, ("x" if native_width(layout, kind) == 64 else "w") + str(i))
                        args.append(as_value(layout, flow.read(register), kind))
                key, cs.value = args
                flow.lines.append(f"{obj}[{key}] = {cs.value};")
                flow.calls.append(dict(pc=flow.pc,method=cs.m["index"],methodSpec=cs.spec,target=target))
                flow.clobber()
                return Return(None)
            cs.owner = qualified(layout,closed)
            body = exact_body(layout, target)
            flow.untranslated.append(dict(pc=flow.pc, method=cs.m["index"], methodSpec=cs.spec, target=target,
                                          declaringType=cs.owner, name=cs.m["name"], bytes=len(body), bodySha256=sha(body)))
            raise Gap(f"closed generic body {cs.owner}.{cs.m['name']} (MethodSpec {cs.spec}, RVA {target:#x})")


def _framework_value_call(cs, flow, target):
    """Framework value calls: decimal operators, number formatting and parsing, regular expressions, network
    types, Type and Enum members."""
    layout, m = cs.layout, cs.m
    cs.owner, cs.mid, cs.name = m["declaringType"], m["index"], m["name"]
    if cs.name in ("op_Multiply", "op_Explicit") and framework_decimal(layout, cs.owner):
        result_kind = flow.registration.kind(m["returnTypeIndex"])
        parameter_kinds = tuple(kind for kind, _ in layout.parameters(m, flow.registration.kind))
        if cs.name == "op_Multiply" and parameter_kinds == (cs.owner, cs.owner) and result_kind == cs.owner:
            expression = f"({decimal_argument(flow, cs.owner, 0)} * {decimal_argument(flow, cs.owner, 2)})"
        elif cs.name == "op_Explicit" and parameter_kinds == (cs.owner,) and result_kind == "long":
            expression = f"((long){decimal_argument(flow, cs.owner, 0)})"
        else:
            raise Gap("unproven Decimal operator signature")
        if (m["flags"] & 0x17 != 0x16 or flow.read("x" + str(2 * len(parameter_kinds))) != number(0, 64)
                or any(lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
            raise Gap("unproven Decimal operator context")
        cs.value = flow.local(result_kind, expression)
        flow.calls.append(dict(pc=flow.pc, method=cs.mid, target=target))
        flow.clobber()
        if result_kind == cs.owner:
            flow.regs["g0"], flow.regs["g1"] = decimal_halves(cs.owner, cs.value.text)
        else:
            flow.regs["g0"] = cs.value
        return Return(None)
    numbers={("System","Boolean"):("bool",1),("System","Int32"):("int",4),("System","Single"):("float",4),("System","Double"):("double",8)}
    compare=(cs.name=="CompareTo" and layout.names[cs.owner] in (("System","Int32"),("System","Boolean")) and layout.assembly[cs.owner]=="mscorlib"
             and layout.kind(m["returnTypeIndex"])=="int" and tuple(k for k,_ in layout.parameters(m,flow.registration.kind))==(numbers[layout.names[cs.owner]][0],))
    if (layout.assembly[cs.owner]=="mscorlib" and layout.names[cs.owner] in numbers and m["flags"]&0x17==6
            and (compare or cs.name=="ToString" and (layout.names[cs.owner]!=("System","Boolean") or not m["parameterCount"]) and layout.kind(m["returnTypeIndex"])=="string"
                 and tuple(k for k,_ in layout.parameters(m,flow.registration.kind)) in ((),("string",)))
            and not any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        address=flow.read("x0")
        if flow.read("x"+str(1+m["parameterCount"]))!=number(0,64): raise Gap("unproven scalar method context")
        kind,size=numbers[layout.names[cs.owner]]
        if address.kind=="stack": operand=flow.frame.load(address.data,size)
        elif address.kind=="fieldAddress" and address.data[1]==kind or address.kind=="managedAddress" and address.data==kind:
            operand=flow.loaded(address,0,{"double":"d0","float":"s0"}.get(kind,"w0"),size)
        else: raise Gap("unproven scalar receiver")
        if operand is None: raise Gap("uninitialized numeric receiver")
        if kind=="int":
            from .player_blocks import word
            subject=word(flow,operand,32,True)
        else: subject=as_value(layout,operand,kind)
        if compare:
            argument=word(flow,flow.read("w1"),32,True) if kind=="int" else as_value(layout,flow.read("w1"),kind)
            cs.value=flow.local("int",f"({subject}).CompareTo({argument})")
        else:
            form=as_value(layout,flow.read("x1"),"string") if m["parameterCount"] else ""
            cs.value=flow.local("string",f"({subject}).ToString({form})")
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
        flow.clobber()
        flow.regs["g0"]=cs.value
        return Return(None)
    namespace, type_name = layout.names[cs.owner]
    if (layout.assembly[cs.owner]=="mscorlib" and namespace=="System" and type_name in PARSE_TYPES
            and cs.name=="TryParse" and m["flags"]&0x17==0x16 and m["parameterCount"]==2
            and layout.kind(m["returnTypeIndex"])=="bool" and not any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        params=[layout.descriptor(i)[1] for i,_ in layout.parameters(m,lambda i:i)]
        primitive,out_type=PARSE_TYPES[type_name]
        address=flow.read("x1")
        if params!=[14<<16,0x20000002|(out_type<<16)] or flow.read("x2")!=number(0,64):
            raise Gap("unproven numeric TryParse out parameter")
        text=as_value(layout,flow.read("x0"),"string")
        if address.kind=="stack": cs.variable,out=out_local(flow,primitive)
        else: out=as_value(layout,address,"out "+primitive)
        result=flow.local("bool",f"{primitive}.TryParse({text}, {out})")
        if address.kind=="stack": flow.frame.store(address.data,WIDTH[primitive],Operand(primitive,cs.variable,width=WIDTH[primitive]*8))
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
        flow.clobber()
        flow.regs["g0"]=result
        return Return(None)
    cs.engine = layout.assembly[cs.owner].startswith("UnityEngine.")
    cs.core = (layout.assembly[cs.owner]=="mscorlib" and m["flags"] & 7==6 and
            ((layout.names[cs.owner]==("System","String") and cs.name in ("Format","Concat","Contains","Equals","IndexOf","LastIndexOf","StartsWith","EndsWith","ToLower","Substring","Replace","Trim","IsNullOrEmpty","op_Inequality","op_Equality","ToCharArray"))
             or (layout.names[cs.owner]==("System","String") and cs.name=="get_Chars" and m["flags"]&0x17==6
                 and layout.kind(m["returnTypeIndex"])=="char" and [k for k,_ in layout.parameters(m)]==["int"]
                 and flow.read("x2")==number(0,64))
             or (layout.names[cs.owner]==("System","Buffer") and cs.name=="BlockCopy" and m["flags"]&0x17==0x16
                 and layout.kind(m["returnTypeIndex"])=="void" and flow.read("x5")==number(0,64)
                 and [qualified(layout,k) for k,_ in layout.parameters(m)]
                     ==["global::System.Array","int","global::System.Array","int","int"])
             or (layout.names[cs.owner]==("System","Array") and cs.name=="Copy" and m["flags"]&0x17==0x16
                 and layout.kind(m["returnTypeIndex"])=="void" and flow.read("x3")==number(0,64)
                 and [qualified(layout,k) for k,_ in layout.parameters(m)]
                     ==["global::System.Array","global::System.Array","int"])
             or (layout.names[cs.owner]==("System","Array") and cs.name=="CopyTo" and m["flags"]&0x17==6
                 and layout.kind(m["returnTypeIndex"])=="void" and flow.read("x3")==number(0,64)
                 and [k for k,_ in layout.parameters(m,flow.registration.kind)]==[cs.owner,"int"])
             or (layout.names[cs.owner]==("System","String") and cs.name=="Compare" and m["flags"]&16
                 and layout.kind(m["returnTypeIndex"])=="int" and [k for k,_ in layout.parameters(m)]==["string","string"]
                 and flow.read("x2")==number(0,64))
             or (layout.names[cs.owner]==("System.Text","Encoding") and cs.name=="get_UTF8")
             or (layout.names[cs.owner]==("System","Delegate") and cs.name in ("Combine","Remove") and m["flags"]&16
                 and layout.kind(m["returnTypeIndex"])==cs.owner and [k for k,_ in layout.parameters(m)]==[cs.owner,cs.owner]
                 and flow.read("x2")==number(0,64))
             or (layout.names[cs.owner]==("System.Reflection","Assembly") and cs.name=="Load" and m["flags"]&16
                 and layout.kind(m["returnTypeIndex"])==cs.owner and [k for k,_ in layout.parameters(m)]==["string"])
             or (layout.names[cs.owner] in (("System","Type"),("System.Reflection","FieldInfo")) and cs.name in ("op_Equality","op_Inequality")
                 and m["flags"]&16 and layout.kind(m["returnTypeIndex"])=="bool" and [k for k,_ in layout.parameters(m)]==[cs.owner,cs.owner])
             or (layout.names[cs.owner]==("System","Random") and cs.name==".ctor" and m["flags"]&0x17==6
                 and m["genericContainerIndex"]<0 and layout.kind(m["returnTypeIndex"])=="void"
                 and [k for k,_ in layout.parameters(m)] in ([],["int"]))
             or (layout.names[cs.owner]==("System.Text","StringBuilder") and cs.name in (".ctor","Append"))
             or (layout.names[cs.owner]==("System.IO","Directory") and cs.name in ("Exists","GetFileSystemEntries","CreateDirectory"))
             or (layout.names[cs.owner]==("System.IO","File") and cs.name in ("Exists","Delete") and m["flags"]&16 and
                 [k for k,_ in layout.parameters(m,flow.registration.kind)]==["string"])
             or (layout.names[cs.owner]==("System.IO","Path") and cs.name=="GetDirectoryName")
             or (layout.names[cs.owner]==("System.IO","FileStream") and cs.name==".ctor")
             or (layout.names[cs.owner]==("System.IO","StringReader") and cs.name==".ctor")
             or (layout.names[cs.owner] in (("System.IO","MemoryStream"),("System.IO","StreamReader")) and cs.name==".ctor")
             or (layout.names[cs.owner] in (("System.IO","TextReader"),("System.IO","Stream")) and cs.name=="Dispose" and not m["parameterCount"])
             or (layout.names[cs.owner]==("System","Array") and cs.name=="Clear")
             or (layout.names[cs.owner]==("System","GC") and cs.name=="Collect" and m["flags"]&0x17==0x16
                 and m["genericContainerIndex"]<0 and not m["parameterCount"]
                 and layout.kind(m["returnTypeIndex"])=="void" and flow.read("x0")==number(0,64))
             or (layout.names[cs.owner]==("System","Buffer") and cs.name=="BlockCopy" and m["flags"]&0x17==0x16
                 and layout.kind(m["returnTypeIndex"])=="void" and len(p:=[k for k,_ in layout.parameters(m)])==5
                 and isinstance(p[0],int) and layout.assembly[p[0]]=="mscorlib" and layout.names[p[0]]==("System","Array")
                 and p==[p[0],"int",p[0],"int","int"])
             or (layout.names[cs.owner]==("System","Char") and cs.name=="IsWhiteSpace")
             or (layout.names[cs.owner]==("System","String") and cs.name=="Split" and not m["flags"]&16 and
                 flow.registration.kind(m["returnTypeIndex"])=="string[]" and [k for k,_ in layout.parameters(m,flow.registration.kind)]==["char[]"])
             or (layout.names[cs.owner]==("System","Int32") and cs.name=="Parse" and m["flags"]&16 and
                 layout.kind(m["returnTypeIndex"])=="int" and [k for k,_ in layout.parameters(m)]==["string"])
             or (layout.names[cs.owner]==("System","BitConverter") and (cs.name in ("ToInt32","ToInt16","ToInt64") or
                 cs.name in ("ToSingle","ToDouble") and m["flags"]&16 and layout.kind(m["returnTypeIndex"])=={"ToSingle":"float","ToDouble":"double"}[cs.name]
                 and [k for k,_ in layout.parameters(m,flow.registration.kind)]==["byte[]","int"]))
             or (layout.names[cs.owner]==("System","Enum") and cs.name=="Parse")
             or (layout.names[cs.owner]==("System","Convert") and cs.name in ("ToChar","ToInt32","ToUInt32","ToInt64","ToSingle","ToDouble","ToString"))
             or (layout.names[cs.owner]==("System","Math") and cs.name in ("Min","Max") and m["flags"]&16
                 and (scalar:=layout.kind(m["returnTypeIndex"])) in ("int","uint","long","ulong","float","double")
                 and [k for k,_ in layout.parameters(m)]==[scalar,scalar]
                 and flow.read("x0" if scalar in ("float","double") else "x2")==number(0,64))
             or (layout.names[cs.owner]==("System.Globalization","CultureInfo") and cs.name==".ctor")
             or (cs.name in ("get_UtcNow","get_TickCount") and m["flags"]&0x17==0x16 and not m["parameterCount"]
                 and flow.read("x0")==number(0,64) and
                 ((layout.names[cs.owner]==("System","DateTime") and cs.name=="get_UtcNow" and layout.kind(m["returnTypeIndex"])==cs.owner)
                  or (layout.names[cs.owner]==("System","Environment") and cs.name=="get_TickCount" and layout.kind(m["returnTypeIndex"])=="int")))
             or (layout.names[cs.owner]==("System","DateTime") and cs.name=="op_Subtraction" and m["flags"]&16
                 and [k for k,_ in layout.parameters(m)]==[cs.owner,cs.owner] and flow.read("x2")==number(0,64)
                 and isinstance(span:=layout.kind(m["returnTypeIndex"]),int) and layout.assembly[span]=="mscorlib"
                 and layout.names[span]==("System","TimeSpan") and layout.scalar(span)=="long")
             or (layout.names[cs.owner]==("System","TimeSpan") and cs.name=="get_TotalSeconds" and m["flags"]&0x17==6
                 and not m["parameterCount"] and layout.kind(m["returnTypeIndex"])=="double" and flow.read("x1")==number(0,64))
             or (layout.names[cs.owner]==("System","DateTime") and (cs.name in ("get_Now","get_Ticks","ToString") or
                 cs.name=="ToLocalTime" and m["flags"]&0x17==6 and not m["parameterCount"] and m["genericContainerIndex"]<0 and
                 layout.kind(m["returnTypeIndex"])==cs.owner and flow.read("x1")==number(0,64)))))
    if (layout.assembly[cs.owner]=="System" and layout.names[cs.owner]==("System.Text.RegularExpressions","Regex") and
            cs.name==".ctor" and m["flags"]&0x1817==0x1806 and m["genericContainerIndex"]<0 and
            [k for k,_ in layout.parameters(m,flow.registration.kind)]==["string"] and layout.kind(m["returnTypeIndex"])=="void"):
        cs.core=True
    if (layout.assembly[cs.owner]=="System" and layout.names[cs.owner]==("System.Net","IPAddress")
            and cs.name in ("NetworkToHostOrder","HostToNetworkOrder")
            and m["flags"]&0x17==0x16 and [k for k,_ in layout.parameters(m)] in (["int"],["short"],["long"])):
        cs.core=True
    if (layout.assembly[cs.owner]=="System" and layout.names[cs.owner]==("System.Net","IPAddress") and cs.name=="get_AddressFamily"
            and m["flags"]&0x57==6 and not m["parameterCount"] and m["genericContainerIndex"]<0
            and isinstance(family:=layout.kind(m["returnTypeIndex"]),int) and layout.assembly[family]=="System"
            and layout.names[family]==("System.Net.Sockets","AddressFamily") and layout.bits[family]&2
            and layout.scalar(family)=="int" and flow.read("x1")==number(0,64)):
        cs.core=True
    if (layout.assembly[cs.owner] == "System" and layout.names[cs.owner] == ("System.Net", "Dns")
            and cs.name in ("GetHostAddresses", "GetHostAddressesAsync") and m["flags"] & 0x17 == 0x16
            and m["genericContainerIndex"] < 0 and [k for k, _ in layout.parameters(m)] == ["string"]
            and flow.read("x1") == number(0, 64)):
        addresses = flow.registration.kind(m["returnTypeIndex"])
        if cs.name == "GetHostAddressesAsync":
            addresses = addresses.arguments[0] if (isinstance(addresses, ClosedReference) and len(addresses.arguments) == 1
                         and async_framework_type(layout, addresses.definition, "System.Threading.Tasks", "Task`1")) else None
        if (isinstance(addresses, ReferenceVector) and layout.assembly[addresses.element] == "System"
                and layout.names[addresses.element] == ("System.Net", "IPAddress")):
            cs.core = True
    if (layout.assembly[cs.owner]=="System" and layout.names[cs.owner]==("System.Net.Sockets","Socket")
            and not m["parameterCount"] and
            (cs.name=="Close" and m["flags"]&0x17==6 and layout.kind(m["returnTypeIndex"])=="void" or
             cs.name=="get_OSSupportsIPv6" and m["flags"]&0x17==0x16 and layout.kind(m["returnTypeIndex"])=="bool")):
        cs.core=True
    if (layout.assembly[cs.owner] == "System" and layout.names[cs.owner] == ("System.Net.Sockets", "Socket")
            and cs.name == "Shutdown" and m["flags"] & 0x57 == 6 and m["genericContainerIndex"] < 0
            and m["parameterCount"] == 1 and layout.kind(m["returnTypeIndex"]) == "void"):
        mode, _ = next(layout.parameters(m))
        cs.core = (isinstance(mode, int) and layout.assembly[mode] == "System" and layout.bits[mode] & 2
                and layout.names[mode] == ("System.Net.Sockets", "SocketShutdown")
                and layout.scalar(mode) == "int" and flow.read("x2") == number(0, 64))
    if (layout.assembly[cs.owner]=="System" and layout.names[cs.owner]==("System.Net.Sockets","Socket")
            and cs.name==".ctor" and m["flags"]&0x1817==0x1806 and m["genericContainerIndex"]<0
            and layout.kind(m["returnTypeIndex"])=="void" and flow.read("x4")==number(0,64)):
        signature=tuple(k for k,_ in layout.parameters(m))
        cs.core=len(signature)==3 and all(
            isinstance(k,int) and layout.assembly[k]=="System" and layout.bits[k]&2 and layout.scalar(k)=="int"
            and layout.names[k]==("System.Net.Sockets",expected)
            for k,expected in zip(signature,("AddressFamily","SocketType","ProtocolType")))
    if (layout.assembly[cs.owner]=="System" and layout.names[cs.owner]==("System.Net.Sockets","Socket")
            and cs.name in ("BeginConnect","BeginReceive","BeginSend","EndConnect","EndReceive","EndSend")
            and m["flags"]&0x57==6 and m["genericContainerIndex"]<0):
        args=tuple(k for k,_ in layout.parameters(m,flow.registration.kind))
        result=layout.kind(m["returnTypeIndex"])
        if (cs.name=="BeginConnect" and len(args)==4 and args[1]=="int" and args[3]=="object"
                and isinstance(args[0],ReferenceVector) and isinstance(element:=args[0].element,int)
                and layout.assembly[element]=="System" and layout.names[element]==("System.Net","IPAddress")
                and isinstance(args[2],int) and layout.assembly[args[2]]=="mscorlib"
                and layout.names[args[2]]==("System","AsyncCallback")
                and isinstance(result,int) and layout.assembly[result]=="mscorlib"
                and layout.names[result]==("System","IAsyncResult") and flow.read("x5")==number(0,64)):
            cs.core=True
        if (cs.name in ("BeginReceive","BeginSend") and len(args)==6 and args[:3]==("byte[]","int","int")
                and isinstance(flags:=args[3],int) and layout.assembly[flags]=="System"
                and layout.names[flags]==("System.Net.Sockets","SocketFlags") and layout.bits[flags]&2
                and layout.scalar(flags)=="int" and isinstance(callback:=args[4],int)
                and layout.assembly[callback]=="mscorlib" and layout.names[callback]==("System","AsyncCallback")
                and args[5]=="object" and isinstance(result,int) and layout.assembly[result]=="mscorlib"
                and layout.names[result]==("System","IAsyncResult") and flow.read("x7")==number(0,64)):
            cs.core=True
        end_result={"EndConnect":"void","EndReceive":"int","EndSend":"int"}.get(cs.name)
        if (end_result is not None and len(args)==1 and result==end_result and isinstance(args[0],int)
                and layout.assembly[args[0]]=="mscorlib" and layout.names[args[0]]==("System","IAsyncResult")
                and flow.read("x2")==number(0,64)):
            cs.core=True
    cs.base_ctor = layout.names[cs.owner] == ("System","Object") and layout.assembly[cs.owner] == "mscorlib" and cs.name == ".ctor"
    if (cs.owner==flow.registration.object_type and cs.name=="GetType" and m["flags"]&0x17==6 and not m["parameterCount"]
            and layout.names.get(layout.kind(m["returnTypeIndex"]))==("System","Type") and flow.read("x1")==number(0,64)
            and not any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        obj=as_value(layout,flow.read("x0"),"object")
        result=flow.local(layout.kind(m["returnTypeIndex"]),f"((object){obj}).GetType()")
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
        flow.clobber()
        flow.regs["g0"]=result
        return Return(None)
    if (layout.assembly[cs.owner]=="mscorlib" and layout.names[cs.owner]==("System","Type") and cs.name=="op_Equality"
            and m["flags"]&0x17==0x16 and layout.kind(m["returnTypeIndex"])=="bool"
            and [k for k,_ in layout.parameters(m)]==[cs.owner,cs.owner] and flow.read("x2")==number(0,64)):
        a,b=flow.read("x0"),flow.read("x1")
        if all(v.kind==cs.owner and isinstance(v.data,tuple) and v.data[0]=="typeof" for v in (a,b)):
            flow.clobber()
            flow.regs["g0"]=number(int(a.data==b.data),32)
            flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
            return Return(None)
    if (cs.name=="ToString" and layout.assembly[cs.owner]=="mscorlib" and layout.names[cs.owner][0]=="System" and
            (scalar:={"UInt32":"uint","Int32":"int","UInt64":"ulong","Int64":"long"}.get(layout.names[cs.owner][1])) and
            layout.bits[cs.owner]&1 and m["flags"]&0x17==6 and not m["parameterCount"] and
            layout.kind(m["returnTypeIndex"])=="string"):
        context=flow.read("x1")
        proof={}
        if context!=number(0,64):
            if context.kind!="constrainedMethod" or context.data[0]!=scalar:
                raise Gap("unproven primitive ToString context")
            declaration=layout.methods[context.data[1]]
            if (declaration["declaringType"]!=flow.registration.object_type
                    or declaration["name"]!=cs.name or declaration["flags"]&0x57!=0x46
                    or declaration["parameterCount"] or declaration["slot"]!=m["slot"]
                    or layout.kind(declaration["returnTypeIndex"])!="string"
                    or flow.registration.virtual_method(cs.owner,declaration["slot"])!=m):
                raise Gap("unproven constrained primitive ToString override")
            proof["constrainedDeclaration"]=declaration["index"]
        address=flow.read("x0")
        width=WIDTH[scalar]
        if address.kind=="stack":
            source=flow.frame.load(address.data,width)
        elif (address.kind=="managedAddress" and address.data==scalar or
              address.kind=="fieldAddress" and address.data[1]==scalar):
            source=flow.loaded(address,0,"w0" if width==4 else "x0",width)
        else:
            raise Gap("unproven primitive ToString receiver")
        argument=as_value(layout,source,scalar)
        cs.value=flow.local("string",f"(({scalar})({argument})).ToString()")
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target,**proof))
        flow.clobber()
        flow.regs["g0"]=cs.value
        return Return(None)
    if (layout.assembly[cs.owner]=="mscorlib" and layout.names[cs.owner]==("System","Enum") and m["flags"]&0x17==6
            and (cs.name=="ToString" and not m["parameterCount"] and layout.kind(m["returnTypeIndex"])=="string"
                 or cs.name=="Equals" and layout.kind(m["returnTypeIndex"])=="bool"
                 and [k for k,_ in layout.parameters(m)]==["object"])):
        address=flow.read("x0")
        context="x2" if cs.name=="Equals" else "x1"
        if address.kind!="stack" or flow.read(context)!=number(0,64) or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh):
            raise Gap("unproven stack-boxed enum receiver")
        klass=flow.frame.load(address.data,8)
        if (klass is None or klass.kind!="class" or not isinstance(klass.data,int) or not layout.bits[klass.data]&2
                or flow.frame.load(address.data+8,8)!=number(-1,64)):
            raise Gap("unproven stack-boxed enum header")
        scalar=layout.scalar(klass.data)
        entry=flow.frame.load(address.data+16,WIDTH[scalar])
        if entry is None or entry.kind!=klass.data and not (entry.kind=="bits" and entry.width==WIDTH[scalar]*8):
            raise Gap("unproven stack-boxed enum payload")
        value_text=as_value(layout,entry,klass.data)
        if cs.name=="Equals":
            other=as_value(layout,flow.read("x1"),"object")
            cs.value=flow.local("bool",f"({value_text}).Equals({other})")
        else:
            _,members=flow.registration.enum_members(klass.data)
            if len({n for _,n in members})!=len(members): raise Gap("ambiguous enum literal names")
            known_literal = entry.kind == "bits" and any(number(raw, entry.width) == entry for _, raw in members)
            if not known_literal:
                # Formatting an unnamed combination requires the source FlagsAttribute.
                flow.lines.append(f"if (!global::System.Enum.IsDefined(typeof({qualified(layout,klass.data)}), {value_text}))")
                flow.lines.append("{")
                flow.stop("unproven formatting of an unnamed enum value")
                flow.lines.append("}")
            cs.value=flow.local("string",f"({value_text}).ToString()")
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
        flow.clobber()
        flow.regs["g0"]=cs.value
        return Return(None)
    if (layout.assembly[cs.owner]=="mscorlib" and layout.names[cs.owner]==("System","Enum") and cs.name=="GetValues"
            and m["flags"]&0x17==0x16 and m["parameterCount"]==1 and m["genericContainerIndex"]<0):
        type_parameter,=layout.parameters(m,flow.registration.kind)
        result=flow.registration.kind(m["returnTypeIndex"])
        operand=flow.read("x0")
        if (layout.names.get(type_parameter[0])!=("System","Type") or layout.assembly[type_parameter[0]]!="mscorlib"
                or layout.names.get(result)!=("System","Array") or layout.assembly[result]!="mscorlib"
                or operand.kind!=type_parameter[0] or not isinstance(operand.data,tuple) or operand.data[0]!="typeof"
                or not isinstance(operand.data[1],int) or not layout.bits[operand.data[1]]&2
                or flow.read("x1")!=number(0,64) or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
            raise Gap("unproven enum value enumeration")
        vector=ValueVector(operand.data[1])
        cs.value=flow.local(vector,f"({qualified(layout,vector)})global::System.Enum.GetValues({operand.text})")
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
        flow.clobber()
        flow.regs["g0"]=cs.value
        return Return(None)
    if (layout.names[cs.owner]==("System","Type") and layout.assembly[cs.owner]=="mscorlib" and cs.name=="GetTypeFromHandle"
            and m["flags"]&0x17==0x16 and layout.kind(m["returnTypeIndex"])==cs.owner and m["parameterCount"]==1):
        parameter = next(layout.parameters(m))[0]
        handle = flow.read("x0")
        if (layout.names[parameter]!=("System","RuntimeTypeHandle") or layout.assembly[parameter]!="mscorlib"
                or handle.kind!="typeHandle" or flow.read("x1")!=number(0,64) or
                any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
            raise Gap("unproven runtime type handle")
        flow.include_reference(handle.data)
        cs.value = flow.local(cs.owner,"typeof("+qualified(layout,handle.data)+")")
        flow.calls.append(dict(pc=flow.pc,method=cs.mid,target=target))
        flow.clobber()
        flow.regs["g0"] = Operand(cs.owner,cs.value.text,data=("typeof",handle.data))
        return Return(None)


def _ordinary_call(cs, flow, target):
    """Ordinary call: allowed target, receiver, arguments, constructors and the recorded result."""
    base_ctor, core, engine, generics, layout, m, mid, owner, spec = cs.base_ctor, cs.core, cs.engine, cs.generics, cs.layout, cs.m, cs.mid, cs.owner, cs.spec
    forward_ctor = False
    if not engine and cs.name==".ctor" and not base_ctor and not m["parameterCount"] and m["genericContainerIndex"]<0:
        from capstone import Cs,CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN
        decoder = Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        native = list(decoder.disasm_lite(exact_body(layout,target),target))
        if len(native)==2 and native[0][2:]==("mov","x1, xzr") and native[1][2]=="b":
            from .components import immediate
            base = flow.targets.get(immediate(native[1][3]))
            if (base and layout.assembly[base["declaringType"]]=="mscorlib" and layout.names[base["declaringType"]]==("System","Object")
                    and base["name"]==".ctor" and not base["parameterCount"] and layout.kind(layout.types[owner]["parentTypeIndex"])=="object"
                    and exact_body(layout,layout.method_address(base))==bytes.fromhex("c0035fd6")):
                forward_ctor = True
    if not engine and not core and not base_ctor and not forward_ctor and mid not in flow.allowed:
        if spec is not None and generics and not framework_type(layout,owner):
            declaring=qualified(layout,owner)
            arguments=[qualified(layout,kind) for kind in generics]
            body=exact_body(layout,target)
            flow.untranslated.append(dict(pc=flow.pc,method=mid,methodSpec=spec,target=target,
                                          declaringType=declaring,name=cs.name,typeArguments=arguments,
                                          bytes=len(body),bodySha256=sha(body)))
            raise Gap(f"closed generic body {declaring}.{cs.name}<{', '.join(arguments)}> (MethodSpec {spec}, RVA {target:#x})")
        raise Gap(f"managed callee MethodDef {mid} at {target:#x} outside component selection")
    # Unity's public radians wrapper also works on hosts where the private
    # entry now takes a readonly reference. Its argument stays in radians.
    euler_radians=False
    if (engine and layout.assembly[owner]=="UnityEngine.CoreModule" and layout.names[owner]==("UnityEngine","Quaternion")
            and cs.name=="Internal_FromEulerRad" and m["flags"]&0x17==0x11 and m["genericContainerIndex"]<0
            and not generics and m["parameterCount"]==1 and flow.registration.kind(m["returnTypeIndex"])==owner):
        parameter=next(layout.parameters(m,flow.registration.kind))[0]
        euler_radians=(isinstance(parameter,int) and layout.assembly[parameter]=="UnityEngine.CoreModule"
                       and layout.names[parameter]==("UnityEngine","Vector3"))
    engine_base = (engine and m["flags"] & 7 in (4, 5) and not generics
                   and direct_engine_base_call(flow, m, flow.regs.get("g0")))
    if engine and (m["flags"] & 7 != 6 and not (euler_radians or engine_base)
                   or bool(generics) != (m["genericContainerIndex"] >= 0)):
        raise Gap("unsupported engine binding")
    static = bool(m["flags"] & 16)
    receiver = None if static else flow.regs.get("g0")
    without_receiver=False
    checked_at=None
    forwarded=(receiver is not None and receiver.text=="this" and not static and cs.name!=".ctor"
               and flow.registration.ignores_receiver(flow.low))
    if (not static and cs.name!=".ctor" and not m["flags"] & 64 and (receiver is None or not accepts(layout,receiver.kind,owner) or forwarded)
            and flow.registration.ignores_receiver(target,void_return=layout.descriptor(m["returnTypeIndex"])[1]&0x7fff0000==0x10000,
                    null_throw=flow.helpers.get("nullException"),range_throw=flow.helpers.get("indexOutOfRangeException"))):
        checked=flow.regs.get("checkedReceiver")
        if checked and checked.kind==owner and mid in flow.allowed and not layout.bits[owner]&1 and not forwarded:
            receiver=checked
            checked_at=checked.data[1]
        elif mid in flow.allowed and m["genericContainerIndex"]<0 and layout.types[owner]["genericContainerIndex"]<0 and (
                not layout.bits[owner]&1 and flow.has_static_ctor(owner) is None):
            without_receiver=True
        elif not flow.method["flags"] & 16 and owner==flow.method["declaringType"]:
            receiver=Operand(owner,"this")
    if not static and not without_receiver and receiver is None:
        raise Gap("unproven register x0")
    ret = result_type(layout,m,generics,flow.registration) if generics else flow.registration.kind(m["returnTypeIndex"])
    from .player_aggregates import indirect_integer_result, integer_pair_expression, integer_pair_members, integer_record_fields

    pair_result = integer_pair_members(layout, ret) if not core and not engine else ()
    indirect_result = integer_record_fields(layout, ret, 32) if not core and not engine and isinstance(ret, int) and ret in flow.owners else ()
    gp, fp, args = int(not static), 0, []
    unused=[]
    resolve=(lambda idx:method_type(layout,m,generics,idx,flow.registration)) if generics else flow.registration.kind
    for k, _ in layout.parameters(m,resolve):
        if isinstance(k,(OutStruct,RefClass)) or isinstance(k,str) and k.startswith(("ref ","out ")):
            cs.value=reference_argument(flow,flow.read("x"+str(gp)),k)
            gp+=1
        elif k in ("float","double"):
            cs.value = as_value(layout,flow.read(("s" if k=="float" else "d")+str(fp)),k)
            fp += 1
        elif isinstance(k,int) and layout.bits[k]&3==1 and not framework_tick_value(layout,k):
            from .player_aggregates import indirect_argument, indirect_size
            color = packed_color32(layout, k)
            if color or integer_register_field(layout, k):
                if gp >= 8:
                    raise Gap("stack-passed integer record")
                cs.value = as_value(layout, flow.read(("w" if color else "x") + str(gp)), k)
                gp += 1
            elif framework_decimal(layout, k):
                cs.value = decimal_argument(flow, k, gp)
                gp += 2
            elif (members := integer_pair_members(layout, k)):
                if gp > 6:
                    raise Gap("stack-passed integer register pair")
                cs.value = integer_pair_expression(flow, k, members, (flow.read(f"x{gp}"), flow.read(f"x{gp + 1}")))
                gp += 2
            elif indirect_size(flow,k):
                if gp>=8: raise Gap("stack-passed indirect argument")
                cs.value=indirect_argument(flow,k,flow.read("x"+str(gp)))
                gp+=1
            else:
                cs.value, used = hfa(flow,k,fp)
                fp += used
        else:
            if gp >= 8:
                raise Gap("stack-passed call arguments")
            try:
                cs.value=as_value(layout,flow.read(("w" if native_width(layout,k)==32 else "x")+str(gp)),k)
            except Gap:
                reference=layout.is_ref(k)
                word_enum = isinstance(k, int) and layout.bits[k] & 2 and layout.scalar(k) in ("int", "uint")
                if not gp or not (reference or k in ("int","uint") or word_enum) or mid not in flow.allowed: raise
                leaf=not m["flags"]&64 or owner not in flow.registration.nongeneric_children
                scalar_result=ret=="void" or layout.is_ref(ret) or ret in WIDTH or isinstance(ret,int) and layout.bits[ret]&2
                if (not leaf or not flow.registration.ignores_receiver(target,argument=gp,unary_helper=flow.helpers["initializeMetadata"],
                        null_throw=flow.helpers["nullException"],range_throw=flow.helpers.get("indexOutOfRangeException"),
                        void_return=scalar_result,
                        calls_without_argument=calls_without_gpr(flow,target,gp) if scalar_result else ())): raise
                unused.append(len(args))
                cs.value="null" if reference else f"default({qualified(layout, k)})"
            gp += 1
        args.append(cs.value)
    if engine and not generics and (gp >= 8 or flow.read("x"+str(gp)) != number(0,64)):
        raise Gap("engine call has an unproven MethodInfo context")
    binding="unity-protected-base" if engine_base else None
    direct_virtual=False
    if cs.name == ".ctor":
        if not receiver or receiver.kind != "allocation" or ret != "void":
            raise Gap("constructor has no matching allocation")
        allocated, _ = receiver.data
        if not engine:
            flow.include_reference(allocated)
        if allocated != owner:
            base = allocated
            seen = set()
            while isinstance(base,int) and base in flow.owners and base not in seen and flow.has_static_ctor(base) is None:
                seen.add(base)
                base = layout.kind(layout.types[base]["parentTypeIndex"])
            from .player_constructors import forwards_initialized_constructor,unused_constructor_context
            forwarded=(not base_ctor and not args and isinstance(allocated,int) and allocated in flow.owners and mid in flow.allowed
                       and forwards_initialized_constructor(flow,allocated,receiver.data[1],target,parent=owner)
                       and (flow.regs.get("g1")==number(0,64) or unused_constructor_context(flow,target)))
            if not forwarded and (not base_ctor or args or base!="object" and not (base==allocated and allocated in flow.owners
                    and forwards_initialized_constructor(flow,allocated,receiver.data[1],target))):
                raise Gap("constructor on a different allocation type")
        if base_ctor:
            extent = layout.elf.extents.get(target)
            if not extent or extent[1] != 4 or layout.elf.data[extent[0]:extent[0]+4] != bytes.fromhex("c0035fd6"):
                raise Gap("base constructor is not a proven return")
        if ("unity-www-url" in getattr(flow.registration,"engine_bindings",()) and
                layout.assembly[owner]=="UnityEngine.UnityWebRequestWWWModule" and layout.names[owner]==("UnityEngine","WWW")
                and allocated==owner and [k for k,_ in layout.parameters(m,flow.registration.kind)]==["string"]):
            binding="unity-www-url"
            url=args[0]
            args[0]=(f'(((global::System.Func<string, string>)global::System.AppDomain.CurrentDomain.GetData("GREA.Unity.WwwUrl"))'
                     f'?.Invoke({url}) ?? {url})')
        expression = f"new {qualified(layout,allocated)}({', '.join(args)})"
        from .player_eh import constructor_fallback
        fallback = constructor_fallback(flow,allocated,target,receiver.data[1],expression)
        cs.value = flow.local(allocated,expression) if isinstance(fallback,str) else fallback
        if isinstance(fallback,str) and layout.is_ref(allocated):
            flow.constructed_receivers.add(cs.value.text)
        # All aliases of the allocated object acquire its initialized identity.
        flow.regs = {k:(cs.value if v == receiver else v) for k,v in flow.regs.items()}
        flow.frame.slots = {k:(cs.value if v == receiver else v) for k,v in flow.frame.slots.items()}
    else:
        if any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh):
            raise Gap("managed call has an unresolved exception landing pad")
        if core and not static and receiver.kind=="stack" and layout.names[owner] in (("System","DateTime"),("System","TimeSpan")):
            receiver = flow.frame.load(receiver.data,8)
        elif receiver and receiver.kind=="stack" and integer_register_field(layout, owner):
            offset = receiver.data
            stored = flow.frame.load(offset, 8)
            if stored is None:
                raise Gap("uninitialized integer record receiver")
            receiver = flow.local(owner, as_value(layout, stored, owner))
            flow.frame.store(offset, 8, receiver)
        if core and not static and receiver.kind=="static" and layout.names[owner]==("System","DateTime"):
            field,member=flow.get_field(receiver,0)
            if field.kind!=owner: raise Gap("static storage does not begin with the requested DateTime")
            flow.fields.add(field.index)
            receiver=Operand(owner,member)
        if engine_base:
            prefix = "base"
        else:
            prefix = qualified(layout,owner) if static or without_receiver else as_value(layout,receiver,owner)
        unity_equality = layout.assembly[owner]=="UnityEngine.CoreModule" and layout.names[owner]==("UnityEngine","Object")
        scalar_conversion=(engine and static and owner==ret and cs.name in ("op_Implicit","op_Explicit") and len(args)==1
            and layout.bits[owner]&3==1 and layout.assembly[owner]=="UnityEngine.CoreModule"
            and [k for k,_ in layout.parameters(m)]==["int"] and layout.scalar(ret)=="int"
            and exact_body(layout,target) in (bytes.fromhex("c0035fd6"),bytes.fromhex("e003002ac0035fd6")))
        if euler_radians:
            expression=f"{prefix}.EulerRotation({args[0]})"
            binding="unity-quaternion-euler-radians"
        elif scalar_conversion:
            expression=f"({qualified(layout,ret)})({args[0]})"
        elif core and cs.name=="get_Chars" and layout.names[owner]==("System","String"):
            expression=f"{prefix}[{args[0]}]"
        elif (core or unity_equality) and cs.name in ("op_Inequality","op_Equality") and static and len(args)==2:
            expression = "("+args[0]+(" != " if cs.name=="op_Inequality" else " == ")+args[1]+")"
        elif core and cs.name=="op_Subtraction" and layout.names[owner]==("System","DateTime"):
            expression=f"({args[0]} - {args[1]})"
        elif (unity_equality and cs.name=="op_Implicit" and m["flags"]&0x17==0x16 and ret=="bool"
              and [k for k,_ in layout.parameters(m,flow.registration.kind)]==[owner]):
            expression=f"(bool)({args[0]})"
        elif (unity_equality and cs.name=="GetInstanceID" and m["flags"]&0x17==6 and not args and ret=="int"
                and "unity-entity-id-low32" in getattr(flow.registration,"engine_bindings",())):
            binding="unity-entity-id-low32"
            expression=f"unchecked((int){prefix}.GetEntityId().GetRawData())"
        elif engine and cs.name.startswith(("add_","remove_")):
            event=flow.registration.event_accessor(m)
            operator="+=" if cs.name.startswith("add_") else "-="
            expression=f"{prefix}.{cs_name(event)} {operator} {args[0]}"
        elif (engine or core) and cs.name.startswith(("get_","set_")):
            prop = cs_name(cs.name[4:])
            if engine and m["flags"]&64 and prefix=="this" and flow.method["declaringType"]!=owner:
                parent=flow.registration.parent(flow.method["declaringType"])
                if isinstance(parent,int) and flow.registration.virtual_method(parent,m["slot"])["index"]==mid:
                    prefix="base"
            if cs.name.startswith("get_") and not args and ret != "void":
                expression = f"{prefix}.{prop}"
            elif cs.name.startswith("set_") and len(args)==1 and ret=="void":
                expression = f"{prefix}.{prop} = {args[0]}"
            else:
                raise Gap("unsupported property arguments")
        else:
            for kind in generics:
                flow.include_reference(kind)
            if (engine and cs.name=="AddComponent" and layout.names[owner]==("UnityEngine","GameObject") and len(generics)==1
                    and isinstance(generics[0],int) and not layout.assembly[generics[0]].startswith("UnityEngine.")
                    and not flow.construction_selected(generics[0],True)):
                raise Gap("unselected component construction or lifecycle method")
            generic = ("<" + ", ".join(qualified(layout,k) for k in generics) + ">") if generics else ""
            emitted=f"GreaCompiler_WithoutReceiver_{mid}" if without_receiver else method_name(m)
            if (not without_receiver and not engine and not core and not generics and mid in flow.allowed
                    and m["flags"]&0x470==0x40 and (owner in flow.registration.nongeneric_children
                         or m["flags"]&0x800 and cs.name.startswith(("get_","set_")) and flow.registration.engine_property(mid))):
                # BL/B to a registered RVA bypasses the receiver's vtable.
                direct_virtual=True
                emitted=f"GreaCompiler_Direct_{mid}"
            expression = f"{prefix}.{emitted}{generic}({', '.join(args)})"
        if ret == "void":
            flow.lines.append(expression+";")
        elif indirect_result:
            indirect_integer_result(flow, ret, indirect_result, expression)
        elif pair_result:
            flow.counter += 1
            local = f"nativeValue{flow.counter}"
            flow.lines.append(f"var {local} = {expression};")
            cs.value = Operand("structValue", local, ret, 128)
        elif scalar_conversion:
            flow.counter+=1
            cs.variable="nativeValue"+str(flow.counter)
            flow.lines.append(f"{qualified(layout,ret)} {cs.variable} = {expression};")
            cs.value=Operand(ret,cs.variable,width=32)
        elif (engine and isinstance(ret,int) and layout.bits[ret]&3==1 and layout.assembly[ret].startswith("UnityEngine.")
                and not packed_color32(layout, ret)):
            from .player_aggregates import float_return
            cs.value=float_return(flow,ret,expression)
        else:
            cs.value = flow.local(ret,expression)
            if (static and not core and not engine and spec is None and not generics
                    and not unused and gp == len(args) and flow.method["name"] == ".ctor"):
                from .player_constructors import prebase_static_result

                prebase_static_result(flow, owner, gp, cs.value, expression)
    flow.calls.append(dict(pc=flow.pc, method=mid, target=target, **({"withoutReceiver":True} if without_receiver else {}),
                           **({"directVirtualTarget":True} if direct_virtual else {}),
                           **({"checkedReceiverAt":checked_at} if checked_at is not None else {}),
                           **({"unobservedArguments":unused} if unused else {}),
                           **({"engineBinding":binding} if binding else {}),
                           **({"methodSpec":spec} if spec is not None else {})))
    flow.clobber()
    if indirect_result:
        return Return(None)
    if ret!="void" and isinstance(cs.value,list):
        flow.regs.update({"v"+str(i):operand for i,operand in enumerate(cs.value)})
    elif framework_decimal(layout, ret):
        flow.regs["g0"], flow.regs["g1"] = decimal_halves(ret, cs.value.text)
    elif pair_result:
        for index, field in enumerate(pair_result):
            cs.name = storage_name(layout.fields[field.index]["name"])
            flow.regs[f"g{index}"] = Operand(field.kind, f"{cs.value.text}.{cs.name}", width=64)
            flow.fields.add(field.index)
    elif ret != "void":
        flow.regs["v0" if ret in ("float","double") else "g0"] = cs.value




class ScalarCallBindings:
    """Resolve runtime calls and context-free shared leaves for the scalar corpus."""

    def __init__(self, layout, *, open_closure=False):
        self.open_closure = open_closure
        from .image import RuntimeFunctions
        from .player_registration import PlayerRegistration
        from .shared_calls import SharedCalls

        self.runtime = RuntimeFunctions(layout.elf)
        self.registration = PlayerRegistration(layout)
        self.shared = SharedCalls(self.registration, self.runtime)

    def read_method_context(self, value, displacement):
        from .lowering import Value

        if value.method_spec is not None:
            return replace(value, address=None) if displacement == 0 else None
        address = value.address + displacement
        elf = self.registration.elf
        if address % 8 or not any(start <= address <= end - 8 for start, end in elf.relro):
            return None
        try:
            slot, tag, spec = self.registration.slot(address)
        except (Gap, ValueError):
            return None
        if tag == 6 and any(start <= slot <= end - 8 for start, end, _ in elf.writable):
            return Value("method-spec", "", 64, address=slot, method_spec=(spec, slot))
        return None

    def emit(self, lower, pc, target, regs, lines, frame=None):
        """Return None for an unknown target, or whether the binding ends this path."""
        role = self.runtime.role(target)
        if role == "compareExchangeReference":
            from .runtime_atomic import emit_compare_exchange

            emit_compare_exchange(lower, pc, target, regs, lines)
            return False
        if role == "box":
            from .runtime_boxing import emit_box

            emit_box(lower, pc, target, regs, lines, frame)
            return False
        if role is not None:
            terminal = self.emit_runtime(lower, pc, target, role, regs, lines)
            if role == "objectNew" and frame is not None:
                from .runtime_class_init import ready_key

                # The normal edge of a bound allocation includes Runtime::ClassInit.
                site = lower.call_bindings[-1]
                if "initializer" in site:
                    frame.initialized |= {ready_key(site["typeIndex"])}
            return terminal
        if self.open_closure:
            from .raise_boundary import emit_raise, raise_dispatch

            dispatch = raise_dispatch(self.runtime, target)
            if dispatch is not None:
                return emit_raise(lower, pc, target, dispatch, regs, lines)
            from .runtime_throws import emit_throw, throw_kind

            if kind := throw_kind(self.runtime, target):
                return emit_throw(lower, pc, target, kind, regs, lines, frame)
            from .runtime_math import emit_math, math_import

            if symbol := math_import(lower.layout.elf, target):
                emit_math(lower, pc, target, symbol, regs, lines, frame)
                return False
            from .runtime_type_test import emit_type_test, type_test_entry

            if (entry := type_test_entry(self.runtime, target)) is not None:
                emit_type_test(lower, pc, target, entry, regs, lines, frame)
                return False
        contexts = [(i, *value.method_spec) for i in range(8)
                    if (value := regs.get(f"g{i}")) is not None and value.address is None and value.method_spec is not None]
        if contexts:
            self.shared.emit(lower, pc, target, contexts, regs, lines, frame=frame)
            return False
        return None

    def emit_runtime(self, lower, pc, addr, role, regs, lines):
        if role in ("objectNew", "arrayNew"):
            from .runtime_allocations import emit_allocation

            emit_allocation(lower, pc, addr, role, regs, lines)
            return False
        if role == "memoryBarrier":
            lines.append("global::System.Threading.Thread.MemoryBarrier();")
        elif role in ("NullReferenceException", "IndexOutOfRangeException"):
            from .scalar_eh import check_escape

            check_escape(lower, pc, "runtime throw has a native exception landing pad")
            lines.append(f"throw new global::System.{role}();")
        else:
            raise Gap(f"runtime helper {role} requires typed VM operands")
        lower.features.add("runtime-call")
        lower.call_bindings.append(dict(pc=pc, target=addr, runtime=role))
        return role != "memoryBarrier"
