"""Compile a shared Unity service or source-backed API batch into the package's JS value runtime."""
from pathlib import Path
from tempfile import TemporaryDirectory

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.code.js.code_draft_render import full_factory_budget

VIEW_ID = 'grea/creator-viewport'
VIEW_METHODS = ('setDesignResolutionSize', 'setRealPixelResolution', 'getDesignResolutionSize',
                'getResolutionPolicy', 'setResolutionPolicy', 'getFrameSize', 'getCanvasSize',
                'getViewportRect', 'getVisibleSize', 'getVisibleSizeInPixel', 'getVisibleOrigin',
                'getVisibleOriginInPixel', 'getScaleX', 'getScaleY', 'getDevicePixelRatio', 'setResizeCallback')
VIEW_PATHS = {'cc.view.' + key for key in VIEW_METHODS} | {'cc.winSize', 'cc.visibleRect', 'cc.ResolutionPolicy', 'cc.ContentStrategy',
    *('cc.ResolutionPolicy.prototype.'+key for key in ('setContainerStrategy','setContentStrategy','preApply','apply','postApply','canvasSize')),
    'cc.ContentStrategy.prototype.apply'}


def compile_unit(raw, name, host, subdir):
    with TemporaryDirectory(prefix='grea-creator-service-') as temp:
        path = Path(temp).resolve() / 'service.js'
        path.write_bytes(raw)
        with full_factory_budget():
            draft = prepare(path, host_profile='cocos-2.4-registration', shared_runtime=host)
    profile = draft['report']['hostProfile']
    factory, = profile['rootFactories']
    if factory['packageId'] != name:
        raise ValueError('Creator runtime module identity differs')
    base = draft['report']['draftRoot'] + '/'
    result = {'Assets/Game/Scripts/SourcePackage/Engine/' + subdir + '/' + key[len(base):]: body
              for key, body in draft['files'].items() if key.startswith(base) and key.endswith('.cs') and not key.startswith(base+'Support/')}
    if not result or any(b'#error ' in body for body in result.values()):
        raise ValueError('Creator runtime module contains an uncompiled function')
    import json
    register = '            V.DefineModule(' + json.dumps(name) + ', (object)' + profile['namespace'] + '.' + factory['targetClass'] + '.Create());'
    return result, register


def viewport(host):
    path = Path(__file__).parents[1] / 'targets/CreatorViewport.js'
    return compile_unit(path.read_bytes(), VIEW_ID, host, 'Viewport')


def launch_document(rows):
    paths = {r.get('localPath') for r in rows}
    return next((name for name in ('index.html', 'game.js') if name in paths), 'about:blank')
