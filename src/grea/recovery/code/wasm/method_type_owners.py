"""Preflight ordinary new types against the prospective pinned assembly tree.

This is a bounded lexical duplicate check, not a C# compiler. Conditional,
partial, generic and nested declarations still require native compilation.
"""
from grea.recovery.unity.unity_code_il import tokenize_csharp, _pairs, _scopes, _full_type_name


def ordinary_types(raw):
    if len(raw) > 8 * 1024**2:
        raise ValueError('Type ownership source exceeds budget')
    tokens = tokenize_csharp(raw.decode('utf-8-sig'))
    values = [t['value'] for t in tokens]
    # We do not evaluate target symbols or merge partial declarations.
    if '#' in values:
        return set()
    namespaces, rows = _scopes(tokens, _pairs(tokens, '{', '}'))
    result = set()
    for row in rows:
        if any(p['open'] < row['declIndex'] < p['close'] for p in rows):
            continue
        if values[row['nameIndex'] + 1] == '<':
            continue
        start = row['declIndex']
        while start > 0 and values[start - 1] not in (';', '{', '}'):
            start -= 1
        if 'partial' in values[start:row['declIndex']]:
            continue
        result.add(_full_type_name(row, namespaces, rows))
    return result


def validate(project, scripts, replacements, assemblies):
    """Use post-overlay bytes, including explicit companion revisions."""
    if not assemblies:
        return
    roots = [p.parent for p in assemblies]
    boundaries = {p.parent for pattern in ('*.asmdef', '*.asmref')
                  for p in (project / 'Assets').rglob(pattern)} | set(roots)
    cache = {}

    def declarations(path):
        if path not in cache:
            if path.is_symlink():
                raise ValueError('Symbolic type ownership source')
            cache[path] = ordinary_types(replacements[path] if path in replacements else path.read_bytes())
        return cache[path]

    for root in roots:
        new_types = []
        for row in scripts:
            path = project / row['asset']
            if row.get('create') and path.is_relative_to(root) and row['type'] in declarations(path):
                new_types.append((path, row['type']))
        if not new_types:
            continue
        files = set(root.rglob('*.cs')) | {p for p in replacements if p.suffix == '.cs' and p.is_relative_to(root)}
        if len(files) > 20000:
            raise ValueError('Type ownership file count exceeds budget')
        for path in sorted(files):
            if any(other != root and other.is_relative_to(root) and path.is_relative_to(other)
                   for other in boundaries):
                continue
            for target, name in new_types:
                if path != target and name in declarations(path):
                    raise ValueError(f'New source type already declared in pinned assembly: {name}: {path}')
