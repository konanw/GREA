"""Native Unity controls for Creator 3.x sources, decided when the Unity plan is made.

The default Unity plan leaves Creator 3.x controls to the source runtime, which the exported project still
hosts with its own input handling. In native mode (``unity.plan(..., native_controls={...})``) the project has
no source runtime, so every control becomes the Unity component that owns the same behavior, and the source
event lists become persistent calls at export time (what a takeover pass otherwise writes into finished
prefabs):

=====================  ==========================================================================
source                 native
=====================  ==========================================================================
cc.Button              UnityEngine.UI.Button: none, color tint, sprite swap; scale keeps the controller,
                       or NativeScaleTarget when the scaled node is another one
cc.Toggle              UnityEngine.UI.Toggle: isOn, graphic = check mark Image, the Button transitions
cc.ToggleContainer     UnityEngine.UI.ToggleGroup
cc.ScrollView          UnityEngine.UI.ScrollRect; content may stay empty where the source code assigns it
cc.ProgressBar         NativeProgressBar sizing the bar along its axis, or a filled Image
cc.Slider              NativeSlider placing the handle and reading drags as Creator does
cc.PageView            ScrollRect + NativePageView turning pages by distance or speed; NativePageIndicator dots
cc.MotionStreak        NativeMotionStreak, a canvas ribbon (a TrailRenderer is invisible on an overlay canvas)
cc.Graphics            CreatorDrawing with the source line width and colors; the paths are drawn by code
cc.Camera, cc.Canvas   UnityEngine.Camera / Canvas; the launch scene configures its canvas and scaler
cc.Animation           Animator with a controller: one state per clip; playOnLoad starts the default clip
sp.Skeleton            spine-unity 4.3 SkeletonGraphic + SkeletonAnimation (GREA's Spine standard)
cc.EditBox             TMPro.TMP_InputField with the source text and placeholder labels
cc.RichText            TMPro.TextMeshProUGUI with converted markup
script on a built-in   the built-in's native component; the subclass itself stays code work
=====================  ==========================================================================

A handler becomes a call on the component of the target node whose source class it names. The C# type name
of that class comes from the code layer (``classNames``); while it is unknown the call keeps ``typeName:
None``. A handler with no custom data is a Void call, one with data a String call carrying it.

Omitted fields take the defaults of the Creator 3.8.8 TypeScript declarations (ui/toggle.ts,
ui/toggle-container.ts, ui/editbox/edit-box.ts, ui/slider.ts, ui/page-view.ts, ui/page-view-indicator.ts,
particle-2d/motion-streak-2d.ts, 2d/components/graphics.ts, misc/camera-component.ts); Toggle inherits the Button fields of creator3_controls.
Nothing here runs or parses scripts.
"""
import copy

from ..io import diagnostic
from ..sources.creator3_controls import FIELDS as BUTTON_SOURCE, BUTTON_COLORS

POLICY = 'native-unity-controls-v1'
CLASS_EVENTS = {'cc.Button': (('clickEvents', 'onClick'),), 'cc.Toggle': (('checkEvents', 'onValueChanged'),),
                'cc.ToggleContainer': (('checkEvents', 'onToggleChanged'),),
                'cc.EditBox': (('editingDidBegan', 'onSelect'), ('textChanged', 'onValueChanged'),
                               ('editingDidEnded', 'onEndEdit'), ('editingReturn', 'onSubmit')),
                'cc.Slider': (('slideEvents', 'onValueChanged'),),
                'cc.PageView': (('scrollEvents', 'onValueChanged'), ('pageEvents', 'onPageTurning'))}
TOGGLE_FIELDS = {'_isChecked': True, '_checkMark': None, 'checkEvents': []}
TOGGLE_CONTAINER_FIELDS = {'_allowSwitchOff': False, 'checkEvents': []}
SLIDER_FIELDS = {'_handle': None, '_direction': 0, '_progress': 0.1, 'slideEvents': []}
PAGEVIEW_FIELDS = {'_sizeMode': 0, '_direction': 0, '_scrollThreshold': .5, '_pageTurningEventTiming': .1,
                   '_indicator': None, 'autoPageTurningThreshold': 100, 'pageTurningSpeed': .3, 'pageEvents': []}
INDICATOR_FIELDS = {'_spriteFrame': None, '_direction': 0, '_cellSize': [20, 20], 'spacing': 0}
STREAK_FIELDS = {'_fadeTime': 1, '_minSeg': 1, '_stroke': 64, '_texture': None, '_fastMode': False, '_color': None}
GRAPHICS_FIELDS = {'_lineWidth': 1, '_strokeColor': [0, 0, 0, 255], '_fillColor': [255, 255, 255, 255],
                   '_lineJoin': 2, '_lineCap': 0, '_miterLimit': 10}
