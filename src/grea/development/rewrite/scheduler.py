"""Run the planned items phase by phase: shared services, shared layer and features, plain records, removal.

Each feature item works on its own clone of the phase base, is verified, reworked within the configured limit,
then merged into the integration copy one at a time (a merge agent resolves conflicts and compile errors).
State is saved after every transition, so an interrupted run continues where it stopped.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import traceback
import types
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grea.host.files import remove_tree
from grea.host.interactive import probe_pid
from grea.kernel.errors import fail

from . import (agents, goserver, measure, merge, plan as planning, unity_checks, unitysource, unitysource_verify,
               unityspec, workspace)

DONE = ('merged',)
FINAL = ('merged', 'failed', 'merge-failed', 'held')


class Run:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if not (self.path / 'plan.json').is_file():
            fail('REWRITE_RUN_MISSING', str(self.path), 'Not a rewrite run directory (plan.json missing)')
        self.plan = json.loads((self.path / 'plan.json').read_text(encoding='utf-8'))
        self.state = json.loads((self.path / 'state.json').read_text(encoding='utf-8'))
        self.items = {i['id']: i for i in self.plan['items']}
        self.lock = threading.RLock()
        self.merging = threading.Lock()

    @property
    def settings(self):
        return self.plan['settings']

    def save(self):
        with self.lock, merge.state_lock(self.path):
            # rewrite-apply may record an apply while the scheduler runs; those keys belong to it, so the
            # scheduler keeps whatever is on disk instead of writing back the values it loaded at start.
            try:
                disk = json.loads((self.path / 'state.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                disk = {}
            for key in merge.APPLY_STATE_KEYS:
                if key in disk:
                    self.state[key] = disk[key]
            temporary = self.path / 'state.json.tmp'
            temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
            os.replace(temporary, self.path / 'state.json')

    def update(self, item_id, **values):
        with self.lock:
            self.state['items'][item_id].update(values, updatedAtUnix=time.time())
            self.save()

    def item_dir(self, item_id):
        return self.path / 'items' / item_id


def hold(run_path):
    """Exclusive scheduler lock; a lock left by a dead process is taken over."""
    lock = Path(run_path) / 'run.lock'
    if lock.exists():
        text = lock.read_text().strip()
        alive = text.isdigit()
        if alive:
            try:
                probe_pid(int(text))
            except ProcessLookupError:
                alive = False
            except PermissionError:
                pass
        if alive:
            fail('REWRITE_RUN_ACTIVE', str(lock), f'Another scheduler (pid {text}) is running this plan')
        lock.unlink()
    lock.write_text(str(os.getpid()), newline="\n")
    return lock


def go_profile(settings):
    return settings.get('profile') == goserver.PROFILE


def spec_profile(settings):
    return settings.get('profile') in (unityspec.PROFILE, unitysource.PROFILE)


GO_PROMPTS = {'rework-prompt.md': 'rework-prompt.md', 'merge-prompt.md': 'merge-prompt.md'}


def template(name, item, settings, failures=()):
    if settings.get('profile') == unitysource.PROFILE:
        return unitysource_verify.render(item, failures, merging=name == 'merge-prompt.md')
    if spec_profile(settings):
        if name == 'rework-prompt.md' and fresh_rework(settings):
            # A new session reads the whole task again, then what the previous session left in the workspace.
            return (unityspec.render('item-prompt.md', item, settings, (), settings.get('architecture')) + '\n\n'
                    + unityspec.render('rework-continue.md', item, settings, failures, settings.get('architecture')))
        own = name if name in ('rework-prompt.md', 'merge-prompt.md') else 'item-prompt.md'
        return unityspec.render(own, item, settings, failures, settings.get('architecture'))
    if go_profile(settings):
        return goserver.render(GO_PROMPTS.get(name, 'item-prompt.md'), item, settings, failures, settings.get('architecture'))
    text = workspace.asset(name).read_text(encoding='utf-8')
    features = []
    for feature in item['features']:
        if item['kind'] == 'record':
            classes = '\n'.join(f'  - `{c["className"]}`（`{c["path"]}`，{c["lines"]} 行）' for c in feature['classes'])
            features.append(f'- 目标目录名 **{feature["name"]}**，{len(feature["classes"])} 个普通类：\n{classes}')
            continue
        if not feature['classes']:
            continue
        classes = ', '.join(f'`{c["className"]}`' for c in feature['classes'])
        features.append(f'- 功能 **{feature["name"]}**（{len(feature["classes"])} 个组件类）：{classes}')
    tween = ('工程已安装 DOTween：本功能中的 `cc.tween` 补间按改写规范的对照表改为 DOTween，并在报告中逐个列出。'
             if settings.get('tween') == 'dotween' else
             '本工程没有安装 DOTween。不要引入 DOTween 或其他新依赖；补间保留现有调用方式，并在报告中列出。')
    rendered = (text.replace('{{ITEM}}', item['id']).replace('{{FEATURES}}', '\n'.join(features) or '（无）')
            .replace('{{TWEEN_RULE}}', tween).replace('{{COMPILE}}', workspace.compile_text())
            .replace('{{FAILURES}}', '\n'.join(f'- {f}' for f in failures)))
    extra = unity_checks.prompt(item, settings)
    return rendered + ('\n\n' + extra if extra else '')


PROMPTS = dict(service='service-prompt.md', core='core-prompt.md', feature='feature-prompt.md',
               record='record-prompt.md', removal='removal-prompt.md')


def timeout(settings, item):
    """The planned limit, raised for an item larger than usual (measured: ~16 min plus 6–10 min per 1,000 lines);
    the removal item works across the whole project and gets six hours."""
    if go_profile(settings) or spec_profile(settings):
        return max(item.get('timeoutMinutes') or settings['timeoutMinutes'], 360 if item['kind'] == 'removal' else 0)
    if item['kind'] == 'removal':
        return max(settings['timeoutMinutes'], 360)
    return max(settings['timeoutMinutes'], int(30 + item.get('lines', 0) * 0.015))


def fresh_rework(settings):
    """Rework in a new agent session instead of resuming the old one: a resumed session re-reads its whole history
    on every tool call, which made rework turns cost as much input as all first turns together."""
    return settings.get('reworkSession', 'resume') == 'fresh'


def agent_choice(settings, item):
    """Model and reasoning effort for one item; an item may override the run's settings (for a comparison batch)."""
    return item.get('model') or settings.get('model'), item.get('effort') or settings.get('effort')


