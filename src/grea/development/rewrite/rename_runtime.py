"""Resolve hosted window names separately from prefab and C# type names."""
from collections import defaultdict
import re

from grea.kernel.errors import fail
from .rename_assets import CLONE
from .rename_code import _csharp_tokens, utf16_offsets

FIELDS = {"windowId": "windowName", "typeName": "typeName", "prefabRoot": "rootName", "prefabClone": "rootName"}
# The supported typed navigation bridge stores its legacy key in an entry and
# forwards it through a prefab binding interface. Match actual tokens so
# comments and string contents cannot supply evidence for a hop.
BRIDGE_HOPS = (
    r"static string LegacyName \( Type (\w+) \) = > (?:RewriteWindowNames \. Id \( )?\1 \. Name(?: \))? ;",
    r"string (\w+) = LegacyName \( typeof \( T \) \) ; .*?\bLoad \( Begin \( \1 ,",
    r"Entry Begin \( string (\w+) , [^{}]* \{ [^{}]* new Entry \( \1 ,",
    r"(?:public |private )?Entry \( string (\w+) , [^{}]* \{ [^{}]*?\bName = \1 ;",
)


def split_root(value):
    first, separator, tail = value.lstrip("/").partition("/")
    return first.removesuffix(CLONE), separator + tail, "/" if value.startswith("/") else ""


def alias_index(windows):
    aliases = defaultdict(dict)
    for row in windows:
        if row["needsReview"]:
            continue
        for names in (row["old"], row["new"]):
            for field in ("rootName", "typeName", "windowName"):
                if name := names.get(field):
                    aliases[name][row["id"]] = row
        aliases[row["id"]][row["id"]] = row
    return aliases


def infer_rule(path, text, sites):
    tokens = _csharp_tokens(text)
    joined = " ".join(token[1] if token[0] not in {"string", "opaque"} else "$literal" for token in tokens)
    if not all(len(list(re.finditer(pattern, joined))) == 1 for pattern in BRIDGE_HOPS):
        return None

    # Roslyn resolves the overload and traces the name argument through the
    # binding implementation to a Unity GameObject.name assignment.
    binding_calls = {tokens[i + 2][2] for i in range(len(tokens) - 11)
                     if [token[1] for token in tokens[i:i + 12]] ==
                     ["prefab", ".", "Bind", "(", "entry", ".", "Window", ",", "entry", ".", "Name", ","]}
    offsets = utf16_offsets(text)
    bindings = [site for site in sites if site.get("writesGameObjectName") and
                offsets.get(site["callOffset"]) in binding_calls and
                set(site["profiles"]) == {"Standalone", "Editor"}]
    if len(bindings) != 1:
        return None
    return dict(kind="windowId", origin="inferred", sourceFile=path, line=bindings[0]["line"],
                binding=bindings[0]["method"])


def resolve(inventory):
    path = inventory.navigation_source
    inferred = None
    if path and inventory.path_sites.get(path):
        inferred = infer_rule(path, inventory.read(path).decode("utf-8-sig"), inventory.path_sites[path])
    explicit = inventory.approved.get("rules", {}).get("runtimeWindowNames")
    if explicit is None:
        return inferred
    if (not isinstance(explicit, dict) or not isinstance(explicit.get("kind"), str) or explicit["kind"] not in FIELDS or
            not isinstance(explicit.get("reason"), str) or not explicit["reason"].strip()):
        fail("RENAME_RUNTIME_RULE", inventory.project,
             "rules.runtimeWindowNames needs a kind (windowId, typeName, prefabRoot, prefabClone) and reason")
    if inferred:
        if explicit["kind"] != inferred["kind"]:
            fail("RENAME_RUNTIME_RULE", inventory.project, "The configured runtime name contradicts the inferred host binding")
        return inferred
    return dict(kind=explicit["kind"], origin="rules", reason=explicit["reason"])


def projected_root(window, rule):
    kind = rule["kind"]
    name = window["new"].get(FIELDS[kind])
    if name and kind == "prefabClone":
        name += CLONE
    return name


def bind_name(row, candidates, rule):
    if row["needsReview"] and row["kind"] == "globalObject":
        return  # Retain the existing review for an unresolved prefab child path.
    window_id = row.get("windowId")
    if window_id:
        candidates = {key: window for key, window in candidates.items() if key == window_id}
    if rule is None or len(candidates) != 1:
        row.update(kind="unclassifiedNameLiteral", needsReview=True,
                   reason="runtime window name needs a proven host rule and a unique window")
        return
    window = next(iter(candidates.values()))
    _, tail, prefix = split_root(row["new"])
    if (name := projected_root(window, rule)) is None:
        row.update(kind="unclassifiedNameLiteral", needsReview=True,
                   reason="runtime rule cannot resolve a name for this window")
        return
    row.update(new=prefix + name + tail, runtimeWindowId=window["id"])
