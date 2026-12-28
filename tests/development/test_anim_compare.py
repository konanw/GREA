import json
import math

import pytest

from grea.development import anim_compare, anim_reference, anim_tweens
from grea.development.anim_reference import build, clip_tracks, ease, wrapped_time


def clip(**extra):
    """A synthetic Creator 2.4 clip: root slides in x (linear), child scales on a time Bezier, fades with a
    constant step, rotates with sineOut, toggles active and swaps sprite frames."""
    base = {
        '__type__': 'cc.AnimationClip', '_name': 'synthetic', '_duration': 1.0, 'sample': 60, 'speed': 1, 'wrapMode': 1,
        'curveData': {
            'props': {'position': [{'frame': 0, 'value': [0, 0, 0]}, {'frame': 1.0, 'value': [100, 50, 0]}]},
            'paths': {
                'panel': {'props': {
                    'scale': [{'frame': 0, 'value': {'__value_type__': 1, 'values': [0.5, 0.5, 1]}, 'curve': [0.25, 0.1, 0.25, 1]},
                              {'frame': 0.5, 'value': {'__value_type__': 1, 'values': [1, 1, 1]}}],
                    'opacity': [{'frame': 0, 'value': 0, 'curve': 'constant'}, {'frame': 0.5, 'value': 255}],
                    'angle': [{'frame': 0, 'value': 0, 'curve': 'sineOut'}, {'frame': 1.0, 'value': 90}],
                    'active': [{'frame': 0, 'value': False}, {'frame': 0.25, 'value': True}],
                    'color': [{'frame': 0, 'value': {'__value_type__': 4, 'values': [0xFF0000FF]}},
                              {'frame': 1.0, 'value': {'__value_type__': 4, 'values': [0xFFFFFFFF]}}],
                }, 'comps': {'cc.Sprite': {'spriteFrame': [{'frame': 0, 'value': {'__uuid__': 'u-a'}},
                                                            {'frame': 0.5, 'value': {'__uuid__': 'u-b'}}]}}},
            },
        },
        'events': [{'frame': 0.5, 'func': 'onHalf', 'params': []}],
    }
    base.update(extra)
    return base


def by_key(document):
    return {(t['node'], t['property']): t for t in document['tracks']}


def test_easing_values_match_creator_formulas():
    assert ease('quadIn', 0.5) == pytest.approx(0.25)
    assert ease('quadOut', 0.5) == pytest.approx(0.75)
    assert ease('sineOut', 0.5) == pytest.approx(math.sin(math.pi / 4))
    assert ease('backOut', 0) == pytest.approx(0) and ease('backOut', 1) == pytest.approx(1)
    assert max(ease('backOut', t / 100) for t in range(101)) > 1.05  # overshoot
    assert ease('bounceOut', 1) == pytest.approx(1) and ease('elasticOut', 1) == 1
    assert ease('constant', 0.7) == 0 and ease(None, 0.3) == 0.3
    assert ease([0.2, 0.2, 0.8, 0.8], 0.3) == 0.3  # degenerate Bezier is linear
    assert ease([0.42, 0, 1, 1], 0.5) < 0.5  # ease-in Bezier
    assert ease('easeBackOut', 0.4) == ease('backOut', 0.4)
    assert ease({'fn': 'easeIn', 'rate': 3}, 0.5) == pytest.approx(0.125)
    assert ease({'fn': 'easeOut', 'rate': 2}, 0.25) == pytest.approx(0.5)
    assert ease({'fn': 'easeElasticOut', 'period': 0.3}, 1) == 1
    with pytest.raises(ValueError):
        ease('wobble', 0.5)


def test_clip_sampling_interpolation_kinds():
    document = build(clip(), fps=60, sprite_names={'u-a': 'icon_a', 'u-b': 'icon_b'})
    tracks = by_key(document)
    assert document['frames'] == 61 and document['duration'] == 1.0
    x = tracks[('.', 'x')]['values']
    assert x[30] == pytest.approx(50) and x[60] == pytest.approx(100)
    scale = tracks[('panel', 'scaleX')]['values']
    assert scale[0] == 0.5 and scale[30] == 1 and scale[60] == 1
    assert scale[15] == pytest.approx(0.5 + 0.5 * anim_reference.bezier_by_time([0.25, 0.1, 0.25, 1], 0.5), abs=1e-6)
    opacity = tracks[('panel', 'opacity')]['values']
    assert opacity[29] == 0 and opacity[30] == 255  # constant holds the earlier key until the next one
    angle = tracks[('panel', 'angle')]['values']
    assert angle[30] == pytest.approx(90 * math.sin(math.pi / 4), abs=1e-4)
    active = tracks[('panel', 'active')]['values']
    assert active[14] is False and active[15] is True and tracks[('panel', 'active')]['type'] == 'discrete'
    assert tracks[('panel', 'spriteFrame')]['values'][29] == 'icon_a' and tracks[('panel', 'spriteFrame')]['values'][30] == 'icon_b'
    # 0xFF0000FF is ABGR: r=255, g=0, b=0; channels truncate like cc.Color.
    green = tracks[('panel', 'color.g')]['values']
    assert green[0] == 0 and green[60] == 255 and green[30] == 127.0
    assert document['events'][0]['function'] == 'onHalf' and document['events'][0]['frame'] == 30
    assert tracks[('panel', 'opacity')]['timing']['endFrame'] == 30


