"""Reference-returning static generic calls in the v29 wasm32 MethodInfo ABI."""
import re
import struct

from .generic_declarations import method_parameters
from .owner_declarations import method_rows
from .wasm_generic_facts import closed, type_key
from .wasm_record_structures import instructions
from .wasm_rgctx_statics import class_lookup_body
from .wasm_state_delegates import call
from .wasm_state_ir import csharp_type
from .source_signatures import split_arguments


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reader_shape(body, arity, initializer):
    """Consume every instruction, including metadata guards and MethodInfo dispatch."""
    require(1 <= arity <= 8 and len(body) <= 384 and initializer, 'Unbound or oversized shared generic reader')
    ops, locals_ = instructions(body, object_abi=True, state_constants=True, typed_locals=True)
    local = arity + 1
    require(locals_ == (127,), 'Shared reader requires one i32 temporary')
    pos = 0

    def take(*rows):
        nonlocal pos
        require(ops[pos:pos+len(rows)] == list(rows), 'Shared reader instruction or operand differs')
        pos += len(rows)

    def operand(op):
        nonlocal pos
        require(pos < len(ops) and len(ops[pos]) == 2 and ops[pos][0] == op, 'Missing shared reader operand')
        pos += 1
        return ops[pos-1][1]

    framed = ops[:1] == [(0x23, 0)]
    if framed:
        take((0x23, 0))
        size = operand(0x41)
        require(0 < size <= 256 and size % 16 == 0, 'Invalid generic reader frame size')
        take((0x6b,), (0x21, local), (0x20, local), (0x24, 0))
    flag = operand(0x41)
    take((0x2d, 0, 0), (0x45,), (0x04,))
    addresses = []
    for _ in range(1 if framed else 2):
        addresses.append(operand(0x41))
        take(*call(initializer))
    take((0x41, flag), (0x41, 1), (0x3a, 0, 0), (0x0b,))

    def initialize(address):
        take((0x41, address), (0x28, 2, 0))
        return operand(0x10)

    def context():
        take((0x20, arity), (0x28, 2, 28))
        require(pos < len(ops) and ops[pos][:2] == (0x28, 2), 'Missing method context entry')
        offset = ops[pos][2]
        require(offset >= 0 and not offset % 4, 'Misaligned method context entry')
        take((0x28, 2, offset))
        return offset // 4

    if framed:
        take((0x20, local), (0x41, 0))
        require(pos < len(ops) and ops[pos][:2] == (0x36, 2), 'Missing initialized out temporary')
        offset = ops[pos][2]
        require(0 <= offset <= size-4 and not offset % 4, 'Out temporary outside generic reader frame')
        take((0x36, 2, offset))
        init = initialize(addresses[0])
        take(*[(0x20, n) for n in range(arity)], (0x20, local), (0x41, offset), (0x6a,))
        default = operand(0x41)
        index = context()
        require(context() == index, 'Function pointer and MethodInfo have different contexts')
        take((0x28, 2, 4), (0x24, 3), (0x23, 3))
        require(pos < len(ops) and ops[pos][0] == 0x11 and ops[pos][2] == 0, 'Missing shared indirect dispatch')
        abi = ops[pos][1]
        take((0x11, abi, 0), (0x21, 0), (0x20, local), (0x41, size), (0x6a,), (0x24, 0), (0x20, 0))
        result = dict(kind='forward', methodContext=index, callType=abi, default=default,
                      classInitializers=[(addresses[0], init)])
    else:
        type_index = context()
        take((0x21, local))
        type_init = initialize(addresses[0])
        take((0x20, local), (0x41, 0))
        type_call = operand(0x10)
        take((0x21, local))
        init = initialize(addresses[1])
        take((0x20, 0), (0x20, local), *[(0x20, n) for n in range(1, arity)], (0x41, 0))
        target = operand(0x10)
        take((0x20, arity), (0x28, 2, 28))
        index, lookup, isinst = operand(0x41), operand(0x10), operand(0x10)
        take((0x20, arity), (0x28, 2, 28), (0x41, index), (0x10, lookup))
        cast = operand(0x10)
        result = dict(kind='typed', typeContext=type_index, classContext=index, lookup=lookup, isinst=isinst,
                      cast=cast, typeCall=type_call, target=target,
                      classInitializers=[(addresses[0], type_init), (addresses[1], init)])
    take((0x0f,), (0x0b,))
    require(pos == len(ops), 'Trailing shared reader effects')
    return result


