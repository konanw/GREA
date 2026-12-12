"""Lift typed straight-line Player code and bounded forward conditionals from AArch64."""

import json
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from grea.recovery.io import sha

from .components import cs_name, immediate, qualified, storage_name
from .frame import PlayerFrame
from .layout import ClosedReference, OutStruct, RefClass, Gap, VECTOR_TYPES
from .lowering import reg_key, reg_width
from .player_calls import Operand, as_value, decimal_argument, decimal_halves, framework_decimal, guid_string_wrapper, integer_register_field, native_width, number, packed_color32
from .player_flow_guards import FlowGuards, SeparateClassGuard
from .player_flow_memory import FlowMemory, MEMORY, vector_slot
from .player_flow_register_steps import RegisterSteps
from .player_flow_move_steps import MoveSteps
from .player_flow_branch_steps import BranchSteps
from .player_flow_call_steps import CallSteps
from .player_flow_signals import OP_CONTINUE, OP_UNHANDLED, Return


class _RegionState:
    """Loop state of one `PlayerFlow.region` call that its handlers share (former locals)."""
    __slots__ = (
        'args', 'depth', 'end', 'op', 'pc', 's', 'spill',
    )


class PlayerFlow(RegisterSteps, MoveSteps, BranchSteps, CallSteps, FlowGuards, FlowMemory):
    def __init__(self, registration, helpers, targets, method, allowed, owners, instructions, shared=None, spec=None):
        self.registration, self.layout = registration, registration.layout
        self.helpers, self.targets, self.allowed, self.owners = helpers, targets, allowed, owners
        self.method, self.ins = method, {pc:(op,s) for pc,op,s in instructions}
        self.regs, self.frame, self.lines, self.calls = {}, PlayerFrame(), [], []
        self.untranslated = []
        self.shared = shared or {}
        self.spec = spec
        self.fields, self.counter, self.guards, self.pc = set(), 0, set(), instructions[0][0]
        self.low, self.end = self.pc, instructions[-1][0]+4
        self.displaced_loads=[]
        for pc,op,arg in instructions:
            if op!="b": continue
            target=immediate(arg)
            if self.low<=target<self.end or pc+4>=self.end: continue
            raw=self.layout.elf.displaced_load(pc,target)
            if raw is not None:
                _,_,load,operand=next(Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN).disasm_lite(raw[:4],pc))
                self.ins[pc]=load,operand
                self.displaced_loads.append(dict(pc=pc,rva=target,sha256=sha(raw)))
        self.eh, self.handled_sites, self.arrays, self.gaps = [], set(), {}, []
        self.base_call, self.initializers = None, {}
        self.constant_aggregate_initializers=set()
        self.prebase_initializer_values = set()
        self.this_addresses = {}
        self.constructed_receivers=set()
        self.tracked_class_initializers=set()
        self.split_paths, self.branch_count = False, 0
        self.generic_arguments=tuple(self.shared.get(spec,{}).get("methodArguments",()))
        class_arguments=tuple(self.shared.get(spec,{}).get("classArguments",()))
        self.closed_instance=ClosedReference(method["declaringType"],class_arguments) if class_arguments else None
        if spec is None:
            self.return_kind = registration.kind(method["returnTypeIndex"])
        elif self.generic_arguments:
            from .player_calls import result_type
            self.return_kind=result_type(self.layout,method,self.generic_arguments,registration)
        else:
            closed = self.closed_instance or registration.method_class(spec)
            self.return_kind = registration.generic_type(method["returnTypeIndex"],closed)
            self.regs["g0"] = Operand("spec",data=spec)
        gp = 0
        if not method["flags"] & 16:
            if self.closed_instance:
                self.regs["g0"]=Operand(self.closed_instance,f"(({qualified(self.layout,self.closed_instance)})(object)this)")
            else:
                self.regs["g0"] = Operand(method["declaringType"],"this")
            gp = 1
        fp = 0
        from .player_specializations import parameters
        self.parameters=parameters(registration,method,self.generic_arguments,self.closed_instance)
        self.out_vectors={cs_name(n) for k,n in self.parameters if isinstance(k,str) and k.startswith("out ") and k[4:] in VECTOR_TYPES}
        for k,name in self.parameters:
            if isinstance(k,RefClass):
                self.regs["g"+str(gp)]=Operand("managedAddress",cs_name(name),data=k.definition)
                gp+=1
            elif isinstance(k,OutStruct):
                self.regs["g"+str(gp)]=Operand("managedAddress",cs_name(name),data=k)
                gp+=1
            elif isinstance(k,str) and k.startswith(("ref ","out ")):
                self.regs["g"+str(gp)] = Operand("managedAddress",cs_name(name),data=k.split()[1])
                gp+=1
            elif k in ("float","double"):
                self.regs["v"+str(fp)] = Operand(k,cs_name(name),width=native_width(self.layout,k))
                fp += 1
            elif isinstance(k,int) and self.layout.bits[k]&1 and not self.layout.bits[k]&2:
                if framework_decimal(self.layout, k):
                    if gp > 6 or gp % 2:
                        raise Gap("unproven Decimal parameter register pair")
                    self.regs["g"+str(gp)], self.regs["g"+str(gp+1)] = decimal_halves(k, cs_name(name))
                    gp += 2
                    continue
                color = packed_color32(self.layout, k)
                if color or integer_register_field(self.layout, k):
                    if gp >= 8:
                        raise Gap("stack-passed integer record")
                    self.regs["g"+str(gp)] = Operand(k,cs_name(name),width=32 if color else 64)
                    gp += 1
                    continue
                table = self.layout.elf.pointer(self.layout.size_ptrs+8*k)
                size = struct.unpack_from("<I",self.layout.elf.data,self.layout.elf.offset(table,4))[0]-16
                from .player_aggregates import integer_pair_members
                if size == 16 and (members := integer_pair_members(self.layout, k)):
                    if gp > 6:
                        raise Gap("stack-passed integer register pair")
                    for field in members:
                        name_in_record = storage_name(self.layout.fields[field.index]["name"])
                        self.regs[f"g{gp}"] = Operand(field.kind, f"{cs_name(name)}.{name_in_record}", width=64)
                        self.fields.add(field.index)
                        gp += 1
                    continue
                if size<=16 and self.layout.assembly[k].startswith("UnityEngine."):
                    from .player_aggregates import float_members
                    members=float_members(self.layout,k)
                    if fp+len(members)>8: raise Gap("stack-passed homogeneous float aggregate")
                    for member in members:
                        self.regs["v"+str(fp)]=Operand("float",cs_name(name)+"."+member,width=32)
                        fp+=1
                    continue
                if size<=16 or k not in owners:
                    raise Gap("unsupported by-value aggregate parameter")
                self.regs["g"+str(gp)] = Operand("byval",cs_name(name),data=k)
                gp += 1
            else:
                self.regs["g"+str(gp)] = Operand(k,cs_name(name),width=native_width(self.layout,k))
                gp += 1
        if self.generic_arguments or self.closed_instance:
            self.regs["g"+str(gp)]=Operand("specializedInfo",data=spec)
        from .player_aggregates import integer_record_fields

        if method["name"] == ".ctor" and integer_record_fields(self.layout, method["declaringType"], 24):
            self.value_constructor_fields = {field.index for field in self.layout.field_map(method["declaringType"]).values()}
        if self.return_kind in owners and integer_record_fields(self.layout, self.return_kind, 32):
            self.indirect_result = Operand("indirectResult", "nativeReturnValue", self.return_kind)
            self.regs["g8"] = self.indirect_result
            self.lines.append(f"{qualified(self.layout, self.return_kind)} {self.indirect_result.text};")


    def early_return(self, tested, op, destination):
        if not tested.text:
            return False
        if tested.kind=="bool":
            condition=("!" if op=="cbz" else "")+tested.text
        elif self.layout.is_ref(tested.kind):
            condition=("!" if op=="cbnz" else "")+f"object.ReferenceEquals({tested.text}, null)"
        else:
            return False
        cursor = destination
        while cursor < min(destination+32,self.end) and self.ins[cursor][0] in ("ldp","ldr") and "[sp" in self.ins[cursor][1]:
            cursor+=4
        restore_end=cursor
        adjust=self.ins.get(cursor)
        if adjust and adjust[0]=="add" and re.fullmatch(r"sp, sp, #(0x[0-9a-f]+|[0-9]+)",adjust[1]):
            cursor+=4
        else:
            adjust=None
        if self.ins.get(cursor)!=("ret",""):
            return False
        original_pc = self.pc
        saved = self.regs,self.frame,self.lines
        self.regs,self.frame,self.lines = self.regs.copy(),self.frame.copy(),[]
        try:
            for pc in range(destination,restore_end,4):
                self.frame.access(*self.ins[pc],self.regs,reg_key,reg_width)
            if adjust:
                self.frame.adjust(immediate(adjust[1].split(", ")[-1]))
            self.ret()
            statements = self.lines
        finally:
            self.regs,self.frame,self.lines = saved
            self.pc = original_pc
        self.lines.extend(["if ("+condition+")","{",*("    "+line for line in statements),"}"])
        return True

    def async_builder_address(self, base, offset):
        from .player_async import builder_address
        return builder_address(self, base, offset)


    def conditional(self, tested, op, destination, depth, *, condition=None):
        if depth > (32 if self.split_paths else 8) or (condition is None and (tested is None or not tested.text)):
            raise Gap("unresolved native condition")
        if condition is None:
            if self.layout.is_ref(tested.kind):
                condition = f"object.ReferenceEquals({tested.text}, null)"
                if op=="cbz":
                    condition = "!"+condition
            elif tested.kind == "bool":
                condition = ("" if op=="cbz" else "!")+tested.text
            elif tested.kind in ("int","long","uint","ulong"):
                condition = f"({tested.text} {'!=' if op=='cbz' else '=='} 0)"
            elif isinstance(tested.kind,int) and self.layout.bits[tested.kind]&2:
                from .player_blocks import word
                value=word(self,tested,native_width(self.layout,tested.kind))
                condition=f"({value} {'!=' if op=='cbz' else '=='} 0)"
            else:
                raise Gap("unsupported managed branch test")
        if self.split_paths:
            if self.branch_count>=128:
                raise Gap("managed path expansion budget reached")
            self.branch_count+=1
            before,frame,guards=self.regs,self.frame,self.guards
            outer=self.lines
            arms=[]
            try:
                for branch in (self.pc+4,destination):
                    self.regs,self.frame,self.guards,self.lines=before.copy(),frame.copy(),guards.copy(),[]
                    if tested is not None and self.layout.is_ref(tested.kind) and (branch==destination)==(op=="cbz"):
                        self.regs={k:(number(0,v.width) if v==tested else v) for k,v in self.regs.items()}
                    try:
                        if self.region(branch,self.end,depth+1) is not True:
                            raise Gap("branch did not reach its return")
                    except Gap as gap:
                        self.stop(gap)
                    arms.append(self.lines)
            finally:
                self.regs,self.frame,self.guards,self.lines=before,frame,guards,outer
            outer.extend(["if ("+condition+")","{",*("    "+s for s in arms[0]),"}",
                          "else","{",*("    "+s for s in arms[1]),"}"])
            return None
        before, frame, guards = self.regs.copy(), self.frame.copy(), self.guards.copy()
        outer = self.lines
        start = self.pc+4
        last = self.ins.get(destination-4)
        join = immediate(last[1]) if last and last[0]=="b" else destination
        diamond = destination < join < self.end
        ranges = [(start,destination-4),(destination,join)] if diamond else [(start,destination),(destination,destination)]
        arms = []
        try:
            for first,end in ranges:
                self.regs,self.frame,self.guards,self.lines = before.copy(),frame.copy(),guards.copy(),[]
                try:
                    result = self.region(first,end,depth+1)
                    terminal = result is True
                    resume = (join if diamond else destination) if type(result) is bool else result
                except Gap as exc:
                    self.stop(exc)
                    terminal = True
                    resume = None
                arms.append((self.lines,self.regs,self.frame,self.guards,terminal,resume))
        finally:
            self.lines = outer
        live = [arm for arm in arms if not arm[4]]
        if live:
            if any(arm[5]!=live[0][5] for arm in live):
                raise Gap("conditional arms reach different continuations")
            if any(arm[2].sp!=frame.sp for arm in live):
                raise Gap("unbalanced conditional stack")
            self.regs = {}
            for key,first in live[0][1].items():
                values = [arm[1].get(key) for arm in live]
                if any(v is None or v.kind!=first.kind or v.width!=first.width for v in values):
                    continue
                if all(v==first for v in values) and (first==before.get(key) or not first.text.startswith("nativeValue")):
                    self.regs[key] = first
                elif all(v.text for v in values):
                    if first.kind in ("interfaceSlot","interfaceCode","interfaceInfo","closedVtable","closedVirtualCode","closedVirtualInfo",
                                      "objectVtable","virtualCode","virtualInfo",
                                      "managedAddress","literalAddress","intElement","referenceElement"):
                        raise Gap("conditional arms reach different continuations")
                    self.counter+=1
                    name = "nativeValue"+str(self.counter)
                    outer.append(f"{qualified(self.layout,first.kind)} {name};")
                    for arm,value in zip(live,values):
                        arm[0].append(name+" = "+value.text+";")
                    self.regs[key] = Operand(first.kind,name,width=first.width)
            self.frame = frame.copy()
            self.frame.slots = {k:v for k,v in live[0][2].slots.items()
                                if all(k in arm[2].slots and arm[2].slots[k]==v for arm in live)
                                and (not v or not v.text.startswith("nativeValue") or v in before.values())}
            self.guards = set.intersection(*(arm[3] for arm in live))
        outer.extend(["if ("+condition+")","{",*("    "+v for v in arms[0][0]),"}"])
        if arms[1][0]:
            outer.extend(["else","{",*("    "+v for v in arms[1][0]),"}"])
        return live[0][5] if live else None

    def object_array_store(self, source_reg, join):
        # Reference assignability and array bounds are statically known for an
        # exact fresh object[] with positive length and a constant element zero.
        pc = self.pc
        first = self.ins.get(pc+4)
        if join!=pc+24 or not first or first[0]!="ldr" or self.ins.get(pc+8,("", ""))[0]!="mov":
            return False
        m = MEMORY.fullmatch(first[1])
        if not m or m[1]!="x8" or m[3]:
            return False
        array_reg = m[2]
        move = self.ins[pc+8][1].split(", ")
        if move[0]!="x0" or self.read(move[1])!=self.read(source_reg):
            return False
        iid = self.helpers.get("isInstance")
        if not iid or self.ins.get(pc+12)!=("ldr","x1, [x8, #0x40]") or self.ins.get(pc+16)!=("bl",f"#{iid:#x}"):
            return False
        success = self.ins.get(pc+20)
        if not success or success[0]!="cbz" or not success[1].startswith("x0, "):
            return False
        if self.ins.get(join)!=("ldr",f"w8, [{array_reg}, #0x18]"):
            return False
        check = self.ins.get(join+4)
        if not check or check[0]!="cbz" or not check[1].startswith("w8, "):
            return False
        value, array = self.read(source_reg),self.read(array_reg)
        if array.kind!="object[]" or self.arrays.get(array.text,0)<1 or not self.layout.is_ref(value.kind):
            return False
        self.clobber()
        return True

    def stack_load(self,offset,size,dest):
        try:
            return self.frame.load(offset,size)
        except Gap:
            for (start,width),value in self.frame.slots.items():
                if value is not None and value.kind=="recordPart" and start<=offset<=start+width-size:
                    kind,part_offset=value.data
                    return self.loaded(Operand("byval",value.text,kind),part_offset+offset-start,dest,size)
            raise

    def ret(self):
        from .player_aggregates import integer_pair_expression, integer_pair_members

        if self.frame.sp != 0:
            raise Gap("unbalanced return frame")
        if any(isinstance(k,OutStruct) and k.size>16 and ("outWritten",cs_name(n)) not in self.guards
               for k,n in getattr(self,"parameters",())):
            raise Gap("return with an unassigned out record")
        if self.return_kind == "void":
            self.lines.append("return;")
        elif (indirect := getattr(self, "indirect_result", None)) is not None:
            if ("outWritten", indirect.text) not in self.guards:
                raise Gap("indirect result is not fully assigned")
            self.lines.append(f"return {indirect.text};")
        elif framework_decimal(self.layout, self.return_kind):
            self.lines.append(f"return {decimal_argument(self, self.return_kind, 0)};")
        elif members := integer_pair_members(self.layout, self.return_kind):
            expression = integer_pair_expression(self, self.return_kind, members, (self.read("x0"), self.read("x1")))
            self.lines.append(f"return {expression};")
        else:
            k = self.return_kind
            reg = ("s" if k=="float" else "d" if k=="double" else "w" if native_width(self.layout,k)==32 else "x")+"0"
            self.lines.append("return " + as_value(self.layout,self.read(reg),k) + ";")

    def region(self, pc, end, depth):
        st = _RegionState(); st.pc = pc
        while st.pc < end:
            self.pc = st.pc
            st.op,s = self.ins[st.pc]
            st.args = s.split(", ")
            if st.op in ("ldp", "stp") and s.startswith("q"):
                from .player_aggregates import transfer_integer_record_pair

                if transfer_integer_record_pair(self, st.op, s):
                    st.pc += 4
                    continue
            if st.op in ("ldr", "ldur", "ldp") and (s.startswith("q") or self.ins.get(st.pc + 4, ("", ""))[1].startswith("q")):
                from .player_aggregates import static_record_copy

                if (next_pc := static_record_copy(self, st.pc)) is not None:
                    if next_pc > end:
                        return next_pc
                    st.pc = next_pc
                    continue
            if (st.op,s)==("ldr","w10, [x0, #0x1c]"):
                from .player_collections import inline_record_add
                next_pc=inline_record_add(self,st.pc)
                if next_pc is not None:
                    if next_pc>end: return next_pc
                    st.pc=next_pc
                    continue
            protected=next((site for site in self.eh if site[0]==st.pc),None)
            if protected is not None:
                from .player_eh import normal_dispose_return
                if normal_dispose_return(self,protected,depth):
                    return True
            if (st.op,s)==("ldrh","w9, [x8, #0x12a]") and "interfaceLookup" in self.helpers:
                from .player_interfaces import lookup
                next_pc=lookup(self)
                if next_pc is not None:
                    st.pc=next_pc
                    continue
            if st.op in ("br","blr") and self.regs.get(reg_key(s),Operand("unknown")).kind=="interfaceCode":
                from .player_interfaces import invoke
                invoke(self,self.read(s))
                if st.op=="br":
                    self.ret()
                    return True
                st.pc+=4
                continue
            if st.op in ("br","blr") and self.regs.get(reg_key(s),Operand("unknown")).kind=="closedVirtualCode":
                from .player_specializations import invoke_virtual
                invoke_virtual(self,self.read(s))
                if st.op=="br":
                    self.ret()
                    return True
                st.pc+=4
                continue
            if st.op in ("br","blr") and self.regs.get(reg_key(s),Operand("unknown")).kind=="contextCode":
                from .player_collections import resize_call
                resize_call(self,self.read(s).data)
                if st.op=="br":
                    self.ret()
                    return True
                st.pc+=4
                continue
            if st.op in ("blr","br") and self.regs.get(reg_key(s),Operand("unknown")).kind=="frameworkCode":
                from .player_collections import method_context_call
                method_context_call(self,self.read(s).data)
                if st.op=="br":
                    self.ret()
                    return True
                st.pc+=4
                continue
            if st.op=="ldr" and s.startswith("w8, [x0, ") and self.ins.get(st.pc+4)==("cmp","w20, w8"):
                from .player_collections import counted_loop
                next_pc = counted_loop(self)
                if next_pc is not None:
                    st.pc=next_pc
                    continue
            if st.op=="ldrh" and self.spec is not None and not self.generic_arguments:
                next_pc = self.context_dispatch()
                if next_pc is not None:
                    if next_pc>end:
                        return next_pc
                    st.pc = next_pc
                    continue
            if st.op=="ldr" and s=="x8, [x21]" and "interfaceLookup" in self.helpers:
                from .player_interfaces import aggregate_call
                next_pc = aggregate_call(self)
                if next_pc:
                    st.pc = next_pc
                    continue
            if st.op=="sub" and s.startswith("w9, w10, "):
                from .player_interfaces import enum_switch
                if enum_switch(self,depth):
                    return True
            if st.op == "adrp" and s.startswith("x10, ") and "interfaceLookup" in self.helpers:
                from .player_interfaces import tail
                if tail(self):
                    return True
            spill = re.fullmatch(r"([xw](?:[0-9]+|zr)), \[sp(?:, #(0x[0-9a-f]+|[0-9]+))?\]",s)
            st.depth, st.end, st.s, st.spill = depth, end, s, spill
            flow = self.register_step(st)
            if flow is OP_UNHANDLED: flow = self.move_step(st)
            if flow is OP_UNHANDLED: flow = self.branch_step(st)
            if flow is OP_UNHANDLED: flow = self.call_step(st)
            if flow is OP_CONTINUE: continue
            if isinstance(flow, Return): return flow.value
            st.pc += 4
        return st.pc if st.pc>end else False

    def stop(self,reason,*,detail=None,indent=""):
        specialization = f" MethodSpec {self.spec}" if self.spec is not None else ""
        msg = f"GREA ARM64 MethodDef {self.method['index']} at {self.pc:#x}:{specialization} {reason}"
        expression=json.dumps(msg)+(f' + ": " + {detail}' if detail else "")
        self.lines.append(indent+"throw new global::System.NotSupportedException("+expression+");")
        self.gaps.append(dict(frontierRva=self.pc,reason=str(reason)))

    def run(self):
        try:
            from .player_eh import protected_sites
            self.eh = protected_sites(self.layout.elf,self.low,self.end-self.low)
            if not guid_string_wrapper(self) and self.region(self.low,self.end,0) is not True:
                raise Gap("function fell through its exact extent")
            if self.method["name"]==".ctor" and not self.gaps:
                if self.base_call is None:
                    from .player_aggregates import positional_integer_pair
                    value_fields = getattr(self, "value_constructor_fields", ())
                    full_value = value_fields and all(("valueConstructorField", idx) in self.guards for idx in value_fields)
                    if not (full_value or positional_integer_pair(self, self.method, self.low)):
                        raise Gap("unproved constructor base call")
                elif self.ins[self.base_call][0]=="b":
                    from .player_constructors import initializers, plain_base_prefix
                    if not (len(self.lines)==2 and self.lines[-1]=="return;" and plain_base_prefix(self) and
                            self.lines[0].startswith("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(")):
                        try:
                            self.initializers=initializers(self)
                        except Gap:
                            # An empty base allows the original writes to remain in their native order in the body.
                            parent=self.registration.parent(self.method["declaringType"])
                            if (not plain_base_prefix(self) or isinstance(parent,ClosedReference) and
                                    self.has_static_ctor(parent.definition) is not None): raise
                        else:
                            self.lines=["return;"]
        except Gap as exc:
            if self.method["name"]==".ctor" and self.base_call is not None and self.lines[-1:]==["return;"]:
                self.lines.clear()
            self.stop(exc)
        result = dict(status="translated",calls=self.calls)
        if hasattr(self,"engine_base_init"): result["initializeBeforeBase"]=self.engine_base_init
        if hasattr(self, "base_arguments"):
            result["baseConstructorArguments"] = self.base_arguments
        if self.gaps:
            result.update(status="prefix" if len(self.lines)>1 else "blocked",**self.gaps[0],frontiers=self.gaps)
        if self.handled_sites:
            result["managedCatchSites"] = sorted(self.handled_sites)
        if self.untranslated:
            result["untranslatedManagedCalls"] = self.untranslated
        return self.lines,result


def scalar_refine_nonnull(layout, regs, flags, op, args):
    """Refine the non-null arm of a proven full-width reference comparison."""
    from .lowering import integer, read_reg

    if op in ("cbz", "cbnz") and args[0].startswith("x"):
        candidate, zero = read_reg(regs, args[0]), integer(0, 64)
    elif op in ("b.eq", "b.ne") and flags and len(flags) == 3 and flags[2] == 64:
        candidate, zero = flags[:2]
        if candidate.immediate == 0:
            candidate, zero = zero, candidate
    else:
        return None
    if zero.immediate != 0 or not layout.is_ref(candidate.kind) or not candidate.text:
        return None
    return candidate, op in ("cbnz", "b.ne")


def scalar_mark_nonnull(regs, frame, value):
    """Transfer a proof to aliases of the same snapshot, including private spills."""
    from dataclasses import replace

    for bindings in (regs, frame.slots if frame is not None else {}):
        for location, other in bindings.items():
            if other is not None and (other.kind, other.width, other.text) == (value.kind, value.width, value.text):
                bindings[location] = replace(other, nonnull=True)
