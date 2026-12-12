"""Specialized, delegate, virtual and direct calls, tail branches and returns of a Player method.

Mixin of ``player_flow.PlayerFlow``; ``region`` calls the handler with its loop state.
"""

from .components import cs_name, framework_type, immediate, qualified
from .layout import ClosedReference, Gap, MATRIX_TYPES, ReferenceVector, VECTOR_TYPES, ValueVector, WIDTH
from .lowering import reg_key
from .player_calls import Operand, as_value, call, native_width
from .player_flow_signals import OP_CONTINUE, Return


class CallSteps:
    def call_step(self, st):
        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""
        end, s = st.end, st.s
        if st.op in ("blr","br") and self.regs.get(reg_key(s),Operand("unknown")).kind=="specializedCode":
            from .player_specializations import invoke
            invoke(self,self.read(s).data)
            if st.op=="br":
                self.ret()
                return Return(True)
        elif st.op in ("blr","br") and self.regs.get(reg_key(s),Operand("unknown")).kind=="delegateCode":
            from .player_calls import invoke_delegate
            invoke_delegate(self,self.read(s))
            if st.op=="br":
                self.ret()
                return Return(True)
        elif st.op in ("blr","br") and self.regs.get(reg_key(s),Operand("unknown")).kind=="virtualCode":
            function,obj = self.read(s),self.read("x0")
            from .player_calls import inherited_engine_call
            if inherited_engine_call(self,function,obj):
                if st.op=="br":
                    self.ret()
                    return Return(True)
                st.pc+=4
                return OP_CONTINUE
            m = self.layout.methods[function.data]
            ret=self.registration.kind(m["returnTypeIndex"])
            from .player_calls import accepts
            dynamic=(obj.kind=="object" and obj.text==function.text and m["declaringType"]==self.registration.object_type)
            string_method=(obj.kind=="string" and obj.text==function.text and m["declaringType"]==self.registration.system_string)
            abstract=(obj.kind==m["declaringType"] and obj.text==function.text and m["flags"]&1024 and m["index"] in self.allowed)
            leaf=(isinstance(obj.kind,int) and obj.text==function.text and m["index"] in self.allowed and m["flags"]&0x450==0x40
                  and self.layout.types[obj.kind]["genericContainerIndex"]<0 and obj.kind not in self.registration.nongeneric_children
                  and (obj.kind==m["declaringType"] or isinstance(parent:=self.registration.parent(obj.kind),ClosedReference)
                       and parent.definition==m["declaringType"]))
            implementations={}
            guarded=False
            permitted=getattr(self.registration,"guarded_virtuals",{}).get(m["index"])
            if (obj.kind==m["declaringType"] and obj.text==function.text and m["index"] in self.allowed
                    and permitted is None and m["flags"]&0x450==0x40 and obj.kind in self.registration.nongeneric_children):
                implementations=self.registration.projected_virtual(obj.kind,m,self.allowed)
            if (permitted and isinstance(obj.kind,int) and obj.text==function.text and accepts(self.layout,obj.kind,m["declaringType"])
                    and self.registration.virtual_method(obj.kind,m["slot"])==m):
                implementations={tid:target for tid,target in permitted.items() if accepts(self.layout,tid,obj.kind)}
                guarded=bool(implementations)
            selected_virtual=leaf or bool(implementations)
            access=m["flags"]&7
            from .components import virtual_access
            projected_internal = (selected_virtual and access in (4,5) and m["index"] in self.allowed
                                  and not framework_type(self.layout,m["declaringType"])
                                  and virtual_access(self.registration,m) == "internal ")
            accessible=(m["flags"]&0x47==0x46 or selected_virtual and (access==3 or projected_internal) and
                        self.layout.assembly[self.method["declaringType"]]==self.layout.assembly[m["declaringType"]] or
                        (abstract or selected_virtual and access in (4,5)) and self.method["declaringType"]==m["declaringType"] or
                        guarded and access in (4,5) and obj.text=="this" and self.method["declaringType"]==obj.kind)
            if (not (dynamic or abstract or selected_virtual or string_method or isinstance(obj.kind,int) and self.layout.assembly[obj.kind] in ("mscorlib","UnityEngine.UI","UnityEngine.CoreModule") and accepts(self.layout,obj.kind,m["declaringType"]))
                    or not accessible or any(lo<=st.pc<hi for lo,hi,_,_ in self.eh)):
                raise Gap("unsupported managed virtual invocation")
            parameters=[k for k,_ in self.layout.parameters(m,self.registration.kind)]
            if self.read("x"+str(1+sum(k not in ("float","double") for k in parameters)))!=Operand("virtualInfo",function.text,data=function.data):
                raise Gap("unmatched virtual MethodInfo")
            if abstract or selected_virtual:
                narrow=("sbyte","byte","short","ushort","char")
                integral=(*narrow,"bool","int","uint","long","ulong")
                if len(parameters)>6 or any(not (self.layout.is_ref(k) or k in integral) for k in parameters):
                    raise Gap("unsupported managed virtual parameter ABI")
                st.args=[]
                for i,k in enumerate(parameters,1):
                    register=("w" if native_width(self.layout,k)==32 else "x")+str(i)
                    value=as_value(self.layout,self.read(register),k)
                    # A bare integer literal could bind to a different C# overload.
                    st.args.append(f"({k})({value})" if k in narrow else value)
                prop=self.registration.engine_property(m["index"]) if m["flags"]&0x800 and m["name"].startswith(("get_","set_")) else None
                if prop:
                    expression=obj.text+"."+cs_name(prop.name)
                    if m["index"]==prop.setter: expression+=" = "+st.args[0]
                else:
                    expression=f"{obj.text}.{cs_name(m['name'])}({', '.join(st.args)})"
            elif string_method:
                if parameters or (m["name"],ret) not in (("GetHashCode","int"),("ToString","string")):
                    raise Gap("unsupported System.String virtual method")
                expression=f"{obj.text}.{m['name']}()"
            elif dynamic:
                if m["name"]!="ToString" or parameters or ret!="string": raise Gap("unsupported System.Object virtual method")
                expression=obj.text+".ToString()"
            elif (self.layout.assembly[obj.kind]=="mscorlib" and self.layout.names[obj.kind]==("System","Random")
                  and m["declaringType"]==obj.kind and m["name"]=="Next" and parameters==["int","int"]
                  and ret=="int" and obj.text==function.text):
                minimum,maximum=(as_value(self.layout,self.read(reg),"int") for reg in ("w1","w2"))
                expression=f"{obj.text}.Next({minimum}, {maximum})"
            elif self.layout.names[obj.kind] in (("System","Type"),("System.Text","StringBuilder")) and m["name"]=="ToString" and not parameters and ret=="string":
                expression=obj.text+".ToString()"
            elif (self.layout.names[obj.kind]==("System","Type") and self.layout.assembly[obj.kind]=="mscorlib"
                    and m["declaringType"]==obj.kind and m["name"]=="get_FullName" and not parameters and ret=="string"):
                expression=obj.text+".FullName"
            elif (self.layout.names[obj.kind] == ("System", "Exception") and self.layout.assembly[obj.kind] == "mscorlib"
                  and m["declaringType"] == obj.kind and m["name"] == "ToString" and not parameters and ret == "string"):
                expression = obj.text + ".ToString()"
            elif self.layout.names[obj.kind]==("System","Type") and m["name"]=="get_Name" and not parameters and ret=="string":
                expression=obj.text+".Name"
            elif (self.layout.names[obj.kind]==("System.Reflection","Assembly") and m["name"]=="GetType" and parameters==["string"]
                  and isinstance(ret,int) and self.layout.names[ret]==("System","Type") and self.layout.assembly[ret]=="mscorlib"):
                expression=obj.text+".GetType("+as_value(self.layout,self.read("x1"),"string")+")"
            elif (self.layout.names[obj.kind]==("System","Type") and m["name"]=="GetField" and len(parameters)==2 and parameters[0]=="string"
                  and isinstance(parameters[1],int) and self.layout.assembly[parameters[1]]=="mscorlib"
                  and self.layout.names[parameters[1]]==("System.Reflection","BindingFlags") and isinstance(ret,int)
                  and self.layout.assembly[ret]=="mscorlib" and self.layout.names[ret]==("System.Reflection","FieldInfo")):
                key=as_value(self.layout,self.read("x1"),"string")
                flags=as_value(self.layout,self.read("w2"),parameters[1])
                expression=f"{obj.text}.GetField({key}, {flags})"
            elif self.layout.names[obj.kind]==("System.Reflection","FieldInfo") and m["name"]=="GetValue" and parameters==["object"] and ret=="object":
                expression=obj.text+".GetValue("+as_value(self.layout,self.read("x1"),"object")+")"
            elif self.layout.names[obj.kind]==("System.Text","Encoding") and m["name"]=="GetString" and parameters==["byte[]"] and ret=="string":
                expression=obj.text+".GetString("+as_value(self.layout,self.read("x1"),"byte[]")+")"
            elif self.layout.names[obj.kind]==("System.Text","Encoding") and m["name"]=="GetBytes" and parameters==["string"] and ret=="byte[]":
                expression=obj.text+".GetBytes("+as_value(self.layout,self.read("x1"),"string")+")"
            elif (self.layout.names[obj.kind]==("System.Text","Encoding") and self.layout.assembly[obj.kind]=="mscorlib"
                  and m["name"]=="GetByteCount" and parameters==["string"] and ret=="int"):
                expression=f"{obj.text}.GetByteCount({as_value(self.layout, self.read('x1'), 'string')})"
            elif (self.layout.names[obj.kind]==("System.Text","Encoding") and self.layout.assembly[obj.kind]=="mscorlib"
                  and m["name"]=="GetBytes" and parameters==["string","int","int","byte[]","int"] and ret=="int"):
                st.args = [as_value(self.layout,self.read(reg),kind)
                        for kind,reg in zip(parameters,("x1","w2","w3","x4","w5"))]
                expression=f"{obj.text}.GetBytes({', '.join(st.args)})"
            elif self.layout.names[obj.kind]==("System.Text","Encoding") and m["name"]=="GetString" and parameters==["byte[]","int","int"] and ret=="string":
                st.args=[as_value(self.layout,self.read(reg),k) for k,reg in zip(parameters,("x1","w2","w3"))]
                expression=obj.text+".GetString("+", ".join(st.args)+")"
            elif self.layout.names[obj.kind]==("System.IO","FileStream") and m["name"]=="get_Length" and ret=="long" and not parameters:
                expression=obj.text+".Length"
            elif self.layout.names[obj.kind]==("System.IO","FileStream") and (
                    (m["name"] in ("Flush","Close") and ret=="void" and not parameters) or
                    (m["name"],ret) in (("Read","int"),("Write","void")) and parameters==["byte[]","int","int"] or
                    m["name"]=="Seek" and ret=="long" and len(parameters)==2 and parameters[0]=="long" and
                    self.layout.names.get(parameters[1])==("System.IO","SeekOrigin")):
                st.args=[as_value(self.layout,self.read(("w" if native_width(self.layout,k)==32 else "x")+str(i)),k) for i,k in enumerate(parameters,1)]
                expression=f"{obj.text}.{m['name']}({', '.join(st.args)})"
            elif self.layout.names[obj.kind] in (("System.IO","StringReader"),("System.IO","StreamReader")) and m["name"] in ("Read","Peek") and not parameters and ret=="int":
                expression=obj.text+"."+m["name"]+"()"
            elif self.layout.names[obj.kind] in (("System.IO","StringReader"),("System.IO","StreamReader")) and m["name"]=="ReadLine" and not parameters and ret=="string":
                expression=obj.text+".ReadLine()"
            elif (self.layout.assembly[obj.kind]=="UnityEngine.UI" and self.layout.names[obj.kind]==("UnityEngine.UI","Text")
                    and m["name"]=="set_text" and parameters==["string"] and ret=="void"):
                expression=obj.text+".text = "+as_value(self.layout,self.read("x1"),"string")
            elif (self.layout.assembly[obj.kind]=="UnityEngine.UI" and self.layout.names[obj.kind]==("UnityEngine.UI","Slider")
                    and m["name"]=="set_value" and parameters==["float"] and ret=="void"):
                expression=obj.text+".value = "+as_value(self.layout,self.read("s0"),"float")
            elif (self.layout.assembly[obj.kind]=="UnityEngine.CoreModule"
                    and self.layout.names[obj.kind] in (("UnityEngine", "Texture"), ("UnityEngine", "Texture2D"))
                    and m["name"] in ("get_width","get_height") and not parameters and ret=="int"):
                expression=obj.text+"."+m["name"][4:]
            elif (self.layout.names[obj.kind]==("UnityEngine.UI","Image") and self.layout.assembly[obj.kind]=="UnityEngine.UI"
                    and m["name"]=="SetNativeSize" and not parameters and ret=="void"):
                expression=obj.text+".SetNativeSize()"
            else:
                raise Gap("unsupported managed virtual invocation")
            if guarded:
                self.counter+=1
                runtime=f"nativeReceiverType{self.counter}"
                self.lines.append(f"global::System.Type {runtime} = {obj.text}.GetType();")
                check=" && ".join(f"{runtime} != typeof({qualified(self.layout,tid)})" for tid in implementations)
                self.lines.extend(["if ("+check+")","{"])
                reason=f"unselected runtime receiver for virtual slot {m['slot']} of MethodDef {m['index']}"
                self.stop(reason,detail=runtime+".FullName",indent="    ")
                self.lines.append("}")
            value=None
            if ret=="void": self.lines.append(expression+";")
            else: value=self.local(ret,expression)
            self.calls.append(dict(pc=st.pc,virtualMethod=m["index"],slot=m["slot"],
                                   **({"implementations":implementations} if implementations else {}),
                                   **({"exactReceiverGuard":True} if guarded else {})))
            self.clobber()
            if value is not None: self.regs["g0"]=value
            if st.op=="br":
                self.ret()
                return Return(True)
        elif st.op in ("bl","b"):
            target = immediate(s)
            callee=self.targets.get(target)
            if st.op == "bl" and callee and callee["name"] == ".ctor" and self.regs.get("g0", Operand("unknown")).kind == "allocation":
                from .player_constructors import inline_float_constructor
                next_pc = inline_float_constructor(self, callee, target)
                if next_pc is not None:
                    if next_pc > end: return Return(next_pc)
                    st.pc = next_pc
                    return OP_CONTINUE
            if (st.op=="bl" and callee and self.layout.names[callee["declaringType"]]==("System.IO","FileStream")
                    and callee["name"]==".ctor" and {"arrayNew","interfaceLookup"}<=self.helpers.keys()):
                from .player_streams import read_stream
                if read_stream(self,callee):
                    return Return(True)
            if target==self.helpers.get("resolveMetadata") and st.op=="bl":
                slot = self.read("x0")
                if slot.kind != "slot" or any(lo <= st.pc < hi for lo, hi, _, _ in self.eh):
                    raise Gap("unproven metadata resolver input or exception behavior")
                address = slot.data[0]
                already_initialized = address in self.guards
                self.guards.add(address)
                try:
                    value = self.loaded(slot, 0, "x0", 8)
                finally:
                    if not already_initialized:
                        self.guards.remove(address)
                self.clobber()
                self.regs["g0"] = value
                self.calls.append(dict(pc=st.pc, target=target, runtimeHelper="resolveMetadata", metadataSlot=address))
            elif target==self.helpers.get("isInstance") and st.op=="bl":
                obj,klass=self.read("x0"),self.read("x1")
                if klass.kind not in ("class","managedVectorElementClass") or not self.layout.is_ref(obj.kind):
                    raise Gap("unproven is-instance receiver or class")
                self.include_reference(klass.data)
                if klass.kind=="managedVectorElementClass":
                    val=self.local("object",f"{klass.text}.GetType().GetElementType().IsInstanceOfType({obj.text}) ? (object){obj.text} : null")
                elif self.layout.is_ref(klass.data):
                    val=obj if obj.kind==klass.data else self.local(klass.data,f"({obj.text} as {qualified(self.layout,klass.data)})")
                elif obj.kind=="object" and klass.data in ("bool","int","uint","long","ulong"):
                    val=self.local("object",f"{obj.text} is {klass.data} ? {obj.text} : null")
                else:
                    raise Gap("unproven boxed is-instance operand")
                self.clobber()
                self.regs["g0"]=val
            elif target==self.helpers.get("unbox") and st.op=="bl":
                obj=self.read("x0")
                if obj.kind!="object" or not isinstance(obj.data,tuple) or obj.data[0]!="box":
                    raise Gap("unbox has no proven original boxed type")
                self.clobber()
                self.regs["g0"]=Operand("unboxed",obj.text,obj.data[1])
            elif target == self.helpers.get("box") and st.op=="bl":
                k,ptr = self.read("x0"),self.read("x1")
                if k.kind!="class" or ptr.kind!="stack":
                    raise Gap("unproven boxing context")
                base = self.layout.scalar(k.data) if isinstance(k.data,int) and self.layout.bits[k.data]&2 else k.data
                if base not in ("bool","byte","sbyte","char","short","ushort","int","uint","long","ulong","float","double"):
                    raise Gap("unresolved boxed value layout")
                val = self.frame.load(ptr.data,WIDTH[base])
                if not val:
                    raise Gap("box reads an uninitialized stack value")
                boxed = self.local("object","(object)("+as_value(self.layout,val,k.data)+")")
                self.clobber()
                self.regs["g0"] = Operand("object",boxed.text,data=("box",k.data))
            elif st.op=="bl" and target==self.helpers.get("compareExchangeReference"):
                address=self.read("x0")
                if address.kind!="fieldAddress" or not self.layout.is_ref(address.data[1]):
                    raise Gap("atomic compare-exchange needs an addressable managed reference field")
                _,kind,member=address.data
                value,comparand=(as_value(self.layout,self.read(register),kind) for register in ("x1","x2"))
                result=self.local(kind,f"global::System.Threading.Interlocked.CompareExchange(ref {address.text}.{member}, {value}, {comparand})")
                self.regs.pop("g8",None)
                self.regs.pop("g9",None)
                self.regs["g0"]=result
                self.calls.append(dict(pc=st.pc,target=target,runtimeHelper="compareExchangeReference"))
            elif st.op=="bl" and target==self.helpers.get("memoryBarrier"):
                self.lines.append("global::System.Threading.Thread.MemoryBarrier();")
                self.calls.append(dict(pc=st.pc,target=target,runtimeHelper="memoryBarrier"))
            elif target==self.helpers.get("arrayNewDimensions") and st.op=="bl":
                klass,shape=self.read("x0"),self.read("x1")
                if klass.kind!="class" or klass.data not in MATRIX_TYPES or shape.kind!="stack":
                    raise Gap("unproven rectangular array type or dimensions")
                lengths=[self.frame.load(shape.data+8*i,8) for i in range(2)]
                if any(n.kind!="bits" or n.data>0x7fffffff for n in lengths):
                    raise Gap("unproven bounded rectangular array dimensions")
                value=self.local(klass.data,f"new {klass.data[:-3]}[{lengths[0].data}, {lengths[1].data}]")
                self.arrays[value.text]=lengths[0].data*lengths[1].data
                self.clobber()
                self.regs["g0"]=value
                self.calls.append(dict(pc=st.pc,target=target,runtimeHelper="arrayNewDimensions",lengths=[n.data for n in lengths]))
            elif target == self.helpers.get("arrayNew") and st.op=="bl":
                klass,n = self.read("x0"),self.read("w1")
                if klass.kind!="class" or not (isinstance(klass.data,(ReferenceVector,ValueVector)) or klass.data in VECTOR_TYPES):
                    raise Gap("unsupported managed array allocation")
                full=self.read("x1")
                if full.kind=="bits" and full.data<=0x7fffffff: count=str(full.data)
                elif full.kind=="ulong" and n.kind in ("int","uint"):
                    count=f"checked((int)({full.text}))"
                else: raise Gap("unproven native array length")
                self.include_reference(klass.data)
                spelling=qualified(self.layout,klass.data)
                element=spelling
                while element.endswith("[]"): element=element[:-2]
                value = self.local(klass.data,f"new {element}[{count}]{spelling[len(element)+2:]}")
                if full.kind=="bits": self.arrays[value.text] = full.data
                self.clobber()
                self.regs["g0"] = value
            elif target == self.helpers["objectNew"] and st.op=="bl":
                klass = self.read("x0")
                if klass.kind != "class" or not isinstance(klass.data,(int,ClosedReference)) or not self.layout.is_ref(klass.data):
                    raise Gap("unproven allocation type")
                self.clobber()
                self.regs["g0"] = Operand("allocation",data=(klass.data,st.pc))
            else:
                if self.low <= target < self.end and not (st.op=="bl" and target==self.low and self.targets.get(target)==self.method and self.spec is None):
                    if self.split_paths and st.op=="b" and target>st.pc:
                        st.pc=target
                        return OP_CONTINUE
                    raise Gap("unresolved internal branch")
                call(self,target)
                if st.op=="b":
                    self.ret()
                    return Return(True)
        elif st.op == "ret" and not s:
            self.ret()
            return Return(True)
        else:
            raise Gap(f"unsupported Player instruction {st.op} {s}")