CAMERA_FIELDS = {'_projection': 1, '_priority': 0, '_fov': 45, '_near': 1, '_far': 1000, '_orthoHeight': 10,
                 '_clearFlags': 7, '_color': [51, 51, 51, 255], '_visibility': None}
CAMERA_CLEAR = {14: 'Skybox', 7: 'SolidColor', 6: 'Depth', 0: 'Nothing'}
ANIMATION_FIELDS = {'_clips': [], '_defaultClip': None, 'playOnLoad': False}
SPINE_FIELDS = {'_skeletonData': None, 'defaultSkin': '', 'defaultAnimation': '', '_premultipliedAlpha': True,
                '_timeScale': 1, 'loop': True, '_useTint': False, '_sockets': []}
EDITBOX_FIELDS = {'_textLabel': None, '_placeholderLabel': None, '_returnType': 0, '_string': '', '_tabIndex': 0,
                  '_backgroundImage': None, '_inputFlag': 5, '_inputMode': 0, '_maxLength': 20,
                  'editingDidBegan': [], 'textChanged': [], 'editingDidEnded': [], 'editingReturn': []}
# Creator InputMode -> TMP_InputField.ContentType / lineType; InputFlag.PASSWORD (0) overrides the content type.
INPUT_MODES = {0: ('Standard', 'MultiLineNewline'), 1: ('EmailAddress', 'SingleLine'), 2: ('IntegerNumber', 'SingleLine'),
               3: ('IntegerNumber', 'SingleLine'), 4: ('Standard', 'SingleLine'), 5: ('DecimalNumber', 'SingleLine'),
               6: ('Standard', 'SingleLine')}
METADATA = {'__type__', '__prefab', 'node', '_enabled', '_name', '_objFlags', '_id', '__editorExtras__'}
NATIVE_TYPES = {'cc.Button': 'UnityEngine.UI.Button', 'cc.Toggle': 'UnityEngine.UI.Toggle',
                'cc.ToggleContainer': 'UnityEngine.UI.ToggleGroup', 'cc.ScrollView': 'UnityEngine.UI.ScrollRect',
                'cc.ProgressBar': 'NativeProgressBar', 'cc.Slider': 'NativeSlider', 'cc.Animation': 'UnityEngine.Animator',
                'cc.PageView': 'NativePageView', 'cc.PageViewIndicator': 'NativePageIndicator',
                'cc.MotionStreak': 'NativeMotionStreak', 'cc.Graphics': 'CreatorDrawing',
                'cc.Camera': 'UnityEngine.Camera', 'cc.Canvas': 'UnityEngine.Canvas',
                'sp.Skeleton': 'Spine.Unity.SkeletonGraphic',
                'cc.EditBox': 'TMPro.TMP_InputField',
                'cc.RichText': 'TMPro.TextMeshProUGUI', 'cc.Label': 'TMPro.TextMeshProUGUI'}


class Context:
    """What one Unity plan knows about the graph while it plans native controls."""

    def __init__(self, ir, node_ids, sprite_ids, resource_ids, assets, resolve_id, options):
        self.ir, self.node_ids, self.sprite_ids, self.resource_ids = ir, node_ids, sprite_ids, resource_ids
        self.assets, self.resolve_id = assets, resolve_id
        self.components = {c['sourceId']: c for c in ir['components']}
        self.nodes = {n['sourceId']: n for n in ir['nodes']}
        self.by_node = {}
        for c in ir['components']:
            self.by_node.setdefault(c['node'], []).append(c)
        self.class_names = dict(options.get('classNames') or {})
        self.builtin_bases = dict(options.get('builtinBases') or {})
        self.spine_runtime = bool(options.get('spineRuntime'))

    def reference(self, value, owner):
        """Resolve a serialized {__id__}/{__uuid__} reference of ``owner``'s record to an IR identity."""
        from ..normalize import ref
        if value is None or value == {}:
            return None
        namespace = owner['sourceId'].split('#', 1)[0]
        try:
            identity = ref(value, namespace)
        except ValueError:
            return None
        return self.resolve_id(identity)

    def component_node(self, identity):
        component = self.components.get(identity)
        return component['node'] if component else identity if identity in self.node_ids else None


def source_values(record, fields):
    """Serialized value or declared default for each field, plus the fields that took a default."""
    values, defaults = {}, {}
    for name, default in fields.items():
        if name in record:
            values[name] = copy.deepcopy(record[name])
        else:
            values[name] = copy.deepcopy(default)
            defaults[name] = default
    return values, defaults


