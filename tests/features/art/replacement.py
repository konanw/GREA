"""A small project with interface pictures, and answers to a request for them. Everything is drawn while the test runs."""

import json
from pathlib import Path

from PIL import Image, ImageDraw

from grea.kernel.io import sha

from . import samples

WINDOW, OTHER = "Assets/Game/UI/Mail/MailWindow.prefab", "Assets/Game/UI/Shop/ShopWindow.prefab"
ICON, PANEL, NORMAL, PRESSED, PLAIN = (f"Assets/Game/Art/{name}.png" for name in ("icon", "panel", "button", "button_down", "back"))
PROVENANCE = dict(method="human", creator="Test", license="own work", licenseReference="note 1")
SPRITE = """TextureImporter:
  spriteMode: 1
  alignment: {alignment}
  spritePivot: {{x: 0.25, y: 0.75}}
  spritePixelsToUnits: 100
  spriteBorder: {{x: {border[0]}, y: {border[1]}, z: {border[2]}, w: {border[3]}}}
  textureType: {kind}
"""


def meta(border=(0, 0, 0, 0), kind=8, alignment=0):
    return SPRITE.format(border=border, kind=kind, alignment=alignment)


def panel(size=(120, 60), fill=(230, 240, 235, 255), rim=(20, 90, 100, 255), margin=0, pattern=False):
    image = Image.new("RGBA", size)
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((margin, margin, size[0] - 1 - margin, size[1] - 1 - margin), 12, fill, rim, 4)
    if pattern:
        for x in range(30, size[0] - 30, 8):
            pen.rectangle((x, 8, x + 3, size[1] - 9), (200, 60, 40, 255))
    return image


def button(colour, at=(6, 6)):
    """A button picture whose subject starts at ``at``."""
    image = Image.new("RGBA", (80, 40))
    ImageDraw.Draw(image).rounded_rectangle((*at, at[0] + 67, at[1] + 27), 8, colour, (30, 30, 60, 255), 3)
    return image


def swap(normal, pressed):
    """A Button component that shows another picture while it is pressed."""
    return "\n".join(["--- !u!114 &900", "MonoBehaviour:", "  m_GameObject: {fileID: 100}", "  m_Script: {fileID: 11500000, guid: 4e29b1a8efbd4b44bb3f3716e73f07ff, type: 3}",
                      "  m_Transition: 2", "  m_SpriteState:", "    m_HighlightedSprite: {fileID: 0}",
                      f"    m_PressedSprite: {{fileID: 21300000, guid: {samples.guid(pressed)}, type: 3}}", "    m_DisabledSprite: {fileID: 0}",
                      f"  m_TargetGraphic: {{fileID: {normal}}}"]) + "\n"


def project(root):
    """The button swaps its picture; the shop shares the panel."""
    samples.put(root, ICON, samples.draw("original icon"), meta(alignment=9))
    samples.put(root, PANEL, panel(), meta((20, 20, 20, 20)))
    samples.put(root, NORMAL, button((240, 170, 40, 255)), meta())
    samples.put(root, PRESSED, button((180, 110, 20, 255)), meta())
    samples.put(root, PLAIN, samples.draw("original back", (200, 100)).convert("RGB"), meta())
    samples.put(root, "Assets/Game/Art/raw.png", samples.draw("raw"), meta(kind=0))
    samples.put(root, WINDOW, samples.prefab(NORMAL, ICON, PANEL, "Assets/Game/Art/raw.png", extra=swap(102, PRESSED)))
    samples.put(root, OTHER, samples.prefab(PANEL, PLAIN))
    samples.put(root, "Assets/Game/UI/Bag/BagWindow.prefab", samples.prefab(ICON))
    return root


def new_art(name):
    """A fitting replacement of every picture by file stem."""
    return {"icon": lambda: samples.draw("new icon"), "panel": lambda: panel(fill=(250, 220, 200, 255), rim=(120, 40, 90, 255)),
            "button": lambda: button((60, 120, 220, 255)), "button_down": lambda: button((30, 70, 150, 255)),
            "back": lambda: samples.draw("new back", (200, 100)).convert("RGB")}[name]()


def ids(inventory):
    """{file stem: id} of an inventory document."""
    return {Path(file["path"]).stem: item["id"] for item in inventory["items"] for file in item["files"]}


def answer(folder, batch, pictures, provenance=PROVENANCE, **fits):
    """Write a result folder. ``pictures``: {id: picture or [pictures]}; ``provenance``: one for all or {id: one}."""
    folder.mkdir(parents=True, exist_ok=True)
    items = []
    for ident, images in pictures.items():
        files = []
        for number, image in enumerate(images if isinstance(images, list) else [images], 1):
            path = folder / f"{ident}-{number}.png"
            image.save(path)
            files.append(dict(path=path.name, sha256=sha(path.read_bytes()), **({"fit": fits["fit"]} if "fit" in fits else {})))
        own = provenance.get(ident, PROVENANCE) if provenance and any(key.startswith("art-") for key in provenance) else provenance
        items.append(dict(id=ident, files=files, **({"provenance": own} if own is not None else {})))
    (folder / "result.json").write_text(json.dumps(dict(contract="grea-art-result/1", batch=batch, items=items)), encoding="utf-8")
    return folder


def contract(path, product="Derived"):
    """A change contract as theme-assets wants it."""
    from grea.contracts.change import INVARIANTS

    document = dict(schema_version=1, scope="ui_ux", baseline_sha256="a" * 64, product_id=product, baseline_product_id="Original", save_namespace="derived-test",
                    baseline_save_namespace="original-test", design=dict(state="candidate", reference="style", sha256="b" * 64), allowed_changes=["visual_style"],
                    invariants=list(INVARIANTS))
    path.write_text(json.dumps(document), encoding="utf-8")
    return path
