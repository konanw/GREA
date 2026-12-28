"""Extract cc.tween chains and cc.Action trees (runAction) from source JavaScript, one class per file.

Works on compiled or minified Creator 2.x scripts with a small tokenizer and expression reader. Every chain becomes
a tween description for anim reference: target expression, enclosing method, steps (to, by, set, delay, call,
parallel, sequence, repeat, ...), easing, and initial values assigned to the target just before the chain.
Numbers that are literals, simple arithmetic or a class field with one numeric default in the given files are
resolved (`resolved` records where); anything else stays {"unknown": "<expression>"} for --param.
"""

import json
import re
from pathlib import Path

CONTRACT = 'grea-anim-tweens/1'
PUNCT = ('>>>=', '...', '===', '!==', '**=', '<<=', '>>=', '>>>', '&&=', '||=', '??=', '=>', '==', '!=', '<=', '>=',
         '&&', '||', '??', '?.', '++', '--', '+=', '-=', '*=', '/=', '%=', '&=', '|=', '^=', '<<', '>>', '**')
NAMED_COLORS = {'WHITE': [255, 255, 255], 'BLACK': [0, 0, 0], 'RED': [255, 0, 0], 'GREEN': [0, 255, 0],
                'BLUE': [0, 0, 255], 'YELLOW': [255, 255, 0], 'GRAY': [127, 127, 127], 'ORANGE': [255, 127, 0],
                'CYAN': [0, 255, 255], 'MAGENTA': [255, 0, 255], 'TRANSPARENT': [0, 0, 0]}
NODE_PROPS = ('position', 'x', 'y', 'scale', 'scaleX', 'scaleY', 'angle', 'rotation', 'opacity', 'color', 'active',
              'width', 'height', 'anchorX', 'anchorY', 'skewX', 'skewY')


class Token:
    __slots__ = ('kind', 'text', 'pos')

    def __init__(self, kind, text, pos):
        self.kind, self.text, self.pos = kind, text, pos

    def __repr__(self):
        return f'{self.kind}:{self.text}'


def tokenize(source):
    tokens, i, n = [], 0, len(source)
    regex_ok = True
    while i < n:
        c = source[i]
        if c.isspace():
            i += 1
            continue
        if source.startswith('//', i):
            j = source.find('\n', i)
            i = n if j < 0 else j
            continue
        if source.startswith('/*', i):
            j = source.find('*/', i + 2)
            i = n if j < 0 else j + 2
            continue
        start = i
        if c.isalpha() or c in '_$':
            while i < n and (source[i].isalnum() or source[i] in '_$'):
                i += 1
            text = source[start:i]
            tokens.append(Token('name', text, start))
            regex_ok = text in ('return', 'typeof', 'case', 'do', 'else', 'in', 'of', 'new', 'delete', 'void', 'throw', 'instanceof')
            continue
        if c.isdigit() or c == '.' and i + 1 < n and source[i + 1].isdigit():
            match = re.compile(r'0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?').match(source, i)
            i = match.end()
            tokens.append(Token('num', source[start:i], start))
            regex_ok = False
            continue
        if c in '"\'`':
            i += 1
            while i < n and source[i] != c:
                i += 2 if source[i] == '\\' else 1
            i += 1
            tokens.append(Token('str', source[start:i], start))
            regex_ok = False
            continue
        if c == '/' and regex_ok:
            i += 1
            klass = False
            while i < n and (source[i] != '/' or klass):
                if source[i] == '\\':
                    i += 1
                elif source[i] == '[':
                    klass = True
                elif source[i] == ']':
                    klass = False
                elif source[i] == '\n':
                    break
                i += 1
            i += 1
            while i < n and source[i].isalpha():
                i += 1
            tokens.append(Token('regex', source[start:i], start))
            regex_ok = False
            continue
        op = next((p for p in PUNCT if source.startswith(p, i)), c)
        i += len(op)
        tokens.append(Token('punct', op, start))
        regex_ok = op not in (')', ']', '}')
    return tokens


