"""Check what a running Player's UI looks like, from the play probe `inspect-tree` visual fields.

Component parity (ui_parity) proves that every source component has its Unity component; it cannot see a background
that renders as a white rectangle, text drawn at half its size, or per-character labels piled on each other. This
audit reads the optional visual fields the probe records for nodes active in the hierarchy (screen rect `r`, local
size `sz`, inherited CanvasGroup alpha `ga`, Image/RawImage state `img`, Text/TextMeshPro state `txt`), optionally a
screenshot of the same frame and a source visual map (source node id -> source font size, overflow, color, sprite
frame), and reports rule findings. Every threshold has a documented default and can be overridden.

Rules: white-block, tiny-text, text-overlap, missing-sprite, zero-size-visible, color-differs. Findings are review
leads, not verdicts: runtime code may change colors, sizes and sprites on purpose; exemptions take a path glob.
"""

from collections import Counter, defaultdict
from fnmatch import fnmatchcase

CONTRACT = 'grea-ui-visual-audit/1'
SOURCE_CONTRACT = 'grea-ui-source-visual/1'

DEFAULTS = dict(
    minAlpha=0.05,              # effective alpha (CanvasGroup chain x graphic color alpha) below which a node is unseen
    whiteBlockMinArea=0.04,     # fraction of the screen an Image/RawImage must cover to be a white-block candidate
    whiteBlockMinAlpha=0.5,     # effective alpha a white-block candidate needs
    whiteColorMin=0.85,         # an untextured graphic is white when every RGB channel of its color is at least this
    whitePixelMin=235,          # screenshot channel value (0-255) counted as white
    whitePixelFraction=0.9,     # share of white pixels that makes a screenshot region a white block
    whiteUnconfirmedFraction=0.05,  # below this share an untextured candidate is reported as covered (warning)
    minFontPixels=16,           # rendered font size in screen pixels below which text is tiny
    minFontScreenHeight=1334,   # screen height minFontPixels is given for; it scales with the actual screen height
    sourceFontRatio=0.75,       # rendered size / source font size below which text is smaller than the source
    buttonTextRectRatio=0.25,   # single-line text inside a button smaller than this share of the button height
    buttonAncestorLevels=3,     # how many ancestors are searched for the owning button
    buttonMaxScreenHeight=0.12,  # buttons taller than this share of the screen (cards, full-screen taps) are not judged
    overlapRatio=0.3,           # intersection / smaller text box at which two texts overlap
    overlapMaxGroup=200,        # texts compared pairwise per group
    zeroSizePixels=1.0,         # screen width or height below which a visible graphic has no size
    colorDifference=0.35,       # largest RGB channel difference (0-1) between Unity and source color
)

RULES = ('white-block', 'tiny-text', 'text-overlap', 'missing-sprite', 'zero-size-visible', 'color-differs')
ERROR_SHADERS = ('Hidden/InternalErrorShader',)


def _rect(node):
    r = node.get('r')
    if isinstance(r, list) and len(r) == 4 and all(isinstance(v, (int, float)) for v in r):
        return [float(v) for v in r]
    return None


def _area(r):
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _clip(r, w, h):
    return [max(0.0, r[0]), max(0.0, r[1]), min(float(w), r[2]), min(float(h), r[3])]


def _intersection(a, b):
    return _area([max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])])


def _parent(path):
    return path.rsplit('/', 1)[0] if '/' in path else ''


def _graphic_alpha(node, part):
    color = (node.get(part) or {}).get('col') or [1, 1, 1, 1]
    return float(node.get('ga', 1)) * float(color[3] if len(color) > 3 else 1)


def _scale(node, axis):
    r, sz = _rect(node), node.get('sz')
    if not r or not isinstance(sz, list) or len(sz) != 2 or not sz[axis]:
        return 1.0
    return abs((r[2 + axis] - r[axis]) / sz[axis]) if sz[axis] else 1.0


