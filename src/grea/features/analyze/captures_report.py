"""The "interface pictures and recording" section of the analysis report.

Reads the pairing (and, through it, the keyframes and interface pictures), or either of those alone, and states the
conclusions with the report's components: figures, the main window of each feature, the recorded screens matched to
them side by side, the screens seen in the recording and the main windows not seen. What this run did not cover goes
to the report's closing "not covered" list as (item, reason, what to give). Pictures are JPEG files in the report's
assets; the comparison page and its thumbnails are copied next to the report, so the folder and its zip are complete.
"""

import io
import json
import os
from pathlib import Path

from PIL import Image

from grea.contracts.analysis_captures import CAPTURES, KEYFRAMES, PAIRS, SHOTS
from grea.kernel.errors import fail

THUMB_WIDTH = 320
COMPARE_WIDTH = 480
LARGE_WIDTH = 750
CHECKER = 12
ASSETS = "assets/captures"
SCREENS_SHOWN = 120
COMPARES_SHOWN = 12


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        fail("CAPTURES_INPUT", str(path), f"Not readable JSON: {error}")


def _document(path):
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        for name in ("captures.json", "pairs.json", "keyframes.json", "prefab-shots.json"):
            if (path / name).is_file():
                path = path / name
                break
    return path, _read(path)


def load(paths):
    """{pairs, keyframes, shots: (path, document)} from pairs.json, keyframes.json or prefab-shots.json files."""
    found = {}
    for value in paths:
        path, document = _document(value)
        if document.get("contract") == CAPTURES:
            found["captures"] = (path, document)
            for step in ("shots", "keyframes", "pairs"):
                row = document["steps"][step]
                if row.get("path") and row["status"] in ("ok", "partial", "not_checked"):
                    linked = path.parent / row["path"]
                    found[step] = (linked, _read(linked))
            continue
        kind = {PAIRS: "pairs", KEYFRAMES: "keyframes", SHOTS: "shots"}.get(document.get("contract"))
        if not kind:
            fail("CAPTURES_CONTRACT", str(path), f"Expected {CAPTURES}, {PAIRS}, {KEYFRAMES} or {SHOTS}")
        found[kind] = (path, document)
    if "pairs" in found:
        pairs = found["pairs"][1]
        for kind, key in (("keyframes", "keyframes"), ("shots", "shots")):
            linked = Path(pairs[key]["path"])
            if kind not in found and linked.is_file():
                found[kind] = (linked, _read(linked))
    return found


def summary(found):
    counts = {}
    if "shots" in found:
        shots = found["shots"][1]["shots"]
        features = found["shots"][1].get("features", [])
        counts.update(features=len(features), windows=sum(s["status"] == "ok" for s in shots),
                      withoutMain=sum(1 for f in features if f.get("reason") == "noCredibleMain"))
    if "keyframes" in found:
        keyframes = found["keyframes"][1]
        counts.update(recordingSeconds=round(sum(r["duration"] for r in keyframes["recordings"])),
                      scenes=sum(not s["transition"] and not s.get("excluded") for s in keyframes["segments"]), screens=len(keyframes["screens"]))
    if "pairs" in found:
        counts.update({k: v for k, v in found["pairs"][1]["summary"].items() if k != "screens" and k != "shots"})
    return counts


def main_path(found):
    """The result sections.captures points at: the pairing, else the keyframes, else the pictures, else captures.json."""
    return next((found[kind][0] for kind in ("pairs", "keyframes", "shots", "captures") if kind in found), None)


def reason(found):
    if "captures" in found:
        steps = found["captures"][1]["steps"]
        return next((row["reason"] for row in steps.values() if row.get("reason")), None)
    return None


def status(found):
    if "captures" in found:
        return found["captures"][1]["status"]
    documents = [document for _, document in found.values()]
    if not documents:
        return "not_run"
    if all(d["status"] == "not_checked" for d in documents):
        return "not_checked"
    return "ok" if all(d["status"] == "ok" for d in documents) else "partial"


