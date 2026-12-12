"""Members declared by the C# sources that stand in for dependency types in the target.

A project may supply its own source for a dependency (a trimmed or adapted library) instead of the
original. Such a source defines its types completely: a member it does not declare does not exist in
the target, and a recovered body that calls it cannot compile. This module reads which members the
supplied sources declare, by name:

    methods, constructors, properties (and the indexer), events, operators, fields

It is a declaration scanner, not a compiler: comments, strings and member bodies are skipped, and
only the header of each member is looked at. Overloads are not told apart. A source it cannot follow
(unbalanced braces) is refused rather than guessed.
"""
import re

_TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|=>|==|!=|<=|>=|\+\+|--|[{}()\[\];,=<>.:?~!+\-*/%&|^]')
_TYPE_KEYWORDS = ('class', 'struct', 'interface', 'record')
_OPERATORS = {
    'op_Addition': '+', 'op_Subtraction': '-', 'op_Multiply': '*', 'op_Division': '/', 'op_Modulus': '%',
    'op_UnaryNegation': '-', 'op_UnaryPlus': '+', 'op_Equality': '==', 'op_Inequality': '!=',
    'op_LessThan': '<', 'op_GreaterThan': '>', 'op_LessThanOrEqual': '<=', 'op_GreaterThanOrEqual': '>=',
    'op_BitwiseAnd': '&', 'op_BitwiseOr': '|', 'op_ExclusiveOr': '^', 'op_LogicalNot': '!', 'op_OnesComplement': '~',
    'op_Increment': '++', 'op_Decrement': '--', 'op_True': 'true', 'op_False': 'false',
    'op_Implicit': 'implicit', 'op_Explicit': 'explicit'}


def _code(text):
    """The text without comments, string and character literals and preprocessor lines."""
    out = []
    at = 0
    line_start = True
    while at < len(text):
        ch = text[at]
        two = text[at:at + 2]
        if line_start and ch in ' \t':
            at += 1
            continue
        if line_start and ch == '#':
            at = text.find('\n', at)
            at = len(text) if at < 0 else at
            continue
        line_start = ch == '\n'
        if two == '//':
            at = text.find('\n', at)
            at = len(text) if at < 0 else at
        elif two == '/*':
            end = text.find('*/', at + 2)
            if end < 0:
                raise ValueError('Target source has an unterminated comment')
            at = end + 2
            out.append(' ')
        elif two in ('@"', '$@') or text[at:at + 3] == '@$"':
            at = text.index('"', at) + 1
            while True:
                end = text.find('"', at)
                if end < 0:
                    raise ValueError('Target source has an unterminated string')
                at = end + 1
                if text[at:at + 1] != '"':
                    break
                at += 1
            out.append(' 0 ')
        elif ch in '"\'':
            end = at + 1
            while end < len(text) and text[end] != ch:
                if text[end] == '\n':
                    raise ValueError('Target source has an unterminated literal')
                end += 2 if text[end] == '\\' else 1
            if end >= len(text):
                raise ValueError('Target source has an unterminated literal')
            at = end + 1
            out.append(' 0 ')
        else:
            out.append(ch)
            at += 1
    return ''.join(out)


def _plain(header):
    """The header without attribute lists and array ranks; `this[` is kept as the two tokens `this`, `[`."""
    out = []
    depth = 0
    for index, token in enumerate(header):
        if token == '[':
            if depth == 0 and index and header[index - 1] == 'this':
                out.append(token)
            depth += 1
        elif token == ']':
            depth -= 1
        elif depth == 0:
            out.append(token)
    return out


def _type_declaration(header):
    """(keyword, name with its generic arity) when the header declares a type."""
    for index, token in enumerate(header[:-1]):
        if token in _TYPE_KEYWORDS + ('enum',) and (index == 0 or header[index - 1] not in (':', ',')) and re.fullmatch(r'[A-Za-z_]\w*', header[index + 1]):
            name = header[index + 1]
            arity = 0
            if header[index + 2:index + 3] == ['<']:
                depth = 0
                for inner in header[index + 2:]:
                    depth += inner == '<'
                    depth -= inner == '>'
                    arity += inner == ',' and depth == 1
                    if depth == 0:
                        break
                arity += 1
            return token, name + ('`' + str(arity) if arity else '')
    return None


