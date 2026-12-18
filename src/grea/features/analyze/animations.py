"""Animated previews of Spine skeletons and particle effects: a sample of each, as GIF files for the report.

A still atlas page says little about a skeleton or an effect, so a sample is played. The skeletons come from the package
(binary or JSON data, atlas text and pages, as published) or, where the project's Spine runtime has another version, from
the project's own Spine assets; particle effects are the project's Prefabs with a ParticleSystem. They are rendered by
Unity in batch mode in a copy of the project, with the Spine runtime the project already has; the project is never
written. The pictures are then cropped to what moves and written as GIF, with a still picture for readers who turned
motion off.
"""

import io
import json
import re
import shutil
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from PIL import Image, ImageChops

from grea import __version__
from grea.contracts.analysis_gameplay import ANIMATIONS_CONTRACT
from grea.kernel.unity_version import require_project

from .prefab_shots import ShotError, _stop, clone

TARGETS = Path(__file__).with_name("targets")
FILES = {"GreaAnalyzeAnimations.cs": "Assets/GreaAnalyze/Editor/GreaAnalyzeAnimations.cs",
         "GreaAnalyzeSpine.shader": "Assets/GreaAnalyze/GreaAnalyzeSpine.shader"}
RENDER, SIZE, FPS, FRAMES = 720, 260, 12, 36
BACKGROUND = (27, 31, 42)  # dark and neutral: glow and additive effects show, and GIF needs no half-transparent edge
PREFERRED = ("idle", "stand", "wait", "daiji", "attack", "atk", "skill", "run", "walk", "move")
# A skeleton that can stand idle is a character (or a creature, a weapon on show); so is one with several actions. Effects
# just play: "work", "play", "hit".
IDLE = re.compile(r"(?i)idle|stand|daiji|await")
ACTIONS = re.compile(r"(?i)(?<![a-z])(walk|run|attack|atk|hurt|die|dead|death|win|victory)(?![a-z])")
VERSION = re.compile(rb"(\d\.\d{1,2})\.\d{1,3}")
MODULES = ("com.unity.modules.particlesystem", "com.unity.modules.imageconversion", "com.unity.modules.jsonserialize")
PICTURES = ("png", "jpg", "jpeg", "webp")


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# -- where the animations are ---------------------------------------------------------------------------------------


