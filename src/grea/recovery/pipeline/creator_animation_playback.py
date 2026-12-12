"""Install source Animation and AnimationState playback for the two Creator LTS families."""
from pathlib import Path

from .creator_runtime_module import compile_unit

TARGETS = Path(__file__).parents[1]/'targets'
COMMON = ('defaultClip','playOnLoad','play','stop','pause','resume','addClip','removeClip','on','once','off','targetOff','hasEventListener')
VERSION = {'24': ('_init','currentClip','getClips','playAdditive','setCurrentTime','getAnimationState','hasAnimationState','sample'),
           '38': ('clips','crossFade','getState','createState','removeState')}
STATE = ('play','pause','resume','stop','step','setTime','sample','update','on','once','off','emit',
         'wrapMode','repeatCount','ratio','delay','speed','time','duration','name','clip','curveLoaded','isPlaying','isPaused')
STATE_VERSION = {'24': ('getWrappedInfo',), '38': ('length','current','isMotionless','playbackRange','weight')}


def bindings(baseline):
    paths = {'cc.Animation.prototype.'+key for key in (*COMMON,*VERSION[baseline])}
    paths.update('cc.AnimationState.prototype.'+key for key in (*STATE,*STATE_VERSION[baseline]))
    paths.update('cc.Animation.EventType.'+key for key in ('PLAY','STOP','PAUSE','RESUME','LASTFRAME','FINISHED'))
    return paths | {'cc.AnimationState','cc.AnimationClip.WrapMode'}


def install(baseline, host):
    files, calls = {}, []
    for name, module in [('CreatorAnimationPlayback.js','grea/creator-animation'),
                         ('Creator'+baseline+'Animation.js','grea/creator'+baseline+'/animation')]:
        output, call = compile_unit((TARGETS/name).read_bytes(),module,host,'Animation/'+Path(name).stem)
        files.update(output)
        calls.append(call)
    size = len(files)
    files['Assets/Game/Editor/Conversion/CreatorAnimationImporter.cs'] = (TARGETS/'CreatorAnimationImporter.cs').read_bytes()
    return files, '\n'.join(calls), dict(baseline=baseline,compiledSources=size,provider='Unity AnimationClip')