def persistent_calls(component, events, unity_event, context):
    """Source handler records -> persistent call specs on ``unity_event``; unresolved ones keep a status."""
    calls = []
    for ordinal, event in enumerate(events or []):
        if not isinstance(event, dict) or event.get('status'):
            calls.append(dict(event=unity_event, ordinal=ordinal, status='unresolved-source-event'))
            continue
        target = event.get('target')
        if isinstance(target, dict):
            target = context.reference(target, component)
        script = event.get('component') or event.get('_componentId')
        handler = event.get('handler')
        data = event.get('customData', event.get('customEventData', '')) or ''
        call = dict(event=unity_event, ordinal=ordinal, targetNode=target, sourceClass=script, method=handler,
                    mode='String' if data else 'Void', argument=data or None)
        receiver = [c for c in context.by_node.get(target, []) if c['type'] == script]
        if target not in context.node_ids:
            call['status'] = 'unresolved-target'
        elif not handler:
            call['status'] = 'no-handler'
        elif len(receiver) != 1:
            call['status'] = 'receiver-not-on-target' if not receiver else 'receiver-ambiguous'
        else:
            call['targetComponent'] = receiver[0]['sourceId']
            call['typeName'] = context.class_names.get(script)
            call['status'] = 'bound' if call['typeName'] else 'pending-class'
        calls.append(call)
    return calls


def _color(value, default):
    from ..normalize import vector
    try:
        return vector(value, ['r', 'g', 'b', 'a'], default)
    except (ValueError, TypeError):
        return list(default)


def selectable(entry, record, context, gaps):
    """Shared Button/Toggle state: transition, target graphic, colors and sprites from the source record."""
    if record is None:
        # Projected by creator3_controls during normalize.
        transition, target = entry.get('transition', 0), entry.get('target')
        colors = entry.get('sourceColors') or {k: list(v) for k, v in BUTTON_COLORS.items()}
        sprites = entry.get('sourceSprites') or {}
        zoom, duration, interactable = entry.get('zoomScale', 1.2), entry.get('duration', .1), entry.get('interactable', True)
    else:
        fields = {k: v[1] for k, v in BUTTON_SOURCE['cc.Button'].items() if k != 'clickEvents'}
        values, _ = source_values(record, fields)
        transition, zoom, duration, interactable = (values['_transition'], values['_zoomScale'], values['_duration'],
                                                     values['_interactable'])
        target = context.reference(values['_target'], entry)
        colors = {name: _color(record.get('_' + name), default) for name, default in BUTTON_COLORS.items()}
        sprites = {name: context.reference(values['_' + name], entry)
                   for name in ('normalSprite', 'hoverSprite', 'pressedSprite', 'disabledSprite')}
    target_node = context.component_node(target) if target else entry['node']
    if target and target_node is None:
        gaps.append('Transition target does not resolve to a native node')
    spec = dict(transition=transition, targetNode=target_node, interactable=interactable, zoomScale=zoom,
                duration=duration)
    if transition == 1:
        spec['colors'] = colors
    elif transition == 2:
        resolved = {name: context.resolve_id(value) if value else None for name, value in sprites.items()}
        missing = [name for name, value in resolved.items() if value and value not in context.sprite_ids]
        if missing:
            gaps.append('Sprite transition frames are not imported: ' + ','.join(missing))
        spec['sprites'] = resolved
    elif transition == 3 and target_node not in (None, entry['node']):
        # A Selectable animates only its own node; NativeScaleTarget scales the other node on press.
        spec['scaleTarget'] = target_node
    elif transition not in (0, 1, 2, 3):
        gaps.append('Unknown Creator transition ' + str(transition))
    return spec


def plan_button(entry, context, gaps):
    spec = selectable(entry, None, context, gaps)
    entry['nativeControl'] = dict(kind='button', **spec)
    entry['persistentCalls'] = persistent_calls(entry, entry.get('events'), 'onClick', context)


def plan_toggle(entry, context, gaps):
    record = entry['sourceData']
    spec = selectable(entry, record, context, gaps)
    values, defaults = source_values(record, TOGGLE_FIELDS)
    mark = context.reference(values['_checkMark'], entry)
    mark_node = context.component_node(mark) if mark else None
    if mark and mark_node is None:
        gaps.append('Check mark does not resolve to a native Image')
    # A scale transition on its own node uses the same Animator controller as a Button (selectable() gaps others).
    entry.update(transition=spec['transition'], target=spec['targetNode'], interactable=spec['interactable'],
                 zoomScale=spec['zoomScale'], duration=spec['duration'])
    entry['nativeControl'] = dict(kind='toggle', isOn=bool(values['_isChecked']), checkMarkNode=mark_node,
                                  group=_toggle_group(entry, context), declaredDefaults=sorted(defaults), **spec)
    entry['persistentCalls'] = persistent_calls(entry, values['checkEvents'], 'onValueChanged', context)


def _toggle_group(entry, context):
    """A Toggle joins the ToggleContainer on its parent node, as Creator's container collects child toggles."""
    node = next((n for n in context.ir['nodes'] if n['sourceId'] == entry['node']), None)
    parent = node and node.get('parent')
    group = [c for c in context.by_node.get(parent, []) if c['type'] == 'cc.ToggleContainer']
    return group[0]['sourceId'] if len(group) == 1 else None


