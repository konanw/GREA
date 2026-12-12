"""Bind native collection enumerators to the corresponding closed CLR value types."""

import re
from capstone import Cs,CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN

from .components import exact_body,immediate,qualified
from .layout import ClosedReference, Gap, dictionary_values_member, hashset_enumerator, list_enumerator
from .player_calls import Operand
from .lowering import reg_key


TRANSFER=re.compile(r"(q\d+|[wx](?:\d+|zr)), \[(sp|x\d+)(?:, #(0x[\da-f]+|\d+))?\]")
STACK_VECTOR_PAIR=re.compile(r"(q\d+), (q\d+), \[sp(?:, #(0x[\da-f]+|\d+))?\]")


def dictionary_copy(flow,pc,source,state):
    """Track a complete returned enumerator across LLVM's interleaved vector copies and GOT loads."""
    fragments={}
    writes={}
    regs=flow.regs.copy()
    for cursor in range(pc,pc+128,4):
        if cursor!=pc and cursor in flow.blocks.labels: break
        op,text=flow.ins.get(cursor,("",""))
        match=TRANSFER.fullmatch(text)
        paired=STACK_VECTOR_PAIR.fullmatch(text)
        move=re.fullmatch(r"(x\d+), (x\d+)",text) if op=="mov" else None
        if move:
            dest,src=move.groups()
            if src in fragments or reg_key(src) not in regs: break
            regs[reg_key(dest)]=regs[reg_key(src)]
            fragments.pop(dest,None)
            continue
        if op=="adrp":
            dest,page=text.split(", ")
            regs[reg_key(dest)]=Operand("page",data=immediate(page))
            fragments.pop(dest,None)
            continue
        stack_arg=re.fullmatch(r"(x\d+), sp, #(0x[\da-f]+|\d+)",text) if op=="add" else None
        if stack_arg:
            regs[reg_key(stack_arg[1])]=Operand("stack",data=flow.frame.sp+int(stack_arg[2],0))
            fragments.pop(stack_arg[1],None)
            continue
        if match and match[2]!="sp" and op=="ldr" and match[1].startswith("x"):
            base=regs.get(reg_key(match[2]))
            if not base or base.kind not in ("page","slot") or match[2] in fragments: break
            regs[reg_key(match[1])]=flow.loaded(base,int(match[3] or "0",0),match[1],8)
            fragments.pop(match[1],None)
            continue
        if match and match[2]=="sp":
            offset=flow.frame.sp+int(match[3] or "0",0)
            reg=match[1]
            if op in ("ldr","ldur"):
                part=offset-source
                if (part,reg[0]) not in ((0,"q"),(16,"q"),(32,"x")): break
                fragments[reg]=part
                regs.pop(("v"+reg[1:]) if reg.startswith("q") else reg_key(reg),None)
                continue
            if op not in ("str","stur") or reg not in fragments: break
            stores=[(reg,offset)]
        elif paired and op=="ldp":
            offset=flow.frame.sp+int(paired[3] or "0",0)
            if offset!=source or paired[1]==paired[2]: break
            for reg,part in ((paired[1],0),(paired[2],16)):
                fragments[reg]=part
                regs.pop("v"+reg[1:],None)
            continue
        elif paired and op=="stp":
            offset=flow.frame.sp+int(paired[3] or "0",0)
            stores=[(paired[1],offset),(paired[2],offset+16)]
        else: break
        for reg,offset in stores:
            if reg not in fragments or fragments[reg] in writes: raise Gap("invalid dictionary enumerator fragments")
            part=fragments[reg]
            writes[part]=offset-part
        if len(writes)!=3: continue
        destinations=set(writes.values())
        if len(destinations)!=1 or writes.keys()!={0,16,32}: break
        dest,=destinations
        if dest<source+40 and source<dest+40: break
        owner,variable=state.data
        copied=enumerator_variable(flow,owner,"enumeratorCopy")
        flow.frame.store(dest,40,Operand("enumerator",data=(owner,copied),width=320))
        flow.lines.append(f"{copied} = {variable};")
        flow.regs=regs
        return cursor+4
    raise Gap("incomplete dictionary enumerator stack copy")