def name_of(shot):
    return Path(shot["id"]).name


def _clock(seconds):
    seconds = int(round(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


def conclusions(found):
    """What the section says, derived from the results: counts, matched screens, key interfaces and the gaps.

    Scores, reasons and evidence stay in the result files; only their conclusions are shown to readers."""
    shots = {s["id"]: s for s in found["shots"][1]["shots"]} if "shots" in found else {}
    keyframes = found["keyframes"][1] if "keyframes" in found else None
    pairs = found["pairs"][1] if "pairs" in found else None
    facts, gaps = [], []
    rendered = [s for s in shots.values() if s["status"] == "ok"]
    features = found["shots"][1].get("features", []) if "shots" in found else []
    by_prefab = {s.get("prefab"): s for s in rendered}
    windows = sorted(((f, by_prefab[f["main"]]) for f in features if f.get("selected") and f.get("main") in by_prefab),
                     key=lambda item: ("role" not in item[0], item[0]["feature"]))
    if features:
        fixed = sum(1 for f, _ in windows if f.get("role"))
        seen_count = sum(1 for f, _ in windows if f.get("seen") and not f.get("role"))
        facts.append(f"工程里按一级目录分出 {len(features)} 个功能，每个功能选一个主窗口，共选出 {len(windows)} 个"
                     + (f"，其中 {fixed} 个是固定必选的核心界面" if fixed else "")
                     + (f"，{seen_count} 个因为在录屏里出现过而优先入选" if seen_count else "") + "。")
    elif shots:
        facts.append(f"渲染了 {len(rendered)} 个界面的截图。")
    if keyframes:
        minutes = sum(r["duration"] for r in keyframes["recordings"]) / 60
        revisited = sum(len(s["segments"]) > 1 for s in keyframes["screens"])
        facts.append(f"录屏共 {minutes:.0f} 分钟，出现过 {len(keyframes['screens'])} 个不同的画面，其中 {revisited} 个出现过不止一次。")
    matched, pending, unseen = [], 0, []
    if pairs:
        for row in pairs["screens"]:
            decision = row.get("decision")
            if decision and decision["by"] == "human":
                if decision["shot"]:
                    matched.append((row, decision["shot"], True))
            elif row["verdict"] == "confident" or (decision and decision["shot"]):
                chosen = decision["shot"] if decision else row["candidates"][0]["shot"]
                matched.append((row, chosen, False))
            elif row["verdict"] == "ambiguous":
                pending += 1
        confirmed = sum(1 for *_, human in matched if human)
        facts.append(f"{len(matched)} 个录屏画面对应到了界面 Prefab，其中 {confirmed} 个已由人确认。")
        threshold = pairs["parameters"]["ambiguous"]
        unseen = [r["shot"] for r in pairs.get("shotsBest", []) if r["score"] < threshold and r["shot"] in shots]
        if pending:
            gaps.append((f"{pending} 个录屏画面的配对", "有相近的主窗口截图，但相似度不够确定", "在对照页里逐个确认"))
        lost = sum(1 for r in pairs["screens"] if r["verdict"] == "unmatched" and not r.get("decision"))
        if lost:
            gaps.append((f"{lost} 个录屏画面没有对应的主窗口",
                         "战斗、地图这类画面运行时才画出来，没有界面 Prefab；没选为主窗口的界面也不参与配对", "需要时在对照页里人工标注"))
        gaps.append(("共用窗口框的界面", "内容要到运行时才填入，静态截图里只剩窗口框，彼此分不清，偶尔会误配", "在对照页里由人区分"))
    steps = found["captures"][1]["steps"] if "captures" in found else {}
    project = steps.get("project", {})
    if project.get("status") in ("not_covered", "blocked") and project.get("reason"):
        gaps.append(("界面截图", project["reason"]["message"], "已转换或已恢复的 Unity 工程（--project），Cocos 原包也可以加 --convert"))
    if steps.get("shots", {}).get("status") == "blocked" and steps["shots"].get("reason"):
        gaps.append(("界面截图", steps["shots"]["reason"]["message"], "安装 Unity 后重跑"))
    if not keyframes and (not steps or steps.get("keyframes", {}).get("status") == "not_run"):
        gaps.append(("录屏对照", "没有提供录屏", "一段从新账号开始的实玩录屏（--recording）"))
    names = {"login": "登录界面", "mainCity": "主城或大厅", "navBar": "主菜单栏"}
    why = {"login": "启动场景没有直接引用界面 Prefab", "mainCity": "要靠录屏判断哪个全屏界面停留最久，这次没有可用的录屏",
           "navBar": "没有找到内容集中在顶部或底部、至少有 4 个按钮的全屏界面"}
    need = {"login": "在对照页里指定登录界面", "mainCity": "一段实玩录屏（--recording）", "navBar": "在对照页里指定主菜单栏"}
    for role in (found["shots"][1].get("coreMissing", []) if "shots" in found else []):
        gaps.append((names[role], why[role], need[role]))
    empty_only = [f["feature"] for f in features if f.get("reason") == "emptyOnly"]
    if empty_only:
        gaps.append(("、".join(empty_only) + " 的主窗口", "截图几乎是空的，只有底板或窗口框，内容要运行时才填", "运行时的截图或录屏"))
    without = [f["feature"] for f in features if f.get("reason") == "noCredibleMain"]
    if without:
        listed = "、".join(without[:30]) + ("等" if len(without) > 30 else "")
        gaps.append((listed + " 的主窗口", "名字看不出是主窗口，或只有列表项、提示这类部件", "在对照页里指定主窗口"))
    capped = sorted((f for f in features if f.get("reason") == "limit"), key=lambda f: -f.get("classes", 0))
    if capped:
        limit = found["shots"][1].get("selection", {}).get("windows") or len(windows)
        listed = "、".join(f"{f['feature']}（{f.get('classes', 0)} 个类）" for f in capped[:30])
        gaps.append((listed, f"每次最多选 {limit} 个主窗口，这几个按类数排在最后", "需要时加大 --windows"))
    doubtful = [f for f, _ in windows if f.get("doubts")]
    if doubtful:
        gaps.append(("、".join(f["feature"] for f in doubtful) + " 的主窗口", "不一定选对了（原因见主窗口清单的标注）", "在对照页里确认"))
    missing = [(name_of(s), s["missingPictures"]) for _, s in windows if s.get("missingPictures")]
    if missing:
        gaps.append((f"{len(missing)} 个主窗口缺少图片（共 {sum(n for _, n in missing)} 张）：" + "、".join(n for n, _ in missing),
                     "引用的图片不在转换后的工程里，截图上是空缺", "缺失的图片或原包的远程资源，补上后重新转换再截图"))
    runtime = [(name_of(s), s["emptyImages"]) for _, s in windows if s.get("emptyImages")]
    if runtime:
        gaps.append((f"{len(runtime)} 个主窗口有运行时才填的图片位（共 {sum(n for _, n in runtime)} 个）："
                     + "、".join(n for n, _ in runtime[:20]) + ("等" if len(runtime) > 20 else ""),
                     "原包里这些图片位本来就是空的，图由代码在运行时设置，静态截图里看不到", "录屏里的同一画面"))
    follow = {r["code"]: r for _, d in found.values() for r in d.get("followUps", [])}
    if "SHOTS_FAILED" in follow:
        gaps.append((f"{follow['SHOTS_FAILED'].get('count', 0)} 个界面的截图", "Unity 没能渲染出来", "查看 editor.log"))
    if shots:
        gaps.append(("动画、粒子和运行时数据", "截图是编辑器里的静态画面", "录屏里的画面"))
    return dict(facts=facts, windows=windows, matched=matched, unseen=unseen, gaps=gaps, shots=shots)


DOUBTS = {"replacedEmpty": "原来的主窗口截图是空的，换成了这个", "subFolder": "取自子目录",
          "subWindowName": "名字像子窗口"}


def picture_tag(shot):
    """What a main window's picture lacks: pictures missing from the project, picture slots filled at run time, and
    how much of it is transparent (a window shown over the scene)."""
    tags = []
    if shot.get("missingPictures"):
        tags.append(f"缺少图片 {shot['missingPictures']} 张")
    if shot.get("emptyImages"):
        tags.append(f"运行时才填的图片位 {shot['emptyImages']} 个")
    clear = 1 - shot.get("opaqueShare", 1)
    if clear >= 0.6:
        tags.append(f"透明 {clear:.0%}（叠在场景上显示）")
    return "；".join(tags)


def window_tag(feature):
    roles = {"login": "固定必选：登录", "mainCity": "固定必选：主城", "navBar": "固定必选：主菜单栏"}
    tags = [roles[feature["role"]]] if feature.get("role") else []
    if feature.get("seen") and not feature.get("role"):
        tags.append("录屏里出现过")
    if feature.get("doubts"):
        tags.append("待人工确认：" + "、".join(DOUBTS[d] for d in feature["doubts"]))
    return "；".join(tags)




def _checker(size):
    """A light checkerboard, the usual sign of transparent pixels, so a window's empty parts do not read as grey boxes."""
    from PIL import ImageDraw

    board = Image.new("RGB", size, (236, 238, 242))
    draw = ImageDraw.Draw(board)
    for y in range(0, size[1], CHECKER):
        for x in range((y // CHECKER) % 2 * CHECKER, size[0], 2 * CHECKER):
            draw.rectangle((x, y, x + CHECKER - 1, y + CHECKER - 1), fill=(214, 217, 223))
    return board


def _jpeg(path, width):
    with Image.open(path) as image:
        image.load()
        image = image.convert("RGBA") if "A" in image.getbands() else image.convert("RGB")
        image.thumbnail((width, width * 3))
        if image.mode == "RGBA":
            base = _checker(image.size)
            base.paste(image.convert("RGB"), (0, 0), image.getchannel("A"))
            image = base
        data = io.BytesIO()
        image.save(data, format="JPEG", quality=80)
    return data.getvalue()


class _Files:
    """Pictures of the section as report files, path below the report folder -> bytes."""

    def __init__(self):
        self.files, self.names = {}, {}

    def picture(self, path, width=THUMB_WIDTH):
        """Path of a copy ``width`` wide; the large copy for viewing has width LARGE_WIDTH."""
        import hashlib

        path = Path(path)
        key = (path, width)
        if key not in self.names:
            stem = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
            name = f"{ASSETS}/{stem}{'-large' if width == LARGE_WIDTH else '-' + str(width)}.jpg"
            try:
                self.files[name] = _jpeg(path, width)
            except OSError:
                return None
            self.names[key] = name
        return self.names[key]

    def pair(self, path, width=THUMB_WIDTH):
        """(shown picture, large picture) of one file."""
        return self.picture(path, width), self.picture(path, LARGE_WIDTH)

    def comparison_page(self, found):
        """compare/compare.html and its thumbnails; the copy still carries the digest of the original pairs.json."""
        if "pairs" not in found:
            return None
        source = found["pairs"][0].parent
        self.files["compare/compare.html"] = (source / "compare.html").read_bytes()
        for picture in sorted((source / "thumbs").glob("*.jpg")) if (source / "thumbs").is_dir() else []:
            self.files[f"compare/thumbs/{picture.name}"] = picture.read_bytes()
        return "compare/compare.html"


class Pictures:
    """Screens of the recording and main windows that stand for a section of the report.

    The analyst names them in ``judgments.pictures``; without that, the page head and the art section take the screens
    matched to a main window, then the fixed main windows."""

    def __init__(self, found, named=()):
        self._out, self.missing = _Files(), 0
        screens = {row["id"]: found["keyframes"][0].parent / row["image"] for row in found["keyframes"][1]["screens"]} if "keyframes" in (found or {}) else {}
        windows, fixed = {}, []
        if "shots" in (found or {}):
            base, document = found["shots"][0].parent, found["shots"][1]
            by_prefab = {row.get("prefab"): row for row in document["shots"] if row["status"] == "ok"}
            for row in document.get("features", []):
                if row.get("selected") and row.get("main") in by_prefab:
                    windows[row["feature"]] = base / by_prefab[row["main"]]["image"]
                    if row.get("role"):
                        fixed.append((row["feature"], windows[row["feature"]]))
        self._chosen = {}
        for row in named or ():
            path = screens.get(row["screen"]) if "screen" in row else windows.get(row["window"])
            if path and path.is_file():
                self._chosen.setdefault(row["section"], []).append((row.get("caption") or row.get("window") or "", path))
            else:
                self.missing += 1
        if found and not self._chosen:
            matched = conclusions(found)["matched"] if "pairs" in found else []
            seen = [(name_of(dict(id=chosen)), screens[row["screen"]]) for row, chosen, _ in matched if row["screen"] in screens]
            chosen = [row for row in dict((path, (caption, path)) for caption, path in [*seen, *fixed]).values() if row[1].is_file()]
            self._chosen = {"overview": chosen[:3], "art": chosen[:8]}

    def of(self, section):
        """[dict(src, full, caption)] of one section, paths below the report folder."""
        rows = []
        for caption, path in self._chosen.get(section, []):
            src, full = self._out.pair(path, COMPARE_WIDTH if section == "overview" else THUMB_WIDTH)
            if src and full:
                rows.append(dict(src=src, full=full, caption=caption, ratio=self._ratio(path)))
        return rows

    def _ratio(self, path):
        with Image.open(path) as image:
            return image.width / image.height

    @property
    def files(self):
        return self._out.files


def render(found):
    """(html, markdown lines, files, not-covered rows) of the section."""
    from . import report_components as ui

    told = conclusions(found)
    out = _Files()
    shots = told["shots"]
    shot_base = found["shots"][0].parent if "shots" in found else None
    name = lambda shot_id: Path(shot_id).name
    blocks = []
    cards = []
    features = found["shots"][1].get("features", []) if "shots" in found else []
    if features:
        cards.append(ui.kpi("一级功能", f"{len(features)}", "个", note=f"选出 {len(told['windows'])} 个主窗口", icon_name="layers"))
    if "keyframes" in found:
        keyframes = found["keyframes"][1]
        minutes = sum(r["duration"] for r in keyframes["recordings"]) / 60
        cards.append(ui.kpi("录屏画面", f"{len(keyframes['screens'])}", "个", note=f"录屏共 {minutes:.0f} 分钟", icon_name="image"))
    if "pairs" in found:
        human = sum(1 for *_, confirmed in told["matched"] if confirmed)
        cards.append(ui.kpi("已对应到主窗口", f"{len(told['matched'])}", "个", note=f"人已确认 {human} 个", icon_name="compare"))
    doubtful = sum(1 for f, _ in told["windows"] if f.get("doubts"))
    if told["windows"]:
        cards.append(ui.kpi("待人工确认的主窗口", f"{doubtful}", "个", note="见清单里的标注", icon_name="info"))
    if cards:
        blocks.append(ui.kpis(cards))
    if told["facts"]:
        blocks.append(ui.card("".join(f"<p>{ui.e(text)}</p>" for text in told["facts"]), cls="overview"))
    if told["windows"]:
        entries = []
        for feature, shot in told["windows"]:
            src, large = out.pair(shot_base / shot["image"])
            if src:
                caption = f"{feature['feature']} → {name(shot['id'])}"
                note = "；".join(t for t in (window_tag(feature), picture_tag(shot)) if t)
                entries.append(dict(src=src, full=large, caption=caption, note=note or None))
        blocks.append(ui.card(ui.thumbnails(entries, min_width=150), title=f"各功能的主窗口（{len(entries)}）", icon_name="layers"))
    if "pairs" in found:
        path = found["pairs"][0]
        page = out.comparison_page(found)
        matched = sorted(told["matched"], key=lambda m: m[0].get("firstSeen", 0))
        feature_of = {f.get("main"): f["feature"] for f in features}
        rows = [(ui.e(_clock(row.get("firstSeen"))), ui.e(feature_of.get((shots.get(chosen) or {}).get("prefab"), "—")),
                 ui.e(name(chosen)), ui.e("已确认" if human else "待确认")) for row, chosen, human in matched]
        body = [f'<p class="faint">逐个确认或改正配对：打开 <a href="{ui.e(page)}">对照页</a>。</p>'] if page else []
        if rows:
            body.append(ui.data_table(["首次出现", "功能", "主窗口", "状态"], rows, table_id="captures-pairs", fold=12))
        compares = []
        for row, chosen, _ in matched[:COMPARES_SHOWN]:
            shot = shots.get(chosen)
            frame = next((s for s in found["keyframes"][1]["screens"] if s["id"] == row["screen"]), None) if "keyframes" in found else None
            source = found["keyframes"][0].parent / frame["image"] if frame else path.parent / row["image"] if row.get("image") else None
            left, left_large = out.pair(source, COMPARE_WIDTH) if source else (None, None)
            right, right_large = out.pair(shot_base / shot["image"], COMPARE_WIDTH) if shot and shot.get("image") else (None, None)
            if left and right:
                compares.append(ui.compare(dict(src=left, full=left_large, caption=f"录屏 {_clock(row.get('firstSeen'))}"),
                                           dict(src=right, full=right_large, caption=name(chosen)),
                                           title=f"{_clock(row.get('firstSeen'))} · {name(chosen)}"))
        if compares:
            body.append(ui.grid(*compares, cols=2).replace('class="grid"', 'class="grid compares"', 1))
        blocks.append(ui.card("".join(body), title=f"录屏画面对应的主窗口（{len(matched)}）", icon_name="compare"))
    if "keyframes" in found:
        path, keyframes = found["keyframes"]
        entries = []
        for screen in keyframes["screens"][:SCREENS_SHOWN]:
            src, large = out.pair(path.parent / screen["image"])
            if src:
                entries.append(dict(src=src, full=large, caption=f"{_clock(screen['firstSeen'])} 首次出现",
                                    note=f"出现 {len(screen['segments'])} 次" if len(screen["segments"]) > 1 else None))
        more = f"，按出现顺序列出前 {SCREENS_SHOWN} 个" if len(keyframes["screens"]) > SCREENS_SHOWN else ""
        blocks.append(ui.card(ui.thumbnails(entries, min_width=110), title=f"录屏里出现过的画面（{len(keyframes['screens'])}{more}）",
                              icon_name="image"))
    if told["unseen"]:
        blocks.append(ui.card(ui.tags([name(s) for s in told["unseen"]], plain=True),
                              title=f"录屏里没见到的主窗口（{len(told['unseen'])}）", icon_name="info"))
    return (ui.stack(*blocks) if blocks else ""), markdown_lines(found, told), out.files, told["gaps"]


def markdown_lines(found, told=None):
    told = told or conclusions(found)
    name = lambda shot_id: Path(shot_id).name
    lines = ["".join(told["facts"]), ""] if told["facts"] else []
    if told["windows"]:
        lines += ["各功能的主窗口：", ""] + [f"- {f['feature']}" + (f"（{f['classes']} 个类）" if f.get("classes") else "")
                                             + f" → {name(s['id'])}" + (f"（{window_tag(f)}）" if window_tag(f) else "")
                                             for f, s in told["windows"]] + [""]
    if told["matched"]:
        lines += ["录屏画面对应的主窗口：", ""]
        lines += [f"- {_clock(row.get('firstSeen'))}：{name(chosen)}（{'已确认' if human else '待确认'}）"
                  for row, chosen, human in sorted(told["matched"], key=lambda m: m[0].get("firstSeen", 0))]
        lines.append("")
    if told["unseen"]:
        lines += ["录屏里没见到的主窗口：" + "、".join(name(s) for s in told["unseen"]), ""]
    return lines
