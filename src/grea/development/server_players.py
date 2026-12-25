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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grea.contracts.player_run import COMPARISON, CONTRACT
from grea.host.provider_tools import executable_or_install
from grea.kernel.io import write_json

from .payload import promote
from .server_module import offline_environment

OPTION = re.compile(r'[a-z][a-z0-9-]*')
# The earlier version and the later one.
NAMES = '旧', '新'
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

    def start(self):
        self._measure()
        self._thread.start()

    def stop(self):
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


def _start(side, kind, stage, arguments):
    """One version's players; its messages go to run.log."""
    log = (stage / 'run.log').open('w', encoding='utf-8', newline='\n')
    try:
        # In the project, so that the game's players can name files of the project by relative paths.
        return log, subprocess.Popen([str(side['program']), kind, '-out', str(stage / 'report.json'), *arguments, *side['arguments']], cwd=side['project'],
                                     stdout=log, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
    except OSError:
        log.close()
        raise


def _wait(started, machine):
    problem = started[1].communicate()[1]
    machine.stop()
    return problem


def _finish(side, running, problem, machine):
    stage = side['stage']
    if running.returncode or not (stage / 'report.json').is_file():
        raise ValueError('The players could not run' + (f' ({side["name"]})' if side.get('name') else '') + ': ' + problem.strip()[-4000:])
    document = json.loads((stage / 'report.json').read_text(encoding='utf-8'))
    document['machine'] = dict(machine.facts(), seconds=round(machine.rows[-1]['seconds'], 1))
    write_json(stage / 'report.json', document)
    (stage / 'report.md').write_text(page(document), encoding='utf-8', newline='\n')
    return document


def play(kind, sides, out, arguments, every=30.0):
    """Run the players of one version, or of two at the same time, and publish the reports. Two versions share the machine and its
    load, so that what differs is the version. Each side has project, package, arguments and perhaps pid; two have names."""
    target = Path(out).expanduser().resolve()
    if target.exists():
        raise ValueError(f'{target} exists already; every run gets a folder of its own')
    for side in sides:
        side['project'] = Path(side['project']).expanduser().resolve()
        if side.get('pid') and not process(side['pid']):
            raise ValueError(f'There is no process {side["pid"]} to measure')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.players-', dir=target.parent) as work:
        result, built = Path(work) / 'result', {}
        for side in sides:
            key = side['project'], side['package']
            if key not in built:
                folder = Path(work) / f'program-{len(built)}'
                folder.mkdir()
                built[key] = build(*key, folder)
            side['program'], side['stage'] = built[key], result / side['name'] if len(sides) > 1 else result
            side['stage'].mkdir(parents=True)
        machines, started = [Machine(every, side.get('pid')) for side in sides], []
        try:
            for side, machine in zip(sides, machines):
                machine.start()
                started.append(_start(side, kind, side['stage'], arguments))
            # communicate() of the first would leave the messages of the second waiting, so each has a thread.
            with ThreadPoolExecutor(len(sides)) as pool:
                problems = list(pool.map(_wait, started, machines))
            documents = [_finish(side, running, problem, machine)
                         for side, (_, running), problem, machine in zip(sides, started, problems, machines)]
        finally:
            for log, running in started:
                if running.poll() is None:
                    running.kill()
                    running.wait()
                log.close()
        if len(sides) > 1:
            comparison = compare(*documents, NAMES)
            write_json(result / 'comparison.json', comparison)
            (result / 'comparison.md').write_text(comparison_page(comparison), encoding='utf-8', newline='\n')
        promote(result, target)
    if len(sides) > 1:
        return dict(status='partial' if any(verdict(d) == 'partial' for d in documents) else 'ok', report=str(target / 'comparison.json'),
                    page=str(target / 'comparison.md'), changed=comparison['changed'], sides=[_brief(d) for d in documents])
    return dict(status=verdict(documents[0]), report=str(target / 'report.json'), page=str(target / 'report.md'), **_brief(documents[0]))


def _brief(document):
    return dict(players=document['players'], ended=document['ended'], steps=[dict(name=s['name'], reached=s['reached']) for s in document['steps']],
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


def busy(machine, timed=True):
    """How busy the machine was, in one sentence; timed: the run measured milliseconds."""
    loads = [row['machine'] for row in machine['load'] if 'machine' in row]
    if not loads:
        return f'{machine["system"]}，{machine["processors"]} 个处理器，系统不报负载。'
    text = f'{machine["system"]}，{machine["processors"]} 个处理器，负载 {_number(min(loads))} 到 {_number(max(loads))}。'
    return text + ('负载超过处理器个数，时间偏慢，不能和别的机器比。' if timed and max(loads) > machine['processors'] else '')


def _length(seconds):
    return f'{_number(seconds / 86400)} 天' if seconds >= 2 * 86400 else f'{_number(seconds / 60)} 分钟'


def how(document):
    """How many players played, how, for how long."""
    ways = dict(live=f'连着真的服务器玩，动作按 {_number(document["speed"])} 倍速', fast='不连网，按服务端的规则在虚拟时间里玩', recorded='真人的记录')
    took = document.get('machine', {}).get('seconds')
    return (f'- 用法：{ways[document["kind"]]}。{document["players"]} 个玩家，{_length(document["seconds"])}，种子 {document["seed"]}'
            + (f'，实际跑了 {_number(took)} 秒。' if document['kind'] == 'fast' and took else '。'))


def page(document):
    """The report as Markdown."""
    lines = ['# 机器人试玩报告', '']
    if document.get('note'):
        lines += [f'> {document["note"]}', '']
    lines += [how(document),
              f'- 玩到头的：{document["ended"]} 个。']
    if document.get('machine'):
        lines.append('- 机器：' + busy(document['machine'], document['kind'] == 'live'))
    lines += ['', '## 走到哪一步', '', '先看次数，再看时间：次数一样、时间更短，多半是真人在窗口上花的时间没有算进来。三个数是一成、一半和九成的人。', '']
    kinds = sorted({kind for step in document['steps'] for kind in step['did']})
    rows = []
    for step in document['steps']:
        last = step is document['steps'][-1]
        reached = step['reached']
        rows.append([step['name'], reached, *(_three(step['did'][k]) if k in step['did'] else '–' for k in kinds),
                     _three(step['minutes']) if reached else '–', step['stopped'] if step['stopped'] and not last else '–'])
    lines += table(['步骤', '到了几个', *(f'{k}几次' for k in kinds), '在线几分钟', '停在这里的'], rows)
    lines += ['### 每一步自己花了多少', '', '从上一步算起。哪一步突然变多，卡点就在哪一步。', '']
    lines += table(['步骤', *(f'{k}几次' for k in kinds), '几分钟'],
                   [[step['name'], *(_three(step['own']['did'][k]) if k in step['own']['did'] else '–' for k in kinds), _three(step['own']['minutes'])]
                    for step in document['steps'] if step['reached']])
    lines += ['## 被拒绝的请求', '']
    lines += table(['做什么', '原因', '次数'], [[r['what'], r['code'], r['count']] for r in document['refused']]) if document['refused'] else ['没有。', '']
    lines += ['## 连接', '', f'- 故意断开 {document["drops"]} 次，重新连上 {document["rejoins"]} 次' +
              (f'，断开到连上 {_three(document["rejoinMs"])} 毫秒。' if document['rejoins'] else '。'),
              f'- 请求 {document["requests"]} 次' + (f'，最慢 {_number(document["slowestMs"])} 毫秒。' if document['kind'] == 'live' else '，没有连网，不量快慢。')]
    lines += ['- 没有自己断的。', ''] if not document['errors'] else ['', *table(['出了什么事', '次数'], [[e['text'], e['count']] for e in document['errors']])]
    lines += ['## 按时间', '']
    load = document.get('machine', {}).get('load', [])
    near = [min(load, key=lambda row: abs(row['seconds'] - s['seconds'])) if load else {} for s in document['samples']]
    server = any('serverMegabytes' in row for row in near)
    if document['kind'] != 'live':
        lines += table(['第几天', '在线/进来过', '请求', '重新连上', '出错'],
                       [[_number(s['seconds'] / 86400), f'{s["online"]}/{s["joined"]}', s['requests'], s['rejoins'], s['errors']] for s in document['samples']])
        return '\n'.join(lines)
    lines += table(['第几秒', '在线/进来过', '请求', '一半在几毫秒内', '九成五在几毫秒内', '重新连上', '出错', '机器负载', *(['服务器处理器 %', '服务器内存 MB'] if server else [])],
                   [[_number(s['seconds']), f'{s["online"]}/{s["joined"]}', s['requests'], _number(s['middleMs']), _number(s['highMs']), s['rejoins'], s['errors'],
                     row.get('machine', '–'), *([row.get('serverPercent', '–'), row.get('serverMegabytes', '–')] if server else [])]
                    for s, row in zip(document['samples'], near)])
    return '\n'.join(lines)


# A change is worth a look from a fifth on.
SHARE = 0.2


def _moved(before, after, share=SHARE):
    """+1 or -1 when half of the players needed clearly more or less, and one of the ends agrees; 0 otherwise. The middle of small
    counts jumps by a whole step for nothing, therefore the second sign."""
    def way(a, b):
        return 0 if abs(b - a) <= share * max(abs(a), 1e-9) else (1 if b > a else -1)

    middle = way(before['middle'], after['middle'])
    return middle if middle and middle in (way(before['low'], after['low']), way(before['high'], after['high'])) else 0


FEW = 20


def compare(before, after, names, share=SHARE):
    """Two reports side by side, step by step: attempts first, then minutes, each counted from the step before."""
    if [s['name'] for s in before['steps']] != [s['name'] for s in after['steps']]:
        raise ValueError('The two reports have different steps')
    steps, changed = [], []
    nothing = dict(low=0, middle=0, high=0)
    for a, b in zip(before['steps'], after['steps']):
        row = dict(name=a['name'], reached=[a['reached'], b['reached']], did={}, minutes=[a['own']['minutes'], b['own']['minutes']], changes=[])
        for kind in sorted({*a['own']['did'], *b['own']['did']}):
            row['did'][kind] = [a['own']['did'].get(kind, nothing), b['own']['did'].get(kind, nothing)]
        parts = [a['reached'] / before['players'], b['reached'] / after['players']]
        if abs(parts[0] - parts[1]) >= 0.1:
            row['changes'].append(dict(what='reached', kind='', direction=1 if parts[1] > parts[0] else -1))
        if a['reached'] and b['reached']:
            for kind, pair in row['did'].items():
                if way := _moved(*pair, share):
                    row['changes'].append(dict(what='attempts', kind=kind, direction=way))
            if way := _moved(*row['minutes'], share):
                row['changes'].append(dict(what='minutes', kind='', direction=way))
        if row['changes']:
            changed.append(row['name'])
        steps.append(row)

    def side(name, d):
        out = dict(name=name, kind=d['kind'], players=d['players'], seconds=d['seconds'], speed=d['speed'], seed=d['seed'],
                   refused=sum(r['count'] for r in d['refused']), errors=sum(e['count'] for e in d['errors']), requests=d['requests'])
        if d.get('note'):
            out['note'] = d['note']
        if d.get('machine'):
            out['machine'] = d['machine']
        if d['kind'] == 'live' and d['samples']:
            out['middleMs'] = sorted(s['middleMs'] for s in d['samples'])[len(d['samples']) // 2]
            out['highMs'] = sorted(s['highMs'] for s in d['samples'])[len(d['samples']) // 2]
        return out

    return dict(contract=COMPARISON, schemaVersion=1, share=share, sides=[side(n, d) for n, d in zip(names, (before, after))], steps=steps, changed=changed)


def _pair(pair):
    return f'{_three(pair[0])} → {_three(pair[1])}'


def comparison_page(document):
    """The comparison as Markdown."""
    old, new = document['sides']
    lines = [f'# 机器人试玩：{old["name"]}和{new["name"]}并排', '']
    for note in dict.fromkeys(s['note'] for s in document['sides'] if s.get('note')):
        lines += [f'> {note}', '']
    lines += [f'**{side["name"]}**{how(side)[1:]}' + ('  \n' + busy(side['machine'], side['kind'] == 'live') if side.get('machine') else '') + '\n' for side in (old, new)]
    lines += ['## 变了的步骤', '', f'每一步都从上一步算起，先比次数，再比时间。一半的人差两成以上（{document["share"]:.0%}），而且一成或九成的人也往同一边变，才算变了。', '']
    said, later = [], []
    for row in document['steps']:
        for change in row['changes']:
            more = change['direction'] > 0
            # What became harder first; a step after it often becomes easier, because players arrive stronger.
            to = said if more != (change['what'] == 'reached') else later
            if change['what'] == 'reached':
                to.append(f'- **{row["name"]}**：到的人{"多" if more else "少"}了，{row["reached"][0]} → {row["reached"][1]} 个。')
            elif change['what'] == 'attempts':
                to.append(f'- **{row["name"]}**：{change["kind"]}要得{"多" if more else "少"}了，{_pair(row["did"][change["kind"]])} 次。')
            else:
                same = not any(c['what'] == 'attempts' for c in row['changes'])
                to.append(f'- **{row["name"]}**：花的时间{"长" if more else "短"}了，{_pair(row["minutes"])} 分钟。' + ('次数没变，差在每次花的时间，或者两次之间的停顿。' if same else ''))
    if said:
        lines += ['### 更难、更慢的', '', *said, '']
    if later:
        lines += ['### 更容易、更快的', '', *(['跟在上面后面的步骤，多半是被带出来的：在前面多花了工夫，到这里已经更强。', ''] if said else []), *later, '']
    if not said and not later:
        lines += ['没有。', '']
    if min(old['players'], new['players']) < FEW:
        lines += [f'人数少于 {FEW} 个，差别可能只是运气。加人或换几个种子再看。', '']
    kinds = sorted({k for row in document['steps'] for k in row['did']})
    lines += ['## 每一步', '', '三个数是一成、一半和九成的人，箭头左边是' + old['name'] + '。', '']
    lines += table(['步骤', '到了几个', *(f'{k}几次' for k in kinds), '几分钟'],
                   [[row['name'], f'{row["reached"][0]} → {row["reached"][1]}', *(_pair(row['did'][k]) if k in row['did'] else '–' for k in kinds), _pair(row['minutes'])]
                    for row in document['steps']])
    lines += ['## 别的', '']
    others = [['被拒绝的请求', old['refused'], new['refused']], ['自己断线或进不去', old['errors'], new['errors']], ['请求', old['requests'], new['requests']]]
    if 'middleMs' in old and 'middleMs' in new:
        others += [['一半请求在几毫秒内', _number(old['middleMs']), _number(new['middleMs'])], ['九成五请求在几毫秒内', _number(old['highMs']), _number(new['highMs'])]]
    memory = [[row['serverMegabytes'] for row in s.get('machine', {}).get('load', []) if 'serverMegabytes' in row] for s in (old, new)]
    if all(memory):
        others.append(['服务器内存 MB，开头 → 结尾', *(f'{_number(m[0])} → {_number(m[-1])}' for m in memory)])
    lines += table(['', old['name'], new['name']], others)
    return '\n'.join(lines)


def read(path):
    """A report, given as its file or the folder of its run."""
    file = Path(path).expanduser()
    file = file / 'report.json' if file.is_dir() else file
    if not file.is_file():
        raise ValueError(f'There is no report at {file}')
    document = json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(document, dict) or document.get('contract') != CONTRACT or document.get('schemaVersion') != 1:
        raise ValueError(f'{file} is no {CONTRACT} report')
    return document


def side_by_side(before, after, out, names=NAMES):
    """Compare two reports that are there already."""
    target = Path(out).expanduser().resolve()
    if target.exists():
        raise ValueError(f'{target} exists already')
    comparison = compare(read(before), read(after), names)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.players-', dir=target.parent) as work:
        stage = Path(work) / 'result'
        stage.mkdir()
        write_json(stage / 'comparison.json', comparison)
        (stage / 'comparison.md').write_text(comparison_page(comparison), encoding='utf-8', newline='\n')
        promote(stage, target)
    return dict(status='ok', report=str(target / 'comparison.json'), page=str(target / 'comparison.md'), changed=comparison['changed'])
