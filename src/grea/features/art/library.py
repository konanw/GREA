"""The fingerprints of a project's original art, taken before anything is replaced.

``art-library.json`` lists every original with its file hashes; ``art-library.xz`` holds the small pictures a build is
searched with. Both belong into the game project's own private repository: the small pictures are made from the originals.
"""

import lzma
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator
from PIL import Image

from grea import __version__
from grea.contracts.art import INVENTORY, INVENTORY_DOCUMENT, LIBRARY, LIBRARY_DOCUMENT
from grea.kernel import image_fingerprint as marks
from grea.kernel.errors import fail
from grea.kernel.io import load, read, sha, write_json

DOCUMENT, PICTURES = "art-library.json", "art-library.xz"
LIMIT, NODES = 512 * 1024**2, 50_000_000


def read_document(path, contract, schema, code):
    if not path.is_file():
        fail(code, path, f"找不到 {path.name}。")
    document = load(read(path, max_bytes=LIMIT), max_nodes=NODES)
    if not isinstance(document, dict) or document.get("contract") != contract:
        fail(code, path, f"这不是 {contract} 文件。")
    if error := next(Draft202012Validator(schema).iter_errors(document), None):
        fail(code, path, f"{'/'.join(map(str, error.absolute_path))}: {error.message}"[:500])
    return document


def create(inventory_path, output, project=None):
    """Write the library of an inventory's originals into ``output`` and return its summary."""
    from concurrent.futures import ThreadPoolExecutor

    inventory_path = Path(inventory_path)
    inventory_path = inventory_path / "inventory.json" if inventory_path.is_dir() else inventory_path
    document = read_document(inventory_path, INVENTORY, INVENTORY_DOCUMENT, "ART_INVENTORY")
    root = Path(project or document["project"]["path"]).resolve()

    def original(item):
        row = dict(id=item["id"], kind=item["kind"], files=[dict(path=file["path"], sha256=file["sha256"]) for file in item["files"]])
        changed = [file["path"] for file in item["files"]
                   if not (root / file["path"]).is_file() or sha((root / file["path"]).read_bytes()) != file["sha256"]]
        views = []
        if item["kind"] == "image" and not changed:
            with Image.open(root / item["files"][0]["path"]) as image:
                mark = marks.take(image)
            if mark is not None:
                if mark.check == "likeness":
                    views = [mark.whole.raw] + ([mark.part.raw] if mark.part is not mark.whole else [])
                row["picture"] = dict(width=mark.width, height=mark.height, box=list(mark.box), pixels=mark.pixels, check=mark.check, views=len(views),
                                      **({"builtSizes": item["picture"]["builtSizes"]} if "builtSizes" in item["picture"] else {}))
        return row, views, changed

    # An effect is a Prefab of the project, not art of its own: its pictures are in the list themselves.
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(original, [item for item in document["items"] if item["kind"] != "effect"]))
    changed = [path for _, _, paths in rows for path in paths]
    if changed:
        fail("ART_ORIGINALS_CHANGED", changed[0], f"{len(changed)} 个文件和清单记录的不一致。指纹库要在替换开始前生成；工程已经改过时，先取回原来的版本，再重新生成清单。")
    if not rows:
        fail("ART_INVENTORY_EMPTY", inventory_path, "清单里没有素材，无法生成指纹库。")
    raw = b"".join(view for _, views, _ in rows for view in views)
    packed = lzma.compress(raw, preset=6)
    result = dict(contract=LIBRARY, greaVersion=__version__, generatedUtc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  fingerprint=dict(version=marks.VERSION, side=marks.SIDE), pictures=dict(path=PICTURES, sha256=sha(packed), bytes=len(raw)),
                  originals=[row for row, _, _ in rows])
    Draft202012Validator(LIBRARY_DOCUMENT).validate(result)
    (output / PICTURES).write_bytes(packed)
    write_json(output / DOCUMENT, result)
    checks = [row["picture"]["check"] if "picture" in row else "none" for row in result["originals"] if row["kind"] == "image"]
    return dict(status="ok", library=str(output / DOCUMENT), originals=len(rows), bytes=sum((output / name).stat().st_size for name in (DOCUMENT, PICTURES)),
                pictures={name: checks.count(name) for name in marks.CHECKS})


class Library:
    """An opened library: originals by id, by file hash and by visible pixels, and an index of the likenesses."""

    def __init__(self, path):
        path = Path(path)
        path = path / DOCUMENT if path.is_dir() else path
        document = read_document(path, LIBRARY, LIBRARY_DOCUMENT, "ART_LIBRARY")
        if document["fingerprint"] != dict(version=marks.VERSION, side=marks.SIDE):
            fail("ART_LIBRARY_VERSION", path, "指纹库由另一个版本的 GREA 生成，算法不同。用原来的工程版本重新生成。")
        packed = read(path.parent / document["pictures"]["path"], max_bytes=LIMIT) if (path.parent / document["pictures"]["path"]).is_file() else None
        if packed is None or sha(packed) != document["pictures"]["sha256"]:
            fail("ART_LIBRARY_PICTURES", path.parent / document["pictures"]["path"], "指纹数据缺失或和 art-library.json 对不上。两个文件要一起保存。")
        raw = lzma.decompress(packed)
        self.sha256 = sha(read(path, max_bytes=LIMIT))
        self.originals = {row["id"]: row for row in document["originals"]}
        self.names = {row["id"]: {PurePosixPath(file["path"]).stem for file in row["files"]} for row in document["originals"]}
        self.files, self.pixels, self.thumbnails, entries, at = {}, {}, {}, [], 0
        for row in document["originals"]:
            for file in row["files"]:
                self.files[file["sha256"]] = row["id"]
            picture = row.get("picture")
            if not picture:
                continue
            if picture["check"] != "none":
                self.pixels[picture["pixels"]] = row["id"]
            views = [raw[at + n * marks.PICTURE_BYTES:at + (n + 1) * marks.PICTURE_BYTES] for n in range(picture["views"])]
            at += picture["views"] * marks.PICTURE_BYTES
            if views:
                self.thumbnails[row["id"]] = views[0]
                entries.append((row["id"], marks.restore(picture["width"], picture["height"], picture["box"], picture["pixels"], *views), picture.get("builtSizes", ())))
        if at != len(raw):
            fail("ART_LIBRARY_PICTURES", path, "指纹数据的长度和 art-library.json 对不上。")
        self.index = marks.Index(entries)

    def check_of(self, ident):
        row = self.originals[ident]
        return row["picture"]["check"] if "picture" in row else "none" if row["kind"] == "image" else "exact"

    def counts(self):
        checks = [self.check_of(ident) for ident, row in self.originals.items() if row["kind"] == "image"]
        return {name: checks.count(name) for name in marks.CHECKS}
