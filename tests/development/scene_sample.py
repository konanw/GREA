"""A small 3D town made by code: Unity's text files, meshes, an FBX file and textures. Nothing comes from a game.

``town`` writes the good one. Each fault is one change to it, so that a test can tell which change was found."""
import struct
import zlib

from PIL import Image

from grea.kernel import unity_model_ids as ids

HEAD = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"
UNITY = "0000000000000000e000000000000000"
MASK = (1 << 63) - 1


def guid(name):
    """The same made-up GUID for the same name."""
    return f"{ids.xxhash64(name.encode()):016x}{ids.xxhash64(name.encode()[::-1]):016x}"


class Town:
    def __init__(self, root):
        self.root = root
        for folder in ("Assets", "ProjectSettings", "Packages"):
            (root / folder).mkdir(parents=True)

    def file(self, path, text, kind="NativeFormatImporter:\n  mainObjectFileID: 0\n"):
        place = self.root / path
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        (self.root / f"{path}.meta").write_text(f"fileFormatVersion: 2\nguid: {guid(path)}\n{kind}", encoding="utf-8")
        return path

    # ---------- assets ----------

    def mesh(self, path, *triangles):
        """A mesh asset with one part for every number of triangles."""
        parts = "".join(f"  - serializedVersion: 2\n    firstByte: 0\n    indexCount: {count * 3}\n    topology: 0\n    vertexCount: 3\n" for count in triangles)
        return self.file(path, f"{HEAD}--- !u!43 &4300000\nMesh:\n  m_Name: x\n  serializedVersion: 12\n  m_SubMeshes:\n{parts}")

    def texture(self, path, size=(256, 256), *, mode="RGB", largest=2048, compression=1, mipmaps=1, kind=0, own="", power=1):
        Image.new(mode, size, "teal").save(self.root / "picture.png")
        data = (self.root / "picture.png").read_bytes()
        (self.root / "picture.png").unlink()
        default = f"  - serializedVersion: 4\n    buildTarget: DefaultTexturePlatform\n    maxTextureSize: {largest}\n    textureFormat: -1\n    textureCompression: {compression}\n    overridden: 0\n"
        return self.file(path, data, f"TextureImporter:\n  serializedVersion: 13\n  mipmaps:\n    enableMipMap: {mipmaps}\n  isReadable: 0\n  textureFormat: 1\n  maxTextureSize: 2048\n"
                                     f"  nPOTScale: {power}\n  alphaUsage: 1\n  textureType: {kind}\n  textureShape: 1\n  platformSettings:\n{default}{own}  spriteSheet:\n    sprites: []\n")

    def material(self, path, textures=(), queue=-1, shader=None, more=""):
        shader = f"{{fileID: 4800000, guid: {guid(shader)}, type: 3}}" if shader else "{fileID: 46, guid: 0000000000000000f000000000000000, type: 0}"
        rows = "".join(f"    - _Map{index}:\n        m_Texture: {{fileID: 2800000, guid: {guid(name)}, type: 3}}\n        m_Scale: {{x: 1, y: 1}}\n" for index, name in enumerate(textures))
        return self.file(path, f"{HEAD}--- !u!21 &2100000\nMaterial:\n  m_Name: {path.rsplit('/', 1)[-1][:-4]}\n  m_Shader: {shader}\n  m_Parent: {{fileID: 0}}\n"
                               f"  m_CustomRenderQueue: {queue}\n  m_SavedProperties:\n    m_TexEnvs:\n{rows}    m_Floats:\n{more}")

    def model(self, path, objects, version=7400):
        """A binary FBX file with [(name, triangles)] below one top object."""
        return self.file(path, fbx(objects, version), "ModelImporter:\n  internalIDToNameTable: []\n  meshes:\n    fileIdsGeneration: 2\n")

    def pipeline(self, shadows=0, effects=()):
        self.file("Assets/Settings/Pipeline.asset", f"{HEAD}--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: Pipeline\n  m_RendererDataList:\n  - {{fileID: 11400000, guid: {guid('Assets/Settings/Renderer.asset')}, type: 2}}\n"
                  f"  m_SupportsHDR: 0\n  m_MSAA: 1\n  m_MainLightShadowsSupported: {shadows}\n  m_AdditionalLightsRenderingMode: 1\n  m_AdditionalLightShadowsSupported: 0\n  m_ShadowDistance: 50\n")
        listed = "".join(f"  - {{fileID: {index + 1}}}\n" for index, _ in enumerate(effects))
        self.file("Assets/Settings/Renderer.asset", f"{HEAD}--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: Renderer\n  m_RendererFeatures:{' []' if not effects else ''}\n{listed}"
                  + "".join(f"--- !u!114 &{index + 1}\nMonoBehaviour:\n  m_Name: {name}\n  m_Active: {on}\n" for index, (name, on) in enumerate(effects)))
        level = lambda name, shadow: f"  - serializedVersion: 5\n    name: {name}\n    shadows: {shadow}\n    vSyncCount: 0\n    customRenderPipeline: {{fileID: 11400000, guid: {guid('Assets/Settings/Pipeline.asset')}, type: 2}}\n"
        (self.root / "ProjectSettings/QualitySettings.asset").write_text(f"{HEAD}--- !u!47 &1\nQualitySettings:\n  m_QualitySettings:\n{level('Low', 0)}{level('High', 2)}  m_PerPlatformDefaultQuality:\n    Android: 0\n    WebGL: 1\n", encoding="utf-8")
        (self.root / "ProjectSettings/GraphicsSettings.asset").write_text(f"{HEAD}--- !u!30 &1\nGraphicsSettings:\n  m_CustomRenderPipeline: {{fileID: 0}}\n", encoding="utf-8")

    def profile(self, path, effects):
        """A volume profile with [(name, on, changes something)]."""
        return self.file(path, HEAD + "".join(f"--- !u!114 &{index + 1}\nMonoBehaviour:\n  m_Name: {name}\n  active: {on}\n  intensity:\n    m_OverrideState: {changes}\n    m_Value: 1\n"
                                              for index, (name, on, changes) in enumerate(effects)))

    def prefab(self, path, objects):
        return self.file(path, objects.text(), "PrefabImporter:\n  externalObjects: {}\n")

    def scene(self, path, objects):
        return self.file(path, objects.text(), "DefaultImporter:\n  externalObjects: {}\n")


