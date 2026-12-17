"""Compare three project exports at the reward, cycle transition and cold-recovery boundaries."""
import argparse
import json
import re
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def value_at(document, pointer):
    if pointer == '':
        return document
    if not pointer.startswith('/'):
        raise ValueError(f'Expected a JSON pointer: {pointer}')
    for token in pointer[1:].split('/'):
        if re.search(r'~(?![01])', token):
            raise ValueError(f'Invalid JSON pointer escape: {token}')
        key = token.replace('~1', '/').replace('~0', '~')
        if isinstance(document, list):
            if not re.fullmatch(r'0|[1-9][0-9]*', key):
                raise ValueError(f'Invalid array index: {key}')
            document = document[int(key)]
        else:
            document = document[key]
    return document


def identical(left, right):
    return json.dumps(left,sort_keys=True) == json.dumps(right,sort_keys=True)


def verify(before, after, recovered, contract):
    samples = (before, after, recovered)
    actors = [value_at(r, contract['actor']) for r in samples]
    if not actors[0] or not all(identical(actor, actors[0]) for actor in actors):
        raise ValueError('All three exports must belong to the same actor')
    a, b, c = [value_at(row, contract['state']) for row in samples]
    if not identical(b, c):
        raise ValueError('Recovered cycle state differs from the committed transition')
    counter = contract['serial']
    old, new = value_at(a,counter), value_at(b,counter)
    if type(old) is not int or type(new) is not int or new != old+1:
        raise ValueError('The cycle instance must advance exactly once')
    for key in contract['preserve']:
        if not identical(value_at(a,key), value_at(b,key)):
            raise ValueError(f'Changed preserved field: {key}')
    for key, expected in contract['after'].items():
        if not identical(value_at(b,key), expected):
            raise ValueError(f'Unexpected next-cycle value: {key}')
    return dict(status='passed', serialBefore=old, serialAfter=new,
                preserved=len(contract['preserve']), expected=len(contract['after']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('before','after','recovered','contract'):
        parser.add_argument(key,type=Path)
    args=parser.parse_args()
    print(json.dumps(verify(*(read(path) for path in (args.before,args.after,args.recovered,args.contract)))))
