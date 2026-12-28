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

This module decodes and converts only; a skeleton for a package without an Avatar comes from ``unity_prefab_rig``, a
legacy clip is sampled by ``unity_legacy_clip``, and meshes are the caller's concern. ``sample_clip`` and ``read_skeleton``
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

from grea.recovery.scene3d import build_glb
from grea.recovery.unity.unity_legacy_clip import sample_legacy_clip
from grea.recovery.unity.unity_merged_curves import TRANSFORM_WIDTH

SCHEMA_VERSION = 1
CONTRACT = "grea-recovery-unity-animation/1"
_UNSAFE = re.compile(r'[\\:*?"<>|\x00-\x1f]')

# Transform binding attributes: 1 position, 2 rotation (quaternion), 3 scale, 4 euler angles (degrees).
POSITION, ROTATION, SCALE, EULER = 1, 2, 3, 4
TRANSFORM_TYPE = 4  # genericBindings.typeID of a Transform binding
LOOP = 2            # WrapMode of a legacy clip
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


# --- glTF-binary assembly (via the shared engine-neutral writer in recovery/scene3d) ---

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


def _depth(skeleton, i):
    depth, guard = 0, 0
    while 0 <= skeleton[i]["parent"] < len(skeleton) and guard < len(skeleton):
        i = skeleton[i]["parent"]
        depth += 1
        guard += 1
    return depth


class _Document:
    """A rig with its clips and meshes, written by the shared writer.

    The shared writer keeps names, transforms and channels. Each bone's full path, and each clip's length and loop
    flag, are added to the written glTF as ``extras``: bone names repeat within a rig, so only the path identifies one.
    """

    def __init__(self, name, rig, animations, meshes=(), materials=()):
        self._character = dict(name=name, nodes=rig["nodes"], roots=rig["roots"], meshes=list(meshes),
                               materials=list(materials), animations=animations)

    def glb(self):
        data = build_glb(self._character)
        length = struct.unpack_from("<I", data, 12)[0]
        gltf = json.loads(data[20:20 + length])
        for kind in ("nodes", "animations"):
            for written, given in zip(gltf.get(kind, ()), self._character[kind]):
                if "extras" in given:
                    written["extras"] = given["extras"]
        text = json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        text += b" " * (-len(text) % 4)
        rest = data[20 + length:]
        return data[:8] + struct.pack("<II", 20 + len(text) + len(rest), len(text)) + data[16:20] + text + rest


def build_skeleton(name, skeleton):
    """Build the glTF node hierarchy for a rig, ready for the shared writer.

    ``skeleton`` is :func:`read_skeleton`'s output. Returns ``{"nodes", "roots", "index", "rest"}``:
    ``nodes`` are scene3d node dicts in glTF order (a synthetic root followed by the bones, each parent
    before its children), ``roots`` are the scene-root node indices, ``index`` maps every bone's path hash
    to its node index (a skinned mesh resolves its joints through this), and ``rest`` keeps each bone's
    converted rest pose so channels that never move can be dropped. Coordinates are already in glTF space.
    """
    nodes = [dict(name=name, children=[])]
    root = 0
    index, rest, children = {}, {}, {}
    order = sorted(range(len(skeleton)), key=lambda i: _depth(skeleton, i))
    for i in order:
        bone = skeleton[i]
        translation = to_gltf_translation(bone["translation"])
        rotation = list(to_gltf_rotation(bone["rotation"])) if len(bone["rotation"]) == 4 else [0.0, 0.0, 0.0, 1.0]
        scale = list(bone["scale"]) if bone["scale"] else [1.0, 1.0, 1.0]
        node = len(nodes)
        nodes.append(dict(name=bone["path"].rsplit("/", 1)[-1] or "root",
                          translation=translation, rotation=rotation, scale=scale, extras=dict(path=bone["path"])))
        index[bone["hash"]] = node
        rest[bone["hash"]] = dict(translation=translation, rotation=rotation, scale=scale)
        parent = index.get(skeleton[bone["parent"]]["hash"]) if 0 <= bone["parent"] < len(skeleton) else root
        children.setdefault(parent, []).append(node)
    for parent, kids in children.items():
        nodes[parent]["children"] = kids
    if not children.get(root):
        nodes[root].pop("children", None)
    return dict(nodes=nodes, roots=[root], index=index, rest=rest)


