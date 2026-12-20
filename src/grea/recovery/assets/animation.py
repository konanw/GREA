"""Finite conversion-time AnimationClip subset. No source callbacks or runtime evaluation."""
import math
import struct
import sys
from bisect import bisect_right
from collections import defaultdict
from ..io import diagnostic
from ..sources.compiled import fail, ParseError
from ...kernel.bezier_path import sample_position_keys

SCHEMA=1

# Values fixed before reading per-clip error results. Source-unit tolerances are
# intentionally strict for transform scale/opacity and sub-pixel for position.
CHANNEL_TOLERANCE={'position':0.25,'scale':0.001,'opacity':0.25,'rotation':0.01,
                   'color':0.25,'size':0.25}
# Source properties whose eased segments are lowered to bounded linear keys.
EASED_PROPERTIES=('position','scale','opacity','x','y','z','scaleX','scaleY','scaleZ',
                  'angle','rotation','color','width','height')
# Creator 2.4 cc.Widget align flags per axis and cc.Layout types per axis.
WIDGET_AXIS_FLAGS={'x':8|16|32,'y':1|2|4}
LAYOUT_AXES={1:'x',2:'y',3:'xy'}
MAX_APPROXIMATION_KEYS=256
APPROXIMATION_PROBE_INTERVALS=2048
def _back_in_out(t):
    s=2.5949095;t*=2
    if t<1:return t*t*((s+1)*t-s)*.5
    t-=2;return .5*(t*t*((s+1)*t+s)+2)


def _in_out(t,inner,outer):
    t*=2
    return inner(t) if t<1 else outer(t-2)


# Creator 2.4.15 cc.easing, transcribed one to one (JS --t is t-1).
NAMED_EASING={
    'quadIn':lambda t:t*t,'quadOut':lambda t:t*(2-t),
    'quadInOut':lambda t:.5*(t*2)**2 if t*2<1 else -.5*((t*2-1)*(t*2-3)-1),
    'cubicIn':lambda t:t**3,'cubicOut':lambda t:(t-1)**3+1,
    'cubicInOut':lambda t:_in_out(t,lambda u:.5*u**3,lambda u:.5*(u**3+2)),
    'quartIn':lambda t:t**4,'quartOut':lambda t:1-(t-1)**4,
    'quartInOut':lambda t:_in_out(t,lambda u:.5*u**4,lambda u:-.5*(u**4-2)),
    'quintIn':lambda t:t**5,'quintOut':lambda t:(t-1)**5+1,
    'quintInOut':lambda t:_in_out(t,lambda u:.5*u**5,lambda u:.5*(u**5+2)),
    'sineIn':lambda t:1-math.cos(t*math.pi/2),'sineOut':lambda t:math.sin(t*math.pi/2),
    'sineInOut':lambda t:0.5*(1-math.cos(math.pi*t)),
    'expoIn':lambda t:0 if t==0 else 1024**(t-1),'expoOut':lambda t:1 if t==1 else 1-2**(-10*t),
    'expoInOut':lambda t:0 if t==0 else 1 if t==1 else (.5*1024**(t*2-1) if t*2<1 else .5*(2-2**(-10*(t*2-1)))),
    'circIn':lambda t:1-math.sqrt(1-t*t),'circOut':lambda t:math.sqrt(1-(t-1)**2),
    'circInOut':lambda t:_in_out(t,lambda u:-.5*(math.sqrt(1-u*u)-1),lambda u:.5*(math.sqrt(1-u*u)+1)),
    'backIn':lambda t:t*t*(2.70158*t-1.70158),'backOut':lambda t:(t-1)**2*(2.70158*(t-1)+1.70158)+1,
    'backInOut':_back_in_out,
}
SUPPORTED_EASING=set(NAMED_EASING)


def _creator_bezier_parameter(x1, x2, time):
    # Creator 2.4.15 animation/bezier.js (Cardano). When the curve folds
    # back in time, the engine selects the largest in-range real root.
    pa, pb, pc, pd = time, time-x1, time-x2, time-1
    divisor = -pa + 3*pb - 3*pc + pd
    if divisor == 0:
        raise ValueError('Creator Bezier has a degenerate cubic time polynomial')
    a = (3*pa - 6*pb + 3*pc) / divisor
    b = (-3*pa + 3*pb) / divisor
    c = pa / divisor
    p3 = (3*b - a*a) / 9
    q2 = (2*a*a*a - 9*a*b + 27*c) / 54
    discriminant = q2*q2 + p3*p3*p3
    def cbrt(value):
        return math.copysign(abs(value)**(1/3),value)
    if discriminant > 0:
        delta = math.sqrt(discriminant)
        return cbrt(-q2+delta) - cbrt(q2+delta) - a/3
    if discriminant == 0:
        cube = cbrt(-q2)
        roots = (2*cube-a/3, -cube-a/3)
    else:
        radius = math.sqrt(-p3*p3*p3)
        phi = math.acos(max(-1, min(1, -q2/radius)))
        roots = tuple(2*cbrt(radius)*math.cos((phi+i*math.tau)/3)-a/3 for i in range(3))
    return max((root for root in roots if 0 <= root <= 1), default=roots[-1])


def _source_progress(curve, time):
    """Cocos Creator 2.4.15 easing/Bezier semantics for normalized time."""
    if isinstance(curve,str) and curve in NAMED_EASING:return NAMED_EASING[curve](time)
    if isinstance(curve,list) and len(curve)==4:
        x1,y1,x2,y2=curve
        if 0<=x1<=x2<=1:
            lo,hi=0.0,1.0
            for _ in range(56):
                u=(lo+hi)/2
                inv=1-u
                x=3*inv*inv*u*x1+3*inv*u*u*x2+u*u*u
                if x<time:lo=u
                else:hi=u
            u=(lo+hi)/2
        else:
            u=_creator_bezier_parameter(x1,x2,time)
        inv=1-u
        return 3*inv*inv*u*y1+3*inv*u*u*y2+u*u*u
    raise ValueError('Unsupported easing/Bezier curve')


def _segment_source_value(curve,a,b,u,bounds):
    # DynamicAnimCurve returns the authored values at exact key times.
    value = a if u==0 else b if u==1 else a+(b-a)*_source_progress(curve,u)
    if not math.isfinite(value):
        raise ValueError('Creator curve has a non-finite sample')
    return max(0,min(255,value)) if bounds else value


