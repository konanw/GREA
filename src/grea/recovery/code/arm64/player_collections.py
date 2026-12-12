"""Typed counted List<T> iteration emitted by IL2CPP with an inlined Count getter."""

import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

from .components import cs_name, exact_body, immediate, qualified
from .layout import ClosedReference, Gap, OutStruct, RefClass, ValueVector, VECTOR_TYPES, WIDTH
from .lowering import reg_key
from .player_calls import Operand, as_value, hfa, integer_register_field, native_width, number


def float_pair(layout,kind):
    from .player_aggregates import out_vector_members
    return isinstance(kind,int) and layout.bits[kind]&3==1 and len(out_vector_members(layout,kind))==2


def list_storage(registration, closed):
    layout=registration.layout
    if (len(closed.arguments)!=1 or layout.names[closed.definition]!=("System.Collections.Generic","List`1")
            or layout.assembly[closed.definition]!="mscorlib"): return {}
    element_type,=closed.arguments
    reference=layout.is_ref(element_type)
    paired=float_pair(layout,element_type)
    byte_element = element_type == "byte"
    wide=element_type in ("long","ulong")
    enum=isinstance(element_type,int) and layout.bits[element_type]&2 and layout.scalar(element_type) in ("int","uint")
    if not reference and element_type not in ("byte","int","uint","float") and not wide and not paired and not enum: return {}
    owner=layout.types[closed.definition]
    fields={f["name"]:f for f in layout.fields[owner["fieldStart"]:owner["fieldStart"]+owner["fieldCount"]]}
    if not {"_size","_version","_items"}<=fields.keys(): return {}
    for name in ("_size","_version"):
        i=fields[name]["typeIndex"]
        if layout.kind(i)!="int" or layout.descriptor(i)[1]&0x17!=1: return {}
    i=fields["_items"]["typeIndex"]
    descriptor=layout.elf.pointer(layout.type_ptrs+8*i)
    element=registration.type_pointers.get(layout.elf.pointer(descriptor))
    if (layout.descriptor(i)[1]&0xff0017!=0x1d0001 or element is None or
            registration.generic_type(element,closed)!=element_type): return {}
    methods=layout.methods[owner["methodStart"]:owner["methodStart"]+owner["methodCount"]]
    add=next((m for m in methods if m["name"]=="Add" and m["flags"]&0x17==6 and
              [k for k,_ in layout.parameters(m,lambda i:registration.generic_type(i,closed))]==[element_type]),None)
    if not add: return {}
    stride = 3 if reference or paired or wide else 0 if byte_element else 2
    address_add = ("add", "x8, x8, x9" + (f", lsl #{stride}" if stride else ""))
    if paired:
        element_store = ("stp", "s0, s1, [x8, #0x20]")
    elif element_type == "float":
        element_store = ("str", "s0, [x8, #0x20]")
    elif byte_element:
        element_store = ("strb", "w1, [x8, #0x20]")
    else:
        register = "x1" if reference or wide else "w1"
        element_store = ("str", f"{register}, [x8, #0x20]")
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    for address in registration.implementations(add["index"]):
        for _,(mid,c,args) in registration.bodies[address]:
            if args>=0 or mid!=add["index"]: continue
            try: actual=registration.instance_arguments(c)
            except Gap: continue
            if actual==registration.canonical_arguments(closed.arguments): break
        else: continue
        ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,address),address)]
        # The increment precedes the capacity check. Count is read for the subscript and incremented
        # only on the fast edge. The slow edge uses the declaring class's AddWithResize context.
        if ops[1:14]!=[("ldr","w9, [x0, #0x1c]"),("ldr","x8, [x0, #0x10]"),("add","w9, w9, #1"),
                        ("str","w9, [x0, #0x1c]"),("cbz",f"x8, #{address+88:#x}"),("ldrsw","x9, [x0, #0x18]"),
                        ("ldr","w10, [x8, #0x18]"),("cmp","w9, w10"),("b.hs",f"#{address+64:#x}"),
                        ("add","w10, w9, #1"),address_add,("str","w10, [x0, #0x18]"),element_store]: continue
        items=ValueVector(element_type) if paired or enum else "object[]" if reference else element_type+"[]"
        return {0x10:("_items",items,8),0x18:("_size","int",4),0x1c:("_version","int",4)}
    return {}


