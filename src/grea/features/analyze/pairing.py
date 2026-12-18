"""Pair recorded screens with rendered interface pictures by computed similarity, and record who confirmed each pair.

Both sides are cut to the same aspect and shrunk to a small comparison size. A rendered picture's transparent pixels
are outside its window, so a popup is compared only where it covers the screen and the scene behind it does not count.
Four parts make the score: luminance SSIM, overlap of edges, colour histogram and a difference hash, all inside that
mask, the first two at the best of a few small shifts. A picture that covers little of the screen is lowered by a
coverage factor, since a small area looks alike by chance. A cheap first pass (hash and colour) keeps the most likely
pictures for each screen. No model takes part in scoring; people, or a model marked as such, confirm pairs afterwards.
"""

import hashlib
import html
import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from grea import __version__
from grea.contracts.analysis_captures import DECISIONS, KEYFRAMES, PAIRS, SHOTS
from grea.kernel import image_similarity as similar

WEIGHTS = dict(ssim=0.45, edges=0.25, colour=0.20, hash=0.10)
DEFAULTS = dict(compareWidth=72, aspect=750 / 1334, prefilter=30, top=3, confident=0.65, margin=0.05, ambiguous=0.55,
                shift=2, minMask=0.02, coverageKnee=0.12, coveragePower=0.2)
THUMB = 180


class PairError(Exception):
    def __init__(self, code, where, message):
        super().__init__(message)
        self.code, self.where, self.message = code, where, message


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PairError("PAIR_INPUT", str(path), f"Not readable JSON: {error}") from None


def load_shots(path):
    """(document path, [{id, prefab?, file}], canvas aspect or None) from prefab-shots.json or a folder of pictures."""
    path = Path(path).resolve()
    if path.is_dir() and not (path / "prefab-shots.json").is_file():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
        if not files:
            raise PairError("PAIR_SHOTS_EMPTY", str(path), "The folder holds no pictures")
        return path, [dict(id=p.stem, file=p) for p in files], None
    path = path / "prefab-shots.json" if path.is_dir() else path
    document = _json(path)
    if document.get("contract") != SHOTS:
        raise PairError("PAIR_SHOTS_CONTRACT", str(path), f"Expected {SHOTS}")
    rows = [dict(id=row["id"], prefab=row.get("prefab"), file=path.parent / row["image"])
            for row in document["shots"] if row.get("status") == "ok" and row.get("image")]
    canvas = document.get("canvas", {}).get("size")
    return path, rows, canvas[0] / canvas[1] if canvas else None


def load_keyframes(path):
    path = Path(path).resolve()
    path = path / "keyframes.json" if path.is_dir() else path
    document = _json(path)
    if document.get("contract") != KEYFRAMES:
        raise PairError("PAIR_KEYFRAMES_CONTRACT", str(path), f"Expected {KEYFRAMES}")
    return path, document


class _Shot:
    def __init__(self, row, size, p):
        self.id, self.prefab = row["id"], row.get("prefab")
        with Image.open(row["file"]) as image:
            image.load()
            fitted = similar.fit(image, size[0] / size[1])
            small = fitted.convert("RGBA").resize(size, Image.Resampling.BOX)
        self.mask = similar.mask_of(small, size)
        self.share = similar.share(self.mask)
        self.usable = self.share >= p["minMask"]
        self.flat = similar.flatten(small, self.mask)
        self.hash = similar.dhash(self.flat)
        self.colour = similar.colour_histogram(self.flat, self.mask)
        self.key = hashlib.sha256(self.mask.tobytes()).hexdigest()
        self.thumb = row["file"]


class _Screen:
    def __init__(self, row, base, size):
        self.row = row
        self.file = base / row["image"]
        with Image.open(self.file) as image:
            self.small = similar.fit(image.convert("RGB"), size[0] / size[1]).resize(size, Image.Resampling.BOX)
        self.cache = {}

    def masked(self, shot):
        """(hash, colour histogram) of this screen inside the shot's mask, shared by shots with the same mask."""
        if shot.key not in self.cache:
            flat = similar.flatten(self.small, shot.mask)
            self.cache[shot.key] = (similar.dhash(flat), similar.colour_histogram(self.small, shot.mask))
        return self.cache[shot.key]


def _quick(screen, shot):
    code, colour = screen.masked(shot)
    return 0.5 * (1 - similar.hamming(code, shot.hash) / 64) + 0.5 * similar.histogram_overlap(colour, shot.colour)