class Objects:
    """The objects of one scene or Prefab. Their IDs are large, as Unity's are, so that those of nested Prefabs do not meet."""

    def __init__(self, name="scene"):
        self.rows, self.name, self.count = [], name, 0

    def new(self):
        self.count += 1
        return ids.xxhash64(f"{self.name} {self.count}".encode()) & MASK

    def _add(self, kind, title, body, ident=None):
        ident = ident or self.new()
        self.rows.append(f"--- !u!{kind} &{ident}\n{title}:\n{body}")
        return ident

    def thing(self, name, father=0, active=1):
        """An empty object. Returns (its ID, the ID of its Transform)."""
        owner, place = self.new(), self.new()
        self._add(1, "GameObject", f"  m_Component:\n  - component: {{fileID: {place}}}\n  m_Name: {name}\n  m_IsActive: {active}\n", owner)
        self._add(4, "Transform", f"  m_GameObject: {{fileID: {owner}}}\n  m_Father: {{fileID: {father}}}\n", place)
        return owner, place

    def drawn(self, name, mesh, materials, father=0, active=1, casts=1, enabled=1, ident=None):
        """An object with a mesh: a path, (path, ID) for one mesh of a model, or a number for one of Unity's own."""
        owner, place = self.thing(name, father, active)
        link = f"{{fileID: {mesh}, guid: {UNITY}, type: 0}}" if isinstance(mesh, int) else f"{{fileID: {mesh[1]}, guid: {guid(mesh[0])}, type: 3}}" if isinstance(mesh, tuple) else "{fileID: 0}" if mesh is None \
            else f"{{fileID: 4300000, guid: {guid(mesh)}, type: 2}}"
        self._add(33, "MeshFilter", f"  m_GameObject: {{fileID: {owner}}}\n  m_Mesh: {link}\n")
        renderer = self._add(23, "MeshRenderer", f"  m_GameObject: {{fileID: {owner}}}\n  m_Enabled: {enabled}\n  m_CastShadows: {casts}\n" + self._materials(materials))
        return owner, place, renderer

    @staticmethod
    def _materials(names):
        return "  m_Materials:\n" + "".join(f"  - {{fileID: 2100000, guid: {guid(name)}, type: 2}}\n" for name in names)

    def skinned(self, name, mesh, materials, bones, father=0):
        owner, _ = self.thing(name, father)
        return self._add(137, "SkinnedMeshRenderer", f"  m_GameObject: {{fileID: {owner}}}\n  m_Enabled: 1\n  m_CastShadows: 1\n{self._materials(materials)}"
                         f"  m_Mesh: {{fileID: 4300000, guid: {guid(mesh)}, type: 2}}\n  m_Bones:\n" + "  - {fileID: 4}\n" * bones)

    def light(self, name, shadows=0, kind=1, baked=4, intensity=1):
        owner, _ = self.thing(name)
        self._add(108, "Light", f"  m_GameObject: {{fileID: {owner}}}\n  m_Enabled: 1\n  serializedVersion: 13\n  m_Type: {kind}\n  m_Color: {{r: 1, g: 1, b: 1, a: 1}}\n  m_Intensity: {intensity}\n"
                  f"  m_Shadows:\n    m_Type: {shadows}\n    m_Resolution: -1\n  m_Lightmapping: {baked}\n")

    def particles(self, name, most, material, father=0):
        owner, _ = self.thing(name, father)
        self._add(198, "ParticleSystem", f"  m_GameObject: {{fileID: {owner}}}\n  lengthInSec: 5\n  InitialModule:\n    serializedVersion: 3\n    maxNumParticles: {most}\n")
        self._add(199, "ParticleSystemRenderer", f"  m_GameObject: {{fileID: {owner}}}\n  m_Enabled: 1\n  m_CastShadows: 0\n{self._materials([material])}")

    def levels(self, name, renderers, father=0):
        owner = father or self.thing(name)[0]
        rows = "".join(f"  - screenRelativeHeight: {.5 / (index + 1)}\n    fadeTransitionWidth: 0\n    renderers:\n    - renderer: {{fileID: {ident}}}\n" for index, ident in enumerate(renderers))
        self._add(205, "LODGroup", f"  m_GameObject: {{fileID: {owner}}}\n  serializedVersion: 2\n  m_LODs:\n{rows}  m_Enabled: 1\n")

    def volume(self, name, profile, active=1):
        owner, _ = self.thing(name, active=active)
        self._add(114, "MonoBehaviour", f"  m_GameObject: {{fileID: {owner}}}\n  m_Enabled: 1\n  m_Script: {{fileID: 11500000, guid: 172515602e62fb746b5d573b38a5fe58, type: 3}}\n  m_IsGlobal: 1\n  weight: 1\n"
                  f"  sharedProfile: {{fileID: 11400000, guid: {guid(profile)}, type: 2}}\n")

    def nested(self, path, changes=(), father=0, gone=()):
        """An instance of a Prefab or model with [(ID there, field, value, link)] changed. Returns the ID of the instance."""
        kind = 3
        rows = "".join(f"    - target: {{fileID: {ident}, guid: {guid(path)},\n        type: {kind}}}\n      propertyPath: {field}\n      value: {value}\n      objectReference: {link or '{fileID: 0}'}\n"
                       for ident, field, value, link in changes)
        out = "".join(f"    - {{fileID: {ident}, guid: {guid(path)}, type: {kind}}}\n" for ident in gone)
        return self._add(1001, "PrefabInstance", f"  serializedVersion: 2\n  m_Modification:\n    serializedVersion: 3\n    m_TransformParent: {{fileID: {father}}}\n    m_Modifications:\n{rows}"
                         f"    m_RemovedComponents: []\n    m_RemovedGameObjects:{' []' if not gone else ''}\n{out}    m_AddedGameObjects: []\n    m_AddedComponents: []\n"
                         f"  m_SourcePrefab: {{fileID: 100100000, guid: {guid(path)}, type: {kind}}}\n")

    def stand_in(self, instance, source, path, kind=4):
        """The placeholder a scene keeps for an object inside a nested Prefab. Returns its ID."""
        ident = self.new()
        self.rows.append(f"--- !u!{kind} &{ident} stripped\nTransform:\n  m_CorrespondingSourceObject: {{fileID: {source}, guid: {guid(path)}, type: 3}}\n  m_PrefabInstance: {{fileID: {instance}}}\n")
        return ident

    def text(self):
        return HEAD + "".join(self.rows)


