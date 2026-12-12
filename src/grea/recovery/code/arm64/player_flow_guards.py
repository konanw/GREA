"""References, locals, register reads and clobbers, and metadata, class, setup and context guards of a Player method.

Mixin of ``player_flow.PlayerFlow``; its methods share the state of one call.
"""

import re

from .components import cs_name, encoded_slot, framework_list_type, framework_type, immediate, qualified
from .layout import ClosedReference, Gap, ReferenceVector, ValueVector
from .lowering import reg_key, reg_width
from .player_calls import Operand, framework_decimal, native_width, number
from .player_flow_memory import MEMORY


class SeparateClassGuard(Gap):
    """The verified constructor slow path has additional live effects."""


class FlowGuards:
    def include_reference(self, kind):
        if self.registration.empty_array_element(kind) is not None: return
        if isinstance(kind,(ReferenceVector,ValueVector)):
            self.include_reference(kind.element)
            return
        if isinstance(kind,ClosedReference):
            for arg in kind.arguments:
                self.include_reference(arg)
            self.include_reference(kind.definition)
            return
        if not isinstance(kind,int) or kind in self.owners or framework_type(self.layout,kind):
            return
        t = self.layout.types[kind]
        if (t["declaringIl2CppTypeIndex"]>=0 or self.layout.bits[kind]&1 or self.has_static_ctor(kind) is not None
                or t["parentTypeIndex"]>=0 and self.registration.parent(kind)!="object"):
            raise Gap(f"unselected nontrivial reference TypeDef {kind}")
        self.owners.add(kind)

    def has_static_ctor(self, tid):
        t = self.layout.types[tid]
        return next((m["index"] for m in self.layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
                     if m["name"] == ".cctor"), None)

    def local(self, kind, expression):
        width = native_width(self.layout,kind)
        self.counter += 1
        name = "nativeValue" + str(self.counter)
        self.lines.append(f"{qualified(self.layout,kind)} {name} = {expression};")
        return Operand(kind,name,width=width)

    def read(self, reg):
        if reg in ("xzr","wzr"):
            return number(0,reg_width(reg))
        key = "v"+reg[1:] if reg.startswith("q") else reg_key(reg)
        v = self.regs.get(key)
        if v is None:
            raise Gap("unproven register " + reg)
        width = 128 if reg[0]=="q" else reg_width(reg)
        if reg[0] in "sd" and (v.kind=="bits" and width<=v.width or v.kind=="simdLow64" and width<=64):
            return number(v.data,width)
        if v.width == width:
            return v
        if v.kind == "bits" and reg[0] in "wx":
            return number(v.data,width)
        if reg[0]=="w" and v.width==64 and v.kind in ("long","ulong"):
            return Operand("int",f"unchecked((int)({v.text}))",width=32)
        if reg[0]=="x" and v.width==32 and (v.kind in ("int","uint","short","ushort","sbyte","byte","char","bool")
                                            or isinstance(v.kind,int) and self.layout.bits[v.kind]&2):
            from .player_blocks import word
            return Operand("ulong",word(self,v,64),width=64)
        raise Gap("unproven register width for " + reg)

    def clobber(self):
        self.regs.pop("checkedReceiver",None)
        for i in range(19):
            self.regs.pop("g"+str(i),None)
        for i in (*range(8), *range(16,32)):
            self.regs.pop("v"+str(i),None)
        for i in range(8,16):
            key="v"+str(i)
            value=self.regs.get(key)
            if value and value.width>64:
                if value.kind in ("bits","simdLow64"): self.regs[key]=number(value.data,64)
                else: self.regs.pop(key)

    def metadata_guard(self, flag, destination):
        origin = self.pc + 4
        ops = []
        for pc in range(origin, destination, 4):
            instruction = self.ins[pc]
            if instruction[0] == "b" and immediate(instruction[1]) == destination:
                break
            ops.append(instruction)
        if flag.kind != "flag" or len(ops)<3:
            raise Gap("unrecognized metadata guard")
        if (len(ops)>=5 and ops[-2][0]=="strb" and ops[-1][0]=="ldr" and
                (reload:=re.fullmatch(r"(x\d+), \[\1, #0xb8\]",ops[-1][1])) and (flag_store:=MEMORY.fullmatch(ops[-2][1]))
                and ops[-3]==("mov",flag_store[1]+", #1") and reg_key(reload[1]) not in (reg_key(flag_store[1]),reg_key(flag_store[2]))):
            ops=[*ops[:-3],ops[-1],*ops[-3:-1]]
        store = MEMORY.fullmatch(ops[-1][1])
        if not store or ops[-1][0] != "strb":
            raise Gap("invalid metadata guard store")
        tail=2 if ops[-2]==("mov",store[1]+", #1") else 1
        if tail==1 and (not re.fullmatch(r"w(?:19|2[0-8])",store[1]) or self.read(store[1])!=number(1,32)):
            raise Gap("unproven saved metadata flag value")
        base = self.read(store[2])
        if base.kind != "page" or base.data+int(store[3] or "0",0) != flag.data:
            raise Gap("metadata flag addresses differ")
        slots = set()
        i = 0
        helper=("bl",f"#{self.helpers['initializeMetadata']:#x}")
        saved_pair=None
        if len(ops)>5 and ops[2][0]=="mov" and (move:=re.fullmatch(r"(x(?:19|2[0-9])), (x(?:[1-9]|1[0-8]))",ops[2][1])):
            backup,source=move.groups()
            restore=len(ops)-tail-1
            if (reg_key(store[1]) not in (reg_key(backup),reg_key(source)) and backup!=store[2] and
                    ops[restore]==("mov",f"{source}, {backup}") and ops[3]==helper and
                    all(op==helper or op[0] in ("adrp","ldr") and op[1].startswith("x0, ") for op in ops[3:restore])):
                saved_pair=(reg_key(backup),reg_key(source),self.read(source))
                ops=[*ops[:2],*ops[3:restore],*ops[restore+1:]]
        if len(ops)>=4 and ops[0][0]=="mov" and (m:=re.fullmatch(r"x0, (x(?:19|2[0-8]))",ops[0][1])) and ops[1]==helper:
            arg=self.read(m[1])
            if arg.kind!="slot": raise Gap("unproven metadata initialization argument")
            slots.add(arg.data[0])
            i=2
        while i+3<=len(ops)-tail and ops[i+2] == helper:
            (a,first),(b,second),_ = ops[i:i+3]
            if (a,b) != ("adrp","ldr"):
                raise Gap("extra effect in metadata guard")
            slots.add(encoded_slot(self.layout,first,second,"x0")[0])
            i += 3
        if not slots:
            raise Gap("metadata guard has no initialization calls")
        slow = {}
        for op,operand in ops[i:-tail]:
            if op=="adrp":
                reg,value = operand.split(", ")
                slow[reg_key(reg)] = Operand("page",data=immediate(value))
            elif op=="ldr" and (m:=MEMORY.fullmatch(operand)):
                key=reg_key(m[2])
                base=slow.get(key) or (self.regs.get(key) if 19<=int(m[2][1:])<=28 else None)
                if not base or not m[1].startswith("x"):
                    raise Gap("unproven metadata guard reload")
                offset=int(m[3] or "0",0)
                if base.kind=="page": value=Operand("slot",data=self.registration.slot(base.data+offset))
                elif base.kind=="slot" and not offset and (base.data[0] in slots or base.data[0] in self.guards):
                    previous=self.guards
                    self.guards=previous|slots
                    try: value=self.loaded(base,0,m[1],8)
                    finally: self.guards=previous
                elif base.kind=="class" and offset==0xb8: value=self.loaded(base,offset,m[1],8)
                else: raise Gap("unproven metadata guard reload")
                slow[reg_key(m[1])]=value
            else:
                raise Gap("extra effect after metadata initialization")
        if tail==1 and reg_key(store[1]) in slow: raise Gap("saved metadata flag register was overwritten")
        restored = {k:v for k,v in slow.items() if self.regs.get(k)==v}
        self.guards.update(slots)
        self.clobber()
        for key in slow:
            self.regs.pop(key,None)
        self.regs.update(restored)
        if saved_pair:
            backup,source,value=saved_pair
            if self.regs.get(backup)!=value: self.regs.pop(backup,None)
            self.regs[source]=value
        return destination

    def touch_type(self, tid):
        element=self.registration.empty_array_element(tid)
        if element is not None:
            self.include_reference(element)
            self.lines.append(f"_ = global::System.Array.Empty<{qualified(self.layout,element)}>();")
            return
        if isinstance(tid,str) and tid in {"char","string","bool","int","long","double"}:
            pass
        elif isinstance(tid,ClosedReference):
            ctor=self.has_static_ctor(tid.definition)
            if not framework_list_type(self.layout, tid) and (ctor is None or ctor not in self.allowed or not any(
                    row["method"]==ctor and tuple(row.get("classArguments",()))==tid.arguments and "methodSpec" in row
                    for row in self.shared.values())):
                raise Gap("unselected closed generic type initializer")
            self.include_reference(tid)
        elif not isinstance(tid,int):
            raise Gap("class initialization without a concrete type")
        elif (framework_decimal(self.layout, tid)
              or self.layout.assembly[tid]=="mscorlib" and self.layout.names[tid] in (
                ("System","DateTime"),("System","TimeSpan"),("System","Type"),("System","Convert"),
                ("System","Enum"),("System","EventArgs"),("System","BitConverter"),("System","Math"),("System","GC"),
                ("System.IO","Path"))
              or self.layout.assembly[tid]=="System" and self.layout.names[tid] in (
                  ("System.Net","IPAddress"),("System.Net.Sockets","Socket"))):
            pass
        elif not self.layout.assembly[tid].startswith("UnityEngine."):
            ctor = self.has_static_ctor(tid)
            if tid not in self.owners or ctor is not None and ctor not in self.allowed:
                raise Gap(f"class initialization requires TypeDef {tid}, MethodDef {ctor}")
        self.lines.append("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof("
                          + qualified(self.layout,tid) + ").TypeHandle);")

    def class_guard(self, reg, destination):
        pc = self.pc
        move_arg = self.ins.get(pc+4)
        if move_arg and move_arg[0] == "mov" and re.fullmatch(r"x0, x[0-9]+",move_arg[1]):
            klass = self.read(move_arg[1].split(", ")[1])
            call_at = pc+8
        else:
            klass = self.read("x0")
            call_at = pc+4
            if (hasattr(self,"blocks") and move_arg==("b",f"#{destination-4:#x}") and destination in self.ins
                    and not any(lo<=site<hi for lo,hi,_,_ in self.eh for site in (pc,destination-4))):
                call_at=destination-4
        if (reg.kind != "classReady" or klass != Operand("class",data=reg.data)
                or self.ins.get(call_at) != ("bl",f"#{self.helpers['classInit']:#x}")
                or not call_at+4<=destination<=call_at+128):
            raise Gap("unproved class constructor guard")
        if ("ready",reg.data) in self.guards:
            return destination
        ready = self.regs.copy()
        self.clobber()
        for pc in range(call_at+4,destination,4):
            op,s = self.ins[pc]
            if op=="adrp":
                name,value=s.split(", ")
                self.regs[reg_key(name)]=Operand("page",data=immediate(value))
            elif op=="ldr" and (m:=MEMORY.fullmatch(s)) and m[1].startswith("x"):
                src=self.read(m[2])
                if src.kind not in ("page","slot"):
                    raise SeparateClassGuard("unproven operand after class initialization")
                self.regs[reg_key(m[1])]=self.loaded(src,int(m[3] or "0",0),m[1],8)
            else:
                raise SeparateClassGuard("extra effect after class initialization")
        self.regs={key:value for key,value in self.regs.items() if value==ready.get(key)}
        self.touch_type(reg.data)
        if isinstance(reg.data,int) and not self.layout.assembly[reg.data].startswith("UnityEngine."):
            ctor=self.has_static_ctor(reg.data)
            if ctor is None or self.registration.nonreentrant_initializer(ctor,self.helpers["initializeMetadata"]):
                self.guards.add(("ready",reg.data))
        return destination

    def setup_guard(self, flag, destination):
        pc = self.pc
        klass = Operand("class",data=flag.data)
        slow = [self.ins[p] for p in range(pc+4,destination,4)] if destination<=pc+16 else []
        saved = self.regs.copy()
        if slow and slow[0][0]=="mov" and re.fullmatch(r"x0, x[0-9]+",slow[0][1]):
            source = slow.pop(0)[1].split(", ")[1]
            valid = self.read(source)==klass
        else:
            valid = self.regs.get("g0")==klass
        if (valid and self.return_kind=="void" and slow and slow[-1]==("b",f"#{self.helpers.get('classSetup',-1):#x}")
                and all(op in ("ldr","ldp") and "[sp" in s for op,s in slow[:-1])
                and [self.ins.get(destination+4*i) for i in range(len(slow))]==[*slow[:-1],("ret","")]):
            self.include_reference(flag.data)
            return
        if not valid or not slow or slow.pop(0)!=("bl",f"#{self.helpers.get('classSetup',-1):#x}"):
            raise Gap("unrecognized runtime class setup")
        restored = {}
        if slow:
            if len(slow)!=1 or slow[0][0]!="mov" or not re.fullmatch(r"x[0-9]+, x0",slow[0][1]):
                raise Gap("unproven class setup return")
            key = reg_key(slow[0][1].split(", ")[0])
            if saved.get(key)==klass:
                restored[key]=klass
        if saved.get("g0")==klass:
            restored["g0"]=klass
        self.include_reference(flag.data)
        self.clobber()
        self.regs.update(restored)
        self.guards.add(("setup",flag.data))

    def context_dispatch(self):
        """Follow ready-class loads and moves to a paired RGCTX MethodInfo and code pointer."""
        regs = self.regs.copy()
        pc = self.pc
        for _ in range(32):
            op,s = self.ins.get(pc,("",""))
            m = MEMORY.fullmatch(s)
            if m and op in ("ldrh","ldr"):
                dest,src,disp=m.groups()
                value = regs.get(reg_key(src))
                offset = int(disp or "0",0)
                if value is None:
                    return
                if op=="ldrh" and value.kind=="class" and offset==0x132 and ("setup",value.data) in self.guards:
                    result=Operand("readyBit",data=value.data,width=32)
                elif op=="ldr" and dest.startswith("x") and value.kind in ("class","context"):
                    result=self.loaded(value,offset,dest,8)
                elif op=="ldr" and dest.startswith("x") and value.kind=="contextMethod" and offset==8:
                    result=Operand("contextCode",data=value.data)
                else:
                    return
                regs[reg_key(dest)]=result
            elif op=="mov" and re.fullmatch(r"x[0-9]+, x[0-9]+",s):
                dest,src=s.split(", ")
                if reg_key(src) not in regs:
                    return
                regs[reg_key(dest)]=regs[reg_key(src)]
            elif op=="tbnz":
                reg,bit,label=s.split(", ")
                flag=regs.get(reg_key(reg))
                target=immediate(label)
                if not flag or flag.kind!="readyBit" or bit!="#0" or not pc<target<self.end:
                    return
                pc=target
                continue
            elif op=="blr":
                code = regs.get(reg_key(s))
                if not code or code.kind!="contextCode":
                    return
                spec,mid,owner_args,args=code.data
                m=self.layout.methods[mid]
                owner=m["declaringType"]
                static = bool(m["flags"] & 16)
                info = regs.get("g0" if static else "g1")
                if info!=Operand("contextMethod",data=code.data) or m["parameterCount"] or owner_args or len(args)!=1:
                    return
                from .player_calls import accepts, result_type
                receiver = regs.get("g0")
                if (not static and (not receiver or not accepts(self.layout,receiver.kind,owner))
                        or result_type(self.layout,m,args)!=args[0]):
                    return
                names=[qualified(self.layout,k) for k in args]
                host=qualified(self.layout,owner)
                self.pc=pc
                binding = dict(pc=pc,method=mid,contextMethodSpec=spec,declaringType=host,
                               name=m["name"],typeArguments=names)
                engine = (not static and self.layout.assembly[owner]=="UnityEngine.CoreModule"
                          and self.layout.names[owner]==("UnityEngine","GameObject")
                          and m["name"] in ("AddComponent","GetComponent") and self.registration.unity_script(args[0]))
                activator = (static and self.layout.assembly[owner]=="mscorlib"
                             and self.layout.names[owner]==("System","Activator") and m["name"]=="CreateInstance")
                constructed=args[0].definition if activator and isinstance(args[0],ClosedReference) else args[0]
                if not (m["flags"] & 7 == 6 and (engine or activator) and constructed in self.owners
                        and self.construction_selected(constructed, engine)):
                    self.untranslated.append(binding)
                    raise Gap("closed RGCTX call "+host+"."+m["name"]+"<"+", ".join(names)+">")
                if any(lo<=pc<hi for lo,hi,_,_ in self.eh):
                    raise Gap("closed context call has an unresolved exception landing pad")
                self.regs = regs
                self.clobber()
                prefix = host if static else receiver.text
                self.regs["g0"] = self.local(args[0],prefix+"."+cs_name(m["name"])+"<"+names[0]+">()")
                self.calls.append(binding)
                after = pc+4
                if self.ins.get(after,("", ""))[0]=="b":
                    destination = immediate(self.ins[after][1])
                    if after<destination<self.end:
                        return destination
                return after
            else:
                return
            pc+=4

    def construction_selected(self, tid, component):
        # Reflection and AddComponent can call managed code without an explicit BL.
        callbacks = {".ctor", ".cctor"}
        if component:
            callbacks.update(("Awake","OnEnable","Start","Update","FixedUpdate","LateUpdate","OnDisable","OnDestroy"))
        t = self.layout.types[tid]
        methods = self.layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
        return all(m["index"] in self.allowed for m in methods if m["name"] in callbacks and not m["parameterCount"])
