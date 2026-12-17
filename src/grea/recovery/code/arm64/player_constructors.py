"""Recover registered constructor calls and pre-base field initialization in Player types."""

import re

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

from .components import cs_name, exact_body, framework_list_type, immediate, qualified, storage_name
from .layout import ClosedReference, ReferenceVector, Gap, VECTOR_ELEMENTS
from .player_calls import Operand, accepts, as_value, native_width, number


def unused_constructor_context(flow,target):
    return flow.registration.ignores_receiver(target,argument=1,unary_helper=flow.helpers["initializeMetadata"],
        allocation_helper=flow.helpers["objectNew"],null_throw=flow.helpers["nullException"],void_return=True)


def overwritten_base_word_store(flow, parent, target, operations):
    """Allow a base constructor's sole field write when the derived body immediately overwrites it."""
    if (flow.lines or flow.split_paths or hasattr(flow, "blocks") or flow.ins[flow.pc][0] != "bl"
            or flow.has_static_ctor(parent) is not None or flow.registration.parent(parent) != "object"
            or any(lo <= flow.pc < hi or lo <= flow.pc + 4 < hi for lo, hi, _, _ in flow.eh)):
        return False
    if (len(operations) != 8 or operations[:4] != [
            ("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x1, xzr"),
            ("mov", "x19, x0"), ("bl", f"#{target:#x}"),
        ] or operations[6:] != [("ldp", "x19, x30, [sp], #0x10"), ("ret", "")]):
        return False
    constant = re.fullmatch(r"(w\d+), #-?(?:0x[0-9a-f]+|\d+)", operations[4][1])
    store = re.fullmatch(r"(w\d+), \[x19, #(0x[0-9a-f]+|\d+)\]", operations[5][1])
    op, operands = flow.ins.get(flow.pc + 4, ("", ""))
    next_store = re.fullmatch(r"wzr, \[(x(?:19|2[0-8])), #(0x[0-9a-f]+|\d+)\]", operands)
    if (operations[4][0] != "mov" or operations[5][0] != "str" or op != "str"
            or not constant or not store or not next_store or constant[1] != store[1]
            or int(store[2], 0) != int(next_store[2], 0) or flow.read(next_store[1]) != flow.read("x0")):
        return False
    field = flow.layout.field_map(parent).get(int(store[2], 0))
    return (field is not None and field.owner == parent
            and flow.layout.scalar(field.kind) in ("int", "uint"))


def preserve_base_prefix(flow, parent):
    """Move proven pre-base assignments into CLR instance field initializers."""
    if (flow.base_call is not None or hasattr(flow, "blocks") or flow.split_paths
            or flow.has_static_ctor(parent) is not None or any(lo <= flow.pc and flow.low < hi for lo, hi, _, _ in flow.eh)):
        raise Gap("unproven initialization order before a nonempty base constructor")
    if not flow.lines:
        return
    field_values = initializers(flow, prefix=flow.lines)
    locals_removed = {match[1] for line in flow.lines if (match := re.fullmatch(r".+ (nativeValue[0-9]+) = .+;", line))}
    # Values bound inside a field initializer have no local name in the constructor body.
    def survives(value):
        return value is None or locals_removed.isdisjoint(re.findall(r"\bnativeValue[0-9]+\b", value.text))

    flow.regs = {key: value for key, value in flow.regs.items() if survives(value)}
    flow.frame.slots = {key: value for key, value in flow.frame.slots.items() if survives(value)}
    flow.lines.clear()
    flow.initializers.update(field_values)


def parameterized_base_call(flow, parent, method, target):
    layout = flow.layout
    if (parent not in flow.owners or method["index"] not in flow.allowed or method["flags"] & 0x17 not in (3, 4, 5, 6)
            or method["genericContainerIndex"] >= 0 or layout.method_address(method) != target
            or flow.registration.kind(method["returnTypeIndex"]) != "void"
            or flow.ins[flow.pc][0] != "bl"):
        raise Gap(f"unproven parameterized base constructor MethodDef {method['index']}")
    declared = {(kind, cs_name(name)) for kind, name in flow.parameters}
    arguments = []
    gp, fp = 1, 0
    for kind, _ in layout.parameters(method, flow.registration.kind):
        if kind in ("float", "double"):
            register = ("s" if kind == "float" else "d") + str(fp)
            fp += 1
        elif layout.is_ref(kind) or kind in ("bool", "char", "byte", "sbyte", "int", "uint", "short", "ushort", "long", "ulong") or isinstance(kind, int) and layout.bits[kind] & 2:
            register = ("w" if native_width(layout, kind) == 32 else "x") + str(gp)
            gp += 1
        else:
            raise Gap("unproven parameterized base constructor argument layout")
        if gp > 7 or fp > 8:
            raise Gap("stack-passed parameterized base constructor signature")
        value = flow.read(register)
        if value.kind != "bits" and (kind, value.text) not in declared:
            raise Gap("parameterized base argument is not a declared parameter or constant")
        argument = as_value(layout, value, kind)
        arguments.append(f"({qualified(layout, kind)})({argument})" if value.kind == "bits" else argument)
    if flow.read(f"x{gp}") != number(0, 64):
        raise Gap("unproven parameterized base constructor MethodInfo")
    preserve_base_prefix(flow, parent)
    flow.base_arguments = arguments
    flow.calls.append(dict(pc=flow.pc, method=method["index"], target=target))
    flow.base_call = flow.pc
    flow.clobber()
    return True


