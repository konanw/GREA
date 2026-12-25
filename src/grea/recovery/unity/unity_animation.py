"""Decode Unity/Tuanjie skeletal animation and write it, with its rig, as glTF-binary.

An ``AnimationClip`` built by Unity (and the Tuanjie fork) keeps its generic transform animation in
``m_MuscleClip.m_Clip`` as three curve stores, numbered consecutively in this order: a **streamed** clip
(cubic segments), a **dense** clip (evenly sampled) and a **constant** clip. ``m_ClipBindingConstant.
genericBindings`` then consumes those curves in turn; a ``typeID`` of 4 is a Transform binding whose
``attribute`` says how many curves it takes — 1 position (3), 2 rotation (4), 3 scale (3), 4 euler (3) —
and any other binding takes one curve. The number consumed must equal the number of curves, which is the
check that exposes a curve read one slot out of step.

The rig comes from the Avatar: ``m_AvatarSkeleton`` (parents and path hashes) with ``m_DefaultPose``, both
under ``m_Avatar``, while ``m_TOS`` is a top-level field of the Avatar (a sibling of ``m_Avatar``) that maps
each hash to its path. A path hash is the CRC-32 of the full node path. Bindings whose hash
is in no bone are reported as unbound, not treated as an error — the game does not play them either.

Unity is left-handed and glTF right-handed: translation X is negated, a rotation ``(x, y, z, w)`` becomes
``(x, -y, -z, w)``, and neighbouring rotation frames are kept on the same hemisphere so the shortest arc is
taken. A sampled rotation's length must stay close to 1; a curve read one slot out of step breaks that, so
the largest deviation is measured and reported.

This module decodes and converts only; it does not choose a skeleton for an animation-only package, pick a
preview mesh or group clips into files — those are a caller's concern. ``sample_clip`` and ``read_skeleton``
take plain type-tree dicts so they can be exercised without a resource package. No third-party math library
is used. The low-level curve stores and the binding widths are shared with ``unity_merged_curves``, which
reads the same clips for a different purpose (rebuilding merged material curves as key frames).
"""
import json
import math
import re
import struct
from bisect import bisect_right
from pathlib import Path

from grea.recovery.unity.unity_merged_curves import TRANSFORM_WIDTH

SCHEMA_VERSION = 1
CONTRACT = "grea-recovery-unity-animation/1"
_UNSAFE = re.compile(r'[\\:*?"<>|\x00-\x1f]')

# Transform binding attributes: 1 position, 2 rotation (quaternion), 3 scale, 4 euler angles (degrees).
POSITION, ROTATION, SCALE, EULER = 1, 2, 3, 4
TRANSFORM_TYPE = 4  # genericBindings.typeID of a Transform binding
BOUNDARY = 1e30     # the first and last streamed frames sit at +-infinity and only hold boundary values


class AnimationError(ValueError):
    """A clip is laid out in a way this module has not verified (most often a curve count that does not add up)."""


def _data(value):
    """``m_Clip`` and the curve stores are sometimes wrapped as ``{"data": ...}``; unwrap to the payload."""
    if isinstance(value, dict) and "data" in value:
        return value["data"]
    return value


def _xyz(value):
    """``[x, y, z]`` or ``[x, y, z, w]`` from a type-tree vector, keeping only the components it has."""
    return [value[k] for k in "xyzw" if k in value]


def _tos_map(tos):
    """Hash -> path from ``m_TOS``, which a reader may give as a dict, pairs, or {first, second} rows."""
    if isinstance(tos, dict):
        return {int(k): v for k, v in tos.items()}
    result = {}
    for row in tos:
        if isinstance(row, dict):
            result[row["first"]] = row["second"]
        else:
            result[row[0]] = row[1]
    return result


# --- quaternion helpers (pure Python) ---

