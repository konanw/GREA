"""Compare Player reads with the ordered requests and content identities in a frozen catalog."""
from collections import Counter
import re

from grea.recovery.io import load, new_output, read, safe, sha, write_json
from grea.recovery.unity.unity_resource_replay import digest, pinned

BUNDLE_FAILURES = {'transport-failed', 'carrier-integrity', 'bundle-rejected'}
MEMBER_FAILURES = {'ambiguous-native-member', 'native-member-missing', 'content-integrity', 'scene-open-failed', 'native-member-rejected'}
SUCCESS = {'asset-loaded', 'scene-available'}
AUDIO_TYPES = {'AudioMixerController': 'AudioMixer', 'AudioMixerGroupController': 'AudioMixerGroup',
               'AudioMixerSnapshotController': 'AudioMixerSnapshot'}


def check_request(row, key, catalog, handles):
    routes, bundles, orders = catalog
    if row.get('key') != key or not isinstance(row.get('reads'), list):
        raise ValueError('Request key or bundle read list differs')
    reads, status = row['reads'], row.get('status')
    route = routes.get(key)
    if status != 'asset-loaded' and status != 'scene-available' and row.get('sceneOpened'):
        raise ValueError('Failed request reported an opened scene')
    if route is None:
        if reads or status != 'unmapped-key' or row.get('bundle'):
            raise ValueError('Unknown resource reported as mapped')
        return
    if row.get('bundle') != route['bundle'] or (row.get('asset') or '') != route.get('asset', ''):
        raise ValueError('Target bundle or member path differs')
    order = orders[route['bundle']]
    if len(reads) > len(order):
        raise ValueError('Extra bundle reads')
    for index, observed in enumerate(reads):
        source = bundles[order[index]]
        if (observed.get('id'), observed.get('versionKey')) != (source['id'], source['versionKey']):
            raise ValueError('Dependency order or version differs')
        state = observed['status']
        if source['status'] != 'ready':
            if state != source['status']:
                raise ValueError('Blocked carrier reported differently')
        elif state not in BUNDLE_FAILURES | {'loaded'}:
            raise ValueError('Invalid bundle read status')
        checked = (observed.get('sha256'), observed.get('bytes')) == (source.get('sha256'), source.get('bytes'))
        if state in ('loaded', 'bundle-rejected') and not checked:
            raise ValueError('Loaded carrier identity differs')
        if type(observed.get('cached')) is not bool or observed['cached'] != (source['status'] == 'ready' and source['sha256'] in handles):
            raise ValueError('Bundle cache claim differs from this cold session')
        if state == 'loaded':
            handles.add(source['sha256'])
            continue
        if observed['cached'] or index + 1 != len(reads) or row.get('failedBundle') != source['id'] or status != state:
            raise ValueError('First dependency failure differs from observed reads')
        if state == 'carrier-integrity':
            digest(observed.get('sha256'))
            if type(observed.get('bytes')) is not int or observed['bytes'] < 0 or checked:
                raise ValueError('Carrier integrity failure lacks different observed bytes')
        elif state != 'bundle-rejected' and (observed.get('sha256') or observed.get('bytes')):
            raise ValueError('Unopened carrier reported observed bytes')
        return
    if len(reads) != len(order) or row.get('failedBundle'):
        raise ValueError('Incomplete dependency traversal')
    if route['status'] != 'ready':
        if status != route['status']:
            raise ValueError('Source member issue reported differently')
        return
    if status not in SUCCESS | MEMBER_FAILURES:
        raise ValueError('Unexpected member result')
    if status == 'content-integrity':
        digest(row.get('contentSha256'))
        if not route.get('contentSha256') or row['contentSha256'] == route['contentSha256']:
            raise ValueError('Content failure lacks different observed bytes')
    if status in SUCCESS:
        if route.get('name') and row.get('name') != route['name']:
            raise ValueError('Loaded object name differs')
        if route['kind'] == 'scene':
            if status != 'scene-available' or row.get('actualType') != 'Scene':
                raise ValueError('Scene result differs')
        else:
            actual = row.get('actualType') or ''
            required = AUDIO_TYPES.get(route['sourceType'], route['sourceType'])
            if route.get('scriptType'):
                correct = actual == route['scriptType'] and row.get('actualAssembly') == route['assembly']
            else:
                correct = actual.startswith('UnityEngine.') and (actual.rsplit('.', 1)[-1] == required or row.get('matchedType') == required)
            if route.get('contentSha256') and actual != 'UnityEngine.TextAsset':
                correct = False
            if status != 'asset-loaded' or not correct or row.get('sceneOpened'):
                raise ValueError('Loaded asset type differs')
            if route.get('contentSha256') and row.get('contentSha256') != route['contentSha256']:
                raise ValueError('Loaded TextAsset bytes differ')


