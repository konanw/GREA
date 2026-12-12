"""Compare an inlined base initializer with the registered closed constructor."""

import struct

from .wasm_generic_facts import exact_closed_parent, type_key
from .wasm_metadata_guards import rewrite
from .wasm_record_structures import instructions, tree
from .wasm_state_constructors import _constant_fields


def bound_stores(body, parameter_count):
    """The entire callee can be copied without changing locals, stack or control flow."""
    code, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    if code[-2:] == [(0x0f,), (0x0b,)]:
        code.pop(-2)
    stores = code[:-1]
    if locals_ or not stores or len(stores) % 3:
        raise ValueError('Original generic base is not a sequence of parameter stores')
    offsets = set()
    for receiver, value, store in zip(stores[::3], stores[1::3], stores[2::3]):
        if (receiver != (0x20, 0) or value[0] != 0x20 or not 1 <= value[1] <= parameter_count
                or store[:2] != (0x36, 2) or store[2] < 8 or store[2] % 4 or store[2] in offsets):
            raise ValueError('Original generic base uses an unproved receiver, parameter or store')
        offsets.add(store[2])
    return stores


def discard_inlined_base(source, *, initializer, usage, alias, bind, owned_fields, allow_initializers):
    """Identify one initialized MethodSpec and replace its exact stores with a base initializer."""
    spans = []
    code, _ = instructions(source, state_constants=True, typed_locals=True, object_abi=True, spans=spans)
    initialized = []
    original_nodes = tree(code)
    nodes = rewrite(original_nodes, initializer, usage, initialized, alias)
    if not nodes or nodes[0][0] in (0x02, 0x03, 0x04):
        raise ValueError('Inlined generic base has no straight-line entry')
    entry_index = next(i for i, row in enumerate(original_nodes) if row is nodes[0])
    methods = {entry['address']: entry['usage'] for entry in initialized
               if entry['usage']['kind'] == 'generic-method' and len(entry['guard']['path']) == 1
               and entry['guard']['path'][0] < entry_index}
    positions = {id(row): index for index, row in enumerate(code)}
    matches = []
    for index, row in enumerate(nodes[:-2]):
        if row[0] != 0x41 or row[1] not in methods or nodes[index+1:index+3] != [(0x28, 2, 0), (0x1a,)]:
            continue
        proof = bind(methods[row[1]])
        if proof is None:
            continue
        binding, stores = proof
        end = index+3+len(stores)
        if nodes[index+3:end] != stores:
            continue
        # The guard prefix may precede the owned field initializers. Everything
        # between the first remaining instruction and the last store is contiguous.
        first = positions[id(nodes[0])]
        last = positions[id(nodes[end-1])]
        if code[first:last+1] != nodes[:end]:
            continue
        matches.append((first,last,index,binding))
    if len(matches) != 1:
        raise ValueError('Inlined generic base lacks a unique exact constructor body')
    first,last,index,binding = matches[0]
    prefix = nodes[:index]
    if prefix and not allow_initializers:
        raise ValueError('Generic base constructor has preceding effects')
    field_initializers = _constant_fields(prefix, (), owned_fields, binding) if prefix else {}
    tail = code[last+1:]
    reduced = None if tail in ([(0x0b,)], [(0x0f,), (0x0b,)]) else source[:spans[first][0]] + source[spans[last][1]:]
    return reduced, binding, field_initializers


def lift(context, method, segment, source, fields, parameters, result):
    owner = method['declaringType']
    declaration = context.md['types'][owner]
    if (method['flags'] & 0x10 or not parameters or len(source) > 2048
            or declaration['genericContainerIndex'] >= 0 or declaration['parentTypeIndex'] < 0):
        raise ValueError('Inlined generic base needs a bounded closed constructor')
    parent = context.resolver.registered_type(declaration['parentTypeIndex'])
    definition = parent.get('definition', {}).get('typeDefinitionIndex')
    if definition is None or not exact_closed_parent(parent, definition, parent['arguments']):
        raise ValueError('Inlined generic base needs an exact constructed parent')
    if any(p['storage'] not in ('reference', 'int', 'uint') or p.get('byRef') for p in parameters):
        raise ValueError('Inlined generic base requires reference or 32-bit integer parameters')

    def param_types(member):
        return [context.resolver.registered_type(struct.unpack_from(
            '<i', context.raw, context.pstart+12*(member['parameterStart']+i)+8)[0])
                for i in range(member['parameterCount'])]

    actual = [type_key(td) for td in param_types(method)]
    abi = dict(params=[0x7f]*(len(parameters)+2), results=[])

    def bind(usage):
        index = usage['metadataMethodIndex']
        base = context.md['methods'][index]
        arguments = usage['classArguments']
        if (base['declaringType'] != definition or base['name'] != '.ctor' or base['flags'] & 0x2450
                or base['genericContainerIndex'] >= 0 or usage['methodArguments']
                or not exact_closed_parent(parent, definition, arguments)
                or not context.method_accessible(base['flags'] & 7, definition, owner)
                or base['parameterCount'] != len(parameters)):
            return None
        if actual != [type_key(context.substitute(td, (arguments, []))) for td in param_types(base)]:
            return None
        effective = context.active_context_implementation(usage, abi)
        if not effective:
            return None
        spec,slot,sh,fn = next(iter(effective))
        body = context.modules[sh][fn]
        start = body['offset']
        stores = bound_stores(context.module_bytes[sh][start:start+body['bytes']],len(parameters))
        argument_text = ', '.join('('+p['type']+')(@'+p['name'].lstrip('@')+')' for p in parameters)
        return dict(metadataMethodIndex=index, owner=parent['name'], proof='inlined-closed-base-parameter-stores',
                    source=dict(slot=slot, segmentSha256=sh, functionIndex=fn, sha256=body['sha256']),
                    methodSpecIndex=usage['methodSpecIndex'], implementationMethodSpecIndex=spec,
                    initializer=' : base('+argument_text+')', stores=stores), stores

    owned = {offset:field for offset,field in fields.items()
             if field.get('declaringTypeIndex') == owner and not field.get('sourceExplicitLayout')}
    allow_initializers = sum(
        row['name'] == '.ctor' and not row['flags'] & 0x10
        for row in context.md['methods'][declaration['methodStart']:declaration['methodStart']+declaration['methodCount']]
    ) == 1
    reduced, binding, initializers = discard_inlined_base(
        source, initializer=context.delegates.get(segment, {}).get('initializer'), usage=context.resolver.usage,
        alias=lambda key: context.initializer_alias(segment, key), bind=bind, owned_fields=owned,
        allow_initializers=allow_initializers)
    if initializers.get('fields') and any(at in initializers['fields'] for _,_,at in binding['stores'][2::3]):
        raise ValueError('Owned initializer overlaps a base constructor store')
    suffix = (context.object_body(method, segment, reduced, fields, parameters, result) if reduced is not None
              else dict(kind='source-base-constructor',source='',fields=[],dependenciesNotClaimedRestored=[]))
    suffix['constructorBody'] = suffix['source']
    suffix['source'] = '\n'.join(filter(None, [initializers.get('source'), suffix['source']]))
    suffix['fields'] = sorted(set(suffix['fields']) | set(initializers.get('fields', ())))
    suffix['fieldInitializers'] = initializers.get('fieldInitializers', [])
    suffix['baseConstructor'] = binding
    suffix['implicitBaseCall'] = True
    suffix['dependenciesNotClaimedRestored'] = sorted(set(suffix['dependenciesNotClaimedRestored']) |
                                                    {binding['metadataMethodIndex']})
    return suffix
