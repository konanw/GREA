"""Group the interfaces of a converted Unity project into first-level features and score each as a main window.

Reads Prefab text only (no Editor). A Prefab is an interface when its root is a RectTransform and something in it draws.
Features are the folders below the folder that holds most interfaces; container folders such as Item/ fold into their
parent and shared folders such as Common/ are no feature. Each Prefab scores as a main window by plain, written-down
reasons: how much of the screen it covers, window words or its feature's name in its own name, being opened by name in
code, and not being a list item, a tip or a part other Prefabs nest. Each feature keeps its best Prefab only when that
one is credible; at most ``key`` features are kept, spread over systems (the class-name systems of the package analysis
when given, else the top folders). Fewer good windows are better than many weak ones.
"""

import json
import math
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from grea import __version__
from grea.contracts.analysis_captures import CANDIDATES as CONTRACT
from grea.kernel import unity_prefab_refs as refs

RULES = Path(__file__).with_name("ui-candidate-rules.json")
DEFAULT_REFERENCE = (750, 1334)
LITERAL = re.compile(r"[\"']([^\"'\n]{2,200})[\"']")
CODE_SUFFIXES = (".cs", ".js", ".ts", ".lua", ".json", ".txt", ".xml", ".csv")
CODE_LIMIT = 256 * 1024 * 1024


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def words(text):
    """Lower-case words of a name or path: split at separators, digits and camel case."""
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text))
    return [w.lower() for w in re.split(r"[^A-Za-z]+", spaced) if w]


def reference_resolution(project):
    """(reference resolution, width-or-height match) of the CanvasScaler used most often in the project's scenes."""
    found, matches = Counter(), Counter()
    pattern = re.compile(r"m_ReferenceResolution: \{x: ([\d.]+), y: ([\d.]+)\}")
    match_pattern = re.compile(r"m_MatchWidthOrHeight: ([\d.]+)")
    for folder, _, files in os.walk(Path(project) / "Assets"):
        for name in files:
            if name.endswith(".unity"):
                try:
                    text = (Path(folder) / name).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                found.update((round(float(x)), round(float(y))) for x, y in pattern.findall(text))
                matches.update(float(m) for m in match_pattern.findall(text))
    if not found:
        return None, None
    return list(found.most_common(1)[0][0]), matches.most_common(1)[0][0] if matches else None


def code_names(folders):
    """How often each name appears as a quoted string, or as the last part of a quoted path, in the given folders."""
    counts, read = Counter(), 0
    for top in folders:
        for folder, dirs, files in os.walk(top):
            # Editor folders hold tooling and conversion records, not the game's own references.
            dirs[:] = [d for d in dirs if d != "Editor"]
            for name in files:
                if not name.lower().endswith(CODE_SUFFIXES) or name.endswith(".meta"):
                    continue
                path = Path(folder) / name
                try:
                    size = path.stat().st_size
                    if read + size > CODE_LIMIT:
                        return counts, True
                    read += size
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for literal in LITERAL.findall(text):
                    last = literal.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                    counts[last.rsplit(".", 1)[0] if last.endswith(".prefab") else last] += 1
    return counts, False


def coverage(row, reference):
    """Share of the reference screen the root rectangle covers, and whether it covers nearly all of it."""
    width, height = reference
    size = row["size"] or [0, 0]
    effective = [width + size[0], height + size[1]] if row["stretch"] else size
    area = max(0.0, effective[0]) * max(0.0, effective[1]) / (width * height)
    return area, area >= 0.81 and effective[0] >= 0.9 * width and effective[1] >= 0.9 * height


def hits(tokens, vocabulary):
    """Words of ``vocabulary`` in ``tokens``; a lower-case compound such as "bagview" (three letters or more before the
    word) also ends in "view"."""
    found = set()
    for token in tokens:
        for word in vocabulary:
            if token == word or (len(word) >= 3 and len(token) >= len(word) + 3 and token.endswith(word)):
                found.add(word)
    return found


