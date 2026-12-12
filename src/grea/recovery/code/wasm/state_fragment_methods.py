"""Steps of prepare() that lower each requested method and write the fragment outputs.

Mixin of ``state_fragments._Prepare``; its methods share the state of one call.
"""

import hashlib
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path

from grea.kernel.io import new_output, safe, write_json
from grea.recovery.code.wasm.iterator_owners import is_iterator_name
from grea.recovery.code.wasm.source_signatures import split_arguments
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.recovery.code.wasm.wasm_state_delegates import recognize as delegate_binding
from grea.recovery.code.wasm.wasm_state_ir import lower as lower_state_ir
from grea.recovery.code.wasm.wasm_state_methods import resource_transition, scalar, struct_accessor
from grea.recovery.code.wasm.wasm_value_abi import i64_identity_conversion, opaque_i64_conversion_body, opaque_method_abi, opaque_result_abi, wasm_type


def recheck_narrow_frame_layout(lower, options):
    """Discover typed byte/halfword cells after source members have been bound."""
    hints = []
    options = dict(options)
    for _ in range(16):
        discovered = []
        attempt = dict(options, frame_hints=discovered)
        if hints:
            attempt['frame_plan'] = hints
        try:
            return lower(attempt)
        except (ValueError, IndexError, KeyError) as error:
            if str(error) == 'Object IR control-flow local type differs' and not options.get('split_zero_assignments'):
                options.update(split_zero_locals=True, split_zero_assignments=True)
                continue
        # A rejected store can precede the ref call or boxing operation that
        # supplies its type. Discovery may proceed across that store.
        try:
            lower(dict(attempt, diagnostic=True))
        except (ValueError, IndexError, KeyError):
            pass
        new = [cell for cell in discovered if cell not in hints]
        if not new or not hints and not any(cell[1]['size'] in (1,2) for cell in new):
            break
        hints.extend(cell for i, cell in enumerate(new) if cell not in new[:i])
    return None


def recheck_frame_receivers(lower, layout, **proof_options):
    """Retry with component receiver layouts discovered at bound call sites."""
    plan, write_plan = [], {}
    for _ in range(16):
        discovered, writes = [], {}
        options = dict(proof_options, frame_receiver_layout=layout, frame_hints=discovered,
                       frame_write_hints=writes, frame_plan=plan, frame_write_plan=write_plan)
        try:
            return lower(options)
        except (ValueError, IndexError, KeyError):
            pass
        if not any(hint[1].get('receiverLayout') for hint in discovered):
            lower(dict(options, diagnostic=True))
        new = [hint for hint in discovered if hint not in plan]
        if new:
            plan.extend(hint for n, hint in enumerate(new) if hint not in new[:n])
        elif writes and write_plan != writes:
            write_plan = writes
        else:
            return None
    return None


def recheck_inline_member_copies(lower):
    """Seed whole copies only after the existing scalar-frame paths have failed."""
    plan, write_plan = [], {}
    for _ in range(16):
        hints, writes = [], {}
        options = dict(inline_member_copies=True, frame_hints=hints, frame_plan=plan,
                       frame_write_hints=writes, frame_write_plan=write_plan)
        try:
            candidate = lower(options)
            if any(op['kind'] == 'inline-member-frame-copy' for op in candidate['stateIR']['operations']):
                return candidate
            return None
        except (ValueError, IndexError, KeyError):
            pass
        lower(dict(options, diagnostic=True))
        added = [hint for hint in hints if hint not in plan]
        if added:
            plan.extend(hint for i, hint in enumerate(added) if hint not in added[:i])
        elif writes and writes != write_plan:
            write_plan = writes
        else:
            break
    return None


def recheck_private_narrow_frame(lower, frame_hints):
    """Collect private native widths alongside type seeds from registered consumers."""
    from .wasm_frame_views import narrow_frame_plan

    typed, raw = list(frame_hints), []
    plan = []
    for _ in range(8):
        more_typed, more_raw = [], []
        discovery = dict(frame_hints=more_typed, narrow_frame_hints=more_raw, private_frame_views=True)
        if plan:
            discovery['frame_plan'] = plan
            try:
                return lower(discovery)
            except ValueError:
                pass
        lower(dict(discovery, diagnostic=True))
        for target, hints in ((typed, more_typed), (raw, more_raw)):
            target.extend(hint for i, hint in enumerate(hints) if hint not in target and hint not in hints[:i])
        if not raw:
            break
        refined = narrow_frame_plan(typed, raw)
        if refined == plan:
            break
        plan = refined
    return None


def recheck_member_copies(lower, options, signature):
    """Recheck the frame producers and member copies in the same instruction stream."""
    hints, writes = [], {}
    diagnostic = dict(options, diagnostic=True, frame_hints=hints, frame_write_hints=writes,
                      function_signature=signature)
    try:
        lower(diagnostic)
    except (ValueError, IndexError, KeyError):
        pass

    for _ in range(16):
        if not hints or not writes:
            return None
        additional, observed = [], {}
        try:
            return lower(dict(options, frame_plan=hints, frame_write_plan=writes,
                              frame_hints=additional, frame_write_hints=observed))
        except (ValueError, IndexError, KeyError):
            pass
        added = [hint for i, hint in enumerate(additional) if hint not in hints and hint not in additional[:i]]
        new_writes = {key: proof for key, proof in observed.items() if key not in writes}
        if not (added or new_writes) or any(key in writes and writes[key] != proof for key, proof in observed.items()):
            return None
        hints.extend(added)
        writes.update(new_writes)
    return None


def recheck_private_frame_layout(lower, frame_hints, options):
    """Discover layouts and checked producers under the same private-frame rules used for replay."""
    plan, write_plan = list(frame_hints), {}
    for _ in range(16):
        discovered, writes = [], {}
        attempt = dict(options, frame_plan=plan, frame_write_plan=write_plan,
                       frame_hints=discovered, frame_write_hints=writes)
        try:
            return lower(attempt)
        except (ValueError, IndexError, KeyError) as error:
            if str(error) == 'Object IR symbolic local crosses an unproved merge' and not options.get('rematerialize_addresses'):
                options = dict(options, rematerialize_addresses=True)
                continue
        try:
            lower(dict(attempt, diagnostic=True))
        except (ValueError, IndexError, KeyError):
            pass
        new = [hint for i, hint in enumerate(discovered) if hint not in plan and hint not in discovered[:i]]
        if new:
            plan.extend(new)
            write_plan = {}
        elif writes and writes != write_plan:
            write_plan = writes
        else:
            break
    return None


# A phase that ends the whole function early (a bare return) returns this.
PHASE_DONE = type('PhaseDone', (), {'__repr__': lambda self: 'PHASE_DONE'})()


class _MethodState:
    """Names the steps of one lower_method call share (the former locals of one loop iteration)."""
    __slots__ = (
        'attempts', 'body', 'bound', 'external_refs', 'fields', 'generic_method', 'lifted', 'm', 'owner',
        'parameters', 'parts', 'result', 'ret', 'rows', 'sh', 'signature', 'slot', 'source', 't',
    )