def _string(text):
    body = text[1:-1]
    try:
        return json.loads('"' + body.replace('\\\'', '\'').replace('"', '\\"') + '"') if text[0] != '`' else body
    except ValueError:
        return body


def _number(text):
    if text[:2].lower() in ('0x', '0b', '0o'):
        return int(text, 0)
    return float(text)


class Expr:
    """Parsed expression: kind in num, str, bool, null, undef, name, member, call, new, object, array, unary, binary,
    func, other; `text` is the source text."""

    def __init__(self, kind, text, **fields):
        self.kind, self.text = kind, text
        self.__dict__.update(fields)


BINARY = {'||': 1, '??': 1, '&&': 2, '|': 3, '^': 4, '&': 5, '==': 6, '!=': 6, '===': 6, '!==': 6, '<': 7, '>': 7,
          '<=': 7, '>=': 7, 'instanceof': 7, 'in': 7, '<<': 8, '>>': 8, '>>>': 8, '+': 9, '-': 9, '*': 10, '/': 10,
          '%': 10, '**': 11}


class Reader:
    def __init__(self, source, tokens, start=0, end=None):
        self.source, self.tokens, self.i = source, tokens, start
        self.end = len(tokens) if end is None else end

    def peek(self, k=0):
        j = self.i + k
        return self.tokens[j] if j < self.end else None

    def at(self, text, k=0):
        token = self.peek(k)
        return token is not None and token.text == text and token.kind in ('punct', 'name')

    def take(self, text=None):
        token = self.peek()
        if token is None or text is not None and token.text != text:
            raise ValueError(f'expected {text!r} at {token.pos if token else "end"}')
        self.i += 1
        return token

    def span(self, first, last):
        a = self.tokens[first].pos
        b = self.tokens[last - 1]
        return self.source[a:b.pos + len(b.text)]

    def skip_balanced(self):
        """Skip one bracketed group starting at the current token."""
        pairs = {'(': ')', '[': ']', '{': '}'}
        opener = self.take().text
        stack = [pairs[opener]]
        while stack:
            token = self.take()
            if token.kind == 'punct':
                if token.text in pairs:
                    stack.append(pairs[token.text])
                elif token.text == stack[-1]:
                    stack.pop()

    def expression(self):
        """Assignment-level expression (no comma)."""
        first = self.i
        left = self.conditional()
        token = self.peek()
        if token is not None and token.kind == 'punct' and token.text in ('=', '+=', '-=', '*=', '/=', '%=', '||=', '&&=', '??='):
            self.take()
            right = self.expression()
            return Expr('assign', self.span(first, self.i), target=left, op=token.text, value=right)
        return left

    def conditional(self):
        first = self.i
        test = self.binary(1)
        if self.at('?'):
            self.take()
            yes = self.expression()
            self.take(':')
            no = self.expression()
            return Expr('other', self.span(first, self.i), parts=[test, yes, no])
        return test

    def binary(self, level):
        first = self.i
        left = self.unary()
        while True:
            token = self.peek()
            if token is None or token.text not in BINARY or token.kind not in ('punct', 'name') or BINARY[token.text] < level:
                return left
            self.take()
            right = self.binary(BINARY[token.text] + (0 if token.text == '**' else 1))
            left = Expr('binary', self.span(first, self.i), op=token.text, left=left, right=right)

    def unary(self):
        first = self.i
        token = self.peek()
        if token is not None and token.text in ('-', '+', '!', '~', 'typeof', 'void', 'delete', 'await') and token.kind in ('punct', 'name'):
            self.take()
            operand = self.unary()
            return Expr('unary', self.span(first, self.i), op=token.text, operand=operand)
        if token is not None and token.text in ('++', '--'):
            self.take()
            operand = self.unary()
            return Expr('other', self.span(first, self.i))
        return self.postfix()

    def arguments(self):
        self.take('(')
        args = []
        while not self.at(')'):
            if self.at('...'):
                self.take()
            args.append(self.expression())
            if self.at(','):
                self.take()
        self.take(')')
        return args

    def postfix(self):
        first = self.i
        expr = self.primary()
        while True:
            if self.at('.') or self.at('?.'):
                self.take()
                if self.at('('):
                    expr = Expr('call', self.span(first, self.i), callee=expr, args=self.arguments())
                    continue
                name = self.take().text
                expr = Expr('member', self.span(first, self.i), object=expr, name=name)
            elif self.at('['):
                self.take()
                key = self.expression()
                self.take(']')
                expr = Expr('index', self.span(first, self.i), object=expr, key=key)
            elif self.at('('):
                expr = Expr('call', self.span(first, self.i), callee=expr, args=self.arguments())
            elif self.at('++') or self.at('--'):
                self.take()
                expr = Expr('other', self.span(first, self.i))
            else:
                return expr

    def primary(self):
        first = self.i
        token = self.peek()
        if token is None:
            raise ValueError('unexpected end')
        if token.kind == 'num':
            self.take()
            return Expr('num', token.text, value=_number(token.text))
        if token.kind == 'str':
            self.take()
            return Expr('str', token.text, value=_string(token.text))
        if token.kind == 'regex':
            self.take()
            return Expr('other', token.text)
        if token.text == '(':
            self.take()
            inner = self.expression()
            while self.at(','):
                self.take()
                inner = self.expression()
            self.take(')')
            if self.at('=>'):
                self.take()
                self._function_body()
                return Expr('func', self.span(first, self.i))
            return Expr(inner.kind, self.span(first, self.i), **{k: v for k, v in inner.__dict__.items() if k not in ('kind', 'text')})
        if token.text == '[':
            self.take()
            items = []
            while not self.at(']'):
                if self.at(','):
                    self.take()
                    continue
                if self.at('...'):
                    self.take()
                items.append(self.expression())
            self.take(']')
            return Expr('array', self.span(first, self.i), items=items)
        if token.text == '{':
            self.take()
            fields = {}
            while not self.at('}'):
                key_token = self.take()
                if key_token.text == '...':
                    self.expression()
                else:
                    key = _string(key_token.text) if key_token.kind == 'str' else key_token.text
                    if key_token.text == '[':
                        self.i -= 1
                        self.skip_balanced()
                        key = None
                    if self.at(':'):
                        self.take()
                        fields[key] = self.expression()
                    elif self.at('('):
                        self.skip_balanced()
                        self._function_body()
                    else:
                        fields[key] = Expr('name', key_token.text, name=key_token.text)
                if self.at(','):
                    self.take()
            self.take('}')
            return Expr('object', self.span(first, self.i), fields=fields)
        if token.text == 'function':
            self.take()
            if self.peek() is not None and self.peek().kind == 'name':
                self.take()
            self.skip_balanced()
            self._function_body()
            return Expr('func', self.span(first, self.i))
        if token.text == 'new':
            self.take()
            callee = self.primary()
            while self.at('.'):
                self.take()
                callee = Expr('member', self.span(first + 1, self.i), object=callee, name=self.take().text)
            args = self.arguments() if self.at('(') else []
            return Expr('new', self.span(first, self.i), callee=callee, args=args)
        if token.kind == 'name':
            self.take()
            if self.at('=>'):
                self.take()
                self._function_body()
                return Expr('func', self.span(first, self.i))
            if token.text in ('true', 'false'):
                return Expr('bool', token.text, value=token.text == 'true')
            if token.text == 'null':
                return Expr('null', token.text, value=None)
            if token.text == 'undefined':
                return Expr('undef', token.text, value=None)
            return Expr('name', token.text, name=token.text)
        raise ValueError(f'unexpected {token.text!r} at {token.pos}')

    def _function_body(self):
        if self.at('{'):
            self.skip_balanced()
        else:
            self.expression()


