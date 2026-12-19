"""One batch of pictures to draw, as a folder that can be handed to a person, a script or a service.

It holds sizes, uses and the style document. The originals, file names and features of the game stay out of it; a person
can allow the originals for one batch, and the request then says who did.
"""

import shutil
from pathlib import Path

from jsonschema import Draft202012Validator
from PIL import Image

from grea.contracts.art import INVENTORY, INVENTORY_DOCUMENT
from grea.contracts.art_replacement import CHECK, CHECK_DOCUMENT, REQUEST, REQUEST_DOCUMENT
from grea.kernel import image_fingerprint as marks, unity_prefab_refs as refs
from grea.kernel.errors import fail
from grea.kernel.io import load, read, sha, write_json

from . import confirm, sprites
from .library import read_document

ICON = 256


def read_inventory(path):
    path = Path(path)
    path = path / "inventory.json" if path.is_dir() else path
    return path, read_document(path, INVENTORY, INVENTORY_DOCUMENT, "ART_INVENTORY")


def root_of(document, project=None):
    root = Path(project or document["project"]["path"]).resolve()
    if not (root / "Assets").is_dir():
        fail("ART_PROJECT", root, "找不到清单里的工程。工程移动过时用 --project 指定。")
    return root


def meta_of(root, path):
    meta = root / (path + ".meta")
    return meta.read_text(encoding="utf-8", errors="replace") if meta.is_file() else None


def kind_of(picture):
    if any(picture["border"]):
        return "panel"
    if not picture["alpha"]:
        return "background"
    return "icon" if max(picture["width"], picture["height"]) <= ICON else "picture"


def interface_pictures(root, prefabs, items):
    """Ids of the pictures the named Prefabs use, nested Prefabs included."""
    index = refs.guid_index(root, ("Assets", "Packages"))
    owner = {file["guid"]: item["id"] for item in items for file in item["files"] if file.get("guid")}
    found, pending, seen = [], [], set()
    for prefab in prefabs:
        if not (root / prefab).is_file() or not prefab.endswith(".prefab"):
            fail("ART_INTERFACE", prefab, "工程里没有这个 Prefab。写工程内的路径，例如 Assets/Game/UI/Shop.prefab。")
        pending.append(prefab)
    while pending:
        path = pending.pop(0)
        if path in seen or not (root / path).is_file():
            continue
        seen.add(path)
        facts = refs.read_prefab(root / path)
        found += [owner[guid] for guid in facts["pictures"] if guid in owner]
        pending += [index[guid] for guid in facts["nested"] if guid in index]
    return list(dict.fromkeys(found))


def states(root, items, chosen):
    """{id: [{id, state}]} of buttons that swap their picture, for the chosen items: every member of a set names the others."""
    owner = {file["guid"]: item["id"] for item in items for file in item["files"] if file.get("guid")}
    sets = {}
    for path in sorted({prefab for item in items if item["id"] in chosen for prefab in item["use"].get("examples", ()) if prefab.endswith(".prefab")}):
        if not (root / path).is_file():
            continue
        for normal, others in refs.state_pictures((root / path).read_text(encoding="utf-8", errors="replace")):
            members = {"normal": owner.get(normal), **{name: owner.get(guid) for name, guid in others.items()}}
            members = {name: ident for name, ident in members.items() if ident}
            if len(set(members.values())) > 1:
                for ident in members.values():
                    sets.setdefault(ident, {}).update({other: name for name, other in members.items() if other != ident})
    return {ident: [dict(id=other, state=name) for other, name in sorted(rows.items(), key=lambda row: (row[1], row[0]))] for ident, rows in sets.items()}


def _purposes(path):
    if not path:
        return {}
    document = load(read(path))
    if not isinstance(document, dict) or not all(isinstance(value, str) for value in document.values()):
        fail("ART_PURPOSES", path, '用途文件写成 {"art-编号": "关闭按钮"}。')
    return document


def _style(style, references, inventory, output, allowed):
    """Copy the style document and its pictures; an original among them would leave the project unnoticed."""
    style = Path(style)
    if not style.is_file():
        fail("ART_STYLE", style, "找不到风格说明。")
    originals = {item["picture"]["pixels"] for item in inventory["items"] if item["kind"] == "image"}
    for path in map(Path, references):
        try:
            with Image.open(path) as image:
                pixels = marks.visible_hash(image)
        except (OSError, ValueError, Image.DecompressionBombError):
            fail("ART_STYLE_REFERENCE", path, "参考图读不出。")
        if pixels in originals and not allowed:
            fail("ART_STYLE_REFERENCE", path, "这张参考图就是原图。默认不把原图交出去；确实需要时，由维护者用 --include-originals --approved-by 对这一批放开。")
    shutil.copyfile(style, output / ("style" + style.suffix))
    names = []
    for number, path in enumerate(map(Path, references), 1):
        target = output / "style" / f"reference-{number}{path.suffix.lower()}"
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, target)
        names.append(target.relative_to(output).as_posix())
    return dict(document="style" + style.suffix, sha256=sha(style.read_bytes()), references=names)