def build_animations(clips, index, rest, *, fps=None):
    """Convert ``AnimationClip`` type trees to shared-writer animation descriptions.

    ``index`` and ``rest`` come from :func:`build_skeleton`. Returns ``(animations, rows)``: one animation
    dict ``{"name", "channels":[{"node", "path", "times", "values"}]}`` per clip that has any channel which
    leaves the rest pose, and one report row per clip. A channel that never moves is dropped; a channel that
    holds a single offset value keeps one key frame. A clip whose bindings do not add up is isolated: its row
    carries the error and it contributes no animation.
    """
    animations, rows = [], []
    for clip in clips:
        try:
            animation, row = _add_clip(clip, index, rest, fps)
        except AnimationError as error:
            # One clip that does not add up is isolated and reported; the rest of the rig still exports.
            rows.append(dict(name=clip.get("m_Name", ""), error=str(error), seconds=0.0,
                             fps=clip.get("m_SampleRate"), loop=bool(clip.get("m_MuscleClip", {}).get("m_LoopTime")),
                             channels=0, moving=0, unbound=0, other=0, quaternionDeviation=0.0))
            continue
        if animation is not None:
            animations.append(animation)
        rows.append(row)
    return animations, rows


def build_document(name, skeleton, clips, *, fps=None):
    """Assemble a glTF-binary document for a rig and its clips.

    ``skeleton`` is :func:`read_skeleton`'s output; ``clips`` is a list of ``AnimationClip`` type trees.
    Returns ``(document, rows)`` where ``document`` is a :class:`_Document` and ``rows`` is one report dict
    per clip. Channels that never leave the rest pose are dropped; a channel that holds a single constant
    value keeps one key frame.
    """
    rig = build_skeleton(name, skeleton)
    animations, rows = build_animations(clips, rig["index"], rig["rest"], fps=fps)
    return _Document(name, rig, animations), rows


def _add_clip(clip, index, rest, fps):
    """One clip to ``(animation_or_None, row)``; ``animation`` is None when no channel leaves the rest pose."""
    if clip.get("m_Legacy"):
        try:
            sampled = sample_legacy_clip(clip, _frame_times, euler_to_quat, fps=fps)
        except (ValueError, KeyError) as error:
            raise AnimationError("legacy curves: %s" % error) from error
    else:
        sampled = sample_clip(clip, fps=fps)
    times = sampled["times"]
    channels, moving, unbound = [], 0, 0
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
                # A constant offset from the rest pose: one key frame is enough. The shared writer writes the
                # sampler's time accessor with its own min/max, so a single zero time is a valid input.
                channel_times, channel_values = [0.0], [tuple(frames[0])]
            else:
                moving += 1
                channel_times, channel_values = times, [tuple(frame) for frame in frames]
            channels.append(dict(node=index[node_hash], path=path, times=channel_times, values=channel_values))
    seconds = round(times[-1], 3) if times else 0.0
    loop = clip.get("m_WrapMode") == LOOP if clip.get("m_Legacy") else bool(clip["m_MuscleClip"].get("m_LoopTime"))
    animation = (dict(name=clip.get("m_Name", ""), channels=channels, extras=dict(seconds=seconds, loop=loop))
                 if channels else None)
    row = dict(name=clip.get("m_Name", ""), seconds=seconds, fps=clip.get("m_SampleRate"), loop=loop,
               channels=len(channels), moving=moving, unbound=unbound, other=sampled["other"],
               quaternionDeviation=round(sampled["maxQuaternionDeviation"], 6))
    return animation, row


def first_skeleton(objects):
    """The first Avatar's skeleton among ``(type name, type tree)`` rows, or None when there is none."""
    for type_name, tree in objects:
        if type_name == "Avatar":
            return read_skeleton(tree)
    return None


def glb_path(relative):
    """The file of a package below the output directory; ``relative`` is its path in the source, or that with a rig's name."""
    return _UNSAFE.sub("_", relative) + ".glb"