# ---- evaluation ------------------------------------------------------------------------------------------------

def dotted(expr):
    if expr.kind == 'name':
        return expr.name
    if expr.kind == 'member':
        base = dotted(expr.object)
        return None if base is None else base + '.' + expr.name
    return None


class Evaluator:
    def __init__(self, fields):
        self.fields = fields  # field name -> [(value, origin)]
        self.resolved = {}

    def value(self, expr):
        """Plain value of an expression, or {"unknown": text}."""
        kind = expr.kind
        if kind in ('num', 'str', 'bool', 'null'):
            return expr.value
        if kind == 'undef' or kind == 'unary' and expr.op == 'void':
            return None
        if kind == 'unary' and expr.op in ('-', '+'):
            inner = self.value(expr.operand)
            if isinstance(inner, (int, float)) and not isinstance(inner, bool):
                return -inner if expr.op == '-' else inner
            return {'unknown': expr.text}
        if kind == 'unary' and expr.op == '!' and expr.operand.kind == 'num':
            return not expr.operand.value
        if kind == 'binary' and expr.op in ('+', '-', '*', '/', '%', '**'):
            a, b = self.value(expr.left), self.value(expr.right)
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b)):
                try:
                    return {'+': a + b, '-': a - b, '*': a * b, '/': a / b, '%': a % b, '**': a ** b}[expr.op]
                except ZeroDivisionError:
                    pass
            return {'unknown': expr.text}
        if kind == 'object':
            return {k: self.value(v) for k, v in expr.fields.items() if k is not None}
        if kind == 'array':
            return [self.value(v) for v in expr.items]
        if kind in ('call', 'new'):
            name = dotted(expr.callee) or ''
            args = [self.value(a) for a in expr.args]
            if name in ('cc.v2', 'cc.v3', 'cc.Vec2', 'cc.Vec3', 'cc.p'):
                keys = 'xyz'[:max(2, len(args))]
                return {k: (args[i] if i < len(args) else 0) for i, k in enumerate(keys)}
            if name in ('cc.color', 'cc.Color'):
                return [*(args + [0, 0, 0])[:3], args[3] if len(args) > 3 else 255]
            if name.startswith('cc.ease'):
                return easing_object(name[3:], args)
            if name.endswith('.clone') and expr.callee.kind == 'member':
                return self.value(expr.callee.object)
            return {'unknown': expr.text}
        if kind == 'member':
            name = dotted(expr)
            if name and name.startswith('cc.easing.'):
                return name[len('cc.easing.'):]
            if name and name.startswith('cc.Color.') and name[9:] in NAMED_COLORS:
                return NAMED_COLORS[name[9:]] + [255 if name[9:] != 'TRANSPARENT' else 0]
            if name and name.startswith('cc.Vec2.') and name[8:] in ('ZERO', 'ONE'):
                v = 0 if name.endswith('ZERO') else 1
                return {'x': v, 'y': v}
            field = expr.name
            if expr.object.kind == 'name' and field in self.fields:
                found = self.fields[field]
                values = {json.dumps(v) for v, _ in found}
                if len(values) == 1:
                    self.resolved[expr.text] = f'{found[0][1]} (class default; a serialized or caller value may differ)'
                    return found[0][0]
            return {'unknown': expr.text}
        return {'unknown': expr.text}


