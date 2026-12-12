"""Node operations installed by the Unity source package for each Creator LTS."""
from collections import Counter
import re
from pathlib import Path


def inventory(sdk, baseline, sources, native):
    """Account for static and prototype contracts independently, including unpublished native methods."""
    members = set(sdk.get('properties', ())) | set(sdk.get('methods', ()))
    static = set(sdk.get('staticMethods', ())) | {'isNode', 'EventType'}
    if baseline == '38':
        static.update(('NodeSpace', 'TransformBit', 'TransformDirtyBit', 'reserveContentsForAllSyncablePrefabTag'))
    paths = {('cc.Node.' if name in static else 'cc.Node.prototype.') + name for name in members | static}
    paths.update(path for path in native if path.startswith('cc.Node.prototype.') and path.count('.') == 3)
    counts = Counter()
    for source in sources:
        for member, receivers in source.get('nodeReceivers', {}).items():
            counts[member] += sum(receivers.values())
    return dict(
        members=[dict(path=path, declaredInReference=path.split('.')[-1] in members,
                      nativeBinding=path in native) for path in sorted(paths)],
        receiverMemberRanking=[dict(member=member, occurrences=count, nativeBinding='cc.Node.prototype.' + member in native)
                               for member, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))],
        semantics='Receiver counts include .node and node-returning lookups. A .node property alone does not prove a runtime type. Each native binding names a package adapter, not a gameplay result.')


COMMON = ('on', 'off', 'once', 'emit', 'hasEventListener', 'targetOff', 'dispatchEvent', 'pauseSystemEvents',
          'resumeSystemEvents', 'constructor', '_id', '_name', '_parent', '_children', '_objFlags', 'removeComponent', 'attr', '_persistNode', 'name', 'uuid', 'active', 'activeInHierarchy', 'isValid', 'parent', 'children', 'getParent',
          'setParent', 'addChild', 'insertChild', 'removeFromParent', 'removeChild', 'removeAllChildren',
          'getChildByName', 'getChildByUuid', 'getSiblingIndex', 'setSiblingIndex', 'isChildOf', 'walk',
          'destroy', 'destroyAllChildren')
MEMBERS = {'24': (*COMMON, '_components', 'childrenCount', 'getChildren', 'getChildrenCount', 'getName', 'setName',
                   'zIndex', '_cullingMask', '_touchListener', 'runAction', 'pauseAllActions', 'resumeAllActions', 'stopAllActions', 'stopAction',
                   'stopActionByTag', 'getActionByTag', 'getNumberOfRunningActions', 'cleanup', 'sortAllChildren'),
           '38': (*COMMON, 'id', 'components', 'getChildByPath', 'getPathInHierarchy', 'siblingIndex')}
POINTER_EVENTS = ('TOUCH_START', 'TOUCH_MOVE', 'TOUCH_END', 'TOUCH_CANCEL', 'MOUSE_DOWN', 'MOUSE_MOVE',
                  'MOUSE_ENTER', 'MOUSE_LEAVE', 'MOUSE_UP', 'MOUSE_WHEEL')
EVENTS = {'24': ('CHILD_ADDED', 'CHILD_REMOVED', 'CHILD_REORDER', 'SIBLING_ORDER_CHANGED', 'POSITION_CHANGED', 'SCALE_CHANGED', 'ROTATION_CHANGED', 'SIZE_CHANGED', 'ANCHOR_CHANGED', 'GROUP_CHANGED'),
          '38': ('CHILD_ADDED', 'CHILD_REMOVED', 'PARENT_CHANGED', 'CHILDREN_ORDER_CHANGED', 'SIBLING_ORDER_CHANGED', 'TRANSFORM_CHANGED', 'LAYER_CHANGED')}


TRANSFORMS = "x y z position scale rotation eulerAngles angle forward up right getPosition setPosition getScale setScale getRotation setRotation getWorldPosition setWorldPosition getWorldRotation setWorldRotation getWorldScale setWorldScale getWorldMatrix lookAt".split()
SPATIAL = {
    '24': "rotationX rotationY scaleX scaleY scaleZ skewX skewY is3DNode groupIndex group quat width height anchorX anchorY getContentSize setContentSize getAnchorPoint setAnchorPoint getLocalMatrix _updateLocalMatrix _calculWorldMatrix _updateWorldMatrix _matrix _worldMatrix _anchorPoint _contentSize convertToWorldSpace convertToWorldSpaceAR convertToNodeSpace convertToNodeSpaceAR convertTouchToNodeSpace convertTouchToNodeSpaceAR getNodeToParentTransform getNodeToParentTransformAR getNodeToWorldTransform getNodeToWorldTransformAR getParentToNodeTransform getWorldToNodeTransform getBoundingBox getBoundingBoxToWorld".split(),
    '38': "layer worldPosition worldPositionX worldPositionY worldPositionZ worldRotation worldScale worldMatrix matrix setRTS getWorldRS getWorldRT inverseTransformPoint setRotationFromEuler setWorldRotationFromEuler translate rotate scene hasChangedFlags isTransformDirty invalidateChildren updateWorldTransform".split(),
}