def transfer(flow,pc,op,text):
    """Copy complete 24-byte CLR values or read Current at its proven native offset."""
    if op=="ldp" and (pair:=STACK_VECTOR_PAIR.fullmatch(text)):
        source=flow.frame.sp+int(pair[3] or "0",0)
        state=flow.frame.slots.get((source,40))
        if state and state.kind=="enumerator": return dictionary_copy(flow,pc,source,state)
    if op not in ("ldr","ldur","str","stur","stp","add"): return
    if op=="add":
        match=re.fullmatch(r"(x\d+), (x\d+), #(0x[\da-f]+|\d+)",text)
        if match:
            base=flow.regs.get(reg_key(match[2]))
            field=list_field(flow,base,int(match[3],0)) if base else None
            if field:
                flow.regs[reg_key(match[1])]=Operand("listEnumeratorAddress",data=field)
                return pc+4
        return
    if op=="stp":
        reset=re.fullmatch(r"xzr, xzr, \[(x\d+), #(0x[\da-f]+|\d+)\]",text)
        if reset:
            base=flow.regs.get(reg_key(reset[1]))
            offset=int(reset[2],0)
            following=flow.ins.get(pc+4)
            tail=TRANSFER.fullmatch(following[1]) if following and following[0]=="str" else None
            if tail and (tail[1],tail[2])==("xzr",reset[1]) and int(tail[3] or "0",0)==offset+16 and pc+4 not in flow.blocks.labels:
                field=list_field(flow,base,offset) if base else None
                if field:
                    flow.lines.append(f"{field[1]} = default({qualified(flow.layout,field[0])});")
                    return pc+8
        return
    match=TRANSFER.fullmatch(text)
    if not match: return
    reg,base,disp=match.groups()
    offset=int(disp or "0",0)
    if op in ("ldr","ldur"):
        if base!="sp":
            obj=flow.regs.get(reg_key(base))
            field=list_field(flow,obj,offset-16) if obj and reg.startswith(("x","w")) else None
            if field:
                owner,variable=field
                kind=owner.arguments[-1]
                if reg[0]!=("x" if flow.layout.is_ref(kind) else "w"):
                    raise Gap("collection current load differs from its native width")
                flow.regs[reg_key(reg)]=flow.local(kind,variable+".Current")
                return pc+4
            return
        address=flow.frame.sp+offset
        for (source,size),state in flow.frame.slots.items():
            if not state or size!=40 or state.kind!="enumerator" or not source<=address<source+size: continue
            part=address-source
            if reg.startswith("q") and part in (0,16): return dictionary_copy(flow,pc,source,state)
            if reg.startswith(("w","x")) and part in (16,24):
                owner,variable=state.data
                index=(part-16)//8
                member=("Key","Value")[index]
                kind=owner.arguments[index]
                storage=flow.layout.scalar(kind) if isinstance(kind,int) and flow.layout.bits[kind]&2 else kind
                load="w0" if storage in ("int","uint") else "x0"
                if reg[0]!=load[0]: raise Gap("dictionary member load differs from its native width")
                getter,_,body=guarded_method(flow,"KeyValuePair`2","get_"+member,owner.arguments)
                pair=ClosedReference(getter["declaringType"],owner.arguments)
                instruction=load+(", [x0]" if index==0 else ", [x0, #8]")
                if (flow.registration.generic_type(getter["returnTypeIndex"],pair)!=kind or
                        operations(flow,body)!=[("ldr",instruction),("ret","")]):
                    raise Gap("unproven dictionary pair member")
                flow.regs[reg_key(reg)]=flow.local(kind,variable+".Current."+member)
                return pc+4
        head=flow.frame.slots.get((address,24))
        if reg.startswith("q") and head and head.kind=="listEnumerator":
            next_op,next_text=flow.ins.get(pc+4,("",""))
            tail=TRANSFER.fullmatch(next_text)
            if (next_op not in ("ldr","ldur") or not tail or tail[2]!="sp" or not tail[1].startswith("x") or
                    int(tail[3] or "0",0)!=offset+16 or pc+4 in flow.blocks.labels):
                raise Gap("partial list enumerator load")
            owner,source=head.data
            snapshot=enumerator_variable(flow,owner,"enumeratorCopy")
            flow.lines.append(f"{snapshot} = {source};")
            flow.regs["v"+reg[1:]]=Operand("enumeratorHead",data=(owner,snapshot),width=128)
            flow.regs[reg_key(tail[1])]=Operand("enumeratorTail",data=(owner,snapshot))
            return pc+8
        head=flow.frame.slots.get((address-16,24))
        if reg.startswith(("x","w")) and head and head.kind=="listEnumerator":
            owner,variable=head.data
            kind=owner.arguments[-1]
            if reg[0]!=("x" if flow.layout.is_ref(kind) else "w"):
                raise Gap("collection current load differs from its native width")
            flow.regs[reg_key(reg)]=flow.local(kind,variable+".Current")
            return pc+4
        return
    source=flow.regs.get("v"+reg[1:] if reg.startswith("q") else reg_key(reg))
    if not source or source.kind not in ("enumeratorHead","enumeratorTail"): return
    next_op,next_text=flow.ins.get(pc+4,("",""))
    second=TRANSFER.fullmatch(next_text)
    end=pc+8
    spill=None
    if (base=="sp" and second and second[2]=="sp" and second[1].startswith("q")
            and next_op in ("str","stur") and pc+4 not in flow.blocks.labels):
        value=flow.regs.get("v"+second[1][1:])
        if value and value.kind=="bits" and value.width==128:
            spill=(int(second[3] or "0",0),value)
            next_op,next_text=flow.ins.get(end,("",""))
            second=TRANSFER.fullmatch(next_text)
            end+=4
    if next_op not in ("str","stur") or not second or second[2]!=base or end-4 in flow.blocks.labels:
        raise Gap("partial list enumerator store")
    head_first=source.kind=="enumeratorHead"
    other=flow.regs.get("v"+second[1][1:] if second[1].startswith("q") else reg_key(second[1]))
    tail_offset=int(second[3] or "0",0)
    if (not other or other.data!=source.data or other.kind!=("enumeratorTail" if head_first else "enumeratorHead") or
            tail_offset-offset!=(16 if head_first else -16)):
        raise Gap("list enumerator store uses different native fragments")
    start=min(offset,tail_offset)
    owner,snapshot=source.data
    if base=="sp":
        if spill:
            address,value=spill
            if address<start+24 and start<address+16: raise Gap("interleaved spill overlaps list enumerator")
            flow.frame.store(flow.frame.sp+address,16,value)
        variable=enumerator_variable(flow,owner,"enumeratorStorage")
        flow.frame.store(flow.frame.sp+start,24,Operand("listEnumerator",data=(owner,variable),width=192))
    else:
        field=list_field(flow,flow.read(base),start)
        if not field or field[0]!=owner: raise Gap("list enumerator store differs from its declared field")
        variable=field[1]
    flow.lines.append(f"{variable} = {snapshot};")
    return end


