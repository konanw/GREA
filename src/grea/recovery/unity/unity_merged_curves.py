"""Rebuild renderer material curves that an export merged under one placeholder name.

A clip names an animated material property by a packed CRC. An exporter that cannot resolve it may write
`material.path_0x<node CRC>_<suffix>` for every property of the node. The x, y, z and w curves then share one name, are
merged into one key list, and bind no property, so the effect stays in its rest pose. The merged text cannot be split
again. The source clip still holds each curve and its packed ID, and the source Shaders declare the property names.

A placeholder that holds the packed ID itself still names one property, and the source Shaders alone resolve it.

A merged clip is rebuilt only when a source clip of the same name and length has the same material nodes and the same number
of keys. A property that no source Shader declares is dropped from the rebuilt curves and reported."""
import math
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path

from grea.recovery.unity.unity_clip_paths import CURVE, path_code, scalar
from grea.recovery.unity.unity_material_curves import property_bindings, restore as rename
from grea.recovery.unity.unity_repair_files import map_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source

MERGED = re.compile(r"^    attribute: material\.path_0x([0-9A-Fa-f]{1,8})_\w+\r?$", re.M)
KEY = re.compile(r"^      - serializedVersion: 3\r?\n(?:        .*\n)+", re.M)
STOP = re.compile(r"^    m_StopTime: (\S+)", re.M)
NAME = re.compile(r"^  m_Name: (.*)", re.M)
MATERIAL = 22  # genericBindings.customType of a renderer material property
TRANSFORM_WIDTH = {1: 3, 2: 4, 3: 3, 4: 3}  # position, rotation, scale, euler


def streamed(words):
    """{curve index: [(time, value, outSlope, inSlope)]} of a streamed clip: cubic segments in frames."""
    keys, last, at = defaultdict(list), {}, 0
    raw = struct.pack(f"<{len(words)}I", *(w & 0xFFFFFFFF for w in words))
    while at + 8 <= len(raw):
        time, count = struct.unpack_from("<fi", raw, at)
        at += 8
        for _ in range(count):
            index, a, b, slope, value = struct.unpack_from("<i4f", raw, at)
            at += 20
            into = 0.0
            if index in last:
                before, (pa, pb, pc) = last[index]
                step = time - before
                into = (3 * pa * step + 2 * pb) * step + pc if math.isfinite(pc) and abs(step) < 1e6 else 0.0
            last[index] = (time, (a, b, slope))
            if abs(time) < 1e6:  # the first and last frames sit at +-infinity and only hold the boundary values
                keys[index].append((time, value, slope, into))
    return keys


def dense(clip):
    """Evenly sampled curves; slopes are the differences between neighbouring samples."""
    count, rate, start = clip["m_CurveCount"], clip["m_SampleRate"], clip["m_BeginTime"]
    samples, rows = clip["m_SampleArray"], []
    for curve in range(count):
        line = samples[curve::count]
        rise = [(b - a) * rate for a, b in zip(line, line[1:])] or [0.0]
        rows.append([(start + i / rate, v, rise[min(i, len(rise) - 1)], rise[max(i - 1, 0)]) for i, v in enumerate(line)])
    return rows


def material_curves(clip):
    """[(path CRC, packed property ID, class ID, keys)] of one AnimationClip type tree."""
    bindings = clip["m_ClipBindingConstant"]["genericBindings"]
    if not any(b["customType"] == MATERIAL for b in bindings):
        return []
    muscle = clip["m_MuscleClip"]
    packed = muscle["m_Clip"].get("data", muscle["m_Clip"])
    stop, moving = muscle["m_StopTime"], packed["m_StreamedClip"]["curveCount"]
    keys, sampled = streamed(packed["m_StreamedClip"]["data"]), dense(packed["m_DenseClip"])
    constant, rows, at = packed["m_ConstantClip"]["data"], [], 0
    for b in bindings:
        if b["customType"] == MATERIAL:
            if at < moving:
                line = keys.get(at, [])
            elif at < moving + len(sampled):
                line = sampled[at - moving]
            else:
                value = constant[at - moving - len(sampled)]
                line = [(t, value, 0.0, 0.0) for t in ([0.0, stop] if stop else [0.0])]
            rows.append((b["path"], b["attribute"], b["typeID"], line))
        at += TRANSFORM_WIDTH.get(b["attribute"], 1) if b["typeID"] == 4 else 1
    return rows


def read_bundle(path):
    """(Shader properties, [(clip name, stop time, material curves)]) of one source bundle."""
    import UnityPy
    properties, clips = [], []
    for obj in load_unity_source(Path(path).read_bytes()).objects:
        if obj.type.name == "Shader":
            properties += [dict(m_Name=p["m_Name"], m_Type=p["m_Type"], m_DefTexture=dict(m_TexDim=p["m_DefTexture"]["m_TexDim"]))
                           for p in obj.read_typetree()["m_ParsedForm"]["m_PropInfo"]["m_Props"]]
        elif obj.type.name == "AnimationClip":
            data = obj.read_typetree()
            if rows := material_curves(data):
                clips.append((data["m_Name"], data["m_MuscleClip"]["m_StopTime"], rows))
    return properties, clips