def test_wrap_modes_speed_and_root_name():
    assert wrapped_time(1.25, 1.0, anim_reference.WRAP_MODES['loop']) == (pytest.approx(0.25), False)
    assert wrapped_time(1.25, 1.0, anim_reference.WRAP_MODES['pingpong'])[0] == pytest.approx(0.75)
    assert wrapped_time(0.25, 1.0, anim_reference.WRAP_MODES['reverse'])[0] == pytest.approx(0.75)
    assert wrapped_time(3.0, 1.0, anim_reference.WRAP_MODES['normal']) == (1.0, True)
    looped = by_key(build(clip(wrapMode=2), fps=10, duration=2.0, root='Window'))
    assert looped[('Window', 'x')]['values'][15] == pytest.approx(50)
    assert ('Window/panel', 'scaleX') in looped
    fast = build(clip(speed=2), fps=10)
    assert fast['duration'] == 0.5 and by_key(fast)[('.', 'x')]['values'][5] == pytest.approx(100)
    tracks, skipped = clip_tracks({'curveData': {'props': {'mystery': [{'frame': 0, 'value': {'odd': 1}}]}}})
    assert not tracks and skipped[0]['property'] == 'mystery'


def test_tween_timeline_with_unknown_start_and_parallel_steps():
    tweens = [{'id': 'pop', 'target': 'this.node', 'initial': {'scale': 0.7},
               'steps': [{'op': 'to', 'duration': {'unknown': 'this.tweenTime'}, 'props': {'scale': 1}, 'easing': 'backOut'},
                         {'op': 'delay', 'duration': 0.1},
                         {'op': 'parallel', 'branches': [[{'op': 'by', 'duration': 0.2, 'props': {'position': {'x': 0, 'y': 20}}}],
                                                         [{'op': 'to', 'duration': 0.4, 'props': {'opacity': 0}}]]},
                         {'op': 'call', 'detail': 'done'}]}]
    with pytest.raises(ValueError, match='this.tweenTime'):
        build(tweens=tweens)
    document = build(tweens=tweens, fps=10, params={'this.tweenTime': 0.3}, targets={'this.node': 'Root'})
    tracks = by_key(document)
    scale = tracks[('Root', 'scaleX')]['values']
    assert scale[0] == pytest.approx(0.7) and scale[3] == pytest.approx(1) and scale[2] > 0.95
    assert document['duration'] == pytest.approx(0.8) and document['events'][0]['time'] == pytest.approx(0.8)
    y = tracks[('Root', 'y')]
    assert y['startUnknown'] and y['startWeights'][0] == 1 and y['values'][6] == pytest.approx(20)
    opacity = tracks[('Root', 'opacity')]
    assert opacity['values'][8] == 0 and opacity['startWeights'][4] == 1 and opacity['startWeights'][6] == pytest.approx(0.5)


def test_action_style_steps():
    tweens = [{'node': 'n', 'initial': {'angle': 10, 'scale': 2, 'position': {'x': 0, 'y': 0}},
               'steps': [{'op': 'rotateBy', 'duration': 0.5, 'angle': 90},
                         {'op': 'scaleBy', 'duration': 0.5, 'scaleX': 0.5},
                         {'op': 'jumpBy', 'duration': 1.0, 'to': {'x': 100, 'y': 0}, 'height': 40, 'jumps': 2},
                         {'op': 'set', 'props': {'active': False}}]}]
    tracks = by_key(build(tweens=tweens, fps=4))
    assert tracks[('n', 'angle')]['values'][2] == pytest.approx(-80)  # rotateBy is clockwise
    assert tracks[('n', 'scaleX')]['values'][4] == pytest.approx(1)
    y = tracks[('n', 'y')]['values']
    assert y[5] == pytest.approx(40) and y[6] == pytest.approx(0, abs=1e-9)
    assert tracks[('n', 'active')]['values'][-1] is False


