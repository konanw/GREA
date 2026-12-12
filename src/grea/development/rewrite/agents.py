"""Launch an external coding-agent CLI on one workspace with a wall-clock and a no-progress budget.

A profile is a command template. `{work}`, `{last}`, `{prompt}` (prompt file), `{model}`, `{effort}` and
`{thread}` are substituted; arguments containing an unset placeholder are dropped together with the option
before them when that option is listed in `optional`. The prompt is passed on stdin unless the template uses
`{prompt}`. The thread id for resuming and the token usage are read from the JSON event stream.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

from grea.kernel.errors import fail

CODEX = dict(
    name='codex',
    start=['codex', 'exec', '-m', '{model}', '-c', 'model_reasoning_effort="{effort}"', '-s', 'workspace-write',
           '-C', '{work}', '--skip-git-repo-check', '--json', '-o', '{last}', '-'],
    resume=['codex', 'exec', 'resume', '{thread}', '-m', '{model}', '-c', 'model_reasoning_effort="{effort}"',
            '-c', 'sandbox_mode="workspace-write"', '--skip-git-repo-check', '--json', '-o', '{last}', '-'],
    optional=['-m', '-c'],
    thread=dict(type='thread.started', field='thread_id'),
    usage=dict(type='turn.completed', field='usage'),
)
PLACEHOLDER = re.compile(r'\{(\w+)\}')


def profile(agent):
    if agent in (None, '', 'codex'):
        return CODEX
    path = Path(agent)
    if not path.is_file():
        fail('REWRITE_AGENT_PROFILE', str(agent), "Agent must be 'codex' or a JSON profile file")
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value.get('start'), list) or not value['start']:
        fail('REWRITE_AGENT_PROFILE', str(path), 'Agent profile needs a non-empty "start" command list')
    return dict(dict(optional=[], resume=None, thread=None, usage=None), **value)


def render(template, values, optional):
    command = []
    for word in template:
        names = PLACEHOLDER.findall(word)
        if any(values.get(n) in (None, '') for n in names):
            if command and command[-1] in optional:
                command.pop()
            continue
        command.append(PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), word))
    return command


def available(prof):
    return shutil.which(prof['start'][0]) is not None or Path(prof['start'][0]).is_file()


def read_events(path, prof):
    thread, usage = None, {}
    if not path.is_file():
        return thread, usage
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        spec = prof.get('thread')
        if spec and event.get('type') == spec['type'] and event.get(spec['field']):
            thread = event[spec['field']]
        spec = prof.get('usage')
        if spec and event.get('type') == spec['type'] and isinstance(event.get(spec['field']), dict):
            for key, number in event[spec['field']].items():
                if isinstance(number, (int, float)):
                    usage[key] = usage.get(key, 0) + number
    return thread, usage


def stop(process):
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig) if hasattr(os, 'killpg') else process.terminate()
        except (ProcessLookupError, PermissionError, OSError):
            return
        try:
            process.wait(timeout=10)
            return
        except subprocess.TimeoutExpired:
            continue


def launch(prof, work, logs, prompt, *, model=None, effort=None, thread=None, timeout_minutes=120, idle_minutes=20):
    """Run one agent turn (fresh, or resumed when `thread` is given and the profile supports it)."""
    logs = Path(logs)
    logs.mkdir(parents=True, exist_ok=True)
    attempt = len(list(logs.glob('attempt-*.json')))
    prompt_file = logs / f'prompt-{attempt}.md'
    prompt_file.write_text(prompt, encoding='utf-8', newline="\n")
    last = logs / f'last-{attempt}.txt'
    template = prof['resume'] if thread and prof.get('resume') else prof['start']
    values = dict(work=str(work), last=str(last), prompt=str(prompt_file), model=model, effort=effort, thread=thread)
    command = render(template, values, prof.get('optional', []))
    stdin_prompt = not any('{prompt}' in w for w in template)
    events = logs / f'events-{attempt}.jsonl'
    record = dict(attempt=attempt, command=command, resumed=bool(thread and prof.get('resume')), startedAtUnix=time.time())
    reason, code = None, None
    started = time.monotonic()
    with events.open('wb') as out, (logs / f'stderr-{attempt}.txt').open('wb') as err:
        try:
            process = subprocess.Popen(command, cwd=str(work), stdin=subprocess.PIPE if stdin_prompt else subprocess.DEVNULL,
                                       stdout=out, stderr=err, start_new_session=True)
        except OSError as error:
            reason = 'launch-error:' + type(error).__name__
            process = None
        if process is not None:
            if stdin_prompt:
                try:
                    process.stdin.write(prompt.encode('utf-8')); process.stdin.close()
                except OSError:
                    pass
            size, progressed = 0, time.monotonic()
            while True:
                try:
                    code = process.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                now = time.monotonic()
                current = events.stat().st_size + (logs / f'stderr-{attempt}.txt').stat().st_size
                if current != size:
                    size, progressed = current, now
                if now - started > timeout_minutes * 60:
                    reason = 'timeout'; stop(process); break
                if now - progressed > idle_minutes * 60:
                    reason = 'no-progress'; stop(process); break
            if code is None:
                code = process.poll()
    new_thread, usage = read_events(events, prof)
    record.update(exitCode=code, reason=reason, minutes=round((time.monotonic() - started) / 60, 2),
                  thread=new_thread or thread, usage=usage,
                  lastMessage=last.read_text(encoding='utf-8', errors='replace')[-2000:] if last.is_file() else None)
    (logs / f'attempt-{attempt}.json').write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    return record
