"""Freeze the exact validated JSON inputs for a batch of Player scenarios.

Pure filesystem preflight. Callers supply domain validators and keep ownership
of process launches, credentials, business checks and recovery decisions.
"""
import hashlib
import json
import re
from pathlib import Path


class FrozenBatch:
    def __init__(self, records):
        self._records = records

    def verify_copy(self, index, field, copy_path):
        """Check bytes actually copied/consumed against the original preflight."""
        expected = self._records[index][field]['sha256']
        if hashlib.sha256(Path(copy_path).read_bytes()).hexdigest() != expected:
            raise ValueError(f'Batch input digest changed: phase {index + 1}, {field}')

    def path(self, index, field):
        path = Path(self._records[index][field]['path'])
        self.verify_copy(index, field, path)
        return path

    def phase(self, index):
        """Verify every input for this phase before starting its processes."""
        return {field: self.path(index, field) for field in self._records[index]}


def freeze_batch_inputs(output, phase_files, validators):
    """Read each source once, validate all phases, then create a fresh directory.

    Each phase maps 'scenario' and optional project-defined fields to JSON files.
    Each field must have a validator that raises on invalid data. Validation
    changes to parsed objects cannot alter the source bytes selected for use.
    No output is created if an input fails validation.
    """
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    captured = []
    for index, phase in enumerate(phase_files):
        if 'scenario' not in phase:
            raise ValueError(f'Missing scenario in phase {index + 1}')
        inputs = {}
        for field, source in phase.items():
            if not isinstance(field, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', field) or field not in validators:
                raise ValueError(f'Unknown or invalid batch field in phase {index + 1}')
            source = Path(source).resolve(strict=True)
            raw = source.read_bytes()
            validators[field](json.loads(raw))
            inputs[field] = (source, raw)
        captured.append(inputs)
    if not captured:
        raise ValueError('Empty batch')
    output.mkdir(parents=True, exist_ok=False)
    records = []
    for index, inputs in enumerate(captured):
        row = {}
        for field, (source, raw) in inputs.items():
            dest = output / 'frozen-inputs' / str(index + 1) / field / source.name
            dest.parent.mkdir(parents=True, exist_ok=False)
            with dest.open('xb') as stream:
                stream.write(raw)
            row[field] = dict(source=str(source), path=str(dest), sha256=hashlib.sha256(raw).hexdigest())
        records.append(row)
    with (output / 'input-manifest.json').open('x', encoding='utf-8') as stream:
        json.dump(records, stream, ensure_ascii=False, indent=2); stream.write('\n')
    return FrozenBatch(records)