def _full(screen, shot, p):
    code, colour = screen.masked(shot)
    best = None
    steps = sorted({-p["shift"], 0, p["shift"]}) if p["shift"] else [0]
    for dx in steps:
        for dy in steps:
            moved = similar.shifted(screen.small, dx, dy)
            value = similar.ssim(moved, shot.flat, shot.mask)
            if best is None or value > best[0] + 1e-9:
                best = (value, dx, dy, moved)
    value, dx, dy, moved = best
    parts = dict(ssim=round(value, 4), edges=round(similar.edge_overlap(moved, shot.flat, shot.mask), 4),
                 colour=round(similar.histogram_overlap(colour, shot.colour), 4),
                 hash=round(1 - similar.hamming(code, shot.hash) / 64, 4))
    # A picture that covers little of the screen can look alike by chance: below the knee its score is lowered.
    parts["coverage"] = round(min(1.0, shot.share / p["coverageKnee"]) ** p["coveragePower"], 4)
    score = sum(WEIGHTS[k] * parts[k] for k in WEIGHTS) * parts["coverage"]
    return dict(shot=shot.id, score=round(min(1.0, score), 4), parts=parts, shift=[dx, dy],
                **({"prefab": shot.prefab} if shot.prefab else {}))


def verdict(candidates, p):
    if not candidates or candidates[0]["score"] < p["ambiguous"]:
        return "unmatched"
    first = candidates[0]["score"]
    second = candidates[1]["score"] if len(candidates) > 1 else 0.0
    return "confident" if first >= p["confident"] and first - second >= p["margin"] else "ambiguous"


def _thumb(source, target, flatten=False):
    with Image.open(source) as image:
        image.load()
        if flatten:
            image = similar.flatten(image, background=(150, 150, 150))
        image = image.convert("RGB")
        image.thumbnail((THUMB, THUMB * 3))
        image.save(target, quality=85)


def _summary(screens, shots):
    counts = dict(screens=len(screens), shots=shots, confident=0, ambiguous=0, unmatched=0, confirmed=0, rejected=0,
                  modelDecided=0, undecided=0)
    for row in screens:
        counts[row["verdict"]] += 1
        decision = row.get("decision")
        if not decision:
            counts["undecided"] += 1
        elif decision["by"] == "model":
            counts["modelDecided"] += 1
        else:
            counts["confirmed" if decision["shot"] else "rejected"] += 1
    return counts


def pair(keyframes, shots, output, thumbnails=True, **options):
    """Return the pairs document; with ``thumbnails`` also write thumbs/ into ``output`` for compare.html."""
    started = time.monotonic()
    p = dict(DEFAULTS, **{k: v for k, v in options.items() if v is not None})
    keyframes_path, document = load_keyframes(keyframes)
    shots_path, shot_rows, aspect = load_shots(shots)
    p["aspect"] = round(aspect or p["aspect"], 6)
    size = (int(p["compareWidth"]), max(8, round(p["compareWidth"] / p["aspect"])))
    prepared = [_Shot(row, size, p) for row in shot_rows]
    usable = [shot for shot in prepared if shot.usable]
    screens = [_Screen(row, keyframes_path.parent, size) for row in document["screens"]]
    shots_best = {shot.id: dict(shot=shot.id, score=0.0, screen=None, **({"prefab": shot.prefab} if shot.prefab else {}))
                  for shot in usable}
    rows = []
    for screen in screens:
        quick = sorted(usable, key=lambda shot: (-_quick(screen, shot), shot.id))[:int(p["prefilter"])]
        scored = sorted((_full(screen, shot, p) for shot in quick), key=lambda row: (-row["score"], row["shot"]))
        for row in scored:
            best = shots_best[row["shot"]]
            if row["score"] > best["score"]:
                best.update(score=row["score"], screen=screen.row["id"])
        candidates = scored[:int(p["top"])]
        rows.append(dict(screen=screen.row["id"], image=f"thumbs/{screen.row['id']}.jpg",
                         firstSeen=screen.row["firstSeen"], seconds=screen.row["seconds"],
                         verdict=verdict(candidates, p), candidates=candidates))
    names = {}
    if thumbnails:
        thumbs = output / "thumbs"
        thumbs.mkdir()
        for screen in screens:
            _thumb(screen.file, thumbs / f"{screen.row['id']}.jpg")
        for index, shot in enumerate(prepared):
            names[shot.id] = f"thumbs/shot-{index:05d}.jpg"
            _thumb(shot.thumb, output / names[shot.id], flatten=True)
    follow = [dict(code="PAIR_SHOT_EMPTY", message="Pictures with almost no opaque pixels were left out",
                   count=len(prepared) - len(usable), details=[s.id for s in prepared if not s.usable][:20])] \
        if len(usable) < len(prepared) else []
    status = "ok" if rows and usable else "not_checked"
    if not rows:
        follow.append(dict(code="PAIR_NO_SCREENS", message="The keyframes hold no recorded screen"))
    if not usable:
        follow.append(dict(code="PAIR_NO_SHOTS", message="No usable interface picture"))
    result = dict(contract=PAIRS, greaVersion=__version__, status=status, generatedUtc=_now(),
                  keyframes=dict(path=str(keyframes_path), sha256=_digest(keyframes_path)),
                  shots=dict(path=str(shots_path), sha256=_digest(shots_path) if shots_path.is_file() else
                             hashlib.sha256("\n".join(r["id"] for r in shot_rows).encode()).hexdigest(),
                             count=len(prepared)),
                  parameters=dict(p, weights=WEIGHTS, compareSize=list(size), thumbs=names),
                  screens=rows, shotsBest=sorted(shots_best.values(), key=lambda row: (-row["score"], row["shot"])),
                  summary=_summary(rows, len(prepared)), followUps=follow,
                  limitations=["分数只说明画面像不像，不说明是同一个界面；配对以人确认为准。",
                               "编辑器截图是静态的第一帧，动画、粒子和运行时才填的数据不在截图里。"],
                  timings=dict(seconds=round(time.monotonic() - started, 2)))
    return result


