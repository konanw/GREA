"""Recognize a v29 interface lookup with its fallback and vtable tail invocation."""

import json
import re

from .components import cs_name, encoded_slot, immediate, qualified
from .layout import ClosedReference, Gap, OutStruct
from .lowering import reg_key, reg_width
from .player_calls import Operand, accepts, as_value, native_width, reference_argument, result_type


FRAMEWORK_SLOTS={
    ("System","IDisposable","Dispose"):("void",()),
    ("System","IAsyncResult","get_AsyncState"):("object",()),
    ("System.Collections","IDictionary","get_Item"):("object",("object",)),
    ("System.Collections","IDictionary","get_Keys"):("global::System.Collections.ICollection",()),
    ("System.Collections","IEnumerable","GetEnumerator"):("global::System.Collections.IEnumerator",()),
    ("System.Collections","IEnumerator","MoveNext"):("bool",()),
    ("System.Collections","IEnumerator","get_Current"):("object",()),
}


def framework_slot(flow,iface,method):
    layout=flow.layout
    expected=FRAMEWORK_SLOTS.get((*layout.names[iface],method["name"]))
    if expected is None or layout.assembly[iface]!="mscorlib": return False
    return expected==(qualified(layout,flow.registration.kind(method["returnTypeIndex"])),
                      tuple(qualified(layout,k) for k,_ in layout.parameters(method,flow.registration.kind)))


def generic_lookup(flow,table,context_reg):
    """Prove a MethodSpec-supplied interface class and slot through both lookup paths."""
    pc,reg=flow.pc,flow.registration
    at=lambda i:flow.ins.get(pc+i*4,("",""))
    info=flow.read(context_reg)
    if info.kind!="spec" or "genericVirtualInvokeData" not in flow.helpers: return
    mid,owner_args,method_args=reg.specification(info.data)
    declaration=flow.layout.methods[mid]
    iface,slot=declaration["declaringType"],declaration["slot"]
    receiver=table.data
    if (owner_args!=-1 or not reg.instance_arguments(method_args) or declaration["genericContainerIndex"]<0 or
            declaration["flags"]&0x457!=0x446 or not 0<=slot<65535 or not flow.layout.types[iface]["flags"]&32 or
            flow.read("x1")!=Operand("class",data=iface) or not accepts(flow.layout,receiver.kind,iface)):
        raise Gap("unproven generic interface declaration or class")
    fixed={2:("cbz",f"x9, #{pc+44:#x}"),3:("ldr","x10, [x8, #0xb0]"),4:("add","x10, x10, #8"),
           5:("ldur","x11, [x10, #-8]"),6:("cmp","x11, x1"),8:("subs","x9, x9, #1"),
           9:("add","x10, x10, #0x10"),10:("b.ne",f"#{pc+20:#x}"),12:("bl",f"#{flow.helpers['interfaceLookup']:#x}")}
    if any(at(i)!=op for i,op in fixed.items()) or at(7)[0]!="b.eq" or at(13)[0]!="b":
        raise Gap("unproven generic interface-offset search")
    move=re.fullmatch(r"x0, (x(?:19|2[0-8]))",at(11)[1])
    if at(11)[0]!="mov" or not move or flow.read(move[1])!=receiver: raise Gap("unproven generic interface receiver")
    fast,join=immediate(at(7)[1]),immediate(at(13)[1])
    if not pc+52<fast or join!=fast+16 or join+16>=flow.end: raise Gap("unproven generic interface lookup join")
    expected=[("ldr","w9, [x10]"),("add","w9, w9, w2"),("add","x8, x8, w9, sxtw #4"),("add","x0, x8, #0x138"),
              ("ldr","x0, [x0, #8]"),("mov","x2, sp"),("mov","x1, "+context_reg),
              ("bl",f"#{flow.helpers['genericVirtualInvokeData']:#x}")]
    if any(flow.ins.get(fast+4*i)!=op for i,op in enumerate(expected)):
        raise Gap("generic interface invoke data differs from the slot and instantiation")
    if any(lo<join+16 and pc<hi for lo,hi,_,_ in flow.eh) or not flow.frame.sp<=-16:
        raise Gap("unproven generic interface exception or result storage")
    identity=(iface,slot,mid,receiver.kind,("methodSpec",info.data))
    flow.frame.store(flow.frame.sp,8,Operand("interfaceCode",receiver.text,data=identity))
    flow.frame.store(flow.frame.sp+8,8,Operand("interfaceInfo",receiver.text,data=identity))
    flow.clobber()
    return join+16


