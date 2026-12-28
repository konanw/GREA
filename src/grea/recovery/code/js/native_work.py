"""Batch 5: one work package per source class for what the type-model conversion left.

A class whose state a generated component owns lists its fields and storage, the members converted to C#, and
each member still in the host with the first leaf that did not resolve; a class that left the host is ``exited``,
one fully converted but still reached through the host says why (``exitBlocked``). A class without a component lists why:
the fields no storage fits, its base, or a name conflict. Each package points at the module tasks in
``agent-work-details.json`` that cover the same source region, so an Agent works from one class at a time.
"""
from collections import Counter
import json
from pathlib import Path

from grea.recovery.io import write_json

OWNERS = 'Analysis/Code/native-class-owners.json'
TASKS = 'Analysis/Tasks/agent-work-details.json'
REPORT = 'Analysis/Tasks/native-work.json'
# The source the byte offsets in a package count in.
SOURCE = 'SourceRecovery/Code/Source/{}/Source.js'


def _document(project, path):
    file = Path(project) / path
    return json.loads(file.read_bytes()) if file.is_file() else None


def _tasks_by_script(tasks):
    """Module tasks by the script their source region registers (`...#Script@begin`)."""
    out = {}
    for task in tasks:
        tail = (task.get('sourceId') or '').rsplit('#', 1)[-1]
        script = tail.split('@', 1)[0] if '@' in tail else None
        if script:
            out.setdefault(script, []).append(task['taskId'])
    return out


def packages(owners, tasks):
    by_script = _tasks_by_script(tasks)
    rows = []
    for entry in owners.get('classes', []):
        # Each member still in the host: its first unresolved leaf, and where its function starts in the source.
        remaining = [dict(name=m['name'], kind=m['kind'], reason=m['unresolved'], **({'at': m['start']} if m.get('start') is not None else {}))
                     for m in entry.get('hostMethods', [])]
        converted = [dict(name=m['name'], kind=m['kind']) for m in entry.get('methods', [])]
        rows.append(dict(
            script=entry['script'], className=entry['className'], uuid=entry['uuid'], state=entry.get('state', 'native'),
            component=entry.get('type'), componentPath=entry.get('path'), base=entry.get('base'),
            instances=entry.get('instances', 0),
            fields=[dict(name=f['name'], storage=f['storage'], serialized=f['serialized']) for f in entry.get('fields', [])],
            converted=converted, remaining=remaining,
            status='exited' if entry.get('exit') else 'complete' if not remaining else 'partial',
            **({'exitBlocked': entry['exitBlocked']} if entry.get('exitBlocked') else {}),
            # Where other code may still reach the class (byte offsets in the source), and how the host calls a
            # class that left it: direct calls on proven receivers, methods read as values, serialized calls by name.
            **({'source': SOURCE.format(entry['sourceSha256'][:12])} if entry.get('sourceSha256') else {}),
            **{key: entry[key] for key in ('exitReferences', 'directCalls', 'methodValues', 'dispatched') if entry.get(key)},
            nextAction=('The class left the host: the lifecycle calls the C# component; review it as ordinary Unity code.'
                        if entry.get('exit') else
                        'A plain class: its methods are static C# methods on the source object, which keeps the fields. '
                        'Give it a source name, convert the remaining members, then move its fields to a C# type.'
                        if entry.get('kind') == 'record' else
                        'Every member is native; remove what keeps the class in the host (exitBlocked, exitReferences '
                        'in source), then it can leave.'
                        if not remaining else
                        'Convert the remaining members on the component; each lists the first leaf the converter could not resolve.'),
            taskIds=by_script.get(entry['script'], [])))
    for gap in owners.get('excluded', []):
        rows.append(dict(
            script=gap['script'], uuid=gap['uuid'], state='host', instances=gap.get('instances', 0),
            reasons=gap['reasons'], status='host',
            nextAction='Give the listed fields a storage the component can hold (or restructure them), then the class can move.',
            taskIds=by_script.get(gap['script'], [])))
    order = {'partial': 0, 'host': 1, 'complete': 2, 'exited': 3}
    # A whole source that stays with the source runtime has no script name.
    rows.sort(key=lambda r: (order[r['status']], r['script'] or ''))
    return rows


def write(project):
    """Write ``native-work.json`` beside the module tasks; returns the report path or None."""
    owners = _document(project, OWNERS)
    if owners is None:
        return None
    tasks = (_document(project, TASKS) or {}).get('tasks', [])
    rows = packages(owners, tasks)
    reasons = Counter(m['reason'] for r in rows for m in r.get('remaining', []))
    blocked = Counter(g['kind'] for r in rows for g in r.get('reasons', []))
    summary = dict(classes=len(rows), exited=sum(r['status'] == 'exited' for r in rows),
                   complete=sum(r['status'] == 'complete' for r in rows),
                   partial=sum(r['status'] == 'partial' for r in rows), host=sum(r['status'] == 'host' for r in rows),
                   membersConverted=sum(len(r.get('converted', [])) for r in rows),
                   membersRemaining=sum(len(r.get('remaining', [])) for r in rows),
                   remainingReasons=dict(reasons.most_common(30)), hostReasons=dict(blocked),
                   exitBlocked=dict(Counter(r['exitBlocked'].split(':')[0] for r in rows if r.get('exitBlocked')).most_common()))
    write_json(Path(project) / REPORT, dict(schemaVersion=1, summary=summary, packages=rows,
                                            sources=dict(owners=OWNERS, tasks=TASKS)))
    return REPORT