def item_agent(settings, item):
    """The agent CLI profile for one item: an item may name its own ('codex' or a JSON profile) for a comparison."""
    return item.get('agent') or settings['agent']


SELF_CHECK = """\
\"\"\"Run the scheduler's checks on this workspace before you finish (same checks, compile included).\"\"\"
import json, os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
config = json.load(open(os.path.join(here, 'self-check.json'), encoding='utf-8'))
code = ('import json, sys; from grea.development.rewrite import scheduler; '
        'r = scheduler.check_item(sys.argv[1], sys.argv[2], sys.argv[3]); print(json.dumps(r, ensure_ascii=False))')
env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
done = subprocess.run([config['python'], '-c', code, config['run'], config['item'], os.path.dirname(here)],
                      capture_output=True, text=True, env=env)
if done.returncode != 0:
    sys.stdout.write(done.stdout + done.stderr)
    sys.exit('自检无法运行（见上方输出），请按 RULES.md 手动核对后在报告中说明。')
result = json.loads(done.stdout.strip().splitlines()[-1])
if result['failures']:
    print('自检未通过：')
    for failure in result['failures']:
        print('- ' + failure)
    sys.exit(1)
print('自检通过。' + (' ' + result['summary'] if result.get('summary') else ''))
"""


def install_self_check(run, item, work):
    """Give the agent the scheduler's own checks as `python3 GreaRewrite/self_check.py` (excluded from the patch)."""
    target = Path(work) / 'GreaRewrite'
    if not target.is_dir():
        return
    (target / 'self_check.py').write_text(SELF_CHECK, encoding='utf-8', newline="\n")
    (target / 'self-check.json').write_text(json.dumps(dict(python=sys.executable, run=str(run.path), item=item['id']),
                                                       ensure_ascii=False), encoding='utf-8', newline="\n")


def check_item(run_dir, item_id, work=None):
    """The scheduler's checks on one workspace without changing the run state (agent self-check, manual review)."""
    run = Run(run_dir)
    item = run.items.get(item_id)
    if item is None:
        fail('REWRITE_ITEM_UNKNOWN', item_id, 'No such item in the plan')
    work = Path(work) if work else run.item_dir(item_id) / 'work'
    metrics, failures = measure_item(run, work, item)
    budget = metrics.get('legacyBudget')
    quality = metrics.get('quality') or {}
    parts = []
    if budget:
        parts.append(f'遗留预算 {budget["used"]}/{budget["lines"]} 行')
    if 'variantShare' in quality:
        parts.append(f'变体占比 {quality["variantShare"]:.1%}')
    return dict(item=item_id, failures=failures, summary='，'.join(parts), metrics=metrics)