def scheduled_static_loads(flow, pc):
    first, second, third = (flow.ins.get(pc + offset, ("", "")) for offset in (4, 8, 12))
    pair = re.fullmatch(r"(x(?:19|2[0-8])), (x(?:19|2[0-8])), \[(x[0-9]+), (#[0-9a-fx]+)\]", first[1])
    interface = re.fullmatch(r"x1, \[(x[0-9]+)\]", second[1])
    if first[0] == "ldp" and second[0] == "ldr" and pair and interface:
        a, b, base, displacement = pair.groups()
        if interface[1] not in (a, b) and a != b:
            source = flow.regs.get(reg_key(base))
            if source and source.kind == "static":
                offset = immediate(displacement)
                return 4, [(a, source, offset), (b, source, offset + 8)]
    if first[0] == second[0] == "ldr" and third[0] == "cbz":
        loads = [re.fullmatch(r"(x(?:19|2[0-8])), \[(x[0-9]+), (#[0-9a-fx]+)\]", operand)
                 for _, operand in (first, second)]
        if all(loads):
            a, base, first_offset = loads[0].groups()
            b, second_base, second_offset = loads[1].groups()
            source = flow.regs.get(reg_key(base))
            if a != b and base == second_base and base not in (a, b) and source and source.kind == "static":
                return 8, [(a, source, immediate(first_offset)), (b, source, immediate(second_offset))]
    return 0, []


