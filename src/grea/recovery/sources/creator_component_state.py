"""Preserve typed serialized component values and scope local object and asset references."""
import json

COMMON = frozenset(('cc.'+name for name in (
    'Animation', 'AudioSource', 'BlockInputEvents', 'Button', 'Camera', 'Canvas', 'EditBox', 'Graphics',
    'Label', 'LabelOutline', 'Layout', 'Mask', 'MeshRenderer', 'MotionStreak', 'ProgressBar', 'RichText',
    'ScrollView', 'Slider', 'Sprite', 'Toggle', 'ToggleContainer', 'Widget'))) | {'sp.Skeleton'}
TYPES24 = COMMON | {'cc.'+name for name in ('ParticleSystem', 'RigidBody', 'PolygonCollider', 'BoxCollider', 'CircleCollider', 'PhysicsPolygonCollider',
                                           'PhysicsBoxCollider', 'PhysicsCircleCollider')}
TYPES38 = COMMON | {'cc.'+name for name in ('ParticleSystem2D', 'RigidBody2D', 'PolygonCollider2D', 'BoxCollider2D', 'CircleCollider2D')}
SORT_QUEUE24 = {'cc.SortOrder': 'cc.Component', 'cc.SortRoot': 'RenderComponent'}


# A property is retained only if there is a corresponding native family adapter.
FAMILIES = {
    'Sprite': {'int': 'type sizeMode fillType', 'bool': 'trim', 'float': 'fillStart fillRange', 'ref': 'spriteFrame'},
    'Label': {'string': 'string fontFamily', 'float': 'fontSize lineHeight', 'int': 'horizontalAlign verticalAlign overflow',
              'bool': 'enableBold useSystemFont enableWrapText', 'ref': 'font'},
    'LabelOutline': {'color': 'color', 'float': 'width'},
    'Graphics': {'color': 'strokeColor fillColor', 'float': 'lineWidth'},
    'Mask': {'int': 'type segments', 'bool': 'inverted', 'float': 'alphaThreshold', 'ref': 'spriteFrame'},
    'Camera': {'float': 'depth zoomRatio orthoHeight', 'uint': 'cullingMask'},
    'Canvas': {'size': 'designResolution', 'bool': 'fitWidth fitHeight'},
    'Button': {'bool': 'interactable', 'int': 'transition', 'ref': 'target', 'events': 'clickEvents'},
    'Toggle': {'bool': 'interactable isChecked', 'int': 'transition', 'ref': 'target checkMark', 'events': 'clickEvents checkEvents'},
    'ToggleContainer': {'bool': 'allowSwitchOff', 'events': 'checkEvents'},
    'Slider': {'float': 'progress', 'int': 'direction', 'ref': 'handle', 'events': 'slideEvents'},
    'EditBox': {'string': 'string placeholder', 'int': 'maxLength', 'events': 'textChanged editingDidEnded'},
    'Layout': {'int': 'type resizeMode startAxis horizontalDirection verticalDirection constraint constraintNum', 'bool': 'affectedByScale',
               'float': 'spacingX spacingY paddingLeft paddingRight paddingTop paddingBottom', 'size': 'cellSize'},
    'ScrollView': {'ref': 'content', 'bool': 'horizontal vertical inertia elastic'},
    'ProgressBar': {'ref': 'barSprite', 'int': 'mode', 'float': 'progress totalLength', 'bool': 'reverse'},
    'RigidBody': {'int': 'type', 'float': 'linearDamping angularDamping gravityScale angularVelocity',
                  'bool': 'fixedRotation bullet enabledContactListener', 'vec': 'linearVelocity'},
    'PhysicsBoxCollider': {'vec': 'offset', 'size': 'size', 'float': 'density friction restitution', 'bool': 'sensor'},
    'PhysicsCircleCollider': {'vec': 'offset', 'float': 'radius density friction restitution', 'bool': 'sensor'},
    'PhysicsPolygonCollider': {'vec': 'offset', 'vecs': 'points', 'float': 'density friction restitution', 'bool': 'sensor'},
    'PolygonCollider': {'vec': 'offset', 'vecs': 'points', 'int': 'tag'},
    'BoxCollider': {'vec': 'offset', 'size': 'size', 'int': 'tag'},
    'CircleCollider': {'vec': 'offset', 'float': 'radius', 'int': 'tag'},
    'AudioSource': {'ref': 'clip', 'float': 'volume', 'bool': 'loop playOnLoad'},
    'ParticleSystem': {'float': 'duration life speed startSize emissionRate', 'int': 'totalParticles', 'bool': 'playOnLoad'},
    'MotionStreak': {'float': 'fadeTime minSeg stroke', 'color': 'color'},
    'MeshRenderer': {'ref': 'mesh', 'bool': 'receiveShadows'},
    'SortOrder': {'double': 'sortOrder'},
    'Skeleton': {'int': 'defaultCacheMode', 'ref': 'skeletonData authoredMaterial', 'string': 'defaultSkin animation', 'bool': 'loop premultipliedAlpha', 'float': 'timeScale'},
}
FAMILIES['RichText'] = {**FAMILIES['Label'], 'float': 'fontSize lineHeight maxWidth'}
EQUIVALENT = {'RigidBody2D': 'RigidBody', 'BoxCollider2D': 'PhysicsBoxCollider',
              'CircleCollider2D': 'PhysicsCircleCollider', 'PolygonCollider2D': 'PhysicsPolygonCollider',
              'ParticleSystem2D': 'ParticleSystem'}
