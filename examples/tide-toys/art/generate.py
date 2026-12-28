#!/usr/bin/env python3
"""Ask the Codex command line for the pictures in prompts.json. Only the text of the prompts is sent, never a picture.

Pictures are not the same twice: run it only to replace one, look at the result, then run cut.py.
"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def generate(name, request, book, out):
    words = [request['prompt'], book['black'] if request.get('light') else book['style'].replace(' No letters,', '') if request.get('letters') else book['style']]
    if request.get('cut'):
        words.append(book['magenta'])
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run(['codex', 'exec', '--ignore-user-config', '--skip-git-repo-check', '--ephemeral', '--json',
                               'Generate exactly one image with your image generation tool and then stop. ' + ' '.join(words)],
                              cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8', timeout=600)
    thread = next((json.loads(line)['thread_id'] for line in done.stdout.splitlines() if '"thread_id"' in line), None)
    found = sorted((Path.home() / '.codex/generated_images' / thread).glob('*')) if thread else []
    if not found:
        return name, 'no picture: ' + (done.stdout + done.stderr)[-300:]
    shutil.copyfile(found[-1], out / f'{name}.png')
    return name, 'ok'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path, help='Folder for the raw pictures, outside the repository')
    parser.add_argument('--only', nargs='*', help='Names from prompts.json; default: those the folder does not have yet')
    parser.add_argument('--jobs', type=int, default=6)
    args = parser.parse_args()
    book = json.loads((HERE / 'prompts.json').read_text(encoding='utf-8'))
    args.output.mkdir(parents=True, exist_ok=True)
    names = args.only or [name for name in book['pictures'] if not (args.output / f'{name}.png').exists()]
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for job in concurrent.futures.as_completed([pool.submit(generate, name, book['pictures'][name], book, args.output) for name in names]):
            print(*job.result(), flush=True)
