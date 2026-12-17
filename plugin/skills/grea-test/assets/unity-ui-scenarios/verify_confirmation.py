"""Check an isolated account's durable revision across a real preview, cancel and confirmation."""
import argparse
import hashlib
import json
from pathlib import Path


def verify(scenario_path, result_path, field, checkpoints):
    raw = scenario_path.read_bytes()
    scenario = json.loads(raw)
    result = json.loads(result_path.read_bytes())
    if result['status'] != 'passed' or result['scenarioSha256'] != hashlib.sha256(raw).hexdigest():
        raise ValueError('A passing Player result bound to this scenario is required')
    steps = result['steps']
    ids = [s['id'] for s in steps]
    if (ids != [s['id'] for s in scenario['steps']] or len(ids) != len(set(ids))
            or any(s['status'] != 'passed' for s in steps)):
        raise ValueError('The Player must complete each frozen step in order')
    indices = [ids.index(name) for name in checkpoints]
    if indices != sorted(set(indices)):
        raise ValueError('Checkpoints must be distinct and follow the actual interaction order')
    revisions = [json.loads(steps[i]['observation'])[field] for i in indices]
    if any(type(v) is not int for v in revisions):
        raise ValueError('The observed revision must be an integer from the account snapshot')
    before, preview, cancelled, reopened, committed = revisions
    if not (before == preview == cancelled == reopened and committed == before + 1):
        raise ValueError(f'Unexpected durable revisions at confirmation checkpoints: {revisions}')
    return dict(status='passed', scenario=scenario['id'], revisions=revisions)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', type=Path)
    parser.add_argument('result', type=Path)
    parser.add_argument('--field', required=True, help='Project observation field for the authoritative revision')
    parser.add_argument('--steps', required=True, nargs=5, metavar=('BEFORE', 'PREVIEW', 'CANCELLED', 'REOPENED', 'COMMITTED'))
    args = parser.parse_args()
    print(json.dumps(verify(args.scenario, args.result, args.field, args.steps)))