def _linear_value(a,b,u):return a+(b-a)*u


def _piecewise_bezier_segment(curve,a,b,tolerance,start,end,bounds):
    """Sample the Creator root branch, including jumps at folds or authored keys."""
    x1,_,x2,_=curve
    cubic=1+3*(x1-x2)
    quadratic=3*(x2-2*x1)
    linear=3*x1
    extrema=[]
    discriminant=quadratic**2-3*cubic*linear
    if cubic and discriminant>0:
        for parameter in ((-quadratic-math.sqrt(discriminant))/(3*cubic),
                          (-quadratic+math.sqrt(discriminant))/(3*cubic)):
            if 0<parameter<1:
                time=((cubic*parameter+quadratic)*parameter+linear)*parameter
                if 0<time<1:extrema.append(time)

    span=end-start
    def evaluate(u):return _segment_source_value(curve,a,b,u,bounds)
    def neighbors(u):
        value=_float32_value(start+span*u)
        bits=struct.unpack('<I',struct.pack('<f',value))[0]
        for offset in (-1,0,1):
            if bits+offset<0:continue
            time=struct.unpack('<f',struct.pack('<I',bits+offset))[0]
            if _float32_value(start)<time<_float32_value(end) and start+span*1e-8<time<end:
                yield (time-start)/span
    knots={0.0,1.0}
    for u in (0.0,*extrema,1.0):
        candidates=list(neighbors(u))
        if u==0 and not candidates:
            candidates=[1e-8]
        if candidates and abs(evaluate(min([u,*candidates]))-evaluate(max([u,*candidates])))>tolerance/2:
            knots.update(candidates)
    knots=sorted(knots)
    points={u:evaluate(u) for u in knots}
    pending=list(zip(knots,knots[1:]))
    while pending:
        left,right=pending.pop()
        middle=(left+right)/2
        # The bracketing keys encode an engine discontinuity over adjacent
        # Unity float times. No native sample time lies between those keys.
        if right<=1e-8 or _float32_value(start+span*middle) in (
                _float32_value(start+span*left),_float32_value(start+span*right)):
            continue
        if all(abs(evaluate(left+(right-left)*q)-_linear_value(points[left],points[right],q))<=tolerance/2
               for q in (.25,.5,.75)):
            continue
        if len(points)>=MAX_APPROXIMATION_KEYS:
            raise ValueError('Approximation key budget exceeded')
        points[middle]=evaluate(middle)
        pending.extend(((left,middle),(middle,right)))

    ordered=sorted(points)
    error=0.0
    for i in range(1,APPROXIMATION_PROBE_INTERVALS):
        time=_float32_value(start+span*i/APPROXIMATION_PROBE_INTERVALS)
        if not start<time<end:continue
        u=(time-start)/span
        j=bisect_right(ordered,u)
        left,right=ordered[j-1:j+1]
        error=max(error,abs(evaluate(u)-_linear_value(points[left],points[right],(u-left)/(right-left))))
    if error>tolerance:
        raise ValueError('Creator Bezier exceeds the verified interpolation tolerance')
    return [dict(u=u,value=points[u]) for u in ordered[1:-1]],error,len(ordered)-1


def _adaptive_segment(curve,a,b,tolerance,bounds=False):
    """Linearize a bounded segment; return interior samples and measured error."""
    if curve in ('sineIn','sineOut','sineInOut'):
        # For sine easing, |f''| <= pi^2/2. The interpolation-error bound
        # |delta|*M*h^2/8 is conservative for each normalized subinterval.
        second_bound={'sineIn':math.pi**2/4,'sineOut':math.pi**2/4,'sineInOut':math.pi**2/2}[curve]
        steps=max(1,math.ceil(math.sqrt(abs(b-a)*second_bound/(8*tolerance))))
    else:
        steps=1
    while True:
        if steps>MAX_APPROXIMATION_KEYS:raise ValueError('Approximation key budget exceeded')
        worst=0.0
        for i in range(steps):
            u0=i/steps;u1=(i+1)/steps
            y0=_segment_source_value(curve,a,b,u0,bounds);y1=_segment_source_value(curve,a,b,u1,bounds)
            for q in (0.25,0.5,0.75):
                u=u0+(u1-u0)*q
                worst=max(worst,abs(_segment_source_value(curve,a,b,u,bounds)-_linear_value(y0,y1,q)))
        if worst>tolerance:
            steps*=2;continue
        # Independent dense readback guards the adaptive criterion and records
        # a repeatable error bound for the generated native linear keys.
        max_error=0.0
        for j in range(APPROXIMATION_PROBE_INTERVALS+1):
            u=j/APPROXIMATION_PROBE_INTERVALS
            scaled=u*steps;idx=min(steps-1,int(scaled));local=scaled-idx
            y0=_segment_source_value(curve,a,b,idx/steps,bounds)
            y1=_segment_source_value(curve,a,b,(idx+1)/steps,bounds)
            max_error=max(max_error,abs(_segment_source_value(curve,a,b,u,bounds)-_linear_value(y0,y1,local)))
        if max_error<=tolerance+1e-12:break
        steps*=2
    interior=[dict(u=i/steps,value=_segment_source_value(curve,a,b,i/steps,bounds)) for i in range(1,steps)]
    return interior,max_error,steps