def lookup(flow):
    """Prove both the interface-offset table search and GetInterfaceInvokeData fallback."""
    pc,layout=flow.pc,flow.layout
    at=lambda n:flow.ins.get(pc+4*n,("",""))
    table=flow.regs.get("g8")
    if not table or table.kind!="interfaceVtable":
        return
    saved_difference=None
    context=re.fullmatch(r"w2, \[(x(?:19|2[0-8])), #0x50\]",at(1)[1])
    if at(1)[0]=="ldrh" and context:
        return generic_lookup(flow,table,context[1])
    preloaded, saved_loads = scheduled_static_loads(flow, pc)
    pc += preloaded
    if at(1)[0]=="ldr" and (source:=re.fullmatch(r"x1, \[(x\d+)\]",at(1)[1])):
        klass=flow.loaded(flow.read(source[1]),0,"x1",8)
        # LLVM can schedule a callee-saved GOT load between the interface and the loop.
        preload=re.fullmatch(r"(x(?:19|2[0-8])), \[\1, #(0x[\da-f]+|\d+)\]",at(2)[1])
        if preload and at(2)[0]=="ldr" and at(3)[0]=="cbz":
            base=flow.read(preload[1])
            if base.kind!="page": return
            flow.regs[reg_key(preload[1])]=flow.loaded(base,int(preload[2],0),preload[1],8)
            pc+=4
    elif (at(1)[0]=="ldr" and (literal:=re.fullmatch(r"(x(?:19|2[0-8])), \[(x\d+)\]",at(1)[1])) and
          at(2)[0]=="cbz" and flow.read(literal[2]).kind=="slot"):
        klass=flow.read("x1")
        flow.regs[reg_key(literal[1])]=flow.loaded(flow.read(literal[2]),0,literal[1],8)
    elif (at(1)[0] == "ldr" and at(2)[0] == "cbz"
          and (preload := re.fullmatch(r"(x(?:19|2[0-8])), \[\1, #(0x[\da-f]+|\d+)\]", at(1)[1]))):
        klass = flow.read("x1")
        page = flow.read(preload[1])
        if page.kind != "page":
            return
        saved_loads.append((preload[1], page, int(preload[2], 0)))
    elif (at(1)[0]=="sub" and at(2)[0]=="cbz" and
          (saved_difference:=re.fullmatch(r"(w(?:19|2[0-8])), w10, (w(?:19|2[0-8]))",at(1)[1]))):
        klass=flow.read("x1")
    elif at(1)[0]=="cbz":
        klass=flow.read("x1")
        pc-=4
    else:
        return
    iface=klass.data
    definition=iface.definition if isinstance(iface,ClosedReference) else iface
    if (klass.kind!="class" or not isinstance(definition,int) or not layout.types[definition]["flags"] & 32 or
            isinstance(iface,ClosedReference) and table.data.kind!=iface):
        return
    if at(2)!=("cbz",f"x9, #{pc+44:#x}"):
        return
    fixed={3:("ldr","x10, [x8, #0xb0]"),4:("add","x10, x10, #8"),5:("ldur","x11, [x10, #-8]"),
           6:("cmp","x11, x1"),8:("subs","x9, x9, #1"),9:("add","x10, x10, #0x10"),
           10:("b.ne",f"#{pc+20:#x}"),13:("bl",f"#{flow.helpers['interfaceLookup']:#x}")}
    if any(at(i)!=op for i,op in fixed.items()) or at(7)[0]!="b.eq" or at(14)[0]!="b":
        return
    moves=dict(args.split(", ") for op,args in (at(11),at(12)) if op=="mov")
    if moves.keys()!={"x0","w2"} or not re.fullmatch(r"x[0-9]+",moves["x0"]) or flow.read(moves["x0"])!=table.data:
        raise Gap("interface fallback receiver differs from its vtable")
    slot=0 if moves["w2"]=="wzr" else immediate(moves["w2"])
    fast,join=immediate(at(7)[1]),immediate(at(14)[1])
    if not pc+56 < fast < join < flow.end or not 0<=slot<65536:
        raise Gap("unproven interface lookup join")
    fast_ops=[flow.ins[i] for i in range(fast,join,4)]
    expected=([("ldr","w9, [x10]"),("add",f"w9, w9, #{slot:#x}" if slot>=10 else f"w9, w9, #{slot}"),
               ("add","x8, x8, w9, sxtw #4")] if slot else
              [("ldrsw","x9, [x10]"),("add","x8, x8, x9, lsl #4")])
    if fast_ops!=[*expected,("add","x0, x8, #0x138")]:
        raise Gap("interface fast and slow slots differ")
    receiver=table.data
    identity=slot_identity(flow, iface, slot, receiver)
    if saved_difference:
        destination, subtractor=saved_difference.groups()
        if destination[1:]==moves["x0"][1:]:
            raise Gap("scheduled arithmetic overwrites the interface receiver")
        from .player_blocks import word
        length=word(flow,flow.read("w10"),32)
        consumed=word(flow,flow.read(subtractor),32)
        flow.regs[reg_key(destination)]=flow.local("uint",f"unchecked({length} - {consumed})")
    for register, address, offset in saved_loads:
        if moves["x0"] == register:
            raise Gap("scheduled load pair overwrites the interface receiver")
        flow.regs[reg_key(register)] = flow.loaded(address, offset, register, 8)
    flow.clobber()
    flow.regs["g0"]=Operand("interfaceSlot",receiver.text,data=identity)
    return join


