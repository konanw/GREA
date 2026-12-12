"""Explicit declaration-only adaptations; none count as recovered behavior."""
import re
from grea.recovery.code.wasm.source_signatures import split_arguments


def capture_type_name(raw_name, index):
    """Return the emitted local name for a compiler capture or lambda-cache TypeDef."""
    if re.fullmatch(r'<>c(?:__DisplayClass\d+_\d+)?(?:`[1-9]\d*)?', raw_name):
        return 'GreaSourceType' + str(index)


def capture_header(header, raw_name, local):
    """Keep the dump's generic parameters when naming the nested declaration."""
    stem, marker, arity = raw_name.partition('`')
    match = re.search(r'\b(?:class|struct) (?P<owner>(?:[\w.]+.)?' + re.escape(stem)
                      + r')(?P<arguments><[A-Za-z_]\w*(?:,\s*[A-Za-z_]\w*)*>)?(?= |$)', header)
    if not match or (len(split_arguments(match['arguments'][1:-1])) if match['arguments'] else 0) != (int(arity) if marker else 0):
        raise ValueError('Generated capture declaration disagrees with TypeDef arity')
    return header[:match.start('owner')] + local + header[match.end('owner'):]


def nested_capture_owner(owner, resolver):
    """An open capture can introduce its own parameters inside a nongeneric source class."""
    parent = owner['declaringIl2CppTypeIndex']
    if parent < 0 or not capture_type_name(owner['name'], owner['index']):
        return False
    enclosing = resolver.registered_type(parent).get('typeDefinitionIndex')
    return enclosing is not None and resolver.metadata['types'][enclosing]['genericContainerIndex'] < 0


def capture_dependencies(metadata, method, allowed=None):
    """Resolve dependencies of a method group bound to its own nested generic capture."""
    members, types = metadata['methods'], metadata['types']
    captured = set()
    for op in method.get('stateIR', {}).get('operations', ()):
        binding = op.get('genericMethodBinding')
        if op.get('kind') != 'delegate-target' or not binding:
            continue
        parent = types[method['typeIndex']]
        ti = binding['receiverTypeIndex']
        owner = types[ti]
        if (owner['declaringIl2CppTypeIndex'] == parent['byvalTypeIndex']
                and owner['genericContainerIndex'] >= 0 and capture_type_name(owner['name'], ti)
                and members[op['metadataMethodIndex']]['declaringType'] == ti
                and (allowed is None or ti in allowed)):
            captured.add(ti)
    return {i for i in method.get('dependenciesNotClaimedRestored', ()) if members[i]['declaringType'] in captured}


def is_local_function(name):
    return bool(re.fullmatch(r'<(?:[A-Za-z_]\w*|\.ctor|\.cctor)>g__[A-Za-z_]\w*\|\d+_\d+', name))


def generated_visibility(name,visibility):
    # Local functions can carry private by-ref capture structs in their lowered
    # signatures. Keep their source lexical scope instead of exposing that ABI.
    return 1 if is_local_function(name) and visibility in (3,4)else visibility


def distinct_members(named, target=None):
    """Same-name methods of a class chain (most derived first) as C# lookup sees them.

    A reused-slot virtual (no NewSlot flag) overrides the chain's method in that vtable slot; C# member lookup drops
    overrides, so the override and every method it overrides are one member, represented by `target` when it is one
    of them. Hiding (`new`, NewSlot) and real overloads stay separate members.
    """
    result,open_slots=[],{}
    for other in named:
        slot=other.get('slot',0xffff)
        if other['flags']&0x40 and slot!=0xffff and slot in open_slots:
            position=open_slots[slot]
            if other['index']==target:
                result[position]=other
            if other['flags']&0x100:
                del open_slots[slot]
            continue
        if other['flags']&0x40 and slot!=0xffff and not other['flags']&0x100:
            open_slots[slot]=len(result)
        result.append(other)
    return result