def _expand_scalar_keys(frames,values,curve_modes,duration,prop,tloc,source_property):
    tolerance=CHANNEL_TOLERANCE[prop.split('.',1)[0] if '.' in prop else 'opacity']
    result=[];max_error=0.0;generated=0;approximated=[]
    for i,(frame,value) in enumerate(zip(frames,values)):
        result.append(dict(time=frame,value=value,interpolation='linear',sourceLocation=f'{tloc}/{i}'))
        if i+1>=len(frames):continue
        mode=curve_modes[i];next_time=frames[i+1];next_value=values[i+1]
        if mode in (None,'linear'):
            continue
        if mode=='constant':
            result[-1]['interpolation']='step';continue
        if source_property not in EASED_PROPERTIES:
            raise ValueError('Easing approximation is restricted to supported numeric channels')
        bounds=source_property in ('color','opacity')
        if isinstance(mode,list) and value!=next_value:
            interior,error,steps=_piecewise_bezier_segment(mode,value,next_value,tolerance,frame,next_time,bounds)
        else:
            interior,error,steps=_adaptive_segment(mode,value,next_value,tolerance,bounds)
        span=next_time-frame
        for point in interior:
            result.append(dict(time=frame+span*point['u'],value=point['value'],interpolation='linear',sourceLocation=f'{tloc}/{i}',generated=True))
        max_error=max(max_error,error);generated+=len(interior)
        approximated.append(dict(segment=i,mode=mode,keys=steps+1,maxAbsoluteProbeError=error))
    if not result:raise ValueError('No scalar keyframes')
    # Source scalar curves keep the first value during the leading interval.
    if result[0]['time']>0:result.insert(0,dict(result[0],time=0,generated=True))
    if result[-1]['time']<duration:result.append(dict(time=duration,value=result[-1]['value'],interpolation='linear',sourceLocation=tloc,generated=True))
    if len(result)>MAX_APPROXIMATION_KEYS+len(frames)+1+int(frames[0]>0):raise ValueError('Per-channel approximation key budget exceeded')
    return result,dict(method='adaptive-source-curve-to-linear',tolerance=tolerance,maxAbsoluteProbeError=max_error,
                       probeIntervals=APPROXIMATION_PROBE_INTERVALS,generatedKeyCount=generated,segments=approximated)


def finite(value,location):
    if type(value) not in (int,float) or not math.isfinite(value):fail('ANIMATION_INVALID_NUMBER',location,'Expected finite numeric value')
    return value


def active_keys(times, values, duration):
    keys = [dict(time=t, value=int(v), interpolation='step') for t,v in zip(times,values)]
    if keys:
        # Both Creator versions hold the nearest endpoint outside the keys.
        if keys[0]['time'] > 0:
            keys.insert(0, dict(keys[0], time=0, generated=True))
        if keys[-1]['time'] < duration:
            keys.append(dict(keys[-1], time=duration, generated=True))
    return keys


def _motion_path_value(raw,location):
    if isinstance(raw,dict) and raw.get('__value_type__') in (0,1):raw=raw.get('values')
    if not isinstance(raw,list) or len(raw) not in (2,3):fail('ANIMATION_VECTOR_UNSUPPORTED',location,'Expected 2D/3D vector')
    return [finite(v,location) for v in raw]


def _color_channels(raw, location):
    if isinstance(raw,dict) and raw.get('__value_type__')==4:
        channels=raw.get('values')
        if isinstance(channels,list) and len(channels)==1 and type(channels[0]) is int and 0<=channels[0]<=0xffffffff:
            raw=[(channels[0]>>shift)&255 for shift in (0,8,16,24)]
    elif isinstance(raw,dict) and raw.get('__type__')=='cc.Color':
        raw=[raw.get(channel,255) for channel in 'rgba']
    if not isinstance(raw,list) or len(raw)!=4 or any(type(v) is not int or not 0<=v<=255 for v in raw):
        fail('ANIMATION_COLOR_INVALID',location,'Expected a packed Creator Color or four byte channels')
    # CCNode.color warns on non-opaque input; RenderFlow._children supplies
    # alpha from node and parent opacity before submitting the renderer.
    return raw[:3]


def _motion_path_progress(curve,u):
    if curve in (None,'linear'):return u
    if isinstance(curve,list) and len(curve)==4 and curve[0]==curve[1] and curve[2]==curve[3]:return u
    return _source_progress(curve,u)


def _sample_motion_path(frames,rate,location):
    """Creator 2.4 sampleMotionPaths: position keys with motionPath become frame-grid keys."""
    for i,f in enumerate(frames):
        if not isinstance(f,dict):fail('ANIMATION_INVALID_KEY',f'{location}/{i}','Expected frame object')
        controls=f.get('motionPath')
        if controls in (None,[]):continue
        if not isinstance(controls,list) or any(not isinstance(c,list) or len(c)!=6 for c in controls):
            fail('ANIMATION_MOTION_PATH_INVALID',f'{location}/{i}/motionPath','Expected [x, y, inX, inY, outX, outY] control points')
        for c in controls:
            for v in c:finite(v,f'{location}/{i}/motionPath')
        if i+1<len(frames) and not (isinstance(f.get('curve'),(str,list)) or f.get('curve') is None):
            fail('ANIMATION_INTERPOLATION_UNSUPPORTED',f'{location}/{i}/curve','Expected a Cocos easing name or Bezier array')
    if len(frames)<2:return [{k:v for k,v in f.items() if k!='motionPath'} for f in frames]
    for i,f in enumerate(frames):finite(f.get('frame'),f'{location}/{i}/frame')
    try:
        sampled=sample_position_keys(frames,rate,lambda raw:_motion_path_value(raw,location),_motion_path_progress)
    except ValueError as e:
        fail('ANIMATION_INTERPOLATION_UNSUPPORTED',location,'Motion path easing: '+str(e))
    # Path samples are Vec2. When every authored key shares one depth, Creator
    # keeps that depth throughout, so the samples carry it explicitly.
    depths={tuple(_motion_path_value(f['value'],location)[2:]) for f in frames}
    if len(depths)==1 and next(iter(depths)):
        z=next(iter(depths))
        sampled=[dict(k,value=list(k['value'][:2])+list(z)) for k in sampled]
    return sampled