def slot_identity(flow, iface, slot, receiver):
    layout = flow.layout
    definition = iface.definition if isinstance(iface, ClosedReference) else iface
    owner=layout.types[definition]
    declarations=[m for m in layout.methods[owner["methodStart"]:owner["methodStart"]+owner["methodCount"]]
                  if m["slot"]==slot and m["flags"] & 1024]
    if len(declarations)!=1:
        raise Gap("ambiguous interface slot")
    declaration=declarations[0]
    identity=(iface,slot,declaration["index"],receiver.kind)
    if not isinstance(iface,ClosedReference) and declaration["index"] not in flow.allowed and not framework_slot(flow,iface,declaration):
        kind = receiver.kind
        closed = getattr(flow, "closed_instance", None)
        context_types = (*flow.generic_arguments, *(closed.arguments if closed else ()))
        closed_leaf = (isinstance(kind, int) and kind in context_types
                       and layout.is_ref(kind) and not layout.types[kind]["flags"] & (32 | 128)
                       and layout.types[kind]["genericContainerIndex"] < 0
                       and not flow.registration.nongeneric_children.get(kind)
                       and not flow.registration.generic_base_children.get(kind)
                       and accepts(layout, kind, iface))
        if receiver.data!=("exactType",kind) and not closed_leaf:
            raise Gap(f"unselected interface TypeDef {iface} slot {slot}")
        target=flow.registration.interface_target(receiver.kind,iface,slot)
        method=layout.methods[target]
        parameters=lambda m: tuple(k for k,_ in layout.parameters(m,flow.registration.kind))
        if (target not in flow.allowed or method["declaringType"]!=receiver.kind or method["flags"]&0x417!=6
                or method["name"]!=declaration["name"] or parameters(method)!=parameters(declaration)
                or flow.registration.kind(method["returnTypeIndex"])!=flow.registration.kind(declaration["returnTypeIndex"])):
            raise Gap("unselected concrete implementation for exact interface receiver")
        identity+= (target,)
    return identity


def conditional_lookup(flow):
    """Prove two interface lookups with separate slots and common native tails."""
    from .player_blocks import word

    table, klass = (flow.regs.get(reg) for reg in ("g8", "g1"))
    lookup_helper = flow.helpers.get("interfaceLookup")
    if not table or table.kind != "interfaceVtable" or not klass or klass.kind != "class" or not lookup_helper:
        return None
    if not isinstance(klass.data, int) or not flow.layout.types[klass.data]["flags"] & 32:
        return None
    receiver = table.data
    pc, ins = flow.pc, flow.ins
    op, operands = ins.get(pc + 4, ("", ""))
    select = re.fullmatch(r"(w\d+), #(0x[\da-f]+)", operands)
    if op != "cbz" or not select or select[1] == "w9":
        return None

    def follow_branch(address):
        op, operands = ins.get(address, ("", ""))
        return immediate(operands) if op == "b" else address

    def arm(start):
        def at(index):
            return ins.get(start + 4 * index, ("", ""))

        fallback = start + 36
        expected = {0: ("cbz", f"w9, #{fallback:#x}"), 1: ("ldr", "x10, [x8, #0xb0]"),
                    2: ("add", "x10, x10, #8"), 3: ("ldur", "x11, [x10, #-8]"),
                    4: ("cmp", "x11, x1"), 6: ("subs", "x9, x9, #1"),
                    7: ("add", "x10, x10, #0x10"), 8: ("b.ne", f"#{start + 12:#x}")}
        if any(at(i) != instruction for i, instruction in expected.items()) or at(5)[0] != "b.eq":
            return None
        slot_number = re.fullmatch(r"w2, #(0x[\da-f]+|\d+)", at(9)[1])
        if at(9)[0] != "mov" or not slot_number:
            return None
        slot = int(slot_number[1], 0)
        slow = follow_branch(fallback + 4)
        move, argument = ins.get(slow, ("", ""))
        source = re.fullmatch(r"x0, (x(?:19|2[0-8]))", argument)
        if (move != "mov" or not source or flow.read(source[1]) != receiver
                or ins.get(slow + 4) != ("bl", f"#{lookup_helper:#x}")
                or ins.get(slow + 8, ("", ""))[0] != "b"):
            return None
        join = immediate(ins[slow + 8][1])
        fast = immediate(at(5)[1])
        last = follow_branch(fast + 8)
        if (ins.get(fast) != ("ldr", "w9, [x10]")
                or ins.get(fast + 4) != ("add", f"w9, w9, #{slot:#x}" if slot >= 10 else f"w9, w9, #{slot}")
                or ins.get(last) != ("add", "x8, x8, w9, sxtw #4")
                or ins.get(last + 4) != ("add", "x0, x8, #0x138") or last + 8 != join or join not in ins):
            return None
        if any(pc < hi and lo < join for lo, hi, _, _ in flow.eh):
            return None
        return join, slot

    fall, taken = arm(pc + 8), arm(int(select[2], 0))
    if fall is None or taken is None:
        return None
    condition = f"{word(flow, flow.read(select[1]), 32)} == 0u"
    return condition, tuple((join, Operand("interfaceSlot", receiver.text,
                                           data=slot_identity(flow, klass.data, slot, receiver)))
                            for join, slot in (taken, fall))