def fbx(objects, version=7400):
    """A small binary FBX file: every object is a mesh of quads and triangles below one empty top object."""
    wide = version >= 7500
    head = struct.Struct("<QQQB" if wide else "<IIIB")

    def text(value):
        data = value.encode() if isinstance(value, str) else value
        return b"S" + struct.pack("<I", len(data)) + data

    def number(value):
        return b"L" + struct.pack("<q", value)

    def node(name, properties, start, children=()):
        body, at = b"".join(properties), start + head.size + len(name)
        inner, place = b"", at + len(body)
        for child in children:
            inner += child(place + len(inner))
        if children:
            inner += b"\0" * head.size
        return head.pack(at + len(body) + len(inner), len(properties), len(body), len(name)) + name.encode() + body + inner

    def make(name, properties=(), children=()):
        return lambda start: node(name, properties, start, children)

    def shape(index, name, triangles):
        corners = []
        for face in range(triangles // 2):
            corners += [0, 1, 2, -(3 + face % 2) - 1]    # a quad: its last corner is written as a negative number
        corners += [0, 1, -3] * (triangles % 2)
        raw = zlib.compress(struct.pack(f"<{len(corners)}i", *corners))
        return make("Geometry", [number(1000 + index), text(name.encode() + b"\0\x01Geometry"), text("Mesh")],
                    [make("PolygonVertexIndex", [b"i" + struct.pack("<III", len(corners), 1, len(raw)) + raw])])
    things, links = [make("Model", [number(1), text(b"Top\0\x01Model"), text("Null")])], [make("C", [text("OO"), number(1), number(0)])]
    for index, (name, triangles) in enumerate(objects):
        things += [shape(index, name, triangles), make("Model", [number(2000 + index), text(name.encode() + b"\0\x01Model"), text("Mesh")]),
                   make("Material", [number(3000 + index), text(f"Mat{index}".encode() + b"\0\x01Material"), text("")])]
        links += [make("C", [text("OO"), number(2000 + index), number(1)]), make("C", [text("OO"), number(1000 + index), number(2000 + index)]),
                  make("C", [text("OO"), number(3000 + index), number(2000 + index)])]
    data = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", version)
    for part in (make("Objects", (), things), make("Connections", (), links)):
        data += part(len(data))
    return data + b"\0" * head.size


SHADER = 'Shader "Town/%s" {\n  SubShader {\n    Tags { "Queue"="%s" }\n    Pass {\n      %s\n      HLSLPROGRAM\n      ENDHLSL\n    }\n  }\n}\n'
SHADOW = 'Tags { "LightMode"="UniversalForward" }\n    }\n    Pass {\n      Tags { "LightMode"="ShadowCaster" }'


def town(root, scene=None, shadows=0):
    """The good town: a ground, twelve houses with a simpler version, a well from an FBX file, a tree, some smoke and one light without shadows."""
    made = Town(root)
    made.pipeline(shadows)
    made.file("Assets/Town/Solid.shader", SHADER % ("Solid", "Geometry", SHADOW))
    made.file("Assets/Town/Clear.shader", SHADER % ("Clear", "Transparent", "Blend SrcAlpha OneMinusSrcAlpha"))
    made.file("Assets/Town/Late.shader", SHADER % ("Late", "Transparent-400", "Blend One Zero"))
    made.texture("Assets/Town/墙 面.png", (512, 512))
    made.texture("Assets/Town/Leaf.png", (256, 256), mode="RGBA")
    made.material("Assets/Town/Wall.mat", ["Assets/Town/墙 面.png"], shader="Assets/Town/Solid.shader")
    made.material("Assets/Town/Leaf.mat", ["Assets/Town/Leaf.png"], shader="Assets/Town/Clear.shader")
    made.mesh("Assets/Town/House.asset", 1200)
    made.mesh("Assets/Town/HouseFar.asset", 200)
    made.model("Assets/Town/Well.fbx", [("Stones", 301), ("Roof", 80)])
    house = Objects("house")
    top, place = house.thing("House")
    near = house.drawn("near", "Assets/Town/House.asset", ["Assets/Town/Wall.mat"], place)[2]
    far = house.drawn("far", "Assets/Town/HouseFar.asset", ["Assets/Town/Wall.mat"], place)[2]
    house.levels("House", [near, far], top)
    made.prefab("Assets/Town/House.prefab", house)
    objects = scene or Objects()
    _, ground, _ = objects.drawn("Ground", 10209, ["Assets/Town/Wall.mat"])
    for index in range(12):
        objects.nested("Assets/Town/House.prefab", [(top, "m_Name", f"House {index}", None)], ground)
    objects.nested("Assets/Town/Well.fbx")
    objects.drawn("Tree", 10207, ["Assets/Town/Leaf.mat"], ground, casts=0)
    objects.particles("Smoke", 40, "Assets/Town/Leaf.mat")
    objects.light("Sun")
    made.scene("Assets/Town/Town.unity", objects)
    return made
