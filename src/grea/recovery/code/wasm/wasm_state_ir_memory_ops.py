"""Constants, memory loads and stores, bulk memory and conversions in the state IR instruction loop.

Mixin of ``wasm_state_ir._Lower``; ``seq`` calls the handler with its loop state.
"""

import re
from dataclasses import replace

from grea.recovery.code.wasm.wasm_location_choices import LOCATION_STORES, write_choice
from grea.recovery.code.wasm.wasm_frame_views import split_narrow_frame_cell, subword
from grea.recovery.code.wasm.wasm_state_ir_values import ELEMENT_SIZES, OP_CONTINUE, OP_UNHANDLED, Value, csharp_type
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, field_at
from grea.recovery.code.wasm.wasm_selected_field_access import read_selected_field, write_selected_field
from grea.recovery.code.wasm.wasm_value_abi import record_initializer, whole_field_i64_lanes


class MemoryOps:
    def inline_member_frame_copy(self, st):
        if (not self.inline_member_copies or not self.frame or not self.value_copy_parameter
                or not self.member_to_frame or self.partial
                or self.frame_hints is None and self.frame_records is None
                or len(st.stack) < 2 or st.node_index < 2):
            return False
        destination, source = st.stack[-2:]
        if (destination.identity != 'frame' or destination.constant not in (0, None)
                or st.nodes[st.node_index-2] != (0x20, self.frame['local'])
                or source.storage != 'reference' or source.source_type_index is None
                or source.interior is not None or source.element is not None or source.allocation is not None
                or source.parameter_location is not None or source.generic_definition is not None):
            return False
        layout = source.members
        if layout is None and self.reference_layout:
            layout = self.reference_layout(source.source_type_index)
        if not layout:
            return False
        offset = max((at for at in layout if at <= st.args[1]), default=None)
        member = layout.get(offset, {})
        if (member.get('storage') != 'struct' or member.get('metadataFieldIndex') is None
                or any(member.get(flag) for flag in ('byRef', 'sourceExplicitLayout', 'targetApiAdapter',
                    'eventBackingField', 'getter', 'accessViaSourceGetter', 'accessViaSourceSetter'))):
            return False
        value = self.value_copy_parameter(member)
        size = value.get('frameValueBytes')
        if not size:
            return False
        from .wasm_parameter_copies import copy_to_frame
        plan = copy_to_frame(st.nodes, st.node_index-2, size, source_offset=offset)
        if plan is None:
            return False
        end, frame_offset = plan
        transfer = self.member_to_frame(None, frame_offset, source.source_type_index, offset, size)
        if not transfer:
            return False
        desc, proof = transfer
        field = proof['source']
        if (field.get('metadataMethodIndex') is not None or field['sourceFieldIndex'] != member['metadataFieldIndex']
                or desc['identity'] != member['identity'] or field['target'] != member['target']):
            return False
        self.dependencies.require_field(member)
        at = self.whole_frame_value(replace(destination, constant=frame_offset), desc, st.nodes[end-1])
        st.out.append('greaSlot'+str(at)+' = '+source.text+'.@'+field['target']+';')
        self.frame_written.add(at)
        del st.stack[-2:]
        st.skip_rows = end-st.node_index-1
        self.evidence.append(dict(instruction=self.ordinal, kind='inline-member-frame-copy', offset=at, **proof))
        return True

    def inline_parameter_copy(self, st):
        if (not self.frame or not self.value_copy_parameter or self.partial
                or self.frame_hints is None and self.frame_records is None
                or len(st.stack) < 2 or st.node_index < 2):
            return False
        destination, source = st.stack[-2:]
        origin = source.reference_key
        if (destination.identity != 'frame' or destination.constant not in (0, None)
                or source.storage != 'struct' or source.root != -5 or source.interior is not None
                or source.parameter_location is not None or not isinstance(origin, tuple) or origin[0] != 'parameter'):
            return False
        parameter_index = origin[1] - (0 if self.static else 1) - int(self.hidden)
        if not 0 <= parameter_index < len(self.parameters):
            return False
        parameter = self.parameters[parameter_index]
        if (parameter.get('byRef') or parameter['identity'] != source.identity
                or source.text != '@'+parameter['name'].lstrip('@')):
            return False
        value = self.value_copy_parameter(parameter)
        size = value.get('frameValueBytes')
        if not size or st.nodes[st.node_index-2] != (0x20, self.frame['local']):
            return False
        from .wasm_parameter_copies import copy_to_frame
        plan = copy_to_frame(st.nodes, st.node_index-2, size)
        if plan is None:
            return False
        end, offset = plan
        at = self.whole_frame_value(replace(destination, constant=offset), value, st.nodes[end-1])
        st.out.append('greaSlot'+str(at)+' = '+source.text+';')
        self.frame_written.add(at)
        del st.stack[-2:]
        st.skip_rows = end-st.node_index-1
        self.evidence.append(dict(instruction=self.ordinal, kind='inline-parameter-frame-copy',
                                  parameter=parameter_index, typeDefinitionIndex=source.source_type_index,
                                  offset=at, bytes=size))
        return True

    def memory_op(self, st):
        """Lower one instruction of `st.row` when a branch here applies; OP_UNHANDLED otherwise."""
        args, component_stores, fresh_sites, node_index, nodes, op, out, row, skip_at, split_clears, stack = st.args, st.component_stores, st.fresh_sites, st.node_index, st.nodes, st.op, st.out, st.row, st.skip_at, st.split_clears, st.stack
        if (op==0x41 and args[0]==0 and self.object_abi and self.inline_bodies
              and (predicate:=self.predicate_call(nodes,node_index))):
            receiver,target,region=predicate
            text='greaStateValue'+str(self.ordinal)+'r'
            out.append('var '+text+' = '+receiver.text+'.@'+target['propertyName']+';')
            value=Value(text,'bool','bool',type='bool')
            self.bind_local_result(region[1][1],region,value,out)
            stack.append(value)
            skip_at[node_index+1]=3
            self.dependencies.add(target['metadataMethodIndex'])
            self.evidence.append(dict(instruction=self.ordinal,kind='inlined-short-circuit-getter',
                                 metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence']))
        elif op==0x41:stack.append(Value(str(args[0]),'i32','i32',constant=args[0]))
        elif op==0x42 and self.object_abi:stack.append(Value(str(args[0]&0xffffffffffffffff)+'UL','i64','i64',constant=args[0]&0xffffffffffffffff))
        elif op==0x43:stack.append(Value('System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%args[0],'float','float'))
        elif op in LOCATION_STORES and len(stack) >= 2 and stack[-2].location_arms:
            value = stack.pop()
            base = stack.pop()
            words = write_choice(self, base.location_arms, (op, args[0], args[1] + base.location_displacement), value, out)
            if words and base.location_web is not None:
                st.location_writes.setdefault(base.location_web, set()).update(words)
        elif op in (0x28,0x2a,0x2c,0x2d,0x2e,0x2f) or op==0x2b and self.object_abi:
            if op == 0x28 and self.object_abi and (self.inline_parameter_copy(st) or self.inline_member_frame_copy(st)):
                return OP_CONTINUE
            base=stack.pop()
            if base.selected_receiver is not None:
                stack.append(read_selected_field(self,base,op,*args,out))
                return OP_CONTINUE
            if self.object_abi and op==0x28 and args==[2,8] and base.interior is None and self.rectangular_array_rank(base):
                rank=self.rectangular_array_rank(base)
                next_row=nodes[node_index+1] if node_index+1<len(nodes) else ()
                if (len(next_row)==3 and next_row[:2]==(0x28,2) and 0<=next_row[2]<8*rank and next_row[2]%4==0):
                    axis,lane=divmod(next_row[2],8)
                    getter='GetLength' if lane==0 else 'GetLowerBound'
                    name='greaArrayBound'+str(self.ordinal)
                    out.append('int '+name+' = '+base.text+'.'+getter+'('+str(axis)+');')
                    stack.append(Value(name,'i32','i32'))
                    skip_at[node_index+1]=1
                    self.evidence.append(dict(instruction=self.ordinal,kind='rectangular-array-bound',type=base.type,
                                         rank=rank,dimension=axis,member=getter,boundsPointerOffset=8,boundsFieldOffset=next_row[2]))
                    return OP_CONTINUE
            if (self.object_abi and op==0x28 and args==[2,0] and base.storage=='reference' and
                    base.interior is None and base.element is None and base.allocation is None and node_index>=6):
                guard=nodes[node_index-6:node_index]
                tail=nodes[node_index+1:node_index+4]
                if (guard[0][0]==0x20 and guard[0]==guard[3]==guard[5] and guard[1]==(0x45,)
                        and guard[2][0]==0x0d and guard[4]==(0x41,0) and len(tail)==3
                        and tail[0][0]==0x20 and tail[1:]==[(0x46,),(0x1b,)]
                        and len(stack)>=2 and stack[-1].constant==0 and
                        (stack[-2]==base or base.reference_key is not None and stack[-2].reference_key==base.reference_key)):
                    # The null branch exits before the class word is read. The select retains this same object.
                    stack.append(Value('','exact-class-word','metadata'))
                    return OP_CONTINUE
            if op==0x2b and self.double_words(base,args[1],args[0]):
                text=self.read_component(base,args[1],dict(storage='double',type='double'))
                temp='greaStateValue'+str(self.ordinal)
                out.append('double '+temp+' = '+text+';')
                stack.append(Value(temp,'double','double'))
                self.evidence.append(dict(instruction=self.ordinal,kind='frame-double-read',offset=(base.constant or 0)+args[1]))
                return OP_CONTINUE
            if self.object_abi and op==0x28 and args[0]==2 and (base.rgctx or base.identity=='method-info' and base.method_usage and args[1] in (16,28)):
                # Inlined shared generic code: method->klass->rgctx_data[k] (and its method pointer).
                stage,usage,at=base.rgctx or ('method',base.method_usage,0)
                step={('method',16):'klass',('klass',96):'data',('method',28):'method-data'}.get((stage,args[1]))
                if step:stack.append(Value('greaRgctx','rgctx','metadata',rgctx=(step,usage,0)));return OP_CONTINUE
                if stage in ('data','method-data'):
                    step='entry' if stage=='data' else 'method-entry'
                    stack.append(Value('greaRgctx','rgctx','metadata',rgctx=(step,usage,at+args[1])));return OP_CONTINUE
                if stage in ('entry','method-entry') and args[1]==4:
                    step='pointer' if stage=='entry' else 'method-pointer'
                    stack.append(Value('greaRgctx','rgctx','metadata',rgctx=(step,usage,at)));return OP_CONTINUE
                raise ValueError('Object IR RGCTX access shape is unproved')
            if self.object_abi and op == 0x28 and args[0] == 2 and args[1] in (12, 20, 32):
                delegate = base.delegate
                if (delegate is None and self.delegate_of and base.storage == 'reference'
                        and base.reference_key is not None and base.interior is None and base.allocation is None
                        and (base.source_type_index is not None or base.generic_definition is not None)):
                    # Constructors and array reads can retain the registered
                    # type without carrying its Invoke contract on the value.
                    delegate = self.delegate_of(dict(storage='reference', typeDefinitionIndex=base.source_type_index,
                                                     genericDefinitionIndex=base.generic_definition,
                                                     genericArguments=base.generic_arguments))
                if delegate:
                    out.append('if (object.ReferenceEquals('+base.text+', null)) throw new System.NullReferenceException();')
                    receiver = base if base.delegate else replace(base, delegate=delegate)
                    stack.append(Value('sourceDelegateDispatch','delegate-dispatch','metadata',
                                       dispatch=dict(receiver=receiver,offset=args[1])))
                    return OP_CONTINUE
            if base.storage=='i32' and base.constant is not None and op==0x28 and args==[2,0] and self.resolve_usage is not None:
                usage=self.resolve_usage(base.constant)
                if self.object_abi and usage['kind']=='type-info' and usage['type'].get('openIdentity'):
                    # The class of an open type parameter of the generic method being recovered.
                    if not usage['type'].get('openReference'):self.open_unconstrained.add(usage['type']['openIdentity'])
                    stack.append(Value(usage['type']['name'],'type-info','metadata',None,root=-2,type=usage['type']['name'],source_type_index=usage['type'].get('openBound'),open_identity=usage['type']['openIdentity']));return OP_CONTINUE
                if self.object_abi and usage['kind']=='type-info':
                    ti=usage['type'].get('typeDefinitionIndex')
                    if ti is None and self.primitive_types:ti=self.primitive_types.get(usage['type'].get('name'))
                    layout=self.static_fields(ti)if callable(self.static_fields)else self.static_fields.get(ti)
                    definition=(usage['type'].get('definition')or{}).get('typeDefinitionIndex')
                    if layout is None and ti is None and self.generic_static_type and definition is not None and usage['type'].get('arguments'):
                        layout=self.generic_static_type(definition,usage['type']['arguments'])
                        if layout:
                            stack.append(Value(layout['type'],'type-info','metadata',layout['fields'],root=-2,type=layout['type'],generic_definition=definition,generic_arguments=usage['type']['arguments']));return OP_CONTINUE
                    if layout is None:
                        name=csharp_type(usage['type'].get('name',''))
                        if name is None:raise ValueError('Object IR static type layout unavailable')
                        rank=usage['type'].get('rank') if usage['type'].get('typeKind')==20 else None
                        element = usage['type'].get('element') if usage['type'].get('typeKind') in (20,29) else None
                        stack.append(Value(name,'type-info','metadata',None,root=-2,type=name,source_type_index=ti,generic_definition=definition,generic_arguments=usage['type'].get('arguments'),rectangular_rank=rank,array_element_type=element));return OP_CONTINUE
                    stack.append(Value(layout['type'],'type-info','metadata',layout['fields'],root=-2,source_type_index=ti,type=layout['type']));return OP_CONTINUE
                if self.object_abi and usage['kind']=='string-literal':
                    import json
                    stack.append(Value(json.dumps(usage['text'],ensure_ascii=True),'string','reference',type='string'));return OP_CONTINUE
                if self.object_abi and usage['kind']=='il2cpp-type':
                    # ldtoken T: only Type.GetTypeFromHandle consumes it (C# `typeof(T)`).
                    self.dependencies.require_descriptor(usage['type'])
                    raw=usage['type'].get('name','');name=csharp_type(raw)
                    if name is None:raise ValueError('Object IR type token is not representable')
                    if (arity:=re.fullmatch(r'[A-Za-z_][\w.]*`(\d+)',raw)):name+='<'+','*(int(arity[1])-1)+'>'  # open generic definition: typeof(List<>)
                    stack.append(Value('typeof('+name+')','type-handle','type-handle',type=name,type_token_address=usage.get('address')));return OP_CONTINUE
                if usage['kind']not in ('method-definition','generic-method'):raise ValueError('State IR metadata load is not a bound method: '+str(usage['kind']))
                stack.append(Value('sourceMethodInfo','method-info','metadata',constant=usage['metadataMethodIndex'],method_usage=usage if usage['kind']=='generic-method'else None));return OP_CONTINUE
            if self.object_abi and base.identity=='type-info' and op==0x28 and args==[2,92]:
                stack.append(replace(base,identity='static-fields',storage='pointer',writable_receiver=True));return OP_CONTINUE
            try:f,root,text=self.field(base,args[1],op,args[0],value_load=True)
            except ValueError:
                if op in (0x2e, 0x2f) and (parts := split_narrow_frame_cell(self, base, args[1], args[0])):
                    lo, hi = parts
                    kind = 'short' if op == 0x2e else 'ushort'
                    temp = 'greaStateValue'+str(self.ordinal)
                    out.append(f'var {temp} = unchecked(({kind})({lo} | ({hi} << 8)));')
                    stack.append(Value(temp, kind, kind, type=kind))
                    return OP_CONTINUE
                if op in (0x2c, 0x2d, 0x2e, 0x2f) and (access := subword(self, base, args[1], op, args[0])):
                    word, _, shift, _ = access
                    kind = {0x2c: 'sbyte', 0x2d: 'byte', 0x2e: 'short', 0x2f: 'ushort'}[op]
                    temp = 'greaStateValue' + str(self.ordinal)
                    out.append(f'var {temp} = unchecked(({kind})((uint){word} >> {shift}));')
                    stack.append(Value(temp, kind, kind, type=kind))
                    return OP_CONTINUE
                projected=self.projected_field_method(base,args[1],nodes,node_index) if op==0x28 and args[0]==2 else None
                if projected:
                    leaf,st.skip_rows=projected
                    proof=leaf['fieldAccessor']
                    method=proof['readMethod']
                    self.dependencies.add(method['metadataMethodIndex'])
                    self.field_accessors[proof['metadataFieldIndex'],proof['member']]=proof
                    temp='greaStateValue'+str(self.ordinal)
                    out.append('var '+temp+' = (('+proof['owner']+')'+base.text+').@'+proof['member']+';')
                    stack.append(Value(temp,leaf['identity'],leaf['storage'],type=leaf['type']))
                    self.evidence.append(dict(kind='source-instance-field-method',instruction=self.ordinal,
                                         receiverTypeIndex=base.source_type_index,offset=args[1],
                                         metadataFieldIndex=proof['metadataFieldIndex'],readMethod=method))
                    return OP_CONTINUE
                if (self.instance_field_path and op==0x28 and args[0]==2 and base.storage=='reference'
                        and base.source_type_index is not None and base.interior is None and base.allocation is None
                        and base.generic_definition is None and node_index+1<len(nodes)
                        and 0x28<=nodes[node_index+1][0]<=0x35):
                    next_load=nodes[node_index+1]
                    leaf=self.instance_field_path(base.source_type_index,args[1],next_load)
                    if leaf:
                        proof=leaf['fieldAccessor'];path=proof['readPath']
                        field_at({path['offset']:leaf},next_load[2],next_load[0],next_load[1])
                        self.field_accessors[proof['metadataFieldIndex'],proof['member']]=proof
                        temp='greaStateValue'+str(self.ordinal)
                        out.append('var '+temp+' = (('+proof['owner']+')'+base.text+').@'+proof['member']+';')
                        stack.append(Value(temp,leaf['identity'],leaf['storage'],type=leaf['type']))
                        self.evidence.append(dict(kind='source-instance-field-path',instruction=self.ordinal,
                                             receiverTypeIndex=base.source_type_index,offset=args[1],
                                             metadataFieldIndex=proof['metadataFieldIndex'],readPath=path))
                        st.skip_rows=1
                        return OP_CONTINUE
                inlined=self.inlined_call(base,row,node_index,nodes)if self.object_abi else None
                inlined_kind='inlined-method'
                if not inlined and self.object_abi:inlined=self.effect_call(base,node_index,nodes);inlined_kind='inlined-effect'
                if inlined:
                    target,width=inlined;skip_at[node_index+1]=width-1
                    text=base.text+'.@'+(target['propertyName']if target.get('propertyKind')=='get'else target['name']+'()')
                    record=dict(instruction=self.ordinal,kind=inlined_kind,metadataMethodIndex=target['metadataMethodIndex'],
                                instructions=width,source=target['evidence'])
                    if 'truthConsumer' in target:
                        record.update(kind='inlined-nonzero-field-getter', offset=args[1], consumer=target['truthConsumer'])
                    self.dependencies.add(target['metadataMethodIndex']);self.evidence.append(record)
                    ret=target['result']
                    if ret['identity']=='void':out.append(text+';')
                    else:
                        temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+text+';')
                        stack.append(self.inlined_result(target,temp))
                    return OP_CONTINUE
                if not self.object_abi or op!=0x28 or args[0]!=2:raise
                text=self.read_bits(base,args[1]);temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = unchecked((int)('+text+'));');stack.append(Value(temp,'i32','i32'));return OP_CONTINUE
            temp='greaStateValue'+str(self.ordinal)
            # Materialize reads at their source position. Delaying a read
            # past a later store changes alias and null-exception behavior.
            dictionary_field = None
            if (base.identity == 'owner' and base.text == 'this' and base.interior is None
                    and f['storage'] == 'reference' and (f.get('type') or '').startswith('System.Collections.Generic.Dictionary<')):
                dictionary_field = f.get('metadataFieldIndex')
            out.append('var '+temp+' = '+text+';');stack.append(Value(temp,f['identity'],f['storage'],f.get('members'),root,writable_receiver=base.writable_receiver,type=f.get('type'),delegate=f.get('delegateContract'),reference_key=self.ordinal,source_type_index=f.get('typeDefinitionIndex'),generic_definition=f.get('genericDefinitionIndex'),generic_arguments=f.get('genericArguments'),dictionary_field=dictionary_field))
        elif op in (0x36,0x38,0x3a,0x3b) or op==0x39 and self.object_abi:
            v=stack.pop();base=stack.pop()
            if base.selected_receiver is not None:
                write_selected_field(self,base,op,*args,v,out)
                return OP_CONTINUE
            if node_index in component_stores and base.identity=='selected-parameter-field':
                parameter,stride=component_stores[node_index]
                first,_,zero=self.field(parameter,args[1],op,args[0],True)
                second,_,one=self.field(parameter,args[1]+stride,op,args[0],True)
                value=self.cast(v,first)
                out.extend(['if ('+base.text+') {',self.store_statement(second,one,value),'} else {',
                            self.store_statement(first,zero,value),'}'])
                self.evidence.append(dict(kind='boolean-indexed-parameter-store',instruction=self.ordinal,
                                     parameter=parameter.value_parameter,offsets=[args[1],args[1]+stride],
                                     members=[first['target'],second['target']]))
                return OP_CONTINUE
            if op==0x39 and v.storage=='double' and self.double_words(base,args[1],args[0]):
                bits='greaDoubleBits'+str(self.ordinal)
                out.append('ulong '+bits+' = unchecked((ulong)System.BitConverter.DoubleToInt64Bits('+v.text+'));')
                out.append(self.store_bits(base,args[1],bits))
                out.append(self.store_bits(base,args[1]+4,'('+bits+' >> 32)'))
                self.evidence.append(dict(instruction=self.ordinal,kind='frame-double-write',offset=(base.constant or 0)+args[1]))
                return OP_CONTINUE
            if (self.object_abi and self.single_store_constructor and base.storage=='pending' and base.text in fresh_sites
                    and base.source_type_index is not None):
                between = nodes[fresh_sites[base.text]+1:node_index]
                pure_float = False
                if op == 0x38 and v.storage == 'float':
                    from .wasm_store_constructors import pure_single_float_argument
                    pure_float = pure_single_float_argument(between)
                # The already evaluated integer argument can be converted to
                # f32 by WASM without trapping or touching the fresh object.
                if op == 0x38 and len(between) >= 2 and between[-1][0] in (0xb2, 0xb3):
                    between = between[:-1]
                copies = between[:-1]
                single_operand = between and between[-1][0] in (0x20,0x41,0x42,0x43,0x44) and (
                    not copies or len(copies)==1 and copies[0][0]==0x22 or len(copies)==2
                    and copies[0][0]==0x21 and copies[1]==(0x20,copies[0][1]))
                if single_operand or pure_float:
                    ctor = self.single_store_constructor(base.source_type_index,op,args[0],args[1])
                    if ctor and v.storage not in ('pending','pointer','metadata'):
                        param = ctor['parameter']
                        arg = self.cast(v,param)
                        temp = 'greaObject'+str(self.ordinal)
                        out.append('var '+temp+' = new '+ctor['type']+'(('+param['type']+')('+arg+'));')
                        built = Value(temp,'18:'+str(base.source_type_index),'reference',type=ctor['type'],
                                      source_type_index=base.source_type_index,reference_key=self.ordinal)
                        self.publish_constructed(base,built,out,stack)
                        self.dependencies.add(ctor['metadataMethodIndex'])
                        self.evidence.append(dict(instruction=self.ordinal,kind='inlined-store-constructor',
                            metadataMethodIndex=ctor['metadataMethodIndex'],allocation=base.allocation,source=ctor['evidence']))
                        return OP_CONTINUE
            if not self.writable(base):raise ValueError('State IR foreign receiver mutation requires a separate contract')
            if node_index in split_clears:
                completion=split_clears.pop(node_index)
                if completion:
                    at,alignment,store,proof=completion
                    desc,_,path=self.field(base,at,store,alignment,True)
                    if (desc.get('metadataFieldIndex')!=proof['metadataFieldIndex'] or
                            any(desc.get(k) for k in ('callSetter','valueSetter','accessViaSourceSetter'))):
                        raise ValueError('Split field clear changed its managed destination')
                    out.append(self.store_statement(desc,path,self.cast(Value('0','i32','i32',constant=0),desc)))
                    self.evidence.append(dict(instruction=self.ordinal,kind='split-field-clear',**proof))
                return OP_CONTINUE
            if self.object_abi and op in (0x3a, 0x3b):
                width = 1 if op == 0x3a else 2
                part = self.raw_zero_word_part(base, args[1], args[0], width)
                if part:
                    start, shift = part
                    mask = (1 << (8 * width)) - 1
                    keep = 0xffffffff ^ (mask << shift)
                    dest = f'greaSlot{start}'
                    bits = f'(unchecked((uint)({self.integer(v)})) & {mask:#x}u)'
                    out.append(f'{dest} = ({dest} & {keep:#x}u) | ({bits} << {shift});')
                    self.evidence.append(dict(instruction=self.ordinal, kind='raw-zero-word-part-store',
                                              offset=start + shift // 8, bytes=width, wordOffset=start))
                    return OP_CONTINUE
            if self.object_abi and base.identity=='frame':self.pending_frame_store=self.slot_type(v)
            try:f,root,text=self.field(base,args[1],op,args[0],True,value_store=True)
            except ValueError:
                self.pending_frame_store=None
                if op == 0x3b and (parts := split_narrow_frame_cell(self, base, args[1], args[0], store=True)):
                    lo, hi = parts
                    value = 'greaHalfword'+str(self.ordinal)
                    out.extend([f'uint {value} = unchecked((uint)({self.integer(v)}));',
                                f'{lo} = unchecked((byte){value});',
                                f'{hi} = unchecked((byte)({value} >> 8));'])
                    return OP_CONTINUE
                if op in (0x3a, 0x3b) and (access := subword(self, base, args[1], op, args[0], store=True)):
                    word, kind, shift, mask = access
                    preserved = 0xffffffff ^ (mask << shift)
                    out.append(f'{word} = unchecked(({kind})(((uint){word} & 0x{preserved:08x}u) | '
                               f'(((uint)({self.integer(v)}) & 0x{mask:x}u) << {shift})));')
                    return OP_CONTINUE
                if (self.object_abi and not self.diagnostic and op in (0x3a,0x3b) and base.storage=='reference'
                        and base.interior is None and base.element is None and base.allocation is None
                        and base.parameter_location is None and re.fullmatch(r'@?[A-Za-z_]\w*',base.text)):
                    from .wasm_byte_stores import split_field_clear
                    layout=base.members
                    if layout is None and self.reference_layout and base.source_type_index is not None:
                        layout=self.reference_layout(base.source_type_index)
                    group=split_field_clear(nodes,node_index,layout)
                    if group:
                        at,writes=group
                        _,alignment,store=MEMORY[layout[at]['storage']]
                        desc,_,_=self.field(base,at,store,alignment,True)
                        if (desc.get('metadataFieldIndex')==layout[at]['metadataFieldIndex'] and
                                not any(desc.get(k) for k in ('callSetter','accessViaSourceSetter','valueSetter'))):
                            proof=dict(metadataFieldIndex=desc['metadataFieldIndex'],fieldOffset=at,byteWidth=1<<alignment,
                                       writes=[dict(blockInstruction=j,offset=a,width=n) for j,a,n in writes])
                            split_clears.update(dict.fromkeys(j for j,_,_ in writes[1:]))
                            split_clears[writes[-1][0]]=at,alignment,store,proof
                            return OP_CONTINUE
                if (self.object_abi and base.identity=='frame' and op==0x3a and args[0]==0
                        and v.storage=='bool' and node_index and 0x45<=nodes[node_index-1][0]<=0x66):
                    at=(base.constant or 0)+args[1]
                    if at%4==0 and at in self.frame_written and self.integral_frame_word(at):
                        slot=self.frame_slots[at]
                        dest='greaSlot'+str(at)
                        out.append(dest+' = unchecked(('+slot['type']+')(((uint)'+dest+' & 0xffffff00u) | ('+v.text+' ? 1u : 0u)));')
                        st.last_boolean_byte=(node_index,at)
                        self.evidence.append(dict(instruction=self.ordinal,kind='boolean-byte-in-frame-word',offset=at,wordType=slot['type']))
                        return OP_CONTINUE
                if self.object_abi and op==0x38 and args[0]==2 and v.storage=='float':
                    converted=self.float_frame_store(base,args[1],v.text)
                    if converted:
                        out.append(converted)
                        return OP_CONTINUE
                if (self.object_abi and base.storage=='reference' and base.interior is None
                        and v.storage in self.integral_storage and op in (0x36,0x3b) and args[0] <= (2 if op==0x36 else 1)):
                    from .wasm_inlined_effects import preceding_i32_constant
                    bits = v.constant if v.constant is not None else preceding_i32_constant(nodes,node_index)
                    stores = self.constant_field_stores(base,args[1],4 if op==0x36 else 2,bits)
                    if stores:
                        out.extend(stores)
                        return OP_CONTINUE
                if not self.object_abi or op!=0x36 or args[0]!=2:raise
                out.append(self.store_bits(base,args[1],self.integer(v)));return OP_CONTINUE
            self.pending_frame_store=None
            if (self.frame_records and base.identity=='frame' and f['storage']=='bool' and
                    ((base.constant or 0)+args[1] in self.frame_records.boxed_booleans or
                     self.frame_entries is not None and id(row) in self.frame_records.scalar_writes) and
                    v.storage!='bool' and v.constant not in (0,1) and id(row) not in self.frame_records.canonical_booleans):
                raise ValueError('Object IR Boolean frame store requires canonical source bits')
            out.append(self.store_statement(f,text,self.cast(v,f)));self.evidence.append(dict(instruction=self.ordinal,kind='store',rootFieldOffset=root,fieldOffset=args[1],targetType=f['type']))
        elif op==0x29 and self.object_abi:
            if self.inline_parameter_copy(st) or self.inline_member_frame_copy(st):
                return OP_CONTINUE
            if args[0]not in (2,3):raise ValueError('Object IR i64 load alignment is unproved')
            base=stack.pop()
            if base.identity == 'frame':
                at = (base.constant or 0) + args[1]
                cell = self.frame_slots.get(at, {})
                payload = cell.get('scalarAbiField')
                if payload:
                    if not self.typed_frame_cell_written(at,cell):
                        raise ValueError('Object IR scalar value read before frame write')
                    temp = 'greaStateValue'+str(self.ordinal)
                    out.append('var '+temp+' = greaSlot'+str(at)+'.@'+payload['target']+';')
                    stack.append(Value(temp, payload['identity'], payload['storage'], type=payload['type']))
                    return OP_CONTINUE
                if (cell.get('storage')=='managed-i64' and self.frame_records and self.frame_records.window(at,8)==[at]
                        and cell.get('typeDefinitionIndex') is not None):
                    if not self.typed_frame_cell_written(at,cell):
                        raise ValueError('Object IR scalar value read before frame write')
                    temp = 'greaStateValue'+str(self.ordinal)
                    out.append('var '+temp+' = greaSlot'+str(at)+';')
                    value=Value(temp,cell['identity'],'managed-i64',type=cell['type'],
                                source_type_index=cell['typeDefinitionIndex'])
                    transform=tuple(nodes[node_index+1:node_index+4])
                    expr=self.payload_property(value,transform) if len(transform)==3 else None
                    if expr:
                        result_name=temp+'Result'
                        out.append('double '+result_name+' = '+expr+';')
                        value=Value(result_name,'double','double',type='double')
                        st.skip_rows=len(transform)
                    stack.append(value)
                    self.evidence.append(dict(instruction=self.ordinal,kind='managed-scalar-load',offset=at,
                                         typeDefinitionIndex=cell['typeDefinitionIndex']))
                    return OP_CONTINUE
            # LLVM may move a whole value as consecutive i64 lanes in either order.
            if (base.identity == 'frame' and self.frame_records and stack and node_index >= 2
                    and nodes[node_index-1] == (0x20, self.frame['local']) and nodes[node_index-2][0] == 0x20
                    and nodes[node_index-2][1] != self.frame['local']):
                at = (base.constant or 0) + args[1]
                aggregate = self.frame_records.aggregate_at(at, 8)
                dst = stack[-1]
                if (aggregate and aggregate[0] in self.frame_written
                        and self.writable(dst) and dst.storage == 'reference' and dst.interior is None
                        and dst.element is None and dst.allocation is None and dst.source_type_index is not None):
                    start, cell = aggregate
                    size = self.field_size(cell)
                    lanes = whole_field_i64_lanes(nodes, node_index, start-(base.constant or 0), size)
                    layout = dst.members if dst.members is not None else self.reference_layout(dst.source_type_index) if self.reference_layout else None
                    member = (layout or {}).get(lanes[0]) if lanes else None
                    if (member and member.get('storage') == 'struct'
                            and member.get('typeDefinitionIndex') == cell.get('typeDefinitionIndex') is not None
                            and member.get('identity') == cell['identity'] and member.get('metadataFieldIndex') is not None
                            and member.get('target') and not any(member.get(flag) for flag in (
                                'byRef', 'sourceExplicitLayout', 'sourceFieldReadonly', 'readOnly',
                                'accessViaSourceSetter', 'valueSetter', 'targetApiAdapter', 'getter'))):
                        stack.pop()
                        out.append(dst.text+'.@'+member['target']+' = greaSlot'+str(start)+';')
                        skip_at[node_index+1] = lanes[1]
                        self.dependencies.require_field(member)
                        self.evidence.append(dict(instruction=self.ordinal, kind='aggregate-lane-field-copy', offset=start,
                                             fieldOffset=lanes[0], bytes=size, typeDefinitionIndex=cell['typeDefinitionIndex'],
                                             metadataFieldIndex=member['metadataFieldIndex']))
                        return OP_CONTINUE
            # A native 8-byte copy can carry two managed references. Record the
            # field types at the source and let FrameRecords prove the whole transfer.
            following=nodes[node_index+1] if node_index+1<len(nodes) else ()
            if (self.frame_hints is not None and self.frame and base.identity=='frame' and stack
                    and stack[-1].identity=='frame' and len(following)==3 and following[0]==0x37
                    and following[1] in (2,3)):
                source=(base.constant or 0)+args[1]
                destination=(stack[-1].constant or 0)+following[2]
                lanes=[self.frame_slots.get(source+n) for n in (0,4)]
                if (min(source,destination)>=0 and max(source,destination)+8<=self.frame['size']
                        and source%4==destination%4==0 and abs(source-destination)>=8
                        and {source,source+4}<=self.frame_written
                        and all(d and ELEMENT_SIZES.get(d['storage'])==4 for d in lanes)
                        and any(d['storage']=='reference' for d in lanes)):
                    self.frame_hints.append((source,dict(size=8,alignment=4,fields=dict(zip((0,4),lanes)))))
            try:
                f,root,text=self.field(base,args[1],op,args[0])
                if f['storage']not in ('long','ulong'):raise ValueError('Not an integral i64 field')
            except ValueError:pass
            else:
                temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+text+';');stack.append(Value(temp,f['identity'],f['storage'],type=f['type'],source_type_index=f.get('typeDefinitionIndex'),generic_definition=f.get('genericDefinitionIndex'),generic_arguments=f.get('genericArguments')));return OP_CONTINUE
            if base.identity!='frame' and self.value_descriptor:
                try:
                    field, _, text = self.field(base, args[1], op, args[0], value_load=True)
                except ValueError:
                    field = {}
                if field.get('storage') == 'managed-i64':
                    temp = 'greaStateValue'+str(self.ordinal)
                    out.append('var '+temp+' = '+text+';')
                    stack.append(Value(temp,field['identity'],'managed-i64',type=field['type'],
                                       source_type_index=field['typeDefinitionIndex']))
                    self.evidence.append(dict(instruction=self.ordinal,kind='whole-scalar-field-read',
                                             metadataFieldIndex=field['metadataFieldIndex'],payloadField=field['opaqueI64']))
                    return OP_CONTINUE
            lo=self.read_bits(base,args[1]);hi=self.read_bits(base,args[1]+4);temp='greaPacked'+str(self.ordinal)
            out.append('ulong '+temp+' = (ulong)('+lo+') | ((ulong)('+hi+') << 32);');stack.append(Value(temp,'i64','i64'))
            self.evidence.append(dict(instruction=self.ordinal,kind='packed-load64',offset=args[1]))
        elif op in (0x37,0x3e) and self.object_abi:
            if args[0]not in (2,3):raise ValueError('Object IR i64 store alignment is unproved')
            value=stack.pop();base=stack.pop()
            if op == 0x37 and base.identity == 'frame' and value.storage in ('i64', 'long', 'ulong'):
                at = (base.constant or 0) + args[1]
                slot = self.frame_slots.get(at, {})
                if slot.get('scalarAbiField'):
                    text = self.cast(value,slot)
                    if self.write_sites:
                        self.write_sites.observe(row,at,slot)
                    out.append('greaSlot'+str(at)+' = '+text+';')
                    self.frame_written.add(at)
                    self.evidence.append(dict(instruction=self.ordinal,kind='managed-scalar-spill',offset=at,type=slot['type']))
                    return OP_CONTINUE
            scalar_desc = None
            if op == 0x37 and value.storage == 'struct' and base.identity == 'frame' and self.value_descriptor:
                scalar_desc = self.value_descriptor(value.source_type_index)
                if scalar_desc and (scalar_desc.get('scalarFrameBytes') != 8 or scalar_desc['identity'] != value.identity):
                    scalar_desc = None
            if op == 0x37 and (value.storage == 'managed-i64' or scalar_desc) and base.identity == 'frame':
                at = (base.constant or 0) + args[1]
                desc = dict(identity=value.identity, storage='managed-i64', type=value.type, typeDefinitionIndex=value.source_type_index)
                if scalar_desc:
                    desc['scalarAbiField'] = scalar_desc['scalarAbiField']
                if self.write_sites:
                    self.write_sites.observe(row,at,desc)
                if self.frame_hints is not None:
                    self.frame_hints.append((at, dict(size=8, alignment=8, fields={0:desc})))
                if not self.frame_records or self.frame_records.slots.get(at, {}).get('identity') != value.identity:
                    raise ValueError('Object IR scalar struct spill lacks a matching typed frame slot')
                self.frame_written.add(at)
                out.append('greaSlot'+str(at)+' = '+value.text+';')
                self.evidence.append(dict(instruction=self.ordinal, kind='managed-scalar-spill', offset=at,
                                          type=value.type, typeDefinitionIndex=value.source_type_index))
                return OP_CONTINUE
            if op == 0x37 and value.storage == 'managed-i64' and self.writable(base):
                member, _, dest = self.field(base, args[1], op, args[0], store=True, value_store=True)
                if (member['storage'],member['identity'],member.get('typeDefinitionIndex')) != (
                        'managed-i64',value.identity,value.source_type_index):
                    raise ValueError('Object IR scalar struct field type differs')
                out.append(self.store_statement(member,dest,value.text))
                self.evidence.append(dict(instruction=self.ordinal,kind='whole-scalar-field-write',
                                         metadataFieldIndex=member['metadataFieldIndex'],payloadField=member['opaqueI64']))
                return OP_CONTINUE
            if value.storage not in ('i64','long','ulong'):raise ValueError('Object IR packed store needs an i64 value')
            if op==0x37:
                try:
                    f,_,dest=self.field(base,args[1],op,args[0],True)
                    if f['storage']not in ('long','ulong'):raise ValueError('Not an integral i64 field')
                except ValueError:pass
                else:
                    if not self.writable(base):raise ValueError('State IR foreign receiver mutation requires a separate contract')
                    out.append(self.store_statement(f,dest,self.cast(value,f)));return OP_CONTINUE
                if self.value_descriptor and base.identity != 'frame' and self.writable(base):
                    try:
                        member, _, dest = self.field(base, args[1], op, args[0], store=True, value_store=True)
                    except ValueError:
                        member = {}
                    if member.get('storage') == 'managed-i64':
                        # The field proof covers the entire eight-byte value.
                        # Zero initializes its only payload; other bit patterns
                        # require the original bit-preserving conversion.
                        text = 'default('+member['type']+')' if value.constant == 0 else self.cast(value,member)
                        out.append(self.store_statement(member,dest,text))
                        self.evidence.append(dict(instruction=self.ordinal,kind='whole-scalar-field-write',
                                                 metadataFieldIndex=member['metadataFieldIndex'],payloadField=member['opaqueI64']))
                        return OP_CONTINUE
                if (value.constant is not None and self.writable(base) and base.interior is None
                        and base.element is None and base.parameter_location is None and base.allocation is None
                        and (base.storage == 'reference' or base.identity == 'owner')):
                    stores = self.constant_field_stores(base,args[1],8,value.constant)
                    if stores:
                        out.extend(stores)
                        return OP_CONTINUE
            value=replace(value,text=self.wide(value))
            if op==0x3e and args[0]!=2:raise ValueError('Object IR i64.store32 alignment is unproved')
            if op == 0x3e and self.writable(base) and (base.storage == 'reference' or base.identity == 'owner') and base.interior is None:
                layout = base.members
                if layout is None and self.reference_layout and base.source_type_index is not None:
                    layout = self.reference_layout(base.source_type_index)
                lane = (layout or {}).get(args[1],{})
                enum = lane.get('enumLayout') or {}
                if (lane.get('enumUnderlying') == 'int' and enum.get('underlyingKind') == 8
                        and enum.get('typeDefinitionIndex') == lane.get('typeDefinitionIndex')
                        and enum.get('metadataFieldIndex') is not None and lane.get('metadataFieldIndex') is not None
                        and not lane.get('sourceExplicitLayout') and not lane.get('targetApiAdapter')):
                    lane,_,dest = self.field(base,args[1],0x36,2,True)
                    out.append(self.store_statement(lane,dest,'unchecked(('+lane['type']+')(int)('+value.text+'))'))
                    self.evidence.append(dict(instruction=self.ordinal,kind='truncated-enum-store',offset=args[1],
                        metadataFieldIndex=lane['metadataFieldIndex'],enumLayout=enum))
                    return OP_CONTINUE
            if op==0x37 and base.identity=='frame' and self.frame and self.runtime_check:
                from .wasm_state_frames import immediate_box_operands
                at=(base.constant or 0)+args[1]
                # A float local may quiet a signalling NaN merely by being read on Mono.
                # Keep the companion to an integral word in integer storage for the whole spill.
                lanes=(at,at+4)
                missing=[n for n in lanes if n not in self.frame_slots]
                if (at%4==0 and 0<=at<=self.frame['size']-8 and len(missing)==1
                        and any(self.integral_frame_word(n) for n in lanes) and missing[0] not in self.frame_used
                        and not (self.frame_records and self.frame_records.touches(missing[0],4))
                        and not any(s<missing[0]+4 and missing[0]<s+ELEMENT_SIZES.get(d['storage'],4)
                                    for s,d in self.frame_slots.items())):
                    for call in range(node_index+4,min(node_index+8,len(nodes))):
                        if immediate_box_operands(nodes,node_index,call,self.frame['local'],at):
                            call_row=nodes[call]
                            key=('direct',call_row[1],0) if call_row[0]==0x10 else ('indirect',nodes[call-1][1],call_row[1])
                            if (self.runtime_check(key) or {}).get('kind')=='box':
                                self.frame_slots[missing[0]]=dict(identity='uint',storage='uint',type='uint',packedIntegerLane=True)
                            break
            out.append(self.store_bits(base,args[1],value.text))
            if op==0x37:out.append(self.store_bits(base,args[1]+4,'('+value.text+' >> 32)'))
            self.evidence.append(dict(instruction=self.ordinal,kind='packed-store64'if op==0x37 else'packed-store32',offset=args[1]))
        elif op==0xa7 and self.object_abi:
            value=stack.pop()
            if value.storage not in ('i64','long','ulong'):raise ValueError('Object IR wrap needs i64')
            if self.packed_property_write and stack and stack[-1].storage=='reference':
                from .wasm_value_abi import packed_store_offset
                at=packed_store_offset(nodes,node_index)
                receiver=stack[-1]
                if (at is not None and receiver.interior is None and receiver.allocation is None and receiver.element is None
                        and receiver.source_type_index is not None and self.writable(receiver)):
                    setter=self.packed_property_write(receiver.source_type_index,at)
                    if setter and setter['evidence']['metadataMethodIndex']!=self.source_method:
                        stack.pop()
                        bits='greaPacked'+str(self.ordinal)
                        out.append('ulong '+bits+' = '+self.wide(value)+';')
                        lanes={n:'System.BitConverter.Int32BitsToSingle(unchecked((int)('+bits+(' >> 32' if n else '')+')))' for n in (0,4)}
                        out.append(receiver.text+'.@'+setter['property']+' = '+record_initializer(setter,lanes)+';')
                        self.dependencies.add(setter['evidence']['metadataMethodIndex'])
                        self.evidence.append(dict(instruction=self.ordinal,kind='packed-value-property-store',offset=at,
                                             bytes=8,source=setter['evidence']))
                        st.skip_rows=7
                        return OP_CONTINUE
            bits=None if value.constant is None else value.constant&0xffffffff
            constant=bits if bits is None or bits<0x80000000 else bits-0x100000000
            stack.append(Value('unchecked((int)('+value.text+'))','i32','i32',constant=constant))
        elif op in (0xac,0xad) and self.object_abi:
            value=self.integer(stack.pop());cast_type='long'if op==0xac else'uint'
            stack.append(Value('unchecked((ulong)('+cast_type+')('+value+'))','i64','i64'))
        elif op in (0x30,0x31,0x32,0x33) and self.object_abi:
            # i64.load8/16 (s/u): an exact narrow field widened as IL does.
            base=stack.pop()
            if base.selected_receiver is not None:
                stack.append(read_selected_field(self,base,op,*args,out))
                return OP_CONTINUE
            f,_,text=self.field(base,args[1],{0x30:0x2c,0x31:0x2d,0x32:0x2e,0x33:0x2f}[op],args[0])
            temp='greaStateValue'+str(self.ordinal);out.append('ulong '+temp+' = unchecked((ulong)(long)('+text+'));');stack.append(Value(temp,'i64','i64'))
        elif op in (0x3c,0x3d) and self.object_abi:
            value=stack.pop();base=stack.pop()
            if not self.writable(base):raise ValueError('State IR foreign receiver mutation requires a separate contract')
            f,_,dest=self.field(base,args[1],{0x3c:0x3a,0x3d:0x3b}[op],args[0],True)
            out.append(dest+' = unchecked(('+f['type']+')('+self.wide(value)+'));')
        elif op in (0x34,0x35) and self.object_abi:
            base=stack.pop()
            if base.selected_receiver is not None:
                stack.append(read_selected_field(self,base,op,*args,out))
                return OP_CONTINUE
            f,_,text=self.field(base,args[1],0x28,args[0])
            if f['storage']not in ('int','uint'):raise ValueError('Extended load requires exact i32 field')
            temp='greaStateValue'+str(self.ordinal);value='unchecked((int)('+text+'))'if op==0x34 else'unchecked((uint)('+text+'))'
            out.append('ulong '+temp+' = unchecked((ulong)('+('long'if op==0x34 else'uint')+')('+value+'));');stack.append(Value(temp,'i64','i64'))
        elif 0x50<=op<=0x5a and self.object_abi:
            if op==0x50:stack.append(Value('('+self.wide(stack.pop())+' == 0UL)','bool','bool'));return OP_CONTINUE
            b=self.wide(stack.pop());a=self.wide(stack.pop())
            if op in (0x53,0x55,0x57,0x59):a='unchecked((long)('+a+'))';b='unchecked((long)('+b+'))'
            operator={0x51:'==',0x52:'!=',0x53:'<',0x54:'<',0x55:'>',0x56:'>',0x57:'<=',0x58:'<=',0x59:'>=',0x5a:'>='}[op]
            stack.append(Value('('+a+' '+operator+' '+b+')','bool','bool'))
        else:
            return OP_UNHANDLED
