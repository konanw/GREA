#!/usr/bin/env python3
"""Start the game's server on this machine, with a payment channel that always has money.

    uv run python examples/firefly-ferry/serve.py --project outputs/firefly-ferry

Builds examples/firefly-ferry/Server (Go 1.26; the first time it downloads the Go modules), keeps its data in the ignored folder Server/data and makes
its keys there. --project tells a project made with create.py --online where the server is; press Play in Unity while this program runs. Ctrl+C ends it.
"""
import argparse
import hashlib
import hmac
import http.server
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

HERE = Path(__file__).resolve().parent
SERVER = HERE / 'Server'
FRAMEWORK = 'github.com/konanw/GREA/tools/server-go/framework'
READY = 'GREA_SERVER_READY '
CALLBACK = '/billing/callback/sandbox'


def build():
    """The server program, with the framework of this checkout. Building again takes a second when nothing changed."""
    target = SERVER / 'bin/server'
    target.parent.mkdir(exist_ok=True)
    module = target.with_name('go.mod')
    for name in ('go.mod', 'go.sum'):
        shutil.copyfile(SERVER / name, module.with_name(name))
    subprocess.run(['go', 'mod', 'edit', f'-replace={FRAMEWORK}={HERE.parents[1] / "tools/server-go/framework"}', str(module)], check=True)
    subprocess.run(['go', 'build', f'-modfile={module}', '-o', str(target), './cmd/server'], cwd=SERVER, check=True)
    return target


def bundle(folder):
    """What the server reads: its settings and the game's own table of products."""
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SERVER / 'configs/local/server.json', folder / 'server.json')
    shutil.copyfile(HERE / 'Project/Assets/Game/Content/Config/store.json', folder / 'store.json')
    return folder


def channel(gateway, key):
    """Stands for the payment channel: the game says that the player paid, and the channel tells the server so, signed. Each call is a payment of its own."""
    class Channel(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            order = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            body = json.dumps(dict(orderId=order['orderId'], transactionId=uuid.uuid4().hex, outcome='paid', amountMinor=str(order['amountMinor']), currency=order['currency'])).encode()
            stamp = str(int(time.time()))
            signature = hmac.new(key, f'{stamp}\nPOST\n{CALLBACK}\n'.encode() + body, hashlib.sha256).hexdigest()
            request = urllib.request.Request(gateway + CALLBACK, body, {'Content-Type': 'application/json', 'X-Grea-Sandbox-Timestamp': stamp, 'X-Grea-Sandbox-Signature': signature})
            with urllib.request.urlopen(request, timeout=10) as reply:
                status = reply.status
            self.send_response(status)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *arguments):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Channel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f'http://127.0.0.1:{server.server_address[1]}'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', type=Path, default=SERVER / 'data', help='Accounts, saves and keys; default: Server/data')
    parser.add_argument('--project', type=Path, help='A project made with create.py --online')
    parser.add_argument('--program', type=Path, help='A server that is built already')
    args = parser.parse_args()
    data = args.data.resolve()
    data.mkdir(parents=True, exist_ok=True)
    program = args.program or build()
    # The server ends when its input closes, so it cannot outlive this program.
    server = subprocess.Popen([str(program), 'companion', '-bundle', str(bundle(data / 'bundle')), '-data', str(data), '-watch-stdin'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8')
    signal.signal(signal.SIGTERM, lambda *_: server.stdin.close())
    note, written = args.project / 'LocalServer.json' if args.project else None, False
    try:
        for line in server.stdout:
            if not line.startswith(READY):
                continue
            facts = json.loads(line[len(READY):])
            ready = dict(url=facts['url'], credential=(data / 'companion.credential').read_text().strip(), account='', channel=channel(facts['url'], (data / 'sandbox.key').read_bytes().strip()))
            if note:
                note.write_text(json.dumps(ready) + '\n', encoding='utf-8', newline='\n')
                written = True
                print(f'The server runs at {facts["url"]}. Press Play in Unity and go online with the cloud on the main screen. Ctrl+C ends the server.', flush=True)
            else:
                print(READY + json.dumps(ready), flush=True)
        sys.exit(server.wait())
    except KeyboardInterrupt:
        server.stdin.close()
        server.wait()
    finally:
        if written:
            note.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