def invoke_generic(flow,function,receiver,declaration,spec):
    from .player_specializations import closed_argument, parameters, register_scalar
    reg,layout=flow.registration,flow.layout
    iface,slot,mid,_,_=function.data
    type_args=reg.instance_arguments(reg.specification(spec)[2])
    kinds=tuple(k for k,_ in parameters(reg,declaration,type_args))
    result=result_type(layout,declaration,type_args,reg)
    if (len(kinds)>6 or not all(layout.is_ref(k) or register_scalar(layout,k) in ("int","uint","bool","long","ulong") for k in kinds)
            or not (layout.is_ref(result) or result in ("int","uint","bool","long","ulong"))
            or flow.read("x"+str(len(kinds)+1))!=Operand("interfaceInfo",function.text,data=function.data)):
        raise Gap("unproven generic interface argument or MethodInfo")
    args=[closed_argument(reg,flow.read(("w" if register_scalar(layout,k) in ("int","uint","bool") else "x")+str(i)),k)
          for i,k in enumerate(kinds,1)]
    choices={}
    for row in flow.shared.values():
        if "methodSpec" not in row or tuple(row.get("methodArguments",()))!=type_args: continue
        owner=row["type"]
        m=layout.methods[row["method"]]
        if (m["name"]!=declaration["name"] or m["flags"]&0x457!=0x46 or layout.types[owner]["flags"]&(32|128)
                or not accepts(layout,owner,iface) or reg.interface_target(owner,iface,slot)!=m["index"]): continue
        if (tuple(k for k,_ in parameters(reg,m,type_args))!=kinds or result_type(layout,m,type_args,reg)!=result
                or owner in choices):
            raise Gap("ambiguous generic interface implementation")
        choices[owner]=row
    if not choices: raise Gap("missing selected generic interface implementation")
    reason=f"unselected runtime type at generic interface slot {slot}"
    message=f"GREA ARM64 MethodDef {flow.method['index']} at {flow.pc:#x}: {reason}"
    expression=f"throw new global::System.NotSupportedException({json.dumps(message)})"
    for owner,row in sorted(choices.items()):
        name=qualified(layout,owner)
        call=f"(({name})(object){receiver.text}).{row['emittedName']}({', '.join(args)})"
        expression=f"({receiver.text}.GetType() == typeof({name}) ? {call} : {expression})"
        flow.calls.append(dict(pc=flow.pc,interfaceMethod=mid,interfaceMethodSpec=spec,slot=slot,runtimeType=name,
                               method=row["method"],methodSpec=row["methodSpec"],target=row["rva"]))
    flow.gaps.append(dict(frontierRva=flow.pc,reason=reason))
    flow.clobber()
    flow.regs["g0"]=flow.local(result,expression)


