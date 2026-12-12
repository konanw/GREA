"""Project selected v29 component callbacks onto their actual Unity base types."""

from collections import defaultdict
import json
import re
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
from .layout import ByReference, ClosedReference, OutStruct, RefClass, ReferenceVector, ValueVector, Gap, async_framework_type, dictionary_values_member, hashset_enumerator, list_enumerator
from grea.recovery.code.il2cpp_attributes import AttributeTypes
from grea.recovery.io import sha, write_json


MAX_FLOW_METHODS = 16384
MAX_LAYOUT_TYPES = 1024
MAX_SHARED_METHODS = 4096


CS_KEYWORDS = set("""abstract as base bool break byte case catch char checked class const continue decimal default delegate
do double else enum event explicit extern false finally fixed float for foreach goto if implicit in int interface
internal is lock long namespace new null object operator out override params private protected public readonly ref
return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof uint ulong
unchecked unsafe ushort using virtual void volatile while""".split())


def cs_name(value):
    if value.startswith("GreaCompiler_"):
        return "GreaCompiler_Raw_"+value.encode().hex()
    if value=="<>c": return "GreaCompiler_Closure"
    if value=="<>9": return "GreaCompiler_ClosureInstance"
    local=re.fullmatch(r"<([A-Za-z_]\w*)>g__([A-Za-z_]\w*)\|(\d+)_(\d+)",value,re.ASCII)
    if local:
        owner,name,scope,ordinal=local.groups()
        return f"GreaCompiler_LocalFunction_{len(owner)}_{owner}_{name}_{scope}_{ordinal}"
    for pattern,stem in ((r"<([A-Za-z_]\w*)>d__(\d+)","Iterator"),(r"<>c__DisplayClass(\d+)_(\d+)","DisplayClass"),
                         (r"<>9__(\d+)_(\d+)","CachedCallback"),(r"<\.ctor>b__(\d+)_(\d+)","ConstructorCallback"),
                         (r"<\.cctor>b__(\d+)_(\d+)","StaticConstructorCallback"),
                         (r"<>m__Finally(\d+)","Finally"),
                         (r"<>7__wrap(\d+)","IteratorStorage"),
                         (r"<>(t)__([A-Za-z_0-9]+)","StateField"),(r"<>u__(\d+)","Awaiter"),
                         (r"<>([12458])__([A-Za-z_0-9]+)","StateField"),(r"<([A-Za-z_]\w*)>5__(\d+)","Local"),
                         (r"<([A-Za-z_]\w*)>b__(\d+(?:_\d+)?)","Callback")):
        match=re.fullmatch(pattern,value,re.ASCII)
        if match: return "GreaCompiler_"+stem+"_"+"_".join(match.groups())
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", value):
        raise Gap("unrepresentable managed identifier")
    return "@" + value if value in CS_KEYWORDS else value


def storage_name(value):
    backing=re.fullmatch(r"<([A-Za-z_][A-Za-z_0-9]*)>k__BackingField",value)
    return cs_name(backing[1] if backing else value)


def virtual_access(registration,method):
    """Keep a protected engine override callable through its original CLR slot."""
    flags=method["flags"]
    if flags&7==6: return "public "
    if flags&7 not in (4,5) or flags&0x140!=0x40: return "internal "
    seen=set()
    owner=method["declaringType"]
    while owner not in seen:
        seen.add(owner)
        parent=registration.parent(owner)
        if not isinstance(parent,int): break
        try: base=registration.virtual_method(parent,method["slot"])
        except Gap: break
        if base["name"]!=method["name"]: break
        owner=base["declaringType"]
        if registration.layout.assembly[owner].startswith("UnityEngine.") and base["flags"]&7 in (4,5):
            return "protected "
        if base["flags"]&256: break
    return "internal "


def qualified(layout, kind):
    if isinstance(kind,(ReferenceVector,ValueVector)): return qualified(layout,kind.element)+"[]"
    if isinstance(kind,OutStruct): return "out "+qualified(layout,kind.definition)
    if isinstance(kind,RefClass): return kind.direction+" "+qualified(layout,kind.definition)
    if isinstance(kind,ClosedReference):
        ns,name = layout.names[kind.definition]
        if name=="List`1.Enumerator" and list_enumerator(layout,kind.definition) and len(kind.arguments)==1:
            return "global::System.Collections.Generic.List<"+qualified(layout,kind.arguments[0])+">.Enumerator"
        if dictionary_values_member(layout,kind.definition) and len(kind.arguments)==2:
            return "global::System.Collections.Generic.Dictionary<"+", ".join(qualified(layout,k) for k in kind.arguments)+">."+name.split(".",1)[1]
        if ((ns,name)==("System.Collections.Generic","Dictionary`2.Enumerator") and layout.assembly[kind.definition]=="mscorlib"
                and layout.bits[kind.definition]&1 and len(kind.arguments)==2):
            return "global::System.Collections.Generic.Dictionary<"+", ".join(qualified(layout,k) for k in kind.arguments)+">.Enumerator"
        *containers, leaf = name.split(".")
        if containers and any("`" in parent for parent in containers):
            remaining=list(kind.arguments)
            parts=[]
            for segment in (*containers,leaf):
                simple,mark,arity=segment.partition("`")
                if mark and (not arity.isdecimal() or not 0<int(arity)<=len(remaining)):
                    raise Gap("unrepresentable nested generic arity")
                count=int(arity) if mark else 0
                suffix="<"+", ".join(qualified(layout,k) for k in remaining[:count])+">" if count else ""
                parts.append(cs_name(simple)+suffix)
                del remaining[:count]
            if remaining: raise Gap("unbound nested generic arguments")
            return "global::"+".".join([*(cs_name(n) for n in ns.split(".") if n),*parts])
        simple,separator,arity=leaf.rpartition("`")
        if not separator or arity!=str(len(kind.arguments)) or any("`" in parent for parent in containers):
            raise Gap("unrepresentable generic type name")
        base = ".".join(cs_name(n) for n in [*filter(None, ns.split(".")),*containers,simple])
        return "global::"+base+"<"+", ".join(qualified(layout,k) for k in kind.arguments)+">"
    if isinstance(kind, str):
        return kind
    namespace, name = layout.names[kind]
    return "global::" + ".".join(cs_name(n) for n in [*filter(None, namespace.split(".")), *name.split(".")])


def framework_list_type(layout, kind):
    return (isinstance(kind, ClosedReference) and len(kind.arguments) == 1
            and layout.assembly[kind.definition] == "mscorlib"
            and layout.names[kind.definition] == ("System.Collections.Generic", "List`1")
            and layout.types[kind.definition]["flags"] & 0x107 == 1)


