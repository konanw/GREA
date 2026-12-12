"""Summarize a rewrite run: per-item time, tokens and quality, measured throughput and a projection."""
import json
from pathlib import Path

from .scheduler import Run

TOKEN_KEYS = ('input_tokens', 'cached_input_tokens', 'output_tokens')


def build(run_dir, *, output=None):
    run = Run(run_dir)
    rows, totals = [], dict(agentMinutes=0.0, lines=0, mergedLines=0, **{k: 0 for k in TOKEN_KEYS})
    for item in run.plan['items']:
        entry = run.state['items'][item['id']]
        metrics = entry.get('metrics') or {}
        usage = {k: entry.get('usage', {}).get(k, 0) + entry.get('mergeUsage', {}).get(k, 0) for k in TOKEN_KEYS}
        row = dict(id=item['id'], phase=item['phase'], lines=item.get('lines', 0), status=entry['status'],
                   attempts=entry.get('attempts', 0), mergeAttempts=entry.get('mergeAttempts', 0),
                   agentMinutes=entry.get('agentMinutes', 0), usage=usage,
                   placed=metrics.get('placed'), classes=metrics.get('classes'), guidKept=metrics.get('guidKept'),
                   dynamicBefore=(metrics.get('before') or {}).get('dynamic'),
                   dynamicOutsideBoundary=metrics.get('dynamicOutsideBoundary'),
                   objectFieldsBefore=(metrics.get('before') or {}).get('objectFields'),
                   objectFieldsAfter=(metrics.get('after') or {}).get('objectFields'),
                   newFiles=metrics.get('newFiles'), changedFiles=metrics.get('changedFiles'), failures=entry.get('failures') or [])
        rows.append(row)
        if entry.get('attempts'):
            totals['agentMinutes'] += row['agentMinutes']
            totals['lines'] += item.get('lines', 0)
            for key in TOKEN_KEYS:
                totals[key] += usage[key]
        if entry['status'] == 'merged':
            totals['mergedLines'] += item.get('lines', 0)
    # The service and removal items have no planned lines; they count in time and tokens, not in the rate.
    worked = [r for r in rows if r['attempts'] and r['phase'] not in ('service', 'removal')]
    accepted = [r for r in worked if r['status'] == 'merged']
    per_kloc = round(sum(r['agentMinutes'] for r in worked) / (sum(r['lines'] for r in worked) / 1000), 1) if worked and sum(r['lines'] for r in worked) else None
    remaining = sum(i.get('lines', 0) for i in run.plan['items'] if run.state['items'][i['id']]['status'] != 'merged')
    invocations = run.state.get('invocations', [])
    wall = sum(i['endedAtUnix'] - i['startedAtUnix'] for i in invocations) / 60
    jobs = run.settings['jobs']
    projection = None
    if per_kloc:
        agent_hours = per_kloc * remaining / 1000 / 60
        projection = dict(agentHoursRemaining=round(agent_hours, 1), jobs=jobs,
                          wallHoursRemainingIfLinear=round(agent_hours / max(1, jobs), 1),
                          note='Linear in parallel agents; measured runs show whether the agent service keeps that rate.')
    phases = {}
    for row in rows:
        phase = phases.setdefault(row['phase'], dict(items=0, merged=0, failed=0, lines=0, agentMinutes=0.0))
        phase['items'] += 1
        phase['lines'] += row['lines']
        phase['agentMinutes'] = round(phase['agentMinutes'] + row['agentMinutes'], 1)
        phase['merged'] += row['status'] == 'merged'
        phase['failed'] += row['status'] in ('failed', 'merge-failed')
    summary = dict(items=len(rows), phases=phases, worked=len(worked), accepted=len(accepted),
                   firstPassAccepted=sum(1 for r in accepted if r['attempts'] == 1),
                   reworked=sum(1 for r in worked if r['attempts'] > 1),
                   failed=sum(1 for r in rows if r['status'] in ('failed', 'merge-failed')),
                   minutesPerThousandLines=per_kloc, schedulerWallMinutes=round(wall, 1),
                   totals=dict(totals, agentMinutes=round(totals['agentMinutes'], 1)),
                   linesTotal=run.plan['totals'].get('lines', 0), linesRemaining=remaining, projection=projection)
    report = dict(schemaVersion=1, contract='grea-rewrite-report/1', run=str(run.path), summary=summary, items=rows,
                  limitations=['Compilation is a static gate over one assembly; Unity import and probes decide behavior.'])
    target = Path(output) if output else run.path / 'report.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    return dict(status='ok', report=str(target), summary=summary)
