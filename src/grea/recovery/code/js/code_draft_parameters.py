"""Prove literal defaults from transpiled function prologues, without execution."""
import json
import math


def _constant(node):
    if not isinstance(node, dict):
        return None
    if node.get('type') == 'Literal' and not any(k in node for k in ('regex', 'bigint', 'unsupportedBigInt')):
        value = node.get('value')
        if value is None: return 'null'
        if type(value) is bool: return 'true' if value else 'false'
        if isinstance(value, str): return json.dumps(value, ensure_ascii=True)
        if type(value) in (int, float) and math.isfinite(value) and abs(value) <= 2**53:
            return repr(value)
    if node.get('type') == 'UnaryExpression':
        arg = node.get('argument', {})
        if arg.get('type') == 'Literal' and type(arg.get('value')) in (int, float):
            if node.get('operator') == '!' and arg['value'] in (0, 1):
                return 'true' if arg['value'] == 0 else 'false'
            if node.get('operator') == '-' and (text := _constant(arg)) is not None:
                return '-' + text
    return None


def _undefined(node):
    return isinstance(node, dict) and (
        node.get('type') == 'Identifier' and node.get('name') == 'undefined'
        and not node.get('bindingId') and not node.get('bindingAmbiguous')
        or node.get('type') == 'UnaryExpression' and node.get('operator') == 'void'
        and node.get('argument', {}).get('type') == 'Literal'
        and type(node['argument'].get('value')) in (int, float))


def literal_defaults(function):
    """Only trailing parameters with leading strict-undefined literal guards.

    Stop at the first effect that is not a guard. Do not change an arguments-
    sensitive function, destructuring, closures or nonliteral default timing.
    """
    params = function.get('params', [])
    if not params or any(p.get('type') != 'Identifier' or not p.get('bindingId') for p in params):
        return {}
    nodes = [function.get('body', {})]
    while nodes:
        node = nodes.pop()
        if not isinstance(node, dict): continue
        if node.get('type') == 'Identifier' and node.get('name') in ('arguments', 'eval'):
            return {}
        for key, value in node.items():
            if key.startswith('_draft'): continue
            if isinstance(value, dict): nodes.append(value)
            elif isinstance(value, list): nodes.extend(x for x in value if isinstance(x, dict))
    known = {p['bindingId'] for p in params}
    guards = {}
    stop = False
    for stmt in function.get('body', {}).get('body', []):
        if stmt.get('type') == 'ExpressionStatement' and isinstance(stmt.get('directive'), str): continue
        if stmt.get('type') != 'ExpressionStatement': break
        expr = stmt.get('expression', {})
        expressions = expr.get('expressions', []) if expr.get('type') == 'SequenceExpression' else [expr]
        for expression in expressions:
            comparison, assignment = expression.get('left', {}), expression.get('right', {})
            if expression.get('type') != 'LogicalExpression' or expression.get('operator') != '&&' or comparison.get('type') != 'BinaryExpression' or comparison.get('operator') != '===':
                stop = True; break
            left, right = comparison.get('left', {}), comparison.get('right', {})
            parameter = right if _undefined(left) else left if _undefined(right) else {}
            bid = parameter.get('bindingId') if parameter.get('type') == 'Identifier' else None
            target = assignment.get('left', {})
            value = _constant(assignment.get('right'))
            if bid not in known or bid in guards or assignment.get('type') != 'AssignmentExpression' or assignment.get('operator') != '=' or target.get('type') != 'Identifier' or target.get('bindingId') != bid or value is None:
                stop = True; break
            guards[bid] = value
        if stop: break
    result = {}
    for param in reversed(params):
        bid = param['bindingId']
        if bid not in guards: break
        result[bid] = guards[bid]
    return result
