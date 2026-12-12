"""Framework adaptation work packages (F4 W3, F5 N3): source classes shaped like a framework service.

A window navigator is a source class whose members cover most of the framework ``WindowNavigator``'s operations
(register, add, show, hide, hide all, view data, open and active checks, state changes). The converter does not
rewrite such a class: its rules are the game's own. Each package says where the class is, which of its members
match the framework's (and whether they were converted), which members only the source has and which framework
operations it lacks, and how often the source text calls each matched member. An Agent bridges the class to the
framework service from it, as the native conversion handoff guide describes.

A network gateway (static members registering single commands and sending over socket and HTTP) and a socket
session (a connect, send and heartbeat state machine) are found the same way, from the class shapes of the sources
the native owners come from: a gateway is often a class of statics only, which the native owners do not list.
"""
from collections import Counter
import json
import os
import re
import subprocess
from pathlib import Path

from grea.host.provider_tools import node_executable

from grea.recovery.io import write_json

OWNERS = 'Analysis/Code/native-class-owners.json'
REPORT = 'Analysis/Tasks/framework-work.json'
SOURCE = 'SourceRecovery/Code/Source/{}/Source.js'

# The framework WindowNavigator's operations, by the lower-case name a source member would have.
WINDOW_OPERATIONS = {name.lower(): name for name in (
    'RegistView', 'UnRegistView', 'AddView', 'ShowView', 'HideView', 'HideAllView', 'GetViewData', 'GetView', 'HasView',
    'IsOpen', 'IsActive', 'IsLoading', 'IsQueuing', 'LoadView', 'Preload', 'ToggleView', 'ChangeViewState',
    'ChangeViewStateByInstance', 'ChangeInstanceState', 'FadeModalTo', 'LocateModal')}
# A candidate registers, adds and hides views, and covers at least this many operations in all.
WINDOW_CORE = {'registview', 'addview', 'hideview'}
WINDOW_THRESHOLD = 8


def window_candidates(owners):
    """Source classes shaped like a window navigator, most covering first."""
    out = []
    for entry in owners.get('classes', []):
        members = [(m, True) for m in entry.get('methods', [])] + [(m, False) for m in entry.get('hostMethods', [])]
        by_name = {}
        for member, converted in members:
            by_name.setdefault(member['name'], (member, converted))
        lowered = {name.lower(): name for name in by_name}
        matched = sorted(set(lowered) & set(WINDOW_OPERATIONS))
        if not WINDOW_CORE <= set(matched) or len(matched) < WINDOW_THRESHOLD:
            continue
        rows = []
        for key in matched:
            member, converted = by_name[lowered[key]]
            rows.append(dict(source=member['name'], framework=WINDOW_OPERATIONS[key], converted=converted,
                             **({'at': member['start']} if member.get('start') is not None else {})))
        out.append(dict(entry=entry, matched=rows,
                        sourceOnly=sorted(name for name in by_name if name.lower() not in WINDOW_OPERATIONS and name != '__construct'),
                        frameworkOnly=sorted(WINDOW_OPERATIONS[key] for key in set(WINDOW_OPERATIONS) - set(matched))))
    out.sort(key=lambda c: (-len(c['matched']), c['entry']['className']))
    return out