def plan_toggle_group(entry, context, gaps):
    values, defaults = source_values(entry['sourceData'], TOGGLE_CONTAINER_FIELDS)
    entry['nativeControl'] = dict(kind='toggleGroup', allowSwitchOff=bool(values['_allowSwitchOff']),
                                  declaredDefaults=sorted(defaults))
    entry['persistentCalls'] = persistent_calls(entry, values['checkEvents'], 'onToggleChanged', context)


def plan_scroll(entry, context, gaps):
    content = entry.get('content')
    declared_empty = content is None and '_N$content' in ((entry.get('sourceControlProfile') or {}).get('defaults') or {})
    by_node = {n['sourceId']: n for n in context.ir['nodes']}
    viewport = by_node[content].get('parent') if content in by_node else None
    if not declared_empty and (content not in context.node_ids or viewport not in context.node_ids):
        gaps.append('Scroll content and its viewport must resolve, or the source must leave content to its code')
    # Cocos brake removes that share of velocity per second; Unity keeps decelerationRate of it per second.
    brake = entry.get('brake', .5)
    entry['nativeControl'] = dict(kind='scrollRect', contentNode=content, viewportNode=viewport or entry['node'],
                                  horizontal=entry.get('horizontal', True), vertical=entry.get('vertical', True),
                                  inertia=entry.get('inertia', True), elastic=entry.get('elastic', True),
                                  elasticity=entry.get('bounceDuration', 1), decelerationRate=max(0.0, min(1.0, 1 - brake)),
                                  contentAssignedByCode=declared_empty, physics='approximate-creator-brake')
    entry['persistentCalls'] = persistent_calls(entry, (entry.get('sourceData') or {}).get('scrollEvents'), 'onValueChanged', context)


def plan_progress(entry, context, gaps):
    bar = context.resolve_id(entry.get('barSprite')) if entry.get('barSprite') else None
    sprite = context.components.get(bar) if bar else None
    mode, reverse = entry.get('progressMode', 0), entry.get('progressReverse', False)
    if bar and (not sprite or sprite['type'] != 'cc.Sprite'):
        gaps.append('Progress bar sprite does not resolve to a Sprite')
    if mode not in (0, 1, 2):
        gaps.append('Unknown progress mode ' + str(mode))
    if mode == 2 and sprite and sprite.get('mode') != 3:
        gaps.append('Filled progress needs a filled bar Sprite')
    entry['nativeControl'] = dict(kind='progressBar', barNode=sprite['node'] if sprite else None,
                                  mode=['horizontal', 'vertical', 'filled'][mode] if mode in (0, 1, 2) else None,
                                  reverse=bool(reverse), progress=entry.get('progress', .1),
                                  totalLength=entry.get('totalLength', 1))


def plan_page_view(entry, context, gaps):
    record = entry.get('sourceData') or {}
    scroll, scroll_defaults = source_values(record, {k: v[1] for k, v in BUTTON_SOURCE['cc.ScrollView'].items()})
    values, defaults = source_values(record, PAGEVIEW_FIELDS)
    content = context.component_node(context.reference(scroll['_content'], entry))
    viewport = (context.nodes.get(content) or {}).get('parent')
    if content is None or viewport not in context.node_ids:
        gaps.append('Page content and its viewport must resolve')
    for field, names in (('_direction', (0, 1)), ('_sizeMode', (0, 1))):
        if values[field] not in names:
            gaps.append('Unknown page view ' + field.strip('_') + ' ' + str(values[field]))
    indicator = context.reference(values['_indicator'], entry)
    indicator_node = context.component_node(indicator) if indicator else None
    if indicator and indicator_node is None:
        gaps.append('Page indicator does not resolve to a native node')
    vertical = values['_direction'] == 1
    # The direction decides the scroll axis; the serialized horizontal/vertical flags are rewritten on load.
    entry['nativeControl'] = dict(kind='pageView', contentNode=content, viewportNode=viewport or entry['node'],
                                  horizontal=not vertical, vertical=vertical, inertia=False, elastic=scroll['elastic'],
                                  elasticity=scroll['bounceDuration'], decelerationRate=0,
                                  direction='vertical' if vertical else 'horizontal', freeSize=values['_sizeMode'] == 1,
                                  scrollThreshold=values['_scrollThreshold'], brake=scroll['brake'],
                                  autoPageTurningThreshold=values['autoPageTurningThreshold'],
                                  pageTurningSpeed=values['pageTurningSpeed'],
                                  pageTurningEventTiming=values['_pageTurningEventTiming'], indicatorNode=indicator_node,
                                  declaredDefaults=sorted({**scroll_defaults, **defaults}))
    entry['persistentCalls'] = (persistent_calls(entry, scroll['scrollEvents'], 'onValueChanged', context)
                                + persistent_calls(entry, values['pageEvents'], 'onPageTurning', context))


def _size(value, default):
    from ..normalize import vector
    try:
        return vector(value, ['width', 'height'], default)
    except (ValueError, TypeError):
        return list(default)


