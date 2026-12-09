"""Source-bound state member preparation; no invented owner types or inheritance."""
import hashlib
from collections import defaultdict
import json
import re
import struct
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned, source_evidence, function_table
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29, _scan_wasm
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, scalar, struct_accessor, resource_transition
from grea.recovery.code.wasm.wasm_state_delegates import recognize as delegate_binding
from grea.recovery.code.wasm.wasm_state_ir import lower as lower_state_ir
from grea.recovery.code.wasm.wasm_value_abi import scalar_record_field, wasm_type, operator_contract, record_components
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
from grea.recovery.code.wasm.owner_lowering import generated_field_name
from grea.recovery.code.wasm.iterator_owners import is_iterator_name


def type_spelling_matches(full, spelling):
    # Dump may qualify a nested type with its declaring type but omit namespace.
    # Identity still comes from raw metadata, never from this spelling match.
    if full == spelling or full.endswith('.' + spelling):return True
    # Generated display/lambda-cache classes render as Outer.GreaSourceType<index>.
    generated=re.fullmatch(r'(.*\.)?GreaSourceType\d+',full)
    return bool(generated) and bool(re.fullmatch(r'(?:[\w.]+\.)?<>c(?:__DisplayClass\d+_\d+)?',spelling))


from grea.recovery.code.wasm.source_signatures import split_arguments
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, class_arguments, type_key


