"""Metadata guards, reaching webs, receivers, field initializers, inlined calls and delegates for the state IR.

Mixin of ``wasm_state_ir._Lower``; methods share the per-call state set by ``wasm_state_ir._lower``.
"""

import re
from dataclasses import replace

from grea.recovery.code.wasm.wasm_frame_receivers import scalar_receiver_cell
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, closed
from grea.recovery.code.wasm.wasm_metadata_guards import MAX_INITIALIZERS
from grea.recovery.code.wasm.wasm_state_ir_values import ELEMENT_SIZES, Value, csharp_type, frame_aggregate_cell, literal_zero_writes, local_webs
from grea.recovery.code.wasm.wasm_state_methods import MEMORY


def _same_closed_reference(field, parameter):
    definition = field.get('genericDefinitionIndex')
    if (field['storage'] != 'reference' or parameter['storage'] != 'reference'
            or definition is None or definition != parameter.get('genericDefinitionIndex')
            or field.get('type') != parameter.get('type')):
        return False
    keys = parameter.get('genericArgumentKeys')
    if keys is None:
        args = parameter.get('genericArguments')
        if not isinstance(args, (tuple, list)) or not args or not all(closed(arg) for arg in args):
            return False
        keys = arguments_key(args)
    return keys == field.get('genericArgumentKeys')


def dead_hidden_argument_targets(target, include_folded):
    """Return the bound methods for which the last native word is dead MethodInfo."""
    if not target or target.get('callAdapter') or target.get('forwardedCall'):
        return ()
    candidates = target.get('foldedCandidates') if include_folded else None
    candidates = candidates or (target,)
    if not all(c.get('methodInfoUnused') and c.get('methodInfoParameter', True)
               and not any(c.get(k) for k in ('genericSpecification', 'invoker', 'callAdapter', 'forwardedCall'))
               for c in candidates):
        return ()
    return tuple(sorted({c['metadataMethodIndex'] for c in candidates}))