def easing_object(name, args):
    from .anim_reference import ACTION_EASINGS

    if name in ACTION_EASINGS:
        return name
    if name in ('easeIn', 'easeOut', 'easeInOut'):
        return {'fn': name, 'rate': args[0] if args else 2}
    if name.startswith('easeElastic'):
        return {'fn': name, 'period': args[0] if args else None}
    if name == 'easeBezierAction':
        return {'fn': name, 'p': args}
    return {'unknown': 'cc.' + name + '()'}


def field_defaults(tokens, source):
    """<object>.<field> = <numeric literal> assignments (constructors and statics in compiled classes)."""
    fields = {}
    for k in range(len(tokens) - 4):
        a, dot, name, eq = tokens[k:k + 4]
        if a.kind == 'name' and dot.text == '.' and name.kind == 'name' and eq.text == '=' and eq.kind == 'punct':
            if k > 0 and tokens[k - 1].text == '.':
                continue
            reader = Reader(source, tokens, k + 4)
            try:
                value = reader.unary()
            except (ValueError, IndexError):
                continue
            following = reader.peek()
            if following is not None and following.text not in (',', ';', ')', '}'):
                continue
            literal = value.kind == 'num' or value.kind == 'unary' and value.op == '-' and value.operand.kind == 'num'
            if literal:
                number = value.value if value.kind == 'num' else -value.operand.value
                fields.setdefault(name.text, []).append((number, f'{a.text}.{name.text}={value.text}'))
    return fields