def _write(target, name, rig, clips, fps, mesh_provider):
    """Write one rig with its clips and meshes; ``(clip rows, mesh rows, unresolved rows)``."""
    rig_nodes = build_skeleton(name, rig)
    meshes, materials, mesh_rows, unresolved_rows = ([], [], [], [])
    if mesh_provider is not None:
        try:
            meshes, materials, mesh_rows, unresolved_rows = mesh_provider(rig_nodes["index"])
        except Exception as error:  # noqa: BLE001 - the animation is exported without its meshes
            unresolved_rows = [dict(source=name, reason="%s: %s" % (type(error).__name__, error))]
    clip_animations, rows = build_animations(clips, rig_nodes["index"], rig_nodes["rest"], fps=fps)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = _Document(name, rig_nodes, clip_animations, meshes, materials).glb()
    except Exception as error:  # noqa: BLE001 - a mesh the writer refuses must not cost the animation
        if not meshes:
            raise
        data = _Document(name, rig_nodes, clip_animations).glb()
        mesh_rows = [dict(row, attached=False, reason="failed") if row["attached"] else row for row in mesh_rows]
        unresolved_rows = [*unresolved_rows, dict(
            source=name, reason="meshes left off: %s: %s" % (type(error).__name__, error))]
    target.write_bytes(data)
    return rows, mesh_rows, unresolved_rows


def _file_name(name, rig_name, number):
    """``<package>.glb`` for the first rig of a package, ``<package>~<rig>.glb`` for the others."""
    return name if not number else "%s~%s" % (name, rig_name.replace("/", "_") or number + 1)


def _fitting(rigs, clip):
    """The position of the skeleton that has most of a clip's nodes, or None when none was made for it."""
    from grea.recovery.unity.unity_prefab_rig import clip_nodes, fits

    nodes = clip_nodes(clip)[0]
    held = [len(nodes & {bone["hash"] for bone in rig}) for rig in rigs]
    best = max(range(len(rigs)), key=lambda i: (held[i], -i), default=None)
    # A clip that moves one node, or none, fits a skeleton that has it: there is nothing more to go by.
    return best if rigs and (fits(len(nodes), held[best]) or held[best] == len(nodes)) else None


