"""Scripted coding agent for rewrite-round tests: clears the source-runtime access inside the item's scope.

FAKE_AGENT_MODE: good (clean on the first turn) or lazy (the first turn leaves the boundary classes, the resumed
turn, resumed or a fresh rework session, removes them). FAKE_BREAK_ITEM names an item whose first turn passes the static checks but fails the startup
smoke. Merge prompts resolve conflict markers.
"""
import json
import os
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared_log import append_line


def emit(**event):
    print(json.dumps(event), flush=True)


def clean(scope, keep_boundaries):
    for prefix in scope:
        root = Path(prefix)
        files = [root] if root.is_file() else sorted(root.rglob('*.cs')) if root.is_dir() else []
        for path in files:
            if path.name.endswith('LegacyBoundary.cs'):
                if not keep_boundaries:
                    path.unlink()
                    Path(str(path) + '.meta').unlink(missing_ok=True)
                continue
            text = path.read_text()
            path.write_text(re.sub(r'SourceServices\.Current\.Call\("\w+"\);', 'Model.Run();', text))


def main():
    prompt = sys.stdin.read()
    resumed = '--resume' in sys.argv
    continued = resumed or '## 接续上一轮' in prompt
    thread = sys.argv[sys.argv.index('--resume') + 1] if resumed else uuid.uuid4().hex
    emit(type='thread.started', thread_id=thread)
    log = Path(os.environ['FAKE_AGENT_LOG'])
    append_line(log, json.dumps(dict(cwd=os.getcwd(), resumed=resumed, continued=continued, prompt=prompt)))
    memory = log.with_name('thread-' + thread + '.md')
    if not resumed:
        memory.write_text(prompt)
    original = memory.read_text()
    scope = re.findall(r'^- `([^`]+)`$', original.split('## 共享路径')[0], re.M)
    clean(scope, keep_boundaries=os.environ.get('FAKE_AGENT_MODE') == 'lazy' and not continued)
    item = re.search(r'# 改写项 ([\w-]+)', original)
    target = Path(scope[0])
    if target.suffix == '':
        target.mkdir(parents=True, exist_ok=True)
        name = 'Round' + re.sub(r'\W', '', item.group(1) if item else 'X') + '.cs'
        # FAKE_BREAK_ITEM: this item's first turn compiles but breaks startup (the smoke test finds BROKEN).
        broken = item and os.environ.get('FAKE_BREAK_ITEM') == item.group(1) and not continued
        (target / name).write_text('namespace Game { static class R {} }\n' + ('// BROKEN\n' if broken else ''))
        (target / (name + '.meta')).write_text('fileFormatVersion: 2\nguid: ' + uuid.uuid4().hex + '\n')
    Path('GreaRewrite').mkdir(exist_ok=True)
    Path('GreaRewrite/REPORT.md').write_text('# done\n\n## 类型依据\n\n无改动值。\n')
    emit(type='turn.completed', usage=dict(input_tokens=10, cached_input_tokens=0, output_tokens=5))
    return 0


if __name__ == '__main__':
    sys.exit(main())
