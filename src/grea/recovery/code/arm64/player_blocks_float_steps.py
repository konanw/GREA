"""Floating-point and vector compares, multiplies, lane operations and flag-setting arithmetic of a block body.

Mixin of ``player_blocks.Blocks``; ``body`` calls the handler with its loop state.
"""

import re
from dataclasses import replace

from .components import immediate, qualified
from .layout import Gap
from .lowering import reg_key, reg_width
from .player_blocks_support import condition, word
from .player_calls import Operand, as_value, number
from .player_flow_signals import OP_UNHANDLED


class FloatSteps:
    def float_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        args, f, op, s = st.args, st.f, st.op, st.s
        if op=="fcmp" and re.fullmatch(r"([sd])\d+, (?:\1\d+|#0\.0)",s):
            width=reg_width(args[0])
            converter="Int32BitsToSingle" if width==32 else "Int64BitsToDouble"
            values=[]
            for reg in args:
                if reg=="#0.0":
                    values.append(Operand("float" if width==32 else "double","0.0f" if width==32 else "0.0",width=width))
                    continue
                operand=f.read(reg)
                if operand.kind=="bits":
                    operand=f.local("float" if width==32 else "double",
                        f"global::System.BitConverter.{converter}({word(f,operand,width,True)})")
                values.append(operand)
            st.flags=op,*values,width
        elif op=="ccmp" and re.fullmatch(r"([wx])\d+, (?:\1\d+|#(?:0x[0-9a-f]+|\d+)), #(?:0x[0-9a-f]+|\d+), [a-z]{2}",s):
            width=reg_width(args[0])
            right=number(immediate(args[1]),width) if args[1].startswith("#") else f.read(args[1])
            previous=condition(f,st.flags,args[3])
            equal=condition(f,("cmp",f.read(args[0]),right,width),"eq")
            fallback="true" if immediate(args[2])&4 else "false"
            zero=f.local("bool",f"({previous} ? {equal} : {fallback})")
            st.flags="ccmp-zero",zero,number(0,32),32
        elif op in ("smull","umull") and re.fullmatch(r"x\d+, w(?:\d+|zr), w(?:\d+|zr)",s):
            signed=op=="smull"
            kind="long" if signed else "ulong"
            left,right=(word(f,f.read(arg),32,signed) for arg in args[1:])
            f.regs[reg_key(args[0])]=f.local(kind,f"unchecked(({kind})({left}) * ({right}))")
        elif op == "rev64" and (lanes := re.fullmatch(r"v(\d+)\.2s, v(\d+)\.2s", s)):
            value = f.read("d" + lanes[2])
            if value.kind != "ulong" or not isinstance(value.data, tuple) or value.data[0] != "adjacent32":
                raise Gap("unproven pair of 32-bit lanes")
            swapped = f.local("ulong", f"(({value.text} << 32) | ({value.text} >> 32))")
            f.regs["v" + lanes[1]] = replace(swapped, data=("adjacent32", value.data[2], value.data[1]))
        elif op == "st1" and (lane := re.fullmatch(r"\{v(\d+)\.s\}\[([01])\], \[(x\d+)\]", s)):
            value = f.read("d" + lane[1])
            address = f.read(lane[3])
            if value.kind != "ulong" or not isinstance(value.data, tuple) or value.data[0] != "adjacent32":
                raise Gap("unproven 32-bit SIMD lane store")
            if address.kind == "propertyAddress":
                owner, offset = address.data
                field, _ = f.get_field(Operand(owner, address.text), offset)
                kind = field.kind
            elif address.kind == "fieldAddress":
                kind = address.data[1]
            elif address.kind == "managedAddress":
                kind = address.data
            else:
                raise Gap("unproven SIMD lane destination")
            if kind not in ("int", "uint"):
                raise Gap("unsupported SIMD lane destination width")
            shift = " >> 32" if lane[2] == "1" else ""
            bits = Operand("uint", f"unchecked((uint)({value.text}{shift}))", width=32)
            f.write(address, 0, 4, bits)
        elif op=="fcsel" and re.fullmatch(r"([sd])\d+, \1\d+, \1\d+, [a-z]{2}",s):
            kind="float" if args[0].startswith("s") else "double"
            left,right=f.read(args[1]),f.read(args[2])
            test=condition(f,st.flags,args[3])
            f.regs[reg_key(args[0])]=f.local(kind,f"{test} ? {as_value(f.layout,left,kind)} : {as_value(f.layout,right,kind)}")
        elif op=="ldp" and (pair:=re.fullmatch(r"(s\d+), (s\d+), \[(x\d+)(?:, #(0x[\da-f]+|\d+))?\]",s)):
            base=f.read(pair[3])
            for index,reg in enumerate(pair.groups()[:2]):
                value=f.loaded(base,int(pair[4] or "0",0)+4*index,reg,4)
                if value.kind!="float": raise Gap("unproven floating pair field")
                f.regs[reg_key(reg)]=value
        elif op=="stp" and (pair:=re.fullmatch(r"(s\d+), (s\d+), \[(x\d+)(?:, #(0x[\da-f]+|\d+))?\]",s)):
            base=f.read(pair[3])
            offset=int(pair[4] or "0",0)
            if base.kind=="floatPairElement" and offset==32:
                from .player_aggregates import out_vector_members
                members=out_vector_members(f.layout,base.data,8)
                if len(members)!=2: raise Gap("unproven paired float element store")
                fields=", ".join(name+" = "+as_value(f.layout,f.read(register),"float") for name,register in zip(members,pair.groups()[:2]))
                f.lines.append(f"{base.text}.Item1[{base.text}.Item2] = new {qualified(f.layout,base.data)} {{ {fields} }};")
            else:
                for index,reg in enumerate(pair.groups()[:2]):
                    f.write(base,offset+4*index,4,f.read(reg))
        elif op=="subs" and len(args)==3 and re.fullmatch(r"[wx]\d+",args[0]) and args[1][0]==args[0][0]:
            width=reg_width(args[0])
            left=f.read(args[1])
            right=number(immediate(args[2]),width) if args[2].startswith("#") else f.read(args[2])
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",f"unchecked({word(f,left,width)} - {word(f,right,width)})")
            st.flags="cmp",left,right,width
        elif op=="adds" and re.fullmatch(r"([wx])\d+, \1\d+, (?:#(?:0x[0-9a-f]+|\d+)|\1(?:\d+|zr))",s):
            width=reg_width(args[0])
            left=f.read(args[1])
            right=number(immediate(args[2]),width) if args[2].startswith("#") else f.read(args[2])
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",f"unchecked({word(f,left,width)} + {word(f,right,width)})")
            st.flags="cmn",left,right,width
        elif op == "bics" and len(args) == 3:
            width = reg_width(args[0])
            if not all(reg_width(register) == width for register in args[1:]):
                raise Gap("mixed register widths in flag-setting bit clear")
            left, right = (f.read(register) for register in args[1:])
            kind = "uint" if width == 32 else "ulong"
            complement = f.local(kind, f"~({word(f, right, width)})")
            if args[0] not in ("wzr", "xzr"):
                f.regs[reg_key(args[0])] = f.local(kind, f"({word(f, left, width)} & {complement.text})")
            st.flags = "tst", left, complement, width
        else:
            return OP_UNHANDLED
