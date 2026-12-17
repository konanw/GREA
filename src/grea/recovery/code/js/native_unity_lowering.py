"""Lower Creator 3.x script classes to typed MonoBehaviour C#, one method at a time, by rule.

The input is a class shape from ``sources/creator3-classes.cjs`` (ESTree method bodies) and the package's
``ClassIndex``. Every expression either gets a proven C# type or raises a ``Hole`` naming why it could not:

- field types come from the ``@property`` type, the serialized prefab references (``prefab_field_types``),
  the initializer, and the values the class's own methods assign;
- parameter types come from the class's own call sites and from how the body uses them;
- engine API calls follow a fixed table (``ENGINE_TYPES``, ``NODE_MEMBERS`` ...) onto UnityEngine/UGUI/TMP;
- configuration reads (``getConfig(name, sheet)``) become typed rows (``native_config_records``);
- a member of another module's export is a *contract*: its C# signature is taken from the use site when the
  use site fixes every type, and the method is marked as depending on it.

``lower_class`` returns the C# text and one record per method with its status:

- ``native``: no hole (it may still name contracts, listed with the method);
- ``agent``: holes an Agent can close with local knowledge (untyped payloads, unmapped APIs, records);
- ``manual``: constructs with no rule-based equivalent (dynamic dispatch, ``arguments``, generators...).

A method's C# is emitted only when it is native; the others keep their signature and a body that throws,
so the generated class compiles and an Agent finishes one method at a time. The compile step
(``native_unity_compile``) downgrades a native method whose body does not compile.
"""
import json
import re

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
CS_KEYWORDS = {'abstract', 'as', 'base', 'bool', 'break', 'byte', 'case', 'catch', 'char', 'checked', 'class', 'const',
               'continue', 'decimal', 'default', 'delegate', 'do', 'double', 'else', 'enum', 'event', 'explicit',
               'extern', 'false', 'finally', 'fixed', 'float', 'for', 'foreach', 'goto', 'if', 'implicit', 'in', 'int',
               'interface', 'internal', 'is', 'lock', 'long', 'namespace', 'new', 'null', 'object', 'operator', 'out',
               'override', 'params', 'private', 'protected', 'public', 'readonly', 'ref', 'return', 'sbyte', 'sealed',
               'short', 'sizeof', 'stackalloc', 'static', 'string', 'struct', 'switch', 'this', 'throw', 'true', 'try',
               'typeof', 'uint', 'ulong', 'unchecked', 'unsafe', 'ushort', 'using', 'virtual', 'void', 'volatile',
               'while'}

# Engine export -> C# type.
ENGINE_TYPES = {'Node': 'GameObject', 'Sprite': 'Image', 'Label': 'TMP_Text', 'RichText': 'TMP_Text',
                'UITransform': 'RectTransform', 'ScrollView': 'ScrollRect', 'UIOpacity': 'CanvasGroup',
                'Layout': 'LayoutGroup', 'Vec3': 'Vector3', 'Vec2': 'Vector2', 'SpriteFrame': 'Sprite',
                'Color': 'Color', 'Button': 'Button', 'Toggle': 'Toggle', 'Component': 'MonoBehaviour',
                'Prefab': 'GameObject', 'SpriteAtlas': 'SpriteAtlas', 'EditBox': 'TMP_InputField',
                'ProgressBar': 'NativeProgressBar', 'Slider': 'NativeSlider', 'Widget': 'RectTransform', 'Mask': 'RectMask2D'}
COMPONENT_TYPES = {'Image', 'TMP_Text', 'RectTransform', 'ScrollRect', 'CanvasGroup', 'LayoutGroup', 'Button',
                   'Toggle', 'TMP_InputField', 'NativeProgressBar', 'NativeSlider', 'RectMask2D', 'MonoBehaviour'}
LIFECYCLE = {'onLoad': 'Awake', 'start': 'Start', 'onEnable': 'OnEnable', 'onDisable': 'OnDisable',
             'onDestroy': 'OnDestroy', 'update': 'Update', 'lateUpdate': 'LateUpdate'}
NUMBERS = ('int', 'long', 'float', 'double')
# JS constructs with no rule-based C# equivalent.
MANUAL = {'arguments': 'variadic arguments', 'apply': 'Function.prototype.apply', 'call': 'Function.prototype.call',
          'delete': 'property deletion', 'prototype': 'prototype access', 'eval': 'eval'}


class Hole(Exception):
    def __init__(self, kind, detail):
        super().__init__(kind + ': ' + detail)
        self.kind, self.detail = kind, detail


MANUAL_KINDS = {'manual-construct', 'dynamic-dispatch', 'generator'}


def nullable(t):
    return t and (t.endswith('?') or t not in NUMBERS + ('bool',) and not t.startswith('Vector') and t != 'Color')


def number(t):
    return t in NUMBERS or (t or '').rstrip('?') in NUMBERS


def wider(a, b):
    order = {'int': 0, 'long': 1, 'float': 2, 'double': 3}
    return a if order.get(a, -1) >= order.get(b, -1) else b


def csharp_name(name):
    return '@' + name if name in CS_KEYWORDS else name


class Scope:
    def __init__(self, parent=None):
        self.parent, self.names = parent, {}

    def get(self, name):
        scope = self
        while scope:
            if name in scope.names:
                return scope.names[name]
            scope = scope.parent
        return None

    def declare(self, name, t):
        self.names[name] = t