def number(value):
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return f"{value:.8g}"


def key_text(sample, key):
    """One keyframe in the format of `sample`, which keeps tangent modes and weights as the export wrote them."""
    for field, value in zip(("time", "value", "outSlope", "inSlope"), key):
        sample = re.sub(rf"(?m)^(        {field}: )[^\r\n]*", lambda m: m[1] + number(value), sample, count=1)
    return sample


def blocks_of(text):
    """(start, end) of m_FloatCurves and its merged blocks as [(match, path CRC, class ID, key count)]."""
    start, end = text.find("  m_FloatCurves:"), text.find("  m_PPtrCurves:")
    rows = []
    for block in CURVE.finditer(text, start, end) if start >= 0 else ():
        if found := MERGED.search(block[0]):
            cls = int(re.search(r"(?m)^    classID: (\d+)", block[0])[1])
            rows.append((block, int(found[1], 16), cls, len(KEY.findall(block[0]))))
    return rows


def rebuild(text, source, names):
    """(new text, restored count, unknown packed IDs), or None when `source` is not the origin of `text`."""
    merged = blocks_of(text)
    curves = defaultdict(list)
    for path, attribute, cls, keys in source:
        curves[path, cls].append((attribute, keys))
    present = defaultdict(set)
    for block in CURVE.finditer(text, text.find("  m_FloatCurves:"), text.find("  m_PPtrCurves:")):
        if found := re.search(r"(?m)^    attribute: (material\.[^\r\n]+)\r?\n    path: ?([^\r\n]*)", block[0]):
            if not MERGED.search(block[0]):
                present[path_code(scalar(found[2]))].add(found[1])
    plan = []
    for block, path, cls, count in merged:
        rows = [(a, k) for a, k in curves.get((path, cls), ()) if names.get(a) not in present[path]]
        if sum(len(k) for _, k in rows) != count:
            return None
        plan.append((block, rows))
    parts, at, restored, unknown = [], 0, 0, set()
    for block, rows in plan:
        parts.append(text[at:block.start()])
        at = block.end()
        first, last = KEY.search(block[0]), list(KEY.finditer(block[0]))[-1]
        for attribute, keys in rows:
            if attribute not in names:
                unknown.add(attribute)
                continue
            body = block[0][:first.start()] + "".join(key_text(first[0], k) for k in keys) + block[0][last.end():]
            parts.append(MERGED.sub("    attribute: " + names[attribute], body, count=1))
            restored += 1
    return "".join(parts) + text[at:], restored, unknown


def restore(changes, bundles, jobs, python=None):
    properties, sources, failed, read = [], defaultdict(list), [], 0
    for path, result, error in map_bundles(read_bundle, bundles, jobs, python):
        read += 1
        if error:
            failed.append(dict(bundle=path.name, error=error))
            continue
        properties += result[0]
        for name, stop, rows in result[1]:
            sources[name].append((path.name, stop, rows))
    names = property_bindings(properties)
    records, counts = [], Counter()
    for path in sorted((changes.project / "Assets").rglob("*.anim")):
        text = path.read_bytes().decode("utf-8")
        if not MERGED.search(text):
            continue
        counts["clipsWithPlaceholder"] += 1
        stop = float(STOP.search(text)[1])
        raw, named = rename(text.encode(), names)
        new, record = raw.decode("utf-8"), dict(path=path.relative_to(changes.project).as_posix(), renamed=len(named))
        if MERGED.search(new):
            same = [s for s in sources.get(scalar(NAME.search(text)[1]), ()) if abs(s[1] - stop) < 1e-4]
            found = {}
            for bundle, _, rows in same:
                if result := rebuild(new, rows, names):
                    found.setdefault(result[0], (result, bundle))
            if len(found) == 1:
                (new, rebuilt, unknown), bundle = next(iter(found.values()))
                counts["curvesRebuilt"] += rebuilt
                counts["curvesWithoutName"] += len(unknown)
                record.update(rebuilt=rebuilt, evidence=bundle, undeclared=sorted(unknown))
            else:
                record["reason"] = "sources-disagree" if found else "source-differs" if same else "absent-in-source"
                counts[record["reason"]] += 1
        counts["curvesRenamed"] += len(named)
        if new != text:
            counts["clipsRestored"] += 1
            record.update(changes.replace(path, text.encode(), new.encode()))
        records.append(record)
    return dict(bundles=read, properties=len(names), counts=dict(sorted(counts.items())), unreadableBundles=failed, records=records)