def plan_page_indicator(entry, context, gaps):
    values, defaults = source_values(entry.get('sourceData') or {}, INDICATOR_FIELDS)
    frame = context.reference(values['_spriteFrame'], entry)
    if frame and frame not in context.sprite_ids:
        gaps.append('Page indicator frame is not imported')
    if values['_direction'] not in (0, 1):
        gaps.append('Unknown page indicator direction ' + str(values['_direction']))
    entry['nativeControl'] = dict(kind='pageIndicator', frame=frame, spacing=values['spacing'],
                                  cellSize=_size(values['_cellSize'], [20, 20]),
                                  direction='vertical' if values['_direction'] == 1 else 'horizontal',
                                  declaredDefaults=sorted(defaults))


def plan_motion_streak(entry, context, gaps):
    values, defaults = source_values(entry.get('sourceData') or {}, STREAK_FIELDS)
    texture = context.reference(values['_texture'], entry)
    frame = None
    if texture:
        # The component names the image's Texture2D; the import knows the same image by its SpriteFrame.
        image = texture.partition('@')[0] + '@'
        frames = sorted(i for i in context.sprite_ids if i == texture or i.startswith(image))
        if len(frames) == 1:
            frame = frames[0]
        else:
            gaps.append('Motion streak texture is not one imported image')
    entry['nativeControl'] = dict(kind='motionStreak', frame=frame, fadeTime=values['_fadeTime'],
                                  minSegment=values['_minSeg'], stroke=values['_stroke'],
                                  color=_color(values['_color'], [255] * 4), declaredDefaults=sorted(defaults))


def plan_graphics(entry, context, gaps):
    values, defaults = source_values(entry.get('sourceData') or {}, GRAPHICS_FIELDS)
    if values['_lineJoin'] != 2 or values['_lineCap'] != 0:
        gaps.append('Graphics line joins and caps other than miter and butt have no native drawing')
    entry['nativeControl'] = dict(kind='graphics', lineWidth=values['_lineWidth'],
                                  strokeColor=_color(values['_strokeColor'], [0, 0, 0, 255]),
                                  fillColor=_color(values['_fillColor'], [255] * 4), declaredDefaults=sorted(defaults))


def plan_camera(entry, context, gaps):
    values, defaults = source_values(entry.get('sourceData') or {}, CAMERA_FIELDS)
    clear = CAMERA_CLEAR.get(values['_clearFlags'])
    if clear is None:
        gaps.append('Unknown camera clear flags ' + str(values['_clearFlags']))
    if values['_projection'] not in (0, 1):
        gaps.append('Unknown camera projection ' + str(values['_projection']))
    # Source layers are not Unity layers: the mask stays in the plan and the native camera sees every layer.
    entry['nativeControl'] = dict(kind='camera', orthographic=values['_projection'] == 0, orthoHeight=values['_orthoHeight'],
                                  fieldOfView=values['_fov'], near=values['_near'], far=values['_far'], clearFlags=clear,
                                  depth=values['_priority'], color=_color(values['_color'], [51, 51, 51, 255]),
                                  sourceVisibility=values['_visibility'], declaredDefaults=sorted(defaults))


def plan_canvas(entry, context, gaps):
    entry['nativeControl'] = dict(kind='canvas')


def plan_slider(entry, context, gaps):
    record = entry.get('sourceData') or {}
    values, defaults = source_values(record, SLIDER_FIELDS)
    handle = context.reference(values['_handle'], entry)
    handle_node = context.component_node(handle) if handle else None
    if handle and handle_node is None:
        gaps.append('Slider handle does not resolve to a native node')
    if values['_direction'] not in (0, 1):
        gaps.append('Unknown slider direction ' + str(values['_direction']))
    entry['nativeControl'] = dict(kind='slider', handleNode=handle_node,
                                  direction='vertical' if values['_direction'] == 1 else 'horizontal',
                                  progress=values['_progress'], declaredDefaults=sorted(defaults))
    entry['persistentCalls'] = persistent_calls(entry, values['slideEvents'], 'onValueChanged', context)


def plan_animation(entry, context, gaps):
    record = entry.get('sourceData') or {}
    values, defaults = source_values(record, ANIMATION_FIELDS)
    clips = []
    for value in values['_clips'] or []:
        clip = context.reference(value, entry)
        if clip and clip not in clips:
            clips.append(clip)
    default = context.reference(values['_defaultClip'], entry)
    if default and default not in clips:
        clips.insert(0, default)
    entry['nativeControl'] = dict(kind='animation', clips=clips, defaultClip=default, playOnLoad=bool(values['playOnLoad']),
                                  declaredDefaults=sorted(defaults))


