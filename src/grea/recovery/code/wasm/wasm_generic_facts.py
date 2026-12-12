"""Metadata identities for closed generic facts, independent of source spelling."""


def type_key(td, depth=0):
    if depth>16:raise ValueError('Generic fact nesting exceeds budget')
    flags=bool(td.get('byRef')),bool(td.get('pinned'))
    if 'definition'in td:
        return ('instance',type_key(td['definition'],depth+1),tuple(type_key(a,depth+1)for a in td['arguments']),flags)
    if td.get('typeKind')==20:
        return ('rectangular-array',td['rank'],type_key(td['element'],depth+1),flags)
    if 'element'in td:return ('element',td.get('typeKind'),type_key(td['element'],depth+1),flags)
    if 'typeDefinitionIndex'in td:return ('definition',td.get('typeKind'),td['typeDefinitionIndex'],flags)
    if 'genericParameterIndex'in td:return ('parameter',td.get('typeKind'),td['genericParameterIndex'],td.get('genericContainerIndex'),flags)
    return ('primitive',td.get('typeKind'),td.get('name'),flags)


def arguments_key(arguments):
    return tuple(type_key(a)for a in arguments)


def registered_interfaces(resolver, variable):
    """Index directly declared, non-generic interface constraints by original type definition."""
    result = {}
    for registered in variable['constraintTypeIndices']:
        constraint = resolver.registered_type(registered)
        ti = constraint.get('typeDefinitionIndex')
        if (constraint.get('typeKind') == 18 and ti is not None and not constraint.get('byRef')
                and not constraint.get('pinned') and resolver.metadata['types'][ti]['flags'] & 0x20
                and resolver.metadata['types'][ti]['genericContainerIndex'] < 0):
            result[ti] = registered
    return result


def closed_reference_definition(desc, resolver, value_type):
    """Read a constructed reference's declared parent only after verifying the full closed type."""
    from .wasm_state_ir import csharp_type
    generic=desc.get('genericDefinitionIndex')
    if generic is None or desc.get('storage')!='reference' or value_type(generic):
        return None
    args=desc.get('genericArguments')
    if isinstance(args,int):
        td=resolver.type(args)
        if (td.get('byRef') or td.get('pinned') or td.get('definition',{}).get('typeDefinitionIndex')!=generic
                or td['definition'].get('typeKind')!=18):
            return None
        args=td.get('arguments')
    if not isinstance(args,(list,tuple)) or not args or not all(closed(a) for a in args):
        return None
    expected=csharp_type(resolver.name(generic)+'<'+','.join(a['name'] for a in args)+'>')
    return generic if expected and expected==csharp_type(desc.get('type','')) else None


def closed(td, depth=0):
    if depth>16 or td.get('byRef')or td.get('pinned')or 'genericParameterIndex'in td:return False
    if td.get('typeKind')in (15,16,19,30):return False
    if 'definition'in td:return td['definition'].get('typeDefinitionIndex')is not None and all(closed(a,depth+1)for a in td['arguments'])
    if 'element'in td:return td.get('typeKind') in (20,29) and closed(td['element'],depth+1)
    return td.get('typeDefinitionIndex')is not None or td.get('typeKind')in (2,3,4,5,6,7,8,9,10,11,12,13,14,28)


def exact_closed_parent(parent, definition, arguments):
    """A constructed class has distinct static storage for each exact type argument."""
    return (parent.get('typeKind') == 21 and parent.get('definition', {}).get('typeKind') == 18
            and parent['definition'].get('typeDefinitionIndex') == definition and closed(parent)
            and arguments_key(parent['arguments']) == arguments_key(arguments))


def class_arguments(definition, value, resolve, arity, *, accept=closed):
    if isinstance(value,int):
        td=resolve(value)
        if td.get('definition',{}).get('typeDefinitionIndex')!=definition:
            raise ValueError('Generic receiver definition disagrees with registered instance')
        value=td.get('arguments')
    if not isinstance(value,(list,tuple)) or len(value)!=arity(definition) or not all(accept(a)for a in value):
        raise ValueError('Generic receiver arguments are not exactly closed')
    return list(value)


def reference_representation(td, is_reference):
    """An array or a constructed reference class stays a reference even for open inner arguments."""
    def valid_argument(arg, depth=0):
        if depth > 16 or arg.get('pinned') or arg.get('byRef'):
            return False
        if arg.get('typeKind') in (19, 30):
            return all(isinstance(arg.get(k), int) and arg[k] >= 0
                       for k in ('genericParameterIndex', 'genericContainerIndex', 'number'))
        if arg.get('typeKind') == 21:
            definition = arg.get('definition', {})
            return (definition.get('typeKind') in (17, 18) and definition.get('typeDefinitionIndex') is not None
                    and bool(arg.get('arguments')) and all(valid_argument(a, depth+1) for a in arg['arguments']))
        if arg.get('typeKind') == 29:
            return valid_argument(arg.get('element', {}), depth+1)
        return closed(arg, depth)

    return (closed(td) or td.get('typeKind') in (21, 29) and valid_argument(td)) and is_reference(td)
