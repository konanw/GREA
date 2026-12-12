"""Recover an open constructor only when every source specialization has the same managed effects."""

import re
import struct

from .generic_declarations import type_parameters
from .owner_declarations import method_rows
from .wasm_generic_facts import arguments_key, closed, type_key
from .wasm_metadata_guards import rewrite
from .wasm_record_structures import instructions, tree
from .wasm_shared_events import effective_entries
from .wasm_state_ir import csharp_type


ABI = dict(params=[127,127], results=[])
SCALAR_WIDTHS = {2:1,3:2,4:1,5:1,6:2,7:2,8:4,9:4,10:8,11:8,12:4,13:8,24:4,25:4}


def base_tail(nodes, types, receiver=0):
    """Match the receiver and two reads of the same MethodInfo.klass.rgctx method entry."""
    if len(nodes) < 11 or nodes[-1][0] != 0x11 or nodes[-1][2]!=0 or types.get(nodes[-1][1])!=ABI:
        return None
    end = len(nodes)-1
    if nodes[end-1][0]==0x23:
        if nodes[end-2]!=(0x24,nodes[end-1][1]):
            return None
        end -= 2
    if end < 10:
        return None
    tail = nodes[end-10:end]
    entry = tail[1:5]
    if (tail[0] != (0x20,receiver) or entry[:3] != [(0x20,1),(0x28,2,16),(0x28,2,96)]
            or entry[3][:2] != (0x28,2) or entry[3][2] % 4 or entry[3][2] >= 4096
            or tail[5:9] != entry or tail[9] != (0x28,2,4)):
        return None
    return nodes[:end-10], entry[3][2]//4


def bound_specializations(specs, implementations, method_spec, sharing, variants, *, method_arguments=False):
    owner = 'generic method' if method_arguments else 'class constructor'
    subject = 'Generic method' if method_arguments else 'Constructor'
    if not specs or len(specs) > 4096 or not implementations <= set(specs):
        raise ValueError(f'Missing or excessive {owner} specializations')
    position = 2 if method_arguments else 1
    registered = {i:method_spec(i)[position] for i in sorted(implementations)}
    if any(not args or not all(map(closed,args)) for args in registered.values()):
        raise ValueError(f'Open implementation of specialized {owner}')
    rows = []
    for spec in specs:
        _, class_args, method_args = method_spec(spec)
        if method_arguments and class_args:
            raise ValueError('Generic method also needs declaring class arguments')
        if not method_arguments and method_args:
            raise ValueError('Class constructor has method arguments')
        original = method_args if method_arguments else class_args
        targets = set()
        for args in variants(original):
            exact = [i for i,entry in registered.items() if arguments_key(entry)==arguments_key(args)]
            matches = [spec] if spec in registered else exact or [
                i for i,entry in registered.items() if sharing(entry,args) is not None]
            if len(matches) != 1 or sharing(registered[matches[0]],args) is None:
                raise ValueError(f'{subject} specialization has no unique compatible implementation')
            targets.add(matches[0])
        if not targets:
            raise ValueError(f'{subject} specialization has no closed binding')
        rows.append(dict(methodSpecIndex=spec,implementationMethodSpecs=sorted(targets)))
    return rows


def declared_offsets(block):
    """Field name -> hexadecimal offset as the declaration dump prints it for one type.

    A compiler-generated backing field is declared as `<Name>k__BackingField`."""
    return dict(re.findall(r'^\s*(?:public|private|internal|protected) (?:[^;\n]+ )((?:<\w+>)?\w+); // 0x([\da-fA-F]+)$',
                           block, re.M))


