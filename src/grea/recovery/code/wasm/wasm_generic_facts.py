"""Metadata identities for closed generic facts, independent of source spelling."""


def type_key(td, depth=0):
    if depth>16:raise ValueError('Generic fact nesting exceeds budget')
    flags=bool(td.get('byRef')),bool(td.get('pinned'))
    if 'definition'in td:
        return ('instance',type_key(td['definition'],depth+1),tuple(type_key(a,depth+1)for a in td['arguments']),flags)
    if 'element'in td:return ('element',td.get('typeKind'),type_key(td['element'],depth+1),flags)
    if 'typeDefinitionIndex'in td:return ('definition',td.get('typeKind'),td['typeDefinitionIndex'],flags)
    if 'genericParameterIndex'in td:return ('parameter',td.get('typeKind'),td['genericParameterIndex'],td.get('genericContainerIndex'),flags)
    return ('primitive',td.get('typeKind'),td.get('name'),flags)


def arguments_key(arguments):
    return tuple(type_key(a)for a in arguments)


def closed(td, depth=0):
    if depth>16 or td.get('byRef')or td.get('pinned')or 'genericParameterIndex'in td:return False
    if td.get('typeKind')in (15,16,19,30):return False
    if 'definition'in td:return td['definition'].get('typeDefinitionIndex')is not None and all(closed(a,depth+1)for a in td['arguments'])
    if 'element'in td:return td.get('typeKind')==29 and closed(td['element'],depth+1)
    return td.get('typeDefinitionIndex')is not None or td.get('typeKind')in (2,3,4,5,6,7,8,9,10,11,12,13,14,28)


def class_arguments(definition, value, resolve, arity):
    if isinstance(value,int):
        td=resolve(value)
        if td.get('definition',{}).get('typeDefinitionIndex')!=definition:
            raise ValueError('Generic receiver definition disagrees with registered instance')
        value=td.get('arguments')
    if not isinstance(value,(list,tuple)) or len(value)!=arity(definition) or not all(closed(a)for a in value):
        raise ValueError('Generic receiver arguments are not exactly closed')
    return list(value)