def guarded_method(flow, owner, name, arguments):
    l,reg=flow.layout,flow.registration
    matches=[]
    for slot in flow.guards:
        if not isinstance(slot,int): continue
        word=l.elf.u64(slot)
        if word>>29!=6: continue
        idx=(word&0x1fffffff)>>1
        mid,cls,method_args=reg.specification(idx)
        m=l.methods[mid]
        if (l.assembly[m["declaringType"]]!="mscorlib" or l.names[m["declaringType"]]!=("System.Collections.Generic",owner)
                or m["name"]!=name or method_args!=-1 or reg.instance_arguments(cls)!=arguments): continue
        addresses=[]
        for address in reg.implementations(mid):
            try: reg.generic_call(idx,address)
            except Gap: continue
            addresses.append(address)
        if len(addresses)==1: matches.append((m,idx,addresses[0]))
    if len(matches)!=1: raise Gap("missing unique closed collection accessor "+name)
    return matches[0]


def operations(flow,address):
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    return [(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(flow.layout,address),address)]


def bound_return(flow,method,owner):
    reg,l=flow.registration,flow.layout
    index=method["returnTypeIndex"]
    _,flags=l.descriptor(index)
    if flags>>16&255!=0x15 or flags&0x7f000000: raise Gap("unproven generic value result")
    klass=l.elf.pointer(l.elf.pointer(l.type_ptrs+8*index))
    definition=reg.type_pointers.get(l.elf.pointer(klass))
    if definition is None or l.elf.pointer(klass+16): raise Gap("unproven result definition")
    tid,flags=l.descriptor(definition)
    if flags>>16&255!=0x11 or tid>=len(l.types) or not l.bits[tid]&1: raise Gap("unproven value-type return")
    count,ptr=l.elf.table(l.elf.pointer(klass+8),8)
    if count!=len(owner.arguments): raise Gap("different collection value arity")
    args=[]
    for i in range(count):
        idx=reg.type_pointers.get(l.elf.pointer(ptr+8*i))
        if idx is None: raise Gap("unregistered result argument")
        args.append(reg.generic_type(idx,owner))
    return ClosedReference(tid,tuple(args))