def plan_spine(entry, context, gaps):
    record = entry.get('sourceData') or {}
    values, defaults = source_values(record, SPINE_FIELDS)
    if not context.spine_runtime:
        gaps.append('Spine 4.3 runtime provider is not installed')
    if values['_useTint']:
        gaps.append('Spine tint black needs a tint-black SkeletonGraphic material')
    if values['_sockets']:
        gaps.append('Spine sockets need bone followers')
    # A skeleton the source code assigns at run time has no serialized data; the renderer waits for it.
    skeleton = context.reference(values['_skeletonData'], entry)
    entry['nativeControl'] = dict(kind='spine', skeleton=skeleton, skin=values['defaultSkin'] or '',
                                  animation=values['defaultAnimation'] or '', loop=bool(values['loop']),
                                  premultipliedAlpha=bool(values['_premultipliedAlpha']), timeScale=values['_timeScale'],
                                  declaredDefaults=sorted(defaults))


def plan_input(entry, context, gaps):
    values, defaults = source_values(entry['sourceData'], EDITBOX_FIELDS)
    labels = {}
    for field in ('_textLabel', '_placeholderLabel'):
        label = context.reference(values[field], entry)
        component = context.components.get(label)
        if label and (not component or component['type'] != 'cc.Label' and
                      context.builtin_bases.get(component['type']) != 'cc.Label'):
            gaps.append(field + ' does not resolve to a Label')
        labels[field] = component['node'] if component else None
    content, line = INPUT_MODES.get(values['_inputMode'], (None, None))
    if content is None:
        gaps.append('Unknown EditBox input mode ' + str(values['_inputMode']))
    if values['_inputFlag'] == 0:
        content = 'Password'
    elif values['_inputFlag'] not in (1, 2, 3, 4, 5):
        gaps.append('Unknown EditBox input flag ' + str(values['_inputFlag']))
    background = context.reference(values['_backgroundImage'], entry)
    if background and background not in context.sprite_ids:
        gaps.append('EditBox background frame is not imported')
    entry['nativeControl'] = dict(kind='inputField', textNode=labels['_textLabel'],
                                  placeholderNode=labels['_placeholderLabel'], text=values['_string'],
                                  characterLimit=max(0, values['_maxLength']), contentType=content, lineType=line,
                                  backgroundSprite=background, declaredDefaults=sorted(defaults))
    calls = []
    for field, event in CLASS_EVENTS['cc.EditBox']:
        calls += persistent_calls(entry, values[field], event, context)
    entry['persistentCalls'] = calls


def plan_richtext(entry, context, gaps):
    from ..prefab.static.prefab_static_richtext import convert_static_richtext
    record = dict(entry['sourceData'], __type__='cc.RichText')
    font = context.reference(record.get('_font'), entry)
    profile = context.ir.get('sourceProfile')
    descriptor = convert_static_richtext(record, source_id=entry['sourceId'], node_id=entry['node'], source_profile=profile)
    content_gaps = [e for e in descriptor.get('gaps', [])
                    if 'font binding' not in e and 'font coverage' not in e]
    if not descriptor.get('contentConvertible', False):
        gaps.extend(content_gaps or ['RichText markup is outside the native subset'])
    if record.get('_imageAtlas') and '<img' in (descriptor.get('text') or ''):
        gaps.append('RichText images need the atlas sprites as TMP sprite assets')
    # Matches UnityStaticRichText.Apply: a wrapped width must equal the converted node width.
    width = (context.nodes.get(entry['node']) or {}).get('size', [None])[0]
    max_width = descriptor.get('maxWidth', 0)
    if max_width and (type(width) not in (int, float) or abs(width - max_width) > 0.5):
        gaps.append('RichText maxWidth differs from its node width')
    if font not in context.resource_ids:
        gaps.append('RichText font is not an imported font asset')
    else:
        absent = _missing_glyphs(context, font, descriptor.get('plainText') or '')
        if absent:
            gaps.append('Font lacks codepoints: ' + str(absent))
    entry['font'] = font
    entry['staticRichText'] = dict(schema=descriptor.get('schema'), sourceId=entry['sourceId'],
                                   unityMarkup=descriptor.get('unityMarkup', ''), fontSize=descriptor.get('fontSize', 40),
                                   lineHeight=descriptor.get('lineHeight', 40), maxWidth=descriptor.get('maxWidth', 0),
                                   horizontalAlign=descriptor.get('horizontalAlign', 0),
                                   verticalAlign=descriptor.get('verticalAlign', 0), wrap=bool(descriptor.get('wrap')), richText=True,
                                   staticOnly=True, convertible=not gaps, renderReady=not gaps,
                                   componentEnabled=entry.get('enabled', True))
    entry['nativeControl'] = dict(kind='richText', policy='static-richtext-markup')


def _missing_glyphs(context, font, text):
    asset = next((a for a in context.assets if a['id'] == font and a.get('fontCoverage')), None)
    if not asset or not text:
        return []
    from ..assets.ttf import missing
    return missing(asset['fontCoverage'], text)


