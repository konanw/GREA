"""Write the packages of early editors for tests, from the same plain values as ``fairygui_package``.

``package(items, sprites, ...)`` gives the bytes of the zip and the text of the file that says where the pictures lie. It covers what the
sample interface uses; ``test_fairygui_xml`` states the other attributes as XML.
"""

import io
import zipfile
from xml.sax.saxutils import quoteattr

GEARS = dict(display="gearDisplay", xy="gearXY", color="gearColor")
SHORT = dict(horizontal="hz", vertical="vt")
LAYOUTS = {"single-column": None, "single-row": "row", "flow-horizontal": "flow_hz", "flow-vertical": "flow_vt", "pagination": "pagination"}


def tag(kind, children=(), /, **attributes):
    told = "".join(f" {key.rstrip('_')}={quoteattr(say(value))}" for key, value in attributes.items() if value is not None)
    return f"<{kind}{told}>{''.join(children)}</{kind}>"


def say(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(say(part) for part in value)
    return f"{value:g}" if isinstance(value, float) else str(value)


def paint(value, alpha=False):
    """``#rrggbbaa`` as the source writes it: with the alpha in front, or without."""
    return value and ("#" + value[7:] + value[1:7] if alpha else value[:7])


def ease(value):
    family, _, side = value.partition("-")
    return "Linear" if value == "linear" else family.title() + "." + {"in": "In", "out": "Out", "in-out": "InOut"}[side]


class Component:
    def __init__(self, value):
        self.value, self.ids = value, [entry["id"] for entry in value.get("objects", [])]
        self.controllers = [entry["name"] for entry in value.get("controllers", [])]

    def target(self, index):
        return "" if index < 0 else self.ids[index]

    def relations(self, value):
        names = dict(width="width-width", height="height-height")
        return [tag("relation", target=self.target(entry["target"]), sidePair=",".join(names.get(kind["kind"], kind["kind"]) + ("%" if kind.get("percent") else "") for kind in entry["kinds"]))
                for entry in value.get("relations", [])]

    def gear(self, value):
        name, controller = GEARS[value["kind"]], self.controllers[value["controller"]]
        if value["kind"] == "display":
            return tag(name, controller=controller, pages=value["pages"])
        word = say if value["kind"] == "xy" else lambda entry: paint(entry["color"]) + "," + paint(entry["outline"])
        return tag(name, controller=controller, pages=list(value["values"]), values="|".join(map(word, value["values"].values())), default=word(value["default"]) if "default" in value else None)

    def scroll(self, value):
        flags = ("displayOnLeft", "snapToItem", "displayInDemand", "pageMode", "touchEffectOn", "touchEffectOff", "bouncebackOn", "bouncebackOff")
        return dict(scroll=value["direction"], scrollBarFlags=sum(1 << flags.index(flag) for flag in value.get("flags", []))) if value else {}

    def object(self, value):
        kind, source, pivot, inside = value["type"], value.get("source", {}), value.get("pivot"), []
        own = dict(id=value["id"], name=value["name"], xy=value["position"], size=value.get("size"), src=source.get("item"), pkg=source.get("package"), scale=value.get("scale"),
                   alpha=value.get("alpha"), rotation=value.get("rotation"), visible=value.get("visible"), touchable=value.get("touchable"), grayed=value.get("grayed"),
                   pivot=pivot and (pivot["x"], pivot["y"]), anchor=pivot and pivot.get("anchor") or None, group=self.target(value["group"]) if "group" in value else None)
        name = {"inputtext": "text"}.get(kind, kind)
        if kind in ("text", "richtext", "inputtext"):
            style, outline = value["format"], value["format"].get("outline")
            own.update(font=style.get("font"), fontSize=style["size"], color=paint(style.get("color", "#000000ff")), align=style.get("align"), vAlign=style.get("valign"),
                       leading=style.get("lineSpacing", 0), letterSpacing=style.get("letterSpacing"), ubb=style.get("ubb"), autoSize=style.get("autoSize"), singleLine=style.get("singleLine"),
                       strokeColor=outline and paint(outline["color"]), strokeSize=outline and outline["width"], text=value.get("text"))
            if kind == "inputtext":
                own.update(input=True, prompt=value["input"].get("prompt"), maxLength=value["input"].get("maxLength"))
        elif kind == "graph":
            graph = value["graph"]
            own.update(type={"ellipse": "eclipse"}.get(graph["kind"], graph["kind"]), lineSize=graph["line"], lineColor=paint(graph["lineColor"], True), fillColor=paint(graph["fillColor"], True),
                       corner=graph.get("corners"))
        elif kind == "loader":
            own.update(url=value.get("url"), align=value.get("align"), vAlign=value.get("valign"), fill=value.get("fit"))
        elif kind in ("image", "movieclip"):
            own.update(flip=SHORT.get(value.get("flip"), value.get("flip")), playing=value.get("playing"))
        elif kind == "list":
            rows = value["list"]
            own.update(layout=LAYOUTS[rows["layout"]], overflow=rows.get("overflow"), lineGap=rows.get("lineGap"), autoItemSize=rows.get("autoResizeItem"), scrollItemToViewOnClick=False,
                       defaultItem=value.get("defaultItem"), **self.scroll(value.get("scroll")))
            inside += [tag("item", title=item.get("title"), icon=item.get("icon")) for item in value.get("items", [])]
        elif source:
            name, control = "component", value.get("control")
            inside += [tag("property", target=change["object"], propertyId=0 if change["property"] == "text" else 1, value=change["value"]) for change in value.get("changes", [])]
            if control == "button":
                related = value.get("related", {})
                inside.append(tag("Button", title=value.get("title"), titleColor=paint(value.get("titleColor")), checked=value.get("selected"),
                                  controller=self.controllers[related["controller"]] if related else None, page=related.get("page")))
            elif control:
                inside.append(tag({"progressbar": "ProgressBar", "slider": "Slider"}[control], value=value["value"], max=value["max"]))
        return tag(name, [self.gear(gear) for gear in value.get("gears", [])] + self.relations(value) + inside, **own)

    def transition(self, value):
        def told(action, entry):
            return say(entry["visible"]) if action == "visible" else ",".join(say(part) for part in entry.values())

        rows = []
        for item in value["items"]:
            action, tween = item["action"], item.get("tween")
            own = dict(time=round(item["time"] * 24, 4), target=self.target(item["object"]), type={"xy": "XY"}.get(action, action.title()))
            if tween:
                own.update(tween=True, duration=round(tween["duration"] * 24, 4), ease=ease(tween["ease"]), repeat=tween.get("repeat"), startValue=told(action, item["start"]),
                           endValue=told(action, item["end"]))
            else:
                own["value"] = told(action, item["value"])
            rows.append(tag("item", **own))
        return tag("transition", rows, name=value["name"], autoPlay=value.get("autoPlay"), autoPlayRepeat=value.get("times"))

    def text(self):
        value, mask, more = self.value, self.value.get("mask"), []
        controls = dict(button="Button", label="Label", progressbar="ProgressBar", slider="Slider")
        behaviour, extension = value.get("behaviour", {}), value.get("extension")
        if extension == "button":
            more.append(tag("Button", mode=None if behaviour.get("mode", "common") == "common" else behaviour["mode"].title(), downEffect=behaviour.get("downEffect"),
                            downEffectValue=behaviour.get("downEffectValue")))
        elif extension in ("progressbar", "slider"):
            more.append(tag(controls[extension], titleType={"value-max": "valueAndmax"}.get(behaviour["title"], behaviour["title"])))
        states = [tag("controller", name=entry["name"], pages=",".join(f"{page['id']},{page.get('name', '')}" for page in entry["pages"]), selected=0) for entry in value.get("controllers", [])]
        return tag("component", [*states, tag("displayList", [self.object(entry) for entry in value.get("objects", [])]), *self.relations(value), *more,
                                 *(self.transition(entry) for entry in value.get("transitions", []))],
                   size=value["size"], extention=controls.get(extension), opaque=bool(value.get("opaque")), mask=self.target(mask["object"]) if mask else None, reversedMask=mask and mask.get("reversed"))


def package(items, sprites, id, name):
    rows, files = [], {}
    names = {}
    for item in items:
        own = dict(id=item["id"], name=item.get("name", item["id"]), path="/", size=item.get("size", [0, 0]), exported=True, file=item.get("file"))
        if item["kind"] == "component":
            files[item["id"] + ".xml"] = Component(item["component"]).text()
        elif item["kind"] == "image" and "scale9" in item:
            own.update(scale="9grid", scale9grid=item["scale9"])
        elif item["kind"] == "movieclip":
            clip = item["clip"]
            names.update({frame["sprite"]: f"{item['id']}_{number}" for number, frame in enumerate(clip["frames"])})
            files[item["id"] + ".xml"] = tag("movieclip", [tag("frames", [tag("frame", rect=frame["rect"]) for frame in clip["frames"]])], interval=clip["interval"], frameCount=len(clip["frames"]))
        elif item["kind"] == "font":
            font = item["font"]
            files[item["id"] + ".fnt"] = f"info size={font['size']} resizable=true colored=true\ncommon lineHeight={font['lineHeight']}\n" + "".join(
                f"char id={ord(glyph['char'])} img={glyph['image']} xoffset=0 yoffset=0 xadvance={glyph['advance']}\r\n" for glyph in font["glyphs"])
        rows.append(tag(item["kind"], **own))
    files["package.xml"] = tag("packageDescription", [tag("resources", rows)], id=id, name=name)
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    lines = ["//FairyGUI atlas sprites."]
    for key, sprite in sprites.items():
        extra = [*sprite.get("offset", [0, 0]), *sprite["size"]] if "size" in sprite else []
        lines.append(" ".join(map(str, [names.get(key, key), sprite["atlas"].removeprefix("atlas"), *sprite["rect"], int(sprite.get("rotated", False)), *extra])))
    return raw.getvalue(), "\n".join(lines) + "\n"