def list_current(reg, owner):
    layout=reg.layout
    if not isinstance(owner,ClosedReference): return False
    values=dictionary_values_member(layout,owner.definition) and layout.bits[owner.definition]&1
    hashset=hashset_enumerator(layout,owner.definition)
    if not (values or list_enumerator(layout,owner.definition) or hashset) or len(owner.arguments)!=(2 if values else 1):
        return False
    element=owner.arguments[-1]
    if layout.is_ref(element):
        register="x0"
    elif hashset and element in ("int","uint"):
        register="w0"
    else:
        return False
    row=layout.types[owner.definition]
    methods=[m for m in layout.methods[row["methodStart"]:row["methodStart"]+row["methodCount"]]
             if m["name"]=="get_Current" and not m["parameterCount"] and m["flags"]&0x17==6]
    if len(methods)!=1 or reg.generic_type(methods[0]["returnTypeIndex"],owner)!=owner.arguments[-1]: return False
    mid=methods[0]["index"]
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    for addr in reg.implementations(mid):
        for _,(method,cls,args) in reg.bodies[addr]:
            if method!=mid or args!=-1: continue
            try: canonical=reg.instance_arguments(cls)
            except Gap: continue
            if canonical!=reg.canonical_arguments(owner.arguments): continue
            ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,addr),addr)]
            return ops==[("ldr",f"{register}, [x0, #0x10]"),("ret","")]
    return False


def enumerator_variable(flow,kind,prefix):
    name=f"{prefix}_{flow.pc:x}"
    declaration=f"{qualified(flow.layout,kind)} {name};"
    if declaration not in flow.blocks.declarations: flow.blocks.declarations.append(declaration)
    return name


def list_field(flow,base,offset):
    if not isinstance(base.kind,int) or base.text!="this" or offset<0: return None
    raw=flow.layout.field_map(base.kind).get(offset)
    if raw is None: return None
    idx=flow.layout.fields[raw.index]["typeIndex"]
    if flow.layout.descriptor(idx)[1]>>16&255!=0x15: return None
    try: kind=flow.registration.kind(idx)
    except Gap: return None
    if not flow.registration.list_current(kind): return None
    field,label=flow.get_field(base,offset)
    flow.fields.add(field.index)
    return kind,label


