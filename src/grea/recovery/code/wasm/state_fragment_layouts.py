"""Type descriptors, value layouts, frame transfer and property projections for state fragments.

Mixin of ``state_fragments._Prepare``; methods share the per-call state set up in its ``__init__``.
"""
import re
import struct

from grea.recovery.code.wasm.owner_lowering import capture_type_name, generated_field_name
from grea.recovery.code.wasm.source_signatures import array_spelling_matches, array_type_name, type_spelling_matches
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, class_arguments, exact_closed_parent
from grea.recovery.code.wasm.wasm_state_methods import MEMORY
from grea.recovery.code.wasm.wasm_value_abi import mixed_record, record_components, scalar_record_field, supports_generic_value_copy
from grea.recovery.code.wasm.wasm_parameter_locations import complete_out_members


class LayoutMethods:
    def target_members(self, dependencies, operations=()):
        # A dependency type the project supplies as its own source has only the members that source declares.
        checked_calls = {op['metadataMethodIndex'] for op in operations if 'providerAccess' in op}
        for dependency in dependencies if self.target_unavailable else():
            if dependency in checked_calls:
                continue
            reason=self.target_unavailable(dependency)
            if reason:raise ValueError(reason)

    def rendered_name(self, ti):
        name=self.source_name(ti)
        if 0<=ti<len(self.md['types']):
            raw_name = self.md['types'][ti]['name']
            local = capture_type_name(raw_name, ti)
            if local and '.' in name:
                _, mark, arity = raw_name.partition('`')
                return name.rsplit('.',1)[0]+'.'+local+mark+arity
        return name

    def enum_layout(self, ti):
        t = self.md['types'][ti]
        parent_type = t['parentTypeIndex']
        if not self.enum_bases or not 0 <= parent_type < self.type_count:
            return None
        parent_address = self.image.word(self.type_table + parent_type * 4)
        if not parent_address:
            return None
        parent_bits = self.image.word(parent_address + 4)
        if ((parent_bits >> 16) & 255) != 18 or parent_bits & (3 << 29):
            return None
        parent = self.image.word(parent_address)
        if parent not in self.enum_bases:
            return None
        start, end = t['fieldStart'], t['fieldStart'] + t['fieldCount']
        if not 0 <= start < end <= len(self.md['fields']):
            raise ValueError('Source enum field range is invalid')
        proof = None
        for index in range(start, end):
            field = self.md['fields'][index]
            registered = field['typeIndex']
            if not 0 <= registered < self.type_count:
                raise ValueError('Source enum field type outside registration')
            address = self.image.word(self.type_table + registered * 4)
            if not address:
                raise ValueError('Source enum field type is null')
            bits = self.image.word(address + 4)
            if bits & 0x10:
                continue
            kind = (bits >> 16) & 255
            if proof or field['name'] != 'value__' or kind not in range(4, 12) or bits & (3 << 29):
                raise ValueError('Source enum lacks a unique integral instance value__')
            proof = dict(typeDefinitionIndex=ti, parentDefinitionIndex=parent, metadataFieldIndex=index,
                         registeredFieldTypeIndex=registered, underlyingKind=kind)
        if proof is None:
            raise ValueError('Source enum lacks an instance value__')
        return proof

    def substitute(self, td,generic,depth=0):
        # Close generic parameters nested inside instances and arrays (`List<T>` in Base<X>).
        if depth>16:raise ValueError('Generic substitution too deep')
        if 'genericParameterIndex'in td:
            arguments=generic[1 if td.get('methodParameter')else 0]
            if not 0<=td.get('number',-1)<len(arguments):raise ValueError('Generic parameter outside closed arguments')
            return arguments[td['number']]
        if 'definition'in td:
            args=[self.substitute(a,generic,depth+1)for a in td['arguments']]
            return dict(td,name=td['definition']['name']+'<'+','.join(a['name']for a in args)+'>',arguments=args)
        if 'element'in td and td.get('typeKind') in (20,29):
            e=self.substitute(td['element'],generic,depth+1)
            return dict(td,name=array_type_name(e['name'],td.get('rank',1)),element=e)
        return td

    def closed_class_arguments(self, definition,value,*,accept=None):
        from grea.recovery.code.wasm.generic_declarations import type_parameters
        from .wasm_generic_facts import closed
        return class_arguments(definition,value,self.resolver.type,lambda ti:len(type_parameters(self.raw,self.md['types'][ti])),accept=accept or closed)

    def open_method_argument(self, td, *, type_token=False):
        """The open descriptor of a type parameter of the generic method being recovered, else None."""
        opened=self.open_method_arguments.get(td.get('genericContainerIndex'))if td.get('typeKind')==30 and not td.get('byRef')and not td.get('pinned')else None
        if opened is None or not 0<=td.get('number',-1)<len(opened):return None
        result = opened[td['number']]
        if result.get('typeOnly') and not type_token:
            raise ValueError('Mixed generic method parameter requires a proven value ABI at this use')
        return dict(result)

    def descriptor(self, index,owner,spelling=None,generic=None,by_ref=False,*,readonly_parameter=False,generic_record=False,field_descriptor=False,return_buffer=False,entry_parameter=False,scalar_generic=False,wide_generic_reference=False):
        if not 0<=index<self.type_count:raise ValueError('Source type outside registration')
        addr=self.image.word(self.type_table+index*4);data=self.image.word(addr);bits=self.image.word(addr+4);kind=(bits>>16)&255
        by_ref_kind=None
        if kind==30 and generic is None and self.open_method_arguments and not bits&(1<<29):
            # The type parameter of the generic method being recovered stays open: it is spelled by name.
            opened=self.open_method_argument(self.resolver.type(addr))
            if opened is not None:return opened
        if bits&(1<<29):
            # A by-ref parameter is an address. Accept a read-only entry only
            # when the declaration independently names that direction.
            if (not by_ref or bits&1 and (not readonly_parameter or bits&2)
                    or kind in (19,30) and generic is None):
                raise ValueError('By-ref state values need a separate ABI')
            by_ref_kind='in' if bits&1 else 'out' if bits&2 else 'ref'
        if kind in (19,30) and generic is not None:
            parameter=self.resolver.type(addr);arguments=generic[1 if kind==30 else 0]
            if not 0<=parameter.get('number',-1)<len(arguments):raise ValueError('Generic parameter outside closed arguments')
            closed=self.closed_descriptor(arguments[parameter['number']],owner,generic_record and not by_ref_kind,
                                     return_buffer=return_buffer and not by_ref_kind,
                                     by_ref=by_ref_kind if generic_record else None,
                                     scalar_generic=scalar_generic and not by_ref_kind,
                                     wide_generic_reference=wide_generic_reference)
            return dict(closed,byRef=by_ref_kind)if by_ref_kind else closed
        result=dict(identity=self.primitives.get(kind,str(kind)+':'+str(data)),storage=self.primitives.get(kind),type=self.primitives.get(kind),typeKind=kind,address=addr)
        if kind in (14,28):result['storage']='reference'
        elif kind in (17,18):
            if not 0<=data<len(self.md['types']):raise ValueError('State class index outside metadata')
            result.update(type=self.resolver.name(data),typeDefinitionIndex=data,storage='reference'if kind==18 else'struct')
            if kind==18 and self.md['types'][data]['flags']&0x20:result['interface']=True
            if kind==18 and data==owner:result['identity']='owner'
            if kind == 17 and (proof := self.enum_layout(data)) is not None:
                underlying = self.primitives[proof['underlyingKind']]
                result.update(enumUnderlying=underlying, enumLayout=proof,
                              storage='enum' if underlying == 'int' else underlying)
        elif kind==21:
            # Reference transfer needs class/value identity, not missing generic
            # argument bytes. Require a proven reference definition and identical
            # raw generic-class pointers on the field and method signature.
            base=self.image.word(data);base_kind=(self.image.word(base+4)>>16)&255;base_index=self.image.word(base)
            if field_descriptor and base_kind == 17 and 0 <= base_index < len(self.md['types']) and self.resolver.name(base_index) == 'System.Nullable`1':
                td = self.resolver.type(addr)
                args = td.get('arguments', ())
                if (len(args) == 1 and args[0]['typeKind'] == 2 and not args[0]['byRef'] and not args[0]['pinned']
                        and spelling in ('Nullable<bool>', 'System.Nullable<bool>', 'bool?')):
                    return dict(result, storage='nullable-bool', type='bool?', genericDefinitionIndex=base_index)
            if field_descriptor and base_kind == 17:
                td = self.resolver.type(addr)
                if generic is not None:
                    td = self.substitute(td, generic)
                value = self.collection_enumerator_value(base_index, td.get('arguments', ()))
                if value and not value.get('closedAggregateCurrent'):
                    return dict(result, **value)
            if entry_parameter and base_kind == 17 and by_ref_kind is None and not bits & (3 << 29):
                td = self.resolver.type(addr)
                if generic is not None:
                    td = self.substitute(td, generic)
                value = self.closed_pair_value(base_index, td.get('arguments', ()))
                if (value and value['payloadBytes'] > 4 and spelling
                        and array_spelling_matches(td, spelling)):
                    return dict(result, **value, closedValueParameter=True)
            if base_kind!=18 or not 0<=base_index<len(self.md['types']):raise ValueError('Generic state value is not a proven reference class')
            definition=self.resolver.name(base_index)
            if spelling and spelling.split('<')[0].split('.')[-1]!=definition.rsplit('.',1)[-1].split('`')[0]:raise ValueError('Generic reference definition disagrees with dump')
            from grea.recovery.code.wasm.wasm_state_ir import csharp_type
            try:
                td=self.resolver.type(addr)
                if generic is not None:td=self.substitute(td,generic)
                canonical=csharp_type(td['name'])
                if canonical:self.closed_reference_arguments[(canonical,base_index)]=td['arguments']
            except ValueError:canonical=None
            result.update(storage='reference',type=canonical or spelling or definition,genericReferenceDefinition=definition,genericArgumentsExpanded=False)
            if self.md['types'][base_index]['flags']&0x20:result['interface']=True
            result['genericDefinitionIndex']=base_index;result['genericArguments']=td['arguments']if canonical and generic is not None else addr
            result['genericArgumentsExpanded']=bool(canonical and generic is not None)
            if canonical and (field_descriptor or by_ref_kind):
                from .wasm_generic_facts import closed
                args = td['arguments']
                if (td['definition'].get('typeDefinitionIndex') == base_index and args
                        and all(closed(arg) for arg in args)):
                    result['genericArgumentKeys'] = arguments_key(args)
        elif kind==20:
            from .wasm_generic_facts import closed
            from .wasm_state_ir import csharp_type
            td=self.resolver.type(addr)
            if generic is not None:td=self.substitute(td,generic)
            if not closed(td['element']) or not csharp_type(td['name']) or spelling and not array_spelling_matches(td,spelling):
                raise ValueError('Rectangular array rank or closed element disagrees with source')
            result.update(storage='reference',type=csharp_type(td['name']))
            element_kind=td['element']['typeKind']
            if element_kind in range(2,14):
                primitive=self.primitives[element_kind]
                self.array_elements[result['type']]=dict(identity=primitive,storage=primitive,type=primitive)
            spelling=None
        elif kind==29:
            element=self.resolver.type(data)
            if generic is not None:element=self.substitute(element,generic)
            if element.get('byRef') or element.get('typeKind') in (15,16):raise ValueError('Unsupported array element identity')
            nested = element['typeKind'] in (20,21,29)
            if nested:
                from .wasm_generic_facts import closed
                from .wasm_state_ir import csharp_type
                if not closed(element) or not csharp_type(element['name']):
                    raise ValueError('Array element is not an exact closed managed type')
                if spelling and not array_spelling_matches(dict(typeKind=29,element=element),spelling):
                    raise ValueError('Source array signature disagrees with raw element')
                spelling = None
            result.update(storage='reference',type=element['name']+'[]')
            if nested:result['type'] = array_type_name(csharp_type(element['name']),1)
            # Element identity for typed `a[i]` lowering; ambiguous spellings stay untyped.
            try:
                ek=element['typeKind'];ed=None
                if ek in self.primitives and ek not in (1,24):ed=dict(identity=self.primitives[ek],storage='reference'if ek in (14,28)else self.primitives[ek],type=self.primitives[ek])
                elif ek in (17,18) and element.get('typeDefinitionIndex')is not None:ed=self.descriptor(self.md['types'][element['typeDefinitionIndex']]['byvalTypeIndex'],owner)
                elif nested and self.closed_reference(element):ed=self.closed_descriptor(element,owner,False)
            except ValueError:ed=None
            # Keyed by array spelling; identities are stored owner-neutral ('18:N', never 'owner').
            if ed is not None and ed.get('identity')=='owner':ed=dict(ed,identity='18:'+str(ed.get('typeDefinitionIndex')))
            key=result['type']
            if ed is not None and self.array_elements.get(key,ed)==ed:self.array_elements[key]=ed
            else:self.array_elements[key]=False
        elif kind not in self.primitives:raise ValueError('Unsupported state field type')
        if spelling and kind != 21 and not type_spelling_matches(result['type'], spelling):
            raise ValueError('Source signature spelling disagrees with raw type')
        if by_ref_kind:result['byRef']=by_ref_kind
        return result

    def source_usage(self, address,owner):
        usage=self.resolver.usage(address)
        if usage['kind']=='type-info'and usage['type'].get('typeKind') in (20,29):
            # An array allocated locally may never occur in a signature/field.
            # Register its element from this exact TypeInfo before any access;
            # recovery must not depend on another method warming the cache.
            try:self.descriptor(usage['registeredTypeIndex'],owner)
            except ValueError:pass  # Unsupported elements still have no layout.
        return usage

    def layout_for(self, type_index, owner, *, unboxed=False, static_mode=False, generic=None):
        key=type_index,owner,unboxed,static_mode,arguments_key(generic[0])if generic else None
        if key not in self.layout_memo:self.layout_memo[key]=self.compute_layout(type_index,owner,unboxed=unboxed,static_mode=static_mode,generic=generic)
        return dict(self.layout_memo[key])

    def compute_layout(self, type_index, owner, *, unboxed=False, static_mode=False, generic=None, template_offsets=None):
        t=self.md['types'][type_index];layout={}
        if t['fieldCount']>8192:
            # An oversized protocol union remains opaque. Its layout must not
            # abort unrelated owners sharing the same method generation batch.
            self.field_gaps.append(dict(typeIndex=type_index,field=None,reason='State field count exceeds budget; layout remains opaque'))
            return layout
        try:pointer=self.image.word(self.table+type_index*4) if t['fieldCount'] else 0
        except ValueError as error:
            pointer=None
            self.field_gaps.append(dict(typeIndex=type_index,field=None,reason=str(error)))
        if type_index not in self.declared_memo:
            self.declared_memo[type_index]={name:(kind,int(offset,16))for kind,name,offset in re.findall(r'^\s*(?:public|private|internal|protected) (?:(?:readonly|static) )*([^\n;]+) ([^\s;]+); // 0x([0-9A-Fa-f]+)',self.blocks[type_index],re.M)}
            from grea.recovery.code.wasm.owner_declarations import event_backing_fields
            try:self.event_fields[type_index]=event_backing_fields(self.raw,self.md,t,self.blocks[type_index],lambda i:self.resolver.registered_type(i)['name'])
            except ValueError as error:
                self.event_fields[type_index]={};self.field_gaps.append(dict(typeIndex=type_index,field=None,reason='Source event backing identity not proved: '+str(error)))
        declared_fields=self.declared_memo[type_index]
        for i,f in enumerate(self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]):
            try:
                if f['name']not in declared_fields:raise ValueError('Source field declaration missing')
                spelling,offset=declared_fields[f['name']];desc=self.descriptor(f['typeIndex'],owner,None if generic else spelling,generic=generic,field_descriptor=True)
                # Field attributes live on the field's own declared type entry (also for closed generics).
                attrs=self.image.word(self.image.word(self.type_table+f['typeIndex']*4)+4)
                if bool(attrs&0x10)!=static_mode:continue
                if pointer is None or self.image.word(pointer+i*4)!=offset+(8 if unboxed and not static_mode else 0):
                    raise ValueError('State field runtime offset differs')
                if template_offsets is not None:
                    if offset!=0 or f['index'] not in template_offsets:raise ValueError('Closed field differs from its template')
                    offset=template_offsets[f['index']]
                if offset<(0 if unboxed or static_mode else 8) or offset in layout:raise ValueError('State field runtime offset differs')
                if desc.get('enumeratorLayout'):
                    end = offset + desc['payloadBytes']
                    if (static_mode or template_offsets is not None or t['flags'] & 0x18 == 0x10
                            or end > self.payload_size(type_index) + (0 if unboxed else 8)):
                        raise ValueError('Closed enumerator field exceeds the registered owner layout')
                    for n, sibling in enumerate(self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]):
                        flags = self.image.word(self.image.word(self.type_table + 4*sibling['typeIndex']) + 4)
                        if n != i and not flags & 0x10:
                            sibling_at = self.image.word(pointer + 4*n) - (8 if unboxed else 0)
                            if offset <= sibling_at < end:
                                raise ValueError('Closed enumerator field overlaps another registered field')
                # SZArray descriptors already compare the raw element tree, including
                # namespace-shortened type arguments. Comparing rendered C# a second
                # time would discard proved arrays of closed generics.
                if desc['typeKind']not in (21,29,'closed') and not generic and not type_spelling_matches(desc['type'], spelling):raise ValueError('State field spelling disagrees with raw type')
                backing=re.fullmatch(r'<(\w+)>k__BackingField',f['name']);target='recoveredBacking_'+backing[1]if backing else f['name']
                target=generated_field_name(target,f['index'])
                if not re.fullmatch(r'[A-Za-z_]\w*',target):raise ValueError('Unrepresentable state field name')
                layout[offset]=dict(desc,sourceFieldVisibility=attrs&7,sourceFieldReadonly=bool(attrs&0x20),declaringTypeIndex=type_index,sourceName=f['name'],target=target,offset=offset,metadataFieldIndex=f['index'],sourceTypeIndex=f['typeIndex'])
                if t['flags'] & 0x18 == 0x10:
                    layout[offset]['sourceExplicitLayout'] = True
                if f['index']in self.event_fields[type_index]:layout[offset].update(self.event_fields[type_index][f['index']])
                if f['index']in self.target_fields and type_index!=owner:
                    binding=self.target_fields[f['index']];layout[offset].update(target=binding['targetMember'],targetApiAdapter=binding['proof'])
            except ValueError as error:self.field_gaps.append(dict(typeIndex=type_index,field=f['name'],reason=str(error)))
        return layout

    def payload_size(self, ti):
        try:
            size_count, sizes = self.image.words(self.registration + 48, 2)
            if size_count == len(self.md['types']) and sizes:
                pointer = self.image.word(sizes + 4 * ti)
                if pointer:
                    return self.image.word(pointer) - 8
        except ValueError:
            pass
        return 0

    def whole_value_parameter(self, desc):
        """Use a private frame location for a complete, registered by-value aggregate."""
        ti = desc.get('typeDefinitionIndex')
        if (ti is None or desc['storage'] != 'struct' or desc.get('byRef') or desc.get('components')
                or desc.get('scalarAbiField') or self.md['types'][ti]['genericContainerIndex'] >= 0 or self.md['types'][ti]['flags'] & 0x10):
            return desc
        if 'opaqueI64' in desc:
            return dict(desc,storage='managed-i64')
        size = self.payload_size(ti)
        return dict(desc,frameValueBytes=size) if 8 < size <= 256 and size % 4 == 0 else desc

    def decorate(self, desc,owner):
        if desc.get('closedValueParameter'):
            return desc  # Only registered closed accessors can read this template.
        if desc['storage']=='reference' and not desc.get('byRef'):
            value=desc.get('genericArguments')
            if value is not None:
                try:value=self.closed_class_arguments(desc.get('genericDefinitionIndex'),value)
                except ValueError:return desc
            key=(owner,desc.get('typeDefinitionIndex'),desc.get('genericDefinitionIndex'),desc.get('identity'),arguments_key(value or[]))
            if key not in self.delegate_cache:
                self.delegate_cache[key]=None  # Recursive delegate signatures stay opaque.
                try:self.delegate_cache[key]=self.delegate_contract(desc,owner).get('delegateContract')
                except ValueError:pass
            if self.delegate_cache[key]:return dict(desc,delegateContract=self.delegate_cache[key])
        if desc['storage']!='struct':return desc
        ti=desc.get('typeDefinitionIndex')
        if ti is None:return desc
        if ti not in self.value_cache:
            self.value_cache[ti]={};self.scalar_value_cache[ti]=None  # recursive layouts remain opaque
            t=self.md['types'][ti];components=self.layout_for(ti,owner,unboxed=True)
            # Count storage from raw type flags, not the scalar IR decoder.
            # A record containing an unsupported member is an opaque value,
            # never a reason to abort unrelated hosts in the same batch.
            try:
                indices=[f['typeIndex']for f in self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]]
                if any(not 0<=i<self.type_count for i in indices):raise ValueError('Record component type outside registration')
                instance_count=sum(not bool(self.image.word(self.image.word(self.type_table+i*4)+4)&0x10)for i in indices)
            except ValueError as error:
                self.field_gaps.append(dict(typeIndex=ti,field=None,reason=str(error)));instance_count=-1
            has_default_constructor=any(m['name']=='.ctor' and not m['flags']&0x10 and not m['parameterCount'] for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])
            self.scalar_value_cache[ti]=scalar_record_field(components,instance_count,has_default_constructor)
            if not has_default_constructor and t['genericContainerIndex'] < 0:
                if any(f['storage'] == 'reference' for f in components.values()):
                    mixed = mixed_record(components, instance_count, self.payload_size(ti), t['flags'])
                    if mixed:
                        self.managed_values[ti] = dict(mixedRecord=mixed)
                elif instance_count == 1 and set(components) == {0} and self.payload_size(ti) == 8:
                    field = components[0]
                    if (field['storage'] in ('long','ulong') and field['sourceFieldReadonly']
                            and not field.get('targetApiAdapter')):
                        self.managed_values[ti] = dict(opaqueI64=field['metadataFieldIndex'])
                    elif not field['sourceFieldReadonly']:
                        from .wasm_value_abi import opaque_i64_payload
                        payload = opaque_i64_payload(components, instance_count, 8, t['flags'])
                        if payload is not None:
                            self.managed_values[ti] = dict(opaqueI64=payload)
            # Small public primitive value records only. Do not flatten refs,
            # padding, overlapping unions or private implementation layouts.
            if has_default_constructor or not components or len(components)>16 or len(components)!=instance_count or any(f['storage']!='float' or not re.search(r'^\s*public float '+re.escape(f['sourceName'])+r';',self.blocks[ti],re.M)for f in components.values()) or sorted(components)!=list(range(0,4*len(components),4)):
                components={}
            if not components and not self.scalar_value_cache[ti]:components=record_components(self.layout_for(ti,owner,unboxed=True),instance_count,has_default_constructor,lambda f:self.decorate(f,owner))
            self.value_cache[ti]=components
        if desc.get('byRef') and self.md['types'][ti]['genericContainerIndex']<0 and not self.md['types'][ti]['flags']&0x10:
            size=self.payload_size(ti)
            if 4<=size<=256 and size%4==0:
                info=self.md['types'][ti]
                components=self.value_cache[ti]
                if components and not supports_generic_value_copy(components,size,info['flags']):
                    # A component record that cannot move as one verified value keeps the per-component form.
                    return dict(desc,components=components)
                value=dict(desc,payloadBytes=size)
                if components:
                    # A frame slot for this reference then also needs the proven final stack restore.
                    value['components']=components
                if desc['byRef']=='out' and info['flags']&0x18==8:
                    # Include even inaccessible fields in the count. If any
                    # are absent from the verified layout, keep whole writes.
                    indices = [f['typeIndex'] for f in self.md['fields'][info['fieldStart']:info['fieldStart']+info['fieldCount']]]
                    try:
                        count = sum(not self.image.word(self.image.word(self.type_table+i*4)+4)&0x10
                                    for i in indices if 0<=i<self.type_count)
                        if all(0<=i<self.type_count for i in indices):
                            members = self.layout_for(ti,owner,unboxed=True)
                            value['outMembers'] = complete_out_members(members, ti, size, count)
                    except ValueError:
                        pass
                if desc['byRef']=='ref':
                    # Only a complete, registered layout can expose both the
                    # struct address and independently written members.
                    # Compiler captures may use AutoLayout. Only the enclosing
                    # source owner may reconcile their registered field identities.
                    capture = (capture_type_name(info.get('name',''),ti) is not None and
                               info['declaringIl2CppTypeIndex']==self.md['types'][owner]['byvalTypeIndex'])
                    exact=mixed_record(self.layout_for(ti,owner,unboxed=True),info['fieldCount'],size,
                                       info['flags'],include_reference_only=True,allow_auto=capture)
                    if exact:
                        value['frameReferenceLayout']=exact
                return value
        if desc.get('byRef'):return desc
        if self.scalar_value_cache[ti]:return dict(desc,scalarAbiField=self.scalar_value_cache[ti])
        if self.value_cache[ti]:return dict(desc,components=self.value_cache[ti])
        return dict(desc, **self.managed_values[ti]) if ti in self.managed_values else desc

    def delegate_contract(self, desc,owner):
        pass
        # Closed generic delegates (Action<int>) use the definition's Invoke with class arguments.
        ti=desc.get('typeDefinitionIndex',desc.get('genericDefinitionIndex'));generic=None
        if desc.get('typeDefinitionIndex')is None and desc.get('genericArguments')is not None:
            try:generic=(self.closed_class_arguments(ti,desc['genericArguments']),[])
            except ValueError:return desc
        if desc['storage']!='reference' or ti is None:return desc
        t=self.md['types'][ti]
        if t['parentTypeIndex']<0 or self.resolver.registered_type(t['parentTypeIndex'])['name']!='System.MulticastDelegate':return desc
        if self.delegate_layout is None:
            bases=[x for x in self.md['types']if x['namespace']=='System'and x['name']=='Delegate']
            if len(bases)!=1:raise ValueError('Delegate source layout is ambiguous')
            layout=self.layout_for(bases[0]['index'],owner)
            candidate={at:layout.get(at,{})for at in (12,20,32)}
            if any(candidate[at].get('sourceName')!=name or candidate[at].get('type')!='System.IntPtr'for at,name in [(12,'invoke_impl'),(20,'method'),(32,'method_code')]):raise ValueError('Delegate source dispatch offsets differ: '+repr([(at,f.get('sourceName'),f.get('type'))for at,f in candidate.items()]))
            self.delegate_layout=candidate  # Never publish a failed layout to another contract.
        inv=[x for x in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if x['name']=='Invoke']
        if len(inv)!=1 or inv[0]['parameterCount']>8 or inv[0]['genericContainerIndex']>=0:return desc
        parameters=[]
        for n in range(inv[0]['parameterCount']):
            pi=inv[0]['parameterStart']+n
            if pi<0 or(pi+1)*12>self.psize:raise ValueError('Delegate parameters outside metadata')
            try:parameter=self.decorate(self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0],owner,generic=generic),owner)
            except ValueError:return desc
            if parameter['storage']not in ('float','double','long','ulong','char','sbyte','byte','short','ushort','int','uint','bool','enum','reference') and not(parameter.get('components')or parameter.get('scalarAbiField')):return desc
            parameters.append(parameter)
        try:result=self.decorate(self.descriptor(inv[0]['returnTypeIndex'],owner,generic=generic),owner)
        except ValueError:return desc
        if result['storage']not in ('float','double','long','ulong','char','sbyte','byte','short','ushort','void','int','uint','bool','enum','reference') and not(result.get('components')or result.get('scalarAbiField')):return desc
        return dict(desc,delegateContract=dict(metadataMethodIndex=inv[0]['index'],typeDefinitionIndex=ti,result=result,parameters=parameters,layout=self.delegate_layout))

    def delegate_of(self, desc,owner):
        # The Invoke contract of a value known only by its type, such as one read back from a local.
        try:return self.delegate_contract({k:v for k,v in desc.items() if v is not None},owner).get('delegateContract')
        except ValueError:return None

    def value_type_definition(self, ti):
        seen=0
        while 0<=ti<len(self.md['types'])and seen<32:
            parent=self.md['types'][ti]['parentTypeIndex']
            if parent<0:return False
            p=self.resolver.registered_type(parent)
            if p.get('name')in ('System.ValueType','System.Enum'):return True
            ti=p.get('typeDefinitionIndex',-1);seen+=1
        return False

    def closed_reference(self, td):
        name=td.get('name','')
        if name in ('string','object') or td.get('typeKind') in (20,29) or name.endswith('[]'):return True
        if name in self.closed_primitives or 'genericParameterIndex'in td:return False
        ti=td.get('typeDefinitionIndex',td.get('definition',{}).get('typeDefinitionIndex'))
        return ti is not None and not self.value_type_definition(ti)

    def compact_value_size(self, ti, parents=(), *, allow_wide=False, no_padding=False):
        """Check every field and the total size against the registered value layout."""
        t=self.md['types'][ti]
        if (ti in parents or len(parents)>=8 or not self.value_type_definition(ti)
                or t['genericContainerIndex']>=0 or t['flags']&0x18!=8):
            return None
        size=self.payload_size(ti)
        fields=self.layout_for(ti,ti,unboxed=True)
        raw_fields=self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]
        actual=sum(not bool(self.image.word(self.image.word(self.type_table+f['typeIndex']*4)+4)&0x10) for f in raw_fields)
        if not 0<size<=244 or size%4 or not fields or len(fields)!=actual:
            return None
        end=0
        alignment=4
        for at,f in sorted(fields.items()):
            if f.get('sourceExplicitLayout') or f.get('byRef'):
                return None
            if f['storage']=='struct' and f.get('typeDefinitionIndex') is not None:
                width=self.compact_value_size(f['typeDefinitionIndex'],parents+(ti,),no_padding=no_padding)
                align=4
            else:
                access=MEMORY.get(f['storage'])
                width=1<<access[1] if access else None
                align=width
            if (not width or align>(8 if allow_wide else 4) or at<end or at%align or at+width>size
                    or no_padding and (at!=end or f['storage']=='enum')):
                return None
            alignment=max(alignment,align)
            end=at+width
        return size if (end if no_padding else (end+alignment-1)&-alignment)==size else None

    def sequential_generic_members(self, ti, arguments):
        """Read the instance template only for default-packed, sequential values."""
        entry = self.md['types'][ti]
        if entry['flags'] & 0x18 != 8 or not self.value_type_definition(ti):
            return []
        type_start, = struct.unpack_from('<I', self.raw, 8 + 19 * 8)
        bits, = struct.unpack_from('<I', self.raw, type_start + 88 * ti + 80)
        if bits & 0xffc0 != 0xc00:  # default packing and class size, no explicit size encoding
            return []
        members = []
        for field in self.md['fields'][entry['fieldStart']:entry['fieldStart'] + entry['fieldCount']]:
            address = self.image.word(self.type_table + field['typeIndex'] * 4)
            if not self.image.word(address + 4) & 0x10:
                raw = self.resolver.type(address)
                if raw.get('byRef') or raw.get('pinned'):
                    return []
                td = self.substitute(raw, (arguments, ()))
                members.append((field['index'], td))
        return members

    def closed_pair_value(self, ti, arguments):
        from .wasm_closed_value_layouts import pair_layout
        from .iterator_owners import field_type

        layout = pair_layout(ti, arguments, name=self.resolver.name, image=self.image_of,
                             members=self.sequential_generic_members, reference=self.closed_reference)
        if layout:
            name = field_type(self.resolver.name(ti) + '<' + ','.join(a['name'] for a in arguments) + '>')
            return dict(identity='closed:' + name, storage='struct', type=name, typeDefinitionIndex=ti,
                        genericDefinitionIndex=ti, genericArguments=list(arguments), payloadBytes=layout['bytes'])

    def dictionary_view_enumerator_value(self, ti, arguments):
        from .iterator_owners import field_type
        from .wasm_closed_value_layouts import dictionary_view_enumerator_layout

        view = self.resolver.registered_type(self.md['types'][ti]['declaringIl2CppTypeIndex'])
        view_index = view.get('typeDefinitionIndex')
        if view.get('typeKind') != 18 or view_index is None:
            return None
        parent = self.resolver.registered_type(self.md['types'][view_index]['declaringIl2CppTypeIndex'])
        parent_index = parent.get('typeDefinitionIndex')
        if parent.get('typeKind') != 18 or parent_index is None:
            return None
        native = dictionary_view_enumerator_layout(ti, view_index, parent_index, arguments, name=self.resolver.name,
            image=self.image_of, members=self.sequential_generic_members, reference=self.closed_reference)
        if native:
            name = field_type(self.resolver.name(ti) + '<' + ','.join(a['name'] for a in arguments) + '>')
            return dict(identity='closed:' + name, storage='struct', type=name, typeDefinitionIndex=ti,
                        genericDefinitionIndex=ti, genericArguments=list(arguments), payloadBytes=native['bytes'],
                        enumeratorLayout=dict(collectionDefinitionIndex=view_index, members=native['members']),
                        requireExactSlot=True)

    def collection_enumerator_value(self, ti, arguments):
        """Bind the closed sequential wasm32 payload of a core collection enumerator."""
        from .iterator_owners import field_type
        from .wasm_generic_facts import closed

        if not 0 <= ti < len(self.md['types']) or not arguments or not all(map(closed, arguments)):
            return None
        name = self.resolver.name(ti)
        collection = name.removesuffix('.Enumerator')
        if name == collection:
            return None
        from .wasm_closed_value_layouts import DICTIONARY_VIEWS

        if collection in DICTIONARY_VIEWS:
            return self.dictionary_view_enumerator_value(ti, arguments)
        list_type = collection == 'System.Collections.Generic.List`1'
        queue = collection == 'System.Collections.Generic.Queue`1'
        hash_set = collection == 'System.Collections.Generic.HashSet`1'
        core_image = self.image_of(ti)
        if collection == 'System.Collections.Generic.Dictionary`2':
            from .wasm_closed_value_layouts import dictionary_enumerator_layout

            entry = self.md['types'][ti]
            parent = self.resolver.registered_type(entry['declaringIl2CppTypeIndex'])
            parent_index = parent.get('typeDefinitionIndex')
            if parent.get('typeKind') != 18 or parent_index is None:
                return None
            native = dictionary_enumerator_layout(ti, parent_index, arguments, name=self.resolver.name,
                image=self.image_of, members=self.sequential_generic_members, reference=self.closed_reference)
            if not native:
                return None
            name = field_type(name + '<' + ','.join(a['name'] for a in arguments) + '>')
            layout = dict(collectionDefinitionIndex=parent_index, members=native['members'])
            return dict(identity='closed:' + name, storage='struct', type=name, typeDefinitionIndex=ti,
                        genericDefinitionIndex=ti, genericArguments=list(arguments), payloadBytes=native['bytes'],
                        enumeratorLayout=layout, requireExactSlot=True,
                        closedAggregateCurrent=dict(native['current'], typeDefinitionIndex=native['currentDefinitionIndex']))
        if len(arguments) != 1 or not ((list_type or queue) and core_image in ('mscorlib.dll', 'System.Private.CoreLib.dll')
                or hash_set and core_image in ('System.Core.dll', 'System.Collections.dll', 'System.Private.CoreLib.dll')):
            return None
        entry = self.md['types'][ti]
        if entry['flags'] & 0x18 != 8 or not self.value_type_definition(ti) or entry['fieldCount'] != 4:
            return None
        parent = self.resolver.registered_type(entry['declaringIl2CppTypeIndex'])
        if (parent.get('name') != collection or self.image_of(parent['typeDefinitionIndex']) != core_image):
            return None
        members = self.md['fields'][entry['fieldStart']:entry['fieldStart'] + entry['fieldCount']]
        types = [self.substitute(self.resolver.registered_type(f['typeIndex']), (arguments, ())) for f in members]
        if (not all(map(closed, types)) or any(self.image.word(self.image.word(self.type_table + f['typeIndex'] * 4) + 4) & 0x10 for f in members)
                or not exact_closed_parent(types[0], parent['typeDefinitionIndex'], arguments)
                or [t.get('typeKind') for t in types[1:3]] != [8, 8]
                or arguments_key(types[3:]) != arguments_key(arguments)):
            return None
        current = arguments[0]
        is_reference = self.closed_reference(current)
        if queue and (not is_reference or len(self.sequential_generic_members(ti, arguments)) != 4):
            return None
        # Four-byte primitives occupy the same final slot as a reference.
        primitive_word = hash_set and current.get('typeKind') in (8, 9, 12)
        width = 4 if is_reference or primitive_word else self.compact_value_size(current['typeDefinitionIndex']) if current.get('typeKind')==17 else None
        if width is None:
            return None
        name = field_type(self.resolver.name(ti) + '<' + current['name'] + '>')
        layout = dict(collectionDefinitionIndex=parent['typeDefinitionIndex'],
                      members=[dict(fieldIndex=f['index'], offset=4*n, width=width if n==3 else 4)
                               for n, f in enumerate(members)])
        result=dict(identity='closed:' + name, storage='struct', type=name, typeDefinitionIndex=ti,
                    genericDefinitionIndex=ti, genericArguments=list(arguments), payloadBytes=12+width, enumeratorLayout=layout)
        if queue:
            result['requireExactSlot'] = True
        return result if is_reference else dict(result,opaqueClosedValue=True)

    def closed_descriptor(self, td,owner,generic_record,*,return_buffer=False,by_ref=None,scalar_generic=False,wide_generic_reference=False):
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        opened=self.open_method_argument(td)if self.open_method_arguments else None
        if opened is not None:return opened
        name=td.get('name','')
        if name in self.closed_primitives:return dict(identity=name,storage=name,type=name,typeKind='closed')
        if name in ('string','object'):return dict(identity=name,storage='reference',type=name,typeKind='closed')
        rendered=csharp_type(name)
        if rendered is None:raise ValueError('Closed generic argument is not representable')
        if 'definition' in td:
            ti=td['definition']['typeDefinitionIndex']
            if self.value_type_definition(ti):raise ValueError('Generic state value is not a proven reference class')
            self.closed_reference_arguments[(rendered,ti)]=td['arguments']
            return dict(identity='closed:'+rendered,storage='reference',type=rendered,typeKind='closed',genericDefinitionIndex=ti,genericArguments=td['arguments'])
        if td.get('typeKind') in (20,29) or name.endswith('[]'):
            return dict(identity='closed:'+rendered,storage='reference',type=rendered,typeKind='closed')
        ti=td.get('typeDefinitionIndex')
        if ti is None:raise ValueError('Closed generic argument lacks a definition')
        if self.value_type_definition(ti):
            value=self.descriptor(self.md['types'][ti]['byvalTypeIndex'],owner)
            if value.get('enumUnderlying'):return value
            if by_ref and not td.get('byRef') and not td.get('pinned'):
                # The MethodDef already declares an address. Use the closed value's
                # identity and registered extent; never turn its ref into a value copy.
                size = self.compact_value_size(ti)
                if size is None and wide_generic_reference:
                    size = self.compact_value_size(ti, allow_wide=True)
                if size:
                    return dict(value,payloadBytes=size,closedValueReference=True)
            # Closed by-value arguments use a pointer to a proven frame copy.
            # An aggregate result uses a separate hidden destination.
            if generic_record:
                projected=self.decorate(value,owner)
                if (scalar_generic and projected.get('scalarAbiField') and not td.get('byRef')
                        and not td.get('pinned') and self.compact_value_size(ti, allow_wide=True) == 8):
                    return projected
                if supports_generic_value_copy(projected.get('components'),self.payload_size(ti),self.md['types'][ti]['flags']):
                    return projected
                record=projected.get('mixedRecord')
                if record:return dict(value,components=record['fields'])
                if (return_buffer and td.get('typeKind') == 17 and not td.get('byRef') and not td.get('pinned')
                        and self.md['types'][ti]['flags'] & 0x18 == 8):
                    whole = self.whole_value_parameter(projected)
                    if whole.get('frameValueBytes'):
                        return whole
            raise ValueError('Value-type generic argument requires separate lowering')
        return dict(identity='18:'+str(ti),storage='reference',type=rendered,typeDefinitionIndex=ti,typeKind=18)

    def definition_of(self, type_index):
        # Class/interface definition behind an Il2CppType (generic instances by their definition).
        try:registered=self.resolver.registered_type(type_index)
        except (ValueError,IndexError):return None
        return registered.get('typeDefinitionIndex',(registered.get('definition')or{}).get('typeDefinitionIndex'))

    def image_of(self, ti):
        names=[n for start,n in self.owner_images if start<=ti]
        return names[-1]if names else None

    def inherited_fields(self, owner,layout):
        # Fields a derived class may name through `this`; private base fields stay out.
        current=owner
        for _ in range(32):
            parent=self.md['types'][current]['parentTypeIndex']
            if parent<0:break
            base=self.definition_of(parent)
            if base is None:break
            if self.md['types'][base]['genericContainerIndex']>=0:
                current=base;continue   # generic base: its own fields depend on type arguments
            same=self.image_of(base)is not None and self.image_of(base)==self.image_of(owner)
            for at,f in self.layout_for(base,owner).items():
                vis=f.get('sourceFieldVisibility')
                if at not in layout and (vis in (4,5,6) or vis in (2,3) and same):layout[at]=f
            current=base
        return layout

    def unique_table_entry(self, caller, slot_and_type, *, native=False):
        slot, type_index = slot_and_type
        callee, _, segment = self.functions.get(slot, (None, None, None))
        signatures=self.declared_types if native else self.module_types
        if (not callee or callee['typeSignature'] != signatures[caller].get(type_index)
                or sum(slot in table for table in self.segment_slots.values()) != 1):
            return None
        if caller != segment:
            from .wasm_shared_events import table_binding
            try:
                table_binding(self.binding_imports[caller], self.binding_imports[segment])
            except ValueError:
                return None
        return callee, segment

    def initializer_alias(self, module, kind, index, typeIndex):
        from .wasm_metadata_guards import equivalent_initializer
        return equivalent_initializer(module, self.delegates[module]['initializer'],
                                      dict(kind=kind,index=index,typeIndex=typeIndex), self.modules, self.segment_slots, self.module_types)

    def call_adapter(self, module_sha,key):
        cache_key=module_sha,key
        if cache_key in self.adapter_cache:return self.adapter_cache[cache_key]
        self.adapter_cache[cache_key]=None
        kind,index,type_index=key
        if kind=='direct':sh=module_sha;cb=self.modules[sh].get(index);data=self.module_bytes[sh]
        else:cb,data,sh=self.functions.get(index,(None,None,None))
        if not cb or kind=='indirect'and self.module_types[module_sha].get(type_index)!=cb['typeSignature']:return None
        from grea.recovery.code.wasm.wasm_call_adapters import identify
        proof=identify(data[cb['offset']:cb['offset']+cb['bytes']],cb['typeSignature'],lambda fn:self.modules[sh].get(fn,{}).get('typeSignature'))
        if proof is None:return None
        callee=self.modules[sh][proof['functionIndex']]
        proof.update(source=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']),callee=dict(segmentSha256=sh,functionIndex=callee['functionIndex'],sha256=callee['sha256']))
        self.adapter_cache[cache_key]=proof;return proof

    def enumerator_table_forwarder(self, segment, body):
        """Follow a fixed table thunk only when it preserves the entire native call."""
        proof = self.generic_indirect_adapter(segment, ('direct', body['functionIndex'], 0), segment, body)
        if (proof and not proof['resultDropped'] and proof['calleeSignature'] == body['typeSignature']
                and proof['arguments'] == [dict(parameter=n) for n in range(len(body['typeSignature']['params']))]):
            return proof
        return None

    def active_split_table_entry(self, caller, slot, type_index):
        """Bind the active entry, permitting only proved split wait stubs below it."""
        from .wasm_shared_events import split_forwarder, table_binding

        body, _, segment = self.functions.get(slot, (None, None, None))
        if (not body or self.declared_types[caller].get(type_index) != body['typeSignature']
                or self.segment_slots[segment].get(slot) != body['functionIndex']):
            return None
        signature = body['typeSignature']
        shadows = []
        try:
            if caller != segment:
                table_binding(self.binding_imports[caller], self.binding_imports[segment])
            for holder, table in self.segment_slots.items():
                if slot not in table or holder == segment:
                    continue
                table_binding(self.binding_imports[holder], self.binding_imports[segment])
                stub = self.modules[holder].get(table[slot])
                if not stub or stub['bytes'] > 64 or stub['typeSignature'] != signature:
                    return None
                at = stub['offset']
                proof = split_forwarder(self.module_bytes[holder][at:at+stub['bytes']], signature,
                                        self.imports[holder], self.binding_imports[holder], self.declared_types[holder])
                shadows.append(dict(segmentSha256=holder, functionIndex=stub['functionIndex'],
                                    sha256=stub['sha256'], **proof))
        except (ValueError, KeyError, IndexError):
            return None
        return dict(tableSlot=slot, typeIndex=type_index, shadowedForwarders=shadows)

    def enumerator_loop(self, owner,module_sha,record,usages):
        """Prove the calls and reads of a value-type enumerator held in a frame (wasm_enumerator_loops):
        `GetEnumerator()` of a closed generic collection returning a value type, `MoveNext()` and `Dispose()`
        of that same closed type, and each read as an accessor of it whose one body is `return this.<offset>`."""
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        from grea.recovery.code.wasm.wasm_generic_facts import arguments_key
        def fail(reason):raise ValueError('Object IR enumerator: '+reason)
        def dead_context_forwarder(sh,fn):
            # `return f(a0, .., x)`: the arguments are forwarded, except that LLVM substitutes any value for a
            # hidden MethodInfo the callee never reads.
            from grea.recovery.code.wasm.wasm_record_structures import instructions
            from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter
            cb=self.modules.get(sh,{}).get(fn)
            if not cb or cb['bytes']>48:return None
            try:code,extra=instructions(self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
            except (ValueError,IndexError):return None
            n=len(cb['typeSignature']['params']);body=[r for r in code if r!=(0x0f,)]
            if extra or n<2 or len(body)!=n+2 or body[:n-1]!=[(0x20,i)for i in range(n-1)] or body[n][0]!=0x10 or body[-1]!=(0x0b,):return None
            if not(body[n-1][0]==0x41 or body[n-1][0]==0x20 and body[n-1][1]<n):return None
            callee=self.modules[sh].get(body[n][1])
            if not callee or callee['typeSignature']!=cb['typeSignature']:return None
            if not unused_entry_parameter(self.module_bytes[sh][callee['offset']:callee['offset']+callee['bytes']],n-1):return None
            return body[n][1]
        def implementation(key,definition,cargs,params,results):
            # The function the call reaches is registered for this method specification, itself or through forwarders.
            kind,index,_=key
            if kind=='direct':sh,fn=module_sha,index
            else:
                entry=self.functions.get(index)
                if not entry or not entry[0]:fail('call slot is unmapped')
                sh,fn=entry[2],entry[0]['functionIndex']
            cb=self.modules.get(sh,{}).get(fn)
            if not cb or cb['typeSignature']!=dict(params=[0x7f]*params,results=results):fail('callee WASM signature differs')
            path=fn;segment=sh;visited=set();table_forwarders=[]
            while True:
                matches=[c for c in self.generic_specs.get((segment,path),[])if self.method_spec(c)[0]==definition and self.shares(self.method_spec(c)[1],cargs)and not self.method_spec(c)[2]]
                if matches:break
                if len(visited)>=3:fail('forwarding chain exceeds budget')
                visited.add((segment,path))
                next_path=self.forwarded(segment,path)or dead_context_forwarder(segment,path)
                if next_path is None:
                    target=self.modules[segment][path]
                    forwarder=self.enumerator_table_forwarder(segment,target)
                    if forwarder:
                        table_forwarders.append(forwarder)
                        segment=forwarder['callee']['segmentSha256']
                        next_path=forwarder['callee']['functionIndex']
                if next_path is None or (segment,next_path) in visited:fail('callee does not implement '+self.resolver.name(self.md['methods'][definition]['declaringType'])+'.'+self.md['methods'][definition]['name']+' <'+', '.join(a.get('name','?')for a in cargs)+'>')
                path=next_path
            proof=dict(metadataMethodIndex=definition,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],sharedImplementation=path,methodSpecIndex=matches[0])
            if table_forwarders:
                implementation = self.modules[segment][path]
                for spec in matches:
                    slot = self.generic_slots.get(spec)
                    registered, _, holder = self.functions.get(slot, (None, None, None))
                    if holder != segment or registered['functionIndex'] != path:
                        continue
                    registration = self.active_split_table_entry(segment, slot, implementation['typeIndex'])
                    if registration is not None:
                        proof.update(methodSpecIndex=spec, registeredTableEntry=registration)
                        break
                else:
                    fail('forwarded enumerator callee lacks an active MethodSpec registration')
                if kind=='indirect':
                    table_proof=self.active_split_table_entry(module_sha,*key[1:])
                    if table_proof is None:fail('forwarded enumerator call lacks a proved active table binding')
                    proof['tableEntry']=table_proof
                proof.update(tableForwarders=table_forwarders,sharedImplementationSegment=segment)
            return proof
        get=usages.get('getInfo')
        if not get or get.get('kind')!='generic-method' or get['methodArguments']:fail('collection MethodInfo is not a method of a closed generic class')
        gm=self.md['methods'][get['metadataMethodIndex']];cargs=get['classArguments'];ti=gm['declaringType']
        if gm['name']!='GetEnumerator' or gm['flags']&0x10 or gm['parameterCount'] or gm['genericContainerIndex']>=0 or not cargs:fail('collection call is not GetEnumerator()')
        if not self.method_accessible(gm['flags']&7,ti,owner):fail('GetEnumerator is not accessible')
        returned=self.substitute(self.resolver.registered_type(gm['returnTypeIndex']),(cargs,[]))
        ei=(returned.get('definition')or returned).get('typeDefinitionIndex');eargs=returned.get('arguments',[])
        if ei is None or returned.get('byRef') or not self.value_type_definition(ei):fail('enumerator is not a value type')
        def member(usage,name,result_kind):
            if not usage or usage.get('kind')!='generic-method' or usage['methodArguments']:fail(name+' MethodInfo is not a method of a closed generic class')
            m=self.md['methods'][usage['metadataMethodIndex']]
            if m['name']!=name or m['declaringType']!=ei or m['flags']&0x10 or m['parameterCount'] or m['genericContainerIndex']>=0:fail('call is not '+name+'() of the enumerator type')
            if arguments_key(usage['classArguments'])!=arguments_key(eargs):fail(name+' belongs to another instantiation')
            if self.resolver.registered_type(m['returnTypeIndex'])['typeKind']!=result_kind:fail(name+' result type differs')
            if not self.method_accessible(m['flags']&7,ei,owner):fail(name+' is not accessible')
            return m['index']
        proof=dict(getEnumerator=implementation(record['getCall'],gm['index'],cargs,3,[]))
        get_source=proof['getEnumerator']
        collection_value = self.collection_enumerator_value(ei, eargs)
        requires_extent = (record.get('region') is None or record.get('reusedResultStorage')
                           or record.get('affineCurrentCopies') or record.get('boxedSnapshotAccesses')
                           or record.get('boxedResultAccesses') or get_source.get('tableForwarders'))
        if requires_extent or collection_value:
            if get_source.get('tableForwarders'):
                extent=self.aggregate_result_storage(get_source['sharedImplementationSegment'],get_source['sharedImplementation'],record['size'])
            else:
                extent=self.aggregate_result_storage(get_source['segmentSha256'],get_source['functionIndex'],record['size'])
            if not extent and requires_extent:fail('copied bytes differ from the complete original enumerator return storage')
            if extent:get_source['returnStorage']=extent
            if extent and collection_value and collection_value['payloadBytes']==record['size']:
                get_source['closedLayout'] = dict(type=collection_value['type'],
                                                  typeDefinitionIndex=collection_value['typeDefinitionIndex'],
                                                  **collection_value['enumeratorLayout'])
        if record.get('nativeFrameTransfers'):
            get_source['nativeFrameTransfers']=record['nativeFrameTransfers']
        if record.get('frameAliases'):
            get_source['frameAliases']=record['frameAliases']
        if record.get('affineCurrentCopies'):
            get_source['affineCurrentCopies']=record['affineCurrentCopies']
        if record.get('unusedFrameArguments'):
            get_source['unusedFrameArguments']=record['unusedFrameArguments']
        if record.get('nativeFrameAccessors'):
            get_source['nativeFrameAccessors']=record['nativeFrameAccessors']
        if record.get('boxedResultAccesses'):
            get_source['boxedResultAccesses']=record['boxedResultAccesses']
        if record.get('boxedSnapshotAccesses'):
            get_source['boxedSnapshotAccesses']=record['boxedSnapshotAccesses']
        move=member(usages.get('moveInfo'),'MoveNext',2)
        proof['moveNext']=[implementation(key,move,eargs,2,[0x7f])for key in record['moveCalls']]
        if record.get('disposeCall'):proof['dispose']=implementation(record['disposeCall'],member(usages.get('disposeInfo'),'Dispose',1),eargs,2,[])
        def member_of_value(offset,op,align):
            # `e.Current.Key`: an accessor of the enumerator that returns a value type by copying `this.<k> ..` to the
            # result, then an accessor of that value type that is `return this.<offset - k>`.
            from grea.recovery.code.wasm.wasm_record_structures import instructions
            from grea.recovery.code.wasm.wasm_enumerator_loops import copied_value_member, value_copy
            et=self.md['types'][ei];matches=[]
            for am in self.md['methods'][et['methodStart']:et['methodStart']+et['methodCount']]:
                if am['flags']&0x10 or am['parameterCount'] or am['genericContainerIndex']>=0 or not am['name'].startswith('get_') or not self.method_accessible(am['flags']&7,ei,owner):continue
                prop=self.property_of(am,am['index'],[])
                if prop is None or prop.get('propertyKind')!='get':continue
                bodies=self.closed_accessor_bodies(am['index'],eargs)
                split_slots=[]
                if len(bodies)>1:
                    from .wasm_shared_events import effective_entries
                    sites=[(spec,None,sh,fn) for sh,fn in bodies for spec in self.generic_specs.get((sh,fn),())
                           if self.method_spec(spec)[0]==am['index'] and not self.method_spec(spec)[2] and self.shares(self.method_spec(spec)[1],eargs)]
                    try:
                        effective=effective_entries(sites,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,self.imports,
                                                    self.binding_imports,abi=dict(params=[0x7f]*3,results=[]))
                    except (ValueError,IndexError,KeyError):continue
                    if not effective or {(sh,fn) for _,_,sh,fn in sites}!=bodies:continue
                    bodies={(sh,fn) for _,_,sh,fn in effective}
                    split_slots=[dict(methodSpecIndex=s,slot=sl,forwarders=forwarders)
                                 for (s,sl,_,_),forwarders in sorted(effective.items())]
                if len(bodies)!=1:continue
                bsh,bfn=next(iter(bodies));cb=self.modules.get(bsh,{}).get(bfn)
                if not cb or cb['bytes']>64 or cb['typeSignature']!=dict(params=[0x7f]*3,results=[]):continue
                try:code,extra=instructions(self.module_bytes[bsh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                except (ValueError,IndexError):continue
                copied=value_copy(code)
                if copied:
                    base,at=copied
                    if base<=offset<base+at:
                        value=self.substitute(self.resolver.registered_type(am['returnTypeIndex']),(eargs,[]))
                        vi=(value.get('definition')or value).get('typeDefinitionIndex')
                        if vi is None or value.get('byRef') or not self.value_type_definition(vi):continue
                        inner=self.inlined_read(owner,vi,offset-base,op,align,None,value.get('arguments',[]))
                        if (not inner and not value.get('arguments')
                                and not (am['flags']&0x40 and not am['flags']&0x20)
                                and value_copy(code,strict=True)==copied and 0<=base<=record['size']-at
                                and self.payload_size(vi)==at and self.md['types'][vi]['flags']&0x18==8):
                            field=self.layout_for(vi,owner,unboxed=True).get(offset-base,{})
                            inner=copied_value_member(field,vi,at,offset-base,op,align)
                        if inner:
                            accessor=dict(metadataMethodIndex=am['index'],segmentSha256=bsh,functionIndex=cb['functionIndex'],
                                          sha256=cb['sha256'],valueOffset=base,valueSize=at,member=inner['inlinedAccessor'])
                            if split_slots:accessor['registeredSlots']=split_slots
                            matches.append(dict(inner,target=prop['propertyName']+'.@'+inner['target'],inlinedAccessor=accessor))
            return matches[0]if len(matches)==1 else None
        current=[]
        for op,align,offset in record['reads']:
            found=self.inlined_read(owner,ei,offset,op,align,None,eargs)or member_of_value(offset,op,align)
            if not found:
                # Only after the exact shapes: one 32-bit half of a 64-bit member.
                from grea.recovery.code.wasm.wasm_enumerator_loops import wide_word_read
                found=wide_word_read(op,align,offset,lambda at,wide_op,wide_align:
                                     self.inlined_read(owner,ei,at,wide_op,wide_align,None,eargs)or member_of_value(at,wide_op,wide_align))
            if not found:fail('read at offset '+str(offset)+' is not an accessor of the enumerator')
            current.append(found)
        owner_definition=self.resolver.name(ti)
        owner_name=csharp_type(owner_definition);rendered=[csharp_type(a.get('name',''))for a in cargs]
        if owner_name is None or None in rendered:fail('collection type is not representable')
        from .wasm_closed_value_layouts import DICTIONARY_VIEWS

        collection = (csharp_type(owner_definition + '<' + ', '.join(a['name'] for a in cargs) + '>') if owner_definition in DICTIONARY_VIEWS
                      else owner_name + '<' + ', '.join(rendered) + '>')
        if collection is None:fail('collection type is not representable')
        plan=dict(target=dict(receiverTypeName=collection,receiverTypeIndex=ti,receiverClassArguments=cargs),
                  enumeratorType=returned.get('name'),current=current,evidence=proof)
        if 'sharedCleanup' in record:
            # A nested enumerator of a generic collection carries the enclosing
            # arguments in metadata. C# writes them on the enclosing type.
            name=self.resolver.name(ei)
            prefix=owner_definition+'.'
            member=name[len(prefix):] if name.startswith(prefix) else ''
            if not re.fullmatch(r'[A-Za-z_]\w*',member) or arguments_key(cargs)!=arguments_key(eargs):
                fail('shared cleanup enumerator has no proved nested C# type')
            plan['enumeratorDeclaration']=collection+'.@'+member
        return plan

    def derived_cast(self, sh,fn):
        """A checked reference cast built on a reviewed type test: returns its argument for null and for an
        instance, otherwise calls a function that does not return."""
        if (sh,fn) not in self.derived_casts:
            self.derived_casts[sh,fn]=None
            cast_body=self.modules.get(sh,{}).get(fn)
            if cast_body and cast_body['bytes'] <= 144 and not self.function_methods.get((sh, fn)):
                from .wasm_runtime_helpers import guarded_float_to_word, passthrough_target
                start = cast_body['offset']
                payload = self.module_bytes[sh][start:start+cast_body['bytes']]
                signature = cast_body['typeSignature']
                if signature == self.check_abis['metadata-value']:
                    reviewed = self.runtime_checks.get((sh, passthrough_target(payload, signature)))
                    if reviewed and reviewed['kind'] == 'metadata-value':
                        self.derived_casts[sh,fn] = dict(kind='metadata-value', sourceHelper=dict(segmentSha256=sh,
                                functionIndex=fn, sha256=cast_body['sha256'], forwardedTo=reviewed['sourceHelper']))
                conversion = guarded_float_to_word(payload, signature)
                if conversion:
                    self.derived_casts[sh,fn] = dict(kind='guarded-float-to-word', **conversion,
                                                sourceHelper=dict(segmentSha256=sh, functionIndex=fn, sha256=cast_body['sha256']))
            if cast_body and cast_body['bytes']<=96 and cast_body['typeSignature']==dict(params=[0x7f]*2,results=[0x7f]):
                from .wasm_event_accessors import checked_cast
                try:
                    cast_proof=checked_cast(self.module_bytes[sh][cast_body['offset']:cast_body['offset']+cast_body['bytes']],
                                            lambda n:self.runtime_checks.get((sh,n)),lambda n:self.modules[sh].get(n,{}).get('typeSignature'),True)
                    self.derived_casts[sh,fn]=dict(kind='checked-cast',exactClass=cast_proof['check']=='sealed-object-class',
                                              sourceHelper=dict(segmentSha256=sh,functionIndex=fn,sha256=cast_body['sha256'],**cast_proof))
                except (ValueError,IndexError):pass
                if self.derived_casts[sh,fn]is None:
                    # The other two-argument helpers recognised by their exact bodies: unbox and `ldvirtftn`.
                    from .wasm_runtime_helpers import unbox, virtual_lookup
                    def helper_callee(n):
                        callee=self.modules[sh].get(n)
                        return (callee['typeSignature'],self.module_bytes[sh][callee['offset']:callee['offset']+callee['bytes']])if callee else None
                    for helper_kind,prove in (('unbox',unbox),('virtual-method-lookup',virtual_lookup)):
                        try:
                            helper_proof=prove(self.module_bytes[sh][cast_body['offset']:cast_body['offset']+cast_body['bytes']],helper_callee)
                            self.derived_casts[sh,fn]=dict(kind=helper_kind,sourceHelper=dict(segmentSha256=sh,functionIndex=fn,sha256=cast_body['sha256'],**helper_proof));break
                        except ValueError:pass
        return self.derived_casts[sh,fn]

    def runtime_check(self, module_sha,key,derive=True):
        kind,index,type_index=key
        if kind=='direct':return self.runtime_checks.get((module_sha,index))or(self.derived_cast(module_sha,index)if derive else None)
        cb,_,sh=self.functions.get(index,(None,None,None))
        if not cb or self.module_types[module_sha].get(type_index)!=cb['typeSignature']:return None
        return self.runtime_checks.get((sh,cb['functionIndex']))or(self.derived_cast(sh,cb['functionIndex'])if derive else None)

    def frame_transfer(self, sh, fn, frame_size, dst, src, size, limit=1024):
        from .wasm_frame_zero import disjoint_copy_delegate, proves_transfer
        helper = self.modules[sh].get(fn)
        if (not helper or helper['bytes'] > 2048 or
                helper['typeSignature'] != dict(params=[0x7f]*3, results=[0x7f])):
            return None
        start = helper['offset']
        data = self.module_bytes[sh]
        code = data[start:start+helper['bytes']]
        proof = dict(segmentSha256=sh, functionIndex=fn, sha256=helper['sha256'])
        if src is not None and 0 < size <= limit and abs(src-dst) >= size:
            target = disjoint_copy_delegate(code)
            if target is not None:
                callee = self.modules[sh].get(target)
                if not callee or callee['typeSignature'] != helper['typeSignature'] or callee['bytes'] > 2048:
                    return None
                start = callee['offset']
                code = data[start:start+callee['bytes']]
                proof['disjointTarget'] = dict(functionIndex=target, sha256=callee['sha256'])
        if proves_transfer(code, frame_size, dst, src, size, limit):
            return proof

    def native_memory_slot(self, caller, slot_and_type):
        resolved = self.unique_table_entry(caller, slot_and_type, native=True)
        if resolved and caller != resolved[1]:
            memory = self.image.initialization_evidence
            if not memory:
                return None
            segments = {memory['definitionSegmentSha256'], *(b['segmentSha256'] for b in memory['bindings'])}
            if caller not in segments or resolved[1] not in segments:
                return None
        return resolved

    def frame_transfer_slot(self, caller, slot_and_type, frame_size, dst, src, size):
        resolved = self.native_memory_slot(caller,slot_and_type)
        if not resolved:
            return None
        slot, type_index = slot_and_type
        callee, segment = resolved
        proof = self.frame_transfer(segment, callee['functionIndex'], frame_size, dst, src, size)
        if proof:
            return dict(proof, tableSlot=slot, typeIndex=type_index, callerSegmentSha256=caller)

    def frame_copy_result(self, caller, key):
        from .wasm_frame_zero import returns_first_argument

        kind, index, type_index = key
        segment = caller
        if kind == 'direct':
            callee = self.modules[segment].get(index)
        else:
            resolved = self.native_memory_slot(caller, (index, type_index))
            if not resolved:
                return None
            callee, segment = resolved
        if (not callee or callee['bytes'] > 2048
                or callee['typeSignature'] != dict(params=[0x7f]*3, results=[0x7f])):
            return None
        start = callee['offset']
        if returns_first_argument(self.module_bytes[segment][start:start+callee['bytes']]):
            proof = dict(segmentSha256=segment, functionIndex=callee['functionIndex'], sha256=callee['sha256'])
            if kind == 'indirect':
                proof.update(tableSlot=index, typeIndex=type_index, callerSegmentSha256=caller)
            return proof

    def member_copy_helper(self, sh,key,dst,src,size):
        from .wasm_frame_zero import disjoint_copy_delegate, proves_member_copy
        kind,index,type_index=key
        if kind=='direct':
            body,data=self.modules[sh].get(index),self.module_bytes[sh]
        else:
            resolved = self.native_memory_slot(sh, (index, type_index))
            if not resolved:
                return None
            body, sh = resolved
            data = self.module_bytes[sh]
        signature=dict(params=[0x7f]*3,results=[0x7f])
        if not body or body['typeSignature']!=signature or body['bytes']>2048:
            return None
        code=data[body['offset']:body['offset']+body['bytes']]
        evidence=dict(segmentSha256=sh,functionIndex=body['functionIndex'],sha256=body['sha256'])
        if kind == 'indirect':
            evidence.update(tableSlot=index, typeIndex=type_index)
        target=disjoint_copy_delegate(code)
        if target is not None:
            callee=self.modules[sh].get(target)
            if not callee or callee['typeSignature']!=signature or callee['bytes']>2048:
                return None
            code=data[callee['offset']:callee['offset']+callee['bytes']]
            evidence['disjointTarget']=dict(functionIndex=target,sha256=callee['sha256'])
        return evidence if proves_member_copy(code,dst,src,size) else None

    def array_store_native(self, sh, key, ti):
        from .wasm_value_abi import array_copy_call
        size = self.payload_size(ti)
        if not 8 < size <= 256 or size % 4:
            return None
        kind, index, type_index = key
        if kind == 'direct':
            body, data = self.modules[sh].get(index), self.module_bytes[sh]
        else:
            signature = self.module_types[sh].get(type_index)
            body, data, sh = self.functions.get(index,(None,None,None))
            if not body or signature != body['typeSignature'] or self.slot_methods.get(index):
                return None
        if (not body or body['bytes'] > 96 or body['typeSignature'] != dict(params=[0x7f]*3,results=[])
                or self.function_methods.get((sh,body['functionIndex']))):
            return None
        call = array_copy_call(data[body['offset']:body['offset']+body['bytes']],size)
        copy = self.member_copy_helper(sh,call,0,0,size) if call else None
        if copy:
            return dict(stride=size,dataOffset=16,segmentSha256=sh,functionIndex=body['functionIndex'],
                        sha256=body['sha256'],copyHelper=copy)

    def frame_zero(self, sh, key, offset, size):
        from .wasm_frame_zero import zero_wrapper
        kind, index, type_index = key
        signature = dict(params=[0x7f]*2, results=[])
        if kind == 'direct':
            helper, data, segment = self.modules[sh].get(index), self.module_bytes[sh], sh
        elif kind == 'indirect':
            resolved = self.native_memory_slot(sh, (index, type_index))
            if not resolved:
                return None
            helper, segment = resolved
            data = self.module_bytes[segment]
        else:
            return None
        if not helper or helper['bytes'] > 32 or helper['typeSignature'] != signature:
            return None
        target = zero_wrapper(data[helper['offset']:helper['offset']+helper['bytes']])
        fill = self.frame_transfer(segment, target, offset+size, offset, None, size)
        if not fill:
            return None
        proof = dict(segmentSha256=segment, functionIndex=helper['functionIndex'], sha256=helper['sha256'],
                     fillFunctionIndex=target, fillSha256=fill['sha256'])
        if kind == 'indirect':proof.update(tableSlot=index,callerSegmentSha256=sh,typeIndex=type_index)
        return proof

    def aggregate_result_storage(self, sh, function, width):
        from .wasm_enumerator_loops import result_storage

        def describe(fn):
            body = self.modules[sh].get(fn)
            if body is not None:
                return (body['typeSignature'], self.module_bytes[sh][body['offset']:body['offset'] + body['bytes']],
                        dict(segmentSha256=sh,functionIndex=fn,sha256=body['sha256']))

        return result_storage(function, width, describe,
                              lambda fn, at, size: self.frame_zero(sh, ('direct', fn, 0), at, size),
                              lambda fn, frame, dst, src, size: self.frame_transfer(sh, fn, frame, dst, src, size),
                              types=self.module_types[sh].get,
                              indirect_fill=lambda key,space,dst,src,size:self.frame_transfer_slot(sh,key,space,dst,src,size),
                              indirect_zero=lambda key,at,count:self.frame_zero(sh,('indirect',*key),at,count)
                              if self.unique_table_entry(sh,key) else None)

    def property_of(self, cm,mi,ps):
        # v29 property entries own getter/setter ordinals; names alone are insufficient.
        ts,_=struct.unpack_from('<II',self.raw,8+19*8);at=ts+cm['declaringType']*88
        start=struct.unpack_from('<i',self.raw,at+44)[0];count=struct.unpack_from('<H',self.raw,at+66)[0]
        prop_start,prop_size=struct.unpack_from('<II',self.raw,8+4*8);matches=[]
        string_start,string_size=struct.unpack_from('<II',self.raw,8+2*8)
        for pi in range(start,start+count):
            if pi<0 or (pi+1)*20>prop_size:raise ValueError('Call property outside raw metadata')
            name,get,set_,attrs,token=struct.unpack_from('<IiiII',self.raw,prop_start+pi*20)
            if not 0<=name<string_size:raise ValueError('Call property name outside strings')
            end=self.raw.find(b'\0',string_start+name,string_start+string_size)
            if end<0:raise ValueError('Call property name unterminated')
            pname=self.raw[string_start+name:end].decode()
            which='get'if get>=0 and self.md['types'][cm['declaringType']]['methodStart']+get==mi else 'set'if set_>=0 and self.md['types'][cm['declaringType']]['methodStart']+set_==mi else None
            if which:matches.append((pname,which,token))
        if len(matches)!=1:return None
        pname,which,token=matches[0]
        if cm['name']!=which+'_'+pname or not re.fullmatch(r'[A-Za-z_]\w*',pname):return None
        indices=len(ps)-(0 if which=='get'else 1)
        if indices<0:return None
        # C#'s default Item property is an indexer, not an invocable get_Item method.
        # Other parameterized property names need a DefaultMember/IndexerName proof.
        string_indexer=(pname=='Chars' and which=='get' and indices==1 and ps[0].get('identity')=='int'
                        and self.resolver.name(cm['declaringType'])=='System.String'
                        and self.assembly_of(cm['declaringType']) in ('mscorlib.dll','System.Private.CoreLib.dll')
                        and self.resolver.registered_type(cm['returnTypeIndex']).get('typeKind')==3)
        if indices and (pname!='Item' and not string_indexer or cm['flags']&0x10):return None
        return dict(propertyName=pname,propertyKind=which,propertyToken=hex(token),propertyIndexParameters=indices)

    def result_getters(self, ti):
        """Read a sequential float record through public getters proved to be single field loads."""
        t = self.md['types'][ti]
        size = self.payload_size(ti)
        if (t['flags'] & 0x18 != 8 or t['genericContainerIndex'] >= 0 or ti not in self.blocks
                or not 8 <= size <= 64 or size % 4):
            return {}
        fields = self.layout_for(ti, ti, unboxed=True)
        if sorted(fields) != list(range(0, size, 4)) or any(f['storage'] != 'float' for f in fields.values()):
            return {}
        # Require all instance fields to be accounted for, including unsupported or overlapping ones.
        rows = self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]
        if sum(not (self.image.word(self.image.word(self.type_table + f['typeIndex'] * 4) + 4) & 0x10) for f in rows) != len(fields):
            return {}
        from .wasm_value_abi import float_getter_offset
        slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)', self.blocks[ti])
        methods = self.md['methods'][t['methodStart']:t['methodStart'] + t['methodCount']]
        if len(slots) != len(methods):
            return {}
        components = {}
        for m, slot in zip(methods, slots):
            if (slot == '-1' or not m['name'].startswith('get_') or m['parameterCount']
                    or m['flags'] & 7 != 6 or m['flags'] & (0x10 | 0x40) or m['genericContainerIndex'] >= 0):
                continue
            body, data, sha = self.functions.get(int(slot, 16), (None, None, None))
            if not body or body['bytes'] > 24 or body['typeSignature'] != dict(params=[0x7f, 0x7f], results=[0x7d]):
                continue
            if self.descriptor(m['returnTypeIndex'], ti)['storage'] != 'float':
                continue
            prop = self.property_of(m, m['index'], [])
            if not prop or prop['propertyKind'] != 'get':
                continue
            offset = float_getter_offset(data[body['offset']:body['offset'] + body['bytes']])
            if offset in fields:
                components.setdefault(offset, dict(fields[offset], target=prop['propertyName'],
                    getter=dict(method=m['index'], sha256=body['sha256'], segmentSha256=sha)))
        return components if components.keys() == fields.keys() else {}

    def writable_float_properties(self, ti):
        """Prove that a managed object initializer writes each original lane exactly once."""
        getters = self.result_getters(ti)
        if not getters:
            return {}
        t = self.md['types'][ti]
        methods = self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
        if any(m['name']=='.ctor' and not m['parameterCount'] and not m['flags']&0x10 for m in methods):
            return {}
        from .wasm_value_abi import float_setter_offset
        slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        matched = {}
        for m,slot in zip(methods,slots):
            if (slot=='-1' or not m['name'].startswith('set_') or m['parameterCount']!=1 or m['flags']&7!=6
                    or m['flags']&(0x10|0x40) or m['genericContainerIndex']>=0):
                continue
            body,data,segment = self.functions.get(int(slot,16),(None,None,None))
            pi = m['parameterStart']
            if (not body or body['bytes']>24 or body['typeSignature']!=dict(params=[0x7f,0x7d,0x7f],results=[])
                    or pi<0 or (pi+1)*12>self.psize or self.descriptor(m['returnTypeIndex'],ti)['storage']!='void'):
                continue
            param = self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0],ti,by_ref=True)
            if param['storage']!='float' or param.get('byRef'):
                continue
            at = float_setter_offset(data[body['offset']:body['offset']+body['bytes']])
            if at not in getters or getters[at].get('sourceFieldReadonly'):
                continue
            prop = self.property_of(m,m['index'],[param])
            get = getters[at]['getter']['method']
            reader = self.property_of(self.md['methods'][get],get,[])
            if (prop and reader and prop['propertyKind']=='set' and prop['propertyToken']==reader['propertyToken']
                    and prop['propertyName']==getters[at]['target']):
                matched[at] = dict(getters[at],setter=dict(method=m['index'],sha256=body['sha256'],
                                                           segmentSha256=segment,propertyToken=prop['propertyToken']))
        return matched if matched.keys()==getters.keys() else {}

    def scalar_payload_conversions(self, ti, field_index):
        """Bind public managed conversions that are native identities on the payload."""
        from .wasm_value_abi import i64_identity_conversion
        field = self.layout_for(ti,ti,unboxed=True).get(0,{})
        storage = field.get('storage')
        if field.get('metadataFieldIndex') != field_index or storage not in ('long','ulong') or ti not in self.blocks:
            return {}
        record = self.md['types'][ti]
        methods = self.md['methods'][record['methodStart']:record['methodStart']+record['methodCount']]
        slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if len(methods) != len(slots):
            return {}
        candidates = {'fromBits': [], 'toBits': []}
        for method, slot in zip(methods, slots):
            if (slot == '-1' or method['name'] not in ('op_Implicit','op_Explicit')
                    or method['flags'] & 0x857 != 0x816 or method['genericContainerIndex'] >= 0
                    or method['parameterCount'] != 1 or method['index'] in self.adapted_methods):
                continue
            index = method['parameterStart']
            if not 0 <= index < self.psize//12:
                continue
            native_slot = int(slot,16)
            body,data,segment = self.functions.get(native_slot,(None,None,None))
            if not body or body['bytes'] not in (4, 5):
                continue
            code = data[body['offset']:body['offset']+body['bytes']]
            if not i64_identity_conversion(code,body['typeSignature']):
                continue
            try:
                argument = self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+12*index+8)[0],ti,by_ref=True)
                result = self.descriptor(method['returnTypeIndex'],ti)
            except ValueError:
                continue
            if argument.get('byRef'):
                continue
            if argument['storage']==storage and result['storage']=='struct' and result.get('typeDefinitionIndex')==ti:
                direction = 'fromBits'
            elif result['storage']==storage and argument['storage']=='struct' and argument.get('typeDefinitionIndex')==ti:
                direction = 'toBits'
            else:
                continue
            candidates[direction].append(dict(method=method['index'],storage=storage,metadataFieldIndex=field_index,
                                              segmentSha256=segment,functionIndex=body['functionIndex'],
                                              sha256=body['sha256'],slot=native_slot))
        return {kind: matches[0] for kind,matches in candidates.items() if len(matches)==1}

    def scalar_payload_getters(self, ti,field_index):
        """Public properties with a complete, reproducible expression over the original payload."""
        from .wasm_value_abi import wide_property_transform
        t = self.md['types'][ti]
        field = self.layout_for(ti,ti,unboxed=True).get(0,{})
        if (field.get('metadataFieldIndex')!=field_index or field['storage'] not in ('long','ulong')
                or not field['sourceFieldReadonly'] or ti not in self.blocks):
            return ()
        methods = self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
        slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if len(methods)!=len(slots):
            return ()
        matches = []
        for m,slot in zip(methods,slots):
            if (slot=='-1' or not m['name'].startswith('get_') or m['parameterCount'] or m['flags']&7!=6
                    or m['flags']&(0x10|0x40) or m['genericContainerIndex']>=0):
                continue
            body,data,segment = self.functions.get(int(slot,16),(None,None,None))
            if not body or body['bytes']>32:
                continue
            ops = wide_property_transform(data[body['offset']:body['offset']+body['bytes']])
            if (ops is None or body['typeSignature']!=dict(params=[0x7f,0x7f],results=[0x7c if ops else 0x7e])
                    or self.descriptor(m['returnTypeIndex'],ti)['storage']!=('double' if ops else field['storage'])):
                continue
            prop = self.property_of(m,m['index'],[])
            if prop and prop['propertyKind']=='get':
                matches.append(dict(name=prop['propertyName'],propertyToken=prop['propertyToken'],method=m['index'],transform=ops,
                            metadataFieldIndex=field_index,functionIndex=body['functionIndex'],segmentSha256=segment,
                            sha256=body['sha256']))
        return tuple(matches)

    def method_spec(self, index):
        at=self.resolver.spec_table+index*12
        return self.image.word(at,True),self.resolver.inst(self.image.word(at+4,True)),self.resolver.inst(self.image.word(at+8,True))

    def enum_storage(self, td):
        ti=td.get('typeDefinitionIndex')
        if td.get('typeKind')!=17 or type(ti)is not int or not 0<=ti<len(self.md['types']) or td.get('byRef')or td.get('pinned'):return None
        try:return self.enum_layout(ti)
        except ValueError:return None

    def sharing_proofs(self, implemented,called):
        from grea.recovery.code.wasm.wasm_generic_sharing import argument_proofs
        return argument_proofs(implemented,called,self.closed_reference,self.enum_storage)

    def shares(self, implemented,called):
        return self.sharing_proofs(implemented,called)is not None

    def forwarded(self, sh,fn):
        cb=self.modules.get(sh,{}).get(fn)
        if not cb:return None
        from .wasm_runtime_helpers import passthrough_target
        target = passthrough_target(self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']], cb['typeSignature'])
        if target in self.modules[sh] and self.modules[sh][target]['typeSignature'] == cb['typeSignature']:
            return target
        return None

    def runtime_helper_alias(self, sh, key):
        kind, index, type_index = key
        if kind != 'indirect' or index not in self.functions:
            return None
        cb, _, holder = self.functions[index]
        if not cb or cb['typeSignature'] != self.module_types[sh].get(type_index):
            return None
        chain = []
        visited = set()
        while cb['functionIndex'] not in visited:
            fn = cb['functionIndex']
            matches = self.helper_keys.get((sh,holder,fn), ())
            if len(matches) == 1:
                return matches[0], chain
            if matches or cb['bytes'] > 96 or self.function_methods.get((holder,fn)):
                return None
            visited.add(fn)
            target = self.forwarded(holder,fn)
            if target is None:
                return None
            chain.append(dict(segmentSha256=holder,functionIndex=fn,sha256=cb['sha256']))
            cb = self.modules[holder][target]
        return None
