"""Analyze typed control flow over the source object model and record its member leaves.

The lowered methods keep every source-object operation as an injected delegate, so they are not native
Unity code: the host still owns the object, its state and its semantics. By default nothing is emitted or
rewritten and each function's leaf inventory goes into the callback report, which ranks the members whose
types would unlock the most methods. ``emit=True`` writes the delegate skeletons into the SourcePackage
for analysis only; they never go into Domain, Gameplay or Presentation.
"""

from bisect import bisect_right
from collections import defaultdict
import re

from grea.recovery.io import encoded, sha
from .typed_decisions import MODULES, TOKEN, cs_literal, identifier
from .component_callbacks import HEADER, TAIL, typ, unique
from .operation_closures import Unproven, bind_factories, direct_locals, emit_factory

ROOT = 'Assets/Game/Scripts/Gameplay/Operations/'
NAMESPACE = 'Grea.SourcePackage.Operations'
EMISSION_WITHHELD = 'withheld'
EMISSION_SOURCE_PACKAGE = 'source_package'
COMPARISONS = {
    '===': 'StrictEqual',
    '!==': 'StrictEqual',
    '==': 'LooseEqual',
    '!=': 'LooseEqual',
    '<': 'Less',
    '<=': 'LessOrEqual',
    '>': 'Greater',
    '>=': 'GreaterOrEqual',
}


ARITHMETIC = {
    '+': 'Add',
    '-': 'Subtract',
    '*': 'Multiply',
    '/': 'Divide',
    '%': 'Modulo',
    '**': 'Exponent',
    '&': 'BitwiseAnd',
    '|': 'BitwiseOr',
    '^': 'BitwiseXor',
    '<<': 'ShiftLeft',
    '>>': 'ShiftRight',
    '>>>': 'UnsignedShiftRight',
}


def delegate(inputs, result):
    if len(inputs) > 16:
        raise Unproven('delegate_arity')
    if result == 'void':
        return 'System.Action' + ('<' + ', '.join(inputs) + '>' if inputs else '')
    return 'System.Func<' + ', '.join([*inputs, result]) + '>'


def concrete(node):
    if node[0] == 'literal':
        return typ(node[1])
    if node[0] == 'number':
        return 'double'
    if node[0] == 'unary':
        return {'typeof': 'string', '~': 'int', '+': 'double', '-': 'double'}[node[1]]
    if node[0] in ('compare', 'not'):
        return 'bool'
    return None


def result_type(steps, preserve_signature):
    kinds = set()

    def walk(items):
        terminal = False
        for op, *args in items:
            if op == 'return':
                kinds.add(concrete(args[0]) or 'TResult')
                terminal = True
            elif op == 'exit':
                kinds.add('void')
                terminal = True
            elif op == 'if':
                left, right = walk(args[1]), walk(args[2])
                terminal |= left and right
        return terminal

    fallthrough = not walk(steps)
    if fallthrough:
        kinds.add('void')
    if len(kinds) != 1 and preserve_signature:
        raise Unproven('mixed_return_or_fallthrough')
    return (kinds.pop() if len(kinds) == 1 else 'TResult'), fallthrough


