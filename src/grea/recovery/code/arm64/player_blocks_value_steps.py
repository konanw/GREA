"""Conversions, vector moves and lanes, loads, stores and the arithmetic fallback of a block body.

Mixin of ``player_blocks.Blocks``; ``body`` calls the handler with its loop state.
"""

import re
import struct

from .layout import Gap
from .lowering import reg_key, reg_width
from .player_blocks_support import pack_words, unpack_words, word
from .player_calls import Operand, as_value, number
from .player_flow_signals import OP_CONTINUE, Return


class ValueSteps:
    def value_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        args, f, op, s = st.args, st.f, st.op, st.s
        if op in ("scvtf","ucvtf") and re.fullmatch(r"[sd]\d+, [wxsd]\d+",s):
            kind="float" if args[0][0]=="s" else "double"
            v=f.read(args[1])
            if args[1][0] in "sd" and v.kind in ("float","double"):
                if v.kind!=("float" if args[1][0]=="s" else "double"):
                    raise Gap("unproven floating register bit width")
                conversion="SingleToInt32Bits" if args[1][0]=="s" else "DoubleToInt64Bits"
                v=f.local("int" if args[1][0]=="s" else "long",f"global::System.BitConverter.{conversion}({v.text})")
            f.regs[reg_key(args[0])]=f.local(kind,f"({kind})({word(f,v,reg_width(args[1]),op=='scvtf')})")
        elif op=="fcvt" and re.fullmatch(r"s\d+, d\d+",s) and (source:=f.read(args[1])).kind=="double":
            f.regs[reg_key(args[0])]=f.local("float",f"(float)({source.text})")
        elif op=="fcvtzs" and re.fullmatch(r"[wx]\d+, [sd]\d+",s) and (source:=f.read(args[1])).kind in ("float","double"):
            if source.kind!=("float" if args[1][0]=="s" else "double"):
                raise Gap("unproven floating register bit width")
            value=source.text
            kind="int" if args[0][0]=="w" else "long"
            converted=f"{source.kind}.IsNaN({value}) ? 0 : {value} >= {kind}.MaxValue ? {kind}.MaxValue : {value} <= {kind}.MinValue ? {kind}.MinValue : ({kind}){value}"
            f.regs[reg_key(args[0])]=f.local(kind,converted)
        elif op in ("frintp","fcvtps") and len(args)==2 and re.fullmatch(r"s\d+",args[1]) and (source:=f.read(args[1])).kind=="float":
            ceiling=f"global::System.Math.Ceiling({source.text})"
            if op=="frintp" and args[0].startswith("s"):
                f.regs[reg_key(args[0])]=f.local("float","(float)"+ceiling)
            elif op=="fcvtps" and args[0].startswith("w"):
                n=f.local("double",ceiling).text
                f.regs[reg_key(args[0])]=f.local("int",f"double.IsNaN({n}) ? 0 : {n} >= int.MaxValue ? int.MaxValue : {n} <= int.MinValue ? int.MinValue : (int){n}")
            else: raise Gap("unsupported floating rounding destination")
        elif op=="mov" and (vector:=re.fullmatch(r"v(\d+)\.16b, v(\d+)\.16b",s)):
            value=f.regs.get("v"+vector[2])
            if value is None: raise Gap("unproven vector move source")
            f.regs["v"+vector[1]]=value
        elif op=="ldp" and (chunks:=re.fullmatch(r"q(\d+), q(\d+), \[(x\d+)(?:, #(0x[\da-f]+|\d+))?\]",s)) and f.read(chunks[3]).kind=="byval":
            from .player_aggregates import indirect_size
            source=f.read(chunks[3])
            offset=int(chunks[4] or "0",0)
            if offset%16 or offset+32>indirect_size(f,source.data): raise Gap("out-of-range record copy")
            for i,reg in enumerate(chunks.groups()[:2]):
                f.regs["v"+reg]=Operand("recordPart",source.text,(source.data,offset+16*i),128)
        elif op in ("stp","ldp") and (chunks:=re.fullmatch(r"q(\d+), q(\d+), \[sp(?:, #(0x[\da-f]+|\d+))?\]",s)) and (
                op=="stp" and all(f.regs.get("v"+n,Operand("unknown")).kind=="recordPart" for n in chunks.groups()[:2]) or
                op=="ldp" and all(getattr(f.frame.slots.get((f.frame.sp+int(chunks[3] or "0",0)+16*i,16)),"kind",None)=="recordPart" for i in (0,1))):
            offset=f.frame.sp+int(chunks[3] or "0",0)
            for i,reg in enumerate(chunks.groups()[:2]):
                if op=="stp": f.frame.store(offset+16*i,16,f.regs["v"+reg])
                else: f.regs["v"+reg]=f.frame.load(offset+16*i,16)
        elif op in ("str","stur","ldr","ldur") and (spill:=re.fullmatch(r"q(\d+), \[sp(?:, #(0x[\da-f]+|\d+))?\]",s)):
            offset=f.frame.sp+int(spill[2] or "0",0)
            if op.startswith("st"):
                source=f.regs.get("v"+spill[1])
                if not source or source.kind not in ("bits","simdLow64","recordPart") or source.width not in (64,128): raise Gap("unproven SIMD register spill")
                st.saved=Operand("simdLow64",data=source.data,width=128) if source.width==64 else source
                f.frame.store(offset,16,st.saved)
            else:
                source=f.frame.load(offset,16)
                if source.kind not in ("bits","simdLow64","recordPart"): raise Gap("unproven SIMD register reload")
                f.regs["v"+spill[1]]=source
        elif op == "mov" and (lane := re.fullmatch(r"v(\d+)\.s\[1\], (w(?:\d+|zr))", s)):
            low = f.read("s" + lane[1])
            low_word = (f"unchecked((uint)global::System.BitConverter.SingleToInt32Bits({low.text}))"
                        if low.kind == "float" else word(f, low, 32))
            high_word = word(f, f.read(lane[2]), 32)
            f.regs["v" + lane[1]] = pack_words(f, low_word, high_word, "uint")
        elif op == "scvtf" and (lanes := re.fullmatch(r"v(\d+)\.2s, v(\d+)\.2s", s)):
            words = unpack_words(f.read("d" + lanes[2]))
            converted = [f"unchecked((uint)global::System.BitConverter.SingleToInt32Bits((float)unchecked((int)({bits}))))"
                         for bits in words]
            f.regs["v" + lanes[1]] = pack_words(f, *converted, "float")
        elif op == "fmov" and (lanes := re.fullmatch(r"v(\d+)\.2s, #(-?\d+\.\d+)", s)):
            bits = struct.pack("<f", float(lanes[2]))
            f.regs["v" + lanes[1]] = number(int.from_bytes(bits * 2, "little"), 64)
        elif op == "fdiv" and (lanes := re.fullmatch(r"v(\d+)\.2s, v(\d+)\.2s, v(\d+)\.2s", s)):
            left, right = (unpack_words(f.read("d" + reg)) for reg in lanes.groups()[1:])
            result = []
            for numerator, denominator in zip(left, right):
                convert = "global::System.BitConverter.Int32BitsToSingle"
                quotient = f"{convert}(unchecked((int)({numerator}))) / {convert}(unchecked((int)({denominator})))"
                result.append(f"unchecked((uint)global::System.BitConverter.SingleToInt32Bits({quotient}))")
            f.regs["v" + lanes[1]] = pack_words(f, *result, "float")
        elif op=="add" and (lanes:=re.fullmatch(r"v(\d+)\.2s, v(\d+)\.2s, v(\d+)\.2s",s)):
            left,right=(f.regs.get("v"+n) for n in lanes.groups()[1:])
            if not all(v and v.kind in ("bits","simdLow64") and v.width>=64 for v in (left,right)): raise Gap("unproven packed integer lanes")
            mask=0xffffffff
            summed=sum((((left.data>>shift)+(right.data>>shift))&mask)<<shift for shift in (0,32))
            f.regs["v"+lanes[1]]=number(summed,64)
        elif op=="smov" and (lane:=re.fullmatch(r"(x\d+), v(\d+)\.s\[([0-3])\]",s)):
            src=f.regs.get("v"+lane[2])
            if (not src or src.kind not in ("bits","simdLow64") or
                    32*(int(lane[3])+1)>(64 if src.kind=="simdLow64" else src.width)): raise Gap("unbound signed SIMD lane")
            value=(src.data>>(32*int(lane[3])))&0xffffffff
            f.regs[reg_key(lane[1])]=number(value if value<0x80000000 else value-(1<<32),64)
        elif op=="fmov" and (lane:=re.fullmatch(r"(w\d+), s(\d+)",s)):
            src=f.regs.get("v"+lane[2])
            if src and src.kind in ("bits","simdLow64") and src.width>=32: f.regs[reg_key(lane[1])]=number(src.data,32)
            elif src and src.kind=="float": f.regs[reg_key(lane[1])]=f.local("int",f"global::System.BitConverter.SingleToInt32Bits({src.text})")
            else: raise Gap("unbound low SIMD word")
        elif op=="fneg" and re.fullmatch(r"([sd])\d+, \1\d+",s):
            kind="float" if args[0][0]=="s" else "double"
            f.regs[reg_key(args[0])]=f.local(kind,"-("+as_value(f.layout,f.read(args[1]),kind)+")")
        elif (op=="fabs" and re.fullmatch(r"([sd])\d+, \1\d+",s)
              or op=="fabd" and re.fullmatch(r"([sd])\d+, \1\d+, \1\d+",s)):
            single=args[0].startswith("s")
            kind="float" if single else "double"
            integer="int" if single else "long"
            tobits,frombits=("SingleToInt32Bits","Int32BitsToSingle") if single else ("DoubleToInt64Bits","Int64BitsToDouble")
            source=as_value(f.layout,f.read(args[1]),kind)
            if op=="fabd":
                source=f.local(kind,f"{source} - {as_value(f.layout,f.read(args[2]),kind)}").text
            bits=f"global::System.BitConverter.{tobits}({source}) & {integer}.MaxValue"
            f.regs[reg_key(args[0])]=f.local(kind,f"global::System.BitConverter.{frombits}({bits})")
        elif op in ("sxtw","uxtw") and re.fullmatch(r"x\d+, w\d+",s):
            f.regs[reg_key(args[0])]=f.local("long" if op=="sxtw" else "ulong",word(f,f.read(args[1]),32,op=="sxtw"))
        elif (op=="ldp" and (pair:=re.fullmatch(r"(x\d+), (x\d+), \[sp, #(0x[\da-f]+|\d+)\]",s)) and
              (state:=f.frame.slots.get((f.frame.sp+int(pair[3],0)-16,40))) and state.kind=="enumerator"):
            owner,variable=state.data
            for dest,kind,member in zip(pair.groups()[:2],owner.arguments,("Key","Value")):
                f.regs[reg_key(dest)]=f.local(kind,variable+".Current."+member)
        elif op in ("ldr","ldrb") and self.type_load(op,s):
            pass
        elif op in ("ldrsw","ldrsh") and (m:=re.fullmatch(r"([wx]\d+), \[(x\d+)(?:, #(0x[\da-f]+))?\]",s)):
            field=f.loaded(f.read(m[2]),int(m[3] or "0",0),"w"+m[1][1:],4 if op=="ldrsw" else 2)
            value=word(f,field,32,True)
            if op=="ldrsh": value=f"unchecked((short)({value}))"
            f.regs[reg_key(m[1])]=f.local("long" if m[1][0]=="x" else "int",value)
        elif op=="stp" and (m:=re.fullmatch(r"(w(?:\d+|zr)), (w(?:\d+|zr)), \[(x\d+), #(0x[\da-f]+)\]",s)):
            base=f.read(m[3])
            for i,reg in enumerate((m[1],m[2])): f.write(base,int(m[4],0)+4*i,4,f.read(reg))
        elif self.arithmetic(op,args):
            if op=="ldr" and (table:=f.regs.get(reg_key(args[0]))) and table.kind=="methodSlotTable":
                index,slots=table.data
                cases={}
                for i,slot in enumerate(slots):
                    cases.setdefault(slot,[]).append(i)
                def visit(slot):
                    key=reg_key(args[0])
                    f.regs[key]=Operand("slot",data=slot)
                    try:
                        self.edge(st.pc+4)
                    finally:
                        f.regs[key]=table
                self.switch_edges(index,cases,visit)
                return Return(None)
        else:
            result=self.instruction(st.pc,op,s)
            if result is True: return Return(None)
            if type(result) is int:
                st.flags=None
                st.pc=result
                return OP_CONTINUE
            if op in ("bl","blr"): st.flags=None
