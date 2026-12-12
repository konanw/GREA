"""Bind explicitly selected dump generic instances to their owning declarations.

A concrete shared WASM body is evidence for the named instance, not proof that
all type arguments behave alike. Native constraints and behavior need validation.
"""
import re

DECLARATION = re.compile(r'// RVA: (0x[\dA-Fa-f]+|-1)[^\n]*\n\s*([^\n]+)')


def owner_blocks(dump, selected):
    blocks = {}
    for block in re.split(r'^// Namespace: ', dump, flags=re.M)[1:]:
        match = re.search(r'^.*// TypeDefIndex: (\d+)\s*$', block, re.M)
        if match and int(match[1]) in selected:
            index = int(match[1])
            if index in blocks:
                raise ValueError('Duplicate generic source type')
            blocks[index] = block
    return blocks


def instance_pairs(block, declarations, ordinal):
    end = declarations[ordinal+1].start() if ordinal+1 < len(declarations) else len(block)
    suffix = block[declarations[ordinal].end():end]
    comments = re.findall(r'/\* GenericInstMethod\s*:(.*?)\*/', suffix, re.S)
    if len(comments) != 1:
        raise ValueError('Missing or ambiguous generic instance evidence')
    return [(int(m[1],16),m[4].strip()) for m in re.finditer(
        r'^\s*\|-RVA: (0x[\dA-Fa-f]+) Offset: (0x[\dA-Fa-f]+) VA: (0x[\dA-Fa-f]+)\s*\n\s*\|-([^\n]+)',
        comments[0], re.M) if int(m[1],16) == int(m[2],16) == int(m[3],16)]


def bind(dump, metadata, selected, requests):
    if not isinstance(requests, list) or len(requests) > 4096:
        raise ValueError('Expected bounded generic instance selections')
    if not requests:
        return {}
    blocks = owner_blocks(dump, selected)
    result = {}
    seen = set()
    for request in requests:
        if not isinstance(request, dict) or set(request) != {'typeIndex', 'methodOrdinal', 'slot', 'instance'}:
            raise ValueError('Invalid generic instance selection')
        index, ordinal, slot, instance = (request[k] for k in ('typeIndex', 'methodOrdinal', 'slot', 'instance'))
        if any(type(v) is not int or v < 0 for v in (index, ordinal, slot)) or index not in selected:
            raise ValueError('Generic instance owner outside selected source')
        if (index, ordinal) in seen:
            raise ValueError('Duplicate generic declaration selection')
        seen.add((index, ordinal))
        owner = metadata['types'][index]
        if ordinal >= owner['methodCount']:
            raise ValueError('Generic method ordinal outside source type')
        method = metadata['methods'][owner['methodStart'] + ordinal]
        if (method['declaringType'] != index or method['flags'] & 0x400
                or method['genericContainerIndex'] < 0 and owner['genericContainerIndex'] < 0):
            raise ValueError('Selected declaration is not a concrete generic method')
        block = blocks.get(index, '')
        declarations = list(DECLARATION.finditer(block))
        if len(declarations) != owner['methodCount'] or declarations[ordinal][1] != '-1':
            raise ValueError('Generic declaration order or address differs')
        declaration = declarations[ordinal]
        pairs = instance_pairs(block, declarations, ordinal)
        if not isinstance(instance, str) or len(instance) > 2048 or pairs.count((slot,instance)) != 1:
            raise ValueError('Generic slot and instance do not belong to this declaration')
        namespace, name = selected[index]
        key = ('.'.join(filter(None, (namespace, name))), index, declaration[2].strip())
        if key in result:
            raise ValueError('Duplicate generic source signature')
        result[key] = (slot, ordinal)
    return result