PROJECTED_BASES = ('cc.Label', 'cc.Button', 'cc.Toggle', 'cc.ToggleContainer', 'cc.RichText', 'cc.Slider')


def project_builtin_base(entry, base, context):
    """Project a script component whose class extends ``base`` onto ``base``'s shared IR record.

    Label and Button take the normalize projections; Toggle, ToggleContainer, RichText and Slider keep the serialized
    record, which their native planners read. The subclass's own fields and behavior remain code work.
    """
    from ..normalize import project_label_base
    from ..sources import creator3_controls
    record = entry.get('sourceData') or {}
    namespace, _, index = entry['sourceId'].partition('#')
    gaps = []
    if base not in PROJECTED_BASES:
        projected = dict(entry, supported=False)
        gaps.append('No native projection for script base ' + base)
    elif base == 'cc.Label':
        projected, missing = project_label_base(entry)
        gaps += missing
        if isinstance(projected.get('font'), str):
            projected['font'] = context.resolve_id(projected['font'])
    elif base == 'cc.Button':
        version = '3.8.7' if context.ir.get('sourceProfile') == 'cocos-3.8.7-bundle' else '3.4.1'
        known = set(creator3_controls.FIELDS['cc.Button']) | creator3_controls.METADATA | {'_' + n for n in BUTTON_COLORS}
        projected, missing = creator3_controls.project(namespace, index, dict({k: v for k, v in record.items() if k in known},
                                                                              __type__='cc.Button'), version)
        gaps += missing
    else:
        projected = dict(type=base, materials=[])
    # Fields the subclass declares are its own state: code work, not gaps of the native base.
    own = sorted(g.split(': ', 1)[1] for g in gaps if g.startswith('unknown component field: '))
    gaps = [g for g in gaps if not g.startswith('unknown component field: ')]
    projected.update(sourceId=entry['sourceId'], node=entry['node'], enabled=entry.get('enabled', True), type=base,
                     subclassFields=own,
                     sourceGeometryProfile=entry.get('sourceGeometryProfile'), sourceScriptType=entry['type'],
                     sourceData=record)
    return projected, gaps


SCENE_PLANNERS = {'cc.PageView': plan_page_view, 'cc.PageViewIndicator': plan_page_indicator,
                  'cc.MotionStreak': plan_motion_streak, 'cc.Graphics': plan_graphics, 'cc.Camera': plan_camera,
                  'cc.Canvas': plan_canvas}


def plan(entry, context, diagnostics):
    """Plan one component natively; return True when it is decided here, False to use the shared Unity path."""
    typ = entry['type']
    gaps = []
    if typ == 'cc.Button':
        plan_button(entry, context, gaps)
    elif typ == 'cc.Toggle':
        plan_toggle(entry, context, gaps)
    elif typ == 'cc.ToggleContainer':
        plan_toggle_group(entry, context, gaps)
    elif typ == 'cc.ScrollView':
        plan_scroll(entry, context, gaps)
    elif typ == 'cc.ProgressBar':
        plan_progress(entry, context, gaps)
    elif typ == 'cc.EditBox':
        plan_input(entry, context, gaps)
    elif typ == 'cc.RichText':
        plan_richtext(entry, context, gaps)
    elif typ == 'cc.Slider':
        plan_slider(entry, context, gaps)
    elif typ == 'cc.Animation':
        plan_animation(entry, context, gaps)
    elif typ == 'sp.Skeleton':
        plan_spine(entry, context, gaps)
    elif typ in SCENE_PLANNERS:
        SCENE_PLANNERS[typ](entry, context, gaps)
    else:
        return False
    entry['nativeType'] = NATIVE_TYPES[typ]
    entry['nativeControl']['policy'] = POLICY
    entry['convertible'] = entry['node'] in context.node_ids and not gaps
    for message in gaps:
        diagnostics.append(diagnostic('NATIVE_CONTROL_GAP', entry['sourceId'], message, entry['sourceId']))
    for call in entry.get('persistentCalls', []):
        if call['status'] != 'bound':
            diagnostics.append(diagnostic('PERSISTENT_CALL_PENDING', entry['sourceId'],
                                          call['status'] + ': ' + str(call.get('method')), entry['sourceId']))
    return True


GRAPHIC_SOURCES = ('cc.Label', 'cc.Sprite', 'cc.RichText', 'cc.Graphics', 'cc.MotionStreak')
SELECTABLE_TYPES = ('UnityEngine.UI.Button', 'UnityEngine.UI.Toggle', 'TMPro.TMP_InputField')


