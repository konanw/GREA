"""Composable typed state expressions and structured branches, without a VM.

The IR retains source fields and instruction ordinals. Unknown calls, pointer
arithmetic, loops, unsupported struct ABI and exception handlers remain explicit gaps.
"""
import re

from grea.recovery.code.wasm.wasm_open_context import CONTEXT_VALUE
from grea.recovery.code.wasm.wasm_location_choices import RetryMergedLocation, UNPROVED_MERGE, UNPROVED_SELECT, verify_location_roots
from grea.recovery.code.wasm.wasm_projected_calls import fold_projected_calls
from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
from grea.recovery.code.wasm.wasm_state_ir_call_ops import CallOps
from grea.recovery.code.wasm.wasm_state_ir_calls import CallMethods
from grea.recovery.code.wasm.wasm_state_ir_control_ops import ControlOps
from grea.recovery.code.wasm.wasm_state_ir_fields import FieldMethods
from grea.recovery.code.wasm.wasm_state_ir_locals import LocalMethods
from grea.recovery.code.wasm.wasm_state_ir_memory_ops import MemoryOps
from grea.recovery.code.wasm.wasm_state_ir_stack_ops import StackOps
from grea.recovery.code.wasm.wasm_state_ir_values import CONTROL_FLOW_GAPS, ELEMENT_SIZES, FLATTEN_BRANCH_DEPTH, OP_CONTINUE, OP_UNHANDLED, Value, _Dependencies, _RetryLocalType, csharp_type, frame_aggregate_cell, local_webs


class _RetryFrameWords(Exception):
    pass


def lower(body, fields, parameters, result, **options):
    # A word observed through both integer and f32 opcodes needs integer
    # backing from its first access, including accesses before the merge.
    options['packed_frame_words'] = set()
    retries = {}
    if options.get('object_abi'):
        retries['Object IR symbolic local crosses an unproved merge'] = 'distribute_loads'
        retries['State IR reference ordering is invalid'] = 'omit_dead_receivers'
        retries['Object IR pending construction crosses a control-flow scope'] = 'join_protected_construction'
        retries['Object IR virtual call slot is not constant'] = 'expand_slot_choices'
        if any(p.get('storage') == 'struct' and not p.get('byRef') for p in parameters):
            retries['State IR foreign receiver mutation requires a separate contract'] = 'direct_value_parameters'
            retries['State IR numeric operand is not integer: struct'] = 'direct_value_parameters'
    # Refusals whose text ends with the offending value are matched by their fixed beginning.
    beginnings = {}
    if options.get('object_abi'):
        beginnings['Object IR call receiver identity differs: i32 constant'] = 'rebind_erased_receivers'
        beginnings['State IR field receiver lacks proved layout: i32'] = 'distribute_selected_loads'
    def matching(reason):
        return next((key for key in beginnings if reason.startswith(key)), None)
    location_recheck = False
    while True:
        try:
            lifted = _lower_body(body, fields, parameters, result, **options)
        except _RetryFrameWords as exc:
            options['packed_frame_words'].update(exc.args[0])
        except ValueError as exc:
            location_recheck |= str(exc) in (UNPROVED_MERGE, UNPROVED_SELECT,
                                            'Object IR local merge lacks managed type')
            option = retries.pop(str(exc),None) or beginnings.pop(matching(str(exc)),None)
            if not option:
                if location_recheck and options.get('object_abi') and not options.get('diagnostic'):
                    proved = _lower_location_proof(body, fields, parameters, result, options)
                    if proved is not None:
                        return proved
                raise
            options[option] = True
        else:
            reasons = {b['reason'] for b in lifted.get('blockers',())}
            applicable = reasons & retries.keys()
            started = {matching(reason) for reason in reasons} - {None}
            if not applicable and not started:
                return lifted
            for reason in applicable:
                options[retries.pop(reason)] = True
            for key in started:
                options[beginnings.pop(key)] = True


def _lower_location_proof(body, fields, parameters, result, options):
    """Recheck merged locations with definition webs; None when the proof does not hold.

    The recheck has the same integer frame-word retry as the main loop: a word seen
    through integer and f32 opcodes restarts lowering with integer backing.
    """
    words = set(options['packed_frame_words'])
    while True:
        proof_options = dict(options, distribute_loads=False, prove_location_choices=True, packed_frame_words=words)
        proof_options.pop('force_definition_webs', None)
        proof_options.pop('definition_web_types', None)
        for key in ('frame_hints', 'frame_write_hints'):
            if proof_options.get(key) is not None:
                proof_options[key] = proof_options[key].copy()
        try:
            return _lower_with_definition_webs(body, fields, parameters, result, proof_options)
        except _RetryFrameWords as retry:
            if set(retry.args[0]) <= words:
                return None
            words |= set(retry.args[0])
        except ValueError:
            return None


def _lower_body(body, fields, parameters, result, **options):
    """Lower with proven if/else shapes first; retry control-flow gaps as labelled blocks."""
    if options.pop('force_definition_webs',False):
        if not options.get('object_abi')or options.get('diagnostic'):raise ValueError('Definition-web recheck requires complete object lowering')
        lifted=_lower_with_definition_webs(body,fields,parameters,result,options,options.pop('definition_web_types',None))
        lifted['stateIR']['definitionWebRetry']=True
        return lifted
    if options.get('diagnostic'):
        try:first=_lower(body,fields,parameters,result,**options)
        except ValueError as error:first=dict(kind='diagnostic',blockers=[dict(reason=str(error),instruction=None)])
        if not options.get('object_abi') or not any(b['reason']in CONTROL_FLOW_GAPS for b in first['blockers']):return first
        known={}
        for _ in range(64):
            try:
                checked=_lower(body,fields,parameters,result,general=True,local_types_known=dict(known),**options)
                if not options.get('partial') and not checked['blockers']:checked['definitionWebTypes']=dict(known)
                return checked
            except ValueError as error:return dict(kind='diagnostic',blockers=[dict(reason=str(error),instruction=None)])
            except _RetryLocalType as retry:
                if known.get(retry.index)==retry.declaration:return dict(kind='diagnostic',blockers=[dict(reason='Object IR control-flow local type differs',instruction=None)])
                known[retry.index]=retry.declaration
        return first
    try:return _lower(body,fields,parameters,result,**options)
    except ValueError as error:
        if not options.get('object_abi') or str(error)not in CONTROL_FLOW_GAPS:raise
    return _lower_with_definition_webs(body,fields,parameters,result,options)


def _lower_with_definition_webs(body,fields,parameters,result,options,initial_types=None):
    known=dict(initial_types or {})
    locations = {}
    for _ in range(64):
        try:return _lower(body,fields,parameters,result,general=True,local_types_known=dict(known),
                          merged_location_webs=locations,**options)
        except RetryMergedLocation as retry:
            locations[retry.web] = retry.receiver
        except _RetryLocalType as retry:
            if known.get(retry.index)==retry.declaration:raise ValueError('Object IR control-flow local type differs')
            known[retry.index]=retry.declaration
    raise ValueError('Object IR control-flow local typing budget exceeded')


class _SeqState:
    """Loop state of one `_Lower.seq` call that its opcode handlers share (the former locals of seq)."""
    __slots__ = (
        'args', 'component_stores', 'dropped_result', 'fresh_sites', 'last_boolean_byte', 'left_by_jump',
        'live_after', 'node_index', 'nodes', 'op', 'out', 'returned', 'row', 'skip_at', 'skip_rows', 'split_clears',
        'stack', 'location_writes',
    )


