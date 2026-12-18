"""Restore the full rect of tight-packed atlas Sprites that a conversion flattened to their trimmed region.

A SpriteAtlas packs each Sprite tight: its render data keeps only the opaque `textureRect` and records the
transparent margin as `textureRectOffset`, while the Sprite's `m_Rect` keeps the full authored size. A converted
Sprite asset that points straight at the atlas texture with `m_Rect = textureRect` loses that margin, so a UI Image
laid out for the full size stretches the trimmed pixels over it (blurred and out of proportion).

The repair keeps texture, UVs, mesh, border, PPU and GUID, and rewrites four fields from the source: `m_Rect` (the
full rect placed in atlas coordinates), `m_Offset`, `m_Pivot` and `m_RD.textureRectOffset`. A Sprite is changed
only when its pivot stays on the same atlas pixel and the full rect lies inside the atlas."""
import json
import math
import os
import re
import struct
from collections import Counter
from pathlib import Path

from grea.recovery.unity.unity_repair_files import map_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source

PIVOT_TOLERANCE = 0.05  # atlas pixels
NAME = re.compile(r"^  m_Name: (.*)$", re.M)
TEXTURE = re.compile(r"^    texture: \{fileID: 2800000, guid: ([0-9a-f]{32}), type: 3\}$", re.M)
BLOCK = re.compile(r"^  m_Rect:\n    serializedVersion: 2\n    x: (\S+)\n    y: (\S+)\n    width: (\S+)\n    height: (\S+)\n", re.M)
OFFSET = re.compile(r"^  m_Offset: \{x: (\S+), y: (\S+)\}$", re.M)
PIVOT = re.compile(r"^  m_Pivot: \{x: (\S+), y: (\S+)\}$", re.M)
RD_TRIM = re.compile(r"^    textureRectOffset: \{x: (\S+), y: (\S+)\}$", re.M)
RD_SETTINGS = re.compile(r"^  m_RD:\n(?:.*\n)*?    settingsRaw: (\d+)$", re.M)
RD_RECT = re.compile(r"^    textureRect:\n      serializedVersion: 2\n      x: (\S+)\n      y: (\S+)\n      width: (\S+)\n      height: (\S+)\n", re.M)


def atlas_key(name):
    """Atlas texture identity shared by bundle names (`sactx-1-1024x2048-ASTC 5x5-UIRaw_MainPage-6037`) and the
    converted file names (`sactx_1_1024x2048_astc_5x5_ui_raw_main_page_6037`)."""
    return re.sub(r"[^0-9a-z]", "", name.lower())


def f32(value):
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def number(value):
    """Shortest text that reads back as the same Float32, as Unity writes it."""
    value = f32(value)
    if value == int(value) and abs(value) < 1e9:
        return str(int(value))
    for digits in range(1, 10):
        text = f"{value:.{digits}g}"
        if f32(float(text)) == value:
            return text
    return repr(value)


def source_index(rows):
    """{(sprite name, atlas key, x, y): row} for atlas render entries; ambiguous keys are dropped. Rows are also
    listed under (sprite name, x, y) for converted textures whose long names were shortened."""
    index, seen = {}, set()
    for row in rows:
        key = (row["name"], atlas_key(row["atlas"]), round(row["atlasRect"][0], 2), round(row["atlasRect"][1], 2))
        index.setdefault(("by-position",) + (key[0],) + key[2:], []).append(row)
        if key in seen:
            index.pop(key, None)
            continue
        seen.add(key)
        index[key] = row
    return index


def shortened_match(index, name, texture_name, x, y):
    """A converter that shortens long texture names keeps a prefix and appends its own hash
    (`..._chinese_odyssey01_pr_f40ab7`); accept the one source at this position whose atlas starts with that prefix."""
    stem = atlas_key(re.sub(r"_[0-9a-f]{6,8}$", "", texture_name))
    rows = [row for row in index.get(("by-position", name, round(x, 2), round(y, 2)), ())
            if atlas_key(row["atlas"]).startswith(stem)]
    return rows[0] if len(rows) == 1 else None


def read_bundle(path):
    """Atlas render data of every packed Sprite in one source bundle."""
    import UnityPy
    env, rows = load_unity_source(Path(path).read_bytes()), []
    textures = {o.path_id: o for o in env.objects if o.type.name == "Texture2D"}
    render = {}
    for obj in env.objects:
        if obj.type.name == "SpriteAtlas":
            for key, data in obj.read_typetree()["m_RenderDataMap"]:
                render[(json.dumps(key[0], sort_keys=True), key[1])] = data
    for obj in env.objects if render else ():
        if obj.type.name != "Sprite":
            continue
        sprite = obj.read_typetree()
        first, second = sprite["m_RenderDataKey"]
        data = render.get((json.dumps(first, sort_keys=True), second))
        if data is None or data["texture"]["m_FileID"] != 0 or data["texture"]["m_PathID"] not in textures:
            continue
        texture = textures[data["texture"]["m_PathID"]].read_typetree()
        rect, trim = data["textureRect"], data["textureRectOffset"]
        rows.append(dict(bundle=Path(path).name, name=sprite["m_Name"], atlas=texture["m_Name"],
                         atlasSize=[texture["m_Width"], texture["m_Height"]],
                         atlasRect=[rect["x"], rect["y"], rect["width"], rect["height"]],
                         trim=[trim["x"], trim["y"]], rotated=bool(data["settingsRaw"] & 0x3C),
                         rect=[sprite["m_Rect"]["width"], sprite["m_Rect"]["height"]],
                         pivot=[sprite["m_Pivot"]["x"], sprite["m_Pivot"]["y"]],
                         offset=[sprite["m_Offset"]["x"], sprite["m_Offset"]["y"]]))
    return rows


