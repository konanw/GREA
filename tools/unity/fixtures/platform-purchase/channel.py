#!/usr/bin/env python3
"""The payment channel of the restart scene: before the second Player starts, it tells the server about the payment.

Runs as runner.beforePlayer of the suite. In the main scene it does nothing: the channel's callback has not arrived yet.
In the cold scene it signs the sandbox callback of the newest order (the one paid before the cut), sends it twice, and
then reports a second transaction for the same order. The server must accept all three and grant once.
"""
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path


def send(url, key, order, transaction, amount, currency):
    target = '/billing/callback/sandbox'
    body = json.dumps(dict(orderId=order, transactionId=transaction, outcome='paid', amountMinor=str(amount), currency=currency)).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(key, f'{stamp}\nPOST\n{target}\n'.encode() + body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(url + target, body, {'Content-Type': 'application/json', 'X-Grea-Sandbox-Timestamp': stamp,
                                                          'X-Grea-Sandbox-Signature': signature})
    with urllib.request.urlopen(request, timeout=10) as reply:
        print(transaction, reply.status, reply.read().decode())


def main():
    data = Path(sys.argv[1])
    database = sqlite3.connect(f'file:{data}/db/billing.sqlite3?mode=ro', uri=True)
    orders = database.execute('SELECT order_id, status, amount_minor, currency FROM grea_orders ORDER BY created_ms').fetchall()
    if os.environ['GREA_PROGRESSION_PHASE'] != 'cold':
        return
    print('orders', orders)
    assert [row[1] for row in orders] == ['pending', 'pending'], 'one canceled purchase and one paid before the cut'
    url = json.loads(os.environ['GREA_SERVER_READY_JSON'])['url']
    key = (data / 'sandbox.key').read_bytes().strip()
    order, _, amount, currency = orders[-1]
    for transaction in ('channel-1', 'channel-1', 'channel-2'):
        send(url, key, order, transaction, amount, currency)


if __name__ == '__main__':
    main()
