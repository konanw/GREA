"""Casts, array and element access, projected and closed fields, frame words and component reads/writes for the state IR.

Mixin of ``wasm_state_ir._Lower``; methods share the per-call state set by ``wasm_state_ir._lower``.
"""

from dataclasses import replace

from grea.recovery.code.wasm.source_signatures import array_parts
from grea.recovery.code.wasm.wasm_frame_receivers import frame_receiver, scalar_receiver_cell
from grea.recovery.code.wasm.wasm_state_ir_values import ARRAY_LENGTH, ELEMENT_SIZES, STRING_CHAR, STRING_LENGTH, Value, csharp_type, frame_aggregate_cell, rectangular_element_accessor
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, REINTERPRETED_READS, FieldWidthMismatch, field_at
from grea.recovery.code.wasm.wasm_value_abi import record_initializer

# Engine value types whose explicit layout overlays one word with byte components. A single aligned
# store of the whole word into an array element is the C# assignment of a constructed value; the
# components are taken little-endian, as the overlay defines them.
PACKED_VALUES = {'UnityEngine.Color32': dict(bytes=4, components=('byte', 'byte', 'byte', 'byte'))}


class FieldMethods:
    def value_parameter_member_address(self, value, offset):
        """Retain an exact address within the callee's by-value aggregate copy."""
        origin = value.reference_key
        if (value.storage != 'struct' or value.root != -5 or value.interior is not None
                or value.generic_definition is not None or not isinstance(origin, tuple)
                or origin[0] != 'parameter' or not self.value_copy_parameter or not self.value_layout):
            return None
        index = origin[1] - int(not self.static) - int(self.hidden)
        if not 0 <= index < len(self.parameters):
            return None
        parameter = self.parameters[index]
        if (parameter.get('byRef') or parameter['identity'] != value.identity
                or value.text != '@'+parameter['name'].lstrip('@')):
            return None
        layout = self.value_copy_parameter(parameter)
        size = layout.get('frameValueBytes') or (layout.get('mixedRecord') or {}).get('size')
        if not size or not 0 < offset < size:
            return None
        member = (self.value_layout(value.source_type_index) or {}).get(offset)
        if member is None:
            return None
        from .wasm_value_abi import direct_value_member
        width = ELEMENT_SIZES.get(member['storage'])
        if member['storage'] == 'struct':
            nested = self.value_copy_parameter(member)
            width = 8 if 'opaqueI64' in nested else nested.get('frameValueBytes')
        if (not width or offset + width > size or member.get('offset') != offset
                or not direct_value_member(member, value.source_type_index, store=True)
                or any(member.get(flag) for flag in ('accessViaSourceGetter', 'accessViaSourceSetter', 'closedGenericField'))):
            return None
        self.evidence.append(dict(instruction=self.ordinal, kind='value-parameter-member-address',
                                  parameter=index, metadataFieldIndex=member['metadataFieldIndex'],
                                  typeDefinitionIndex=value.source_type_index, offset=offset, bytes=width))
        return replace(value, storage='pointer', interior=offset, members={offset: member},
                       writable_receiver=True, value_parameter=index, reference_key=None)

    def static_value_receiver(self, base, desc):
        """The unadjusted static storage pointer can denote its offset-zero value field."""
        member = (base.members or {}).get(0)
        if (not desc or desc['storage'] != 'struct' or not member or member['storage'] != 'struct'
                or not base.writable_receiver or member.get('offset') != 0
                or not member.get('target') or member.get('metadataFieldIndex') is None
                or member.get('declaringTypeIndex') != base.source_type_index
                or desc.get('typeDefinitionIndex') is None
                or (member['identity'], member['type'], member.get('typeDefinitionIndex'))
                    != (desc['identity'], desc['type'], desc['typeDefinitionIndex'])
                or any(member.get(flag) for flag in ('sourceFieldReadonly', 'sourceExplicitLayout', 'readOnly',
                       'accessViaSourceGetter', 'accessViaSourceSetter', 'targetApiAdapter', 'eventBackingField',
                       'valueSetter', 'callSetter'))):
            return None
        receiver = self.location(replace(base, interior=0), dict(desc, byRef='ref'))
        self.evidence.append(dict(instruction=self.ordinal, kind='static-value-receiver', offset=0,
                                  metadataFieldIndex=member['metadataFieldIndex']))
        return receiver

    def value_location(self, v,desc,target=None):
        # Text of the value-type location an address denotes (frame local, field or element).
        if v.identity=='frame' and self.frame:
            at=v.constant or 0;slot=self.frame_slots.get(at)
            if (target and self.private_frame_views and self.frame_hints is not None
                    and (slot is None or (slot['identity'], slot['type']) == (desc['identity'], desc['type']))):
                from .wasm_frame_views import narrow_receiver_hint

                narrow_receiver_hint(self, at, desc)
            word = (target or {}).get('integralReceiverRead')
            if slot is None and self.frame_hints is not None and desc.get('scalarFrameBytes') == 8:
                cell = scalar_receiver_cell(desc)
                self.frame_hints.append((at, dict(size=8, alignment=8, fields={0:cell})))
            if slot is None and desc['storage']=='float' and at in self.frame_written and at in self.frame_used:
                return self.field(v,0,0x2a,2)[2]
            if slot is None and desc['storage']in ('int','uint','long','ulong'):
                size=8 if desc['storage']in ('long','ulong')else 4
                if all(at+n in self.frame_used and (at+n in self.frame_written
                        or word == desc['storage'] and self.raw_frame_word_written(at+n)) for n in range(0,size,4)):
                    bits=self.read_bits(v,0)
                    if size==8:bits='((ulong)('+bits+') | ((ulong)('+self.read_bits(v,4)+') << 32))'
                    return 'unchecked(('+desc['type']+')('+bits+'))'
            if getattr(self, 'frame_receiver_layout', None) and target and (slot is None or slot['identity'] != desc['identity']):
                if (slot is None and self.frame_hints is not None and
                        (desc['identity'], desc['storage'], desc['type']) == ('double','double','double')):
                    cell = dict(identity='double', storage='double', type='double')
                    self.frame_hints.append((at, dict(size=8, alignment=8, fields={0:cell})))
                receiver = frame_receiver(self, at, desc, target)
                if receiver is not None:
                    return receiver
            if slot is None or not self.typed_frame_cell_written(at,slot):raise ValueError('Object IR value receiver is not a written typed local')
            if slot['identity']!=desc['identity']:
                # The proven core integer formatter reads the four bytes as
                # an integer. Calling Enum.ToString would use the enum names.
                if word in ('int','uint') and word == desc['storage'] and slot['storage'] in ('enum','int','uint'):
                    if slot['storage'] == 'enum':
                        proof = dict(kind='enum-frame-integral-receiver', enumType=slot['type'])
                    else:
                        proof = dict(kind='frame-integral-receiver', sourceType=slot['type'])
                    self.evidence.append(dict(instruction=self.ordinal,offset=at,integerType=word,
                                              metadataMethodIndex=target['metadataMethodIndex'],**proof))
                    return 'unchecked(('+word+')greaSlot'+str(at)+')'
                raise ValueError('Object IR value receiver type differs')
            return 'greaSlot'+str(at)
        return self.location(v,dict(desc,byRef='ref'))

    def aggregate_frame_cell(self, at, desc, size, producer, *, argument=None):
        if not self.frame or self.partial or at < 0 or at % 4 or not 0 < size <= self.frame['size']-at:
            return None
        cell = frame_aggregate_cell(desc,size)
        if self.write_sites and producer is not None:
            self.write_sites.observe(producer,at,cell,argument=argument)
        if self.frame_hints is not None:
            layout=desc.get('frameReferenceLayout') if desc.get('byRef')=='ref' else None
            hint=dict(size=size,alignment=4,fields={0:cell})
            if layout:
                hint['referenceLayout']=layout
            self.frame_hints.append((at,hint))
        if not self.frame_records or self.frame_records.slots.get(at) != cell or self.frame_records.window(at,size) != [at]:
            return None
        return cell

    def whole_frame_value(self, v, desc, producer=None):
        size = desc['frameValueBytes']
        at = v.constant or 0
        if (not self.frame or v.identity != 'frame' or self.partial or at < 0 or at % 4 or at+size > self.frame['size']):
            raise ValueError('Object IR whole value lacks a bounded private frame location')
        if self.relocated_result and producer is self.code[self.relocated_result['producer']]:
            if (at,size)!=(self.relocated_result['sourceOffset'],self.relocated_result['bytes']):
                raise ValueError('Object IR frame result lifetime differs from its producer')
            at = self.relocated_result['offset']
            self.evidence.append(dict(instruction=self.ordinal,kind='frame-result-lifetime',**self.relocated_result))
        if self.aggregate_frame_cell(at,desc,size,producer) is None:
            raise ValueError('Object IR whole value lacks an exact private frame slot')
        return at

    def generic_default(self, desc):
        identity = desc.get('identity') or ''
        return identity.startswith('method-var:') or identity in getattr(self.open_context, 'default_identities', ())

    def cast(self, v,desc,*,call_argument=None):
        if desc.get('byRef'):return desc['byRef']+' '+self.location(v,desc,call_argument)
        if desc.get('frameValueBytes') and v.identity == 'frame':
            at = self.whole_frame_value(v,desc)
            if at not in self.frame_written:
                raise ValueError('Object IR whole value argument precedes its definite write')
            return 'greaSlot'+str(at)
        if self.open_context and desc['identity'].startswith(('class-var:','method-var:')) and v.identity != desc['identity'] and not (v.storage=='i32' and v.constant==0):
            raise ValueError('Value differs from the original open generic parameter')
        if v.interior is not None:raise ValueError('Object IR field address used as a value requires by-ref lowering')
        if self.object_abi and desc.get('components') and v.storage=='pointer':
            if v.identity not in ('frame','returnptr'):raise ValueError('Object IR struct argument lacks typed scratch address')
            if desc.get('mixedRecord'):
                start = v.constant or 0
                if v.identity != 'frame':
                    raise ValueError('Object IR mixed record requires a proved frame address')
                if self.frame_hints is not None:
                    self.frame_hints.append((start, desc['mixedRecord']))
                if not self.frame_records:
                    raise ValueError('Object IR mixed record requires a typed frame layout')
                self.frame_records.window(start, desc['mixedRecord']['size'])
            values={at:self.read_component(v,at,component)for at,component in sorted(desc['components'].items())}
            return record_initializer(desc,values)
        if v.identity==desc['identity']:return v.text
        if (self.object_abi and v.storage==desc['storage']=='reference' and v.source_type_index is not None
                and self.primitive_types and v.source_type_index==self.primitive_types.get('string')
                and v.type in ('string','System.String') and desc['identity']==desc.get('type')=='string'
                and v.allocation is None):
            return v.text
        if self.object_abi and desc.get('scalarAbiField'):
            f=desc['scalarAbiField']
            return 'new '+desc['type']+' { @'+f['target']+' = '+self.cast(v,f)+' }'
        if (v.storage==desc.get('storage')=='reference' and v.type and desc.get('type')
                and (v.type.endswith(']') or '<' in v.type) and v.interior is None and v.allocation is None):
            source_type=csharp_type(v.type)
            if source_type and source_type==csharp_type(desc['type']):
                return v.text
        if (v.storage==desc.get('storage')=='reference' and v.interior is None and v.allocation is None
                and desc.get('typeDefinitionIndex') is not None and desc.get('genericDefinitionIndex') is None):
            constraint=getattr(self.open_context,'interface_constraints',{}).get((v.identity,v.type,desc['typeDefinitionIndex']))
            if constraint is not None:
                self.evidence.append(dict(instruction=self.ordinal,kind='constrained-interface-conversion',typeParameter=v.type,
                    parameterIdentity=v.identity,constraintTypeIndex=constraint,interfaceTypeIndex=desc['typeDefinitionIndex']))
                return v.text
        if v.storage==desc.get('storage')=='reference'and self.receiver_compatible and v.source_type_index is not None and self.receiver_compatible(v.source_type_index,desc.get('typeDefinitionIndex')):return v.text
        if (v.storage == desc.get('storage') == 'reference' and desc.get('type') == 'object[]'
                and self.is_array(v) and v.type != 'object[]'):
            element = self.element_desc(v)
            if (element and element['storage'] == 'reference'
                    and not element['identity'].startswith(('class-var:', 'method-var:'))):
                self.evidence.append(dict(instruction=self.ordinal, kind='array-reference-covariance',
                                     fromType=v.type, toType=desc['type'], element=element['type']))
                return v.text
        if v.storage==desc.get('storage')=='reference'and self.reference_assignable and self.reference_assignable(dict(identity=v.identity,type=v.type,typeDefinitionIndex=v.source_type_index,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments),desc):
            self.evidence.append(dict(instruction=self.ordinal,kind='closed-reference-conversion',fromType=v.type,toType=desc.get('type')))
            return v.text
        if v.reaching_references and desc.get('storage')=='reference' and self.reference_assignable:
            target = csharp_type(desc.get('type',''))
            if target and all(item is None or self.reference_assignable(item,desc) for item in v.reaching_references):
                self.evidence.append(dict(instruction=self.ordinal,kind='reaching-reference-conversion',toType=target,
                                     fromTypes=[item['type'] if item else None for item in v.reaching_references]))
                return '(('+target+')'+v.text+')'
        if v.storage in ('i64','long','ulong') and desc.get('storage') in ('long','ulong'):
            return 'unchecked(('+desc['type']+')('+v.text+'))'
        if self.object_abi and desc['storage']=='managed-i64' and v.storage in ('i64','long','ulong'):
            conversion = self.scalar_payload_conversion(desc,'fromBits')
            if conversion:
                bits = 'unchecked(('+conversion['storage']+')('+v.text+'))'
                return 'unchecked(('+desc['type']+')('+bits+'))'
        if self.object_abi and v.storage=='managed-i64' and desc['storage'] in ('long','ulong'):
            return 'unchecked(('+desc['type']+')('+self.wide(v)+'))'
        if v.storage in ('i32','char','sbyte','byte','short','ushort'):
            if desc['storage']in ('int','uint','enum','char','sbyte','byte','short','ushort'):return 'unchecked(('+desc['type']+')('+v.text+'))'
            if desc['storage']=='bool':return '('+v.text+' != 0)'
            if desc['storage']=='reference' and v.constant==0:
                return 'default('+desc['type']+')' if desc.get('qualifiedNull') or self.generic_default(desc) else 'null'
        if (self.object_abi and desc['storage']=='reference' and v.nullable_word_web is not None
                and v.interior is None and v.allocation is None):
            from .wasm_state_ir_values import _RetryLocalType
            local_type = {key:desc[key] for key in ('identity','storage','type','typeDefinitionIndex',
                          'genericDefinitionIndex','genericArguments') if key in desc}
            raise _RetryLocalType(v.nullable_word_web,local_type)
        if self.object_abi and v.storage=='reference'==desc.get('storage') and v.interior is None and v.allocation is None and desc.get('type')in ('object','System.Object'):
            # Other class/interface conversions require the source ancestry
            # proof above; an interface flag alone proves no assignability.
            self.evidence.append(dict(instruction=self.ordinal,kind='implicit-reference-conversion',fromType=v.type,toType=desc.get('type')))
            return v.text
        if self.object_abi and v.storage in self.integral_storage+('bool',) and v.interior is None:
            # IL keeps these as int32 bits; the source spelled an explicit cast
            # (Roslyn folds `b ? 1 : 0` to the bool itself).
            if desc.get('storage')in self.integral_storage:return 'unchecked(('+desc['type']+')('+self.integer(v)+'))'
            if desc.get('storage')=='bool':return '('+self.integer(v)+' != 0)'
        raise ValueError('State IR value/target identities differ: '+self.describe(v)+' -> '+str(desc.get('storage'))+(' generic'if desc.get('type')and'<'in desc['type']else'')+(' ['+str(v.type)+' -> '+str(desc.get('type'))+']'if v.storage=='reference'else''))

    def payload_property(self, v, transform):
        desc = self.value_descriptor(v.source_type_index) if self.value_descriptor and v.storage=='managed-i64' else None
        if desc and desc['identity']==v.identity:
            for prop in desc.get('scalarPayloadGetters',()):
                if prop['transform']==transform and desc.get('opaqueI64')==prop['metadataFieldIndex']:
                    self.dependencies.add(prop['method'])
                    self.evidence.append(dict(instruction=self.ordinal,kind='managed-scalar-payload',getter=prop))
                    return v.text+'.@'+prop['name']

    def scalar_payload_conversion(self, desc, direction):
        source = self.value_descriptor(desc.get('typeDefinitionIndex')) if self.value_descriptor else None
        if source and source['identity']==desc['identity'] and source['type']==desc.get('type'):
            proof = source.get('scalarPayloadConversions',{}).get(direction)
            if proof and proof['method'] != self.source_method and proof['metadataFieldIndex']==source.get('opaqueI64'):
                self.dependencies.add(proof['method'])
                self.evidence.append(dict(instruction=self.ordinal,kind='managed-scalar-conversion',
                                          direction=direction,source=proof))
                return proof

    def wide(self, v):
        expr = self.payload_property(v,())
        if expr:
            return 'unchecked((ulong)('+expr+'))'
        if v.storage=='managed-i64':
            conversion = self.scalar_payload_conversion(dict(typeDefinitionIndex=v.source_type_index,
                                                             identity=v.identity,type=v.type),'toBits')
            if conversion:
                return 'unchecked((ulong)(('+conversion['storage']+')('+v.text+')))'
        if v.storage not in ('i64','long','ulong'):raise ValueError('State IR numeric operand is not i64')
        return 'unchecked((ulong)('+v.text+'))'

    def is_array(self, v):
        return (v.storage in ('reference','pointer') and v.element is None and bool(v.type) and v.type.endswith(']')
                and array_parts(v.type)[1][:1]==('[]',) and v.identity not in ('type-info','static-fields','frame'))

    def is_string(self, v):
        return v.storage in ('reference','pointer') and v.element is None and v.type=='string' and v.identity not in ('type-info','static-fields','frame')

    def rectangular_array_rank(self, v):
        if (v.storage not in ('reference','pointer') or v.element is not None or not v.type or not v.type.endswith(']')
                or v.identity in ('type-info','static-fields','frame')):
            return None
        _, ranks = array_parts(v.type)
        if ranks and len(ranks[0])>2:
            return len(ranks[0])-1

    def is_sequence(self, v):return self.is_array(v) or self.is_string(v) or self.rectangular_array_rank(v) is not None

    def element_desc(self, array):
        if array.type=='string':return STRING_CHAR
        return self.array_element(array.type)if self.array_element else None

    def array_field(self, array,index,layout,member,op,align,store):
        ti = self.element_desc(array)['typeDefinitionIndex']
        item = None
        if member not in layout['fields'] and not store and self.value_read:
            item = self.value_read(ti,member,op,align)
            if item:
                proof = item['inlinedAccessor']
                self.dependencies.add(proof['metadataMethodIndex'])
                self.evidence.append(dict(instruction=self.ordinal,kind='value-array-getter',source=proof))
        if item is None:
            item=field_at(layout['fields'],member,op,align,store=store)
        if store and (item.get('sourceFieldVisibility')!=6 or item.get('sourceFieldReadonly')
                      or item.get('getter') or item.get('readOnly') or item.get('sourceExplicitLayout')):
            raise ValueError('Object IR value array member is not a writable source field')
        if 'getter' in item:
            self.dependencies.add(item['getter']['method'])
            self.evidence.append(dict(instruction=self.ordinal,kind='value-array-getter',source=item['getter']))
        elif not item.get('inlinedAccessor'):
            self.dependencies.require_field(item)
        self.evidence.append(dict(instruction=self.ordinal,kind='value-array-field-write' if store else 'value-array-field-read',
                             typeIndex=ti,index=index,offset=member,
                             **({'memberPath':item['arrayMemberPath']} if 'arrayMemberPath' in item else {})))
        text=array.text+'['+str(index)+'].@'+item['target']
        return item,-4,text

    def element_access(self, array,index,factor,at,op,align,store):
        desc=self.element_desc(array);data=12 if array.type=='string'else 16
        if desc is None:raise ValueError('Object IR array element type unavailable: '+str(array.type))
        if store and desc.get('readOnly'):raise ValueError('Object IR store into an immutable string')
        layout=desc.get('arrayValueLayout')
        if layout and factor==layout['stride'] and data<=at<data+factor:
            return self.array_field(array,index,layout,at-data,op,align,store)
        size=ELEMENT_SIZES.get(desc['storage'])
        packed=self.packed_value(desc,op,align,store)
        if size is None and packed and factor==packed['bytes'] and at==data:
            return self.packed_element(array,index,packed,desc)
        if size is None or factor!=size or at!=data:raise ValueError('Object IR array element address differs from element size')
        member=field_at({data:desc},data,op,align,store=store)
        rank=self.rectangular_array_rank(array)
        if rank:
            if desc['storage'] not in ('bool','char','sbyte','byte','short','ushort','int','uint','long','ulong','float','double'):
                raise ValueError('Rectangular array offset requires a registered primitive element')
            if array.type not in self.rectangular_accessors:
                name='greaRectangularElement'+str(len(self.rectangular_accessors))
                self.rectangular_accessors[array.type]=(name,rectangular_element_accessor(name,array.type,desc['type'],rank))
            name=self.rectangular_accessors[array.type][0]
            self.evidence.append(dict(instruction=self.ordinal,kind='rectangular-array-element',type=array.type,rank=rank,
                                 elementBytes=size,dataOffset=at,store=store))
            return member,-4,name+'('+array.text+', '+index+')'
        return member,-4,array.text+'['+index+']'

    def closed_field(self, base,offset,op,align,store):
        if not self.closed_reference_layout or base.storage!='reference':return None
        ti=base.generic_definition if base.generic_definition is not None else base.source_type_index
        if ti is None:return None
        layout=self.closed_reference_layout(ti,base.generic_arguments if base.generic_definition is not None else [])
        if offset not in layout:return None
        return self.field(replace(base,members={offset:layout[offset]},interior=None,root=-4),offset,op,align,store)

    def closed_setter(self, base,offset,op,align,store):
        if (store and self.inlined_write and base.storage=='reference' and base.generic_definition is not None
                and base.generic_arguments and base.interior is None):
            got = self.inlined_write(base.generic_definition,offset,op,align,base.generic_arguments)
            if got:
                proof = got['inlinedAccessor']
                self.dependencies.add(proof['metadataMethodIndex'])
                self.evidence.append(dict(instruction=self.ordinal,kind='inlined-accessor',offset=offset,**proof))
                return got,-4,base.text+'.@'+got['target']

    def projected_field(self, base,offset,op,align,store,value_load,value_store):
        if (not self.instance_field or base.storage!='reference' or base.generic_definition is not None or
                base.source_type_index is None or base.allocation is not None or base.identity=='static-fields'):
            return None
        f=self.instance_field(base.source_type_index,offset)
        if not f:
            return None
        component=f.get('accessorComponent')
        proof=f['fieldAccessor']
        if proof.get('valueGetter'):
            if store and value_store:
                proof=f.get('fieldValueSetter')
                if not proof or not proof.get('valueSetter'):
                    return None
            elif store or not value_load:
                return None
        if store and (proof.get('readonly') or component and component['readonly']):
            return None
        field_at({offset:f},offset,op,align,store=store)
        self.field_accessors[proof['metadataFieldIndex'],proof['member']]=proof
        suffix='.@'+component['target'] if component else ''
        self.evidence.append(dict(kind='source-instance-field-access',instruction=self.ordinal,metadataFieldIndex=proof['metadataFieldIndex'],
                             receiverTypeIndex=base.source_type_index,declaringTypeIndex=proof['typeIndex'],
                             opcode=op,alignment=align,offset=offset,store=store,**({'component':component} if component else {})))
        return f,-4,'(('+proof['owner']+')'+base.text+').@'+proof['member']+suffix

    def projected_field_method(self, base,offset,rows,index):
        # Hoisted local aliases are permitted only when every reaching use is
        # one of the original method's receiver loads. The receiver is read once.
        if (not self.instance_field_methods or not self.general or base.storage!='reference'
                or base.source_type_index is None or base.interior is not None
                or base.allocation is not None or base.generic_definition is not None):
            return None
        first = index+1
        if first>=len(rows) or rows[first][0]!=0x21:
            return None
        definition=rows[first]
        web=self.webs.get(self.def_web.get(id(definition)))
        if not web or len(web['defs'])!=1:
            return None
        receiver=(0x20,definition[1])
        matches=[]
        for candidate in self.instance_field_methods(base.source_type_index,offset) or ():
            native=candidate['nativeBody']
            span=rows[first+1:first+1+len(native)]
            if any(r[0]==0x20 and r!=receiver for r in span):
                continue
            translated=[(0x20,0) if r==receiver else r for r in span]
            if translated==native and {id(r) for r in span if r==receiver}==web['reads'].keys():
                matches.append((candidate,1+len(native)))
        if len(matches)==1:
            return matches[0]

    def enumerator_member(self, base, at):
        layout = base.members if base.members is not None else self.fields if base.source_type_index == self.owner_index else {}
        member = layout.get(at)
        if (member and member.get('enumeratorLayout') and base.source_type_index == member.get('declaringTypeIndex')
                and not any(member.get(k) for k in ('sourceExplicitLayout','targetApiAdapter','sourceFieldReadonly'))):
            return member

    def enumerator_read(self, member, expression, offset, op, align):
        if not self.inlined_read or offset != member['payloadBytes'] - 4:
            return None
        ti = member['typeDefinitionIndex']
        accessor = self.inlined_read(ti, offset, op, align, (ti, member['genericArguments']))
        if accessor and accessor['target'] == 'Current':
            proof = accessor['inlinedAccessor']
            self.dependencies.add(proof['metadataMethodIndex'])
            self.evidence.append(dict(instruction=self.ordinal,kind='closed-enumerator-current',offset=offset,source=proof))
            return accessor, -4, expression + '.Current'

    def raw_frame_word_written(self, offset):
        if offset in self.frame_written:
            return True
        return ((offset in self.frame_used or offset in self.frame_slots)
                and all(offset+n in self.active_frame_reads for n in range(4)))

    def typed_frame_cell_written(self, offset, slot):
        if offset in self.frame_written:
            return True
        # The byte proof covers the original access across labels and loop
        # edges. Only reuse it for the exact cell in the validated frame plan.
        if self.frame_records is None or self.frame_records.slots.get(offset) != slot:
            return False
        width = self.field_size(slot)
        return self.frame_records.window(offset, width) == [offset] and all(
            byte in self.active_frame_reads for byte in range(offset, offset + width))

    def raw_zero_word_part(self, base, offset, align, width):
        if base.identity != 'frame' or not self.frame_records or align > width - 1:
            return None
        at = (base.constant or 0) + offset
        start = at & ~3
        slot = self.frame_records.slots.get(start, {})
        if not slot.get('rawZeroWord') or at + width > start + 4 or at % (1 << align):
            return None
        if not self.typed_frame_cell_written(start, slot):
            raise ValueError('Object IR partial raw word access precedes definite write')
        return start, 8 * (at - start)

    def field(self, base,offset,op,align,store=False,store_type=None,*,value_load=False,value_store=False):
        try:
            return self.exact_field(base,offset,op,align,store,store_type,value_load=value_load,value_store=value_store)
        except FieldWidthMismatch as mismatch:
            reinterpreted=None if store else REINTERPRETED_READS.get((mismatch.storage,op))
            natural=MEMORY.get(mismatch.storage)
            if not reinterpreted or not natural or align>MEMORY[reinterpreted[0]][1]:
                raise
            info,root,path=self.exact_field(base,offset,natural[0],natural[1],value_load=value_load)
            if info.get('storage')!=mismatch.storage:
                raise
            kind,template=reinterpreted
            self.evidence.append(dict(instruction=self.ordinal,kind='reinterpreted-field-read',offset=offset,
                                      stored=mismatch.storage,load=hex(op),readAs=kind,metadataFieldIndex=info.get('metadataFieldIndex')))
            return dict(identity=kind,storage=kind,type=kind),root,template.format(path)

    def exact_field(self, base,offset,op,align,store=False,store_type=None,*,value_load=False,value_store=False):
        if base.boxed_value:
            desc = base.boxed_value['loads'].get((op, align, offset))
            if store or desc is None:
                raise ValueError('Object IR saved unbox address has an unsupported use')
            text = '((' + base.boxed_value['type'] + ')' + base.text + ')'
            if desc['storage'] == 'i32':
                shift = ' >> 32' if offset else ''
                text = 'unchecked((int)(' + text + shift + '))'
            return desc, -4, text
        if base.parameter_location is not None:
            p=base.parameter_location
            if p.descriptor['storage']=='struct':
                if store:
                    p.require_writable()
                from .wasm_value_abi import direct_value_member
                at=offset+(base.interior or 0)
                ti=p.descriptor['typeDefinitionIndex']
                members=self.value_layout(ti) if self.value_layout else None
                member=(members or {}).get(at, {})
                leaf=member.get('scalarAbiField') if not store else None
                if leaf:
                    leaf_ti=member.get('typeDefinitionIndex')
                    if (leaf.get('offset')!=0 or not direct_value_member(leaf, leaf_ti, store=False)
                            or MEMORY.get(leaf.get('storage'), ())[:2]!=(op,align)):
                        raise ValueError('Source aggregate scalar member load differs from the registered layout')
                width=ELEMENT_SIZES.get((leaf or member).get('storage'))
                if (not width or not 0<=at<=p.descriptor['payloadBytes']-width
                        or not direct_value_member(member, ti, store=store)):
                    raise ValueError('Source aggregate field access requires a proved member layout')
                assign=store and at in p.descriptor.get('outMembers', ())
                if not assign:
                    p.require_written(self.frame_written, at if not store else None)
                receiver=replace(base,parameter_location=None,interior=None,storage='struct',identity=p.descriptor['identity'],
                                 source_type_index=ti,members=members)
                field = self.field(receiver,at,op,align,store,store_type,value_load=value_load,value_store=value_store)
                if leaf and field[0].get('metadataFieldIndex')!=leaf['metadataFieldIndex']:
                    raise ValueError('Source aggregate scalar member load did not resolve to its original field')
                if self.out_flow:
                    self.out_flow.access(p, store=assign, member=at if assign or not store else None)
                if assign:
                    self.frame_written.update(p.write_keys(at))
                self.evidence.append(dict(instruction=self.ordinal,kind='aggregate-parameter-member',parameter=p.index,
                                     typeDefinitionIndex=ti,metadataFieldIndex=member['metadataFieldIndex'],offset=at,store=store,
                                     **({'scalarPayloadField':leaf['metadataFieldIndex']} if leaf else {})))
                return field
            desc=p.access(offset+(base.interior or 0),op,align,store,self.frame_written)
            if self.out_flow:self.out_flow.access(p,store=store)
            self.evidence.append(dict(instruction=self.ordinal,kind='source-parameter-write'if store else'source-parameter-read',parameter=p.index,byRef=p.descriptor['byRef'],type=desc['type']))
            return desc,-5,base.text
        if base.element is not None:
            e=base.element
            return self.element_access(e['array'],e['index'],e['factor'],offset+(base.interior or 0),op,align,store)
        if self.is_sequence(base):
            at=offset+(base.interior or 0);data=12 if base.type=='string'else 16
            if at>=data:
                desc=self.element_desc(base)
                if desc and desc.get('arrayValueLayout'):
                    layout=desc['arrayValueLayout']
                    index, member=divmod(at-data,layout['stride'])
                    return self.array_field(base,index,layout,member,op,align,store)
                size=ELEMENT_SIZES.get(desc['storage'])if desc else None
                packed=self.packed_value(desc,op,align,store)
                if not size and packed and (at-data)%packed['bytes']==0:
                    return self.packed_element(replace(base,interior=None),str((at-data)//packed['bytes']),packed,desc)
                if not size or (at-data)%size:raise ValueError('Object IR constant array element offset differs from element size')
                return self.element_access(replace(base,interior=None),str((at-data)//size),size,data,op,align,store)
            if base.members is None and base.interior is None:base=replace(base,members=STRING_LENGTH if base.type=='string'else ARRAY_LENGTH,root=-4)
        if base.members is None and self.reference_layout and base.storage=='reference' and base.source_type_index is not None:
            base=replace(base,members=self.reference_layout(base.source_type_index),root=-4)
        if (self.object_abi and not store and base.members is None and self.value_layout and base.storage=='struct'
                and base.source_type_index is not None and base.generic_definition is None and base.interior is None):
            members=self.value_layout(base.source_type_index)
            if members and offset in members and not members[offset].get('sourceExplicitLayout'):
                found=self.field(replace(base,members=members,root=-4),offset,op,align)
                self.evidence.append(dict(instruction=self.ordinal,kind='unboxed-value-field-read',
                                     typeIndex=base.source_type_index,offset=offset))
                return found
        if base.identity == 'frame' and self.frame_records:
            at = (base.constant or 0) + offset
            narrow = {0x2c: 'sbyte', 0x2d: 'byte', 0x2e: 'short', 0x2f: 'ushort'}.get(op)
            if not store and narrow:
                part = self.raw_zero_word_part(base, offset, align, ELEMENT_SIZES[narrow])
                if part:
                    start, shift = part
                    desc = dict(identity=narrow, storage=narrow, type=narrow)
                    text = f'unchecked(({narrow})(greaSlot{start} >> {shift}))'
                    self.evidence.append(dict(instruction=self.ordinal, kind='raw-zero-word-part-load',
                                              offset=at, bytes=ELEMENT_SIZES[narrow], wordOffset=start))
                    return desc, -3, text
            if not store:
                member = self.frame_slots.get(at - 12)
                if member and member.get('enumeratorLayout') and at - 12 in self.frame_written:
                    got = self.enumerator_read(member, 'greaSlot' + str(at - 12), 12, op, align)
                    if got:
                        return got
            width = {0x28:4,0x29:8,0x2a:4,0x2b:8,0x2c:1,0x2d:1,0x2e:2,0x2f:2,
                     0x36:4,0x37:8,0x38:4,0x39:8,0x3a:1,0x3b:2}.get(op)
            if width and self.frame_records.touches(at, width):
                aggregate = (self.frame_records.aggregate_at(at, width)
                             if self.value_layout and (not store or self.private_frame_views or self.raw_zero_words)
                             else None)
                if aggregate and not aggregate[1].get('opaqueClosedValue'):
                    start, cell = aggregate
                    ti = cell['typeDefinitionIndex']
                    members = self.value_layout(ti)
                    if store:
                        projected = self.written_aggregate_member(start, cell, members, at, op, align)
                        if projected:
                            return projected
                    getter = (self.value_read(ti,at-start,op,align)
                              if not store and self.value_read
                              and (not members or self.lifetime_proof and at-start not in members) else None)
                    if getter:
                        if start not in self.frame_written:
                            raise ValueError('Object IR aggregate frame member read precedes definite write')
                        proof = getter['inlinedAccessor']
                        self.dependencies.add(proof['metadataMethodIndex'])
                        self.evidence.append(dict(instruction=self.ordinal,kind='aggregate-frame-getter',offset=at,
                                             aggregateOffset=start,bytes=width,typeDefinitionIndex=ti,source=proof))
                        return getter,-3,'greaSlot'+str(start)+'.@'+getter['target']
                    if members and not store:
                        if start not in self.frame_written:
                            raise ValueError('Object IR aggregate frame member read precedes definite write')
                        receiver = Value('greaSlot'+str(start),cell['identity'],'struct',members,root=-3,
                                         type=cell['type'],source_type_index=cell['typeDefinitionIndex'])
                        found = self.field(receiver,at-start,op,align,value_load=value_load)
                        self.evidence.append(dict(instruction=self.ordinal,kind='aggregate-frame-member',offset=at,
                                             aggregateOffset=start,bytes=width,typeDefinitionIndex=cell['typeDefinitionIndex']))
                        return found
                if (at not in self.frame_records.slots or self.field_size(self.frame_records.slots[at]) != width
                        or self.frame_records.window(at, width) != [at]):
                    raise ValueError('Object IR raw access overlaps a managed field or padding')
        if base.identity=="frame" and ((base.constant or 0)+offset)in self.frame_slots:
            at=(base.constant or 0)+offset;slot=self.frame_slots[at]
            if not store and slot['storage'] in ('sbyte','byte','short','ushort','char'):
                # The extending load supplies signedness independently of the managed
                # ref cell. Read its bits at the exact cell width and offset.
                narrow = {0x2c:'sbyte',0x2d:'byte',0x2e:'short',0x2f:'ushort'}.get(op)
                if (narrow and narrow != slot['storage'] and align==MEMORY[narrow][1]
                        and ELEMENT_SIZES[narrow]==ELEMENT_SIZES[slot['storage']]):
                    if not self.typed_frame_cell_written(at,slot):raise ValueError('Object IR frame read precedes definite write')
                    return dict(identity=narrow,storage=narrow,type=narrow),-3,'unchecked(('+narrow+')greaSlot'+str(at)+')'
            if not store and op==0x2a and align==2 and slot.get('storage')in ('int','uint'):
                # Bit-reinterpreting read of an integer local (the scratch-word semantics).
                if not self.raw_frame_word_written(at):raise ValueError("Object IR frame read precedes definite write")
                return dict(identity='float',storage='float',type='float'),-3,'System.BitConverter.Int32BitsToSingle(unchecked((int)greaSlot'+str(at)+'))'
            f=field_at({at:slot},at,op,align,store=store)
            if not store and not self.typed_frame_cell_written(at,slot):raise ValueError("Object IR frame read precedes definite write")
            if store:self.frame_written.add(at)
            return f,-3,'greaSlot'+str(at)
        if base.identity=="frame" and store and op not in (0x38,) and (store_type or self.pending_frame_store) and self.frame:
            at=(base.constant or 0)+offset;desc=store_type or self.pending_frame_store
            size=ELEMENT_SIZES.get(desc.get('storage'))
            memory=MEMORY.get(desc.get('storage'))
            if (self.frame_hints is not None and desc.get('storage') == 'reference' and (op, align) == (0x36, 2)
                    and 0 <= at <= self.frame['size']-4 and at % 4 == 0
                    and (at in self.frame_used or self.raw_zero_words)):
                # A zero helper can precede the first store of a reference.
                # Give the source reference identity priority over raw zero
                # words. The full replay still checks every read and write.
                self.frame_hints.append((at, dict(size=4, alignment=4, fields={0:desc}, inferredReference=True)))
            if size and memory and memory[1:]==(align,op) and at>=0 and at%size==0 and at+size<=self.frame['size'] and not any(w<at+size and at<w+4 for w in self.frame_used) and not any(s<at+size and at<s+ELEMENT_SIZES.get(d['storage'],4)for s,d in self.frame_slots.items()):
                self.frame_slots[at]=dict(desc);self.frame_written.add(at)
                return self.frame_slots[at],-3,'greaSlot'+str(at)
        if base.identity=="frame":
            at=(base.constant or 0)+offset
            if align!=2 or op not in (0x2a,0x38):
                self.hint_narrow_frame_cell(at, op, align)
                raise ValueError("Object IR frame access lacks typed bounds")
            return self.raw_frame_word(at,store,floating=True)
        if base.interior is not None:offset+=base.interior
        use_property = self.value_property_access if (value_store if store else value_load) else None
        if (use_property and base.storage == 'struct' and base.source_type_index is not None
                and base.generic_definition is None and offset not in (base.members or {})):
            accessor = use_property(base.source_type_index, offset, op, align, store)
            if accessor:
                receiver = replace(base, members={offset: accessor}, interior=None)
                return self.exact_field(receiver, offset, op, align, store)
        if not store and (member := self.enumerator_member(base, offset - 12)):
            got = self.enumerator_read(member, base.text + '.@' + member['target'], 12, op, align)
            if got:
                if base.source_type_index == self.owner_index:
                    self.used.add(offset - 12)
                return got
        if self.instance_field and (base.members is None or offset not in base.members):
            got=self.projected_field(base,offset,op,align,store,value_load,value_store)
            if got:return got
        closed_value_parameter = base.storage == 'struct' and base.root == -5 and base.parameter_location is None
        if (base.members is None and not store and self.inlined_read and (base.storage == 'reference' or closed_value_parameter)
                and base.generic_definition is not None and base.generic_arguments and base.interior is None):
            got=self.inlined_read(None,offset,op,align,(base.generic_definition,base.generic_arguments))
            if got:
                self.evidence.append(dict(instruction=self.ordinal,kind='inlined-accessor',offset=offset,**got['inlinedAccessor']));self.dependencies.add(got['inlinedAccessor']['metadataMethodIndex'])
                return got,-4,base.text+'.@'+got['target']
        if base.members is None:
            got=self.closed_field(base,offset,op,align,store) or self.closed_setter(base,offset,op,align,store)
            if got:return got
            raise ValueError('State IR field receiver lacks proved layout: '+self.describe(base)+' ['+str(base.type)+'+'+str(offset)+']')
        selected=offset;member=base.members.get(offset)
        whole_scalar = (
            self.object_abi and self.value_descriptor and member and member.get('storage') == 'struct'
            and align in (2, 3) and (op == 0x29 and value_load and not store or op == 0x37 and value_store and store)
            and not any(member.get(flag) for flag in (
                'byRef', 'sourceExplicitLayout', 'targetApiAdapter', 'closedGenericField', 'getter',
                'valueSetter', 'callSetter', 'accessViaSourceSetter', 'eventBackingField'))
            and base.storage in ('reference', 'pointer') and base.element is None and base.allocation is None
            and member.get('metadataFieldIndex') is not None and member.get('typeDefinitionIndex') is not None
        )
        opaque_field = None
        if whole_scalar:
            descriptor = self.value_descriptor(member['typeDefinitionIndex'])
            if descriptor and descriptor['identity'] == member['identity'] and 'opaqueI64' in descriptor:
                opaque_field = dict(member, storage='managed-i64', opaqueI64=descriptor['opaqueI64'])
        if (self.object_abi and value_load and not store and member and base.storage=='reference'
                and base.interior is None and 'metadataFieldIndex' in member
                and member.get('type')==member.get('storage') and not member.get('sourceExplicitLayout')):
            # A signedness-changing read still observes the entire declared scalar. Obtain the
            # field through the normal access path before extending the same 8 or 16 bits.
            narrow = {0x2c:'sbyte',0x2d:'byte',0x2e:'short',0x2f:'ushort'}.get(op)
            stored = member['storage']
            if (narrow and stored in ('sbyte','byte','short','ushort','char') and MEMORY[stored][0]!=op
                    and MEMORY[stored][1]==align==MEMORY[narrow][1]):
                original,root,path=self.field(base,offset,MEMORY[stored][0],align,value_load=True)
                if original.get('storage')!=stored:
                    raise ValueError('Narrow source field read differs from its registered scalar')
                self.evidence.append(dict(instruction=self.ordinal,kind='extending-field-read',offset=offset,
                                     metadataFieldIndex=member['metadataFieldIndex'],stored=stored,extendedAs=narrow))
                return dict(identity=narrow,storage=narrow,type=narrow),root,'unchecked(('+narrow+')('+path+'))'
        if self.object_abi and self.value_layout and not opaque_field and (member is None or member.get('storage')=='struct' and not member.get('components')):
            # Inside a struct-typed field: descend into the value type's own layout (`this.pos.x`).
            # The containing member is the nearest field at or before the offset (fields never overlap).
            holders=[(at,f)for at,f in base.members.items()if at<=offset]
            if holders:
                at,f=max(holders,key=lambda h:h[0])
                inner=self.value_layout(f['typeDefinitionIndex'])if f.get('storage')=='struct' and f.get('typeDefinitionIndex')is not None else None
                property_at = None
                if (use_property and f.get('storage') == 'struct' and f.get('typeDefinitionIndex') is not None
                        and not f.get('sourceExplicitLayout') and not f.get('targetApiAdapter')
                        and offset-at not in (inner or {})):
                    property_at = use_property(f['typeDefinitionIndex'], offset-at, op, align, store)
                if (inner or property_at) and not f.get('components'):
                    if store and f.get('sourceFieldReadonly') and not (f.get('declaringTypeIndex')==self.owner_index and
                            (base.text=='this' and self.constructor_kind=='.ctor' or base.identity=='static-fields' and self.constructor_kind=='.cctor')):
                        raise ValueError('Object IR readonly value field store lacks declaring constructor proof')
                    if self.needs_static_accessor(base,f,store):
                        proof=f.get('accessViaSourceGetter')
                        if store or not proof:raise ValueError('Inlined nonpublic static field requires proven original accessor')
                        self.dependencies.add(proof['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='inlined-static-getter',**proof))
                        f=dict(f,target=proof['property'])
                    else:
                        self.dependencies.require_field(f)
                    nested=Value(base.text+'.@'+f['target'],f['identity'],'struct',
                                 {offset-at:property_at} if property_at else inner,
                                 root=at if base.root is None else base.root,writable_receiver=base.writable_receiver,
                                 type=f.get('type'),source_type_index=f['typeDefinitionIndex'])
                    mark=len(self.evidence)
                    try:
                        found=self.field(nested,offset-at,op,align,store)
                        if base.root is None:self.used.add(at)
                        return found
                    except ValueError:
                        # Past the value's accessible members: keep the pre-existing resolution path.
                        del self.evidence[mark:]
        if member is None and not (self.object_abi and any(offset-at in f.get('components',{})for at,f in base.members.items())):
            if store and self.inlined_write and base.storage=='reference' and base.source_type_index is not None and base.interior is None:
                got=self.inlined_write(base.source_type_index,offset,op,align)
                if got:
                    self.evidence.append(dict(instruction=self.ordinal,kind='inlined-accessor',offset=offset,**got['inlinedAccessor']));self.dependencies.add(got['inlinedAccessor']['metadataMethodIndex'])
                    return got,-4,base.text+'.@'+got['target']
            if (not store and self.inlined_read and base.source_type_index is not None
                    and (base.storage=='reference' and base.interior is None or base.storage=='pointer' and base.interior is not None)):
                # An interior pointer into the object reads the same field: `offset` already includes `base.interior`.
                got=self.inlined_read(base.source_type_index,offset,op,align)
                if got:
                    self.evidence.append(dict(instruction=self.ordinal,kind='inlined-accessor',offset=offset,**got['inlinedAccessor']));self.dependencies.add(got['inlinedAccessor']['metadataMethodIndex'])
                    return got,-4,base.text+'.@'+got['target']
            got=self.closed_field(base,offset,op,align,store) or self.closed_setter(base,offset,op,align,store)
            if got:return got
            raise ValueError('Unproved source field offset: '+self.describe(base)+(' (empty layout)'if not base.members else'')+' ['+str(base.type)+'+'+str(offset)+(' store'if store else'')+']')
        if opaque_field:
            f = opaque_field
        elif self.object_abi and (member is None or member['storage']=='struct'):
            choices=[(at,f,offset-at)for at,f in base.members.items()if offset-at in f.get('components',{})]
            if len(choices)==1:
                selected,outer,inner=choices[0]
                if self.needs_static_accessor(base,outer,store):
                    proof=outer.get('accessViaSourceGetter')
                    if store or not proof:raise ValueError('Inlined nonpublic static field requires proven original accessor')
                    self.dependencies.add(proof['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='inlined-static-getter',**proof))
                    outer=dict(outer,target=proof['property'])
                else:
                    self.dependencies.require_field(outer)
                member=dict(outer['components'][inner],target=outer['target']+'.@'+outer['components'][inner]['target']);f=field_at({offset:member},offset,op,align,store=store)
            else:f=field_at(base.members,offset,op,align,store=store)
        else:f=field_at(base.members,offset,op,align,store=store)
        if base.identity=='static-fields' and not store and f.get('inheritedStaticRead'):
            self.evidence.append(dict(instruction=self.ordinal, kind='inherited-static-field-read', **f['inheritedStaticRead']))
        elif self.needs_static_accessor(base,f,store):
            proof=f.get('staticSetter' if store else 'accessViaSourceGetter')
            if not proof:raise ValueError('Inlined nonpublic static field requires proven original accessor')
            self.dependencies.add(proof['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='inlined-static-setter' if store else 'inlined-static-getter',**proof))
            if not store and 'exposedReference' in proof:
                f = proof['exposedReference']
            f=dict(f,target=proof['member'] if store else proof['property'],callSetter=store and proof['method'],
                   overloadedSetter=store and proof.get('overloaded'))
        elif not (f.get('getter') or f.get('valueSetter') or f.get('accessViaSourceSetter') or f.get('eventBackingField')):
            self.dependencies.require_field(f)
        if not store and f.get('accessViaSourceSetter'):raise ValueError('State IR property read requires separate getter proof')
        if store and f.get('valueSetter'):
            setter=f['valueSetter']
            self.dependencies.add(setter['source']['metadataMethodIndex'])
            self.evidence.append(dict(instruction=self.ordinal,kind='value-field-setter',offset=offset,source=setter['source']))
            f=dict(f,target=setter['target'])
        elif store and f.get('readOnly'):raise ValueError('Object IR store to read-only runtime field')
        if store and f.get('sourceFieldReadonly')and not (f.get('declaringTypeIndex')==self.owner_index and (base.text=='this'and self.constructor_kind=='.ctor' or base.identity=='static-fields'and self.constructor_kind=='.cctor')):
            # The constructor can keep its receiver in another local. C# assigns a readonly field through
            # `this` only, so the store names the receiver the copy stands for.
            if not (f.get('declaringTypeIndex')==self.owner_index and self.constructor_kind=='.ctor' and base.text in self.this_names
                    and base.identity=='owner' and base.storage=='reference' and base.interior is None):
                raise ValueError('Object IR readonly field store lacks declaring constructor proof')
            self.evidence.append(dict(instruction=self.ordinal,kind='readonly-store-through-receiver-copy',offset=offset,
                                 metadataFieldIndex=f.get('metadataFieldIndex')))
            base=replace(base,text='this')
        if not store and f.get('getter'):
            self.dependencies.add(f['getter']['method'])
            self.evidence.append(dict(instruction=self.ordinal,kind='value-field-getter',offset=offset,source=f['getter']))
        if store and base.value_parameter is not None:
            self.evidence.append(dict(instruction=self.ordinal,kind='by-value-parameter-field-write',
                                 parameter=base.value_parameter,offset=offset,member=f['target']))
        if f.get('targetApiAdapter'):self.evidence.append(dict(instruction=self.ordinal,kind='target-api-field',**f['targetApiAdapter']))
        root=selected if base.root is None else base.root
        if root>=0:self.used.add(root)
        if store and root==-1:self.written_return.add(offset)
        receiver=base.text
        if f.get('closedGenericField'):
            operation=dict(instruction=self.ordinal,kind='closed-generic-field',**f['closedGenericField'])
            qualifier=f.get('protectedQualifier')
            if qualifier is None:
                receiver='(('+f['fieldReceiverType']+')'+receiver+')'
            elif receiver=='this' and qualifier['base']:
                receiver='base'
                operation['protectedQualifier']='base'
            elif qualifier['receiver']:
                operation['protectedQualifier']='receiver'
            else:
                raise ValueError('Closed protected field is hidden on the source receiver')
            self.evidence.append(operation)
        return f,root,receiver+'.@'+f['target']

    def needs_static_accessor(self, base,member,store):
        if (base.identity != 'static-fields' or member.get('sourceFieldVisibility',6) == 6
                or self.owner_index == member.get('declaringTypeIndex')):
            return False
        if ('lexicalStaticAccess' in member and member['lexicalStaticAccess'] == self.owner_index
                and not member.get('staticSetter' if store else 'accessViaSourceGetter')):
            self.evidence.append(dict(instruction=self.ordinal,kind='enclosing-static-field',
                declaringTypeIndex=member['declaringTypeIndex'],accessingTypeIndex=self.owner_index,
                metadataFieldIndex=member['metadataFieldIndex'],store=store))
            return False
        return True

    def packed_value(self, desc,op,align,store):
        packed=PACKED_VALUES.get((desc or {}).get('type'))
        if packed and store and desc.get('storage')=='struct' and op==0x36 and align<=2:
            return packed
        return None

    def packed_element(self, array,index,packed,desc):
        self.evidence.append(dict(instruction=self.ordinal,kind='packed-value-array-element-write',type=desc['type'],
                                  index=index,bytes=packed['bytes']))
        return dict(identity='int',storage='int',type='int',packedValue=dict(type=desc['type'],components=packed['components'])),-4,array.text+'['+index+']'

    def store_statement(self, f,dest,value):
        """A field is assigned; a write recovered as a call of its one setter method passes the value as the argument."""
        if f.get('rawFloatBits'):
            value = 'unchecked((uint)System.BitConverter.SingleToInt32Bits('+value+'))'
        if f.get('packedValue'):
            packed=f['packedValue'];word='greaPacked'+str(self.ordinal)
            parts=['unchecked(('+kind+')('+word+(' >> '+str(8*i) if i else '')+'))' for i,kind in enumerate(packed['components'])]
            return '{ int '+word+' = '+value+'; '+dest+' = new '+packed['type']+'('+', '.join(parts)+'); }'
        if not f.get('callSetter'):return dest+' = '+value+';'
        if f.get('overloadedSetter'):
            parameter_type=csharp_type(f['type'])
            if not parameter_type:raise ValueError('Static setter overload lacks a representable parameter type')
            value='(('+parameter_type+')'+value+')'
        return dest+'('+value+');'

    def written_aggregate_member(self, start, cell, members, at, op, align):
        """An exact member store preserves the other bytes of a fully written value."""
        from .wasm_frame_views import writable_aggregate_member

        found = writable_aggregate_member(self, start, cell, members, at, op, align)
        if found:
            field, path = found
            self.dependencies.require_field(field)
            self.evidence.append(dict(kind='aggregate-frame-member-write', instruction=self.ordinal,
                                      offset=at, aggregateOffset=start,
                                      typeDefinitionIndex=cell['typeDefinitionIndex'],
                                      metadataFieldIndex=field['metadataFieldIndex']))
            return field, -3, path

    def integral_frame_word(self, at):
        slot=self.frame_slots.get(at,{})
        if slot.get('storage') in ('int','uint'):
            return True
        if slot.get('storage')=='enum' and self.value_descriptor and slot.get('typeDefinitionIndex') is not None:
            desc=self.value_descriptor(slot['typeDefinitionIndex'])
            return bool(desc and desc.get('enumUnderlying')=='int' and desc['type']==slot['type'])
        return False

    def word(self, base,offset,store=False):
        if offset%4:raise ValueError('Object IR packed word is not aligned to its source component')
        if base.identity=='frame':
            at = (base.constant or 0)+offset
            if at not in self.frame_slots and not (self.frame_records and self.frame_records.touches(at,4)):
                return self.raw_frame_word(at,store)
            if self.integral_frame_word(at):
                return self.field(base,offset,0x36 if store else 0x28,2,store)
        try:return self.field(base,offset,0x38 if store else 0x2a,2,store)
        except ValueError as error:
            projected_integer = False
            if base.identity=='frame':
                at=(base.constant or 0)+offset
                if not self.integral_frame_word(at):
                    if not (self.private_frame_views and self.frame_records and self.frame_records.aggregate_at(at, 4)):
                        raise
                    projected_integer = True
            result=self.field(base,offset,0x36 if store else 0x28,2,store)
            if projected_integer and result[0]['storage'] not in ('int', 'uint'):
                raise ValueError('Object IR packed aggregate lane is not an exact integer field') from error
            if result[0]['storage']not in ('int','uint','i32') and not (base.identity=='frame' and result[0]['storage']=='enum'):
                raise ValueError('Object IR packed words cannot erase reference identity')from error
            return result

    def hint_narrow_frame_cell(self, at, op, align):
        if self.narrow_frame_hints is None or self.frame is None:
            return
        width = {0x2c: 1, 0x2d: 1, 0x2e: 2, 0x2f: 2, 0x3a: 1, 0x3b: 2}.get(op)
        if width is None or align != width - 1 or at % width or not 0 <= at <= self.frame['size'] - width:
            return
        from .wasm_state_frames import has_final_restoration
        if (self.frame['globalIndex'] not in self.stack_globals or
                not has_final_restoration(self.frame_source, self.source_frame, scalar_result=True)):
            return
        # The load supplies signedness. Keep the raw cell unsigned so a store
        # always truncates to the same bits, regardless of its source type.
        kind = 'byte' if width == 1 else 'ushort'
        self.narrow_frame_hints.append((at, dict(size=width, alignment=width,
                                               fields={0: dict(identity=kind, storage=kind, type=kind)})))

    def raw_frame_word(self, at, store, *, floating=False):
        if not self.frame or at<0 or at+4>self.frame['size'] or at%4:
            raise ValueError('Object IR frame access lacks typed bounds')
        if any(s<at+4 and at<s+ELEMENT_SIZES.get(d['storage'],4) for s,d in self.frame_slots.items()):
            raise ValueError('Object IR frame access inside a typed local')
        if not store and not self.raw_frame_word_written(at):
            raise ValueError('Object IR frame read precedes definite write')
        (self.frame_written if store else self.frame_read).add(at)
        self.frame_used.add(at)
        text = 'greaFrameWord'+str(at)
        if not floating:
            self.integer_frame_words.add(at)
            return dict(identity='uint',storage='uint',type='uint'),-3,text
        self.floating_frame_words.add(at)
        desc = dict(identity='float',storage='float',type='float')
        if at in self.packed_frame_words:
            if store:
                desc['rawFloatBits'] = True
            else:
                text = 'System.BitConverter.Int32BitsToSingle(unchecked((int)'+text+'))'
        return desc,-3,text

    def zero_raw_frame_words(self, words):
        self.zeroed_frame_words.update(words)
        self.frame_used.update(words)
        self.frame_written.update(words)
        return ['greaFrameWord'+str(at)+(' = 0u;' if at in self.packed_frame_words else ' = 0f;') for at in words]

    def read_bits(self, base,offset):
        f,_,text=self.word(base,offset)
        return 'unchecked((uint)System.BitConverter.SingleToInt32Bits('+text+'))'if f['storage']=='float'else'unchecked((uint)('+text+'))'

    def double_words(self, base,offset,align):
        if base.identity!='frame' or not self.frame:
            return False
        at=(base.constant or 0)+offset
        return (align in (2,3) and at%(1<<align)==0
                and 0<=at<=self.frame['size']-8 and bool({at,at+4} & self.frame_used)
                and not any(s<at+8 and at<s+ELEMENT_SIZES.get(d['storage'],4) for s,d in self.frame_slots.items()))

    def store_bits(self, base,offset,text):
        if not self.writable(base):raise ValueError('Object IR packed store receiver is not writable')
        f,_,dest=self.word(base,offset,True)
        value='System.BitConverter.Int32BitsToSingle(unchecked((int)('+text+')))'if f['storage']=='float'else'unchecked(('+f['type']+')('+text+'))'
        return self.store_statement(f,dest,value)

    def constant_field_stores(self, base,offset,width,bits):
        from .wasm_value_abi import packed_constant_fields
        layout = base.members
        if layout is None and self.reference_layout and base.source_type_index is not None:
            layout = self.reference_layout(base.source_type_index)
        parts = packed_constant_fields(layout,offset,width,bits)
        if not parts:
            return []
        if width == 8 and all(layout[at]['storage'] in ('int','uint','float') and
                              not layout[at].get('enumUnderlying') for at,_ in parts):
            return []  # Existing two-word lowering covers these numeric fields.
        stores = []
        for at, lane in parts:
            member = layout[at]
            _, align, op = MEMORY[member['storage']]
            desc, _, path = self.field(base,at,op,align,True)
            if desc['storage'] == 'float':
                value = 'System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))' % lane
            else:
                value = self.cast(Value(str(lane),'i32','i32',constant=lane),desc)
            stores.append(self.store_statement(desc,path,value))
        proof = dict(instruction=self.ordinal,kind='packed-constant-fields',
                     metadataFields=[layout[at]['metadataFieldIndex'] for at,_ in parts])
        if width == 8:
            proof.update(byteOffset=offset,byteWidth=width,constantBits=bits,
                         fields=[dict(offset=at,bits=lane,storage=layout[at]['storage']) for at,lane in parts])
        self.evidence.append(proof)
        return stores

    def float_frame_store(self, base,offset,value):
        at=(base.constant or 0)+offset
        if base.identity!='frame' or at%4 or self.frame_slots.get(at,{}).get('storage') not in ('int','uint'):
            return None
        slot,_,dest=self.field(base,offset,0x36,2,True)
        bits='System.BitConverter.SingleToInt32Bits('+value+')'
        if slot['storage']=='uint':bits='unchecked((uint)'+bits+')'
        self.evidence.append(dict(instruction=self.ordinal,kind='float-bits-frame-store',offset=at,targetType=slot['type']))
        return dest+' = '+bits+';'

    def read_component(self, base,offset,component):
        op,align,_=MEMORY[component['storage']]
        try:f,_,text=self.field(base,offset,op,align)
        except ValueError:
            if base.identity!='frame':raise
            lo=self.read_bits(base,offset)
            if component['storage']in ('long','ulong','double'):
                hi=self.read_bits(base,offset+4);bits='((ulong)('+lo+') | ((ulong)('+hi+') << 32))'
                return 'System.BitConverter.Int64BitsToDouble(unchecked((long)('+bits+')))'if component['storage']=='double'else'unchecked(('+component['type']+')('+bits+'))'
            if component['storage']in ('int','uint'):return 'unchecked(('+component['type']+')('+lo+'))'
            raise
        if f['identity']!=component['identity']:raise ValueError('Object IR struct argument component differs')
        return text

    def note_component_producer(self, producer, at, offset, slot):
        if self.write_sites and producer is not None:
            self.write_sites.observe(producer, at, slot, argument=('result-component', offset))

    def write_component(self, base,offset,component,text, *, producer=None):
        _,align,op=MEMORY[component['storage']]
        at = (base.constant or 0) + offset
        slot = (self.frame_records.slots.get(at) if self.frame_receiver_layout and not self.partial
                and self.frame_records and base.identity == 'frame' else None)
        if slot and slot['storage'] == 'managed-i64':
            payload = slot.get('scalarAbiField')
            if (payload and component['storage'] in ('long', 'ulong')
                    and (payload['identity'], payload['storage'], payload['type'])
                    == (component['identity'], component['storage'], component['type'])):
                self.frame_written.add(at)
                self.note_component_producer(producer, at, offset, slot)
                return ['greaSlot'+str(at)+'.@'+payload['target']+' = '+text+';']
        slot_type=component if component['storage']=='reference' and base.identity=='frame' else None
        if slot_type and at%4:
            raise ValueError('Object IR unaligned managed reference in struct return buffer')
        try:f,_,dest=self.field(base,offset,op,align,True,store_type=slot_type)
        except ValueError:
            if base.identity!='frame':raise
            if component['storage']=='float':
                converted=self.float_frame_store(base,offset,text)
                if converted:return [converted]
            if component['storage']in ('long','ulong','double'):
                bits='unchecked((ulong)('+('System.BitConverter.DoubleToInt64Bits('+text+')'if component['storage']=='double'else text)+'))'
                return [self.store_bits(base,offset,bits),self.store_bits(base,offset+4,'('+bits+' >> 32)')]
            if component['storage']in ('int','uint'):return [self.store_bits(base,offset,'unchecked((uint)('+text+'))')]
            raise
        if f['identity']!=component['identity']:raise ValueError('Object IR struct return component identity differs')
        if slot == f:
            self.note_component_producer(producer, at, offset, slot)
        return [self.store_statement(f,dest,text)]