def registered_record_layout(resolver, td):
    """Derive inline size and alignment from all fields of a registered primitive record."""
    index = td.get('typeDefinitionIndex')
    if td.get('typeKind') != 17 or td.get('byRef') or td.get('pinned') or index is None:
        return None
    image, md, registration = resolver.image, resolver.metadata, resolver.registration
    if not 0 <= index < len(md['types']):
        return None
    record = md['types'][index]
    if (record['genericContainerIndex'] >= 0 or record['flags'] & 0x18 != 8
            or not 0 < record['fieldCount'] <= 128 or record['parentTypeIndex'] < 0
            or resolver.registered_type(record['parentTypeIndex']).get('name') != 'System.ValueType'):
        return None
    definitions, = struct.unpack_from('<I', resolver.raw_metadata, 8+19*8)
    bits, = struct.unpack_from('<I', resolver.raw_metadata, definitions+88*index+80)
    if bits & 0x3ffc3 != 0xc01:  # Value type, default packing/size, no enum or byref-like layout.
        return None
    type_count, types = image.words(registration+24, 2)
    offset_count, offsets = image.words(registration+40, 2)
    size_count, sizes = image.words(registration+48, 2)
    if offset_count != len(md['types']) or size_count != offset_count or not all((types, offsets, sizes)):
        return None
    field_offsets = image.word(offsets+4*index)
    instance_size = image.word(sizes+4*index)
    if not field_offsets or not instance_size:
        return None
    end, alignment = 0, 0
    for n in range(record['fieldCount']):
        type_index = md['fields'][record['fieldStart']+n]['typeIndex']
        if not 0 <= type_index < type_count:
            return None
        if image.word(image.word(types+4*type_index)+4) & 0x10:
            continue
        part = resolver.registered_type(type_index)
        width = SCALAR_WIDTHS.get(part['typeKind'])
        if width is None or part.get('byRef') or part.get('pinned'):
            return None
        offset = (end+width-1)//width*width
        if image.word(field_offsets+4*n) != 8+offset:
            return None
        end, alignment = offset+width, max(width, alignment)
    if alignment:
        size = (end+alignment-1)//alignment*alignment
        if image.word(instance_size) == 8+size:
            return size, alignment
    return None


def template_layout(resolver, blocks, owner, *, specialize=None, scalar_width=None):
    """Inflate natural wasm32 class templates above their registered base instance."""
    image, md, reg = resolver.image, resolver.metadata, resolver.registration
    count, offsets = image.words(reg+40,2)
    size_count, sizes = image.words(reg+48,2)
    if count != len(md['types']) or size_count != count or not sizes or not offsets:
        raise ValueError('Missing template instance layout registration')
    definitions, = struct.unpack_from('<I',resolver.raw_metadata,8+19*8)
    type_table = image.word(reg+28)
    chain = []
    current = owner
    cursor = 8
    while True:
        i = current['index']
        if i in chain or len(chain)>=16 or i not in blocks:
            raise ValueError('Unknown base layout for generic reference class')
        bits, = struct.unpack_from('<I',resolver.raw_metadata,definitions+88*i+80)
        size = image.word(sizes+4*i)
        if (not size or image.word(size)!=0 or current['genericContainerIndex'] < 0 or current['flags'] & 0x30
                or bits & 0xc00 != 0xc00 or bits & (0xf << 6 | 0xf << 12 | 1 << 17)):
            raise ValueError('Generic reference class requires natural uninflated layout')
        chain.append(i)
        parent = resolver.registered_type(current['parentTypeIndex'])
        if parent['typeKind'] == 28:
            break
        if specialize and parent['typeKind']==18 and parent.get('typeDefinitionIndex') is not None:
            base=md['types'][parent['typeDefinitionIndex']]
            size=image.word(sizes+4*base['index'])
            if base['genericContainerIndex']>=0 or not size or not 8<=image.word(size)<=1024*1024:
                raise ValueError('Unknown registered base instance size')
            cursor=image.word(size)
            break
        base = parent.get('definition',{})
        if base.get('typeKind')!=18:
            raise ValueError('Unknown inherited generic layout')
        current = md['types'][base['typeDefinitionIndex']]
    layout = []
    alignment = 4
    for i in reversed(chain):
        t = md['types'][i]
        parent_end = (cursor+alignment-1)//alignment*alignment
        declared = declared_offsets(blocks[i])
        pointer = image.word(offsets+4*i)
        if t['fieldCount'] > 128 or t['fieldCount'] and not pointer:
            raise ValueError('Unknown generic field table')
        for n in range(t['fieldCount']):
            field = md['fields'][t['fieldStart']+n]
            attrs = image.word(image.word(type_table+4*field['typeIndex'])+4)&0xffff
            if attrs & 0x10:
                continue
            td = resolver.registered_type(field['typeIndex'])
            if specialize:
                td = specialize(i,td)
            size = SCALAR_WIDTHS.get(td['typeKind'])
            if td['typeKind'] in (14,18,28,29) or td.get('definition',{}).get('typeKind')==18:
                size = 4
            elif size is None and scalar_width:
                size = scalar_width(td)
                if size not in (1,2,4,8):
                    size = None
            boundary = size
            record = None
            if size is None and specialize:
                record = registered_record_layout(resolver, td)
                if record:
                    size, boundary = record
            if (not size or td.get('byRef') or td.get('pinned') or image.word(pointer+4*n)
                    or int(declared.get(field['name'],'-1'),16)!=0):
                raise ValueError('Generic constructor field size or template offset is unproved')
            cursor = (cursor+boundary-1)//boundary*boundary
            if specialize and cursor < parent_end:
                raise ValueError('Generic field could overlap unproved base tail padding')
            row = dict(typeIndex=i,fieldIndex=field['index'],offset=cursor,width=size)
            if record:
                row['recordAlignment'] = boundary
            layout.append(row)
            alignment = max(alignment,boundary)
            cursor += size
    return layout