def normalize_clip(value,sid,location,*,creator24=True):
    gaps=[];tracks=[];events=[]
    def gap(code,loc,msg):gaps.append(diagnostic(code,loc,msg,sid))
    duration=finite(value.get('_duration',0),location+'/_duration');sample=finite(value.get('sample',60),location+'/sample')
    speed=finite(value.get('speed',1),location+'/speed');wrap=value.get('wrapMode',1)
    # Creator 2.4 defaults _duration to zero for clips that apply a single pose.
    timing=0<=duration<=600 and 0<sample<=240 and speed==1 and type(wrap) is int and wrap in (1,2)
    if not timing:gap('ANIMATION_TIMING_UNSUPPORTED',location,'Expected duration in 0..600s, sample in (0, 240], speed=1 and explicit/default Normal or Loop')
    last_allowed_time = duration + 1e-9 if duration > 0 else duration
    known={'__type__','_name','_objFlags','_duration','sample','speed','wrapMode','curveData','events','_native'}
    for key in value.keys()-known:gap('ANIMATION_FIELD_UNSUPPORTED',location+'/'+key,'Unknown clip field')
    curve=value.get('curveData',{})
    if not isinstance(curve,dict):fail('ANIMATION_INVALID_CURVES',location,'Expected curveData object')
    sections=[('',curve,location+'/curveData')]
    paths=curve.get('paths',{})
    if not isinstance(paths,dict) or len(paths)>128:fail('ANIMATION_TRACK_BUDGET',location,'Invalid or excessive paths')
    sections += [(path,body,location+'/curveData/paths/'+path) for path,body in paths.items()]
    for path,body,loc in sections:
        if not isinstance(path,str) or (path and any(p in ('','..','.') for p in path.split('/'))) or not isinstance(body,dict):
            gap('ANIMATION_PATH_UNSUPPORTED',loc,'Expected canonical node path');continue
        for key in body.keys()-({'props','comps','paths'} if path=='' else {'props','comps'}):
            gap('ANIMATION_CURVE_GROUP_UNSUPPORTED',loc+'/'+key,'Unknown curve group')
        if body.get('comps'):gap('ANIMATION_COMPONENT_CURVES_UNSUPPORTED',loc+'/comps','Component curves need a separate reviewed mapping')
        props=body.get('props',{})
        if not isinstance(props,dict):fail('ANIMATION_INVALID_CURVES',loc,'Expected props object')
        for prop,frames in props.items():
            tloc=loc+'/props/'+prop
            if not isinstance(frames,list) or len(frames)>8192:fail('ANIMATION_KEY_BUDGET',tloc,'Invalid/excessive key list')
            if not frames:continue
            channels={'x':['position.x'],'y':['position.y'],'z':['position.z'],
                      'scaleX':['scale.x'],'scaleY':['scale.y'],'scaleZ':['scale.z'],
                      'angle':['rotation.z'],'rotation':['rotation.z'],
                      'opacity':['opacity'],'active':['active']}.get(prop)
            if creator24:
                channels={'color':['color.'+axis for axis in 'rgb'],
                          'width':['size.x'],'height':['size.y']}.get(prop,channels)
            if prop not in ('position','scale') and channels is None:
                gap('ANIMATION_PROPERTY_UNSUPPORTED',tloc,'Unsupported property '+prop);continue
            try:
                if prop=='position' and any(isinstance(f,dict) and f.get('motionPath') for f in frames):
                    frames=_sample_motion_path(frames,sample,tloc)
                keys=[];dimensions=set();last=-1
                for i,f in enumerate(frames):
                    kloc=tloc+'/'+str(i)
                    if not isinstance(f,dict):fail('ANIMATION_INVALID_KEY',kloc,'Expected frame object')
                    unknown=f.keys()-{'frame','value','curve'}-({'motionPath'} if f.get('motionPath') in (None,[]) else set())
                    if unknown:fail('ANIMATION_KEY_FIELD_UNSUPPORTED',kloc,'Unknown key fields: '+','.join(sorted(unknown)))
                    time=finite(f.get('frame'),kloc+'/frame')
                    if time<=last or time<0 or time>last_allowed_time:fail('ANIMATION_TIME_ORDER',kloc,'Times must strictly increase within duration')
                    last=time;mode=f.get('curve')
                    raw=f.get('value')
                    if prop=='active':
                        if type(raw) is not bool:fail('ANIMATION_INVALID_BOOLEAN',kloc+'/value','Node active requires a Boolean')
                        keys.append(dict(time=time,value=raw))
                        continue
                    if mode is not None and not (isinstance(mode,str) or isinstance(mode,list)):
                        fail('ANIMATION_INTERPOLATION_UNSUPPORTED',kloc+'/curve','Expected a Cocos easing name or four-control Bezier array')
                    if isinstance(mode,list) and (len(mode)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in mode)):
                        fail('ANIMATION_BEZIER_INVALID',kloc+'/curve','Expected four finite [x1,y1,x2,y2] control values')
                    if isinstance(mode,list) and mode[0]==mode[1] and mode[2]==mode[3]:mode='linear'
                    if isinstance(mode,str) and mode not in ('linear','constant') and mode not in SUPPORTED_EASING:
                        fail('ANIMATION_INTERPOLATION_UNSUPPORTED',kloc+'/curve','Unsupported Cocos easing '+mode)
                    if prop in ('position','scale'):
                        vals=_motion_path_value(raw,kloc+'/value')
                    elif prop=='color':
                        vals=_color_channels(raw,kloc+'/value')
                    else:vals=[-finite(raw,kloc+'/value') if prop=='rotation' else finite(raw,kloc+'/value')]
                    dimensions.add(len(vals))
                    if prop=='opacity' and not 0<=vals[0]<=255:fail('ANIMATION_OPACITY_BOUNDS',kloc,'Opacity must be 0..255')
                    keys.append(dict(time=time,values=vals,curve=mode,sourceLocation=kloc))
                if prop=='active':
                    scalar=active_keys([k['time'] for k in keys],[k['value'] for k in keys],duration)
                    for k in scalar:k['sourceLocation']=tloc
                    tracks.append(dict(sourceId=sid+'@'+path+'/active',nodePath=path,property='active',keys=scalar,sourceLocation=tloc))
                    continue
                # DynamicAnimCurve delegates to the left key's Vec2/Vec3.lerp.
                # Both interpolate XY. Missing Z can yield NaN or retain the
                # cached vector/node state, depending on type and sample order.
                mixed=len(dimensions)>1
                names=[prop+'.'+axis for axis in 'xyz'[:min(dimensions)]] if prop in ('position','scale') else channels
                for axis,name in enumerate(names):
                    try:
                        scalar,approximation=_expand_scalar_keys([k['time'] for k in keys],[k['values'][axis] for k in keys],[k['curve'] for k in keys],duration,name,tloc,prop)
                    except (ValueError,ArithmeticError) as e:
                        code='ANIMATION_APPROXIMATION_BUDGET' if 'budget' in str(e).lower() else 'ANIMATION_APPROXIMATION_UNVERIFIED'
                        gap(code,tloc,str(e));continue
                    track=dict(sourceId=sid+'@'+path+'/'+name,nodePath=path,property=name,keys=scalar,sourceLocation=tloc)
                    if mixed:track['mixedVector']=True
                    if approximation['segments']:track['curveApproximation']=approximation
                    tracks.append(track)
            except ParseError as e:gap(e.code,e.location,e.message)
    if len(tracks)>256:fail('ANIMATION_TRACK_BUDGET',location,'Too many scalar channels')
    raw_events=value.get('events',[])
    if not isinstance(raw_events,list) or len(raw_events)>1024:fail('ANIMATION_EVENT_BUDGET',location,'Invalid/excessive events')
    for i,e in enumerate(raw_events):
        eloc=location+'/events/'+str(i)
        if not isinstance(e,dict) or not isinstance(e.get('func'),str) or not isinstance(e.get('params',[]),list):
            gap('ANIMATION_EVENT_UNSUPPORTED',eloc,'Expected frame, function name and JSON params');continue
        time=finite(e.get('frame'),eloc+'/frame')
        if time<0 or time>duration:gap('ANIMATION_EVENT_TIME_INVALID',eloc,'Event outside duration');continue
        events.append(dict(time=time,function=e['func'],parameters=e.get('params',[]),sourceLocation=eloc,binding='manual-only',executed=False))
        gap('ANIMATION_EVENT_BINDING_REQUIRED',eloc,'Event is a source contract only; no native callback generated')
    return dict(sourceId=sid,name=value.get('_name','Animation'),duration=duration,sample=sample,wrap='loop' if wrap==2 else 'normal',
                timingSupported=timing,tracks=tracks,events=events,sourceLocation=location,partial=bool(gaps)),gaps


