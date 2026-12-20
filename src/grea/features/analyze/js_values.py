"""Read one plain JavaScript literal out of a script: objects, arrays, strings, numbers and booleans, never an expression."""

import json
import re

TOKEN = re.compile(r"""\s*(?://[^\n]*\n\s*|/\*.*?\*/\s*)*(?:(?P<mark>[{}\[\]:,])|(?P<text>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|(?P<bool>![01])
                       |(?P<void>void\s+0)|(?P<number>-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|(?P<name>[A-Za-z_$][\w$]*))""", re.S | re.X)
WORDS = {"true": True, "false": False, "null": None, "undefined": None}
DEPTH = 64


def literal(text, at=0):
    """The value of the literal that starts at ``at``; ValueError when it holds anything but plain values."""
    return _value(text, at, 0)[0]


def _next(text, at):
    match = TOKEN.match(text, at)
    if not match:
        raise ValueError("not a plain JavaScript literal")
    return match.lastgroup, match[match.lastgroup], match.end()


def _string(raw):
    if raw[0] == "'":
        raw = '"' + raw[1:-1].replace("\\'", "'").replace('"', '\\"') + '"'
    return json.loads(raw)


def _value(text, at, depth):
    kind, token, end = _next(text, at)
    if kind == "text":
        return _string(token), end
    if kind == "bool":
        return token == "!0", end
    if kind == "void":
        return None, end
    if kind == "number":
        return float(token) if re.search(r"[.eE]", token) else int(token), end
    if kind == "name" and token in WORDS:
        return WORDS[token], end
    if token not in ("{", "[") or depth >= DEPTH:
        raise ValueError("not a plain JavaScript literal")
    result, close = ({}, "}") if token == "{" else ([], "]")
    while True:
        kind, token, after = _next(text, end)
        if token == close and kind == "mark":
            return result, after
        if close == "}":
            if kind not in ("text", "name", "number"):
                raise ValueError("not a plain JavaScript literal")
            key = _string(token) if kind == "text" else token
            kind, token, after = _next(text, after)
            if token != ":" or kind != "mark":
                raise ValueError("not a plain JavaScript literal")
            result[key], end = _value(text, after, depth + 1)
        else:
            item, end = _value(text, end, depth + 1)
            result.append(item)
        kind, token, after = _next(text, end)
        if kind != "mark" or token not in (",", close):
            raise ValueError("not a plain JavaScript literal")
        end = after if token == "," else end