def _text_box(node):
    """Screen box of the text itself: preferred size placed in the rect by its alignment."""
    r, txt = _rect(node), node['txt']
    rw, rh = txt.get('rw'), txt.get('rh')
    pw, ph = txt.get('pw'), txt.get('ph')
    if not r or not all(isinstance(v, (int, float)) and v > 0 for v in (rw, rh)) or not all(isinstance(v, (int, float)) for v in (pw, ph)):
        return r
    sx, sy = (r[2] - r[0]) / rw, (r[3] - r[1]) / rh
    width = (pw if str(txt.get('ho')) == 'Overflow' else min(pw, rw)) * sx
    height = (ph if str(txt.get('vo', txt.get('ho'))) == 'Overflow' else min(ph, rh)) * sy
    align = str(txt.get('al') or '')
    cx = (r[0] + r[2]) / 2
    x0 = r[0] if 'Left' in align else r[2] - width if 'Right' in align else cx - width / 2
    if 'Upper' in align or 'Top' in align:
        y0 = r[3] - height
    elif 'Lower' in align or 'Bottom' in align:
        y0 = r[1]
    else:
        y0 = (r[1] + r[3]) / 2 - height / 2
    return [x0, y0, x0 + width, y0 + height]


class Screenshot:
    """RGB pixels of the same frame; rects are probe screen rects (origin bottom-left) scaled to the image."""

    def __init__(self, path, screen):
        from PIL import Image

        with Image.open(path) as image:
            self.image = image.convert('RGB')
        self.sx = self.image.width / screen[0]
        self.sy = self.image.height / screen[1]

    def white_fraction(self, r, minimum):
        box = (int(r[0] * self.sx), int(self.image.height - r[3] * self.sy), int(r[2] * self.sx), int(self.image.height - r[1] * self.sy))
        if box[2] - box[0] < 1 or box[3] - box[1] < 1:
            return None
        from PIL import ImageChops

        red, green, blue = self.image.crop(box).split()
        histogram = ImageChops.darker(ImageChops.darker(red, green), blue).histogram()
        return round(sum(histogram[int(minimum):]) / sum(histogram), 3)