def base_call(flow, target):
    """Prove the managed base constructor call and its placement in the CLR constructor."""
    m, layout = flow.method, flow.layout
    if m["name"]!=".ctor" or flow.regs.get("g0") is None or flow.regs["g0"].text!="this":
        return False
    parent = flow.registration.parent(m["declaringType"])
    method = flow.targets.get(target)
    if method and method["name"]!=".ctor":
        return False
    if isinstance(parent, int) and method and method["declaringType"] == parent and method["parameterCount"]:
        return parameterized_base_call(flow, parent, method, target)
    context = flow.regs.get("g1")
    forwarded=None
    empty_generic_base=False
    forwards_to_grandparent = (isinstance(parent,int) and parent in flow.owners and method is not None and method["declaringType"]!=parent
                               and flow.ins[flow.pc][0]=="b" and flow.registration.parent(parent)==method["declaringType"])
    ignored_context = (context!=number(0,64) and isinstance(parent,int) and method is not None
                       and (method["declaringType"]==parent or forwards_to_grandparent)
                       and not method["parameterCount"] and method["index"] in flow.allowed
                       and unused_constructor_context(flow,target))
    if ignored_context:
        context=number(0,64)
    elif context is None:
        context=flow.read("x1")
    if (isinstance(parent,int) and method and method["declaringType"]==parent
            and (method["index"] in flow.allowed or layout.assembly[parent]=="mscorlib"
                 and layout.names[parent]==("System","EventArgs") and method["flags"]&0x1817==0x1806)
            and method["name"]==".ctor" and method["parameterCount"]==0 and context==number(0,64)):
        decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,target),target)]
        flow.empty_concrete_base=(flow.registration.parent(parent)=="object" and len(ops)==2
                and ops[0]==("mov","x1, xzr") and ops[1][0]=="b"
                and supported_base(layout,flow.targets.get(immediate(ops[1][1])),"object"))
        if not flow.empty_concrete_base:
            if method["index"] not in flow.allowed:
                raise Gap("unproven initialization order before a nonempty base constructor")
            if flow.ins[flow.pc][0] == "bl":
                preserve_base_prefix(flow, parent)
        if (method["index"] in flow.allowed and flow.has_static_ctor(parent) in flow.allowed
                and flow.ins[flow.pc][0] == "b" and not hasattr(flow, "blocks") and not flow.split_paths):
            startup = ("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor("
                       f"typeof({qualified(layout, parent)}).TypeHandle);")
            if flow.lines[-1:] == [startup]:
                # The CLR enters the base type initializer after the derived field initializers.
                flow.lines.pop()
                flow.empty_concrete_base = False
    elif (isinstance(parent,int) and method and method["declaringType"]==parent and
          layout.assembly[parent]=="UnityEngine.UI" and method["name"]==".ctor" and not method["parameterCount"] and
          method["flags"]&0x17 in (4,5,6) and context==number(0,64) and not m["parameterCount"]):
        startup=f"global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof({qualified(layout,parent)}).TypeHandle);"
        if flow.lines==[startup] and not hasattr(flow,"blocks") and not flow.split_paths:
            flow.engine_base_init=parent
            flow.lines.clear()
        elif flow.lines and flow.ins[flow.pc][0]!="b":
            raise Gap("unproven initialization order before an engine constructor")
    elif isinstance(parent,ClosedReference):
        if context.kind!="spec":
            raise Gap("base constructor lacks its closed MethodInfo")
        method,owner_args,args = flow.registration.generic_call(context.data,target)
        if method["name"]!=".ctor":
            return False
        if args or ClosedReference(method["declaringType"],owner_args)!=parent:
            raise Gap("different base constructor type")
        decoder = Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        ops = [(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,target),target)]
        if framework_list_type(layout, parent):
            startup = ("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor("
                       f"typeof({qualified(layout, parent)}).TypeHandle);")
            if (method["flags"] & 0x1c17 != 0x1806 or method["parameterCount"]
                    or flow.ins[flow.pc][0] != "b" or flow.lines not in ([], [startup])
                    or hasattr(flow, "blocks") or flow.split_paths):
                raise Gap("unproven framework collection base construction")
            # List<T>'s public constructor initializes its own backing storage.
            flow.lines.clear()
        elif len(ops)==2 and ops[0]==("mov","x1, xzr") and ops[1][0]=="b":
            base = flow.targets.get(immediate(ops[1][1]))
            grandparent = flow.registration.parent(parent.definition)
            if not supported_base(layout,base,grandparent):
                if (not isinstance(grandparent,int) or base is None or base["declaringType"]!=grandparent
                        or base["index"] not in flow.allowed or base["name"]!=".ctor" or base["flags"]&16 or base["parameterCount"]
                        or flow.ins[flow.pc][0]!="b" or layout.method_address(base)!=immediate(ops[1][1])):
                    raise Gap("unproved forwarded base constructor")
                forwarded=base["index"]
            empty_generic_base=grandparent=="object"
        elif (method["index"] not in flow.allowed or flow.ins[flow.pc][0]!="b"
              or hasattr(flow,"blocks") or flow.split_paths):
            raise Gap("untranslated generic base constructor")
    elif context!=number(0,64) or not supported_base(layout,method,parent):
        if not (context==number(0,64) and isinstance(parent,int) and parent in flow.owners and method):
            return False
        object_ctor=supported_base(layout,method,"object")
        seen=set()
        current=parent
        decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        while isinstance(current,int) and current in flow.owners and current not in seen:
            seen.add(current)
            grandparent=flow.registration.parent(current)
            if not (object_ctor or isinstance(grandparent,int) and method["declaringType"]==grandparent
                    and method["index"] in flow.allowed and flow.ins[flow.pc][0]=="b"):
                return False
            t=layout.types[current]
            constructors=[m for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
                          if m["name"]==".ctor" and not m["parameterCount"]]
            if len(constructors)!=1 or constructors[0]["index"] not in flow.allowed:
                raise Gap("unselected inlined base constructor")
            address=layout.method_address(constructors[0])
            ins=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,address),address)]
            tail=("b",f"#{target:#x}")
            if ins!=[("mov","x1, xzr"),tail] and not (ins==[tail] and (ignored_context or unused_constructor_context(flow,target))):
                if object_ctor and current == parent and overwritten_base_word_store(flow, parent, target, ins):
                    forwarded = constructors[0]["index"]
                    break
                raise Gap("inlined base constructor has additional effects")
            if not object_ctor or grandparent=="object":
                flow.empty_concrete_base=object_ctor and all(flow.has_static_ctor(k) is None for k in seen)
                break
            if flow.has_static_ctor(current) is not None:
                raise Gap("inlined base chain contains class initialization")
            current=grandparent
        else:
            raise Gap("unresolved inlined base constructor chain")
    if not method or method["name"]!=".ctor" or method["parameterCount"] or method["flags"] & 16:
        raise Gap("different base constructor signature")
    flow.calls.append(dict(pc=flow.pc,method=method["index"],target=target,
                           **({"forwardedBaseMethod":forwarded} if forwarded is not None else {}),
                           **({"methodSpec":context.data} if context.kind=="spec" else {})))
    flow.base_call = flow.pc
    flow.empty_generic_base=empty_generic_base
    flow.clobber()
    return True


