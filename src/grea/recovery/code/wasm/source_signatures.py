"""Parse source declaration arguments without interpreting default expressions."""
import re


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
