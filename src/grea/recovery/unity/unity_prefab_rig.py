"""Rigs taken from prefabs, for packages whose clips come without an Avatar.

Generic and legacy characters are often shipped without an Avatar: the skeleton is just the node tree of the prefab, in
another bundle than the clips. A clip names a node by the CRC-32 of its path below the object that plays it, so every
object with an ``Animator`` or ``Animation`` component is a possible rig, and in a prefab without one its root and the
root's children are.

A clip goes to the rig that plays it, through the component's own list, its controller, or an override of that. A clip no
component refers to (the game loads it by name) goes to the rig that has the nodes it turns: at least
``MIN_SHARE`` of them and two or more. Between rigs that fit equally well, the one closest to the clip's
package is taken: the same bundle, the same directory, the one with most of the nodes the clips move, then the most
words in common in their names. How many fitted is reported, because the variants of one character often share all
their clips.
"""
import re
from types import SimpleNamespace

from grea.recovery.unity.unity_animation import EULER, ROTATION, TRANSFORM_TYPE, read_skeleton
from grea.recovery.unity.unity_bundle_set import cab_name, quiet
from grea.recovery.unity.unity_legacy_clip import curve_paths, path_hash

MIN_SHARE = 0.7
MAX_NODES = 20000  # of one prefab; more is a scene or a damaged tree
RENDERER = "SkinnedMeshRenderer"
PLAYERS = ("Animator", "Animation")
_READ = {"Transform", "RectTransform", "GameObject", RENDERER, *PLAYERS}
_WORD = re.compile(r"[a-z]{3,}|\d{2,}")


def object_key(file, pointer):
    """``(serialized file, path id)`` of what a type-tree pointer in ``file`` refers to, or None."""
    number, path_id = pointer["m_FileID"], pointer["m_PathID"]
    if not path_id or not 0 <= number <= len(file.externals):
        return None
    return cab_name(file.externals[number - 1].path if number else file.name), path_id


def clip_nodes(clip):
    """``(hashes of the nodes a clip turns, or of all it moves when it turns none, hashes of all it moves)``."""
    if clip.get("m_Legacy"):
        turned, moved = ({path_hash(path) for path in paths} for paths in curve_paths(clip))
    else:
        rows = [row for row in clip["m_ClipBindingConstant"]["genericBindings"] if row["typeID"] == TRANSFORM_TYPE]
        moved = {row["path"] for row in rows}
        turned = {row["path"] for row in rows if row["attribute"] in (ROTATION, EULER)}
    return turned or moved, moved


def fits(nodes, held):
    """Whether a skeleton that has ``held`` of a clip's ``nodes`` is one the clip was made for."""
    return held >= 2 and held >= MIN_SHARE * nodes


def _words(*names):
    return {word for name in names for word in _WORD.findall(name.lower())}


def _vector(value, keys):
    return [value[key] for key in keys]


class _Hierarchy:
    """The node trees of one serialized file."""

    def __init__(self, file):
        self.file = file
        self.nodes, self.objects, self.components = {}, {}, {}
        for path_id, reader in file.objects.items():
            kind = reader.type.name
            if kind not in _READ:
                continue
            tree = reader.read_typetree()
            if kind == "GameObject":
                self.objects[path_id] = tree
            elif kind in ("Transform", "RectTransform"):
                self.nodes[path_id] = tree
            else:
                self.components.setdefault(tree["m_GameObject"]["m_PathID"], []).append((kind, path_id, tree))

    def roots(self):
        return [path_id for path_id, node in self.nodes.items() if node["m_Father"]["m_PathID"] not in self.nodes]

    def name(self, node):
        return self.objects.get(self.nodes[node]["m_GameObject"]["m_PathID"], {}).get("m_Name", "")

    def on(self, node):
        """The components of a node, as ``[(class name, path id, type tree)]``."""
        return self.components.get(self.nodes[node]["m_GameObject"]["m_PathID"], ())

    def children(self, node):
        return [child["m_PathID"] for child in self.nodes[node]["m_Children"] if child["m_PathID"] in self.nodes]

    def below(self, top):
        """``[(node, position of its parent, path below top, whether it and all above it are active)]``, parents first."""
        rows, stack, seen = [], [(top, -1, "", True)], set()
        while stack:
            node, parent, path, active = stack.pop()
            if node in seen or len(seen) >= MAX_NODES:
                raise ValueError("the node tree of %s is circular or too large" % self.name(top))
            seen.add(node)
            active = active and bool(self.objects.get(self.nodes[node]["m_GameObject"]["m_PathID"], {}).get("m_IsActive", 1))
            rows.append((node, parent, path, active))
            at = len(rows) - 1
            stack += [(child, at, (path + "/" if path else "") + self.name(child), active)
                      for child in reversed(self.children(node))]
        return rows