SOURCE = ('cc._RF.push({exports:{}},"x","Pop");var M=function(e){function i(){var t=e.apply(this,arguments)||this;'
          'return t.tweenTime=.25,t.scaleFrom=.6,t;}return i.prototype.show=function(){return this.node.scale=this.scaleFrom,'
          'cc.tween(this.node).to(this.tweenTime,{scale:1},{easing:"backOut"}).delay(.1).parallel(cc.tween().by(.2,{position:cc.v2(0,-30)}),'
          'cc.tween().to(.2,{opacity:0})).call(function(){}).start();},i.prototype.blink=function(t){'
          'this.icon.runAction(cc.sequence(cc.fadeOut(.1),cc.delayTime(t),cc.scaleTo(.3,1.2).easing(cc.easeBackOut()),cc.callFunc(this.done,this)));},'
          'i.TIME=.5,i;}(cc.Component);cc._RF.pop()')


def test_extract_tweens_from_minified_class(tmp_path):
    source = tmp_path / 'Pop.js'
    source.write_text(SOURCE)
    result = anim_tweens.run([str(source)], str(tmp_path / 'out'))
    document = json.loads((tmp_path / 'out' / 'anim-tweens.json').read_text())
    assert result['chains'] == 2
    tween, action = document['chains']
    assert tween['method'] == 'show' and tween['target'] == 'this.node' and tween['initial'] == {'scale': 0.6}
    assert [s['op'] for s in tween['steps']] == ['to', 'delay', 'parallel', 'call']
    assert tween['steps'][0] == {'op': 'to', 'duration': 0.25, 'props': {'scale': 1.0}, 'easing': 'backOut'}
    assert tween['steps'][2]['branches'][0][0]['props'] == {'position': {'x': 0.0, 'y': -30.0}}
    assert 'this.tweenTime' in tween['resolved']
    assert action['method'] == 'blink' and action['target'] == 'this.icon'
    sequence = action['steps'][0]['steps']
    assert [s['op'] for s in sequence] == ['to', 'delay', 'to', 'call']
    assert sequence[1]['duration'] == {'unknown': 't'} and sequence[2]['easing'] == 'easeBackOut'
    assert action['unknowns'] == [{'where': 'steps[0].steps[1].duration', 'expression': 't'}]
    reference = build(tweens=document['chains'], params={'t': 0.2}, chains={'Pop:1'}, fps=10)
    assert by_key(reference)[('this.icon', 'opacity')]['values'][1] == 0


def player_frames(document, offset, fps, defect=None, delay_end=0, root='Canvas/Win'):
    """Synthetic Player states: `offset` idle frames, then the reference replayed (optionally with a defect)."""
    tracks = by_key(document)
    count = document['frames']
    frames = []
    for i in range(offset + count + 10):
        k = min(max(0, i - offset), count - 1)
        if delay_end and i - offset > 0:
            k = min(count - 1, round((i - offset) * (count - 1) / (count - 1 + delay_end)))
        x = tracks[('.', 'x')]['values'][k]
        nodes = [dict(p=root, on=True, lp=[x + 7, tracks[('.', 'y')]['values'][k], 0], s=[1, 1, 1], rz=0, a=1)]
        scale = tracks[('panel', 'scaleX')]['values'][k]
        if defect and defect[0] <= i < defect[1]:
            scale += 0.2
        nodes.append(dict(p=root + '/panel', on=tracks[('panel', 'active')]['values'][k], lp=[0, 0, 0], s=[scale, scale, 1],
                          rz=tracks[('panel', 'angle')]['values'][k], a=tracks[('panel', 'opacity')]['values'][k] / 255,
                          spr=tracks[('panel', 'spriteFrame')]['values'][k],
                          col=[tracks[('panel', 'color.' + c)]['values'][k] / 255 for c in 'rgb'] + [1]))
        frames.append(dict(index=i, time=i / fps, unscaledTime=i * 0.05, nodes=nodes))
    return frames


def write_capture(folder, frames, fps, track):
    folder.mkdir()
    (folder / 'sequence.json').write_text(json.dumps(dict(fps=fps, track=[track], frames=[])))
    for frame in frames:
        (folder / f"state-{frame['index']:05d}.json").write_text(json.dumps(frame))


