"""Vector lanes, register moves, paired loads and stores, and memory loads and stores of a Player method.

Mixin of ``player_flow.PlayerFlow``; ``region`` calls the handler with its loop state.
"""

import math
import re
import struct

from .components import immediate
from .layout import ClosedReference, Gap
from .lowering import reg_key, reg_width
from .player_calls import Operand, as_value, number
from .player_flow_memory import MEMORY
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED


class MoveSteps:
    def move_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        s = st.s
        if st.op == "dup" and (lanes := re.fullmatch(r"v(\d+)\.2([sd]), ([wx](?:\d+|zr))", s)):
            word = self.read(lanes[3])
            width = 32 if lanes[2] == "s" else 64
            if word.kind != "bits" or word.width != width:
                raise Gap("unproven constant duplicated vector lanes")
            self.regs["v" + lanes[1]] = number(word.data | word.data << width, 2 * width)
        elif st.op=="movi" and (lanes:=re.fullmatch(r"(?:v(\d+)\.2d|d(\d+)), #(0x[\da-f]+|\d+)",s)):
            lane=int(lanes[3],0)
            if lane.bit_length()>64 or any((lane>>shift)&255 not in (0,255) for shift in range(0,64,8)):
                raise Gap("invalid MOVI doubleword byte mask")
            if lanes[1] is not None:
                self.regs["v"+lanes[1]]=number(lane | lane<<64,128)
            else:
                self.regs["v"+lanes[2]]=number(lane,64)
        elif st.op=="fmov" and (lanes:=re.fullmatch(r"v(\d+)\.([24])s, #(-?\d+\.\d+)",s)):
            count=int(lanes[2])
            payload=struct.pack("<f",float(lanes[3]))*count
            self.regs["v"+lanes[1]]=number(int.from_bytes(payload,"little"),32*count)
        elif st.op=="movi" and (lanes:=re.fullmatch(r"v(\d+)\.2s, #(0x[\da-f]+|\d+)",s)):
            immediate_byte=int(lanes[2],0)
            if not 0<=immediate_byte<=255: raise Gap("invalid MOVI lane immediate")
            self.regs["v"+lanes[1]]=number(immediate_byte | immediate_byte<<32,64)
        elif st.op in ("mov","fmov","movk","lsl"):
            dest = st.args[0]
            width = reg_width(dest)
            if st.op == "fmov":
                if dest[0] not in "sd":
                    raise Gap("unhandled floating bit transfer")
                if st.args[1].startswith("#"):
                    v = float(st.args[1][1:])
                    if not math.isfinite(v):
                        raise Gap("nonfinite immediate")
                    expr = repr(v) + ("f" if width==32 else "d")
                elif st.args[1] in ("wzr","xzr") and reg_width(st.args[1])==width:
                    expr = "0f" if width==32 else "0d"
                elif re.fullmatch(r"[wx]\d+",st.args[1]) and reg_width(st.args[1])==width:
                    from .player_blocks import word
                    source=self.read(st.args[1])
                    if source.kind==("float" if width==32 else "double"):
                        expr=source.text
                    else:
                        bits=word(self,source,width,True)
                        converter="Int32BitsToSingle" if width==32 else "Int64BitsToDouble"
                        expr=f"global::System.BitConverter.{converter}({bits})"
                else:
                    raise Gap("unhandled floating move")
                value = Operand("float" if width==32 else "double",expr,width=width)
            elif st.op == "movk":
                previous = self.read(dest)
                if previous.kind!="bits" or len(st.args)!=3 or not st.args[2].startswith("lsl "):
                    raise Gap("unproven immediate extension")
                shift = immediate(st.args[2][4:])
                value = number((previous.data & ~(65535<<shift)) | (immediate(st.args[1])<<shift),width)
            elif st.op == "lsl":
                if width == 64 and getattr(self, "value_constructor_fields", ()) and len(st.args) == 3 and st.args[2] in ("#0x20", "#32"):
                    from .player_blocks import word

                    low = word(self, self.read("w" + st.args[1][1:]), 32)
                    value = self.local("ulong", f"(ulong)({low}) << 32")
                elif width != 32:
                    raise Gap("unsupported variable shift width")
                else:
                    a,b = (as_value(self.layout,self.read(arg),"int") for arg in st.args[1:])
                    value = self.local("int",f"unchecked(({a}) << ({b}))")
            else:
                value = number(immediate(st.args[1]),width) if st.args[1].startswith("#") else self.read(st.args[1])
            self.regs[reg_key(dest)] = value
        elif st.op=="ldp":
            pair=re.fullmatch(r"(w\d+), (w\d+), \[(x\d+), #(0x[\da-f]+)\]",s)
            if pair:
                obj=self.read(pair[3])
                for i,reg in enumerate(pair.groups()[:2]):
                    self.regs[reg_key(reg)]=self.loaded(obj,int(pair[4],0)+4*i,reg,4)
                st.pc+=4
                return OP_CONTINUE
            pair = re.fullmatch(r"(x[0-9]+), (x[0-9]+), \[(x[0-9]+)(?:, #(0x[0-9a-f]+|\d+))?\]",s)
            if pair and (self.read(pair[3]).kind=="static" or self.read(pair[3]).kind=="interfaceSlot" and not pair[4]):
                slot=self.read(pair[3])
                offset=int(pair[4] or "0",0)
                self.regs[reg_key(pair[1])]=self.loaded(slot,offset,pair[1],8)
                self.regs[reg_key(pair[2])]=self.loaded(slot,offset+8,pair[2],8)
                st.pc+=4
                return OP_CONTINUE
            m = re.fullmatch(r"(x[0-9]+), (x[0-9]+), \[(x[0-9]+), #(0x[0-9a-f]+)\]",s)
            if m and (isinstance(self.read(m[3]).kind,int) and self.read(m[3]).kind in self.owners or
                      isinstance(self.read(m[3]).kind,ClosedReference) and self.read(m[3]).kind.definition in self.owners):
                base=self.read(m[3])
                for i,reg in enumerate((m[1],m[2])):
                    self.regs[reg_key(reg)]=self.loaded(base,int(m[4],0)+8*i,reg,8)
                st.pc+=4
                return OP_CONTINUE
            table=self.read(m[3]) if m else None
            if table and table.kind=="closedVtable":
                offset=int(m[4],0)-0x138
                if offset<0 or offset%16: raise Gap("unaligned closed virtual slot")
                slot=offset//16
                self.registration.virtual_method(table.data.definition,slot)
                for name,kind in ((m[1],"closedVirtualCode"),(m[2],"closedVirtualInfo")):
                    self.regs[reg_key(name)]=Operand(kind,table.text,(table.data,slot))
                st.pc+=4
                return OP_CONTINUE
            dynamic=table is not None and table.kind=="runtimeClass" and table.data=="object"
            if not table or not dynamic and table.kind!="objectVtable":
                raise Gap("unbound vtable load")
            displacement = int(m[4],0)-0x138
            if displacement<0 or displacement%16:
                raise Gap("unaligned vtable slot")
            method = self.registration.virtual_method(self.registration.object_type if dynamic else table.data,displacement//16,
                                                      constant_closed_base=not dynamic)
            identity=table.text
            self.regs[reg_key(m[1])] = Operand("virtualCode",identity,data=method["index"])
            self.regs[reg_key(m[2])] = Operand("virtualInfo",identity,data=method["index"])
        elif st.op=="stp":
            vectors=re.fullmatch(r"(q\d+), (q\d+), \[(x\d+)(?:, #(0x[\da-f]+))?\]",s)
            if vectors:
                base=self.read(vectors[3])
                if base.kind!="static" and not (isinstance(base.kind,int) and base.kind in self.owners and self.layout.is_ref(base.kind)):
                    raise Gap("unproven pair of vector field stores")
                for i,reg in enumerate((vectors[1],vectors[2])):
                    value=self.read(reg)
                    if value.kind!="bits": raise Gap("unproved vector constant")
                    self.write(base,int(vectors[4] or "0",0)+16*i,16,value)
                st.pc+=4
                return OP_CONTINUE
            pair=re.fullmatch(r"(?P<first>(?P<prefix>[wxsd])(?:[0-9]+|zr)), "
                              r"(?P<second>(?P=prefix)(?:[0-9]+|zr)), "
                              r"\[(?P<base>x[0-9]+)(?:, #(?P<offset>0x[0-9a-f]+|\d+))?\]", s)
            if not pair:
                raise Gap("unsupported pair store")
            base = self.read(pair["base"])
            if not (base.kind in ("static", "fieldAddress") or isinstance(base.kind, (int, ClosedReference))
                    or base.kind == "managedAddress" and base.text in self.this_addresses):
                raise Gap("unsupported pair store")
            size = reg_width(pair["first"]) // 8
            for i,reg in enumerate((pair["first"],pair["second"])):
                self.write(base, int(pair["offset"] or "0", 0) + size*i, size, self.read(reg))
        elif (st.op in ("ldrsw", "ldursw") and getattr(self, "base_call", None) is not None
              and (match := re.fullmatch(r"x(\d+), \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]", s))):
            from .player_blocks import word

            value = self.loaded(self.read(match[2]), int(match[3] or "0", 0), "w" + match[1], 4)
            self.regs["g" + match[1]] = self.local("long", word(self, value, 32, True))
        elif st.op.startswith(("ldr","str","stur","ldur")):
            if (st.op == "str" and (post := re.fullmatch(r"(w(?:[0-9]+|zr)), \[(x[0-9]+)\], (#[0-9a-fx]+)", s))
                    and reg_key(post[1]) != reg_key(post[2])
                    and (address := self.async_builder_address(base := self.read(post[2]), immediate(post[3]))) is not None):
                field, _ = self.get_field(base, 0)
                if field.kind != "int":
                    raise Gap("unsupported async state field writeback")
                self.write(base, 0, 4, self.read(post[1]))
                self.regs[reg_key(post[2])] = address
                st.pc += 4
                return OP_CONTINUE
            if st.op=="str" and s.endswith("]!") and (pre:=MEMORY.fullmatch(s[:-1])):
                base=self.read(pre[2])
                offset=int(pre[3] or "0",0)
                field,label=self.get_field(base,offset)
                size = reg_width(pre[1]) // 8
                reference = pre[1].startswith("x") and self.layout.is_ref(field.kind)
                integral = pre[1].startswith("w") and field.kind in ("int", "uint")
                if (not (reference or integral) or reg_key(pre[1])==reg_key(pre[2])
                        or not isinstance(base.kind,int) or not self.layout.is_ref(base.kind) or not label.startswith(base.text+".")
                        or self.layout.fields[field.index]["name"].endswith(">k__BackingField")):
                    raise Gap("unsupported writeback field address")
                self.write(base,offset,size,self.read(pre[1]))
                if field.kind=="string":
                    self.regs[reg_key(pre[2])]=Operand("managedAddress",label,data=field.kind)
                    if base.text=="this": self.this_addresses[label]=(base,offset)
                else:
                    member=label[len(base.text)+1:]
                    self.regs[reg_key(pre[2])]=Operand("fieldAddress",base.text,(base.kind,field.kind,member))
                st.pc+=4
                return OP_CONTINUE
            match = MEMORY.fullmatch(s)
            if not match:
                raise Gap("unsupported memory operand")
            reg,base,off = match.groups()
            base,off = self.read(base),int(off or "0",0)
            size = 1 if st.op.endswith("b") else 2 if st.op.endswith("h") else 16 if reg[0]=="q" else reg_width(reg)//8
            if st.op not in {"ldr","ldrb","ldrh","ldur","str","strb","strh","stur","sturb","sturh"}:
                raise Gap("unsupported load/store extension")
            if st.op.startswith("ld"):
                value = self.loaded(base,off,reg,size)
                self.regs["v"+reg[1:] if reg[0]=="q" else reg_key(reg)] = value
            elif base.kind=="char[]" and off>=32 and (off-32)%2==0 and size==2 and (off-32)//2<self.arrays.get(base.text,0):
                self.lines.append(f"{base.text}[{(off-32)//2}] = {as_value(self.layout,self.read(reg),'char')};")
            elif base.kind=="string[]" and off>=32 and (off-32)%8==0 and size==8 and (off-32)//8<self.arrays.get(base.text,0):
                self.lines.append(f"{base.text}[{(off-32)//8}] = {as_value(self.layout,self.read(reg),'string')};")
            elif base.kind=="object[]" and off>=32 and (off-32)%8==0 and size==8 and (off-32)//8<self.arrays.get(base.text,0):
                self.lines.append(f"{base.text}[{(off-32)//8}] = {as_value(self.layout,self.read(reg),'object')};")
            else:
                self.write(base,off,size,self.read(reg))
        else:
            return OP_UNHANDLED
