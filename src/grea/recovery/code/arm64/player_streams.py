"""Recover the successful bounded FileStream read path, including Close and Dispose."""

import json

from .components import encoded_slot, immediate, literal
from .layout import Gap
from .lowering import reg_key, reg_width
from .player_calls import as_value, number


def open_error(flow,path,normal_return):
    """Bind the stream constructor's own landing to the by-ref diagnostic and null return."""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .player_eh import plt_name
    sites=[s for s in flow.eh if s[0]<=flow.pc<s[1] and s[3]]
    if len(sites)!=1: return
    pad=sites[0][2]
    at=lambda i:flow.ins.get(pad+4*i,("",""))
    dest=lambda i:f"#{pad+i*4:#x}"
    expected={0:("mov","x24, x1"),1:("mov","x22, x0"),2:("cmp","w24, #1"),3:("b.ne",dest(49)),
              4:("mov","x0, x22"),6:("mov","x21, x0"),10:("ldr","x8, [x21]"),11:("ldr","x1, [x8]"),
              13:("tbz","w0, #0, "+dest(39)),14:("ldr","x21, [x21]"),16:("cbz","x21, "+dest(38)),
              17:("ldr","x8, [x21]"),18:("mov","x0, x21"),19:("ldp","x9, x1, [x8, #0x168]"),
              20:("blr","x9"),21:("mov","x21, x0"),25:("mov","x22, x0"),29:("mov","x2, x0"),
              30:("mov","x0, x22"),31:("mov","x1, x20"),32:("mov","x3, x21"),33:("mov","x4, xzr"),
              35:("mov","x22, xzr"),36:("str","x0, [x19]"),37:("b",f"#{normal_return:#x}"),
              38:("bl",f"#{flow.helpers.get('nullException',0):#x}"),49:("mov","x0, x22")}
    if any(at(i)!=v for i,v in expected.items()): return
    for i,role in ((9,"resolveMetadata"),(12,"classAssignable"),(24,"resolveMetadata"),(28,"resolveMetadata")):
        if role not in flow.helpers or at(i)!=("bl",f"#{flow.helpers[role]:#x}"): return
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    for i,symbol in ((5,"__cxa_begin_catch"),(15,"__cxa_end_catch"),(50,"_Unwind_Resume")):
        if at(i)[0]!="bl" or plt_name(flow.layout.elf,decoder,immediate(at(i)[1]))!=symbol: return
    operands=[]
    for i in (7,22,26):
        if at(i)[0]!="adrp" or at(i+1)[0]!="ldr": return
        operands.append(encoded_slot(flow.layout,at(i)[1],at(i+1)[1],"x0")[1:])
    (tag,idx),first,last=operands
    if tag!=1 or first[0]!=5 or last[0]!=5 or at(34)[0]!="bl": return
    layout=flow.layout
    exception=layout.kind(idx)
    concat=flow.targets.get(immediate(at(34)[1]))
    method=flow.registration.virtual_method(exception,3)
    output=flow.read("x19")
    if (layout.assembly[exception]!="mscorlib" or layout.names[exception]!=("System","Exception") or
            method["name"]!="ToString" or method["parameterCount"] or layout.kind(method["returnTypeIndex"])!="string"
            or not concat or layout.assembly[concat["declaringType"]]!="mscorlib" or layout.names[concat["declaringType"]]!=("System","String")
            or concat["name"]!="Concat" or not concat["flags"]&16 or [k for k,_ in layout.parameters(concat)]!=["string"]*4
            or output.kind!="managedAddress" or output.data!="string" or as_value(layout,flow.read("x20"),"string")!=path):
        return
    flow.calls.extend((dict(pc=pad+80,virtualMethod=method["index"],slot=3),
                       dict(pc=pad+136,method=concat["index"],target=immediate(at(34)[1]))))
    flow.handled_sites.add(sites[0])
    prefix,suffix=(json.dumps(literal(layout,use[1])) for use in (first,last))
    return ["catch (global::System.Exception error)","{",
            f"    {output.text} = string.Concat({prefix}, {path}, {suffix}, error.ToString());","    return null;","}"]


