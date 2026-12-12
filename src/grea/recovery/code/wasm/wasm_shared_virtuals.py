"""Resolve reference-shared virtual defaults through the original v29 vtable and function table."""
import struct

from .generic_declarations import type_parameters
from .owner_declarations import method_rows
from .wasm_generic_facts import reference_representation
from .wasm_shared_events import effective_entries, specialization_bindings
from .wasm_state_methods import scalar


def vtable_reader(raw, types):
    start, size = struct.unpack_from('<II', raw, 8+17*8)
    definitions, length = struct.unpack_from('<II', raw, 8+19*8)
    if size % 4 or start+size > len(raw) or length != 88*len(types) or definitions+length > len(raw):
        raise ValueError('Invalid virtual method tables')
    def entry(index, slot):
        if not 0 <= index < len(types) or not 0 <= slot < 65535:
            raise ValueError('Invalid vtable receiver or slot')
        at = definitions+index*88
        first, = struct.unpack_from('<i', raw, at+56)
        count, = struct.unpack_from('<H', raw, at+74)
        if slot >= count:
            return None
        if first < 0 or first+count > size//4:
            raise ValueError('Virtual slot outside original metadata')
        encoded, = struct.unpack_from('<I', raw, start+4*(first+slot))
        return (encoded>>29, (encoded&0x1ffffffe)>>1) if encoded&1 else None

    return entry


def interface_slot(raw, receiver, interface, slot, describe):
    """Find a nongeneric interface declaration's slot on the original receiver."""
    table, size = struct.unpack_from('<II', raw, 8+18*8)
    types, length = struct.unpack_from('<II', raw, 8+19*8)
    if (not 0 <= slot < 65535 or not 0 <= receiver < length//88 or length % 88
            or size % 8 or table+size > len(raw) or types+length > len(raw)):
        raise ValueError('Invalid interface offset table')
    row = types + 88*receiver
    first, = struct.unpack_from('<i', raw, row+60)
    count, = struct.unpack_from('<H', raw, row+78)
    if not 0 <= first <= first+count <= size//8:
        raise ValueError('Interface offsets outside source registration')
    matches = []
    for index in range(first,first+count):
        registered, base = struct.unpack_from('<ii', raw, table+8*index)
        td = describe(registered)
        if td.get('typeDefinitionIndex') == interface and td.get('typeKind') == 18:
            matches.append(base)
    if len(matches)!=1 or not 0 <= matches[0] <= matches[0]+slot < 65535:
        raise ValueError('Interface dispatch has no unique original slot')
    return matches[0]+slot


def dispatch_slots(raw, types, method, specs, *, registered_owner=False):
    entry = vtable_reader(raw, types)
    slot = method['slot']
    if entry(method['declaringType'], slot) != (3, method['index']):
        raise ValueError('Generic virtual declaration differs from original vtable slot')
    uses = []
    for row in types:
        target = entry(row['index'], slot)
        if target and target[0] == 6 and target[1] in specs:
            uses.append(dict(typeIndex=row['index'], methodSpecIndex=target[1], virtualSlot=slot))
    if not uses and registered_owner and specs:
        uses.append(dict(typeIndex=method['declaringType'], metadataMethodIndex=method['index'], virtualSlot=slot))
    if not uses:
        raise ValueError('No closed virtual dispatch to this generic declaration')
    return uses


def recover(method, owner, *, raw, md, resolver, block, registrations, slots, specifications, method_spec,
            reference, sharing, functions, modules, data, types, imports, bindings, variants=None):
    index = method['index']
    if not registrations or method['flags'] & 0x2410 or owner['flags'] & 0x20 or method['slot'] == 0xffff:
        raise ValueError('Missing concrete generic virtual implementation')
    # An array or constructed reference class occupies one wasm32 word for every instantiation.
    abi_types = {2:127,3:127,4:127,5:127,6:127,7:127,8:127,9:127,10:126,11:126,12:125,13:124}
    start, size = struct.unpack_from('<II',raw,8+10*8)
    count, first = method['parameterCount'], method['parameterStart']
    if count and (size%12 or first < 0 or first+count > size//12 or start+size > len(raw)):
        raise ValueError('Invalid virtual method parameters')
    def primitive(desc):
        if desc.get('byRef') or desc.get('pinned'):
            raise ValueError('Unsupported shared virtual parameter ABI')
        if desc['typeKind'] in abi_types:
            return abi_types[desc['typeKind']]
        if reference_representation(desc,reference):
            return 127
        raise ValueError('Unsupported shared virtual parameter ABI')
    params = [primitive(resolver.registered_type(struct.unpack_from('<i',raw,start+(first+n)*12+8)[0])) for n in range(count)]
    ret = resolver.registered_type(method['returnTypeIndex'])
    abi = dict(params=[127,*params,127],results=[] if ret['typeKind']==1 else [primitive(ret)])
    entries = effective_entries(registrations, slots, functions, modules, data, types, imports, bindings, abi=abi)
    registered = {n for n,_,_,_ in entries}
    numbers = [n for n,_ in specifications]
    try:
        specs = specialization_bindings(numbers, registered, len(type_parameters(raw,owner)), method_spec, reference, sharing)
    except ValueError:
        if variants is None:
            raise
        from .wasm_shared_constructors import bound_specializations
        specs = bound_specializations(numbers, registered, method_spec, sharing, variants)
    uses = dispatch_slots(raw, md['types'], method, {s['methodSpecIndex'] for s in specs},
                          registered_owner=bool(variants))
    signature = method_rows(md,owner,block)[index-owner['methodStart']]['signature']
    implementations = []
    lifted = None
    for (n,slot,sha,fn),shadowed in sorted(entries.items()):
        cb = modules[sha][fn]
        code = data[sha][cb['offset']:cb['offset']+cb['bytes']]
        body = scalar(code, {}, [], ret['name'], result_storage='reference' if reference_representation(ret,reference) else None)
        if body['kind'] not in ('source-noop','source-constant') or lifted and body != lifted:
            raise ValueError('Shared virtual specializations differ or have additional effects')
        lifted = body
        implementations.append(dict(methodSpecIndex=n,slot=slot,segmentSha256=sha,functionIndex=fn,
                                    sha256=cb['sha256'],shadowedForwarders=shadowed))
    first = implementations[0]
    return dict(lifted,type=md['qualifiedNames'][owner['index']], typeIndex=owner['index'], metadataMethodIndex=index,
                token=method['token'],signature=signature,qualifiedSignature=signature,
                **{k:first[k] for k in ('slot','segmentSha256','functionIndex','sha256')},
                sharedImplementations=implementations,sharedSpecifications=specs,virtualDispatch=uses,
                parameterBindings=[],fieldBindings=[],fragment=f'fragments/{index}.cs.txt')