class MethodSteps:
    def lift_scalar_conversion(self, ms):
        """Restore the exact conversion used to expose or write an opaque payload."""
        m, owner = ms.m, ms.owner
        if (m['name'] not in ('op_Implicit', 'op_Explicit') or m['flags'] & 0x857 != 0x816
                or m['genericContainerIndex'] >= 0 or len(ms.parameters) != 1
                or m['index'] in self.adapted_methods
                or not i64_identity_conversion(ms.source, ms.body['typeSignature'])):
            return False
        parameter, = ms.parameters
        if 'opaqueI64' not in parameter and 'opaqueI64' not in ms.ret:
            return False
        field = self.layout_for(owner, owner, unboxed=True).get(0, {})
        conversion = opaque_i64_conversion_body(parameter, ms.ret, field, owner)
        if not conversion:
            return False
        source, direction = conversion
        if direction == 'fromBits':
            ms.ret = dict(ms.ret, storage='managed-i64')
        else:
            ms.parameters = [dict(parameter, storage='managed-i64')]
        ms.lifted = dict(kind='source-opaque-i64-conversion', source=source, fields=[],
                         stateIR=dict(operations=[dict(kind='managed-scalar-identity-body',
                             direction=direction, metadataFieldIndex=field['metadataFieldIndex'])]))
        return True

    def lower_methods(self):
        """Lower every requested method into a fragment row or a blocked record."""
        for i in self.ids:
            self.lower_method(i)

    def lower_method(self, i):
        """Lower method i into a fragment row, or record why it is blocked."""
        ms = _MethodState()
        blocked = self.blocked
        # A proof for one method must not spend the next method's type visits.
        self.resolver.type_visits = 0
        ms.m=self.md['methods'][i];ms.owner=ms.m['declaringType'];ms.t=self.md['types'][ms.owner];ms.attempts=[];ms.body=None;ms.sh=None
        ms.external_refs=[]
        self.open_method_arguments.clear();ms.generic_method=None
        try:
            if self.method_source(ms, i) is PHASE_DONE:
                return
            self.method_descriptors(ms)
            self.lift_method(ms, i)
            self.record_method(ms, i)
        except (ValueError,KeyError,IndexError)as error:
            if str(error).startswith('provider_surface_') and not any(a['reason']==str(error) for a in ms.attempts):
                ms.attempts.append(dict(pattern='provider-reference', reason=str(error)))
            gap=dict(metadataMethodIndex=i,type=self.md['qualifiedNames'][ms.owner],reason=str(error),attempts=ms.attempts,sourceBody=dict(sha256=ms.body['sha256'],segmentSha256=ms.sh,bytes=ms.body['bytes'])if ms.body else None)
            if ms.external_refs:
                gap['externalCalls']=dict(wrapperFunctionIndex=ms.body['functionIndex'],slot=ms.slot,directImports=ms.external_refs)
            if i in self.lookup_attempts:
                gap['staticLookupTables']=list(self.lookup_attempts[i].values())
            blocked.append(gap)

    def method_source(self, ms, i):
        """Generic method plan, declared signature and function slot, and the source body."""
        m, owner, rows, t = ms.m, ms.owner, self.rows, ms.t
        if m['genericContainerIndex'] >= 0:
            try:
                if (not self.class_context or t['genericContainerIndex'] >= 0 or not m['flags'] & 0x10
                        or (owner,i-t['methodStart']) in self.ordinal or m['flags'] & 0x2440 or not 1 <= m['parameterCount'] <= 8
                        or not self.resolver.registered_type(m['returnTypeIndex']).get('methodParameter')):
                    raise ValueError('Nongeneric source methods only')
                from .wasm_method_readers import recover as recover_reader
                from .wasm_shared_events import effective_entries
                self.index_class_instantiations()
                if i in self.unbound_shared_methods:
                    raise ValueError('Generic reader implementation slot unavailable or ambiguous')
                helpers = {sha:dict(initializer=self.delegates.get(sha,{}).get('initializer'),classInitializers={
                    key[1]:review for (segment,key),review in self.class_initializers.items() if segment == sha and key[0] == 'direct'})
                    for sha in self.modules}
                if m['parameterCount'] == 2:
                    from .wasm_generic_lookups import VALUE_ABI, recover as recover_lookup
                    groups = defaultdict(list)
                    for row in self.reader_entries[i]:
                        _, _, args_ = self.method_spec(row[0])
                        if len(args_) == 1:
                            groups[VALUE_ABI.get(args_[0]['typeKind'],127)].append(row)
                    if set(groups) == {126,127} and sum(map(len,groups.values())) == len(self.reader_entries[i]):
                        entries = {}
                        for ms.result, group in groups.items():
                            entries.update(effective_entries(group,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,
                                self.imports,self.binding_imports,abi=dict(params=[127]*3,results=[ms.result])))
                        rows.append(recover_lookup(m,t,md=self.md,raw=self.raw,resolver=self.resolver,block=self.blocks[owner],entries=entries,
                            specs=self.reader_specs[i],method_spec=self.method_spec,reference=self.closed_reference,sharing=self.sharing_proofs,
                            exceptions=self.exception_bindings,helpers=helpers,context=self.method_context_for,forward=self.rgctx_call,
                            getter=self.generic_call,dispatch=self.event_dispatch,convert=self.runtime_check,zero=self.frame_zero,
                            modules=self.modules,data=self.module_bytes,types=self.module_types,assembly=self.assembly_of))
                        return PHASE_DONE
                entries = effective_entries(self.reader_entries[i],self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,
                                            self.imports,self.binding_imports,abi=dict(params=[127]*(m['parameterCount']+1),results=[127]))
                rows.append(recover_reader(m,t,md=self.md,raw=self.raw,resolver=self.resolver,blocks=self.blocks,descriptor=self.descriptor,
                    entries=entries,specs=self.reader_specs[i],method_spec=self.method_spec,reference=self.closed_reference,sharing=self.sharing_proofs,
                    context=self.class_context,data=self.module_bytes,modules=self.modules,types=self.module_types,bindings=helpers,reviews=self.runtime_checks,
                    cast_proof=self.event_cast,managed=self.function_methods,assembly=self.assembly_of,accessible=self.method_accessible,compatible=self.receiver_compatible))
                return PHASE_DONE
            except ValueError:
                # Not one of the fixed reader shapes: lift the one reference-shared body with its type parameters open.
                if (owner,i-t['methodStart']) in self.ordinal:raise
                ms.generic_method=self.generic_method_plan(m,t)
                self.open_method_arguments[m['genericContainerIndex']]=ms.generic_method['opened']
        declaration=self.ordinal.get((owner,i-t['methodStart']))if ms.generic_method is None else(ms.generic_method['signature'],ms.generic_method['slot'])
        if declaration is None:
            shared=self.shared_static_assignment(m,t)
            if (shared is None and self.class_context and t['genericContainerIndex']>=0 and m['flags']&0x800
                    and not m['flags']&0x10 and m['name'].startswith(('add_', 'remove_'))):
                shared=self.shared_event(m,t)
            reference_error=None
            if (shared is None and self.class_context and t['genericContainerIndex']>=0
                    and (not m['parameterCount'] and (m['name']=='.ctor' or m['name'].startswith('get_'))
                         or m['flags']&0x10 and not m['flags']&(0x40|0x800) and m['parameterCount']<=8)):
                from .wasm_shared_bodies import recover
                self.index_class_instantiations()
                try:
                    shared=recover(m,t,raw=self.raw,md=self.md,image=self.image,registration=self.registration,resolver=self.resolver,
                        block=self.blocks[owner],descriptor=self.descriptor,compatible=self.receiver_compatible,entries=self.spec_entries[i],
                        slots=self.generic_slots,unavailable=self.unbound_shared_methods,closed_reference=self.closed_reference,
                        modules=self.modules,module_bytes=self.module_bytes,module_types=self.module_types,read_context=self.class_context,
                        method_spec=self.method_spec,runtime_checks=self.runtime_checks,frame_zero=self.frame_zero,
                        method_accessible=self.method_accessible,property_of=self.property_of,object_body=self.object_body,
                        specifications=self.specifications_of,forwarded_reference=self.class_instances.reference_proof,
                        methodinfo_live=self.methodinfo_live)
                except ValueError as error:
                    if i in self.unbound_shared_methods:
                        raise
                    reference_error=error
                if shared is None and m['name']=='.ctor' and i not in self.unbound_shared_methods:
                    from .wasm_shared_constructors import recover as shared_ctor
                    shared=shared_ctor(m,t,resolver=self.resolver,blocks=self.blocks,entries=self.spec_entries[i],slots=self.generic_slots,
                        functions=self.functions,modules=self.modules,data=self.module_bytes,types=self.module_types,imports=self.imports,
                        bindings=self.binding_imports,specifications=self.specifications_of(i),method_spec=self.method_spec,
                        sharing=self.sharing_proofs,variants=self.class_instances.closed_variants,context=self.class_context,
                        initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),class_initializers=self.class_initializers,
                        source_call=self.source_call,accessible=self.method_accessible,assembly=self.assembly_of,
                        lookup=self.lookup_generic_class,allocators=self.allocators)
            shared_instance_options = None
            if (shared is None and self.class_context and t['genericContainerIndex']>=0 and not m['flags']&0x2410
                    and (m['name']=='.ctor' and not m['parameterCount'] or not m['name'].startswith(('.', 'add_', 'remove_'))) and m['genericContainerIndex']<0):
                from .wasm_shared_instances import recover as shared_instance
                self.index_class_instantiations()
                if i not in self.unbound_shared_methods:
                    shared_instance_options=dict(resolver=self.resolver,blocks=self.blocks,registrations=self.spec_entries[i],slots=self.generic_slots,
                        functions=self.functions,modules=self.modules,data=self.module_bytes,types=self.module_types,imports=self.imports,bindings=self.binding_imports,
                        specifications=self.specifications_of(i),method_spec=self.method_spec,sharing=self.sharing_proofs,
                        variants=self.class_instances.closed_variants,reference=self.closed_reference,context=self.class_context,
                        initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),describe=self.closed_descriptor,substitute=self.substitute,
                        ancestors=self.accessor_ancestors,accessible=self.method_accessible,object_body=self.object_body,lookup_class=self.lookup_generic_class,
                        property_of=self.property_of,frame_zero=self.frame_zero,scalar_width=self.registered_scalar_width,
                        context_target=self.context_method_target,decorate=self.decorate,reference_bound=self.reference_bound,
                        instance_field=self.instance_accessor)
                    shared=shared_instance(m,t,**shared_instance_options)
            if shared is None and reference_error:
                raise reference_error
            if (shared is None and self.class_context and t['genericContainerIndex']>=0 and m['flags']&0x40
                    and m['genericContainerIndex']<0 and m['parameterCount']==1 and i not in self.unbound_shared_methods):
                from .wasm_dictionary_loops import recover as dictionary_loop
                self.index_class_instantiations()
                try:
                    shared=dictionary_loop(m,t,resolver=self.resolver,blocks=self.blocks,registrations=self.spec_entries[i],slots=self.generic_slots,
                        functions=self.functions,modules=self.modules,data=self.module_bytes,types=self.module_types,imports=self.imports,bindings=self.binding_imports,
                        specifications=self.specifications_of(i),method_spec=self.method_spec,sharing=self.sharing_proofs,variants=self.class_instances.closed_variants,
                        reference=self.closed_reference,context=self.class_context,initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),
                        initializer_alias=self.initializer_alias,substitute=self.substitute,ancestors=self.accessor_ancestors,scalar_width=self.registered_scalar_width,
                        assembly=self.assembly_of,property_of=self.property_of,primitive_types=self.primitive_types,bind_helpers=self.dictionary_loop_helpers)
                except ValueError as loop_error:
                    # Not that one loop shape. The body can still be the reference-shared body of the class, with its
                    # value instantiations proved against it; when that fails too, the first refusal stands.
                    from .wasm_shared_instances import recover as shared_instance
                    try:
                        shared=shared_instance(m,t,resolver=self.resolver,blocks=self.blocks,registrations=self.spec_entries[i],slots=self.generic_slots,
                            functions=self.functions,modules=self.modules,data=self.module_bytes,types=self.module_types,imports=self.imports,bindings=self.binding_imports,
                            specifications=self.specifications_of(i),method_spec=self.method_spec,sharing=self.sharing_proofs,
                            variants=self.class_instances.closed_variants,reference=self.closed_reference,context=self.class_context,
                            initializer=lambda sh:self.delegates.get(sh,{}).get('initializer'),describe=self.closed_descriptor,substitute=self.substitute,
                            ancestors=self.accessor_ancestors,accessible=self.method_accessible,object_body=self.object_body,lookup_class=self.lookup_generic_class,
                            property_of=self.property_of,frame_zero=self.frame_zero,scalar_width=self.registered_scalar_width,
                            context_target=self.context_method_target,decorate=self.decorate,reference_bound=self.reference_bound,instance_field=self.instance_accessor,
                            value_variants=lambda entries:self.class_value_variants(m,t,entries),by_ref_kind=self.parameter_direction)
                    except (ValueError,IndexError,KeyError):
                        shared=None
                    if shared is None:
                        raise loop_error
            if (shared is None and t['genericContainerIndex'] >= 0 and m['flags'] & 0x40
                    and not m['flags'] & 0x800 and m['genericContainerIndex'] < 0):
                from .wasm_shared_virtuals import recover as virtual_default
                self.index_class_instantiations()
                if i not in self.unbound_shared_methods:
                    shared=virtual_default(m,t,raw=self.raw,md=self.md,resolver=self.resolver,block=self.blocks[owner],
                        registrations=self.spec_entries[i],slots=self.generic_slots,specifications=self.specifications_of(i),
                        method_spec=self.method_spec,reference=self.closed_reference,sharing=self.sharing_proofs,functions=self.functions,
                        variants=self.class_instances.closed_variants,
                        modules=self.modules,data=self.module_bytes,types=self.module_types,imports=self.imports,bindings=self.binding_imports)
            if shared is None and shared_instance_options and m['name'] != '.ctor':
                # Retry the registered bodies through typed IR when the fast shape check did not match.
                try:
                    shared=shared_instance(m,t,**shared_instance_options,typed_body=True)
                except (ValueError, KeyError, IndexError) as error:
                    ms.attempts.append(dict(pattern='shared-instance',reason=str(error)))
            if shared is not None:
                rows.append(shared)
                return PHASE_DONE
            raise ValueError('Source method declaration has no bound function slot: TypeDef '+str(owner)+' ordinal '+str(i-t['methodStart']))
        ms.signature,ms.slot=declaration
        if ms.slot not in self.functions:raise ValueError('Source method function table slot unavailable: '+str(ms.slot))
        ms.body,module,ms.sh=self.functions[ms.slot]
        if not ms.body:raise ValueError('Source body unavailable')
        ms.source=module[ms.body['offset']:ms.body['offset']+ms.body['bytes']];ms.parts=split_arguments(ms.signature.split('(',1)[1].split(')',1)[0]);ms.parameters=[]

    def method_descriptors(self, ms):
        """Imported wrappers, parameter descriptors and the return descriptor."""
        generic_method, m, owner, parameters, parts, sh, signature, source, t = ms.generic_method, ms.m, ms.owner, ms.parameters, ms.parts, ms.sh, ms.signature, ms.source, ms.t
        if m['flags'] & 0x2000 and self.imports[sh]:
            from .wasm_record_structures import instructions
            try:
                wrapper_ops,_=instructions(source,state_constants=True,typed_locals=True,object_abi=True)
            except ValueError:
                wrapper_ops=[]
            ms.external_refs=[dict(self.imports[sh][op[1]],instruction=n) for n,op in enumerate(wrapper_ops)
                           if op[0]==0x10 and op[1] in self.imports[sh]]
            if ms.external_refs:
                # An import may identify this extern for its callers. Binding the same call
                # inside the extern would emit recursion in place of the host implementation.
                raise ValueError('External wrapper requires a source-bound host implementation')
        if len(parts)!=m['parameterCount']:raise ValueError('Parameter count differs')
        for n,part in enumerate(parts):
            index=m['parameterStart']+n
            if index<0 or(index+1)*12>self.psize:raise ValueError('Parameter outside raw metadata')
            ti=struct.unpack_from('<i',self.raw,self.pstart+index*12+8)[0]
            declaration_text=part.split(' = ')[0]
            ptype=declaration_text.rsplit(' ',1)
            unnamed=False
            if len(ptype)==1 or ptype[0] in ('ref','out','in'):
                names,nbytes=struct.unpack_from('<II',self.raw,8+2*8)
                name_index,=struct.unpack_from('<i',self.raw,self.pstart+index*12)
                unnamed=0<=name_index<nbytes and self.raw[names+name_index:names+name_index+1]==b'\0'
                if unnamed:
                    # Match the ordinal name emitted by the declaration pass for a blank ParameterDef.
                    ptype=[declaration_text,'greaArg'+str(n)]
            modifier=next((q for q in ('ref','out','in')if ptype[0].startswith(q+' ')),None)
            desc=self.decorate(self.descriptor(ti,owner,ptype[0][len(modifier)+1:]if modifier else ptype[0],
                                               by_ref=True,readonly_parameter=modifier=='in',entry_parameter=True),owner)
            if desc.get('byRef')!=modifier:raise ValueError('Source by-ref parameter modifier disagrees with raw metadata')
            if len(ptype)!=2:raise ValueError('Unsupported state parameter spelling')
            native_name=ptype[1]
            if re.fullmatch(r'<>1__state',native_name) and is_iterator_name(t['name']):native_name='greaState'
            if not re.fullmatch(r'@?[A-Za-z_]\w*',native_name):raise ValueError('Unsupported state parameter spelling')
            parameters.append(dict(desc,name=native_name,sourceParameterName='' if unnamed else ptype[1]))
        from .source_signatures import return_spelling
        type_parameters_ = [p['name'] for p in generic_method['proof']['typeParameters']] if generic_method else ()
        result_name = return_spelling(signature,m['name'],type_parameters_)
        ms.ret=self.decorate(self.descriptor(m['returnTypeIndex'],owner,result_name),owner);ms.result=ms.ret['identity'];ms.fields=self.layouts[owner]
        if generic_method is None and ('opaqueI64' in ms.ret or any('opaqueI64' in p for p in parameters)):
            def has_initializer(type_index):
                t = self.md['types'][type_index]
                return any(method['name'] == '.cctor' for method in
                           self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])

            fields = self.layout_for(owner,owner,unboxed=True) if self.value_type_definition(owner) else {}
            parameters[:], ms.ret = opaque_method_abi(parameters, ms.ret, ms.body['typeSignature'],
                                                       bool(m['flags'] & 0x10), owner, fields,
                                                       has_class_initializer=has_initializer)

    def lift_method(self, ms, i):
        """Lift the body: generic partial program, bound resource transition, or the recognizers and state
        lowering."""
        attempts, body, bound, fields, generic_method, m, owner, parameters, result, ret, sh, source = ms.attempts, ms.body, self.bound, ms.fields, ms.generic_method, ms.m, ms.owner, ms.parameters, ms.result, ms.ret, ms.sh, ms.source
        if generic_method and generic_method.get('partialProgram'):
            want = dict(params=([] if m['flags']&0x10 else [127])+[wasm_type(q) for q in parameters]+[127],
                        results=[] if result=='void' else [wasm_type(ret)])
            if body['typeSignature']!=want or ret.get('components') or any(p.get('byRef') for p in parameters):
                raise ValueError('Common generic entry requires a proven managed method ABI')
            try:
                prefix,proof,reason=self.generic_iteration(m,generic_method,fields,parameters,ret)
            except ValueError:
                context = self.method_context_for(m,sh,generic_method['interfaceConstraints'])
                reason = 'Generic method specializations diverge beyond the verified entry'
                stop = generic_method['proof']['implementations'][0]['omittedBytes'][0],reason
                prefix = self.object_body(m,sh,generic_method['partialProgram'],fields,parameters,ret,
                                     dict(open_context=context,unrecovered_tail=stop))
                proof = dict(generic_method['proof'],context=list(context.proof))
            if not prefix['source'] or not any(op['kind']=='call' for op in prefix['stateIR']['operations']):
                raise ValueError('Common generic entry has no typed managed call')
            self.target_members(prefix['dependenciesNotClaimedRestored'], prefix['stateIR']['operations'])
            pos = proof['implementations'][0]['firstUnrecoveredInstruction']
            if 'grea-gap' not in prefix['requiredRuntimeSupport']:
                raise ValueError('Generic loop entry did not retain its explicit gap')
            partial = dict(source=prefix['source'],
                           gaps=[dict(gap=0,instruction=pos,root=True,reason=reason)],
                           requiredRuntimeSupport=sorted(set(prefix['requiredRuntimeSupport'])|{'grea-gap'}),
                           dependenciesNotClaimedRestored=prefix['dependenciesNotClaimedRestored'])
            attempts.append(dict(pattern=proof['kind'],reason=reason,blockers=[dict(instruction=pos,reason=reason)],
                                 genericMethod=proof,operations=prefix['stateIR']['operations'],partialBody=partial))
            raise ValueError(reason)
        if i not in bound and self.lift_scalar_conversion(ms):
            return
        if i in bound:
            if sh!=bound[i]['moduleSha256']:raise ValueError('Virtual helper belongs to another source module')
            ms.lifted=resource_transition(source,fields,parameters,result,bound[i])
        else:
            unavailable = getattr(self, 'target_unavailable', None)
            provider_check = unavailable if hasattr(unavailable, 'type_reason') else None
            patterns=[('typed-state',lambda:scalar(source,fields,parameters,result,constructor=m['name']=='.ctor',static=bool(m['flags']&0x10),result_storage=ret['storage'])),
                      ('typed-state-ir',lambda:lower_state_ir(source,fields,parameters,ret,static=bool(m['flags']&0x10),calls=self.bound_calls(owner,sh),initializer=self.delegates.get(sh,{}).get('initializer'),resolve_usage=self.resolver.usage,target_unavailable=provider_check,owner_index=owner))]
            object_ir=lambda inner_extra=None:self.object_body(m,sh,source,fields,parameters,ret,inner_extra)
            if generic_method:
                self.generic_context=self.method_context_for(m,sh,generic_method['interfaceConstraints'],generic_method['proof'])
                object_ir=lambda inner_extra=None:self.object_body(m,sh,source,fields,parameters,ret,dict(inner_extra or {},open_context=self.generic_context))
            if not m['flags']&0x10 and not parameters and ret['type']=='System.Collections.IEnumerator':
                patterns.append(('iterator-factory',lambda:self.iterator_factory(owner,m,sh,source)))
            patterns.append(('typed-object-ir',object_ir))
            if result=='void' and len(source)<=512 and not any(p.get('byRef')for p in parameters):patterns.append(('source-no-extra-effects',lambda:self.source_no_extra_effects(owner,m,body,sh,source)))
            if m['name']=='.ctor':patterns.insert(0,('source-base-constructor',lambda:self.base_constructor(owner,sh,source,fields,len(parameters))))
            if not m['flags']&0x10:patterns.append(('packed-struct-accessor',lambda:struct_accessor(source,fields,parameters,result)))
            if generic_method or any(p.get('byRef')or p.get('scalarAbiField')for p in parameters)or ret.get('scalarAbiField'):patterns=[('typed-object-ir',object_ir)]
            if any(p['storage']=='managed-i64' for p in parameters) or ret['storage']=='managed-i64':
                patterns=[('typed-object-ir',object_ir)]
            if (not generic_method and result=='void' and len(source)<=512 and not m['name'].startswith('.')
                    and any(p.get('byRef') for p in parameters) and all(p.get('byRef')!='out' for p in parameters)):
                # An empty body can ignore a ref/in argument. A C# out parameter
                # must still be assigned on every normal exit.
                patterns.append(('source-no-extra-effects',lambda:self.source_no_extra_effects(owner,m,body,sh,source)))
            if m['flags'] & 0x800 and m['name'].startswith(('add_', 'remove_')) and not m['flags'] & 0x10:
                patterns.append(('instance-event-update', lambda: self.instance_event_update(m, sh, source, fields, parameters)))
            ms.lifted=None
            frame_hints, write_hints = [], {}
            for pattern,recognizer in patterns:
                try:ms.lifted=recognizer();break
                except (ValueError,IndexError)as error:
                    attempts.append(dict(pattern=pattern,reason=str(error)))
                    if pattern=='typed-object-ir':
                        # Every root-cause blocker (not only the first), for gap ranking.
                        try:found=object_ir(dict(diagnostic=True,frame_hints=frame_hints,frame_write_hints=write_hints,function_signature=lambda fn,sh=sh:(self.modules[sh].get(fn)or{}).get('typeSignature')))
                        except (ValueError,IndexError,KeyError):found=None
                        if frame_hints:
                            # A proved cell can expose the next argument of the same call.
                            # Keep each new layout seed and stop immediately at a fixed point.
                            write_plan = {}
                            refined = {}
                            for _ in range(16):
                                additional = []
                                try:
                                    ms.lifted = object_ir(dict(frame_plan=frame_hints,frame_hints=additional,
                                                            frame_write_hints=write_hints,frame_write_plan=write_plan,
                                                            **refined))
                                    break
                                except (ValueError, IndexError, KeyError) as recheck:
                                    attempts[-1]['frameRecheckFailure'] = str(recheck)
                                new = [hint for hint in additional if hint not in frame_hints]
                                if not new:
                                    failure = attempts[-1]['frameRecheckFailure']
                                    more = {}
                                    # An inlined callee's own metadata guard can reach the reviewed
                                    # initializer through another encoding; prove it is the same one.
                                    if ('initializer_alias' not in refined and sh in self.delegates
                                            and 'field receiver lacks proved layout: i32 constant' in failure):
                                        more = dict(initializer_alias=lambda actual,sh=sh:self.initializer_alias(sh,**actual))
                                    # One hidden return buffer holds GetEnumerator's result and a later value.
                                    elif 'shared_result_buffer' not in refined and failure == 'Object IR conflicting frame value layouts':
                                        more = dict(shared_result_buffer=True)
                                    if more:
                                        refined.update(more)
                                        # Layout seeds and producer sites belong to the rewritten code:
                                        # collect them again on that code.
                                        write_hints.clear()
                                        write_plan = {}
                                        seeds = []
                                        try:object_ir(dict(diagnostic=True,frame_hints=seeds,frame_write_hints=write_hints,**refined,
                                                           function_signature=lambda fn,sh=sh:(self.modules[sh].get(fn)or{}).get('typeSignature')))
                                        except (ValueError,IndexError,KeyError):pass
                                        frame_hints[:] = seeds
                                        continue
                                    if write_plan != write_hints and attempts[-1]['frameRecheckFailure'] in (
                                            'Object IR managed frame copy before definite write',
                                            'Object IR scalar value read before frame write',
                                            'Object IR value receiver is not a written typed local',
                                            'Object IR frame read precedes definite write',
                                            'Object IR aggregate frame member read precedes definite write',
                                            'Object IR ref frame local read before definite write',
                                            'Object IR whole value argument precedes its definite write'):
                                        write_plan = dict(write_hints)
                                        continue
                                    break
                                frame_hints.extend(new)
                            if ms.lifted:
                                break
                            # Discard speculative facts before rendering an independent partial body.
                            try:found=object_ir(dict(diagnostic=True,function_signature=lambda fn,sh=sh:(self.modules[sh].get(fn)or{}).get('typeSignature')))
                            except (ValueError,IndexError,KeyError):found=None
                        if found and found.get('kind')=='diagnostic':
                            if not found['blockers']:
                                # Diagnostic reaching definitions can resolve a type that the
                                # first structured pass rejected before reaching its loop.
                                # Re-run complete lowering; never promote a diagnostic body.
                                try:ms.lifted=object_ir(dict(force_definition_webs=True,definition_web_types=found.get('definitionWebTypes')));break
                                except (ValueError,IndexError,KeyError)as recheck:attempts[-1]['completeRecheckFailure']=str(recheck)
                            seen=set();attempts[-1]['blockers']=[b for b in found['blockers']if not(b['reason']in seen or seen.add(b['reason']))][:32]
                            blockers = attempts[-1]['blockers']
                            first_offset_gap = (blockers and str(error).startswith('Unproved source field offset: ')
                                                and blockers[0]['reason'] == str(error)
                                                and blockers[0].get('instruction') is not None)
                            if (1 <= len(blockers) <= 3 or first_offset_gap) and not any(p.get('byRef') for p in parameters):
                                # A diagnosed field offset can also have independent failures on later
                                # paths. Render the verified code and keep each missing operation explicit.
                                # Repeated occurrences keep separate gaps in the body, but
                                # do not turn one diagnosed cause into several causes.
                                try:partial_body=object_ir(dict(diagnostic=True,partial=True,function_signature=lambda fn,sh=sh:(self.modules[sh].get(fn)or{}).get('typeSignature')))
                                except (ValueError,IndexError,KeyError):partial_body=None
                                abi=wasm_type
                                want=dict(params=([]if m['flags']&0x10 else[0x7f])+[abi(q)for q in parameters]+[0x7f],results=[]if ret['identity']=='void'else[abi(ret)])
                                if ret.get('components'):want=dict(params=[0x7f]+want['params'],results=[])
                                try:self.target_members((partial_body or{}).get('dependenciesNotClaimedRestored',()),
                                                        (partial_body or{}).get('stateIR',{}).get('operations',()))
                                except ValueError:partial_body=None
                                if partial_body and partial_body.get('kind')=='partial-object-ir' and body['typeSignature']==want and not (generic_method or {}).get('boxedArgument'):
                                    # Kept with the blocked method: a partial body is never a recovery.
                                    attempts[-1]['partialBody']=dict(source=partial_body['source'],gaps=partial_body['gaps'],requiredRuntimeSupport=partial_body['requiredRuntimeSupport'],dependenciesNotClaimedRestored=partial_body['dependenciesNotClaimedRestored'],**({'requiredReceiverBodies':partial_body['requiredReceiverBodies']} if partial_body.get('requiredReceiverBodies') else {}))
            reasons=[b.get('reason','') for a in attempts for b in [a,*a.get('blockers',())]] if ms.lifted is None else []
            if ms.lifted is None:
                reasons.extend(a['frameRecheckFailure'] for a in attempts if 'frameRecheckFailure' in a)
            if (m['name'] == '.ctor' and ms.lifted is None
                    and 'State IR numeric operand is not integer: reference typed definition' in reasons):
                from .wasm_inlined_base_constructor import lift
                try:
                    ms.lifted = lift(self, m, sh, source, fields, parameters, ret)
                except (ValueError, IndexError, KeyError) as error:
                    attempts.append(dict(pattern='inlined-closed-base-constructor', reason=str(error)))
            needs_frame_zero = 'Object IR zero fill needs a proven frame layout' in reasons
            if needs_frame_zero:
                def zero_fill_signature(fn):
                    imported = self.imports[sh].get(fn)
                    defined = self.modules[sh].get(fn)
                    return imported['signature'] if imported else (defined or {}).get('typeSignature')

                zero_options = dict(frame_zero_payload_size=self.payload_size, function_signature=zero_fill_signature)
                for trim in (True, False):
                    options = dict(zero_options, trim_live_clears=trim)
                    pattern = 'private-frame-zero-fill' if trim else 'private-frame-whole-zero-fill'
                    try:
                        ms.lifted = object_ir(options)
                    except (ValueError, IndexError, KeyError) as zero_error:
                        attempts.append(dict(pattern=pattern, reason=str(zero_error)))
                        # A trimmed clear can bisect a managed slot. Replay the
                        # whole live helper with hints from that same program.
                        seeds, producers = [], {}
                        try:
                            object_ir(dict(options, diagnostic=True, frame_hints=seeds, frame_write_hints=producers))
                        except (ValueError, IndexError, KeyError):
                            pass
                        try:
                            ms.lifted = object_ir(dict(options, frame_plan=seeds, frame_write_plan=producers))
                        except (ValueError, IndexError, KeyError) as layout_error:
                            attempts[-1]['frameRecheckFailure'] = str(layout_error)
                            self.recheck_partial_zero_fill(attempts, object_ir, options, seeds, producers)
                    if ms.lifted is not None:
                        break
            needs_zero_split = any(r in (
                    'State IR reference ordering is invalid', 'Object IR control-flow local type differs')
                    for r in reasons)
            needs_written_frame = any(r in (
                'Object IR frame read precedes definite write',
                'Object IR value receiver is not a written typed local',
            ) for r in reasons)
            if (ms.lifted is None and not parameters and not (m['flags'] & 0x10)
                    and not self.value_type_definition(owner)
                    and 'State IR reads an unbound local or MethodInfo' in reasons):
                from .wasm_value_field_return import lift

                try:
                    ms.lifted = lift(source, body['typeSignature'], fields, ret, owner,
                                     lambda ti: self.compact_value_size(ti, allow_wide=True, no_padding=True))
                except (ValueError, IndexError, KeyError):
                    pass
            if ms.lifted is None and (needs_zero_split or needs_written_frame):
                def source_signature(fn):
                    imported = self.imports[sh].get(fn)
                    defined = self.modules[sh].get(fn)
                    return imported['signature'] if imported else (defined or {}).get('typeSignature')
                read_signature = self.exception_bindings.get(sh,{}).get('signature') or source_signature
                try:
                    ms.lifted = object_ir(dict(split_zero_locals=needs_zero_split,verify_frame_reads=True,
                                            function_signature=read_signature))
                except (ValueError,IndexError,KeyError) as split_error:
                    attempts.append(dict(pattern='frame-definite-assignment',reason=str(split_error)))
                if ms.lifted is None and 'State IR reference ordering is invalid' in reasons:
                    try:
                        ms.lifted = object_ir(dict(split_zero_locals=True,split_zero_assignments=True,
                                                function_signature=read_signature))
                    except (ValueError,IndexError,KeyError) as split_error:
                        attempts.append(dict(pattern='split-reference-and-integer-zero-definitions',reason=str(split_error)))
                if ms.lifted is None and needs_written_frame and frame_hints:
                    try:
                        ms.lifted = object_ir(dict(frame_plan=frame_hints,verify_frame_reads=True,
                                                    function_signature=read_signature))
                    except (ValueError,IndexError,KeyError):
                        pass
            if ms.lifted is None and any('whole value lacks an exact private frame slot' in reason for reason in reasons):
                try:
                    ms.lifted = object_ir(dict(value_properties=True))
                except (ValueError,IndexError,KeyError):
                    pass
            needs_overload=any('method group overloaded' in reason for reason in reasons)
            needs_field=any('field offset' in reason or 'field receiver lacks proved layout' in reason
                            or 'numeric operand is not integer: reference' in reason for reason in reasons)
            if ms.lifted is None:
                options={}
                if 'State IR lookup table lies outside the initial static data' in reasons:
                    options['static_words']=self.sparse_table_words
                    options['lookup_call']=lambda address,count:self.lookup_call(owner,i,address,count)
                if 'State IR numeric operand is not integer: type-info' in reasons:
                    options['core_enum_parent']=lambda ti:self.assembly_of(ti) in ('mscorlib.dll','System.Private.CoreLib.dll')
                if options:
                    # Keep these source proofs when a second root also needs a field or call recheck.
                    first_ir=object_ir
                    def object_ir(inner_extra=None):
                        return first_ir(options | (inner_extra or {}))
                    try:ms.lifted=object_ir()
                    except (ValueError,IndexError,KeyError):pass
            if ms.lifted is None and (needs_overload or needs_field):
                extra={}
                if needs_field:
                    extra['projected_context'] = lambda address, offset, abi: self.projected_context(owner, sh, address, offset, abi)
                if needs_overload:
                    extra['delegate_overload']=lambda mi,rt,dt,args:self.closed_delegate_group(owner,mi,rt,dt,args)
                # Prefer complete source methods and same-assembly access. Add a
                # public value getter only when the original member cannot lower.
                for cross,packed in (((False,False),(True,False),(True,True)) if needs_field else ((False,False),)):
                    if needs_field:
                        extra['instance_field']=lambda ti,at:self.instance_accessor(owner,ti,at,cross)
                        if cross:
                            extra['instance_field_path']=lambda ti,at,row:self.instance_accessor(owner,ti,at,True,next_load=row)
                            extra['instance_field_methods']=lambda ti,at:self.instance_accessor(owner,ti,at,True,read_methods=True)
                    if packed:
                        extra['packed_property_write']=lambda ti,at:self.packed_field_accessor(owner,ti,at,0x36,2,True)
                    # A typed frame copy can expose the receiver of a nonpublic
                    # field. Recheck both proofs through the complete lowering.
                    for plan in (({}, dict(frame_plan=frame_hints)) if frame_hints else ({},)):
                        try:
                            field_body=object_ir(dict(extra, **plan))
                        except (ValueError,IndexError,KeyError) as field_error:
                            if not needs_zero_split and str(field_error) != 'Object IR control-flow local type differs':
                                continue
                            try:
                                field_body=object_ir(dict(extra, **plan, split_zero_locals=True))
                            except (ValueError,IndexError,KeyError):
                                continue
                        if field_body.get('requiredFieldAccessors') or any(op['kind']=='inlined-generic-field-forwarder' or op.get('overloadBinding') or
                                packed and op['kind']=='packed-value-property-store' for op in field_body['stateIR']['operations']):
                            ms.lifted=field_body
                            break
                    if ms.lifted is not None:
                        break
                if ms.lifted is None and needs_field and (frame_hints or any(
                        'frame' in reason or 'scratch address' in reason for reason in reasons)):
                    field_body = recheck_narrow_frame_layout(object_ir, extra)
                    if field_body and field_body.get('requiredFieldAccessors'):
                        ms.lifted = field_body
            if ms.lifted is None and sh in self.delegates and any('field receiver lacks proved layout: i32 constant' in r
                    or 'metadata guard has unproved effects' in r for r in reasons):
                try:
                    ms.lifted=object_ir(dict(initializer_alias=lambda actual:self.initializer_alias(sh,**actual)))
                except (ValueError,IndexError,KeyError):
                    pass
            if ms.lifted is None and (needs_field or any('unmapped callee function' in r for r in reasons)):
                extra=dict(member_transfer=lambda *values:self.whole_member_transfer(sh,*values,owner=owner),
                           packed_property_write=lambda ti,at:self.packed_field_accessor(owner,ti,at,0x36,2,True))
                if needs_field:
                    extra['instance_field']=lambda ti,at:self.instance_accessor(owner,ti,at,True)
                for plan in (({},dict(frame_plan=frame_hints)) if frame_hints else ({},)):
                    try:
                        candidate=object_ir(dict(extra,**plan))
                    except (ValueError,IndexError,KeyError):
                        continue
                    if any(op['kind']=='whole-member-copy' for op in candidate['stateIR']['operations']):
                        ms.lifted=candidate
                        break
                if ms.lifted is None and frame_hints and write_hints:
                    signature = lambda fn: (self.modules[sh].get(fn) or {}).get('typeSignature')
                    candidate = recheck_member_copies(object_ir, extra, signature)
                    if candidate and any(op['kind']=='whole-member-copy' for op in candidate['stateIR']['operations']):
                        ms.lifted = candidate
            if ms.lifted is None and any('whole value lacks an exact private frame slot' in r for r in reasons):
                lifetime_options = dict(frame_lifetimes=True,
                                        packed_property_write=lambda ti,at:self.packed_field_accessor(owner,ti,at,0x36,2,True))
                if sh not in self.exception_bindings:
                    def local_signature(fn):
                        imported = self.imports[sh].get(fn)
                        defined = self.modules[sh].get(fn)
                        return imported['signature'] if imported else (defined or {}).get('typeSignature')
                    lifetime_options['function_signature'] = local_signature
                try:
                    ms.lifted = object_ir(lifetime_options)
                except (ValueError,IndexError,KeyError) as lifetime_error:
                    attempts.append(dict(pattern='frame-result-lifetimes',reason=str(lifetime_error)))
            if ms.lifted is None and any(r in reasons for r in (
                    'Object IR frame access lacks typed bounds', 'Object IR scratch address outside frame')):
                try:
                    ms.lifted = recheck_private_narrow_frame(object_ir, frame_hints)
                except (ValueError, IndexError, KeyError):
                    pass
            frame_view_reasons = (
                'Object IR frame access lacks typed bounds',
                'Object IR by-ref frame local lacks typed bounds',
                'Object IR aggregate reference lacks a complete private frame value',
                'Object IR whole value lacks an exact private frame slot',
            )
            if ms.lifted is None and any(reason in reasons for reason in frame_view_reasons):
                options = dict(private_frame_views=True)
                if needs_frame_zero:
                    options.update(zero_options)
                for plan in ({}, dict(frame_plan=frame_hints)) if frame_hints else (dict(frame_plan=[]),):
                    try:
                        ms.lifted = object_ir(dict(options, **plan))
                    except (ValueError, IndexError, KeyError):
                        continue
                    break
                if ms.lifted is None and frame_hints:
                    ms.lifted = recheck_private_frame_layout(object_ir, frame_hints, options)
            needs_merge = 'Object IR symbolic local crosses an unproved merge' in reasons
            if ms.lifted is None and (needs_field or needs_merge):
                # Keep the original lowering order. On unresolved bodies,
                # a packed setter can expose the aggregate calls that follow it.
                proposed = {}
                if needs_field:
                    proposed['packed_property_write'] = lambda ti,at:self.packed_field_accessor(owner,ti,at,0x36,2,True)
                    try:
                        ms.lifted = object_ir(proposed)
                    except (ValueError,IndexError,KeyError):
                        pass
                if ms.lifted is None and needs_merge:
                    try:
                        ms.lifted = object_ir(dict(proposed,rematerialize_addresses=True))
                    except (ValueError,IndexError,KeyError):
                        pass
                if ms.lifted is None and needs_field:
                    try:
                        diagnostic_ir = object_ir(dict(proposed, diagnostic=True))
                    except (ValueError,IndexError,KeyError):
                        pass
                    else:
                        evidence = [op for op in diagnostic_ir.get('operations', ())
                                    if op['kind']=='packed-value-property-store']
                        if evidence and diagnostic_ir['blockers']:
                            attempts.append(dict(pattern='packed-value-property-store',
                                                 blockers=diagnostic_ir['blockers'], operations=evidence,
                                                 reason=diagnostic_ir['blockers'][0]['reason']))
            if ms.lifted is None and needs_written_frame:
                from .wasm_frame_receivers import receiver_layout

                field_reason = getattr(unavailable, 'field_reason', None)

                def registered(ti):
                    info = self.md['types'][ti]
                    if info['genericContainerIndex'] >= 0 or info['flags'] & 0x18 != 0x08:
                        return 0, {}
                    members = self.layout_for(ti,owner,unboxed=True)
                    if field_reason:
                        members = {at: field for at, field in members.items()
                                   if not field_reason(ti, field['sourceName'])}
                    return self.payload_size(ti), members

                try:
                    ms.lifted = recheck_frame_receivers(object_ir, lambda ti:receiver_layout(ti, registered))
                except (ValueError,IndexError,KeyError):
                    pass
                if ms.lifted is None and needs_frame_zero:
                    # A clear and a bound receiver can prove different regions of
                    # the same allocation. Collect producer sites after rewriting
                    # the clears so that they refer to the program being lowered.
                    try:
                        ms.lifted = recheck_frame_receivers(object_ir, lambda ti:receiver_layout(ti, registered),
                                                            **zero_options)
                    except (ValueError,IndexError,KeyError):
                        pass
            if ms.lifted is None and (needs_field or any(
                    reason.startswith('State field access width or alignment differs: struct op') for reason in reasons)):
                try:
                    ms.lifted = recheck_inline_member_copies(object_ir)
                except (ValueError, IndexError, KeyError):
                    pass
            if ms.lifted is None:
                if sh not in self.delegates or parameters or result!='owner':raise ValueError(attempts[0]['reason'])
                matches=[]
                for (module_sha,ci),db in self.delegate_variants.items():
                    if module_sha!=sh:continue
                    for registrations in (1,2):
                        try:shape=delegate_binding(source,fields,db,registrations=registrations)
                        except (ValueError,IndexError):continue
                        dtype=self.resolver.usage(shape['typeAddress']);ctor=self.md['methods'][ci]
                        if dtype['kind']!='type-info' or dtype['type'].get('typeDefinitionIndex')!=ctor['declaringType']:continue
                        dt=self.md['types'][ctor['declaringType']];invokes=[x for x in self.md['methods'][dt['methodStart']:dt['methodStart']+dt['methodCount']]if x['name']=='Invoke']
                        if len(invokes)!=1 or invokes[0]['parameterCount']:continue
                        check_delegate = getattr(self.target_unavailable, 'delegate', None)
                        reason = check_delegate(dt['index']) if check_delegate else None
                        if reason:
                            attempts.append(dict(pattern='fluent-delegate', reason=reason))
                            continue
                        sources=[shape['stateSource']];targets=[]
                        for entry in shape['bindings']:
                            if fields[entry['fieldOffset']].get('typeDefinitionIndex')!=ctor['declaringType']:raise ValueError('Delegate registration field type differs')
                            target=self.resolver.usage(entry['methodAddress'])
                            if target['kind']!='method-definition':raise ValueError('Closed nongeneric method definition required')
                            tm=self.md['methods'][target['metadataMethodIndex']]
                            if tm['declaringType']!=owner or tm['flags']&0x10 or tm['parameterCount']or tm['returnTypeIndex']!=invokes[0]['returnTypeIndex']:raise ValueError('Delegate target owner/signature differs')
                            target_name=tm['name']
                            if not re.fullmatch(r'[A-Za-z_]\w*',target_name):
                                self.registration=self.registration_for(tm,owner)
                                if self.registration['metadataMethodIndex']!=i or fields[entry['fieldOffset']]['target']!=self.registration['field']:raise ValueError('Generated registration identity differs')
                                target_name='GreaSourceMethod'+str(tm['index'])
                            sources.append(entry['delegateTarget']+' = this.@'+target_name+';');targets.append(dict(type=dtype,method=target,runtimeBinding=db))
                        sources.append('return this;')
                        matches.append(dict(kind='fluent-delegate'if registrations==1 else'fluent-delegate-pair',source='\n'.join(sources),fields=shape['fields'],delegateBinding=targets[0],delegateBindings=targets,dependenciesNotClaimedRestored=[x['method']['metadataMethodIndex']for x in targets]))
                if len(matches)!=1:raise ValueError('Unique complete delegate registration required')
                ms.lifted=matches[0]

    def recheck_partial_zero_fill(self, attempts, object_ir, options, seeds, producers):
        """Retain a partial body only if the new proof actually removes an emitted gap."""
        clear_reason = 'Object IR zero fill needs a proven frame layout'
        entry = next((a for a in attempts if a['pattern']=='typed-object-ir' and a.get('partialBody')), None)
        if entry is None:
            return
        gaps = entry['partialBody']['gaps']
        roots = {gap['reason'] for gap in gaps if gap.get('root')}
        if clear_reason not in roots:
            return
        for plan in ({}, dict(frame_plan=seeds, frame_write_plan=producers)):
            try:
                result = object_ir(dict(options, diagnostic=True, partial=True, **plan))
                remaining = result.get('gaps', ())
                if (result['kind'] != 'partial-object-ir' or not 0 < len(remaining) < len(gaps)
                        or any(gap.get('instruction') is None for gap in remaining)
                        or not {gap['reason'] for gap in remaining if gap.get('root')} <= roots
                        or sum(gap['reason'] == clear_reason for gap in remaining) >=
                           sum(gap['reason'] == clear_reason for gap in gaps)):
                    continue
                operations = result['stateIR']['operations']
                clears = [op for op in operations if op['kind'] in ('private-frame-zero-fill', 'source-frame-zero-fill')
                          or op['kind'] == 'managed-frame-clear' and op.get('sourceHelper')]
                if not clears:
                    continue
                self.target_members(result['dependenciesNotClaimedRestored'], operations)
            except (ValueError, IndexError, KeyError):
                continue
            entry['partialBody'] = {key: result[key] for key in ('source','gaps','requiredRuntimeSupport',
                                    'dependenciesNotClaimedRestored','requiredReceiverBodies') if key in result}
            attempts[-1]['partialZeroFillOperations'] = clears
            return

    def record_method(self, ms, i):
        """ABI and generic boxing checks, empty and folded base constructors, and the fragment row."""
        body, fields, generic_method, m, owner, parameters, result, ret, rows, sh, signature, slot, source = ms.body, ms.fields, ms.generic_method, ms.m, ms.owner, ms.parameters, ms.result, ms.ret, self.rows, ms.sh, ms.signature, ms.slot, ms.source
        param_abi=wasm_type
        if ms.lifted['kind'] == 'typed-object-ir' and 'opaqueI64' in ret and any(
                op['kind'] == 'managed-scalar-spill' and op.get('typeDefinitionIndex') == ret['typeDefinitionIndex']
                for op in ms.lifted['stateIR']['operations']):
            ret = opaque_result_abi(ret, body['typeSignature']['results'])
        wanted=dict(params=([]if m['flags']&0x10 else[0x7f])+[param_abi(p)for p in parameters]+[0x7f],results=[]if result=='void'else[param_abi(ret)])
        if ms.lifted['kind']=='struct-getter':wanted=dict(params=[0x7f]*3,results=[])
        if ms.lifted['kind']=='typed-object-ir' and ret.get('components'):wanted=dict(params=[0x7f]+wanted['params'],results=[])
        if body['typeSignature']!=wanted:raise ValueError('State method WASM ABI differs')
        if generic_method and generic_method.get('boxedArgument'):
            operations=ms.lifted.get('stateIR',{}).get('operations',[])
            conversions={(v['instruction'],v['toType']) for v in operations
                         if v['kind']=='implicit-reference-conversion' and v['fromType']==generic_method['boxedArgument']}
            if len(conversions)!=1 or next(iter(conversions)) not in {(v['instruction'],'object') for v in operations if v['kind']=='call'}:
                raise ValueError('Generic parameter use does not lower to a single managed object conversion')
        if ms.lifted['kind']=='empty-constructor' and not parameters:
            # The scalar recognizer proves the local body. The managed constructor
            # also executes its immediate base, even when both native bodies are empty.
            try:
                with_base=self.source_no_extra_effects(owner,m,body,sh,source)
                self.target_members(with_base['dependenciesNotClaimedRestored'])
            except (ValueError,IndexError,KeyError):
                pass
            else:
                ms.lifted=with_base
        base=self.folded_base_constructor(owner,m,body,sh,parameters,ms.lifted)
        if base:
            ms.lifted.update(baseConstructor=base,constructorBody='')
            ms.lifted['dependenciesNotClaimedRestored']=sorted(set(ms.lifted.get('dependenciesNotClaimedRestored',[]))|{base['metadataMethodIndex']})
        if '<' in m['name']:
            try:
                if m['parameterCount'] or m['flags']&0x10:raise ValueError('Generated callback must have original closed receiver and no arguments')
                ms.lifted['registrationBinding']=self.registration_for(m,owner)
                ms.lifted['native']=dict(owner=self.md['qualifiedNames'][owner],name='GreaSourceMethod'+str(i),isStatic=False)
            except ValueError as error:
                # Body recognition and a callable native registration are
                # separate gates. Preserve prior no-op/body evidence.
                ms.lifted['nativeBindingGap']=str(error)
        self.target_members(ms.lifted.get('dependenciesNotClaimedRestored',[]),
                            ms.lifted.get('stateIR',{}).get('operations',()))
        rows.append(dict(type=self.md['qualifiedNames'][owner],typeIndex=owner,metadataMethodIndex=i,token=m['token'],signature=signature,qualifiedSignature=signature.split('(',1)[0]+'('+', '.join((p.get('byRef','')+' 'if p.get('byRef')else'')+p['type']+' '+p['name']for p in parameters)+') { }',slot=slot,segmentSha256=sh,functionIndex=body['functionIndex'],sha256=body['sha256'],**ms.lifted,parameterBindings=[dict(sourceName=p.get('sourceParameterName',p['name']),nativeName=p['name'])for p in parameters],fieldBindings=[fields[o]for o in ms.lifted['fields']],fragment=f'fragments/{i}.cs.txt'))
        if generic_method:rows[-1].update(qualifiedSignature=signature,genericMethod=dict(generic_method['proof'],context=list(self.generic_context.proof)))

    def write_outputs(self):
        """Write fragments, integrations, the validation plan and the fragment report."""
        args, blocked, event_selection, manifest, owners, rows, spec = self.args, self.blocked, self.event_selection, self.manifest, self.owners, self.rows, self.spec
        out=new_output(args.output,[manifest]);(out/'fragments').mkdir()
        if self.image.initialization_evidence is not None:write_json(out/'static-memory-initialization.json',dict(**self.image.initialization_evidence,zeroInitializedBytesRead=sorted(self.image.zero_reads)))
        for row in rows:(out/row['fragment']).write_text('// Exact source member body; preserve the original owner/API and bind declared fields.\n'+row['source']+'\n', newline="\n")
        integrations=spec.get('integrationSources',[]);integrated=[]
        if not isinstance(integrations,list)or len(integrations)>64:raise ValueError('Bounded owner integration sources required')
        from .wasm_receiver_bodies import collect, insert
        integrated_ids={i for v in integrations if isinstance(v,dict) and isinstance(v.get('methods'),list) for i in v['methods'] if type(i)is int}
        receiver_bodies=collect(r for r in rows if r['metadataMethodIndex'] in integrated_ids)
        for source in integrations:
            if set(source)!={'typeIndex','path','sha256','methods'}or source['typeIndex']not in owners:raise ValueError('Selected original owner integration required')
            selected=source['methods']
            if not isinstance(selected,list)or not selected or any(type(i)is not int for i in selected)or len(set(selected))!=len(selected):raise ValueError('Distinct integration method IDs required')
            matched={r['metadataMethodIndex']:r for r in rows if r['typeIndex']==source['typeIndex']}
            if not set(selected)<=set(matched):raise ValueError('Integration contains blocked or foreign methods')
            path=safe(manifest.parent/source['path'])
            if path.stat().st_size>2*1024**2:raise ValueError('Owner integration source exceeds budget')
            text=pinned(path,source['sha256']).decode('utf-8-sig')
            from grea.recovery.code.wasm.state_integration import integrate
            text=integrate(text,self.md['qualifiedNames'][source['typeIndex']],[matched[i]for i in selected])
            if source['typeIndex'] in receiver_bodies:
                text=insert(text,self.md['qualifiedNames'][source['typeIndex']],receiver_bodies[source['typeIndex']])
            target=out/'integrated'/str(source['typeIndex'])/(path.name)
            if target.exists():raise ValueError('Duplicate owner integration target')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text, newline="\n")
            integrated.append(dict(typeIndex=source['typeIndex'],source=source,candidate=str(target.relative_to(out)),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),methods=selected))
        helper=Path(__file__).resolve().parents[3]/'recovery/targets/unity_source/GreaStateValidation.cs'
        (out/helper.name).write_bytes(helper.read_bytes())
        validation=[]
        for row in rows:
            if row['kind'] in ('field-getter','field-stores','struct-getter','struct-setter') and len(row['fieldBindings']) == 1:
                name=re.search(r'\b(get|set)_(\w+)\(',row['signature'])
                if name: validation.append(dict(type=row['type'],metadataMethodIndex=row['metadataMethodIndex'],property=name[2],accessor=name[1],field=row['fieldBindings'][0]['target'],fieldType=row['fieldBindings'][0]['type']))
        write_json(out/'state-validation-plan.json',dict(schemaVersion=1,accessors=validation,helperSha256=hashlib.sha256(helper.read_bytes()).hexdigest(),native='not_run',requires='Caller supplies typed independent values and lifecycle scenarios, original owner API integration, native compilation and Play Mode verification.'))
        gaps=defaultdict(lambda:dict(owners=set()))
        for (gap_owner,gap_module,gap_key,gap_abi,gap_choice),tag in self.call_rejections.items():
            if gap_choice is not None:continue
            g=gaps[(gap_module,gap_key[0],gap_key[1],tag)];g['owners'].add(gap_owner)
        call_gaps=[dict(segmentSha256=k[0],kind=k[1],index=k[2],reason=k[3],owners=len(v['owners']))for k,v in sorted(gaps.items(),key=lambda x:(-len(x[1]['owners']),x[0]))]
        report=dict(schemaVersion=1,profile='instance-state-v1',source={k:spec[k]for k in ('metadata','dump','segments')},methods=rows,blockedMethods=blocked,fieldGaps=self.field_gaps,callBindingGaps=call_gaps,native='not_run',originalTypesEmitted=False,projectChanged=False,limitations=['Member bodies only; no substitute owner types, inheritance or incomplete class claimed. Native behavior and original owner integration remain required.', 'Source field offsets/types and method parameter/return identities checked. Generic reference copies require the same raw generic-class identity; argument layout is not expanded or inferred.', 'Resource lifecycle pattern uses caller-reviewed pinned virtual ABI and original virtual-slot metadata. Original exception/reentrancy/dispose-before-clear semantics retained.'])
        report['integratedCandidates']=integrated
        partial=bool(blocked)
        if event_selection is not None:
            body_status={i:'blocked' for i in self.ids}
            body_status.update({r['metadataMethodIndex']:('contains-gaps' if 'grea-gap' in r.get('requiredRuntimeSupport',[]) else 'emitted') for r in rows})
            for call in event_selection['calls']:
                if call['status']=='selected':
                    call['bodyStatus']=body_status[call['metadataMethodIndex']]
            event_selection['methodCounts']=dict(Counter(body_status.values()))
            report['eventSelection']=event_selection
            partial|=bool(event_selection['slotCounts'].get('unresolved') or event_selection['coverageStatus']=='partial' or 'contains-gaps' in body_status.values())
        required=sorted({key for row in rows for key in row.get('requiredRuntimeSupport',[])})
        report['runtimeSupport']=[]
        for key in required:
            if key not in ('wasm-float32','grea-gap'):raise ValueError('Unknown state IR runtime support')
            source=helper.with_name('GreaWasmFloat32.cs'if key=='wasm-float32'else'GreaGap.cs');dest=out/'runtime-support'/source.name;dest.parent.mkdir(exist_ok=True);dest.write_bytes(source.read_bytes())
            report['runtimeSupport'].append(dict(builtin=key,path=str(dest.relative_to(out)),sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),requiredInConsumingAssembly=True))
        write_json(out/'method-fragments.json',report)
        return dict(status='partial'if partial else'prepared',methods=len(rows),blockedMethods=len(blocked),sourceTypes=len(owners),integratedOwners=len(integrated),report=str(out/'method-fragments.json'),native='not_run',projectChanged=False,originalTypesEmitted=False)