class Method:
    def __init__(
        self, row, detail, body, adapter, selection_namespace, preserve_signature, factories, plain_locals
    ):
        self.factories = factories
        self.plain_locals = {
            c['name']: c['declarationBytes']['start']
            for c in detail.get('capturedBindings', [])
            if c.get('declarationBytes') and plain_locals.get(c['name']) == c['declarationBytes']['start']
        }
        self.flow = row['flow']
        self.adapter = adapter
        self.selection_namespace = selection_namespace
        self.source_body = body
        self.captures = {c['name']: c['bindingId'] for c in detail.get('capturedBindings', [])}
        self.types = {}
        self.type_names = {}
        self.ports = {}
        self.locals = {}
        self.names = {}
        self.preserve_signature = preserve_signature
        # (kind, member, receiver is this) for every member the body reaches through the host.
        self.leaves = set()
        self.result, self.fallthrough = result_type(self.flow['steps'], preserve_signature)
        if self.result == 'TResult':
            self.type_names['TResult'] = 'result'

    def unknown(self, node, hint):
        key = repr(node)
        if key not in self.types:
            self.types[key] = unique('T' + identifier(hint), key, self.type_names)
        return self.types[key]

    def port(self, hint, signature, bridge):
        key = (hint, signature, bridge)
        if key not in self.ports:
            name = unique(hint, key, self.names)
            self.ports[key] = (name, signature, bridge)
        return self.ports[key][0]

    def read_name(self, name):
        if name in self.flow['params']:
            index = self.flow['params'].index(name)
            return f'(arguments.Length > {index} ? arguments[{index}] : (object){self.adapter}.Undefined)'
        binding = self.captures.get(name)
        candidates = []
        if binding:
            stem = re.sub('[^a-zA-Z0-9_]', '_', name)
            digest = sha(('str:' + binding).encode())
            candidates += [f'__draftBinding_{stem}_{digest[:n]}' for n in range(10, 65, 2)]
            candidates.append('__sourceModule.Slot_' + stem + '_' + sha(binding.encode())[:8])
        else:
            candidates.append(self.adapter + '.Global.' + name)
        # Exact emitted symbol, excluding comments and strings, guards against shadowing and special globals.
        for symbol in candidates:
            if symbol in self.source_body and re.search(
                r'(?<![\w.])' + re.escape(symbol) + r'(?!\w)', self.source_body
            ):
                return symbol
        if name in self.plain_locals and re.search(r'(?<![\w.])' + re.escape(name) + r'(?!\w)', self.source_body):
            return f'/* closure-binding:{self.plain_locals[name]} */ {name}'
        raise Unproven('unresolved_lexical_binding')

    def predicate(self, node):
        op = node[0]
        if op == 'not':
            return '!(' + self.predicate(node[1]) + ')'
        if op == 'logical':
            return '(' + self.predicate(node[2]) + ' ' + node[1] + ' ' + self.predicate(node[3]) + ')'
        expression, kind = self.value(node)
        if kind == 'bool':
            return expression
        check = self.port('isTruthy', delegate([kind], 'bool'), f'x => {self.adapter}.Truth(x)')
        return f'{check}({expression})'

    def convert(self, expr, kind, expected):
        if expected == kind:
            return expr
        if not expected.startswith('T'):
            raise Unproven('local_result_contract')
        lift = self.port('as' + expected[1:], delegate([kind], expected), 'x => x')
        return f'{lift}({expr})'

    def aggregate(self, node):
        op = node[0]
        operands = node[2] if op == 'record' else node[1]
        values = [self.value(item) for item in operands]
        parameters = [f'p{i}' for i in range(len(values))]
        if op == 'record':
            fields = ', '.join(
                '{ ' + cs_literal(key) + ', ' + param + ' }' for key, param in zip(node[1], parameters)
            )
            initializer = f'new {self.adapter}Object {{ {fields} }}'
            label = 'record'
        else:
            initializer = f'new {self.adapter}Array {{ ' + ', '.join(parameters) + ' }'
            label = 'array'
        kind = self.unknown(node, label)
        factory = self.port(
            'create' + identifier(label),
            delegate([t for _, t in values], kind),
            '(' + ', '.join(parameters) + ') => ' + initializer,
        )
        return factory + '(' + ', '.join(expr for expr, _ in values) + ')', kind

    def value(self, node, expected=None):
        if expected and expected != 'void' and not self.preserve_signature:
            expr, kind = self.value(node)
            return self.convert(expr, kind, expected), expected
        op, *args = node
        if op == 'closure':
            return emit_factory(self, args[0], node)
        if op in ('array', 'record'):
            return self.aggregate(node)
        if op == 'number':
            return repr(args[0]) + 'd', 'double'
        if op == 'undefined':
            kind = self.unknown(node, 'undefined')
            name = self.port('undefinedValue', kind, '(object)' + self.adapter + '.Undefined')
            return name, kind
        if op == 'unary':
            operator, operand = args
            expr, t = self.value(operand)
            method = {'typeof': 'TypeOf', '~': 'BitwiseNot', '-': 'ToNumber', '+': 'ToNumber'}[operator]
            kind = concrete(node)
            port = self.port(
                method[0].lower() + method[1:], delegate([t], kind), f'x => {self.adapter}.{method}(x)'
            )
            return ('-' if operator == '-' else '') + f'{port}({expr})', kind
        if op == 'binary':
            operator, left, right = args
            a, at = self.value(left)
            b, bt = self.value(right)
            method = ARITHMETIC[operator]
            kind = self.unknown(node, 'sum' if operator == '+' else 'number')
            invoke = (
                f'{self.adapter}.{method}(a, b)'
                if operator in ('+', '-', '*', '/', '%', '**')
                else f'{self.adapter}.Bitwise(a, b, {cs_literal(operator)})'
            )
            port = self.port(
                method[0].lower() + method[1:], delegate([at, bt], kind), '(a, b) => (object)' + invoke
            )
            return f'{port}({a}, {b})', kind
        if op == 'index':
            receiver, rt = self.value(args[0])
            key, kt = self.value(args[1])
            kind = self.unknown(node, 'item')
            getter = self.port(
                'readItem', delegate([rt, kt], kind), f'(r, k) => (object){self.adapter}.Index(r, k)'
            )
            return f'{getter}({receiver}, {key})', kind
        if op == 'construct':
            ctor, ct = self.value(args[0])
            values = [self.value(val) for val in args[1]]
            params = [f'p{i}' for i in range(len(values))]
            kind = self.unknown(node, 'instance')
            create = self.port(
                'construct',
                delegate([ct, *[t for _, t in values]], kind),
                '('
                + ', '.join(['ctor', *params])
                + f') => (object){self.adapter}.Construct(ctor, new object[] {{ '
                + ', '.join(params)
                + ' })',
            )
            return create + '(' + ', '.join([ctor, *[v for v, _ in values]]) + ')', kind
        if op == 'assign':
            key, rhs = args
            if key not in self.locals:
                raise Unproven('local_not_dominated')
            var, kind = self.locals[key]
            right, _ = self.value(rhs, kind)
            return f'({var} = {right})', kind
        if op == 'literal':
            return cs_literal(args[0]), typ(args[0])
        if op == 'not':
            return self.predicate(node), 'bool'
        if op == 'compare':
            operator, left, right = args
            a, at = self.value(left)
            b, bt = self.value(right)
            target = COMPARISONS[operator]
            name = self.port(
                target[0].lower() + target[1:],
                delegate([at, bt], 'bool'),
                f'(a, b) => {self.adapter}.{target}(a, b)',
            )
            return ('!' if operator in ('!==', '!=') else '') + f'{name}({a}, {b})', 'bool'
        if op == 'name' and (args[0] in self.locals or args[0] in self.flow['locals']):
            if args[0] not in self.locals:
                raise Unproven('local_not_dominated')
            expr, kind = self.locals[args[0]]
            if expected and kind != expected:
                if expected != 'TResult':
                    raise Unproven('local_result_contract')
                cast = self.port('returnValue', delegate([kind], expected), 'x => x')
                return f'{cast}({expr})', expected
            return expr, kind
        if op in ('self', 'name', 'null'):
            hint = args[0] if op == 'name' else ('receiver' if op == 'self' else 'nullValue')
            if op == 'name' and hint in self.flow['params']:
                hint = 'argument' + str(self.flow['params'].index(hint) + 1)
            kind = expected or self.unknown(node, hint)
            if op == 'self':
                return self.port('receiver', kind, 'receiver'), kind
            expr = self.read_name(args[0]) if op == 'name' else 'null'
            if op == 'name' and args[0] in self.flow['params']:
                return self.port(hint, kind, expr), kind
            name = self.port('read' + identifier(hint), delegate([], kind), '() => (object)' + expr)
            return name + '()', kind
        if op == 'read':
            value, key = args
            self.leaves.add(('read', key, value[0] == 'self'))
            base, bt = self.value(value)
            kind = expected or self.unknown(node, key)
            getter = self.port(
                'read' + identifier(key),
                delegate([bt], kind),
                f'x => (object){self.adapter}.GetNamed(x, {cs_literal(key)})',
            )
            return f'{getter}({base})', kind
        if op in ('invoke', 'apply'):
            base, bt = self.value(args[0])
            if op == 'invoke':
                key, arguments = args[1:]
                self.leaves.add(('call', key, args[0][0] == 'self'))
            else:
                key, arguments = ('callback' if args[0][0] == 'closure' else args[0][1]), args[1]
            result = expected or self.unknown(node, key + 'Result')
            values = [self.value(x) for x in arguments]
            inputs = [t for _, t in values]
            if not inputs:
                bridge = (
                    f'x => {self.adapter}.InvokeMember(x, {cs_literal(key)}, System.Array.Empty<object>())'
                    if op == 'invoke'
                    else f'x => {self.adapter}.CallFunction(x, (object){self.adapter}.Undefined)'
                )
                port = self.port('call' + identifier(key), delegate([bt], result), bridge)
                return f'{port}({base})', result
            invoke = delegate(inputs, result)
            params = ', '.join(f'p{i}' for i in range(len(inputs)))
            forwarded = 'new object[] { ' + params + ' }' if inputs else 'System.Array.Empty<object>()'
            if op == 'invoke':
                bridge = (
                    f'x => {{ var bound = {self.adapter}.ResolveOperationMember(x, {cs_literal(key)}); '
                    f'return ({params}) => bound.Invoke({forwarded}); }}'
                )
            else:
                bridge = f'x => ({params}) => {self.adapter}.CallFunction(x, (object){self.adapter}.Undefined, {forwarded})'
            binder = self.port('bind' + identifier(key), delegate([bt], invoke), bridge)
            return f'{binder}({base})(' + ', '.join(v for v, _ in values) + ')', result
        if op == 'logical':
            operator, left, right = args
            left_type, right_type = concrete(left), concrete(right)
            if self.preserve_signature and left_type != right_type:
                raise Unproven('short_circuit_operand_types')
            kind = expected or (
                left_type if left_type and left_type == right_type else self.unknown(node, 'selectedValue')
            )
            a, at = self.value(left, kind)
            b, bt = self.value(right, kind)
            if at != bt:
                raise Unproven('short_circuit_operand_types')
            if at == 'bool':
                return f'({a} {operator} {b})', 'bool'
            truth = self.port('isTruthy', delegate([at], 'bool'), f'x => {self.adapter}.Truth(x)')
            choose = 'And' if operator == '&&' else 'Or'
            return f'global::{self.selection_namespace}.OperandSelection.{choose}({a}, {truth}, () => {b})', at
        if op == 'choose':
            expression = self.predicate(args[0])
            left_type, right_type = concrete(args[1]), concrete(args[2])
            if self.preserve_signature and left_type != right_type:
                raise Unproven('conditional_operand_types')
            kind = expected or (
                left_type if left_type and left_type == right_type else self.unknown(node, 'choice')
            )
            left, lt = self.value(args[1], kind)
            right, rt = self.value(args[2], kind)
            if lt != rt:
                raise Unproven('conditional_operand_types')
            return f'({expression} ? {left} : {right})', lt
        raise Unproven('operand_valued_short_circuit')

    def statements(self, steps, indent):
        outer = self.locals.copy()
        lines = []
        for op, *args in steps:
            if op == 'if':
                lines += [indent + 'if (' + self.predicate(args[0]) + ')', indent + '{']
                lines += self.statements(args[1], indent + '    ') + [indent + '}']
                if args[2]:
                    lines += (
                        [indent + 'else', indent + '{'] + self.statements(args[2], indent + '    ') + [indent + '}']
                    )
            elif op == 'local':
                key, value = args
                expr, kind = self.value(value)
                name = unique('local' + identifier(key), ('local', key), self.names)
                if key in self.flow.get('mutable', []):
                    target = self.unknown(['local', key], key + 'Value')
                    expr = self.convert(expr, kind, target)
                    kind = target
                self.locals[key] = (name, kind)
                lines.append(indent + f'var {name} = {expr};')
            elif op == 'write':
                obj, key, value = args
                self.leaves.add(('write', key, obj[0] == 'self'))
                base, bt = self.value(obj)
                expression, vt = self.value(value)
                strict = 'true' if self.flow.get('strict') else 'false'
                setter = self.port(
                    'set' + identifier(key),
                    delegate([bt, vt], 'void'),
                    f'(x, v) => {self.adapter}.SetNamed(x, {cs_literal(key)}, v, {strict})',
                )
                lines.append(indent + f'{setter}({base}, {expression});')
            elif op == 'assignLocal':
                expr, _ = self.value(args[0])
                lines.append(indent + expr[1:-1] + ';')
            elif op == 'effect':
                lines.append(indent + self.value(args[0], 'void')[0] + ';')
            elif op == 'return':
                expression, kind = self.value(args[0], self.result)
                if kind != self.result:
                    raise Unproven('return_type')
                lines.append(indent + 'return ' + expression + ';')
            else:
                lines.append(
                    indent
                    + (
                        'return;'
                        if self.result == 'void'
                        else 'return ' + self.value(['undefined'], self.result)[0] + ';'
                    )
                )
        self.locals = outer
        return lines

    def emit(self, method, bindings):
        body = []
        for arg in self.flow['params']:
            if arg in self.flow.get('mutable', []):
                expr, kind = self.value(['name', arg])
                name = unique('local' + identifier(arg), ('mutable_argument', arg), self.names)
                self.locals[arg] = (name, kind)
                body.append('            var ' + name + ' = ' + expr + ';')
        body.extend(self.statements(self.flow['steps'], '            '))
        if self.fallthrough and self.result != 'void':
            body.append('            return ' + self.value(['undefined'], self.result)[0] + ';')
        types = list(self.type_names)
        generic = '<' + ', '.join(types) + '>' if types else ''
        params = ',\n            '.join(signature + ' ' + name for name, signature, _ in self.ports.values())
        source = f'        public static {self.result} {method}{generic}(\n            {params})\n        {{\n'
        source += '\n'.join(body) + '\n        }'
        args = ', '.join(
            bindings.argument(name, signature, bridge, self.type_names)
            for name, signature, bridge in self.ports.values()
        )
        specialized = '<' + ', '.join('object' for _ in types) + '>' if types else ''
        return source, method + specialized + '(' + args + ')'


