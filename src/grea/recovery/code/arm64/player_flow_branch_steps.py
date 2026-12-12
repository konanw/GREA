"""Compares and conditional branches of a Player method.

Mixin of ``player_flow.PlayerFlow``; ``region`` calls the handler with its loop state.
"""

import re

from .components import immediate
from .layout import Gap
from .player_calls import Operand
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED, Return


class BranchSteps:
    def branch_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        depth, end, s = st.depth, st.end, st.s
        if st.op=="cmp" and st.args[1].startswith("#") and self.read(st.args[0]).kind=="bits":
            source=self.read(st.args[0]); other=immediate(st.args[1]) & ((1<<source.width)-1)
            branch,label=self.ins.get(st.pc+4,("",""))
            choices={"b.eq":source.data==other,"b.ne":source.data!=other,"b.ls":source.data<=other,
                     "b.hi":source.data>other,"b.lo":source.data<other,"b.hs":source.data>=other}
            if branch not in choices: raise Gap("unproven constant comparison continuation")
            dest=immediate(label)
            if not self.low<=dest<self.end or dest<=st.pc: raise Gap("unresolved constant comparison target")
            st.pc=dest if choices[branch] else st.pc+8
            return OP_CONTINUE
        elif (st.op == "cmp" and getattr(self, "base_call", None) is not None and re.fullmatch(r"w\d+, w\d+", s)
              and (jump := self.ins.get(st.pc + 4)) and jump[0] in ("b.hs", "b.lo")
              and st.pc + 4 < (destination := immediate(jump[1])) < self.end
              and not any(lo < destination and st.pc < hi for lo, hi, _, _ in self.eh)):
            from .player_blocks import condition

            left, right = map(self.read, st.args)
            predicate = condition(self, ("cmp", left, right, 32), "lo" if jump[0] == "b.hs" else "hs")
            self.pc = st.pc + 4
            continuation = self.conditional(None, jump[0], destination, depth, condition=predicate)
            if continuation is None:
                return Return(True)
            st.pc = continuation
            return OP_CONTINUE
        elif st.op in ("cbz","cbnz","tbnz","tbz"):
            destination = immediate(st.args[-1])
            v = self.read(st.args[0])
            if st.op in ("tbz","tbnz") and st.args[1]=="#0" and v.kind=="bool":
                st.op = "cbz" if st.op=="tbz" else "cbnz"
            if not st.pc < destination < self.end:
                if (self.low<=destination<st.pc and st.op in ("cbz","cbnz") and
                        all(st.pc<lo for lo,_,_,_ in self.eh) and self.early_return(v,st.op,destination)):
                    st.pc+=4
                    return OP_CONTINUE
                raise Gap("branch outside region")
            if st.op in ("cbnz","cbz") and v.text in self.arrays:
                # A successful CLR newarr always returns a non-null reference.
                st.pc=destination if st.op=="cbnz" else st.pc+4
                return OP_CONTINUE
            if st.op in ("cbnz","cbz") and v.kind=="string" and v.text.startswith('"'):
                st.pc=destination if st.op=="cbnz" else st.pc+4
                return OP_CONTINUE
            if st.op in ("cbnz","cbz") and v.kind=="bits":
                if (v.data!=0)==(st.op=="cbnz"):
                    st.pc=destination
                else:
                    st.pc+=4
                return OP_CONTINUE
            if (st.op == "tbnz" and st.args[1]=="#0" or st.op == "cbnz") and v.kind=="flag":
                st.pc = self.metadata_guard(v,destination)
                return OP_CONTINUE
            if st.op=="cbz" and self.object_array_store(st.args[0],destination):
                st.pc = destination+8
                return OP_CONTINUE
            if st.op in ("tbnz","tbz") and st.args[1]=="#0" and v.kind=="readyBit" and ("setup",v.data) in self.guards:
                st.pc=destination if st.op=="tbnz" else st.pc+4
                return OP_CONTINUE
            if st.op=="tbnz" and st.args[1]=="#0" and v.kind=="classSetupFlag":
                self.setup_guard(v,destination)
                st.pc = destination
                return OP_CONTINUE
            if st.op == "cbnz" and v.kind == "classReady":
                st.pc = self.class_guard(v,destination)
                return OP_CONTINUE
            if st.op in ("cbz","cbnz") and destination>end and self.early_return(v,st.op,destination):
                st.pc+=4
                return OP_CONTINUE
            if st.op == "cbz" and self.ins[destination] == ("bl",f"#{self.helpers['nullException']:#x}"):
                if v.kind != "allocation":
                    if not self.layout.is_ref(v.kind) or not v.text:
                        raise Gap("null guard on non-reference")
                    self.lines.append(f"if (object.ReferenceEquals({v.text}, null)) throw new global::System.NullReferenceException();")
                    self.regs["checkedReceiver"]=Operand(v.kind,v.text,("nullChecked",st.pc))
            else:
                if st.op not in ("cbz","cbnz") or destination > end:
                    raise Gap("branch outside conditional region")
                st.pc = self.conditional(v,st.op,destination,depth)
                if st.pc is None:
                    return Return(True)
                return OP_CONTINUE
        else:
            return OP_UNHANDLED
