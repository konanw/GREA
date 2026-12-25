#!/usr/bin/env python3
"""Install the sample's server from its release package and look after its players with ops.py admin.

    uv run python examples/firefly-ferry/acceptance_operations.py --output outputs/ferry-operations

Three accounts play through cmd/player. Then: a grant that is repeated gives once; the ledger agrees with the saves, and a
row taken away behind its back is found; a ban keeps one account out; backup, restore and reset treat all of it as the
documentation says. Needs Go and Docker, takes about a minute; nothing is left running.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tarfile

from acceptance_release import HERE, build_player, grea, prepare


class Installed:
    def __init__(self, package, player, output):
        with tarfile.open(package) as archive:
            archive.extractall(output / 'package', filter='data')
        self.kit, self.player, self.home, self.players = next((output / 'package').iterdir()), player, output / 'server', output / 'players'
        self.players.mkdir()
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.address = f'127.0.0.1:{probe.getsockname()[1]}'
        self.project = f'ferry-operations-{os.getpid()}'
        self.environment = {**os.environ, 'GREA_SERVER_HOME': str(self.home), 'GREA_SERVER_PROJECT': self.project, 'GREA_SERVER_LISTEN': self.address,
                            'GREA_REHEARSAL_URL': 'http://' + self.address, 'GREA_REHEARSAL_DIR': str(self.players)}

    def ops(self, *args, code=0, kit=None):
        print('$ ops.py', *args, flush=True)
        done = subprocess.run([sys.executable, '-I', str((kit or self.home / 'current') / 'ops.py'), *map(str, args)], env=self.environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
        print(done.stdout, flush=True)
        if done.returncode != code:
            raise SystemExit(f'ops.py {args[0]} ended with {done.returncode}, expected {code}')
        return done.stdout

    def admin(self, *args, code=0, says=()):
        said = self.ops('admin', *args, code=code)
        for word in says:
            if word not in said:
                raise SystemExit(f'expected {word!r}')
        return said

    def play(self, stage, code=0):
        done = subprocess.run([str(self.player), stage], env=self.environment, capture_output=True, text=True, encoding='utf-8')
        if done.returncode != code:
            raise SystemExit(f'player {stage} ended with {done.returncode}: {done.stdout}{done.stderr}')
        return done.stdout + done.stderr

    def sql(self, text):
        container = self.containers('mysql')[0]
        subprocess.run(['docker', 'exec', '-i', container, 'sh', '-c', 'MYSQL_PWD="$(cat /run/firefly-ferry-mysql/root.password)" exec mysql -uroot firefly_ferry_game'],
                       input=text, text=True, check=True)

    def containers(self, service=None):
        words = ['--filter', f'label=com.docker.compose.project={self.project}', *(['--filter', f'label=com.docker.compose.service={service}'] if service else [])]
        return subprocess.run(['docker', 'ps', '-aq', *words], capture_output=True, text=True, check=True).stdout.split()

    def remove(self):
        with contextlib.suppress(subprocess.SubprocessError):
            if found := self.containers():
                subprocess.run(['docker', 'rm', '-f', '-v', *found], check=True, capture_output=True)
            subprocess.run(['docker', 'network', 'rm', f'{self.project}_default'], check=True, capture_output=True)


def walk(server):
    server.ops('install', kit=server.kit)
    config = server.home / 'etc/server.json'
    values = json.loads(config.read_text(encoding='utf-8'))
    values['gateway']['trustedProxies'] = ['127.0.0.1/32']
    config.write_text(json.dumps(values, ensure_ascii=False, indent=1), encoding='utf-8')
    server.ops('start')
    server.play('seed')

    grant = ('grant', 'player-1', '--id', 'sorry-1', '--items', 'product/pearls.60:2', '--note', '停服补偿')
    server.admin(*grant, says=['--yes'])
    server.admin(*grant, '--yes', says=['已补发给 1 人'])
    server.admin(*grant, '--yes', says=['没有再给'])
    server.admin('find', 'player-1', says=['product/pearls.60：2', '停服补偿'])
    server.admin('grant', 'all', '--id', 'sorry-2', '--items', 'product/pearls.60:1', '--note', '维护', '--count', '3', '--yes', says=['已补发给 3 人'])
    server.admin('ledger', 'player-1', says=['gift:sorry-1:pearls.60:2', '剩 3', 'gift.grant'])
    server.admin('audit', says=['对了 3 人', '都对得上'])
    courses = server.admin('progress', '--step', 'progress/levels')
    if 'player' in courses.split('\n', 1)[1] or courses.count('"step":3') != 3:
        raise SystemExit('the export has to hold the levels of three players and no names')
    (server.players / 'people.jsonl').write_text(courses, encoding='utf-8')
    grea('calibrate', '--data', server.players / 'people.jsonl', '--plan', HERE / 'Server/progress-plan.json', '--out', server.players / 'calibration', codes=(2, 3))
    server.admin('notice', '今晚更新', '--yes', says=['已交给服务器'])

    server.admin('ban', 'player-2', '--days', '1', '--reason', '测试', '--yes', says=['已做'])
    if 'account banned until' not in server.play('verify', code=1):
        raise SystemExit('the banned account was not told why')
    server.admin('bans', says=['password:player-2', '测试'])
    server.ops('backup')
    server.admin('unban', 'player-2', '--reason', '测试完了', '--yes')
    server.play('verify')

    # Rows that disappear. The other two players have no other row of it, and that is said too.
    server.sql("DELETE FROM grea_ledger WHERE detail='gift:sorry-2:pearls.60:1';")
    server.admin('audit', code=1, says=['差 +1', '有 1 处', '另有 2 样'])

    # The backup has the ledger, the bans and the log of its time.
    backup = next((server.home / 'backup').glob('*-manual.sql.gz'))
    server.ops('restore', backup, '--confirm', f'RESTORE {backup.name.removesuffix(".sql.gz")}')
    server.admin('audit', says=['都对得上'])
    server.admin('bans', says=['password:player-2'])
    server.admin(*grant, '--yes', says=['没有再给'])

    # While the server is down, but not its database, a grant still works.
    subprocess.run(['docker', 'stop', *server.containers('server')], check=True, capture_output=True)
    server.admin('grant', 'player-3', '--id', 'sorry-3', '--items', 'product/pearls.330:1', '--note', '停机', '--yes', says=['已补发给 1 人'])
    server.ops('start')
    server.play('verify', code=1)  # player-2 is still banned in the restored saves

    server.ops('reset', '--confirm', 'RESET firefly-ferry')
    server.admin('bans', says=['没有封着的账号'])
    server.admin('log', says=['没有操作记录'])
    server.admin('audit', says=['对了 0 人'])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', required=True, type=Path, help='New directory for the package and the installed server')
    parser.add_argument('--pull', action='store_true', help='Download the pinned MySQL and Redis images when they are missing')
    args = parser.parse_args()
    output = args.output.resolve()
    source, pack = prepare(output, args.pull)
    server = Installed(pack('1.0.0'), build_player(source, output / 'player'), output)
    try:
        walk(server)
    finally:
        server.remove()
    print('ok')


if __name__ == '__main__':
    main()