class SourceBindings:
    """Share stateless late-bound operations without merging lexical captures or source function identities."""

    def __init__(self, namespace):
        self.namespace = namespace + '.Bindings'
        self.members = defaultdict(dict)
        self.names = defaultdict(dict)

    def argument(self, name, signature, bridge, types):
        # Capture readers must run in their original lexical scope. Receiver and argument
        # values are passed directly. The other ports are stateless and may share a delegate.
        if name.startswith('makeCallback') or '=>' not in bridge or bridge.startswith('() => (object)'):
            return bridge
        families = [
            ('read', 'MemberRead'),
            ('set', 'MemberWrite'),
            ('call', 'MethodCall'),
            ('bind', 'MethodBinding'),
            ('create', 'ValueFactory'),
            ('construct', 'ValueFactory'),
            ('as', 'Conversion'),
        ]
        family = next((family for prefix, family in families if name.startswith(prefix)), 'Operator')
        specialized = re.sub(r'\b[A-Za-z_]\w*\b', lambda m: 'object' if m[0] in types else m[0], signature)
        key = specialized, bridge
        members = self.members[family]
        if key not in members:
            members[key] = unique(identifier(name), key, self.names[family])
        return f'global::{self.namespace}.{family}OperationBindings.{members[key]}'

    def write(self, writes):
        for family, members in self.members.items():
            name = family + 'OperationBindings'
            path = MODULES.removesuffix('Generated/') + 'Callbacks/' + name + '.cs'
            declarations = [
                f'        internal static {signature} {symbol} => {bridge};'
                for (signature, bridge), symbol in members.items()
            ]
            writes[path] = (
                f'namespace {self.namespace}\n{{\n    internal static class {name}\n    {{\n'
                + '\n'.join(declarations)
                + '\n    }\n}\n'
            ).encode()