def quat_multiply(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def _axis_quat(axis, degrees):
    half = math.radians(degrees) / 2
    sin, cos = math.sin(half), math.cos(half)
    q = [0.0, 0.0, 0.0, cos]
    q[axis] = sin
    return tuple(q)


def euler_to_quat(x, y, z):
    """Unity euler angles (degrees) to a quaternion. Unity applies the rotations in Z, then X, then Y."""
    return quat_multiply(quat_multiply(_axis_quat(1, y), _axis_quat(0, x)), _axis_quat(2, z))


def normalize_quat(q):
    length = math.sqrt(sum(c * c for c in q))
    return tuple(c / length for c in q) if length > 1e-9 else (0.0, 0.0, 0.0, 1.0)


def to_gltf_rotation(q):
    """A Unity quaternion ``(x, y, z, w)`` in glTF orientation, normalized."""
    return normalize_quat((q[0], -q[1], -q[2], q[3]))


def to_gltf_translation(t):
    return [-t[0], t[1], t[2]]


# --- curve stores ---

def _streamed_keys(words, curve_count):
    """``[[(time, c0, c1, c2, c3)]]`` per curve of a streamed clip: cubic segments evaluated in frame time."""
    raw = struct.pack("<%dI" % len(words), *(w & 0xFFFFFFFF for w in words))
    keys = [[] for _ in range(curve_count)]
    at = 0
    while at + 8 <= len(raw):
        time, count = struct.unpack_from("<fi", raw, at)
        at += 8
        for _ in range(count):
            index, c0, c1, c2, c3 = struct.unpack_from("<i4f", raw, at)
            at += 20
            if not 0 <= index < curve_count:
                raise AnimationError("streamed curve index %d out of %d" % (index, curve_count))
            keys[index].append((time, c0, c1, c2, c3))
    return keys


def _sample_streamed(keys, times):
    if not keys:
        return [0.0] * len(times)
    starts = [k[0] for k in keys]
    out = []
    for moment in times:
        i = max(bisect_right(starts, moment + 1e-5) - 1, 0)
        start, c0, c1, c2, c3 = keys[i]
        dt = 0.0 if start < -BOUNDARY else max(moment - start, 0.0)
        out.append(((c0 * dt + c1) * dt + c2) * dt + c3)
    return out


def _sample_dense(clip, times):
    count = clip["m_CurveCount"]
    if not count:
        return []
    rate, begin, samples = clip["m_SampleRate"], clip["m_BeginTime"], clip["m_SampleArray"]
    rows = len(samples) // count
    columns = []
    for curve in range(count):
        line = samples[curve::count]
        column = []
        for moment in times:
            position = (moment - begin) * rate
            if position <= 0 or rows < 2:
                column.append(line[0])
                continue
            low = int(position)
            if low >= rows - 1:
                column.append(line[-1])
                continue
            fraction = position - low
            column.append(line[low] * (1 - fraction) + line[low + 1] * fraction)
        columns.append(column)
    return columns


def _frame_times(start, stop, rate):
    rate = rate or 30
    if stop > start:
        count = max(1, round((stop - start) * rate)) + 1
        return [start + (stop - start) * i / (count - 1) for i in range(count)]
    return [start]


def sample_clip(clip, *, fps=None):
    """Sample one ``AnimationClip`` type tree to transform curves, in Unity orientation.

    Returns ``{"times": [...], "transforms": {path hash: {"translation"/"rotation"/"scale": [frame, ...]}},
    "other": int, "maxQuaternionDeviation": float}``. ``times`` start at zero. Rotation frames are
    normalized; euler bindings are converted to quaternions. Raises :class:`AnimationError` when the bindings
    do not consume exactly the curves the clip holds.
    """
    muscle = clip["m_MuscleClip"]
    packed = _data(muscle["m_Clip"])
    times = _frame_times(muscle["m_StartTime"], muscle["m_StopTime"], fps or clip.get("m_SampleRate"))
    frames = len(times)

    streamed = packed["m_StreamedClip"]
    columns = [_sample_streamed(curve, times) for curve in _streamed_keys(streamed["data"], streamed["curveCount"])]
    columns += _sample_dense(packed["m_DenseClip"], times)
    columns += [[value] * frames for value in _data(packed["m_ConstantClip"])]

    transforms, other, deviation, at = {}, 0, 0.0, 0
    for binding in clip["m_ClipBindingConstant"]["genericBindings"]:
        if binding["typeID"] != TRANSFORM_TYPE:
            at += 1
            other += 1
            continue
        attribute = binding["attribute"]
        width = TRANSFORM_WIDTH.get(attribute, 1)
        if at + width > len(columns):
            raise AnimationError("transform binding runs past the curves")
        chunk = list(zip(*columns[at:at + width]))  # per-frame tuples
        at += width
        slot = transforms.setdefault(binding["path"], {})
        if attribute == POSITION:
            slot["translation"] = [list(frame) for frame in chunk]
        elif attribute == SCALE:
            slot["scale"] = [list(frame) for frame in chunk]
        elif attribute == ROTATION:
            rotation = []
            for frame in chunk:
                length = math.sqrt(sum(c * c for c in frame)) or 1.0
                deviation = max(deviation, abs(length - 1.0))
                rotation.append([c / length for c in frame])
            slot["rotation"] = rotation
        elif attribute == EULER:
            slot["rotation"] = [list(euler_to_quat(*frame)) for frame in chunk]
    if at != len(columns):
        raise AnimationError("bindings consume %d of %d curves" % (at, len(columns)))
    start = times[0]
    return dict(times=[t - start for t in times], transforms=transforms, other=other,
                maxQuaternionDeviation=deviation)


def read_skeleton(avatar):
    """Bones from an Avatar type tree: ``[{hash, parent, path, translation, rotation, scale}]`` in Unity space."""
    body = avatar.get("m_Avatar", avatar)
    skeleton = _data(body["m_AvatarSkeleton"])
    pose = _data(body["m_DefaultPose"])["m_X"]
    # ``m_TOS`` is a top-level field of the Avatar, a sibling of ``m_Avatar`` -- not inside it. Only
    # ``m_AvatarSkeleton``/``m_DefaultPose`` live under ``m_Avatar``. Fall back to ``body`` for the rare
    # caller that passes the inner dict directly.
    tos = avatar["m_TOS"] if "m_TOS" in avatar else body.get("m_TOS", [])
    paths = _tos_map(tos)
    bones = []
    for node_hash, node, transform in zip(skeleton["m_ID"], skeleton["m_Node"], pose):
        bones.append(dict(hash=node_hash, parent=node["m_ParentId"], path=paths.get(node_hash, ""),
                          translation=_xyz(transform["t"]), rotation=_xyz(transform["q"]),
                          scale=_xyz(transform["s"])[:3]))
    return bones


# --- glTF-binary assembly ---

class _Document:
    """A minimal glTF-binary writer: nodes with a rest pose and one animation per clip. No third-party library."""

    def __init__(self, name):
        self.bin = bytearray()
        self.gltf = dict(asset=dict(version="2.0", generator="GREA"), scene=0, scenes=[dict(nodes=[])],
                         nodes=[], accessors=[], bufferViews=[], buffers=[], animations=[])
        self.name = name
        self._zero_time = None

    def _accessor(self, payload, component_type, kind, count, bounds=None):
        while len(self.bin) % 4:
            self.bin.append(0)
        self.gltf["bufferViews"].append(dict(buffer=0, byteOffset=len(self.bin), byteLength=len(payload)))
        self.bin += payload
        accessor = dict(bufferView=len(self.gltf["bufferViews"]) - 1, componentType=component_type,
                        count=count, type=kind)
        if bounds is not None:
            accessor["min"], accessor["max"] = bounds
        self.gltf["accessors"].append(accessor)
        return len(self.gltf["accessors"]) - 1

    def time_input(self, times):
        payload = struct.pack("<%df" % len(times), *times)
        return self._accessor(payload, 5126, "SCALAR", len(times), ([min(times)], [max(times)]))

    def zero_time(self):
        if self._zero_time is None:
            self._zero_time = self._accessor(struct.pack("<f", 0.0), 5126, "SCALAR", 1, ([0.0], [0.0]))
        return self._zero_time

    def vectors(self, rows, kind):
        size = 4 if kind == "VEC4" else 3
        payload = b"".join(struct.pack("<%df" % size, *row) for row in rows)
        return self._accessor(payload, 5126, kind, len(rows))

    def node(self, **fields):
        self.gltf["nodes"].append({k: v for k, v in fields.items() if v is not None})
        return len(self.gltf["nodes"]) - 1

    def glb(self):
        while len(self.bin) % 4:
            self.bin.append(0)
        document = {k: v for k, v in self.gltf.items() if v != []}
        document["buffers"] = [dict(byteLength=len(self.bin))]
        text = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        text += b" " * (-len(text) % 4)
        header = struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(self.bin))
        return (header + struct.pack("<II", len(text), 0x4E4F534A) + text
                + struct.pack("<II", len(self.bin), 0x004E4942) + bytes(self.bin))


