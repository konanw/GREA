"""Parse source declaration arguments without interpreting default expressions."""
import re


def array_parts(name):
    """C# writes the outer array rank first, after the element's generic arguments."""
    if not name.endswith(']'):
        return name, ()
    match = re.search(r'((?:\[,*\])+)$', name)
    if not match:
        return name, ()
    return name[:match.start()], tuple(re.findall(r'\[,*\]', match[1]))


def array_type_name(element, rank):
    base, nested = array_parts(element)
    return base + '[' + ',' * (rank-1) + ']' + ''.join(nested)


def return_spelling(signature, name, type_parameters=()):
    head = signature.split('(', 1)[0]
    if type_parameters:
        suffix = r'\s+' + re.escape(name) + r'<\s*' + r'\s*,\s*'.join(map(re.escape, type_parameters)) + r'\s*>$'
        found = re.search(suffix, head)
        if not found:
            raise ValueError('Generic method declaration disagrees with its source parameters')
        head = head[:found.start()]
    else:
        head = head.rsplit(' ', 1)[0]
    return re.sub(r'^(?:(?:public|private|internal|protected|static|virtual|override|sealed|new|extern)\s+)+', '', head)


def _top_level(text):
    stack=[];quote=None;verbatim=False;skip=False
    pairs={'>':'<',']':'[',')':'(','}':'{'}
    for i,c in enumerate(text):
        if skip:skip=False;continue
        if quote:
            if verbatim and c=='"' and i+1<len(text) and text[i+1]=='"':skip=True
            elif not verbatim and c=='\\':skip=True
            elif c==quote:quote=None
            continue
        if c in ('"',"'"):
            quote=c;verbatim=c=='"'and i>0 and text[i-1]=='@'
        elif c in '<[({':stack.append(c)
        elif c in pairs:
            if not stack or stack.pop()!=pairs[c]:raise ValueError('Unbalanced source generic arguments or parameter delimiters')
        elif not stack:yield i,c
    if stack or quote or skip:raise ValueError('Unbalanced source generic arguments or quoted parameter')


def split_arguments(text):
    parts=[];start=0
    for i,c in _top_level(text):
        if c==',':parts.append(text[start:i].strip());start=i+1
    if text.strip():parts.append(text[start:].strip())
    return parts


def required_signature(signature):
    """Keep optional defaults only in evidence; emitted callers pass all inputs.

    String delimiters (including commas, equals signs and parentheses) must not
    split the signature. Unknown expressions remain a declaration gap.
    """
    match=re.fullmatch(r'(.+?\()(.*)(\)(?: \{ \}|;))',signature)
    if not match:raise ValueError('Unsupported original method declaration')
    parts=[]
    literal=re.compile(r'(?:null|True|False|-?\d+(?:\.\d+)?|"(?:[^"\\\r\n]|\\[^\r\n])*")')
    for part in split_arguments(match[2]):
        equals=[i for i,c in _top_level(part)if c=='=']
        if equals:
            if len(equals)!=1 or not literal.fullmatch(part[equals[0]+1:].strip()):raise ValueError('Unsupported source default expression')
            part=part[:equals[0]].rstrip()
        if not part:raise ValueError('Empty source parameter')
        parts.append(part)
    return match[1]+', '.join(parts)+match[3]


def type_spelling_matches(full, spelling):
    # Dump may qualify a nested type with its declaring type but omit namespace.
    # Identity still comes from raw metadata, never from this spelling match.
    if full == spelling or full.endswith('.' + spelling):return True
    # Generated display/lambda-cache classes render as Outer.GreaSourceType<index>.
    generated=re.fullmatch(r'(.*\.)?GreaSourceType\d+',full)
    return bool(generated) and bool(re.fullmatch(r'(?:[\w.]+\.)?<>c(?:__DisplayClass\d+_\d+)?',spelling))

def array_spelling_matches(td, spelling):
    """Check the array rank and raw element tree against namespace-shortened dump syntax."""
    kind = td['typeKind']
    if kind in (20,29):
        base, ranks = array_parts(spelling)
        expected = '[' + ',' * (td.get('rank',1)-1) + ']'
        return bool(ranks and ranks[0]==expected and array_spelling_matches(td['element'],base+''.join(ranks[1:])))
    if kind == 21:
        stem, sep, args = spelling.partition('<')
        if not sep or not args.endswith('>') or not type_spelling_matches(td['definition']['name'].split('`')[0], stem):
            return False
        actual = split_arguments(args[:-1])
        return len(actual)==len(td['arguments']) and all(array_spelling_matches(a,b) for a,b in zip(td['arguments'],actual))
    return type_spelling_matches(td['name'], spelling)