def test_starting_values_in_statements_of_their_own_are_kept(tmp_path):
    script = tmp_path / "Shop.js"
    script.write_text("""cc.Class({ open() { this.other.opacity = 9; this.node.setScale(0.5); this.node.opacity = 0;
        cc.tween(this.node).to(0.2, { opacity: 255 }).start(); },
      shut() { this.node.x = 7; this.play(); cc.tween(this.node).to(0.2, { x: 0 }).start(); } })""", encoding="utf-8")
    anim_tweens.run([str(script)], str(tmp_path / "out"))
    found = {row["method"]: row["initial"] for row in json.loads((tmp_path / "out/anim-tweens.json").read_text(encoding="utf-8"))["chains"]}
    assert found == {"open": {"scale": 0.5, "opacity": 0.0}, "shut": {}}  # What happens after play() is not known


def test_compare_alignment_deviation_timing_and_plots(tmp_path):
    document = build(clip(), fps=30, sprite_names={'u-a': 'icon_a', 'u-b': 'icon_b'})
    reference = tmp_path / 'ref.json'
    reference.write_text(json.dumps(document))
    write_capture(tmp_path / 'same', player_frames(document, 12, 30), 30, 'Canvas/Win')
    same = anim_compare.compare(str(reference), str(tmp_path / 'same'), str(tmp_path / 'out-same'), search=30)
    assert same['alignment']['testStart'] == 12 and same['status'] == 'passed', same
    assert same['summary']['failed'] == 0 and same['summary']['durationDiff'] == pytest.approx(0, abs=0.04)
    report = json.loads((tmp_path / 'out-same' / 'anim-compare.json').read_text())
    x = next(t for t in report['tracks'] if t['node'] == '.' and t['property'] == 'x')
    assert x['positionOffset'] == pytest.approx(7) and x['maxDeviation'] == pytest.approx(0, abs=1e-6)
    assert report['mapping']['panel'] == {'test': 'Canvas/Win/panel', 'how': 'root'}
    assert report['plots'] and (tmp_path / 'out-same' / report['plots'][0]).is_file()
    assert (tmp_path / 'out-same' / 'frames.csv').read_text().count('\n') > 30

    # A scale defect on Player frames 20..22 and an end that comes 6 frames late.
    write_capture(tmp_path / 'bad', player_frames(document, 5, 30, defect=(20, 23)), 30, 'Canvas/Win')
    bad = anim_compare.compare(str(reference), str(tmp_path / 'bad'), str(tmp_path / 'out-bad'), align_mode='start', test_start=5)
    assert bad['status'] == 'issues'
    report = json.loads((tmp_path / 'out-bad' / 'anim-compare.json').read_text())
    scale = next(t for t in report['tracks'] if t['property'] == 'scaleX')
    assert scale['status'] == 'failed' and scale['maxDeviation'] == pytest.approx(0.2, abs=1e-6)
    assert 20 <= scale['atTestFrame'] <= 22 and scale['framesOver'] == 3
    write_capture(tmp_path / 'slow', player_frames(document, 4, 30, delay_end=6), 30, 'Canvas/Win')
    slow = anim_compare.compare(str(reference), str(tmp_path / 'slow'), str(tmp_path / 'out-slow'), align_mode='start',
                                test_start=4, plots=False)
    assert slow['summary']['durationDiff'] == pytest.approx(6 / 30, abs=0.04)
    timing = json.loads((tmp_path / 'out-slow' / 'anim-compare.json').read_text())['timing']
    x_timing = next(t for t in timing if t['node'] == '.' and t['property'] == 'x')
    assert x_timing['endDiffFrames'] == pytest.approx(6, abs=1)


def test_compare_resolves_unknown_tween_start_and_unscaled_clock(tmp_path):
    document = build(tweens=[{'node': '.', 'steps': [{'op': 'by', 'duration': 0.5, 'props': {'position': {'x': 40, 'y': 0}}}]}], fps=20)
    reference = tmp_path / 'ref.json'
    reference.write_text(json.dumps(document))
    frames = []
    for i in range(30):
        # Unscaled clock runs at 20 fps while the game clock is wrong (stalled): only --clock unscaled pairs right.
        t = max(0.0, (i - 3) * 0.05)
        frames.append(dict(index=i, time=0.0, unscaledTime=i * 0.05, nodes=[dict(p='UI/Node', lp=[300 + 80 * min(t, 0.5), 9, 0])]))
    (tmp_path / 'states.json').write_text(json.dumps(dict(fps=20, frames=frames)))
    result = anim_compare.compare(str(reference), str(tmp_path / 'states.json'), str(tmp_path / 'out'), mapping=json.dumps({'.': 'UI/Node'}),
                                  clock='unscaled', search=10, properties='x')
    report = json.loads((tmp_path / 'out' / 'anim-compare.json').read_text())
    x = report['tracks'][0]
    assert result['alignment']['testStart'] == 3 and x['resolvedStart'] == pytest.approx(300)
    assert x['status'] == 'passed' and x['maxDeviation'] == pytest.approx(0, abs=1e-6)
    assert report['mapping']['.']['how'] == 'map'


