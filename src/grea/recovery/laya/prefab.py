"""Expand a LayaAir prefab (``.lh``) graph and resolve its materials and clips.

A prefab is a tree of nodes, each with components. ``MeshFilter`` names the mesh,
``*MeshRenderer`` names the materials, ``Animator`` names the clips. Nodes may embed
other prefabs (``_$prefab``) and patch their inner nodes (``_$override`` /
``_$parent``). References are relative paths whose version suffix (``-xxxxx`` before
the extension) is dropped, so the paths line up with the exported files.

Vector components that are omitted or null take their defaults (0 for vectors, w=1
for quaternions). Format from the public MIT LayaAir 3.x ``HierarchyParser.ts``.
"""

import posixpath
import re

_VERSION_SUFFIX = re.compile(r"-[0-9a-f]{5}(?=\.[^/.]*$)")
_MAIN_TEXTURE = ("u_AlbedoTexture", "albedoTexture", "u_texture")
_MAX_PREFAB_DEPTH = 6


def strip_version(path):
    """Drop a ``-xxxxx`` hash suffix placed before the file extension."""
    return _VERSION_SUFFIX.sub("", path)


def ref_key(ref):
    """A node reference as a key in an id scope.

    A reference may be a plain id, or a list of ids naming the path down through
    nested prefabs (``["outerId", "innerId"]``). Nested-prefab ids are re-keyed into
    the outer scope as ``"outerId/innerId"`` (see :func:`_build_instance`), so a list
    reference is joined with ``"/"`` to match; a plain id passes through unchanged.
    Shared by ``_$override``/``_$parent`` patching and a renderer's ``_bones[]._$ref``.
    """
    if isinstance(ref, list):
        return "/".join(ref)
    return ref


def _vector(data, keys, defaults):
    data = data or {}
    return [float(default if data.get(key) is None else data[key]) for key, default in zip(keys, defaults)]


class Node:
    """One prefab node: name, visibility, local transform, components and children."""

    def __init__(self, data, base):
        self.name = data.get("name") or ""
        self.active = data.get("active", True)
        self.translation = [0.0, 0.0, 0.0]
        self.rotation = [0.0, 0.0, 0.0, 1.0]
        self.scale = [1.0, 1.0, 1.0]
        self.base = base
        self.components = []
        self.children = []
        self.lost = False
        self.lost_ref = None       # the _$prefab reference that could not be instantiated
        self.lost_reason = None
        self.apply(data)

    def apply(self, data):
        transform = data.get("transform") or {}
        if "localPosition" in transform:
            self.translation = _vector(transform["localPosition"], "xyz", (0, 0, 0))
        if "localRotation" in transform:
            self.rotation = _vector(transform["localRotation"], "xyzw", (0, 0, 0, 1))
        if "localScale" in transform:
            self.scale = _vector(transform["localScale"], "xyz", (0, 0, 0))
        if "active" in data:
            self.active = data["active"]
        if data.get("name"):
            self.name = data["name"]


class Context:
    """Supplies JSON loading and reference resolution for the prefab graph."""

    def __init__(self, load_json, by):
        self.load_json = load_json          # source relpath -> parsed JSON dict
        self.by = by                        # cleaned, lowercased relpath -> source relpath
        self.effects = set()                # material source paths that are additive effects

    def resolve(self, base, reference):
        """A relative reference from ``base`` to the source path it names, or None."""
        if not reference:
            return None
        joined = posixpath.join(posixpath.dirname(strip_version(base)), reference)
        return self.by.get(posixpath.normpath(joined).lower())

    def material(self, relpath):
        """Resolve a ``.lmat`` to ``{name, textureSource, alpha, effect}``."""
        try:
            props = self.load_json(relpath)["props"]
            textures = [t for t in props.get("textures", []) if t.get("path") and "internal/" not in t["path"]]
            textures.sort(key=lambda t: t.get("name") not in _MAIN_TEXTURE)
            texture_source = next(
                (source for source in (self.resolve(relpath, t["path"]) for t in textures) if source), None
            )
            queue = props.get("renderQueue", 2000)
            effect = queue >= 3000 and "Effect" in str(props.get("type"))
            if effect:
                self.effects.add(relpath)
            alpha = "BLEND" if queue >= 3000 else "MASK" if queue >= 2450 or props.get("materialRenderMode") == 1 else None
            name = posixpath.splitext(posixpath.basename(strip_version(relpath)))[0]
            return {"name": name, "textureSource": texture_source, "alpha": alpha, "effect": effect}
        except (KeyError, TypeError, ValueError):
            return {"name": posixpath.basename(relpath), "textureSource": None, "alpha": None, "effect": False}