# ---- chain extraction -------------------------------------------------------------------------------------------

def _easing_option(options):
    if not isinstance(options, dict):
        return None
    return options.get('easing')


def tween_steps(calls, evaluator, notes):
    """Steps of a cc.tween chain given as [(method, [Expr args])]."""
    steps = []
    for method, args in calls:
        values = [evaluator.value(a) for a in args]
        text = method + '(' + ', '.join(a.text for a in args) + ')'
        if method in ('to', 'by'):
            step = dict(op=method, duration=values[0] if values else None, props=values[1] if len(values) > 1 else {})
            easing = _easing_option(values[2]) if len(values) > 2 else None
            if easing is not None:
                step['easing'] = easing
            if len(values) > 2 and isinstance(values[2], dict) and 'progress' in values[2]:
                notes.append(f'{text}: custom progress function not modelled')
            steps.append(step)
        elif method == 'set':
            steps.append(dict(op='set', props=values[0] if values else {}))
        elif method == 'delay':
            steps.append(dict(op='delay', duration=values[0] if values else None))
        elif method == 'call':
            steps.append(dict(op='call', detail=args[0].text[:120] if args else ''))
        elif method in ('show', 'hide', 'removeSelf', 'union', 'tag', 'target'):
            steps.append(dict(op=method))
        elif method in ('parallel', 'sequence'):
            branches = [branch_steps(a, evaluator, notes) for a in args]
            steps.append(dict(op=method, branches=branches) if method == 'parallel' else dict(op='sequence', steps=[s for b in branches for s in b]))
        elif method in ('repeat', 'repeatForever'):
            times = values[0] if method == 'repeat' and values else None
            embedded = args[1] if method == 'repeat' and len(args) > 1 else args[0] if method == 'repeatForever' and args else None
            if embedded is not None:
                inner = branch_steps(embedded, evaluator, notes)
            else:
                inner = [steps.pop()] if steps else []
            step = dict(op=method, steps=inner)
            if method == 'repeat':
                step['times'] = times
            steps.append(step)
        elif method == 'then':
            steps.extend(branch_steps(args[0], evaluator, notes) if args else [])
        elif method in ('bezierTo', 'bezierBy'):
            steps.append(dict(op=method, duration=values[0], c1=values[1], c2=values[2], to=values[3]))
        elif method in ('start', 'stop', 'clone'):
            continue
        else:
            steps.append(dict(op='unknown', text=text[:200]))
            notes.append(f'{text[:120]}: tween method not modelled')
    return steps


def chain_calls(expr):
    """cc.tween(target).a(..).b(..) -> (target Expr or None, [(method, args)]) or None."""
    calls = []
    while expr.kind == 'call' and expr.callee.kind == 'member' and dotted(expr.callee) not in ('cc.tween', 'cc.Tween'):
        calls.append((expr.callee.name, expr.args))
        expr = expr.callee.object
    if expr.kind == 'call' and dotted(expr.callee) in ('cc.tween', 'cc.Tween'):
        return (expr.args[0] if expr.args else None), list(reversed(calls))
    if expr.kind == 'new' and dotted(expr.callee) == 'cc.Tween':
        return (expr.args[0] if expr.args else None), list(reversed(calls))
    return None


def branch_steps(expr, evaluator, notes):
    chain = chain_calls(expr)
    if chain is not None:
        return tween_steps(chain[1], evaluator, notes)
    return action_steps(expr, evaluator, notes)


def _xy(values, start):
    """moveTo(d, pos) or moveTo(d, x, y)."""
    if len(values) > start + 1 and not isinstance(values[start], dict):
        return {'x': values[start], 'y': values[start + 1]}
    return values[start] if len(values) > start else None