def invoke(flow, function):
    iface,slot,mid,original,*concrete = function.data
    layout,m=flow.layout,flow.layout.methods[mid]
    receiver=flow.read("x0")
    if receiver.kind!=original or receiver.text!=function.text or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh):
        raise Gap("unproven interface invocation receiver or exception handler")
    if concrete and isinstance(concrete[0],tuple) and concrete[0][0]=="methodSpec":
        invoke_generic(flow,function,receiver,m,concrete[0][1])
        return
    if isinstance(iface,ClosedReference):
        from .player_specializations import invoke_closed_interface
        invoke_closed_interface(flow,function,receiver,m)
        return
    from .player_aggregates import indirect_argument,indirect_size
    gp,fp,args=1,0,[]
    for kind,_ in layout.parameters(m,flow.registration.kind):
        if indirect_size(flow,kind):
            args.append(indirect_argument(flow,kind,flow.read("x"+str(gp))))
            gp+=1
            continue
        if isinstance(kind,OutStruct) or isinstance(kind,str) and kind.startswith(("ref ","out ")):
            args.append(reference_argument(flow,flow.read("x"+str(gp)),kind))
            gp+=1
            continue
        if kind in ("float","double"):
            reg=("s" if kind=="float" else "d")+str(fp)
            fp+=1
        else:
            reg=("w" if native_width(layout,kind)==32 else "x")+str(gp)
            gp+=1
        args.append(as_value(layout,flow.read(reg),kind))
    if gp>=8 or fp>8 or flow.read("x"+str(gp))!=Operand("interfaceInfo",function.text,data=function.data):
        raise Gap("unproven MethodInfo at interface call")
    target=as_value(layout,receiver,original) if concrete else f"(({qualified(layout,iface)}){as_value(layout,receiver,iface)})"
    framework=framework_slot(flow,iface,m)
    if framework and m["name"]=="get_Item": expr=f"{target}[{args[0]}]"
    elif framework and m["name"].startswith("get_"): expr=f"{target}.{m['name'][4:]}"
    else: expr=f"{target}.{cs_name(m['name'])}({', '.join(args)})"
    ret=flow.registration.kind(m["returnTypeIndex"])
    flow.clobber()
    if ret=="void":
        flow.lines.append(expr+";")
    else:
        flow.regs["v0" if ret in ("float","double") else "g0"]=flow.local(ret,expr)
    if framework:
        flow.calls.append(dict(pc=flow.pc,method=mid,frameworkInterface=iface,slot=slot))
    elif concrete:
        flow.calls.append(dict(pc=flow.pc,method=concrete[0],interfaceMethod=mid,exactInterfaceType=iface,receiverType=original,slot=slot))
    else:
        flow.calls.append(dict(pc=flow.pc,interfaceMethod=mid,interfaceType=iface,slot=slot))


def tail(flow):
    pc = flow.pc
    ins = flow.ins
    def at(n):
        return ins.get(pc+4*n)
    def target(n):
        return f"#{pc+4*n:#x}"
    # LLVM compares the class's interface offsets, then uses either the
    # matching vtable entry or GetInterfaceInvokeData's slow path.
    pattern = {
        1:("ldr","x8, [x0]"), 3:("mov","x20, x0"), 4:("ldrh","w9, [x8, #0x12a]"),
        5:("ldr","x1, [x10]"), 6:("cbz","x9, "+target(15)), 7:("ldr","x10, [x8, #0xb0]"),
        8:("add","x10, x10, #8"), 9:("ldur","x11, [x10, #-8]"), 10:("cmp","x11, x1"),
        11:("b.eq",target(19)), 12:("subs","x9, x9, #1"), 13:("add","x10, x10, #0x10"),
        14:("b.ne",target(9)), 15:("mov","x0, x20"), 16:("mov","w2, wzr"),
        17:("bl",f"#{flow.helpers['interfaceLookup']:#x}"), 18:("b",target(22)),
        19:("ldrsw","x9, [x10]"), 20:("add","x8, x8, x9, lsl #4"), 21:("add","x0, x8, #0x138"),
        22:("ldp","x3, x2, [x0]"), 23:("mov","x1, x19"), 24:("ldp","x19, x30, [sp, #0x10]"),
        25:("mov","x0, x20"),26:("ldr","x20, [sp], #0x20"),27:("br","x3"),
    }
    if any(at(i)!=expected for i,expected in pattern.items()) or at(2)[0]!="ldr":
        return False
    address,tag,index = encoded_slot(flow.layout,at(0)[1],at(2)[1],"x10")
    if tag!=1 or address not in flow.guards:
        raise Gap("uninitialized interface lookup operand")
    iface = flow.layout.kind(index)
    if iface not in flow.owners or not flow.layout.types[iface]["flags"] & 32:
        raise Gap("interface declaration outside projection")
    t = flow.layout.types[iface]
    matches = [m for m in flow.layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
               if m["slot"]==0 and m["flags"] & 1024 and m["index"] in flow.allowed]
    if len(matches)!=1:
        raise Gap("no unique selected interface MethodDef for slot zero")
    m = matches[0]
    if m["parameterCount"]!=1 or flow.layout.kind(m["returnTypeIndex"])!="void" or flow.return_kind!="void":
        raise Gap("unsupported interface tail signature")
    receiver = as_value(flow.layout,flow.read("x0"),iface)
    arg = as_value(flow.layout,flow.read("x19"),next(flow.layout.parameters(m))[0])
    flow.frame.access(*at(24),flow.regs,reg_key,reg_width)
    flow.frame.access(*at(26),flow.regs,reg_key,reg_width)
    flow.lines.append(f"(({qualified(flow.layout,iface)}){receiver}).{cs_name(m['name'])}({arg});")
    flow.calls.append(dict(pc=pc+27*4, interfaceMethod=m["index"], interfaceType=iface, slot=0))
    flow.ret()
    return True