def audit(nodes, screen=None, screenshot=None, source=None, exemptions=None, thresholds=None, window=None):
    """Rule findings for one inspect-tree node list. `source` is a source visual map's `nodes` object."""
    t = dict(DEFAULTS, **(thresholds or {}))
    unknown = set(thresholds or {}) - set(DEFAULTS)
    if unknown:
        raise ValueError('Unknown visual-audit thresholds: ' + ', '.join(sorted(unknown)))
    nodes = [n for n in nodes or () if isinstance(n, dict) and isinstance(n.get('p'), str)]
    # Sibling paths are not unique (repeated list items share a path), so parents come from the pre-order sequence.
    parent_of, stack = {}, []
    for index, node in enumerate(nodes):
        while stack and nodes[stack[-1]]['p'] != _parent(node['p']):
            stack.pop()
        parent_of[index] = stack[-1] if stack else None
        stack.append(index)
    if not screen:
        rects = [_rect(n) for n in nodes if _rect(n)]
        screen = [max(r[2] for r in rects), max(r[3] for r in rects)] if rects else [1, 1]
    width, height = float(screen[0]), float(screen[1])
    shot = Screenshot(screenshot, screen) if screenshot else None
    source = source or {}
    findings = []

    def add(rule, severity, node, **evidence):
        findings.append(dict(rule=rule, severity=severity, path=node['p'], **evidence))

    def source_of(node):
        return source.get(((node.get('src') or {}).get('id')) or '') or {}

    def visible(node, part):
        data = node.get(part)
        # A stencil Mask that hides its own graphic renders with a ColorMask 0 material: it writes no color.
        if part == 'img' and data and 'ColorMask:0' in str(data.get('mat') or ''):
            return False
        return bool(node.get('active') and data and data.get('on', True) and _graphic_alpha(node, part) > t['minAlpha'])

    def collapsed(node):
        """Screen rect squeezed below zeroSizePixels although the node's own rect has a size (scale 0, a collapsed parent)."""
        r, size = _rect(node), node.get('sz')
        sized = isinstance(size, list) and len(size) == 2 and all(isinstance(v, (int, float)) and v >= t['zeroSizePixels'] for v in size)
        return bool(r and sized and (r[2] - r[0] < t['zeroSizePixels'] or r[3] - r[1] < t['zeroSizePixels']))

    def squeezed(node):
        r = _rect(node)
        return bool(r and (r[2] - r[0] < t['zeroSizePixels'] or r[3] - r[1] < t['zeroSizePixels']))

    def decoration(index):
        """A stroke/outline/shadow copy under a label with the same text is judged with the label."""
        parent = parent_of[index]
        return parent is not None and bool(nodes[parent].get('txt')) and (nodes[parent].get('t') or '').strip() == (nodes[index].get('t') or '').strip()

    # The tree root is the converted prefab root: its screen/local ratio is the canvas factor, so a node's scale
    # relative to the root compares with the source node's scale relative to the source prefab root.
    root = nodes[0] if nodes else None
    root_scale = _scale(root, 1) if root and _rect(root) and not collapsed(root) else None
    texts, hidden = [], defaultdict(list)
    min_pixels = t['minFontPixels'] * height / t['minFontScreenHeight']
    for index, node in enumerate(nodes):
        r = _rect(node)
        on_screen = r is not None and r[2] > 0 and r[3] > 0 and r[0] < width and r[1] < height
        src = source_of(node)
        bindings = [b.get('type') for b in (node.get('src') or {}).get('b') or ()]
        if visible(node, 'img') and on_screen:
            img = node['img']
            area = _area(_clip(r, width, height)) / (width * height)
            alpha = _graphic_alpha(node, 'img')
            color = (img.get('col') or [1, 1, 1, 1])[:3]
            untextured = not img.get('tex') or img.get('tn') == 'UnityWhite'
            if img.get('stencilOnly') and img.get('stencilColorWrites') and alpha > 0 and not img.get('emptyMesh'):
                add('white-block', 'error', node, reasons=['stencil-graphic-writes-color'], color=color, alpha=alpha)
            elif not (img.get('emptyMesh') or img.get('stencilOnly')) and area >= t['whiteBlockMinArea'] and alpha >= t['whiteBlockMinAlpha']:
                reasons = []
                if untextured and min(color) >= t['whiteColorMin']:
                    reasons.append('untextured-white')
                if not img.get('mat') or not img.get('sh') or img.get('shOk') is False or img.get('sh') in ERROR_SHADERS:
                    reasons.append('shader-missing')
                fraction = shot.white_fraction(_clip(r, width, height), t['whitePixelMin']) if shot else None
                if fraction is not None and fraction >= t['whitePixelFraction']:
                    reasons.append('screenshot-white')
                if reasons:
                    covered = fraction is not None and fraction < t['whiteUnconfirmedFraction']
                    severity = 'error' if set(reasons) - {'screenshot-white'} and not covered else 'warning'
                    add('white-block', severity, node, reasons=reasons, screenArea=round(area, 3), alpha=round(alpha, 3),
                        color=color, texture=img.get('tn'), shader=img.get('sh'), material=img.get('mat'),
                        whiteFraction=fraction, covered=covered)
            if img.get('k') == 'Image' and untextured and not img.get('stencilOnly') and (
                    'cc.Sprite' in bindings or 'spriteFrame' in src.get('sprite', {})):
                frame = src.get('sprite', {}).get('spriteFrame')
                if frame:
                    add('missing-sprite', 'error', node, reason='source-frame-lost', sourceSpriteFrame=frame, color=color)
                elif not img.get('emptyMesh') and 'spriteFrame' in src.get('sprite', {}):
                    add('missing-sprite', 'warning', node, reason='source-without-frame', color=color,
                        note='the source draws nothing without a frame; the Image draws a colored rectangle')
                elif not img.get('emptyMesh'):
                    add('missing-sprite', 'warning', node, reason='source-sprite', color=color)
        if collapsed(node) and any(visible(node, part) and (node.get('t', '').strip() if part == 'txt' else node[part].get('tex'))
                                   for part in ('img', 'txt')):
            top = index  # Report a collapsed subtree once, at its topmost collapsed node.
            while parent_of[top] is not None and squeezed(nodes[parent_of[top]]):
                top = parent_of[top]
            hidden[top].append(node['p'])
        if src.get('color') and on_screen:
            for part in ('img', 'txt'):
                if visible(node, part) and node[part].get('col'):
                    mine = node[part]['col'][:3]
                    theirs = [c / 255 for c in src['color'][:3]]
                    difference = max(abs(a - b) for a, b in zip(mine, theirs))
                    if difference > t['colorDifference']:
                        add('color-differs', 'warning', node, part=part, color=[round(c, 3) for c in mine],
                            sourceColor=src['color'], difference=round(difference, 3))
                    break
        if visible(node, 'txt') and on_screen and not collapsed(node) and (node.get('t') or '').strip() and not decoration(index):
            texts.append(index)
            txt = node['txt']
            rendered = txt.get('rs') if isinstance(txt.get('rs'), (int, float)) else txt.get('fs')
            if not isinstance(rendered, (int, float)):
                continue
            pixels = rendered * _scale(node, 1)
            reasons, evidence = [], dict(fontSize=txt.get('fs'), renderedSize=rendered, screenPixels=round(pixels, 1))
            if pixels < min_pixels:
                reasons.append('below-minimum')
                evidence['minimumPixels'] = round(min_pixels, 1)
            label = src.get('label') or {}
            if isinstance(label.get('fontSize'), (int, float)) and label['fontSize'] > 0 and label.get('overflow') != 2:
                ratio = rendered / label['fontSize']
                scale = src.get('rootScale')
                if root_scale and isinstance(scale, list) and len(scale) == 2 and scale[1]:
                    # Compare on screen: own font size times the scale relative to the window root on both sides.
                    ratio = (rendered * _scale(node, 1) / root_scale) / (label['fontSize'] * abs(scale[1]))
                if ratio < t['sourceFontRatio']:
                    reasons.append('smaller-than-source')
                    evidence.update(sourceFontSize=label['fontSize'], sourceOverflow=label.get('overflow'), ratio=round(ratio, 3))
                    if scale:
                        evidence['sourceRootScale'] = scale
            if txt.get('fit') and isinstance(txt.get('min'), (int, float)) and txt['min'] < (txt.get('fs') or 0) and rendered <= txt['min'] + 0.5:
                reasons.append('auto-size-at-minimum')
                evidence.update(autoSizeMin=txt['min'], autoSizeMax=txt.get('max'))
            if '\n' not in node.get('t', ''):
                owner = index
                for _ in range(t['buttonAncestorLevels'] + 1):
                    candidate = nodes[owner]
                    if any(c.split('(')[0] == 'Button' for c in candidate.get('c') or ()) and _rect(candidate):
                        owner_height = _rect(candidate)[3] - _rect(candidate)[1]
                        if 0 < owner_height <= t['buttonMaxScreenHeight'] * height and pixels < t['buttonTextRectRatio'] * owner_height:
                            reasons.append('small-for-button')
                            evidence.update(button=candidate['p'], buttonPixels=round(owner_height, 1))
                        break
                    if parent_of[owner] is None:
                        break
                    owner = parent_of[owner]
            if reasons:
                severity = 'error' if 'smaller-than-source' in reasons else 'warning'
                add('tiny-text', severity, node, reasons=reasons, text=node['t'][:80], **evidence)
    for top, paths in hidden.items():
        add('zero-size-visible', 'warning', nodes[top], rect=_rect(nodes[top]), size=nodes[top].get('sz'),
            contentNodes=len(paths), examples=paths[:5])

    # Text overlap: siblings, or cousins when each text sits in a wrapper of its own (per-character layouts).
    per_parent = Counter(parent_of[i] for i in texts)
    groups = defaultdict(list)
    for i in texts:
        parent = parent_of[i]
        groups[parent if per_parent[parent] > 1 or parent is None else parent_of[parent]].append(nodes[i])
    for key, members in groups.items():
        boxes = [(n, _text_box(n)) for n in members[:t['overlapMaxGroup']]]
        for i, (a, box_a) in enumerate(boxes):
            for b, box_b in boxes[i + 1:]:
                if not box_a or not box_b:
                    continue
                smaller = min(_area(box_a), _area(box_b))
                if smaller <= 0:
                    continue
                ratio = _intersection(box_a, box_b) / smaller
                if ratio < t['overlapRatio']:
                    continue
                same = a['t'].strip() == b['t'].strip()
                if same:  # Shadow/outline copies of one label sit almost on top of each other on purpose.
                    continue
                add('text-overlap', 'warning', a, other=b['p'], text=a['t'][:40], otherText=b['t'][:40],
                    overlap=round(ratio, 3), box=[round(v, 1) for v in box_a], otherBox=[round(v, 1) for v in box_b])

    kept, exempted = [], []
    for finding in findings:
        rule = next((e for e in exemptions or () if _exempt(e, finding, window)), None)
        (exempted if rule else kept).append(dict(finding, exemption=rule.get('reason')) if rule else finding)
    counts = Counter(f['rule'] for f in kept)
    errors = sum(1 for f in kept if f['severity'] == 'error')
    visual = sum(1 for n in nodes if 'r' in n or 'img' in n or 'txt' in n)
    return dict(contract=CONTRACT, window=window, status='issues' if kept else 'passed' if visual else 'not_checked', screen=[width, height],
                nodes=len(nodes), visualNodes=visual, screenshot=bool(shot), sourceMap=bool(source),
                errors=errors, warnings=len(kept) - errors, rules=dict(sorted(counts.items())),
                exempted=len(exempted), thresholds=t, findings=kept, exemptedFindings=exempted,
                scope='Rule leads from probe visual fields; runtime code may change colors, sizes and sprites on purpose. '
                      'Pixels are judged only for white blocks and only where a screenshot of the same frame is given.')


