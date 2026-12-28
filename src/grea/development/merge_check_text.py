"""Find damage in one Unity text file that Git leaves behind without reporting a conflict.

Unity writes a small, regular part of YAML. The reader below follows only the keys and their indentation, so it stays
fast on large scenes and animations and never needs the types behind them.
"""
from collections import Counter
import re

from grea.kernel.unity_prefab_refs import HEADER, PREFAB_INSTANCE

YAML_HEAD = b"%YAML"
# Text formats in which a line of seven equal signs has no meaning of its own.
STRICT = {".meta", ".prefab", ".unity", ".asset", ".mat", ".controller", ".anim", ".json", ".asmdef", ".asmref", ".shadergraph", ".inputactions"}
# Git writes longer markers for conflicts inside the common ancestor of a merge.
MARKER = re.compile(r"^(?:<{7,} .*|>{7,} .*)$", re.M)
STRICT_MARKER = re.compile(r"^(?:<{7,}(?:[ :].*)?|>{7,}(?:[ :].*)?|={7,}|\|{7,}(?:[ :].*)?)\r?$", re.M)
LINE = re.compile(r"""( *)((?:- )*)(?:("(?:[^"\\]|\\.)*"|'[^']*'|[^\s"'{}\[\],%#&*!|>:-][^:]*(?::[^\s:][^:]*)*|-[^\s:][^:]*|):(?:\s+(.*))?$)?""", re.S)
CLOSED = re.compile(r'"(?:[^"\\]|\\.)*"\s*', re.S)
END_QUOTE = re.compile(r'(?:^|[^\\])(?:\\\\)*"\s*$')
OVERRIDE = {"target", "propertyPath", "value", "objectReference"}
MASK = (1 << 63) - 1