def settle_shared_nodes(components, diagnostics):
    """Gap native components that Unity cannot stack on one GameObject.

    Creator draws a Label and a RichText on one node; a Unity GameObject holds one Graphic, so the
    importer's AddComponent<TextMeshProUGUI> would return null for the second one.
    """
    graphics = {}
    for c in components:
        if c.get('convertible') and c['type'] in GRAPHIC_SOURCES:
            graphics.setdefault(c['node'], []).append(c)
    for owners in graphics.values():
        if len(owners) < 2:
            continue
        for c in owners:
            if c['type'] in ('cc.RichText', 'cc.Graphics', 'cc.MotionStreak') and c.get('nativeControl'):
                c['convertible'] = False
                if c.get('staticRichText'):
                    c['staticRichText'].update(convertible=False, renderReady=False)
                diagnostics.append(diagnostic('NATIVE_CONTROL_GAP', c['sourceId'],
                                              c['type'][3:] + ' shares its node with another graphic', c['sourceId']))
    # A shrink-free Label (overflow none/resize-height) adds a ContentSizeFitter; Unity rejects a layout beside it.
    fitted = {c['node'] for c in components
              if c.get('convertible') and c['type'] == 'cc.Label' and c.get('overflow') in (0, 3)}
    for c in components:
        if c.get('convertible') and c['type'] == 'cc.Layout' and c['node'] in fitted:
            c['convertible'] = False
            diagnostics.append(diagnostic('NATIVE_CONTROL_GAP', c['sourceId'],
                                          'Layout shares its node with a self-sizing Label', c['sourceId']))


TRANSITION_FIELDS = ('transition', 'targetNode', 'colors', 'sprites', 'zoomScale', 'duration')


def _merge_button(button, keep):
    """Fold an extra Button into the node's kept Selectable; return the gap message, or None when merged.

    Creator's Toggle extends Button and already emits the node's click, so a Button beside it adds only its
    transition and serialized click events. The kept control takes a transition when it has none of its own,
    and a kept Button takes the click events; anything else stays a gap.
    """
    extra, kept = button['nativeControl'], keep['nativeControl']
    calls = button.get('persistentCalls') or []
    if calls and kept['kind'] != 'button':
        return 'Button click events on a node whose Toggle has no click event'
    active = button.get('enabled', True) and extra.get('interactable', True)
    if active and extra.get('transition', 0) != 0:
        if kept.get('transition', 0) != 0 and any(kept.get(k) != extra.get(k) for k in TRANSITION_FIELDS):
            return 'Selectables on one node use different transitions'
        for field in TRANSITION_FIELDS:
            if field in extra:
                kept[field] = extra[field]
        keep.update(transition=extra['transition'], zoomScale=extra.get('zoomScale', 1.2),
                    duration=extra.get('duration', .1))
    keep.setdefault('persistentCalls', []).extend(calls)
    button['persistentCalls'] = []
    extra['mergedInto'] = keep['sourceId']
    return None


def settle_shared_selectables(components, diagnostics):
    """A GameObject holds one Selectable: keep the Toggle (or first Button) and merge or report the rest.

    Runs before native asset naming, so a transition a merge moves onto the kept control gets its controller.
    """
    selectables = {}
    for c in components:
        if c.get('convertible') and c.get('nativeType') in SELECTABLE_TYPES:
            selectables.setdefault(c['node'], []).append(c)
    for owners in selectables.values():
        keep = next((c for c in owners if c['type'] != 'cc.Button'), owners[0])
        for c in owners:
            if c is keep:
                continue
            c['convertible'] = False
            gap = _merge_button(c, keep) if c['type'] == 'cc.Button' else 'Control shares its node with another selectable'
            if gap:
                diagnostics.append(diagnostic('NATIVE_CONTROL_GAP', c['sourceId'], gap, c['sourceId']))
            else:
                diagnostics.append(diagnostic('NATIVE_CONTROL_MERGED', c['sourceId'],
                                              'Button merged into its node\'s ' + keep['type'], c['sourceId']))
    # One Animator per GameObject: a scale transition's controller and a cc.Animation cannot share a node.
    scaled = {c['node'] for c in components if c.get('convertible') and c.get('nativeType') in SELECTABLE_TYPES
              and (c.get('nativeControl') or {}).get('transition') == 3 and not c['nativeControl'].get('scaleTarget')}
    for c in components:
        if c.get('convertible') and (c.get('nativeControl') or {}).get('kind') == 'animation' and c['node'] in scaled:
            c['convertible'] = False
            diagnostics.append(diagnostic('NATIVE_CONTROL_GAP', c['sourceId'],
                                          'Animation shares its node with a scale transition Animator', c['sourceId']))


def summary(components):
    """Counts the native-mode receipt reports: native controls and persistent calls by status."""
    from collections import Counter
    calls = Counter(call['status'] for c in components for call in c.get('persistentCalls', []))
    controls = Counter((c['type'], bool(c['convertible'])) for c in components if c.get('nativeControl'))
    bases = Counter(c.get('sourceScriptType') for c in components if c.get('sourceScriptType'))
    return dict(policy=POLICY, persistentCalls=dict(sorted(calls.items())),
                controls={f'{t}:{"native" if ok else "gap"}': n for (t, ok), n in sorted(controls.items())},
                builtinBaseProjections=dict(sorted(bases.items())))
