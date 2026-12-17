import json

import pytest
from PIL import Image

from grea.development.ui_visual_audit import DEFAULTS, audit, read_exemptions, run, run_source_map, source_visual_map

SCREEN = [750, 1334]


def image(path, r, tex=True, col=(1, 1, 1, 1), ga=1.0, sh='UI/Default', src=None, k='Image', **extra):
    node = dict(p=path, self=True, active=True, c=['RectTransform', 'CanvasRenderer', k], r=list(r),
                sz=[r[2] - r[0], r[3] - r[1]], ga=ga, s='frame' if tex else None,
                img=dict(k=k, on=True, tex=tex, tn='atlas' if tex else 'UnityWhite', col=list(col), mat='Default UI Material',
                         sh=sh, shOk=True, ray=True))
    if src:
        node['src'] = src
    node.update(extra)
    return node


def text(path, r, value, fs=30, rs=None, fit=False, mn=10, al='MiddleCenter', pw=None, ph=None, src=None, c=None, col=(0, 0, 0, 1)):
    w, h = r[2] - r[0], r[3] - r[1]
    node = dict(p=path, self=True, active=True, c=c or ['RectTransform', 'CanvasRenderer', 'Text'], r=list(r), sz=[w, h], ga=1.0, t=value,
                txt=dict(k='Text', on=True, fs=fs, rs=rs if rs is not None else fs, fit=fit, min=mn, max=fs, al=al, ho='Wrap', vo='Truncate',
                         pw=pw if pw is not None else w, ph=ph if ph is not None else h, rw=w, rh=h, sp=1, col=list(col)))
    if src:
        node['src'] = src
    return node


def rules(report):
    return {(f['rule'], f['path']) for f in report['findings']}


def test_white_block_from_untextured_white_image_and_not_from_a_dark_mask():
    nodes = [image('W/bg', [0, 0, 750, 1334], tex=False),
             image('W/mask', [0, 0, 750, 1334], tex=False, col=(0, 0, 0, 0.7)),
             image('W/panel', [100, 300, 650, 1000]),
             image('W/small', [0, 0, 100, 100], tex=False)]
    report = audit(nodes, SCREEN)
    assert ('white-block', 'W/bg') in rules(report)
    assert not {p for r, p in rules(report) if r == 'white-block'} - {'W/bg'}
    finding = next(f for f in report['findings'] if f['rule'] == 'white-block')
    assert finding['severity'] == 'error' and finding['reasons'] == ['untextured-white']


def test_white_block_by_screenshot_pixels_and_covered_candidates(tmp_path):
    shot = Image.new('RGB', tuple(SCREEN), (20, 20, 40))
    # Top half of the PNG is white: probe rect y from 667 to 1334 (origin bottom-left).
    shot.paste((255, 255, 255), (0, 0, 750, 667))
    path = tmp_path / 'frame.png'
    shot.save(path)
    nodes = [image('W/top', [0, 667, 750, 1334]),                      # textured, pixels white -> warning
             image('W/bottom', [0, 0, 750, 667], tex=False),           # untextured but covered by darker content
             image('W/bottom2', [0, 0, 750, 667])]                     # textured, dark pixels -> nothing
    report = audit(nodes, SCREEN, screenshot=path)
    found = {f['path']: f for f in report['findings'] if f['rule'] == 'white-block'}
    assert set(found) == {'W/top', 'W/bottom'}
    assert found['W/top']['reasons'] == ['screenshot-white'] and found['W/top']['severity'] == 'warning'
    assert found['W/bottom']['covered'] and found['W/bottom']['severity'] == 'warning'


def test_missing_or_error_shader_is_a_white_block_reason():
    report = audit([image('W/fx', [0, 0, 750, 700], sh='Hidden/InternalErrorShader')], SCREEN)
    assert report['findings'][0]['reasons'] == ['shader-missing']


def test_empty_sprite_mesh_suppresses_white_quad_but_still_detects_a_lost_source_frame():
    node = image('W/icon', [0, 0, 750, 700], tex=False, src=dict(id='example:root'))
    node['img']['emptyMesh'] = True
    assert not audit([node], SCREEN, source={'example:root': dict(sprite=dict(spriteFrame=None))})['findings']
    lost = audit([node], SCREEN, source={'example:root': dict(sprite=dict(spriteFrame='example:frame'))})
    assert rules(lost) == {('missing-sprite', 'W/icon')}