SOURCE = re.compile(r"^  m_SourcePrefab: \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)
CHANGE = re.compile(r"^ +- target: \{fileID: (-?\d+), guid: ([0-9a-f]{32}),\s+type: \d+\}\s*\n +propertyPath: ([^\n]*)\n", re.M)
ATTACHED = re.compile(r"^ +-? ?targetCorrespondingSourceObject: \{fileID: (-?\d+), guid: ([0-9a-f]{32}),\s+type: \d+\}", re.M)
SINGLE = re.compile(r"^  (m_GameObject|m_Father|m_PrefabInstance): \{fileID: (-?\d+)\}", re.M)
LISTED = {1: re.compile(r"^  - component: \{fileID: (-?\d+)\}", re.M), 4: re.compile(r"^  - \{fileID: (-?\d+)\}", re.M)}
LISTED[224] = LISTED[4]
LIST_NAME = {1: "m_Component", 4: "m_Children", 224: "m_Children"}


def conflict(text, suffix):
    """(line, number of markers) of what a merge tool left in the file, or None."""
    found = list((STRICT_MARKER if suffix in STRICT else MARKER).finditer(text))
    return (line_at(text, found[0].start()), len(found)) if found else None


def line_at(text, offset):
    return text.count("\n", 0, offset) + 1


class _Map:
    """One open mapping: its indentation, the keys seen so far, and the list it is an entry of."""
    __slots__ = ("indent", "keys", "last", "owner", "line", "double")

    def __init__(self, indent, owner, line):
        self.indent, self.owner, self.line = indent, owner, line
        self.keys, self.last, self.double = set(), None, None


def structure(text):
    """[(rule, line, reason)] for repeated keys, repeated object IDs, unreadable lines and overrides that lost a part."""
    found, maps, ids, node = [], [], Counter(), ""
    deeper, quote, body_expected = -1, "", 0

    def close(indent):
        while maps and maps[-1].indent > indent:
            entry = maps.pop()
            if entry.owner == "m_Modifications" and (entry.double or entry.keys != OVERRIDE):
                lost = ", ".join(sorted(OVERRIDE - entry.keys))
                what = f"lacks {lost}" if lost else f"has {entry.double or ', '.join(sorted(entry.keys - OVERRIDE))} mixed in from another one"
                found.append(("torn-override", entry.line, f"The Prefab override {what}" + _of(node)))

    for number, line in enumerate(text.split("\n"), 1):
        if quote:
            if not line.startswith("--- !u!"):
                if END_QUOTE.search(line) if quote == '"' else line.count("'") % 2:
                    quote = ""
                continue
            quote = ""
        if line.startswith("--- "):
            close(-1)
            if body_expected:
                found.append(("broken-structure", body_expected, f"The object {node} has no content"))
            node, deeper, body_expected = line.partition("&")[2].split(" ")[0].strip(), -1, number
            ids[node] += 1
            if ids[node] == 2:
                found.append(("duplicate-id", number, f"The object ID {node} is used a second time in this file"))
            continue
        if not line or line[0] == "%" or line.isspace():
            continue
        match = LINE.match(line)
        indent, dashes, key, value = len(match[1]), match[2], match[3], match[4]
        if deeper >= 0 and indent > deeper:
            continue  # the rest of a long value
        body_expected = 0
        if dashes:
            for _ in range(len(dashes) // 2):
                close(indent)
                owner = maps[-1].last if maps else None
                indent += 2
                maps.append(_Map(indent, owner, number))
        else:
            close(indent)
            if key is not None and (not maps or maps[-1].indent < indent):
                maps.append(_Map(indent, None, number))
        if key is None:
            value = line[indent:].strip()
            if not dashes and value != "-":
                found.append(("broken-structure", number, f"This line belongs to no field{_of(node)}"))
                continue
            deeper = indent - 1 if value and value != "-" else -1
        else:
            top = maps[-1]
            if key in top.keys:
                if top.owner == "m_Modifications":
                    top.double = key
                elif key != "data":  # Unity 4 wrote every pair of a map under the same name
                    found.append(("duplicate-field", number, f"{key} is written twice{_of(node)}"))
            top.keys.add(key)
            top.last, deeper = key, indent if value else -1
        if value and value[0] in "\"'":
            if value[0] == '"' and not CLOSED.fullmatch(value) or value[0] == "'" and value.count("'") % 2:
                quote = value[0]
    close(-1)
    if body_expected:
        found.append(("broken-structure", body_expected, f"The object {node} has no content"))
    return found


def _of(node):
    return f" of object {node}" if node else ""


def objects(text):
    """(class, ID as text, offset, body) of every object in a Unity YAML file."""
    heads = list(HEADER.finditer(text))
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        yield int(head[1]), head[2], head.end(), text[head.end():end]


def hierarchy(text):
    """Problems and Prefab links of one Prefab or scene.

    The links are what the check across files needs: ``sources`` [(instance ID, guid)] and ``targets``
    [(line, object ID, guid, property)]."""
    found, sources, targets = [], [], []
    rows = list(objects(text))
    known = {row[1] for row in rows} | {"0"}
    for kind, ident, start, body in rows:
        for match in SINGLE.finditer(body):
            if match[2] not in known:
                found.append(("missing-object", line_at(text, start + match.start(2)), f"{match[1]} of object {ident} points to {match[2]}, which is not in this file"))
        if kind in LISTED:
            seen = set()
            for match in LISTED[kind].finditer(body):
                if match[1] not in known or match[1] in seen:
                    what = "is listed twice in" if match[1] in seen else "is not in this file but listed in"
                    found.append(("missing-object", line_at(text, start + match.start(1)), f"The object {match[1]} {what} {LIST_NAME[kind]} of object {ident}"))
                seen.add(match[1])
        if kind != PREFAB_INSTANCE:
            continue
        source = SOURCE.search(body)
        if source:
            sources.append((int(ident), source[1]))
        seen, line, at = {}, line_at(text, start), 0
        for match in CHANGE.finditer(body):
            line, at = line + body.count("\n", at, match.start()), match.start()
            if match.groups() in seen:
                found.append(("duplicate-override", line, f"The override of {match[3].strip()} on object {match[1]} is already in line {seen[match.groups()]}"))
            seen.setdefault(match.groups(), line)
            targets.append((line, int(match[1]), match[2], match[3].strip()))
        for match in ATTACHED.finditer(body):
            targets.append((line_at(text, start + match.start(1)), int(match[1]), match[2], ""))
    return found, sources, targets