def sample(keys,time):
    """Offline QA reference for finite scalar tracks; never emitted to a Player."""
    if time<=keys[0]['time']:return keys[0]['value']
    for a,b in zip(keys,keys[1:]):
        if time<b['time']:
            return a['value'] if a['interpolation']=='step' else a['value']+(b['value']-a['value'])*(time-a['time'])/(b['time']-a['time'])
    return keys[-1]['value']


def _float32_value(value):
    """Return the exact value stored by Creator's Float32Array curve data."""
    try:return struct.unpack('<f',struct.pack('<f',value))[0]
    except (OverflowError,struct.error):return math.inf if value>0 else -math.inf


def _float32_ulp(value):
    """Return the positive Float32 spacing at value's magnitude."""
    rounded=abs(_float32_value(value))
    if not math.isfinite(rounded):return 0.0
    bits=struct.unpack('<I',struct.pack('<f',rounded))[0]
    if bits>=0x7f7fffff:return 0.0
    following=struct.unpack('<f',struct.pack('<I',bits+1))[0]
    return following-rounded


def _native_probe_float32_bound(track,probe):
    """Bound probe drift from Float32 storage and native curve evaluation.

    Creator stores RealCurve key times and values in Float32Arrays. Probe input
    and evaluated values can also cross a Float32 boundary in the native curve
    path. Re-sampling the quantized local segment for both double and Float32
    probe/output forms bounds endpoint value rounding, local-slope time error,
    and output rounding without a global epsilon. Unity's linear tangent mode
    evaluates a tangent-defined curve; its native Float32 Hermite arithmetic
    adds a few local ULPs beyond the quantized linear reference. The four-ULP
    allowance is measured at this probe's adjacent key/value scale, not clip
    or channel scale. This applies only to probe values; native key arrays,
    bindings and interpolation modes remain independently checked.
    """
    keys=track.get('keys',[]);time=probe.get('time')
    if len(keys)<2 or type(time) not in (int,float) or not math.isfinite(time):return 0.0
    rounded=[]
    for key in keys:
        kt=key.get('time');kv=key.get('value')
        if type(kt) not in (int,float) or type(kv) not in (int,float):return 0.0
        rt,rv=_float32_value(kt),_float32_value(kv)
        if not math.isfinite(rt) or not math.isfinite(rv):return 0.0
        rounded.append(dict(time=rt,value=rv,interpolation=key.get('interpolation')))
    if any(a['time']>=b['time'] for a,b in zip(rounded,rounded[1:])):return 0.0
    expected=probe.get('value')
    if type(expected) not in (int,float) or not math.isfinite(expected):return 0.0
    candidates=[]
    for query_time in {time,_float32_value(time)}:
        if not math.isfinite(query_time):return 0.0
        value=sample(rounded,query_time)
        if not math.isfinite(value):return 0.0
        candidates.extend((value,_float32_value(value)))
    candidates=[value for value in candidates if math.isfinite(value)]
    if not candidates:return 0.0
    # Double arithmetic contributes only a tiny relative allowance; native
    # interpolation arithmetic is bounded separately at local Float32 scale.
    arithmetic=16*sys.float_info.epsilon*max(1.0,abs(expected),*(abs(x) for x in candidates))
    query=_float32_value(time)
    nearby=[abs(expected),*(abs(value) for value in candidates)]
    for left,right in zip(rounded,rounded[1:]):
        if left['time']<=query<=right['time']:
            nearby.extend((abs(left['value']),abs(right['value'])))
            break
    local_ulp=max((_float32_ulp(value) for value in nearby),default=0.0)
    return max(abs(value-expected) for value in candidates)+arithmetic+4*local_ulp


def unity_native_channel(prop):
    """Unity (component, property) of one source scalar channel."""
    if prop=='opacity':return 'CanvasGroup','m_Alpha'
    if prop=='active':return 'GameObject','m_IsActive'
    if prop=='rotation.z':return 'Transform','localEulerAnglesRaw.z'
    if prop in ('position.x','position.y'):return 'RectTransform','m_AnchoredPosition.'+prop[-1]
    if prop=='position.z':return 'RectTransform','m_LocalPosition.z'
    if prop.startswith('size.'):return 'RectTransform','m_SizeDelta.'+prop[-1]
    if prop.startswith('scale.'):return 'Transform','m_LocalScale.'+prop[-1]
    raise ValueError('Animation property requires a resolved native component: '+prop)


