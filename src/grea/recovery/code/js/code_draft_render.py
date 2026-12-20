"""Best-effort JavaScript AST to C# draft method renderer.

This is a syntax-oriented renderer, not a JavaScript runtime or a semantic
equivalence checker. It keeps supported neighboring statements when one node
cannot be expressed, and labels every local approximation or omission.
"""
from __future__ import annotations

import json
import hashlib
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from grea.recovery.code.js.code_draft_completion import completions, normal_completion, has_body_omission

MAX_NODES = 100_000
MAX_PACKAGE_NODES = 1_000_000
MAX_DEPTH = 192
MAX_RAW_COMMENT = 320

# A verified package factory can contain a whole physics or geometry library in one
# expression. Keep its lexical prepass and its emission under the same bounded budget.
_package_node_limit = ContextVar("creator_package_node_limit", default=None)


# Calls whose receiver the source proves an instance of a registered component class, keyed by the byte offset of
# the called member's name: {offset: {"uuid", "name"}}. Each renders as a marked InvokeMember, which the native
# lowering turns into a call on the component once its class has left the host.
_component_calls = ContextVar("creator_component_calls", default=None)


@contextmanager
def component_calls(calls):
    token = _component_calls.set(calls or None)
    try:
        yield
    finally:
        _component_calls.reset(token)


@contextmanager
def full_factory_budget():
    token = _package_node_limit.set(MAX_PACKAGE_NODES)
    try:
        yield
    finally:
        _package_node_limit.reset(token)