def _exempt(entry, finding, window):
    if entry.get('window') and not fnmatchcase(window or '', entry['window']):
        return False
    if entry.get('rules') and finding['rule'] not in entry['rules']:
        return False
    return fnmatchcase(finding['path'], entry.get('path', '*'))


def read_exemptions(document):
    rows = document.get('exemptions') if isinstance(document, dict) else document
    if not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get('path', '*'), str) for r in rows):
        raise ValueError('Exemptions must be a list (or {"exemptions": [...]}) of {path, window?, rules?, reason}')
    for row in rows:
        if set(row) - {'path', 'window', 'rules', 'reason'} or not isinstance(row.get('reason'), str) or not row['reason']:
            raise ValueError('Each exemption needs a reason and only path, window, rules')
        if 'rules' in row and (not isinstance(row['rules'], list) or set(row['rules']) - set(RULES)):
            raise ValueError('Exemption rules must name known rules: ' + ', '.join(RULES))
    return rows


# ---- Source visual map ----------------------------------------------------------------------------------------

LABEL_FIELDS = ('fontSize', 'lineHeight', 'overflow', 'horizontalAlign', 'verticalAlign', 'spacing', 'wrap', 'enableWrapText', 'maxWidth')
SPRITE_FIELDS = ('spriteFrame', 'mode', 'sizeMode', 'trim')


