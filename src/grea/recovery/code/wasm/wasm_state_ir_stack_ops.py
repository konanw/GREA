"""Locals, globals, stack shuffles and frame/enumerator copies in the state IR instruction loop.

Mixin of ``wasm_state_ir._Lower``; ``seq`` calls the handler with its loop state.
"""

from dataclasses import replace

from grea.recovery.code.wasm.wasm_enumerator_fields import COPY_TO_ENUMERATOR_FIELD
from grea.recovery.code.wasm.wasm_location_choices import (
    LOADS, UNPROVED_MERGE, RetryMergedLocation, feeds_later_select, identical_metadata, local_arms,
    location_consumer, location_consumers, location_kind, loop_location_root,
    location_transfer, read_choice, remember_local, select_location, select_method_info, transfer_location,
)
from grea.recovery.code.wasm.wasm_projected_calls import CHECK_PROJECTED_RECEIVER
from grea.recovery.code.wasm.wasm_state_ir_values import OP_CONTINUE, OP_UNHANDLED, Value, _RetryLocalType


class StackOps:
    def selected_managed_read(self, yes, no, condition, load, out):
        """Apply one original load to the chosen location, after both addresses were evaluated."""
        if len(load) != 3 or not 0x28 <= load[0] <= 0x35:
            return None
        import json

        opcode, align, displacement = load
        narrow = {0x30:0x2c, 0x31:0x2d, 0x32:0x2e, 0x33:0x2f, 0x34:0x28, 0x35:0x28}
        arms = []
        offsets = []
        if any(value.storage=='i32' for value in (yes,no)) and not any(
                value.storage=='pointer' and value.identity=='owner' and value.text in self.this_names
                for value in (yes,no)):
            # The guarded-string rule handles nullable receivers separately.
            return None
        for value in (yes, no):
            if value.storage == 'i32' and value.constant is not None and load == (0x28, 2, 0):
                literal = next((item['usage'] for item in self.initialized
                                if item['address'] == value.constant and item['usage']['kind'] == 'string-literal'), None)
                if literal is None:
                    return None
                desc = dict(identity='string', storage='reference', type='string')
                expression = json.dumps(literal['text'], ensure_ascii=True)
                offsets.append(value.constant)
            elif (value.storage == 'pointer' and value.interior is not None and value.source_type_index is not None
                  and value.type and value.allocation is None and value.element is None
                  and value.parameter_location is None and value.identity not in ('frame','static-fields','returnptr')):
                # Only the typed field read can dereference the managed root.
                offset = value.interior + displacement
                receiver = replace(value, storage='reference', interior=None)
                desc, _, expression = self.field(receiver, offset, narrow.get(opcode, opcode), align, value_load=True)
                offsets.append(offset)
                if opcode in (0x34,0x35):
                    if desc['storage'] not in ('int','uint'):
                        return None
                    cast = '(long)(int)' if opcode == 0x34 else '(uint)'
                    expression = 'unchecked((ulong)'+cast+'('+expression+'))'
                elif opcode in narrow:
                    expression = 'unchecked((ulong)(long)('+expression+'))'
                if opcode in narrow:
                    desc = dict(identity='i64', storage='i64', type='ulong')
            else:
                return None
            arms.append((desc, expression))
        (left, left_text), (right, right_text) = arms
        keys = ('identity','storage','type','typeDefinitionIndex','genericDefinitionIndex','genericArguments','delegateContract')
        if (not left.get('type') or left['storage'] not in self.integral_storage + ('i64','bool','long','ulong','float','double','reference')
                or any(left.get(key) != right.get(key) for key in keys)):
            return None
        temp = 'greaStateValue'+str(self.ordinal)
        out.append('var '+temp+' = ('+condition+') ? '+left_text+' : '+right_text+';')
        self.evidence.append(dict(instruction=self.ordinal,kind='selected-managed-location-read',offsets=offsets,opcode=opcode))
        return Value(temp,left['identity'],left['storage'],type=left['type'],
                     source_type_index=left.get('typeDefinitionIndex'),generic_definition=left.get('genericDefinitionIndex'),
                     generic_arguments=left.get('genericArguments'),delegate=left.get('delegateContract'),reference_key=self.ordinal)

    def stack_op(self, st):
        """Lower one instruction of `st.row` when a branch here applies; OP_UNHANDLED otherwise."""
        args, node_index, nodes, op, out, row, stack = st.args, st.node_index, st.nodes, st.op, st.out, st.row, st.stack
        if op in (0x21, 0x22) and stack and stack[-1].selected_offsets:
            # The finite set describes an operand-stack selection only.
            # Local definitions and joins use the ordinary numeric value.
            stack[-1] = replace(stack[-1], selected_offsets=())
        if op==COPY_TO_ENUMERATOR_FIELD:
            source, offset = args
            receiver = stack.pop()
            member = self.enumerator_member(receiver, offset)
            cell = self.frame_slots.get(source)
            if (not member or receiver.interior is not None or not self.writable(receiver)
                    or not cell or cell['identity'] != member['identity']):
                raise ValueError('Object IR hoisted enumerator copy lacks a written value or exact field')
            if source not in self.frame_written:
                raise ValueError('Object IR whole value argument precedes its definite write')
            if receiver.source_type_index == self.owner_index:
                self.used.add(offset)
            out.append(receiver.text+'.@'+member['target']+' = greaSlot'+str(source)+';')
            self.evidence.append(dict(instruction=self.ordinal,kind='closed-enumerator-field-copy',sourceOffset=source,
                                 fieldIndex=member['metadataFieldIndex'],offset=offset,bytes=member['payloadBytes']))
        elif self.frame_records and op in (self.COPY, self.ZERO):
            if op == self.COPY:
                src, dst, width = args
                out.extend(self.frame_records.assign(dst, width, self.frame_written, src))
                self.evidence.append(dict(instruction=self.ordinal, kind='managed-frame-copy', sourceOffset=src, offset=dst, bytes=width))
            else:
                dst, width = args
                out.extend(self.frame_records.assign(dst, width, self.frame_written))
                self.evidence.append(dict(instruction=self.ordinal, kind='managed-frame-clear', offset=dst, bytes=width))
            if id(row) in self.frame_records.native_helpers:
                self.evidence[-1]['sourceHelper'] = self.frame_records.native_helpers[id(row)]
        elif op==0x20 and id(row)in self.ignored_reads:
            stack.append(Value('0','i32','i32',constant=0))
            self.evidence.append(dict(instruction=self.ordinal,kind='unused-receiver-local-read' if id(row) in self.dead_receivers else 'unused-hidden-local-read',
                                 local=args[0],metadataMethodIndex=self.ignored_reads[id(row)]))
            if targets := self.ignored_folded_contexts.get(id(row)):
                self.evidence[-1]['foldedMetadataMethodIndices'] = list(targets)
        elif op == 0x20 and self.general and (web := self.use_web[id(row)]) in self.merged_location_webs:
            access, consumed = location_consumer(nodes, node_index, write=True)
            origins = self.webs[web]['reads'][id(row)]
            if self.merged_location_webs[web] is not None and (not access or access[0] not in LOADS):
                raise ValueError(UNPROVED_MERGE)
            arms = local_arms(self, web, origins, st.location_writes.get(web, ()))
            if access is None and (transfer := location_transfer(nodes, node_index)) is not None:
                selected, st.skip_rows = transfer_location(self, web, arms, transfer)
                stack.append(selected)
                return OP_CONTINUE
            if access is None and not feeds_later_select(nodes, node_index):
                if len(origins) == len(arms) == 1:
                    # The exact address still takes the ordinary IR path, including
                    # the original consumer's checks for ABI, layout and escaping.
                    stack.append(arms[0][1])
                    return OP_CONTINUE
                raise ValueError(UNPROVED_MERGE)
            if access and access[0] in LOADS:
                stack.append(read_choice(self, arms, access, out, reason=UNPROVED_MERGE))
            else:
                displacement = nodes[node_index + 1][1] if consumed else 0
                stack.append(Value('', 'selected-location', 'pointer', location_arms=arms,
                                   location_web=web, location_displacement=displacement))
            st.skip_rows = consumed
        elif op==0x20 and self.general and self.web_kind(self.use_web[id(row)])=='alias':
            v=self.web_alias.get(self.use_web[id(row)])
            if v is None:raise ValueError('Object IR local read precedes its single definition')
            if v.storage in ('pointer','metadata','pending'):stack.append(v)
            else:
                temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(self.copied(v,temp))
        elif op==0x20 and self.general and self.web_kind(self.use_web[id(row)])=='variable':
            index=self.use_web[id(row)];origins=self.webs[index]['reads'][id(row)];v=None
            if id(row) in self.choice_reads:
                offsets = self.choice_reads[id(row)]
                load, align, displacement = nodes[node_index+1]
                receiver = self.entry_value(self.this_index)
                locations = [self.field(receiver, at+displacement, load, align) for at in offsets]
                info, _, expression = locations[-1]
                selector = 'greaFieldOffset' + str(self.web_numbers[index])
                for at, (_, _, member) in reversed(list(zip(offsets[:-1], locations[:-1]))):
                    expression = '(' + selector + ' == ' + str(at) + ' ? ' + member + ' : ' + expression + ')'
                temp = 'greaStateValue' + str(self.ordinal)
                out.append('var ' + temp + ' = ' + expression + ';')
                stack.append(Value(temp,info['identity'],info['storage'],info.get('members'),root=-4,
                                   writable_receiver=True,type=info.get('type'),delegate=info.get('delegateContract'),
                                   reference_key=self.ordinal,source_type_index=info.get('typeDefinitionIndex'),
                                   generic_definition=info.get('genericDefinitionIndex'),generic_arguments=info.get('genericArguments')))
                self.evidence.append(dict(instruction=self.ordinal,kind='merged-field-address-read',offsets=offsets,displacement=displacement))
                st.skip_rows=1
                return OP_CONTINUE
            if origins=={'entry'}:v=self.entry_value(args[0])
            elif len(origins)==1:
                exact=self.definition_values.get((index,next(iter(origins))))
                if exact and exact.storage in ('reference','pointer','metadata','pending'):v=exact
            if v is not None:
                if v.storage in ('pointer','metadata','pending')or origins=={'entry'} and args[0]<self.first_local:stack.append(v)
                else:
                    temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(self.copied(v,temp))
                self.evidence.append(dict(instruction=self.ordinal,kind='single-reaching-definition',local=args[0],sourceIdentity=v.identity))
            else:
                reaching=[self.definition_values.get((index,o)) for o in sorted(origins,key=str)]
                if any(v and v.storage=='pending'for v in reaching):raise ValueError('Object IR pending allocation crosses a merge before construction')
                if (len(reaching)>1 and all(v is not None and v.storage=='pointer' and v.interior is not None and v.allocation is None
                        and v.element is None for v in reaching) and all(v==reaching[0] for v in reaching[1:])):
                    # Every path computes the same field address of the same receiver (LLVM sinks the shared
                    # store below the merge). Equal names imply one dominating receiver definition.
                    stack.append(reaching[0])
                    self.evidence.append(dict(instruction=self.ordinal,kind='same-address-merge',local=args[0],offset=reaching[0].interior))
                    return OP_CONTINUE
                if any(v and v.storage in ('pointer','metadata')for v in reaching):
                    metadata = identical_metadata(reaching) if self.prove_location_choices else None
                    if metadata is not None:
                        stack.append(metadata)
                        self.evidence.append(dict(instruction=self.ordinal, kind='identical-metadata-merge',
                                                  local=args[0], sourceIdentity=metadata.identity))
                        return OP_CONTINUE
                    if self.prove_location_choices and location_consumers(self.nodes, self.webs[index]):
                        raise RetryMergedLocation(index, loop_location_root(self, index, reaching))
                    raise ValueError('Object IR symbolic local crosses an unproved merge')
                d=self.declare(index,None)
                temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+d['name']+';')
                if self.object_abi and d['storage'] in ('i32','int') and nodes[node_index+1:node_index+3] == [(0x28,2,0),(0x41,0)]:
                    choices = self.merged_method_load(reaching, nodes[node_index+3:node_index+5])
                    if choices:
                        stack.append(Value(temp,'method-choice','metadata',method_choices=choices))
                        st.skip_rows=1
                        return OP_CONTINUE
                possibilities=()
                if d['storage']=='reference':
                    inputs = [self.entry_value(args[0]) if origin == 'entry' else self.definition_values.get((index,origin))
                              for origin in sorted(origins,key=str)]
                    if all(value is not None and value.interior is None and value.allocation is None and
                           (value.storage=='reference' or value.storage=='i32' and value.constant==0) for value in inputs):
                        possibilities=tuple(self.declaration_of(value) if value.storage=='reference' else None for value in inputs)
                # A loop read can precede the managed definition on a back edge.
                # A reused parameter slot also qualifies if none of its reaching
                # definitions can use the incoming parameter. Replay must still
                # validate every assignment to the web against the reference.
                null_word = (index if ('entry' not in self.webs[index]['defs'] or self.has_zero_entry(index))
                             and d['storage'] in ('i32','int')
                             and all(v is None or v.storage=='i32' and v.constant==0 for v in reaching) else None)
                # Call results among the definitions that reach this read; any of them can be the value.
                produced=tuple(sorted(v.reference_key[1] for v in reaching if v is not None and v.interior is None
                                      and isinstance(v.reference_key,tuple) and v.reference_key[0]=='result')) if possibilities else ()
                # A delegate read back from a merged local is still invoked through its type's Invoke. Reads
                # of the local between two of its assignments are the same object, which is what the three
                # dispatch loads of one invocation must prove.
                contract=self.delegate_of(d) if self.delegate_of and self.object_abi and d['storage']=='reference' else None
                stack.append(Value(temp,d['identity'],d['storage'],d.get('members'),type=d['type'],source_type_index=d.get('typeDefinitionIndex'),generic_definition=d.get('genericDefinitionIndex'),generic_arguments=d.get('genericArguments'),reaching_references=possibilities,reaching_results=produced,nullable_word_web=null_word,
                                   delegate=contract,reference_key=('read',index,self.variable_writes.get(index,0)) if contract else None,
                                   merged_reference_read=id(row) if possibilities else None))
        elif op==0x20:
            index=args[0]
            if self.object_abi and index in self.aliases:
                v=self.aliases[index]
                if v.storage in ('pointer','metadata','pending'):stack.append(v)
                else:
                    temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(self.copied(v,temp))
            elif self.hidden and index==0:stack.append(Value('greaResult','returnptr','pointer',self.result['components'],root=-1,writable_receiver=True))
            elif index in self.local_slots:
                v=self.local_slots[index];temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(replace(v,text=temp,constant=0 if self.object_abi else None))
            elif index in self.param_slots:
                v=self.param_slots[index];temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(Value(temp,v.identity,v.storage))
            elif index==self.this_index and not self.static:stack.append(Value('this','owner','reference',self.fields,writable_receiver=True,type=self.owner_type,source_type_index=self.owner_index))
            else:
                i=index-(0 if self.static else 1)-int(self.hidden)
                if not 0<=i<len(self.parameters):raise ValueError('State IR reads an unbound local or MethodInfo')
                stack.append(self.entry_value(index))
        elif op == 0x21 and id(row) in self.shared_zero_writes:
            v = stack.pop()
            if v.storage!='i32' or v.constant!=0:
                raise ValueError('Object IR shared local zero does not reach its write')
            destinations = self.shared_zero_writes[id(row)]
            for w,origin in destinations:
                if self.web_kind(w)=='alias':
                    self.web_alias[w]=self.bind_alias(w,v,out,'greaZero'+str(self.ordinal)+'_'+str(self.web_numbers[w]))
                else:
                    d=self.declare(w,v)
                    out.append(d['name']+' = '+self.assign(w,d,v)+';')
                    self.remember_definition(w,origin,v,d)
            if len(destinations)>1:
                self.evidence.append(dict(kind='shared-local-zero-write',instruction=self.ordinal,
                                     nativeLocal=args[0],webs=len(destinations)))
        elif op == 0x21 and self.general and (web := self.def_web[id(row)]) in self.merged_location_webs:
            st.location_writes.pop(web, None)
            remember_local(self, web, self.webs[web]['writes'][id(row)], stack.pop(), out)
        elif op in (0x21,0x22) and self.general and self.web_kind(self.def_web[id(row)])=='alias':
            v=stack.pop();w=self.def_web[id(row)]
            self.web_alias[w]=self.bind_alias(w,v,out,'greaAlias'+str(self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='typed-local-write',local=args[0],sourceIdentity=v.identity))
            if op==0x22:stack.append(self.web_alias[w])
        elif op in (0x21,0x22) and self.general:
            index=self.def_web[id(row)];v=stack.pop();origin=self.webs[index]['writes'][id(row)]
            if id(row) in self.choice_writes:
                offset=self.choice_writes[id(row)]
                if v.identity!='owner' or v.storage!='pointer' or v.interior!=offset:
                    raise ValueError('Field choice does not use the original receiver')
                selector='greaFieldOffset'+str(self.web_numbers[index])
                self.alias_declarations[selector]='int'
                out.append(selector+' = '+str(offset)+';')
                return OP_CONTINUE
            if v.storage in ('pointer','metadata','pending'):
                v=self.bind_alias(index,v,out,'greaAddressBase'+str(self.ordinal))
                self.remember_definition(index,origin,v)
                if op==0x22:stack.append(v)
                self.evidence.append(dict(instruction=self.ordinal,kind='symbolic-local-write',local=args[0],sourceIdentity=v.identity))
                return OP_CONTINUE
            d=self.declare(index,v)
            out.append(d['name']+' = '+self.assign(index,d,v)+';')
            exact=self.remember_definition(index,origin,v,d)
            self.evidence.append(dict(instruction=self.ordinal,kind='typed-variable-write',local=index,variable=d['name']))
            if op==0x22:
                temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+d['name']+';')
                if v.storage=='reference':stack.append(replace(exact,text='(('+v.type+')'+temp+')'if v.type and v.type!=d['type']else temp))
                else:stack.append(Value(temp,d['identity'],d['storage'],d.get('members'),type=d['type'],source_type_index=d.get('typeDefinitionIndex'),generic_definition=d.get('genericDefinitionIndex'),generic_arguments=d.get('genericArguments')))
        elif op in (0x21,0x22):
            index=args[0];v=stack.pop()
            if self.object_abi:
                if index<0 or index>=self.first_local+len(self.local_types):raise ValueError('Object IR local outside source ABI')
                if v.storage in ('pointer','metadata','pending'):self.aliases[index]=v
                else:
                    temp='greaAlias'+str(self.ordinal);out.append('var '+temp+' = '+v.text+';');self.aliases[index]=self.copied(v,temp)
                self.evidence.append(dict(instruction=self.ordinal,kind='typed-local-write',local=index,sourceIdentity=v.identity))
                if op==0x22:stack.append(self.aliases[index])
                return OP_CONTINUE
            if index not in self.local_slots and index not in self.param_slots:raise ValueError('State IR parameter or MethodInfo reassignment requires a typed contract')
            target=(self.local_slots|self.param_slots)[index]
            if index in self.param_slots:
                pi=index-(0 if self.static else 1);value=self.cast(v,self.parameters[pi])
            elif target.storage in ('float','double'):
                if v.storage!=target.storage:raise ValueError('State IR float local assignment type differs')
                value=v.text
            else:value=self.integer(v)
            out.append(target.text+' = '+value+';')
            self.evidence.append(dict(instruction=self.ordinal,kind='local-write',local=index,wasmType=target.storage))
            if op==0x22:
                temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+target.text+';');stack.append(Value(temp,target.identity,target.storage))
        elif self.object_abi and op==0x24 and args==[3]:
            v=stack.pop()
            if not v.dispatch or v.dispatch['offset']!=12:raise ValueError('Object IR transient dispatch spill is not a delegate pointer')
            self.dispatch_spills[3]=v
        elif self.object_abi and op==0x23 and args==[3]:
            if 3 not in self.dispatch_spills:raise ValueError('Object IR transient dispatch spill is unbound')
            stack.append(self.dispatch_spills.pop(3))
        elif op==0x1a:
            dropped=stack.pop()
            if dropped.storage=='pending':raise ValueError('Object IR allocation is discarded before its constructor')
            st.dropped_result=(node_index,dropped) if dropped.reference_key==('result',self.ordinal-1) else None
        elif op==0x1b:
            condition=self.truth(stack.pop());no=stack.pop();yes=stack.pop()
            # LLVM may choose an offset before adding the receiver, or choose
            # between two addresses in one class's initialized static storage.
            load = nodes[node_index+1] if node_index+1<len(nodes) else ()
            if (self.prove_location_choices and load and load[0] == 0x21
                    and self.def_web.get(id(load)) in self.merged_location_webs
                    and all(location_kind(self, value) == 'literal' for value in (yes, no))):
                selected, st.skip_rows = select_location(self, yes, no, condition, nodes, node_index, out)
                stack.append(selected)
                return OP_CONTINUE
            base, offsets, consumed = None, (), 1
            if (self.object_abi and stack and stack[-1].storage=='reference' and yes.storage==no.storage=='i32'
                    and stack[-1].interior is None and stack[-1].element is None and stack[-1].allocation is None
                    and yes.constant is not None and no.constant is not None and load==(0x6a,)
                    and node_index+2<len(nodes)):
                base, offsets, consumed = stack[-1], (yes.constant,no.constant), 2
                if (base.members is None and self.reference_layout and base.source_type_index is not None
                        and base.generic_definition is None
                        and not self.is_sequence(base)):
                    base = replace(base, members=self.reference_layout(base.source_type_index), root=-4)
                load = nodes[node_index+2]
            elif (self.object_abi and yes.identity==no.identity=='static-fields' and yes.text==no.text
                    and yes.source_type_index is not None and yes.source_type_index==no.source_type_index
                    and yes.members==no.members):
                base, offsets = replace(yes,interior=None), (yes.interior or 0,no.interior or 0)
            if base is not None and len(load)==3 and load[0] in (0x28,0x29,0x2a,0x2b,0x2c,0x2d,0x2e,0x2f):
                locations = [offset+load[2] for offset in offsets]
                if all(at in (base.members or {}) for at in locations):
                    a, _, left = self.field(base,locations[0],load[0],load[1])
                    b, _, right = self.field(base,locations[1],load[0],load[1])
                    same_reference = (a['storage']=='reference' and a.get('type')
                                      and all(a.get(k)==b.get(k) for k in ('type','typeDefinitionIndex',
                                              'genericDefinitionIndex','genericArguments','delegateContract')))
                    if (a['identity']==b['identity'] and a['storage']==b['storage'] and a['type']==b['type']
                            and (same_reference or a['storage'] in self.integral_storage+('bool','long','ulong','float','double'))):
                        if consumed==2:
                            stack.pop()
                        temp = 'greaSelectedField'+str(self.ordinal)
                        out.append('var '+temp+' = ('+condition+') ? '+left+' : '+right+';')
                        stack.append(Value(temp,a['identity'],a['storage'],type=a['type'],
                                           source_type_index=a.get('typeDefinitionIndex'),
                                           generic_definition=a.get('genericDefinitionIndex'),
                                           generic_arguments=a.get('genericArguments'),
                                           delegate=a.get('delegateContract'),reference_key=self.ordinal if same_reference else None))
                        self.evidence.append(dict(instruction=self.ordinal,kind='selected-field-read',offsets=locations))
                        st.skip_rows=consumed
                        return OP_CONTINUE
            if self.object_abi and yes.storage=='pointer' and yes.interior is not None and no.constant is not None:
                from .wasm_state_branches import guarded_string_field
                if guarded_string_field(nodes,node_index) == (yes.interior,no.constant):
                    literal=next((f['usage'] for f in self.initialized if f['address']==no.constant
                                  and f['usage']['kind']=='string-literal'),None)
                    if literal is not None:
                        receiver=replace(yes,storage='reference',interior=None)
                        member,_,left=self.field(receiver,yes.interior,0x28,2,value_load=True)
                        if member['storage']=='reference' and member['type'] in ('string','System.String'):
                            import json
                            temp='greaSelectedField'+str(self.ordinal)
                            out.append('string '+temp+' = ('+condition+') ? '+left+' : '+json.dumps(literal['text'],ensure_ascii=True)+';')
                            stack.append(Value(temp,'string','reference',type='string',reference_key=self.ordinal))
                            self.evidence.append(dict(instruction=self.ordinal,kind='guarded-string-field',offset=yes.interior,literalAddress=no.constant))
                            st.skip_rows=1
                            return OP_CONTINUE
            if yes.storage in ('pointer','metadata','pending')or no.storage in ('pointer','metadata','pending'):
                if self.object_abi:
                    try:
                        selected = self.selected_managed_read(yes,no,condition,load,out)
                    except ValueError:
                        selected = None
                    if selected is not None:
                        stack.append(selected)
                        st.skip_rows=1
                        return OP_CONTINUE
                    if self.prove_location_choices:
                        selected_method = select_method_info(self, yes, no, condition, nodes, node_index, out)
                        if selected_method is not None:
                            stack.append(selected_method)
                            return OP_CONTINUE
                        selected, st.skip_rows = select_location(self, yes, no, condition, nodes, node_index, out)
                        stack.append(selected)
                        return OP_CONTINUE
                raise ValueError('Object IR symbolic select requires exact location proof')
            if yes.interior is not None or no.interior is not None:raise ValueError('Object IR field address used as a value requires by-ref lowering')
            if yes.identity==no.identity:identity,storage=yes.identity,yes.storage;yt,nt=yes.text,no.text
            elif yes.storage in ('int','uint','enum','i32','bool','char','sbyte','byte','short','ushort') and no.storage in ('int','uint','enum','i32','bool','char','sbyte','byte','short','ushort'):
                identity=storage='i32';yt,nt=self.integer(yes),self.integer(no)
            elif self.object_abi and yes.storage==no.storage and yes.storage in ('float','double'):identity=storage=yes.storage;yt,nt=yes.text,no.text
            elif self.object_abi and yes.storage in ('i64','long','ulong') and no.storage in ('i64','long','ulong'):identity=storage='i64';yt,nt=self.wide(yes),self.wide(no)
            elif self.object_abi and (
                    yes.storage == 'managed-i64' and no.storage in ('i64','long','ulong')
                    or no.storage == 'managed-i64' and yes.storage in ('i64','long','ulong')):
                record = yes if yes.storage == 'managed-i64' else no
                identity, storage = record.identity, record.storage
                desc = dict(identity=identity, storage=storage, type=record.type,
                            typeDefinitionIndex=record.source_type_index)
                yt, nt = self.cast(yes, desc), self.cast(no, desc)
            elif self.object_abi and {yes.storage,no.storage}=={'reference','i32'} and (no if no.storage=='i32'else yes).constant==0:
                ref=yes if yes.storage=='reference'else no
                if ref.interior is not None or ref.allocation is not None:raise ValueError('State IR select operands lack a common source type')
                identity,storage=ref.identity,'reference';yt=yes.text if yes is ref else'null';nt=no.text if no is ref else'null'
                if not ref.type:raise ValueError('State IR select operands lack a common source type')
                yt,nt=(yt,'('+ref.type+')null')if yes is ref else('('+ref.type+')null',nt)
            elif self.object_abi and yes.storage==no.storage=='reference' and yes.source_type_index is not None and no.source_type_index is not None and self.receiver_compatible and (self.receiver_compatible(yes.source_type_index,no.source_type_index)or self.receiver_compatible(no.source_type_index,yes.source_type_index)):
                # The common type is the base of the two (C# needs it explicitly on one arm).
                base=no if self.receiver_compatible(yes.source_type_index,no.source_type_index)else yes
                identity,storage=base.identity,'reference';yt='(('+base.type+')'+yes.text+')';nt='(('+base.type+')'+no.text+')'
            else:
                for reference,word in ((yes,no),(no,yes)):
                    if reference.storage=='reference' and word.nullable_word_web is not None:
                        raise _RetryLocalType(word.nullable_word_web,self.declaration_of(reference))
                raise ValueError('State IR select operands lack a common source type')
            typed=[v for v in (yes,no)if v.identity==identity and v.storage==storage]
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+condition+' ? '+yt+' : '+nt+';')
            offsets=()
            if self.object_abi and yes.storage==no.storage=='i32':
                left=(yes.constant,) if yes.constant is not None else yes.selected_offsets
                right=(no.constant,) if no.constant is not None else no.selected_offsets
                if left and right:
                    choices=tuple(sorted(set(left+right)))
                    if len(choices)<=8:
                        offsets=choices
            stack.append(Value(temp,identity,storage,type=typed[0].type if typed else None,source_type_index=typed[0].source_type_index if typed else None,generic_definition=typed[0].generic_definition if typed else None,generic_arguments=typed[0].generic_arguments if typed else None,selected_offsets=offsets))
        elif op == CHECK_PROJECTED_RECEIVER:
            receiver = stack[-1]
            target = self.projected_calls[args[0]]['target']
            if receiver.storage != 'reference' or receiver.type != target['receiverTypeName']:
                raise ValueError('Inlined field forwarder has a different receiver instantiation')
            out.append('if (object.ReferenceEquals('+receiver.text+', null)) throw new System.NullReferenceException();')
        else:
            return OP_UNHANDLED