def verify(catalog_path, expected, traces, output):
    path = safe(catalog_path)
    spec = load(pinned(path, expected, 128 * 1024**2))
    if spec.get('schemaVersion') != 1 or not 1 <= len(traces) <= 32:
        raise ValueError('Expected a resource catalog and 1..32 distinct Player traces')
    indexes = ({r['key']:r for r in spec['routes']}, {b['id']:b for b in spec['bundles']},
               {r['bundle']:r['order'] for r in spec['closures']})
    runs, run_ids, first, baseline, differences = [], set(), None, None, []
    trace_paths = list(map(safe, traces))
    for trace in trace_paths:
        raw = read(trace, max_bytes=128 * 1024**2)
        entries = [load(line) for line in raw.splitlines()]
        if len(entries) != len(spec['requests']) + 2 or entries[0]['phase'] != 'begin' or entries[-1]['phase'] != 'end':
            raise ValueError('Incomplete Player run')
        header = entries[0]
        identity = {k:header[k] for k in ('catalogSha256', 'version', 'runId', 'platform', 'unityVersion')}
        if (identity['catalogSha256'] != expected or identity['version'] != spec['version'] or not identity['platform']
                or not identity['unityVersion'] or not re.fullmatch('[0-9a-f]{32}', identity['runId'])
                or identity['runId'] in run_ids or header['index'] != 0 or entries[-1]['index'] != len(spec['requests'])):
            raise ValueError('Player run identity or count differs')
        run_ids.add(identity['runId'])
        if any(any(row.get(k) != v for k,v in identity.items()) for row in entries):
            raise ValueError('Mixed Player runs or catalogs')
        handles, opened, observations, counts, members = set(), set(), [], Counter(), Counter()
        first_failure = None
        for i, (entry, key) in enumerate(zip(entries[1:-1], spec['requests'])):
            if entry['phase'] != 'request' or entry['index'] != i:
                raise ValueError('Player request sequence differs')
            row = entry['request']
            check_request(row, key, indexes, handles)
            counts[row['status']] += 1
            opened.update(r['id'] for r in row['reads'] if r['status'] == 'loaded')
            if row['status'] in SUCCESS:
                members[row['actualType']] += 1
            elif first_failure is None:
                first_failure = dict(index=i, key=key, status=row['status'], bundle=row.get('failedBundle') or row.get('bundle'))
            observations.append(row)
        if baseline is None:
            baseline = observations
        else:
            differences.extend(dict(run=identity['runId'], index=i, key=row['key']) for i,row in enumerate(observations)
                               if row != baseline[i])
        first = first or first_failure
        runs.append(dict(**identity, trace=str(trace), traceSha256=sha(raw), requests=len(observations),
                         loadedBundles=len(opened), uniqueCarrierDigests=len(handles), statuses=dict(counts),
                         memberTypes=dict(members), scenesOpened=sum(r.get('sceneOpened') is True for r in observations),
                         firstFailure=first_failure))
    out = new_output(output, [path, *trace_paths])
    report = dict(status='partial' if first or differences else 'verified', catalogSha256=expected,
                  requestSource='explicit-source-request-replay', runs=runs, firstFailure=first,
                  differences=differences, originalGameEntryObserved=False)
    write_json(out/'resource-verification.json', report)
    return dict(report=str(out/'resource-verification.json'), status=report['status'], runs=len(runs), firstFailure=first)