def specializations(index, specs, registered, method_spec, reference, sharing, satisfies):
    require(registered and registered <= set(specs) and len(specs) <= 256, 'Invalid generic reader specifications')
    args = {}
    for n in specs:
        mi, owners, values = method_spec(n)
        require(mi == index and not owners and len(values) == 1, 'Generic reader specification identity differs')
        args[n] = values[0]
    canonical = [n for n in registered if args[n]['typeKind'] == 28]
    require(len(canonical) == 1, 'Missing unique reference-canonical reader implementation')
    rows = []
    for n, arg in sorted(args.items()):
        if arg.get('methodParameter') and not arg.get('byRef') and not arg.get('pinned') and n not in registered:
            rows.append(dict(methodSpecIndex=n, openMethodParameter=arg['genericParameterIndex']))
            continue
        via = n if n in registered else canonical[0]
        require(closed(arg) and reference(arg), 'Nonreference generic reader specialization')
        require(arg['typeKind'] == 28 or satisfies(arg), 'Closed reader argument violates the source constraint')
        proof = sharing([args[via]], [arg])
        require(proof is not None, 'Generic reader specialization is incompatible')
        rows.append(dict(methodSpecIndex=n, methodArguments=[arg['name']], implementationMethodSpec=via, argumentSharing=proof))
    return rows