def _field(component, key):
    if key in component:
        return component[key]
    raw = component.get('sourceData') or {}
    for name in ('_' + key, '_N$' + key, key):
        if name in raw:
            value = raw[name]
            if isinstance(value, dict) and '__sourceId__' in value:
                return value['__sourceId__']
            if isinstance(value, dict) and 'assetId' in value:
                return value['assetId']
            return value
    return None


def source_visual_map(document):
    """Source node id -> what the source draws: node size/color/opacity, label font metrics, sprite frame.

    `document` is a normalized recovery IR (or a target plan) with `nodes` and `components` keyed by `sourceId`;
    node ids are the ids converted nodes carry in RecoveredSourceNode (the probe's `src.id`).
    """
    nodes = document.get('nodes') if isinstance(document, dict) else None
    components = document.get('components') if isinstance(document, dict) else None
    if not isinstance(nodes, list) or not isinstance(components, list):
        raise ValueError('Expected a recovery IR or plan with nodes and components')
    by_node = defaultdict(list)
    for component in components:
        if isinstance(component, dict) and isinstance(component.get('node'), str):
            by_node[component['node']].append(component)
    by_id = {n['sourceId']: n for n in nodes if isinstance(n, dict) and isinstance(n.get('sourceId'), str)}

    def root_scale(node):
        """Scale relative to the topmost ancestor (the prefab root, which a converted window root stands for)."""
        sx = sy = 1.0
        seen = set()
        while node and node.get('parent') in by_id and node['sourceId'] not in seen:
            seen.add(node['sourceId'])
            scale = node.get('scale') or [1, 1]
            sx, sy = sx * float(scale[0]), sy * float(scale[1])
            node = by_id[node['parent']]
        return [round(sx, 4), round(sy, 4)]

    out = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get('sourceId'), str):
            continue
        entry = {}
        for component in by_node.get(node['sourceId'], ()):
            kind = component.get('type')
            if component.get('enabled') is False:
                continue
            if _field(component, 'fontSize') is not None and 'label' not in entry:
                label = dict(type=kind, text=(_field(component, 'text') if _field(component, 'text') is not None else _field(component, 'string')))
                label.update({k: _field(component, k) for k in LABEL_FIELDS if _field(component, k) is not None})
                entry['label'] = label
            elif kind and kind.endswith('Sprite') and 'sprite' not in entry:
                sprite = {k: _field(component, k) for k in SPRITE_FIELDS if _field(component, k) is not None}
                sprite.setdefault('spriteFrame', _field(component, 'spriteFrame'))
                if component.get('materials'):
                    sprite['materials'] = component['materials']
                entry['sprite'] = dict(sprite, componentType=kind)
        color = node.get('color')
        opacity = node.get('opacity', 255)
        tinted = isinstance(color, list) and len(color) >= 3 and (list(color[:3]) != [255, 255, 255] or opacity != 255)
        if not entry and not tinted:
            continue
        entry.update(name=node.get('name'), size=node.get('size'), scale=node.get('scale'), active=node.get('active'),
                     rootScale=root_scale(node))
        if isinstance(color, list):
            entry['color'] = list(color[:3]) + [opacity]
        out[node['sourceId']] = entry
    return dict(contract=SOURCE_CONTRACT, nodes=out, count=len(out))