def framework_type(layout, tid):
    return (layout.assembly[tid].startswith("UnityEngine.")
            or layout.assembly[tid]=="System" and layout.types[tid]["flags"]&7==1 and layout.names[tid] in (
                ("System.Net","IPAddress"),("System.Net.Sockets","Socket"),("System.Net.Sockets","AddressFamily"),
                ("System.Net.Sockets","SocketType"),("System.Net.Sockets","ProtocolType"),("System.Net.Sockets","SocketFlags"),
                ("System.Net.Sockets","SocketShutdown"),
                ("System.Text.RegularExpressions","Regex"))
            or list_enumerator(layout,tid) or hashset_enumerator(layout,tid) or dictionary_values_member(layout,tid)
            or any(async_framework_type(layout, tid, namespace, name) for namespace, name in (
                ("System.Runtime.CompilerServices", "IAsyncStateMachine"),
                ("System.Runtime.CompilerServices", "AsyncVoidMethodBuilder"),
                ("System.Runtime.CompilerServices", "TaskAwaiter`1"),
                ("System.Threading.Tasks", "Task"),
                ("System.Threading.Tasks", "Task`1"),
            ))
            or layout.assembly[tid]=="System.Core" and layout.names[tid]==("System.Collections.Generic","HashSet`1")
            and layout.types[tid]["flags"] & 7 == 1
            or layout.assembly[tid]=="Unity.TextMeshPro" and layout.names[tid][0]=="TMPro"
            or layout.assembly[tid]=="mscorlib" and layout.types[tid]["flags"] & 7 == 1
            and layout.names[tid][0] in ("System","System.IO","System.Text","System.Reflection","System.Globalization","System.Collections","System.Collections.Generic"))


def available_field_type(layout, kind, owners):
    if isinstance(kind, (ReferenceVector, ValueVector)):
        return available_field_type(layout, kind.element, owners)
    if isinstance(kind, ClosedReference):
        return (available_field_type(layout, kind.definition, owners)
                and all(available_field_type(layout, arg, owners) for arg in kind.arguments))
    if isinstance(kind, int):
        return kind in owners or framework_type(layout, kind)
    return isinstance(kind, str) and not kind.startswith(("out ", "ref "))


def projected_type_definitions(kind):
    """TypeDefs needed by the standalone C# signature or field declaration."""
    if isinstance(kind, int):
        yield kind
    elif isinstance(kind, (ByReference, ReferenceVector)):
        yield from projected_type_definitions(kind.element)
    elif isinstance(kind, ClosedReference):
        yield kind.definition
        for argument in kind.arguments:
            yield from projected_type_definitions(argument)


def projected_declaration_name(layout, tid):
    name = layout.type_name(tid)
    if layout.types[tid]["genericContainerIndex"] >= 0:
        _, parameters = layout.signature_registration.generic_parameters(tid)
        name += "<" + ", ".join(f"T{i}" for i in range(len(parameters))) + ">"
    return name


def exact_body(layout, address):
    extent = layout.elf.extents.get(address)
    if not extent:
        raise Gap("missing native unwind extent")
    offset, size = extent
    return layout.elf.data[offset:offset + size]


def checked_intrinsics(layout, rows):
    roles = {"initializeMetadata", "classInit"}
    optional = {"interfaceLookup","genericVirtualInvokeData","resolveMetadata","classAssignable","arrayNew","arrayNewDimensions","isInstance","classSetup","box","unbox","indexOutOfRangeException","arrayTypeMismatchException","raiseException","memoryBarrier","compareExchangeReference"}
    if not isinstance(rows, dict) or (set(rows)!=roles and not roles | {"objectNew","nullException"} <= set(rows) <= roles | {"objectNew","nullException"} | optional):
        raise ValueError("Expected identity-pinned IL2CPP runtime helpers")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    result = {}
    for role, row in rows.items():
        keys = {"rva","sha256"} if role in ("interfaceLookup","classSetup","compareExchangeReference") else {"rva","sha256","implementationSha256"}
        if not isinstance(row, dict) or set(row) != keys or type(row["rva"]) != int:
            raise ValueError("Invalid native helper evidence")
        addr = row["rva"]
        body = exact_body(layout, addr)
        if role in ("interfaceLookup","classSetup","compareExchangeReference"):
            if sha(body) != row["sha256"]:
                raise ValueError("Interface lookup differs from pinned runtime")
            if role=="compareExchangeReference":
                ops=[(op,s) for _,_,op,s in decoder.disasm_lite(body,addr)]
                expected=[("mov","x8, x0"),("ldaxr","x0, [x8]"),("cmp","x0, x2"),("b.ne",f"#{addr+28:#x}"),
                          ("stlxr","w9, x1, [x8]"),("cbnz",f"w9, #{addr+4:#x}"),("b",f"#{addr+32:#x}"),
                          ("clrex",""),("dmb","ish"),("ret","")]
                if len(body)!=40 or ops!=expected: raise ValueError("Unproven atomic reference compare-exchange implementation")
            result[role] = addr
            continue
        instructions = list(decoder.disasm_lite(body, addr))
        if role in ("nullException","indexOutOfRangeException"):
            shape = (len(body) == 8 and len(instructions) == 2 and instructions[0][2:] == ("str", "x30, [sp, #-0x10]!")
                     and instructions[1][2] == "bl")
        elif role == "arrayNew":
            shape = (len(body)==8 and len(instructions)==2 and instructions[0][2:]==("mov","w1, w1") and instructions[1][2]=="b")
        elif role == "arrayNewDimensions":
            shape = (len(body)==8 and len(instructions)==2 and instructions[0][2:]==("mov","x2, xzr") and instructions[1][2]=="b")
        elif role == "raiseException":
            shape = (len(body) == 12 and [instruction[2:] for instruction in instructions[:2]] ==
                     [("str", "x30, [sp, #-0x10]!"), ("stp", "xzr, xzr, [x0, #0x38]")]
                     and len(instructions) == 3 and instructions[2][2] == "bl")
        else:
            shape = len(body) == 4 and len(instructions) == 1 and instructions[0][2] == "b"
        if not shape or sha(body) != row["sha256"]:
            raise ValueError("Helper thunk differs from pinned native evidence")
        target = immediate(instructions[-1][3])
        implementation=exact_body(layout,target)
        if sha(implementation) != row["implementationSha256"]:
            raise ValueError("Helper implementation differs from pinned native evidence")
        if role == "arrayTypeMismatchException":
            ops = [(op, arg) for _, _, op, arg in decoder.disasm_lite(implementation, target)]
            if (len(ops) != 9 or ops[0] != ("str", "x30, [sp, #-0x10]!")
                    or [ops[i][0] for i in (1, 2, 3, 4, 5, 8)] != ["bl", "adrp", "adrp", "add", "add", "b"]
                    or ops[6:8] != [("mov", "x3, xzr"), ("ldr", "x30, [sp], #0x10")]):
                raise ValueError("Unproven array type mismatch exception factory")
            for slot, register, expected in ((2, "x1", "System"), (3, "x2", "ArrayTypeMismatchException")):
                page = re.fullmatch(rf"{register}, (#[^,]+)", ops[slot][1])
                offset = re.fullmatch(rf"{register}, {register}, (#[^,]+)", ops[slot+2][1])
                if not page or not offset or layout.elf.name(immediate(page[1]) + immediate(offset[1])) != expected:
                    raise ValueError("Array type mismatch helper refers to a different exception")
        if role == "raiseException":
            ops = [(op, arg) for _, _, op, arg in decoder.disasm_lite(implementation, target)]
            if (len(ops) != 10 or ops[:2] != [("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0")]
                    or ops[3] != ("mov", "w0, #8") or ops[7:9] != [("mov", "x2, xzr"), ("str", "x19, [x0]")]
                    or [ops[i][0] for i in (2, 4, 5, 6, 9)] != ["bl", "bl", "adrp", "add", "bl"]):
                raise ValueError("Unproven exception propagation helper")
        if role=="genericVirtualInvokeData":
            ops=[(op,s) for _,_,op,s in decoder.disasm_lite(implementation,target)]
            # v29 inflates the MethodInfo, saves it in word one of the output,
            # resolves its virtual entry into word zero, then initializes its context.
            fixed={0:("str","x20, [sp, #-0x20]!"),1:("stp","x19, x30, [sp, #0x10]"),
                   2:("mov","x19, x2"),3:("mov","x20, x1"),5:("str","x0, [x19, #8]"),
                   7:("ldr","x8, [x19, #8]"),8:("str","x0, [x19]"),9:("ldp","x19, x30, [sp, #0x10]"),
                   10:("mov","x2, x20"),11:("ldr","x1, [x8, #0x40]"),12:("mov","x0, x8"),
                   13:("ldr","x20, [sp], #0x20")}
            if (len(ops)!=15 or any(ops[i]!=pair for i,pair in fixed.items())
                    or [ops[i][0] for i in (4,6,14)]!=["bl","bl","b"]):
                raise ValueError("Unproven generic virtual invoke-data output")
        if role=="arrayNewDimensions":
            ops=[(o,s) for _,_,o,s in decoder.disasm_lite(implementation,target)]
            if not all(item in ops for item in (("mov","x20, x2"),("mov","x21, x1"),("mov","x19, x0"),
                       ("ldrb","w9, [x19, #0x12e]"),("ldr","x11, [x21, x9, lsl #3]"),("ldr","x11, [x20, x9, lsl #3]"))):
                raise ValueError("Unproven ranked array helper dimension and lower-bound layout")
        if role=="memoryBarrier" and [(op,s) for _,_,op,s in decoder.disasm_lite(implementation,target)]!=[("dmb","ish"),("ret","")]:
            raise ValueError("Memory barrier helper differs from the native full fence")
        if role=="unbox" and [(op,s) for _,_,op,s in decoder.disasm_lite(implementation,target)]!=[("add","x0, x0, #0x10"),("ret","")]:
            raise ValueError("Unboxing helper differs from the managed object payload layout")
        result[role] = addr
    if len(set(result.values())) != len(rows):
        raise ValueError("Native helper roles overlap")
    return result


