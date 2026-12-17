"""Emit typed CLR locals and explicit edges for bounded AArch64 control-flow graphs."""

from collections import deque
from dataclasses import replace
import json
import re


from .components import immediate, qualified
from .layout import ClosedReference, OutStruct, RefClass, ReferenceVector, ValueVector, Gap, MATRIX_TYPES, VECTOR_TYPES
from .lowering import reg_key, reg_width
from .player_calls import Operand, as_value, number
from .player_enumerators import transfer
from .player_blocks_support import array_type_mismatch_exit, live_inputs, word, floating_extreme, condition
from .player_blocks_float_steps import FloatSteps
from .player_blocks_compare_steps import CompareSteps
from .player_blocks_exit_steps import ExitSteps
from .player_blocks_value_steps import ValueSteps
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED, Return


class _BodyState:
    """Loop state of one `Blocks.body` call that its handlers share (former locals)."""
    __slots__ = (
        'args', 'f', 'flags', 'op', 'pc', 's', 'saved',
    )


class Blocks(FloatSteps, CompareSteps, ExitSteps, ValueSteps):
    def __init__(self,flow,switch_targets=None):
        self.flow=flow
        flow.blocks=self
        self.live=live_inputs(flow,switch_targets)
        self.switch_targets={}
        self.pending=deque()
        self.states={}
        self.declarations=[]
        self.labels={immediate(s.split(", ")[-1]) for op,s in flow.ins.values()
                     if op.startswith("b.") or op in ("b","cbz","cbnz","tbz","tbnz")}
        self.labels.intersection_update(flow.ins)

    def raises_null(self,pc):
        f=self.flow
        instruction=f.ins.get(pc)
        if instruction and instruction[0]=="b":
            pc=immediate(instruction[1])
            instruction=f.ins.get(pc)
        if instruction!= ("bl", f"#{f.helpers['nullException']:#x}"):
            return False
        from .player_eh import captured_catch_continuation

        for site in getattr(f, "eh", ()):
            if site[0] <= pc < site[1]:
                try:
                    if captured_catch_continuation(f, site):
                        return False
                except Gap:
                    pass
        return True

    def edge(self, pc):
        flow=self.flow
        if pc not in flow.ins: raise Gap("branch leaves the recovered method")
        live=self.live[pc]
        regs={k:v for k,v in flow.regs.items() if k in live or "nzcv" in live and k in ("flagLeft","flagRight")}
        slots=flow.frame.slots.copy()
        bindings=[]
        aliases={}
        def describe(key,v):
            if v is None or not v.text or v.text=="this" or v.kind=="indirectResult": return (key,v)
            if v.kind=="managedAddress" and any((isinstance(k,(OutStruct,RefClass)) or isinstance(k,str) and k.startswith(("ref ","out "))) and n==v.text for k,n in flow.parameters):
                return key,v
            if v.kind=="managedAddress" and v.text in flow.this_addresses: return key,v
            kind=v.data if v.kind in ("runtimeClass","runtimeElementClass","runtimeDepth","arrayData","arrayLengthAddress","matrixBounds") else {"literalAddress":"string","intElement":"(int[], long)","referenceElement":"(object[], long)","matrixElement":"(int[,], ulong)","unboxed":"object"}.get(v.kind,v.kind)
            if v.kind in ("interfaceSlot","interfaceCode","interfaceInfo"): kind=v.data[3]
            if v.kind in ("closedVtable","objectVtable"): kind=v.data
            if v.kind in ("closedVirtualCode","closedVirtualInfo"): kind=v.data[0]
            if v.kind in ("delegateCode","delegateReceiver","delegateInfo"): kind=v.data[0]
            if v.kind in ("structValue","byval"): kind=v.data
            if v.kind=="recordPart": kind=v.data[0]
            if v.kind=="primitiveElement": kind=f"({v.data[0]}[], long)"
            if v.kind in ("floatPairElement","enumElement"): kind=f"({qualified(flow.layout,v.data)}[], long)"
            if v.kind == "fieldVector":
                kind = "(" + ", ".join(qualified(flow.layout, member) for _, member in v.data) + ")"
            if v.kind in ("fieldAddress","propertyAddress","listFieldAddress","floatVectorPrefix"): kind=v.data[0]
            if not (isinstance(kind,(int,ClosedReference,ReferenceVector,ValueVector)) or v.kind in ("floatPairElement","enumElement","fieldVector","primitiveElement") or kind in MATRIX_TYPES or kind in VECTOR_TYPES or kind in
                    ("bool","byte","sbyte","char","short","ushort","int","uint","long","ulong","float","double","string","object","(int[], long)","(object[], long)","(byte[], long)","(uint[], long)","(float[], long)","(int[,], ulong)")):
                raise Gap("unrepresentable live operand at a managed branch")
            alias=aliases.setdefault((kind,v.text),len(aliases))
            bindings.append((key,v,alias,kind))
            return key,(v.kind,v.data,v.width,alias,flow.arrays.get(v.text))
        signature=(pc,flow.frame.sp,frozenset(flow.guards),tuple(describe(k,v) for k,v in sorted(regs.items())),
                   tuple(describe(k,v) for k,v in sorted(slots.items())))
        block=self.states.get(signature)
        if block is None:
            if len(self.states)>=max(256,min(len(flow.ins),4096)): raise Gap("typed basic block budget exceeded")
            label=f"block_{pc:x}_{len(self.states)}"
            parameters=[]
            for key,v,alias,kind in bindings:
                name=f"input_{len(self.states)}_{alias}"
                if alias==len(parameters):
                    self.declarations.append(f"{qualified(flow.layout,kind)} {name};")
                    parameters.append(name)
                replacement=replace(v,text=name)
                if v.text in flow.arrays: flow.arrays[name]=flow.arrays[v.text]
                (regs if isinstance(key,str) else slots)[key]=replacement
            block=self.states[signature]=(label,parameters)
            frame=flow.frame.copy()
            frame.slots=slots
            self.pending.append((pc,label,regs,frame,flow.guards.copy()))
        label,parameters=block
        # Evaluate all incoming values before overwriting live operands of a loop.
        values={alias:v for _,v,alias,_ in bindings}
        changed=[(p,values[i]) for i,p in enumerate(parameters) if p!=values[i].text]
        parameters=[p for p,_ in changed]
        if len(parameters)>1:
            lhs=", ".join(parameters)
            rhs=", ".join(v.text for _,v in changed)
            flow.lines.append(f"({lhs}) = ({rhs});")
        elif parameters: flow.lines.append(f"{parameters[0]} = {changed[0][1].text};")
        flow.lines.append(f"goto {label};")

    def conditional_edge(self, expression, taken, fall, refine=None):
        f=self.flow
        outer,regs=f.lines,f.regs
        try:
            f.lines=[]
            f.regs=regs.copy()
            if refine: refine(True)
            self.edge(taken)
            first=f.lines
            f.lines=[]
            f.regs=regs.copy()
            if refine: refine(False)
            self.edge(fall)
            second=f.lines
        finally:
            f.lines,f.regs=outer,regs
        outer.extend(["if ("+expression+")","{",*("    "+v for v in first),"}",*second])

    def switch(self, branch):
        f=self.flow
        table,base,idx,entry_width=branch.data
        if not (isinstance(idx.data,tuple) and idx.data[0]=="bound" and 0<=idx.data[1]<=255):
            raise Gap("read-only jump table lacks a dominating bounds check")
        cases={}
        for i in range(idx.data[1]+1):
            delta=f.layout.elf.constant(table+i*entry_width,entry_width)
            if delta is None or base+4*delta not in f.ins:
                raise Gap("jump table target or input is outside the original extent")
            cases.setdefault(base+4*delta,[]).append(i)
        self.switch_targets.setdefault(f.pc,set()).update(cases)
        self.switch_edges(idx,cases,self.edge)

    def switch_edges(self,idx,cases,emit):
        f=self.flow
        outer=f.lines
        lines=[f"switch ({word(f,idx,32)})","{"]
        try:
            for dest,indices in cases.items():
                lines.extend(f"    case {i}u:" for i in indices)
                f.lines=[]
                emit(dest)
                lines.extend("        "+s for s in f.lines)
        finally:
            f.lines=outer
        outer.extend([*lines,"    default: throw new global::System.InvalidOperationException(\"Invalid bounded jump table index\");","}"])

    def body(self, pc):
        st = _BodyState(); st.pc = pc
        f=self.flow
        initial=st.pc
        st.saved=f.regs.get("nzcv")
        st.flags=(st.saved.data[0],f.regs["flagLeft"],f.regs["flagRight"],st.saved.data[1]) if st.saved else None
        while st.pc in f.ins:
            f.pc=st.pc
            op,s=f.ins[st.pc]
            args=s.split(", ")
            if st.flags:
                f.regs.update(nzcv=Operand("flags",data=(st.flags[0],st.flags[3])),flagLeft=st.flags[1],flagRight=st.flags[2])
            else:
                for key in ("nzcv","flagLeft","flagRight"): f.regs.pop(key,None)
            if st.pc!=initial and st.pc in self.labels:
                self.edge(st.pc)
                return
            after=transfer(f,st.pc,op,s)
            if after is not None:
                st.pc=after
                continue
            if op == "ldr" and s.endswith(", #0x1c]") and f.ins.get(st.pc + 8, ("", ""))[0] == "stp":
                from .player_collections import inlined_list_clear
                if inlined_list_clear(f, st.pc, s, self.live, self.labels):
                    st.pc += 12
                    continue
            if (op, s) == ("ldrh", "w9, [x8, #0x12a]"):
                from .player_interfaces import conditional_lookup
                dispatch = conditional_lookup(f)
                if dispatch:
                    predicate, (taken, fall) = dispatch

                    def bind_interface_slot(is_taken):
                        f.clobber()
                        f.regs["g0"] = (taken if is_taken else fall)[1]

                    self.conditional_edge(predicate, taken[0], fall[0], bind_interface_slot)
                    return
            st.args, st.f, st.op, st.s = args, f, op, s
            flow = self.float_step(st)
            if flow is OP_UNHANDLED: flow = self.compare_step(st)
            if flow is OP_UNHANDLED: flow = self.exit_step(st)
            if flow is OP_UNHANDLED: flow = self.value_step(st)
            if flow is OP_CONTINUE: continue
            if isinstance(flow, Return): return flow.value
            st.pc+=4
        raise Gap("basic block falls outside the original extent")

    def instruction(self,pc,op,operands):
        f=self.flow
        covered=[site for site in f.eh if site[0]<=pc<site[1]]
        if len(covered)!=1:
            return f.region(pc,pc+4,0)
        address=immediate(operands) if op=="bl" else None
        null_throw = address is not None and address == f.helpers.get("nullException")
        method=f.targets.get(address) if address is not None else None
        initializer=f.regs.get("g0") if address is not None and address==f.helpers.get("classInit") else None
        if initializer is not None and initializer.kind!="class":
            initializer=None
        if op=="blr":
            code=f.regs.get(reg_key(operands))
            if code and code.kind=="virtualCode": method=f.layout.methods[code.data]
            if code and code.kind=="interfaceCode": method=f.layout.methods[code.data[2]]
            if code and code.kind=="delegateCode": method=f.layout.methods[code.data[1]]
            if code and code.kind=="frameworkCode": method=f.layout.methods[code.data[1]]
        shared=()
        if covered and op=="bl" and method is None:
            shared=f.registration.bodies.get(address,())
        if (not (method or shared or initializer or null_throw) or method and method["name"]==".cctor" or
                any(f.layout.methods[entry[0]]["name"]==".cctor" for _,entry in shared)):
            return f.region(pc,pc+4,0)
        site=covered[0]
        sites,old=f.eh,f.lines
        from .player_eh import captured_catch_continuation, catch_return, empty_catch_continuation, rethrow_buffer_compaction
        branch = empty_catch_continuation(f, site)
        try:
            rethrow = rethrow_buffer_compaction(f, site)
            captured = captured_catch_continuation(f, site) if not (rethrow or branch) else None
        except Gap:
            rethrow = None
            captured = None
        if null_throw and not captured:
            return f.region(pc, pc + 4, 0)
        if branch or captured:
            exceptional = f.regs.copy(), f.frame.copy(), f.guards.copy()
        f.eh=[v for v in sites if v!=site]
        f.lines=[]
        try:
            if null_throw:
                f.lines.append("throw new global::System.NullReferenceException();")
                result = True
            elif initializer is not None:
                f.touch_type(initializer.data)
                f.clobber()
                result=None
            else:
                result=f.region(pc,pc+4,0)
            expression=f.lines
        finally:
            f.eh,f.lines=sites,old
        if not expression: return result
        statement=expression[-1]
        for preparation in expression[:-1]:
            # A ref parameter can promote a previously stored stack value
            # into a C# local. Keep the already evaluated value outside the try.
            promoted=re.fullmatch(r".+ (nativeValue[0-9]+) = [a-zA-Z_][a-zA-Z_0-9]*;",preparation)
            if not promoted or not re.search(r"\bref "+promoted[1]+r"\b",statement):
                raise Gap("unresolved protected managed call expression")
        match=re.fullmatch(r"(.+) (nativeValue[0-9]+) = (.+);",statement)
        if not statement.endswith(";"): raise Gap("unresolved protected managed call expression")
        declaration=[]
        if match:
            kind,name,body=match.groups()
            declaration=[f"{kind} {name};"]
            statement=f"{name} = {body};"
        handler=catch_return(f,site)
        if rethrow:
            handler_lines = rethrow
            f.handled_sites.add(site[2])
        elif handler:
            handler_lines = [handler]
        elif branch or captured:
            destination, scratch = branch if branch else captured[:2]
            normal = f.regs, f.frame, f.guards
            try:
                f.regs, f.frame, f.guards = exceptional
                f.lines = []
                f.clobber()
                for register in scratch | {"nzcv", "flagLeft", "flagRight"}:
                    f.regs.pop(register, None)
                if captured:
                    register, kind = captured[2:]
                    f.regs[register] = Operand(kind, "GreaCompiler_CaughtException", width=64)
                self.edge(destination)
                handler_lines = f.lines
                f.handled_sites.add(site[2])
            finally:
                f.regs, f.frame, f.guards = normal
                f.lines = old
        else:
            reason="exceptional exit of protected managed call"
            error=json.dumps(f"GREA ARM64 MethodDef {f.method['index']} at {site[2]:#x}: {reason}")
            handler_lines = [f"throw new global::System.NotSupportedException({error}, GreaCompiler_CaughtException);"]
            f.gaps.append(dict(frontierRva=site[2],reason=reason))
        old.extend([*expression[:-1],*declaration,"try","{","    "+statement,"}",
                    'catch' if rethrow else 'catch (global::System.Exception GreaCompiler_CaughtException) when (!(GreaCompiler_CaughtException is global::System.NotSupportedException && GreaCompiler_CaughtException.Message.StartsWith("GREA ARM64 MethodDef ", global::System.StringComparison.Ordinal)))',
                    "{",*("    "+line for line in handler_lines),"}"])
        return result

    def type_load(self,op,operands):
        from .player_flow import MEMORY
        f=self.flow
        match=MEMORY.fullmatch(operands)
        if not match: return False
        target,base,disp=match.groups()
        owner=f.read(base)
        offset=int(disp or "0",0)
        depth_read=any(f.ins.get(f.pc+i,("",""))[0]=="ldrb" and f.ins[f.pc+i][1].endswith(f"[{target}, #0x12c]") for i in (4,8,12))
        next_pc = f.pc + 4
        next_op, next_args = f.ins.get(next_pc, ("", ""))
        copy = re.fullmatch(r"(x\d+), x\d+", next_args) if next_op == "mov" else None
        if copy and copy[1] != target:
            next_pc += 4
            next_op, next_args = f.ins.get(next_pc, ("", ""))
        exact_test=(next_op=="cmp" and (pair:=re.fullmatch(r"(x\d+), (x\d+)",next_args)) and pair[1]==target
                    and (not copy or copy[1] != pair[2])
                    and f.regs.get(reg_key(pair[2]),Operand("unknown")).kind=="class")
        if (next_op=="ldr" and (load:=MEMORY.fullmatch(next_args)) and load[1].startswith("x")
                and load[1]!=target and not load[3] and (not copy or copy[1] != load[2])):
            slot=f.regs.get(reg_key(load[2]),Operand("unknown"))
            exact_test=(slot.kind=="slot" and slot.data[1]==1 and slot.data[0] in f.guards
                        and f.ins.get(next_pc+4)==("cmp",f"{target}, {load[1]}"))
        if op=="ldr" and not offset and target.startswith("x") and (owner.kind=="object" or (depth_read or exact_test) and f.layout.is_ref(owner.kind)):
            f.regs[reg_key(target)]=(Operand("class",data=owner.data[1]) if isinstance(owner.data,tuple) and owner.data[0]=="box"
                                     else Operand("runtimeClass",owner.text,owner.kind))
            return True
        if op!="ldrb" or offset!=0x12c or not target.startswith("w"): return False
        if owner.kind=="runtimeClass":
            value=replace(owner,kind="runtimeDepth",width=32)
        elif owner.kind=="class" and (isinstance(owner.data,ClosedReference) or isinstance(owner.data,int) and not f.layout.types[owner.data]["flags"]&32):
            value=Operand("typeDepth",data=owner.data,width=32)
        else: return False
        f.regs[reg_key(target)]=value
        return True

    def indexed_class_test(self, pc, actual, expected):
        """Lower the depth guard and the indexed ancestor lookup as one type test."""
        f = self.flow
        guard, destination = f.ins.get(pc + 4, ("", ""))
        if guard != "b.lo":
            return False
        load, args = f.ins.get(pc + 8, ("", ""))
        table = re.fullmatch(r"(x\d+), \[(x\d+), #0xc8\]", args)
        if load != "ldr" or not table:
            return False
        cursor = pc + 12
        op, args = f.ins.get(cursor, ("", ""))
        subtract = re.fullmatch(r"(x\d+), (x\d+), #1", args) if op == "sub" else None
        if subtract:
            cursor += 4
        op, args = f.ins.get(cursor, ("", ""))
        entry = re.fullmatch(r"(x\d+), \[(x\d+), (x\d+), lsl #3\]", args)
        if op != "ldr" or not entry:
            return False
        cmp, args = f.ins.get(cursor + 4, ("", ""))
        pair = re.fullmatch(r"(x\d+), (x\d+)", args)
        jump, target = f.ins.get(cursor + 8, ("", ""))
        fall = cursor + 12
        miss = immediate(destination)
        if jump == "b.eq" and fall == miss:
            hit = immediate(target)
        elif jump == "b.ne" and immediate(target) == miss:
            hit = fall
        else:
            return False
        index = Operand("typeDepthIndex", data=expected.data)
        written = [table[1], entry[1]]
        if subtract:
            if (entry[3] != subtract[1] or subtract[1] == table[1] or subtract[2] == table[1]
                    or f.regs.get(reg_key(subtract[2])) != expected):
                return False
            written.append(subtract[1])
        elif entry[3] == table[1] or f.read(entry[3]) != index:
            return False
        if (entry[2] != table[1] or cmp != "cmp" or not pair or pair[1] != entry[1]
                or pair[2] in written or f.read(pair[2]) != Operand("class", data=expected.data)
                or f.read(table[2]) != replace(actual, kind="runtimeClass", width=64)
                or not f.layout.is_ref(expected.data)):
            return False
        clobbered = {reg_key(reg) for reg in written}
        if miss not in self.live or hit not in self.live or "nzcv" in self.live[miss] | self.live[hit]:
            return False
        f.include_reference(expected.data)
        spelling = qualified(f.layout, expected.data)

        def refine(matches):
            for reg in clobbered:
                f.regs.pop(reg, None)
            if matches:
                if subtract and subtract[1] != entry[1]:
                    f.regs[reg_key(subtract[1])] = index
                for key, value in list(f.regs.items()):
                    if value.kind == actual.data and value.text == actual.text:
                        f.regs[key] = Operand(expected.data, f"(({spelling}){value.text})")

        self.conditional_edge(f"({actual.text} is {spelling})", hit, miss, refine)
        return True

    def class_test(self,pc,actual,expected):
        """Recognize IL2CPP's depth guard followed by ancestor[depth - 1] pointer equality."""
        f=self.flow
        if self.indexed_class_test(pc, actual, expected):
            return
        guard=f.ins.get(pc+4,("",""))
        materialized=guard[0]=="b.hs"
        root=immediate(guard[1]) if materialized else pc+8
        ops=[f.ins.get(root+i*4,("","")) for i in range(5)]
        cast_jump=f.ins.get(root+20,("",""))
        cast_branch=not materialized and ops[4][0]=="csel" and (
            cast_jump==("b.ne",guard[1]) or cast_jump[0]=="b.eq" and immediate(guard[1])==root+24)
        common_miss=not materialized and ops[4]==("b.ne",guard[1])
        if ((not materialized and guard[0]!="b.lo") or [op for op,_ in ops[:4]]!=["ldr","add","ldur","cmp"]
                or not (cast_branch or common_miss) and ops[4][0] not in (("cset","csel") if materialized else ("b.eq",))):
            raise Gap("unproven class hierarchy branch")
        load=re.fullmatch(r"(x\d+), \[(x\d+), #0xc8\]",ops[0][1])
        add=re.fullmatch(r"(x\d+), (x\d+), (x\d+), lsl #3",ops[1][1])
        last=re.fullmatch(r"(x\d+), \[(x\d+), #-8\]",ops[2][1])
        cmp=ops[3][1].split(", ")
        if (not load or not add or not last or load[1]!=add[2] or add[1]!=last[2] or last[1]!=cmp[0]
                or f.read(load[2])!=replace(actual,kind="runtimeClass",width=64) or f.regs.get(reg_key(add[3]))!=expected
                or f.read(cmp[1])!=Operand("class",data=expected.data)
                or not (materialized or cast_branch or common_miss) and immediate(guard[1])!=pc+28):
            raise Gap("class hierarchy operands or mismatch target differ")
        kind=expected.data
        f.include_reference(kind)
        spelling=qualified(f.layout,kind)
        if cast_branch:
            out,src,zero,predicate=ops[4][1].split(", ")
            failure=immediate(guard[1])
            if (failure not in self.live or predicate!="eq" or zero!="xzr" or f.read(src).text!=actual.text
                    or not f.layout.is_ref(kind) or {reg_key(v) for v in (out,load[1],add[1],last[1])}&self.live[failure]):
                raise Gap("unproven guarded cast branch")
            value=f.local(kind,f"({actual.text} as {spelling})")
            for reg in (load[1],add[1],last[1]): f.regs.pop(reg_key(reg),None)
            f.regs[reg_key(out)]=value
            success=immediate(cast_jump[1]) if cast_jump[0]=="b.eq" else root+24
            self.conditional_edge(f"!object.ReferenceEquals({value.text}, null)",success,failure)
            return
        if materialized and ops[4][0]=="csel":
            out,src,zero,condition=ops[4][1].split(", ")
            jump=f.ins.get(pc+12,("",""))
            if (condition!="eq" or zero!="xzr" or actual.text!=f.read(src).text or
                    f.ins.get(pc+8)!=("mov",f"{out}, xzr") or jump[0]!="b" or immediate(jump[1])!=root+20
                    or not f.layout.is_ref(kind)):
                raise Gap("unproven safe-cast fallthrough")
            f.regs[reg_key(out)]=f.local(kind,f"({actual.text} as {spelling})")
            for reg in (load[1],add[1],last[1]): f.regs.pop(reg_key(reg),None)
            self.edge(root+20)
            return
        def narrow(hit):
            # The depth-failure and equality-failure paths clobber different scratch
            # registers. Only their common values can be carried to the failure edge.
            for reg in (load[1],add[1],last[1]):
                f.regs.pop(reg_key(reg),None)
            if hit:
                for key,v in list(f.regs.items()):
                    if v.kind==actual.data and v.text==actual.text:
                        f.regs[key]=Operand(kind,f"(({spelling}){v.text})")
        if materialized:
            out=ops[4][1].split(", ")
            if (out!=["w0","eq"] or f.ins.get(pc+8)!=("mov","w0, wzr") or f.ins.get(pc+12,("",""))[0]!="b"
                    or f.ins.get(root+20)!=f.ins[pc+12]):
                raise Gap("unproven type-test result or epilogue")
            for reg in (load[1],add[1],last[1]): f.regs.pop(reg_key(reg),None)
            f.regs["g0"]=f.local("bool",f"({actual.text} is {spelling})")
            self.edge(immediate(f.ins[pc+12][1]))
        else:
            success,miss=(pc+28,immediate(guard[1])) if common_miss else (immediate(ops[4][1]),pc+28)
            self.conditional_edge(f"({actual.text} is {spelling})",success,miss,narrow)

    def header_relative_array_index(self, base, index, header_elements, end):
        flow = self.flow
        sequence = [flow.ins.get(at, ("", "")) for at in range(end - 16, end, 4)]
        if [instruction[0] for instruction in sequence] == ["ldr", "sub", "cmp", "b.hs"]:
            load, adjust, compare, _ = sequence
        else:
            # A second access can reuse the checked index after storing to and reloading the array.
            window = [flow.ins.get(at, ("", "")) for at in range(end - 40, end, 4)]
            if ([op for op, _ in window] != ["ldr", "sub", "cmp", "b.hs", "str", "ldr", "cbz", "ldr", "cmp", "b.hs"]
                    or window[0] != window[7] or window[2:4] != window[8:10]
                    or self.labels.intersection(range(end - 36, end + 4, 4))
                    or not re.fullmatch(rf"x\d+, \[{base}, {index}, lsl #3\]", window[4][1])
                    or not re.fullmatch(rf"{base}, \[x\d+(?:, #0x[0-9a-f]+)?\]", window[5][1])
                    or not window[6][1].startswith(base + ", ")):
                return None
            load, adjust, compare, _ = window[:4]
        length = re.fullmatch(rf"w(\d+), \[{base}, #0x18\]", load[1])
        sub = re.fullmatch(rf"(x\d+), {index}, #(0x[0-9a-f]+|\d+)", adjust[1])
        if not length or not sub or int(sub[2], 0) != header_elements:
            return None
        if {sub[1], "x" + length[1]} & {base, index} or sub[1] == "x" + length[1]:
            return None
        if not re.fullmatch(rf"(?P<width>[wx]){sub[1][1:]}, (?P=width){length[1]}", compare[1]):
            return None
        offset = word(flow, flow.read(index), 64)
        return f"unchecked((long)({offset} - {header_elements}UL))"

    def byte_copy_index(self, base, index, store):
        flow = self.flow
        read_pc = flow.pc - 8 if store else flow.pc
        load = flow.ins.get(read_pc, ("", ""))
        write = flow.ins.get(read_pc + 8, ("", ""))
        source = re.fullmatch(rf"(w\d+), \[(x\d+), {index}\]", load[1])
        target = re.fullmatch(rf"(w\d+), \[(x\d+), {index}\]", write[1])
        if (load[0] != "ldrb" or write[0] != "strb" or not source or not target or source[1] != target[1]
                or base != (target[2] if store else source[2]) or source[2] == target[2]):
            return None
        # Both bounds checks compare the same payload index. The byte store follows the paired load.
        middle = flow.ins.get(read_pc + 4, ("", ""))
        update = re.fullmatch(rf"(x\d+), {index}, #0x1f", middle[1])
        if (middle[0] != "sub" or not update or update[1] in (index, target[2], "x" + source[1][1:])):
            return None
        guard = [flow.ins.get(address, ("", "")) for address in range(read_pc - 16, read_pc, 4)]
        length = re.fullmatch(rf"w(\d+), \[{target[2]}, #0x18\]", guard[1][1])
        offset = re.fullmatch(rf"(x\d+), {index}, #0x20", flow.ins.get(read_pc - 28, ("", ""))[1])
        if ([op for op, _ in guard] != ["cbz", "ldr", "cmp", "b.hs"] or not length or not offset
                or not guard[0][1].startswith(target[2] + ", ") or guard[2][1] != offset[1] + ", x" + length[1]
                or guard[3] != flow.ins.get(read_pc - 20)
                or {offset[1], "x" + length[1]} & {source[2], target[2], index}
                or "x" + source[1][1:] in (index, target[2])):
            return None
        return self.header_relative_array_index(source[2], index, 32, read_pc - 16)

    def arithmetic(self, op, args):
        if op in ("ext", "uzp2") and (match := re.fullmatch(
                r"v(\d+)\.(16b|4s), v(\d+)\.\2, v(\d+)\.\2(?:, #(0x[\da-f]+|\d+))?", ", ".join(args))):
            out, arrangement, left, right, shift = match.groups()
            flow = self.flow
            from .player_aggregates import extract_field_vector, permute_field_lanes
            first, second = (flow.regs.get("v" + index, Operand("unknown")) for index in (left, right))
            if op == "ext" and arrangement == "16b" and shift is not None and 0 <= int(shift, 0) < 16:
                value = extract_field_vector(flow, first, second, int(shift, 0))
            elif op == "uzp2" and arrangement == "4s" and shift is None:
                value = permute_field_lanes(flow, first, second, (1, 3, 5, 7))
            else:
                return False
            flow.regs["v" + out] = value
            return True
        if op == "ubfx" and len(args) == 4:
            flow = self.flow
            width = reg_width(args[0])
            shift, count = map(immediate, args[2:])
            if reg_width(args[1]) != width or shift < 0 or not 1 <= count <= width - shift:
                raise Gap(f"invalid {width}-bit bitfield extraction")
            source = flow.read(args[1])
            mask = (1 << count) - 1
            result = (number((source.data >> shift) & mask, width) if source.kind == "bits" else
                      flow.local("uint" if width==32 else "ulong",
                                 f"(({word(flow, source, width)} >> {shift}) & {word(flow, number(mask, width), width)})"))
            flow.regs[reg_key(args[0])] = result
            return True
        f=self.flow
        if op=="neg" and len(args)==2 and re.fullmatch(r"[wx]\d+",args[0]) and re.fullmatch(args[0][0]+r"\d+",args[1]):
            width=reg_width(args[0])
            zero="0u" if width==32 else "0UL"
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",f"unchecked({zero} - {word(f,f.read(args[1]),width)})")
            return True
        if op in ("lsr","lsl") and len(args)==3 and all(re.fullmatch(args[0][0]+r"\d+",arg) for arg in args):
            width=reg_width(args[0])
            source,shift=(word(f,f.read(arg),width) for arg in args[1:])
            operator=">>" if op=="lsr" else "<<"
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",f"unchecked({source} {operator} (int){shift})")
            return True
        if op in ("udiv","msub") and len(args)==(3 if op=="udiv" else 4):
            prefix=args[0][:1]
            if prefix not in ("w","x") or not all(re.fullmatch(prefix+r"(?:[0-9]+|zr)",arg) for arg in args):
                return False
            width=reg_width(args[0])
            operands=[f.read(reg) for reg in args[1:]]
            if op=="udiv" and operands[1].kind=="bits" and operands[1].data&((1<<width)-1)==0:
                f.regs[reg_key(args[0])]=number(0,width)
                return True
            if all(value.kind=="bits" for value in operands):
                a,b,*rest=(value.data&((1<<width)-1) for value in operands)
                f.regs[reg_key(args[0])]=number(a//b if op=="udiv" else rest[0]-a*b,width)
                return True
            first,second,*last=(word(f,value,width) for value in operands)
            zero="0u" if width==32 else "0UL"
            expression=(f"({second} == {zero} ? {zero} : {first} / {second})" if op=="udiv"
                        else f"unchecked({last[0]} - {first} * {second})")
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",expression)
            return True
        if (op=="bfi" and len(args)==4 and re.fullmatch(r"[wx]\d+",args[0])
                and re.fullmatch(args[0][0]+r"(?:\d+|zr)",args[1]) and all(a.startswith("#") for a in args[2:])):
            width=reg_width(args[0])
            shift,count=map(immediate,args[2:])
            if not 0<=shift<width or not 1<=count<=width-shift: raise Gap("invalid bitfield insertion range")
            mask=((1<<count)-1)<<shift
            old,source=(f.read(reg) for reg in args[:2])
            if old.kind==source.kind=="bits":
                f.regs[reg_key(args[0])]=number((old.data&~mask)|((source.data<<shift)&mask),width)
                return True
            clear=word(f,number(~mask,width),width)
            insert=word(f,number(mask,width),width)
            result=f"(({word(f,old,width)} & {clear}) | (({word(f,source,width)} << {shift}) & {insert}))"
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",result)
            return True
        if (len(args)==4 and (op=="eor" or op=="add" and args[0].startswith("w"))
                and (shift:=re.fullmatch(r"(lsl|lsr) #(0x[0-9a-f]+|\d+)",args[3]))):
            width=reg_width(args[0])
            amount=int(shift[2],0)
            if not 0<=amount<width or not all(reg_width(reg)==width for reg in args[1:3]): raise Gap("invalid logical shift operand")
            left,right=(word(f,f.read(reg),width) for reg in args[1:3])
            direction="<<" if shift[1]=="lsl" else ">>"
            shifted=f"({right} {direction} {amount})"
            expression=f"({left} ^ {shifted})" if op=="eor" else f"unchecked({left} + {shifted})"
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",expression)
            return True
        if op=="add" and len(args)==4 and re.fullmatch(r"x\d+",args[0]) and re.fullmatch(r"x\d+",args[1]):
            array=f.read(args[1])
            byte_index=array.kind=="byte[]" and args[3] in ("asr #32","sxtw")
            word_index=array.kind in ("uint[]","float[]") and args[3] in ("lsl #2","sxtw #2","uxtb #2","uxtw #2")
            wide_index=array.kind in ("long[]", "ulong[]") and args[3] in ("lsl #3", "sxtw #3", "uxtw #3")
            if byte_index or word_index or wide_index:
                unsigned=args[3] in ("uxtb #2","uxtw #2","uxtw #3")
                width=32 if unsigned or args[3].startswith("sxtw") else 64
                if not re.fullmatch((r"w" if width==32 else r"x")+r"\d+",args[2]): raise Gap("mismatched array index register")
                offset=word(f,f.read(args[2]),width,signed=not unsigned)
                if args[3]=="uxtb #2": offset=f"({offset} & 255u)"
                if args[3]=="asr #32": offset=f"({offset} >> 32)"
                f.regs[reg_key(args[0])]=Operand("primitiveElement",f"({array.text}, (long)({offset}))",(array.kind[:-2],32))
                return True
        if op=="ldrb" and len(args)==3 and args[2]=="#0x20]!" and re.fullmatch(r"w\d+",args[0]) and re.fullmatch(r"\[x\d+",args[1]):
            source=args[1][1:]
            address=f.read(source)
            if address.kind=="primitiveElement" and address.data==("byte",32) and reg_key(args[0])!=reg_key(source):
                f.regs[reg_key(args[0])]=f.loaded(address,32,args[0],1)
                f.regs[reg_key(source)]=replace(address,data=("byte",0))
                return True
        if op=="add" and len(args)==3 and args[2] in ("#0x18","#0x20") and re.fullmatch(r"x\d+",args[1]) and re.fullmatch(r"x\d+",args[0]):
            base=f.regs.get(reg_key(args[1]))
            if base and isinstance(base.kind, ValueVector) and args[2] == "#0x20":
                from .player_input import touch_type
                length, bound = (f.ins.get(f.pc - step, ("", "")) for step in (8, 4))
                match = re.fullmatch(rf"(w\d+), \[{args[1]}, #0x18\]", length[1])
                check = re.fullmatch(r"(w\d+), (#[\da-fx]+)", bound[1])
                if (length[0] == "ldr" and bound[0] == "cbz" and match and check and match[1] == check[1]
                        and "indexOutOfRangeException" in f.helpers
                        and f.ins.get(immediate(check[2])) == ("bl", f"#{f.helpers['indexOutOfRangeException']:#x}")
                        and touch_type(f.layout, base.kind.element)):
                    f.regs[reg_key(args[0])] = Operand("byval", f"{base.text}[0]", base.kind.element)
                    return True
            if base and base.kind=="primitiveElement" and args[2]=="#0x20" and base.data==("byte",32):
                f.regs[reg_key(args[0])]=replace(base,data=("byte",0))
                return True
            if base and (isinstance(base.kind,(ReferenceVector,ValueVector)) or base.kind in ("string[]","object[]","char[]","byte[]","int[]","uint[]","float[]")):
                f.regs[reg_key(args[0])]=Operand("arrayData" if args[2]=="#0x20" else "arrayLengthAddress",base.text,base.kind)
                return True
        if (op in ("ldr","str") and len(args)==4 and args[3]=="lsl #2]"
                and (re.fullmatch(r"w\d+",args[0]) or op=="str" and args[0]=="wzr")
                and re.fullmatch(r"\[x\d+",args[1]) and re.fullmatch(r"x\d+",args[2])):
            base=f.read(args[1][1:])
            if base.kind!="arrayData": return False
            if base.data in ("int[]","uint[]","float[]"): element=base.data[:-2]
            elif isinstance(base.data,ValueVector) and f.layout.bits[base.data.element]&2 and f.layout.scalar(base.data.element) in ("int","uint"):
                element=base.data.element
            else: return False
            item=f"{base.text}[{word(f,f.read(args[2]),64,True)}]"
            if element=="float":
                if op=="ldr": f.regs[reg_key(args[0])]=f.local("int",f"global::System.BitConverter.SingleToInt32Bits({item})")
                else: f.lines.append(f"{item} = global::System.BitConverter.Int32BitsToSingle({word(f,f.read(args[0]),32,True)});")
            elif op=="ldr": f.regs[reg_key(args[0])]=f.local(element,item)
            else: f.lines.append(f"{item} = {as_value(f.layout,f.read(args[0]),element)};")
            return True
        if op=="strh" and len(args)==4 and args[3]=="lsl #1]" and re.fullmatch(r"\[x\d+",args[1]) and re.fullmatch(r"x\d+",args[2]) and re.fullmatch(r"w\d+",args[0]):
            base=f.read(args[1][1:])
            if base.kind=="arrayData" and base.data=="char[]":
                index=word(f,f.read(args[2]),64,True)
                value=word(f,f.read(args[0]),32)
                f.lines.append(f"{base.text}[{index}] = unchecked((char)({value}));")
                return True
        if op in ("ldr","str") and len(args)==4 and args[3]=="lsl #3]" and re.fullmatch(r"\[x\d+",args[1]) and re.fullmatch(r"x\d+",args[2]) and re.fullmatch(r"x\d+",args[0]):
            base=f.read(args[1][1:])
            if base.kind=="arrayData" and (isinstance(base.data,ReferenceVector) or base.data in ("string[]","object[]")):
                element=base.data.element if isinstance(base.data,ReferenceVector) else base.data[:-2]
                index=word(f,f.read(args[2]),64,True)
            elif isinstance(base.kind,ReferenceVector):
                # This form keeps the 32-byte object header in the scaled index. Require the
                # preceding unsigned check against the same vector's length and index minus four.
                end=f.pc-4 if f.ins.get(f.pc-4,("",""))[0]=="cmp" else f.pc
                index = self.header_relative_array_index(args[1][1:], args[2], 4, end)
                if index is None: return False
                element=base.kind.element
            else: return False
            if op=="ldr": f.regs[reg_key(args[0])]=f.local(element,f"{base.text}[{index}]")
            else: f.lines.append(f"{base.text}[{index}] = {as_value(f.layout,f.read(args[0]),element)};")
            return True
        if (op=="ldr" and len(args)==4 and args[3]=="uxtw #2]" and re.fullmatch(r"s\d+",args[0])
                and re.fullmatch(r"\[x\d+",args[1]) and re.fullmatch(r"w\d+",args[2])):
            base,index=f.read(args[1][1:]),f.read(args[2])
            if base.kind!="page" or base.data%4 or index.kind!="bool":
                return False
            bits=f.layout.elf.constant(base.data,8)
            if bits is None:
                raise Gap("float selection requires two read-only constants")
            zero,one=(as_value(f.layout,number(bits>>shift,32),"float") for shift in (0,32))
            predicate=as_value(f.layout,index,"bool")
            f.regs[reg_key(args[0])]=f.local("float",f"({predicate} ? {one} : {zero})")
            return True
        if op=="ldr" and len(args)==4 and args[3]=="sxtw #3]" and args[1].startswith("[x") and args[2].startswith("w"):
            base,index=f.read(args[1][1:]),f.read(args[2])
            if base.kind!="page" or not isinstance(index.data,tuple) or index.data[0]!="bound": return False
            count=index.data[1]+1
            if not 1<=count<=128 or not any(lo<=base.data<=hi-count*8 for lo,hi in f.layout.elf.relro):
                raise Gap("unbounded relocated literal table")
            slots=tuple(f.registration.slot(base.data+8*i) for i in range(count))
            if all(tag==6 and address in f.guards for address,tag,_ in slots):
                f.regs[reg_key(args[0])]=Operand("methodSlotTable",data=(index,slots))
                return True
            values=[self.literal_pointer(Operand("slot",data=slot)) for slot in slots]
            value=f.local("string","(new string[] { "+", ".join(values)+" })["+word(f,index,32)+"]")
            f.regs[reg_key(args[0])]=Operand("literalAddress",value.text)
            return True
        if op=="bic" and len(args)==4 and args[3].startswith("asr #"):
            width=reg_width(args[0])
            shift=immediate(args[3].split()[1])
            if not 0<=shift<width: return False
            a,b=(word(f,f.read(reg),width,True) for reg in args[1:3])
            f.regs[reg_key(args[0])]=f.local("int" if width==32 else "long",f"({a} & ~({b} >> {shift}))")
            return True
        if op in ("smulh","umulh") and len(args)==3 and all(re.fullmatch(r"x\d+",a) for a in args):
            signed=op=="smulh"
            kind="long" if signed else "ulong"
            a,b=(word(f,f.read(reg),64,signed) for reg in args[1:])
            product=f"((global::System.Numerics.BigInteger)({a}) * ({b}))"
            f.regs[reg_key(args[0])]=f.local(kind,f"({kind})({product} >> 64)")
            return True
        if op in ("asr","lsr") and len(args)==3 and args[2].startswith("#"):
            width=reg_width(args[0])
            shift=immediate(args[2])
            if not 0<=shift<width: return False
            kinds={32:("int","uint"),64:("long","ulong")}
            kind=kinds[width][op=="lsr"]
            f.regs[reg_key(args[0])]=f.local(kind,f"({word(f,f.read(args[1]),width,op=='asr')} >> {shift})")
            return True
        if op=="add" and len(args)==4 and args[3].startswith("lsr #"):
            width=reg_width(args[0])
            shift=immediate(args[3].split()[1])
            if not 0<=shift<width: return False
            a,b=(word(f,f.read(reg),width) for reg in args[1:3])
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",f"unchecked({a} + ({b} >> {shift}))")
            return True
        if op in ("fadd","fsub","fdiv","fmul") and len(args)==3 and all(re.fullmatch(r"s\d+",reg) for reg in args):
            a,b=(f.read(reg) for reg in args[1:])
            if any(v.kind!="float" and not (v.kind=="bits" and v.width==32) for v in (a,b)): return False
            symbol={"fadd":"+","fsub":"-","fdiv":"/","fmul":"*"}[op]
            f.regs[reg_key(args[0])]=f.local("float",f"({as_value(f.layout,a,'float')} {symbol} {as_value(f.layout,b,'float')})")
            return True
        if op in ("fmin", "fmax") and re.fullmatch(r"([sd])\d+, \1\d+, \1\d+", ", ".join(args)):
            left, right = (f.read(reg) for reg in args[1:])
            f.regs[reg_key(args[0])] = floating_extreme(f, op, left, right, reg_width(args[0]))
            return True
        if op=="mvn" and len(args)==2 and re.fullmatch(r"[wx]\d+",args[0]) and args[1].startswith(args[0][0]):
            width=reg_width(args[0])
            source=f.read(args[1])
            f.regs[reg_key(args[0])]=number(~source.data,width) if source.kind=="bits" else f.local(
                "uint" if width==32 else "ulong",f"(~{word(f,source,width)})")
            return True
        if op=="adr":
            f.regs[reg_key(args[0])]=Operand("codeAddress",data=immediate(args[1]))
            return True
        if op in ("ldrb","ldrh","strb") and len(args)>=3 and args[1].startswith("[x"):
            width=2 if op=="ldrh" else 1
            index=args[2][:-1] if width==1 and len(args)==3 and args[2].endswith("]") else args[2] if width==2 and args[3:]==["lsl #1]"] else ""
            if not re.fullmatch(r"x[0-9]+",index): return False
            base=f.read(args[1][1:])
            idx=f.regs.get(reg_key(index))
            if base.kind=="arrayData" and (base.data,width) in (("char[]",2),("byte[]",1)) and idx is not None:
                element = f"{base.text}[{word(f,idx,64,True)}]"
                if op == "strb":
                    if not re.fullmatch(r"w(?:\d+|zr)", args[0]): return False
                    f.lines.append(f"{element} = {as_value(f.layout,f.read(args[0]),'byte')};")
                else:
                    f.regs[reg_key(args[0])]=f.local(base.data[:-2],element)
                return True
            if op in ("ldrb", "strb") and base.kind == "byte[]" and idx is not None:
                element = self.header_relative_array_index(args[1][1:], index, 32, f.pc) if op == "ldrb" else None
                element = element or self.byte_copy_index(args[1][1:], index, op == "strb")
                if element is None:
                    raise Gap("unproven byte array offset relative to the object header")
                access = f"{base.text}[{element}]"
                if op == "strb":
                    f.lines.append(f"{access} = {as_value(f.layout, f.read(args[0]), 'byte')};")
                else:
                    f.regs[reg_key(args[0])] = f.local("byte", access)
                return True
            if op == "strb": return False
            if base.kind!="page" or idx is None: raise Gap("unproven jump table address or index")
            f.regs[reg_key(args[0])]=Operand("tableOffset",data=(base.data,idx,width),width=32)
            return True
        if (op=="madd" and len(args)==4 and args[0][:1] in ("w","x")
                and all(re.fullmatch(args[0][0]+r"(?:\d+|zr)",reg) for reg in args)):
            width=reg_width(args[0])
            first,second,addend=(word(f,f.read(reg),width) for reg in args[1:])
            f.regs[reg_key(args[0])]=f.local("uint" if width==32 else "ulong",
                                            f"unchecked({first} * {second} + {addend})")
            return True
        if (op=="sdiv" and len(args)==3 and re.fullmatch(r"[wx]\d+",args[0])
                and all(re.fullmatch(args[0][0]+r"(?:\d+|zr)",reg) for reg in args[1:])):
            width=reg_width(args[0])
            kind="int" if width==32 else "long"
            dividend=word(f,f.read(args[1]),width,True)
            divisor=f.local(kind,word(f,f.read(args[2]),width,True)).text
            quotient=f"{dividend} / {divisor}"
            if width==32:
                quotient=f"unchecked((int)((long)({dividend}) / {divisor}))"
            else:
                quotient=f"({dividend} == long.MinValue && {divisor} == -1L ? long.MinValue : {quotient})"
            f.regs[reg_key(args[0])]=f.local(kind,f"({divisor} == 0 ? 0 : {quotient})")
            return True
        if op=="add" and len(args)==4 and args[3] in ("lsl #2","sxtw #2","lsl #3","sxtw #3","uxtw #3"):
            base=f.read(args[1])
            delta=f.regs.get(reg_key(args[2]))
            if (isinstance(base.kind,ValueVector) and args[3] in ("lsl #2","sxtw #2") and delta is not None
                    and f.layout.bits[base.kind.element]&2 and f.layout.scalar(base.kind.element) in ("int","uint")):
                index=word(f,delta,32 if args[3].startswith("sxtw") else 64,True)
                f.regs[reg_key(args[0])]=Operand("enumElement",f"({base.text}, (long)({index}))",data=base.kind.element)
                return True
            if isinstance(base.kind,ValueVector) and args[3]=="lsl #3" and delta is not None:
                from .player_collections import float_pair
                if float_pair(f.layout,base.kind.element):
                    f.regs[reg_key(args[0])]=Operand("floatPairElement",f"({base.text}, {word(f,delta,64,True)})",data=base.kind.element)
                    return True
            if base.kind=="int[,]" and args[3]=="lsl #2" and delta is not None:
                f.regs[reg_key(args[0])]=Operand("matrixElement",f"({base.text}, {word(f,delta,64)})")
                return True
            reference_array=(isinstance(base.kind,ReferenceVector) or base.kind in ("string[]","object[]")) and args[3] in ("lsl #3","sxtw #3","uxtw #3")
            if (reference_array or base.kind=="int[]" and args[3] in ("lsl #2","sxtw #2")) and delta is not None:
                slot_kind="referenceElement" if reference_array else "intElement"
                array=f"((object[]){base.text})" if reference_array and base.kind!="object[]" else base.text
                element=base.kind.element if isinstance(base.kind,ReferenceVector) else "string" if base.kind=="string[]" else None
                index=(f"(long)({word(f,delta,32)})" if args[3]=="uxtw #3"
                       else word(f,delta,32 if args[3].startswith("sxtw") else 64,True))
                f.regs[reg_key(args[0])]=Operand(slot_kind,f"({array}, {index})",data=element)
                return True
            if args[3]!="lsl #2" or base.kind!="codeAddress" or delta is None or delta.kind!="tableOffset": return False
            table,idx,entry_width=delta.data
            f.regs[reg_key(args[0])]=Operand("jumpTable",data=(table,base.data,idx,entry_width))
            return True
        if op not in ("sub","add","mul","and","bic","orr","orn","eor","lsl") or len(args)!=3 or "sp" in args: return False
        width=reg_width(args[0])
        a=f.regs.get(reg_key(args[1]))
        if a is None: return False
        b=number(immediate(args[2]),width) if args[2].startswith("#") else f.regs.get(reg_key(args[2]))
        if b is None: return False
        if a.kind=="page" and op=="add" and b.kind=="bits":
            f.regs[reg_key(args[0])]=Operand("page",data=a.data+b.data)
            return True
        if op == "add" and width == 64 and args[2].startswith("#") and (address := f.async_builder_address(a, b.data)) is not None:
            f.regs[reg_key(args[0])] = address
            return True
        if a.kind == "stack" and op in ("add", "sub") and width == 64 and args[2].startswith("#"):
            displacement = b.data if op == "add" else -b.data
            address = a.data + displacement
            if not f.frame.sp <= address < 0:
                raise Gap("unproven stack displacement")
            f.regs[reg_key(args[0])] = Operand("stack", data=address)
            return True
        if a.kind == "stack" and op == "orr" and width == 64 and args[2].startswith("#") and b.data < 16:
            if a.data & b.data or not f.frame.sp <= a.data + b.data < 0:
                raise Gap("unproven aligned stack displacement")
            f.regs[reg_key(args[0])] = Operand("stack", data=a.data + b.data)
            return True
        if a.kind=="byte[]" and op=="add" and width==64 and re.fullmatch(r"x\d+",args[2]):
            offset=word(f,b,64,True)
            f.regs[reg_key(args[0])]=Operand("primitiveElement",f"({a.text}, (long)({offset}))",("byte",32))
            return True
        if a.kind in ("long[]","uint[]","int[]","float[]","string[]") and op=="add" and width==64 and re.fullmatch(r"x\d+",args[2]):
            element=a.kind[:-2]
            stride=8 if element in ("long","string") else 4
            offset=word(f,b,64)
            f.lines.append(f'if ({offset} < 32UL || ({offset} & {stride-1}UL) != 0) throw new global::System.NotSupportedException("Unaligned native array address");')
            index=f.local("long",f"checked((long)(({offset} - 32UL) / {stride}UL))")
            f.regs[reg_key(args[0])]=Operand("managedAddress",f"{a.text}[{index.text}]",data=element)
            return True
        if a.kind in ("page","static","stack","managedAddress") or f.layout.is_ref(a.kind): return False
        if a.kind==b.kind=="bool" and width==32 and op in ("and","orr","eor"):
            operator={"and":"&","orr":"|","eor":"^"}[op]
            f.regs[reg_key(args[0])]=f.local("bool",f"({a.text} {operator} {b.text})")
            return True
        if a.kind=="bool" and b.kind=="bits" and b.data==1 and op in ("eor","and"):
            f.regs[reg_key(args[0])]=a if op=="and" else f.local("bool","!"+a.text)
            return True
        if op=="and" and b.kind=="bits" and b.data==1:
            f.regs[reg_key(args[0])]=replace(f.local("uint" if width==32 else "ulong",f"({word(f,a,width)} & 1)"),
                                             data=("singleBit",))
            return True
        symbol={"add":"+","sub":"-","mul":"*","and":"&","bic":"&","orr":"|","orn":"|","eor":"^","lsl":"<<"}[op]
        left=word(f,a,width)
        right=f"(int)({word(f,b,width)})" if op=="lsl" else word(f,b,width)
        if op in ("bic", "orn"):
            right = f"~({right})"
        result=f.local("uint" if width==32 else "ulong",f"unchecked({left} {symbol} {right})")
        if op == "bic" and (a.kind == "bool" or a.data == ("singleBit",)):
            result = replace(result, data=("singleBit",))
        f.regs[reg_key(args[0])]=result
        return True

    def literal_pointer(self,operand):
        if operand.kind=="literalAddress": return operand.text
        if operand.kind=="slot" and operand.data[1]==5 and operand.data[0] in self.flow.guards:
            from .components import literal
            return json.dumps(literal(self.flow.layout,operand.data[2]))
        raise Gap("unproven initialized string-literal pointer")

    def selected_field_load(self,dest,op,operands,predicate,left,right,pc):
        """Fold an immediate load when CSEL chooses two fields of the same native width."""
        f=self.flow
        output_register = "w" if op == "ldrb" else "[wx]"
        indexed = re.fullmatch(rf"({output_register}\d+), \[(x\d+), {re.escape(dest)}\]", operands)
        pointer = re.fullmatch(rf"(s\d+), \[{re.escape(dest)}\]", operands) if op == "ldr" else None
        if indexed and left.kind==right.kind=="bits":
            output,receiver=indexed.groups()
            base=f.read(receiver)
            if not isinstance(base.kind,int) or not f.layout.is_ref(base.kind): return False
            fields=[f.get_field(base,v.data) for v in (left,right)]
            kind=fields[0][0].kind
            if op == "ldrb":
                compatible = kind in ("byte", "bool")
            elif output.startswith("w"):
                compatible = kind in ("int", "uint")
            else:
                compatible = f.layout.is_ref(kind)
            if not compatible or fields[1][0].kind != kind:
                return False
            labels=[name for field,name in fields]
            ids=[field.index for field,name in fields]
        elif pointer and {left.kind,right.kind}=={"managedAddress","static"}:
            output=pointer[1]
            field,label=f.get_field(left if left.kind=="static" else right,0)
            address=right if left.kind=="static" else left
            if field.kind!="float" or address.data!="float": return False
            kind="float"
            labels=[label if v.kind=="static" else v.text for v in (left,right)]
            ids=[field.index]
        else: return False
        if reg_key(dest)!=reg_key(output) and reg_key(dest) in self.live.get(pc+8,()):
            if not indexed: return False
            f.regs[reg_key(dest)]=f.local("ulong",f"({predicate} ? {left.data}UL : {right.data}UL)")
        else: f.regs.pop(reg_key(dest),None)
        f.fields.update(ids)
        f.regs[reg_key(output)]=f.local(kind,f"({predicate} ? {labels[0]} : {labels[1]})")
        return True

    def run(self):
        f=self.flow
        self.edge(f.low)
        output=f.lines
        while self.pending:
            pc,label,f.regs,f.frame,f.guards=self.pending.popleft()
            f.lines=[]
            try: self.body(pc)
            except Gap as error: f.stop(error)
            output.extend([label+":","{",*("    "+s for s in f.lines),"}"])
        f.lines=[*self.declarations,*output]
        return f.lines


_SCALAR_LOOP_WRITES = frozenset({
    "mov", "movk", "bfi", "bfxil", "add", "sub", "mul", "and", "orr", "eor", "lsl", "lsr", "asr",
    "adds", "subs", "ands", "bics", "bic", "negs", "cinc", "ubfx", "sdiv", "udiv", "madd", "msub", "ldp",
    "fmov", "fadd", "fsub", "fmul", "fdiv", "fcsel", "scvtf", "ucvtf", "fcvt", "adr", "adrp", "smull",
    "csetm", "csinc", "csneg", "csinv", "cneg", "cinv", "mvn", "neg", "orn", "eon", "ror",
    "umull", "smaddl", "umaddl", "smulh", "umulh", "sbfx", "ubfiz", "sbfiz", "extr",
    "fcvtzs", "fcvtzu", "fcvtps", "fcvtpu", "fcvtms", "fcvtmu", "frintm", "frintp",
    "fabd", "fabs", "fneg", "fsqrt", "fmin", "fmax", "fminnm", "fmaxnm", "fnmul",
    "cset", "csel", "sxtb", "sxth", "sxtw", "uxtb", "uxth", "uxtw",
    "ldr", "ldur", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw",
})
_SCALAR_LOOP_READS = frozenset({"stp", "str", "stur", "strb", "strh", "cmp", "cmn", "fcmp", "ccmp", "fccmp", "tst", "nop"})


def scalar_loops(lower):
    """Index loops inside out, excluding proven exception exits."""
    from .scalar_control_flow import cannot_reenter, loop_registers, throw_target

    code, positions = lower.code, lower.pc
    edges = {}
    backedges = {}
    for index, (_, op, operand) in enumerate(code):
        if op == "b" or op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
            target = positions.get(immediate(operand.split(", ")[-1]))
            if target is not None:
                edges[index] = target
                if target < index and not throw_target(lower, target):
                    backedges.setdefault(target, []).append(index)
    detached = set()
    if backedges and not any(op == "br" for _, op, _ in code):
        # Landing pads and cold blocks after terminal transfers can branch
        # into a normal loop. Only direct normal-flow predecessors count
        # here. Actual calls still require their independent EH proof.
        pending, reachable = [0], set()
        while pending:
            at = pending.pop()
            if at in reachable or at >= len(code):
                continue
            reachable.add(at)
            if at in edges:
                pending.append(edges[at])
            if code[at][1] not in ("b", "ret") and not throw_target(lower, at):
                pending.append(at + 1)
        # Keep all competing latches of a reachable head. In particular
        # an unconditional latch still needs a distinct following arm.
        backedges = {head: sites for head, sites in backedges.items() if any(i in reachable for i in sites)}
        detached = {i for i, dst in edges.items() if i not in reachable and dst not in backedges}
        edges = {i: dst for i, dst in edges.items() if i not in detached}
    loops = {}
    for head in sorted(backedges, reverse=True):
        # A shared tail can have several predecessors with different address
        # inputs. Do not invent a loop phi if none can return to its branch.
        if all(cannot_reenter(code, positions, head, site, lower=lower) for site in backedges[head]):
            continue
        loop = loop_registers(lower, head, backedges[head], _SCALAR_LOOP_WRITES, _SCALAR_LOOP_READS, edges, loops, detached)
        if loop is not None:
            loops[head] = loop
    return loops


def scalar_loop(lower, head, regs, depth, frame, *, join=False, parent=None):
    """Lift one loop with typed loop-carried locals and a parallel backedge assignment."""
    from .array_elements import check_matching_indices, counted_array_bound, guarded_data_read, matching_indices
    from .lowering import Value, read_reg, unsigned
    from .player_blocks_support import scalar_branch_test
    from .player_flow import scalar_mark_nonnull, scalar_refine_nonnull
    from .scalar_addressing import refine_array_bound
    from .scalar_control_flow import (LoopScope, bind_loop_slots, loop_reference, suggest_loop_registers,
                                      suggest_loop_slots, unused_loop_input)

    from .loop_values import narrow_word, symbolic_address, widen_reference, zero_entry

    loop = lower.loops[head]
    latch = loop.latch
    optional = {key for key in loop.optional if (value := regs.get(key)) and not value.defined_low
                and (lower.layout.is_ref(value.kind) or value.kind in ("float", "double", "int", "uint", "long", "ulong"))}
    facts = lower.loop_register_facts
    optional = {key for key in optional if (head, key, "forget") not in facts}
    carried = (*loop.carried, *sorted(optional))
    from .array_elements import (biased_counter, check_offsets, check_successors, equality_limit, paired_offsets,
                                 successor_pairs, unequal_latch_bound)
    from .array_indices import check_lengths, pair_lengths
    from .record_cursor import RecordCursor, bind_cursors, check_cursors

    _, op, text = lower.code[latch]
    args = text.split(", ")
    initial, bindings = [], {}
    invariant_addresses = {}
    # Exit paths and implicit call arguments can read a register before
    # its first explicit use. Never reuse a killed preheader value there.
    regs = {key: value for key, value in regs.items() if key not in loop.killed or key in optional}
    # AAPCS64 preserves only the low D lane of V8..V15. A snapshot
    # taken before a call cannot supply its high lane on the next trip.
    if any(ins in ("bl", "blr") for _, ins, _ in lower.code[head:loop.extent]):
        for index in range(8, 16):
            key = f"v{index}"
            if key in regs and regs[key].width > 64:
                del regs[key]
    # Forget exact private spills before lowering any arm. A load or a
    # ref call on a path bypassing the store must prove its input afresh.
    scratch = {(frame.sp + offset, size) for offset, size in loop.spills}
    for slot in scratch - lower.loop_slot_types.get(head, {}).keys():
        old = frame.slots.pop(slot, None)
        if (old and slot[1] in (4, 8) and (old.kind in ("int", "uint", "long", "ulong", "float", "double")
                                         or lower.layout.is_ref(old.kind))):
            lower.loop_spill_candidates.setdefault(head, {})[slot] = old.kind
    slot_locals = bind_loop_slots(lower, head, frame, initial)
    for at, key, action in facts:
        if (head == at and isinstance(key, tuple) and action == "forget" and key not in slot_locals
                and key in frame.slots):
            del frame.slots[key]
            lower.features.add("loop-dead-spill")
    entry = frame.copy()
    frame.switch_bound = None
    linear = not loop.branched and not any(
        ins in ("blr", "ldp") for _, ins, _ in lower.code[head:latch])
    offsets = paired_offsets(lower.code, head, latch, carried, regs)
    from .array_store_checks import loop_checks

    checked_arrays, exact_items = loop_checks(lower, head, latch, regs)
    pairs = successor_pairs(lower.code, head, latch, carried, regs)
    matching = matching_indices(lower.code, head, latch, carried, regs)
    extended = _sign_extended_carries(lower.code, head, latch, carried)
    inputs = regs.copy()
    for register in carried:
        value = regs.get(register)
        if ((value is None or value.defined_low or (head, register, "forget") in facts)
                and unused_loop_input(lower, loop, register)):
            regs.pop(register, None)
            continue
        if value and isinstance(value.kind, RecordCursor):
            continue  # Derived from the checked X local, never materialize a pointer.
        value = zero_entry(lower, head, register, value)
        partial = narrow_word(lower, head, register, value) if value else None
        if value is None or value.defined_low and partial is None:
            raise Gap("unproven loop-carried register")
        # A temporary reuse of the register need not change the symbolic
        # address. Keep the proof object, never cast it to a C# integer.
        if symbolic_address(value, frame):
            invariant_addresses[register] = value
            continue
        if partial is not None:
            typed, kind, expression = partial, partial.kind, partial.text
        elif lower.layout.is_ref(value.kind):
            if not value.text or value.width != 64:
                raise Gap("unproven loop-carried reference")
            typed = loop_reference(lower, register, value, latch)
            typed = widen_reference(lower, head, register, typed)
            if register in checked_arrays or (head, register, "nullable") in facts:
                # A field reload on the backedge can be null. Re-test on each trip.
                typed = replace(typed, nonnull=False)
            if register in exact_items and typed.kind == value.kind:
                typed = replace(typed, exact_loop_class=value.kind)
            kind, expression = lower.layout.type_name(typed.kind), typed.text
        elif value.kind in ("float", "double"):
            kind, expression = value.kind, value.text
            typed = Value(kind, expression, value.width)
        else:
            widen = (head, register, "widen") in facts and value.width == 32 and not value.high_unknown
            biased = biased_counter(lower.code, head, latch, register, value, widen=widen)
            if biased or register in offsets:
                from .lowering import integer

                value = integer(value.immediate, 64)
            elif widen:
                value = read_reg(regs, "x" + register[1:])
            kind = "uint" if value.width == 32 else "ulong"
            expression = unsigned(value, value.width)
            # The backedge rewrites this register with SXTW, so it stays the
            # sign extension of its low word if the preheader value is one.
            ext32 = register in extended and (value.ext32 or value.immediate is not None
                                              and (value.immediate < 1 << 31 or value.immediate >= (1 << 64) - (1 << 31)))
            # Retain a preheader array bound only for an unsigned latch
            # that can re-establish it. Check the actual operands below.
            below = value.below if op in ("b.lo", "b.cc", "b.hi") else None
            unequal = unequal_latch_bound(lower.code, head, latch, register, value, regs) if linear else None
            below = below or unequal
            counted = None if below or (head, register, "uncounted") in facts else counted_array_bound(lower.code, head, latch, regs, register, value)
            limit = equality_limit(lower.code, head, latch, register, value, regs)
            typed = Value(kind, expression, value.width, high_unknown=value.high_unknown,
                          ext32=ext32 or counted is not None or limit is not None and value.width == 64,
                          below=below or counted, induced_index=bool(unequal or counted), at_most_length=limit,
                          counter_max=0xffffffff if biased else None)
            # A length used as W or zero extended to X must be reloaded
            # from the same immutable array snapshot at the latch.
            # The new X proof may also reach stores after the loop. Exclude
            # methods with potential reference writes until ordinary indexed
            # stores independently prove the runtime array element type.
            if value.length_of and (value.width == 32 or not any(
                    ins.startswith("st") and operands.startswith("x") and "[sp" not in operands
                    for _, ins, operands in lower.code)):
                typed = replace(typed, length_of=value.length_of)
            elif value.length_of and guarded_data_read(lower.code, head, latch, register, value, regs):
                # This loop also writes X words. Enforce independent runtime
                # element-type checks on reference stores from here onward.
                lower.features.add("loop-data-length")
                typed = replace(typed, length_of=value.length_of)
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        initial.append(f"{kind} {name} = {expression};")
        if value.kind == "ulong" and value.immediate == 0 and value.width == 64 and not value.high_unknown:
            lower.loop_zero_inputs[name] = head, register
        regs[register] = bindings[register] = replace(typed, text=name)
    for index, successor in pairs.items():
        regs[index] = replace(regs[index], word_delta=(bindings[successor].text, -1))
    matching = {x: w for x, w in matching.items() if bindings[x].ext32 and bindings[w].width == 32}
    for x, w in matching.items():
        regs[x] = replace(regs[x], extended_word=bindings[w].text, induced_index=True)
        lower.features.add("paired-array-index")
    cursors = bind_cursors(lower, head, carried, inputs, bindings, regs)
    lengths = pair_lengths(lower, inputs, bindings, regs)
    bindings.update(slot_locals)
    for register, (index, stride, bias) in offsets.items():
        regs[index] = replace(regs[index], loop_delta=(bindings[index].text, 0))
        regs[register] = replace(regs[register], loop_delta=(bindings[register].text, 0),
                                 array_offset=(bindings[index].text, stride, bias))
    stop = latch if loop.first_test is None else loop.first_test
    done = {}
    exit_frame = None

    # A continue in an inner loop cannot name its parent. Use labels
    # only when the enclosing latch can be reached from that inner body.
    labelled = loop.branched and not join and any(
        head < nested <= loop.extent and nested not in loop.rejoins for nested in lower.loops)

    def finish(at, out, flags, depth, frame, *, inner=None):
        nonlocal exit_frame
        _, branch, text = lower.code[latch if loop.first_test is not None else at]
        args = text.split(", ")
        if loop.first_test is not None:
            if not flags or flags[0].kind not in ("float", "double"):
                raise Gap("unproven floating loop condition")
            first = scalar_branch_test(out, flags, "b.gt", [], lower.layout)
            extra, out, flags = lower.path(loop.first_test + 1, out, flags, depth, frame, stop=latch)
            if extra:
                raise Gap("side effect in short-circuit loop condition")
            lower.features.add("short-circuit-loop")
        # A fresh out/x8 buffer absent at the header cannot supply an
        # input there. Forget it on the backedge only. An overlapping
        # write that killed an entry slot still fails the key check.
        retained = {k: v for k, v in frame.slots.items() if k in entry.slots}
        if ((frame.sp, frame.stack_epoch) != (entry.sp, entry.stack_epoch)
                or not entry.initialized <= frame.initialized or not entry.writes <= frame.writes):
            raise Gap("unstable loop stack slots")
        if (retained.keys() != entry.slots.keys()
                or any(v != entry.slots[k] for k, v in retained.items() if k not in slot_locals)):
            suggest_loop_slots(lower, head, entry, frame.slots)
            raise Gap("unstable loop stack slots")
        predicate = None if branch == "b" else scalar_branch_test(out, flags, branch, args, lower.layout)
        if loop.first_test is not None:
            predicate = f"({first} || {predicate})"
        taken_regs, fall_regs = out.copy(), out.copy()
        refine_array_bound(branch, flags, taken_regs, fall_regs)
        refine = scalar_refine_nonnull(lower.layout, out, flags, branch, args)
        if refine is not None:
            value, on_taken = refine
            scalar_mark_nonnull(taken_regs if on_taken else fall_regs, None, value)
        if predicate is not None and not join and loop.first_test is None and "empty-shared-cleanup" in lower.features:
            from .unwind_regions import selector_taken

            if selector_taken(out, flags, branch, args):
                # The only reachable successor is this loop's header.
                # Still validate every piece of the backedge state.
                predicate = None
                lower.features.add("constant-cleanup-exit")
        # Stack and register inputs must be evaluated simultaneously.
        for slot in slot_locals:
            taken_regs[slot] = retained[slot]
        check_cursors(cursors, taken_regs)
        check_lengths(lengths, taken_regs)
        check_offsets(offsets, bindings, taken_regs)
        check_successors(pairs, taken_regs)
        check_matching_indices(matching, taken_regs)
        if invariant_addresses:
            if any(taken_regs.get(key) != value for key, value in invariant_addresses.items()):
                raise Gap("unstable loop address identity")
            lower.features.add("loop-invariant-address")
        try:
            assignments = _loop_assignments(lower, bindings, lengths, taken_regs, head=head)
        except Gap:
            suggest_loop_registers(lower, head, bindings, optional, taken_regs)
            raise
        loop_body = []
        if at in loop.early_latches:
            lower.features.add("multiple-loop-latches")
        if predicate is not None:
            if join:
                if exit_frame is None:
                    exit_frame = frame.copy()
                    done.update(fall_regs)
                else:
                    if exit_frame.slots != frame.slots:
                        raise Gap("incompatible guarded loop stack states")
                    exit_frame.initialized &= frame.initialized
                    exit_frame.writes &= frame.writes
                    from .branch_join import common_snapshot

                    for key in tuple(done):
                        shared = common_snapshot(lower.layout, done[key], fall_regs.get(key))
                        if shared is None:
                            del done[key]
                        else:
                            done[key] = shared
                continuation = ["break;"]
            elif inner is not None:
                lower.features.add("nested-loop-continue")
                continuation = lower.path(at + 1, fall_regs, flags, depth + 1, frame.copy(), stop=inner)
            elif at in loop.early_latches:
                continuation = lower.path(at + 1, fall_regs, flags, depth + 1, frame.copy(), stop=scope)
            else:
                continuation = lower.path(latch + 1, fall_regs, flags, depth + 1, frame.copy(), stop=parent)
            loop_body = [f"if (!({predicate}))", "{", *("    " + line for line in continuation), "}"]
        loop_body.extend(assignments)
        # An inner latch can be emitted inside the fallthrough arm of
        # an outer continue. It must not fall into the outer assignments.
        if loop.branched or parent is not None:
            loop_body.append(f"goto {label};" if labelled else "continue;")
        return loop_body

    if labelled:
        lower.locals += 1
        label = f"{lower.local_prefix}Loop{lower.locals}"
    if loop.branched or parent is not None:
        scope = LoopScope(head, stop, loop.early_latches, finish, parent, loop.extent, loop.rejoins)
        from .loop_joins import crossing_joins

        scope.joins = crossing_joins(lower, scope)
        body = lower.path(head, regs, None, depth + 1, frame, stop=scope)
        if scope.joins is not None:
            body = scope.joins.finish(lower, scope, body, depth + 1)
        if parent is not None:
            lower.features.add("nested-loop")
    else:
        lowered = lower.path(head, regs, None, depth, frame, stop=stop)
        if not isinstance(lowered, tuple):
            if join:
                raise Gap("loop body leaves before its latch")
            # The normal path terminated (e.g. a proven throwing helper).
            return [*initial, *lowered]
        body, out, flags = lowered
        body.extend(finish(stop, out, flags, depth, frame))
    lower.features.add("structured-loop")
    if loop.branched:
        lower.features.add("branched-loop")
    if join:
        if exit_frame is None:
            raise Gap("loop body leaves before its latch")
        frame.slots = exit_frame.slots
        frame.initialized, frame.writes = exit_frame.initialized, exit_frame.writes
    header = f"{label}:" if labelled else "while (true)"
    lines = [*initial, header, "{", *("    " + line for line in body), "}"]
    return (lines, done) if join else lines


def _loop_assignments(lower, bindings, lengths, taken_regs, *, head=None):
    """Validate each phi input before emitting the parallel assignment."""
    from .lowering import read_reg, unsigned

    from .loop_values import low_bits, scalar_lane, spill_bits

    updates = []
    for register, local in bindings.items():
        value = taken_regs.get(register)
        if local.defined_low:
            updates.append((local.text, low_bits(value, local.defined_low)))
            continue
        if isinstance(register, tuple):
            value = spill_bits(lower, local, value)
        elif register.startswith("v"):
            value = scalar_lane(register, local, value)
        # A full W definition clears the upper word. Never truncate an X
        # input, or treat an ABI result with unknown high bits as zero.
        if (isinstance(register, str) and local.kind == "ulong" and value and value.width == 32
                and value.kind in ("int", "uint") and not value.defined_low and not value.high_unknown):
            value = read_reg(taken_regs, "x" + register[1:])
        if value is None or value.defined_low or value.width != local.width or value.high_unknown and not local.high_unknown:
            raise Gap("unstable loop-carried register width")
        if local.kind == "bool" and isinstance(register, tuple) and register[1] == 1:
            rhs = lower.convert(value, "bool")
        elif lower.layout.is_ref(local.kind):
            mixed = (local.kind == value.kind == "string" and local.literal_slot is not None
                     and local.literal_slot < 0 and (head, register, "mixed-string") in lower.loop_register_facts)
            if (not value.text or value.literal_slot != local.literal_slot and not mixed
                    or value.kind != local.kind and (local.exact_loop_class is not None
                                                    or local.literal_slot is not None
                                                    or not lower.layout.is_ref(value.kind) and value.immediate != 0)
                    or local.nonnull and not (value.receiver or value.nonnull)):
                raise Gap("unstable loop-carried reference")
            if local.exact_loop_class is not None:
                from .array_store_checks import exact_instance

                if not exact_instance(lower, value):
                    raise Gap("unstable loop-carried element class")
            rhs = value.text if value.kind == local.kind else lower.convert(value, local.kind)
        elif local.kind in ("float", "double"):
            if value.kind != local.kind:
                raise Gap("unstable loop-carried floating type")
            rhs = value.text
        else:
            if local.below and local.below != value.below:
                raise Gap("unstable loop-carried array bound")
            if local.length_of and register not in lengths and value.length_of != local.length_of:
                raise Gap("unstable loop array length")
            if local.at_most_length and local.at_most_length != value.at_most_length:
                raise Gap("unproven array equality bound on backedge")
            if local.counter_max is not None and (value.counter_max is None or value.counter_max > local.counter_max):
                raise Gap("unproven biased array counter on backedge")
            if local.ext32 and not value.ext32:
                raise Gap("unstable loop-carried sign extension")
            rhs = unsigned(value, local.width)
        if rhs != local.text:
            updates.append((local.text, rhs))
    if not updates:
        return []
    lhs, rhs = (", ".join(column) for column in zip(*updates))
    return [f"{lhs} = {rhs};" if len(updates) == 1 else f"({lhs}) = ({rhs});"]


def _sign_extended_carries(code, head, latch, carried):
    """Carried X registers that each iteration rewrites as the extension of a low word.

    Either the last write is an SXTW, or it adds a small constant to the same
    register after the body compares that register's W view (a bounds check).
    The backedge verifies the assumption on the lowered values.
    """
    last, compared = {}, set()
    for _, op, args in code[head:latch]:
        dest = args.split(", ", 1)[0] if args else ""
        if op == "cmp" and re.fullmatch(r"w\d+", dest):
            compared.add("g" + dest[1:])
        if re.fullmatch(r"[wx]\d+", dest) and op in _SCALAR_LOOP_WRITES:
            last["g" + dest[1:]] = (op, dest, args)
    result = set()
    for register in carried:
        op, dest, args = last.get(register, ("", "", ""))
        if not dest.startswith("x"):
            continue
        parts = args.split(", ")
        if op == "sxtw" or (op == "add" and len(parts) == 3 and parts[1] == dest and parts[2].startswith("#")
                            and register in compared):
            result.add(register)
    return result


def scalar_backward_return(code, target, origin):
    """An edge into an earlier private-frame epilogue has no backedge cycle."""
    for _, op, args in code[target:origin]:
        if op == "ret" and not args:
            return True
        if op in ("ldr", "ldp") and ", [sp" in args:
            continue
        if op == "add" and re.fullmatch(r"sp, sp, #(0x[0-9a-f]+|\d+)", args):
            continue
        break
    return False
