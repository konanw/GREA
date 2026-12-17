"""Bind a Player method specialization to a registered body and its incoming MethodInfo."""

import json

from .components import cs_name, exact_body, framework_type, qualified, storage_name
from .layout import ByReference, ClosedReference, OutStruct, RefClass, ReferenceVector, ValueVector, Gap, WIDTH
from .player_calls import Operand, as_value, method_type, reference_argument, result_type
from grea.recovery.io import sha


def projected_signature_kind(registration, index, active=(), *, context=None):
    """Resolve a closed signature without assuming a Player implementation or a generic value ABI."""
    layout = registration.layout
    if index in active or len(active) == 16:
        raise Gap("recursive or excessively nested registered signature")
    datum, bits = layout.descriptor(index)
    code, modifiers = bits >> 16 & 255, bits & 0x7F000000
    if context is not None:
        if modifiers:
            raise Gap("modified generic value field")
        if code == 0x13:
            first, names = registration.generic_parameters(context.definition)
            if not first <= datum < first + len(names) or len(names) != len(context.arguments):
                raise Gap("unbound generic value field")
            return context.arguments[datum - first]
    if modifiers:
        if modifiers == 0x20000000 and bits & 3 != 3:
            from .layout import PRIMITIVE

            element = PRIMITIVE.get(code)
            direction = ("ref", "in", "out")[bits & 3]
            if element in WIDTH:
                return ByReference(element, direction)
            if (code == 0x12 and datum < len(layout.types) and layout.is_ref(datum)
                    and layout.types[datum]["genericContainerIndex"] < 0):
                return ByReference(datum, direction)
            if code in (0x14, 0x15, 0x1d):
                element = _registered_shape(registration, index, active, code)
                if layout.is_ref(element):
                    return ByReference(element, direction)
            if (code == 0x11 and datum < len(layout.types) and layout.bits[datum] & 1
                    and layout.types[datum]["genericContainerIndex"] < 0):
                if layout.bits[datum] & 2 and layout.scalar(datum) not in (
                        "byte", "sbyte", "short", "ushort", "int", "uint", "long", "ulong"):
                    raise Gap("unproven byref enum storage")
                return ByReference(datum, direction)
        raise Gap("byref, pinned or modified type")
    if code == 0x0f and not active and context is None:
        from .registered_pointers import registered_pointer

        return registered_pointer(registration, index)
    if code not in (0x14, 0x15, 0x1d):
        return layout.kind(index)
    return _registered_shape(registration, index, active, code, context)


def _registered_shape(registration, index, active, code, context=None):
    layout, elf = registration.layout, registration.elf
    from .closed_values import byref_like

    active = (*active, index)
    try:
        descriptor = elf.pointer(layout.type_ptrs + 8 * index)
        shape = elf.pointer(descriptor)
        if code in (0x14, 0x1d):
            rank = 1
            element = shape
            if code == 0x14:
                start = elf.offset(shape, 32)
                rank, sizes, bounds = elf.data[start + 8:start + 11]
                if not 2 <= rank <= 32 or sizes or bounds or elf.pointer(shape + 16) or elf.pointer(shape + 24):
                    raise Gap("unsupported registered array shape")
                element = elf.pointer(shape)
            kind = projected_signature_kind(registration, registration.type_pointers[element], active, context=context)
            if kind == "void" or isinstance(kind, ByReference) or byref_like(layout, kind):
                raise Gap("invalid registered array element")
            return ReferenceVector(kind, rank)
        definition = registration.type_pointers[elf.pointer(shape)]
        tid, flags = layout.descriptor(definition)
        if (tid >= len(layout.types) or flags & 0x7F000000 or flags >> 16 & 255 != (0x11 if layout.bits[tid] & 1 else 0x12)
                or layout.bits[tid] & 2 or elf.pointer(shape + 16)):
            raise Gap("unproven closed generic class")
        n, argv = elf.table(elf.pointer(shape + 8), 8)
        if n != len(registration.generic_parameters(tid)[1]):
            raise Gap("mismatched generic class arity")
        arguments = tuple(projected_signature_kind(registration, registration.type_pointers[elf.pointer(argv + 8*i)], active, context=context)
                          for i in range(n))
        if any(arg == "void" or isinstance(arg, ByReference) or byref_like(layout, arg) for arg in arguments):
            raise Gap("invalid registered generic argument")
        return ClosedReference(tid, arguments)
    except Gap:
        raise
    except (KeyError, ValueError) as error:
        raise Gap("unbound registered signature descriptor") from error


