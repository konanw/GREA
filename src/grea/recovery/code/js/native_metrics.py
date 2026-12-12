"""Count how much of the exported client is native Unity code, separately from what still runs in the host.

A source method counts as native only when its signature has no type parameter or delegate standing in for
the source object model, its receiver state lives on a generated C# type (or it has none), the host body is
replaced, and its assembly does not reference the SourcePackage. Forwards back into the host, delegate
skeletons and partially lowered bodies are reported on their own lines and never in the conversion rate.
"""

from collections import Counter, defaultdict
from bisect import bisect_right
import json
import re

from grea.recovery.code.js.native_methods import LIFECYCLE

from grea.recovery.io import encoded

REPORT = 'Analysis/Code/native-code-metrics.json'
CALLBACKS = 'Analysis/Code/component-callbacks.json'
DECISIONS = 'Analysis/Code/native-decisions.json'
BINDINGS = 'Analysis/Code/component-code-bindings.json'
LAYOUT = 'Analysis/Code/script-layout.json'
# Written by a later stage that moves a source class's fields onto a generated C# type.
CLASS_OWNERS = 'Analysis/Code/native-class-owners.json'
SCRIPTS = 'Assets/Game/Scripts/'
# Bundled modules without a script registration frame: plain game modules and libraries alike.
OUTSIDE = '(outside registration frames)'
LAYERS = ('Bootstrap', 'Domain', 'Gameplay', 'Presentation', 'Services')
WHOLE_FUNCTION_DECISIONS = ('constant_return', 'predicate')
# Exports before the native count wrote delegate skeletons into the business layers under this status.
LEGACY_SKELETON = 'typed_operation_emitted'
METHOD = re.compile(r'\b(?:public|internal|private|protected)\s+static\s+[^\n;=(]*?\b(\w+)\s*(<[^>\n]*>)?\s*\(([^)]*)\)')
DYNAMIC = re.compile(r'\bdynamic\b')


def _document(project, path):
    file = project / path
    return json.loads(file.read_bytes()) if file.is_file() else None


def _skeleton(generic, params):
    return bool(generic) or 'System.Func' in params or 'System.Action' in params


def _decision_signatures(project):
    """(type, method) -> True when every overload of a generated rule has a concrete signature."""
    concrete = {}
    for file in (project / SCRIPTS / 'Domain').rglob('*.cs'):
        text = file.read_text(encoding='utf-8', errors='replace')
        for owner in re.finditer(r'\bclass\s+(\w+)', text):
            body_start = owner.end()
            following = re.search(r'\bclass\s+\w+', text[body_start:])
            body = text[body_start: body_start + following.start()] if following else text[body_start:]
            for match in METHOD.finditer(body):
                key = (owner.group(1), match.group(1))
                plain = not _skeleton(match.group(2), match.group(3))
                concrete[key] = concrete.get(key, True) and plain
    return concrete


def registration_frames(calls):
    """Registration frames in source order: one script's begin..end source offsets and identity."""
    frames, stack = [], []
    for call in sorted(calls, key=lambda c: c['sourceOffset']):
        if call.get('operation') == 'begin':
            stack.append(call)
        elif call.get('operation') == 'end' and stack:
            begin = stack.pop()
            frames.append(dict(begin=begin['sourceOffset'], end=call['sourceOffset'],
                               script=begin.get('script') or begin.get('uuid'), uuid=begin.get('uuid')))
    return sorted(frames, key=lambda f: f['begin'])


def _class_spans(calls):
    return [(f['begin'], f['end'], f['script']) for f in registration_frames(calls)]


def _owner(spans, starts, offset):
    index = bisect_right(starts, offset) - 1
    return spans[index][2] if index >= 0 and offset < spans[index][1] else None


def _files(project, layout):
    roles = {row['path']: row for row in (layout or {}).get('files', [])}
    result = defaultdict(Counter)
    skeleton_methods = Counter()
    for file in sorted((project / SCRIPTS).rglob('*.cs')):
        path = file.relative_to(project).as_posix()
        top = path[len(SCRIPTS):].split('/', 1)[0]
        text = file.read_text(encoding='utf-8', errors='replace')
        bucket = result[top]
        bucket['files'] += 1
        bucket['lines'] += text.count('\n') + (not text.endswith('\n') and bool(text))
        if top == 'SourcePackage':
            bucket['dynamic'] += len(DYNAMIC.findall(text))
        elif top in LAYERS:
            assembly = roles.get(path, {}).get('assembly', 'Assembly-CSharp')
            for match in METHOD.finditer(text):
                if _skeleton(match.group(2), match.group(3)):
                    skeleton_methods[assembly] += 1
    return {k: dict(v) for k, v in sorted(result.items())}, dict(skeleton_methods)