def test_mapping_by_name_and_unmapped():
    paths = ['A/B/panel', 'A/B/panel/icon', 'A/C/icon']
    resolved = anim_compare.resolve_mapping(['panel', 'panel/icon', 'missing', '.'], paths, {}, None)
    assert resolved['panel'] == ('A/B/panel', 'name') and resolved['panel/icon'] == ('A/B/panel/icon', 'name')
    assert resolved['missing'][0] is None and resolved['.'][0] is None
    regex = anim_compare.resolve_mapping(['icon'], paths, {'icon': 're:C/icon$'})
    assert regex['icon'] == ('A/C/icon', 'map-regex')


def test_reference_from_manifest_clip(tmp_path):
    manifest = dict(assets=[dict(kind='cc.AnimationClip', sourceId='b:1', key='1', logicalPath='Anim/Pop', document=dict(instances=[clip()], root=0)),
                            dict(kind='cc.SpriteFrame', key='u-a', logicalPath='Texture/icon_a'),
                            dict(kind='cc.SpriteFrame', key='u-b', logicalPath='Texture/icon_b')])
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    result = anim_reference.run(str(tmp_path / 'out'), manifest=str(path), clip_name='Pop', fps=30)
    document = json.loads((tmp_path / 'out' / 'anim-reference.json').read_text())
    assert result['tracks'] == len(document['tracks']) and document['sources'][0]['logicalPath'] == 'Anim/Pop'
    assert by_key(document)[('panel', 'spriteFrame')]['values'][-1] == 'icon_b'
    with pytest.raises(ValueError, match='No cc.AnimationClip'):
        anim_reference.run(str(tmp_path / 'out2'), manifest=str(path), clip_name='Nope')


def test_motion_alignment_keeps_shape_errors_visible(tmp_path):
    """A linear Player scale-up against a backOut reference: deviation search would slide the start to hide the
    shape; motion alignment puts the first Player motion on the first reference motion and reports the shape."""
    document = build(tweens=[{'node': '.', 'initial': {'scale': 0.7},
                              'steps': [{'op': 'to', 'duration': 0.3, 'props': {'scale': 1}, 'easing': 'backOut'}]}],
                     fps=60, duration=0.6)
    reference = tmp_path / 'ref.json'
    reference.write_text(json.dumps(document))
    frames = [dict(index=i, time=i / 60, nodes=[dict(p='W/root', s=[v, v, 1])] if i >= 2 else [])
              for i, v in ((i, 0.7 + 0.3 * min(1, max(0, (i - 3) / 18))) for i in range(45))]
    (tmp_path / 'st.json').write_text(json.dumps(dict(fps=60, frames=frames)))
    result = anim_compare.compare(str(reference), str(tmp_path / 'st.json'), str(tmp_path / 'out'),
                                  mapping=json.dumps({'.': 'W/root'}), plots=False)
    assert result['alignment']['testStart'] == 3 and result['alignment']['motionCandidates'] == 2
    assert result['status'] == 'issues' and result['summary']['worst']['maxDeviation'] > 0.1
    assert result['summary']['durationDiff'] == pytest.approx(0.3 - 0.2667, abs=0.02)


def test_a_comparison_without_a_mapped_track_is_not_passed(tmp_path):
    document = build(clip(), fps=30, sprite_names={'u-a': 'icon_a', 'u-b': 'icon_b'})
    reference = tmp_path / 'ref.json'
    reference.write_text(json.dumps(document))
    frames = [dict(index=i, time=i / 30, unscaledTime=i / 30, nodes=[dict(p='Canvas/Other', on=True, lp=[i, 0, 0])]) for i in range(40)]
    write_capture(tmp_path / 'other', frames, 30, 'unused')
    (tmp_path / 'other/sequence.json').write_text(json.dumps(dict(fps=30, frames=[])))
    result = anim_compare.compare(str(reference), str(tmp_path / 'other'), str(tmp_path / 'out'), align_mode='start', allow_unmapped=True,
                                  plots=False)
    assert result['summary']['passed'] == 0 and result['status'] == 'not_checked', result['summary']