def plan_sprite(text, texture_name, index, allow_beyond_atlas=False):
    """(new text, record) for one converted Sprite asset, or (None, reason) when it is left unchanged."""
    name, block, rd_rect = NAME.search(text), BLOCK.search(text), RD_RECT.search(text)
    offset, pivot, trims = OFFSET.search(text), PIVOT.search(text), list(RD_TRIM.finditer(text))
    if not (name and block and rd_rect and offset and pivot and trims):
        return None, "not-a-sprite"
    x, y, w, h = (float(v) for v in block.groups())
    key = (name[1].strip(), atlas_key(texture_name), round(x, 2), round(y, 2))
    row = index.get(key) or shortened_match(index, key[0], texture_name, x, y)
    if row is None:
        return None, "no-atlas-source"
    full_w, full_h = row["rect"]
    tx, ty = row["trim"]
    if row["rotated"]:
        return None, "rotated"
    if abs(full_w - w) < 0.01 and abs(full_h - h) < 0.01:
        return None, "untrimmed"
    if abs(w - row["atlasRect"][2]) > 0.01 or abs(h - row["atlasRect"][3]) > 0.01:
        return None, "rect-differs-from-atlas-region"
    left, bottom = x - tx, y - ty
    atlas_w, atlas_h = row["atlasSize"]
    beyond = left < -0.01 or bottom < -0.01 or left + full_w > atlas_w + 0.01 or bottom + full_h > atlas_h + 0.01
    if beyond:
        settings = RD_SETTINGS.search(text)
        if not allow_beyond_atlas:
            return None, "full-rect-outside-atlas"
        if settings is None or not int(settings[1]) & 1:
            return None, "full-rect-outside-atlas-unpacked"
    px, py = (float(v) for v in pivot.groups())
    # The converted pivot sits on an atlas pixel; the source pivot must name the same pixel.
    before = (x + px * w, y + py * h)
    after = (left + row["pivot"][0] * full_w, bottom + row["pivot"][1] * full_h)
    if math.dist(before, after) > PIVOT_TOLERANCE:
        return None, "pivot-moves"
    trim_match = trims[0]  # m_RD precedes m_AtlasRD
    new = text[:trim_match.start()] + f"    textureRectOffset: {{x: {number(tx)}, y: {number(ty)}}}" + text[trim_match.end():]
    new = PIVOT.sub(f"  m_Pivot: {{x: {number(row['pivot'][0])}, y: {number(row['pivot'][1])}}}", new, count=1)
    new = OFFSET.sub(f"  m_Offset: {{x: {number(row['offset'][0])}, y: {number(row['offset'][1])}}}", new, count=1)
    new = BLOCK.sub(f"  m_Rect:\n    serializedVersion: 2\n    x: {number(left)}\n    y: {number(bottom)}\n"
                    f"    width: {number(full_w)}\n    height: {number(full_h)}\n", new, count=1)
    return new, dict(name=key[0], atlas=row["atlas"], bundle=row["bundle"], trimmedSize=[w, h], fullSize=[full_w, full_h],
                     trim=[tx, ty], fullRectOrigin=[left, bottom], beyondAtlas=beyond,
                     pivotShift=round(math.dist(before, after), 4))


def texture_names(project):
    """{texture GUID: file name without extension} for the project's textures."""
    names = {}
    for folder, dirs, files in os.walk(project / "Assets"):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for file in files:
            if file.endswith((".png.meta", ".jpg.meta", ".tga.meta")):
                found = re.search(r"^guid: ([0-9a-f]{32})", (Path(folder) / file).read_text(errors="replace"), re.M)
                if found:
                    names[found[1]] = file.rsplit(".", 2)[0]
    return names


def repair(changes, bundles, jobs, allow_beyond_atlas=False, python=None):
    sources, failed, read = [], [], 0
    for path, rows, error in map_bundles(read_bundle, bundles, jobs, python):
        read += 1
        if error:
            failed.append(dict(bundle=path.name, error=error))
        sources += rows or ()
    index = source_index(sources)
    textures = texture_names(changes.project) if sources else {}
    counts, records = Counter(), []
    for folder, dirs, files in os.walk(changes.project / "Assets") if sources else ():
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for file in files:
            if not file.endswith(".asset"):
                continue
            path = Path(folder) / file
            raw = path.read_bytes()
            if b"\nSprite:\n" not in raw[:200]:
                continue
            text = raw.decode("utf-8")
            texture = TEXTURE.search(text)
            if texture is None or texture[1] not in textures:
                counts["no-texture"] += 1
                continue
            new, result = plan_sprite(text, textures[texture[1]], index, allow_beyond_atlas)
            if new is None:
                counts[result] += 1
                continue
            counts["repaired"] += 1
            records.append(dict(result, **changes.replace(path, raw, new.encode())))
    return dict(bundles=read, sourceSprites=len(sources), counts=dict(sorted(counts.items())), unreadableBundles=failed, records=records)
