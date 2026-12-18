"""Reconnect AnimationClip paths after hierarchy nodes were renamed.

A clip addresses its targets by node path, and a player build stores only the CRC32 of that path. When a conversion
keeps the hierarchy but renames its nodes, those paths no longer exist under the Animator and the curves stop
playing without an error. The source hierarchy still proves which node each CRC names: the node's position (child
index at every level) is unchanged, so the same position in the renamed hierarchy gives the new path.

An exporter that cannot name a CRC writes `path_0x<CRC>_<suffix>` as the path. That text reaches no node even in a
hierarchy that was never renamed, so it is replaced by the real path of the node.

A path is rewritten only when the source and renamed hierarchies have the same shape and every best-matching source
agrees on the position. Users of one clip may have renamed the same node differently; the curve is then written once
per name, because a path that a hierarchy lacks binds nothing there. A name that would reach another node in any user
blocks the rewrite. Everything else is reported."""
import hashlib
import json
import os
import re
import zlib
from collections import Counter, defaultdict
from pathlib import Path

from grea.recovery.unity.unity_repair_files import map_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source

DOCUMENT = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?$", re.M)
FILE_ID = re.compile(r"\{fileID: (-?\d+)")
GUID = re.compile(r"guid: ([0-9a-f]{32})")
TEXT_PATH = re.compile(r"^(    path: )([^\r\n]*)", re.M)
NUMBER_PATH = re.compile(r"^(      path: )(\d+)(?=\r?$)", re.M)
PLACEHOLDER = re.compile(r"path_0x([0-9A-Fa-f]{1,8})_\w+")
CURVE = re.compile(r"^  - .*\n(?:    .*\n)*", re.M)
BINDING = re.compile(r"^    - .*\n(?:      .*\n)*", re.M)
DIGIT_WORDS = {word: str(i) for i, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
MIN_NAME_SCORE = 0.5


def scalar(text):
    text = text.strip()
    if text.startswith('"'):
        return json.loads(re.sub(r"\\x([0-9A-Fa-f]{2})", r"\\u00\1", text))
    if text.startswith("'"):
        return text[1:-1].replace("''", "'")
    return text


def quoted(text):
    return text if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./() -]*(?<! )|", text) else json.dumps(text)


def crc(path):
    return zlib.crc32(path.encode("utf-8")) if path else 0


def path_code(text):
    """CRC named by a serialized path; a converter writes `path_0x<CRC>_<suffix>` when it cannot recover the text."""
    found = PLACEHOLDER.fullmatch(text)
    return int(found[1], 16) if found else crc(text)


def name_key(name):
    """Name identity that survives a rename to a code style: `Image (1)` and `ImageOne` are equal."""
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_a-zA-Z]+", re.sub(r"^m_", "", name))
    return "".join(DIGIT_WORDS.get(word.lower(), word.lower()) for word in words)


class Tree:
    """Hierarchy below one animated node, in child order. nodes = [(position, names from the root)]."""

    def __init__(self, root, name, children):
        self.nodes, shape, stack = [], [], [(root, (), ())]
        while stack:
            node, position, names = stack.pop()
            below = children(node)
            shape.append(len(below))
            self.nodes.append((position, names))
            stack.extend((child, position + (i,), names + (name(child),)) for i, child in reversed(list(enumerate(below))))
        self.shape = hashlib.sha256(",".join(map(str, shape)).encode()).hexdigest()

    def codes(self):
        """{CRC: position}. Unity binds the first of several nodes that share a path."""
        result = {}
        for position, names in self.nodes:
            result.setdefault(crc("/".join(names)), position)
        return result


def source_trees(path):
    """Serializable hierarchies of every Animator/Animation node in one source bundle."""
    import UnityPy
    objects = {o.path_id: o for o in load_unity_source(Path(path).read_bytes()).objects}
    owners = [o for o in objects.values() if o.type.name in ("Animator", "Animation")]
    if not owners:
        return []
    transforms, names = {}, {}
    for key, obj in objects.items():
        if obj.type.name in ("Transform", "RectTransform"):
            data = obj.read_typetree()
            transforms[key] = (data["m_GameObject"]["m_PathID"], [c["m_PathID"] for c in data["m_Children"]])
        elif obj.type.name == "GameObject":
            names[key] = obj.read_typetree()["m_Name"]
    by_object = {owner: key for key, (owner, _) in transforms.items()}
    rows, seen = [], set()
    for obj in owners:
        owner = obj.read_typetree()["m_GameObject"]["m_PathID"]
        if owner in seen or owner not in by_object:
            continue
        seen.add(owner)
        tree = Tree(by_object[owner], lambda t: names.get(transforms[t][0], ""),
                    lambda t: [c for c in transforms[t][1] if c in transforms])
        rows.append((Path(path).name, names.get(owner, ""), tree.shape, tree.nodes))
    return rows


