"""Scripted stand-in for a coding agent in the Go server rewrite tests.

Reads the prompt on stdin, writes one Go file into the first scope folder and GreaRewrite/REPORT.md.
FAKE_AGENT_MODE:
  good       stay in scope
  outside    the first turn also edits a file outside the scope; the resumed turn reverts it
  framework  point go.mod at other framework sources and add a go.work every turn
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


def main():
    prompt = sys.stdin.read()
    resumed = '--resume' in sys.argv
    mode = os.environ.get('FAKE_AGENT_MODE', 'good')
    item = re.search(r'改写项 (\S+?)[：\s]', prompt).group(1)
    scope = re.findall(r'^- `([^`]+/)`$', prompt.split('## 范围')[1].split('##')[0], re.M)
    emit(type='thread.started', thread_id=uuid.uuid4().hex)
    package = Path(scope[0])
    package.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'\W', '', item.split('-')[0]).lower()
    (package / f'{name}.go').write_text(f'package {package.name}\n\n// Item{name} was written by {item}.\nfunc Item{name}() int {{ return 1 }}\n', newline='\n')  # gofmt refuses CRLF
    outside = Path('outside.txt')
    if mode == 'outside' and not resumed and '返工' not in prompt:
        outside.write_text('not in scope\n')
    elif outside.exists():
        outside.unlink()
    if mode == 'framework':
        with open('go.mod', 'a', newline='\n') as f:
            f.write('\nreplace github.com/konanw/GREA/tools/server-go/framework => ../framework\n')
        Path('go.work').write_text('go 1.26.0\n\nuse .\n', newline='\n')
    Path('GreaRewrite').mkdir(exist_ok=True)
    Path('GreaRewrite/REPORT.md').write_text(f'# {item}\n\nwrote {package}/{name}.go\n')
    log = os.environ.get('FAKE_AGENT_LOG')
    if log:
        append_line(log, json.dumps(dict(item=item, resumed=resumed, cwd=os.getcwd())))
    emit(type='turn.completed', usage=dict(input_tokens=10, cached_input_tokens=5, output_tokens=2))


if __name__ == '__main__':
    main()