def register_scalar(layout,kind):
    if isinstance(kind,int) and not layout.is_ref(kind) and layout.bits[kind]&2:
        return layout.scalar(kind)
    return kind


def registered_constant_virtual(registration, method):
    """Recover a context-independent instance method across its registered generic bodies."""
    layout=registration.layout
    if (method["genericContainerIndex"]>=0 or method["flags"]&0x457 not in (0x43,0x46) or
            layout.types[method["declaringType"]]["genericContainerIndex"]<0):
        raise Gap("unsupported open generic instance method")
    addresses=registration.implementations(method["index"])
    bodies=[exact_body(layout,address) for address in addresses]
    if not bodies or len(set(bodies))!=1:
        raise Gap("generic virtual implementations lack an identical registered body")
    kind=registration.kind(method["returnTypeIndex"])
    results={("void",bytes.fromhex("c0035fd6")):"return;",
             ("bool",bytes.fromhex("20008052c0035fd6")):"return true;",
             ("bool",bytes.fromhex("00008052c0035fd6")):"return false;",
             ("bool",bytes.fromhex("e0031f2ac0035fd6")):"return false;"}
    statement=results.get((kind,bodies[0]))
    if statement is None:
        raise Gap("generic virtual body is not a type-independent constant return")
    return [statement],dict(rva=addresses[0],bytes=len(bodies[0]),bodySha256=sha(bodies[0]),
                            registeredVirtualBodies=addresses,status="translated")


def argument_evidence(kind):
    if isinstance(kind,ReferenceVector): return dict(arrayElement=argument_evidence(kind.element))
    if isinstance(kind,ClosedReference):
        return dict(definition=kind.definition, arguments=[argument_evidence(k) for k in kind.arguments])
    return kind


def registered_reference_static_reset(registration, method, helpers):
    """Lift a shared generic virtual method that clears its own class's static storage."""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

    layout = registration.layout
    owner = method["declaringType"]
    address_list = registration.implementations(method["index"])
    helper = helpers.get("classSetup")
    if (not helper or len(address_list) != 1 or method["parameterCount"] or method["genericContainerIndex"] >= 0
            or method["flags"] & 0x457 not in (0x43, 0x46) or registration.kind(method["returnTypeIndex"]) != "void"):
        return None
    address, = address_list
    body = exact_body(layout, address)
    ops = [(op, args) for _, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(body, address)]
    initialize = ("bl", f"#{helper:#x}")
    if len(body) != 80 or ops != [
        ("stp", "x19, x30, [sp, #-0x10]!"),
        ("ldr", "x8, [x1, #0x20]"), ("ldr", "x8, [x8, #0xc0]"), ("ldr", "x0, [x8]"),
        ("ldrb", "w9, [x0, #0x132]"), ("tbnz", f"w9, #0, #{address + 40:#x}"),
        ("mov", "x19, x1"), initialize, ("ldr", "x8, [x19, #0x20]"), ("ldr", "x8, [x8, #0xc0]"),
        ("ldr", "x9, [x0, #0xb8]"), ("strb", "wzr, [x9]"), ("ldr", "x0, [x8]"),
        ("ldrb", "w8, [x0, #0x132]"), ("tbnz", f"w8, #0, #{address + 64:#x}"), initialize,
        ("ldr", "x8, [x0, #0xb8]"), ("str", "xzr, [x8, #8]"), ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""),
    ]:
        return None
    declared = layout.types[owner]
    start = declared["methodStart"]
    if any(member["name"] == ".cctor" for member in layout.methods[start:start + declared["methodCount"]]):
        return None
    _, parameters = registration.generic_parameters(owner)
    open_type = ClosedReference(owner, parameters)
    if registration.context_operand(open_type, 0) != ("class", open_type):
        return None
    canonical = ClosedReference(owner, ("object",) * len(parameters))
    contexts = [registration.method_class(spec) for spec, row in registration.bodies[address] if row[0] == method["index"]]
    if not contexts or any(context != canonical for context in contexts):
        return None
    fields = registration.inflated_static_fields(canonical)
    flag, reference = fields.get(0), fields.get(8)
    if (not flag or not reference or flag.kind != "bool" or not layout.is_ref(reference.kind)
            or any(layout.descriptor(layout.fields[field.index]["typeIndex"])[1] & 0x70 != 0x10
                   for field in (flag, reference))):
        return None
    condition = " || ".join(f"typeof({cs_name(name)}).IsValueType" for name in parameters)
    reason = "generic static storage requires reference type arguments"
    message = json.dumps(f"GREA ARM64 MethodDef {method['index']} at {address:#x}: {reason}")
    scope = qualified(layout, open_type)
    lines = [
        f"if ({condition}) throw new global::System.NotSupportedException({message});",
        f"{scope}.{storage_name(flag.name)} = false;",
        f"{scope}.{storage_name(reference.name)} = default;",
        "return;",
    ]
    frontier = dict(frontierRva=address, reason=reason)
    return lines, dict(rva=address, bytes=len(body), bodySha256=sha(body), status="prefix", calls=[],
                       registeredVirtualBodies=[address], staticFields=[flag.index, reference.index],
                       frontiers=[frontier], **frontier)


