"""Native components that show a source component the static conversion cannot express exactly.

The compatibility code shows these components itself, so a project that has it ignores this plan. A project without it
would otherwise leave them out: a label whose font is not in the package would show no text at all. Each substitute
uses the source's own values; what it cannot keep is named in ``limits`` and reported with the conversion's gaps.

==================  ===============================================================================
source              substitute
==================  ===============================================================================
cc.Label            CreatorText, a UnityEngine.UI.Text with Creator's line breaks, and Unity's built-in dynamic font
cc.RichText         the same, with the source markup rewritten as Unity rich text
cc.LabelOutline     CreatorLabelOutline on the label of the same node
cc.LabelShadow      UnityEngine.UI.Shadow on the label of the same node
cc.Mask             UnityEngine.UI.Mask with an ellipse, an image, or the area around a rectangle
sp.Skeleton         the native Spine control (spine-unity 4.3), when the runtime is installed
cc.Camera           UnityEngine.Camera; the interface itself is drawn by its Canvas and needs none
==================  ===============================================================================
"""
import json
import re

LABELS = ('cc.Label', 'cc.RichText')
DRAWN = ('cc.Sprite', 'cc.Label', 'cc.RichText')
GRAPHIC_KINDS = ('text', 'richText', 'mask')
TAG = re.compile(r'<(/?)\s*([a-zA-Z]*)\s*=?\s*([^<>]*?)\s*(/?)>')
COLORS = dict(black='#000000', blue='#0000ff', cyan='#00ffff', gray='#808080', grey='#808080', green='#008000',
              magenta='#ff00ff', orange='#ffa500', red='#ff0000', white='#ffffff', yellow='#ffff00')


def markup(value):
    """Creator rich text as Unity rich text, and the tags that Unity has no counterpart for."""
    out, opened, dropped, cursor = [], [], set(), 0
    for match in TAG.finditer(value):
        out.append(value[cursor:match.start()])
        cursor = match.end()
        closing, name, argument, single = match[1], match[2].lower(), match[3].strip('\'" '), match[4]
        if closing:  # Creator closes the innermost tag whatever the closing tag is called.
            if opened and (written := opened.pop()):
                out.append('</' + written + '>')
        elif name == 'br':
            out.append('\n')
        elif single:
            dropped.add(name)  # <img src='...'/>
        elif name in ('b', 'i'):
            out.append('<' + name + '>')
            opened.append(name)
        elif name == 'color' and re.fullmatch(r'#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})', color := COLORS.get(argument.lower(), argument)):
            out.append('<color=' + ('#' + ''.join(part * 2 for part in color[1:]) if len(color) == 4 else color) + '>')
            opened.append('color')
        elif name == 'size' and argument.isdecimal():
            out.append('<size=' + argument + '>')
            opened.append('size')
        else:  # An unsupported tag keeps its text; its closing tag must not close another one.
            dropped.add(name)
            opened.append(None)
    out.append(value[cursor:])
    out.extend('</' + name + '>' for name in reversed(opened) if name)
    return ''.join(out), sorted(dropped)


def _authored(component):
    return json.loads(component.get('nativeSourceFields') or '{}')


def _asset(authored, field, resolve):
    reference = authored.get('v_' + field)
    return resolve(reference['assetId']) if isinstance(reference, dict) and reference.get('assetId') else None


def _substitute(component, siblings, resolve, sprites, spine):
    kind, authored = component['type'], _authored(component)
    if kind == 'cc.Label':
        reason = 'font' if component.get('font') else 'system-font'
        return dict(kind='text', limits=['字体用 Unity 自带字体代替' if reason == 'font' else '系统字体用 Unity 自带字体代替'])
    if kind == 'cc.RichText':
        text, dropped = markup(component.get('text') or '')
        limits = ['字体用 Unity 自带字体代替']
        return dict(kind='richText', markup=text, limits=limits + (['没有还原的富文本标签：' + '、'.join(dropped)] if dropped else []))
    labelled = any(other['type'] in LABELS for other in siblings)
    if kind == 'cc.LabelOutline' and labelled:
        return dict(kind='outline', limits=[])
    if kind == 'cc.LabelShadow' and labelled and component.get('shadowColor'):
        return dict(kind='shadow', color=component['shadowColor'], offset=component['shadowOffset'],
                    limits=['阴影没有模糊'] if component.get('shadowBlur') else [])
    if kind == 'cc.Mask' and component.get('maskType') in (0, 1, 2):
        shape, frame = component['maskType'], _asset(authored, 'spriteFrame', resolve)
        if component.get('inverted') and shape != 0 or shape == 2 and frame not in sprites:
            return None
        return dict(kind='mask', shape='around' if component.get('inverted') else ('rectangle', 'ellipse', 'image')[shape],
                    sprite=frame if shape == 2 else None, segments=authored.get('v_segments', 64),
                    limits=['图片遮罩按不透明度大于 0 裁剪'] if shape == 2 else [])
    if kind == 'cc.Camera':
        return dict(kind='camera', depth=authored.get('v_depth', 0), limits=['界面由 Canvas 直接显示，相机只保留层级顺序'])
    if kind == 'sp.Skeleton' and spine:
        return dict(kind='spine', limits=[], control=dict(
            kind='spine', skeleton=_asset(authored, 'skeletonData', resolve), skin=authored.get('v_defaultSkin') or '',
            animation=authored.get('v_animation') or '', loop=authored.get('v_loop', True),
            premultipliedAlpha=authored.get('v_premultipliedAlpha', True), timeScale=authored.get('v_timeScale', 1)))
    return None