def read_stream(flow, constructor):
    l,pc=flow.layout,flow.pc
    owner=constructor["declaringType"]
    if (l.assembly[owner]!="mscorlib" or l.names[owner]!=("System.IO","FileStream")
            or constructor["name"]!=".ctor" or flow.return_kind!="byte[]" or not constructor["flags"]&7==6):
        return False
    params=[k for k,_ in l.parameters(constructor)]
    if len(params)!=3 or params[0]!="string" or not all(isinstance(k,int) for k in params[1:]):
        return False
    if [(l.assembly[k],l.names[k]) for k in params[1:]]!=[
            ("mscorlib",("System.IO","FileMode")),("mscorlib",("System.IO","FileAccess"))]:
        return False
    allocated=flow.read("x0")
    if (allocated.kind!="allocation" or allocated.data[0]!=owner or flow.read("x21")!=allocated
            or flow.read("w2")!=number(3,32) or flow.read("w3")!=number(1,32) or flow.read("x4")!=number(0,64)):
        return False
    path=as_value(l,flow.read("x1"),"string")
    at=lambda pos:flow.ins.get(pc+4*pos,("",""))
    clean=immediate(at(36)[1]) if at(36)[0]=="b.ge" else 0
    if not pc+144 < clean < flow.end:
        return False
    begin=(clean-pc)//4
    a=lambda n:f"#{clean+4*n:#x}"
    normal={1:("ldr","x8, [x21]"),3:("ldp","x9, x1, [x8, #0x1e8]"),5:("mov","x0, x21"),6:("blr","x9"),
            7:("mov","x1, x0"),10:("cmp","w1, #0"),11:("str","w1, [sp, #0xc]"),15:("ldr","x0, [x8]"),
            16:("bl",f"#{flow.helpers['arrayNew']:#x}"),17:("ldr","x8, [x21]"),18:("mov","x22, x0"),
            19:("ldr","x9, [x8, #0x308]"),20:("ldr","x3, [x8, #0x310]"),21:("mov","x0, x21"),
            22:("mov","x1, xzr"),23:("mov","w2, wzr"),24:("blr","x9"),25:("ldr","x8, [x21]"),
            26:("ldr","w3, [sp, #0xc]"),27:("ldr","x9, [x8, #0x328]"),28:("ldr","x4, [x8, #0x330]"),
            29:("mov","x0, x21"),30:("mov","x1, x22"),31:("mov","w2, wzr"),32:("blr","x9"),
            33:("ldr","w8, [sp, #0xc]"),34:("str","w0, [sp, #8]"),35:("cmp","w0, w8")}
    if (any(at(n)!=v for n,v in normal.items()) or at(12)[0]!="b.le"
            or not pc+144 < immediate(at(12)[1]) < clean):
        return False
    tags=[]
    for i,j,reg in ((2,4,"x25"),(8,9,"x23"),(13,14,"x8")):
        if at(i)[0]!="adrp" or at(j)[0]!="ldr":
            return False
        slot,tag,idx=encoded_slot(l,at(i)[1],at(j)[1],reg)
        if slot not in flow.guards:
            raise Gap("uninitialized stream metadata operand")
        tags.append((tag,idx))
    (ti,iface),(ts,_),(ta,byte_array)=tags
    if ti!=1 or ts!=5 or ta!=1 or flow.registration.kind(byte_array)!="byte[]":
        return False
    iface=l.kind(iface)
    if l.assembly[iface]!="mscorlib" or l.names[iface]!=("System","IDisposable"):
        return False
    cleanup={0:("ldr","x8, [x21]"),1:("ldr","x1, [x8, #0x260]"),2:("ldr","x9, [x8, #0x258]"),3:("mov","x0, x21"),
             4:("blr","x9"),5:("mov","x23, xzr"),6:("mov","w24, #3"),7:("ldr","x8, [x21]"),8:("ldr","x1, [x25]"),
             9:("ldrh","w9, [x8, #0x12a]"),10:("cbz","x9, "+a(19)),11:("ldr","x10, [x8, #0xb0]"),
             12:("add","x10, x10, #8"),13:("ldur","x11, [x10, #-8]"),14:("cmp","x11, x1"),15:("b.eq",a(23)),
             16:("subs","x9, x9, #1"),17:("add","x10, x10, #0x10"),18:("b.ne",a(13)),19:("mov","x0, x21"),
             20:("mov","w2, wzr"),21:("bl",f"#{flow.helpers['interfaceLookup']:#x}"),22:("b",a(26)),
             23:("ldrsw","x9, [x10]"),24:("add","x8, x8, x9, lsl #4"),25:("add","x0, x8, #0x138"),
             26:("ldp","x8, x1, [x0]"),27:("mov","x0, x21"),28:("blr","x8"),31:("mov","x0, x22")}
    if (any(at(begin+n)!=v for n,v in cleanup.items()) or at(begin+29)[0]!="cbnz" or not at(begin+29)[1].startswith("x23, ")
            or at(begin+30)[0]!="cbz" or not at(begin+30)[1].startswith("w24, ") or at(begin+37)!=("ret","")):
        return False
    frame=flow.frame.copy()
    for n in range(32,37):
        op,s=at(begin+n)
        if op in ("ldp","ldr") and "[sp" in s:
            frame.access(op,s,{},reg_key,reg_width)
        elif op=="add" and s.startswith("sp, sp, "):
            frame.adjust(immediate(s.split(", ")[2]))
        else:
            return False
    if frame.sp!=0:
        raise Gap("stream return has an unbalanced stack")
    calls=[]
    for native,offset,name in ((pc+24,0x1e8,"get_Length"),(pc+96,0x308,"Seek"),
                               (pc+128,0x328,"Read"),(clean+16,0x258,"Close")):
        m=flow.registration.virtual_method(owner,(offset-0x138)//16)
        if m["name"]!=name or l.assembly[m["declaringType"]]!="mscorlib":
            raise Gap("stream vtable differs from the registered file API")
        calls.append(dict(pc=native,virtualMethod=m["index"],slot=m["slot"]))
    dispose=flow.registration.interface_target(owner,iface,0)
    if l.methods[dispose]["name"] not in ("Dispose","System.IDisposable.Dispose"):
        raise Gap("unexpected stream disposal")
    flow.calls.extend([dict(pc=pc,method=constructor["index"],target=l.method_address(constructor)),*calls,
                       dict(pc=clean+112,method=dispose,slot=0)])
    def frontier(address,reason):
        flow.gaps.append(dict(frontierRva=address,reason=reason))
        return json.dumps(f"GREA ARM64 MethodDef {flow.method['index']} at {address:#x}: {reason}")
    empty=frontier(immediate(at(12)[1]),"non-positive stream length")
    short=frontier(pc+148,"short stream read")
    construction=f"new global::System.IO.FileStream({path}, global::System.IO.FileMode.Open, global::System.IO.FileAccess.Read)"
    handler=open_error(flow,path,clean+31*4)
    if handler:
        flow.lines.extend(["global::System.IO.FileStream opened;","try","{",f"    opened = {construction};","}",*handler])
    exceptional=frontier(pc+24 if handler else pc,"managed stream exception handler")
    stream="opened" if handler else construction
    flow.lines.extend(["try","{",f"    using (var stream = {stream})",
                       "    {","        int length = unchecked((int)stream.Length);",
                       f"        if (length <= 0) throw new global::System.NotSupportedException({empty});",
                       "        byte[] buffer = new byte[length];","        stream.Seek(0, global::System.IO.SeekOrigin.Begin);",
                       f"        if (stream.Read(buffer, 0, length) < length) throw new global::System.NotSupportedException({short});",
                       "        stream.Close();","        return buffer;","    }","}",
                       "catch (global::System.Exception error) when (!(error is global::System.NotSupportedException))",
                       "{",f"    throw new global::System.NotSupportedException({exceptional}, error);","}"])
    return True
