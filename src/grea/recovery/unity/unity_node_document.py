"""A prefab or a scene as one JSON document: its nodes, where they are, and every component with its fields.

Positions are local, in Unity's axes. ``path`` of a node is unique within the document: siblings of one name get a number, as in ``Arm[2]``,
and references between objects of the same file use it.
"""
TRANSFORMS = ("Transform", "RectTransform")
DEEPEST = 200
_PLACE = {"m_LocalPosition": "position", "m_LocalRotation": "rotation", "m_LocalScale": "scale", "m_AnchorMin": "anchorMin", "m_AnchorMax": "anchorMax",
          "m_AnchoredPosition": "anchoredPosition", "m_SizeDelta": "size", "m_Pivot": "pivot"}


# The bundle was built without type trees, which alone say how the fields of a game's own scripts are laid out.
NO_FIELDS = "the bundle does not say which fields the script has"


def component_ids(game_object):
    """The path ids of a GameObject's components; Unity 5.4 and earlier store them as pairs."""
    return [(item["component"] if isinstance(item, dict) else item[1])["m_PathID"] for item in game_object["m_Component"]]


def script_head(reader):
    """What every ``MonoBehaviour`` starts with (its object, whether it is enabled, its script and name), or None."""
    try:
        head = reader.read_typetree(check_read=False)
        return head if {"m_GameObject", "m_Enabled", "m_Script"} <= set(head) else None
    except Exception:  # noqa: BLE001 - it is damaged
        return None


class Nodes:
    """The GameObjects of one serialized file, linked to their parents. ``bad`` maps the ids that cannot be read to the reason."""

    def __init__(self, file):
        self.file, self.bad = file, {}
        self.objects, self.transforms = {}, {}
        for number, reader in file.objects.items():
            kind = reader.type.name
            if kind != "GameObject" and kind not in TRANSFORMS:
                continue
            try:
                (self.objects if kind == "GameObject" else self.transforms)[number] = reader.read_typetree()
            except Exception as error:  # noqa: BLE001 - its children are still written, at the top
                self.bad[number] = f"{type(error).__name__}: {str(error)[:160]}"
        self.of = {tree["m_GameObject"]["m_PathID"]: number for number, tree in self.transforms.items()}
        self.paths, self.tops = {}, []
        self._place()

    def _place(self):
        """Give every node its path, parents first."""
        tops = [number for number, tree in self.transforms.items() if tree["m_Father"]["m_PathID"] not in self.transforms]
        # An object without a transform, or whose transform is damaged, stands alone.
        lone = [number for number in self.objects if number not in self.of]
        taken, used, stack = set(), {}, []

        def path(parent, name):
            first = full = f"{parent}/{name}" if parent else name
            while full in taken:
                used[first] = used.get(first, 1) + 1
                full = f"{first}[{used[first]}]"
            taken.add(full)
            return full

        for number in tops:
            owner = self.transforms[number]["m_GameObject"]["m_PathID"]
            stack.append((number, "", 0))
            self.tops.append(owner)
        for number in lone:
            self.paths[number] = path("", self.objects[number]["m_Name"])
            self.tops.append(number)
        stack.reverse()
        while stack:
            number, parent, depth = stack.pop()
            tree = self.transforms[number]
            owner = tree["m_GameObject"]["m_PathID"]
            if owner in self.paths:
                raise ValueError("the node tree refers to itself")
            if depth > DEEPEST:
                raise ValueError(f"nodes are nested more than {DEEPEST} deep")
            self.paths[owner] = path(parent, self.objects.get(owner, {}).get("m_Name", f"unreadable {owner}"))
            stack += [(child["m_PathID"], self.paths[owner], depth + 1) for child in reversed(tree["m_Children"]) if child["m_PathID"] in self.transforms]

    def references(self):
        """``{path id: (node path, class name)}`` of every GameObject and component, for references within the file."""
        found = {}
        for number, tree in self.objects.items():
            path = self.paths.get(number, "")
            found[number] = path, "GameObject"
            for part in component_ids(tree):
                if part in self.file.objects:
                    found[part] = path, self.file.objects[part].type.name
        return found

    def document(self, top, tree, script, done):
        """The nested node of GameObject ``top``. ``tree`` converts fields, ``script(pointer)`` names a script class, and
        ``done(path id, class name, reason or None)`` is told about every object that is written or cannot be read."""
        result, stack = [], [(top, None)]
        while stack:
            number, parent = stack.pop()
            data = self.objects.get(number)
            place = self.transforms.get(self.of.get(number), {})
            node = dict(name=data["m_Name"] if data else "", path=self.paths.get(number, ""))
            if data:
                node.update(active=bool(data["m_IsActive"]), layer=data["m_Layer"], tag=data.get("m_Tag") if isinstance(data.get("m_Tag"), str) else data.get("m_Tag", 0))
                done(number, "GameObject", None)
            for field, name in _PLACE.items():
                if field in place:
                    node[name] = tree.value(place[field])
            if place:
                done(self.of[number], self.file.objects[self.of[number]].type.name, None)
            node["components"] = [self._component(part, tree, script, done) for part in (component_ids(data) if data else [])
                                  if part in self.file.objects and self.file.objects[part].type.name not in TRANSFORMS]
            node["children"] = []
            (parent["children"] if parent else result).append(node)
            children = [self.transforms[child["m_PathID"]]["m_GameObject"]["m_PathID"] for child in place.get("m_Children", ()) if child["m_PathID"] in self.transforms]
            stack += [(child, node) for child in reversed(children)]
        return result[0]

    def _component(self, number, tree, script, done):
        reader = self.file.objects[number]
        kind, found = reader.type.name, {}
        try:
            data = reader.read_typetree()
        except Exception as error:  # noqa: BLE001 - one component without its fields must not lose the prefab
            head = script_head(reader) if kind == "MonoBehaviour" else None
            reason = f"{type(error).__name__}: {str(error)[:160]}" if head is None else NO_FIELDS
            done(number, kind, reason)
            if head is None:
                return dict(type=kind, unread=reason)
            return dict(type=script(head["m_Script"]) or kind, enabled=bool(head["m_Enabled"]), unread=reason)
        found["type"] = script(data.get("m_Script")) or kind if kind == "MonoBehaviour" else kind
        if "m_Enabled" in data:
            found["enabled"] = bool(data["m_Enabled"])
        found["fields"] = tree.fields(data, without=("m_Script", "m_Enabled", "m_Name") if kind == "MonoBehaviour" else ("m_Enabled",))
        done(number, kind, None)
        return found