# The framework NetworkGateway's operations, each recognized by a test on a lower-case member name.
GATEWAY_OPERATIONS = {
    'RegisterSingle': lambda n: 'single' in n and 'regist' in n,
    'IsSingle': lambda n: n in ('issingle', 'singlecmd', 'singlecommands'),
    'SendSocket': lambda n: n in ('sendasync', 'sendsocket', 'sendsocketasync'),
    'SendHttp': lambda n: n.startswith('sendhttp'),
    'WaitSocket': lambda n: n in ('waitasync', 'waitsocket', 'waitsocketasync'),
    'WaitHttp': lambda n: n.startswith('waithttp'),
    'WaitConnected': lambda n: n == 'waitconnected',
    'NeedWaitConnected': lambda n: n == 'needwaitconnected',
    'IsLost': lambda n: n == 'islost',
    'WatchOnline': lambda n: n.startswith('watch') and ('online' in n or 'network' in n),
}
GATEWAY_CORE = ('RegisterSingle',)
GATEWAY_THRESHOLD = 5
# The framework SocketSession's operations and the state machine steps a source session has.
SOCKET_OPERATIONS = {
    'Connect': lambda n: n == 'connect',
    'Send': lambda n: n == 'send',
    'SendAsync': lambda n: n == 'sendasync',
    'Interrupt': lambda n: n == 'interrupt',
    'Reset': lambda n: n == 'reset',
    'Destroy': lambda n: n == 'destroy',
    'Update': lambda n: n == 'update',
    'TryConnect': lambda n: n == 'tryconnect',
    'SendHeartbeat': lambda n: n == 'sendheartbeat',
    'UpdateSend': lambda n: n == 'updatesend',
    'UpdateReceive': lambda n: n in ('updatereceive', 'updaterecv'),
    'TakeAck': lambda n: n in ('getanduseack', 'takeack'),
    'RunningEnter': lambda n: n == 'onrunningenter',
    'ReconnectingEnter': lambda n: n == 'onreconnectingenter',
    'ErrorEnter': lambda n: n == 'onerrorenter',
    'Reorder': lambda n: n.startswith('reorder'),
}
SOCKET_CORE = ('Connect', 'SendAsync', 'SendHeartbeat')
SOCKET_THRESHOLD = 8


def shape_candidates(rows, operations, core, threshold, service, framework):
    """Classes of a class shape scan whose members cover enough of a framework service's operations."""
    out = []
    for row in rows:
        members = {}
        for member in [*row.get('statics', []), *row.get('methods', []), *row.get('accessors', [])]:
            if member.get('name') and member['name'] not in members:
                members[member['name']] = member
        matched, used = [], set()
        for operation, test in operations.items():
            name = next((n for n in sorted(members) if n not in used and test(n.lower())), None)
            if name is None:
                continue
            used.add(name)
            member = members[name]
            matched.append(dict(source=name, framework=operation, **({'at': member['start']} if member.get('start') is not None else {})))
        names = {m['framework'] for m in matched}
        if not set(core) <= names or len(matched) < threshold:
            continue
        out.append(dict(service=service, framework=framework, binding=row.get('binding'), className=row.get('className'),
                        span=[row.get('start'), row.get('end')], matched=matched,
                        sourceOnly=sorted(n for n in members if n not in used),
                        frameworkOnly=sorted(o for o in operations if o not in names),
                        coverage=f"{len(matched)}/{len(operations)}"))
    return out


# The framework TaskQueue's operations: tasks that run one at a time by priority and readiness.
TASK_OPERATIONS = {
    'Add': lambda n: n == 'addtask',
    'Has': lambda n: n == 'hastask',
    'Execute': lambda n: n in ('execute', 'executetask', 'runtask'),
    'Current': lambda n: n in ('currenttask', 'current'),
    'IsRunning': lambda n: n == 'isrunning',
    'Update': lambda n: n == 'update',
    'Next': lambda n: n.lstrip('_') in ('trynext', 'next', 'runnext'),
    'Blocked': lambda n: 'block' in n and ('report' in n or 'running' in n) and 'delay' not in n and 'interval' not in n,
    'BlockedAfterMs': lambda n: 'block' in n and 'delay' in n,
    'BlockedEveryMs': lambda n: 'block' in n and 'interval' in n,
}
TASK_CORE = ('Add', 'Execute')
TASK_THRESHOLD = 5
TASK_ACTION = ('Bridge this class to the framework TaskQueue: wrap each source task as an IQueuedTask (its priority, '
               'check and abort state read each time the queue picks, its run settling a Task), implement '
               'ITaskQueueHost.Defer with the source promise reaction so the order of source code is kept, and install '
               'forwards so source and converted code add to one queue. Popups queued on it become PopupQueue entries '
               'once windows are bridged.')

