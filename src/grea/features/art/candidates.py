"""Check pictures that came back for a request, before any of them touches the project.

Every picture is measured against the original it replaces: size, transparency, where the subject sits, whether a panel
still stretches, where it comes from, and that it is not an original again. What passes is written once more as the PNG
the project will get.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from grea import __version__
from grea.contracts.art import BLOCK, REVIEW
from grea.contracts.art_replacement import CHECK, METHODS, PROVENANCE_REQUIRED, REQUEST, REQUEST_DOCUMENT, RESULT, RESULT_DOCUMENT
from grea.kernel import image_fingerprint as marks, image_similarity as similar
from grea.kernel.errors import fail
from grea.kernel.io import inside, read, sha

from . import sprites
from .library import Library, read_document
from .request import meta_of, read_inventory, root_of

PIXELS, BYTES = 40_000_000, 64 * 1024**2
MARGIN, MARGIN_PIXELS = 0.05, 2  # how far each visible edge may move: share of the side, but never less than this
STATE_PIXELS = 2  # the pictures of one button may move against each other by this much
STRETCH = 6.0  # mean colour change along the stretched direction from which a pattern shows
SOLID = 0.8  # share of the original's opacity the middle of a panel has to keep
OPAQUE = 128
UNKNOWN = {"", "unknown", "未知", "none", "n/a", "todo"}


def finding(code, level, message):
    return dict(code=code, level=level, message=message)


def cut_sides(image, wanted):
    """Sides where the subject runs into the canvas although the original kept away from it."""
    alpha = image.getchannel("A").point(lambda v: 255 if v >= OPAQUE else 0)
    width, height = image.size
    sides = (("左", (0, 0, 1, height), wanted[0]), ("上", (0, 0, width, 1), wanted[1]), ("右", (width - 1, 0, width, height), width - wanted[2]),
             ("下", (0, height - 1, width, height), height - wanted[3]))
    return [name for name, line, gap in sides if gap >= 2 and alpha.crop(line).getbbox()]


def stretch_change(image, border):
    """How much a nine-slice picture changes along the direction it is stretched in: (horizontally, vertically), 0..255.
    None for a direction that has no border, where the picture is not cut."""
    left, bottom, right, top = (round(value) for value in border)
    width, height = image.size
    flat = similar.flatten(image)
    alpha = image.getchannel("A")

    def change(box, size):
        if box[2] - box[0] < 2 or box[3] - box[1] < 1:
            return 0.0
        worst = 0.0
        for layer in (flat.crop(box), alpha.crop(box)):
            even = layer.resize(size(layer), Image.Resampling.BOX).resize(layer.size)
            # A pattern touches part of the strip only, so the worst of a few bands counts, not the mean of all.
            difference = ImageChops.difference(layer, even)
            bands = difference.resize((1, 8) if size(layer)[0] == 1 else (8, 1), Image.Resampling.BOX)
            worst = max(worst, *(high for _, high in (bands.getextrema() if layer.mode == "RGB" else [bands.getextrema()])))
        return float(worst)

    across = change((left, 0, width - right, height), lambda layer: (1, layer.height)) if left + right else None
    down = change((0, top, width, height - bottom), lambda layer: (layer.width, 1)) if top + bottom else None
    return across, down


def filling(image, border):
    """Mean opacity 0..255 of the middle of a nine-slice picture, the part that becomes the area of a panel. Only what
    lies inside the visible part counts: a panel that is too low is not hollow."""
    left, bottom, right, top = (round(value) for value in border)
    box = marks.visible_box(image) or (0, 0, *image.size)
    left, top, right, low = max(left, box[0]), max(top, box[1]), min(image.width - right, box[2]), min(image.height - bottom, box[3])
    return ImageStat.Stat(image.getchannel("A").crop((left, top, max(left + 1, right), max(top + 1, low)))).mean[0]


def _widen(image, width, head, tail):
    """The picture at another width: its first ``head`` and last ``tail`` columns stay, the middle is resampled."""
    if width == image.width or head + tail >= min(width, image.width):
        return image
    canvas = Image.new("RGBA", (width, image.height))
    canvas.paste(image.crop((0, 0, head, image.height)), (0, 0))
    canvas.paste(image.crop((head, 0, image.width - tail, image.height)).resize((width - head - tail, image.height), Image.Resampling.LANCZOS), (head, 0))
    canvas.paste(image.crop((image.width - tail, 0, image.width, image.height)), (width - tail, 0))
    return canvas


def place(image, width, height, box, border):
    """(picture, whether its middle was stretched) with the transparent margin cut off and the rest, as large as fits, in
    the middle of the visible part ``box``; (None, False) when it would have to grow. The middle of a nine-slice picture
    is made to be stretched, so there another proportion is made up for in the directions the engine stretches as well."""
    found = marks.visible_box(image)
    if found is None:
        return None, False
    cut = image.crop(found)
    room = box[2] - box[0], box[3] - box[1]
    left, bottom, right, top = (round(value) for value in border)
    across, down = room[0] / cut.width, room[1] / cut.height
    sideways, upright = left + right > 0, top + bottom > 0
    scale = max(across, down) if sideways and upright else down if sideways else across if upright else min(across, down)
    if scale > 1:
        return None, False
    cut = cut.resize((max(1, round(cut.width * scale)), max(1, round(cut.height * scale))), Image.Resampling.LANCZOS)
    size = cut.size
    if sideways and abs(cut.width - room[0]) > 1:
        cut = _widen(cut, room[0], max(0, left - box[0]), max(0, right - (width - box[2])))
    if upright and abs(cut.height - room[1]) > 1:
        turned = _widen(cut.transpose(Image.Transpose.TRANSPOSE), room[1], max(0, top - box[1]), max(0, bottom - (height - box[3])))
        cut = turned.transpose(Image.Transpose.TRANSPOSE)
    canvas = Image.new("RGBA", (width, height))
    canvas.paste(cut, (box[0] + (room[0] - cut.width) // 2, box[1] + (room[1] - cut.height) // 2))
    return canvas, cut.size != size


def fitted(image, row, fit):
    """(picture at the size of the original or None, finding or None)."""
    width, height, box = row["width"], row["height"], row["visibleBox"]
    got = f"要 {width}×{height}，收到 {image.width}×{image.height}，"
    refuse = lambda reason: (None, finding("SIZE", "reject", got + reason))
    if fit == "visible" and box:
        placed, stretched = place(image, width, height, box, row["border"])
        if placed is None:
            return refuse("主体比原图小，放大会变糊，请重新出图")
        return placed, finding("FITTED", "remind", "主体的比例和原图不同，拉伸了九宫格的中间来补足") if stretched else None
    if image.size == (width, height):
        return image, None
    if image.width < width or image.height < height:
        return refuse("比原图小，请按要求的尺寸或更大的尺寸出图")
    if abs(image.height * width / image.width - height) > 1 and abs(image.width * height / image.height - width) > 1:
        return refuse("宽高比不同，请重新裁切")
    return image.resize((width, height), Image.Resampling.LANCZOS), None


def provenance_findings(provenance):
    provenance = provenance or {}
    missing = [name for name in PROVENANCE_REQUIRED if str(provenance.get(name, "")).strip().lower() in UNKNOWN]
    found = []
    if missing:
        found.append(finding("PROVENANCE", "reject", "缺少来源或授权记录：" + "、".join(missing)))
    if "method" not in missing and provenance["method"] not in METHODS:
        found.append(finding("PROVENANCE", "reject", f"method 只能是 {'、'.join(METHODS)}，收到 {provenance['method']}"))
    if provenance.get("method") == "ai" and (absent := [name for name in ("tool", "model") if str(provenance.get(name, "")).strip().lower() in UNKNOWN]):
        found.append(finding("PROVENANCE", "reject", "AI 出的图要写明工具和模型，缺少：" + "、".join(absent)))
    return found


def original_findings(image, library):
    """(findings, likeness to the closest original)."""
    mark = marks.take(image)
    if mark is None or mark.check == "none":
        return [], None
    path = lambda ident: library.originals[ident]["files"][0]["path"]
    if ident := library.pixels.get(mark.pixels):
        return [finding("ORIGINAL", "reject", f"这就是原图，像素和 {path(ident)} 相同")], 1.0
    if mark.check != "likeness" or not (best := library.index.best(mark)):
        return [], None
    score, ident = best[0]
    if score >= BLOCK:
        return [finding("ORIGINAL", "reject", f"和原图 {path(ident)} 几乎一样（相似度 {score:.2f}）")], score
    if score >= REVIEW:
        return [finding("ORIGINAL", "confirm", f"和原图 {path(ident)} 相近（相似度 {score:.2f}），由人确认是不是描摹或改色")], score
    return [], score


def form_findings(image, row, original):
    """What differs from the original in transparency, position, edge and stretching."""
    found, (width, height) = [], image.size
    box, wanted = marks.visible_box(image), row["visibleBox"]
    if box is None:
        return [finding("TRANSPARENT", "reject", "整张图都是透明的")]
    clear = image.getchannel("A").getextrema()[0]
    if row["alpha"] and clear == 255:
        found.append(finding("TRANSPARENT", "reject", "原图有透明部分，这张图没有，背景要抠掉"))
    elif not row["alpha"] and clear < 255:
        found.append(finding("TRANSPARENT", "remind", "原图不透明，这张图有透明像素，界面里会露出后面的内容"))
    if wanted:
        limits = [max(MARGIN_PIXELS, MARGIN * side) for side in (width, height, width, height)]
        moved = [new - old for new, old in zip(box, wanted)]
        if any(abs(value) > limit for value, limit in zip(moved, limits)):
            across, down = (moved[0] + moved[2]) / 2, (moved[1] + moved[3]) / 2
            parts = [f"偏{'右' if across > 0 else '左'} {abs(across):.0f} 像素"] * (abs(across) > limits[0] / 2)
            parts += [f"偏{'下' if down > 0 else '上'} {abs(down):.0f} 像素"] * (abs(down) > limits[1] / 2)
            size, old = (box[2] - box[0], box[3] - box[1]), (wanted[2] - wanted[0], wanted[3] - wanted[1])
            found.append(finding("MARGIN", "remind", f"主体{'、'.join(parts) + '，' if parts else ''}大小 {size[0]}×{size[1]}，原图 {old[0]}×{old[1]}，"
                                 "界面里会不居中或偏大偏小"))
        if row["alpha"] and (cut := cut_sides(image, wanted)):
            found.append(finding("EDGE", "remind", f"主体碰到了画布的{'、'.join(cut)}边，可能被裁断"))
    if original is not None:
        if any(row["border"]):
            new, old = filling(image, row["border"]), filling(original, row["border"])
            if new < old * SOLID:
                found.append(finding("HOLLOW", "reject", f"面板中间是空的（不透明度 {new / 255:.0%}，原图 {old / 255:.0%}），可能是抠图时把底色一起抠掉了"))
            for name, new, old in zip(("横向", "纵向"), stretch_change(image, row["border"]), stretch_change(original, row["border"])):
                if new is not None and new > max(STRETCH, old * 1.25):
                    found.append(finding("STRETCH", "remind", f"{name}拉伸的部分有图案（变化 {new:.0f}，原图 {old:.0f}），拉伸后会变形"))
    return found


def examine(path, entry, row, original, library, provenance):
    """(picture for the project or None, findings, likeness, size received) of one returned file."""
    found = provenance_findings(provenance)
    if not path.is_file():
        return None, [finding("FILE", "reject", "结果目录里没有这个文件")], None, None
    if path.stat().st_size > BYTES:
        return None, [finding("FILE", "reject", "文件超过 64 MB")], None, None
    if sha(path.read_bytes()) != entry["sha256"]:
        return None, [finding("FILE", "reject", "文件内容和 result.json 记录的校验值不一致")], None, None
    try:
        with Image.open(path) as opened:
            if opened.format != "PNG" or getattr(opened, "n_frames", 1) != 1:
                return None, [finding("FILE", "reject", f"要静态 PNG，收到 {opened.format or '未知格式'}")], None, None
            if opened.width * opened.height > PIXELS:
                return None, [finding("FILE", "reject", "图片超过 4000 万像素")], None, None
            image = opened.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None, [finding("FILE", "reject", "图片读不出")], None, None
    final, note = fitted(image, row, entry.get("fit", "canvas"))
    # An original sent back at another size is refused for that, not only for its size.
    likeness_found, likeness = original_findings(final or image, library)
    found += [*likeness_found, *([note] if note else [])]
    if final is None:
        return None, found, likeness, image.size
    return final, [*found, *form_findings(final, row, original)], likeness, image.size


def _states(rows, documents):
    """Refuse a whole set of button pictures when one of it is missing or its subject sits elsewhere."""
    for ident, row in rows.items():
        item = documents[ident]
        for other in row["states"]:
            partner = documents.get(other["id"])
            if partner is None:
                continue
            if partner["verdict"] != "accepted":
                item.setdefault("findings", []).append(finding("STATES", "reject", f"同一个按钮的 {other['state']} 图 {other['id']} 没有通过，整套一起退回"))
            elif item["verdict"] == "accepted":
                moved = [abs((a - b) - (c - d)) for a, b, c, d in
                         zip(item["_box"], partner["_box"], row["visibleBox"], rows[other["id"]]["visibleBox"])]
                if (row["width"], row["height"]) == (rows[other["id"]]["width"], rows[other["id"]]["height"]) and max(moved) > STATE_PIXELS:
                    item.setdefault("findings", []).append(finding("STATES", "reject", f"和同一个按钮的 {other['state']} 图 {other['id']} 主体位置不一致，"
                                                                   f"最多差 {max(moved):.0f} 像素，按下时会跳动"))
    for item in documents.values():
        if any(row["code"] == "STATES" for row in item.get("findings", ())):
            item["verdict"] = "rejected"


def check(args, output):
    inventory_path, inventory = read_inventory(args.inventory)
    library = Library(args.library)
    request_path, result_path = (Path(value) / name if Path(value).is_dir() else Path(value)
                                 for value, name in ((args.request, "request.json"), (args.result, "result.json")))
    request = read_document(request_path, REQUEST, REQUEST_DOCUMENT, "ART_REQUEST")
    result = read_document(result_path, RESULT, RESULT_DOCUMENT, "ART_RESULT")
    if result["batch"] != request["batch"]:
        fail("ART_RESULT_BATCH", result["batch"], f"结果写的批次和请求不同，请求是 {request['batch']}。")
    root, pictures = root_of(inventory, args.project), {item["id"]: item for item in inventory["items"] if item["kind"] == "image"}
    rows = {row["id"]: row for row in request["items"]}
    answers = {}
    for row in result["items"]:
        if row["id"] not in rows or row["id"] in answers:
            fail("ART_RESULT_ITEM", row["id"], "结果里有请求之外的图，或同一个编号出现了两次。")
        answers[row["id"]] = row
    picks = dict(value.partition("=")[::2] for value in args.pick or ())
    if unknown := next((ident for ident, number in picks.items() if ident not in answers or not number.isdigit() or not 1 <= int(number) <= len(answers[ident]["files"])), None):
        fail("ART_PICK", unknown, "--pick 写成 编号=第几张，从 1 开始，例如 art-0123456789abcdef=2。")
    folder = output / "accepted"
    folder.mkdir()

    def work(ident):
        row, item = rows[ident], pictures.get(ident)
        if item is None:
            fail("ART_REQUEST_ITEM", ident, "请求里的编号不在清单里，请求和清单不是同一份。")
        # The sizes asked for must still be the ones of the list: whoever edits a request cannot loosen the check.
        row = dict(row, **{name: item["picture"][name] for name in ("width", "height", "alpha", "visibleBox", "border")})
        files = []
        for file in item["files"]:
            meta, path = meta_of(root, file["path"]), root / file["path"]
            if not path.is_file() or (problem := sprites.unsupported(file["path"], meta)):
                fail("ART_PROJECT_FILE", file["path"], f"工程里的这张图现在不能替换：{'文件不见了' if not path.is_file() else problem}。")
            files.append(dict(path=file["path"], guid=file["guid"], sha256=sha(path.read_bytes())))
        document = dict(id=ident, verdict="missing", files=files, tried=[], purpose=row["purpose"])
        if ident not in answers:
            return document
        answer, original = answers[ident], None
        if files[0]["sha256"] == item["files"][0]["sha256"]:
            with Image.open(root / files[0]["path"]) as opened:
                original = opened.convert("RGBA")
        document.update(verdict="rejected", provenance=answer.get("provenance", {}))
        entries, best = [answer["files"][int(picks[ident]) - 1]] if ident in picks else answer["files"], None
        for entry in entries:
            path = inside(result_path.parent.resolve(), entry["path"])
            final, found, likeness, size = examine(path, entry, row, original, library, answer.get("provenance"))
            document["tried"].append(dict(path=entry["path"], findings=found, **({"likeness": likeness} if likeness is not None else {})))
            # Of several versions the one with the least to say about is taken, the earlier one when they are even.
            if final is None or any(value["level"] == "reject" for value in found) or best is not None and len(found) >= best:
                continue
            best, target = len(found), folder / f"{ident}.png"
            final.save(target, optimize=True)
            document.update(verdict="accepted", findings=found, _box=marks.visible_box(final),
                            picked=dict(path=f"accepted/{target.name}", sha256=sha(target.read_bytes()),
                                        source=dict(path=entry["path"], sha256=entry["sha256"], width=size[0], height=size[1])))
        return document

    with ThreadPoolExecutor(4) as pool:
        documents = {document["id"]: document for document in pool.map(work, rows)}
    _states(rows, documents)
    for document in documents.values():
        document.pop("_box", None)
        if document["verdict"] != "accepted" and (picked := document.pop("picked", None)):
            (output / picked["path"]).unlink()
    items = list(documents.values())
    counts = {name: sum(item["verdict"] == name for item in items) for name in ("accepted", "rejected", "missing")}
    levels = [value["level"] for item in items if item["verdict"] == "accepted" for value in item["findings"]]
    counts.update(confirm=levels.count("confirm"), reminders=levels.count("remind"))
    status = "ok" if counts["accepted"] == len(items) else "partial" if counts["accepted"] else "rejected"
    return dict(contract=CHECK, greaVersion=__version__, status=status, generatedUtc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                batch=request["batch"], project=dict(path=str(root)),
                inputs=dict(inventory=sha(read(inventory_path, 512 * 1024**2)), library=library.sha256, request=sha(read(request_path)), result=sha(read(result_path))),
                counts=counts, items=items,
                limitations=["来源和授权只检查有没有填写，不判断是否有效。", "改色、描摹、翻转或重绘的原图可能认不出，由人在对照页里看。"])