def agent_turns(run, item, work, logs, first_prompt, check):
    """Run the agent, check, and rework until the check passes or the attempt limit is reached."""
    settings, prof = run.settings, agents.profile(item_agent(run.settings, item))
    entry = run.state['items'][item['id']]
    prompt, failures = first_prompt, None
    carried = entry.get('carriedFailures')
    if carried and Path(work).is_dir():
        # Evidence found after the merge (the startup smoke) that the static checks cannot see.
        run.update(item['id'], carriedFailures=None)
        prompt, failures = template('rework-prompt.md', item, settings, carried), carried
    elif entry.get('attempts') and Path(work).is_dir():
        failures = check()
        if not failures:
            return []
        prompt = template('rework-prompt.md', item, settings, ['上一轮在完成前中断。'] + failures)
    while True:
        attempts = entry.get('attempts', 0)
        if attempts > settings['reworkLimit'] + entry.get('smokeFailures', 0):
            return failures or ['超过返工次数上限。']
        run.update(item['id'], status='running', attempts=attempts + 1,
                   startedAtUnix=entry.get('startedAtUnix') or time.time())
        model, effort = agent_choice(settings, item)
        install_self_check(run, item, work)
        record = agents.launch(prof, work, logs, prompt, model=model, effort=effort,
                               thread=None if fresh_rework(settings) else entry.get('thread'),
                               timeout_minutes=timeout(settings, item), idle_minutes=settings['idleMinutes'])
        usage = dict(entry.get('usage', {}))
        for key, value in record['usage'].items():
            usage[key] = usage.get(key, 0) + value
        run.update(item['id'], thread=record['thread'] if prof.get('resume') else None, usage=usage, model=model, effort=effort,
                   agent=str(item_agent(settings, item)),
                   agentMinutes=round(entry.get('agentMinutes', 0) + record['minutes'], 2), lastExit=record['exitCode'],
                   lastReason=record['reason'])
        failures = check()
        if not failures:
            return []
        if record['reason'] and record['reason'].startswith('launch-error'):
            return [f'无法启动 Agent：{record["reason"]}']
        prompt = template('rework-prompt.md', item, settings, failures)