class ClassLowering:
    """Lowering state for one class: its fields, method signatures, contracts and config rows."""

    def __init__(self, index, module, cls, *, field_evidence=None, configs=None, type_names=None):
        self.index, self.module, self.cls = index, module, cls
        self.name = index.type_name(cls) or cls['local']
        self.type_names = type_names or {}
        self.root = index.root_base(module, cls)
        self.configs = configs or {}
        self.field_evidence = field_evidence or {}
        self.fields, self.field_sources = {}, {}
        self.contracts = {}
        self.config_rows = {}
        self.methods = {m['name']: m for m in cls['methods'] if m['kind'] == 'method'}
        self.accessors = {m['name']: m for m in cls['methods'] if m['kind'] == 'set'}
        self.accessors.update({m['name']: m for m in cls['methods'] if m['kind'] == 'get'})
        self.getters = {m['name']: m for m in cls['methods'] if m['kind'] == 'get'}
        self.setters = {m['name']: m for m in cls['methods'] if m['kind'] == 'set'}
        self.signatures = {}
        self._base = None
        self.inherited = {}
        self.constants_used = set()
        self.inherited_methods = {}
        self.overridden = {}
        self.base_type = self._base_type()
        self._type_fields()

    # ------------------------------------------------------------------ types of names

    def _base_type(self):
        base = self.index.base(self.module, self.cls)
        if base is None:
            return None
        kind, value = base
        if kind == 'engine':
            return ENGINE_TYPES.get(value, 'MonoBehaviour' if value == 'Component' else None)
        if kind == 'module':
            return self.index.type_name(value[1])
        return None

    def import_type(self, local):
        """Type named by an imported local: engine type or another module's generated class."""
        found = self.index.imported(self.module, local)
        if not found:
            return None
        kind, value = found
        if kind == 'engine':
            return ENGINE_TYPES.get(value)
        if kind == 'module':
            return self.index.type_name(value[1])
        return None

    def _type_fields(self):
        for field in self.cls['fields']:
            name = field['name']
            t, source = None, None
            for decorator in field.get('decorators') or []:
                option = (decorator.get('options') or {}).get('type') or {}
                if option.get('identifier'):
                    t = self.import_type(option['identifier'].split('.')[-1]) if '.' not in option['identifier'] else None
                    source = 'property-type' if t else None
            evidence = self.field_evidence.get(name)
            if evidence:
                if t and evidence != t:
                    self.field_sources[name] = 'conflict:' + t + '/' + evidence
                t, source = evidence, source and source + '+prefab' or 'prefab'
            if not t and field.get('initializer') is not None:
                try:
                    t = self.literal_type(field['initializer'])
                    source = 'initializer' if t else None
                except Hole:
                    t = None
            self.fields[name] = t
            self.field_sources.setdefault(name, source)

    def literal_type(self, node):
        if node is None:
            return None
        if node['type'] == 'Literal':
            v = node.get('value')
            if v is None:
                return None
            if isinstance(v, bool):
                return 'bool'
            if isinstance(v, (int, float)):
                return 'int' if float(v).is_integer() and abs(v) < 2**31 else 'double'
            if isinstance(v, str):
                return 'string'
        if node['type'] == 'UnaryExpression' and node['operator'] == '!' and node['argument']['type'] == 'Literal':
            return 'bool'
        if node['type'] == 'UnaryExpression' and node['operator'] == '-' and node['argument']['type'] == 'Literal':
            return self.literal_type(node['argument'])
        if node['type'] == 'UnaryExpression' and node['operator'] == 'void':
            return None
        if node['type'] == 'ObjectExpression' and not node['properties']:
            raise Hole('untyped-record', 'empty object literal used as a map')
        if node['type'] == 'NewExpression' and node['callee'].get('name') == 'Map':
            raise Hole('untyped-collection', 'Map without element types')
        if node['type'] == 'ArrayExpression' and not node['elements']:
            raise Hole('untyped-collection', 'empty array without element type')
        return None

    def infer_field_writes(self):
        """Fill untyped fields from values the class's own methods assign (``this.f = expr``)."""
        for _ in range(3):
            changed = False
            for method in list(self.methods.values()) + list(self.accessors.values()):
                writer = MethodLowering(self, method, probe=True)
                try:
                    writer.lower()
                except Hole:
                    pass
                for name, t in writer.field_writes.items():
                    if name in self.fields and not self.fields[name] and t:
                        self.fields[name] = t
                        self.field_sources[name] = 'assignment'
                        changed = True
            self._hints = None
            self.signatures = {}
            if not changed:
                break

    def param_hints(self):
        """Parameter types the class proves without lowering: its own call sites and engine-API use."""
        if getattr(self, '_hints', None) is not None:
            return self._hints
        self._hints = hints = {}
        def literal(node):
            try:
                return self.literal_type(node)
            except Hole:
                return None
        def argument_type(node):
            if node['type'] == 'MemberExpression' and node['object']['type'] == 'ThisExpression' and not node['computed']:
                return self.fields.get(node['property']['name'])
            return literal(node)
        def visit(node, fn):
            if isinstance(node, dict):
                if fn(node) is False:
                    return
                for value in node.values():
                    visit(value, fn)
            elif isinstance(node, list):
                for value in node:
                    visit(value, fn)
        seen = {}
        def call_sites(node):
            callee = node.get('callee') if node.get('type') == 'CallExpression' else None
            if callee and callee['type'] == 'MemberExpression' and callee['object']['type'] == 'ThisExpression' \
                    and not callee['computed'] and callee['property']['name'] in self.methods:
                target = self.methods[callee['property']['name']]
                for index, arg in enumerate(node['arguments']):
                    if index < len(target['params']):
                        seen.setdefault((target['name'], target['params'][index]['name']), set()).add(argument_type(arg))
        for method in self.cls['methods']:
            visit(method['body'], call_sites)
        for (method, param), types in seen.items():
            if len(types) == 1 and None not in types:
                hints.setdefault(method, {})[param] = types.pop()
            elif types and None not in types and all(number(t) for t in types):
                out = 'int'
                for t in types:
                    out = wider(out, t)
                hints.setdefault(method, {})[param] = out
        node_api = {'getChildByPath', 'getChildByName', 'getComponent', 'addComponent', 'getComponentInChildren',
                    'setPosition', 'addChild', 'setSiblingIndex', 'setWorldPosition'}
        for method in self.methods.values():
            names = {p.get('name') for p in method['params']}
            def usage(node):
                if node.get('type') == 'CallExpression' and node['callee']['type'] == 'MemberExpression' \
                        and node['callee']['object']['type'] == 'Identifier' and not node['callee']['computed'] \
                        and node['callee']['object']['name'] in names and node['callee']['property']['name'] in node_api:
                    hints.setdefault(method['name'], {}).setdefault(node['callee']['object']['name'], 'GameObject')
            visit(method['body'], usage)
        return hints

    def member_type(self, name):
        """Type of ``this.name``: own field, own getter, or a base member (a contract)."""
        if name in self.fields:
            if self.fields[name]:
                return self.fields[name]
            raise Hole('untyped-field', name)
        if name in self.getters:
            sig = self.signature(self.getters[name])
            if sig['returns']:
                return sig['returns']
            raise Hole('untyped-field', name + ' (getter)')
        base = self.base_lowering()
        if base is not None:
            t = base.member_type(name)
            self.inherited[name] = t
            return t
        raise Hole('base-member', name)

    def base_lowering(self):
        """Lowering of the base class from another module of the package, shared through the index."""
        if self._base is not None:
            return self._base or None
        found = self.index.base(self.module, self.cls)
        self._base = False
        if found and found[0] == 'module':
            cache = self.index.__dict__.setdefault('_lowerings', {})
            module, cls = found[1]
            key = (module['file'], cls['start'])
            if key not in cache:
                cache[key] = False
                lowering = ClassLowering(self.index, module, cls, configs=self.configs, type_names=self.type_names)
                lowering.infer_field_writes()
                cache[key] = lowering
            self._base = cache[key] or False
        return self._base or None

    def base_method(self, name):
        base = self.base_lowering()
        while base is not None:
            if name in base.methods:
                return base, base.methods[name]
            base = base.base_lowering()
        return None, None

    def signature(self, method):
        key = method['kind'] + ':' + method['name']
        if key in self.signatures:
            return self.signatures[key]
        sig = dict(params=[None] * len(method['params']), returns=None, pending=True)
        self.signatures[key] = sig
        probe = MethodLowering(self, method, probe=True)
        complete = True
        try:
            probe.lower()
        except Hole:
            complete = False
        sig['params'] = [probe.param_types.get(p.get('name')) for p in method['params']]
        sig['returns'] = probe.return_type if complete or not returns_value(method['body']) else None
        sig['pending'] = False
        return sig

    def overrides(self, name, kind):
        """Whether a base class of the package declares the same member (the C# member must override it)."""
        base = self.base_lowering()
        while base is not None:
            if name in base.methods and kind == 'method' or name in base.getters and kind in ('get', 'set'):
                self.overridden[name] = kind
                return True
            base = base.base_lowering()
        return False

    def constant(self, node):
        """``Ns.A.B`` on an imported enum/namespace of literals -> (C# code, type), else None."""
        chain = []
        while node['type'] == 'MemberExpression' and not node['computed']:
            chain.insert(0, node['property']['name'])
            node = node['object']
        if node['type'] != 'Identifier' or node['name'] not in self.module['imports']:
            return None
        name = self.module['imports'][node['name']]['name']
        members = self.index.namespaces.get(name)
        if members is None:
            return None
        path = [name]
        for key in chain:
            item = (members or {}).get(key)
            if item is None:
                raise Hole('external-untyped', name + ' has no constant ' + '.'.join(chain))
            path.append(key)
            if 'literal' in item:
                if key is not chain[-1]:
                    return None
                value = item['literal']
                t = ('bool' if isinstance(value, bool) else 'int' if isinstance(value, int) and abs(value) < 2**31
                     else 'double' if isinstance(value, (int, float)) else 'string' if isinstance(value, str) else None)
                if t is None:
                    return None
                self.constants_used.add(name)
                return '.'.join(csharp_name(p) for p in path), t
            members = item.get('members')
        return None

    def contract(self, owner, member, params, returns, kind):
        key = owner + '.' + member
        found = self.contracts.setdefault(key, dict(owner=owner, member=member, params=params, returns=returns, kind=kind))
        if found['params'] != params or found['returns'] != returns:
            raise Hole('contract-conflict', key + ' is used with different types')
        return found


