"""Integer compares, conditional branches and conditional selects of a block body.

Mixin of ``player_blocks.Blocks``; ``body`` calls the handler with its loop state.
"""

import re
from dataclasses import replace

from .components import immediate, qualified
from .layout import Gap
from .lowering import reg_key, reg_width
from .player_blocks_support import condition, word
from .player_calls import Operand, as_value, number, packed_color32
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED, Return


class CompareSteps:
    def compare_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        args, f, op, s = st.args, st.f, st.op, st.s
        if op in ("cmp","cmn","tst"):
            width=reg_width(args[0])
            rhs=number(immediate(args[1]),width) if args[1].startswith("#") else f.read(args[1])
            if op == "cmp" and rhs.kind == "stackGuard" and f.read(args[0]) == rhs:
                _, epilogue, failure = rhs.data
                if st.pc != epilogue + 8 or f.ins.get(st.pc + 4) != ("b.ne", f"#{failure:#x}"):
                    raise Gap("unproven stack guard comparison")
                self.edge(st.pc + 8)
                return Return(None)
            if (op in ("cmp","cmn") and len(args)==3 and args[1].startswith("#") and args[2]=="lsl #12"
                    and 0<=rhs.data<4096):
                rhs=number(rhs.data<<12,width)
            elif len(args)==3 and args[2] in ("uxtb","uxth") and width==32 and args[1].startswith("w"):
                mask=255 if args[2]=="uxtb" else 65535
                rhs=f.local("uint",f"({word(f,rhs,32)} & {mask}u)")
            elif len(args)>2:
                if len(args)!=3 or args[2] not in ("sxtw","uxtw") or width!=64 or not args[1].startswith("w"):
                    raise Gap("unsupported comparison extension")
                signed=args[2]=="sxtw"
                rhs=f.local("long" if signed else "ulong",word(f,rhs,32,signed))
            if op=="cmp" and f.read(args[0]).kind=="runtimeDepth" and rhs.kind=="typeDepth":
                self.class_test(st.pc,f.read(args[0]),rhs)
                return Return(None)
            if op=="cmp" and f.read(args[0]).kind=="runtimeClass" and rhs.kind=="class":
                actual=f.read(args[0])
                jump,target=f.ins.get(st.pc+4,("",""))
                kind=rhs.data
                f.include_reference(kind)
                spelling=qualified(f.layout,kind)
                if jump=="csel":
                    out,src,zero,predicate=target.split(", ")
                    value=f.read(src)
                    if (value.text!=actual.text or value.kind!=actual.data or not f.layout.is_ref(kind) or
                            zero!="xzr" or predicate!="eq" or not out.startswith("x")):
                        raise Gap("unproven exact-type conditional cast")
                    f.regs[reg_key(out)]=f.local(kind,f"{value.text}.GetType() == typeof({spelling}) ? ({spelling})(object){value.text} : null")
                    self.edge(st.pc+8)
                    return Return(None)
                if jump not in ("b.eq","b.ne"): raise Gap("unsupported exact-type comparison")
                def refine(hit):
                    if not hit: return
                    for reg,value in list(f.regs.items()):
                        if value.kind!=actual.data or value.text!=actual.text: continue
                        f.regs[reg]=(Operand(kind,f"(({spelling}){value.text})") if f.layout.is_ref(kind)
                                     else replace(value,data=("box",kind)))
                success,miss=(immediate(target),st.pc+8) if jump=="b.eq" else (st.pc+8,immediate(target))
                self.conditional_edge(f"({actual.text}.GetType() == typeof({spelling}))",success,miss,refine)
                return Return(None)
            if op=="cmp" and f.read(args[0]).kind=="runtimeElementClass" and rhs.kind=="elementClass":
                actual=f.read(args[0])
                jump,move,call=(f.ins.get(st.pc+i,("","")) for i in (4,8,12))
                if move[0]=="mov" and re.fullmatch(r"x(?:[1-9]|[12][0-9]), x0",move[1]) and call[0]=="mov" and call[1].split(", ")[-1]!=move[1].split(", ")[0]:
                    move,call=call,f.ins.get(st.pc+16,("",""))
                kind=rhs.data
                unbox=("bl",f"#{f.helpers.get('unbox',-1):#x}")
                if move==unbox:
                    source=f.read("x0")
                elif move[0]=="mov" and move[1].startswith("x0, x") and call==unbox:
                    source=f.read(move[1].split(", ")[1])
                else:
                    raise Gap("unproven unboxing type test")
                if jump[0]!="b.ne" or kind not in ("bool","int","uint","long","ulong") or source.kind!="object" or source.text!=actual.text:
                    raise Gap("unbox receiver differs from its type test")
                def boxed(hit):
                    if hit:
                        for name,value in list(f.regs.items()):
                            if value==source: f.regs[name]=replace(value,data=("box",kind))
                self.conditional_edge(f"({actual.text} is {kind})",st.pc+8,immediate(jump[1]),boxed)
                return Return(None)
            if op=="cmp" and f.read(args[0]).kind=="elementClass" and f.read(args[0])==rhs:
                if f.ins.get(st.pc+4,("",""))[0] not in ("b.eq","b.ne"):
                    raise Gap("unsupported identity comparison on a class member")
                cmp_op,dest=f.ins[st.pc+4]
                self.edge(immediate(dest) if cmp_op=="b.eq" else st.pc+8)
                return Return(None)
            st.flags=op,f.read(args[0]),rhs,width
        elif op.startswith("b."):
            cond=op[2:]
            if st.flags and st.flags[0]=="cmp" and cond in ("eq","ne") and st.flags[1].kind==st.flags[2].kind=="bits":
                mask=(1<<st.flags[3])-1
                equal=(st.flags[1].data&mask)==(st.flags[2].data&mask)
                self.edge(immediate(s) if equal==(cond=="eq") else st.pc+4)
                return Return(None)
            expression=condition(f,st.flags,cond)
            def bound(taken):
                if st.flags[0]!="cmp" or st.flags[2].kind!="bits" or st.flags[3]!=32: return
                maximum=st.flags[2].data
                if cond=="eq" and not taken and st.flags[1].kind=="byte" and maximum==255: maximum-=1
                elif (cond,taken) not in (("hi",False),("ls",True)) or maximum>255: return
                for name,value in f.regs.items():
                    if value==st.flags[1] and value.text: f.regs[name]=replace(value,data=("bound",maximum))
            self.conditional_edge(expression,immediate(s),st.pc+4,bound)
            return Return(None)
        elif op in ("cset","csel","csinc","csneg","csinv","cinc","cneg","cinv"):
            if (op == "cset" and args[0].startswith("w") and args[1] == "eq" and st.flags
                    and st.flags[0] == "tst" and st.flags[1].kind == "classSetupFlag" and st.flags[2] == number(1, 32)):
                f.regs[reg_key(args[0])] = Operand("classNeedsSetup", data=st.flags[1].data, width=32)
                st.pc += 4
                return OP_CONTINUE
            predicate=condition(f,st.flags,args[-1])
            width=reg_width(args[0])
            dest=reg_key(args[0])
            if op == "csel" and width == 64 and args[-1] in ("eq", "ne"):
                memory_op, operands = f.ins.get(st.pc + 4, ("", ""))
                load = memory_op == "ldr" and re.fullmatch(rf"x\d+, \[{args[0]}\]", operands)
                store = memory_op == "str" and re.fullmatch(rf"w(?:\d+|zr), \[{args[0]}\]", operands)
                after_guard = f.ins.get(st.pc + 8, ("", ""))
                guard = re.fullmatch(r"(x\d+), (#[\da-fx]+)", operands) if memory_op == "cbz" else None
                color_load = (guard and guard[1] != args[0] and self.raises_null(immediate(guard[2]))
                              and after_guard[0] == "ldr" and re.fullmatch(rf"w\d+, \[{args[0]}\]", after_guard[1]))
                if color_load or (load or store) and "nzcv" not in self.live.get(st.pc + 4, ()):
                    left, right = f.read(args[1]), f.read(args[2])
                    addresses = ("slot", "fieldAddress", "propertyAddress", "managedAddress", "literalAddress")
                    writable = left.kind == right.kind == "managedAddress" and left.data == right.data and left.data in ("int", "uint")
                    color_select = False
                    if color_load and {left.kind, right.kind} == {"static", "managedAddress"}:
                        static, address = (left, right) if left.kind == "static" else (right, left)
                        field, _ = f.get_field(static, 0)
                        origin = f.this_addresses.get(address.text)
                        color_select = (origin is not None and origin[0] == static
                                        and field.kind == address.data and packed_color32(f.layout, field.kind))
                    if (load and left.kind in addresses and right.kind in addresses) or (store and writable) or color_select:
                        def select(taken):
                            f.regs[dest] = left if taken else right

                        self.conditional_edge(predicate, st.pc + 4, st.pc + 4, select)
                        return Return(None)
            if op=="cset":
                f.regs[dest]=f.local("bool",predicate)
            elif op=="cinc":
                source=word(f,f.read(args[1]),width)
                unit="1u" if width==32 else "1UL"
                f.regs[dest]=f.local("uint" if width==32 else "ulong",f"({predicate} ? unchecked({source} + {unit}) : {source})")
            elif op=="cneg":
                source=word(f,f.read(args[1]),width)
                zero="0u" if width==32 else "0UL"
                f.regs[dest]=f.local("uint" if width==32 else "ulong",f"({predicate} ? unchecked({zero} - {source}) : {source})")
            elif op=="csneg":
                left,right=(word(f,f.read(reg),width) for reg in args[1:3])
                zero="0u" if width==32 else "0UL"
                f.regs[dest]=f.local("uint" if width==32 else "ulong",f"({predicate} ? {left} : unchecked({zero} - {right}))")
            elif op=="csinc":
                left,right=(word(f,f.read(reg),width) for reg in args[1:3])
                unit="1u" if width==32 else "1UL"
                f.regs[dest]=f.local("uint" if width==32 else "ulong",f"({predicate} ? {left} : unchecked({right} + {unit}))")
            elif op in ("cinv", "csinv"):
                left = word(f, f.read(args[1]), width)
                if op == "cinv":
                    yes, no = f"~({left})", left
                else:
                    right = word(f, f.read(args[2]), width)
                    yes, no = left, f"~({right})"
                f.regs[dest] = f.local("uint" if width == 32 else "ulong", f"({predicate} ? {yes} : {no})")
            else:
                left,right=(f.read(arg) for arg in args[1:3])
                next_op,next_args=f.ins.get(st.pc+4,("",""))
                if next_op in ("ldr", "ldrb") and self.selected_field_load(args[0],next_op,next_args,predicate,left,right,st.pc):
                    st.pc+=8
                    return OP_CONTINUE
                if left.kind in ("slot","literalAddress") and right.kind in ("slot","literalAddress"):
                    a,b=(self.literal_pointer(v) for v in (left,right))
                    value=f.local("string",f"({predicate} ? {a} : {b})")
                    f.regs[dest]=Operand("literalAddress",value.text)
                    st.pc+=4
                    return OP_CONTINUE
                refs=[v.kind for v in (left,right) if f.layout.is_ref(v.kind)]
                if refs:
                    kind=refs[0]
                    a,b=(as_value(f.layout,v,kind) for v in (left,right))
                    f.regs[dest]=f.local(kind,f"({predicate} ? {a} : {b})")
                    st.pc+=4
                    return OP_CONTINUE
                k="uint" if width==32 else "ulong"
                a,b=(word(f,f.read(arg),width) for arg in args[1:3])
                f.regs[dest]=f.local(k,f"({predicate} ? {a} : {b})")
        else:
            return OP_UNHANDLED