def registered_virtual_entry(registration,method,shared,helpers=None):
    """Dispatch an open virtual entry or type initializer to its concrete native specialization."""
    initializer=method["flags"]&0x1c57==0x1811 and method["name"]==".cctor"
    try:
        return registered_constant_virtual(registration,method)
    except Gap:
        try:
            reset = registered_reference_static_reset(registration, method, helpers or {})
        except Gap:
            reset = None
        if reset is not None:
            return reset
        choices=[row for row in shared.values() if row["method"]==method["index"] and "methodSpec" in row and row.get("classArguments")]
        if (not choices or method["parameterCount"] or method["genericContainerIndex"]>=0 or
                not initializer and method["flags"]&0x457 not in (0x43,0x46) or registration.kind(method["returnTypeIndex"])!="void"): raise
    layout=registration.layout
    owner=method["declaringType"]
    _,parameters=registration.generic_parameters(owner)
    open_name=qualified(layout,ClosedReference(owner,parameters))
    lines=[]
    calls=[]
    for row in sorted(choices,key=lambda entry:entry["methodSpec"]):
        target,arguments,method_args=registration.generic_call(row["methodSpec"],row["rva"])
        if (target!=method or method_args or tuple(row["classArguments"])!=arguments or len(arguments)!=len(parameters)):
            raise Gap("registered virtual specialization differs from its selected class")
        closed=qualified(layout,ClosedReference(owner,arguments))
        receiver=closed if initializer else "this"
        lines.extend([f"if (typeof({open_name}) == typeof({closed}))", "{", f"    {receiver}.{row['emittedName']}();", "    return;", "}"])
        calls.append(dict(pc=row["rva"],target=row["rva"],method=method["index"],methodSpec=row["methodSpec"],declaringType=closed,
                          **({"genericTypeInitializer":True} if initializer else {"genericVirtualEntry":True})))
    first=choices[0]
    reason="unselected declaring type at generic type initializer" if initializer else "unselected declaring type at generic virtual entry"
    message=f"GREA ARM64 MethodDef {method['index']} at {first['rva']:#x}: {reason}"
    lines.append("throw new global::System.NotSupportedException("+json.dumps(message)+");")
    frontier=dict(frontierRva=first["rva"],reason=reason)
    return lines,dict(rva=first["rva"],bodySha256=first["bodySha256"],bytes=first["bytes"],
                      registeredVirtualBodies=sorted({row["rva"] for row in choices}),status="prefix",calls=calls,
                      frontiers=[frontier],**frontier)


def parameters(registration, method, arguments, closed=None):
    layout=registration.layout
    def resolve(index):
        if closed is not None:
            return registration.generic_type(index,closed)
        code=layout.descriptor(index)[1]>>16&255
        if arguments and code in (0x15,0x1e):
            return method_type(layout,method,arguments,index,registration)
        return registration.kind(index)
    return list(layout.parameters(method,resolve))


def child_context(parent, slot):
    path = parent if isinstance(parent, tuple) else (parent,)
    return (*path, slot)


