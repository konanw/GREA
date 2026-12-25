"""Tell code, strings and comments of C#, Go and Python apart, line by line, without a parser of each language."""
import ast
import io
import re
import tokenize

LANGUAGES = {".cs": "csharp", ".go": "go", ".py": "python"}
_CSHARP = re.compile(r'''//[^\n]*|/\*.*?\*/|\$*"""+.*?"""+|(?:\$@|@\$|@)"(?:""|[^"])*"|\$"(?:\\.|\{\{|\}\}|\{[^{}\n]*\}|[^"\\\n{}])*"|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])+\'''', re.S)
_GO = re.compile(r'''//[^\n]*|/\*.*?\*/|`[^`]*`|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])+\'''', re.S)
_TYPE = re.compile(r"\b(?:class|struct|interface|record|namespace)\b")
_CONTROL = re.compile(r"^\s*(?:if|for|foreach|while|switch|using|lock|fixed|catch|else|do|try|finally|unsafe|checked|unchecked)\b")


class Source:
    """``code`` is the text with every string and comment blanked out, at the same places. ``strings`` are ``(line, content)``."""

    def __init__(self, text, suffix):
        self.text, self.language = text, LANGUAGES.get(suffix)
        self.strings, self.readable = [], True
        pieces = []
        if self.language == "python":
            try:
                pieces = list(self._python())
            except (tokenize.TokenError, SyntaxError, IndentationError):
                self.readable = False
        elif self.language:
            pieces = [(hit.start(), hit.end(), hit[0]) for hit in (_CSHARP if self.language == "csharp" else _GO).finditer(text)]
        out, last = [], 0
        for start, end, piece in pieces:
            comment = piece.startswith("#" if self.language == "python" else ("//", "/*"))
            if not comment:
                self.strings.append((text.count("\n", 0, start) + 1, piece))
            out += [text[last:start], "" if comment else '"', re.sub(r"[^\n]", " ", piece[0 if comment else 1:len(piece) if comment else -1]), "" if comment else '"']
            last = end
        self.code = "".join([*out, text[last:]])
        if self.language == "csharp":  # #if, #region
            self.code = re.sub(r"(?m)^[ \t]*#[^\n]*", lambda line: " " * len(line[0]), self.code)

    def _python(self):
        starts = [0]
        for line in self.text.splitlines(keepends=True):
            starts.append(starts[-1] + len(line))
        middle = None
        for token in tokenize.generate_tokens(io.StringIO(self.text).readline):
            place = starts[token.start[0] - 1] + token.start[1], starts[token.end[0] - 1] + token.end[1]
            name = tokenize.tok_name[token.type]
            if name == "FSTRING_START":
                middle = place[0] if middle is None else middle
            elif name == "FSTRING_END":
                yield middle, place[1], self.text[middle:place[1]]
                middle = None
            elif middle is None and token.type in (tokenize.STRING, tokenize.COMMENT):
                yield *place, self.text[place[0]:place[1]]

    def functions(self):
        """``(first line, last line)`` of every function that is no part of another one."""
        if self.language == "python" and self.readable:
            stack = [ast.parse(self.text)]
            while stack:
                for node in ast.iter_child_nodes(stack.pop()):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        yield node.lineno, node.end_lineno
                    elif isinstance(node, (ast.ClassDef, ast.If, ast.Try, ast.With)):
                        stack.append(node)
        elif self.language in ("csharp", "go"):
            yield from self._blocks()

    def _blocks(self):
        inside, begin = [], 0  # kinds of the open blocks; begin: where the head of the next one starts
        line = 1
        for place, letter in enumerate(self.code):
            if letter == "\n":
                line += 1
            elif letter == ";" and not self.code.count("(", begin, place) > self.code.count(")", begin, place):
                begin = place + 1
            elif letter == "{":
                head = self.code[begin:place]
                if self.language == "go" and not inside:  # declarations before it end without a semicolon
                    head = head[max(head.rfind("\nfunc "), 0):]
                kind = self._kind(head, inside)
                first = line - head.count("\n") + len(head[:len(head) - len(head.lstrip())].split("\n")) - 1
                inside.append((kind, first))
                begin = place + 1
            elif letter == "}" and inside:
                kind, first = inside.pop()
                if kind == "function":
                    yield first, line
                begin = place + 1

    def _kind(self, head, inside):
        if any(kind == "function" for kind, _ in inside):
            return "inner"
        if self.language == "go":
            return "function" if not inside and re.match(r"\s*func\b", head) else "other"
        if inside and inside[-1][0] != "type":
            return "inner"
        name, bracket, _ = re.sub(r"\boperator\s*[^\s(]+", "operator", re.sub(r"\[[^\[\]]*\]", "", head)).partition("(")
        if _TYPE.search(name):  # after the bracket the word belongs to a constraint
            return "type"
        return "function" if bracket and "=" not in name and not _CONTROL.match(name) else "inner"

    def crowded(self):
        """Lines that hold more than one statement. The usual short forms of each language do not count."""
        for number, line in enumerate(self.code.split("\n"), 1):
            if ";" not in line:
                continue
            if self.language == "go" and re.match(r"\s*(?:\} else )?(?:if|for|switch|select)\b", line):
                continue
            if self.language == "csharp":
                if re.search(r"\{[^{}]*\b(?:get|set|init|add|remove)\b[^{}]*\}", line):
                    continue
                line = _without_brackets(line)
                if re.match(r"\s*for\b", line):
                    continue
            if re.search(r";\s*[^\s;})]", line):
                yield number

    def uses(self):
        """``(line, name)`` of what the file imports."""
        if self.language == "go":
            block = False
            for number, line in enumerate(self.text.split("\n"), 1):
                opened = re.match(r"import\s*\(", line)
                if (block or line.startswith("import ")) and (hit := re.search(r'"([^"]+)"', line)):
                    yield number, hit[1]
                block = bool(opened) or block and not line.startswith(")")
                if line.startswith(("func ", "type ", "var ", "const ")):
                    return
        else:
            pattern = r"^\s*(?:global\s+)?using\s+(?:static\s+)?(?:\w+\s*=\s*)?([\w.]+)\s*;" if self.language == "csharp" else r"^\s*(?:from\s+([\w.]+)\s+import\b|import\s+([\w.]+))"
            for number, line in enumerate(self.code.split("\n"), 1):
                if hit := re.match(pattern, line):
                    yield number, next(filter(None, hit.groups()))


def _without_brackets(line):
    while (shorter := re.sub(r"\([^()]*\)", "", line)) != line:
        line = shorter
    return line