def aggregate_call(flow):
    """Interface InvokeData followed by a by-value argument of mixed field types."""
    from .components import immediate
    from .player_flow import MEMORY
    pc=flow.pc
    at=lambda i:flow.ins.get(pc+4*i)
    label=lambda i:f"#{pc+4*i:#x}"
    ops={
        0:("ldr","x8, [x21]"),2:("ldrh","w9, [x8, #0x12a]"),3:("ldr","x1, [x10]"),
        4:("cbz","x9, "+label(13)),5:("ldr","x10, [x8, #0xb0]"),6:("add","x10, x10, #8"),
        7:("ldur","x11, [x10, #-8]"),8:("cmp","x11, x1"),9:("b.eq",label(17)),
        10:("subs","x9, x9, #1"),11:("add","x10, x10, #0x10"),12:("b.ne",label(7)),
        13:("mov","x0, x21"),14:("mov","w2, wzr"),15:("bl",f"#{flow.helpers['interfaceLookup']:#x}"),
        16:("b",label(20)),17:("ldrsw","x9, [x10]"),18:("add","x8, x8, x9, lsl #4"),
        19:("add","x0, x8, #0x138"),20:("ldr","w8, [sp]"),21:("ldur","w9, [sp, #3]"),
        22:("ldr","x10, [x0]"),23:("strb","w19, [sp, #0x18]"),24:("stur","w8, [sp, #0x19]"),
        25:("str","w9, [sp, #0x1c]"),26:("stp","x20, xzr, [sp, #0x20]"),
        27:("ldr","x2, [x0, #8]"),28:("add","x1, sp, #0x18"),29:("mov","x0, x21"),30:("blr","x10"),
    }
    if any(at(i)!=v for i,v in ops.items()) or at(1)[0]!="ldr":
        return None
    match=MEMORY.fullmatch(at(1)[1])
    if not match or (match[1],match[2])!=("x10","x10"):
        raise Gap("unexpected interface slot load")
    base=flow.read("x10")
    if base.kind!="page":
        raise Gap("unresolved interface page")
    slot,tag,idx=flow.registration.slot(base.data+int(match[3] or "0",0))
    if tag!=1 or slot not in flow.guards:
        raise Gap("uninitialized aggregate interface operand")
    l=flow.layout
    iface=l.kind(idx)
    t=l.types[iface]
    methods=[m for m in l.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
             if m["slot"]==0 and m["flags"]&1024 and m["index"] in flow.allowed]
    if len(methods)!=1 or methods[0]["parameterCount"]!=1 or l.kind(methods[0]["returnTypeIndex"])!="void":
        raise Gap("unresolved aggregate interface signature")
    m=methods[0]
    kind=next(l.parameters(m))[0]
    if not isinstance(kind,int) or kind not in flow.owners or not l.bits[kind]&1:
        raise Gap("unknown by-value interface argument")
    fields=l.field_map(kind)
    if (sorted(fields)!=[0,8,16] or any(not f or l.descriptor(l.fields[f.index]["typeIndex"])[1]&7!=6 for f in fields.values())
            or l.scalar(fields[0].kind)!="byte" or fields[8].kind!="string" or fields[16].kind!="float"):
        raise Gap("managed struct disagrees with native stack stores")
    for off in (0,3):
        pad=flow.frame.load(flow.frame.sp+off,4)
        if pad.kind!="bits" or pad.data:
            raise Gap("unproven aggregate padding")
    expressions=[as_value(l,flow.read("w19"),fields[0].kind),as_value(l,flow.read("x20"),"string"),"0f"]
    init=", ".join(cs_name(l.fields[f.index]["name"])+" = "+value for f,value in zip([fields[k] for k in (0,8,16)],expressions))
    receiver=as_value(l,flow.read("x21"),iface)
    flow.lines.append(f"(({qualified(l,iface)}){receiver}).{cs_name(m['name'])}(new {qualified(l,kind)} {{ {init} }});")
    flow.calls.append(dict(pc=pc+120,interfaceMethod=m["index"],interfaceType=iface,slot=0))
    flow.clobber()
    flow.frame.slots={k:v for k,v in flow.frame.slots.items() if k[0]>=flow.frame.sp+0x30}
    return pc+124