def storage_access(flow,receiver,offset,size):
    slot=flow.registration.list_storage(receiver.kind).get(offset)
    if not slot or slot[2]!=size: raise Gap("unproven inlined collection field")
    name,kind,_=slot
    binding="global::System.Reflection.BindingFlags."
    flags=binding+"NonPublic | "+binding+"Instance | "+binding+"DeclaredOnly"
    field=f'typeof({qualified(flow.layout,receiver.kind)}).GetField("{name}", {flags})'
    return kind,field


def resize_call(flow,entry):
    template,mid,args,method_args=entry
    receiver=flow.read("x0")
    m=flow.layout.methods[mid]
    if (not isinstance(receiver.kind,ClosedReference) or not flow.registration.list_storage(receiver.kind)
            or receiver.kind.definition!=m["declaringType"] or args!=receiver.kind.arguments or method_args
            or m["name"]!="AddWithResize" or m["flags"]&0x17!=1 or flow.layout.kind(m["returnTypeIndex"])!="void"
            or [k for k,_ in flow.layout.parameters(m,lambda i:flow.registration.generic_type(i,receiver.kind))]!=list(args)):
        raise Gap("unproven collection resize dispatch")
    elem,=args
    paired=float_pair(flow.layout,elem)
    if flow.read("x1" if paired or elem == "float" else "x2")!=Operand("contextMethod",data=entry):
        raise Gap("unproven collection resize MethodInfo")
    if paired:
        value = hfa(flow, elem, 0)[0]
    else:
        source = "s0" if elem == "float" else "w1" if native_width(flow.layout, elem) == 32 else "x1"
        value = as_value(flow.layout, flow.read(source), elem)
    element_name=qualified(flow.layout,elem)
    t=qualified(flow.layout,receiver.kind)
    flags="global::System.Reflection.BindingFlags"
    delegate=f"global::System.Action<{element_name}>"
    # A closed delegate preserves the original exception type on the resize path.
    method=f'typeof({t}).GetMethod("AddWithResize", {flags}.Instance | {flags}.NonPublic | {flags}.DeclaredOnly, null, new[] {{ typeof({element_name}) }}, null)'
    flow.lines.append(f"(({delegate}){method}.CreateDelegate(typeof({delegate}), {receiver.text}))({value});")
    flow.calls.append(dict(pc=flow.pc,method=mid,contextMethodSpec=template))
    flow.clobber()