def _member(header, type_name, surface, bodied):
    """Record what one member header declares."""
    header = _plain(header)
    if not header or header[0] in ('=', '=>', 'using', 'extern') or 'delegate' in header:
        return
    if 'operator' in header:
        at = header.index('operator')
        surface['operators'].add(header[at - 1] if at and header[at - 1] in ('implicit', 'explicit') else header[at + 1] if at + 1 < len(header) else '')
        return
    if 'this' in header and header[header.index('this') + 1:header.index('this') + 2] == ['[']:
        surface['properties'].add('Item')
        return
    assigned = next((n for n, token in enumerate(header) if token in ('=', '=>')), len(header))
    called = header.index('(') if '(' in header else len(header)
    if called < assigned:
        at = called - 1
        if at >= 0 and header[at] == '>':
            depth = 0
            while at >= 0:
                depth += header[at] == '>'
                depth -= header[at] == '<'
                at -= 1
                if depth == 0:
                    break
        if at < 0 or not re.fullmatch(r'[A-Za-z_]\w*', header[at]):
            return
        if header[at] == type_name.split('`')[0]:
            if at == 0 or header[at - 1] != '~':
                surface['constructors'] = True
        else:
            surface['methods'].add(header[at])
        return
    names = []
    depth = 0
    for index, token in enumerate(header[:assigned]):
        depth += token == '<'
        depth -= token == '>'
        if depth == 0 and re.fullmatch(r'[A-Za-z_]\w*', token) and (index + 1 == assigned or header[index + 1] == ','):
            names.append(token)
    if not names:
        return
    if 'event' in header:
        surface['events'].update(names)
    elif bodied or assigned < len(header) and header[assigned] == '=>':
        surface['properties'].add(names[-1])
    else:
        surface['fields'].update(names)


def declared(text):
    """{type full name: what it declares} for one C# source."""
    tokens = _TOKEN.findall(_code(text))
    types = {}
    scopes = []                                             # ('namespace', [parts]) | ('type', name)
    file_namespace = []
    header = []
    at = 0

    def full_name():
        parts = list(file_namespace)
        for scope in scopes:
            parts.extend(scope[1] if scope[0] == 'namespace' else [scope[1]] if scope[0] == 'type' else [])
        return '.'.join(parts)

    def skip_block(start):
        depth = 0
        for index in range(start, len(tokens)):
            depth += tokens[index] == '{'
            depth -= tokens[index] == '}'
            if depth == 0:
                return index + 1
        raise ValueError('Target source has unbalanced braces')

    while at < len(tokens):
        token = tokens[at]
        in_type = bool(scopes) and scopes[-1][0] == 'type'
        if token == '{':
            plain = _plain(header)
            declaration = _type_declaration(plain)
            if 'namespace' in plain[:1]:
                scopes.append(('namespace', [p for p in plain[1:] if p != '.']))
            elif declaration and declaration[0] != 'enum' and not any(t in plain for t in ('=', '=>', '(')):
                scopes.append(('type', declaration[1]))
                surface = types.setdefault(full_name(), dict(methods=set(), properties=set(), events=set(), fields=set(), operators=set(),
                                                             constructors=False, value=declaration[0] == 'struct'))
                surface['value'] = surface['value'] or declaration[0] == 'struct'
            elif declaration and not any(t in plain for t in ('=', '=>', '(')):
                at = skip_block(at)                         # an enum: its members are values, not callable members
                header = []
                continue
            elif in_type and not any(t in plain for t in ('=', '=>')):
                _member(header, scopes[-1][1], types[full_name()], True)
                at = skip_block(at)
                header = []
                continue
            elif in_type:
                # A brace inside an initializer or an expression body: part of the same member.
                at = skip_block(at)
                continue
            else:
                at = skip_block(at)                         # statements outside any type
                header = []
                continue
            header = []
        elif token == '}':
            if not scopes:
                raise ValueError('Target source has unbalanced braces')
            scopes.pop()
            header = []
        elif token == ';':
            plain = _plain(header)
            if plain[:1] == ['namespace']:
                file_namespace = [p for p in plain[1:] if p != '.']
            elif in_type:
                _member(header, scopes[-1][1], types[full_name()], False)
            header = []
        else:
            header.append(token)
        at += 1
    if scopes:
        raise ValueError('Target source has unbalanced braces')
    return types


def merge(surfaces):
    """Partial declarations of one type in several sources add up."""
    out = {}
    for surface in surfaces:
        for name, members in surface.items():
            known = out.setdefault(name, dict(methods=set(), properties=set(), events=set(), fields=set(), operators=set(), constructors=False, value=False))
            for key in ('methods', 'properties', 'events', 'fields', 'operators'):
                known[key] |= members[key]
            known['constructors'] = known['constructors'] or members['constructors']
            known['value'] = known['value'] or members['value']
    return out


def missing(surface, method):
    """Why the original method (its metadata row) is not available from this type's source, or None."""
    name = method['name']
    if '.' in name.strip('.') or name == '.cctor':
        return None                                         # explicit interface implementations are reached through the interface
    if name == '.ctor':
        if surface['constructors'] or surface['value'] and not method['parameterCount']:
            return None
        return 'a constructor'
    if name.startswith('op_'):
        symbol = _OPERATORS.get(name)
        return None if symbol is None or symbol in surface['operators'] else 'operator ' + symbol
    special = method['flags'] & 0x800
    if special and name.startswith(('get_', 'set_')) and name not in surface['methods']:
        member = name[4:]
        return None if member in surface['properties'] or member in surface['fields'] else 'property ' + member
    if special and name.startswith(('add_', 'remove_')) and name not in surface['methods']:
        member = name.split('_', 1)[1]
        return None if member in surface['events'] or member in surface['fields'] else 'event ' + member
    return None if name in surface['methods'] else 'method ' + name