def enum_switch(flow,depth):
    """Recover a bounded byte jump table and its extra equality case from ELF rodata."""
    from .components import immediate
    pc=flow.pc
    at=lambda i:flow.ins.get(pc+4*i,("",""))
    ops={5:"adr",6:"ldrb",7:"add",8:"br"}
    if (at(1)[0]!="cmp" or not at(1)[1].startswith("w9, #") or at(2)[0]!="b.hi"
            or at(3)[0]!="adrp" or not at(3)[1].startswith("x10, ") or at(4)[0]!="add" or not at(4)[1].startswith("x10, x10, ")
            or any(at(i)[0]!=op for i,op in ops.items()) or not at(5)[1].startswith("x11, ")
            or at(6)[1]!="w12, [x10, x9]" or at(7)[1]!="x11, x11, x12, lsl #2" or at(8)[1]!="x11"):
        return False
    value=flow.read("w10")
    if not isinstance(value.kind,int) or not flow.layout.bits[value.kind]&2 or flow.layout.scalar(value.kind)!="byte":
        raise Gap("unproven enum switch discriminant")
    first=immediate(at(0)[1].split(", ")[2])
    count=1+immediate(at(1)[1].split(", ")[1])
    if not 0<=first<256 or not 0<count<=64 or first+count>256:
        raise Gap("unsupported switch range")
    rodata=immediate(at(3)[1].split(", ")[1])+immediate(at(4)[1].split(", ")[2])
    anchor=immediate(at(5)[1].split(", ")[1])
    fallback=immediate(at(2)[1])
    default_cmp=flow.ins.get(fallback,("",""))
    default_b=flow.ins.get(fallback+4,("",""))
    if not default_cmp[1].startswith("w10, #") or default_cmp[0]!="cmp" or default_b[0]!="b.ne":
        raise Gap("unsupported switch default block")
    extra=immediate(default_cmp[1].split(", ")[1])
    default=immediate(default_b[1])
    destinations={}
    for i in range(count):
        byte=flow.layout.elf.constant(rodata+i,1)
        if byte is None:
            raise Gap("switch table lacks readonly identity")
        dest=anchor+4*byte
        if dest==fallback:
            dest=default
        if dest!=default:
            destinations.setdefault(dest,[]).append(first+i)
    if not 0<=extra<256 or first<=extra<first+count:
        raise Gap("overlapping switch cases")
    destinations.setdefault(fallback+8,[]).append(extra)
    arms = [*destinations.items(),(default,[])]
    if any(not pc+32<dest<flow.end for dest,_ in arms):
        raise Gap("switch target outside function")
    regs,stack,outer=flow.regs.copy(),flow.frame.copy(),flow.lines
    guards = flow.guards.copy()
    outer.extend([f"switch ((byte){value.text})","{"])
    for dest,cases in arms:
        for c in cases:
            outer.append(f"    case {c}:")
        if not cases:
            outer.append("    default:")
        flow.regs,flow.frame,flow.lines=regs.copy(),stack.copy(),[]
        flow.guards=guards.copy()
        for key in ("g9","g10","g11","g12"):
            flow.regs.pop(key,None)
        try:
            if not flow.region(dest,flow.end,depth+1):
                raise Gap("unterminated switch arm")
        except Gap as exc:
            flow.stop(exc)
        finally:
            arm=flow.lines
            flow.lines=outer
        outer.extend(["    {",*("        "+s for s in arm),"    }"])
    outer.append("}")
    return True
