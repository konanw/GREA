"""Keep the authored border pixels of Spine atlas pages.

A player build stores the final texels of a page. Importing them again with `alphaIsTransparency` spreads colour into
the transparent border once more. Spine pages are drawn premultiplied, so that spread colour shows as blocks and stripes
around the attachments. Pages are found through the atlas asset and the Materials it lists, not by name."""
import re

ATLAS = re.compile(r"^  atlasFile: \{fileID: ", re.M)
MATERIALS = re.compile(r"^  materials:((?:\r?\n  - \{[^}\r\n]*\})+)", re.M)
GUID = re.compile(r"guid: ([0-9a-f]{32})")
# An exporter writes the texture slots as a mapping, the Editor as a list.
MAIN_TEXTURE = re.compile(r"^    (?:- |  )_MainTex:\r?\n        m_Texture: \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)
META_GUID = re.compile(r"^guid: ([0-9a-f]{32})", re.M)
SPREAD = re.compile(r"^(  alphaIsTransparency: )1(\r?)$", re.M)


def keep_border_pixels(changes):
    assets = changes.project / "Assets"
    materials = set()
    for path in assets.rglob("*.asset"):
        with path.open("rb") as stream:
            if b"\nMonoBehaviour:" not in stream.read(512):
                continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if ATLAS.search(text) and (listed := MATERIALS.search(text)):
            materials.update(GUID.findall(listed[1]))
    pages = set()
    if materials:
        for path in assets.rglob("*.mat"):
            meta = path.with_name(path.name + ".meta")
            found = META_GUID.search(meta.read_text(encoding="utf-8", errors="replace")) if meta.is_file() else None
            if found and found[1] in materials:
                pages.update(MAIN_TEXTURE.findall(path.read_text(encoding="utf-8", errors="replace")))
    records = []
    for path in sorted(assets.rglob("*.meta")) if pages else ():
        raw = path.read_bytes()
        if b"\nTextureImporter:" not in raw:
            continue
        text = raw.decode("utf-8")
        found = META_GUID.search(text)
        if found and found[1] in pages and (new := SPREAD.sub(r"\g<1>0\g<2>", text)) != text:
            records.append(changes.replace(path, raw, new.encode()))
    return dict(counts=dict(atlasMaterials=len(materials), pages=len(pages), changed=len(records)), records=records)