SHARED_ROLES = {
    'branch_effects_and_exits': 'Branches',
    'callee_capture_and_effects': 'Actions',
    'forwarded_call_result_and_receiver': 'Forwarders',
}


def shared_operations(row, registered):
    # The bytes establish the operation and its name even when the bundle stripped the owning type.
    verb = re.match(r'[a-z]+', row.get('name') or '')
    common = (
        'get',
        'set',
        'is',
        'has',
        'can',
        'on',
        'show',
        'hide',
        'add',
        'remove',
        'create',
        'update',
        'check',
        'open',
        'close',
        'load',
        'init',
        'refresh',
    )
    family = identifier(verb[0]) if verb and verb[0] in common else 'Other'
    role = 'Callbacks' if row['flow'].get('callbackLiteral') else SHARED_ROLES[row['contract']]
    name = 'Shared' + role + family
    while name in registered:
        name += 'Functions'
    return name, role


# Earlier exports assigned public names in source-site order for this expression grammar.
# Reserve their names first and retain published signatures when widening the grammar.
PUBLISHED_OPERANDS = frozenset(
    (
        'literal',
        'null',
        'self',
        'name',
        'read',
        'apply',
        'invoke',
        'compare',
        'not',
        'logical',
        'choose',
        'if',
        'write',
        'return',
        'exit',
        'local',
        'effect',
    )
)