class CallMethods:
    def strip_guard(self, code):
        # The IL2CPP metadata guard may precede or follow the scratch frame prologue, and LLVM may
        # hoist constant local initializations above it; those stay in the body.
        lead=0
        while lead+2<len(code) and code[lead][0]==0x41 and code[lead+1][0]==0x21 and code[lead+2][0]==0x41 and lead<16:lead+=2
        if lead:
            rest=self.strip_guard(code[lead:])
            return code[:lead]+rest
        if self.initialized or not (self.initializer and code[:1] and code[0][0]==0x41):return code
        from grea.recovery.code.wasm.wasm_state_delegates import call
        from .wasm_metadata_guards import initializer_call
        flag=code[0][1]
        if code[:4]!=[(0x41,flag),(0x2d,0,0),(0x45,),(0x04,)]:return code
        pos=4;dispatch=call(self.initializer)
        while pos<len(code) and code[pos][0]==0x41:
            found=initializer_call(code,pos+1,self.initializer,dispatch,self.initializer_alias)
            if not found:break
            width,actual,proof=found
            address=code[pos][1]
            if self.resolve_usage is None:raise ValueError('State IR initializer lacks source usage resolver')
            usage=self.resolve_usage(address)
            if not self.object_abi and usage['kind']not in ('type-info','method-definition'):raise ValueError('State IR initialization kind requires separate lowering')
            fact=dict(address=address,usage=usage)
            if proof:fact['guard']=dict(flag=flag, dispatch=actual, sourceHelper=proof)
            self.initialized.append(fact);pos+=1+width
            if len(self.initialized)>MAX_INITIALIZERS:raise ValueError('State IR metadata initializer budget exceeded')
        if not self.initialized or code[pos:pos+4]!=[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]:raise ValueError('State IR metadata guard has unproved effects')
        return code[pos+4:]

    def dead_hidden_reads(self, rows):
        for i,row in enumerate(rows):
            if row[0]in (0x02,0x03,0x04):self.dead_hidden_reads(row[1]);self.dead_hidden_reads(row[2])
            if self.omit_dead_receivers and not self.static and self.owner_index is not None and row[0] in (0x10,0x11):
                direct=row[0]==0x10
                if direct or i and rows[i-1][0]==0x41 and row[2]==0:
                    at=i if direct else i-1
                    key=('direct',row[1],0) if direct else ('indirect',rows[i-1][1],row[1])
                    try:target=self.calls(key) if callable(self.calls) else self.calls.get(key)
                    except ValueError:target=None
                    if (target and target.get('receiverUnused') and target.get('receiverTypeIndex')==self.owner_index
                            and not (target.get('static') or target.get('invoker') or target.get('constructor'))
                            and (not target.get('virtual') or target.get('sealedDispatch') and target['evidence'].get('directFinalReceiver'))):
                        first=at-1-len(target['parameters'])-int(target.get('methodInfoParameter',True))
                        if (first>=0 and rows[first][0]==0x20 and
                                all(r[0] in (0x20,0x41,0x42,0x43,0x44) for r in rows[first+1:at])):
                            # A dead receiver lookup must not connect unrelated reference and numeric lifetimes.
                            # The actual managed invocation uses the current instance as in can_use_current_receiver.
                            self.ignored_reads[id(rows[first])]=target['metadataMethodIndex']
                            self.dead_receivers.add(id(rows[first]))
            # Only a pure local.get directly consumed as a proven unused hidden
            # argument can be omitted. Loads, calls and other expressions retain
            # their evaluation, even when their eventual result is discarded.
            if row[0]!=0x20 or not 0<=row[1]<self.first_local+len(self.local_types):continue
            if i+1<len(rows)and rows[i+1][0]==0x10:key=('direct',rows[i+1][1],0)
            elif i+2<len(rows)and rows[i+1][0]==0x41 and rows[i+2][0]==0x11 and rows[i+2][2]==0:key=('indirect',rows[i+1][1],rows[i+2][1])
            else:continue
            try:target=self.calls(key)if callable(self.calls)else self.calls.get(key)
            except ValueError:continue
            targets = dead_hidden_argument_targets(target, include_folded=self.omit_dead_receivers and key[0]=='direct')
            if targets:
                self.ignored_reads[id(row)] = targets[0]
                if len(targets) > 1:
                    self.ignored_folded_contexts[id(row)] = targets

    def reaching_locals(self, rows):
        zeros = literal_zero_writes(rows) if self.split_zero_assignments else frozenset()
        return local_webs(rows,self.ignored_reads,zero_entries=self.zero_entries,zero_writes=zeros)

    def web_kind(self, w):
        defs=self.webs[w]['defs']
        if defs=={'entry'}:return 'entry'
        if len(defs)==1:return 'alias'
        return 'variable'

    def describe(self, v):
        # Stable failure categories: what kind of value reached an unsupported use.
        if v.element is not None:return 'array element'
        if v.interior is not None:return 'interior '+v.identity
        if v.identity in ('owner','frame','returnptr','type-info','static-fields','new-object'):return v.identity
        if v.storage in ('reference','pointer','metadata','pending'):
            if v.source_type_index is not None:return v.storage+' typed definition'
            if v.type and '<'in v.type:return v.storage+' generic instance'
            if v.type and v.type.endswith('[]'):return v.storage+' array'
            return v.storage+(' untyped'if not v.type else' named')
        if v.constant is not None:return v.storage+' constant'
        return v.storage

    def truth(self, v):
        if v.storage=='bool':return v.text
        if v.storage=='reference':return '!object.ReferenceEquals('+v.text+', null)'
        if v.storage in ('int','uint','enum','i32','char','sbyte','byte','short','ushort'):return '('+self.integer(v)+' != 0)'
        raise ValueError('State IR condition is not a source i32')

    def integer(self, v):
        if v.storage=='bool':return '('+v.text+' ? 1 : 0)'
        if v.storage in ('int','uint','enum','i32','char','sbyte','byte','short','ushort'):return 'unchecked((int)('+v.text+'))'
        raise ValueError('State IR numeric operand is not integer: '+self.describe(v))

    def writable(self, base):
        # Any managed reference's accessible field may be assigned (C# `other.f = v`);
        # value copies, scratch frames and foreign pointers keep the stricter contract.
        return base.writable_receiver or base.value_parameter is not None or self.object_abi and base.storage=='reference' and base.allocation is None

    def event_statement(self, target, receiver, arguments):
        event = target['eventAccessor']
        operation = event['operation']
        operators = {'add': ' += ', 'remove': ' -= '}
        if (operation not in operators or event['accessors'].get(operation) != target['metadataMethodIndex']
                or target['name'] != operation + '_' + event['name'] or len(arguments) != 1
                or target['result']['identity'] != 'void' or target['parameters'][0]['storage'] != 'reference'
                or target['parameters'][0].get('byRef') or event['static'] != bool(target.get('static'))):
            raise ValueError('Object IR event call differs from its original accessor')
        # Select the declared event even if a derived receiver hides it. A base
        # dispatch and a mutable struct location must retain their original form.
        if not event['static'] and receiver != 'base':
            # Parentheses preserve a struct variable's location and distinguish
            # the event from legacy source fragments that address its backing field.
            receiver = '(' + receiver + ')' if event['declaringValueType'] else '((' + target['owner'] + ')(' + receiver + '))'
        self.evidence.append(dict(kind='event-accessor', instruction=self.ordinal, metadataMethodIndex=target['metadataMethodIndex'],
                             event=event, source=target['evidence']))
        return receiver + '.@' + event['name'] + operators[operation] + arguments[0]

    def matches_base_constructor(self, target):
        if callable(self.base_constructor_of):
            return self.base_constructor_of(target)
        return self.base_constructor_of is not None and target.get('receiverTypeIndex') == self.base_constructor_of

    def complete_out_forwards(self):
        for p,site in self.pending_out_forwards:
            self.frame_written.update(p.write_keys())
            if self.out_flow:self.out_flow.forward(p,site)
        self.pending_out_forwards.clear()
        self.frame_written.update(self.pending_frame_out)
        self.pending_frame_out.clear()

    def scalar_frame_reference(self, at, desc, call_argument):
        """The address of a single-i64 record and its scalar spill name the same cell."""
        if desc['payloadBytes'] != 8 or self.value_descriptor is None:
            return None
        index = desc.get('typeDefinitionIndex')
        value = self.value_descriptor(index)
        if (not value or value.get('scalarFrameBytes') != 8 or
                (value['identity'], value['type'], value.get('typeDefinitionIndex')) !=
                (desc['identity'], desc['type'], index)):
            return None
        field = value['scalarAbiField']
        if field.get('sourceExplicitLayout') or not 0 <= at <= self.frame['size'] - 8 or at % 8:
            return None
        from .wasm_state_frames import has_final_restoration
        if (self.frame['globalIndex'] not in self.stack_globals or
                not has_final_restoration(self.frame_source, self.source_frame, scalar_result=True)):
            return None
        self.dependencies.require_field(field)
        cell = scalar_receiver_cell(value)
        if self.frame_hints is not None:
            self.frame_hints.append((at, dict(size=8, alignment=8, fields={0: cell})))
        out = desc['byRef'] == 'out'
        if out and self.write_sites and call_argument is not None:
            producer, argument = call_argument
            self.write_sites.observe(producer, at, cell, argument=argument)
        if (not self.frame_records or self.frame_records.slots.get(at) != cell or
                self.frame_records.window(at, 8) != [at]):
            raise ValueError('Object IR scalar frame reference lacks a matching typed frame slot')
        if out:
            self.pending_frame_out.add(at)
            self.evidence.append(dict(kind='scalar-frame-out', instruction=self.ordinal,
                                      offset=at, bytes=8, typeDefinitionIndex=index,
                                      metadataFieldIndex=field.get('metadataFieldIndex')))
        elif not self.typed_frame_cell_written(at, cell):
            raise ValueError('Object IR ref frame local read before definite write')
        self.evidence.append(dict(kind='scalar-frame-reference', instruction=self.ordinal,
                                  offset=at, bytes=8, type=cell['type'], typeDefinitionIndex=index,
                                  byRef=desc['byRef']))
        return 'greaSlot' + str(at)

    def location(self, v,desc,call_argument=None):
        # An `in` formal may forward an original readonly parameter location.
        readonly = desc['byRef'] == 'in'
        if not self.writable(v) and not (readonly and v.parameter_location is not None):
            raise ValueError('Object IR by-ref argument location is not writable')
        if v.parameter_location is not None:
            p=v.parameter_location;pd=p.descriptor
            if v.interior not in (None,0) or (pd['identity'],pd.get('type'))!=(desc['identity'],desc.get('type')):raise ValueError('Object IR by-ref parameter argument type or offset differs')
            # With path-sensitive flow every forward is an assignment event of its own call.
            if pd['byRef']=='out' and desc['byRef']=='out' and (self.out_flow or not p.write_keys() <= self.frame_written):
                # The callee assigns its own `out` parameter before any normal return, and C#
                # definite assignment accepts exactly this forward. The write exists only once
                # the call completes: later arguments of the same call still see it unassigned.
                self.pending_out_forwards.append((p,self.out_flow.site if self.out_flow else None))
                self.evidence.append(dict(instruction=self.ordinal,kind='source-parameter-reference',parameter=p.index,byRef=desc['byRef'],assignedBy='callee-out'))
                return v.text
            if self.out_flow:self.out_flow.access(p)
            p.require_written(self.frame_written)
            self.evidence.append(dict(instruction=self.ordinal,kind='source-parameter-reference',parameter=p.index,byRef=desc['byRef']))
            return v.text
        if v.element is not None:
            e=v.element;ed=self.array_element(e['array'].type)if self.array_element else None
            if ed is None or ed.get('readOnly') or not self.is_array(e['array']) or ELEMENT_SIZES.get(ed['storage'])!=e['factor'] or v.interior!=16:raise ValueError('Object IR by-ref array element address differs')
            if ed['identity']!=desc['identity'] or ed.get('type')!=desc.get('type'):raise ValueError('Object IR by-ref argument type differs')
            self.evidence.append(dict(instruction=self.ordinal,kind='array-element-reference',type=e['array'].type,offset=v.interior,factor=e['factor']))
            return e['array'].text+'['+e['index']+']'
        if v.storage == 'pointer' and v.interior is not None and self.is_array(v):
            element = self.element_desc(v)
            size = ELEMENT_SIZES.get(element['storage']) if element else None
            if (not size or element['storage'] == 'reference' or element.get('readOnly')
                    or v.interior < 16 or (v.interior - 16) % size):
                raise ValueError('Object IR by-ref array element address differs')
            if (element['identity'], element['type']) != (desc['identity'], desc.get('type')):
                raise ValueError('Object IR by-ref argument type differs')
            index = (v.interior - 16) // size
            self.evidence.append(dict(instruction=self.ordinal, kind='array-element-reference',
                                      type=v.type, offset=v.interior, factor=size, index=index))
            return v.text+'['+str(index)+']'
        if v.identity=='frame' and self.object_abi and self.frame:
            # `out`/`ref` local in the scratch frame: a typed local of the parameter type.
            at=v.constant or 0;size=ELEMENT_SIZES.get(desc.get('storage'))
            if desc.get('storage')=='struct' and desc.get('payloadBytes') and not self.partial:
                scalar = self.scalar_frame_reference(at, desc, call_argument)
                if scalar is not None:
                    return scalar
                if desc.get('components'):
                    from .wasm_state_frames import has_final_restoration
                    if not (has_final_restoration(self.frame_source, self.source_frame, scalar_result=True)
                            or self.source_frame['globalIndex'] in self.stack_globals
                            and has_final_restoration(self.frame_source, self.source_frame, pure_suffix=True)):
                        raise ValueError('Object IR scratch frame restoration is unproved for a component reference')
                size=desc['payloadBytes']
                out_argument = desc['byRef']=='out'
                producer, argument = call_argument if out_argument and call_argument is not None else (None,None)
                layout=desc.get('frameReferenceLayout') if desc['byRef']=='ref' else None
                if layout and self.frame_records and self.frame_records.addressable(at,frame_aggregate_cell(desc,size),layout):
                    members=self.frame_records.window(at,size)
                    if not set(members)<=self.frame_written:
                        raise ValueError('Object IR ref frame local read before definite write')
                    self.evidence.append(dict(instruction=self.ordinal,kind='frame-aggregate-reference',offset=at,bytes=size,
                                         type=desc['type'],typeDefinitionIndex=desc['typeDefinitionIndex'],byRef='ref',
                                         sharedFrameFields=[dict(offset=at+off,**{k:f[k] for k in ('target','type','metadataFieldIndex') if k in f})
                                                            for off,f in sorted(layout['fields'].items())]))
                    return 'greaFrameValue'+str(at)
                cell = self.aggregate_frame_cell(at,desc,size,producer,argument=argument)
                if cell is None:
                    raise ValueError('Object IR aggregate reference lacks a complete private frame value')
                if out_argument:
                    self.pending_frame_out.add(at)
                elif at not in self.frame_written:
                    raise ValueError('Object IR ref frame local read before definite write')
                self.evidence.append(dict(instruction=self.ordinal,kind='frame-aggregate-reference',offset=at,bytes=size,
                                     type=cell['type'],typeDefinitionIndex=cell['typeDefinitionIndex'],byRef=desc['byRef']))
                return 'greaSlot'+str(at)
            if not size or at<0 or at+size>self.frame['size'] or at%min(size,4) or desc.get('components'):raise ValueError('Object IR by-ref frame local lacks typed bounds')
            known=self.frame_slots.get(at)
            if self.frame_records and self.frame_records.touches(at,size):
                if self.frame_records.window(at,size) != [at] or self.field_size(self.frame_records.slots[at]) != size:
                    raise ValueError('Object IR by-ref argument crosses a managed frame field')
            if known is None:
                # Earlier write-only initialization is dead for `out`; any read or a `ref` keeps them apart.
                cell = {k: value for k, value in desc.items() if k != 'byRef'}
                overlaps = [w for w in self.frame_used if w < at+size and at < w+4]
                needs_layout = (overlaps and (desc['byRef'] != 'out' or
                                any(w in self.frame_read or w < at or w+4 > at+size for w in overlaps)))
                if (needs_layout or size<4 or desc['byRef']!='out' and at not in self.frame_written) and self.frame_hints is not None and desc['storage'] in MEMORY:
                    self.frame_hints.append((at, dict(size=size, alignment=min(4, size), fields={0:cell})))
                if needs_layout:
                    raise ValueError('Object IR by-ref frame local overlaps scratch words')
                if any(start < at+size and at < start+slot.get('payloadBytes',ELEMENT_SIZES.get(slot['storage'],4))
                       for start,slot in self.frame_slots.items()):
                    raise ValueError('Object IR by-ref argument overlaps another typed local')
                self.frame_slots[at]=cell
            elif (known['identity'],known.get('type'))!=(desc['identity'],desc.get('type')):
                # A constructed closed generic and its metadata signature may
                # spell the same exact type with different raw identity keys.
                # Keep by-ref invariance: both definition and closed type agree.
                if not (known['storage']==desc['storage']=='reference' and known.get('genericDefinitionIndex')is not None and known['genericDefinitionIndex']==desc.get('genericDefinitionIndex') and csharp_type(known['type'])is not None and csharp_type(known['type'])==csharp_type(desc['type'])):raise ValueError('Object IR by-ref frame local type differs')
                self.frame_slots[at]={k: value for k, value in desc.items() if k != 'byRef'}
            if desc['byRef']!='out' and at not in self.frame_written:raise ValueError('Object IR ref frame local read before definite write')
            if self.frame_records and size in (1,2):
                self.evidence.append(dict(kind='narrow-frame-reference',instruction=self.ordinal,
                                     offset=at,bytes=size,type=desc['type'],byRef=desc['byRef']))
            self.frame_written.add(at);return 'greaSlot'+str(at)
        if v.interior is None:raise ValueError('Object IR by-ref argument is not a proven field address')
        base=v
        if base.members is None and self.reference_layout and base.source_type_index is not None:base=replace(base,members=self.reference_layout(base.source_type_index),root=-4)
        m=(base.members or {}).get(v.interior)
        if m is None:raise ValueError('Object IR by-ref argument is not a proven field address')
        if (m['identity'], m.get('type')) != (desc['identity'], desc.get('type')):
            if (not _same_closed_reference(m, desc) or m.get('metadataFieldIndex') is None
                    or any(m.get(flag) for flag in ('sourceExplicitLayout', 'sourceFieldReadonly', 'targetApiAdapter',
                                                   'accessViaSourceGetter', 'eventBackingField', 'valueSetter', 'callSetter'))):
                raise ValueError('Object IR by-ref argument type differs')
            self.evidence.append(dict(instruction=self.ordinal, kind='closed-field-reference',
                                      metadataFieldIndex=m['metadataFieldIndex'], type=m['type'], offset=v.interior))
        if m.get('accessViaSourceSetter') or m.get('readOnly'):raise ValueError('Object IR by-ref argument is not a field')
        if base.identity=='static-fields' and m.get('sourceFieldVisibility',6)!=6 and self.owner_index!=m.get('declaringTypeIndex'):raise ValueError('Inlined nonpublic static field requires proven original accessor')
        root=v.interior if base.root is None else base.root
        if root>=0:self.used.add(root)
        return base.text+'.@'+m['target']

    def fits_parameter(self, v,p):
        # Static-type admissibility of a stack value for a declared parameter (no conversion emitted here).
        if v.interior is not None or v.allocation is not None or p.get('byRef') or p.get('components'):return False
        if v.identity==p.get('identity'):return True
        if p.get('scalarAbiField'):return self.fits_parameter(v,p['scalarAbiField'])
        ps=p.get('storage')
        if ps in self.integral_storage+('bool',):return v.storage in self.integral_storage+('bool',)
        if ps in ('float','double'):return v.storage==ps
        if ps in ('long','ulong'):return v.storage in ('i64','long','ulong')
        if ps=='reference':
            if v.storage=='i32' and v.constant==0:return True
            if v.storage!='reference':return False
            if p.get('type')=='object' or p.get('interface'):return True
            if v.type and p.get('type') and csharp_type(v.type)==csharp_type(p['type']):return True
            return bool(self.receiver_compatible and v.source_type_index is not None and p.get('typeDefinitionIndex')is not None and self.receiver_compatible(v.source_type_index,p['typeDefinitionIndex']))
        return False

    def array_literals(self, lines):
        # `F = new T[] { a, b }` reaches here as an allocation, aliases of it and one store per element.
        # Fold it back only when every element is stored once, in index order, from an expression without
        # instance, parameter or local state, and the array is published to exactly one field.
        if not any(re.fullmatch(r'grea\w+\[\d+\] = .+;',line)for line in lines):return lines
        roots={};alias={};owned={}
        for n,line in enumerate(lines):
            m=re.fullmatch(r'var (grea\w+) = new (.+)\[unchecked\(\(int\)\((\d+)\)\)\];',line)
            if m:
                roots[m[1]]=dict(line=n,type=m[2],size=int(m[3]),elements=[],rows=[],field=None);alias[m[1]]=m[1];continue
            m=re.fullmatch(r'var (grea\w+) = (grea\w+);',line)
            if m and m[2]in alias:
                alias[m[1]]=alias[m[2]];roots[alias[m[1]]]['rows'].append(n);continue
            m=re.fullmatch(r'(grea\w+)\[(\d+)\] = (.+);',line)
            if m:
                root=roots.get(alias.get(m[1]))
                if (root is None or root['field']is not None or int(m[2])!=len(root['elements']) or int(m[2])>=root['size']
                        or re.search(r'\bthis\b|(?<![\w.])@\w+|\bgrea\w+',m[3])):
                    raise ValueError('Object IR field initializer array is not a complete ordered literal')
                root['elements'].append(m[3]);root['rows'].append(n);continue
            for name in re.findall(r'\bgrea\w+',line):
                if name not in alias:continue
                root=roots[alias[name]];m=re.fullmatch(r'this\.@(\w+) = (grea\w+);',line)
                if not m or root['field']is not None:raise ValueError('Object IR field initializer array escapes its field')
                root['field']=n
        for name,root in roots.items():
            if not root['elements']:continue
            if len(root['elements'])!=root['size'] or root['field']is None:raise ValueError('Object IR field initializer array is not a complete ordered literal')
            owned[root['line']]='var '+name+' = new '+root['type']+'[] { '+', '.join(root['elements'])+' };'
            owned[root['field']]=re.sub(r'= grea\w+;$','= '+name+';',lines[root['field']])
            for n in root['rows']:owned[n]=None
        return [owned.get(n,line)for n,line in enumerate(lines)if owned.get(n,line)is not None]

    def initializer_fields(self):
        """Owner fields for pre-base initializers. A value-typed field without registered components (for example one
        declared by a provider assembly) takes the scalar members of its value type's own layout, the same layout
        ordinary stores descend into; a value type with non-scalar members keeps no components."""
        from .wasm_state_methods import MEMORY
        if not self.value_layout:return self.fields
        fields={}
        for at,f in self.fields.items():
            if f.get('storage')=='struct' and not f.get('components') and f.get('typeDefinitionIndex') is not None:
                inner=self.value_layout(f['typeDefinitionIndex'])
                if inner and all(type(k) is int and m.get('target') and m.get('storage') in MEMORY and m.get('storage')!='struct'
                                 and not m.get('getter') and not m.get('setter') for k,m in inner.items()):
                    f=dict(f,components=inner)
            fields[at]=f
        return fields

    def as_field_initializers(self, lines, *, allow_factories=False):
        moved = self.moved_temps.copy()
        try:
            return self.inline_field_initializers(lines)
        except ValueError as original:
            self.moved_temps = moved
            if not allow_factories or str(original) not in (
                'Object IR pre-base statement is not a field initializer',
                'Object IR field initializer array is not a complete ordered literal',
                'Object IR field initializer array escapes its field',
                'Pre-base component initialization contains an independent effect',
                'Pre-base field order has multiple observable scalar evaluations',
            ):
                raise
            from .wasm_field_initializer_factories import field_factories

            frame_types = {'greaFrameWord'+str(at): 'uint' if at in self.integer_frame_words or at in self.packed_frame_words
                           else 'float' for at in self.frame_used}
            member_aliases = self.frame_records.member_aliases if self.frame_records else {}
            frame_types.update({'greaSlot'+str(at): slot['type'] for at, slot in self.frame_slots.items()
                                if at not in member_aliases and slot.get('type') == slot.get('storage')
                                and slot['type'] in self.integral_storage + ('bool', 'float', 'double', 'long', 'ulong')})
            try:
                initializers, temps = field_factories(lines, self.initializer_fields(), self.owner_index, frame_types)
            except ValueError:
                raise original from None
            self.moved_temps.update(temps)
            return initializers

    def inline_field_initializers(self, lines):
        from .wasm_component_initializers import component, partition
        lines=self.array_literals(lines)
        groups=partition(lines,self.initializer_fields())
        if groups:
            result=[]
            for field,group in groups:
                initialized=component(field,group)
                if initialized:
                    entry,temps=initialized
                    result.append(entry)
                    self.moved_temps.update(temps)
                else:
                    result.extend(self.simple_field_initializers(group))
            return result
        return self.simple_field_initializers(lines)

    def simple_field_initializers(self, lines):
        temps={};uses=set();literals=set();result=[];assigned=set()
        for line in lines:
            m=re.fullmatch(r'var (grea\w+) = (.+);',line) or re.fullmatch(r'this\.@(\w+) = (.+);',line)
            if not m:raise ValueError('Object IR pre-base statement is not a field initializer')
            expr=m[2]
            for name in re.findall(r'\bgrea\w+',expr):
                if name not in temps or name in uses and name not in literals:
                    raise ValueError('Object IR field initializer temporary is not single-use')
                uses.add(name)
                expr=re.sub(r'\b'+name+r'\b',lambda _:temps[name],expr)
            if re.search(r'\bthis\b|(?<![\w.])@\w+|\bgrea\w+',expr):raise ValueError('Object IR field initializer reads instance, parameter or local state')
            if line.startswith('var '):
                # A packed WASM integer can feed several field initializers. Repeating its literal
                # preserves its value and evaluation, including when a local alias carries it.
                if re.fullmatch(r'-?[0-9]+|[0-9]+UL',expr):
                    literals.add(m[1])
                temps[m[1]]=expr if re.fullmatch(r'[\w.@<>, \[\]]+',expr)else'('+expr+')'
            else:
                field=next((f for f in self.fields.values()if f.get('target')==m[1]),None)
                if field is None or m[1]in assigned:raise ValueError('Object IR field initializer target is not a unique owner field')
                assigned.add(m[1]);result.append(dict(name=m[1],expression=expr))
        if set(temps)-set(uses) or not result:raise ValueError('Object IR field initializer leaves an unused evaluation')
        self.moved_temps.update(temps)
        return result

    def discarded_receiver(self, c,v):
        # IL2CPP may pass literal zero for the unused receiver of a direct call.
        # Keep the operand evaluation and discard only a proved dead entry value.
        # An i32 loop index or enum can occupy the register too. Only a literal
        # or an already evaluated local may disappear at the managed call site.
        word_local = (v.storage in ('i32','int','uint','bool','char','byte','sbyte','short','ushort') or v.storage=='enum' and v.source_type_index is not None
                      ) and re.fullmatch(r'@?[A-Za-z_]\w*',v.text)
        literal = v.storage=='i32' and v.constant is not None and re.fullmatch(r'-?\d+',v.text)
        frame_base = self.object_abi and self.frame and v.identity == 'frame' and v.constant == 0
        # Loading the address of an incoming ref/out parameter never reads the referenced value.
        parameter_address = self.object_abi and v.identity == 'parameter-address' and v.parameter_location is not None
        discarded = v.storage == 'reference' or literal or word_local or frame_base or parameter_address
        return bool(c.get('receiverUnused')
                    and (not c.get('virtual') or c.get('sealedDispatch') and c['evidence'].get('directFinalReceiver'))
                    and not c.get('invoker') and not c.get('constructor') and discarded
                    and v.interior is None and v.allocation is None and v.element is None)

    def can_use_current_receiver(self, c,v):
        return not self.static and self.owner_index is not None and c.get('receiverTypeIndex')==self.owner_index and self.discarded_receiver(c,v)

    def captured_receiver(self, c,v):
        # A compiler-generated state machine reaches its enclosing instance only through `<>4__this` (a name C# reserves).
        # When the callee is proven not to read its receiver and the caller passed a dead word, the managed call is
        # spelled on that captured instance: `this.<>4__this.M(...)`, which the original iterator body could only mean.
        if self.static or not self.object_abi or self.owner_index is None or not self.discarded_receiver(c,v):return None
        want=c.get('receiverTypeIndex')
        found=[(offset,m) for offset,m in (self.fields or {}).items() if isinstance(m,dict) and m.get('sourceName')=='<>4__this'
               and m.get('declaringTypeIndex')==self.owner_index and want is not None and m.get('typeDefinitionIndex')==want
               and m.get('storage')=='reference' and m.get('target')]
        return found[0] if len(found)==1 else None

    def unused_reference_argument(self, c,n,v,p):
        # Only wasm32 references with a proved dead entry parameter. Preserve
        # the earlier operand evaluation; pending objects/pointers cannot escape.
        return bool(self.object_abi and n in c.get('unusedReferenceParameters',[])and not c.get('invoker')and not c.get('constructor')and p['storage']=='reference'and not p.get('byRef')and v.interior is None and v.allocation is None and v.element is None and v.storage in ('reference','i32','int','uint','enum','bool','char','sbyte','byte','short','ushort'))

    def unused_entry_word(self, target, index, value, formal):
        """Prove a substituted native word is dead at the exact managed call."""
        if (not self.object_abi or not self.unused_word_argument or not target.get('exactEntryArguments')
                or not target.get('methodInfoParameter', True)
                or any(target.get(flag) for flag in ('callAdapter', 'forwardedCall', 'invoker',
                       'genericSpecification', 'tableAliasEvidence', 'virtual', 'constructor',
                       'propertyKind', 'eventAccessor', 'operatorToken', 'unaryOperatorToken', 'conversionOperator'))
                or formal.get('byRef') or formal['storage'] not in self.integral_storage + ('bool', 'reference')
                or not csharp_type(formal.get('type', ''))):
            return None
        if value.identity == 'frame':
            if not self.frame or value.constant is None or not 0 <= value.constant < self.frame['size']:
                return None
        elif (target['static'] or value.storage != 'reference' or formal['storage'] == 'reference'
                or value.interior is not None or value.allocation is not None or value.element is not None
                or value.parameter_location is not None or not re.fullmatch(r'@?[A-Za-z_]\w*', value.text)):
            return None
        native_index = index + int(not target['static'])
        source = target['evidence']
        if self.unused_word_argument(source.get('segmentSha256'), source.get('functionIndex'),
                                     source.get('sha256'), native_index):
            return native_index

    def prefilter_folded(self, target,stack):
        kept=[]
        for choice,declaring,callee_static,count,constructor in target['foldedLazy']:
            depth=count+2-int(callee_static)   # receiver (instance), parameters, MethodInfo
            if len(stack)<depth:continue
            if not callee_static:
                v=stack[-depth]
                if constructor:
                    # An unconstructed allocation already has its exact TypeDef.
                    # A constructor on this may only target the immediate base.
                    fresh = v.storage == 'pending' and v.source_type_index == declaring
                    base = (not count and self.constructor_kind == '.ctor' and v.identity == 'owner'
                            and v.text == 'this' and self.matches_base_constructor(dict(receiverTypeIndex=declaring)))
                    if not (fresh or base):
                        continue
                elif not(not self.static and self.owner_index==declaring)and (v.storage!='reference' or v.source_type_index is None or not (self.receiver_compatible and self.receiver_compatible(v.source_type_index,declaring))):continue
            kept.append(choice)
            if len(kept)>64:raise ValueError('State IR call target is not uniquely bound to source metadata: callee function shared by several methods (receiver admits too many)')
        built=[t for t in (target['bind'](c)for c in kept)if t]
        if not built:raise ValueError('State IR call target is not uniquely bound to source metadata: callee function shared by several methods (receiver admits none of '+str(target['foldedIdentities'])+')')
        return built

    def select_table_constructor(self, bind, stack):
        if len(stack) < 2:
            return None
        receiver = stack[-2]
        if receiver.interior is not None:
            return None
        if receiver.storage == 'pending' and receiver.generic_definition is None:
            return bind(receiver.source_type_index)
        if (not self.static and self.constructor_kind == '.ctor' and receiver.storage == 'reference'
                and receiver.identity == 'owner' and receiver.text in self.this_names
                and type(self.base_constructor_of) is int):
            return bind(self.base_constructor_of)
        return None

    def slot_type(self, v):
        # C# type of a value stored into an untyped scratch-frame offset (floats keep scratch words).
        # Constants keep the scratch-word path (zero-filled struct components are read back as floats).
        if v.interior is not None or v.allocation is not None or v.constant is not None or v.identity in ('opaque','frame','returnptr'):return None
        if v.storage=='i32':return dict(identity='int',storage='int',type='int')
        if v.storage in ('int','uint','bool','char','byte','sbyte','short','ushort','double'):return dict(identity=v.identity,storage=v.storage,type=v.type or v.storage)
        if v.storage=='enum' and v.type:return dict(identity=v.identity,storage='enum',type=v.type,typeDefinitionIndex=v.source_type_index)
        if v.storage=='reference' and v.type:return dict(identity=v.identity,storage='reference',type=v.type,typeDefinitionIndex=v.source_type_index,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments)
        return None

    def same_rows(self, callee,caller):
        if len(callee)!=len(caller):return False
        for a,b in zip(callee,caller):
            if a[0]!=b[0]:return False
            if a[0]in (0x02,0x03,0x04):
                if not (self.same_rows(a[1],b[1])and self.same_rows(a[2],b[2])):return False
            elif tuple(a)!=tuple(b):return False
        return True

    def inline_at(self, receiver,local,index,rows,after_tee=False,preceding=None,loaded=False):
        # Match the original receiver body at its local read. The binder requires an access
        # that the caller could not express as a direct field operation.
        if receiver.interior is not None or receiver.allocation is not None:return None
        matches=[]
        for c in self.inline_bodies(receiver.source_type_index):
            if loaded:
                # The receiver is the value just loaded at rows[index]: only a void callee whose single `this`
                # read is its first instruction can be matched without a caller local.
                if (c['result']['identity']!='void' or any(c.get(k) for k in ('selectedFieldStores','guardedSetter','conjunction','coalescedFields','shortCircuitGetter','literalPrefix','inverseComparison'))
                        or c['nodes'][:1]!=[(0x20,0)] or this_reads(c['nodes'])!=1):
                    continue
                c=dict(c,nodes=[tuple(rows[index])]+c['nodes'][1:])
            if c.get('selectedFieldStores'):
                width=len(c['nodes'])
                count=len(c['parameters'])
                reads={}
                if (not after_tee and index and preceding is not None and preceding.storage=='i32'
                        and preceding.constant==c['nodes'][0][1] and
                        self.match_call(c['nodes'],rows[index-1:index+width-1],local,count,{},reads)):
                    if not self.general:
                        raise ValueError('Object IR inlined arguments require reaching definitions')
                    values=[self.reaching_inline_input(reads[k]) for k in range(1,count+1)]
                    if all(v is not None and v.interior is None and v.allocation is None
                           and v.storage in ('reference','int','uint','i32','bool','float','sbyte','byte','short','ushort','char','enum') for v in values):
                        proof=dict(guardLiteral=preceding.constant,receiverLocal=local,
                                   argumentOperands=[list(reads[k]) for k in range(1,count+1)])
                        matches.append((dict(c,arguments=values,consumedArgument=True,
                                             evidence=dict(c['evidence'],selectedFieldStores=proof)),width-1))
                continue
            if c.get('guardedSetter'):
                # Its first argument is already evaluated on the caller's stack. Match its
                # original read as well as the read inside the conditional store.
                width=len(c['nodes'])
                if (not after_tee and index and preceding is not None and rows[index-1][0] in (0x20,0x41)
                        and self.match_call(c['nodes'],rows[index-1:index+width-1],local,1,{})):
                    matches.append((dict(c,arguments=[preceding],consumedArgument=True),width-1))
                continue
            if c.get('conjunction'):
                from .wasm_inlined_effects import conjunction_region
                result=conjunction_region(rows,index,local,c['conjunction'])
                if result is not None:
                    matches.append((dict(c,resultLocal=result,arguments=[]),3))
                continue
            if c.get('coalescedFields') and not after_tee:
                from .wasm_inlined_effects import coalesced_region
                result=coalesced_region(rows,index,local,c['coalescedFields'])
                if result is not None:
                    dest,width=result
                    matches.append((dict(c,resultLocal=dest,arguments=[]),width))
                    continue
            if c.get('shortCircuitGetter'):continue
            if after_tee:c=dict(c,nodes=[(0x22,-1)]+c['nodes'][1:])   # callee `this` read = the tee (sentinel)
            width=len(c['nodes']);count=len(c.get('parameters',[]));mapping={};result_local=None
            if c.get('inverseComparison') and rows[index+width-1:index+width]==[(c['inverseComparison'],)]:
                c=dict(c,nodes=c['nodes'][:-1]+[(c['inverseComparison'],)],negatedPredicate=True)
            if not self.match_call(c['nodes'],rows[index:index+width],local,count,mapping):
                # The callee returns a temporary; the caller may keep that value in its own local.
                last=c['nodes'][-1];mapping={}
                if not(c['result']['identity']!='void' and last[0]==0x20 and last[1]>count and self.match_call(c['nodes'][:-1],rows[index:index+width-1],local,count,mapping)):continue
                result_local=mapping.get(('l',last[1]));width-=1
                if result_local is None:continue
            prefix = c.get('literalPrefix')
            if prefix and (index<2 or not self.match_call(prefix,rows[index-2:index],local,count,mapping)):
                continue
            args=[self.inline_argument(mapping.get(k))for k in range(1,count+1)]
            if None in args:continue
            matches.append((dict(c,arguments=args,resultLocal=result_local),width))
        if not matches:return None
        longest=max(w for _,w in matches);best=[c for c,w in matches if w==longest]
        best=[c for c in best if not c.get('negatedPredicate')] or best
        target=best[0]
        if len({c['metadataMethodIndex']for c in best})!=1:
            from .wasm_inlined_effects import equivalent_store_target
            target=equivalent_store_target(best)
        if not target or not self.receiver_compatible or not self.receiver_compatible(receiver.source_type_index,target['receiverTypeIndex']):return None
        return target,longest

    def inlined_call(self, base,row,index,rows):
        # Receiver on the stack, then a parameterless method's tail verbatim: a call to that method.
        if not self.inlined_methods or base.storage!='reference' or base.source_type_index is None or base.interior is not None or base.allocation is not None:return None
        if row[0]in (0x02,0x03,0x04):return None
        matches=[]
        predicates=[]
        for c in self.inlined_methods(base.source_type_index,tuple(row)):
            if 'nullableMemberLoads' in c:
                from .wasm_inlined_effects import nullable_return_width
                width=nullable_return_width(rows,index,c['nullableMemberLoads'])
                if width:matches.append((c,width))
            else:
                width=len(c['nodes'])
                if self.same_rows(c['nodes'],rows[index:index+width]):
                    matches.append((c,width))
                elif (c.get('predicateLoad') == tuple(row) and index+1 < len(rows)
                      and rows[index+1][0] in (0x04, 0x0d, 0x45)):
                    # if, br_if and eqz observe truth only. The raw field value must not escape.
                    predicates.append((dict(c, truthConsumer=rows[index+1][0]), 1))
        if not matches:
            matches = predicates
        if not matches:return None
        longest=max(w for _,w in matches);best=[c for c,w in matches if w==longest]
        if len({c['metadataMethodIndex']for c in best})!=1:return None
        if not self.receiver_compatible or not self.receiver_compatible(base.source_type_index,best[0]['receiverTypeIndex']):return None
        return best[0],longest

    def effect_call(self, base,index,rows):
        pass
        # A straight-line method of a closed generic receiver, inlined where the receiver local was read:
        # the run's effect on the receiver equals the method's, and its temporaries are dead outside it.
        if not self.inlined_effects or base.storage!='reference' or base.generic_definition is None or not base.generic_arguments:return None
        if base.members is not None or base.interior is not None or base.allocation is not None or not index or rows[index-1][0]not in (0x20,0x22):return None
        candidates=self.inlined_effects(base.generic_definition,base.generic_arguments)
        if not candidates:return None
        from .wasm_inlined_effects import inlined_region
        hit=inlined_region(rows,index,rows[index-1][1],candidates)
        if not hit:return None
        target,width,temporaries=hit;inside={id(r)for r in rows[index:index+width]}
        definitions, regions = self.def_web, self.webs
        if temporaries and not self.general:
            if self.effect_local_webs is None:
                try:
                    _, definitions, regions = local_webs(self.nodes)
                except ValueError:
                    definitions, regions = {}, {}
                self.effect_local_webs = definitions, regions
            definitions, regions = self.effect_local_webs
        for r in temporaries:
            w=definitions.get(id(r))
            if w is None or any(site not in inside for site in list(regions[w]['reads'])+list(regions[w]['writes'])):return None
        return target,width

    def reaching_inline_input(self, row):
        if row[0]!=0x20:
            return self.inline_argument(('const',row))
        w=self.use_web.get(id(row))
        if w is None:
            return None
        if self.webs[w]['reads'][id(row)]=={'entry'}:
            return self.entry_value(row[1])
        if self.web_kind(w)=='alias':
            return self.web_alias.get(w)
        d=self.variables.get(w)
        if not d or w in self.assumed:
            return None
        return Value(d['name'],d['identity'],d['storage'],type=d['type'],source_type_index=d.get('typeDefinitionIndex'))

    def match_call(self, callee,caller,local,count,mapping,reads=None):
        # Like match_inlined; callee parameters 1..count map consistently to a caller constant or local.
        if len(callee)!=len(caller):return False
        for a,b in zip(callee,caller):
            if a[0]in (0x02,0x03,0x04):
                if a[0]!=b[0] or not (self.match_call(a[1],b[1],local,count,mapping,reads) and self.match_call(a[2],b[2],local,count,mapping,reads)):return False
            elif a[0]==0x20 and 1<=a[1]<=count:
                operand=('local',b[1])if b[0]==0x20 else ('const',tuple(b))if b[0]in (0x41,0x42,0x43)else None
                if operand is None or mapping.setdefault(a[1],operand)!=operand:return False
                if reads is not None:
                    reads.setdefault(a[1],b)
            elif a[0]!=b[0]:return False
            elif a[0]==0x22 and a[1]==-1:
                if tuple(b)!=(0x22,local):return False
            elif a[0]in (0x20,0x21,0x22):
                want=local if a[1]==0 else mapping.setdefault(('l',a[1]),b[1])
                if b[1]!=want or a[1]!=0 and b[1]==local:return False
                if a[1]!=0 and sum(1 for k,v in mapping.items()if isinstance(k,tuple)and v==b[1])>1:return False
            elif tuple(a)!=tuple(b):return False
        return True

    def predicate_call(self, rows,index):
        # Compare the zero initializer, entire short-circuit block and result read together.
        region=rows[index:index+4]
        if (len(region)!=4 or region[0]!=(0x41,0) or region[1][0]!=0x21 or region[2][0]!=0x02
                or region[3]!=(0x20,region[1][1]) or not region[2][1] or region[2][1][0][0]!=0x20):
            return None
        read=region[2][1][0]
        local=read[1]
        if local==region[1][1]:return None
        if self.general:
            w=self.use_web.get(id(read))
            if w is None:return None
            receiver=self.web_alias.get(w)
            if receiver is None:
                origins=self.webs[w]['reads'][id(read)]
                if len(origins)!=1:return None
                origin=next(iter(origins))
                receiver=self.entry_value(local) if origin=='entry' and local==self.this_index and not self.static else self.definition_values.get((w,origin))
        else:
            receiver=self.aliases.get(local)
            if receiver is None and local==self.this_index and not self.static:receiver=self.entry_value(local)
        if (not receiver or receiver.storage!='reference' or receiver.source_type_index is None
                or receiver.interior is not None or receiver.allocation is not None):
            return None
        matches=[c for c in self.inline_bodies(receiver.source_type_index) if c.get('shortCircuitGetter')
                 and self.match_call(c['nodes'],region,local,0,{})]
        if len(matches)==1:
            return receiver,matches[0],region

    def bind_local_result(self, local,region,result,out):
        # The skipped region's last writes to `local` hold the call result afterwards.
        if not self.general:
            self.aliases[local]=result;return
        def defs(rows):
            for r in rows:
                if r[0]in (0x21,0x22) and r[1]==local:yield r
                elif r[0]in (0x02,0x03,0x04):yield from defs(r[1]);yield from defs(r[2])
        webs_hit={self.def_web[id(r)]for r in defs(region)if id(r)in self.def_web}
        if not webs_hit:raise ValueError('Object IR inlined result local has no definition')
        for w in webs_hit:
            if self.web_kind(w)=='alias':
                self.web_alias[w]=self.bind_alias(w,result,out,'greaAlias'+str(self.ordinal)+'_'+str(self.web_numbers[w]))if self.webs[w].get('crossesScope')else result
            else:
                d=self.declare(w,result);out.append(d['name']+' = '+self.assign(w,d,result)+';')
                for r in defs(region):
                    if self.def_web.get(id(r))==w:self.remember_definition(w,self.webs[w]['writes'][id(r)],result,d)

    def inline_argument(self, operand):
        # Caller constant, `this`, or an unmodified caller parameter.
        if operand is None:return None
        kind,item=operand
        if kind=='const':
            op,value=item
            if op==0x41:return Value(str(value),'i32','i32',constant=value)
            if op==0x43:return Value('System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%value,'float','float')
            return None
        if item in self.assigned_locals:return None   # the local was reused for another value
        if item==self.this_index and not self.static:return Value('this','owner','reference',self.fields,type=self.owner_type,source_type_index=self.owner_index)
        i=item-(0 if self.static else 1)-int(self.hidden)
        if item>=self.first_local or not 0<=i<len(self.parameters) or item in self.assigned_locals:return None
        p=self.parameters[i]
        if self.object_abi and p.get('scalarAbiField'):return self.entry_value(item)
        return Value('@'+p['name'].lstrip('@'),p['identity'],p['storage'],root=-5,type=p.get('type'),source_type_index=p.get('typeDefinitionIndex'))

    def match_inlined(self, callee,caller,local,mapping):
        # Instruction-exact match of an inlined body: callee local 0 is `local`, other callee locals
        # map one-to-one onto caller locals; everything else (constants, calls, offsets) is identical.
        if len(callee)!=len(caller):return False
        for a,b in zip(callee,caller):
            if a[0]!=b[0]:return False
            if a[0]in (0x02,0x03,0x04):
                if not (self.match_inlined(a[1],b[1],local,mapping) and self.match_inlined(a[2],b[2],local,mapping)):return False
            elif a[0]in (0x20,0x21,0x22):
                want=local if a[1]==0 else mapping.setdefault(a[1],b[1])
                if b[1]!=want or a[1]!=0 and b[1]==local or a[1]!=0 and sum(v==b[1]for v in mapping.values())>1:return False
            elif tuple(a)!=tuple(b):return False
        return True

    def aliased_fresh_constructor(self, rows,start,receiver,body):
        from .wasm_store_constructors import LOADS
        if not body.get('initializesFreshFields') or rows[start:start+1] != [(0x20,receiver)]:
            return None
        if start+1 >= len(rows) or rows[start+1][0] != 0x21:
            return None
        alias = rows[start+1][1]
        begin = start+2
        if (begin+2 < len(rows) and rows[begin][0] == 0x20 and rows[begin][1] not in (alias,receiver)
                and rows[begin+1][0] in LOADS and rows[begin+2][0] == 0x21 and rows[begin+2][1] not in (alias,receiver)):
            begin += 3  # Keep the caller's independent read and possible null exception.
        segment = rows[begin:begin+len(body['nodes'])]
        if not self.match_inlined(body['nodes'],segment,alias,{}):
            return None
        inside = {id(row) for row in segment}
        definitions, webs = self.def_web, self.webs
        if not self.general and any(row[0] == 0x21 for row in segment):
            # The structured pass normally needs no local webs. Prove the
            # inlined constructor's scratch writes dead before eliding them.
            from .wasm_state_ir_values import local_webs
            _, definitions, webs = local_webs(self.all_nodes)
        for row in segment:
            if row[0] == 0x21:
                web = webs.get(definitions.get(id(row)))
                if not web:
                    return None
                definition = web['writes'][id(row)]
                if any(read not in inside and definition in origins for read,origins in web['reads'].items()):
                    return None
        return begin

    def static_aliases(self, fits):
        # Plain static declarations that differ only in their owner: one name, one parameter and result
        # list, one registered body. No receiver, generic context or virtual slot can tell them apart.
        def shape(c):
            return (c['name'],tuple((q.get('identity'),q.get('type'),q.get('byRef'))for q in c['parameters']),c['result'].get('identity'),c['result'].get('type'))
        def body(c):
            e=c.get('evidence')or{}
            return e.get('segmentSha256'),e.get('functionIndex'),e.get('sha256')
        if any(not c['static'] or c.get('constructor') or c.get('genericSpecification') or c.get('receiverClassArguments') or c.get('callAdapter')
               or c.get('virtual') or c.get('tableAliasEvidence') or c.get('foldedLazy') or None in body(c)for c in fits):return None
        if len({shape(c)for c in fits})!=1 or len({body(c)for c in fits})!=1 or len({c['metadataMethodIndex']for c in fits})!=len(fits):return None
        # Any declaration behaves the same; prefer one in the caller's own namespace, which the caller's assembly can
        # name (another assembly's identical copy may not be referenced), else the lowest metadata index.
        namespace=(self.owner_type or '').rpartition('.')[0]
        local=[c for c in fits if (c.get('owner') or '').rpartition('.')[0]==namespace] if namespace else []
        return min(local or fits,key=lambda c:c['metadataMethodIndex'])

    def equivalent_direct_instance(self, fits, stack):
        if not all(c.get('sameOwnerDirectAliases') for c in fits):
            return None
        ordered = sorted(fits, key=lambda c: c['metadataMethodIndex'])
        aliases = [c['metadataMethodIndex'] for c in ordered]
        first = ordered[0]

        def receiver_and_body(c):
            source = c['evidence']
            return (c['owner'], c['receiverTypeIndex'], source['segmentSha256'], source['functionIndex'], source['sha256'])

        if not all(c['sameOwnerDirectAliases'] == aliases and c.get('methodInfoUnused')
                   and c.get('methodInfoParameter', True) and not c['static'] and not c.get('virtual')
                   and receiver_and_body(c) == receiver_and_body(first) and c['result'] == first['result']
                   for c in ordered):
            return None
        parameters = [c['parameters'] for c in ordered]
        nominal_shapes = [tuple((p['identity'], p['type'], p.get('byRef')) for p in ps) for ps in parameters]
        if all(shape == nominal_shapes[0] for shape in nominal_shapes):
            return first, 'identical-parameters'
        # An enum with a registered Int32/UInt32 payload and a full-width
        # integer have identical physical arguments. Require exact source
        # types at the positions where the declarations differ. A raw WASM
        # i32 can use an Int32 parameter without any normalization.
        count = len(parameters[0])
        if any(len(ps) != count for ps in parameters):
            return None
        differing = {}
        for index, lane in enumerate(zip(*parameters)):
            if all(p == lane[0] for p in lane):
                continue
            if not all(not (p.get('byRef') or p.get('scalarAbiField') or p.get('components') or p.get('frameValueBytes'))
                       and (p['storage'] in ('int', 'uint')
                            or p['storage'] == 'enum' and p.get('enumUnderlying') in ('int', 'uint')
                            and p.get('enumLayout', {}).get('underlyingKind') in (8, 9))
                       for p in lane):
                return None
            differing[index] = stack[index-count-1]
        exact = [c for c in ordered if all(
            v.identity == c['parameters'][index]['identity']
            or v.storage == 'i32' and c['parameters'][index]['storage'] == 'int'
            for index, v in differing.items())]
        return (exact[0], 'full-width-word-parameters') if len(exact) == 1 else None

    def direct_folded_body(self, candidates, function):
        if function is None or not self.object_abi:
            return False
        physical = {(c['evidence'].get('segmentSha256'), c['evidence'].get('sha256'),
                     c['evidence'].get('functionIndex')) for c in candidates}
        if len(physical) != 1:
            return False
        segment, digest, index = next(iter(physical))
        return bool(segment and digest and index == function)

    def parameterized_base_arguments(self, target, values):
        if not target.get('methodInfoUnused') or not target.get('methodInfoParameter', True):
            return None
        arguments = []
        for value, formal in zip(values, target['parameters']):
            name = csharp_type(formal.get('type') or '')
            if (not name or formal.get('byRef') or formal.get('components') or formal.get('frameValueBytes')
                    or formal.get('scalarAbiField') or value.interior is not None or value.allocation is not None):
                return None
            key = value.reference_key
            if isinstance(key, tuple) and key[0] == 'parameter' and 1 <= key[1] <= len(self.parameters):
                original = self.parameters[key[1]-1]
                if (original.get('byRef') or value.text != '@'+original['name'].lstrip('@')
                        or value.identity != formal['identity'] or value.type != formal['type']):
                    return None
            elif value.storage != 'i32' or value.constant is None or value.text != str(value.constant):
                return None
            elif (not self.fits_parameter(value, formal)
                  or value.constant != 0 and formal['storage'] not in ('int', 'uint')
                  and not (formal['storage'] == 'enum' and formal.get('enumUnderlying') in ('int', 'uint'))):
                return None
            arguments.append((name, value, formal))
        return arguments

    def folded_parameterized_base_target(self, candidates, stack, function):
        if (self.constructor_kind != '.ctor' or self.static or type(self.base_constructor_of) is not int
                or not self.direct_folded_body(candidates, function)):
            return None
        matching = []
        for c in candidates:
            if (not c.get('constructor') or c['static'] or c.get('genericSpecification')
                    or c.get('receiverClassArguments') or c.get('callAdapter')
                    or not c['parameters'] or not self.matches_base_constructor(c)):
                continue
            depth = len(c['parameters']) + 2
            if len(stack) != depth:
                continue
            receiver = stack[0]
            if (receiver.identity == 'owner' and receiver.text in self.this_names
                    and receiver.storage == 'reference' and receiver.interior is None):
                matching.append(c)
        if len(matching) != 1 or self.parameterized_base_arguments(matching[0], stack[1:-1]) is None:
            return None
        return dict(matching[0], parameterizedBaseConstructor=True)

    def folded_aggregate_target(self, candidates, stack, function):
        """Select a direct call's declaration before validating the private frame."""
        aggregate_table = (function is None and len(candidates) == 1
                           and candidates[0].get('foldedAggregateTableReceiver'))
        if not (aggregate_table or self.direct_folded_body(candidates, function)):
            return None

        def buffer(v):
            return v.storage == 'pointer' and v.identity in ('frame', 'returnptr') and v.interior is None

        def argument(v, p):
            if p.get('byRef'):
                return v.storage == 'pointer'
            if p.get('components') or p.get('frameValueBytes'):
                # A raw scratch address does not distinguish two record types.
                # The normal argument lowering will validate the selected layout.
                return buffer(v) or v.identity == p['identity'] and v.interior is None
            return self.fits_parameter(v, p)

        matches = []
        erased = []
        for c in candidates:
            if (not c.get('methodInfoParameter', True)
                    or any(c.get(k) for k in ('invoker', 'forwardedCall', 'callAdapter', 'genericSpecification',
                                              'receiverClassArguments', 'constructor'))
                    or c.get('tableAliasEvidence') and not aggregate_table):
                return None
            ps, ret = c['parameters'], c['result']
            hidden = bool(ret.get('components') or ret.get('frameValueBytes'))
            receiver = not c['static']
            depth = int(hidden) + int(receiver) + len(ps) + 1
            if len(stack) < depth:
                continue
            operands = stack[-depth:]
            if hidden and not buffer(operands[0]):
                continue
            erased_receiver = False
            if receiver:
                v = operands[int(hidden)]
                if aggregate_table and (self.static or v.text not in self.this_names):
                    continue
                if v.storage == 'reference':
                    owner = c['receiverTypeIndex']
                    if (v.interior is not None or v.allocation is not None
                            or not (v.source_type_index == owner or
                                    self.receiver_compatible and v.source_type_index is not None
                                    and self.receiver_compatible(v.source_type_index, owner))):
                        continue
                elif c.get('foldedAggregateUnusedReceiver') and self.can_use_current_receiver(c, v):
                    erased_receiver = True
                elif not (v.storage == 'pointer' or self.can_use_current_receiver(c, v)):
                    continue
            if all(argument(v, p) for v, p in zip(operands[int(hidden)+int(receiver):-1], ps)):
                candidate = (c, operands, hidden, erased_receiver)
                matches.append(candidate)
                if erased_receiver:
                    erased.append(candidate)
        if erased:
            # A dead entry receiver can be replaced by the current instance.
            # Keep ambiguity with other ABI interpretations, even if they also
            # accept the same scratch address as a result or value receiver.
            first = erased[0][0]
            if not all(not c['static'] and not c.get('virtual') and c['parameters'] == first['parameters']
                       and c['result'] == first['result'] for c in candidates):
                return None
            matches = erased
        if len(matches) != 1:
            return None
        target, operands, hidden, erased_receiver = matches[0]
        if not (hidden or any(p.get('components') or p.get('frameValueBytes') or p.get('byRef')
                              for p in target['parameters'])):
            return None
        if (not target.get('methodInfoUnused') or target.get('virtual')
                or target.get('operatorToken') or target.get('unaryOperatorToken')
                or target.get('conversionOperator') or target.get('eventAccessor')
                or target.get('propertyIndexParameters')):
            return None
        if target['static']:
            if target['receiverTypeIndex'] != self.owner_index:
                return None
        elif not erased_receiver:
            v = operands[int(hidden)]
            if (v.storage != 'reference' or v.source_type_index != target['receiverTypeIndex']
                    or csharp_type(v.type or '') != target['owner']
                    or target.get('receiverUnused') and v.text not in self.this_names
                    and not (type(v.reference_key) is int and v.reference_key in self.constructed_types)):
                return None
        self.evidence.append(dict(instruction=self.ordinal, kind='folded-aggregate-call',
                                 metadataMethodIndex=target['metadataMethodIndex'], source=target['evidence'],
                                 hiddenResult=hidden, candidates=sorted(c['metadataMethodIndex'] for c in candidates)))
        return dict(target, exactFoldedArguments=True)

    def folded_dead_word_target(self, candidates, stack, function):
        """A dead i32 operand can use a typed default without moving its evaluation."""
        if self.static or not self.unused_word_argument or not self.direct_folded_body(candidates, function):
            return None
        first = candidates[0]
        if any(c['parameters'] != first['parameters'] or c['result'] != first['result'] for c in candidates):
            return None
        matches = []
        for c in candidates:
            ps = c['parameters']
            if (c['static'] or c.get('virtual') or not c.get('methodInfoUnused')
                    or not c.get('methodInfoParameter', True) or len(stack) < len(ps) + 2
                    or any(c.get(k) for k in ('constructor', 'invoker', 'forwardedCall', 'callAdapter',
                                              'genericSpecification', 'receiverClassArguments', 'tableAliasEvidence',
                                              'operatorToken', 'unaryOperatorToken', 'conversionOperator',
                                              'eventAccessor', 'propertyKind'))
                    or any(p.get('byRef') or p.get('components') or p.get('frameValueBytes') for p in [*ps, c['result']])):
                continue
            receiver = stack[-len(ps)-2]
            if (receiver.storage != 'reference' or receiver.text not in self.this_names
                    or receiver.interior is not None or receiver.source_type_index != c['receiverTypeIndex']):
                continue
            dead = {}
            for n, (v, p) in enumerate(zip(stack[len(stack)-len(ps)-1:-1], ps), start=1):
                if self.fits_parameter(v, p) or self.unused_reference_argument(c, n-1, v, p):
                    continue
                if not self.folded_dead_word_operand(v, p, c['evidence'], n):
                    break
                dead[n-1] = n
            else:
                matches.append((c, dead))
        if len(matches) == 1 and matches[0][1]:
            c, dead = matches[0]
            return dict(c, foldedDeadWordArguments=dead, exactFoldedArguments=True)
        return None

    def folded_dead_word_operand(self, value, parameter, source, index):
        if (parameter['storage'] not in ('int', 'uint', 'char', 'byte', 'sbyte', 'short', 'ushort', 'bool', 'enum')
                or parameter.get('scalarAbiField') or value.interior is not None or value.allocation is not None
                or value.element is not None):
            return False
        # The address of the private frame and a captured local need no
        # additional evaluation. Other expressions may still trap when read.
        if not (value.identity == 'frame' and value.constant == 0
                or value.storage == 'reference' and re.fullmatch(r'@?[A-Za-z_]\w*', value.text)):
            return False
        return self.unused_word_argument(source['segmentSha256'], source['functionIndex'], source['sha256'], index)

    def folded_reaching_receiver(self, target, stack):
        binder = target.get('bindReachingReceivers')
        arity = target.get('reachingReceiverArity', 0)
        if not binder or not 2 <= arity <= len(stack):
            return None
        receiver = stack[-arity]
        origins = receiver.reaching_references
        merged = receiver.source_type_index
        if (receiver.storage != 'reference' or receiver.interior is not None or receiver.element is not None
                or receiver.allocation is not None or merged is None or receiver.generic_definition is not None
                or not re.fullmatch(r'@?[A-Za-z_]\w*', receiver.text)
                or not receiver.merged_reference_read or not 2 <= len(origins) <= 32
                or any(o is None or o.get('typeDefinitionIndex') in (None, merged)
                       or o.get('genericDefinitionIndex') is not None for o in origins)):
            return None
        if not hasattr(self, 'folded_nonnull_reads'):
            from .wasm_call_receiver_flow import checked_local_reads
            self.folded_nonnull_reads = checked_local_reads(self.nodes)
        if receiver.merged_reference_read not in self.folded_nonnull_reads:
            return None
        types = tuple(sorted({o['typeDefinitionIndex'] for o in origins}))
        try:
            cases = binder(types, merged)
        except (ValueError, IndexError, KeyError):
            return None
        if not cases:
            return None
        first = cases[0]
        params, result = first['parameters'], first['result']
        if (result['identity'] == 'void' or len(params)+2 != arity
                or any(p.get(k) for p in [*params, result]
                       for k in ('byRef', 'components', 'frameValueBytes', 'scalarAbiField'))
                or any(c['name'] != first['name'] or c['parameters'] != params or c['result'] != result
                       or any(c.get(k) for k in ('constructor', 'operatorToken', 'propertyKind', 'eventAccessor',
                                                 'invoker', 'forwardedCall', 'callAdapter', 'genericSpecification'))
                       for c in cases)
                or not all(self.fits_parameter(v, p) for v, p in zip(stack[len(stack)-arity+1:-1], params))):
            return None
        return dict(first, foldedReceiverCases=cases, exactFoldedArguments=True)

    def choose_folded(self, candidates,stack,equivalent_initialization, *, direct_function=None):
        # Identical bodies merged by Binaryen (static and instance alike): the static types of the
        # receiver and arguments on the stack must admit exactly one declaration.
        fits=[]
        fallback=[]
        # A hidden result pointer and by-value record operands do not identify
        # an overload. When *all* declarations have the same physical body and
        # nominal signature, normal call lowering can verify the frame contents.
        first = candidates[0]
        hidden_alias = equivalent_initialization and (first['result'].get('components') or first['result'].get('frameValueBytes')) and self.static_aliases(candidates)
        if hidden_alias and all(c['result']==first['result'] and c['parameters']==first['parameters']
                                and not c.get('invoker') and c.get('methodInfoUnused') and c.get('methodInfoParameter',True) for c in candidates):
            depth = len(first['parameters']) + 2
            if len(stack)>=depth and stack[-depth].identity in ('frame','returnptr'):
                fits=list(candidates)
        for c in (() if fits else candidates):
            if c.get('invoker') or c.get('constructor') and c['static']:continue
            if c.get('constructor') and self.matches_base_constructor(c) and not c['parameters']:
                at=len(stack)-1-(1 if c.get('methodInfoParameter',True)else 0)
                if at>=0 and stack[at].text=='this':fits.append(c)
                continue
            mi=1 if c.get('methodInfoParameter',True)else 0;n=len(c['parameters']);depth=n+mi+(0 if c['static']else 1)
            if len(stack)<depth or c['result'].get('components'):continue
            values=stack[len(stack)-depth:len(stack)-mi]
            fallback_receiver = False
            if not c['static']:
                v=values.pop(0)
                unused_receiver = (c.get('foldedUnusedReceiver') and c.get('methodInfoUnused')
                                   and v.storage != 'reference' and self.can_use_current_receiver(c, v))
                if c.get('foldedBaseTableReceiver'):
                    if self.static or v.identity != 'owner' or v.text != 'this' or v.interior is not None:
                        continue
                    fallback_receiver = True
                elif unused_receiver:
                    fallback_receiver = True
                if not unused_receiver and c.get('exactTableAliasReceiver') and (
                        v.storage != 'reference' or v.source_type_index != c['receiverTypeIndex']
                        or csharp_type(v.type or '') != c['owner']
                        or c.get('receiverUnused') and v.text not in self.this_names
                        and not (type(v.reference_key) is int and v.reference_key in self.constructed_types)):
                    continue
                if not unused_receiver and 'inaccessibleTableReceiver' in c:
                    if (v.storage != 'reference' or v.source_type_index is None or not self.receiver_compatible
                            or self.receiver_compatible(v.source_type_index,c['inaccessibleTableReceiver'])
                            or not self.receiver_compatible(v.source_type_index,c['receiverTypeIndex'])):
                        continue
                if c.get('constructor'):
                    if not (v.storage=='pending' and v.source_type_index is not None and v.source_type_index==c.get('receiverTypeIndex')):continue
                elif not fallback_receiver and (v.storage!='reference' or v.interior is not None):continue
                elif not (c.get('tableAliasEvidence',{}).get('nominal') and v.identity==c.get('receiverIdentity') or c.get('receiverTypeName') and v.type and csharp_type(v.type)==c['receiverTypeName'] or v.source_type_index is not None and self.receiver_compatible and self.receiver_compatible(v.source_type_index,c.get('receiverTypeIndex')) or self.can_use_current_receiver(c,v)):continue
            if all(self.fits_parameter(v,p)or self.unused_reference_argument(c,n,v,p)for n,(v,p)in enumerate(zip(values,c['parameters']))):
                (fallback if fallback_receiver else fits).append(c)
        if not fits:
            fits = fallback
        if not fits:
            target = (self.folded_parameterized_base_target(candidates, stack, direct_function)
                      or self.folded_aggregate_target(candidates, stack, direct_function)
                      or self.folded_dead_word_target(candidates, stack, direct_function))
            if target:
                fits = [target]
        # The original slot remains the first identity evidence if admissible.
        nominal=[c for c in fits if c.get('tableAliasEvidence',{}).get('nominal')]
        if nominal:fits=nominal
        if len(fits)>1 and len({(c['name'],c['static'],tuple(p.get('type')for p in c['parameters']))for c in fits})==1 and self.receiver_compatible and not fits[0]['static']:
            # Same-signature declarations along one inheritance chain (hiding): C# lookup on the
            # static receiver type binds the most derived one, and the bodies are identical.
            derived=[c for c in fits if all(self.receiver_compatible(c['receiverTypeIndex'],o['receiverTypeIndex'])for o in fits)]
            if len(derived)==1:fits=derived
        alias=self.static_aliases(fits)if len(fits)>1 else None
        if alias:
            # Decided 2026-11-18: nothing in the binary names one of these declarations, and the call
            # behaves the same through any of them. Bind the lowest metadata index and keep them all.
            self.evidence.append(dict(instruction=self.ordinal,kind='folded-static-alias-selected-by-lowest-index',metadataMethodIndex=alias['metadataMethodIndex'],
                                 aliases=sorted(c['metadataMethodIndex']for c in fits),owners=sorted(c['owner']for c in fits),source=alias['evidence'],identities=len(candidates)))
            return alias
        equivalent = self.equivalent_direct_instance(fits, stack) if len(fits) > 1 else None
        if equivalent:
            selected, proof = equivalent
            self.evidence.append(dict(instruction=self.ordinal,kind='equivalent-direct-instance-methods',
                                 metadataMethodIndex=selected['metadataMethodIndex'],source=selected['evidence'],binding=proof,
                                 declarations=[dict(name=c['name'],metadataMethodIndex=c['metadataMethodIndex'],
                                                    slot=c['evidence']['slot']) for c in sorted(fits,key=lambda c:c['metadataMethodIndex'])]))
            return selected
        if len(fits)!=1:raise ValueError('State IR call target is not uniquely bound to source metadata: callee function shared by several methods (types admit '+str(len(fits))+' of '+str(len(candidates))+')')
        self.evidence.append(dict(instruction=self.ordinal,kind='folded-callee-selected-by-types',metadataMethodIndex=fits[0]['metadataMethodIndex'],identities=len(candidates)))
        if fits[0].get('tableAliasEvidence'):self.evidence.append(dict(instruction=self.ordinal,kind='original-table-function-alias',metadataMethodIndex=fits[0]['metadataMethodIndex'],**fits[0]['tableAliasEvidence']))
        return fits[0]

    def merged_method_load(self, reaching, tail):
        if not self.resolve_usage or not self.calls or not 2 <= len(reaching) <= 32:
            return ()
        if any(v is None or v.storage != 'i32' or v.constant is None for v in reaching):
            return ()
        if tail and tail[0][0] == 0x10:
            key = ('direct',tail[0][1],0)
        elif len(tail) == 2 and tail[0][0] == 0x41 and tail[1][0] == 0x11 and tail[1][2] == 0:
            key = ('indirect',tail[0][1],tail[1][1])
        else:
            return ()
        try:
            target = self.calls(key) if callable(self.calls) else self.calls.get(key)
        except (ValueError, KeyError):
            return ()
        if not target or not target.get('delegateConstructor'):
            return ()
        choices = []
        for address in sorted({v.constant for v in reaching}):
            try:
                usage = self.resolve_usage(address)
            except (ValueError, KeyError, IndexError):
                return ()
            if not usage or usage['kind'] != 'method-definition':
                return ()
            choices.append((address, usage['metadataMethodIndex']))
        return tuple(choices)

    def delegate_target(self, receiver,info,allocation):
        # IL2CPP: new D(target, (intptr_t)Method_RuntimeMethod_var) for C# `new D(x.Method)`.
        if info.identity!='method-info' or info.constant is None or not self.method_group:raise ValueError('Object IR delegate target is not a bound method definition')
        delegate_type=allocation.generic_definition if allocation.generic_definition is not None else allocation.source_type_index
        actual=receiver.generic_definition if info.method_usage is not None else receiver.source_type_index
        if actual is None and receiver.identity=='owner' and receiver.text=='this':
            actual=self.owner_index
        if info.method_usage is not None:
            if not self.method_spec_delegate:raise ValueError('Object IR delegate target is not a bound method definition')
            mg=self.method_spec_delegate(info.constant,actual,delegate_type,allocation.generic_arguments,info.method_usage,receiver.generic_arguments)
        else:
            try:
                mg=self.method_group(info.constant)
            except ValueError:
                if not self.delegate_overload:
                    raise
                mg=self.delegate_overload(info.constant,actual,delegate_type,allocation.generic_arguments)
        self.dependencies.add(mg['metadataMethodIndex'])
        binding=dict(instruction=self.ordinal,kind='delegate-target',metadataMethodIndex=mg['metadataMethodIndex'])
        if 'overloadBinding' in mg:
            binding['overloadBinding']=mg['overloadBinding']
        if 'genericMethodBinding' in mg:
            binding['genericMethodBinding']=mg['genericMethodBinding']
        self.evidence.append(binding)
        if mg['static']:
            if not (receiver.storage=='i32' and receiver.constant==0):raise ValueError('Object IR static delegate target has a receiver')
            return mg['owner']+'.@'+mg['name']
        if receiver.storage!='reference' or receiver.interior is not None or receiver.allocation is not None:raise ValueError('Object IR delegate receiver is not a managed reference')
        # A static layout's `owner` identity is relative to that layout, not
        # this method. Keep the actual loaded TypeDef through aliases/captures;
        # otherwise a cached closure is mistaken for the caller's `this`.
        if actual is None or not (self.receiver_compatible and self.receiver_compatible(actual,mg['declaringType'])):raise ValueError('Object IR delegate receiver type differs')
        if info.virtual_receiver is not None:
            # ldvirtftn: the delegate binds the override this very object has, which is C# `new D(x.M)`.
            looked=info.virtual_receiver
            if not (receiver.text==looked.text or receiver.reference_key is not None and receiver.reference_key==looked.reference_key):
                raise ValueError('Object IR virtual delegate target was looked up on another object')
            return receiver.text+'.@'+mg['name']
        if mg['virtual'] and not mg['sealed']:
            # ldftn on a virtual method without ldvirtftn is C# `base.M`.
            if receiver.text!='this' or mg['declaringType']==self.owner_index:raise ValueError('Object IR direct virtual delegate target requires base proof')
            return 'base.@'+mg['name']
        return receiver.text+'.@'+mg['name']

    def construct_delegate(self, receiver, info, allocation):
        prefix = 'new '+allocation.type+'('
        if not info.method_choices:
            return prefix+self.delegate_target(receiver, info, allocation)+')'
        selected = info.identity == 'selected-method-info'
        if not selected and (receiver.storage != 'i32' or receiver.constant != 0):
            raise ValueError('Merged method definition requires a static delegate target')
        # The numeric selector was captured at the original load. Construct just the selected
        # delegate here, after allocation and argument evaluation on the original path.
        alternatives = []
        for address, method in info.method_choices:
            target = Value('sourceMethodInfo', 'method-info', 'metadata', constant=method)
            alternatives.append((address, prefix+self.delegate_target(receiver, target, allocation)+')'))
        expression = alternatives[-1][1]
        for address, construction in reversed(alternatives[:-1]):
            expression = '('+info.text+' == '+str(address)+' ? '+construction+' : '+expression+')'
        if selected:
            self.evidence.append(dict(instruction=self.ordinal, kind='selected-delegate-target',
                                      choices=[dict(selector=a,metadataMethodIndex=m) for a,m in info.method_choices]))
        else:
            self.evidence.append(dict(instruction=self.ordinal, kind='merged-static-delegate-targets',
                                      choices=[dict(usageAddress=a,metadataMethodIndex=m) for a,m in info.method_choices]))
        return expression


def this_reads(nodes):
    """Reads of the callee receiver (`local.get 0`) in a structured body."""
    count=0
    for row in nodes:
        if row[0] in (0x02,0x03,0x04):
            count+=this_reads(row[1])+this_reads(row[2])
        elif row[0] in (0x20,0x22) and row[1]==0:
            count+=1
    return count
