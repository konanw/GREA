"""Bind implicit Unity and CLR construction to the original factory call and closed MethodSpec."""
import struct


def implicit_base_chains(resolver, constructors, eligible, assemblies):
    """Identify compulsory, argument-free parent constructors up to System.Object."""
    types, methods = resolver.metadata['types'], resolver.metadata['methods']
    result = {}
    for caller in sorted(constructors):
        owner = methods[caller]['declaringType']
        seen, chain = set(), []
        while owner not in seen:
            seen.add(owner)
            index = types[owner]['parentTypeIndex']
            if index < 0:
                break
            parent = resolver.registered_type(index)
            if parent['byRef'] or parent['pinned']:
                break
            if parent['typeKind'] == 28:
                if chain:
                    result[caller] = tuple(chain)
                break
            definition = parent.get('definition',parent)
            if definition['typeKind'] != 18 or 'typeDefinitionIndex' not in definition:
                break
            base = types[definition['typeDefinitionIndex']]
            if (base['namespace'],base['name']) == ('System','Object') and assemblies.get(base['index']) in ('mscorlib','System.Private.CoreLib'):
                if chain:
                    result[caller] = tuple(chain)
                break
            members = methods[base['methodStart']:base['methodStart']+base['methodCount']]
            # A parameterized overload or a type initializer needs its own call evidence.
            candidates = [m for m in members if m['name'] in ('.ctor','.cctor')]
            if len(candidates) != 1:
                break
            ctor, = candidates
            visibility = ctor['flags'] & 7
            same_assembly = assemblies[owner] == assemblies[base['index']]
            if (ctor['index'] not in eligible or ctor['name'] != '.ctor' or ctor['flags'] & 0x10
                    or ctor['parameterCount'] or ctor['genericContainerIndex'] >= 0
                    or visibility not in (4,5,6) and not (same_assembly and visibility in (2,3))):
                break
            chain.append(ctor['index'])
            owner = base['index']
        else:
            raise ValueError('Cyclic implicit base constructor ancestry')
    return result


def bound_calls(fragment, *, operations=None):
    state = fragment.get('stateIR', {})
    initialized = {}
    for row in state.get('metadataInitializers', ()):
        usage = row.get('usage', {})
        if usage.get('kind') == 'generic-method':
            initialized.setdefault(usage['metadataMethodIndex'], set()).add((usage['methodSpecIndex'], row['address']))
    items = set()
    for op in state.get('operations', ()) if operations is None else operations:
        if op['kind'] != 'call':
            continue
        method = op['metadataMethodIndex']
        source = op.get('source') if isinstance(op.get('source'),dict) else {}
        index = source.get('methodSpecIndex')
        if type(op.get('typeArgumentAddress')) is int:
            items.add((method,None,op['typeArgumentAddress']))
        if index is not None and type(source.get('methodInfoAddress')) is int:
            items.add((method,index,source['methodInfoAddress']))
        elif index is not None and source.get('binding') == 'generic-method-context':
            entries = {c['contextIndex'] for c in fragment.get('genericMethod',{}).get('context',())
                       if c.get('kind')=='method-context-call' and c.get('methodToken')==fragment.get('token')
                       and c.get('metadataMethodIndex')==method and c.get('methodSpecIndex')==index}
            if len(entries)==1:
                items.add((method,index,None))
        elif index is not None and {'contextIndex','typeToken','metadataMethodIndex'} <= source.keys():
            implementations = fragment.get('sharedImplementations', [])
            if implementations and all(any((c.get('kind') == 'shared-context-method' or
                    c.get('kind') == 'shared-context-static-method' and
                    all(k in source and c.get(k)==source[k] for k in ('moduleAddress','token'))) and
                    all(c.get(k)==source[k] for k in ('metadataMethodIndex','methodSpecIndex','contextIndex','typeToken')) and source['metadataMethodIndex']==method
                    for c in impl.get('context', ())) for impl in implementations):
                items.add((method,index,None))
        elif index is not None and source.get('binding') == 'generic-instance-static-method':
            # A static generic method called through the class generic context of a shared instance body:
            # every shared implementation has to read the same context slot for the same specification.
            keys = {'moduleAddress','contextIndex','typeToken','methodSpecIndex','token'}
            implementations = fragment.get('sharedImplementations', [])
            if implementations and keys <= source.keys() and all(any(
                    c.get('kind') == 'shared-instance-context-method' and c.get('metadataMethodIndex') == method
                    and all(c.get(k) == source[k] for k in keys)
                    for c in impl.get('context', ())) for impl in implementations):
                items.add((method,index,None))
        elif source.get('binding') == 'generic-method-table':
            # Older pins record the consumed MethodInfo as a metadata initializer.
            choices = initialized.get(method, ())
            if len(choices)==1:
                spec,address = next(iter(choices))
                items.add((method,spec,address))
    return sorted(items, key=lambda item:(item[0],-1 if item[1] is None else item[1],-1 if item[2] is None else item[2]))