def execute(run, item, phase_base):
    """Rewrite one item on its own clone, verify it, then merge it."""
    item_id = item['id']
    folder = run.item_dir(item_id)
    work = folder / 'work'
    if not work.is_dir():
        workspace.clone(phase_base, work)
    if run.settings.get('profile') == unitysource.PROFILE and not run.state['items'][item_id]['attempts']:
        unitysource.seed(work, item)
    if go_profile(run.settings):
        goserver.link_externals(run.settings, work)
    result = {}

    def check():
        current_run, current = latest(run, item)
        metrics, failures = measure_item(current_run, work, current)
        result.update(metrics=metrics)
        (folder / 'verify.json').write_text(json.dumps(dict(metrics=metrics, failures=failures), ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        return failures

    run.update(item_id, status='running')
    failures = agent_turns(run, item, work, folder / 'logs', template(PROMPTS.get(item['kind'], 'item-prompt.md'), item, run.settings), check)
    if failures:
        run.update(item_id, status='failed', failures=failures, metrics=result.get('metrics'))
        return
    if latest(run, item)[1].get('hold'):
        # A held item (one side of a comparison) waits for review; rewrite-verify merges the chosen one.
        run.update(item_id, status='held', failures=[], metrics=result.get('metrics'), verifiedAtUnix=time.time())
        return
    run.update(item_id, status='verified', failures=[], metrics=result.get('metrics'), verifiedAtUnix=time.time())
    with run.merging:
        integrate(run, item, work)


def latest(run, item):
    """The settings and item as plan.json has them now. The agent's self-check reads the plan from disk, so a plan edited
    while the scheduler runs must reach the scheduler's own checks too, or the two disagree and the rework turn chases a
    failure the agent can no longer see."""
    try:
        plan = json.loads((run.path / 'plan.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return run, item
    current = next((i for i in plan.get('items', []) if i.get('id') == item['id']), item)
    return types.SimpleNamespace(path=run.path, settings=plan.get('settings', run.settings), plan=plan), current


def measure_item(run, work, item):
    if spec_profile(run.settings):
        settings = dict(run.settings, diagnosticsCache=str(run.path / 'diagnostics'))
        metrics, failures = unityspec.measure(work, item, settings)
        if run.settings.get('profile') == unitysource.PROFILE:
            failures.extend(unitysource_verify.problems(work, item, run))
    elif go_profile(run.settings):
        return goserver.measure(work, item, run.settings)
    else:
        metrics, failures = measure.measure(work, item, run.settings)
    extra, findings = unity_checks.check(work, item, run.settings)
    metrics.update(extra)
    return metrics, failures + findings


def guarded(run, item, base):
    try:
        execute(run, item, base)
    except Exception as error:  # one broken item must not stop the other agents
        run.update(item['id'], status='failed', failures=[f'调度错误：{type(error).__name__}: {error}'],
                   traceback=traceback.format_exc()[-4000:])


def merge_problems(run, item, integration):
    """Compile problems of the integration, then (for a typed residue item) its typed checks on the integration:
    a merge agent fixing a conflict must not bring back what the item removed, such as a deleted coercion helper."""
    if item.get('gate') == 'scoped' and spec_profile(run.settings):
        # The tree does not compile yet: the merge keeps the item's scope clean and adds no error elsewhere.
        from . import diagnostics
        found = [f'冲突文件：{p}' for p in merge.conflicts(integration)]
        if not found:
            gated, found = diagnostics.regressions(integration, list(item['scope']) + list(item.get('shared', [])),
                                                   run.path / 'diagnostics')
            run.scoped_counts = gated if not found else None
        if not found:
            found = measure.assembly_folder_problems(integration)
        if not found and run.settings.get('profile') == unitysource.PROFILE:
            found = unitysource_verify.problems(integration, item, run, merging=True)
        if not found and item.get('residue'):
            found = unityspec.quality(integration, item, run.settings)[1]
    else:
        found = merge.problems(integration, run.settings)
        if not found and spec_profile(run.settings):
            found = measure.assembly_folder_problems(integration)
        if not found and spec_profile(run.settings) and item.get('residue'):
            found = unityspec.quality(integration, item, run.settings)[1]
    if not found and not go_profile(run.settings) and (item.get('liftedResidue') or item.get('serializedLayout')):
        current_run, current = latest(run, item)
        found = unity_checks.check(integration, current, current_run.settings)[1]
    return found


def integrate(run, item, work):
    _, item = latest(run, item)
    integration = run.path / 'integration'
    merge.reset(integration)  # discard a merge an interrupted run left half applied; merges are commits
    folder = run.item_dir(item['id'])
    patch_file = folder / 'change.patch'
    merge.patch(work, patch_file)
    records = merge.structured_files(work)
    if not patch_file.read_text(encoding='utf-8').strip() and not records:
        run.update(item['id'], status='merge-failed', failures=['改写项没有任何改动。'])
        return
    applied, message = merge.apply_patch(integration, patch_file) if patch_file.read_text(encoding='utf-8').strip() else (True, '')
    if not applied and not merge.conflicts(integration):
        merge.reset(integration)
        run.update(item['id'], status='merge-failed', failures=['补丁无法应用到集成副本：' + message])
        return
    unmerged = merge.merge_structured(work, integration, folder)
    conflicted = [path for path, _ in unmerged]
    found = [f'结构化合并失败：{message}' for _, message in unmerged] + merge_problems(run, item, integration)
    if found:
        entry = run.state['items'][item['id']]
        run.update(item['id'], status='merging', mergeNotes=[message] if not applied else [])
        prof = agents.profile(run.settings['agent'])
        for attempt in range(run.settings['reworkLimit'] + 1):
            prompt = template('merge-prompt.md', item, run.settings, found)
            record = agents.launch(prof, integration, folder / 'merge-logs', prompt, model=run.settings.get('model'),
                                   effort=run.settings.get('effort'), timeout_minutes=run.settings['timeoutMinutes'],
                                   idle_minutes=run.settings['idleMinutes'])
            usage = dict(entry.get('mergeUsage', {}))
            for key, value in record['usage'].items():
                usage[key] = usage.get(key, 0) + value
            run.update(item['id'], mergeUsage=usage, mergeAttempts=attempt + 1)
            # A structured conflict stays open until the item's version is merged in or a resolution note explains
            # the value kept; an agent that failed or was stopped does not count as having resolved anything.
            found = [f'结构化冲突未解决：{p}（合并本项版本后仍有改动，且没有 {merge.SIDECARS}/{p}.resolution.md）'
                     for p in merge.unresolved_structured(work, integration, conflicted)]
            if record.get('exitCode') not in (0, None) or record.get('reason'):
                found.append(f'合并 Agent 未正常结束（exitCode={record.get("exitCode")}，reason={record.get("reason")}）')
            found += merge_problems(run, item, integration)
            if not found:
                break
        if found:
            merge.reset(integration)
            run.update(item['id'], status='merge-failed', failures=found)
            return
    explained = [p for p in conflicted if merge.resolution_note(integration, p).is_file()]
    if not merge.staged_changes(integration) and not explained:
        merge.reset(integration)
        run.update(item['id'], status='merge-failed', failures=['合并后集成副本没有任何改动：本项的修改全部丢失，且没有解决记录说明原因。'])
        return
    before = workspace.head(integration)
    commit = merge.commit(integration, f'合并改写项 {item["id"]}')
    if item.get('gate') == 'scoped' and getattr(run, 'scoped_counts', None):
        from . import diagnostics
        diagnostics.remember(run.path / 'diagnostics', commit, run.scoped_counts)
        run.scoped_counts = None
    with run.lock:
        run.state['merged'].append(item['id'])
        if smoke_settings(run.settings):
            smoke = run.state.setdefault('smoke', {})
            smoke.setdefault('good', before)
            smoke.setdefault('pending', []).append(item['id'])
    run.update(item['id'], status='merged', mergedCommit=commit, mergedAtUnix=time.time())
    if not smoke_settings(run.settings) and not run.settings.get('keepMergedWork'):
        release_work(run.item_dir(item['id']))
    settle_smoke(run)


def release_work(folder):
    """Delete a merged item's clone (a full workspace per item fills the disk on large runs). The report is kept
    beside change.patch, logs and verify.json. A run with a startup smoke keeps clones: a failed smoke sends the
    merged items back to their agents in the same clone; `keepMergedWork` in the plan settings keeps them too."""
    work = folder / 'work'
    if not work.is_dir():
        return
    report = work / 'GreaRewrite' / 'REPORT.md'
    if report.is_file() and not (folder / 'REPORT.md').exists():
        shutil.copy2(report, folder / 'REPORT.md')
    remove_tree(work, ignore_errors=True)


def smoke_settings(settings):
    smoke = settings.get('smoke') or {}
    return smoke if smoke.get('command') else None


SMOKE_UNAVAILABLE = 3


def run_smoke(run, commit):
    """Run the project's startup smoke on an integration commit. The command gets the integration repository and
    commit in GREA_SMOKE_REPO / GREA_SMOKE_COMMIT, runs from the run directory and exits 0 when the game starts.
    Exit code 3 means the smoke itself could not run (a locked data folder, a missing Editor): that is no verdict
    on the commit, so the scheduler stops instead of sending the merged items back to their agents."""
    spec = smoke_settings(run.settings)
    logs = run.path / 'smoke'
    logs.mkdir(exist_ok=True)
    runs = run.state.setdefault('smokeRuns', [])
    log = logs / f'{len(runs) + 1:04d}-{commit[:10]}.log'
    env = dict(os.environ, GREA_SMOKE_REPO=str(run.path / 'integration'), GREA_SMOKE_COMMIT=commit)
    started = time.time()
    try:
        result = subprocess.run(spec['command'], cwd=str(run.path), env=env, capture_output=True, text=True,
                                timeout=int(spec.get('timeoutMinutes') or 30) * 60)
        ok, output = result.returncode == 0, result.stdout + result.stderr
    except subprocess.TimeoutExpired as error:
        ok, output = False, f'smoke timeout after {spec.get("timeoutMinutes") or 30} minutes\n{error.stdout or ""}'
    except OSError as error:
        ok, output = False, f'smoke command could not start: {error}'
    else:
        if result.returncode == SMOKE_UNAVAILABLE:
            ok = None
    log.write_text(output, encoding='utf-8', newline="\n")
    with run.lock:
        runs.append(dict(commit=commit, ok=ok, log=str(log), minutes=round((time.time() - started) / 60, 2),
                         atUnix=time.time()))
        run.save()
    return ok, '\n'.join(output.strip().splitlines()[-30:]), log


def settle_smoke(run, force=False):
    """Smoke the integration once a batch of merges is in (or at the end of a phase). When it fails, return to the
    last good commit and re-apply the batch one merge at a time with a smoke each; a merge that still fails goes
    back to its agent with the smoke output. Called with run.merging held."""
    spec = smoke_settings(run.settings)
    smoke = run.state.get('smoke') or {}
    pending = list(smoke.get('pending') or [])
    if not spec or not pending or (not force and len(pending) < int(spec.get('every') or 8)):
        return
    if smoke.get('unavailable') and not force:
        return
    integration = run.path / 'integration'
    start = workspace.head(integration)
    ok, tail, log = run_smoke(run, start)
    if ok is None:
        return smoke_unavailable(run, integration, start, log)
    smoke.pop('unavailable', None)
    if ok:
        with run.lock:
            smoke.update(good=workspace.head(integration), pending=[])
            run.save()
        return
    good = smoke['good']
    workspace.git(integration, 'reset', '--quiet', '--hard', good)
    for item_id in pending:
        commit = run.state['items'][item_id]['mergedCommit']
        picked = workspace.git(integration, 'cherry-pick', '--allow-empty', commit, check=False)
        if picked.returncode != 0:
            workspace.git(integration, 'cherry-pick', '--abort', check=False)
            workspace.git(integration, 'reset', '--quiet', '--hard', good)
            smoke_failed(run, item_id, ['合并后重新应用时与之前的改写项冲突（同批中有改写项未通过启动冒烟）：'
                                        + (picked.stdout + picked.stderr).strip()[-1500:]])
            continue
        if len(pending) > 1:
            ok, tail, log = run_smoke(run, workspace.head(integration))
            if ok is None:
                return smoke_unavailable(run, integration, start, log)
        if ok:
            good = workspace.head(integration)
            run.update(item_id, mergedCommit=good)
            continue
        workspace.git(integration, 'reset', '--quiet', '--hard', good)
        smoke_failed(run, item_id, [f'合并后 Unity 启动冒烟失败（日志 {log}）。冒烟输出末尾：\n{tail}'])
    with run.lock:
        smoke.update(good=good, pending=[])
        run.save()


def smoke_unavailable(run, integration, head, log):
    """The smoke could not run: no verdict on any merge. The integration copy goes back to where the settle started
    and the merges stay pending; the scheduler stops at the end of the phase (see execute_all)."""
    workspace.git(integration, 'cherry-pick', '--abort', check=False)
    workspace.git(integration, 'reset', '--quiet', '--hard', head)
    with run.lock:
        run.state['smoke']['unavailable'] = str(log)
        run.save()


def smoke_failed(run, item_id, failures):
    with run.lock:
        if item_id in run.state['merged']:
            run.state['merged'].remove(item_id)
    entry = run.state['items'][item_id]
    count = entry.get('smokeFailures', 0) + 1
    status = 'smoke-failed' if count <= run.settings['reworkLimit'] else 'failed'
    run.update(item_id, status=status, failures=failures, carriedFailures=failures, smokeFailures=count,
               mergedCommit=None)


def removal(run, item):
    """The removal item works directly on the integration copy; its result is committed there."""
    integration = run.path / 'integration'
    folder = run.item_dir(item['id'])
    folder.mkdir(parents=True, exist_ok=True)
    result = {}

    def check():
        current_run, current = latest(run, item)
        metrics, failures = measure_item(current_run, integration, current)
        result.update(metrics=metrics)
        (folder / 'verify.json').write_text(json.dumps(dict(metrics=metrics, failures=failures), ensure_ascii=False, indent=1),
                                            encoding='utf-8', newline="\n")
        return failures

    run.update(item['id'], status='running')
    failures = agent_turns(run, item, integration, folder / 'logs', template(PROMPTS['removal'], item, run.settings), check)
    if failures:
        # The uncommitted work stays in the integration copy for inspection and the next rework.
        run.update(item['id'], status='failed', failures=failures, metrics=result.get('metrics'))
        return
    commit = merge.commit(integration, f'改写项 {item["id"]}：移除遗留层')
    run.state['merged'].append(item['id'])
    run.update(item['id'], status='merged', metrics=result.get('metrics'), mergedCommit=commit,
               needsUnityVerification=not go_profile(run.settings), mergedAtUnix=time.time())


def phase_base(run, phase):
    """Every item of a phase starts from the integration result at the start of that phase."""
    with run.lock:
        known = run.state['phaseBases'].get(phase)
        if known and Path(known['path']).is_dir():
            return Path(known['path'])
        path = run.path / 'phases' / phase
        if path.exists():
            remove_tree(path)
        workspace.clone(run.path / 'integration', path)
        if go_profile(run.settings):
            goserver.link_externals(run.settings, path)
        run.state['phaseBases'][phase] = dict(path=str(path), commit=workspace.head(path), createdAtUnix=time.time())
        run.save()
        return path


def execute_all(run_dir, *, jobs=None, only=(), limit=None, phase=None, continue_on_failure=False):
    run = Run(run_dir)
    lock = hold(run.path)
    try:
        for name in {str(run.settings['agent'])} | {str(i['agent']) for i in run.plan['items'] if i.get('agent')}:
            if not agents.available(agents.profile(name)):
                fail('REWRITE_AGENT_UNAVAILABLE', name, 'The agent CLI is not on PATH')
        jobs = jobs or run.settings['jobs']
        started = time.time()
        smoke = run.state.get('smoke')
        if smoke_settings(run.settings) and smoke is not None and not smoke.get('pending'):
            # Commits made on the integration copy between runs (acceptance fixes) are part of the good state:
            # a later smoke failure must return here, not to the commit before them.
            smoke['good'] = workspace.head(run.path / 'integration')
            run.save()
        budget = limit
        source_profile = run.settings.get('profile') == unitysource.PROFILE
        earlier_ready = True
        for current in run.plan.get('phases') or planning.PHASES:
            members = [i for i in run.plan['items'] if i['phase'] == current]
            if source_profile and not earlier_ready and (current == 'removal' or not continue_on_failure):
                break
            if phase and current != phase:
                earlier_ready &= all(run.state['items'][i['id']]['status'] == 'merged' for i in members)
                continue
            todo = [i for i in members if run.state['items'][i['id']]['status'] not in FINAL and (not only or i['id'] in only)]
            if current == 'removal' and todo and not source_profile:
                earlier = [i for i in run.plan['items'] if i['phase'] != 'removal']
                if any(run.state['items'][i['id']]['status'] != 'merged' for i in earlier):
                    break
                removal(run, todo[0])
                continue
            if budget is not None:
                todo, budget = todo[:budget], budget - len(todo[:budget])
            while todo or (smoke_settings(run.settings) and (run.state.get('smoke') or {}).get('pending')):
                if todo:
                    base = phase_base(run, current)
                    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
                        for future in [pool.submit(guarded, run, item, base) for item in todo]:
                            future.result()
                # Also settles merges an earlier invocation left unsmoked (it stopped before its smoke ran).
                with run.merging:
                    settle_smoke(run, force=True)
                blocked = (run.state.get('smoke') or {}).get('unavailable')
                if blocked:
                    fail('REWRITE_SMOKE_UNAVAILABLE', blocked, 'The startup smoke could not run (exit 3). Merged items '
                         'and the integration copy are kept and the smoke stays pending; fix the environment and rerun.')
                # Items the startup smoke sent back are reworked from their own workspaces in the same phase.
                todo = [i for i in members if run.state['items'][i['id']]['status'] == 'smoke-failed'
                        and (not only or i['id'] in only)]
            unfinished = [i['id'] for i in members if run.state['items'][i['id']]['status'] != 'merged']
            earlier_ready &= not unfinished
            if unfinished and not continue_on_failure:
                break
            if budget == 0:
                break
        run.state.setdefault('invocations', []).append(dict(startedAtUnix=started, endedAtUnix=time.time(), jobs=jobs))
        run.save()
    finally:
        lock.unlink(missing_ok=True)
    return status(run.path)


def status(run_dir):
    run = Run(run_dir)
    counts = {}
    for entry in run.state['items'].values():
        counts[entry['status']] = counts.get(entry['status'], 0) + 1
    active = [dict(id=k, attempts=v.get('attempts'), minutes=round((time.time() - v['startedAtUnix']) / 60, 1))
              for k, v in run.state['items'].items() if v['status'] in ('running', 'merging') and v.get('startedAtUnix')]
    failed = {k: v.get('failures') for k, v in run.state['items'].items() if v['status'] in ('failed', 'merge-failed')}
    held = sorted(k for k, v in run.state['items'].items() if v['status'] == 'held')
    total = len(run.state['items'])
    done = counts.get('merged', 0)
    lock = run.path / 'run.lock'
    result = dict(status='ok' if done == total else 'partial', run=str(run.path), items=total, counts=counts,
                  active=active, failed=failed, held=held, schedulerRunning=lock.exists(),
                  next=None if done == total else _next(run, counts))
    if run.settings.get('profile') == unityspec.PROFILE and (run.path / 'integration').is_dir():
        gaps = unityspec.uncovered(run.path / 'integration', [i for i in run.plan['items'] if i['phase'] != 'superseded'])
        result['uncovered'] = gaps
        if unityspec.restricted_rules(run.settings):
            result['restricted'] = unityspec.restricted(run.path / 'integration', run.settings)
        if gaps['modules'] or gaps['wiring']:
            result['status'] = 'partial'
            result['next'] = ('Legacy code outside every item scope: add items for these folders (uncovered.modules) and '
                              'give the wiring files an owner (uncovered.wiring) before closing the round.')
    return result


def _next(run, counts):
    if counts.get('failed') or counts.get('merge-failed'):
        return 'Inspect failed items (items/<id>/verify.json, logs), then rerun with --item <id> after resetting it, or rewrite it by hand.'
    removal_entry = run.state['items'].get('R001-LegacyRemoval', {})
    if removal_entry.get('status') == 'merged':
        return 'Apply the integration copy to the project and run the full Unity probes.'
    return 'Run grea code rewrite-run --run <run> to continue.'


def verify_item(run_dir, item_id):
    """Re-check one item's workspace with the run's own profile and merge it when every check passes."""
    run = Run(run_dir)
    item = run.items.get(item_id)
    work = run.item_dir(item_id) / 'work'
    if item is None or not work.is_dir():
        return dict(status='blocked', reason='unknown item or no workspace', item=item_id)
    lock = hold(run.path)
    try:
        metrics, failures = measure_item(run, work, item)
        (run.item_dir(item_id) / 'verify.json').write_text(
            json.dumps(dict(metrics=metrics, failures=failures), ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        run.update(item_id, metrics=metrics, failures=failures)
        if not failures and run.state['items'][item_id]['status'] in ('failed', 'verified', 'merge-failed', 'held'):
            run.update(item_id, status='verified', verifiedAtUnix=time.time())
            with run.merging:
                integrate(run, item, work)
    finally:
        lock.unlink(missing_ok=True)
    return dict(status='ok' if not failures else 'partial', item=item_id, failures=failures, metrics=metrics,
                state=run.state['items'][item_id]['status'])


def reset_item(run_dir, item_id):
    run = Run(run_dir)
    if item_id not in run.items:
        fail('REWRITE_ITEM_UNKNOWN', item_id, 'No such item in the plan')
    entry = run.state['items'][item_id]
    if entry['status'] == 'merged':
        fail('REWRITE_ITEM_MERGED', item_id, 'A merged item cannot be reset')
    folder = run.item_dir(item_id)
    if folder.exists():
        archive = run.path / 'items' / f'{item_id}.reset-{int(time.time())}'
        folder.rename(archive)
    run.state['items'][item_id] = dict(status='pending', attempts=0)
    run.save()
    return dict(status='ok', item=item_id)


def follow_up(run_dir, after, item_id, goal, title=None, scope=None, read=None):
    """Add a rework item behind a merged one, in the same phase, from evidence found after the merge (Unity
    acceptance). The phase base is dropped so the new item starts from the current integration commit. The
    rework keeps the base item's agent but not its review hold: a held comparison item's follow-up merges
    on its own once its checks pass."""
    run = Run(run_dir)
    hold(run.path).unlink()  # refuse while a scheduler holds the run
    if after not in run.items:
        fail('REWRITE_ITEM_UNKNOWN', after, 'No such item in the plan')
    if item_id in run.items:
        fail('REWRITE_ITEM_EXISTS', item_id, 'Item id already used')
    state = run.state['items'].get(after, {}).get('status')
    if state not in (*DONE, 'held'):
        fail('REWRITE_ITEM_NOT_MERGED', after, f'A rework follows a merged item; this one is {state or "pending"}')
    base = run.items[after]
    item = dict(base, id=item_id, title=title or f'{base.get("title") or after}（返工）', goal=goal,
                scope=list(scope or base.get('scope') or []), read=list(read or base.get('read') or []))
    if run.settings.get('profile') == unitysource.PROFILE:
        index = run.plan['sourceIndex']
        item['read'] = [index] + [p for p in item['read'] if p != index]
        item['foundation'] = False
    item.pop('lines', None)
    item.pop('hold', None)
    items = run.plan['items']
    items.insert(items.index(base) + 1, item)
    totals = run.plan.setdefault('totals', {}).setdefault('items', {})
    totals[item['phase']] = totals.get(item['phase'], 0) + 1
    (run.path / 'plan.json').write_text(json.dumps(run.plan, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    run.state['items'][item_id] = dict(status='pending', attempts=0)
    stale = run.state['phaseBases'].pop(item['phase'], None)
    run.save()
    if stale and Path(stale['path']).is_dir():
        remove_tree(stale['path'])
    return dict(status='ok', item=item_id, phase=item['phase'], after=after)


def resolve(run_dir, item_id, commit, note):
    """Mark an item merged whose result was applied by hand on the integration copy (for example after an
    agent's diagnosis), so its phase can finish."""
    run = Run(run_dir)
    hold(run.path).unlink()
    if item_id not in run.items:
        fail('REWRITE_ITEM_UNKNOWN', item_id, 'No such item in the plan')
    full = workspace.git(run.path / 'integration', 'rev-parse', '--verify', commit + '^{commit}', check=False)
    if full.returncode != 0:
        fail('REWRITE_COMMIT_UNKNOWN', commit, 'Commit is not in the integration copy')
    run.update(item_id, status='merged', mergedCommit=full.stdout.strip(), mergedAtUnix=time.time(), failures=[],
               resolvedByHand=note)
    with run.lock:
        if item_id not in run.state['merged']:
            run.state['merged'].append(item_id)
        run.save()
    return dict(status='ok', item=item_id, mergedCommit=full.stdout.strip())
