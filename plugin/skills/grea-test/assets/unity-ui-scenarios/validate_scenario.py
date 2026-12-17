"""Read-only preflight for the adopted version-1 PlayerScenario contract.

This checks data before launching services or Players. Runtime validation,
selector resolution, permissions and gameplay assertions remain mandatory.
"""
import argparse
import json
import math
import re


def validate(data):
    def require(ok, message):
        if not ok:
            raise ValueError(message)

    def text(value):
        return isinstance(value, str) and bool(value)

    def number(step, key, default):
        value = step.get(key, default)
        require(type(value) in (int, float) and math.isfinite(value), f'{key} must be finite numeric data')
        return value

    require(isinstance(data, dict), 'Scenario must be an object')
    steps = data.get('steps')
    require(type(data.get('schemaVersion')) is int and data['schemaVersion'] == 1
            and text(data.get('id')) and data['id'].strip()
            and isinstance(steps, list) and 1 <= len(steps) <= 500, 'Expected a bounded version-1 scenario')
    ids = set()
    total = 0
    deepest = 0

    def rows(values, depth):
        nonlocal total, deepest
        for step in values:
            total += 1
            require(total <= 500, 'The complete scenario tree exceeds 500 nodes')
            require(isinstance(step, dict), 'Step must be an object')
            ident = step.get('id')
            require(isinstance(ident, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}', ident)
                    and ident not in ids, 'Steps require unique safe IDs across the entire tree (maximum 80)')
            ids.add(ident)
            timeout = number(step, 'timeoutSeconds', 20)
            stable = number(step, 'stableSeconds', 0)
            drag = number(step, 'dragSeconds', 0)
            hold = number(step, 'endHoldSeconds', 0)
            action = step.get('action')
            require(0 < timeout <= 120, 'Timeout must be in (0,120]')
            require(0 <= stable <= 10 and stable < timeout and (stable == 0 or action == 'wait'), 'Stable observation requires a bounded wait')
            require(0 <= drag <= 10 and 0 <= hold <= 5 and drag + hold < timeout
                    and (drag + hold == 0 or action == 'drag'), 'Drag timing must fit its deadline')
            ready = step.get('readyCondition', '')
            require(isinstance(ready, str) and (not ready or action == 'clickUntil'), 'Readiness applies only to clickUntil')
            children = step.get('steps')
            if action != 'if':
                require(children is None or children == [], 'Only if may contain child steps')
            if action in ('wait', 'assert', 'check', 'clickUntil', 'if'):
                require(text(step.get('condition')) and isinstance(step.get('equals'), str), 'Explicit string condition and expected value required')
            if action in ('click', 'type', 'drag', 'clickUntil', 'reveal'):
                require(text(step.get('target')), 'Explicit target required')
            if action == 'drag':
                require(text(step.get('destination')), 'Drag destination required')
            elif action == 'reveal':
                require(text(step.get('destination')), 'Single-axis scroll viewport required')
                limit = step.get('maxActions', 30)
                require(type(limit) is int and 1 <= limit <= 100, 'Bounded scroll gesture count required')
            elif action == 'type':
                require(isinstance(step.get('text'), str) and len(step['text'].encode('utf-16-le', errors='surrogatepass')) // 2 <= 256, 'Bounded text required')
            elif action == 'clickUntil':
                limit = step.get('maxActions', 30)
                require(type(limit) is int and 1 <= limit <= 100, 'Bounded click count required')
            elif action == 'if':
                require(isinstance(children, list) and children and depth < 3, 'An if needs nonempty steps and at most three conditional levels')
                deepest = max(deepest, depth + 1)
                rows(children, depth + 1)
            require(action in ('wait', 'assert', 'check', 'click', 'type', 'drag', 'clickUntil', 'reveal', 'capture', 'if'), 'Unsupported UI action')

    rows(steps, 0)
    return {'schemaVersion': 1, 'id': data['id'], 'steps': total, 'conditionalDepth': deepest, 'status': 'valid'}



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario')
    args = parser.parse_args()
    try:
        with open(args.scenario, encoding='utf-8') as source:
            result = validate(json.load(source))
    except (ValueError, OSError) as error:
        print(json.dumps({'status': 'invalid', 'error': str(error)}))
        raise SystemExit(1)
    print(json.dumps(result))
