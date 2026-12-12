"""Source calls, virtual targets, member copies, inlined reads and table lookups for state fragments.

Mixin of ``state_fragments._Prepare``; methods share the per-call state set up in its ``__init__``.
"""
import re
import struct
from collections import defaultdict

from grea.recovery.code.wasm.iterator_owners import cleanup_target, managed_iterator_name
from grea.recovery.code.wasm.owner_lowering import capture_type_name, generated_visibility, is_local_function
from grea.recovery.code.wasm.source_signatures import split_arguments
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, type_key
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, scalar, struct_accessor
from grea.recovery.code.wasm.wasm_value_abi import opaque_result_abi, operator_contract, wasm_type


class CallMethods:
    def hidden_base_call(self, owner, method, class_arguments=()):
        """Choose a C# qualifier for a bound non-dispatch call hidden on its ancestry."""
        declaring = method['declaringType']
        if owner == declaring or method['flags'] & 0x10 or method['name'].startswith('.'):
            return None
        chain = self.accessor_ancestors(owner, ())
        between = []
        for ti, arguments in chain:
            if ti == declaring:
                if arguments_key(arguments) != arguments_key(class_arguments):
                    return None
                break
            t = self.md['types'][ti]
            methods = self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
            between.append([m for m in methods if m['name'] == method['name']])
        else:
            return None
        if not any(m['parameterCount'] == method['parameterCount'] for methods in between for m in methods):
            return None
        # Lookup from base starts at the immediate parent. An intervening
        # declaration can change even overload resolution, so bypass it via
        # an exact receiver cast only if virtual dispatch and access permit.
        cast = not method['flags'] & 0x40 and self.exact_table_receiver_accessible(owner, method)
        return dict(base=not any(between[1:]), cast=cast)

    def readonly_call_parameter(self, method, slot, position, registered_index, owner):
        declaring = method['declaringType']
        source_type = self.md['types'][declaring]
        ordinal = method['index'] - source_type['methodStart']
        declaration = self.ordinal.get((declaring, ordinal))
        if declaration:
            signature, declaration_slot = declaration
            if declaration_slot != slot:
                return None
        else:
            from .owner_declarations import method_rows
            block = self.blocks.get(declaring, '')
            slots = re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)', block)
            if len(slots) != source_type['methodCount'] or int(slots[ordinal], 16) != slot:
                return None
            signature = method_rows(self.md, source_type, block)[ordinal]['signature']
        arguments = split_arguments(signature.split('(', 1)[1].split(')', 1)[0])
        if len(arguments) != method['parameterCount'] or not arguments[position].startswith('in '):
            return None
        declaration_type = arguments[position][3:].split(' = ', 1)[0].rsplit(None, 1)
        if len(declaration_type) != 2:
            return None
        spelling, _ = declaration_type
        parameter = self.descriptor(registered_index, owner, spelling, by_ref=True, readonly_parameter=True)
        return parameter if parameter.get('byRef') == 'in' else None

    def lazy_call_identities(self, choices):
        identities = []
        for choice in choices:
            method = self.md['methods'][choice[0]]
            identities.append((choice, method['declaringType'], bool(method['flags'] & 0x10),
                               method['parameterCount'], method['name'] == '.ctor'))
        return identities

    def with_reaching_receiver_binding(self, target, owner, module, key, choices):
        if not any(self.md['methods'][mi]['flags'] & 0x60 == 0x60 for mi, _ in choices):
            return target
        if key[0] == 'direct':
            body = self.modules.get(module, {}).get(key[1])
        else:
            body = self.functions.get(key[1], (None,))[0]
        if not body:
            return target
        signature = body['typeSignature']
        if (len(signature['results']) != 1 or len(signature['params']) < 2
                or signature['params'][0] != 0x7f or signature['params'][-1] != 0x7f):
            return target
        return dict(target, reachingReceiverArity=len(signature['params']),
                    bindReachingReceivers=lambda origins, merged: self.bind_reaching_receivers(
                        owner, module, key, origins, merged, choices))

    def folded_table_dispatch(self, module, key):
        from .wasm_shared_events import effective_entries, table_binding

        entry = self.unique_table_entry(module, key[1:], native=True)
        if entry:
            return entry[0], entry[1], []
        slot, type_index = key[1:]
        body, _, segment = self.functions.get(slot, (None, None, None))
        if not body or self.declared_types[module].get(type_index) != body['typeSignature']:
            return None
        sites = [(slot, slot, holder, table[slot]) for holder, table in self.segment_slots.items() if slot in table]
        if len(sites) < 2:
            return None
        try:
            if module != segment:
                table_binding(self.binding_imports[module], self.binding_imports[segment])
            shadows = effective_entries(sites, {slot: slot}, self.functions, self.modules, self.module_bytes,
                                        self.declared_types, self.imports, self.binding_imports,
                                        abi=body['typeSignature'])[slot, slot, segment, body['functionIndex']]
        except (KeyError, ValueError):
            return None
        return body, segment, shadows

    def bind_reaching_receivers(self, owner, module, key, origins, merged, choices):
        from .wasm_shared_virtuals import vtable_reader

        shadows = []
        if key[0] == 'direct':
            body, segment = self.modules[module][key[1]], module
        else:
            entry = self.folded_table_dispatch(module, key)
            if not entry:
                return None
            body, segment, shadows = entry
        vtable = vtable_reader(self.raw, self.md['types'])
        declared = defaultdict(list)
        for choice in choices:
            method = self.md['methods'][choice[0]]
            if method['declaringType'] in origins:
                declared[method['declaringType']].append(choice)
        if any(self.receiver_compatible(ti, peer) for ti in origins for peer in origins if ti != peer):
            return None
        result = []
        for ti in origins:
            t = self.md['types'][ti]
            if (len(declared[ti]) != 1 or t['declaringIl2CppTypeIndex'] >= 0
                    or t['flags'] & (0x20 | 0x80) or t['genericContainerIndex'] >= 0
                    or t['flags'] & 7 != 1 and self.assembly_of(ti) != self.assembly_of(owner)
                    or self.value_type_definition(ti) or not self.receiver_compatible(ti, merged)):
                return None
            choice, = declared[ti]
            method = self.md['methods'][choice[0]]
            if (method['flags'] & 0x77 != 0x66 or method['flags'] & (0x400 | 0x800 | 0x2000)
                    or method['name'].startswith('op_') or method['slot'] == 0xffff
                    or vtable(ti, method['slot']) != (3, method['index'])):
                return None
            candidate = self.source_call(owner, module, key, True, choice)
            if (not candidate or candidate['metadataMethodIndex'] != method['index'] or candidate['static']
                    or not candidate.get('sealedDispatch') or not candidate.get('methodInfoUnused')):
                return None
            source = candidate['evidence']
            if (source['segmentSha256'], source['functionIndex'], source['sha256']) != (
                    segment, body['functionIndex'], body['sha256']):
                return None
            if shadows:
                candidate = dict(candidate, evidence=dict(source, shadowedDispatch=shadows))
            result.append(candidate)
        return result

    def exact_table_receiver_accessible(self, owner, method):
        declaring = method['declaringType']
        visibility = method['flags'] & 7
        assembly = self.assembly_of(declaring)
        same_assembly = assembly is not None and assembly == self.assembly_of(owner)
        requires_family = visibility in (2, 4) or visibility == 5 and not same_assembly
        # An exact base-typed receiver cannot qualify inherited protected
        # access from a derived caller.
        return not requires_family or self.within(owner, declaring)

    def table_instance_alias(self, owner, module_sha, key, choice):
        target = self.source_call(owner, module_sha, key, True, choice)
        if (target and target.get('tableAliasEvidence') and target.get('methodInfoUnused')
                and not (target['static'] or target.get('constructor') or self.value_type_definition(target['receiverTypeIndex']))
                and not any(p.get('byRef') or p.get('components') or p.get('frameValueBytes')
                            for p in [*target['parameters'], target['result']])):
            return target
        return None

    def same_table_method_signature(self, method, alternate):
        if method['parameterCount'] != alternate['parameterCount']:
            return False
        if method['returnTypeIndex'] != alternate['returnTypeIndex']:
            return False
        count = method['parameterCount']
        if not count:
            return True
        a, b = method['parameterStart'], alternate['parameterStart']
        if min(a, b) < 0 or (max(a, b) + count) * 12 > self.psize:
            return False
        return all(struct.unpack_from('<i', self.raw, self.pstart + (a + n) * 12 + 8)
                   == struct.unpack_from('<i', self.raw, self.pstart + (b + n) * 12 + 8)
                   for n in range(count))

    def folded_base_table_target(self, owner, module_sha, key, method, alternate, bound, signature):
        """A base call can name a fixed virtual body without redispatching the slot."""
        declaring = alternate['declaringType']
        if (method['flags'] & 7 not in (2, 4, 5) or not bound.get('virtual')
                or declaring != self.base_type_of(owner) or not self.same_table_method_signature(method, alternate)
                or not re.fullmatch(r'[A-Za-z_]\w*', alternate['name'])
                or alternate['flags'] & (0x800 | 0x2000) or alternate['name'].startswith('op_')
                or not self.unique_table_entry(module_sha, key[1:], native=True)):
            return None
        base = self.md['types'][declaring]
        methods = self.md['methods'][base['methodStart']:base['methodStart'] + base['methodCount']]
        if sum(m['name'] == alternate['name'] for m in methods) != 1:
            return None
        return dict(bound, directBaseMember=True, foldedBaseTableReceiver=True,
                    tableAliasEvidence=dict(bound['tableAliasEvidence'], originalTableMethodIndex=method['index'],
                                            baseTypeIndex=declaring, signature=signature))

    def inaccessible_table_targets(self, owner, module_sha, key, nominal, aliases, signature):
        if not 1 < len(aliases) <= 64:
            return None
        method = self.md['methods'][nominal[0]]
        arity = method['parameterCount']
        if (method['flags'] & 0x10 or method['name'].startswith('.') or method['genericContainerIndex'] >= 0
                or len(signature['params']) != arity + 2):
            return None
        word_result_shape = signature == dict(params=[0x7f] * (arity + 2), results=[0x7f])
        holder = self.functions[key[1]][2]
        shared_table = holder == module_sha
        if not shared_table:
            from .wasm_shared_events import table_binding
            try:
                shared_table = bool(table_binding(self.binding_imports[module_sha], self.binding_imports[holder]))
            except ValueError:
                pass
        alternatives = []
        for choice in aliases:
            if choice == nominal:
                continue
            bound = self.table_instance_alias(owner, module_sha, key, choice)
            if not bound or len(bound['parameters']) != arity:
                continue
            declaring = bound['receiverTypeIndex']
            alternate = self.md['methods'][choice[0]]
            same_declaring = declaring == method['declaringType']
            if same_declaring and (alternate['flags'] & 7 != 6 or not self.same_table_method_signature(method, alternate)):
                continue
            exact_receiver = same_declaring or not word_result_shape
            if exact_receiver:
                if (not shared_table or bound.get('virtual') or bound.get('eventAccessor')
                        or not self.exact_table_receiver_accessible(owner, alternate)):
                    base = self.folded_base_table_target(owner, module_sha, key, method, alternate, bound, signature)
                    if base:
                        alternatives.append(base)
                    continue
                bound = dict(bound, tableAliasEvidence=dict(bound['tableAliasEvidence'],
                    originalTableMethodIndex=method['index'], receiverTypeIndex=declaring))
            if not same_declaring:
                bound = dict(bound, inaccessibleTableReceiver=method['declaringType'])
            if (declaring == owner and declaring in self.receiver_owners and bound.get('receiverUnused')
                    and not (bound.get('virtual') or bound.get('propertyKind') or bound.get('eventAccessor')
                             or alternate['flags'] & (0x800 | 0x2000) or alternate['name'].startswith('op_'))
                    and self.same_table_method_signature(method, alternate)
                    and self.unique_table_entry(module_sha, key[1:], native=True)):
                bound = dict(bound, foldedUnusedReceiver=True)
            alternatives.append(dict(bound, exactTableAliasReceiver=exact_receiver))
        if not alternatives:
            return None
        # Local-use analysis can cite the original slot's method before the
        # typed receiver selects a declaration. Its physical body is shared.
        return dict(foldedCandidates=alternatives, foldedIdentities=len(aliases), methodInfoUnused=True,
                    methodInfoParameter=True, metadataMethodIndex=method['index'])

    def inaccessible_aggregate_table_target(self, owner, module, key, nominal, aliases):
        """An inaccessible slot can share a fixed aggregate body with the current type."""
        original = self.md['methods'][nominal[0]]
        if (original['flags'] & (0x10 | 0x40 | 0x800 | 0x2000) or original['name'].startswith(('.', 'op_'))
                or original['declaringType'] == owner or original['genericContainerIndex'] >= 0
                or self.value_type_definition(owner) or not 1 < len(aliases) <= 64):
            return None
        entry = self.folded_table_dispatch(module, key)
        if not entry:
            return None
        body, segment, shadows = entry
        signature = body['typeSignature']
        if (signature['results'] or len(signature['params']) != original['parameterCount'] + 3
                or signature['params'][:2] != [0x7f, 0x7f]):
            return None
        candidates = []
        for choice in aliases:
            m = self.md['methods'][choice[0]]
            if (m['declaringType'] != owner or m['flags'] & (0x10 | 0x40 | 0x800 | 0x2000)
                    or m['name'].startswith(('.', 'op_')) or not self.same_table_method_signature(original, m)):
                continue
            candidate = self.source_call(owner, module, key, True, choice)
            if (not candidate or not candidate.get('tableAliasEvidence') or not candidate.get('methodInfoUnused')
                    or not (candidate['result'].get('components') or candidate['result'].get('frameValueBytes'))
                    or any(p.get('byRef') for p in candidate['parameters'])):
                continue
            source = candidate['evidence']
            if (source['segmentSha256'], source['functionIndex'], source['sha256']) != (
                    segment, body['functionIndex'], body['sha256']):
                continue
            candidates.append(dict(candidate, foldedAggregateTableReceiver=True,
                tableAliasEvidence=dict(candidate['tableAliasEvidence'], originalTableMethodIndex=original['index'],
                                        shadowedDispatch=shadows)))
        if len(candidates) == 1:
            return dict(foldedCandidates=candidates, foldedIdentities=len(aliases), methodInfoUnused=True,
                        methodInfoParameter=True, metadataMethodIndex=original['index'])
        return None

    def unregistered_table_targets(self, owner, module_sha, key, aliases):
        """Bind an added table slot through its exact function and a typed receiver."""
        if not 0 < len(aliases) <= 64 or not self.unique_table_entry(module_sha, key[1:], native=True):
            return None
        candidates = []
        for choice in aliases:
            bound = self.table_instance_alias(owner, module_sha, key, choice)
            if not bound or bound.get('virtual') or bound.get('eventAccessor'):
                continue
            declaring = bound['receiverTypeIndex']
            if not self.exact_table_receiver_accessible(owner, self.md['methods'][choice[0]]):
                continue
            candidates.append(dict(bound, exactTableAliasReceiver=True,
                tableAliasEvidence=dict(bound['tableAliasEvidence'], unregisteredDispatchSlot=True, receiverTypeIndex=declaring)))
        return dict(foldedCandidates=candidates, foldedIdentities=len(aliases)) if candidates else None

    def unregistered_table_constructors(self, owner, module_sha, key, aliases):
        """Index zero-argument constructors of the table function itself, before peeling wrappers."""
        if self.functions[key[1]][0]['typeSignature'] != dict(params=[0x7f, 0x7f], results=[]):
            return None
        entry = self.unique_table_entry(module_sha, key[1:], native=True)
        if not entry:
            return None
        body, segment = entry
        by_type = defaultdict(list)
        for choice in aliases:
            method = self.md['methods'][choice[0]]
            if method['name'] == '.ctor' and not (method['flags'] & 0x10 or method['parameterCount']):
                by_type[method['declaringType']].append(choice)
        by_type = {ti: choices[0] for ti, choices in by_type.items() if len(choices) == 1}
        if not by_type:
            return None

        def bind(ti):
            if ti not in by_type or self.value_type_definition(ti):
                return None
            function = body['functionIndex']
            target = self.source_call(owner, segment, ('direct', function, 0), True, by_type[ti])
            if not (target and target.get('constructor') and target['methodInfoUnused']):
                return None
            source = dict(target['evidence'], tableConstructor=dict(
                dispatchSlot=key[1], tableTypeIndex=key[2], signature=body['typeSignature']))
            return dict(target, evidence=source)

        return bind

    def instance_local_function(self, owner, method):
        declaring = method['declaringType']
        if (declaring not in self.receiver_owners or method['flags'] & (0x10 | 0x40 | 0x800 | 0x2000)
                or not self.within(owner, declaring) or self.value_type_definition(declaring)):
            return False
        owner_type = self.md['types'][declaring]
        name = method['name']
        # Older compilers put some local functions on the display class itself
        # and use a single ordinal there. A display-class TypeDef is required.
        display_local = (owner_type['declaringIl2CppTypeIndex'] >= 0
                         and re.fullmatch(r'<>c__DisplayClass\d+_\d+', owner_type['name'])
                         and re.fullmatch(r'<[A-Za-z_]\w*>g__[A-Za-z_]\w*\|\d+', name))
        if not (is_local_function(name) or display_local):
            return False
        emitted = 'GreaSourceMethod' + str(method['index'])
        methods = self.md['methods'][owner_type['methodStart']:owner_type['methodStart'] + owner_type['methodCount']]
        fields = self.md['fields'][owner_type['fieldStart']:owner_type['fieldStart'] + owner_type['fieldCount']]
        return all(member['name'] != emitted for member in [*methods, *fields])

    def source_call(self, owner,module_sha,key,object_abi=False,choice=None):
        cache_key=owner,module_sha,key,object_abi,choice
        if cache_key in self.call_cache:return self.call_cache[cache_key]
        self.call_cache[cache_key]=None
        def reject(tag):
            self.call_rejections[cache_key]=tag
        try:
            kind,index,type_index=key
            choices=self.function_methods.get((module_sha,index),[])if kind=='direct'else[(mi,index)for mi in self.slot_methods.get(index,[])]
            # A constant table slot can be canonicalized to a function shared
            # by several original slots. Keep its declared identity when the
            # receiver admits it; otherwise bind only the exact same function
            # through another original slot and a unique source receiver.
            table_original=set(choices);table_aliases=[];table_dispatch=None
            if kind=='indirect'and object_abi:
                entry,_,entry_sh=self.functions.get(index,(None,None,None))
                if entry:
                    table_aliases=self.function_methods.get((entry_sh,entry['functionIndex']),[])
                    table_dispatch=dict(segmentSha256=entry_sh,functionIndex=entry['functionIndex'],sha256=entry['sha256'])
                if choice is None and len(choices)==1 and len(table_aliases)>1:
                    primary=self.source_call(owner,module_sha,key,True,choices[0])
                    if (primary is None
                            and self.call_rejections.get((owner,module_sha,key,True,choices[0]),'').startswith('callee not accessible')):
                        target = (self.inaccessible_table_targets(owner,module_sha,key,choices[0],table_aliases,entry['typeSignature'])
                                  or self.inaccessible_aggregate_table_target(owner,module_sha,key,choices[0],table_aliases))
                        if target:
                            self.call_cache[cache_key] = target
                            return target
                    if primary and not(primary['static'] or primary.get('constructor') or primary['result'].get('components')
                                       or primary['result'].get('frameValueBytes') or self.value_type_definition(primary['receiverTypeIndex'])
                                       or any(p.get('byRef') or p.get('components') or p.get('frameValueBytes') for p in primary['parameters'])):
                        if len(table_aliases)>64:
                            lazy=self.lazy_call_identities(table_aliases)
                            target=dict(foldedLazy=lazy,foldedIdentities=len(table_aliases),bind=lambda c,owner=owner,module_sha=module_sha,key=key:self.source_call(owner,module_sha,key,True,c))
                        else:
                            candidates=[t for t in(self.source_call(owner,module_sha,key,True,c)for c in table_aliases)if t]
                            target=dict(foldedCandidates=candidates,foldedIdentities=len(table_aliases))
                        # Every admissible alternate has the same physical body
                        # and instance ABI. Preserve its dead hidden-argument
                        # proof for local reaching-definition analysis, before
                        # the receiver selects the method identity.
                        target.update(methodInfoUnused=primary.get('methodInfoUnused',False),methodInfoParameter=primary.get('methodInfoParameter',True),metadataMethodIndex=primary['metadataMethodIndex'])
                        target = self.with_reaching_receiver_binding(target, owner, module_sha, key, table_aliases)
                        self.call_cache[cache_key]=target;return target
            original_choices=len(choices)
            alias=None;shared_aliases=None;native_forwarder=None
            if choice is not None:
                if choice not in choices and choice not in table_aliases:return reject('folded choice outside callee identities')
                choices=[choice]
            elif kind=='direct'and len(choices)>1 and object_abi:
                # IL2CPP merges identical pure static functions across source
                # assemblies. Keep all identities; select a same-namespace API
                # only when names, metadata types, ABI and exact body agree.
                from grea.recovery.code.wasm.wasm_call_parameters import pure_static_alias
                shared_aliases=pure_static_alias(choices,owner,self.md,self.raw,self.pstart,self.psize,self.functions)
                if shared_aliases:choices=[shared_aliases['selected']]
            folded=list(choices)if len(choices)>1 else[]
            if len(choices)!=1 and object_abi:
                choices=self.forwarders.get((module_sha,key),[])
                if len(choices)==1:alias=dict(dispatch=dict(kind=kind,index=index,typeIndex=type_index),methodInfoParameter=False)
                elif (kind=='direct' and not choices and not original_choices
                      and not self.generic_specs.get((module_sha,index))):
                    native_choices=self.native_forwarders.get((module_sha,index),())
                    if len(native_choices)>1:return reject('native function has multiple source InternalCall forwarders')
                    if native_choices:
                        mi,sl,native_forwarder=native_choices[0]
                        choices=[(mi,sl)]
                        alias=dict(dispatch=dict(kind=kind,index=index,typeIndex=type_index),methodInfoParameter=False)
            if len(choices)!=1 and object_abi and folded and len(folded)>64:
                # Widely folded trivial bodies: cheap identities first; the IR binds only the few
                # candidates its receiver and stack admit.
                lazy=self.lazy_call_identities(folded)
                target=dict(foldedLazy=lazy,foldedIdentities=len(folded),bind=lambda c,owner=owner,module_sha=module_sha,key=key:self.source_call(owner,module_sha,key,True,c))
                target = self.with_reaching_receiver_binding(target, owner, module_sha, key, folded)
                self.call_cache[cache_key]=target;return target
            if len(choices)!=1 and object_abi and folded and len(folded)<=64:
                # Binaryen merged identical bodies. Keep each individually bindable identity;
                # the call site's receiver type selects one or the call stays a gap.
                candidates=[t for t in (self.source_call(owner,module_sha,key,True,c)for c in folded)if t]
                if candidates:
                    target=dict(foldedCandidates=candidates,foldedIdentities=len(folded))
                    if (len(candidates)==len(folded) and all(c['static'] for c in candidates)
                            and (candidates[0]['result'].get('components') or candidates[0]['result'].get('frameValueBytes'))):
                        from .wasm_call_parameters import common_static_initialization
                        target['equivalentStaticInitialization']=common_static_initialization(folded,self.md)
                    target = self.with_reaching_receiver_binding(target, owner, module_sha, key, folded)
                    self.call_cache[cache_key]=target;return target
                why=sorted({self.call_rejections.get((owner,module_sha,key,True,c),'?')for c in folded})
                return reject('callee function shared by several methods; none binds: '+'; '.join(why)[:160])
            if not choices and not original_choices and object_abi:
                if kind == 'indirect' and table_aliases:
                    target = self.unregistered_table_targets(owner, module_sha, key, table_aliases)
                    if target:
                        self.call_cache[cache_key] = target
                        return target
                adapter=self.call_adapter(module_sha,key)
                if adapter:
                    inner=adapter['callee'];identities=self.function_methods.get((inner['segmentSha256'],inner['functionIndex']),[])
                    if identities:
                        # Keep shared identities until the adapted operands can
                        # prove a unique receiver/parameter match in the IR.
                        target=self.source_call(owner,inner['segmentSha256'],('direct',inner['functionIndex'],0),True)
                        if target:
                            if target.get('sharedBodyAliases',{}).get('reason')=='identical-pure-static-signature-and-declaring-type':
                                # Constants inserted by the wrapper are arguments of the inner
                                # signature. Recover those identities before checking its call site.
                                direct=('direct',inner['functionIndex'],0)
                                bound=[self.source_call(owner,inner['segmentSha256'],direct,True,c) for c in identities]
                                target=dict(foldedCandidates=[c for c in bound if c],foldedIdentities=len(identities))
                            target=dict(target,callAdapter=adapter)
                            if kind == 'indirect' and table_aliases and (target.get('foldedCandidates') or target.get('foldedLazy')):
                                bind = self.unregistered_table_constructors(owner, module_sha, key, table_aliases)
                                if bind:
                                    target['tableConstructor'] = bind
                            self.call_cache[cache_key]=target;return target
            if len(choices)!=1:return reject('unmapped callee function'if not original_choices else'callee function shared by several methods')
            mi,sl=choices[0]
            cm=self.md['methods'][mi];cb,callee_module,sh=self.functions[sl]
            if not cb:return reject('callee has no source body')
            if cm['genericContainerIndex']>=0:return reject('generic method callee')
            if self.md['types'][cm['declaringType']]['genericContainerIndex']>=0:return reject('callee on generic type')
            if cm['flags']&0x400:return reject('abstract callee')
            constructor=cm['name']=='.ctor' and object_abi and not cm['flags']&0x10
            iterator_member = None
            local_function = (object_abi and cm['declaringType']==owner and cm['flags']&0x10
                              and is_local_function(cm['name']))
            instance_local = (object_abi and cm['name'].startswith('<') and kind == 'direct'
                              and not (alias or shared_aliases or folded)
                              and len(self.function_methods.get((sh, cb['functionIndex']), ())) == 1
                              and self.instance_local_function(owner, cm))
            if not constructor and not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):
                if object_abi and cm['declaringType'] == owner:
                    iterator_member = cleanup_target(self.md['types'][owner], cm, self.blocks[owner])
                if not (iterator_member or local_function or instance_local):return reject('callee name not representable')
            if not object_abi and cm['name'].startswith(('add_','remove_')):return reject('event accessor needs object ABI')
            if not object_abi and cm['name'].startswith(('get_','set_')):return reject('property callee needs object ABI')
            if kind=='direct'and not alias and not shared_aliases and choice is None and len(self.function_methods[sh,cb['functionIndex']])!=1:return reject('callee body folded with other methods')
            if kind == 'indirect':
                # A type used by call_indirect need not be the signature of a
                # function defined in this shard. Read the caller's Type section.
                signature = cb['typeSignature']
                if alias:
                    signature = dict(params=signature['params'][:-1], results=signature['results'])
                if self.declared_types[module_sha].get(type_index) != signature:
                    return reject('indirect callee signature differs')
            ps=[]
            for n in range(cm['parameterCount']):
                pi=cm['parameterStart']+n
                if pi<0 or(pi+1)*12>self.psize:raise ValueError('Call parameter outside metadata')
                registered_index = struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0]
                try:
                    parameter = self.descriptor(registered_index,owner,by_ref=object_abi)
                except ValueError as error:
                    parameter = None
                    if object_abi and str(error) == 'By-ref state values need a separate ABI':
                        parameter = self.readonly_call_parameter(cm, sl, n, registered_index, owner)
                    elif object_abi and str(error) == 'Generic state value is not a proven reference class':
                        parameter = self.nullable_frame_parameter(registered_index)
                    if not parameter:
                        raise
                ps.append(parameter)
            ret=self.descriptor(cm['returnTypeIndex'],owner)
            if object_abi:
                ret=self.decorate(ret,owner)
                ps=[p if p.get('nullableFrameLayout') else self.whole_value_parameter(self.decorate(p,owner)) for p in ps]
                if (ret['storage'] == 'struct' and 'typeDefinitionIndex' in ret and not ret.get('components')
                        and not ret.get('byRef') and not cb['typeSignature']['results']):
                    getters = self.result_getters(ret['typeDefinitionIndex'])
                    if getters:
                        ret = dict(ret, components=getters)
                    elif not ret.get('scalarAbiField') and 'opaqueI64' not in ret:
                        ret = self.whole_value_parameter(ret)
                ret = opaque_result_abi(ret, cb['typeSignature']['results'])
            typeof_call=cm['name']=='GetTypeFromHandle' and self.resolver.name(cm['declaringType'])=='System.Type' and len(ps)==1 and ps[0].get('type')=='System.RuntimeTypeHandle'
            if typeof_call:ps=[dict(identity='type-handle',storage='type-handle',type='System.RuntimeTypeHandle')]
            array_initializer = (object_abi and cm['name'] == 'InitializeArray' and cm['flags'] & 0x10
                                 and self.assembly_of(cm['declaringType']) in ('mscorlib.dll', 'System.Private.CoreLib.dll')
                                 and self.resolver.name(cm['declaringType']) == 'System.Runtime.CompilerServices.RuntimeHelpers'
                                 and ret['identity'] == 'void' and [p.get('type') for p in ps] == ['System.Array','System.RuntimeFieldHandle'])
            if array_initializer:
                ps[1] = dict(identity='field-handle', storage='type-handle', type='System.RuntimeFieldHandle')
            delegate_ctor=constructor and len(ps)==2 and ps[0]['type']=='object' and ps[1]['storage']=='System.IntPtr' and self.is_delegate(cm['declaringType'])
            if delegate_ctor:ps=[ps[0],dict(ps[1],storage='method-pointer',identity='method-pointer')]
            # A native-sized pointer forwarded unchanged to the managed marshaller keeps
            # its System.IntPtr identity. Integer addresses and interior references still fail cast().
            marshal_pointer = (object_abi and bool(cm['flags'] & 0x10) and
                              self.resolver.name(cm['declaringType']) == 'System.Runtime.InteropServices.Marshal' and
                              self.assembly_of(cm['declaringType']) in ('mscorlib.dll','System.Private.CoreLib.dll','System.Runtime.InteropServices.dll'))
            ordinary = ('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void','method-pointer','type-handle')
            def supported_param(p):
                return (p['storage'] in ordinary or marshal_pointer and p['storage']=='System.IntPtr' and not p.get('byRef')
                        or object_abi and (p.get('components') or p.get('scalarAbiField') or p.get('byRef') or p.get('frameValueBytes') or p['storage']=='managed-i64'))
            return_buffer = bool(ret.get('components') or ret.get('frameValueBytes'))
            if not all(supported_param(p) for p in ps) or ret['storage']not in ('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void','managed-i64') and not (object_abi and (return_buffer or ret.get('scalarAbiField'))):
                bad=next((p for p in ps if not supported_param(p)),ret)
                return reject('callee parameter or result type unsupported: '+str(bad['storage'])+(' by-ref'if bad.get('byRef')else''))
            abi=wasm_type
            static=bool(cm['flags']&0x10)
            if not self.method_accessible(cm['flags']&7,cm['declaringType'],owner):
                if object_abi and not alias and not shared_aliases:
                    facade=self.accessible_getter(owner,cm,sl,cb,callee_module,sh)
                    if facade:
                        self.call_cache[cache_key]=facade
                        return facade
                d=cm['declaringType']
                if object_abi and kind == 'direct' and choice is None and not alias and not shared_aliases and len(choices) == 1:
                    forwarder = self.accessible_forwarder(owner, cm, sl, cb, sh, ps, ret)
                    if forwarder:
                        self.call_cache[cache_key] = forwarder
                        return forwarder
                return reject('callee not accessible from owner: '+{1:'private',2:'famandassem',3:'internal',4:'protected',5:'protected-internal'}.get(cm['flags']&7,'compiler')+(' nested'if self.within(owner,d)else'')+(' outer'if self.within(d,owner)else'')+(' same-assembly'if self.assembly_of(d)==self.assembly_of(owner)else'')+(' derived'if self.receiver_compatible(owner,d)else''))
            callee_owner = self.resolver.name(cm['declaringType'])
            if iterator_member:
                if ret['identity'] != 'void':return reject('iterator cleanup result differs')
                callee_owner = managed_iterator_name(callee_owner, owner)
            elif not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',callee_owner):return reject('callee owner name not representable')
            if local_function:
                captures = []
                for parameter in ps:
                    ti=parameter.get('typeDefinitionIndex')
                    if ti is None or parameter.get('byRef')!='ref':
                        continue
                    closure=self.md['types'][ti]
                    if (capture_type_name(closure['name'], ti)
                            and closure['declaringIl2CppTypeIndex']==self.md['types'][owner]['byvalTypeIndex']
                            and parameter['storage']=='struct' and parameter.get('payloadBytes')):
                        captures.append(ti)
                if not captures:
                    return reject('local function capture identity is not proved')
            if not object_abi and not static and cm['declaringType']!=owner:return reject('foreign instance callee needs object ABI')
            if cb['typeSignature']!=dict(params=([0x7f]if return_buffer else[])+([]if static else[0x7f])+[abi(p)for p in ps]+[0x7f],results=[]if ret['identity']=='void'or return_buffer else[abi(ret)]):return reject('callee WASM signature differs')
            if object_abi and len(ps)==1 and self.needs_typed_null(cm,owner,ps[0]):
                ps = [dict(ps[0],qualifiedNull=True)]
            emitted_name = 'GreaSourceMethod'+str(mi) if local_function or instance_local else iterator_member or cm['name']
            target=dict(metadataMethodIndex=cm['index'],name=emitted_name,owner=callee_owner,static=static,parameters=ps,result=ret,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],slot=sl,token=cm['token']))
            if local_function:
                target['evidence']['sourceLocalFunction']=dict(sourceName=cm['name'],nativeName=emitted_name,
                                                               declaringTypeIndex=owner,captureTypes=sorted(set(captures)))
            nullable_parameters = [dict(parameter=n, **p['nullableFrameLayout']) for n,p in enumerate(ps)
                                   if p.get('nullableFrameLayout')]
            if nullable_parameters:
                target['evidence']['nullableFrameParameters'] = nullable_parameters
            if iterator_member:
                target['evidence']['iteratorMember'] = dict(owner=owner, sourceName=cm['name'], nativeName=iterator_member)
            enum_parameters = [dict(parameter=n, underlying=p['enumUnderlying'], wasmType=abi(p), **p['enumLayout'])
                              for n, p in enumerate(ps) if 'enumLayout' in p]
            if enum_parameters:
                target['evidence']['enumParameters'] = enum_parameters
            if 'enumLayout' in ret:
                target['evidence']['enumResult'] = dict(underlying=ret['enumUnderlying'], wasmType=abi(ret), **ret['enumLayout'])
            if object_abi and not static and not constructor and cm['declaringType'] == self.base_type_of(owner):
                caller_type = self.md['types'][owner]
                if any(method['name'] == cm['name'] for method in self.md['methods'][caller_type['methodStart']:caller_type['methodStart']+caller_type['methodCount']]):
                    target['directBaseMember'] = True
            if object_abi and (qualifier := self.hidden_base_call(owner, cm)):
                target['hiddenBaseCall'] = qualifier
            if constructor:
                target['constructor']=True
                parent = self.base_type_of(owner)
                if (not ps and parent is not None and cm['declaringType'] != parent and cb['bytes'] <= 2048
                        and self.md['types'][parent]['genericContainerIndex'] < 0):
                    peers = [(self.md['methods'][mi], slot) for mi, slot in self.function_methods[sh,cb['functionIndex']]
                             if self.md['methods'][mi]['declaringType'] == parent and self.md['methods'][mi]['name'] == '.ctor'
                             and not self.md['methods'][mi]['parameterCount'] and not self.md['methods'][mi]['flags'] & 0x10]
                    if len(peers) == 1 and self.method_accessible(peers[0][0]['flags'] & 7, parent, owner):
                        from .wasm_record_structures import instructions as decode_constructor
                        native = callee_module[cb['offset']:cb['offset']+cb['bytes']]
                        try:
                            peer_code, _ = decode_constructor(native, object_abi=True, state_constants=True)
                        except ValueError:
                            peer_code = None
                        if peer_code is not None and not self.methodinfo_live(peer_code, 1):
                            peer, slot = peers[0]
                            target['foldedBaseConstructor'] = dict(metadataMethodIndex=peer['index'], receiverTypeIndex=parent,
                                evidence=dict(segmentSha256=sh, functionIndex=cb['functionIndex'], sha256=cb['sha256'],
                                              slot=slot, token=peer['token']))
            if delegate_ctor:target['delegateConstructor']=True
            if typeof_call:target['typeofCall']=True
            if array_initializer:target['arrayInitializer']=True
            if cm['flags']&0x40:
                if not object_abi:return reject('virtual callee needs object ABI')
                # A direct call to a virtual method is non-virtual dispatch: C# can
                # express it only as a sealed/final call or a base call from `this`.
                target.update(virtual=True,sealedDispatch=bool(cm['flags']&0x20 or self.md['types'][cm['declaringType']]['flags']&0x100))
            from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter
            target['methodInfoUnused']=unused_entry_parameter(callee_module[cb['offset']:cb['offset']+cb['bytes']],len(cb['typeSignature']['params'])-1)
            if instance_local:
                if (not target['methodInfoUnused'] or any(p.get('byRef') or p['storage'] not in ordinary
                                                         for p in [*ps, ret])
                        or not self.method_accessible(generated_visibility(cm['name'], cm['flags'] & 7),
                                                      cm['declaringType'], owner)):
                    return reject('callee name not representable: instance local function ABI or access not proved')
                target['evidence']['sourceLocalFunction'] = dict(sourceName=cm['name'], nativeName=emitted_name,
                    declaringTypeIndex=cm['declaringType'], instance=True)
                target['exactLocalFunctionReceiver'] = True
            if (kind == 'direct' and choice is not None and not alias and not shared_aliases
                    and not static and cm['declaringType'] in self.receiver_owners and not cm['flags'] & (0x40 | 0x800 | 0x2000)
                    and not constructor and not cm['name'].startswith(('.', 'op_')) and target['methodInfoUnused']
                    and not self.value_type_definition(cm['declaringType'])):
                registered = self.function_methods.get((sh, cb['functionIndex']), ())
                if 1 < len(registered) <= 64 and all(self.md['methods'][n]['declaringType'] == cm['declaringType'] for n,_ in registered):
                    # Whole records and special syntax have their own access
                    # and ABI proofs. Scalar results may share the same proof
                    # as void calls if all result descriptors agree in the IR.
                    if ret['storage'] in ordinary and not ret.get('byRef'):
                        target['sameOwnerDirectAliases'] = sorted(n for n,_ in registered)
            if object_abi and not constructor:
                offset=int(return_buffer)+int(not static)
                target['unusedReferenceParameters']=[n for n,p in enumerate(ps)if p['storage']=='reference'and not p.get('byRef')and unused_entry_parameter(callee_module[cb['offset']:cb['offset']+cb['bytes']],offset+n)]
            direct_final = (kind=='direct' and not alias and not shared_aliases and target.get('sealedDispatch')
                            and len(self.function_methods[sh,cb['functionIndex']])==1)
            if object_abi and not static and not constructor and (not cm['flags']&0x40 or direct_final):
                # Optimized calls may pass an unrelated register for a dead
                # instance argument. Prove the original entry value has no
                # reaching reads, including after local register reuse.
                target['receiverUnused']=unused_entry_parameter(callee_module[cb['offset']:cb['offset']+cb['bytes']],
                                                               int(return_buffer),branch_joins=True)
                if direct_final and target['receiverUnused']:
                    target['evidence']['directFinalReceiver']=dict(methodFlags=cm['flags'],declaringTypeFlags=self.md['types'][cm['declaringType']]['flags'])
                if (kind == 'direct' and choice is not None and not (alias or shared_aliases or direct_final)
                        and cm['declaringType'] == owner and cm['declaringType'] in self.receiver_owners
                        and not cm['flags'] & (0x40 | 0x800 | 0x2000) and not cm['name'].startswith(('.', 'op_'))
                        and not self.value_type_definition(owner) and target['receiverUnused'] and target['methodInfoUnused']):
                    if all(p['storage'] in ordinary and not p.get('byRef') for p in [*ps, ret]):
                        target['foldedUnusedReceiver'] = True
                    elif return_buffer or any(p.get('byRef') or p.get('components') or p.get('frameValueBytes') for p in ps):
                        target['foldedAggregateUnusedReceiver'] = True
            exact_call = kind == 'direct' or (kind == 'indirect' and table_original == {(mi, sl)} and index == sl)
            if (object_abi and exact_call and not (alias or shared_aliases or constructor or
                    local_function or instance_local or iterator_member)
                    and mi not in getattr(self, 'adapted_methods', ())
                    and not cm['flags'] & (0x40 | 0x800 | 0x2000)
                    and not cm['name'].startswith(('get_', 'set_', 'add_', 'remove_', 'op_'))
                    and not return_buffer and not any(p.get('byRef') for p in ps)):
                target['exactEntryArguments'] = True
            if (object_abi and exact_call and not alias and not shared_aliases and not static and not ps
                    and cm['name']=='ToString' and ret['type']=='string'
                    and callee_owner in ('System.Int32','System.UInt32')
                    and self.assembly_of(cm['declaringType']) in ('mscorlib.dll','System.Private.CoreLib.dll')):
                target['integralReceiverRead'] = {'System.Int32':'int','System.UInt32':'uint'}[callee_owner]
            if (target.get('receiverUnused') and exact_call and not alias and not shared_aliases
                    and not cm['flags'] & 0x40 and (not cm['flags'] & 0x800 or
                        cm['name'].startswith('get_') and not ps and self.property_of(cm,mi,ps))
                    and len(self.function_methods[sh,cb['functionIndex']])==1
                    and cm['declaringType'] in self.receiver_owners and self.assembly_of(cm['declaringType'])==self.assembly_of(owner)
                    and not self.value_type_definition(cm['declaringType']) and self.md['types'][cm['declaringType']]['declaringIl2CppTypeIndex']<0
                    and not return_buffer and not ret.get('byRef') and not any(p.get('components') or p.get('frameValueBytes') or p.get('byRef') for p in ps)):
                target['directReceiverBody']=True
                level = {1:'private',2:'private protected',4:'protected'}.get(cm['flags'] & 7)
                if level:
                    target['receiverBodyVisibility']=level
            if shared_aliases:
                target['sharedBodyAliases']=shared_aliases
                if shared_aliases['reason']=='identical-pure-static-signature-and-declaring-type':
                    target['evidence']=dict(target['evidence'],sharedBodyAliases=shared_aliases)
            target.update(operator_contract(cm['name'],cm['flags'],ps,ret))
            if alias:target.update(methodInfoParameter=False,forwardedCall=alias)
            if native_forwarder:target['evidence']['internalCallForwarder']=native_forwarder
            if table_dispatch and table_aliases and (len(table_aliases)>1 or not table_original):
                nominal=(mi,index)in table_original
                if not nominal and (static or constructor or not target.get('methodInfoUnused')):return reject('table alias requires unused hidden context on an instance method')
                target['tableAliasEvidence']=dict(dispatchSlot=index,methodSlot=sl,nominal=nominal,dispatchSource=table_dispatch,source=target['evidence'])
            if object_abi:
                target['receiverIdentity']=self.descriptor(self.md['types'][cm['declaringType']]['byvalTypeIndex'],owner)['identity'];target['receiverTypeIndex']=cm['declaringType']
                if (not static and cm['name'] == 'GetType' and not ps and target['receiverIdentity'] == 'object'
                        and target['owner'] == 'System.Object'
                        and self.assembly_of(cm['declaringType']) in ('mscorlib.dll', 'System.Private.CoreLib.dll')):
                    target['coreObjectReceiver'] = True
                if cm['name'].startswith(('add_','remove_')):
                    target['eventAccessor']=self.event_of(mi)
                if cm['name'].startswith(('get_','set_')):
                    prop=self.property_of(cm,mi,ps)
                    if prop is None:return reject('property identity ambiguous or name differs')
                    target.update(prop)
            self.call_cache[cache_key]=target;return target
        except (ValueError,KeyError,IndexError)as error:return reject('callee metadata unreadable: '+str(error)[:120])

    def invoker(self, module_sha,key):
        """Exact IL2CPP virtual/interface invoker reached by a call, else None."""
        kind,index,type_index=key
        if kind=='direct':cb=self.modules.get(module_sha,{}).get(index);data=self.module_bytes.get(module_sha);sh=module_sha
        else:cb,data,sh=self.functions.get(index,(None,None,None))
        if not cb:return None
        if kind=='indirect' and (self.module_types[module_sha].get(type_index)!=cb['typeSignature']
                                 or sum(index in table for table in self.segment_slots.values()) != 1):return None
        cache_key=sh,cb['functionIndex']
        if cache_key not in self.invoker_cache:
            from grea.recovery.code.wasm.wasm_virtual_dispatch import recognize
            body=data[cb['offset']:cb['offset']+cb['bytes']]
            info=recognize(body,cb['typeSignature'])
            if not info and not self.function_methods.get(cache_key) and not self.generic_specs.get(cache_key):
                from .wasm_generic_interface import recognize as generic_interface

                def helper(fn, abi):
                    callee=self.modules[sh].get(fn)
                    if callee and callee['bytes']<=8192 and callee['typeSignature']==abi:
                        return data[callee['offset']:callee['offset']+callee['bytes']]

                proof=generic_interface(body,cb['typeSignature'],helper,self.declared_types[sh].get)
                if proof:
                    helpers=[(key, self.modules[sh][value]) for key,value in proof.items() if key.endswith('Function')]
                    info=dict(kind='generic-interface',signature=proof['signature'],genericDispatch=dict(proof,helpers={
                        key:dict(functionIndex=callee['functionIndex'],sha256=callee['sha256'])
                        for key,callee in helpers}))
            if info and ('fixedSlot'in info or 'argumentCopies'in info):
                # The literal only replaces the slot operand, never a hidden
                # result pointer, receiver, source argument or MethodInfo.
                inner=dict(params=[0x7f]*(1+int(info['structReturn']))+info['arguments']+[0x7f],results=info['results'])
                lookup=self.modules[sh].get(info['lookup'])
                if self.module_types[sh].get(info['typeIndex'])!=inner or not lookup or lookup['typeSignature']!=dict(params=[0x7f]*(3 if info['kind']=='interface'else 2),results=[0x7f]):info=None
            self.invoker_cache[cache_key]=info and dict(info,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return self.invoker_cache[cache_key]

    def interface_lookup_witness(self, sh, fn):
        from .wasm_inspection import leb
        from .wasm_virtual_dispatch import interface_lookup_prefix
        helper = self.modules[sh].get(fn)
        if not helper or helper['typeSignature'] != dict(params=[127]*3, results=[127]) or helper['bytes'] > 8192:
            return None
        data = self.module_bytes[sh]
        if not interface_lookup_prefix(data[helper['offset']:helper['offset']+helper['bytes']]):
            return None
        call = bytes([0x10])+leb(fn)
        for index, sibling in self.modules[sh].items():
            if not 12 <= sibling['bytes'] <= 180 or call not in data[sibling['offset']:sibling['offset']+sibling['bytes']]:
                continue
            witness = self.invoker(sh, ('direct',index,0))
            if (witness and witness['kind'] == 'interface' and witness['lookup'] == fn and not witness['structReturn']
                    and 'fixedSlot' not in witness and self.module_types[sh].get(witness['typeIndex']) ==
                    dict(params=[127]+witness['arguments']+[127], results=witness['results'])):
                return dict(segmentSha256=sh, functionIndex=fn, sha256=helper['sha256'],
                            witnessFunctionIndex=index, witnessSha256=sibling['sha256'], binding='inlined-interface-lookup')
        return None

    def inline_interface_target(self, owner, sh, fn, address, slot, signature, argc):
        sig = self.module_types[sh].get(signature)
        if not sig or len(sig['params']) != argc+2 or sig['params'][0] != 127 or sig['params'][-1] != 127:
            return None
        usage = self.resolver.usage(address)
        interface = usage.get('type',{}).get('typeDefinitionIndex')
        if usage['kind'] != 'type-info' or interface is None or not self.md['types'][interface]['flags'] & 0x20:
            return None
        helper_segment = sh
        lookup_site = {}
        if isinstance(fn, tuple):
            _, table_slot, lookup_type = fn
            helper, _, helper_segment = self.functions.get(table_slot, (None, None, None))
            if (not helper or sum(table_slot in table for table in self.segment_slots.values()) != 1
                    or self.module_types[sh].get(lookup_type) != helper['typeSignature']):
                return None
            fn = helper['functionIndex']
            lookup_site = dict(lookupTableSlot=table_slot, lookupTypeIndex=lookup_type, callerSegmentSha256=sh)
        proof = self.interface_lookup_witness(helper_segment, fn)
        if not proof:
            return None
        info = dict(kind='interface', arguments=sig['params'][1:-1], results=sig['results'], structReturn=False,
                    evidence=dict(proof, methodInfoType=signature, interfaceAddress=address, **lookup_site))
        try:
            return self.virtual_target(owner, info, interface, slot)
        except ValueError:
            return None

    def virtual_target(self, owner,info,type_index=None,slot=None,interface_arguments=None,*,method_usage=None):
        """The method occupying `slot` in the static receiver type, as a source call target.
        A closed generic interface is named by its definition and arguments."""
        if info['kind']=='generic-interface':
            return self.generic_interface_target(owner,info,method_usage)
        key=owner,info['kind'],type_index,slot,str(info['arguments']),str(info['results']),info['structReturn'],tuple(sorted(info['evidence'].items())),arguments_key(interface_arguments or[])
        if key in self.virtual_cache:
            if isinstance(self.virtual_cache[key],str):raise ValueError(self.virtual_cache[key])
            return self.virtual_cache[key]
        def fail(reason):
            self.virtual_cache[key]='Object IR '+info['kind']+' call: '+reason;raise ValueError(self.virtual_cache[key])
        current=type_index;found=None;depth=0
        while current is not None and 0<=current<len(self.md['types']) and depth<32 and found is None:
            t=self.md['types'][current]
            if t['genericContainerIndex']>=0 and not (interface_arguments and info['kind']=='interface' and current==type_index and t['flags']&0x20):
                if current==type_index:fail('receiver type is generic')
                parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1;continue
            matches=[m for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if m['flags']&0x40 and m['slot']==slot]
            if len(matches)>1:fail('slot shared by several declarations')
            found=matches[0]if matches else None
            if info['kind']=='interface':break
            parent=t['parentTypeIndex'];current=self.definition_of(parent)if parent>=0 else None;depth+=1
        declaring_arguments=interface_arguments
        closed_base=None
        if found is None and info['kind']=='virtual' and not interface_arguments:
            from .wasm_generic_facts import closed
            for declaring,args in self.accessor_ancestors(type_index,[]):
                if not args:continue
                t=self.md['types'][declaring]
                matches=[m for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
                         if m['flags']&0x40 and m['slot']==slot]
                if matches:
                    if len(matches)!=1 or not all(closed(a) for a in args):
                        fail('generic base slot or type arguments are ambiguous')
                    found,declaring_arguments=matches[0],args
                    closed_base=declaring
                    break
        core_object = False
        if found is None and info['kind']=='virtual' and 'object' in self.primitive_types:
            # IL2CPP can spell the last base as IL2CPP_TYPE_OBJECT, without
            # a TypeDef on the type record. Use the original receiver vtable.
            from .wasm_shared_virtuals import vtable_reader
            core_base = self.primitive_types['object']
            entry = vtable_reader(self.raw,self.md['types'])(type_index,slot)
            if entry and entry[0]==3 and 0<=entry[1]<len(self.md['methods']):
                candidate = self.md['methods'][entry[1]]
                if (candidate['declaringType']==core_base and candidate['slot']==slot
                        and candidate['flags']&0x47==0x46 and not candidate['flags']&0x10):
                    found,core_object = candidate,True
        if found is None:fail('no virtual declaration occupies the slot')
        cm=found
        if cm['genericContainerIndex']>=0:fail('generic method')
        if not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):fail('callee name not representable')
        if cm['name'].startswith('op_'):fail('operator callee')
        ps=[]
        for n in range(cm['parameterCount']):
            pi=cm['parameterStart']+n
            if pi<0 or(pi+1)*12>self.psize:fail('parameter outside metadata')
            try:ps.append(self.decorate(self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0],owner,generic=(declaring_arguments,[])if declaring_arguments else None,by_ref=True),owner))
            except ValueError as error:fail('parameter: '+str(error))
        try:
            ret=self.decorate(self.descriptor(cm['returnTypeIndex'],owner,generic=(declaring_arguments,[])if declaring_arguments else None,
                                    generic_record=info['structReturn'],return_buffer=info['structReturn']),owner)
            if info['structReturn']:
                ret=self.whole_value_parameter(ret)
        except ValueError as error:fail('result: '+str(error))
        scalar=('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double')
        for copy in info.get('argumentCopies', []):
            n = copy['parameter']
            if 0 <= n < len(ps) and not ps[n].get('byRef') and ps[n].get('mixedRecord'):
                record = ps[n]['mixedRecord']
                if record['size'] != copy['bytes']:fail('invoker copy width differs from the registered boxed size')
                ps[n] = dict(ps[n], components=record['fields'])
        buffer_result=bool(ret.get('components') or ret.get('frameValueBytes'))
        if any(p['storage']not in scalar and not(p.get('byRef')or p.get('components')or p.get('scalarAbiField'))for p in ps)or ret['storage']not in scalar+('void',)and not(buffer_result or ret.get('scalarAbiField')):fail('parameter or result type unsupported')
        abi=wasm_type
        if [abi(p)for p in ps]!=info['arguments'] or buffer_result!=info['structReturn'] or info['results']!=([]if ret['identity']=='void'or buffer_result else[abi(ret)]):fail('invoker ABI differs from declaration')
        for copy in info.get('argumentCopies',[]):
            n=copy['parameter']
            if not 0<=n<len(ps) or ps[n].get('byRef') or not ps[n].get('components'):fail('invoker copy is not a complete by-value record')
            if ps[n].get('mixedRecord'):continue
            from grea.recovery.code.wasm.wasm_state_ir import ELEMENT_SIZES
            fields=ps[n]['components'];end=0
            for at,f in sorted(fields.items()):
                size=ELEMENT_SIZES.get(f['storage'])
                if not size or at!=end:fail('invoker copy record has unproved padding')
                end+=size
            if end!=copy['bytes']:fail('invoker copy width differs from the original record')
        declaring=cm['declaringType']
        if not self.method_accessible(cm['flags']&7,declaring,owner):fail('callee not accessible from owner')
        if declaring_arguments:
            from grea.recovery.code.wasm.wasm_state_ir import csharp_type
            closed_name=csharp_type(self.resolver.name(declaring));rendered_arguments=[csharp_type(a.get('name',''))for a in declaring_arguments]
            if closed_name is None or None in rendered_arguments:fail('generic dispatch owner name not representable')
            closed_name+='<'+', '.join(rendered_arguments)+'>'
            proof=dict(info['evidence'],dispatch=info['kind'],slot=slot,token=cm['token'])
            if closed_base is None:
                proof['interfaceArguments']=rendered_arguments
            else:
                proof.update(declaringBaseType=closed_base,baseArguments=rendered_arguments,concreteReceiver=type_index)
            target=dict(metadataMethodIndex=cm['index'],name=cm['name'],owner=closed_name,static=False,parameters=ps,result=ret,
                        evidence=proof,invoker=info['kind'],dispatchSlot=slot,receiverIdentity='generic:'+closed_name,
                        receiverTypeName=closed_name,receiverTypeIndex=declaring,receiverClassArguments=declaring_arguments,
                        dispatchTypeIndex=type_index,closedGenericInterface=closed_base is None)
        else:
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',self.resolver.name(declaring)):fail('callee owner name not representable')
            target=dict(metadataMethodIndex=cm['index'],name=cm['name'],owner=self.resolver.name(declaring),static=False,parameters=ps,result=ret,
                        evidence=dict(info['evidence'],dispatch=info['kind'],slot=slot,token=cm['token']),invoker=info['kind'],dispatchSlot=slot,
                        receiverIdentity=self.descriptor(self.md['types'][declaring]['byvalTypeIndex'],owner)['identity'],receiverTypeIndex=declaring,dispatchTypeIndex=type_index)
        if core_object:
            target['coreObjectReceiver'] = True
            target['evidence'].update(vtableTypeIndex=type_index,vtableMethodIndex=cm['index'])
        if cm['name'].startswith(('get_','set_')):
            prop=self.property_of(cm,cm['index'],ps)
            if prop is None:fail('property identity ambiguous or name differs')
            target.update(prop)
        if cm['name'].startswith(('add_','remove_')):
            target['eventAccessor']=self.event_of(cm['index'])
        self.virtual_cache[key]=target;return target

    def index_class_instantiations(self):
        pass
        if self.spec_index is None:
            self.spec_index=defaultdict(set)
            if self.generic_specs:
                table=self.image.words(self.resolver.spec_table,self.resolver.spec_count*3)
                requested_events = {i for i in self.ids if self.md['methods'][i]['name'].startswith(('add_', 'remove_'))
                                    and self.md['types'][self.md['methods'][i]['declaringType']]['genericContainerIndex'] >= 0}
                requested_readers = {i for i in self.ids if self.md['methods'][i]['genericContainerIndex'] >= 0}
                if requested_events or requested_readers:
                    for c in range(self.resolver.spec_count):
                        if table[3*c] in requested_events:
                            self.event_specs[table[3*c]].append(c)
                        if table[3*c] in requested_readers:
                            self.reader_specs[table[3*c]].append(c)
                self.unbound_shared_methods.update(table[3*c] for c, slot in self.generic_slots.items() if slot is None)
                for (sh,fn),specs in self.generic_specs.items():
                    for c in specs:
                        if table[3*c+2]==0xffffffff:
                            mi, inst = table[3*c:3*c+2]
                            self.spec_index[mi,inst].add((sh,fn))
                            self.spec_entries[mi].append((c,inst,sh,fn))
                        elif table[3*c] in requested_readers:
                            self.reader_entries[table[3*c]].append((c,table[3*c+2],sh,fn))

    def specifications_of(self, mi):
        """Every registered MethodSpec (index, class instantiation) of a definition without method arguments."""
        pass
        if self.definition_specs is None:
            self.definition_specs=defaultdict(list)
            table=self.image.words(self.resolver.spec_table,self.resolver.spec_count*3)
            for c in range(self.resolver.spec_count):
                if table[3*c+2]==0xffffffff:self.definition_specs[table[3*c]].append((c,table[3*c+1]))
        return self.definition_specs.get(mi,[])

    def generic_accessor_bodies(self, mi,inst):
        """Functions implementing definition `mi` for class instantiation index `inst` (no method arguments)."""
        self.index_class_instantiations()
        return self.spec_index.get((mi,inst),set())

    def nullable_frame_parameter(self, index):
        """Bind a closed Nullable only when the registered constructor proves its lanes."""
        td = self.resolver.registered_type(index)
        definition = td.get('definition', {})
        args = td.get('arguments', ())
        ti = definition.get('typeDefinitionIndex')
        if (td['typeKind']!=21 or td['byRef'] or td['pinned'] or definition.get('name')!='System.Nullable`1'
                or definition.get('typeKind')!=17 or len(args)!=1
                or args[0]['byRef'] or args[0]['pinned'] or ti is None
                or self.assembly_of(ti) not in ('mscorlib.dll','System.Private.CoreLib.dll')):
            return None
        t = self.md['types'][ti]
        fields = [f for f in self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]
                  if not self.image.word(self.image.word(self.type_table+f['typeIndex']*4)+4)&0x10]
        if t['flags']&0x10 or [f['name'] for f in fields]!=['hasValue','value']:
            return None
        flag, value = (self.resolver.registered_type(f['typeIndex']) for f in fields)
        if flag['typeKind']!=2 or value['typeKind']!=19 or value.get('number')!=0:
            return None
        argument, = args
        enum = self.enum_storage(argument) if argument['typeKind'] == 17 else None
        narrow = argument['typeKind'] in (8, 9) or enum and enum['underlyingKind'] in (8, 9)
        if narrow:
            fields = self.sequential_generic_members(ti, args)
            if (len(fields) != 2 or fields[0][1]['typeKind'] != 2
                    or arguments_key([fields[1][1]]) != arguments_key(args)):
                return None
            abi, store, offset = 0x7f, 0x36, 4
        elif argument['typeKind'] == 13:
            abi, store, offset = 0x7c, 0x39, 8
        elif argument['typeKind'] in (10, 11):
            abi, store, offset = 0x7e, 0x37, 8
        else:
            return None
        methods = self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
        constructors = [m['index'] for m in methods if m['name']=='.ctor' and m['parameterCount']==1 and not m['flags']&0x10]
        if len(constructors)!=1:
            return None
        ctor = constructors[0]
        self.index_class_instantiations()
        shape = [(0x20,0),(0x41,1),(0x3a,0,0),(0x20,0),(0x20,1),(store,2 if narrow else 3,offset)]
        relevant = [entry for entry in self.spec_entries.get(ctor,())
                    if (arguments_key(self.method_spec(entry[0])[1])==arguments_key(args)
                        or enum and narrow and self.shares(self.method_spec(entry[0])[1], args))]
        from .wasm_record_structures import instructions
        from .wasm_shared_events import effective_entries
        signature = dict(params=[0x7f,abi,0x7f],results=[])
        try:
            entries = effective_entries(relevant,self.generic_slots,self.functions,self.modules,self.module_bytes,self.module_types,
                                        self.imports,self.binding_imports,abi=signature)
        except ValueError:
            return None
        proofs = []
        for (entry,slot,sh,fn),forwarders in sorted(entries.items()):
            body = self.modules[sh][fn]
            if body['bytes']>32:
                return None
            code,locals_ = instructions(self.module_bytes[sh][body['offset']:body['offset']+body['bytes']],
                                        state_constants=True,typed_locals=True,object_abi=True)
            if locals_ or code not in (shape+[(0x0b,)],shape[3:]+shape[:3]+[(0x0b,)]):
                return None
            proofs.append(dict(segmentSha256=sh,functionIndex=fn,sha256=body['sha256'],methodSpecIndex=entry,
                               tableSlot=slot,shadowedForwarders=forwarders))
        if not proofs:
            return None
        name = 'System.Nullable<'+args[0]['name']+'>'
        size = 2 * offset
        proof = dict(typeDefinitionIndex=ti,hasValueOffset=0,valueOffset=offset,bytes=size,
                     constructor=ctor,implementations=proofs)
        return dict(identity='closed:'+name,type=name,storage='struct',typeDefinitionIndex=ti,
                    frameValueBytes=size,payloadBytes=size,nullableFrameLayout=proof)

    def generic_constructor(self, owner,module_sha,key,definition,cargs):
        """A constructor call on a fresh closed generic object whose MethodInfo argument is NULL
        (delegate constructors): bind the definition's .ctor spec implemented by this function."""
        kind,index,_=key
        if kind=='direct':sh,fn=module_sha,index
        else:
            entry=self.functions.get(index)
            if not entry or not entry[0]:return None
            sh,fn=entry[2],entry[0]['functionIndex']
        if not isinstance(definition,int) or not 0<=definition<len(self.md['types']) or not cargs:return None
        self.index_class_instantiations();t=self.md['types'][definition];found=[]
        for cm in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
            if cm['name']!='.ctor' or cm['flags']&0x10:continue
            for c,inst,esh,efn in self.spec_entries.get(cm['index'],()):
                if (esh,efn)!=(sh,fn):continue
                if inst not in self.inst_args:
                    try:self.inst_args[inst]=self.resolver.inst(inst)
                    except ValueError:self.inst_args[inst]=None
                if self.inst_args[inst] is not None and self.shares(self.inst_args[inst],cargs):found.append((cm,c));break
        if len(found)==1:
            cm,c=found[0]
            return self.generic_call(owner,module_sha,key,dict(kind='generic-method',metadataMethodIndex=cm['index'],methodSpecIndex=c,classArguments=cargs,methodArguments=[]))
        return self.delegate_constructor(owner,sh,fn,definition,cargs) or self.adapted_delegate(owner,module_sha,key,definition,cargs)

    def fresh_delegate(self, owner,module_sha,key,definition):
        kind,index,_=key
        if kind=='direct':sh,fn=module_sha,index
        else:
            entry=self.functions.get(index)
            if not entry or not entry[0]:return None
            sh,fn=entry[2],entry[0]['functionIndex']
        return self.delegate_constructor(owner,sh,fn,definition) or self.adapted_delegate(owner,module_sha,key,definition)

    def adapted_delegate(self, owner,module_sha,key,definition,cargs=None):
        # A fresh delegate's runtime constructor can omit only the NULL hidden
        # argument. Preserve all three explicit operands and the fresh receiver.
        adapter=self.call_adapter(module_sha,key)
        if not adapter or adapter['inputSignature']!=dict(params=[0x7f]*3,results=[])or adapter['arguments']!=[dict(parameter=i)for i in range(3)]+[dict(constant=0,wasmType=0x7f)]:return None
        inner=adapter['callee'];target=self.delegate_constructor(owner,inner['segmentSha256'],inner['functionIndex'],definition,cargs)
        return dict(target,callAdapter=adapter)if target else None

    def delegate_signature(self, mi):
        method = self.md['methods'][mi]
        params = [struct.unpack_from('<i',self.raw,self.pstart+(method['parameterStart']+n)*12+8)[0]
                  for n in range(method['parameterCount'])]
        return tuple(type_key(self.resolver.registered_type(i)) for i in [method['returnTypeIndex'], *params])

    def delegate_constructor(self, owner,sh,fn,definition,cargs=None):
        """Delegate constructors are runtime-implemented (no dump RVA). IL invokes only the newobj
        constructor on a fresh object, and a delegate type declares exactly one .ctor(object, IntPtr)."""
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        cb=self.modules.get(sh,{}).get(fn)
        if not cb or cb['typeSignature']!=dict(params=[0x7f]*4,results=[]) or not self.is_delegate(definition):return None
        t=self.md['types'][definition]
        ctors=[m for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if m['name']=='.ctor']
        if len(ctors)!=1 or ctors[0]['parameterCount']!=2 or ctors[0]['flags']&0x10:return None
        cm=ctors[0];vis=cm['flags']&7
        if not (vis==6 or vis in (3,5) and self.assembly_of(definition)==self.assembly_of(owner) or definition==owner):return None
        generic=(cargs,[])if cargs else None
        try:
            ps=[self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+(cm['parameterStart']+n)*12+8)[0],owner,generic=generic)for n in range(2)]
        except (ValueError,struct.error):return None
        if ps[0]['type']!='object' or ps[1]['storage']!='System.IntPtr':return None
        owner_name=csharp_type(self.resolver.name(definition))
        if owner_name is None:return None
        if cargs:
            rendered=[csharp_type(a.get('name',''))for a in cargs]
            if None in rendered:return None
            owner_name+='<'+', '.join(rendered)+'>'
        target=dict(metadataMethodIndex=cm['index'],name='.ctor',owner=owner_name,static=False,parameters=[ps[0],dict(ps[1],storage='method-pointer',identity='method-pointer')],
                    result=dict(identity='void',storage='void',type='void'),receiverTypeIndex=definition,constructor=True,delegateConstructor=True,
                    evidence=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],token=cm['token'],binding='delegate-single-runtime-constructor'))
        # A registered, nongeneric constructor may receive its own new object in the
        # dead MethodInfo register. Prove the register is dead on every original path.
        if not cargs:
            slots = [sl for mi,sl in self.function_methods.get((sh,fn),[]) if mi==cm['index']]
            invoke = [m for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']] if m['name']=='Invoke']
            if len(slots)==1 and len(invoke)==1:
                from .wasm_call_parameters import unused_entry_parameter
                body = self.module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']]
                if unused_entry_parameter(body,3):
                    target['deadDelegateArgument'] = dict(slot=slots[0], invoke=invoke[0]['index'])
        if cargs:target['receiverTypeName']=owner_name
        else:target['receiverIdentity']=self.descriptor(t['byvalTypeIndex'],owner)['identity']
        return target

    def shared_accessor_bodies(self, mi,cargs):
        """Functions for `mi` whose class instantiation shares with cargs (IL2CPP's object-shared form)."""
        pass
        if self.spec_insts is None:
            self.index_class_instantiations();self.spec_insts=defaultdict(set)
            for d,i in self.spec_index:self.spec_insts[d].add(i)
        found=set()
        for i in sorted(self.spec_insts.get(mi,())):
            if i not in self.inst_args:
                try:self.inst_args[i]=self.resolver.inst(i)
                except ValueError:self.inst_args[i]=None
            if self.inst_args[i] is not None and self.shares(self.inst_args[i],cargs):found|=self.spec_index[mi,i]
        return found

    def inlined_generic_read(self, owner,definition,address,offset,op,align,exclude=None):
        # address: the generic instance Il2CppType; its class inst selects the exact method specs.
        try:cargs=self.closed_class_arguments(definition,address)
        except (ValueError,IndexError,KeyError):return None
        found=self.inlined_read(owner,definition,offset,op,align,exclude,cargs)
        if found and isinstance(address,(list,tuple)):
            found=dict(found,inlinedAccessor=dict(found['inlinedAccessor'],closedReceiverArguments=True))
        return found

    def accessor_ancestors(self, ti,cargs):
        # Carry the actual arguments through every original parent declaration:
        # Child : Mid<Node>, Mid<T> : Base<T> must never become Base<object>.
        key=ti,arguments_key(cargs)
        if key in self.ancestor_cache:return self.ancestor_cache[key]
        chain=[];seen=set();current=ti;args=cargs
        try:
            from grea.recovery.code.wasm.generic_declarations import type_parameters
            while current is not None:
                if current in seen or len(chain)>=32 or not 0<=current<len(self.md['types']):raise ValueError('Unproved accessor ancestry')
                t=self.md['types'][current]
                if len(type_parameters(self.raw,t))!=len(args):raise ValueError('Unclosed accessor ancestor')
                seen.add(current);chain.append((current,args))
                parent=t['parentTypeIndex']
                if parent<0:break
                td=self.substitute(self.resolver.registered_type(parent),(args,[]))
                current=(td.get('definition')or td).get('typeDefinitionIndex');args=td.get('arguments',[])
            self.ancestor_cache[key]=chain
        except (ValueError,IndexError,KeyError):self.ancestor_cache[key]=[]
        return self.ancestor_cache[key]

    def method_reference_parameter(self, td):
        if td.get('typeKind')==30:
            opened=self.open_method_argument(td)
            return bool(opened and opened.get('storage')=='reference')
        return False

    def registered_scalar_width(self, td):
        if self.method_reference_parameter(td):
            return 4
        if td.get('typeKind')==17 and (enum:=self.enum_layout(td['typeDefinitionIndex'])):
            return {4:1,5:1,6:2,7:2,8:4,9:4,10:8,11:8}.get(enum['underlyingKind'])

    def closed_reference_layout(self, ti,arguments,owner):
        # Raw generic-definition offsets are reusable only for closed reference
        # arguments. Value instantiations may change layout and remain opaque.
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        from .wasm_generic_facts import closed
        try:
            args=self.closed_class_arguments(ti,arguments,accept=lambda a:closed(a) or self.method_reference_parameter(a))
            key=ti,arguments_key(args),owner
            if key in self.closed_layout_cache:return self.closed_layout_cache[key]
            self.closed_layout_cache[key]={};chain=self.accessor_ancestors(ti,args)
            if not chain or not any(a for _,a in chain):return {}
            layout={};occupied=set();instances=dict(chain)
            for current,cargs in chain:
                if any(not (self.closed_reference(a) or self.method_reference_parameter(a))for a in cargs):return {}
                receiver=csharp_type(self.resolver.name(current)+('<'+', '.join(a['name']for a in cargs)+'>'if cargs else''))
                if receiver is None:return {}
                fields=self.layout_for(current,owner,generic=(cargs,[])if cargs else None)
                inflated = False
                if not fields and cargs and self.md['types'][current]['fieldCount']:
                    from .wasm_shared_constructors import template_layout
                    try:
                        template = template_layout(self.resolver,self.blocks,self.md['types'][current],
                            specialize=lambda ti,td:self.substitute(td,(instances[ti],[])),scalar_width=self.registered_scalar_width)
                    except (ValueError,KeyError,IndexError):
                        template = []
                    if template:
                        offsets = {f['fieldIndex']:f['offset'] for f in template if f['typeIndex']==current}
                        fields = self.compute_layout(current,owner,generic=(cargs,[]),template_offsets=offsets)
                        inflated = True
                for offset,f in fields.items():
                    if offset in occupied:return {}  # no overlapping inherited fields
                    occupied.add(offset);vis=f.get('sourceFieldVisibility')
                    if not self.accessible(vis,current,ti,owner) or not self.method_accessible(vis,current,owner):continue
                    if f.get('sourceFieldReadonly'):f=dict(f,readOnly=True)
                    proof=dict(receiverDefinitionIndex=ti,declaringTypeIndex=current,metadataFieldIndex=f['metadataFieldIndex'],offset=offset,classArguments=[a['name']for a in cargs],receiverAncestry=[dict(typeDefinitionIndex=d,classArguments=[a['name']for a in aa])for d,aa in chain])
                    if inflated:proof['naturalTemplateLayout']=True
                    if f['storage']=='reference':f=self.decorate(f,owner)
                    member=dict(f,closedGenericField=proof,fieldReceiverType=receiver)
                    if (current!=ti and not self.within(owner,current) and
                            (vis in (2,4) or vis==5 and self.assembly_of(owner)!=self.assembly_of(current))):
                        # C# permits protected access only through the accessing class or its descendants.
                        # Check for name hiding before preserving the actual receiver or using its base.
                        between = [ancestor for ancestor,_ in chain[:next(n for n,(ancestor,_) in enumerate(chain) if ancestor==current)]]
                        name = re.compile(r'(?<![\w@])@?'+re.escape(f['target'])+r'(?!\w)')
                        clear = [i in self.blocks and not name.search(self.blocks[i]) for i in between]
                        member['protectedQualifier'] = dict(receiver=all(clear),base=ti==owner and all(clear[1:]))
                    layout[offset]=member
            self.closed_layout_cache[key]=layout
            return layout
        except (ValueError,IndexError,KeyError):return {}

    def closed_accessor_bodies(self, mi,cargs):
        key=mi,arguments_key(cargs)
        if key not in self.closed_accessor_cache:
            shared=self.shared_accessor_bodies(mi,cargs);exact=set()
            for inst in self.spec_insts.get(mi,()):
                args=self.inst_args.get(inst)
                if args is not None and arguments_key(args)==arguments_key(cargs):exact|=self.generic_accessor_bodies(mi,inst)
            self.closed_accessor_cache[key]=exact or shared
        return self.closed_accessor_cache[key]

    def nullable_boolean_store(self, owner, receiver, offset, address):
        usage = self.resolver.usage(address)
        if (usage.get('kind') != 'generic-method' or usage.get('name') != '.ctor' or usage.get('methodArguments')
                or len(usage['classArguments']) != 1 or usage['classArguments'][0]['typeKind'] != 2):
            return None
        ctor = self.md['methods'][usage['metadataMethodIndex']]
        definition = ctor['declaringType']
        if (self.resolver.name(definition) != 'System.Nullable`1' or self.assembly_of(definition) not in ('mscorlib.dll','System.Private.CoreLib.dll')
                or ctor['flags'] & 0x17 != 6 or ctor['parameterCount'] != 1):
            return None
        slot = self.generic_slots.get(usage['methodSpecIndex'])
        body, data, sh = self.functions.get(slot, (None,None,None))
        if not body or body['bytes'] > 64 or body['typeSignature'] != dict(params=[127]*3, results=[]):
            return None
        from .wasm_record_structures import instructions
        code, locals_ = instructions(data[body['offset']:body['offset']+body['bytes']], object_abi=True, typed_locals=True)
        if code[-2:] == [(0x0f,), (0x0b,)]:
            code = code[:-2]+[(0x0b,)]
        if locals_ or code != [(0x20,0),(0x41,1),(0x3a,0,0),(0x20,0),(0x20,1),(0x3a,0,1),(0x0b,)]:
            return None
        field = self.reference_layout(receiver, owner).get(offset)
        if (not field or field.get('storage') != 'nullable-bool' or field.get('genericDefinitionIndex') != definition
                or field.get('sourceFieldReadonly') or field.get('sourceExplicitLayout') or field.get('targetApiAdapter')):
            return None
        return dict(target=field['target'], metadataFieldIndex=field['metadataFieldIndex'], constructor=ctor['index'],
                    methodSpecIndex=usage['methodSpecIndex'], tableSlot=slot, segmentSha256=sh,
                    functionIndex=body['functionIndex'], sha256=body['sha256'])

    def wide_nullable_field(self, owner, receiver, offset, address, store):
        slots = self.instance_slots(receiver)
        entries = slots.get(offset, ())
        if len(entries) != 1 or entries[0][0] != receiver or any(offset < at < offset+16 for at in slots):
            return None
        _, fi = entries[0]
        field = self.md['fields'][fi]
        ri = field['typeIndex']
        attrs = self.image.word(self.image.word(self.type_table+4*ri)+4)
        if (attrs & 0x20 or (attrs & 7 != 6 and receiver != owner) or fi in self.target_fields
                or receiver not in self.blocks or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', field['name'])):
            return None
        bound = self.nullable_frame_parameter(ri)
        usage = self.resolver.usage(address)
        if not bound or usage.get('kind') != 'generic-method' or usage.get('methodArguments'):
            return None
        proof = bound['nullableFrameLayout']
        argument, = self.resolver.registered_type(ri)['arguments']
        values = {10: 'long', 11: 'ulong', 13: 'double'}
        if (usage.get('metadataMethodIndex') != proof['constructor']
                or arguments_key(usage['classArguments']) != arguments_key([argument])
                or store != (0x39 if argument['typeKind'] == 13 else 0x37)):
            return None
        return dict(target=field['name'], metadataFieldIndex=fi, value=values[argument['typeKind']],
                    methodSpecIndex=usage['methodSpecIndex'], **proof)

    def copy_slots_above_generic_base(self, ti, offset):
        """Prove the copied field is above a closed generic base's registered template."""
        from .wasm_shared_constructors import template_layout
        chain = self.accessor_ancestors(ti, [])
        generic = next(((base, args) for base, args in chain if args), None)
        if not generic:
            return {}, None
        base, args = generic
        instances = dict(chain)
        if any(not self.closed_reference(arg) for entry in instances.values() for arg in entry):
            return {}, None
        try:
            layout = template_layout(self.resolver, self.blocks, self.md['types'][base],
                                     specialize=lambda owner, field: self.substitute(field, (instances[owner], [])),
                                     scalar_width=self.registered_scalar_width)
        except (ValueError, IndexError, KeyError):
            return {}, None
        end = max((field['offset'] + field['width'] for field in layout), default=None)
        if end is None or offset < end:
            return {}, None
        # The registered offsets of the non-generic part identify the exact
        # field. The instantiated base layout only bounds the inherited bytes.
        return self.instance_slots(ti, stop_at=base), dict(typeDefinitionIndex=base, end=end,
                                                          classArguments=[arg['name'] for arg in args])

    def copy_member(self, ti,offset,size,write,lexical_owner=None):
        from .wasm_value_abi import member_copy_call
        if ti not in self.blocks or self.value_type_definition(ti) or not 0<size<=256:
            return None
        t=self.md['types'][ti]
        if t['genericContainerIndex']>=0 or offset < 8 or offset+size > self.payload_size(ti)+8:
            return None
        slots=self.instance_slots(ti)
        base_layout = None
        if not slots and t.get('parentTypeIndex', -1) >= 0:
            slots, base_layout = self.copy_slots_above_generic_base(ti, offset)
        entries=slots.get(offset,())
        if (len(entries)!=1 or entries[0][0]!=ti
                or any(offset<at<offset+size for at in slots)):
            return None
        field=self.layout_for(ti,ti).get(offset)
        if (not field or field['metadataFieldIndex']!=entries[0][1] or field['storage']!='struct'
                or field['metadataFieldIndex'] in self.target_fields or write and field.get('sourceFieldReadonly')):
            return None
        vt=field.get('typeDefinitionIndex')
        if vt is None or self.md['types'][vt]['genericContainerIndex']>=0 or self.md['types'][vt]['flags']&0x10 or self.payload_size(vt)!=size:
            return None
        result=dict(valueTypeIndex=vt,sourceFieldIndex=field['metadataFieldIndex'],offset=offset)
        if base_layout:
            result['genericBaseLayout']=base_layout
        if field['sourceFieldVisibility']==6 or lexical_owner==ti:
            return dict(result,target=field['target'])
        rvas=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if len(rvas)!=t['methodCount']:
            return None
        matches=[]
        kind='set' if write else 'get'
        for m,slot in zip(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']],rvas):
            if (slot=='-1' or not m['name'].startswith(kind+'_') or m['flags']&0x17!=6 or m['index'] in self.adapted_methods
                    or m['genericContainerIndex']>=0 or m['parameterCount']!=int(write)
                    or m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100)):
                continue
            params=[]
            if write:
                pi=m['parameterStart']
                if pi<0 or (pi+1)*12>self.psize or self.descriptor(m['returnTypeIndex'],ti)['storage']!='void':
                    continue
                param=self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+12*pi+8)[0],ti,by_ref=True)
                if param.get('byRef') or param['identity']!=field['identity']:
                    continue
                params=[dict(param,name='value')]
            elif self.definition_of(m['returnTypeIndex'])!=vt:
                continue
            prop=self.property_of(m,m['index'],params)
            body,data,sh=self.functions.get(int(slot,16),(None,None,None))
            if (not prop or prop['propertyKind']!=kind or not body or body['bytes']>96
                    or body['typeSignature']!=dict(params=[0x7f]*3,results=[])):
                continue
            call=member_copy_call(data[body['offset']:body['offset']+body['bytes']],offset,size,write=write)
            helper=self.member_copy_helper(sh,call,offset if write else 0,0 if write else offset,size) if call else None
            if helper:
                matches.append(dict(result,target=prop['propertyName'],metadataMethodIndex=m['index'],
                                    propertyToken=prop['propertyToken'],segmentSha256=sh,functionIndex=body['functionIndex'],
                                    sha256=body['sha256'],copyHelper=helper))
        return matches[0] if len(matches)==1 else None

    def whole_member_transfer(self, sh,key,dest_type,dst,source_type,src,size,owner=None):
        if size>256 or size<=0 or src is not None and dst!=src and abs(dst-src)<size:
            return None
        if src is None and dst+size > self.payload_size(dest_type)+8:
            return None
        target=self.copy_member(dest_type,dst,size,True,owner if src is None else None)
        if not target:
            return None
        if src is None:
            if size<=8:
                return None
            source=dict(valueTypeIndex=source_type,byValueParameter=True)
        else:
            source=self.copy_member(source_type,src,size,False)
        if not source or target['valueTypeIndex']!=source['valueTypeIndex']:
            return None
        helper=self.member_copy_helper(sh,key,dst,src or 0,size)
        if helper:
            return dict(source=source,destination=target,helper=helper,bytes=size)

    def member_to_frame(self, owner,sh,key,dst,source_type,src,size):
        if key is None and src is None:
            return None
        if src is None:
            record = self.md['types'][source_type]
            if (not self.value_type_definition(source_type) or record['genericContainerIndex'] >= 0
                    or record['flags'] & 0x18 != 0x08 or not 8 < size <= 256
                    or size % 4 or self.payload_size(source_type) != size):
                return None
            source = dict(valueTypeIndex=source_type, byValueParameter=True)
        else:
            if src+size > self.payload_size(source_type)+8:
                return None
            source = self.copy_member(source_type,src,size,False,owner)
        if not source:
            return None
        proof = dict(source=source,bytes=size)
        if key is not None:
            helper = self.member_copy_helper(sh,key,dst,src or 0,size)
            if not helper:
                return None
            proof['helper'] = helper
        ti = source['valueTypeIndex']
        value = self.descriptor(self.md['types'][ti]['byvalTypeIndex'],owner)
        if key is not None and key[0]=='indirect':
            proof.update(tableSlot=key[1],typeIndex=key[2],callerSegmentSha256=sh)
        return dict(value,frameValueBytes=size),proof

    def packed_field_accessor(self, owner,ti,offset,op,align,write=False,*,unboxed=False):
        """Prove an original property copies every byte of its private value field."""
        if ti not in self.blocks or self.value_type_definition(ti)!=unboxed or self.md['types'][ti]['genericContainerIndex']>=0:
            return None
        slots=self.instance_slots(ti)
        if unboxed:
            slots = {at-8:entries for at,entries in slots.items()}
        start=max((at for at in slots if at<=offset),default=None)
        entries=slots.get(start,())
        if len(entries)!=1 or entries[0][0]!=ti:
            return None
        layout=self.layout_for(ti,ti,unboxed=unboxed)
        field=layout.get(start)
        if (not field or field['metadataFieldIndex']!=entries[0][1] or field['storage']!='struct'
                or field['sourceFieldVisibility']==6 or field['metadataFieldIndex'] in self.target_fields):
            return None
        value_type=field.get('typeDefinitionIndex')
        if value_type is None or self.md['types'][value_type]['flags']&0x18!=8:
            return None
        if not unboxed and not write:
            fixed=self.word_struct_component(owner,ti,field,start,offset,op,align,value_type)
            if fixed is not None:
                return fixed
        components=self.decorate(field,owner).get('components',{})
        size=self.payload_size(value_type)
        if (size not in (8,12,16) or sorted(components)!=list(range(0,size,4))
                or any(f['storage']!='float' or f['sourceFieldVisibility']!=6 or f.get('sourceExplicitLayout')
                       for f in components.values())):
            return None
        component=components.get(offset-start)
        if write:
            if size!=8 or offset!=start or field['sourceFieldReadonly'] or any(
                    f.get('getter') or f.get('targetApiAdapter') or f.get('sourceFieldReadonly') for f in components.values()):
                return None
        elif not component or (op,align)!=MEMORY[component['storage']][:2]:
            return None
        t=self.md['types'][ti]
        rvas=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if len(rvas)!=t['methodCount']:return None
        matches=[]
        for m,slot in zip(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']],rvas):
            kind='set' if write else 'get'
            if (slot=='-1' or not m['name'].startswith(kind+'_') or m['parameterCount']!=int(write)
                    or m['genericContainerIndex']>=0 or m['flags']&0x17!=6
                    or m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100)):
                continue
            params=[]
            if write:
                pi=m['parameterStart']
                if pi<0 or (pi+1)*12>self.psize or self.descriptor(m['returnTypeIndex'],owner)['storage']!='void':
                    continue
                param=self.descriptor(struct.unpack_from('<i',self.raw,self.pstart+12*pi+8)[0],owner,by_ref=True)
                if param.get('byRef') or param['identity']!=field['identity']:
                    continue
                params=[dict(param,name='value')]
            elif self.definition_of(m['returnTypeIndex'])!=value_type:
                continue
            prop=self.property_of(m,m['index'],params)
            body,data,sha=self.functions.get(int(slot,16),(None,None,None))
            if (not prop or prop['propertyKind']!=kind or not body or body['bytes']>144
                    or body['typeSignature']!=dict(params=[0x7f]*3,results=[])):
                continue
            try:
                copy=struct_accessor(data[body['offset']:body['offset']+body['bytes']],{start:field},params,
                                     'void' if write else field['identity'],payload_words=size//4)
            except (ValueError,IndexError):
                continue
            if copy['fields']!=[start]:continue
            proof=dict(metadataMethodIndex=m['index'],segmentSha256=sha,functionIndex=body['functionIndex'],
                       sha256=body['sha256'],sourceFieldIndex=field['metadataFieldIndex'],valueTypeIndex=value_type,
                       componentFieldIndex=component['metadataFieldIndex'],componentOffset=offset-start)
            if write:
                matches.append(dict(type=field['type'],components=components,property=prop['propertyName'],
                                    evidence=dict(proof,propertyToken=prop['propertyToken'])))
            else:
                matches.append(dict(component,target=prop['propertyName']+'.@'+component['target'],inlinedAccessor=proof))
        return matches[0] if len(matches)==1 else None

    def word_struct_component(self, owner,ti,field,start,offset,op,align,value_type):
        """`recv.Prop.@x.@raw` for an inlined getter of a private value field made of 8-byte words.

        Fixed-point records (a struct with one public long, such as `FP`) and structs of
        them (`TSVector`) are copied by their getters as whole i64 words. When exactly one
        accessible parameterless getter returning the field's value type proves that copy,
        an i64 read of one word is that component of the property's value.
        """
        if (op,align)!=(0x29,3):
            return None
        size=self.payload_size(value_type)
        if size not in (8,16,24,32):
            return None
        inner=self.layout_for(value_type,owner,unboxed=True)
        if sorted(inner)!=list(range(0,size,8)):
            return None
        def word(member):
            if member.get('sourceFieldVisibility')!=6 or member.get('sourceExplicitLayout'):
                return None
            if member['storage'] in ('long','ulong'):
                return member,[member['target']]
            record=member.get('typeDefinitionIndex')
            if member['storage']!='struct' or record is None or self.payload_size(record)!=8:
                return None
            raw=self.layout_for(record,owner,unboxed=True)
            only=raw.get(0)
            if (set(raw)!={0} or not only or only['storage'] not in ('long','ulong')
                    or only.get('sourceFieldVisibility')!=6 or only.get('sourceExplicitLayout')):
                return None
            return only,[member['target'],only['target']]
        words={at:word(member) for at,member in inner.items()}
        if any(w is None for w in words.values()) or offset-start not in words:
            return None
        component,path=words[offset-start]
        from grea.recovery.code.wasm.wasm_state_methods import word_copy_getter
        t=self.md['types'][ti]
        rvas=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ti])
        if len(rvas)!=t['methodCount']:return None
        matches=[]
        for m,slot in zip(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']],rvas):
            if (slot=='-1' or not m['name'].startswith('get_') or m['parameterCount']
                    or m['genericContainerIndex']>=0 or m['flags']&0x17!=6
                    or m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100)
                    or self.definition_of(m['returnTypeIndex'])!=value_type):
                continue
            prop=self.property_of(m,m['index'],[])
            body,data,sha=self.functions.get(int(slot,16),(None,None,None))
            if (not prop or prop['propertyKind']!='get' or not body or body['bytes']>256
                    or body['typeSignature']!=dict(params=[0x7f]*3,results=[])):
                continue
            try:
                if word_copy_getter(data[body['offset']:body['offset']+body['bytes']],size)!=start:
                    continue
            except (ValueError,IndexError):
                continue
            proof=dict(metadataMethodIndex=m['index'],segmentSha256=sha,functionIndex=body['functionIndex'],
                       sha256=body['sha256'],sourceFieldIndex=field['metadataFieldIndex'],valueTypeIndex=value_type,
                       componentFieldIndex=component['metadataFieldIndex'],componentOffset=offset-start,accessorShape='word-struct-getter')
            matches.append(dict(component,target=prop['propertyName']+''.join('.@'+p for p in path),inlinedAccessor=proof))
        return matches[0] if len(matches)==1 else None

    def unhidden_getter(self, chain, method, property_name):
        """An instance property must bind to the proved getter on the actual receiver."""
        if method['flags'] & 0x50 or method['index'] in self.adapted_methods:
            return False
        member = re.compile(r'(?<!\w)' + re.escape(property_name) + r'(?!\w)')
        for ancestor, _ in chain:
            if ancestor == method['declaringType']:
                return True
            if ancestor not in self.blocks or member.search(self.blocks[ancestor]):
                return False
        return False

    def folded_field_getter(self, matches, chain):
        """Choose a source property alias only when the same native function supplies every alias."""
        identities = {(m['declaringType'], m['returnTypeIndex'], sh, cb['functionIndex'], cb['sha256'])
                      for m,cb,sh,_ in matches}
        if len(identities) != 1 or any(args for _,_,_,args in matches):
            return None
        # Prefer a property whose original declaration is available without an Obsolete attribute.
        available = []
        for m, _, _, _ in matches:
            prop = self.property_of(m, m['index'], [])
            if (m['flags'] & 7 != 6 or not prop or prop['propertyKind'] != 'get'
                    or not self.unhidden_getter(chain,m,prop['propertyName'])):
                return None
            block = self.blocks[m['declaringType']].partition('// Properties')[2].partition('// Methods')[0]
            declarations = re.findall(r'^((?:[^\S\n]*\[[^\n]*\]\n)*)[^\S\n]*public [^\n]+ '
                                      + re.escape(prop['propertyName']) + r'\s*\{\s*get;', block, re.M)
            if len(declarations) != 1:
                return None
            if not re.search(r'\bObsolete(?:Attribute)?\b', declarations[0]):
                available.append(m['index'])
        return min(available) if available else None

    def scalar_field_getter(self, chain, method, target, ret, offset):
        """An i64-returning getter can expose a whole one-word value record."""
        payload = ret.get('scalarAbiField')
        ti = ret.get('typeDefinitionIndex')
        declaring = method['declaringType']
        if (not payload or ti is None or self.payload_size(ti) != 8
                or self.md['types'][ti]['flags'] & 0x18 != 8
                or method['flags'] & 7 not in (3, 6)  # internal access was checked by inlined_read
                or not self.unhidden_getter(chain,method,target)):
            return None
        field = self.layout_for(declaring,declaring).get(offset)
        if (not field or field['storage'] != 'struct' or field['typeDefinitionIndex'] != ti
                or field.get('sourceExplicitLayout') or field['metadataFieldIndex'] in self.target_fields):
            return None
        return dict(payload, target=target+'.@'+payload['target']), dict(
            accessorShape='scalar-value-getter', sourceFieldIndex=field['metadataFieldIndex'],
            valueTypeIndex=ti, componentFieldIndex=payload['metadataFieldIndex'], sourceOffset=offset)

    def inlined_read(self, owner,ti,offset,op,align,exclude=None,cargs=()):
        """Recover an inline read from the bound body of an accessible instance accessor."""
        key=owner,ti,arguments_key(cargs),offset,op,align
        if key in self.read_cache:
            found=self.read_cache[key]
            # The method being recovered is never its own inlined accessor.
            return None if found and found['inlinedAccessor']['metadataMethodIndex']==exclude else found
        self.read_cache[key]=None
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        matches=[];chain=self.accessor_ancestors(ti,cargs)
        for current,args in chain:
            t=self.md['types'][current]
            if current not in self.blocks:continue
            slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[current])
            for n,m in enumerate(self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                if m['flags']&0x10 or m['parameterCount'] or m['genericContainerIndex']>=0 or m['name'].startswith('.'):continue
                if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                if args:
                    bodies=self.closed_accessor_bodies(m['index'],args)
                    if len(bodies)!=1:continue
                    sh,fn=next(iter(bodies));cb=self.modules.get(sh,{}).get(fn);data=self.module_bytes[sh]
                else:
                    if n>=len(slots) or slots[n]=='-1':continue
                    cb,data,sh=self.functions.get(int(slots[n],16),(None,None,None))
                if not cb or cb['bytes']>32 or cb['typeSignature']['params']!=[0x7f,0x7f]:continue
                try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                except (ValueError,IndexError):continue
                load = [(0x20,0),(op,align,offset)]
                if code in (load+[(0x0b,)], load+[(0x0f,),(0x0b,)]):matches.append((m,cb,sh,args))
        if not matches and not cargs:
            found=self.packed_field_accessor(owner,ti,offset,op,align)
            self.read_cache[key]=found
            return None if found and found['inlinedAccessor']['metadataMethodIndex']==exclude else found
        if len({m['name']for m,_,_,_ in matches})==1:matches=matches[:1]   # hiding: most derived first
        aliases = None
        if len(matches)>1:
            chosen = self.folded_field_getter(matches,chain)
            if chosen is None:return None
            aliases = sorted(m['index'] for m,_,_,_ in matches)
            matches = [row for row in matches if row[0]['index'] == chosen]
        if len(matches)!=1:return None
        cm,cb,sh,args=matches[0];declaring=cm['declaringType']
        if not self.method_accessible(cm['flags']&7,declaring,owner):return None
        if not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):return None
        try:ret=self.decorate(self.descriptor(cm['returnTypeIndex'],owner,generic=(args,[])if args else None),owner)
        except ValueError:return None
        if cm['name'].startswith('get_'):
            prop=self.property_of(cm,cm['index'],[])
            if prop is None or prop.get('propertyKind')!='get':return None
            target=prop['propertyName']
        else:target=cm['name']+'()'
        proof=dict(metadataMethodIndex=cm['index'],segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])
        if aliases:
            proof['equivalentGetterMethods'] = aliases
        if (ret['storage']=='struct' and (op,align)==(0x29,3) and not args
                and cm['name'].startswith('get_') and cb['typeSignature']['results']==[0x7e]):
            scalar_read = self.scalar_field_getter(chain,cm,target,ret,offset)
            if scalar_read:
                ret, scalar_proof = scalar_read
                target = ret['target']
                proof.update(scalar_proof)
        memory=MEMORY.get(ret['storage'])
        if not memory or (memory[0],memory[1])!=(op,align) or ret.get('components'):return None
        if cb['typeSignature']['results']!=[wasm_type(ret)]:return None
        if args:proof['genericClassArguments']=[a['name']for a in args]
        if any(a for _,a in chain):
            proof['receiverAncestry']=[dict(typeDefinitionIndex=d,classArguments=[a['name']for a in aa])for d,aa in chain[:next(n for n,(d,_)in enumerate(chain)if d==declaring)+1]]
        self.read_cache[key]=dict(ret,target=target,inlinedAccessor=proof)
        return None if cm['index']==exclude else self.read_cache[key]

    def static_table_words(self, address,count):
        if any(start<=address and address+4*count<=start+len(data) for start,data in self.image.ranges):
            try:return self.image.words(address,count)
            except ValueError:return None
        return None

    def closed_switch_stores(self):
        from .wasm_sparse_switches import closed_memory_stores
        return closed_memory_stores(self.image,self.modules,self.module_bytes)

    def sparse_table_words(self, address,count):
        from .wasm_sparse_switches import lookup, numeric_registration_bytes
        words=self.static_table_words(address,count)
        if words is not None:return words
        scalar=numeric_registration_bytes(self.image,self.registration,self.type_count,self.type_table,len(self.md['types']))
        return lookup(self.image,self.modules,self.module_bytes,address,count,scalar,stores=self.closed_switch_stores)

    def initial_table(self, address,count):
        from .wasm_sparse_switches import initial_lookup, numeric_registration_bytes
        scalar=numeric_registration_bytes(self.image,self.registration,self.type_count,self.type_table,len(self.md['types']))
        observed=initial_lookup(self.image,self.modules,self.module_bytes,address,count,scalar)
        if observed:
            return {**observed['source'],'words':observed['words']}

    def registered_table_readers(self, address,count):
        from .wasm_lookup_tables import terminal_reader
        from .wasm_shared_events import effective_entries

        initial=self.initial_table(address,count)
        if not initial:
            return ()
        readers=[]
        for witness in initial['boundedReaders']:
            segment,fn=(witness[k] for k in ('segmentSha256','functionIndex'))
            candidates=self.function_methods.get((segment,fn),())
            if not candidates:
                continue
            entry=self.modules[segment][fn]
            data=self.module_bytes[segment]
            start=entry['offset']
            contract=terminal_reader(data[start:start+entry['bytes']],entry['typeSignature'],address,count)
            if not contract:
                continue
            # A declaration-backed terminal reader names the exact load even
            # when the runtime could write that memory through another alias.
            for index,slot in candidates:
                if self.slot_methods[slot]!=[index]:
                    continue
                sources=[(index,slot,holder,table[slot]) for holder,table in self.segment_slots.items() if slot in table]
                try:
                    shadows=effective_entries(sources,{index:slot},self.functions,self.modules,self.module_bytes,self.declared_types,
                                              self.imports,self.binding_imports,abi=entry['typeSignature'])[index,slot,segment,fn]
                except (ValueError,KeyError):
                    continue
                readers.append((index,segment,fn,dict(contract,shadowedReaders=shadows)))
        return tuple(readers)

    def lookup_call(self, owner,caller,address,count):
        initial=self.initial_table(address,count)
        if not initial:
            return None
        readers=self.registered_table_readers(address,count)
        # Report the initialization and the independent proof still required
        # before the literal values can be baked into a method body.
        summary={key:value for key,value in initial.items() if key!='boundedReaders'}
        summary['boundedReaderCount']=len(initial['boundedReaders'])
        self.lookup_attempts.setdefault(caller,{})[address,count]=dict(
            address=address,entries=count,initial=summary,
            runtimeWrites='unproved',registeredReaders=sorted({row[0] for row in readers}))
        if len(readers)!=1:
            return None
        index,segment,fn,contract=readers[0]
        if index==caller or index in self.adapted_methods:
            return None  # The original reader must never lower to a call to itself.
        declaration=self.md['methods'][index]
        declaring=declaration['declaringType']
        t=self.md['types'][declaring]
        if any(m['name']=='.cctor' for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
            return None
        direct=('direct',fn,0)
        target=self.source_call(owner,segment,direct,True)
        forwarder=self.assembly_of(declaring)!=self.assembly_of(owner) and (not target or t['flags']&7!=1)
        if forwarder:
            if (declaring not in self.receiver_owners or t['declaringIl2CppTypeIndex']>=0
                    or declaration['flags']&7 not in (3,5,6)):
                return None
            target=self.source_call(declaring,segment,direct,True)
        if not target or target.get('metadataMethodIndex')!=index or not target.get('static') or len(target['parameters'])!=1:
            return None
        # An arbitrary table word must survive the managed result conversion.
        def word_value(desc):
            return not desc.get('byRef') and (
                desc['storage'] in ('int','uint') or desc['storage']=='enum' and desc.get('enumUnderlying') in ('int','uint'))
        if not all(word_value(desc) for desc in (*target['parameters'],target['result'])):
            return None
        proof=dict(target['evidence'],binding='bounded-table-reader',table=contract,initialImage=summary)
        if forwarder:
            from .wasm_receiver_bodies import lookup_reader_forwarder
            bridge=lookup_reader_forwarder(target,declaring,self.assembly_of(declaring))
            if not bridge or bridge['qualifiedName'] in self.md['qualifiedNames']:
                return None
            return dict(target,evidence=proof,lookupReaderForwarder=bridge)
        return dict(target,evidence=proof)

    def inlined_effects(self, owner,definition,address,exclude=None):
        """Parameterless instance methods of a closed generic receiver whose one registered body is
        straight-line code over `this`, each with the summary of what it stores and returns."""
        from grea.recovery.code.wasm.wasm_inlined_effects import method_effect
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        try:effect_arguments=self.closed_class_arguments(definition,address)
        except (ValueError,IndexError,KeyError):return []
        key=owner,definition,arguments_key(effect_arguments)
        if key not in self.effect_cache:
            summaries=[];nearer=set()
            for current,args in self.accessor_ancestors(definition,effect_arguments):
                t=self.md['types'][current];declared=self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[current])if current in self.blocks else []
                for n,m in enumerate(declared):
                    # A member of the same name declared nearer the receiver type is the one C# would bind.
                    if m['name']in nearer or m['flags']&0x10 or m['parameterCount'] or m['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if not self.method_accessible(m['flags']&7,current,owner):continue
                    if args:
                        bodies=self.closed_accessor_bodies(m['index'],args)
                        if len(bodies)!=1:continue
                        sh,fn=next(iter(bodies));cb=self.modules.get(sh,{}).get(fn);data=self.module_bytes[sh]
                    else:
                        if n>=len(slots) or slots[n]=='-1':continue
                        cb,data,sh=self.functions.get(int(slots[n],16),(None,None,None))
                    if not cb or cb['bytes']>96 or cb['typeSignature']['params']!=[0x7f,0x7f]:continue
                    try:code,extra_locals=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    effect=method_effect(code)
                    if effect is None:continue
                    try:ret=self.decorate(self.descriptor(m['returnTypeIndex'],owner,generic=(args,[])if args else None),owner)
                    except ValueError:continue
                    if ret['identity']=='void':
                        if cb['typeSignature']['results'] or effect['result']is not None:continue
                    else:
                        result_abi=0x7d if ret['storage']=='float'else 0x7c if ret['storage']=='double'else 0x7e if ret['storage']in ('long','ulong')else 0x7f
                        if ret['storage']not in MEMORY or ret.get('components') or cb['typeSignature']['results']!=[result_abi] or effect['result']is None:continue
                    proof=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],declaringTypeIndex=current)
                    if args:proof['genericClassArguments']=[a['name']for a in args]
                    target=dict(metadataMethodIndex=m['index'],name=m['name'],static=False,parameters=[],result=ret,evidence=proof,receiverTypeIndex=current)
                    if m['flags']&0x800 and m['name'].startswith('get_'):
                        prop=self.property_of(m,m['index'],[])
                        if prop is None or prop.get('propertyKind')!='get':continue
                        target.update(prop)
                    summaries.append((effect,target))
                nearer|={m['name']for m in declared}
            self.effect_cache[key]=summaries
        return [(effect,target)for effect,target in self.effect_cache[key]if target['metadataMethodIndex']!=exclude]