def context_path(parent):
    if type(parent) is int and parent>=0:
        return (parent,)
    if not isinstance(parent,list) or len(parent)<2 or type(parent[0]) is not int or parent[0]<0:
        raise ValueError("Invalid parent specialization path")
    path=[parent[0]]
    for part in parent[1:]:
        if type(part) is int and part>=0:
            path.append(part)
        elif isinstance(part,dict) and part.keys()=={"virtualSlot"} and type(part["virtualSlot"]) is int and 0<=part["virtualSlot"]<65536:
            path.append(~part["virtualSlot"])
        else:
            raise ValueError("Invalid parent specialization path")
    return tuple(path)


def specialization_name(path):
    return "GreaMethodSpec"+str(path[0])+"".join("Context"+str(s) if s>=0 else "Virtual"+str(~s) for s in path[1:])


def closed_subclass(registration, child, parent):
    seen=set()
    while isinstance(child,(int,ClosedReference)) and child not in seen:
        if child==parent: return True
        seen.add(child)
        if isinstance(child,int):
            if registration.layout.types[child]["genericContainerIndex"]>=0: return False
            child=registration.parent(child)
        else:
            base_index=registration.layout.types[child.definition]["parentTypeIndex"]
            if base_index<0: return False
            child=registration.generic_type(base_index,child)
    return False


def closed_argument(registration,operand,target):
    """Match invariant interface and base arguments after substituting the actual receiver type."""
    if not operand.text or not isinstance(target,ClosedReference) or not isinstance(operand.kind,(int,ClosedReference)):
        return as_value(registration.layout,operand,target)
    pending,seen=[operand.kind],set()
    while pending:
        child=pending.pop()
        if child==target: return operand.text
        if child in seen or not isinstance(child,(int,ClosedReference)): continue
        seen.add(child)
        if isinstance(child,ClosedReference):
            base=registration.layout.types[child.definition]["parentTypeIndex"]
            if base>=0: pending.append(registration.generic_type(base,child))
        elif registration.layout.types[child]["genericContainerIndex"]<0:
            pending.append(registration.parent(child))
        else: continue
        if registration.layout.types[target.definition]["flags"]&32:
            pending.extend(registration.interfaces(child))
    raise Gap("source does not implement the exact closed argument type")


