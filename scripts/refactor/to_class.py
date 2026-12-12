#!/usr/bin/env python3
"""Turn a large function whose nested functions share its locals into a class (mechanical, behavior-preserving).

    python scripts/refactor/to_class.py FILE FUNCTION CLASS

Nested functions defined directly in FUNCTION's body move verbatim into `class CLASS` (same indentation) and gain
`self`. Every local of FUNCTION that a moved function uses becomes `self.<name>` wherever it resolves to FUNCTION's
scope; FUNCTION keeps its own statements and starts with `self = CLASS()` plus the promoted parameters. Text is
edited in place by AST positions, so comments and formatting survive. `lru_cache` decorators on moved functions
become per-instance wrappers made in `__init__`, so each call still gets fresh caches.

Refused (SystemExit), to be converted by hand: walrus targets, except-as names and decorated statement-level defs
that would have to become attributes; FUNCTION already using the name `self`; other decorators on nested functions.
Imports and defs inside FUNCTION's statements whose names a method uses are copied to `self` right after them.
"""
import ast
import sys
from pathlib import Path

from scopes import build, char_col, resolve


def main(path, func, cls):
    path = Path(path)
    src = path.read_text(encoding='utf-8')
    lines = src.split('\n')
    tree = ast.parse(src)
    func_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == func)
    if any(isinstance(n, ast.Name) and n.id == 'self' for n in ast.walk(func_node)):
        raise SystemExit(f'{func} already uses the name self')
    root, scopes, owner, names = build(func_node)
    direct = [n for n in func_node.body if isinstance(n, ast.FunctionDef)]
    direct_names = {n.name for n in direct}
    moved = {id(n) for n in direct}

    def through_function(scope):
        """Only uses inside the functions that move into the class need the variable as an attribute; lambdas, defs
        and comprehensions inside the function's own statements stay there and keep their closures."""
        while scope is not root:
            if id(scope.node) in moved:
                return True
            scope = scope.parent
        return False

    captured = set()
    for node in names:
        scope = owner[id(node)]
        target = resolve(scope, node.id)
        if target is root and through_function(scope):
            captured.add(node.id)
    # nonlocal declarations in nested scopes that refer to the function's names count as captures
    for sc in scopes.values():
        if not through_function(sc):
            continue
        for name in sc.nonlocals:
            s = sc.parent
            while s is not None and not (name in s.bound and name not in s.nonlocals):
                s = s.parent
            if s is root:
                captured.add(name)
    promoted = (captured | direct_names) & root.bound
    print(f'promoted names: {len(promoted)} (functions {len(direct_names)}, variables {len(promoted - direct_names)})', file=sys.stderr)

    edits = []  # (line_index, start_char, end_char, replacement)
    after = {}  # line_index -> list of extra lines to insert after that line (same indentation as given)

    def replace(lineno, col, end_col, text):
        i = lineno - 1
        line = lines[i]
        edits.append((i, char_col(line, col), char_col(line, end_col), text))

    walrus_targets = {id(w.target) for w in ast.walk(func_node) if isinstance(w, ast.NamedExpr)}
    for node in names:
        scope = owner[id(node)]
        if node.id in promoted and resolve(scope, node.id) is root:
            if id(node) in walrus_targets:   # a walrus target cannot be an attribute
                raise SystemExit(f'walrus target {node.id} at line {node.lineno} is promoted; convert by hand')
            replace(node.lineno, node.col_offset, node.end_col_offset, 'self.' + node.id)

    moved_nodes = set()
    for f in direct:
        for x in ast.walk(f):
            if x is not f:
                moved_nodes.add(id(x))

    def inside_moved(node):
        return id(node) in moved_nodes

    # bindings that cannot be attributes: imports, except names and nested defs inside statements
    for node in ast.walk(func_node):
        if node is func_node:
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            bound = [(alias.asname or alias.name).split('.')[0] for alias in node.names]
            hits = [b for b in bound if b in promoted]
            if hits and not inside_moved(node):
                indent = ' ' * node.col_offset
                after.setdefault(node.end_lineno - 1, []).extend(f'{indent}self.{b} = {b}' for b in hits)
        if isinstance(node, ast.ExceptHandler) and node.name in promoted:
            raise SystemExit(f'except name {node.name} at line {node.lineno} is promoted')
        if isinstance(node, ast.FunctionDef) and node not in direct and node.name in promoted and not inside_moved(node):
            if node.decorator_list:
                raise SystemExit(f'decorated statement-level def {node.name} at line {node.lineno} is promoted')
            indent = ' ' * node.col_offset
            after.setdefault(node.end_lineno - 1, []).append(f'{indent}self.{node.name} = {node.name}')

    # nonlocal statements: drop promoted names
    for node in ast.walk(func_node):
        if isinstance(node, ast.Nonlocal):
            keep = [n for n in node.names if n not in promoted]
            i = node.lineno - 1
            line = lines[i]
            if keep:
                edits.append((i, char_col(line, node.col_offset), char_col(line, node.end_col_offset), 'nonlocal ' + ', '.join(keep)))
            else:
                edits.append((i, char_col(line, node.col_offset), char_col(line, node.end_col_offset), 'pass'))

    # direct nested defs: add self, drop lru_cache decorators
    cached = []
    for f in direct:
        for d in f.decorator_list:
            text = ast.unparse(d)
            if not (isinstance(d, ast.Call) and getattr(d.func, 'id', '') == 'lru_cache'):
                raise SystemExit(f'unsupported decorator {text} on {f.name}')
            size = ast.unparse(d.keywords[0].value) if d.keywords else 'None'
            cached.append((f.name, size))
            i = d.lineno - 1
            if lines[i].strip() != '@' + ast.get_source_segment(src, d):
                raise SystemExit(f'decorator of {f.name} not on its own line')
            edits.append((i, 0, len(lines[i]), '\x00DROP'))
        a = f.args
        first = (a.posonlyargs + a.args)[0] if (a.posonlyargs + a.args) else None
        if first is not None:
            replace(first.lineno, first.col_offset, first.col_offset, 'self, ')
        else:
            i = f.lineno - 1
            line = lines[i]
            j = line.index('(', line.index('def ' + f.name))
            edits.append((i, j + 1, j + 1, 'self, ' if (a.vararg or a.kwonlyargs or a.kwarg) else 'self'))

    # apply edits (descending)
    for i, s, e, text in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        lines[i] = lines[i][:s] + text + lines[i][e:]
    for i in sorted(after, reverse=True):
        lines[i + 1:i + 1] = after[i]   # bottom-up keeps the earlier indices valid; spans use the offset map
    offset = {}
    shift = 0
    for i in range(len(src.split('\n'))):
        offset[i] = i + shift
        shift += len(after.get(i, []))

    def span(f):
        start = (f.decorator_list[0].lineno if f.decorator_list else f.lineno) - 1
        while start - 1 > func_node.lineno - 1 and lines[offset[start - 1]].strip().startswith('#'):
            start -= 1
        return offset[start], offset[f.end_lineno - 1] + len(after.get(f.end_lineno - 1, []))

    blocks, taken = [], set()
    for f in direct:
        s, e = span(f)
        blocks.append(lines[s:e + 1])
        taken.update(range(s, e + 1))
    p_start = offset[(func_node.decorator_list[0].lineno if func_node.decorator_list else func_node.lineno) - 1]
    body_first = func_node.body[0]
    has_doc = isinstance(body_first, ast.Expr) and isinstance(getattr(body_first, 'value', None), ast.Constant) and isinstance(body_first.value.value, str)
    insert_at = offset[body_first.end_lineno - 1] + 1 if has_doc else offset[body_first.lineno - 1]
    p_end = offset[func_node.end_lineno - 1]

    out = lines[:p_start]
    out += [f'class {cls}:',
            f'    """State of one {func}() call. Its former local variables that nested functions used are',
            '    attributes, and its former nested functions are methods (a mechanical conversion; behavior is',
            '    unchanged). Each call builds a new instance, so caches and state never outlive the call."""',
            '']
    if cached:
        out += ['    def __init__(self):',
                '        # Fresh caches per call, as the nested functions had.',
                '        for name, size in (']
        out += [f'                ({name!r}, {size}),' for name, size in cached]
        out += ['        ):',
                '            setattr(self, name, lru_cache(maxsize=size)(getattr(self, name)))',
                '']
    a = func_node.args
    params = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs] + [x.arg for x in (a.vararg, a.kwarg) if x]
    promoted_params = [x for x in params if x in promoted]
    entry = [f'    self = {cls}()']
    for k in range(0, len(promoted_params), 8):
        chunk = promoted_params[k:k + 8]
        entry.append('    ' + ', '.join('self.' + x for x in chunk) + ' = ' + ', '.join(chunk))
    for block in blocks:
        block = [l for l in block if l != '\x00DROP']
        out += block + ['']
    out.append('')
    for i in range(p_start, p_end + 1):
        if i == insert_at:
            out.extend(entry)
        if i in taken or lines[i] == '\x00DROP':
            continue
        out.append(lines[i])
    out += lines[p_end + 1:]
    text = '\n'.join(out)
    # collapse runs of blank lines left behind by moved blocks
    while '\n\n\n\n' in text:
        text = text.replace('\n\n\n\n', '\n\n\n')
    path.write_text(text, encoding='utf-8')
    print(f'methods {len(direct)}, cached {len(cached)}, promoted variables {len(promoted - direct_names)}', file=sys.stderr)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], sys.argv[3])
