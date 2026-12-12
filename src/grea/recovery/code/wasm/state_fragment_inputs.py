"""Steps of prepare() that read the pinned inputs and bind owners, slots, runtime helpers, exceptions and the code registration.

Mixin of ``state_fragments._Prepare``; its methods share the state of one call.
"""

import re
import struct
from collections import defaultdict
from functools import lru_cache

from grea.kernel.io import safe
from grea.recovery.code.wasm.iterator_owners import is_iterator_name
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, function_table, pinned, source_declarations
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29, _scan_wasm
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
from grea.recovery.code.wasm.wasm_state_methods import scalar


class InputSteps:
    def load_inputs(self):
        """Pinned metadata, dump and data segments; registration tables, resolver, source declarations and target
        API."""
        args, spec = self.args, self.spec
        self.manifest=safe(args.manifest)
        if ('methods' in spec) == ('unityEventCalls' in spec):
            raise ValueError('Select methods with either method indices or a pinned unityEventCalls inventory')
        if safe(self.manifest.parent/spec['metadata']['path']).stat().st_size > 128*1024**2 or safe(self.manifest.parent/spec['dump']['path']).stat().st_size > 128*1024**2:
            raise ValueError('State metadata or dump exceeds budget')
        self.raw=pinned(safe(self.manifest.parent/spec['metadata']['path']),spec['metadata']['sha256']);self.md=_metadata_v29(self.raw)
        if 'methods' in spec:
            self.ids=spec['methods']
            if not isinstance(self.ids,list)or not 1<=len(self.ids)<=1024 or any(type(i)is not int or i<0 for i in self.ids)or len(set(self.ids))!=len(self.ids):raise ValueError('Distinct bounded state method selections required')
            if any(i>=len(self.md['methods'])for i in self.ids):raise ValueError('State method index outside source metadata')
        self.image=DataImage();self.modules={};self.module_bytes={};self.segment_slots={};self.functions={};segments=spec['segments'];self.imports={};self.binding_imports={}
        self.declared_types={}
        if not 1<=len(segments)<=8 or sum(safe(self.manifest.parent/r['path']).stat().st_size for r in segments)>256*1024**2:raise ValueError('State source segment budget exceeded')
        for r in segments:
            path=safe(self.manifest.parent/r['path'])
            if path.stat().st_size>128*1024**2:raise ValueError('State source segment too large')
            data=pinned(path,r['sha256']);self.image.add(data);self.imports[r['sha256']]={}
            self.binding_imports[r['sha256']]=dict(tables=[],globals=[])
            self.declared_types[r['sha256']]={}
            bodies,_,_=_scan_wasm(data,function_imports=self.imports[r['sha256']],binding_imports=self.binding_imports[r['sha256']],
                                 type_signatures=self.declared_types[r['sha256']])
            self.modules[r['sha256']]={x['functionIndex']:x for x in bodies};self.module_bytes[r['sha256']]=data
            self.segment_slots[r['sha256']]=function_table(data)
            for slot,index in self.segment_slots[r['sha256']].items():
                self.functions[slot]=(self.modules[r['sha256']].get(index),data,r['sha256'])
        from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
        enable_initial_memory(self.image,self.manifest.parent,spec)
        self.registration=spec['metadataRegistrationAddress'];self.resolver=Resolver(self.image,self.md,self.registration,self.raw,cache_types=True)
        self.event_selection=None
        if 'unityEventCalls' in spec:
            from grea.recovery.code.wasm.unity_event_methods import select
            self.ids,self.event_selection=select(self.manifest.parent,spec['unityEventCalls'],self.raw,self.md,self.resolver)
        self.bindings=spec.get('stateBindings',[])
        if not isinstance(self.bindings,list)or len(self.bindings)>1024 or len({r['metadataMethodIndex']for r in self.bindings})!=len(self.bindings):raise ValueError('Distinct bounded state bindings required')
        if any(r['metadataMethodIndex']not in self.ids for r in self.bindings):raise ValueError('Binding is outside selected methods')
        self.owners={self.md['methods'][i]['declaringType']for i in self.ids}
        self.field_owners=self.receiver_owners
        if self.receiver_owners is None:
            integrations=spec.get('integrationSources',[])
            self.receiver_owners=({v.get('typeIndex') for v in integrations if isinstance(v,dict)} if isinstance(integrations,list)
                             and integrations else range(len(self.md['types'])))
            # A standalone method cannot attach a ref-returning member to a foreign type.
            self.field_owners=self.receiver_owners if integrations else frozenset()
        self.nested=spec.get('nestedStateTypes',[])
        if not isinstance(self.nested,list) or len(self.nested)>64 or any(type(i)is not int or not 0<=i<len(self.md['types'])for i in self.nested) or len(set(self.nested))!=len(self.nested):raise ValueError('Distinct bounded nested state types required')
        self.dump=decode_dump(pinned(safe(self.manifest.parent/spec['dump']['path']),spec['dump']['sha256']))
        self.decl,_=source_declarations(self.md,self.dump,spec,self.owners|set(self.nested))
        self.blocks={int(m[1]):block for block in re.split(r'^// Namespace: ',self.dump,flags=re.M)[1:]if(m:=re.search(r'// TypeDefIndex: (\d+)$',block,re.M))}
        from grea.recovery.code.wasm.target_api import load as load_target_api
        self.target_api,self.target_fields=load_target_api(spec,self.manifest.parent,self.raw,self.md,self.resolver)
        self.adapted_methods={r['metadataMethodIndex'] for r in spec.get('targetApiBindings',{}).get('methods',[])}
        from grea.recovery.code.wasm.target_api import unavailable as load_unavailable
        self.target_unavailable=load_unavailable(spec,self.manifest.parent,self.md)
        if 'providerReferenceIndex' in spec:
            from grea.recovery.code.wasm.provider_reference import ProviderReferences, read_index
            pin = spec['providerReferenceIndex']
            index = read_index(str(safe(self.manifest.parent / pin['path'])), pin['sha256'])
            self.target_unavailable = ProviderReferences(index, self.raw, self.md, self.resolver,
                                                         self.target_unavailable, self.adapted_methods)
        # Compiler-generated display/lambda-cache classes are rendered as Outer.GreaSourceType<index>
        # by owner candidates; source names here use the same spelling.
        self.source_name=self.resolver.name
        self.resolver.name=self.rendered_name
        count,self.table=self.image.word(self.registration+40),self.image.word(self.registration+44)
        if count!=len(self.md['types'])or not self.table:raise ValueError('Field-offset source registration differs')
        self.type_count,self.type_table=self.image.word(self.registration+24),self.image.word(self.registration+28)
        self.array_elements={}
        self.primitives={1:'void',2:'bool',3:'char',4:'sbyte',5:'byte',6:'short',7:'ushort',8:'int',9:'uint',10:'long',11:'ulong',12:'float',13:'double',14:'string',24:'System.IntPtr',28:'object'}
        self.enum_bases = {t['index'] for t in self.md['types'] if (t['namespace'], t['name']) == ('System', 'Enum')}


        self.closed_reference_arguments={}
        self.open_method_arguments={}
        self.layouts={};self.field_gaps=[];self.pstart,self.psize=struct.unpack_from('<II',self.raw,8+10*8)
        self.layout_memo={};self.declared_memo={};self.event_fields={}
        self.value_cache={};self.scalar_value_cache={};self.delegate_cache={}
        self.managed_values = {}


        self.delegate_layout=None
        self.closed_primitives={'bool','char','sbyte','byte','short','ushort','int','uint','long','ulong','float','double'}


        self.iface_start,self.iface_size=struct.unpack_from('<II',self.raw,8+16*8)
        self.static_layouts={}
        self.owner_images=[(int(i),n)for n,i in re.findall(r'^// Image \d+: (.+) - (\d+)$',self.dump,re.M)]

    def bind_owners_and_slots(self):
        """Owner type layouts, delegate and state bindings, declared slot methods and call forwarders."""
        bindings, decl, manifest, nested, owners, spec = self.bindings, self.decl, self.manifest, self.nested, self.owners, self.spec
        for owner in owners:
            # Each source layout has its own expansion budget. Reads and the deadline remain shared.
            self.resolver.type_visits = 0
            layout=self.inherited_fields(owner,self.layout_for(owner,owner,unboxed=self.value_type_definition(owner)))
            for offset,f in list(layout.items()):
                decorated=self.decorate(f,owner)
                try:layout[offset]=self.delegate_contract(decorated,owner)
                except ValueError as error:
                    layout[offset]=decorated;self.field_gaps.append(dict(typeIndex=owner,field=f['sourceName'],reason=str(error)))
            self.static_layouts[owner]=dict(type=self.resolver.name(owner),fields={offset:self.decorate(f,owner)for offset,f in self.layout_for(owner,owner,static_mode=True).items()})
            for f in layout.values():
                captures_owner=False
                declaring=self.md['types'][owner]['declaringIl2CppTypeIndex']
                if f['sourceName']=='<>4__this' and is_iterator_name(self.md['types'][owner]['name']) and declaring>=0:
                    captures_owner=self.resolver.registered_type(declaring).get('typeDefinitionIndex')==f.get('typeDefinitionIndex')
                # Captured enclosing objects use reference_layout's full C# visibility
                # proof, including private fields available to the nested state machine.
                # Attaching an empty public-only layout would suppress that resolver.
                if f['storage']=='reference'and f.get('typeDefinitionIndex')in nested and not captures_owner:
                    ti=f['typeDefinitionIndex'];members=self.layout_for(ti,owner);nested_accessible={}
                    for offset,member in members.items():
                        backing=re.fullmatch(r'<(\w+)>k__BackingField',member['sourceName'])
                        if not backing:
                            if re.search(r'^\s*public [^;\n]+ '+re.escape(member['sourceName'])+r';',self.blocks[ti],re.M):nested_accessible[offset]=member
                            continue
                        # A foreign private backing field may only be emitted through
                        # its source setter after proving that setter is exactly one store.
                        matches=[(signature,slot,ordinal)for(_,type_index,signature),(slot,ordinal)in decl.items()if type_index==ti and re.search(r'\bset_'+re.escape(backing[1])+r'\(',signature)]
                        if len(matches)!=1:continue
                        _,slot,self.ordinal=matches[0];setter=self.md['methods'][self.md['types'][ti]['methodStart']+self.ordinal];body,module,_=self.functions[slot]
                        if not body:continue
                        try:
                            pi=setter['parameterStart']
                            if setter['flags']&7!=6 or setter['flags']&0x10 or setter['parameterCount']!=1 or pi<0 or(pi+1)*12>self.psize:continue
                            parameter_type=struct.unpack_from('<i',self.raw,self.pstart+pi*12+8)[0]
                            if self.descriptor(parameter_type,owner)['identity']!=member['identity']or self.descriptor(setter['returnTypeIndex'],owner)['type']!='void':continue
                            proof=scalar(module[body['offset']:body['offset']+body['bytes']],members,[dict(identity=member['identity'],name='value')],'void')
                            if proof['kind']!='field-stores' or proof['fields']!=[offset] or proof['source']!='this.@'+member['target']+' = @value;':continue
                            nested_accessible[offset]=dict(member,target=backing[1],accessViaSourceSetter=dict(slot=slot,sha256=body['sha256']))
                        except (ValueError,IndexError):continue
                    f['members']=nested_accessible
            self.layouts[owner]=layout
        self.delegates={};self.delegate_variants={}
        delegate_specs=spec.get('delegateBindings',[])
        if not isinstance(delegate_specs,list)or len(delegate_specs)>16:raise ValueError('Bounded delegate runtime bindings required')
        for binding in delegate_specs:
            if set(binding)!={'moduleSha256','initializer','allocator','constructor','constructorMethodIndex','reviewedEvidence'} or binding['moduleSha256']not in self.modules :raise ValueError('Distinct pinned delegate module binding required')
            for key in ('initializer','allocator','constructor'):
                call=binding[key]
                if set(call)!={'kind','index','typeIndex'}or call['kind']not in ('direct','indirect')or any(type(call[k])is not int or not 0<=call[k]<=0x7fffffff for k in ('index','typeIndex'))or(call['kind']=='direct'and call['typeIndex']):raise ValueError('Invalid reviewed runtime call binding')
            ci=binding['constructorMethodIndex']
            if type(ci)is not int or not 0<=ci<len(self.md['methods']):raise ValueError('Delegate constructor outside metadata')
            ctor=self.md['methods'][ci];dt=self.md['types'][ctor['declaringType']]
            if ctor['name']!='.ctor' or ctor['parameterCount']!=2 or ctor['implementationFlags']&3!=3 or self.resolver.registered_type(dt['parentTypeIndex'])['name']!='System.MulticastDelegate':raise ValueError('Runtime constructor must belong to a source delegate')
            ctor_slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',self.blocks[ctor['declaringType']])
            if len(ctor_slots)!=dt['methodCount'] or ctor_slots[ci-dt['methodStart']]=='-1':raise ValueError('Delegate constructor lacks original table identity')
            ctor_slot=int(ctor_slots[ci-dt['methodStart']],16);ctor_body,_,ctor_sha=self.functions.get(ctor_slot,(None,None,None));dispatch=binding['constructor']
            if not ctor_body or ctor_body['typeSignature']!=dict(params=[0x7f]*4,results=[]):raise ValueError('Delegate constructor ABI differs')
            if dispatch['kind']=='direct':
                if ctor_sha!=binding['moduleSha256'] or ctor_body['functionIndex']!=dispatch['index']:raise ValueError('Delegate constructor direct identity differs')
            elif dispatch['index']!=ctor_slot or not any(x['typeIndex']==dispatch['typeIndex']and x['typeSignature']==ctor_body['typeSignature']for x in self.modules[binding['moduleSha256']].values()):raise ValueError('Delegate constructor table identity differs')
            ev=binding['reviewedEvidence'];path=safe(manifest.parent/ev['path'])
            if path.stat().st_size>1024**2 or not pinned(path,ev['sha256']).strip():raise ValueError('Pinned runtime helper semantic review required')
            key=binding['moduleSha256'],ci
            if key in self.delegate_variants:raise ValueError('Duplicate delegate constructor binding')
            self.delegate_variants[key]=binding
            prior=self.delegates.setdefault(binding['moduleSha256'],binding)
            if any(prior[k]!=binding[k]for k in ('initializer','allocator')):raise ValueError('Module runtime helper bindings disagree')
        self.bound={}
        for r in bindings:
            if type(r['virtualMethodIndex']) is not int or not 0 <= r['virtualMethodIndex'] < len(self.md['methods']):
                raise ValueError('Virtual method index outside source metadata')
            helper=self.modules.get(r['moduleSha256'],{}).get(r['functionIndex']);method=self.md['methods'][r['virtualMethodIndex']]
            review=r['reviewedEvidence'];path=safe(manifest.parent/review['path'])
            if path.stat().st_size>1024**2 or not pinned(path,review['sha256']).strip():raise ValueError('Virtual dispatch semantic review required')
            mt=struct.unpack_from('<I',self.raw,8+5*8)[0];slot=struct.unpack_from('<H',self.raw,mt+method['index']*32+28)[0]
            selected=self.md['methods'][r['metadataMethodIndex']];field=self.layouts[selected['declaringType']].get(r['fieldOffset'])
            if (not helper or helper['sha256']!=r['sha256']or helper['typeSignature']!=dict(params=[0x7f,0x7f],results=[])
                    or method['parameterCount'] or not method['flags']&0x40 or self.descriptor(method['returnTypeIndex'],method['declaringType'])['type']!='void'
                    or not field or field.get('typeDefinitionIndex')!=method['declaringType']):raise ValueError('Source virtual helper or target contract differs')
            self.bound[r['metadataMethodIndex']]=dict(r,slot=slot,method=method['name'])
        self.ordinal={(ti,n):(signature,slot)for(_,ti,signature),(slot,n)in decl.items()};self.pstart,self.psize=struct.unpack_from('<II',self.raw,8+10*8);self.rows=[];self.blocked=[]
        # Resolve calls lazily across source owners/modules, using exact table and
        # method identities. Never choose one name for a shared compiled body.
        self.slot_methods=defaultdict(list);self.function_methods=defaultdict(list)
        for ti,block in self.blocks.items():
            slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',block)
            t=self.md['types'][ti]
            if len(slots)!=t['methodCount']:continue
            for ordinal_index,sl in enumerate(slots):
                if sl=='-1':continue
                sl=int(sl,16);mi=t['methodStart']+ordinal_index;self.slot_methods[sl].append(mi)
                cb,_,sh=self.functions.get(sl,(None,None,None))
                if cb:self.function_methods[sh,cb['functionIndex']].append((mi,sl))
        from grea.recovery.code.wasm.wasm_call_forwarders import identify as forwarder_identity, identify_import
        self.module_types={sh:{b['typeIndex']:b['typeSignature']for b in rows.values()}for sh,rows in self.modules.items()}


        self.forwarders=defaultdict(list)
        self.native_forwarders=defaultdict(list)
        for sl,indices_for_slot in self.slot_methods.items():
            if len(indices_for_slot)!=1:continue
            mi=indices_for_slot[0];cm=self.md['methods'][mi];cb,module,sh=self.functions.get(sl,(None,None,None))
            if not cb or cb['bytes']>96 or cm['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):continue
            if cm['flags']&0x2010==0x2010:
                # A static extern is the managed declaration of the import its wrapper forwards to. A caller
                # that inlined the wrapper calls that import directly, without a MethodInfo.
                key=identify_import(module[cb['offset']:cb['offset']+cb['bytes']],cm['parameterCount'],self.imports[sh])
                if key:
                    # Segments import one host function under the same module and field name, at their own indices.
                    host_import=self.imports[sh][key[1]]
                    for import_segment,segment_imports in self.imports.items():
                        for imported in segment_imports.values():
                            if (imported['module'],imported['name'],imported['signature'])==(host_import['module'],host_import['name'],host_import['signature']):
                                self.forwarders[import_segment,('direct',imported['functionIndex'],0)].append((mi,sl))
                    continue
            elif cm['flags']&0x17==0x16:
                key=forwarder_identity(module[cb['offset']:cb['offset']+cb['bytes']],cm['parameterCount'],
                                       allow_empty=bool(cm['implementationFlags']&0x1000))
                if key and not cm['parameterCount'] and key[0]!='indirect':key=None
            else:key=None
            if key:self.forwarders[sh,key].append((mi,sl))
            if (not key or key[0]!='indirect' or not cm['implementationFlags']&0x1000
                    or self.md['types'][cm['declaringType']]['genericContainerIndex']>=0
                    or sum(bool(self.md['methods'][peer]['implementationFlags']&0x1000)
                           for peer,_ in self.function_methods[sh,cb['functionIndex']])!=1):
                continue
            # An InternalCall stub forwards the source arguments straight to table zero,
            # dropping the trailing MethodInfo. Index the physical target so a direct
            # call in the shard defining it can recover the same original MethodDef.
            # A managed method whose whole body is that call can be merged with the stub;
            # the one InternalCall declaration registered to the function stays the identity.
            resolved=self.unique_table_entry(sh,key[1:],native=True)
            if not resolved:continue
            callee,segment=resolved
            native_signature=callee['typeSignature']
            if (len(native_signature['params'])!=cm['parameterCount']
                    or cb['typeSignature']!=dict(params=native_signature['params']+[0x7f],results=native_signature['results'])):
                continue
            from .wasm_shared_events import effective_entries
            entries=[(mi,sl,holder,table[sl]) for holder,table in self.segment_slots.items() if sl in table]
            try:
                shadows=effective_entries(entries,{mi:sl},self.functions,self.modules,self.module_bytes,self.declared_types,
                                          self.imports,self.binding_imports,abi=cb['typeSignature'])[mi,sl,sh,cb['functionIndex']]
            except (KeyError,ValueError):
                continue
            self.native_forwarders[segment,callee['functionIndex']].append((mi,sl,dict(
                tableSlot=key[1],tableTypeIndex=key[2],signature=native_signature,segmentSha256=segment,
                functionIndex=callee['functionIndex'],sha256=callee['sha256'],shadowedWrappers=shadows)))
        self.adapter_cache={}

    def bind_runtime_helpers(self):
        """Class initializer, allocator and runtime check bindings."""
        manifest, spec = self.manifest, self.spec
        self.class_initializers={}
        initializer_rows=spec.get('classInitializerBindings',[])
        if not isinstance(initializer_rows,list) or len(initializer_rows)>16:raise ValueError('Bounded class initializer bindings required')
        for item in initializer_rows:
            if not isinstance(item,dict) or set(item)!={'moduleSha256','dispatch','sourceHelper','allowedTypes','reviewedEvidence'}:raise ValueError('Invalid class initializer binding')
            sh=item['moduleSha256'];dispatch=item['dispatch'];proof=item['sourceHelper'];allowed=item['allowedTypes']
            if allowed=='static-constructor-types':
                # Every type whose original metadata declares a .cctor; IL2CPP emits
                # the guard only for those, and C# runs them implicitly.
                allowed=[t['index']for t in self.md['types']if any(m['name']=='.cctor'for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])]
                item=dict(item,allowedTypes=allowed,allowedTypesProof='metadata-static-constructor')
            if sh not in self.modules or not isinstance(allowed,list)or not 1<=len(allowed)<=32768 or any(type(i)is not int or not 0<=i<len(self.md['types'])for i in allowed)or len(set(allowed))!=len(allowed):raise ValueError('Bounded explicit class initialization types required')
            if not isinstance(dispatch,dict) or set(dispatch)!={'kind','index','typeIndex'}or dispatch['kind']not in ('direct','indirect') or any(type(dispatch[k])is not int or dispatch[k]<0 for k in ('index','typeIndex')):raise ValueError('Invalid class initializer dispatch')
            if dispatch['kind']=='direct':cb=self.modules[sh].get(dispatch['index']);actual_sh=sh
            else:cb,_,actual_sh=self.functions.get(dispatch['index'],(None,None,None))
            if not cb or cb['typeSignature']!=dict(params=[0x7f],results=[])or proof!=dict(segmentSha256=actual_sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']):raise ValueError('Class initializer source/ABI differs')
            if dispatch['kind']=='indirect'and self.module_types[sh].get(dispatch['typeIndex'])!=cb['typeSignature']:raise ValueError('Class initializer table ABI differs')
            ev=item['reviewedEvidence'];ep=safe(manifest.parent/ev['path'])
            if ep.stat().st_size>1024**2 or not pinned(ep,ev['sha256']).strip():raise ValueError('Class initializer semantic review required')
            key=tuple(dispatch[k]for k in ('kind','index','typeIndex'))
            if (sh,key)in self.class_initializers:raise ValueError('Repeated class initializer binding')
            self.class_initializers[sh,key]=item
        self.allocators={}
        allocator_rows=spec.get('allocatorBindings',[])
        if not isinstance(allocator_rows,list) or len(allocator_rows)>16:raise ValueError('Bounded allocator bindings required')
        for item in allocator_rows:
            if not isinstance(item,dict):raise ValueError('Invalid allocator binding')
            kind=item.get('kind','object')
            keys={'moduleSha256','dispatch','sourceHelper','reviewedEvidence'}
            if kind=='rectangular-array':keys.add('runtimeTarget')
            if set(item)-{'kind'}!=keys or kind not in ('object','array','rectangular-array'):raise ValueError('Invalid allocator binding')
            sh=item['moduleSha256'];dispatch=item['dispatch'];proof=item['sourceHelper']
            if sh not in self.modules or not isinstance(dispatch,dict) or set(dispatch)!={'kind','index','typeIndex'}or dispatch['kind']not in ('direct','indirect') or any(type(dispatch[k])is not int or dispatch[k]<0 for k in ('index','typeIndex')):raise ValueError('Invalid allocator dispatch')
            if dispatch['kind']=='direct':cb=self.modules[sh].get(dispatch['index']);actual_sh=sh
            else:cb,_,actual_sh=self.functions.get(dispatch['index'],(None,None,None))
            abi=dict(params=[0x7f] if kind=='object' else [0x7f,0x7f],results=[0x7f])
            if not cb or cb['typeSignature']!=abi or proof!=dict(segmentSha256=actual_sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']):raise ValueError('Allocator source/ABI differs')
            if dispatch['kind']=='indirect'and self.module_types[sh].get(dispatch['typeIndex'])!=cb['typeSignature']:raise ValueError('Allocator table ABI differs')
            if kind=='rectangular-array':
                from .wasm_record_structures import instructions as decode_allocator
                begin=cb['offset']
                code,locals_=decode_allocator(self.module_bytes[actual_sh][begin:begin+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                if (locals_ or len(code) not in (5,6) or code[:3]!=[(0x20,0),(0x20,1),(0x41,0)]
                        or code[3][0]!=0x10 or code[4:] not in ([(0x0b,)],[(0x0f,),(0x0b,)])):
                    raise ValueError('Rectangular allocator must forward the class, dimensions and null lower bounds')
                target=self.modules[actual_sh].get(code[3][1])
                if (not target or target['typeSignature']!=dict(params=[0x7f]*3,results=[0x7f])
                        or item['runtimeTarget']!=dict(segmentSha256=actual_sh,functionIndex=code[3][1],sha256=target['sha256'])):
                    raise ValueError('Rectangular allocator runtime implementation differs')
            ev=item['reviewedEvidence'];ep=safe(manifest.parent/ev['path'])
            if ep.stat().st_size>1024**2 or not pinned(ep,ev['sha256']).strip():raise ValueError('Allocator semantic review required')
            key=tuple(dispatch[k]for k in ('kind','index','typeIndex'))
            if (sh,key)in self.allocators:raise ValueError('Repeated allocator binding')
            self.allocators[sh,key]=item
        # Reviewed IL2CPP runtime checks, bound by helper function identity; an indirect call
        # matches when its table slot resolves to that same function with the same ABI.
        self.check_abis={'raise-exception':dict(params=[0x7f,0x7f],results=[]),'array-store-check':dict(params=[0x7f,0x7f],results=[]),'isinst':dict(params=[0x7f,0x7f],results=[0x7f]),'get-type':dict(params=[0x7f],results=[0x7f]),'box':dict(params=[0x7f,0x7f],results=[0x7f]),'class-metadata-init':dict(params=[0x7f],results=[0x7f]),'metadata-value':dict(params=[0x7f],results=[0x7f])}
        self.runtime_checks={}
        self.check_rows=spec.get('runtimeCheckBindings',[])
        if not isinstance(self.check_rows,list) or len(self.check_rows)>32:raise ValueError('Bounded runtime check bindings required')
        for item in self.check_rows:
            if not isinstance(item,dict) or set(item)!={'kind','sourceHelper','reviewedEvidence'} or item['kind']not in self.check_abis:raise ValueError('Invalid runtime check binding')
            proof=item['sourceHelper']
            if not isinstance(proof,dict) or set(proof)!={'segmentSha256','functionIndex','sha256'} or proof['segmentSha256']not in self.modules:raise ValueError('Invalid runtime check helper')
            cb=self.modules[proof['segmentSha256']].get(proof['functionIndex'])
            if not cb or cb['sha256']!=proof['sha256'] or cb['typeSignature']!=self.check_abis[item['kind']]:raise ValueError('Runtime check source/ABI differs')
            ev=item['reviewedEvidence'];ep=safe(manifest.parent/ev['path'])
            if ep.stat().st_size>1024**2 or not pinned(ep,ev['sha256']).strip():raise ValueError('Runtime check semantic review required')
            if (proof['segmentSha256'],proof['functionIndex'])in self.runtime_checks:raise ValueError('Repeated runtime check binding')
            self.runtime_checks[proof['segmentSha256'],proof['functionIndex']]=item

    def bind_exceptions(self):
        """Exception bindings: cleanup, invoke wrappers and exception helper slots."""
        manifest, spec = self.manifest, self.spec
        self.exception_bindings={}
        if spec.get('exceptionBindings')is not None:
            from grea.recovery.code.wasm.wasm_exception_bindings import bind as bind_exceptions
            self.exception_bindings=bind_exceptions(spec['exceptionBindings'],manifest.parent,self.modules,self.imports,self.functions,self.module_types)
            @lru_cache(maxsize=256)
            def unique_cleanup_slot(owner,fn):
                matches=[slot for slot,index in self.segment_slots[owner].items() if index==fn and self.functions[slot][2]==owner]
                return matches[0] if len(matches)==1 else None
            # What the finally recovery reads besides the roles: signatures, table slots and small function bodies.
            for binding_sha,exception_binding in self.exception_bindings.items():
                def exception_signature(fn,sh=binding_sha):
                    imported=self.imports[sh].get(fn);defined=self.modules[sh].get(fn)
                    return imported['signature']if imported else defined['typeSignature']if defined else None
                @lru_cache(maxsize=4096)
                def unused_frame_parameter(fn,parameter=None,sh=binding_sha):
                    from .wasm_call_parameters import unused_entry_parameter
                    body=self.modules[sh].get(fn)
                    if not body or body['bytes']>4096:return None
                    parameters=body['typeSignature']['params']
                    if parameter is None:parameter=len(parameters)-1
                    if not 0<=parameter<len(parameters) or parameters[parameter]!=0x7f:return None
                    raw_body=self.module_bytes[sh][body['offset']:body['offset']+body['bytes']]
                    if unused_entry_parameter(raw_body,parameter,branch_joins=True):
                        return dict(segmentSha256=sh,functionIndex=fn,sha256=body['sha256'],wasmParameterIndex=parameter)
                def unused_slot_parameter(slot, type_index, parameter, sh=binding_sha, prove=unused_frame_parameter):
                    body, _, owner = self.functions.get(slot, (None, None, None))
                    if (not body or self.module_types[sh].get(type_index) != body['typeSignature']
                            or sum(slot in table for table in self.segment_slots.values()) != 1):
                        return None
                    # Function and ABI type indices belong to their respective modules.
                    proof = prove(body['functionIndex'], parameter, owner)
                    if proof:
                        return dict(proof, tableSlot=slot, typeIndex=type_index)
                def typed_scalar_box(check,address,store):
                    if not check or check['kind']!='box':return None
                    try:usage=self.resolver.usage(address)
                    except (ValueError,IndexError,KeyError):return None
                    scalar=usage.get('type',{})
                    stores={8:0x36,9:0x36,10:0x37,11:0x37,12:0x38,13:0x39}
                    if (usage['kind']=='type-info' and not scalar['byRef'] and not scalar['pinned']
                            and stores.get(scalar['typeKind'])==store):
                        return dict(source=check['sourceHelper'],usageAddress=address,valueType=scalar['name'],
                                    registeredTypeIndex=usage['registeredTypeIndex'])
                def scalar_box(fn,address,store,sh=binding_sha):
                    return typed_scalar_box(self.runtime_checks.get((sh,fn)),address,store)
                def scalar_slot_box(slot,type_index,address,store,sh=binding_sha):
                    return typed_scalar_box(self.runtime_check(sh,('indirect',slot,type_index)),address,store)
                def exception_function(fn,sh=binding_sha):
                    from grea.recovery.code.wasm.wasm_record_structures import instructions
                    defined=self.modules[sh].get(fn)
                    if not defined or defined['bytes']>2048:return None
                    try:decoded,extra_locals=instructions(self.module_bytes[sh][defined['offset']:defined['offset']+defined['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):return None
                    return dict(code=decoded,locals=extra_locals,typeSignature=defined['typeSignature'],sha256=defined['sha256'])
                def exception_helper(slot,type_index,sh=binding_sha):
                    # The allocator or class initializer behind a table slot: an invoke names its callee by slot, and
                    # for a helper that slot may hold a forwarder to it.
                    fn=self.segment_slots[sh].get(slot)
                    for _ in range(3):
                        cb=self.modules[sh].get(fn)if fn is not None else None
                        if not cb or cb['typeSignature']!=self.module_types.get(sh,{}).get(type_index):return None
                        if (sh,('direct',fn,0))in self.class_initializers or (sh,('direct',fn,0))in self.allocators:return fn
                        fn=self.forwarded(sh,fn)
                    return None
                def exception_slot_body(slot,sh=binding_sha):
                    # The function a table slot really holds: where the module has only a trampoline, the other module's.
                    from grea.recovery.code.wasm.wasm_record_structures import instructions
                    defined,data,holder=self.functions.get(slot)or(None,None,None)
                    if not defined or defined['bytes']>2048:return None
                    try:decoded,extra_locals=instructions(data[defined['offset']:defined['offset']+defined['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):return None
                    return dict(code=decoded,locals=extra_locals,typeSignature=defined['typeSignature'],sha256=defined['sha256'],foreign=holder if holder!=sh else None)
                def exception_unique_slot_body(slot, type_index, sh=binding_sha, describe=exception_slot_body):
                    if self.unique_table_entry(sh, (slot, type_index)):
                        return describe(slot)
                def exception_slot_identity(slot,sh=binding_sha):
                    defined,_,holder=self.functions.get(slot)or(None,None,None)
                    return None if not defined else('fn',defined['functionIndex'])if holder==sh else('foreign',holder,defined['functionIndex'])
                @lru_cache(maxsize=256)
                def invoke_wrapper(slot,type_index,sh=binding_sha):
                    defined,_,owner=self.functions.get(slot)or(None,None,None)
                    if not defined or defined['typeSignature']!=self.module_types[sh].get(type_index):return None
                    bindings=self.exception_bindings.get(owner,{})
                    fn=defined['functionIndex']
                    target=bindings.get('invokes',{}).get(fn)
                    if not target:return None
                    fixed=bindings.get('fixedInvokes',{}).get(fn)
                    parameters=target['params'][len(fixed['fixedArguments'])-1:] if fixed else [0x7f,*target['params']]
                    if defined['typeSignature']==dict(params=parameters,results=target['results']):
                        proof=dict(tableSlot=slot,segmentSha256=owner,functionIndex=fn,sha256=defined['sha256'])
                        return target,dict(proof,fixedArguments=fixed['fixedArguments']) if fixed else proof
                quiet_calls={}
                def exception_quiet(target,sh=binding_sha,flag=exception_binding['threw']):
                    # A call that cannot leave the thrown flag set: see wasm_exception_bindings.cannot_throw.
                    from grea.recovery.code.wasm.wasm_exception_bindings import cannot_throw
                    from grea.recovery.code.wasm.wasm_record_structures import instructions
                    def slot_key(slot):
                        defined,_,holder=self.functions.get(slot)or(None,None,None)
                        return(holder,defined['functionIndex'])if defined else None
                    def decode_quiet(reached):
                        holder,fn=reached;cb=self.modules.get(holder,{}).get(fn)
                        if not cb or cb['bytes']>16384:return None
                        try:decoded,_=instructions(self.module_bytes[holder][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                        except (ValueError,IndexError):return None
                        return decoded,lambda callee:(holder,callee)
                    first=slot_key(target[1])if target[0]=='slot'else(sh,target[1])
                    return first is not None and cannot_throw(first,decode_quiet,slot_key,flag,quiet_calls)
                # A 64-bit argument or result passes through a small function around its import: that function is the invoke.
                from grea.recovery.code.wasm.wasm_exception_bindings import fixed_wide_invoke, wide_invoke
                from grea.recovery.code.wasm.wasm_record_structures import instructions as decode_wrapper
                fixed_invokes={}
                if 'invoke-wide'in exception_binding['roles'].values():
                    for wrapper_index,wrapper in self.modules[binding_sha].items():
                        if wrapper['bytes']>96 or 0x7e not in wrapper['typeSignature']['params']+wrapper['typeSignature']['results']:continue
                        try:wrapper_code,_=decode_wrapper(self.module_bytes[binding_sha][wrapper['offset']:wrapper['offset']+wrapper['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                        except (ValueError,IndexError):continue
                        wide=wide_invoke(wrapper_code,wrapper['typeSignature'],exception_binding['roles'],exception_signature)
                        if wide:
                            exception_binding['invokes'][wrapper_index]=wide
                            continue
                        fixed=fixed_wide_invoke(wrapper_code,wrapper['typeSignature'],exception_binding['roles'],exception_signature)
                        if fixed:
                            signature,prefix=fixed
                            target,_,_=self.functions.get(prefix[0],(None,None,None))
                            if target and target['typeSignature']==signature:
                                fixed_invokes[wrapper_index]=dict(fixedArguments=prefix,segmentSha256=binding_sha,
                                    functionIndex=wrapper_index,sha256=wrapper['sha256'])
                                exception_binding['invokes'][wrapper_index]=signature
                exception_binding['fixedInvokes']=fixed_invokes
                dispatch = dict(module='wasm_split', name='__wasm_split_waitTableId', type=127, mutable=1)
                exception_binding['cleanupDispatchGlobal'] = next((i for i, entry in
                    enumerate(self.binding_imports[binding_sha]['globals']) if entry == dispatch), None)
                exception_binding.update(cannot_throw=exception_quiet,unused_trailing_argument=unused_frame_parameter,
                                         unused_frame_parameter=unused_frame_parameter,unused_slot_parameter=unused_slot_parameter,
                                         scalar_box=scalar_box,
                                         scalar_slot_box=scalar_slot_box,
                                         frame_transfer=lambda fn,frame,dst,src,n,sh=binding_sha:self.frame_transfer(sh,fn,frame,dst,src,n),
                                         frame_transfer_slot=lambda key,frame,dst,src,n,sh=binding_sha:self.frame_transfer_slot(sh,key,frame,dst,src,n),
                                         frame_zero=lambda fn,at,size,sh=binding_sha:self.frame_zero(sh,('direct',fn,0),at,size))
                exception_binding.update(signature=exception_signature,function=exception_function,runtime_helper=exception_helper,
                                         segment_binding=self.exception_bindings.get,
                                         slot_body=exception_slot_body,unique_slot_body=exception_unique_slot_body,
                                         slot_identity=exception_slot_identity,invoke_wrapper=invoke_wrapper,
                                         readable_word=lambda address: self.image.word(address) >= 0,
                                         type=lambda type_index,sh=binding_sha:self.module_types.get(sh,{}).get(type_index),
                                         slot_function=lambda slot,sh=binding_sha:self.segment_slots[sh].get(slot),
                                         # The table is shared: a slot may be filled by the other module.
                                         slot_role=lambda slot:next((self.exception_bindings[other]['roles'].get(table[slot])for other,table in self.segment_slots.items()
                                                                     if slot in table and other in self.exception_bindings),None))
                from .wasm_exception_bindings import fault_call, relocate_finally_calls, rethrow_helper
                raises=[v['sourceHelper'] for (seg,_),v in self.runtime_checks.items() if seg==binding_sha and v['kind']=='raise-exception']
                exception_binding['rethrow']=lru_cache(maxsize=64)(
                    lambda fn,b=exception_binding,sources=raises:rethrow_helper(fn,b,sources))
                exception_binding['fault_call'] = lambda owner, call, rethrow=False, sh=binding_sha: fault_call(
                    owner, call, self.exception_bindings, sh, rethrow=rethrow)
                exception_binding['relocate_finally'] = lambda code, owner, sh=binding_sha: relocate_finally_calls(
                    code, owner, sh, self.exception_bindings, unique_cleanup_slot)

    def bind_code_registration(self):
        """Generic specifications from the code registration, helper keys, caches and primitive and exception root
        types."""
        check_rows, dump, spec = self.check_rows, self.dump, self.spec
        self.derived_casts={}


        self.generic_specs=defaultdict(list)
        self.generic_slots={}
        if 'codeRegistrationAddress'in spec:
            # IL2CPP genericMethodTable (16-byte entries) maps each method spec to an
            # index into CodeRegistration.genericMethodPointers (table slots).
            cr=spec['codeRegistrationAddress']
            if type(cr)is not int or cr<=0:raise ValueError('Invalid code registration address')
            gcount,gtable=self.image.word(self.registration+16),self.image.word(self.registration+20);pcount,ptable=self.image.word(cr+8),self.image.word(cr+12)
            if not 0<gcount<=1_000_000 or not 0<pcount<=1_000_000 or not gtable or not ptable:raise ValueError('Generic method table outside registration bounds')
            generic_table=self.image.words(gtable,gcount*4);generic_pointers=self.image.words(ptable,pcount)
            for i in range(gcount):
                self.spec_index,pointer=generic_table[i*4],generic_table[i*4+1]
                if not 0<=self.spec_index<self.resolver.spec_count or not 0<=pointer<pcount:raise ValueError('Generic method table entry outside registration')
                # The table is shared: each segment's element section may place its own
                # copy of the implementation at the slot; register the spec for every copy.
                slot=generic_pointers[pointer];seen=set()
                self.generic_slots[self.spec_index] = slot if self.generic_slots.get(self.spec_index,slot)==slot else None
                for sh,slot_table in self.segment_slots.items():
                    fn=slot_table.get(slot)
                    if fn is not None and fn in self.modules[sh] and (sh,fn)not in seen:seen.add((sh,fn));self.generic_specs[sh,fn].append(self.spec_index)
                if not seen:
                    self.generic_slots[self.spec_index] = None
        self.helper_keys = defaultdict(list)
        for helper_bindings in (self.allocators, self.class_initializers):
            for (caller, key), item in helper_bindings.items():
                proof = item['sourceHelper']
                self.helper_keys[caller,proof['segmentSha256'],proof['functionIndex']].append(key)

        self.generic_cache={}

        self.static_accessor_checked=set()
        self.compat_cache={}
        self.reference_compat_cache={}
        self.no_effect_bases={}
        import bisect
        self.bisect = bisect
        self.image_starts=[(int(i),n)for n,i in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M)]
        self.by_val={t['byvalTypeIndex']:t['index']for t in self.md['types']}

        self.reference_cache={}

        self.FIELD_RANGE_BYTES = 16384


        self.call_cache={};self.call_rejections={}


        self.invoker_cache={}


        self.virtual_cache={}
        self.read_cache={}
        self.spec_index=None
        self.spec_entries=defaultdict(list)
        self.event_specs=defaultdict(list)
        self.reader_specs=defaultdict(list)
        self.reader_entries=defaultdict(list)
        self.unbound_shared_methods=set()
        from .wasm_class_instantiations import ClassInstantiations
        self.class_instances = ClassInstantiations(self.resolver, self.closed_reference)
        self.definition_specs=None


        self.spec_insts=None;self.inst_args={}
        self.ancestor_cache={}
        self.closed_layout_cache={}
        self.closed_accessor_cache={}


        self.lookup_attempts={}


        self.effect_cache={}
        from .owner_declarations import event_accessor_reader
        self.event_of=event_accessor_reader(self.raw,self.md,self.blocks,self.resolver.registered_type,self.core_delegate)


        self.group_cache={}
        self.noop_cache={}
        self.trivial_cache={}


        self.spec_functions=None
        self.method_context_specs=None


        self.value_layouts={}

        self.write_cache={}
        # Primitive spellings in type-info usages map to their System definitions (e.g. string.Empty).
        from .il2cpp_images import images
        aliases = dict(String='string',Object='object',Int32='int',UInt32='uint',Int64='long',UInt64='ulong',
                       Single='float',Double='double',Boolean='bool',Char='char',Byte='byte',SByte='sbyte',
                       Int16='short',UInt16='ushort')
        primitive_definitions = defaultdict(list)
        for assembly, indices, _, _ in images(self.raw,len(self.md['types'])):
            if assembly in ('mscorlib','System.Private.CoreLib'):
                for ti in indices:
                    t = self.md['types'][ti]
                    if t['namespace']=='System' and t['declaringIl2CppTypeIndex']<0 and t['name'] in aliases:
                        primitive_definitions[aliases[t['name']]].append(ti)
        self.primitive_types = {alias:ids[0] for alias,ids in primitive_definitions.items() if len(ids)==1}
        self.generic_static_cache={}
        exception_roots = [t['index'] for t in self.md['types'] if t['namespace'] == 'System' and t['name'] == 'Exception'
                           and t['declaringIl2CppTypeIndex'] < 0 and self.assembly_of(t['index']) in ('mscorlib.dll','System.Private.CoreLib.dll')]
        self.exception_root = exception_roots[0] if len(exception_roots) == 1 else None
        self.system_type_index=next((t['index']for t in self.md['types']if t['namespace']=='System'and t['name']=='Type'and t['declaringIl2CppTypeIndex']<0),None)
        self.body_cache={}
        self.inline_cache={}
        self.body_candidates={}

        from grea.recovery.code.wasm.wasm_rgctx_statics import owner_context_reader, reference_assignment
        self.reference_assignment = reference_assignment
        self.class_context = None
        if 'codeRegistrationAddress' in spec and any(r['kind']=='class-metadata-init' for r in check_rows):
            self.class_context = owner_context_reader(self.image, self.raw, self.md, spec['codeRegistrationAddress'], self.resolver)


        self.generic_parameter_owners=None;self.method_specification_index=None


        self.receiver_cache={}
        self.nested_names={(row['declaringIl2CppTypeIndex'],row['name']) for row in self.md['types'] if row['declaringIl2CppTypeIndex']>=0}