def list_call(flow,target,method,owner,spec,address):
    reg,l=flow.registration,flow.layout
    name=method["name"]
    values=dictionary_values_member(l,owner.definition) and not l.bits[owner.definition]&1
    hashset = l.assembly[owner.definition] == "System.Core" and l.names[owner.definition] == ("System.Collections.Generic", "HashSet`1")
    if (l.names[owner.definition]==("System.Collections.Generic","List`1") or values or hashset) and name=="GetEnumerator":
        receiver=flow.read("x0")
        if address.kind!="stack" or receiver.kind!=owner: return False
        result=bound_return(flow,method,owner)
        if result.arguments!=owner.arguments or not reg.list_current(result): raise Gap("unproven list current layout")
        ops=operations(flow,target)
        context_slot = 1 if values else 21 if hashset else 28
        prefix=([("ldr","x9, [x0, #0x10]"),("stp","xzr, xzr, [x8]"),("str","xzr, [x8, #0x10]"),
                 ("ldr","x10, [x1, #0x20]"),("mov","x0, x8"),("mov","x1, x9"),
                 ("ldr","x10, [x10, #0xc0]"),("ldr","x2, [x10, #8]")] if values else
                [("stp","xzr, xzr, [x8]"),("str","xzr, [x8, #0x10]"),
                ("ldr","x9, [x1, #0x20]"),("mov","x1, x0"),("mov","x0, x8"),
                ("ldr","x9, [x9, #0xc0]"),("ldr",f"x2, [x9, #{context_slot * 8:#x}]")])
        if ops[:-1]!=prefix or ops[-1][0]!="b":
            raise Gap("unproven 24-byte list enumerator return")
        tag,(_,mid,args,method_args)=reg.context_operand(owner,context_slot)
        ctor=immediate(ops[-1][1])
        if (tag!="contextMethod" or l.methods[mid]["declaringType"]!=result.definition or l.methods[mid]["name"]!=".ctor" or
                args!=owner.arguments or method_args or ctor not in reg.implementations(mid)):
            raise Gap("unregistered list enumerator constructor")
        code=operations(flow,ctor)
        version_offset = "0x38" if hashset else "0x1c"
        initialize=([("cbz",f"x1, #{ctor+32:#x}"),("ldr","w8, [x1, #0x2c]"),
                     ("str","xzr, [x0, #0x10]"),("stp","wzr, w8, [x0, #8]")] if values else [("str","wzr, [x0, #8]"),
                  ("cbz",f"x1, #{ctor+36:#x}"),("ldr",f"w8, [x1, #{version_offset}]"),("str","xzr, [x0, #0x10]"),
                  ("str","w8, [x0, #0xc]")])
        if hashset and owner.arguments[0] in ("int","uint"):
            initialize=[("str","wzr, [x0, #8]"),("cbz",f"x1, #{ctor+32:#x}"),("ldr","w8, [x1, #0x38]"),
                        ("stp","w8, wzr, [x0, #0xc]")]
        if code!=[("str","x30, [sp, #-0x10]!"),("str","x1, [x0]"),*initialize,
                  ("ldr","x30, [sp], #0x10"),("ret",""),("bl",f"#{flow.helpers['nullException']:#x}")]:
            raise Gap("unproven list enumerator construction")
        variable=enumerator_variable(flow,result,"enumerator")
        flow.lines.append(f"{variable} = {receiver.text}.GetEnumerator();")
        flow.frame.store(address.data,24,Operand("listEnumerator",data=(result,variable),width=192))
        flow.clobber()
    elif reg.list_current(owner) and name in ("MoveNext","Dispose"):
        state=flow.frame.slots.get((address.data,24)) if address.kind=="stack" else address
        if not state or state.kind not in ("listEnumerator","listEnumeratorAddress") or state.data[0]!=owner:
            raise Gap("unproven list enumerator receiver")
        ret=reg.kind(method["returnTypeIndex"])
        if ret!=("bool" if name=="MoveNext" else "void"): raise Gap("unproven list enumerator signature")
        expression=state.data[1]+"."+name+"()"
        flow.clobber()
        if ret=="void": flow.lines.append(expression+";")
        else: flow.regs["g0"]=flow.local(ret,expression)
    else: return False
    flow.calls.append(dict(pc=flow.pc,method=method["index"],methodSpec=spec,target=target))
    return True


