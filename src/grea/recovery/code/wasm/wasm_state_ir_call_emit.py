"""Receiver, call expression and result of an ordinary call in the state IR instruction loop.

Mixin of ``wasm_state_ir._Lower``; ``seq`` calls ``call_op`` with its loop state.
"""

import re
from dataclasses import replace

from grea.recovery.code.wasm.wasm_frame_receivers import snapshot_receiver
from grea.recovery.code.wasm.wasm_location_choices import selected_integral_receiver
from grea.recovery.code.wasm.wasm_state_ir_values import OP_CONTINUE, Value, csharp_type


class CallEmitOps:
    def emit_parameterized_base(self, st, cs):
        arguments = self.parameterized_base_arguments(cs.target, cs.values)
        if (not arguments or self.partial or st.nodes is not self.nodes or st.stack or self.base_called
                or self.exception_regions or self.finally_regions or self.labels):
            raise ValueError('Object IR parameterized base call is not an unconditional constructor initializer')
        if st.out:
            if not self.field_initializers_allowed:
                raise ValueError('Object IR parameterized base call follows other effects')
            initializers = self.as_field_initializers(st.out)
            owned = {f['target']: f.get('metadataFieldIndex') for f in self.fields.values()
                     if f.get('target') and f.get('declaringTypeIndex') == self.owner_index}
            order = [owned.get(f['name']) for f in initializers]
            if any(i is None for i in order) or order != sorted(set(order)):
                raise ValueError('Object IR pre-base initializers differ from owner field declaration order')
            self.field_initializers.extend(initializers)
            st.out.clear()
        expressions = ['(('+name+')('+self.cast(value, formal)+'))' for name, value, formal in arguments]
        target = cs.target
        method = target['metadataMethodIndex']
        binding = dict(metadataMethodIndex=method, owner=target['owner'], initializer=' : base('+', '.join(expressions)+')',
                       proof='folded-direct-base-and-original-arguments', source=target['evidence'])
        self.base_called.append(self.ordinal)
        self.dependencies.add(method)
        self.evidence.append(dict(instruction=self.ordinal, kind='parameterized-base-constructor', **binding))
        return OP_CONTINUE

    def inlined_result(self, target, temp):
        ret = target['result']
        payload = ret.get('scalarAbiField')
        if payload:
            if target.get('nativeResults') != [0x7e] or payload['storage'] not in ('long', 'ulong'):
                raise ValueError('Object IR inlined scalar result ABI differs')
            self.evidence.append(dict(instruction=self.ordinal,kind='inlined-scalar-value-result',
                                      metadataMethodIndex=target['metadataMethodIndex'],type=ret['type'],
                                      fieldIndex=payload['metadataFieldIndex']))
            return Value(temp+'.@'+payload['target'],payload['identity'],payload['storage'],type=payload['type'])
        return Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),
                     source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),
                     generic_arguments=ret.get('genericArguments'),reference_key=self.ordinal)

    def call_receiver(self, st, cs):
        """Receiver of an instance call: erased getters, owner frames, constructors, captured and value receivers."""
        node_index, nodes, op, out, row, stack = st.node_index, st.nodes, st.op, st.out, st.row, st.stack
        ps, values = cs.ps, cs.values
        cs.receiver=cs.target['owner']
        if not cs.target['static']:
            if cs.target.get('erasedGetterReceiver'):
                if not (self.nonnull_receiver and st.dropped_result):
                    raise ValueError('Forwarded instance getter lacks a proved erased receiver')
                at,cs.v=st.dropped_result
                tail=node_index-1 if row[0]==0x10 else node_index-2
                if (at<1 or not 0<=tail-at-1<=4 or nodes[tail]!=(0x41,0)
                        or any(r[0]!=0x20 for r in nodes[at+1:tail])
                        or cs.v.source_type_index!=cs.target['receiverTypeIndex']):
                    raise ValueError('Forwarded instance getter cannot reuse the discarded receiver')
                producer=nodes[at-1]
                if producer[0]==0x10:
                    provider=('direct',producer[1],0)
                elif producer[0]==0x11 and producer[2]==0 and at>=2 and nodes[at-2][0]==0x41:
                    provider=('indirect',nodes[at-2][1],producer[1])
                else:
                    provider=None
                proof=self.nonnull_receiver(provider,cs.v.source_type_index) if provider else None
                if not proof:
                    raise ValueError('Forwarded instance getter receiver lacks a non-null source proof')
                st.dropped_result=None
                self.evidence.append(dict(instruction=self.ordinal,kind='rebound-private-getter',
                                     metadataMethodIndex=cs.target['metadataMethodIndex'],receiverSource=proof))
            else:
                cs.v=stack.pop()
            if cs.target.get('foldedReceiverCases'):
                cs.receiver = cs.v.text
                return
            if cs.target.get('parameterizedBaseConstructor'):
                return self.emit_parameterized_base(st, cs)
            if cs.target.get('exactLocalFunctionReceiver') and (
                    cs.v.storage != 'reference' or cs.v.interior is not None
                    or cs.v.source_type_index != cs.target['receiverTypeIndex']):
                raise ValueError('Generated local function requires an exact source receiver')
            if (self.object_abi and op==0x10 and cs.v.interior is not None and cs.v.identity=='owner' and cs.v.storage=='pointer'
                    and cs.v.text=='this' and cs.v.source_type_index==self.owner_index and cs.v.members
                    and cs.v.interior in cs.v.members and cs.target.get('methodInfoUnused')
                    and self.can_use_current_receiver(cs.target,replace(cs.v,interior=None,storage='reference'))):
                member=cs.v.members[cs.v.interior]
                if (member.get('offset')==cs.v.interior and member.get('metadataFieldIndex') is not None
                        and not member.get('sourceExplicitLayout')):
                    self.evidence.append(dict(instruction=self.ordinal,kind='unused-interior-receiver',
                        metadataMethodIndex=cs.target['metadataMethodIndex'],fieldIndex=member['metadataFieldIndex'],
                        offset=cs.v.interior,source=cs.target['evidence']))
                    cs.v=replace(cs.v,interior=None,storage='reference')
            if cs.target.get('declaringInstanceContext') and (cs.v.identity!='owner' or cs.v.text!='this'):
                raise ValueError('Shared instance context requires its original current receiver')
            value_receiver=None
            receiver_projection = self.receiver_body and cs.target.get('directReceiverBody') and self.discarded_receiver(cs.target,cs.v)
            if cs.v.location_arms:
                value_receiver = selected_integral_receiver(self, cs.v.location_arms, cs.target)
            elif (self.object_abi and cs.v.identity == 'static-fields' and cs.v.interior is None
                    and not cs.target.get('constructor') and self.value_descriptor):
                desc = cs.target.get('valueReceiver') or self.value_descriptor(cs.target.get('receiverTypeIndex'))
                value_receiver = self.static_value_receiver(cs.v, desc)
            elif self.object_abi and (cs.v.interior is not None or cs.v.element is not None or cs.v.identity=='frame' or cs.v.parameter_location is not None) and not cs.target.get('constructor') and not cs.target['static'] and self.value_descriptor and not self.can_use_current_receiver(cs.target,cs.v) and not self.captured_receiver(cs.target,cs.v) and not receiver_projection:
                # A value-type method receives the address of its value: the field, element
                # or frame local itself (`this.pos.Normalize()`, `count.ToString()`).
                desc=cs.target.get('valueReceiver') or self.value_descriptor(cs.target.get('receiverTypeIndex'))
                if desc is None:raise ValueError('Object IR struct field receiver requires by-ref lowering')
                try:
                    value_receiver=self.value_location(cs.v,desc,cs.target)
                except ValueError as error:
                    if str(error) != 'Object IR value receiver is not a written typed local':
                        raise
                    value_receiver = snapshot_receiver(self, cs.v, stack[-1] if stack else None, desc, cs.target)
                    if value_receiver is None:
                        raise
            elif cs.v.interior is not None:raise ValueError('Object IR struct field receiver requires by-ref lowering')
            fresh=self.trivial_built.get(cs.v.reference_key)if cs.target.get('constructor')else None
            if fresh and fresh[1]==cs.target['metadataMethodIndex'] and not ps:
                self.trivial_built.pop(cs.v.reference_key);self.evidence.append(dict(instruction=self.ordinal,kind='construct-empty-call',metadataMethodIndex=cs.target['metadataMethodIndex']));return OP_CONTINUE
            if fresh and cs.v.source_type_index==cs.target.get('receiverTypeIndex'):
                # Another constructor of a type whose empty `T()` was assumed: move the
                # declaration (and pure copies of it) here when nothing else used it.
                from .wasm_state_constructors import replace_empty_construction
                private_locals={d['name'] for d in self.variables.values() if d['storage']=='reference' and d['type'] in (cs.v.type,'object')}
                private_locals.update(name for name,typename in self.alias_declarations.items() if typename in (cs.v.type,'object'))
                self.dependencies.require_construct(cs.target['metadataMethodIndex'])
                arguments=', '.join(self.cast(x,p) for x,p in zip(values,ps))
                replace_empty_construction(out,fresh[0],cs.v.type,arguments,private_locals,bool(self.exception_regions or self.finally_regions))
                self.trivial_built.pop(cs.v.reference_key)
                self.dependencies.add(cs.target['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='construct',metadataMethodIndex=cs.target['metadataMethodIndex'],source=cs.target['evidence']));return OP_CONTINUE
            base_target = cs.target
            folded = cs.target.get('foldedBaseConstructor')
            # The receiver is `this` itself or a local copy of it (the optimizer may park the
            # receiver in a reused parameter local before the call).
            receiver_is_this = cs.v.text in self.this_names and cs.v.identity == 'owner' and cs.v.interior is None
            if (folded and self.constructor_kind == '.ctor' and receiver_is_this
                    and not ps and self.matches_base_constructor(folded)):
                base_target = folded
            if cs.target.get('constructor') and receiver_is_this and cs.v.storage=='reference' and self.matches_base_constructor(base_target) and not ps:
                # `: base()` is implicit in C#; only when it is the constructor's first effect
                # (field initializers before it would run after it if written as statements).
                # A local copy of `this` made before the call has no effect of its own; it stays a
                # statement of the body, where later uses still find it.
                receiver_copies = [line for line in out if (lambda m: m and m[1] in self.this_names and m[2] in self.this_names)(
                    re.fullmatch(r'var (\w+) = (\w+);', line))]
                earlier = [line for line in out if line not in receiver_copies]
                if self.labels or self.base_called or earlier and not self.field_initializers_allowed:raise ValueError('Object IR base constructor call follows other effects')
                if earlier:
                    # Statements before `: base()` are C# field initializers (same order).
                    factories = st.nodes is self.nodes and not stack and not self.exception_regions and not self.finally_regions
                    self.field_initializers.extend(self.as_field_initializers(earlier, allow_factories=factories))
                out[:] = receiver_copies
                self.base_called.append(self.ordinal)
                self.dependencies.add(base_target['metadataMethodIndex'])
                proof = dict(instruction=self.ordinal,kind='implicit-base-constructor',metadataMethodIndex=base_target['metadataMethodIndex'])
                if base_target is not cs.target:
                    proof.update(foldedCall=cs.target['evidence'], originalBase=base_target['evidence'])
                self.evidence.append(proof)
                return OP_CONTINUE
            if (cs.target.get('constructor') and cs.v.identity=='frame' and self.value_descriptor and
                    not self.exception_regions and not self.finally_regions and not self.partial):
                desc=self.value_descriptor(cs.target['receiverTypeIndex'])
                if desc and 'opaqueI64' in desc:
                    at=cs.v.constant or 0
                    cell=dict(identity=desc['identity'],storage='managed-i64',type=desc['type'],
                              typeDefinitionIndex=desc['typeDefinitionIndex'])
                    if self.frame_hints is not None:
                        self.frame_hints.append((at,dict(size=8,alignment=8,fields={0:cell})))
                    if not self.frame_records or self.frame_records.slots.get(at,{}).get('identity')!=cell['identity']:
                        raise ValueError('Object IR value constructor lacks a matching private frame slot')
                    self.dependencies.require_construct(cs.target['metadataMethodIndex'])
                    arguments=', '.join(self.cast(x,p) for x,p in zip(values,ps))
                    out.append('greaSlot'+str(at)+' = new '+cell['type']+'('+arguments+');')
                    self.complete_out_forwards()
                    self.frame_written.add(at)
                    self.dependencies.add(cs.target['metadataMethodIndex'])
                    self.evidence.append(dict(instruction=self.ordinal,kind='frame-value-constructor',offset=at,
                                         metadataMethodIndex=cs.target['metadataMethodIndex'],payloadField=desc['opaqueI64'],
                                         source=cs.target['evidence']))
                    return OP_CONTINUE
            if cs.target.get('constructor') or cs.v.storage=='pending':
                if not cs.target.get('constructor') or cs.v.storage!='pending':raise ValueError('Object IR constructor call outside a pending allocation: '+self.describe(cs.v)+(' this'if cs.v.text=='this'else'')+(' ctor-of '+str(cs.target.get('owner'))if cs.target.get('constructor')else' non-ctor'))
                # A pending allocation's local definition can dominate a branch
                # without either constructor dominating its uses. Do not publish
                # one branch's constructed value into the other branch's locals.
                if self.general and self.allocation_scopes.get(cs.v.text)!=tuple(self.labels):raise ValueError('Object IR pending construction crosses a control-flow scope')
                generic_ctor=cs.v.generic_definition is not None and cs.v.generic_definition==cs.target.get('receiverTypeIndex') and csharp_type(cs.v.type)==cs.target.get('receiverTypeName')
                if cs.target['evidence'].get('binding')=='generic-instance-constructor':
                    from .wasm_generic_facts import arguments_key
                    if not generic_ctor or arguments_key(cs.v.generic_arguments)!=arguments_key(cs.target['receiverClassArguments']):
                        raise ValueError('Instance RGCTX constructor class arguments differ from allocation')
                if not generic_ctor and (cs.v.source_type_index is None or cs.v.source_type_index!=cs.target.get('receiverTypeIndex')):raise ValueError('Object IR constructor type differs from allocation: '+str(cs.v.type)+' vs '+str(cs.target.get('receiverTypeName') or cs.target.get('receiverTypeIndex')))
                self.dependencies.require_construct(cs.target['metadataMethodIndex'])
                temp='greaObject'+str(self.ordinal)
                for argument in cs.v.generic_arguments or ():
                    self.dependencies.require_descriptor(argument)
                delegate_index = None
                if cs.target.get('delegateConstructor'):
                    delegate_index = cs.v.generic_definition if cs.v.generic_definition is not None else cs.v.source_type_index
                    self.dependencies.require_delegate(delegate_index)
                    construction=self.construct_delegate(values[0],values[1],cs.v)
                else:
                    construction='new '+cs.v.type+'('+', '.join(self.cast(x,p)for x,p in zip(values,ps))+')'
                if self.dependencies.delegate_uses_pointer(delegate_index):
                    # The method group needs an unsafe context. Keep the delegate
                    # local in its original scope and the conversion at this instruction.
                    out.append(f'{cs.v.type} {temp}; unsafe {{ {temp} = {construction}; }}')
                else:
                    out.append('var '+temp+' = '+construction+';')
                built=Value(temp,'generic:'+csharp_type(cs.v.type)if generic_ctor else cs.target.get('receiverIdentity','owner'),'reference',type=cs.v.type,source_type_index=cs.v.source_type_index,reference_key=self.ordinal,generic_definition=cs.v.generic_definition,generic_arguments=cs.v.generic_arguments)
                self.publish_constructed(cs.v,built,out,stack)
                self.constructed_types[self.ordinal]=None if generic_ctor else cs.v.source_type_index
                self.dependencies.add(cs.target['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='construct',metadataMethodIndex=cs.target['metadataMethodIndex'],allocation=cs.v.allocation,source=cs.target['evidence']));return OP_CONTINUE
            if self.object_abi:
                generic_receiver=cs.target.get('receiverTypeName') and cs.v.type and csharp_type(cs.v.type)==cs.target['receiverTypeName']
                closed_receiver=False
                constraint=None
                if cs.v.storage=='reference' and cs.target.get('invoker')=='interface' and not cs.target.get('closedGenericInterface'):
                    constraint=getattr(self.open_context,'interface_constraints',{}).get((cs.v.identity,cs.v.type,cs.target['receiverTypeIndex']))
                    if constraint is not None:
                        binding=dict(instruction=self.ordinal,kind='constrained-interface-receiver',receiverIdentity=cs.v.identity,
                            typeParameter=cs.v.type,constraintTypeIndex=constraint,interfaceTypeIndex=cs.target['receiverTypeIndex'],
                            metadataMethodIndex=cs.target['metadataMethodIndex'])
                        if isinstance(cs.v.reference_key,tuple) and cs.v.reference_key[0]=='result':
                            binding['receiverResultInstruction']=cs.v.reference_key[1]
                        elif cs.v.reference_key is None and cs.v.interior is None and cs.v.reaching_results:
                            binding['receiverReachingResultInstructions']=list(cs.v.reaching_results)
                        self.evidence.append(binding)
                array_base = (cs.target.get('owner') == 'System.Array' and cs.v.interior is None
                              and (self.is_array(cs.v) or self.rectangular_array_rank(cs.v) is not None))
                if not generic_receiver and cs.v.storage=='reference' and (cs.v.generic_definition is not None or array_base) and self.reference_assignable:
                    cs.wanted=dict(type=cs.target.get('receiverTypeName')or cs.target.get('owner'),typeDefinitionIndex=cs.target.get('receiverTypeIndex'))
                    if cs.target.get('receiverTypeName')and '<'in cs.target['receiverTypeName']:cs.wanted=dict(cs.wanted,genericDefinitionIndex=cs.target.get('receiverTypeIndex'),genericArguments=cs.target.get('receiverClassArguments'))
                    closed_receiver=self.reference_assignable(dict(type=cs.v.type,genericDefinitionIndex=cs.v.generic_definition,genericArguments=cs.v.generic_arguments),cs.wanted)
                    if closed_receiver:self.evidence.append(dict(instruction=self.ordinal,kind='array-base-receiver' if array_base else 'closed-generic-receiver',metadataMethodIndex=cs.target['metadataMethodIndex'],receiverDefinitionIndex=cs.v.generic_definition,declaringTypeIndex=cs.target.get('receiverTypeIndex'),receiverType=cs.v.type))
                erased_receiver=False
                projected=None
                if cs.target.get('closedGenericInterface') and not generic_receiver and not closed_receiver:
                    # Dispatch through I<A> is only `x.M()` when x is statically that closed interface or proven assignable to it.
                    raise ValueError('Object IR generic interface receiver is not proven to be that closed interface: '+self.describe(cs.v))
                object_receiver = False
                captured = None
                if value_receiver is not None:pass
                elif constraint is None and not generic_receiver and not closed_receiver and cs.v.identity!=cs.target.get('receiverIdentity','owner') and not (self.receiver_compatible and cs.v.source_type_index is not None and self.receiver_compatible(cs.v.source_type_index,cs.target.get('receiverTypeIndex'))):
                    # Preserve earlier operand evaluations. A foreign owner needs an
                    # independently lifted entry that can execute without an instance.
                    object_receiver = cs.target.get('coreObjectReceiver') and cs.v.storage == 'reference'
                    erased_receiver = not object_receiver and self.can_use_current_receiver(cs.target,cs.v)
                    captured = None if object_receiver or erased_receiver else self.captured_receiver(cs.target,cs.v)
                    if captured:
                        self.used.add(captured[0])
                        self.evidence.append(dict(instruction=self.ordinal,kind='captured-instance-receiver',metadataMethodIndex=cs.target['metadataMethodIndex'],source=cs.target['evidence'],
                                             discardedType=cs.v.type,metadataFieldIndex=captured[1].get('metadataFieldIndex'),receiverTypeIndex=cs.target.get('receiverTypeIndex')))
                    if erased_receiver:
                        self.evidence.append(dict(instruction=self.ordinal,kind='unused-instance-argument',metadataMethodIndex=cs.target['metadataMethodIndex'],source=cs.target['evidence'],discardedType=cs.v.type,receiverTypeIndex=self.owner_index))
                    elif not object_receiver and receiver_projection:
                        projected=self.receiver_body(cs.target)
                    if not object_receiver and not erased_receiver and not projected and not captured:
                        raise ValueError('Object IR call receiver identity differs: '+self.describe(cs.v)+(' ['+str(cs.v.type)+' -> '+str(cs.target.get('owner'))+']'))
                    if projected:
                        self.receiver_bodies[projected['metadataMethodIndex']]=projected
                        self.evidence.append(dict(instruction=self.ordinal,kind='receiver-independent-body',metadataMethodIndex=cs.target['metadataMethodIndex'],
                                             source=cs.target['evidence'],discardedType=cs.v.type,bodySha256=projected['bodySha256']))
                cs.receiver=value_receiver if value_receiver is not None else 'this'if erased_receiver else 'this.@'+captured[1]['target'] if captured else '(('+cs.wanted['type']+')'+cs.v.text+')'if closed_receiver else cs.v.text
                if object_receiver:
                    cs.receiver = '((object)'+cs.v.text+')'
                if projected:
                    cs.target=dict(cs.target,name='Invoke',propertyKind=None)
                    cs.receiver=projected['owner']+'.'+projected['member']
                if constraint is not None:
                    cs.receiver='(('+cs.target['owner']+')'+cs.v.text+')'
                if cs.target.get('invoker'):
                    # Slot and interface operands were proven above; virtual dispatch is the source call.
                    if cs.target.get('methodSpecDispatch'):
                        if not generic_receiver and not closed_receiver:
                            cs.receiver='(('+cs.target['receiverTypeName']+')'+cs.receiver+')'
                    elif op != self.INLINED_INTERFACE:
                        for _ in range(2 if cs.target['invoker']=='interface'else 1):stack.pop()
                elif (qualifier := cs.target.get('hiddenBaseCall')) and (receiver_is_this or
                        cs.v.storage=='reference' and cs.v.source_type_index==self.owner_index and cs.v.interior is None):
                    if qualifier['base'] and receiver_is_this:
                        cs.receiver='base'
                    elif qualifier['cast']:
                        cs.receiver='(('+cs.target['owner']+')'+cs.receiver+')'
                    else:
                        raise ValueError('Object IR hidden base call has no exact C# qualifier')
                    cs.target=dict(cs.target,exactBaseArguments=True)
                    self.evidence.append(dict(instruction=self.ordinal,kind='direct-base-member',
                        metadataMethodIndex=cs.target['metadataMethodIndex'],qualifier=cs.receiver,source=cs.target['evidence']))
                elif cs.target.get('directBaseMember') and cs.v.text == 'this':
                    cs.receiver = 'base'
                    self.evidence.append(dict(instruction=self.ordinal,kind='direct-base-member',metadataMethodIndex=cs.target['metadataMethodIndex'],source=cs.target['evidence']))
                elif cs.target.get('virtual') and not cs.target.get('sealedDispatch'):
                    if cs.v.text!='this' or cs.target.get('receiverTypeIndex')==self.owner_index:raise ValueError('Object IR direct virtual call requires base or sealed proof')
                    cs.receiver='base'
            else:
                if cs.v.identity!='owner' or cs.v.text!='this':raise ValueError('State IR instance call requires exact this receiver')
                cs.receiver='this'

    def call_expression(self, st, cs):
        """Call expression text (operators, properties, events, target API) and its evidence."""
        row = st.row
        method_info_note, ps, receiver, target, values = cs.method_info_note, cs.ps, cs.receiver, cs.target, cs.values
        arguments = [self.cast(v,p,call_argument=(row,n)) for n,(v,p) in enumerate(zip(values,ps))]
        if (target.get('exactBaseArguments') or target.get('exactFoldedArguments')
                or target.get('exactEntryArgumentTypes')) and not target.get('eventAccessor'):
            for n, parameter in enumerate(ps):
                if not parameter.get('byRef'):
                    name = csharp_type(parameter['type'])
                    if not name:
                        raise ValueError('Object IR call argument has no exact C# type')
                    arguments[n] = '(('+name+')('+arguments[n]+'))'
        if cases := target.get('foldedReceiverCases'):
            self.emit_folded_receiver_call(cs, cases, arguments)
            return
        cs.text=receiver+'.@'+target['name']+'('+', '.join(arguments)+')'
        if target.get('typeofCall'):
            if values[0].identity!='type-handle':raise ValueError('Object IR GetTypeFromHandle argument is not a type token')
            cs.text=values[0].text
        if target.get('operatorToken'):cs.text='(('+target['parameters'][0]['type']+')('+self.cast(values[0],ps[0])+') '+target['operatorToken']+' ('+target['parameters'][1]['type']+')('+self.cast(values[1],ps[1])+'))'
        if target.get('unaryOperatorToken'):cs.text='('+target['unaryOperatorToken']+'(('+ps[0]['type']+')('+self.cast(values[0],ps[0])+')))'
        if target.get('conversionOperator'):cs.text='(('+target['result']['type']+')(('+ps[0]['type']+')('+self.cast(values[0],ps[0])+')))'
        if target.get('propertyKind'):
            indices=target.get('propertyIndexParameters',0)
            accessor=receiver+'['+', '.join(self.cast(v,p)for v,p in zip(values[:indices],ps[:indices]))+']'if indices else receiver+'.@'+target['propertyName']
            cs.text=accessor if target['propertyKind']=='get'else accessor+' = '+self.cast(values[-1],ps[-1])
        if target.get('eventAccessor'):
            cs.text=self.event_statement(target,receiver,[self.cast(v,p) for v,p in zip(values,ps)])
        if self.target_api:
            adapted=self.target_api(target,receiver,[self.cast(v,p)for v,p in zip(values,ps)])
            if adapted:
                cs.text=adapted.pop('expression');self.evidence.append(dict(instruction=self.ordinal,kind='target-api-call',**adapted))
        operation=dict(instruction=self.ordinal,kind='call',metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence'])
        # Only use the operand's type if it is also the emitted receiver.
        # Qualifiers inserted above may cast it back to the declaring base type.
        receiver_type = None
        if receiver == 'this':
            receiver_type = self.owner_index
        elif not target['static'] and receiver == cs.v.text and cs.v.interior is None:
            receiver_type = cs.v.source_type_index
        if self.dependencies.add_call(target['metadataMethodIndex'], self.owner_index, receiver_type, receiver == 'base'):
            operation['providerAccess'] = dict(callerTypeIndex=self.owner_index, receiverTypeIndex=receiver_type,
                                               base=receiver == 'base')
        for argument in target['evidence'].get('valuePropertyArguments',()):
            for member in argument['fields']:
                self.dependencies.add(member['setter']['method'])
        if not target['static'] and cs.v.interior is None:
            if cs.v.identity == 'owner' and cs.v.text == 'this':
                operation['receiverIsThis'] = True
            if (cs.v.dictionary_field is not None and target['name'] == 'Add' and len(ps) == 2
                    and ps[1]['storage'] == 'reference' and not ps[1].get('byRef')):
                cs.key = values[1].reference_key
                if isinstance(cs.key,tuple) and cs.key[0] == 'result' and values[1].interior is None:
                    operation.update(dictionaryField=cs.v.dictionary_field, valueProducerInstruction=cs.key[1])
                elif type(cs.key) is int and self.constructed_types.get(cs.key) is not None and values[1].interior is None:
                    # The value is the object built by `new T(..)` at that instruction: its exact class is known.
                    operation.update(dictionaryField=cs.v.dictionary_field, valueConstructInstruction=cs.key,
                                     valueTypeIndex=self.constructed_types[cs.key])
        if not target['static'] and cs.v.storage=='reference' and cs.v.interior is None:
            cs.key = cs.v.reference_key
            dynamic = target.get('invoker') in ('interface','virtual')
            ordinary = not target.get('invoker') and not target.get('virtual') and not target.get('genericSpecification')
            if (dynamic or ordinary) and isinstance(cs.key,tuple) and cs.key[0]=='result' and cs.key[1] in self.dictionary_elements:
                operation['receiverResultInstruction'] = cs.key[1]
            if dynamic and isinstance(cs.key,tuple) and cs.key[0]=='parameter':
                parameter = cs.key[1] - int(self.hidden) - int(not self.static)
                if 0 <= parameter < len(self.parameters) and not self.parameters[parameter].get('byRef'):
                    operation['receiverParameterIndex'] = parameter
        if not target.get('invoker') and not target.get('virtual') and not target.get('genericSpecification'):
            origins = []
            for position,(value,formal) in enumerate(zip(values,ps)):
                cs.key = value.reference_key
                if (value.storage=='reference' and value.interior is None and value.allocation is None
                        and formal['storage']=='reference' and not formal.get('byRef') and type(value.source_type_index) is int
                        and isinstance(cs.key,tuple) and cs.key[0]=='result' and 0 <= cs.key[1] < self.ordinal):
                    origins.append(dict(parameterIndex=position,producerInstruction=cs.key[1],typeIndex=value.source_type_index))
            if origins:
                operation['referenceArguments'] = origins
        if method_info_note:operation['methodInfoArgument']=method_info_note
        if len(values)==1 and ps[0].get('type')=='System.Type' and values[0].text in self.literal_type_results:
            operation['typeArgumentAddress']=self.literal_type_results[values[0].text]
        self.evidence.append(operation)

    def emit_folded_receiver_call(self, cs, cases, arguments):
        receiver = cs.receiver
        suffix = '.@'+cs.target['name']+'('+', '.join(arguments)+')'
        declarations = []
        arms = []
        for case in cases:
            ti, method = case['receiverTypeIndex'], case['metadataMethodIndex']
            self.dependencies.require_type(ti)
            self.dependencies.add_call(method, self.owner_index, ti, False)
            name = 'global::'+case['owner']
            call = '(('+name+')'+receiver+')'+suffix
            arms.append((name, call))
            declarations.append(dict(receiverTypeIndex=ti, metadataMethodIndex=method, source=case['evidence']))
        _, expression = arms[-1]
        for name, call in reversed(arms[:-1]):
            expression = '('+receiver+' is '+name+' ? '+call+' : '+expression+')'
        cs.text = expression
        self.evidence.append(dict(instruction=self.ordinal, kind='folded-reaching-receiver-call',
                                  declarations=declarations, receiverTypeIndex=cs.v.source_type_index))

    def call_result(self, st, cs):
        """Call result: frame values, components, dropped results, void and pushed values."""
        out, row, stack = st.out, st.row, st.stack
        adapter, field_result_index, target, text, values = cs.adapter, cs.field_result_index, cs.target, cs.text, cs.values
        ret=target['result']
        if self.object_abi and ret.get('frameValueBytes'):
            at = self.whole_frame_value(stack.pop(),ret,row)
            out.append('greaSlot'+str(at)+' = '+text+';')
            self.frame_written.add(at)
            self.evidence.append(dict(instruction=self.ordinal,kind='frame-aggregate-result',metadataMethodIndex=target['metadataMethodIndex'],
                                 offset=at,bytes=ret['frameValueBytes'],typeDefinitionIndex=ret['typeDefinitionIndex']))
        elif self.object_abi and ret.get('components'):
            address=stack.pop()
            self.write_call_result(out, address, ret, text, 'greaCallResult', target['metadataMethodIndex'],
                                   producer=row)
        elif adapter and adapter['resultDropped']:out.append('_ = '+text+';')
        elif ret['identity']=='void':out.append(text+';')
        else:
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+text+';')
            if (target.get('typeofCall') and values[0].type_token_address is not None
                    and values[0].text.startswith('typeof(') and target['result'].get('type')=='System.Type'):
                self.literal_type_results[temp]=values[0].type_token_address
            if self.object_abi and ret.get('scalarAbiField'):
                f=ret['scalarAbiField'];stack.append(Value(temp+'.@'+f['target'],f['identity'],f['storage'],type=f['type']))
                self.evidence.append(dict(instruction=self.ordinal,kind='scalar-value-call-result',type=ret['type'],fieldIndex=f.get('metadataFieldIndex')))
            else:stack.append(Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),generic_arguments=ret.get('genericArguments'),delegate=ret.get('delegateContract'),reference_key=('result',self.ordinal)))
            if field_result_index is not None:
                self.field_results[field_result_index] = stack.pop()

    def write_call_result(self, out, address, result, text, prefix, method_index, *, producer=None):
        """Materialize the hidden result and bind each registered component at the call site."""
        from .wasm_state_methods import MEMORY

        if address.identity not in ('frame','returnptr') or address.storage != 'pointer' or address.interior is not None:
            raise ValueError('Object IR struct return destination lacks writable scratch proof')
        start = address.constant or 0
        components = sorted(result['components'].items())
        end = 0
        for at, component in components:
            memory = MEMORY.get(component['storage'])
            if not memory or at < end:
                raise ValueError('Object IR struct return components lack disjoint byte ranges')
            end = at + (1 << memory[1])
        if address.identity == 'frame' and (not self.frame or start < 0 or start+end > self.frame['size']):
            raise ValueError('Object IR struct return exceeds its private frame')
        getters = [f['getter'] for _,f in components if 'getter' in f]
        if getters:
            self.dependencies.update(g['method'] for g in getters)
            self.evidence.append(dict(instruction=self.ordinal, kind='struct-result-getters', getters=getters))
        temp = prefix+str(self.ordinal)
        writes = [line for at, component in components
                  for line in self.write_component(address,at,component,temp+'.@'+component['target'],
                                                   producer=producer)]
        out.extend(['var '+temp+' = '+text+';', *writes])
        self.evidence.append(dict(instruction=self.ordinal,kind='struct-result-write',metadataMethodIndex=method_index,
                                  destination=address.identity,offset=start,bytes=end,
                                  componentOffsets=[at for at,_ in components]))
