"""Text markup: the source's UBB and simple HTML tags as TextMesh Pro tags."""

import html
import re

LINK_COLOR = "#3A67CC"
_UBB = re.compile(r"\\\[|\[(/?)([a-zA-Z]+)(?:=([^\]]*))?\]")
_HTML = re.compile(r"<(/?)([a-zA-Z]+)([^>]*?)/?>")
_ATTRIBUTE = re.compile(r"""([a-zA-Z]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|(\S+))""")
_SIMPLE = {"b": "b", "i": "i", "u": "u", "sup": "sup", "sub": "sub", "strike": "s", "s": "s"}


def filled(text):
    """Template variables with the default values written in the text: ``{count=5}`` becomes ``5``."""
    def value(match):
        if match[0] == "\\{":
            return "{"
        return match[0] if not match[1] else match[1].partition("=")[2]

    return re.sub(r"\\\{|\{([^}]*)\}", value, text)


class Markup:
    def __init__(self):
        self.parts, self.open, self.lost = [], [], set()

    def plain(self, text):
        # TMP would read a literal < as the start of a tag.
        self.parts.append(text.replace("<", "<noparse><</noparse>"))

    def start(self, name, before, after):
        self.parts.append(before)
        self.open.append((name, after))

    def end(self, name):
        for index in range(len(self.open) - 1, -1, -1):
            if self.open[index][0] == name:
                self.parts.append(self.open.pop(index)[1])
                return

    def finish(self):
        while self.open:
            self.parts.append(self.open.pop()[1])
        return "".join(self.parts)

    def tag(self, name, value):
        if name in _SIMPLE:
            self.start(name, f"<{_SIMPLE[name]}>", f"</{_SIMPLE[name]}>")
        elif name == "color":
            colors = (value or "").split(",")
            if len(colors) > 1:
                self.lost.add("gradient")
            self.start(name, f"<color={colors[0]}>", "</color>")
        elif name == "size":
            self.start(name, f"<size={value}>", "</size>")
        elif name == "align":
            self.start(name, f'<align="{value}">', "</align>")
        elif name == "url":
            self.start(name, f'<link="{html.escape(value or "", quote=True)}"><color={LINK_COLOR}><u>', "</u></color></link>")
        else:
            self.lost.add(name)
            self.start(name, "", "")


def from_ubb(text):
    """``(TMP text, names of the tags that have no counterpart)``."""
    markup, position = Markup(), 0
    while match := _UBB.search(text, position):
        markup.plain(text[position:match.start()])
        position = match.end()
        if match[0] == "\\[":
            markup.plain("[")
            continue
        end, name, value = match[1], match[2].lower(), match[3]
        if name == "img":
            if not end:
                markup.lost.add("img")
                stop = text.find("[", position)
                position = len(text) if stop < 0 else stop
        elif name not in _SIMPLE and name not in ("color", "size", "align", "url", "font"):
            markup.plain(match[0])
        elif end:
            markup.end(name)
        else:
            if name == "url" and value is None:
                value = text[position:text.find("[", position)] if "[" in text[position:] else text[position:]
            markup.tag(name, value)
    markup.plain(text[position:])
    return markup.finish(), sorted(markup.lost)


def from_html(text):
    """The same for rich texts that hold HTML instead of UBB."""
    markup, position = Markup(), 0
    while match := _HTML.search(text, position):
        markup.plain(html.unescape(text[position:match.start()]))
        position = match.end()
        end, name = match[1], match[2].lower()
        values = {row[0].lower(): next((value for value in row[1:] if value), "") for row in _ATTRIBUTE.findall(match[3])}
        if name == "br":
            markup.parts.append("\n")
        elif name == "font":
            if end:
                markup.end("font")
            else:
                color, size = values.get("color", "").split(",")[0], values.get("size")
                if "face" in values:
                    markup.lost.add("font")
                markup.start("font", (f"<color={color}>" if color else "") + (f"<size={size}>" if size else ""), ("</size>" if size else "") + ("</color>" if color else ""))
        elif name in ("p", "div"):
            if end:
                markup.end(name)
            else:
                align = values.get("align")
                markup.start(name, f'<align="{align}">' if align else "", "</align>" if align else "")
        elif name == "a":
            markup.end("url") if end else markup.tag("url", values.get("href"))
        elif name in _SIMPLE:
            markup.end(name) if end else markup.tag(name, None)
        else:
            markup.lost.add(name)
    markup.plain(html.unescape(text[position:]))
    return markup.finish(), sorted(markup.lost)


def converted(text, kind, settings):
    """``(text, whether it uses TMP tags, lost tags)`` for one text object."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if settings.get("variables"):
        text = filled(text)
    if settings.get("ubb"):
        value, lost = from_ubb(text)
    elif kind == "richtext":
        value, lost = from_html(text)
    else:
        return text, False, []
    return value, True, lost