_CSHARP_KEYWORDS = set("""abstract as base bool break byte case catch char checked class const continue decimal default delegate do double dynamic else enum event explicit extern false finally fixed float for foreach goto if implicit in int interface internal is lock long namespace new null object operator out override params private protected public readonly ref return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof uint ulong unchecked unsafe ushort using virtual void volatile while var""".split())
_BINARY = {"===": "==", "!==": "!=", "==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">=", "+": "+", "-": "-", "*": "*", "/": "/", "%": "%", "|": "|", "&": "&", "^": "^", "<<": "<<", ">>": ">>", "in": "in", "instanceof": "is"}
# Operators whose operands have no proven CLR type use the shared value adapter.
_RUNTIME_BINARY = {'+': 'Add', '-': 'Subtract', '*': 'Multiply', '/': 'Divide', '%': 'Modulo',
                   '<': 'Less', '<=': 'LessOrEqual', '>': 'Greater', '>=': 'GreaterOrEqual'}
# String, number and boolean prototype methods: a CLR primitive has no dynamic
# member provider, so these calls dispatch through the source prototype chain.
_PRIMITIVE_METHODS = frozenset((
    'at charAt charCodeAt codePointAt concat endsWith includes indexOf lastIndexOf localeCompare match matchAll '
    'normalize padEnd padStart repeat replace replaceAll search slice split startsWith substr substring '
    'toLocaleLowerCase toLocaleUpperCase toLowerCase toUpperCase trim trimEnd trimLeft trimRight trimStart '
    'toString valueOf toFixed toPrecision toExponential toLocaleString hasOwnProperty').split())
_LOOP_STATEMENTS = ("ForStatement", "WhileStatement", "DoWhileStatement", "ForOfStatement", "ForInStatement")
_MATH = {"abs": "Abs", "acos": "Acos", "asin": "Asin", "atan": "Atan", "atan2": "Atan2", "ceil": "Ceiling", "cos": "Cos", "exp": "Exp", "floor": "Floor", "log": "Log", "max": "Max", "min": "Min", "pow": "Pow", "round": "Round", "sin": "Sin", "sqrt": "Sqrt", "tan": "Tan", "trunc": "Truncate"}


def leaves(statement):
    """How control can leave a statement early: 'return', 'jump' (a break or continue of something outside it)."""
    found = set()
    stack = [(statement, False, False, frozenset())]
    while stack:
        node, loop, breakable, labels = stack.pop()
        kind = node.get("type")
        if kind in ("FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression", "ClassDeclaration", "ClassExpression"):
            continue
        if kind == "ReturnStatement":
            found.add('return')
        elif kind in ("BreakStatement", "ContinueStatement"):
            label = (node.get("label") or {}).get("name")
            if label not in labels if label else not (loop or kind == "BreakStatement" and breakable):
                found.add('jump')
        elif kind in _LOOP_STATEMENTS:
            loop = breakable = True
        elif kind == "SwitchStatement":
            breakable = True
        elif kind == "LabeledStatement":
            labels = labels | {(node.get("label") or {}).get("name")}
        for key, value in node.items():
            if key.startswith("_draft"):
                continue
            stack.extend((child, loop, breakable, labels) for child in (value if isinstance(value, list) else [value]) if isinstance(child, dict))
    return found


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "_draftName"
    value = re.sub(r"[^A-Za-z0-9_]", "_", value)
    if not value or value[0].isdigit():
        value = "_" + value
    return "@" + value if value in _CSHARP_KEYWORDS else value


def _qualified_identifier(value: Any) -> str | None:
    """Accept a dotted symbol path, but never pass arbitrary C# source through."""
    if not isinstance(value, str) or not value or any(not part for part in value.split(".")):
        return None
    if not all(re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", part) for part in value.split(".")):
        return None
    return ".".join(_identifier(part) for part in value.split("."))


def _target_identifier(node: Any, fallback: Any = None) -> str:
    if isinstance(node, dict):
        raw = node.get("_draftIdentifierTarget")
        mapped = _identifier(raw) if isinstance(raw, str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", raw) else None
        if mapped:
            return mapped
    return _identifier(fallback)


def _is_unambiguous_global_identifier(node: Any) -> bool:
    return (isinstance(node, dict) and node.get("type") == "Identifier"
            and node.get("bindingId") is None and not node.get("bindingAmbiguous")
            and not node.get("_draftIdentifierTarget"))


class _Rendered:
    """A phase returned from the split function: `value` is what the function returns."""
    __slots__ = ('value',)

    def __init__(self, value):
        self.value = value


class _Renderer:
    def __init__(self, method: dict[str, Any], ast: dict[str, Any], raw: bytes, class_name: str | None):
        # A pinned module initializer can embed an entire source library in one
        # expression. Its lexical prepass and renderer share the package bound.
        self.node_limit = _package_node_limit.get() or (MAX_PACKAGE_NODES if method.get('sourceValueEnvironment') else MAX_NODES)
        self.method = method
        self.ast = ast
        self.raw = raw
        self.class_name = class_name
        self.semantic_runtime = _qualified_identifier(method.get('semanticRuntime'))
        self.undefined_value = self.semantic_runtime + '.Undefined' if self.semantic_runtime else 'null'
        self.environment_bindings = {}
        for binding, target in method.get('environmentBindings', {}).items():
            qualified = _qualified_identifier(target)
            if not isinstance(binding, str) or qualified is None or '.' not in qualified:
                raise ValueError('Environment storage requires a source binding and a qualified field')
            self.environment_bindings[binding] = qualified
        self._source_receivers = []
        self._source_arguments = []
        self._source_self = []
        self._hoisted_functions = set()
        self.argument_frame = bool(self.semantic_runtime and method.get('fullArgumentFrame')
            and not method.get('captureParameters') and ast.get('type') != 'ArrowFunctionExpression'
            and all(p.get('type') == 'Identifier' for p in ast.get('params', [])))
        self.diagnostics: list[dict[str, Any]] = []
        self._diagnostic_keys: set[tuple[Any, ...]] = set()
        self.approx_types: set[str] = {"unknown JavaScript values are represented as dynamic"}
        self.members: set[str] = set()
        self.nodes = 0
        self.switch_depth = 0
        self.loop_depth = 0
        self._switch_targets = []
        # Innermost protected region whose returns wait for a finally that may override them; None in a new function.
        self._deferred_returns = [None]
        # Diagnostics inside function values, which throw at their own omission sites.
        self._contained_diagnostics: set[int] = set()
        # Bindings declared by the script itself, outside every function.
        self.program_bindings = frozenset(b for b in (method.get('programBindings') or ()) if isinstance(b, str))
        # Source labels become unique CLR labels reached with goto.
        self._labels: list[dict[str, Any]] = []
        self._label_serial = 0
        self._loop_label: dict[str, Any] | None = None
        self._write_targets = set()
        self.uses_unity = False
        self.uses_generic = False
        self.uses_tasks = False
        self.uses_linq = False
        self.embedded_functions: list[dict[str, Any]] = []
        self._embedded_ids: set[str] = set()
        self._reserved_identifiers: set[str] = set()
        self._discard_index = 0
        self._hoisted_bindings: set[str] = set()
        self._reserve_ast_identifiers(ast)
        self._reserved_identifiers.update(path.split('.')[0] for path in self.environment_bindings.values())
        metadata_parameters = method.get("parameters") if isinstance(method.get("parameters"), list) else []
        for parameter in metadata_parameters:
            raw_name = parameter.get("name") if isinstance(parameter, dict) else parameter
            if isinstance(raw_name, str) and raw_name:
                self._reserved_identifiers.add(_identifier(raw_name))
        for capture in method.get("captureParameters", []) if isinstance(method.get("captureParameters"), list) else []:
            if isinstance(capture, dict) and isinstance(capture.get("targetName"), str):
                self._reserved_identifiers.add(_identifier(capture["targetName"]))
        self._binding_names: dict[str, str] = {}
        self._prepare_binding_names(ast)
        self._argument_users = self._find_argument_users(ast)

    def _find_argument_users(self, ast):
        # An arrow inherits arguments; an ordinary function starts a new frame.
        users = set()
        todo = [(ast, ast, None, None)]
        while todo:
            node, owner, parent, key = todo.pop()
            if isinstance(node, list):
                todo.extend((value, owner, parent, key) for value in node)
            elif isinstance(node, dict):
                if node.get('type') in ('AssignmentExpression','UpdateExpression'):
                    self._write_targets.add(id(node.get('left') or node.get('argument')))
                if node.get('type') in ('FunctionExpression', 'FunctionDeclaration'):
                    owner = node
                if (node.get('type') == 'Identifier' and node.get('name') == 'arguments'
                        and not node.get('bindingId') and not node.get('bindingAmbiguous')
                        and self._is_binding_identifier_position(node, parent, key)):
                    users.add(id(owner))
                todo.extend((value, owner, node, child_key) for child_key, value in node.items()
                            if not child_key.startswith('_draft'))
        return users

    @contextmanager
    def _unadapted_frame(self, node):
        # Never borrow the outer ordinary function's this/arguments. Arrows are
        # lexical. Unsupported own frames stay explicit instead of compiling
        # against an unrelated C# or source receiver.
        ordinary = self.semantic_runtime and node.get('type') != 'ArrowFunctionExpression'
        if ordinary:
            self._source_receivers.append(None)
            self._source_arguments.append(None)
        try:
            yield
        finally:
            if ordinary:
                self._source_receivers.pop()
                self._source_arguments.pop()

    @staticmethod
    def _argument_array(arguments):
        return ('new object[] {' + ', '.join(arguments) + '}' if arguments
                else 'System.Array.Empty<object>()')

    def _source_switch(self, node, level, depth):
        pad = '    ' * level
        value = self._temporary_name('__sourceSwitchValue')
        end = self._temporary_name('__sourceSwitchEnd')
        cases = node.get('cases', [])
        labels = [self._temporary_name('__sourceCase') for _ in cases]
        default = end
        lines = [pad + '{', pad + '    object ' + value + ' = (object)(' + self.expr(node['discriminant'], depth+1) + ');']
        for case, label in zip(cases, labels):
            if case.get('test') is None:
                default = label
            else:
                lines.append(pad + '    if (' + self.semantic_runtime + '.StrictEqual(' + value
                             + ', (object)(' + self.expr(case['test'], depth+1) + '))) goto ' + label + ';')
        lines.append(pad + '    goto ' + default + ';')
        self._switch_targets.append((self.loop_depth, end))
        try:
            for case, label in zip(cases, labels):
                lines.extend([pad + '    ' + label + ':', pad + '    {'])
                for child in case.get('consequent', []):
                    lines.extend(self.stmt(child, level+2, depth+1))
                lines.append(pad + '    }')
        finally:
            self._switch_targets.pop()
        lines.extend([pad + '    ' + end + ':;', pad + '}'])
        self.diagnose(node, 'source_switch_dispatch', 'Case expressions are evaluated once in source order until a strict match; labelled CLR blocks preserve fallthrough, default position and switch breaks', 'cross-case let/const temporal-dead-zone and labelled source jumps remain separate contracts')
        return lines

    def _overriding_finally(self, node, level, depth):
        """A finally that returns or jumps, which replaces whatever its try did and which C# forbids inside ``finally``.

        The try runs to its end first: an exception or a return is kept, the finalizer runs as ordinary statements,
        and only when it completes normally does the kept outcome take effect.
        """
        pad = '    ' * level
        inner = pad + '    '
        region = dict(node, finalizer=None)
        if 'jump' in leaves(region):
            self.diagnose(node, 'unsupported_statement', 'A break or continue leaves a try whose finally may override it', 'statement body omitted; execution blocked')
            return [pad + 'throw new System.NotImplementedException("Jump through an overriding finally is unresolved");']
        pending, returned, value, end, caught = (self._temporary_name('__source' + name) for name in (
            'PendingException', 'PendingReturn', 'PendingValue', 'TryEnd', 'TryException'))
        lines = [pad + '{', inner + 'System.Runtime.ExceptionServices.ExceptionDispatchInfo ' + pending + ' = null;',
                 inner + 'bool ' + returned + ' = false;', inner + 'dynamic ' + value + ' = null;', inner + 'try', inner + '{']
        self._deferred_returns.append((returned, value, end))
        try:
            lines.extend(self.stmt(region if node.get('handler') else node.get('block'), level + 2, depth + 1))
        finally:
            self._deferred_returns.pop()
        lines.extend([inner + '}', inner + 'catch (System.Exception ' + caught + ') { ' + pending
                      + ' = System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(' + caught + '); }', inner + end + ': ;'])
        lines.extend(self.stmt(node['finalizer'], level + 1, depth + 1))
        outcome = ('{ ' + '{} = {}; {} = true; goto {};'.format(self._deferred_returns[-1][1], value, self._deferred_returns[-1][0],
                                                                self._deferred_returns[-1][2]) + ' }'
                   if self._deferred_returns[-1] else 'return ' + value + ';')
        # A try that always returns or throws leaves nothing to fall through to, which C# must see.
        reach = '' if not completions(region) & {'normal', 'unknown'} else 'if (' + returned + ') '
        lines.extend([inner + 'if (' + pending + ' != null) ' + pending + '.Throw();', inner + reach + outcome, pad + '}'])
        self.diagnose(node, 'source_finally_override', 'The finalizer runs as ordinary statements after the try settled, so its own return or jump replaces the kept outcome', 'host stack traces of a kept exception continue from the rethrow')
        return lines

    def condition(self, node: dict[str, Any], depth: int = 0) -> str:
        expression = self.expr(node, depth)
        if self.semantic_runtime:
            self.diagnose(node, 'source_truthiness_adapter', 'Source truthiness is applied without invoking CLR bool/equality operators', 'undefined remains subject to its separate value-representation diagnostic')
            return f'{self.semantic_runtime}.Truth((object)({expression}))'
        return expression

    def _can_adapt_function(self, node):
        return (self.semantic_runtime and (not node.get('draftConstructorFunction') or node.get('_draftLexicalConstructor'))
                and not node.get('async') and not node.get('generator')
                and node.get('type') in ('FunctionExpression', 'FunctionDeclaration', 'ArrowFunctionExpression')
                and all(p.get('type') == 'Identifier' for p in node.get('params', [])))

    def _function_value(self, node):
        receiver = self._temporary_name('__sourceReceiver')
        arguments = self._temporary_name('__sourceArguments')
        argument_view = self._temporary_name('__sourceArgumentObject')
        self_name = self._temporary_name('__sourceFunction')
        lexical = node.get('type') == 'ArrowFunctionExpression'
        if not lexical:
            self._source_receivers.append(receiver)
            self._source_arguments.append(argument_view)
        self_binding = (self._binding_identity(node.get('id', {}).get('bindingId'))
                        if node.get('type') == 'FunctionExpression' and node.get('id') else None)
        self._source_self.append((self_binding, self_name))
        try:
            bindings = ([f'var {argument_view} = {self.semantic_runtime}.Arguments({arguments});']
                        if not lexical and id(node) in self._argument_users else [])
            for index, parameter in enumerate(node.get('params', [])):
                name = self._identifier_name(parameter, parameter.get('name'))
                bindings.append(f'dynamic {name} = {arguments}.Length > {index} ? {arguments}[{index}] : {self.undefined_value};')
            before = len(self.diagnostics)
            body_node = node.get('body', {})
            statements = (self.function_body(body_node, 1) if body_node.get('type') == 'BlockStatement'
                          else ['return '+self.expr(body_node)+';'])
            nested = [d for d in self.diagnostics[before:] if id(d) not in self._contained_diagnostics]
            if has_body_omission(nested):
                statements.append('throw new System.NotImplementedException("Source callback contains unresolved statements");')
            else:
                statements.append('return '+self.undefined_value+';')
            # This function value answers for its own omissions: an enclosing body need not.
            self._contained_diagnostics.update(id(d) for d in self.diagnostics[before:])
            body = '\n'.join(bindings + statements)
        finally:
            if not lexical:
                self._source_receivers.pop()
                self._source_arguments.pop()
            self._source_self.pop()
        self.diagnose(node, 'source_function_value_adapter', 'Ordinary function has its own receiver, argument array and stable callable identity; lexical locals are shared CLR captures', 'missing arguments/undefined and non-strict global this still require separate value/global contracts; native delegate API adaptation is separate')
        return (self._embed_marker(node) + f'((dynamic)new {self.semantic_runtime}Function({len(node.get("params", []))}, '
                f'(dynamic {receiver}, object[] {arguments}, {self.semantic_runtime}Function {self_name}) => {{\n{body}\n}}, {str(not lexical).lower()}))')

    def own_diagnostics(self) -> list[dict[str, Any]]:
        """Diagnostics of this body itself, excluding those inside nested function values."""
        return [d for d in self.diagnostics if id(d) not in self._contained_diagnostics]

    def _binding_identity(self, value: Any) -> str | None:
        if isinstance(value, str) and value:
            return "str:" + value
        if isinstance(value, int) and not isinstance(value, bool):
            return "int:" + str(value)
        return None

    def _is_binding_identifier_position(self, node: dict[str, Any], parent: Any, key: Any) -> bool:
        if not isinstance(parent, dict):
            return True
        parent_type = parent.get("type")
        if parent_type == "MemberExpression" and key == "property" and not parent.get("computed"):
            return False
        if parent_type in ("Property", "MethodDefinition", "PropertyDefinition") and key == "key":
            return bool(parent.get("computed")) if parent_type == "Property" else False
        if parent_type in ("LabeledStatement", "BreakStatement", "ContinueStatement") and key == "label":
            return False
        return True

    def _identifier_nodes(self, root: Any) -> tuple[list[dict[str, Any]], bool]:
        found: list[dict[str, Any]] = []
        stack = [(root, None, None)]
        seen: set[int] = set()
        visited = 0
        while stack and visited < self.node_limit:
            node, parent, key = stack.pop()
            if not isinstance(node, (dict, list)) or id(node) in seen:
                continue
            seen.add(id(node))
            visited += 1
            if isinstance(node, dict):
                if node.get("type") == "Identifier" and self._is_binding_identifier_position(node, parent, key):
                    found.append(node)
                stack.extend((value, node, child_key) for child_key, value in node.items()
                             if child_key not in ("start", "end") and child_key not in ("_draftMember", "_draftUnresolvedMember"))
            else:
                stack.extend((value, parent, key) for value in node)
        return found, not stack

    def _safe_target(self, value: Any) -> str | None:
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", value):
            return _identifier(value)
        return None

    def _is_plain_int32_literal(self, node: Any) -> bool:
        if not isinstance(node, dict) or node.get("type") != "Literal":
            return False
        if any(marker in node for marker in ("bigint", "regex", "regexp")):
            return False
        value = node.get("value")
        return type(value) is int and -(2 ** 31) <= value <= (2 ** 31 - 1)

    def _method_name_and_collision(self) -> tuple[str, bool]:
        name = _identifier(self.method.get("targetName") or self.method.get("name") or "DraftMethod")
        collision = bool(self.class_name and name.lstrip("@").casefold() == self.class_name.lstrip("@").casefold())
        return (name + "_DraftMethod" if collision else name), collision

    def _prepare_binding_names(self, ast: dict[str, Any]) -> None:
        """Rename proven lexical collisions, including JS shadowing illegal in C#."""
        identifiers, complete = self._identifier_nodes(ast)
        if not complete:
            self.diagnose(ast, "identifier_binding_scan_budget_exceeded",
                          f"Lexical binding prepass stopped at node limit {self.node_limit}; automatic binding renames were skipped",
                          "explicit per-node _draftIdentifierTarget annotations remain in effect")
            return
        has_ast_parameters = False
        root = ast.get("value", {}) if ast.get("type") in ("MethodDefinition", "PropertyDefinition") else ast
        if isinstance(root, dict) and root.get("type") in ("FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"):
            has_ast_parameters = bool(root.get("params"))
        if not has_ast_parameters:
            metadata_parameters = self.method.get("parameters") if isinstance(self.method.get("parameters"), list) else []
            for parameter in metadata_parameters:
                if isinstance(parameter, dict):
                    node = {"type": "Identifier", **{key: parameter[key] for key in ("name", "bindingId", "_draftIdentifierTarget") if key in parameter}}
                else:
                    node = {"type": "Identifier", "name": str(parameter)}
                identifiers.append(node)

        root_function = ast.get("value", {}) if ast.get("type") in ("MethodDefinition", "PropertyDefinition") else ast
        root_function_id = (root_function.get("id") if isinstance(root_function, dict)
                            and root_function.get("type") in ("FunctionDeclaration", "FunctionExpression") else None)
        root_identity = self._binding_identity(root_function_id.get("bindingId")) if isinstance(root_function_id, dict) else None
        root_group_info = None
        if isinstance(root_function_id, dict) and root_identity is None:
            root_name = root_function_id.get("name")
            public_name, _ = self._method_name_and_collision()
            explicit_target = self._safe_target(root_function_id.get("_draftIdentifierTarget"))
            if (not isinstance(root_name, str) or _identifier(root_name) != public_name
                    or (explicit_target is not None and explicit_target != _identifier(root_name))):
                self.diagnose(root_function_id, "root_function_binding_identity_missing",
                              f"root function name {root_name!r} cannot be aligned with emitted method {public_name!r} without a usable bindingId", "the renderer keeps the source spelling and does not invent a recursive method target")
        if root_identity is not None:
            root_nodes = [node for node in identifiers if self._binding_identity(node.get("bindingId")) == root_identity]
            root_name = root_function_id.get("name")
            root_spelling = root_name if isinstance(root_name, str) else "_draftName"
            spellings = {node.get("name") for node in root_nodes if isinstance(node.get("name"), str)}
            targets = {target for node in root_nodes if (target := self._safe_target(node.get("_draftIdentifierTarget"))) is not None}
            public_name, _ = self._method_name_and_collision()
            conflict = False
            if len(targets) > 1:
                conflict = True
                root_base = sorted(targets)[0]
                self.diagnose(root_function_id, "root_function_target_conflict",
                              f"root function bindingId {root_identity} has conflicting explicit targets {sorted(targets)}; per-node targets remain authoritative", "root references are not automatically unified")
            elif targets:
                root_base = next(iter(targets))
                self._binding_names[root_identity] = root_base
                if root_base != public_name:
                    conflict = True
                    self.diagnose(root_function_id, "root_function_target_mismatch",
                                  f"explicit root function target {root_base!r} differs from emitted method name {public_name!r}; explicit target is preserved", "recursive references may not resolve to the emitted public method")
            elif isinstance(root_name, str) and root_name in (self.method.get("name"), self.method.get("targetName")):
                root_base = public_name
                self._binding_names[root_identity] = public_name
            else:
                root_base = _identifier(root_name)
                conflict = True
                self.diagnose(root_function_id, "root_function_binding_unmatched",
                              f"root function name {root_name!r} has no consistent match to emitted method name {public_name!r}; it is protected from local renaming", "the renderer will not invent a recursive method target")
            if len(spellings) > 1:
                conflict = True
                self.diagnose(root_function_id, "root_function_binding_spelling_conflict",
                              f"root function bindingId {root_identity} appears with multiple source spellings {sorted(spellings)}; automatic root binding substitution is limited", "per-node explicit targets remain authoritative")
                self._binding_names.pop(root_identity, None)
            root_group_info = {"base": root_base, "spelling": spellings or {root_spelling}, "fixed": True,
                               "conflict": conflict, "node": root_function_id}

        groups: dict[str, list[dict[str, Any]]] = {}
        unbound: list[dict[str, Any]] = []
        for node in identifiers:
            name = node.get("name")
            if not isinstance(name, str) or not name:
                continue
            identity = self._binding_identity(node.get("bindingId"))
            if identity is None:
                unbound.append(node)
                continue
            if identity == root_identity:
                continue
            groups.setdefault(identity, []).append(node)

        group_info: dict[str, dict[str, Any]] = {}
        for identity, nodes in groups.items():
            spellings = {node["name"] for node in nodes}
            targets = {target for node in nodes if (target := self._safe_target(node.get("_draftIdentifierTarget"))) is not None}
            if len(targets) > 1:
                self.diagnose(nodes[0], "identifier_binding_target_conflict",
                              f"bindingId {identity} has conflicting explicit target names {sorted(targets)}; explicit annotations are preserved", "unannotated occurrences keep their source spelling")
                group_info[identity] = {"base": sorted(targets)[0], "spelling": spellings, "fixed": True, "conflict": True, "node": nodes[0]}
                continue
            if len(spellings) > 1:
                self.diagnose(nodes[0], "identifier_binding_spelling_conflict",
                              f"bindingId {identity} is attached to multiple source spellings {sorted(spellings)}; no binding rename was inferred", "all explicit targets remain unchanged")
                group_info[identity] = {"base": next(iter(targets), _identifier(sorted(spellings)[0])), "spelling": spellings, "fixed": True, "conflict": True, "node": nodes[0]}
                continue
            base = next(iter(targets), _identifier(next(iter(spellings))))
            group_info[identity] = {"base": base, "spelling": spellings, "fixed": bool(targets), "conflict": False, "node": nodes[0]}
            if targets:
                self._binding_names[identity] = base

        collision_records: dict[str, list[dict[str, Any]]] = {}
        if root_identity is not None and root_group_info is not None:
            collision_records.setdefault(root_group_info["base"], []).append({"identity": root_identity, **root_group_info})
        for identity, info in group_info.items():
            collision_records.setdefault(info["base"], []).append({"identity": identity, **info})
        for node in unbound:
            spelling = node.get("name")
            target = self._safe_target(node.get("_draftIdentifierTarget"))
            if self.semantic_runtime and target is None and _is_unambiguous_global_identifier(node):
                # Rendered as a lookup on the source global object, never as a CLR identifier.
                continue
            base = target or _identifier(spelling)
            collision_records.setdefault(base, []).append({"identity": None, "base": base, "spelling": {spelling},
                                                           "fixed": True, "conflict": False, "node": node})

        for base, records in collision_records.items():
            if len(records) < 2:
                continue
            spellings = set().union(*(record["spelling"] for record in records))
            identities = {record["identity"] for record in records if record["identity"] is not None}
            if len(spellings) < 2 and len(identities) < 2 and not any(record["fixed"] or record["conflict"] for record in records):
                continue
            if any(record["identity"] is None for record in records):
                self.diagnose(records[0]["node"], "identifier_collision_missing_binding_id",
                              f"distinct source names {sorted(spellings)} normalize to {base!r}, but at least one lacks a usable bindingId; names were retained", "the renderer did not infer which references share a lexical binding")
                continue
            fixed = [record for record in records if record["fixed"]]
            if len(fixed) > 1:
                self.diagnose(fixed[0]["node"], "identifier_explicit_target_collision",
                              f"multiple lexical bindings explicitly target {base!r}; explicit target names are preserved", "the parent symbol plan must resolve this name collision")
            mutable = [record for record in records if not record["fixed"]]
            if not mutable:
                if not any(record["conflict"] for record in records):
                    self.diagnose(records[0]["node"], "identifier_explicit_target_collision",
                                  f"multiple lexical bindings explicitly target {base!r}; explicit target names are preserved", "the parent symbol plan must resolve this name collision")
                continue
            for record in mutable:
                identity = record["identity"]
                digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
                stem = re.sub(r"[^A-Za-z0-9_]", "_", base.lstrip("@")) or "local"
                candidate = None
                for width in range(10, len(digest) + 1, 2):
                    trial = f"__draftBinding_{stem}_{digest[:width]}"
                    if trial not in self._reserved_identifiers:
                        candidate = trial
                        break
                if candidate is None:
                    suffix = 0
                    while True:
                        trial = f"__draftBinding_{stem}_{digest}_{suffix}"
                        if trial not in self._reserved_identifiers:
                            candidate = trial
                            break
                        suffix += 1
                self._binding_names[identity] = candidate
                self._reserved_identifiers.add(candidate)

    def _global_reference(self, node: Any, name: str) -> str:
        """An undeclared source identifier is a run-time lookup on the global object."""
        self.diagnose(node, 'source_global_lookup', 'Undeclared identifier resolves against the shared source global object at run time',
                      'language built-ins are provided; engine and platform objects require a host registration and otherwise raise a source ReferenceError')
        if node.get('strictGlobalWrite'):
            return self.semantic_runtime + '.StrictGlobal[' + json.dumps(name, ensure_ascii=True) + ']'
        if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name) and name not in _CSHARP_KEYWORDS:
            return self.semantic_runtime + '.Global.' + name
        return self.semantic_runtime + '.Global[' + json.dumps(name, ensure_ascii=True) + ']'

    def _identifier_name(self, node: Any, fallback: Any = None) -> str:
        if isinstance(node, dict):
            if node.get('bindingId') in self.environment_bindings:
                return self.environment_bindings[node['bindingId']]
            target = self._safe_target(node.get("_draftIdentifierTarget"))
            if target:
                return target
            identity = self._binding_identity(node.get("bindingId"))
            if identity is not None and identity in self._binding_names:
                return self._binding_names[identity]
        return _target_identifier(node, fallback)

    def _reserve_ast_identifiers(self, node: Any) -> None:
        stack = [node]
        seen: set[int] = set()
        visited = 0
        while stack and visited < self.node_limit:
            current = stack.pop()
            if not isinstance(current, (dict, list)) or id(current) in seen:
                continue
            seen.add(id(current))
            visited += 1
            if isinstance(current, dict):
                if current.get("type") == "Identifier":
                    raw = current.get("_draftIdentifierTarget")
                    name = raw if isinstance(raw, str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", raw) else current.get("name")
                    if isinstance(name, str) and name:
                        self._reserved_identifiers.add(_identifier(name))
                stack.extend(value for key, value in current.items() if key not in ("start", "end"))
            else:
                stack.extend(current)

    def _temporary_name(self, prefix: str) -> str:
        while True:
            name = f"{prefix}{self._discard_index}"
            self._discard_index += 1
            if name not in self._reserved_identifiers:
                self._reserved_identifiers.add(name)
                return name

    def _discard_local(self, expression: str) -> str:
        return f"dynamic {self._temporary_name('__draftDiscard')} = {expression};"

    def _is_provably_empty_body(self, statements: list[Any]) -> bool:
        """Prove a body is only blocks/empty statements within renderer budgets."""
        if len(statements) > self.node_limit:
            return False
        stack = [(node, 1) for node in reversed(statements)]
        seen: set[int] = set()
        visited = 0
        while stack:
            node, depth = stack.pop()
            if depth > MAX_DEPTH:
                return False
            if not isinstance(node, dict) or id(node) in seen:
                return False
            seen.add(id(node))
            visited += 1
            if visited > self.node_limit:
                return False
            kind = node.get("type")
            if kind == "EmptyStatement":
                continue
            if kind != "BlockStatement" or not isinstance(node.get("body"), list):
                return False
            children = node["body"]
            if visited + len(stack) + len(children) > self.node_limit:
                return False
            stack.extend((child, depth + 1) for child in reversed(children))
        return True

    def _embed_marker(self, node: Any) -> str:
        if not isinstance(node, dict):
            return ""
        function_id = node.get("draftFunctionId")
        if not isinstance(function_id, str) or not re.fullmatch(r"(?:method|function)@[A-Za-z0-9_.:/-]{1,160}", function_id):
            return ""
        marker = f"/* source-function:{function_id} */"
        if function_id not in self._embedded_ids:
            self._embedded_ids.add(function_id)
            self.embedded_functions.append({"id": function_id, "marker": marker, "kind": node.get("type"),
                                           "sourceBytes": {"start": node.get('start'), "end": node.get('end')},
                                           "lexicalMember": bool(node.get('_draftLexicalMember')),
                                           "lexicalMemberKind": node.get('_draftLexicalMemberKind')})
        return marker + " "

    def diagnose(self, node: Any, code: str, message: str, approximation: str | None = None) -> None:
        start = node.get("start") if isinstance(node, dict) else None
        end = node.get("end") if isinstance(node, dict) else None
        key = (code, start, end, message)
        if key in self._diagnostic_keys:
            return
        self._diagnostic_keys.add(key)
        row = {"code": code, "message": message}
        if type(start) is int and type(end) is int and 0 <= start <= end <= len(self.raw):
            row["sourceBytes"] = {"start": start, "end": end}
        if approximation:
            row["approximation"] = approximation
            self.approx_types.add(approximation)
        self.diagnostics.append(row)

    def snippet(self, node: Any) -> str:
        if not isinstance(node, dict):
            return ""
        start, end = node.get("start"), node.get("end")
        if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(self.raw):
            return ""
        return self.raw[start:end].decode("utf-8", errors="replace")

    def _comment(self, text: str) -> str:
        text = text.replace("*/", "* /").replace("\r", " ").replace("\n", " ")
        if len(text) > MAX_RAW_COMMENT:
            text = text[:MAX_RAW_COMMENT] + "…"
        return text

    def _unknown_expression(self, node: dict[str, Any], reason: str) -> str:
        kind = node.get("type", "unknown")
        self.diagnose(node, "unsupported_expression", f"{kind}: {reason}; retained source fragment as a comment", "reached placeholder throws NotImplementedException; enclosing statements continue")
        message = json.dumps(f"Unsupported source AST expression: {kind}", ensure_ascii=True)
        return f"((System.Func<dynamic>)(() => {{ /* draft omission {kind}: {self._comment(self.snippet(node))} */ throw new System.NotImplementedException({message}); }}))()"

    def expr(self, node: Any, depth: int = 0) -> str:
        self.nodes += 1
        if not isinstance(node, dict):
            return "null"
        if depth > MAX_DEPTH or self.nodes > self.node_limit:
            return self._unknown_expression(node, "renderer depth/node budget exceeded")
        kind = node.get("type")
        try:
            step_result = self._expr_atom(node, depth, kind)
            if step_result is not None:
                return step_result.value
            step_result = self._expr_access(node, depth, kind)
            if step_result is not None:
                return step_result.value
            step_result = self._expr_operator(node, depth, kind)
            if step_result is not None:
                return step_result.value
            step_result = self._expr_other(node, depth, kind)
            if step_result is not None:
                return step_result.value
            return self._unknown_expression(node, f"AST node {kind!r} is not supported")
        except (KeyError, TypeError, ValueError, RecursionError):
            return self._unknown_expression(node, "malformed or over-nested AST node")

    def parameters(self, params: list[Any], owner: Any) -> tuple[list[str], list[str]]:
        rendered: list[str] = []
        setup: list[str] = []
        root = self.ast.get('value', {}) if self.ast.get('type') in ('MethodDefinition', 'PropertyDefinition') else self.ast
        defaults = {}
        if owner is root and not self.method.get('captureParameters'):
            from grea.recovery.code.js.code_draft_parameters import literal_defaults
            defaults = literal_defaults(owner)
        for index, param in enumerate(params):
            if isinstance(param, dict) and param.get("type") == "Identifier":
                default = defaults.get(param.get('bindingId'))
                attributes = ('[System.Runtime.InteropServices.Optional, System.Runtime.InteropServices.DefaultParameterValue(' + default + ')] ' if default is not None else '')
                rendered.append(attributes + "dynamic " + self._identifier_name(param, param.get("name")))
                if default is not None:
                    self.diagnose(param, 'source_literal_optional_parameter', 'Omitted trailing argument uses the literal default proven by the source prologue', 'explicit undefined/null and dynamic JavaScript coercions retain their existing draft limitations')
            elif isinstance(param, dict) and param.get("type") == "AssignmentPattern" and param.get("left", {}).get("type") == "Identifier":
                name = self._identifier_name(param["left"], param["left"].get("name"))
                rendered.append("dynamic " + name)
                setup.append("// Draft note: JS default parameter retained at declaration source; invocation semantics are not reproduced.")
                self.diagnose(param, "default_parameter_approximation", "JavaScript default parameter is represented as a required dynamic argument", "optional call default not applied")
            elif isinstance(param, dict) and param.get("type") == "RestElement" and param.get("argument", {}).get("type") == "Identifier":
                name = self._identifier_name(param["argument"], param["argument"].get("name"))
                rendered.append("params dynamic[] " + name)
                self.diagnose(param, "rest_parameter_approximation", "JavaScript rest parameter maps to params dynamic[]", "array identity and argument coercion may differ")
            else:
                name = f"__draftArg{index}"
                rendered.append("dynamic " + name)
                setup.append("// Draft note: destructuring/default binding from this parameter was not reconstructed: " + self._comment(self.snippet(param)))
                self.diagnose(param, "parameter_pattern_approximation", "Non-identifier parameter is retained as a dynamic placeholder", "parameter binding shape is omitted")
        return rendered, setup

    def declaration(self, node: dict[str, Any], *, inline: bool = False) -> list[str] | str:
        kind = node.get("kind", "var")
        declarators = []
        comments = []
        hoisted = kind == "var" and all(
            (self._binding_identity(decl.get("id", {}).get("bindingId")) in self._hoisted_bindings
             or decl.get('id', {}).get('bindingId') in self.environment_bindings)
            for decl in node.get("declarations", []))
        for decl in node.get("declarations", []):
            ident = decl.get("id", {})
            if ident.get("type") == "Identifier":
                name = self._identifier_name(ident, ident.get("name"))
                if hoisted and decl.get("init") is None:
                    continue
                init = self.expr(decl.get("init")) if decl.get("init") else self.undefined_value
                if decl.get("init") is None:
                    if not self.semantic_runtime: self.diagnose(decl, "uninitialized_local_approximation", "Uninitialized JavaScript local is initialized to null in the draft", "undefined-to-null")
                declarators.append(name + " = " + init)
            else:
                text = self._comment(self.snippet(decl))
                self.diagnose(decl, "destructuring_local_omitted", "Destructuring declaration could not be lowered; source fragment is retained", "subsequent declarations continue")
                comments.append("/* draft omission: " + text + " */")
        if kind in ("let", "const"):
            self.diagnose(node, "javascript_local_scope_approximation", f"JavaScript {kind} declaration maps to a C# dynamic local", "block reassignment and const enforcement may differ")
        if inline:
            if not declarators:
                return " ".join(comments)
            return " ".join(comments + [("" if hoisted else "dynamic ") + ", ".join(declarators)])
        lines = list(comments)
        if declarators:
            if hoisted:
                lines.extend(value + ";" for value in declarators)
            else:
                lines.append("dynamic " + ", ".join(declarators) + ";")
        return lines

    def function_body(self, body: dict[str, Any], level: int) -> list[str]:
        """Hoist proven JS var storage, keeping initializers in original order.

        Nested functions establish separate frames. Unresolved binding identities,
        destructuring and foreach targets are left diagnostic, never guessed.
        """
        declarations = []
        stack = [(body, None)]
        visited = 0
        while stack:
            node, parent = stack.pop()
            visited += 1
            if visited > self.node_limit:
                declarations = []
                break
            if not isinstance(node, dict):
                continue
            if node.get("type") in ("FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"):
                continue
            if node.get("type") == "VariableDeclaration" and node.get("kind") == "var":
                items = node.get("declarations", [])
                if ((parent not in ("ForInStatement", "ForOfStatement") or self.semantic_runtime) and items
                        and all(d.get("id", {}).get("type") == "Identifier"
                                and self._binding_identity(d["id"].get("bindingId")) is not None for d in items)):
                    declarations.extend(d["id"] for d in items)
            for key, value in node.items():
                if key.startswith("_draft"):
                    continue
                if isinstance(value, dict):
                    stack.append((value, node.get("type")))
                elif isinstance(value, list):
                    stack.extend((v, node.get("type")) for v in reversed(value) if isinstance(v, dict))
        previous = self._hoisted_bindings
        previous_functions = self._hoisted_functions
        functions = [n for n in body.get('body', []) if n.get('type') == 'FunctionDeclaration'
                     and self._can_adapt_function(n) and n.get('id', {}).get('bindingId') is not None]
        self._hoisted_functions = {n.get('draftFunctionId') for n in functions}
        self._hoisted_bindings = set()
        lines = []
        for identifier in declarations:
            binding = self._binding_identity(identifier.get("bindingId"))
            if binding in self._hoisted_bindings:
                continue
            self._hoisted_bindings.add(binding)
            if identifier.get('bindingId') in self.environment_bindings:
                continue  # Storage was allocated once for this source invocation.
            if identifier.get("bindingKind") == "parameter":
                # `var arg;` must not redeclare or reset the incoming parameter.
                continue
            name = self._identifier_name(identifier, identifier.get("name"))
            lines.append("    " * level + "dynamic " + name + " = "+self.undefined_value+";")
            self.diagnose(identifier, "source_var_hoist" if self.semantic_runtime else "var_hoist_undefined_approximation", "Function-scoped var storage is declared before control flow; initializers stay at their source positions", "ambiguous bindings remain unhoisted")
        try:
            # Declare every function slot before initializing any body. This
            # preserves forward calls and shared captures in mutual recursion.
            for fn in functions:
                name = self._identifier_name(fn['id'], fn['id'].get('name'))
                if fn['id'].get('bindingId') not in self.environment_bindings:
                    lines.append('    ' * level + f'dynamic {name} = null;')
            for fn in functions:
                name = self._identifier_name(fn['id'], fn['id'].get('name'))
                lines.append('    ' * level + name + ' = ' + self._function_value(fn) + ';')
            self._deferred_returns.append(None)
            try:
                lines.extend(self.block_contents(body, level))
            finally:
                self._deferred_returns.pop()
        finally:
            self._hoisted_bindings = previous
            self._hoisted_functions = previous_functions
        return lines

    def _take_loop_label(self) -> dict[str, Any] | None:
        label, self._loop_label = self._loop_label, None
        return label

    def _embedded_statement(self, node: Any, level: int, depth: int) -> list[str]:
        # A single JavaScript var statement may emit several hoisted assignments
        # or none. C# requires one statement after if, else, while, do and for.
        if isinstance(node, dict) and node.get('type') in ('VariableDeclaration', 'FunctionDeclaration'):
            pad = '    ' * max(1, min(level, 32))
            return [pad + '{', *self.stmt(node, level + 1, depth + 1), pad + '}']
        return self.stmt(node, level, depth + 1)

    def _loop_body(self, body: Any, level: int, depth: int, label: dict[str, Any] | None) -> list[str]:
        """Render a loop body; a used labelled continue lands on its last statement."""
        lines = self._embedded_statement(body, level, depth)
        if label is None or not label['continueUsed']:
            return lines
        pad = "    " * max(1, min(level, 32))
        target = pad + '    ' + label['continue'] + ': ;'
        if isinstance(body, dict) and body.get('type') == 'BlockStatement' and lines and lines[-1].strip() == '}':
            return lines[:-1] + [target, lines[-1]]
        return [pad + '{'] + lines + [target, pad + '}']

    def _header_effect(self, node: dict[str, Any]) -> str:
        """A for-loop header only admits statement expressions."""
        rendered = self.effect_expr(node)
        if (not self.semantic_runtime or node.get("type") in ("AssignmentExpression", "UpdateExpression", "CallExpression", "NewExpression", "AwaitExpression", "SequenceExpression")):
            return rendered
        return f'{self.semantic_runtime}.Discard((object)({rendered}))'

    def _assignment_target(self, target: dict[str, Any], depth: int):
        """Capture a member's receiver and key before a getter or RHS can rebind either."""
        mapping = target.get('_draftMember') or {}
        if (target.get("type") != "MemberExpression" or (mapping and mapping.get('receiver') != 'source_record')
                or target.get("_draftTypeReceiver")):
            text = self.expr(target, depth + 1)
            return "", text, text
        computed = bool(target.get("computed"))
        obj, prop = target.get("object"), target.get("property", {})
        if obj.get("type") in ("ThisExpression", "Super") and (not computed or prop.get("type") == "Literal"):
            text = self.expr(target, depth + 1)
            return "", text, text
        holder = self._temporary_name("__sourceTarget")
        prelude = f"dynamic {holder} = {self.expr(obj, depth + 1)}; "
        if computed:
            key = self._temporary_name("__sourceKey")
            prelude += f"object {key} = {self.expr(prop, depth + 1)}; "
            text = f"{holder}[{key}]"
        else:
            name = mapping.get('name', prop.get('name'))
            if self.semantic_runtime and isinstance(name, str) and _identifier(name).lstrip('@') != name:
                text = f'{holder}[{json.dumps(name, ensure_ascii=True)}]'
            else:
                text = f"{holder}.{_identifier(name)}"
        return prelude, text, text

    _COMPOUND = {"+=": "Add", "-=": "Subtract", "*=": "Multiply", "/=": "Divide", "%=": "Modulo"}

    def _source_compound_assignment(self, node: dict[str, Any], depth: int) -> str:
        op = node.get("operator")
        rt = self.semantic_runtime
        target = node.get("left", {})
        prelude, read, write = self._assignment_target(target, depth)
        self.members.add(write)
        right = self.expr(node.get("right"), depth + 1)
        if op in self._COMPOUND:
            value = f"{rt}.{self._COMPOUND[op]}((object)({read}), (object)({right}))"
        elif op in ("|=", "&=", "^=", "<<=", ">>=", ">>>="):
            value = f"{rt}.Bitwise((object)({read}), (object)({right}), {json.dumps(op[:-1])})"
        elif op == "**=":
            value = f"{rt}.Exponent((object)({read}), (object)({right}))"
        elif op in ("||=", "&&=", "??="):
            current = self._temporary_name("__sourceCurrent")
            test = f"!{rt}.IsNullish({current})" if op == "??=" else f"{rt}.Truth({current})"
            assign = f"({write} = {right})"
            yes, no = (current, assign) if op != "&&=" else (assign, current)
            self.diagnose(node, "source_logical_assignment", "Logical assignment reads the target once and assigns only when the source condition requires it",
                          "accessor setters run only on assignment, as in the source")
            body = f"object {current} = {read}; return ({test}) ? (dynamic)({yes}) : (dynamic)({no});"
            return f"((System.Func<dynamic>)(() => {{ {prelude}{body} }}))()"
        else:
            return self._unknown_expression(node, f"assignment operator {op!r} has no renderer")
        self.diagnose(node, "source_compound_assignment", "Compound assignment uses source operator semantics and evaluates its target once",
                      "a target split into temporaries is read through the shared member adapter")
        if not prelude:
            return f"({write} = {value})"
        return f"((System.Func<dynamic>)(() => {{ {prelude}return {write} = {value}; }}))()"

    def _source_update(self, node: dict[str, Any], depth: int, value_used: bool) -> str:
        rt = self.semantic_runtime
        delta = "1" if node.get("operator", "++") == "++" else "-1"
        prelude, read, write = self._assignment_target(node.get("argument", {}), depth)
        self.members.add(write)
        self.diagnose(node, "source_update", "Increment and decrement convert to a number and use binary64 arithmetic",
                      "postfix results are the converted old value, as in the source")
        if node.get("prefix") or not value_used:
            if not prelude:
                return f"({write} = {rt}.Increment((object)({read}), {delta}))"
            return f"((System.Func<dynamic>)(() => {{ {prelude}return {write} = {rt}.Increment((object)({read}), {delta}); }}))()"
        old = self._temporary_name("__sourceOld")
        return (f"((System.Func<dynamic>)(() => {{ {prelude}object {old} = {rt}.NumericValue((object)({read})); "
                f"{write} = {rt}.Increment({old}, {delta}); return {old}; }}))()")

    def effect_expr(self, node: dict[str, Any]) -> str:
        if self.semantic_runtime and isinstance(node, dict) and node.get("type") == "UpdateExpression":
            # The value of a statement-level update is unused: the prefix form needs no closure.
            rendered = self._source_update(node, 0, value_used=False)
            return rendered[1:-1] if rendered.startswith("(") and rendered.endswith(")") and not rendered.startswith("((System") else rendered
        rendered = self.expr(node)
        # Only a single parenthesized assignment may drop its parentheses; an invoked
        # closure "((Func)(...))()" is already a statement expression.
        if (node.get("type") in ("AssignmentExpression", "UpdateExpression") and rendered.startswith("(")
                and rendered.endswith(")") and not rendered.startswith("((System.Func")):
            return rendered[1:-1]
        return rendered

    def block_contents(self, node: dict[str, Any], level: int) -> list[str]:
        body = node.get("body", [])
        result: list[str] = []
        for child in body:
            result.extend(self.stmt(child, level))
        return result

    def stmt(self, node: Any, level: int = 1, depth: int = 0) -> list[str]:
        self.nodes += 1
        if not isinstance(node, dict):
            return []
        pad = "    " * max(1, min(level, 32))
        if depth > MAX_DEPTH or self.nodes > self.node_limit:
            kind = node.get("type", "unknown")
            self.diagnose(node, "renderer_budget_omission", f"{kind} omitted after method renderer budget; sibling statements continue", "local source comment only")
            return [pad + "// Draft omission after renderer budget: " + self._comment(self.snippet(node))]
        kind = node.get("type")
        try:
            if kind == "BlockStatement":
                lines = [pad + "{"]
                for child in node.get("body", []):
                    lines.extend(self.stmt(child, level + 1, depth + 1))
                lines.append(pad + "}")
                return lines
            if kind == "EmptyStatement":
                return [pad + ";"]
            if kind == "ExpressionStatement":
                expression = node.get("expression", {})
                rendered = self.effect_expr(expression)
                if expression.get("type") in ("AssignmentExpression", "UpdateExpression", "CallExpression", "NewExpression", "AwaitExpression"):
                    return [pad + rendered + ";"]
                return [pad + "{", pad + "    " + self._discard_local(rendered), pad + "}"]
            if kind == "VariableDeclaration":
                return [pad + line for line in self.declaration(node)]
            if kind == "ReturnStatement":
                arg = node.get("argument")
                if self._deferred_returns[-1]:
                    returned, value, end = self._deferred_returns[-1]
                    result = self.undefined_value if arg is None else self.expr(arg, depth + 1)
                    return [pad + '{ ' + value + ' = ' + result + '; ' + returned + ' = true; goto ' + end + '; }']
                if arg is None:
                    if not self.semantic_runtime: self.diagnose(node, "undefined_return_approximation", "Bare JavaScript return is represented as return null", "undefined-to-null")
                    return [pad + "return "+self.undefined_value+";"]
                return [pad + "return " + self.expr(arg, depth + 1) + ";"]
            if kind == "ThrowStatement":
                if self.semantic_runtime:
                    self.diagnose(node, "source_thrown_value", "Thrown source value keeps its identity inside the shared CLR carrier", "host exceptions are surfaced as source Error objects at catch sites")
                    return [pad + "throw " + self.semantic_runtime + ".Throw((object)(" + self.expr(node.get("argument"), depth + 1) + "));"]
                self.diagnose(node, "throw_approximation", "Thrown JavaScript values are wrapped in System.Exception", "primitive/object throw identity is not preserved")
                return [pad + "throw new System.Exception(System.Convert.ToString(" + self.expr(node.get("argument"), depth + 1) + "));" ]
            if kind == "IfStatement":
                if not self.semantic_runtime:
                    self.diagnose(node, "truthiness_approximation", "if test uses C# dynamic-to-bool conversion", "JavaScript truthiness conversion is not inserted")
                lines = [pad + "if (" + self.condition(node.get("test"), depth + 1) + ")"]
                lines.extend(self._embedded_statement(node.get("consequent"), level, depth))
                if node.get("alternate"):
                    lines.append(pad + "else")
                    lines.extend(self._embedded_statement(node["alternate"], level, depth))
                return lines
            if kind == "SwitchStatement":
                if self.semantic_runtime:
                    return self._source_switch(node, level, depth)
                self.switch_depth += 1
                lines = [pad + "switch (" + self.expr(node.get("discriminant"), depth + 1) + ")", pad + "{"]
                cases = node.get("cases", [])
                for index, case in enumerate(cases):
                    test = case.get("test")
                    if test is None:
                        lines.append(pad + "    default:")
                    else:
                        case_text = self.expr(test, depth + 1)
                        leaf = test
                        while (leaf.get("type") == "MemberExpression" and not leaf.get("computed")
                               and leaf.get("property", {}).get("type") == "Identifier"):
                            leaf = leaf.get("object", {})
                        if leaf.get("type") in ("Identifier", "ThisExpression"):
                            # In a case label `(Enum).Value` is parsed as a
                            # parenthesized pattern. A simple qualified chain
                            # needs no receiver parentheses. Do not rewrite
                            # computed/value expressions or source strings.
                            previous = None
                            while previous != case_text:
                                previous = case_text
                                case_text = re.sub(r"\(([@A-Za-z_][\w@]*(?:\.[@A-Za-z_][\w@]*)*)\)\.", r"\1.", case_text)
                        lines.append(pad + "    case " + case_text + ":")
                    lines.append(pad + "    {")
                    body = case.get("consequent", [])
                    for child in body:
                        lines.extend(self.stmt(child, level + 2, depth + 1))
                    last = next((child for child in reversed(body) if child.get("type") not in ("EmptyStatement",)), None)
                    if index < len(cases) - 1 and (last is None or last.get("type") not in ("BreakStatement", "ReturnStatement", "ThrowStatement", "ContinueStatement")):
                        next_case = cases[index + 1].get("test")
                        if next_case is not None and next_case.get("type") == "Literal" and isinstance(next_case.get("value"), (str, int, bool)):
                            lines.append(pad + "        goto case " + self.expr(next_case, depth + 1) + ";")
                        elif next_case is None:
                            lines.append(pad + "        goto default;")
                        else:
                            self.diagnose(case, "switch_fallthrough_approximation", "Dynamic case fall-through cannot be expressed as a C# goto case", "fall-through edge omitted")
                    lines.append(pad + "    }")
                lines.append(pad + "}")
                self.switch_depth -= 1
                return lines
            if kind == "ForStatement":
                init = node.get("init")
                init_text = ""
                if init:
                    init_text = self.declaration(init, inline=True) if init.get("type") == "VariableDeclaration" else self._header_effect(init)
                test = self.condition(node["test"], depth + 1) if node.get("test") else "true"
                update = self._header_effect(node["update"]) if node.get("update") else ""
                label = self._take_loop_label()
                self.loop_depth += 1
                lines = [pad + f"for ({init_text}; {test}; {update})"]
                lines.extend(self._loop_body(node.get("body"), level, depth, label))
                self.loop_depth -= 1
                self.diagnose(node, "for_scope_approximation", "JavaScript for-loop locals are represented as dynamic C# locals", "closure capture and let-per-iteration binding differ")
                return lines
            if kind == "WhileStatement":
                label = self._take_loop_label()
                self.loop_depth += 1
                lines = [pad + "while (" + self.condition(node.get("test"), depth + 1) + ")"]
                lines.extend(self._loop_body(node.get("body"), level, depth, label))
                self.loop_depth -= 1
                if not self.semantic_runtime:
                    self.diagnose(node, "truthiness_approximation", "while test uses C# dynamic-to-bool conversion", "JavaScript truthiness conversion is not inserted")
                return lines
            if kind == "DoWhileStatement":
                label = self._take_loop_label()
                self.loop_depth += 1
                lines = [pad + "do"]
                lines.extend(self._loop_body(node.get("body"), level, depth, label))
                lines.append(pad + "while (" + self.condition(node.get("test"), depth + 1) + ");")
                self.loop_depth -= 1
                if not self.semantic_runtime:
                    self.diagnose(node, "truthiness_approximation", "do-while test uses C# dynamic-to-bool conversion", "JavaScript truthiness conversion is not inserted")
                return lines
            if kind in ("ForOfStatement", "ForInStatement"):
                left = node.get("left", {})
                names = left
                if left.get("type") == "VariableDeclaration":
                    names = left.get("declarations", [{}])[0].get("id", {})
                    variable = self._identifier_name(names, names.get("name")) if names.get("type") == "Identifier" else "__draftItem"
                else:
                    variable = self.expr(left, depth + 1)
                right = self.expr(node.get("right"), depth + 1)
                if kind == "ForInStatement":
                    right = (f'{self.semantic_runtime}.ForInKeys((object)({right}))' if self.semantic_runtime
                             else "(" + right + ").Keys")
                    if not self.semantic_runtime:
                        self.diagnose(node, "for_in_approximation", "for-in enumerates IDictionary.Keys", "JavaScript prototype enumeration is not represented")
                else:
                    if self.semantic_runtime:
                        right = f'{self.semantic_runtime}.Iterate((object)({right}))'
                    self.diagnose(node, "for_of_approximation", "for-of maps to C# foreach", "JavaScript iterator protocol is not represented")
                label = self._take_loop_label()
                self.loop_depth += 1
                if names.get('bindingId') in self.environment_bindings or self.semantic_runtime:
                    # The iteration value is copied into source storage: an existing
                    # binding keeps its value after the loop and the body may assign it.
                    item = self._temporary_name('__sourceIterationValue')
                    declared = (left.get("type") == "VariableDeclaration" and names.get('bindingId') not in self.environment_bindings
                                and self._binding_identity(names.get('bindingId')) not in self._hoisted_bindings)
                    lines = [pad + f'foreach (dynamic {item} in {right})', pad + '{',
                             pad + '    ' + ('dynamic ' if declared else '') + variable + ' = ' + item + ';']
                    lines.extend(self._loop_body(node.get('body'), level+1, depth, label))
                    lines.append(pad + '}')
                else:
                    lines = [pad + f"foreach (dynamic {variable} in {right})"]
                    lines.extend(self._loop_body(node.get("body"), level, depth, label))
                self.loop_depth -= 1
                return lines
            if kind in ("BreakStatement", "ContinueStatement") and node.get('label'):
                name = node['label'].get('name')
                entry = next((item for item in reversed(self._labels) if item['name'] == name), None)
                slot = 'break' if kind == "BreakStatement" else 'continue'
                if entry is None or slot == 'continue' and not entry['loop']:
                    self.diagnose(node, 'unsupported_statement', 'Labelled jump target is not an enclosing source statement of this function', 'statement body omitted; execution blocked')
                    return [pad + 'throw new System.NotImplementedException("Labelled source jump is unresolved");']
                entry[slot + 'Used'] = True
                return [pad + 'goto ' + entry[slot] + ';']
            if kind == "BreakStatement":
                if self._switch_targets and self._switch_targets[-1][0] == self.loop_depth:
                    return [pad + 'goto ' + self._switch_targets[-1][1] + ';']
                return [pad + "break;"]
            if kind == "ContinueStatement":
                return [pad + "continue;"]
            if kind == "TryStatement":
                if node.get("finalizer") and leaves(node["finalizer"]):
                    return self._overriding_finally(node, level, depth)
                lines = [pad + "try"]
                lines.extend(self.stmt(node.get("block"), level, depth + 1))
                handler = node.get("handler")
                if handler:
                    param = handler.get("param")
                    exception_name = self._temporary_name('__draftException')
                    lines.append(pad + "catch (System.Exception " + exception_name + ")")
                    lines.append(pad + "{")
                    if param and param.get("type") == "Identifier":
                        identity = self._binding_identity(param.get("bindingId"))
                        if self.semantic_runtime and identity is not None and identity not in self._binding_names:
                            # A catch binding may shadow an enclosing source name, which the CLR forbids.
                            self._binding_names[identity] = ('__draftCatch_' + _identifier(param.get("name")).lstrip('@') + '_'
                                                            + hashlib.sha256(str(identity).encode()).hexdigest()[:10])
                        caught = (self.semantic_runtime + ".Caught(" + exception_name + ")") if self.semantic_runtime else exception_name
                        lines.append(pad + "    dynamic " + self._identifier_name(param, param.get("name")) + " = " + caught + ";")
                    elif param:
                        lines.append(pad + "    // Draft omission: catch binding pattern " + self._comment(self.snippet(param)))
                        self.diagnose(param, "catch_pattern_approximation", "Catch destructuring binding is not reconstructed", "exception remains available as __draftException")
                    lines.extend(self.block_contents(handler.get("body", {}), level + 1))
                    lines.append(pad + "}")
                    self.diagnose(handler, "catch_approximation", "JavaScript catch receives any thrown value; C# catches System.Exception", "non-Exception JavaScript values are wrapped at emitted throw sites only")
                finalizer = node.get("finalizer")
                if finalizer:
                    lines.append(pad + "finally")
                    lines.extend(self.stmt(finalizer, level, depth + 1))
                return lines
            if kind == "LabeledStatement":
                self._label_serial += 1
                stem = str(self._label_serial) + '_' + _identifier(node.get("label", {}).get("name")).lstrip('@')
                body = node.get("body") or {}
                entry = dict(name=node.get("label", {}).get("name"), loop=body.get("type") in _LOOP_STATEMENTS,
                             **{'break': '__sourceBreak' + stem, 'continue': '__sourceContinue' + stem}, breakUsed=False, continueUsed=False)
                self._labels.append(entry)
                self._loop_label = entry if entry['loop'] else None
                try:
                    lines = self.stmt(body, level + 1, depth + 1)
                finally:
                    self._labels.pop()
                    self._loop_label = None
                self.diagnose(node, "source_label_jump", "Labelled break and continue use unique CLR labels at the statement end and loop-body end", "jumps out of a finally block remain unsupported")
                if entry['breakUsed']:
                    lines.append(pad + '    ' + entry['break'] + ': ;')
                return [pad + '{'] + lines + [pad + '}']
            if kind == "DebuggerStatement":
                self.diagnose(node, "debugger_omitted", "debugger statement retained in diagnostic only", "no debugger instruction emitted")
                return [pad + "// Draft omission: debugger; " + self._comment(self.snippet(node))]
            if kind == "FunctionDeclaration":
                if node.get('draftFunctionId') in self._hoisted_functions:
                    return []
                params, init = self.parameters(node.get("params", []), node)
                name = self._identifier_name(node.get("id", {}), node.get("id", {}).get("name", "DraftFunction"))
                marker = self._embed_marker(node)
                lines = ([pad + marker.rstrip()] if marker else [])
                lines.append(pad + "dynamic " + name + "(" + ", ".join(params) + ")")
                lines.append(pad + "{")
                body = node.get("body", {})
                with self._unadapted_frame(node):
                    lines.extend(self.function_body(body, level + 1))
                lines.append(pad + "}")
                return lines
            if kind in ("ClassDeclaration", "WithStatement", "ImportDeclaration", "ExportNamedDeclaration", "ExportDefaultDeclaration", "ReturnStatement", "YieldExpression"):
                self.diagnose(node, "unsupported_statement", f"{kind} statement is retained locally and neighboring statements continue", "statement body omitted")
                return [pad + "// Draft omission " + kind + ": " + self._comment(self.snippet(node))]
            self.diagnose(node, "unsupported_statement", f"{kind!r} statement is retained locally and neighboring statements continue", "statement body omitted")
            return [pad + "// Draft omission " + str(kind) + ": " + self._comment(self.snippet(node))]
        except (KeyError, TypeError, ValueError, RecursionError) as error:
            self.diagnose(node, "statement_renderer_recovery", f"{kind!r} statement raised {type(error).__name__}; retained source comment and continued", "only this statement omitted")
            return [pad + "// Draft omission " + str(kind) + ": " + self._comment(self.snippet(node))]

    def render(self) -> dict[str, Any]:
        function = self.ast
        if function.get("type") in ("MethodDefinition", "PropertyDefinition"):
            function = function.get("value", {})
        if function.get("type") == "FunctionDeclaration":
            body = function.get("body", {})
            params_ast = function.get("params", [])
        elif function.get("type") in ("FunctionExpression", "ArrowFunctionExpression"):
            body = function.get("body", {})
            params_ast = function.get("params", [])
        else:
            # A parent may pass the method's BlockStatement directly.
            body = function if function.get("type") == "BlockStatement" else None
            params_ast = []
        has_source_block = (isinstance(body, dict) and body.get("type") == "BlockStatement"
                            and isinstance(body.get("body"), list))
        if not has_source_block:
            self.diagnose(function, "method_body_missing", "AST input has no block body; source span retained as a diagnostic comment", "draft method has no emitted source body")
            body = {"type": "BlockStatement", "body": [], "start": function.get("start"), "end": function.get("end")}
        meta_params = self.method.get("parameters")
        if isinstance(meta_params, list) and not params_ast:
            params_ast = [({"type": "Identifier", **{key: p[key] for key in ("name", "bindingId", "_draftIdentifierTarget") if key in p}}
                           if isinstance(p, dict) else {"type": "Identifier", "name": str(p)}) for p in meta_params]
        params, setup = self.parameters(params_ast, function)
        frame_name = None
        frame_view = None
        if self.argument_frame:
            frame_name = self._temporary_name('__sourceArguments')
            frame_view = self._temporary_name('__sourceArgumentObject')
            params = ['params object[] '+frame_name]
            setup = [f'if ({frame_name} == null) {frame_name} = new object[] {{ null }};']
            if id(function) in self._argument_users:
                setup.append(f'var {frame_view} = {self.semantic_runtime}.Arguments({frame_name});')
            for index, parameter in enumerate(params_ast):
                local = self._identifier_name(parameter, parameter.get('name'))
                setup.append(f'dynamic {local} = {frame_name}.Length > {index} ? {frame_name}[{index}] : {self.undefined_value};')
            self.diagnose(function, 'source_argument_frame', 'Generated source method receives one explicit argument array; declaration and mapped calls share arity semantics', 'non-strict parameter/arguments aliasing remains separately unverified')
        original_names = set()
        for param in params_ast:
            if isinstance(param, dict):
                ident_node = param.get("left") if param.get("type") == "AssignmentPattern" else param.get("argument") if param.get("type") == "RestElement" else param
                if isinstance(ident_node, dict) and ident_node.get("type") == "Identifier":
                    original_names.add(self._identifier_name(ident_node, ident_node.get("name")))
        capture_params: list[str] = []
        captures = self.method.get("captureParameters", [])
        if isinstance(captures, list):
            for capture in captures:
                if not isinstance(capture, dict):
                    continue
                raw_target = capture.get("targetName")
                target_name = _identifier(raw_target) if isinstance(raw_target, str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", raw_target) else None
                if target_name is None:
                    self.diagnose(function, "invalid_capture_parameter", "Capture parameter has no safe targetName and was omitted", "capture reference may remain unresolved")
                    continue
                if target_name in original_names or target_name in capture_params:
                    continue
                capture_params.append(target_name)
                params.append("dynamic " + target_name)
        name, method_name_collision = self._method_name_and_collision()
        if method_name_collision:
            self.diagnose(function, "method_name_class_collision", "Method name matches its containing class and was suffixed for C# syntax", "parent mapping must use the emitted targetName")
        async_flag = bool(function.get("async") or self.method.get("async"))
        if async_flag or self._contains_type(body, "AwaitExpression"):
            self.uses_tasks = True
            return_type = "System.Threading.Tasks.Task<dynamic>"
            modifier = "async "
            self.diagnose(function, "async_approximation", "Async method is emitted as Task<dynamic>", "JavaScript Promise rejection/order semantics are unverified")
        else:
            return_type = "dynamic"
            modifier = ""
        access = self.method.get("access", "public")
        if access not in ("public", "private", "protected", "internal"):
            access = "public"
        static = bool(self.method.get("static"))
        signature = f"{access} {'static ' if static else ''}{modifier}{return_type} {name}({', '.join(params)})"
        lines = ["    {"]
        for item in setup:
            lines.append("        " + item)
        if self._has_unmapped_this(body) and static:
            self.diagnose(body, "static_this_approximation", "Static source method references this; draft retains it as C# this and may not compile", "owner/static classification may be incomplete")
        source_statements = body.get("body", [])
        if not isinstance(source_statements, list):
            source_statements = []
        source_empty = has_source_block and self._is_provably_empty_body(source_statements)
        emitted_body = []
        if frame_name: self._source_arguments.append(frame_view)
        try:
            if source_empty:
                emitted_body.append("        return "+self.undefined_value+";")
            else:
                emitted_body.extend(self.function_body(body, 2))
        finally:
            if frame_name: self._source_arguments.pop()
        meaningful = [line for line in emitted_body if line.strip() and not line.lstrip().startswith("//")]
        if not source_empty and not meaningful:
            self.diagnose(body, "empty_draft_body_blocked", "No executable statement could be rendered; emitted an explicit NotImplementedException", "prevents empty/default-success C# body")
            emitted_body.append("        throw new System.NotImplementedException(\"No source statement was renderable\");")
        elif (has_source_block and not source_empty and meaningful
              and not function.get('generator') and not self.method.get('generator')
              and not has_body_omission(self.own_diagnostics()) and normal_completion(body)):
            self.diagnose(body, 'source_normal_completion_undefined',
                          'Structured source control flow can finish normally; all emitted effects remain before its implicit undefined result',
                          'Not a recovered business success value; legacy calls without the adapter retain their null approximation')
            emitted_body.append('        return '+self.undefined_value+'; // Source normal completion: undefined.')
        elif has_source_block and not source_empty and meaningful and self.semantic_runtime and has_body_omission(self.own_diagnostics()):
            # An omitted statement means normal completion is not recovered:
            # reaching the end is an explicit failure, never an implied result.
            emitted_body.append('        throw new System.NotImplementedException("Source body contains unrendered statements; its completion value is not recovered");')
        lines.extend(emitted_body)
        lines.append("    }")
        usings = ["System", "System.Collections.Generic"]
        if self.uses_unity:
            usings.append("UnityEngine")
        if self.uses_tasks:
            usings.append("System.Threading.Tasks")
        if self.uses_linq:
            usings.append("System.Linq")
        return {"source": signature + "\n" + "\n".join(lines), "usings": sorted(set(usings)),
                "diagnostics": self.diagnostics, "approximateTypes": sorted(self.approx_types),
                "members": sorted(self.members), "emittedName": name.lstrip("@"),
                "embeddedFunctions": self.embedded_functions,
                "captureParameters": capture_params,
                "sourceSpan": self.method.get("sourceBytes"), "sourceExecuted": False,
                "draftOnly": True}

    def _contains_type(self, node: Any, kind: str) -> bool:
        if isinstance(node, dict):
            if node.get("type") == kind:
                return True
            return any(self._contains_type(value, kind) for key, value in node.items() if key not in ("start", "end"))
        if isinstance(node, list):
            return any(self._contains_type(value, kind) for value in node)
        return False

    def _has_unmapped_this(self, node: Any) -> bool:
        if isinstance(node, dict):
            if node.get("type") == "ThisExpression":
                return _qualified_identifier(node.get("_draftStaticThisOwner")) is None
            mapping = node.get("_draftMember")
            if node.get("type") == "MemberExpression" and isinstance(mapping, dict) and mapping.get("receiver") == "static_owner":
                return any(self._has_unmapped_this(value) for key, value in node.items() if key not in ("object", "start", "end"))
            return any(self._has_unmapped_this(value) for key, value in node.items() if key not in ("start", "end"))
        if isinstance(node, list):
            return any(self._has_unmapped_this(value) for value in node)
        return False

    def _expr_atom(self, node, depth, kind):
        """Module function references, identifiers, this, literals, array and object expressions."""
        if kind == 'SourceModuleFunctionReference':
            target = self.method.get('moduleReferences', {}).get(node.get('moduleFunctionId'), {})
            cls = _qualified_identifier(target.get('targetClass'))
            parent = _qualified_identifier(target.get('parentEnvironment'))
            if not self.semantic_runtime or not cls or not parent:
                return _Rendered(self._unknown_expression(node, 'Module closure environment is unresolved'))
            return _Rendered('((dynamic)' + cls + '.Create(' + parent + '))')
        if kind == "Identifier":
            name = node.get("name")
            for binding, target in reversed(self._source_self):
                if binding is not None and binding == self._binding_identity(node.get('bindingId')):
                    return _Rendered('((dynamic)' + target + ')')
            if node.get('bindingId') in self.environment_bindings:
                return _Rendered(self.environment_bindings[node['bindingId']])
            if name == 'arguments' and not node.get('bindingId') and self._source_arguments:
                return (_Rendered('((dynamic)' + self._source_arguments[-1] + ')' if self._source_arguments[-1]
                        else self._unknown_expression(node, 'Own arguments frame is unresolved for this function form')))
            raw_target = node.get("_draftIdentifierTarget")
            target = _identifier(raw_target) if isinstance(raw_target, str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", raw_target) else None
            if target:
                return _Rendered(target)
            if raw_target is not None:
                self.diagnose(node, "invalid_identifier_target", "Injected identifier target is not a safe C# symbol path; source name is retained", "identifier target mapping ignored")
            if self.semantic_runtime and node.get("bindingId") in self.program_bindings and isinstance(name, str):
                # A script-level declaration is a property of the global object.
                return _Rendered(self._global_reference(node, name))
            has_binding = node.get("bindingId") is not None or bool(node.get("bindingAmbiguous"))
            if name == "undefined" and not has_binding:
                if self.semantic_runtime:
                    self.diagnose(node, 'source_undefined_value', 'Undefined has a stable identity distinct from null', 'arithmetic/object coercion contracts remain separately verified')
                    return _Rendered(self.undefined_value)
                self.diagnose(node, "undefined_approximation", "JavaScript undefined is approximated as C# null", "undefined-to-null")
                return _Rendered("null")
            if name == "NaN" and not has_binding:
                return _Rendered("double.NaN")
            if name == "Infinity" and not has_binding:
                return _Rendered("double.PositiveInfinity")
            if name == 'Object' and not has_binding and self.semantic_runtime:
                self.diagnose(node,'source_object_intrinsic','Object is a shared callable with own-property, descriptor and prototype operations',
                              'native/exotic objects, symbols and rejected non-strict writes require separate contracts')
                return _Rendered(self.semantic_runtime+'.ObjectConstructor')
            if not isinstance(name, str):
                return _Rendered(self._unknown_expression(node, "identifier has no name"))
            if self.semantic_runtime and not has_binding:
                return _Rendered(self._global_reference(node, name))
            return _Rendered(self._identifier_name(node, name))
        if kind == "ThisExpression":
            if self._source_receivers:
                return (_Rendered(self._source_receivers[-1] if self._source_receivers[-1]
                        else self._unknown_expression(node, 'Own receiver frame is unresolved for this function form')))
            static_owner = _qualified_identifier(node.get("_draftStaticThisOwner"))
            if static_owner:
                return _Rendered(static_owner)
            if node.get("_draftStaticThisOwner") is not None:
                self.diagnose(node, "invalid_static_this_owner", "Injected static-this owner is not a safe qualified C# name; source this is retained", "static receiver may still be invalid in this context")
            return _Rendered("this")
        if kind == "Literal":
            value = node.get("value")
            pattern = node.get('regex')
            if isinstance(pattern, dict) and isinstance(pattern.get('pattern'), str) and self.semantic_runtime:
                self.diagnose(node, 'source_pattern_literal', 'Pattern literal creates a fresh pattern object with source flags',
                              'pattern syntax is translated to the CLR engine; sticky matching and lookbehind differences remain separate contracts')
                return (_Rendered(self.semantic_runtime + '.RegExp(' + json.dumps(pattern['pattern'], ensure_ascii=True) + ', '
                        + json.dumps(pattern.get('flags') or '', ensure_ascii=True) + ')'))
            if value is None:
                return _Rendered("null")
            if value is True:
                return _Rendered("true")
            if value is False:
                return _Rendered("false")
            if isinstance(value, str):
                return _Rendered(json.dumps(value, ensure_ascii=True))
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
                    return _Rendered("double.NaN" if value != value else ("double.NegativeInfinity" if value < 0 else "double.PositiveInfinity"))
                if self.semantic_runtime and isinstance(value, int) and not -2147483648 <= value <= 2147483647:
                    # Source numbers are binary64; a CLR integer literal of this size would not be.
                    return _Rendered(repr(float(value)))
                return _Rendered(repr(value))
            return _Rendered(self._unknown_expression(node, "literal kind is unsupported"))
        if kind == "ArrayExpression":
            self.uses_generic = True
            values = []
            for element in node.get("elements", []):
                if element is None:
                    if self.semantic_runtime:
                        values.append(self.semantic_runtime + "Array.Hole")
                    else:
                        values.append("null")
                        self.diagnose(node, "array_hole_approximation", "Sparse array hole is represented as an explicit empty value", "sparse-array-hole-to-null")
                elif element.get("type") == "SpreadElement":
                    values.append(self._unknown_expression(element, "spread element is not expanded"))
                else:
                    values.append(self.expr(element, depth + 1))
            if self.semantic_runtime:
                # Static element types keep the initializer bound to List.Add
                # instead of the array's own dynamic member lookup.
                return _Rendered("((dynamic)new " + self.semantic_runtime + "Array { " + ", ".join("(object)(" + value + ")" for value in values) + " })")
            return _Rendered("new System.Collections.Generic.List<dynamic> { " + ", ".join(values) + " }")
        if kind == "ObjectExpression":
            self.uses_generic = True
            pairs = []
            for prop in node.get("properties", []):
                if self.semantic_runtime and prop.get("type") in ("SpreadElement", "Property"):
                    # Accessors, computed keys and spreads are own-property
                    # definitions in source order, like ordinary entries.
                    member = self.semantic_runtime + 'Member.'
                    if prop["type"] == "SpreadElement":
                        pairs.append('{ ' + member + 'Spread, (object)(' + self.expr(prop.get("argument"), depth + 1) + ') }')
                        continue
                    key_node = prop.get("key", {})
                    if prop.get("computed"):
                        quoted = '(object)(' + self.expr(key_node, depth + 1) + ')'
                    else:
                        key = key_node.get("name") if key_node.get("type") == "Identifier" else key_node.get("value")
                        if isinstance(key, bool) or key is None:
                            key = 'null' if key is None else str(key).lower()
                        elif isinstance(key, float) and key == int(key) and abs(key) < 1e21:
                            key = str(int(key))
                        quoted = json.dumps(key if isinstance(key, str) else str(key), ensure_ascii=True)
                    value = self.expr(prop.get("value"), depth + 1)
                    kind_name = prop.get("kind", "init")
                    if kind_name in ("get", "set"):
                        pairs.append('{ ' + member + ('Get' if kind_name == 'get' else 'Set') + ', ' + quoted + ', (object)(' + value + ') }')
                    else:
                        pairs.append('{ ' + quoted + ', (object)(' + value + ') }')
                    continue
                if prop.get("type") != "Property" or prop.get("kind", "init") != "init" or prop.get("method") or prop.get("computed"):
                    self.diagnose(prop, "object_member_approximation", "Computed, accessor, spread, or method property is retained only as a localized placeholder", "object entries include only ordinary key/value pairs")
                    continue
                key_node = prop.get("key", {})
                key = key_node.get("name") if key_node.get("type") == "Identifier" else key_node.get("value")
                if not isinstance(key, str):
                    key = str(key)
                value = self.expr(prop.get("value"), depth + 1)
                quoted = json.dumps(key, ensure_ascii=True)
                pairs.append(('{ ' + quoted + ', (object)(' + value + ') }') if self.semantic_runtime
                             else ('[' + quoted + '] = ' + value))
            if self.semantic_runtime:
                self.diagnose(node, 'source_record_adapter', 'Own data properties share named/indexed storage and ordinary function calls receive the source object', 'prototype inheritance, descriptors and unsupported object entries remain separate contracts')
                # Collection Add defines own data properties; an index setter
                # would incorrectly invoke a setter on Object.prototype.
                return _Rendered('((dynamic)new ' + self.semantic_runtime + 'Object { ' + ', '.join(pairs) + ' })')
            return _Rendered("new System.Collections.Generic.Dictionary<string, dynamic> { " + ", ".join(pairs) + " }")

    def _expr_access(self, node, depth, kind):
        """Member, call and new expressions."""
        if kind == "MemberExpression":
            if (self.semantic_runtime and id(node) not in self._write_targets and not node.get('_draftMember')
                    and ((not node.get('computed') and node.get('property', {}).get('name') == 'length')
                         or (node.get('computed') and node.get('property', {}).get('type') == 'Literal' and node['property'].get('value') == 'length'))):
                return _Rendered(f'{self.semantic_runtime}.Length((object)({self.expr(node.get("object"), depth+1)}))')
            if (self._source_arguments and _is_unambiguous_global_identifier(node.get('object', {}))
                    and node['object'].get('name') == 'arguments'):
                self.diagnose(node, 'source_arguments_object', 'Arguments has indexed own properties and a non-enumerable length; missing indices use the shared undefined value', 'non-strict parameter aliasing and callee/caller contracts remain unverified')
                if not node.get('computed') and node.get('property', {}).get('name') in ('callee', 'caller'):
                    return _Rendered(self._unknown_expression(node, 'Strictness-sensitive arguments callee/caller contract is unresolved'))
            mapping = node.get("_draftMember")
            unresolved = node.get("_draftUnresolvedMember")
            prop = node.get("property", {})
            if isinstance(mapping, dict):
                if mapping.get('receiver') == 'source_record':
                    obj = self.expr(node.get('object'), depth + 1)
                    if node.get('computed'):
                        return _Rendered(f'({obj})[{self.expr(prop, depth + 1)}]')
                    name = mapping['name']
                    if self.semantic_runtime and id(node) not in self._write_targets and name in _PRIMITIVE_METHODS:
                        return _Rendered(f'{self.semantic_runtime}.GetNamed((object)({obj}), {json.dumps(name, ensure_ascii=True)})')
                    if self.semantic_runtime and _identifier(name).lstrip('@') != name:
                        key = json.dumps(name, ensure_ascii=True)
                        if id(node) in self._write_targets:
                            return _Rendered(f'({obj})[{key}]')
                        return _Rendered(f'{self.semantic_runtime}.Index((object)({obj}), (object)({key}))')
                    return _Rendered(f'({obj}).{_identifier(mapping["name"])}')
                target_name = _target_identifier({}, mapping.get("name")) if isinstance(mapping.get("name"), str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", mapping.get("name")) else None
                receiver = mapping.get("receiver")
                if target_name and receiver == "static_owner":
                    owner = _qualified_identifier(mapping.get("ownerClass"))
                    if owner:
                        return _Rendered(owner + "." + target_name)
                elif target_name and receiver == "source":
                    return _Rendered(f"({self.expr(node.get('object'), depth + 1)}).{target_name}")
                self.diagnose(node, "invalid_member_mapping", "Injected member mapping is incomplete or unsafe; source receiver/member is retained", "member target mapping ignored")
            if unresolved is not None:
                reason = unresolved.get("reason") if isinstance(unresolved, dict) else str(unresolved)
                self.diagnose(node, "unresolved_member_mapping", f"Member mapping unresolved: {reason or 'unspecified'}; original receiver and member are retained", "source-shaped member may not exist in target")
            obj = self.expr(node.get("object"), depth + 1)
            if obj == "null":
                obj = "(dynamic)null"  # A literal null receiver fails when evaluated, as in source.
            if node.get("computed"):
                if isinstance(mapping, dict):
                    target_name = _target_identifier({}, mapping.get("name")) if isinstance(mapping.get("name"), str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", mapping.get("name")) else None
                    receiver = mapping.get("receiver")
                    if target_name and receiver == "source":
                        return _Rendered(f"({obj}).{target_name}")
                    if target_name and receiver == "static_owner":
                        owner = _qualified_identifier(mapping.get("ownerClass"))
                        if owner:
                            return _Rendered(owner + "." + target_name)
                if self.semantic_runtime and id(node) not in self._write_targets:
                    return _Rendered(f"{self.semantic_runtime}.Index((object)({obj}), (object)({self.expr(prop, depth + 1)}))")
                return _Rendered(f"({obj})[{self.expr(prop, depth + 1)}]")
            name = prop.get("name") if isinstance(prop, dict) else None
            if not isinstance(name, str):
                return _Rendered(self._unknown_expression(node, "member name is not static"))
            original_object = node.get("object")
            static_this_owner = (_qualified_identifier(original_object.get("_draftStaticThisOwner"))
                                 if isinstance(original_object, dict) and original_object.get("type") == "ThisExpression"
                                 else None)
            if unresolved is not None and static_this_owner and not node.get("computed"):
                return _Rendered(static_this_owner + "." + _identifier(name))
            obj_node = node.get("object", {})
            is_global_obj = _is_unambiguous_global_identifier(obj_node)
            type_receiver = _qualified_identifier(node.get("_draftTypeReceiver"))
            if type_receiver:
                return _Rendered(type_receiver + "." + _identifier(name))
            if self.semantic_runtime and name == "constructor" and id(node) not in self._write_targets:
                return _Rendered(f'{self.semantic_runtime}.ConstructorOf((object)({obj}))')
            if (self.semantic_runtime and id(node) not in self._write_targets
                    and (name in _PRIMITIVE_METHODS
                         or (obj_node.get('type') == 'Literal' and not obj_node.get('regex')))):
                # Values may be CLR primitives even when the source receiver is a
                # variable. Preserve extracted prototype functions and missing
                # properties without asking the C# binder for e.g. string.split.
                return _Rendered(f'{self.semantic_runtime}.GetNamed((object)({obj}), {json.dumps(name, ensure_ascii=True)})')
            if (self.semantic_runtime and is_global_obj and obj_node.get("name") == "globalThis"
                    and _identifier(name).lstrip('@') != name):
                return _Rendered(f'({obj})[{json.dumps(name, ensure_ascii=True)}]')
            if self.semantic_runtime and _identifier(name).lstrip('@') != name:
                key = json.dumps(name, ensure_ascii=True)
                if id(node) in self._write_targets:
                    return _Rendered(f'({obj})[{key}]')
                return _Rendered(f'{self.semantic_runtime}.Index((object)({obj}), (object)({key}))')
            if not self.semantic_runtime and is_global_obj and obj_node.get("name") == "Math":
                return _Rendered("System.Math." + _MATH.get(name, _identifier(name)))
            if not self.semantic_runtime and is_global_obj and obj_node.get("name") == "cc":
                return _Rendered("cc." + _identifier(name))
            return _Rendered(f"({obj}).{_identifier(name)}")
        if kind == "CallExpression":
            callee = node.get("callee", {})
            args = [self.expr(arg, depth + 1) if arg.get("type") != "SpreadElement" else self._unknown_expression(arg, "spread call argument") for arg in node.get("arguments", [])]
            target = node.get('_draftCallTarget')
            if isinstance(target, dict):
                owner = _qualified_identifier(target.get('ownerClass'))
                method = self._safe_target(target.get('name'))
                if owner and method:
                    arguments = self._argument_array(args) if self.semantic_runtime and target.get('argumentArray') else ', '.join(args)
                    return _Rendered(owner + '.' + method + '(' + arguments + ')')
            typed = _component_calls.get()
            member = callee.get('property', {}) if callee.get('type') == 'MemberExpression' and not callee.get('computed') else {}
            call = typed.get(member.get('start')) if typed and self.semantic_runtime else None
            mapping = callee.get('_draftMember')
            if (call and call['name'] == member.get('name') and _identifier(call['name']).lstrip('@') == call['name']
                    and not callee.get('_draftTypeReceiver') and not node.get('optional')
                    and (not isinstance(mapping, dict) or not mapping or mapping.get('receiver') == 'source_record')
                    and all(arg.get('type') != 'SpreadElement' for arg in node.get('arguments', []))):
                # The JavaScript member call, marked with the component class the receiver is proven to be.
                return (_Rendered(f'/* source-call:{call["uuid"]}.{call["name"]}@{member["start"]} */'
                        f'{self.semantic_runtime}.InvokeMember((object)({self.expr(callee["object"], depth + 1)}), '
                        f'{json.dumps(call["name"])}, {self._argument_array(args)})'))
            if (self.semantic_runtime and callee.get('type') == 'MemberExpression' and not callee.get('computed')
                    and not callee.get('_draftTypeReceiver')
                    and (not isinstance(callee.get('_draftMember'), dict) or not callee['_draftMember']
                         or callee['_draftMember'].get('receiver') == 'source_record')):
                mapping = callee.get('_draftMember') if isinstance(callee.get('_draftMember'), dict) else {}
                name = mapping.get('name', callee.get('property', {}).get('name'))
                if isinstance(name, str) and _identifier(name).lstrip('@') != name:
                    receiver = self._temporary_name('__sourceMemberReceiver')
                    function = self._temporary_name('__sourceMemberFunction')
                    obj = self.expr(callee['object'], depth + 1)
                    key = json.dumps(name, ensure_ascii=True)
                    return (_Rendered(f'((System.Func<dynamic>)(() => {{ dynamic {receiver} = {obj}; '
                            f'object {function} = {self.semantic_runtime}.Index((object)({receiver}), (object)({key})); '
                            f'return {self.semantic_runtime}.CallFunction({function}, (object)({receiver}), {self._argument_array(args)}); }}))()'))
            if self.semantic_runtime and callee.get('type') == 'MemberExpression' and callee.get('computed'):
                return (_Rendered(f'{self.semantic_runtime}.InvokeKey((object)({self.expr(callee["object"], depth+1)}), '
                        f'(object)({self.expr(callee["property"], depth+1)}), ' + self._argument_array(args) + ')'))
            if (self.semantic_runtime and callee.get('type') == 'MemberExpression' and not callee.get('computed')
                    and isinstance(callee.get('_draftMember'), dict)
                    and callee['_draftMember'].get('receiver') == 'source_record'
                    and callee['_draftMember'].get('name') in _PRIMITIVE_METHODS):
                return (_Rendered(f'{self.semantic_runtime}.InvokeMember((object)({self.expr(callee["object"], depth + 1)}), '
                        + json.dumps(callee['_draftMember']['name']) + ', ' + self._argument_array(args) + ')'))
            root_binding = self._binding_identity((self.ast.get('id') or {}).get('bindingId'))
            if (self.argument_frame and root_binding and callee.get('type') == 'Identifier'
                    and self._binding_identity(callee.get('bindingId')) == root_binding):
                return _Rendered(self.expr(callee, depth + 1) + '(' + self._argument_array(args) + ')')
            if node.get('draftBoundLiteralCall') and callee.get('type') == 'MemberExpression' and callee.get('object', {}).get('type') in ('FunctionExpression', 'ArrowFunctionExpression'):
                if self._can_adapt_function(callee['object']):
                    return (_Rendered('((' + self.semantic_runtime + 'Function)(' + self.expr(callee['object'], depth + 1) + ')).InvokeArray((object)(' + args[0] + '), new object[] {' + ', '.join(args[1:]) + '})'))
                self.diagnose(node, 'literal_callback_receiver', 'Literal callback .call(this) keeps the proven enclosing receiver and exact argument count', 'receiver is captured by the generated C# delegate')
                return _Rendered(self.expr(callee['object'], depth + 1) + '(' + ', '.join(args[1:]) + ')')
            if callee.get("type") == "MemberExpression" and not callee.get("computed") and not callee.get("_draftMember") and not callee.get("_draftUnresolvedMember"):
                obj = callee.get("object", {})
                prop = callee.get("property", {}).get("name")
                obj_unbound = _is_unambiguous_global_identifier(obj)
                # With the shared runtime, console is part of the language library and
                # engine log calls belong to the host: both resolve on the global object.
                if not self.semantic_runtime and obj_unbound and obj.get('name') in ('cc', 'console'):
                    mapped = {'log': 'Log', 'warn': 'LogWarning', 'error': 'LogError'}
                    if obj.get('name') == 'console':
                        mapped.update(info='Log', debug='Log')
                    if prop in mapped:
                        # Fully qualified adapter calls need no namespace import;
                        # adding UnityEngine would make source Object/Random ambiguous.
                        values = self._temporary_name('__draftLogArgs')
                        self.diagnose(node, 'platform_log_arguments_approximation',
                                      'All source log arguments are evaluated once in order before a single Unity log call',
                                      'Multiple values use space-separated .NET formatting, not browser printf/object inspection; legacy calls without the shared adapter retain a null result')
                        return (_Rendered('((global::System.Func<dynamic>)(() => { object[] ' + values
                                + ' = new object[] { ' + ', '.join(args) + ' }; '
                                + 'global::UnityEngine.Debug.' + mapped[prop] + '(' + values
                                + '.Length == 1 ? ' + values + '[0] : (object)global::System.String.Join(" ", ' + values
                                + ')); return '+self.undefined_value+'; }))()'))
                if not self.semantic_runtime and obj_unbound and obj.get("name") == "Math" and isinstance(prop, str):
                    if prop == "random":
                        self.uses_unity = True
                        self.diagnose(node, "math_random_approximation", "Math.random maps to UnityEngine.Random.value", "Unity random source differs from JavaScript Math.random")
                        return _Rendered("UnityEngine.Random.value")
                    if prop in _MATH:
                        return _Rendered("System.Math." + _MATH[prop] + "(" + ", ".join(args) + ")")
                if not self.semantic_runtime and obj_unbound and obj.get("name") == "cc" and isinstance(prop, str):
                    if prop == "isValid" and args:
                        self.diagnose(node, "cc_is_valid_approximation", "cc.isValid is approximated by a null check", "Unity destroyed-object semantics are not included")
                        return _Rendered("(" + args[0] + " != null)")
                    if prop in ("v2", "v3"):
                        self.uses_unity = True
                        target = "Vector2" if prop == "v2" else "Vector3"
                        if self.semantic_runtime and len(args) == (2 if prop == 'v2' else 3):
                            self.diagnose(node, 'unity_vector_numeric_arguments', 'Source numeric arguments are evaluated once in order and narrowed explicitly to Unity vector float components', 'Copy/default overloads and nonprimitive coercion remain separate contracts; Unity components use float precision')
                            args = [f'(float){self.semantic_runtime}.PrimitiveNumber((object)({arg}))' for arg in args]
                        return _Rendered("new UnityEngine." + target + "(" + ", ".join(args) + ")")
                    self.diagnose(node, "unmapped_cc_api", f"cc.{prop} has no approved Unity API mapping", "retained as a source-shaped call; target API may be missing")
            if self.semantic_runtime and callee.get('_draftMember', {}).get('argumentArray'):
                return _Rendered(self.expr(callee, depth + 1) + '(' + self._argument_array(args) + ')')
            if (self.semantic_runtime and callee.get("type") == "MemberExpression" and not callee.get("computed")
                    and not callee.get("_draftMember") and not callee.get("_draftTypeReceiver")
                    and callee.get("object", {}).get("type") != "Super"
                    and (callee.get("property", {}).get("name") == "length"
                         or (callee.get("object", {}).get("type") != "ThisExpression"
                             and (callee.get("property", {}).get("name") in _PRIMITIVE_METHODS
                                  or callee.get("property", {}).get("name") == "constructor")))):
                return (_Rendered(f'{self.semantic_runtime}.InvokeMember((object)({self.expr(callee["object"], depth + 1)}), '
                        + json.dumps(callee["property"]["name"]) + ', ' + self._argument_array(args) + ')'))
            return _Rendered(self.expr(callee, depth + 1) + "(" + ", ".join(args) + ")")
        if kind == "NewExpression":
            callee = node.get("callee", {})
            arguments = node.get("arguments", [])
            if self.semantic_runtime and (node.get('_draftValueConstruction') or self._can_adapt_function(callee)
                    or _is_unambiguous_global_identifier(callee) and callee.get('name') == 'Object'
                    or callee.get('type') in ('SourceModuleFunctionReference','ThisExpression','CallExpression','ConditionalExpression','SequenceExpression')):
                self.diagnose(node, 'source_constructor_value', 'Generated CLR constructor callable creates a fresh receiver and preserves source argument, initializer and returned-object order', 'prototype descriptors, native engine inheritance and unresolved callees remain separate contracts')
                return (_Rendered(f'{self.semantic_runtime}.Construct((object)({self.expr(callee, depth+1)}), '
                        + self._argument_array([self.expr(arg, depth+1) for arg in arguments]) + ')'))
            # A callee already recovered as a CLR type keeps native construction.
            member = callee.get('_draftMember')
            recovered_type = (callee.get('_draftIdentifierTarget') if callee.get('type') == 'Identifier'
                              else callee.get('_draftTypeReceiver')
                              or isinstance(member, dict) and member.get('receiver') == 'static_owner')
            if self.semantic_runtime and not recovered_type:
                self.diagnose(node, 'source_constructor_value', 'Construction goes through the shared constructor adapter with source argument order', 'host constructors require a registered constructor contract')
                return (_Rendered(f'{self.semantic_runtime}.Construct((object)({self.expr(callee, depth+1)}), '
                        + self._argument_array([self.expr(arg, depth+1) if arg.get("type") != "SpreadElement" else self._unknown_expression(arg, "spread constructor argument") for arg in arguments]) + ')'))
            collection = callee.get("name") if _is_unambiguous_global_identifier(callee) else None
            if collection in ("Array", "Map", "Set"):
                self.uses_generic = True
                spread = any(isinstance(arg, dict) and arg.get("type") == "SpreadElement" for arg in arguments)
                if spread or (collection in ("Map", "Set") and len(arguments) > 1):
                    evaluated = []
                    for arg in arguments:
                        if isinstance(arg, dict) and arg.get("type") == "SpreadElement":
                            self.diagnose(arg, "collection_spread_approximation", f"Spread argument to {collection} is evaluated but not expanded", "collection constructor throws after all arguments are evaluated")
                            evaluated.append(self.expr(arg.get("argument"), depth + 1))
                        else:
                            evaluated.append(self.expr(arg, depth + 1))
                    self.diagnose(node, "unknown_collection_constructor_shape", f"JavaScript {collection} constructor shape is not modeled; every argument is evaluated before an explicit throw", "collection construction omitted after preserving argument evaluation")
                    prelude = " ".join(f"dynamic __draftArg{i} = {value};" for i, value in enumerate(evaluated))
                    return _Rendered(f"((System.Func<dynamic>)(() => {{ {prelude} throw new System.NotImplementedException(\"Unsupported {collection} constructor shape\"); }}))()")
                args = [self.expr(arg, depth + 1) for arg in arguments]
                self.diagnose(node, "collection_constructor_approximation", f"JavaScript {collection} is lowered to a .NET generic collection with argument evaluation retained", "iteration, ordering, equality, coercion, or size limits may differ")
                if collection == "Array":
                    if not args:
                        return _Rendered("new System.Collections.Generic.List<dynamic>()")
                    if len(args) > 1:
                        return _Rendered("new System.Collections.Generic.List<dynamic> { " + ", ".join(args) + " }")
                    self.uses_linq = True
                    return (
                        _Rendered("((System.Func<dynamic>)(() => { dynamic __draftArrayArg = " + args[0] + "; "
                        "if (__draftArrayArg is byte || __draftArrayArg is sbyte || __draftArrayArg is short || __draftArrayArg is ushort || __draftArrayArg is int || __draftArrayArg is uint || __draftArrayArg is long || __draftArrayArg is ulong || __draftArrayArg is float || __draftArrayArg is double || __draftArrayArg is decimal) { "
                        "double __draftArrayLength = System.Convert.ToDouble(__draftArrayArg); "
                        "if (__draftArrayLength < 0 || __draftArrayLength > 1000000 || System.Math.Truncate(__draftArrayLength) != __draftArrayLength) throw new System.ArgumentOutOfRangeException(\"Array length\"); "
                        "return System.Linq.Enumerable.Repeat<dynamic>(null, (int)__draftArrayLength).ToList(); } "
                        "return new System.Collections.Generic.List<dynamic> { __draftArrayArg }; }))()")
                    )
                if collection == "Map":
                    if not args:
                        return _Rendered("new System.Collections.Generic.Dictionary<dynamic, dynamic>()")
                    return (
                        _Rendered("((System.Func<dynamic>)(() => { dynamic __draftMapSource = " + args[0] + "; "
                        "var __draftMap = new System.Collections.Generic.Dictionary<dynamic, dynamic>(); "
                        "if (__draftMapSource == null) return __draftMap; "
                        "foreach (dynamic __draftPair in (System.Collections.IEnumerable)__draftMapSource) __draftMap[__draftPair[0]] = __draftPair[1]; "
                        "return __draftMap; }))()")
                    )
                if not args:
                    return _Rendered("new System.Collections.Generic.HashSet<dynamic>()")
                return (
                    _Rendered("((System.Func<dynamic>)(() => { dynamic __draftSetSource = " + args[0] + "; "
                    "var __draftSet = new System.Collections.Generic.HashSet<dynamic>(); "
                        "if (__draftSetSource == null) return __draftSet; "
                    "foreach (dynamic __draftSetItem in (System.Collections.IEnumerable)__draftSetSource) __draftSet.Add(__draftSetItem); "
                    "return __draftSet; }))()")
                )
            args = [self.expr(arg, depth + 1) for arg in arguments]
            return _Rendered("new " + self.expr(callee, depth + 1) + "(" + ", ".join(args) + ")")

    def _expr_operator(self, node, depth, kind):
        """Binary, logical, assignment, update, unary, conditional and sequence expressions."""
        if kind == "BinaryExpression":
            op = node.get("operator")
            left_node, right_node = node.get("left"), node.get("right")
            left, right = self.expr(left_node, depth + 1), self.expr(right_node, depth + 1)
            if op == "/" and self._is_plain_int32_literal(left_node) and self._is_plain_int32_literal(right_node):
                left = "((double)(" + left + "))"
            if op == "**":
                if self.semantic_runtime:
                    return _Rendered(f"{self.semantic_runtime}.Exponent((object)({left}), (object)({right}))")
                return _Rendered(f"System.Math.Pow({left}, {right})")
            if self.semantic_runtime and op in ('&', '|', '^', '<<', '>>', '>>>'):
                self.diagnose(node, 'source_numeric_bitwise', 'Primitive operands use source modulo-32-bit conversion and masked shift counts', 'BigInt and object coercion remain explicit unsupported contracts')
                return _Rendered(f'{self.semantic_runtime}.Bitwise((object)({left}), (object)({right}), {json.dumps(op)})')
            if op == "instanceof":
                if self.semantic_runtime and (node.get('_draftValueInstanceOf')
                        or right_node.get('type') == 'Identifier' and not right_node.get('_draftIdentifierTarget')
                        or right_node.get('type') in ('CallExpression','ConditionalExpression','SequenceExpression','MemberExpression','ThisExpression')):
                    return _Rendered(f'{self.semantic_runtime}.InstanceOf((object)({left}), (object)({right}))')
                self.diagnose(node, "instanceof_approximation", "JavaScript instanceof is represented by C# pattern matching", "prototype chain semantics differ")
                leaf = right_node
                while (isinstance(leaf, dict) and leaf.get("type") == "MemberExpression"
                       and not leaf.get("computed")
                       and leaf.get("property", {}).get("type") == "Identifier"):
                    leaf = leaf.get("object")
                if isinstance(leaf, dict) and leaf.get("type") == "Identifier":
                    # Type syntax cannot contain value-receiver parentheses.
                    # Keep computed/call receivers untouched: they need runtime
                    # constructor semantics, not a guessed qualified type.
                    previous = None
                    while previous != right:
                        previous = right
                        right = re.sub(r"\(([@A-Za-z_][\w@]*(?:\.[@A-Za-z_][\w@]*)*)\)\.", r"\1.", right)
                return _Rendered(f"({left} is {right})")
            if op == "in":
                if self.semantic_runtime:
                    self.diagnose(node, 'source_property_membership', 'Membership follows the recovered own/prototype data-property chain', 'unrecovered native object and descriptor contracts remain explicit')
                    return _Rendered(f'{self.semantic_runtime}.HasProperty((object)({right}), (object)({left}))')
                self.diagnose(node, "in_approximation", "JavaScript property membership is represented by IDictionary.ContainsKey", "prototype-chain membership is not represented")
                return _Rendered(f"(({right}) is System.Collections.IDictionary __draftDict && __draftDict.Contains({left}))")
            if op in ('==', '!=') and self.semantic_runtime:
                self.diagnose(node, 'source_primitive_equality', 'Nullish, boolean and primitive numeric/string equality is shared', 'object-to-primitive and radix string coercions remain explicit unsupported contracts')
                return _Rendered(('!' if op == '!=' else '') + f'{self.semantic_runtime}.LooseEqual((object)({left}), (object)({right}))')
            if op in ("===", "!=="):
                if self.semantic_runtime:
                    self.diagnose(node, 'source_strict_equality', 'Primitive strict equality and object identity avoid CLR overloads and mixed-number representation differences', 'object-to-primitive coercion belongs to loose equality, not strict equality')
                    return _Rendered(('!' if op == '!==' else '') + f'{self.semantic_runtime}.StrictEqual((object)({left}), (object)({right}))')
                self.diagnose(node, "strict_equality_approximation", f"JavaScript {op} maps to C# { _BINARY[op] }", "dynamic binder/type coercion may differ")
            if op not in _BINARY:
                return _Rendered(self._unknown_expression(node, f"binary operator {op!r} has no renderer"))
            # Two literal operands keep the CLR operator only where it cannot overflow.
            if self.semantic_runtime and op in _RUNTIME_BINARY and not (
                    op not in ('+', '-', '*')
                    and self._is_plain_int32_literal(left_node) and self._is_plain_int32_literal(right_node)):
                return _Rendered(f"{self.semantic_runtime}.{_RUNTIME_BINARY[op]}((object)({left}), (object)({right}))")
            return _Rendered(f"({left} {_BINARY[op]} {right})")
        if kind == "LogicalExpression":
            op = node.get("operator")
            if op not in ("&&", "||", "??"):
                return _Rendered(self._unknown_expression(node, f"logical operator {op!r} has no renderer"))
            if self.semantic_runtime:
                left, right = self.expr(node.get('left'), depth + 1), self.expr(node.get('right'), depth + 1)
                temporary = self._temporary_name('__draftLogicalLeft')
                test = (f'!{self.semantic_runtime}.IsNullish({temporary})' if op == '??'
                        else f'{self.semantic_runtime}.Truth({temporary})')
                yes, no = (right, temporary) if op == '&&' else (temporary, right)
                self.diagnose(node, 'source_short_circuit_value', 'Both operand values and lazy right-side evaluation are preserved by the shared expression adapter', 'unresolved native operands remain separate contracts')
                # A pattern temporary evaluates the left once and keeps an
                # awaited right expression in its original async context.
                return _Rendered(f'(((object)({left}) is var {temporary} && {test}) ? (dynamic)({yes}) : (dynamic)({no}))')
            if op == "??":
                self.diagnose(node, "nullish_approximation", "Nullish coalescing is represented by C# null-coalescing", "JavaScript undefined and null are both represented as null")
                op = "??"
            else:
                self.diagnose(node, "truthiness_approximation", f"JavaScript {op} is represented by C# boolean short-circuit", "JavaScript truthiness conversion is not inserted")
            return _Rendered(f"({self.expr(node.get('left'), depth + 1)} {op} {self.expr(node.get('right'), depth + 1)})")
        if kind == "AssignmentExpression" and self.semantic_runtime and node.get("operator", "=") != "=":
            return _Rendered(self._source_compound_assignment(node, depth))
        if kind == "UpdateExpression" and self.semantic_runtime:
            return _Rendered(self._source_update(node, depth, value_used=True))
        if kind == "AssignmentExpression":
            op = node.get("operator", "=")
            if op not in ("=", "+=", "-=", "*=", "/=", "%=", "|=", "&=", "^=", "<<=", ">>=", "||=", "&&=", "??="):
                return _Rendered(self._unknown_expression(node, f"assignment operator {op!r} has no renderer"))
            if op in ("||=", "&&=", "??="):
                self.diagnose(node, "logical_assignment_approximation", f"JavaScript {op} maps to C# short-circuit assignment", "truthiness and undefined behavior differ")
            left = self.expr(node.get("left"), depth + 1)
            self.members.add(left)
            if op in ("||=", "&&=", "??="):
                logical = {"||=": "||", "&&=": "&&", "??=": "??"}[op]
                return _Rendered(f"({left} = ({left} {logical} {self.expr(node.get('right'), depth + 1)}))")
            return _Rendered(f"({left} {op} {self.expr(node.get('right'), depth + 1)})")
        if kind == "UpdateExpression":
            arg = self.expr(node.get("argument"), depth + 1)
            self.members.add(arg)
            return _Rendered(f"({node.get('operator', '++')}{arg})" if node.get("prefix") else f"({arg}{node.get('operator', '++')})")
        if kind == "UnaryExpression":
            op = node.get("operator")
            argument = node.get("argument")
            if op == "!" and self._is_plain_int32_literal(argument) and argument.get("value") in (0, 1):
                return _Rendered("true" if argument["value"] == 0 else "false")
            arg = self.expr(argument, depth + 1)
            if self.semantic_runtime and op == '~':
                self.diagnose(node, 'source_numeric_bitwise', 'Primitive bitwise NOT converts through signed 32-bit source semantics', 'BigInt and object coercion remain explicit unsupported contracts')
                return _Rendered(f'{self.semantic_runtime}.BitwiseNot((object)({arg}))')
            if op in ("!", "+", "-", "~"):
                if self.semantic_runtime and op in ('+', '-'):
                    self.diagnose(node, 'source_numeric_unary', 'Primitive numeric coercion uses binary64 and preserves negative zero', 'Object coercion and unverified radix/overflow contracts remain explicit')
                    return _Rendered(f'({op}{self.semantic_runtime}.PrimitiveNumber((object)({arg})))')
                if op == "!":
                    if self.semantic_runtime:
                        return _Rendered(f'(!{self.semantic_runtime}.Truth((object)({arg})))')
                    self.diagnose(node, "truthiness_approximation", "JavaScript unary ! maps to C# boolean negation", "dynamic truthiness conversion is not inserted")
                return _Rendered(f"({op}{arg})")
            if op == "typeof":
                if self.semantic_runtime:
                    self.diagnose(node, 'source_typeof', 'Source primitive/function type tags evaluate the operand once', 'BigInt providers remain a separate contract')
                    operand = node.get("argument", {})
                    if (_is_unambiguous_global_identifier(operand) and isinstance(operand.get("name"), str)
                            and operand["name"] not in ("undefined", "NaN", "Infinity", "Object", "arguments")):
                        return _Rendered(f'{self.semantic_runtime}.TypeOfGlobal({json.dumps(operand["name"], ensure_ascii=True)})')
                    return _Rendered(f'{self.semantic_runtime}.TypeOf((object)({arg}))')
                self.diagnose(node, "typeof_approximation", "typeof is approximated by the runtime CLR type name", "JavaScript type strings are not preserved")
                return _Rendered(f"((object)({arg}) == null ? \"undefined\" : ((object)({arg})).GetType().Name)")
            if op == "void":
                if self.semantic_runtime:
                    return _Rendered(f"((System.Func<dynamic>)(() => {{ {self._discard_local(arg)} return {self.undefined_value}; }}))()")
                self.diagnose(node, "void_approximation", "void expression evaluates its operand then produces null", "comma-expression helper is not required for common expression statements")
                return _Rendered(f"((System.Func<dynamic>)(() => {{ {self._discard_local(arg)} return null; }}))()")
            if op == "delete":
                target = node.get("argument", {})
                mapping = target.get("_draftMember") or {}
                if (self.semantic_runtime and target.get("type") == "MemberExpression"
                        and mapping.get("receiver") in (None, "source_record")):
                    key = (self.expr(target.get("property"), depth + 1) if target.get("computed")
                           else json.dumps(target.get("property", {}).get("name"), ensure_ascii=True))
                    if key != "null":
                        return _Rendered(f'{self.semantic_runtime}.DeleteProperty((object)({self.expr(target.get("object"), depth + 1)}), (object)({key}))')
                return _Rendered(self._unknown_expression(node, "delete mutates dynamic object shape and has no generic C# form"))
            return _Rendered(self._unknown_expression(node, f"unary operator {op!r} has no renderer"))
        if kind == "ConditionalExpression":
            if not self.semantic_runtime:
                self.diagnose(node, "conditional_truthiness_approximation", "Conditional test uses C# bool conversion", "JavaScript truthiness is not inserted")
            if self.semantic_runtime:
                return _Rendered(f"({self.condition(node.get('test'), depth + 1)} ? (dynamic)({self.expr(node.get('consequent'), depth + 1)}) : (dynamic)({self.expr(node.get('alternate'), depth + 1)}))")
            return _Rendered(f"({self.condition(node.get('test'), depth + 1)} ? {self.expr(node.get('consequent'), depth + 1)} : {self.expr(node.get('alternate'), depth + 1)})")
        if kind == "SequenceExpression":
            expressions = node.get("expressions", [])
            if not expressions:
                return _Rendered("null")
            rendered = [self.expr(item, depth + 1) for item in expressions]
            self.diagnose(node, "sequence_expression_approximation", "Comma expression is lowered to an immediately invoked lambda", "dynamic evaluation order is retained but debugger shape differs")
            prelude = " ".join(self._discard_local(item) for item in rendered[:-1])
            return _Rendered(f"((System.Func<dynamic>)(() => {{ {prelude} return {rendered[-1]}; }}))()")

    def _expr_other(self, node, depth, kind):
        """Function and arrow expressions, await, template literals, optional chains and patterns."""
        if kind in ("ArrowFunctionExpression", "FunctionExpression"):
            if self._can_adapt_function(node):
                return _Rendered(self._function_value(node))
            params, init = self.parameters(node.get("params", []), node)
            body = node.get("body")
            async_flag = bool(node.get("async"))
            with self._unadapted_frame(node):
                if body and body.get("type") == "BlockStatement":
                    statements = self.function_body(body, 1)
                    # The value can be exact while the delegate's invocation
                    # and frame contract remain unresolved.
                    statements.append("return "+self.undefined_value+";")
                    self.diagnose(node, "callback_frame_unverified" if self.semantic_runtime else "callback_undefined_return_approximation", "Callback fallthrough uses the shared undefined value when available", "delegate call/this/default argument semantics remain unverified")
                    body_text = "{\n" + "\n".join(init + statements) + "\n}"
                else:
                    body_text = self.expr(body, depth + 1)
            if init:
                self.diagnose(node, "destructured_callback_parameter", "Destructured callback argument uses generated dynamic placeholder", "binding shape is not reconstructed")
            lambda_text = ("async " if async_flag else "") + "(" + ", ".join(p.removeprefix("params ") for p in params) + ") => " + body_text
            if len(params) > 16 or node.get("generator"):
                self.diagnose(node, "callback_delegate_unresolved", "Callback arity/generator cannot use a standard Func delegate", "callback requires a typed target adapter")
                return _Rendered(self._embed_marker(node) + "(" + lambda_text + ")")
            return_type = "System.Threading.Tasks.Task<dynamic>" if async_flag else "dynamic"
            delegate_types = ["dynamic[]" if p.startswith("params ") else "dynamic" for p in params] + [return_type]
            self.diagnose(node, "callback_delegate_approximation", "Callback has an explicit Func delegate for C# value/dynamic call contexts", "JavaScript callable identity, this binding and arity remain unverified")
            return _Rendered(self._embed_marker(node) + "((System.Func<" + ", ".join(delegate_types) + ">)(" + lambda_text + "))")
        if kind == "AwaitExpression":
            self.uses_tasks = True
            self.diagnose(node, "await_approximation", "await is emitted in a Task<dynamic> draft method", "Unity synchronization context and promise semantics are unverified")
            return _Rendered("await " + self.expr(node.get("argument"), depth + 1))
        if kind == "TemplateLiteral":
            chunks = []
            quasis = node.get("quasis", [])
            exprs = node.get("expressions", [])
            for index, quasi in enumerate(quasis):
                raw = quasi.get("value", {}).get("cooked")
                if raw is None:
                    raw = quasi.get("value", {}).get("raw", "")
                text = str(raw).replace("\\", "\\\\").replace('"', '\\"').replace("{", "{{").replace("}", "}}")
                chunks.append(text)
                if index < len(exprs):
                    chunks.append("{" + self.expr(exprs[index], depth + 1) + "}")
            return _Rendered('$"' + "".join(chunks) + '"')
        if kind == "ChainExpression":
            self.diagnose(node, "optional_chain_approximation", "Optional-chain wrapper is removed", "null short-circuit behavior may differ")
            return _Rendered(self.expr(node.get("expression"), depth + 1))
        if kind in ("SpreadElement", "RestElement", "AssignmentPattern", "ObjectPattern", "ArrayPattern", "MetaProperty", "ImportExpression", "Super"):
            return _Rendered(self._unknown_expression(node, f"AST node {kind} is not representable in this method subset"))


def render_method(method: dict[str, Any], ast: dict[str, Any], source_bytes: bytes, *, class_name: str | None = None) -> dict[str, Any]:
    """Render one Acorn method AST to an approximate C# method draft.

    AST `start`/`end` offsets are UTF-8 byte offsets. `method` must contain a
    name and may include `sourceBytes`, `parameters`, `static`, `access`, and
    `async`. Unsupported nodes become escaped, local comments with diagnostics;
    later sibling statements are still rendered.
    """
    if not isinstance(method, dict) or not isinstance(ast, dict) or not isinstance(source_bytes, bytes):
        raise TypeError("method and AST must be objects and source_bytes must be bytes")
    if not isinstance(method.get("name"), str) or not method["name"]:
        raise ValueError("method.name is required")
    span = method.get("sourceBytes")
    if span is not None:
        if (not isinstance(span, dict) or type(span.get("start")) is not int or type(span.get("end")) is not int
                or not 0 <= span["start"] < span["end"] <= len(source_bytes)):
            raise ValueError("method.sourceBytes must be a valid UTF-8 byte span")
        expected = method.get("sourceSha256")
        if expected is not None and (not isinstance(expected, str) or hashlib.sha256(source_bytes[span["start"]:span["end"]]).hexdigest() != expected):
            raise ValueError("method.sourceSha256 does not match the supplied sourceBytes span")
    return _Renderer(method, ast, source_bytes, class_name).render()


def render_field(field: dict[str, Any], ast: dict[str, Any] | None, source_bytes: bytes, *, class_name: str | None = None) -> dict[str, Any]:
    """Render one source-bound static field initializer as a C# declaration.

    Field right-hand-side expressions use the same AST expression renderer as
    methods. Missing or unsupported initialization never becomes a default
    value: the candidate preserves an escaped source note and throws when the
    initializer is evaluated.
    """
    if not isinstance(field, dict) or not isinstance(source_bytes, bytes):
        raise TypeError("field must be an object and source_bytes must be bytes")
    if not isinstance(field.get("name"), str) or not field["name"]:
        raise ValueError("field.name is required")
    span = field.get("sourceBytes")
    if span is not None:
        if (not isinstance(span, dict) or type(span.get("start")) is not int or type(span.get("end")) is not int
                or not 0 <= span["start"] < span["end"] <= len(source_bytes)):
            raise ValueError("field.sourceBytes must be a valid UTF-8 byte span")
        expected = field.get("sourceSha256")
        if expected is not None and (not isinstance(expected, str) or hashlib.sha256(source_bytes[span["start"]:span["end"]]).hexdigest() != expected):
            raise ValueError("field.sourceSha256 does not match the supplied sourceBytes span")
    renderer = _Renderer(field, ast if isinstance(ast, dict) else {}, source_bytes, class_name)
    name = _identifier(field.get("targetName") or field["name"])
    if class_name and name.lstrip("@").casefold() == class_name.lstrip("@").casefold():
        name += "_DraftField"
        renderer.diagnose(ast, "field_name_class_collision", "Field name matches its containing class and was suffixed for C# syntax", "parent mapping must use the emittedName")
    if isinstance(ast, dict):
        initializer = renderer.expr(ast)
        if renderer._has_unmapped_this(ast):
            renderer.diagnose(ast, "field_initializer_this", "JavaScript this is retained in a C# field initializer; field initializers cannot use this", "receiver semantics remain unmodified and the draft may not compile")
    else:
        renderer.diagnose(field, "field_initializer_missing", "No initializer AST was supplied; original source is retained and access throws", "no default field value is inferred")
        span = field.get("sourceBytes", {})
        raw_fragment = ""
        if type(span.get("start")) is int and type(span.get("end")) is int and 0 <= span["start"] <= span["end"] <= len(source_bytes):
            raw_fragment = source_bytes[span["start"]:span["end"]].decode("utf-8", errors="replace")
        escaped = renderer._comment(raw_fragment)
        initializer = f"((System.Func<dynamic>)(() => {{ /* missing field AST: {escaped} */ throw new System.NotImplementedException(\"Field initializer AST unavailable\"); }}))()"
    access = field.get("access", "public")
    if access not in ("public", "private", "protected", "internal"):
        access = "public"
    static = bool(field.get("static", True))
    declaration = f"{access} {'static ' if static else ''}dynamic {name} = {initializer};"
    usings = ["System", "System.Collections.Generic"]
    if renderer.uses_unity:
        usings.append("UnityEngine")
    if renderer.uses_linq:
        usings.append("System.Linq")
    return {"source": declaration, "usings": sorted(set(usings)), "diagnostics": renderer.diagnostics,
            "approximateTypes": sorted(renderer.approx_types), "members": sorted(renderer.members),
            "embeddedFunctions": renderer.embedded_functions,
            "emittedName": name.lstrip("@"), "sourceSpan": field.get("sourceBytes"),
            "sourceExecuted": False, "draftOnly": True}
