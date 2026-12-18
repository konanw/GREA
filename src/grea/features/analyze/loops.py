"""The two moving diagrams of the report: the play loop, and where each resource comes from and goes to.

Both are drawn from the analyst's ``playLoop`` and ``resourceLoop`` (nodes and links) as our own SVG; the movement is
CSS in report.css and the notes are opened by report.js, so a report works offline. Every diagram is drawn twice, for
a wide and for a narrow box, and the style sheet shows the one that fits, so labels never shrink into each other. The
same content is also a text table: it is what print, Markdown and a browser without scripts show.

``play(spec)`` and ``resources(spec)`` return (html, Markdown lines).
"""

import math
import zlib

from . import report_components as ui

KINDS = {"core": "核心循环", "outer": "外围玩法", "play": "玩法产出", "pay": "付费", "resource": "资源", "sink": "消耗"}
# Link kind of the resource loop -> node kinds it may join.
JOINS = {"produce": (("play", "pay"), ("resource",)), "consume": (("resource",), ("sink",)),
         "exchange": (("resource",), ("resource",)), "back": (("sink",), ("play",))}
CORE, OUTER, COLUMN = (3, 8), 10, 9  # core steps; outer systems; nodes in one column of the resource loop
PLAY_LEGEND = (("core", "核心循环"), ("enter", "进入外围玩法"), ("return", "接回核心循环"))
RESOURCE_LEGEND = (("produce", "产出"), ("consume", "消耗"), ("pay", "付费进入"), ("back", "变强后回到玩法"))

e = ui.e


def problem(name, spec):
    """What is wrong with a loop beyond its schema, as a sentence, or None."""
    nodes = {row["id"]: row for row in spec["nodes"]}
    if len(nodes) != len(spec["nodes"]):
        return "Two nodes share an id"
    for row in spec["links"]:
        missing = [row[end] for end in ("from", "to") if row[end] not in nodes]
        if missing:
            return f"A link names a node that does not exist: {', '.join(missing)}"
    if name == "playLoop":
        core = [row for row in spec["nodes"] if row["kind"] == "core"]
        if not CORE[0] <= len(core) <= CORE[1]:
            return f"The core loop needs {CORE[0]} to {CORE[1]} core nodes"
        if len(nodes) - len(core) > OUTER:
            return f"At most {OUTER} outer nodes fit the diagram; leave the small ones to the text"
        ids = {row["id"] for row in core}
        for row in spec["nodes"]:
            if row["kind"] == "outer" and not any(link["from"] == row["id"] and link["to"] in ids for link in spec["links"]):
                return f"The outer node {row['id']} has no link back to a core node"
        return None
    for row in spec["links"]:
        start, end = JOINS[row["kind"]]
        if nodes[row["from"]]["kind"] not in start or nodes[row["to"]]["kind"] not in end:
            return f"A {row['kind']} link cannot join {row['from']} and {row['to']}"
    for kinds in (("play", "pay"), ("resource",), ("sink",)):
        members = [row for row in spec["nodes"] if row["kind"] in kinds]
        if not 1 <= len(members) <= COLUMN:
            return f"1 to {COLUMN} nodes of kind {'/'.join(kinds)} fit the diagram"
    linked = {row[end] for row in spec["links"] for end in ("from", "to")}
    alone = [id for id in nodes if id not in linked]
    return f"Nodes without a link: {', '.join(alone)}" if alone else None


# -- drawing --------------------------------------------------------------------------------------------------------


def _wide(char):
    return 1.0 if ord(char) > 0x2E7F else 0.58


def wrap(text, width, size, lines=2):
    """Text cut into at most ``lines`` lines that fit ``width``; the last one ends in "…" when text is left over."""
    room, out, line, used = width / size, [], "", 0.0
    for char in text:
        if used + _wide(char) > room and line and char not in "、，。；：！？）》”":  # no line starts with these
            out.append(line)
            line, used = "", 0.0
        line, used = line + char, used + _wide(char)
    out.append(line)
    if len(out) > lines:
        last = out[lines - 1]
        while last and sum(map(_wide, last)) + 1 > room:
            last = last[:-1]
        out = out[:lines - 1] + [last + "…"]
    return out