STORAGE = {('Layout','type'):('_N$layoutType','_layoutType','type'), ('Layout','resizeMode'):('_resize','_resizeMode','resizeMode'),
           ('Skeleton','authoredMaterial'):('_materials',),
           ('Skeleton','animation'):('defaultAnimation','animation'),
           ('Skeleton','defaultCacheMode'):('_cacheMode','_defaultCacheMode','defaultCacheMode'),
           ('Sprite','trim'):('_isTrimmedMode','trim','_trim'), ('Label','enableBold'):('_isBold','enableBold'),
           ('Label','font'):('_N$file','_font','font'), ('Label','useSystemFont'):('_isSystemFontUsed','useSystemFont')}
for key in ('enableBold', 'useSystemFont'):
    STORAGE['RichText', key] = STORAGE['Label', key]
STORAGE['RichText', 'font'] = ('_N$font', '_font', 'font')


def _vector(v, keys):
    if not isinstance(v, dict):
        return None
    a = v.get('values', [v.get(k) for k in keys])
    if isinstance(a,list) and len(a)==len(keys) and all(type(n) in (int,float) for n in a):
        return dict(zip(keys,a))
    return None


def _reference(value, namespace):
    if not isinstance(value,dict):
        return None
    key = value.get('__uuid__')
    if isinstance(key,str):
        return dict(assetId=namespace.partition(':')[0]+':'+key)
    index = value.get('__id__')
    if type(index) is int:
        return dict(objectId=namespace+'#'+str(index))
    return None


def _value(kind, value, namespace, objects):
    if kind=='ref':
        return _reference(value,namespace)
    if kind=='events':
        events=[]
        for event in value if isinstance(value,list) else ():
            if isinstance(event,dict) and type(event.get('__id__')) is int and 0<=event['__id__']<len(objects):
                event=objects[event['__id__']]
            if not isinstance(event,dict):
                continue
            events.append(dict(target=_reference(event.get('target'),namespace),component=event.get('_componentId') or event.get('component',''),
                               handler=event.get('handler',''),data=event.get('customEventData','')))
        return events
    if kind=='color':
        packed=value.get('values') if isinstance(value,dict) else None
        if isinstance(packed,list) and len(packed)==1 and type(packed[0]) is int:
            return {ch:(packed[0]>>(8*i))&255 for i,ch in enumerate('rgba')}
        return _vector(value,'rgba')
    if kind=='vecs':
        points = [_vector(i,'xy') for i in value] if isinstance(value,list) else None
        return points if points is not None and all(p is not None for p in points) else None
    if kind in ('vec','size'):
        return _vector(value,'xy' if kind=='vec' else ('width','height'))
    if kind=='bool':
        return value if isinstance(value,bool) else None
    if kind=='string':
        return value if isinstance(value,str) else None
    if kind in ('double','float','int','uint') and type(value) in (int,float):
        return (int(value)&0xffffffff) if kind=='uint' else value
    return None


def authored_fields(obj, namespace, objects=()):
    name=obj['__type__'].rsplit('.',1)[-1]
    family=EQUIVALENT.get(name,name)
    result={}
    for kind, names in FAMILIES.get(family,{}).items():
        for key in names.split():
            aliases=STORAGE.get((family,key),(key,'_'+key,'_N$'+key))
            source=next((k for k in aliases if k in obj),None)
            if source is None:
                continue
            stored=obj[source]
            if key=='authoredMaterial':
                stored=stored[0] if isinstance(stored,list) and stored else None
                if stored is None:
                    continue
            value=_value(kind,stored,namespace,objects)
            if value is not None or kind=='ref':
                result['has_'+key]=True
                result['v_'+key]=value
    if family in ('Label', 'RichText') and '_styleFlags' in obj and type(obj['_styleFlags']) is int:
        result.update(has_enableBold=True,v_enableBold=bool(obj['_styleFlags']&1))
    if family == 'RichText':
        # Absent is the default: the text does not wrap. Earlier exports left the width of the node in its place.
        result.setdefault('has_maxWidth',True)
        result.setdefault('v_maxWidth',0)
    if family == 'Label':
        result.setdefault('has_overflow',True)
        result.setdefault('v_overflow',0)
        # Creator 2.4 CCLabel.js serializes only non-default values.
        result.setdefault('has_fontSize',True)
        result.setdefault('v_fontSize',40)
        result.setdefault('has_enableWrapText',True)
        result.setdefault('v_enableWrapText',True)
    return json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':')) if result else None
