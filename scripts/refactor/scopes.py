"""Name scopes of one function: which of its Name nodes resolve to the function's own local scope.

`build(func)` walks the function and returns `(root, scopes, owner, names)`: the function's root scope, the scope of
every nested function, lambda and comprehension (by `id(node)`), the scope each Name node appears in, and every Name
node (walrus targets included). `resolve(scope, name)` gives the scope whose local `name` a use refers to, or None for
a global or builtin. Class bodies inside the function are refused.
"""
import ast

COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class Scope:
    def __init__(self, node, parent, kind):
        self.node, self.parent, self.kind = node, parent, kind
        self.bound, self.globals, self.nonlocals = set(), set(), set()


def _arguments(a):
    return a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]


def build(func):
    scopes, owner, names = {}, {}, []

    def function_scope(scope):
        while scope.kind == 'comp':
            scope = scope.parent
        return scope

    def visit(node, scope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            if not isinstance(node, ast.Lambda):
                scope.bound.add(node.name)
                for d in node.decorator_list:
                    visit(d, scope)
            a = node.args
            for d in a.defaults + [x for x in a.kw_defaults if x is not None]:
                visit(d, scope)
            inner = Scope(node, scope, 'func')
            scopes[id(node)] = inner
            inner.bound.update(arg.arg for arg in _arguments(a))
            for stmt in ([node.body] if isinstance(node, ast.Lambda) else node.body):
                visit(stmt, inner)
            return
        if isinstance(node, COMPREHENSIONS):
            inner = Scope(node, scope, 'comp')
            scopes[id(node)] = inner
            for i, gen in enumerate(node.generators):
                visit(gen.iter, scope if i == 0 else inner)   # the first iterable is evaluated outside
                visit(gen.target, inner)
                for cond in gen.ifs:
                    visit(cond, inner)
            for part in ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]):
                visit(part, inner)
            return
        if isinstance(node, ast.ClassDef):
            raise SystemExit(f'class definition at line {node.lineno} inside the function is not supported')
        if isinstance(node, ast.Global):
            scope.globals.update(node.names)
            return
        if isinstance(node, ast.Nonlocal):
            scope.nonlocals.update(node.names)
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            scope.bound.update((alias.asname or alias.name).split('.')[0] for alias in node.names)
            return
        if isinstance(node, ast.ExceptHandler):
            if node.name:
                scope.bound.add(node.name)
            if node.type:
                visit(node.type, scope)
            for stmt in node.body:
                visit(stmt, scope)
            return
        if isinstance(node, ast.NamedExpr):
            function_scope(scope).bound.add(node.target.id)   # a walrus binds in the enclosing function
            owner[id(node.target)] = scope
            names.append(node.target)
            visit(node.value, scope)
            return
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                scope.bound.add(node.id)
            owner[id(node)] = scope
            names.append(node)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    root = Scope(func, None, 'func')
    scopes[id(func)] = root
    root.bound.update(arg.arg for arg in _arguments(func.args))
    for stmt in func.body:
        visit(stmt, root)
    return root, scopes, owner, names


def resolve(scope, name):
    """Scope whose local `name` this use refers to (None: global or builtin)."""
    if name in scope.globals:
        return None
    if name in scope.bound and name not in scope.nonlocals:
        return scope
    s = scope.parent
    while s is not None:
        if name in s.bound and name not in s.nonlocals and name not in s.globals:
            return s
        s = s.parent
    return None


def import_insert_line(tree):
    """Line index (0-based, for list insertion) after the module's last top-level import; with no import, after the
    module docstring (or at the top)."""
    imports = [n.end_lineno for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if imports:
        return max(imports)
    first = tree.body[0] if tree.body else None
    if isinstance(first, ast.Expr) and isinstance(getattr(first, 'value', None), ast.Constant) and isinstance(first.value.value, str):
        return first.end_lineno
    return 0


def wrap_edits(lines, value, name):
    """Text edits turning the returned expression `value` into `name(value)`; a tuple gets its own parentheses so
    `return a, b` becomes `return name((a, b))`, one argument. Edits are (line index, start char, end char, text)."""
    open_, close = (name + '((', '))') if isinstance(value, ast.Tuple) else (name + '(', ')')
    end, start = value.end_lineno - 1, value.lineno - 1
    return [(end, char_col(lines[end], value.end_col_offset), char_col(lines[end], value.end_col_offset), close),
            (start, char_col(lines[start], value.col_offset), char_col(lines[start], value.col_offset), open_)]


def char_col(line, byte_col):
    """AST column offsets count UTF-8 bytes; text edits need characters."""
    return len(line.encode('utf-8')[:byte_col].decode('utf-8'))
