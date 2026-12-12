"""Static types, assignability, constructor folding, accessibility and instance accessors for state fragments.

Mixin of ``state_fragments._Prepare``; methods share the per-call state set up in its ``__init__``.
"""
import re
import struct
from collections import defaultdict

from grea.recovery.code.wasm.owner_lowering import generated_field_name
from grea.recovery.code.wasm.source_signatures import array_parts
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, type_key
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, scalar
from grea.recovery.code.wasm.wasm_value_abi import operator_contract, wasm_type


class TypeMethods:
    def generic_indirect_adapter(self, caller, key, segment, body):
        """A generic adapter may call a uniquely bound fixed slot in another segment."""
        from .wasm_call_adapters import identify

        if key[0] == 'indirect' and self.module_types[caller].get(key[2]) != body['typeSignature']:
            return None
        start = body['offset']

        def table_signature(slot, type_index):
            entry = self.unique_table_entry(segment, (slot, type_index))
            return entry[0]['typeSignature'] if entry else None

        proof = identify(self.module_bytes[segment][start:start+body['bytes']], body['typeSignature'],
                         lambda fn: None, table_signature=table_signature)
        if proof is None:
            return None
        callee, callee_segment = self.unique_table_entry(segment, (proof['tableSlot'], proof['typeIndex']))
        return dict(proof, source=dict(segmentSha256=segment, functionIndex=body['functionIndex'], sha256=body['sha256']),
                    callee=dict(segmentSha256=callee_segment, functionIndex=callee['functionIndex'], sha256=callee['sha256']))

    def generic_value_copy_target(self, segment, body, signature, parameters, first, usage):
        """Bind a private-copy wrapper to the exact closed MethodSpec it forwards."""
        from .wasm_invoker_copies import direct_value_copy

        if body['typeSignature'] != signature:
            return None
        start = body['offset']
        proof = direct_value_copy(self.module_bytes[segment][start:start+body['bytes']], signature)
        if not proof:
            return None
        index = proof['frame']['globalIndex']
        globals_ = self.binding_imports[segment]['globals']
        binding = globals_[index] if 0 <= index < len(globals_) else {}
        if (binding.get('module'), binding.get('name'), binding.get('type'), binding.get('mutable')) not in (
                ('primary', 'global$0', 127, 1), ('env', '__stack_pointer', 127, 1)):
            return None
        fn = proof['functionIndex']
        callee = self.modules[segment].get(fn)
        spec = usage['methodSpecIndex']
        if (not callee or callee['typeSignature'] != signature
                or spec not in self.generic_specs.get((segment, fn), ())):
            return None
        for copy in proof['copies']:
            index = copy['sourceParameter'] - first
            if not 0 <= index < len(parameters):
                return None
            parameter = parameters[index]
            if (parameter.get('byRef') or not parameter.get('components')
                    or self.payload_size(parameter['typeDefinitionIndex']) != copy['bytes']):
                return None
        return dict(proof, sha256=callee['sha256'], methodSpecIndex=spec)

    def closed_current_return(self, sh,fn,method,receiver,classes,method_args,owner):
        """A value Current must return the complete payload at its closed offset."""
        if (not receiver or not (receiver.get('opaqueClosedValue') or receiver.get('closedAggregateCurrent'))
                or method['name']!='get_Current'
                or method['parameterCount'] or method_args):
            return None
        from .wasm_value_abi import member_copy_call
        from .wasm_enumerator_loops import value_copy
        from .wasm_record_structures import instructions

        returned=self.substitute(self.resolver.registered_type(method['returnTypeIndex']),(classes,method_args))
        member = receiver.get('closedAggregateCurrent')
        if member:
            definition = returned.get('definition', {}).get('typeDefinitionIndex')
            if (definition != member['typeDefinitionIndex'] or returned['definition'].get('typeKind') != 17
                    or returned.get('byRef') or returned.get('pinned')
                    or arguments_key(returned.get('arguments', ())) != arguments_key(classes)):
                return None
            value = self.closed_pair_value(definition, classes)
            if not value or value['payloadBytes'] != member['width']:
                return None
        else:
            if arguments_key([returned])!=arguments_key(classes):
                return None
            value=self.descriptor(self.md['types'][returned['typeDefinitionIndex']]['byvalTypeIndex'],owner)
            member=receiver['enumeratorLayout']['members'][-1]
        at,width=member['offset'],member['width']
        body=self.modules[sh][fn]
        if body['typeSignature']!=dict(params=[0x7f]*3,results=[]):
            return None
        start=body['offset']
        raw = self.module_bytes[sh][start:start+body['bytes']]
        if receiver.get('closedAggregateCurrent'):
            code, _ = instructions(raw, state_constants=True, typed_locals=True, object_abi=True)
            if value_copy(code, strict=True) == (at, width):
                return dict(value,frameValueBytes=width,returnStorage=dict(bytes=width,member=member))
        dispatch=member_copy_call(raw,at,width,write=False)
        if not dispatch or dispatch[0]=='indirect' and not self.unique_table_entry(sh,dispatch[1:]):
            return None
        helper=self.member_copy_helper(sh,dispatch,0,at,width)
        if helper:
            return dict(value,frameValueBytes=width,returnStorage=dict(bytes=width,member=member,copyHelper=helper))

    def generic_call(self, owner,module_sha,key,usage,*,opaque_results=True):
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        kind,index,type_index=key
        if kind=='direct':sh,fn=module_sha,index
        else:
            entry=self.functions.get(index)
            if not entry or not entry[0]:raise ValueError('Generic call slot is unmapped')
            sh,fn=entry[2],entry[0]['functionIndex']
        # One shared function implements many closed specifications: their arguments are part of the identity.
        cache_key=(owner,module_sha,key,usage['methodSpecIndex'],arguments_key(usage['classArguments']),
                   arguments_key(usage['methodArguments']),opaque_results)
        if cache_key in self.generic_cache:
            if isinstance(self.generic_cache[cache_key],str):raise ValueError(self.generic_cache[cache_key])
            return self.generic_cache[cache_key]
        def fail(reason):
            self.generic_cache[cache_key]='State IR generic call: '+reason;raise ValueError(self.generic_cache[cache_key])

        def exact_dispatch():
            return kind == 'direct' or self.unique_table_entry(module_sha, (index, type_index), native=True) is not None

        candidates=self.generic_specs.get((sh,fn),[]);path=fn;by_method_info=False;visited=set()
        while not candidates:
            if path in visited or len(visited)>=3:fail('generic forwarding chain is cyclic or exceeds budget')
            visited.add(path)
            path=self.forwarded(sh,path)
            if path is None:
                # Not in the generic method table: IL2CPP passes the callee's own MethodInfo as
                # the hidden argument, so the constant spec identifies it (ABI checked below).
                by_method_info=True;path=fn;break
            candidates=self.generic_specs.get((sh,path),[])
        cargs,margs=usage['classArguments'],usage['methodArguments'];definition=usage['metadataMethodIndex']
        matching_specs=[c for c in candidates if self.method_spec(c)[0]==definition and self.shares(self.method_spec(c)[1],cargs)and self.shares(self.method_spec(c)[2],margs)]if not by_method_info else[]
        if not by_method_info and not matching_specs:fail('callee does not implement the caller method specification')
        cm=self.md['methods'][definition];cb=self.modules.get(sh,{}).get(fn);ti=cm['declaringType']
        if not cb:fail('callee has no source body')
        if cm['flags']&0x400:fail('abstract generic callee')
        constructor=cm['name']=='.ctor' and not cm['flags']&0x10 and not margs
        if not constructor and not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):fail('generic callee name not representable')
        from .wasm_closed_value_layouts import DICTIONARY_VIEWS

        owner_definition = self.resolver.name(ti)
        owner_name=csharp_type(owner_definition)
        if owner_name is None:fail('generic owner name not representable')
        rendered=[csharp_type(a.get('name',''))for a in cargs];method_rendered=[csharp_type(a.get('name',''))for a in margs]
        if None in rendered or None in method_rendered:fail('generic arguments not representable')
        if cargs:
            owner_name += '<' + ', '.join(rendered) + '>'
            if owner_definition in DICTIONARY_VIEWS:
                owner_name = csharp_type(owner_definition + '<' + ', '.join(a['name'] for a in cargs) + '>')
                if owner_name is None:fail('generic owner name not representable')
        receiver_value = self.collection_enumerator_value(ti, cargs) if matching_specs and not margs else None
        if receiver_value:
            if receiver_value.get('requireExactSlot') and not exact_dispatch():
                fail('closed value receiver has no unique indirect target with the caller ABI')
            owner_name = receiver_value['type']
        static=bool(cm['flags']&0x10)
        if not self.method_accessible(cm['flags']&7,ti,owner):fail('generic callee not accessible from owner')
        try:
            native = cb['typeSignature']
            first_parameter = len(native['params']) - cm['parameterCount'] - 1
            registered = bool(matching_specs) and exact_dispatch()
            scalar_generic = registered and first_parameter in (int(not static), int(not static) + 1)
            ps=[]
            for n in range(cm['parameterCount']):
                pi=cm['parameterStart']+n
                if pi<0 or(pi+1)*12>self.psize:raise ValueError('Call parameter outside metadata')
                options = dict(scalar_generic=True) if scalar_generic and native['params'][first_parameter+n] == 0x7e else {}
                if registered and opaque_results:
                    options['wide_generic_reference'] = True
                ps.append(self.decorate(self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0],owner,generic=(cargs,margs),by_ref=True,generic_record=True,**options),owner))
            ret = None
            if not static and not ps and not margs and matching_specs and cm['name'] == 'GetEnumerator':
                returned = self.substitute(self.resolver.registered_type(cm['returnTypeIndex']), (cargs, margs))
                nested = returned.get('definition', {}).get('typeDefinitionIndex')
                value = (self.collection_enumerator_value(nested, returned.get('arguments', ()))
                         if nested is not None and returned['definition'].get('typeKind') == 17
                         and not returned.get('byRef') and not returned.get('pinned') else None)
                if (value and value['enumeratorLayout']['collectionDefinitionIndex'] == ti
                        and arguments_key(value['genericArguments']) == arguments_key(cargs)):
                    if value.get('requireExactSlot') and not exact_dispatch():
                        raise ValueError('closed enumerator return has no unique indirect target with the caller ABI')
                    width = value['payloadBytes']
                    extent = self.aggregate_result_storage(sh, fn, width)
                    if extent:
                        ret = dict(value, frameValueBytes=width, returnStorage=extent)
            if ret is None:
                ret=self.closed_current_return(sh,path,cm,receiver_value,cargs,margs,owner)
            if ret is None:
                # A registered specialization can return a generic value via a
                # leading destination parameter. A size or pointer alone does
                # not distinguish that convention from an ordinary scalar ABI.
                sret = (opaque_results and bool(matching_specs) and not native['results']
                        and len(native['params']) == len(ps) + int(not static) + 2
                        and native['params'][0] == 0x7f and exact_dispatch())
                options = dict(scalar_generic=True) if scalar_generic and native['results'] == [0x7e] else {}
                ret=self.decorate(self.descriptor(cm['returnTypeIndex'],owner,generic=(cargs,margs),
                                                  generic_record=True,return_buffer=sret,**options),owner)
        except ValueError as error:fail('generic signature: '+str(error))
        delegate_ctor=constructor and len(ps)==2 and ps[0]['type']=='object' and ps[1]['storage']=='System.IntPtr' and self.is_delegate(ti)
        if delegate_ctor:ps=[ps[0],dict(ps[1],storage='method-pointer',identity='method-pointer')]
        allowed=('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void','method-pointer')
        if any(p['storage']not in allowed and not(p.get('byRef')or p.get('components')or p.get('scalarAbiField'))for p in ps) or ret['storage']not in allowed and not(ret.get('components')or ret.get('scalarAbiField')or ret.get('frameValueBytes')):fail('generic callee parameter or result type unsupported')
        abi=wasm_type
        hidden_return = bool(ret.get('components') or ret.get('frameValueBytes'))
        signature=dict(params=([0x7f]if hidden_return else[])+([]if static else[0x7f])+[abi(p)for p in ps]+[0x7f],results=[]if ret['identity']=='void'or hidden_return else[abi(ret)])
        value_copy = None
        if by_method_info and any(p.get('closedValueReference') for p in ps):
            value_copy = self.generic_value_copy_target(sh, cb, signature, ps, int(hidden_return)+int(not static), usage)
            if not value_copy:
                fail('closed value reference lacks a registered target or exact by-value copy')
            path = value_copy['functionIndex']
            matching_specs = [value_copy['methodSpecIndex']]
            by_method_info = False
        probe=self.call_adapter(module_sha,key)if by_method_info else None
        changed_arguments=probe is not None and probe['arguments']!=[dict(parameter=i)for i in range(len(cb['typeSignature']['params']))]
        adapter=None
        if cb['typeSignature']!=signature or changed_arguments:
            # Equal ABI does not imply equal arguments: a transient wrapper may
            # replace/reorder them. Do not rewrite a registered method's own
            # body; the C# call already names that definition.
            adapter=probe or self.call_adapter(module_sha,key) or self.generic_indirect_adapter(module_sha,key,sh,cb)
            if not adapter or adapter['calleeSignature']!=signature:fail('generic callee WASM signature differs')
            # A wrapper's hidden MethodInfo must be forwarded unchanged. Its
            # inner function must implement this exact/shared specification;
            # the outer MethodInfo alone is not an identity proof.
            if not adapter['arguments'] or adapter['arguments'][-1]!=dict(parameter=len(cb['typeSignature']['params'])-1):fail('generic wrapper changes hidden MethodInfo')
            inner=adapter['callee'];matches=[c for c in self.generic_specs.get((inner['segmentSha256'],inner['functionIndex']),[])if self.method_spec(c)[0]==definition and self.shares(self.method_spec(c)[1],cargs)and self.shares(self.method_spec(c)[2],margs)]
            if not matches:fail('generic wrapper callee does not implement the caller method specification')
            adapter=dict(adapter,methodSpecIndices=matches);matching_specs=matches;path=inner['functionIndex'];sh=inner['segmentSha256'];cb=self.modules[sh][path]
            if 'tableSlot' in adapter:
                # A literal null inserted by the adapter must participate in C# overload
                # resolution as the original closed parameter type.
                first = int(hidden_return)+int(not static)
                ps = [dict(p,qualifiedNull=True) if p['storage']=='reference' and operand.get('constant')==0 else p
                      for p, operand in zip(ps, adapter['arguments'][first:-1])]
        name='@'+cm['name']+('<'+', '.join(method_rendered)+'>'if margs else'')
        target=dict(metadataMethodIndex=definition,name=name[1:],owner=owner_name,static=static,parameters=ps,result=ret,receiverTypeName=owner_name,receiverTypeIndex=ti,receiverClassArguments=cargs,genericSpecification=dict(methodSpecIndex=usage['methodSpecIndex'],classArguments=rendered,methodArguments=method_rendered),evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],token=cm['token'],sharedImplementation=path,binding='generic-method-table-adapter'if adapter else'hidden-method-info'if by_method_info else'generic-method-table'))
        if qualifier := self.hidden_base_call(owner, cm, cargs):
            target['hiddenBaseCall'] = qualifier
        if matching_specs:
            selected_spec=matching_specs[0];_,implemented_class,implemented_method=self.method_spec(selected_spec)
            proofs=dict(classArguments=self.sharing_proofs(implemented_class,cargs),methodArguments=self.sharing_proofs(implemented_method,margs))
            if any(p['kind']in('shared-enum','shared-instance')for group in proofs.values()for p in group):
                target['evidence']['genericSharing']=dict(registeredMethodSpecIndex=selected_spec,**proofs)
        if receiver_value:
            target['valueReceiver'] = receiver_value
        if value_copy:
            target['evidence']['genericValueCopy'] = value_copy
        if ret.get('returnStorage'):
            target['evidence']['returnStorage'] = ret['returnStorage']
        target.update(operator_contract(cm['name'],cm['flags'],ps,ret))
        if adapter:target['callAdapter']=adapter
        if cm['flags']&0x40:target.update(virtual=True,sealedDispatch=bool(cm['flags']&0x20 or self.md['types'][ti]['flags']&0x100))
        if constructor:target['constructor']=True
        if delegate_ctor:target['delegateConstructor']=True
        if cm['name'].startswith(('get_','set_'))and not margs:
            prop=self.property_of(cm,definition,ps)
            if prop is None:fail('property identity ambiguous or name differs')
            target.update(prop)
        if cm['name'].startswith(('add_','remove_')):
            target['eventAccessor']=self.event_of(definition)
        self.generic_cache[cache_key]=target;return target

    def allocation_facts(self, ti):
        # Allocation is only expressible as `new T(...)` for a concrete class.
        if type(ti)is not int or not 0<=ti<len(self.md['types']):return None
        t=self.md['types'][ti];kind=self.descriptor(t['byvalTypeIndex'],ti)['typeKind']
        return dict(valueType=kind==17,abstract=bool(t['flags']&0xa0),generic=t['genericContainerIndex']>=0,sealed=bool(t['flags']&0x100))

    def plain_value_size(self, desc,depth=0):
        widths={'int':4,'uint':4,'float':4,'long':8,'ulong':8,'double':8}
        if desc['storage']in widths:return widths[desc['storage']]
        ti=desc.get('typeDefinitionIndex')
        if depth>=4 or desc['storage']!='struct' or ti is None:return None
        layout=self.layout_for(ti,ti,unboxed=True);end=0
        for at,f in sorted(layout.items()):
            size=self.plain_value_size(f,depth+1)
            if at!=end or not size:return None
            end+=size
        # Source registered instance size includes the boxed object header.
        count=self.image.word(self.registration+48);table=self.image.word(self.registration+52)
        if count!=len(self.md['types'])or not table:return None
        address=self.image.word(table+ti*4)
        return end if address and 4<=end<=64 and self.image.word(address)==end+8 else None

    def static_type(self, ti):
        if type(ti)is not int or not 0<=ti<len(self.md['types']):return None
        if ti not in self.static_layouts:
            self.static_layouts[ti]=dict(type=self.resolver.name(ti),fields={at:self.decorate(f,ti)for at,f in self.layout_for(ti,ti,static_mode=True).items()})
        if ti not in self.static_accessor_checked:
            self.static_accessor_checked.add(ti)
            layout=self.static_layouts[ti]['fields'];t=self.md['types'][ti]
            scalar_choices={at:f for at,f in layout.items()if f.get('sourceFieldVisibility')!=6 and f.get('storage')in MEMORY}
            if scalar_choices and t['genericContainerIndex']<0:
                from grea.recovery.code.wasm.wasm_static_accessors import direct_static_read, direct_static_write
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
                proofs,internal_proofs,writers=defaultdict(list),defaultdict(list),defaultdict(list)
                members = self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
                # A class with a static constructor runs it in its setter; the proof below then requires that call.
                has_cctor = any(m['name']=='.cctor' for m in members)
                can_write = any(not f.get('sourceFieldReadonly') for f in scalar_choices.values())
                for m in members:
                    visibility=m['flags']&7
                    if visibility not in (3,6) or not m['flags']&0x10 or m['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['parameterCount'] and (visibility!=6 or not can_write or m['parameterCount']!=1):continue
                    try:
                        slot=slots[m['index']-t['methodStart']]
                        if slot=='-1':continue
                        cb,module,sh=self.functions[int(slot,16)]
                        if m['parameterCount']:
                            if not cb or self.resolver.registered_type(m['returnTypeIndex'])['typeKind']!=1:continue
                            pos=m['parameterStart']*12
                            if pos<0 or pos+12>self.psize:continue
                            param=self.decorate(self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+pos+8)[0],ti),ti)
                            if param['storage']not in MEMORY or param.get('components') or param.get('scalarAbiField') or param.get('byRef'):continue
                            if cb['typeSignature']!=dict(params=[wasm_type(param),0x7f],results=[]):continue
                            proof=direct_static_write(module[cb['offset']:cb['offset']+cb['bytes']],ti,self.resolver.usage,self.delegates.get(sh,{}).get('initializer'),
                                                      {k:v for(sha,k),v in self.class_initializers.items()if sha==sh})
                            if has_cctor!=bool(proof['classInitialization']) or proof['store']!=[MEMORY[param['storage']][2],MEMORY[param['storage']][1]]:continue
                            field=scalar_choices.get(proof['offset'])
                            if not field or field.get('sourceFieldReadonly') or (field['identity'],field['type'])!=(param['identity'],param['type']):continue
                            prop=self.property_of(m,m['index'],[param])
                            if m['flags']&0x800 and (not prop or prop['propertyKind']!='set' or prop['propertyIndexParameters']):continue
                            writers[proof['offset']].append(dict(metadataMethodIndex=m['index'],member=prop['propertyName'] if prop else m['name'],
                                overloaded=not prop and any(other['index']!=m['index'] and other['name']==m['name'] for other in members),
                                method=not prop,sourceFieldIndex=field['metadataFieldIndex'],segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],writeProof=proof))
                            continue
                        result=self.decorate(self.descriptor(m['returnTypeIndex'],ti),ti);memory=MEMORY.get(result['storage'])
                        if not memory or result.get('components')or result.get('scalarAbiField'):continue
                        if not cb or cb['typeSignature']!=dict(params=[0x7f],results=[wasm_type(result)]):continue
                        proof=direct_static_read(module[cb['offset']:cb['offset']+cb['bytes']],ti,memory[:2],self.resolver.usage,self.delegates.get(sh,{}).get('initializer'),{k:v for(sha,k),v in self.class_initializers.items()if sha==sh});at=proof['offset']
                        field = scalar_choices.get(at)
                        if not field:continue
                        exposed = None
                        if field['identity'] != result['identity']:
                            if (field.get('typeKind') != 18 or result.get('typeKind') != 18
                                    or not self.reference_assignable(field, result)):
                                continue
                            # The getter returns the same reference under its declared base type.
                            # Callers can only use members visible through that static type.
                            exposed = dict(type=result['type'], typeDefinitionIndex=result['typeDefinitionIndex'],
                                           identity='18:' + str(result['typeDefinitionIndex']), storage='reference')
                        target=m['name']+'()'
                        if m['name'].startswith('get_'):
                            prop=self.property_of(m,m['index'],[])
                            if not prop or prop.get('propertyKind')!='get'or prop.get('propertyIndexParameters'):continue
                            target=prop['propertyName']
                        getter = dict(metadataMethodIndex=m['index'],property=target,sha256=cb['sha256'],segmentSha256=sh,functionIndex=cb['functionIndex'],sourceFieldIndex=field['metadataFieldIndex'],readProof=proof)
                        if exposed:getter['exposedReference'] = exposed
                        (proofs if visibility==6 else internal_proofs)[at].append(getter)
                    except (ValueError,IndexError,KeyError):continue
                for at,items in proofs.items():
                    if len(items)==1:layout[at]=dict(layout[at],accessViaSourceGetter=items[0])
                for at,items in internal_proofs.items():
                    if len(items)==1:layout[at]=dict(layout[at],sameAssemblyStaticGetter=items[0])
                for at,items in writers.items():
                    if len(items)==1:layout[at]=dict(layout[at],staticSetter=items[0])
            choices={at:f for at,f in layout.items()if f.get('sourceFieldVisibility')!=6 and f.get('storage')=='struct'}
            if choices:
                from grea.recovery.code.wasm.wasm_static_accessors import copied_static_offset
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti]);proved=defaultdict(list)
                for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                    if m['flags']&7!=6 or not m['flags']&0x10 or m['parameterCount'] or not m['name'].startswith('get_'):continue
                    try:
                        prop=self.property_of(m,m['index'],[])
                        if not prop or prop.get('propertyName')=='Item':continue
                        result=self.decorate(self.descriptor(m['returnTypeIndex'],ti),ti);size=self.plain_value_size(result)
                        if not size:continue
                        slot=slots[m['index']-t['methodStart']]
                        if slot=='-1':continue
                        cb,module,sh=self.functions[int(slot,16)]
                        if not cb or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[]):continue
                        initialization=[]
                        at=copied_static_offset(module[cb['offset']:cb['offset']+cb['bytes']],size,ti,self.resolver.usage,self.delegates.get(sh,{}).get('initializer'),
                                                {k:v for(sha,k),v in self.class_initializers.items()if sha==sh},initialization)
                        if at not in choices or choices[at]['identity']!=result['identity']:continue
                        proof=dict(metadataMethodIndex=m['index'],property=m['name'][4:],sha256=cb['sha256'],segmentSha256=sh)
                        if initialization:proof['classInitialization']=initialization
                        proved[at].append(proof)
                    except (ValueError,IndexError,KeyError):continue
                for at,proofs in proved.items():
                    if len(proofs)==1:layout[at]=dict(layout[at],accessViaSourceGetter=proofs[0])
        return self.static_layouts[ti]

    def receiver_compatible(self, actual,target):
        # Base classes (through generic-instance parents) and implemented interfaces.
        if actual==target:return True
        key=actual,target
        if key in self.compat_cache:return self.compat_cache[key]
        self.compat_cache[key]=False;seen=set();todo=[actual]
        while todo and len(seen)<256:
            ti=todo.pop()
            if ti is None or ti in seen or not 0<=ti<len(self.md['types']):continue
            if ti==target:self.compat_cache[key]=True;break
            seen.add(ti);t=self.md['types'][ti]
            if t['parentTypeIndex']>=0:todo.append(self.definition_of(t['parentTypeIndex']))
            for n in range(t.get('interfacesCount',0)):
                at=self.iface_start+(t['interfacesStart']+n)*4
                if 0<=t['interfacesStart'] and (t['interfacesStart']+n+1)*4<=self.iface_size:todo.append(self.definition_of(struct.unpack_from('<i',self.raw,at)[0]))
        return self.compat_cache[key]

    def reference_assignable(self, actual,target):
        # Retain closed arguments while walking original generic base/interface
        # declarations. Definition-only ancestry cannot prove List<A> -> IList<B>.
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        def arguments(d):
            args=d.get('genericArguments')
            if isinstance(args,int):return self.resolver.type(args)['arguments']
            if isinstance(args,(list,tuple)):return args
            return self.closed_reference_arguments.get((csharp_type(d.get('type','')),d.get('genericDefinitionIndex')))or []
        try:key=(actual.get('type'),target.get('type'),actual.get('typeDefinitionIndex'),actual.get('genericDefinitionIndex'),target.get('typeDefinitionIndex'),target.get('genericDefinitionIndex'),arguments_key(arguments(actual)),arguments_key(arguments(target)))
        except (ValueError,IndexError,KeyError,TypeError):return False
        if key in self.reference_compat_cache:return self.reference_compat_cache[key]
        self.reference_compat_cache[key]=False
        def node(d):
            ti=d.get('genericDefinitionIndex',d.get('typeDefinitionIndex'))
            if ti is None:ti=d.get('typeDefinitionIndex')
            return ti,arguments(d)
        def spelling(ti,args):
            name=self.resolver.name(ti)
            return csharp_type(name+('<'+','.join(a['name']for a in args)+'>'if args else''))
        try:
            wanted=target.get('genericDefinitionIndex')or target.get('typeDefinitionIndex')
            target_name=csharp_type(target['type']);ti,args=node(actual)
            if target_name is None:return False
            array_base,ranks=array_parts(actual.get('type') or '')
            if ranks and target_name == 'System.Array' and wanted is not None:
                # Vectors and rectangular arrays share the core library base. Their TypeSpecs
                # have no class TypeDef from which to walk the ordinary parent chain.
                target_row = self.md['types'][wanted]
                self.reference_compat_cache[key] = (
                    target_row['namespace'] == 'System' and target_row['name'] == 'Array'
                    and target_row['declaringIl2CppTypeIndex'] < 0 and not arguments(target)
                    and self.assembly_of(wanted) in ('mscorlib.dll', 'System.Private.CoreLib.dll'))
                return self.reference_compat_cache[key]
            if ranks[:1]==('[]',) and wanted is not None:
                t=self.md['types'][wanted];ta=arguments(target)
                if t['namespace']=='System.Collections.Generic'and t['flags']&0x20 and t['name']in ('IEnumerable`1','IList`1','ICollection`1','IReadOnlyList`1','IReadOnlyCollection`1') and len(ta)==1:
                    self.reference_compat_cache[key]=csharp_type(array_base+''.join(ranks[1:]))==csharp_type(ta[0]['name'])
                    return self.reference_compat_cache[key]
            if ti is None:
                builtin={'string':'String','System.String':'String','object':'Object','System.Object':'Object'}.get(actual.get('type'))
                found=[t['index']for t in self.md['types']if builtin and t['namespace']=='System'and t['name']==builtin and t['declaringIl2CppTypeIndex']<0]
                if len(found)!=1:return False
                ti=found[0]
            todo=[(ti,args)];seen=set()
            while todo and len(seen)<256:
                ti,args=todo.pop();identity=ti,arguments_key(args)
                if ti is None or identity in seen:continue
                seen.add(identity)
                if ti==wanted:
                    if spelling(ti,args)==target_name and arguments_key(args)==arguments_key(arguments(target)):self.reference_compat_cache[key]=True;return True
                    # Variant interfaces/delegates permit reference conversions
                    # only in the direction declared by the original metadata.
                    from grea.recovery.code.wasm.generic_declarations import type_parameters
                    params=type_parameters(self.raw,self.md['types'][ti]);ta=arguments(target)
                    def variant_pair(a,b,flags):
                        if type_key(a)==type_key(b):return True
                        if a.get('typeKind')!=18 or b.get('typeKind')!=18:return False
                        x,y=a.get('typeDefinitionIndex'),b.get('typeDefinitionIndex')
                        if x is None or y is None:return False
                        return self.receiver_compatible(x,y)if flags&3==1 else self.receiver_compatible(y,x)if flags&3==2 else False
                    if len(params)==len(args)==len(ta)and all(variant_pair(a,b,p['flags'])for a,b,p in zip(args,ta,params)):
                        self.reference_compat_cache[key]=True;return True
                t=self.md['types'][ti];indices=[t['parentTypeIndex']]if t['parentTypeIndex']>=0 else []
                first=t.get('interfacesStart',-1);count=t.get('interfacesCount',0)
                if count and(first<0 or(first+count)*4>self.iface_size):return False
                indices += [struct.unpack_from('<i',self.raw,self.iface_start+(first+n)*4)[0]for n in range(count)]
                for index in indices:
                    td=self.substitute(self.resolver.registered_type(index),(args,[]))
                    todo.append(((td.get('definition')or td).get('typeDefinitionIndex'),td.get('arguments',[])))
        except (ValueError,IndexError,KeyError,TypeError):return False
        return False

    def common_reference(self, left,right,owner):
        # Join at a nongeneric class ancestor. A constructed reference can enter
        # this walk only with its complete source TypeSpec and exact spelling.
        def definition(d):
            if d.get('genericDefinitionIndex') is not None:
                from .wasm_generic_facts import closed_reference_definition
                return closed_reference_definition(d,self.resolver,self.value_type_definition)
            if d.get('typeDefinitionIndex')is not None:return d['typeDefinitionIndex']
            name='Array' if array_parts(d.get('type') or '')[1] else {'string':'String','object':'Object'}.get(d.get('type'))
            if not name or d.get('storage')!='reference':return None
            found=[t['index']for t in self.md['types']if t['namespace']=='System'and t['name']==name and t['declaringIl2CppTypeIndex']<0]
            return found[0]if len(found)==1 else None
        a,b=definition(left),definition(right)
        if any(ti is None or not 0 <= ti < len(self.md['types']) for ti in (a,b)):
            return None
        def ancestors(ti):
            seen=set()
            while ti is not None and 0<=ti<len(self.md['types'])and ti not in seen and len(seen)<256:
                seen.add(ti);t=self.md['types'][ti]
                if t['genericContainerIndex']<0 and not t['flags']&0x20:yield ti
                parent=t['parentTypeIndex'];ti=self.definition_of(parent)if parent>=0 else None
                if ti is None and parent>=0:
                    # ELEMENT_TYPE_OBJECT is a builtin type tag, so the resolver
                    # has no TypeDef index even though the source declares Object.
                    registered=self.resolver.registered_type(parent)
                    if registered.get('typeKind')==28 and registered.get('name')=='object':ti=definition(dict(storage='reference',type='object'))
        chain=set(ancestors(b))
        for ti in ancestors(a):
            if ti in chain:
                desc=self.descriptor(self.md['types'][ti]['byvalTypeIndex'],owner)
                if desc['storage'] != 'reference':
                    return None
                if desc['type'] not in ('object','System.Object'):
                    return desc
                return self.common_public_interface(a,left,right,owner) or desc
        interface = self.common_public_interface(a,left,right,owner)
        if interface:
            return interface
        if (left['storage']==right['storage']=='reference'
                and any(self.md['types'][ti]['flags'] & 0x20 for ti in (a,b))):
            # An interface has no class parent in the table. A later input can
            # still widen the web to object when the interface stops being common.
            return dict(identity='object',storage='reference',type='object')
        return None

    def common_public_interface(self, start, left, right, owner):
        """Choose the unique most specific public, non-generic interface proved for both inputs."""
        candidates, visited, pending = [], set(), [start]
        while pending and len(visited) < 256:
            ti = pending.pop()
            if ti is None or not 0 <= ti < len(self.md['types']) or ti in visited:
                continue
            visited.add(ti)
            row = self.md['types'][ti]
            if row['flags'] & 0x20 and row['flags'] & 7 == 1 and row['genericContainerIndex'] < 0:
                desc = self.descriptor(row['byvalTypeIndex'],owner)
                if (desc['storage']=='reference' and self.reference_assignable(left,desc)
                        and self.reference_assignable(right,desc)):
                    candidates.append(desc)
            begin, count = row.get('interfacesStart',-1), row.get('interfacesCount',0)
            if count and (begin < 0 or (begin+count)*4 > self.iface_size):
                return None
            pending.extend(self.definition_of(struct.unpack_from('<i',self.raw,self.iface_start+n*4)[0])
                           for n in range(begin,begin+count))
            if row['parentTypeIndex'] >= 0:
                pending.append(self.definition_of(row['parentTypeIndex']))
        if pending:
            return None
        best = [candidate for candidate in candidates if all(
            other is candidate or self.reference_assignable(candidate,other) for other in candidates)]
        return best[0] if len(best) == 1 else None

    def base_constructor(self, owner,module_sha,source,fields,parameter_count):
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        from grea.recovery.code.wasm.wasm_state_constructors import base_only, constant_fields, inlined_constant_base
        t=self.md['types'][owner]
        if t['parentTypeIndex']<0:raise ValueError('Constructor has no original base')
        parent=self.resolver.registered_type(t['parentTypeIndex']).get('typeDefinitionIndex')
        if parent is None:raise ValueError('Generic base constructor needs separate lowering')
        pt=self.md['types'][parent]
        ctors=[m for m in self.md['methods'][pt['methodStart']:pt['methodStart']+pt['methodCount']]if m['name']=='.ctor'and not m['parameterCount']and m['flags']&7 in (4,5,6)]
        if len(ctors)!=1:raise ValueError('Unique accessible original zero-argument base constructor required')
        cm=ctors[0];slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[parent]);sl=slots[cm['index']-pt['methodStart']]
        if sl=='-1':raise ValueError('Base constructor has no original body identity')
        sl=int(sl,16);cb,_,sh=self.functions[sl]
        if not cb or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[]):raise ValueError('Base constructor ABI differs')
        code,local_types=instructions(source,state_constants=True,typed_locals=True,object_abi=True)
        origin=dict(slot=sl,segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])
        owned={at:f for at,f in fields.items() if f.get('declaringTypeIndex')==owner}
        if len(code)>=2 and code[-2][0]==0x10:
            key=dict(kind='direct',index=code[-2][1],typeIndex=0)
            if sh!=module_sha or cb['functionIndex']!=key['index']:raise ValueError('Direct base constructor identity differs')
        elif len(code)>=3 and code[-2][0]==0x11 and code[-3][0]==0x41:
            actual=code[-3][1];ab,_,ash=self.functions.get(actual,(None,None,None))
            if not ab or (ash,ab['functionIndex'],ab['sha256'],ab['typeSignature'])!=(sh,cb['functionIndex'],cb['sha256'],cb['typeSignature']):raise ValueError('Shared base constructor body identity differs')
            key=dict(kind='indirect',index=actual,typeIndex=code[-2][1])
            if self.module_types[module_sha].get(key['typeIndex'])!=cb['typeSignature']:raise ValueError('Indirect base constructor ABI differs')
        elif (not parameter_count and len(code)>=2 and code[-2][0] in (0x36,0x38,0x3a)
              and cb['bytes'] <= len(source) and pt['genericContainerIndex']<0):
            raw_base=self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']]
            binding=dict(metadataMethodIndex=cm['index'],owner=self.resolver.name(parent),
                         proof='inlined-constant-base-suffix',source=origin,initializer=' : base()')
            lifted=inlined_constant_base(code,local_types,raw_base,binding,owned,self.layout_for(parent,parent))
            if lifted.get('implicitBaseCall'):
                # Keep an existing fragment's proof of the actual inherited writes. Only the
                # emitted constructor moves these writes into the single call of its parent.
                try:
                    original=scalar(source,fields,[],'void',constructor=True)
                except (ValueError,IndexError):
                    pass
                else:
                    lifted.update(source=original['source'],fields=original['fields'])
            return dict(lifted,constructorBody='')
        else:raise ValueError('Missing terminal source base call')
        binding=dict(metadataMethodIndex=cm['index'],owner=self.resolver.name(parent),dispatch=key,source=origin)
        try:return base_only(source,binding)
        except ValueError:return constant_fields(source,binding,owned)

    def source_no_extra_effects(self, owner,method,body,module_sha,source):
        from grea.recovery.code.wasm.wasm_source_noops import recognize
        constructor=method['name']=='.ctor' and not method['flags']&0x10
        if method['name']=='.cctor':raise ValueError('Static constructor effects require separate proof')
        if constructor and owner not in self.no_effect_bases:
            candidates=[];self.no_effect_bases[owner]=[];t=self.md['types'][owner]
            if t['parentTypeIndex']>=0:
                parent=self.resolver.registered_type(t['parentTypeIndex']);ti=parent.get('typeDefinitionIndex',parent.get('definition',{}).get('typeDefinitionIndex'))
                if ti is not None:
                    pt=self.md['types'][ti];arguments=parent.get('arguments')
                    if arguments is not None:arguments=self.closed_class_arguments(ti,arguments)
                    for cm in self.md['methods'][pt['methodStart']:pt['methodStart']+pt['methodCount']]:
                        if cm['name']!='.ctor' or cm['flags']&0x10 or cm['parameterCount'] or cm['genericContainerIndex']>=0 or not self.method_accessible(cm['flags']&7,ti,owner):continue
                        choices=set()
                        if arguments:choices=self.closed_accessor_bodies(cm['index'],arguments)
                        else:
                            slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti]);slot=slots[cm['index']-pt['methodStart']]
                            if slot!='-1':
                                cb,_,sh=self.functions.get(int(slot,16),(None,None,None))
                                if cb:choices.add((sh,cb['functionIndex']))
                        for sh,fn in sorted(choices):
                            cb=self.modules[sh][fn]
                            candidates.append(dict(metadataMethodIndex=cm['index'],typeIndex=ti,owner=parent['name'],classArguments=arguments,signature=cb['typeSignature'],body=self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],source=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'])))
            self.no_effect_bases[owner]=candidates
        def resolve_call(key):
            kind,index,typ=key
            if kind=='direct':cb=self.modules[module_sha].get(index);sh=module_sha
            else:
                cb,_,sh=self.functions.get(index,(None,None,None))
                if cb and self.module_types[module_sha].get(typ)!=cb['typeSignature']:return None
            if not cb:return None
            return dict(signature=cb['typeSignature'],source=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return recognize(source,body['typeSignature'],initializer=self.delegates.get(module_sha,{}).get('initializer'),resolve_usage=self.resolver.usage,constructor=constructor,base_candidates=self.no_effect_bases.get(owner,()),resolve_call=resolve_call,
                         class_initializers={k:v for (sha,k),v in self.class_initializers.items() if sha==module_sha} if constructor else None)

    def folded_base_constructor(self, owner,method,body,module_sha,parameters,lifted):
        """Replace an exact inherited store body with its original base initializer.

        Binaryen can fold an inlined derived constructor into the base function.
        Matching signatures alone is insufficient: the loaded function identity,
        every parameter type, and all written field identities must also agree.
        """
        if method['name']!='.ctor'or method['flags']&0x10 or not parameters or lifted['kind']not in ('constructor-stores','typed-object-ir'):return None
        t=self.md['types'][owner]
        if t['parentTypeIndex']<0:return None
        parent=self.resolver.registered_type(t['parentTypeIndex']).get('typeDefinitionIndex')
        if parent is None or self.md['types'][parent]['genericContainerIndex']>=0:return None
        if any(not self.receiver_compatible(parent,self.layouts[owner][offset].get('declaringTypeIndex'))for offset in lifted['fields']):return None
        matches=[];pt=self.md['types'][parent]
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[parent])
        for cm in self.md['methods'][pt['methodStart']:pt['methodStart']+pt['methodCount']]:
            if cm['name']!='.ctor'or cm['flags']&0x10 or cm['parameterCount']!=method['parameterCount']or not self.method_accessible(cm['flags']&7,parent,owner):continue
            sl=slots[cm['index']-pt['methodStart']]
            if sl=='-1':continue
            arguments=[];adaptations=[]
            for n,p in enumerate(parameters):
                source_type=struct.unpack_from('<i',self.raw,self.pstart+(method['parameterStart']+n)*12+8)[0]
                base_type=struct.unpack_from('<i',self.raw,self.pstart+(cm['parameterStart']+n)*12+8)[0]
                source_name=self.resolver.registered_type(source_type)['name'];base_name=self.resolver.registered_type(base_type)['name']
                argument='@'+p['name'].lstrip('@')
                if source_name!=base_name:
                    if p.get('enumUnderlying')!='int'or self.descriptor(base_type,owner)['identity']!='int':break
                    argument='unchecked((int)('+argument+'))'
                    adaptations.append(dict(parameter=n,sourceType=source_name,baseType=base_name,conversion='enum-int32-bits'))
                arguments.append(argument)
            if len(arguments)!=len(parameters):continue
            cb,_,sh=self.functions.get(int(sl,16),(None,None,None))
            if not cb or (sh,cb['functionIndex'],cb['sha256'],cb['typeSignature'])!=(module_sha,body['functionIndex'],body['sha256'],body['typeSignature']):continue
            matches.append(dict(metadataMethodIndex=cm['index'],owner=self.resolver.name(parent),proof='identical-source-function-and-parameters',source=dict(slot=int(sl,16),segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']),initializer=' : base('+', '.join(arguments)+')',argumentSourceIndices=list(range(len(parameters))),parameterAdaptations=adaptations))
        return matches[0]if len(matches)==1 else None

    def assembly_of(self, ti):
        if not self.image_starts:return None
        at=self.bisect.bisect_right([i for i,_ in self.image_starts],ti)-1
        return self.image_starts[at][1]if at>=0 else None

    def within(self, inner,outer):
        # C# private access: the declaring type and every type nested in it.
        seen=0
        while inner is not None and seen<16:
            if inner==outer:return True
            parent=self.md['types'][inner]['declaringIl2CppTypeIndex'];inner=self.by_val.get(parent)if parent>=0 else None;seen+=1
        return False

    def static_fields_for(self, owner, declaring):
        original = self.static_type(declaring)
        if not original or owner == declaring:
            return original
        if self.target_unavailable:
            # A dependency type the project supplies as its own source has only the static fields that source declares.
            declared = {at: f for at, f in original['fields'].items()
                        if type(f.get('metadataFieldIndex')) is not int
                        or not self.target_unavailable.field(f.get('declaringTypeIndex',declaring), self.md['fields'][f['metadataFieldIndex']]['name'])}
            if len(declared) != len(original['fields']):
                original = dict(original, fields=declared)
        lexical = self.within(owner,declaring)
        assembly = self.assembly_of(declaring)
        same_assembly = assembly is not None and assembly == self.assembly_of(owner)
        fields = dict(original['fields'])
        # Keep the shared descriptor owner-neutral. An internal getter can be
        # called only within the original assembly.
        for at, f in fields.items():
            if f.get('declaringTypeIndex') != declaring or f.get('targetApiAdapter'):
                continue
            if lexical:
                fields[at] = dict(f,lexicalStaticAccess=owner)
            elif same_assembly and f.get('sameAssemblyStaticGetter') and not f.get('accessViaSourceGetter'):
                fields[at] = dict(f,accessViaSourceGetter=f['sameAssemblyStaticGetter'])
        return dict(original,fields=fields) if fields != original['fields'] else original

    def method_accessible(self, visibility,declaring,owner):
        # C# member access from `owner`, which also sees what its enclosing types can access.
        if declaring==owner:return True
        same=self.assembly_of(declaring)is not None and self.assembly_of(declaring)==self.assembly_of(owner)
        if self.assembly_of(declaring)is not None and not same:
            # IL2CPP may inline across an internal declaring type. Public member
            # flags alone do not make that type name legal in the caller assembly.
            current=declaring
            for _ in range(16):
                t=self.md['types'][current]
                if t['flags']&7 in (0,5,6):return False
                parent=t['declaringIl2CppTypeIndex']
                if parent<0:break
                current=self.by_val.get(parent)
                if current is None:return False
        if visibility==6:return True
        enclosing=[];current=owner
        while current is not None and len(enclosing)<16:
            enclosing.append(current);parent=self.md['types'][current]['declaringIl2CppTypeIndex'];current=self.by_val.get(parent)if parent>=0 else None
        family=any(self.receiver_compatible(e,declaring)for e in enclosing)
        return {1:self.within(owner,declaring),2:same and family,3:same,4:family,5:same or family}.get(visibility,False)

    def needs_typed_null(self, method, caller, param):
        """A competing one-argument overload must not change which native MethodDef receives null."""
        expected = param.get('typeDefinitionIndex')
        if expected is None or param['storage']!='reference' or param.get('byRef'):
            return False
        owner = method['declaringType']
        t = self.md['types'][owner]
        for other in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
            if (other['name']!=method['name'] or other['index']==method['index'] or other['parameterCount']!=1
                    or other['genericContainerIndex']>=0 or (other['flags']^method['flags']) & 0x10):
                continue
            first = other['parameterStart']
            if first<0 or (first+1)*12>self.psize:
                raise ValueError('Overloaded call parameter outside metadata')
            registered, = struct.unpack_from('<i',self.raw,self.pstart+first*12+8)
            alternative = self.by_val.get(registered)
            if (alternative is not None and alternative!=expected and not self.value_type_definition(alternative)
                    and self.method_accessible(other['flags']&7,owner,caller) and not self.receiver_compatible(expected,alternative)):
                return True
        return False

    def accessible(self, visibility,declaring,receiver,owner):
        same=self.assembly_of(declaring)is not None and self.assembly_of(declaring)==self.assembly_of(owner)
        # Protected instance access: an accessing (or enclosing) type that derives from the
        # declaring type, through a receiver of that accessing type.
        enclosing=[];current=owner
        while current is not None and len(enclosing)<16:
            enclosing.append(current);parent=self.md['types'][current]['declaringIl2CppTypeIndex'];current=self.by_val.get(parent)if parent>=0 else None
        family=any(self.receiver_compatible(e,declaring) and self.receiver_compatible(receiver,e)for e in enclosing)
        return {6:True,1:self.within(owner,declaring),3:same,4:family,5:same or family,2:same and family}.get(visibility,False)

    def reference_layout(self, ti,owner=None):
        key=ti,owner
        if key not in self.reference_cache:
            layout={};current=ti;depth=0
            while current is not None and 0<=current<len(self.md['types'])and depth<32:
                if self.md['types'][current]['genericContainerIndex']<0:
                    for at,f in self.layout_for(current,current).items():
                        vis=f.get('sourceFieldVisibility')
                        if at not in layout and (vis==6 if owner is None else self.accessible(vis,current,ti,owner)):
                            binding=self.target_fields.get(f['metadataFieldIndex'])
                            if binding and current!=owner:f=dict(f,target=binding['targetMember'],targetApiAdapter=binding['proof'])
                            layout[at]=self.decorate(f,owner if owner is not None else current)if f['storage']=='reference'else f
                parent=self.md['types'][current]['parentTypeIndex']
                current=self.definition_of(parent)if parent>=0 else None;depth+=1
            self.reference_cache[key]=layout
        return self.reference_cache[key]

    def instance_slots(self, ti, *, stop_at=None):
        slots=defaultdict(list)
        seen=set()
        while ti is not None and ti != stop_at:
            if ti in seen or len(seen)>=32 or not 0<=ti<len(self.md['types']):
                return {}
            seen.add(ti)
            t=self.md['types'][ti]
            if t['flags']&0x18==0x10 or t['fieldCount']>8192:
                return {}
            pointer=self.image.word(self.table+4*ti) if t['fieldCount'] else 0
            for n,f in enumerate(self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]):
                ri=f['typeIndex']
                if not 0<=ri<self.type_count:
                    return {}
                attrs=self.image.word(self.image.word(self.type_table+4*ri)+4)
                if attrs&0x50:
                    continue
                if not pointer:
                    return {}
                at=self.image.word(pointer+4*n)
                if at<8 or at>=1<<30:
                    return {}
                slots[at].append((ti,f['index']))
            parent=t['parentTypeIndex']
            ti=self.definition_of(parent) if parent>=0 else None
            if parent>=0 and ti is None:
                candidate=self.by_val.get(parent)
                if (candidate is None or self.md['types'][candidate]['namespace']!='System' or self.md['types'][candidate]['name']!='Object'
                        or self.resolver.registered_type(parent).get('typeKind')!=28):
                    return {}
                ti=candidate
        return slots

    def zero_field_range(self, sh, fn, owner, offset, size, *, wrapped=False):
        """The instance fields that exactly tile a byte range one original call fills with zero.

        The range has to start at a field and end at a field or at the end of the instance, so every byte
        belongs to one whole field or to the padding behind it; clearing each field is the same write.
        """
        if (not 0 <= owner < len(self.md['types']) or self.md['types'][owner]['genericContainerIndex'] >= 0
                or self.value_type_definition(owner) or not 0 < size <= self.FIELD_RANGE_BYTES or offset < 8):
            return None
        from .wasm_frame_zero import tiled_fields
        covered = []
        slots = self.instance_slots(owner)
        instance_end = self.payload_size(owner)+8
        for at, (_, index) in tiled_fields(slots, offset, size, instance_end) or ():
            attrs = self.image.word(self.image.word(self.type_table+4*self.md['fields'][index]['typeIndex'])+4)
            if attrs & 0x70 or index in self.target_fields:
                return None
            covered.append((at,index))
        if not covered:
            if wrapped:
                # The native fill can end before the next field if its length
                # is exactly the registered payload of this one aggregate.
                field = self.copy_member(owner, offset, size, True, owner)
                if field and 'metadataMethodIndex' not in field:
                    proof = self.frame_zero(sh, fn, offset, size)
                    index = field['sourceFieldIndex']
                    if proof:
                        return dict(fields=[(offset,index)],source=proof,wholeValues=[index])
            return None
        if wrapped:
            # The two-operand wrapper supplies the zero byte and discards the native result.
            # Prove every complete stored value, including each struct's registered payload.
            from .wasm_state_ir_values import ELEMENT_SIZES
            fields = self.layout_for(owner, owner)
            values = []
            ends = [at for at, _ in covered[1:]] + [offset+size]
            for (at, index), end in zip(covered, ends):
                field = fields.get(at, {})
                ti = field.get('typeDefinitionIndex')
                if field.get('metadataFieldIndex') != index:
                    return None
                if field['storage'] == 'struct':
                    width = self.payload_size(ti) if ti is not None else 0
                    if not width or not self.copy_member(owner, at, width, True, owner):
                        return None
                    values.append(index)
                else:
                    width = ELEMENT_SIZES.get(field['storage'], 0)
                if width != end-at:
                    return None
            proof = self.frame_zero(sh, fn, offset, size)
            return dict(fields=covered,source=proof,wholeValues=values) if proof else None
        proof = self.frame_transfer(sh, fn, offset+size, offset, None, size, self.FIELD_RANGE_BYTES)
        return dict(fields=covered, source=proof) if proof else None

    def zero_closed_field(self, owner, offset, size):
        from .wasm_generic_facts import closed
        from .wasm_value_abi import closed_word_fields
        t = self.md['types'][owner]
        if (not t['flags'] & 0x100 or t['genericContainerIndex'] >= 0 or self.value_type_definition(owner)
                or size % 4 or not 4 <= size <= 128):
            return None
        slots = self.instance_slots(owner)
        entries = slots.get(offset,())
        if len(entries) != 1 or entries[0][0] != owner:return None
        field = self.md['fields'][entries[0][1]]
        attrs = self.image.word(self.image.word(self.type_table+4*field['typeIndex'])+4)
        declared = self.declared_memo.get(owner,{}).get(field['name'])
        if (attrs & 0x70 or not declared or declared[1] != offset or field['index'] in self.target_fields
                or min((at for at in slots if at > offset),default=self.payload_size(owner)+8) != offset+size):
            return None
        td = self.resolver.registered_type(field['typeIndex'])
        definition = td.get('definition',{})
        if td['typeKind'] != 21 or definition.get('typeKind') != 17 or not closed(td):return None
        index = definition['typeDefinitionIndex']
        record = self.md['types'][index]
        if record['flags'] & 0x18 != 0x08 or not 0 < record['fieldCount'] <= 32:return None
        components = []
        for part in self.md['fields'][record['fieldStart']:record['fieldStart']+record['fieldCount']]:
            bits = self.image.word(self.image.word(self.type_table+4*part['typeIndex'])+4)
            if bits & 0x50:continue
            desc = self.substitute(self.resolver.registered_type(part['typeIndex']),(td['arguments'],[]))
            components.append((part['index'],desc))
        words = closed_word_fields(components,size)
        if not words:return None
        backing = re.fullmatch(r'<(\w+)>k__BackingField',field['name'])
        target = generated_field_name('recoveredBacking_'+backing[1] if backing else field['name'],field['index'])
        if not re.fullmatch(r'[A-Za-z_]\w*',target):return None
        return dict(metadataFieldIndex=field['index'],declaringTypeIndex=owner,registeredTypeIndex=field['typeIndex'],
                    valueDefinitionIndex=index,target=target,components=words)

    def projected_scalar_methods(self, inner,declaring,proof):
        from .wasm_instance_fields import scalar_read_chain
        from .wasm_record_structures import instructions

        def lookup(ti,at):
            slots=self.instance_slots(ti).get(at,())
            if len(slots)!=1:
                return None
            source,idx=slots[0]
            if idx in self.target_fields or self.md['types'][source]['genericContainerIndex']>=0:
                return None
            f=self.layout_for(source,source).get(at)
            if f and f['metadataFieldIndex']==idx and not f.get('sourceExplicitLayout'):
                return f

        t=self.md['types'][inner]
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks.get(inner,''))
        matches=[]
        for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
            if (n>=len(slots) or slots[n]=='-1' or m['flags']&0x450 or m['parameterCount']
                    or m['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',m['name'])
                    or m['name'].startswith(('get_','set_','add_','remove_'))
                    or not self.method_accessible(m['flags']&7,inner,declaring)):
                continue
            slot=int(slots[n],16)
            cb,data,sh=self.functions.get(slot,(None,None,None))
            if (not cb or cb['bytes']>128 or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[0x7f])
                    or (m['index'],slot) not in self.function_methods[sh,cb['functionIndex']]):
                continue
            try:
                desc=self.descriptor(m['returnTypeIndex'],declaring)
                code,locals_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,
                                          typed_locals=True,object_abi=True)
                if locals_ or code[-1:]!=[(0x0b,)] or desc['storage'] not in ('int','uint'):
                    continue
                code=code[:-2] if code[-2:-1]==[(0x0f,)] else code[:-1]
                field_reads=scalar_read_chain(code,inner,lookup)
            except (ValueError,IndexError,KeyError):
                continue
            if not field_reads or len(code)>16:
                continue
            source=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],slot=slot)
            read=dict(metadataMethodIndex=m['index'],name=m['name'],receiverTypeIndex=inner,
                      type=desc['type'],fieldReads=field_reads,source=source)
            member=proof['member']+'Method'+str(m['index'])
            if not re.search(r'\b'+member+r'\b',self.blocks[declaring]):
                matches.append(dict(desc,nativeBody=code,fieldAccessor=dict(proof,member=member,readMethod=read)))
        return matches

    def instance_accessor(self, owner,ti,at,allow_cross=False, *, next_load=None, read_methods=False):
        from .wasm_instance_fields import internal_signature
        from .wasm_state_ir import csharp_type
        if not 0<=ti<len(self.md['types']) or self.value_type_definition(ti):
            return None
        layout_slots=self.instance_slots(ti)
        start=at if at in layout_slots else max((n for n in layout_slots if n<at),default=None)
        slots=layout_slots.get(start,())
        if len(slots)!=1:
            return None
        declaring,idx=slots[0]
        t=self.md['types'][declaring]
        assembly=self.assembly_of(declaring)
        caller_assembly=self.assembly_of(owner)
        cross_assembly=assembly!=caller_assembly
        if (declaring not in self.field_owners or not assembly or not caller_assembly
                or cross_assembly and (not allow_cross or t['flags']&7!=1)
                or t['declaringIl2CppTypeIndex']>=0 or t['genericContainerIndex']>=0 or idx in self.target_fields):
            return None
        f=self.layout_for(declaring,declaring).get(start)
        member=('GreaReadField' if cross_assembly else 'GreaInstanceField')+str(idx)
        if (not f or f['metadataFieldIndex']!=idx or f['sourceFieldVisibility'] not in range(1,6)
                or self.accessible(f['sourceFieldVisibility'],declaring,ti,owner) or idx in self.event_fields[declaring]
                or (f['storage'] not in MEMORY and f['storage']!='struct') or f.get('sourceExplicitLayout') or not csharp_type(f['type'])
                or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',self.resolver.name(declaring))
                or re.search(r'\b'+member+r'\b',self.blocks[declaring])):
            return None
        td=self.resolver.registered_type(f['sourceTypeIndex'])
        path=None
        if next_load is not None or read_methods:
            # Keep the reference inside its declaring assembly. A proved field
            # read or original reader can expose a scalar to the caller.
            inner=td.get('typeDefinitionIndex')
            if (not cross_assembly or at!=start or f['storage']!='reference' or inner is None
                    or self.assembly_of(inner)!=assembly or not internal_signature(td,assembly,self.md['types'],self.assembly_of,self.by_val)
                    or internal_signature(td,assembly,self.md['types'],self.assembly_of,self.by_val,public=True)
                    or self.md['types'][inner]['genericContainerIndex']>=0):
                return None
            if next_load is not None:
                op,align,offset=next_load
                leaf=self.layout_for(inner,declaring).get(offset)
                if (not leaf or leaf['sourceFieldVisibility']!=6 or leaf.get('sourceExplicitLayout')
                        or leaf['storage'] not in ('bool','byte','sbyte','short','ushort','char','int','uint','long','ulong','float','double')
                        or MEMORY[leaf['storage']][:2]!=(op,align) or idx in self.target_fields
                        or leaf['metadataFieldIndex'] in self.target_fields
                        or self.instance_slots(inner).get(offset)!=[(inner,leaf['metadataFieldIndex'])]):
                    return None
                path=dict(metadataFieldIndex=leaf['metadataFieldIndex'],declaringTypeIndex=inner,
                          registeredTypeIndex=leaf['sourceTypeIndex'],offset=offset,target=leaf['target'],type=leaf['type'])
                member+='Member'+str(path['metadataFieldIndex'])
                if re.search(r'\b'+member+r'\b',self.blocks[declaring]):
                    return None
        elif (cross_assembly and f['storage']=='struct'
                or not internal_signature(td,assembly,self.md['types'],self.assembly_of,self.by_val,public=cross_assembly)):
            return None
        component=None
        if f['storage']=='struct':
            component=self.decorate(f,owner).get('components',{}).get(at-start)
            if not component or component.get('sourceFieldVisibility')!=6 or component.get('sourceExplicitLayout'):
                return None
        elif start!=at:
            return None
        proof=dict(metadataFieldIndex=idx,registeredTypeIndex=f['sourceTypeIndex'],typeIndex=declaring,owner=self.resolver.name(declaring),
                   assembly=assembly.removesuffix('.dll'),offset=start,visibility=f['sourceFieldVisibility'],sourceName=f['sourceName'],
                   type=csharp_type(f['type']),target=f['target'],member=member)
        if f['sourceFieldReadonly']:
            proof['readonly']=True
        if cross_assembly:
            proof['valueGetter']=True
        if read_methods:
            return self.projected_scalar_methods(inner,declaring,proof)
        if path:
            return dict(leaf,fieldAccessor=dict(proof,readPath=path))
        if component:
            return dict(component,fieldAccessor=proof,accessorComponent=dict(target=component['target'],offset=at-start,
                        metadataFieldIndex=component['metadataFieldIndex'],readonly=component['sourceFieldReadonly']))
        if f['identity']=='owner':
            f=dict(f,identity='18:'+str(declaring))
        result=dict(self.decorate(f,owner) if f['storage']=='reference' else f,fieldAccessor=proof)
        if cross_assembly and not f['sourceFieldReadonly']:
            setter='GreaWriteField'+str(idx)
            if not re.search(r'\b'+setter+r'\b',self.blocks[declaring]):
                result['fieldValueSetter']=dict(proof,member=setter,valueGetter=False,valueSetter=True)
        return result

    def accessible_getter(self, owner, callee, slot, original, data, segment):
        from .wasm_call_forwarders import private_getter_call
        from .wasm_call_parameters import unused_entry_parameter
        if (callee['parameterCount'] or callee['flags'] & 0x17 != 0x11 or callee['genericContainerIndex']>=0
                or original['typeSignature']['params']!=[0x7f] or len(original['typeSignature']['results'])!=1
                or not unused_entry_parameter(data[original['offset']:original['offset']+original['bytes']],0)):
            return None
        ti=callee['declaringType']
        t=self.md['types'][ti]
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if len(slots)!=t['methodCount']:
            return None
        candidates=[]
        for n,entry in enumerate(slots):
            m=self.md['methods'][t['methodStart']+n]
            if (entry=='-1' or not m['name'].startswith('get_') or m['flags']&7!=6 or m['flags']&0x40
                    or m['genericContainerIndex']>=0 or m['parameterCount'] or m['returnTypeIndex']!=callee['returnTypeIndex']):
                continue
            getter_slot=int(entry,16)
            cb,blob,sh=self.functions.get(getter_slot,(None,None,None))
            is_static=bool(m['flags']&0x10)
            expected=dict(original['typeSignature'],params=[0x7f] if is_static else [0x7f,0x7f])
            if not cb or cb['typeSignature']!=expected:
                continue
            hop=private_getter_call(blob[cb['offset']:cb['offset']+cb['bytes']])
            if not hop:
                continue
            kind,index,type_i=hop
            if kind=='direct':
                if (sh,index)!=(segment,original['functionIndex']) or self.function_methods[sh,index]!=[(callee['index'],slot)]:
                    continue
            elif index!=slot or self.slot_methods[slot]!=[callee['index']] or self.module_types[sh].get(type_i)!=original['typeSignature']:
                continue
            if self.property_of(m,m['index'],[]):
                candidates.append((is_static,m['index'],getter_slot,cb,sh))
        candidates=[row for row in candidates if row[0]] or candidates
        if len(candidates)!=1:
            return None
        is_static,method,getter_slot,cb,sh=candidates[0]
        target=self.source_call(owner,sh,('direct',cb['functionIndex'],0),True,(method,getter_slot))
        if target and target.get('propertyKind')=='get' and (is_static or target.get('receiverUnused')):
            proof=dict(metadataMethodIndex=callee['index'],token=callee['token'],slot=slot,segmentSha256=segment,
                       functionIndex=original['functionIndex'],sha256=original['sha256'])
            result=dict(target,evidence=dict(target['evidence'],forwardedPrivateMethod=proof))
            if not is_static:
                result['erasedGetterReceiver']=True
            return result
        return None

    def accessible_forwarder(self, owner, callee, slot, original, segment, parameters, result):
        """An accessible static method of the callee's type that only forwards its arguments to the callee.

        The original compiler can inline an accessible method and leave a direct call to the hidden method
        behind it. A peer with the callee's exact signature whose body hands every argument on unchanged and
        returns the result as it came is the same call; its body is proved by wasm_value_forwarders."""
        from .wasm_value_forwarders import forwarded_call
        if (not callee['flags'] & 0x10 or callee['genericContainerIndex'] >= 0 or callee['name'].startswith('.')
                or any(p.get('byRef') or p.get('nullableFrameLayout') for p in parameters)):
            return None
        ti = callee['declaringType']
        t = self.md['types'][ti]
        slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)', self.blocks[ti])
        if t['genericContainerIndex'] >= 0 or len(slots) != t['methodCount']:
            return None
        by_pointer = lambda value: bool(value.get('components') or value.get('frameValueBytes'))
        sizes = [self.payload_size(p['typeDefinitionIndex']) if by_pointer(p) else None for p in parameters]
        returned = self.payload_size(result['typeDefinitionIndex']) if by_pointer(result) else None
        if any(size is not None and not 0 < size <= 64 for size in [*sizes, returned]):
            return None
        scalar = returned is None and result['identity'] != 'void'
        types = lambda method: [struct.unpack_from('<i', self.raw, self.pstart + (method['parameterStart'] + n) * 12 + 8)[0]
                                for n in range(method['parameterCount'])]
        candidates = []
        for n, entry in enumerate(slots):
            m = self.md['methods'][t['methodStart'] + n]
            if (entry == '-1' or m['index'] == callee['index'] or not m['flags'] & 0x10 or m['genericContainerIndex'] >= 0
                    or m['name'].startswith('.') or m['parameterCount'] != callee['parameterCount']
                    or m['returnTypeIndex'] != callee['returnTypeIndex'] or types(m) != types(callee)
                    or not self.method_accessible(m['flags'] & 7, ti, owner)):
                continue
            peer_slot = int(entry, 16)
            cb, blob, sh = self.functions.get(peer_slot, (None, None, None))
            if not cb or cb['typeSignature'] != original['typeSignature']:
                continue
            hop = forwarded_call(blob[cb['offset']:cb['offset'] + cb['bytes']], sizes, returned, scalar)
            if not hop:
                continue
            kind, index, type_i = hop
            if kind == 'direct':
                if (sh, index) != (segment, original['functionIndex']) or self.function_methods[sh, index] != [(callee['index'], slot)]:
                    continue
            elif index != slot or self.slot_methods[slot] != [callee['index']] or self.module_types[sh].get(type_i) != original['typeSignature']:
                continue
            candidates.append((m['index'], peer_slot, cb, sh))
        for method, peer_slot, cb, sh in sorted(candidates):
            target = self.source_call(owner, sh, ('direct', cb['functionIndex'], 0), True, (method, peer_slot))
            if target and target.get('static') and not target.get('constructor') and len(target.get('parameters', ())) == len(parameters):
                proof = dict(metadataMethodIndex=callee['index'], token=callee['token'], slot=slot, segmentSha256=segment,
                             functionIndex=original['functionIndex'], sha256=original['sha256'],
                             forwarders=[row[0] for row in sorted(candidates)])
                return dict(target, evidence=dict(target['evidence'], forwardedHiddenMethod=proof))
        return None

    def nonnull_receiver_factory(self, owner,sh,key,ti):
        """Bind a discarded source call result to a checked, non-null receiver."""
        from .wasm_call_forwarders import lazy_reference_source
        from .wasm_metadata_guards import rewrite
        from .wasm_record_structures import instructions, tree

        def verify(module, dispatch, visited):
            if len(visited)>=4:
                return None
            target=self.source_call(owner,module,dispatch,True)
            if (not target or not target['static'] or target['parameters'] or target.get('callAdapter')
                    or target['result'].get('typeDefinitionIndex')!=ti
                    or target['result']['storage']!='reference' or not target.get('methodInfoUnused')):
                return None
            pinned=target['evidence']
            holder,fn=pinned['segmentSha256'],pinned['functionIndex']
            if (holder,fn) in visited:
                return None
            body=self.modules[holder][fn]
            if body['bytes']>256:
                return None
            facts=[]
            code,_=instructions(self.module_bytes[holder][body['offset']:body['offset']+body['bytes']],
                                state_constants=True,typed_locals=True,object_abi=True)
            nodes=rewrite(tree(code),self.delegates.get(holder,{}).get('initializer'),self.resolver.usage,facts)
            initialized={row['address']:row['usage']['type'].get('typeDefinitionIndex')
                         for row in facts if row['usage']['kind']=='type-info'}

            def initializes(address,callee):
                known=self.class_initializers.get((holder,('direct',callee,0)))
                if known and address in initialized and initialized[address] in known['allowedTypes']:
                    return known['sourceHelper']

            def allocates(address,callee):
                known=self.allocators.get((holder,('direct',callee,0)))
                if known and known.get('kind','object')=='object' and initialized.get(address)==ti:
                    return known['sourceHelper']

            proof=lazy_reference_source(nodes,initializes,allocates)
            if not proof:
                return None
            if 'forwarded' in proof:
                forwarded=verify(holder,('direct',proof.pop('forwarded'),0),visited|{(holder,fn)})
                if not forwarded:
                    return None
                proof['forwarded']=forwarded
            else:
                declaring=initialized.get(proof['address'])
                field=self.layout_for(declaring,declaring,static_mode=True).get(proof['fieldOffset']) if declaring is not None else None
                if not field or field['storage']!='reference' or field.get('typeDefinitionIndex')!=ti:
                    return None
                proof['metadataFieldIndex']=field['metadataFieldIndex']
            return dict(proof,metadataMethodIndex=target['metadataMethodIndex'],source=pinned)

        try:
            return verify(sh,key,set())
        except (IndexError,KeyError,ValueError):
            return None

    def frame_receiver_snapshot(self, target):
        result = target.get('result', {})
        fields = result.get('components')
        ti = target.get('receiverTypeIndex')
        if (not fields or ti is None or target['static'] or target['parameters']
                or target.get('propertyKind') != 'get' or not self.value_type_definition(ti)
                or not target.get('methodInfoParameter', True)
                or any(target.get(k) for k in ('virtual', 'invoker', 'callAdapter', 'forwardedCall',
                                               'sharedBodyAliases', 'tableAliasEvidence', 'genericSpecification'))):
            return target
        from .wasm_frame_receivers import readonly_result_receiver
        from .wasm_state_methods import MEMORY

        result_size = self.payload_size(result['typeDefinitionIndex'])
        written = set()
        for at, field in fields.items():
            if field['storage'] not in MEMORY or field['storage'] == 'reference':
                return target
            written.update(range(at, at + (1 << MEMORY[field['storage']][1])))
        if not 0 < result_size <= 64 or written != set(range(result_size)):
            return target
        proof = target['evidence']
        body, data, segment = self.functions.get(proof['slot'], (None, None, None))
        if (not body or segment != proof['segmentSha256'] or body['sha256'] != proof['sha256']
                or body['functionIndex'] != proof['functionIndex']):
            return target
        size = self.payload_size(ti)
        if not 0 < size <= 64:
            return target
        reads = readonly_result_receiver(data[body['offset']:body['offset']+body['bytes']],
                                         body['typeSignature'], size, result_size)
        if not reads:
            return target
        accessors = self.writable_float_properties(ti)
        if accessors:
            return dict(target, frameReceiverSnapshot=dict(receiverBytes=size, resultBytes=result_size,
                                                           reads=reads, fields=accessors))
        return target

    def bound_calls(self, owner,module_sha,object_abi=False, *, opaque_results=True, value_properties=False,
                    frame_receiver_snapshots=False):
        def lookup(key):
            target=self.source_call(owner,module_sha,key,object_abi)
            if target is None:raise ValueError('State IR call target is not uniquely bound to source metadata: '+self.call_rejections.get((owner,module_sha,key,object_abi,None),'unknown')+' @ '+key[0]+' '+str(key[1]))
            if value_properties and 'parameters' in target:
                parameters = list(target['parameters'])
                proofs = []
                for n,p in enumerate(parameters):
                    if not p.get('frameValueBytes'):
                        continue
                    components = self.writable_float_properties(p['typeDefinitionIndex'])
                    if components:
                        parameters[n] = dict(p,components=components)
                        del parameters[n]['frameValueBytes']
                        proofs.append(dict(parameter=n,fields=[dict(offset=at,getter=f['getter'],setter=f['setter'])
                                                               for at,f in sorted(components.items())]))
                if proofs:
                    target = dict(target,parameters=parameters,evidence=dict(target['evidence'],valuePropertyArguments=proofs))
            if not opaque_results and (target.get('result',{}).get('storage')=='managed-i64'
                                       or target.get('result',{}).get('frameValueBytes') or any(p.get('frameValueBytes') for p in target.get('parameters',()))):
                # Without a complete frame proof a partial emitter must put its
                # throwing gap at the producer, before its value can escape.
                raise ValueError('State IR call target is not uniquely bound to source metadata: callee parameter or result type unsupported: struct @ '+key[0]+' '+str(key[1]))
            return self.frame_receiver_snapshot(target) if frame_receiver_snapshots else target
        return lookup