def call(flow,target,method,owner,spec):
    if not hasattr(flow,"blocks") or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh) or method["parameterCount"] or method["flags"]&0x17!=6:
        return False
    l,reg=flow.layout,flow.registration
    name=method["name"]
    identity=l.names[owner.definition]
    if (l.assembly[owner.definition] != "mscorlib"
            and not (l.assembly[owner.definition] == "System.Core" and identity == ("System.Collections.Generic", "HashSet`1")
                     or hashset_enumerator(l, owner.definition))):
        return False
    address=flow.regs.get("g8" if name=="GetEnumerator" else "g0")
    if address and list_call(flow,target,method,owner,spec,address): return True
    if not address or address.kind!="stack": return False
    if identity==("System.Collections.Generic","Dictionary`2") and name=="GetEnumerator":
        dictionary=flow.read("x0")
        key,value=owner.arguments
        storage=l.scalar(key) if isinstance(key,int) and l.bits[key]&2 else key
        if dictionary.kind!=owner or not (l.is_ref(key) or storage in ("int","uint","long","ulong")) or not l.is_ref(value):
            raise Gap("unsupported dictionary enumerator key or value layout")
        result=bound_return(flow,method,owner)
        if (l.names[result.definition]!=("System.Collections.Generic","Dictionary`2.Enumerator")
                or result.arguments!=owner.arguments or l.assembly[result.definition]!="mscorlib"):
            raise Gap("unproven dictionary enumerator result")
        current,_,body=guarded_method(flow,"Dictionary`2.Enumerator","get_Current",owner.arguments)
        pair=bound_return(flow,current,result)
        if (pair.arguments!=owner.arguments or current["declaringType"]!=result.definition
                or l.names[pair.definition]!=("System.Collections.Generic","KeyValuePair`2")
                or operations(flow,body)!=[("ldp","x8, x1, [x0, #0x10]"),("mov","x0, x8"),("ret","")]):
            raise Gap("dictionary current pair layout differs")
        zero=operations(flow,target)[:3]
        if zero!=[("movi","v0.2d, #0000000000000000"),("str","xzr, [x8, #0x20]"),("stp","q0, q0, [x8]")]:
            raise Gap("unproven dictionary return storage")
        # The registered callee zeroes all 40 return bytes before reading the receiver.
        if address.data<flow.frame.sp or address.data+40>0: raise Gap("enumerator return outside stack frame")
        variable=f"enumerator_{flow.pc:x}"
        declaration=f"{qualified(l,owner)}.Enumerator {variable};"
        if declaration not in flow.blocks.declarations: flow.blocks.declarations.append(declaration)
        flow.lines.append(f"{variable} = {dictionary.text}.GetEnumerator();")
        flow.frame.store(address.data,40,Operand("enumerator",data=(result,variable),width=320))
        flow.clobber()
    elif identity==("System.Collections.Generic","Dictionary`2.Enumerator") and name in ("MoveNext","Dispose"):
        state=flow.frame.slots.get((address.data,40))
        ret=reg.kind(method["returnTypeIndex"])
        if not state or state.kind!="enumerator" or state.data[0]!=owner or ret!=("bool" if name=="MoveNext" else "void"):
            raise Gap("unproven closed enumerator receiver")
        expression=state.data[1]+"."+name+"()"
        flow.clobber()
        if ret=="void": flow.lines.append(expression+";")
        else: flow.regs["g0"]=flow.local(ret,expression)
    else: return False
    flow.calls.append(dict(pc=flow.pc,method=method["index"],methodSpec=spec,target=target))
    return True
