"""Read Unity text hierarchies without changing object or component identity."""
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import json
import re
import unicodedata

HEADER = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?[ \t]*\r?$", re.M)
NAME = re.compile(r"^  m_Name:[ \t]*(.*?)[ \t]*\r?$", re.M)
OBJECT = re.compile(r"^  m_GameObject: \{fileID: (-?\d+)\}", re.M)
PARENT = re.compile(r"^  m_Father: \{fileID: (-?\d+)\}", re.M)
SCRIPT = re.compile(r"^  m_Script: \{fileID: -?\d+, guid: ([a-fA-F0-9]{32}),", re.M)
GUID = re.compile(rb"^guid: ([a-fA-F0-9]{32})\s*$", re.M)
CLONE = "(Clone)"
WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+")
PASCAL = re.compile(r"[A-Z][A-Za-z0-9]*\Z")
WINDOW_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\.[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
ROLES = dict(btn="Button", button="Button", txt="Label", text="Label", dtext="Label",
             img="Image", dimg="Image", icon="Icon", scroll="ScrollList", item="Item",
             rect="", tf="", trans="", go="", eff="Effect", toggle="Toggle", slider="Slider")
VAGUE = {"clone", "gameobject", "node", "object", "unnamed", "newgameobject"}
CALLBACK = re.compile(r"^\s*m_MethodName: ([A-Za-z_]\w*)", re.M)
TEXT_KEY = re.compile(r"^  (?:m_)?(?:Text|Label|Localization)(?:Id|Key): ([A-Za-z0-9_.-]+)", re.M | re.I)
ASSET_GUID = re.compile(r"guid: ([a-fA-F0-9]{32})")
COMPONENT_ROLES = {
    "Animator": "Animator", "Animation": "Animation", "Button": "Button", "Toggle": "Toggle",
    "Slider": "Slider", "ScrollRect": "ScrollList", "Image": "Image", "RawImage": "Image",
    "Text": "Text", "TextMeshProUGUI": "Text", "Canvas": "Canvas", "InputField": "Input",
    "TMP_InputField": "Input", "SpriteRenderer": "Image", "ParticleSystem": "Effect",
    "MeshRenderer": "Mesh", "HorizontalLayoutGroup": "Container", "VerticalLayoutGroup": "Container",
    "GridLayoutGroup": "Container",
}
UI_GUIDS = {
    "4e29b1a8efbd4b44bb3f3716e73f07ff": "Button",
    "fe87c0e1cc204ed48ad3b37840f39efc": "Image",
    "5f7201a12d95ffc409449d95f23cf332": "Text",
    "f4688fdb7df04437aeb418b961361dc5": "TextMeshProUGUI",
}


def folded(value):
    return unicodedata.normalize("NFC", value).casefold()


def words(value):
    if not re.fullmatch(r"[A-Za-z0-9_ -]+", value):
        return []
    return [part for token in re.split(r"[_ -]+", value) for part in WORDS.findall(token)]


def pascal(parts):
    return "".join(word[:1].upper() + word[1:] for word in parts)


def node_name(old):
    lifted = old.startswith("m_")
    name = re.sub(r"\s*\((\d+)\)$", r" \1", old.removesuffix(CLONE))
    parts = words(name[2:] if lifted else name)
    if not parts or "".join(parts).lower() in VAGUE:
        return old, "node semantics require review"
    ordinals = ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")
    if parts[-1].isdigit():
        parts[-1] = "".join(ordinals[int(digit)] for digit in parts[-1])
    if not lifted and PASCAL.fullmatch(old) and not old[-1:].isdigit():
        return old, None
    role = ROLES.get(parts[0].lower()) if lifted else None
    if role is not None:
        parts = parts[1:]
        if not parts:
            return old, "node role has no semantic name"
        if role and parts[-1].casefold() != role.casefold():
            parts.append(role)
    proposed = pascal(parts)
    if not PASCAL.fullmatch(proposed):
        return old, "node name requires review"
    return proposed, None


def role_for(node, scripts):
    types = [*node.components, *(scripts.get(guid, UI_GUIDS.get(guid, "")) for guid in node.scripts)]
    for name in ("Button", "Toggle", "Slider", "InputField", "TMP_InputField", "ScrollRect",
                 "Text", "TextMeshProUGUI", "Image", "RawImage"):
        if name in types:
            return COMPONENT_ROLES[name]
    if node.callbacks and any(re.match(r"On(?:Button)?Click", name) for name in node.callbacks):
        return "Button"
    prefix = re.match(r"m_([a-z]+)", node.name)
    if prefix and (role := ROLES.get(prefix[1])):
        return "Text" if role == "Label" else role
    return next((COMPONENT_ROLES[name] for name in types if name in COMPONENT_ROLES),
                "Root" if node.parent is None else "Container")


def semantic_name(node, role, text_keys):
    if role == "Button":
        actions = {match[1] for callback in node.callbacks
                   if (match := re.fullmatch(r"(?:On)?(?:Button)?Click_?([A-Z][A-Za-z0-9]+)", callback))}
        if len(actions) == 1:
            action = actions.pop()
            if not action[-1].isdigit():
                return action if action.endswith("Button") else action + "Button", None
    proposed, issue = node_name(node.name)
    if issue and role == "Text":
        keys = {text_keys.get(key, key) for key in node.text_keys if key != "0"}
        stems = {pascal([word.lower() for word in words(re.sub(r"^(?:ID_|LABEL_|TEXT_|COMM_)+", "", key))])
                 for key in keys if re.search(r"[A-Za-z]", key) and not key[-1:].isdigit()}
        stems.discard("")
        if len(stems) == 1:
            return stems.pop() + "Label", None
    return proposed, issue


def guid_for(meta):
    if not meta.is_file():
        return None
    match = GUID.search(meta.read_bytes())
    return match[1].decode().lower() if match else None


@dataclass
class Node:
    file_id: str
    name: str
    span: tuple[int, int]
    parent: str | None = None
    path: tuple[str, ...] = ()
    scripts: list[str] = field(default_factory=list)
    components: list[str] = field(default_factory=list)
    callbacks: list[str] = field(default_factory=list)
    text_keys: list[str] = field(default_factory=list)


@dataclass
class Asset:
    path: str
    guid: str | None
    nodes: dict[str, Node]
    roots: list[Node]
    issues: list[str]
    by_leaf: dict[str, list[Node]] = field(default_factory=dict)
    resources: str | None = None
    animation_owners: list[tuple[str, str]] = field(default_factory=list)


def read_asset(path, text, guid):
    nodes, transforms, components, animation_owners = {}, {}, [], []
    issues = []
    headers = list(HEADER.finditer(text))
    if not headers:
        issues.append("asset is not Unity text YAML")
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        kind, identity, stripped = header.groups()
        if stripped or kind == "1001":
            if "nested or stripped Prefab instances require review" not in issues:
                issues.append("nested or stripped Prefab instances require review")
            continue
        if kind == "1":
            match = NAME.search(text, header.end(), end)
            if match is None:
                issues.append(f"GameObject {identity} has no scalar m_Name")
                continue
            name = match[1]
            if name.startswith('"'):
                try:
                    name = json.loads(name)
                except ValueError:
                    name = None
            elif name.startswith("'") and name.endswith("'"):
                name = name[1:-1].replace("''", "'")
            elif name.startswith("'") or re.fullmatch(r"[|>][1-9+-]*", name):
                name = None
            if not isinstance(name, str):
                issues.append(f"GameObject {identity} has an unsupported m_Name")
                continue
            if identity in nodes:
                issues.append(f"duplicate GameObject fileID {identity}")
            nodes[identity] = Node(identity, name, match.span(1))
        elif kind in ("4", "224", "225"):
            obj, parent = (pattern.search(text, header.end(), end) for pattern in (OBJECT, PARENT))
            if obj and parent:
                if identity in transforms:
                    issues.append(f"duplicate Transform fileID {identity}")
                transforms[identity] = obj[1], parent[1]
        else:
            obj, script = (pattern.search(text, header.end(), end) for pattern in (OBJECT, SCRIPT))
            if obj:
                body = text[header.end():end]
                component = body.strip().partition(":")[0]
                if kind == "114":
                    for marker, name in (("m_OnClick:", "Button"), ("m_Transition:", "Selectable"),
                                         ("m_Text:", "Text"), ("m_Sprite:", "Image")):
                        if re.search(r"^  " + marker, body, re.M):
                            component = name
                            break
                components.append((obj[1], component, script[1].lower() if script else None,
                                   CALLBACK.findall(body), TEXT_KEY.findall(body)))
                if kind in {"95", "111"}:
                    links = re.findall(r"guid: ([a-fA-F0-9]{32})", body)
                    animation_owners.extend((link.lower(), obj[1]) for link in links)
    for obj, component, script, callbacks, keys in components:
        if node := nodes.get(obj):
            if script:
                node.scripts.append(script)
            if component and component != "MonoBehaviour":
                node.components.append(component)
            node.callbacks.extend(callbacks)
            node.text_keys.extend(keys)
    attached = set()
    for obj, parent in transforms.values():
        if obj not in nodes:
            continue
        if obj in attached:
            issues.append(f"GameObject {obj} has multiple Transforms")
        attached.add(obj)
        if parent and parent != "0":
            if parent not in transforms or transforms[parent][0] not in nodes:
                issues.append(f"GameObject {obj} has an unresolved Transform parent")
            else:
                nodes[obj].parent = transforms[parent][0]
    for obj in sorted(set(nodes) - attached):
        issues.append(f"GameObject {obj} has no Transform")
    by_leaf = defaultdict(list)
    for node in nodes.values():
        chain, seen = [node.name], {node.file_id}
        parent = node.parent
        while parent is not None:
            if parent in seen:
                issues.append(f"cyclic Transform ancestry at {node.file_id}")
                break
            seen.add(parent)
            ancestor = nodes[parent]
            chain.append(ancestor.name)
            parent = ancestor.parent
        node.path = tuple(reversed(chain))
        by_leaf[node.name].append(node)
    parts = Path(path).with_suffix("").parts
    resources = next(("/".join(parts[i + 1:]) for i, part in enumerate(parts) if part == "Resources"), None)
    return Asset(path, guid, nodes, [node for node in nodes.values() if node.parent is None],
                 issues, dict(by_leaf), resources, animation_owners)


def matches(asset, root, value, *, exact=False):
    """Resolve a root-relative path or a QA name/path suffix, preserving template identity."""
    parts = tuple(part.removesuffix(CLONE) for part in value.split("/"))
    if not all(parts) or value.startswith("/"):
        return []
    return [
        node for node in asset.by_leaf.get(parts[-1], ())
        if node.path[:len(root.path)] == root.path and (
            node.path[len(root.path):] == parts if exact
            else ((len(node.path) >= len(root.path) + len(parts) or (node.file_id == root.file_id and len(parts) == 1))
                  and node.path[-len(parts):] == parts)
        ) and under(asset, node, root)
    ]


def lookup(asset, root, value):
    """Walk a Transform.Find path with exact child names and a unique match at each hop."""
    for part in value.split("/"):
        children = [node for node in asset.by_leaf.get(part, ()) if node.parent == root.file_id]
        if len(children) != 1:
            return None
        root = children[0]
    return root


def under(asset, node, root):
    parent = node
    for _ in range(len(node.path) - len(root.path)):
        if parent.parent is None:
            return False
        parent = asset.nodes[parent.parent]
    return parent.file_id == root.file_id


def projected(value, path):
    return "/".join(new + (CLONE if old.endswith(CLONE) else "")
                    for old, new in zip(value.split("/"), path[-len(value.split("/")):]))