def type_field(resolver, blocks, owner, at, field_type):
    layout=template_layout(resolver,blocks,owner)
    found=None
    for row in layout:
        if row['offset']==at and row['typeIndex']==owner['index']:
            field=resolver.metadata['fields'][row['fieldIndex']]
            if type_key(resolver.registered_type(field['typeIndex']))==type_key(field_type):
                found=field
    if not found or not re.fullmatch(r'[A-Za-z_]\w*',found['name']):
        raise ValueError('Generic substitution does not identify an owned field at the source store')
    return found, layout


def allocation_stores(raw, types):
    """Read whole allocate/construct/store sequences before attributing any managed effects."""
    if len(raw) > 2048:
        return None
    try:
        code, locals_ = instructions(raw, state_constants=True, typed_locals=True, object_abi=True)
    except ValueError:
        return None
    if not locals_ or len(locals_) > 8 or any(t != 127 for t in locals_) or code[-1:] != [(0x0b,)]:
        return None
    nodes = code[:-1]
    if nodes[-1:] == [(0x0f,)]:
        nodes = nodes[:-1]
    groups = []
    start = 0
    for end, row in enumerate(nodes):
        if row[:2] != (0x36,2):
            continue
        part = nodes[start:end+1]
        if (len(part) < 21 or part[:3] != [(0x20,1),(0x28,2,16),(0x28,2,96)]
                or part[3][0] != 0x41 or not 0 <= part[3][1] < 1024
                or part[4][0] != 0x10 or part[5][0] != 0x10 or part[6][0] != 0x21):
            return None
        temp = part[6][1]
        dispatch = base_tail(part[7:-3], types, temp)
        if (not 2 <= temp < 2+len(locals_) or part[-3:-1] != [(0x20,0),(0x20,temp)]
                or not dispatch or dispatch[0]):
            return None
        groups.append((part[3][1], part[4][1], part[5][1], dispatch[1], row[2]))
        start = end+1
    return groups if start == len(nodes) and 0 < len(groups) <= 32 else None


def allocated_members(groups, owner, resolver, blocks, context, method_spec, lookup, allocators, accessible, segment):
    md = resolver.metadata
    parameters = type_parameters(resolver.raw_metadata,owner)
    statements, operations = [], []
    for class_slot, lookup_fn, allocator_fn, method_slot, offset in groups:
        allocated, class_entry = context(owner['index'],class_slot,'class')
        constructor_spec, method_entry = context(owner['index'],method_slot,'method')
        index, args, method_args = method_spec(constructor_spec)
        method = md['methods'][index]
        declaring = method['declaringType']
        field, layout = type_field(resolver,blocks,owner,offset,allocated)
        definition = allocated.get('definition',{})
        actual = allocated.get('arguments',[])
        if (allocated.get('typeKind') != 21 or allocated.get('byRef') or allocated.get('pinned')
                or definition.get('typeKind') != 18 or definition.get('typeDefinitionIndex') != declaring
                or md['types'][declaring]['flags'] & 0xa0 or not actual
                or arguments_key(actual) != arguments_key(args) or method_args
                or method['name'] != '.ctor' or method['parameterCount'] or method['genericContainerIndex'] >= 0
                or method['flags'] & 0x2450 or not accessible(method['flags'] & 7,declaring,owner['index'])
                or method['flags'] & 7 not in (1,3,6)):
            raise ValueError('Generic field allocation and accessible constructor contexts must describe the same class')
        for arg in actual:
            if closed(arg):
                continue
            n = arg.get('number')
            if (arg.get('typeKind') != 19 or arg.get('byRef') or arg.get('pinned')
                    or arg.get('genericContainerIndex') != owner['genericContainerIndex']
                    or type(n) is not int or not 0 <= n < len(parameters) or arg['name'] != parameters[n]['name']):
                raise ValueError('Generic allocation argument is not a declared class parameter')
        allocator = allocators.get((segment,('direct',allocator_fn,0)))
        spelling = csharp_type(allocated['name'])
        if not spelling or not allocator or allocator.get('kind','object') != 'object':
            raise ValueError('Source class allocation lacks a proved object allocator or managed type')
        lookup_proof = lookup(segment,lookup_fn)
        statements.append('this.@'+field['name']+' = new global::'+spelling+'();')
        operations.append(dict(kind='generic-field-construction',fieldIndex=field['index'],offset=offset,
                               layout=layout,allocatedType=spelling,metadataMethodIndex=index,methodSpecIndex=constructor_spec,
                               classContext=class_entry,constructorContext=method_entry,classLookup=lookup_proof,
                               allocation=allocator['sourceHelper']))
    source = '\n'.join(statements)
    return dict(kind='shared-field-constructor',source=source,constructorBody=source,
                fields=sorted({op['offset'] for op in operations}),
                dependenciesNotClaimedRestored=sorted({op['metadataMethodIndex'] for op in operations})), operations


