"""Resolve AArch64 metadata uses, static storage and shared generic call targets."""
from functools import cached_property, lru_cache
import re
import struct
from typing import NamedTuple

from .layout import ClosedReference, OutStruct, RefClass, ValueVector, Field, Gap, VECTOR_ELEMENTS, WIDTH, async_framework_type, dictionary_values_member, hashset_enumerator, list_enumerator


def compressed_integer(raw, start, end, signed):
    if not 0<=start<end<=len(raw):
        raise Gap("truncated compressed integer")
    first=raw[start]
    if first<128:
        value=first
    elif first in (254,255):
        value=0xffffff00|first
    else:
        width=2 if first<192 else 4 if first<224 else 5 if first==240 else 0
        if not width or end-start<width:
            raise Gap("invalid compressed integer")
        tail=raw[start+1:start+width]
        value=(int.from_bytes(tail,"little") if width==5 else
               ((first & (63 if width==2 else 31)) << (8*(width-1))) | int.from_bytes(tail,"big"))
    return ((value>>1) ^ -(value & 1)) if signed else value


class EngineProperty(NamedTuple):
    name: str
    kind: object
    getter: int | None
    setter: int | None


class PlayerRegistration:
    @cached_property
    def object_type(self):
        owners=[tid for tid,name in self.layout.names.items()
                if name==("System","Object") and self.layout.assembly[tid]=="mscorlib"]
        if len(owners)!=1: raise Gap("unproven System.Object identity")
        return owners[0]

    def delegate_invoke(self, kind):
        tid=kind.definition if isinstance(kind,ClosedReference) else kind
        if not isinstance(tid,int): return None
        owner=self.layout.types[tid]
        if owner["parentTypeIndex"]<0: return None
        parent,flags=self.layout.descriptor(owner["parentTypeIndex"])
        if (flags>>16&255!=0x12 or self.layout.names[parent]!=("System","MulticastDelegate")
                or self.layout.assembly[parent]!="mscorlib"): return None
        methods=self.layout.methods[owner["methodStart"]:owner["methodStart"]+owner["methodCount"]]
        invokes=[m["index"] for m in methods if m["name"]=="Invoke" and m["implementationFlags"]&3==3 and m["flags"]&0x56==0x46]
        if len(invokes)!=1: raise Gap("unproven managed delegate Invoke slot")
        return invokes[0]

    def empty_array_element(self, closed):
        if not isinstance(closed,ClosedReference) or len(closed.arguments)!=1: return None
        tid=closed.definition
        layout=self.layout
        if layout.assembly[tid]!="mscorlib" or layout.names[tid]!=("System","EmptyArray`1"): return None
        element,=closed.arguments
        owner=layout.types[tid]
        if (element not in VECTOR_ELEMENTS and not (isinstance(element,int) and layout.is_ref(element))) or owner["fieldCount"]!=1: return None
        field=layout.fields[owner["fieldStart"]]
        index=field["typeIndex"]
        _,flags=layout.descriptor(index)
        if field["name"]!="Value" or flags>>16&255!=0x1d or flags&0x77!=0x36: return None
        array=self.elf.pointer(layout.type_ptrs+8*index)
        arg=self.type_pointers.get(self.elf.pointer(array))
        table=self.elf.pointer(layout.offset_ptrs+8*tid)
        if (arg is None or self.generic_type(arg,closed)!=element or not table or
                struct.unpack_from("<i",self.elf.data,self.elf.offset(table,4))[0]!=0): return None
        return element

    def __init__(self, layout):
        self.layout = layout
        self.elf = layout.elf
        self.generic_call = lru_cache(maxsize=None)(self.generic_call)
        self.engine_property = lru_cache(maxsize=None)(self.engine_property)
        self.external_field_read = lru_cache(maxsize=None)(self.external_field_read)
        self.single_engine_target = lru_cache(maxsize=None)(self.single_engine_target)
        self.static_fields = lru_cache(maxsize=None)(self.static_fields)
        self.thread_static_accessor = lru_cache(maxsize=None)(self.thread_static_accessor)
        self.thread_static_fields = lru_cache(maxsize=None)(self.thread_static_fields)
        self.inflated_static_fields = lru_cache(maxsize=None)(self.inflated_static_fields)
        self.ignores_receiver = lru_cache(maxsize=None)(self.ignores_receiver)
        self.nonreentrant_initializer = lru_cache(maxsize=None)(self.nonreentrant_initializer)
        from .player_collections import list_storage
        self.list_storage = lru_cache(maxsize=None)(lambda closed: list_storage(self,closed))
        from .player_enumerators import list_current
        self.list_current = lru_cache(maxsize=None)(lambda closed: list_current(self,closed))

    def ignores_receiver(self, address, chain=(), argument=0, unary_helper=None, null_throw=None, void_return=False, range_throw=None,
                         allocation_helper=None,calls_without_argument=()):
        """Prove non-observation of an incoming GPR up to its first definition on each path."""
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
        from .components import exact_body, immediate
        if address in chain or len(chain)>=4: return False
        decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        decoder.detail=True
        body=exact_body(self.layout,address)
        instructions={i.address:i for i in decoder.disasm(body,address)}
        if not body or len(instructions)*4!=len(body):
            return False
        names={f"x{argument}",f"w{argument}"}
        pending,seen=[address],set()
        while pending:
            pc=pending.pop()
            if pc in seen:
                continue
            seen.add(pc)
            i=instructions.get(pc)
            if i is None:
                return False
            reads,writes=i.regs_access()
            # Capstone reports the first CMP/TST alias operand as written.
            if (any(i.reg_name(reg) in names for reg in reads) or i.mnemonic in ("cmp","cmn","tst") and
                    names.intersection(re.findall(r"\b[wx]\d+\b",i.op_str))):
                return False
            if any(i.reg_name(reg) in names for reg in writes):
                continue
            if i.mnemonic in ("bl","b") and immediate(i.op_str) in calls_without_argument:
                if i.mnemonic=="bl": pending.append(pc+4)
                continue
            if i.mnemonic=="bl":
                callee=immediate(i.op_str)
                if callee==null_throw or callee==range_throw: continue
                if argument and callee in (unary_helper,allocation_helper):
                    pending.append(pc+4)
                    continue
                if argument==0 and callee in self.elf.extents and self.ignores_receiver(callee,(*chain,address)): continue
                return False
            if i.mnemonic=="ret" and void_return and not i.op_str: continue
            if i.mnemonic in ("ret","blr","br","svc"):
                return False
            if i.mnemonic=="b" or i.mnemonic.startswith("b.") or i.mnemonic in ("cbnz","cbz","tbz","tbnz"):
                pending.append(immediate(i.op_str.split(", ")[-1]))
                if i.mnemonic=="b":
                    continue
            pending.append(pc+4)
        return True

    @cached_property
    def system_string(self):
        matches = [tid for tid,name in self.layout.names.items()
                   if name==("System","String") and self.layout.assembly[tid]=="mscorlib"]
        if len(matches)!=1:
            raise Gap("unresolved System.String storage")
        return matches[0]

    @cached_property
    def string_length_offset(self):
        from .components import exact_body
        from capstone import Cs,CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN
        owner=self.layout.types[self.system_string]
        methods=[m for m in self.layout.methods[owner["methodStart"]:owner["methodStart"]+owner["methodCount"]]
                 if m["name"]=="get_Length" and m["flags"]&0x17==6 and not m["parameterCount"] and self.kind(m["returnTypeIndex"])=="int"]
        if len(methods)!=1: return None
        addr=self.layout.method_address(methods[0])
        if not addr: return None
        decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
        ops=[(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(self.layout,addr),addr)]
        if len(ops)!=2 or ops[1]!=("ret","") or ops[0][0]!="ldr": return None
        field=re.fullmatch(r"w0, \[x0, #(0x[\da-f]+|\d+)\]",ops[0][1])
        return int(field[1],0) if field else None

    @lru_cache(maxsize=None)
    def static_array_blob(self,address,index):
        from grea.recovery.code.il2cpp_arrays import field_blob
        layout=self.layout
        def registered_type(type_index):
            kind=self.kind(type_index)
            if kind in ("byte", "short", "int", "long"):
                return dict(name=kind, initializerStorageBytes=WIDTH[kind])
            if not isinstance(kind,int): raise Gap("static array field requires a concrete metadata type")
            return dict(typeDefinitionIndex=kind,name=".".join(filter(None,layout.names[kind])))
        try:
            return field_blob(layout.raw,dict(types=layout.types,fields=layout.fields),registered_type,address,
                              self.elf.u64(address),index)
        except ValueError as ex:
            raise Gap(str(ex)) from ex

    def slot(self, address):
        index = self.layout.globals
        slot = index.relocated_slot(address)
        index.observed_slots.add(slot)
        return slot

    def nonreentrant_initializer(self, method, initialize_metadata):
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
        from .components import exact_body, immediate
        address=self.layout.method_address(self.layout.methods[method])
        body=exact_body(self.layout,address)
        ops=list(Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN).disasm_lite(body,address))
        if not ops or len(ops)*4!=len(body): return False
        for _,_,op,s in ops:
            if op=="bl":
                if immediate(s)!=initialize_metadata: return False
            elif op=="b" or op.startswith("b.") or op in ("cbz","cbnz","tbz","tbnz"):
                if not address<=immediate(s.split(", ")[-1])<address+len(body): return False
            elif op not in ("adr","adrp","ldr","ldrb","ldrh","ldur","ldp","str","strb","strh","stur","stp",
                            "mov","movk","movi","fmov","add","sub","orr","and","cmp","ret","nop"):
                return False
        return True

    @cached_property
    def type_pointers(self):
        return {self.elf.pointer(self.layout.type_ptrs + i*8): i for i in range(self.layout.type_count)}

    @cached_property
    def generic_addresses(self):
        return self.layout.globals.generic_method_addresses

    def instance_arguments(self, index, closed=None, resolve=None):
        if index == -1:
            return ()
        count, items = self.elf.table(self.layout.meta_reg + 0x10, 8)
        if not 0 <= index < count:
            raise Gap("invalid generic instantiation")
        instance = self.elf.pointer(items + 8*index)
        argc, argv = self.elf.table(instance, 8)
        if not 0 < argc <= 16:
            raise Gap("unsupported generic arity")
        indices = [self.type_pointers.get(self.elf.pointer(argv + n*8)) for n in range(argc)]
        if None in indices:
            raise Gap("generic argument lacks a registered type")
        if resolve is not None:
            return tuple(resolve(i) for i in indices)
        return tuple(self.generic_type(i,closed) if closed is not None else self.kind(i) for i in indices)

    def kind(self, index, array_parents=()):
        datum,bits = self.layout.descriptor(index)
        if bits & 0x7f000000==0x20000000 and bits&3 in (0,2):
            primitive={5:"byte",6:"short",7:"ushort",8:"int",9:"uint",10:"long",11:"ulong",12:"float",13:"double",14:"string"}.get(bits>>16 & 255)
            if primitive: return ("out " if bits&2 else "ref ")+primitive
            if (bits&3==0 and bits>>16&255==0x12 and datum<len(self.layout.types) and not self.layout.bits[datum]&1
                    and self.layout.types[datum]["genericContainerIndex"]<0):
                return RefClass(datum)
            if (bits&3==2 and bits>>16&255==0x11 and datum<len(self.layout.types) and self.layout.bits[datum]&2 and
                    self.layout.scalar(datum) in ("int","uint")): return OutStruct(datum,4)
            if (bits&3==2 and bits>>16&255==0x11 and datum<len(self.layout.types) and self.layout.bits[datum]&3==1
                    and self.layout.types[datum]["genericContainerIndex"]<0):
                fields=self.layout.field_map(datum)
                size=self.elf.pointer(self.layout.size_ptrs+8*datum)
                from .player_aggregates import out_record_size, out_vector_members
                members=out_vector_members(self.layout,datum)
                if members: return OutStruct(datum,4*len(members))
                if (set(fields)=={0,8} and all(f.kind in ("ulong","long") for f in fields.values()) and size and
                        struct.unpack_from("<Ii",self.elf.data,self.elf.offset(size,8))==(32,16)):
                    return OutStruct(datum,16)
                if record_size:=out_record_size(self.layout,datum):
                    return OutStruct(datum,record_size)
        if bits>>16&255==0x14 and not bits&0x7f000000:
            descriptor=self.elf.pointer(self.layout.type_ptrs+8*index)
            shape=self.elf.pointer(descriptor)
            offset=self.elf.offset(shape,32)
            element=self.type_pointers.get(self.elf.pointer(shape))
            if (element is not None and self.elf.data[offset+8:offset+11]==bytes((2,0,0))
                    and not self.elf.pointer(shape+16) and not self.elf.pointer(shape+24)):
                kind=self.layout.kind(element)
                if kind in VECTOR_ELEMENTS: return kind+"[,]"
        if bits >> 16 & 255 == 0x1d and (not bits & 0x7f000000 or bits & 0x7f000003 in (0x20000000,0x20000002)):
            descriptor = self.elf.pointer(self.layout.type_ptrs + 8*index)
            element = self.type_pointers.get(self.elf.pointer(descriptor))
            if element is not None:
                if not bits&0x7f000000 and self.layout.descriptor(element)[1]>>16&255==0x15:
                    from .layout import ReferenceVector
                    closed=self.generic_type(element,None)
                    if isinstance(closed,ClosedReference) and self.layout.is_ref(closed): return ReferenceVector(closed)
                    raise Gap("unsupported array of closed value types")
                if not bits&0x7f000000 and self.layout.descriptor(element)[1]>>16&255==0x1d:
                    from .layout import ReferenceVector
                    if index in array_parents or len(array_parents)>=16: raise Gap("invalid nested array element")
                    inner=self.kind(element,(*array_parents,index))
                    if isinstance(inner,ReferenceVector): return ReferenceVector(inner)
                    raise Gap("unsupported nested array element type")
                kind = self.layout.kind(element)
                if kind in VECTOR_ELEMENTS:
                    prefix=("out " if bits&2 else "ref ") if bits&0x20000000 else ""
                    return prefix+kind+"[]"
                if (not bits&0x7f000000 or bits&0x7f000003==0x20000000) and isinstance(kind,int) and self.layout.is_ref(kind):
                    from .layout import ReferenceVector
                    vector=ReferenceVector(kind)
                    return RefClass(vector) if bits&0x20000000 else vector
                if (not bits & 0x7f000000 and isinstance(kind, int) and self.layout.bits[kind] & 1
                        and self.layout.types[kind]["genericContainerIndex"] < 0):
                    if not (self.layout.bits[kind] & 2 or self.layout.assembly[kind].startswith("UnityEngine.")):
                        from .player_generic_constructors import value_storage_shape

                        value_storage_shape(self.layout, kind)
                    return ValueVector(kind)
        if bits >> 16 & 255 == 0x15:
            return self.generic_type(index,None)
        return self.layout.kind(index)

    def generic_parameters(self, owner):
        l = self.layout
        idx = l.types[owner]["genericContainerIndex"]
        begin,size = l.tables[14]
        if not 0 <= idx < size//16:
            raise Gap("unproven generic type container")
        tid,arity,is_method,first = struct.unpack_from("<4i",l.raw,begin+16*idx)
        begin,size = l.tables[12]
        if tid!=owner or is_method or not 0 < arity <= 16 or not 0 <= first <= size//16-arity:
            raise Gap("invalid generic type parameters")
        names = []
        for i in range(arity):
            container,name,_,_,ordinal,_ = struct.unpack_from("<IIHHHH",l.raw,begin+16*(first+i))
            if container!=idx or ordinal!=i:
                raise Gap("generic type parameter identity mismatch")
            names.append(l.string(name))
        return first,tuple(names)

    def generic_type(self, index, closed, resolve_method=None, active=()):
        l,elf = self.layout,self.elf
        datum,bits = l.descriptor(index)
        code = bits >> 16 & 255
        generic_out=bits==0x20130002 and closed is not None
        byref_class={0x20150000:"ref",0x20150002:"out"}.get(bits)
        if bits & 0x7f000000 and not (generic_out or byref_class):
            raise Gap("unsupported modified generic operand")
        if code==0x1d:
            descriptor=elf.pointer(l.type_ptrs+8*index)
            element=self.type_pointers.get(elf.pointer(descriptor))
            if ((closed is not None or resolve_method is not None) and element is not None
                    and l.descriptor(element)[1] >> 16 & 255 in (0x13, 0x15, 0x1d, 0x1e)):
                if index in active or len(active) >= 16:
                    raise Gap("recursive or excessively nested generic array")
                kind = self.generic_type(element, closed, resolve_method, (*active, index))
                if kind in VECTOR_ELEMENTS: return kind+"[]"
                if isinstance(kind,int) and l.bits[kind]&2: return ValueVector(kind)
                if l.is_ref(kind):
                    from .layout import ReferenceVector
                    return ReferenceVector(kind)
            return self.kind(index)
        if code==0x1e and resolve_method is not None:
            return resolve_method(index)
        if code==0x13:
            if closed is None:
                raise Gap("unbound generic type parameter")
            first,names = self.generic_parameters(closed.definition)
            if not first <= datum < first+len(names) or len(names)!=len(closed.arguments):
                raise Gap("unbound generic type parameter")
            argument=closed.arguments[datum-first]
            if generic_out:
                if not isinstance(argument,int) or not l.is_ref(argument): raise Gap("unsupported generic out argument")
                return RefClass(argument,"out")
            return argument
        if code==0x15:
            if index in active or len(active)>=16: raise Gap("recursive or excessively nested generic shape")
            klass = elf.pointer(elf.pointer(l.type_ptrs+8*index))
            definition = self.type_pointers.get(elf.pointer(klass))
            if definition is None or elf.pointer(klass+16):
                raise Gap("unproven closed generic class")
            tid,bits = l.descriptor(definition)
            code=bits>>16 & 255
            if tid>=len(l.types):
                raise Gap("unregistered generic type definition")
            pair=(l.bits[tid]&3==1 and l.assembly[tid]=="mscorlib" and l.types[tid]["flags"]&7==1
                  and l.names[tid]==("System.Collections.Generic","KeyValuePair`2"))
            awaiter = async_framework_type(l, tid, "System.Runtime.CompilerServices", "TaskAwaiter`1")
            if not (code==0x12 and not l.bits[tid]&1 or code==0x11 and l.bits[tid]&1
                    and (pair or awaiter or list_enumerator(l,tid) or hashset_enumerator(l,tid) or dictionary_values_member(l,tid))):
                raise Gap("unsupported generic value type")
            n,a = elf.table(elf.pointer(klass+8),8)
            if n != len(self.generic_parameters(tid)[1]):
                raise Gap("mismatched generic class arity")
            indices = [self.type_pointers.get(elf.pointer(a+8*i)) for i in range(n)]
            if None in indices:
                raise Gap("unregistered generic class argument")
            result=ClosedReference(tid,tuple(self.generic_type(i,closed,resolve_method,(*active,index)) for i in indices))
            if awaiter:
                fields = l.types[tid]
                if fields["fieldCount"] != 1:
                    raise Gap("unsupported task awaiter record")
                field = l.fields[fields["fieldStart"]]
                if l.descriptor(field["typeIndex"])[1] & 16:
                    raise Gap("unsupported task awaiter record")
                task = self.generic_type(field["typeIndex"], result, active=(*active, index))
                if (not isinstance(task, ClosedReference) or task.arguments != result.arguments
                        or not async_framework_type(l, task.definition, "System.Threading.Tasks", "Task`1")):
                    raise Gap("unsupported task awaiter storage")
            if byref_class:
                if l.bits[tid]&1: raise Gap("unsupported by-reference generic value type")
                return RefClass(result,byref_class)
            return result
        return self.kind(index)

    def event_accessor(self,method):
        layout=self.layout
        owner,name=method["declaringType"],method["name"]
        prefix,_,event=name.partition("_")
        args=[k for k,_ in layout.parameters(method,self.kind)]
        if prefix not in ("add","remove") or not event or not method["flags"]&0x800 or len(args)!=1 or self.kind(method["returnTypeIndex"])!="void":
            raise Gap("unproven engine event accessor")
        types_start,_=layout.tables[19]
        descriptor=struct.unpack_from("<16i8HII",layout.raw,types_start+88*owner)
        start,count=descriptor[10],descriptor[19]
        events_start,size=layout.tables[3]
        if not 0<=start<=size//24-count: raise Gap("invalid registered event range")
        member=method["index"]-layout.types[owner]["methodStart"]
        matches=[]
        for index in range(start,start+count):
            label,kind,add,remove,_,_=struct.unpack_from("<5iI",layout.raw,events_start+24*index)
            if (add if prefix=="add" else remove)==member and layout.string(label)==event and self.kind(kind)==args[0]:
                matches.append(index)
        if len(matches)!=1: raise Gap("unproven engine event registration")
        return event

    def declared_property(self, method):
        layout = self.layout
        owner = method["declaringType"]
        if method["flags"] & 0x810 != 0x800 or not method["name"].startswith(("get_","set_")):
            return None
        start = layout.tables[19][0] + owner*88
        first = struct.unpack_from("<i",layout.raw,start+44)[0]
        count = struct.unpack_from("<H",layout.raw,start+66)[0]
        table,size = layout.tables[4]
        if size%20 or count and not 0 <= first <= size//20-count:
            raise Gap("invalid registered property range")
        t = layout.types[owner]
        for index in range(first,first+count):
            label,getter,setter,_,token = struct.unpack_from("<IiiII",layout.raw,table+20*index)
            if method["index"]-t["methodStart"] not in (getter,setter): continue
            if token>>24!=0x17 or any(not -1<=i<t["methodCount"] for i in (getter,setter)):
                raise Gap("invalid registered property accessors")
            name=layout.string(label)
            members=[t["methodStart"]+i if i>=0 else None for i in (getter,setter)]
            kinds=[]
            for role,mid in zip(("get","set"),members):
                if mid is None: continue
                accessor=layout.methods[mid]
                if accessor["declaringType"]!=owner or accessor["name"]!=role+"_"+name or accessor["flags"]&0x810!=0x800:
                    raise Gap("registered property and accessors disagree")
                if accessor["parameterCount"]!=int(role=="set"): return None
                ret=self.kind(accessor["returnTypeIndex"])
                if role=="set" and ret!="void" or role=="get" and ret=="void": return None
                kinds.append(ret if role=="get" else next(layout.parameters(accessor,self.kind))[0])
            if len(set(kinds))!=1: raise Gap("registered property accessor types disagree")
            return EngineProperty(name,kinds[0],*members)
        return None

    def external_field_read(self, owner, offset, size):
        """Resolve an external field read through public storage or an exact nonvirtual getter."""
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
        from .components import exact_body
        layout=self.layout
        seen=set()
        while isinstance(owner,int) and owner not in seen:
            fields=layout.field_map(owner)
            if offset in fields: break
            seen.add(owner)
            owner=self.parent(owner)
        else:
            return None
        field=fields[offset]
        engine=layout.assembly[owner].startswith("UnityEngine.")
        socket=layout.assembly[owner]=="System" and layout.names[owner]==("System.Net.Sockets","Socket")
        if field is None or field.kind is None or not (engine or socket and size==1 and field.kind=="bool"):
            return None
        if isinstance(field.kind,int) and layout.bits[field.kind]&3==1:
            return None
        scalar=layout.scalar(field.kind)
        width=8 if layout.is_ref(field.kind) else WIDTH.get(scalar)
        if width!=size or (engine and size not in (4,8)) or scalar in ("float","double"):
            return None
        original=layout.fields[field.index]
        if engine and layout.descriptor(original["typeIndex"])[1]&0x17==6 and re.fullmatch(r"[A-Za-z_]\w*",original["name"],re.ASCII):
            return field,original["name"],None,None
        register="x0" if size==8 else "w0"
        expected=[("ldrb" if size==1 else "ldr",f"{register}, [x0, #{offset:#x}]"),("ret","")]
        t=layout.types[owner]
        result=[]
        for m in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]:
            if (m["flags"]&0x857!=0x806 or m["parameterCount"] or m["genericContainerIndex"]>=0
                    or not m["name"].startswith("get_") or (socket and m["name"]!="get_Connected")):
                continue
            addr=layout.method_address(m)
            if addr not in layout.elf.extents or layout.elf.extents[addr][1]!=8:
                continue
            decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
            if [(op,s) for _,_,op,s in decoder.disasm_lite(exact_body(layout,addr),addr)]!=expected:
                continue
            prop=self.declared_property(m)
            if prop and prop.getter==m["index"] and prop.kind==field.kind:
                result.append((field,prop.name,prop.getter,addr))
        if len(result)>1 and original["name"].startswith("m_"):
            name=original["name"][2:].casefold()
            result=[entry for entry in result if entry[1].casefold()==name]
        return result[0] if len(result)==1 else None

    def engine_property(self, mid):
        """Bind a projected override to the same PropertyDef and vtable slot in Unity."""
        layout=self.layout
        method=layout.methods[mid]
        if method["flags"]&0x950!=0x840 or not method["name"].startswith(("get_","set_")): return None
        owner=method["declaringType"]
        if layout.types[owner]["genericContainerIndex"]>=0 or layout.assembly[owner].startswith("UnityEngine."): return None
        prop=self.declared_property(method)
        if prop is None: return None
        seen={owner}
        while isinstance(parent:=self.parent(owner),int):
            if parent in seen: raise Gap("cyclic engine property override")
            seen.add(parent)
            try: base=self.virtual_method(parent,method["slot"])
            except Gap: return None
            if base["name"]!=method["name"]: return None
            owner=base["declaringType"]
            if layout.assembly[owner].startswith("UnityEngine."):
                original=self.declared_property(base)
                if original and (original.name,original.kind)==(prop.name,prop.kind): return prop
                return None
            if base["flags"]&256: return None
        return None

    def parent(self,owner):
        declaration=self.layout.types[owner]
        index = declaration["parentTypeIndex"]
        if index<0:
            return None
        arguments=self.generic_parameters(owner)[1] if declaration.get("genericContainerIndex",-1)>=0 else ()
        return self.generic_type(index,ClosedReference(owner,arguments))

    def unity_script(self, owner):
        return self.unity_ancestor(owner, {"MonoBehaviour", "ScriptableObject"})

    def unity_component(self, owner):
        return self.unity_ancestor(owner, {"Component"})

    def unity_ancestor(self, owner, names):
        seen = set()
        while isinstance(owner, int) and owner not in seen:
            namespace, name = self.layout.names[owner]
            if self.layout.assembly[owner] == "UnityEngine.CoreModule" and namespace == "UnityEngine" and name in names:
                return True
            seen.add(owner)
            owner = self.parent(owner)
            if isinstance(owner, ClosedReference):
                owner = owner.definition
        return False

    def method_class(self, spec):
        mid,cls,_ = self.specification(spec)
        tid = self.layout.methods[mid]["declaringType"]
        if cls<0:
            return tid
        args = self.instance_arguments(cls)
        if len(self.generic_parameters(tid)[1])!=len(args):
            raise Gap("unbound MethodInfo declaring class")
        return ClosedReference(tid,args)

    def context_operand(self, closed, index):
        if not isinstance(closed,ClosedReference) or index<0:
            raise Gap("unbound runtime generic context")
        tid = closed.definition
        tag,type_idx=self.context_entry(tid,int(self.layout.types[tid]["token"],16),index)
        if tag==3:
            mid,owner_args,method_args = self.specification(type_idx)
            return "contextMethod",(type_idx,mid,self.instance_arguments(owner_args,closed),self.instance_arguments(method_args,closed))
        return self.context_type(tag,type_idx,lambda value:self.generic_type(value,closed))

    def method_operand(self, method, arguments, index):
        from .player_calls import method_type
        resolve=lambda i:method_type(self.layout,method,arguments,i,self)
        tag,idx=self.context_entry(method["declaringType"],int(method["token"],16),index)
        if tag==3:
            mid,owner_args,method_args=self.specification(idx)
            return "method",(idx,mid,self.instance_arguments(owner_args,resolve=resolve),
                             self.instance_arguments(method_args,resolve=resolve))
        return self.context_type(tag,idx,resolve)

    def context_type(self, tag, operand, resolve):
        if tag==5:
            type_index, word=operand
            method=(word&0x1fffffff)>>1
            if word>>29!=3 or not word&1 or method>=len(self.layout.methods):
                raise Gap("unproven constrained method declaration")
            return "constrainedMethod",(resolve(type_index),method)
        return ("typeHandle" if tag==1 else "class"),resolve(operand)

    def context_entry(self, tid, token, index):
        l,elf=self.layout,self.elf
        module = l.module_addresses[l.module[tid]]
        n,a = elf.table(module+0x40,12)
        count,items = elf.table(module+0x50,16)
        raw = elf.offset(a,12*n)
        matches = [(start,length) for tok,start,length in struct.iter_unpack("<Iii",elf.data[raw:raw+12*n]) if tok==token]
        if len(matches)!=1:
            raise Gap("missing type token in module RGCTX range table")
        start,length = matches[0]
        if not 0<=index<length or not 0<=start<=count-length:
            raise Gap("runtime context index out of range")
        row = items+16*(start+index)
        tag = elf.u64(row)
        if tag not in (1,2,3,5):
            raise Gap("unsupported runtime generic context entry")
        ptr = elf.pointer(row+8)
        if tag==5:
            return tag,struct.unpack_from("<II",elf.data,elf.offset(ptr,8))
        type_idx = struct.unpack_from("<I",elf.data,elf.offset(ptr,4))[0]
        return tag,type_idx

    @cached_property
    def nongeneric_children(self):
        """Original direct descendants of each nongeneric reference class."""
        children={}
        for type_def in self.layout.types:
            index=type_def["parentTypeIndex"]
            if index>=0:
                definition,flags=self.layout.descriptor(index)
                if flags>>16&255==0x12: children.setdefault(definition,[]).append(type_def["index"])
        return children

    @cached_property
    def generic_base_children(self):
        children={}
        for declaration in self.layout.types:
            index=declaration["parentTypeIndex"]
            if index<0 or self.layout.descriptor(index)[1]>>16&255!=0x15: continue
            klass=self.elf.pointer(self.elf.pointer(self.layout.type_ptrs+8*index))
            registered=self.type_pointers.get(self.elf.pointer(klass))
            if registered is None or self.elf.pointer(klass+16): raise Gap("unregistered generic base definition")
            base,flags=self.layout.descriptor(registered)
            if flags>>16&255!=0x12 or base>=len(self.layout.types): raise Gap("invalid generic reference base")
            children.setdefault(base,[]).append(declaration["index"])
        return children

    def single_engine_target(self,owner,mid):
        """Prove that every original concrete descendant uses the same engine MethodDef."""
        method=self.layout.methods[mid]
        try:
            return self.virtual_method(owner,method["slot"])==method and bool(self.projected_virtual(owner,method,{mid}))
        except Gap:
            return False

    def exact_virtual_receivers(self,method,owners,allowed):
        """Find selected runtime classes whose exact vtable target is present in the Player."""
        from .player_calls import accepts
        layout=self.layout
        root=method["declaringType"]
        required=(self.kind(method["returnTypeIndex"]),tuple(k for k,_ in layout.parameters(method,self.kind)))
        found={}
        for tid in sorted(owners):
            t=layout.types[tid]
            if t["flags"]&(0x20|0x80) or t["genericContainerIndex"]>=0 or not layout.is_ref(tid) or not accepts(layout,tid,root):
                continue
            try:
                actual=self.virtual_method(tid,method["slot"])
            except Gap:
                continue
            if (actual["index"] in allowed and actual["name"]==method["name"] and actual["flags"]&0x450==0x40
                    and actual["genericContainerIndex"]<0 and layout.method_address(actual) and
                    required==(self.kind(actual["returnTypeIndex"]),tuple(k for k,_ in layout.parameters(actual,self.kind)))):
                found[tid]=actual["index"]
        return found

    def projected_virtual(self,owner,method,allowed):
        """Return all possible concrete targets only when the managed projection includes them."""
        pending=[owner]
        seen=set()
        result={}
        def signature(m):
            return self.kind(m["returnTypeIndex"]),tuple(k for k,_ in self.layout.parameters(m,self.kind))
        required=signature(method)
        while pending:
            tid=pending.pop()
            if tid in seen: return {}
            seen.add(tid)
            pending.extend(self.nongeneric_children.get(tid,()))
            generic=self.layout.types[tid]["genericContainerIndex"]>=0
            if generic: pending.extend(self.generic_base_children.get(tid,()))
            if self.layout.types[tid]["flags"]&128: continue
            target=self.virtual_method(tid,method["slot"])
            if generic and self.layout.types[target["declaringType"]]["genericContainerIndex"]>=0: return {}
            if (target["index"] not in allowed or target["name"]!=method["name"] or
                    target["flags"]&0x450!=0x40 or signature(target)!=required): return {}
            result[tid]=target["index"]
        return result

    def virtual_word(self, owner, slot):
        l = self.layout
        start,_ = l.tables[19]
        row = struct.unpack_from("<16i8HII",l.raw,start+88*owner)
        first,size = l.tables[17]
        if not 0<=slot<row[21] or not 0<=row[14]+slot<size//4:
            raise Gap("virtual method slot outside metadata vtable")
        return struct.unpack_from("<I",l.raw,first+4*(row[14]+slot))[0]

    def virtual_method(self, owner, slot, ancestors=(), *, constant_closed_base=False):
        l = self.layout
        if owner in ancestors: raise Gap("cyclic virtual method ancestry")
        word = self.virtual_word(owner, slot)
        if word==1 and l.types[owner]["flags"]&128:
            t=l.types[owner]
            abstract=[m for m in l.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]
                      if m["slot"]==slot and m["flags"]&0x440==0x440 and not l.method_address(m)]
            if len(abstract)==1: return abstract[0]
            parent=self.parent(owner)
            if not abstract and isinstance(parent,int) and l.types[parent]["flags"]&128:
                inherited=self.virtual_method(parent,slot,(*ancestors,owner))
                if inherited["flags"]&0x440==0x440: return inherited
        index = (word & 0x1fffffff)>>1
        if constant_closed_base and word>>29==6 and word&1 and l.types[owner]["genericContainerIndex"]<0:
            mid,instance,arguments=self.specification(index)
            method=l.methods[mid]
            parent=self.parent(owner)
            if (arguments==-1 and instance>=0 and method["slot"]==slot and isinstance(parent,ClosedReference)
                    and parent==ClosedReference(method["declaringType"],self.instance_arguments(instance))):
                from .player_specializations import registered_constant_virtual
                registered_constant_virtual(self,method)
                return method
        if word>>29!=3 or not word & 1 or not 0<=index<len(l.methods) or l.methods[index]["slot"]!=slot:
            raise Gap("unproven virtual method identity")
        return l.methods[index]

    def specification(self, spec):
        count, items = self.elf.table(self.layout.meta_reg + 0x40, 12)
        if not 0 <= spec < count:
            raise Gap("invalid MethodSpec")
        at = self.elf.offset(items + 12*spec, 12)
        method, cls, args = struct.unpack_from("<iii", self.elf.data, at)
        if not 0 <= method < len(self.layout.methods):
            raise Gap("invalid shared method definition")
        return method, cls, args

    @cached_property
    def bodies(self):
        result = {}
        for spec, target in self.generic_addresses.items():
            if target:
                result.setdefault(target, []).append((spec, self.specification(spec)))
        return result

    @cached_property
    def method_addresses(self):
        result = {}
        for address,rows in self.bodies.items():
            for _,(method,_,_) in rows:
                result.setdefault(method,set()).add(address)
        return result

    def implementations(self, method):
        return sorted(self.method_addresses.get(method,()))

    @cached_property
    def shared_enum_types(self):
        layout=self.layout
        names={"SByteEnum":"sbyte","ByteEnum":"byte","Int16Enum":"short","UInt16Enum":"ushort",
               "Int32Enum":"int","UInt32Enum":"uint","Int64Enum":"long","UInt64Enum":"ulong"}
        result={}
        for definition in range(len(layout.types)):
            namespace,name=layout.names[definition]
            if namespace!="System" or name not in names or layout.assembly[definition]!="mscorlib": continue
            if layout.bits[definition]&3!=3 or layout.scalar(definition)!=names[name]: continue
            scalar=names[name]
            if scalar in result: raise Gap("ambiguous registered canonical enum")
            result[scalar]=definition
        return result

    def canonical_arguments(self,arguments):
        def canonical(kind):
            if self.layout.is_ref(kind): return "object"
            if isinstance(kind,ClosedReference):
                return ClosedReference(kind.definition,tuple(canonical(argument) for argument in kind.arguments))
            if isinstance(kind,int) and self.layout.bits[kind]&3==3:
                return self.shared_enum_types.get(self.layout.scalar(kind),kind)
            return kind
        return tuple(canonical(kind) for kind in arguments)

    def generic_call(self, spec, target):
        method, cls, args = self.specification(spec)
        owner_arguments = self.instance_arguments(cls)
        instance = self.instance_arguments(args)
        if self.generic_addresses.get(spec) != target:
            # IL2CPP omits concrete pointer entries for reference instantiations
            # whose code is the registered System.Object canonical instantiation.
            if spec in self.generic_addresses:
                raise Gap("concrete MethodSpec has a different native pointer")
            if not any(m == method and self.instance_arguments(c) == self.canonical_arguments(owner_arguments)
                       and self.instance_arguments(a) == self.canonical_arguments(instance)
                       for _, (m, c, a) in self.bodies.get(target, ())):
                raise Gap("no registered canonical body for this MethodSpec")
        return self.layout.methods[method], owner_arguments, instance

    def interfaces(self, owner):
        definition=owner.definition if isinstance(owner,ClosedReference) else owner
        t = self.layout.types[definition]
        off,size = self.layout.tables[16]
        first,count = t["interfacesStart"],t["interfacesCount"]
        if not count:
            return ()
        if not 0 <= first <= size//4-count:
            raise Gap("invalid interface range")
        indexes=(struct.unpack_from("<i",self.layout.raw,off+4*i)[0] for i in range(first,first+count))
        if t.get("genericContainerIndex",-1)>=0:
            context=owner if isinstance(owner,ClosedReference) else ClosedReference(owner,self.generic_parameters(owner)[1])
            return tuple(self.generic_type(index,context) for index in indexes)
        return tuple(self.kind(index) for index in indexes)

    def comparer_methods(self, owner, iface, selected):
        if (not isinstance(owner,int) or not isinstance(iface,ClosedReference) or len(iface.arguments)!=1
                or self.layout.assembly[iface.definition]!="mscorlib"
                or self.layout.names[iface.definition]!=("System.Collections.Generic","IEqualityComparer`1")
                or iface not in self.interfaces(owner)): return ()
        layout=self.layout
        element,=iface.arguments
        signatures={"Equals":((element,element),"bool"),"GetHashCode":((element,),"int")}
        definition=layout.types[iface.definition]
        methods=[]
        for declaration in layout.methods[definition["methodStart"]:definition["methodStart"]+definition["methodCount"]]:
            target=layout.methods[self.interface_target(owner,iface,declaration["slot"])]
            signature=(tuple(k for k,_ in layout.parameters(target,self.kind)),self.kind(target["returnTypeIndex"]))
            if (target["index"] not in selected or target["flags"]&0x17!=6 or target["name"]!=declaration["name"]
                    or signatures.pop(target["name"],None)!=signature): return ()
            methods.append(target["index"])
        return tuple(methods) if not signatures else ()

    def interface_entry(self, owner, iface, slot):
        l = self.layout
        start,_ = l.tables[19]
        tid=owner.definition if isinstance(owner,ClosedReference) else owner
        row = struct.unpack_from("<16i8HII",l.raw,start+88*tid)
        offset, size = l.tables[18]
        if not 0 <= row[15] <= size//8-row[23]:
            raise Gap("invalid interface-offset range")
        offsets = []
        for n in range(row[15], row[15]+row[23]):
            idx, displacement = struct.unpack_from("<ii", l.raw, offset+8*n)
            data, flags = l.descriptor(idx)
            code=flags >> 16 & 255
            if code==0x15 and isinstance(iface,ClosedReference):
                matches=(self.generic_type(idx,owner) if isinstance(owner,ClosedReference) else self.kind(idx))==iface
            else: matches=code==0x12 and data==iface
            if matches:
                offsets.append(displacement)
        if len(offsets)!=1 or not 0 <= offsets[0]+slot < row[21]:
            raise Gap("invalid interface dispatch slot")
        index = row[14]+offsets[0]+slot
        offset,size = l.tables[17]
        if not 0 <= index < size//4:
            raise Gap("vtable range exceeds metadata")
        return struct.unpack_from("<I",l.raw,offset+index*4)[0]

    def closed_interface_target(self, owner, iface, slot):
        """Inflate the declaring class of the implementation in this receiver's interface vtable."""
        word=self.interface_entry(owner,iface,slot)
        index=(word & 0x1fffffff)>>1
        if word&1==0 or word>>29 not in (3,6): raise Gap("unproven inflated interface slot")
        closed=None
        if word>>29==6:
            index,cls,method_args=self.specification(index)
            if cls<0 or method_args>=0: raise Gap("unsupported inflated interface MethodSpec")
            closed=ClosedReference(self.layout.methods[index]["declaringType"],self.instance_arguments(cls,owner))
        method=self.layout.methods[index]
        current=owner
        seen=set()
        while isinstance(current,ClosedReference) and current not in seen:
            if method["declaringType"]==current.definition and (closed is None or closed==current):
                return method,current
            seen.add(current)
            base=self.layout.types[current.definition]["parentTypeIndex"]
            if base<0: break
            current=self.generic_type(base,current)
        raise Gap("inflated interface slot does not name a method on the receiver")

    def interface_target(self, owner, iface, slot, *, closed_bases=False):
        l=self.layout
        word=self.interface_entry(owner,iface,slot)
        index=(word & 0x1fffffff)>>1
        if word>>29==6 and word&1 and closed_bases:
            method,_,args=self.specification(index)
            closed=self.method_class(index)
            if not isinstance(closed,ClosedReference) or args>=0:
                raise Gap("interface MethodSpec does not identify a closed declaring class")
            current=owner
            visited=set()
            while isinstance(current,(int,ClosedReference)) and current not in visited:
                if current==closed:
                    for address in self.implementations(method):
                        try: self.generic_call(index,address)
                        except Gap: continue
                        return method
                    break
                visited.add(current)
                context=current if isinstance(current,ClosedReference) else ClosedReference(current,())
                parent=l.types[context.definition]["parentTypeIndex"]
                if parent<0: break
                current=self.generic_type(parent,context)
            raise Gap("interface MethodSpec differs from the registered generic base")
        if word>>29 != 3 or not word & 1:
            raise Gap("unproven interface MethodDef slot")
        return index

    def enum_members(self, owner):
        layout = self.layout
        t = layout.types[owner]
        scalar = layout.scalar(owner)
        fmt = {"byte":"<B","sbyte":"<b","short":"<h","ushort":"<H","int":"<i","uint":"<I",
               "long":"<q","ulong":"<Q"}.get(scalar)
        if not fmt or t["methodCount"]:
            raise Gap("unsupported enum constant representation")
        off,size = layout.tables[7]
        defaults = {i:(kind,value) for i,kind,value in struct.iter_unpack("<iii",layout.raw[off:off+size])
                    if t["fieldStart"]<=i<t["fieldStart"]+t["fieldCount"]}
        heap,available = layout.tables[8]
        result = []
        for idx in range(t["fieldStart"],t["fieldStart"]+t["fieldCount"]):
            f = layout.fields[idx]
            if f["name"]=="value__":
                continue
            kind,value = defaults.get(idx,(-1,-1))
            required=1 if scalar in ("int","uint") else struct.calcsize(fmt)
            if (value<0 or value+required>available or layout.kind(kind)!=scalar
                    or layout.kind(f["typeIndex"])!=owner or layout.descriptor(f["typeIndex"])[1]&0x50!=0x50):
                raise Gap("unproven enum literal")
            decoded=(compressed_integer(layout.raw,heap+value,heap+available,scalar=="int") if scalar in ("int","uint")
                     else struct.unpack_from(fmt,layout.raw,heap+value)[0])
            result.append((f["name"],decoded))
        return scalar,result

    def thread_static_accessor(self, address):
        """Recognize the class-to-thread-static slot helper and its native TLS lookup."""
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
        from .components import exact_body, immediate
        from .player_eh import plt_name

        if self.elf.extents.get(address, (0, 0))[1] != 8:
            return False
        decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        thunk = [(op, args) for _, _, op, args in decoder.disasm_lite(exact_body(self.layout, address), address)]
        if len(thunk) != 2 or thunk[0] != ("ldr", "w0, [x0, #0x110]") or thunk[1][0] != "b":
            return False
        target = immediate(thunk[1][1])
        if self.elf.extents.get(target, (0, 0))[1] != 48:
            return False
        ops = [(op, args) for _, _, op, args in decoder.disasm_lite(exact_body(self.layout, target), target)]
        if (len(ops) != 12 or ops[0] != ("stp", "x19, x30, [sp, #-0x10]!")
                or ops[1][0] != "adrp" or not re.fullmatch(r"x8, #0x[0-9a-f]+", ops[1][1])
                or ops[2][0] != "ldr" or not re.fullmatch(r"x8, \[x8(?:, #(?:0x)?[0-9a-f]+)?\]", ops[2][1])
                or ops[3:6] != [("mov", "w19, w0"), ("ldr", "w8, [x8]"), ("mov", "w0, w8")]
                or ops[6][0] != "bl" or ops[7:] != [
                    ("ldr", "x8, [x0, #0x10]"), ("ldr", "x8, [x8, #0x60]"),
                    ("ldr", "x0, [x8, w19, sxtw #3]"), ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""),
                ]):
            return False
        try:
            return plt_name(self.elf, decoder, immediate(ops[6][1])) == "pthread_getspecific"
        except (ValueError, IndexError):
            return False

    def thread_static_fields(self, owner):
        layout = self.layout
        declared = layout.types[owner]
        if declared["genericContainerIndex"] >= 0:
            return {}
        table = self.elf.pointer(layout.offset_ptrs + 8 * owner)
        if not table:
            return {}
        fields = {}
        for index in range(declared["fieldCount"]):
            field = layout.fields[declared["fieldStart"] + index]
            _, attributes = layout.descriptor(field["typeIndex"])
            raw = struct.unpack_from("<I", self.elf.data, self.elf.offset(table + index * 4, 4))[0]
            offset = raw & 0x7fffffff
            if not raw & 0x80000000 or offset % 4 or attributes & 0x70 != 0x10:
                continue
            try:
                kind = self.kind(field["typeIndex"])
            except Gap:
                continue
            if kind in ("int", "uint"):
                member = Field(field["index"], owner, field["name"], kind, offset)
                fields[offset] = member if offset not in fields else None
        return fields

    def static_fields(self, owner):
        l = self.layout
        t = l.types[owner]
        table = self.elf.pointer(l.offset_ptrs + 8*owner)
        if not table:
            return {}
        result = {}
        for n in range(t["fieldCount"]):
            f = l.fields[t["fieldStart"] + n]
            _, flags = l.descriptor(f["typeIndex"])
            if not flags & 16 or flags & 64:
                continue
            off = struct.unpack_from("<i", self.elf.data, self.elf.offset(table + n*4, 4))[0]
            if off < 0:
                continue
            try:
                kind = l.kind(f["typeIndex"])
            except Gap:
                kind = None
            field = Field(f["index"], owner, f["name"], kind, off)
            result[off] = field if off not in result else None
        return result

    def inflated_static_fields(self, closed):
        """v29 normal static storage has no base prefix and uses natural field alignment."""
        l = self.layout
        owner = closed.definition
        t = l.types[owner]
        table = self.elf.pointer(l.offset_ptrs+8*owner)
        if not table or t["flags"] & 0x18 == 0x10:
            raise Gap("unproven inflated static field table")
        result = {}
        cursor = 0
        for n in range(t["fieldCount"]):
            f = l.fields[t["fieldStart"]+n]
            _, flags = l.descriptor(f["typeIndex"])
            if not flags & 16 or flags & 64:
                continue
            offset = struct.unpack_from("<i",self.elf.data,self.elf.offset(table+4*n,4))[0]
            if offset < 0:
                raise Gap("unsupported thread-static generic layout")
            kind = self.generic_type(f["typeIndex"],closed)
            width = 8 if l.is_ref(kind) else WIDTH.get(kind)
            if not width or width>8:
                raise Gap("unsupported inflated static aggregate")
            cursor = (cursor+width-1) & -width
            if offset not in (0,cursor):
                raise Gap("generic field vector conflicts with inflated layout")
            result[cursor] = Field(f["index"],owner,f["name"],kind,cursor)
            cursor += width
        return result
