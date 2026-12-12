"""Calls in the state IR instruction loop: the call pipeline, callee key, target and arguments.

Mixin of ``wasm_state_ir._Lower``; ``seq`` calls ``call_op`` with its loop state.
"""

import re
from dataclasses import replace

from grea.recovery.code.wasm.wasm_open_context import CONTEXT_CALL
from grea.recovery.code.wasm.wasm_projected_calls import PROJECTED_CALL
from grea.recovery.code.wasm.wasm_state_ir_call_emit import CallEmitOps
from grea.recovery.code.wasm.wasm_state_ir_call_helpers import CallHelperOps
from grea.recovery.code.wasm.wasm_state_ir_values import ELEMENT_SIZES, OP_CONTINUE, OP_UNHANDLED, Value, csharp_type
from grea.recovery.code.wasm.wasm_state_methods import MEMORY


class _CallState:
    """Names one call instruction passes between its phases (the former locals of the call branch)."""
    __slots__ = (
        'adapter', 'check', 'field_result_index', 'forced_target', 'itf', 'key', 'method_info_note', 'ps',
        'receiver', 'target', 'text', 'v', 'values', 'wanted',
    )


class CallOps(CallHelperOps, CallEmitOps):
    def call_op(self, st):
        """Lower one instruction of `st.row` when a branch here applies; OP_UNHANDLED otherwise."""
        op = st.op
        if op in (0x10,0x11,self.INLINED_INTERFACE,PROJECTED_CALL) or self.open_context and op == CONTEXT_CALL:
            cs = _CallState()
            method_index = 3 if op == 0x11 else 2
            selected_method = (len(st.stack) >= method_index
                               and st.stack[-method_index].identity == 'selected-method-info')
            helpers = () if selected_method else (
                self.allocation_call, self.exception_call, self.memory_call, self.type_check_call)
            for phase in (self.call_key, *helpers,
                          self.call_target,
                          self.call_arguments,
                          self.call_receiver,
                          self.call_expression,
                          self.call_result):
                flow = phase(st, cs)
                if flow is not None:
                    return flow
        else:
            return OP_UNHANDLED

    def call_key(self, st, cs):
        """Callee key from the call form: projected, inlined interface, context, indirect (rgctx or table slot) or
        direct; runtime helper aliases resolved."""
        args, node_index, nodes, op, out, row, stack = st.args, st.node_index, st.nodes, st.op, st.out, st.row, st.stack
        cs.forced_target=None
        cs.field_result_index=None
        if op == PROJECTED_CALL:
            proof = self.projected_calls[args[0]]
            cs.forced_target = proof['target']
            cs.key = ('projected-context', cs.forced_target['metadataMethodIndex'], 0)
            self.evidence.append(dict(instruction=self.ordinal, kind='inlined-generic-field-forwarder',
                                 metadataMethodIndex=cs.forced_target['metadataMethodIndex'], **proof['evidence']))
        elif op == self.INLINED_INTERFACE:
            cs.forced_target = self.interface_calls[args[0]]
            cs.key = ('inlined-interface',args[0],0)
        elif op == CONTEXT_CALL:
            cs.forced_target = self.open_context.calls[args[0]]
            cs.key = ('context',args[0],0)
        elif op==0x11:
            slot=stack.pop()
            if self.object_abi and slot.rgctx:
                # The caller inlined generic method M, whose shared body only forwards to
                # RGCTX entry k of M's class. Proven forwarding makes this a call to M.
                if slot.rgctx[0] not in ('pointer','method-pointer') or args[1]!=0 or not self.rgctx_call or not self.call_signatures or args[0]not in self.call_signatures:raise ValueError('Object IR RGCTX call shape is unproved')
                _,usage,at=slot.rgctx;n=len(self.call_signatures[args[0]]['params'])-1
                info=stack.pop()
                from_method = slot.rgctx[0]=='method-pointer'
                entry = 'method-entry' if from_method else 'entry'
                if info.rgctx!=(entry,usage,at) or len(stack)<n:raise ValueError('Object IR RGCTX call MethodInfo differs')
                cs.values=[stack.pop()for _ in range(n)][::-1]
                bound=self.rgctx_call(usage,at,n,self.call_signatures[args[0]],method_context=True) if from_method else self.rgctx_call(usage,at,n,self.call_signatures[args[0]])
                if bound.get('receiverField'):
                    from .wasm_context_callees import receiver_field_site
                    cs.field_result_index=receiver_field_site(nodes,node_index,at,bound['receiverField'],self.frame,self.resolve_usage)
                tail=bound.get('tail')or[]
                if tail:
                    following=[tuple(r)for r in nodes[node_index+1:node_index+1+len(tail)]]
                    if following!=[tuple(r)for r in tail]:raise ValueError('Object IR RGCTX caller lacks the inlined result tail')
                    st.skip_rows+=len(tail)
                mapped={}
                for cs.v,(kind,item) in zip(cs.values,bound['pushes']):
                    if kind=='const':
                        if cs.v.storage!='i32' or cs.v.constant!=item:raise ValueError('Object IR RGCTX forwarded constant differs')
                    elif item in mapped and mapped[item]is not cs.v:raise ValueError('Object IR RGCTX forwarded parameter differs')
                    else:mapped[item]=cs.v
                dispatch_ordinal=self.ordinal
                stores=bound.get('receiverStores')
                if stores:
                    from .wasm_context_callees import store_arguments_at
                    # These original loads are pure WASM local reads or literals. Use the
                    # ordinary SSA reads, including joins, to supply the public wrapper.
                    argument_reads=store_arguments_at(nodes,node_index,at,n,stores)
                    live_frame=self.frame_written.copy()
                    try:
                        for parameter,read in argument_reads:
                            loaded=[]
                            lines,_=self.seq([read],loaded)
                            if len(loaded)!=1 or loaded[0].storage in ('pending','pointer','metadata') or loaded[0].interior is not None:
                                raise ValueError('Object IR generic post-call store lacks a managed argument')
                            out.extend(lines)
                            mapped[parameter]=loaded[0]
                    finally:
                        self.frame_written=live_frame
                        if self.out_flow:self.out_flow.site=row
                    st.skip_rows+=3*len(stores)
                    for parameter in bound['evidence'].get('unusedReferenceParameters', ()):
                        desc=bound['target']['parameters'][parameter-1]
                        name=csharp_type(desc['type'])
                        if not name:raise ValueError('Object IR omitted reference lacks a source type')
                        mapped[parameter]=Value('('+name+')null', desc['identity'], 'reference', type=desc['type'])
                if sorted(mapped)!=list(range(bound['parameters'])):raise ValueError('Object IR RGCTX forwarding does not cover the inlined parameters')
                stack.extend(mapped[i]for i in range(bound['parameters']))
                # A context callee receives its own MethodInfo: the slot's closed specification.
                called=bound.get('calleeUsage')or usage
                stack.append(Value('sourceMethodInfo','method-info','metadata',constant=called['metadataMethodIndex'],method_usage=called))
                if bound.get('calleeUsage'):self.evidence.append(dict(instruction=self.ordinal,kind='inlined-generic-context-callee',metadataMethodIndex=usage['metadataMethodIndex'],rgctxOffset=at,callee=bound['evidence']))
                else:self.evidence.append(dict(instruction=dispatch_ordinal,kind='inlined-generic-store-forwarder' if stores else 'inlined-generic-getter' if cs.field_result_index is not None else 'inlined-generic-forwarder',metadataMethodIndex=usage['metadataMethodIndex'],rgctxOffset=at,forwarder=bound['evidence']))
                cs.forced_target=bound['target'];cs.key=('rgctx',usage['metadataMethodIndex'],at)
            elif self.object_abi and slot.dispatch:
                target_receiver=slot.dispatch['receiver'];contract=target_receiver.delegate;info=stack.pop();invoke_parameters=contract.get('parameters',[]);invoke_values=[stack.pop()for _ in invoke_parameters][::-1];cs.receiver=stack.pop()
                if target_receiver.reference_key is None or args[1]!=0 or slot.dispatch['offset']!=12 or not info.dispatch or not cs.receiver.dispatch or info.dispatch['offset']!=20 or cs.receiver.dispatch['offset']!=32 or any(v.dispatch['receiver'].reference_key!=target_receiver.reference_key for v in (info,cs.receiver)):
                    raise ValueError('Object IR delegate dispatch receiver or layout differs')
                from grea.recovery.code.wasm.wasm_value_abi import wasm_type
                ret=contract['result'];hidden_call=bool(ret.get('components'));expected=dict(params=([0x7f]if hidden_call else[])+[0x7f]+[wasm_type(p)for p in invoke_parameters]+[0x7f],results=[]if hidden_call or ret['identity']=='void'else[wasm_type(ret)])
                if not self.call_signatures or self.call_signatures.get(args[0])!=expected:raise ValueError('Object IR delegate invocation ABI differs')
                address=stack.pop()if hidden_call else None;cs.text=cs.receiver.dispatch['receiver'].text+'('+', '.join(self.cast(v,p)for v,p in zip(invoke_values,invoke_parameters))+')'
                if ret['identity']=='void':out.append(cs.text+';')
                elif hidden_call:
                    self.write_call_result(out,address,ret,cs.text,'greaDelegateResult',contract['metadataMethodIndex'])
                else:
                    temp='greaDelegateResult'+str(self.ordinal);out.append('var '+temp+' = '+cs.text+';')
                    if ret.get('scalarAbiField'):
                        f=ret['scalarAbiField'];stack.append(Value(temp+'.@'+f['target'],f['identity'],f['storage'],type=f['type']))
                    else:stack.append(Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),generic_arguments=ret.get('genericArguments'),delegate=ret.get('delegateContract'),reference_key=('result',self.ordinal)))
                self.evidence.append(dict(instruction=self.ordinal,kind='delegate-invoke',metadataMethodIndex=contract['metadataMethodIndex'],typeDefinitionIndex=contract['typeDefinitionIndex'],layout=contract['layout']))
                self.dependencies.add(contract['metadataMethodIndex']);return OP_CONTINUE
            elif slot.constant is None or args[1]!=0:raise ValueError('State IR indirect call requires a proved constant table slot')
            if cs.forced_target is None:cs.key=('indirect',slot.constant,args[0])
        else:cs.key=('direct',args[0],0)
        if (self.runtime_helper_alias and cs.forced_target is None and cs.key[0] == 'indirect'
                and cs.key not in (self.allocators or {}) and cs.key not in (self.class_initializers or {})
                and any(v.identity == 'type-info' for v in stack[-3:])):
            alias = self.runtime_helper_alias(cs.key)
            if alias:
                canonical, chain = alias
                self.evidence.append(dict(instruction=self.ordinal,kind='runtime-helper-alias',slot=cs.key[1],
                                     typeIndex=cs.key[2],forwarders=chain))
                cs.key = canonical

    def call_target(self, st, cs):
        """Source target of an ordinary call: forced, generic interface, virtual or interface dispatch, generic
        method or direct; adapters and folded candidates."""
        stack = st.stack
        selected_method = stack[-2] if len(stack) >= 2 and stack[-2].identity == 'selected-method-info' else None
        forced_target = cs.forced_target
        info=self.invoker(cs.key)if self.object_abi and self.invoker and forced_target is None else None
        if selected_method is not None and (info or forced_target is not None):
            raise ValueError('Selected MethodInfo must bind the delegate method argument')
        if forced_target is not None:cs.target=forced_target
        elif info and info['kind']=='generic-interface':
            # The native invoker takes the closed MethodInfo first.
            # The final dispatch receives the original receiver and
            # arguments, followed by the inflated MethodInfo.
            count=len(info['signature']['params'])
            if len(stack)<count or not self.virtual_target or stack[-count].identity!='method-info':
                raise ValueError('Generic interface call lacks a registered MethodSpec operand')
            cs.target=self.virtual_target(info,method_usage=stack.pop(-count).method_usage)
        elif info:
            # IL2CPP VirtActionInvoker/InterfaceFuncInvoker: (sret?, slot, [itf,] obj, args...).
            n=len(info['arguments']);operands=n+(3 if info['kind']=='interface'else 2)+int(info['structReturn'])
            literals = info.get('constantArguments', ())
            if literals:
                if len(stack) < operands-len(literals)-int('fixedSlot' in info):
                    raise ValueError('Object IR virtual call operands are unbound')
                first = len(stack) - (n-len(literals))
                for literal in literals:
                    number = literal['value']
                    if literal['wasmType'] == 0x7f:
                        value = Value(str(number), 'i32', 'i32', constant=number)
                    else:
                        bits = number & 0xffffffffffffffff
                        value = Value(str(bits)+'UL', 'i64', 'i64', constant=bits)
                    stack.insert(first+literal['parameter'], value)
            if 'fixedSlot'in info:
                if info['kind']!='interface' or type(info['fixedSlot'])is not int or not 0<=info['fixedSlot']<65535:raise ValueError('Object IR fixed interface slot is invalid')
                if len(stack)<operands-1:raise ValueError('Object IR virtual call operands are unbound')
                # All source operands have already been evaluated.
                # Reinsert the proven literal before itf/obj/args;
                # a struct result location stays before the slot.
                stack.insert(len(stack)-n-2,Value(str(info['fixedSlot']),'i32','i32',constant=info['fixedSlot']))
            if len(stack)<operands or not self.virtual_target:raise ValueError('Object IR virtual call operands are unbound')
            obj=stack[-1-n]
            if info['kind']=='interface':
                cs.itf,slot=stack[-2-n],stack[-3-n]
                closed_interface=cs.itf.identity=='type-info' and cs.itf.source_type_index is None and cs.itf.generic_definition is not None and isinstance(cs.itf.generic_arguments,list) and bool(cs.itf.generic_arguments)
                if cs.itf.identity!='type-info' or cs.itf.source_type_index is None and not closed_interface:raise ValueError('Object IR interface call lacks source interface type')
                dispatch_type=cs.itf.generic_definition if closed_interface else cs.itf.source_type_index
            else:
                slot=stack[-2-n];dispatch_type=obj.source_type_index;closed_interface=False
                # STRING and OBJECT can occur in signatures as element kinds, without a TypeDef index.
                if (dispatch_type is None and obj.storage=='reference' and obj.type in ('string','object')
                        and obj.interior is None and obj.allocation is None and self.primitive_types):
                    dispatch_type = self.primitive_types.get(obj.type)
                    if dispatch_type is not None:
                        stack[-1-n] = replace(obj,source_type_index=dispatch_type)
            if slot.storage!='i32' or slot.constant is None:raise ValueError('Object IR virtual call slot is not constant')
            if dispatch_type is None:raise ValueError('Object IR virtual call receiver lacks a source type: '+self.describe(obj))
            if (info['kind']=='virtual' and getattr(self.open_context,'bind_virtual',None) and obj.identity=='owner'
                    and obj.text=='this' and dispatch_type==self.owner_index):
                cs.target=self.open_context.bind_virtual(info,slot.constant)
            else:
                cs.target=self.virtual_target(info,dispatch_type,slot.constant,cs.itf.generic_arguments)if closed_interface else self.virtual_target(info,dispatch_type,slot.constant)
            if 'fixedSlot'in info:self.evidence.append(dict(instruction=self.ordinal,kind='fixed-interface-slot',slot=slot.constant,metadataMethodIndex=cs.target['metadataMethodIndex'],source=info['evidence']))
            if info.get('argumentCopies'):self.evidence.append(dict(instruction=self.ordinal,kind='invoker-value-argument-copy',metadataMethodIndex=cs.target['metadataMethodIndex'],parameters=info['argumentCopies'],source=info['evidence']))
            if literals:
                self.evidence.append(dict(instruction=self.ordinal, kind='invoker-constant-arguments',
                                     metadataMethodIndex=cs.target['metadataMethodIndex'],
                                     parameters=literals, source=info['evidence']))
        elif self.generic_calls and stack and stack[-1].identity=='method-info' and stack[-1].method_usage:
            usage=stack[-1].method_usage
            cs.target=self.generic_calls(cs.key,usage)
            if type(usage.get('address')) is int and cs.target:
                cs.target=dict(cs.target,evidence=dict(cs.target['evidence'],methodInfoAddress=usage['address'],
                                                 methodSpecIndex=usage['methodSpecIndex']))
        else:
            cs.target=None
            fresh=[x for x in stack if x.storage=='pending' and (x.generic_definition is not None and isinstance(x.generic_arguments,list) or x.source_type_index is not None)]
            if self.object_abi and self.generic_constructor and fresh:
                # Constructor with a NULL MethodInfo or no dump RVA (delegates): bind by the fresh object's type.
                x=fresh[-1]
                try:cs.target=self.generic_constructor(cs.key,x.generic_definition,x.generic_arguments)if x.generic_definition is not None else self.generic_constructor(cs.key,x.source_type_index,None)
                except ValueError:cs.target=None
                if cs.target and cs.target.get('delegateConstructor'):
                    count=len(cs.target['callAdapter']['inputSignature']['params'])if cs.target.get('callAdapter')else 4
                    if not (len(stack)>=count and stack[-count] is x):cs.target=None
            if cs.target is None:cs.target=self.calls(cs.key) if callable(self.calls) else self.calls.get(cs.key)
        if cs.target is None:raise ValueError('State IR call target is not uniquely bound to source metadata')
        if (bind := cs.target.get('tableConstructor')) and (constructor := self.select_table_constructor(bind, stack)):
            cs.target = constructor
            self.evidence.append(dict(instruction=self.ordinal, kind='unregistered-table-constructor',
                                      metadataMethodIndex=constructor['metadataMethodIndex'],
                                      source=constructor['evidence']))
        cs.adapter=cs.target.get('callAdapter')
        if cs.target.get('arrayInitializer'):
            raise ValueError('RuntimeHelpers.InitializeArray requires a proven fresh array and matching field data')
        if cs.adapter:
            n=len(cs.adapter['inputSignature']['params'])
            if len(stack)<n:raise ValueError('Object IR call adapter input stack differs')
            operands=stack[len(stack)-n:]if n else[];expanded=[]
            for a in cs.adapter['arguments']:
                if 'parameter'in a:expanded.append(operands[a['parameter']])
                elif a['wasmType']==0x7f:expanded.append(Value(str(a['constant']),'i32','i32',constant=a['constant']))
                else:expanded.append(Value(str(a['constant']&0xffffffffffffffff)+'UL','i64','i64',constant=a['constant']&0xffffffffffffffff))
            if n:del stack[-n:]
            stack.extend(expanded)
        if cs.target.get('foldedLazy') or cs.target.get('foldedCandidates'):
            folded = cs.target
            try:
                candidates = self.prefilter_folded(folded, stack) if folded.get('foldedLazy') else folded['foldedCandidates']
                cs.target = self.choose_folded(candidates, stack, folded.get('equivalentStaticInitialization', False),
                                               direct_function=cs.key[1] if cs.key[0]=='direct' and not cs.adapter else None)
            except ValueError as error:
                if cs.adapter or 'callee function shared by several methods' not in str(error):
                    raise
                cs.target = self.folded_reaching_receiver(folded, stack)
                if cs.target is None:
                    raise
        if selected_method is not None and (
                not cs.target.get('delegateConstructor') or not cs.target.get('constructor')
                or not cs.target.get('methodInfoParameter', True) or cs.target.get('invoker')
                or len(cs.target['parameters']) != 2 or len(stack) < 4 or stack[-2] is not selected_method
                or stack[-1].storage != 'i32' or stack[-1].constant != 0
                or any(value is selected_method for value in stack[:-2])):
            raise ValueError('Selected MethodInfo must bind the delegate method argument')
        if cs.adapter:self.evidence.append(dict(instruction=self.ordinal,kind='source-call-adapter',metadataMethodIndex=cs.target['metadataMethodIndex'],**cs.adapter))
        if cs.target['name'].startswith(('add_','remove_')) and not cs.target.get('eventAccessor'):raise ValueError('Object IR event accessor requires source event identity')
        cs.method_info_note=None

    def call_arguments(self, st, cs):
        """MethodInfo argument and the call arguments taken from the stack."""
        op, stack = st.op, st.stack
        target = cs.target
        if target.get('invoker'):pass
        elif target.get('methodInfoParameter',True):
            info=stack.pop()
            exact=info.identity=='method-info' and info.constant==target['metadataMethodIndex']
            if not (info.storage=='i32' and info.constant==0) and not target.get('methodInfoUnused') and not exact:
                # IL2CPP passes NULL MethodInfo to non-generic definitions; another
                # side-effect-free value there is LLVM's substitution for a dead argument.
                dead = target.get('deadDelegateArgument')
                if (dead and self.static_delegate_matches and len(stack) >= 3 and stack[-3] is info
                        and info.storage=='pending' and stack[-2].storage=='i32' and stack[-2].constant==0
                        and stack[-1].identity=='method-info' and stack[-1].method_usage is None
                        and self.static_delegate_matches(stack[-1].constant, dead['invoke'])):
                    self.evidence.append(dict(instruction=self.ordinal,kind='dead-static-delegate-constructor-argument',
                                         constructor=target['metadataMethodIndex'], slot=dead['slot'],
                                         method=stack[-1].constant, invoke=dead['invoke'],source=target['evidence']))
                elif self.object_abi and not target.get('genericSpecification') and info.storage!='pending' and info.allocation is None:cs.method_info_note='nongeneric-hidden-argument-ignored'
                else:raise ValueError('State IR call MethodInfo differs from bound source definition: '+self.describe(info)+('; generic target'if target.get('genericSpecification')else'')+('; spec of another method'if info.identity=='method-info'else''))
        elif op != CONTEXT_CALL and (not target.get('forwardedCall')or not target['static']):raise ValueError('Missing exact source forwarding proof')
        cs.ps=target['parameters'];cs.values=[stack.pop()for _ in cs.ps][::-1]
        for parameter, native_index in target.get('foldedDeadWordArguments', {}).items():
            p, value = cs.ps[parameter], cs.values[parameter]
            cs.values[parameter] = Value('default('+p['type']+')',p['identity'],p['storage'],
                                         type=p['type'],source_type_index=p.get('typeDefinitionIndex'))
            self.evidence.append(dict(instruction=self.ordinal,kind='unused-word-argument',
                                      metadataMethodIndex=target['metadataMethodIndex'],parameterIndex=parameter,
                                      wasmParameterIndex=native_index,discardedType=value.type,source=target['evidence']))
        for n,(cs.v,p)in enumerate(zip(cs.values,cs.ps)):
            # A bound narrow ref argument supplies its layout even if a
            # different operand of this call still needs type discovery.
            if self.frame_hints is not None and self.frame and cs.v.identity == 'frame' and p.get('byRef'):
                size = ELEMENT_SIZES.get(p['storage'])
                at = cs.v.constant or 0
                if size in (1, 2) and p['storage'] in MEMORY and 0 <= at <= self.frame['size']-size and at % size == 0:
                    cell = {key: value for key, value in p.items() if key != 'byRef'}
                    self.frame_hints.append((at, dict(size=size, alignment=size, fields={0:cell})))
            if self.frame_hints is not None and cs.v.identity=='frame' and p.get('nullableFrameLayout'):
                # The lane copies can be interleaved. Discover every closed argument
                # before the first unchecked argument stops lowering of this call.
                self.aggregate_frame_cell(cs.v.constant or 0,p,p['frameValueBytes'],None)
            native_index = (self.unused_entry_word(target, n, cs.v, p) if op in (0x10, 0x11)
                            and cs.key[0] in ('direct', 'indirect') else None)
            if native_index is not None:
                cs.values[n] = Value('default('+p['type']+')', p['identity'], p['storage'], type=p['type'],
                                     source_type_index=p.get('typeDefinitionIndex'))
                cs.target = dict(cs.target, exactEntryArgumentTypes=True)
                self.evidence.append(dict(instruction=self.ordinal, kind='unused-explicit-entry-word',
                    metadataMethodIndex=target['metadataMethodIndex'], parameterIndex=n, wasmParameterIndex=native_index,
                    discardedIdentity=cs.v.identity, source=target['evidence']))
            elif not self.fits_parameter(cs.v,p)and self.unused_reference_argument(target,n,cs.v,p):
                cs.values[n]=Value('default('+p['type']+')',p['identity'],p['storage'],type=p['type'],source_type_index=p.get('typeDefinitionIndex'))
                hidden_return = bool(target['result'].get('components') or target['result'].get('frameValueBytes'))
                self.evidence.append(dict(instruction=self.ordinal,kind='unused-reference-argument',metadataMethodIndex=target['metadataMethodIndex'],parameterIndex=n,wasmParameterIndex=n+int(not target['static'])+int(hidden_return),discardedType=cs.v.type,discardedIdentity=cs.v.identity,source=target['evidence']))
            elif (self.unused_word_argument and cs.v.storage=='reference' and cs.v.interior is None and cs.v.allocation is None
                  and cs.v.element is None and re.fullmatch(r'@?[A-Za-z_]\w*',cs.v.text) and target['static']
                  and not (target.get('invoker') or target.get('genericSpecification') or target.get('forwardedCall'))
                  and p['storage'] in ('int','uint','char','byte','sbyte','short','ushort','bool','enum') and not p.get('byRef')):
                source_evidence=target['evidence']
                native_index=n+int(bool(target['result'].get('components') or target['result'].get('frameValueBytes')))
                if self.unused_word_argument(source_evidence.get('segmentSha256'),source_evidence.get('functionIndex'),source_evidence.get('sha256'),native_index):
                    cs.values[n]=Value('default('+p['type']+')',p['identity'],p['storage'],type=p['type'],
                                    source_type_index=p.get('typeDefinitionIndex'))
                    self.evidence.append(dict(instruction=self.ordinal,kind='unused-word-argument',metadataMethodIndex=target['metadataMethodIndex'],
                                         parameterIndex=n,wasmParameterIndex=native_index,discardedType=cs.v.type,source=source_evidence))
