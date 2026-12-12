"""Unconditional branches, class readiness and null checks, exception exits and jump tables of a block body.

Mixin of ``player_blocks.Blocks``; ``body`` calls the handler with its loop state.
"""

import re
from dataclasses import replace

from .components import immediate, qualified
from .layout import Gap
from .lowering import reg_key, reg_width
from .player_blocks_support import array_type_mismatch_exit, word
from .player_calls import Operand, number
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED, Return


class ExitSteps:
    def exit_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        args, f, op, s = st.args, st.f, st.op, st.s
        if op=="b" and immediate(s) in f.ins:
            self.edge(immediate(s))
            return Return(None)
        elif (op=="cbz" and self.raises_null(immediate(args[-1]))
              and f.layout.is_ref(f.read(args[0]).kind)):
            value=f.read(args[0])
            f.lines.append(f"if (object.ReferenceEquals({value.text}, null)) throw new global::System.NullReferenceException();")
            f.regs["checkedReceiver"]=replace(value,data=("nullChecked",st.pc))
        elif op=="cbz" and (flag:=f.read(args[0])).kind=="classReady":
            target=immediate(args[1])
            tid=flag.data
            call=target
            receiver=f.regs.get("g0")
            if st.pc+4<target<=st.pc+36 and receiver==Operand("class",data=tid) and f.return_kind=="void":
                fast=[f.ins.get(offset) for offset in range(st.pc+4,target,4)]
                if (fast[-1]==("ret","") and all(i and i[0] in ("ldr","ldp") and "[sp" in i[1]
                        and not re.search(r"\b[wx]0\b",i[1]) for i in fast[:-1])
                        and [f.ins.get(target+4*k) for k in range(len(fast))]==[*fast[:-1],("b",f"#{f.helpers['classInit']:#x}")]):
                    f.touch_type(tid)
                    st.pc+=4
                    return OP_CONTINUE
            if (move:=f.ins.get(call)) and move[0]=="mov" and (reg:=re.fullmatch(r"x0, (x\d+)",move[1])):
                receiver=f.read(reg[1])
                call+=4
            fast_op,fast=f.ins.get(st.pc+4,("",""))
            slow_op,slow=f.ins.get(call+4,("",""))
            if (receiver==Operand("class",data=tid) and f.ins.get(call)==("bl",f"#{f.helpers['classInit']:#x}")
                    and (fast_op,slow_op) in (("tbz","tbnz"),("tbnz","tbz"),("cbz","cbnz"),("cbnz","cbz"))
                    and fast.rsplit(", ",1)[0]==slow.rsplit(", ",1)[0]
                    and re.fullmatch(r"[wx](?:19|2[0-8])",fast.split(", ")[0])
                    and immediate(fast.rsplit(", ",1)[1])==call+8 and immediate(slow.rsplit(", ",1)[1])==st.pc+8
                    and not any(lo<=call<hi for lo,hi,_,_ in f.eh)):
                # Duplicated complementary tests converge on the same two successors.
                f.touch_type(tid)
                f.clobber()
                st.flags=None
                st.pc+=4
                return OP_CONTINUE
            if (not isinstance(tid,int) or f.has_static_ctor(tid) not in f.allowed or f.layout.types[tid]["genericContainerIndex"]>=0 or
                    receiver!=Operand("class",data=tid) or f.ins.get(call)!=("bl",f"#{f.helpers['classInit']:#x}")):
                raise Gap("unproven separate class initialization branch")
            f.tracked_class_initializers.add(tid)
            self.conditional_edge(f"!{qualified(f.layout,tid)}.GreaCompiler_ClassInitialization.Completed",target,st.pc+4)
            return Return(None)
        elif op=="cbnz" and (flag:=f.read(args[0])).kind=="classReady":
            from .player_flow import SeparateClassGuard
            dest=immediate(args[1])
            st.saved=f.regs.copy()
            try:
                next_pc=f.class_guard(flag,dest)
                if next_pc<=st.pc:
                    self.edge(next_pc)
                    return Return(None)
                st.pc=next_pc
            except SeparateClassGuard:
                f.regs=st.saved
                tid=flag.data
                if (not isinstance(tid,int) or f.has_static_ctor(tid) not in f.allowed or
                        f.layout.types[tid]["genericContainerIndex"]>=0 or any(lo<=st.pc<hi for lo,hi,_,_ in f.eh)):
                    raise
                f.tracked_class_initializers.add(tid)
                self.conditional_edge(f"{qualified(f.layout,tid)}.GreaCompiler_ClassInitialization.Completed",dest,st.pc+4)
                return Return(None)
            st.flags=None
            return OP_CONTINUE
        elif op=="bl" and immediate(s)==f.helpers["classInit"] and f.read("x0").kind=="class" and not any(lo<=st.pc<hi for lo,hi,_,_ in f.eh):
            f.touch_type(f.read("x0").data)
            f.clobber()
            st.flags=None
        elif op=="cbz" and f.read(args[0]).kind=="allocation" and self.raises_null(immediate(args[-1])):
            pass
        elif op=="cbnz" and f.read(args[0]).kind=="allocation" and self.raises_null(st.pc+4):
            self.edge(immediate(args[-1]))
            return Return(None)
        elif (op in ("tbz","tbnz") and args[1]=="#0" and (ready:=f.read(args[0])).kind=="readyBit"
              and ("setup",ready.data) in f.guards):
            self.edge(immediate(args[-1]) if op=="tbnz" else st.pc+4)
            return Return(None)
        elif (op == "cbz" or op == "tbz" and args[1] == "#0") and (flag := f.read(args[0])).kind == "classNeedsSetup":
            destination = immediate(args[-1])
            if not st.pc < destination <= st.pc + 16 or any(lo < destination and st.pc < hi for lo, hi, _, _ in f.eh):
                raise Gap("unproven inverted class setup branch")
            f.setup_guard(flag, destination)
            self.edge(destination)
            return Return(None)
        elif op in ("cbz","cbnz","tbz","tbnz") and (value:=f.read(args[0])).kind not in ("flag","classReady","classSetupFlag","allocation") and not (
                op=="cbz" and f.ins.get(immediate(args[-1]))==("bl",f"#{f.helpers['nullException']:#x}")
                and self.raises_null(immediate(args[-1]))):
            dest=immediate(args[-1])
            if op=="cbz" and f.object_array_store(args[0],dest):
                st.pc=dest
                st.flags=None
                return OP_CONTINUE
            if value.kind=="bits":
                test=value.data if op.startswith("cb") else value.data&(1<<immediate(args[1]))
                self.edge(dest if bool(test)==(op in ("cbnz","tbnz")) else st.pc+4)
                return Return(None)
            if f.layout.is_ref(value.kind):
                if op not in ("cbz","cbnz"): raise Gap("bit test on a managed object")
                predicate=("" if op=="cbz" else "!")+f"object.ReferenceEquals({value.text}, null)"
            else:
                width=reg_width(args[0])
                test=word(f,value,width)
                if op in ("tbz","tbnz"): test=f"({test} & {word(f,number(1<<immediate(args[1]),width),width)})"
                predicate=f"({test} {'==' if op in ('cbz','tbz') else '!='} 0)"
            def zero(taken):
                if op in ("cbz","cbnz") and taken==(op=="cbz"):
                    bits=number(0,reg_width(args[0]))
                    if bits.width==64 and value.text and f.layout.is_ref(value.kind):
                        for key,alias in f.regs.items():
                            if key.startswith("g") and alias==value: f.regs[key]=bits
                    f.regs[reg_key(args[0])]=bits
            self.conditional_edge(predicate,dest,st.pc+4,zero)
            return Return(None)
        elif op=="bl" and immediate(s)==f.helpers.get("indexOutOfRangeException"):
            f.lines.append("throw new global::System.IndexOutOfRangeException();")
            return Return(None)
        elif op=="bl" and array_type_mismatch_exit(f, st.pc, immediate(s)):
            f.lines.append("throw new global::System.ArrayTypeMismatchException();")
            return Return(None)
        elif op=="bl" and immediate(s)==f.helpers["nullException"] and self.raises_null(st.pc):
            f.lines.append("throw new global::System.NullReferenceException();")
            return Return(None)
        elif op=="br" and (target:=f.read(s)).kind=="jumpTable":
            self.switch(target)
            return Return(None)
        else:
            return OP_UNHANDLED