NETWORK_ACTIONS = {
    'network-gateway': 'Bridge this class to the framework NetworkGateway: implement INetworkGatewayHost over the source '
                       'transports (transports lists which field stands for HttpRequest and SocketRequest), make the '
                       'gateway answer the source error value, and install forwards so source and converted code share '
                       'one set of single commands and replies in flight. Requests in directHttp bypass the gateway.',
    'socket-session': 'Bridge this class to the framework SocketSession: implement ISocketHost with the source protocol '
                      '(addresses, codec, handshake, system commands, result values) and drive Update from the frame '
                      'loop; source code keeps its events through ISocketHost.Delivered and Closed.',
}


# Class shape offsets are UTF-8 byte offsets, so these run on the source's bytes.
HTTP_USE = re.compile(rb'new\s+XMLHttpRequest\b|(?<![\w$.])fetch\s*\(')
FIELD_NEW = re.compile(rb'\.([A-Za-z_$][\w$]*)\s*=\s*new\s+([A-Za-z_$][\w$]*)\s*\(')
NEW_CLASS = re.compile(rb'\bnew\s+([A-Za-z_$][\w$]*)\s*\(')


def _chain(row, by_start):
    """A class and its bases, as far as the scan resolves them."""
    seen = set()
    while row is not None and row['start'] not in seen:
        seen.add(row['start'])
        yield row
        base = row.get('base')
        row = by_start.get(base.get('classStart')) if isinstance(base, dict) else None


def _uses_http(row, data):
    return bool(HTTP_USE.search(data, row['start'], row['end']))


def transports(gateway, shapes, text, sockets):
    """The objects a gateway keeps in its fields (`e.httpDelegate = new vo()`), with the port each one stands for:
    a socket session (its class, a base, or a class either creates is one) is SocketRequest; a class that sends with
    XMLHttpRequest or fetch, itself, through a base, or through a class it creates, is HttpRequest."""
    if not text:
        return []
    data = text.encode('utf-8')
    by_start = {r['start']: r for r in shapes}
    by_binding = {}
    for row in shapes:
        if row.get('binding'):
            by_binding.setdefault(row['binding'], row)
    out = []
    for match in FIELD_NEW.finditer(data, gateway['span'][0], gateway['span'][1]):
        field, binding = (g.decode() for g in match.groups())
        row = by_binding.get(binding)
        if row is None:
            continue
        chain = list(_chain(row, by_start))
        created = [by_binding[name.decode()] for r in chain
                   for name in NEW_CLASS.findall(data, r['start'], r['end']) if name.decode() in by_binding]
        reached = {r['start']: r for r in [*chain, *created]}.values()
        port = None
        if any(r.get('binding') in sockets or any(m.get('name') == 'sendHeartbeat' for m in r.get('methods', [])) for r in reached):
            port = 'SocketRequest'
        elif any(_uses_http(r, data) for r in reached):
            port = 'HttpRequest'
        if port is None:
            continue
        out.append(dict(field=field, binding=binding, port=port, chain=[r.get('binding') for r in chain],
                        methods=sorted({m['name'] for r in chain for m in r.get('methods', []) if m.get('name')})))
    return out


def _owner(shapes, at):
    """The innermost class shape around a byte offset, and the member of it there: {binding, className, member}."""
    owners = [r for r in shapes if r['start'] <= at < r['end']]
    owner = min(owners, key=lambda r: r['end'] - r['start']) if owners else None
    if not owner:
        return {}
    members = [m for m in [*owner.get('statics', []), *owner.get('methods', [])]
               if m.get('start') is not None and m.get('end') is not None and m['start'] <= at < m['end']]
    member = min(members, key=lambda m: m['end'] - m['start'])['name'] if members else None
    return dict(binding=owner.get('binding'), className=owner.get('className'), **({'member': member} if member else {}))


