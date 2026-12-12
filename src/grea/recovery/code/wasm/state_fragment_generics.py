"""Generic method plans, context enumerators, monitors and shared static assignment for state fragments.

Mixin of ``state_fragments._Prepare``; methods share the per-call state set up in its ``__init__``.
"""
import re
import struct
from collections import defaultdict

from grea.recovery.code.wasm.iterator_owners import is_iterator_name, managed_iterator_name
from grea.recovery.code.wasm.source_signatures import split_arguments
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, class_arguments, exact_closed_parent, type_key
from grea.recovery.code.wasm.wasm_state_delegates import recognize as delegate_binding
from grea.recovery.code.wasm.wasm_state_ir import lower as lower_state_ir
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, scalar
from grea.recovery.code.wasm.wasm_value_abi import operator_contract, wasm_type


class GenericMethods:
    def registration_for(self, method, owner):
        match=re.fullmatch(r'<([A-Za-z_]\w*)>b__\d+_\d+',method['name'])
        if not match:raise ValueError('Generated state-machine or closure naming requires a separate source contract')
        t=self.md['types'][owner];candidates=[x for x in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if x['name']==match[1]and not x['parameterCount']and not x['flags']&0x10]
        if len(candidates)!=1:raise ValueError('Generated callback registration owner is ambiguous')
        wrapper=candidates[0];signature,slot=self.ordinal[owner,wrapper['index']-t['methodStart']];body,module,sha=self.functions[slot]
        found=[]
        for (module_sha,ci),binding in self.delegate_variants.items():
            if module_sha!=sha:continue
            try:shape=delegate_binding(module[body['offset']:body['offset']+body['bytes']],self.layouts[owner],binding,registrations=2)
            except (ValueError,IndexError):continue
            ctor=self.md['methods'][ci];dtype=self.resolver.usage(shape['typeAddress'])
            if dtype['kind']!='type-info' or dtype['type'].get('typeDefinitionIndex')!=ctor['declaringType']:continue
            dt=self.md['types'][ctor['declaringType']];invoke=[x for x in self.md['methods'][dt['methodStart']:dt['methodStart']+dt['methodCount']]if x['name']=='Invoke']
            if len(invoke)!=1 or invoke[0]['parameterCount'] or invoke[0]['returnTypeIndex']!=method['returnTypeIndex']:continue
            for registration in shape['bindings']:
                usage=self.resolver.usage(registration['methodAddress']);field=self.layouts[owner][registration['fieldOffset']]
                if usage['kind']!='method-definition' or usage['metadataMethodIndex']!=method['index'] or field.get('typeDefinitionIndex')!=ctor['declaringType']:continue
                prop=re.fullmatch(r'<(\w+)>k__BackingField',field['sourceName'])
                if not prop:raise ValueError('Generated callback source registration field is not a bounded property')
                found.append(dict(metadataMethodIndex=wrapper['index'],signature=signature,property=prop[1],field=field['target'],source=dict(segmentSha256=sha,functionIndex=body['functionIndex'],sha256=body['sha256'],slot=slot),runtimeBinding=binding,methodUsage=usage))
        if len(found)!=1:raise ValueError('Generated callback lacks unique source delegate registration')
        return found[0]

    def iterator_factory(self, owner,method,module_sha,source):
        from grea.recovery.code.wasm.wasm_iterator_factory import recognize
        if module_sha not in self.delegates:raise ValueError('Iterator allocator requires reviewed runtime binding')
        def describe(ti):
            if type(ti) is not int or ti not in self.blocks:raise ValueError('Iterator type lacks its original declaration')
            t=self.md['types'][ti]
            if not re.fullmatch(r'<'+re.escape(method['name'])+r'>d__\d+',t['name'])or t['declaringIl2CppTypeIndex']!=self.md['types'][owner]['byvalTypeIndex']:raise ValueError('Iterator factory/declaring owner identity differs')
            fs=self.layouts[ti] if ti in self.layouts else self.layout_for(ti,ti)
            state=[f for f in fs.values()if f['sourceName']=='<>1__state'and f['storage']=='int'];capture=[f for f in fs.values()if f['sourceName']=='<>4__this'and f.get('typeDefinitionIndex')==owner]
            if len(state)!=1 or len(capture)!=1:raise ValueError('Iterator state/captured owner layout unavailable')
            ctors=[m for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if m['name']=='.ctor'and m['parameterCount']==1]
            if len(ctors)!=1:raise ValueError('Iterator constructor identity ambiguous')
            cm=ctors[0]
            offset=cm['index']-t['methodStart']
            if (ti,offset) in self.ordinal:
                _,sl=self.ordinal[ti,offset]
            else:
                # The factory and its nested constructor may land in different lowering batches.
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
                if len(slots)!=t['methodCount'] or slots[offset]=='-1':raise ValueError('Iterator constructor has no original slot')
                sl=int(slots[offset],16)
            cb,module,_=self.functions.get(sl,(None,None,None))
            if not cb:raise ValueError('Iterator constructor implementation is missing')
            p=self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+cm['parameterStart']*12+8)[0],ti)
            if p['identity']!='int'or cb['typeSignature']!=dict(params=[0x7f]*3,results=[]):raise ValueError('Iterator constructor ABI differs')
            proof=scalar(module[cb['offset']:cb['offset']+cb['bytes']],fs,[dict(p,name='greaState')],'void',constructor=True)
            if proof['source']!='this.@'+state[0]['target']+' = @greaState;':raise ValueError('Iterator constructor has additional effects')
            return dict(typeIndex=ti,nativeType='GreaSourceType'+str(ti),constructorMethodIndex=cm['index'],state=state[0],capture=capture[0])
        return recognize(source,self.delegates[module_sha],self.resolver.usage,describe)

    def constructor_parent(self, owner):
        parent=self.md['types'][owner]['parentTypeIndex']
        if parent<0:return None
        td=self.resolver.registered_type(parent)
        if td.get('definition'):
            return lambda target: exact_closed_parent(td,target.get('receiverTypeIndex'),target.get('receiverClassArguments') or [])
        return td.get('typeDefinitionIndex')

    def reference_bound(self, gp):
        """('value', None), ('bounded', class bound or None) or ('unbounded', None) for one generic parameter row."""
        if gp['flags']&8:return 'value',None
        limits=[self.resolver.registered_type(c)for c in gp['constraintTypeIndices']]
        bases=[c['typeDefinitionIndex']for c in limits if c.get('typeKind')==18 and not c.get('byRef')
               and not self.md['types'][c['typeDefinitionIndex']]['flags']&0x20
               and self.resolver.name(c['typeDefinitionIndex'])not in ('System.ValueType','System.Enum','System.Object','object')]
        if len(bases)>1:raise ValueError('Open parameter has several class bounds')
        return ('bounded',bases[0])if bases else('bounded',None)if gp['flags']&4 else('unbounded',None)

    def reference_argument(self, argument,pending,forwarded):
        """Is this generic argument a reference type in every instantiation the source registers?
        An open argument forwards its own parameter: that parameter must be reference-bound, or every
        registered specification of its method must pass the same test. A parameter already being
        examined adds no instantiation of its own."""
        pass
        from grea.recovery.code.wasm.generic_declarations import method_parameters, type_parameters
        from grea.recovery.code.wasm.wasm_generic_facts import closed
        if argument.get('byRef')or argument.get('pinned'):return False
        if closed(argument):return self.closed_reference(argument)
        if argument.get('typeKind')in (19,30):
            if self.generic_parameter_owners is None:
                self.generic_parameter_owners={('method',x['genericContainerIndex']):x['index']for x in self.md['methods']if x['genericContainerIndex']>=0}
                self.generic_parameter_owners.update({('type',x['genericContainerIndex']):x['index']for x in self.md['types']if x['genericContainerIndex']>=0})
            position=argument.get('number',-1)
            if argument['typeKind']==19:
                declaring=self.generic_parameter_owners.get(('type',argument.get('genericContainerIndex')))
                rows=type_parameters(self.raw,self.md['types'][declaring])if declaring is not None else[]
                if not 0<=position<len(rows):
                    return False
                bound=self.reference_bound(rows[position])[0]
                if bound!='unbounded':
                    return bound=='bounded'
                proof=self.class_instances.reference_proof(argument)
                if proof:
                    forwarded[declaring,position]=proof
                return proof is not None
            declaring=self.generic_parameter_owners.get(('method',argument.get('genericContainerIndex')))
            rows=method_parameters(self.raw,self.md['methods'][declaring])if declaring is not None else[]
            if not 0<=position<len(rows):return False
            bound=self.reference_bound(rows[position])[0]
            if bound!='unbounded':return bound=='bounded'
            if (declaring,position)in pending:return True
            if len(pending)>=8:return False
            if self.method_specification_index is None:
                self.method_specification_index=defaultdict(list)
                spec_rows=self.image.words(self.resolver.spec_table,self.resolver.spec_count*3)
                for c in range(self.resolver.spec_count):
                    if spec_rows[3*c+2]!=0xffffffff:self.method_specification_index[spec_rows[3*c]].append(c)
            uses=self.method_specification_index.get(declaring,[])
            return bool(uses) and len(uses)<=4096 and all(
                len(self.method_spec(c)[2])==len(rows) and self.reference_argument(self.method_spec(c)[2][position],pending+((declaring,position),),forwarded)for c in uses)
        definition=(argument.get('definition')or{}).get('typeDefinitionIndex')
        if definition is not None:return not self.value_type_definition(definition)
        return argument.get('typeKind')==29

    def boxed_argument_plan(self, m,t,registered,specifications,opened,bounds,interface_constraints):
        from .owner_declarations import method_rows
        from .wasm_boxed_parameters import PRIMITIVES, implementations
        from .wasm_generic_facts import closed
        from .wasm_shared_constructors import bound_specializations
        from .wasm_shared_events import effective_entries
        owner=t['index']
        if len(opened)!=1 or not 1<=m['parameterCount']<=8 or self.resolver.registered_type(m['returnTypeIndex'])['typeKind']!=1:
            return None
        start=m['parameterStart']*12
        if start<0 or start+m['parameterCount']*12>self.psize:
            return None
        abi=[] if m['flags']&0x10 else [127]
        argument=parameter=None
        for n in range(m['parameterCount']):
            index,=struct.unpack_from('<i',self.raw,self.pstart+start+12*n+8)
            td=self.resolver.registered_type(index)
            if td.get('byRef') or td.get('pinned'):
                return None
            if td['typeKind']==30 and td.get('genericContainerIndex')==m['genericContainerIndex'] and td.get('number')==0:
                if argument is not None:return None
                argument,parameter=len(abi),td
                abi.append(127)
            elif closed(td):
                desc=self.descriptor(index,owner)
                if desc['storage'] not in MEMORY:return None
                abi.append(wasm_type(desc))
            else:return None
        if argument is None:return None
        groups=defaultdict(list)
        for row in registered:
            definition,owners,args_=self.method_spec(row[0])
            if definition!=m['index'] or owners or len(args_)!=1 or not closed(args_[0]):return None
            kind=args_[0]['typeKind']
            if kind!=28 and kind not in PRIMITIVES:return None
            groups[127 if kind==28 else PRIMITIVES[kind][0]].append(row)
        entries={}
        for width,group in groups.items():
            params=abi+[127]
            params[argument]=width
            entries.update(effective_entries(group,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,self.imports,
                                             self.binding_imports,abi=dict(params=params,results=[])))
        ref,originals=implementations(entries,self.functions,argument=argument,parameter=parameter,method_spec=self.method_spec,
            initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),usage=self.resolver.usage,bindings=self.binding_imports,
            types=self.module_types,dispatch=self.event_dispatch,context=lambda n,k:self.class_context(owner,n,k,method=m['index']),
            lookup=self.lookup_generic_class,runtime_check=self.runtime_check,shared_memory=set(self.modules) if self.image.initialization_evidence else set())
        registered_specs={p['methodSpecIndex'] for p in originals}
        instances=bound_specializations(specifications,registered_specs,self.method_spec,self.sharing_proofs,self.class_instances.closed_variants,
                                        method_arguments=True)
        return dict(signature=method_rows(self.md,t,self.blocks[owner])[m['index']-t['methodStart']]['signature'],slot=ref,opened=opened,
                    boxedArgument=parameter['name'],interfaceConstraints=interface_constraints,proof=dict(kind='boxed-method-parameter',
                        typeParameters=[dict(bounds[0],bound='source-proved-box-to-object')],methodSpecIndices=specifications,
                        implementedMethodSpecIndices=sorted(registered_specs),implementations=originals,specializations=instances))

    def value_variant_plan(self, m,t,effective,positions):
        """The reference-shared registrations of a generic method whose value bodies are that same body
        with the open parameter's values in their own representation (see wasm_value_variants)."""
        from .wasm_generic_facts import closed
        from .wasm_value_variants import implementations
        owner=t['index']
        def parameter_position(td):
            if (td.get('typeKind')==30 and td.get('genericContainerIndex')==m['genericContainerIndex']
                    and not td.get('byRef') and not td.get('pinned')):
                return td.get('number')
        return implementations(effective,self.functions,parameters=sorted(positions),parameter_position=parameter_position,
            reference=lambda a:closed(a) and self.closed_reference(a),method_spec=self.method_spec,
            initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),usage=self.resolver.usage,bindings=self.binding_imports,
            types=self.module_types,dispatch=self.event_dispatch,context=lambda n,k:self.class_context(owner,n,k,method=m['index']),
            lookup=self.lookup_generic_class,runtime_check=self.runtime_check,shared_memory=set(self.modules) if self.image.initialization_evidence else set())

    def parameter_direction(self, index):
        """'out' or 'ref' for a registered by-ref parameter type; a read-only reference is not supported."""
        if not 0<=index<self.type_count:raise ValueError('Source type outside registration')
        bits=self.image.word(self.image.word(self.type_table+index*4)+4)
        if not bits&(1<<29):return None
        if bits&1:raise ValueError('By-ref state values need a separate ABI')
        return 'out' if bits&2 else 'ref'

    def class_value_variants(self, m,t,effective):
        """Evidence that the value instantiations of a generic class method are its reference-shared body with
        the class parameters' values in their own representation."""
        from .generic_declarations import type_parameters
        from .wasm_generic_facts import closed
        from .wasm_value_variants import implementations
        owner=t['index']
        def parameter_position(td):
            if (td.get('typeKind')==19 and td.get('genericContainerIndex')==t['genericContainerIndex']
                    and not td.get('byRef') and not td.get('pinned')):
                return td.get('number')
        return implementations(effective,self.functions,parameters=list(range(len(type_parameters(self.raw,t)))),
            parameter_position=parameter_position,reference=lambda a:closed(a) and self.closed_reference(a),method_spec=self.method_spec,
            initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),usage=self.resolver.usage,bindings=self.binding_imports,
            types=self.module_types,dispatch=self.event_dispatch,context=lambda n,k:self.class_context(owner,n,k),
            lookup=self.lookup_generic_class,runtime_check=self.runtime_check,shared_memory=set(self.modules) if self.image.initialization_evidence else set(),
            class_arguments=True)[1]

    def generic_result_plan(self, m,t,registered,specifications,opened,bounds,interface_constraints):

        from .owner_declarations import method_rows
        from .wasm_generic_facts import closed, type_key
        from .wasm_generic_results import FORWARDED_ABI, RESULTS, implementations, require
        from .wasm_shared_constructors import bound_specializations
        from .wasm_shared_events import effective_entries

        owner=t['index']
        result=self.resolver.registered_type(m['returnTypeIndex'])
        if (len(opened)!=1 or result.get('typeKind')!=30 or result.get('genericContainerIndex')!=m['genericContainerIndex']
                or result.get('number')!=0 or result.get('byRef') or result.get('pinned')):
            return None

        def inputs(method, generic=None):
            require(method['parameterCount']<=16,'Too many arguments to mixed generic result method')
            params=[] if method['flags']&0x10 else [127]
            for n in range(method['parameterCount']):
                pi=method['parameterStart']+n
                require(0<=pi and (pi+1)*12<=self.psize,'Generic result parameter outside source metadata')
                index,=struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)
                td=self.resolver.registered_type(index)
                resolved=self.substitute(td,generic) if generic else td
                require(closed(resolved) and not td.get('byRef') and not td.get('pinned')
                        and not resolved.get('byRef') and not resolved.get('pinned'),'Other mixed generic operand')
                desc=self.descriptor(index,owner,generic=generic)
                require(desc['storage'] in MEMORY,'Generic result input has an indirect representation')
                params.append(wasm_type(desc))
            return params+[127]

        params=inputs(m)
        groups=defaultdict(list)
        for row in registered:
            definition,owners,args=self.method_spec(row[0])
            require(definition==m['index'] and not owners and len(args)==1 and closed(args[0])
                    and not args[0].get('byRef') and not args[0].get('pinned') and args[0]['typeKind'] in FORWARDED_ABI,
                    'Unproved mixed generic return representation')
            groups[FORWARDED_ABI[args[0]['typeKind']]].append(row)
        entries={}
        for result_abi,group in groups.items():
            entries.update(effective_entries(group,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,self.imports,
                                              self.binding_imports,abi=dict(params=params,results=[result_abi])))

        def forward(slot,abi_params):
            spec,ev=self.class_context(owner,slot,'method',method=m['index'])
            idx,classes,args=self.method_spec(spec)
            cm=self.md['methods'][idx]
            registered_return=self.resolver.registered_type(cm['returnTypeIndex'])
            require(not registered_return.get('byRef') and not registered_return.get('pinned')
                    and type_key(self.substitute(registered_return,(classes,args)))==type_key(result)
                    and inputs(cm,(classes,args))==abi_params,'Forwarded generic method signature differs')
            return spec,dict(context=ev,methodSpecIndex=spec,metadataMethodIndex=idx)

        def cast(sh,slot,lookup_fn,convert_fn,is_reference):
            td,ev=self.class_context(owner,slot,'class',method=m['index'])
            require(type_key(td)==type_key(result),'Generic result cast class differs from T')
            lookup=self.lookup_generic_class(sh,lookup_fn)
            review=self.runtime_check(sh,('direct',convert_fn,0))
            require(review and review['kind']==('checked-cast' if is_reference else 'unbox')
                    and not (is_reference and review.get('exactClass')),'Generic result needs a checked runtime conversion')
            return dict(context=ev,lookup=lookup,conversion=review['sourceHelper'])

        def byref(sh,fn,address):
            usage=self.resolver.usage(address)
            if not usage or usage.get('kind')!='generic-method':
                return False
            target=self.generic_call(owner,sh,('direct',fn,0),usage)
            parameters=target['parameters']
            return bool(parameters and parameters[-1].get('byRef') in ('out','ref') and parameters[-1]['storage']=='reference')

        def box_width(sh,address,slot,abi):
            usage=self.resolver.usage(address)
            review=self.runtime_check(sh,('indirect',slot,abi))
            if (not usage or usage.get('kind')!='type-info' or not review or review['kind']!='box'
                    or self.module_types[sh].get(abi)!=dict(params=[127,127],results=[127])):
                return None
            td=usage['type']
            if td.get('byRef') or td.get('pinned') or td['typeKind'] not in RESULTS or td['typeKind']==28:
                return None
            return 1<<RESULTS[td['typeKind']][2]

        reference,originals=implementations(entries,self.functions,method_spec=self.method_spec,
            initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),usage=self.resolver.usage,bindings=self.binding_imports,
            types=self.module_types,dispatch=self.event_dispatch,forward=forward,cast=cast,
            zero=lambda sh,fn,at,size:self.frame_zero(sh,('direct',fn,0),at,size),byref=byref,exceptions=self.exception_bindings,
            token=lambda slot:type_key(self.class_context(owner,slot,'type',method=m['index'])[0])==type_key(result),box=box_width)
        implemented={row['methodSpecIndex'] for row in originals}
        instances=bound_specializations(specifications,implemented,self.method_spec,self.sharing_proofs,self.class_instances.closed_variants,
                                        method_arguments=True)
        return dict(signature=method_rows(self.md,t,self.blocks[owner])[m['index']-t['methodStart']]['signature'],slot=reference,opened=opened,
                    interfaceConstraints=interface_constraints,proof=dict(kind='mixed-generic-result',
                        typeParameters=[dict(bounds[0],bound='source-proved-generic-result')],methodSpecIndices=specifications,
                        implementedMethodSpecIndices=sorted(implemented),implementations=originals,specializations=instances))

    def protected_generic_target(self, method, caller_spec, caller_signature, site, frame, segment, body):
        """Bind a protected generic call through an ABI-preserving table forwarder."""
        from .wasm_call_parameters import unused_entry_parameter
        from .wasm_context_callees import closed_callee_arguments

        rows = site['rows']
        start = site['start']
        if not frame or 'methodInfoSpill' not in frame or not caller_signature['params']:
            return None
        # IL2CPP computes the invoke's trailing MethodInfo just before the
        # exception flag is cleared. Keep that evaluation in the comparison.
        read = rows[start-5:start] if start >= 5 else []
        if (len(read) != 5 or read[:3] != [(0x20,frame['local']), (0x28,2,frame['methodInfoSpill']), (0x28,2,28)]
                or read[3][:2] != (0x28,2) or read[3][2] % 4 or read[4][0] != 0x21
                or rows[site['argumentsEnd']-1] != (0x20,read[4][1])):
            return None
        try:
            owner = method['declaringType']
            specification, proof = self.class_context(owner,read[3][2]//4,'method',method=method['index'])
            definition,classes,methods = self.method_spec(specification)
            caller,caller_classes,caller_methods = self.method_spec(caller_spec)
            if caller != method['index'] or caller_classes or not classes or methods:
                return None
            closed_classes = closed_callee_arguments(classes,method['genericContainerIndex'],caller_methods,parameter_kind=30)
            signature = site['signature']
            target = self.context_method_target(owner,specification,signature)
            if target['metadataMethodIndex'] != definition or target.get('constructor'):
                return None
        except ValueError:
            return None
        traversed = []
        while len(traversed) < 4:
            index = body['functionIndex']
            specs = self.generic_specs.get((segment,index),())
            if specs:
                if {self.method_spec(s)[0] for s in specs} != {definition}:
                    return None
                registrations = [s for s in specs if not self.method_spec(s)[2] and self.shares(self.method_spec(s)[1],closed_classes)]
                if not registrations:
                    return None
                data = self.module_bytes[segment][body['offset']:body['offset']+body['bytes']]
                # The verified native body must not observe the raw context spill
                # as a value or rely on any unproved retyping at this call site.
                if not unused_entry_parameter(data,len(signature['params'])-1,branch_joins=True):
                    return None
                return dict(contextMethodSpecIndex=specification,metadataMethodIndex=definition,
                            classArguments=[a['name'] for a in closed_classes],implementedMethodSpecs=sorted(registrations),
                            forwarders=traversed,context=proof,terminal=dict(functionIndex=index,sha256=body['sha256']))
            traversed.append(dict(functionIndex=index,sha256=body['sha256']))
            next_fn = self.forwarded(segment,index)
            if next_fn is None or any(row['functionIndex']==next_fn for row in traversed):
                return None
            body = self.modules[segment][next_fn]
        return None

    def generic_method_plan(self, m,t):
        """Recover an open body from one shared reference function or equivalent registered specializations."""
        from grea.recovery.code.wasm.generic_declarations import method_parameters
        from grea.recovery.code.wasm.owner_declarations import method_rows
        from grea.recovery.code.wasm.wasm_generic_facts import closed, registered_interfaces
        generic_index=m['index'];generic_owner=t['index']
        if not self.class_context:raise ValueError('Generic method context needs the code registration')
        if t['genericContainerIndex']>=0:raise ValueError('Generic method of a generic type needs both contexts')
        if m['flags']&0x2400 or generic_owner not in self.blocks:raise ValueError('Generic method has no managed body')
        self.index_class_instantiations()
        opened=[];unbounded=[];bounds=[];forwarded={};interface_constraints={}
        for gp in method_parameters(self.raw,m):
            bound,base=self.reference_bound(gp)
            if not re.fullmatch(r'[A-Za-z_]\w*',gp['name']) or bound=='value':raise ValueError('Open method parameter is constrained to value types')
            if bound=='unbounded':unbounded.append(gp['position'])
            bounds.append(dict(name=gp['name'],bound='class-constraint'if base is not None else'reference-constraint'if bound=='bounded'else'source-instantiations-reference-only',
                               **(dict(boundTypeIndex=base)if base is not None else{})))
            opened.append(dict(identity='method-var:'+str(m['genericContainerIndex'])+':'+str(gp['position']),storage='reference',type=gp['name'],
                               typeDefinitionIndex=base,typeKind=30,openMethodParameter=gp['position'],referenceConstraint=bound=='bounded'))
            for ti,registered in registered_interfaces(self.resolver,gp).items():
                interface_constraints[opened[-1]['identity'],gp['name'],ti]=registered
        if not opened:raise ValueError('Generic method declares no type parameter')
        specifications=sorted(set(self.reader_specs.get(generic_index,())));registered=sorted(set(self.reader_entries.get(generic_index,())))
        if not registered or len(specifications)>4096:raise ValueError('Generic method has no registered implementation')
        if generic_index in self.unbound_shared_methods:raise ValueError('Generic method implementation slot unavailable or ambiguous')
        type_only = set()
        variant_evidence = None
        for c in specifications:
            _,class_arguments,arguments=self.method_spec(c)
            if class_arguments or len(arguments)!=len(opened):raise ValueError('Generic method specification identity differs')
            for n in unbounded:
                if not self.reference_argument(arguments[n],((generic_index,n),),forwarded):
                    type_only.add(n)
        if type_only:
            from .wasm_method_variants import DifferentImplementations, equivalent_implementations
            from .wasm_shared_constructors import bound_specializations
            from .wasm_shared_events import effective_entries
            try:
                boxed=self.boxed_argument_plan(m,t,registered,specifications,opened,bounds,interface_constraints)
            except (ValueError,IndexError):
                boxed=None
            if boxed:return boxed
            try:
                result_plan=self.generic_result_plan(m,t,registered,specifications,opened,bounds,interface_constraints)
            except (ValueError,IndexError):
                result_plan=None
            if result_plan:return result_plan
            for n in type_only:
                opened[n].update(typeOnly=True,storage=None)
                bounds[n]['bound']='type-argument-or-token-only'
            first = self.functions.get(self.generic_slots.get(registered[0][0]))
            if not first or not first[0]:raise ValueError('Generic method implementation has no registered ABI')
            effective = effective_entries(registered,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,self.imports,self.binding_imports,
                                          abi=first[0]['typeSignature'])
            initializer = lambda sh:self.delegates.get(sh,{}).get('initializer')
            partial_program = None
            value_variants = None
            try:
                originals = equivalent_implementations(effective,self.functions,initializer,self.resolver.usage,self.binding_imports,
                    dispatch=self.event_dispatch,types=self.module_types,shared_memory=set(self.modules) if self.image.initialization_evidence else set(),
                    imports=self.imports,exceptions=self.exception_bindings,
                    context_dispatch=lambda *args:self.protected_generic_target(m,*args))
            except DifferentImplementations as difference:
                from .wasm_method_prefixes import common_loop_entry
                # The bodies are not one instruction shape. They can still be one source body whose
                # value instantiations keep the parameter in its own representation.
                try:
                    value_variants = self.value_variant_plan(m,t,effective,type_only)
                except (ValueError,IndexError,KeyError):
                    value_variants = None
                if value_variants is None:
                    try:
                        partial_program,originals = common_loop_entry(effective,self.functions,initializer,self.resolver.usage,self.binding_imports)
                    except ValueError:
                        raise difference
        if type_only and value_variants is not None:
            shared_rows,variant_evidence = value_variants
            shared_specs = {key[0] for key in shared_rows}
            registered = [row for row in registered if row[0] in shared_specs]
            for n in type_only:
                opened[n].update(storage='reference')
                del opened[n]['typeOnly']
                bounds[n]['bound']='value-instantiations-match-the-reference-shared-body'
        elif type_only:
            implemented = {r['methodSpecIndex'] for r in originals}
            instances = bound_specializations(specifications,implemented,self.method_spec,self.sharing_proofs,self.class_instances.closed_variants,
                                              method_arguments=True)
            return dict(signature=method_rows(self.md,t,self.blocks[generic_owner])[generic_index-t['methodStart']]['signature'],
                        slot=originals[0]['slot'],opened=opened,interfaceConstraints=interface_constraints,partialProgram=partial_program,
                        proof=dict(kind='common-generic-loop-guard' if partial_program else 'equivalent-generic-method-implementations',typeParameters=bounds,
                                   methodSpecIndices=specifications,implementedMethodSpecIndices=sorted(implemented),
                                   implementations=originals,specializations=instances))
        implementations={}
        for c,inst,implementation_sha,implementation in registered:
            arguments=self.resolver.inst(inst)
            if len(arguments)!=len(opened) or not all(closed(a) and self.closed_reference(a)for a in arguments):raise ValueError('Generic method has a value-type implementation')
            implementations.setdefault((implementation_sha,implementation),[]).append(c)
        split_entries = []
        if len(implementations)!=1:
            from .wasm_shared_events import effective_entries
            selected = self.functions.get(self.generic_slots.get(registered[0][0]))
            if not selected or not selected[0]:
                raise ValueError('Generic method has several registered implementations')
            entries = effective_entries(registered,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,self.imports,
                                        self.binding_imports,abi=selected[0]['typeSignature'])
            implementations = {}
            for (specification,slot,segment,fn),forwarders in entries.items():
                implementations.setdefault((segment,fn),[]).append(specification)
                if forwarders:
                    split_entries.append(dict(methodSpecIndex=specification,slot=slot,segmentSha256=segment,
                                              functionIndex=fn,shadowed=forwarders))
            if len(implementations)!=1:
                raise ValueError('Generic method has several registered implementations')
        (implementation_sha,implementation),implemented=next(iter(implementations.items()))
        shared_slot=self.generic_slots.get(implemented[0])
        shared=self.functions.get(shared_slot)if shared_slot is not None else None
        if not shared or not shared[0] or shared[0]['functionIndex']!=implementation or shared[2]!=implementation_sha:raise ValueError('Generic method implementation slot differs from its function')
        return dict(signature=method_rows(self.md,t,self.blocks[generic_owner])[generic_index-t['methodStart']]['signature'],slot=shared_slot,opened=opened,
                    interfaceConstraints=interface_constraints,proof=dict(kind='reference-shared-generic-method',typeParameters=bounds,
                    methodSpecIndices=specifications,implementedMethodSpecIndices=sorted(implemented),
                    **(dict(valueImplementations=variant_evidence) if variant_evidence else {}),
                    **(dict(splitTableBindings=split_entries) if split_entries else {}),
                    **(dict(forwardedClassParameters=list(forwarded.values())) if forwarded else {})))

    def context_method_target(self, owner,specification,signature,*,specialize=None,interface_dispatch=False):
        """The call target a method-context entry names. The specification is the callee's identity, so no
        function is compared; the call's WASM type must be the callee's managed ABI."""
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        definition,cargs,margs=self.method_spec(specification)
        cm=self.md['methods'][definition];ti=cm['declaringType']
        if not interface_dispatch and cm['flags']&0x400:raise ValueError('Generic method context names an abstract callee')
        if not interface_dispatch and cm['flags']&0x40 and not (cm['flags']&0x20 or self.md['types'][ti]['flags']&0x100):raise ValueError('Generic method context calls an overridable method directly')
        constructor=cm['name']=='.ctor' and not cm['flags']&0x10 and not margs
        if not constructor and not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):raise ValueError('Generic method context callee name is not representable')
        owner_name=csharp_type(self.resolver.name(ti))
        rendered=[csharp_type(a.get('name',''))for a in cargs];method_rendered=[csharp_type(a.get('name',''))for a in margs]
        if owner_name is None or None in rendered or None in method_rendered:raise ValueError('Generic method context callee is not representable')
        if cargs:owner_name+='<'+', '.join(rendered)+'>'
        static=bool(cm['flags']&0x10)
        if not self.method_accessible(cm['flags']&7,ti,owner):raise ValueError('Generic method context callee is not accessible from the owner')
        ps=[]
        for n in range(cm['parameterCount']):
            pi=cm['parameterStart']+n
            if pi<0 or(pi+1)*12>self.psize:raise ValueError('Call parameter outside metadata')
            parameter=struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0]
            ps.append(specialize(parameter) if specialize else self.decorate(self.descriptor(parameter,owner,generic=(cargs,margs),by_ref=True),owner))
        ret=specialize(cm['returnTypeIndex']) if specialize else self.decorate(self.descriptor(cm['returnTypeIndex'],owner,generic=(cargs,margs)),owner)
        nested = ret.get('genericDefinitionIndex')
        if not specialize and ret['storage']=='reference' and nested is not None and self.md['types'][nested]['declaringIl2CppTypeIndex']>=0:
            from .iterator_owners import field_type
            returned = self.substitute(self.resolver.registered_type(cm['returnTypeIndex']),(cargs,margs))
            if returned.get('definition',{}).get('typeDefinitionIndex')==nested:
                rendered_return = field_type(returned['name'])
                ret = dict(ret, type=rendered_return, identity='generic:'+rendered_return)
        allowed=('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void')
        # A by-reference managed reference consumes a wasm32 address. The ordinary call
        # lowerer subsequently proves its writable location, declared type and ref initialization.
        if any(q['storage']not in allowed or q.get('byRef') and (q['storage']!='reference' or q['byRef'] not in ('ref','out'))
               or q.get('components')or q.get('scalarAbiField')for q in ps) or ret['storage']not in allowed or ret.get('components')or ret.get('scalarAbiField'):
            raise ValueError('Generic method context callee parameter or result type is unsupported')
        if signature!=dict(params=([]if static else[0x7f])+[wasm_type(q)for q in ps]+[0x7f],results=[]if ret['identity']=='void'else[wasm_type(ret)]):
            raise ValueError('Generic method context call type differs from the callee signature')
        target=dict(metadataMethodIndex=definition,name=cm['name']+('<'+', '.join(method_rendered)+'>'if margs else''),owner=owner_name,static=static,parameters=ps,result=ret,
                    receiverTypeName=owner_name,receiverTypeIndex=ti,receiverClassArguments=cargs,methodInfoParameter=False,
                    genericSpecification=dict(methodSpecIndex=specification,classArguments=rendered,methodArguments=method_rendered),
                    evidence=dict(token=cm['token'],binding='generic-method-context',methodSpecIndex=specification))
        target.update(operator_contract(cm['name'],cm['flags'],ps,ret))
        if cm['flags']&0x40:target.update(virtual=True,sealedDispatch=not interface_dispatch)
        if constructor:target['constructor']=True
        if cm['name'].startswith(('get_','set_'))and not margs:
            prop=self.property_of(cm,definition,ps)
            if prop is None:raise ValueError('Generic method context property identity is ambiguous')
            target.update(prop)
        if cm['name'].startswith(('add_','remove_')):target['eventAccessor']=self.event_of(definition)
        return target

    def generic_interface_target(self, owner, info, usage):
        from .generic_declarations import method_parameters, type_parameters
        from .wasm_generic_facts import closed

        if not usage or usage.get('kind')!='generic-method' or type(usage.get('address')) is not int or usage['address']<0:
            raise ValueError('Generic interface call lacks a registered MethodSpec operand')
        registered=self.resolver.usage(usage['address'])
        spec=usage['methodSpecIndex']
        if registered!=usage:
            raise ValueError('Generic interface MethodSpec operand differs from source registration')
        definition,cargs,margs=self.method_spec(spec)
        cm=self.md['methods'][definition];ti=cm['declaringType'];t=self.md['types'][ti]
        slot=cm['slot']
        if (definition!=usage['metadataMethodIndex'] or not t['flags']&0x20 or not cm['flags']&0x40
                or cm['flags']&0x10 or slot==65535 or not margs or not all(closed(a) for a in cargs+margs)
                or len(margs)!=len(method_parameters(self.raw,cm)) or len(cargs)!=len(type_parameters(self.raw,t))):
            raise ValueError('Generic interface MethodSpec does not name a closed virtual interface method')
        if [m['index'] for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
                if m['slot']==slot and m['flags']&0x40]!=[definition]:
            raise ValueError('Generic interface MethodSpec does not uniquely occupy its virtual slot')
        target=self.context_method_target(owner,spec,info['signature'],interface_dispatch=True)
        identity='generic:'+target['receiverTypeName'] if cargs else self.descriptor(t['byvalTypeIndex'],owner)['identity']
        target.update(receiverIdentity=identity,invoker='interface',methodSpecDispatch=True,
                      dispatchSlot=slot,dispatchTypeIndex=ti,closedGenericInterface=bool(cargs))
        target['evidence'].update(info['evidence'],binding='generic-interface-method-spec',slot=slot,
                                  methodInfoAddress=usage['address'],nativeDispatch=info['genericDispatch'])
        return target

    def lookup_generic_class(self, sh,fn):
        from grea.recovery.code.wasm.wasm_rgctx_statics import class_lookup_body
        helper=self.modules[sh].get(fn)
        if not helper or helper['bytes']>64 or helper['typeSignature']!=dict(params=[0x7f,0x7f],results=[0x7f]):raise ValueError('Generic method class lookup ABI differs')
        initializer_index=class_lookup_body(self.module_bytes[sh][helper['offset']:helper['offset']+helper['bytes']])
        review=self.runtime_checks.get((sh,initializer_index))
        if not review or review.get('kind')!='class-metadata-init':raise ValueError('Generic method class lookup lacks a reviewed class initialization')
        return dict(functionIndex=fn,sha256=helper['sha256'],classInitialization=review['sourceHelper'])

    def context_enumerator_plan(self, method, sh, variant, record, get_slot, get_abi, move_slot, current_slot, cleanup_slot, frame):
        from .iterator_owners import field_type
        from .wasm_context_callees import closed_callee_arguments
        from .wasm_generic_facts import type_key
        from .wasm_record_structures import instructions
        from .wasm_shared_virtuals import interface_slot, vtable_reader

        owner = method['declaringType']
        core = ('mscorlib.dll', 'System.Core.dll', 'System.Collections.dll', 'System.Private.CoreLib.dll')
        native_proofs = variant['implementations']

        def member(slot, name):
            spec, proof = self.class_context(owner, slot, 'method', method=method['index'])
            definition, args, method_args = self.method_spec(spec)
            target = self.md['methods'][definition]
            ti = target['declaringType']
            if (target['name'] != name or method_args or not args or target['parameterCount']
                    or not target['flags']&7==6 or target['flags']&(0x10|0x400)
                    or target['genericContainerIndex']>=0 or self.image_of(ti) not in core):
                raise ValueError('Context enumerator slot does not name its original core member')
            return target, args, dict(proof,metadataMethodIndex=definition)

        getter, args, get = member(get_slot, 'GetEnumerator')
        move, move_args, advance = member(move_slot, 'MoveNext')
        current, current_args, read = member(current_slot, 'get_Current')
        collection = getter['declaringType']
        enum_type = self.substitute(self.resolver.registered_type(getter['returnTypeIndex']),(args,[]))
        enum = enum_type.get('definition',{}).get('typeDefinitionIndex')
        if (getter['flags']&0x40 and not (getter['flags']&0x20 or self.md['types'][collection]['flags']&0x100)
                or enum is None or enum_type.get('byRef') or not self.value_type_definition(enum)
                or move['declaringType']!=enum or current['declaringType']!=enum
                or arguments_key(enum_type['arguments'])!=arguments_key(move_args)
                or arguments_key(move_args)!=arguments_key(current_args)
                or self.resolver.registered_type(move['returnTypeIndex'])['typeKind']!=2):
            raise ValueError('Context enumerator result, advance and current have different types')
        prop = self.property_of(current,current['index'],[])
        field = self.decorate(self.descriptor(current['returnTypeIndex'],owner,generic=(current_args,[])),owner)
        load, = record['reads']
        if not prop or wasm_type(field)!=0x7f or load[:2]!=(0x28,2):
            raise ValueError('Context enumerator Current is not the proved single reference or word')

        constrained, dispose = self.class_context(owner, cleanup_slot, 'constrained-method', method=method['index'])
        declaration = self.md['methods'][constrained['target']['metadataMethodIndex']]
        interface = declaration['declaringType']
        enum_owner = self.md['types'][enum]
        enum_members = self.md['methods'][enum_owner['methodStart']:enum_owner['methodStart']+enum_owner['methodCount']]
        cleanup = [m for m in enum_members
                   if m['name']=='Dispose' and m['flags']&7==6 and not m['flags']&(0x10|0x400)
                   and not m['parameterCount'] and self.resolver.registered_type(m['returnTypeIndex'])['typeKind']==1]
        if (type_key(constrained['receiver'])!=type_key(enum_type) or self.resolver.name(interface)!='System.IDisposable'
                or self.image_of(interface) not in core or declaration['name']!='Dispose' or declaration['parameterCount']
                or not self.receiver_compatible(enum,interface) or len(cleanup)!=1):
            raise ValueError('Context enumerator cleanup does not dispatch its constrained Dispose')
        cleanup, = cleanup
        virtual_slot = interface_slot(self.raw,enum,interface,declaration['slot'],self.resolver.registered_type)
        if vtable_reader(self.raw,self.md['types'])(enum,virtual_slot)!=(3,cleanup['index']):
            raise ValueError('Context enumerator Dispose differs from its source vtable binding')

        def implementations(target, classes, abi, candidate):
            identity = dict(metadataMethodIndex=target['index'],classArguments=classes,methodSpecIndex=None)
            active = self.active_context_implementation(identity,abi)
            if not active:
                raise ValueError('Context enumerator member lacks a unique active registered implementation')
            found = []
            for (spec,slot,segment,fn),forwarders in sorted(active.items()):
                body = self.modules[segment][fn]
                detail = candidate(segment,fn,body)
                if not detail:
                    raise ValueError('Context enumerator implementation does not prove the recorded layout or cleanup')
                found.append(dict(methodSpecIndex=spec,tableSlot=slot,segmentSha256=segment,functionIndex=fn,
                                  sha256=body['sha256'],abi=abi,shadowedForwarders=forwarders,**detail))
            return found

        def extent(segment, fn, body):
            storage = self.aggregate_result_storage(segment,fn,record['size'])
            return dict(returnStorage=storage) if storage else None

        def field_read(segment, fn, body):
            start = body['offset']
            expr, locals_ = instructions(self.module_bytes[segment][start:start+body['bytes']],
                                        state_constants=True,typed_locals=True,object_abi=True)
            expected = [(0x20,0),load]
            if not locals_ and expr in (expected+[(0x0b,)],expected+[(0x0f,),(0x0b,)]):
                return dict(fieldOffset=load[2])
            return None

        def dead_cleanup(segment, fn, body):
            return dict(inlinedNoOp=True) if self.noop_function(segment,fn) else None

        get_proofs, move_proofs, current_proofs, dispose_proofs = [], [], [], []
        for origin in native_proofs:
            source_spec = origin['methodSpecIndex']
            definition, classes, method_args = self.method_spec(source_spec)
            if definition!=method['index'] or classes:
                raise ValueError('Context enumerator does not belong to the original open method')
            closed_args = closed_callee_arguments(args,method['genericContainerIndex'],method_args,parameter_kind=30)
            closed_enum = closed_callee_arguments(move_args,method['genericContainerIndex'],method_args,parameter_kind=30)
            get_proofs.append(dict(callerMethodSpec=source_spec,classArguments=[a['name']for a in closed_args],
                                   bodies=implementations(getter,closed_args,get_abi,extent)))
            current_proofs.append(dict(callerMethodSpec=source_spec,
                                      bodies=implementations(current,closed_enum,dict(params=[127,127],results=[127]),field_read)))
            dispose_proofs.append(dict(callerMethodSpec=source_spec,
                                      bodies=implementations(cleanup,closed_enum,dict(params=[127,127],results=[]),dead_cleanup)))
            bound = [site for site in origin.get('originalCalls',()) if site.get('context',{}).get('contextMethodSpecIndex')==advance['methodSpecIndex']]
            if not bound or any(site['context']['metadataMethodIndex']!=move['index']
                                or site['context']['classArguments']!=[a['name'] for a in closed_enum]
                                or site['signature']!=dict(params=[127,127],results=[127]) for site in bound):
                raise ValueError('Context enumerator advance has no protected MethodSpec binding')
            if origin is native_proofs[0] and (origin['segmentSha256']!=sh or
                    not {call[1] for call in record['moveCalls']} <= {site['index'] for site in bound}):
                raise ValueError('Context enumerator advance table slot differs from the call site')
            move_proofs.append(dict(callerMethodSpec=source_spec,calls=bound))
        collection_name = field_type(self.resolver.name(collection)+'<'+','.join(a['name'] for a in args)+'>')
        return dict(target=dict(receiverTypeName=collection_name,receiverTypeIndex=collection,receiverClassArguments=args),
                    enumeratorType=field_type(enum_type['name']),
                    current=[dict(field,target=prop['propertyName'],inlinedAccessor=dict(read,implementations=current_proofs))],
                    evidence=dict(getEnumerator=dict(get,implementations=get_proofs,frameLayout=frame),
                                  moveNext=[dict(advance,implementations=move_proofs) for _ in record['moveCalls']],
                                  dispose=dict(dispose,metadataMethodIndex=cleanup['index'],interfaceMethod=declaration['index'],
                                               interfaceDispatchSlot=virtual_slot,implementations=dispose_proofs)))

    def method_context_for(self, m,sh,interface_constraints=None,variant=None):
        from grea.recovery.code.wasm.wasm_method_context import MethodContext
        context_owner,context_method=m['declaringType'],m['index']
        def context_entry(context_slot,kind):
            described,context_evidence=self.class_context(context_owner,context_slot,kind,method=context_method)
            opened=self.open_method_argument(described,type_token=kind=='type')if kind!='method'else None
            if opened:described=dict(described,openIdentity=opened['identity'],openBound=opened['typeDefinitionIndex'],openReference=opened['referenceConstraint'])
            return described,context_evidence
        def value_usage(slot):
            value,proof=self.class_context(context_owner,slot,'type-or-method',method=context_method)
            if 'methodSpecIndex' in proof:
                return self.resolver.method_spec_usage(value),proof
            described,proof=context_entry(slot,'type')
            return dict(kind='il2cpp-type',type=described),proof
        def table_lookup(slot, abi):
            target,body=self.event_dispatch(sh,('indirect',slot,abi))
            if not body:
                raise ValueError('Generic class lookup table entry has no source body')
            return dict(tableSlot=slot,segmentSha256=target,**self.lookup_generic_class(target,body['functionIndex']))
        enumerator = None
        if variant and variant['kind']=='equivalent-generic-method-implementations':
            enumerator = lambda *args:self.context_enumerator_plan(m,sh,variant,*args)
        return MethodContext(context_entry,
                             lambda specification,signature:self.context_method_target(context_owner,specification,signature),
                             lambda fn:self.lookup_generic_class(sh,fn),lambda key,at,count:self.frame_zero(sh,key,at,count),self.module_types[sh],
                             interface_constraints,table_lookup,value_usage,
                             enumerator=enumerator)

    def dictionary_loop_helpers(self, owner, sh, shape, usage, key_type, object_string):
        from .wasm_shared_virtuals import vtable_reader

        def verify(ok, role):
            if not ok:
                raise ValueError('Shared dictionary loop has an unproved '+role)

        source = {}
        for role, calls_ in shape['calls'].items():
            if not isinstance(calls_[0][0],tuple):
                continue
            proof = []
            for key, abi in calls_:
                kind, index, typing = key
                if kind=='direct':
                    body, segment = self.modules[sh].get(index),sh
                else:
                    found = self.unique_table_entry(sh,(index,typing))
                    body,segment = found or (None,None)
                verify(body and body['typeSignature']==abi,role+' ABI')
                fn = body['functionIndex']
                native = dict(segmentSha256=segment,functionIndex=fn,sha256=body['sha256'])
                if role in ('type-init','logger-init'):
                    initializer = self.class_initializers.get((sh,key)) or self.class_initializers.get((segment,('direct',fn,0)))
                    ti = usage['type' if role=='type-init' else 'logger']['type'].get('typeDefinitionIndex')
                    verify(initializer and ti in initializer['allowedTypes'],role)
                elif role=='class-lookup':
                    native = dict(native,**self.lookup_generic_class(segment,fn))
                elif role in ('object-allocation','array-allocation'):
                    found = self.allocators.get((sh,key)) or self.allocators.get((segment,('direct',fn,0)))
                    verify(found and found.get('kind','object')==role.removesuffix('-allocation'),role)
                elif role in ('checked-cast','array-store-check'):
                    found = self.runtime_check(sh,key)
                    verify(found and found['kind']==role,role)
                elif role in ('list-interface','virtual-string'):
                    found = self.invoker(sh,key)
                    verify(found and not found['arguments'] and found['results']==[127] and not found['structReturn']
                           and 'fixedSlot' not in found and found['kind']==('interface' if role=='list-interface' else 'virtual'),role)
                else:
                    target = self.source_call(owner,sh,key,True)
                    verify(target,role)
                    if role=='runtime-type':
                        verify(target.get('typeofCall'),role)
                    elif role=='comparer':
                        verify(target['static'] and not target['parameters'] and target.get('propertyKind')=='get'
                               and target['result']['storage']=='reference',role)
                    elif role=='logger':
                        verify(target['static'] and target['result']['storage']=='void'
                               and [p['type'] for p in target['parameters']]==['string','object[]']
                               and target['receiverTypeIndex']==usage['logger']['type'].get('typeDefinitionIndex'),role)
                    elif role=='value-string':
                        primitive = self.primitive_types.get(key_type['name'])
                        member = self.md['methods'][object_string]
                        verify(primitive is not None and not target['static'] and target['name']==member['name']
                               and target['receiverTypeIndex']==primitive and not target['parameters']
                               and target['result']['identity']=='string'
                               and vtable_reader(self.raw,self.md['types'])(primitive,member['slot'])==(3,target['metadataMethodIndex']),role)
                    native.update(metadataMethodIndex=target['metadataMethodIndex'])
                    if role in ('comparer','logger','value-string'):
                        native.update({k:target[k] for k in ('owner','name','propertyName') if k in target})
                proof.append(native)
            verify(all(row==proof[0] for row in proof),role+' repeated effects')
            source[role] = proof[0]
        return source

    def generic_iteration(self, m, plan, fields, parameters, ret):
        from .wasm_method_prefixes import common_iteration
        container=m['genericContainerIndex']
        original=plan['opened']
        reason='Generic method specializations diverge in this conditional branch'
        def lift(row,program,arm):
            definition,owners,arguments=self.method_spec(row['methodSpecIndex'])
            if definition!=m['index'] or owners or len(arguments)!=len(original):
                raise ValueError('Generic iteration specialization has different source parameters')
            specialized=list(original)
            for n,parameter in enumerate(original):
                if not parameter.get('typeOnly'):
                    continue
                td=arguments[n]
                if td.get('byRef') or td.get('pinned') or td['typeKind'] not in (*range(2,15),18,28):
                    raise ValueError('Generic iteration needs a registered primitive or reference representation')
                specialized[n]=dict(self.closed_descriptor(td,m['declaringType'],False),referenceConstraint=False,typeDefinitionIndex=None)
            self.open_method_arguments[container]=specialized
            sh=row['segmentSha256']
            context=self.method_context_for(m,sh,plan['interfaceConstraints'])
            try:
                body=self.object_body(m,sh,program,fields,parameters,ret,dict(open_context=context,canonical_locals=True,
                                 unrecovered_tail=(arm['omittedBytes'][0],reason)))
                return body,list(context.proof)
            finally:
                self.open_method_arguments[container]=original
        body,rows=common_iteration(plan['proof']['implementations'],self.functions,lift)
        return body,dict(plan['proof'],kind='common-generic-loop-branch',implementations=rows,context=rows[0]['context']),reason

    def iterator_cleanup(self, owner, sh, fn):
        from .wasm_call_parameters import unused_entry_parameter
        entries = self.function_methods.get((sh, fn), ())
        if len(entries) != 1:
            return None
        index, slot = entries[0]
        m = self.md['methods'][index]
        cb, data, segment = self.functions[slot]
        if (m['declaringType'] != owner or m['parameterCount'] or m['flags'] & 7 != 1
                or m['flags'] & (0x10 | 0x40 | 0x400) or m['genericContainerIndex'] >= 0
                or not re.fullmatch(r'<>m__Finally\d+', m['name']) or self.descriptor(m['returnTypeIndex'], owner)['storage'] != 'void'
                or not cb or segment != sh or cb['typeSignature'] != dict(params=[0x7f,0x7f], results=[])):
            return None
        if not unused_entry_parameter(data[cb['offset']:cb['offset']+cb['bytes']], 1):
            return None
        return dict(metadataMethodIndex=index, nativeName='GreaSourceMethod'+str(index), source=dict(
            slot=slot, segmentSha256=sh, functionIndex=fn, sha256=cb['sha256']))

    def project_receiver(self, target):
        from .owner_declarations import method_rows
        from .source_signatures import required_signature, return_spelling
        from .wasm_receiver_bodies import projection
        callee=target['metadataMethodIndex']
        if callee in self.receiver_cache:
            return self.receiver_cache[callee]
        self.receiver_cache[callee]=None
        method=self.md['methods'][callee]
        ti=method['declaringType']
        t=self.md['types'][ti]
        try:
            member='GreaDirectCall'+str(callee)
            if member in self.blocks[ti] or t['genericContainerIndex']>=0 or (t['byvalTypeIndex'],member) in self.nested_names:
                return None
            row=method_rows(self.md,t,self.blocks[ti])[callee-t['methodStart']]
            sig=required_signature(row['signature'])
            parts=split_arguments(sig.split('(',1)[1].rsplit(')',1)[0])
            if len(parts)!=method['parameterCount']:
                return None
            params=[]
            for n,part in enumerate(parts):
                spelling,name=part.rsplit(' ',1)
                if not re.fullmatch(r'@?[A-Za-z_]\w*',name):return None
                index=method['parameterStart']+n
                if index<0 or (index+1)*12>self.psize:return None
                key=struct.unpack_from('<i',self.raw,self.pstart+index*12+8)[0]
                desc=self.decorate(self.descriptor(key,ti,spelling,by_ref=True),ti)
                if desc.get('byRef'):return None
                params.append(dict(desc,name=name))
            result=self.decorate(self.descriptor(method['returnTypeIndex'],ti,return_spelling(sig,method['name'])),ti)
            cb,data,sh=self.functions[target['evidence']['slot']]
            source=data[cb['offset']:cb['offset']+cb['bytes']]
            # The same full lowering must work without a managed instance or another projection.
            lifted=self.object_body(method,sh,source,{},params,result,dict(receiver_body=None))
            self.receiver_cache[callee]=projection(target,member,params,result,lifted,self.assembly_of(ti))
        except (IndexError,KeyError,ValueError):
            pass
        return self.receiver_cache[callee]

    def unused_word_argument(self, segment,fn,fingerprint,index):
        from .wasm_call_parameters import unused_entry_parameter
        source=self.modules.get(segment,{}).get(fn)
        if (not source or source['sha256']!=fingerprint or not 0<=index<len(source['typeSignature']['params'])
                or source['typeSignature']['params'][index]!=0x7f):
            return False
        raw_body=self.module_bytes[segment][source['offset']:source['offset']+source['bytes']]
        return unused_entry_parameter(raw_body,index,branch_joins=True)

    def monitor_call(self, owner, sh, key, release):
        member = self.source_call(owner, sh, key, True)
        if (not member or member.get('owner') != 'System.Threading.Monitor' or not member.get('static')
                or member['name'] != ('Exit' if release else 'Enter')
                or member['result']['identity'] != 'void'
                or self.assembly_of(member['receiverTypeIndex']) not in ('mscorlib.dll', 'System.Private.CoreLib.dll')):
            return None
        params = [(p['identity'], p.get('byRef')) for p in member['parameters']]
        expected = [('object', None)] if release else [('object', None), ('bool', 'ref')]
        if params == expected:
            return dict(member['evidence'], metadataMethodIndex=member['metadataMethodIndex'])

    def monitor_release(self, owner, sh, foreign, function, abi):
        candidates = []
        for index, slot in self.function_methods.get((foreign, function), ()):
            if self.md['methods'][index]['name'] == 'Exit':
                proof = self.monitor_call(owner, sh, ('indirect', slot, abi), True)
                if (proof and proof['metadataMethodIndex'] == index
                        and proof['segmentSha256'] == foreign and proof['functionIndex'] == function):
                    candidates.append((slot, proof))
        return candidates[0] if len(candidates) == 1 else None

    def object_body(self, m, sh, source, fields, parameters, ret, inner_extra=None, owner_name=None):
        from .wasm_state_frames import stack_pointer_globals

        owner,i=m['declaringType'],m['index'];t=self.md['types'][owner]
        if not owner_name and is_iterator_name(t['name']):
            owner_name = managed_iterator_name(self.resolver.name(owner), owner)
        extra=dict(receiver_body=self.project_receiver,zero_closed_field=self.zero_closed_field,
                   frame_payload_size=self.payload_size,
                   zero_field_range=lambda fn,ti,at,count,**kw:self.zero_field_range(sh,fn,ti,at,count,**kw),
                   method_spec_delegate=lambda *args:self.closed_delegate_group(owner,*args))
        extra.update(inner_extra or {})
        vector_elements = extra.pop('vector_elements', {})
        opaque_results = not extra.get('diagnostic') or 'frame_hints' in extra
        calls = self.bound_calls(owner,sh,True,opaque_results=opaque_results,
                            value_properties=extra.pop('value_properties',False),
                            frame_receiver_snapshots=bool(extra.get('frame_receiver_layout')))
        exceptions = self.exception_bindings.get(sh)
        if exceptions:
            exceptions = dict(exceptions, monitor_acquire=lambda key: self.monitor_call(owner, sh, key, False),
                              monitor_release=lambda segment, fn, abi: self.monitor_release(owner, sh, segment or sh, fn, abi))
        return lower_state_ir(source,fields,parameters,ret,exceptions=exceptions,static=bool(m['flags']&0x10),calls=calls,
            stack_globals=stack_pointer_globals(self.binding_imports.get(sh, {})),
            generic_calls=lambda key,usage,owner=owner,sh=sh:self.generic_call(owner,sh,key,usage,opaque_results=opaque_results),
            initializer=self.delegates.get(sh,{}).get('initializer'),
            # A generic method's context entries are resolved at negative pseudo-addresses.
            resolve_usage=lambda address,owner=owner,opened=(inner_extra or {}).get('open_context'):(opened.usage(address)if address<0 and hasattr(opened,'usage')else None)or self.source_usage(address,owner),
            object_abi=True,static_fields=lambda ti:self.static_fields_for(owner,ti),source_method=m['index'],exception_root=self.exception_root,
            iterator_cleanup=(lambda fn:self.iterator_cleanup(owner,sh,fn)) if (m['name'] == 'System.IDisposable.Dispose'
                and not m['parameterCount'] and not m['flags'] & 0x10 and ret['storage'] == 'void' and is_iterator_name(self.md['types'][owner]['name'])) else None,
            class_initializers={k:v for (sha,k),v in self.class_initializers.items()if sha==sh},allocators={k:v for (sha,k),v in self.allocators.items()if sha==sh},allocation_facts=self.allocation_facts,
            runtime_helper_alias=lambda key,sh=sh:self.runtime_helper_alias(sh,key),unused_word_argument=self.unused_word_argument,
            owner_type=owner_name or self.resolver.name(owner),call_signatures=self.module_types[sh],owner_index=owner,receiver_compatible=self.receiver_compatible,reference_assignable=self.reference_assignable,target_api=self.target_api,target_unavailable=self.target_unavailable,common_reference=lambda a,b,owner=owner:self.common_reference(a,b,owner),
            reference_layout=lambda ti,owner=owner:self.reference_layout(ti,owner),closed_reference_layout=lambda ti,args,owner=owner:self.closed_reference_layout(ti,args,owner),array_element=lambda name:vector_elements.get(name) or self.element_for(name,owner),invoker=lambda key,sh=sh:self.invoker(sh,key),virtual_target=lambda info,ti=None,slot=None,interface_arguments=None,*,method_usage=None,owner=owner:self.virtual_target(owner,info,ti,slot,interface_arguments,method_usage=method_usage),
            inlined_write=lambda ti,offset,op,align,arguments=None,owner=owner,i=i:self.inlined_write(owner,ti,offset,op,align,i,arguments),inlined_read=lambda ti,offset,op,align,generic=None,owner=owner,i=i:self.inlined_generic_read(owner,generic[0],generic[1],offset,op,align,i)if generic else self.inlined_read(owner,ti,offset,op,align,i),
            inlined_effects=lambda definition,address,owner=owner,i=i:self.inlined_effects(owner,definition,address,i),static_words=extra.pop('static_words',self.static_table_words),
            nullable_boolean=lambda ti,at,address:self.nullable_boolean_store(owner,ti,at,address),
            wide_nullable=lambda ti,at,address,store:self.wide_nullable_field(owner,ti,at,address,store),
            array_store_native=lambda key,ti:self.array_store_native(sh,key,ti),
            inline_interface=lambda fn,addr,slot,sig,n:self.inline_interface_target(owner,sh,fn,addr,slot,sig,n),
            enumerator_loop=lambda record,usages,owner=owner,sh=sh:self.enumerator_loop(owner,sh,record,usages),
            method_group=lambda mi,owner=owner:self.method_group(owner,mi),virtual_method=self.virtual_slot_method,
            static_delegate_matches=lambda mi,invoke,owner=owner:self.static_delegate_matches(owner,mi,invoke),trivial_constructor=lambda ti,owner=owner:self.trivial_constructor(owner,ti),value_layout=lambda ti,owner=owner:self.value_layout(owner,ti),primitive_types=self.primitive_types,system_type_index=self.system_type_index,value_descriptor=lambda ti,owner=owner:self.value_descriptor(owner,ti),delegate_of=lambda desc,owner=owner:self.delegate_of(desc,owner),
            dropped_generic_constructor=lambda ti,arguments,usage: self.dropped_generic_constructor(owner,ti,arguments,usage),
            constructor_body=lambda ti,owner=owner:self.constructor_body(owner,ti),single_store_constructor=lambda ti,op,align,at:self.single_store_constructor(owner,ti,op,align,at),
            store_constructors=lambda ti:self.store_constructors(owner,ti),inlined_methods=lambda ti,first,owner=owner,i=i:self.inlined_methods(owner,ti,first,i),inline_bodies=lambda ti,owner=owner,i=i:self.inline_bodies(owner,ti,i),
            generic_static_type=lambda d,a,owner=owner:self.generic_static_type(owner,d,a),generic_constructor=lambda key,definition,cargs,owner=owner,sh=sh:self.generic_constructor(owner,sh,key,definition,cargs)if cargs else self.fresh_delegate(owner,sh,key,definition),
            # Event accessors keep their dedicated proof and rendering: their delegate cast is not lowered as a general cast.
            runtime_check=lambda key,sh=sh,derive=not(m['flags']&0x800 and m['name'].startswith(('add_','remove_'))):self.runtime_check(sh,key,derive),frame_zero=lambda key,at,count,sh=sh:self.frame_zero(sh,key,at,count),
            frame_transfer=lambda fn,space,dst,src,count,sh=sh:self.frame_transfer(sh,fn,space,dst,src,count),
            frame_transfer_slot=lambda slot,space,dst,src,count,sh=sh:self.frame_transfer_slot(sh,slot,space,dst,src,count),
            frame_copy_result=lambda key,sh=sh:self.frame_copy_result(sh,key),
            member_to_frame=lambda key,dst,ti,src,count:self.member_to_frame(owner,sh,key,dst,ti,src,count),
            value_read=lambda ti,at,op,align:self.value_read(owner,ti,at,op,align,i),
            value_property_access=lambda ti,at,op,align,store:self.value_property_access(owner,ti,at,op,align,store,i),
            value_copy_parameter=self.whole_value_parameter,
            nonnull_receiver=lambda key,ti:self.nonnull_receiver_factory(owner,sh,key,ti),
            rgctx_call=lambda usage,at,n,sig,owner=owner,**opts:self.rgctx_call(owner,usage,at,n,sig,**opts),
            constructor_kind=m['name']if m['name']in ('.ctor','.cctor')else None,base_constructor_of=extra.pop('base_constructor_of',self.constructor_parent(owner))if m['name']=='.ctor' and not m['flags']&0x10 else None,
            field_initializers_allowed=m['name']=='.ctor' and not m['flags']&0x10 and sum(x['name']=='.ctor'and not x['flags']&0x10 for x in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])==1,**extra)

    def shared_static_assignment(self, m, t):
        from grea.recovery.code.wasm.generic_declarations import type_parameters
        from grea.recovery.code.wasm.owner_declarations import method_rows
        from grea.recovery.code.wasm.wasm_generic_facts import closed, type_key
        owner, index = t['index'], m['index']
        if (not self.class_context or t['genericContainerIndex'] < 0 or not m['flags'] & 0x10 or m['flags'] & 0x2400
                or m['parameterCount'] != 1 or self.resolver.registered_type(m['returnTypeIndex'])['typeKind'] != 1):
            return None
        pos = m['parameterStart'] * 12
        if pos < 0 or pos + 12 > self.psize:
            raise ValueError('Shared static parameter outside metadata')
        parameter = self.resolver.registered_type(struct.unpack_from('<i', self.raw, self.pstart + pos + 8)[0])
        if parameter['typeKind'] != 19 or parameter.get('genericContainerIndex') != t['genericContainerIndex'] or parameter['byRef'] or parameter['pinned']:
            return None
        self.index_class_instantiations()
        if index in self.unbound_shared_methods:
            raise ValueError('Shared setter has an ambiguous or unavailable registered implementation')
        entries = sorted(set(self.spec_entries[index]))
        if not entries or len(entries) > 128:
            return None
        parameters = type_parameters(self.raw, t)
        declaration = method_rows(self.md, t, self.blocks[owner])[index - t['methodStart']]['signature']
        argument = declaration.partition('(')[2].partition(')')[0].split()
        if len(argument)!=2 or argument[0]!=parameter['name'] or not re.fullmatch(r'@?[A-Za-z_]\w*',argument[1]):
            raise ValueError('Shared static parameter differs from its declaration')
        field_id = None
        implementations = []
        for method_spec_index, inst, sh, fn in entries:
            cb = self.modules[sh][fn]
            slot = self.generic_slots[method_spec_index]
            if slot is None or cb['typeSignature'] != dict(params=[0x7f,0x7f], results=[]):
                raise ValueError('Shared setter implementation slot or ABI differs')
            arguments = self.resolver.inst(inst)
            if len(arguments) != len(parameters) or not all(closed(a) and self.closed_reference(a) for a in arguments):
                raise ValueError('Shared setter has unsupported value-type specializations')
            def lookup(function):
                helper = self.modules[sh].get(function)
                if not helper or helper['typeSignature'] != dict(params=[0x7f,0x7f],results=[0x7f]):
                    raise ValueError('Generic context class lookup ABI differs')
                return self.module_bytes[sh][helper['offset']:helper['offset']+helper['bytes']], dict(functionIndex=function,sha256=helper['sha256'])
            context_index, offset, helpers = self.reference_assignment(self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],
                lookup, lambda init: self.runtime_checks.get((sh,init)))
            context, proof = self.class_context(owner, context_index)
            context_args = context['arguments']
            if (len(context_args)!=len(parameters) or any(a.get('genericContainerIndex')!=t['genericContainerIndex'] or
                    a.get('number')!=n or a['typeKind']!=19 or a['byRef'] or a['pinned'] for n,a in enumerate(context_args))):
                raise ValueError('Generic static context does not preserve declaring type arguments')
            field = self.layout_for(owner,owner,static_mode=True,generic=(arguments,[])).get(offset)
            if (not field or field.get('sourceFieldReadonly') or field['storage']!='reference'
                    or type_key(self.resolver.registered_type(field['sourceTypeIndex']))!=type_key(parameter)):
                raise ValueError('Generic static field and parameter identities differ')
            if field_id is not None and field_id!=field['metadataFieldIndex']:
                raise ValueError('Shared implementations write different fields')
            field_id = field['metadataFieldIndex']
            implementations.append(dict(methodSpecIndex=method_spec_index,slot=slot,segmentSha256=sh,functionIndex=fn,
                sha256=cb['sha256'],context=proof,fieldIndex=field_id,fieldOffset=offset,**helpers))
        first=implementations[0]
        target='@'+field['target']
        if field['target']==argument[1].lstrip('@'):
            from grea.recovery.code.wasm.wasm_state_ir import csharp_type
            name=csharp_type(self.resolver.name(owner))
            if not name or t['declaringIl2CppTypeIndex']>=0:
                raise ValueError('Overlapping generic parameter and field require a qualified owner')
            target='global::'+name+'<'+', '.join('@'+p['name'] for p in parameters)+'>.'+target
        return dict(type=self.md['qualifiedNames'][owner],typeIndex=owner,metadataMethodIndex=index,token=m['token'],
            signature=declaration,qualifiedSignature=declaration,kind='shared-generic-static-store',
            source=target+' = @'+argument[1].lstrip('@')+';', sharedImplementations=implementations,
            **{key:first[key] for key in ('slot','segmentSha256','functionIndex','sha256')},
            fields=[],fieldBindings=[],parameterBindings=[dict(sourceName=argument[1],nativeName=argument[1])],
            dependenciesNotClaimedRestored=[],fragment=f'fragments/{index}.cs.txt')
