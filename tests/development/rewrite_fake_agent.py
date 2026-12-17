"""Scripted stand-in for a coding-agent CLI used by the full-rewrite scheduler tests.

Reads the prompt from stdin, edits the current directory like a well-behaved rewrite agent and prints a JSON
event stream with a thread id and token usage. FAKE_AGENT_MODE selects behavior:
  good        every item is rewritten correctly on the first turn
  rework      the first turn of every item forgets to move its components; the resumed turn fixes it
  conflict    every item also inserts one line at the same place in the shared wiring file
The service item writes the shared service entry; record items turn each listed plain class into an entry
that calls a new typed class.
"""
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared_log import append_line

SCRIPTS = Path('Assets/Game/Scripts')


def emit(**event):
    print(json.dumps(event), flush=True)


def meta(path):
    Path(str(path) + '.meta').write_text(f'fileFormatVersion: 2\nguid: {uuid.uuid4().hex}\n')


def services():
    core = SCRIPTS / 'Gameplay/Core'
    core.mkdir(parents=True, exist_ok=True)
    (core / 'CoreServices.cs').write_text('namespace Game { // Clock: server time\n public static class CoreServices { public static double Now; } }\n')
    meta(core / 'CoreServices.cs')


def records(prompt):
    for folder, body in re.findall(r'- 目标目录名 \*\*(\w+)\*\*，\d+ 个普通类：\n((?:  - .*\n?)+)', prompt):
        domain = SCRIPTS / 'Domain' / folder
        domain.mkdir(parents=True, exist_ok=True)
        for name, path in re.findall(r'`(\w+)`（`([^`]+)`', body):
            Path(path).write_text(f'namespace Game {{ public static class {name} {{ public static object run(object __source) => {name}Rules.Run(); }} }}\n')
            (domain / f'{name}Rules.cs').write_text(f'namespace Game {{ public static class {name}Rules {{ public static object Run() => null; }} }}\n')
            meta(domain / f'{name}Rules.cs')


def remove_legacy():
    """The removal item: no source runtime callers, forwarding/wiring files or boundary classes remain."""
    for path in sorted(SCRIPTS.rglob('*.cs')):
        if path.name in ('NativeMethodForwards.cs', 'NativeFieldOwners.cs') or path.name.endswith('LegacyBoundary.cs'):
            path.unlink()
            Path(str(path) + '.meta').unlink(missing_ok=True)
        elif 'SourceServices' in path.read_text():
            path.write_text(re.sub(r'SourceServices\.Current\.Call\("\w+"\)', 'null', path.read_text()))
    shutil.rmtree(SCRIPTS / 'SourcePackage', ignore_errors=True)


def rewrite(prompt, mode, resumed):
    if '移除遗留层' in prompt:
        remove_legacy()
        Path('GreaRewrite').mkdir(exist_ok=True)
        Path('GreaRewrite/REPORT.md').write_text('# removal\n\nSource runtime removed.\n')
        return
    if '建立共用服务层' in prompt:
        services()
    records(prompt)
    for feature, classes in re.findall(r'- 功能 \*\*(\w+)\*\*（\d+ 个组件类）：(.*)', prompt):
        names = re.findall(r'`(\w+)`', classes)
        target = SCRIPTS / 'Presentation' / feature
        if mode == 'rework' and not resumed:
            continue
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            source = SCRIPTS / 'Presentation/Components' / (name + '.cs')
            if source.is_file():
                text = source.read_text().replace('SourceServices.Current.Call("x");', 'Model.Run();')
                (target / (name + '.cs')).write_text(text)
                source.unlink()
                Path(str(source) + '.meta').rename(target / (name + '.cs.meta'))
        gameplay = SCRIPTS / 'Gameplay' / feature
        gameplay.mkdir(parents=True, exist_ok=True)
        (gameplay / f'{feature}Model.cs').write_text(f'namespace Game {{ public sealed class {feature}Model {{ public int Count; }} }}\n')
        (gameplay / f'{feature}Model.cs.meta').write_text(f'fileFormatVersion: 2\nguid: {uuid.uuid4().hex}\n')
        boundary = target / f'{feature}LegacyBoundary.cs'
        boundary.write_text(f'namespace Game {{ static class {feature}LegacyBoundary {{ static void A() {{ SourceServices.Current.Call("x"); }} }} }}\n')
        Path(str(boundary) + '.meta').write_text(f'fileFormatVersion: 2\nguid: {uuid.uuid4().hex}\n')
        manifest = json.loads(Path('manifest.json').read_text())
        moved = {(SCRIPTS / 'Presentation/Components' / (n + '.cs')).as_posix(): (target / (n + '.cs')).as_posix() for n in names}
        manifest['files'] = [dict(f, path=moved.get(f['path'], f['path'])) for f in manifest['files']]
        Path('manifest.json').write_text(json.dumps(manifest, separators=(',', ':')))
        asmdef = SCRIPTS / 'Presentation/Components/Game.Components.asmdef'
        definition = json.loads(asmdef.read_text())
        definition['references'].append(f'Game.{feature}')
        asmdef.write_text(json.dumps(definition, indent=4))
        if mode == 'conflict':
            wiring = SCRIPTS / 'Bootstrap/NativeFieldOwners.cs'
            lines = wiring.read_text().splitlines()
            lines.insert(2, f'        // wired {feature}')
            wiring.write_text('\n'.join(lines) + '\n')
    Path('GreaRewrite/REPORT.md').write_text('done\n')


def resolve():
    for path in SCRIPTS.rglob('*.cs'):
        text = path.read_text()
        if '<<<<<<<' in text:
            kept = [l for l in text.splitlines() if not l.startswith(('<<<<<<<', '=======', '>>>>>>>', '|||||||'))]
            path.write_text('\n'.join(kept) + '\n')


def main():
    prompt = sys.stdin.read()
    resumed = '--resume' in sys.argv
    thread = sys.argv[sys.argv.index('--resume') + 1] if resumed else uuid.uuid4().hex
    emit(type='thread.started', thread_id=thread)
    log = Path(os.environ['FAKE_AGENT_LOG'])
    append_line(log, json.dumps(dict(cwd=os.getcwd(), resumed=resumed, merge='合并改写项' in prompt and '冲突' in prompt)))
    memory = log.with_name('thread-' + thread + '.md')  # what a real agent session remembers
    if '多个改写项分别在各自的副本中完成' in prompt:
        resolve()
    else:
        if not resumed:
            memory.write_text(prompt)
        rewrite(memory.read_text() if memory.is_file() else prompt, os.environ.get('FAKE_AGENT_MODE', 'good'), resumed)
    emit(type='turn.completed', usage=dict(input_tokens=1000, cached_input_tokens=800, output_tokens=50))
    return 0


if __name__ == '__main__':
    sys.exit(main())
