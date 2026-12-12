"""Runtime helper calls in the state IR instruction loop: allocation, exceptions, memory and type checks.

Mixin of ``wasm_state_ir._Lower``; ``seq`` calls ``call_op`` with its loop state.
"""

from dataclasses import replace

from grea.recovery.code.wasm.source_signatures import array_parts
from grea.recovery.code.wasm.wasm_array_initializers import allocation_initializer, constant_lengths, rectangular_initializer
from grea.recovery.code.wasm.wasm_state_ir_values import ELEMENT_SIZES, OP_CONTINUE, Value, csharp_type
from grea.recovery.code.wasm.wasm_state_methods import MEMORY


class CallHelperOps:
    def require_type_operand(self, value):
        self.dependencies.require_type(value.source_type_index)
        self.dependencies.require_type(value.generic_definition)
        if value.array_element_type:
            self.dependencies.require_descriptor(value.array_element_type)
        for argument in value.generic_arguments or ():
            self.dependencies.require_descriptor(argument)

    def allocation_call(self, st, cs):
        """Class initializer, array, rectangular array and object allocation helpers."""
        fresh_sites, node_index, nodes, out, row, skip_at, stack = st.fresh_sites, st.node_index, st.nodes, st.out, st.row, st.skip_at, st.stack
        if self.class_initializers and cs.key in self.class_initializers:
            c=stack.pop();binding=self.class_initializers[cs.key]
            if c.identity!='type-info'or c.source_type_index not in binding['allowedTypes']:raise ValueError('Class initializer lacks explicitly reviewed source type')
            # IL2CPP inserts this guard; the original C# relies on the
            # runtime's implicit static constructor, so no statement is emitted.
            self.evidence.append(dict(instruction=self.ordinal,kind='class-initialization',typeIndex=c.source_type_index,source=binding['sourceHelper'],implicitInSource=True,proof=binding.get('allowedTypesProof','reviewed-type-list')));return OP_CONTINUE
        if self.allocators and cs.key in self.allocators and self.allocators[cs.key].get('kind')=='array':
            length=stack.pop();c=stack.pop();binding=self.allocators[cs.key]
            base,ranks=array_parts(c.type or '')
            if c.identity!='type-info' or ranks[:1]!=('[]',):raise ValueError('Object IR array allocation lacks a source array type')
            self.require_type_operand(c)
            expression = 'new '+base+'['+self.integer(length)+']'+''.join(ranks[1:])
            initialized_array = allocation_initializer(nodes[node_index+1:node_index+7], base, length.constant,
                self.calls, self.resolve_usage) if len(ranks) == 1 and length.storage == 'i32' else None
            if initialized_array:
                expression, proof = initialized_array
                # Keep local.set; the following read, field token and intrinsic call are folded.
                skip_at[node_index+2] = 5
                self.evidence.append(dict(proof, instruction=self.ordinal))
                self.dependencies.add(proof['metadataMethodIndex'])
            temp='greaArray'+str(self.ordinal);out.append('var '+temp+' = '+expression+';')
            stack.append(Value(temp,'array:'+c.type,'reference',type=c.type,reference_key=self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='array-allocation',type=c.type,source=binding['sourceHelper']));return OP_CONTINUE
        if self.allocators and cs.key in self.allocators and self.allocators[cs.key].get('kind')=='rectangular-array':
            dims=stack.pop();array_class=stack.pop();binding=self.allocators[cs.key]
            base,ranks=array_parts(array_class.type or '')
            rank=array_class.rectangular_rank
            if (array_class.identity!='type-info' or rank is None or not 2<=rank<=32
                    or not ranks or ranks[0]!='['+','*(rank-1)+']'):
                raise ValueError('Object IR rectangular allocation lacks a registered array rank')
            self.require_type_operand(array_class)
            at=dims.constant or 0
            if dims.identity!='frame' or not self.frame or at<0 or at%4 or at+rank*4>self.frame['size']:
                raise ValueError('Object IR rectangular array lengths require a private aligned frame range')
            lengths=['unchecked((int)('+self.read_bits(dims,4*n)+'))' for n in range(rank)]
            expression='new '+base+'['+', '.join(lengths)+']'+''.join(ranks[1:])
            # `new T[a, b] { .. }`: constant lengths, then the array filled from its static field blob.
            known=constant_lengths(nodes[:node_index],self.frame.get('local'),at,rank) if len(ranks)==1 else None
            initialized_array=rectangular_initializer(nodes[node_index+1:node_index+7],base,known,self.calls,self.resolve_usage) if known else None
            if initialized_array:
                expression,proof=initialized_array
                skip_at[node_index+2]=5
                self.evidence.append(dict(proof,instruction=self.ordinal))
                self.dependencies.add(proof['metadataMethodIndex'])
            temp='greaArray'+str(self.ordinal)
            out.append('var '+temp+' = '+expression+';')
            stack.append(Value(temp,'array:'+array_class.type,'reference',type=array_class.type,reference_key=self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='rectangular-array-allocation',type=array_class.type,
                                 rank=rank,frameOffset=at,source=binding['sourceHelper'],runtimeTarget=binding['runtimeTarget']))
            return OP_CONTINUE
        if self.allocators and cs.key in self.allocators:
            c=stack.pop();binding=self.allocators[cs.key]
            if c.identity!='type-info' or not c.type:raise ValueError('Object IR allocation lacks a source type')
            facts=self.allocation_facts(c.source_type_index)if self.allocation_facts and c.source_type_index is not None else None
            if facts is None and self.allocation_facts and c.generic_definition is not None and c.source_type_index is None:
                # Closed generic class: `new D<A>(...)` once its constructor binds by method spec.
                facts=self.allocation_facts(c.generic_definition)
                if facts is None or facts['valueType'] or facts['abstract'] or not facts['generic']:raise ValueError('Object IR generic allocation is not a concrete class')
                # An inlined empty ctor may leave just its MethodSpec load and drop.
                pos = node_index+1
                if pos < len(nodes) and nodes[pos][0] in (0x21, 0x22):
                    pos += 1
                marker = nodes[pos:pos+3]
                if (self.dropped_generic_constructor and self.resolve_usage and len(marker)==3 and marker[0][0]==0x41 and
                        marker[1:]==[(0x28,2,0),(0x1a,)] and any(v['address']==marker[0][1] for v in self.initialized)):
                    proof = self.dropped_generic_constructor(c.generic_definition,c.generic_arguments,self.resolve_usage(marker[0][1]))
                    if proof:
                        self.dependencies.require_construct(proof['metadataMethodIndex'])
                        for argument in c.generic_arguments:
                            self.dependencies.require_descriptor(argument)
                        temp = 'greaObject'+str(self.ordinal)
                        out.append('var '+temp+' = new '+c.type+'();')
                        stack.append(Value(temp,'closed:'+c.type,'reference',type=c.type,generic_definition=c.generic_definition,
                                           generic_arguments=c.generic_arguments,reference_key=self.ordinal))
                        self.dependencies.add(proof['metadataMethodIndex'])
                        self.evidence.append(dict(instruction=self.ordinal,kind='construct-inlined-empty',source=binding['sourceHelper'],
                                             metadataMethodIndex=proof['metadataMethodIndex'],constructor=proof['evidence']))
                        return OP_CONTINUE
                cs.v=Value('greaNew'+str(self.ordinal),'new-object','pending',type=c.type,generic_definition=c.generic_definition,generic_arguments=c.generic_arguments,allocation=dict(instruction=self.ordinal,source=binding['sourceHelper']))
                self.pending_allocations[cs.v.text]=cs.v;self.allocation_scopes[cs.v.text]=tuple(self.labels);stack.append(cs.v);return OP_CONTINUE
            if facts is None:raise ValueError('Object IR allocation of generic instance requires separate lowering')
            if facts['valueType']:raise ValueError('Object IR boxing requires separate lowering')
            if facts['abstract'] or facts['generic']:raise ValueError('Object IR allocation type is not a concrete class')
            trivial=self.trivial_constructor(c.source_type_index)if self.trivial_constructor else None
            inlined=None
            if not trivial and self.constructor_body and node_index+1<len(nodes) and nodes[node_index+1][0]in (0x21,0x22):
                # The parameterless constructor's body was inlined right after the allocation
                # is stored: an exact match (this -> that local) is `new T()`.
                body=self.constructor_body(c.source_type_index)
                if body and body['nodes']:
                    width=len(body['nodes']);segment=nodes[node_index+2:node_index+2+width]
                    if len(segment)==width and self.match_inlined(body['nodes'],segment,nodes[node_index+1][1],{}):
                        inlined=body;skip_at[node_index+2]=width
                    elif nodes[node_index+1][0] == 0x21:
                        begin = self.aliased_fresh_constructor(nodes,node_index+2,nodes[node_index+1][1],body)
                        if begin is not None:
                            inlined=body;skip_at[begin]=width
            if inlined:
                self.dependencies.require_construct(inlined['metadataMethodIndex'])
                temp='greaObject'+str(self.ordinal);out.append('var '+temp+' = new '+c.type+'();')
                stack.append(Value(temp,'owner'if c.source_type_index==self.owner_index else'18:'+str(c.source_type_index),'reference',type=c.type,source_type_index=c.source_type_index,reference_key=self.ordinal))
                self.constructed_types[self.ordinal]=c.source_type_index if c.generic_definition is None else None
                self.dependencies.add(inlined['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='construct-inlined-body',metadataMethodIndex=inlined['metadataMethodIndex'],source=binding['sourceHelper'],constructor=inlined['evidence']));return OP_CONTINUE
            if trivial:
                # The empty parameterless constructor was inlined to nothing.
                self.dependencies.require_construct(trivial['metadataMethodIndex'])
                temp='greaObject'+str(self.ordinal);out.append('var '+temp+' = new '+c.type+'();');self.trivial_built[self.ordinal]=(temp,trivial['metadataMethodIndex'])
                stack.append(Value(temp,trivial['identity'],'reference',type=c.type,source_type_index=c.source_type_index,reference_key=self.ordinal))
                self.constructed_types[self.ordinal]=c.source_type_index if c.generic_definition is None else None
                self.dependencies.add(trivial['metadataMethodIndex']);self.evidence.append(dict(instruction=self.ordinal,kind='construct-inlined-empty',metadataMethodIndex=trivial['metadataMethodIndex'],source=binding['sourceHelper'],constructor=trivial['evidence']));return OP_CONTINUE
            if self.store_constructors and node_index+1<len(nodes) and nodes[node_index+1][0]==0x21:
                from .wasm_store_constructors import match_constructor
                start = node_index+2
                first = fresh = nodes[node_index+1][1]
                if nodes[start:start+1] == [(0x20,first)] and start+1 < len(nodes) and nodes[start+1][0] == 0x21:
                    fresh = nodes[start+1][1]
                    start += 2
                literals = {fact['address'] for fact in self.initialized if fact['usage']['kind'] == 'string-literal'}
                hit = match_constructor(nodes[start:start+192],fresh,self.store_constructors(c.source_type_index),
                                        aliases=(first,),initialized_literals=literals)
                expressions = [[arg] if isinstance(arg,tuple) else arg for arg in hit[1]] if hit else []
                if hit and not any(id(row) in self.choice_reads or id(row) in self.ignored_reads for expr in expressions for row in expr):
                    ctor, _, width = hit
                    self.dependencies.require_construct(ctor['metadataMethodIndex'])
                    # Argument producers are pure. Use their original reaching definitions.
                    site = self.ordinal
                    arguments = []
                    for expr, param in zip(expressions,ctor['parameters']):
                        captured = []
                        lines, _ = self.seq(expr,captured)
                        if len(captured)!=1 or captured[0].storage in ('pending','pointer','metadata'):
                            raise ValueError('Object IR inlined constructor argument is not a managed value')
                        out.extend(lines)
                        arguments.append('('+param['type']+')('+self.cast(captured[0],param)+')')
                    temp = 'greaObject'+str(site)
                    out.append('var '+temp+' = new '+ctor['type']+'('+', '.join(arguments)+');')
                    stack.append(Value(temp,'owner' if c.source_type_index==self.owner_index else '18:'+str(c.source_type_index),
                                       'reference',type=ctor['type'],source_type_index=c.source_type_index,reference_key=site))
                    skip_at[start] = width
                    self.dependencies.add(ctor['metadataMethodIndex'])
                    proof = dict(instruction=site,kind='inlined-constructor-stores',metadataMethodIndex=ctor['metadataMethodIndex'],
                                 allocation=binding['sourceHelper'],constructor=ctor['evidence'],stores=len(ctor['stores']))
                    literal_arguments = [expr[0][1] for expr in expressions
                                         if len(expr) == 2 and expr[0][0] == 0x41 and expr[1] == (0x28, 2, 0)]
                    if literal_arguments:
                        proof['literalArguments'] = literal_arguments
                    self.evidence.append(proof)
                    return OP_CONTINUE
            cs.v=Value('greaNew'+str(self.ordinal),'new-object','pending',type=c.type,source_type_index=c.source_type_index,allocation=dict(instruction=self.ordinal,source=binding['sourceHelper']))
            fresh_sites[cs.v.text]=node_index
            self.pending_allocations[cs.v.text]=cs.v;self.allocation_scopes[cs.v.text]=tuple(self.labels);stack.append(cs.v);return OP_CONTINUE

    def exception_call(self, st, cs):
        """Runtime check lookup; exception construction, guarded float-to-word and raise helpers."""
        node_index, nodes, out, stack = st.node_index, st.nodes, st.out, st.stack
        forced_target = cs.forced_target
        cs.check=self.runtime_check(cs.key)if self.object_abi and self.runtime_check and forced_target is None else None
        if (self.object_abi and not cs.check and not forced_target and cs.key[0]=='direct' and self.exceptions
                and self.exceptions.get('rethrow') and len(stack)==1 and nodes[node_index+1:node_index+2]==[(0x00,)]):
            exc=stack[-1]
            if (isinstance(exc.reference_key,tuple) and exc.reference_key[0]=='caught'
                    and exc.storage=='reference' and exc.interior is None and exc.source_type_index is not None
                    and self.exception_root is not None and self.receiver_compatible and self.receiver_compatible(exc.source_type_index,self.exception_root)):
                proof=self.exceptions['rethrow'](cs.key[1])
                if proof:
                    # The optimizer can put the final rethrow outside the C# catch.
                    # ExceptionDispatchInfo keeps the caught object's stack across that boundary.
                    out.append('System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture('+exc.text+').Throw();')
                    out.append('throw '+exc.text+';')
                    self.evidence.append(dict(instruction=self.ordinal,kind='managed-caught-rethrow',source=proof,
                                         region=exc.reference_key[1],exceptionTypeIndex=exc.source_type_index))
                    stack.clear()
                    st.returned=True
                    st.skip_rows=1
                    return OP_CONTINUE
        if cs.check and cs.check['kind'] == 'guarded-float-to-word':
            number = 'greaNumber'+str(self.ordinal)
            word = 'greaStateValue'+str(self.ordinal)
            single = cs.check['sourceType'] == 'float'
            value = stack.pop()
            out.append('var '+number+' = '+(self.f32(value) if single else self.f64(value))+';')
            suffix = 'f' if single else 'd'
            out.append('int '+word+' = '+number+' < 0 ? ('+number+' > -2147483648'+suffix+
                       ' ? unchecked((int)'+number+') : int.MinValue) : ('+number+' < 4294967296'+suffix+
                       ' ? unchecked((int)(uint)'+number+') : 0);')
            mask = cs.check.get('resultMask')
            if mask is not None:
                out.append(word+' &= '+str(mask)+';')
            stack.append(Value(word, 'i32', 'i32'))
            operation = dict(instruction=self.ordinal, kind=cs.check['kind'], source=cs.check['sourceHelper'])
            if mask is not None:
                operation['resultMask'] = mask
            self.evidence.append(operation)
            return OP_CONTINUE
        if cs.check and cs.check['kind'] == 'raise-exception':
            if len(stack) != 2 or nodes[node_index+1:node_index+2] != [(0x00,)]:
                raise ValueError('Exception helper requires its terminal unreachable instruction')
            exc, context = stack
            if (context.identity != 'method-info' or context.constant != self.source_method or self.source_method is None
                    or exc.storage != 'reference' or exc.source_type_index is None or exc.interior is not None
                    or exc.allocation is not None or self.exception_root is None or not self.receiver_compatible
                    or not self.receiver_compatible(exc.source_type_index, self.exception_root)):
                raise ValueError('Exception helper lacks the original exception type or calling method')
            out.append('throw ' + exc.text + ';')
            self.evidence.append(dict(instruction=self.ordinal, kind='managed-throw', method=self.source_method,
                                 exceptionTypeIndex=exc.source_type_index, source=cs.check['sourceHelper']))
            stack.clear()
            st.returned = True
            st.skip_rows = 1
            return OP_CONTINUE

    def memory_call(self, st, cs):
        """Native array stores, member/frame copies and transfers, field and frame zeroing helpers."""
        node_index, nodes, out, row, skip_at, stack = st.node_index, st.nodes, st.out, st.row, st.skip_at, st.stack
        check, forced_target = cs.check, cs.forced_target
        if (self.array_store_native and not forced_target and not check and len(stack)>=3
                and self.is_array(stack[-3]) and stack[-3].interior is None and stack[-1].identity=='frame'):
            array, index, source = stack[-3:]
            element = self.element_desc(array)
            if element and element['storage']=='struct' and element.get('typeDefinitionIndex') is not None:
                copy = self.array_store_native(cs.key,element['typeDefinitionIndex'])
                if copy:
                    value = self.cast(source,dict(element,frameValueBytes=copy['stride']))
                    index_text = self.integer(index)
                    del stack[-3:]
                    out.append(array.text+'['+index_text+'] = '+value+';')
                    self.evidence.append(dict(instruction=self.ordinal,kind='value-array-element-copy',
                                         typeDefinitionIndex=element['typeDefinitionIndex'],
                                         frameOffset=source.constant or 0,source=copy))
                    return OP_CONTINUE
        if self.member_to_frame and self.frame and not self.partial and not forced_target and not check and len(stack) >= 3:
            copied = self.value_copy_to_frame(st, cs.key)
            if copied:
                return copied
        if (self.member_transfer and not forced_target and not check and len(stack)>=3
                and nodes[node_index+1:node_index+2]==[(0x1a,)]):
            copied = self.value_copy_from_frame(st, cs.key)
            if copied:
                return copied
            dst,src,count=stack[-3:]
            source_param=(src.storage=='struct' and src.interior is None and src.root==-5 and
                          isinstance(src.reference_key,tuple) and src.reference_key[0]=='parameter' and
                          any(p['storage']=='struct' and not p.get('byRef') and not p.get('scalarAbiField') and
                              p['identity']==src.identity and src.text=='@'+p['name'].lstrip('@') for p in self.parameters))
            if (count.identity=='i32' and count.constant is not None and dst.storage=='pointer' and dst.interior is not None
                    and (source_param or src.storage=='pointer' and src.interior is not None) and
                    all(v.source_type_index is not None and v.allocation is None and v.element is None
                        and v.parameter_location is None for v in (dst,src))):
                transfer=self.member_transfer(cs.key,dst.source_type_index,dst.interior,
                                         src.source_type_index,src.interior,count.constant)
                if transfer:
                    setter,getter=transfer['destination'],transfer['source']
                    methods={f['metadataMethodIndex'] for f in (setter,getter) if 'metadataMethodIndex' in f}
                    if self.source_method not in methods:
                        rhs=src.text if source_param else src.text+'.@'+getter['target']
                        out.append(dst.text+'.@'+setter['target']+' = '+rhs+';')
                        self.dependencies.update(methods)
                        del stack[-3:]
                        skip_at[node_index+1]=1
                        self.evidence.append(dict(instruction=self.ordinal,kind='whole-member-copy',**transfer))
                        return OP_CONTINUE
        transfer = self.frame_transfer if cs.key[0]=='direct' else self.frame_transfer_slot
        if (self.object_abi and self.frame and transfer and not forced_target and not check
                and len(stack)>=3 and stack[-3].identity=='frame' and stack[-2].identity=='i32' and stack[-2].constant==0
                and stack[-1].identity=='i32' and stack[-1].constant is not None
                and nodes[node_index+1:node_index+2]==[(0x1a,)]):
            from .wasm_frame_records import zero_word_layout
            start,count=stack[-3].constant or 0,stack[-1].constant
            layout=zero_word_layout(start,count,self.frame['size'],self.frame_slots)
            # Managed cells and padding are cleared by the record rewrite. A
            # second, disjoint scratch range can still use raw word storage.
            if layout is not None and self.frame_records and self.frame_records.touches(start,count):
                layout=None
            transfer_target=cs.key[1] if cs.key[0]=='direct' else cs.key[1:]
            proof=transfer(transfer_target,self.frame['size'],start,None,count) if layout is not None else None
            if proof:
                managed,raw=layout
                out.extend('greaSlot'+str(at)+' = default;' for at in managed)
                out.extend(self.zero_raw_frame_words(raw))
                self.frame_written.update(managed)
                del stack[-3:]
                skip_at[node_index+1]=1
                self.evidence.append(dict(instruction=self.ordinal,kind='source-frame-zero-fill',offset=start,bytes=count,
                                     source=proof,managedSlots=managed,rawWords=raw))
                return OP_CONTINUE
        if (self.object_abi and self.zero_field_range and cs.key[0]=='direct' and not forced_target and not check
                and len(stack)>=3 and stack[-2].identity=='i32' and stack[-2].constant==0
                and stack[-1].identity=='i32' and stack[-1].constant is not None
                and nodes[node_index+1:node_index+2]==[(0x1a,)]):
            address, count = stack[-3], stack[-1].constant
            at = address.interior
            if (address.storage=='pointer' and address.writable_receiver and at is not None and at>=8
                    and address.source_type_index is not None and address.element is None
                    and address.parameter_location is None and address.allocation is None):
                # One native fill over consecutive instance fields: every field in the range is
                # cleared whole, so each becomes its own `field = default`.
                cleared = self.zero_field_range(cs.key[1],address.source_type_index,at,count)
                members = [(offset,(address.members or {}).get(offset),index)
                           for offset,index in cleared['fields']] if cleared else []
                if members and all(
                        member and member.get('metadataFieldIndex')==index and member.get('target')
                        and member.get('declaringTypeIndex')==address.source_type_index
                        and member['storage'] in MEMORY and (member['storage']!='reference' or member.get('identity'))
                        and not any(member.get(flag) for flag in ('sourceExplicitLayout','sourceFieldReadonly',
                                    'readOnly','accessViaSourceSetter','valueSetter'))
                        for _,member,index in members):
                    cs.receiver = replace(address,storage='reference',interior=None)
                    for offset,member,_ in members:
                        _,align,store_op = MEMORY[member['storage']]
                        _,_,cs.target = self.field(cs.receiver,offset,store_op,align,store=True)
                        out.append(cs.target+' = default;')
                    del stack[-3:]
                    skip_at[node_index+1]=1
                    self.evidence.append(dict(instruction=self.ordinal,kind='field-range-zero',offset=at,bytes=count,
                                         metadataFieldIndices=[index for _,_,index in members],
                                         source=cleared['source']))
                    return OP_CONTINUE
        if (self.object_abi and self.frame_zero and not forced_target and not check and len(stack)>=2
                and stack[-1].storage=='i32' and stack[-1].constant is not None):
            address, count = stack[-2], stack[-1].constant
            at = address.interior
            if (address.storage=='pointer' and address.writable_receiver and at is not None
                    and at>=8 and at%4==0 and address.source_type_index is not None
                    and address.element is None and address.parameter_location is None
                    and address.allocation is None):
                member = (address.members or {}).get(at)
                if self.zero_field_range and count > 4:
                    cleared = self.zero_field_range(cs.key, address.source_type_index, at, count, wrapped=True)
                    if cleared and self.clear_member_range(st, address, count, cleared):
                        del stack[-2:]
                        return OP_CONTINUE
                if (count == 4 and member and member['storage']=='reference' and member.get('metadataFieldIndex') is not None
                        and member.get('declaringTypeIndex')==address.source_type_index
                        and not any(member.get(flag) for flag in ('sourceExplicitLayout','sourceFieldReadonly',
                                                 'readOnly','accessViaSourceSetter','valueSetter'))):
                    proof = self.frame_zero(cs.key,at,4)
                    if proof:
                        cs.receiver = replace(address,storage='reference',interior=None)
                        _,_,cs.target = self.field(cs.receiver,at,0x36,2,store=True)
                        out.append(cs.target+' = default;')
                        del stack[-2:]
                        self.evidence.append(dict(instruction=self.ordinal,kind='reference-field-zero',offset=at,bytes=4,
                                             metadataFieldIndex=member['metadataFieldIndex'],source=proof))
                        return OP_CONTINUE
                if self.zero_closed_field and address.source_type_index == self.owner_index and 4 <= count <= 128:
                    proof = self.frame_zero(cs.key,at,count)
                    value_field = self.zero_closed_field(self.owner_index,at,count) if proof else None
                    if value_field:
                        out.append(address.text+'.@'+value_field['target']+' = default;')
                        del stack[-2:]
                        self.evidence.append(dict(instruction=self.ordinal,kind='closed-value-field-zero',offset=at,bytes=count,
                                             source=proof,**value_field))
                        return OP_CONTINUE
        if (self.object_abi and self.frame_zero and not forced_target and not check and len(stack)>=2
                and stack[-2].parameter_location is not None and stack[-2].interior in (None,0)
                and stack[-1].storage=='i32' and stack[-1].constant is not None):
            address,count=stack[-2],stack[-1].constant
            p=address.parameter_location
            if p.descriptor['storage']=='struct' and count==p.descriptor['payloadBytes']:
                proof=self.frame_zero(cs.key,0,count)
                if proof:
                    p.require_writable()
                    out.append(address.text+' = default;')
                    self.frame_written.update(p.write_keys())
                    if self.out_flow:self.out_flow.forward(p,self.out_flow.site)
                    del stack[-2:]
                    self.evidence.append(dict(instruction=self.ordinal,kind='whole-parameter-zero',parameter=p.index,
                                         typeDefinitionIndex=p.descriptor['typeDefinitionIndex'],bytes=count,source=proof))
                    return OP_CONTINUE
        if (self.object_abi and self.frame and self.frame_zero and not forced_target and not check and len(stack) >= 2
                and stack[-2].identity == 'frame' and stack[-1].storage == 'i32' and stack[-1].constant is not None):
            start, count = stack[-2].constant or 0, stack[-1].constant
            proof = self.frame_zero(cs.key, start, count) if 0 < count <= self.frame['size'] - start else None
            if proof:
                if not self.frame_records:
                    raise ValueError('Object IR zero fill needs a proven frame layout')
                if self.lifetime_proof and not self.frame_records.touches(start,count) and start%4==count%4==0:
                    words = range(start,start+count,4)
                    out.extend(self.zero_raw_frame_words(words))
                else:
                    out.extend(self.frame_records.assign(start, count, self.frame_written))
                del stack[-2:]
                self.evidence.append(dict(instruction=self.ordinal, kind='source-frame-zero-fill', offset=start, bytes=count, source=proof))
                return OP_CONTINUE

    def clear_member_range(self, st, address, count, cleared):
        whole = set(cleared['wholeValues'])
        members = [(offset, (address.members or {}).get(offset), index) for offset, index in cleared['fields']]
        if not members or not all(
                member and member.get('metadataFieldIndex') == index and member.get('target')
                and member.get('declaringTypeIndex') == address.source_type_index
                and (member['storage'] == 'struct' if index in whole else member['storage'] in MEMORY)
                and not any(member.get(flag) for flag in ('sourceExplicitLayout', 'sourceFieldReadonly',
                    'readOnly', 'accessViaSourceSetter', 'accessViaSourceGetter', 'valueSetter',
                    'callSetter', 'targetApiAdapter', 'eventBackingField'))
                for _, member, index in members):
            return False
        receiver = replace(address, storage='reference', interior=None)
        for offset, member, index in members:
            if index in whole:
                destination = receiver.text+'.@'+member['target']
            else:
                _, align, store_op = MEMORY[member['storage']]
                _, _, destination = self.field(receiver, offset, store_op, align, store=True)
            st.out.append(destination+' = default;')
        self.evidence.append(dict(instruction=self.ordinal,kind='wrapped-field-range-zero',offset=address.interior,
                                  bytes=count,metadataFieldIndices=[index for _,_,index in members],
                                  wholeValueFields=cleared['wholeValues'],source=cleared['source']))
        return True

    def value_copy_from_frame(self, st, key):
        dst, src, count = st.stack[-3:]
        if (not self.frame_records or self.partial or src.identity != 'frame'
                or dst.storage != 'pointer' or dst.interior is None or dst.source_type_index is None
                or dst.allocation is not None or dst.element is not None or dst.parameter_location is not None
                or count.identity != 'i32' or count.constant is None or count.constant <= 0):
            return None
        at = src.constant or 0
        record = self.frame_records.aggregate_at(at, count.constant)
        if (not record or record[0] != at or at not in self.frame_written
                or self.field_size(record[1]) != count.constant):
            return None
        value_type = record[1].get('typeDefinitionIndex')
        if value_type is None or record[1].get('genericDefinitionIndex') is not None:
            return None
        transfer = self.member_transfer(key, dst.source_type_index, dst.interior, value_type, None, count.constant)
        if not transfer:
            return None
        member = transfer['destination']
        method = member.get('metadataMethodIndex')
        if method is not None:
            if method == self.source_method:
                return None
            self.dependencies.add(method)
        st.out.append(dst.text+'.@'+member['target']+' = greaSlot'+str(at)+';')
        del st.stack[-3:]
        st.skip_at[st.node_index+1] = 1
        self.evidence.append(dict(instruction=self.ordinal, kind='whole-member-copy', frameOffset=at,
                                  **dict(transfer, source=dict(valueTypeIndex=value_type, frameOffset=at))))
        return OP_CONTINUE

    def value_copy_to_frame(self, st, key):
        dst, src, count = st.stack[-3:]
        offset = dst.constant or 0
        if (dst.identity != 'frame' or count.identity != 'i32' or count.constant is None
                or offset < 0 or not 0 < count.constant <= self.frame['size'] - offset
                or src.source_type_index is None or src.allocation is not None or src.element is not None
                or src.parameter_location is not None):
            return None
        parameter = (src.storage == 'struct' and src.interior is None and src.root == -5
                     and isinstance(src.reference_key, tuple) and src.reference_key[0] == 'parameter'
                     and any(p['storage'] == 'struct' and not p.get('byRef') and not p.get('scalarAbiField')
                             and p.get('typeDefinitionIndex') == src.source_type_index and p['identity'] == src.identity
                             and src.text == '@'+p['name'].lstrip('@') for p in self.parameters))
        if not parameter and (src.storage != 'pointer' or src.interior is None):
            return None
        if self.diagnostic and self.frame_hints is None and self.frame_records is None:
            # The independent gap pass cannot give an opaque value a frame cell.
            # Keep the original call gap if the complete, seeded pass failed.
            return None
        transfer = self.member_to_frame(key, offset, src.source_type_index, src.interior, count.constant)
        if not transfer:
            return None
        value, proof = transfer
        accessor = proof['source']
        if 'metadataMethodIndex' in accessor:
            self.dependencies.add(accessor['metadataMethodIndex'])
        at = self.whole_frame_value(dst, value, st.row)
        rhs = src.text if parameter else src.text+'.@'+accessor['target']
        st.out.append('greaSlot'+str(at)+' = '+rhs+';')
        self.frame_written.add(at)
        del st.stack[-3:]
        dropped = st.nodes[st.node_index+1:st.node_index+2] == [(0x1a,)]
        if dropped:
            st.skip_at[st.node_index+1] = 1
        else:
            st.stack.append(dst)
        operation = dict(instruction=self.ordinal, kind='parameter-to-frame-copy' if parameter else 'member-to-frame-copy',
                         offset=at, **proof)
        if not dropped:
            operation['returnsDestination'] = True
        self.evidence.append(operation)
        return OP_CONTINUE

    def save_unboxed_address(self, st, obj, desc, check):
        if not desc or desc.get('components') or desc['storage'] in ('reference', 'bool'):
            return False
        memory = MEMORY.get(desc['storage'])
        name = csharp_type(desc['type'])
        if not memory or not name:
            return False
        if not self.general:
            raise ValueError('Object IR saved unbox address requires reaching definitions')
        definition = st.nodes[st.node_index + 1]
        site = id(definition)
        web = self.webs.get(self.def_web.get(site))
        if not web or set(web['writes']) != {site} or not web['reads']:
            return False
        origin = {web['writes'][site]}
        if any(reaching != origin for reaching in web['reads'].values()):
            return False

        from .wasm_finally_regions import _lists

        loads = {(memory[0], memory[1], 0): desc}
        if desc['identity'] in ('long', 'ulong'):
            # Preserve existing split-word reads of a boxed 64-bit integer.
            word = dict(identity='i32', storage='i32', type='int')
            loads.update({(0x28, 2, 0): word, (0x28, 2, 4): word})
        allowed = tuple(loads)
        reads = {id(row) for rows in _lists(self.all_nodes) for k, row in enumerate(rows[:-1])
                 if row == (0x20, definition[1]) and rows[k+1] in allowed}
        if not web['reads'].keys() <= reads:
            return False

        # Check at the helper call and keep the same box alive. A later load
        # must observe the payload at its own instruction, even across a call.
        temp = 'greaBoxForRead' + str(self.ordinal)
        checked = 'greaUnboxCheck' + str(self.ordinal)
        st.out.extend(['object '+temp+' = '+obj.text+';', 'var '+checked+' = ('+name+')'+temp+';'])
        st.stack.append(Value(temp, 'boxed-value-address', 'reference', type='object',
                              boxed_value=dict(type=name, loads=loads)))
        self.evidence.append(dict(instruction=self.ordinal, kind='unbox-saved-address',
                                  type=name, source=check['sourceHelper']))
        return True

    def type_check_call(self, st, cs):
        """Array store check, box, get-type, isinst, unbox, virtual method lookup and checked casts."""
        node_index, nodes, out, row, skip_at, stack = st.node_index, st.nodes, st.out, st.row, st.skip_at, st.stack
        check = cs.check
        if check and check['kind']=='array-store-check':
            # ArrayElementTypeCheck precedes stelem.ref; C# `a[i] = v` performs it implicitly.
            value=stack.pop();array=stack.pop()
            if not self.is_array(array) or array.interior is not None:raise ValueError('Object IR array store check lacks a source array')
            if not (value.storage=='reference' or value.storage=='i32' and value.constant==0) or value.interior is not None or value.allocation is not None:raise ValueError('Object IR array store check value is not a reference: '+self.describe(value))
            self.evidence.append(dict(instruction=self.ordinal,kind='array-store-check',implicitInSource=True,source=check['sourceHelper']));return OP_CONTINUE
        if check and check['kind']=='box':
            # Reviewed IL2CPP Box(klass, &value): C# `(object)value` for a value type location.
            ptr=stack.pop();klass=stack.pop()
            desc=self.value_descriptor(klass.source_type_index)if self.value_descriptor and klass.identity=='type-info' and klass.source_type_index is not None else None
            if desc is None or desc.get('components') or desc.get('storage')=='struct':raise ValueError('Object IR box type is not a scalar value type')
            self.require_type_operand(klass)
            if ptr.identity=='frame' and self.frame:
                at=ptr.constant or 0;slot=self.frame_slots.get(at)
                size=ELEMENT_SIZES.get(desc['storage'])
                from .wasm_state_frames import immediate_box_operands
                boolean_spill = (desc['storage']=='bool' and st.last_boolean_byte is not None
                    and st.last_boolean_byte[1]==at and immediate_box_operands(nodes,st.last_boolean_byte[0],node_index,self.frame['local'],at))
                if (not boolean_spill and self.frame_hints is not None and size in (1,2) and desc['storage'] in MEMORY and
                        0<=at<=self.frame['size']-size and at%size==0):
                    self.frame_hints.append((at,dict(size=size,alignment=size,fields={0:desc},boxedScalar=True)))
                if at not in self.frame_written:raise ValueError('Object IR boxed frame value is not a typed local')
                if boolean_spill:
                    cs.text='((unchecked((uint)greaSlot'+str(at)+') & 255u) != 0)'
                    self.evidence.append(dict(instruction=self.ordinal,kind='boxed-boolean-frame-byte',offset=at))
                elif slot is None and at in self.frame_used and desc.get('storage')in ('int','uint','enum'):
                    cs.text='unchecked(('+desc['type']+')'+self.read_bits(ptr,0)+')'
                elif slot is None and at in self.frame_used and desc['storage']=='float':
                    cs.text=self.field(ptr,0,0x2a,2)[2]
                elif (desc['storage'] in ('long','ulong','double') and at % 4 == 0
                        and {at,at+4} <= self.frame_written
                        and all(self.integral_frame_word(n) if n in self.frame_slots else n in self.frame_used for n in (at,at+4))):
                    if (slot is not None or at+4 in self.frame_slots) and not {at,at+4} <= self.frame_slots.keys():
                        raise ValueError('Object IR mixed integer box requires bit-preserving frame words')
                    lo,hi=('unchecked((uint)greaSlot'+str(n)+')' if n in self.frame_slots else self.read_bits(ptr,n-at)
                           for n in (at,at+4))
                    bits='((ulong)('+lo+') | ((ulong)('+hi+') << 32))'
                    cs.text=('System.BitConverter.Int64BitsToDouble(unchecked((long)'+bits+'))'
                          if desc['storage']=='double' else 'unchecked(('+desc['type']+')'+bits+')')
                    if slot is not None or at+4 in self.frame_slots:
                        self.evidence.append(dict(instruction=self.ordinal,kind='boxed-frame-words',offset=at,bytes=8,type=desc['type']))
                elif slot is None:raise ValueError('Object IR boxed frame value is not a typed local')
                elif slot['identity']==desc['identity']:cs.text='greaSlot'+str(at)
                elif (slot['storage'],desc['storage']) in (('sbyte','byte'),('byte','sbyte'),('short','ushort'),('ushort','short')):
                    cs.text='unchecked(('+desc['type']+')greaSlot'+str(at)+')'
                    self.evidence.append(dict(instruction=self.ordinal,kind='boxed-frame-scalar-bits',offset=at,
                                             bytes=size,sourceType=slot['type'],targetType=desc['type']))
                elif desc['storage']=='float' and slot['storage'] in ('int','uint') and at%4==0:
                    cs.text='System.BitConverter.Int32BitsToSingle(unchecked((int)greaSlot'+str(at)+'))'
                    self.evidence.append(dict(instruction=self.ordinal,kind='boxed-frame-scalar-bits',offset=at,
                                             bytes=4,sourceType=slot['type'],targetType=desc['type']))
                elif (slot['storage'],desc['storage']) in (('int','uint'),('uint','int'),('long','ulong'),('ulong','long')):
                    cs.text='unchecked(('+desc['type']+')greaSlot'+str(at)+')'
                elif slot['storage']=='enum' and desc['storage'] in ('int','uint') and self.integral_frame_word(at):
                    cs.text='unchecked(('+desc['type']+')greaSlot'+str(at)+')'
                    self.evidence.append(dict(instruction=self.ordinal,kind='boxed-enum-payload-as-primitive',
                                         offset=at,sourceType=slot['type'],targetType=desc['type']))
                elif ((desc.get('enumUnderlying') or desc['storage']=='enum')
                      and slot['identity'] in ('sbyte','byte','short','ushort','int','uint','long','ulong')
                      and ELEMENT_SIZES[slot['storage']] == ELEMENT_SIZES[desc['storage']]):
                    cs.text='unchecked(('+desc['type']+')greaSlot'+str(at)+')'
                else:raise ValueError('Object IR boxed frame value type differs')
            else:cs.text=self.location(ptr,dict(desc,byRef='ref'))
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = (object)'+cs.text+';')
            stack.append(Value(temp,'object','reference',type='object',reference_key=self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='box',type=desc.get('type'),source=check['sourceHelper']));return OP_CONTINUE
        if check and check['kind']=='get-type':
            # Reviewed Object.GetType(): Reflection type object of the instance's class.
            obj=stack.pop()
            if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None or self.system_type_index is None:raise ValueError('Object IR GetType operand is not a managed reference')
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+obj.text+'.GetType();')
            stack.append(Value(temp,'18:'+str(self.system_type_index),'reference',type='System.Type',source_type_index=self.system_type_index,reference_key=self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='get-type',source=check['sourceHelper']));return OP_CONTINUE
        if check and check['kind']=='isinst':
            klass=stack.pop();obj=stack.pop()
            if klass.identity!='type-info' or not klass.type:raise ValueError('Object IR isinst lacks a source type')
            if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None:raise ValueError('Object IR isinst operand is not a managed reference')
            if klass.open_identity:
                # C# only allows `as T` when T is constrained to reference types.
                if klass.open_identity in self.open_unconstrained:raise ValueError('Object IR type test against a type parameter without a reference constraint')
                identity=klass.open_identity
            elif klass.source_type_index is not None:
                facts=self.allocation_facts(klass.source_type_index)if self.allocation_facts else None
                if not facts or facts['valueType']:raise ValueError('Object IR isinst of a value type requires separate lowering')
                identity='owner'if klass.source_type_index==self.owner_index else '18:'+str(klass.source_type_index)
            elif klass.generic_definition is not None and isinstance(klass.generic_arguments,list):
                facts=self.allocation_facts(klass.generic_definition)if self.allocation_facts else None
                if not facts or facts['valueType']:raise ValueError('Object IR isinst of a value type requires separate lowering')
                identity='generic:'+klass.type
            else:raise ValueError('Object IR isinst lacks a source type')
            self.require_type_operand(klass)
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+obj.text+' as '+klass.type+';')
            stack.append(Value(temp,identity,'reference',type=klass.type,source_type_index=klass.source_type_index,generic_definition=klass.generic_definition,generic_arguments=klass.generic_arguments,reference_key=self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='isinst',type=klass.type,source=check['sourceHelper']));return OP_CONTINUE
        if check and check['kind']=='unbox':
            # Unbox yields the address of the boxed value; reading it at once is C# `(T)obj`.
            klass=stack.pop();obj=stack.pop()
            if klass.identity!='type-info' or klass.source_type_index is None or klass.open_identity or not self.value_descriptor:raise ValueError('Object IR unbox lacks a source value type')
            if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None:raise ValueError('Object IR unbox operand is not a managed reference')
            self.require_type_operand(klass)
            desc=self.value_descriptor(klass.source_type_index);memory=MEMORY.get(desc['storage'])if desc and not desc.get('components')else None
            following=tuple(nodes[node_index+1])if node_index+1<len(nodes)else()
            if following[:1] == (0x21,) and self.save_unboxed_address(st, obj, desc, check):
                return OP_CONTINUE
            if not memory or desc['storage']=='reference' or following!=(memory[0],memory[1],0):raise ValueError('Object IR unboxed value is not read at once at its own width')
            name=csharp_type(desc['type'])
            if name is None:raise ValueError('Object IR unbox type is not representable')
            skip_at[node_index+1]=1
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = (('+name+')'+obj.text+');')
            stack.append(Value(temp,desc['identity'],desc['storage'],type=desc.get('type'),source_type_index=desc.get('typeDefinitionIndex')))
            self.evidence.append(dict(instruction=self.ordinal,kind='unbox',type=name,source=check['sourceHelper']));return OP_CONTINUE
        if check and check['kind']=='virtual-method-lookup':
            # ldvirtftn: the MethodInfo of the override `obj` has for a vtable slot; only a delegate may consume it.
            slot=stack.pop();obj=stack.pop()
            if slot.storage!='i32' or slot.constant is None:raise ValueError('Object IR virtual method slot is not constant')
            if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None:raise ValueError('Object IR virtual method receiver is not a managed reference')
            actual=obj.source_type_index
            if actual is None and obj.identity=='owner' and obj.text=='this':actual=self.owner_index
            found=self.virtual_method(actual,slot.constant)if self.virtual_method and actual is not None else None
            if found is None:raise ValueError('Object IR virtual method slot has no unique declaration in the receiver type')
            stack.append(Value('sourceMethodInfo','method-info','metadata',constant=found,virtual_receiver=obj))
            self.evidence.append(dict(instruction=self.ordinal,kind='virtual-method-lookup',slot=slot.constant,metadataMethodIndex=found,source=check['sourceHelper']));return OP_CONTINUE
        if check and check['kind']=='checked-cast':
            # castclass: null and instances pass unchanged, anything else throws InvalidCastException.
            klass=stack.pop();obj=stack.pop()
            if klass.identity!='type-info' or not klass.type:raise ValueError('Object IR cast lacks a source type')
            if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None:raise ValueError('Object IR cast operand is not a managed reference')
            if klass.open_identity:
                if check['exactClass']:raise ValueError('Object IR exact-class cast to an open type parameter')
                identity=klass.open_identity
            elif klass.source_type_index is None and klass.generic_definition is None and array_parts(klass.type)[1][:1]==('[]',):
                # A vector type is a reference type whatever its elements are: `(E[])System.Enum.GetValues(..)`.
                # Comparing classes is not a cast for arrays (element variance), so only the general helper is one.
                if check['exactClass']:raise ValueError('Object IR exact-class cast to an array type')
                identity='array:'+klass.type
            else:
                definition=klass.source_type_index if klass.source_type_index is not None else klass.generic_definition if isinstance(klass.generic_arguments,list)else None
                facts=self.allocation_facts(definition)if self.allocation_facts and definition is not None else None
                if not facts or facts['valueType']:raise ValueError('Object IR cast to a value type requires separate lowering')
                # Comparing the object's class with the target is a cast only when nothing can derive from the target.
                if check['exactClass'] and not facts.get('sealed'):raise ValueError('Object IR exact-class cast to a type that is not sealed')
                identity=('owner'if definition==self.owner_index else '18:'+str(definition))if klass.source_type_index is not None else 'generic:'+klass.type
            if obj.identity==identity and obj.type==klass.type:
                # Already of the target type (the second half of `x as T`): the cast cannot fail.
                stack.append(obj);self.evidence.append(dict(instruction=self.ordinal,kind='checked-cast',type=klass.type,redundant=True,source=check['sourceHelper']));return OP_CONTINUE
            self.require_type_operand(klass)
            temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = (('+klass.type+')'+obj.text+');')
            stack.append(Value(temp,identity,'reference',type=klass.type,source_type_index=klass.source_type_index,generic_definition=klass.generic_definition,generic_arguments=klass.generic_arguments,reference_key=self.ordinal))
            self.evidence.append(dict(instruction=self.ordinal,kind='checked-cast',type=klass.type,source=check['sourceHelper']));return OP_CONTINUE
