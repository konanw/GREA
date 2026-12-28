"""LayaAir materials as Unity materials: built-in types here, a game's own types through a mapping file.

A mapping file is JSON: ``{"<type>": {"shader": FILE, "includes": [FILE], "name": SHADER_NAME, "properties": {source: target},
"modes": {"<renderMode>": {"queue": N, "numbers": {name: value}}}, "numbers": {name: value},
"present": {source: {name: value}}, "defines": {define: {name: value}}, "animated": {source: target}}}``. ``present``
switches a feature on when the material has the texture or number, ``defines`` when it sets a shader define. Shader files are relative to the mapping file. A source property without an entry keeps its
name with a leading underscore.
"""

import re

# OpenGL constants of LayaAir -> UnityEngine.Rendering.BlendMode and CompareFunction.
BLEND = {0: 0, 1: 1, 768: 3, 769: 6, 770: 5, 771: 10, 772: 7, 773: 8, 774: 2, 775: 4, 776: 9}
COMPARE = {0: 0, 512: 1, 513: 2, 514: 3, 515: 4, 516: 5, 517: 6, 518: 7, 519: 8}
TINT = {"texture": "_MainTex", "tilingOffset": "_MainTex_ST", "color": "_TintColor"}
SURFACE = {"albedoTexture": "_MainTex", "tilingOffset": "_MainTex_ST", "albedoColor": "_Color", "albedoIntensity": "_Intensity", "enableVertexColor": "_VertexColor",
           "alphaTestValue": "_Cutoff", "enableLighting": "_Lighting", "specularColor": None, "shininess": None}
BUILTIN = {
    "Laya.UnlitMaterial": dict(shader="Textured.shader", name="Game/World/Textured", properties=SURFACE),
    "Laya.BlinnPhongMaterial": dict(shader="Lit.shader", name="Game/World/Lit", properties=SURFACE),
    "Laya.EffectMaterial": dict(shader="Glow.shader", name="Game/Effect/Tinted", properties=TINT, vectors={"_TintColor": [.5, .5, .5, .5]}),
    "Laya.TrailMaterial": dict(shader="Glow.shader", name="Game/Effect/Tinted", properties=TINT, vectors={"_TintColor": [.5, .5, .5, .5]}),
    "Laya.PBRStandardMaterial": dict(shader="Lit.shader", name="Game/World/Lit", properties=SURFACE, simplified=True),
    "Laya.PBRSpecularMaterial": dict(shader="Lit.shader", name="Game/World/Lit", properties=SURFACE, simplified=True),
    "Laya.ShurikenParticleMaterial": dict(shader="Glow.shader", name="Game/Effect/Tinted", properties=TINT, vectors={"_TintColor": [.5, .5, .5, .5]}),
}
HANDLED = {"name", "type", "textures", "vectors", "defines", "renderQueue", "renderStates", "renderMode", "alphaTest", "cull", "blend", "srcBlend", "dstBlend", "depthTest", "depthWrite"}


def states(source):
    """Blending, culling and depth of a material as shader numbers."""
    row = {**{key: source[key] for key in ("cull", "blend", "srcBlend", "dstBlend", "depthTest", "depthWrite") if key in source}, **(source.get("renderStates") or [{}])[0]}
    if not row:
        return {}
    out = {}
    if {"blend", "srcBlend", "dstBlend"} & set(row):
        mixing = bool(row.get("blend", 1))  # a type that always mixes only stores how
        first, second = (BLEND.get(row.get(key, plain), plain) if mixing else plain for key, plain in (("srcBlend", 1), ("dstBlend", 0)))
        out.update(_SrcBlend=first, _DstBlend=second, _SrcBlendAlpha=first if mixing else 1, _DstBlendAlpha=second)
    if "cull" in row:
        out["_Cull"] = row["cull"]
    if "depthTest" in row:
        out["_ZTest"] = COMPARE.get(row["depthTest"], 4)
    if "depthWrite" in row:
        out["_ZWrite"] = int(row["depthWrite"])
    return out


def target_name(rule, name):
    """The Unity property of a source property, or None when it has no meaning in Unity."""
    names = rule.get("properties", {})
    return names[name] if name in names else "_" + name.lstrip("_")


PICTURE, SPECIAL = re.compile(r"albedo|base|diffuse|main", re.I), re.compile(r"normal|bump|matcap|rough|metal|noise|mask|ramp|light|emis|reflect|spec|occlu", re.I)
LIT = re.compile(r"enablelighting|islight_on|light_?color|shadow_?color|diffuse", re.I)
COLOR = re.compile(r"^_*(albedo|base|main|tint|diffuse)?_?(color|tint)$", re.I)


def guess(source):
    """The main picture, its place and the color of an unknown type, by their names; the rest has no meaning here."""
    names = {}
    pictures = [row["name"] for row in source.get("textures") or [] if row.get("path")]
    main = next((name for name in pictures if PICTURE.search(name) and not SPECIAL.search(name)), None) or next((name for name in pictures if not SPECIAL.search(name)), None)
    if main:
        names.update({main: "_MainTex", main + "ST": "_MainTex_ST", main + "_ST": "_MainTex_ST"})
    for row in source.get("vectors") or []:
        if row["name"].lstrip("_").lower() in ("tilingoffset", "u_tilingoffset"):
            names[row["name"]] = "_MainTex_ST"
        elif COLOR.match(row["name"]) and "_Color" not in names.values():
            names[row["name"]] = "_Color"
    return names


def convert(source, rules):
    """(row for the importer, gaps) of one material; ``rules`` are the built-in and the given types."""
    kind, gaps = source.get("type"), []
    rule = rules.get(kind)
    if rule is None:
        gaps.append(("material-type", kind))
        lit = any(LIT.search(name) for name in [*source.get("defines", ()), *(row["name"] for row in source.get("vectors") or [])])
        rule = dict(BUILTIN["Laya.BlinnPhongMaterial" if lit else "Laya.UnlitMaterial"], properties=guess(source))
    elif rule.get("simplified"):
        gaps.append(("material-simplified", kind))
    numbers = {"_SrcBlend": 1, "_DstBlend": 0, "_SrcBlendAlpha": 1, "_DstBlendAlpha": 0, "_Cull": 2, "_ZTest": 4, "_ZWrite": 1, **rule.get("numbers", {}), **states(source)}
    mode = rule.get("modes", {}).get(str(source.get("renderMode", rule.get("mode", 0))), {})
    numbers.update(mode.get("numbers", {}))
    vectors, textures = dict(rule.get("vectors", {})), {}
    for row in source.get("textures") or []:
        name = target_name(rule, row["name"])
        if name and row.get("path"):
            textures[name] = row
    for row in source.get("vectors") or []:
        name = target_name(rule, row["name"])
        if name:
            vectors[name] = row["value"]
    for name, value in source.items():
        if name not in HANDLED and isinstance(value, (int, float)):
            target = target_name(rule, name)
            if target:
                numbers[target] = float(value)
    present = {row["name"] for row in source.get("textures") or [] if row.get("path")} | set(source)
    for name, values in rule.get("present", {}).items():
        if name in present:
            numbers.update(values)
    for name in source.get("defines", ()):
        numbers.update(rule.get("defines", {}).get(name, {}))
    if source.get("alphaTest"):
        numbers["_Clip"] = 1
    if "ADDTIVEFOG" in source.get("defines", ()):
        numbers["_FogToBlack"] = 1
    queue = source.get("renderQueue", mode.get("queue", 2000))
    return dict(shader=rule["name"], queue=queue, textures=textures, vectors=vectors, numbers=numbers), gaps