def test_stencil_only_image_reports_color_writes_even_below_white_block_area_threshold():
    node = image('W/clip', [0, 0, 30, 40], tex=False)
    node['img'].update(stencilOnly=True, stencilColorWrites=False)
    assert not audit([node], SCREEN)['findings']
    node['img']['stencilColorWrites'] = True
    assert audit([node], SCREEN)['findings'][0]['reasons'] == ['stencil-graphic-writes-color']


def test_tiny_text_reasons():
    source = {'gameAsset:a#2': dict(label=dict(fontSize=40, overflow=0)), 'gameAsset:a#3': dict(label=dict(fontSize=40, overflow=2))}
    nodes = [
        text('W/small', [0, 0, 200, 40], 'hello', fs=12),                                    # below minimum
        text('W/shrunk', [0, 100, 300, 160], 'title', fs=24, src=dict(id='gameAsset:a#2')),   # smaller than source
        text('W/shrinkmode', [0, 200, 300, 260], 'title', fs=24, src=dict(id='gameAsset:a#3')),  # source shrinks itself
        text('W/fit', [0, 300, 300, 360], 'long text', fs=30, rs=10, fit=True, mn=10),       # auto-size floor (+ below minimum)
        dict(image('W/btn', [0, 400, 300, 520]), c=['RectTransform', 'Image', 'Button']),
        text('W/btn/label', [0, 400, 300, 520], 'OK', fs=24),                               # 24 < 0.25 * 120
        text('W/ok', [0, 600, 300, 660], 'fine', fs=30, src=dict(id='gameAsset:a#2')),
    ]
    report = audit(nodes, SCREEN, source=source)
    found = {f['path']: f for f in report['findings'] if f['rule'] == 'tiny-text'}
    assert set(found) == {'W/small', 'W/shrunk', 'W/fit', 'W/btn/label'}
    assert found['W/small']['reasons'] == ['below-minimum']
    assert found['W/shrunk']['reasons'] == ['smaller-than-source'] and found['W/shrunk']['severity'] == 'error'
    assert 'auto-size-at-minimum' in found['W/fit']['reasons']
    assert found['W/btn/label']['reasons'] == ['small-for-button'] and found['W/btn/label']['button'] == 'W/btn'


def test_source_comparison_on_screen_scale_and_decoration_copies():
    # Window root drawn 1:1. The label keeps the source font size 48, but its parent is scaled to 0.4 where the
    # source parent has scale 1: on screen it is 0.4 of the source. Its stroke copy is judged with it.
    source = {'g:a#30': dict(label=dict(fontSize=48, overflow=0), rootScale=[1, 1]),
              'g:a#31': dict(label=dict(fontSize=24, overflow=0), rootScale=[0.5, 0.5])}
    root = dict(p='W', self=True, active=True, c=['RectTransform'], r=[0, 0, 750, 1334], sz=[750, 1334], ga=1)
    label = text('W/tip/txt', [300, 100, 342, 124], 'tip', fs=48, src=dict(id='g:a#30'))
    label['sz'] = [106, 60]
    label['txt'].update(rw=106, rh=60, pw=106, ph=60)
    stroke = dict(text('W/tip/txt/Stroke', [300, 100, 342, 124], 'tip', fs=48), sz=[106, 60])
    half = text('W/half', [0, 500, 200, 524], 'ok', fs=48, src=dict(id='g:a#31'))     # source 24 x 0.5 = 12 on screen
    half['sz'] = [400, 48]
    half['txt'].update(rw=400, rh=48, pw=400, ph=48)
    report = audit([root, label, stroke, half], SCREEN, source=source, thresholds=dict(minFontPixels=1))
    found = {f['path']: f for f in report['findings'] if f['rule'] == 'tiny-text'}
    assert set(found) == {'W/tip/txt'} and found['W/tip/txt']['ratio'] == 0.4


def test_tiny_text_uses_screen_scale():
    # A 30-unit font in a node drawn at half size is 15 screen pixels.
    node = text('W/half', [0, 0, 100, 25], 'x', fs=30)
    node['sz'] = [200, 50]
    node['txt'].update(rw=200, rh=50, pw=200, ph=50)
    assert ('tiny-text', 'W/half') in rules(audit([node], SCREEN))
    node['r'] = [0, 0, 200, 50]
    assert not audit([node], SCREEN)['findings']