class MethodLowering:
    def __init__(self, owner, method, probe=False):
        self.owner, self.method, self.probe = owner, method, probe
        self.scope = Scope()
        self.param_types = {}
        self.field_writes = {}
        self.return_types = set()
        self.holes = []
        self.contracts = set()
        self.lines = []
        self.temp = 0
        self.locals_pending = {}
        hints = owner.param_hints().get(method['name'], {}) if method['kind'] == 'method' else {}
        if method['kind'] == 'set' and method['params'] and method['params'][0]['type'] == 'Identifier':
            try:
                hints = {method['params'][0]['name']: owner.member_type(method['name'])} if method['name'] in owner.getters else {}
            except Hole:
                hints = {}
        for p in method['params']:
            if p['type'] != 'Identifier':
                raise Hole('manual-construct', 'destructured parameter')
            self.scope.declare(p['name'], hints.get(p['name']))
            if hints.get(p['name']):
                self.param_types[p['name']] = hints[p['name']]

    @property
    def return_type(self):
        types = {t for t in self.return_types if t != 'void'}
        if not types:
            return 'void'
        if len(types) == 1:
            return types.pop()
        if types <= set(NUMBERS):
            out = 'int'
            for t in types:
                out = wider(out, t)
            return out
        return None

    def lower(self):
        body = self.method['body']
        depth = 4 if self.method['kind'] in ('get', 'set') else 3
        self.block(body['body'] if body['type'] == 'BlockStatement' else [dict(type='ReturnStatement', argument=body)], depth)
        return self.lines

    # ------------------------------------------------------------------ statements

    def emit(self, depth, text):
        self.lines.append('    ' * depth + text)

    def block(self, statements, depth):
        for s in statements:
            self.statement(s, depth)

    def statement(self, s, depth):
        t = s['type']
        if t == 'ExpressionStatement':
            return self.expression_statement(s['expression'], depth)
        if t == 'VariableDeclaration':
            for d in s['declarations']:
                if d['id']['type'] != 'Identifier':
                    raise Hole('manual-construct', 'destructuring declaration')
                name = d['id']['name']
                if d['init'] is None:
                    self.scope.declare(name, None)
                    self.locals_pending[name] = depth
                    continue
                code, typ = self.expr(d['init'])
                if typ is None or typ == 'null':
                    raise Hole('untyped-local', name)
                self.scope.declare(name, typ)
                self.emit(depth, f'{typ} {csharp_name(name)} = {code};')
            return
        if t == 'ReturnStatement':
            if s['argument'] is None:
                self.return_types.add('void')
                return self.emit(depth, 'return;')
            # `return void f()` / `return a(), b` come from minified statement sequences.
            arg = s['argument']
            if arg['type'] == 'UnaryExpression' and arg['operator'] == 'void':
                self.expression_statement(arg['argument'], depth)
                self.return_types.add('void')
                return self.emit(depth, 'return;')
            if arg['type'] == 'SequenceExpression':
                for e in arg['expressions'][:-1]:
                    self.expression_statement(e, depth)
                arg = arg['expressions'][-1]
            code, typ = self.expr(arg)
            if typ is None:
                raise Hole('untyped-return', 'return value')
            self.return_types.add(typ)
            return self.emit(depth, f'return {code};')
        if t == 'IfStatement':
            cond = self.condition(s['test'])
            self.emit(depth, f'if ({cond})')
            self.branch(s['consequent'], depth)
            if s.get('alternate'):
                self.emit(depth, 'else')
                self.branch(s['alternate'], depth)
            return
        if t == 'BlockStatement':
            self.emit(depth, '{')
            self.block(s['body'], depth + 1)
            return self.emit(depth, '}')
        if t == 'ForStatement':
            return self.for_statement(s, depth)
        if t == 'SwitchStatement':
            code, typ = self.expr(s['discriminant'])
            if typ not in ('int', 'string', 'long'):
                raise Hole('untyped-local', 'switch over ' + str(typ))
            self.emit(depth, f'switch ({code})')
            self.emit(depth, '{')
            for case in s['cases']:
                if case['test'] is None:
                    self.emit(depth + 1, 'default:')
                else:
                    label, label_type = self.expr(case['test'])
                    if label_type != typ and not (number(label_type) and number(typ)):
                        raise Hole('type-mismatch', 'switch label ' + str(label_type) + ' vs ' + typ)
                    self.emit(depth + 1, f'case {label}:')
                self.emit(depth + 1, '{')
                self.block(case['consequent'], depth + 2)
                if not case['consequent'] or case['consequent'][-1]['type'] not in ('BreakStatement', 'ReturnStatement', 'ThrowStatement', 'ContinueStatement'):
                    if case is not s['cases'][-1]:
                        raise Hole('manual-construct', 'switch fall-through')
                    self.emit(depth + 2, 'break;')
                self.emit(depth + 1, '}')
            return self.emit(depth, '}')
        if t == 'BreakStatement':
            return self.emit(depth, 'break;')
        if t == 'ContinueStatement':
            return self.emit(depth, 'continue;')
        if t == 'EmptyStatement':
            return
        if t == 'ThrowStatement':
            raise Hole('manual-construct', 'throw of a source value')
        if t == 'ForInStatement':
            raise Hole('untyped-collection', 'for-in over object keys')
        if t == 'WhileStatement':
            cond = self.condition(s['test'])
            self.emit(depth, f'while ({cond})')
            return self.branch(s['body'], depth)
        if t == 'FunctionDeclaration':
            raise Hole('manual-construct', 'nested function declaration')
        raise Hole('manual-construct', 'statement ' + t)

    def branch(self, s, depth):
        self.emit(depth, '{')
        if s['type'] == 'BlockStatement':
            self.block(s['body'], depth + 1)
        else:
            self.statement(s, depth + 1)
        self.emit(depth, '}')

    def expression_statement(self, e, depth):
        t = e['type']
        if t == 'SequenceExpression':
            for item in e['expressions']:
                self.expression_statement(item, depth)
            return
        if (t == 'LogicalExpression' and e['operator'] == '||' and e['right']['type'] == 'AssignmentExpression'
                and e['right']['operator'] == '=' and same_target(e['left'], e['right']['left'])):
            # Lazy initialization `x || (x = v)`: assign first so the probe learns the type of x.
            assign = self.assignment(e['right'])
            code, typ = self.expr(e['left'])
            self.emit(depth, f'if (!({truth(code, typ)}))')
            return self.emit(depth + 1, assign + ';')
        if t == 'LogicalExpression' and e['operator'] in ('&&', '||'):
            # `a && b()` / `a || b()` as statements are minified ifs.
            cond = self.condition(e['left'])
            self.emit(depth, f'if ({cond})' if e['operator'] == '&&' else f'if (!({cond}))')
            self.emit(depth, '{')
            self.expression_statement(e['right'], depth + 1)
            return self.emit(depth, '}')
        if t == 'ConditionalExpression':
            self.emit(depth, f'if ({self.condition(e["test"])})')
            self.emit(depth, '{')
            self.expression_statement(e['consequent'], depth + 1)
            self.emit(depth, '}')
            self.emit(depth, 'else')
            self.emit(depth, '{')
            self.expression_statement(e['alternate'], depth + 1)
            return self.emit(depth, '}')
        if t == 'UnaryExpression' and e['operator'] in ('void', '!'):
            return self.expression_statement(e['argument'], depth)
        if t == 'AssignmentExpression':
            return self.emit(depth, self.assignment(e) + ';')
        if t in ('CallExpression', 'UpdateExpression', 'NewExpression'):
            code, _ = self.expr(e, statement=True)
            return self.emit(depth, code + ';')
        if t in ('Identifier', 'MemberExpression', 'Literal'):
            self.expr(e)
            return
        raise Hole('manual-construct', 'expression statement ' + t)

    def for_statement(self, s, depth):
        init, test = s.get('init'), s.get('test')
        # Babel for-of: for (var a, f = createForOfIteratorHelperLoose(xs); !(a = f()).done;) { var v = a.value; ... }
        if (init and init['type'] == 'VariableDeclaration' and test and test['type'] == 'UnaryExpression'
                and test['argument']['type'] == 'MemberExpression' and test['argument']['property'].get('name') == 'done'):
            helper = next((d['init'] for d in init['declarations'] if d['init'] and d['init']['type'] == 'CallExpression'), None)
            if helper is None or len(helper['arguments']) != 1:
                raise Hole('manual-construct', 'iterator protocol loop')
            item = test['argument']['object']['left']['name'] if test['argument']['object']['type'] == 'AssignmentExpression' else None
            code, typ = self.expr(helper['arguments'][0])
            element = element_type(typ)
            if element is None:
                raise Hole('untyped-collection', 'for-of over ' + str(typ))
            body = s['body']['body'] if s['body']['type'] == 'BlockStatement' else [s['body']]
            var = self.next_temp('item')
            self.emit(depth, f'foreach (var {var} in {code})')
            self.emit(depth, '{')
            outer = self.scope
            self.scope = Scope(outer)
            self.scope.declare('__iter__' + str(item), element)
            self.iter_alias = getattr(self, 'iter_alias', {})
            self.iter_alias[item] = (var, element)
            self.block(body, depth + 1)
            self.scope = outer
            return self.emit(depth, '}')
        parts = []
        outer = self.scope
        self.scope = Scope(outer)
        if init:
            if init['type'] == 'VariableDeclaration':
                decls = []
                for d in init['declarations']:
                    code, typ = self.expr(d['init']) if d['init'] else (None, None)
                    if typ is None:
                        raise Hole('untyped-local', d['id'].get('name', '?'))
                    self.scope.declare(d['id']['name'], typ)
                    decls.append((typ, csharp_name(d['id']['name']), code))
                if len({d[0] for d in decls}) != 1:
                    raise Hole('manual-construct', 'for loop declares locals of several types')
                parts.append(decls[0][0] + ' ' + ', '.join(f'{n} = {c}' for _, n, c in decls))
            else:
                parts.append(self.expr(init, statement=True)[0])
        else:
            parts.append('')
        parts.append(self.condition(test) if test else '')
        parts.append(self.expr(s['update'], statement=True)[0] if s.get('update') else '')
        self.emit(depth, 'for (' + '; '.join(parts) + ')')
        self.branch(s['body'], depth)
        self.scope = outer

    def next_temp(self, prefix):
        self.temp += 1
        return f'{prefix}{self.temp}'

    # ------------------------------------------------------------------ expressions

    def condition(self, e):
        if e['type'] == 'LogicalExpression' and e['operator'] in ('&&', '||'):
            return f'({self.condition(e["left"])} {e["operator"]} {self.condition(e["right"])})'
        if e['type'] == 'UnaryExpression' and e['operator'] == '!' and e['argument']['type'] != 'Literal':
            return f'!({self.condition(e["argument"])})'
        code, typ = self.expr(e)
        return truth(code, typ)

    def assignment(self, e):
        op = e['operator']
        target = e['left']
        value, vtype = self.expr(e['right'])
        if target['type'] == 'MemberExpression' and target['object']['type'] == 'ThisExpression' and not target['computed']:
            name = target['property']['name']
            if name in self.owner.fields or name in self.owner.accessors:
                if op == '=':
                    self.field_writes.setdefault(name, vtype if vtype != 'null' else None)
                ftype = self.owner.fields.get(name) if name in self.owner.fields else self.owner.member_type(name)
                if ftype is None:
                    if self.probe:
                        return 'this.' + csharp_name(name) + ' = ' + value
                    raise Hole('untyped-field', name)
                check_assignable(ftype, vtype, name)
                if name in self.owner.setters and name not in self.owner.fields:
                    return f'this.{csharp_name(member_name(name))} {op} {value}'
                return f'this.{csharp_name(name)} {op} {value}'
        if target['type'] == 'Identifier':
            name = target['name']
            current = self.scope.get(name)
            if current is None and name in self.locals_pending:
                if vtype is None or vtype == 'null':
                    raise Hole('untyped-local', name)
                self.scope.declare(name, vtype)
                del self.locals_pending[name]
                return f'var {csharp_name(name)} = {value}'
            if current is None and self.is_param(name):
                self.note_param(name, vtype)
                current = vtype
            if current is None:
                raise Hole('untyped-local', name)
            check_assignable(current, vtype, name)
            return f'{csharp_name(name)} {op} {value}'
        setter = self.member_set(target, value, vtype)
        if op != '=':
            raise Hole('api-unmapped', 'compound assignment to an engine property')
        return setter

    def is_param(self, name):
        return any(p.get('name') == name for p in self.method['params'])

    def note_param(self, name, t):
        if t and t != 'null':
            known = self.param_types.get(name)
            if known and known != t:
                if number(known) and number(t):
                    t = wider(known, t)
                else:
                    raise Hole('untyped-param', name + ' used as ' + known + ' and ' + t)
            self.param_types[name] = t
            self.scope.declare(name, t)

    def identifier(self, name):
        if name == 'undefined':
            return 'null', 'null'
        if name in MANUAL:
            raise Hole('manual-construct', MANUAL[name])
        t = self.scope.get(name)
        if t is not None:
            return csharp_name(name), t
        if self.is_param(name):
            raise Hole('untyped-param', name)
        if name in getattr(self, 'iter_alias', {}):
            var, element = self.iter_alias[name]
            return var, '__iterator__:' + element
        if name in self.owner.module['imports']:
            raise Hole('external-symbol', self.owner.module['imports'][name]['name'])
        raise Hole('untyped-local', name)

    def expr(self, e, statement=False, expected=None):
        t = e['type']
        if t == 'Literal':
            v = e.get('value')
            if e.get('regex'):
                raise Hole('api-unmapped', 'regular expression literal')
            if v is None:
                return 'null', 'null'
            if isinstance(v, bool):
                return ('true' if v else 'false'), 'bool'
            if isinstance(v, (int, float)):
                if float(v).is_integer() and abs(v) < 2**31:
                    return str(int(v)), 'int'
                return repr(float(v)), 'double'
            return json.dumps(v, ensure_ascii=False), 'string'
        if t == 'Identifier':
            return self.identifier(e['name'])
        if t == 'ThisExpression':
            return 'this', self.owner.name
        if t == 'UnaryExpression':
            return self.unary(e)
        if t == 'BinaryExpression':
            return self.binary(e)
        if t == 'LogicalExpression':
            return self.logical(e)
        if t == 'ConditionalExpression':
            cond = self.condition(e['test'])
            a, at = self.expr(e['consequent'])
            b, bt = self.expr(e['alternate'])
            typ = unify(at, bt)
            if typ is None:
                raise Hole('type-mismatch', f'conditional of {at} and {bt}')
            return f'({cond} ? {a} : {b})', typ
        if t == 'AssignmentExpression':
            if not statement:
                raise Hole('manual-construct', 'assignment used as a value')
            return self.assignment(e), 'void'
        if t == 'UpdateExpression':
            code, typ = self.expr(e['argument'])
            if not number(typ):
                raise Hole('type-mismatch', 'increment of ' + str(typ))
            return (e['operator'] + code if e['prefix'] else code + e['operator']), typ
        if t == 'MemberExpression':
            return self.member_get(e)
        if t == 'CallExpression':
            return self.call(e, statement)
        if t == 'NewExpression':
            return self.new(e)
        if t == 'SequenceExpression':
            raise Hole('manual-construct', 'sequence used as a value')
        if t in ('FunctionExpression', 'ArrowFunctionExpression'):
            raise Hole('untyped-callback', 'function value without a delegate type')
        if t == 'ObjectExpression':
            raise Hole('untyped-record', 'object literal')
        if t == 'ArrayExpression':
            items = [self.expr(x) for x in e['elements']]
            types = {typ for _, typ in items}
            if len(types) != 1 or None in types:
                raise Hole('untyped-collection', 'array literal of ' + ','.join(sorted(map(str, types))))
            element = types.pop()
            return f'new List<{element}> {{ ' + ', '.join(c for c, _ in items) + ' }', f'List<{element}>'
        if t == 'TemplateLiteral':
            raise Hole('api-unmapped', 'template literal')
        raise Hole('manual-construct', 'expression ' + t)

    def unary(self, e):
        op = e['operator']
        arg = e['argument']
        if op == '!' and arg['type'] == 'Literal' and isinstance(arg.get('value'), (int, float)):
            return ('false' if arg['value'] else 'true'), 'bool'
        if op == 'void':
            return 'null', 'null'
        if op == 'typeof':
            raise Hole('manual-construct', 'typeof test on a union value')
        if op == 'delete':
            raise Hole('manual-construct', 'property deletion')
        code, typ = self.expr(arg)
        if op == '!':
            return '!(' + truth(code, typ) + ')', 'bool'
        if op == '-':
            if not number(typ):
                raise Hole('type-mismatch', 'negation of ' + str(typ))
            return '-' + code, typ
        if op == '+':
            if number(typ):
                return code, typ
            if typ == 'string':
                return f'double.Parse({code}, System.Globalization.CultureInfo.InvariantCulture)', 'double'
            raise Hole('type-mismatch', 'numeric coercion of ' + str(typ))
        raise Hole('manual-construct', 'unary ' + op)

    def binary(self, e):
        op = e['operator']
        a, at = self.expr(e['left'])
        b, bt = self.expr(e['right'])
        if op == 'in' or op == 'instanceof':
            raise Hole('manual-construct', op)
        if op == '+':
            if at == 'string' or bt == 'string':
                if at is None or bt is None:
                    raise Hole('type-mismatch', 'concatenation with an untyped value')
                return f'({a} + {b})', 'string'
            if number(at) and number(bt):
                return f'({a} + {b})', wider(at.rstrip('?'), bt.rstrip('?'))
            raise Hole('type-mismatch', f'{at} + {bt}')
        if op in ('-', '*', '%'):
            if number(at) and number(bt):
                return f'({a} {op} {b})', wider(at.rstrip('?'), bt.rstrip('?'))
            raise Hole('type-mismatch', f'{at} {op} {bt}')
        if op == '/':
            if number(at) and number(bt):
                # JS division is never integral.
                return f'((double){a} / {b})', 'double'
            raise Hole('type-mismatch', f'{at} / {bt}')
        if op in ('<', '>', '<=', '>='):
            if number(at) and number(bt):
                return f'({a} {op} {b})', 'bool'
            raise Hole('type-mismatch', f'{at} {op} {bt}')
        if op in ('==', '===', '!=', '!=='):
            cs = '==' if op in ('==', '===') else '!='
            if at == 'null' and bt == 'null':
                return ('true' if cs == '==' else 'false'), 'bool'
            if 'null' in (at, bt):
                other = bt if at == 'null' else at
                if other is None or not nullable(other):
                    raise Hole('type-mismatch', 'null test of ' + str(other))
                return f'({a} {cs} {b})', 'bool'
            if at == bt or (number(at) and number(bt)):
                if op in ('==', '!=') and at != bt:
                    raise Hole('type-mismatch', 'loose equality across types')
                return f'({a} {cs} {b})', 'bool'
            raise Hole('type-mismatch', f'{at} {op} {bt}')
        if op in ('&', '|', '^', '<<', '>>'):
            if at in ('int', 'long') and bt in ('int', 'long'):
                return f'({a} {op} {b})', wider(at, bt)
            raise Hole('type-mismatch', f'{at} {op} {bt}')
        raise Hole('manual-construct', 'binary ' + op)

    def logical(self, e):
        op = e['operator']
        a, at = self.expr(e['left'])
        b, bt = self.expr(e['right'])
        if at == 'bool' and bt == 'bool':
            return f'({a} {op} {b})', 'bool'
        if op == '||' and number(at) and number(bt):
            # JavaScript `x || y` takes y for 0, NaN and absent x.
            out = wider(at.rstrip('?'), bt.rstrip('?'))
            return f'GreaValues.Or({a}, {b})', out if not bt.endswith('?') else out + '?'
        if op == '||' and at == 'string' and bt == 'string':
            return f'GreaValues.Or({a}, {b})', 'string'
        if op == '||' and nullable(at) and at == bt and at not in ('string',):
            return f'({a} ?? {b})', at
        raise Hole('type-mismatch', f'value of {at} {op} {bt}')

    # ------------------------------------------------------------------ members

    def member_get(self, e):
        if e['computed']:
            obj, ot = self.expr(e['object'])
            key, kt = self.expr(e['property'])
            if ot and ot.startswith('List<') and kt == 'int':
                return f'{obj}[{key}]', element_type(ot)
            if ot and ot.startswith('Dictionary<'):
                k, v = dictionary_types(ot)
                if kt == k or (number(kt) and number(k)):
                    return f'{obj}.GetValueOrDefault({key})', v
            raise Hole('untyped-collection', f'indexing {ot} by {kt}')
        prop = e['property']['name']
        if prop in MANUAL and prop in ('prototype',):
            raise Hole('manual-construct', MANUAL[prop])
        if e['object']['type'] == 'ThisExpression':
            if prop == 'node':
                return 'gameObject', 'GameObject'
            if prop in self.owner.fields:
                return 'this.' + csharp_name(prop), self.owner.member_type(prop)
            if prop in self.owner.getters:
                return 'this.' + csharp_name(member_name(prop)), self.owner.member_type(prop)
            return 'this.' + csharp_name(prop), self.owner.member_type(prop)
        if e['object']['type'] == 'Identifier' and e['object']['name'] in getattr(self, 'iter_alias', {}) and prop == 'value':
            var, element = self.iter_alias[e['object']['name']]
            return var, element
        if e['object']['type'] == 'Identifier' and e['object']['name'] == 'Math':
            raise Hole('api-unmapped', 'Math.' + prop + ' as a value')
        constant = self.owner.constant(e)
        if constant:
            return constant
        obj, ot = self.expr(e['object'])
        return member_rule(obj, ot, prop, self)

    def member_set(self, target, value, vtype):
        if target['computed']:
            obj, ot = self.expr(target['object'])
            key, kt = self.expr(target['property'])
            if ot and ot.startswith('List<') and kt == 'int':
                check_assignable(element_type(ot), vtype, 'element')
                return f'{obj}[{key}] = {value}'
            raise Hole('untyped-collection', f'store into {ot}[{kt}]')
        prop = target['property']['name']
        obj, ot = self.expr(target['object'])
        return setter_rule(obj, ot, prop, value, vtype)

    def args(self, nodes):
        return [self.expr(a) for a in nodes]

    def call(self, e, statement=False):
        callee = e['callee']
        if callee['type'] == 'MemberExpression' and not callee['computed']:
            prop = callee['property']['name']
            if prop in ('apply', 'call') and callee['object']['type'] == 'MemberExpression':
                base = callee['object']
                if (base['object']['type'] == 'MemberExpression' and base['object']['property'].get('name') == 'prototype'
                        and prop == 'call' and e['arguments'] and e['arguments'][0]['type'] == 'ThisExpression'):
                    # Base.prototype.m.call(this, ...) is a base call.
                    method = base['property']['name']
                    args = self.args(e['arguments'][1:])
                    self.contract_call(self.owner.base_type or 'Base', method, args, 'void', 'base-method')
                    return f'base.{csharp_name(method)}(' + ', '.join(a for a, _ in args) + ')', 'void'
                raise Hole('dynamic-dispatch', 'Function.prototype.' + prop)
            if prop == 'bind':
                raise Hole('untyped-callback', 'bound method passed as a callback')
            if callee['object']['type'] == 'ThisExpression':
                return self.this_call(prop, e['arguments'])
            if callee['object']['type'] == 'Identifier' and callee['object']['name'] == 'Math':
                return math_call(prop, self.args(e['arguments']))
            if callee['object']['type'] == 'Identifier' and callee['object']['name'] in ('Object', 'Array', 'JSON', 'Number', 'String'):
                return builtin_static(callee['object']['name'], prop, self.args(e['arguments']))
            if callee['object']['type'] == 'MemberExpression' and self.owner.constant(callee['object']) is None:
                pass
            if callee['object']['type'] == 'Identifier' and callee['object']['name'] in self.owner.module['imports'] \
                    and self.scope.get(callee['object']['name']) is None:
                return self.external_member_call(callee['object']['name'], prop, e['arguments'], statement)
            obj, ot = self.expr(callee['object'])
            if prop in ('getComponent', 'addComponent', 'getComponentInChildren') and len(e['arguments']) == 1:
                return method_rule(obj, ot, prop, [], self, e['arguments'])
            if prop in ('values', 'keys') and not e['arguments'] and ot and ot.startswith('Dictionary<'):
                k, v = dictionary_types(ot)
                return (f'{obj}.{"Values" if prop == "values" else "Keys"}', f'List<{v if prop == "values" else k}>@view')
            return method_rule(obj, ot, prop, self.args(e['arguments']), self, e['arguments'])
        if callee['type'] == 'Identifier':
            name = callee['name']
            if name in ('Number', 'String', 'parseInt', 'parseFloat', 'Boolean', 'isNaN'):
                return coercion(name, self.args(e['arguments']))
            if name in self.owner.module['imports'] and self.scope.get(name) is None:
                return self.external_call(name, e['arguments'], statement)
            raise Hole('untyped-callback', 'call of a local function value ' + name)
        raise Hole('dynamic-dispatch', 'call of a computed function')

    def this_call(self, name, arg_nodes):
        args = self.args(arg_nodes)
        if name == 'getConfig' and len(args) == 2 and arg_nodes[0]['type'] == 'Literal' and arg_nodes[1]['type'] == 'Literal':
            return self.config_call(arg_nodes[0]['value'], arg_nodes[1]['value'])
        method = self.owner.methods.get(name)
        lowering = self.owner
        if method is None:
            if name in ('regMes', 'regNet', 'triggerMes', 'sendNet', 'scheduleOnce', 'schedule', 'unschedule'):
                raise Hole('dynamic-dispatch', 'message bus ' + name)
            lowering, method = self.owner.base_method(name)
            if method is None:
                raise Hole('base-member', name + '()')
        sig = lowering.signature(method) if method is not self.method else None
        if sig is None:
            raise Hole('manual-construct', 'recursive call ' + name)
        for index, (code, typ) in enumerate(args):
            param = method['params'][index]['name'] if index < len(method['params']) else None
            if param is None:
                raise Hole('manual-construct', 'extra argument to ' + name)
            expected = sig['params'][index]
            if expected is None:
                raise Hole('untyped-param', name + '.' + param)
            check_assignable(expected, typ, name + '.' + param)
        if len(args) < len(method['params']):
            omitted = sig['params'][len(args):]
            if any(t is None or not nullable(t) for t in omitted):
                raise Hole('untyped-param', 'omitted arguments to ' + name)
            args = args + [('null', t) for t in omitted]
        returns = sig['returns']
        if returns is None:
            raise Hole('untyped-return', name)
        if lowering is not self.owner:
            self.owner.inherited_methods[name] = (lowering.name, [t for _, t in args], returns)
        return f'{csharp_name(member_name(name))}(' + ', '.join(c for c, _ in args) + ')', returns

    def config_call(self, table, sheet):
        configs = self.owner.configs
        record = configs.get((table, str(sheet)))
        if record is None:
            raise Hole('untyped-data', f'configuration {table} sheet {sheet} has no exported table')
        if record.get('grouped'):
            raise Hole('untyped-data', f'configuration {table} sheet {sheet} is grouped by an outer key')
        self.owner.config_rows[(table, str(sheet))] = record
        cls = record['className']
        return (f'GameConfig.Sheet<{record["keyType"]}, {cls}>({json.dumps(table)}, {json.dumps(str(sheet))})',
                f'Dictionary<{record["keyType"]}, {cls}>')

    def external_call(self, local, arg_nodes, statement=False):
        imported = self.owner.module['imports'][local]['name']
        args = self.args(arg_nodes)
        if statement and args is not None and all(t not in (None, 'null') for _, t in args):
            # A call whose result is unused fixes its contract from the arguments alone.
            self.contract_call('ModuleFunctions', imported, args, 'void', 'module-function')
            return f'ModuleFunctions.{csharp_name(member_name(imported))}(' + ', '.join(c for c, _ in args) + ')', 'void'
        raise Hole('external-untyped', imported + '(' + ', '.join(str(t) for _, t in args) + ')')

    def external_member_call(self, local, member, arg_nodes, statement=False):
        imported = self.owner.module['imports'][local]['name']
        args = self.args(arg_nodes)
        if statement and all(t not in (None, 'null') for _, t in args) and self.owner.index.exports.get(imported):
            owner = self.owner.index.type_name(self.owner.index.exports[imported][0][1]) or imported
            self.contract_call(owner, member, args, 'void', 'static-method')
            return f'{owner}.{csharp_name(member_name(member))}(' + ', '.join(c for c, _ in args) + ')', 'void'
        raise Hole('external-untyped', imported + '.' + member + '(' + ', '.join(str(t) for _, t in args) + ')')

    def contract_call(self, owner, member, args, returns, kind):
        if any(t is None for _, t in args):
            raise Hole('external-untyped', owner + '.' + member)
        self.owner.contract(owner, member, [t for _, t in args], returns, kind)
        self.contracts.add(owner + '.' + member)

    def new(self, e):
        callee = e['callee']
        if callee['type'] == 'Identifier' and callee['name'] == 'Map':
            raise Hole('untyped-collection', 'Map without element types')
        if callee['type'] == 'Identifier' and callee['name'] in self.owner.module['imports']:
            t = self.owner.import_type(callee['name'])
            args = self.args(e['arguments'])
            if t in ('Vector3', 'Vector2') and all(number(a) for _, a in args):
                return f'new {t}(' + ', '.join(f'(float){c}' for c, _ in args) + ')', t
            raise Hole('external-untyped', 'new ' + str(t or self.owner.module['imports'][callee['name']]['name']))
        raise Hole('manual-construct', 'construction of a local value')


