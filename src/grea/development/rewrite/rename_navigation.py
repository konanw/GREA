"""Connect inferred window IDs to the supported typed navigation entry points."""
import json
import re


TYPE_NAME = re.compile(r"\bstatic string LegacyName\(Type (\w+)\)\s*=>\s*(\1\.Name)\s*;")
FALLBACK_KEY = re.compile(r'\b(\w+)\.TryGetValue\((\w+)\.Name, out var (\w+)\)\s*\?\s*\3\s*:\s*("[^"]+/"\s*\+\s*\2\.Name)')
FIND_NAME = re.compile(r"\bFind\(string (\w+)\)\s*=>\s*\w+\.TryGetValue\((\1),")
REGISTER_NAME = re.compile(r"\bRegisterResourcePath\(string (\w+), string (\w+)\)\s*=>\s*\w+\[(\1)\]")


def navigation_edits(path, text, windows):
    if "RewriteWindowNames" in text:
        return [], [dict(code="NAVIGATION_ALREADY_ADAPTED", path=path)]
    anchors = [(pattern, group, replacement) for pattern, group, replacement in (
        (TYPE_NAME, 2, r"RewriteWindowNames.Id(\1.Name)"),
        (FALLBACK_KEY, 4, r"RewriteWindowNames.Key(\2.Name, \4)"),
        (FIND_NAME, 2, r"RewriteWindowNames.Id(\1)"),
        (REGISTER_NAME, 3, r"RewriteWindowNames.Id(\1)"),
    )]
    edits, issues = [], []
    for pattern, group, replacement in anchors:
        matched = list(pattern.finditer(text))
        if len(matched) != 1:
            issues.append(dict(code="NAVIGATION_BINDING_UNPROVEN", path=path, anchor=pattern.pattern))
            continue
        match = matched[0]
        edits.append((*match.span(group), match[group], match.expand(replacement)))
    if issues:
        return [], issues
    ids, keys = {}, {}
    for row in windows:
        if row["needsReview"]:
            continue
        old, new = row["old"], row["new"]
        names = set(row["aliases"]) | {new["rootName"], old.get("typeName"), new.get("typeName")}
        for alias in sorted(name for name in names if name):
            if ids.setdefault(alias, row["id"]) != row["id"]:
                issues.append(dict(code="NAVIGATION_ALIAS_COLLISION", path=path, alias=alias))
        keys[row["id"]] = new["contentKey"]
    if issues:
        return [], issues

    def table(name, values):
        entries = "".join(f"            [{json.dumps(key)}] = {json.dumps(value)},\n"
                          for key, value in sorted(values.items()))
        return (
            f"        private static readonly global::System.Collections.Generic.Dictionary<string, string> {name} =\n"
            "            new global::System.Collections.Generic.Dictionary<string, string>(global::System.StringComparer.Ordinal)\n"
            "        {\n" + entries + "        };\n"
        )

    insertion = (
        "\n\n    private static class RewriteWindowNames\n    {\n" +
        table("Ids", ids) + table("Keys", keys) +
        "        internal static string Id(string value) => value != null && Ids.TryGetValue(value, out var id) ? id : value;\n"
        "        internal static string Key(string value, string fallback) => Keys.TryGetValue(value, out var key) ? key : fallback;\n"
        "    }\n"
    )
    end = TYPE_NAME.search(text).end()
    edits.append((end, end, "", insertion))
    return edits, []