def group(path, r=(0, 0, 750, 1334)):
    return dict(p=path, self=True, active=True, c=['RectTransform'], r=list(r), sz=[r[2] - r[0], r[3] - r[1]], ga=1.0)


def test_text_overlap_per_character_and_not_for_laid_out_or_shadow_copies():
    # Each character sits in a wrapper of its own (W/day/cN/t): cousins are compared.
    chars = [group('W'), group('W/day')]
    for i, ch in enumerate('已成功'):
        chars += [group(f'W/day/c{i}'), text(f'W/day/c{i}/t', [300 + i * 4, 600, 340 + i * 4, 640], ch, pw=30, ph=36)]
    laid = [group('W/row')] + [text(f'W/row/t{i}', [100 + i * 40, 800, 140 + i * 40, 840], ch, pw=30, ph=36) for i, ch in enumerate('经营天')]
    shadow = [group('W/title'), text('W/title/shadow', [200, 1000, 500, 1060], '标题'), text('W/title/label', [202, 1002, 502, 1062], '标题')]
    report = audit(chars + laid + shadow, SCREEN)
    overlaps = [f for f in report['findings'] if f['rule'] == 'text-overlap']
    assert {(f['path'], f['other']) for f in overlaps} == {('W/day/c0/t', 'W/day/c1/t'), ('W/day/c0/t', 'W/day/c2/t'), ('W/day/c1/t', 'W/day/c2/t')}
    assert all(f['overlap'] >= DEFAULTS['overlapRatio'] for f in overlaps)


def test_repeated_list_items_with_one_path_are_kept_apart():
    # Two list items share the path W/list/item. The first item's stroke copy belongs to the first label, not to the
    # last node with that path (parents come from the pre-order sequence), so it is judged with its label.
    nodes = [group('W'), group('W/list'),
             group('W/list/item', [0, 600, 300, 700]), text('W/list/item/label', [0, 600, 300, 700], 'one', fs=12),
             text('W/list/item/label/Stroke', [0, 600, 300, 700], 'one', fs=12),
             group('W/list/item', [0, 710, 300, 810]), text('W/list/item/label', [0, 710, 300, 810], 'two', fs=30)]
    report = audit(nodes, SCREEN)
    assert [(f['rule'], f['text']) for f in report['findings']] == [('tiny-text', 'one')]


def test_text_box_follows_alignment():
    # Wide rects that overlap, but left- and right-aligned short texts do not.
    a = text('W/a', [0, 0, 400, 40], 'left', al='MiddleLeft', pw=60, ph=30)
    b = text('W/b', [300, 0, 700, 40], 'right', al='MiddleRight', pw=60, ph=30)
    assert not [f for f in audit([a, b], SCREEN)['findings'] if f['rule'] == 'text-overlap']


def test_missing_sprite_zero_size_and_color_differs():
    source = {'gameAsset:b#1': dict(sprite=dict(spriteFrame='gameAsset:f1'), color=[255, 255, 255, 255]),
              'gameAsset:b#2': dict(sprite=dict(spriteFrame=None)),
              'gameAsset:b#3': dict(color=[0, 0, 0, 180])}
    nodes = [image('W/lost', [0, 0, 50, 50], tex=False, src=dict(id='gameAsset:b#1', b=[dict(type='cc.Sprite')])),
             image('W/empty', [0, 60, 50, 110], tex=False, col=(0.2, 0.2, 0.2, 1), src=dict(id='gameAsset:b#2', b=[dict(type='cc.Sprite')])),
             image('W/plain', [0, 120, 50, 170], tex=False, col=(0.2, 0.2, 0.2, 1)),
             dict(image('W/flat', [0, 200, 50, 200]), sz=[50, 50]),       # collapsed by a scale
             image('W/bar', [0, 250, 0, 280]),                             # an empty progress fill: own width 0
             image('W/mask', [0, 300, 750, 400], tex=False, col=(1, 1, 1, 0.7), src=dict(id='gameAsset:b#3'))]
    report = audit(nodes, SCREEN, source=source)
    found = {(f['rule'], f['path']): f for f in report['findings']}
    assert found[('missing-sprite', 'W/lost')]['severity'] == 'error'
    assert found[('missing-sprite', 'W/empty')]['reason'] == 'source-without-frame'
    assert ('missing-sprite', 'W/plain') not in found
    assert ('zero-size-visible', 'W/flat') in found and ('zero-size-visible', 'W/bar') not in found
    assert found[('color-differs', 'W/mask')]['sourceColor'] == [0, 0, 0, 180]