VECTOR_STATICS = ('clone copy set add subtract multiply divide min max ceil floor round inverse inverseSafe '
                  'negate multiplyScalar scaleAndAdd distance squaredDistance len lengthSqr dot cross lerp normalize strictEquals equals').split()
VECTOR_MEMBERS = 'clone set add subtract multiply divide multiplyScalar lengthSqr dot cross lerp normalize equals clampf'.split()


def bindings(baseline):
    result = {'cc.Event', 'cc.Node.EventType', 'cc.Node', 'cc.Scene', 'cc.Component', 'cc.Node.isNode',
              'cc.instantiate', 'cc.isValid', 'cc.Prefab.prototype.name', 'cc.Prefab.prototype.data'}
    for owner in ('cc.Node', 'cc.Component'):
        result.update(owner + '.prototype.' + name for name in (
            'getComponent', 'getComponents', 'getComponentInChildren', 'getComponentsInChildren', 'addComponent'))
    result.update('cc.Component.prototype.' + name for name in (
        'name', 'enabled', 'enabledInHierarchy', 'isValid', '_isOnLoadCalled', 'uuid',
        'destroy', 'schedule', 'scheduleOnce', 'unschedule', 'unscheduleAllCallbacks'))
    modern = baseline == '38'
    prefix = 'cc.' if modern else 'cc.Event.'
    touch, mouse = prefix + 'EventTouch', prefix + 'EventMouse'
    key_hub, hub_type, codes = ('cc.input', 'cc.Input', 'cc.KeyCode') if modern else (
        'cc.systemEvent', 'cc.SystemEvent', 'cc.macro.KEY')
    result.update((key_hub, hub_type, codes, prefix + 'EventKeyboard', prefix + 'EventAcceleration'))
    result.update(key_hub + '.' + method for method in ('on', 'once', 'off', 'targetOff', 'hasEventListener', 'emit',
                  'dispatchEvent', 'removeAll', 'setAccelerometerEnabled', 'setAccelerometerInterval'))
    event_types = ('KEY_DOWN', 'KEY_UP', 'DEVICEMOTION', 'KEY_PRESSING') if modern else ('KEY_DOWN', 'KEY_UP', 'DEVICEMOTION')
    for owner in ((hub_type + '.EventType', 'cc.InputEventType') if modern else (hub_type + '.EventType',)):
        result.add(owner)
        result.update(owner + '.' + event for event in event_types)
    table = Path(__file__).parents[1] / f'targets/Creator{baseline}KeyboardCodes.cs'
    result.update(codes + '.' + name for name in re.findall(r'\("([A-Za-z][A-Za-z0-9_]*)", \d+\)', table.read_text()))
    if modern:
        result.update(('cc.Event.EventKeyboard', 'cc.Event.EventAcceleration'))
    else:
        result.update(('cc.Event.KEYBOARD', 'cc.Event.ACCELERATION'))
    result.update((touch, mouse, 'cc.Touch', 'cc.NodePool'))
    result.update('cc.NodePool.prototype.' + name for name in ('size', 'put', 'get', 'clear'))
    result.update('cc.Event.' + name for name in ('NONE', 'CAPTURING_PHASE', 'AT_TARGET', 'BUBBLING_PHASE'))
    result.update('cc.Event.prototype.' + name for name in ('stopPropagation', 'stopPropagationImmediate', 'isStopped', 'getType', 'getCurrentTarget'))
    for owner in (('cc.Component.EventHandler', 'cc.EventHandler') if modern else ('cc.Component.EventHandler',)):
        result.update((owner, owner + '.emitEvents'))
        result.update(owner + '.prototype.' + name for name in ('emit', '_componentName', '_compId2Name', '_compName2Id', '_genCompIdIfNeeded'))
    points = 'getLocation getLocationInView getPreviousLocation getStartLocation getID getDelta getLocationX getLocationY'.split()
    result.update('cc.Touch.prototype.' + name for name in (*points, 'setTouchInfo', '_setPoint', '_setPrevPoint', 'getStartLocationInView', 'getPreviousLocationInView'))
    result.update(touch + '.prototype.' + name for name in (*points, 'getEventCode', 'getTouches', 'setLocation', 'getDeltaX', 'getDeltaY'))
    result.add(touch + '.MAX_TOUCHES')
    result.update(mouse + '.' + name for name in ('BUTTON_LEFT', 'BUTTON_RIGHT', 'BUTTON_MIDDLE', *(f'BUTTON_{i}' for i in range(4, 9))))
    result.update(mouse + '.prototype.' + name for name in 'getButton setButton getScrollX getScrollY setScrollData getLocation getPreviousLocation getDelta getDeltaX getDeltaY getLocationX getLocationY getLocationInView setLocation'.split())
    if modern:
        for owner, methods in [('cc.Touch', 'getUILocation getUIStartLocation getUIPreviousLocation getUIDelta getUILocationX getUILocationY'),
                               (touch, 'getUILocation getUIStartLocation getUIDelta getAllTouches'),
                               (mouse, 'getUILocation getUIPreviousLocation getUIDelta getUILocationX getUILocationY getUIDeltaX getUIDeltaY')]:
            result.update(owner + '.prototype.' + name for name in methods.split())
        result.add(mouse + '.BUTTON_MISSING')
    else:
        result.update(('cc.Event.MOUSE', 'cc.Event.TOUCH', touch + '.prototype._setEventCode', touch + '.prototype._setTouches'))
        result.update(touch + '.' + name for name in ('BEGAN', 'MOVED', 'ENDED', 'CANCELED'))
        result.update(mouse + '.' + name for name in ('NONE', 'DOWN', 'UP', 'MOVE', 'SCROLL'))
    result.update('cc.Node.prototype.' + name for name in (*MEMBERS[baseline], *TRANSFORMS, *SPATIAL[baseline]))
    result.update('cc.Node.EventType.' + key for key in (*EVENTS[baseline], *POINTER_EVENTS))
    result.update('cc.Rect.prototype.' + key for key in ('xMin', 'yMin', 'xMax', 'yMax', 'clone', 'equals',
                                                          'contains', 'containsRect', 'intersects', 'intersection', 'union'))
    for dimensions in ('2', '3'):
        owner = 'cc.Vec' + dimensions
        result.add(owner)
        result.update(owner + '.' + name for name in VECTOR_STATICS)
        result.update(owner + '.prototype.' + name for name in VECTOR_MEMBERS)
        if modern:
            result.update(owner + '.prototype.' + name + dimensions + 'f' for name in ('add', 'subtract', 'multiply', 'divide'))
            result.update(owner + '.prototype.' + name for name in ('negative', 'length', 'strictEquals'))
        else:
            result.update(owner + '.' + name for name in ('sub', 'mul', 'div', 'scale', 'mag', 'squaredMagnitude'))
            result.update(owner + '.prototype.' + name for name in (
                'sub subSelf mul mulSelf scale scaleSelf div divSelf neg negSelf negate addSelf normalizeSelf '
                'mag magSqr len fuzzyEquals maxAxis').split())
    for owner in (('game', 'director') if baseline == '38' else ('game',)):
        result.update('cc.' + owner + '.' + method for method in ('addPersistRootNode', 'isPersistRootNode', 'removePersistRootNode'))
    if baseline == '38':
        result.update(('cc.js.getClassId', 'cc.js.getClassById', 'cc.director.getScene', 'cc.Node.resetHasChangedFlags', 'cc.Node.NodeSpace', 'cc.Node.TransformBit', 'cc.Node.TransformDirtyBit'))
        result.update('cc.NodeEventType.' + key for key in (*EVENTS[baseline], *POINTER_EVENTS))
    return result


def templates(baseline):
    return ['SourceEngineNodes.cs', 'CreatorNodeScene.cs', 'CreatorNodeHierarchy.cs', 'Creator' + baseline + 'NodeHierarchy.cs',
            'CreatorNodeTransform.cs', 'Creator' + baseline + 'NodeTransform.cs', 'CreatorVectorMath.cs', 'CreatorNodeEvents.cs',
            'CreatorNodeInputEvents.cs', 'CreatorNodePointer.cs', 'CreatorNodeClone.cs', 'CreatorNodePool.cs', 'CreatorComponentEvents.cs',
            'CreatorSystemInput.cs', 'Creator' + baseline + 'KeyboardCodes.cs']