class ImplicitConstructors:
    def __init__(self, resolver, assemblies, *, components=True, factories=False):
        self.resolver = resolver
        self.md = md = resolver.metadata
        raw = resolver.raw_metadata
        engine = {}
        self.activate = set()
        for t in md['types']:
            name=t['name']
            if (components and name in ('GameObject','Component','MonoBehaviour') and t['namespace']=='UnityEngine'
                    and t['declaringIl2CppTypeIndex']<0 and assemblies.get(t['index']) in ('UnityEngine.CoreModule','UnityEngine')):
                if name in engine:raise ValueError('Ambiguous source UnityEngine type: '+name)
                engine[name]=t
            if (factories and name=='Activator' and t['namespace']=='System' and t['declaringIl2CppTypeIndex']<0
                    and assemblies.get(t['index']) in ('mscorlib','System.Private.CoreLib')):
                for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                    if (m['name']!='CreateInstance' or m['flags'] & 0x17 != 0x16 or m['parameterCount']
                            or m['genericContainerIndex']<0):
                        continue
                    ret = resolver.registered_type(m['returnTypeIndex'])
                    if (ret.get('methodParameter') and ret['genericContainerIndex']==m['genericContainerIndex']
                            and ret['number']==0 and not ret['byRef'] and not ret['pinned']):
                        self.activate.add(m['index'])
        self.behaviour = engine.get('MonoBehaviour',{}).get('index')
        self.add = set()
        self.add_type = set()
        if 'GameObject' in engine and self.behaviour is not None:
            t = engine['GameObject']
            for m in md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                if m['name']!='AddComponent' or m['flags'] & 0x10:
                    continue
                if m['genericContainerIndex']<0 and m['parameterCount']==1 and 'Component' in engine:
                    at,size = struct.unpack_from('<II',raw,8+10*8)
                    first = m['parameterStart']
                    if first<0 or (first+1)*12>size or at+size>len(raw):
                        raise ValueError('Invalid AddComponent parameter range')
                    param = self.resolver.registered_type(struct.unpack_from('<i',raw,at+first*12+8)[0])
                    ret = self.resolver.registered_type(m['returnTypeIndex'])
                    if (param['name']=='System.Type' and not param['byRef'] and not ret['byRef']
                            and assemblies.get(param.get('typeDefinitionIndex')) in ('mscorlib','System.Private.CoreLib')
                            and ret.get('typeDefinitionIndex')==engine['Component']['index']):
                        self.add_type.add(m['index'])
                elif m['genericContainerIndex'] >= 0 and not m['parameterCount']:
                    ret = self.resolver.registered_type(m['returnTypeIndex'])
                    if (ret.get('methodParameter') and ret['genericContainerIndex']==m['genericContainerIndex']
                            and ret['number']==0 and not ret['byRef']):
                        self.add.add(m['index'])

    def specification(self, call):
        method,index,address = call
        r = self.resolver
        if not 0 <= index < r.spec_count or not 0 <= method < len(self.md['methods']):
            raise ValueError('Factory call outside source registration')
        if address is not None:
            usage = r.usage(address)
            if (usage.get('metadataMethodIndex'),usage.get('methodSpecIndex')) != (method,index):
                raise ValueError('Factory call differs from the original MethodInfo operand')
        at = r.spec_table+12*index
        if r.image.word(at) != method:
            raise ValueError('Factory MethodSpec belongs to another definition')
        return r.inst(r.image.word(at+4,True)), r.inst(r.image.word(at+8,True))

    def constructor(self, td, *, component=True):
        if td.get('typeKind')!=18 or td.get('byRef') or td.get('pinned'):
            return None
        index = td['typeDefinitionIndex']
        t = self.md['types'][index]
        if t['flags'] & 0xa0 or t['genericContainerIndex'] >= 0:
            return None
        current, seen = t, set()
        while component and current['index'] != self.behaviour:
            if current['index'] in seen or current['parentTypeIndex'] < 0 or len(seen)>=64:
                return None
            seen.add(current['index'])
            parent = self.resolver.registered_type(current['parentTypeIndex'])
            base = parent.get('definition',parent).get('typeDefinitionIndex')
            if base is None:
                return None
            current = self.md['types'][base]
        ctors = [m['index'] for m in self.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
                 if m['name']=='.ctor' and not m['parameterCount'] and not m['flags'] & 0x10
                 and (component or m['flags'] & 7 == 6)]
        return ctors[0] if len(ctors)==1 else None

    def dispatch_targets(self, proof, sites, virtual, owners):
        for method, spec, identity, interface, producer, consumer, site, address in sites:
            if ((method,spec) != (proof['factoryMethod'],proof['factoryMethodSpec'])
                    or interface not in owners or self.md['methods'][site[0]]['declaringType'] != interface):
                continue
            _, args = self.specification((method,spec,address))
            if len(args) != 1 or args[0]['typeKind'] not in (19,30):
                continue
            parameter, = args
            prefix = 'method-var' if parameter['typeKind']==30 else 'class-var'
            expected = f"{prefix}:{parameter['genericContainerIndex']}:{parameter['number']}"
            if parameter['byRef'] or parameter['pinned'] or identity != expected:
                continue
            for target in virtual.implementations(site,receiver=proof['typeIndex']):
                yield dict(target,caller=proof['caller'],wrapper=proof['wrapper'],wrapperMethodSpec=proof['wrapperMethodSpec'],
                           factoryMethod=method,factoryMethodSpec=spec,producerInstruction=producer,
                           dispatchInstruction=consumer,receiverParameter=identity)

    def discover(self, caller, calls, helper_calls):
        proofs = []
        def resolve(site, outer=None):
            _, args = self.specification(site)
            if len(args)!=1:
                return
            td = args[0]
            if outer and td['typeKind'] in (19,30):
                wrapper = self.md['methods'][outer[0]]
                owner = self.md['types'][wrapper['declaringType']]
                is_method = td['typeKind']==30
                ctx = self.specification(outer)[int(is_method)]
                if (td['byRef'] or td['pinned'] or td['genericContainerIndex'] !=
                        (wrapper if is_method else owner)['genericContainerIndex'] or not 0<=td['number']<len(ctx)):
                    return
                td = ctx[td['number']]
            reflective = site[0] in self.activate
            ctor = self.constructor(td,component=not reflective)
            if ctor is not None:
                proof = dict(caller=caller,typeIndex=td['typeDefinitionIndex'],constructor=ctor)
                if reflective:
                    proof.update(factoryMethod=site[0],factoryMethodSpec=site[1])
                else:
                    proof.update(addComponentMethod=site[0],addComponentMethodSpec=site[1])
                if outer:
                    proof.update(wrapper=outer[0],wrapperMethodSpec=outer[1])
                proofs.append(proof)

        for site in calls:
            if site[1] is None:
                if site[0] in self.add_type:
                    usage = self.resolver.usage(site[2])
                    if usage['kind']!='il2cpp-type':
                        raise ValueError('Component type operand lacks an original type token')
                    ctor = self.constructor(usage['type'])
                    if ctor is not None:
                        proofs.append(dict(caller=caller,addComponentMethod=site[0],typeArgumentAddress=site[2],
                                           typeIndex=usage['type']['typeDefinitionIndex'],constructor=ctor))
                continue
            if site[0] in self.add or site[0] in self.activate:
                resolve(site)
            else:
                for inner in helper_calls(site[0]):
                    if inner[1] is not None and (inner[0] in self.add or inner[0] in self.activate):
                        resolve(inner,site)
        return proofs


ComponentConstructors = ImplicitConstructors