def read_sources(bundles, jobs, python=None):
    """({shape: [(bundle, root name, nodes)]}, number of bundles, unreadable bundles)."""
    index, failed, count = defaultdict(list), [], 0
    for path, rows, error in map_bundles(source_trees, bundles, jobs, python):
        count += 1
        if error:
            failed.append(dict(bundle=path.name, error=error))
        for bundle, root, shape, nodes in rows or ():
            index[shape].append((bundle, root, nodes))
    return index, count, failed


def hierarchies(text):
    """[(root name, Tree, GUIDs of controllers and clips)] for the animated nodes of a Prefab or Scene."""
    heads = list(DOCUMENT.finditer(text))
    names, transforms, animated = {}, {}, []
    for i, head in enumerate(heads):
        kind, key = int(head[1]), int(head[2])
        body = text[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        if head[3] or kind == 1001:
            raise ValueError("nested Prefab instances are not expanded")
        if kind == 1:
            names[key] = scalar(re.search(r"^  m_Name: ?(.*)$", body, re.M)[1])
        elif kind in (4, 224):
            below = re.search(r"^  m_Children:((?:\n  - \{fileID: -?\d+\})*)", body, re.M)
            transforms[key] = (int(FILE_ID.search(body, body.index("  m_GameObject:"))[1]),
                               [int(v) for v in FILE_ID.findall(below[1])])
        elif kind in (95, 111):
            fields = re.findall(r"^  (?:m_Controller:|m_Animation:|-) (\{.*\})$", body, re.M)
            animated.append((int(FILE_ID.search(body, body.index("  m_GameObject:"))[1]),
                             {g for f in fields for g in GUID.findall(f)}))
    by_object = {owner: key for key, (owner, _) in transforms.items()}
    return [(names[owner], Tree(by_object[owner], lambda t: names[transforms[t][0]], lambda t: transforms[t][1]), guids)
            for owner, guids in animated if guids and owner in by_object]


def unnamed_codes(text):
    """CRCs whose path the exporter replaced by a placeholder."""
    return {int(m[1], 16) for p in TEXT_PATH.finditer(text) if (m := PLACEHOLDER.fullmatch(scalar(p[2])))}


def clip_codes(text):
    return {path_code(scalar(m[2])) for m in TEXT_PATH.finditer(text)} | {int(m[2]) for m in NUMBER_PATH.finditer(text)}


def match(tree, missing, sources):
    """({CRC: new path}, {CRC: reason}, evidence) for the codes absent from one renamed hierarchy."""
    candidates = sources.get(tree.shape, [])
    keys = [name_key(names[-1]) if names else "" for _, names in tree.nodes]
    scored = []
    for bundle, root, nodes in candidates:
        same = sum(key == (name_key(names[-1]) if names else "") for key, (_, names) in zip(keys, nodes))
        scored.append((same / len(keys), bundle, root, nodes))
    best = max((row[0] for row in scored), default=0)
    if best < MIN_NAME_SCORE:
        return {}, {code: "no-source-hierarchy" for code in missing}, None
    chosen = [row for row in scored if row[0] == best]
    new_names = {position: "/".join(names) for position, names in tree.nodes}
    found, rejected = {}, {}
    tables = []
    for _, _, _, nodes in chosen:
        table = {}
        for position, names in nodes:
            table.setdefault(crc("/".join(names)), tuple(position))
        tables.append(table)
    for code in missing:
        positions = {table[code] for table in tables if code in table}
        if len(positions) == 1:
            found[code] = new_names[positions.pop()]
        else:
            rejected[code] = "ambiguous-source" if positions else "absent-in-source"
    return found, rejected, dict(sourceBundle=chosen[0][1], sourceRoot=chosen[0][2], nameScore=round(best, 3), sourceCount=len(chosen))


def rewrite(text, mapping):
    """Write every mapped curve and binding once per name. mapping = {CRC: [new path, or None to keep the old one]}."""
    def expand(block, field, code, value):
        found = field.search(block)
        names = mapping.get(code(found)) if found else None
        if names is None:
            return block
        return "".join(block if name is None else block[:found.start()] + found[1] + value(name) + block[found.end():]
                       for name in names)
    text = CURVE.sub(lambda m: expand(m[0], TEXT_PATH, lambda f: path_code(scalar(f[2])), quoted), text)
    return BINDING.sub(lambda m: expand(m[0], NUMBER_PATH, lambda f: int(f[2]), lambda name: str(crc(name))), text)


def plan_clips(users, clips, sources, unnamed=None):
    """{clip: ({CRC: [path or None]}, {CRC: reason}, evidence rows)}. users = [(asset, root name, Tree, clip ids)];
    unnamed = {clip: CRCs written as a placeholder}."""
    unnamed = unnamed or {}
    votes, reasons, evidence = defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(set)), defaultdict(list)
    for asset, root, tree, used in users:
        present = tree.codes()
        paths = {crc(path): path for path in reversed(["/".join(names) for _, names in tree.nodes])}
        wanted = {clip: clips[clip] for clip in used if clip in clips}
        missing = set().union(*wanted.values()) - present.keys() if wanted else set()
        found, rejected, proof = match(tree, missing, sources) if missing else ({}, {}, None)
        for clip, codes in wanted.items():
            for code in codes:
                # None: this user needs no new curve, because it still has the old path or the clip already holds
                # the new one. False: the curve binds nothing in this user.
                if code in present:
                    name = paths[code] if code in unnamed.get(clip, ()) else None
                else:
                    name = found.get(code, False)
                    if name and crc(name) in codes and crc(name) not in unnamed.get(clip, ()):
                        name = None
                votes[clip][code].append((name, present))
                if name is False:
                    reasons[clip][code].add(rejected[code])
            if proof and codes & found.keys():
                evidence[clip].append(dict(asset=asset, root=root, **proof))
    result = {}
    for clip, codes in votes.items():
        mapping, left = {}, {code: sorted(why)[0] for code, why in reasons[clip].items()}
        for code, uses in codes.items():
            names = {name for name, _ in uses if name is not False}
            if names:
                left.pop(code, None)
            if not names - {None}:
                continue
            if any(name and name != own and crc(name) in present for name in names for own, present in uses):
                left[code] = "reaches-another-node"
            else:
                # A placeholder reaches no node, so the original curve is dropped once every user has a named one.
                keep = None in names and code not in unnamed.get(clip, ())
                mapping[code] = ([None] if keep else []) + sorted(names - {None})
        result[clip] = (mapping, left, evidence[clip])
    return result


