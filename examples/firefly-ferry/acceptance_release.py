#!/usr/bin/env python3
"""Release the sample's server and rehearse its upgrade with real players.

    uv run python examples/firefly-ferry/acceptance_release.py --output outputs/ferry-release

Works on a copy of the server project. Packs three releases: the server as it is; one with a new table; and one whose
migration fails half-way, to see that the half-made change is taken back. Then runs grea server release-rehearse with
cmd/player as the player. Needs Go and Docker; nothing is left running.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ADDED = '''package game

import "github.com/konanw/GREA/tools/server-go/framework/store"

// added is the change of the second release.
func added() store.Set {{
	return store.Set{{Namespace: "firefly-ferry.gifts", Migrations: []store.Migration{{
		{{Version: 1, Name: "gifts", Statements: []string{{
			`CREATE TABLE ferry_gifts (gift_id VARCHAR(64) NOT NULL, PRIMARY KEY (gift_id)){{table}}`,{broken}
		}}}},
	}}}}
}}
'''


def grea(*args, codes=(0,)):
    done = subprocess.run([sys.executable, '-m', 'grea.cli', 'server', *map(str, args)], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if done.returncode not in codes:
        sys.exit(f'grea server {args[0]} ended with {done.returncode}:\n{(done.stdout + done.stderr)[-4000:]}')
    return json.loads(done.stdout)['result']['data']


def variant(server, broken=''):
    (server / 'internal/game/added.go').write_text(ADDED.format(broken=broken), encoding='utf-8')
    module = server / 'internal/game/module.go'
    text = module.read_text(encoding='utf-8')
    module.write_text(text.replace('[]store.Set{ranking()}', '[]store.Set{ranking(), added()}'), encoding='utf-8')


def prepare(output, pull):
    """A copy of the server in a new folder, with the framework of this checkout, and what packs a release of it."""
    output.mkdir(parents=True)
    server = output / 'Server'
    shutil.copytree(HERE / 'Server', server, ignore=shutil.ignore_patterns('bin', 'data'))
    shutil.copyfile(HERE / 'Project/Assets/Game/Content/Config/store.json', server / 'configs/local/store.json')
    grea('framework-sync', '--project', server)

    grea('release-init', '--project', server, '--package', './cmd/server')
    settings = server / 'release/release.json'
    values = json.loads(settings.read_text(encoding='utf-8'))
    values['hooks']['notice'] = ['notice', '-config', '{config}', '-minutes', '{minutes}']
    settings.write_text(json.dumps(values, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    architecture = {'x86_64': 'amd64', 'amd64': 'amd64'}.get(platform.machine(), 'arm64')

    def pack(version):
        return grea('release-pack', '--project', server, '--settings', settings, '--version', version, '--architecture', architecture,
                    '--out', output / version, *(['--pull'] if pull else []))['output']
    return server, pack


def build_player(server, target):
    subprocess.run(['go', 'build', '-o', str(target), './cmd/player'], cwd=server, check=True, env={**os.environ, 'GOFLAGS': '-mod=mod'})
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', required=True, type=Path, help='New directory for the packages and the report')
    parser.add_argument('--pull', action='store_true', help='Download the pinned MySQL and Redis images when they are missing')
    args = parser.parse_args()
    output = args.output.resolve()
    server, pack = prepare(output, args.pull)
    first = pack('1.0.0')
    variant(server)
    second = pack('1.1.0')
    variant(server, '\n\t\t\t`CREATE TABLE ferry_gifts_wrong (THIS IS NOT SQL)`,')
    third = pack('1.2.0')
    player = build_player(server, output / 'player')

    good = grea('release-rehearse', '--old', first, '--new', second, '--play', f"'{player}'", '--out', output / 'rehearsal', codes=(0, 2, 3))
    print((output / 'rehearsal/rehearsal.md').read_text(encoding='utf-8'))
    # The third release cannot be installed: the rehearsal has to say so, and the server has to be back on the first one.
    bad = grea('release-rehearse', '--old', first, '--new', third, '--play', f"'{player}'", '--out', output / 'rehearsal-broken', codes=(0, 2, 3))
    step = next(s for s in bad['steps'] if s['id'] == 'upgrade')
    print('broken migration:', bad['verdict'], step['message'][-600:])
    ok = good['verdict'] == 'passed' and bad['verdict'] == 'failed' and '已退回 1.0.0' in step['message']
    print('ok' if ok else 'NOT ok')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