def measure(project, report=None):
    callbacks = _document(project, CALLBACKS)
    if callbacks is None:
        return None
    decisions = _document(project, DECISIONS) or {'callSites': []}
    bindings = _document(project, BINDINGS) or {}
    owners_doc = _document(project, CLASS_OWNERS) or {}
    stateful = {row['script'] for row in owners_doc.get('classes', []) if row.get('state') == 'native'}
    # Methods moved to their class's component: the host keeps one forward each.
    converted = {method['start']: row['script'] for row in owners_doc.get('classes', []) for method in row.get('methods', [])}
    # A class that left the host keeps no forward: its prototype methods were removed from the drafts.
    exits = {row['script'] for row in owners_doc.get('classes', []) if row.get('exit')}
    host_forwards = {start: script for start, script in converted.items() if script not in exits}
    # The wrapper function of a class whose state a component owns: the shell the scene data instantiates.
    shells = {row['classSpan'][0] for row in owners_doc.get('classes', []) if row.get('classSpan') and row.get('kind') != 'record'}
    # A plain class's methods are static C# methods on the source object, which keeps the state: native, stateless.
    stateless = {method['start'] for row in owners_doc.get('classes', []) if row.get('kind') == 'record'
                 for method in row.get('methods', [])}
    # In a class that left the host, every member converted; what else its wrapper holds (property decorator
    # options such as an editor `visible` callback) is part of the shell too.
    exit_spans = [tuple(row['classSpan']) for row in owners_doc.get('classes', []) if row.get('exit') and row.get('classSpan')]

    spans = _class_spans(callbacks.get('registration', {}).get('calls', []))
    starts = [s[0] for s in spans]
    signatures = _decision_signatures(project)

    # Functions whose bodies were lowered as typed decisions are not in the callback rows.
    by_owner = defaultdict(list)
    for site in decisions.get('callSites', []):
        by_owner[site['owner']].append(site)
    status = {}
    for owner, sites in by_owner.items():
        whole = [s for s in sites if s['kind'] in WHOLE_FUNCTION_DECISIONS and s['sourceOffset'] == owner
                 and signatures.get((s.get('type'), s.get('method'))) is True]
        status[owner] = 'native_stateless' if whole else 'host_partially_lowered'
    # A function nested in a converted one became part of its C# body (a lambda); its host code went with it.
    spans_converted = sorted((row['start'], row['end']) for row in callbacks.get('functions', [])
                             if row['start'] in converted and row.get('end') is not None)
    def nested(row):
        i = bisect_right(spans_converted, (row['start'], float('inf'))) - 1
        return i >= 0 and spans_converted[i][0] < row['start'] and row.get('end', row['start']) <= spans_converted[i][1]
    for row in callbacks.get('functions', []):
        kind = row.get('status')
        if row['start'] in status:
            continue
        if row['start'] in shells:
            status[row['start']] = 'class_shell'
        elif row['start'] in stateless:
            status[row['start']] = 'native_stateless'
        elif row['start'] in converted or nested(row):
            status[row['start']] = 'native_stateful'
        elif any(begin < row['start'] < end for begin, end in exit_spans):
            status[row['start']] = 'class_shell'
        elif kind == 'native_member' and _owner(spans, starts, row['start']) in stateful:
            status[row['start']] = 'native_stateful'
        elif kind == 'typed_body_emitted':
            status[row['start']] = 'forward_to_host'
        elif kind in ('delegate_skeleton_emitted', 'delegate_skeleton_withheld'):
            status[row['start']] = kind
        elif kind == LEGACY_SKELETON:
            status[row['start']] = 'delegate_skeleton_emitted'
        else:
            status[row['start']] = 'host_owned'
    total = callbacks.get('sourceFunctions', len(status))
    counts = Counter(status.values())
    native = counts['native_stateless'] + counts['native_stateful']

    per_class = defaultdict(Counter)
    for offset, kind in status.items():
        per_class[_owner(spans, starts, offset)][kind] += 1
    registered = sorted({s[2] for s in spans})
    all_native = [name for name in registered
                  if per_class[name] and set(per_class[name]) <= {'native_stateless', 'native_stateful', 'class_shell'}
                  and set(per_class[name]) != {'class_shell'}]
    # A class has left the host only when no host forward reaches it either.
    forwarded = set(host_forwards.values())
    exited = [name for name in all_native if name not in forwarded]

    leaves = Counter()
    own_members = defaultdict(set)
    functions_with_leaves = 0
    for row in callbacks.get('functions', []):
        rows = row.get('operationLeaves')
        if not rows:
            continue
        functions_with_leaves += 1
        script = _owner(spans, starts, row['start'])
        for leaf in rows:
            leaves[(leaf['receiver'], leaf['kind'])] += 1
            if leaf['receiver'] == 'this':
                own_members[(script, leaf['member'])].add(row['start'])
    top = sorted(own_members.items(), key=lambda item: (-len(item[1]), str(item[0])))[:40]

    files, skeleton_methods = _files(project, _document(project, LAYOUT))
    source_package = files.get('SourcePackage', {})
    instances = bindings.get('bindings') or []
    # Engine components carry dotted type names; project scripts carry their registration identity.
    script_instances = len(instances) + sum(
        1 for row in bindings.get('unmatched') or [] if '.' not in str(row.get('sourceType', '.')))

    result = dict(
        schemaVersion=1,
        sourceSha256=callbacks.get('sourceSha256'),
        definition=dict(
            native='concrete signature, receiver state on a generated C# type or none, host body replaced, '
                   'assembly does not reference the SourcePackage',
            conversionRate='native methods / source functions',
        ),
        methods=dict(
            sourceFunctions=total,
            nativeStateful=counts['native_stateful'],
            nativeStateless=counts['native_stateless'],
            conversionRate=round(native / total, 6) if total else None,
            forwardsToHost=counts['forward_to_host'],
            forwardsFromHost=len(host_forwards),
            lifecycleDirect=sum(1 for row in owners_doc.get('classes', []) for m in row.get('methods', [])
                                if m.get('kind') == 'method' and m.get('name') in LIFECYCLE),
            delegateSkeletonsEmitted=counts['delegate_skeleton_emitted'],
            delegateSkeletonsWithheld=counts['delegate_skeleton_withheld'],
            hostPartiallyLowered=counts['host_partially_lowered'],
            hostOwned=counts['host_owned'],
            classShells=counts['class_shell'],
            unaccounted=total - sum(counts.values()),
        ),
        classes=dict(
            registeredScripts=len(registered),
            registrationFrames=len(spans),
            stateNative=len(stateful & set(registered)),
            stateNativeBasis=CLASS_OWNERS if owners_doc else 'no class state has been moved to a generated C# type',
            exitedHost=len(exited),
            exitedHostScripts=exited,
            # Calls from other source code on receivers proven instances of a class that left the host: the
            # drafts call the component's method through its forward, not the host prototype.
            directCalls=sum(len(row.get('directCalls', [])) for row in owners_doc.get('classes', []) if row.get('exit')),
            # Every function native and the lifecycle calling the component directly; host forwards remain for
            # calls from other source code, so these have not exited the host.
            lifecycleNative=len(all_native),
            methodsNative=len(all_native),
            methodsNativeScripts=all_native,
        ),
        instances=dict(
            sourceComponentInstances=bindings.get('componentCount'),
            sourceScriptInstances=script_instances,
            exactScriptBindings=len(instances),
            onNativeComponents=sum(row.get('instances', 0) for row in owners_doc.get('classes', [])
                                   if row.get('state') == 'native'),
        ),
        sourcePackage=dict(files=source_package.get('files', 0), lines=source_package.get('lines', 0),
                           dynamicOccurrences=source_package.get('dynamic', 0)),
        scripts=files,
        delegateOrGenericMethodsInLayers=skeleton_methods,
        leafInventory=dict(
            functions=functions_with_leaves,
            leaves={f'{receiver}.{kind}': n for (receiver, kind), n in sorted(leaves.items())},
            distinctOwnMembers=len(own_members),
            functionsOutsideRegistrationFrames=sum(1 for row in callbacks.get('functions', [])
                                                   if _owner(spans, starts, row['start']) is None),
            topOwnMembers=[dict(script=script or OUTSIDE, member=member, functions=len(offsets))
                           for (script, member), offsets in top],
        ),
    )
    target = report or project / REPORT
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded(result))
    return result
