"""Object layouts of the Unity editions for China, and their conversion to the layouts of Unity itself.

Tuanjie and some builds of Unity for China (versions that end in ``c1``) write extra fields into textures, GameObjects,
animation clips, renderers and Shaders. A Player carries no type information, and every reader then assumes Unity's own
layout. The extra fields below come from the type information of bundles that Tuanjie wrote itself; those of Shaders are
inferred. A layout is used only when it reads an object to its last byte and writes the same bytes back, so a wrong one
leaves the object unread instead of misread.
"""
import functools
import re
import struct

EDITION = re.compile(r'(\d+\.\d+\.\d+)(?:t\d+|[abfp]\d+c\d+)')
GAME_OBJECT, MATERIAL, TEXTURE, SHADER, CLIP, CUBEMAP, ANIMATOR = 1, 21, 28, 48, 74, 89, 95
ALIGN = 0x4000


def _field(name, kind, size=4, flag=0, *children):
    return name, kind, size, flag, children


def _text(name, flag=0x8000):
    return _field(name, 'string', -1, flag, _field('Array', 'Array', -1, 0x4001, _field('size', 'int', 4, 1), _field('data', 'char', 1, 1)))


def _vector(name, kind, size, flag=0, array=0):
    return _field(name, 'vector', -1, flag, _field('Array', 'Array', -1, array, _field('size', 'int'), _field('data', kind, size)))


# path of the parent, the field before, the added fields
_STREAMING = ('', 'm_MipsStripped', (
    _field('m_WebStreaming', 'bool', 1, ALIGN), _field('m_PriorityLevel', 'int'), _field('m_UploadedMode', 'int'),
    _field('m_DataStreamData', 'DataStreamingInfo', -1, 0x8000, _field('size', 'unsigned int'), _text('path'))))
_FORMATS = ('', 'm_TextureFormat', (_vector('m_TextureManagerMultiFormatSetting', 'UInt8', 1, 0x8000, ALIGN),))
_ORIGINAL = ('', 'm_StreamData', (
    _field('m_OriginalWidth', 'int'), _field('m_OriginalHeight', 'int'),
    _field('m_OriginalAssetGuid', 'GUID', 16, 0, *(_field(f'data[{index}]', 'unsigned int') for index in range(4)))))
_ACL = ('m_MuscleClip/m_Clip/data', 'm_ConstantClip', (_field(
    'm_ACLClip', 'ACLClip', -1, 0x8000, _field('m_FrameCount', 'unsigned int'), _field('m_BoneCount', 'unsigned int'),
    _field('m_SampleRate', 'float'), _field('m_CurveCount', 'unsigned int'), _vector('m_Tracks', 'UInt8', 1, ALIGN),
    _vector('m_ACLDecoderMap', 'unsigned int', 4), _field('m_UseACLFastSampleMode', 'bool', 1, ALIGN)),))
_CLIP_STREAM = ('', 'm_MuscleClip', (_field('m_StreamingInfo', 'StreamingInfo', -1, 0x8001, _field('offset', 'UInt64', 8),
                                            _field('size', 'unsigned int'), _text('path')),))
_TEXTURES = ((_ORIGINAL,), (_STREAMING, _ORIGINAL), (_STREAMING, _FORMATS, _ORIGINAL))
EXTRA = {
    GAME_OBJECT: ((('', 'm_Layer', (_field('m_HasEditorInfo', 'bool', 1, ALIGN),)),),),
    TEXTURE: _TEXTURES,
    CUBEMAP: _TEXTURES,
    CLIP: ((_ACL, _CLIP_STREAM), (_ACL,), (_CLIP_STREAM,)),
    ANIMATOR: ((('', 'm_UpdateMode', (_field('m_UpdateFrequencyMode', 'int'), _field('m_UpdateFrequency', 'float'))),),),
}
_RENDERER = ((('', 'm_RayTraceProcedural', (_field('m_virtualGeometry', 'UInt8', 1), _field('m_virtualGeometryShadow', 'UInt8', 1, ALIGN),
                                            _field('m_ShadingRate', 'UInt8', 1), _field('m_ForceDisableGRD', 'UInt8', 1, ALIGN))),),
             (('', 'm_RayTraceProcedural', (_field('m_EditionRendering', 'int'),)),))  # Tuanjie 2022.3.62t6
