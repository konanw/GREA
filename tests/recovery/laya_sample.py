"""A small self-made LayaAir scene: two triangles, a skinned bar, a clip, materials, particles, a camera and a map."""

import json
import struct

from PIL import Image


def _text(value):
    raw = value.encode()
    return struct.pack("<H", len(raw)) + raw


def _chunks(version, strings, blocks, extra=b""):
    """``blocks(data)`` writes to the data area and returns the block bytes."""
    data = bytearray()
    names = {name: index for index, name in enumerate(strings)}
    body = [block(data, names) for block in blocks]
    head = _text(version)
    table = b"".join(_text(name) for name in strings)
    size = len(head) + 8 + 2 + 8 * len(body) + 6 + len(extra) + sum(map(len, body))
    # The data area starts after the blocks; the string table stands at its end.
    return (head + struct.pack("<II", size, len(data) + len(table)) + struct.pack("<H", len(body)) + bytes(8 * len(body)) + struct.pack("<IH", len(data), len(strings)) + extra
            + b"".join(body) + bytes(data) + table)


def mesh(elements, rows, indices, bones=(), draws=None, packed=True):
    """rows: one dict per vertex, values as LayaAir stores them (X mirrored, V from the top)."""
    codes = {"POSITION": "3e" if packed else "3f", "NORMAL": "3B" if packed else "3f", "UV": "2e" if packed else "2f", "UV1": "2e" if packed else "2f", "COLOR": "4B" if packed else "4f",
             "BLENDWEIGHT": "4B" if packed else "4f", "BLENDINDICES": "4B"}
    names = ["MESH", "SUBMESH", "sample", ",".join(elements), *[name for name, _ in bones]]

    def main(data, at):
        start = len(data)
        for row in rows:
            for element in elements:
                data += struct.pack("<" + codes[element], *row[element])
        while len(data) % 4:
            data += b"\0"
        faces = len(data)
        data += struct.pack(f"<{len(indices)}H", *indices)
        while len(data) % 4:
            data += b"\0"
        poses = len(data)
        for _, pose in bones:
            data += struct.pack("<16f", *pose)
        out = struct.pack("<HHhIIH", at["MESH"], at["sample"], 1, start, len(rows), at[",".join(elements)]) + struct.pack("<II", faces, 2 * len(indices)) + struct.pack("<6f", *[0] * 6)
        return out + struct.pack("<H", len(bones)) + b"".join(struct.pack("<H", at[name]) for name, _ in bones) + struct.pack("<II", poses, len(data) - poses)

    def part(data, at):
        out = struct.pack("<HhIIH", at["SUBMESH"], 0, 0, len(indices), len(draws or [()]))
        for first, count, local in draws or [(0, len(indices), ())]:
            start = len(data)
            data += struct.pack(f"<{len(local)}H", *local)
            out += struct.pack("<4I", first, count, start, 2 * len(local))
        return out

    return _chunks("LAYAMODEL:" + ("COMPRESSION_0501" if packed else "0501"), names, [main, part])


def clip(tracks, times, split=(), name="move", length=1.0):
    """tracks: (kind, path, owner, properties, [(time index, entering, leaving, value)]); ``split``: numbers of keys with two tangents."""
    strings = ["ANIMATIONS", name]
    for _, path, owner, properties, _ in tracks:
        strings += [part for part in [*path, owner, *properties] if part not in strings]

    def main(_, at):
        out = struct.pack("<HH", at["ANIMATIONS"], len(times)) + struct.pack(f"<{len(times)}f", *times) + struct.pack("<HfBhh", at[name], length, 1, 30, len(tracks))
        number = 0
        for kind, path, owner, properties, keys in tracks:
            out += struct.pack("<BH", kind, len(path)) + b"".join(struct.pack("<H", at[part]) for part in path) + struct.pack("<HH", at[owner], len(properties))
            out += b"".join(struct.pack("<H", at[part]) for part in properties) + struct.pack("<H", len(keys))
            for time, entering, leaving, value in keys:
                number += 1
                out += struct.pack("<B", time) + struct.pack(f"<{len(entering)}e", *entering)
                if kind != 2 and number in split:
                    out += struct.pack(f"<{len(leaving)}e", *leaving)
                out += struct.pack(f"<{len(value)}e", *value)
        return out + struct.pack("<H", 0)

    plain = _chunks("LAYAANIMATION:COMPRESSION_X4", strings, [main], extra=struct.pack("<I", 0))
    flags = struct.pack("<I", len(plain))  # behind everything else
    at = plain.index(struct.pack("<H", 1) + bytes(8)) + 10 + 6
    return plain[:at] + flags + plain[at + 4:] + struct.pack(f"<H{len(split)}H", len(split), *split)