def project_files(project):
    """({suffix: [path]}, {GUID: path}) for the animation assets and their users."""
    suffixes = (".anim", ".controller", ".overrideController", ".prefab", ".unity")
    files, guids = defaultdict(list), {}
    for folder, dirs, names in os.walk(project / "Assets"):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix in suffixes:
                files[path.suffix].append(path)
                meta = Path(str(path) + ".meta")
                if path.suffix in suffixes[:3] and meta.is_file():
                    found = GUID.search(meta.read_text(errors="replace"))
                    if found:
                        guids[found[1]] = path
    return files, guids


def animation_users(project, files, guids, clips):
    """([(asset, root name, Tree, clips it can play)], skipped assets)."""
    references = {g: set(GUID.findall(p.read_text(encoding="utf-8"))) for g, p in guids.items() if p.suffix != ".anim"}

    def reachable(start):
        seen, stack = set(), list(start)
        while stack:
            guid = stack.pop()
            if guid not in seen:
                seen.add(guid)
                stack.extend(references.get(guid, ()))
        return {guids[g] for g in seen if g in guids and guids[g] in clips}

    users, skipped = [], []
    for path in files[".prefab"] + files[".unity"]:
        raw = path.read_text(encoding="utf-8")
        if "\nAnimator:\n" not in raw and "\nAnimation:\n" not in raw:
            continue
        try:
            users += [(path.relative_to(project).as_posix(), root, tree, reachable(start))
                      for root, tree, start in hierarchies(raw)]
        except ValueError as error:
            skipped.append(dict(path=path.relative_to(project).as_posix(), reason=str(error)))
    return users, skipped


def animated_clips(files):
    """({clip path: text}, {clip path: nonzero path codes})."""
    texts = {p: p.read_bytes().decode("utf-8") for p in files[".anim"]}
    clips = {p: clip_codes(text) - {0} for p, text in texts.items()}
    return texts, {p: codes for p, codes in clips.items() if codes}


def rebind(changes, bundles, jobs, python=None):
    files, guids = project_files(changes.project)
    texts, clips = animated_clips(files)
    users, skipped = animation_users(changes.project, files, guids, clips)
    sources, count, failed = read_sources(bundles, jobs, python)
    plans = plan_clips(users, clips, sources, {path: unnamed_codes(texts[path]) for path in clips})
    records, counts = [], Counter()
    for path in sorted(plans):
        mapping, left, proof = plans[path]
        counts.update(left.values())
        if not mapping and not left:
            counts["clipsAlreadyBound"] += 1
            continue
        record = dict(path=path.relative_to(changes.project).as_posix())
        if mapping:
            record = changes.replace(path, texts[path].encode(), rewrite(texts[path], mapping).encode())
            counts["clipsRebound"] += 1
            counts["clipsFullyBound"] += not left
        counts["pathsRebound"] += len(mapping)
        records.append(dict(record, rebound={str(c): [n for n in names if n is not None] for c, names in sorted(mapping.items())},
                            keptOriginal=[str(c) for c, names in sorted(mapping.items()) if None in names],
                            unresolved={str(c): r for c, r in sorted(left.items())}, evidence=proof[:5]))
    counts["clipsWithoutUser"] = len(clips.keys() - plans.keys())
    return dict(bundles=count, animatedNodes=len(users), counts=dict(sorted(counts.items())), unreadableBundles=failed,
                skippedAssets=skipped, records=records)