def test_invisible_nodes_are_ignored():
    nodes = [image('W/hidden', [0, 0, 750, 1334], tex=False, ga=0.0),
             dict(image('W/inactive', [0, 0, 750, 1334], tex=False), active=False),
             dict(p='W/old', self=True, active=True, c=['RectTransform'])]
    stencil = image('W/list/Mask', [0, 0, 750, 1334], tex=False)
    stencil['img']['mat'] = 'Stencil Id:1, Op:Replace, Comp:Always, WriteMask:255, ReadMask:255, ColorMask:0 AlphaClip:True (Default UI Material)'
    report = audit(nodes + [stencil], SCREEN)
    assert report['status'] == 'passed' and report['visualNodes'] == 3


def test_exemptions_and_threshold_overrides(tmp_path):
    nodes = [image('Win/bg', [0, 0, 750, 1334], tex=False), text('Win/small', [0, 0, 200, 40], 'x', fs=12)]
    rows = read_exemptions({'exemptions': [dict(path='Win/bg', rules=['white-block'], reason='designed white page', window='Shop*')]})
    report = audit(nodes, SCREEN, exemptions=rows, window='ShopWindow', thresholds=dict(minFontPixels=10))
    assert rules(report) == set() and report['exempted'] == 1 and report['status'] == 'passed'
    assert rules(audit(nodes, SCREEN, exemptions=rows, window='Other')) == {('white-block', 'Win/bg'), ('tiny-text', 'Win/small')}
    with pytest.raises(ValueError):
        audit(nodes, SCREEN, thresholds=dict(nope=1))
    with pytest.raises(ValueError):
        read_exemptions([dict(path='x')])


def test_source_map_from_ir_and_plan_shapes(tmp_path):
    ir = dict(nodes=[dict(sourceId='g:a#1', name='title', size=[300, 60], color=[255, 255, 255, 255], opacity=255, components=['g:a#1/c/0']),
                     dict(sourceId='g:a#2', name='bg', size=[750, 1334], color=[0, 0, 0, 255], opacity=160, components=['g:a#2/c/0'],
                          parent='g:a#4', scale=[1, 1, 1]),
                     dict(sourceId='g:a#4', name='pop', parent='g:a#1', scale=[0.5, 0.5, 1], color=[255, 255, 255, 255], components=[]),
                     dict(sourceId='g:a#3', name='plain', color=[255, 255, 255, 255], opacity=255, components=[])],
              components=[dict(sourceId='g:a#1/c/0', node='g:a#1', type='cc.Label', enabled=True, fontSize=40, overflow=1, lineHeight=44, text='Hi'),
                          dict(sourceId='g:a#2/c/0', node='g:a#2', type='cc.Sprite', enabled=True, sourceData={'_spriteFrame': {'__sourceId__': 'g:f'}, '_type': 0})])
    result = source_visual_map(ir)
    assert set(result['nodes']) == {'g:a#1', 'g:a#2'}
    assert result['nodes']['g:a#1']['label'] == dict(type='cc.Label', text='Hi', fontSize=40, lineHeight=44, overflow=1)
    assert result['nodes']['g:a#2']['sprite']['spriteFrame'] == 'g:f' and result['nodes']['g:a#2']['color'] == [0, 0, 0, 160]
    assert result['nodes']['g:a#2']['rootScale'] == [0.5, 0.5]
    path = tmp_path / 'ir.json'
    path.write_text(json.dumps(ir))
    summary = run_source_map(str(path), str(tmp_path / 'map'))
    assert (summary['labels'], summary['sprites']) == (1, 1)


def test_command_reads_tree_object_and_writes_report(tmp_path):
    tree = tmp_path / 'tree.json'
    tree.write_text(json.dumps(dict(window='W', screen=SCREEN, nodes=[image('W/bg', [0, 0, 750, 1334], tex=False)])))
    result = run(str(tree), str(tmp_path / 'out'))
    assert result['status'] == 'issues' and result['rules'] == {'white-block': 1} and result['window'] == 'W'
    assert json.loads((tmp_path / 'out' / 'ui-visual-audit.json').read_text())['findings'][0]['rule'] == 'white-block'


def test_a_tree_without_visual_fields_is_not_checked():
    assert audit([], SCREEN)['status'] == 'not_checked'
    assert audit([dict(p='W/plain', c=['Transform'])], SCREEN)['status'] == 'not_checked'