STILL = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def exported(root):
    """A game as LayaAir exports it: references are relative to the file that holds them, and the files are packed."""
    import brotli

    def put(name, data):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(brotli.compress(data if isinstance(data, bytes) else json.dumps(data).encode()))

    corner = dict(POSITION=(0, 0, 0), NORMAL=(127, 255, 127), UV=(0, 0))
    flat = mesh(["POSITION", "NORMAL", "UV"], [corner, dict(corner, POSITION=(-1, 0, 0)), dict(corner, POSITION=(0, 0, 1))], [0, 1, 2])
    put("res/hall/Room/Assets/Model/plate.lm", flat)
    picture = root / "res/hall/Room/Assets/Tex/wood.png"
    picture.parent.mkdir(parents=True)
    Image.new("RGB", (4, 4), (90, 60, 30)).save(picture)
    put("res/hall/Room/Assets/Mat/Deep/toon.lmat", dict(version="LAYAMATERIAL:02", props=dict(type="Laya.OwnToon", name="toon", textures=[
        dict(name="_Matcap", path="../../Tex/gone.png"), dict(name="_BaseColor", path="../../Tex/wood.png")],
        vectors=[dict(name="u_TilingOffset", value=[2, 2, 0, 0]), dict(name="_LightColor", value=[9, 9, 9, 9]), dict(name="_BaseTint", value=[1, .5, 0, 1])])))
    body = dict(type="Rigidbody3D", mass=3, isKinematic=True, overrideGravity=True, gravity=[0, 0, 0], shapes=[dict(type="MeshColliderShape", mesh="Assets/Model/plate.lm", convex=True)])
    plate = node("MeshSprite3D", "Plate", 2, components=[body], meshPath="Assets/Model/plate.lm", materials=[dict(path="Assets/Mat/Deep/toon.lmat")])
    trail = node("TrailSprite3D", "Trail", 3, time=.5, widthMultiplier=2, materials=[dict(path="Assets/Mat/Deep/toon.lmat")], widthCurve=[dict(time=0, value=1, inTangent=0, outTangent=-1), dict(time=1, value=0)],
                 colorGradient=dict(mode=0, colorKeys=[dict(time=0, value=[1, 0, 0])], alphaKeys=[dict(time=0, value=1), dict(time=1, value=0)]))
    baked = node("SimpleSkinnedMeshSprite3D", "Baked", 4, meshPath="Assets/Model/plate.lm", bones=[2], rootBone=2, animatorTexture="Assets/Model/plate.lanit.ls", materials=[])
    put("res/hall/Room/Room.lh", dict(version="LAYAHIERARCHY:02", data=node("Sprite3D", "Room", 1, [plate, trail, baked])))
    (root / "Start.ls").write_text(json.dumps({"_$ver": 1, "_$type": "Scene"}))
    return root


def node(kind, name, number, children=(), components=(), **props):
    base = dict(name=name, active=True, isStatic=False, layer=0, position=[0, 0, 0], rotation=[0, 0, 0, -1], scale=[1, 1, 1])
    return dict(type=kind, instanceID=number, props={**base, **props}, components=list(components), child=list(children))