def framework_member(flow, target, method, owner, spec):
    """Bind scalar/reference collection members after resolving the exact closed registration."""
    from .player_specializations import register_scalar

    layout=flow.layout
    assembly,(namespace,kind)=layout.assembly[owner.definition],layout.names[owner.definition]
    name=method["name"]
    if (namespace!="System.Collections.Generic" or method["flags"]&0x17!=6 or
            (assembly,kind) not in (("System.Core","HashSet`1"),("mscorlib","List`1"),
                                    ("mscorlib","Dictionary`2"),("mscorlib","Queue`1"))):
        return False
    elem=owner.arguments[0]
    expected={"Clear":((),"void")}
    if kind == "Queue`1":
        expected.update(get_Count=((), "int"), Dequeue=((), elem))
    if kind in ("List`1","HashSet`1"):
        expected.update(Add=((elem,),"bool" if kind=="HashSet`1" else "void"),Contains=((elem,),"bool"),Remove=((elem,),"bool"))
    if kind=="List`1":
        expected.update(get_Item=(("int",),elem),set_Item=(("int",elem),"void"),RemoveAt=(("int",),"void"),
                        set_Capacity=(("int",),"void"),get_Count=((),"int"),IndexOf=((elem,),"int"))
    if kind=="List`1" and name=="Sort" and method["parameterCount"]==1:
        comparison,_=next(layout.parameters(method,lambda i:flow.registration.generic_type(i,owner)))
        if (isinstance(comparison,ClosedReference) and layout.names[comparison.definition]==("System","Comparison`1")
                and layout.assembly[comparison.definition]=="mscorlib" and comparison.arguments==(elem,)):
            expected[name]=((comparison,),"void")
    if kind=="List`1" and name=="ToArray" and not method["parameterCount"]:
        vector=flow.registration.generic_type(method["returnTypeIndex"],owner)
        if (isinstance(vector, ValueVector) and vector.element == elem
                or vector in VECTOR_TYPES and vector[:-2] == elem):
            expected[name] = ((), vector)
    if kind=="Dictionary`2":
        key,value=owner.arguments
        if name=="get_Values" and not method["parameterCount"]:
            from .layout import dictionary_values_member
            view=flow.registration.generic_type(method["returnTypeIndex"],owner)
            if (isinstance(view,ClosedReference) and dictionary_values_member(layout,view.definition)
                    and layout.is_ref(view) and view.arguments==owner.arguments):
                expected[name]=((),view)
        if (name=="TryGetValue" and method["parameterCount"]==2 and layout.kind(method["returnTypeIndex"])=="bool"
                and (layout.is_ref(key) or key in ("byte","sbyte","short","ushort","int","uint","long","ulong")
                     or isinstance(key,int) and layout.bits[key]&2 and layout.scalar(key) in ("int","uint"))
                and not any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
            from .player_aggregates import out_record_size
            from .player_calls import out_local, reference_argument
            scalar = register_scalar(layout, value)
            scalar_value = layout.is_ref(value) or scalar in WIDTH or integer_register_field(layout, value)
            record_size=0 if scalar_value else out_record_size(layout,value)
            if not (record_size or scalar_value):
                return False
            first,_=flow.registration.generic_parameters(owner.definition)
            parameters=[layout.descriptor(i) for i,_ in layout.parameters(method,lambda i:i)]
            if parameters!=[(first,0x130000),(first+1,0x20130002)]: raise Gap("unproven dictionary TryGetValue signature")
            receiver=as_value(layout,flow.read("x0"),owner)
            lookup=as_value(layout,flow.read("x1" if native_width(layout,key)==64 else "w1"),key)
            address=flow.read("x2")
            if record_size:
                out=reference_argument(flow,address,OutStruct(value,record_size))
            elif address.kind=="stack":
                variable,out=out_local(flow,value)
                width=native_width(layout,value)
                flow.frame.store(address.data, WIDTH.get(scalar, width // 8), Operand(value, variable, width=width))
            elif address.kind=="managedAddress" and address.data==value:
                out="out "+address.text
            elif address.kind=="fieldAddress" and layout.is_ref(value):
                out=reference_argument(flow,address,RefClass(value,"out"))
            else: raise Gap("unproven dictionary out storage")
            result=flow.local("bool",f"{receiver}.TryGetValue({lookup}, {out})")
            if record_size and address.kind=="managedAddress":
                flow.guards.add(("outWritten",address.text))
            binding=dict(contextMethodSpec=spec) if target is None else dict(methodSpec=spec,target=target)
            flow.calls.append(dict(pc=flow.pc,method=method["index"],**binding))
            flow.clobber()
            flow.regs["g0"]=result
            return True
        expected.update(Add=(owner.arguments,"void"),get_Item=((key,),value),ContainsKey=((key,),"bool"),Remove=((key,),"bool"),get_Count=((),"int"))
    if kind=="List`1" and name=="RemoveAll" and method["parameterCount"]==1:
        predicate,_=next(layout.parameters(method,lambda i:flow.registration.generic_type(i,owner)))
        if (isinstance(predicate,ClosedReference) and layout.assembly[predicate.definition]=="mscorlib"
                and layout.names[predicate.definition]==("System","Predicate`1") and predicate.arguments==(elem,)):
            expected[name]=((predicate,),"int")
    if kind=="List`1" and name=="AddRange" and method["parameterCount"]==1:
        items,_=next(layout.parameters(method,lambda i:flow.registration.generic_type(i,owner)))
        if (isinstance(items,ClosedReference) and layout.assembly[items.definition]=="mscorlib" and items.arguments==(elem,)
                and layout.names[items.definition]==("System.Collections.Generic","IEnumerable`1")):
            expected[name]=((items,),"void")
    if name not in expected: return False
    kinds=tuple(k for k,_ in layout.parameters(method,lambda i:flow.registration.generic_type(i,owner)))
    ret=flow.registration.generic_type(method["returnTypeIndex"],owner)
    indirect = name=="get_Item" and isinstance(ret,int) and layout.bits[ret]&3==1 and not integer_register_field(layout,ret)
    pair_argument=name in ("Add","set_Item") and kind=="List`1" and float_pair(layout,elem)
    float_element = kind == "List`1" and elem == "float"
    scalars = ("byte", "sbyte", "short", "ushort", "int", "uint", "long", "ulong", "bool")
    if float_element:
        scalars += ("float",)
    if ((kinds,ret)!=expected[name] or any(not layout.is_ref(k) and register_scalar(layout,k) not in scalars and not integer_register_field(layout,k) and not (pair_argument and k==elem)
                                              for k in kinds+(() if ret=="void" or indirect else (ret,)))
            or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        raise Gap("unproven closed collection signature or exception exit")
    receiver=as_value(layout,flow.read("x0"),owner)
    if pair_argument:
        args=[as_value(layout,flow.read("w1"),"int")] if name=="set_Item" else []
        args.append(hfa(flow,elem,0)[0])
    elif name=="AddRange" and flow.read("x1").kind==owner:
        args=[as_value(layout,flow.read("x1"),owner)]
    elif "float" in kinds:
        args = []
        for index, parameter in enumerate(kinds, 1):
            source = "s0" if parameter == "float" else f"w{index}"
            args.append(as_value(layout, flow.read(source), parameter))
    else:
        args=[as_value(layout,flow.read(("w" if native_width(layout,k)==32 else "x")+str(i+1)),k) for i,k in enumerate(kinds)]
    expr=f"{receiver}[{args[0]}]" if name=="get_Item" else f"{receiver}.{name}({', '.join(args)})"
    if name=="set_Item": expr=f"{receiver}[{args[0]}] = {args[1]}"
    if name=="set_Capacity": expr=f"{receiver}.Capacity = {args[0]}"
    if name=="get_Count": expr=f"{receiver}.Count"
    if name=="get_Values": expr=f"{receiver}.Values"
    result=None
    if indirect:
        from .player_aggregates import indirect_record_result
        indirect_record_result(flow,ret,expr)
    elif ret=="void": flow.lines.append(expr+";")
    else: result=flow.local(ret,expr)
    binding=dict(contextMethodSpec=spec) if target is None else dict(methodSpec=spec,target=target)
    flow.calls.append(dict(pc=flow.pc,method=method["index"],**binding))
    flow.clobber()
    if result: flow.regs[reg_key("s0") if ret == "float" else "g0"]=result
    return True


def inline_record_add(flow,pc):
    """Lift both the in-capacity and resize arms of an inlined List<T>.Add for a 24-byte record."""
    receiver=flow.regs.get("g0")
    slot=flow.regs.get("g9")
    if not receiver or not isinstance(receiver.kind,ClosedReference) or not slot or slot.kind!="slot" or slot.data[1]!=6: return
    layout,reg=flow.layout,flow.registration
    owner=receiver.kind
    if (len(owner.arguments)!=1 or layout.names[owner.definition]!=("System.Collections.Generic","List`1")
            or layout.assembly[owner.definition]!="mscorlib"): return
    item,=owner.arguments
    if not isinstance(item,int) or layout.bits[item]&3!=1 or item not in flow.owners or slot.data[0] not in flow.guards: return
    spec=slot.data[2]
    target=reg.generic_addresses.get(spec)
    if not target or reg.method_class(spec)!=owner: return
    method,_,_=reg.generic_call(spec,target)
    if (method["name"]!="Add" or method["declaringType"]!=owner.definition or method["flags"]&0x17!=6
            or layout.kind(method["returnTypeIndex"])!="void" or [k for k,_ in layout.parameters(method,lambda i:reg.generic_type(i,owner))]!=[item]): return
    ops=[flow.ins.get(pc+4*i) for i in range(28)]
    if any(op is None for op in ops): return
    append,join=pc+72,pc+112
    if any(lo<join and pc<hi for lo,hi,_,_ in flow.eh): return
    if (ops[:5]!=[("ldr","w10, [x0, #0x1c]"),("ldr","x8, [x0, #0x10]"),("ldr","x9, [x9]"),("add","w10, w10, #1"),("str","w10, [x0, #0x1c]")]
            or ops[5][0]!="cbz" or not ops[5][1].startswith("x8, #") or flow.ins.get(immediate(ops[5][1].split(", ")[1]))!=("bl",f"#{flow.helpers['nullException']:#x}")
            or ops[6:14]!=[("ldrsw","x10, [x0, #0x18]"),("ldr","w11, [x8, #0x18]"),("cmp","w10, w11"),("b.hs",f"#{append:#x}"),
                            ("mov","w11, #0x18"),("add","w9, w10, #1"),("madd","x8, x10, x11, x8"),("str","w9, [x0, #0x18]")]
            or ops[17]!=("b",f"#{join:#x}") or ops[18:23]!=[("ldr","x8, [x9, #0x20]"),("add","x1, sp, #8"),("ldr","x8, [x8, #0xc0]"),
                            ("ldr","x9, [x8, #0x58]"),("ldr","x9, [x9, #8]")]
            or ops[26:]!=[("ldr","x2, [x8, #0x58]"),("blr","x9")]): return
    # None of the scratch registers escape the two arms into the void epilogue.
    end=join
    while end in flow.ins and flow.ins[end][0] in ("ldp","ldr","add") and "sp" in flow.ins[end][1]: end+=4
    if flow.return_kind!="void" or flow.ins.get(end)!=("ret",""): return
    tag,context=reg.context_operand(owner,11)
    if tag!="contextMethod": return
    _,resize_id,types,method_types=context
    resize=layout.methods[resize_id]
    if (types!=owner.arguments or method_types or resize["name"]!="AddWithResize" or resize["declaringType"]!=owner.definition or resize["flags"]&0x17!=1 or
            layout.kind(resize["returnTypeIndex"])!="void" or [k for k,_ in layout.parameters(resize,lambda i:reg.generic_type(i,owner))]!=[item]): return
    fields=layout.field_map(item)
    size=layout.elf.pointer(layout.size_ptrs+8*item)
    offsets=(0,8,12,16,20)
    if (set(fields)!=set(offsets) or not size or struct.unpack_from("<I",layout.elf.data,layout.elf.offset(size,4))[0]!=40
            or any(not fields[o] or layout.descriptor(layout.fields[fields[o].index]["typeIndex"])[1]&7!=6 for o in offsets)
            or not (layout.is_ref(fields[0].kind) or fields[0].kind in ("long","ulong")) or any(fields[o].kind not in ("int","uint") for o in offsets[1:])): return
    registers=[]
    for i,(op,fast_addr,slow_addr) in enumerate((("str","#0x20","#8"),("stp","#0x28","#0x10"),("stp","#0x30","#0x18"))):
        tail=", [x8, "+fast_addr+"]"
        if ops[14+i][0]!=op or not ops[14+i][1].endswith(tail): return
        values=ops[14+i][1].removesuffix(tail)
        pattern=r"x(?:19|2[0-8])" if i==0 else r"w(?:19|2[0-8]), w(?:19|2[0-8])"
        if not re.fullmatch(pattern,values) or ops[23+i]!=(op,values+", [sp, "+slow_addr+"]"): return
        registers.extend(values.split(", "))
    values=[as_value(layout,flow.read(r),fields[o].kind) for o,r in zip(offsets,registers)]
    flow.counter+=1
    name="nativeRecord"+str(flow.counter)
    flow.lines.append(f"{qualified(layout,item)} {name} = default;")
    for o,value in zip(offsets,values):
        field=fields[o]
        flow.fields.add(field.index)
        flow.lines.append(f"{name}.{cs_name(layout.fields[field.index]['name'])} = {value};")
    flow.lines.append(f"{receiver.text}.Add({name});")
    flow.calls.append(dict(pc=pc,method=method["index"],methodSpec=spec,target=target,resizeMethod=resize_id,inlined=True))
    flow.clobber()
    return join


def method_context_call(flow,entry):
    """Dispatch an inflated BCL MethodInfo reached through the caller's registered RGCTX."""
    template,mid,arguments,types=entry
    layout=flow.layout
    m=layout.methods[mid]
    tid=m["declaringType"]
    ns,name=layout.names[tid]
    position=m["parameterCount"]+int(not m["flags"]&16)
    if (m["flags"]&7!=6 or
            flow.read("x"+str(position))!=Operand("frameworkInfo",data=entry) or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        raise Gap("unproven framework method context")
    result=None
    if arguments and not types and not m["flags"]&16:
        owner=ClosedReference(tid,arguments)
        if m["name"]==".ctor" and not m["parameterCount"] and mid in flow.allowed:
            from .player_constructors import collection_call
            if collection_call(flow,None,m,owner,template): return
        if m["name"]==".ctor" and flow.registration.delegate_invoke(owner) is not None:
            from .player_constructors import delegate_call
            reg=flow.registration
            canonical=reg.canonical_arguments(arguments)
            options=[]
            for address in reg.implementations(mid):
                for spec,(method,cls,inst) in reg.bodies[address]:
                    if method!=mid or inst>=0: continue
                    try: actual=reg.instance_arguments(cls)
                    except Gap: continue
                    if actual==canonical: options.append((address,spec))
            if len({address for address,_ in options})!=1: raise Gap("ambiguous inflated delegate constructor body")
            address,spec=min(options)
            if delegate_call(flow,m,address,owner,spec,entry): return
        if flow.registration.delegate_invoke(owner)==mid:
            from .player_specializations import register_scalar
            params=tuple(k for k,_ in layout.parameters(m,lambda i:flow.registration.generic_type(i,owner)))
            ret=flow.registration.generic_type(m["returnTypeIndex"],owner)
            integers=("byte","sbyte","short","ushort","int","uint","long","ulong","bool")
            if (len(params)>6 or not all(layout.is_ref(k) or register_scalar(layout,k) in integers for k in params) or
                    not (layout.is_ref(ret) or ret=="void" or register_scalar(layout,ret) in integers)):
                raise Gap("unsupported registered generic delegate invocation")
            receiver=as_value(layout,flow.read("x0"),owner)
            arguments=", ".join(as_value(layout,flow.read(("w" if native_width(layout,k)==32 else "x")+str(i)),k)
                                 for i,k in enumerate(params,1))
            invocation=f"{receiver}({arguments})"
            if ret=="void": flow.lines.append(invocation+";")
            else: result=flow.local(ret,invocation)
            flow.calls.append(dict(pc=flow.pc,method=mid,contextMethodSpec=template,delegateInvoke=mid))
            flow.clobber()
            if ret!="void": flow.regs["g0"]=result
            return
    if layout.assembly[tid]=="mscorlib" and ns=="System.Collections.Generic" and arguments and not types:
        owner=ClosedReference(tid,arguments)
        from .player_constructors import collection_call
        if collection_call(flow,None,m,owner,template) or framework_member(flow,None,m,owner,template): return
    if layout.assembly[tid]=="UnityEngine.CoreModule":
        from .player_calls import result_type
        member=m["name"]
        if ((ns,name)!=("UnityEngine","GameObject") or member not in ("GetComponent","AddComponent") or m["flags"]&16
                or m["parameterCount"] or arguments or len(types)!=1 or not isinstance(types[0],int)
                or result_type(layout,m,types)!=types[0] or not layout.is_ref(types[0])):
            raise Gap("unproven Unity generic component lookup")
        component=types[0]
        if member=="AddComponent" and (not flow.registration.unity_component(component) or
                not layout.assembly[component].startswith("UnityEngine.") and not flow.construction_selected(component,True)):
            raise Gap("unproven Unity generic component construction or lifecycle")
        flow.include_reference(component)
        obj=as_value(layout,flow.read("x0"),tid)
        result=flow.local(component,f"{obj}.{member}<{qualified(layout,component)}>()")
    elif layout.assembly[tid]=="UnityEngine.AndroidJNIModule":
        from .player_calls import result_type
        kinds=tuple(k for k,_ in layout.parameters(m,flow.registration.kind))
        if ((ns,name,m["name"])!=("UnityEngine","AndroidJavaObject","Call") or m["flags"]&0x17!=6 or
                kinds!=("string","object[]") or arguments or types!=("bool",) or result_type(layout,m,types,flow.registration)!="bool"):
            raise Gap("unproven Android Java generic call signature")
        obj=as_value(layout,flow.read("x0"),tid)
        member=as_value(layout,flow.read("x1"),"string")
        args=as_value(layout,flow.read("x2"),"object[]")
        result=flow.local("bool",f"{obj}.Call<bool>({member}, {args})")
    elif layout.assembly[tid]!="mscorlib":
        raise Gap("untranslated framework method context")
    elif (ns,name,m["name"])==("System","Activator","CreateInstance") and m["flags"]&16 and not m["parameterCount"] and len(types)==1:
        from .player_calls import result_type
        if result_type(layout,m,types)!=types[0] or not isinstance(types[0],int) or not flow.construction_selected(types[0],False):
            raise Gap("unselected inflated constructor")
        result=flow.local(types[0],f"global::System.Activator.CreateInstance<{qualified(layout,types[0])}>()")
        if flow.registration.parent(types[0])=="object" and not layout.types[types[0]]["flags"] & 0x1020:
            result=Operand(result.kind,result.text,data=("exactType",types[0]),width=result.width)
    elif (ns,name)==("System.Collections.Generic","List`1") and not m["flags"]&16 and len(arguments)==1 and not types:
        owner=ClosedReference(tid,arguments)
        parameters=tuple(k for k,_ in layout.parameters(m,lambda i:flow.registration.generic_type(i,owner)))
        if (m["name"]=="Add" and parameters==arguments and layout.is_ref(arguments[0]) and
              layout.kind(m["returnTypeIndex"])=="void"):
            obj=as_value(layout,flow.read("x0"),owner)
            arg=as_value(layout,flow.read("x1"),arguments[0])
            flow.lines.append(f"{obj}.Add({arg});")
        else: raise Gap("unsupported inflated list call")
    else: raise Gap("untranslated framework method context")
    flow.calls.append(dict(pc=flow.pc,method=mid,contextMethodSpec=template))
    flow.clobber()
    if result: flow.regs["g0"]=result


def inlined_list_clear(flow, pc, operands, live, labels):
    """Recognize the registered value-list Clear body with a dead scratch register."""
    load = re.fullmatch(r"(w\d+), \[(x\d+), #0x1c\]", operands)
    if not load or pc + 12 not in live:
        return False
    scratch, receiver = load.groups()
    scratch_key = reg_key(scratch)
    if (scratch_key == reg_key(receiver) or scratch_key in live[pc + 12]
            or {pc + 4, pc + 8} & labels or any(lo < pc + 12 and pc < hi for lo, hi, _, _ in flow.eh)
            or flow.ins.get(pc + 4) != ("add", f"{scratch}, {scratch}, #1")
            or flow.ins.get(pc + 8) != ("stp", f"wzr, {scratch}, [{receiver}, #0x18]")):
        return False
    value = flow.regs.get(reg_key(receiver))
    if value is None or not value.text or not isinstance(value.kind, ClosedReference):
        return False
    owner, reg, layout = value.kind, flow.registration, flow.layout
    if (layout.assembly[owner.definition] != "mscorlib"
            or layout.names[owner.definition] != ("System.Collections.Generic", "List`1")
            or len(owner.arguments) != 1 or layout.is_ref(owner.arguments[0])):
        return False
    row = layout.types[owner.definition]
    start = row["methodStart"]
    methods = [method for method in layout.methods[start:start + row["methodCount"]]
               if method["name"] == "Clear" and method["flags"] & 0x17 == 6
               and method["genericContainerIndex"] < 0 and not method["parameterCount"]
               and layout.kind(method["returnTypeIndex"]) == "void"]
    if len(methods) != 1:
        return False
    method = methods[0]["index"]
    canonical = reg.canonical_arguments(owner.arguments)
    matches = set()
    for address in reg.implementations(method):
        for spec, (definition, _, arguments) in reg.bodies.get(address, ()):
            if definition != method or arguments >= 0:
                continue
            try:
                _, owner_arguments, method_arguments = reg.generic_call(spec, address)
            except Gap:
                continue
            if owner_arguments == canonical and not method_arguments:
                matches.add((spec, address))
    if len(matches) != 1:
        return False
    spec, address = matches.pop()
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    ops = [(op, args) for _, _, op, args in decoder.disasm_lite(exact_body(layout, address), address)]
    if ops != [("ldr", "w8, [x0, #0x1c]"), ("add", "w8, w8, #1"),
               ("stp", "wzr, w8, [x0, #0x18]"), ("ret", "")]:
        return False
    flow.lines.append(f"{value.text}.Clear();")
    flow.calls.append(dict(pc=pc, method=method, methodSpec=spec, target=address, inlined=True))
    flow.regs.pop(scratch_key, None)
    return True


def count_getter(flow, closed, offset):
    registration, layout = flow.registration, flow.layout
    for slot in flow.guards:
        if not isinstance(slot,int):
            continue
        encoded = layout.elf.u64(slot)
        if encoded>>29!=6:
            continue
        spec = (encoded & 0x1fffffff)>>1
        mid,_,_ = registration.specification(spec)
        m = layout.methods[mid]
        if (m["declaringType"]!=closed.definition or m["name"]!="get_Count" or m["parameterCount"]
                or registration.method_class(spec)!=closed or layout.kind(m["returnTypeIndex"])!="int"):
            continue
        for address in registration.implementations(mid):
            try:
                registration.generic_call(spec,address)
            except Gap:
                continue
            decoder = Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
            ops = [(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,address),address)]
            if ops==[("ldr",f"w0, [x0, #{offset:#x}]"),("ret","")]:
                return mid,spec,address
    raise Gap("inlined List.Count differs from its registered getter")


def hashset_count(flow, closed, offset):
    layout, registration = flow.layout, flow.registration
    owner = layout.types[closed.definition]
    methods = layout.methods[owner["methodStart"]:owner["methodStart"] + owner["methodCount"]]
    getters = [method for method in methods
               if method["name"] == "get_Count" and method["flags"] & 0x17 == 6
               and not method["parameterCount"] and layout.kind(method["returnTypeIndex"]) == "int"]
    if len(getters) != 1:
        raise Gap("unproven HashSet.Count signature")
    method = getters[0]
    canonical = registration.canonical_arguments(closed.arguments)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    matches = []
    for address in registration.implementations(method["index"]):
        for spec, (definition, _, arguments) in registration.bodies.get(address, ()):
            if definition != method["index"] or arguments >= 0:
                continue
            _, owner_arguments, method_arguments = registration.generic_call(spec, address)
            if owner_arguments == canonical and not method_arguments:
                matches.append((spec, address))
    if len(matches) != 1:
        raise Gap("ambiguous native HashSet.Count registration")
    spec, address = matches[0]
    ops = [(op, operands) for _, _, op, operands in decoder.disasm_lite(exact_body(layout, address), address)]
    if ops != [("ldr", f"w0, [x0, #{offset:#x}]"), ("ret", "")]:
        raise Gap("inlined HashSet.Count differs from its registered getter")
    return method["index"], spec, address


def counted_loop(flow):
    pc, layout = flow.pc, flow.layout
    collection = flow.regs.get("g0")
    if not collection or not isinstance(collection.kind,ClosedReference):
        return
    closed = collection.kind
    if layout.assembly[closed.definition]!="mscorlib" or layout.names[closed.definition]!=("System.Collections.Generic","List`1"):
        return
    ops = [flow.ins.get(pc+i*4,("","")) for i in range(19)]
    if [op for op,_ in ops]!="ldr cmp b.ge ldr mov bl cbz ldr cbz mov bl ldr add cbnz bl ldp ldp ret".split()+[""]:
        return
    s=[args for _,args in ops]
    null,exit_pc=pc+56,pc+60
    first=re.fullmatch(r"w8, \[x0, #(0x[\da-f]+)\]",s[0])
    item_field=re.fullmatch(r"x0, \[x0, #(0x[\da-f]+)\]",s[7])
    reload=re.fullmatch(r"x0, \[(x\d+), #(0x[\da-f]+)\]",s[11])
    if (not first or not item_field or not reload or s[1]!="w20, w8" or immediate(s[2])!=exit_pc
            or s[3]!="x2, [x21]" or s[4]!="w1, w20" or s[6]!=f"x0, #{null:#x}" or s[8]!=s[6]
            or s[9]!="x1, xzr" or s[12]!="w20, w20, #1" or s[13]!=f"x0, #{pc:#x}"
            or immediate(s[14])!=flow.helpers["nullException"] or flow.read("w20")!=number(0,32)
            or flow.ins.get(pc-20)!=("ldr",s[11]) or any(lo<=pc+40 and pc<hi for lo,hi,_,_ in flow.eh)):
        return
    count,cspec,ctarget=count_getter(flow,closed,int(first[1],0))
    slot=flow.loaded(flow.read("x21"),0,"x2",8)
    if slot.kind!="spec":
        raise Gap("unproven list indexer context")
    itarget=immediate(s[5])
    item,arguments,params=flow.registration.generic_call(slot.data,itarget)
    element=closed.arguments[0]
    if (item["name"]!="get_Item" or item["declaringType"]!=closed.definition or arguments!=closed.arguments
            or params or [k for k,_ in layout.parameters(item)]!=["int"] or not isinstance(element,int)
            or flow.registration.generic_type(item["returnTypeIndex"],closed)!=element):
        raise Gap("incompatible List indexer")
    target=immediate(s[10])
    callee=flow.targets.get(target)
    field,source=flow.get_field(flow.read(reload[1]),int(reload[2],0))
    member,access=flow.get_field(Operand(element,"entry"),int(item_field[1],0))
    if (field.kind!=closed or not callee or member.kind!=callee["declaringType"] or callee["flags"] & (16|64)
            or callee["parameterCount"] or layout.kind(callee["returnTypeIndex"])!="void"):
        raise Gap("unproven list iteration target")
    flow.fields.update((field.index,member.index))
    flow.calls.extend((dict(pc=pc,method=count,methodSpec=cspec,target=ctarget,inlined=True),
                       dict(pc=pc+20,method=item["index"],methodSpec=slot.data,target=itarget)))
    flow.lines.extend([f"for (int index = 0; index < {collection.text}.Count; index++)","{",
                       f"    {qualified(layout,element)} entry = {collection.text}[index];",
                       f"    {qualified(layout,member.kind)} receiver = {access};"])
    if callee["index"] in flow.allowed:
        flow.lines.extend(["    receiver."+cs_name(callee["name"])+"();",f"    {collection.text} = {source};"])
        flow.calls.append(dict(pc=pc+40,method=callee["index"],target=target))
    else:
        flow.lines.append("    if (object.ReferenceEquals(receiver, null)) throw new global::System.NullReferenceException();")
        flow.pc=pc+40
        flow.stop(f"managed callee MethodDef {callee['index']} at {target:#x} outside component selection")
        flow.lines[-1]="    "+flow.lines[-1]
    flow.lines.append("}")
    flow.clobber()
    return exit_pc