# ---- Commands -------------------------------------------------------------------------------------------------

def run(tree, out, screenshot=None, source_map=None, exemptions=None, thresholds=None, window=None):
    from grea.kernel.io import load, new_output, read, write_json

    data = load(read(tree))
    nodes = data.get('nodes') if isinstance(data, dict) else data
    if not isinstance(nodes, list):
        raise ValueError('The tree file must be the probe inspect-tree node list or an object with "nodes"')
    screen = data.get('screen') if isinstance(data, dict) else None
    if not screen and screenshot:
        from PIL import Image

        with Image.open(screenshot) as image:
            screen = list(image.size)
    window = window or (data.get('window') if isinstance(data, dict) else None)
    source = load(read(source_map, max_bytes=512 * 1024 * 1024))['nodes'] if source_map else None
    rules = read_exemptions(load(read(exemptions))) if exemptions else None
    limits = load(read(thresholds)) if thresholds else None
    report = audit(nodes, screen, screenshot, source, rules, limits, window)
    inputs = [p for p in (tree, screenshot, source_map, exemptions, thresholds) if p]
    stage = new_output(out, inputs)
    write_json(stage / 'ui-visual-audit.json', report)
    return dict({k: v for k, v in report.items() if k not in ('findings', 'exemptedFindings', 'thresholds')},
                report=str(stage / 'ui-visual-audit.json'))


def run_source_map(ir, out):
    from grea.kernel.io import load, new_output, read, write_json

    document = load(read(ir, max_bytes=1024 * 1024 * 1024), max_nodes=50_000_000)
    result = source_visual_map(document)
    stage = new_output(out, [ir])
    write_json(stage / 'source-visual.json', result)
    labels = sum(1 for n in result['nodes'].values() if 'label' in n)
    sprites = sum(1 for n in result['nodes'].values() if 'sprite' in n)
    return dict(status='ok', nodes=result['count'], labels=labels, sprites=sprites, report=str(stage / 'source-visual.json'))
