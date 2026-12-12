"""Framework adaptation packages: source classes shaped like the framework WindowNavigator (F4 W3)."""
from grea.recovery.code.js import framework_work

NAVIGATOR = ['RegistView', 'UnRegistView', 'AddView', 'ShowView', 'HideView', 'HideAllView', 'GetViewData', 'IsOpen', 'IsActive']


def owner(name, converted, host, sha='ab' * 32):
    return dict(className=name, script=name, kind='record', sourceSha256=sha,
                methods=[dict(name=n, kind='method') for n in converted],
                hostMethods=[dict(name=n, kind='method', start=100 + i, unresolved='x') for i, n in enumerate(host)])


def test_a_class_covering_the_navigator_becomes_a_package_with_its_matches_and_calls():
    owners = dict(classes=[
        owner('Navigator', ['addView', 'isOpen', 'isActive', 'getViewData', '__construct'], ['RegistView', 'UnRegistView', 'ShowView', 'hideView', 'HideAllView', 'popupQueue']),
        # A view class with show/hide methods is not a navigator: it registers nothing.
        owner('Panel', ['showView', 'hideView', 'isOpen'], []),
        # Too few operations, though it registers, adds and hides.
        owner('Small', ['RegistView', 'AddView', 'HideView'], []),
    ])
    source = 'a.addView(1);b.addView (2);m.hideView(3);x.isOpen();'
    rows = framework_work.packages(owners, lambda path: source if path.endswith('Source.js') else None)
    assert [r['className'] for r in rows] == ['Navigator']
    row = rows[0]
    assert row['service'] == 'window-navigation' and row['coverage'] == '9/21'
    assert row['source'] == 'SourceRecovery/Code/Source/abababababab/Source.js'
    by = {m['framework']: m for m in row['matched']}
    assert by['AddView'] == dict(source='addView', framework='AddView', converted=True)
    assert by['RegistView']['converted'] is False and by['RegistView']['at'] == 100
    assert row['sourceOnly'] == ['popupQueue'] and 'LocateModal' in row['frameworkOnly']
    assert row['textCalls']['addView'] == 2 and row['textCalls']['hideView'] == 1 and row['textCalls']['RegistView'] == 0


def test_the_report_is_written_beside_the_native_work_packages(tmp_path):
    import json
    assert framework_work.write(tmp_path) is None
    (tmp_path / 'Analysis/Code').mkdir(parents=True)
    (tmp_path / framework_work.OWNERS).write_text(json.dumps(dict(classes=[owner('Navigator', NAVIGATOR, [])])))
    assert framework_work.write(tmp_path) == framework_work.REPORT
    report = json.loads((tmp_path / framework_work.REPORT).read_text())
    assert report['summary'] == dict(packages=1, byService={'window-navigation': 1}, textCalls=0, directHttp=0, directPlatform={})


GATEWAY_JS = ('var Nu=function(){function e(){}return e.registSingleCmd=function(t){e.singleCmd.set(t,!0);},'
              'e.sendAsync=function(t){return t;},e.sendHttpAsync=function(t){return t;},e.waitAsync=function(t){return t;},'
              'e.waitHttpAsync=function(t){return t;},e.watchNetworkState=function(){},e.post=function(){},e.singleCmd=new Map(),'
              # An accessor on the class itself, as a static gateway defines its lost state.
              'Object.defineProperty(e,"isLost",{get:function get(){return !e.connected;},enumerable:!1,configurable:!0}),e;}();'
              # A class that only connects and sends is not a gateway or a session.
              'var Ws=function(){function e(){}return e.prototype.connect=function(){},e.prototype.send=function(){},e;}();'
              'Nu.sendAsync(1);Nu.sendHttpAsync(2);')


def test_a_static_gateway_and_a_socket_state_machine_become_network_packages(tmp_path):
    from grea.recovery.code.js import class_shapes
    source = tmp_path / 'Source.js'
    source.write_text(GATEWAY_JS)
    shapes = class_shapes.scan(source)[1]
    rows = framework_work.network_packages({'Source.js': (shapes, GATEWAY_JS)})
    assert [(r['service'], r['binding']) for r in rows] == [('network-gateway', 'Nu')]
    gateway = rows[0]
    assert gateway['coverage'] == '8/10' and 'IsLost' not in gateway['frameworkOnly'] and gateway['sourceOnly'] == ['post']
    assert next(m for m in gateway['matched'] if m['framework'] == 'IsLost')['source'] == 'isLost'
    assert {m['framework']: m['source'] for m in gateway['matched']}['RegisterSingle'] == 'registSingleCmd'
    assert gateway['textCalls']['sendAsync'] == 1 and gateway['textCalls']['sendHttpAsync'] == 1
    socket = dict(binding='ko', className=None, start=0, end=10, statics=[], methods=[
        dict(name=n, kind='method', start=i) for i, n in enumerate(
            ['connect', 'send', 'sendAsync', 'interrupt', 'reset', 'update', 'tryConnect', 'sendHeartbeat', 'updateSend'])])
    rows = framework_work.network_packages({'S.js': ([socket], 'x.sendAsync(1)')})
    assert [(r['service'], r['coverage']) for r in rows] == [('socket-session', '9/16')]
    assert rows[0]['matched'][7] == dict(source='sendHeartbeat', framework='SendHeartbeat', at=7)
    # Without a heartbeat it is not taken for a socket state machine.
    socket['methods'] = [m for m in socket['methods'] if m['name'] != 'sendHeartbeat']
    assert framework_work.network_packages({'S.js': ([socket], '')}) == []


