"""Smallest complete Creator 2.4.15 package: one Prefab with a picture and one script. Invented data, no game resources."""
import json

from PIL import Image, ImageDraw

FRAME, TEXTURE, PREFAB = (f"00000000-0000-4000-8000-00000000000{n}" for n in (1, 2, 3))
SCRIPT = """window.__require = (function (modules, cache, entries) {})({
  Counter: [function (require, module, exports) {
    "use strict";
    cc._RF.push(module, "00000000-0000-4000-8000-000000000004", "Counter");
    exports.next = function (value) { return value + 1; };
    cc._RF.pop();
  }, {}]
}, {}, []);
"""


def node(name, children, components, size, position=(0, 0), parent=None):
    return {"__type__": "cc.Node", "_name": name, "_parent": parent, "_children": [{"__id__": i} for i in children],
            "_active": True, "_components": [{"__id__": i} for i in components],
            "_contentSize": {"width": size[0], "height": size[1]}, "_anchorPoint": {"x": 0.5, "y": 0.5},
            "_trs": [*position, 0, 0, 0, 0, 1, 1, 1, 1]}


def compiled(objects):
    """Creator's compiled JSON layout for plain objects."""
    keys = [[key for key in item if key != "__type__"] for item in objects]
    return [1, [], [], [[item["__type__"], names, len(names) + 1] for item, names in zip(objects, keys)],
            [[i, *range(len(names)), len(names) + 1] for i, names in enumerate(keys)],
            [[i, *(item[key] for key in names)] for i, (item, names) in enumerate(zip(objects, keys))], [], [], [], [], []]


def asset(kind, data, dependencies=()):
    """Creator's compiled JSON layout for one asset with its own packed data."""
    count = len(dependencies)
    return [1, list(dependencies), [], [kind], [], [data], [0], [], [0] * count, ["texture"] * count, list(range(count))]


def picture(path):
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((2, 2, 61, 61), fill=(52, 120, 220, 255))
    draw.rectangle((18, 18, 45, 45), fill=(250, 200, 60, 255))
    image.save(path)


def generate(root):
    def write(path, value):
        path = root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8", newline="\n")

    write("assets/main/config.json", {
        "name": "main", "engineVersion": "2.4.15", "uuids": [FRAME, TEXTURE, PREFAB],
        "paths": {"0": ["ui/badge", 0], "2": ["ui/panel", 1]}, "types": ["cc.SpriteFrame", "cc.Prefab"], "packs": {},
        "versions": {"import": [0, "a", 1, "a", 2, "a"], "native": [1, "a"]}})
    write(f"assets/main/import/00/{FRAME}.a.json", asset("cc.SpriteFrame", {
        "name": "badge", "rect": [0, 0, 64, 64], "originalSize": [64, 64], "offset": [0, 0], "rotated": 0,
        "capInsets": [0, 0, 0, 0]}, [TEXTURE]))
    write(f"assets/main/import/00/{TEXTURE}.a.json", asset("cc.Texture2D", "0,9729,9729,33071,33071,0,0,1"))
    write(f"assets/main/import/00/{PREFAB}.a.json", compiled([
        {"__type__": "cc.Prefab", "data": {"__id__": 1}},
        node("Panel", [2], [], (300, 200)),
        node("Badge", [], [3], (64, 64), (0, 30), {"__id__": 1}),
        {"__type__": "cc.Sprite", "node": {"__id__": 2}, "_enabled": True, "_spriteFrame": {"__uuid__": FRAME},
         "_type": 0, "_sizeMode": 0}]))
    native = root / f"assets/main/native/00/{TEXTURE}.a.png"
    native.parent.mkdir(parents=True, exist_ok=True)
    picture(native)
    (root / "assets/main/index.js").write_text(SCRIPT, encoding="utf-8", newline="\n")
    return root
