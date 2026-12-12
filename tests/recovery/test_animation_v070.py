import math
import unittest

from grea.recovery.assets.animation import normalize_clip, plan_clips, sample, _source_progress


def clip(prop='position',curve='sineOut',start=0.0,end=1.0):
    value0=[start,start,0.0] if prop=='position' else ([start,start,1.0] if prop=='scale' else start)
    value1=[end,end,0.0] if prop=='position' else ([end,end,1.0] if prop=='scale' else end)
    return dict(__type__='cc.AnimationClip',_name='v070 curve fixture',_duration=1.0,sample=30,
        curveData={'props':{},'paths':{'child':{'props':{prop:[dict(frame=0.0,value=value0,curve=curve),dict(frame=1.0,value=value1)]}}}},events=[])


def source_value(curve,a,b,u):
    return a+(b-a)*_source_progress(curve,u)


def dense_error(keys,curve,a,b,intervals=10000):
    worst=0.0
    for i in range(intervals+1):
        t=i/intervals
        for left,right in zip(keys,keys[1:]):
            if t<=right['time']+1e-15:
                local=(t-left['time'])/(right['time']-left['time'])
                approx=left['value']+(right['value']-left['value'])*local
                exact=source_value(curve,a,b,t)
                worst=max(worst,abs(exact-approx));break
    return worst


