"""What a glTF material takes from a Unity material: its main texture, how that is tiled, and how it is blended.

Unity materials have no fixed layout; the shader decides which properties it reads. The rules here use only what the
material states. A material without a main texture stays without one: a normal or reflection map is never put in its
place. The tint is reported and not applied, because not every shader uses it.
"""
import math

# In this order, the first property that refers to a texture is the main one.
MAIN_TEXTURES = ("_MainTex", "_BaseMap", "_BaseColorMap", "_Albedo", "_MainTexture", "_DiffuseTex")
TINTS = {"_BaseMap": ("_BaseColor", "_Color"), "_BaseColorMap": ("_BaseColor", "_Color")}
QUEUES = {"background": 1000, "geometry": 2000, "alphatest": 2450, "transparent": 3000, "overlay": 4000}
FIRST_CUTOUT, LAST_CUTOUT = 2450, 2500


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


def alpha_mode(material, read_shader):
    """``BLEND``, ``MASK`` or None for an opaque material.

    A material's own queue counts; -1 leaves it to the shader, and ``read_shader()`` returns ``shader_tags`` of it or
    None when it is not at hand. Without any sign the material is opaque, whatever its texture has in the alpha channel:
    many textures keep other data there.
    """
    properties = material.m_SavedProperties
    floats = dict([*(properties.m_Floats or ()), *(properties.m_Ints or ())])
    queue = -1 if material.m_CustomRenderQueue is None else material.m_CustomRenderQueue
    kind = {name.lower(): value.lower() for name, value in (material.stringTagMap or ())}.get("rendertype", "")
    blended, cut = floats.get("_Surface") == 1, floats.get("_AlphaClip") == 1
    if queue < 0 and not blended:
        shader_queue, shader_kind = read_shader() or (None, "")
        queue = queue if shader_queue is None else shader_queue
        kind = kind or shader_kind
    if queue > LAST_CUTOUT or blended or kind == "transparent":
        return "BLEND"
    return "MASK" if queue >= FIRST_CUTOUT or cut or kind == "transparentcutout" else None