def recover(m,t,*,resolver,blocks,entries,slots,functions,modules,data,types,imports,bindings,
            specifications,method_spec,sharing,variants,context,initializer,class_initializers,source_call,
            accessible,assembly,lookup=None,allocators=None):
    if (m['name']!='.ctor' or m['parameterCount'] or m['genericContainerIndex']>=0 or m['flags']&0x2450
            or t['declaringIl2CppTypeIndex']>=0 or t['genericContainerIndex']<0 or not entries):
        return None
    md = resolver.metadata
    parent = resolver.registered_type(t['parentTypeIndex'])
    object_base = parent.get('typeKind') == 28
    if (not object_base and parent.get('definition',{}).get('typeKind')!=18) or t['flags'] & 0x20:
        return None
    groups = {}
    if object_base:
        if not lookup or not allocators:
            return None
        # Other root class constructors still go through the ordinary instance lowerer.
        for spec,_,_,_ in entries:
            cb,raw,sh = functions.get(slots.get(spec),(None,None,None))
            if not cb or cb['typeSignature'] != ABI or cb['bytes'] > 2048:
                return None
            key = sh,cb['functionIndex']
            if key not in groups:
                groups[key] = allocation_stores(raw[cb['offset']:cb['offset']+cb['bytes']],types[sh])
            if not groups[key]:
                return None
    else:
        parent_index = parent['definition']['typeDefinitionIndex']
    effective = effective_entries(entries,slots,functions,modules,data,types,imports,bindings,abi=ABI)
    lifted, proofs = None, []
    for (spec,slot,sh,fn),shadowed in sorted(effective.items()):
        cb = modules[sh][fn]
        if object_base:
            body, operations = allocated_members(groups[sh,fn],t,resolver,blocks,context,method_spec,lookup,
                                                  allocators,accessible,sh)
            if lifted is not None and body != lifted:
                raise ValueError('Registered field constructors differ in managed effects')
            lifted = body
            proofs.append(dict(methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                               operations=operations,metadataInitializers=[],shadowedForwarders=shadowed))
            continue
        if cb['bytes'] > 1024:
            return None
        raw = data[sh][cb['offset']:cb['offset']+cb['bytes']]
        code, locals_ = instructions(raw,state_constants=True,typed_locals=True,object_abi=True)
        initialized = []
        nodes = rewrite(tree(code),initializer(sh),resolver.usage,initialized)
        if nodes[-1:] == [(0x0f,)]:
            nodes = nodes[:-1]
        shape = base_tail(nodes,types[sh])
        if not shape:
            return None
        prefix, rgctx = shape
        base_spec, origin = context(t['index'],rgctx,'method')
        base_index, class_args, method_args = method_spec(base_spec)
        method = md['methods'][base_index]
        if (method['declaringType']!=parent_index or method['name']!='.ctor' or method['parameterCount']
                or method['flags']&0x2450 or method_args or arguments_key(class_args)!=arguments_key(parent['arguments'])
                or not accessible(method['flags']&7,parent_index,t['index'])):
            raise ValueError('Generic context call is not the declared direct base constructor')
        source = ''
        fields = []
        field_initializers = []
        deps = [base_index]
        operations = []
        if prefix:
            if (locals_ != (127,) or len(prefix)!=11 or prefix[0][0]!=0x41 or prefix[1:3]!=[(0x28,2,0),(0x21,2)]
                    or prefix[3][0]!=0x41 or prefix[4]!=(0x28,2,0) or prefix[5][0]!=0x10
                    or prefix[6:9]!=[(0x20,0),(0x20,2),(0x41,0)] or prefix[9][0]!=0x10 or prefix[10][:2]!=(0x36,2)):
                return None
            usage = {row['address']:row['usage'] for row in initialized}
            handle, guard = usage.get(prefix[0][1],{}), usage.get(prefix[3][1],{})
            system = guard.get('type',{}).get('typeDefinitionIndex')
            helper = class_initializers.get((sh,('direct',prefix[5][1],0)))
            call = source_call(t['index'],sh,('direct',prefix[9][1],0),True)
            if (handle.get('kind')!='il2cpp-type' or guard.get('kind')!='type-info' or not helper
                    or system not in helper['allowedTypes'] or assembly(system) not in ('mscorlib.dll','System.Private.CoreLib.dll')
                    or not call or not call.get('typeofCall') or not call['static'] or call['result'].get('typeDefinitionIndex')!=system
                    or md['methods'][call['metadataMethodIndex']]['declaringType']!=system):
                raise ValueError('Generic constructor type handle conversion or class guard is unproved')
            td = handle['type']
            name = csharp_type(td['name'])
            constructors = [cm for cm in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']] if cm['name']=='.ctor']
            if not closed(td) or not name or len(constructors)!=1:
                raise ValueError('Pre-base type initializer requires one constructor and a closed type')
            at = prefix[10][2]
            field, layout = type_field(resolver,blocks,t,at,guard['type'])
            expr = 'typeof('+name+')'
            guard_type = resolver.name(system)
            source = ('global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof(global::'
                      +guard_type+').TypeHandle);\nthis.@'+field['name']+' = '+expr+';')
            fields = [at]
            deps.append(call['metadataMethodIndex'])
            operations = [dict(kind='class-initialization',typeIndex=system,explicitRuntimeHelper=True,source=helper['sourceHelper']),
                          dict(kind='call',metadataMethodIndex=call['metadataMethodIndex'],source=call['evidence']),
                          dict(kind='field-write',fieldIndex=field['index'],offset=at,sourceType=handle,layout=layout)]
            field_initializers = [dict(name=field['name'],expression=expr,typeInitialization=guard_type,
                                       resultType=guard_type,metadataFieldIndex=field['index'])]
        elif locals_ or initialized:
            return None
        operations.append(dict(kind='implicit-base-constructor',metadataMethodIndex=base_index,source=origin))
        body = dict(kind='shared-base-constructor',source=source,fields=fields,constructorBody='',implicitBaseCall=True,
                    baseConstructor=dict(metadataMethodIndex=base_index,owner=parent['name'],initializer=' : base()'),
                    dependenciesNotClaimedRestored=sorted(deps),fieldInitializers=field_initializers)
        if lifted is not None and body!=lifted:
            raise ValueError('Registered constructors differ in managed effects')
        lifted = body
        proofs.append(dict(methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                           baseContext=origin,operations=operations,metadataInitializers=initialized,shadowedForwarders=shadowed))
    specs = bound_specializations([n for n,_ in specifications],{k[0] for k in effective},method_spec,sharing,variants)
    first = proofs[0]
    signature = method_rows(md,t,blocks[t['index']])[m['index']-t['methodStart']]['signature']
    return dict(lifted,type=md['qualifiedNames'][t['index']],typeIndex=t['index'],metadataMethodIndex=m['index'],
                token=m['token'],signature=signature,qualifiedSignature=signature,
                **{k:first[k] for k in ('slot','segmentSha256','functionIndex','sha256')},stateIR=dict(
                    schemaVersion=1,operations=first['operations'],metadataInitializers=first['metadataInitializers']),
                sharedImplementations=proofs,sharedSpecifications=specs,fieldBindings=[],parameterBindings=[],
                fragment=f"fragments/{m['index']}.cs.txt")
