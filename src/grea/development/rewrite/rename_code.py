"""Find name-based C# references at argument and constant-initializer spans."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from grea.development.references import _csharp_tokens, _decode_csharp_string

REGISTRY = {"RegisterResourcePath", "RegUIResourcePath", "RegisterWindow", "RegisterWindowResource"}
WINDOW = {"WindowId", "OpenWindow", "ShowWindow", "CloseWindow", "GetWindow", "FindWindow", "GetWindowByName"}
LOAD = {"Load", "LoadAssetAsync", "LoadPrefab", "LoadPrefabAsync", "AllocGameObjectRes", "LoadGameObject"}
REFLECTION = {"GetType", "GetComponent", "GetComponentInChildren"}
CHILD = {"FindChild", "FindChildComponent"}
CALLS = REGISTRY | WINDOW | LOAD | CHILD | {"Find"} | REFLECTION
MARKERS = re.compile(r"\b(?:" + "|".join(sorted(CALLS | {"StartsWith", "EndsWith"})) + r")\s*(?:\(|<)|"
                     r"\.\s*name\s*(?:[.=!])")
CONST_MARKER = re.compile(r"\bconst\s+(?:string|String)\b")


def argument_ranges(tokens, start):
    start += 1
    first, stack, result = start, [], []
    for index in range(start, len(tokens)):
        token = tokens[index][1]
        if len(result) > 8:
            return []
        if token in ("(", "[", "{"):
            stack.append({"(": ")", "[": "]", "{": "}"}[token])
        elif stack and token == stack[-1]:
            stack.pop()
        elif not stack and token in (",", ")"):
            if index > first:
                result.append((first, index))
            first = index + 1
            if token == ")":
                return result
        elif not stack and token in (";", "}", "]"):
            return []
    return []


def decoded(token):
    if token[0] == "string":
        return _decode_csharp_string(token[1])
    if token[1].startswith('@"'):
        return token[1][2:-1].replace('""', '"')
    if token[1].startswith('"""') and token[1].endswith('"""'):
        delimiter = len(token[1]) - len(token[1].lstrip('"'))
        value = token[1][delimiter:-delimiter]
        if value.startswith(("\r", "\n")):
            lines = value.splitlines()
            value = "\n".join(line.removeprefix(lines[-1]) for line in lines[1:-1])
        return value
    return None


def utf16_offsets(text):
    # Roslyn indexes UTF-16 code units, while Python indexes code points.
    offsets = {}
    units = 0
    for index, char in enumerate(text):
        offsets[units] = index
        units += 2 if ord(char) > 0xFFFF else 1
    offsets[units] = len(text)
    return offsets


def semantic_rows(path, text, sites):
    if not sites:
        return []
    offsets = utf16_offsets(text)
    result = []
    for site in sites:
        start, end = (offsets[site[key]] for key in ("argumentStart", "argumentEnd"))
        row = dict(sourceFile=path, kind="globalObject" if site["global"] else "nodePath", api=site["api"], old=site["old"], direct=site["direct"],
                   line=site["line"], argumentSpan=[start, end], callOffset=offsets[site["callOffset"]],
                   sink=site["method"], sinkParameter=site["parameter"])
        if site["receiver"] and not row["direct"]:
            row["receiver"] = site["receiver"]
        for key in ("receiverSource", "receiverPath", "receiverResource"):
            if site.get(key):
                row[key] = site[key]
        if site["old"] is None:
            row["expression"] = text[start:end][:200]
        else:
            row.update(span=[offsets[site["start"]], offsets[site["end"]]], token=site["token"])
            if site["constant"]:
                row["constant"] = site["constant"]
            if site["localOffset"] is not None:
                row.update(localOffset=site["localOffset"], localUses=site["localUses"])
        result.append(row)
    return result


def scans(path, text, *, resource_prefix="UI/", sites=()):
    if not sites and not MARKERS.search(text) and resource_prefix.casefold() not in text.casefold():
        return []
    tokens = _csharp_tokens(text)
    values = [token[1] for token in tokens]
    counts = Counter(value for kind, value, *_ in tokens if kind == "id")
    constant = {}
    edits = semantic_rows(path, text, sites)
    semantic_calls = {row["callOffset"] for row in edits}
    used = defaultdict(set)
    if CONST_MARKER.search(text):
        for i, word in enumerate(values[:-5]):
            if word == "const" and values[i + 1] in ("string", "String") and values[i + 3] == "=":
                if values[i + 5] != ";" or decoded(tokens[i + 4]) is None:
                    continue
                name = values[i + 2]
                constant[name] = None if name in constant else i + 4

    transforms = {values[i + 1] for i, value in enumerate(values[:-1])
                  if value in {"Transform", "RectTransform"} and tokens[i + 1][0] == "id"}
    for i, api in enumerate(values[:-1]):
        if api not in CALLS or tokens[i][2] in semantic_calls:
            continue
        j = i + 1
        if values[j] == "<":
            while j < len(values) and tokens[j][0] != "opaque" and values[j] not in (">", "(", ";", "{"):
                j += 1
            if j >= len(values) or values[j] != ">":
                continue
            j += 1
        if j >= len(values) or values[j] != "(":
            continue
        args = argument_ranges(tokens, j)
        if not args:
            continue
        # An invocation cannot end in a parameter declaration followed by a method body.
        end = args[-1][1]
        if end + 1 < len(values) and (values[end + 1] == "{" or values[end + 1:end + 3] == ["=", ">"]):
            continue
        member = i > 1 and values[i - 1] == "."
        receiver = values[i - 2] if member else None
        direct = False
        if api in REGISTRY:
            roles = ("windowId", "resourceKey")
        elif api == "WindowId" and i > 0 and values[i - 1] == "new":
            roles = ("windowId",)
        elif api in WINDOW - {"WindowId"} and j == i + 1:
            roles = ("windowId",)
        elif api in LOAD and (receiver in {"Resources", "Addressables"} or api not in {"Load", "LoadAssetAsync"}):
            roles = ("resourceKey",)
        elif api == "Find" and receiver == "GameObject":
            roles = ("globalObject",)
        elif api == "Find" and (receiver == "transform" or receiver in transforms):
            roles = ("nodePath",)
            direct = receiver == "transform" and (i < 4 or values[i - 3] != "." or values[i - 4] == "this")
        elif api in CHILD:
            roles = (None, "nodePath") if len(args) == 2 else ("nodePath",)
            direct = len(args) == 1 and receiver in {None, "this", "base", "transform"}
        elif (api in REFLECTION and j == i + 1
              and (api != "GetType" or receiver in {"Type", "Assembly"})):
            roles = ("reflectionType",)
        else:
            continue
        for (first, last), kind in zip(args, roles):
            if kind is None:
                continue
            if values[first + 1:first + 2] == [":"]:
                first += 2
            if first >= last:
                continue
            arg_span = tokens[first][2], tokens[last - 1][3]
            idx = first if first + 1 == last else None
            old = decoded(tokens[idx]) if idx is not None else None
            const_name = None
            if old is None and idx is not None and tokens[idx][0] == "id":
                const_name = values[idx]
                initializer = constant.get(const_name)
                if initializer is not None:
                    idx = initializer
                    old = decoded(tokens[idx])
            row = dict(sourceFile=path, kind=kind, api=api, old=old, direct=direct,
                       line=text.count("\n", 0, arg_span[0]) + 1, argumentSpan=list(arg_span),
                       callOffset=tokens[i][2])
            if kind == "nodePath":
                if api in CHILD and len(args) == 2:
                    begin, end = args[0]
                    row["receiver"] = "".join(values[begin:end])
                elif not direct and member:
                    end = i - 1
                    begin = end - 1
                    while begin >= 2 and values[begin - 1] == "." and tokens[begin - 2][0] == "id":
                        begin -= 2
                    row["receiver"] = "".join(values[begin:end])
            if old is None:
                row["expression"] = text[arg_span[0]:arg_span[1]][:200]
            else:
                row["span"] = list(tokens[idx][2:])
                row["token"] = tokens[idx][1]
                if const_name is not None:
                    row["constant"] = const_name
            edits.append(row)
    by_call = defaultdict(list)
    covered_spans = set()
    local_uses = defaultdict(set)
    for row in edits:
        if name := row.get("constant"):
            used[name].add(tuple(row["argumentSpan"]))
        if "localOffset" in row:
            local_uses[row["localOffset"]].add(row["argumentSpan"][0])
    for row in edits:
        by_call[row["callOffset"]].append(row)
        if "span" in row:
            covered_spans.add(tuple(row["span"]))
        name = row.get("constant")
        if name is not None and len(used[name]) + 1 != counts[name]:
            row["unsafeConstant"] = True
        if "localOffset" in row and len(local_uses[row["localOffset"]]) != row["localUses"]:
            row["unsafeConstant"] = True
    for group in by_call.values():
        if len(group) == 2 and group[0]["kind"] == "windowId" and group[1]["kind"] == "resourceKey":
            group[0]["registrationKey"] = group[1]["old"]
    for i, token in enumerate(tokens):
        if token[0] not in {"opaque", "string"} or tuple(token[2:]) in covered_spans:
            continue
        value = decoded(token)
        if value is None:
            continue
        is_resource = value.casefold().startswith(resource_prefix.casefold())
        is_name_use = (values[i - 3:i] in (["name", "=", "="], ["name", "!", "="])
                       or values[i - 2:i] == ["name", "="]
                       or values[i - 4:i] in (["name", ".", "StartsWith", "("], ["name", ".", "EndsWith", "("]))
        if not is_resource and not is_name_use:
            continue
        row = dict(sourceFile=path, old=value, token=token[1], span=list(token[2:]),
                   line=text.count("\n", 0, token[2]) + 1)
        if not is_resource:
            assignment = values[i - 2:i] == ["name", "="]
            prefix = values[i - 4:i] in (["name", ".", "StartsWith", "("], ["name", ".", "EndsWith", "("])
            edits.append(dict(row, kind="unclassifiedNodeName", api="name assignment or comparison",
                              assignment=assignment, prefix=prefix))
        elif values[i + 1:i + 2] == ["+"]:
            edits.append(dict(row, kind="computedResourceKey", api="concatenation"))
        else:
            first_index = i - 3 if values[i - 2:i] == ["]", "="] else i - 2 if values[i - 1:i] == [","] else -1
            first = decoded(tokens[first_index]) if first_index > 0 and values[first_index - 1] in ("{", "[") else None
            if first is None:
                edits.append(dict(row, kind="unclassifiedResourceKey", api="literal"))
            else:
                alias = tokens[first_index]
                edits.append(dict(row, kind="resourceKey", api="registration table"))
                edits.append(dict(row, kind="windowId", api="registration table", old=first,
                                  registrationKey=value, span=list(alias[2:]), token=alias[1]))
    return edits


CLASS_HEADER = re.compile(r"\bclass\s+([A-Za-z_]\w*)\s*(?::\s*([A-Za-z_][\w.]*))?")


def script_declaration(path, text):
    """Find a class named after the file and its first declared base, if any."""
    stem = Path(path).stem
    for match in CLASS_HEADER.finditer(text):
        if match[1] == stem:
            return (match[2] or "").rsplit(".", 1)[-1]
    return None


NAMESPACE = re.compile(r"\bnamespace\s+([\w.]+)\s*[;{]")
NAME_LITERAL = r'(?:"(?P<literal>[^"\\\r\n]+)"|nameof\((?P<symbol>[A-Za-z_]\w*)\))'
NEW_OBJECT = re.compile(r"\bnew\s+(?:UnityEngine\.)?GameObject\s*\(\s*" + NAME_LITERAL)
FACTORY = re.compile(
    r"\b(?:GameObject|RectTransform|Transform|Button|Text|Image|Toggle|Slider|[A-Za-z_]\w*Panel)\s+"
    r"(?P<method>\w+)\s*\((?P<params>[^(){};]*)\)\s*(?:=>|\{)"
)
TEXT_ENTRY = re.compile(r"\b([A-Za-z_]\w+)\s*=\s*(\d+)\s*(?=[,}])")
ENUM = re.compile(r"\benum\s+\w+\s*(?::\s*\w+\s*)?\{([^{}]+)\}")
INTERPOLATED_ASSIGNMENT = re.compile(
    r'(?:\bstring\s+(?P<variable>\w+)\s*=|\.name\s*=)\s*\$"'
    r'(?P<prefix>[A-Za-z_][A-Za-z0-9_]*)?(?P<parts>\{\w+\}(?:_\{\w+\})*)";'
)
TEMPLATE_CALL = re.compile(
    r"\b(?:Creat(?:e)?|Add|Load|Alloc|Instantiate|Insert|Bind|Reg(?:ister)?)"
    r"\w*?(?:Window|Widget|Page|Item|View|Prefab|Tab)"
    r"\w*\s*<\s*(?:[\w.]+\.)?([A-Za-z_]\w*)\s*>\s*\("
)
TYPE_NAME_SUFFIX = re.compile(r'\.name\s*=\s*typeof\(\w+\)\.Name\s*\+\s*"_"\s*\+\s*\w+\s*;')


def factory_methods(text):
    """Find methods that pass a name argument to a Unity object constructor or another factory."""
    for declaration in FACTORY.finditer(text):
        args = [part.strip().split() for part in declaration["params"].split(",")]
        body = text[declaration.end():]
        boundary = re.search(r"^ {0,12}(?:(?:public|private|internal|protected)\s|\})", body, re.M)
        if boundary:
            body = body[:boundary.start()]
        body = body[:5000]
        for index, parts in enumerate(args):
            if len(parts) < 2 or parts[0] not in {"string", "String"}:
                continue
            name = re.escape(parts[1])
            if re.search(r"\bnew\s+(?:UnityEngine\.)?GameObject\s*\(\s*" + name + r"\b", body):
                yield declaration["method"], index, None
            for call in re.finditer(r"\b([A-Za-z_]\w*)\(([^(){};]{0,500})\)", body):
                if call[1] == declaration["method"]:
                    continue
                for position, arg in enumerate(call[2].split(",")):
                    if re.fullmatch(name, arg.strip()):
                        yield declaration["method"], index, (call[1], position)


def factory_names(text, methods):
    for match in NEW_OBJECT.finditer(text):
        yield match["literal"] or match["symbol"]
    if not methods or not any(name + "(" in text for name in methods):
        return
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(methods))) + r")\s*\(")
    for call in pattern.finditer(text):
        for position in methods[call[1]]:
            prefix = r"(?:[^(),;\r\n]*,\s*){" + str(position) + "}"
            match = re.match(r"\s*" + prefix + NAME_LITERAL, text[call.end():call.end() + 512])
            if match:
                yield match["literal"] or match["symbol"]


def name_patterns(text):
    if ".name" not in text or '$"' not in text:
        return
    for match in INTERPOLATED_ASSIGNMENT.finditer(text):
        variable = match["variable"]
        if variable and not re.search(r"\.name\s*=\s*" + re.escape(variable) + r"\s*;",
                                      text[match.end():match.end() + 350]):
            continue
        yield match["prefix"] or "", match["parts"].count("{")