def build(data, base, ids, ctx, depth=0):
    """Build the node tree rooted at ``data``, recording ids in ``ids``.

    ``ids`` is the id scope of the prefab currently being built: every node in it,
    and every component, carries this same scope, so a component's ``_$ref`` ids
    (for example a renderer's ``_bones``) resolve against the prefab they are defined
    in rather than against an outer document that renamed the ids.
    """
    if "_$prefab" in data:
        return _build_instance(data, base, ids, ctx, depth)
    node = Node(data, base)
    ids[data.get("_$id")] = node
    node.components = [(component, base, ids) for component in data.get("_$comp") or []]
    node.children = [build(child, base, ids, ctx, depth) for child in data.get("_$child") or []]
    return node


def _build_instance(data, base, ids, ctx, depth):
    reference = ctx.resolve(base, data["_$prefab"])
    if not reference or depth > _MAX_PREFAB_DEPTH:
        node = Node(data, base)
        node.lost = True
        node.lost_ref = data["_$prefab"]
        node.lost_reason = "nesting too deep" if reference else "prefab not found"
        ids[data.get("_$id")] = node
        return node
    inner = {}
    node = build(ctx.load_json(reference), reference, inner, ctx, depth + 1)
    node.apply(data)
    ids[data.get("_$id")] = node
    for key, value in inner.items():
        ids[f"{data.get('_$id')}/{key}"] = value
    # Overrides and extra children are declared by the OUTER document, so they
    # resolve in the outer ``ids`` scope; the inner prefab keeps its ``inner`` scope.
    for child in data.get("_$child") or []:
        key = ref_key(child.get("_$override") or child.get("_$parent"))
        target = inner.get(key) if key else None
        if "_$override" in child:
            if target:
                target.apply(child)
                _patch(target, child, base, ids)
        else:
            (target or node).children.append(build(child, base, ids, ctx, depth))
    _patch(node, data, base, ids)
    return node


def _patch(node, data, base, scope):
    for component in data.get("_$comp") or []:
        override = component.get("_$override")
        if not override:
            node.components.append((component, base, scope))
            continue
        for index, (existing, existing_base, existing_scope) in enumerate(node.components):
            if existing.get("_$type") == override:
                merged = {**existing, **{k: v for k, v in component.items() if k != "_$override"}}
                node.components[index] = (merged, base if "sharedMaterials" in component else existing_base, existing_scope)
                break


def walk(node):
    yield node
    for child in node.children:
        yield from walk(child)


def clips(component, base, ctx):
    """Animator component -> list of (state_name, clip_source, uuid, looping)."""
    layers = component.get("controllerLayers") or []
    clip_base = base
    if not any(state.get("clip") for layer in layers for state in layer.get("states") or []):
        controller = ctx.resolve(base, (component.get("controller") or {}).get("_$uuid"))
        if controller:
            clip_base = controller
            layers = ctx.load_json(controller).get("controllerLayers") or []
    found = []
    for layer in layers:
        for state in layer.get("states") or []:
            uuid = (state.get("clip") or {}).get("_$uuid")
            if uuid:
                found.append((state.get("name") or "", ctx.resolve(clip_base, uuid), uuid, bool(state.get("_isLooping"))))
    return found
