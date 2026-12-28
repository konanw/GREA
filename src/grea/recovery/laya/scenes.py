"""Node trees of ``.lh`` and ``.ls`` files as flat rows in Unity's space.

The mirrored X axis turns a position into (-x, y, z) and a rotation into (-x, y, z, -w). Cameras and directional lights
look along -Z in LayaAir and along +Z in Unity, so they also turn half around their own Y axis.
"""

from . import particles

FACING = ("Camera", "DirectionLight", "SpotLight")
SKINNED = ("SkinnedMeshSprite3D", "SimpleSkinnedMeshSprite3D")
KNOWN = {"Sprite3D", "MeshSprite3D", *SKINNED, "TrailSprite3D", "ShuriKenParticle3D", "Camera", "DirectionLight", "PointLight", "SpotLight", "Scene3D"}


def place(props):
    x, y, z = props.get("position", (0, 0, 0))
    a, b, c, d = props.get("rotation", (0, 0, 0, -1))
    return [-x, y, z], [-a, b, c, -d], list(props.get("scale", (1, 1, 1)))


def half_turn(rotation):
    """The rotation followed by half a turn around its own Y axis."""
    x, y, z, w = rotation
    return [-z, w, x, -y]


class Tree:
    """One file: ``rows`` for the importer and what it uses."""

    def __init__(self, document, name):
        self.name, self.rows, self.gaps, self.files = name, [], [], dict(meshes=set(), materials=set(), clips=set())
        self.numbers, self.waiting = {}, []
        self.props = document["data"].get("props", {})
        root = document["data"]
        if root["type"] == "Scene3D":
            for child in root.get("child", []):
                self._add(child, -1, "")
        else:
            self._add(root, -1, "")
        for row, value in self.waiting:
            row["bones"] = [self.numbers.get(bone, -1) for bone in value.get("bones", [])]
            row["root"] = self.numbers.get(value.get("rootBone"), -1)
            if -1 in row["bones"] or row["root"] < 0:
                self.gaps.append(("bone-missing", self.name))

    def _use(self, kind, path):
        if path:
            self.files[kind].add(path)
        return path

    def _add(self, node, parent, way):
        kind, props = node["type"], node.get("props", {})
        position, rotation, scale = place(props)
        index, name = len(self.rows), props.get("name") or kind
        turned = kind in FACING
        if turned:
            rotation = half_turn(rotation)
        row = dict(name=name, parent=parent, active=props.get("active", True), fixed=props.get("isStatic", False), layer=props.get("layer", 0), position=position, rotation=rotation, scale=scale)
        self.rows.append(row)
        if "instanceID" in node:
            self.numbers[node["instanceID"]] = index
        if kind not in KNOWN:
            self.gaps.append(("node-type", kind))
        if turned and node.get("child"):
            self.gaps.append(("children-of-turned-node", name))
        if kind == "MeshSprite3D" or kind in SKINNED:
            self._mesh(row, props, kind in SKINNED)
            if props.get("animatorTexture"):
                self.gaps.append(("baked-animation", name))
        elif kind == "TrailSprite3D":
            row["trail"] = [self._trail(props)]
        elif kind == "ShuriKenParticle3D":
            value, gaps = particles.convert(props)
            self.gaps += gaps
            self._use("materials", value["renderer"][0]["material"])
            self._use("meshes", value["renderer"][0]["mesh"])
            row["particle"] = [value]
        elif kind == "Camera":
            row["camera"] = [dict(view=props.get("fieldOfView", 60), near=props.get("nearPlane", .3), far=props.get("farPlane", 1000), flat=props.get("orthographic", False),
                                  height=props.get("orthographicVerticalSize", 10) / 2, color=props.get("clearColor", (0, 0, 0, 1)), clear=props.get("clearFlag", 1), port=props.get("viewport", (0, 0, 1, 1)))]
        elif kind.endswith("Light"):
            row["light"] = [dict(kind={"DirectionLight": "sun", "PointLight": "point"}.get(kind, "spot"), color=props.get("color", (1, 1, 1)), strength=props.get("intensity", 1),
                                 range=props.get("range", 10), angle=props.get("spotAngle", 30))]
        for component in node.get("components", []):
            self._component(row, component)
        for child in node.get("child", []):
            self._add(child, index, f"{way}/{name}")

    def _mesh(self, row, props, skinned):
        value = dict(mesh=self._use("meshes", props.get("meshPath")), materials=[self._use("materials", material.get("path")) or "" for material in props.get("materials", [])],
                     casts=props.get("castShadow", False), receives=props.get("receiveShadows", False), shown=props.get("enableRender", True))
        if props.get("lightmapIndex", -1) >= 0 and "lightmapScaleOffset" in props:
            value.update(lightmap=props["lightmapIndex"], lightmapPlace=props["lightmapScaleOffset"])
        else:
            value.update(lightmap=-1, lightmapPlace=[1, 1, 0, 0])
        if skinned:
            box = props.get("boundBox")
            if box:
                low, high = box["min"], box["max"]
                value["bounds"] = [-high[0], low[1], low[2], -low[0], high[1], high[2]]
            self.waiting.append((value, props))
            row["skin"] = [value]
        else:
            row["mesh"] = [value]

    def _trail(self, props):
        colors = props.get("colorGradient") or {}
        return dict(time=props.get("time", 5), distance=props.get("minVertexDistance", .1), width=props.get("widthMultiplier", 1), mode=props.get("textureMode", 0),
                    widthKeys=[value for key in props.get("widthCurve") or [dict(time=0, value=1)] for value in (key["time"], key["value"], key.get("inTangent", 0), key.get("outTangent", 0))],
                    colors=[value for key in colors.get("colorKeys") or [dict(time=0, value=(1, 1, 1))] for value in (key["time"], *key["value"][:3])],
                    alphas=[value for key in colors.get("alphaKeys") or [dict(time=0, value=1)] for value in (key["time"], key["value"])], steps=colors.get("mode", 0) == 1,
                    materials=[self._use("materials", material.get("path")) or "" for material in props.get("materials", [])])

    def _component(self, row, component):
        kind = component["type"]
        if kind == "Animator":
            row["animator"] = [dict(layers=[dict(name=layer["name"], weight=layer.get("weight", 1), adds=layer.get("blendingMode", 0) == 1,
                                                 states=[dict(name=state["name"], clip=self._use("clips", state.get("clipPath")) or "") for state in layer.get("states", [])])
                                            for layer in component.get("layers", [])], play=component.get("playOnWake", True), always=component.get("cullingMode", 0) == 0)]
        elif kind in ("PhysicsCollider", "Rigidbody3D", "CharacterController"):
            if kind == "Rigidbody3D":
                pull = component.get("gravity") if component.get("overrideGravity") else None
                row["body"] = [dict(mass=component.get("mass", 1), held=component.get("isKinematic", False), drag=component.get("linearDamping", 0), turnDrag=component.get("angularDamping", 0),
                                    falls=pull is None or any(pull))]
            for shape in component.get("shapes", []):
                x, y, z = shape.get("center", (0, 0, 0))
                name = shape.get("type")
                if name not in ("BoxColliderShape", "SphereColliderShape", "CapsuleColliderShape", "MeshColliderShape"):
                    self.gaps.append(("collider-shape", str(name)))
                    continue
                row.setdefault("colliders", []).append(dict(kind=name.removesuffix("ColliderShape").lower(), center=[-x, y, z], size=shape.get("size", (1, 1, 1)), radius=shape.get("radius", .5),
                                                            height=shape.get("height", 2), axis=shape.get("orientation", 1), trigger=component.get("isTrigger", False),
                                                            mesh=self._use("meshes", shape.get("mesh")) or "", convex=shape.get("convex", False)))
        else:
            self.gaps.append(("component", kind))

    def child(self, start, way):
        """The row that an animation path names below a row, or None."""
        for name in filter(None, way.split("/")):
            start = next((index for index, row in enumerate(self.rows) if row["parent"] == start and row["name"] == name), None)
            if start is None:
                return None
        return start
