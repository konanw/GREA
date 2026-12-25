"""Draw a skeleton in its setup pose, to see what a file holds without a Spine runtime.

Regions and meshes are drawn in slot order with their colours. Constraints are not solved, clipping is not applied and every blend mode is drawn as
normal, so this is a likeness and no proof of how a game shows it.
"""

import math

MARGIN = 4


def _multiply(m, a, b, c, d):
    return m[0] * a + m[1] * c, m[0] * b + m[1] * d, m[2] * a + m[3] * c, m[2] * b + m[3] * d


def world(bones):
    """``{bone: (a, b, c, d, x, y)}`` of the setup pose."""
    made, cos, sin = {}, lambda angle: math.cos(math.radians(angle)), lambda angle: math.sin(math.radians(angle))
    for bone in bones:
        turn, across, up = bone.get("rotation", 0), bone.get("scaleX", 1), bone.get("scaleY", 1)
        x_axis, y_axis = turn + bone.get("shearX", 0), turn + 90 + bone.get("shearY", 0)
        own = cos(x_axis) * across, cos(y_axis) * up, sin(x_axis) * across, sin(y_axis) * up
        x, y = bone.get("x", 0), bone.get("y", 0)
        if bone.get("parent") is None:
            made[bone["name"]] = (*own, x, y)
            continue
        parent = made[bone["parent"]]
        place = parent[0] * x + parent[1] * y + parent[4], parent[2] * x + parent[3] * y + parent[5]
        mode = bone.get("inherit") or bone.get("transform") or "normal"
        if mode == "normal":
            own = _multiply(parent, *own)
        elif mode != "onlyTranslation":
            size = math.hypot(parent[0], parent[2])
            if mode == "noRotationOrReflection":  # the size of the parent without its direction
                area = abs(parent[0] * parent[3] - parent[1] * parent[2])
                own = _multiply((size, 0, 0, area / size if size > 1e-6 else 0), *own)
            elif size > 1e-6:  # the direction of the parent without its size
                along, over = parent[0] / size, parent[2] / size
                own = _multiply((along, -over, over, along), *own)
        made[bone["name"]] = (*own, *place)
    return made


def _on(matrix, x, y):
    return matrix[0] * x + matrix[1] * y + matrix[4], matrix[2] * x + matrix[3] * y + matrix[5]


def _region(attachment, matrix):
    """Corners from the top left, clockwise."""
    turn, wide, high = math.radians(attachment.get("rotation", 0)), attachment["width"] * attachment.get("scaleX", 1) / 2, attachment["height"] * attachment.get("scaleY", 1) / 2
    corners = []
    for x, y in ((-wide, high), (wide, high), (wide, -high), (-wide, -high)):
        corners.append(_on(matrix, x * math.cos(turn) - y * math.sin(turn) + attachment.get("x", 0), x * math.sin(turn) + y * math.cos(turn) + attachment.get("y", 0)))
    return corners, [(0, 0), (1, 0), (1, 1), (0, 1)], [(0, 1, 2), (0, 2, 3)]


def _mesh(attachment, matrix, matrices):
    texture = list(zip(attachment["uvs"][::2], attachment["uvs"][1::2]))
    values, points = attachment["vertices"], []
    if len(values) == len(texture) * 2:
        points = [_on(matrix, x, y) for x, y in zip(values[::2], values[1::2])]
    else:
        at = 0
        for _ in texture:
            count, x, y = values[at], 0, 0
            at += 1
            for bone, own_x, own_y, weight in zip(*(values[at + part:at + count * 4:4] for part in range(4))):
                there = _on(matrices[bone], own_x, own_y)
                x, y = x + there[0] * weight, y + there[1] * weight
            at += count * 4
            points.append((x, y))
    corners = attachment["triangles"]
    return points, texture, list(zip(corners[::3], corners[1::3], corners[2::3]))


def _skins(document):
    skins = document.get("skins") or []
    return skins if isinstance(skins, dict) else {skin["name"]: skin.get("attachments") or {} for skin in skins}


