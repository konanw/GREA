"""Arithmetic, comparisons, exception and cleanup regions, enumerators, lookup tables, blocks and returns in the state IR instruction loop.

Mixin of ``wasm_state_ir._Lower``; ``seq`` calls the handler with its loop state.
"""

from dataclasses import replace

from grea.recovery.code.wasm.wasm_catch_regions import CAUGHT_EXCEPTION
from grea.recovery.code.wasm.wasm_enclosing_cleanup import CLEANUP_CAPTURE, CLEANUP_RELEASE, CLEANUP_RESET, CLEANUP_RETHROW
from grea.recovery.code.wasm.wasm_enumerator_loops import ENUMERATOR_BEGIN, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE, ENUMERATOR_NEXT
from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION
from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION
from grea.recovery.code.wasm.wasm_location_choices import guarded_reference_address
from grea.recovery.code.wasm.wasm_lookup_tables import LOOKUP_TABLE
from grea.recovery.code.wasm.wasm_selected_field_access import selected_field_address
from grea.recovery.code.wasm.wasm_state_ir_values import FLATTEN_BRANCH_DEPTH, NUMERIC_EXTRA, OP_CONTINUE, Value, _brace_depth, csharp_type


class ControlOps:
    def lookup_expression(self, words, index, table, address):
        import hashlib
        import json

        if words is None:
            raise ValueError('State IR lookup table lies outside the initial static data')
        sparse = words if isinstance(words, dict) else None
        if sparse:
            words = sparse['words']
        proof = dict(address=address, entries=table['count'],
                     sha256=hashlib.sha256(b''.join(w.to_bytes(4, 'little') for w in words)).hexdigest())
        if sparse:
            proof['sparseInitialData'] = sparse['source']
        if table['dereferenced']:
            guarded = {fact['address'] for fact in self.initialized}
            if 'entryLiterals' in table:
                guarded.intersection_update(table['entryLiterals'])
            texts = []
            for slot in words:
                try:
                    usage = self.resolve_usage(slot) if self.resolve_usage and slot in guarded else None
                except ValueError:
                    usage = None
                if not usage or usage['kind'] != 'string-literal':
                    raise ValueError('State IR lookup table entry is not an initialized string literal')
                texts.append(json.dumps(usage['text'], ensure_ascii=True))
            return '(new string[] { '+', '.join(texts)+' })['+index+']', dict(proof, elements='string-literal')
        text = '(new int[] { '+', '.join(str(w-(1<<32) if w>=1<<31 else w) for w in words)+' })['+index+']'
        if table.get('floatElements'):
            return 'System.BitConverter.Int32BitsToSingle('+text+')', dict(proof, elements='f32')
        return text, dict(proof, elements='i32')

    def control_op(self, st):
        """Lower one instruction of `st.row` when a branch here applies; OP_UNHANDLED otherwise."""
        args, component_stores, node_index, nodes, op, out, row, stack = st.args, st.component_stores, st.node_index, st.nodes, st.op, st.out, st.row, st.stack
        if op in (0x7c,0x7d,0x7e,0x83,0x84,0x85,0x86,0x87,0x88) and self.object_abi:
            count=stack.pop();value=stack.pop();a=self.wide(value);b=self.wide(count)
            operator={0x7c:'+',0x7d:'-',0x7e:'*',0x83:'&',0x84:'|',0x85:'^',0x86:'<<',0x87:'>>',0x88:'>>'}[op]
            if op in (0x86,0x87,0x88):b='unchecked((int)('+b+') & 63)'
            if op==0x87:a='unchecked((long)('+a+'))'
            constant=None
            if value.constant is not None and count.constant is not None:
                x,y,mask=value.constant&0xffffffffffffffff,count.constant&0xffffffffffffffff,0xffffffffffffffff
                signed=x-(1<<64)if x>>63 else x
                constant={0x7c:x+y,0x7d:x-y,0x7e:x*y,0x83:x&y,0x84:x|y,0x85:x^y,0x86:x<<(y&63),0x87:signed>>(y&63),0x88:x>>(y&63)}[op]&mask
            stack.append(Value('unchecked((ulong)('+a+' '+operator+' '+b+'))','i64','i64',constant=constant))
        elif op==0x45:stack.append(Value('!('+self.truth(stack.pop())+')','bool','bool'))
        elif op in (0x46,0x47,0x48,0x49,0x4a,0x4b,0x4c,0x4d,0x4e,0x4f):
            b=stack.pop();a=stack.pop();operators={0x46:'==',0x47:'!=',0x48:'<',0x49:'<',0x4a:'>',0x4b:'>',0x4c:'<=',0x4d:'<=',0x4e:'>=',0x4f:'>='}
            if a.identity=='exact-class-word' and b.identity=='type-info' and op==0x46:
                facts=self.allocation_facts(b.source_type_index) if self.allocation_facts and b.source_type_index is not None else None
                if not facts or facts['valueType'] or not csharp_type(b.type or ''):
                    raise ValueError('Object IR exact class select needs a registered reference type')
                stack.pop()
                obj=stack.pop()
                temp='greaStateValue'+str(self.ordinal)
                out.append('var '+temp+' = ((object)'+obj.text+').GetType() == typeof('+b.type+') ? ('+b.type+')(object)'+obj.text+' : null;')
                alias=next((t for t in ('object','string') if (self.primitive_types or {}).get(t)==b.source_type_index),None)
                identity=alias or ('owner' if b.source_type_index==self.owner_index else '18:'+str(b.source_type_index))
                stack.append(Value(temp,identity,'reference',type=alias or b.type,source_type_index=b.source_type_index,reference_key=('result',self.ordinal),
                                   delegate=self.delegate_of(dict(storage='reference',typeDefinitionIndex=b.source_type_index)) if self.delegate_of else None))
                self.evidence.append(dict(instruction=self.ordinal,kind='exact-class-select',objectType=obj.type,type=b.type,
                                     typeDefinitionIndex=b.source_type_index,headerOffset=0))
                st.skip_rows=1
                return OP_CONTINUE
            if a.storage=='reference'or b.storage=='reference':
                if op not in (0x46,0x47):raise ValueError('State IR reference ordering is invalid')
                if a.storage!='reference':a,b=b,a
                if b.storage=='i32'and b.constant==0:bt='null'
                elif b.identity==a.identity:bt=b.text
                elif (self.object_abi and b.storage == 'reference' and
                      all(v.type and v.interior is None and v.element is None and v.allocation is None
                          and not v.identity.startswith(('class-var:','method-var:')) for v in (a,b))):
                    # Both operands are managed objects, even if their static declarations differ.
                    bt=b.text
                    self.evidence.append(dict(instruction=self.ordinal,kind='managed-reference-identity',
                                         leftType=a.type,rightType=b.type))
                else:raise ValueError('State IR reference comparison identities differ')
                text=('!'if op==0x47 else'')+'object.ReferenceEquals('+a.text+', '+bt+')'
            else:
                at,bt=self.integer(a),self.integer(b)
                if op in (0x49,0x4b,0x4d,0x4f):at='unchecked((uint)('+at+'))';bt='unchecked((uint)('+bt+'))'
                text='('+at+' '+operators[op]+' '+bt+')'
            stack.append(Value(text,'bool','bool'))
        elif op in (0x6a,0x6b,0x6c,0x71,0x72,0x73,0x74,0x75,0x76):
            b=stack.pop();a=stack.pop()
            if self.object_abi and self.direct_value_parameters and op == 0x6a and b.constant is not None:
                address = self.value_parameter_member_address(a, b.constant)
                if address is not None:
                    stack.append(address)
                    return OP_CONTINUE
            if self.object_abi and op==0x6a and (a.selected_offsets or b.selected_offsets):
                choice=selected_field_address(self,a,b,nodes[node_index+1:node_index+3])
                if choice is not None:
                    stack.append(choice)
                    return OP_CONTINUE
            if op==0x6a and a.value_parameter is not None and b.scaled:
                from .wasm_field_choices import boolean_component_store
                index,stride=b.scaled
                site=boolean_component_store(nodes,node_index,stride,a.members)
                if site is not None:
                    choice='greaComponentChoice'+str(self.ordinal)
                    out.append('bool '+choice+' = ('+index+' != 0);')
                    stack.append(Value(choice,'selected-parameter-field','pointer'))
                    component_stores[site]=(a,stride)
                    return OP_CONTINUE
            if (self.object_abi and op==0x72 and node_index+1<len(nodes) and nodes[node_index+1][0] in (0x04,0x0d,0x1b,0x45)
                    and all(v.storage=='reference' and v.interior is None and v.allocation is None for v in (a,b))):
                stack.append(Value('('+self.truth(a)+' | '+self.truth(b)+')','bool','bool'))
                self.evidence.append(dict(instruction=self.ordinal,kind='either-reference-nonnull'))
                return OP_CONTINUE
            if (self.object_abi and op == 0x72 and node_index + 1 < len(nodes)
                    and nodes[node_index + 1][0] in (0x04, 0x0d, 0x1b, 0x45)
                    and (a.storage == 'reference' or b.storage == 'reference')
                    and all(v.storage in self.integral_storage + ('reference', 'bool')
                            and v.interior is None and v.allocation is None and v.element is None
                            and v.identity != 'opaque' for v in (a, b))):
                # The original OR is zero exactly when both operands are zero.
                stack.append(Value('(' + self.truth(a) + ' | ' + self.truth(b) + ')', 'bool', 'bool'))
                self.evidence.append(dict(instruction=self.ordinal, kind='mixed-word-zero-test'))
                return OP_CONTINUE
            if self.object_abi and a.rgctx and a.rgctx[0] in ('data','method-data') and op in (0x6a,0x6b) and b.constant is not None:
                stage,usage,at=a.rgctx;stack.append(replace(a,rgctx=(stage,usage,at+(b.constant if op==0x6a else -b.constant))));return OP_CONTINUE
            if self.object_abi and op in (0x6a,0x6b) and a.identity=='frame' and b.constant is not None:
                # `fp - (-64)` is how the compiler writes `fp + 64` when the negative constant encodes shorter.
                offset=(a.constant or 0)+(b.constant if op==0x6a else -b.constant)
                # Discovery can carry byte addresses to a typed by-ref consumer.
                # Emission requires the narrow cell established by the replay.
                if not 0<=offset<self.frame['size'] or offset%4 and offset not in self.frame_slots and self.frame_hints is None:
                    raise ValueError('Object IR scratch address outside frame')
                stack.append(replace(a,constant=offset));return OP_CONTINUE
            if self.object_abi and op==0x6a and a.constant is not None and (self.is_sequence(b)or b.element is not None):a,b=b,a
            if self.object_abi and op in (0x6a,0x6b) and a.element is not None and b.constant is not None:
                # LLVM may add the data header after the scaled index.
                # Keep a symbolic address; only the eventual typed load,
                # store or by-ref use can validate its complete offset.
                offset=(a.interior or 0)+(b.constant if op==0x6a else -b.constant)
                if not 0<=offset<4096:raise ValueError('Object IR array element displacement outside bounded address')
                stack.append(replace(a,interior=offset))
                self.evidence.append(dict(instruction=self.ordinal,kind='array-element-displacement',type=a.type,offset=offset));return OP_CONTINUE
            if self.object_abi and op==0x6a and (self.is_sequence(a) or self.is_sequence(b)):
                array,index=(a,b)if self.is_sequence(a)else(b,a)
                if index.constant is None and index.interior is None and index.element is None and index.storage in self.integral:
                    text,factor=index.scaled or (self.integer(index),1)
                    stack.append(Value(array.text,'element','pointer',writable_receiver=True,type=array.type,interior=array.interior,element=dict(array=replace(array,interior=None),index=text,factor=factor)))
                    self.evidence.append(dict(instruction=self.ordinal,kind='array-element-address',type=array.type,factor=factor,baseOffset=array.interior or 0));return OP_CONTINUE
            if self.object_abi and op in (0x6a,0x6b) and b.constant is not None and a.allocation is None and (a.interior is not None or a.storage=='reference' or a.identity=='static-fields'):
                # IL2CPP takes a field address for its (inlined, no-op) write
                # barrier; LLVM folds the field offset into the base pointer.
                offset=(a.interior or 0)+(b.constant if op==0x6a else -b.constant)
                # A displacement keeps the layout of its managed receiver. Resolve
                # it before the value becomes a pointer, as for a direct field load.
                if (a.storage=='reference' and a.members is None and self.reference_layout
                        and a.source_type_index is not None and not self.is_sequence(a)):
                    a=replace(a,members=self.reference_layout(a.source_type_index),root=-4)
                # Small objects are bounded by 4 KiB; a larger object (a generated message union) is bounded by the
                # registered layout: the address must be exactly one of its fields.
                if not (0<=offset<4096 or offset>=4096 and isinstance(a.members,dict) and offset in a.members):
                    raise ValueError('Object IR interior field address outside object')
                if (self.merged_location_webs and a.storage == 'reference'
                        and guarded_reference_address(self, nodes, node_index)):
                    a = replace(a, location_guarded=True)
                stack.append(replace(a,interior=offset,storage='pointer' if a.storage=='reference' else a.storage,reference_key=None,delegate=None,dispatch=None,writable_receiver=a.writable_receiver or a.storage=='reference'));self.evidence.append(dict(instruction=self.ordinal,kind='field-address',offset=offset));return OP_CONTINUE
            operator={0x6a:'+',0x6b:'-',0x6c:'*',0x71:'&',0x72:'|',0x73:'^',0x74:'<<',0x75:'>>',0x76:'>>'}[op]
            at=self.integer(a)
            if op==0x76:at='unchecked((uint)('+at+'))'
            scaled=None
            if self.object_abi and b.constant is not None and (op==0x74 and 0<=b.constant<4 or op==0x6c and 0<b.constant<=256):scaled=(at,1<<b.constant if op==0x74 else b.constant)
            stack.append(Value('unchecked((int)('+at+' '+operator+' '+self.integer(b)+'))','i32','i32',scaled=scaled))
        elif op in (0x5b,0x5c,0x5d,0x5e,0x5f,0x60,0x92,0x93,0x94,0x95):
            b=stack.pop();a=stack.pop()
            if a.storage!='float' or b.storage!='float':raise ValueError('State IR f32 operands differ')
            operator={0x5b:'==',0x5c:'!=',0x5d:'<',0x5e:'>',0x5f:'<=',0x60:'>=',0x92:'+',0x93:'-',0x94:'*',0x95:'/'}[op]
            storage='bool' if op<0x61 else 'float';temp='greaStateValue'+str(self.ordinal)
            text='('+a.text+' '+operator+' '+b.text+')'
            if storage=='float':
                self.support.add('wasm-float32');text='Grea.Recovery.Numerics.GreaWasmFloat32.'+{0x92:'Add',0x93:'Subtract',0x94:'Multiply',0x95:'Divide'}[op]+'('+a.text+', '+b.text+')'
            out.append('var '+temp+' = '+text+';');stack.append(Value(temp,storage,storage))
        elif op in (0xb2,0xb3):
            v=self.integer(stack.pop())
            if op==0xb3:v='unchecked((uint)('+v+'))'
            self.support.add('wasm-float32');stack.append(Value('Grea.Recovery.Numerics.GreaWasmFloat32.Round((float)('+v+'))','float','float'))
        elif op in (0x8b,0x8c,0x91):
            v=stack.pop()
            if v.storage!='float':raise ValueError('State IR f32 neg operand differs')
            text='(-'+v.text+')' if op==0x8c else 'System.MathF.Sqrt('+v.text+')'if op==0x91 else 'System.BitConverter.Int32BitsToSingle(System.BitConverter.SingleToInt32Bits('+v.text+') & 0x7fffffff)'
            stack.append(Value(text,'float','float'))
        elif op==0x100 and self.object_abi:
            value=self.integer(stack.pop());temp='greaDispatchState'+str(self.ordinal);out.append('int '+temp+' = '+value+';')
            branches=[]
            for index,case in reversed(list(enumerate(args[0]))):branches=[(0x101,temp+' == '+str(index)),(0x04,case,branches)]
            lines,st.returned=self.seq(branches,stack,self.reads(nodes[node_index+1:])|set(st.live_after));out.extend(lines)
            self.evidence.append(dict(instruction=self.ordinal,kind='state-dispatch',cases=len(args[0])))
        elif op==0x101 and self.object_abi:stack.append(Value(args[0],'bool','bool'))
        elif op==EXCEPTION_REGION and self.object_abi:stack.append(Value('try','exception-region','metadata',constant=args[0]))
        elif op==CLEANUP_CAPTURE and self.object_abi:
            region=self.exception_regions[args[0]]
            region['captured']=True
            out.append('greaPendingCleanup'+str(region['pendingCleanup'])+' = greaCaught'+str(args[0])+';')
        elif op in (CLEANUP_RESET,CLEANUP_RELEASE,CLEANUP_RETHROW) and self.object_abi:
            group=str(args[0]);pending='greaPendingCleanup'+group;unwinding='greaUnwinding'+group
            if op==CLEANUP_RESET:
                out.append(pending+' = null;')
            elif op==CLEANUP_RELEASE:
                out.extend(['var '+unwinding+' = '+pending+';',pending+' = null;'])
            else:
                out.append('if ('+unwinding+' != null) global::System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture('+unwinding+').Throw();')
                self.evidence.append(dict(instruction=self.ordinal,kind='shared-exception-cleanup',**self.cleanup_owners[args[0]]))
        elif op==CAUGHT_EXCEPTION and self.object_abi:
            # The object a catch clause caught, named in that clause.
            region=self.exception_regions[args[0]];usage=self.resolve_usage(region['usageAddress'])if self.resolve_usage else None
            caught_name=csharp_type(usage['type'].get('name',''))if usage and usage.get('kind')=='type-info' and not usage['type'].get('arguments')else None
            caught_index=usage['type'].get('typeDefinitionIndex')if caught_name else None
            if caught_index is None:raise ValueError('Exception region catch type is not a plain source class')
            region['captured']=True
            stack.append(Value('greaCaught'+str(args[0]),'owner'if caught_index==self.owner_index else'18:'+str(caught_index),'reference',type=caught_name,source_type_index=caught_index,reference_key=('caught',args[0])))
        elif op==FINALLY_REGION and self.object_abi:
            # The next two blocks are a try body and its finally block; neither is a branch target.
            if not self.general:raise ValueError('Object IR block exit shape is unproved')
            if [block[0] for block in nodes[node_index+1:node_index+3]] != [0x02, 0x02]:
                raise ValueError('Object IR cleanup lost its protected blocks')
            fault=self.finally_regions[args[0]].get('handler')=='fault'
            self.finally_blocks[id(nodes[node_index+1])]='try ';self.finally_blocks[id(nodes[node_index+2])]='catch ' if fault else 'finally '
            self.evidence.append(dict(instruction=self.ordinal,kind='fault-region' if fault else 'finally-region',**self.finally_regions[args[0]]))
        elif op==ENUMERATOR_BEGIN and self.object_abi:
            # `var e = collection.GetEnumerator();`: a value-type enumerator is one local, not frame bytes.
            record=self.enumerator_loops[args[0]];v=stack.pop()
            plan=record.get('contextPlan') or self.enumerator_loop(record,{
                name:self.resolve_usage(record[name])for name in ('getInfo','moveInfo','disposeInfo')if record.get(name)is not None})
            target=plan['target'];wanted=dict(type=target['receiverTypeName'],typeDefinitionIndex=target['receiverTypeIndex'],genericDefinitionIndex=target['receiverTypeIndex'],genericArguments=target['receiverClassArguments'])
            if v.storage!='reference':raise ValueError('Object IR enumerator collection is not a reference: '+self.describe(v))
            exact=bool(v.type)and (v.type==target['receiverTypeName'] or csharp_type(v.type)==target['receiverTypeName'])
            assignable=not exact and v.generic_definition is not None and self.reference_assignable is not None and self.reference_assignable(dict(type=v.type,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments),wanted)
            if not exact and not assignable:raise ValueError('Object IR enumerator collection is not proven to be '+target['receiverTypeName']+': '+self.describe(v))
            name='greaEnumerator'+str(self.ordinal);self.enumerator_locals[args[0]]=(name,plan,self.ordinal,v.dictionary_field if exact else None)
            declaration='var '+name
            if 'sharedCleanup' in record:
                self.shared_enumerator_locals[name]=plan['enumeratorDeclaration']
                declaration=name
            out.append(declaration+' = '+('(('+wanted['type']+')'+v.text+')'if assignable else v.text)+'.GetEnumerator();')
            self.dependencies.add(plan['evidence']['getEnumerator']['metadataMethodIndex'])
            self.evidence.append(dict(instruction=self.ordinal,kind='enumerator-begin',collectionType=target['receiverTypeName'],enumeratorType=plan['enumeratorType'],frameOffset=record['frameOffset'],size=record['size'],resultOffset=record['resultOffset'],source=plan['evidence']['getEnumerator'],
                                 **({'residualResultBuffer':record['residualResultBuffer']} if 'residualResultBuffer' in record else {})))
            if exact and v.dictionary_field is not None:
                self.evidence[-1]['dictionaryField'] = v.dictionary_field
        elif op in (ENUMERATOR_NEXT,ENUMERATOR_CURRENT,ENUMERATOR_DISPOSE) and self.object_abi:
            if args[0]not in self.enumerator_locals:raise ValueError('Object IR enumerator is used outside its local')
            name,plan,begin,dictionary_field=self.enumerator_locals[args[0]]
            if op==ENUMERATOR_DISPOSE:
                out.append(name+'.Dispose();');self.dependencies.add(plan['evidence']['dispose']['metadataMethodIndex'])
                self.evidence.append(dict(instruction=self.ordinal,kind='enumerator-dispose',source=plan['evidence']['dispose']))
            elif op==ENUMERATOR_NEXT:
                temp='greaStateValue'+str(self.ordinal);out.append('var '+temp+' = '+name+'.MoveNext();');stack.append(Value(temp,'bool','bool',type='bool'))
                call=plan['evidence']['moveNext'][args[1]];self.dependencies.add(call['metadataMethodIndex'])
                self.evidence.append(dict(instruction=self.ordinal,kind='enumerator-move-next',source=call))
            else:
                f=plan['current'][args[1]];temp='greaStateValue'+str(self.ordinal);member=name+'.@'+f['target']
                if f.get('readFloatBits'):
                    member='System.BitConverter.SingleToInt32Bits('+member+')'
                elif f.get('wideWord'):
                    # One half of a 64-bit member: the member shifted and truncated.
                    shift=f['wideWord']['shift']
                    if shift not in (0,32) or f['wideWord']['storage'] not in ('long','ulong') or f['type'] not in ('int','uint'):
                        raise ValueError('Object IR enumerator: unsupported word of a wide member')
                    member='unchecked(('+f['type']+')('+member+(' >> '+str(shift) if shift else '')+'))'
                out.append('var '+temp+' = '+member+';')
                stack.append(Value(temp,f['identity'],f['storage'],type=f.get('type'),source_type_index=f.get('typeDefinitionIndex'),generic_definition=f.get('genericDefinitionIndex'),generic_arguments=f.get('genericArguments'),delegate=f.get('delegateContract'),reference_key=('result',self.ordinal)))
                self.dependencies.add(f['inlinedAccessor']['metadataMethodIndex'])
                self.evidence.append(dict(instruction=self.ordinal,kind='enumerator-current',member=f['target'],source=f['inlinedAccessor'],
                                     **({'readFloatBits':True} if f.get('readFloatBits') else {}),
                                     **({'wideWord':f['wideWord']} if f.get('wideWord') else {})))
                if dictionary_field is not None and f['target'] == 'Current.@Value' and f['storage'] == 'reference':
                    self.evidence[-1]['enumeratorInstruction'] = begin
                    self.dictionary_elements.add(self.ordinal)
        elif op==LOOKUP_TABLE:
            # A dense switch compiled to a constant table: the bounds test is the enclosing `if`.
            table=self.lookup_tables[args[0]]
            alternate=table.get('alternateAddress')
            predicate=self.truth(stack.pop()) if alternate is not None else None
            value=stack.pop()
            index=self.integer(value)
            if table.get('scaledIndex'):
                index='('+index+' >> 2)'
            address,count=table['address'],table['count']
            words=self.static_words(address,count)
            if (words is None and alternate is None and self.lookup_call
                    and not (table['dereferenced'] or table.get('floatElements') or table.get('scaledIndex'))):
                reader=self.lookup_call(address,count)
                if reader:
                    temp='greaStateValue'+str(self.ordinal)
                    dependency=reader['metadataMethodIndex']
                    forwarder=reader.get('lookupReaderForwarder')
                    if forwarder:
                        self.lookup_readers[dependency]=forwarder
                        call='global::'+forwarder['qualifiedName']+'.Read('+index+')'
                    else:
                        argument=self.cast(value,reader['parameters'][0])
                        call='global::'+reader['owner']+'.@'+reader['name']+'('+argument+')'
                    out.append('int '+temp+' = unchecked((int)'+call+');')
                    stack.append(Value(temp,'i32','i32'))
                    self.dependencies.add(dependency)
                    self.evidence.append(dict(instruction=self.ordinal,kind='lookup-table-call',metadataMethodIndex=dependency,
                                         address=address,entries=count,source=reader['evidence']))
                    return OP_CONTINUE
            text,proof=self.lookup_expression(words,index,table,address)
            if alternate is not None:
                other,proof['alternate']=self.lookup_expression(self.static_words(alternate,count),index,table,alternate)
                text='('+predicate+') ? '+text+' : '+other
            temp='greaStateValue'+str(self.ordinal)
            out.append('var '+temp+' = '+text+';')
            if table['dereferenced']:
                stack.append(Value(temp,'string','reference',type='string'))
            elif table.get('floatElements'):
                stack.append(Value(temp,'float','float'))
            else:
                stack.append(Value(temp,'i32','i32'))
            self.evidence.append(dict(instruction=self.ordinal,kind='lookup-table',**proof))
        elif self.general and op in (0x02,0x03):
            if stack:raise ValueError('Object IR block entry carries operand values')
            name=('greaBlock'if op==0x02 else'greaLoop')+str(self.ordinal);self.labels.append((op,name))
            first_child='greaBlock'+str(self.ordinal+1) if args[0] and args[0][0][0]==0x02 else None
            inner,inner_returned=self.seq(args[0],[],st.live_after|self.reads(nodes[node_index+1:]));self.labels.pop()
            if op==0x03:out.append(name+'_start: ;')
            region_part=self.finally_blocks.pop(id(row),'')
            if region_part=='catch ':inner.append('throw;')
            # Adjacent br_table label blocks put each case's locals in its own
            # lexical scope. Emit these scopes side by side. Keeping their
            # original nesting can overflow Roslyn's binding stack.
            if not region_part and name in self.wide_case_labels:
                if first_child in self.plain_case_ends:
                    split=inner.index(first_child+'_end: ;')+1
                    out.extend(inner[:split]);inner=inner[split:]
                self.plain_case_ends.add(name)
            out.append(region_part+'{\n'+'\n'.join(inner)+'\n}')
            if op==0x02 and name in self.targets_hit:
                out.append(name+'_end: ;')
                self.merge_branch_writes(name,not inner_returned)
            st.returned=inner_returned and not(op==0x02 and name in self.targets_hit);self.evidence.append(dict(instruction=self.ordinal,kind='block'if op==0x02 else'loop'))
            # A try block that is only left by jumps does not fall through, but its finally block still follows.
            if region_part=='try 'and st.returned:st.returned=False;st.left_by_jump=True
            elif region_part in ('finally ','catch ') and st.left_by_jump:st.returned=True;st.left_by_jump=False
        elif self.general and op in (0x0c,0x0d,0x0e):
            if op==0x0d:condition=self.truth(stack.pop())
            elif op==0x0e:selector=self.integer(stack.pop())
            if stack:raise ValueError('Object IR branch carries operand values')
            if op==0x0e:
                depths=set(args[0])|{args[1]}
                case_labels={self.labels[-1-d][1] for d in depths if 0<=d<len(self.labels) and self.labels[-1-d][0]==0x02}
                if len(case_labels)>=FLATTEN_BRANCH_DEPTH:self.wide_case_labels.update(case_labels)
                cases=['case '+str(i)+': '+self.jump(d)for i,d in enumerate(args[0])]
                out.append('switch ('+selector+') {\n'+'\n'.join(cases)+'\ndefault: '+self.jump(args[1])+'\n}');st.returned=True
            elif op==0x0d:out.append('if ('+condition+') '+self.jump(args[0]))
            else:out.append(self.jump(args[0]));st.returned=True
            self.evidence.append(dict(instruction=self.ordinal,kind={0x0c:'jump',0x0d:'conditional-jump',0x0e:'jump-table'}[op]))
        elif op==0x04:
            branch_ordinal=self.ordinal
            tested=stack.pop();region=None
            if tested.identity=='exception-region':
                # First arm: the protected call. Second arm: its handler, entered with the state before the call.
                region=self.exception_regions[tested.constant]
                usage=self.resolve_usage(region['usageAddress'])if self.resolve_usage and 'usageAddress' in region else None
                caught='global::System.Exception' if 'pendingCleanup' in region else (
                    csharp_type(usage['type'].get('name',''))if usage and usage.get('kind')=='type-info' and not usage['type'].get('arguments')else None)
                if not caught:raise ValueError('Exception region catch type is not a plain source class')
                condition=None
            else:condition=self.truth(tested)
            live=self.reads(nodes[node_index+1:])|set(st.live_after)
            if stack:raise ValueError('State IR branch carries unmodelled operand stack')
            before_alias=dict(self.aliases);before_written=set(self.written_return);before_frame=set(self.frame_written)
            if_name='greaIf'+str(branch_ordinal)
            if self.general:self.labels.append((0x04,if_name))
            ys=[];ns=[];yes,yr=self.seq(args[0],ys,live);ya=dict(self.aliases);yw=set(self.written_return);yf=set(self.frame_written)
            self.aliases.clear();self.aliases.update(before_alias);self.written_return=set(before_written);self.frame_written=set(before_frame)
            no,nr=self.seq(args[1],ns,live);na=dict(self.aliases);nw=set(self.written_return);nf=set(self.frame_written)
            written_exits = (yr,nr)
            if self.general:
                self.labels.pop()
                if if_name in self.targets_hit:yr=nr=False
            if self.object_abi:
                if written_exits == (True,False):yw=nw;yf=nf
                elif written_exits == (False,True):nw=yw;nf=yf
                elif yr and nr:ya={};na={}
                self.aliases.clear();self.aliases.update(before_alias)
                for index in set(ya)|set(na):
                    if index not in live:
                        self.aliases.pop(index,None);continue
                    av,bv=ya.get(index),na.get(index)
                    if yr and not nr:av=bv
                    elif nr and not yr:bv=av
                    if av==bv and (not (yr or nr) or av==before_alias.get(index)):
                        if av is not None:self.aliases[index]=av
                        continue
                    if av is None or bv is None or av.identity!=bv.identity or av.members or bv.members:raise ValueError('Object IR branch local identity merge is unproved')
                    typename=av.type or self.names.get(av.storage)
                    if not typename:raise ValueError('Object IR local merge lacks managed type')
                    temp='greaPhi'+str(branch_ordinal)+'_'+str(index);out.append(typename+' '+temp+';')
                    if not yr:yes.append(temp+' = '+av.text+';')
                    if not nr:no.append(temp+' = '+bv.text+';')
                    self.aliases[index]=replace(av,text=temp,constant=None)
                self.written_return=yw&nw;self.frame_written=yf&nf
                self.merge_branch_writes(if_name,not all(written_exits))
            if ys or ns:raise ValueError('State IR void branch leaves operand values')
            yes_depth,no_depth=_brace_depth(yes),_brace_depth(no)
            if region is not None:
                # `catch (object)` is not C#: a clause for every object is the bare one, which names nothing.
                if caught=='object'and region.get('captured'):raise ValueError('Exception region catches every object and uses it')
                clause=' ('+caught+(' greaCaught'+str(tested.constant)if region.get('captured')else'')+')'if caught!='object'else''
                out.append('try {\n'+'\n'.join(yes)+'\n} catch'+clause+' {\n'+'\n'.join(no)+'\n}')
                self.evidence.append(dict(instruction=self.ordinal,kind='exception-region',catchType=caught,
                                     **{k:region[k] for k in ('usageAddress','pendingCleanup','tableSlot','tableSlotLocal','handler','protectedCallSlots',
                                                              'invokeWrapper','enclosingCleanup','unusedCallOperands',
                                                              'privateConstructorStores') if k in region}))
            elif max(yes_depth,no_depth)>=FLATTEN_BRANCH_DEPTH:
                # A long chain of nested branches exceeds what a host compiler with a small stack
                # accepts. Keep the deeper arm inline in the enclosing block and jump over it
                # from the other arm; statements, order and merged locals are unchanged.
                inline,short,test,short_returns=(yes,no,'!('+condition+')',nr) if yes_depth>=no_depth else (no,yes,condition,yr)
                join='greaJoin'+str(branch_ordinal)
                if short:out.append('if ('+test+') {\n'+'\n'.join(short)+('' if short_returns else '\ngoto '+join+';')+'\n}')
                else:out.append('if ('+test+') goto '+join+';')
                out.extend(inline)
                if not short or not short_returns:out.append(join+': ;')
            else:out.append('if ('+condition+') {\n'+'\n'.join(yes)+'\n}'+(' else {\n'+'\n'.join(no)+'\n}'if args[1] or no else''))
            st.returned=yr and nr;self.evidence.append(dict(instruction=self.ordinal,kind='branch'))
            if self.general and if_name in self.targets_hit:out.append(if_name+'_end: ;')
        elif self.object_abi and (op==0x44 or op in NUMERIC_EXTRA):
            stack.append(self.numeric_extra(op,args,stack,out))
        elif op==0x00 and self.object_abi:
            if len(args)==2 and args[0]=='managed-rethrow':
                region=self.exception_regions[args[1]]
                out.append('throw;')
                self.evidence.append(dict(instruction=self.ordinal,kind='rethrow-caught-exception',source=region['rethrow']))
            elif self.unrecovered_tail and args==['unrecovered-tail']:
                from json import dumps
                out.append('throw new Grea.Recovery.GreaGapException(0, '+dumps('root: '+self.unrecovered_tail[1])+');')
                self.support.add('grea-gap')
            else:
                out.append('throw new System.InvalidOperationException("Original source unreachable instruction");')
            stack.clear();st.returned=True
        elif op==0x0f:
            for p in self.parameter_locations.values():p.require_written(self.frame_written)
            if self.hidden:
                if stack or set(self.result['components'])!=self.written_return:raise ValueError('Object IR incomplete hidden return')
                out.append('return greaResult;')
            elif self.result['identity']=='void':
                if stack:raise ValueError('State IR void return leaves values')
                out.append('return;')
            else:
                if len(stack)!=1:raise ValueError('State IR return stack differs')
                out.append('return '+self.cast(stack.pop(),self.result)+';')
            st.returned=True
        else:raise ValueError('State IR unsupported instruction '+hex(op))