def invoke_virtual(flow, function):
    """Dispatch only the registered vtable rows whose concrete CLR type matches the receiver."""
    base,slot=function.data
    receiver=flow.read("x0")
    reg,layout=flow.registration,flow.layout
    declaration=reg.virtual_method(base.definition,slot)
    params=tuple(k for k,_ in parameters(reg,declaration,(),base))
    result=reg.generic_type(declaration["returnTypeIndex"],base)
    if (receiver.kind!=base or receiver.text!=function.text or len(params)>6 or not all(layout.is_ref(k) for k in params)
            or not layout.is_ref(result) or flow.read("x"+str(len(params)+1))!=Operand("closedVirtualInfo",function.text,function.data)
            or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        raise Gap("unproven closed virtual call signature or receiver")
    args=", ".join(as_value(layout,flow.read("x"+str(i)),k) for i,k in enumerate(params,1))
    choices={}
    for row in flow.shared.values():
        if row.get("virtualSlot")!=slot: continue
        child=ClosedReference(row["type"],tuple(row["classArguments"]))
        if not closed_subclass(reg,child,base): continue
        method=layout.methods[row["method"]]
        if (reg.virtual_method(child.definition,slot)!=method or method["name"]!=declaration["name"]
                or tuple(k for k,_ in parameters(reg,method,(),child))!=params or reg.generic_type(method["returnTypeIndex"],child)!=result):
            raise Gap("closed vtable implementation differs from its base signature")
        if child not in choices: choices[child]=row
    if not choices: raise Gap("missing registered closed virtual implementation")
    reason="unselected runtime type at closed virtual slot "+str(slot)
    message=f"GREA ARM64 MethodDef {flow.method['index']} at {flow.pc:#x}: {reason}"
    expression="throw new global::System.NotSupportedException("+json.dumps(message)+")"
    for child,row in choices.items():
        concrete=qualified(layout,child)
        expr=f"(({concrete})(object){receiver.text}).{row['emittedName']}({args})"
        expression=f"({receiver.text}.GetType() == typeof({concrete}) ? {expr} : {expression})"
        flow.calls.append(dict(pc=flow.pc,method=row["method"],target=row["rva"],virtualSlot=slot,
                               runtimeType=concrete,canonicalMethodSpec=row["canonicalMethodSpec"]))
    flow.gaps.append(dict(frontierRva=flow.pc,reason=reason))
    flow.clobber()
    flow.regs["g0"]=flow.local(result,expression)


def invoke_closed_interface(flow,function,receiver,declaration):
    """Resolve a closed interface getter only on runtime classes with a matching registered body."""
    reg,layout=flow.registration,flow.layout
    iface,slot,mid,_=function.data
    result=reg.generic_type(declaration["returnTypeIndex"],iface)
    if (declaration["parameterCount"] or declaration["genericContainerIndex"]>=0 or not layout.is_ref(result) or
            flow.read("x1")!=Operand("interfaceInfo",function.text,data=function.data)):
        raise Gap("unproven inflated interface call signature")
    bodies={}
    receivers=set()
    for row in flow.shared.values():
        if not row.get("classArguments"): continue
        owner=ClosedReference(row["type"],tuple(row["classArguments"]))
        if not layout.types[owner.definition]["flags"] & (32|128): receivers.add(owner)
        method=layout.methods[row["method"]]
        if (method["name"]==declaration["name"] and not method["flags"]&(16|1024) and not method["parameterCount"]
                and method["genericContainerIndex"]<0 and reg.generic_type(method["returnTypeIndex"],owner)==result):
            bodies.setdefault((method["index"],owner),row)
    choices={}
    for actual in receivers:
        if not any(closed_subclass(reg,actual,owner) for _,owner in bodies): continue
        try:
            closed_argument(reg,Operand(actual,"receiver"),iface)
        except Gap: continue
        method,owner=reg.closed_interface_target(actual,iface,slot)
        row=bodies.get((method["index"],owner))
        if row: choices[qualified(layout,actual)]=(owner,row)
    if not choices: raise Gap("missing registered closed interface implementation")
    reason="unselected runtime type at closed interface slot "+str(slot)
    message=f"GREA ARM64 MethodDef {flow.method['index']} at {flow.pc:#x}: {reason}"
    expression="throw new global::System.NotSupportedException("+json.dumps(message)+")"
    for runtime,(owner,row) in sorted(choices.items()):
        call=f"(({qualified(layout,owner)})(object){receiver.text}).{row['emittedName']}()"
        expression=f"({receiver.text}.GetType() == typeof({runtime}) ? {call} : {expression})"
        flow.calls.append(dict(pc=flow.pc,interfaceMethod=mid,closedInterface=qualified(layout,iface),slot=slot,
                               runtimeType=runtime,method=row["method"],target=row["rva"],emittedName=row["emittedName"]))
    flow.gaps.append(dict(frontierRva=flow.pc,reason=reason))
    flow.clobber()
    flow.regs["g0"]=flow.local(result,expression)


def bindings(registration, rows, owners):
    layout=registration.layout
    result={}
    direct={"methodSpec","rva","sha256"}
    context={"contextOf","slot","canonicalMethodSpec","rva","sha256"}
    virtual=(context-{"slot"})|{"virtualSlot"}
    def parent_path(row):
        return context_path(row["contextOf"]) if "contextOf" in row else ()
    for row in rows:
        if (not isinstance(row,dict) or row.keys() not in (direct,context,virtual)
                or any(type(v) is not int for k,v in row.items() if k not in ("sha256","contextOf"))):
            raise ValueError("Invalid shared specialization evidence")
    for row in sorted(rows,key=lambda item:len(parent_path(item))):
        addr=row["rva"]
        if "contextOf" in row:
            path=parent_path(row)
            is_virtual="virtualSlot" in row
            parent,slot=path[0] if len(path)==1 else path,row["virtualSlot" if is_virtual else "slot"]
            if parent not in result or slot<0:
                raise ValueError("A method context requires a selected parent specialization")
            caller=result[parent]
            if is_virtual:
                if not caller.get("classArguments") or slot>=65536: raise Gap("virtual slot requires a closed receiver class")
                declaring=ClosedReference(caller["type"],tuple(caller["classArguments"]))
                override=registration.virtual_method(declaring.definition,slot)
                if override["declaringType"]!=declaring.definition or override["flags"]&0x450!=0x40:
                    raise Gap("unproven closed virtual implementation")
                mid,owner_args,args=override["index"],declaring.arguments,()
            elif caller.get("classArguments"):
                declaring=ClosedReference(caller["type"],tuple(caller["classArguments"]))
                tag,entry=registration.context_operand(declaring,slot)
                if tag!="contextMethod": raise Gap("selected class context slot does not name a method")
            elif caller.get("methodArguments"):
                tag,entry=registration.method_operand(layout.methods[caller["method"]],tuple(caller["methodArguments"]),slot)
                if tag!="method": raise Gap("selected context slot does not name a method")
            elif "methodSpec" in caller and isinstance((declaring:=registration.method_class(caller["methodSpec"])),ClosedReference):
                tag,entry=registration.context_operand(declaring,slot)
                if tag!="contextMethod": raise Gap("selected static class context slot does not name a method")
            else:
                raise ValueError("A method context requires a selected parent specialization")
            if not is_virtual: template,mid,owner_args,args=entry
            canonical=row["canonicalMethodSpec"]
            m,canonical_owner,canonical_args=registration.generic_call(canonical,addr)
            if (m["index"]!=mid or canonical_owner!=registration.canonical_arguments(owner_args)
                    or canonical_args!=registration.canonical_arguments(args)):
                raise Gap("method context differs from the canonical closed body")
            key=child_context(parent,~slot if is_virtual else slot)
            info=dict(contextOf=row["contextOf"],canonicalMethodSpec=canonical)
            if is_virtual: info["virtualSlot"]=slot
            else: info.update(contextSlot=slot,templateMethodSpec=template)
            emitted=specialization_name(key)
            owner=ClosedReference(m["declaringType"],owner_args) if owner_args else m["declaringType"]
        else:
            key=row["methodSpec"]
            m,owner_args,args=registration.generic_call(key,addr)
            owner=registration.method_class(key)
            info=dict(methodSpec=key)
            emitted="GreaMethodSpec"+str(key)
        if key in result:
            raise ValueError("Repeated method specialization")
        if sha(exact_body(layout,addr))!=row["sha256"]:
            raise ValueError("Shared specialization extent differs from the request")
        if isinstance(owner,ClosedReference):
            dependencies = list(owner.arguments)
            if m["flags"]&16:
                ret=registration.generic_type(m["returnTypeIndex"],owner)
                params=tuple(k for k,_ in parameters(registration,m,(),owner))
                bool_getter=not params and ret=="bool" and m["flags"]&0x800 and m["name"].startswith("get_")
                if (not args and m["genericContainerIndex"]<0 and m["name"] not in (".ctor",".cctor")
                        and (bool_getter or params and (ret=="void" or layout.is_ref(ret))) and len(params)<=6
                        and all(layout.is_ref(k) or register_scalar(layout,k) in ("bool","int","uint","long","ulong") for k in params)):
                    if framework_type(layout,owner.definition): raise ValueError("Unselected framework static class method")
                    info["classArguments"]=list(owner.arguments)
                    for kind in (ret,*params):
                        if isinstance(kind,int) and not framework_type(layout,kind): owners.add(kind)
                elif (not args and not params and m["name"]==".cctor" and m["flags"]&0x1c57==0x1811
                        and m["genericContainerIndex"]<0 and ret=="void"):
                    if framework_type(layout,owner.definition): raise ValueError("Framework initializer cannot be projected")
                    info["classArguments"]=list(owner.arguments)
                elif args or params or not layout.is_ref(ret):
                    raise ValueError("Expected a closed static reference-returning specialization")
            else:
                kinds=[k for k,_ in parameters(registration,m,(),owner)]
                ret=registration.generic_type(m["returnTypeIndex"],owner)
                if (args or m["genericContainerIndex"]>=0 or m["flags"]&1024 or m["name"] in (".ctor",".cctor")
                        or not layout.is_ref(owner) or framework_type(layout,owner.definition) or len(kinds)>6
                        or not all(layout.is_ref(k) or isinstance(k,RefClass) or register_scalar(layout,k) in ("bool","int","uint","long","ulong") for k in kinds)
                        or not (layout.is_ref(ret) or register_scalar(layout,ret) in ("void","bool","int","uint","long","ulong"))):
                    raise ValueError("Unsupported closed generic instance signature")
                info["classArguments"]=list(owner.arguments)
                dependencies.extend((ret, *kinds))
            tid=owner.definition
            while dependencies:
                kind = dependencies.pop()
                if isinstance(kind, RefClass):
                    dependencies.append(kind.definition)
                elif isinstance(kind, (ReferenceVector, ValueVector)):
                    dependencies.append(kind.element)
                elif isinstance(kind, ClosedReference):
                    dependencies.extend((kind.definition, *kind.arguments))
                elif isinstance(kind, int) and not framework_type(layout, kind):
                    owners.add(kind)
        else:
            kinds=[k for k,_ in parameters(registration,m,args)]
            if (not args or layout.types[owner]["genericContainerIndex"]>=0 or
                    not all(isinstance(k,(str,int)) or layout.is_ref(k) for k in args) or len(kinds)>6 or
                    not all(layout.is_ref(k) or register_scalar(layout,k) in ("bool","int","uint","long","ulong") or isinstance(k,(RefClass,OutStruct))
                            or isinstance(k,str) and k.startswith("ref ") and layout.is_ref(k[4:]) for k in kinds)):
                raise ValueError("Unsupported parameter ABI for a closed method on a nongeneric declaring type")
            result_type(layout,m,args,registration)
            kinds=[*args,*(k.definition for k in kinds if isinstance(k,(RefClass,OutStruct))),*(k for k in kinds if k!=register_scalar(layout,k))]
            for kind in kinds:
                if isinstance(kind,ClosedReference):
                    kinds.extend((kind.definition,*kind.arguments))
                elif isinstance(kind,int) and not framework_type(layout,kind):
                    owners.add(kind)
            info["methodArguments"]=list(args)
            tid=owner
        owners.add(tid)
        t=layout.types[tid]
        if any(method["name"]==emitted for method in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]):
            raise ValueError("Specialization conflicts with an original method")
        result[key]=dict(method=m["index"],name=m["name"],type=tid,rva=addr,declaringType=qualified(layout,owner),
                         emittedName=emitted,bytes=len(exact_body(layout,addr)),bodySha256=row["sha256"],**info)
    return result