TRANSPORT_JS = (
    'var note="网络";'  # non-ASCII text first: class shape offsets are bytes, not characters
    'var Base=function(){function e(){}return e.prototype.on=function(){},e;}();'
    'var Xhr=function(){function e(){}return e.prototype.open=function(t){this.x=new XMLHttpRequest();},e;}();'
    'var Http=function(t){function e(){}return t&&(e.prototype=Object.create(t.prototype)),'
    'e.prototype.sendAsync=function(t){return new Xhr().open(t);},e;}(Base);'
    'var Sock=function(){function e(){}return e.prototype.connect=function(){},e.prototype.sendHeartbeat=function(){},e;}();'
    'var Ws=function(){function e(){}return e.prototype.sendAsync=function(t){this.s=this.s||new Sock();},e;}();'
    'var Nu=function(){function e(){}return e.registSingleCmd=function(t){},e.sendAsync=function(t){},'
    'e.sendHttpAsync=function(t){},e.waitAsync=function(t){},e.waitHttpAsync=function(t){},'
    'e.post=function(u){var n=new XMLHttpRequest();n.open("POST",u);},e.httpDelegate=new Http(),e.wsDelegate=new Ws(),e;}();'
    'function load(u){return fetch(u);}')


def test_a_gateway_names_its_transports_and_direct_requests_are_listed_with_their_owner(tmp_path):
    from grea.recovery.code.js import class_shapes
    source = tmp_path / 'Source.js'
    source.write_text(TRANSPORT_JS, encoding='utf-8')
    shapes = class_shapes.scan(source)[1]
    gateway, = framework_work.network_packages({'Source.js': (shapes, TRANSPORT_JS)})
    assert [(t['field'], t['binding'], t['port']) for t in gateway['transports']] == [
        ('httpDelegate', 'Http', 'HttpRequest'), ('wsDelegate', 'Ws', 'SocketRequest')]
    sites = framework_work.direct_http('Source.js', shapes, TRANSPORT_JS)
    assert [(s['kind'], s.get('binding'), s.get('member')) for s in sites] == [
        ('XMLHttpRequest', 'Xhr', 'open'), ('XMLHttpRequest', 'Nu', 'post'), ('fetch', None, None)]


def test_a_config_dispatcher_with_framework_registrations_becomes_a_config_tables_package(tmp_path):
    import json
    (tmp_path / 'Analysis/Code').mkdir(parents=True)
    (tmp_path / framework_work.OWNERS).write_text(json.dumps(dict(classes=[])))
    dispatcher = dict(namespace='config', dispatcher='decodeConfig', spec='Assets/Game/Scripts/Gameplay/Data/config/DecodeConfigTables.cs',
                      keys=[dict(key='Item', table='Item', reason=None), dict(key='kinds', table=None, reason='table stays in the host: x')],
                      after=[dict(method='link', className='Item', table=True)],
                      callSites=[dict(offset=40, argument='bon.decode(buffer)', text='...')], transformKinds={'f(X,[1],0)': 1},
                      counts=dict(keys=2, registered=1, transforms=1, initials=3))
    # A dispatcher without a spec (a second one in the same namespace) is reported in data-tables.json only.
    other = dict(dispatcher, dispatcher='decodeMore', spec=None)
    (tmp_path / framework_work.DATA_TABLES).write_text(json.dumps(dict(dispatchers=[dispatcher, other])))
    assert framework_work.write(tmp_path) == framework_work.REPORT
    report = json.loads((tmp_path / framework_work.REPORT).read_text())
    assert report['summary'] == dict(packages=1, byService={'config-tables': 1}, textCalls=1, directHttp=0, directPlatform={})
    (row,) = report['packages']
    assert row['dispatcher'] == 'config.decodeConfig' and row['coverage'] == '1/2' and row['transforms'] == 1 and row['initials'] == 3
    assert row['hostKeys'] == [dict(key='kinds', reason='table stays in the host: x')]
    assert row['callSites'] == [dict(offset=40, argument='bon.decode(buffer)')]
    assert 'DecodeConfigTables.Register(new ConfigTables())' in row['nextAction']


