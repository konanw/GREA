"""Bind proven native function literals at their original evaluation point."""

import re

from grea.recovery.io import sha


class Unproven(ValueError):
    """A complete source operation or lexical binding could not be established."""


# Only match generated syntax. Quoted text and ordinary comments are opaque.
FACTORY = re.compile(
    r'/\* source-function:(?P<marker>(?:method|function)@\d+) \*/\s*(?P<start>\(\(dynamic\)\w+Function\.FromNative\()'
    r'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/'
)
PLAIN_READER = r'/\* closure-binding:(?P<decl>\d+) \*/ (?P<plain>[A-Za-z]\w*)'
TOKENS = re.compile(PLAIN_READER + r'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|[()]|\b__\w+')
BINDING = re.compile(r'__draftBinding_(\w+)_([a-f0-9]{10,64})\Z')


def direct_locals(sites):
    """Corroborate a source declaration with its original emitted local before reusing a bare C# name."""
    names = {}
    for _, text, opening, closing, _, _, row, _ in sites:
        flow = row['flow']
        if not flow.get('closures'):
            continue
        declarations = flow['closureOwnerBindings']
        body = text[opening.end() : closing.start()]
        for child in flow['closures']:
            slot = names.setdefault(child, {})
            for name, offset in declarations.items():
                if (
                    name not in ('receiver', 'arguments')
                    and re.fullmatch(r'[A-Za-z]\w*', name)
                    and re.search(r'(?m)^\s*dynamic ' + re.escape(name) + r' = ', body)
                ):
                    slot[name] = offset
    return names


def bind_factories(body, owner, rows, details):
    """Read only already-adopted child entries, never transplant an unresolved function body."""
    wanted = set(owner['flow']['closures'])
    factories = {}
    for match in FACTORY.finditer(body):
        if not match['marker']:
            continue
        detail = details.get(match['marker'], {})
        offset = detail.get('functionBytes', {}).get('start', int(match['marker'].split('@')[1]))
        if offset not in wanted:
            continue
        child = rows.get(offset, {})
        target = child.get('operationMethod') or child.get('method')
        if not target or offset in factories:
            raise Unproven('closure_native_target_unproven')
        start = match.start('start')
        depth = 0
        captures = {}
        known = detail.get('capturedBindings') or []
        for token in TOKENS.finditer(body, start):
            symbol = token[0]
            if symbol == '(':
                depth += 1
            elif symbol == ')':
                depth -= 1
                if depth == 0:
                    factory = body[start : token.end()]
                    break
            elif token['plain']:
                name, pos = token['plain'], int(token['decl'])
                if owner['start'] <= pos < owner['end']:
                    if owner['flow']['closureOwnerBindings'].get(name) != pos:
                        raise Unproven('closure_capture_owner')
                    captures[symbol] = name
            elif symbol.startswith('__') and symbol != '__sourceModule':
                binding = BINDING.fullmatch(symbol)
                record = next(
                    (
                        c
                        for c in known
                        if binding
                        and binding[1] == re.sub('[^a-zA-Z0-9_]', '_', c['name'])
                        and sha(('str:' + c['bindingId']).encode()).startswith(binding[2])
                    ),
                    None,
                )
                if not record or 'declarationBytes' not in record:
                    raise Unproven('closure_capture_identity')
                if owner['start'] <= record['declarationBytes']['start'] < owner['end']:
                    if (
                        owner['flow']['closureOwnerBindings'].get(record['name'])
                        != record['declarationBytes']['start']
                    ):
                        raise Unproven('closure_capture_owner')
                    captures[symbol] = record['name']
        else:
            raise Unproven('closure_factory_syntax')
        if not re.search(r'\.' + re.escape(target) + r'(?:<|\()', factory):
            raise Unproven('closure_native_target_unproven')
        factories[offset] = (factory, captures)
    if factories.keys() != wanted:
        raise Unproven('closure_body_not_native')
    return factories


def emit_factory(method, offset, node):
    factory, captures = method.factories[offset]
    readers = []
    types = []
    parameters = []
    rewrites = {}
    for i, (symbol, name) in enumerate(captures.items()):
        expression, kind = method.value(['name', name])
        reader = f'capture{offset}_{i}'
        parameters.append(reader)
        rewrites[symbol] = reader + '()'
        readers.append('() => ' + expression)
        types.append('System.Func<' + kind + '>')
    if len(types) > 16:
        raise Unproven('closure_capture_arity')
    result = method.unknown(node, 'callback')
    body = TOKENS.sub(lambda m: rewrites.get(m[0], m[0]), factory)
    signature = 'System.Func<' + ', '.join([*types, result]) + '>'
    create = method.port('makeCallback', signature, f'({", ".join(parameters)}) => (object){body}')
    return create + '(' + ', '.join(readers) + ')', result