def direct_http(path, shapes, text):
    """Every XMLHttpRequest or fetch in a source, with the innermost class and member it is in."""
    if not text:
        return []
    return [dict(source=path, at=match.start(), kind='fetch' if b'fetch' in match.group() else 'XMLHttpRequest',
                 **_owner(shapes, match.start()))
            for match in HTTP_USE.finditer(text.encode('utf-8'))]


PLATFORM_SCANNER = Path(__file__).parents[2] / 'sources/platform-facades.cjs'
# The framework port a facade method most likely stands for, by the words of its name and then of its module's name
# (camel case split: `showVideoAd` is show, video, ad).
PORT_WORDS = (
    ('IAnalytics', {'track', 'log', 'report', 'tga', 'stat', 'stats', 'event', 'apm', 'analytics'}),
    ('IPayment', {'pay', 'payment', 'purchase', 'order', 'recharge', 'refund', 'product'}),
    ('IAds', {'ad', 'ads', 'video', 'interstitial', 'banner', 'reward', 'rewarded'}),
    ('IShare', {'share'}),
    ('INotifications', {'notify', 'notification', 'notifications', 'subscribe', 'push'}),
    ('IAccount', {'login', 'logout', 'bind', 'user', 'account', 'auth', 'privacy'}),
    ('IAppLifecycle', {'memory', 'interruption', 'resize', 'orientation', 'lifecycle'}),
    ('IDevice', {'clipboard', 'vibrate', 'vibration', 'screen', 'exit', 'back', 'device', 'restart', 'gc'}),
)
LIFECYCLE_NAMES = {'onshow', 'onhide', 'offshow', 'offhide'}


def words(name):
    return [w.lower() for w in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', name or '')]


PLATFORM_ACTION = (
    'Bridge this facade to the framework platform ports: implement each port the project needs over its SDK '
    '(the facade reaches {sdk}), keep the rest on IPlatformExtension under the facade name ("module.method"), and '
    'use PlatformStandIns where no SDK is present: it records every call and answers login, payment, ads and share '
    'as unavailable. Port hints follow method and module names and are a starting point, not a mapping. Installing '
    'forwards on the facade changes what the exported game sees (a rejected Promise becomes an unavailable result) '
    'and is a separate step.')


def port_hint(module, method):
    last = method.split('.')[-1]
    if last.lower() in LIFECYCLE_NAMES:
        return 'IAppLifecycle'
    for name in (last, method, module):
        found = set(words(name))
        for port, vocabulary in PORT_WORDS:
            if found & vocabulary:
                return port
    return 'IPlatformExtension'


def platform_scan(path):
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), '--stack-size=60000', str(PLATFORM_SCANNER), str(path)],
                         capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Platform scan failed: ' + run.stderr[-1500:])
    return [json.loads(line) for line in run.stdout.splitlines() if line]


def platform_packages(path, scanned, shapes, text):
    """platform-sdk packages for the facades a scan found, and every direct platform call with its owner."""
    rows, direct = [], []
    for found in (r for r in scanned if 'facade' in r):
        modules, ports, calls = [], Counter(), 0
        for module in found['modules']:
            methods = []
            for method in module['methods']:
                port = port_hint(module['name'], method['name'])
                chain = '.'.join(p for p in (found['facade'], module['name'], method['name']) if p)
                count = len(re.findall(r'(?<![\w$.])' + re.escape(chain) + r'\s*\(', text)) if found['facade'] and text else 0
                calls += count
                ports[port] += 1
                methods.append(dict(name=method['name'], at=method['start'], port=port, guarded=method['guarded'],
                                    sdk=method['sdk'], textCalls=count))
            modules.append(dict(name=module['name'], at=module['start'], methods=methods))
        rows.append(dict(service='platform-sdk', framework='Grea.Game.Contracts.PlatformStandIns', binding=found['facade'],
                         source=path, at=found['start'], sdk=found['sdk'], guard=found['guard'],
                         coverage=dict(modules=len(modules), methods=sum(len(m['methods']) for m in modules),
                                       guarded=sum(x['guarded'] for m in modules for x in m['methods'])),
                         ports=dict(sorted(ports.items())), modules=modules, textCalls={'facade': calls},
                         nextAction=PLATFORM_ACTION.format(sdk=found['sdk'])))
    facades = [(r['start'], r['end']) for r in scanned if 'facade' in r]
    for site in sorted((r for r in scanned if 'direct' in r), key=lambda r: r['at']):
        direct.append(dict(source=path, at=site['at'], platform=site['direct'], call=site['member'],
                           inFacade=any(a <= site['at'] < b for a, b in facades), **_owner(shapes, site['at'])))
    return rows, direct