def _still(frames):
    first = frames[0]
    return all(all(abs(a - b) < 1e-5 for a, b in zip(frame, first)) for frame in frames)


def _continuous(rotation, rest):
    """Keep neighbouring frames on one hemisphere, then align the whole curve to the rest pose's sign."""
    result = [list(rotation[0])]
    for frame in rotation[1:]:
        frame = list(frame)
        if sum(a * b for a, b in zip(frame, result[-1])) < 0:
            frame = [-c for c in frame]
        result.append(frame)
    if sum(a * b for a, b in zip(result[0], rest)) < 0:
        result = [[-c for c in frame] for frame in result]
    return result


def build_document(name, skeleton, clips, *, fps=None):
    """Assemble a glTF-binary document for a rig and its clips.

    ``skeleton`` is :func:`read_skeleton`'s output; ``clips`` is a list of ``AnimationClip`` type trees.
    Returns ``(document, rows)`` where ``document`` is a :class:`_Document` and ``rows`` is one report dict
    per clip. Channels that never leave the rest pose are dropped; a channel that holds a single constant
    value keeps one key frame.
    """
    document = _Document(name)
    index, rest = {}, {}
    children = {}
    root = document.node(name=name, children=[])
    document.gltf["scenes"][0]["nodes"].append(root)
    order = sorted(range(len(skeleton)), key=lambda i: _depth(skeleton, i))
    for i in order:
        bone = skeleton[i]
        translation = to_gltf_translation(bone["translation"])
        rotation = list(to_gltf_rotation(bone["rotation"])) if len(bone["rotation"]) == 4 else [0.0, 0.0, 0.0, 1.0]
        node = document.node(name=bone["path"].rsplit("/", 1)[-1] or "root", translation=translation,
                             rotation=rotation, scale=bone["scale"] or None, extras=dict(path=bone["path"]))
        index[bone["hash"]] = node
        rest[bone["hash"]] = dict(translation=translation, rotation=rotation, scale=bone["scale"])
        parent = index.get(skeleton[bone["parent"]]["hash"]) if 0 <= bone["parent"] < len(skeleton) else root
        children.setdefault(parent, []).append(node)
    for parent, kids in children.items():
        document.gltf["nodes"][parent]["children"] = kids
    if not children.get(root):
        document.gltf["nodes"][root].pop("children", None)

    rows = []
    for clip in clips:
        try:
            rows.append(_add_clip(document, clip, index, rest, fps))
        except AnimationError as error:
            # One clip that does not add up is isolated and reported; the rest of the rig still exports.
            rows.append(dict(name=clip.get("m_Name", ""), error=str(error), seconds=0.0,
                             fps=clip.get("m_SampleRate"), loop=bool(clip.get("m_MuscleClip", {}).get("m_LoopTime")),
                             channels=0, moving=0, unbound=0, other=0, quaternionDeviation=0.0))
    if not document.gltf["animations"]:
        document.gltf.pop("animations")
    return document, rows


