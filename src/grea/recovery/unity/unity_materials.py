"""What a glTF material takes from a Unity material: its main texture, how that is tiled, and how it is blended.

Unity materials have no fixed layout; the shader decides which properties it reads. The rules here use only what the
material states. A material without a main texture stays without one: a normal or reflection map is never put in its
place. The tint is reported and not applied, because not every shader uses it.
"""
import math
import os
from urllib.parse import quote

# In this order, the first property that refers to a texture is the main one.
MAIN_TEXTURES = ("_MainTex", "_BaseMap", "_BaseColorMap", "_Albedo", "_MainTexture", "_DiffuseTex",
                 "_BaseTex", "_Diffuse", "_AlbedoMap", "_Texture")
TINTS = {"_BaseMap": ("_BaseColor", "_Color"), "_BaseColorMap": ("_BaseColor", "_Color")}
QUEUES = {"background": 1000, "geometry": 2000, "alphatest": 2450, "transparent": 3000, "overlay": 4000}
FIRST_CUTOUT, LAST_CUTOUT = 2450, 2500
CUTOFFS = ("_Cutoff", "_AlphaCutoff", "_AlphaClipThreshold")
MIN_SHARED = 6  # letters and digits a mesh and its own texture have in common at the start of their names


def main_texture(properties):
    """``(property name, texture entry)`` of the main texture, or None. ``properties`` is ``m_SavedProperties``."""
    entries = dict(properties.m_TexEnvs)
    for name in MAIN_TEXTURES:
        if name in entries and entries[name].m_Texture:
            return name, entries[name]
    return None


def tiling(entry):
    """``(scale x, scale y, offset x, offset y)`` as Unity states it, or None for the plain (1, 1, 0, 0)."""
    values = (entry.m_Scale.x, entry.m_Scale.y, entry.m_Offset.x, entry.m_Offset.y)
    if not all(math.isfinite(value) for value in values) or values == (1, 1, 0, 0):
        return None
    return values


def texture_transform(tiled):
    """The glTF ``(offset u, offset v, scale u, scale v)`` of a Unity tiling.

    Unity computes ``v * scale + offset`` with V upwards. The exported V is ``1 - v``, so the same place is
    ``V * scale + (1 - scale - offset)``.
    """
    scale_x, scale_y, offset_x, offset_y = tiled
    return offset_x, 1 - scale_y - offset_y, scale_x, scale_y


def tint(properties, texture_property):
    """The colour the shader may multiply the texture with, as ``[r, g, b, a]``, or None when there is none."""
    colours = dict(properties.m_Colors or ())
    for name in TINTS.get(texture_property, ("_Color", "_BaseColor")):
        if name in colours:
            values = [round(float(getattr(colours[name], part)), 6) for part in "rgba"]
            return values if all(math.isfinite(value) for value in values) else None
    return None


def shader_tags(shader):
    """``(queue or None, render type)`` a shader declares for its first sub-shader."""
    shaders = shader.m_ParsedForm.m_SubShaders if shader.m_ParsedForm else ()
    tags = {name.lower(): value.lower() for name, value in (shaders[0].m_Tags.tags if shaders else ())}
    name, sign, step = tags.get("queue", ""), 1, 0
    for mark in "+-":
        if mark in name:
            name, _, number = name.partition(mark)
            sign, step = (1 if mark == "+" else -1), int(number) if number.strip().isdigit() else 0
            break
    queue = QUEUES.get(name.strip())
    return None if queue is None else queue + sign * step, tags.get("rendertype", "")


def writer_spec(part, up):
    """The shared glTF writer's material of one described sub-mesh; ``up`` leads from its .glb to the output directory."""
    uri = part["texture"] and up + quote(part["texture"])
    return (part["material"], uri, None if part["alphaMode"] == "OPAQUE" else part["alphaMode"],
            texture_transform(part["tiling"]) if part["tiling"] else None, part.get("alphaCutoff"))


def alpha_mode(material, read_shader):
    """``BLEND``, ``MASK`` or None for an opaque material.

    A material's own queue counts; -1 leaves it to the shader, and ``read_shader()`` returns ``shader_tags`` of it or
    None when it is not at hand. Without any sign the material is opaque, whatever its texture has in the alpha channel:
    many textures keep other data there.
    """
    return alpha_mode_of(alpha_signs(material), read_shader)


def alpha_signs(material):
    """``[queue, render type, whether it is set to blend, whether it is set to cut out]`` as the material itself states."""
    properties = material.m_SavedProperties
    floats = dict([*(properties.m_Floats or ()), *(properties.m_Ints or ())])
    queue = -1 if material.m_CustomRenderQueue is None else material.m_CustomRenderQueue
    kind = {name.lower(): value.lower() for name, value in (material.stringTagMap or ())}.get("rendertype", "")
    return [queue, kind, floats.get("_Surface") == 1, floats.get("_AlphaClip") == 1]


def alpha_mode_of(signs, read_shader):
    """As ``alpha_mode``, from what ``alpha_signs`` returned."""
    queue, kind, blended, cut = signs
    if queue < 0 and not blended:
        shader_queue, shader_kind = read_shader() or (None, "")
        queue = queue if shader_queue is None else shader_queue
        kind = kind or shader_kind
    if queue > LAST_CUTOUT or blended or kind == "transparent":
        return "BLEND"
    return "MASK" if queue >= FIRST_CUTOUT or cut or kind == "transparentcutout" else None


def alpha_cutoff(material):
    """The alpha below which a cut-out material draws nothing, or None when it does not say."""
    floats = dict(material.m_SavedProperties.m_Floats or ())
    for name in CUTOFFS:
        if name in floats and 0 < floats[name] <= 1:
            return round(float(floats[name]), 6)
    return None


def _own_texture(mesh_name, texture):
    """Whether a texture is named after the mesh: its name is part of the mesh's, or most of the start is the same."""
    name = "".join(letter for letter in (texture or "").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() if letter.isalnum())
    mesh = "".join(letter for letter in mesh_name.lower() if letter.isalnum())
    shared = len(os.path.commonprefix([name.rstrip("0123456789"), mesh]))
    return (len(name) >= MIN_SHARED and name in mesh
            or shared >= MIN_SHARED and shared >= 0.6 * min(len(name.rstrip("0123456789")), len(mesh)))


def effect_layers(mesh_name, drawings):
    """Which drawings of one mesh are a glow laid over the body, as a set of positions.

    Games draw a character a second time in the same place with a blended, moving pattern that is added to the body's
    colour. glTF cannot add colours, so there the pattern covers the body. ``drawings`` holds the sub-mesh descriptions of
    each renderer that draws the mesh. Only when one of them has a texture named after the mesh are others told
    to be layers: those that are blended throughout and use no other texture named after the mesh. Everything else,
    such as several cut-out parts of one mesh, is left alone.
    """
    def textures(parts):
        return {part["texture"] for part in parts if part["texture"]}

    def solid(parts):
        return any(part["alphaMode"] != "BLEND" for part in parts)

    named = [i for i, parts in enumerate(drawings) if any(_own_texture(mesh_name, texture) for texture in textures(parts))]
    if len(drawings) < 2 or not named:
        return set()
    body = min(named, key=lambda i: (not solid(drawings[i]), i))
    return {i for i, parts in enumerate(drawings) if i != body and not solid(parts)
            and not any(_own_texture(mesh_name, texture) for texture in textures(parts) - textures(drawings[body]))}