def position_axis_owner(components,node,axis):
    """Return (reason Creator overrides this axis every frame or None, aligned).

    Creator 2.4 re-aligns a Widget with alignMode ALWAYS on its flagged axes,
    and a parent Layout re-lays out on every child POSITION_CHANGED along its
    layout axes. Other Widget modes align once (or on resize) and the clip
    wins afterwards; such nodes are ``aligned`` and keep their curve.
    """
    aligned=False
    for c in components:
        if not c.get('enabled',True):continue
        if c.get('type')=='cc.Widget' and c.get('node')==node['sourceId'] and c.get('flags'):
            if c.get('alignMode',1)==2 and c['flags']&WIDGET_AXIS_FLAGS[axis]:
                return 'Widget with alignMode ALWAYS re-aligns this axis every frame',True
            aligned=True
        if c.get('type')=='cc.Layout' and c.get('node')==node.get('parent'):
            owned=LAYOUT_AXES.get(c.get('layoutType',0),'')
            if owned and c.get('alignCross'):owned='xy'
            if axis in owned:
                return 'Parent Layout repositions this axis on every child position change',True
            aligned=True
    return None,aligned


def bind_unity_position_vectors(tracks):
    axes_by_path = {}
    for track in tracks:
        prop = track['property']
        if prop.startswith('position.'):
            axes_by_path.setdefault(track['path'], set()).add(prop[-1])
    for track in tracks:
        prop = track['property']
        if prop.startswith('position.') and axes_by_path[track['path']] == {'x', 'y', 'z'}:
            track.pop('anchorOffset', None)
            # Creator keys are relative to the parent pivot. AnchoredPosition keys
            # add Unity's anchor offset. Unity samples LocalPosition as a whole vector.
            track.update(nativeType='Transform', nativeProperty='m_LocalPosition.' + prop[-1])


def _path_segments(path):
    return isinstance(path,str) and (not path or all(p not in ('','..','.') for p in path.split('/')))


def _find_animation_node(nodes, root, path):
    current=root
    for part in path.split('/') if path else ():
        matches=[nodes[k] for k in current['children'] if k in nodes and nodes[k]['name']==part]
        if len(matches)!=1:
            return None, 'ambiguous' if matches else 'missing'
        current=matches[0]
    return current, None


def _binding_roots(rows, clips, nodes):
    bindings={}
    if not isinstance(rows,list):
        fail('ANIMATION_RUNTIME_BINDING_INVALID','$','Expected animationBindings array')
    for row in rows:
        if not isinstance(row,dict):
            fail('ANIMATION_RUNTIME_BINDING_INVALID','$','Expected animationBindings entry')
        clip,root=row.get('clip'),row.get('root')
        clones=row.get('clones',{})
        if (not isinstance(clip,str) or clip not in clips or not isinstance(root,str) or root not in nodes
                or not isinstance(clones,dict) or (clip,root) in bindings):
            fail('ANIMATION_RUNTIME_BINDING_INVALID','$','Expected unique known clip/root and clones mapping')
        for path,template in clones.items():
            if (not _path_segments(path) or not path or not _path_segments(template) or not template
                    or path.rpartition('/')[0]!=template.rpartition('/')[0]
                    or _find_animation_node(nodes,nodes[root],path)[1]!='missing'
                    or _find_animation_node(nodes,nodes[root],template)[1] is not None):
                fail('ANIMATION_RUNTIME_BINDING_INVALID',str(path),'Expected a missing clone path and unique sibling template')
        bindings[clip,root]=clones
    return bindings


def _clone_template_path(path, clones):
    prefix=path
    while prefix:
        if prefix in clones:return clones[prefix]+path[len(prefix):]
        prefix=prefix.rpartition('/')[0]
    return None


def _make_native_keys(track):
    scale=track['valueScale']
    track['keys']=[dict(key,value=key['value']*scale) for key in track['keys']]
    keys=track['keys']
    times=sorted({k['time'] for k in keys}|{(a['time']+b['time'])/2 for a,b in zip(keys,keys[1:])})
    track['probes']=[dict(time=time,value=sample(keys,time)) for time in times]


def _unity_channels(track, node, components):
    prop=track['property']
    if prop.startswith('color.'):
        graphic_fields={'cc.Sprite':('Image','m_Color'),
                        'cc.Label':('TextMeshProUGUI','m_fontColor'),
                        'cc.RichText':('TextMeshProUGUI','m_fontColor')}
        renderers=[graphic_fields[c['type']] for c in components
                   if c.get('convertible',True) and c['type'] in graphic_fields]
        if len(renderers)==1:
            native_type,field=renderers[0]
            return native_type,field+'.'+prop[-1],1/255
        return None
    if node is None and prop.startswith('size.'):
        return None
    return (*unity_native_channel(prop),1/255 if prop=='opacity' else 1)


def _unity_position_tracks(tracks, nodes, gap, ignored):
    by_path=defaultdict(list)
    for track in tracks:
        if track['property'].startswith('position.'):
            by_path[track['path']].append(track)
    discarded=set()
    for positions in by_path.values():
        depth=next((t for t in positions if t['property']=='position.z'),None)
        if depth is None:continue
        node=nodes.get(depth['node'])
        if node is not None and not node.get('sourceIs3D') and all(
                k['value']==node.get('position',(0,0,0))[2] for k in depth['keys']):
            discarded.add(depth['sourceId'])
            ignored.append(dict(path=depth['path'],property=depth['property'],reason='unchanged-2d-depth'))
        elif len(positions)!=3:
            # Unity coalesces LocalPosition into a vector in the saved clip.
            # A sparse Z curve can therefore drive unauthored X/Y as well.
            discarded.add(depth['sourceId'])
            gap('ANIMATION_SPARSE_POSITION_DEPTH_UNSUPPORTED',depth['sourceLocation'],
                'LocalPosition.z requires authored X and Y unless depth is unchanged')
    tracks=[track for track in tracks if track['sourceId'] not in discarded]
    bind_unity_position_vectors(tracks)
    return tracks


