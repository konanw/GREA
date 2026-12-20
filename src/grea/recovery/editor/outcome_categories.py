"""Name the cause of every failed check, what it means for the project, and what to do about it.

One missing component fails several checks: its own, its references', its node's. The report counts the objects that are
affected and keeps the number of checks beside it. A finding whose code no category knows is reported under
``UNEXPECTED`` with its code, so a new check can never disappear into a total.
"""
import re
from collections import Counter

from grea.recovery.prefab.prefab_component_coverage import _VISUAL_TYPES

# id: (title, effect on the project, what to do). Their order is the order of the report.
CATEGORIES = {
    'ASSET_NOT_RECOVERED': (
        '引用的资源没有转出', '这些位置缺少图片、骨骼、材质或字体，画面上会是空的。',
        '原包或下载缓存里没有时，用 --remote 补上再转换；格式不支持的，在工程里换成自己的资源。'),
    'COMPONENT_NOT_CONVERTED': (
        '组件没有转出', '节点还在，但没有这个组件的显示或行为。', '按列出的组件类型，在工程里加上对应的 Unity 组件。已知范围见使用指南的已知限制。'),
    'REFERENCE_EMPTY': (
        '脚本字段的引用是空的', '脚本读到这个字段时会是空值。', '所指的组件或资源没有转出时先补它，再在 Inspector 里把它拖到这个字段。'),
    'LAYOUT_DIFFERS': (
        '位置或大小和来源不同', '界面可能错位。', '打开所在的 Prefab，对照原版调整。'),
    'TEXT_DIFFERS': (
        '文字、字体或行高和来源不同', '文字内容或排版可能不对。', '检查文字组件用的字体和内容。'),
    'ANIMATION_DIFFERS': (
        '动画和来源不同', '动画的曲线、时长或循环方式不对。', '检查列出的动画文件。'),
    'CONTENT_DIFFERS': (
        '组件在，但内容和来源不同', '组件的字段、启用状态或显示内容和来源不一致。', '打开列出的节点，对照来源修正。'),
    'OWNER_NOT_SAVED': (
        'Prefab 或场景没有存好', '这个 Prefab 或场景不完整，里面的节点没有可靠的保存结果。', '重新导入；仍然出现时看导入日志里的错误。'),
    'FILE_CHANGED': (
        '文件在核对前被改动', '核对的不是导入写出的文件，其余结论可能不可靠。', '不要在导入过程中改动工程，重新导入一次。'),
    'NAME_NOT_TIDY': (
        '目录还用着原包的打包名', '不影响运行，只是工程目录不够清楚。', '可以在 Unity 里把这些文件移到对应的目录。'),
    'EVIDENCE_INCOMPLETE': (
        '缺少核对需要的记录', '不能确认这些对象是对是错。', '重新导入。记录仍然不全时请提交问题，附上这里的代码。'),
    'UNEXPECTED': (
        '没有归类的问题', '核对发现了报告还没有说明的问题。', '请提交问题，附上这里的代码。'),
}
CODES = {
    'ASSET_NOT_RECOVERED': 'SPRITE_MISSING SPRITE_READBACK_MISMATCH TARGET_REFERENCE_MISSING FONT_IMPORT_FAILED TMP_FONT_CREATION_FAILED '
                           'MATCHING_FONT_MISSING NATIVE_SPINE_DATA_MISSING NATIVE_SPINE_RUNTIME_MISSING SPRITE_EFFECT_UNAVAILABLE '
                           'JSON_READBACK_MISMATCH TMP_SHADER_RESOURCES_MISSING NATIVE_ANIMATION_CLIP_MISSING NATIVE_GALLERY_READBACK',
    'COMPONENT_NOT_CONVERTED': 'COMPONENT_NOT_IMPORTED MULTIPLE_GRAPHICS_ON_NODE OUTLINE_LABEL_MISSING '
                               'SOURCE_COMPONENT_WITHOUT_NATIVE_DISPOSITION NATIVE_PAGE_INDICATOR_MISSING '
                               'NATIVE_ANIMATION_ANIMATOR_REFUSED NATIVE_DRAWING_MISSING',
    'REFERENCE_EMPTY': 'STATIC_FIELD_NATIVE_MISMATCH PERSISTENT_CALL_PENDING PERSISTENT_CALL_SIGNATURE PERSISTENT_CALL_TARGET_MISSING '
                       'NATIVE_INPUT_TEXT_MISSING NATIVE_SCALE_TARGET_MISSING NATIVE_SCROLL_CONTENT_MISSING',
    'LAYOUT_DIFFERS': 'SOURCE_PREFAB_GEOMETRY_MISMATCH NODE_READBACK_MISMATCH SCROLL_STATIC_EVIDENCE_UNVERIFIED '
                      'DYNAMIC_UI_STATE_CHANGE_NOT_VERIFIED',
    'TEXT_DIFFERS': 'TEXT_WITHOUT_ROOM LABEL_FONT_READBACK_MISMATCH NATIVE_TTF_LINEBOX_MISSING BITMAP_FONT_READBACK_MISMATCH TTF_GLYPHS_MISSING '
                    'BITMAP_ATLAS_READBACK_MISMATCH BITMAP_INK_PROOF_MISSING TMP_RESOURCES_NOT_VERIFIED',
    'ANIMATION_DIFFERS': 'ANIMATION_READBACK_MISMATCH',
    'CONTENT_DIFFERS': 'SOURCE_PREFAB_REFERENCE_MISMATCH NATIVE_STATIC_FIELD_READBACK_INCOMPLETE NATIVE_DISABLED_FIELDS_UNVERIFIED '
                       'NATIVE_COMPONENT_IDENTITY_MISMATCH NATIVE_COMPONENT_READBACK_AMBIGUOUS NATIVE_DISABLED_REASON_UNPROVEN '
                       'SOURCE_SCENE_HIDDEN VISIBLE_SOURCE_NATIVE_COMPONENT_DISABLED COMPONENT_NATIVE_ENABLED_MISMATCH COMPONENT_NODE_ACTIVITY_MISMATCH '
                       'STATIC_PRESENTATION_READBACK_INCOMPLETE STATIC_RETENTION_READBACK_INCOMPLETE SOURCE_VISIBLE_SPINE_NOT_RENDERED '
                       'COMPONENT_PHYSICAL_IDENTITY_ALIAS COMPONENT_UNOWNED_NATIVE_GRAPHIC COMPONENT_SOURCE_VISIBILITY_MISMATCH COMPONENT_SCENE_STATIC_FIELDS_UNVERIFIED '
                       'STATIC_MASK_CLIPPING_UNVERIFIED VIEW_REFERENCE_READBACK_MISMATCH NATIVE_PREFAB_TEMPLATE_GUID '
                       'RENDERED_PRESENTATION_WITH_DISABLED_NATIVE STATIC_TIME_MATERIAL_OWNER_MISMATCH BUTTON_MATERIAL_PROJECTION_READBACK_PIN',
    'OWNER_NOT_SAVED': 'SOURCE_PREFAB_NOT_VERIFIED SOURCE_PREFAB_GUID_CHANGED SOURCE_PREFAB_GEOMETRY_NOT_VERIFIED SOURCE_SCENE_NOT_VERIFIED '
                       'SOURCE_SCENE_GUID_CHANGED SOURCE_SCENE_NODES_NOT_VERIFIED SOURCE_LAUNCH_SCENE_READBACK NATIVE_PREFAB_ASSET_TYPE '
                       'NATIVE_PREFAB_INSTANCE_SET NATIVE_PREFAB_RELATION_NOT_VERIFIED SCENE_ROUNDTRIP_NOT_VERIFIED '
                       'EDITABLE_ROUNDTRIP_NOT_VERIFIED NATIVE_ARTIFACT_MISSING COMPONENT_SOURCE_OWNER_UNRESOLVED '
                       'COMPONENT_PHYSICAL_INVENTORY_UNVERIFIED NATIVE_PREFAB_MOUNTED_CHILDREN_NOT_VERIFIED '
                       'NATIVE_PREFAB_MOUNTED_COMPONENTS_NOT_VERIFIED NATIVE_VERIFICATION_MISSING',
    'FILE_CHANGED': 'NATIVE_FILE_CHANGED GENERATED_FILE_CHANGED DUPLICATE_TARGET_GUID ASSIGNED_NATIVE_IDENTITY_CHANGED '
                    'TARGET_LAYOUT_INVALID',
    'NAME_NOT_TIDY': 'LAYOUT_FORBIDDEN_NAME',
    'EVIDENCE_INCOMPLETE': 'COMPONENT_ROLE_MISMATCH COMPONENT_OWNER_ROLE_AMBIGUOUS EDITOR_READBACK_FAILED NATIVE_DIAGNOSTICS_INVALID '
                           'VERIFICATION_REPORT_SIZE NATIVE_OUTCOME_UNREADABLE NATIVE_LOG_MISSING',
}
BY_CODE = {code: category for category, codes in CODES.items() for code in codes.split()}
# Families of codes about the records themselves, whichever component they name.
RECORDS = re.compile(r'(COMPONENT_(PHYSICAL|SCENE|OWNER|TOP_LEVEL|TARGET|NODE|PEER|UNKNOWN|SCOPE|PERSISTENT|SOURCE)_|SCROLL_STATIC_|NATIVE_READBACK_'
                     r'|NATIVE_FILE_INVENTORY|NATIVE_SOURCE_GRAPH|DYNAMIC_UI_|STATIC_SORT_|STATIC_SPINE_|SPINE_RENDERER_|SOURCE_COMPONENT_'
                     r'|STATIC_PRESENTATION_|[A-Z_]+_(AMBIGUOUS|UNRESOLVED|CONFLICT)$|COMPONENT_UNJOINED_|CREATOR_COMPONENT_OWNER_)')
