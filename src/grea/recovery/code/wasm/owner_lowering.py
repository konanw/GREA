"""Explicit declaration-only adaptations; none count as recovered behavior."""
import re
from grea.recovery.code.wasm.source_signatures import split_arguments


def generated_visibility(name,visibility):
    # Local functions can carry private by-ref capture structs in their lowered
    # signatures. Keep their source lexical scope instead of exposing that ABI.
    local=re.fullmatch(r'<(?:[A-Za-z_]\w*|\.ctor|\.cctor)>g__[A-Za-z_]\w*\|\d+_\d+',name)
    return 1 if local and visibility in (3,4)else visibility


def bind_method_group(metadata,owner,index,name_of,base_of,accessible):
    """Bind an exact MethodDef, using the same generated names as owner emission."""
    def reject(reason):raise ValueError('Object IR delegate target: '+reason)
    if not 0<=index<len(metadata['methods']):reject('method outside metadata')
    m=metadata['methods'][index];declaring=m['declaringType'];t=metadata['types'][declaring]
    if m['genericContainerIndex']>=0 or t['genericContainerIndex']>=0:reject('generic method')
    generated=m['name'].startswith('<')
    if not generated and not re.fullmatch(r'[A-Za-z_]\w*',m['name']):reject('name not representable')
    if not generated:
        chain=[];current=declaring
        while current is not None and len(chain)<32:
            chain.append(current);current=base_of(current)
        named=[other for c in chain for other in metadata['methods'][metadata['types'][c]['methodStart']:metadata['types'][c]['methodStart']+metadata['types'][c]['methodCount']]if other['name']==m['name']]
        if len(named)!=1:reject('method group overloaded')
    if not accessible(generated_visibility(m['name'],m['flags']&7),declaring,owner):reject('method not accessible from owner')
    owner_name=name_of(declaring)
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',owner_name):reject('owner name not representable')
    return dict(metadataMethodIndex=index,name='GreaSourceMethod'+str(index)if generated else m['name'],static=bool(m['flags']&0x10),owner=owner_name,declaringType=declaring,virtual=bool(m['flags']&0x40),sealed=bool(m['flags']&0x20 or t['flags']&0x100),**(dict(generatedSourceName=m['name'])if generated else{}))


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
        if t['index']in metadata['qualifiedNames'] and re.fullmatch(r'<>c__DisplayClass\d+_\d+|<>c',t['name']):
            name=metadata['qualifiedNames'][t['index']]
            result[name]=name.rsplit('.',1)[0]+'.GreaSourceType'+str(t['index'])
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