def bind_method_group(metadata,owner,index,name_of,base_of,accessible,*,select_overload=None,declaring_instantiation=None):
    """Bind an exact MethodDef, using the same generated names as owner emission."""
    def reject(reason):raise ValueError('Object IR delegate target: '+reason)
    if not 0<=index<len(metadata['methods']):reject('method outside metadata')
    m=metadata['methods'][index];declaring=m['declaringType'];t=metadata['types'][declaring]
    if m['genericContainerIndex']>=0 or t['genericContainerIndex']>=0 and declaring_instantiation!=declaring:reject('generic method')
    generated=m['name'].startswith('<')
    if not generated and not re.fullmatch(r'[A-Za-z_]\w*',m['name']):reject('name not representable')
    proof=None
    if not generated:
        chain=[];current=declaring
        while current is not None and len(chain)<32:
            chain.append(current);current=base_of(current)
        named=[other for c in chain for other in metadata['methods'][metadata['types'][c]['methodStart']:metadata['types'][c]['methodStart']+metadata['types'][c]['methodCount']]if other['name']==m['name']]
        named=distinct_members(named,index)
        if len(named)!=1:
            # An applicable member of the declaring class removes members of
            # its base classes from C# overload resolution. The selector must
            # prove an exact Invoke match on that class and receiver first.
            declared=[other for other in named if other['declaringType']==declaring]
            proof=select_overload(m,declared) if select_overload else None
            if not proof:reject('method group overloaded')
            inherited=sorted(other['index'] for other in named if other['declaringType']!=declaring)
            if inherited:
                proof=dict(proof,shadowedBaseMethods=inherited)
    if not accessible(generated_visibility(m['name'],m['flags']&7),declaring,owner):reject('method not accessible from owner')
    owner_name=name_of(declaring)
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',owner_name):reject('owner name not representable')
    group=dict(metadataMethodIndex=index,name='GreaSourceMethod'+str(index)if generated else m['name'],static=bool(m['flags']&0x10),owner=owner_name,declaringType=declaring,virtual=bool(m['flags']&0x40),sealed=bool(m['flags']&0x20 or t['flags']&0x100),**(dict(generatedSourceName=m['name'])if generated else{}))
    if proof:
        group['overloadBinding']=proof
    return group


def exact_delegate_overload(method, named, invoke, delegate_type, receiver_type, signature, arguments):
    """Prove normal C# method-group selection for an exact by-value Invoke signature."""
    from .wasm_generic_facts import closed, type_key
    declaring=method['declaringType']
    if (not method['flags']&0x10 and receiver_type!=declaring or
            any(m['declaringType']!=declaring or m['genericContainerIndex']>=0 for m in named)):
        return None
    def by_value(index, args):
        result,*parameters=signature(index,args)
        if (result.get('byRef') or result.get('pinned') or
                not (result.get('typeKind')==1 or closed(result)) or not all(closed(p) for p in parameters)):
            return None
        return type_key(result),tuple(type_key(p) for p in parameters)
    expected=by_value(invoke['index'],arguments)
    if expected is None or method['parameterCount']!=invoke['parameterCount']:
        return None
    exact=[]
    for other in named:
        if other['parameterCount']!=invoke['parameterCount']:
            continue
        actual=by_value(other['index'],())
        if actual is None:
            return None
        if actual[1]==expected[1]:
            exact.append((other['index'],actual[0]))
    if exact!=[(method['index'],expected[0])]:
        return None
    return dict(delegateTypeIndex=delegate_type,invokeMethodIndex=invoke['index'],
                overloads=sorted(m['index'] for m in named),returnIdentity=expected[0],parameterIdentities=expected[1])


def generated_field_name(name,index):
    """Known compiler capture/cache fields keep their exact FieldDef identity."""
    if re.fullmatch(r'<>[124578]__(?:[A-Za-z_]\w*|\d+)|<[A-Za-z_]\w*>5__\d+|<>9(?:__\d+(?:_\d+)?)?|CS\$<>8__locals\d+',name):
        return 'recoveredField'+str(index)
    return name