def returns_value(body):
    """Whether a function body (outside nested functions) returns a value."""
    found = []
    def visit(node, top):
        if isinstance(node, dict):
            if not top and node.get('type') in ('FunctionExpression', 'FunctionDeclaration', 'ArrowFunctionExpression'):
                return
            if node.get('type') == 'ReturnStatement' and node.get('argument') is not None:
                arg = node['argument']
                if not (arg.get('type') == 'UnaryExpression' and arg.get('operator') == 'void'):
                    found.append(node)
            for value in node.values():
                visit(value, False)
        elif isinstance(node, list):
            for value in node:
                visit(value, False)
    if body.get('type') != 'BlockStatement':
        return True
    visit(body, True)
    return bool(found)


def member_name(name):
    return name[0].upper() + name[1:] if name and name[0].islower() else name


def element_type(t):
    if t and t.endswith('@view'):
        t = t[:-len('@view')]
    if t and t.startswith('List<') and t.endswith('>'):
        return t[5:-1]
    if t and t.endswith('[]'):
        return t[:-2]
    if t and t.startswith('Dictionary<'):
        return 'KeyValuePair<' + t[len('Dictionary<'):-1] + '>'
    return None


def dictionary_types(t):
    inner = t[len('Dictionary<'):-1]
    depth, split = 0, None
    for i, ch in enumerate(inner):
        if ch == '<':
            depth += 1
        elif ch == '>':
            depth -= 1
        elif ch == ',' and depth == 0:
            split = i
            break
    return inner[:split].strip(), inner[split + 1:].strip()