def immediate(text):
    if not re.fullmatch(r"#-?(?:0x[0-9a-f]+|[0-9]+)", text):
        raise Gap("expected a native immediate")
    return int(text[1:], 0)


def field_offset(text, prefix):
    match = re.fullmatch(re.escape(prefix) + r", \[(x[0-9]+)(?:, (#[0-9a-fx]+))?\]", text)
    if not match:
        raise Gap("unrecognized register load")
    return match[1], immediate(match[2]) if match[2] else 0


def encoded_slot(layout, page, load, reg):
    """The GOT relocation points to a writable, uninitialized v29 usage slot."""
    match = re.fullmatch(re.escape(reg) + r", (#0x[0-9a-f]+)", page)
    base, offset = field_offset(load, reg)
    if not match or base != reg:
        raise Gap("unrecognized GOT dataflow")
    addr = immediate(match[1]) + offset
    if addr not in layout.elf.relocations:
        raise Gap("usage address lacks ELF relocation")
    slot = layout.elf.pointer(addr)
    word = layout.elf.u64(slot)
    if not 0 < word < 2**32 or not word & 1 or slot in layout.elf.relocations:
        raise Gap("expected an uninitialized metadata use")
    return slot, word >> 29, (word & 0x1fffffff) >> 1


def literal(layout, index):
    from .global_memory import string_literal
    return string_literal(layout, index)


def literal_dispatch(layout, ins, helpers, targets):
    # Complete LLVM sequence for metadata initialization, class initialization,
    # restoration of the caller's frame and a static (string, enum) tail call.
    ops = "str stp adrp adrp ldrb ldr tbnz adrp ldr bl adrp ldr bl mov strb ldr adrp ldr ldr cbnz bl ldr ldp mov mov ldr b".split()
    if [op for _, op, _ in ins] != ops:
        raise Gap("unrecognized Unity callback body")
    a = [s for _, _, s in ins]
    checks = {0:"x20, [sp, #-0x20]!", 1:"x19, x30, [sp, #0x10]", 6:f"w8, #0, #{ins[15][0]:#x}",
              9:f"#{helpers['initializeMetadata']:#x}", 12:f"#{helpers['initializeMetadata']:#x}",
              13:"w8, #1", 15:"x0, [x19]", 17:"w8, [x0, #0xe0]", 19:f"w8, #{ins[21][0]:#x}",
              20:f"#{helpers['classInit']:#x}", 21:"x0, [x19]", 22:"x19, x30, [sp, #0x10]",
              24:"x2, xzr", 25:"x20, [sp], #0x20"}
    if any(a[i] != value for i, value in checks.items()):
        raise Gap("unproven callback frame, guard, or runtime helper")
    flag, flag_offset = field_offset(a[4], "w8")
    if flag != "x20" or a[14] != a[4] or not re.fullmatch(r"x20, #0x[0-9a-f]+", a[2]):
        raise Gap("metadata guard load and store disagree")
    flag_address = immediate(a[2].split(", ")[1]) + flag_offset
    if not layout.elf.zero_byte(flag_address):
        raise Gap("metadata guard is not an initially clear writable byte")
    klass = encoded_slot(layout, a[3], a[5], "x19")
    string = encoded_slot(layout, a[16], a[18], "x19")
    if (klass[1] != 1 or string[1] != 5 or klass != encoded_slot(layout, a[7], a[8], "x0")
            or string != encoded_slot(layout, a[10], a[11], "x0")):
        raise Gap("helper arguments disagree with operands")
    target = targets.get(immediate(a[26]))
    if not target or not target["flags"] & 16 or target["flags"] & 7 != 6 or target["genericContainerIndex"] >= 0:
        raise Gap("unproven public static tail target")
    tid = target["declaringType"]
    args = list(layout.parameters(target))
    if (layout.kind(klass[2]) != tid or not layout.assembly[tid].startswith("UnityEngine.")
            or layout.kind(target["returnTypeIndex"]) != "void" or len(args) != 2 or args[0][0] != "string"
            or not isinstance(args[1][0], int) or not layout.bits[args[1][0]] & 2
            or layout.scalar(args[1][0]) != "int"):
        raise Gap("unsupported Unity tail-call signature")
    arg = a[23].removeprefix("w1, ")
    if a[23] == arg:
        raise Gap("unproven second argument")
    value = 0 if arg == "wzr" else immediate(arg)
    owner = qualified(layout, tid)
    string_value = literal(layout, string[2])
    lines = [f"global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof({owner}).TypeHandle);",
             f"{owner}.{cs_name(target['name'])}({json.dumps(string_value)}, ({qualified(layout, args[1][0])}){value});"]
    return lines, dict(engineMethod=target["index"], typeSlot=klass[0], literalSlot=string[0], literalIndex=string[2],
                       literal=string_value, enumValue=value)