def action_steps(expr, evaluator, notes):
    """Steps of a cc.Action expression (cc.sequence(...), cc.moveTo(...).easing(...), ...)."""
    easing = None
    if expr.kind == 'call' and expr.callee.kind == 'member' and expr.callee.name == 'easing':
        easing = evaluator.value(expr.args[0]) if expr.args else None
        expr = expr.callee.object
    if expr.kind == 'array':
        return [s for item in expr.items for s in action_steps(item, evaluator, notes)]
    if expr.kind not in ('call', 'new'):
        notes.append(f'{expr.text[:120]}: action not resolved statically')
        return [dict(op='unknown', text=expr.text[:200])]
    name = (dotted(expr.callee) or '').replace('cc.', '', 1)
    name = name[0].lower() + name[1:] if name else name
    values = [evaluator.value(a) for a in expr.args]
    step = None
    if name in ('sequence', 'spawn'):
        items = expr.args[0].items if len(expr.args) == 1 and expr.args[0].kind == 'array' else expr.args
        branches = [action_steps(a, evaluator, notes) for a in items]
        step = dict(op='sequence', steps=[s for b in branches for s in b]) if name == 'sequence' else dict(op='parallel', branches=branches)
    elif name in ('repeat', 'repeatForever'):
        step = dict(op=name, steps=action_steps(expr.args[0], evaluator, notes) if expr.args else [])
        if name == 'repeat':
            step['times'] = values[1] if len(values) > 1 else None
    elif name in ('moveTo', 'moveBy'):
        step = dict(op='to' if name == 'moveTo' else 'by', duration=values[0], props={'position': _xy(values, 1)})
    elif name in ('scaleTo', 'scaleBy'):
        sx = values[1] if len(values) > 1 else None
        sy = values[2] if len(values) > 2 else sx
        step = dict(op='to', duration=values[0], props={'scaleX': sx, 'scaleY': sy}) if name == 'scaleTo' else dict(op='scaleBy', duration=values[0], scaleX=sx, scaleY=sy)
    elif name in ('rotateTo', 'rotateBy'):
        step = dict(op=name, duration=values[0], angle=values[1] if len(values) > 1 else None)
    elif name in ('fadeIn', 'fadeOut', 'fadeTo'):
        target = 255 if name == 'fadeIn' else 0 if name == 'fadeOut' else (values[1] if len(values) > 1 else None)
        step = dict(op='to', duration=values[0], props={'opacity': target})
    elif name in ('tintTo', 'tintBy'):
        color = values[1:4] if len(values) >= 4 else values[1] if len(values) > 1 else None
        step = dict(op='to' if name == 'tintTo' else 'by', duration=values[0], props={'color': color})
    elif name == 'delayTime':
        step = dict(op='delay', duration=values[0] if values else None)
    elif name == 'callFunc':
        step = dict(op='call', detail=expr.args[0].text[:120] if expr.args else '')
    elif name in ('show', 'hide', 'removeSelf'):
        step = dict(op=name)
    elif name in ('jumpTo', 'jumpBy'):
        if len(values) >= 5 and not isinstance(values[1], dict):
            to, height, jumps = {'x': values[1], 'y': values[2]}, values[3], values[4]
        else:
            to, height, jumps = (values + [None] * 4)[1:4]
        step = dict(op=name, duration=values[0], to=to, height=height, jumps=jumps)
    elif name in ('bezierTo', 'bezierBy'):
        points = values[1] if len(values) > 1 and isinstance(values[1], list) else [None, None, None]
        step = dict(op=name, duration=values[0], c1=points[0], c2=points[1], to=points[2])
    elif name == 'targetedAction':
        inner = action_steps(expr.args[1], evaluator, notes) if len(expr.args) > 1 else []
        notes.append(f'{expr.text[:80]}: targetedAction steps apply to {expr.args[0].text if expr.args else "?"}')
        step = dict(op='sequence', steps=inner, target=expr.args[0].text if expr.args else None)
    if step is None:
        notes.append(f'{expr.text[:120]}: action not modelled')
        return [dict(op='unknown', text=expr.text[:200])]
    if easing is not None:
        step['easing'] = easing
    return [step]