def prepare(args,spec):
    manifest=safe(args.manifest);ids=spec['methods']
    if safe(manifest.parent/spec['metadata']['path']).stat().st_size > 128*1024**2 or safe(manifest.parent/spec['dump']['path']).stat().st_size > 128*1024**2:
        raise ValueError('State metadata or dump exceeds budget')
    if not isinstance(ids,list)or not 1<=len(ids)<=1024 or any(type(i)is not int or i<0 for i in ids)or len(set(ids))!=len(ids):raise ValueError('Distinct bounded state method selections required')
    raw=pinned(safe(manifest.parent/spec['metadata']['path']),spec['metadata']['sha256']);md=_metadata_v29(raw)
    if any(i>=len(md['methods'])for i in ids):raise ValueError('State method index outside source metadata')
    bindings=spec.get('stateBindings',[])
    if not isinstance(bindings,list)or len(bindings)>1024 or len({r['metadataMethodIndex']for r in bindings})!=len(bindings):raise ValueError('Distinct bounded state bindings required')
    if any(r['metadataMethodIndex']not in ids for r in bindings):raise ValueError('Binding is outside selected methods')
    owners={md['methods'][i]['declaringType']for i in ids}
    nested=spec.get('nestedStateTypes',[])
    if not isinstance(nested,list) or len(nested)>64 or any(type(i)is not int or not 0<=i<len(md['types'])for i in nested) or len(set(nested))!=len(nested):raise ValueError('Distinct bounded nested state types required')
    md,decl,_,functions=source_evidence(manifest.parent,spec,owners|set(nested))
    dump=pinned(safe(manifest.parent/spec['dump']['path']),spec['dump']['sha256']).decode('utf-8-sig')
    blocks={int(m[1]):block for block in re.split(r'^// Namespace: ',dump,flags=re.M)[1:]if(m:=re.search(r'// TypeDefIndex: (\d+)$',block,re.M))}
    image=DataImage();modules={};module_bytes={};segment_slots={};segments=spec['segments']
    if not 1<=len(segments)<=8 or sum(safe(manifest.parent/r['path']).stat().st_size for r in segments)>256*1024**2:raise ValueError('State source segment budget exceeded')
    for r in segments:
        path=safe(manifest.parent/r['path'])
        if path.stat().st_size>128*1024**2:raise ValueError('State source segment too large')
        data=pinned(path,r['sha256']);image.add(data);bodies,_,_=_scan_wasm(data);modules[r['sha256']]={x['functionIndex']:x for x in bodies};module_bytes[r['sha256']]=data
        segment_slots[r['sha256']]=function_table(data)
    from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
    enable_initial_memory(image,manifest.parent,spec)
    registration=spec['metadataRegistrationAddress'];resolver=Resolver(image,md,registration,raw,cache_types=True)
    from grea.recovery.code.wasm.target_api import load as load_target_api
    target_api,target_fields=load_target_api(spec,manifest.parent,raw,md,resolver)
    # Compiler-generated display/lambda-cache classes are rendered as Outer.GreaSourceType<index>
    # by owner candidates; source names here use the same spelling.
    source_name=resolver.name
    def rendered_name(ti):
        name=source_name(ti)
        if 0<=ti<len(md['types']) and re.fullmatch(r'<>c__DisplayClass\d+_\d+|<>c',md['types'][ti]['name']):
            return name.rsplit('.',1)[0]+'.GreaSourceType'+str(ti)
        return name
    resolver.name=rendered_name
    count,table=image.word(registration+40),image.word(registration+44)
    if count!=len(md['types'])or not table:raise ValueError('Field-offset source registration differs')
    type_count,type_table=image.word(registration+24),image.word(registration+28)
    array_elements={}
    primitives={1:'void',2:'bool',3:'char',4:'sbyte',5:'byte',6:'short',7:'ushort',8:'int',9:'uint',10:'long',11:'ulong',12:'float',13:'double',14:'string',24:'System.IntPtr',28:'object'}
    def substitute(td,generic,depth=0):
        # Close generic parameters nested inside instances and arrays (`List<T>` in Base<X>).
        if depth>16:raise ValueError('Generic substitution too deep')
        if 'genericParameterIndex'in td:
            arguments=generic[1 if td.get('methodParameter')else 0]
            if not 0<=td.get('number',-1)<len(arguments):raise ValueError('Generic parameter outside closed arguments')
            return arguments[td['number']]
        if 'definition'in td:
            args=[substitute(a,generic,depth+1)for a in td['arguments']]
            return dict(td,name=td['definition']['name']+'<'+','.join(a['name']for a in args)+'>',arguments=args)
        if 'element'in td and td['name'].endswith('[]'):
            e=substitute(td['element'],generic,depth+1);return dict(td,name=e['name']+'[]',element=e)
        return td
    closed_reference_arguments={}
    def closed_class_arguments(definition,value):
        from grea.recovery.code.wasm.generic_declarations import type_parameters
        return class_arguments(definition,value,resolver.type,lambda ti:len(type_parameters(raw,md['types'][ti])))
    def descriptor(index,owner,spelling=None,generic=None,by_ref=False):
        if not 0<=index<type_count:raise ValueError('Source type outside registration')
        addr=image.word(type_table+index*4);data=image.word(addr);bits=image.word(addr+4);kind=(bits>>16)&255
        by_ref_kind=None
        if bits&(1<<29):
            # A by-ref parameter: the caller passes a field/element address. PARAM_ATTRIBUTE_OUT
            # selects `out`; `in` (read-only reference) stays a separate gap.
            if not by_ref or bits&1 or kind in (19,30) and generic is None:raise ValueError('By-ref state values need a separate ABI')
            by_ref_kind='out'if bits&2 else'ref'
        if kind in (19,30) and generic is not None:
            parameter=resolver.type(addr);arguments=generic[1 if kind==30 else 0]
            if not 0<=parameter.get('number',-1)<len(arguments):raise ValueError('Generic parameter outside closed arguments')
            closed=closed_descriptor(arguments[parameter['number']],owner)
            return dict(closed,byRef=by_ref_kind)if by_ref_kind else closed
        result=dict(identity=primitives.get(kind,str(kind)+':'+str(data)),storage=primitives.get(kind),type=primitives.get(kind),typeKind=kind,address=addr)
        if kind in (14,28):result['storage']='reference'
        elif kind in (17,18):
            if not 0<=data<len(md['types']):raise ValueError('State class index outside metadata')
            result.update(type=resolver.name(data),typeDefinitionIndex=data,storage='reference'if kind==18 else'struct')
            if kind==18 and md['types'][data]['flags']&0x20:result['interface']=True
            if kind==18 and data==owner:result['identity']='owner'
            if kind==17:
                t=md['types'][data];parent=next((t for t in md['types']if t['byvalTypeIndex']==t_parent),None)if(t_parent:=t['parentTypeIndex'])>=0 else None
                if parent and (parent['namespace'],parent['name'])==('System','Enum'):
                    underlying=next((f for f in md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]if f['name']=='value__'),None)
                    if not underlying or descriptor(underlying['typeIndex'],owner)['type']!='int':raise ValueError('Only int32 source enums supported')
                    result['storage']='enum'
        elif kind==21:
            # Reference transfer needs class/value identity, not missing generic
            # argument bytes. Require a proven reference definition and identical
            # raw generic-class pointers on the field and method signature.
            base=image.word(data);base_kind=(image.word(base+4)>>16)&255;base_index=image.word(base)
            if base_kind!=18 or not 0<=base_index<len(md['types']):raise ValueError('Generic state value is not a proven reference class')
            definition=resolver.name(base_index)
            if spelling and spelling.split('<')[0].split('.')[-1]!=definition.rsplit('.',1)[-1].split('`')[0]:raise ValueError('Generic reference definition disagrees with dump')
            from grea.recovery.code.wasm.wasm_state_ir import csharp_type
            try:
                td=resolver.type(addr)
                if generic is not None:td=substitute(td,generic)
                canonical=csharp_type(td['name'])
                if canonical:closed_reference_arguments[(canonical,base_index)]=td['arguments']
            except ValueError:canonical=None
            result.update(storage='reference',type=canonical or spelling or definition,genericReferenceDefinition=definition,genericArgumentsExpanded=False)
            if md['types'][base_index]['flags']&0x20:result['interface']=True
            result['genericDefinitionIndex']=base_index;result['genericArguments']=td['arguments']if canonical and generic is not None else addr
            result['genericArgumentsExpanded']=bool(canonical and generic is not None)
        elif kind==29:
            element=resolver.type(data)
            if generic is not None and 'genericParameterIndex'in element:element=substitute(element,generic)
            if element.get('byRef') or element.get('typeKind') in (15,16,21,29):raise ValueError('Unsupported array element identity')
            result.update(storage='reference',type=element['name']+'[]')
            # Element identity for typed `a[i]` lowering; ambiguous spellings stay untyped.
            try:
                ek=element['typeKind'];ed=None
                if ek in primitives and ek not in (1,24):ed=dict(identity=primitives[ek],storage='reference'if ek in (14,28)else primitives[ek],type=primitives[ek])
                elif ek in (17,18) and element.get('typeDefinitionIndex')is not None:ed=descriptor(md['types'][element['typeDefinitionIndex']]['byvalTypeIndex'],owner)
            except ValueError:ed=None
            # Keyed by array spelling; identities are stored owner-neutral ('18:N', never 'owner').
            if ed is not None and ed.get('identity')=='owner':ed=dict(ed,identity='18:'+str(ed.get('typeDefinitionIndex')))
            key=result['type']
            if ed is not None and array_elements.get(key,ed)==ed:array_elements[key]=ed
            else:array_elements[key]=False
        elif kind not in primitives:raise ValueError('Unsupported state field type')
        if spelling and kind != 21 and not type_spelling_matches(result['type'], spelling):
            raise ValueError('Source signature spelling disagrees with raw type')
        if by_ref_kind:result['byRef']=by_ref_kind
        return result
    def source_usage(address,owner):
        usage=resolver.usage(address)
        if usage['kind']=='type-info'and usage['type'].get('typeKind')==29:
            # An array allocated locally may never occur in a signature/field.
            # Register its element from this exact TypeInfo before any access;
            # recovery must not depend on another method warming the cache.
            try:descriptor(usage['registeredTypeIndex'],owner)
            except ValueError:pass  # Unsupported elements still have no layout.
        return usage
    layouts={};field_gaps=[];pstart,psize=struct.unpack_from('<II',raw,8+10*8)
    layout_memo={};declared_memo={};event_fields={}
    def layout_for(type_index, owner, *, unboxed=False, static_mode=False, generic=None):
        key=type_index,owner,unboxed,static_mode,arguments_key(generic[0])if generic else None
        if key not in layout_memo:layout_memo[key]=compute_layout(type_index,owner,unboxed=unboxed,static_mode=static_mode,generic=generic)
        return dict(layout_memo[key])
    def compute_layout(type_index, owner, *, unboxed=False, static_mode=False, generic=None):
        t=md['types'][type_index];layout={}
        if t['fieldCount']>8192:
            # An oversized protocol union remains opaque. Its layout must not
            # abort unrelated owners sharing the same method generation batch.
            field_gaps.append(dict(typeIndex=type_index,field=None,reason='State field count exceeds budget; layout remains opaque'))
            return layout
        try:pointer=image.word(table+type_index*4) if t['fieldCount'] else 0
        except ValueError as error:
            pointer=None
            field_gaps.append(dict(typeIndex=type_index,field=None,reason=str(error)))
        if type_index not in declared_memo:
            declared_memo[type_index]={name:(kind,int(offset,16))for kind,name,offset in re.findall(r'^\s*(?:public|private|internal|protected) (?:(?:readonly|static) )*([^\n;]+) ([^\s;]+); // 0x([0-9A-Fa-f]+)',blocks[type_index],re.M)}
            from grea.recovery.code.wasm.owner_declarations import event_backing_fields
            try:event_fields[type_index]=event_backing_fields(raw,md,t,blocks[type_index],lambda i:resolver.registered_type(i)['name'])
            except ValueError as error:
                event_fields[type_index]={};field_gaps.append(dict(typeIndex=type_index,field=None,reason='Source event backing identity not proved: '+str(error)))
        declared_fields=declared_memo[type_index]
        for i,f in enumerate(md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]):
            try:
                if f['name']not in declared_fields:raise ValueError('Source field declaration missing')
                spelling,offset=declared_fields[f['name']];desc=descriptor(f['typeIndex'],owner,None if generic else spelling,generic=generic)
                # Field attributes live on the field's own declared type entry (also for closed generics).
                attrs=image.word(image.word(type_table+f['typeIndex']*4)+4)
                if bool(attrs&0x10)!=static_mode:continue
                if pointer is None or image.word(pointer+i*4)!=offset+(8 if unboxed and not static_mode else 0) or offset<(0 if unboxed or static_mode else 8) or offset in layout:raise ValueError('State field runtime offset differs')
                if desc['typeKind']not in (21,'closed') and not generic and not type_spelling_matches(desc['type'], spelling):raise ValueError('State field spelling disagrees with raw type')
                backing=re.fullmatch(r'<(\w+)>k__BackingField',f['name']);target='recoveredBacking_'+backing[1]if backing else f['name']
                target=generated_field_name(target,f['index'])
                if not re.fullmatch(r'[A-Za-z_]\w*',target):raise ValueError('Unrepresentable state field name')
                layout[offset]=dict(desc,sourceFieldVisibility=attrs&7,sourceFieldReadonly=bool(attrs&0x20),declaringTypeIndex=type_index,sourceName=f['name'],target=target,offset=offset,metadataFieldIndex=f['index'],sourceTypeIndex=f['typeIndex'])
                if f['index']in event_fields[type_index]:layout[offset].update(event_fields[type_index][f['index']])
                if f['index']in target_fields and type_index!=owner:
                    binding=target_fields[f['index']];layout[offset].update(target=binding['targetMember'],targetApiAdapter=binding['proof'])
            except ValueError as error:field_gaps.append(dict(typeIndex=type_index,field=f['name'],reason=str(error)))
        return layout
    value_cache={};scalar_value_cache={};delegate_cache={}
    def decorate(desc,owner):
        if desc['storage']=='reference' and not desc.get('byRef'):
            value=desc.get('genericArguments')
            if value is not None:
                try:value=closed_class_arguments(desc.get('genericDefinitionIndex'),value)
                except ValueError:return desc
            key=(owner,desc.get('typeDefinitionIndex'),desc.get('genericDefinitionIndex'),desc.get('identity'),arguments_key(value or[]))
            if key not in delegate_cache:
                delegate_cache[key]=None  # Recursive delegate signatures stay opaque.
                try:delegate_cache[key]=delegate_contract(desc,owner).get('delegateContract')
                except ValueError:pass
            if delegate_cache[key]:return dict(desc,delegateContract=delegate_cache[key])
        if desc['storage']!='struct':return desc
        ti=desc.get('typeDefinitionIndex')
        if ti is None:return desc
        if ti not in value_cache:
            value_cache[ti]={};scalar_value_cache[ti]=None  # recursive layouts remain opaque
            t=md['types'][ti];components=layout_for(ti,owner,unboxed=True)
            # Count storage from raw type flags, not the scalar IR decoder.
            # A record containing an unsupported member is an opaque value,
            # never a reason to abort unrelated hosts in the same batch.
            try:
                indices=[f['typeIndex']for f in md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]]
                if any(not 0<=i<type_count for i in indices):raise ValueError('Record component type outside registration')
                instance_count=sum(not bool(image.word(image.word(type_table+i*4)+4)&0x10)for i in indices)
            except ValueError as error:
                field_gaps.append(dict(typeIndex=ti,field=None,reason=str(error)));instance_count=-1
            has_default_constructor=any(m['name']=='.ctor' and not m['flags']&0x10 and not m['parameterCount'] for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])
            scalar_value_cache[ti]=scalar_record_field(components,instance_count,has_default_constructor)
            # Small public primitive value records only. Do not flatten refs,
            # padding, overlapping unions or private implementation layouts.
            if has_default_constructor or not components or len(components)>16 or len(components)!=instance_count or any(f['storage']!='float' or not re.search(r'^\s*public float '+re.escape(f['sourceName'])+r';',blocks[ti],re.M)for f in components.values()) or sorted(components)!=list(range(0,4*len(components),4)):
                components={}
            if not components and not scalar_value_cache[ti]:components=record_components(layout_for(ti,owner,unboxed=True),instance_count,has_default_constructor,lambda f:decorate(f,owner))
            value_cache[ti]=components
        if scalar_value_cache[ti]:return dict(desc,scalarAbiField=scalar_value_cache[ti])
        return dict(desc,components=value_cache[ti]) if value_cache[ti] else desc
    delegate_layout=None
    def delegate_contract(desc,owner):
        nonlocal delegate_layout
        # Closed generic delegates (Action<int>) use the definition's Invoke with class arguments.
        ti=desc.get('typeDefinitionIndex',desc.get('genericDefinitionIndex'));generic=None
        if desc.get('typeDefinitionIndex')is None and desc.get('genericArguments')is not None:
            try:generic=(closed_class_arguments(ti,desc['genericArguments']),[])
            except ValueError:return desc
        if desc['storage']!='reference' or ti is None:return desc
        t=md['types'][ti]
        if t['parentTypeIndex']<0 or resolver.registered_type(t['parentTypeIndex'])['name']!='System.MulticastDelegate':return desc
        if delegate_layout is None:
            bases=[x for x in md['types']if x['namespace']=='System'and x['name']=='Delegate']
            if len(bases)!=1:raise ValueError('Delegate source layout is ambiguous')
            layout=layout_for(bases[0]['index'],owner)
            candidate={at:layout.get(at,{})for at in (12,20,32)}
            if any(candidate[at].get('sourceName')!=name or candidate[at].get('type')!='System.IntPtr'for at,name in [(12,'invoke_impl'),(20,'method'),(32,'method_code')]):raise ValueError('Delegate source dispatch offsets differ: '+repr([(at,f.get('sourceName'),f.get('type'))for at,f in candidate.items()]))
            delegate_layout=candidate  # Never publish a failed layout to another contract.
        inv=[x for x in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if x['name']=='Invoke']
        if len(inv)!=1 or inv[0]['parameterCount']>8 or inv[0]['genericContainerIndex']>=0:return desc
        parameters=[]
        for n in range(inv[0]['parameterCount']):
            pi=inv[0]['parameterStart']+n
            if pi<0 or(pi+1)*12>psize:raise ValueError('Delegate parameters outside metadata')
            try:parameter=decorate(descriptor(struct.unpack_from('<i',raw,pstart+pi*12+8)[0],owner,generic=generic),owner)
            except ValueError:return desc
            if parameter['storage']not in ('float','double','long','ulong','char','sbyte','byte','short','ushort','int','uint','bool','enum','reference') and not(parameter.get('components')or parameter.get('scalarAbiField')):return desc
            parameters.append(parameter)
        try:result=decorate(descriptor(inv[0]['returnTypeIndex'],owner,generic=generic),owner)
        except ValueError:return desc
        if result['storage']not in ('float','double','long','ulong','char','sbyte','byte','short','ushort','void','int','uint','bool','enum','reference') and not(result.get('components')or result.get('scalarAbiField')):return desc
        return dict(desc,delegateContract=dict(metadataMethodIndex=inv[0]['index'],typeDefinitionIndex=ti,result=result,parameters=parameters,layout=delegate_layout))
    def value_type_definition(ti):
        seen=0
        while 0<=ti<len(md['types'])and seen<32:
            parent=md['types'][ti]['parentTypeIndex']
            if parent<0:return False
            p=resolver.registered_type(parent)
            if p.get('name')in ('System.ValueType','System.Enum'):return True
            ti=p.get('typeDefinitionIndex',-1);seen+=1
        return False
    closed_primitives={'bool','char','sbyte','byte','short','ushort','int','uint','long','ulong','float','double'}
    def closed_reference(td):
        name=td.get('name','')
        if name in ('string','object') or name.endswith('[]'):return True
        if name in closed_primitives or 'genericParameterIndex'in td:return False
        ti=td.get('typeDefinitionIndex',td.get('definition',{}).get('typeDefinitionIndex'))
        return ti is not None and not value_type_definition(ti)
    def closed_descriptor(td,owner):
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        name=td.get('name','')
        if name in closed_primitives:return dict(identity=name,storage=name,type=name,typeKind='closed')
        if name in ('string','object'):return dict(identity=name,storage='reference',type=name,typeKind='closed')
        rendered=csharp_type(name)
        if rendered is None:raise ValueError('Closed generic argument is not representable')
        if 'definition' in td:
            ti=td['definition']['typeDefinitionIndex']
            if value_type_definition(ti):raise ValueError('Generic state value is not a proven reference class')
            closed_reference_arguments[(rendered,ti)]=td['arguments']
            return dict(identity='closed:'+rendered,storage='reference',type=rendered,typeKind='closed',genericDefinitionIndex=ti,genericArguments=td['arguments'])
        if name.endswith('[]'):return dict(identity='closed:'+rendered,storage='reference',type=rendered,typeKind='closed')
        ti=td.get('typeDefinitionIndex')
        if ti is None:raise ValueError('Closed generic argument lacks a definition')
        if value_type_definition(ti):
            value=descriptor(md['types'][ti]['byvalTypeIndex'],owner)
            if value['storage']=='enum':return value
            raise ValueError('Value-type generic argument requires separate lowering')
        return dict(identity='18:'+str(ti),storage='reference',type=rendered,typeDefinitionIndex=ti,typeKind=18)
    iface_start,iface_size=struct.unpack_from('<II',raw,8+16*8)
    def definition_of(type_index):
        # Class/interface definition behind an Il2CppType (generic instances by their definition).
        try:registered=resolver.registered_type(type_index)
        except (ValueError,IndexError):return None
        return registered.get('typeDefinitionIndex',(registered.get('definition')or{}).get('typeDefinitionIndex'))
    static_layouts={}
    owner_images=[(int(i),n)for n,i in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M)]
    def image_of(ti):
        names=[n for start,n in owner_images if start<=ti]
        return names[-1]if names else None
    def inherited_fields(owner,layout):
        # Fields a derived class may name through `this`; private base fields stay out.
        current=owner
        for _ in range(32):
            parent=md['types'][current]['parentTypeIndex']
            if parent<0:break
            base=definition_of(parent)
            if base is None:break
            if md['types'][base]['genericContainerIndex']>=0:
                current=base;continue   # generic base: its own fields depend on type arguments
            same=image_of(base)is not None and image_of(base)==image_of(owner)
            for at,f in layout_for(base,owner).items():
                vis=f.get('sourceFieldVisibility')
                if at not in layout and (vis in (4,5,6) or vis in (2,3) and same):layout[at]=f
            current=base
        return layout
    for owner in owners:
        layout=inherited_fields(owner,layout_for(owner,owner,unboxed=value_type_definition(owner)))
        for offset,f in list(layout.items()):
            decorated=decorate(f,owner)
            try:layout[offset]=delegate_contract(decorated,owner)
            except ValueError as error:
                layout[offset]=decorated;field_gaps.append(dict(typeIndex=owner,field=f['sourceName'],reason=str(error)))
        static_layouts[owner]=dict(type=resolver.name(owner),fields={offset:decorate(f,owner)for offset,f in layout_for(owner,owner,static_mode=True).items()})
        for f in layout.values():
            captures_owner=False
            declaring=md['types'][owner]['declaringIl2CppTypeIndex']
            if f['sourceName']=='<>4__this' and is_iterator_name(md['types'][owner]['name']) and declaring>=0:
                captures_owner=resolver.registered_type(declaring).get('typeDefinitionIndex')==f.get('typeDefinitionIndex')
            # Captured enclosing objects use reference_layout's full C# visibility
            # proof, including private fields available to the nested state machine.
            # Attaching an empty public-only layout would suppress that resolver.
            if f['storage']=='reference'and f.get('typeDefinitionIndex')in nested and not captures_owner:
                ti=f['typeDefinitionIndex'];members=layout_for(ti,owner);accessible={}
                for offset,member in members.items():
                    backing=re.fullmatch(r'<(\w+)>k__BackingField',member['sourceName'])
                    if not backing:
                        if re.search(r'^\s*public [^;\n]+ '+re.escape(member['sourceName'])+r';',blocks[ti],re.M):accessible[offset]=member
                        continue
                    # A foreign private backing field may only be emitted through
                    # its source setter after proving that setter is exactly one store.
                    matches=[(signature,slot,ordinal)for(_,type_index,signature),(slot,ordinal)in decl.items()if type_index==ti and re.search(r'\bset_'+re.escape(backing[1])+r'\(',signature)]
                    if len(matches)!=1:continue
                    _,slot,ordinal=matches[0];setter=md['methods'][md['types'][ti]['methodStart']+ordinal];body,module,_=functions[slot]
                    if not body:continue
                    try:
                        pi=setter['parameterStart']
                        if setter['flags']&7!=6 or setter['flags']&0x10 or setter['parameterCount']!=1 or pi<0 or(pi+1)*12>psize:continue
                        parameter_type=struct.unpack_from('<i',raw,pstart+pi*12+8)[0]
                        if descriptor(parameter_type,owner)['identity']!=member['identity']or descriptor(setter['returnTypeIndex'],owner)['type']!='void':continue
                        proof=scalar(module[body['offset']:body['offset']+body['bytes']],members,[dict(identity=member['identity'],name='value')],'void')
                        if proof['kind']!='field-stores' or proof['fields']!=[offset] or proof['source']!='this.@'+member['target']+' = @value;':continue
                        accessible[offset]=dict(member,target=backing[1],accessViaSourceSetter=dict(slot=slot,sha256=body['sha256']))
                    except (ValueError,IndexError):continue
                f['members']=accessible
        layouts[owner]=layout
    delegates={};delegate_variants={}
    delegate_specs=spec.get('delegateBindings',[])
    if not isinstance(delegate_specs,list)or len(delegate_specs)>16:raise ValueError('Bounded delegate runtime bindings required')
    for binding in delegate_specs:
        if set(binding)!={'moduleSha256','initializer','allocator','constructor','constructorMethodIndex','reviewedEvidence'} or binding['moduleSha256']not in modules :raise ValueError('Distinct pinned delegate module binding required')
        for key in ('initializer','allocator','constructor'):
            call=binding[key]
            if set(call)!={'kind','index','typeIndex'}or call['kind']not in ('direct','indirect')or any(type(call[k])is not int or not 0<=call[k]<=0x7fffffff for k in ('index','typeIndex'))or(call['kind']=='direct'and call['typeIndex']):raise ValueError('Invalid reviewed runtime call binding')
        ci=binding['constructorMethodIndex']
        if type(ci)is not int or not 0<=ci<len(md['methods']):raise ValueError('Delegate constructor outside metadata')
        ctor=md['methods'][ci];dt=md['types'][ctor['declaringType']]
        if ctor['name']!='.ctor' or ctor['parameterCount']!=2 or ctor['implementationFlags']&3!=3 or resolver.registered_type(dt['parentTypeIndex'])['name']!='System.MulticastDelegate':raise ValueError('Runtime constructor must belong to a source delegate')
        ctor_slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[ctor['declaringType']])
        if len(ctor_slots)!=dt['methodCount'] or ctor_slots[ci-dt['methodStart']]=='-1':raise ValueError('Delegate constructor lacks original table identity')
        ctor_slot=int(ctor_slots[ci-dt['methodStart']],16);ctor_body,_,ctor_sha=functions.get(ctor_slot,(None,None,None));dispatch=binding['constructor']
        if not ctor_body or ctor_body['typeSignature']!=dict(params=[0x7f]*4,results=[]):raise ValueError('Delegate constructor ABI differs')
        if dispatch['kind']=='direct':
            if ctor_sha!=binding['moduleSha256'] or ctor_body['functionIndex']!=dispatch['index']:raise ValueError('Delegate constructor direct identity differs')
        elif dispatch['index']!=ctor_slot or not any(x['typeIndex']==dispatch['typeIndex']and x['typeSignature']==ctor_body['typeSignature']for x in modules[binding['moduleSha256']].values()):raise ValueError('Delegate constructor table identity differs')
        ev=binding['reviewedEvidence'];path=safe(manifest.parent/ev['path'])
        if path.stat().st_size>1024**2 or not pinned(path,ev['sha256']).strip():raise ValueError('Pinned runtime helper semantic review required')
        key=binding['moduleSha256'],ci
        if key in delegate_variants:raise ValueError('Duplicate delegate constructor binding')
        delegate_variants[key]=binding
        prior=delegates.setdefault(binding['moduleSha256'],binding)
        if any(prior[k]!=binding[k]for k in ('initializer','allocator')):raise ValueError('Module runtime helper bindings disagree')
    bound={}
    for r in bindings:
        if type(r['virtualMethodIndex']) is not int or not 0 <= r['virtualMethodIndex'] < len(md['methods']):
            raise ValueError('Virtual method index outside source metadata')
        helper=modules.get(r['moduleSha256'],{}).get(r['functionIndex']);method=md['methods'][r['virtualMethodIndex']]
        review=r['reviewedEvidence'];path=safe(manifest.parent/review['path'])
        if path.stat().st_size>1024**2 or not pinned(path,review['sha256']).strip():raise ValueError('Virtual dispatch semantic review required')
        mt=struct.unpack_from('<I',raw,8+5*8)[0];slot=struct.unpack_from('<H',raw,mt+method['index']*32+28)[0]
        selected=md['methods'][r['metadataMethodIndex']];field=layouts[selected['declaringType']].get(r['fieldOffset'])
        if (not helper or helper['sha256']!=r['sha256']or helper['typeSignature']!=dict(params=[0x7f,0x7f],results=[])
                or method['parameterCount'] or not method['flags']&0x40 or descriptor(method['returnTypeIndex'],method['declaringType'])['type']!='void'
                or not field or field.get('typeDefinitionIndex')!=method['declaringType']):raise ValueError('Source virtual helper or target contract differs')
        bound[r['metadataMethodIndex']]=dict(r,slot=slot,method=method['name'])
    ordinal={(ti,n):(signature,slot)for(_,ti,signature),(slot,n)in decl.items()};pstart,psize=struct.unpack_from('<II',raw,8+10*8);rows=[];blocked=[]
    # Resolve calls lazily across source owners/modules, using exact table and
    # method identities. Never choose one name for a shared compiled body.
    from collections import defaultdict
    slot_methods=defaultdict(list);function_methods=defaultdict(list)
    for ti,block in blocks.items():
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',block)
        t=md['types'][ti]
        if len(slots)!=t['methodCount']:continue
        for ordinal_index,sl in enumerate(slots):
            if sl=='-1':continue
            sl=int(sl,16);mi=t['methodStart']+ordinal_index;slot_methods[sl].append(mi)
            cb,_,sh=functions.get(sl,(None,None,None))
            if cb:function_methods[sh,cb['functionIndex']].append((mi,sl))
    from grea.recovery.code.wasm.wasm_call_forwarders import identify as forwarder_identity
    forwarders=defaultdict(list)
    for sl,indices_for_slot in slot_methods.items():
        if len(indices_for_slot)!=1:continue
        mi=indices_for_slot[0];cm=md['methods'][mi];cb,module,sh=functions.get(sl,(None,None,None))
        if not cb or cb['bytes']>96 or cm['flags']&0x17!=0x16 or cm['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):continue
        key=forwarder_identity(module[cb['offset']:cb['offset']+cb['bytes']],cm['parameterCount'])
        if key:forwarders[sh,key].append((mi,sl))
    module_types={sh:{b['typeIndex']:b['typeSignature']for b in rows.values()}for sh,rows in modules.items()}
    adapter_cache={}
    def call_adapter(module_sha,key):
        cache_key=module_sha,key
        if cache_key in adapter_cache:return adapter_cache[cache_key]
        adapter_cache[cache_key]=None
        kind,index,type_index=key
        if kind=='direct':sh=module_sha;cb=modules[sh].get(index);data=module_bytes[sh]
        else:cb,data,sh=functions.get(index,(None,None,None))
        if not cb or kind=='indirect'and module_types[module_sha].get(type_index)!=cb['typeSignature']:return None
        from grea.recovery.code.wasm.wasm_call_adapters import identify
        proof=identify(data[cb['offset']:cb['offset']+cb['bytes']],cb['typeSignature'],lambda fn:modules[sh].get(fn,{}).get('typeSignature'))
        if proof is None:return None
        callee=modules[sh][proof['functionIndex']]
        proof.update(source=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']),callee=dict(segmentSha256=sh,functionIndex=callee['functionIndex'],sha256=callee['sha256']))
        adapter_cache[cache_key]=proof;return proof
    class_initializers={}
    initializer_rows=spec.get('classInitializerBindings',[])
    if not isinstance(initializer_rows,list) or len(initializer_rows)>16:raise ValueError('Bounded class initializer bindings required')
    for item in initializer_rows:
        if not isinstance(item,dict) or set(item)!={'moduleSha256','dispatch','sourceHelper','allowedTypes','reviewedEvidence'}:raise ValueError('Invalid class initializer binding')
        sh=item['moduleSha256'];dispatch=item['dispatch'];proof=item['sourceHelper'];allowed=item['allowedTypes']
        if allowed=='static-constructor-types':
            # Every type whose original metadata declares a .cctor; IL2CPP emits
            # the guard only for those, and C# runs them implicitly.
            allowed=[t['index']for t in md['types']if any(m['name']=='.cctor'for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])]
            item=dict(item,allowedTypes=allowed,allowedTypesProof='metadata-static-constructor')
        if sh not in modules or not isinstance(allowed,list)or not 1<=len(allowed)<=32768 or any(type(i)is not int or not 0<=i<len(md['types'])for i in allowed)or len(set(allowed))!=len(allowed):raise ValueError('Bounded explicit class initialization types required')
        if not isinstance(dispatch,dict) or set(dispatch)!={'kind','index','typeIndex'}or dispatch['kind']not in ('direct','indirect') or any(type(dispatch[k])is not int or dispatch[k]<0 for k in ('index','typeIndex')):raise ValueError('Invalid class initializer dispatch')
        if dispatch['kind']=='direct':cb=modules[sh].get(dispatch['index']);actual_sh=sh
        else:cb,_,actual_sh=functions.get(dispatch['index'],(None,None,None))
        if not cb or cb['typeSignature']!=dict(params=[0x7f],results=[])or proof!=dict(segmentSha256=actual_sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']):raise ValueError('Class initializer source/ABI differs')
        if dispatch['kind']=='indirect'and module_types[sh].get(dispatch['typeIndex'])!=cb['typeSignature']:raise ValueError('Class initializer table ABI differs')
        ev=item['reviewedEvidence'];ep=safe(manifest.parent/ev['path'])
        if ep.stat().st_size>1024**2 or not pinned(ep,ev['sha256']).strip():raise ValueError('Class initializer semantic review required')
        key=tuple(dispatch[k]for k in ('kind','index','typeIndex'))
        if (sh,key)in class_initializers:raise ValueError('Repeated class initializer binding')
        class_initializers[sh,key]=item
    allocators={}
    allocator_rows=spec.get('allocatorBindings',[])
    if not isinstance(allocator_rows,list) or len(allocator_rows)>16:raise ValueError('Bounded allocator bindings required')
    for item in allocator_rows:
        if not isinstance(item,dict) or set(item)-{'kind'}!={'moduleSha256','dispatch','sourceHelper','reviewedEvidence'} or item.get('kind','object')not in ('object','array'):raise ValueError('Invalid allocator binding')
        sh=item['moduleSha256'];dispatch=item['dispatch'];proof=item['sourceHelper']
        if sh not in modules or not isinstance(dispatch,dict) or set(dispatch)!={'kind','index','typeIndex'}or dispatch['kind']not in ('direct','indirect') or any(type(dispatch[k])is not int or dispatch[k]<0 for k in ('index','typeIndex')):raise ValueError('Invalid allocator dispatch')
        if dispatch['kind']=='direct':cb=modules[sh].get(dispatch['index']);actual_sh=sh
        else:cb,_,actual_sh=functions.get(dispatch['index'],(None,None,None))
        abi=dict(params=[0x7f,0x7f]if item.get('kind')=='array'else[0x7f],results=[0x7f])
        if not cb or cb['typeSignature']!=abi or proof!=dict(segmentSha256=actual_sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']):raise ValueError('Allocator source/ABI differs')
        if dispatch['kind']=='indirect'and module_types[sh].get(dispatch['typeIndex'])!=cb['typeSignature']:raise ValueError('Allocator table ABI differs')
        ev=item['reviewedEvidence'];ep=safe(manifest.parent/ev['path'])
        if ep.stat().st_size>1024**2 or not pinned(ep,ev['sha256']).strip():raise ValueError('Allocator semantic review required')
        key=tuple(dispatch[k]for k in ('kind','index','typeIndex'))
        if (sh,key)in allocators:raise ValueError('Repeated allocator binding')
        allocators[sh,key]=item
    # Reviewed IL2CPP runtime checks, bound by helper function identity; an indirect call
    # matches when its table slot resolves to that same function with the same ABI.
    check_abis={'array-store-check':dict(params=[0x7f,0x7f],results=[]),'isinst':dict(params=[0x7f,0x7f],results=[0x7f]),'get-type':dict(params=[0x7f],results=[0x7f]),'box':dict(params=[0x7f,0x7f],results=[0x7f])}
    runtime_checks={}
    check_rows=spec.get('runtimeCheckBindings',[])
    if not isinstance(check_rows,list) or len(check_rows)>32:raise ValueError('Bounded runtime check bindings required')
    for item in check_rows:
        if not isinstance(item,dict) or set(item)!={'kind','sourceHelper','reviewedEvidence'} or item['kind']not in check_abis:raise ValueError('Invalid runtime check binding')
        proof=item['sourceHelper']
        if not isinstance(proof,dict) or set(proof)!={'segmentSha256','functionIndex','sha256'} or proof['segmentSha256']not in modules:raise ValueError('Invalid runtime check helper')
        cb=modules[proof['segmentSha256']].get(proof['functionIndex'])
        if not cb or cb['sha256']!=proof['sha256'] or cb['typeSignature']!=check_abis[item['kind']]:raise ValueError('Runtime check source/ABI differs')
        ev=item['reviewedEvidence'];ep=safe(manifest.parent/ev['path'])
        if ep.stat().st_size>1024**2 or not pinned(ep,ev['sha256']).strip():raise ValueError('Runtime check semantic review required')
        if (proof['segmentSha256'],proof['functionIndex'])in runtime_checks:raise ValueError('Repeated runtime check binding')
        runtime_checks[proof['segmentSha256'],proof['functionIndex']]=item
    def runtime_check(module_sha,key):
        kind,index,type_index=key
        if kind=='direct':return runtime_checks.get((module_sha,index))
        cb,_,sh=functions.get(index,(None,None,None))
        if not cb or module_types[module_sha].get(type_index)!=cb['typeSignature']:return None
        return runtime_checks.get((sh,cb['functionIndex']))
    def property_of(cm,mi,ps):
        # v29 property entries own getter/setter ordinals; names alone are insufficient.
        ts,_=struct.unpack_from('<II',raw,8+19*8);at=ts+cm['declaringType']*88
        start=struct.unpack_from('<i',raw,at+44)[0];count=struct.unpack_from('<H',raw,at+66)[0]
        prop_start,prop_size=struct.unpack_from('<II',raw,8+4*8);matches=[]
        string_start,string_size=struct.unpack_from('<II',raw,8+2*8)
        for pi in range(start,start+count):
            if pi<0 or (pi+1)*20>prop_size:raise ValueError('Call property outside raw metadata')
            name,get,set_,attrs,token=struct.unpack_from('<IiiII',raw,prop_start+pi*20)
            if not 0<=name<string_size:raise ValueError('Call property name outside strings')
            end=raw.find(b'\0',string_start+name,string_start+string_size)
            if end<0:raise ValueError('Call property name unterminated')
            pname=raw[string_start+name:end].decode()
            which='get'if get>=0 and md['types'][cm['declaringType']]['methodStart']+get==mi else 'set'if set_>=0 and md['types'][cm['declaringType']]['methodStart']+set_==mi else None
            if which:matches.append((pname,which,token))
        if len(matches)!=1:return None
        pname,which,token=matches[0]
        if cm['name']!=which+'_'+pname or not re.fullmatch(r'[A-Za-z_]\w*',pname):return None
        indices=len(ps)-(0 if which=='get'else 1)
        if indices<0:return None
        # C#'s default Item property is an indexer, not an invocable get_Item method.
        # Other parameterized property names need a DefaultMember/IndexerName proof.
        if indices and (pname!='Item' or cm['flags']&0x10):return None
        return dict(propertyName=pname,propertyKind=which,propertyToken=hex(token),propertyIndexParameters=indices)
    generic_specs=defaultdict(list)
    if 'codeRegistrationAddress'in spec:
        # IL2CPP genericMethodTable (16-byte entries) maps each method spec to an
        # index into CodeRegistration.genericMethodPointers (table slots).
        cr=spec['codeRegistrationAddress']
        if type(cr)is not int or cr<=0:raise ValueError('Invalid code registration address')
        gcount,gtable=image.word(registration+16),image.word(registration+20);pcount,ptable=image.word(cr+8),image.word(cr+12)
        if not 0<gcount<=1_000_000 or not 0<pcount<=1_000_000 or not gtable or not ptable:raise ValueError('Generic method table outside registration bounds')
        generic_table=image.words(gtable,gcount*4);generic_pointers=image.words(ptable,pcount)
        for i in range(gcount):
            spec_index,pointer=generic_table[i*4],generic_table[i*4+1]
            if not 0<=spec_index<resolver.spec_count or not 0<=pointer<pcount:raise ValueError('Generic method table entry outside registration')
            # The table is shared: each segment's element section may place its own
            # copy of the implementation at the slot; register the spec for every copy.
            slot=generic_pointers[pointer];seen=set()
            for sh,slot_table in segment_slots.items():
                fn=slot_table.get(slot)
                if fn is not None and fn in modules[sh] and (sh,fn)not in seen:seen.add((sh,fn));generic_specs[sh,fn].append(spec_index)
    def method_spec(index):
        at=resolver.spec_table+index*12
        return image.word(at,True),resolver.inst(image.word(at+4,True)),resolver.inst(image.word(at+8,True))
    enum_share_cache={}
    def enum_storage(td):
        # The source enum's one instance payload, not its display name or a
        # primitive with the same width, establishes the supported sharing ABI.
        ti=td.get('typeDefinitionIndex')
        if td.get('typeKind')!=17 or type(ti)is not int or not 0<=ti<len(md['types']) or td.get('byRef')or td.get('pinned'):return None
        if ti in enum_share_cache:return enum_share_cache[ti]
        enum_share_cache[ti]=None;t=md['types'][ti];parent=t['parentTypeIndex']
        if parent<0:return None
        base=resolver.registered_type(parent);bi=base.get('typeDefinitionIndex')
        if bi is None or (md['types'][bi]['namespace'],md['types'][bi]['name'])!=('System','Enum'):return None
        instance=[]
        for n,field in enumerate(md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]):
            if not 0<=field['typeIndex']<type_count:return None
            addr=image.word(type_table+field['typeIndex']*4);bits=image.word(addr+4)
            if not bits&0x10:instance.append((t['fieldStart']+n,field,resolver.registered_type(field['typeIndex'])))
        if len(instance)!=1:return None
        index,field,payload=instance[0]
        if field['name']!='value__'or payload.get('typeKind')!=8 or payload.get('byRef')or payload.get('pinned'):return None
        enum_share_cache[ti]=dict(typeDefinitionIndex=ti,parentDefinitionIndex=bi,metadataFieldIndex=index,registeredFieldTypeIndex=field['typeIndex'],underlyingKind=8)
        return enum_share_cache[ti]
    def sharing_proofs(implemented,called):
        from grea.recovery.code.wasm.wasm_generic_sharing import argument_proofs
        return argument_proofs(implemented,called,closed_reference,enum_storage)
    def shares(implemented,called):
        return sharing_proofs(implemented,called)is not None
    def forwarded(sh,fn):
        cb=modules.get(sh,{}).get(fn)
        if not cb:return None
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        try:code,_=instructions(module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
        except (ValueError,IndexError):return None
        n=len(cb['typeSignature']['params']);body=[r for r in code if r!=(0x0f,)]
        if len(body)==n+2 and body[:n]==[(0x20,i)for i in range(n)] and body[n][0]==0x10 and body[-1]==(0x0b,):
            target=modules[sh].get(body[n][1])
            if target and target['typeSignature']==cb['typeSignature']:return body[n][1]
        return None
    generic_cache={}
    def generic_call(owner,module_sha,key,usage):
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        kind,index,type_index=key
        if kind=='direct':sh,fn=module_sha,index
        else:
            entry=functions.get(index)
            if not entry or not entry[0]:raise ValueError('Generic call slot is unmapped')
            sh,fn=entry[2],entry[0]['functionIndex']
        cache_key=(owner,sh,fn,usage['methodSpecIndex'])
        if cache_key in generic_cache:
            if isinstance(generic_cache[cache_key],str):raise ValueError(generic_cache[cache_key])
            return generic_cache[cache_key]
        def fail(reason):
            generic_cache[cache_key]='State IR generic call: '+reason;raise ValueError(generic_cache[cache_key])
        candidates=generic_specs.get((sh,fn),[]);path=fn;by_method_info=False;visited=set()
        while not candidates:
            if path in visited or len(visited)>=3:fail('generic forwarding chain is cyclic or exceeds budget')
            visited.add(path)
            path=forwarded(sh,path)
            if path is None:
                # Not in the generic method table: IL2CPP passes the callee's own MethodInfo as
                # the hidden argument, so the constant spec identifies it (ABI checked below).
                by_method_info=True;path=fn;break
            candidates=generic_specs.get((sh,path),[])
        cargs,margs=usage['classArguments'],usage['methodArguments'];definition=usage['metadataMethodIndex']
        matching_specs=[c for c in candidates if method_spec(c)[0]==definition and shares(method_spec(c)[1],cargs)and shares(method_spec(c)[2],margs)]if not by_method_info else[]
        if not by_method_info and not matching_specs:fail('callee does not implement the caller method specification')
        cm=md['methods'][definition];cb=modules.get(sh,{}).get(fn);ti=cm['declaringType']
        if not cb:fail('callee has no source body')
        if cm['flags']&0x400:fail('abstract generic callee')
        constructor=cm['name']=='.ctor' and not cm['flags']&0x10 and not margs
        if not constructor and not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):fail('generic callee name not representable')
        owner_name=csharp_type(resolver.name(ti))
        if owner_name is None:fail('generic owner name not representable')
        rendered=[csharp_type(a.get('name',''))for a in cargs];method_rendered=[csharp_type(a.get('name',''))for a in margs]
        if None in rendered or None in method_rendered:fail('generic arguments not representable')
        if cargs:owner_name+='<'+', '.join(rendered)+'>'
        static=bool(cm['flags']&0x10)
        if not method_accessible(cm['flags']&7,ti,owner):fail('generic callee not accessible from owner')
        try:
            ps=[]
            for n in range(cm['parameterCount']):
                pi=cm['parameterStart']+n
                if pi<0 or(pi+1)*12>psize:raise ValueError('Call parameter outside metadata')
                ps.append(decorate(descriptor(struct.unpack_from('<i',raw,pstart+pi*12+8)[0],owner,generic=(cargs,margs),by_ref=True),owner))
            ret=decorate(descriptor(cm['returnTypeIndex'],owner,generic=(cargs,margs)),owner)
        except ValueError as error:fail('generic signature: '+str(error))
        delegate_ctor=constructor and len(ps)==2 and ps[0]['type']=='object' and ps[1]['storage']=='System.IntPtr' and is_delegate(ti)
        if delegate_ctor:ps=[ps[0],dict(ps[1],storage='method-pointer',identity='method-pointer')]
        allowed=('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void','method-pointer')
        if any(p['storage']not in allowed and not(p.get('byRef')or p.get('components')or p.get('scalarAbiField'))for p in ps) or ret['storage']not in allowed and not(ret.get('components')or ret.get('scalarAbiField')):fail('generic callee parameter or result type unsupported')
        abi=wasm_type
        signature=dict(params=([0x7f]if ret.get('components')else[])+([]if static else[0x7f])+[abi(p)for p in ps]+[0x7f],results=[]if ret['identity']=='void'or ret.get('components')else[abi(ret)])
        probe=call_adapter(module_sha,key)if by_method_info else None
        changed_arguments=probe is not None and probe['arguments']!=[dict(parameter=i)for i in range(len(cb['typeSignature']['params']))]
        adapter=None
        if cb['typeSignature']!=signature or changed_arguments:
            # Equal ABI does not imply equal arguments: a transient wrapper may
            # replace/reorder them. Do not rewrite a registered method's own
            # body; the C# call already names that definition.
            adapter=probe or call_adapter(module_sha,key)
            if not adapter or adapter['calleeSignature']!=signature:fail('generic callee WASM signature differs')
            # A wrapper's hidden MethodInfo must be forwarded unchanged. Its
            # inner function must implement this exact/shared specification;
            # the outer MethodInfo alone is not an identity proof.
            if not adapter['arguments'] or adapter['arguments'][-1]!=dict(parameter=len(cb['typeSignature']['params'])-1):fail('generic wrapper changes hidden MethodInfo')
            inner=adapter['callee'];matches=[c for c in generic_specs.get((inner['segmentSha256'],inner['functionIndex']),[])if method_spec(c)[0]==definition and shares(method_spec(c)[1],cargs)and shares(method_spec(c)[2],margs)]
            if not matches:fail('generic wrapper callee does not implement the caller method specification')
            adapter=dict(adapter,methodSpecIndices=matches);matching_specs=matches;path=inner['functionIndex'];cb=modules[sh][path]
        name='@'+cm['name']+('<'+', '.join(method_rendered)+'>'if margs else'')
        target=dict(metadataMethodIndex=definition,name=name[1:],owner=owner_name,static=static,parameters=ps,result=ret,receiverTypeName=owner_name,receiverTypeIndex=ti,receiverClassArguments=cargs,genericSpecification=dict(methodSpecIndex=usage['methodSpecIndex'],classArguments=rendered,methodArguments=method_rendered),evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],token=cm['token'],sharedImplementation=path,binding='generic-method-table-adapter'if adapter else'hidden-method-info'if by_method_info else'generic-method-table'))
        if matching_specs:
            selected_spec=matching_specs[0];_,implemented_class,implemented_method=method_spec(selected_spec)
            proofs=dict(classArguments=sharing_proofs(implemented_class,cargs),methodArguments=sharing_proofs(implemented_method,margs))
            if any(p['kind']in('shared-enum','shared-instance')for group in proofs.values()for p in group):
                target['evidence']['genericSharing']=dict(registeredMethodSpecIndex=selected_spec,**proofs)
        target.update(operator_contract(cm['name'],cm['flags'],ps,ret))
        if adapter:target['callAdapter']=adapter
        if cm['flags']&0x40:target.update(virtual=True,sealedDispatch=bool(cm['flags']&0x20 or md['types'][ti]['flags']&0x100))
        if constructor:target['constructor']=True
        if delegate_ctor:target['delegateConstructor']=True
        if cm['name'].startswith(('get_','set_'))and not margs:
            prop=property_of(cm,definition,ps)
            if prop is None:fail('property identity ambiguous or name differs')
            target.update(prop)
        generic_cache[cache_key]=target;return target
    def allocation_facts(ti):
        # Allocation is only expressible as `new T(...)` for a concrete class.
        if type(ti)is not int or not 0<=ti<len(md['types']):return None
        t=md['types'][ti];kind=descriptor(t['byvalTypeIndex'],ti)['typeKind']
        return dict(valueType=kind==17,abstract=bool(t['flags']&0xa0),generic=t['genericContainerIndex']>=0)
    static_accessor_checked=set()
    def plain_value_size(desc,depth=0):
        widths={'int':4,'uint':4,'float':4,'long':8,'ulong':8,'double':8}
        if desc['storage']in widths:return widths[desc['storage']]
        ti=desc.get('typeDefinitionIndex')
        if depth>=4 or desc['storage']!='struct' or ti is None:return None
        layout=layout_for(ti,ti,unboxed=True);end=0
        for at,f in sorted(layout.items()):
            size=plain_value_size(f,depth+1)
            if at!=end or not size:return None
            end+=size
        # Source registered instance size includes the boxed object header.
        count=image.word(registration+48);table=image.word(registration+52)
        if count!=len(md['types'])or not table:return None
        address=image.word(table+ti*4)
        return end if address and 4<=end<=64 and image.word(address)==end+8 else None
    def static_type(ti):
        if type(ti)is not int or not 0<=ti<len(md['types']):return None
        if ti not in static_layouts:
            static_layouts[ti]=dict(type=resolver.name(ti),fields={at:decorate(f,ti)for at,f in layout_for(ti,ti,static_mode=True).items()})
        if ti not in static_accessor_checked:
            static_accessor_checked.add(ti)
            layout=static_layouts[ti]['fields'];t=md['types'][ti]
            scalar_choices={at:f for at,f in layout.items()if f.get('sourceFieldVisibility')!=6 and f.get('storage')in MEMORY}
            if scalar_choices and t['genericContainerIndex']<0:
                from grea.recovery.code.wasm.wasm_static_accessors import direct_static_read
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[ti]);proofs=defaultdict(list)
                for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                    if m['flags']&7!=6 or not m['flags']&0x10 or m['parameterCount']or m['genericContainerIndex']>=0 or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    try:
                        result=decorate(descriptor(m['returnTypeIndex'],ti),ti);memory=MEMORY.get(result['storage'])
                        if not memory or result.get('components')or result.get('scalarAbiField'):continue
                        slot=slots[m['index']-t['methodStart']]
                        if slot=='-1':continue
                        cb,module,sh=functions[int(slot,16)]
                        if not cb or cb['typeSignature']!=dict(params=[0x7f],results=[wasm_type(result)]):continue
                        proof=direct_static_read(module[cb['offset']:cb['offset']+cb['bytes']],ti,memory[:2],resolver.usage,delegates.get(sh,{}).get('initializer'),{k:v for(sha,k),v in class_initializers.items()if sha==sh});at=proof['offset']
                        if at not in scalar_choices or scalar_choices[at]['identity']!=result['identity']:continue
                        target=m['name']+'()'
                        if m['name'].startswith('get_'):
                            prop=property_of(m,m['index'],[])
                            if not prop or prop.get('propertyKind')!='get'or prop.get('propertyIndexParameters'):continue
                            target=prop['propertyName']
                        proofs[at].append(dict(metadataMethodIndex=m['index'],property=target,sha256=cb['sha256'],segmentSha256=sh,functionIndex=cb['functionIndex'],sourceFieldIndex=scalar_choices[at]['metadataFieldIndex'],readProof=proof))
                    except (ValueError,IndexError,KeyError):continue
                for at,items in proofs.items():
                    if len(items)==1:layout[at]=dict(layout[at],accessViaSourceGetter=items[0])
            choices={at:f for at,f in layout.items()if f.get('sourceFieldVisibility')!=6 and f.get('storage')=='struct'}
            if choices:
                from grea.recovery.code.wasm.wasm_static_accessors import copied_static_offset
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[ti]);proved=defaultdict(list)
                for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                    if m['flags']&7!=6 or not m['flags']&0x10 or m['parameterCount'] or not m['name'].startswith('get_'):continue
                    try:
                        prop=property_of(m,m['index'],[])
                        if not prop or prop.get('propertyName')=='Item':continue
                        result=decorate(descriptor(m['returnTypeIndex'],ti),ti);size=plain_value_size(result)
                        if not size:continue
                        slot=slots[m['index']-t['methodStart']]
                        if slot=='-1':continue
                        cb,module,sh=functions[int(slot,16)]
                        if not cb or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[]):continue
                        at=copied_static_offset(module[cb['offset']:cb['offset']+cb['bytes']],size,ti,resolver.usage,delegates.get(sh,{}).get('initializer'))
                        if at not in choices or choices[at]['identity']!=result['identity']:continue
                        proved[at].append(dict(metadataMethodIndex=m['index'],property=m['name'][4:],sha256=cb['sha256'],segmentSha256=sh))
                    except (ValueError,IndexError,KeyError):continue
                for at,proofs in proved.items():
                    if len(proofs)==1:layout[at]=dict(layout[at],accessViaSourceGetter=proofs[0])
        return static_layouts[ti]
    compat_cache={}
    def receiver_compatible(actual,target):
        # Base classes (through generic-instance parents) and implemented interfaces.
        if actual==target:return True
        key=actual,target
        if key in compat_cache:return compat_cache[key]
        compat_cache[key]=False;seen=set();todo=[actual]
        while todo and len(seen)<256:
            ti=todo.pop()
            if ti is None or ti in seen or not 0<=ti<len(md['types']):continue
            if ti==target:compat_cache[key]=True;break
            seen.add(ti);t=md['types'][ti]
            if t['parentTypeIndex']>=0:todo.append(definition_of(t['parentTypeIndex']))
            for n in range(t.get('interfacesCount',0)):
                at=iface_start+(t['interfacesStart']+n)*4
                if 0<=t['interfacesStart'] and (t['interfacesStart']+n+1)*4<=iface_size:todo.append(definition_of(struct.unpack_from('<i',raw,at)[0]))
        return compat_cache[key]
    reference_compat_cache={}
    def reference_assignable(actual,target):
        # Retain closed arguments while walking original generic base/interface
        # declarations. Definition-only ancestry cannot prove List<A> -> IList<B>.
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        def arguments(d):
            args=d.get('genericArguments')
            if isinstance(args,int):return resolver.type(args)['arguments']
            if isinstance(args,(list,tuple)):return args
            return closed_reference_arguments.get((csharp_type(d.get('type','')),d.get('genericDefinitionIndex')))or []
        try:key=(actual.get('type'),target.get('type'),actual.get('typeDefinitionIndex'),actual.get('genericDefinitionIndex'),target.get('typeDefinitionIndex'),target.get('genericDefinitionIndex'),arguments_key(arguments(actual)),arguments_key(arguments(target)))
        except (ValueError,IndexError,KeyError,TypeError):return False
        if key in reference_compat_cache:return reference_compat_cache[key]
        reference_compat_cache[key]=False
        def node(d):
            ti=d.get('genericDefinitionIndex',d.get('typeDefinitionIndex'))
            if ti is None:ti=d.get('typeDefinitionIndex')
            return ti,arguments(d)
        def spelling(ti,args):
            name=resolver.name(ti)
            return csharp_type(name+('<'+','.join(a['name']for a in args)+'>'if args else''))
        try:
            wanted=target.get('genericDefinitionIndex')or target.get('typeDefinitionIndex')
            target_name=csharp_type(target['type']);ti,args=node(actual)
            if target_name is None:return False
            if actual.get('type','').endswith('[]') and wanted is not None:
                t=md['types'][wanted];ta=arguments(target)
                if t['namespace']=='System.Collections.Generic'and t['flags']&0x20 and t['name']in ('IEnumerable`1','IList`1','ICollection`1','IReadOnlyList`1','IReadOnlyCollection`1') and len(ta)==1:
                    reference_compat_cache[key]=csharp_type(actual['type'][:-2])==csharp_type(ta[0]['name'])
                    return reference_compat_cache[key]
            if ti is None:
                builtin={'string':'String','System.String':'String','object':'Object','System.Object':'Object'}.get(actual.get('type'))
                found=[t['index']for t in md['types']if builtin and t['namespace']=='System'and t['name']==builtin and t['declaringIl2CppTypeIndex']<0]
                if len(found)!=1:return False
                ti=found[0]
            todo=[(ti,args)];seen=set()
            while todo and len(seen)<256:
                ti,args=todo.pop();identity=ti,arguments_key(args)
                if ti is None or identity in seen:continue
                seen.add(identity)
                if ti==wanted:
                    if spelling(ti,args)==target_name and arguments_key(args)==arguments_key(arguments(target)):reference_compat_cache[key]=True;return True
                    # Variant interfaces/delegates permit reference conversions
                    # only in the direction declared by the original metadata.
                    from grea.recovery.code.wasm.generic_declarations import type_parameters
                    params=type_parameters(raw,md['types'][ti]);ta=arguments(target)
                    def variant_pair(a,b,flags):
                        if type_key(a)==type_key(b):return True
                        if a.get('typeKind')!=18 or b.get('typeKind')!=18:return False
                        x,y=a.get('typeDefinitionIndex'),b.get('typeDefinitionIndex')
                        if x is None or y is None:return False
                        return receiver_compatible(x,y)if flags&3==1 else receiver_compatible(y,x)if flags&3==2 else False
                    if len(params)==len(args)==len(ta)and all(variant_pair(a,b,p['flags'])for a,b,p in zip(args,ta,params)):
                        reference_compat_cache[key]=True;return True
                t=md['types'][ti];indices=[t['parentTypeIndex']]if t['parentTypeIndex']>=0 else []
                first=t.get('interfacesStart',-1);count=t.get('interfacesCount',0)
                if count and(first<0 or(first+count)*4>iface_size):return False
                indices += [struct.unpack_from('<i',raw,iface_start+(first+n)*4)[0]for n in range(count)]
                for index in indices:
                    td=substitute(resolver.registered_type(index),(args,[]))
                    todo.append(((td.get('definition')or td).get('typeDefinitionIndex'),td.get('arguments',[])))
        except (ValueError,IndexError,KeyError,TypeError):return False
        return False
    def common_reference(left,right,owner):
        # A unique class ancestor from the original metadata, never a name-based
        # cast or an arbitrary interface choice. Closed generic joins need their
        # argument identities and are kept separate from this bounded case.
        def definition(d):
            if d.get('typeDefinitionIndex')is not None:return d['typeDefinitionIndex']
            name='Array'if d.get('type','').endswith('[]')else {'string':'String','object':'Object'}.get(d.get('type'))
            if not name or d.get('storage')!='reference':return None
            found=[t['index']for t in md['types']if t['namespace']=='System'and t['name']==name and t['declaringIl2CppTypeIndex']<0]
            return found[0]if len(found)==1 else None
        a,b=definition(left),definition(right)
        if a is None or b is None or left.get('genericDefinitionIndex')is not None or right.get('genericDefinitionIndex')is not None:return None
        def ancestors(ti):
            seen=set()
            while ti is not None and 0<=ti<len(md['types'])and ti not in seen and len(seen)<256:
                seen.add(ti);t=md['types'][ti]
                if t['genericContainerIndex']<0 and not t['flags']&0x20:yield ti
                parent=t['parentTypeIndex'];ti=definition_of(parent)if parent>=0 else None
                if ti is None and parent>=0:
                    # ELEMENT_TYPE_OBJECT is a builtin type tag, so the resolver
                    # has no TypeDef index even though the source declares Object.
                    registered=resolver.registered_type(parent)
                    if registered.get('typeKind')==28 and registered.get('name')=='object':ti=definition(dict(storage='reference',type='object'))
        chain=set(ancestors(b))
        for ti in ancestors(a):
            if ti in chain:
                desc=descriptor(md['types'][ti]['byvalTypeIndex'],owner)
                if desc['storage']=='reference':return desc
                return None
        return None
    def base_constructor(owner,module_sha,source,fields):
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        from grea.recovery.code.wasm.wasm_state_constructors import base_only, constant_fields
        t=md['types'][owner]
        if t['parentTypeIndex']<0:raise ValueError('Constructor has no original base')
        parent=resolver.registered_type(t['parentTypeIndex']).get('typeDefinitionIndex')
        if parent is None:raise ValueError('Generic base constructor needs separate lowering')
        pt=md['types'][parent]
        ctors=[m for m in md['methods'][pt['methodStart']:pt['methodStart']+pt['methodCount']]if m['name']=='.ctor'and not m['parameterCount']and m['flags']&7 in (4,5,6)]
        if len(ctors)!=1:raise ValueError('Unique accessible original zero-argument base constructor required')
        cm=ctors[0];slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[parent]);sl=slots[cm['index']-pt['methodStart']]
        if sl=='-1':raise ValueError('Base constructor has no original body identity')
        sl=int(sl,16);cb,_,sh=functions[sl]
        if not cb or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[]):raise ValueError('Base constructor ABI differs')
        code,_=instructions(source,state_constants=True,typed_locals=True,object_abi=True)
        if len(code)>=2 and code[-2][0]==0x10:
            key=dict(kind='direct',index=code[-2][1],typeIndex=0)
            if sh!=module_sha or cb['functionIndex']!=key['index']:raise ValueError('Direct base constructor identity differs')
        elif len(code)>=3 and code[-2][0]==0x11 and code[-3][0]==0x41:
            actual=code[-3][1];ab,_,ash=functions.get(actual,(None,None,None))
            if not ab or (ash,ab['functionIndex'],ab['sha256'],ab['typeSignature'])!=(sh,cb['functionIndex'],cb['sha256'],cb['typeSignature']):raise ValueError('Shared base constructor body identity differs')
            key=dict(kind='indirect',index=actual,typeIndex=code[-2][1])
            if module_types[module_sha].get(key['typeIndex'])!=cb['typeSignature']:raise ValueError('Indirect base constructor ABI differs')
        else:raise ValueError('Missing terminal source base call')
        binding=dict(metadataMethodIndex=cm['index'],owner=resolver.name(parent),dispatch=key,source=dict(slot=sl,segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        try:return base_only(source,binding)
        except ValueError:return constant_fields(source,binding,fields)
    no_effect_bases={}
    def source_no_extra_effects(owner,method,body,module_sha,source):
        from grea.recovery.code.wasm.wasm_source_noops import recognize
        constructor=method['name']=='.ctor' and not method['flags']&0x10
        if method['name']=='.cctor':raise ValueError('Static constructor effects require separate proof')
        if constructor and owner not in no_effect_bases:
            candidates=[];no_effect_bases[owner]=[];t=md['types'][owner]
            if t['parentTypeIndex']>=0:
                parent=resolver.registered_type(t['parentTypeIndex']);ti=parent.get('typeDefinitionIndex',parent.get('definition',{}).get('typeDefinitionIndex'))
                if ti is not None:
                    pt=md['types'][ti];arguments=parent.get('arguments')
                    if arguments is not None:arguments=closed_class_arguments(ti,arguments)
                    for cm in md['methods'][pt['methodStart']:pt['methodStart']+pt['methodCount']]:
                        if cm['name']!='.ctor' or cm['flags']&0x10 or cm['parameterCount'] or cm['genericContainerIndex']>=0 or not method_accessible(cm['flags']&7,ti,owner):continue
                        choices=set()
                        if arguments:choices=closed_accessor_bodies(cm['index'],arguments)
                        else:
                            slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[ti]);slot=slots[cm['index']-pt['methodStart']]
                            if slot!='-1':
                                cb,_,sh=functions.get(int(slot,16),(None,None,None))
                                if cb:choices.add((sh,cb['functionIndex']))
                        for sh,fn in sorted(choices):
                            cb=modules[sh][fn]
                            candidates.append(dict(metadataMethodIndex=cm['index'],owner=parent['name'],classArguments=arguments,signature=cb['typeSignature'],body=module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],source=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'])))
            no_effect_bases[owner]=candidates
        def resolve_call(key):
            kind,index,typ=key
            if kind=='direct':cb=modules[module_sha].get(index);sh=module_sha
            else:
                cb,_,sh=functions.get(index,(None,None,None))
                if cb and module_types[module_sha].get(typ)!=cb['typeSignature']:return None
            if not cb:return None
            return dict(signature=cb['typeSignature'],source=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return recognize(source,body['typeSignature'],initializer=delegates.get(module_sha,{}).get('initializer'),resolve_usage=resolver.usage,constructor=constructor,base_candidates=no_effect_bases.get(owner,()),resolve_call=resolve_call)
    def folded_base_constructor(owner,method,body,module_sha,parameters,lifted):
        """Replace an exact inherited store body with its original base initializer.

        Binaryen can fold an inlined derived constructor into the base function.
        Matching signatures alone is insufficient: the loaded function identity,
        every parameter type, and all written field identities must also agree.
        """
        if method['name']!='.ctor'or method['flags']&0x10 or not parameters or lifted['kind']not in ('constructor-stores','typed-object-ir'):return None
        t=md['types'][owner]
        if t['parentTypeIndex']<0:return None
        parent=resolver.registered_type(t['parentTypeIndex']).get('typeDefinitionIndex')
        if parent is None or md['types'][parent]['genericContainerIndex']>=0:return None
        if any(not receiver_compatible(parent,layouts[owner][offset].get('declaringTypeIndex'))for offset in lifted['fields']):return None
        matches=[];pt=md['types'][parent]
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[parent])
        for cm in md['methods'][pt['methodStart']:pt['methodStart']+pt['methodCount']]:
            if cm['name']!='.ctor'or cm['flags']&0x10 or cm['parameterCount']!=method['parameterCount']or not method_accessible(cm['flags']&7,parent,owner):continue
            sl=slots[cm['index']-pt['methodStart']]
            if sl=='-1':continue
            arguments=[];adaptations=[]
            for n,p in enumerate(parameters):
                source_type=struct.unpack_from('<i',raw,pstart+(method['parameterStart']+n)*12+8)[0]
                base_type=struct.unpack_from('<i',raw,pstart+(cm['parameterStart']+n)*12+8)[0]
                source_name=resolver.registered_type(source_type)['name'];base_name=resolver.registered_type(base_type)['name']
                argument='@'+p['name'].lstrip('@')
                if source_name!=base_name:
                    # An enum descriptor is admitted only after proving its int32 backing field.
                    if p['storage']!='enum'or descriptor(base_type,owner)['storage']!='int':break
                    argument='unchecked((int)('+argument+'))'
                    adaptations.append(dict(parameter=n,sourceType=source_name,baseType=base_name,conversion='enum-int32-bits'))
                arguments.append(argument)
            if len(arguments)!=len(parameters):continue
            cb,_,sh=functions.get(int(sl,16),(None,None,None))
            if not cb or (sh,cb['functionIndex'],cb['sha256'],cb['typeSignature'])!=(module_sha,body['functionIndex'],body['sha256'],body['typeSignature']):continue
            matches.append(dict(metadataMethodIndex=cm['index'],owner=resolver.name(parent),proof='identical-source-function-and-parameters',source=dict(slot=int(sl,16),segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']),initializer=' : base('+', '.join(arguments)+')',argumentSourceIndices=list(range(len(parameters))),parameterAdaptations=adaptations))
        return matches[0]if len(matches)==1 else None
    import bisect
    image_starts=[(int(i),n)for n,i in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M)]
    def assembly_of(ti):
        if not image_starts:return None
        at=bisect.bisect_right([i for i,_ in image_starts],ti)-1
        return image_starts[at][1]if at>=0 else None
    by_val={t['byvalTypeIndex']:t['index']for t in md['types']}
    def within(inner,outer):
        # C# private access: the declaring type and every type nested in it.
        seen=0
        while inner is not None and seen<16:
            if inner==outer:return True
            parent=md['types'][inner]['declaringIl2CppTypeIndex'];inner=by_val.get(parent)if parent>=0 else None;seen+=1
        return False
    def method_accessible(visibility,declaring,owner):
        # C# member access from `owner`, which also sees what its enclosing types can access.
        if declaring==owner:return True
        same=assembly_of(declaring)is not None and assembly_of(declaring)==assembly_of(owner)
        if assembly_of(declaring)is not None and not same:
            # IL2CPP may inline across an internal declaring type. Public member
            # flags alone do not make that type name legal in the caller assembly.
            current=declaring
            for _ in range(16):
                t=md['types'][current]
                if t['flags']&7 in (0,5,6):return False
                parent=t['declaringIl2CppTypeIndex']
                if parent<0:break
                current=by_val.get(parent)
                if current is None:return False
        if visibility==6:return True
        enclosing=[];current=owner
        while current is not None and len(enclosing)<16:
            enclosing.append(current);parent=md['types'][current]['declaringIl2CppTypeIndex'];current=by_val.get(parent)if parent>=0 else None
        family=any(receiver_compatible(e,declaring)for e in enclosing)
        return {1:within(owner,declaring),2:same and family,3:same,4:family,5:same or family}.get(visibility,False)
    def accessible(visibility,declaring,receiver,owner):
        same=assembly_of(declaring)is not None and assembly_of(declaring)==assembly_of(owner)
        # Protected instance access: an accessing (or enclosing) type that derives from the
        # declaring type, through a receiver of that accessing type.
        enclosing=[];current=owner
        while current is not None and len(enclosing)<16:
            enclosing.append(current);parent=md['types'][current]['declaringIl2CppTypeIndex'];current=by_val.get(parent)if parent>=0 else None
        family=any(receiver_compatible(e,declaring) and receiver_compatible(receiver,e)for e in enclosing)
        return {6:True,1:within(owner,declaring),3:same,4:family,5:same or family,2:same and family}.get(visibility,False)
    reference_cache={}
    def reference_layout(ti,owner=None):
        key=ti,owner
        if key not in reference_cache:
            layout={};current=ti;depth=0
            while current is not None and 0<=current<len(md['types'])and depth<32:
                if md['types'][current]['genericContainerIndex']<0:
                    for at,f in layout_for(current,current).items():
                        vis=f.get('sourceFieldVisibility')
                        if at not in layout and (vis==6 if owner is None else accessible(vis,current,ti,owner)):
                            binding=target_fields.get(f['metadataFieldIndex'])
                            if binding and current!=owner:f=dict(f,target=binding['targetMember'],targetApiAdapter=binding['proof'])
                            layout[at]=decorate(f,owner if owner is not None else current)if f['storage']=='reference'else f
                parent=md['types'][current]['parentTypeIndex']
                current=definition_of(parent)if parent>=0 else None;depth+=1
            reference_cache[key]=layout
        return reference_cache[key]
    call_cache={};call_rejections={}
    def bound_calls(owner,module_sha,object_abi=False):
        def lookup(key):
            target=source_call(owner,module_sha,key,object_abi)
            if target is None:raise ValueError('State IR call target is not uniquely bound to source metadata: '+call_rejections.get((owner,module_sha,key,object_abi,None),'unknown')+' @ '+key[0]+' '+str(key[1]))
            return target
        return lookup
    def source_call(owner,module_sha,key,object_abi=False,choice=None):
        cache_key=owner,module_sha,key,object_abi,choice
        if cache_key in call_cache:return call_cache[cache_key]
        call_cache[cache_key]=None
        def reject(tag):
            call_rejections[cache_key]=tag
        try:
            kind,index,type_index=key
            choices=function_methods.get((module_sha,index),[])if kind=='direct'else[(mi,index)for mi in slot_methods.get(index,[])]
            # A constant table slot can be canonicalized to a function shared
            # by several original slots. Keep its declared identity when the
            # receiver admits it; otherwise bind only the exact same function
            # through another original slot and a unique source receiver.
            table_original=set(choices);table_aliases=[];table_dispatch=None
            if kind=='indirect'and object_abi:
                entry,_,entry_sh=functions.get(index,(None,None,None))
                if entry:
                    table_aliases=function_methods.get((entry_sh,entry['functionIndex']),[])
                    table_dispatch=dict(segmentSha256=entry_sh,functionIndex=entry['functionIndex'],sha256=entry['sha256'])
                if choice is None and len(choices)==1 and len(table_aliases)>1:
                    primary=source_call(owner,module_sha,key,True,choices[0])
                    if primary and not(primary['static']or primary.get('constructor')or primary['result'].get('components')or value_type_definition(primary['receiverTypeIndex'])or any(p.get('byRef')or p.get('components')for p in primary['parameters'])):
                        if len(table_aliases)>64:
                            lazy=[(c,md['methods'][c[0]]['declaringType'],bool(md['methods'][c[0]]['flags']&0x10),md['methods'][c[0]]['parameterCount'])for c in table_aliases]
                            target=dict(foldedLazy=lazy,foldedIdentities=len(table_aliases),bind=lambda c,owner=owner,module_sha=module_sha,key=key:source_call(owner,module_sha,key,True,c))
                        else:
                            candidates=[t for t in(source_call(owner,module_sha,key,True,c)for c in table_aliases)if t]
                            target=dict(foldedCandidates=candidates,foldedIdentities=len(table_aliases))
                        # Every admissible alternate has the same physical body
                        # and instance ABI. Preserve its dead hidden-argument
                        # proof for local reaching-definition analysis, before
                        # the receiver selects the method identity.
                        target.update(methodInfoUnused=primary.get('methodInfoUnused',False),methodInfoParameter=primary.get('methodInfoParameter',True),metadataMethodIndex=primary['metadataMethodIndex'])
                        call_cache[cache_key]=target;return target
            original_choices=len(choices)
            alias=None;shared_aliases=None
            if choice is not None:
                if choice not in choices and choice not in table_aliases:return reject('folded choice outside callee identities')
                choices=[choice]
            elif kind=='direct'and len(choices)>1 and object_abi:
                # IL2CPP merges identical pure static functions across source
                # assemblies. Keep all identities; select a same-namespace API
                # only when names, metadata types, ABI and exact body agree.
                from grea.recovery.code.wasm.wasm_call_parameters import pure_static_alias
                shared_aliases=pure_static_alias(choices,owner,md,raw,pstart,psize,functions)
                if shared_aliases:choices=[shared_aliases['selected']]
            folded=list(choices)if len(choices)>1 else[]
            if len(choices)!=1 and object_abi:
                choices=forwarders.get((module_sha,key),[])
                if len(choices)==1:alias=dict(dispatch=dict(kind=kind,index=index,typeIndex=type_index),methodInfoParameter=False)
            if len(choices)!=1 and object_abi and folded and len(folded)>64:
                # Widely folded trivial bodies: cheap identities first; the IR binds only the few
                # candidates its receiver and stack admit.
                lazy=[(c,md['methods'][c[0]]['declaringType'],bool(md['methods'][c[0]]['flags']&0x10),md['methods'][c[0]]['parameterCount'])for c in folded]
                target=dict(foldedLazy=lazy,foldedIdentities=len(folded),bind=lambda c,owner=owner,module_sha=module_sha,key=key:source_call(owner,module_sha,key,True,c))
                call_cache[cache_key]=target;return target
            if len(choices)!=1 and object_abi and folded and len(folded)<=64:
                # Binaryen merged identical bodies. Keep each individually bindable identity;
                # the call site's receiver type selects one or the call stays a gap.
                candidates=[t for t in (source_call(owner,module_sha,key,True,c)for c in folded)if t]
                if candidates:
                    target=dict(foldedCandidates=candidates,foldedIdentities=len(folded))
                    call_cache[cache_key]=target;return target
                why=sorted({call_rejections.get((owner,module_sha,key,True,c),'?')for c in folded})
                return reject('callee function shared by several methods; none binds: '+'; '.join(why)[:160])
            if not choices and not original_choices and object_abi:
                adapter=call_adapter(module_sha,key)
                if adapter:
                    inner=adapter['callee'];identities=function_methods.get((inner['segmentSha256'],inner['functionIndex']),[])
                    if identities:
                        # Keep shared identities until the adapted operands can
                        # prove a unique receiver/parameter match in the IR.
                        target=source_call(owner,inner['segmentSha256'],('direct',inner['functionIndex'],0),True)
                        if target:
                            target=dict(target,callAdapter=adapter);call_cache[cache_key]=target;return target
            if len(choices)!=1:return reject('unmapped callee function'if not original_choices else'callee function shared by several methods')
            mi,sl=choices[0]
            cm=md['methods'][mi];cb,callee_module,sh=functions[sl]
            if not cb:return reject('callee has no source body')
            if cm['genericContainerIndex']>=0:return reject('generic method callee')
            if md['types'][cm['declaringType']]['genericContainerIndex']>=0:return reject('callee on generic type')
            if cm['flags']&0x400:return reject('abstract callee')
            constructor=cm['name']=='.ctor' and object_abi and not cm['flags']&0x10
            if not constructor and not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):return reject('callee name not representable')
            if cm['name'].startswith(('add_','remove_')):return reject('event accessor callee')
            if not object_abi and cm['name'].startswith(('get_','set_')):return reject('property callee needs object ABI')
            if kind=='direct'and not alias and not shared_aliases and choice is None and len(function_methods[sh,cb['functionIndex']])!=1:return reject('callee body folded with other methods')
            if kind=='indirect' and module_types[module_sha].get(type_index)!=(dict(params=cb['typeSignature']['params'][:-1],results=cb['typeSignature']['results'])if alias else cb['typeSignature']):return reject('indirect callee signature differs')
            ps=[]
            for n in range(cm['parameterCount']):
                pi=cm['parameterStart']+n
                if pi<0 or(pi+1)*12>psize:raise ValueError('Call parameter outside metadata')
                ps.append(descriptor(struct.unpack_from('<i',raw,pstart+pi*12+8)[0],owner,by_ref=object_abi))
            ret=descriptor(cm['returnTypeIndex'],owner)
            if object_abi:
                ret=decorate(ret,owner);ps=[decorate(p,owner)for p in ps]
            typeof_call=cm['name']=='GetTypeFromHandle' and resolver.name(cm['declaringType'])=='System.Type' and len(ps)==1 and ps[0].get('type')=='System.RuntimeTypeHandle'
            if typeof_call:ps=[dict(identity='type-handle',storage='type-handle',type='System.RuntimeTypeHandle')]
            delegate_ctor=constructor and len(ps)==2 and ps[0]['type']=='object' and ps[1]['storage']=='System.IntPtr' and is_delegate(cm['declaringType'])
            if delegate_ctor:ps=[ps[0],dict(ps[1],storage='method-pointer',identity='method-pointer')]
            if any(p['storage']not in ('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void','method-pointer','type-handle')and not(object_abi and (p.get('components')or p.get('scalarAbiField')or p.get('byRef')))for p in ps) or ret['storage']not in ('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void') and not (object_abi and (ret.get('components')or ret.get('scalarAbiField'))):
                bad=next((p for p in ps+[ret] if p['storage']not in ('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double','void')and not(object_abi and (p.get('components')or p.get('scalarAbiField')or p.get('byRef')))),ret)
                return reject('callee parameter or result type unsupported: '+str(bad['storage'])+(' by-ref'if bad.get('byRef')else''))
            abi=wasm_type
            static=bool(cm['flags']&0x10)
            if not method_accessible(cm['flags']&7,cm['declaringType'],owner):
                d=cm['declaringType']
                return reject('callee not accessible from owner: '+{1:'private',2:'famandassem',3:'internal',4:'protected',5:'protected-internal'}.get(cm['flags']&7,'compiler')+(' nested'if within(owner,d)else'')+(' outer'if within(d,owner)else'')+(' same-assembly'if assembly_of(d)==assembly_of(owner)else'')+(' derived'if receiver_compatible(owner,d)else''))
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',resolver.name(cm['declaringType'])):return reject('callee owner name not representable')
            if not object_abi and not static and cm['declaringType']!=owner:return reject('foreign instance callee needs object ABI')
            if cb['typeSignature']!=dict(params=([0x7f]if ret.get('components')else[])+([]if static else[0x7f])+[abi(p)for p in ps]+[0x7f],results=[]if ret['identity']=='void'or ret.get('components')else[abi(ret)]):return reject('callee WASM signature differs')
            target=dict(metadataMethodIndex=cm['index'],name=cm['name'],owner=resolver.name(cm['declaringType']),static=static,parameters=ps,result=ret,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],slot=sl,token=cm['token']))
            if constructor:target['constructor']=True
            if delegate_ctor:target['delegateConstructor']=True
            if typeof_call:target['typeofCall']=True
            if cm['flags']&0x40:
                if not object_abi:return reject('virtual callee needs object ABI')
                # A direct call to a virtual method is non-virtual dispatch: C# can
                # express it only as a sealed/final call or a base call from `this`.
                target.update(virtual=True,sealedDispatch=bool(cm['flags']&0x20 or md['types'][cm['declaringType']]['flags']&0x100))
            from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter
            target['methodInfoUnused']=unused_entry_parameter(callee_module[cb['offset']:cb['offset']+cb['bytes']],len(cb['typeSignature']['params'])-1)
            if object_abi and not constructor:
                offset=int(bool(ret.get('components')))+int(not static)
                target['unusedReferenceParameters']=[n for n,p in enumerate(ps)if p['storage']=='reference'and not p.get('byRef')and unused_entry_parameter(callee_module[cb['offset']:cb['offset']+cb['bytes']],offset+n)]
            if object_abi and not static and not constructor and not cm['flags']&0x40:
                # Optimized calls may pass an unrelated register for a dead
                # instance argument. Prove the original entry value has no
                # reaching reads, including after local register reuse.
                target['receiverUnused']=unused_entry_parameter(callee_module[cb['offset']:cb['offset']+cb['bytes']],int(bool(ret.get('components'))))
            if shared_aliases:target['sharedBodyAliases']=shared_aliases
            target.update(operator_contract(cm['name'],cm['flags'],ps,ret))
            if alias:target.update(methodInfoParameter=False,forwardedCall=alias)
            if table_dispatch and len(table_aliases)>1:
                nominal=(mi,index)in table_original
                if not nominal and (static or constructor or not target.get('methodInfoUnused')):return reject('table alias requires unused hidden context on an instance method')
                target['tableAliasEvidence']=dict(dispatchSlot=index,methodSlot=sl,nominal=nominal,dispatchSource=table_dispatch,source=target['evidence'])
            if object_abi:
                target['receiverIdentity']=descriptor(md['types'][cm['declaringType']]['byvalTypeIndex'],owner)['identity'];target['receiverTypeIndex']=cm['declaringType']
                if cm['name'].startswith(('get_','set_')):
                    prop=property_of(cm,mi,ps)
                    if prop is None:return reject('property identity ambiguous or name differs')
                    target.update(prop)
            call_cache[cache_key]=target;return target
        except (ValueError,KeyError,IndexError)as error:return reject('callee metadata unreadable: '+str(error)[:120])

    invoker_cache={}
    def invoker(module_sha,key):
        """Exact IL2CPP virtual/interface invoker reached by a call, else None."""
        kind,index,type_index=key
        if kind=='direct':cb=modules.get(module_sha,{}).get(index);data=module_bytes.get(module_sha);sh=module_sha
        else:cb,data,sh=functions.get(index,(None,None,None))
        if not cb:return None
        if kind=='indirect' and module_types[module_sha].get(type_index)!=cb['typeSignature']:return None
        cache_key=sh,cb['functionIndex']
        if cache_key not in invoker_cache:
            from grea.recovery.code.wasm.wasm_virtual_dispatch import recognize
            info=recognize(data[cb['offset']:cb['offset']+cb['bytes']],cb['typeSignature'])
            if info and ('fixedSlot'in info or 'argumentCopies'in info):
                # The literal only replaces the slot operand, never a hidden
                # result pointer, receiver, source argument or MethodInfo.
                inner=dict(params=[0x7f]*(1+int(info['structReturn']))+info['arguments']+[0x7f],results=info['results'])
                lookup=modules[sh].get(info['lookup'])
                if module_types[sh].get(info['typeIndex'])!=inner or not lookup or lookup['typeSignature']!=dict(params=[0x7f]*(3 if info['kind']=='interface'else 2),results=[0x7f]):info=None
            invoker_cache[cache_key]=info and dict(info,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return invoker_cache[cache_key]
    virtual_cache={}
    def virtual_target(owner,info,type_index,slot):
        """The method occupying `slot` in the static receiver type, as a source call target."""
        key=owner,info['kind'],type_index,slot,str(info['arguments']),str(info['results']),info['structReturn'],tuple(sorted(info['evidence'].items()))
        if key in virtual_cache:
            if isinstance(virtual_cache[key],str):raise ValueError(virtual_cache[key])
            return virtual_cache[key]
        def fail(reason):
            virtual_cache[key]='Object IR '+info['kind']+' call: '+reason;raise ValueError(virtual_cache[key])
        current=type_index;found=None;depth=0
        while current is not None and 0<=current<len(md['types']) and depth<32 and found is None:
            t=md['types'][current]
            if t['genericContainerIndex']>=0:
                if current==type_index:fail('receiver type is generic')
                parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1;continue
            matches=[m for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if m['flags']&0x40 and m['slot']==slot]
            if len(matches)>1:fail('slot shared by several declarations')
            found=matches[0]if matches else None
            if info['kind']=='interface':break
            parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1
        if found is None:fail('no virtual declaration occupies the slot')
        cm=found
        if cm['genericContainerIndex']>=0:fail('generic method')
        if not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):fail('callee name not representable')
        if cm['name'].startswith(('add_','remove_'))or cm['name'].startswith('op_'):fail('accessor or operator callee')
        ps=[]
        for n in range(cm['parameterCount']):
            pi=cm['parameterStart']+n
            if pi<0 or(pi+1)*12>psize:fail('parameter outside metadata')
            try:ps.append(decorate(descriptor(struct.unpack_from('<i',raw,pstart+pi*12+8)[0],owner,by_ref=True),owner))
            except ValueError as error:fail('parameter: '+str(error))
        try:ret=decorate(descriptor(cm['returnTypeIndex'],owner),owner)
        except ValueError as error:fail('result: '+str(error))
        scalar=('reference','int','uint','char','sbyte','byte','short','ushort','long','ulong','bool','enum','float','double')
        if any(p['storage']not in scalar and not(p.get('byRef')or p.get('components')or p.get('scalarAbiField'))for p in ps)or ret['storage']not in scalar+('void',)and not(ret.get('components')or ret.get('scalarAbiField')):fail('parameter or result type unsupported')
        abi=wasm_type
        if [abi(p)for p in ps]!=info['arguments'] or bool(ret.get('components'))!=info['structReturn'] or info['results']!=([]if ret['identity']=='void'or ret.get('components')else[abi(ret)]):fail('invoker ABI differs from declaration')
        for copy in info.get('argumentCopies',[]):
            n=copy['parameter']
            if not 0<=n<len(ps) or ps[n].get('byRef') or not ps[n].get('components'):fail('invoker copy is not a complete by-value record')
            from grea.recovery.code.wasm.wasm_state_ir import ELEMENT_SIZES
            fields=ps[n]['components'];end=0
            for at,f in sorted(fields.items()):
                size=ELEMENT_SIZES.get(f['storage'])
                if not size or at!=end:fail('invoker copy record has unproved padding')
                end+=size
            if end!=copy['bytes']:fail('invoker copy width differs from the original record')
        declaring=cm['declaringType']
        if not method_accessible(cm['flags']&7,declaring,owner):fail('callee not accessible from owner')
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',resolver.name(declaring)):fail('callee owner name not representable')
        target=dict(metadataMethodIndex=cm['index'],name=cm['name'],owner=resolver.name(declaring),static=False,parameters=ps,result=ret,
                    evidence=dict(info['evidence'],dispatch=info['kind'],slot=slot,token=cm['token']),invoker=info['kind'],dispatchSlot=slot,
                    receiverIdentity=descriptor(md['types'][declaring]['byvalTypeIndex'],owner)['identity'],receiverTypeIndex=declaring,dispatchTypeIndex=type_index)
        if cm['name'].startswith(('get_','set_')):
            prop=property_of(cm,cm['index'],ps)
            if prop is None:fail('property identity ambiguous or name differs')
            target.update(prop)
        virtual_cache[key]=target;return target
    read_cache={}
    spec_index=None
    def generic_accessor_bodies(mi,inst):
        """Functions implementing definition `mi` for class instantiation index `inst` (no method arguments)."""
        nonlocal spec_index
        if spec_index is None:
            spec_index=defaultdict(set)
            if generic_specs:
                table=image.words(resolver.spec_table,resolver.spec_count*3)
                for (sh,fn),specs in generic_specs.items():
                    for c in specs:
                        if table[3*c+2]==0xffffffff:spec_index[table[3*c],table[3*c+1]].add((sh,fn));spec_entries[table[3*c]].append((c,table[3*c+1],sh,fn))
        return spec_index.get((mi,inst),set())
    spec_entries=defaultdict(list)
    def generic_constructor(owner,module_sha,key,definition,cargs):
        """A constructor call on a fresh closed generic object whose MethodInfo argument is NULL
        (delegate constructors): bind the definition's .ctor spec implemented by this function."""
        kind,index,_=key
        if kind=='direct':sh,fn=module_sha,index
        else:
            entry=functions.get(index)
            if not entry or not entry[0]:return None
            sh,fn=entry[2],entry[0]['functionIndex']
        if not isinstance(definition,int) or not 0<=definition<len(md['types']) or not cargs:return None
        generic_accessor_bodies(-1,-1);t=md['types'][definition];found=[]
        for cm in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
            if cm['name']!='.ctor' or cm['flags']&0x10:continue
            for c,inst,esh,efn in spec_entries.get(cm['index'],()):
                if (esh,efn)!=(sh,fn):continue
                if inst not in inst_args:
                    try:inst_args[inst]=resolver.inst(inst)
                    except ValueError:inst_args[inst]=None
                if inst_args[inst] is not None and shares(inst_args[inst],cargs):found.append((cm,c));break
        if len(found)==1:
            cm,c=found[0]
            return generic_call(owner,module_sha,key,dict(kind='generic-method',metadataMethodIndex=cm['index'],methodSpecIndex=c,classArguments=cargs,methodArguments=[]))
        return delegate_constructor(owner,sh,fn,definition,cargs) or adapted_delegate(owner,module_sha,key,definition,cargs)
    def fresh_delegate(owner,module_sha,key,definition):
        kind,index,_=key
        if kind=='direct':sh,fn=module_sha,index
        else:
            entry=functions.get(index)
            if not entry or not entry[0]:return None
            sh,fn=entry[2],entry[0]['functionIndex']
        return delegate_constructor(owner,sh,fn,definition) or adapted_delegate(owner,module_sha,key,definition)
    def adapted_delegate(owner,module_sha,key,definition,cargs=None):
        # A fresh delegate's runtime constructor can omit only the NULL hidden
        # argument. Preserve all three explicit operands and the fresh receiver.
        adapter=call_adapter(module_sha,key)
        if not adapter or adapter['inputSignature']!=dict(params=[0x7f]*3,results=[])or adapter['arguments']!=[dict(parameter=i)for i in range(3)]+[dict(constant=0,wasmType=0x7f)]:return None
        inner=adapter['callee'];target=delegate_constructor(owner,inner['segmentSha256'],inner['functionIndex'],definition,cargs)
        return dict(target,callAdapter=adapter)if target else None
    def delegate_constructor(owner,sh,fn,definition,cargs=None):
        """Delegate constructors are runtime-implemented (no dump RVA). IL invokes only the newobj
        constructor on a fresh object, and a delegate type declares exactly one .ctor(object, IntPtr)."""
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        cb=modules.get(sh,{}).get(fn)
        if not cb or cb['typeSignature']!=dict(params=[0x7f]*4,results=[]) or not is_delegate(definition):return None
        t=md['types'][definition]
        ctors=[m for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if m['name']=='.ctor']
        if len(ctors)!=1 or ctors[0]['parameterCount']!=2 or ctors[0]['flags']&0x10:return None
        cm=ctors[0];vis=cm['flags']&7
        if not (vis==6 or vis in (3,5) and assembly_of(definition)==assembly_of(owner) or definition==owner):return None
        generic=(cargs,[])if cargs else None
        try:
            ps=[descriptor(struct.unpack_from('<i',raw,pstart+(cm['parameterStart']+n)*12+8)[0],owner,generic=generic)for n in range(2)]
        except (ValueError,struct.error):return None
        if ps[0]['type']!='object' or ps[1]['storage']!='System.IntPtr':return None
        owner_name=csharp_type(resolver.name(definition))
        if owner_name is None:return None
        if cargs:
            rendered=[csharp_type(a.get('name',''))for a in cargs]
            if None in rendered:return None
            owner_name+='<'+', '.join(rendered)+'>'
        target=dict(metadataMethodIndex=cm['index'],name='.ctor',owner=owner_name,static=False,parameters=[ps[0],dict(ps[1],storage='method-pointer',identity='method-pointer')],
                    result=dict(identity='void',storage='void',type='void'),receiverTypeIndex=definition,constructor=True,delegateConstructor=True,
                    evidence=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],token=cm['token'],binding='delegate-single-runtime-constructor'))
        if cargs:target['receiverTypeName']=owner_name
        else:target['receiverIdentity']=descriptor(t['byvalTypeIndex'],owner)['identity']
        return target
    spec_insts=None;inst_args={}
    def shared_accessor_bodies(mi,cargs):
        """Functions for `mi` whose class instantiation shares with cargs (IL2CPP's object-shared form)."""
        nonlocal spec_insts
        if spec_insts is None:
            generic_accessor_bodies(-1,-1);spec_insts=defaultdict(set)
            for d,i in spec_index:spec_insts[d].add(i)
        found=set()
        for i in sorted(spec_insts.get(mi,())):
            if i not in inst_args:
                try:inst_args[i]=resolver.inst(i)
                except ValueError:inst_args[i]=None
            if inst_args[i] is not None and shares(inst_args[i],cargs):found|=spec_index[mi,i]
        return found
    def inlined_generic_read(owner,definition,address,offset,op,align,exclude=None):
        # address: the generic instance Il2CppType; its class inst selects the exact method specs.
        try:cargs=closed_class_arguments(definition,address)
        except (ValueError,IndexError,KeyError):return None
        found=inlined_read(owner,definition,offset,op,align,exclude,cargs)
        if found and isinstance(address,(list,tuple)):
            found=dict(found,inlinedAccessor=dict(found['inlinedAccessor'],closedReceiverArguments=True))
        return found
    ancestor_cache={}
    def accessor_ancestors(ti,cargs):
        # Carry the actual arguments through every original parent declaration:
        # Child : Mid<Node>, Mid<T> : Base<T> must never become Base<object>.
        key=ti,arguments_key(cargs)
        if key in ancestor_cache:return ancestor_cache[key]
        chain=[];seen=set();current=ti;args=cargs
        try:
            from grea.recovery.code.wasm.generic_declarations import type_parameters
            while current is not None:
                if current in seen or len(chain)>=32 or not 0<=current<len(md['types']):raise ValueError('Unproved accessor ancestry')
                t=md['types'][current]
                if len(type_parameters(raw,t))!=len(args):raise ValueError('Unclosed accessor ancestor')
                seen.add(current);chain.append((current,args))
                parent=t['parentTypeIndex']
                if parent<0:break
                td=substitute(resolver.registered_type(parent),(args,[]))
                current=(td.get('definition')or td).get('typeDefinitionIndex');args=td.get('arguments',[])
            ancestor_cache[key]=chain
        except (ValueError,IndexError,KeyError):ancestor_cache[key]=[]
        return ancestor_cache[key]
    closed_layout_cache={}
    def closed_reference_layout(ti,arguments,owner):
        # Raw generic-definition offsets are reusable only for closed reference
        # arguments. Value instantiations may change layout and remain opaque.
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        try:
            args=closed_class_arguments(ti,arguments)
            key=ti,arguments_key(args),owner
            if key in closed_layout_cache:return closed_layout_cache[key]
            closed_layout_cache[key]={};chain=accessor_ancestors(ti,args)
            if not chain or not any(a for _,a in chain):return {}
            layout={};occupied=set()
            for current,cargs in chain:
                if any(not closed_reference(a)for a in cargs):return {}
                receiver=csharp_type(resolver.name(current)+('<'+', '.join(a['name']for a in cargs)+'>'if cargs else''))
                if receiver is None:return {}
                for offset,f in layout_for(current,owner,generic=(cargs,[])if cargs else None).items():
                    if offset in occupied:return {}  # no overlapping inherited fields
                    occupied.add(offset);vis=f.get('sourceFieldVisibility')
                    if not accessible(vis,current,ti,owner) or not method_accessible(vis,current,owner):continue
                    if f.get('sourceFieldReadonly'):f=dict(f,readOnly=True)
                    proof=dict(receiverDefinitionIndex=ti,declaringTypeIndex=current,metadataFieldIndex=f['metadataFieldIndex'],offset=offset,classArguments=[a['name']for a in cargs],receiverAncestry=[dict(typeDefinitionIndex=d,classArguments=[a['name']for a in aa])for d,aa in chain])
                    if f['storage']=='reference':f=decorate(f,owner)
                    layout[offset]=dict(f,closedGenericField=proof,fieldReceiverType=receiver)
            closed_layout_cache[key]=layout
            return layout
        except (ValueError,IndexError,KeyError):return {}
    closed_accessor_cache={}
    def closed_accessor_bodies(mi,cargs):
        key=mi,arguments_key(cargs)
        if key not in closed_accessor_cache:
            shared=shared_accessor_bodies(mi,cargs);exact=set()
            for inst in spec_insts.get(mi,()):
                args=inst_args.get(inst)
                if args is not None and arguments_key(args)==arguments_key(cargs):exact|=generic_accessor_bodies(mi,inst)
            closed_accessor_cache[key]=exact or shared
        return closed_accessor_cache[key]
    def inlined_read(owner,ti,offset,op,align,exclude=None,cargs=()):
        """LLVM inlines trivial accessors; recover `x.Prop` when exactly one accessible
        parameterless non-virtual instance method of the receiver type is `return this.<offset>`."""
        key=owner,ti,arguments_key(cargs),offset,op,align
        if key in read_cache:
            found=read_cache[key]
            # The method being recovered is never its own inlined accessor.
            return None if found and found['inlinedAccessor']['metadataMethodIndex']==exclude else found
        read_cache[key]=None
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        matches=[];chain=accessor_ancestors(ti,cargs)
        for current,args in chain:
            t=md['types'][current]
            if current not in blocks:continue
            slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[current])
            for n,m in enumerate(md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                if m['flags']&0x10 or m['parameterCount'] or m['genericContainerIndex']>=0 or m['name'].startswith('.'):continue
                if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                if args:
                    bodies=closed_accessor_bodies(m['index'],args)
                    if len(bodies)!=1:continue
                    sh,fn=next(iter(bodies));cb=modules.get(sh,{}).get(fn);data=module_bytes[sh]
                else:
                    if n>=len(slots) or slots[n]=='-1':continue
                    cb,data,sh=functions.get(int(slots[n],16),(None,None,None))
                if not cb or cb['bytes']>32 or cb['typeSignature']['params']!=[0x7f,0x7f]:continue
                try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                except (ValueError,IndexError):continue
                if [r for r in code if r!=(0x0f,)]==[(0x20,0),(op,align,offset),(0x0b,)]:matches.append((m,cb,sh,args))
        if len({m['name']for m,_,_,_ in matches})==1:matches=matches[:1]   # hiding: most derived first
        if len(matches)!=1:return None
        cm,cb,sh,args=matches[0];declaring=cm['declaringType']
        if not method_accessible(cm['flags']&7,declaring,owner):return None
        if not re.fullmatch(r'[A-Za-z_]\w*',cm['name']):return None
        try:ret=decorate(descriptor(cm['returnTypeIndex'],owner,generic=(args,[])if args else None),owner)
        except ValueError:return None
        memory=MEMORY.get(ret['storage'])
        if not memory or (memory[0],memory[1])!=(op,align) or ret.get('components'):return None
        result_abi=0x7d if ret['storage']=='float'else 0x7c if ret['storage']=='double'else 0x7e if ret['storage']in ('long','ulong')else 0x7f
        if cb['typeSignature']['results']!=[result_abi]:return None
        if cm['name'].startswith('get_'):
            prop=property_of(cm,cm['index'],[])
            if prop is None or prop.get('propertyKind')!='get':return None
            target=prop['propertyName']
        else:target=cm['name']+'()'
        proof=dict(metadataMethodIndex=cm['index'],segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])
        if args:proof['genericClassArguments']=[a['name']for a in args]
        if any(a for _,a in chain):
            proof['receiverAncestry']=[dict(typeDefinitionIndex=d,classArguments=[a['name']for a in aa])for d,aa in chain[:next(n for n,(d,_)in enumerate(chain)if d==declaring)+1]]
        read_cache[key]=dict(ret,target=target,inlinedAccessor=proof)
        return None if cm['index']==exclude else read_cache[key]
    def is_delegate(ti):
        parent=md['types'][ti]['parentTypeIndex']
        return parent>=0 and resolver.registered_type(parent).get('name')=='System.MulticastDelegate'
    group_cache={}
    def method_group(owner,mi):
        key=owner,mi
        if key not in group_cache:
            from grea.recovery.code.wasm.owner_lowering import bind_method_group
            def base_of(ti):
                parent=md['types'][ti]['parentTypeIndex']
                return definition_of(parent)if parent>=0 else None
            try:group_cache[key]=bind_method_group(md,owner,mi,resolver.name,base_of,method_accessible)
            except ValueError as error:group_cache[key]=str(error)
        if isinstance(group_cache[key],str):raise ValueError(group_cache[key])
        return group_cache[key]
    noop_cache={}
    def noop_function(sh,fn,depth=0):
        """Body is `end`, or argument pushes then a call to another such body (empty base ctors)."""
        key=sh,fn
        if key in noop_cache:return noop_cache[key]
        noop_cache[key]=False
        cb=modules.get(sh,{}).get(fn)
        if not cb or cb['bytes']>48 or depth>8:return False
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        try:code,_=instructions(module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
        except (ValueError,IndexError):return False
        code=[r for r in code if r!=(0x0f,)]
        # A constant-address load that is dropped has no effect (write-barrier remnants).
        while len(code)>=3 and code[0][0]==0x41 and code[1]==(0x28,2,0) and code[2]==(0x1a,):code=code[3:]
        pushes=0
        while pushes<len(code) and code[pushes][0]in (0x20,0x41):pushes+=1
        if code==[(0x0b,)]:noop_cache[key]=True
        elif len(code)==pushes+2 and code[pushes][0]==0x10 and code[-1]==(0x0b,) and code[0]==(0x20,0):
            callee=modules[sh].get(code[pushes][1])
            noop_cache[key]=bool(callee) and len(callee['typeSignature']['params'])==pushes and not callee['typeSignature']['results'] and noop_function(sh,code[pushes][1],depth+1)
        return noop_cache[key]
    trivial_cache={}
    def trivial_constructor(owner,ti):
        """`new T()` whose accessible parameterless constructor compiles to nothing (LLVM inlined it away)."""
        key=owner,ti
        if key in trivial_cache:return trivial_cache[key]
        trivial_cache[key]=None
        if type(ti)is not int or not 0<=ti<len(md['types']) or ti not in blocks:return None
        t=md['types'][ti]
        zero=[(n,m)for n,m in enumerate(md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])if m['name']=='.ctor'and not m['flags']&0x10 and m['parameterCount']==0]
        if len(zero)!=1:return None
        n,m=zero[0];vis=m['flags']&7
        if not (ti==owner or within(owner,ti) or vis==6 or vis in (3,5) and assembly_of(ti)==assembly_of(owner)):return None
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[ti])
        if n>=len(slots) or slots[n]=='-1':return None
        cb,_,sh=functions.get(int(slots[n],16),(None,None,None))
        if not cb or not noop_function(sh,cb['functionIndex']):return None
        trivial_cache[key]=dict(metadataMethodIndex=m['index'],identity=descriptor(t['byvalTypeIndex'],owner)['identity'],evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return trivial_cache[key]
    spec_functions=None
    def rgctx_call(owner,usage,offset,nargs,signature):
        """M's shared body must be: push params/constants; M->klass->rgctx_data[offset] as the
        callee MethodInfo; call through its method pointer; return. Then the caller's inlined
        sequence is a call to M itself."""
        nonlocal spec_functions
        from grea.recovery.code.wasm.wasm_record_structures import instructions
        from grea.recovery.code.wasm.wasm_state_frames import strip_dispatch_register
        if usage.get('kind')!='generic-method':raise ValueError('Object IR RGCTX base is not a generic method spec')
        if spec_functions is None:
            spec_functions=defaultdict(list)
            for key,specs in generic_specs.items():
                for c in specs:spec_functions[c].append(key)
        def chain(code,pos,mi):
            if code[pos:pos+3]!=[(0x20,mi),(0x28,2,16),(0x28,2,96)]:return None,pos
            pos+=3;at=0
            if pos+1<len(code) and code[pos][0]==0x41 and code[pos+1]in ((0x6a,),(0x6b,)):at=code[pos][1]if code[pos+1]==(0x6a,)else -code[pos][1];pos+=2
            if pos<len(code) and code[pos][:2]==(0x28,2):return at+code[pos][2],pos+1
            return None,pos
        candidates=list(spec_functions.get(usage['methodSpecIndex'],()))
        if not usage['methodArguments']:
            # Closed specs share the canonical (object-shared) implementation.
            candidates+=sorted(shared_accessor_bodies(usage['metadataMethodIndex'],usage['classArguments'])-set(candidates))
        for sh,fn in candidates:
            cb=modules.get(sh,{}).get(fn)
            if not cb or cb['bytes']>256:continue
            params=cb['typeSignature']['params'];mi=len(params)-1
            if mi<0 or cb['typeSignature']['results']!=signature['results']:continue
            try:code,_=instructions(module_bytes[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
            except (ValueError,IndexError):continue
            code=strip_dispatch_register([r for r in code if r!=(0x0f,)])
            pushes=[]
            for r in code[:nargs]:
                if r[0]==0x20 and r[1]<mi:pushes.append(('param',r[1]))
                elif r[0]==0x41:pushes.append(('const',r[1]))
                else:break
            if len(pushes)!=nargs:continue
            a,pos=chain(code,nargs,mi)
            b,pos=chain(code,pos,mi) if a==offset else (None,pos)
            if b!=offset or code[pos:pos+1]!=[(0x28,2,4)] or code[pos+1:pos+2]==[] or code[pos+1][0]!=0x11 or code[-1:]!=[(0x0b,)]:continue
            # A pure tail on the forwarded result (e.g. FindEntry(k) >= 0) must recur in the caller.
            tail=code[pos+2:-1]
            if any(r[0]not in (0x41,0x45,0x46,0x47,0x48,0x49,0x4a,0x4b,0x4c,0x4d,0x4e,0x4f,0x6a,0x6b,0x6c,0x71,0x72,0x73,0x74,0x75,0x76)for r in tail) or len(tail)>12:continue
            if tail and signature['results']!=[0x7f]:continue
            target=generic_call(owner,sh,('direct',fn,0),usage)
            return dict(target=target,pushes=pushes,parameters=mi,tail=tail,evidence=dict(segmentSha256=sh,functionIndex=fn,sha256=cb['sha256']))
        raise ValueError('Object IR RGCTX call: inlined method is not a proven forwarder')
    def base_type_of(ti):
        parent=md['types'][ti]['parentTypeIndex']
        return resolver.registered_type(parent).get('typeDefinitionIndex')if parent>=0 else None
    def element_for(name,owner):
        # An allocated source string[]/object[] need not also occur in a method
        # signature. Their C# intrinsic element identities are unambiguous.
        if name in ('string[]','object[]'):return dict(identity=name[:-2],storage='reference',type=name[:-2])
        ed=array_elements.get(name)
        if not ed:return None
        return dict(ed,identity='owner')if ed.get('typeDefinitionIndex')==owner and ed.get('storage')=='reference'else ed
    value_layouts={}
    def value_layout(owner,ti):
        """Accessible instance fields of a value type, offsets relative to the unboxed value."""
        key=owner,ti
        if key not in value_layouts:
            value_layouts[key]=None
            if type(ti)is int and 0<=ti<len(md['types']) and value_type_definition(ti):
                members={at:decorate(f,owner)for at,f in layout_for(ti,owner,unboxed=True).items()if accessible(f.get('sourceFieldVisibility'),ti,ti,owner)}
                value_layouts[key]=members or None
        return value_layouts[key]
    write_cache={}
    def inlined_write(owner,ti,offset,op,align,exclude=None):
        """LLVM inlines trivial setters; recover `x.Prop = v` when exactly one accessible non-virtual
        property setter of the receiver type is `this.<offset> = value` with this store width."""
        key=owner,ti,offset,op,align
        if key not in write_cache:
            write_cache[key]=None
            from grea.recovery.code.wasm.wasm_record_structures import instructions
            matches=[];current=ti;depth=0
            while current is not None and 0<=current<len(md['types']) and depth<32:
                t=md['types'][current]
                if t['genericContainerIndex']>=0 or current not in blocks:
                    parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1;continue
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[current])
                for n,m in enumerate(md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                    if m['flags']&0x10 or m['parameterCount']!=1 or m['genericContainerIndex']>=0 or not m['name'].startswith('set_'):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if n>=len(slots) or slots[n]=='-1':continue
                    cb,data,sh=functions.get(int(slots[n],16),(None,None,None))
                    if not cb or cb['bytes']>32 or len(cb['typeSignature']['params'])!=3 or cb['typeSignature']['results']:continue
                    try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    if [r for r in code if r!=(0x0f,)]==[(0x20,0),(0x20,1),(op,align,offset),(0x0b,)]:matches.append((m,cb,sh))
                parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1
            if len({m['name']for m,_,_ in matches})==1:matches=matches[:1]
            if len(matches)==1:
                cm,cb,sh=matches[0]
                try:
                    param=decorate(descriptor(struct.unpack_from('<i',raw,pstart+cm['parameterStart']*12+8)[0],owner),owner)
                    prop=property_of(cm,cm['index'],[param])
                except (ValueError,struct.error):prop=None;param=None
                memory=MEMORY.get(param['storage'])if param else None
                if prop and prop.get('propertyKind')=='set' and memory and (memory[2],memory[1])==(op,align) and not param.get('components') and method_accessible(cm['flags']&7,cm['declaringType'],owner):
                    write_cache[key]=dict(param,target=prop['propertyName'],inlinedAccessor=dict(metadataMethodIndex=cm['index'],segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'],accessorKind='setter'))
        found=write_cache[key]
        return None if found and found['inlinedAccessor']['metadataMethodIndex']==exclude else found
    # Primitive spellings in type-info usages map to their System definitions (e.g. string.Empty).
    primitive_types={alias:t['index']for t in md['types']if t['namespace']=='System'for alias,name in (('string','String'),('object','Object'),('int','Int32'),('uint','UInt32'),('long','Int64'),('ulong','UInt64'),('float','Single'),('double','Double'),('bool','Boolean'),('char','Char'),('byte','Byte'),('sbyte','SByte'),('short','Int16'),('ushort','UInt16'))if t['name']==name and t['declaringIl2CppTypeIndex']<0}
    generic_static_cache={}
    def generic_static_type(owner,definition,cargs):
        """Static fields of a closed generic class: the definition's layout with class arguments."""
        from grea.recovery.code.wasm.wasm_state_ir import csharp_type
        if not isinstance(definition,int) or not 0<=definition<len(md['types']) or not cargs:return None
        key=owner,definition,str([a.get('name')for a in cargs])
        if key not in generic_static_cache:
            name=csharp_type(resolver.name(definition));rendered=[csharp_type(a.get('name',''))for a in cargs]
            if name is None or None in rendered:generic_static_cache[key]=None
            else:
                layout=layout_for(definition,owner,static_mode=True,generic=(cargs,[]))
                generic_static_cache[key]=dict(type=name+'<'+', '.join(rendered)+'>',fields={at:decorate(f,owner)for at,f in layout.items()})
        return generic_static_cache[key]
    system_type_index=next((t['index']for t in md['types']if t['namespace']=='System'and t['name']=='Type'and t['declaringIl2CppTypeIndex']<0),None)
    def value_descriptor(owner,ti):
        """Descriptor of a value type definition (primitive spellings for System.Int32 and the like)."""
        if type(ti)is not int or not 0<=ti<len(md['types']) or not value_type_definition(ti):return None
        try:return decorate(descriptor(md['types'][ti]['byvalTypeIndex'],owner),owner)
        except ValueError:return None
    def methodinfo_live(code,index=1):
        # The hidden MethodInfo parameter may be reused as a temporary (Binaryen coalescing) only
        # when no read of it can see the entry value.
        from grea.recovery.code.wasm.wasm_record_structures import tree
        from grea.recovery.code.wasm.wasm_state_ir import local_webs
        if not any(r[0]in (0x20,0x21,0x22)and r[1]==index for r in code):return False
        try:_,_,webs=local_webs(tree(code+([]if code[-1:]==[(0x0b,)]else[(0x0b,)])))
        except ValueError:return True
        return any(w['local']==index and 'entry'in w['defs']for w in webs.values())
    body_cache={}
    def constructor_body(owner,ti):
        """Structured body of the unique accessible parameterless constructor, metadata guard removed."""
        key=owner,ti
        if key in body_cache:return body_cache[key]
        body_cache[key]=None
        if type(ti)is not int or not 0<=ti<len(md['types']) or ti not in blocks:return None
        t=md['types'][ti]
        zero=[(n,m)for n,m in enumerate(md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])if m['name']=='.ctor'and not m['flags']&0x10 and m['parameterCount']==0]
        if len(zero)!=1:return None
        n,m=zero[0];vis=m['flags']&7
        if not (ti==owner or within(owner,ti) or vis==6 or vis in (3,5) and assembly_of(ti)==assembly_of(owner)):return None
        slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[ti])
        if n>=len(slots) or slots[n]=='-1':return None
        cb,data,sh=functions.get(int(slots[n],16),(None,None,None))
        if not cb or cb['bytes']>2048 or cb['typeSignature']!=dict(params=[0x7f,0x7f],results=[]):return None
        from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
        try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
        except (ValueError,IndexError):return None
        if code[:4]and code[0][0]==0x41 and code[1:4]==[(0x2d,0,0),(0x45,),(0x04,)]:
            flag=code[0][1];end=next((j for j in range(4,len(code)-3)if code[j:j+4]==[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]),None)
            if end is None:return None
            code=code[end+4:]
        code=[r for r in code if r!=(0x0f,)]
        if methodinfo_live(code):return None
        try:nodes=tree(code)
        except ValueError:return None
        body_cache[key]=dict(metadataMethodIndex=m['index'],nodes=nodes,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
        return body_cache[key]
    inline_cache={}
    def inlined_methods(owner,ti,first,exclude=None):
        """Parameterless instance methods of ti (and bases) whose body is `this` read once, then a tail
        starting with `first`; the caller must contain that tail verbatim after the receiver."""
        key=owner,ti,first
        if key not in inline_cache:
            from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
            found=[];current=ti;depth=0
            while current is not None and 0<=current<len(md['types']) and depth<32:
                t=md['types'][current]
                if t['genericContainerIndex']>=0 or current not in blocks:
                    parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1;continue
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[current])
                for n,m in enumerate(md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                    if m['flags']&0x10 or m['parameterCount'] or m['genericContainerIndex']>=0 or m['name'].startswith('.')or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if n>=len(slots) or slots[n]=='-1':continue
                    cb,data,sh=functions.get(int(slots[n],16),(None,None,None))
                    if not cb or cb['bytes']>512 or cb['typeSignature']['params']!=[0x7f,0x7f] or len(cb['typeSignature']['results'])>1:continue
                    try:code,local_types=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    if local_types:continue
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
                    found.append(dict(method=m,nodes=nodes,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256'])))
                parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1
            targets=[]
            for c in found:
                cm=c['method']
                if not method_accessible(cm['flags']&7,cm['declaringType'],owner):continue
                try:ret=decorate(descriptor(cm['returnTypeIndex'],owner),owner)
                except ValueError:continue
                target=dict(metadataMethodIndex=cm['index'],name=cm['name'],static=False,parameters=[],result=ret,nodes=c['nodes'],evidence=c['evidence'],receiverTypeIndex=cm['declaringType'])
                if cm['name'].startswith('get_'):
                    prop=property_of(cm,cm['index'],[])
                    if prop is None:continue
                    target.update(prop)
                targets.append(target)
            inline_cache[key]=targets
        return [t for t in inline_cache[key]if t['metadataMethodIndex']!=exclude]
    body_candidates={}
    def inline_bodies(owner,ti,exclude=None):
        """Parameterless instance methods of ti (and bases) whose full body (metadata guard removed) may
        appear inlined in the caller; each touches a field of `this` the caller cannot access directly."""
        key=owner,ti
        if key not in body_candidates:
            from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
            accessible_offsets=set(reference_layout(ti,owner))if ti!=owner else set(layouts.get(owner,{}))
            found=[];current=ti;depth=0
            while current is not None and 0<=current<len(md['types']) and depth<32:
                t=md['types'][current]
                if t['genericContainerIndex']>=0 or current not in blocks:
                    parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1;continue
                slots=re.findall(r'// RVA: (0x[0-9A-Fa-f]+|-1)',blocks[current])
                for n,m in enumerate(md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
                    if m['flags']&0x10 or m['parameterCount']>4 or m['genericContainerIndex']>=0 or m['name'].startswith('.')or not re.fullmatch(r'[A-Za-z_]\w*',m['name']):continue
                    if m['flags']&0x40 and not (m['flags']&0x20 or t['flags']&0x100):continue
                    if n>=len(slots) or slots[n]=='-1' or not method_accessible(m['flags']&7,current,owner):continue
                    cb,data,sh=functions.get(int(slots[n],16),(None,None,None))
                    count=m['parameterCount']
                    if not cb or cb['bytes']>1024 or len(cb['typeSignature']['params'])!=count+2 or len(cb['typeSignature']['results'])>1:continue
                    try:params=[decorate(descriptor(struct.unpack_from('<i',raw,pstart+(m['parameterStart']+k)*12+8)[0],owner),owner)for k in range(count)]
                    except (ValueError,struct.error):continue
                    if any(q['storage']not in ('reference','int','uint','bool','enum','char','byte','sbyte','short','ushort','float')or q.get('components')for q in params):continue
                    try:code,_=instructions(data[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
                    except (ValueError,IndexError):continue
                    if code[:4]and code[0][0]==0x41 and code[1:4]==[(0x2d,0,0),(0x45,),(0x04,)]:
                        flag=code[0][1];end=next((j for j in range(4,len(code)-3)if code[j:j+4]==[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]),None)
                        if end is None:continue
                        code=code[end+4:]
                    code=[r for r in code if r!=(0x0f,)]
                    if len(code)<3 or code[0]!=(0x20,0) or methodinfo_live(code,count+1) or any(r[0]in (0x23,0x24)or r[0]in (0x21,0x22)and r[1]<=count for r in code):continue
                    # Proof of inlining: some access on `this` targets a field the caller cannot name.
                    hidden=any(code[k]==(0x20,0)and 0x28<=code[k+1][0]<=0x3e and code[k+1][2]not in accessible_offsets for k in range(len(code)-1))
                    if not hidden:continue
                    try:nodes=tree(code)
                    except ValueError:continue
                    try:ret=decorate(descriptor(m['returnTypeIndex'],owner),owner)
                    except ValueError:continue
                    target=dict(metadataMethodIndex=m['index'],name=m['name'],result=ret,parameters=params,nodes=nodes,receiverTypeIndex=current,evidence=dict(segmentSha256=sh,functionIndex=cb['functionIndex'],sha256=cb['sha256']))
                    if m['name'].startswith(('get_','set_')):
                        prop=property_of(m,m['index'],params)
                        if prop is None:continue
                        target.update(prop)
                    found.append(target)
                parent=t['parentTypeIndex'];current=definition_of(parent)if parent>=0 else None;depth+=1
            body_candidates[key]=found
        return [t for t in body_candidates[key]if t['metadataMethodIndex']!=exclude]
    def registration_for(method, owner):
        match=re.fullmatch(r'<([A-Za-z_]\w*)>b__\d+_\d+',method['name'])
        if not match:raise ValueError('Generated state-machine or closure naming requires a separate source contract')
        t=md['types'][owner];candidates=[x for x in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if x['name']==match[1]and not x['parameterCount']and not x['flags']&0x10]
        if len(candidates)!=1:raise ValueError('Generated callback registration owner is ambiguous')
        wrapper=candidates[0];signature,slot=ordinal[owner,wrapper['index']-t['methodStart']];body,module,sha=functions[slot]
        found=[]
        for (module_sha,ci),binding in delegate_variants.items():
            if module_sha!=sha:continue
            try:shape=delegate_binding(module[body['offset']:body['offset']+body['bytes']],layouts[owner],binding,registrations=2)
            except (ValueError,IndexError):continue
            ctor=md['methods'][ci];dtype=resolver.usage(shape['typeAddress'])
            if dtype['kind']!='type-info' or dtype['type'].get('typeDefinitionIndex')!=ctor['declaringType']:continue
            dt=md['types'][ctor['declaringType']];invoke=[x for x in md['methods'][dt['methodStart']:dt['methodStart']+dt['methodCount']]if x['name']=='Invoke']
            if len(invoke)!=1 or invoke[0]['parameterCount'] or invoke[0]['returnTypeIndex']!=method['returnTypeIndex']:continue
            for registration in shape['bindings']:
                usage=resolver.usage(registration['methodAddress']);field=layouts[owner][registration['fieldOffset']]
                if usage['kind']!='method-definition' or usage['metadataMethodIndex']!=method['index'] or field.get('typeDefinitionIndex')!=ctor['declaringType']:continue
                prop=re.fullmatch(r'<(\w+)>k__BackingField',field['sourceName'])
                if not prop:raise ValueError('Generated callback source registration field is not a bounded property')
                found.append(dict(metadataMethodIndex=wrapper['index'],signature=signature,property=prop[1],field=field['target'],source=dict(segmentSha256=sha,functionIndex=body['functionIndex'],sha256=body['sha256'],slot=slot),runtimeBinding=binding,methodUsage=usage))
        if len(found)!=1:raise ValueError('Generated callback lacks unique source delegate registration')
        return found[0]

    def iterator_factory(owner,method,module_sha,source):
        from grea.recovery.code.wasm.wasm_iterator_factory import recognize
        if module_sha not in delegates:raise ValueError('Iterator allocator requires reviewed runtime binding')
        def describe(ti):
            if ti not in layouts:raise ValueError('Iterator type must be selected with its parent')
            t=md['types'][ti]
            if not re.fullmatch(r'<'+re.escape(method['name'])+r'>d__\d+',t['name'])or t['declaringIl2CppTypeIndex']!=md['types'][owner]['byvalTypeIndex']:raise ValueError('Iterator factory/declaring owner identity differs')
            fs=layouts[ti];state=[f for f in fs.values()if f['sourceName']=='<>1__state'and f['storage']=='int'];capture=[f for f in fs.values()if f['sourceName']=='<>4__this'and f.get('typeDefinitionIndex')==owner]
            if len(state)!=1 or len(capture)!=1:raise ValueError('Iterator state/captured owner layout unavailable')
            ctors=[m for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if m['name']=='.ctor'and m['parameterCount']==1]
            if len(ctors)!=1:raise ValueError('Iterator constructor identity ambiguous')
            cm=ctors[0];sig,sl=ordinal[ti,cm['index']-t['methodStart']];cb,module,_=functions[sl]
            p=descriptor(struct.unpack_from('<i',raw,pstart+cm['parameterStart']*12+8)[0],ti)
            if p['identity']!='int'or cb['typeSignature']!=dict(params=[0x7f]*3,results=[]):raise ValueError('Iterator constructor ABI differs')
            proof=scalar(module[cb['offset']:cb['offset']+cb['bytes']],fs,[dict(p,name='greaState')],'void',constructor=True)
            if proof['source']!='this.@'+state[0]['target']+' = @greaState;':raise ValueError('Iterator constructor has additional effects')
            return dict(typeIndex=ti,nativeType='GreaSourceType'+str(ti),constructorMethodIndex=cm['index'],state=state[0],capture=capture[0])
        return recognize(source,delegates[module_sha],resolver.usage,describe)
    for i in ids:
        m=md['methods'][i];owner=m['declaringType'];t=md['types'][owner];attempts=[];body=None;sh=None
        try:
            if m['genericContainerIndex']>=0:raise ValueError('Nongeneric source methods only')
            declaration=ordinal.get((owner,i-t['methodStart']))
            if declaration is None:raise ValueError('Source method declaration has no bound function slot: TypeDef '+str(owner)+' ordinal '+str(i-t['methodStart']))
            signature,slot=declaration
            if slot not in functions:raise ValueError('Source method function table slot unavailable: '+str(slot))
            body,module,sh=functions[slot]
            if not body:raise ValueError('Source body unavailable')
            source=module[body['offset']:body['offset']+body['bytes']];parts=split_arguments(signature.split('(',1)[1].split(')',1)[0]);parameters=[]
            if len(parts)!=m['parameterCount']:raise ValueError('Parameter count differs')
            for n,part in enumerate(parts):
                index=m['parameterStart']+n
                if index<0 or(index+1)*12>psize:raise ValueError('Parameter outside raw metadata')
                ti=struct.unpack_from('<i',raw,pstart+index*12+8)[0];ptype=part.split(' = ')[0].rsplit(' ',1)
                modifier=next((q for q in ('ref','out','in')if ptype[0].startswith(q+' ')),None)
                desc=decorate(descriptor(ti,owner,ptype[0][len(modifier)+1:]if modifier else ptype[0],by_ref=True),owner)
                if desc.get('byRef')!=modifier:raise ValueError('Source by-ref parameter modifier disagrees with raw metadata')
                if len(ptype)!=2:raise ValueError('Unsupported state parameter spelling')
                native_name=ptype[1]
                if re.fullmatch(r'<>1__state',native_name) and is_iterator_name(t['name']):native_name='greaState'
                if not re.fullmatch(r'@?[A-Za-z_]\w*',native_name):raise ValueError('Unsupported state parameter spelling')
                parameters.append(dict(desc,name=native_name,sourceParameterName=ptype[1]))
            return_spelling=re.sub(r'^(?:(?:public|private|internal|protected|static|virtual|override|sealed|new)\s+)+','',signature.split('(',1)[0].rsplit(' ',1)[0])
            ret=decorate(descriptor(m['returnTypeIndex'],owner,return_spelling),owner);result=ret['identity'];fields=layouts[owner]
            if i in bound:
                if sh!=bound[i]['moduleSha256']:raise ValueError('Virtual helper belongs to another source module')
                lifted=resource_transition(source,fields,parameters,result,bound[i])
            else:
                patterns=[('typed-state',lambda:scalar(source,fields,parameters,result,constructor=m['name']=='.ctor',static=bool(m['flags']&0x10),result_storage=ret['storage'])),
                          ('typed-state-ir',lambda:lower_state_ir(source,fields,parameters,ret,static=bool(m['flags']&0x10),calls=bound_calls(owner,sh),initializer=delegates.get(sh,{}).get('initializer'),resolve_usage=resolver.usage))]
                object_ir=lambda inner_extra=None,owner=owner,sh=sh,m=m,i=i,t=t,source=source,fields=fields,parameters=parameters,ret=ret:lower_state_ir(source,fields,parameters,ret,static=bool(m['flags']&0x10),calls=bound_calls(owner,sh,True),generic_calls=lambda key,usage,owner=owner,sh=sh:generic_call(owner,sh,key,usage),initializer=delegates.get(sh,{}).get('initializer'),resolve_usage=lambda address,owner=owner:source_usage(address,owner),object_abi=True,static_fields=static_type,class_initializers={k:v for (sha,k),v in class_initializers.items()if sha==sh},allocators={k:v for (sha,k),v in allocators.items()if sha==sh},allocation_facts=allocation_facts,owner_type=resolver.name(owner),call_signatures=module_types[sh],owner_index=owner,receiver_compatible=receiver_compatible,reference_assignable=reference_assignable,target_api=target_api,common_reference=lambda a,b,owner=owner:common_reference(a,b,owner),reference_layout=lambda ti,owner=owner:reference_layout(ti,owner),closed_reference_layout=lambda ti,args,owner=owner:closed_reference_layout(ti,args,owner),array_element=lambda name,owner=owner:element_for(name,owner),invoker=lambda key,sh=sh:invoker(sh,key),virtual_target=lambda info,ti,slot,owner=owner:virtual_target(owner,info,ti,slot),inlined_write=lambda ti,offset,op,align,owner=owner,i=i:inlined_write(owner,ti,offset,op,align,i),inlined_read=lambda ti,offset,op,align,generic=None,owner=owner,i=i:inlined_generic_read(owner,generic[0],generic[1],offset,op,align,i)if generic else inlined_read(owner,ti,offset,op,align,i),method_group=lambda mi,owner=owner:method_group(owner,mi),trivial_constructor=lambda ti,owner=owner:trivial_constructor(owner,ti),value_layout=lambda ti,owner=owner:value_layout(owner,ti),primitive_types=primitive_types,system_type_index=system_type_index,value_descriptor=lambda ti,owner=owner:value_descriptor(owner,ti),constructor_body=lambda ti,owner=owner:constructor_body(owner,ti),inlined_methods=lambda ti,first,owner=owner,i=i:inlined_methods(owner,ti,first,i),inline_bodies=lambda ti,owner=owner,i=i:inline_bodies(owner,ti,i),generic_static_type=lambda d,a,owner=owner:generic_static_type(owner,d,a),generic_constructor=lambda key,definition,cargs,owner=owner,sh=sh:generic_constructor(owner,sh,key,definition,cargs)if cargs else fresh_delegate(owner,sh,key,definition),runtime_check=lambda key,sh=sh:runtime_check(sh,key),rgctx_call=lambda usage,at,n,sig,owner=owner:rgctx_call(owner,usage,at,n,sig),constructor_kind=m['name']if m['name']in ('.ctor','.cctor')else None,base_constructor_of=base_type_of(owner)if m['name']=='.ctor' and not m['flags']&0x10 else None,field_initializers_allowed=m['name']=='.ctor' and not m['flags']&0x10 and sum(x['name']=='.ctor'and not x['flags']&0x10 for x in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']])==1,**(inner_extra or {}))
                patterns.append(('typed-object-ir',object_ir))
                if result=='void' and len(source)<=512 and not any(p.get('byRef')for p in parameters):patterns.append(('source-no-extra-effects',lambda:source_no_extra_effects(owner,m,body,sh,source)))
                if not m['flags']&0x10 and not parameters and ret['type']=='System.Collections.IEnumerator':patterns.append(('iterator-factory',lambda:iterator_factory(owner,m,sh,source)))
                if m['name']=='.ctor':patterns.insert(0,('source-base-constructor',lambda:base_constructor(owner,sh,source,fields)))
                if not m['flags']&0x10:patterns.append(('packed-struct-accessor',lambda:struct_accessor(source,fields,parameters,result)))
                if any(p.get('byRef')or p.get('scalarAbiField')for p in parameters)or ret.get('scalarAbiField'):patterns=[('typed-object-ir',object_ir)]
                lifted=None
                for pattern,recognizer in patterns:
                    try:lifted=recognizer();break
                    except (ValueError,IndexError)as error:
                        attempts.append(dict(pattern=pattern,reason=str(error)))
                        if pattern=='typed-object-ir':
                            # Every root-cause blocker (not only the first), for gap ranking.
                            try:found=object_ir(dict(diagnostic=True,function_signature=lambda fn,sh=sh:(modules[sh].get(fn)or{}).get('typeSignature')))
                            except (ValueError,IndexError,KeyError):found=None
                            if found and found.get('kind')=='diagnostic':
                                if not found['blockers']:
                                    # Diagnostic reaching definitions can resolve a type that the
                                    # first structured pass rejected before reaching its loop.
                                    # Re-run complete lowering; never promote a diagnostic body.
                                    try:lifted=object_ir(dict(force_definition_webs=True,definition_web_types=found.get('definitionWebTypes')));break
                                    except (ValueError,IndexError,KeyError)as recheck:attempts[-1]['completeRecheckFailure']=str(recheck)
                                seen=set();attempts[-1]['blockers']=[b for b in found['blockers']if not(b['reason']in seen or seen.add(b['reason']))][:32]
                                if 1<=len(attempts[-1]['blockers'])<=3 and not any(p.get('byRef')for p in parameters):
                                    # Few root causes: render the rest of the body with explicit throwing gaps.
                                    # Repeated occurrences keep separate gaps in the body, but
                                    # do not turn one diagnosed cause into several causes.
                                    try:partial_body=object_ir(dict(diagnostic=True,partial=True,function_signature=lambda fn,sh=sh:(modules[sh].get(fn)or{}).get('typeSignature')))
                                    except (ValueError,IndexError,KeyError):partial_body=None
                                    abi=wasm_type
                                    want=dict(params=([]if m['flags']&0x10 else[0x7f])+[abi(q)for q in parameters]+[0x7f],results=[]if ret['identity']=='void'else[abi(ret)])
                                    if ret.get('components'):want=dict(params=[0x7f]+want['params'],results=[])
                                    if partial_body and partial_body.get('kind')=='partial-object-ir' and body['typeSignature']==want:
                                        # Kept with the blocked method: a partial body is never a recovery.
                                        attempts[-1]['partialBody']=dict(source=partial_body['source'],gaps=partial_body['gaps'],requiredRuntimeSupport=partial_body['requiredRuntimeSupport'],dependenciesNotClaimedRestored=partial_body['dependenciesNotClaimedRestored'])
                if lifted is None:
                    if sh not in delegates or parameters or result!='owner':raise ValueError(attempts[0]['reason'])
                    matches=[]
                    for (module_sha,ci),db in delegate_variants.items():
                        if module_sha!=sh:continue
                        for registrations in (1,2):
                            try:shape=delegate_binding(source,fields,db,registrations=registrations)
                            except (ValueError,IndexError):continue
                            dtype=resolver.usage(shape['typeAddress']);ctor=md['methods'][ci]
                            if dtype['kind']!='type-info' or dtype['type'].get('typeDefinitionIndex')!=ctor['declaringType']:continue
                            dt=md['types'][ctor['declaringType']];invokes=[x for x in md['methods'][dt['methodStart']:dt['methodStart']+dt['methodCount']]if x['name']=='Invoke']
                            if len(invokes)!=1 or invokes[0]['parameterCount']:continue
                            sources=[shape['stateSource']];targets=[]
                            for entry in shape['bindings']:
                                if fields[entry['fieldOffset']].get('typeDefinitionIndex')!=ctor['declaringType']:raise ValueError('Delegate registration field type differs')
                                target=resolver.usage(entry['methodAddress'])
                                if target['kind']!='method-definition':raise ValueError('Closed nongeneric method definition required')
                                tm=md['methods'][target['metadataMethodIndex']]
                                if tm['declaringType']!=owner or tm['flags']&0x10 or tm['parameterCount']or tm['returnTypeIndex']!=invokes[0]['returnTypeIndex']:raise ValueError('Delegate target owner/signature differs')
                                target_name=tm['name']
                                if not re.fullmatch(r'[A-Za-z_]\w*',target_name):
                                    registration=registration_for(tm,owner)
                                    if registration['metadataMethodIndex']!=i or fields[entry['fieldOffset']]['target']!=registration['field']:raise ValueError('Generated registration identity differs')
                                    target_name='GreaSourceMethod'+str(tm['index'])
                                sources.append(entry['delegateTarget']+' = this.@'+target_name+';');targets.append(dict(type=dtype,method=target,runtimeBinding=db))
                            sources.append('return this;')
                            matches.append(dict(kind='fluent-delegate'if registrations==1 else'fluent-delegate-pair',source='\n'.join(sources),fields=shape['fields'],delegateBinding=targets[0],delegateBindings=targets,dependenciesNotClaimedRestored=[x['method']['metadataMethodIndex']for x in targets]))
                    if len(matches)!=1:raise ValueError('Unique complete delegate registration required')
                    lifted=matches[0]
            param_abi=wasm_type
            wanted=dict(params=([]if m['flags']&0x10 else[0x7f])+[param_abi(p)for p in parameters]+[0x7f],results=[]if result=='void'else[param_abi(ret)])
            if lifted['kind']=='struct-getter':wanted=dict(params=[0x7f]*3,results=[])
            if lifted['kind']=='typed-object-ir' and ret.get('components'):wanted=dict(params=[0x7f]+wanted['params'],results=[])
            if body['typeSignature']!=wanted:raise ValueError('State method WASM ABI differs')
            base=folded_base_constructor(owner,m,body,sh,parameters,lifted)
            if base:
                lifted.update(baseConstructor=base,constructorBody='')
                lifted['dependenciesNotClaimedRestored']=sorted(set(lifted.get('dependenciesNotClaimedRestored',[]))|{base['metadataMethodIndex']})
            if '<' in m['name']:
                try:
                    if m['parameterCount'] or m['flags']&0x10:raise ValueError('Generated callback must have original closed receiver and no arguments')
                    lifted['registrationBinding']=registration_for(m,owner)
                    lifted['native']=dict(owner=md['qualifiedNames'][owner],name='GreaSourceMethod'+str(i),isStatic=False)
                except ValueError as error:
                    # Body recognition and a callable native registration are
                    # separate gates. Preserve prior no-op/body evidence.
                    lifted['nativeBindingGap']=str(error)
            rows.append(dict(type=md['qualifiedNames'][owner],typeIndex=owner,metadataMethodIndex=i,token=m['token'],signature=signature,qualifiedSignature=signature.split('(',1)[0]+'('+', '.join((p.get('byRef','')+' 'if p.get('byRef')else'')+p['type']+' '+p['name']for p in parameters)+') { }',slot=slot,segmentSha256=sh,functionIndex=body['functionIndex'],sha256=body['sha256'],**lifted,parameterBindings=[dict(sourceName=p.get('sourceParameterName',p['name']),nativeName=p['name'])for p in parameters],fieldBindings=[fields[o]for o in lifted['fields']],fragment=f'fragments/{i}.cs.txt'))
        except (ValueError,KeyError,IndexError)as error:blocked.append(dict(metadataMethodIndex=i,type=md['qualifiedNames'][owner],reason=str(error),attempts=attempts,sourceBody=dict(sha256=body['sha256'],segmentSha256=sh,bytes=body['bytes'])if body else None))
    out=new_output(args.output,[manifest]);(out/'fragments').mkdir()
    if image.initialization_evidence is not None:write_json(out/'static-memory-initialization.json',dict(**image.initialization_evidence,zeroInitializedBytesRead=sorted(image.zero_reads)))
    for row in rows:(out/row['fragment']).write_text('// Exact source member body; preserve the original owner/API and bind declared fields.\n'+row['source']+'\n')
    integrations=spec.get('integrationSources',[]);integrated=[]
    if not isinstance(integrations,list)or len(integrations)>64:raise ValueError('Bounded owner integration sources required')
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
        text=integrate(text,md['qualifiedNames'][source['typeIndex']],[matched[i]for i in selected]);target=out/'integrated'/str(source['typeIndex'])/(path.name)
        if target.exists():raise ValueError('Duplicate owner integration target')
        target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text)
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
    for (gap_owner,gap_module,gap_key,gap_abi,gap_choice),tag in call_rejections.items():
        if gap_choice is not None:continue
        g=gaps[(gap_module,gap_key[0],gap_key[1],tag)];g['owners'].add(gap_owner)
    call_gaps=[dict(segmentSha256=k[0],kind=k[1],index=k[2],reason=k[3],owners=len(v['owners']))for k,v in sorted(gaps.items(),key=lambda x:(-len(x[1]['owners']),x[0]))]
    report=dict(schemaVersion=1,profile='instance-state-v1',source={k:spec[k]for k in ('metadata','dump','segments')},methods=rows,blockedMethods=blocked,fieldGaps=field_gaps,callBindingGaps=call_gaps,native='not_run',originalTypesEmitted=False,projectChanged=False,limitations=['Member bodies only; no substitute owner types, inheritance or incomplete class claimed. Native behavior and original owner integration remain required.', 'Source field offsets/types and method parameter/return identities checked. Generic reference copies require the same raw generic-class identity; argument layout is not expanded or inferred.', 'Resource lifecycle pattern uses caller-reviewed pinned virtual ABI and original virtual-slot metadata. Original exception/reentrancy/dispose-before-clear semantics retained.'])
    report['integratedCandidates']=integrated
    required=sorted({key for row in rows for key in row.get('requiredRuntimeSupport',[])})
    report['runtimeSupport']=[]
    for key in required:
        if key not in ('wasm-float32','grea-gap'):raise ValueError('Unknown state IR runtime support')
        source=helper.with_name('GreaWasmFloat32.cs'if key=='wasm-float32'else'GreaGap.cs');dest=out/'runtime-support'/source.name;dest.parent.mkdir(exist_ok=True);dest.write_bytes(source.read_bytes())
        report['runtimeSupport'].append(dict(builtin=key,path=str(dest.relative_to(out)),sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),requiredInConsumingAssembly=True))
    write_json(out/'method-fragments.json',report)
    return dict(status='partial'if blocked else'prepared',methods=len(rows),blockedMethods=len(blocked),sourceTypes=len(owners),integratedOwners=len(integrated),report=str(out/'method-fragments.json'),native='not_run',projectChanged=False,originalTypesEmitted=False)
