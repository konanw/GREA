"""Conservative source normal-completion proof, not a missing-body fallback."""


def completions(statement):
    """How a structured statement can end: 'normal', 'return', 'throw', or 'unknown' when it is not proven."""
    budget = [100_000]

    def outcomes(node, depth=0):
        budget[0] -= 1
        if budget[0] < 0 or depth > 192 or not isinstance(node, dict):
            return {'unknown'}
        kind = node.get('type')
        if kind == 'BlockStatement':
            result = {'normal'}
            for child in node.get('body', []):
                child_result = outcomes(child, depth + 1)
                # Even unreachable unknown fragments are not a recovery proof.
                if 'unknown' in child_result:
                    return {'unknown'}
                if 'normal' in result:
                    result = (result - {'normal'}) | child_result
            return result
        if kind in ('ExpressionStatement', 'VariableDeclaration', 'EmptyStatement', 'FunctionDeclaration'):
            return {'normal'}
        if kind == 'ReturnStatement':
            return {'return'}
        if kind == 'ThrowStatement':
            return {'throw'}
        if kind == 'IfStatement':
            return outcomes(node.get('consequent'), depth + 1) | (
                outcomes(node['alternate'], depth + 1) if node.get('alternate') else {'normal'})
        if kind == 'TryStatement':
            result = outcomes(node.get('block'), depth + 1)
            handler = node.get('handler')
            if handler:
                # Any source expression may throw, not only explicit throw.
                result = (result - {'throw'}) | outcomes(handler.get('body'), depth + 1)
            if node.get('finalizer'):
                final = outcomes(node['finalizer'], depth + 1)
                result = (result if 'normal' in final else set()) | (final - {'normal'})
            return result
        return {'unknown'}

    return outcomes(statement)


def normal_completion(body):
    """Prove a possible normal exit for a narrow, fully structured source body.

    Unknown statements (including loops, switch, labels and generators) block
    this rule. Calls can still throw; adding a normal exit never catches them.
    Nested function bodies do not determine their containing function's exit.
    """
    result = completions(body)
    return 'normal' in result and 'unknown' not in result


# Naming notes that keep every statement: the source spelling is retained, nothing is dropped.
NAMING_NOTES = frozenset(('identifier_collision_missing_binding_id',))


def has_body_omission(diagnostics):
    """Never turn partially omitted or failed rendering into normal success."""
    diagnostics = [row for row in diagnostics if row.get('code') not in NAMING_NOTES]
    return any(
        any(token in row.get('code', '') for token in ('unsupported', 'omitted', 'omission', 'recovery', 'missing', 'invalid_'))
        or 'omitted' in row.get('approximation', '')
        or 'not reconstructed' in row.get('approximation', '')
        for row in diagnostics)