def _run(path, length, index=0):
    """The moving dash: about as long and as fast on every line, and not all of them starting together."""
    dash, seconds = min(8, max(0.9, 1300 / length)), max(1.8, length / 110)
    return (f'<path class="run" d="{path}" pathLength="100" style="stroke-dasharray:{dash:.1f} {100 - dash:.1f};'
            f'animation-duration:{seconds:.1f}s;animation-delay:-{index * 0.37 % seconds:.2f}s"/>')


class _Drawing:
    def __init__(self, name, width, font):
        self.name, self.width, self.font = name, width, font
        self.links, self.nodes = [], []

    def node(self, row, box, number=None):
        x, y, w, h = box
        lines = wrap(row["name"], w - (34 if number else 16), self.font)
        amount = row.get("amount") if len(lines) == 1 else None
        rows = [(line, "name") for line in lines] + ([(wrap(amount, w - 16, self.font - 2, 1)[0], "amount")] if amount else [])
        step = self.font + 4
        top = y + h / 2 - step * (len(rows) - 1) / 2 + self.font * 0.36
        middle = x + w / 2 + (9 if number else 0)
        text = "".join(f'<text class="{cls}" x="{middle:.1f}" y="{top + index * step:.1f}" text-anchor="middle" '
                       f'font-size="{self.font if cls == "name" else self.font - 2}">{e(line)}</text>' for index, (line, cls) in enumerate(rows))
        badge = (f'<circle class="badge-dot" cx="{x + 16:.1f}" cy="{y + h / 2:.1f}" r="9"/><text class="badge-no" x="{x + 16:.1f}" '
                 f'y="{y + h / 2 + 3.8:.1f}" text-anchor="middle" font-size="11">{number}</text>') if number else ""
        label = row["name"] + (f"，{row['amount']}" if row.get("amount") else "") + (f"。{row['detail']}" if row.get("detail") else "")
        self.nodes.append(f'<g class="node {row["kind"]}" data-node="{e(row["id"])}" tabindex="0" role="button" aria-label="{e(label)}">'
                          f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="10"/>{badge}{text}</g>')

    def link(self, kind, path, length, ends):
        """A faint line with an arrow head, and a short bright dash that runs along it."""
        self.links.append(f'<g class="link {kind}" data-from="{e(ends[0])}" data-to="{e(ends[1])}">'
                          f'<path class="base" d="{path}" marker-end="url(#{self.name}-{kind})"/>{_run(path, length, len(self.links))}</g>')

    def svg(self, height, label, kinds, cls, extra=""):
        heads = "".join(f'<marker id="{self.name}-{kind}" class="head {kind}" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
                        f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0.6L8,4L0,7.4Z"/></marker>' for kind in kinds)
        return (f'<svg class="viz loop-svg {cls}" viewBox="0 0 {self.width} {height:.0f}" role="group" aria-label="{e(label)}">'
                f"<defs>{heads}</defs>{extra}" + "".join(self.links) + "".join(self.nodes) + "</svg>")


def _curve(x1, y1, x2, y2):
    bend = (x2 - x1) * 0.5
    return f"M{x1:.1f},{y1:.1f}C{x1 + bend:.1f},{y1:.1f} {x2 - bend:.1f},{y2:.1f} {x2:.1f},{y2:.1f}", math.hypot(x2 - x1, y2 - y1) * 1.1


def _ports(links, boxes, side_of, room=0.62):
    """Where each link meets its boxes: links on one side of a box are spread over its height, ordered by the other end.
    Returns {(link index, end): y}."""
    sides = {}
    for index, (start, end) in enumerate(links):
        sides.setdefault((start, side_of(start, end)), []).append((boxes[end][1], index, "from"))
        sides.setdefault((end, side_of(end, start)), []).append((boxes[start][1], index, "to"))
    result = {}
    for (node, _), members in sides.items():
        x, y, w, h = boxes[node]
        span = h * room
        for place, (_, index, end) in enumerate(sorted(members)):
            offset = 0 if len(members) == 1 else span * (place / (len(members) - 1) - 0.5)
            result[index, end] = y + h / 2 + offset
    return result


def _play_links(spec):
    core = [row for row in spec["nodes"] if row["kind"] == "core"]
    ids = {row["id"] for row in core}
    ring = {(row["id"], core[(index + 1) % len(core)]["id"]) for index, row in enumerate(core)}
    crossing = [row for row in spec["links"] if (row["from"] in ids) != (row["to"] in ids)]
    labels = {(row["from"], row["to"]): row.get("label") for row in spec["links"] if (row["from"], row["to"]) in ring}
    return core, [row for row in spec["nodes"] if row["kind"] == "outer"], ids, crossing, labels


def _play_wide(spec, name):
    core, outer, ids, links, labels = _play_links(spec)
    drawing = _Drawing(name, 1040, 13.5)
    large = len(core) > 6
    rx, ry, w, h = (232 if large else 205), (195 if large else 152), 146, 52
    per_side = max(1, math.ceil(len(outer) / 2))
    height = max(2 * ry + h + 84, per_side * 66 + 20)
    cx, cy = 520, height / 2
    angle = {row["id"]: -math.pi / 2 + index * 2 * math.pi / len(core) for index, row in enumerate(core)}
    boxes = {id: (cx + rx * math.cos(a) - w / 2, cy + ry * math.sin(a) - h / 2, w, h) for id, a in angle.items()}

    def near(row, axis):
        ends = [link["to"] if link["from"] == row["id"] else link["from"] for link in links if row["id"] in (link["from"], link["to"])]
        return sum(boxes[end][axis] for end in ends) / len(ends)

    core_end = lambda row: row["to"] if row["to"] in ids else row["from"]
    outer_end = lambda row: row["from"] if row["to"] in ids else row["to"]
    columns = {"left": [], "right": []}
    for row in sorted(outer, key=lambda row: -abs(near(row, 0) + w / 2 - cx)):
        side = "left" if near(row, 0) + w / 2 < cx - 1 else "right" if near(row, 0) + w / 2 > cx + 1 else None
        side = side or min(columns, key=lambda key: len(columns[key]))
        if len(columns[side]) >= per_side:
            side = "left" if side == "right" else "right"
        columns[side].append(row)
    for side, members in columns.items():
        members.sort(key=lambda row: near(row, 1))
        gap = height / max(1, len(members))
        for index, row in enumerate(members):
            boxes[row["id"]] = (8 if side == "left" else 872, gap * (index + 0.5) - 24, 160, 48)
    left = {row["id"] for row in columns["left"]}
    # A link to the far side of the ring goes round the ring, under or over it, instead of behind its boxes.
    far = [row for row in links if (boxes[core_end(row)][0] + w / 2 - cx) * (1 if outer_end(row) in left else -1) > 10]
    pairs = [(row["from"], row["to"]) for row in links if row not in far]

    def side_of(node, other):
        if node in ids:
            return "left" if other in left else "right"
        return "right" if node in left else "left"

    ports = _ports(pairs, boxes, side_of)
    for index, (start, end) in enumerate(pairs):
        x1 = boxes[start][0] + (boxes[start][2] if side_of(start, end) == "right" else 0)
        x2 = boxes[end][0] + (boxes[end][2] if side_of(end, start) == "right" else 0)
        path, length = _curve(x1, ports[index, "from"], x2, ports[index, "to"])
        drawing.link("enter" if start in ids else "return", path, length, (start, end))
    far.sort(key=lambda row: -boxes[outer_end(row)][1])
    for index, row in enumerate(far):
        box, target = boxes[outer_end(row)], boxes[core_end(row)]
        sign, low = (1 if outer_end(row) in left else -1), target[1] + h / 2 >= cy
        x1, y1 = box[0] + (box[2] if sign > 0 else 0), box[1] + box[3] * (0.8 if low else 0.2)
        lane = cy + (ry + h / 2 + 12 + 11 * index) * (1 if low else -1)
        x2, y2 = target[0] + w / 2 - sign * (30 - 18 * index), target[1] + (h if low else 0)
        turn = 10 if low else -10
        if row["to"] in ids:
            path = (f"M{x1},{y1:.1f}C{x1 + sign * 50},{y1:.1f} {x1 + sign * 30},{lane:.1f} {x1 + sign * 110},{lane:.1f}"
                    f"H{x2 - sign * 10:.1f}Q{x2:.1f},{lane:.1f} {x2:.1f},{lane - turn:.1f}V{y2:.1f}")
        else:
            path = (f"M{x2:.1f},{y2:.1f}V{lane - turn:.1f}Q{x2:.1f},{lane:.1f} {x2 - sign * 10:.1f},{lane:.1f}"
                    f"H{x1 + sign * 110}C{x1 + sign * 30},{lane:.1f} {x1 + sign * 50},{y1:.1f} {x1},{y1:.1f}")
        drawing.link("enter" if row["from"] in ids else "return", path, abs(x2 - x1) + abs(lane - y1) + 20, (row["from"], row["to"]))
    ring = f"M{cx},{cy - ry}A{rx},{ry} 0 1 1 {cx - 0.01:.2f},{cy - ry}Z"
    extra = f'<g class="link core"><path class="base" d="{ring}"/>{_run(ring, math.pi * (rx + ry))}</g>'
    for index, row in enumerate(core):
        a = angle[row["id"]] + math.pi / len(core)
        x, y = cx + rx * math.cos(a), cy + ry * math.sin(a)
        turn = math.degrees(math.atan2(ry * math.cos(a), -rx * math.sin(a)))
        extra += f'<path class="chevron" d="M-5,-6L5,0L-5,6" transform="translate({x:.1f},{y:.1f}) rotate({turn:.1f})"/>'
        label = labels.get((row["id"], core[(index + 1) % len(core)]["id"]))
        if label:
            extra += (f'<text class="link-label" x="{cx + (rx - 46) * math.cos(a):.1f}" y="{cy + (ry - 30) * math.sin(a) + 4:.1f}" '
                      f'text-anchor="middle" font-size="12">{e(wrap(label, 96, 12, 1)[0])}</text>')
        drawing.node(row, boxes[row["id"]], number=index + 1)
    extra += (f'<text class="center" x="{cx}" y="{cy - 2}" text-anchor="middle" font-size="18">核心循环</text>'
              f'<text class="center-note" x="{cx}" y="{cy + 18}" text-anchor="middle" font-size="12">{len(core)} 步一轮</text>')
    for row in outer:
        drawing.node(row, boxes[row["id"]])
    return drawing.svg(height, "玩法循环图", ("enter", "return"), "for-wide", extra)


def _play_narrow(spec, name):
    core, outer, ids, links, _ = _play_links(spec)
    drawing = _Drawing(name, 360, 12)
    order = {row["id"]: index for index, row in enumerate(core)}
    height = max(len(core) * 72, len(outer) * 54) + 12
    gap, boxes = height / len(core), {}
    for index, row in enumerate(core):
        boxes[row["id"]] = (28, gap * (index + 0.5) - 21, 146, 42)

    def near(row):
        ends = [order[link[end]] for link in links if row["id"] in (link["from"], link["to"]) for end in ("from", "to") if link[end] in order]
        return sum(ends) / len(ends)

    for index, row in enumerate(sorted(outer, key=near)):
        boxes[row["id"]] = (238, height / len(outer) * (index + 0.5) - 20, 116, 40)
    pairs = [(row["from"], row["to"]) for row in links]
    side_of = lambda node, other: "right" if node in ids else "left"
    ports = _ports(pairs, boxes, side_of)
    for index, (start, end) in enumerate(pairs):
        x1, x2 = (174, 238) if start in ids else (238, 174)
        path, length = _curve(x1, ports[index, "from"], x2, ports[index, "to"])
        drawing.link("enter" if start in ids else "return", path, length, (start, end))
    top, bottom, x = boxes[core[0]["id"]][1] + 21, boxes[core[-1]["id"]][1] + 21, 101
    ring = f"M{x},{top:.1f}V{bottom:.1f}H18Q10,{bottom:.1f} 10,{bottom - 8:.1f}V{top + 8:.1f}Q10,{top:.1f} 18,{top:.1f}Z"
    extra = f'<g class="link core"><path class="base" d="{ring}"/>{_run(ring, 2 * (bottom - top) + 180)}</g>'
    for index, row in enumerate(core):
        if index:
            y = gap * index
            extra += f'<path class="chevron" d="M-5,-6L5,0L-5,6" transform="translate({x},{y:.1f}) rotate(90)"/>'
        drawing.node(row, boxes[row["id"]], number=index + 1)
    extra += f'<path class="chevron" d="M-5,-6L5,0L-5,6" transform="translate(10,{height / 2:.1f}) rotate(-90)"/>'
    for row in outer:
        drawing.node(row, boxes[row["id"]])
    return drawing.svg(height, "玩法循环图", ("enter", "return"), "for-narrow", extra)


def _resource_svg(spec, name, wide):
    nodes = {row["id"]: row for row in spec["nodes"]}
    middle = [row["id"] for row in spec["nodes"] if row["kind"] == "resource"]
    order = {id: index for index, id in enumerate(middle)}

    def near(id):
        ends = [order[link[end]] for link in spec["links"] if id in (link["from"], link["to"]) for end in ("from", "to") if link[end] in order]
        return sum(ends) / len(ends) if ends else len(order)

    given = {row["id"]: index for index, row in enumerate(spec["nodes"])}
    left = sorted((id for id, row in nodes.items() if row["kind"] in ("play", "pay")), key=lambda id: (nodes[id]["kind"] == "pay", near(id), given[id]))
    right = sorted((id for id, row in nodes.items() if row["kind"] == "sink"), key=lambda id: (near(id), given[id]))
    back = [row for row in spec["links"] if row["kind"] == "back"]
    if wide:
        drawing, columns, box, gap, head, lane = _Drawing(name, 1040, 13.5), ((56, 176), (426, 188), (808, 176)), 48, 16, 34, 8
    else:
        drawing, columns, box, gap, head, lane = _Drawing(name, 360, 11.5), ((16, 92), (138, 84), (252, 92)), 44, 14, 26, 3
    lane = min(lane, (36 if wide else 10) / max(1, len(back)))
    body = max(len(left), len(middle), len(right)) * (box + gap)
    bottom = head + body + 6
    height = bottom + (lane * len(back) + 8 if back else 0)
    boxes = {}
    for (x, w), members in zip(columns, (left, middle, right)):
        step = body / len(members)
        for index, id in enumerate(members):
            boxes[id] = (x, head + step * (index + 0.5) - box / 2, w, box)
    straight = [row for row in spec["links"] if row["kind"] in ("produce", "consume")]
    pairs = [(row["from"], row["to"]) for row in straight]
    rank = {id: 0 for id in left} | {id: 1 for id in middle} | {id: 2 for id in right}
    side_of = lambda node, other: "right" if rank[node] < rank[other] else "left"
    ports = _ports(pairs, boxes, side_of, room=0.56)
    for index, row in enumerate(straight):
        start, end = boxes[row["from"]], boxes[row["to"]]
        path, length = _curve(start[0] + start[2], ports[index, "from"], end[0], ports[index, "to"])
        drawing.link("pay" if nodes[row["from"]]["kind"] == "pay" else row["kind"], path, length, (row["from"], row["to"]))
    for row in spec["links"]:
        if row["kind"] == "exchange":  # one resource buys another: an arc beside the middle column
            start, end = boxes[row["from"]], boxes[row["to"]]
            down = start[1] < end[1]
            x, y1, y2 = start[0] + start[2], start[1] + box * (0.92 if down else 0.08), end[1] + box * (0.08 if down else 0.92)
            bulge = 46 if wide else 20
            drawing.link("consume", f"M{x},{y1:.1f}C{x + bulge},{y1:.1f} {x + bulge},{y2:.1f} {x},{y2:.1f}", abs(y2 - y1) + bulge, (row["from"], row["to"]))
    for index, row in enumerate(back):  # under the columns and up to where the play starts again
        start, end = boxes[row["from"]], boxes[row["to"]]
        out, low, r = lane * (index + 1), bottom + lane * index, 5 if wide else 3
        x1, y1, x2, y2 = start[0] + start[2], start[1] + box / 2, end[0], end[1] + box / 2
        path = (f"M{x1},{y1:.1f}H{x1 + out - 1:.1f}Q{x1 + out + r - 1:.1f},{y1:.1f} {x1 + out + r - 1:.1f},{y1 + r:.1f}V{low - r:.1f}"
                f"Q{x1 + out + r - 1:.1f},{low:.1f} {x1 + out - 1:.1f},{low:.1f}H{x2 - out + 1:.1f}Q{x2 - out - r + 1:.1f},{low:.1f} {x2 - out - r + 1:.1f},{low - r:.1f}"
                f"V{y2 + r:.1f}Q{x2 - out - r + 1:.1f},{y2:.1f} {x2 - out + 1:.1f},{y2:.1f}H{x2}")
        drawing.link("back", path, (x1 - x2) + 2 * (low - min(y1, y2)), (row["from"], row["to"]))
    for id, row in nodes.items():
        drawing.node(row, boxes[id])
    heads = "".join(f'<text class="column" x="{x + w / 2}" y="{16 if wide else 13}" text-anchor="middle" font-size="{13 if wide else 11}">{label}</text>'
                    for (x, w), label in zip(columns, ("从哪里来", "资源", "用到哪里")))
    return drawing.svg(height, "资源产出与消耗循环图", ("produce", "consume", "pay", "back"), "for-wide" if wide else "for-narrow", heads)


# -- notes, table and the whole figure ------------------------------------------------------------------------------


def _relations(spec, id, name):
    """[(sentence, detail)] of the links of one node."""
    names = {row["id"]: row["name"] for row in spec["nodes"]}
    kinds = {row["id"]: row["kind"] for row in spec["nodes"]}
    said = {"produce": ("产出", "来自"), "consume": ("用于", "消耗"), "exchange": ("兑换", "用它兑换："), "back": ("推动", "受益于")}
    out = []
    for row in spec["links"]:
        if id not in (row["from"], row["to"]):
            continue
        outgoing = row["from"] == id
        other = names[row["to"] if outgoing else row["from"]]
        if "kind" in row:
            word = said[row["kind"]][0 if outgoing else 1]
        elif outgoing:
            word = "通往" if kinds[id] == "core" else "接回"
        else:
            word = "来自"
        out.append((f"{word}{'' if word.endswith('：') else ' '}{other}", "，".join(filter(None, [row.get("label"), row.get("detail")]))))
    return out


def _notes(spec, hint):
    body = f'<div class="loop-note on" data-note="">{e(hint)}</div>'
    for row in spec["nodes"]:
        relations = "".join(f"<li><b>{e(text)}</b>{'：' + e(detail) if detail else ''}</li>" for text, detail in _relations(spec, row["id"], row["name"]))
        amount = f'<span class="amount">{e(row["amount"])}</span>' if row.get("amount") else ""
        body += (f'<div class="loop-note" data-note="{e(row["id"])}"><div class="loop-note-head"><b>{e(row["name"])}</b>'
                 f'<span class="pill">{KINDS[row["kind"]]}</span>{amount}</div>'
                 + (f"<p>{e(row['detail'])}</p>" if row.get("detail") else "") + (f"<ul>{relations}</ul>" if relations else "") + "</div>")
    return f'<div class="loop-notes" aria-live="polite">{body}</div>'


def _joined(spec, id, kinds, outgoing):
    names = {row["id"]: row["name"] for row in spec["nodes"]}
    here, there = ("from", "to") if outgoing else ("to", "from")
    return "、".join(dict.fromkeys(names[row[there]] for row in spec["links"] if row[here] == id and (not kinds or row["kind"] in kinds)))


def _play_table(spec):
    core, outer, ids, links, _ = _play_links(spec)
    rows = [(f"{index + 1}. {row['name']}", "核心循环", core[index - 1]["name"], core[(index + 1) % len(core)]["name"], row.get("detail", ""))
            for index, row in enumerate(core)]
    crossing = dict(spec, links=links)
    rows += [(row["name"], "外围玩法", _joined(crossing, row["id"], None, False), _joined(crossing, row["id"], None, True), row.get("detail", ""))
             for row in outer]
    return [(("玩法", "位置", "从哪里来", "接到哪里", "说明"), rows)]


def _resource_table(spec):
    rows, rest = [], []
    for row in spec["nodes"]:
        if row["kind"] == "resource":
            used = "、".join(filter(None, [_joined(spec, row["id"], ("consume",), True), _joined(spec, row["id"], ("exchange",), True)]))
            made = "、".join(filter(None, [_joined(spec, row["id"], ("produce",), False), _joined(spec, row["id"], ("exchange",), False)]))
            rows.append((row["name"], made, used, row.get("detail", "")))
        else:
            joined = _joined(spec, row["id"], ("produce", "back"), True)
            rest.append((row["name"] + (f"（{row['amount']}）" if row.get("amount") else ""), KINDS[row["kind"]], joined, row.get("detail", "")))
    return [(("资源", "从哪里来", "用到哪里", "说明"), rows), (("玩法与用途", "类别", "产出或推动", "说明"), rest)]


def _figure(spec, title, drawings, legend, tables, table_id, hint):
    keys = "".join(f'<span class="{kind}"><i></i>{label}</span>' for kind, label in legend)
    buttons = ('<button class="chip" type="button" data-loop-pause>暂停动画</button>'
               '<button class="chip" type="button" data-loop-text>文字版</button>')
    text = "".join(ui.data_table(head, [tuple(map(e, row)) for row in rows], sortable=False, table_id=f"{table_id}-{index}")
                   for index, (head, rows) in enumerate(tables))
    html = (f'<figure class="loop"><div class="chart-head"><b>{e(title)}</b><div class="loop-tools">{buttons}</div></div>'
            f'<div class="loop-legend">{keys}</div>{"".join(drawings)}{_notes(spec, hint)}<div class="loop-table">{text}</div></figure>')
    md = [f"### {title}", ""] + ([spec["summary"], ""] if spec.get("summary") else [])
    for head, rows in tables:
        md += ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head),
               *("| " + " | ".join(cell.replace("|", "/").replace("\n", " ") for cell in row) + " |" for row in rows), ""]
    return html, md


def _name(spec, suffix):
    return f"loop{zlib.crc32(repr(spec).encode()):08x}{suffix}"


HINT = "把鼠标移到一个节点上，或点一下，看它的说明和来去关系。"


def play(spec):
    return _figure(spec, "玩法循环图", (_play_wide(spec, _name(spec, "w")), _play_narrow(spec, _name(spec, "n"))), PLAY_LEGEND,
                   _play_table(spec), "play-loop", HINT)


def resources(spec):
    drawn = {"pay" if row["kind"] == "produce" and next(node for node in spec["nodes"] if node["id"] == row["from"])["kind"] == "pay"
             else "consume" if row["kind"] == "exchange" else row["kind"] for row in spec["links"]}
    return _figure(spec, "资源产出与消耗循环图", (_resource_svg(spec, _name(spec, "w"), True), _resource_svg(spec, _name(spec, "n"), False)),
                   [row for row in RESOURCE_LEGEND if row[0] in drawn], _resource_table(spec), "resource-loop", HINT)