def published_shape(node):
    if not isinstance(node, list) or not node:
        return True
    if isinstance(node[0], str) and node[0] not in PUBLISHED_OPERANDS:
        return False
    return all(published_shape(child) for child in node)


def operation_sites(writes, rows, details):
    for path in sorted(writes):
        if not path.startswith(MODULES) or not path.endswith('.cs'):
            continue
        text = writes[path].decode()
        if 'source-function:' not in text:
            continue
        stack = []
        for token in TOKEN.finditer(text):
            if token['marker']:
                detail = details.get(token['marker'], {})
                offset = detail.get('functionBytes', {}).get('start')
                if offset is None and token['marker'].startswith('function@'):
                    offset = int(token['marker'][9:])
                row = rows.get(offset)
                stack.append((token, row, detail) if row and row.get('flow') else None)
            elif token[0] == '{':
                stack.append(None)
            elif token[0] == '}':
                active = stack.pop()
                if not active:
                    continue
                opening, row, detail = active
                head = HEADER.search(opening[0])
                tail = TAIL.match(text, token.end())
                if not head or not tail:
                    continue
                yield path, text, opening, token, head, tail, row, detail


def leaf_rows(leaves):
    return [dict(kind=kind, member=member, receiver='this' if own else 'other')
            for kind, member, own in sorted(leaves, key=lambda leaf: (not leaf[2], leaf[1], leaf[0]))]