def _depth(skeleton, i):
    depth, guard = 0, 0
    while 0 <= skeleton[i]["parent"] < len(skeleton) and guard < len(skeleton):
        i = skeleton[i]["parent"]
        depth += 1
        guard += 1
    return depth


def _add_clip(document, clip, index, rest, fps):
    sampled = sample_clip(clip, fps=fps)
    times = sampled["times"]
    time_input = None
    samplers, channels, moving, unbound = [], [], 0, 0
    for node_hash, slots in sampled["transforms"].items():
        if node_hash not in index:
            unbound += 1
            continue
        pose = rest[node_hash]
        for path, frames in slots.items():
            default = pose.get(path)
            # Convert each frame from Unity to glTF orientation, to match the rest pose on the nodes.
            if path == "translation":
                frames = [to_gltf_translation(frame) for frame in frames]
            elif path == "rotation":
                frames = _continuous([list(to_gltf_rotation(frame)) for frame in frames],
                                     default or [0.0, 0.0, 0.0, 1.0])
            still = _still(frames)
            if still and default is not None and all(abs(a - b) < 1e-5 for a, b in zip(frames[0], default)):
                continue
            if still:
                output = document.vectors(frames[:1], "VEC4" if path == "rotation" else "VEC3")
                sampler_input = document.zero_time()
            else:
                moving += 1
                if time_input is None:
                    time_input = document.time_input(times)
                output = document.vectors(frames, "VEC4" if path == "rotation" else "VEC3")
                sampler_input = time_input
            samplers.append(dict(input=sampler_input, output=output, interpolation="LINEAR"))
            channels.append(dict(sampler=len(samplers) - 1, target=dict(node=index[node_hash], path=path)))
    seconds = round(times[-1], 3) if times else 0.0
    loop = bool(clip["m_MuscleClip"].get("m_LoopTime"))
    if channels:
        document.gltf["animations"].append(dict(name=clip.get("m_Name", ""), samplers=samplers, channels=channels,
                                                 extras=dict(seconds=seconds, loop=loop)))
    return dict(name=clip.get("m_Name", ""), seconds=seconds, fps=clip.get("m_SampleRate"), loop=loop,
                channels=len(channels), moving=moving, unbound=unbound, other=sampled["other"],
                quaternionDeviation=round(sampled["maxQuaternionDeviation"], 6))


