"""Definite assignment over Python statements: which reads of tracked names may run before any assignment.

`DefiniteAssignment(tracked)` walks statements with a set of names surely assigned so far. A read of a tracked name
outside that set is "flagged" (recorded in `flagged`, with its line in `where`). It is conservative: a flagged read
may still be safe when correlated conditions guard both the assignment and the read; the split tools then share the
name instead of copying it. Unknown statement kinds stop the analysis (SystemExit) rather than guess.
"""
import ast


class DefiniteAssignment:
    def __init__(self, tracked):
        self.tracked, self.flagged, self.where, self.line = tracked, set(), {}, 0

    def read(self, name, defined):
        if name in self.tracked and name not in defined:
            self.flagged.add(name)
            self.where.setdefault(name, set()).add(self.line)

    def expr(self, e, defined):
        """Evaluate e; returns names it surely assigns (walrus outside short-circuit tails)."""
        if e is None:
            return set()
        if isinstance(e, ast.Name):
            if isinstance(e.ctx, ast.Load):
                self.read(e.id, defined)
            return set()
        if isinstance(e, ast.NamedExpr):
            got = self.expr(e.value, defined)
            return got | {e.target.id}
        if isinstance(e, ast.BoolOp):
            got = self.expr(e.values[0], defined)
            # an operand runs only after every earlier operand ran: their bindings are definite for it
            acc = set(got)
            for v in e.values[1:]:
                acc |= self.expr(v, defined | acc)
            return got
        if isinstance(e, ast.IfExp):
            got = self.expr(e.test, defined)
            self.expr(e.body, defined | got)
            self.expr(e.orelse, defined | got)
            return got
        if isinstance(e, (ast.Lambda,)):
            for x in ast.walk(e.body):
                if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load) and x.id not in {a.arg for a in e.args.posonlyargs + e.args.args + e.args.kwonlyargs + [y for y in (e.args.vararg, e.args.kwarg) if y]}:
                    self.read(x.id, defined)
            return set()
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            def comp(c, local):
                # targets of this comprehension (and of comprehensions nested in it) are its own names;
                # a walrus in a condition binds before the element and later conditions read it
                local = set(local)
                for g in c.generators:
                    local |= {x.id for x in ast.walk(g.target) if isinstance(x, ast.Name)}
                    local |= {x.target.id for cond in g.ifs for x in ast.walk(cond) if isinstance(x, ast.NamedExpr)}
                parts = [p for g in c.generators for p in [g.iter] + g.ifs]
                parts += [c.key, c.value] if isinstance(c, ast.DictComp) else [c.elt]
                for part in parts:
                    visit(part, local)

            def visit(n, local):
                if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                    comp(n, local)
                    return
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in local:
                    self.read(n.id, defined)
                for child in ast.iter_child_nodes(n):
                    visit(child, local)

            comp(e, set())
            return set()
        got = set()
        for child in ast.iter_child_nodes(e):
            got |= self.expr(child, defined | got)
        return got

    def cond_true(self, test, defined):
        """Names surely assigned when `test` evaluated true."""
        got = self.expr(test, defined)
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
            for v in test.values:
                got |= {x.target.id for x in ast.walk(v) if isinstance(x, ast.NamedExpr)}
        return got

    def target(self, t, defined):
        if isinstance(t, ast.Name):
            return {t.id}
        if isinstance(t, (ast.Tuple, ast.List)):
            out = set()
            for x in t.elts:
                out |= self.target(x, defined)
            return out
        if isinstance(t, ast.Starred):
            return self.target(t.value, defined)
        self.expr(t, defined)  # attribute / subscript targets read their base
        return set()

    def block(self, stmts, defined):
        """Returns (defined after, terminated)."""
        defined = set(defined)
        for s in stmts:
            defined, done = self.stmt(s, defined)
            if done:
                return defined, True
        return defined, False

    def merge(self, outs):
        live = [d for d, done in outs if not done]
        if not live:
            return set(), True
        r = set(live[0])
        for d in live[1:]:
            r &= d
        return r, False

    def stmt(self, s, d):
        self.line = s.lineno
        if isinstance(s, (ast.Continue, ast.Break, ast.Return, ast.Raise)):
            for child in ast.iter_child_nodes(s):
                self.expr(child, d)
            return d, True
        if isinstance(s, ast.Assign):
            d = d | self.expr(s.value, d)
            for t in s.targets:
                d = d | self.target(t, d)
            return d, False
        if isinstance(s, ast.AugAssign):
            d = d | self.expr(s.value, d)
            if isinstance(s.target, ast.Name):
                self.read(s.target.id, d)
            else:
                self.expr(s.target, d)
            return d | self.target(s.target, d), False
        if isinstance(s, ast.AnnAssign):
            if s.value is not None:
                d = d | self.expr(s.value, d)
                d = d | self.target(s.target, d)
            return d, False
        if isinstance(s, ast.Expr):
            return d | self.expr(s.value, d), False
        if isinstance(s, ast.If):
            got = self.cond_true(s.test, d)
            plain = self.expr(s.test, d)
            return self.merge([self.block(s.body, d | got), self.block(s.orelse, d | plain)])
        if isinstance(s, (ast.For,)):
            d = d | self.expr(s.iter, d)
            self.block(s.body, d | self.target(s.target, d))
            self.block(s.orelse, d)
            return d, False
        if isinstance(s, ast.While):
            got = self.expr(s.test, d)
            self.block(s.body, d | got)
            self.block(s.orelse, d | got)
            return d | got, False
        if isinstance(s, ast.With):
            for item in s.items:
                d = d | self.expr(item.context_expr, d)
                if item.optional_vars is not None:
                    d = d | self.target(item.optional_vars, d)
            return self.block(s.body, d)
        if isinstance(s, ast.Try):
            body = self.block(s.body + s.orelse, d)
            outs = [body]
            for h in s.handlers:
                self.expr(h.type, d)
                hd, done = self.block(h.body, d | ({h.name} if h.name else set()))
                outs.append((hd - ({h.name} if h.name else set()), done))
            after, done = self.merge(outs)
            fin, fdone = self.block(s.finalbody, d)
            return after | fin, done or fdone
        if isinstance(s, ast.Delete):
            for t in s.targets:
                if isinstance(t, ast.Name):
                    self.read(t.id, d)
                    d = d - {t.id}
                else:
                    self.expr(t, d)
            return d, False
        if isinstance(s, (ast.Import, ast.ImportFrom)):
            return d | {(a.asname or a.name).split('.')[0] for a in s.names}, False
        if isinstance(s, ast.FunctionDef):
            # Decorators and defaults run now; the body's free names are treated as read here (conservative).
            for x in s.decorator_list + s.args.defaults + [k for k in s.args.kw_defaults if k is not None]:
                self.expr(x, d)
            a = s.args
            own = {p.arg for p in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]}
            for x in ast.walk(s):
                if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                    own.add(x.id)
                elif isinstance(x, (ast.FunctionDef, ast.Lambda)) and x is not s:
                    b = x.args
                    own |= {p.arg for p in b.posonlyargs + b.args + b.kwonlyargs + [y for y in (b.vararg, b.kwarg) if y]}
                    if isinstance(x, ast.FunctionDef):
                        own.add(x.name)
                elif isinstance(x, (ast.Import, ast.ImportFrom)):
                    own |= {(n.asname or n.name).split('.')[0] for n in x.names}
            for x in ast.walk(s):
                if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load) and x.id not in own:
                    self.read(x.id, d)
            return d | {s.name}, False
        if isinstance(s, (ast.Pass,)):
            return d, False
        if isinstance(s, (ast.Assert,)):
            self.expr(s.test, d)
            self.expr(s.msg, d)
            return d, False
        raise SystemExit(f'unhandled statement {type(s).__name__} at line {s.lineno}')


DA = DefiniteAssignment  # short name used by the split tools