def _method_at(source, pos):
    best = None
    keywords = {'if', 'for', 'while', 'switch', 'function', 'catch', 'with', 'return', 'else'}
    for match in re.finditer(r'(?:prototype\.)?([A-Za-z_$][\w$]*)\s*[=:]\s*function\b|([A-Za-z_$][\w$]*)\s*\([^()]*\)\s*\{', source[:pos]):
        name = match[1] or match[2]
        if name not in keywords:
            best = name
    return best


def _receiver(tokens, index):
    """Source text of the member chain ending just before tokens[index] ('.' of `.runAction`)."""
    j = index - 1
    pairs = {')': '(', ']': '['}
    while j >= 0:
        token = tokens[j]
        if token.kind == 'name' or token.text == 'this':
            if j > 0 and tokens[j - 1].text in ('.', '?.'):
                j -= 2
                continue
            break
        if token.text in pairs:
            depth, opener = 0, pairs[token.text]
            while j >= 0:
                if tokens[j].text == token.text:
                    depth += 1
                elif tokens[j].text == opener:
                    depth -= 1
                    if depth == 0:
                        break
                j -= 1
            j -= 1
            continue
        j += 1
        break
    return max(j, 0)


def _initial(tokens, source, first, target_text, evaluator):
    """Values given to the target right before the chain, in the same statement or in statements of their own:
    `<t>.scale = v,` or `<t>.opacity = v;` or `<t>.setScale(v)` / `<t>.setPosition(v)`."""
    initial, resolved = {}, {}
    k = first - 1
    boundary = first
    while k >= 0 and not (tokens[k].kind == 'punct' and tokens[k].text in (';', '{', '}')) and tokens[k].text != 'case':
        boundary = k
        k -= 1
    if not target_text:
        return initial
    target = tokenize(target_text)
    words = [t.text for t in target]
    while boundary > 1 and tokens[boundary - 1].kind == 'punct' and tokens[boundary - 1].text == ';':
        start = boundary - 1  # The statement before: it counts only when it begins with the target
        while start > 0 and not (tokens[start - 1].kind == 'punct' and tokens[start - 1].text in (';', '{', '}')):
            start -= 1
        if [t.text for t in tokens[start:start + len(target)]] != words or tokens[start + len(target)].text != '.':
            break
        boundary = start
    for k in range(boundary, first):
        if [t.text for t in tokens[k:k + len(target)]] != words:
            continue
        rest = k + len(target)
        if rest + 2 >= first or tokens[rest].text != '.':
            continue
        prop = tokens[rest + 1].text
        reader = Reader(source, tokens, rest + 2, first)
        try:
            if tokens[rest + 2].text == '=' and prop in NODE_PROPS:
                reader.take('=')
                initial[prop] = evaluator.value(reader.expression())
            elif prop in ('setScale', 'setPosition') and tokens[rest + 2].text == '(':
                args = [evaluator.value(a) for a in reader.arguments()]
                if prop == 'setScale':
                    initial['scale'] = args[0] if len(args) == 1 else {'x': args[0], 'y': args[1]}
                else:
                    initial['position'] = args[0] if len(args) == 1 else {'x': args[0], 'y': args[1]}
        except (ValueError, IndexError):
            continue
    return initial


def unknowns_of(value, where=''):
    if isinstance(value, dict) and 'unknown' in value and len(value) == 1:
        return [dict(where=where.lstrip('.'), expression=value['unknown'])]
    if isinstance(value, dict):
        return [u for k, v in value.items() for u in unknowns_of(v, f'{where}.{k}')]
    if isinstance(value, list):
        return [u for i, v in enumerate(value) for u in unknowns_of(v, f'{where}[{i}]')]
    return []