def indices(items, size, limit=512):
    if not isinstance(items, list) or len(items)>min(size,limit) or any(type(i) != int or not 0 <= i < size for i in items) or len(items) != len(set(items)):
        raise ValueError("Expected a bounded list of distinct metadata indices")
    return set(items)


def check_projected_class_overrides(registration, owners, report):
    """Check abstract slots against the concrete classes included in this projection."""
    layout = registration.layout
    for index, row in sorted(report.items()):
        method = layout.methods[index]
        base = method["declaringType"]
        if row["status"] != "declaration" or layout.types[base]["flags"] & 0x20:
            continue
        slot = method["slot"]
        pending = list(registration.nongeneric_children.get(base, ()))
        seen = {base}
        while pending:
            owner = pending.pop()
            if owner in seen or owner not in owners:
                continue
            seen.add(owner)
            pending.extend(registration.nongeneric_children.get(owner, ()))
            if layout.types[owner]["flags"] & 0x80:
                continue
            target = registration.virtual_method(owner, slot, constant_closed_base=True)
            if target["index"] not in report:
                raise ValueError(f"Projected abstract TypeDef {base} slot {slot} on TypeDef {owner} requires MethodDef {target['index']}")


class _ComponentLocals:
    """Names the steps of one recover_components() call share (its former locals)."""
    __slots__ = (
        'bindings_input', 'control_flow', 'entries', 'fields', 'files', 'guarded', 'helpers', 'identities',
        'initializers', 'methods', 'owners', 'profile', 'registration', 'report', 'selected', 'shared',
        'specialized', 'tracked_initializers', 'used_fields',
    )

def recover_components(layout, spec, out, expected):
    rc = _ComponentLocals()
    _component_inputs(rc, layout, spec)
    _translate_component_methods(rc, layout)
    _component_type_sources(rc, layout, out)
    return _component_report(rc, layout, spec, out, expected)


def _component_inputs(rc, layout, spec):
    """Validate the unityComponents profile: entry, flow, control-flow and guarded methods, runtime helpers,
    layout types and engine bindings."""
    rc.profile = spec["unityComponents"]
    required = {"entryMethods", "layoutTypes", "runtimeHelpers"}
    if not isinstance(rc.profile, dict) or not required <= rc.profile.keys() <= required | {"flowMethods","sharedMethods","controlFlowMethods","engineBindings","guardedVirtualMethods"}:
        raise ValueError("Invalid Unity component recovery profile")
    rc.entries = indices(rc.profile["entryMethods"], len(layout.methods))
    if not rc.entries:
        raise ValueError("Select at least one Unity callback")
    rc.helpers = checked_intrinsics(layout, rc.profile["runtimeHelpers"])
    rc.selected = indices(rc.profile.get("flowMethods", []), len(layout.methods),MAX_FLOW_METHODS)
    rc.control_flow=indices(rc.profile.get("controlFlowMethods",[]),len(layout.methods),MAX_FLOW_METHODS)
    if not rc.control_flow<=rc.selected:
        raise ValueError("Control-flow recovery requires a selected Player method")
    if rc.selected and not {"objectNew", "nullException"} <= rc.helpers.keys():
        raise ValueError("Player flow requires pinned allocation and null-exception helpers")
    rc.owners = indices(rc.profile["layoutTypes"], len(layout.types),MAX_LAYOUT_TYPES) | {layout.methods[i]["declaringType"] for i in rc.entries | rc.selected}
    from .player_registration import PlayerRegistration
    from .player_flow import PlayerFlow
    rc.registration = PlayerRegistration(layout)
    rc.guarded=indices(rc.profile.get("guardedVirtualMethods",[]),len(layout.methods),MAX_FLOW_METHODS)
    if not rc.guarded<=rc.selected or any(layout.methods[i]["flags"]&0x450!=0x40 for i in rc.guarded):
        raise ValueError("Guarded virtual dispatch requires selected concrete instance methods")
    rc.registration.guarded_virtuals={
        mid:rc.registration.exact_virtual_receivers(layout.methods[mid],rc.owners,rc.selected) for mid in sorted(rc.guarded)}
    for mid in sorted(rc.selected):
        prop=rc.registration.engine_property(mid)
        if prop:
            members={i for i in (prop.getter,prop.setter) if i is not None}
            rc.selected.update(members)
            if mid in rc.control_flow: rc.control_flow.update(members)
    if len(rc.selected)>MAX_FLOW_METHODS:
        raise ValueError("Engine property accessors exceed the Player method budget")
    rc.bindings_input=rc.profile.get("engineBindings",[])
    if (not isinstance(rc.bindings_input,list)
            or any(b not in ("unity-www-url", "unity-entity-id-low32", "unity-legacy-touch-provider") for b in rc.bindings_input)
            or len(rc.bindings_input)!=len(set(rc.bindings_input))):
        raise ValueError("Unsupported Unity component engine bindings")
    rc.registration.engine_bindings=frozenset(rc.bindings_input)
    for mid in rc.selected:
        method=layout.methods[mid]
        kinds=[k for k,_ in layout.parameters(method,rc.registration.kind)]
        kinds.append(rc.registration.kind(method["returnTypeIndex"]))
        for kind in kinds:
            if isinstance(kind,(OutStruct,RefClass)): kinds.append(kind.definition)
            if isinstance(kind,ReferenceVector): kinds.append(kind.element)
            if isinstance(kind,ClosedReference):
                kinds.extend((kind.definition,*kind.arguments))
            if isinstance(kind,int) and not framework_type(layout,kind):
                rc.owners.add(kind)