FACADE_JS = (
    'var Sdk=new(function(){function e(){'
    'this.user={login:function login(e){return log("user.login",e),SDKX.login(e);},logout:function logout(){return log("user.logout"),SDKX.logout();}},'
    'this.ad={video:{show:function show(e){log("ad.video.show",e);return SDKX.showAd(e);},preload:function preload(e){return SDKX.preloadAd(e);}}},'
    'this.share={shareMsg:function shareMsg(e){return log("share.shareMsg",e),SDKX.share(e);},onShare:function onShare(e){SDKX.onShare(e);}},'
    'this.track={gameLog:function gameLog(e){log("track.gameLog",e),SDKX.gameTrack(e);},business:function business(e){SDKX.biz(e);}},'
    'this.miniProgram={navigateTo:function navigateTo(e){return log("miniProgram.navigateTo",e),SDKX.jump(e);},storeFeed:function storeFeed(){}}'
    '}return e.prototype.pay=function(e){return log("pay",e),SDKX.pay(e);},e;}())();'
    'function log(e,t){}'
    # Five modules but no undeclared global behind them: plain game data, not a facade.
    'var Plain={a:{x:function(){return 1;},y:function(){return 2;}},b:{x:function(){},y:function(){}},c:{x:function(){},y:function(){}},'
    'd:{x:function(){},y:function(){}},f:{x:function(){},y:function(){}}};'
    'var Game=function(){function e(){}return e.prototype.start=function(){wx.getSystemInfoSync();tt.showToast({title:"wx.png"});'
    'Sdk.user.login({});Sdk.ad.video.show(1);Sdk.ad.video.show(2);Sdk.pay(3);Sdk.miniProgram.navigateTo("x");},e;}();'
    # A local named wx is not the platform.
    'function local(){var wx={exit:function(){}};wx.exit();}'
)


def test_a_platform_facade_becomes_a_package_and_direct_platform_calls_are_listed(tmp_path):
    from grea.recovery.code.js import class_shapes
    path = tmp_path / 'Source.js'
    path.write_text(FACADE_JS)
    shapes = class_shapes.scan(path)[1]
    rows, direct = framework_work.platform_packages('Source.js', framework_work.platform_scan(path), shapes, FACADE_JS)
    (row,) = rows
    assert (row['binding'], row['sdk'], row['guard']) == ('Sdk', 'SDKX', 'log')
    assert row['coverage'] == dict(modules=6, methods=11, guarded=7)
    by = {(m['name'], x['name']): x for m in row['modules'] for x in m['methods']}
    assert by[('ad', 'video.show')] == dict(name='video.show', at=by[('ad', 'video.show')]['at'], port='IAds', guarded=True,
                                           sdk=['showAd'], textCalls=2)
    assert by[('', 'pay')]['port'] == 'IPayment' and by[('', 'pay')]['textCalls'] == 1
    assert by[('user', 'login')]['port'] == 'IAccount' and by[('track', 'gameLog')]['port'] == 'IAnalytics'
    assert by[('miniProgram', 'navigateTo')]['port'] == 'IPlatformExtension' and not by[('ad', 'video.preload')]['guarded']
    assert row['textCalls'] == {'facade': 5}
    # Member reads of the undeclared platform globals only: not the text in a string, not a local named wx.
    assert [(d['platform'], d['call'], d.get('member')) for d in direct] == [('wx', 'getSystemInfoSync', 'start'), ('tt', 'showToast', 'start')]
    assert not any(d['inFacade'] for d in direct)


TASK_JS = ('var Q=function(){function e(){}return e.addTask=function(t){e.tasks.push(t),e._tryNext();},'
           'e.hasTask=function(t){return e.tasks.some(function(e){return e.name==t;});},e.execute=function(){e._tryNext();},'
           'e.update=function(){},e._tryNext=function(){},e._reportRunningBlockedTask=function(){},'
           'e.RUNNING_BLOCK_REPORT_DELAY_MS=3e4,e.tasks=[],e;}();'
           # Adds tasks but nothing runs them: not a queue.
           'var R=function(){function e(){}return e.addTask=function(){},e.hasTask=function(){},e.update=function(){},e;}();'
           'Q.addTask({});Q.addTask({});Q.execute();')


def test_a_task_queue_shaped_class_becomes_a_task_queue_package(tmp_path):
    from grea.recovery.code.js import class_shapes
    path = tmp_path / 'Source.js'
    path.write_text(TASK_JS)
    (row,) = framework_work.task_packages({'Source.js': (class_shapes.scan(path)[1], TASK_JS)})
    assert (row['service'], row['binding'], row['coverage']) == ('task-queue', 'Q', '7/10')
    assert {m['framework'] for m in row['matched']} >= {'Add', 'Execute', 'Has', 'Next', 'Blocked', 'BlockedAfterMs'}
    assert 'BlockedEveryMs' in row['frameworkOnly'] and row['textCalls']['addTask'] == 2
    assert 'IQueuedTask' in row['nextAction']