def lower(writes, rows, report, ranges, host, placement=None, emit=False):
    details = {r['methodId']: r for r in report.get('functions', []) if r.get('functionBytes')}
    starts = [r[0] for r in ranges]
    namespaces = {}
    selection_namespace = placement('OperandSelection', None) if placement else NAMESPACE
    registered = {identifier(entry[2]) for entry in ranges}
    modules = defaultdict(list)
    bindings = SourceBindings(host['namespace'])
    names = defaultdict(dict)
    mapped = {}
    published = {
        offset
        for offset, row in rows.items()
        if row.get('flow') and not row['flow'].get('callbackLiteral') and published_shape(row['flow']['steps'])
    }

    def order(site):
        row = site[-2]
        if row['flow'].get('closures'):
            return (3, row['end'] - row['start'])
        if row['flow'].get('callbackLiteral'):
            return (2, 0)
        return (int(row['start'] not in published), 0)

    sites = sorted(operation_sites(writes, rows, details), key=order)
    plain_locals = direct_locals(sites)
    edits = defaultdict(list)
    for path, text, opening, token, head, tail, row, detail in sites:
        index = bisect_right(starts, row['start']) - 1
        if index >= 0 and row['end'] <= ranges[index][1]:
            group = identifier(ranges[index][2])
            shared = None
        else:
            group, shared = shared_operations(row, registered)
        raw_body = text[opening.end() : token.start()]
        factories = {}
        contained = []
        if row['flow'].get('closures'):
            # Inner functions are processed first. Keep their real, compiled call when
            # substituting the surrounding operation; no new dispatcher is introduced.
            contained = [e for e in edits[path] if opening.end() <= e[0] < token.start()]
            for a, b, replacement in sorted(contained, reverse=True):
                raw_body = raw_body[: a - opening.end()] + replacement + raw_body[b - opening.end() :]
            try:
                factories = bind_factories(raw_body, row, rows, details)
            except Unproven as error:
                row['flowGap'] = str(error)
                continue
        name = unique(identifier(row['name'] or row['role']) + 'Operation', row['start'], names[group])
        # Strip literals/comments from the lexical witness; don't accept a matching name in a literal.
        body = re.sub(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*', ' ', raw_body)
        for preserve in (True, False) if row['start'] in published else (False,):
            try:
                method = Method(
                    row,
                    detail,
                    body,
                    host['valueAdapter'],
                    selection_namespace,
                    preserve,
                    factories,
                    plain_locals.get(row['start'], {}),
                )
                source, call = method.emit(name, bindings)
                break
            except Unproven as error:
                reason = str(error)
        else:
            row['flowGap'] = reason
            continue
        if group not in namespaces:
            namespaces[group] = placement(group + 'Operations', shared) if placement else NAMESPACE
        namespace = namespaces[group]
        target = f'global::{namespace}.{group}Operations.' + call
        if method.result == 'void':
            target = '{ ' + target + '; return ' + host['valueAdapter'] + '.Undefined; }'
        replacement = f'((dynamic){head[1]}.FromNative({head[2]}, (receiver, arguments) => {target}, {tail[1]}))'
        if contained:
            edits[path] = [e for e in edits[path] if e not in contained]
        if factories:
            row['nativeClosures'] = [
                dict(
                    sourceStart=k,
                    delivery=row['flow']['closureUses'][str(k)],
                    capturedLocals=sorted(set(caps.values())),
                    readerOrder=list(caps.values()),
                    localDeclarations={
                        name: row['flow']['closureOwnerBindings'][name] for name in sorted(set(caps.values()))
                    },
                )
                for k, (_, caps) in factories.items()
            ]
        edits[path].append((opening.start() + head.start(), tail.end(), replacement))
        if row['start'] not in mapped:
            modules[group].append(source)
            mapped[row['start']] = (group, name)
        if shared:
            row['sharedOperationRole'] = shared
        # Closure binding reads operationMethod of inner rows, so the identity stays during lowering.
        row.update(
            operationType=group + 'Operations',
            operationMethod=name,
            operationReturn=method.result,
            operationNamespace=namespace,
            operationLeaves=leaf_rows(method.leaves),
            operationSignature=dict(
                typeParameters=len(method.type_names),
                delegateParameters=sum(sig.startswith('System.') for _, sig, _ in method.ports.values()),
                parameters=len(method.ports),
            ),
        )
        row.setdefault('operationCallers', []).append(path)
    if not emit:
        # The analysis is complete; leave the host code and the Unity layers untouched.
        for row in rows.values():
            if 'operationMethod' in row:
                row['operationPreview'] = dict(
                    type=row.pop('operationType'),
                    method=row.pop('operationMethod'),
                    returns=row.pop('operationReturn'),
                    emission=EMISSION_WITHHELD,
                )
                row.pop('operationNamespace', None)
                row.pop('operationCallers', None)
                row.pop('sharedOperationRole', None)
        return
    for row in rows.values():
        if 'operationMethod' in row:
            row['operationEmission'] = EMISSION_SOURCE_PACKAGE
    for path, replacements in edits.items():
        text = writes[path].decode()
        pieces = []
        end = 0
        for a, b, value in sorted(replacements):
            if a < end:
                raise ValueError('Overlapping source operations')
            pieces.extend([text[end:a], value])
            end = b
        writes[path] = (''.join(pieces) + text[end:]).encode()
    if modules:
        bindings.write(writes)
        for group, methods in modules.items():
            writes[ROOT + group + 'Operations.cs'] = (
                f'namespace {namespaces[group]}\n{{\n    public static class {group}Operations\n    {{\n'
                + '\n\n'.join(methods)
                + '\n    }\n}\n'
            ).encode()
        if any('OperandSelection.' in method for methods in modules.values() for method in methods):
            writes[ROOT + 'OperandSelection.cs'] = (
                f'namespace {selection_namespace}\n'
                + """{
    internal static class OperandSelection
    {
        public static T And<T>(T left, System.Func<T, bool> truth, System.Func<T> right) => truth(left) ? right() : left;
        public static T Or<T>(T left, System.Func<T, bool> truth, System.Func<T> right) => truth(left) ? left : right();
    }
}
"""
            ).encode()
        writes[ROOT + NAMESPACE + '.asmdef'] = encoded(dict(name=NAMESPACE, noEngineReferences=True))
        import json

        asm = MODULES.removesuffix('Generated/') + 'GreaRecovery.SourcePackage.asmdef'
        spec = json.loads(writes[asm])
        spec['references'] = list(dict.fromkeys([*spec.get('references', []), NAMESPACE]))
        writes[asm] = encoded(spec)