class _Lower(StackOps, CallOps, MemoryOps, ControlOps, CallMethods, FieldMethods, LocalMethods):
    """State of one _lower() call. Its former local variables that nested functions used are
    attributes, and its former nested functions are methods (a mechanical conversion; behavior is
    unchanged). Each call builds a new instance, so caches and state never outlive the call."""

    def seq(self, nodes,stack,live_after=frozenset()):
        st=_SeqState();st.live_after=live_after
        out=[];st.returned=False;st.left_by_jump=False
        st.skip_rows=0;skip_at={};fresh_sites={}
        st.last_boolean_byte=None
        st.dropped_result=None
        st.location_writes={}
        component_stores={}
        split_clears={}
        for node_index,row in enumerate(nodes):
            if node_index in skip_at:st.skip_rows+=skip_at.pop(node_index)
            if st.skip_rows:
                st.skip_rows-=1;continue
            if self.field_results and (id(nodes),node_index) in self.field_results:
                # The getter ran at the source call. Its result occupies this later field-read position.
                stack.append(self.field_results.pop((id(nodes),node_index)));st.skip_rows=1;continue
            op,*args=row;self.ordinal+=1
            if st.location_writes and (op in (0x02, 0x03, 0x04, 0x0c, 0x0d, 0x0e, 0x0f) or op >= 0x100):
                st.location_writes.clear()
            self.active_frame_reads=self.proved_frame_reads.get(id(row),())
            if self.pending_out_forwards or self.pending_frame_out:self.complete_out_forwards()
            if op in (0x10,0x11) and self.object_abi and self.runtime_check and len(stack)>=op-0x0f and all(v.storage=='i32' and v.constant is not None for v in stack[0x0f-op:]):
                # A metadata usage made ready where it is used instead of at the method's start: the helper returns
                # what the address then holds, so the call (direct, or through the helper's table slot) is a read of that usage.
                lazy=self.runtime_check(('direct',args[0],0)if op==0x10 else('indirect',stack[-1].constant,args[0]))
                if lazy and lazy['kind']=='metadata-value':
                    if op==0x11:stack.pop()
                    self.evidence.append(dict(instruction=self.ordinal,kind='metadata-value',address=stack[-1].constant,source=lazy['sourceHelper']));op,args=0x28,[2,0]
            if self.out_flow:self.out_flow.site=row
            if self.frame_entries is not None:
                self.frame_written.difference_update(self.frame_records.slots)
                self.frame_written.update(self.frame_entries.get(id(row), ()))
            if st.returned:
                if self.general:break
                if self.diagnostic:
                    self.blockers.append(dict(reason='State IR unreachable tail requires separate control-flow proof',instruction=self.ordinal));break
                raise ValueError('State IR unreachable tail requires separate control-flow proof')
            snapshot=list(stack)
            try:
                if op in (0x21,0x22) and stack and stack[-1].value_parameter is not None:
                    # A C# value local would copy the struct and break native aliasing.
                    raise ValueError('Object IR by-value parameter address aliases another local')
                if id(row) in self.checked_load_receivers and (not stack or stack[-1].storage != 'reference'
                        and stack[-1].identity not in ('owner','static-fields') or stack[-1].interior is not None):
                    raise ValueError('Common address load requires a proved managed object')
                if self.enum_string_sites and op==self.ENUM_PAYLOAD:
                    out.append('var greaEnumPayload'+str(args[0])+' = '+self.integer(stack.pop())+';')
                    continue
                if self.enum_string_sites and op==self.ENUM_STRING:
                    site = self.enum_string_sites[args[0]]
                    value = 'greaEnumPayload'+str(args[0]) if 'protectedRegion' in site else self.integer(stack.pop())
                    temp='greaEnumString'+str(self.ordinal)
                    out.append('string '+temp+' = unchecked(('+site['type']+')('+value+')).ToString();')
                    stack.append(Value(temp,'string','reference',type='string'))
                    self.dependencies.add(site['metadataMethodIndex'])
                    self.evidence.append(dict(instruction=self.ordinal,kind='stack-boxed-enum-string',**site))
                    continue
                if self.cleanup and op == self.ITERATOR_CLEANUP:
                    out.append('this.@' + self.cleanup['nativeName'] + '();')
                    self.dependencies.add(self.cleanup['metadataMethodIndex'])
                    self.evidence.append(dict(instruction=self.ordinal, kind='iterator-finally-call', **self.cleanup))
                    continue
                if self.open_context and op == CONTEXT_VALUE:
                    stack.append(self.open_context.values[args[0]])
                    continue
                if op == self.NULLABLE_BOOLEAN_STORE:
                    value, receiver = stack.pop(), stack.pop()
                    address, offset, field_offset = args
                    if (receiver.storage != 'reference' or receiver.source_type_index is None or not self.writable(receiver)
                            or receiver.interior is not None or value.storage != 'bool' and value.constant not in (0,1)):
                        raise ValueError('Object IR nullable store needs a writable receiver and a Boolean value')
                    proof = self.nullable_boolean(receiver.source_type_index, field_offset, address)
                    if not proof:
                        raise ValueError('Object IR nullable field or constructor layout is unproved')
                    expression = self.cast(value, dict(type='bool', identity='bool', storage='bool'))
                    out.append(receiver.text+'.@'+proof['target']+' = (bool?)('+expression+');')
                    self.dependencies.add(proof['constructor'])
                    self.evidence.append(dict(instruction=self.ordinal, kind='inlined-nullable-boolean-store',
                                         frameOffset=offset, fieldOffset=field_offset, source=proof))
                    continue
                if op == self.WIDE_NULLABLE_FIELD_STORE:
                    value, receiver = stack.pop(), stack.pop()
                    address, offset, field_offset, store = args
                    proof = (self.wide_nullable(receiver.source_type_index, field_offset, address, store)
                             if receiver.storage == 'reference' and receiver.source_type_index is not None
                             and self.writable(receiver) and receiver.interior is None else None)
                    if not proof:
                        raise ValueError('Object IR wide nullable field or constructor layout is unproved')
                    item = proof['value']
                    expression = self.cast(value, dict(type=item, identity=item, storage=item))
                    out.append(receiver.text+'.@'+proof['target']+' = ('+item+'?)('+expression+');')
                    self.dependencies.add(proof['constructor'])
                    self.evidence.append(dict(instruction=self.ordinal, kind='inlined-wide-nullable-field-store',
                                         frameOffset=offset, fieldOffset=field_offset, source=proof))
                    continue
                st.args,st.component_stores,st.fresh_sites,st.node_index,st.nodes,st.op,st.out,st.row,st.skip_at,st.split_clears,st.stack=args,component_stores,fresh_sites,node_index,nodes,op,out,row,skip_at,split_clears,stack
                flow=self.stack_op(st)
                if flow is OP_UNHANDLED:flow=self.call_op(st)
                if flow is OP_UNHANDLED:flow=self.memory_op(st)
                if flow is OP_UNHANDLED:flow=self.control_op(st)
                if flow is OP_CONTINUE:continue
                if (op in (0x20,0x22) or op==0x28 and args[0]==2) and self.object_abi and self.inline_bodies and stack and stack[-1].storage=='reference' and stack[-1].source_type_index is not None:
                    # At a read of the receiver local, or at the tee that first stores it (the callee's
                    # initial `this` read is then the tee itself). A receiver loaded from a field and used
                    # once stands for a callee that reads `this` once.
                    hit=(self.inline_at(stack[-1],None,node_index,nodes,loaded=True) if op==0x28 else
                         self.inline_at(stack[-1],row[1],node_index,nodes,op==0x22,stack[-2] if len(stack)>1 else None))
                    if hit:
                        target,width=hit;receiver=stack.pop();skip_at[node_index+1]=width-1
                        if target.get('consumedArgument'):
                            stack.pop()
                        args=[self.cast(v,q)for v,q in zip(target.get('arguments',[]),target.get('parameters',[]))]
                        if target.get('eventAccessor'):text=self.event_statement(target,receiver.text,args)
                        elif target.get('propertyKind')=='get':text=receiver.text+'.@'+target['propertyName']
                        elif target.get('propertyKind')=='set':text=receiver.text+'.@'+target['propertyName']+' = '+args[0]
                        else:
                            if target.get('selectedFieldStores'):
                                args=['('+param['type']+')('+value+')' for param,value in zip(target['parameters'],args)]
                            text=receiver.text+'.@'+target['name']+'('+', '.join(args)+')'
                        self.dependencies.add(target['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='inlined-method-body',metadataMethodIndex=target['metadataMethodIndex'],instructions=width,source=target['evidence']))
                        ret=target['result']
                        if ret['identity']=='void':out.append(text+';')
                        else:
                            if target.get('negatedPredicate'):
                                text='!('+text+')'
                                self.evidence[-1]['complementedComparison']=target['inverseComparison']
                            temp='greaStateValue'+str(self.ordinal)+'r';out.append('var '+temp+' = '+text+';')
                            call_result=self.inlined_result(target,temp)
                            if target.get('resultLocal')is None:stack.append(call_result)
                            else:self.bind_local_result(target['resultLocal'],nodes[node_index:node_index+width],call_result,out)
            except ValueError as error:
                if not self.diagnostic:raise
                self.pending_frame_out.clear()
                # Diagnostics: record the root cause, apply the instruction's WASM stack effect
                # with opaque results, and continue. A failed constructor taints only
                # that allocation; later uses of it are cascades, even via local.get.
                effect=self.wasm_effect(op,args)
                pops=effect[0]if effect else 0
                operands=snapshot[len(snapshot)-pops:]if pops else[]
                causal=list(operands)
                if op==0x20 and self.general and id(row)in self.use_web:
                    w=self.use_web[id(row)]
                    causal.extend(v for v in [self.web_alias.get(w),*(self.definition_values.get((w,o))for o in self.webs[w]['reads'][id(row)])]if v is not None)
                root=not any(v.identity=='opaque'or v.storage=='pending'and v.text in self.failed_allocations for v in causal)
                self.failed_allocations.update(v.text for v in causal if v.storage=='pending')
                if root:self.blockers.append(dict(reason=str(error), instruction=self.ordinal, opcode=hex(op),
                                             operands=[self.describe(v) for v in operands],
                                             operandTypes=[v.type for v in operands]))
                gap=len(self.gaps);self.gaps.append(dict(gap=gap,instruction=self.ordinal,root=root,reason=str(error)))
                if self.partial:
                    # Explicit, typed gap: execution of an unrecovered instruction always throws.
                    import json as gap_json
                    note=gap_json.dumps(('root: 'if root else'cascade: ')+str(error),ensure_ascii=True)
                    out.append(('throw new Grea.Recovery.GreaGapException('if op in (0x0c,0x0e,0x0f,0x00)else'Grea.Recovery.GreaGap.Unrecovered(')+str(gap)+', '+note+');')
                    self.support.add('grea-gap')
                stack[:]=snapshot[:len(snapshot)-pops]if pops<=len(snapshot)else[]
                if effect is None:st.returned=st.returned or op in (0x0c,0x0e,0x0f,0x00);continue
                stack.extend(Value('Grea.Recovery.GreaGap.'+{0x7f:'I32',0x7e:'I64',0x7d:'F32',0x7c:'F64'}.get(t,'I32')+'('+str(gap)+')'if self.partial else'greaGap','opaque',{0x7f:'i32',0x7e:'i64',0x7d:'float',0x7c:'double'}.get(t,'i32'))for t in effect[1])
                if op in (0x0c,0x0e,0x0f,0x00):st.returned=True
        if split_clears:
            raise ValueError('Split field clear did not reach all proved stores')
        # A call that ends a branch assigns within that branch only.
        if self.pending_out_forwards or self.pending_frame_out:self.complete_out_forwards()
        return out,st.returned

    def finish_gap(self, reason):
        # Partial bodies end in an explicit throwing gap instead of an invented result.
        gap=len(self.gaps);self.gaps.append(dict(gap=gap,instruction=None,root=not self.gaps,reason=reason))
        if not self.gaps[:-1]:self.blockers.append(dict(reason=reason,instruction=None))
        import json as gap_json
        self.lines.append('throw new Grea.Recovery.GreaGapException('+str(gap)+', '+gap_json.dumps(reason,ensure_ascii=True)+');');self.support.add('grea-gap')

    def decode_regions(self, body, shared_result_buffer, join_protected_construction, expand_slot_choices, rebind_erased_receivers, distribute_selected_loads):
        """Parameter locations, decoded instructions, slot choices, selected loads, erased receivers, the
        unrecovered tail, and exception, finally and enumerator regions."""
        from grea.recovery.code.wasm.wasm_parameter_locations import bind, OutFlow
        self.parameter_locations=bind(self.parameters,self.object_abi)
        spans = [] if self.unrecovered_tail else None
        self.code,self.local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=self.object_abi,spans=spans,
                                     wide_switch=self.object_abi)
        self.slot_choices=[]
        if expand_slot_choices and self.object_abi and self.invoker and not self.unrecovered_tail:
            from .wasm_slot_choices import expand as expand_choices
            self.code,self.slot_choices=expand_choices(self.code,self.invoker,local_webs)
        if distribute_selected_loads and self.object_abi and not self.unrecovered_tail:
            from .wasm_selected_loads import distribute as distribute_selected
            self.code,selected_loads=distribute_selected(self.code)
            if selected_loads:
                self.slot_choices=self.slot_choices+[dict(kind='selected-address-loads',loads=selected_loads)]
        if rebind_erased_receivers and self.object_abi and self.calls and self.unused_word_argument and not self.unrecovered_tail:
            from .wasm_erased_receivers import rebind as rebind_receivers
            lookup_target=self.calls if callable(self.calls) else self.calls.get
            self.code,added_locals,rebound=rebind_receivers(self.code,len(self.parameters)+(0 if self.static else 1)+1+int(bool(self.result.get('components')))+len(self.local_types),
                                                        lookup_target,self.unused_word_argument)
            self.local_types=tuple(self.local_types)+(0x7f,)*added_locals
            self.slot_choices=self.slot_choices+rebound
        if self.unrecovered_tail:
            at,_ = self.unrecovered_tail
            if (at,at+1) not in spans or self.code[spans.index((at,at+1))]!=(0x00,):
                raise ValueError('Generic loop gap has no unique source boundary')
            self.code[spans.index((at,at+1))] = (0x00,'unrecovered-tail')
        self.exception_regions=[];self.finally_regions=[];self.cleanup_elisions=[];self.finally_blocks={};self.enumerator_loops=[];self.enumerator_locals={};self.shared_enumerator_locals={};self.dictionary_elements=set()
        self.constructed_types={}   # instruction of a `new T(..)` -> T's type definition, for non-generic classes
        if self.object_abi and self.exceptions:
            from .wasm_exception_regions import rewrite as rewrite_exceptions
            from .wasm_finally_regions import rewrite as rewrite_finally
            def recover_regions(code,local_types,*,extend_finally=False):
                options = dict(elisions=self.cleanup_elisions) if extend_finally else {}
                code,local_types=rewrite_finally(code,local_types,len(self.parameters)+(0 if self.static else 1)+1+int(bool(self.result.get('components'))),self.exceptions,self.finally_regions,local_webs,extend=extend_finally,**options)
                if self.enumerator_loop and self.resolve_usage is not None:
                    from .wasm_enumerator_loops import rewrite as rewrite_enumerators
                    code,local_types=rewrite_enumerators(code,local_types,len(self.parameters)+(0 if self.static else 1)+1+int(bool(self.result.get('components'))),dict(self.exceptions,sharedResultBuffer=True) if shared_result_buffer else self.exceptions,self.finally_regions,self.enumerator_loops,local_webs,catches=self.exception_regions)
                return rewrite_exceptions(code,self.exceptions,self.exception_regions),local_types
            source_code,source_local_types=self.code,self.local_types
            try:self.code,self.local_types=recover_regions(self.code,self.local_types)
            except ValueError as refused:
                if str(refused)!='Exception handling shape is not recovered':raise
                # Typed catch clauses in any layout are looked for only now: what the passes above recover stays as it was.
                from .wasm_catch_regions import rewrite as rewrite_catches
                self.first_local = len(self.parameters)+(0 if self.static else 1)+1+int(bool(self.result.get('components')))
                for catch_binding in (self.exceptions, dict(self.exceptions, localCallSlots=True),
                                      dict(self.exceptions, localCallSlots=True, enclosingCleanup=True),
                                      dict(self.exceptions, localCallSlots=True, enclosingCleanup=True, sharedCleanup=True)):
                    self.exception_regions.clear();self.finally_regions.clear();self.enumerator_loops.clear()
                    caught_code,caught_local_types=rewrite_catches(source_code,source_local_types,self.first_local,
                                                                  catch_binding,self.exception_regions,local_webs)
                    if caught_code is source_code:
                        continue
                    try:
                        self.code,self.local_types=recover_regions(caught_code,caught_local_types)
                        if catch_binding.get('enclosingCleanup'):
                            from .wasm_enclosing_cleanup import covers_inner_catches
                            if not covers_inner_catches(self.code,self.exception_regions,self.finally_regions):
                                raise ValueError('Exception handling shape is not recovered')
                    except ValueError as gap:
                        if str(gap) != 'Exception handling shape is not recovered':raise
                    else:
                        break
                else:
                    self.exception_regions.clear();self.finally_regions.clear();self.enumerator_loops.clear()
                    self.code,self.local_types=recover_regions(source_code,source_local_types,extend_finally=True)
            if join_protected_construction and self.exception_regions:
                from .wasm_catch_regions import join_construction_regions
                self.code = join_construction_regions(self.code,self.exception_regions,local_webs,self.exceptions.get('readable_word'))

    def prepare_frame(self, target_unavailable, iterator_cleanup, core_enum_parent):
        """Locals, the metadata guard, the scratch frame, enum strings, iterator cleanup, out parameters and the
        open context."""
        from grea.recovery.code.wasm.wasm_parameter_locations import OutFlow
        self.cleanup_owners={r['cleanupOwner']['group']:r['cleanupOwner'] for r in self.exception_regions if 'cleanupOwner' in r}
        # The trailing IL2CPP MethodInfo parameter is not a user local.
        self.hidden=bool(self.object_abi and self.result.get('components'));self.this_index=int(self.hidden)
        self.first_local=len(self.parameters)+(0 if self.static else 1)+1+int(self.hidden)
        self.written_return=set();self.aliases={};self.static_fields=self.static_fields or {};self.frame=None;self.frame_written=set();self.frame_used=set();self.dispatch_spills={};self.frame_slots={};self.frame_read=set();self.pending_frame_store=None
        self.integer_frame_words = set()
        self.floating_frame_words = set()
        self.zeroed_frame_words = set()
        self.branch_writes = {}
        self.local_slots={self.first_local+i:Value('greaLocal'+str(self.first_local+i), 'float' if t==0x7d else 'i64' if t==0x7e else 'double' if t==0x7c else 'i32', 'float' if t==0x7d else 'i64' if t==0x7e else 'double' if t==0x7c else 'i32') for i,t in enumerate(self.local_types)}
        self.calls=self.calls or {};self.dependencies=_Dependencies(target_unavailable);self.support=set();self.pending_allocations={};self.allocation_scopes={};self.failed_allocations=set();self.trivial_built={};self.base_called=[];self.field_initializers=[];self.moved_temps=set();self.blockers=[];self.gaps=[]
        self.initialized=[]
        if self.object_abi:
            from grea.recovery.code.wasm.wasm_state_frames import strip_dispatch_register
            self.code=strip_dispatch_register(self.code)
        self.code=self.strip_guard(self.code)
        self.isolated_frames = []
        if self.object_abi:
            from grea.recovery.code.wasm.wasm_state_frames import extract, isolated_byte_frames, normalize_reused_frame
            self.frame_source = self.code
            try:
                self.code,self.frame=extract(self.code)
            except ValueError as error:
                if self.exception_regions or self.finally_regions:
                    raise
                if str(error).startswith(('Object IR scratch frame prologue is unproved',
                                          'Object IR scratch frame escapes balanced lifetime')):
                    shortened, self.isolated_frames = isolated_byte_frames(self.code, local_webs, self.stack_globals)
                    if self.isolated_frames:
                        self.frame_source = shortened
                        self.code = shortened
                if self.isolated_frames:
                    self.code,self.frame=extract(self.code)
                elif str(error) in ('Object IR scratch frame escapes balanced lifetime: global access',
                                    'Object IR scratch frame size is unproved'):
                    from .wasm_nested_frames import normalize_nested_frames

                    fresh = self.first_local + len(self.local_types)
                    normalized, self.isolated_frames = normalize_nested_frames(
                        self.code, fresh, self.stack_globals, local_webs, self.check_nested_accesses)
                    if not self.isolated_frames and str(error) == 'Object IR scratch frame size is unproved':
                        normalized, self.isolated_frames = normalize_reused_frame(
                            self.code, fresh, self.stack_globals, local_webs, self.frame_copy_result)
                    if not self.isolated_frames:
                        raise
                    self.frame_source = normalized
                    self.code, self.frame = extract(normalized, frame_limit=4096)
                    if self.frame['local'] == fresh:
                        self.local_types = tuple(self.local_types) + (0x7f,)
                        self.local_slots[fresh] = Value('greaLocal'+str(fresh), 'i32', 'i32')
                elif str(error).startswith(('Object IR scratch frame escapes balanced lifetime: frame local rewritten',
                                            'Object IR scratch frame restoration is unproved: no restore')):
                    fresh = self.first_local + len(self.local_types)
                    normalized, self.isolated_frames = normalize_reused_frame(
                        self.code, fresh, self.stack_globals, local_webs, self.frame_copy_result)
                    if not self.isolated_frames:
                        raise
                    self.frame_source = normalized
                    self.code, self.frame = extract(normalized, frame_limit=4096)
                    if self.frame['local'] == fresh:
                        self.local_types = tuple(self.local_types) + (0x7f,)
                        self.local_slots[fresh] = Value('greaLocal'+str(fresh), 'i32', 'i32')
                else:
                    raise
            self.code=self.strip_guard(self.code)
            if self.frame and not self.initialized:
                # Parameter spills into private scratch may precede the dominating metadata guard.
                prefix=0
                while (prefix+3 < len(self.code) and self.code[prefix]==(0x20,self.frame['local'])
                       and self.code[prefix+1][0]==0x20 and self.code[prefix+2][0]==0x36):
                    prefix+=3
                if prefix:
                    self.code=self.code[:prefix]+self.strip_guard(self.code[prefix:])
            if self.initialized:
                from .wasm_metadata_guards import merge_literal_loads, redundant_protected_guards
                self.code=redundant_protected_guards(self.code,self.initializer,self.initialized,self.initializer_alias,self.exception_regions)
                self.code=merge_literal_loads(self.code, self.initialized)
            if self.frame:
                if not 0<=self.frame["local"]<self.first_local+len(self.local_types):raise ValueError("Object IR frame local outside source ABI")
                self.aliases[self.frame["local"]]=Value("greaFrame","frame","pointer",root=-3,writable_receiver=True,constant=0)
        if self.exceptions and self.exception_regions and self.allocators and self.resolve_usage and self.store_constructors:
            from .wasm_store_constructors import protected_inlined_stores

            def object_allocator(key):
                if key not in self.allocators and key[0]=='indirect' and self.runtime_helper_alias:
                    alias = self.runtime_helper_alias(key)
                    if alias:
                        key = alias[0]
                return key in self.allocators and self.allocators[key].get('kind','object')=='object'

            self.code = protected_inlined_stores(self.code,self.exceptions,self.exception_regions,object_allocator,
                                            self.resolve_usage,self.store_constructors,local_webs)
        self.enum_string_sites = []
        if self.frame and core_enum_parent and self.value_descriptor and self.calls and self.resolve_usage:
            from .wasm_stack_boxes import ENUM_PAYLOAD, ENUM_STRING, enum_strings
            self.ENUM_PAYLOAD = ENUM_PAYLOAD
            self.ENUM_STRING = ENUM_STRING
            lookup = self.calls if callable(self.calls) else self.calls.get

            def enum_metadata_value(index):
                binding = self.runtime_check(('direct',index,0)) if self.runtime_check else None
                return binding['sourceHelper'] if binding and binding['kind']=='metadata-value' else None

            self.code, self.enum_string_sites = enum_strings(self.code, self.frame, {r['address'] for r in self.initialized},
                                                   self.resolve_usage, self.value_descriptor, lookup, core_enum_parent,
                                                   local_webs=local_webs, metadata_value=enum_metadata_value,
                                                   signature=self.function_signature or (self.exceptions or {}).get('signature'))
        self.cleanup = None
        if self.frame and iterator_cleanup:
            from .wasm_iterator_cleanup import ITERATOR_CLEANUP, rewrite as rewrite_cleanup
            self.ITERATOR_CLEANUP = ITERATOR_CLEANUP
            self.code, self.cleanup = rewrite_cleanup(self.code, self.frame, iterator_cleanup)
        self.out_flow = None
        if any(p.descriptor['byRef']=='out' for p in self.parameter_locations.values()) and any(r[0] in (2,3,12,13,14) for r in self.code):
            if not self.general:
                raise ValueError('Object IR out parameter jump assignment requires path proof')
            self.out_flow = OutFlow(self.parameter_locations)
            # Reads and returns in this mode are validated over the original labels after lowering.
            for p in self.parameter_locations.values():
                self.frame_written.update(p.write_keys())

    def check_nested_accesses(self, code, frame, bounds):
        from .wasm_frame_lifetimes import private_call_effect
        from .wasm_frame_records import native_transfers
        from .wasm_nested_frames import prove_nested_accesses

        signatures = self.function_signature or (self.exceptions or {}).get('signature')
        lookup = self.calls if callable(self.calls) else self.calls.get
        transfers = native_transfers(code, frame, self.frame_transfer, resolve_slot=self.frame_transfer_slot,
                                     resolve_zero=self.frame_zero)

        def contract(key, args):
            return private_call_effect(key, args, lookup, self.generic_calls, self.resolve_usage, None,
                                       payload_size=self.frame_payload_size or (lambda _: None))

        prove_nested_accesses(code, frame, bounds, transfers, signatures, (self.call_signatures or {}).get,
                              contract, local_webs)

    def fold_frame_zero_fills(self, payload_size, *, trim_live_clears):
        if (not self.frame or self.frame['globalIndex'] not in self.stack_globals
                or not self.frame_zero or self.exception_regions or self.finally_regions):
            return
        from .wasm_frame_addresses import rematerialize, split_word_snapshots
        from .wasm_frame_lifetimes import fold_private_zero_fills, private_call_effect
        from .wasm_frame_records import native_transfers
        from .wasm_state_frames import has_final_restoration

        if not has_final_restoration(self.frame_source, self.frame, scalar_result=True, pure_suffix=True):
            return
        self.raw_zero_words = True
        code, aliases = rematerialize(self.code, self.frame, local_webs, copy_result=self.frame_copy_result)
        transfers = native_transfers(code, self.frame, self.frame_transfer, resolve_slot=self.frame_transfer_slot,
                                     resolve_zero=self.frame_zero)
        lookup = self.calls if callable(self.calls) else self.calls.get

        def contract(key, args):
            return private_call_effect(key, args, lookup, self.generic_calls, self.resolve_usage, None,
                                       payload_size=payload_size)

        folded, self.folded_zero_fills = fold_private_zero_fills(
            code, self.frame, transfers, self.function_signature, (self.call_signatures or {}).get,
            contract, local_webs, trim_live_clears=trim_live_clears)
        if self.folded_zero_fills or aliases:
            self.code = folded
            self.folded_zero_fills.extend(aliases)
        first = self.first_local + len(self.local_types)
        self.code, snapshots = split_word_snapshots(self.code, self.frame, first, local_webs)
        if snapshots:
            added = 2 * len(snapshots)
            self.local_types = tuple(self.local_types) + (0x7f,) * added
            self.local_slots.update((i, Value('greaLocal'+str(i), 'i32', 'i32')) for i in range(first, first+added))
            self.folded_zero_fills.extend(snapshots)

    def plan_frame(self, result, frame_plan, frame_write_hints, frame_write_plan, frame_lifetimes, verify_frame_reads, inline_interface):
        """Inlined effect markers, interface calls, frame lifetimes, read proofs, frame plans and enumerator
        records."""
        if self.open_context:
            if self.frame and self.exceptions and getattr(self.open_context, 'enumerator', None):
                from .wasm_context_enumerators import rewrite as context_enumeration
                self.code, record = context_enumeration(self.code, self.frame, self.first_local-1, self.exceptions, self.finally_regions,
                                                  len(self.enumerator_loops), self.open_context.enumerator, local_webs)
                if record:
                    self.enumerator_loops.append(record)
            self.code = self.open_context.rewrite(self.code, self.frame, self.first_local-1)
        from .wasm_inlined_effects import (NULLABLE_BOOLEAN_STORE, WIDE_NULLABLE_FIELD_STORE,
                                           private_nullable_store, private_wide_nullable_store)
        self.NULLABLE_BOOLEAN_STORE = NULLABLE_BOOLEAN_STORE
        self.WIDE_NULLABLE_FIELD_STORE = WIDE_NULLABLE_FIELD_STORE
        if self.frame and self.nullable_boolean:
            self.code = private_nullable_store(self.code, self.frame, {row['address'] for row in self.initialized})
        if self.frame and self.wide_nullable:
            self.code = private_wide_nullable_store(self.code, self.frame, {row['address'] for row in self.initialized})
        if self.frame and self.fields and any(f.get('enumeratorLayout') for f in self.fields.values()):
            from .wasm_enumerator_fields import hoisted_copies

            self.code = hoisted_copies(self.code, self.frame, self.fields)
        from .wasm_virtual_dispatch import INLINED_INTERFACE, inlined_interface_calls
        self.INLINED_INTERFACE = INLINED_INTERFACE
        self.interface_calls = []
        if inline_interface and self.initialized:
            self.code, self.interface_calls = inlined_interface_calls(self.code, {row['address'] for row in self.initialized}, inline_interface)
        self.write_sites = None
        self.frame_records = None
        self.relocated_result = None
        self.source_frame = self.frame
        self.lifetime_proof = []
        self.dead_frame_arguments = []
        self.frame_read_proof = None
        self.proved_frame_reads = {}
        if self.frame and (frame_lifetimes or verify_frame_reads):
            from .wasm_frame_lifetimes import private_call_effect, prove_frame_reads, split_result_lifetimes
            from .wasm_frame_records import native_transfers

            lookup = self.calls if callable(self.calls) else self.calls.get
            signatures = self.function_signature or (self.exceptions or {}).get('signature')
            if verify_frame_reads and self.unused_word_argument and not self.diagnostic:
                from .wasm_dead_frame_arguments import replace_dead_argument_copy
                from .wasm_state_frames import has_final_restoration

                if (self.frame['globalIndex'] in self.stack_globals
                        and has_final_restoration(self.frame_source, self.frame, pure_suffix=True)):
                    self.code, self.dead_frame_arguments = replace_dead_argument_copy(
                        self.code, self.frame, lookup, self.unused_word_argument)
            raw = [tuple(list(row)) for row in self.code]
            transfers = native_transfers(raw, self.frame, self.frame_transfer, resolve_slot=self.frame_transfer_slot)
            types = (self.call_signatures or {}).get

            def contract(key,args):
                return private_call_effect(key,args,lookup,self.generic_calls,self.resolve_usage,self.frame_zero)

            if verify_frame_reads:
                self.frame_read_proof = prove_frame_reads(raw,self.frame,transfers,signatures,types,contract,local_webs)
                sites = {}
                for index, row in enumerate(self.code):
                    key = id(row)
                    sites[key] = None if key in sites else index
                for item in self.frame_read_proof['reads']:
                    index = item['sourceInstruction']
                    key = id(self.code[index])
                    if index == sites[key]:
                        self.proved_frame_reads[key] = frozenset(
                            byte for span in item['ranges'] for byte in range(span['offset'],span['offset']+span['bytes']))
        if self.frame and frame_lifetimes:
            split = split_result_lifetimes(raw,self.frame,transfers,signatures,types,contract,local_webs,cleanups=self.finally_regions)
            if not split:
                raise ValueError('Object IR reused result lifetimes have unproved reaching uses')
            self.code, size, producers, self.lifetime_proof = split
            self.frame = dict(self.frame,size=size)
            frame_plan, frame_write_plan = [], {}
            for site, plan in producers.items():
                desc, start, width = plan['result'], plan['offset'], plan['bytes']
                cell = frame_aggregate_cell(desc,width)
                frame_plan.append((start,dict(size=width,alignment=4,fields={0:cell})))
                frame_write_plan[site,None] = (self.code[site],start,cell['identity'],cell['storage'],width)
        if self.frame and (frame_plan or frame_plan is not None and self.raw_zero_words):
            from .wasm_frame_records import COPY, ZERO, FrameRecords, field_size, native_transfers
            from .wasm_state_frames import has_final_restoration
            from .wasm_frame_views import aggregate_reference_member
            self.COPY = COPY
            self.ZERO = ZERO
            self.field_size = field_size
            zero_resolver = (
                self.frame_zero if self.frame_zero and self.frame['globalIndex'] in self.stack_globals
                and has_final_restoration(self.frame_source, self.source_frame, scalar_result=True,
                                          pure_suffix=self.raw_zero_words) else None
            )
            returned_addresses = {}
            reference_member = (lambda cell, offset: aggregate_reference_member(self, cell, offset)
                                ) if self.raw_zero_words else None
            transfers = native_transfers(self.code, self.frame, self.frame_transfer, resolve_slot=self.frame_transfer_slot,
                                         resolve_zero=zero_resolver, returned_addresses=returned_addresses)
            try:
                self.frame_records = FrameRecords(self.code, self.frame, frame_plan, transfers, returned_addresses,
                                                  raw_zero_words=self.raw_zero_words,
                                                  private_frame_views=self.private_frame_views,
                                                  reference_member=reference_member)
            except ValueError as error:
                if str(error) not in ('Object IR frame copy splits a managed field',
                                      'Object IR conflicting frame value layouts'):
                    raise
                from .wasm_frame_lifetimes import immediate_result_copy

                def value_bytes(desc):
                    if 'frameValueBytes' in desc:
                        return desc['frameValueBytes']
                    if desc.get('byRef'):
                        return desc.get('payloadBytes') or ELEMENT_SIZES.get(desc['storage'])
                    if desc.get('components'):
                        return max(at+ELEMENT_SIZES[field['storage']] for at,field in desc['components'].items())

                def frame_call_layout(key):
                    target = self.calls(key) if callable(self.calls) else self.calls.get(key)
                    if not target or target.get('callAdapter') or target.get('foldedCandidates'):
                        return ()
                    result = target['result']
                    has_buffer = result.get('frameValueBytes') or result.get('components')
                    receiver = target.get('valueReceiver',{})
                    windows = [value_bytes(result)] if has_buffer else []
                    if not target['static']:
                        windows.append(0 if target.get('receiverUnused') else receiver.get('payloadBytes'))
                    windows.extend(value_bytes(p) for p in target['parameters'])
                    if target.get('methodInfoParameter',True):
                        windows.append(0 if target.get('methodInfoUnused') else None)
                    return windows

                signatures = self.function_signature or (self.exceptions or {}).get('signature')
                types = self.call_signatures or {}
                dropped_transfers = {i: part for i, part in transfers.items() if i not in returned_addresses}
                self.relocated_result = immediate_result_copy(self.code,self.frame,frame_plan,frame_write_hints,dropped_transfers,
                                                        signatures,types.get,frame_call_layout)
                if self.relocated_result is None:
                    raise
                site, copy = self.relocated_result['producer'], self.relocated_result['transfer']
                source, dest = self.relocated_result['sourceOffset'], self.relocated_result['offset']
                frame_write_hints = dict(frame_write_hints)
                instruction,_,identity,storage,width = frame_write_hints[site,None]
                relocated_write = (instruction,dest,identity,storage,width)
                frame_write_hints[site,None] = relocated_write
                frame_write_plan = dict(frame_write_plan or {})
                frame_write_plan[site,None] = relocated_write
                frame_plan = [(dest if at==source else at,layout) for at,layout in frame_plan]
                length,*_ = transfers.pop(copy)
                self.frame_records = FrameRecords(self.code, self.frame, frame_plan, transfers, returned_addresses,
                                                  raw_zero_words=self.raw_zero_words,
                                                  private_frame_views=self.private_frame_views)
                self.frame_records.replacements[copy] = (length,None)
            self.frame_slots.update(self.frame_records.slots)
        elif frame_plan:
            raise ValueError('Object IR managed copy lacks a private frame')
        if frame_write_hints is not None or frame_write_plan:
            from .wasm_frame_records import FrameWriteSites
            self.write_sites = FrameWriteSites(self.code,frame_write_hints,frame_write_plan)
        for record in self.enumerator_loops:
            reused = record.get('residualResultBuffer')
            if reused and not self.diagnostic:
                # Only a typed whole value has its reads checked against definite writes.
                # (A diagnostic pass, never a recovery, still collects the layout seeds that type it.)
                start, size = reused['offset'], reused['bytes']
                cell = self.frame_records.slots.get(start) if self.frame_records else None
                if (not cell or cell['storage'] != 'managed-value' or self.field_size(cell) != size
                        or self.frame_records.window(start, size) != [start]):
                    raise ValueError('Object IR reused enumerator result buffer lacks a typed frame value')

    def literal_predicate_signature(self, row):
        if row[0] == 0x11:
            return (self.call_signatures or {}).get(row[1])
        if self.function_signature:
            return self.function_signature(row[1])
        if self.exceptions and self.exceptions.get('signature'):
            return self.exceptions['signature'](row[1])
        return None

    def build_webs(self, local_types_known, distribute_loads, rematerialize_addresses, join_protected_construction, split_zero_locals, projected_context):
        """The structured tree, projected calls, frame edges, lookup tables, labels, reaching webs and receiver
        bodies."""
        frame_code = self.frame_records.rewrite(self.code) if self.frame_records else self.code
        self.nodes=tree(frame_code,wide_switch=self.object_abi)
        self.projected_calls = fold_projected_calls(self.nodes, {item['address'] for item in self.initialized}, projected_context, local_webs) if projected_context and self.initialized else []
        if join_protected_construction and self.allocators:
            from .wasm_state_branches import conditional_constructors
            conditional_constructors(self.nodes, self.allocators)
        self.conditional_load=None
        if self.general and self.object_abi and not self.frame_records:
            from .wasm_state_branches import conditional_field_load
            self.nodes,self.conditional_load=conditional_field_load(self.nodes,self.initialized)
        prove_frame_edges = False
        if self.frame_records and self.finally_regions:
            # The two blocks after a cleanup marker carry the try and handler.
            # Flattening either block would move its calls out of exception scope.
            if not self.general:
                raise ValueError('Object IR block exit shape is unproved')
            prove_frame_edges = not self.frame_records.cleared_before_branch(frame_code)
        elif self.frame_records and not (self.general and self.frame_records.cleared_before_branch(frame_code)):
            from .wasm_state_branches import normalize
            def structured(rows):
                return all(r[0] not in (0x02,0x03,0x0c,0x0d,0x0e,0x100) and
                           (r[0] != 0x04 or structured(r[1]) and structured(r[2])) for r in rows)
            try:
                normalized = normalize(self.nodes)
            except ValueError as error:
                if not self.general or str(error) not in CONTROL_FLOW_GAPS:
                    raise
                normalized = None
            if normalized is not None and structured(normalized):
                self.nodes = normalized
            elif self.general:
                prove_frame_edges = True
            else:
                raise ValueError('Object IR managed frame needs structured definite assignment')
        if self.object_abi:
            from grea.recovery.code.wasm.wasm_metadata_guards import rewrite
            from .wasm_lookup_tables import literal_selects
            literal_slots={item['address'] for item in self.initialized if item['usage']['kind']=='string-literal'}
            type_info_slots={item['address'] for item in self.initialized if item['usage']['kind']=='type-info'}
            self.nodes=rewrite(self.nodes,self.initializer,self.resolve_usage,self.initialized,self.initializer_alias)
            self.nodes=literal_selects(self.nodes,literal_slots,local_webs,self.literal_predicate_signature)
        self.open_unconstrained=set()
        self.lookup_tables=[]
        if self.object_abi and self.static_words:
            from .wasm_lookup_tables import rewrite as rewrite_lookup_tables
            self.nodes=rewrite_lookup_tables(self.nodes,self.lookup_tables,local_webs,literal_slots,
                                             type_info_slots=type_info_slots,call_signature=self.literal_predicate_signature)
        if prove_frame_edges and self.write_sites:
            self.write_sites.bind(self.frame_records)
        self.frame_entries = (self.frame_records.writes_at_entry(
            self.nodes, discover_producers=bool(self.diagnostic and not self.partial and self.frame_receiver_layout))
            if prove_frame_edges else None)
        self.explicit_zero_entries = set()
        if self.general and split_zero_locals:
            # A leading literal store dominates every use and can replace the
            # incoming value. The discarded MethodInfo may also serve as a local.
            prefix = 0
            while prefix + 1 < len(self.nodes) and self.nodes[prefix] == (0x41, 0) and self.nodes[prefix + 1][0] == 0x21:
                slot = self.nodes[prefix + 1][1]
                if slot != self.first_local - 1 and (slot not in self.local_slots or self.local_slots[slot].storage != 'i32'):
                    break
                if self.frame and slot == self.frame['local']:
                    break
                self.explicit_zero_entries.add(slot)
                prefix += 2
            self.nodes = self.nodes[prefix:]
        self.labels=[];self.targets_hit=set();self.variables={};self.variable_writes={};self.assumed=set();self.web_alias={};self.alias_declarations={};self.definition_values={};self.entry_aliases=dict(self.aliases)
        self.wide_case_labels=set()
        self.plain_case_ends=set()
        self.ignored_reads={}
        self.ignored_folded_contexts={}
        self.dead_receivers=set()
        if self.general:self.dead_hidden_reads(self.nodes)
        self.zero_entries = (self.explicit_zero_entries | {n for n,v in self.local_slots.items() if v.storage=='i32'}
                        if split_zero_locals else frozenset())
        self.use_web,self.def_web,self.webs=self.reaching_locals(self.nodes) if self.general else ({},{},{})
        self.moved_loads=[];self.checked_load_receivers=set()
        if distribute_loads and self.general and not (self.exception_regions or self.finally_regions) and (
                not self.frame_records or self.relocated_result and self.frame_entries is None):
            from .wasm_address_loads import distribute
            # Definite out writes belong to their original instruction sites. Only move field reads on this path.
            def fresh_frame_word():
                index = self.first_local+len(self.local_slots)
                self.local_slots[index] = Value('greaLocal'+str(index),'i32','i32')
                return index
            self.nodes,self.moved_loads,self.checked_load_receivers=distribute(self.nodes,self.webs,self.frame,None if self.out_flow else self.calls,
                                                              fresh_slot=fresh_frame_word if self.relocated_result else None,
                                                              stable_receiver=self.this_index if rematerialize_addresses and not self.static else None)
            if self.moved_loads:
                self.use_web,self.def_web,self.webs=self.reaching_locals(self.nodes)
        self.choice_writes, self.choice_reads = {}, {}
        if self.general and self.object_abi and not self.static:
            from .wasm_field_choices import receiver_field_choices
            self.choice_writes, self.choice_reads = receiver_field_choices(self.nodes, self.webs, self.use_web, self.this_index, self.fields)
        self.web_numbers={w:n for n,w in enumerate(sorted(self.webs,key=str))}
        self.shared_zero_writes = {}
        if self.split_zero_assignments:
            for w in sorted(self.webs,key=str):
                for site in self.webs[w].get('sharedZeros', ()):
                    origin = self.webs[self.def_web[site]]['writes'][site]
                    # The original zero-only web needs storage only if a read uses it.
                    if any(origin in definitions for definitions in self.webs[w]['reads'].values()):
                        self.shared_zero_writes.setdefault(site, []).append((w,origin))

        self.known_types=local_types_known or {}
        if self.object_abi and not self.general and not self.frame_records:
            from grea.recovery.code.wasm.wasm_state_branches import normalize
            self.nodes=normalize(self.nodes)
        self.receiver_bodies={}

    def lower_statements(self):
        """Per-call lowering state, then the instruction lowering of the whole tree."""
        conditional_load, frame_read_proof, moved_loads, slot_choices, source_frame = self.conditional_load, self.frame_read_proof, self.moved_loads, self.slot_choices, self.source_frame
        self.field_accessors={}
        self.lookup_readers={}
        self.used=set();self.evidence=([conditional_load] if conditional_load else [])+moved_loads+slot_choices;self.ordinal=0
        self.evidence.extend(self.isolated_frames + self.folded_zero_fills + self.dead_frame_arguments
                             + self.frame_snapshots + self.cleanup_elisions)
        if self.explicit_zero_entries:
            self.evidence.append(dict(kind='source-zero-local-entry', nativeLocals=sorted(self.explicit_zero_entries)))
        if frame_read_proof:
            self.evidence.append(frame_read_proof)
        if self.lifetime_proof:
            self.evidence.append(dict(kind='reaching-frame-result-lifetimes', results=self.lifetime_proof,
                                 sourceFrameBytes=source_frame['size'],
                                 cleanupCaptures=[row['captures'] for row in self.finally_regions]))
        assigned_params={r[1]for r in self.code if r[0]in (0x21,0x22) and r[1]<self.first_local}
        self.assigned_locals={r[1]for r in self.code if r[0]in (0x21,0x22)}
        self.param_slots={}
        for index in assigned_params:
            if self.object_abi:continue
            pi=index-(0 if self.static else 1)
            if not 0<=pi<len(self.parameters):raise ValueError('State IR receiver or MethodInfo reassignment requires a typed contract')
            p=self.parameters[pi]
            self.param_slots[index]=Value('greaParameter'+str(index),p['identity'],p['storage'])
        self.integral_storage=('int','uint','enum','i32','char','sbyte','byte','short','ushort')


        self.pending_out_forwards=[]
        self.pending_frame_out=set()
        self.literal_type_results = {}
        self.effect_local_webs = None


        self.rectangular_accessors = {}


        self.active_frame_reads = ()


        self.integral=('int','uint','enum','i32','char','sbyte','byte','short','ushort')
        self.names={'i32':'int','i64':'ulong','int':'int','uint':'uint','float':'float','double':'double','bool':'bool','char':'char','sbyte':'sbyte','byte':'byte','short':'short','ushort':'ushort','long':'long','ulong':'ulong','string':'string'}
        # Single-assignment temporaries that hold the receiver itself: `var x = this;` and copies of such an x.
        self.this_names={'this'}

        self.LOADS={0x28:0x7f,0x29:0x7e,0x2a:0x7d,0x2b:0x7c,0x2c:0x7f,0x2d:0x7f,0x2e:0x7f,0x2f:0x7f,0x30:0x7e,0x31:0x7e,0x32:0x7e,0x33:0x7e,0x34:0x7e,0x35:0x7e}

        self.field_results={}
        self.all_nodes = self.nodes
        self.stack=[];self.lines,self.returned=self.seq(self.nodes,self.stack)

    def assemble_result(self):
        """Final checks, declarations, initializers and the lowered result."""
        source_frame, stack = self.source_frame, self.stack
        if self.merged_location_webs:
            verify_location_roots(self)
        if self.write_sites and not self.diagnostic:
            self.write_sites.verify()
        if self.out_flow:self.out_flow.verify(self.nodes)
        if self.diagnostic and not self.partial:
            if set(self.pending_allocations)-self.failed_allocations:self.blockers.append(dict(reason='Object IR allocation never reaches its constructor',instruction=None))
            return dict(kind='diagnostic',blockers=self.blockers,operations=self.evidence)
        if self.pending_allocations:
            if not self.partial:raise ValueError('Object IR allocation never reaches its constructor')
            self.finish_gap('Object IR allocation never reaches its constructor');self.returned=True
        if not self.returned:
            try:
                for p in self.parameter_locations.values():p.require_written(self.frame_written)
                if self.hidden:
                    if stack or set(self.result['components'])!=self.written_return:raise ValueError('Object IR incomplete hidden return')
                    self.lines.append('return greaResult;')
                elif self.result['identity']=='void':
                    if stack:raise ValueError('State IR void function leaves values')
                elif len(stack)==1:self.lines.append('return '+self.cast(stack.pop(),self.result)+';')
                else:raise ValueError('State IR function has no proved return')
            except ValueError as error:
                if not self.partial:raise
                self.finish_gap(str(error))
            stack.clear()if self.partial else None
        if stack and not self.partial:raise ValueError('State IR unconsumed operand values')
        explicit_base = next((op for op in self.evidence if op['kind'] == 'parameterized-base-constructor'), None)
        implicit_base_only = bool(self.base_called and not self.lines and not self.field_initializers and (self.open_context or callable(self.base_constructor_of)))
        if self.object_abi and self.class_initializers and not self.lines and not self.field_initializers and not self.base_called and self.result['identity']=='void':
            from .wasm_metadata_guards import standalone_class_initializers
            guards = standalone_class_initializers(self.nodes,self.initialized,self.class_initializers)
            self.names = [csharp_type(td['name']) for td in guards]
            if guards and all(self.names):
                # No surviving managed call or field access would trigger these initializers.
                self.lines.extend('global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof(global::'
                             +name+').TypeHandle);' for name in self.names)
                for op in self.evidence:
                    if op['kind']=='class-initialization':
                        op.update(implicitInSource=False,explicitRuntimeHelper=True)
        if not self.lines and not self.field_initializers and not implicit_base_only and not explicit_base:raise ValueError('State IR does not classify no-op bodies')
        mixed = (self.integer_frame_words & (self.floating_frame_words | self.zeroed_frame_words)).difference(self.packed_frame_words)
        if mixed:
            raise _RetryFrameWords(mixed)
        if self.moved_temps and any(re.search(r'\b'+t+r'\b',l)for l in self.lines for t in self.moved_temps):raise ValueError('Object IR constructor body uses a field initializer temporary')
        numeric_declarations=[('float ' if v.storage=='float' else 'double ' if v.storage=='double' else 'ulong ' if v.storage=='i64' else 'int ')+v.text+' = '+('0f' if v.storage=='float' else '0d' if v.storage=='double' else '0')+';' for v in self.local_slots.values()]
        declarations = [self.parameters[i-(0 if self.static else 1)]['type']+' '+v.text+' = @'+self.parameters[i-(0 if self.static else 1)]['name'].lstrip('@')+';'for i,v in sorted(self.param_slots.items())]
        declarations += [('uint greaFrameWord'+str(at)+' = 0u;' if at in self.integer_frame_words or at in self.packed_frame_words
                          else 'float greaFrameWord'+str(at)+' = 0f;') for at in sorted(self.frame_used)]
        declarations += (self.frame_records.declarations(self.frame_slots) if self.frame_records else
                         [d['type']+' greaSlot'+str(at)+' = default;'for at,d in sorted(self.frame_slots.items())])
        defaults={'float':'0f','bool':'false','reference':'null','string':'null'}
        # `null` is not a value of an unconstrained type parameter; `default` is, and is the same value for a reference.
        for d in sorted(self.variables.values(), key=lambda item: item['name']):
            initial = d.get('initial') or ('default' if self.generic_default(d) else defaults.get(d['storage'], 'default'))
            declarations.append(d['type']+' '+d['name']+' = '+initial+';')
        declarations += [typename+' '+name+';'for name,typename in sorted(self.alias_declarations.items())]
        declarations += [source for _,source in self.rectangular_accessors.values()]
        declarations += ['global::System.Exception greaPendingCleanup'+str(group)+' = null;' for group in sorted(self.cleanup_owners)]
        declarations += [kind+' '+name+' = default;' for name,kind in self.shared_enumerator_locals.items()]
        if self.canonical_locals:
            # Unused zero-initialized WASM locals may have different widths across managed specializations.
            used_locals=set(re.findall(r'\bgreaLocal\d+\b','\n'.join(declarations+self.lines)))
            numeric_declarations=[line for v,line in zip(self.local_slots.values(),numeric_declarations) if v.text in used_locals]
        declarations=numeric_declarations+declarations
        if self.hidden:declarations.insert(0,self.result['type']+' greaResult = default;')
        extra=dict(fieldInitializers=self.field_initializers,constructorBody='\n'.join(declarations+self.lines))if self.field_initializers else{}
        if explicit_base:
            extra.update(baseConstructor={k:v for k,v in explicit_base.items() if k not in ('kind', 'instruction')},
                         constructorBody='\n'.join(declarations+self.lines))
        if implicit_base_only:
            extra['implicitBaseCall'] = True
        # Displayed source keeps the initializers (as the field-initializer recognizer does); owner rendering
        # places them on the field declarations and uses constructorBody for the body.
        shown=[line for f in self.field_initializers for line in f.get('sourceLines',['this.@'+f['name']+' = '+f['expression']+';'])]
        if self.field_accessors:
            emitted='\n'.join(shown+declarations+self.lines)
            needed=[v for _,v in sorted(self.field_accessors.items()) if re.search(r'\.@'+v['member']+r'\b',emitted)]
            if needed:
                extra['requiredFieldAccessors']=needed
        if self.receiver_bodies:
            emitted='\n'.join(self.lines)
            needed=[v for _,v in sorted(self.receiver_bodies.items()) if v['owner']+'.'+v['member']+'.@Invoke(' in emitted]
            if needed:
                extra['requiredReceiverBodies']=needed
                for v in needed:self.support.update(v['requiredRuntimeSupport'])
        if self.lookup_readers:
            extra['requiredLookupReaders']=[self.lookup_readers[i] for i in sorted(self.lookup_readers)]
        if self.partial:extra=dict(extra,partial=True,gaps=self.gaps,blockers=self.blockers)
        return dict(**extra,kind=('partial-object-ir'if self.partial else'typed-object-ir') if self.object_abi else 'typed-state-ir',source='\n'.join(shown+declarations+self.lines),fields=sorted(self.used),dependenciesNotClaimedRestored=sorted(self.dependencies),requiredRuntimeSupport=sorted(self.support),stateIR=dict(schemaVersion=1,operations=self.evidence,sourceInstructions=len(self.code),localTypes=list(self.local_types),metadataInitializers=self.initialized,scratchFrame=source_frame))


def _lower(body, fields, parameters, result, *, exceptions=None, general=False, local_types_known=None, static=False, calls=None, initializer=None, resolve_usage=None, object_abi=False, static_fields=None, owner_type=None, call_signatures=None, owner_index=None, receiver_compatible=None,class_initializers=None,reference_layout=None,allocators=None,allocation_facts=None,generic_calls=None,array_element=None,invoker=None,virtual_target=None,inlined_read=None,method_group=None,static_delegate_matches=None,trivial_constructor=None,generic_constructor=None,runtime_check=None,rgctx_call=None,base_constructor_of=None,field_initializers_allowed=False,diagnostic=False,partial=False,function_signature=None,value_layout=None,value_read=None,nonnull_receiver=None,inlined_write=None,primitive_types=None,generic_static_type=None,system_type_index=None,value_descriptor=None, delegate_of=None,constructor_body=None,inlined_methods=None,inline_bodies=None,common_reference=None,constructor_kind=None,reference_assignable=None,target_api=None,closed_reference_layout=None,frame_zero=None,frame_transfer=None,frame_transfer_slot=None,member_to_frame=None,frame_hints=None,frame_plan=None,frame_write_hints=None,frame_write_plan=None,frame_lifetimes=False,verify_frame_reads=False,open_context=None,inlined_effects=None,static_words=None,lookup_call=None,virtual_method=None,enumerator_loop=None,shared_result_buffer=False,target_unavailable=None,source_method=None,exception_root=None,iterator_cleanup=None,single_store_constructor=None,dropped_generic_constructor=None,store_constructors=None,unrecovered_tail=None,canonical_locals=False,distribute_loads=False,rematerialize_addresses=False,join_protected_construction=False,receiver_body=None,delegate_overload=None,instance_field=None,instance_field_path=None,instance_field_methods=None,nullable_boolean=None,wide_nullable=None,inline_interface=None,runtime_helper_alias=None,direct_value_parameters=False,packed_property_write=None,member_transfer=None,array_store_native=None,initializer_alias=None,omit_dead_receivers=False,split_zero_locals=False,split_zero_assignments=False,unused_word_argument=None,core_enum_parent=None,zero_closed_field=None,zero_field_range=None,method_spec_delegate=None,projected_context=None,expand_slot_choices=False,rebind_erased_receivers=False,distribute_selected_loads=False,packed_frame_words=(),prove_location_choices=False,merged_location_webs=(),frame_zero_payload_size=None,stack_globals=frozenset(),frame_receiver_layout=None,narrow_frame_hints=None,frame_copy_result=None,value_property_access=None,value_copy_parameter=None,private_frame_views=False, trim_live_clears=True, frame_payload_size=None, inline_member_copies=False):
    self = _Lower()
    self.inline_member_copies = inline_member_copies
    self.packed_frame_words = packed_frame_words
    self.stack_globals = stack_globals
    self.frame_receiver_layout = frame_receiver_layout
    self.narrow_frame_hints = narrow_frame_hints
    self.fields, self.parameters, self.result, self.exceptions, self.general, self.static, self.calls, self.initializer = fields, parameters, result, exceptions, general, static, calls, initializer
    self.resolve_usage, self.object_abi, self.static_fields, self.owner_type, self.call_signatures, self.owner_index, self.receiver_compatible, self.class_initializers = resolve_usage, object_abi, static_fields, owner_type, call_signatures, owner_index, receiver_compatible, class_initializers
    self.reference_layout, self.allocators, self.allocation_facts, self.generic_calls, self.array_element, self.invoker, self.virtual_target, self.inlined_read = reference_layout, allocators, allocation_facts, generic_calls, array_element, invoker, virtual_target, inlined_read
    self.method_group, self.static_delegate_matches, self.trivial_constructor, self.generic_constructor, self.runtime_check, self.rgctx_call, self.base_constructor_of, self.field_initializers_allowed = method_group, static_delegate_matches, trivial_constructor, generic_constructor, runtime_check, rgctx_call, base_constructor_of, field_initializers_allowed
    self.diagnostic, self.partial, self.function_signature, self.value_layout, self.value_read, self.nonnull_receiver, self.inlined_write, self.primitive_types = diagnostic, partial, function_signature, value_layout, value_read, nonnull_receiver, inlined_write, primitive_types
    self.generic_static_type, self.system_type_index, self.value_descriptor, self.delegate_of, self.constructor_body, self.inlined_methods, self.inline_bodies, self.common_reference = generic_static_type, system_type_index, value_descriptor, delegate_of, constructor_body, inlined_methods, inline_bodies, common_reference
    self.constructor_kind, self.reference_assignable, self.target_api, self.closed_reference_layout, self.frame_zero, self.frame_transfer, self.frame_transfer_slot, self.member_to_frame = constructor_kind, reference_assignable, target_api, closed_reference_layout, frame_zero, frame_transfer, frame_transfer_slot, member_to_frame
    self.frame_hints, self.open_context, self.inlined_effects, self.static_words, self.lookup_call, self.virtual_method, self.enumerator_loop, self.source_method = frame_hints, open_context, inlined_effects, static_words, lookup_call, virtual_method, enumerator_loop, source_method
    self.exception_root, self.single_store_constructor, self.dropped_generic_constructor, self.store_constructors, self.unrecovered_tail, self.canonical_locals, self.receiver_body, self.delegate_overload = exception_root, single_store_constructor, dropped_generic_constructor, store_constructors, unrecovered_tail, canonical_locals, receiver_body, delegate_overload
    self.instance_field, self.instance_field_path, self.instance_field_methods, self.nullable_boolean, self.wide_nullable, self.runtime_helper_alias, self.direct_value_parameters, self.packed_property_write = instance_field, instance_field_path, instance_field_methods, nullable_boolean, wide_nullable, runtime_helper_alias, direct_value_parameters, packed_property_write
    self.member_transfer, self.array_store_native, self.initializer_alias, self.omit_dead_receivers, self.split_zero_assignments, self.unused_word_argument, self.zero_closed_field, self.zero_field_range = member_transfer, array_store_native, initializer_alias, omit_dead_receivers, split_zero_assignments, unused_word_argument, zero_closed_field, zero_field_range
    self.method_spec_delegate = method_spec_delegate
    self.frame_copy_result = frame_copy_result
    self.frame_payload_size = frame_payload_size
    self.value_property_access = value_property_access
    self.value_copy_parameter = value_copy_parameter
    self.prove_location_choices, self.merged_location_webs = prove_location_choices, merged_location_webs
    self.decode_regions(body, shared_result_buffer, join_protected_construction, expand_slot_choices, rebind_erased_receivers, distribute_selected_loads)
    self.prepare_frame(target_unavailable, iterator_cleanup, core_enum_parent)
    self.private_frame_views = False
    if private_frame_views and not partial:
        from .wasm_frame_views import private_subword_frame
        self.private_frame_views = private_subword_frame(self)
    if frame_receiver_layout:
        from .wasm_state_frames import has_final_restoration
        if (not self.frame or self.frame['globalIndex'] not in self.stack_globals
                or not (has_final_restoration(self.frame_source, self.frame, scalar_result=True)
                        or has_final_restoration(self.frame_source, self.frame, pure_suffix=True))):
            raise ValueError('Object IR value receiver lacks a proved private frame lifetime')
    self.folded_zero_fills = []
    self.frame_snapshots = []
    self.raw_zero_words = False
    if frame_zero_payload_size is not None:
        self.fold_frame_zero_fills(frame_zero_payload_size, trim_live_clears=trim_live_clears)
    if self.private_frame_views:
        from .wasm_frame_records import expand_frame_snapshots

        self.code, self.frame_snapshots = expand_frame_snapshots(self.code, self.frame, local_webs)
    self.plan_frame(result, frame_plan, frame_write_hints, frame_write_plan, frame_lifetimes, verify_frame_reads, inline_interface)
    self.build_webs(local_types_known, distribute_loads, rematerialize_addresses, join_protected_construction, split_zero_locals, projected_context)
    self.lower_statements()
    return self.assemble_result()
