"""Creator 3.x serialized UI controls projected onto the shared component IR.

Field names and omitted-value defaults were checked against two declarations:
the Creator 3.4.1 engine shipped in a published WeChat package (decorator
initializers of cc.Button, cc.ScrollView, cc.ProgressBar, cc.LabelOutline and
cc.ClickEvent) and the cocos-engine 3.8.8 TypeScript sources installed with
Creator 3.8.8 (cocos/ui/button.ts, scroll-view.ts, progress-bar.ts,
2d/components/label-outline.ts). Both agree for the fields below, which brackets
3.8.7. LabelOutline stopped serializing its own fields in 3.8 (Label carries the
outline), so it is projected only for 3.4.1 sources.
"""
import copy

ENGINE_DECLARATIONS = dict(
    versions=('3.4.1', '3.8.7'),
    evidence=('creator-3.4.1-published-engine-initializers', 'cocos-engine-3.8.8-typescript-sources'))

# source field -> (shared IR alias, declared default)
FIELDS = {
    'cc.Button': {
        '_target': ('_N$target', None), '_transition': ('_N$transition', 0), '_zoomScale': ('zoomScale', 1.2),
        '_duration': ('duration', 0.1), '_interactable': ('interactable', True), 'clickEvents': ('clickEvents', []),
        '_normalSprite': ('_N$normalSprite', None), '_hoverSprite': ('_N$hoverSprite', None),
        '_pressedSprite': ('_N$pressedSprite', None), '_disabledSprite': ('_N$disabledSprite', None),
    },
    'cc.ScrollView': {
        '_content': ('_N$content', None), 'horizontal': ('horizontal', True), 'vertical': ('vertical', True),
        'bounceDuration': ('bounceDuration', 1), 'brake': ('brake', 0.5), 'elastic': ('elastic', True),
        'inertia': ('inertia', True), 'cancelInnerEvents': ('cancelInnerEvents', True), 'scrollEvents': ('scrollEvents', []),
        '_horizontalScrollBar': ('_N$horizontalScrollBar', None), '_verticalScrollBar': ('_N$verticalScrollBar', None),
    },
    'cc.ProgressBar': {
        '_barSprite': ('_N$barSprite', None), '_mode': ('_N$mode', 0), '_totalLength': ('_N$totalLength', 1),
        '_progress': ('_N$progress', 0.1), '_reverse': ('_N$reverse', False),
    },
    'cc.LabelOutline': {'_color': ('_color', [0, 0, 0, 255]), '_width': ('_width', 2)},
    'cc.BlockInputEvents': {},
}
BUTTON_COLORS = {'normalColor': [255, 255, 255, 255], 'hoverColor': [211, 211, 211, 255],
                 'pressedColor': [255, 255, 255, 255], 'disabledColor': [124, 124, 124, 255]}
METADATA = {'__type__', '__prefab', 'node', '_enabled', '_name', '_objFlags', '_id', '__editorExtras__'}


def label_value(value, obj):
    """Rewrite a copied 3.x Label record into the shared Label IR fields in place; return its gaps."""
    value['_N$file'] = value.pop('_font', None)
    value['_string'] = value.get('_string', 'label')
    value['_horizontalAlign'] = value.get('_horizontalAlign', 1)
    value['_verticalAlign'] = value.get('_verticalAlign', 1)
    value['_styleFlags'] = sum(bit for field, bit in (('_isBold', 1), ('_isItalic', 2), ('_isUnderline', 4))
                               if value.pop(field, False))
    for field in ('_actualFontSize', '_enableOutline', '_outlineWidth', '_outlineColor', '_underlineHeight'):
        value.pop(field, None)
    gaps = ['Label shadow requires a separate adapter'] if obj.get('_enableShadow') else []
    for field in ('_enableShadow', '_shadowColor', '_shadowOffset', '_shadowBlur'):
        value.pop(field, None)
    return gaps


def supported(typ, version):
    return typ in FIELDS and (typ != 'cc.LabelOutline' or version == '3.4.1')


def project(namespace, index, obj, version):
    """Return (component, gaps) for an audited 3.x control; unknown fields stay gaps."""
    from ..normalize import component_ir, vector
    typ = obj['__type__']
    fields = FIELDS[typ]
    value = {k: copy.deepcopy(obj[k]) for k in METADATA - {'__prefab', '__editorExtras__'} if k in obj}
    defaults, gaps = {}, []
    for source, (alias, default) in fields.items():
        if source in obj and obj[source] == {}:
            # Published packs keep an empty object for a reference whose target was not exported.
            value[alias] = None
            gaps.append('Creator ' + version + ' ' + typ + '.' + source + ' is an empty serialized reference')
        elif source in obj:
            value[alias] = copy.deepcopy(obj[source])
        else:
            value[alias] = copy.deepcopy(default)
            defaults[alias] = dict(sourceField=source, value=default)
    colors = {}
    if typ == 'cc.Button':
        for name, default in BUTTON_COLORS.items():
            source = '_' + name
            if source in obj:
                colors[name] = vector(obj[source], ['r', 'g', 'b', 'a'], default)
            else:
                colors[name] = list(default)
                defaults[name] = dict(sourceField=source, value=default)
    if typ == 'cc.LabelOutline' and isinstance(value['_color'], list):
        value['_color'] = dict(zip(('r', 'g', 'b', 'a'), value['_color']))
    known = set(fields) | METADATA | ({'_' + n for n in BUTTON_COLORS} if typ == 'cc.Button' else set())
    gaps.extend('unknown Creator ' + version + ' ' + typ + ' field: ' + key for key in obj if key not in known)
    component, missing = component_ir(namespace, index, value)
    gaps.extend(missing)
    if typ == 'cc.ScrollView':
        component.update({k: value[k] for k in ('bounceDuration', 'brake', 'elastic', 'inertia', 'cancelInnerEvents')})
    if typ == 'cc.Button':
        component['sourceColors'] = colors
        component['sourceSprites'] = {name: component_ref(value['_N$' + name], namespace)
                                      for name in ('normalSprite', 'hoverSprite', 'pressedSprite', 'disabledSprite')}
        if component['transition'] == 2:
            gaps.append('Button sprite transition needs native SpriteFrame binding for its state sprites')
    component['sourceControlProfile'] = dict(version=version, defaults=defaults, **ENGINE_DECLARATIONS)
    return component, gaps


def component_ref(value, namespace):
    from ..normalize import ref
    return ref(value, namespace)