def extract_source(source, name, fields, max_chains=500):
    tokens = tokenize(source)
    evaluator = Evaluator(fields)
    chains, failures = [], []
    k = 0
    seen = set()
    while k < len(tokens) and len(chains) < max_chains:
        token = tokens[k]
        kind = None
        if token.text == 'cc' and k + 3 < len(tokens) and tokens[k + 1].text == '.' and tokens[k + 2].text in ('tween', 'Tween') and tokens[k + 3].text == '(':
            kind, first = 'tween', k
            if k > 0 and tokens[k - 1].text == 'new':
                first = k - 1
        elif token.text == 'runAction' and k > 0 and tokens[k - 1].text == '.' and k + 1 < len(tokens) and tokens[k + 1].text == '(':
            kind, first = 'action', _receiver(tokens, k - 1)
        if kind is None or first in seen:
            k += 1
            continue
        reader = Reader(source, tokens, first)
        try:
            expr = reader.postfix() if kind == 'tween' else reader.postfix()
        except (ValueError, IndexError) as error:
            failures.append(dict(file=name, position=token.pos, kind=kind, error=str(error)))
            k += 1
            continue
        notes = []
        evaluator.resolved = {}
        if kind == 'tween':
            chain = chain_calls(expr)
            if chain is None:
                k += 1
                continue
            target, calls = chain
            target_text = target.text if target is not None else None
            steps = tween_steps(calls, evaluator, notes)
            started = any(m == 'start' for m, _ in calls)
        else:
            # <receiver>.runAction(action)
            call = expr
            while call.kind == 'call' and not (call.callee.kind == 'member' and call.callee.name == 'runAction'):
                call = call.callee.object if call.callee.kind == 'member' else call.callee
            if call.kind != 'call' or not call.args:
                k += 1
                continue
            target_text = call.callee.object.text
            steps = action_steps(call.args[0], evaluator, notes)
            started = True
        # Nested chains (parallel branches) are part of this one; skip their tokens.
        for j in range(first, reader.i):
            seen.add(j)
        initial = _initial(tokens, source, first, target_text, evaluator)
        row = dict(id=f'{Path(name).stem}:{len(chains)}', file=name, method=_method_at(source, token.pos), kind=kind,
                   target=target_text, start=0, initial=initial, steps=steps, started=started,
                   text=reader.span(first, reader.i)[:600])
        unknown = unknowns_of(dict(initial=initial, steps=steps))
        if unknown:
            row['unknowns'] = unknown
        if evaluator.resolved:
            row['resolved'] = dict(evaluator.resolved)
        if notes:
            row['notes'] = notes
        chains.append(row)
        k = reader.i
    return chains, failures


def run(js, out, context=None, method=None):
    from grea.kernel.io import new_output

    files = [Path(p) for p in js]
    for path in files:
        if not path.is_file():
            raise ValueError(f'Not a file: {path}')
    fields = {}
    sources = {}
    for path in files + [Path(p) for p in context or []]:
        text = path.read_text(encoding='utf-8', errors='replace')
        if path in files:
            sources[path] = text
        for key, rows in field_defaults(tokenize(text), text).items():
            fields.setdefault(key, []).extend(rows)
    chains, failures = [], []
    for path, text in sources.items():
        found, failed = extract_source(text, path.name, fields)
        chains += [c for c in found if not method or c['method'] == method]
        failures += failed
    stage = new_output(out, [str(p) for p in files + [Path(p) for p in context or []]])
    document = dict(contract=CONTRACT, files=[str(p) for p in files], context=[str(p) for p in context or []],
                    chains=chains, failures=failures,
                    scope='Static reading: values computed at run time (instance fields set elsewhere, arguments, '
                          'serialized component values) stay unknown unless one class default is found; targets are '
                          'source expressions to be mapped to node paths (anim reference --target).')
    (stage / 'anim-tweens.json').write_text(json.dumps(document, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline="\n")
    return dict(status='ok' if not failures else 'partial', report=str(stage / 'anim-tweens.json'), chains=len(chains),
                withUnknowns=sum(1 for c in chains if c.get('unknowns')), failures=len(failures),
                summary=[dict(id=c['id'], method=c['method'], target=c['target'], steps=len(c['steps']),
                              unknowns=[u['expression'] for u in c.get('unknowns', [])][:6]) for c in chains[:40]])