def zeroed_instance(flow, allocation):
    """Materialize the original allocation when a derived constructor is inlined by IL2CPP."""
    layout=flow.layout
    tid,origin=allocation.data
    initializer = flow.has_static_ctor(tid) if isinstance(tid, int) else None
    # A selected explicit type initializer already gates its own managed static method.
    initialized_on_entry = (initializer is not None and initializer in flow.allowed
                            and flow.method["declaringType"] == tid and flow.method["flags"] & 16
                            and flow.method["name"] != ".cctor")
    if (not isinstance(tid,int) or tid not in flow.owners
            or layout.bits[tid]&1 or layout.types[tid]["flags"]&(0x20|0x80)
            or initializer is not None and not initialized_on_entry
            or any(lo<=origin<hi or lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        raise Gap("unproven allocation for an inlined managed constructor")
    parent=flow.registration.parent(tid)
    seen={tid}
    while isinstance(parent,int) and parent in flow.owners and parent not in seen and flow.has_static_ctor(parent) is None:
        seen.add(parent)
        parent=flow.registration.parent(parent)
    if parent!="object": raise Gap("unproven base chain for zero-initialized allocation")
    spelling=qualified(layout,tid)
    value=flow.local(tid,f"({spelling})global::System.Runtime.Serialization.FormatterServices.GetUninitializedObject(typeof({spelling}))")
    value=Operand(tid,value.text,("rawAllocation",origin))
    flow.regs={key:value if v==allocation else v for key,v in flow.regs.items()}
    flow.frame.slots={key:value if v==allocation else v for key,v in flow.frame.slots.items()}
    return value


def inline_object_constructor(flow, method, target):
    receiver=flow.regs.get("g0")
    if (not receiver or not supported_base(flow.layout,method,"object") or flow.read("x1")!=number(0,64)):
        return False
    if receiver.kind=="allocation" and isinstance(receiver.data[0],int):
        tid=receiver.data[0]
        t=flow.layout.types[tid]
        declared=flow.layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
        initializer = next((m["index"] for m in declared if m["name"] == ".cctor"), None)
        already_initializing = flow.method["name"] == ".cctor" and flow.method["declaringType"] == tid
        deferred_initializer = t["flags"] & 0x100000 and initializer not in flow.allowed
        constructors = [m for m in declared if m["name"] == ".ctor" and not m["flags"] & 16]
        if (flow.registration.parent(tid) == "object" and not t["flags"] & (0x20 | 0x80)
                and (already_initializing or len(constructors) == 1 and (initializer is None or deferred_initializer))
                and not any(lo <= receiver.data[1] < hi or lo <= flow.pc < hi for lo, hi, _, _ in flow.eh)):
            from .player_enumerators import operations
            empty = [m for m in constructors if not m["parameterCount"]]
            address = flow.layout.method_address(empty[0]) if len(empty) == 1 else 0
            if address and empty[0]["index"] in flow.allowed and operations(flow, address) == [
                ("mov", "x1, xzr"), ("b", f"#{target:#x}"),
            ]:
                flow.include_reference(tid)
                value=flow.local(tid,"new "+qualified(flow.layout,tid)+"()")
                flow.regs={k:value if v==receiver else v for k,v in flow.regs.items()}
                flow.frame.slots={k:value if v==receiver else v for k,v in flow.frame.slots.items()}
                flow.clobber()
                flow.calls.append(dict(pc=flow.pc,method=method["index"],target=target,inlinedConstructor=empty[0]["index"]))
                return True
        if not any(m["name"]==".ctor" and m["parameterCount"]
                for m in declared):
            return False
        zeroed_instance(flow,receiver)
    elif not (isinstance(receiver.data,tuple) and receiver.data[0]=="rawAllocation"):
        return False
    flow.clobber()
    flow.calls.append(dict(pc=flow.pc,method=method["index"],target=target))
    return True


def inline_float_constructor(flow, method, target):
    """Prove a fused object construction and constant float field initializer."""
    allocation = flow.regs.get("g0")
    if (not allocation or allocation.kind != "allocation" or not isinstance(allocation.data[0], int)
            or flow.regs.get("g1") != number(0, 64) or not supported_base(flow.layout, method, "object")):
        return None
    owner, origin = allocation.data
    pc, layout = flow.pc, flow.layout
    if (owner not in flow.owners or flow.registration.parent(owner) != "object" or flow.has_static_ctor(owner) is not None
            or any(lo < pc + 16 and origin < hi for lo, hi, _, _ in flow.eh)):
        return None
    first, second, last = (flow.ins.get(pc + step, ("", "")) for step in (4, 8, 12))
    low = re.fullmatch(r"(w\d+), #(0x[\da-f]+|\d+)", first[1])
    high = re.fullmatch(r"(w\d+), #(0x[\da-f]+|\d+), lsl #16", second[1])
    store = re.fullmatch(r"(w\d+), \[(x(?:19|2[0-8])), #(0x[\da-f]+|\d+)\]", last[1])
    if ([first[0], second[0], last[0]] != ["mov", "movk", "str"] or not low or not high or not store
            or low[1] != high[1] or low[1] != store[1] or low[1][1:] == store[2][1:]
            or flow.regs.get("g" + store[2][1:]) != allocation):
        return None
    bits = (int(high[2], 0) << 16) | int(low[2], 0)
    if int(low[2], 0) > 0xffff or int(high[2], 0) > 0xffff:
        return None
    offset = int(store[3], 0)
    field = layout.field_map(owner).get(offset)
    if not field or field.kind != "float":
        return None
    t = layout.types[owner]
    constructors = [m for m in layout.methods[t["methodStart"]:t["methodStart"] + t["methodCount"]]
                    if m["name"] == ".ctor" and m["index"] in flow.allowed and m["flags"] & 0x17 == 6
                    and m["parameterCount"] == 1 and [kind for kind, _ in layout.parameters(m, flow.registration.kind)] == ["float"]
                    and flow.registration.kind(m["returnTypeIndex"]) == "void"]
    if len(constructors) != 1:
        return None
    constructor, = constructors
    address = layout.method_address(constructor)
    from .player_enumerators import operations
    if operations(flow, address) != [
        ("str", "d8, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x1, xzr"),
        ("mov", "v8.16b, v0.16b"), ("mov", "x19, x0"), ("bl", f"#{target:#x}"),
        ("str", f"s8, [x19, #{store[3]}]"), ("ldp", "x19, x30, [sp, #0x10]"),
        ("ldr", "d8, [sp], #0x20"), ("ret", ""),
    ]:
        return None
    flow.include_reference(owner)
    argument = as_value(layout, number(bits, 32), "float")
    value = flow.local(owner, f"new {qualified(layout, owner)}({argument})")
    flow.regs = {register: value if v == allocation else v for register, v in flow.regs.items()}
    flow.frame.slots = {slot: value if v == allocation else v for slot, v in flow.frame.slots.items()}
    flow.clobber()
    flow.regs["g" + low[1][1:]] = number(bits, 32)
    flow.calls.append(dict(pc=pc, method=constructor["index"], target=address, inlined=True))
    return pc + 16


def forwards_initialized_constructor(flow, allocated, origin, target, *, parent="object"):
    static_ctor=flow.has_static_ctor(allocated)
    if (flow.registration.parent(allocated)!=parent or static_ctor is not None and static_ctor not in flow.allowed
            or not origin<flow.pc<=origin+32): return False
    pc=origin+4
    while pc<flow.pc:
        op,args=flow.ins[pc]
        pc+=4
        if op=="mov" and re.fullmatch(r"x\d+, x(?:\d+|zr)",args): continue
        if op=="cbz" and args.startswith("x0, ") and flow.ins.get(immediate(args.split(", ")[1]))==("bl",f"#{flow.helpers['nullException']:#x}"): continue
        if op=="adrp" and pc<flow.pc and flow.ins[pc][0]=="ldr" and (reg:=re.fullmatch(r"(x(?:19|2[0-8])), #0x[0-9a-f]+",args)):
            from .components import encoded_slot
            encoded_slot(flow.layout,args,flow.ins[pc][1],reg[1])
            pc+=4
            continue
        return False
    layout=flow.layout
    t=layout.types[allocated]
    ctors=[m for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]] if m["name"]==".ctor" and not m["parameterCount"]]
    if len(ctors)!=1 or ctors[0]["index"] not in flow.allowed: return False
    address=layout.method_address(ctors[0])
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,address),address)]
    branch=("b",f"#{target:#x}")
    return ops==[("mov","x1, xzr"),branch] or (ops==[branch] and unused_constructor_context(flow,target))


