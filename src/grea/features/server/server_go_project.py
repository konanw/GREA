"""Generate a minimal game server on the GREA server framework (scaffold); never deploy.

The scaffold has one entry (stack.Main), an example module, local/single/distributed configurations and
an end-to-end test; the framework is synced into third_party/grea-server with its lock.
"""
import argparse
import json
import re

from grea.host.paths import Path
from grea.features.project.project_templates import publish, receipt

GAME = re.compile(r'^[a-z][a-z0-9-]{1,40}$')
MODULE = re.compile(r'^[a-z0-9.-]+(/[A-Za-z0-9._-]+)+$')


def generate(output, game='example', module='example.invalid/game', sync=True):
    if not GAME.match(game) or not MODULE.match(module):
        raise ValueError('game is a lowercase key; module is a Go module path such as example.invalid/game')
    root = publish('server-go/scaffold', output, {'__GAME__': game, '__MODULE__': module})
    framework = None
    if sync:
        from grea.development.server_framework import sync as framework_sync
        framework = framework_sync(root, allow_dirty_source=True)
    return receipt(root, 'server-go-scaffold', dict(
        game=game, module=module, profiles=['local', 'single', 'distributed'],
        roles=['gateway', 'login', 'world', 'game', 'billing', 'chat'], framework=framework and framework['treeSha256'],
        payment='sandbox (development only)', actual_runtime='not_run'))


def build_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--game', default='example')
    p.add_argument('--module', default='example.invalid/game')
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        r = generate(a.output, a.game, a.module)
        print(json.dumps(dict(status=r['status'], files=len(r['files']))))
        return 0
    except (ValueError, OSError) as e:
        print(str(e))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