def export_bundles(sources, output, *, skeleton=None, fps=None, mesh_provider=None, rig_finder=None):
    """Export skeletal animation from already-read bundles to glTF-binary, and return a report.

    ``sources`` is ``[(name, objects)]`` and ``objects`` is ``[(type name, type tree)]`` for one bundle;
    ``skeleton`` is the same row list for a caller-chosen skeleton package, or None to use each package's own
    single Avatar. Writes one ``<name>.glb`` per package under ``output`` (relative paths kept). A package that
    holds clips but no usable skeleton is reported, not silently skipped, and makes the exported count fall
    short of the found count. A package that raises while being read or written is recorded in ``failures``
    (with ``name`` null) and the run continues to the next package.

    ``mesh_provider``, when given, is called ``mesh_provider(name, index)`` once the rig node hierarchy is
    built -- ``index`` maps each bone's path hash to its node -- and returns ``(mesh_entries, materials,
    mesh_rows, unresolved_rows)``: the skinned meshes to attach to that package's glTF (resolved against the
    rig through ``index``), their materials, one report row per considered mesh and one per mesh that could
    not be read. Bringing the clips of several packages into one file is left to the caller.

    ``rig_finder``, when given, is asked for a rig when a package holds clips but no Avatar, several of them, or one
    that was not made for the clips. ``rig_finder(name)`` returns
    ``(groups, clips without a rig)`` as ``unity_prefab_rig.PrefabRigs.assign`` does; each group becomes one file, and its rig
    is handed to ``mesh_provider`` as a third argument.
    """
    output = Path(output)
    external = first_skeleton(skeleton) if skeleton else None
    animations, failures, no_channels, deviations = [], [], [], []
    without_skeleton, ambiguous, files, prefab_rigs = [], [], 0, []
    mesh_rows_all, unresolved_all, meshes_attached = [], [], 0
    clips_found = clips_exported = 0

    for name, objects in sources:
        clips = [tree for type_name, tree in objects if type_name == "AnimationClip"]
        if not clips:
            continue
        clips_found += len(clips)
        # One malformed package must not abort the whole run: record it as a failure, leave the found count
        # standing (so the status falls to "partial"), and move on to the next package.
        jobs = []  # (file name below output, skeleton, clips, rig of a prefab or None)
        try:
            avatars = [tree for type_name, tree in objects if type_name == "Avatar"] if external is None else []
            if external is not None:
                jobs.append((name, external, clips, None))
            else:
                rigs = [read_skeleton(avatar) for avatar in avatars]
                fitting = [_fitting(rigs, clip) for clip in clips] if rig_finder else [0] * len(clips)
                if rigs and (len(rigs) == 1 or not rig_finder) and None not in fitting:
                    if len(rigs) > 1:
                        ambiguous.append(name)
                    jobs.append((name, rigs[0], clips, None))
                    groups, left = [], []
                else:  # no Avatar, or not one that is clearly the clips': the prefabs know better
                    groups, left = rig_finder(name) if rig_finder else ([], clips)
                taken = set()
                for group in groups:
                    file = _file_name(name, group["rig"]["name"], len(jobs))
                    while file.lower() in taken:
                        file += "_"
                    taken.add(file.lower())
                    jobs.append((file, group["rig"]["bones"], group["clips"], group["rig"]))
                    prefab_rigs.append(dict(source=name, file=glb_path(file), rigSource=group["rig"]["source"],
                                            rig=group["rig"]["name"], clips=len(group["clips"]),
                                            referenced=group["referenced"], candidates=group["candidates"]))
                if left and rigs:  # clips no prefab fits stay with the Avatar that has their nodes, or else with the first
                    if len(rigs) > 1:
                        ambiguous.append(name)
                    places = {id(clip): place or 0 for clip, place in zip(clips, fitting, strict=True)}
                    for place in sorted({places[id(clip)] for clip in left}):
                        file = name if not jobs else "%s~avatar%d" % (name, place + 1)
                        jobs.append((file, rigs[place], [clip for clip in left if places[id(clip)] == place], None))
                elif left:
                    without_skeleton.append(dict(source=name, clips=[clip.get("m_Name", "") for clip in left]))
        except Exception as error:  # noqa: BLE001 - a bad package is a reported outcome, not a crash
            failures.append(dict(source=name, name=None, reason="%s: %s" % (type(error).__name__, error)))
            continue
        for file, bones, chosen, prefab in jobs:
            provider = mesh_provider and (lambda index, file=file, prefab=prefab: (
                mesh_provider(name, index) if file == name and prefab is None else mesh_provider(name, index, prefab, file)))
            try:
                rows, mesh_rows, unresolved_rows = _write(output / (glb_path(file)), file, bones, chosen, fps, provider)
            except Exception as error:  # noqa: BLE001
                failures.append(dict(source=name, name=None, reason="%s: %s" % (type(error).__name__, error)))
                continue
            files += 1
            clips_exported += len(rows)
            mesh_rows_all.extend(mesh_rows)
            unresolved_all.extend(unresolved_rows)
            meshes_attached += sum(1 for row in mesh_rows if row.get("attached"))
            for row in rows:
                row["source"], row["file"] = name, glb_path(file)
                animations.append(row)
                if row.get("error"):
                    failures.append(dict(source=name, name=row["name"], reason=row["error"]))
                elif not row["channels"]:
                    no_channels.append(name + ":" + row["name"])
                if row.get("quaternionDeviation", 0) > 0.01:
                    deviations.append("%s:%s %s" % (name, row["name"], row["quaternionDeviation"]))

    status = "ok" if clips_found == clips_exported and not failures and not unresolved_all else "partial"
    return dict(
        schemaVersion=SCHEMA_VERSION, contract=CONTRACT, status=status,
        counts=dict(bundles=len(sources), clipsFound=clips_found, clipsExported=clips_exported,
                    files=files, failed=len(failures),
                    meshesFound=len(mesh_rows_all), meshesAttached=meshes_attached),
        animations=animations,
        packagesWithoutSkeleton=without_skeleton,
        prefabRigs=prefab_rigs,
        ambiguousSkeleton=ambiguous,
        clipsWithoutChannels=no_channels,
        quaternionDeviation=deviations,
        failures=failures,
        skippedFiles=[],  # files that could not be read as a bundle -- a source-reading concern the caller fills in
        meshes=mesh_rows_all,
        unresolvedMeshes=unresolved_all,
        textures=[], failedTextures=[], ambiguousFiles=[],  # the caller's as well, when its mesh_provider writes images
    )