def first_skeleton(objects):
    """The first Avatar's skeleton among ``(type name, type tree)`` rows, or None when there is none."""
    for type_name, tree in objects:
        if type_name == "Avatar":
            return read_skeleton(tree)
    return None


def _safe(relative):
    return _UNSAFE.sub("_", relative)


def export_bundles(sources, output, *, skeleton=None, fps=None):
    """Export skeletal animation from already-read bundles to glTF-binary, and return a report.

    ``sources`` is ``[(name, objects)]`` and ``objects`` is ``[(type name, type tree)]`` for one bundle;
    ``skeleton`` is the same row list for a caller-chosen skeleton package, or None to use each package's own
    single Avatar. Writes one ``<name>.glb`` per package under ``output`` (relative paths kept). A package that
    holds clips but no usable skeleton is reported, not silently skipped, and makes the exported count fall
    short of the found count. A package that raises while being read or written is recorded in ``failures``
    (with ``name`` null) and the run continues to the next package. Choosing a skeleton for an animation-only
    package by similarity, picking a preview mesh and grouping clips into files are deliberately left to the
    caller.
    """
    output = Path(output)
    external = first_skeleton(skeleton) if skeleton else None
    animations, failures, no_channels, deviations = [], [], [], []
    without_skeleton, ambiguous, files = [], [], 0
    clips_found = clips_exported = 0

    for name, objects in sources:
        clips = [tree for type_name, tree in objects if type_name == "AnimationClip"]
        if not clips:
            continue
        clips_found += len(clips)
        # One malformed package must not abort the whole run: record it as a failure, leave the found count
        # standing (so the status falls to "partial"), and move on to the next package.
        try:
            rig = external
            if rig is None:
                avatars = [tree for type_name, tree in objects if type_name == "Avatar"]
                if len(avatars) == 1:
                    rig = read_skeleton(avatars[0])
                elif not avatars:
                    without_skeleton.append(dict(source=name, clips=[c.get("m_Name", "") for c in clips]))
                    continue
                else:
                    ambiguous.append(name)
                    rig = read_skeleton(avatars[0])
            document, rows = build_document(name, rig, clips, fps=fps)
            target = output / (_safe(name) + ".glb")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(document.glb())
        except Exception as error:  # noqa: BLE001 - a bad package is a reported outcome, not a crash
            failures.append(dict(source=name, name=None, reason="%s: %s" % (type(error).__name__, error)))
            continue
        files += 1
        clips_exported += len(rows)
        for row in rows:
            row["source"] = name
            animations.append(row)
            if row.get("error"):
                failures.append(dict(source=name, name=row["name"], reason=row["error"]))
            elif not row["channels"]:
                no_channels.append(name + ":" + row["name"])
            if row.get("quaternionDeviation", 0) > 0.01:
                deviations.append("%s:%s %s" % (name, row["name"], row["quaternionDeviation"]))

    status = "ok" if clips_found == clips_exported and not failures else "partial"
    return dict(
        schemaVersion=SCHEMA_VERSION, contract=CONTRACT, status=status,
        counts=dict(bundles=len(sources), clipsFound=clips_found, clipsExported=clips_exported,
                    files=files, failed=len(failures)),
        animations=animations,
        packagesWithoutSkeleton=without_skeleton,
        ambiguousSkeleton=ambiguous,
        clipsWithoutChannels=no_channels,
        quaternionDeviation=deviations,
        failures=failures,
        skippedFiles=[],  # files that could not be read as a bundle -- a source-reading concern the caller fills in
    )