def score(row, reference, rules, code, nested, feature_words=()):
    """(score, reasons, credible) of a Prefab as the main window of its feature."""
    reasons = []
    area, full = coverage(row, reference)
    container = not row["stretch"] and row["size"] == [0.0, 0.0]
    if full:
        reasons.append(("fullScreen", 3))
    elif container:
        # A root of zero size holds children placed around the middle of the screen: a full-screen container.
        reasons.append(("screenContainer", 2))
    elif area >= 0.25:
        reasons.append(("largePanel", 1))
    elif area < 1 / 16:
        reasons.append(("small", -3))
    stem = words(Path(row["path"]).stem)
    window = hits(stem, rules["window"])
    if window:
        reasons.append(("windowWord:" + ",".join(sorted(window)), 2))
    if hits(stem, rules["main"]):
        reasons.append(("mainWord:" + ",".join(sorted(hits(stem, rules["main"]))), 1))
    named = {word for word in feature_words if any(word in token for token in stem)}
    if named:
        reasons.append(("featureName:" + ",".join(sorted(named)), 2))
        if len(feature_words) > 1 and named == set(feature_words):
            reasons.append(("wholeFeatureName", 1))
    part = hits(stem, rules["part"]) - window
    if part:
        reasons.append(("partWord:" + ",".join(sorted(part)), -1 if window else -3))
    secondary = hits(stem, rules["secondary"])
    if secondary:
        reasons.append(("secondaryWord:" + ",".join(sorted(secondary)), -1))
    if code:
        reasons.append((f"namedInCode:{code}", 2))
    if nested:
        reasons.append((f"nestedIn:{nested}", -2))
    if row["buttons"]:
        reasons.append((f"buttons:{row['buttons']}", 1))
    if row["nodes"] < 5:
        reasons.append((f"fewNodes:{row['nodes']}", -2))
    elif row["nodes"] >= 20:
        reasons.append((f"manyNodes:{row['nodes']}", 1))
    total = sum(points for _, points in reasons)
    # A main window covers most of the screen, is named like a window or after its feature, and is no part of another.
    credible = total >= CREDIBLE and (full or container or area >= 0.25) and not (part and not window) and not nested \
        and bool(window or named or code)
    return total, [dict(reason=name, points=points) for name, points in reasons], credible


CREDIBLE = 6


def ui_root(paths):
    """The deepest folder that holds at least 80% of the interface Prefabs."""
    folders = [Path(p).parent.parts for p in paths]
    root = ()
    while True:
        counts = Counter(parts[len(root)] for parts in folders if len(parts) > len(root) and parts[:len(root)] == root)
        if not counts:
            return root
        name, count = counts.most_common(1)[0]
        if count < 0.8 * len(folders):
            return root
        root += (name,)


def feature_of(path, root, rules):
    """(first-level feature, folders below it, common, loose) of one Prefab below the interface root. Container folders
    such as Item/ or UI/ are skipped; shared folders such as Common/ are no feature; a Prefab lying loose at the root is
    its own feature only if it turns out to be a credible window."""
    parts = Path(path).parent.parts
    parts = list(parts[len(root):]) if parts[:len(root)] == root else list(parts[1:])
    common = any(set(words(part)) & rules["commonFolders"] for part in parts)
    parts = [part for part in parts if not set(words(part)) <= rules["containerFolders"]]
    if not parts:
        return Path(path).stem, [], common, True
    return parts[0], parts[1:], common, False


def startup_prefabs(project, index):
    """Prefabs the start scene (the first enabled scene of the build settings) references directly."""
    settings = Path(project) / "ProjectSettings" / "EditorBuildSettings.asset"
    try:
        text = settings.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set(), None
    match = re.search(r"- enabled: 1\s+path: (\S+)", text)
    if not match:
        return set(), None
    try:
        scene = (Path(project) / match[1]).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set(), match[1]
    return {index[g] for g in re.findall(r"guid: ([0-9a-f]{32})", scene) if index.get(g, "").endswith(".prefab")}, match[1]