class PrefabRigs:
    """The rigs in the prefabs of a ``BundleSet``, read once when a package first needs one. ``among`` names the only bundles that hold any,
    when that is known."""

    def __init__(self, bundles, among=None):
        self._among = among
        self._bundles = bundles
        self.failures = []  # bundles whose prefabs could not be read: [dict(source, reason)]
        self._rigs = None
        self._players = {}  # clip key -> [rig number]
        self._holders = {}  # node hash -> [rig number]

    @property
    def rigs(self):
        if self._rigs is None:
            self._read_all()
        return self._rigs

    def _read_all(self):
        self._rigs, controllers = [], {}
        with quiet():
            for relative in sorted(self._bundles.paths if self._among is None else self._among):
                try:
                    package = self._bundles.open(relative)
                    for file in package.members:
                        controllers.update(self._controllers(file))
                        self._rigs += self._read(package, relative, file)
                except Exception as error:  # noqa: BLE001 - one bad prefab must not hide the rigs of the others
                    self.failures.append(dict(source=relative, reason="%s: %s" % (type(error).__name__, str(error)[:160])))
        for number, rig in enumerate(self._rigs):
            for controller in rig.pop("controllers"):
                rig["clips"] |= self._controller_clips(controllers, controller)
            for key in rig["clips"]:
                self._players.setdefault(key, []).append(number)
            for value in {bone["hash"] for bone in rig["bones"]}:
                self._holders.setdefault(value, []).append(number)

    @staticmethod
    def _controllers(file):
        """``{controller key: (clip keys, the controller it overrides)}``."""
        found = {}
        for path_id, reader in file.objects.items():
            if reader.type.name == "AnimatorController":
                keys, base = [object_key(file, clip) for clip in reader.read_typetree()["m_AnimationClips"]], None
            elif reader.type.name == "AnimatorOverrideController":
                tree = reader.read_typetree()
                keys = [object_key(file, clip["m_OverrideClip"]) for clip in tree["m_Clips"]]
                base = object_key(file, tree["m_Controller"])
            else:
                continue
            found[cab_name(file.name), path_id] = {key for key in keys if key}, base
        return found

    @staticmethod
    def _controller_clips(controllers, key):
        clips, seen = set(), set()
        while key in controllers and key not in seen:
            seen.add(key)
            found, key = controllers[key]
            clips |= found
        return clips

    def _read(self, package, relative, file):
        kinds = {reader.type.name for reader in file.objects.values()}
        if not kinds & {RENDERER, *PLAYERS}:
            return []
        tree, rigs = _Hierarchy(file), []
        for root in tree.roots():
            nodes = tree.below(root)
            renderers = [(path_id, active, component["m_Bones"]) for node, _, _, active in nodes
                         for kind, path_id, component in tree.on(node) if kind == RENDERER]
            players = [node for node, *_ in nodes if any(kind in PLAYERS for kind, *_ in tree.on(node))]
            if not renderers and not players:
                continue
            for top in players or [root, *tree.children(root)]:
                rig = self._rig(package, relative, tree, top, renderers)
                rigs.append(dict(rig, name=tree.name(root) or tree.name(top)))
        return rigs

    def _rig(self, package, relative, tree, top, renderers):
        rows = tree.below(top)
        hashes = {node: path_hash(path) for node, _, path, _ in rows}
        clips, controllers, bones = set(), [], None
        for kind, _, component in tree.on(top):
            if kind == "Animation":
                listed = [component["m_Animation"], *component["m_Animations"]]
                clips |= {key for key in (object_key(tree.file, clip) for clip in listed) if key}
            elif kind == "Animator":
                controllers.append(object_key(tree.file, component["m_Controller"]))
                if not component.get("m_HasTransformHierarchy", 1):
                    bones = self._avatar(package, tree.file, component["m_Avatar"])
        if bones is None:
            bones = [dict(hash=hashes[node], parent=parent, path=path,
                          translation=_vector(tree.nodes[node]["m_LocalPosition"], "xyz"),
                          rotation=_vector(tree.nodes[node]["m_LocalRotation"], "xyzw"),
                          scale=_vector(tree.nodes[node]["m_LocalScale"], "xyz")) for node, parent, path, _ in rows]
        drawn = []
        for path_id, active, pointers in renderers:
            # A bone outside this rig stays None. A renderer with no bones at all belongs to a rig whose node tree was left out.
            joints = [None if bone["m_FileID"] else hashes.get(bone["m_PathID"]) for bone in pointers]
            if not joints or any(joint is not None for joint in joints):
                drawn.append(dict(path_id=path_id, active=active, bones=joints))
        return dict(source=relative, file=tree.file.name, bones=bones, renderers=drawn, clips=clips,
                    controllers=[key for key in controllers if key])

    @staticmethod
    def _avatar(package, file, pointer):
        """The skeleton of a prefab built with "Optimize Game Objects", whose bones are only in its Avatar."""
        if not pointer["m_PathID"]:
            return None
        try:
            return read_skeleton(package.follow(file, SimpleNamespace(**pointer)).read_typetree())
        except Exception:  # noqa: BLE001 - without its Avatar the prefab still has the nodes that were kept
            return None

    def assign(self, package, keys, clips):
        """Give each clip of ``package`` a rig: ``(groups, clips without one)``.

        ``keys`` holds the ``(serialized file, path id)`` of every clip. A group is ``dict(rig, clips, referenced,
        candidates)``: how many of its clips the prefab itself plays, and the most rigs that fitted one of them.
        """
        rigs, groups, waiting, left, shares = self.rigs, {}, [], [], {}
        words, moved, held = _words(package), set(), {}
        for clip in clips:
            moved |= clip_nodes(clip)[1]
        players = [self._players.get(key, ()) for key in keys]
        for numbers in players:
            for number in numbers:
                shares[number] = shares.get(number, 0) + 1

        def closeness(number):
            if number not in held:
                rig = rigs[number]
                held[number] = (rig["source"] == package, self._bundles.same_directory(rig["source"], package),
                                len(moved & {bone["hash"] for bone in rig["bones"]}),
                                len(words & _words(rig["source"], rig["name"])))
            return held[number]

        def put(number, clip, candidates, referenced):
            group = groups.setdefault(number, dict(rig=rigs[number], clips=[], referenced=0, candidates=0))
            group["clips"].append(clip)
            group["referenced"] += referenced
            group["candidates"] = max(group["candidates"], candidates)

        for clip, numbers in zip(clips, players, strict=True):
            if numbers:  # the rig that plays most of the package, so that its clips stay together
                put(max(numbers, key=lambda n: (shares[n], *closeness(n), -n)), clip, len(numbers), True)
            else:
                waiting.append(clip)
        for clip in waiting:
            nodes, counts = clip_nodes(clip)[0], {}
            for value in nodes:
                for number in self._holders.get(value, ()):
                    counts[number] = counts.get(number, 0) + 1
            most = max(counts.values(), default=0)
            if not fits(len(nodes), most):
                left.append(clip)
                continue
            equal = [number for number, count in counts.items() if count == most]
            put(max(equal, key=lambda n: (n in groups, *closeness(n), bool(rigs[n]["renderers"]), -len(rigs[n]["bones"]), -n)),
                clip, len(equal), False)
        return list(groups.values()), left
