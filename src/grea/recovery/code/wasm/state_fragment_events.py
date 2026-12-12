"""Delegates, events, store constructors, runtime-context callees and inlined bodies for state fragments.

Mixin of ``state_fragments._Prepare``; methods share the per-call state set up in its ``__init__``.
"""
import re
import struct
from collections import defaultdict

from grea.recovery.code.wasm.iterator_owners import is_iterator_name
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, exact_closed_parent, type_key
from grea.recovery.code.wasm.wasm_state_methods import MEMORY
from grea.recovery.code.wasm.wasm_value_abi import array_value_fields, wasm_type


class EventMethods:
    def is_delegate(self, ti):
        parent=self.md['types'][ti]['parentTypeIndex']
        return parent>=0 and self.resolver.registered_type(parent).get('name')=='System.MulticastDelegate'

    def core_delegate(self, ti):
        if not self.is_delegate(ti):
            return False
        parent = self.resolver.registered_type(self.md['types'][ti]['parentTypeIndex'])
        return self.assembly_of(parent['typeDefinitionIndex']) in ('mscorlib.dll', 'System.Private.CoreLib.dll')

    def source_memory(self, sh):
        from .wasm_memory_image import memory_contract
        return memory_contract(self.module_bytes[sh])

    def event_dispatch(self, sh, key):
        kind, fn, signature = key
        if kind == 'direct':
            cb = self.modules[sh].get(fn)
        else:
            cb, _, target_sh = self.functions.get(fn, (None, None, None))
            expected = signature if kind=='invoke' else self.module_types[sh].get(signature)
            if cb is None and kind=='invoke' and target_sh is not None:
                index = self.segment_slots[target_sh].get(fn)
                host = self.imports[target_sh].get(index)
                if host and host['signature']==expected:
                    cb = dict(functionIndex=index,typeSignature=expected,
                              **{'import':(host['module'],host['name'],tuple(expected['params']),tuple(expected['results']))})
            if not cb or cb['typeSignature'] != expected:
                raise ValueError('Unbound event dispatch table slot')
            sh = target_sh
        return sh, cb

    def event_cast(self, sh, key, sealed):
        from .wasm_event_accessors import checked_cast
        sh, cb = self.event_dispatch(sh, key)
        if not cb or cb['bytes'] > 96 or cb['typeSignature'] != dict(params=[0x7f]*2, results=[0x7f]):
            raise ValueError('Unbound event cast source or ABI')
        data = self.module_bytes[sh]
        proof = checked_cast(data[cb['offset']:cb['offset']+cb['bytes']],
                             lambda n: self.runtime_check(sh, ('direct', n, None), False),
                             lambda n: self.modules[sh].get(n, {}).get('typeSignature'), sealed)
        return dict(proof, segmentSha256=sh, functionIndex=cb['functionIndex'], sha256=cb['sha256'])

    def instance_event_update(self, method, sh, source, fields, parameters):
        from .wasm_event_accessors import update_shape
        event = self.event_of(method['index'])
        if event['static'] or event['declaringValueType'] or len(parameters) != 1 or parameters[0]['name'] != 'value':
            raise ValueError('Instance event update requires a reference owner and implicit value')
        offset, init, op, cast = update_shape(source, self.delegates.get(sh, {}).get('initializer'), self.resolver.usage)
        handler = self.resolver.registered_type(event['sourceTypeIndex'])
        usage = init['usage']
        if usage['kind'] != 'type-info' or type_key(usage['type']) != type_key(handler):
            raise ValueError('Delegate field, event and cast type identities differ')
        return self.event_update(event, fields.get(offset), sh, op, cast, initialized=init)

    def event_update(self, event, field, sh, op, cast, **type_binding):
        from .wasm_event_accessors import render
        owner = event['declaringTypeIndex']
        handler = self.resolver.registered_type(event['sourceTypeIndex'])
        if (not field or field.get('sourceEventIndex') != event['eventIndex'] or field.get('sourceEventToken') != event['token']
                or field['sourceName'] != event['name'] or field['declaringTypeIndex'] != owner
                or field['sourceFieldVisibility'] != 1 or field['sourceFieldReadonly'] or field['storage'] != 'reference'
                or type_key(self.resolver.registered_type(field['sourceTypeIndex'])) != type_key(handler)):
            raise ValueError('Delegate field, event and cast type identities differ')
        operation = self.source_call(owner, sh, op, True)
        expected = 'Combine' if event['operation'] == 'add' else 'Remove'
        if (not operation or operation.get('owner') != 'System.Delegate' or operation['name'] != expected
                or not operation['static'] or len(operation['parameters']) != 2):
            raise ValueError('Wrong delegate operation for original event accessor')
        core = self.md['methods'][operation['metadataMethodIndex']]['declaringType']
        if (self.assembly_of(core) not in ('mscorlib.dll', 'System.Private.CoreLib.dll')
                or any(p.get('typeDefinitionIndex') != core or p.get('byRef') or p['storage'] != 'reference'
                       for p in operation['parameters'] + [operation['result']])):
            raise ValueError('Delegate operation must take and return core delegate references')
        self.source_memory(sh)
        sealed = bool(self.md['types'][handler.get('definition', handler)['typeDefinitionIndex']]['flags'] & 0x100)
        return render(event, field, operation, self.event_cast(sh, cast, sealed), **type_binding)

    def shared_event(self, method, t):
        from .owner_declarations import method_rows
        from .wasm_event_accessors import update_shape
        from .wasm_shared_bodies import GenericOwner
        from .wasm_shared_events import effective_entries, specialization_bindings, table_binding, template_field
        from .wasm_rgctx_statics import class_lookup_body
        index, owner = method['index'], t['index']
        self.index_class_instantiations()
        if index in self.unbound_shared_methods:
            raise ValueError('Shared event has an ambiguous or missing registered function')
        event = self.event_of(index)
        decl = GenericOwner(t,self.raw,self.md,self.resolver,self.descriptor)
        signature = method_rows(self.md,t,self.blocks[owner])[index-t['methodStart']]['signature']
        if event['static'] or event['declaringValueType'] or not re.search(r'\svalue\) \{ \}$',signature):
            raise ValueError('Shared event requires an instance reference owner and implicit value')
        handler = self.resolver.registered_type(event['sourceTypeIndex'])
        def check_params(td):
            if td.get('byRef') or td.get('pinned') or td.get('methodParameter'):
                raise ValueError('Unsupported shared delegate parameter')
            if 'genericParameterIndex' in td:
                decl.parameter(td)
            for a in td.get('arguments',[]):
                check_params(a)
            if 'element' in td:
                check_params(td['element'])
        check_params(handler)
        entries = effective_entries(self.spec_entries[index],self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,self.imports,self.binding_imports)
        specs = specialization_bindings(self.event_specs[index], {n for n,_,_,_ in entries}, len(decl.params),
                                       self.method_spec,self.closed_reference,self.sharing_proofs)
        fields = self.layout_for(owner,owner)
        field = lifted = None
        implementations = []
        for (n,slot,sh,fn),shadowed in entries.items():
            cb = self.modules[sh][fn]
            if cb['bytes'] > 512:
                raise ValueError('Shared event update exceeds source proof budget')
            source = self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']]
            offset, ctx, op, cast = update_shape(source, shared=True)
            used, context = self.class_context(owner,ctx['contextIndex'],'class')
            if type_key(used) != type_key(handler):
                raise ValueError('Shared event cast selects a different RGCTX delegate class')
            for key in (op,cast,ctx['lookup']):
                target, _ = self.event_dispatch(sh,key)
                if sh != target:
                    if not self.image.initialization_evidence:
                        raise ValueError('Cross-segment shared event lacks a bound source memory')
                    table_binding(self.binding_imports[sh],self.binding_imports[target])
            lookup_sh, lookup = self.event_dispatch(sh,ctx['lookup'])
            if not lookup or lookup['bytes'] > 64 or lookup['typeSignature'] != dict(params=[127]*2,results=[127]):
                raise ValueError('Unproven generic event class lookup ABI')
            data = self.module_bytes[lookup_sh]
            init = class_lookup_body(data[lookup['offset']:lookup['offset']+lookup['bytes']])
            review = self.runtime_checks.get((lookup_sh,init))
            if not review or review['kind'] != 'class-metadata-init':
                raise ValueError('Missing source class initialization proof for shared event')
            context.update(classLookup=dict(segmentSha256=lookup_sh,functionIndex=lookup['functionIndex'],sha256=lookup['sha256']),
                           classInitialization=review['sourceHelper'])
            selected = fields.get(offset)
            layout = dict(kind='registered-instance-offset')
            if selected is None:
                objects = [row for row in self.md['types'] if row['name']=='Object' and row['namespace']=='System'
                           and self.assembly_of(row['index']) in ('mscorlib.dll','System.Private.CoreLib.dll')]
                if len(objects) != 1:
                    raise ValueError('Missing unique source object header')
                selected, layout = template_field(decl,self.raw,self.image,self.registration,self.blocks[owner],event,offset,objects[0])
            body = self.event_update(event,selected,sh,op,cast,context=context)
            if field and (field['metadataFieldIndex'] != selected['metadataFieldIndex'] or body['source'] != lifted['source']):
                raise ValueError('Shared event specializations have different managed effects')
            field, lifted = selected, body
            implementations.append(dict(methodSpecIndex=n,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                                        shadowedForwarders=shadowed,layout=layout,update=body['stateIR']['operations'][0]))
        first = implementations[0]
        return dict(lifted,type=self.md['qualifiedNames'][owner],typeIndex=owner,metadataMethodIndex=index,
                    token=method['token'],signature=signature,qualifiedSignature=signature,
                    **{k:first[k] for k in ('slot','segmentSha256','functionIndex','sha256')},
                    sharedImplementations=implementations,sharedSpecifications=specs,fieldBindings=[field],
                    parameterBindings=[dict(sourceName='value',nativeName='value')],fragment=f'fragments/{index}.cs.txt')

    def virtual_slot_method(self, type_index,slot):
        """The virtual method a class type declares or inherits for a vtable slot, or None."""
        current=type_index;depth=0
        while type(current)is int and 0<=current<len(self.md['types']) and depth<32:
            t=self.md['types'][current]
            if t['genericContainerIndex']>=0 or t['flags']&0x20:return None
            declared=[x for x in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if x['flags']&0x40 and x['slot']==slot]
            if len(declared)>1:return None
            if declared:return declared[0]['index']
            parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1
        return None

    def method_group(self, owner,mi):
        key=owner,mi
        if key not in self.group_cache:
            from grea.recovery.code.wasm.owner_lowering import bind_method_group
            def base_of(ti):
                parent=self.md['types'][ti]['parentTypeIndex']
                return self.definition_of(parent)if parent>=0 else None
            # Inside an open generic class a plain MethodDef of that class is its own instance member (`this.M`).
            own=0<=mi<len(self.md['methods']) and self.md['methods'][mi]['declaringType']==owner and not self.md['methods'][mi]['flags']&0x10
            from grea.recovery.code.wasm.wasm_state_ir import csharp_type
            try:self.group_cache[key]=bind_method_group(self.md,owner,mi,(lambda ti:csharp_type(self.resolver.name(ti)) or '') if own and self.md['types'][owner]['genericContainerIndex']>=0 else self.resolver.name,
                                                   base_of,self.method_accessible,declaring_instantiation=owner if own else None)
            except ValueError as error:self.group_cache[key]=str(error)
        if isinstance(self.group_cache[key],str):raise ValueError(self.group_cache[key])
        return self.group_cache[key]

    def closed_delegate_group(self, owner,mi,receiver_type,delegate_type,arguments,usage=None,receiver_arguments=None):
        from .generic_declarations import type_parameters
        from .owner_lowering import bind_method_group, exact_delegate_overload
        if delegate_type is None or not self.is_delegate(delegate_type):
            raise ValueError('Delegate allocation lacks its original managed type')
        declaration=self.md['types'][delegate_type]
        def instance_args(ti,value):
            if isinstance(value,int):
                td=self.resolver.type(value)
                if td.get('definition',{}).get('typeDefinitionIndex')!=ti:
                    raise ValueError('Delegate constructed type differs from its registration')
                return td['arguments']
            return value or ()
        args=instance_args(delegate_type,arguments)
        if not isinstance(args,(tuple,list)) or len(type_parameters(self.raw,declaration))!=len(args):
            raise ValueError('Delegate allocation differs from its closed source type')
        invokes=[m for m in self.md['methods'][declaration['methodStart']:declaration['methodStart']+declaration['methodCount']]
                 if m['name']=='Invoke' and m['flags']&0x40 and not m['flags']&0x10 and m['genericContainerIndex']<0]
        if len(invokes)!=1:
            raise ValueError('Delegate lacks a unique source Invoke signature')
        def signature(index,classes):
            m=self.md['methods'][index]
            start,count=m['parameterStart'],m['parameterCount']
            if count and (start<0 or (start+count)*12>self.psize):
                raise ValueError('Delegate parameter outside metadata')
            ids=[m['returnTypeIndex'],*(struct.unpack_from('<i',self.raw,self.pstart+12*n+8)[0] for n in range(start,start+count))]
            values=[self.resolver.registered_type(i) for i in ids]
            if any(v.get('byRef') or v.get('pinned') for v in values):
                raise ValueError('By-reference delegate overload requires exact modifier binding')
            return [self.substitute(v,(classes,[])) for v in values] if classes else values
        def base(ti):
            parent=self.md['types'][ti]['parentTypeIndex']
            return self.definition_of(parent) if parent>=0 else None
        if usage is not None:
            definition,classes,method_args=self.method_spec(usage['methodSpecIndex'])
            cm=self.md['methods'][mi]
            if (usage['kind']=='generic-method' and definition==mi and usage['metadataMethodIndex']==mi and cm['flags']&0x10
                    and cm['genericContainerIndex']<0 and not method_args and classes and receiver_type is None
                    and self.md['types'][cm['declaringType']]['genericContainerIndex']>=0):
                # `new D(Holder<A, B>.Method)`: a static method of a closed generic class.
                from .wasm_generic_facts import closed
                from .wasm_state_ir import csharp_type
                declaring=cm['declaringType']
                rendered=[csharp_type(a.get('name','')) for a in classes]
                if (len(classes)!=len(type_parameters(self.raw,self.md['types'][declaring])) or not all(closed(a) for a in classes)
                        or None in rendered or self.md['types'][declaring]['declaringIl2CppTypeIndex']>=0):
                    raise ValueError('Delegate MethodSpec names a static method of a class that is not closed')
                if arguments_key(signature(mi,classes))!=arguments_key(signature(invokes[0]['index'],args)):
                    raise ValueError('Delegate MethodSpec differs from its Invoke signature')
                group=bind_method_group(self.md,owner,mi,lambda ti:csharp_type(self.resolver.name(ti)),base,self.method_accessible,
                                        declaring_instantiation=declaring)
                return dict(group,owner=group['owner']+'<'+', '.join(rendered)+'>',
                            genericMethodBinding=dict(methodSpecIndex=usage['methodSpecIndex'],receiverTypeIndex=declaring,
                                classArguments=[a['name'] for a in classes],delegateTypeIndex=delegate_type,invokeMethodIndex=invokes[0]['index']))
            if (usage['kind']!='generic-method' or definition!=mi or usage['metadataMethodIndex']!=mi
                    or cm['flags']&0x10 or cm['genericContainerIndex']>=0 or method_args or not classes
                    or receiver_type!=cm['declaringType'] or arguments_key(classes)!=arguments_key(instance_args(receiver_type,receiver_arguments))
                    or len(classes)!=len(type_parameters(self.raw,self.md['types'][receiver_type]))):
                raise ValueError('Delegate MethodSpec differs from its actual receiver')
            if arguments_key(signature(mi,classes))!=arguments_key(signature(invokes[0]['index'],args)):
                raise ValueError('Delegate MethodSpec differs from its Invoke signature')
            from .wasm_state_ir import csharp_type
            group=bind_method_group(self.md,owner,mi,lambda ti:csharp_type(self.resolver.name(ti)),base,self.method_accessible,
                                    declaring_instantiation=receiver_type)
            return dict(group,genericMethodBinding=dict(methodSpecIndex=usage['methodSpecIndex'],receiverTypeIndex=receiver_type,
                        classArguments=[a['name'] for a in classes],delegateTypeIndex=delegate_type,invokeMethodIndex=invokes[0]['index']))
        return bind_method_group(self.md,owner,mi,self.resolver.name,base,self.method_accessible,
            select_overload=lambda method,named:exact_delegate_overload(method,named,invokes[0],delegate_type,receiver_type,signature,args))

    def static_delegate_matches(self, owner, method_index, invoke_index):
        group = self.method_group(owner,method_index)
        return group['static'] and self.delegate_signature(method_index)==self.delegate_signature(invoke_index)

    def noop_function(self, sh,fn,depth=0):
        """Body is `end`, or argument pushes then a call to another such body (empty base ctors)."""
        key=sh,fn
        if key in self.noop_cache:return self.noop_cache[key]
        self.noop_cache[key]=False
        cb=self.modules.get(sh,{}).get(fn)
        if not cb or cb['bytes']>48 or depth>8:return False
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        try:code,_=instructions(self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
        except (ValueError,IndexError):return False
        code=[r for r in code if r!=(0x0f,)]
        # A constant-address load that is dropped has no effect (write-barrier remnants).
        while len(code)>=3 and code[0][0]==0x41 and code[1]==(0x28,2,0) and code[2]==(0x1a,):code=code[3:]
        pushes=0
        while pushes<len(code) and code[pushes][0]in (0x20,0x41):pushes+=1
        if code==[(0x0b,)]:self.noop_cache[key]=True
        elif len(code)==pushes+2 and code[pushes][0]==0x10 and code[-1]==(0x0b,) and code[0]==(0x20,0):
            callee=self.modules[sh].get(code[pushes][1])
            self.noop_cache[key]=bool(callee) and len(callee['typeSignature']['params'])==pushes and not callee['typeSignature']['results'] and self.noop_function(sh,code[pushes][1],depth+1)
        return self.noop_cache[key]

    def store_constructors(self, owner, ti):
        """Accessible constructors whose entire registered implementation only initializes fields."""
        from .wasm_record_structures import instructions
        from .wasm_state_ir import csharp_type
        from .wasm_store_constructors import store_pattern
        if ti not in self.blocks or self.md['types'][ti]['genericContainerIndex'] >= 0:
            return ()
        t = self.md['types'][ti]
        name = self.resolver.name(ti)
        enclosing = self.by_val.get(t['declaringIl2CppTypeIndex'])
        if enclosing is not None and not self.within(owner, enclosing) and t['flags'] & 7 != 2:
            return ()
        if is_iterator_name(t['name']):
            if enclosing is None or not self.within(owner,enclosing):
                return ()
            name = self.resolver.name(enclosing)+'.GreaSourceType'+str(ti)
        if csharp_type(name) is None:
            return ()
        slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        methods = self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
        if len(slots) != len(methods):
            return ()
        matches = []
        for m,slot in zip(methods,slots):
            if (slot=='-1' or m['name']!='.ctor' or not 1<=m['parameterCount']<=8 or m['flags']&0x10
                    or m['genericContainerIndex']>=0 or not (self.within(owner,ti) or m['flags']&7 in (3,5,6)
                    and self.method_accessible(m['flags']&7,ti,owner))):
                continue
            cb,data,sh = self.functions.get(int(slot,16),(None,None,None))
            if not cb or cb['bytes']>192:
                continue
            try:
                parameters = [self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+n*12+8)[0],owner)
                              for n in range(m['parameterStart'],m['parameterStart']+m['parameterCount'])]
                abi = dict(params=[0x7f,*map(wasm_type,parameters),0x7f],results=[])
                code, locals_ = instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
            except (ValueError,IndexError,struct.error):
                continue
            if locals_ or cb['typeSignature']!=abi or any(p.get('byRef') or p['storage'] not in MEMORY for p in parameters):
                continue
            stores = store_pattern(code,parameters)
            if not stores or any(read is None and (op,align)!=(MEMORY[parameters[p]['storage']][2],MEMORY[parameters[p]['storage']][1])
                                 for p,read,(op,align,_) in stores):
                continue
            matches.append(dict(metadataMethodIndex=m['index'],type=name,parameters=parameters,stores=stores,
                                evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])))
        return matches

    def single_store_constructor(self, owner, ti, op, align, offset):
        matches = [dict(c,parameter=c['parameters'][0]) for c in self.store_constructors(owner,ti)
                   if c['stores']==[(0,None,(op,align,offset))]]
        return matches[0] if len(matches)==1 else None

    def dropped_generic_constructor(self, owner, definition, arguments, usage):
        """The dropped MethodSpec identifies an empty original constructor of this exact allocation."""
        if not usage or usage.get('kind')!='generic-method' or usage.get('name')!='.ctor' or usage.get('methodArguments'):
            return None
        index = usage['metadataMethodIndex']
        method = self.md['methods'][index]
        if (method['declaringType']!=definition or method['name']!='.ctor' or method['flags']&0x10 or method['parameterCount'] or
                method['genericContainerIndex']>=0 or not self.method_accessible(method['flags']&7,definition,owner)):
            return None
        spec_index = usage['methodSpecIndex']
        original, class_args, method_args = self.method_spec(spec_index)
        if original!=index or method_args or arguments_key(class_args)!=arguments_key(self.closed_class_arguments(definition,arguments)):
            return None
        abi = dict(params=[0x7f,0x7f], results=[])
        slot = self.generic_slots.get(spec_index)
        body, _, segment = self.functions.get(slot,(None,None,None))
        shared = {}
        if slot is None and class_args and all(self.closed_reference(a) for a in class_args):
            # A closed MethodSpec may have no dedicated table entry. Prove that
            # its reference-shared registration resolves to one active empty body.
            entries = self.active_context_implementation(dict(usage, classArguments=class_args), abi)
            if entries:
                registered, slot, segment, fn = min(entries)
                body = self.modules[segment][fn]
                shared = dict(implementationMethodSpecIndex=registered, sharedImplementations=[
                    dict(methodSpecIndex=s, slot=table_slot, shadowedForwarders=shadowed)
                    for (s, table_slot, _, _), shadowed in sorted(entries.items())])
        if not body or body['typeSignature']!=abi or not self.noop_function(segment,body['functionIndex']):
            return None
        return dict(metadataMethodIndex=index,evidence=dict(methodSpecIndex=spec_index,segmentSha256=segment,
                    slot=slot,functionIndex=body['functionIndex'],sha256=body['sha256'],**shared))

    def trivial_constructor(self, owner,ti):
        """`new T()` whose accessible parameterless constructor compiles to nothing (LLVM inlined it away)."""
        key=owner,ti
        if key in self.trivial_cache:return self.trivial_cache[key]
        self.trivial_cache[key]=None
        if type(ti)is not int or not 0<=ti<len(self.md['types']) or ti not in self.blocks:return None
        t=self.md['types'][ti]
        zero=[(n,m)for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])if m['name']=='.ctor'and not m['flags']&0x10 and m['parameterCount']==0]
        if len(zero)!=1:return None
        n,m=zero[0];vis=m['flags']&7
        if not (ti==owner or self.within(owner,ti) or vis==6 or vis in (3,5) and self.assembly_of(ti)==self.assembly_of(owner)):return None
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if n>=len(slots) or slots[n]=='-1':return None
        cb,_,sh=self.functions.get(int(slots[n],16),(None,None,None))
        if not cb or not self.noop_function(sh,cb['functionIndex']):return None
        self.trivial_cache[key]=dict(metadataMethodIndex=m['index'],identity=self.descriptor(t['byvalTypeIndex'],owner)['identity'],evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return self.trivial_cache[key]

    def active_context_implementation(self, usage, signature):
        """Check a live shared implementation against each compatible registered table entry."""
        from .wasm_shared_events import effective_entries
        definition = usage['metadataMethodIndex']
        source_arguments = usage['classArguments']
        self.index_class_instantiations()
        compatible = [row for row in self.spec_entries[definition] if self.shares(self.method_spec(row[0])[1],source_arguments)]
        exact = [row for row in compatible if row[0]==usage['methodSpecIndex']]
        try:
            entries = effective_entries(exact or compatible,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,
                                        self.imports,self.binding_imports,abi=signature)
        except ValueError:
            return None
        if len({(segment,fn) for _,_,segment,fn in entries}) != 1 or (any(entries.values()) and not self.image.initialization_evidence):
            return None
        return entries

    def projected_context(self, owner, segment, address, offset, indirect_type):
        from .wasm_projected_calls import projected_parameters
        from .wasm_record_structures import instructions
        from .wasm_state_frames import strip_dispatch_register

        try:
            usage = self.resolver.usage(address)
            if usage.get('kind') != 'generic-method' or not usage['classArguments'] or usage['methodArguments']:
                return None
            method = self.md['methods'][usage['metadataMethodIndex']]
            flags = method['flags']
            if flags & 0x10 or flags & 0x40 and not (flags & 0x20 or self.md['types'][method['declaringType']]['flags'] & 0x100):
                return None
            slot = self.generic_slots.get(usage['methodSpecIndex'])
            body, module, origin = self.functions.get(slot, (None, None, None))
            if not body or origin != segment or body['bytes'] > 256:
                return None
            abi = body['typeSignature']
            dispatch = self.module_types[segment].get(indirect_type)
            if not dispatch or abi['results'] != dispatch['results'] or len(abi['params']) != method['parameterCount'] + 2:
                return None
            source = module[body['offset']:body['offset'] + body['bytes']]
            code, _ = instructions(source, state_constants=True, typed_locals=True, object_abi=True)
            pushes = projected_parameters(strip_dispatch_register(code), len(abi['params']) - 1, offset, indirect_type)
            if not pushes or len(pushes) + 1 != len(dispatch['params']):
                return None
            target = self.generic_call(owner, segment, ('direct', body['functionIndex'], 0), usage)
            if (target.get('callAdapter') or target.get('constructor') or target['result'].get('components')
                    or any(p.get('byRef') or p.get('components') for p in target['parameters'])):
                return None
        except (ValueError, KeyError, IndexError):
            return None
        return dict(target=target, pushes=pushes, evidence=dict(segmentSha256=segment,
                    functionIndex=body['functionIndex'], sha256=body['sha256'], tableSlot=slot,
                    methodSpecIndex=usage['methodSpecIndex'], usageAddress=address, rgctxOffset=offset,
                    fields=[dict(opcode=load[0],alignment=load[1],offset=load[2]) for kind,load in pushes if kind=='field']))

    def rgctx_call(self, owner,usage,offset,nargs,signature,*,method_context=False):
        """M's shared body must be: push params/constants; M->klass->rgctx_data[offset] as the
        callee MethodInfo; call through its method pointer; return. Then the caller's inlined
        sequence is a call to M itself."""
        pass
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        from grea.recovery.code.wasm.wasm_state_frames import strip_dispatch_register
        from grea.recovery.code.wasm.wasm_context_callees import forwarder_stores, forwarder_tail
        if usage.get('kind')!='generic-method':raise ValueError('Object IR RGCTX base is not a generic method spec')
        if self.spec_functions is None:
            self.spec_functions=defaultdict(list)
            for key,specs in self.generic_specs.items():
                for c in specs:self.spec_functions[c].append(key)
        if method_context:
            try:
                return self.context_callee(owner,usage,offset,nargs,signature,self.spec_functions,method_context=True)
            except ValueError:
                forwarder = self.inlined_method_context_forwarder(owner, usage, offset, nargs, signature)
                if forwarder:
                    return forwarder
                raise
        def chain(code,pos,mi):
            if code[pos:pos+3]!=[(0x20,mi),(0x28,2,16),(0x28,2,96)]:return None,pos
            pos+=3;at=0
            if pos+1<len(code) and code[pos][0]==0x41 and code[pos+1]in ((0x6a,),(0x6b,)):at=code[pos][1]if code[pos+1]==(0x6a,)else -code[pos][1];pos+=2
            if pos<len(code) and code[pos][:2]==(0x28,2):return at+code[pos][2],pos+1
            return None,pos
        candidates=list(self.spec_functions.get(usage['methodSpecIndex'],()))
        if not usage['methodArguments']:
            # Closed specs share the canonical (object-shared) implementation.
            candidates+=sorted(self.shared_accessor_bodies(usage['metadataMethodIndex'],usage['classArguments'])-set(candidates))
        for sh,fn in candidates:
            cb=self.modules.get(sh,{}).get(fn)
            if not cb or cb['bytes']>256:continue
            params=cb['typeSignature']['params'];mi=len(params)-1
            if mi<0:continue
            try:code,_=instructions(self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
            except (ValueError,IndexError):continue
            original = strip_dispatch_register(code)
            code=[r for r in original if r!=(0x0f,)]
            pushes=[]
            for r in code[:nargs]:
                if r[0]==0x20 and r[1]<mi:pushes.append(('param',r[1]))
                elif r[0]==0x41:pushes.append(('const',r[1]))
                else:break
            if len(pushes)!=nargs:continue
            a,pos=chain(code,nargs,mi)
            b,pos=chain(code,pos,mi) if a==offset else (None,pos)
            if b!=offset or code[pos:pos+1]!=[(0x28,2,4)] or code[pos+1:pos+2]==[] or code[pos+1][0]!=0x11 or code[-1:]!=[(0x0b,)]:continue
            # A pure tail must recur in the caller; a void M may only drop its callee's result (Add -> TryInsert).
            tail=code[pos+2:-1]
            if not forwarder_tail(tail,cb['typeSignature']['results'],signature['results']):
                if (not cb['typeSignature']['results'] and not signature['results'] and
                        pushes==[('param',i) for i in range(nargs)] and code[pos+1][2]==0 and
                        self.module_types[sh].get(code[pos+1][1])==signature and
                        original in (code,code[:-1]+[(0x0f,),(0x0b,)]) and not usage['methodArguments']):
                    unused = [i for i in range(nargs, mi) if (0x20,i) not in original]
                    stores=forwarder_stores(tail,nargs,params[:-1],unused=unused)
                    slots = {self.generic_slots.get(usage['methodSpecIndex'])}
                    if stores and usage['methodSpecIndex'] not in self.generic_slots:
                        # A fully inlined closed instantiation may have no pointer. Require
                        # every compatible registered instantiation to resolve to one body.
                        slots = {self.generic_slots.get(spec_id) for site in self.closed_accessor_bodies(usage['metadataMethodIndex'],usage['classArguments'])
                                 for spec_id in self.generic_specs.get(site, ()) if self.method_spec(spec_id)[0] == usage['metadataMethodIndex']
                                 and not self.method_spec(spec_id)[2] and self.shares(self.method_spec(spec_id)[1],usage['classArguments'])}
                    canonical = {(entry[2],entry[0]['functionIndex']) if entry else None for entry in (self.functions.get(slot) for slot in slots)}
                    if stores and canonical == {(sh,fn)}:
                        target=self.generic_call(owner,sh,('direct',fn,0),usage)
                        if (not target['static'] and not target.get('constructor') and not target.get('callAdapter') and
                                len(target['parameters'])==mi-1 and target['result']['identity']=='void' and
                                all(not p.get('byRef') and not p.get('components') for p in target['parameters'])):
                            proof=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                                       stores=[dict(parameter=p,opcode=w[0],alignment=w[1],offset=w[2]) for p,w in stores])
                            if unused:
                                # The whole closed body is the proved call and these stores.
                                # A reference absent from both has no observable value.
                                if (self.md['methods'][usage['metadataMethodIndex']]['flags'] & 0x40 or
                                        any(params[i]!=0x7f or target['parameters'][i-1]['storage']!='reference' for i in unused)):
                                    continue
                                proof['unusedReferenceParameters']=unused
                            return dict(target=target,pushes=pushes,parameters=mi,receiverStores=stores,evidence=proof)
                # The public getter performs a void call and returns a field from the same receiver.
                if (pushes!=[('param',0)] or mi!=1 or cb['typeSignature']!=dict(params=[127,127],results=[127]) or
                        signature!=dict(params=[127,127],results=[]) or self.module_types[sh].get(code[pos+1][1])!=signature or
                        original not in (code,code[:-1]+[(0x0f,),(0x0b,)]) or code[pos+1][2]!=0 or
                        len(tail)!=2 or tail[0]!=(0x20,0) or tail[1][:2]!=(0x28,2) or tail[1][2]<8 or tail[1][2]%4 or
                        usage['methodArguments']):
                    continue
                proof=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],fieldOffset=tail[1][2])
                if self.closed_accessor_bodies(usage['metadataMethodIndex'],usage['classArguments'])!={(sh,fn)}:
                    active = self.active_context_implementation(usage, cb['typeSignature'])
                    if not active or {(segment,index) for _,_,segment,index in active}!={(sh,fn)}:
                        continue
                    # The native callee's accessibility is checked inside the
                    # original getter. The foreign caller still uses the getter.
                    declaring=self.md['methods'][usage['metadataMethodIndex']]['declaringType']
                    bound=self.context_callee(declaring,usage,offset,nargs,signature,self.spec_functions)
                    context = bound['evidence']
                    callee = bound['calleeUsage']
                    implementations = []
                    for s in self.generic_specs[context['segmentSha256'],context['functionIndex']]:
                        definition,classes,methods=self.method_spec(s)
                        if definition==callee['metadataMethodIndex'] and self.shares(classes,callee['classArguments']) and self.shares(methods,callee['methodArguments']):
                            implementations.append(s)
                    if not implementations:
                        continue
                    proof.update(methodSpecIndex=usage['methodSpecIndex'],getterAbi=cb['typeSignature'],
                                 contextCallee=dict(context,abi=signature,implementedMethodSpecs=sorted(set(implementations))),
                                 activeImplementations=[dict(methodSpecIndex=s,tableSlot=slot,shadowedForwarders=f)
                                                        for (s,slot,_,_),f in sorted(active.items())])
                target=self.generic_call(owner,sh,('direct',fn,0),usage)
                if target.get('propertyKind')!='get' or target['static'] or target['parameters'] or target['result']['storage']!='reference':
                    continue
                return dict(target=target,pushes=pushes,parameters=mi,receiverField=tail[1],evidence=proof)
            target=self.generic_call(owner,sh,('direct',fn,0),usage)
            return dict(target=target,pushes=pushes,parameters=mi,tail=tail,evidence=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256']))
        return self.context_callee(owner,usage,offset,nargs,signature,self.spec_functions)

    def inlined_method_context_forwarder(self, owner, usage, offset, nargs, signature):
        """Reconstitute an accessible generic wrapper around its private method-context call."""
        from .wasm_context_callees import method_context_forwarder
        from .wasm_generic_facts import closed
        from .wasm_record_structures import instructions
        from .wasm_shared_events import effective_entries
        from .wasm_state_frames import strip_dispatch_register

        definition = usage['metadataMethodIndex']
        method = self.md['methods'][definition]
        declaring = method['declaringType']
        args = usage['methodArguments']
        if (usage['classArguments'] or not args or not all(closed(a) and self.closed_reference(a) for a in args)
                or method['flags'] & 0x0c50 or not self.method_accessible(method['flags'] & 7, declaring, owner)):
            return None
        try:
            inner = self.context_callee(declaring, usage, offset, nargs, signature, self.spec_functions, method_context=True)
            target = inner['target']
            if (target['receiverTypeIndex'] != declaring or target['static'] or target.get('virtual')
                    or self.method_accessible(self.md['methods'][target['metadataMethodIndex']]['flags'] & 7, declaring, owner)):
                return None
            rows = []
            for spec, inst in self.method_context_specs[definition]:
                if spec in self.generic_slots and self.shares(self.method_spec(spec)[2], args):
                    rows.extend((spec, inst, sh, fn) for sh, fn in self.spec_functions.get(spec, ()))
                    if self.generic_slots[spec] is None:
                        return None
            exact = [row for row in rows if row[0] == usage['methodSpecIndex']]
            if not rows:
                return None
            sh, fn = (exact or rows)[0][2:]
            abi = self.modules[sh][fn]['typeSignature']
            entries = effective_entries(exact or rows, self.generic_slots, self.functions, self.modules,
                                        self.module_bytes, self.module_types, self.imports, self.binding_imports, abi=abi)
            implementations = {(sh, fn) for _, _, sh, fn in entries}
            if len(implementations) != 1 or any(entries.values()) and not self.image.initialization_evidence:
                return None
            sh, fn = implementations.pop()
            body = self.modules[sh][fn]
            if body['bytes'] > 256 or abi['results'] != signature['results']:
                return None
            start = body['offset']
            code, locals_ = instructions(self.module_bytes[sh][start:start+body['bytes']],
                                         state_constants=True, typed_locals=True, object_abi=True)
            for index, binding in enumerate(self.binding_imports.get(sh, {}).get('globals', ())):
                if binding == dict(module='wasm_split', name='__wasm_split_waitTableId', type=127, mutable=1):
                    code = strip_dispatch_register(code, index)
            call = next((row for row in code if row[0] == 0x11), None)
            if locals_ or call is None or self.module_types[sh].get(call[1]) != signature:
                return None
            pushes = method_context_forwarder(code, abi['params'], call[1], offset, nargs)
            if not pushes or pushes[0] != ('param', 0):
                return None
            wrapper = self.generic_call(owner, sh, ('direct', fn, 0), usage)
            if (wrapper.get('callAdapter') or len(wrapper['parameters']) != len(abi['params'])-2
                    or wrapper['result'].get('components') or wrapper['result'].get('frameValueBytes')
                    or any(p.get('byRef') or p.get('components') or p.get('frameValueBytes') for p in wrapper['parameters'])):
                return None
            return dict(target=wrapper, pushes=pushes, parameters=len(abi['params'])-1, tail=[],
                        evidence=dict(segmentSha256=sh, functionIndex=fn, sha256=body['sha256'],
                                      methodSpecIndex=usage['methodSpecIndex'], contextCallee=inner['evidence'],
                                      activeMethodSpecs=sorted({spec for spec, _, _, _ in entries})))
        except (ValueError, KeyError, IndexError):
            return None

    def context_callee(self, owner,usage,offset,nargs,signature,spec_functions,*,method_context=False):
        """M's inlined body computes further arguments before the call (AddRange -> InsertRange(Count, items)),
        so the call is not M. The slot itself names the callee: entry `offset` of the context of M's declaring
        class is a MethodSpec over that class's own parameters, closed here by M's class arguments. The values
        the caller pushed are that callee's receiver and parameters; its registered body proves the call ABI."""
        from grea.recovery.code.wasm.wasm_context_callees import closed_callee_arguments
        pass
        reason='Object IR RGCTX call: inlined method is not a proven forwarder'
        m=self.md['methods'][usage['metadataMethodIndex']];ti=m['declaringType'];t=self.md['types'][ti];cargs=usage['classArguments']
        container=(m if method_context else t)['genericContainerIndex']
        if not self.class_context or offset<0 or offset%4 or container<0:raise ValueError(reason)
        try:spec,proof=self.class_context(ti,offset//4,'method',method=m['index']) if method_context else self.class_context(ti,offset//4,'method')
        except ValueError as error:raise ValueError(reason+'; context slot: '+str(error))
        definition,class_inst,method_inst=self.method_spec(spec);cm=self.md['methods'][definition]
        if method_context:
            # The context slot is expressed in the enclosing MethodDef's own MVARs.
            # A closed MethodInfo supplies their actual types at this call site.
            if class_inst or not method_inst or cm['genericContainerIndex']<0 or cargs:
                raise ValueError('Method context callee needs a method-only instantiation')
            closed_methods=closed_callee_arguments(method_inst,container,usage['methodArguments'],parameter_kind=30)
            closed_args=[]
            if self.method_context_specs is None:
                self.method_context_specs=defaultdict(list)
                rows=self.image.words(self.resolver.spec_table,self.resolver.spec_count*3)
                for n,(definition_index,ci,mi) in enumerate(zip(rows[::3],rows[1::3],rows[2::3])):
                    if ci==0xffffffff and mi!=0xffffffff:
                        self.method_context_specs[definition_index].append((n,mi))
            exact=[]
            candidates=set()
            for n,inst in self.method_context_specs[definition]:
                if inst not in self.inst_args:
                    try:self.inst_args[inst]=self.resolver.inst(inst)
                    except ValueError:self.inst_args[inst]=None
                args=self.inst_args[inst]
                if args is None:continue
                if arguments_key(args)==arguments_key(closed_methods):exact.append(n)
                if n in spec_functions and self.shares(args,closed_methods):
                    candidates.update(spec_functions[n])
        else:
            if method_inst or cm['genericContainerIndex']>=0:raise ValueError(reason+'; context callee is a generic method')
            closed_methods=[]
            closed_args=closed_callee_arguments(class_inst,container,cargs)
            exact=[]
            for c,inst in self.specifications_of(definition):
                if inst not in self.inst_args:
                    try:self.inst_args[inst]=self.resolver.inst(inst)
                    except ValueError:self.inst_args[inst]=None
                if self.inst_args[inst] is not None and arguments_key(self.inst_args[inst])==arguments_key(closed_args):exact.append(c)
            candidates=set(spec_functions.get(exact[0],()) if exact else ())|self.shared_accessor_bodies(definition,closed_args)
        if len(exact)>1:raise ValueError(reason+'; context callee has several registered specifications')
        callee=dict(kind='generic-method',metadataMethodIndex=definition,methodSpecIndex=exact[0] if exact else None,
                    classArguments=closed_args,methodArguments=closed_methods)
        failures=[]
        for sh,fn in sorted(candidates):
            cb=self.modules.get(sh,{}).get(fn)
            # The caller's indirect call type is the callee's own ABI: receiver, parameters, MethodInfo.
            if not cb or cb['typeSignature']!=signature or len(cb['typeSignature']['params'])!=nargs+1:continue
            try:target=self.generic_call(owner,sh,('direct',fn,0),callee)
            except ValueError as error:
                failures.append(str(error));continue
            if target.get('callAdapter') or len(target['parameters'])+int(not target['static'])+int(bool(target['result'].get('components')))!=nargs:continue
            return dict(target=target,pushes=[('param',i)for i in range(nargs)],parameters=nargs,tail=[],calleeUsage=callee,
                        evidence=dict(kind='context-callee',metadataMethodIndex=definition,token=cm['token'],contextMethodSpecIndex=spec,
                                      closedMethodSpecIndex=callee['methodSpecIndex'],classArguments=[a.get('name')for a in closed_args],
                                      **(dict(methodArguments=[a['name'] for a in closed_methods]) if method_context else {}),
                                      segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],**{k:v for k,v in proof.items()if k!='methodSpecIndex'}))
        raise ValueError(reason+('; context callee: '+failures[0]if failures else'; context callee has no registered body with the call ABI'))

    def base_type_of(self, ti):
        parent=self.md['types'][ti]['parentTypeIndex']
        return self.resolver.registered_type(parent).get('typeDefinitionIndex')if parent>=0 else None

    def array_members(self, ti, owner):
        def registered(index):
            t = self.md['types'][index]
            if t['genericContainerIndex'] >= 0 or t['flags'] & 0x18 == 0x10:
                return 0, {}
            return self.payload_size(index), self.layout_for(index,owner,unboxed=True)
        return array_value_fields(ti, registered)

    def element_for(self, name,owner):
        # An allocated source string[]/object[] need not also occur in a method
        # signature. Their C# intrinsic element identities are unambiguous.
        if name in ('string[]','object[]'):return dict(identity=name[:-2],storage='reference',type=name[:-2])
        ed=self.array_elements.get(name)
        if not ed:return None
        if ed['storage']=='struct' and ed.get('typeDefinitionIndex') is not None:
            from .wasm_state_ir import ELEMENT_SIZES
            ti=ed['typeDefinitionIndex']
            fields=self.decorate(ed,owner).get('components',{})
            size=self.payload_size(ti)
            if not fields and size:
                fields=self.result_getters(ti)
            if (size and fields and all((f.get('sourceFieldVisibility')==6 or f.get('getter')) and
                    not f.get('sourceExplicitLayout') and f['storage'] in ELEMENT_SIZES and f['storage']!='reference'
                    and 0<=at<=size-ELEMENT_SIZES[f['storage']] for at,f in fields.items())):
                return dict(ed,arrayValueLayout=dict(stride=size,fields=fields))
            if size:
                members = self.array_members(ti, owner)
                if members or self.md['types'][ti]['genericContainerIndex']<0 and not self.md['types'][ti]['flags']&0x10:
                    return dict(ed,arrayValueLayout=dict(stride=size,fields=members))
        return dict(ed,identity='owner')if ed.get('typeDefinitionIndex')==owner and ed.get('storage')=='reference'else ed

    def value_layout(self, owner,ti):
        """Accessible instance fields of a value type, offsets relative to the unboxed value."""
        key=owner,ti
        if key not in self.value_layouts:
            self.value_layouts[key]=None
            if type(ti)is int and 0<=ti<len(self.md['types']) and self.value_type_definition(ti):
                layout=self.layout_for(ti,owner,unboxed=True)
                members={at:self.decorate(f,owner)for at,f in layout.items()if self.accessible(f.get('sourceFieldVisibility'),ti,ti,owner)}
                if members.keys()!=layout.keys():
                    for at,f in self.result_getters(ti).items():
                        if at not in members and at in layout:
                            entry=dict(f,readOnly=True)
                            if not f.get('sourceFieldReadonly'):
                                setter=self.inlined_write(owner,ti,at,0x38,2)
                                if setter and setter['inlinedAccessor'].get('accessorKind')=='setter':
                                    proof=setter['inlinedAccessor']
                                    abi=self.modules[proof['segmentSha256']][proof['functionIndex']]['typeSignature']
                                    if abi==dict(params=[0x7f,0x7d,0x7f],results=[]):
                                        entry['valueSetter']=dict(target=setter['target'],source=proof)
                            members[at]=entry
                    # Accessor-only integer members are resolved at the instruction site.
                    # Keep them out of the layout used to rebuild by-value call arguments.
                    if not members and set(layout) == {0} and layout[0]['storage'] in ('int', 'uint') and self.payload_size(ti) == 4:
                        t = self.md['types'][ti]
                        instance = [f for f in self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]
                                    if not self.image.word(self.image.word(self.type_table+f['typeIndex']*4)+4) & 0x10]
                        if len(instance) == 1 and t['flags'] & 0x18 == 8 and t['genericContainerIndex'] < 0:
                            getter = self.inlined_read(owner, ti, 0, 0x28, 2)
                            setter = self.inlined_write(owner, ti, 0, 0x36, 2) if not layout[0].get('sourceFieldReadonly') else None
                            if (getter and setter and getter['identity'] == setter['identity'] == layout[0]['identity']
                                    and getter['target'] == setter['target'] and setter['inlinedAccessor']['accessorKind'] == 'setter'):
                                proof = getter['inlinedAccessor']
                                members[0] = dict(layout[0], target=getter['target'], readOnly=True,
                                                  getter=dict(proof, method=proof['metadataMethodIndex']),
                                                  valueSetter=dict(target=setter['target'], source=setter['inlinedAccessor']))
                self.value_layouts[key]=members or None
        return self.value_layouts[key]

    def value_property_access(self, owner, ti, at, op, align, store, exclude):
        if (op, align) != (0x36 if store else 0x28, 2) or not self.value_type_definition(ti):
            return None
        definition = self.md['types'][ti]
        if definition['flags'] & 0x18 != 8 or definition['genericContainerIndex'] >= 0:
            return None
        layout = self.layout_for(ti, owner, unboxed=True)
        field = layout.get(at)
        if not field or len(layout) <= 1 or self.accessible(field.get('sourceFieldVisibility'), ti, ti, owner):
            return None
        entry = self.value_integer_property(owner, ti, at, field, exclude=exclude)
        if entry and (not store or entry.get('valueSetter')):
            return entry
        return None

    def value_integer_property(self, owner, ti, at, field, *, exclude=None):
        """Expose an integer lane through its original single-load/store property."""
        if (field['storage'] not in ('int', 'uint') or field.get('sourceExplicitLayout')
                or field.get('targetApiAdapter') or at < 0 or at % 4 or at + 4 > self.payload_size(ti)):
            return None
        getter = self.inlined_read(owner, ti, at, 0x28, 2, exclude)
        if not getter or getter['identity'] != field['identity']:
            return None
        proof = getter['inlinedAccessor']
        index = proof['metadataMethodIndex']
        method = self.md['methods'][index]
        prop = self.property_of(method, index, [])
        if (index in self.adapted_methods or method['declaringType'] != ti or method['flags'] & 0x40
                or not prop or prop['propertyKind'] != 'get' or prop['propertyName'] != getter['target']):
            return None
        entry = dict(field, target=getter['target'], readOnly=True, getter=dict(proof, method=index))
        if field.get('sourceFieldReadonly'):
            return entry
        setter = self.inlined_write(owner, ti, at, 0x36, 2, exclude)
        if not setter or setter['identity'] != field['identity'] or setter['target'] != getter['target']:
            return entry
        write = setter['inlinedAccessor']
        index = write['metadataMethodIndex']
        method = self.md['methods'][index]
        bound = self.modules[write['segmentSha256']][write['functionIndex']]
        write_prop = self.property_of(method, index, [setter])
        if (index not in self.adapted_methods and method['declaringType'] == ti and not method['flags'] & 0x40
                and write['accessorKind'] == 'setter' and bound['typeSignature'] == dict(params=[0x7f]*3, results=[])
                and write_prop and write_prop['propertyToken'] == prop['propertyToken']):
            entry['valueSetter'] = dict(target=setter['target'], source=write)
        return entry

    def value_read(self, owner,ti,offset,op,align,exclude):
        if not self.value_type_definition(ti):
            return None
        direct = self.inlined_read(owner,ti,offset,op,align,exclude)
        if direct:
            return direct
        return self.packed_field_accessor(owner,ti,offset,op,align,unboxed=True)

    def inlined_write(self, owner,ti,offset,op,align,exclude=None,arguments=None):
        """LLVM inlines trivial setters; recover `x.Prop = v` or `x.Set(v)` when exactly one accessible
        non-virtual one-parameter method of the receiver type is `this.<offset> = value` with this store width."""
        try:
            initial = self.closed_class_arguments(ti, arguments) if arguments is not None else []
        except (KeyError,IndexError,ValueError):
            return None
        key=owner,ti,arguments_key(initial),offset,op,align
        if key not in self.write_cache:
            self.write_cache[key]=None
            from grea.recovery.code.wasm.wasm_record_structures import instructions
            matches=[];current=ti;depth=0;nearer_names=set()
            ancestry = dict(self.accessor_ancestors(ti, initial))
            while current is not None and 0<=current<len(self.md['types']) and depth<32:
                t=self.md['types'][current];declared_here={m['name']for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]}
                args = ancestry.get(current)
                if (t['genericContainerIndex']>=0 and not args) or current not in self.blocks:
                    nearer_names|=declared_here
                    parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1;continue
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[current])
                for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                    # A member of the same name declared nearer the receiver type is the one C# would bind.
                    if m['name']in nearer_names:continue
                    if m['flags']&0x10 or m['parameterCount']!=1 or m['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if args:
                        bodies = self.closed_accessor_bodies(m['index'], args)
                        if len(bodies) != 1:continue
                        sh, fn = next(iter(bodies))
                        cb, data = self.modules[sh].get(fn), self.module_bytes[sh]
                    else:
                        if n>=len(slots) or slots[n]=='-1':continue
                        cb,data,sh=self.functions.get(int(slots[n],16),(None,None,None))
                    if not cb or cb['bytes']>32 or len(cb['typeSignature']['params'])!=3 or cb['typeSignature']['results']:continue
                    try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    body = [(0x20,0),(0x20,1),(op,align,offset)]
                    if code in (body+[(0x0b,)], body+[(0x0f,),(0x0b,)]):matches.append((m,cb,sh,args))
                nearer_names|=declared_here
                parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1
            # A property setter is the source spelling of the write whenever one exists; plain methods are considered only without one.
            property_setters=[row for row in matches if row[0]['flags']&0x800 and row[0]['name'].startswith('set_')]
            matches=property_setters or matches
            if len({m['name'] for m,_,_,_ in matches})==1 and not any(args for _,_,_,args in matches):matches=matches[:1]
            if len(matches)==1:
                cm,cb,sh,args=matches[0]
                try:
                    param=self.decorate(self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+cm['parameterStart']*12+8)[0],owner,
                                              generic=(args,[]) if args else None),owner)
                    prop=self.property_of(cm,cm['index'],[param])if cm['flags']&0x800 else None
                    void=self.resolver.registered_type(cm['returnTypeIndex'])['typeKind']==1
                except (ValueError,struct.error):prop=None;param=None;void=False
                memory=MEMORY.get(param['storage'])if param else None
                usable=memory and (memory[2],memory[1])==(op,align) and not param.get('components') and not param.get('byRef') and void and self.method_accessible(cm['flags']&7,cm['declaringType'],owner)
                if args:
                    usable = usable and cb['typeSignature']['params'] == [0x7f, wasm_type(param), 0x7f] and self.accessible(cm['flags']&7,cm['declaringType'],ti,owner)
                if usable and prop and prop.get('propertyKind')=='set' and not prop.get('propertyIndexParameters'):
                    self.write_cache[key]=dict(param,target=prop['propertyName'],inlinedAccessor=dict(metadataMethodIndex=cm['index'],segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],accessorKind='setter'))
                elif usable and not cm['flags']&0x800:
                    # An ordinary method with the same single effect is called by name; an overload set keeps the parameter type.
                    owner_type=self.md['types'][cm['declaringType']]
                    overloaded=any(o['index']!=cm['index'] and o['name']==cm['name'] for o in self.md['methods'][owner_type['methodStart']:owner_type['methodStart']+owner_type['methodCount']])
                    self.write_cache[key]=dict(param,target=cm['name'],callSetter=True,overloadedSetter=overloaded,
                                          inlinedAccessor=dict(metadataMethodIndex=cm['index'],segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],accessorKind='setter-method'))
                if args and self.write_cache[key]:
                    self.write_cache[key]['inlinedAccessor']['genericClassArguments'] = [a['name'] for a in args]
        found=self.write_cache[key]
        return None if found and found['inlinedAccessor']['metadataMethodIndex']==exclude else found

    def generic_static_type(self, owner,definition,cargs):
        """Static fields of a closed generic class: the definition's layout with class arguments."""
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        if not isinstance(definition,int) or not 0<=definition<len(self.md['types']) or not cargs:return None
        key=owner,definition,arguments_key(cargs)
        if key not in self.generic_static_cache:
            name=csharp_type(self.resolver.name(definition));rendered=[csharp_type(a.get('name',''))for a in cargs]
            if name is None or None in rendered:self.generic_static_cache[key]=None
            else:
                layout=self.layout_for(definition,owner,static_mode=True,generic=(cargs,[]))
                fields = {at:self.decorate(f,owner) for at,f in layout.items()}
                caller = self.md['types'][owner]
                parent = caller['parentTypeIndex']
                if parent >= 0 and caller['genericContainerIndex'] < 0 and any(f.get('sourceFieldVisibility') in (4,5) for f in fields.values()):
                    try:
                        inherited = exact_closed_parent(self.resolver.registered_type(parent), definition, cargs)
                    except (ValueError, IndexError, KeyError):
                        inherited = False
                    if inherited:
                        for at, field in fields.items():
                            if field['sourceFieldVisibility'] in (4,5) and field['storage']=='reference' and not field.get('targetApiAdapter'):
                                fields[at] = dict(field, inheritedStaticRead=dict(callerTypeIndex=owner, baseTypeIndex=definition,
                                    parentRegisteredTypeIndex=parent, metadataFieldIndex=field['metadataFieldIndex']))
                self.generic_static_cache[key]=dict(type=name+'<'+', '.join(rendered)+'>',fields=fields)
        return self.generic_static_cache[key]

    def value_descriptor(self, owner,ti):
        """Descriptor of a value type definition (primitive spellings for System.Int32 and the like)."""
        if type(ti)is not int or not 0<=ti<len(self.md['types']) or not self.value_type_definition(ti):return None
        try:
            result = self.decorate(self.descriptor(self.md['types'][ti]['byvalTypeIndex'],owner),owner)
            if 'opaqueI64' in result:
                getters = self.scalar_payload_getters(ti,result['opaqueI64'])
                conversions = self.scalar_payload_conversions(ti,result['opaqueI64'])
                if getters or conversions:
                    return dict(result,scalarPayloadGetters=getters,scalarPayloadConversions=conversions)
            if result.get('scalarAbiField') and self.payload_size(ti) == 8:
                return dict(result, scalarFrameBytes=8)
            return result
        except ValueError:return None

    def methodinfo_live(self, code,index=1):
        # The hidden MethodInfo parameter may be reused as a temporary (Binaryen coalescing) only
        # when no read of it can see the entry value.
        from grea.recovery.code.wasm.wasm_record_structures import tree
        from grea.recovery.code.wasm.wasm_state_ir import local_webs
        if not any(r[0]in (0x20,0x21,0x22)and r[1]==index for r in code):return False
        try:_,_,webs=local_webs(tree(code+([]if code[-1:]==[(0x0b,)]else[(0x0b,)])))
        except ValueError:return True
        return any(w['local']==index and 'entry'in w['defs']for w in webs.values())

    def constructor_body(self, owner,ti):
        """Structured body of the unique accessible parameterless constructor, metadata guard removed."""
        key=owner,ti
        if key in self.body_cache:return self.body_cache[key]
        self.body_cache[key]=None
        if type(ti)is not int or not 0<=ti<len(self.md['types']) or ti not in self.blocks:return None
        t=self.md['types'][ti]
        zero=[(n,m)for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])if m['name']=='.ctor'and not m['flags']&0x10 and m['parameterCount']==0]
        if len(zero)!=1:return None
        n,m=zero[0];vis=m['flags']&7
        if not (ti==owner or self.within(owner,ti) or vis==6 or vis in (3,5) and self.assembly_of(ti)==self.assembly_of(owner)):return None
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if n>=len(slots) or slots[n]=='-1':return None
        cb,data,sh=self.functions.get(int(slots[n],16),(None,None,None))
        if not cb or cb['bytes']>2048 or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[]):return None
        from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
        try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
        except (ValueError,IndexError):return None
        from .wasm_store_constructors import initializes_fresh_fields
        fresh_fields = initializes_fresh_fields(code)
        if code[:4]and code[0][0]==0x41 and code[1:4]==[(0x2d,0,0),(0x45,),(0x04,)]:
            flag=code[0][1];end=next((j for j in range(4,len(code)-3)if code[j:j+4]==[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]),None)
            if end is None:return None
            code=code[end+4:]
        code=[r for r in code if r!=(0x0f,)]
        if self.methodinfo_live(code):return None
        try:nodes=tree(code)
        except ValueError:return None
        self.body_cache[key]=dict(metadataMethodIndex=m['index'],nodes=nodes,initializesFreshFields=fresh_fields,
                             evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return self.body_cache[key]

    def inlined_methods(self, owner,ti,first,exclude=None):
        """Parameterless instance methods of ti (and bases) whose body is `this` read once, then a tail
        starting with `first`; the caller must contain that tail verbatim after the receiver."""
        key=owner,ti,first
        if key not in self.inline_cache:
            from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
            found=[];current=ti;depth=0
            while current is not None and 0<=current<len(self.md['types']) and depth<32:
                t=self.md['types'][current]
                if t['genericContainerIndex']>=0 or current not in self.blocks:
                    parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1;continue
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[current])
                for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                    if m['flags']&0x10 or m['parameterCount'] or m['genericContainerIndex']>=0 or m['name'].startswith('.')or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if n>=len(slots) or slots[n]=='-1':continue
                    cb,data,sh=self.functions.get(int(slots[n],16),(None,None,None))
                    if not cb or cb['bytes']>512 or cb['typeSignature']['params']!=[0x7f,0x7f] or len(cb['typeSignature']['results'])>1:continue
                    try:code,local_types=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    from .wasm_inlined_effects import nonzero_field_load, nullable_member_loads
                    links=nullable_member_loads(code) if cb['typeSignature']['results']==[0x7f] else None
                    if links and links[0]==first:
                        found.append(dict(method=m,nullableMemberLoads=links,evidence=dict(
                            segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])))
                        continue
                    if local_types:continue
                    predicate = nonzero_field_load(code) if cb['typeSignature']['results'] == [0x7f] else None
                    if code[:4]and code[0][0]==0x41 and code[1:4]==[(0x2d,0,0),(0x45,),(0x04,)]:
                        flag=code[0][1];end=next((j for j in range(4,len(code)-3)if code[j:j+4]==[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]),None)
                        if end is None:continue
                        code=code[end+4:]
                    code=[r for r in code if r!=(0x0f,)]
                    if len(code)<3 or code[0]!=(0x20,0) or tuple(code[1])!=first:continue
                    tail=code[1:]
                    if any(r[0]in (0x20,0x21,0x22,0x23,0x24)for r in tail):continue
                    try:nodes=tree(tail)
                    except ValueError:continue
                    found.append(dict(method=m,nodes=nodes,predicateLoad=predicate,nativeResults=cb['typeSignature']['results'],
                                      evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])))
                parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1
            targets=[]
            for c in found:
                cm=c['method']
                if not self.method_accessible(cm['flags']&7,cm['declaringType'],owner):continue
                try:ret=self.decorate(self.descriptor(cm['returnTypeIndex'],owner),owner)
                except ValueError:continue
                target=dict(metadataMethodIndex=cm['index'],name=cm['name'],static=False,parameters=[],result=ret,
                            evidence=c['evidence'],receiverTypeIndex=cm['declaringType'],nativeResults=c.get('nativeResults'))
                if 'nullableMemberLoads' in c:
                    if ret['storage']!='reference':continue
                    target['nullableMemberLoads']=c['nullableMemberLoads']
                else:
                    target['nodes']=c['nodes']
                if cm['name'].startswith('get_'):
                    prop=self.property_of(cm,cm['index'],[])
                    if prop is None:continue
                    target.update(prop)
                    if ret['storage'] == 'bool' and c.get('predicateLoad') is not None:
                        target['predicateLoad'] = c['predicateLoad']
                targets.append(target)
            self.inline_cache[key]=targets
        return [t for t in self.inline_cache[key]if t['metadataMethodIndex']!=exclude]

    def inline_bodies(self, owner,ti,exclude=None):
        """Parameterless instance methods of ti (and bases) whose full body (metadata guard removed) may
        appear inlined in the caller; each touches a field of `this` the caller cannot access directly."""
        key=owner,ti
        if key not in self.body_candidates:
            from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
            accessible_offsets=set(self.reference_layout(ti,owner))if ti!=owner else set(self.layouts.get(owner,{}))
            found=[];current=ti;depth=0
            while current is not None and 0<=current<len(self.md['types']) and depth<32:
                t=self.md['types'][current]
                if t['genericContainerIndex']>=0 or current not in self.blocks:
                    parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1;continue
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[current])
                for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                    if m['flags']&0x10 or m['parameterCount']>4 or m['genericContainerIndex']>=0 or m['name'].startswith('.')or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if n>=len(slots) or slots[n]=='-1' or not self.method_accessible(m['flags']&7,current,owner):continue
                    cb,data,sh=self.functions.get(int(slots[n],16),(None,None,None))
                    count=m['parameterCount']
                    if not cb or cb['bytes']>1024 or len(cb['typeSignature']['params'])!=count+2 or len(cb['typeSignature']['results'])>1:continue
                    try:params=[self.decorate(self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+(m['parameterStart']+k)*12+8)[0],owner),owner)for k in range(count)]
                    except (ValueError,struct.error):continue
                    if any(q['storage']not in ('reference','int','uint','bool','enum','char','byte','sbyte','short','ushort','float')or q.get('components')for q in params):continue
                    try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    guarded=code[1:4]==[(0x2d,0,0),(0x45,),(0x04,)] and code[0][0]==0x41
                    if guarded:
                        flag=code[0][1];end=next((j for j in range(4,len(code)-3)if code[j:j+4]==[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]),None)
                        if end is None:continue
                        code=code[end+4:]
                    from .wasm_inlined_effects import coalesced_fields, conjunction_getter, guarded_field_setter, inverse_field_comparison, prefixed_store_body, selected_field_stores, short_circuit_getter
                    checked_code = code[:-2]+[(0x0b,)] if code[-2:]==[(0x0f,),(0x0b,)] else code
                    prefixed = prefixed_store_body(checked_code,accessible_offsets,count) if not guarded and not count and not cb['typeSignature']['results'] else None
                    getter = (not guarded and not count and m['flags'] & 0x800 and m['name'].startswith('get_')
                              and self.accessible(m['flags']&7,current,ti,owner) and cb['typeSignature']==dict(params=[127,127],results=[127]))
                    predicate = getter and short_circuit_getter(checked_code,accessible_offsets)
                    conjunction = conjunction_getter(checked_code,accessible_offsets) if getter else None
                    coalesced = (coalesced_fields(code,accessible_offsets) if not guarded and not count
                                 and cb['typeSignature']==dict(params=[127,127],results=[127]) else None)
                    setter = (not guarded and count==1 and not params[0].get('byRef')
                              and cb['typeSignature']==dict(params=[127,127,127],results=[])
                              and guarded_field_setter(checked_code,accessible_offsets))
                    selected_stores=(not guarded and count and current==ti and not any(q.get('byRef') for q in params)
                                     and not cb['typeSignature']['results'] and selected_field_stores(checked_code,accessible_offsets,count))
                    code=[r for r in code if r!=(0x0f,)]
                    if prefixed:
                        prefix,code=prefixed
                    if len(code)<3 or (not predicate and not setter and not selected_stores and code[0]!=(0x20,0)) or (not prefixed and self.methodinfo_live(code,count+1)) or any(r[0]in (0x23,0x24)or r[0]in (0x21,0x22)and r[1]<=count for r in code):continue
                    # Proof of inlining: some access on `this` targets a field the caller cannot name.
                    from .wasm_inlined_effects import hidden_field_access
                    hidden=hidden_field_access(code,accessible_offsets,count)
                    if not hidden and not prefixed:continue
                    try:nodes=tree(code)
                    except ValueError:continue
                    try:ret=self.decorate(self.descriptor(m['returnTypeIndex'],owner),owner)
                    except ValueError:continue
                    target=dict(metadataMethodIndex=m['index'],name=m['name'],result=ret,parameters=params,nodes=nodes,
                                receiverTypeIndex=current,nativeResults=cb['typeSignature']['results'],
                                evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
                    if coalesced:
                        fields=self.layout_for(current,current)
                        if ret['storage']!='reference' or any(fields.get(r[2],{}).get('storage')!='reference' for r in coalesced):continue
                        target['coalescedFields']=coalesced
                        target['evidence']['coalescedFieldOffsets']=[r[2] for r in coalesced]
                    if predicate:
                        if ret['identity']!='bool':continue
                        target['shortCircuitGetter']=True
                    if prefixed:
                        target['literalPrefix']=prefix
                    if not guarded and not count and cb['typeSignature']==dict(params=[127,127],results=[]):
                        from .wasm_inlined_effects import field_update
                        update=field_update(checked_code,accessible_offsets)
                        if update:
                            target['fieldUpdate']=update
                    if setter:
                        target['guardedSetter']=True
                    if selected_stores:
                        if ret['identity']!='void':continue
                        target['selectedFieldStores']=True
                    if (not guarded and count==1 and not params[0].get('byRef') and ret['identity']=='bool'
                            and cb['typeSignature']==dict(params=[127,127,127],results=[127])):
                        inverse=inverse_field_comparison(checked_code,accessible_offsets)
                        if inverse is not None:
                            target['inverseComparison']=inverse
                    if conjunction:
                        if ret['identity']!='bool':continue
                        target['conjunction']=conjunction
                        target['evidence']['shortCircuitForm']='two-field-conjunction'
                    if m['name'].startswith(('add_','remove_')):
                        try:target.update(eventAccessor=self.event_of(m['index']),owner=self.resolver.name(current))
                        except (ValueError,KeyError,IndexError):continue
                    if m['name'].startswith(('get_','set_')):
                        prop=self.property_of(m,m['index'],params)
                        if prop is None:continue
                        target.update(prop)
                    found.append(target)
                parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1
            self.body_candidates[key]=found
        return [t for t in self.body_candidates[key]if t['metadataMethodIndex']!=exclude]