def plan(components, resolve, sprites, spine):
    """Give every unconverted component that has a substitute its ``substitute``; the component stays unconverted."""
    by_node = {}
    for component in components:
        by_node.setdefault(component['node'], []).append(component)
    # Unity draws one Graphic per node. Where the source has two, the first one is shown and the other is reported.
    drawn = {c['node'] for c in components if c.get('convertible') and c['type'] in DRAWN}
    for component in components:
        if component.get('convertible') or component.get('nativeControl') or component.get('behaviorBinding'):
            continue
        found = _substitute(component, by_node[component['node']], resolve, sprites, spine)
        if not found or found['kind'] in GRAPHIC_KINDS and component['node'] in drawn:
            continue
        if found['kind'] in GRAPHIC_KINDS:
            drawn.add(component['node'])
        component['substitute'] = found


EDGE = re.compile(r'COCOS3\w*_(?:TEXTURE|IMAGE)_EDGE at (\S+): ')
MISSING = ('MISSING_OR_AMBIGUOUS_FILE', 'MISSING_TEXTURE', 'MISSING_NATIVE', 'MISSING_SPINE_INPUT')
FIELDS = {'cc.Sprite': 'spriteFrame', 'sp.Skeleton': 'skeletonData', 'cc.Mask': 'spriteFrame'}


def _pictures(asset, assets, resolve):
    """The textures an unconverted asset draws with, and the pictures those textures name."""
    for reference in asset.get('references') or []:
        source = assets.get(resolve(asset['sourceId'].partition(':')[0] + ':' + reference), {})
        if source.get('kind') == 'cc.Texture2D':
            yield from (resolve(source['sourceId'].partition(':')[0] + ':' + picture) for picture in source.get('references') or [])
        yield source.get('sourceId')


def missing_from_source(plan, resolve, manifest=None):
    """Name, for each component and field, the asset whose file the source does not contain.

    Nothing can be converted for these. The report lists them as content to add to the source, apart from what the
    conversion failed to keep."""
    from ..normalize import asset_name
    absent = {row['sourceId'] for row in plan['diagnostics'] if row['code'] in MISSING and row.get('sourceId')}
    # A frame is refused for the texture or picture it stands on, which its own message names.
    absent |= {row['sourceId'] for row in plan['diagnostics'] if row['code'] == 'UNSUPPORTED_ASSET_SEMANTIC' and row.get('sourceId')
               and (match := EDGE.match(row['message'])) and match[1] in absent}
    # A skeleton is read later, from the same inventory: it cannot be shown without every picture of its atlas.
    assets = {row['sourceId']: row for row in (manifest or {}).get('assets') or []}
    # The record of a picture can be there without the picture itself.
    supplied = {asset_name(row) for row in assets.values() if row.get('native') or row.get('document') and row.get('kind') != 'cc.ImageAsset'}
    absent |= {row['sourceId'] for row in assets.values() if row.get('kind') == 'sp.SkeletonData' and any(
        picture in absent and asset_name(assets[picture]) not in supplied for picture in _pictures(row, assets, resolve) if picture in assets)}
    def gone(reference):
        if not isinstance(reference, str):
            return False
        found = resolve(reference)
        # An asset that no given bundle lists belongs to a bundle that was not given. '#' names an object, not an asset.
        return found in absent or bool(assets) and '#' not in found and found not in assets
    for component in plan['components']:
        field = FIELDS.get(component['type'])
        asset = component.get(field) or field and (_authored(component).get('v_' + field) or {}).get('assetId')
        if field and gone(asset):
            component['missingSourceAsset'] = asset
        binding = component.get('staticFieldBinding') or {}
        fields = [row['sourceFieldName'] for row in binding.get('fields') or [] if any(
            gone(reference) for reference in [row.get('refValue'), *(row.get('refValues') or [])] if reference)]
        if fields:
            component['missingSourceFields'] = fields