def generated_type_map(metadata):
    # Display classes have ordinary fields. State-machine identifiers/interfaces
    # need their own lowering and remain unsupported, never silently flattened.
    result={}
    for t in metadata['types']:
        local = capture_type_name(t['name'], t['index'])
        if t['index']in metadata['qualifiedNames'] and local:
            name=metadata['qualifiedNames'][t['index']]
            result[name]=name.rsplit('.',1)[0]+'.'+local
    return result


def replace_generated_types(text,names):
    for source,target in sorted(names.items(),key=lambda r:len(r[0]),reverse=True):
        # Fully-qualified and owner-qualified spellings only; never global bare
        # DisplayClass replacement across unrelated source owners.
        options=[(source,target)]
        parent=source.rsplit('.',2)
        if len(parent)==3:options.append((parent[1]+'.'+parent[2],target.rsplit('.',2)[1]+'.'+target.rsplit('.',2)[2]))
        for before,after in options:
            text=re.sub(r'(?<![\w.])'+re.escape(before)+r'(?!\w)',lambda _:after,text)
            if '`' in before.rsplit('.', 1)[-1]:
                stem = before.rsplit('`', 1)[0]
                text=re.sub(r'(?<![\w.])'+re.escape(stem)+r'(?=<[A-Za-z_])',lambda _:after,text)
    return text


def unavailable_base_initializers(metadata,owner,methods,blocks,bodies,resolve,*,partial_methods=(),omitted=None,proven=None,unlowered_methods=(),unlowered=None):
    """Make missing derived ctors fail BEFORE running an unknown base ctor.

    Select only a metadata-declared accessible base signature. Throw expressions
    are declaration adapters, not guessed arguments or a restored constructor.
    Zero-arg base calls and value types require no adaptation.
    """
    if owner['parentTypeIndex']<0:return {}
    parent=resolve(owner['parentTypeIndex']);ti=parent.get('typeIndex')
    if ti is None:ti=parent.get('typeDefinitionIndex',parent.get('definition',{}).get('typeDefinitionIndex'))
    if ti is None:return {}
    base=metadata['types'][ti]
    from grea.recovery.code.wasm.owner_declarations import method_rows
    rows=method_rows(metadata,base,blocks[ti][2]);ctors=[]
    for row in rows:
        m=metadata['methods'][row['metadataMethodIndex']]
        if m['name']!='.ctor' or m['flags']&7 not in (4,5,6):continue
        parameters=row['signature'].partition('(')[2].partition(')')[0]
        if not parameters:return dict(proven or {})
        if any(re.match(r'(ref|out|in)\b',p)for p in split_arguments(parameters)):continue
        ctors.append((m['index'],m['parameterCount']))
    if not ctors:return dict(proven or {})
    _,count=min(ctors,key=lambda x:(x[1],x[0]));result=dict(proven or {})
    for row in methods:
        i=row['metadataMethodIndex']
        if metadata['methods'][i]['name']!='.ctor':continue
        if i in result:continue
        if i in bodies:
            if i not in partial_methods:
                if i not in unlowered_methods or unlowered is None:raise ValueError('Recovered constructor lacks proven base-call lowering')
                # A recognized WASM body still cannot execute as a C# constructor
                # without its base initialization. Keep the recognition evidence,
                # mark this member incomplete, and retain unrelated owner members.
                unlowered.append(dict(metadataMethodIndex=i,reason='Recognized constructor lacks proven base-call lowering',emitted='throwing-base-initializer'))
            # Keep the body evidence, but fail before an unknown base constructor
            # instead of rejecting unrelated owner methods.
            bodies.pop(i)
            if i in partial_methods and omitted is not None:omitted.append(dict(metadataMethodIndex=i,reason='Partial constructor lacks proven base-call lowering',emitted='throwing-base-initializer'))
        # Throw on the first argument; remaining typed overload arguments cannot
        # execute. If overload resolution is ambiguous it stays a compile gap.
        args=['true ? throw new System.NotSupportedException("GREA unrecovered base constructor '+str(i)+'") : default']*count
        result[i]=' : base('+', '.join(args)+')'
    return result