def refused(path):
    """{id: reasons} of what a check did not let through; a picture that never came back has no reason."""
    path = Path(path)
    document = read_document(path / "check.json" if path.is_dir() else path, CHECK, CHECK_DOCUMENT, "ART_CHECK")
    # The message about an original names its file, which must not leave the project.
    said = lambda row: "和原图太像，请重新画" if row["code"] == "ORIGINAL" else row["message"]
    return {item["id"]: list(dict.fromkeys(said(row) for rows in (*(tried["findings"] for tried in item["tried"]), item.get("findings", ()))
                                           for row in rows if row["level"] == "reject")) for item in document["items"] if item["verdict"] != "accepted"}


def create(args, output):
    _, inventory = read_inventory(args.inventory)
    root = root_of(inventory, args.project)
    if bool(args.include_originals) != bool(args.approved_by):
        fail("ART_ORIGINALS_APPROVAL", "--include-originals", "把原图放进请求要同时写 --include-originals 和 --approved-by，记录是谁同意的。")
    pictures = {item["id"]: item for item in inventory["items"] if item["kind"] == "image"}
    batches = {row["id"] for row in inventory["batches"]}
    for name in args.batch or ():
        if name not in batches:
            fail("ART_BATCH", name, "清单里没有这个批次。批次编号见 inventory.json 的 batches。")
    chosen = [ident for ident, item in pictures.items() if item["batch"] in (args.batch or ())]
    chosen += interface_pictures(root, args.interface or (), pictures.values())
    for ident in args.item or ():
        if ident not in pictures:
            fail("ART_ITEM", ident, "清单里没有这张图片。")
        chosen.append(ident)
    again = refused(args.refused) if args.refused else {}
    chosen = list(dict.fromkeys([*chosen, *(ident for ident in again if ident in pictures)]))
    if not chosen:
        fail("ART_NOTHING_CHOSEN", "--batch", "没有选中图片。用 --batch、--interface、--item 选择，或用 --refused 接着上一次检查没有通过的图。")
    sets = states(root, pictures.values(), set(chosen))
    chosen += [row["id"] for ident in list(chosen) for row in sets.get(ident, ()) if row["id"] not in chosen]
    chosen = list(dict.fromkeys(chosen))
    earlier = confirm.read(args.confirmed) if args.confirmed else {}
    purposes, rows, left, done = _purposes(args.purposes), [], [], []
    for ident in chosen:
        item = pictures[ident]
        picture, problem = item["picture"], None
        for file in item["files"]:
            problem = problem or sprites.unsupported(file["path"], meta_of(root, file["path"]))
        if item["batch"] in ("spine", "font"):
            problem = "Spine 和字体的图不能单独替换"
        if problem or not picture["visibleBox"]:
            left.append(dict(id=ident, path=item["files"][0]["path"], reason=problem or "整张图都是透明的"))
            continue
        known = earlier.get(ident)
        if known and known["state"] == "confirmed" and confirm.holds(known, root):
            done.append(ident)
            continue
        row = dict(id=ident, kind=kind_of(picture), purpose=purposes.get(ident, ""), width=picture["width"], height=picture["height"], alpha=picture["alpha"],
                   visibleBox=picture["visibleBox"], border=picture["border"], displaySizes=picture["displaySizes"],
                   states=sets.get(ident, []), variants=args.variants, reference=None)
        if "set" in item:
            row["set"] = "set-" + sha(item["set"].encode())[:8]  # the inventory names a set after its folder
        if feedback := [*(known.get("reasons", []) if known and known["state"] == "returned" else []), *again.get(ident, [])]:
            row["feedback"] = feedback
        rows.append(row)
    if not rows:
        fail("ART_NOTHING_LEFT", "--batch", f"选中的图片里有 {len(done)} 张已经确认，{len(left)} 张不能直接替换" + "".join(f"；{row['path']}：{row['reason']}" for row in left[:5]) + "。")
    style = _style(args.style, args.style_reference or (), inventory, output, args.include_originals)
    if args.include_originals:
        (output / "originals").mkdir()
        for row in rows:
            row["reference"] = f"originals/{row['id']}.png"
            shutil.copyfile(root / pictures[row["id"]]["files"][0]["path"], output / row["reference"])
    document = dict(contract=REQUEST, batch=args.name or output.name, style=style,
                    originals=dict(included=bool(args.include_originals), **({"approvedBy": args.approved_by} if args.approved_by else {})), items=rows)
    Draft202012Validator(REQUEST_DOCUMENT).validate(document)
    write_json(output / "request.json", document)
    follow = []
    if blank := [row["id"] for row in rows if not row["purpose"]]:
        follow.append(dict(code="ART_PURPOSE_EMPTY", count=len(blank), details=blank[:20],
                           message="这些图没有写用途，出图的人不知道要画什么。写进 --purposes 文件后重新生成，或直接改 request.json 的 purpose。"))
    if left:
        follow.append(dict(code="ART_LEFT_OUT", count=len(left), message="这些图不能直接替换，没有进请求。", details=[f"{row['path']}：{row['reason']}" for row in left[:20]]))
    return dict(status="ok", request=str(output / "request.json"), batch=document["batch"], items=len(rows), confirmed=len(done), leftOut=len(left),
                originalsIncluded=document["originals"]["included"], followUps=follow)