def package_skeletons(scan):
    """Every Spine skeleton of the package's Creator bundles: [dict(path, load)]; ``load()`` gives its files or None."""
    from grea.recovery.sources.compiled import ParseError, decode_pack_section

    from . import cocos_files, gameplay

    version = (scan.facts.get("cocosVersion") or (None, None))[0]
    _, server, _ = scan.facts.get("remoteBundles", ([], None, None))
    members = {m.location: m for m in scan.package.members}
    natives, packs, found = {}, {}, []

    def put(table, name, reader):
        stem, _, suffix = name.partition(".")
        table.setdefault(stem, []).append((suffix.rsplit(".", 1)[-1].lower(), reader))

    for row in scan.bundles:
        imports = {}
        if row["where"] == "package":
            member = members.get(row["config"])
            raw = member.read() if member else None
            folder = str(PurePosixPath(row["config"].rsplit("!", 1)[-1]).parent)
            for m in scan.package.members:
                for base, table in (("import", imports), ("native", natives)):
                    if m.path.startswith(f"{folder}/{base}/"):
                        put(table, PurePosixPath(m.path).name, m.read)
        elif row["where"] == "remote":
            path = scan.remote.find(row["config"])
            raw = path.read_bytes() if path else None
            for base, table in (("import", imports), ("native", natives)):
                for url, file, _ in scan.remote.under((server or "").rstrip("/") + f"/remote/{row['name']}/{base}/"):
                    put(table, url.split("?", 1)[0].rsplit("/", 1)[1], file.read_bytes)
        else:
            continue
        bundle = gameplay.bundle_of(raw, version) if raw else None
        if not bundle:
            continue
        inside = {int(index): (pack, ordinal) for pack, indices in (bundle.config.get("packs") or {}).items()
                  for ordinal, index in enumerate(indices) if pack in imports}

        def load(index, bundle=bundle, imports=imports, inside=inside):
            key = bundle.keys[index]
            try:
                if key in imports:
                    rows, _ = cocos_files.import_rows(imports[key][0][1]())
                    instance = rows[0][1][0]
                elif index in inside:
                    pack, ordinal = inside[index]
                    where = (id(bundle), pack)
                    if where not in packs:
                        packs[where] = json.loads(imports[pack][0][1]())
                    decoded = decode_pack_section(packs[where], ordinal)
                    instance = decoded["instances"][decoded.get("root", 0)]
                else:
                    return None
            except (ParseError, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
                return None
            data = next((reader() for kind, reader in natives.get(key, []) if kind in ("bin", "skel")), None)
            plain = instance.get("_skeletonJson")
            if data is None and plain:
                data = plain.encode() if isinstance(plain, str) else json.dumps(plain, ensure_ascii=False).encode()
                binary = False
            else:
                binary = True
            pages = []
            for name, reference in zip(instance.get("textureNames") or [], instance.get("textures") or []):
                uuid = str((reference or {}).get("__uuid__", "")).split("@")[0]
                page = next((reader() for kind, reader in natives.get(uuid, []) if kind in PICTURES), None)
                if page is None or not _usable(page):
                    return None
                pages.append((name, page))
            if not data or not pages or not instance.get("_atlasText"):
                return None
            return dict(data=data, binary=binary, atlas=instance["_atlasText"], pages=pages)

        for index, (path, kind) in gameplay.asset_table(bundle).items():
            if kind == "sp.SkeletonData" and index < len(bundle.keys):
                found.append(dict(path=f"{row['name']}/{path}", load=lambda index=index, load=load: load(index)))
    return found


def _usable(raw):
    try:
        with Image.open(io.BytesIO(raw)) as image:
            return max(image.size) > 2  # a blank placeholder stands for a page that was not published
    except (OSError, ValueError):
        return False


def project_assets(project):
    """(Spine assets, particle Prefabs) of a Unity project as project-relative paths."""
    spine, particles = [], []
    for path in sorted((Path(project) / "Assets").rglob("*")):
        suffix = path.suffix.lower()
        if suffix not in (".asset", ".prefab", ".creatorspine") or not path.is_file():
            continue
        relative = path.relative_to(project).as_posix()
        if suffix == ".creatorspine":
            spine.append(relative)
        elif path.stat().st_size < 32 * 1024 ** 2:
            text = path.read_bytes()
            if suffix == ".asset" and b"skeletonJSON:" in text and b"atlasAssets:" in text:
                spine.append(relative)
            elif suffix == ".prefab" and b"\nParticleSystem:" in text:
                particles.append(relative)
    return spine, particles


def runtime_version(project):
    """"major.minor" of the project's Spine runtime, "" when it has one of unknown version, None without one."""
    project = Path(project)
    for manifest in [*project.glob("Packages/com.esotericsoftware.spine.spine-unity*/package.json"),
                     *project.glob("Library/PackageCache/com.esotericsoftware.spine.spine-unity*/package.json")]:
        match = re.match(r"(\d+\.\d+)", str(json.loads(manifest.read_text(encoding="utf-8-sig")).get("version", "")))
        return match[1] if match else ""
    for found in sorted((project / "Assets").rglob("spine-unity.*")) + sorted((project / "Assets").rglob("SkeletonAnimation.cs")):
        match = re.search(r"(?i)spine[^/\\]*?(\d)\.?(\d)(?!\d)", found.relative_to(project).as_posix())
        return f"{match[1]}.{match[2]}" if match else ""
    return None


def source_version(files):
    """"major.minor" the skeleton data was exported with, or None."""
    match = VERSION.search(files["data"][:120]) if files["binary"] else re.search(rb'"spine"\s*:\s*"(\d\.\d{1,2})', files["data"][:4000])
    return match[1].decode() if match else None


def is_character(names):
    """Whether animation names (or the raw data that holds them) are those of a character."""
    return bool(IDLE.search(names)) or len({match.lower() for match in ACTIONS.findall(names)}) >= 2


def spread(rows, key):
    """``rows`` in the order to try them: every group gets a turn early, larger groups get more turns (by the square root of
    their size), and each group is walked evenly over its length."""
    groups = {}
    for row in rows:
        groups.setdefault(key(row), []).append(row)
    order = []
    for members in groups.values():
        # Bit-reversed positions: the first few picks already lie far apart.
        bits = max(1, (len(members) - 1).bit_length())
        places = [place for place in (int(f"{n:0{bits}b}"[::-1], 2) for n in range(1 << bits)) if place < len(members)]
        order += [((turn + 0.5) / len(members) ** 0.5, turn, members[place]) for turn, place in enumerate(places)]
    return [row for _, _, row in sorted(order, key=lambda item: item[:2])]


def folder_group(path):
    parts = path.split("/")
    return "/".join(parts[:min(3, max(1, len(parts) - 2))])


# -- pictures to GIF ------------------------------------------------------------------------------------------------


def gif(frames, target, still, size=SIZE, fps=FPS, close=False):
    """Write the pictures ``frames`` as a looping GIF cropped to what is drawn, and the fullest one as a still.
    ``close``: frame the body rather than the farthest reach of a short action. Returns dict(size, bytes, frames, seconds,
    strength), or None when nothing is drawn or nothing moves; strength is how much the picture stands out."""
    pictures = []
    for path in frames:
        with Image.open(path) as image:
            pictures.append(image.convert("RGB"))
    plain = Image.new("RGB", pictures[0].size, pictures[0].getpixel((0, 0)))
    drawn = [ImageChops.difference(picture, plain).convert("L").point(lambda v: 255 if v > 10 else 0) for picture in pictures]
    box = None
    for mask in drawn:
        found = mask.getbbox()
        if found:
            box = found if box is None else (min(box[0], found[0]), min(box[1], found[1]), max(box[2], found[2]), max(box[3], found[3]))
    if box is None or (box[2] - box[0]) * (box[3] - box[1]) < 64:
        return None
    if max(ImageChops.difference(pictures[0], picture).convert("L").getextrema()[1] for picture in pictures[1:]) < 12:
        return None
    if close:
        edges = [mask.getbbox() for mask in drawn if mask.getbbox()]
        near = [sorted(edge[side] for edge in edges)[int((len(edges) - 1) * share)] for side, share in enumerate((0.2, 0.2, 0.8, 0.8))]
        room = max(near[2] - near[0], near[3] - near[1]) // 8
        box = (max(box[0], near[0] - room), max(box[1], near[1] - room), min(box[2], near[2] + room), min(box[3], near[3] + room))
    margin = 6
    box = (max(0, box[0] - margin), max(0, box[1] - margin), min(plain.width, box[2] + margin), min(plain.height, box[3] + margin))
    scale = min(1.0, size / max(box[2] - box[0], box[3] - box[1]))
    shape = (max(1, round((box[2] - box[0]) * scale)), max(1, round((box[3] - box[1]) * scale)))
    # Empty frames before and after the action only make the loop look broken.
    filled = [index for index, mask in enumerate(drawn) if mask.getbbox()]
    pictures, drawn = pictures[filled[0]:filled[-1] + 1], drawn[filled[0]:filled[-1] + 1]
    if len(pictures) < 2:
        return None
    pictures = [picture.crop(box).resize(shape, Image.Resampling.LANCZOS) for picture in pictures]
    fullest = max(range(len(drawn)), key=lambda index: drawn[index].histogram()[255])
    pictures[fullest].save(still, "PNG", optimize=True)
    contrast = ImageChops.difference(pictures[fullest], Image.new("RGB", shape, plain.getpixel((0, 0)))).convert("L").histogram()
    strength = sum(value * count for value, count in enumerate(contrast)) / (shape[0] * shape[1])
    # One palette for all frames, so colours do not flicker and unchanged areas compress.
    strip = Image.new("RGB", (shape[0], shape[1] * min(8, len(pictures))))
    for row, index in enumerate(range(0, len(pictures), max(1, len(pictures) // 8))):
        if row < 8:
            strip.paste(pictures[index], (0, row * shape[1]))
    palette = strip.quantize(colors=128, method=Image.Quantize.MEDIANCUT)
    indexed = [picture.quantize(palette=palette, dither=Image.Dither.NONE) for picture in pictures]
    indexed[0].save(target, "GIF", save_all=True, append_images=indexed[1:], duration=round(1000 / fps), loop=0, optimize=True)
    return dict(size=list(shape), bytes=target.stat().st_size, frames=len(pictures), seconds=round(len(pictures) / fps, 2),
                strength=round(strength, 1))


def _modules(copy):
    """Add the built-in modules the renderer needs to the copy's package manifest where the project left them out."""
    manifest, lock = copy / "Packages/manifest.json", copy / "Packages/packages-lock.json"
    if not manifest.is_file():
        return
    value = json.loads(manifest.read_text(encoding="utf-8-sig"))
    known = json.loads(lock.read_text(encoding="utf-8-sig")).get("dependencies", {}) if lock.is_file() else {}
    wanted = value.setdefault("dependencies", {})
    missing = [name for name in MODULES if name not in wanted and name not in known]
    if missing:
        wanted.update({name: "1.0.0" for name in missing})
        manifest.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")


# -- the whole step -------------------------------------------------------------------------------------------------


def render(project, skeletons, output, *, editor, limit=24, timeout=None):
    """Render up to ``limit`` previews below ``output``/gifs; returns the animations document."""
    from grea.features.workflow.editors import log_failure

    started = time.monotonic()
    own, particles = project_assets(project)
    runtime = runtime_version(project)
    follow, coverage, items = [], [], []
    copy, staged = output / "project", []
    # A few more are rendered than kept, because a still or empty animation is left out afterwards.
    wanted = {True: limit // 2 + limit // 6 + 1, False: limit + 1}  # effects are often too faint to tell anything
    chosen, kinds = [], Counter()
    if runtime is None and (skeletons or own):
        coverage.append(dict(item=f"Spine 动画示例（{len(skeletons) or len(own):,} 个）", reason="工程里没有 Spine 运行库",
                             need="给工程装上与资源版本相同的 spine-unity"))
    elif skeletons:
        source, parts = None, {True: [], False: []}
        for row in skeletons:
            files = row["load"]()
            if not files:
                continue
            source = source or source_version(files)
            if runtime and source and runtime != source:
                break
            character = is_character(files["data"].decode("latin-1"))
            parts[character].append(row)
            kinds["character" if character else "effect"] += 1
        else:
            for character, rows in parts.items():
                chosen += [(row["path"], row["load"]()) for row in spread(rows, lambda row: folder_group(row["path"]))[:wanted[character]]]
        if not chosen:
            kinds.clear()
            if not own:
                coverage.append(dict(item=f"Spine 动画示例（{len(skeletons):,} 个）", reason="资源版本和工程的 Spine 运行库不同，或材料里缺贴图",
                                     need="给出含贴图的远程资源，或版本相同的工程"))
    assets = [] if chosen or runtime is None else spread(own, folder_group)[:sum(wanted.values())]
    effects = spread(particles, folder_group)[:wanted[False]]
    if not (chosen or assets or effects):
        return document(output, [], skeletons, own, particles, kinds, coverage, follow, started)

    require_project(project, _stop)
    method = clone(project, copy)
    for name, where in FILES.items():
        (copy / where).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TARGETS / name, copy / where)
    _modules(copy)
    for number, (path, files) in enumerate(chosen):
        # Neutral file names: the runtime's own importer would otherwise build assets of its own from them.
        folder = f"Assets/GreaAnalyze/Data/{number:03d}"
        (copy / folder).mkdir(parents=True)
        (copy / folder / "data.bytes").write_bytes(files["data"])
        (copy / folder / "pages.bytes").write_text(files["atlas"], encoding="utf-8", newline="\n")
        pictures = output / "pages" / f"{number:03d}"
        pictures.mkdir(parents=True)
        textures = []
        for index, (name, raw) in enumerate(files["pages"]):
            with Image.open(io.BytesIO(raw)) as image:
                textures.append(str(pictures / f"{index}.png"))
                image.convert("RGBA").save(textures[-1], "PNG", compress_level=1)
        staged.append(dict(id=f"{len(staged):03d}", kind="spine", source=path, binary=files["binary"], skeleton=f"{folder}/data.bytes",
                           atlas=f"{folder}/pages.bytes", textures=textures, pages=[name for name, _ in files["pages"]]))
    for kind, paths in (("asset", assets), ("particles", effects)):
        staged += [dict(id=f"{len(staged) + index:03d}", kind=kind, source=path, path=path) for index, path in enumerate(paths)]
    spec = dict(output=str(output), size=RENDER, fps=FPS, frames=FRAMES, background=[value / 255 for value in BACKGROUND],
                preferred=list(PREFERRED), items=[{key: value for key, value in row.items() if key != "source"} for row in staged])
    (output / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    log = output / "editor.log"
    budget = timeout or 900
    command = [editor, "-batchmode", "-projectPath", str(copy), "-executeMethod", "GreaAnalyzeAnimations.Run", "-logFile", str(log),
               "-greaAnalyzeSpec", str(output / "spec.json")]
    began, stopped = time.monotonic(), None
    try:
        code = subprocess.run(command, capture_output=True, text=True, timeout=budget).returncode
        stopped = f"Unity 以 {code} 退出" if code else None
    except subprocess.TimeoutExpired:
        stopped = f"Unity 在 {budget} 秒内没有完成"
    seconds = round(time.monotonic() - began, 1)
    lines = output / "animations.jsonl"
    done = {row["id"]: row for row in map(json.loads, lines.read_text(encoding="utf-8").splitlines())} if lines.is_file() else {}
    shutil.rmtree(copy, ignore_errors=True)
    shutil.rmtree(output / "pages", ignore_errors=True)
    if not done:
        reason = log_failure(log.read_text(encoding="utf-8", errors="replace")) if log.is_file() else None
        raise ShotError(reason["code"] if reason else "ANIMATIONS_EDITOR_FAILED", str(log),
                        reason["message"] if reason else stopped or "Unity rendered no animation", reason.get("details") if reason else None)
    if stopped:
        follow.append(dict(code="ANIMATIONS_EDITOR_STOPPED", message=stopped))
    (output / "gifs").mkdir()
    failed, still = [], 0
    for row in staged:
        result = done.get(row["id"])
        if not result or result["status"] != "ok":
            failed.append(f"{row['source']}: {(result or {}).get('error') or 'not rendered'}")
            continue
        frames = sorted((output / "frames" / row["id"]).glob("*.png"))
        names = result.get("animations") or []
        character = is_character(" ".join(names))
        picture = gif(frames, output / "gifs" / f"{row['id']}.gif", output / "gifs" / f"{row['id']}.png", close=character) if len(frames) > 1 else None
        if not picture:
            still += 1
            continue
        kind = "particles" if row["kind"] == "particles" else "spine"
        items.append(dict(id=row["id"], path=row["source"], kind=kind, part="character" if character else "effect",
                          gif=f"gifs/{row['id']}.gif", still=f"gifs/{row['id']}.png", played=[name for name in result.get("played") or [] if name],
                          animations=len(names), **picture))
    shutil.rmtree(output / "frames", ignore_errors=True)
    if failed:
        follow.append(dict(code="ANIMATIONS_FAILED", message="这些动画没有渲染出来", count=len(failed), details=failed[:20]))
    if still:
        follow.append(dict(code="ANIMATIONS_STILL", message="这些动画画面不动或是空的，没有列入", count=still))
    result = document(output, balanced(items, limit), skeletons, own, particles, kinds, coverage, follow, started)
    result["project"] = dict(path=str(Path(project).resolve()), copy=method)
    result["timings"]["editorSeconds"] = seconds
    return result


def balanced(items, limit):
    """At most ``limit`` previews, characters and effects half each where both have enough; the faintest are left out."""
    parts = {name: [row for row in items if row["part"] == name] for name in ("character", "effect")}
    half = limit // 2
    first = min(len(parts["character"]), max(half, limit - len(parts["effect"])))
    kept = []
    for name, count in (("character", first), ("effect", limit - first)):
        strongest = {row["id"] for row in sorted(parts[name], key=lambda row: -row["strength"])[:count]}
        kept += [row for row in parts[name] if row["id"] in strongest]
    return [{key: value for key, value in row.items() if key != "strength"} for row in kept]


def document(output, items, skeletons, own, particles, kinds, coverage, follow, started):
    kept = {Path(row[key]).name for row in items for key in ("gif", "still")}
    if (output / "gifs").is_dir():
        for path in (output / "gifs").iterdir():
            if path.name not in kept:
                path.unlink()
    total = len(skeletons) or len(own)
    status = "ok" if items and not coverage else "partial" if items else "not_checked"
    return dict(contract=ANIMATIONS_CONTRACT, greaVersion=__version__, status=status, generatedUtc=now(), items=items,
                totals=dict(spine=total, particles=len(particles), **kinds), coverage=coverage, followUps=follow,
                limitations=["每个骨骼最多播放两个动画、约 3 秒；抽样按目录均匀选取。", "粒子特效只渲染 Prefab 自身，不含脚本触发的部分。"],
                timings=dict(totalSeconds=round(time.monotonic() - started, 1)))