def recover(method, owner, *, md, raw, resolver, blocks, descriptor, entries, specs, method_spec, reference,
            sharing, context, data, modules, types, bindings, reviews, cast_proof, managed, assembly, accessible, compatible):
    mi, ti = method['index'], owner['index']
    parameter = resolver.registered_type(method['returnTypeIndex'])
    generics = method_parameters(raw, method)
    require(parameter.get('methodParameter') and parameter.get('genericContainerIndex') == method['genericContainerIndex']
            and parameter['number'] == 0 and not parameter['byRef'] and not parameter['pinned']
            and len(generics) == 1 and re.fullmatch(r'[A-Za-z_]\w*', parameter['name']), 'Unbound shared return type parameter')
    constraint = generics[0]
    limits = [resolver.registered_type(i) for i in constraint['constraintTypeIndices']]
    require(all(t['typeKind'] == 18 and not t['byRef'] and not t['pinned'] for t in limits)
            and not constraint['flags'] & 8 and (constraint['flags'] & 4 or any(
                not md['types'][t['typeDefinitionIndex']]['flags'] & 0x20
                and t['name'] not in ('System.Object','System.Enum','System.ValueType') for t in limits)),
        'Shared reader needs a reference-constrained result')
    name = '@' + parameter['name']
    parsed = {}

    def signature(m):
        index, owner_index = m['index'], m['declaringType']
        if index in parsed:
            return parsed[index]
        t = md['types'][owner_index]
        sig = method_rows(md, t, blocks[owner_index])[index-t['methodStart']]['signature']
        parts = split_arguments(sig.partition('(')[2].partition(')')[0])
        start, size = struct.unpack_from('<II', raw, 8+10*8)
        params = []
        for n, part in enumerate(parts):
            pos = (m['parameterStart']+n)*12
            require(0 <= pos <= size-12, 'Reader parameter outside metadata')
            reg, = struct.unpack_from('<i', raw, start+pos+8)
            spelling, arg = part.partition(' = ')[0].rsplit(' ', 1)
            mod, _, tail = spelling.partition(' ')
            has_ref = mod in ('ref','out','in')
            desc = descriptor(reg, ti, tail if has_ref else spelling, by_ref=True)
            require(desc.get('byRef') == (mod if has_ref else None) and re.fullmatch(r'@?[A-Za-z_]\w*',arg),
                    'Reader parameter declaration differs from metadata')
            params.append(dict(desc, arg=arg.lstrip('@'), registered=reg))
        parsed[index] = sig, params
        return parsed[index]

    sig, params = signature(method)
    require(all(p['storage'] in ('reference','int','enum','bool') for p in params), 'Unsupported reader parameter ABI')
    def satisfies(arg):
        return all(compatible(arg.get('typeDefinitionIndex'), t['typeDefinitionIndex']) for t in limits)
    spec_proofs = specializations(mi, specs, {n for n,_,_,_ in entries}, method_spec, reference, sharing, satisfies)
    implementations = []
    source = None
    for (n, slot, sh, fn), shadows in entries.items():
        cb = modules[sh][fn]
        shape = reader_shape(data[sh][cb['offset']:cb['offset']+cb['bytes']], len(params), bindings.get(sh,{}).get('initializer'))
        proof = dict(methodSpecIndex=n, slot=slot, segmentSha256=sh, functionIndex=fn, sha256=cb['sha256'], shadowedForwarders=shadows)
        def target(index):
            choices = managed.get((sh,index), [])
            require(len(choices) == 1, 'Missing unique managed reader callee')
            return md['methods'][choices[0][0]]
        def checked_owner(m):
            t = md['types'][m['declaringType']]
            cs = csharp_type(resolver.name(t['index']))
            require(m['flags'] & 0x10 and not m['flags'] & 0x2440 and t['genericContainerIndex'] < 0
                    and accessible(m['flags'] & 7, t['index'], ti) and cs and re.fullmatch(r'[A-Za-z_]\w*', m['name']),
                    'Reader callee not an accessible named static method')
            return 'global::'+cs+'.@'+m['name']
        def has_abi(index, arity):
            return modules[sh].get(index,{}).get('typeSignature') == dict(params=[127]*arity,results=[127])
        def check_context(index, kind):
            td, evidence = context(ti, index, kind, method=mi)
            if kind != 'method':
                require(type_key(td) == type_key(parameter), 'Method RGCTX type is not the original return parameter')
            return td, evidence
        args = [(p['byRef']+' ' if p.get('byRef') else '')+'@'+p['arg'] for p in params]
        if shape['kind'] == 'forward':
            spec_id, proof['methodContext'] = check_context(shape['methodContext'], 'method')
            cm, class_args, method_args = method_spec(spec_id)
            require(not class_args and list(map(type_key,method_args)) == [type_key(parameter)], 'Reader forwards another generic context')
            callee = md['methods'][cm]
            ret = resolver.registered_type(callee['returnTypeIndex'])
            constraints = method_parameters(raw, callee)
            require(ret.get('methodParameter') and ret.get('number') == 0 and not ret['byRef'] and not ret['pinned']
                    and ret['genericContainerIndex'] == callee['genericContainerIndex'] and len(constraints) == 1
                    and all(constraints[0][k] == constraint[k] for k in ('flags','constraintTypeIndices')),
                    'Forwarded reader generic signature differs')
            call_name = checked_owner(callee)
            _, other = signature(callee)
            require(len(other) == len(params)+2 and [p['registered'] for p in other[:-2]] == [p['registered'] for p in params]
                    and other[-2].get('byRef') == 'out' and other[-2]['storage'] in ('int','enum')
                    and other[-1]['type'] == 'bool' and not other[-1].get('byRef') and shape['default'] in (0,1)
                    and types[sh].get(shape['callType']) == dict(params=[127]*(len(other)+1),results=[127]),
                    'Forwarded reader out argument, default or call ABI differs')
            out_type = csharp_type(other[-2]['type'])
            require(out_type is not None, 'Out temporary type is not representable')
            tmp = 'greaOut'
            while tmp in {p['arg'] for p in params} | {parameter['name']}:
                tmp += '_'
            args += ['out '+tmp, 'true' if shape['default'] else 'false']
            lifted = out_type+' '+tmp+';\nreturn '+call_name+'<'+name+'>('+', '.join(args)+');'
            owners = [callee['declaringType']]
        else:
            callee, type_call = target(shape['target']), target(shape['typeCall'])
            call_name = checked_owner(callee)
            _, other = signature(callee)
            _, handle = signature(type_call)
            system = type_call['declaringType']
            require(resolver.name(system) == 'System.Type' and assembly(system) in ('mscorlib.dll','System.Private.CoreLib.dll')
                    and type_call['name'] == 'GetTypeFromHandle' and type_call['flags'] & 0x10 and type_call['genericContainerIndex'] < 0
                    and resolver.registered_type(type_call['returnTypeIndex']).get('typeDefinitionIndex') == system
                    and len(handle) == 1 and handle[0]['type'] == 'System.RuntimeTypeHandle' and not handle[0].get('byRef')
                    and has_abi(shape['typeCall'],2), 'Unproven runtime type handle conversion')
            require(callee['genericContainerIndex'] < 0 and len(other) == len(params)+1 and len(other) >= 2
                    and not other[1].get('byRef') and other[1].get('typeDefinitionIndex') == system
                    and [p['registered'] for p in other[:1]+other[2:]] == [p['registered'] for p in params]
                    and reference(resolver.registered_type(callee['returnTypeIndex'])) and has_abi(shape['target'],len(other)+1),
                    'Typed reader target signature or ABI differs')
            returned = resolver.registered_type(callee['returnTypeIndex'])
            require(returned['typeKind'] == 28 or any(type_key(t) == type_key(returned) for t in limits),
                    'Typed reader return is not the generic reference base')
            _, proof['typeContext'] = check_context(shape['typeContext'],'type')
            _, proof['classContext'] = check_context(shape['classContext'],'class')
            lookup = modules[sh].get(shape['lookup'])
            require(lookup and lookup['bytes'] <= 64 and has_abi(shape['lookup'],2), 'Missing method context class lookup')
            init = class_lookup_body(data[sh][lookup['offset']:lookup['offset']+lookup['bytes']])
            cls = reviews.get((sh,init))
            test = reviews.get((sh,shape['isinst']))
            require(cls and cls['kind'] == 'class-metadata-init' and test and test['kind'] == 'isinst', 'Unbound reader lookup or reference test')
            cast = cast_proof(sh, ('direct',shape['cast'],None), False)
            require(cast.get('isinst') == test['sourceHelper'], 'Final cast uses a different type test')
            proof.update(typeHandleMethod=type_call['index'], classLookupSha256=lookup['sha256'],
                         classMetadataInit=cls['sourceHelper'], isinst=test['sourceHelper'], checkedCast=cast)
            args.insert(1, 'typeof('+name+')')
            lifted = 'return '+call_name+'('+', '.join(args)+') as '+name+';'
            owners = [system, callee['declaringType']]
        proof['calleeMethodIndex'] = callee['index']
        proof['classInitializations'] = []
        for (addr, helper), managed_owner in zip(shape['classInitializers'], owners, strict=True):
            usage = resolver.usage(addr)
            review = bindings[sh].get('classInitializers',{}).get(helper)
            require(usage['kind'] == 'type-info' and usage['type'].get('typeDefinitionIndex') == managed_owner
                    and review and managed_owner in review['allowedTypes'], 'Reader class initialization does not match managed call')
            proof['classInitializations'].append(dict(address=addr, typeIndex=managed_owner, sourceHelper=review['sourceHelper']))
        require(source is None or source == lifted, 'Shared reader implementations have different managed effects')
        source = lifted
        implementations.append(proof)
    first = implementations[0]
    return dict(type=md['qualifiedNames'][ti],typeIndex=ti,metadataMethodIndex=mi,token=method['token'],
                signature=sig,qualifiedSignature=sig,kind='shared-generic-method-reader',source=source,
                sharedImplementations=implementations,sharedSpecifications=spec_proofs,
                **{k:first[k] for k in ('slot','segmentSha256','functionIndex','sha256')},
                fields=[],fieldBindings=[],parameterBindings=[dict(sourceName=p['arg'],nativeName=p['arg']) for p in params],
                dependenciesNotClaimedRestored=sorted({p['calleeMethodIndex'] for p in implementations}),
                fragment=f'fragments/{mi}.cs.txt')