def same_target(a, b):
    if a['type'] != b['type']:
        return False
    if a['type'] == 'Identifier':
        return a['name'] == b['name']
    if a['type'] == 'MemberExpression' and not a['computed'] and not b['computed']:
        return a['property']['name'] == b['property']['name'] and same_target(a['object'], b['object'])
    return a['type'] == 'ThisExpression'


def builtin_static(owner, name, args):
    types = [t for _, t in args]
    if owner == 'Array' and name == 'from' and len(args) == 1 and types[0] and (types[0].startswith('List<')):
        element = element_type(types[0])
        return f'{args[0][0]}.ToList()', f'List<{element}>'
    if owner == 'Object' and name in ('values', 'keys') and len(args) == 1 and types[0] and types[0].startswith('Dictionary<'):
        k, v = dictionary_types(types[0])
        if name == 'values':
            return f'{args[0][0]}.Values.ToList()', f'List<{v}>'
        # Object.keys gives strings whatever the key type.
        return f'{args[0][0]}.Keys.Select(k => k.ToString()).ToList()', 'List<string>'
    raise Hole('api-unmapped', owner + '.' + name)


def unify(a, b):
    if a == b:
        return a
    if number(a) and number(b):
        return wider(a.rstrip('?'), b.rstrip('?'))
    if a == 'null' and nullable(b):
        return b
    if b == 'null' and nullable(a):
        return a
    return None


