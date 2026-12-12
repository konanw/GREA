"""Stack spills and reloads, frame and stack pointer arithmetic, address and register-width operations of a Player
method.

Mixin of ``player_flow.PlayerFlow``; ``region`` calls the handler with its loop state.
"""

import re

from .components import immediate, qualified
from .layout import ClosedReference, Gap, OutStruct, ValueVector, WIDTH
from .lowering import reg_key, reg_width
from .player_calls import Operand, as_value, integer_register_field, number
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED


class RegisterSteps:
    def register_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        s, spill = st.s, st.spill
        if spill and st.op in ("ldrsw","ldursw") and spill[1].startswith("x"):
            from .player_blocks import word
            value=self.frame.load(self.frame.sp+int(spill[2] or "0",0),4)
            self.regs[reg_key(spill[1])]=self.local("long",word(self,value,32,True))
        elif spill and st.op in ("ldr","ldur","ldrb","ldurb","ldrh","ldurh","str","stur","strb","sturb","strh","sturh"):
            reg = spill[1]
            offset = self.frame.sp+int(spill[2] or "0",0)
            size = 1 if st.op.endswith("b") else 2 if st.op.endswith("h") else reg_width(reg)//8
            if st.op.startswith("st"):
                value = self.regs.get(reg_key(reg)) if reg not in ("wzr","xzr") else number(0,reg_width(reg))
                if value is None and reg.startswith("x") and int(reg[1:])>=19:
                    self.frame.access(st.op,s,self.regs,reg_key,reg_width)
                elif value is None:
                    raise Gap("unbound stack source")
                else:
                    if size==4 and reg.startswith("w") and value.width==64:
                        value=self.read(reg)
                    if size==8 and value.kind=="ulong" and isinstance(value.data,tuple) and value.data[0]=="adjacent32":
                        from .player_aggregates import spill_adjacent_words
                        spill_adjacent_words(self,offset,value)
                    else: self.frame.store(offset,size,value)
            elif (offset,size) in self.frame.slots and self.frame.slots[offset,size] is None:
                self.frame.access(st.op,s,self.regs,reg_key,reg_width)
            else:
                value=self.stack_load(offset,size,reg)
                if st.op.endswith(("b","h")) and value.kind!="bits" and value.kind not in (("bool","byte") if size==1 else ("char","ushort")):
                    from .player_blocks import word
                    value=self.local("uint",f"({word(self,value,32)} & {(1<<(size*8))-1}u)")
                self.regs[reg_key(reg)] = value
        elif st.op=="stp" and (pair:=re.fullmatch(r"q(\d+), q(\d+), \[sp(?:, #(0x[\da-f]+|\d+))?\]",s)) and all(
                self.regs.get("v"+reg)==number(0,128) for reg in pair.groups()[:2]):
            self.frame.store(self.frame.sp+int(pair[3] or "0",0),32,number(0,256))
        elif st.op=="stp" and (pair:=re.fullmatch(r"([xw](?:zr|\d+)), ([xw](?:zr|\d+)), \[sp(?:, #(0x[\da-f]+|\d+))?\]",s)) and any(r.endswith("zr") for r in pair.groups()[:2]):
            width=reg_width(pair[1])//8
            if reg_width(pair[2])!=width*8: raise Gap("mixed register widths in stack pair")
            for i,reg in enumerate(pair.groups()[:2]):
                displacement=int(pair[3] or "0",0)+i*width
                if reg in {"x"+str(n) for n in range(19,31)} and reg_key(reg) not in self.regs:
                    self.frame.access("str",f"{reg}, [sp, #{displacement}]",self.regs,reg_key,reg_width)
                else: self.frame.store(self.frame.sp+displacement,width,self.read(reg))
        elif (st.op=="stp" and (pair:=re.fullmatch(r"xzr, xzr, \[(x\d+)\]",s)) and
              (out:=self.read(pair[1])).kind=="managedAddress" and isinstance(out.data,OutStruct) and out.data.size==16):
            self.lines.append(f"{out.text} = default({qualified(self.layout,out.data.definition)});")
        elif (st.op in ("ldr", "ldur") and (spill := re.fullmatch(r"q(\d+), \[sp(?:, #(0x[0-9a-f]+|\d+))?\]", s))
              and (part := self.frame.slots.get((self.frame.sp + int(spill[2] or "0", 0), 16))) and part.kind == "recordPart"):
            self.regs["v" + spill[1]] = part
        elif "[sp" in s:
            self.frame.access(st.op,s,self.regs,reg_key,reg_width,self.read)
        elif st.op == "mrs" and len(st.args) == 2 and st.args[1] == "tpidr_el0":
            from .player_eh import thread_stack_guard
            guard = thread_stack_guard(self, st.args[0])
            if guard is None:
                raise Gap("unproven native TLS stack guard")
            self.regs[reg_key(st.args[0])] = Operand("threadStackGuard", data=guard)
        elif st.op == "adrp":
            self.regs[reg_key(st.args[0])] = Operand("page",data=immediate(st.args[1]))
        elif st.op=="mov" and st.args[1]=="sp" and st.args[0].startswith("x") and self.frame.sp<0:
            self.regs[reg_key(st.args[0])]=Operand("stack",data=self.frame.sp)
        elif (st.op == "add" and len(st.args) == 4 and st.args[3] == "lsl #2" and getattr(self, "base_call", None) is not None
              and all(re.fullmatch(r"x\d+", register) for register in st.args[:3])
              and ((array := self.read(st.args[1])).kind == "int[]" or isinstance(array.kind, ValueVector)
                   and self.layout.bits[array.kind.element] & 2 and self.layout.scalar(array.kind.element) in ("int", "uint"))):
            from .player_blocks import word

            index = word(self, self.read(st.args[2]), 64, True)
            kind = array.kind.element if isinstance(array.kind, ValueVector) else None
            self.regs[reg_key(st.args[0])] = Operand("intElement" if kind is None else "enumElement", f"({array.text}, {index})", kind)
        elif st.op in ("add","sub") and len(st.args)==3 and re.fullmatch(r"w\d+",st.args[0]) and re.fullmatch(r"w\d+",st.args[1]) and st.args[2].startswith("#"):
            from .player_blocks import word
            left=word(self,self.read(st.args[1]),32)
            operator="+" if st.op=="add" else "-"
            self.regs[reg_key(st.args[0])]=self.local("uint",f"unchecked({left} {operator} {immediate(st.args[2])}u)")
        elif st.op in ("add","sub") and st.args[0]=="sp" and st.args[1]=="sp":
            self.frame.adjust(immediate(st.args[2]) * (1 if st.op=="add" else -1))
        elif (st.op in ("ldr","ldrsw") and (pre:=re.fullmatch(r"([wx]\d+), \[(x\d+), #(-?(?:0x[0-9a-f]+|\d+))\]!",s))
              and reg_key(pre[1])!=reg_key(pre[2]) and (st.op=="ldrsw")==pre[1].startswith("x")
              and (isinstance((base:=self.read(pre[2])).kind,ClosedReference) or base.kind=="listFieldAddress")):
            closed,start=base.data if base.kind=="listFieldAddress" else (base.kind,0)
            offset=start+int(pre[3],0)
            slot=self.registration.list_storage(closed).get(offset)
            if not slot or slot[1:]!=("int",4): raise Gap("unproven preindexed list field")
            value=self.loaded(Operand(closed,base.text),offset,"w"+pre[1][1:],4)
            self.regs[reg_key(pre[1])]=self.local("long",value.text) if st.op=="ldrsw" else value
            self.regs[reg_key(pre[2])]=Operand("listFieldAddress",base.text,(closed,offset))
        elif (st.op in ("ldr","ldrb") and (pre:=re.fullmatch(r"([wx]\d+), \[(x\d+), #(0x[0-9a-f]+|\d+)\]!",s))
              and reg_key(pre[1])!=reg_key(pre[2])):
            obj=self.read(pre[2])
            offset=int(pre[3],0)
            field,label=self.get_field(obj,offset)
            size=1 if st.op=="ldrb" else reg_width(pre[1])//8
            if (not isinstance(obj.kind,int) or not self.layout.is_ref(obj.kind)
                    or not (self.layout.is_ref(field.kind) and size==8 or field.kind in ("bool","byte","int","uint","long","ulong") and WIDTH[field.kind]==size)
                    or not label.startswith(obj.text+".")):
                raise Gap("unproven typed field writeback address")
            self.regs[reg_key(pre[1])]=self.loaded(obj,offset,pre[1],size)
            member=label[len(obj.text)+1:]
            if self.layout.fields[field.index]["name"].endswith(">k__BackingField"):
                address = Operand("propertyAddress", obj.text, (obj.kind, offset))
            else:
                address = Operand("fieldAddress", obj.text, (obj.kind, field.kind, member))
            self.regs[reg_key(pre[2])] = address
        elif (st.op=="add" and len(st.args)==3 and all(re.fullmatch(r"x\d+",r) for r in st.args[:2]) and st.args[2].startswith("#")
              and (base:=self.read(st.args[1])).kind=="static"):
            offset = immediate(st.args[2])
            field,label=self.get_field(base,offset)
            if self.layout.fields[field.index]["name"].endswith(">k__BackingField"): raise Gap("managed property has no referenceable storage")
            self.fields.add(field.index)
            self.this_addresses[label] = (base, offset)
            self.regs[reg_key(st.args[0])]=Operand("managedAddress",label,data=field.kind)
        elif (st.op=="add" and len(st.args)==3 and all(re.fullmatch(r"x\d+",r) for r in st.args[:2]) and st.args[2].startswith("#")
              and (address:=self.async_builder_address(self.read(st.args[1]),immediate(st.args[2]))) is not None):
            self.regs[reg_key(st.args[0])]=address
        elif (st.op=="add" and len(st.args)==3 and st.args[0].startswith("x") and st.args[1].startswith("x") and st.args[2].startswith("#")
              and isinstance(self.read(st.args[1]).kind,int) and self.layout.is_ref(self.read(st.args[1]).kind)):
            base=self.read(st.args[1])
            offset = immediate(st.args[2])
            field,label=self.get_field(base,offset)
            if self.layout.fields[field.index]["name"].endswith(">k__BackingField"):
                self.regs[reg_key(st.args[0])] = Operand("propertyAddress", base.text, (base.kind, offset))
                st.pc += 4
                return OP_CONTINUE
            if (field.kind not in ("bool","byte","short","ushort","int","uint","long","ulong","float","double","string")
                and not self.layout.is_ref(field.kind) and not integer_register_field(self.layout, field.kind) and not (
                    isinstance(field.kind,int) and self.layout.bits[field.kind]&2 and self.layout.scalar(field.kind) in ("int","uint"))):
                raise Gap("unsupported managed field address")
            self.fields.add(field.index)
            if base.text!="this" and isinstance(base.kind,int) and self.layout.is_ref(base.kind) and label.startswith(base.text+"."):
                address=Operand("fieldAddress",base.text,(base.kind,field.kind,label[len(base.text)+1:]))
            else: address=Operand("managedAddress",label,data=field.kind)
            self.regs[reg_key(st.args[0])]=address
            if base.text=="this": self.this_addresses[label]=(base,immediate(st.args[2]))
        elif st.op=="add" and st.args[1]=="sp":
            off=self.frame.sp+immediate(st.args[2])
            if not self.frame.sp <= off < 0:
                raise Gap("stack address outside frame")
            self.regs[reg_key(st.args[0])] = Operand("stack",data=off)
        elif st.op in ("and","ubfx"):
            a=self.read(st.args[1])
            if a.kind=="bool" and st.op=="and" and st.args[2]=="#1" and reg_width(st.args[0])==32:
                self.regs[reg_key(st.args[0])]=a
                st.pc+=4
                return OP_CONTINUE
            if a.kind not in ("uint","int","bits") or reg_width(st.args[0])!=32:
                raise Gap("unsupported bitfield source")
            source=as_value(self.layout,a,"uint") if a.kind!="int" else "unchecked((uint)"+a.text+")"
            shift=immediate(st.args[2]) if st.op=="ubfx" else 0
            mask=(1<<immediate(st.args[3]))-1 if st.op=="ubfx" else immediate(st.args[2])
            if mask==1:
                value = self.local("bool",f"((({source}) >> {shift}) & 1u) != 0")
            else:
                value = self.local("uint",f"(({source}) >> {shift}) & {mask}u")
            self.regs[reg_key(st.args[0])]=value
        else:
            return OP_UNHANDLED