def shared_delegate_constructor(flow,target):
    allocation=flow.regs.get("g0")
    if not allocation or allocation.kind!="allocation": return False
    closed=allocation.data[0]
    if not isinstance(closed,ClosedReference) or flow.registration.delegate_invoke(closed) is None: return False
    canonical=flow.registration.canonical_arguments(closed.arguments)
    candidates=[]
    for spec,(mid,cls,arguments) in flow.registration.bodies.get(target,()):
        method=flow.layout.methods[mid]
        if (method["declaringType"]==closed.definition and method["name"]==".ctor" and arguments==-1
                and flow.registration.instance_arguments(cls) in (closed.arguments,canonical)):
            candidates.append((method,spec))
    if len(candidates)!=1: return False
    method,spec=candidates[0]
    return delegate_call(flow,method,target,closed,spec)


def unread_delegate_context(layout, target, nonnull_receiver, *, strict=False):
    """Prove the fourth GPR unused through a runtime constructor and its direct callees."""
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    decoder.detail=True
    budget=8192
    # A safe callee can still return the original x3. Only stop tracing at
    # BL when every reachable normal exit has already defined it.
    overwritten=object()
    def prove(address,nonnull,chain):
        nonlocal budget
        if address in chain or len(chain)>=12 or address not in layout.elf.extents: return False
        if strict and address in layout.elf.exception_tables: return False
        raw=exact_body(layout,address)
        if not raw or len(raw)>budget*4: return False
        ins={i.address:i for i in decoder.disasm(raw,address)}
        if len(ins)*4!=len(raw): return False
        live_return=False
        pending=[(address,nonnull)]
        seen=set()
        while pending:
            pc,known=pending.pop()
            if (pc,known) in seen: continue
            seen.add((pc,known))
            budget-=1
            i=ins.get(pc)
            if i is None or budget<0: return False
            op,s=i.mnemonic,i.op_str
            # Standalone boundaries must also exclude unmodelled transfers
            # and partial definitions before discarding the incoming context.
            if strict and not (op.startswith("b.") or op in (
                    "ret", "tst", "ldrb", "and", "csel", "mvn", "orr", "ldr", "ldp", "add", "b", "cbz",
                    "cset", "bl", "tbnz", "cmp", "cbnz", "tbz", "stp", "adrp", "mov", "str")):
                return False
            reads,writes=i.regs_access()
            if any(i.reg_name(v) in ("x3","w3") for v in reads) or (op in ("cmp","cmn","tst") and re.search(r"\b[wx]3\b",s)):
                return False
            written={i.reg_name(v).replace("w","x",1) for v in writes}
            if "x3" in written: continue
            if op=="ret":
                live_return=True
                continue
            after=known-written
            if op=="mov" and (move:=re.fullmatch(r"(x\d+), (x\d+)",s)) and move[2] in known:
                after=after|{move[1]}
            if op in ("br","blr","svc"): return False
            if op in ("b","bl","cbz","cbnz","tbz","tbnz") or op.startswith("b."):
                dest=immediate(s.split(", ")[-1])
                if op in ("cbz","cbnz") and s.split(", ")[0] in known:
                    pending.append((dest if op=="cbnz" else pc+4,after))
                    continue
                if op=="bl" or dest not in ins:
                    result=prove(dest,after,chain+(address,))
                    if not result: return False
                    if op=="bl":
                        if result is overwritten: continue
                    elif result is not overwritten:
                        live_return=True
                    after=after-{f"x{j}" for j in range(19)}
                else: pending.append((dest,after))
                if op=="b": continue
            pending.append((pc+4,after))
        return overwritten if strict and not live_return else True
    known={"x0","x2"}
    if nonnull_receiver: known.add("x1")
    return bool(prove(target,frozenset(known),()))


