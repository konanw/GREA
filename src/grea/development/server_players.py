"""Run a game's players without anybody in front of them, and write what happened for people to read.

The players themselves are a Go program of the game on the framework package players. This module builds and runs it,
measures the machine beside it and turns the report into a page.
"""
import json
import os
import platform
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from grea.host.provider_tools import executable_or_install
from grea.kernel.io import write_json

from .payload import promote
from .server_module import offline_environment

OPTION = re.compile(r'[a-z][a-z0-9-]*')
PACKAGE = re.compile(r'\./[A-Za-z0-9_][A-Za-z0-9_./-]*')


def options(pairs, known):
    """The game's own options, given as NAME=VALUE."""
    out = []
    for pair in pairs or ():
        name, separator, value = pair.partition('=')
        if not separator or not OPTION.fullmatch(name):
            raise ValueError(f'--set takes NAME=VALUE, not {pair!r}')
        if name in known:
            raise ValueError(f'--set {name} is an option of this command: use --{name}')
        out.append(f'-{name}={value}')
    return out


def build(project, package, folder):
    root = Path(project).expanduser().resolve()
    if not (root / 'go.mod').is_file():
        raise ValueError('Expected a Go module at --project')
    if not PACKAGE.fullmatch(package) or '..' in package or not (root / package).is_dir():
        raise ValueError(f'{package} is no package folder of {root}')
    program = Path(folder) / ('players.exe' if os.name == 'nt' else 'players')
    done = subprocess.run([executable_or_install('go'), 'build', '-o', str(program), package], cwd=root, env=offline_environment(),
                          capture_output=True, text=True, encoding='utf-8', errors='replace')
    if done.returncode:
        raise ValueError(f'go build {package} failed:\n' + done.stderr.strip()[-4000:])
    return program


def _clock(text):
    """Seconds of a processor time as ps prints it: [[days-]hours:]minutes:seconds."""
    days, _, rest = text.rpartition('-')
    seconds = 0.0
    for part in rest.split(':'):
        seconds = seconds * 60 + float(part)
    return seconds + 86400 * int(days or 0)


