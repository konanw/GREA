"""Read exact IL2CPP v29 generic method contracts without executing source code."""
import struct


def method_parameters(raw, method):
    return _parameters(raw, method, is_method=1)


def type_parameters(raw, type_row):
    """Read TypeDef parameters with the same owner/ordinal checks as methods."""
    return _parameters(raw, type_row, is_method=0)


def _parameters(raw, declaration, *, is_method):
    index = declaration['genericContainerIndex']
    if index < 0:
        return []
    if len(raw) < 256 or struct.unpack_from('<II', raw) != (0xFAB11BAF, 29):
        raise ValueError('Expected IL2CPP v29 generic metadata')
    def table(n, stride):
        offset, size = struct.unpack_from('<II', raw, 8+n*8)
        if size % stride or offset > len(raw) or size > len(raw)-offset:
            raise ValueError('Invalid generic metadata table')
        return offset, size//stride
    co, cc = table(14, 16); po, pc = table(12, 16); so, sc = table(2, 1)
    if index >= cc:
        raise ValueError('Generic container outside source table')
    owner, count, container_kind, start = struct.unpack_from('<iiii', raw, co+index*16)
    if (owner != declaration['index'] or container_kind != is_method or not 1 <= count <= 16
            or start < 0 or start+count > pc):
        raise ValueError('Generic container identity differs')
    result = []
    for ordinal in range(count):
        container, ni, constraint_start, constraints, number, flags = struct.unpack_from('<iIhhHH', raw, po+(start+ordinal)*16)
        if container != index or number != ordinal or ni >= sc or flags & ~0x1f:
            raise ValueError('Generic parameter identity or flags differ')
        end = raw.find(b'\0', so+ni, so+sc)
        if end < 0:
            raise ValueError('Unterminated generic parameter name')
        name = raw[so+ni:end].decode('utf-8')
        if not name or name in [p['name'] for p in result]:
            raise ValueError('Missing or duplicate generic parameter name')
        if not 0 <= constraints <= 64:
            raise ValueError('Generic constraint count exceeds budget')
        indices = []
        if constraints:
            offset, total = table(13, 4)
            if constraint_start < 0 or constraint_start+constraints > total:
                raise ValueError('Generic constraints outside source table')
            indices = list(struct.unpack_from('<'+'i'*constraints, raw, offset+constraint_start*4))
            if any(i < 0 for i in indices) or len(set(indices)) != len(indices):
                raise ValueError('Invalid generic constraint type indices')
        result.append(dict(name=name,position=ordinal,flags=flags,constraintTypeIndices=indices))
    return result


def displayed_parameters(raw, method, metadata):
    """Only exact nongeneric TypeDef constraints; never guess unresolved type identities."""
    result = method_parameters(raw, method)
    byval = {}
    for t in metadata['types']:
        byval.setdefault(t['byvalTypeIndex'], []).append(t)
    for p in result:
        names = []
        for index in p.pop('constraintTypeIndices'):
            choices = byval.get(index, [])
            if len(choices) != 1 or choices[0]['genericContainerIndex'] >= 0 or choices[0]['declaringIl2CppTypeIndex'] >= 0:
                raise ValueError('Generic constraint needs a registered type identity')
            t = choices[0];names.append('.'.join(filter(None, (t['namespace'], t['name']))))
        p['constraints'] = names
    return result