# The cause a component has decides its category before the check that found it does.
FIRST = ('FILE_CHANGED', 'OWNER_NOT_SAVED', 'COMPONENT_NOT_CONVERTED', 'ASSET_NOT_RECOVERED', 'REFERENCE_EMPTY', 'ANIMATION_DIFFERS',
         'LAYOUT_DIFFERS', 'TEXT_DIFFERS', 'CONTENT_DIFFERS', 'NAME_NOT_TIDY', 'EVIDENCE_INCOMPLETE', 'UNEXPECTED')
FIELD = re.compile(r': (\S*#\d+(?:/components/\d+)?)(?:/\S*)?$')


def subject(row):
    """The source object a finding is about. A field's finding names its owner Prefab and puts the component in its text."""
    if row.get('code') == 'STATIC_FIELD_NATIVE_MISMATCH' and (match := FIELD.search(str(row.get('message')))):
        return match[1]
    return str(row.get('sourceId') or row.get('location'))


def category(row):
    code = str(row.get('code'))
    return BY_CODE.get(code) or ('EVIDENCE_INCOMPLETE' if RECORDS.match(code) else 'UNEXPECTED')


def categorise(rows, types=None):
    """Failed checks as one entry per cause, each affected object counted once under its first cause.

    ``types`` maps a component to its source type and the content its saved counterpart lacks, when known."""
    types = types or {}
    causes = {}
    for row in rows:
        causes.setdefault(subject(row), []).append(row)
    found = {}
    for name, own in causes.items():
        saved, kinds = types.get(name) or {}, {category(row) for row in own}
        if saved.get('representation') == 'disabled-source-data-carrier' and len(kinds) > 1:
            kinds.discard('COMPONENT_NOT_CONVERTED')  # The script is on its node; what fails is one of its fields.
        kind, gap = next(value for value in FIRST if value in kinds), saved.get('evidenceGap') or next((row['evidenceGap'] for row in own if row.get('evidenceGap')), None)
        if gap in ('sprite-missing', 'spine-data-missing', 'mask-shape-missing'):
            kind = 'ASSET_NOT_RECOVERED'
        elif gap == 'text-differs':
            kind = 'TEXT_DIFFERS'
        entry = found.setdefault(kind, dict(objects=0, checks=0, codes=Counter(), types=Counter(), examples=[]))
        entry['objects'] += 1
        entry['checks'] += len(own)
        entry['codes'].update(str(row.get('code')) for row in own)
        source_type = saved.get('sourceType')
        if source_type:
            entry['types'][source_type if re.match(r'(cc|sp|dragonBones)\.', source_type) else '自定义脚本'] += 1
        if len(entry['examples']) < 3:
            entry['examples'].append(name)
    result = []
    for kind, (title, effect, action) in CATEGORIES.items():
        if kind in found:
            entry = found[kind]
            result.append(dict(code=kind, message=title + '：' + effect, title=title, effect=effect, action=action, count=entry['objects'],
                               checks=entry['checks'], codes=dict(entry['codes'].most_common()), types=dict(entry['types'].most_common()),
                               visible=sum(n for name, n in entry['types'].items() if name in _VISUAL_TYPES), examples=entry['examples']))
    return result