def network_packages(sources):
    """Network packages from {source path: (class shape rows, source text)}."""
    rows = []
    for path, (shapes, text) in sorted(sources.items()):
        sockets = shape_candidates(shapes, SOCKET_OPERATIONS, SOCKET_CORE, SOCKET_THRESHOLD,
                                   'socket-session', 'Grea.Game.Contracts.SocketSession')
        gateways = shape_candidates(shapes, GATEWAY_OPERATIONS, GATEWAY_CORE, GATEWAY_THRESHOLD,
                                    'network-gateway', 'Grea.Game.Contracts.NetworkGateway')
        bindings = {s['binding'] for s in sockets if s.get('binding')}
        for gateway in gateways:
            gateway['transports'] = transports(gateway, shapes, text, bindings)
        for candidate in [*gateways, *sockets]:
            rows.append(dict(candidate, source=path, textCalls=text_calls(text, [m['source'] for m in candidate['matched']]),
                             nextAction=NETWORK_ACTIONS[candidate['service']]))
    return rows


DATA_TABLES = 'Analysis/Code/data-tables.json'
CONFIG_ACTION = (
    'The source decodes its config with its own codec, then {dispatcher} hands each member of the document to a '
    'table. Write that codec for the project (the call sites show how the source decodes before the call) and turn '
    'its output into the form Json.Parse returns (JsonObject.From for objects, List<object>, double, string, bool, '
    'null). Then register the tables with {spec}.Register(new ConfigTables()) and call LoadDocuments(key => member '
    'of the document, merge) where the source calls {dispatcher}, with merge as the source passes it. Implement the '
    'Transform_ partial methods for the fields the source decode converts (transformKinds lists the source helper '
    'calls) and the Initial_ methods for the constructor values listed in initials, run the After steps on '
    'DocumentsLoaded, and set Values if source-value fields should hold project values. Keys in hostKeys stay with '
    'the source decode. Until this is switched on, the source decode keeps filling '
    'the C# tables through the mirror; compare both before removing it.')


def config_packages(project):
    """One config-tables package per dispatcher the data tables report found."""
    file = Path(project) / DATA_TABLES
    if not file.is_file():
        return []
    rows = []
    for group in json.loads(file.read_bytes()).get('dispatchers', []):
        if not group.get('spec'):
            continue
        counts = group['counts']
        rows.append(dict(
            service='config-tables', framework='Grea.Game.Contracts.ConfigTables',
            dispatcher=group['namespace'] + '.' + group['dispatcher'], script=group['spec'], report=DATA_TABLES,
            coverage=f"{counts['registered']}/{counts['keys']}",
            hostKeys=[dict(key=k['key'], reason=k['reason']) for k in group['keys'] if not k['table']],
            transforms=counts['transforms'], transformKinds=group.get('transformKinds', {}),
            initials=counts.get('initials', 0), after=group['after'],
            callSites=[dict(offset=c['offset'], argument=c['argument']) for c in group['callSites']],
            textCalls={group['dispatcher']: len(group['callSites'])},
            nextAction=CONFIG_ACTION.format(dispatcher=group['namespace'] + '.' + group['dispatcher'],
                                            spec=Path(group['spec']).stem)))
    return rows


