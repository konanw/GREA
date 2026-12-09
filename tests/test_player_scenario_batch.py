"""Verify that preflight and later execution cannot silently select different inputs."""
import importlib.util
import json
from pathlib import Path

import pytest


ASSETS = Path(__file__).resolve().parents[1] / 'plugin/skills/grea-develop/assets/unity-ui-scenarios'


def load(name):
    spec = importlib.util.spec_from_file_location(name, ASSETS / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


freeze = load('freeze_scenario_batch').freeze_batch_inputs
validate = load('validate_scenario').validate


def test_late_invalid_phase_does_not_create_partial_evidence(tmp_path):
    first = tmp_path / 'first.json'
    first.write_text('{"schemaVersion":1,"id":"first","steps":[{"id":"view","action":"capture"}]}')
    last = tmp_path / 'last.json'
    last.write_text('{"schemaVersion":1,"id":"last","steps":[]}')
    out = tmp_path / 'attempt'
    with pytest.raises(ValueError):
        freeze(out, [{'scenario': first}, {'scenario': last}], {'scenario': validate})
    assert not out.exists()


def test_preserves_exact_bytes_and_rejects_wrong_execution_or_changed_sidecar(tmp_path):
    src = tmp_path / 'source.json'
    raw = b'{"schemaVersion":1,"id":"loop","steps":[{"id":"ready","action":"capture"}]}\r\n'
    src.write_bytes(raw)
    extra = tmp_path / 'selection.json'
    extra.write_text('["First"]')
    def check_selection(data):
        if data != ['First']:
            raise ValueError('Invalid selection')
    phase = {'scenario': src, 'selection': extra}
    out = tmp_path / 'attempt'
    batch = freeze(out, [phase, phase], {'scenario': validate, 'selection': check_selection})
    src.write_text('{}'); extra.write_text('[]')
    assert batch.phase(1)['scenario'].read_bytes() == raw
    assert batch.path(0, 'selection').read_text() == '["First"]'
    with pytest.raises(FileExistsError):
        freeze(out, [phase], {'scenario': validate, 'selection': check_selection})
    with pytest.raises(ValueError, match='digest changed'):
        batch.verify_copy(1, 'scenario', src)
    manifest = json.loads((out / 'input-manifest.json').read_text())
    Path(manifest[1]['selection']['path']).write_text('[]')
    with pytest.raises(ValueError, match='phase 2, selection'):
        batch.phase(1)
    assert batch.phase(0)['selection'].read_text() == '["First"]'