class AnimationV070Tests(unittest.TestCase):
    def test_cocos_sine_easing_endpoints_midpoint_and_adaptive_native_keys(self):
        self.assertAlmostEqual(_source_progress('sineIn',0),0)
        self.assertAlmostEqual(_source_progress('sineIn',1),1)
        self.assertAlmostEqual(_source_progress('sineOut',.5),math.sqrt(.5))
        self.assertAlmostEqual(_source_progress('sineInOut',.5),.5)
        normalized,gaps=normalize_clip(clip('position','sineOut',0,10),'source:clip','fixture#instances/0')
        track=next(t for t in normalized['tracks'] if t['property']=='position.x')
        self.assertFalse(gaps)
        self.assertGreater(len(track['keys']),2)
        self.assertEqual(track['keys'][0]['time'],0)
        self.assertEqual(track['keys'][-1]['time'],1)
        self.assertTrue(all(a['time']<b['time'] for a,b in zip(track['keys'],track['keys'][1:])))
        evidence=track['curveApproximation']
        self.assertEqual(evidence['tolerance'],.25)
        self.assertLessEqual(dense_error(track['keys'],'sineOut',0,10),evidence['tolerance'])
        self.assertLessEqual(evidence['maxAbsoluteProbeError'],evidence['tolerance'])

    def test_cocos_cubic_bezier_control_order_and_error_bound(self):
        curve=[.25,.1,.25,1.0]
        self.assertAlmostEqual(_source_progress(curve,0),0,places=12)
        self.assertAlmostEqual(_source_progress(curve,1),1,places=12)
        self.assertGreater(_source_progress(curve,.5),.5)
        normalized,gaps=normalize_clip(clip('scale',curve,1,2),'source:bezier','fixture#instances/0')
        track=next(t for t in normalized['tracks'] if t['property']=='scale.x')
        self.assertFalse(gaps)
        self.assertGreater(len(track['keys']),2)
        evidence=track['curveApproximation']
        self.assertLessEqual(dense_error(track['keys'],curve,1,2),evidence['tolerance'])
        self.assertEqual(evidence['method'],'adaptive-source-curve-to-linear')

    def test_cocos_identity_bezier_special_case_remains_linear(self):
        normalized,gaps=normalize_clip(clip('opacity',[0.0,0.0,1.0,1.0],0,255),'source:identity','fixture#instances/0')
        track=next(t for t in normalized['tracks'] if t['property']=='opacity')
        self.assertFalse(gaps)
        self.assertEqual(len(track['keys']),2)
        self.assertNotIn('curveApproximation',track)

    def test_cocos_mixed_vector_keys_preserve_xy_curve_and_report_depth(self):
        for prop in ('position','scale'):
            with self.subTest(property=prop):
                curve=[.22,.3,.69,.99]
                source=clip(prop,curve)
                source['curveData']['paths']['child']['props'][prop]=[
                    dict(frame=0,value={'__value_type__':0,'values':[0,0]},curve=curve),
                    dict(frame=.5,value={'__value_type__':1,'values':[1.2,1,9]}),
                    dict(frame=1,value={'__value_type__':0,'values':[1,2]}),
                ]
                normalized,gaps=normalize_clip(source,'source:mixed','fixture#instances/0')
                self.assertFalse(gaps)
                x,y=normalized['tracks']
                self.assertTrue(x['mixedVector'] and y['mixedVector'])
                self.assertEqual([x['property'],y['property']],[prop+'.x',prop+'.y'])
                self.assertEqual(x['keys'][-1]['value'],1)
                self.assertEqual(y['keys'][-1]['value'],2)
                self.assertEqual(x['curveApproximation']['segments'][0]['mode'],curve)
                self.assertLessEqual(x['curveApproximation']['maxAbsoluteProbeError'],
                                     x['curveApproximation']['tolerance'])

    def test_bezier_outside_ordered_time_polygon_uses_creator_roots(self):
        # Creator v2.4.15 bezierByTime outputs at progress 0.5.
        for curve,expected in [([.8,.2,.2,.8],.5),([1.4,.15,-.4,.85],.8588119740405051),
                               ([.65,.2,1.001,.7],.2454629952023944)]:
            with self.subTest(curve=curve):
                normalized,gaps=normalize_clip(clip('x',curve,0,100),'source:bezier','fixture#instances/0')
                self.assertFalse(gaps)
                track,=normalized['tracks']
                self.assertAlmostEqual(sample(track['keys'],.5),100*expected,delta=.25)
                self.assertEqual(sample(track['keys'],1),100)
        normalized,gaps=normalize_clip(clip('x',[.25,1e7,.75,-1e7],0,100),'source:bad','fixture#instances/0')
        self.assertFalse(normalized['tracks'])
        self.assertIn('ANIMATION_APPROXIMATION_BUDGET',{g['code'] for g in gaps})

    def test_creator_named_easings_overshoot_within_the_channel_tolerance(self):
        for curve in ('backOut','cubicInOut','quadOut','expoOut','quintInOut'):
            with self.subTest(curve=curve):
                normalized,gaps=normalize_clip(clip('position',curve,0,100),'source:'+curve,'fixture#instances/0')
                self.assertEqual(gaps,[])
                track=next(t for t in normalized['tracks'] if t['property']=='position.x')
                self.assertLessEqual(dense_error(track['keys'],curve,0,100),track['curveApproximation']['tolerance']+1e-9)
        normalized,_=normalize_clip(clip('position','backOut',0,100),'source:back','fixture#instances/0')
        self.assertGreater(max(k['value'] for k in normalized['tracks'][0]['keys']),100)
        # An unbounded end slope cannot meet the tolerance within the key budget; it stays a gap.
        normalized,gaps=normalize_clip(clip('position','circIn',0,100),'source:circ','fixture#instances/0')
        self.assertEqual([t['property'] for t in normalized['tracks']],['position.z']);self.assertIn('ANIMATION_APPROXIMATION_BUDGET',{g['code'] for g in gaps})

    def test_other_properties_and_unknown_easing_are_not_smoothed(self):
        # Single-axis transform channels share the bounded approximation.
        doc=clip('x','sineOut',0,10)
        normalized,gaps=normalize_clip(doc,'source:x','fixture#instances/0')
        self.assertEqual(gaps,[])
        track,=normalized['tracks']
        self.assertLessEqual(dense_error(track['keys'],'sineOut',0,10),track['curveApproximation']['tolerance']+1e-9)
        doc=clip('skewX','sineOut',0,10)
        normalized,gaps=normalize_clip(doc,'source:skew','fixture#instances/0')
        self.assertFalse(normalized['tracks'])
        self.assertIn('ANIMATION_PROPERTY_UNSUPPORTED',{g['code'] for g in gaps})
        doc=clip('opacity','bounceOut',0,255)
        normalized,gaps=normalize_clip(doc,'source:unknown','fixture#instances/0')
        self.assertFalse(normalized['tracks'])
        self.assertIn('ANIMATION_INTERPOLATION_UNSUPPORTED',{g['code'] for g in gaps})


    def test_native_plan_uses_approximated_linear_keys_without_executing_events(self):
        class Naming:
            def reserve(self,items):pass
            def path(self,sid,kind,suffix,metadata=None):return 'Assets/Game/Content/Animations/Curve.anim'
        doc=clip('opacity','sineInOut',0,255);doc['events']=[dict(frame=.5,func='callback',params=[])]
        normalized,gaps=normalize_clip(doc,'gameAsset:curve','curve.json#instances/0')
        ir={'animationSchemaVersion':1,'sourceProfile':'cocos-2.4.15-bundle','sourceNames':{'gameAsset:curve':{'logicalPath':'Prefab/UI/Task/TaskItem'}},
            'nodes':[{'sourceId':'root','name':'Root','parent':None,'children':['child'],'position':[0,0,0],'scale':[1,1,1]},{'sourceId':'child','name':'child','parent':'root','children':[],'position':[0,0,0],'scale':[1,1,1]}],
            'components':[{'sourceId':'root#animation','type':'cc.Animation','node':'root','clips':['gameAsset:curve'],'enabled':True}],
            'animationClips':[normalized]}
        specs,plan_gaps=plan_clips(ir,'fixture','unity-6000.6.2f1-ugui',naming=Naming())
        self.assertFalse(plan_gaps)
        track=specs[0]['tracks'][0]
        self.assertGreater(len(track['keys']),2)
        self.assertTrue(all(k['interpolation']=='linear' for k in track['keys']))
        self.assertTrue(all(k['time']<b['time'] for k,b in zip(track['keys'],track['keys'][1:])))
        self.assertEqual(specs[0]['events'][0]['binding'],'manual-only')
        self.assertFalse(specs[0]['events'][0]['executed'])
        self.assertFalse(specs[0]['autoPlay'])

    def test_source_events_remain_manual_contracts(self):
        doc=clip('opacity','sineOut',0,255)
        doc['events']=[dict(frame=.5,func='onReward',params=['coin'])]
        normalized,gaps=normalize_clip(doc,'source:event','fixture#instances/0')
        self.assertTrue(normalized['tracks'])
        self.assertEqual(normalized['events'][0]['binding'],'manual-only')
        self.assertFalse(normalized['events'][0]['executed'])
        self.assertIn('ANIMATION_EVENT_BINDING_REQUIRED',{g['code'] for g in gaps})


if __name__=='__main__':unittest.main()