def _translate_component_methods(rc, layout):
    """Shared-method bindings and the worklist that translates entry and flow methods, then the shared and
    called-method rows."""
    from .player_flow import PlayerFlow
    control_flow, entries, helpers, owners, profile, registration = rc.control_flow, rc.entries, rc.helpers, rc.owners, rc.profile, rc.registration
    selected = rc.selected
    rc.specialized = defaultdict(list)
    shared_inputs = profile.get("sharedMethods", [])
    if not isinstance(shared_inputs,list) or len(shared_inputs)>MAX_SHARED_METHODS or shared_inputs and not selected:
        raise ValueError("Shared specializations require a Player flow selection")
    from .player_specializations import bindings
    rc.shared=bindings(registration,shared_inputs,owners)
    rc.used_fields = set()
    rc.tracked_initializers=set()
    rc.initializers = {}
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    from .corpus import call_targets
    targets, _ = call_targets(layout, layout.elf)
    pending, rc.methods, rc.report = list(sorted(entries | selected, reverse=True)), defaultdict(list), {}
    while pending:
        mid = pending.pop()
        if mid in rc.report:
            continue
        m = layout.methods[mid]
        tid = m["declaringType"]
        if mid not in selected or mid in entries:
            if m["flags"] & 16 or m["parameterCount"] or m["genericContainerIndex"] >= 0 or layout.kind(m["returnTypeIndex"]) != "void":
                raise ValueError("Unity callbacks require parameterless instance void signatures")
        addr = layout.method_address(m)
        if mid in selected and layout.types[tid]["flags"] & (32|128) and m["flags"]&0x440==0x440 and not addr:
            rc.report[mid] = dict(method=mid,name=m["name"],type=tid,rva=0,token=m["token"],bytes=0,status="declaration")
            rc.methods[tid].append((m["name"],mid,[]))
            continue
        if mid in selected and not addr and layout.types[tid]["genericContainerIndex"]>=0:
            if m["name"]==".ctor":
                from .player_generic_constructors import recover
                lines,proof,rc.fields=recover(registration,m,helpers,targets,selected,rc.shared,owners=owners)
                rc.used_fields.update(rc.fields)
            else:
                from .player_specializations import registered_virtual_entry
                lines,proof=registered_virtual_entry(registration,m,rc.shared,helpers)
                rc.used_fields.update(proof.get("staticFields", ()))
            rc.report[mid]=dict(method=mid,name=m["name"],type=tid,token=m["token"],**proof)
            rc.methods[tid].append((m["name"],mid,lines))
            continue
        body = exact_body(layout, addr)
        ins = [(pc, op, s) for pc, _, op, s in decoder.disasm_lite(body, addr)]
        row = dict(method=mid, name=m["name"], type=tid, rva=addr, token=m["token"], bytes=len(body), bodySha256=sha(body))
        try:
            if targets.get(addr) != m:
                raise Gap("ambiguous shared entry address")
            if len(ins)*4 != len(body):
                raise Gap("incomplete ARM64 decode")
            if mid in selected:
                flow = PlayerFlow(registration, helpers, targets, m, selected, owners, ins, rc.shared)
                lines, proof = flow.run()
                if any(gap["reason"] in ("branch outside conditional region","conditional arms reach different continuations",
                                         "unresolved internal branch") for gap in flow.gaps):
                    flow = PlayerFlow(registration,helpers,targets,m,selected,owners,ins,rc.shared)
                    flow.split_paths=True
                    lines,proof=flow.run()
                from .player_constructors import plain_base_prefix
                # A straight-line pass can stop before it sees a closed base() at the tail.
                # Only replace that prefix when every normal CFG exit reaches the proven empty base.
                if mid in control_flow and m["name"]==".ctor" and flow.gaps and not flow.eh and not plain_base_prefix(flow):
                    parent=registration.parent(m["declaringType"])
                    if (isinstance(parent,ClosedReference) and registration.parent(parent.definition)=="object"
                            and flow.has_static_ctor(parent.definition) is None and not any(op in ("ret","br") for _,op,_ in ins)):
                        from .player_blocks import Blocks
                        candidate=PlayerFlow(registration,helpers,targets,m,selected,owners,ins,rc.shared)
                        candidate.eh=[]
                        graph=Blocks(candidate)
                        block_lines=graph.run()
                        exits={pc for pc,op,s in ins if op=="b" and not addr<=immediate(s)<candidate.end}
                        if not candidate.gaps and exits=={candidate.base_call} and plain_base_prefix(candidate):
                            flow,lines=candidate,block_lines
                            proof=dict(status="translated",calls=flow.calls,basicBlocks=len(graph.states))
                if (mid in control_flow and flow.gaps
                        and (not flow.eh or not flow.handled_sites and any(g["reason"] in ("unproven interface invocation receiver or exception handler",
                            "unsupported managed exception handler","unsupported managed virtual invocation") or "exception landing pad" in g["reason"] or
                            g["reason"].startswith("closed generic body ") and ".GetEnumerator (MethodSpec " in g["reason"] or
                            g["reason"].startswith(("unsupported Player instruction cmp ","unsupported Player instruction fcmp ","unsupported Player instruction add ",
                                                    "unsupported Player instruction movi ","unsupported Player instruction tst ")) for g in flow.gaps))
                        and (m["name"]!=".ctor" or plain_base_prefix(flow))):
                    from .player_blocks import Blocks
                    sites=flow.eh
                    flow=PlayerFlow(registration,helpers,targets,m,selected,owners,ins,rc.shared)
                    flow.eh=sites
                    graph=Blocks(flow)
                    lines=graph.run()
                    if graph.switch_targets and len(graph.states)>256 and not (flow.gaps or sites or flow.calls or flow.fields):
                        # The first pass treats an indirect branch conservatively. Once every table
                        # target is proven, only values read by those successors need block locals.
                        candidate=PlayerFlow(registration,helpers,targets,m,selected,owners,ins,rc.shared)
                        candidate.eh=sites
                        refined=Blocks(candidate,graph.switch_targets)
                        shorter=refined.run()
                        if not candidate.gaps and refined.switch_targets==graph.switch_targets and len(shorter)<len(lines):
                            flow,graph,lines=candidate,refined,shorter
                    proof=dict(status="prefix" if flow.gaps else "translated",calls=flow.calls,basicBlocks=len(graph.states))
                    if flow.gaps:
                        frontiers=list({(v["frontierRva"],v["reason"]):v for v in flow.gaps}.values())
                        proof.update(**frontiers[0],frontiers=frontiers)
                rc.used_fields.update(flow.fields)
                if flow.displaced_loads: proof["displacedLoads"]=flow.displaced_loads
                rc.tracked_initializers.update(flow.tracked_class_initializers)
                rc.initializers.update(flow.initializers)
                row.update(proof)
            elif len(ins) == 1 and ins[0][1] == "b":
                target = targets.get(immediate(ins[0][2]))
                if (not target or target["declaringType"] != tid or target["flags"] & (16 | 64) or target["parameterCount"]
                        or target["genericContainerIndex"] >= 0 or layout.kind(target["returnTypeIndex"]) != "void"):
                    raise Gap("unproven instance tail-call ABI")
                seen = {mid}
                following = target["index"]
                while following not in seen and "tailMethod" in rc.report.get(following, {}):
                    seen.add(following)
                    following = rc.report[following]["tailMethod"]
                if following in seen:
                    raise Gap("cyclic tail-call graph")
                pending.append(target["index"])
                lines = [f"this.{cs_name(target['name'])}();"]
                row["tailMethod"] = target["index"]
            elif ins == [(addr, "ret", "")]:
                lines = ["return;"]
            else:
                lines, proof = literal_dispatch(layout, ins, helpers, targets)
                row.update(proof)
            row.setdefault("status", "translated")
        except Gap as gap:
            row.update(status="blocked", reason=str(gap))
            lines = [f'throw new global::System.NotSupportedException("GREA ARM64 MethodDef {mid} at {addr:#x}");']
        rc.methods[tid].append((m["name"], mid, lines))
        rc.report[mid] = row
    for index, row in rc.shared.items():
        m = layout.methods[row["method"]]
        body = exact_body(layout,row["rva"])
        ins = [(pc,op,s) for pc,_,op,s in decoder.disasm_lite(body,row["rva"])]
        if len(ins)*4!=len(body):
            raise ValueError("Incomplete shared native extent")
        flow = PlayerFlow(registration,helpers,targets,m,selected,owners,ins,rc.shared,index)
        lines,proof = flow.run()
        if (row.get("methodArguments") or row.get("classArguments")) and flow.gaps:
            from .player_blocks import Blocks
            from .player_eh import protected_sites
            flow=PlayerFlow(registration,helpers,targets,m,selected,owners,ins,rc.shared,index)
            flow.eh=protected_sites(layout.elf,flow.low,flow.end-flow.low)
            graph=Blocks(flow)
            lines=graph.run()
            proof=dict(status="prefix" if flow.gaps else "translated",calls=flow.calls,basicBlocks=len(graph.states))
            if flow.gaps:
                frontiers=list({(v["frontierRva"],v["reason"]):v for v in flow.gaps}.values())
                proof.update(**frontiers[0],frontiers=frontiers)
        rc.used_fields.update(flow.fields)
        if flow.displaced_loads: proof["displacedLoads"]=flow.displaced_loads
        rc.tracked_initializers.update(flow.tracked_class_initializers)
        row.update(proof)
        rc.specialized[row["type"]].append((row,flow.return_kind,lines))
    for row in [*rc.report.values(),*rc.shared.values()]:
        for call in row.get("calls", ()):
            if "interfaceType" not in call:
                continue
            from .player_calls import accepts
            iface = call["interfaceType"]
            implementations = {}
            for owner in sorted(owners):
                if layout.types[owner]["flags"]&32 or not layout.is_ref(owner) or not accepts(layout,owner,iface):
                    continue
                target = registration.interface_target(owner,iface,call["slot"],closed_bases=True)
                if target not in rc.report or layout.methods[target]["name"] != layout.methods[call["interfaceMethod"]]["name"]:
                    raise ValueError(f"Projected interface TypeDef {iface} slot {call['slot']} on TypeDef {owner} requires MethodDef {target}")
                implementations[owner] = target
            if not implementations:
                raise ValueError(f"Missing selected concrete interface implementations for TypeDef {iface} slot {call['slot']}")
            call["implementations"] = implementations


