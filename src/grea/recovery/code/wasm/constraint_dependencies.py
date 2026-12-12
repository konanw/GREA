"""Retain closed new() arguments and the concrete implementations of consumed interface slots."""
from functools import lru_cache

from .generic_declarations import method_parameters, type_parameters


def closed_operands(fragment):
    state = fragment.get('stateIR', {})
    initialized = {(u['metadataMethodIndex'], u['methodSpecIndex'], row['address'], u['token'])
                   for row in state.get('metadataInitializers', ())
                   if (u := row.get('usage', {})).get('kind') == 'generic-method'
                   and u.get('token') and any(a.get('typeKind') == 18 for a in u.get('classArguments', []) + u.get('methodArguments', []))}
    sites = []
    for op in state.get('operations', ()):
        source = op.get('source')
        if op['kind'] not in ('call', 'construct') or not isinstance(source, dict):
            continue
        key = op.get('metadataMethodIndex'), source.get('methodSpecIndex'), source.get('methodInfoAddress')
        if (*key, source.get('token')) in initialized and type(op.get('instruction')) is int and op['instruction'] >= 0:
            sites.append((*key, op['instruction']))
    return tuple(sites)


def contract_sites(wrappers, wrapper_sites, factories):
    """A reached wrapper must create its own parameter and call the interface on that same result."""
    md = factories.md
    contracts = {}
    for wrapper in sorted(wrappers):
        method = md['methods'][wrapper]
        parameters = method_parameters(factories.resolver.raw_metadata, method)
        for factory, spec, identity, interface, producer, consumer, site, address in wrapper_sites(wrapper):
            if factory not in factories.activate or md['methods'][site[0]]['declaringType'] != interface:
                continue
            _, args = factories.specification((factory, spec, address))
            if len(args) != 1:
                continue
            arg = args[0]
            position = arg.get('number')
            if (arg['typeKind'] != 30 or arg['byRef'] or arg['pinned'] or type(position) is not int
                    or not 0 <= position < len(parameters) or arg['genericContainerIndex'] != method['genericContainerIndex']
                    or identity != f"method-var:{method['genericContainerIndex']}:{position}"):
                continue
            parameter = parameters[position]
            constraint = md['types'][interface]['byvalTypeIndex']
            if parameter['flags'] & 16 and constraint in parameter['constraintTypeIndices']:
                contracts.setdefault(constraint, []).append((site, wrapper, producer, consumer))
    return contracts


def closed_targets(callers, operands, contracts, factories, virtual, owners):
    """A closed operand and both source constraints retain a receiver even across separately emitted helpers."""
    md = factories.md
    raw = factories.resolver.raw_metadata
    constraint_ids = set(contracts)

    @lru_cache(None)
    def declarations(method):
        desc = md['methods'][method]
        owner = md['types'][desc['declaringType']]
        return (type_parameters(raw, owner), method_parameters(raw, desc))

    @lru_cache(None)
    def bindings(method, spec, address):
        params = declarations(method)
        if not any(p['flags'] & 16 and constraint_ids.intersection(p['constraintTypeIndices'])
                   for group in params for p in group):
            return ()
        factories.resolver.type_visits = 0
        arguments = factories.specification((method, spec, address))
        result = []
        for kind, parameters, args in zip(('class', 'method'), params, arguments):
            if len(parameters) != len(args):
                continue
            for parameter, arg in zip(parameters, args):
                matched = sorted(constraint_ids.intersection(parameter['constraintTypeIndices']))
                if not matched or not parameter['flags'] & 16 or arg.get('typeDefinitionIndex') not in owners:
                    continue
                constructor = factories.constructor(arg, component=False)
                if constructor is None:
                    continue
                for constraint in matched:
                    for site, wrapper, producer, consumer in contracts[constraint]:
                        for edge in virtual.implementations(site, receiver=arg['typeDefinitionIndex']):
                            result.append((site, dict(edge, constructor=constructor, parameterKind=kind,
                                parameterPosition=parameter['position'], wrapper=wrapper,
                                producerInstruction=producer, dispatchInstruction=consumer)))
        return result

    for caller in sorted(callers):
        for method, spec, address, instruction in operands(caller):
            for site, proof in bindings(method, spec, address):
                yield site, dict(proof, caller=caller, instruction=instruction, operandMethod=method,
                                 operandMethodSpec=spec, methodInfoAddress=address)


def nested_targets(implementations, get_calls, virtual, methods, owners):
    """Follow only direct original calls which implement the very same interface member on their owner."""
    pending = list(implementations)
    seen = set()
    while pending:
        caller, site = pending.pop()
        if (caller, site) in seen:
            continue
        seen.add((caller, site))
        for callee, at, kind in sorted(get_calls(caller)):
            if kind != 'call' or methods[callee][0] not in owners:
                continue
            for edge in virtual.implementations(site, receiver=methods[callee][0]):
                if edge['implementation'] == callee:
                    yield dict(edge, caller=caller, instruction=at)
                    pending.append((callee, site))