# A Shader numbers the members of its constant buffers and states how many there are.
_SHADER = {'MatrixParameter': 'm_ArraySize', 'VectorParameter': 'm_ArraySize', 'ConstantBuffer': 'm_Size'}


def _node(level, field):
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    name, kind, size, flag, children = field
    return TypeTreeNode(m_Level=level, m_Type=kind, m_Name=name, m_ByteSize=size, m_Version=1, m_MetaFlag=flag,
                        m_Children=[_node(level + 1, child) for child in children])


def _clone(node):
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    return TypeTreeNode(m_Level=node.m_Level, m_Type=node.m_Type, m_Name=node.m_Name, m_ByteSize=node.m_ByteSize, m_Version=node.m_Version,
                        m_MetaFlag=node.m_MetaFlag, m_Children=[_clone(child) for child in node.m_Children])


def _insert(parent, after, fields):
    at = next(index for index, child in enumerate(parent.m_Children) if child.m_Name == after) + 1
    parent.m_Children[at:at] = [_node(parent.m_Level + 1, field) for field in fields]


def _extended(root, additions):
    root = _clone(root)
    for path, after, fields in additions:
        parent = root
        for name in path.split('/') if path else ():
            parent = next(child for child in parent.m_Children if child.m_Name == name)
        _insert(parent, after, fields)
    return root


def _shader(root):
    root = _clone(root)

    def walk(node):
        for child in node.m_Children:
            walk(child)
        if node.m_Type in _SHADER:
            _insert(node, _SHADER[node.m_Type], (_field('m_EditionMember', 'int'),))
    walk(root)
    return root


@functools.lru_cache(maxsize=256)
def layouts(class_id, version):
    """(Unity's own layout, [layouts of the editions]) of one class, or (None, []) for a class Unity does not have."""
    from UnityPy.helpers.Tpk import get_typetree_node

    try:
        own = get_typetree_node(class_id, version)
    except (KeyError, ValueError, StopIteration, AttributeError):
        return None, []
    if class_id == SHADER:
        return own, [_shader(own)]
    additions = EXTRA.get(class_id) or (_RENDERER if any(child.m_Name == 'm_RayTraceProcedural' for child in own.m_Children) else ())
    found = []
    for variant in additions:
        try:
            found.append(_extended(own, variant))
        except StopIteration:  # this version of the class has no such place
            continue
    return own, found


def _measure(node, endian):
    """(function of (bytes, offset) giving the offset after this field, its size when that never varies or None).

    The library reserves memory for whatever length it meets before it notices the end, so a layout that does not fit
    costs seconds per object. This walks the lengths alone."""
    children, aligned = node.m_Children, (node.m_MetaFlag or 0) & ALIGN
    length_of = struct.Struct(endian + 'i').unpack_from

    def array(element, inner_aligned):
        step, size = _measure(element, endian)

        def walk(raw, at):
            count = length_of(raw, at)[0]
            at += 4
            if count < 0 or count * (size or 1) > len(raw) - at:
                raise ValueError('length')
            if size is not None:
                at += count * size
            else:
                for _ in range(count):
                    at = step(raw, at)
            return (at + 3) & ~3 if inner_aligned or aligned else at
        return walk, None

    if node.m_Type == 'TypelessData':
        return array(children[1], False)
    if len(children) == 1 and children[0].m_Type == 'Array':
        return array(children[0].m_Children[1], (children[0].m_MetaFlag or 0) & ALIGN)
    if not children:
        width = node.m_ByteSize
        if width < 0:
            raise ValueError('An empty field has no size')
        return (lambda raw, at: (at + width + 3) & ~3 if aligned else at + width), None if aligned else width
    steps = [_measure(child, endian) for child in children]
    if not aligned and all(size is not None for _, size in steps):
        total = sum(size for _, size in steps)
        return (lambda raw, at: at + total), total

    def walk(raw, at):
        for step, _ in steps:
            at = step(raw, at)
        return (at + 3) & ~3 if aligned else at
    return walk, None