def _component_type_sources(rc, layout, out):
    """Receivers, identities and fields of every owner type, and its generated C# source file."""
    initializers, methods, owners, profile, registration, report = rc.initializers, rc.methods, rc.owners, rc.profile, rc.registration, rc.report
    selected, shared, specialized, tracked_initializers, used_fields = rc.selected, rc.shared, rc.specialized, rc.tracked_initializers, rc.used_fields
    erased_receivers={call["method"] for row in [*report.values(),*shared.values()] for call in row.get("calls",()) if call.get("withoutReceiver")}
    direct_virtuals={call["method"] for row in [*report.values(),*shared.values()] for call in row.get("calls",()) if call.get("directVirtualTarget")}
    rc.files = {}
    rc.identities = {}
    rc.fields = {}
    partial_types=set()
    by_value={t["byvalTypeIndex"]:t["index"] for t in layout.types}
    enclosing_types={}
    for tid in tuple(owners):
        outer=layout.types[tid]["declaringIl2CppTypeIndex"]
        enclosing_types[tid]=[]
        while outer>=0:
            enclosing=by_value[outer]
            if layout.bits[enclosing]&1 or layout.types[enclosing]["flags"]&32:
                raise Gap("unsupported enclosing type")
            enclosing_types[tid].append(enclosing)
            partial_types.add(enclosing)
            owners.add(enclosing)
            outer=layout.types[enclosing]["declaringIl2CppTypeIndex"]
        for index,enclosing in enumerate(enclosing_types[tid]):
            enclosing_types.setdefault(enclosing,enclosing_types[tid][index+1:])
    check_projected_class_overrides(registration, owners, report)
    attributes = AttributeTypes(layout.raw, layout.methods, layout.assembly, layout.names)
    for tid in sorted(owners):
        t = layout.types[tid]
        ns, name = layout.names[tid]
        containers = name.split(".")[:-1]
        name = layout.types[tid]["name"]
        interface = bool(t["flags"] & 32)
        generic = t["genericContainerIndex"] >= 0
        if generic:
            _,params = registration.generic_parameters(tid)
            ancestors=enclosing_types.get(tid,[])
            parent_params=registration.generic_parameters(ancestors[0])[1] if ancestors and layout.types[ancestors[0]]["genericContainerIndex"]>=0 else ()
            if params[:len(parent_params)]!=parent_params: raise Gap("unproven containing type parameters")
            own_params=params[len(parent_params):]
            name,sep,arity = name.partition("`")
            if (sep and arity!=str(len(own_params))) or (not sep and own_params):
                raise Gap("unproven generic declaration name")
            declared_name = cs_name(name)+("<"+", ".join(cs_name(n) for n in own_params)+">" if own_params else "")
        else:
            declared_name = cs_name(name)
        enum = bool(layout.bits[tid]&2)
        struct_type = bool(layout.bits[tid]&1) and not enum
        parent = registration.parent(tid) if not (enum or struct_type) else None
        delegate = isinstance(parent,int) and layout.assembly[parent]=="mscorlib" and layout.names[parent]==("System","MulticastDelegate")
        framework_base=isinstance(parent,int) and (layout.assembly[parent].startswith("UnityEngine.")
                        or selected and layout.assembly[parent]=="mscorlib" and layout.names[parent]==("System","EventArgs"))
        framework_base = framework_base or selected and framework_list_type(layout, parent)
        if (not framework_base and not (selected and (parent == "object" or parent in owners or isinstance(parent,ClosedReference) and parent.definition in owners or interface or enum or struct_type or delegate))
                or (generic and (not selected or any(not {"registeredVirtualBodies","registeredConstructorBodies"}.intersection(report[mid]) for _,mid,_ in methods[tid])))
                or containers and not selected):
            base = parent.definition if isinstance(parent, ClosedReference) else parent
            if selected and isinstance(base, int) and base not in owners and not framework_base:
                raise ValueError(f"TypeDef {tid} requires projected base TypeDef {base}")
            raise ValueError(f"Expected a concrete top-level type with an engine base for TypeDef {tid}")
        lines = ["// Generated from IL2CPP registrations and exact ARM64 method extents."]
        if ns:
            lines += ["namespace " + ".".join(cs_name(n) for n in ns.split(".")), "{"]
        indent = "    " if ns else ""
        for container_id,container in zip(reversed(enclosing_types.get(tid,[])),containers,strict=True):
            simple,sep,arity=container.partition("`")
            container_params=registration.generic_parameters(container_id)[1] if sep else ()
            if sep and (not arity.isdecimal() or not 0<int(arity)<=len(container_params)): raise Gap("unproven enclosing type arity")
            suffix="<"+", ".join(cs_name(n) for n in container_params[-int(arity):])+">" if sep else ""
            lines += [indent+"public partial class "+cs_name(simple)+suffix,indent+"{"]
            indent+="    "
        supers = [qualified(layout,parent)] if parent is not None else []
        from .player_iterators import iterator_surface
        iterator_ifaces,iterator_methods=iterator_surface(registration,tid,selected) if selected else ((),{})
        from .player_async import state_machine_surface
        async_interface, async_methods = state_machine_surface(registration, tid, selected) if selected else (None, {})
        supers += [qualified(layout,k) for k in registration.interfaces(tid)
                   if (k.definition if isinstance(k,ClosedReference) else k) in owners
                   or registration.comparer_methods(tid,k,selected)] if selected else []
        supers.extend(qualified(layout,k) for k in iterator_ifaces)
        if async_interface is not None and async_interface not in owners:
            supers.append(qualified(layout, async_interface))
        has_abstract=t["flags"]&0x180==0x80 or any(report[mid]["status"]=="declaration" for _,mid,_ in methods[tid])
        category = "enum" if enum else "struct" if struct_type else "interface" if interface else "class"
        if enum:
            underlying,values = registration.enum_members(tid)
            supers = [underlying]
        inheritance = " : " + ", ".join(supers) if supers else ""
        partial = "partial " if tid in partial_types else ""
        if tid in profile["layoutTypes"] and t["flags"] & 0x2000 and not (enum or interface or delegate):
            lines.append(indent+"[global::System.Serializable]")
        abstract = "abstract " if has_abstract and category=="class" else ""
        lines += [indent + f"public {abstract}{partial}{category} {declared_name}{inheritance}", indent + "{"]
        if delegate:
            invoke=[m for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
                    if m["name"]=="Invoke" and m["flags"]&0x56==0x46]
            if len(invoke)!=1 or methods[tid] or specialized[tid] or t["fieldCount"]:
                raise Gap("unsupported projected delegate")
            resolve=registration.kind
            if generic:
                declared=ClosedReference(tid,params)
                resolve=lambda index:registration.generic_type(index,declared)
            parameters=", ".join(qualified(layout,k)+" "+cs_name(n) for k,n in layout.parameters(invoke[0],resolve))
            ret=qualified(layout,resolve(invoke[0]["returnTypeIndex"]))
            lines[-2:]=[indent+f"public delegate {ret} {declared_name}({parameters});"]
        rc.fields[tid] = []
        serialized_owner = not (enum or delegate or interface) and (bool(t["flags"] & 0x2000) or registration.unity_script(tid))
        if enum:
            lines.extend(indent+"    "+cs_name(n)+" = "+str(v)+"," for n,v in values)
        for idx in (() if enum else range(t["fieldStart"], t["fieldStart"]+t["fieldCount"])):
            f = layout.fields[idx]
            flags = layout.descriptor(f["typeIndex"])[1] & 65535
            field_attributes = []
            if serialized_owner and not flags & (16 | 32 | 64 | 128):
                field_attributes = sorted(name for assembly, name in attributes.annotations(tid, f)
                                          if assembly in ("UnityEngine", "UnityEngine.CoreModule")
                                          and name in ("UnityEngine.SerializeField", "UnityEngine.SerializeReference"))
            if idx not in used_fields and not field_attributes and (flags & (16 | 32 | 64 | 128) or flags & 7 != 6):
                continue
            try:
                if generic:
                    k = registration.generic_type(f["typeIndex"],ClosedReference(tid,params))
                elif idx in used_fields:
                    k = registration.kind(f["typeIndex"])
                else:
                    try:
                        k = layout.kind(f["typeIndex"])
                    except Gap:
                        k = registration.kind(f["typeIndex"])
                        if field_attributes:
                            if not available_field_type(layout,k,owners):
                                continue
                        elif not isinstance(k, ReferenceVector) or k.element not in profile["layoutTypes"]:
                            continue
                if isinstance(k, int) and k not in owners and not framework_type(layout,k):
                    continue
                member = storage_name(f["name"])
                declaration = qualified(layout, k) + " " + member
            except Gap:
                continue
            visibility = "public" if flags & 7 == 6 else "internal"
            storage = "static " if flags & 16 else ""
            if flags & 16 and any(field and field.index == idx for field in registration.thread_static_fields(tid).values()):
                field_attributes.append("System.ThreadStatic")
            initializer = " = "+initializers[idx] if idx in initializers else ""
            suffix=initializer+";"
            if serialized_owner and flags & 7 == 6 and flags & (32 | 128) and not flags & (16 | 64):
                field_attributes.append("System.NonSerialized")
            attribute_target = ""
            if f["name"].endswith(">k__BackingField"):
                accessor_names = ("get_" + member.lstrip("@"), "set_" + member.lstrip("@"))
                accessors = [mid for name, mid, _ in methods[tid] if name in accessor_names]
                if accessors and (serialized_owner or field_attributes or any(registration.engine_property(mid) for mid in accessors)):
                    raise Gap("selected property accessor conflicts with its backing storage")
                if not accessors:
                    suffix = " { get; set; }" + (suffix if initializer else "")
                    attribute_target = "field: "
            for attribute in field_attributes:
                lines.append(indent+"    ["+attribute_target+"global::"+attribute+"]")
            lines.append(indent + "    " + visibility + " " + storage + declaration + suffix)
            rc.fields[tid].append(idx)
        properties=defaultdict(dict)
        for method, mid, body_lines in sorted(methods[tid], key=lambda x: x[1]):
            m = layout.methods[mid]
            for receivers,lifted,modifier,note in ((erased_receivers,f"GreaCompiler_WithoutReceiver_{mid}","static ","native receiver unused"),
                                                   (direct_virtuals,f"GreaCompiler_Direct_{mid}","","direct native call")):
                if mid not in receivers: continue
                if modifier:
                    code=re.sub(r'@?"(?:[^"\\]|\\.)*"',"","\n".join(body_lines))
                    if re.search(r"\b(?:this|base)\b",code):
                        raise Gap("Receiver-independent native method projects an instance access")
                params=list(layout.parameters(m,registration.kind))
                args=", ".join(("out " if isinstance(k,OutStruct) else "ref " if isinstance(k,RefClass) else k.split()[0]+" " if isinstance(k,str) and k.startswith(("ref ","out ")) else "")+cs_name(n) for k,n in params)
                signature_params=", ".join(qualified(layout,k)+" "+cs_name(n) for k,n in params)
                ret=qualified(layout,registration.kind(m["returnTypeIndex"]))
                lines += [indent+f"    // MethodDef {mid}, {note}, RVA {report[mid]['rva']:#x}",
                          indent+f"    internal {modifier}{ret} {lifted}({signature_params})",indent+"    {",
                          *(indent+"        "+line for line in body_lines),indent+"    }"]
                body_lines=[("" if ret=="void" else "return ")+f"{lifted}({args});"]
            prop=registration.engine_property(mid) if mid in selected else None
            if prop:
                report[mid]["engineProperty"]=dict(name=prop.name,getter=prop.getter,setter=prop.setter)
                properties[prop][mid]=body_lines
                continue
            if method == ".ctor" and mid in selected:
                params = ", ".join(qualified(layout,k)+" "+cs_name(n) for k,n in layout.parameters(m,registration.kind))
                signature = ("public " if m["flags"] & 7 == 6 else "internal ") + cs_name(name)+"("+params+")"
                if "baseConstructorArguments" in report[mid]:
                    signature += " : base(" + ", ".join(report[mid]["baseConstructorArguments"]) + ")"
                if "initializeBeforeBase" in report[mid]:
                    base=qualified(layout,report[mid]["initializeBeforeBase"])
                    marker=f"GreaCompiler_BaseReady_{mid}"
                    lines += [indent+f"    private struct {marker}",indent+"    {",
                              indent+f"        internal static {marker} Prepare()",indent+"        {",
                              indent+f"            global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof({base}).TypeHandle);",
                              indent+"            return default;",indent+"        }",indent+"    }",
                              indent+f"    {signature} : this({marker}.Prepare()) {{ }}"]
                    signature=f"private {cs_name(name)}({marker} prepared)"
            elif method == ".cctor":
                signature = "static " + cs_name(name) + "()"
                if tid in tracked_initializers:
                    lines.append(indent+"    internal static class GreaCompiler_ClassInitialization { internal static volatile bool Completed; }")
                    # The nested class can be inspected before the containing .cctor runs.
                    body_lines=[line.replace("return;","goto GreaCompiler_InitializationCompleted;")
                                if line.strip()=="return;" else line for line in body_lines]
                    body_lines += ["GreaCompiler_InitializationCompleted:", "GreaCompiler_ClassInitialization.Completed = true;"]
            elif mid in iterator_methods:
                signature,property_get=iterator_methods[mid]
                if property_get:
                    body_lines=["get","{",*("    "+line for line in body_lines),"}"]
            elif mid in async_methods:
                signature = async_methods[mid]
            elif mid in selected:
                access = virtual_access(registration,m)
                modifier = "static " if m["flags"] & 16 else ""
                if not interface and m["flags"] & 64:
                    modifier = "virtual " if m["flags"] & 256 else "override "
                    if m["flags"]&1024: modifier="abstract " if m["flags"]&256 else "abstract override "
                params = ", ".join(qualified(layout,k)+" "+cs_name(n) for k,n in layout.parameters(m,registration.kind))
                if interface:
                    access = modifier = ""
                signature = f"{access}{modifier}{qualified(layout,registration.kind(m['returnTypeIndex']))} {cs_name(method)}({params})"
            else:
                signature = f"private void {cs_name(method)}()"
            if interface or report[mid]["status"]=="declaration":
                lines.append(indent+"    "+signature+";")
                continue
            lines += [indent + f"    // MethodDef {mid}, RVA {report[mid]['rva']:#x}", indent + "    " + signature,
                      indent + "    {", *(indent + "        " + s for s in body_lines), indent + "    }"]
        for prop,accessors in properties.items():
            ids=[i for i in (prop.getter,prop.setter) if i is not None]
            access={virtual_access(registration,layout.methods[i]) for i in ids}
            if set(ids)!=set(accessors) or len(access)!=1 or any(layout.methods[i]["flags"]&1024 for i in ids):
                raise Gap("unsupported engine property accessor visibility or declaration")
            lines.extend([indent+"    "+access.pop()+"override "+qualified(layout,prop.kind)+" "+cs_name(prop.name),indent+"    {"])
            for mid in ids:
                getter=mid==prop.getter
                lines += [indent+f"        // MethodDef {mid}, RVA {report[mid]['rva']:#x}",
                          indent+"        "+("get" if getter else "set"),indent+"        {"]
                if not getter:
                    _,parameter=next(layout.parameters(layout.methods[mid],registration.kind))
                    if parameter!="value":
                        lines.append(indent+"            "+qualified(layout,prop.kind)+" "+cs_name(parameter)+" = value;")
                lines.extend(indent+"            "+line for line in accessors[mid])
                lines.append(indent+"        }")
            lines.append(indent+"    }")
        for row,ret,body_lines in specialized[tid]:
            m=layout.methods[row["method"]]
            from .player_specializations import parameters
            closed=ClosedReference(tid,tuple(row["classArguments"])) if row.get("classArguments") else None
            params=", ".join(qualified(layout,k)+" "+cs_name(n) for k,n in parameters(registration,m,tuple(row.get("methodArguments",())),closed))
            modifier="static " if m["flags"]&16 else ""
            identity=("MethodSpec "+str(row["methodSpec"]) if "methodSpec" in row else
                      f"MethodSpec {row['contextOf']} vtable[{row['virtualSlot']}]" if "virtualSlot" in row else
                      f"MethodSpec {row['contextOf']} RGCTX[{row['contextSlot']}]")
            lines += [indent+f"    // MethodDef {row['method']}, {identity}, RVA {row['rva']:#x}",
                      indent+f"    internal {modifier}{qualified(layout,ret)} {row['emittedName']}({params})",indent+"    {",
                      *(indent+"        "+line for line in body_lines),indent+"    }"]
        if not delegate:
            lines.append(indent + "}")
        for _ in containers:
            indent=indent[:-4]
            lines.append(indent+"}")
        if ns:
            lines.append("}")
        filename=cs_name(name).lstrip("@")
        path = "/".join(["Sources", *filter(None, ns.split(".")), *(cs_name(n.partition("`")[0]).lstrip("@") for n in containers), filename + ".cs"])
        dest = out/path
        dest.parent.mkdir(exist_ok=True, parents=True)
        if dest.exists():
            raise ValueError("Colliding component script names")
        dest.write_bytes(("\n".join(lines)+"\n").encode())
        rc.files[path] = sha(dest.read_bytes())
        if selected:
            namespace, source_name = layout.names[tid]
            rc.identities[path] = dict(type=tid, module=layout.module[tid], namespace=namespace, name=source_name,
                                    unityScript=registration.unity_script(tid))