def truth(code, typ):
    if typ == 'bool':
        return code
    if typ is None:
        raise Hole('untyped-local', 'truthiness of an untyped value')
    if typ == 'string':
        return f'!string.IsNullOrEmpty({code})'
    if typ.endswith('?') and number(typ):
        return f'({code} ?? 0) != 0'
    if number(typ):
        return f'{code} != 0'
    if typ == 'null':
        return 'false'
    if typ.startswith(('Vector', 'Color')):
        return 'true'
    return f'{code} != null'


def check_assignable(target, value, what):
    if value is None:
        raise Hole('untyped-local', 'value assigned to ' + what)
    if target == value or value == 'null' and nullable(target):
        return
    if number(target) and number(value):
        order = {'int': 0, 'long': 1, 'float': 2, 'double': 3}
        if order[target.rstrip('?')] >= order[value.rstrip('?')]:
            return
        raise Hole('type-mismatch', f'{value} narrowed into {target} ({what})')
    if target.rstrip('?') == value:
        return
    if target == 'MonoBehaviour' and value not in NUMBERS + ('bool', 'string'):
        return
    raise Hole('type-mismatch', f'{value} into {target} ({what})')


def coercion(name, args):
    if len(args) != 1:
        raise Hole('api-unmapped', name + ' with several arguments')
    code, typ = args[0]
    if name == 'String':
        if typ is None:
            raise Hole('untyped-local', 'String of an untyped value')
        return (code if typ == 'string' else f'{code}.ToString()'), 'string'
    if name in ('Number', 'parseFloat'):
        if number(typ):
            return code, typ.rstrip('?') if not typ.endswith('?') else typ
        if typ == 'string':
            return f'GreaValues.ToNumber({code})', 'double'
    if name == 'parseInt':
        if typ == 'string':
            return f'GreaValues.ParseInt({code})', 'int'
        if typ == 'int':
            return code, 'int'
    raise Hole('type-mismatch', f'{name} of {typ}')