def candidates(project, code=(), key=50, system_of=None):
    """The candidates document of a converted Unity project."""
    started = time.monotonic()
    project = Path(project).resolve()
    rules = {k: set(v) for k, v in json.loads(RULES.read_text(encoding="utf-8")).items() if k != "comment"}
    index = refs.guid_index(project)
    scripts = refs.script_names(index)
    # The game's own classes: scripts of the project, not of a package, an Editor folder or a conversion helper.
    helpers = tuple(rules["helperScripts"])
    game_classes = {name for guid, name in scripts.items() if index.get(guid, "").startswith("Assets/")
                    and "/Editor/" not in index[guid] and not name.startswith(helpers)}
    reference, match = reference_resolution(project)
    method = "scene CanvasScaler" if reference else "default"
    reference = reference or list(DEFAULT_REFERENCE)
    match = 0.5 if match is None else match
    folders = list(code) or [p for p in (project / "Assets",) if p.is_dir()]
    names, truncated = code_names(folders)
    prefabs, nested = [], Counter()
    for guid, path in sorted(index.items(), key=lambda item: item[1]):
        if not path.endswith(".prefab") or not path.startswith("Assets/"):
            continue
        facts = refs.read_prefab(project / path, scripts)
        nested.update(facts["nested"])
        graphics = sum(n for name, n in facts["components"].items() if name in refs.GRAPHICS)
        prefabs.append(dict(path=path, guid=guid, name=facts["name"], interface=facts["rect"] and graphics > 0,
                            classes=sorted(name for name in facts["components"] if name in game_classes),
                            emptyImages=facts["emptyImages"],
                            # Pictures an Image or RawImage names that the project does not hold (Unity's built-in
                            # resources have GUIDs starting with zeros and are always there).
                            missingPictures=sum(n for g, n in facts["imagePictures"].items()
                                                if g not in index and not g.startswith("0000000000000000")),
                            size=facts["size"], stretch=facts["stretch"], nodes=facts["nodes"],
                            buttons=sum(n for name, n in facts["components"].items() if name in refs.BUTTONS or name.endswith("Button")),
                            labels=sum(n for name, n in facts["components"].items() if name in refs.TEXTS),
                            images=graphics, texts=facts["texts"][:20],
                            pictures=sorted(index.get(g, g) for g in facts["pictures"]),
                            missingScripts=facts["components"].get("missing", 0) + sum(
                                n for name, n in facts["components"].items() if re.fullmatch(r"[0-9a-f]{32}", name))))
    rows = [row for row in prefabs if row["interface"]]
    root = ui_root([row["path"] for row in rows])
    startup, start_scene = startup_prefabs(project, index)
    for row in rows:
        stem = Path(row["path"]).stem
        row["feature"], below, row["common"], loose = feature_of(row["path"], root, rules)
        feature_words = [w for w in words(row["feature"]) if len(w) > 2 and w not in rules["window"]]
        row["depth"] = len(below)
        row["references"] = dict(code=names.get(stem, 0), nested=nested.get(row["guid"], 0))
        row["startup"] = row["path"] in startup
        row["score"], row["reasons"], row["credible"] = score(row, reference, rules, row["references"]["code"],
                                                              row["references"]["nested"], feature_words)
        if row["startup"]:
            row["reasons"].append(dict(reason="startScene", points=0))
        row["common"] = row["common"] or (loose and not row["credible"])
    for row in rows:
        del row["interface"]
    from . import main_windows

    table, selected, missing = main_windows.select(rows, key, None, system_of)
    document = dict(prefabs=rows, parameters={})
    main_windows.apply(document, table, selected, missing, key)
    follow = []
    if truncated:
        follow.append(dict(code="UI_CODE_TRUNCATED", message=f"Only the first {CODE_LIMIT // (1024 * 1024)} MB of code were searched for names"))
    skipped = len(prefabs) - len(rows)
    status = "ok" if rows else "not_checked"
    if not rows:
        follow.append(dict(code="UI_NO_INTERFACE", message="No Prefab with a RectTransform root that draws something"))
    return dict(contract=CONTRACT, greaVersion=__version__, status=status, generatedUtc=_now(),
                project=dict(path=str(project), prefabs=len(prefabs), interfaces=len(rows), other=skipped),
                canvas=dict(reference=reference, match=match, method=method),
                parameters=dict(key=key, credible=CREDIBLE, code=[str(p) for p in folders], rules=str(RULES.name),
                                systems="class-name systems" if system_of else "top folder"),
                root="/".join(root), startScene=start_scene, features=document["features"], core=document["core"],
                coreMissing=document["coreMissing"], prefabs=rows, followUps=follow,
                limitations=["分数只用来排序，不判断配对。", "按名称引用只数代码和配置里的字符串，动态拼接的名字数不到。"],
                timings=dict(seconds=round(time.monotonic() - started, 2)))