def _component_report(rc, layout, spec, out, expected):
    """Totals, guarded, shared and flow sections, and the written recovery report."""
    bindings_input, control_flow, entries, fields, files, guarded = rc.bindings_input, rc.control_flow, rc.entries, rc.fields, rc.files, rc.guarded
    identities, methods, owners, report, selected, shared = rc.identities, rc.methods, rc.owners, rc.report, rc.selected, rc.shared
    specialized = rc.specialized
    bodies = [*report.values(),*shared.values()]
    blocked = sum(r["status"] in ("blocked","prefix") for r in bodies)
    translated = sum(r["status"] == "translated" for r in bodies)
    result = dict(schemaVersion=1, profile="arm64-unity-components", status="partial" if blocked else "candidate",
                  manifestSha256=expected, binarySha256=spec["binary"]["sha256"], metadataSha256=spec["metadata"]["sha256"],
                  entryMethods=sorted(entries), methods=[report[i] for i in sorted(report)], fields=fields, sources=files,
                  generatedMethods=translated, blockedMethods=blocked, layoutOnlyTypes=sorted(t for t in owners if not methods[t] and not specialized[t]))
    if guarded:
        result["guardedVirtualMethods"]=sorted(guarded)
    if shared:
        from .player_specializations import argument_evidence
        result["specializations"] = []
        for index in sorted(shared,key=lambda key:(isinstance(key,tuple),key)):
            row=shared[index].copy()
            for name in ("methodArguments","classArguments"):
                if name in row: row[name]=[argument_evidence(k) for k in row[name]]
            result["specializations"].append(row)
    if selected:
        result["flowMethods"] = sorted(selected)
        if control_flow:
            result["controlFlowMethods"]=sorted(control_flow)
        result["prefixMethods"] = sum(r["status"] == "prefix" for r in bodies)
        result["sourceTypes"] = identities
        if bindings_input: result["engineBindings"]=bindings_input
    result["globalAddresses"] = layout.globals.write_receipt(out)
    write_json(out/"recovery.json", result)
    return dict(status=result["status"], generatedMethods=result["generatedMethods"], blockedMethods=blocked,
                report=str(out/"recovery.json"))