def math_call(name, args):
    types = [t for _, t in args]
    if name in ('max', 'min') and args and all(number(t) for t in types):
        out = 'int'
        for t in types:
            out = wider(out, t.rstrip('?'))
        fn = 'Math.Max' if name == 'max' else 'Math.Min'
        code = args[0][0]
        for c, _ in args[1:]:
            code = f'{fn}({code}, {c})'
        return code, out
    if name in ('floor', 'ceil', 'round') and len(args) == 1 and number(types[0]):
        fn = {'floor': 'Math.Floor', 'ceil': 'Math.Ceiling', 'round': 'GreaValues.RoundHalfUp'}[name]
        if types[0] in ('int', 'long'):
            return args[0][0], types[0]
        return f'(int){fn}({args[0][0]})', 'int'
    if name == 'abs' and len(args) == 1 and number(types[0]):
        return f'Math.Abs({args[0][0]})', types[0]
    if name == 'random' and not args:
        return 'UnityEngine.Random.value', 'float'
    raise Hole('api-unmapped', 'Math.' + name)


# ---------------------------------------------------------------------- engine API rules

def is_component(t):
    return t in COMPONENT_TYPES


def member_rule(obj, ot, prop, lowering):
    if ot is None:
        raise Hole('untyped-local', 'member ' + prop + ' of an untyped value')
    if ot == 'GameObject':
        table = {'active': (f'{obj}.activeSelf', 'bool'), 'name': (f'{obj}.name', 'string'),
                 'isValid': (f'({obj} != null)', 'bool'), 'parent': (f'GreaNodes.Parent({obj})', 'GameObject'),
                 'position': (f'{obj}.transform.localPosition', 'Vector3'),
                 'worldPosition': (f'{obj}.transform.position', 'Vector3'),
                 'scale': (f'{obj}.transform.localScale', 'Vector3')}
        if prop in table:
            return table[prop]
        raise Hole('api-unmapped', 'Node.' + prop)
    if prop == 'node' and (is_component(ot) or lowering.owner.index.exports.get(ot) or ot == 'TMP_Text'):
        return f'{obj}.gameObject', 'GameObject'
    if prop == 'isValid' and nullable(ot):
        return f'({obj} != null)', 'bool'
    if ot in ('Vector3', 'Vector2') and prop in ('x', 'y', 'z'):
        return f'{obj}.{prop}', 'float'
    if ot == 'TMP_Text' or _derives(lowering, ot, 'TMP_Text'):
        table = {'string': (f'{obj}.text', 'string'), 'fontSize': (f'{obj}.fontSize', 'float'),
                 'color': (f'{obj}.color', 'Color')}
        if prop in table:
            return table[prop]
    if ot == 'Image' and prop == 'spriteFrame':
        return f'{obj}.sprite', 'Sprite'
    if ot == 'RectTransform':
        if prop == 'contentSize':
            return f'{obj}.rect.size', 'Vector2'
        if prop in ('width', 'height'):
            return f'{obj}.rect.{prop}', 'float'
    if ot == 'Vector2' and prop in ('width', 'height'):
        return f'{obj}.{"x" if prop == "width" else "y"}', 'float'
    if ot == 'ScrollRect' and prop == 'content':
        return f'{obj}.content', 'RectTransform'
    if ot == 'string' and prop == 'length':
        return f'{obj}.Length', 'int'
    if ot.startswith('List<') and prop == 'length':
        return f'{obj}.Count', 'int'
    if ot.startswith('Dictionary<') and prop == 'size':
        return f'{obj}.Count', 'int'
    record = record_member(obj, ot, prop, lowering)
    if record:
        return record
    raise Hole('api-unmapped', f'{ot}.{prop}')


def _derives(lowering, t, base):
    for module, cls in lowering.owner.index.exports.get(t, [])[:1]:
        root = lowering.owner.index.root_base(module, cls)
        return ENGINE_TYPES.get(root[3:]) == base if root.startswith('cc.') else False
    return False


def record_member(obj, ot, prop, lowering):
    for record in lowering.owner.config_rows.values():
        if record['className'] == ot:
            column = record['columns'].get(prop)
            if column is None:
                raise Hole('untyped-data', f'{ot} has no column {prop}')
            if column['decision'] == 'union':
                raise Hole('union-column', f'{ot}.{prop} holds ' + ','.join(column['kinds']))
            return f'{obj}.{column["member"]}', column['type']
    return None


def setter_rule(obj, ot, prop, value, vtype):
    if ot == 'GameObject':
        if prop == 'active':
            check_assignable('bool', vtype, 'active')
            return f'{obj}.SetActive({value})'
        if prop == 'name':
            check_assignable('string', vtype, 'name')
            return f'{obj}.name = {value}'
        if prop == 'scale' and vtype == 'Vector3':
            return f'{obj}.transform.localScale = {value}'
        raise Hole('api-unmapped', 'Node.' + prop + ' =')
    if prop == 'string' and ot not in ('string', None) and vtype == 'string':
        return f'{obj}.text = {value}'
    if prop == 'spriteFrame' and ot == 'Image' and vtype in ('Sprite', 'null'):
        return f'{obj}.sprite = {value}'
    if prop == 'opacity' and ot == 'CanvasGroup' and number(vtype):
        return f'{obj}.alpha = {value} / 255f'
    if ot == 'RectTransform' and prop in ('width', 'height') and number(vtype):
        axis = 'Horizontal' if prop == 'width' else 'Vertical'
        return f'{obj}.SetSizeWithCurrentAnchors(RectTransform.Axis.{axis}, (float){value})'
    raise Hole('api-unmapped', f'{ot}.{prop} =')