_MEASURES = {}


def fits(obj, node):
    """Whether a layout ends exactly where the object does."""
    key = id(node), obj.reader.endian
    if key not in _MEASURES:
        _MEASURES[key] = node, _measure(node, obj.reader.endian)[0]  # the node is kept, so its id stays its own
    raw = obj.get_raw_data()
    try:
        return _MEASURES[key][1](raw, 0) == len(raw)
    except (ValueError, struct.error, IndexError):
        return False


def encode(obj, value, node):
    from UnityPy.helpers import TypeTreeHelper
    from UnityPy.streams import EndianBinaryWriter

    writer = EndianBinaryWriter(endian=obj.reader.endian)
    TypeTreeHelper.write_typetree(value, node, writer, obj.assets_file)
    return writer.bytes


def decode(obj, node, alone=False):
    """The value an exact layout gives, or None. ``alone``: no other layout is known, so reading to the end is enough."""
    if not fits(obj, node):
        return None
    try:
        value = obj.read_typetree(node, check_read=True)
        # A texture layout can end at the right byte and still be shifted.
        if obj.class_id == TEXTURE and value.get('m_TextureDimension', 2) != 2:
            return None
        if alone:
            return value
        written, raw = encode(obj, value, node), obj.get_raw_data()
        if written == raw:
            return value
        # The gaps between aligned fields may hold flags of the edition; only there may the bytes differ.
        return value if len(written) == len(raw) and all(a == b or not a for a, b in zip(written, raw, strict=True)) else None
    except Exception:  # noqa: BLE001 - the library raises many kinds for a layout that does not fit
        return None


def match(obj, version):
    """(value, layout, whether it is Unity's own) of the one layout that fits an object, or None."""
    own, others = layouts(obj.class_id, version)
    if own is None:
        return None
    # A Shader with no constant buffers fits both; the edition's own layout comes first where it has one.
    carried = getattr(obj.serialized_type, 'node', None)  # a bundle may carry the layout itself
    for node in ([carried] if carried is not None else []) + ([*others, own] if obj.class_id in (SHADER, GAME_OBJECT) else [own, *others]):
        if (value := decode(obj, node, alone=not others or node is carried)) is not None:
            return value, node, node is own
    return None


def _only(value, node):
    """The value without the fields that the layout does not have."""
    if isinstance(value, dict):
        children = {child.m_Name: child for child in node.m_Children}
        return {key: _only(item, children[key]) for key, item in value.items() if key in children}
    if isinstance(value, list) and node.m_Children and node.m_Children[0].m_Type == 'Array':
        element = node.m_Children[0].m_Children[1]
        return value if not element.m_Children or element.m_Type == 'string' else [_only(item, element) for item in value]
    return value


def to_unity(asset):
    """Rewrite one serialized file of an edition in Unity's layouts. Returns {class: number} of what could not be read.

    Objects no layout fits, mostly project settings, are removed: an exporter that assumes Unity's layout would misread
    them. A file with its own type information keeps its objects; the exporter reads them by that information."""
    edition = EDITION.fullmatch(str(asset.unity_version).split('\n', 1)[0].strip())
    if not edition:
        return None
    unread, version = {}, tuple(asset.version)
    for obj in list(asset.objects.values()):
        if obj.class_id in (114, 115):
            continue
        found = match(obj, version)
        if found is None:
            name = getattr(obj.type, 'name', str(obj.class_id))
            unread[name] = unread.get(name, 0) + 1
            del asset.objects[obj.path_id]
        elif not found[2]:
            own = layouts(obj.class_id, version)[0]
            obj.set_raw_data(encode(obj, _only(found[0], own), own))
    if asset._enable_type_tree:
        from grea.recovery.unity.unity_export_trees import complete_node

        for kind in asset.types:
            own = layouts(kind.class_id, version)[0] if kind.class_id != 114 else None
            if own is not None:
                kind.node = complete_node(_clone(own))
    asset.set_version(edition[1] + 'f1')
    asset.mark_changed()
    return unread
