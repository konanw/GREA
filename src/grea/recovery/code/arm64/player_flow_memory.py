"""Field resolution, loads, matrix elements and stores of a Player method.

Mixin of ``player_flow.PlayerFlow``; its methods share the state of one call.
"""

import json
import re

from .components import cs_name, framework_type, immediate, qualified, storage_name
from .global_memory import string_literal
from .layout import ClosedReference, Field, Gap, MATRIX_TYPES, OutStruct, ReferenceVector, VECTOR_TYPES, ValueVector, WIDTH, task_awaiter
from .lowering import reg_key, reg_width
from .player_calls import Operand, as_value, integer_register_field, number, packed_color32


MEMORY = re.compile(r"([wxqsd]\d+|[wx]zr), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]")


def vector_slot(layout,kind,offset,size):
    if offset<32: return None
    if isinstance(kind,ReferenceVector): element=kind.element
    elif kind in VECTOR_TYPES: element=kind[:-2]
    else: return None
    width=8 if layout.is_ref(element) else WIDTH[element]
    if width!=size or (offset-32)%width: return None
    return element,(offset-32)//width


class FlowMemory:
    def get_field(self, container, offset):
        static = container.kind in ("static", "threadStatic")
        instance = container.data if static else container.kind
        owner = instance.definition if isinstance(instance,ClosedReference) else instance
        if static:
            self.include_reference(instance)
        if owner not in self.owners:
            if (not static and isinstance(instance, int) and self.layout.is_ref(instance)
                    and self.layout.assembly[instance].startswith("UnityEngine.")):
                field = self.layout.field_map(instance).get(offset)
                if field is not None and field.kind is not None:
                    source = self.layout.fields[field.index]
                    access = self.layout.descriptor(source["typeIndex"])[1]
                    if access & 0x37 == 6 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", source["name"]):
                        self.include_reference(field.kind)
                        return field, f"{container.text}.{storage_name(source['name'])}"
            raise Gap("managed field owner outside projection")
        if container.kind == "threadStatic":
            fields = self.registration.thread_static_fields(owner)
        elif static and isinstance(instance,ClosedReference):
            fields = self.registration.inflated_static_fields(instance)
        elif isinstance(instance,ClosedReference):
            from .player_generic_constructors import reference_fields, registered_base_field
            if (declaring := registered_base_field(self.registration, instance, offset)) is not None:
                receiver = Operand(declaring, f"(({qualified(self.layout, declaring)}){container.text})")
                return self.get_field(receiver, offset)
            source=reference_fields(self.registration,instance,through=offset).get(offset)
            if not source: raise Gap("unbound closed generic instance field")
            member,kind,declaring=source
            self.include_reference(kind)
            fields={offset:Field(member["index"],declaring,member["name"],kind,offset)}
        else:
            fields = self.registration.static_fields(owner) if static else self.layout.field_map(owner)
        declaring=instance
        engine_base_field=False
        if not static and isinstance(instance,int) and self.layout.is_ref(instance):
            seen={owner}
            while offset not in fields:
                parent=self.registration.parent(owner)
                if isinstance(parent,ClosedReference) and parent.definition in self.owners and not framework_type(self.layout,parent.definition):
                    return self.get_field(Operand(parent,f"(({qualified(self.layout,parent)}){container.text})"),offset)
                if (owner==instance and isinstance(parent,int) and container.text=="this"
                        and self.method["declaringType"]==instance and self.layout.assembly[parent].startswith("UnityEngine.")):
                    base_fields=self.layout.field_map(parent)
                    member=base_fields.get(offset)
                    if member:
                        original=self.layout.fields[member.index]
                        access=self.layout.descriptor(original["typeIndex"])[1]&7
                        if access in (4,5,6) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",original["name"]):
                            declaring,fields=parent,base_fields
                            engine_base_field=True
                            break
                if (not isinstance(parent,int) or parent in seen or parent not in self.owners
                        or framework_type(self.layout,parent) or self.layout.types[parent]["genericContainerIndex"]>=0):
                    break
                seen.add(parent)
                declaring=owner=parent
                fields=self.layout.field_map(owner)
        field = fields.get(offset)
        if field and field.kind is None:
            context = instance if isinstance(instance,ClosedReference) else ClosedReference(owner,())
            kind = self.registration.generic_type(self.layout.fields[field.index]["typeIndex"],context)
            self.include_reference(kind)
            field = Field(field.index,field.owner,field.name,kind,field.offset)
        if not field or field.kind is None:
            raise Gap(f"unresolved field on TypeDef {owner} at {offset:#x}")
        if isinstance(field.kind,int) and self.layout.types[field.kind]["flags"] & 32:
            self.include_reference(field.kind)
        if isinstance(field.kind,int) and self.layout.bits[field.kind]&2 and not framework_type(self.layout,field.kind):
            self.owners.add(field.kind)
        if isinstance(field.kind,int) and field.kind not in self.owners and not framework_type(self.layout,field.kind):
            raise Gap(f"field type outside projection: TypeDef {field.kind}")
        label = qualified(self.layout,instance) if static else container.text
        if engine_base_field:
            label="base"
        elif declaring!=instance:
            label=f"(({qualified(self.layout,declaring)}){label})"
        return field, label + "." + storage_name(self.layout.fields[field.index]["name"])

    def matrix_element(self, address):
        array=address.text+".Item1"
        index=address.text+".Item2"
        self.lines.append(f"if ({index} >= (ulong){array}.LongLength) throw new global::System.IndexOutOfRangeException();")
        columns=self.local("ulong",f"(ulong){array}.GetLongLength(1)").text
        return (f"{array}[{array}.GetLowerBound(0) + (int)({index} / {columns}), "
                f"{array}.GetLowerBound(1) + (int)({index} % {columns})]")

    def loaded(self, base, offset, dest, size):
        if base.kind == "threadStackGuard" and self.pc in base.data[:2] and offset == 0x28 and size == 8:
            return Operand("stackGuard", data=base.data)
        if base.kind == "stack":
            return self.stack_load(base.data + offset, size, dest)
        if base.kind == "propertyAddress":
            owner, start = base.data
            return self.loaded(Operand(owner, base.text), start + offset, dest, size)
        if base.kind=="static" and size==4 and dest.startswith("w"):
            previous=self.ins.get(self.pc-4)
            load=MEMORY.fullmatch(previous[1]) if previous and previous[0]=="ldr" else None
            pair=self.regs.get(reg_key(load[1])) if load else None
            if pair and pair.kind=="floatVectorPrefix" and pair.data==(base.data,offset-8) and self.read(load[2])==base:
                return self.local("float",pair.text+".z")
        if base.kind=="listFieldAddress":
            closed,start=base.data
            return self.loaded(Operand(closed,base.text),start+offset,dest,size)
        if base.kind=="enumElement" and (offset,size)==(32,4):
            return self.local(base.data,base.text+".Item1["+base.text+".Item2]")
        if base.kind=="arrayLengthAddress" and offset==0 and size in (4,8) and dest.startswith(("w","x")):
            return self.loaded(Operand(base.data,base.text),24,dest,size)
        if isinstance(base.kind,ValueVector) and offset==24 and size in (4,8):
            return self.local("int" if size==4 else "long",base.text+(".Length" if size==4 else ".LongLength"))
        if base.kind in MATRIX_TYPES and (offset,size)==(16,8) and dest.startswith("x"):
            return Operand("matrixBounds",base.text,data=base.kind)
        if base.kind=="matrixBounds" and offset in (0,16) and size in (4,8) and dest.startswith(("x","w")):
            kind="uint" if size==4 else "ulong"
            return self.local(kind,f"({kind}){base.text}.GetLongLength({offset//16})")
        if base.kind=="matrixElement" and (offset,size)==(32,4):
            return self.local("int",self.matrix_element(base))
        slot=vector_slot(self.layout,base.kind,offset,size)
        if slot is not None:
            element,index=slot
            return self.local(element,f"{base.text}[{index}]")
        if base.kind=="fieldAddress":
            owner,kind,member=base.data
            if offset or size == 8 and kind in ("int", "uint", "float") or size == 16 and dest.startswith("q"):
                fields = [field for field in self.layout.field_map(owner).values()
                          if field and field.kind == kind
                          and storage_name(self.layout.fields[field.index]["name"]) == member]
                if len(fields) != 1:
                    raise Gap("relative field address has no unique registered field")
                return self.loaded(Operand(owner, base.text), fields[0].offset + offset, dest, size)
            return self.loaded(Operand("managedAddress",base.text+"."+member,kind),offset,dest,size)
        l = self.layout
        if size == 8 and dest.startswith("x") and (base.kind == "static" or isinstance(base.kind, int)) and hasattr(self, "owners"):
            from .player_aggregates import integer_pair_field_lane
            if (lane := integer_pair_field_lane(self, base, offset)):
                return self.local(*lane)
        if base.kind=="static" and size==4 and dest.startswith("s"):
            from .player_aggregates import static_float_lane
            lane=static_float_lane(self,base.data,offset)
            if lane is not None: return lane
        if size==4 and dest.startswith("s"):
            from .player_aggregates import managed_float_lane
            lane=managed_float_lane(self,base,offset)
            if lane: return self.local("float",lane)
        if base.kind=="string" and (offset,size)==(0,8):
            return Operand("objectVtable",base.text,data=self.registration.system_string)
        if base.kind=="string" and size==4 and offset==self.registration.string_length_offset:
            return self.local("int",base.text+".Length")
        if size==8 and offset in (0x18,0x28,0x40) and (mid:=self.registration.delegate_invoke(base.kind)) is not None:
            part={0x18:"delegateCode",0x28:"delegateInfo",0x40:"delegateReceiver"}[offset]
            return Operand(part,base.text,(base.kind,mid))
        if base.kind=="literalAddress" and (offset,size)==(0,8) and dest.startswith("x"):
            return Operand("string",base.text)
        if isinstance(base.kind,ClosedReference) and base.kind.definition in self.owners and (offset,size)==(0,8) and not framework_type(l,base.kind.definition):
            if l.types[base.kind.definition]["flags"]&32: return Operand("interfaceVtable",data=base)
            return Operand("closedVtable",base.text,data=base.kind)
        if isinstance(base.kind,ClosedReference) and framework_type(l,base.kind.definition):
            collection=self.layout.names[base.kind.definition]
            if (self.layout.assembly[base.kind.definition] == "System.Core" and size == 4
                    and collection == ("System.Collections.Generic", "HashSet`1")):
                from .player_collections import hashset_count
                mid, spec, target = hashset_count(self, base.kind, offset)
                self.calls.append(dict(pc=self.pc, method=mid, methodSpec=spec, target=target, inlined=True))
                return self.local("int", base.text + ".Count")
            if (self.layout.assembly[base.kind.definition]=="mscorlib" and size==4 and
                    (collection==("System.Collections.Generic","List`1") and not self.registration.list_storage(base.kind)
                     or collection==("System.Collections.Generic","Queue`1") and offset==0x20)):
                from .player_collections import count_getter
                mid,spec,target=count_getter(self,base.kind,offset)
                self.calls.append(dict(pc=self.pc,method=mid,methodSpec=spec,target=target,inlined=True))
                return self.local("int",base.text+".Count")
            from .player_collections import storage_access
            kind,field=storage_access(self,base,offset,size)
            return self.local(kind,f"({qualified(l,kind)}){field}.GetValue({base.text})")
        if base.kind=="contextMethod" and (offset,size)==(8,8):
            return Operand("contextCode",data=base.data)
        if base.kind == "page":
            addr = base.data+offset
            if size == 8 and dest.startswith("x"):
                if addr in self.guards:
                    return self.loaded(Operand("slot", data=l.globals.direct_slot(addr)), 0, dest, size)
                if addr in l.elf.relocations:
                    try:
                        return Operand("slot", data=self.registration.slot(addr))
                    except Gap:
                        target = l.globals.pointer(addr)
                        if target is None or l.elf.scalar_data(target, 1) is None:
                            raise
                        return Operand("page", data=target)
            if size == 1 and l.elf.zero_byte(addr):
                return Operand("flag",data=addr,width=32)
            value = l.elf.scalar_data(addr, size) if hasattr(l.elf, "scalar_data") else l.elf.constant(addr, size)
            if value is not None:
                return number(value,size*8)
        if base.kind == "slot" and size == 8 and not offset:
            slot, tag, idx = base.data
            if slot not in self.guards:
                raise Gap("metadata slot was not initialized on this path")
            if tag == 1:
                return Operand("class",data=self.registration.kind(idx))
            if tag == 2:
                return Operand("typeHandle",data=self.registration.kind(idx))
            if tag == 3:
                if not 0<=idx<len(l.methods) or not l.method_address(l.methods[idx]):
                    raise Gap("unresolved registered MethodDef metadata")
                return Operand("methodDef",data=idx)
            if tag == 4:
                return Operand("fieldBlob",data=base.data)
            if tag == 5:
                return Operand("string",json.dumps(string_literal(l, idx)))
            if tag == 6:
                return Operand("spec",data=idx)
            raise Gap("unsupported metadata usage " + str(tag))
        if base.kind=="spec" and (offset,size)==(0x20,8):
            return Operand("class",data=self.registration.method_class(base.data))
        if base.kind=="specializedInfo" and base.data==self.spec and self.closed_instance and (offset,size)==(0x20,8):
            return Operand("class",data=self.closed_instance)
        if base.kind=="class" and self.closed_instance and base.data==self.closed_instance and (offset,size)==(0xc0,8):
            return Operand("specializedClassContext",data=self.spec)
        if base.kind=="specializedClassContext" and base.data==self.spec and size==8 and offset%8==0:
            from .player_specializations import child_context
            tag,entry=self.registration.context_operand(self.closed_instance,offset//8)
            if tag=="contextMethod":
                key=child_context(self.spec,offset//8)
                if key in self.shared: return Operand("specializedInfo",data=key)
                candidate=l.methods[entry[1]]
                owner=candidate["declaringType"]
                declaring=ClosedReference(owner,entry[2]) if entry[2] else None
                if (l.assembly[owner]=="mscorlib" or declaring and not entry[3] and
                        (candidate["name"]=="Invoke" and self.registration.delegate_invoke(declaring)==entry[1] or
                         candidate["name"]==".ctor" and (self.registration.delegate_invoke(declaring) is not None or
                                                         not candidate["parameterCount"] and entry[1] in self.allowed))):
                    return Operand("frameworkInfo",data=entry)
                raise Gap("missing selected class-context specialization")
            return Operand(tag,data=entry)
        if base.kind=="spec" and (offset,size)==(0x38,8):
            mid,owner,arguments=self.registration.specification(base.data)
            method=l.methods[mid]
            tid=method["declaringType"]
            args=self.registration.instance_arguments(arguments)
            if (owner<0 and len(args)==1 and l.assembly[tid]=="mscorlib" and l.names[tid]==("System","Array")
                    and method["name"]=="Empty" and method["flags"]&0x17==0x16 and not method["parameterCount"]):
                tag,closed=self.registration.method_operand(method,args,0)
                if tag=="class" and self.registration.empty_array_element(closed)==args[0]:
                    return Operand("emptyArrayContext",data=closed)
        if base.kind=="emptyArrayContext" and (offset,size)==(0,8): return Operand("class",data=base.data)
        if base.kind=="specializedInfo" and (offset,size)==(0x38,8) and base.data==self.spec:
            return Operand("methodContext",data=self.spec)
        if base.kind=="methodContext" and size==8 and offset%8==0:
            slot=offset//8
            tag,entry=self.registration.method_operand(self.method,self.generic_arguments,slot)
            if tag=="method":
                from .player_specializations import child_context
                key=child_context(self.spec,slot)
                if key in self.shared: return Operand("specializedInfo",data=key)
                method=self.layout.methods[entry[1]]
                declaring=ClosedReference(method["declaringType"],entry[2]) if entry[2] else None
                if (self.layout.assembly[method["declaringType"]] in ("mscorlib","UnityEngine.CoreModule","UnityEngine.AndroidJNIModule")
                        or declaring and (self.registration.delegate_invoke(declaring)==entry[1] or
                            method["name"]==".ctor" and not entry[3] and not method["parameterCount"] and entry[1] in self.allowed)):
                    return Operand("frameworkInfo",data=entry)
                raise Gap("missing selected method-context specialization")
            return Operand(tag,data=entry)
        if base.kind=="frameworkInfo" and (offset,size)==(8,8):
            return Operand("frameworkCode",data=base.data)
        if base.kind=="specializedInfo" and (offset,size)==(8,8) and base.data in self.shared:
            return Operand("specializedCode",data=base.data)
        if base.kind=="context" and size==8 and offset%8==0:
            tag,kind = self.registration.context_operand(base.data,offset//8)
            if tag=="contextMethod" and isinstance(self.spec,int) and self.registration.method_class(self.spec)==base.data:
                from .player_specializations import child_context
                key=child_context(self.spec,offset//8)
                if key in self.shared: return Operand("specializedInfo",data=key)
            return Operand(tag,data=kind)
        if offset and base.kind=="managedAddress" and base.text in self.this_addresses:
            obj,member_offset=self.this_addresses[base.text]
            return self.loaded(obj,member_offset+offset,dest,size)
        if base.kind=="managedAddress" and isinstance(base.data,OutStruct) and base.data.size>16:
            if ("outWritten",base.text) not in self.guards: raise Gap("read of an unassigned out record")
            return self.loaded(Operand("byval",base.text,base.data.definition),offset,dest,size)
        if base.kind=="managedAddress" and isinstance(base.data,OutStruct) and base.data.size==size==4 and not offset:
            if ("outWritten",base.text) not in self.guards: raise Gap("read of an unassigned out enum")
            return self.local(base.data.definition,base.text)
        if (base.kind=="managedAddress" and offset==0
                and (size==(8 if self.layout.is_ref(base.data) else WIDTH.get(base.data))
                     or size == 4 and packed_color32(self.layout, base.data))):
            if base.text in self.out_vectors and ("outWritten",base.text) not in self.guards: raise Gap("read of an unassigned out array")
            if base.data == "float" and dest.startswith("w"):
                return self.local("int", f"global::System.BitConverter.SingleToInt32Bits({base.text})")
            if base.data == "double" and dest.startswith("x"):
                return self.local("long", f"global::System.BitConverter.DoubleToInt64Bits({base.text})")
            return self.local(base.data,base.text)
        if base.kind=="primitiveElement" and (offset,size)==(base.data[1],WIDTH[base.data[0]]):
            element=f"{base.text}.Item1[{base.text}.Item2]"
            if base.data[0]=="float" and dest.startswith("w"):
                return self.local("int",f"global::System.BitConverter.SingleToInt32Bits({element})")
            return self.local(base.data[0],element)
        if (base.kind,offset,size) in (("intElement",32,4),("referenceElement",32,8)):
            kind="int" if base.kind=="intElement" else "object"
            element=f"{base.text}.Item1[{base.text}.Item2]"
            if base.kind=="referenceElement" and base.data is not None:
                return self.local(base.data,f"({qualified(self.layout,base.data)}){element}")
            return self.local(kind,element)
        if base.kind=="interfaceSlot" and size==8 and offset in (0,8):
            return Operand("interfaceCode" if offset==0 else "interfaceInfo",base.text,data=base.data)
        if isinstance(base.kind,int) and self.layout.types[base.kind]["flags"] & 32 and offset==0 and size==8:
            return Operand("interfaceVtable",data=base)
        if (isinstance(base.kind,int) and not self.layout.bits[base.kind]&1 and offset==0 and size==8 and
                any(self.ins.get(self.pc+n)==("ldrh","w9, [x8, #0x12a]") for n in (4,8,12))):
            return Operand("interfaceVtable",data=base)
        if (isinstance(base.kind,int) and offset==0 and size==8 and l.assembly[base.kind]=="mscorlib"
                and l.names[base.kind] in (("System","Type"),("System.Reflection","Assembly"),("System.Reflection","FieldInfo"),
                                           ("System.Text","Encoding"),("System.IO","StringReader"),("System.IO","StreamReader"),("System.IO","FileStream"),("System.Text","StringBuilder"))):
            return Operand("objectVtable",data=base.kind)
        if (isinstance(base.kind,int) and (offset,size)==(0,8) and l.assembly[base.kind]=="mscorlib"
                and l.names[base.kind] in (("System","Random"), ("System", "Exception"))):
            return Operand("objectVtable",base.text,data=base.kind)
        if (isinstance(base.kind,int) and offset==0 and size==8 and l.assembly[base.kind]=="UnityEngine.UI"
                and l.names[base.kind] in (("UnityEngine.UI","Text"),("UnityEngine.UI","Image"),("UnityEngine.UI","Slider"))):
            return Operand("objectVtable",base.text,data=base.kind)
        if (isinstance(base.kind,int) and offset==0 and size==8 and l.assembly[base.kind]=="UnityEngine.CoreModule"
                and l.names[base.kind] in (("UnityEngine", "Texture"), ("UnityEngine", "Texture2D"))):
            return Operand("objectVtable",data=base.kind)
        if (isinstance(base.kind,int) and base.kind in self.owners and offset==0 and size==8
                and l.is_ref(base.kind) and not l.types[base.kind]["flags"]&32
                and (l.types[base.kind]["flags"]&128 or l.types[base.kind]["genericContainerIndex"]<0)):
            return Operand("objectVtable",base.text,data=base.kind)
        if base.kind=="objectVtable" and size==8 and offset>=0x138 and (offset-0x138)%16 in (0,8):
            if not isinstance(base.data,int): raise Gap("virtual slot lacks a concrete registered class")
            method=self.registration.virtual_method(base.data,(offset-0x138)//16,constant_closed_base=True)
            return Operand("virtualCode" if (offset-0x138)%16==0 else "virtualInfo",base.text,data=method["index"])
        if base.kind=="string[]" and (offset,size)==(0,8): return Operand("class",data="string[]")
        if isinstance(base.kind,ReferenceVector) and (offset,size)==(0,8):
            return Operand("managedVectorClass",base.text,data=base.kind)
        if base.kind=="managedVectorClass" and (offset,size)==(0x40,8):
            return Operand("managedVectorElementClass",base.text,data=base.data.element)
        if base.kind=="object[]" and base.text in self.arrays and (offset,size)==(0,8):
            return Operand("class",data="object[]")
        if base.kind=="runtimeClass" and (offset,size)==(0x40,8):
            return Operand("runtimeElementClass",base.text,base.data)
        if base.kind == "class":
            if base.data=="string[]" and (offset,size)==(0x40,8): return Operand("class",data="string")
            if base.data=="object[]" and (offset,size)==(0x40,8): return Operand("class",data="object")
            if (offset,size)==(0x40,8):
                return Operand("elementClass",data=base.data)
            if (offset,size)==(0x132,1):
                return Operand("classSetupFlag",data=base.data,width=32)
            if (offset,size)==(0x132,2) and ("setup",base.data) in self.guards:
                return Operand("readyBit",data=base.data,width=32)
            if (offset,size)==(0xc0,8) and isinstance(base.data,ClosedReference):
                return Operand("context",data=base.data)
            if (offset,size) == (0xb8,8):
                return Operand("static",data=base.data)
            if (offset,size) == (0xe0,4):
                return Operand("classReady",data=base.data,width=32)
        if (isinstance(base.kind,(ReferenceVector,ValueVector)) or base.kind in VECTOR_TYPES) and offset==0x18 and size in (4,8):
            if base.text in self.arrays:
                return number(self.arrays[base.text],size*8)
            return self.local("int" if size==4 else "long",base.text+(".Length" if size==4 else ".LongLength"))
        if base.kind=="unboxed" and offset==0 and WIDTH.get(base.data)==size:
            return self.local(base.data,f"({qualified(l,base.data)}){base.text}")
        if base.kind=="unboxed" and not offset and size==4 and base.data in ("long","ulong"):
            return self.local("uint",f"unchecked((uint)({base.data}){base.text})")
        if base.kind=="byval":
            base = Operand(base.data,base.text)
        if base.kind in ("static", "threadStatic") or isinstance(base.kind,(int,ClosedReference)) and base.text:
            if base.kind == "threadStatic" and (size != 4 or not dest.startswith("w")):
                raise Gap("thread-static load does not match the registered word")
            if (isinstance(base.kind,int) and self.layout.is_ref(base.kind)
                    and (dest[0],size) in (("w",1),("w",4),("x",8))):
                binding=self.registration.external_field_read(base.kind,offset,size)
                if binding:
                    field,name,getter,address=binding
                    self.fields.add(field.index)
                    if getter is not None:
                        field_proof="inlinedEngineField" if l.assembly[field.owner].startswith("UnityEngine.") else "inlinedFrameworkField"
                        self.calls.append(dict(pc=self.pc,method=getter,target=address,**{field_proof:field.index}))
                    receiver=base.text if field.owner==base.kind else f"(({qualified(l,field.owner)}){base.text})"
                    return self.local(field.kind,receiver+"."+cs_name(name))
            if base.kind=="static" and size==8 and dest.startswith("x"):
                from .player_aggregates import static_float_pair
                pair=static_float_pair(self,base.data,offset)
                if pair is not None: return pair
            if base.kind=="static" and (offset,size)==(0,8) and (element:=self.registration.empty_array_element(base.data)) is not None:
                self.include_reference(element)
                kind=ReferenceVector(element) if isinstance(element,int) else element+"[]"
                return self.local(kind,f"global::System.Array.Empty<{qualified(l,element)}>()")
            if (base.kind=="static" and isinstance(base.data,int) and l.assembly[base.data]=="mscorlib"
                    and l.names[base.data]==("System","BitConverter") and size==1):
                field=self.registration.static_fields(base.data).get(offset)
                if (field and field.kind=="bool" and l.fields[field.index]["name"]=="IsLittleEndian" and
                        l.descriptor(l.fields[field.index]["typeIndex"])[1]&0x37==0x36):
                    return self.local("bool","global::System.BitConverter.IsLittleEndian")
            if base==Operand("static",data="string") and size==8:
                owner = self.registration.system_string
                field = self.registration.static_fields(owner).get(offset)
                if (field and field.kind=="string" and self.layout.fields[field.index]["name"]=="Empty"
                        and self.layout.descriptor(self.layout.fields[field.index]["typeIndex"])[1] & 0x37==0x36):
                    return Operand("string","string.Empty")
            field,name = self.get_field(base,offset)
            if size == 4 and dest.startswith("w") and packed_color32(l, field.kind):
                self.fields.add(field.index)
                return self.local(field.kind, name)
            if size == 16 and dest.startswith("q"):
                from .player_aggregates import integer_pair_members
                if integer_pair_members(l, field.kind):
                    self.fields.add(field.index)
                    self.counter += 1
                    snapshot = f"nativeValue{self.counter}"
                    self.lines.append(f"var {snapshot} = {name};")
                    return Operand("structValue", snapshot, field.kind, 128)
            width = 8 if l.is_ref(field.kind) or task_awaiter(l, field.kind) else WIDTH.get(l.scalar(field.kind))
            if width != size:
                if (dest.startswith("w") and size in (1,2,4) and width and width>size and
                        l.scalar(field.kind) in ("short","ushort","int","uint","long","ulong")):
                    self.fields.add(field.index)
                    low={1:"byte",2:"ushort",4:"uint"}[size]
                    return self.local("uint",f"unchecked(({low})({name}))")
                if size==8 and width==4 and (dest.startswith("d") or dest.startswith("x") and isinstance(base.kind,int)):
                    from .player_aggregates import adjacent_word_load
                    return adjacent_word_load(self,base,offset)
                if size == 16 and dest.startswith("q") and isinstance(base.kind, int) and l.is_ref(base.kind):
                    from .player_aggregates import adjacent_vector_load
                    return adjacent_vector_load(self, base, offset)
                raise Gap("load does not match managed field width")
            self.fields.add(field.index)
            return self.local(field.kind,name)
        raise Gap("unresolved native load from " + str(base.kind))

    def split_reference_clear(self, base, offset):
        """Find the high-word clear after a vector store zeroes the low word."""
        for pc in range(self.pc + 4, self.pc + 24, 4):
            op, operands = self.ins.get(pc, ("", ""))
            match = MEMORY.fullmatch(operands)
            if (op not in ("str", "stur", "strb", "sturb", "strh", "sturh") or not match
                    or self.regs.get(reg_key(match[2])) != base
                    or any(lo <= pc < hi for lo, hi, _, _ in self.eh)):
                return None
            destination = int(match[3] or "0", 0)
            register = match[1]
            if destination == offset + 4 and op in ("str", "stur") and register == "wzr":
                return ("splitReferenceClear", pc, base.kind, base.text, offset)
            width = 1 if op.endswith("b") else 2 if op.endswith("h") else 16 if register[0] == "q" else reg_width(register) // 8
            if destination < offset + 8 and destination + width > offset:
                return None
        return None

    def write(self, base, offset, size, value):
        if base.kind == "threadStatic" and size != 4:
            raise Gap("thread-static write does not match the registered word")
        if base.kind == "propertyAddress" and not offset:
            owner, start = base.data
            return self.write(Operand(owner, base.text), start, size, value)
        if (isinstance(base.kind, int) and offset % 8 == 4 and size == 4
                and value == number(0, 32) and getattr(self, "guards", ())):
            clear = ("splitReferenceClear", self.pc, base.kind, base.text, offset - 4)
            if clear in self.guards:
                field, name = self.get_field(base, offset - 4)
                self.fields.add(field.index)
                self.lines.append(f"{name} = null;")
                self.guards.remove(clear)
                return
        if base.kind == "byte[]" and offset >= 32 and size in (2, 4, 8):
            from .player_blocks import word
            payload = word(self, value, max(32, 8 * size))
            if size == 2:
                payload = f"unchecked((ushort)({payload}))"
            target = f"new global::System.Span<byte>({base.text}, {offset - 32}, {size})"
            self.lines.append(f"global::System.Buffers.Binary.BinaryPrimitives.WriteUInt{8 * size}LittleEndian({target}, {payload});")
            return
        slot = vector_slot(self.layout, base.kind, offset, size)
        if slot is not None:
            kind, index = slot
            self.lines.append(f"{base.text}[{index}] = {as_value(self.layout, value, kind)};")
            return
        if size == 8 and (base.kind == "static" or isinstance(base.kind, int)) and hasattr(self, "owners"):
            from .player_aggregates import integer_pair_field_lane
            if (lane := integer_pair_field_lane(self, base, offset, writable=True)):
                kind, label = lane
                self.lines.append(f"{label} = {as_value(self.layout, value, kind)};")
                return
        if value.kind=="floatVectorPrefix" and size==8:
            from .player_aggregates import managed_float_lane
            field,_=self.get_field(base,offset)
            lanes=[managed_float_lane(self,base,offset+part,writable=True) for part in (0,4)]
            if field.kind!=value.data[0] or not all(lanes): raise Gap("unproven partial vector copy")
            self.lines.extend(f"{dest} = {value.text}.{member};" for dest,member in zip(lanes,("x","y")))
            return
        if isinstance(base.kind,ValueVector) and offset>=32 and size in (8,12,16) and value.kind=="bits" and value.width==size*8:
            from .player_aggregates import writable_float_storage
            kind=base.kind.element
            members=writable_float_storage(self.layout,kind)
            index,remainder=divmod(offset-32,size)
            if len(members)*4!=size or remainder or index>=self.arrays.get(base.text,0):
                raise Gap("unproven constant aggregate array write")
            values=[]
            for part,field in members.items():
                name=storage_name(self.layout.fields[field.index]["name"])
                values.append(f"{name} = {as_value(self.layout,number(value.data>>(part*8),32),'float')}")
                self.fields.add(field.index)
            self.lines.append(f"{base.text}[{index}] = new {qualified(self.layout,kind)} {{ {', '.join(values)} }};")
            return
        if base.kind=="listFieldAddress":
            closed,start=base.data
            return self.write(Operand(closed,base.text),start+offset,size,value)
        if base.kind=="enumElement" and (offset,size)==(32,4):
            self.lines.append(base.text+".Item1["+base.text+".Item2] = "+as_value(self.layout,value,base.data)+";")
            return
        if base.kind=="matrixElement" and (offset,size)==(32,4):
            self.lines.append(self.matrix_element(base)+" = "+as_value(self.layout,value,"int")+";")
            return
        if base.kind=="managedAddress" and isinstance(base.data,OutStruct) and size==4 and 0<=offset<base.data.size and offset%4==0:
            from .player_aggregates import out_vector_members
            members=out_vector_members(self.layout,base.data.definition,base.data.size)
            if members:
                self.lines.append(f"{base.text}.{members[offset//4]} = {as_value(self.layout,value,'float')};")
                return
        if size==4 and value.kind in ("bits","float"):
            from .player_aggregates import managed_float_lane
            lane=managed_float_lane(self,base,offset,writable=True)
            if lane:
                self.lines.append(f"{lane} = {as_value(self.layout,value,'float')};")
                return
        if (size==4 and isinstance(base.kind,int) and self.layout.is_ref(base.kind) and self.layout.assembly[base.kind].startswith("UnityEngine.")
                and base.kind not in self.owners):
            from .player_aggregates import store_engine_float
            if store_engine_float(self,base,offset,value): return
        slot=vector_slot(self.layout,base.kind,offset,size)
        if slot is not None:
            element,index=slot
            self.lines.append(f"{base.text}[{index}] = {as_value(self.layout,value,element)};")
            return
        if base.kind=="managedAddress" and isinstance(base.data,OutStruct) and base.data.size==size==4 and not offset:
            self.lines.append(f"{base.text} = {as_value(self.layout,value,base.data.definition)};")
            self.guards.add(("outWritten",base.text))
            return
        if base.kind == "managedAddress" and isinstance(base.data, OutStruct) and size == 8 and base.data.size == 32:
            from .player_aggregates import write_integer_out_word

            if write_integer_out_word(self, base, offset, value):
                return
        if base.kind == "static" and size == 8 and getattr(self, "method", {}).get("name") == ".cctor":
            from .player_aggregates import write_static_record_word

            if write_static_record_word(self, base, offset, value):
                return
        if base.kind == "static" and size == 16 and value.kind == "recordPart" and self.method["name"] == ".cctor":
            from .player_aggregates import write_static_record_prefix

            if write_static_record_prefix(self, base, offset, value):
                return
        packed_primitive_store = size == 8 or size == 16 and value.kind == "bits"
        if (base.kind == "managedAddress" and base.text in self.this_addresses
                and (offset or packed_primitive_store and base.data in ("int", "uint", "float"))):
            instance, start = self.this_addresses[base.text]
            return self.write(instance, start + offset, size, value)
        if base.kind=="fieldAddress":
            owner,kind,member=base.data
            if offset or packed_primitive_store and kind in ("int", "uint", "float") or size == 16 and value.kind == "fieldVector":
                instance=Operand(owner,base.text)
                anchors=[at for at,field in self.layout.field_map(owner).items() if field and
                         storage_name(self.layout.fields[field.index]["name"])==member]
                if len(anchors)!=1 or self.get_field(instance,anchors[0])[0].kind!=kind:
                    raise Gap("unproven displacement from field address")
                return self.write(instance,anchors[0]+offset,size,value)
            return self.write(Operand("managedAddress",base.text+"."+member,kind),offset,size,value)
        if base.kind=="allocation":
            from .player_constructors import supported_base, zeroed_instance
            op,target=self.ins.get(self.pc+4,("",""))
            if (op!="bl" or self.read("x0")!=base or self.read("x1")!=number(0,64)
                    or not supported_base(self.layout,self.targets.get(immediate(target)),"object")):
                raise Gap("unproven write before an inlined constructor")
            base=zeroed_instance(self,base)
        if isinstance(base.kind,ClosedReference) and framework_type(self.layout,base.kind.definition):
            from .player_collections import storage_access
            kind,field=storage_access(self,base,offset,size)
            self.lines.append(f"{field}.SetValue({base.text}, {as_value(self.layout,value,kind)});")
            return
        if base.kind=="primitiveElement" and (offset,size)==(base.data[1],WIDTH[base.data[0]]):
            if base.data[0]=="byte" and value.kind in ("uint","int","ulong","long","bits"):
                from .player_blocks import word
                expression=f"unchecked((byte)({word(self,value,32)}))"
            elif base.data[0]=="float" and value.kind in ("uint","int"):
                from .player_blocks import word
                expression=f"global::System.BitConverter.Int32BitsToSingle({word(self,value,32,True)})"
            else: expression=as_value(self.layout,value,base.data[0])
            self.lines.append(f"{base.text}.Item1[{base.text}.Item2] = {expression};")
            return
        if (base.kind,offset,size) in (("intElement",32,4),("referenceElement",32,8)):
            element="int" if base.kind=="intElement" else "object"
            self.lines.append(f"{base.text}.Item1[{base.text}.Item2] = {as_value(self.layout,value,element)};")
            return
        if base.kind=="managedAddress" and offset==0 and size==(8 if self.layout.is_ref(base.data) else WIDTH.get(base.data)):
            self.lines.append(base.text+" = "+as_value(self.layout,value,base.data)+";")
            if base.text in self.out_vectors: self.guards.add(("outWritten",base.text))
            return
        # One native store can write several adjacent managed fields.
        cursor, end = offset, offset+size
        writes = []
        split_clear = None
        field_lanes = {part: (index, kind) for index, (part, kind) in enumerate(value.data, 1)} if value.kind == "fieldVector" else {}
        if offset % 8 and size >= 4 and value.kind == "bits" and value.data == 0 and isinstance(base.kind, int):
            fields = self.layout.field_map(base.kind)
            reference_start = offset & ~7
            reference = fields.get(reference_start)
            if (offset not in fields and reference and self.layout.is_ref(reference.kind)
                    and reference_start + 8 <= end):
                next_op, next_operands = self.ins.get(self.pc + 4, ("", ""))
                clear = MEMORY.fullmatch(next_operands) if next_op in ("str", "stur") else None
                if (clear and clear[1] == "xzr" and int(clear[3] or "0", 0) == reference_start
                        and self.regs.get(reg_key(clear[2])) == base):
                    # The next instruction overwrites the entire reference before another use.
                    cursor = reference_start + 8
            for width, kinds in ((4, ("int", "uint")), (8, ("long", "ulong"))):
                aligned_offset = offset & -width
                prefix = fields.get(aligned_offset)
                if (offset not in fields and aligned_offset < offset and aligned_offset + width <= end
                        and prefix and prefix.kind in kinds):
                    field, name = self.get_field(base, aligned_offset)
                    preserved = (1 << (8 * (offset - aligned_offset))) - 1
                    suffix = {"int": "", "uint": "u", "long": "L", "ulong": "UL"}[field.kind]
                    writes.append((field.index, f"{name} = {name} & {preserved}{suffix};"))
                    cursor = aligned_offset + width
                    break
        while cursor < end:
            f,name = self.get_field(base,cursor)
            kind = f.kind
            if cursor == offset and size == 16:
                from .player_aggregates import store_integer_pair
                if store_integer_pair(self, f, name, value):
                    return
            if cursor == offset and size == 4 and packed_color32(self.layout, kind):
                self.fields.add(f.index)
                self.lines.append(f"{name} = {as_value(self.layout, value, kind)};")
                return
            if cursor==offset and size==8 and value.kind=="structValue" and value.width==64 and value.data==kind:
                from .player_aggregates import out_vector_members
                if len(out_vector_members(self.layout,kind,8))==2:
                    self.fields.add(f.index)
                    self.lines.append(f"{name} = {value.text};")
                    return
            if (cursor == offset and size == 8 and value.kind == "ulong" and value.width == 64
                    and value.data == ("adjacent32", "float", "float") and isinstance(kind, int)):
                from .player_aggregates import writable_float_storage
                members = writable_float_storage(self.layout, kind)
                if {0, 4} <= members.keys():
                    self.counter += 1
                    packed = f"nativeValue{self.counter}"
                    initial = "default" if len(members) == 2 else name
                    self.lines.append(f"{qualified(self.layout, kind)} {packed} = {initial};")
                    for part in (0, 4):
                        member = members[part]
                        field = storage_name(self.layout.fields[member.index]["name"])
                        shift = " >> 32" if part else ""
                        bits = f"unchecked((int)({value.text}{shift}))"
                        self.lines.append(f"{packed}.{field} = global::System.BitConverter.Int32BitsToSingle({bits});")
                        self.fields.add(member.index)
                    self.fields.add(f.index)
                    self.lines.append(f"{name} = {packed};")
                    return
            if (end-cursor>=8 and value.kind=="bits" and value.width==size*8 and isinstance(kind,int)
                    and self.layout.bits[kind]&3==1):
                from .player_aggregates import writable_float_storage
                members=writable_float_storage(self.layout,kind)
                if members and 4*len(members)<=end-cursor:
                    lanes=[]
                    for part,member in members.items():
                        bits=number(value.data>>((cursor-offset+part)*8),32)
                        lanes.append(f"{storage_name(self.layout.fields[member.index]['name'])} = {as_value(self.layout,bits,'float')}")
                    expression=f"new {qualified(self.layout,kind)} {{ "+", ".join(lanes)+" }"
                    writes.append((f.index,f"{name} = {expression};"))
                    self.fields.update(member.index for member in members.values())
                    if self.method["name"]==".ctor": self.constant_aggregate_initializers.add((f.index,expression))
                    cursor+=4*len(members)
                    continue
            k = self.layout.scalar(kind) if not self.layout.is_ref(kind) else kind
            width = 8 if self.layout.is_ref(kind) or task_awaiter(self.layout, kind) else WIDTH.get(k)
            if (size == 16 and width == 8 and end == cursor + 4 and isinstance(base.kind, int)
                    and self.layout.is_ref(kind) and value == number(0, 128)
                    and not any(lo <= self.pc < hi for lo, hi, _, _ in self.eh)):
                split_clear = self.split_reference_clear(base, cursor)
                if split_clear is not None:
                    break
            if not width or cursor+width>end:
                raise Gap("partial managed field write")
            if size == width:
                selected = value
            elif size == 16 and (lane := field_lanes.get(cursor - offset)):
                index, source_kind = lane
                target_word = integer_register_field(self.layout, kind) if width == 8 else None
                if not (source_kind == kind or {source_kind, kind} == {"int", "uint"}
                        or {source_kind, kind} == {"long", "ulong"} or target_word and target_word.kind == source_kind):
                    raise Gap("native store spans incompatible fields")
                if target_word and target_word.kind == source_kind:
                    self.fields.add(target_word.index)
                selected = Operand(source_kind, f"{value.text}.Item{index}", width=max(32, width * 8))
            elif (isinstance(base.kind,int) and size==8 and width==4 and value.width==64 and value.kind in ("ulong","long")
                    and kind in ("int","uint") and cursor-offset in (0,4)):
                shift=" >> 32" if cursor!=offset else ""
                selected=Operand("uint",f"unchecked((uint)((ulong)({value.text}){shift}))",width=32)
            elif value.kind == "bits" and (base.kind == "static" or isinstance(base.kind,(int,ClosedReference))) and k in WIDTH and not self.layout.is_ref(k):
                selected = number(value.data >> (8*(cursor-offset)),width*8)
            elif value.kind == "bits" and value.data == 0 and self.layout.is_ref(kind):
                selected = number(0, 64)
            else:
                raise Gap("native store spans incompatible fields")
            if k == "float" and selected.kind == "bits" and selected.width == 32:
                val = f"global::System.BitConverter.Int32BitsToSingle(unchecked((int){selected.data}u))"
            else:
                val = as_value(self.layout,selected,kind)
            writes.append((f.index,f"{name} = {val};"))
            cursor += width
        for idx,line in writes:
            self.fields.add(idx)
            self.lines.append(line)
            if base.text == "this" and idx in getattr(self, "value_constructor_fields", ()):
                self.guards.add(("valueConstructorField", idx))
        if split_clear is not None:
            self.guards.add(split_clear)