def write(output, document):
    """pairs.json, then compare.html that carries the digest of exactly that pairs.json."""
    data = (json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    (output / "pairs.json").write_bytes(data)
    (output / "compare.html").write_text(page(document, hashlib.sha256(data).hexdigest()), encoding="utf-8",
                                         newline="\n")


VERDICT = {"confident": "很像", "ambiguous": "需要看", "unmatched": "没找到"}
ORDER = {"ambiguous": 0, "confident": 1, "unmatched": 2}
STYLE = """
body{margin:0;font:14px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f5f7fa}
main{max-width:1200px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 6px}.muted{color:#5b6475}
table{border-collapse:collapse;width:100%;background:#fff}td,th{border-bottom:1px solid #dde2ea;padding:8px;vertical-align:top;text-align:left}
img{width:120px;border:1px solid #dde2ea;display:block}.c{display:flex;gap:10px}.c label{display:block;width:132px;font-size:12px}
.tag{display:inline-block;padding:0 6px;border-radius:9px;font-size:12px;border:1px solid currentColor}
.confident{color:#1f7a4d}.ambiguous{color:#9a6700}.unmatched{color:#a33}.bar{position:sticky;top:0;background:#fff;padding:10px;
border-bottom:2px solid #dde2ea;display:flex;gap:12px;align-items:center;z-index:1}button{font:inherit;padding:4px 12px}
.strip{display:flex;gap:4px;overflow-x:auto;margin:10px 0}.strip img{width:48px}
"""
SCRIPT = """
function choices(){var rows=[];document.querySelectorAll('tr[data-screen]').forEach(function(tr){
 var c=tr.querySelector('input[type=radio]:checked');if(!c||c.value==='__skip')return;
 var note=tr.querySelector('input[type=text]').value;var row={screen:tr.dataset.screen,shot:c.value==='__none'?null:c.value,by:'human'};
 if(note)row.note=note;rows.push(row);});return rows;}
function count(){document.getElementById('n').textContent=choices().length;}
function acceptConfident(){document.querySelectorAll('tr[data-verdict=confident]').forEach(function(tr){
 var c=tr.querySelector('input[type=radio]:checked');if(!c||c.value==='__skip'){var f=tr.querySelector('input[data-rank="0"]');if(f)f.checked=true;}});count();}
function exportDecisions(){var doc={contract:CONTRACT,pairsSha256:DIGEST,decisions:choices()};
 var a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(doc,null,1)],{type:'application/json'}));
 a.download='decisions.json';a.click();}
document.addEventListener('change',count);
"""


def _clock(seconds):
    seconds = int(round(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


def page(document, digest):
    """The page a person confirms pairs on: one row per recorded screen, the closest pictures and how alike they look."""
    e = lambda value: html.escape("" if value is None else str(value))
    thumbs = document["parameters"].get("thumbs", {})
    s = document["summary"]
    short = lambda shot_id: shot_id.rsplit("/", 1)[-1]
    body = [f"<!doctype html><html lang=zh-CN><meta charset=utf-8><title>界面与录屏对照</title><style>{STYLE}</style><main>",
            "<h1>界面与录屏对照</h1>",
            f"<p class=muted>录屏里有 {s['screens']} 个不同的画面，工程里有 {s['shots']} 张界面截图。每行左边是录屏画面，"
            "右边是最像它的几张截图，百分比是两张图看起来有多像，只用来排序。请选出对应的截图；都不对就选“都不是”，"
            "拿不准就跳过。需要看的放在最前面。</p>",
            '<div class=strip>' + "".join(f'<a href="#{e(r["screen"])}"><img src="{e(r["image"])}" title="{_clock(r.get("firstSeen"))}"></a>'
                                          for r in sorted(document["screens"], key=lambda r: r.get("firstSeen", 0))) + "</div>",
            '<div class=bar><button onclick="acceptConfident()">“很像”的都选第一张</button>'
            '<button onclick="exportDecisions()">导出选择</button>'
            '<span class=muted>已选 <b id=n>0</b> 行。导出的 decisions.json 交给 <code>grea analyze confirm-pairs</code>。</span></div>',
            "<table><tr><th>录屏画面</th><th>最像的截图</th><th>选择</th></tr>"]
    for row in sorted(document["screens"], key=lambda r: (ORDER[r["verdict"]], r.get("firstSeen", 0))):
        decision = row.get("decision") or {}
        chosen = decision.get("shot", "__skip") if decision else "__skip"
        chosen = "__none" if decision and chosen is None else chosen
        name = f"pick-{row['screen']}"
        cells = []
        for rank, candidate in enumerate(row["candidates"]):
            checked = " checked" if candidate["shot"] == chosen else ""
            cells.append(f'<label title="{e(candidate["shot"])}"><img src="{e(thumbs.get(candidate["shot"], ""))}">'
                         f'<input type=radio name="{e(name)}" value="{e(candidate["shot"])}" data-rank="{rank}"{checked}> '
                         f'{e(short(candidate["shot"]))}<br>像 <b>{candidate["score"] * 100:.0f}%</b></label>')
        by = f'<br><span class=muted>已由{"人" if decision.get("by") == "human" else "模型"}选过</span>' if decision else ""
        body.append(
            f'<tr id="{e(row["screen"])}" data-screen="{e(row["screen"])}" data-verdict="{e(row["verdict"])}">'
            f'<td><img src="{e(row["image"])}"><span class="tag {e(row["verdict"])}">{VERDICT[row["verdict"]]}</span>'
            f'<br><span class=muted>{_clock(row.get("firstSeen"))} 首次出现，共 {row.get("seconds", 0):.0f} 秒</span>{by}</td>'
            f'<td><div class=c>{"".join(cells) or "<span class=muted>没有相近的截图</span>"}</div></td>'
            f'<td><label><input type=radio name="{e(name)}" value="__none"{" checked" if chosen == "__none" else ""}> 都不是</label>'
            f'<label><input type=radio name="{e(name)}" value="__skip"{" checked" if chosen == "__skip" else ""}> 跳过</label>'
            f'<input type=text placeholder="备注" value="{e(decision.get("note", ""))}"></td></tr>')
    unseen = [row for row in document.get("shotsBest", []) if row["score"] < document["parameters"]["ambiguous"]]
    body.append(f"</table><h2>录屏里没见到的界面（{len(unseen)}）</h2><div class=strip>")
    body += [f'<img src="{e(thumbs.get(row["shot"], ""))}" title="{e(short(row["shot"]))}">' for row in unseen]
    body.append(f"</div></main><script>var CONTRACT={json.dumps(DECISIONS)},DIGEST={json.dumps(digest)};{SCRIPT}count();</script></html>")
    return "\n".join(body) + "\n"


def confirm(pairs_path, decisions_path, output):
    """Copy the pairing to ``output`` with the decisions recorded next to the scores."""
    pairs_path = Path(pairs_path).resolve()
    pairs_path = pairs_path / "pairs.json" if pairs_path.is_dir() else pairs_path
    document = _json(pairs_path)
    if document.get("contract") != PAIRS:
        raise PairError("PAIR_CONTRACT", str(pairs_path), f"Expected {PAIRS}")
    decisions = _json(decisions_path)
    if decisions.get("contract") != DECISIONS:
        raise PairError("PAIR_DECISIONS_CONTRACT", str(decisions_path), f"Expected {DECISIONS}")
    if decisions.get("pairsSha256") != _digest(pairs_path):
        raise PairError("PAIR_DECISIONS_STALE", str(decisions_path),
                        "The decisions were made on another pairs.json; open its compare.html and export again")
    screens = {row["screen"]: row for row in document["screens"]}
    known = set(document["parameters"].get("thumbs", {}))
    for row in decisions["decisions"]:
        if row["screen"] not in screens:
            raise PairError("PAIR_DECISION_SCREEN", row["screen"], "Not a screen of this pairing")
        if row["shot"] is not None and row["shot"] not in known:
            raise PairError("PAIR_DECISION_SHOT", str(row["shot"]), "Not an interface picture of this pairing")
        if row.get("by") not in ("human", "model"):
            raise PairError("PAIR_DECISION_BY", row["screen"], "by must be human or model")
        current = screens[row["screen"]].get("decision")
        # A person's decision is not replaced by a model's.
        if current and current["by"] == "human" and row["by"] == "model":
            continue
        screens[row["screen"]]["decision"] = {k: row[k] for k in ("shot", "by", "note") if k in row}
    document["summary"] = _summary(document["screens"], document["shots"]["count"])
    document["generatedUtc"] = _now()
    shutil.copytree(pairs_path.parent / "thumbs", output / "thumbs")
    write(output, document)
    return document