def delegate_call(flow, method, target, closed=None, registered_spec=None, context=None):
    """Bind a runtime delegate constructor to its closed instance and original MethodDef."""
    layout=flow.layout
    tid=method["declaringType"]
    parent=flow.registration.parent(tid)
    if not (isinstance(parent,int) and layout.names[parent]==("System","MulticastDelegate")
            and layout.assembly[parent]=="mscorlib" and method["name"]==".ctor"):
        return False
    signature=[layout.descriptor(i)[1] >> 16 & 0x7fff for i,_ in layout.parameters(method,lambda i:i)]
    allocation,receiver,info=(flow.read(reg) for reg in ("x0","x1","x2"))
    binding=flow.shared.get(info.data) if info.kind in ("spec","specializedInfo") else None
    declaring=None
    if binding:
        callback=layout.methods[binding["method"]]
        if (not binding.get("classArguments") or binding.get("methodArguments") or callback["flags"]&64):
            raise Gap("unproven closed delegate target or receiver")
        declaring=ClosedReference(binding["type"],tuple(binding["classArguments"]))
        if (callback["flags"]&16 and receiver!=number(0,64) or not callback["flags"]&16 and receiver.kind!=declaring):
            raise Gap("unproven closed delegate target or receiver")
    elif info.kind not in ("methodDef","virtualInfo") or info.data not in flow.allowed:
        raise Gap("unproven runtime delegate constructor or method")
    if (method["implementationFlags"]&3!=3 or method["flags"]&0x1816!=0x1806 or signature!=[0x1c,0x18]
            or allocation.kind!="allocation" or allocation.data[0]!=(closed or tid)
            or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        raise Gap("unproven runtime delegate constructor or method")
    implicit=flow.regs.get("g3")!=number(0,64)
    if context is not None:
        if (closed!=ClosedReference(tid,context[2]) or context[1]!=method["index"] or context[3] or
                flow.regs.get("g3")!=Operand("frameworkInfo",data=context)):
            raise Gap("different registered delegate constructor context")
        implicit=False
    nonnull_receiver=receiver.text=="this" or receiver.text in flow.constructed_receivers
    if implicit and (closed or flow.targets.get(target)!=method or not unread_delegate_context(layout,target,nonnull_receiver)):
        raise Gap("unproven runtime delegate constructor context")
    callee=layout.methods[binding["method"] if binding else info.data]
    addr=binding["rva"] if binding else layout.method_address(callee)
    t=layout.types[tid]
    invokes=[m for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
             if m["name"]=="Invoke" and m["implementationFlags"]&3==3 and m["flags"]&0x56==0x46]
    def contract(m,resolve):
        return (resolve(m["returnTypeIndex"]),[k for k,_ in layout.parameters(m,resolve)])
    resolve=(lambda i:flow.registration.generic_type(i,closed)) if closed else flow.registration.kind
    virtual_targets={}
    if (info.kind=="virtualInfo" and isinstance(receiver.kind,int) and receiver.text and receiver.text==info.text
            and flow.registration.virtual_method(receiver.kind,callee["slot"])==callee):
        virtual_targets=flow.registration.projected_virtual(receiver.kind,callee,flow.allowed)
    resolve_target=(lambda i:flow.registration.generic_type(i,declaring)) if binding else flow.registration.kind
    if len(invokes)!=1: raise Gap("ambiguous delegate Invoke method")
    target_result,target_args=contract(callee,resolve_target)
    invoke_result,invoke_args=contract(invokes[0],resolve)
    if (target_result,target_args)!=(invoke_result,invoke_args):
        def compatible(source,destination):
            return source==destination or (isinstance(source,int) and isinstance(destination,int) and
                    layout.is_ref(source) and layout.is_ref(destination) and accepts(layout,source,destination))
        if (not isinstance(receiver.kind,int) or binding or len(target_args)!=len(invoke_args) or not compatible(target_result,invoke_result)
                or any(not compatible(a,b) for a,b in zip(invoke_args,target_args))):
            raise Gap("delegate signature differs from its registered target")
        # Method-group conversion must select the same overload as the native MethodInfo.
        current=receiver.kind
        seen=set()
        while isinstance(current,int):
            if current in seen: raise Gap("cyclic delegate receiver hierarchy")
            seen.add(current)
            typ=layout.types[current]
            if any(m["index"]!=callee["index"] and m["name"]==callee["name"] and m["parameterCount"]==len(target_args)
                   for m in layout.methods[typ["methodStart"]:typ["methodStart"]+typ["methodCount"]]):
                raise Gap("ambiguous method group for variant delegate")
            parent=flow.registration.parent(current)
            current=parent.definition if isinstance(parent,ClosedReference) else parent
    if (not binding and flow.targets.get(addr)!=callee
            or callee["genericContainerIndex"]>=0 or bool(callee["flags"]&64)!=bool(virtual_targets)
            or (info.kind=="virtualInfo" and not virtual_targets) or callee["name"].startswith(".")):
        raise Gap("delegate Invoke or target differs from the registered method")
    if callee["flags"]&16:
        if receiver!=number(0,64): raise Gap("static delegate has a bound receiver")
        obj=qualified(layout,declaring if binding else callee["declaringType"])
    else: obj=as_value(layout,receiver,receiver.kind if binding else callee["declaringType"])
    flow.include_reference(closed or tid)
    name=binding["emittedName"] if binding else cs_name(callee["name"])
    value=flow.local(closed or tid,f"new {qualified(layout,closed or tid)}({obj}.{name})")
    flow.regs={k:value if v==allocation else v for k,v in flow.regs.items()}
    flow.frame.slots={k:value if v==allocation else v for k,v in flow.frame.slots.items()}
    proof=dict(pc=flow.pc,method=method["index"],target=target,delegateMethod=callee["index"],delegateTarget=addr)
    if binding: proof["delegateSpecialization"]=name
    if context is not None: proof["contextMethodSpec"]=context[0]
    if virtual_targets: proof.update(virtualDelegateSlot=callee["slot"],virtualDelegateImplementations=virtual_targets)
    if implicit: proof["unobservedMethodInfo"]=True
    if registered_spec is not None: proof["registeredConstructorSpec"]=registered_spec
    flow.calls.append(proof)
    flow.clobber()
    return True


def supported_base(layout, method, parent):
    if not method or method["name"]!=".ctor" or method["parameterCount"] or method["flags"] & 16:
        return False
    owner = method["declaringType"]
    if parent=="object":
        return (layout.assembly[owner]=="mscorlib" and layout.names[owner]==("System","Object")
                and exact_body(layout,layout.method_address(method))==bytes.fromhex("c0035fd6"))
    return (parent==owner and layout.assembly[owner]=="UnityEngine.CoreModule"
            and layout.names[owner]==("UnityEngine","MonoBehaviour"))


def plain_base_prefix(flow):
    """Moving the verified empty System.Object constructor cannot reorder observable effects."""
    if getattr(flow,"empty_generic_base",False) or getattr(flow,"empty_concrete_base",False): return True
    parent=flow.registration.parent(flow.method["declaringType"])
    if isinstance(parent,int) and flow.registration.parent(parent)=="object" and flow.has_static_ctor(parent) is None:
        t=flow.layout.types[parent]
        empty=[m for m in flow.layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
               if m["name"]==".ctor" and not m["parameterCount"] and m["index"] in flow.allowed]
        if len(empty)==1:
            address=flow.layout.method_address(empty[0])
            from .player_enumerators import operations
            ops=operations(flow,address)
            if (len(ops)==2 and ops[0]==("mov","x1, xzr") and ops[1][0]=="b"
                    and supported_base(flow.layout,flow.targets.get(immediate(ops[1][1])),"object")
                    and ("b",f"#{address:#x}") in flow.ins.values()): return True
    if parent!="object":
        return False
    return any(op in ("b","bl") and supported_base(flow.layout,flow.targets.get(immediate(s)),"object")
               for op,s in flow.ins.values())


def collection_call(flow, target, method, owner, spec):
    """Construct a registered closed CLR collection or a selected generic Player class."""
    layout = flow.layout
    if (method["name"]!=".ctor" or method["flags"]&0x17!=6
            or method["index"] not in flow.allowed and (layout.assembly[owner.definition],*layout.names[owner.definition]) not in (
                ("mscorlib","System.Collections.Generic","List`1"),("mscorlib","System.Collections.Generic","Dictionary`2"),
                ("mscorlib","System.Collections.Generic","Queue`1"),("mscorlib","System.Collections.Generic","Stack`1"),
                ("System.Core","System.Collections.Generic","HashSet`1"))):
        return False
    argument=""
    if method["parameterCount"]:
        if method["parameterCount"]!=1: return False
        (parameter,_),=layout.parameters(method,lambda i:flow.registration.generic_type(i,owner))
        host=(layout.assembly[owner.definition],*layout.names[owner.definition])
        source=flow.read("w1" if parameter=="int" else "x1")
        if parameter == "int" and host in (
                ("mscorlib", "System.Collections.Generic", "List`1"),
                ("mscorlib", "System.Collections.Generic", "Dictionary`2"),
                ("mscorlib", "System.Collections.Generic", "Queue`1"),
                ("mscorlib", "System.Collections.Generic", "Stack`1"),
        ):
            argument=as_value(layout,source,"int")
        elif (not isinstance(parameter,ClosedReference) or layout.assembly[parameter.definition]!="mscorlib" or
              parameter.arguments!=owner.arguments[:1]): return False
        elif host==("mscorlib","System.Collections.Generic","List`1") and layout.names[parameter.definition]==("System.Collections.Generic","IEnumerable`1"):
            element,=owner.arguments
            vector=element+"[]" if element in VECTOR_ELEMENTS else ReferenceVector(element)
            if source.kind not in (owner,vector): raise Gap("unproven collection source for list constructor")
            argument=source.text
        elif (host in (("System.Core","System.Collections.Generic","HashSet`1"),
                           ("mscorlib","System.Collections.Generic","Dictionary`2")) and
              layout.names[parameter.definition]==("System.Collections.Generic","IEqualityComparer`1")):
            if source.kind=="bits" and source.data==0:
                argument=f"({qualified(layout,parameter)})null"
            elif source.kind==parameter:
                argument=source.text
            elif flow.registration.comparer_methods(source.kind,parameter,flow.allowed):
                argument=source.text
            else:
                raise Gap("unproven closed comparer implementation")
        else: return False
    allocated = flow.read("x0")
    if allocated.kind!="allocation" or allocated.data[0]!=owner:
        raise Gap("generic constructor has no matching closed allocation")
    if any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh):
        raise Gap("generic constructor has an unresolved exception landing pad")
    flow.include_reference(owner)
    value = flow.local(owner,"new "+qualified(layout,owner)+"("+argument+")")
    flow.regs = {k:(value if v==allocated else v) for k,v in flow.regs.items()}
    flow.frame.slots = {k:(value if v==allocated else v) for k,v in flow.frame.slots.items()}
    binding=dict(contextMethodSpec=spec) if target is None else dict(methodSpec=spec,target=target)
    flow.calls.append(dict(pc=flow.pc,method=method["index"],**binding))
    flow.clobber()
    return True