def plan_clips(ir,namespace,profile,selection=None,naming=None,*,runtime_bindings=None,native_components=None):
    clips=ir.get('animationClips',[])
    if ('animationSchemaVersion' in ir or clips) and ir.get('animationSchemaVersion')!=SCHEMA:fail('UNSUPPORTED_ANIMATION_IR','$','Expected animation schema 1')
    known={c['sourceId'] for c in clips};selection=set(selection or known)
    if selection-known:fail('UNKNOWN_ANIMATION_SELECTION','$',str(sorted(selection-known)))
    unity=profile.startswith('unity-')
    nodes={n['sourceId']:n for n in ir['nodes']};out=[];gaps=[]
    bindings=_binding_roots(runtime_bindings if runtime_bindings is not None else [],known,nodes)
    explicit_roots=defaultdict(list)
    for clip_id,root_id in bindings:explicit_roots[clip_id].append(root_id)
    owners_by_clip=defaultdict(list)
    source_components_by_node=defaultdict(list)
    for c in ir['components']:
        source_components_by_node[c.get('node')].append(c)
        if c['type']=='cc.Animation' and c.get('node') in nodes:
            for clip_id in dict.fromkeys([*c.get('clips',[]),c.get('defaultClip')]):
                if clip_id in known:owners_by_clip[clip_id].append((c['sourceId'],c['node']))
    native_components_by_node=source_components_by_node
    if native_components is not None:
        native_components_by_node=defaultdict(list)
        for component in native_components:
            native_components_by_node[component.get('node')].append(component)
    def owner_name(owner,root):
        # A clip shared by many owners is qualified by owner prefab and node before any hash (PROJECT-SPEC 5.4).
        page=(ir.get('sourceNames',{}).get(owner['node'].split('#',1)[0],{}).get('logicalPath') or '').rsplit('/',1)[-1]
        return (page+'_' if page else '')+str(root['name'])
    for clip in clips:
        clip_id=clip['sourceId']
        if clip_id not in selection:continue
        def gap(code, location, message):gaps.append(diagnostic(code,location,message,clip_id))
        owners=list(owners_by_clip[clip_id])
        owned_roots={root_id for _,root_id in owners}
        owners.extend((None,r) for r in explicit_roots[clip_id] if r not in owned_roots)
        if not owners:
            gap('ANIMATION_OWNER_MISSING',clip['sourceLocation'],'No source Animation component or reviewed playback root')
            if unity:owners=[(None,None)]
        for owner_id,root_id in owners:
            root=nodes.get(root_id);tracks=[];ignored=[];mixed_depth=set()
            gap_start=len(gaps)
            clones=bindings.get((clip_id,root_id),{})
            resolved={}
            for track in clip['tracks']:
                path=track['nodePath']
                if path not in resolved:
                    current,reason=_find_animation_node(nodes,root,path) if root is not None else (None,None)
                    template=_clone_template_path(path,clones) if reason=='missing' else None
                    if template:current,reason=_find_animation_node(nodes,root,template)
                    resolved[path]=current,reason,template
                current,reason,template=resolved[path]
                if reason:
                    code='ANIMATION_TARGET_AMBIGUOUS' if reason=='ambiguous' else 'ANIMATION_SOURCE_PATH_UNBOUND'
                    gap(code,track['sourceLocation'],'Source hierarchy has no unique node at '+path);continue
                if current and any('/' in n['name'] for n in [root,current]):
                    gap('ANIMATION_TARGET_PATH_UNSUPPORTED',track['sourceLocation'],'Node names contain hierarchy separator');continue
                prop=track['property'];aligned=False
                if current and prop in ('position.x','position.y'):
                    layout_components=(source_components_by_node[current['sourceId']]
                                       +source_components_by_node[current.get('parent')])
                    overridden,aligned=position_axis_owner(layout_components,current,prop[-1])
                    if overridden:
                        gap('ANIMATION_LAYOUT_CONFLICT',track['sourceLocation'],overridden);continue
                if current and prop=='rotation.z' and any(abs(v)>1e-6 for v in (current.get('rotation') or [0,0,0,1])[:2]):
                    gap('ANIMATION_ROTATION_AXIS_UNSUPPORTED',track['sourceLocation'],'Z rotation curve on a node rotated about X or Y');continue
                if track.get('mixedVector') and track['sourceLocation'] not in mixed_depth:
                    mixed_depth.add(track['sourceLocation'])
                    if current and not current.get('sourceIs3D') and unity:
                        ignored.append(dict(path=path,property=prop.split('.')[0]+'.z',reason='creator-2d-matrix-ignores-depth'))
                    else:
                        gap('ANIMATION_MIXED_VECTOR_DEPTH_UNSUPPORTED',track['sourceLocation'],
                            'XY is finite; mutable Vec2/Vec3 depth cannot be lowered to a deterministic scalar curve')
                t=dict(track,node=current['sourceId'] if current else None,path=path)
                if template:t['templatePath']=template
                if unity:
                    native=_unity_channels(t,current,native_components_by_node[t['node']])
                    if native is None:
                        gap('ANIMATION_NATIVE_TARGET_UNVERIFIED',track['sourceLocation'],
                            'No supported graphic or RectTransform size binding at '+path);continue
                    t['nativeType'],t['nativeProperty'],t['valueScale']=native
                    # Widget/Layout placement moves Unity anchors away from the
                    # parent pivot; the importer measures that constant offset.
                    if aligned or (template and prop in ('position.x','position.y')):t['anchorOffset']=True
                    if prop.startswith('size.'):t['sizeOffset']=True
                else:
                    if prop.startswith(('color.','size.')):
                        gap('ANIMATION_PROPERTY_UNSUPPORTED',track['sourceLocation'],'Unsupported property for this target: '+prop);continue
                    t.update(valueScale=1,nativeType='UIOpacity' if prop=='opacity' else 'Node',nativeProperty=prop)
                _make_native_keys(t)
                tracks.append(t)
            counts=defaultdict(int)
            for t in tracks:counts[t['path'],t['property']]+=1
            if any(n>1 for n in counts.values()):
                gap('ANIMATION_CHANNEL_COLLISION',clip['sourceLocation'],'Overlapping source properties target the same native channel')
                tracks=[t for t in tracks if counts[t['path'],t['property']]==1]
            if unity:tracks=_unity_position_tracks(tracks,nodes,gap,ignored)
            asset_only=owner_id is None
            identity=owner_id or ('source-asset:'+root_id if root_id else 'source-asset')
            out.append(dict(id=clip_id+'@'+identity,sourceClipId=clip_id,name=clip['name'],root=root_id,
                duration=clip['duration'],sample=clip['sample'],wrap=clip['wrap'],tracks=tracks,
                convertible=bool(tracks) and clip['timingSupported'],partial=clip['partial'] or len(gaps)!=gap_start or root is None,
                events=clip['events'],path=None,autoPlay=False,assetOnly=asset_only,ignoredTracks=ignored,
                owner=owner_name({'node':root_id},root) if root else 'SourceAsset'))
    if naming is None:
        from ..layout import LayoutPlanner
        naming=LayoutPlanner('unity' if profile.startswith('unity-') else 'creator',ir.get('sourceNames'))
    def meta(item):
        source=item['id'].split('@',1)[0]
        value=dict(ir.get('sourceNames',{}).get(source,{}));value['sourceId']=source
        if not value.get('sourceName'):value['sourceName']=item['name']
        return value
    # One clip per (clip, owner); a shared clip name is qualified by its owner node before any hash.
    naming.reserve([(item['id'],'animation','.anim','',meta(item),item.pop('owner')) for item in out])
    for item in out:item['path']=naming.path(item['id'],'animation','.anim',metadata=meta(item))
    return out,gaps