def shapes(document, part):
    """``[(picture, points, texture points, triangles, colour)]`` in drawing order. ``part(name)`` gives the picture of a part or None."""
    matrices, skins = world(document["bones"]), _skins(document)
    ordered = [matrices[bone["name"]] for bone in document["bones"]]
    chosen = [name for name in ([name for name in skins if name != "default"][:1] + ["default"]) if name in skins]
    found, missing = [], []
    for slot in document.get("slots") or ():
        key = slot.get("attachment")
        attachment = next((skins[name][slot["name"]][key] for name in chosen if key in skins[name].get(slot["name"], {})), None) if key else None
        if not attachment:
            continue
        kind, shape = attachment.get("type", "region"), attachment
        if kind == "linkedmesh":
            shape = skins.get(attachment.get("skin") or "default", {}).get(slot["name"], {}).get(attachment.get("parent"))
            kind = shape and shape.get("type")
        if kind not in ("region", "mesh"):
            continue
        name, sequence = attachment.get("path") or attachment.get("name") or key, attachment.get("sequence")
        picture = part(name)
        if picture is None and sequence:
            picture = part(f"{name}{sequence.get('start', 0) + sequence.get('setup', 0):0{sequence.get('digits', 0)}d}")
        if picture is None:
            missing.append(name)
            continue
        matrix = matrices[slot["bone"]]
        if kind == "region":
            size = dict(width=picture.width, height=picture.height)
            points, texture, triangles = _region({**size, **attachment}, matrix)
        else:
            points, texture, triangles = _mesh(shape, matrix, ordered)
        found.append((picture, points, texture, triangles, slot.get("color") or "ffffffff"))
    return found, missing


def _affine(target, source):
    """The six numbers Pillow needs to fill the triangle ``target`` from ``source``, or None for a triangle without area."""
    (x0, y0), (x1, y1), (x2, y2) = target
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if abs(area) < 1e-3:
        return None
    numbers = []
    for axis in (0, 1):
        first, second, third = (point[axis] for point in source)
        across = ((second - first) * (y2 - y0) - (third - first) * (y1 - y0)) / area
        down = ((third - first) * (x1 - x0) - (second - first) * (x2 - x0)) / area
        numbers += [across, down, first - across * x0 - down * y0]
    return numbers


def draw(document, part, side=512):
    """``(picture or None, names of the parts that were not found)``"""
    from PIL import Image, ImageChops, ImageDraw

    found, missing = shapes(document, part)
    points = [point for shape in found for point in shape[1]]
    if not points:
        return None, missing
    left, right = min(point[0] for point in points), max(point[0] for point in points)
    low, high = min(point[1] for point in points), max(point[1] for point in points)
    scale = min((side - 2 * MARGIN) / max(right - left, high - low, 1e-3), 4)
    whole = Image.new("RGBA", (max(round((right - left) * scale) + 2 * MARGIN, 1), max(round((high - low) * scale) + 2 * MARGIN, 1)))
    for picture, places, texture, triangles, tint in found:
        layer = Image.new("RGBA", whole.size)
        placed = [((x - left) * scale + MARGIN, (high - y) * scale + MARGIN) for x, y in places]
        pixels = [(u * picture.width, v * picture.height) for u, v in texture]
        for corners in triangles:
            target = [placed[corner] for corner in corners]
            first_x, first_y = (math.floor(min(point[axis] for point in target)) for axis in (0, 1))
            last_x, last_y = (math.ceil(max(point[axis] for point in target)) + 1 for axis in (0, 1))
            local = [(x - first_x, y - first_y) for x, y in target]
            numbers = _affine(local, [pixels[corner] for corner in corners])
            if numbers is None:
                continue
            size = last_x - first_x, last_y - first_y
            mask = Image.new("L", size)
            ImageDraw.Draw(mask).polygon(local, fill=255, outline=255)
            layer.paste(picture.transform(size, Image.AFFINE, numbers, Image.BILINEAR), (first_x, first_y), mask)
        if tint != "ffffffff":
            colour = [int(tint[at:at + 2], 16) for at in (0, 2, 4, 6)]
            layer = ImageChops.multiply(layer, Image.new("RGBA", layer.size, tuple(colour)))
        whole = Image.alpha_composite(whole, layer)
    return whole, missing
