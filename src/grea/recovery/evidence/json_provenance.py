"""Read-only JSON table provenance; identity is never consumer/behavior acceptance."""
from collections import defaultdict
import hashlib
import json


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def walk(value, pointer=''):
    yield pointer, value
    if isinstance(value, dict):
        for key, child in value.items():
            yield from walk(child, pointer+'/'+key.replace('~', '~0').replace('/', '~1'))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk(child, pointer+'/'+str(index))


def resolve(value, pointer):
    if not isinstance(pointer, str) or not pointer.startswith('/'):
        raise ValueError('Explicit JSON pointer required')
    for segment in pointer[1:].split('/'):
        segment = segment.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict):
            value = value[segment]
        elif isinstance(value, list) and segment.isdecimal() and str(int(segment)) == segment:
            value = value[int(segment)]
        else:
            raise ValueError('JSON pointer does not resolve')
    return value


def link_tables(tables, documents):
    """Tables carry packSha256/table/value; documents carry path/value.

    Full subtree matches preserve structure. Explicit sourcePointer links require
    a matching source pack SHA and a resolving pointer, but remain declarations.
    Empty tables are not matched against unrelated empty objects.
    """
    exact, declarations = defaultdict(list), defaultdict(list)
    for document in documents:
        value = document['value']
        source_hash = (value.get('sourceSha256') or value.get('sourceSHA256')) if isinstance(value, dict) else None
        for pointer, child in walk(value):
            if isinstance(child, (dict, list)) and child and pointer.count('/') <= 3:
                exact[canonical_sha(child)].append(dict(path=document['path'], pointer=pointer))
            if isinstance(child, dict) and isinstance(child.get('sourcePointer'), str) and source_hash:
                declarations[source_hash].append(dict(path=document['path'], pointer=pointer,
                    sourcePointer=child['sourcePointer'], declaredTable=child.get('sourceTable')))
    result = []
    for table in tables:
        name, value = table['table'], table['value']
        links, invalid = [], []
        for declaration in declarations[table.get('packSha256')]:
            pointer = declaration['sourcePointer']
            if not pointer.startswith('/') or pointer[1:].split('/')[0].replace('~1','/').replace('~0','~') != name:
                continue
            try:
                if declaration['declaredTable'] not in (None, name):
                    raise ValueError('Declared sourceTable differs from pointer')
                source_row = resolve({name: value}, pointer)
                links.append(dict(declaration, sourceValueSha256=canonical_sha(source_row),
                                  relation='source_pointer_resolved; target_value_equivalence_not_proven'))
            except (KeyError, IndexError, ValueError, TypeError):
                invalid.append(declaration)
        result.append(dict(sourceId=table['sourceId'], table=name, semanticSha256=canonical_sha(value),
                           exactSubtrees=exact[canonical_sha(value)] if value else [],
                           declaredRows=links, invalidDeclarations=invalid, behavior='not_verified'))
    return result