def prebase_static_result(flow, owner, argument_count, result, expression):
    """Keep a selected static call with constant arguments in its initializer slot."""
    if (flow.method["name"] != ".ctor" or flow.base_call is not None or hasattr(flow, "blocks")
            or not flow.layout.is_ref(result.kind)
            or any(flow.regs.get(f"g{i}", Operand("unknown")).kind != "bits" for i in range(argument_count))):
        return
    constructor = flow.has_static_ctor(owner)
    if constructor is not None and constructor in flow.allowed:
        declared_type = qualified(flow.layout, owner)
        initialize = ("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor("
                      f"typeof({declared_type}).TypeHandle);")
        if flow.lines[-2:-1] == [initialize]:
            # The generated type declares an explicit .cctor, which the static call triggers.
            del flow.lines[-2]
    flow.prebase_initializer_values.add((result.text, expression))


def initializers(flow, *, prefix=None):
    """Emit pre-base writes as field initializers only when every effect and its order match."""
    layout, owner = flow.layout, flow.method["declaringType"]
    if prefix is None:
        if flow.lines[-1:] != ["return;"]:
            raise Gap("unproven end of pre-base field initialization")
        prefix = flow.lines[:-1]
    if not prefix:
        return {}
    t = layout.types[owner]
    declared = layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
    if sum(m["name"]==".ctor" for m in declared)!=1:
        raise Gap("multiple constructor paths require explicit initialization ordering")
    own_fields=range(t["fieldStart"],t["fieldStart"]+t["fieldCount"])
    fields = {storage_name(layout.fields[idx]["name"]):idx for idx in flow.fields if idx in own_fields}
    values, result = {}, {}
    highest_field = last_evaluation = -1
    array_elements = {}
    literal_pattern = r'null|true|false|string\.Empty|-?[0-9]+(?:u|L|UL)?|"(?:[^"\\]|\\.)*"'
    float_literal = r'global::System\.BitConverter\.Int32BitsToSingle\(unchecked\(\(int\)(?:0x[0-9a-f]+|[0-9]+)u\)\)'
    array_type = "(?:"+"|".join(sorted(VECTOR_ELEMENTS))+")"
    for line in prefix:
        local = re.fullmatch(r".+ (nativeValue[0-9]+) = (.+);", line)
        if local and (re.fullmatch(r"new (?:.+\((?:[0-9]+|"+float_literal+r")?\)|"+array_type+r"\[[0-9]+\])", local[2])
                      or local.groups() in getattr(flow, "prebase_initializer_values", ())):
            if values:
                raise Gap("interleaved evaluations before the base constructor")
            values[local[1]]=local[2]
            continue
        element = re.fullmatch(r"(nativeValue[0-9]+)\[([0-9]+)\] = (.+);",line)
        if element and element[1] in values and re.fullmatch(literal_pattern,element[3]):
            allocation = re.fullmatch(r"new ("+array_type+r")\[([0-9]+)\]",values[element[1]])
            if not allocation: raise Gap("element store before a different allocation")
            elements=array_elements.setdefault(element[1],[])
            if int(element[2])!=len(elements) or len(elements)>=int(allocation[2]):
                raise Gap("unordered or out-of-range pre-base array stores")
            elements.append(element[3])
            continue
        write = re.fullmatch(r"this\.(@?[\w]+) = (.+);",line)
        if not write or write[1] not in fields:
            raise Gap("unproven field initializer order")
        index=fields[write[1]]
        if index in result or index<=last_evaluation:
            raise Gap("unproven field initializer order")
        value = write[2]
        if value in values:
            if index<=highest_field: raise Gap("unproven order across a field initializer evaluation")
            last_evaluation=index
            elements=array_elements.pop(value,None)
            value=values.pop(value)
            if elements:
                if int(value[value.index("[")+1:-1])!=len(elements):
                    raise Gap("incomplete pre-base array initializer")
                value+=" { "+", ".join(elements)+" }"
        elif (index,value) in getattr(flow,"constant_aggregate_initializers",()) and not values:
            pass
        elif values or not re.fullmatch(literal_pattern + "|" + float_literal,value):
            if values or not re.fullmatch(r"\(global::[\w@.]+\)\(-?[0-9]+(?:u|L|UL)?\)",value):
                raise Gap("unsupported pre-base initializer expression")
            field=layout.fields[fields[write[1]]]
            kind=layout.kind(field["typeIndex"])
            if (not isinstance(kind,int) or not layout.bits[kind]&2 or
                    not re.fullmatch(r"\("+re.escape(qualified(layout,kind))+r"\)\(-?[0-9]+(?:u|L|UL)?\)",value)):
                raise Gap("unsupported pre-base initializer expression")
        # Adjacent constant writes to distinct fields commute before the base call.
        highest_field=max(highest_field,index)
        result[index]=value
    if values:
        raise Gap("unused pre-base constructor evaluation")
    return result