def module_report(animations):
    approximations=[t.get('curveApproximation',{}) for a in animations for t in a.get('tracks',[]) if t.get('curveApproximation')]
    return dict(schemaVersion=SCHEMA,module='finite-ui-animation',nativeValidation='not_run',callbacksGenerated=False,
        approximationPolicy=dict(channels=CHANNEL_TOLERANCE,maxKeysPerSegment=MAX_APPROXIMATION_KEYS,
            probeIntervals=APPROXIMATION_PROBE_INTERVALS,supportedEasing=sorted(SUPPORTED_EASING),
            bezierControlOrder='[x1,y1,x2,y2]',bezierTimeControls='Creator 2.4 Cardano root selection'),
        approximationSummary=dict(tracks=len(approximations),generatedKeys=sum(a.get('generatedKeyCount',0) for a in approximations),
            maximumObservedError=max([a.get('maxAbsoluteProbeError',0) for a in approximations] or [0])),
        runtimeBindings=[dict(clip=a['id'],root=a['root'],path=t['path'],templatePath=t['templatePath'],templateNode=t['node'],
                              nativeType=t['nativeType'],nativeProperty=t['nativeProperty'])
                         for a in animations for t in a.get('tracks',[]) if t.get('templatePath')],
        clips=animations,allowedPaths=['Assets/Manual/','assets/manual/'],requirements=['Bind playback explicitly in native code','Review unsupported source channels','Wire events only after business implementation'])


def handoff_task(animations,diagnostics):
    return dict(taskId='finite-ui-animation',module='finite-ui-animation',moduleName='Finite UI animation',rootCause='animation-module',
        sourceRefs=([a['id'] for a in animations] or sorted({d['sourceId'] for d in diagnostics if d['code'].startswith('ANIMATION_') and d.get('sourceId')})),
        generatedTargets=[a['path'] for a in animations],allowedPaths=['Assets/Manual/','assets/manual/'],
        gaps=[d for d in diagnostics if d['code'].startswith('ANIMATION_')],verificationScope=['Native clip re-load, bindings, keys and midpoint probes','Unsupported channels and explicit playback/event wiring'])


# Cubic easings end in steps a few microseconds long. The Editor stores times as 32-bit floats, so between two such keys
# it can read any value between theirs; no frame falls in there. The keys themselves are compared exactly.
INSTANT=1e-4


def _between_instant_keys(keys,time,value):
    for before,after in zip(keys,keys[1:]):
        if before['time']<=time<=after['time'] and after['time']-before['time']<INSTANT:
            low,high=sorted((before['value'],after['value']))
            return low-1e-4<=value<=high+1e-4
    return False


def verify_native(specs,actual,native_files):
    gaps=[];actual=actual or [];by_id={a['id']:a for a in actual};expected={a['id']:a for a in specs if a['convertible']}
    def near(a,b):return type(a) in (int,float) and math.isfinite(a) and abs(a-b)<1e-4
    def numbers_equal(a,b):return isinstance(a,list) and len(a)==len(b) and all(near(x,y) for x,y in zip(a,b))
    if set(by_id)!=set(expected) or len(by_id)!=len(actual):
        gaps.append(diagnostic('ANIMATION_READBACK_MISMATCH','animations','Native clip identity set differs'))
    for sid,spec in expected.items():
        a=by_id.get(sid,{})
        good=a.get('path')==spec['path'] and spec['path'] in native_files and bool(a.get('guid') or a.get('uuid'))
        good=good and near(a.get('duration'),spec['duration']) and a.get('wrap')==spec['wrap'] and a.get('eventCount')==0 and a.get('curveCount')==len(spec['tracks'])
        tracks={(t['path'],t['nativeType'],t['nativeProperty']):t for t in spec['tracks']}
        observed={(t.get('path'),t.get('nativeType'),t.get('property')):t for t in a.get('tracks',[])}
        good=good and set(tracks)==set(observed) and len(observed)==len(a.get('tracks',[]))
        for key,t in tracks.items():
            n=observed.get(key,{})
            # Geometry offsets are measured on the imported node or template.
            offset=n.get('offset',0)
            if type(offset) not in (int,float) or not math.isfinite(offset) or (not (t.get('anchorOffset') or t.get('sizeOffset')) and offset!=0):
                good=False;offset=0
            if offset:t=dict(t,keys=[dict(k,value=k['value']+offset) for k in t['keys']],probes=[dict(p,value=p['value']+offset) for p in t['probes']])
            good=good and numbers_equal(n.get('times'),[k['time'] for k in t['keys']]) and numbers_equal(n.get('values'),[k['value'] for k in t['keys']])
            good=good and n.get('interpolations')==[k['interpolation'] for k in t['keys']]
            good=good and numbers_equal(n.get('probeTimes'),[p['time'] for p in t['probes']])
            actual_probes=n.get('probeValues')
            expected_probes=t['probes']
            good=good and isinstance(actual_probes,list) and len(actual_probes)==len(expected_probes) and all(
                type(actual) in (int,float) and math.isfinite(actual)
                and (abs(actual-probe['value'])<=max(_native_probe_float32_bound(t,probe),abs(probe['value'])*2**-23) or _between_instant_keys(t['keys'],probe['time'],actual))
                for probe,actual in zip(expected_probes,actual_probes))
        if not good:gaps.append(diagnostic('ANIMATION_READBACK_MISMATCH',spec['path'],'Saved binding/time/value/interpolation/probes/events differ',sid))
    return gaps