def write(root):
    """Write the sample; returns the root."""
    def put(name, data):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())

    up = (127, 255, 127)
    corners = [((-1, 0, 0), (0, 1)), ((-1, 0, 2), (0, 0)), ((1, 0, 2), (1, 0)), ((1, 0, 0), (1, 1))]
    # Seen from above in Unity the corners run clockwise.
    put("Assets/Map/floor.lm", mesh(["POSITION", "NORMAL", "UV", "UV1"], [dict(POSITION=(-x, y, z), NORMAL=up, UV=uv, UV1=uv) for (x, y, z), uv in corners], [0, 1, 2, 0, 2, 3]))
    bar = [dict(POSITION=(-x, y, 0), NORMAL=(127, 127, 0), UV=(0, 0), BLENDWEIGHT=(255, 0, 0, 0), BLENDINDICES=(bone, 0, 0, 0)) for x, y, bone in ((0, 0, 0), (0, 1, 0), (1, 1, 0), (0, 1, 0), (0, 2, 0), (1, 2, 0))]
    put("Assets/Hero/bar.lm", mesh(["POSITION", "NORMAL", "UV", "BLENDWEIGHT", "BLENDINDICES"], bar, [0, 1, 2, 3, 4, 5], [("Low", STILL), ("High", STILL[:13] + [-1, 0, 1])], [(0, 3, (0,)), (3, 3, (1,))]))
    put("Assets/Hero/wave.lani", clip([
        (1, ["Low"], "transform", ["localPosition"], [(0, (0, 0, 0), (0, 0, 0), (0, 0, 0)), (1, (1, 0, 0), (1, 0, 0), (1, 0, 0))]),
        (2, ["Low", "High"], "transform", ["localRotation"], [(0, (0,) * 4, (0,) * 4, (0, 0, 0, -1))]),
        (0, ["Body"], "skinnedMeshRenderer", ["material", "_tint", "x"], [(0, (0,), (0,), (1,)), (1, (0,), (2,), (.5,))]),
        (0, ["Body"], "gameObject", ["mystery"], [(0, (0,), (0,), (1,))])], [0, 1], split=(5,)))
    Image.new("RGBA", (4, 4), (200, 100, 50, 255)).save(root / "Assets/Map/floor.png")
    picture = dict(name="albedoTexture", path="Assets/Map/floor.png", propertyParams=dict(filterMode=1, wrapModeU=1, wrapModeV=0, anisoLevel=1))
    put("Assets/Map/floor.lmat", dict(version="LAYAMATERIAL:02", props=dict(type="Laya.BlinnPhongMaterial", name="floor", defines=[], renderQueue=2000, albedoIntensity=1, textures=[picture],
                                                                         vectors=[dict(name="albedoColor", value=[1, 1, 1, 1])], renderStates=[dict(blend=0, cull=2, depthTest=515, depthWrite=True, srcBlend=1, dstBlend=0)])))
    put("Assets/Hero/own.lmat", dict(version="LAYAMATERIAL:02", props=dict(type="Laya.SampleOwnMaterial", name="own", defines=[], renderMode=1, power=2, textures=[dict(picture, name="mainTexture")],
                                                                        vectors=[dict(name="tint", value=[1, .5, 0, 1])])))
    put("Assets/Fx/spark.lmat", dict(version="LAYAMATERIAL:02", props=dict(type="Laya.ShurikenParticleMaterial", name="spark", defines=["ADDTIVEFOG"], renderQueue=3000, textures=[dict(picture, name="texture")], vectors=[],
                                                                        renderStates=[dict(blend=1, cull=0, depthTest=515, depthWrite=False, srcBlend=770, dstBlend=1)])))
    animator = dict(type="Animator", cullingMode=0, playOnWake=True, layers=[dict(name="Base Layer", weight=0, blendingMode=0, states=[dict(name="wave", clipPath="Assets/Hero/wave.lani")])])
    body = node("SkinnedMeshSprite3D", "Body", 4, meshPath="Assets/Hero/bar.lm", materials=[dict(path="Assets/Hero/own.lmat")], bones=[2, 3], rootBone=2, castShadow=True, receiveShadows=True, enableRender=True,
                boundBox=dict(min=[-1, 0, 0], max=[0, 2, 0]))
    put("prefab/Hero.lh", dict(version="LAYAHIERARCHY:02", data=node("Sprite3D", "Hero", 1, [node("Sprite3D", "Low", 2, [node("Sprite3D", "High", 3, position=[0, 1, 0])], position=[-3, 0, 0]), body], [animator])))
    burst = dict(bases=dict(enable=True, emissionRate=7), bursts=[dict(time=0, min=2, max=4)])
    spark = node("ShuriKenParticle3D", "Spark", 11, main=dict(bases=dict(duration=2, looping=False, startLifetimeType=2, startLifetimeConstantMin=.5, startLifetimeConstantMax=1.5, startSpeedConstant=3), randomSeed=1),
                 emission=burst, shape=dict(shapeType=3, bases=dict(enable=True, x=2, y=3, z=4)), renderer=dict(bases=dict(renderMode=1), resources=dict(material="Assets/Fx/spark.lmat")),
                 velocityOverLifetime=dict(bases=dict(enable=True, space=0), velocity=dict(type=0, constant=[1, 2, 3])))
    floor = node("MeshSprite3D", "Floor", 12, components=[dict(type="PhysicsCollider", isTrigger=False, shapes=[dict(type="BoxColliderShape", center=[1, 0, 0], size=[2, 1, 2]), dict(type="MeshColliderShape", mesh="Assets/Map/floor.lm")]), dict(type="GameOwnScript")],
                 meshPath="Assets/Map/floor.lm", materials=[dict(path="Assets/Map/floor.lmat")], position=[5, 0, 0], castShadow=False, receiveShadows=True, enableRender=True, lightmapIndex=0, lightmapScaleOffset=[.5, .5, .1, .2])
    camera = node("Camera", "View", 13, fieldOfView=40, nearPlane=.1, farPlane=50, clearColor=[0, 0, 1, 1], clearFlag=0, position=[0, 2, -5], rotation=[0, 1, 0, 0])
    put("maps/Yard.ls", dict(version="LAYASCENE:02", data=dict(type="Scene3D", child=[floor, spark, camera, node("DirectionLight", "Sun", 14, color=[1, 1, 1], intensity=1)],
                                                              props=dict(name="Yard", ambientColor=[.1, .2, .3], enableFog=True, fogColor=[1, 0, 0], fogStart=2, fogRange=8, lightmaps=[dict(color=dict(path="Assets/Map/floor.png"))]))))
    return root