def task_packages(sources):
    """task-queue packages from {source path: (class shape rows, source text)}."""
    rows = []
    for path, (shapes, text) in sorted(sources.items()):
        for candidate in shape_candidates(shapes, TASK_OPERATIONS, TASK_CORE, TASK_THRESHOLD, 'task-queue', 'Grea.Game.Contracts.TaskQueue'):
            rows.append(dict(candidate, source=path, textCalls=text_calls(text, [m['source'] for m in candidate['matched']]),
                             nextAction=TASK_ACTION))
    return rows


def text_calls(source, names):
    """How often the source text calls each name as a member (`.name(`), whatever the receiver."""
    if not source:
        return {}
    return {name: len(re.findall(r'\.' + re.escape(name) + r'\s*\(', source)) for name in names}


def packages(owners, read_source):
    rows = []
    for candidate in window_candidates(owners):
        entry = candidate['entry']
        source = SOURCE.format(entry['sourceSha256'][:12]) if entry.get('sourceSha256') else None
        text = read_source(source) if source else None
        rows.append(dict(
            service='window-navigation', framework='Grea.Game.Contracts.WindowNavigator',
            className=entry['className'], script=entry['script'], kind=entry.get('kind'),
            **({'source': source} if source else {}),
            coverage=f"{len(candidate['matched'])}/{len(WINDOW_OPERATIONS)}",
            matched=candidate['matched'], sourceOnly=candidate['sourceOnly'], frameworkOnly=candidate['frameworkOnly'],
            textCalls=text_calls(text, [m['source'] for m in candidate['matched']]),
            nextAction=('Bridge this class to the framework WindowNavigator: implement IWindowHost/IWindowView/IWindowNode '
                        'over the source scene, install forwards on the source object so source code and converted code '
                        'reach one navigator, then move the game rules into WindowRules or the host. Members only the '
                        'source has stay in the bridge or the host; operations the source lacks need no forward.')))
    return rows


def write(project):
    """Write ``framework-work.json`` beside the native work packages; returns the report path or None."""
    project = Path(project)
    file = project / OWNERS
    if not file.is_file():
        return None
    owners = json.loads(file.read_bytes())
    cache = {}

    def read_source(path):
        if path not in cache:
            target = project / path
            cache[path] = target.read_text(encoding='utf-8', errors='replace') if target.is_file() else None
        return cache[path]

    rows = packages(owners, read_source)
    # The class shapes of the sources the native owners come from, for services written as static classes.
    from grea.recovery.code.js import class_shapes
    sources = {}
    for path in sorted({SOURCE.format(e['sourceSha256'][:12]) for e in owners.get('classes', []) if e.get('sourceSha256')}):
        if (project / path).is_file():
            sources[path] = (class_shapes.scan(project / path)[1], read_source(path))
    rows += network_packages(sources)
    rows += task_packages(sources)
    rows += config_packages(project)
    # Requests sent with XMLHttpRequest or fetch directly; the exported runtime implements both, but they bypass a
    # gateway the project bridges.
    http = [site for path, (shapes, text) in sorted(sources.items()) for site in direct_http(path, shapes, text)]
    platform = []
    for path, (shapes, text) in sorted(sources.items()):
        packages_found, direct = platform_packages(path, platform_scan(project / path), shapes, text)
        rows += packages_found
        platform += direct
    summary = dict(packages=len(rows), byService=dict(Counter(r['service'] for r in rows)),
                   textCalls=sum(sum(r['textCalls'].values()) for r in rows), directHttp=len(http),
                   directPlatform=dict(sorted(Counter(site['platform'] for site in platform).items())))
    write_json(project / REPORT, dict(schemaVersion=1, summary=summary, packages=rows, directHttp=http, directPlatform=platform,
                                      sources=dict(owners=OWNERS)))
    return REPORT