def invoke(flow,key):
    row=flow.shared[key]
    m=flow.layout.methods[row["method"]]
    closed=ClosedReference(row["type"],tuple(row["classArguments"])) if row.get("classArguments") else None
    method_args=tuple(row.get("methodArguments",()))
    params=parameters(flow.registration,m,method_args,closed)
    first=int(not (m["flags"]&16))
    info=flow.read("x"+str(first+len(params)))
    if (info.kind not in ("spec","specializedInfo") or info.data!=key or not (method_args or closed)
            or any(lo<=flow.pc<hi for lo,hi,_,_ in flow.eh)):
        raise Gap("unproven specialized method context or exception exit")
    if closed and first:
        receiver=flow.read("x0")
        if not receiver.text or not closed_subclass(flow.registration,receiver.kind,closed):
            raise Gap("unproven closed generic instance receiver")
        obj=receiver.text
    elif closed: obj=qualified(flow.layout,closed)
    else:
        obj=as_value(flow.layout,flow.read("x0"),m["declaringType"]) if first else qualified(flow.layout,m["declaringType"])
    args=[]
    for i,(kind,_) in enumerate(params,first):
        operand=flow.read(("w" if register_scalar(flow.layout,kind) in ("bool","int","uint") else "x")+str(i))
        args.append(reference_argument(flow,operand,kind) if isinstance(kind,(OutStruct,RefClass))
                    or isinstance(kind,str) and kind.startswith("ref ") and flow.layout.is_ref(kind[4:])
                    else closed_argument(flow.registration,operand,kind))
    ret=flow.registration.generic_type(m["returnTypeIndex"],closed) if closed else result_type(flow.layout,m,method_args,flow.registration)
    expr=f"{obj}.{row['emittedName']}({', '.join(args)})"
    flow.calls.append(dict(pc=flow.pc,method=m["index"],target=row["rva"],**{
        k:row[k] for k in ("methodSpec","contextOf","contextSlot","templateMethodSpec","canonicalMethodSpec") if k in row}))
    flow.clobber()
    if ret=="void": flow.lines.append(expr+";")
    else: flow.regs["v0" if ret in ("float","double") else "g0"]=flow.local(ret,expr)