def method_rule(obj, ot, name, args, lowering, arg_nodes):
    types = [t for _, t in args]
    if ot is None:
        raise Hole('untyped-local', f'call {name} on an untyped value')
    if ot == 'GameObject':
        if name in ('getChildByPath', 'getChildByName') and types == ['string']:
            return f'GreaNodes.Child({obj}, {args[0][0]})', 'GameObject'
        if name in ('getComponent', 'addComponent', 'getComponentInChildren') and len(arg_nodes) == 1:
            t = component_argument(arg_nodes[0], lowering)
            method = {'getComponent': 'GetComponent', 'addComponent': 'AddComponent',
                      'getComponentInChildren': 'GetComponentInChildren'}[name]
            suffix = '(true)' if name == 'getComponentInChildren' else '()'
            return f'{obj}.{method}<{t}>{suffix}', t
        if name == 'setPosition' and len(args) in (2, 3) and all(number(t) for t in types):
            parts = ', '.join(f'(float){c}' for c, _ in args) + (', 0f' if len(args) == 2 else '')
            return f'{obj}.transform.localPosition = new Vector3({parts})', 'void'
        if name == 'setWorldPosition' and types == ['Vector3']:
            return f'{obj}.transform.position = {args[0][0]}', 'void'
        if name == 'addChild' and types == ['GameObject']:
            return f'{args[0][0]}.transform.SetParent({obj}.transform, false)', 'void'
        if name == 'setSiblingIndex' and types == ['int']:
            return f'{obj}.transform.SetSiblingIndex({args[0][0]})', 'void'
        if name == 'destroy' and not args:
            return f'UnityEngine.Object.Destroy({obj})', 'void'
        raise Hole('api-unmapped', 'Node.' + name + '(' + ','.join(map(str, types)) + ')')
    if ot == 'RectTransform':
        if name == 'setAnchorPoint' and types == ['Vector2']:
            return f'{obj}.pivot = {args[0][0]}', 'void'
    if ot == 'ScrollRect':
        if name == 'scrollToTop' and not args:
            return f'{obj}.verticalNormalizedPosition = 1f', 'void'
        if name == 'stopAutoScroll' and not args:
            return f'{obj}.StopMovement()', 'void'
    if ot == 'LayoutGroup' and name == 'updateLayout':
        return f'LayoutRebuilder.ForceRebuildLayoutImmediate((RectTransform){obj}.transform)', 'void'
    if ot == 'string':
        if name == 'split' and types == ['string']:
            return f'new List<string>({obj}.Split({args[0][0]}))', 'List<string>'
        if name == 'replace' and types == ['string', 'string'] and arg_nodes[0]['type'] == 'Literal':
            return f'GreaValues.ReplaceFirst({obj}, {args[0][0]}, {args[1][0]})', 'string'
        if name == 'toString' and not args:
            return obj, 'string'
    if number(ot) and name == 'toString' and not args:
        return f'{obj}.ToString()', 'string'
    if ot.startswith('List<'):
        element = element_type(ot)
        if name == 'push' and len(args) == 1:
            check_assignable(element, types[0], 'push')
            return f'{obj}.Add({args[0][0]})', 'void'
        if name in ('indexOf', 'includes') and len(args) == 1:
            check_assignable(element, types[0], name)
            return (f'{obj}.IndexOf({args[0][0]})', 'int') if name == 'indexOf' else (f'{obj}.Contains({args[0][0]})', 'bool')
    if ot.startswith('Dictionary<'):
        key, value = dictionary_types(ot)
        if name == 'get' and len(args) == 1:
            check_assignable(key, types[0], 'key')
            return f'{obj}.GetValueOrDefault({args[0][0]})', value
        if name == 'has' and len(args) == 1:
            return f'{obj}.ContainsKey({args[0][0]})', 'bool'
        if name == 'set' and len(args) == 2:
            check_assignable(key, types[0], 'key')
            check_assignable(value, types[1], 'value')
            return f'{obj}[{args[0][0]}] = {args[1][0]}', 'void'
        if name == 'clear' and not args:
            return f'{obj}.Clear()', 'void'
    other = lowering.owner.index.exports.get(ot)
    if other:
        raise Hole('external-untyped', f'{ot}.{name}()')
    raise Hole('api-unmapped', f'{ot}.{name}()')


def component_argument(node, lowering):
    if node['type'] != 'Identifier':
        raise Hole('api-unmapped', 'getComponent by a computed type')
    t = lowering.owner.import_type(node['name'])
    if t is None:
        raise Hole('external-untyped', 'component type ' + node['name'])
    if t == 'GameObject':
        raise Hole('type-mismatch', 'getComponent(Node)')
    return t


# ---------------------------------------------------------------------- classes

def classify(holes):
    if not holes:
        return 'native'
    return 'manual' if any(h.kind in MANUAL_KINDS for h in holes) else 'agent'


def lower_method(owner, method):
    """Translate one method; returns (record, csharp lines or None)."""
    lowering = MethodLowering(owner, method)
    holes = []
    lines = None
    try:
        lines = lowering.lower()
    except Hole as hole:
        holes.append(hole)
    if method.get('async') or method.get('generator'):
        holes.append(Hole('generator', 'async or generator method'))
    sig = owner.signature(method) if method['kind'] in ('method', 'get') else None
    params = [(p.get('name'), lowering.param_types.get(p.get('name'))) for p in method['params']]
    if any(t is None for _, t in params):
        holes.append(Hole('untyped-param', ','.join(n for n, t in params if t is None)))
    returns = 'void' if method['kind'] == 'set' else lowering.return_type
    if holes and returns == 'void' and returns_value(method['body']):
        returns = None
    if returns is None:
        holes.append(Hole('untyped-return', method['name']))
    status = classify(holes)
    record = dict(name=method['name'], kind=method['kind'], status=status, start=method.get('start'), end=method.get('end'),
                  sourceBytes=(method.get('end') or 0) - (method.get('start') or 0),
                  holes=[dict(kind=h.kind, detail=h.detail) for h in holes], contracts=sorted(lowering.contracts),
                  params=params, returns=returns)
    return record, (lines if status == 'native' else None)


def csharp_type(t):
    return t if t else 'object'


def lower_class(owner, downgraded=None):
    """C# text and per-method records for one class; ``downgraded`` maps method keys to compile holes."""
    downgraded = downgraded or {}
    owner.infer_field_writes()
    records, bodies = [], []
    for method in owner.cls['methods']:
        if method['kind'] not in ('method', 'get', 'set'):
            continue
        record, lines = lower_method(owner, method)
        key = method['kind'] + ':' + method['name']
        record['key'] = key
        if key in downgraded and record['status'] == 'native':
            record['status'] = 'agent'
            record['holes'].append(dict(kind='compile-error', detail=downgraded[key]))
            lines = None
        records.append(record)
        bodies.append((method, record, lines))
    base = owner.base_type or 'MonoBehaviour'
    if owner.root in ('cc.Node', 'none') and owner.base_type is None:
        base = None
    out = [f'    public partial class {owner.name}' + (f' : {base}' if base else ''), '    {']
    for field in owner.cls['fields']:
        t = owner.fields.get(field['name'])
        attr = '[SerializeField] ' if field['kind'] == 'decorated' else ''
        note = '' if t else ' // GREA: type unknown (' + (owner.field_sources.get(field['name']) or 'no evidence') + ')'
        out.append(f'        {attr}{csharp_type(t)} {csharp_name(field["name"])};{note}')
    def note(record):
        return f'        // {record["status"]}' + ('' if record['status'] == 'native' else ': ' + '; '.join(
            h['kind'] + ' ' + h['detail'] for h in record['holes'])[:300].replace('\n', ' '))
    def body(record, lines, depth):
        if lines is not None:
            return lines
        return ['    ' * depth + f'throw new System.NotImplementedException("GREA {record["status"]}: {record["name"]}");']
    emitted = set()
    for method, record, lines in bodies:
        name = method['name']
        overrides = owner.overrides(name, method['kind'])
        modifier = 'public override ' if overrides else ''
        if method['kind'] in ('get', 'set'):
            if name in emitted:
                continue
            emitted.add(name)
            pair = [(m, r, l) for m, r, l in bodies if m['name'] == name and m['kind'] in ('get', 'set')]
            getter = next(((r, l) for m, r, l in pair if m['kind'] == 'get'), None)
            setter = next(((m, r, l) for m, r, l in pair if m['kind'] == 'set'), None)
            prop_type = (getter and getter[0]['returns']) or (setter and setter[1]['params'] and setter[1]['params'][0][1])
            first = len(out)
            for r in [getter[0] if getter else None, setter[1] if setter else None]:
                if r:
                    out.append(note(r))
            out.append(f'        {modifier}{csharp_type(prop_type)} {csharp_name(member_name(name))}')
            out.append('        {')
            if getter:
                start_get = len(out)
                out.append('            get')
                out.append('            {')
                out.extend(body(getter[0], getter[1], 4))
                out.append('            }')
                getter[0]['lines'] = [start_get, len(out) - 1]
            if setter:
                m, r, l = setter
                param = r['params'][0][0] if r['params'] else 'value'
                start_set = len(out)
                out.append('            set')
                out.append('            {')
                if l is not None and param != 'value':
                    out.append(f'                var {csharp_name(param)} = value;')
                out.extend(body(r, l, 4))
                out.append('            }')
                r['lines'] = [start_set, len(out) - 1]
            out.append('        }')
            continue
        params = ', '.join(f'{csharp_type(t)} {csharp_name(n)}' for n, t in record['params'])
        returns = csharp_type(record['returns'])
        header = f'{modifier}{returns} {csharp_name(LIFECYCLE.get(name) or member_name(name))}({params})'
        out.append(note(record))
        first = len(out)
        out.append(f'        {header}')
        out.append('        {')
        out.extend(body(record, lines, 3))
        out.append('        }')
        record['lines'] = [first, len(out) - 1]
    out.append('    }')
    return '\n'.join(out), records