def process(pid):
    """Processor seconds and memory in bytes of one process, None when it is gone or the system has no ps."""
    try:
        done = subprocess.run(['ps', '-o', 'time=,rss=', '-p', str(pid)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    parts = done.stdout.split()
    return (_clock(parts[0]), int(parts[1]) * 1024) if len(parts) == 2 else None


class Machine:
    """Measures the machine, and the server when its process is known, until it is stopped."""

    def __init__(self, every, pid=None):
        self.every, self.pid, self.rows = every, pid, []
        self._stop, self._began, self._last = threading.Event(), time.monotonic(), None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._measure()
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()
        self._measure()

    def _run(self):
        while not self._stop.wait(self.every):
            self._measure()

    def _measure(self):
        now = time.monotonic()
        row = dict(seconds=round(now - self._began, 1))
        if load := getattr(os, 'getloadavg', None):
            row['machine'] = round(load()[0], 2)
        if self.pid and (seen := process(self.pid)):
            row['serverMegabytes'] = round(seen[1] / 1e6, 1)
            if self._last and now - self._last[0] >= 1:
                row['serverPercent'] = round(max(0.0, 100 * (seen[0] - self._last[1]) / (now - self._last[0])), 1)
            self._last = (now, seen[0])
        self.rows.append(row)

    def facts(self):
        return dict(system=f'{platform.system()} {platform.machine()}', processors=os.cpu_count() or 1, load=self.rows)


def live(project, package, out, arguments, extra=(), every=30.0, pid=None):
    """Play against a running server. `arguments` are the framework's own options, `extra` those of the game."""
    target = Path(out).expanduser().resolve()
    if target.exists():
        raise ValueError(f'{target} exists already; every run gets a folder of its own')
    if pid and not process(pid):
        raise ValueError(f'There is no process {pid} to measure')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.players-', dir=target.parent) as work:
        stage = Path(work) / 'run'
        stage.mkdir()
        program, report = build(project, package, work), stage / 'report.json'
        with Machine(every, pid) as machine, (stage / 'run.log').open('w', encoding='utf-8', newline='\n') as log:
            done = subprocess.run([str(program), 'live', '-out', str(report), *arguments, *extra], stdout=log, stderr=subprocess.PIPE,
                                  text=True, encoding='utf-8', errors='replace')
        if done.returncode or not report.is_file():
            raise ValueError('The players could not run: ' + done.stderr.strip()[-4000:])
        document = json.loads(report.read_text(encoding='utf-8'))
        document['machine'] = machine.facts()
        write_json(report, document)
        (stage / 'report.md').write_text(page(document), encoding='utf-8', newline='\n')
        promote(stage, target)
    return dict(status=verdict(document), report=str(target / 'report.json'), page=str(target / 'report.md'), players=document['players'],
                ended=document['ended'], steps=[dict(name=s['name'], reached=s['reached']) for s in document['steps']],
                refused=sum(r['count'] for r in document['refused']), errors=sum(e['count'] for e in document['errors']))


def verdict(document):
    """partial: players lost their connection or could not get in without being cut on purpose."""
    return 'partial' if document['errors'] else 'ok'


def _number(value):
    return f'{value:.1f}'.rstrip('0').rstrip('.') if value < 100 else f'{value:.0f}'


def _three(spread):
    return ' / '.join(_number(spread[k]) for k in ('low', 'middle', 'high'))


def table(head, rows):
    return ['| ' + ' | '.join(head) + ' |', '| ' + ' | '.join('---' for _ in head) + ' |',
            *('| ' + ' | '.join(str(c).replace('|', '\\|').replace('\n', ' ') for c in row) + ' |' for row in rows), '']


def busy(machine):
    """How busy the machine was, in one sentence."""
    loads = [row['machine'] for row in machine['load'] if 'machine' in row]
    if not loads:
        return f'{machine["system"]}，{machine["processors"]} 个处理器，系统不报负载。'
    text = f'{machine["system"]}，{machine["processors"]} 个处理器，负载 {_number(min(loads))} 到 {_number(max(loads))}。'
    return text + ('负载超过处理器个数，时间偏慢，不能和别的机器比。' if max(loads) > machine['processors'] else '')


def page(document):
    """The report as Markdown."""
    lines = ['# 机器人试玩报告', '']
    if document.get('note'):
        lines += [f'> {document["note"]}', '']
    lines += [f'- 用法：连着真的服务器玩，{document["players"]} 个玩家，{_number(document["seconds"] / 60)} 分钟，动作按 {_number(document["speed"])} 倍速，种子 {document["seed"]}。',
              f'- 玩到头的：{document["ended"]} 个。']
    if document.get('machine'):
        lines.append('- 机器：' + busy(document['machine']))
    lines += ['', '## 走到哪一步', '', '先看次数，再看时间：次数一样、时间更短，多半是真人在窗口上花的时间没有算进来。三个数是一成、一半和九成的人。', '']
    kinds = sorted({kind for step in document['steps'] for kind in step['did']})
    rows = []
    for step in document['steps']:
        last = step is document['steps'][-1]
        reached = step['reached']
        rows.append([step['name'], reached, *(_three(step['did'][k]) if k in step['did'] else '–' for k in kinds),
                     _three(step['minutes']) if reached else '–', step['stopped'] if step['stopped'] and not last else '–'])
    lines += table(['步骤', '到了几个', *(f'{k}几次' for k in kinds), '在线几分钟', '停在这里的'], rows)
    lines += ['## 被拒绝的请求', '']
    lines += table(['做什么', '原因', '次数'], [[r['what'], r['code'], r['count']] for r in document['refused']]) if document['refused'] else ['没有。', '']
    lines += ['## 连接', '', f'- 故意断开 {document["drops"]} 次，重新连上 {document["rejoins"]} 次' +
              (f'，断开到连上 {_three(document["rejoinMs"])} 毫秒。' if document['rejoins'] else '。'),
              f'- 请求 {document["requests"]} 次，最慢 {_number(document["slowestMs"])} 毫秒。']
    lines += ['- 没有自己断的。', ''] if not document['errors'] else ['', *table(['出了什么事', '次数'], [[e['text'], e['count']] for e in document['errors']])]
    lines += ['## 按时间', '']
    load = document.get('machine', {}).get('load', [])
    near = [min(load, key=lambda row: abs(row['seconds'] - s['seconds'])) if load else {} for s in document['samples']]
    server = any('serverMegabytes' in row for row in near)
    lines += table(['第几秒', '在线/进来过', '请求', '一半在几毫秒内', '九成五在几毫秒内', '重新连上', '出错', '机器负载', *(['服务器处理器 %', '服务器内存 MB'] if server else [])],
                   [[_number(s['seconds']), f'{s["online"]}/{s["joined"]}', s['requests'], _number(s['middleMs']), _number(s['highMs']), s['rejoins'], s['errors'],
                     row.get('machine', '–'), *([row.get('serverPercent', '–'), row.get('serverMegabytes', '–')] if server else [])]
                    for s, row in zip(document['samples'], near)])
    return '\n'.join(lines)
